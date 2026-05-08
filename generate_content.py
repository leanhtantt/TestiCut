"""
generate_content.py — Dùng Gemini tạo content marketing từ corrected.srt + markers.json
Output: tiêu đề clip, thumbnail text, YouTube description theo format INEC
"""
import os
import json
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(override=True)

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3-flash-preview")

INEC_CTA = """---------------------------------------
Nếu bạn đang tìm hiểu du học Úc và chưa biết bắt đầu từ đâu, hoặc cần được tư vấn giải pháp tối ưu nhất cho hồ sơ của mình, hãy liên hệ INEC để được hỗ trợ nhé.
•\tHotline: 093 409 9948 - 093 409 4449
•\tEmail: inec@inec.vn
•\tChat với tư vấn viên INEC: https://www.messenger.com/t/tuvanduhocinec
•\tCập nhật chính sách du học Úc mới nhất: https://duhocinec.com/du-hoc/du-hoc-uc/"""


def _read_srt_text(srt_path: str) -> str:
    """Extract only text lines from SRT, strip timestamps and indices."""
    if not os.path.exists(srt_path):
        return ""
    lines = []
    with open(srt_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if line.isdigit():
                continue
            if "-->" in line:
                continue
            lines.append(line)
    return "\n".join(lines)


def _read_questions(markers_path: str) -> list[str]:
    """Read question list from markers.json."""
    if not os.path.exists(markers_path):
        return []
    try:
        with open(markers_path, encoding="utf-8") as f:
            data = json.load(f)
        return [q.get("question", "") for q in data.get("questions", []) if q.get("question")]
    except Exception:
        return []


def _build_prompt(transcript: str, questions: list[str], glossary: str = "") -> str:
    q_block = "\n".join(f"{i+1}. {q}" for i, q in enumerate(questions)) if questions else "(không có)"
    glossary_block = f"\nTên riêng quan trọng: {glossary}" if glossary.strip() else ""

    return f"""Bạn là content writer chuyên viết nội dung marketing cho công ty du học INEC Việt Nam.
Dưới đây là transcript buổi phỏng vấn học sinh du học Úc và danh sách câu hỏi phỏng vấn.
{glossary_block}

DANH SÁCH CÂU HỎI GỐC:
{q_block}

TRANSCRIPT BUỔI PHỎNG VẤN (đã được chú thích [Câu hỏi] và [NOISE]):
---
{transcript[:6000]}
---

Hãy tạo ra 3 nội dung sau:

=== PHẦN 1: CÂU HỎI ĐÃ TỐI ƯU ===
Dựa vào danh sách câu hỏi gốc và transcript, viết lại danh sách câu hỏi ngắn gọn, súc tích hơn (1 câu/câu hỏi, không dài dòng). Giữ đúng số lượng câu hỏi.
Format: đánh số thứ tự, mỗi câu hỏi 1 dòng.

=== PHẦN 2: TIÊU ĐỀ & THUMBNAIL ===
- Tiêu đề YouTube: Ngắn gọn, có tên học sinh và điểm nhấn cảm xúc (max 70 ký tự)
- Thumbnail text: 2-3 dòng, CHỮ HOA, gây sốc/tò mò (ví dụ: "HỒ SƠ RỦI RO / VẪN ĐẬU VISA?!")

=== PHẦN 3: DESCRIPTION YOUTUBE ===
Viết theo đúng format sau (KHÔNG thêm đường kẻ hay CTA — phần đó đã có sẵn):

[Câu mở đầu: giới thiệu học sinh, trường cũ, điểm nhấn câu chuyện — 1-2 câu]
📌 [Điểm khó khăn/thử thách 1]
📌 [Điểm khó khăn/thử thách 2]
📌 [Điểm khó khăn/thử thách 3]
[Câu chuyển: kết quả bất ngờ/cảm xúc]
[Mô tả nội dung video — 1-2 câu]
[Thông tin trường, ngành, học bổng nếu có — 1-2 câu]
[Câu chúc mừng]

Trả lời bằng tiếng Việt. Giữ đúng 3 phần với tiêu đề === như trên."""


def generate_content(
    corrected_srt_path: str,
    markers_json_path: str,
    output_desc_path: str,
    glossary: str = "",
    progress_callback=None,
) -> tuple[bool, str, dict]:
    """
    Generate marketing content from interview transcript.
    Returns (success, message, result_dict)
    result_dict keys: questions_optimized, title, thumbnail_text, description, full_desc
    """
    from google import genai

    if not os.path.exists(corrected_srt_path):
        return False, f"SRT not found: {corrected_srt_path}", {}

    if progress_callback:
        progress_callback("Đọc transcript và câu hỏi...")

    transcript = _read_srt_text(corrected_srt_path)
    questions = _read_questions(markers_json_path)

    if not transcript:
        return False, "Transcript rỗng", {}

    if progress_callback:
        progress_callback(f"Gửi Gemini ({len(transcript)} ký tự transcript, {len(questions)} câu hỏi)...")

    client = genai.Client()
    prompt = _build_prompt(transcript, questions, glossary)
    response = client.models.generate_content(model=GEMINI_MODEL, contents=prompt)
    raw = response.text

    if progress_callback:
        progress_callback("Parsing kết quả...")

    # Parse 3 sections
    result = {"raw": raw, "questions_optimized": "", "title": "", "thumbnail_text": "", "description": ""}

    sections = raw.split("===")
    for i, section in enumerate(sections):
        section = section.strip()
        if "PHẦN 1" in section or "CÂU HỎI" in section:
            # Next section is the content
            if i + 1 < len(sections):
                result["questions_optimized"] = sections[i + 1].strip() if i + 1 < len(sections) else ""
        elif "PHẦN 2" in section or "TIÊU ĐỀ" in section:
            if i + 1 < len(sections):
                block = sections[i + 1].strip()
                lines = [l.strip() for l in block.splitlines() if l.strip()]
                for line in lines:
                    if line.lower().startswith("tiêu đề") or "youtube" in line.lower():
                        result["title"] = line.split(":", 1)[-1].strip() if ":" in line else line
                    elif line.lower().startswith("thumbnail"):
                        result["thumbnail_text"] = line.split(":", 1)[-1].strip() if ":" in line else line
                if not result["title"] and lines:
                    result["title"] = lines[0]
                if not result["thumbnail_text"] and len(lines) > 1:
                    result["thumbnail_text"] = "\n".join(lines[1:])
        elif "PHẦN 3" in section or "DESCRIPTION" in section:
            if i + 1 < len(sections):
                result["description"] = sections[i + 1].strip()

    # Combine full desc with fixed CTA
    full_desc = (
        f"Thumbnail text:\n{result['thumbnail_text']}\n\n"
        f"Tiêu đề: {result['title']}\n\n"
        f"Desc:\n{result['description']}\n"
        f"{INEC_CTA}"
    )
    result["full_desc"] = full_desc

    # Save to file
    os.makedirs(Path(output_desc_path).parent, exist_ok=True)
    with open(output_desc_path, "w", encoding="utf-8") as f:
        f.write(full_desc)

    if progress_callback:
        progress_callback(f"✓ Content đã lưu → {Path(output_desc_path).name}")

    return True, "Content generated", result
