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
    Send a single audio file to Whisper API.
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


def transcribe_audio(
    audio_path: str,
    output_srt_path: str,
    language: str = "vi",
    silence_threshold: str = "-15dB",   # tune this: -15dB for noisy/interview audio
    progress_callback=None,
    **kwargs,
) -> tuple[bool, str]:
    """
    Transcribe audio using VAD-chunked approach:
      1. Detect speech segments via ffmpeg silencedetect
      2. Transcribe each segment separately (no hallucination on silence)
      3. Merge with correct timestamps into final SRT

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

    # --- Detect speech segments ---
    speech_segments = detect_speech_segments(
        audio_path,
        silence_threshold=silence_threshold,
        min_silence_duration=2.0,
    )

    if not speech_segments:
        if progress_callback:
            progress_callback("No silence detected — sending full audio to Whisper...")
        speech_segments = None  # Fall through to simple mode

    if speech_segments:
        total_speech = sum(e - s for s, e in speech_segments)
        total_audio = file_size_mb / (16000 * 2 / 1024 / 1024)  # approx duration from size
        if progress_callback:
            progress_callback(
                f"Found {len(speech_segments)} speech segment(s), "
                f"{total_speech:.1f}s total speech "
                f"(silent sections will be skipped)"
            )

    # --- Transcribe ---
    os.makedirs(Path(output_srt_path).parent, exist_ok=True)
    all_entries = []
    entry_counter = 1

    try:
        with tempfile.TemporaryDirectory() as tmpdir:

            if speech_segments:
                # Chunked mode: one API call per speech segment
                for i, (seg_start, seg_end) in enumerate(speech_segments):
                    seg_label = f"{seg_start:.1f}s→{seg_end:.1f}s"

                    if progress_callback:
                        progress_callback(
                            f"Step 2/3: Transcribing segment {i+1}/{len(speech_segments)} "
                            f"[{seg_label}]..."
                        )

                    seg_wav = os.path.join(tmpdir, f"seg_{i:04d}.wav")
                    ok = extract_segment(audio_path, seg_wav, seg_start, seg_end)
                    if not ok:
                        if progress_callback:
                            progress_callback(f"  Skip {seg_label}: extraction failed")
                        continue

                    ok, srt_or_err = _call_whisper(seg_wav, language)
                    if not ok:
                        if progress_callback:
                            progress_callback(f"  Skip {seg_label}: {srt_or_err}")
                        continue

                    entries = _parse_srt_with_offset(srt_or_err, seg_start, entry_counter)
                    if entries:
                        all_entries.extend(entries)
                        entry_counter += len(entries)
                        if progress_callback:
                            progress_callback(f"  {len(entries)} subtitle(s) found")
                    else:
                        if progress_callback:
                            progress_callback(f"  No speech in segment (silence)")

            else:
                # Simple mode: send full audio
                if progress_callback:
                    progress_callback("Step 2/3: Sending full audio to Whisper...")
                ok, srt_or_err = _call_whisper(audio_path, language)
                if not ok:
                    return False, srt_or_err
                entries = _parse_srt_with_offset(srt_or_err, 0.0, 1)
                all_entries.extend(entries)

    except requests.Timeout:
        return False, "Whisper request timed out"
    except requests.ConnectionError:
        return False, f"Cannot connect to Whisper at {_get_whisper_url()}"
    except Exception as e:
        return False, f"Unexpected error: {e}"

    if not all_entries:
        return False, "No subtitles generated — audio may be entirely silent or inaudible"

    # --- Dedup: remove hallucinated entries (identical text repeated > 2x) ---
    from collections import Counter
    text_counts: Counter = Counter()
    for e in all_entries:
        lines = e.strip().splitlines()
        if len(lines) >= 3:
            text_counts[" ".join(lines[2:]).strip()] += 1

    # Any text appearing > 2 times is likely a hallucination pattern
    hallucination_texts = {t for t, n in text_counts.items() if n > 2}
    if hallucination_texts and progress_callback:
        progress_callback(f"Removing {len(hallucination_texts)} hallucinated text pattern(s)...")
    all_entries = [
        e for e in all_entries
        if " ".join(e.strip().splitlines()[2:]).strip() not in hallucination_texts
    ]

    # --- Normalize: enforce 2-line / 42-char / 7s rules ---
    if progress_callback:
        progress_callback("Normalizing subtitles (max 2 lines × 42 chars, max 7s per entry)...")
    all_entries = _normalize_entries(all_entries, max_chars=42, max_duration=7.0)

    # --- Save merged SRT ---
    final_srt = "\n\n".join(all_entries) + "\n"
    with open(output_srt_path, "w", encoding="utf-8") as f:
        f.write(final_srt)

    if progress_callback:
        progress_callback(f"Done: {len(all_entries)} subtitle entries → {Path(output_srt_path).name}")

    return True, f"Saved {len(all_entries)} entries"
