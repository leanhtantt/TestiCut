"""
app.py — TestiCut Flask Web Server
Serves the UI and handles all API endpoints for the 6-step pipeline.
"""
import json
import os
import threading
import time
import uuid
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_file, send_from_directory

load_dotenv(override=True)

app = Flask(__name__, static_folder="frontend", static_url_path="")

WORKSPACE_DIR = os.getenv("WORKSPACE_DIR", "./workspace")
FLASK_PORT = int(os.getenv("FLASK_PORT", 5000))

# In-memory task progress store {task_id: {status, messages, error, created_at}}
_tasks: dict = {}
_TASK_TTL_SEC = 3600  # Clean up tasks older than 1 hour


# ─── Helpers ────────────────────────────────────────────

def _cleanup_tasks():
    """B3: Remove tasks older than TTL."""
    now = time.time()
    expired = [tid for tid, t in _tasks.items() if now - t.get("created_at", now) > _TASK_TTL_SEC]
    for tid in expired:
        del _tasks[tid]


def _get_model() -> str:
    """B4: Always read current model from env (supports hot-swap)."""
    load_dotenv(override=True)
    return os.getenv("GEMINI_MODEL", "gemini-3-flash-preview")


def _new_task(project_name: str = "") -> str:
    """B7: Project-prefixed task ID to avoid cross-project confusion."""
    _cleanup_tasks()
    prefix = project_name[:8].replace(" ", "_") if project_name else "task"
    tid = f"{prefix}_{str(uuid.uuid4())[:6]}"
    _tasks[tid] = {"status": "running", "messages": [], "error": None,
                   "project": project_name, "created_at": time.time()}
    return tid


def _progress(tid: str, msg: str):
    if tid in _tasks:
        _tasks[tid]["messages"].append(msg)


def _finish(tid: str, ok: bool, msg: str, extra: dict = None):
    if tid in _tasks:
        _tasks[tid]["status"] = "done" if ok else "error"
        _tasks[tid]["messages"].append(msg)
        if not ok:
            _tasks[tid]["error"] = msg
        if extra:
            _tasks[tid]["extra"] = extra


def _load_config(project_name: str) -> dict | None:
    from project_setup import load_project
    return load_project(project_name, WORKSPACE_DIR)


def _get_fallback_srt(config: dict) -> str:
    """Return path to corrected_srt if exists, else fallback to raw_srt."""
    p = config.get("corrected_srt", "")
    if not os.path.exists(p):
        return config.get("raw_srt", "")
    return p


# ─── Static / UI ────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory("frontend", "index.html")


# ─── Projects ───────────────────────────────────────────

@app.route("/api/projects", methods=["GET"])
def list_projects():
    from project_setup import list_projects
    projects = list_projects(WORKSPACE_DIR)
    return jsonify({"projects": projects})


@app.route("/api/project/<name>", methods=["GET"])
def get_project(name):
    config = _load_config(name)
    if not config:
        return jsonify({"error": "Project not found"}), 404
    return jsonify({"config": config})


@app.route("/api/projects/clear", methods=["POST"])
def clear_projects():
    from project_setup import clear_all_projects
    ok = clear_all_projects(WORKSPACE_DIR)
    return jsonify({"success": ok})


@app.route("/api/projects/import", methods=["POST"])
def import_project_route():
    from project_setup import import_project_by_dir
    data = request.json or {}
    project_dir = data.get("project_dir", "").strip()
    if not project_dir:
        return jsonify({"success": False, "error": "No project directory provided"}), 400
    
    result = import_project_by_dir(project_dir, WORKSPACE_DIR)
    return jsonify(result)


# ─── Phase 0: Setup ─────────────────────────────────────

@app.route("/api/setup", methods=["POST"])
def setup():
    """
    Body (multipart OR JSON):
      - file: uploaded file (optional)
      - source_path: absolute path on server (alternative to upload)
      - project_name: string
      - fps_override: float (optional)
    """
    from project_setup import setup_project, _update_workspace_index

    project_name = request.form.get("project_name", "").strip()
    fps_override_str = request.form.get("fps_override", "")
    fps_override = float(fps_override_str) if fps_override_str else None
    output_type = request.form.get("output_type", "testimonial").strip()

    # Source file: either uploaded or path provided
    source_path = request.form.get("source_path", "").strip()

    if "file" in request.files and request.files["file"].filename:
        f = request.files["file"]
        os.makedirs(WORKSPACE_DIR, exist_ok=True)
        # For uploaded files, we'll keep them in WORKSPACE_DIR
        # and create the project folder there too (beside source)
        upload_path = os.path.join(WORKSPACE_DIR, f.filename)
        f.save(upload_path)
        source_path = upload_path

    if not source_path:
        return jsonify({"success": False, "error": "No file provided"}), 400
    if not project_name:
        project_name = Path(source_path).stem

    tid = _new_task()

    def run():
        result = setup_project(
            source_file=source_path,
            project_name=project_name,
            base_dir=WORKSPACE_DIR,
            fps_override=fps_override,
            output_type=output_type,
            progress_callback=lambda m: _progress(tid, m),
        )
        _finish(tid, result["success"], result.get("error", "Setup complete"))
        if result["success"]:
            _tasks[tid]["config"] = result["config"]
            # Always register in workspace index so it can be found later
            _update_workspace_index(project_name, result["config"]["project_dir"], WORKSPACE_DIR)

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": tid, "project_name": project_name})


# ─── Phase 2: Propose Script & Precise Cut ───────────────

@app.route("/api/propose-script", methods=["POST"])
def propose_script_route():
    from analyze import run_propose_script
    data = request.json or {}
    project_name = data.get("project_name")
    config = _load_config(project_name)
    if not config:
        return jsonify({"error": "Project not found"}), 404

    output_type = data.get("output_type") or config.get("output_type", "testimonial")
    glossary = data.get("glossary", "")
    questions_context = data.get("questions_context", "")
    target_duration_sec = int(data.get("target_duration_sec", 210))

    # Persist output_type and glossary in project config
    import json
    config["output_type"] = output_type
    config["glossary"] = glossary
    cfg_path = os.path.join(config["project_dir"], "project.json")
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)

    tid = _new_task()

    def run():
        script_path = os.path.join(config["project_dir"], "script_proposal.md")
        success, msg = run_propose_script(
            words_json_path=config.get("words_json", ""),
            output_type=output_type,
            script_out_path=script_path,
            glossary=glossary,
            questions_context=questions_context,
            target_duration_sec=target_duration_sec,
            progress_callback=lambda m: _progress(tid, m),
        )
        _finish(tid, success, msg)

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": tid})


@app.route("/api/script-proposal/<project_name>", methods=["GET"])
def get_script_proposal(project_name):
    config = _load_config(project_name)
    if not config:
        return jsonify({"ok": False, "error": "Project not found"})
    script_path = os.path.join(config["project_dir"], "script_proposal.md")
    if not os.path.exists(script_path):
        return jsonify({"ok": False, "script": ""})
    with open(script_path, "r", encoding="utf-8") as f:
        return jsonify({"ok": True, "script": f.read()})


@app.route("/api/save-script-proposal/<project_name>", methods=["POST"])
def save_script_proposal(project_name):
    config = _load_config(project_name)
    if not config:
        return jsonify({"ok": False, "error": "Project not found"})
    script = (request.json or {}).get("script", "")
    script_path = os.path.join(config["project_dir"], "script_proposal.md")
    with open(script_path, "w", encoding="utf-8") as f:
        f.write(script)
    return jsonify({"ok": True})


@app.route("/api/precise-cut", methods=["POST"])
def precise_cut_route():
    from analyze import run_precise_cut
    data = request.json or {}
    project_name = data.get("project_name")
    config = _load_config(project_name)
    if not config:
        return jsonify({"error": "Project not found"}), 404

    tid = _new_task()

    def run():
        script_path = os.path.join(config["project_dir"], "script_proposal.md")
        success, msg, result = run_precise_cut(
            script_path=script_path,
            words_json_path=config.get("words_json", ""),
            markers_json_path=config["markers_json"],
            progress_callback=lambda m: _progress(tid, m),
        )
        _finish(tid, success, msg, extra=result)

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": tid})


# ─── Phase 1: Transcribe ────────────────────────────────

@app.route("/api/transcribe", methods=["POST"])
def transcribe():
    from transcribe import transcribe_audio, check_whisper_health

    data = request.json or {}
    project_name = data.get("project_name")
    language = data.get("language", "vi")
    silence_threshold = data.get("silence_threshold", "-15dB")  # NEW

    config = _load_config(project_name)
    if not config:
        return jsonify({"success": False, "error": "Project not found"}), 404

    ok, msg = check_whisper_health()
    if not ok:
        return jsonify({"success": False, "error": msg}), 503

    tid = _new_task()

    def run():
        success, msg = transcribe_audio(
            audio_path=config["working_audio"],
            output_srt_path=config["raw_srt"],
            language=language,
            silence_threshold=silence_threshold,
            progress_callback=lambda m: _progress(tid, m),
        )
        _finish(tid, success, msg)

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": tid})


@app.route("/api/refresh-words", methods=["POST"])
def refresh_words():
    """Re-fetch word-level timestamps for an existing project (no re-transcription)."""
    from transcribe import _call_whisper_verbose, check_whisper_health
    from utils.ffmpeg_helper import extract_segment
    import json as json_mod, tempfile, os
    from pathlib import Path

    data = request.json or {}
    project_name = data.get("project_name")
    config = _load_config(project_name)
    if not config:
        return jsonify({"error": "Project not found"}), 404

    ok, msg = check_whisper_health()
    if not ok:
        return jsonify({"error": msg}), 503

    tid = _new_task()

    def run():
        audio_path = config["working_audio"]
        language = config.get("language", "vi")
        words_json_path = config.get("words_json") or str(Path(config["raw_srt"]).parent / "words.json")

        _progress(tid, "Re-fetching word-level timestamps...")

        # Build speech segments from existing SRT
        from utils.srt_parser import parse_srt_file
        srt_path = config.get("raw_srt", "")
        speech_segments = []
        if os.path.exists(srt_path):
            entries = parse_srt_file(srt_path)
            if entries:
                seg_start = entries[0].tc_in_sec
                seg_end = entries[0].tc_out_sec
                for e in entries[1:]:
                    if e.tc_in_sec - seg_end <= 2.0:
                        seg_end = e.tc_out_sec
                    else:
                        speech_segments.append((seg_start, seg_end))
                        seg_start, seg_end = e.tc_in_sec, e.tc_out_sec
                speech_segments.append((seg_start, seg_end))

        all_words = []
        if speech_segments:
            with tempfile.TemporaryDirectory() as tmpdir:
                for i, (s, e) in enumerate(speech_segments):
                    _progress(tid, f"Segment {i+1}/{len(speech_segments)} ({s:.0f}s–{e:.0f}s)...")
                    seg_wav = os.path.join(tmpdir, f"seg_{i:04d}.wav")
                    if extract_segment(audio_path, seg_wav, s, e):
                        ok2, seg_words = _call_whisper_verbose(seg_wav, language, offset=s)
                        if ok2:
                            all_words.extend(seg_words)
        else:
            _, all_words = _call_whisper_verbose(audio_path, language, offset=0.0)

        if all_words:
            with open(words_json_path, "w", encoding="utf-8") as f:
                json_mod.dump(all_words, f, ensure_ascii=False, indent=2)
            _finish(tid, True, f"✓ words.json updated: {len(all_words)} words",
                    extra={"words": len(all_words)})
        else:
            _finish(tid, False, "No word timestamps returned")

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": tid})


# ─── Phase 2: Correct SRT ───────────────────────────────

@app.route("/api/correct", methods=["POST"])
def correct():
    from correct_srt import correct_srt

    data = request.json or {}
    project_name = data.get("project_name")
    glossary = data.get("glossary", "")              # NEW: proper nouns
    questions_context = data.get("questions_context", "")  # NEW: question list
    config = _load_config(project_name)
    if not config:
        return jsonify({"success": False, "error": "Project not found"}), 404

    tid = _new_task()

    def run():
        success, msg = correct_srt(
            raw_srt_path=config["raw_srt"],
            corrected_srt_path=config["corrected_srt"],
            summary_path=config["summary_txt"],
            glossary=glossary,
            questions_context=questions_context,
            progress_callback=lambda m: _progress(tid, m),
        )
        _finish(tid, success, msg)

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": tid})


# ─── Generate AI Content (title, thumbnail, description) ─

@app.route("/api/generate-content", methods=["POST"])
def generate_content_route():
    from generate_content import generate_content

    data = request.json or {}
    project_name = data.get("project_name")
    glossary = data.get("glossary", "")
    config = _load_config(project_name)
    if not config:
        return jsonify({"success": False, "error": "Project not found"}), 404

    tid = _new_task()

    def run():
        success, msg, result = generate_content(
            corrected_srt_path=_get_fallback_srt(config),
            markers_json_path=config["markers_json"],
            output_desc_path=os.path.join(config["project_dir"], "desc.txt"),
            glossary=glossary,
            progress_callback=lambda m: _progress(tid, m),
        )
        _finish(tid, success, msg, extra=result)

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": tid})


# ─── Save and load desc.txt ──────────────────────────────────────

@app.route("/api/desc/<project_name>", methods=["GET"])
def get_desc(project_name):
    config = _load_config(project_name)
    if not config:
        return jsonify({"ok": False, "error": "Project not found"}), 404
    desc_path = os.path.join(config["project_dir"], "desc.txt")
    if not os.path.exists(desc_path):
        return jsonify({"ok": False, "error": "No desc.txt found"}), 404
    with open(desc_path, "r", encoding="utf-8") as f:
        return jsonify({"ok": True, "content": f.read()})

@app.route("/api/save-desc/<project_name>", methods=["POST"])
def save_desc(project_name):
    config = _load_config(project_name)
    if not config:
        return jsonify({"ok": False, "error": "Project not found"}), 404
    content = (request.json or {}).get("content", "")
    desc_path = os.path.join(config["project_dir"], "desc.txt")
    with open(desc_path, "w", encoding="utf-8") as f:
        f.write(content)
    return jsonify({"ok": True})


# ─── Suggest questions from transcript ──────────────────

@app.route("/api/suggest-questions", methods=["POST"])
def suggest_questions():
    data = request.json or {}
    project_name = data.get("project_name")
    config = _load_config(project_name)
    if not config:
        return jsonify({"error": "Project not found"}), 404

    tid = _new_task(project_name)

    def run():
        try:
            import re
            from google import genai
            model_name = _get_model()

            # A1: Read markers.json to count segments → set question count
            markers_path = config.get("markers_json")
            num_segments = 0
            existing_markers = None
            if markers_path and os.path.exists(markers_path):
                try:
                    with open(markers_path, encoding="utf-8") as f:
                        existing_markers = json.load(f)
                    for q in existing_markers.get("questions", []):
                        num_segments += len([s for s in q.get("segments", []) if s.get("include_in_export", True)])
                except Exception:
                    pass

            # Determine optimal question count
            if num_segments >= 6:
                q_count = min(num_segments, 12)
            elif num_segments >= 3:
                q_count = num_segments
            else:
                q_count = 5  # fallback for no markers

            _progress(tid, f"Counting segments: {num_segments} → suggesting {q_count} questions")

            # Read transcript for context
            srt_path = _get_fallback_srt(config)
            if not srt_path or not os.path.exists(srt_path):
                _finish(tid, False, "SRT not found")
                return

            lines = []
            with open(srt_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.isdigit() and "-->" not in line:
                        lines.append(line)
            transcript = "\n".join(lines)[:6000]

            prompt = f"""Đây là transcript buổi phỏng vấn được nhận dạng tự động.
Dựa trên nội dung các câu TRẢ LỜI, hãy đề xuất ĐÚNG {q_count} câu hỏi phỏng vấn.

Yêu cầu:
- ĐÚNG {q_count} câu hỏi — không hơn không kém
- Mỗi câu hỏi ngắn gọn (không quá 15 từ)
- Phản ánh đúng các CHỦ ĐỀ đã được trả lời trong transcript
- Đặt theo thứ tự tự nhiên (như trình tự phỏng vấn thực tế)
- Trả về ĐÚNG định dạng: mỗi câu 1 dòng, đánh số 1. 2. 3. ...

TRANSCRIPT:
---
{transcript}
---"""

            client = genai.Client()
            response = client.models.generate_content(model=model_name, contents=prompt)
            raw = response.text.strip()

            suggested = []
            for line in raw.splitlines():
                line = line.strip()
                if not line:
                    continue
                cleaned = re.sub(r"^\d+[\.\)]\s*", "", line).strip()
                if cleaned and len(cleaned) > 3:
                    suggested.append(cleaned)

            suggested = suggested[:q_count]  # cap at requested count

            # A2: Auto-save questions into markers.json
            if existing_markers and suggested and markers_path:
                try:
                    # Map questions to segments (distribute evenly)
                    all_segs = []
                    for q in existing_markers.get("questions", []):
                        all_segs.extend(q.get("segments", []))

                    segs_per_q = max(1, len(all_segs) // len(suggested)) if suggested else 1
                    new_questions = []
                    for i, q_text in enumerate(suggested):
                        qid = f"Q{i+1:02d}"
                        start = i * segs_per_q
                        end = (i + 1) * segs_per_q if i < len(suggested) - 1 else len(all_segs)
                        q_segs = all_segs[start:end]
                        new_questions.append({
                            "id": qid,
                            "question": q_text,
                            "best_take_label": q_segs[0]["label"] if q_segs else "",
                            "segments": q_segs,
                        })

                    existing_markers["questions"] = new_questions
                    with open(markers_path, "w", encoding="utf-8") as f:
                        json.dump(existing_markers, f, ensure_ascii=False, indent=2)
                    _progress(tid, f"✓ Auto-saved {len(suggested)} questions to markers.json")
                except Exception as e:
                    _progress(tid, f"⚠ Could not auto-save to markers: {e}")

            _progress(tid, f"✓ Đề xuất {len(suggested)} câu hỏi (target: {q_count})")
            _finish(tid, True, f"Suggested {len(suggested)} questions",
                    extra={"questions": suggested, "saved_to_markers": bool(existing_markers)})
        except Exception as e:
            _finish(tid, False, f"Error: {e}")

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": tid})


# ─── Get/Update corrected SRT ───────────────────────────

@app.route("/api/srt/<project_name>", methods=["GET"])
def get_srt(project_name):
    config = _load_config(project_name)
    if not config:
        return jsonify({"error": "Project not found"}), 404
    path = _get_fallback_srt(config)
    if not path or not os.path.exists(path):
        return jsonify({"error": "SRT not found"}), 404
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    return jsonify({"srt": content})


@app.route("/api/srt/<project_name>", methods=["POST"])
def save_srt(project_name):
    config = _load_config(project_name)
    if not config:
        return jsonify({"error": "Project not found"}), 404
    data = request.json or {}
    content = data.get("srt", "")
    with open(config["corrected_srt"], "w", encoding="utf-8") as f:
        f.write(content)
    return jsonify({"success": True})


@app.route("/api/summary/<project_name>", methods=["GET"])
def get_summary(project_name):
    config = _load_config(project_name)
    if not config:
        return jsonify({"error": "Project not found"}), 404
    path = config.get("summary_txt", "")
    if not path or not os.path.exists(path):
        return jsonify({"summary": ""})
    with open(path, "r", encoding="utf-8") as f:
        return jsonify({"summary": f.read()})


# ─── Phase 3: Match Q&A ─────────────────────────────────

@app.route("/api/match", methods=["POST"])
def match():
    from match_qa import match_qa
    from project_setup import save_project

    data = request.json or {}
    project_name = data.get("project_name")
    questions = data.get("questions", [])  # [{"id":"Q01","text":"..."}]
    filler_option = data.get("filler_option", "mark_only")
    iq_option = data.get("iq_option", "answer_only")

    config = _load_config(project_name)
    if not config:
        return jsonify({"success": False, "error": "Project not found"}), 404

    # Save options to config
    config["filler_option"] = filler_option
    config["iq_option"] = iq_option
    save_project(config)

    tid = _new_task()

    def run():
        success, msg = match_qa(
            corrected_srt_path=_get_fallback_srt(config),
            questions=questions,
            markers_json_path=config["markers_json"],
            filler_option=filler_option,
            iq_option=iq_option,
            progress_callback=lambda m: _progress(tid, m),
        )
        _finish(tid, success, msg)

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": tid})


# ─── Get/Update markers ─────────────────────────────────

@app.route("/api/markers/<project_name>", methods=["GET"])
def get_markers(project_name):
    config = _load_config(project_name)
    if not config:
        return jsonify({"error": "Project not found"}), 404
    path = config["markers_json"]
    if not os.path.exists(path):
        return jsonify({"error": "markers.json not found"}), 404
    with open(path, "r", encoding="utf-8") as f:
        return jsonify(json.load(f))


@app.route("/api/markers/<project_name>", methods=["POST"])
def save_markers(project_name):
    config = _load_config(project_name)
    if not config:
        return jsonify({"error": "Project not found"}), 404
    data = request.json or {}
    with open(config["markers_json"], "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return jsonify({"success": True})


# ─── Phase 4: Export ────────────────────────────────────

@app.route("/api/export", methods=["POST"])
def export():
    from export import run_export

    data = request.json or {}
    project_name = data.get("project_name")
    config = _load_config(project_name)
    if not config:
        return jsonify({"success": False, "error": "Project not found"}), 404

    tid = _new_task()

    def run():
        success, msg = run_export(
            markers_json_path=config["markers_json"],
            corrected_srt_path=_get_fallback_srt(config),
            source_file=config["source_file"],
            project_name=project_name,
            fps=config.get("fps", 25.0),
            xml_output_path=config["premiere_xml"],
            srt_output_path=config["sequence_srt"],
            report_output_path=config["markers_report"],
            progress_callback=lambda m: _progress(tid, m),
        )
        _finish(tid, success, msg)

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": tid})


# ─── Task status polling ─────────────────────────────────

@app.route("/api/status/<task_id>", methods=["GET"])
def task_status(task_id):
    if task_id not in _tasks:
        return jsonify({"error": "Task not found"}), 404
    t = _tasks[task_id]
    return jsonify({
        "status": t["status"],
        "messages": t["messages"],
        "error": t.get("error"),
        "config": t.get("config"),
        "extra": t.get("extra"),
    })


# ─── File downloads ─────────────────────────────────────

@app.route("/api/download/<project_name>/<filename>")
def download_file(project_name, filename):
    config = _load_config(project_name)
    if not config:
        return jsonify({"error": "Project not found"}), 404
    project_dir = config["project_dir"]
    file_path = os.path.join(project_dir, filename)
    if not os.path.exists(file_path):
        return jsonify({"error": "File not found"}), 404
    return send_file(file_path, as_attachment=True)


@app.route("/api/report/<project_name>")
def view_report(project_name):
    config = _load_config(project_name)
    if not config:
        return jsonify({"error": "Project not found"}), 404
    path = config.get("markers_report", "")
    if not os.path.exists(path):
        return jsonify({"error": "Report not generated yet"}), 404
    return send_file(path)


# ─── Whisper health ─────────────────────────────────────

@app.route("/api/whisper/health", methods=["GET"])
def whisper_health():
    from transcribe import check_whisper_health
    ok, msg = check_whisper_health()
    return jsonify({"online": ok, "message": msg})


# ─── Gemini health ───────────────────────────────────────

@app.route("/api/gemini/health", methods=["GET"])
def gemini_health():
    try:
        from google import genai
        from dotenv import load_dotenv
        load_dotenv(override=True)
        api_key = os.getenv("GEMINI_API_KEY", "")
        model_name = os.getenv("GEMINI_MODEL", "gemini-3-flash-preview")
        if not api_key:
            return jsonify({"online": False, "message": "GEMINI_API_KEY not set", "model": model_name})
        client = genai.Client()
        client.models.get(model=model_name)
        return jsonify({"online": True, "message": f"Gemini OK ({model_name})", "model": model_name})
    except Exception as e:
        err = str(e)[:120]
        return jsonify({"online": False, "message": err, "model": os.getenv("GEMINI_MODEL", "?")})


@app.route("/api/gemini/model", methods=["POST"])
def set_gemini_model():
    model = request.json.get("model")
    if not model:
        return jsonify({"success": False}), 400
    
    os.environ["GEMINI_MODEL"] = model
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    if os.path.exists(env_path):
        import dotenv
        dotenv.set_key(env_path, "GEMINI_MODEL", model)

    return jsonify({"success": True, "model": model})


# ─── Run ─────────────────────────────────────────────────

if __name__ == "__main__":
    os.makedirs(WORKSPACE_DIR, exist_ok=True)
    print(f"\n[TestiCut] Starting on http://localhost:{FLASK_PORT}\n")
    app.run(host="0.0.0.0", port=FLASK_PORT, debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
