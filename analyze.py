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


def _get_model() -> str:
    """Always read current model from env — supports real-time hot-swap."""
    load_dotenv(override=True)
    return os.getenv("GEMINI_MODEL", "gemini-3-flash-preview")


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

    total_block_dur = sum(b["end_s"] - b["start_s"] for b in blocks)
    blocks_text = ""
    for i, b in enumerate(blocks, 1):
        dur = b["end_s"] - b["start_s"]
        # Duration budget per block (proportional to block size)
        budget = (dur / total_block_dur * target_duration_sec) if total_block_dur > 0 else target_duration_sec / len(blocks)
        blocks_text += f"\n=== BLOCK {i:02d} ({dur:.0f}s, budget≈{budget:.0f}s) ===\n{b['text']}\n"

    return f"""Bạn là video editor chuyên nghiệp. Đây là BƯỚC 2: Trích xuất đoạn trả lời hoàn chỉnh.

Loại output: **{meta['label']}**
TARGET DURATION: Khoảng {target_min}m{target_sec:02d}s tổng cộng.
Mỗi BLOCK có budget riêng (ghi trong tiêu đề). Hãy giữ đủ nội dung đạt budget đó.

NỘI DUNG CẦN GIỮ — {meta['label']}:
{meta['keep_desc']}

CÁCH CHỌN — QUAN TRỌNG:
- Giữ ĐOẠN TRẢ LỜI HOÀN CHỈNH có context (mở đầu) → nội dung chính → kết ý
- KHÔNG chỉ lấy 1-2 câu highlight đơn lẻ — video cần đoạn có đầu có đuôi tự nhiên
- Có thể lấy nhiều đoạn liên tiếp trong 1 block nếu chúng liên kết nhau
- Nếu block ngắn (<30s) → giữ toàn bộ nếu phù hợp output type

KHÔNG LẤY:
- Câu hỏi của interviewer
- Đoạn filler rõ ràng (ừm ờ lặp lại > 5 lần liên tiếp)
- Đoạn lặp lại ý đã nói ở block khác

C CÁC BLOCK NỘI DUNG:
{blocks_text}

NHIỆM VỤ:
Với TỪNG BLOCK, chọn một hoặc nhiều đoạn trả lời hoàn chỉnh, bao quanh bằng [KEEP]...[/KEEP].
Mỗi [KEEP] là 1 đoạn liên tục (nhiều câu), đủ ngữ cảnh để người xem hiểu.
Nếu cả block không phù hợp output type, để trống.
QUAN TRỌNG: Copy text GỐC CHÍNH XÁC từ block, KHÔNG sửa gì.

Output format:
=== BLOCK 01 ===
[KEEP]đoạn trả lời hoàn chỉnh từ block 1, có thể nhiều câu[/KEEP]
[KEEP]đoạn khác trong block 1 nếu cần[/KEEP]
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
    min_keep_dur = target_duration_sec * 0.7  # duration guard: keep at least 70% of target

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
Duration tối thiểu cần giữ: {min_keep_dur:.0f}s (70% target) — KHÔNG được cắt xuống dưới mức này

DANH SÁCH CLIPS HIỆN TẠI:
{seg_list}

TIÊU CHÍ REVIEW (theo thứ tự ưu tiên):
1. LOẠI TRÙNG LẶP: Nếu 2 clips nói cùng ý → giữ clip đầy đủ hơn, bỏ clip còn lại
2. LOẠI LAN MAN: Clip hoàn toàn không liên quan output type → bỏ
3. ĐẢM BẢO DURATION: Tổng clips giữ lại phải >= {min_keep_dur:.0f}s. Nếu sau loại trùng/lan man mà còn thiếu → GIỮ LẠI thêm clips có giá trị nhất
4. SẮP XẾP MẠC LẠC: Sắp xếp các clips theo thứ tự kể chuyện tự nhiên:
   → Mở đầu (giới thiệu bản thân, bối cảnh)
   → Phát triển (hành trình, thử thách, quá trình)
   → Cao trào (kết quả, cảm xúc đỉnh, khoảnh khắc đáng nhớ)
   → Kết (lời khuyên, cảm ơn, lời nhắn)

QUAN TRỌNG: "approved" phải là list có THỨ TỰ — thứ tự trong list = thứ tự xuất hiện trong video.

Trả về JSON hợp lệ (KHÔNG có markdown, KHÔNG giải thích bên ngoài JSON):
{{
  "approved": [3, 1, 5, 2, 4],
  "removed": [6, 7],
  "removal_reasons": {{
    "6": "Lặp ý với clip 3",
    "7": "Lan man, không liên quan"
  }},
  "reorder_note": "Clip 3 làm mở đầu (giới thiệu) → 1, 5 phát triển → 2, 4 cao trào và kết",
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
# A8: Chunked transcript for long content
# ─────────────────────────────────────────────────────────

CHUNK_SIZE = 6000    # chars per chunk
CHUNK_OVERLAP = 400  # overlap between chunks

def _chunk_transcript(transcript: str) -> list[str]:
    """Split transcript into overlapping chunks if too long."""
    if len(transcript) <= CHUNK_SIZE:
        return [transcript]
    chunks = []
    start = 0
    while start < len(transcript):
        end = min(start + CHUNK_SIZE, len(transcript))
        # Try to break at sentence boundary
        if end < len(transcript):
            for sep in [". ", "? ", "! ", "\n"]:
                idx = transcript.rfind(sep, start + CHUNK_SIZE // 2, end)
                if idx != -1:
                    end = idx + len(sep)
                    break
        chunks.append(transcript[start:end])
        start = end - CHUNK_OVERLAP if end < len(transcript) else end
    return chunks


def _p1_prompt_chunked(chunk: str, chunk_idx: int, total_chunks: int,
                        output_type: str, glossary: str = "",
                        questions_context: str = "") -> str:
    """Wrap _p1_prompt for chunked processing."""
    chunk_header = ""
    if total_chunks > 1:
        chunk_header = f"\n[Đây là phần {chunk_idx+1}/{total_chunks} của transcript]\n"
    from analyze import _p1_prompt  # local import to avoid circular
    base = _p1_prompt(chunk, output_type, glossary, questions_context)
    return base.replace("TOÀN BỘ TRANSCRIPT:", f"TRANSCRIPT (phần {chunk_idx+1}/{total_chunks}):")


# ─────────────────────────────────────────────────────────
# A6: Pass 4 — Self-evaluation
# ─────────────────────────────────────────────────────────

def _p4_prompt(final_segments: list[dict], output_type: str,
               target_duration_sec: int, flow_note: str = "") -> str:
    meta = OUTPUT_TYPE_META.get(output_type, OUTPUT_TYPE_META["highlight"])
    total_dur = sum(s["duration"] for s in final_segments)
    total_min = int(total_dur // 60)
    total_s = total_dur % 60
    target_min = target_duration_sec // 60
    target_s = target_duration_sec % 60

    seg_list = ""
    for s in final_segments:
        seg_list += f"[{s['label']}] ({s['duration']:.1f}s): \"{s['text'][:100]}...\"\n"

    return f"""Bạn là chuyên gia đánh giá chất lượng video. Hãy đánh giá kết quả edit sau.

Loại output: **{meta['label']}**
Target: {target_min}m{target_s:02d}s | Thực tế: {total_min}m{total_s:.0f}s ({len(final_segments)} clips)
{f'Nhận xét flow từ Pass 3: "{flow_note}"' if flow_note else ''}

DANH SÁCH CLIPS CUỐI CÙNG:
{seg_list}

TIÊU CHÍ ĐÁNH GIÁ:
1. flow_score (1-10): Các clip có kết nối mạch lạc, kể được câu chuyện không?
2. coverage_score (1-10): Nội dung đã đủ để người xem hiểu được câu chuyện đầy đủ không?
3. emotion_score (1-10): Có các khoảnh khắc cảm xúc, đáng nhớ không?
4. duration_ok (true/false): Thời lượng có gần target (trong ±30%) không?
5. overall_score (1-10): Tổng thể
6. issues: Danh sách các vấn đề cụ thể (nếu có)
7. suggestions: Đề xuất cải thiện cụ thể (nếu có)

Trả về JSON hợp lệ (KHÔNG markdown):
{{
  "overall_score": 8,
  "flow_score": 9,
  "coverage_score": 7,
  "emotion_score": 8,
  "duration_ok": true,
  "issues": ["Thiếu đoạn kết, video kết thúc đột ngột"],
  "suggestions": ["Thêm K05 để có câu kết tự nhiên hơn"],
  "summary": "Video có flow tốt, cảm xúc rõ ràng. Chỉ cần thêm đoạn kết."
}}"""


def _p4_parse(gemini_output: str) -> Optional[dict]:
    """Parse Pass 4 evaluation JSON."""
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
# Main pipeline
# ─────────────────────────────────────────────────────────

def run_analyze(
    words_json_path: str,
    output_type: str,
    markers_json_path: str,
    glossary: str = "",
    questions_context: str = "",
    target_duration_sec: int = 210,
    progress_callback=None,
) -> tuple[bool, str, dict]:
    """
    4-Pass analysis pipeline:
      Pass 1 → detect broad content blocks (chunked for long transcripts)
      Pass 2 → extract full answer segments with duration budget
      Pass 3 → quality review + narrative reorder + duration guard
      Pass 4 → self-evaluation score and suggestions
    Returns (success, message, result_dict)
    """
    from google import genai

    def cb(msg):
        if progress_callback:
            progress_callback(msg)

    def _call_gemini(client, model_name: str, prompt: str, label: str):
        """Wrapper with error boundary (B2)."""
        try:
            resp = client.models.generate_content(model=model_name, contents=prompt)
            return resp.text
        except Exception as e:
            cb(f"⚠ {label} Gemini error: {str(e)[:120]}")
            return None

    # ── Load words ──────────────────────────────────────────
    if not os.path.exists(words_json_path):
        return False, f"words.json not found: {words_json_path}", {}

    try:
        with open(words_json_path, encoding="utf-8") as f:
            words_data = json.load(f)
    except Exception as e:
        return False, f"Failed to read words.json: {e}", {}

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

    model_name = _get_model()  # B4: realtime read
    client = genai.Client()
    cb(f"Using model: {model_name}")

    # ══════════════════════════════════════════════════════
    # PASS 1: Detect content blocks (A8: chunked if long)
    # ══════════════════════════════════════════════════════
    cb("Pass 1 — Detecting content blocks...")
    chunks = _chunk_transcript(transcript)
    if len(chunks) > 1:
        cb(f"  Transcript is long ({len(transcript)} chars) → splitting into {len(chunks)} chunks")

    p1_texts: list[str] = []
    for ci, chunk in enumerate(chunks):
        if len(chunks) > 1:
            prompt = _p1_prompt(chunk, output_type, glossary, questions_context).replace(
                "TOÀN BỘ TRANSCRIPT:", f"TRANSCRIPT (phần {ci+1}/{len(chunks)}):"
            )
        else:
            prompt = _p1_prompt(chunk, output_type, glossary, questions_context)

        raw = _call_gemini(client, model_name, prompt, f"Pass 1 chunk {ci+1}")
        if raw:
            p1_texts.extend(_p1_parse(raw))

    # Dedup overlapping blocks from chunk overlap
    seen = set()
    deduped = []
    for t in p1_texts:
        key = t[:60].strip()
        if key not in seen:
            seen.add(key)
            deduped.append(t)
    p1_texts = deduped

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
    # PASS 2: Extract full answer segments (A4: duration budget)
    # ══════════════════════════════════════════════════════
    cb(f"Pass 2 — Extracting answer segments (target: {target_duration_sec//60}m{target_duration_sec%60:02d}s)...")
    p2_prompt = _p2_prompt(mapped_blocks, output_type, target_duration_sec)
    p2_raw = _call_gemini(client, model_name, p2_prompt, "Pass 2")
    if not p2_raw:
        return False, "Pass 2: Gemini API error", {}

    p2_peaks_per_block = _p2_parse(p2_raw, len(mapped_blocks))
    total_peaks = sum(len(p) for p in p2_peaks_per_block)
    cb(f"Pass 2 → {total_peaks} segments extracted across {len(mapped_blocks)} blocks")

    # Map Pass 2 segments to word timestamps
    raw_segments: list[dict] = []
    seg_id = 1
    for block, peak_texts in zip(mapped_blocks, p2_peaks_per_block):
        for peak_text in peak_texts:
            result = _find_segment_in_words(
                peak_text, words,
                search_start_idx=block["start_idx"],
                search_end_idx=block["end_idx"] + 20,
            )
            if not result:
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
                seg_id += 1
            else:
                cb(f"⚠ Pass 2: Could not map segment: {peak_text[:60]}...")

    if not raw_segments:
        return False, "Pass 2: Could not map any segments to timestamps.", {}

    total_raw_dur = sum(s["duration"] for s in raw_segments)
    cb(f"Pass 2 → {len(raw_segments)} segments, {total_raw_dur:.0f}s total")

    # ══════════════════════════════════════════════════════
    # PASS 3: Quality review + reorder (A3) + duration guard (A4)
    # ══════════════════════════════════════════════════════
    cb("Pass 3 — Quality review + narrative reorder...")
    p3_prompt_text = _p3_prompt(raw_segments, output_type, target_duration_sec)
    p3_raw = _call_gemini(client, model_name, p3_prompt_text, "Pass 3")
    p3_result = _p3_parse(p3_raw) if p3_raw else None

    flow_note = ""
    if p3_result and "approved" in p3_result:
        # A3: ordered list → use order for reordering
        approved_ids_ordered: list[int] = p3_result.get("approved", [])
        removed_ids = set(p3_result.get("removed", []))
        reasons = p3_result.get("removal_reasons", {})
        flow_note = p3_result.get("flow_note", "")
        reorder_note = p3_result.get("reorder_note", "")

        seg_by_id = {s["id"]: s for s in raw_segments}
        final_segments = [seg_by_id[i] for i in approved_ids_ordered if i in seg_by_id]

        for seg in raw_segments:
            if seg["id"] in removed_ids:
                reason = reasons.get(str(seg["id"]), "Removed by quality review")
                cb(f"  ✕ Removed K{seg['id']:02d}: {reason}")

        if reorder_note:
            cb(f"  🔀 Reorder: {reorder_note}")
        if flow_note:
            cb(f"  📝 Flow: {flow_note}")

        # A4: Duration guard — if too short, add back segments from raw
        final_dur = sum(s["duration"] for s in final_segments)
        min_dur = target_duration_sec * 0.7
        if final_dur < min_dur:
            cb(f"  ⚠ Duration guard: {final_dur:.0f}s < {min_dur:.0f}s (70% target) — adding back segments")
            approved_set = {s["id"] for s in final_segments}
            extras = [s for s in raw_segments if s["id"] not in approved_set and s["id"] not in removed_ids]
            extras.sort(key=lambda s: s["duration"], reverse=True)
            for extra in extras:
                if final_dur >= min_dur:
                    break
                final_segments.append(extra)
                final_dur += extra["duration"]
                cb(f"    + Added back K{extra['id']:02d} ({extra['duration']:.0f}s)")
            # Re-sort by original source position
            final_segments.sort(key=lambda s: s["in_seconds"])

        if not final_segments:
            cb("⚠ Pass 3 removed all segments — reverting to Pass 2 results")
            final_segments = raw_segments
        else:
            cb(f"Pass 3 → {len(final_segments)} segments approved, reordered for narrative flow")
    else:
        cb("⚠ Pass 3: Could not parse review — using Pass 2 results")
        final_segments = raw_segments

    # Re-number segments sequentially after reorder
    for i, seg in enumerate(final_segments, 1):
        seg["id"] = i
        seg["label"] = f"K{i:02d}"

    # B5: Apply mouth-safe padding (fixed: use updated out_seconds of previous seg)
    final_segments = _apply_mouth_safe_padding(final_segments, words)
    cb("Applied mouth-safe padding")

    # ══════════════════════════════════════════════════════
    # PASS 4: Self-evaluation (A6)
    # ══════════════════════════════════════════════════════
    cb("Pass 4 — Self-evaluation...")
    p4_prompt_text = _p4_prompt(final_segments, output_type, target_duration_sec, flow_note)
    p4_raw = _call_gemini(client, model_name, p4_prompt_text, "Pass 4")
    eval_result = _p4_parse(p4_raw) if p4_raw else None

    if eval_result:
        score = eval_result.get("overall_score", "?")
        summary = eval_result.get("summary", "")
        issues = eval_result.get("issues", [])
        cb(f"  ⭐ Eval score: {score}/10 — {summary}")
        for issue in issues:
            cb(f"  ⚠ Issue: {issue}")
        for sug in eval_result.get("suggestions", []):
            cb(f"  💡 Suggestion: {sug}")
    else:
        cb("  ⚠ Pass 4: Could not parse evaluation")
        eval_result = {}

    # ── Build markers.json (A5: clean structure) ─────────
    timeline_cursor = final_segments[-1]["timeline_end"] if final_segments else 0.0
    meta_label = OUTPUT_TYPE_META.get(output_type, {}).get("label", output_type)

    markers = {
        "output_type": output_type,
        "output_type_label": meta_label,
        "total_segments": len(final_segments),
        "total_duration": round(timeline_cursor, 3),
        "eval": eval_result,
        "questions": [
            {
                "id": "MASTER",
                "question": f"[{meta_label}] Auto-analyzed — {len(final_segments)} clips, {timeline_cursor:.0f}s",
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
        f"{timeline_cursor:.1f}s ({total_min:.1f} min) — "
        f"Eval: {eval_result.get('overall_score', '?')}/10"
    )
    cb(msg)

    return True, msg, {
        "segments": len(final_segments),
        "duration": timeline_cursor,
        "eval": eval_result,
    }


# ─── New Workflow: Script Proposal & Precise Cut ───────────

def run_propose_script(
    words_json_path: str,
    output_type: str,
    script_out_path: str,
    glossary: str = "",
    questions_context: str = "",
    target_duration_sec: int = 210,
    progress_callback=None,
) -> tuple[bool, str]:
    from google import genai
    import json
    
    def cb(msg):
        if progress_callback:
            progress_callback(msg)

    if not os.path.exists(words_json_path):
        return False, f"Not found: {words_json_path}"

    with open(words_json_path, "r", encoding="utf-8") as f:
        words_data = json.load(f)

    words = []
    if isinstance(words_data, list):
        words = words_data
    elif isinstance(words_data, dict):
        for seg in words_data.get("segments", []):
            words.extend(seg.get("words", []))

    if not words:
        return False, "words.json rỗng"

    transcript = " ".join(w["word"] for w in words)
    cb(f"Loaded {len(words)} words ({len(transcript)} chars)")
    
    model_name = _get_model()
    cb(f"Using model: {model_name}")
    client = genai.Client()
    
    meta = OUTPUT_TYPE_META.get(output_type, OUTPUT_TYPE_META["highlight"])
    target_min = target_duration_sec // 60
    
    prompt = f"""Bạn là một chuyên gia biên tập video tài liệu/testimonial và chuyên gia marketing.
Nhiệm vụ 1: Đọc transcript raw dưới đây, sửa các lỗi nhận dạng giọng nói, và đề xuất MỘT KỊCH BẢN CẮT DỰNG CHI TIẾT.
Nhiệm vụ 2: Dựa vào kịch bản vừa tạo, hãy viết NỘI DUNG MARKETING để đăng YouTube/Tiktok.

Mục tiêu thời lượng: Khoảng {target_min} phút.
Loại nội dung: {meta['label']}
Mô tả loại nội dung: Ưu tiên giữ lại {meta['keep_desc']}

=== YÊU CẦU NHIỆM VỤ 1 (KỊCH BẢN) ===
1. Mở bài (Hook): Khoảnh khắc thu hút nhất.
2. Các phần phát triển (với các câu hỏi cụ thể, chỉ chọn 4-5 câu hỏi chắt lọc nhất).
3. Kết luận (Lời khuyên / Cảm ơn).

Format cho mỗi phần:
### Phần [Tên phần]
**Câu hỏi / Context:** [Câu hỏi hoặc ngữ cảnh]
**Nội dung giữ lại (Chính xác từng chữ từ transcript sau khi đã sửa lỗi typo):**
"[Trích dẫn nội dung]"

LƯU Ý KỊCH BẢN: 
- Trích dẫn phải đủ dài để tạo thành một câu trả lời hoàn chỉnh. Không cắt vụn.
- Vẫn có thể lược bỏ các đoạn à ừ, lan man trong trích dẫn, dùng dấu [...] để biểu thị đoạn bị cắt đi.

=== YÊU CẦU NHIỆM VỤ 2 (MARKETING) ===
Sau khi kết thúc kịch bản, HÃY IN RA ĐÚNG CHUỖI NÀY:
"=== MARKETING CONTENT ==="
Và viết tiếp nội dung sau:
- TIÊU ĐỀ CLIP: [Gợi ý 1 tiêu đề giật tít, hấp dẫn]
- THUMBNAIL TEXT: [3-5 chữ ngắn gọn để in lên hình thumbnail]
- YOUTUBE DESCRIPTION: [Đoạn mô tả ngắn gọn về câu chuyện trong clip]
- HASHTAGS: [Kèm theo các hashtag phù hợp, bắt buộc có #INEC #duhocINEC. Ví dụ: #DuhocHaLan #HocBongHAN #INEC #duhocINEC #Duhocsinh #HanUniversity]

TỪ KHÓA / TÊN RIÊNG: {glossary}
NGỮ CẢNH: {questions_context}

TRANSCRIPT:
{transcript}
"""

    try:
        response = client.models.generate_content(model=model_name, contents=prompt)
        full_text = response.text
        
        parts = full_text.split("=== MARKETING CONTENT ===")
        script_text = parts[0].strip()
        desc_text = parts[1].strip() if len(parts) > 1 else ""
        
        with open(script_out_path, "w", encoding="utf-8") as f:
            f.write(script_text)
            
        if desc_text:
            desc_path = os.path.join(os.path.dirname(script_out_path), "desc.txt")
            with open(desc_path, "w", encoding="utf-8") as f:
                f.write(desc_text)
            
        cb("Kịch bản và nội dung Marketing đã được tạo thành công.")
        return True, "Thành công"
    except Exception as e:
        cb(f"Lỗi: {e}")
        return False, str(e)


def run_precise_cut(
    script_path: str,
    words_json_path: str,
    markers_json_path: str,
    progress_callback=None,
) -> tuple[bool, str, dict]:
    from google import genai
    import json
    import re
    
    def cb(msg):
        if progress_callback:
            progress_callback(msg)

    if not os.path.exists(script_path) or not os.path.exists(words_json_path):
        return False, "Thiếu file kịch bản hoặc words.json", {}

    with open(script_path, "r", encoding="utf-8") as f:
        script_text = f.read()

    with open(words_json_path, "r", encoding="utf-8") as f:
        words_data = json.load(f)
    
    words = []
    if isinstance(words_data, list):
        words = words_data
    elif isinstance(words_data, dict):
        for seg in words_data.get("segments", []):
            words.extend(seg.get("words", []))

    if not words:
        return False, "words.json rỗng", {}

    # Build a "Master Timeline Transcript" for the Editor persona
    timeline_parts = []
    for i, w in enumerate(words):
        word_text = w["word"].strip()
        if not word_text: continue
        if i % 10 == 0:
            timeline_parts.append(f"\n[{i}]")
        timeline_parts.append(word_text)
    
    master_transcript = " ".join(timeline_parts)
    cb(f"Prepared Master Timeline: {len(words)} words for Editorial Review.")
    
    model_name = _get_model()
    cb(f"Using model: {model_name} (Expert Editor Persona)...")
    client = genai.Client()
    
    prompt = f"""Bạn là một **Expert Documentary & Testimonial Editor**. 
Nhiệm vụ của bạn không chỉ là "tìm từ", mà là **"biên tập kịch bản thành những đoạn cắt thực tế"** dựa trên file raw transcript.

=== NGUYÊN LIỆU THÔ (TRANSCRIPT CÓ ĐÁNH CHỈ MỤC) ===
Transcript dưới đây có các chỉ mục [index] để bạn xác định vị trí chính xác trong file words.json.
{master_transcript}

=== KỊCH BẢN MỤC TIÊU ===
Đây là kịch bản bạn (hoặc đồng nghiệp) đã đề xuất. Nó đã được biên tập lại cho mượt mà, nhưng bây giờ bạn cần đối chiếu với thực tế transcript để thực hiện các cú cắt (cuts).
{script_text}

=== NHIỆM VỤ BIÊN TẬP ===
1. **Đọc hiểu sâu kịch bản:** Hiểu ý đồ của từng phần (Hook, Phát triển, Kết).
2. **Đối chiếu thông minh:** Tìm trong Transcript gốc đoạn hội thoại tương ứng. 
   - KHÔNG chỉ khớp chữ (string match), mà hãy khớp **ý nghĩa**. 
   - Nếu kịch bản sửa lỗi chính tả (typo), bạn phải nhận ra từ gốc trong transcript.
3. **Quyết định điểm cắt (Editorial Decision):**
   - Loại bỏ các từ thừa (à, ừ, dạ, thì...) ở đầu câu nếu chúng làm yếu cú cắt.
   - Nếu trích dẫn có dấu `[...]`, hãy cắt bỏ đoạn đó trong transcript bằng cách tạo 2 segments riêng biệt.
   - Đảm bảo mỗi segment là một "ý hoàn chỉnh", không bị cụt.

=== ĐỊNH DẠNG ĐẦU RA (JSON ONLY) ===
Trả về mảng JSON các segments. 
Mỗi segment cần có `justification` (giải thích tại sao bạn chọn điểm cắt này về mặt nội dung/cảm xúc).

```json
[
  {{
    "id": "K01",
    "topic": "Tên phần/Câu hỏi",
    "start_index": 120,
    "end_index": 145,
    "justification": "Bắt đầu ngay từ 'Trong giờ dạy Văn' để vào thẳng vấn đề, bỏ qua đoạn 'Dạ thì' lan man phía trước.",
    "text_preview": "Trong giờ dạy văn thì em mới..."
  }}
]
```

LƯU Ý: `start_index` và `end_index` phải là số nguyên khớp với [index] trong transcript. Hãy cực kỳ cẩn thận với chỉ mục để đảm bảo không bị mất từ quan trọng.
"""

    try:
        response = client.models.generate_content(model=model_name, contents=prompt)
        raw = response.text
        
        # Parse JSON
        text = raw.strip()
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        match = re.search(r"\[\s*\{.*\}\s*\]", text, re.DOTALL)
        if match:
            segments_json = json.loads(match.group())
        else:
            segments_json = json.loads(text)
            
        final_segments = []
        for i, seg in enumerate(segments_json):
            s_idx = seg.get("start_index")
            e_idx = seg.get("end_index")
            
            if s_idx is not None and e_idx is not None and 0 <= s_idx < len(words) and 0 <= e_idx < len(words):
                s_idx = int(s_idx)
                e_idx = int(e_idx)
                if s_idx > e_idx: continue
                
                start_time = words[s_idx]["start"]
                end_time = words[e_idx]["end"]
                duration = end_time - start_time
                actual_text = " ".join(w["word"] for w in words[s_idx:e_idx+1])
                
                just = seg.get("justification", "")
                cb(f"  🎬 {seg['id']}: {just[:80]}...")
                
                final_segments.append({
                    "id": f"K{len(final_segments)+1:02d}",
                    "topic": seg.get("topic", f"Phần {i+1}"),
                    "label": f"K{len(final_segments)+1:02d}",
                    "note": actual_text,
                    "in_seconds": start_time,
                    "out_seconds": end_time,
                    "in": _fmt_tc(start_time),
                    "out": _fmt_tc(end_time),
                    "duration": duration,
                    "include_in_export": True,
                    "type": "best_take",
                })
        
        cb(f"Map thành công {len(final_segments)} segments với tư duy biên tập.")
        
        # Group segments by topic to form sequences (Questions)
        questions = []
        topic_to_q = {}
        
        cursor = 0.0
        for i, s in enumerate(final_segments):
            s["id"] = f"K{i+1:02d}"
            s["label"] = f"K{i+1:02d}"
            s["timeline_start"] = cursor
            cursor += s["duration"]
            s["timeline_end"] = cursor
            
            topic = s.get("topic", f"Phần {i+1}")
            
            if topic not in topic_to_q:
                q_id = f"Q{len(questions)+1:02d}"
                q = {
                    "id": q_id,
                    "question": topic,
                    "best_take_label": s["label"],
                    "segments": []
                }
                questions.append(q)
                topic_to_q[topic] = q
            
            topic_to_q[topic]["segments"].append(s)
            
        markers = {
            "questions": questions,
        }

        os.makedirs(os.path.dirname(markers_json_path), exist_ok=True)
        with open(markers_json_path, "w", encoding="utf-8") as f:
            json.dump(markers, f, ensure_ascii=False, indent=2)
            
        total_dur = sum(s["duration"] for s in final_segments)
        return True, "Thành công", {"segments": len(final_segments), "duration": total_dur}
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        cb(f"Lỗi biên tập: {str(e)}")
        return False, str(e), {}
