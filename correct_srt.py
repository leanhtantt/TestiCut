"""
correct_srt.py — Phase 2: LLM correction of raw SRT.

CRITICAL: LLM must return EXACTLY the same number of entries.
Only text content is corrected. Timestamps are NEVER changed.
"""
import os
from google import genai
from pathlib import Path
from dotenv import load_dotenv

from utils.srt_parser import parse_srt_file, entries_to_srt, validate_entry_count, write_srt, SRTEntry
from typing import List, Optional

load_dotenv(override=True)

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3-flash-preview")
CHUNK_SIZE = 60  # entries per LLM call


def _build_correction_prompt(
    srt_chunk: str,
    chunk_num: int,
    total_chunks: int,
    glossary: str = "",
    questions_context: str = "",
) -> str:
    """Build a context-rich correction prompt for Gemini."""

    glossary_block = ""
    if glossary.strip():
        terms = [t.strip() for t in glossary.split(",") if t.strip()]
        glossary_block = f"""
TỪ KHÓA / TÊN RIÊNG (phải viết đúng chính xác như sau):
{chr(10).join(f"  - {t}" for t in terms)}
"""

    questions_block = ""
    if questions_context.strip():
        questions_block = f"""
DANH SÁCH CÂU HỎI PHỎNG VẤN (để Gemini hiểu ngữ cảnh và nhận diện câu hỏi của interviewer):
{questions_context.strip()}
"""

    return f"""Bạn là editor phụ đề tiếng Việt chuyên nghiệp. Đây là phần {chunk_num}/{total_chunks} của subtitle từ buổi phỏng vấn học sinh du học được nhận dạng tự động bằng Whisper.
{glossary_block}{questions_block}
LUẬT BẮT BUỘC (vi phạm = thất bại):
1. Trả về ĐÚNG số lượng entry như input — KHÔNG thêm, KHÔNG xóa, KHÔNG gộp
2. KHÔNG thay đổi số thứ tự (index) của bất kỳ entry nào
3. KHÔNG thay đổi timestamp (timecode) của bất kỳ entry nào
4. Chỉ sửa TEXT nếu có lỗi chính tả / nhận dạng sai rõ ràng
5. Giữ nguyên filler words: ừm, ờ, à, dạ, thì, mà,...

NHIỆM VỤ BỔ SUNG (không ảnh hưởng số entry):
- Nếu một entry là câu hỏi của interviewer (nghe mờ vì không đeo mic), thêm chú thích "[Câu hỏi]" ở đầu text
- Nếu một entry có vẻ là hallucination (text vô nghĩa, không liên quan phỏng vấn như "Hãy subscribe kênh...", "Like và share..."), thêm "[NOISE]" ở đầu text — KHÔNG XÓA entry
- Nếu nhận ra tên riêng trong danh sách từ khóa bị viết sai, sửa lại đúng

VÍ DỤ SỬA ĐÚNG:
  Sai: "tôi thíc sản fẩm nay lắm"    → "tôi thích sản phẩm này lắm"
  Sai: "trường Mác-qui-ri"            → "trường Macquarie"
  Hallucination: "Hãy subscribe kênh" → "[NOISE] Hãy subscribe kênh"
  Câu hỏi: "điều gì khiến em chọn úc" → "[Câu hỏi] Điều gì khiến em chọn Úc"

Trả về ĐÚNG định dạng SRT gốc, không thêm giải thích hay markdown.

--- SRT INPUT ---
{srt_chunk}
--- END INPUT ---"""


def _build_summary_prompt(full_srt: str, glossary: str = "", questions_context: str = "") -> str:
    glossary_note = f"\nTên riêng quan trọng: {glossary}" if glossary.strip() else ""
    questions_note = f"\nCâu hỏi phỏng vấn:\n{questions_context}" if questions_context.strip() else ""

    return f"""Đọc toàn bộ transcript buổi phỏng vấn học sinh du học dưới đây và tóm tắt:
1. Người được phỏng vấn là ai? (tên, trường cũ, trường đại học, ngành học)
2. Lý do chọn du học Úc / trường Macquarie
3. Quá trình chuẩn bị (bằng cấp, IELTS, GPA...)
4. Điểm nổi bật / câu trả lời hay nhất nên dùng trong video
5. Các đoạn nên trim (câu hỏi, filler nặng, lặp lại)
{glossary_note}{questions_note}

Trả lời bằng tiếng Việt, ngắn gọn (dưới 400 từ).

--- TRANSCRIPT ---
""" + full_srt


def _parse_llm_srt_response(response_text: str, expected_count: int) -> Optional[List[SRTEntry]]:
    """
    Parse LLM SRT response. Returns None if entry count doesn't match.
    """
    from utils.srt_parser import parse_srt
    text = response_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(lines[1:-1]) if lines[-1].strip() == "```" else "\n".join(lines[1:])

    entries = parse_srt(text)
    if len(entries) != expected_count:
        return None
    return entries


def correct_srt(
    raw_srt_path: str,
    corrected_srt_path: str,
    summary_path: str,
    glossary: str = "",
    questions_context: str = "",
    progress_callback=None,
) -> tuple[bool, str]:
    """
    Phase 2 full pipeline:
    1. Parse raw.srt
    2. Send to Gemini in chunks — with glossary + question context
    3. Gemini: fixes typos, tags [NOISE] / [Câu hỏi], writes proper nouns correctly
    4. Validate entry count (strict)
    5. Save corrected.srt + summary.txt

    Returns: (success, message)
    """
    if not os.path.exists(raw_srt_path):
        return False, f"raw.srt not found: {raw_srt_path}"

    raw_entries = parse_srt_file(raw_srt_path)
    total = len(raw_entries)

    if total == 0:
        return False, "raw.srt is empty or invalid"

    if progress_callback:
        progress_callback(f"Loaded {total} SRT entries → {(total + CHUNK_SIZE - 1) // CHUNK_SIZE} chunks")
        if glossary.strip():
            progress_callback(f"Glossary: {glossary[:80]}{'...' if len(glossary) > 80 else ''}")
        if questions_context.strip():
            q_count = len([l for l in questions_context.splitlines() if l.strip()])
            progress_callback(f"Question context: {q_count} line(s) provided")

    load_dotenv(override=True)
    model_name = os.getenv("GEMINI_MODEL", "gemini-3-flash-preview")
    client = genai.Client()
    corrected_entries: List[SRTEntry] = []

    chunks = [raw_entries[i:i + CHUNK_SIZE] for i in range(0, total, CHUNK_SIZE)]
    total_chunks = len(chunks)

    for i, chunk in enumerate(chunks, start=1):
        if progress_callback:
            progress_callback(f"Correcting chunk {i}/{total_chunks} ({len(chunk)} entries)...")

        srt_chunk_text = entries_to_srt(chunk)
        prompt = _build_correction_prompt(
            srt_chunk_text, i, total_chunks,
            glossary=glossary,
            questions_context=questions_context,
        )

        corrected_chunk = None
        for attempt in range(3):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                )
                corrected_chunk = _parse_llm_srt_response(response.text, len(chunk))
                if corrected_chunk is not None:
                    break
                if progress_callback:
                    progress_callback(
                        f"  ⚠️ Chunk {i} attempt {attempt+1}: entry count mismatch, retrying..."
                    )
            except Exception as e:
                if attempt == 2:
                    return False, f"Gemini API error on chunk {i}: {e}"

        if corrected_chunk is None:
            if progress_callback:
                progress_callback(f"  ⚠️ Chunk {i}: using original (LLM failed after 3 attempts)")
            corrected_chunk = chunk

        corrected_entries.extend(corrected_chunk)

    # Final validation
    try:
        validate_entry_count(raw_entries, corrected_entries)
    except ValueError as e:
        return False, str(e)

    # Save corrected.srt
    os.makedirs(Path(corrected_srt_path).parent, exist_ok=True)
    write_srt(corrected_entries, corrected_srt_path)

    # Count [NOISE] and [Câu hỏi] tags added
    noise_count = sum(1 for e in corrected_entries if e.text.startswith("[NOISE]"))
    q_count = sum(1 for e in corrected_entries if e.text.startswith("[Câu hỏi]"))

    if progress_callback:
        progress_callback(
            f"✓ Corrected SRT saved ({len(corrected_entries)} entries"
            f"{f', {noise_count} [NOISE]' if noise_count else ''}"
            f"{f', {q_count} [Câu hỏi]' if q_count else ''})"
        )

    # Generate summary
    if progress_callback:
        progress_callback("Generating content summary...")

    try:
        full_text = entries_to_srt(corrected_entries)
        summary_prompt = _build_summary_prompt(full_text, glossary, questions_context)
        summary_response = client.models.generate_content(
            model=model_name,
            contents=summary_prompt,
        )
        summary_text = summary_response.text

        os.makedirs(Path(summary_path).parent, exist_ok=True)
        with open(summary_path, "w", encoding="utf-8") as f:
            f.write(summary_text)

        if progress_callback:
            progress_callback("✓ Summary saved")
    except Exception as e:
        if progress_callback:
            progress_callback(f"⚠️ Summary generation failed: {e} (SRT is OK)")

    return True, f"Phase 2 complete: {len(corrected_entries)} entries corrected"
