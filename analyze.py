"""
analyze.py — 3-Pass AI Analysis Pipeline

Pass 1: Detect broad content blocks (testimonial zones in the transcript)
Pass 2: Extract peak moments within each block (1-3 gold sentences per block)
Pass 3: Quality review — remove redundancy, check flow, enforce target duration

Output types:
  testimonial   — cảm nhận thật, kết quả, cảm xúc, lời cảm ơn
  review        — đánh giá cụ thể, điểm mạnh/yếu, so sánh
  experience    — hành trình, bài học, cách làm, góc nhìn
  highlight     — tổng hợp tất cả nội dung có giá trị
"""

import json
import os
import re
from pathlib import Path
from typing import Optional
from dotenv import load_dotenv

load_dotenv(override=True)

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")


# ─────────────────────────────────────────────────────────
# Output-type definitions
# ─────────────────────────────────────────────────────────

OUTPUT_TYPE_META = {
    "testimonial": {
        "label": "Testimonial",
        "keep_desc": "cảm nhận thật, kết quả cụ thể, cảm xúc chân thực, lời cảm ơn, khoảnh khắc vỡ òa, câu nói đáng nhớ về trải nghiệm",
        "skip_desc": "câu hỏi của interviewer, giải thích quy trình/thủ tục dài dòng, số liệu hành chính, đoạn filler/hesitation",
        "peak_desc": "khoảnh khắc cảm xúc (khóc, vui vỡ òa, bất ngờ), kết quả cụ thể (đậu visa, học bổng, điểm số), câu nói đáng nhớ ('em không ngờ...', 'em rất biết ơn...'), lời cảm ơn chân thực",
    },
    "review": {
        "label": "Review",
        "keep_desc": "đánh giá dịch vụ/sản phẩm cụ thể, so sánh với kỳ vọng, điểm mạnh điểm yếu, khuyến nghị có hoặc không",
        "skip_desc": "câu hỏi interviewer, câu chuyện cá nhân không liên quan đến chất lượng dịch vụ, filler",
        "peak_desc": "nhận xét đánh giá trực tiếp ('dịch vụ tốt/kém vì...'), so sánh rõ ràng, câu khuyến nghị ('mình sẽ/không sẽ giới thiệu...')",
    },
    "experience": {
        "label": "Chia sẻ kinh nghiệm",
        "keep_desc": "hành trình cá nhân, bài học rút ra, cách làm cụ thể, thách thức và cách vượt qua, lời khuyên thực tế",
        "skip_desc": "câu hỏi interviewer, lặp lại thông tin đã nói, filler, đoạn chào hỏi",
        "peak_desc": "bài học cô đọng ('mình học được rằng...'), cách làm cụ thể ('bước đầu tiên là...'), lời khuyên trực tiếp cho người nghe",
    },
    "highlight": {
        "label": "Tổng hợp",
        "keep_desc": "tất cả nội dung có giá trị thông tin: trả lời câu hỏi, chia sẻ, đánh giá, cảm nhận",
        "skip_desc": "câu hỏi của interviewer, filler rõ ràng (ừm, ờ, dạ dạ lặp lại), đoạn im lặng, câu chào hỏi xã giao",
        "peak_desc": "câu trả lời trực tiếp và súc tích nhất cho mỗi câu hỏi, thông tin có giá trị cao nhất trong mỗi đoạn",
    },
}


# ─────────────────────────────────────────────────────────
# Text helpers
# ─────────────────────────────────────────────────────────

def _words_to_plain_text(words: list[dict]) -> str:
    return " ".join(w.get("word", "").strip() for w in words if w.get("word", "").strip())


def _normalize(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"\s+", " ", text)
    return text


def _fmt_tc(s: float) -> str:
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    sec = s % 60
    return f"{h:02d}:{m:02d}:{sec:06.3f}".replace(".", ",")


# ─────────────────────────────────────────────────────────
# Word-level timestamp mapping
# ─────────────────────────────────────────────────────────

def _find_segment_in_words(
    anchor_text: str,
    words: list[dict],
    search_start_idx: int = 0,
    search_end_idx: int = -1,
) -> Optional[tuple[float, float, int, int]]:
    """
    Find anchor_text in the words list using fuzzy sliding window.
    Returns (start_s, end_s, start_word_idx, end_word_idx) or None.
    """
    anchor_words = _normalize(anchor_text).split()
    if not anchor_words:
        return None

    n = len(anchor_words)
    total = len(words)
    end_search = total if search_end_idx < 0 else min(search_end_idx, total)

    for i in range(search_start_idx, end_search - n + 1):
        window = [_normalize(words[i + j].get("word", "")) for j in range(n)]
        matches = sum(1 for a, b in zip(anchor_words, window) if a == b)
        if matches / n >= 0.75:
            start_s = words[i].get("start", 0.0)
            end_s = words[i + n - 1].get("end", start_s + 0.5)
            return start_s, end_s, i, i + n
    return None


# ─────────────────────────────────────────────────────────
# PASS 1 — Detect content blocks
# ─────────────────────────────────────────────────────────

def _p1_prompt(transcript: str, output_type: str, glossary: str = "", questions_context: str = "") -> str:
    meta = OUTPUT_TYPE_META.get(output_type, OUTPUT_TYPE_META["highlight"])
    glossary_line = f"\nTên riêng / từ khóa cần nhận dạng đúng: {glossary}" if glossary.strip() else ""
    q_line = f"\nCâu hỏi phỏng vấn (để biết ngữ cảnh): {questions_context}" if questions_context.strip() else ""

    return f"""Bạn là chuyên gia biên tập video phỏng vấn. Đây là BƯỚC 1: Xác định vùng nội dung.

⚠️ CHẤT LƯỢNG TRANSCRIPT: Transcript được tạo tự động bởi Whisper ASR — có thể có lỗi chính tả, tên riêng sai, câu cắt vụng.
→ Hãy SUY LUẬN NGỮ CẢNH để hiểu ý thực sự, KHÔNG bị đánh lừa bởi lỗi chính tả.
{glossary_line}{q_line}

Loại output: **{meta['label']}**
- GIỮ LẠI: {meta['keep_desc']}
- BỎ QUA: {meta['skip_desc']}

TRANSCRIPT:
---
{transcript}
---

NHIỆM VỤ:
Xác định các VÙNG NỘI DUNG (content blocks) thuộc loại {meta['label']}.
Ở bước này hãy RỘNG tay — bao gồm cả những đoạn không chắc, để bước sau lọc tinh.
Bao quanh mỗi vùng bằng [KEEP]...[/KEEP].
QUAN TRỌNG: Sao chép text GỐC CHÍNH XÁC — KHÔNG sửa chính tả, KHÔNG tóm tắt.
Mỗi [KEEP] phải liên tục.

Trả về kết quả:"""


def _p1_parse(gemini_output: str) -> list[str]:
    matches = re.findall(r"\[KEEP\](.*?)\[/KEEP\]", gemini_output, re.DOTALL | re.IGNORECASE)
    return [m.strip() for m in matches if m.strip()]


# ─────────────────────────────────────────────────────────
# PASS 2 — Extract peak moments within each block
# ─────────────────────────────────────────────────────────

def _p2_prompt(blocks: list[dict], output_type: str, target_duration_sec: int = 210) -> str:
    meta = OUTPUT_TYPE_META.get(output_type, OUTPUT_TYPE_META["highlight"])
    target_min = target_duration_sec // 60
    target_sec = target_duration_sec % 60

    blocks_text = ""
    for i, b in enumerate(blocks, 1):
        dur = b["end_s"] - b["start_s"]
        blocks_text += f"\n=== BLOCK {i:02d} ({dur:.0f}s) ===\n{b['text']}\n"

    return f"""Bạn là video editor chuyên nghiệp. Đây là BƯỚC 2: Trích xuất khoảnh khắc vàng.

Loại output: **{meta['label']}**
TARGET DURATION: Khoảng {target_min}m{target_sec:02d}s tổng cộng — hãy rất chọn lọc.

KHOẢNH KHẮC VÀNG cần tìm:
{meta['peak_desc']}

KHÔNG LẤY:
- Câu dẫn dắt, intro ("Dạ, thì...", "Ừm, em nghĩ là...")
- Lặp lại ý đã nói ở block khác
- Giải thích dài dòng khi 1 câu đã đủ ý
- Câu hỏi của interviewer

CÁC BLOCK NỘI DUNG:
{blocks_text}

NHIỆM VỤ:
Với TỪNG BLOCK, chọn TỐI ĐA 2-3 câu đỉnh nhất, bao quanh bằng [KEEP]...[/KEEP].
Nếu cả block không có gì đáng giữ, để trống.
QUAN TRỌNG: Copy text GỐC CHÍNH XÁC từ block, KHÔNG sửa gì.

Output format:
=== BLOCK 01 ===
[KEEP]câu vàng 1 chính xác từ block 1[/KEEP]
[KEEP]câu vàng 2 nếu có[/KEEP]
=== BLOCK 02 ===
[KEEP]...[/KEEP]

Trả về kết quả:"""


def _p2_parse(gemini_output: str, num_blocks: int) -> list[list[str]]:
    """Parse Pass 2 output → list of peak text lists per block."""
    results = [[] for _ in range(num_blocks)]

    # Split by block headers
    block_pattern = re.compile(r"=== BLOCK (\d+) ===", re.IGNORECASE)
    parts = block_pattern.split(gemini_output)

    # parts = ['pre', '01', 'block01_content', '02', 'block02_content', ...]
    i = 1
    while i < len(parts) - 1:
        try:
            block_num = int(parts[i]) - 1  # 0-indexed
            block_content = parts[i + 1]
            if 0 <= block_num < num_blocks:
                keeps = re.findall(r"\[KEEP\](.*?)\[/KEEP\]", block_content, re.DOTALL | re.IGNORECASE)
                results[block_num] = [k.strip() for k in keeps if k.strip()]
        except (ValueError, IndexError):
            pass
        i += 2

    return results


# ─────────────────────────────────────────────────────────
# PASS 3 — Quality review
# ─────────────────────────────────────────────────────────

def _p3_prompt(segments: list[dict], output_type: str, target_duration_sec: int = 210) -> str:
    meta = OUTPUT_TYPE_META.get(output_type, OUTPUT_TYPE_META["highlight"])
    target_min = target_duration_sec // 60
    target_sec = target_duration_sec % 60

    total_dur = sum(s["duration"] for s in segments)
    total_min = int(total_dur // 60)
    total_s = total_dur % 60

    seg_list = ""
    for s in segments:
        seg_list += (
            f"[{s['id']:02d}] ({s['in']} → {s['out']}, {s['duration']:.1f}s): "
            f"\"{s['text'][:120]}{'...' if len(s['text']) > 120 else ''}\"\n"
        )

    return f"""Bạn là senior video editor đang duyệt lần cuối danh sách clip trước khi xuất.

Loại output: **{meta['label']}**
Target duration: ~{target_min}m{target_sec:02d}s
Tổng hiện tại: {total_min}m{total_s:.0f}s ({len(segments)} clips)

DANH SÁCH CLIPS HIỆN TẠI:
{seg_list}

TIÊU CHÍ REVIEW:
1. LOẠI TRÙNG LẶP: Nếu 2 clips nói cùng ý → giữ clip súc tích hơn, bỏ clip còn lại
2. LOẠI LAN MAN: Clip không đạt chuẩn "{meta['peak_desc']}" → bỏ
3. KIỂM TRA FLOW: Các clips có kể 1 câu chuyện mạch lạc không?
4. KIỂM TRA DURATION: Nếu tổng > target, ưu tiên bỏ clip ít cảm xúc nhất

Trả về JSON hợp lệ (KHÔNG có markdown, KHÔNG giải thích bên ngoài JSON):
{{
  "approved": [1, 2, 3],
  "removed": [4, 5],
  "removal_reasons": {{
    "4": "Lặp ý với clip 2",
    "5": "Lan man, không có nội dung peak"
  }},
  "flow_note": "Nhận xét ngắn về chất lượng tổng thể và flow của video"
}}"""


def _p3_parse(gemini_output: str) -> Optional[dict]:
    """Parse Pass 3 JSON review."""
    try:
        text = gemini_output.strip()
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        match = re.search(r"\{[\s\S]*\}", text)
        if match:
            return json.loads(match.group())
    except Exception:
        pass
    return None


# ─────────────────────────────────────────────────────────
# Mouth-safe padding
# ─────────────────────────────────────────────────────────

def _apply_mouth_safe_padding(
    segments: list[dict],
    words: list[dict],
    pad_head_ms: int = 80,
    pad_tail_ms: int = 100,
    pause_threshold_ms: int = 200,
) -> list[dict]:
    """
    Extend each segment to avoid cutting mid-syllable.
    - If natural pause found (>200ms) → extend into it (up to 150ms)
    - Otherwise → fixed padding (head: 80ms, tail: 100ms ≈ 2-3 frames @30fps)
    - Never overlap with adjacent segments
    """
    def gap_before(seg_in: float) -> float:
        best = 0.0
        for w in words:
            w_end = w.get("end", 0.0)
            if w_end <= seg_in and (seg_in - w_end) < 1.0:
                best = max(best, seg_in - w_end)
        return best

    def gap_after(seg_out: float) -> float:
        best = float("inf")
        for w in words:
            w_start = w.get("start", 0.0)
            if w_start >= seg_out and (w_start - seg_out) < 1.0:
                best = min(best, w_start - seg_out)
        return best if best != float("inf") else 0.0

    for i, seg in enumerate(segments):
        orig_in = seg["in_seconds"]
        orig_out = seg["out_seconds"]

        # Head
        gb = gap_before(orig_in)
        head_pad = min(gb * 0.5, 0.15) if gb * 1000 >= pause_threshold_ms else pad_head_ms / 1000
        new_in = max(0.0, orig_in - head_pad)
        if i > 0:
            new_in = max(new_in, segments[i - 1]["out_seconds"])

        # Tail
        ga = gap_after(orig_out)
        tail_pad = min(ga * 0.5, 0.15) if ga * 1000 >= pause_threshold_ms else pad_tail_ms / 1000
        new_out = orig_out + tail_pad
        if i < len(segments) - 1:
            new_out = min(new_out, segments[i + 1]["in_seconds"])

        seg["in_seconds"] = round(new_in, 3)
        seg["out_seconds"] = round(new_out, 3)
        seg["duration"] = round(new_out - new_in, 3)

    # Recalculate timecodes + timeline positions
    cursor = 0.0
    for seg in segments:
        seg["in"] = _fmt_tc(seg["in_seconds"])
        seg["out"] = _fmt_tc(seg["out_seconds"])
        seg["timeline_start"] = round(cursor, 3)
        seg["timeline_end"] = round(cursor + seg["duration"], 3)
        cursor += seg["duration"]

    return segments


# ─────────────────────────────────────────────────────────
# Main pipeline
# ─────────────────────────────────────────────────────────

def run_analyze(
    words_json_path: str,
    output_type: str,
    markers_json_path: str,
    glossary: str = "",
    questions_context: str = "",
    target_duration_sec: int = 210,   # 3m30s default
    progress_callback=None,
) -> tuple[bool, str, dict]:
    """
    3-Pass analysis pipeline:
      Pass 1 → detect broad content blocks
      Pass 2 → extract peak moments within blocks
      Pass 3 → quality review, remove redundancy
    Returns (success, message, result_dict)
    """
    from google import genai

    def cb(msg):
        if progress_callback:
            progress_callback(msg)

    # ── Load words ──────────────────────────────────────────
    if not os.path.exists(words_json_path):
        return False, f"words.json not found: {words_json_path}", {}

    with open(words_json_path, encoding="utf-8") as f:
        words_data = json.load(f)

    words: list[dict] = []
    if isinstance(words_data, list):
        words = words_data
    elif isinstance(words_data, dict):
        for seg in words_data.get("segments", []):
            words.extend(seg.get("words", []))

    if not words:
        return False, "words.json is empty or unrecognized format", {}

    transcript = _words_to_plain_text(words)
    cb(f"Loaded {len(words)} words ({len(transcript)} chars)")

    client = genai.Client()

    # ══════════════════════════════════════════════════════
    # PASS 1: Detect broad content blocks
    # ══════════════════════════════════════════════════════
    cb("Pass 1 — Detecting content blocks...")
    p1_prompt = _p1_prompt(transcript, output_type, glossary, questions_context)
    p1_response = client.models.generate_content(model=GEMINI_MODEL, contents=p1_prompt)
    p1_texts = _p1_parse(p1_response.text)

    if not p1_texts:
        return False, "Pass 1: No content blocks found. Check output_type or transcript.", {}
    cb(f"Pass 1 → {len(p1_texts)} content blocks detected")

    # Map Pass 1 blocks to word timestamps
    mapped_blocks: list[dict] = []
    search_start = 0
    for block_text in p1_texts:
        result = _find_segment_in_words(block_text, words, search_start)
        if not result:
            result = _find_segment_in_words(block_text, words, 0)
        if result:
            start_s, end_s, start_idx, end_idx = result
            block_words = words[start_idx:end_idx]
            mapped_blocks.append({
                "text": _words_to_plain_text(block_words),
                "start_s": start_s,
                "end_s": end_s,
                "start_idx": start_idx,
                "end_idx": end_idx,
            })
            search_start = max(0, end_idx - 5)
        else:
            cb(f"⚠ Pass 1: Could not map block: {block_text[:60]}...")

    if not mapped_blocks:
        return False, "Pass 1: Could not map any blocks to timestamps.", {}
    cb(f"Pass 1 → {len(mapped_blocks)} blocks mapped to timestamps")

    # ══════════════════════════════════════════════════════
    # PASS 2: Extract peak moments
    # ══════════════════════════════════════════════════════
    cb(f"Pass 2 — Extracting peak moments (target: {target_duration_sec//60}m{target_duration_sec%60:02d}s)...")
    p2_prompt = _p2_prompt(mapped_blocks, output_type, target_duration_sec)
    p2_response = client.models.generate_content(model=GEMINI_MODEL, contents=p2_prompt)
    p2_peaks_per_block = _p2_parse(p2_response.text, len(mapped_blocks))

    total_peaks = sum(len(p) for p in p2_peaks_per_block)
    cb(f"Pass 2 → {total_peaks} peak moments extracted across {len(mapped_blocks)} blocks")

    # Map Pass 2 peaks to word timestamps
    raw_segments: list[dict] = []
    seg_id = 1
    for block, peak_texts in zip(mapped_blocks, p2_peaks_per_block):
        block_search_start = block["start_idx"]
        for peak_text in peak_texts:
            # Search within this block's range first
            result = _find_segment_in_words(
                peak_text, words,
                search_start_idx=block["start_idx"],
                search_end_idx=block["end_idx"] + 20,  # small overshoot allowed
            )
            if not result:
                # Fallback: search globally from block start
                result = _find_segment_in_words(peak_text, words, block["start_idx"])
            if result:
                start_s, end_s, start_idx, end_idx = result
                dur = end_s - start_s
                raw_segments.append({
                    "id": seg_id,
                    "label": f"K{seg_id:02d}",
                    "type": output_type,
                    "in": _fmt_tc(start_s),
                    "out": _fmt_tc(end_s),
                    "in_seconds": round(start_s, 3),
                    "out_seconds": round(end_s, 3),
                    "duration": round(dur, 3),
                    "text": peak_text[:200],
                    "include_in_export": True,
                    "note": f"Auto [{OUTPUT_TYPE_META.get(output_type, {}).get('label', output_type)}]",
                    "timeline_start": 0.0,
                    "timeline_end": 0.0,
                })
                block_search_start = max(0, end_idx - 5)
                seg_id += 1
            else:
                cb(f"⚠ Pass 2: Could not map peak: {peak_text[:60]}...")

    if not raw_segments:
        return False, "Pass 2: Could not map any peak moments to timestamps.", {}

    total_raw_dur = sum(s["duration"] for s in raw_segments)
    cb(f"Pass 2 → {len(raw_segments)} segments, {total_raw_dur:.0f}s total")

    # ══════════════════════════════════════════════════════
    # PASS 3: Quality review
    # ══════════════════════════════════════════════════════
    cb("Pass 3 — Quality review (removing redundancy, checking flow)...")
    p3_prompt = _p3_prompt(raw_segments, output_type, target_duration_sec)
    p3_response = client.models.generate_content(model=GEMINI_MODEL, contents=p3_prompt)
    p3_result = _p3_parse(p3_response.text)

    if p3_result and "approved" in p3_result:
        approved_ids = set(p3_result.get("approved", []))
        removed_ids = set(p3_result.get("removed", []))
        reasons = p3_result.get("removal_reasons", {})
        flow_note = p3_result.get("flow_note", "")

        final_segments = [s for s in raw_segments if s["id"] in approved_ids]

        for seg in raw_segments:
            if seg["id"] in removed_ids:
                reason = reasons.get(str(seg["id"]), "Removed by quality review")
                cb(f"  ✕ Removed K{seg['id']:02d}: {reason}")

        if flow_note:
            cb(f"  📝 Flow note: {flow_note}")

        if not final_segments:
            cb("⚠ Pass 3 removed all segments — reverting to Pass 2 results")
            final_segments = raw_segments
        else:
            cb(f"Pass 3 → {len(final_segments)} segments approved (removed {len(raw_segments) - len(final_segments)})")
    else:
        cb("⚠ Pass 3: Could not parse review — using Pass 2 results")
        final_segments = raw_segments

    # Re-number segments sequentially
    for i, seg in enumerate(final_segments, 1):
        seg["id"] = i
        seg["label"] = f"K{i:02d}"

    # ── Apply mouth-safe padding ─────────────────────────
    final_segments = _apply_mouth_safe_padding(final_segments, words)
    cb(f"Applied mouth-safe padding (80ms head, 100ms tail)")

    # ── Save markers.json ────────────────────────────────
    timeline_cursor = final_segments[-1]["timeline_end"] if final_segments else 0.0
    meta_label = OUTPUT_TYPE_META.get(output_type, {}).get("label", output_type)

    markers = {
        "output_type": output_type,
        "output_type_label": meta_label,
        "total_segments": len(final_segments),
        "total_duration": round(timeline_cursor, 3),
        "questions": [
            {
                "id": "AUTO",
                "question": f"[{meta_label}] 3-pass analyzed segments",
                "best_take_label": final_segments[0]["label"] if final_segments else "",
                "segments": final_segments,
            }
        ],
    }

    os.makedirs(Path(markers_json_path).parent, exist_ok=True)
    with open(markers_json_path, "w", encoding="utf-8") as f:
        json.dump(markers, f, ensure_ascii=False, indent=2)

    total_min = timeline_cursor / 60
    msg = (
        f"✓ Analysis complete: {len(final_segments)} segments, "
        f"{timeline_cursor:.1f}s ({total_min:.1f} min) of {meta_label}"
    )
    cb(msg)

    return True, msg, {"segments": len(final_segments), "duration": timeline_cursor}
