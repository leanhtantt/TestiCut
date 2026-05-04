"""
utils/ffmpeg_helper.py — ffprobe metadata detection + ffmpeg audio extraction.
Uses subprocess; ffmpeg/ffprobe must be on PATH.
"""
import json
import os
import subprocess
from pathlib import Path
from typing import Optional

from utils.timecode import parse_fps


class MediaInfo:
    def __init__(self, path: str):
        self.source_path = path
        self.fps: float = 25.0
        self.duration: float = 0.0
        self.width: int = 0
        self.height: int = 0
        self.codec: str = ""
        self.audio_sample_rate: int = 0
        self.is_video: bool = False
        self.error: Optional[str] = None


def probe_media(file_path: str) -> MediaInfo:
    """
    Run ffprobe on file_path and return MediaInfo.
    Reads only the file header — very fast even on 4GB files.
    """
    info = MediaInfo(file_path)
    ext = Path(file_path).suffix.lower()
    video_exts = {".mp4", ".mov", ".mxf", ".avi", ".mkv", ".m4v", ".mts", ".m2ts"}
    info.is_video = ext in video_exts

    cmd = [
        "ffprobe",
        "-v", "quiet",
        "-print_format", "json",
        "-show_streams",
        "-show_format",
        file_path,
    ]

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=30
        )
        if result.returncode != 0:
            info.error = result.stderr
            return info

        data = json.loads(result.stdout)
        streams = data.get("streams", [])
        fmt = data.get("format", {})

        # Duration from format section (most reliable)
        info.duration = float(fmt.get("duration", 0))

        for stream in streams:
            codec_type = stream.get("codec_type", "")

            if codec_type == "video" and info.fps == 25.0:
                # Parse FPS — try r_frame_rate first, then avg_frame_rate
                fps_str = stream.get("r_frame_rate") or stream.get("avg_frame_rate", "25/1")
                try:
                    info.fps = parse_fps(fps_str)
                    if info.fps > 120 or info.fps < 1:   # sanity check
                        info.fps = 25.0
                except Exception:
                    info.fps = 25.0
                info.codec = stream.get("codec_name", "")
                info.width = stream.get("width", 0)
                info.height = stream.get("height", 0)

            elif codec_type == "audio":
                info.audio_sample_rate = int(stream.get("sample_rate", 0))

    except subprocess.TimeoutExpired:
        info.error = "ffprobe timeout"
    except json.JSONDecodeError as e:
        info.error = f"ffprobe JSON parse error: {e}"
    except FileNotFoundError:
        info.error = "ffprobe not found — please install ffmpeg and add to PATH"

    return info


def extract_audio(
    source_path: str,
    output_wav: str,
    sample_rate: int = 16000,
    channels: int = 1,
) -> tuple[bool, str]:
    """
    Extract audio from video (or re-encode audio file) to WAV 16kHz mono.
    Optimal format for Whisper.

    Returns: (success: bool, message: str)
    """
    os.makedirs(Path(output_wav).parent, exist_ok=True)

    cmd = [
        "ffmpeg",
        "-y",                    # overwrite if exists
        "-i", source_path,
        "-vn",                   # no video stream
        "-acodec", "pcm_s16le",  # 16-bit PCM WAV
        "-ar", str(sample_rate), # sample rate (16000 for Whisper)
        "-ac", str(channels),    # mono
        output_wav,
    ]

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=300
        )
        if result.returncode == 0:
            size_mb = os.path.getsize(output_wav) / (1024 * 1024)
            return True, f"Audio extracted: {output_wav} ({size_mb:.1f} MB)"
        else:
            return False, f"ffmpeg error: {result.stderr[-500:]}"
    except subprocess.TimeoutExpired:
        return False, "ffmpeg timeout (>5 min)"
    except FileNotFoundError:
        return False, "ffmpeg not found — please install ffmpeg and add to PATH"


def detect_speech_segments(
    audio_path: str,
    silence_threshold: str = "-35dB",
    min_silence_duration: float = 1.5,
    min_speech_duration: float = 1.0,
    padding_seconds: float = 0.3,
) -> list[tuple[float, float]]:
    """
    Use ffmpeg silencedetect to find speech segments (non-silent portions).
    Returns list of (start_sec, end_sec) tuples covering only speech.

    Args:
        audio_path:           Path to WAV file
        silence_threshold:    dB level below which is considered silence (default -35dB)
        min_silence_duration: Minimum silence length to split on (seconds)
        min_speech_duration:  Discard speech segments shorter than this
        padding_seconds:      Add padding around each speech segment to avoid clipping
    """
    import re as _re

    cmd = [
        "ffmpeg", "-i", audio_path,
        "-af", f"silencedetect=n={silence_threshold}:d={min_silence_duration}",
        "-f", "null", "-",
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        stderr = result.stderr
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return []

    # Parse silence periods from ffmpeg output
    silence_starts = [float(x) for x in _re.findall(r"silence_start:\s*([\d.]+)", stderr)]
    silence_ends   = [float(x) for x in _re.findall(r"silence_end:\s*([\d.]+)", stderr)]

    # Get total duration
    total_duration = 0.0
    dur_match = _re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", stderr)
    if dur_match:
        h, m, s = dur_match.groups()
        total_duration = int(h) * 3600 + int(m) * 60 + float(s)

    if not total_duration:
        return []  # Can't determine duration — fall back to full audio

    # Build silence pairs (handle case where audio starts mid-silence)
    if len(silence_ends) > len(silence_starts):
        silence_starts.insert(0, 0.0)

    silence_periods = list(zip(silence_starts, silence_ends))

    # Compute speech segments = gaps between silence periods
    speech_segments = []
    current_pos = 0.0

    for s_start, s_end in silence_periods:
        seg_start = max(0.0, current_pos - padding_seconds)
        seg_end   = min(total_duration, s_start + padding_seconds)
        if seg_end - seg_start >= min_speech_duration:
            speech_segments.append((seg_start, seg_end))
        current_pos = s_end

    # Final segment after last silence
    seg_start = max(0.0, current_pos - padding_seconds)
    if total_duration - seg_start >= min_speech_duration:
        speech_segments.append((seg_start, total_duration))

    return speech_segments


def extract_segment(
    audio_path: str,
    output_path: str,
    start_sec: float,
    end_sec: float,
) -> bool:
    """
    Extract a time segment from audio using ffmpeg.
    Returns True if successful.
    """
    cmd = [
        "ffmpeg", "-y",
        "-i", audio_path,
        "-ss", f"{start_sec:.3f}",
        "-to", f"{end_sec:.3f}",
        "-acodec", "pcm_s16le",
        "-ar", "16000",
        "-ac", "1",
        output_path,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return result.returncode == 0
    except Exception:
        return False

