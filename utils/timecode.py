"""
utils/timecode.py — Timecode conversion utilities
"""
import re


def srt_tc_to_seconds(tc: str) -> float:
    """
    Convert SRT timecode 'HH:MM:SS,mmm' → float seconds.
    E.g. '00:02:15,200' → 135.2
    """
    tc = tc.strip().replace(",", ".")
    parts = tc.split(":")
    if len(parts) != 3:
        raise ValueError(f"Invalid SRT timecode: {tc!r}")
    h, m, s = parts
    return int(h) * 3600 + int(m) * 60 + float(s)


def seconds_to_srt_tc(seconds: float) -> str:
    """
    Convert float seconds → SRT timecode 'HH:MM:SS,mmm'.
    E.g. 135.2 → '00:02:15,200'
    """
    if seconds < 0:
        seconds = 0.0
    total_ms = round(seconds * 1000)
    ms = total_ms % 1000
    total_s = total_ms // 1000
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def seconds_to_frames(seconds: float, fps: float) -> int:
    """
    Convert seconds → frame number for FCP7 XML.
    E.g. 135.2s @ 30fps → 4056
    """
    return round(seconds * fps)


def frames_to_seconds(frames: int, fps: float) -> float:
    """Convert frame number → seconds."""
    return frames / fps


def srt_tc_to_frames(tc: str, fps: float) -> int:
    """Convert SRT timecode directly → frame number."""
    return seconds_to_frames(srt_tc_to_seconds(tc), fps)


def parse_fps(fps_str) -> float:
    """
    Parse fps from ffprobe output.
    Handles '30/1', '30000/1001' (29.97), '25', 30.0, etc.
    """
    if isinstance(fps_str, (int, float)):
        return float(fps_str)
    s = str(fps_str).strip()
    if "/" in s:
        num, den = s.split("/")
        return round(float(num) / float(den), 6)
    return float(s)
