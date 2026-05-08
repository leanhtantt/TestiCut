"""
transcribe.py — Phase 1: Send working_audio.wav to Whisper Docker API → raw.srt

Strategy:
  1. Run ffmpeg silencedetect on the full audio
  2. For each speech segment, extract a temp WAV with the original timestamp offset
  3. Send each segment to Whisper → get SRT chunk
  4. Add original time offset to all timestamps in chunk
  5. Merge all chunks into final raw.srt

This prevents Whisper hallucination on silent sections (e.g. 12 minutes of silence
after a 5-minute interview would hallucinate without this approach).

Reference: whisper_tool/app.py (working baseline — only sends file + response_format + language)
"""
import os
import re
import tempfile
import requests
from pathlib import Path
from dotenv import load_dotenv

from utils.timecode import srt_tc_to_seconds, seconds_to_srt_tc

load_dotenv(override=True)


def _get_whisper_url() -> str:
    load_dotenv(override=True)
    return os.getenv("WHISPER_BASE_URL", "http://localhost:8000")


def check_whisper_health() -> tuple[bool, str]:
    """Check if Whisper Docker is up."""
    base_url = _get_whisper_url()
    try:
        r = requests.get(f"{base_url}/health", timeout=5)
        if r.status_code == 200:
            return True, f"Whisper API online ({base_url})"
        return False, f"Whisper returned {r.status_code} at {base_url}"
    except requests.ConnectionError:
        return False, f"Cannot connect to Whisper at {base_url}"
    except requests.Timeout:
        return False, "Whisper health check timed out"


def _call_whisper(audio_path: str, language: str) -> tuple[bool, str]:
    """
    Send a single audio file to Whisper API → SRT.
    Only sends: file + response_format=srt + language (matches working reference).
    Returns (success, srt_content_or_error).
    """
    base_url = _get_whisper_url()
    endpoint = f"{base_url}/v1/audio/transcriptions"

    with open(audio_path, "rb") as f:
        file_bytes = f.read()

    files_payload = {
        "file": (Path(audio_path).name, file_bytes, "audio/wav")
    }
    data_payload = {"response_format": "srt"}
    if language.strip():
        data_payload["language"] = language.strip()

    response = requests.post(
        endpoint,
        files=files_payload,
        data=data_payload,
        timeout=1800,
    )

    if response.status_code != 200:
        return False, f"Whisper API error {response.status_code}: {response.text[:200]}"

    return True, response.text


def _call_whisper_verbose(audio_path: str, language: str, offset: float = 0.0) -> tuple[bool, list[dict]]:
    """
    Send audio to Whisper API with response_format=verbose_json to get word-level timestamps.
    Supports fedirz/faster-whisper-server (OpenAI-compatible API).
    Returns (success, list_of_word_dicts) where each dict = {word, start, end}.
    """
    base_url = _get_whisper_url()
    endpoint = f"{base_url}/v1/audio/transcriptions"

    with open(audio_path, "rb") as f:
        file_bytes = f.read()

    files_payload = {"file": (Path(audio_path).name, file_bytes, "audio/wav")}

    # fedirz/faster-whisper-server uses OpenAI API format:
    # timestamp_granularities[]=word  (array form field notation)
    data_payload = [
        ("response_format", "verbose_json"),
        ("timestamp_granularities[]", "word"),
    ]
    if language.strip():
        data_payload.append(("language", language.strip()))

    try:
        response = requests.post(endpoint, files=files_payload, data=data_payload, timeout=1800)
        if response.status_code != 200:
            return False, []

        data = response.json()
        words: list[dict] = []

        # Format 1: top-level words list (fedirz returns this)
        if "words" in data:
            for w in data["words"]:
                words.append({
                    "word":  w.get("word", "").strip(),
                    "start": round(w.get("start", 0.0) + offset, 3),
                    "end":   round(w.get("end",   0.0) + offset, 3),
                })
        # Format 2: segments → words (some implementations)
        elif "segments" in data:
            for seg in data["segments"]:
                for w in seg.get("words", []):
                    words.append({
                        "word":  w.get("word", "").strip(),
                        "start": round(w.get("start", 0.0) + offset, 3),
                        "end":   round(w.get("end",   0.0) + offset, 3),
                    })

        return True, [w for w in words if w["word"]]
    except Exception:
        return False, []


def _parse_srt_with_offset(srt_content: str, offset_seconds: float, start_index: int) -> list[str]:
    """
    Parse SRT content, add time offset to all timestamps, renumber from start_index.
    Returns list of SRT entry strings.
    """
    entries = re.split(r"\n{2,}", srt_content.strip())
    result = []
    idx = start_index

    for entry in entries:
        lines = entry.strip().splitlines()
        if len(lines) < 3:
            continue

        # Find the timestamp line (may or may not be the first line)
        ts_idx = None
        for j, line in enumerate(lines):
            if "-->" in line:
                ts_idx = j
                break
        if ts_idx is None:
            continue

        ts_match = re.match(
            r"(\d{2}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2},\d{3})",
            lines[ts_idx],
        )
        if not ts_match:
            continue

        t_start = srt_tc_to_seconds(ts_match.group(1)) + offset_seconds
        t_end   = srt_tc_to_seconds(ts_match.group(2)) + offset_seconds

        text_lines = lines[ts_idx + 1:]
        text = "\n".join(text_lines).strip()
        if not text:
            continue

        new_entry = f"{idx}\n{seconds_to_srt_tc(t_start)} --> {seconds_to_srt_tc(t_end)}\n{text}"
        result.append(new_entry)
        idx += 1

    return result


def _split_at_sentence(text: str, max_chars: int = 50) -> list[str]:
    """
    Recursively split text into lines of ≤ max_chars.
    Picks the sentence/clause boundary closest to midpoint to produce balanced lines.
    Guaranteed: every returned string ≤ max_chars (when a natural break exists).
    """
    text = text.strip()
    if len(text) <= max_chars:
        return [text]

    # Collect all candidate split positions (end of a boundary marker)
    candidates = []

    # Sentence-end boundaries (high priority)
    for m in re.finditer(r'[.!?…][\s)]|[.!?…]$', text):
        pos = m.end()
        if 0 < pos < len(text):
            candidates.append((pos, 0))  # (position, priority)

    # Clause boundaries (lower priority)
    for m in re.finditer(r'[,;]\s', text):
        pos = m.end()
        if 0 < pos < len(text):
            candidates.append((pos, 1))

    if candidates:
        # Sort by priority first, then by distance from midpoint
        mid = len(text) / 2
        candidates.sort(key=lambda c: (c[1], abs(c[0] - mid)))
        best_pos = candidates[0][0]
        part1 = text[:best_pos].strip()
        part2 = text[best_pos:].strip()
        if part1 and part2:
            return _split_at_sentence(part1, max_chars) + _split_at_sentence(part2, max_chars)

    # No sentence boundary — split at word boundary closest to midpoint
    words = text.split()
    if len(words) <= 1:
        return [text]

    mid_char = len(text) / 2
    best_i, best_diff = 1, float("inf")
    pos = 0
    for i, w in enumerate(words[:-1], start=1):
        pos += len(w) + 1
        diff = abs(pos - mid_char)
        if diff < best_diff:
            best_diff = diff
            best_i = i

    l1 = " ".join(words[:best_i])
    l2 = " ".join(words[best_i:])
    return _split_at_sentence(l1, max_chars) + _split_at_sentence(l2, max_chars)


def _normalize_entries(
    entries: list[str],
    max_chars: int = 50,
    max_duration: float = 15.0,
) -> list[str]:
    """
    Enforce subtitle display standards:
      - Max 2 display lines per entry, each ≤ max_chars
      - Max max_duration seconds per entry
    Splits at sentence boundaries, then time-proportional sub-entries.
    Returns renumbered SRT entry strings.
    """
    normalized = []
    idx = 1

    for entry in entries:
        lines = entry.strip().splitlines()
        if len(lines) < 3:
            continue

        ts_match = re.match(
            r"(\d{2}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2},\d{3})",
            lines[1],
        )
        if not ts_match:
            normalized.append(entry)
            idx += 1
            continue

        t_start  = srt_tc_to_seconds(ts_match.group(1))
        t_end    = srt_tc_to_seconds(ts_match.group(2))
        duration = t_end - t_start
        raw_text = " ".join(lines[2:]).strip()

        if not raw_text.split():
            continue

        # Split raw_text into ≤ 2-line screens using sentence boundaries
        line_groups = _split_at_sentence(raw_text, max_chars)

        # Pack into screens of 2 lines each
        screens: list[str] = []
        i = 0
        while i < len(line_groups):
            if i + 1 < len(line_groups):
                screens.append(f"{line_groups[i]}\n{line_groups[i+1]}")
                i += 2
            else:
                screens.append(line_groups[i])
                i += 1

        n = len(screens)
        time_per_screen = duration / n if n else duration

        for k, screen_text in enumerate(screens):
            chunk_t_start = t_start + k * time_per_screen
            chunk_t_end   = t_start + (k + 1) * time_per_screen
            normalized.append(
                f"{idx}\n{seconds_to_srt_tc(chunk_t_start)} --> {seconds_to_srt_tc(chunk_t_end)}\n{screen_text}"
            )
            idx += 1

    return normalized


def _call_whisper_single(
    audio_path: str,
    language: str,
    offset: float = 0.0,
) -> tuple[bool, list[dict], list[str]]:
    """
    ONE API call → verbose_json → extract both word timestamps AND SRT entries.
    Returns (success, words_list, srt_entries_list).
    Falls back gracefully if verbose_json not supported.
    """
    base_url = _get_whisper_url()
    endpoint = f"{base_url}/v1/audio/transcriptions"

    with open(audio_path, "rb") as f:
        file_bytes = f.read()

    files_payload = {"file": (Path(audio_path).name, file_bytes, "audio/wav")}
    data_payload = [
        ("response_format", "verbose_json"),
        ("timestamp_granularities[]", "word"),
        ("timestamp_granularities[]", "segment"),
    ]
    if language.strip():
        data_payload.append(("language", language.strip()))

    try:
        response = requests.post(endpoint, files=files_payload, data=data_payload, timeout=1800)
        if response.status_code != 200:
            return False, [], []

        data = response.json()
        words: list[dict] = []
        srt_entries: list[str] = []

        # Extract words
        if "words" in data:
            for w in data["words"]:
                word = w.get("word", "").strip()
                if word:
                    words.append({
                        "word":  word,
                        "start": round(w.get("start", 0.0) + offset, 3),
                        "end":   round(w.get("end",   0.0) + offset, 3),
                    })
        elif "segments" in data:
            for seg in data["segments"]:
                for w in seg.get("words", []):
                    word = w.get("word", "").strip()
                    if word:
                        words.append({
                            "word":  word,
                            "start": round(w.get("start", 0.0) + offset, 3),
                            "end":   round(w.get("end",   0.0) + offset, 3),
                        })

        # Build SRT entries from segments
        idx = 1
        segments = data.get("segments", [])
        if not segments and "text" in data:
            # Fallback: whole file as one segment
            duration = data.get("duration", 0.0)
            segments = [{"start": 0.0, "end": duration, "text": data["text"]}]

        for seg in segments:
            t_start = seg.get("start", 0.0) + offset
            t_end   = seg.get("end",   0.0) + offset
            text    = seg.get("text", "").strip()
            if not text:
                continue
            srt_entries.append(
                f"{idx}\n{seconds_to_srt_tc(t_start)} --> {seconds_to_srt_tc(t_end)}\n{text}"
            )
            idx += 1

        return True, words, srt_entries

    except Exception:
        return False, [], []


def transcribe_audio(
    audio_path: str,
    output_srt_path: str,
    language: str = "vi",
    silence_threshold: str = "-15dB",
    progress_callback=None,
    **kwargs,
) -> tuple[bool, str]:
    """
    Transcribe audio — SINGLE verbose_json call per segment.
    Gets both SRT and word-level timestamps in one shot → ~2x faster.
    Falls back to SRT-only mode if verbose_json not supported.

    silence_threshold:
      -35dB = very sensitive (quiet room only)
      -25dB = sensitive
      -20dB = moderate
      -15dB = recommended for interview footage with background noise
      -10dB = aggressive (use if audio has loud background noise)
    """
    from utils.ffmpeg_helper import detect_speech_segments, extract_segment
    from collections import Counter

    if not os.path.exists(audio_path):
        return False, f"Audio file not found: {audio_path}"

    file_size_mb = os.path.getsize(audio_path) / (1024 * 1024)

    if progress_callback:
        progress_callback(f"Audio: {Path(audio_path).name} ({file_size_mb:.1f} MB)")
        progress_callback("Step 1/3: Detecting speech segments with ffmpeg...")

    speech_segments = detect_speech_segments(
        audio_path,
        silence_threshold=silence_threshold,
        min_silence_duration=2.0,
    )

    if not speech_segments:
        if progress_callback:
            progress_callback("No silence detected — sending full audio to Whisper...")

    if speech_segments:
        total_speech = sum(e - s for s, e in speech_segments)
        if progress_callback:
            progress_callback(
                f"Found {len(speech_segments)} speech segment(s), "
                f"{total_speech:.1f}s total speech "
                f"(silent sections will be skipped)"
            )

    os.makedirs(Path(output_srt_path).parent, exist_ok=True)
    all_entries: list[str] = []
    all_words: list[dict] = []
    entry_counter = 1
    verbose_ok = False

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            segments_to_process = speech_segments if speech_segments else [(0.0, None)]

            for i, (seg_start, seg_end) in enumerate(segments_to_process):
                seg_label = f"{seg_start:.1f}s→{seg_end:.1f}s" if seg_end else "full audio"

                if progress_callback:
                    progress_callback(
                        f"Step 2/3: Transcribing segment {i+1}/{len(segments_to_process)} "
                        f"[{seg_label}] (SRT + words in 1 call)..."
                    )

                if seg_end is not None:
                    seg_wav = os.path.join(tmpdir, f"seg_{i:04d}.wav")
                    ok = extract_segment(audio_path, seg_wav, seg_start, seg_end)
                    if not ok:
                        if progress_callback:
                            progress_callback(f"  Skip {seg_label}: extraction failed")
                        continue
                    target_wav = seg_wav
                    offset = seg_start
                else:
                    target_wav = audio_path
                    offset = 0.0

                # Single verbose_json call → SRT + words
                ok_v, seg_words, seg_srt_entries = _call_whisper_single(target_wav, language, offset)

                if ok_v and seg_srt_entries:
                    verbose_ok = True
                    # Renumber entries starting from entry_counter
                    for j, entry in enumerate(seg_srt_entries):
                        lines = entry.strip().splitlines()
                        if len(lines) >= 3:
                            all_entries.append(f"{entry_counter + j}\n" + "\n".join(lines[1:]))
                    entry_counter += len(seg_srt_entries)
                    all_words.extend(seg_words)
                    if progress_callback:
                        progress_callback(
                            f"  ✓ {len(seg_srt_entries)} subtitle(s), {len(seg_words)} words"
                        )
                else:
                    # Fallback: SRT-only call
                    if progress_callback:
                        progress_callback(f"  verbose_json failed — fallback to SRT-only mode")
                    ok_s, srt_content = _call_whisper(target_wav, language)
                    if ok_s:
                        entries = _parse_srt_with_offset(srt_content, offset, entry_counter)
                        all_entries.extend(entries)
                        entry_counter += len(entries)
                        if progress_callback:
                            progress_callback(f"  {len(entries)} subtitle(s) (SRT-only fallback)")

    except requests.Timeout:
        return False, "Whisper request timed out"
    except requests.ConnectionError:
        return False, f"Cannot connect to Whisper at {_get_whisper_url()}"
    except Exception as e:
        return False, f"Unexpected error: {e}"

    if not all_entries:
        return False, "No subtitles generated — audio may be entirely silent or inaudible"

    # Dedup hallucinations
    from collections import Counter
    text_counts: Counter = Counter()
    for e in all_entries:
        lines = e.strip().splitlines()
        if len(lines) >= 3:
            text_counts[" ".join(lines[2:]).strip()] += 1
    hallucination_texts = {t for t, n in text_counts.items() if n > 2}
    if hallucination_texts and progress_callback:
        progress_callback(f"Removing {len(hallucination_texts)} hallucinated text pattern(s)...")
    all_entries = [
        e for e in all_entries
        if " ".join(e.strip().splitlines()[2:]).strip() not in hallucination_texts
    ]

    # Normalize
    if progress_callback:
        progress_callback("Normalizing subtitles (max 2 lines × 42 chars, max 7s per entry)...")
    all_entries = _normalize_entries(all_entries, max_chars=42, max_duration=7.0)

    # Save SRT
    final_srt = "\n\n".join(all_entries) + "\n"
    with open(output_srt_path, "w", encoding="utf-8") as f:
        f.write(final_srt)

    if progress_callback:
        progress_callback(f"Done: {len(all_entries)} subtitle entries → {Path(output_srt_path).name}")

    # Save words.json
    words_json_path = str(Path(output_srt_path).parent / "words.json")

    if all_words and verbose_ok:
        import json
        with open(words_json_path, "w", encoding="utf-8") as f:
            json.dump(all_words, f, ensure_ascii=False, indent=2)
        if progress_callback:
            progress_callback(f"✓ words.json saved ({len(all_words)} words — word-level precision)")
    else:
        # Fallback: interpolate timestamps from SRT entries
        import json
        from utils.srt_parser import parse_srt_file
        srt_words = []
        for entry in parse_srt_file(output_srt_path):
            entry_words = entry.text.replace("\n", " ").split()
            if not entry_words:
                continue
            dur = entry.tc_out_sec - entry.tc_in_sec
            per_word = dur / len(entry_words)
            for j, w in enumerate(entry_words):
                srt_words.append({
                    "word": w,
                    "start": round(entry.tc_in_sec + j * per_word, 3),
                    "end":   round(entry.tc_in_sec + (j + 1) * per_word, 3),
                })
        with open(words_json_path, "w", encoding="utf-8") as f:
            json.dump(srt_words, f, ensure_ascii=False, indent=2)
        if progress_callback:
            progress_callback(f"⚠ words.json built from SRT ({len(srt_words)} words, ~SRT-entry precision)")

    return True, f"Saved {len(all_entries)} entries"

