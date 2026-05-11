"""
match_qa.py — Phase 3: Q&A matching with intelligence analysis.

Features:
- Interviewer question detection (even when Whisper heard it poorly)
- Filler word detection and counting
- Retry/take quality classification
- Best-take selection by LLM
"""
import os
import json
import re
from pathlib import Path
from dotenv import load_dotenv
from typing import List, Optional
from google import genai

from utils.srt_parser import parse_srt_file, entries_to_srt, count_fillers

load_dotenv(override=True)

FILLER_WORDS_STR = os.getenv("FILLER_WORDS", "ừm,ờ,à,ừ,thì là,cái là,kiểu như")
FILLER_WORDS = [w.strip() for w in FILLER_WORDS_STR.split(",")]


def _get_model() -> str:
    """Always read current model from env (supports hot-swap)."""
    load_dotenv(override=True)
    return os.getenv("GEMINI_MODEL", "gemini-3-flash-preview")


def _build_matching_prompt(srt_text: str, questions: List[dict], filler_option: str, iq_option: str) -> str:
    q_list = "\n".join([f'  Q{q["id"].lstrip("Q"):>02}: "{q["text"]}"' for q in questions])

    return f"""Bạn là chuyên gia phân tích nội dung phỏng vấn. Đọc toàn bộ transcript và danh sách câu hỏi dưới đây.

DANH SÁCH CÂU HỎI CỦA NGƯỜI PHỎNG VẤN:
{q_list}

NHIỆM VỤ (thực hiện theo thứ tự):

1. NHẬN DIỆN CÂU HỎI NGƯỜI PHỎNG VẤN (type: "interviewer_question"):
   - Tìm đoạn nào trong SRT là người phỏng vấn đang hỏi
   - Người phỏng vấn KHÔNG đeo micro → Whisper có thể ghi sai/mờ/không rõ
   - Dùng FUZZY MATCH: so sánh nội dung SRT với danh sách câu hỏi (không cần khớp chính xác)
   - Dùng NGỮ CẢNH: đoạn mờ xuất hiện ngay TRƯỚC câu trả lời tương ứng = câu hỏi
   - Ghi rõ matched_question_id (Q01, Q02...)

2. PHÂN LOẠI TỪNG ĐOẠN TRẢ LỜI:
   - "best_take"         → Câu trả lời hoàn chỉnh, tự nhiên nhất cho câu hỏi ⭐
   - "clean"             → Câu trả lời tốt, bổ sung thêm thông tin
   - "filler_heavy"      → Nhiều từ đệm (ừm, ờ, à, thì là...) hoặc ngập ngừng ⚠️
   - "retry_rejected"    → Người nói bắt đầu lại vì nói sai/lỡ (signal: "xin lỗi", "để tôi nói lại", nội dung bị cắt giữa chừng) ❌

3. CHỌN BEST TAKE: Với mỗi câu hỏi, chỉ định best_take_label = nhãn của đoạn tốt nhất

4. include_in_export:
   - true cho: best_take, clean
   - false cho: filler_heavy (nếu filler_option = "exclude_heavy"), retry_rejected, interviewer_question

Filler option hiện tại: "{filler_option}"
IQ option hiện tại: "{iq_option}"

TRẢ VỀ JSON HỢP LỆ theo schema sau (KHÔNG thêm markdown, KHÔNG giải thích):

{{
  "questions": [
    {{
      "id": "Q01",
      "question": "<nội dung câu hỏi gốc>",
      "best_take_label": "A02",
      "segments": [
        {{
          "label": "IQ",
          "type": "interviewer_question",
          "matched_question_id": "Q01",
          "in": "HH:MM:SS,mmm",
          "out": "HH:MM:SS,mmm",
          "in_seconds": 0.0,
          "out_seconds": 0.0,
          "whisper_text": "<text Whisper detect được, dù mờ>",
          "note": "<giải thích ngắn>",
          "include_in_export": false
        }},
        {{
          "label": "A01",
          "type": "retry_rejected",
          "in": "HH:MM:SS,mmm",
          "out": "HH:MM:SS,mmm",
          "in_seconds": 0.0,
          "out_seconds": 0.0,
          "filler_count": 0,
          "note": "<giải thích>",
          "include_in_export": false
        }}
      ]
    }}
  ]
}}

--- TRANSCRIPT SRT ---
{srt_text}
--- END TRANSCRIPT ---"""


def _extract_json_from_response(text: str) -> Optional[dict]:
    """Extract JSON from LLM response, handling markdown code fences."""
    text = text.strip()
    # Remove markdown code fences
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    # Find JSON object
    match = re.search(r'\{[\s\S]*\}', text)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            return None
    return None


def _add_filler_counts(result: dict, entries_by_time: list, filler_words: List[str]) -> dict:
    """
    Post-process: count actual filler words in each segment from SRT entries.
    """
    for q in result.get("questions", []):
        for seg in q.get("segments", []):
            if seg.get("type") == "interviewer_question":
                continue
            in_s = seg.get("in_seconds", 0)
            out_s = seg.get("out_seconds", 0)
            # Collect SRT text in this time range
            segment_text = " ".join(
                e["text"] for e in entries_by_time
                if e["in_sec"] >= in_s - 0.5 and e["out_sec"] <= out_s + 0.5
            )
            seg["filler_count"] = count_fillers(segment_text, filler_words)
    return result


def match_qa(
    corrected_srt_path: str,
    questions: List[dict],
    markers_json_path: str,
    filler_option: str = "mark_only",
    iq_option: str = "answer_only",
    progress_callback=None,
) -> tuple[bool, str]:
    """
    Phase 3: Q&A matching + intelligence analysis.

    Args:
        corrected_srt_path: Path to corrected.srt
        questions: List of {"id": "Q01", "text": "..."} dicts
        markers_json_path: Where to save markers.json
        filler_option: keep_all | mark_only | exclude_heavy
        iq_option: answer_only | include_question
        progress_callback: Optional fn(str)

    Returns: (success, message)
    """
    if not os.path.exists(corrected_srt_path):
        return False, f"SRT file not found: {corrected_srt_path}"

    if not questions:
        return False, "No questions provided"

    if progress_callback:
        progress_callback(f"Loading SRT and sending {len(questions)} questions to Gemini...")

    entries = parse_srt_file(corrected_srt_path)
    srt_text = entries_to_srt(entries)

    # Build time-indexed entries for filler counting
    entries_by_time = [
        {"text": e.text, "in_sec": e.tc_in_sec, "out_sec": e.tc_out_sec}
        for e in entries
    ]

    model_name = _get_model()
    client = genai.Client()
    prompt = _build_matching_prompt(srt_text, questions, filler_option, iq_option)

    if progress_callback:
        progress_callback(f"Using model: {model_name}")

    # Retry up to 3 times
    result = None
    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
            )
            result = _extract_json_from_response(response.text)
            if result and "questions" in result:
                break
            if progress_callback:
                progress_callback(f"  ⚠️ Attempt {attempt+1}: invalid JSON, retrying...")
        except Exception as e:
            if attempt == 2:
                return False, f"Gemini API error: {e}"

    if result is None:
        return False, "Failed to get valid JSON from Gemini after 3 attempts"

    # Add filler counts from actual SRT text
    result = _add_filler_counts(result, entries_by_time, FILLER_WORDS)

    # Apply filler_option: auto-set include_in_export for filler_heavy
    filler_threshold = int(os.getenv("FILLER_THRESHOLD", "3"))
    if filler_option == "exclude_heavy":
        for q in result.get("questions", []):
            for seg in q.get("segments", []):
                if seg.get("type") == "filler_heavy" and seg.get("filler_count", 0) >= filler_threshold:
                    seg["include_in_export"] = False

    # Build final markers.json
    markers = {
        "source_file": "",  # filled by caller
        "filler_option": filler_option,
        "filler_threshold": filler_threshold,
        "iq_option": iq_option,
        "questions": result.get("questions", []),
    }

    os.makedirs(Path(markers_json_path).parent, exist_ok=True)
    with open(markers_json_path, "w", encoding="utf-8") as f:
        json.dump(markers, f, ensure_ascii=False, indent=2)

    q_count = len(markers["questions"])
    seg_count = sum(len(q.get("segments", [])) for q in markers["questions"])

    if progress_callback:
        progress_callback(f"✓ markers.json saved: {q_count} questions, {seg_count} segments")

    return True, f"Phase 3 complete: {q_count} questions mapped, {seg_count} segments identified"
