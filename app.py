"""
app.py — TestiCut Flask Web Server
Serves the UI and handles all API endpoints for the 6-step pipeline.
"""
import json
import os
import threading
import uuid
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_file, send_from_directory

load_dotenv()

app = Flask(__name__, static_folder="frontend", static_url_path="")

WORKSPACE_DIR = os.getenv("WORKSPACE_DIR", "./workspace")
FLASK_PORT = int(os.getenv("FLASK_PORT", 5000))

# In-memory task progress store {task_id: {status, messages, error}}
_tasks: dict = {}


# ─── Helpers ────────────────────────────────────────────

def _new_task() -> str:
    tid = str(uuid.uuid4())[:8]
    _tasks[tid] = {"status": "running", "messages": [], "error": None}
    return tid


def _progress(tid: str, msg: str):
    if tid in _tasks:
        _tasks[tid]["messages"].append(msg)


def _finish(tid: str, ok: bool, msg: str):
    if tid in _tasks:
        _tasks[tid]["status"] = "done" if ok else "error"
        _tasks[tid]["messages"].append(msg)
        if not ok:
            _tasks[tid]["error"] = msg


def _load_config(project_name: str) -> dict | None:
    from project_setup import load_project
    return load_project(project_name, WORKSPACE_DIR)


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


# ─── Phase 0: Setup ─────────────────────────────────────

@app.route("/api/setup", methods=["POST"])
def setup():
    """
    Body (multipart OR JSON):
      - file: uploaded file (optional)
      - source_path: absolute path on server (alternative to upload)
      - project_name: string
      - fps_override: float (optional)
      - output_mode: "beside_source" | "workspace" | "custom"
      - custom_output_dir: string (only used when output_mode = "custom")
    """
    from project_setup import setup_project, _update_workspace_index

    project_name = request.form.get("project_name", "").strip()
    fps_override_str = request.form.get("fps_override", "")
    fps_override = float(fps_override_str) if fps_override_str else None
    output_mode = request.form.get("output_mode", "workspace")  # NEW
    custom_output_dir = request.form.get("custom_output_dir", "").strip()  # NEW

    # Source file: either uploaded or path provided
    source_path = request.form.get("source_path", "").strip()

    if "file" in request.files and request.files["file"].filename:
        f = request.files["file"]
        os.makedirs(WORKSPACE_DIR, exist_ok=True)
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
            output_mode=output_mode,
            custom_output_dir=custom_output_dir,
            progress_callback=lambda m: _progress(tid, m),
        )
        _finish(tid, result["success"], result.get("error", "Setup complete"))
        if result["success"]:
            _tasks[tid]["config"] = result["config"]
            # Register in workspace index so it can be found later
            if output_mode != "workspace":
                _update_workspace_index(project_name, result["config"]["project_dir"], WORKSPACE_DIR)

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": tid, "project_name": project_name})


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
            corrected_srt_path=config["corrected_srt"],
            markers_json_path=config["markers_json"],
            output_desc_path=os.path.join(config["project_dir"], "desc.txt"),
            glossary=glossary,
            progress_callback=lambda m: _progress(tid, m),
        )
        _finish(tid, success, msg, extra=result)

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": tid})


# ─── Get/Update corrected SRT ───────────────────────────

@app.route("/api/srt/<project_name>", methods=["GET"])
def get_srt(project_name):
    config = _load_config(project_name)
    if not config:
        return jsonify({"error": "Project not found"}), 404
    path = config["corrected_srt"]
    if not os.path.exists(path):
        path = config.get("raw_srt", "")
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
            corrected_srt_path=config["corrected_srt"],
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
            corrected_srt_path=config["corrected_srt"],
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
        client.models.generate_content(model=model_name, contents="Hi")
        return jsonify({"online": True, "message": f"Gemini OK ({model_name})", "model": model_name})
    except Exception as e:
        err = str(e)[:120]
        return jsonify({"online": False, "message": err, "model": os.getenv("GEMINI_MODEL", "?")})


# ─── Run ─────────────────────────────────────────────────

if __name__ == "__main__":
    os.makedirs(WORKSPACE_DIR, exist_ok=True)
    print(f"\n[TestiCut] Starting on http://localhost:{FLASK_PORT}\n")
    app.run(host="0.0.0.0", port=FLASK_PORT, debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
