"""
project_setup.py — Phase 0: Project initialization.
- Detect file type (video/audio)
- Run ffprobe to get FPS, duration, codec, resolution
- Extract audio via ffmpeg if video input
- Save project.json config
"""
import json
import os
from pathlib import Path
from typing import Optional

from utils.ffmpeg_helper import probe_media, extract_audio, MediaInfo

AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mxf", ".avi", ".mkv", ".m4v", ".mts", ".m2ts"}


def _resolve_project_dir(
    project_name: str,
    source_file: str,
) -> str:
    """
    Determine where project output files will be saved.
    Always creates a subfolder next to the source clip.
    Example: F:/footage/TestiCut_interview_01/
    """
    source_dir = str(Path(source_file).parent)
    return os.path.join(source_dir, f"TestiCut_{project_name}")


def setup_project(
    source_file: str,
    project_name: str,
    base_dir: str = "./workspace",
    fps_override: Optional[float] = None,
    output_type: str = "testimonial",   # testimonial | review | experience | highlight
    progress_callback=None,
) -> dict:
    """
    Full Phase 0 pipeline:
    1. Validate file exists
    2. ffprobe metadata
    3. Extract audio if video input
    4. Save project.json
    5. Return project config dict

    Returns dict with keys: success, error, project_dir, config
    """
    # --- Validate input ---
    if not os.path.exists(source_file):
        return {"success": False, "error": f"File not found: {source_file}"}

    ext = Path(source_file).suffix.lower()
    is_video = ext in VIDEO_EXTENSIONS
    is_audio = ext in AUDIO_EXTENSIONS

    if not is_video and not is_audio:
        return {"success": False, "error": f"Unsupported file type: {ext}"}

    # --- Resolve output directory (Always beside source) ---
    project_dir = _resolve_project_dir(
        project_name=project_name,
        source_file=source_file
    )
    os.makedirs(project_dir, exist_ok=True)

    if progress_callback:
        progress_callback(f"Output folder: {project_dir}")

    # --- ffprobe ---
    info: MediaInfo = probe_media(source_file)
    if info.error:
        return {"success": False, "error": f"ffprobe failed: {info.error}"}

    fps = fps_override if fps_override else info.fps

    if progress_callback:
        progress_callback(
            f"Detected: {info.codec} | {info.width}×{info.height} | "
            f"{fps:.3f} fps | {info.duration:.1f}s"
        )

    # --- Extract audio ---
    working_audio = os.path.join(project_dir, "working_audio.wav")

    if is_video:
        if progress_callback:
            progress_callback("Extracting audio from video (16kHz mono WAV)...")
        ok, msg = extract_audio(source_file, working_audio)
        if not ok:
            return {"success": False, "error": f"Audio extraction failed: {msg}"}
        if progress_callback:
            progress_callback(msg)
    else:
        # Audio input — still convert to 16kHz mono WAV for Whisper
        if progress_callback:
            progress_callback("Converting audio to 16kHz mono WAV for Whisper...")
        ok, msg = extract_audio(source_file, working_audio)
        if not ok:
            return {"success": False, "error": f"Audio conversion failed: {msg}"}
        if progress_callback:
            progress_callback(msg)

    # --- Save project.json ---
    config = {
        "project_name": project_name,
        "source_file": os.path.abspath(source_file),
        "source_file_name": Path(source_file).name,
        "working_audio": os.path.abspath(working_audio),
        "is_video": is_video,
        "fps": fps,
        "fps_override": fps_override is not None,
        "duration": info.duration,
        "codec": info.codec,
        "resolution": f"{info.width}x{info.height}" if is_video else "",
        "audio_sample_rate": info.audio_sample_rate,
        "output_mode": "beside_source",
        # Output type (drives Gemini analysis)
        "output_type": output_type,
        # Phase options (defaults, user can change later)
        "language": "vi",
        "filler_option": "mark_only",
        "filler_threshold": 3,
        "iq_option": "answer_only",
        # Phase outputs
        "raw_srt": os.path.join(project_dir, "raw.srt"),
        "words_json": os.path.join(project_dir, "words.json"),
        "corrected_srt": os.path.join(project_dir, "corrected.srt"),
        "summary_txt": os.path.join(project_dir, "summary.txt"),
        "markers_json": os.path.join(project_dir, "markers.json"),
        "premiere_xml": os.path.join(project_dir, "premiere_sequence.xml"),
        "sequence_srt": os.path.join(project_dir, "sequence.srt"),
        "markers_report": os.path.join(project_dir, "markers_report.html"),
        "project_dir": os.path.abspath(project_dir),
    }

    config_path = os.path.join(project_dir, "project.json")
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)

    if progress_callback:
        progress_callback(f"Project '{project_name}' initialized ✓")

    return {"success": True, "config": config, "project_dir": project_dir}


def load_project(project_name: str, base_dir: str = "./workspace") -> Optional[dict]:
    """
    Load existing project.json.
    Searches the workspace index for projects.
    Returns None if not found.
    """
    index_path = os.path.join(base_dir, "_index.json")
    if os.path.exists(index_path):
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                index = json.load(f)
            if project_name in index:
                config_path = os.path.join(index[project_name], "project.json")
                if os.path.exists(config_path):
                    with open(config_path, "r", encoding="utf-8") as f:
                        return json.load(f)
        except:
            pass
    return None


def _update_workspace_index(project_name: str, project_dir: str, base_dir: str) -> None:
    """Keep a workspace index so projects saved beside source can still be found."""
    os.makedirs(base_dir, exist_ok=True)
    index_path = os.path.join(base_dir, "_index.json")
    index = {}
    if os.path.exists(index_path):
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                index = json.load(f)
        except:
            index = {}
    index[project_name] = os.path.abspath(project_dir)
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)


def save_project(config: dict) -> None:
    """Save updated project config back to project.json."""
    config_path = os.path.join(config["project_dir"], "project.json")
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


def clear_all_projects(base_dir: str = "./workspace") -> bool:
    """Clear the project index (forget all projects)."""
    index_path = os.path.join(base_dir, "_index.json")
    if os.path.exists(index_path):
        try:
            os.remove(index_path)
            return True
        except:
            return False
    return True


def import_project_by_dir(project_dir: str, base_dir: str = "./workspace") -> dict:
    """Import an existing project by its directory path."""
    if not os.path.isdir(project_dir):
        return {"success": False, "error": f"Not a directory: {project_dir}"}
        
    config_path = os.path.join(project_dir, "project.json")
    if not os.path.exists(config_path):
        return {"success": False, "error": f"project.json not found in {project_dir}"}
        
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        
        project_name = cfg.get("project_name")
        if not project_name:
            return {"success": False, "error": "Invalid project.json: missing project_name"}
            
        # Update the project's own config to make sure project_dir is correct/absolute
        cfg["project_dir"] = os.path.abspath(project_dir)
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            
        # Add to index
        _update_workspace_index(project_name, project_dir, base_dir)
        
        return {"success": True, "project_name": project_name, "config": cfg}
    except Exception as e:
        return {"success": False, "error": f"Import failed: {str(e)}"}


def list_projects(base_dir: str = "./workspace") -> list:
    """
    List all projects from the index.
    Returns list of {id, name, project_dir, output_mode} dicts.
    """
    projects = {}

    # Scan index for projects
    index_path = os.path.join(base_dir, "_index.json")
    if os.path.exists(index_path):
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                index = json.load(f)
            for name, pdir in index.items():
                config_path = os.path.join(pdir, "project.json")
                if os.path.exists(config_path):
                    with open(config_path, "r", encoding="utf-8") as f:
                        cfg = json.load(f)
                    projects[name] = {
                        "id": name,
                        "name": cfg.get("project_name", name),
                        "project_dir": cfg.get("project_dir", ""),
                        "output_mode": "beside_source",
                    }
        except:
            pass

    return sorted(projects.values(), key=lambda x: x["name"])
