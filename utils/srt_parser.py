"""
utils/srt_parser.py — Parse and write SRT subtitle files.

CRITICAL RULE: NEVER add, remove, or reorder entries.
Entry count before == entry count after at all times.
"""
import re
from dataclasses import dataclass, field
from typing import List


@dataclass
class SRTEntry:
    index: int          # 1-based sequential number
    tc_in: str          # '00:02:15,200'
    tc_out: str         # '00:02:45,000'
    text: str           # may be multi-line, joined with \n
    tc_in_sec: float = 0.0
    tc_out_sec: float = 0.0

    def __post_init__(self):
        from utils.timecode import srt_tc_to_seconds
        self.tc_in_sec = srt_tc_to_seconds(self.tc_in)
        self.tc_out_sec = srt_tc_to_seconds(self.tc_out)

    @property
    def duration(self) -> float:
        return self.tc_out_sec - self.tc_in_sec


def parse_srt(content: str) -> List[SRTEntry]:
    """
    Parse SRT string → list of SRTEntry.
    Handles Windows (CRLF) and Unix (LF) line endings.
    """
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n{2,}", content.strip())
    entries: List[SRTEntry] = []

    for block in blocks:
        lines = block.strip().splitlines()
        if len(lines) < 2:
            continue
        # Line 0: index
        try:
            idx = int(lines[0].strip())
        except ValueError:
            continue
        # Line 1: timecode
        tc_line = lines[1].strip()
        tc_match = re.match(
            r"(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,\.]\d{3})",
            tc_line,
        )
        if not tc_match:
            continue
        tc_in = tc_match.group(1).replace(".", ",")
        tc_out = tc_match.group(2).replace(".", ",")
        # Remaining lines: text
        text = "\n".join(lines[2:]).strip()
        entries.append(SRTEntry(index=idx, tc_in=tc_in, tc_out=tc_out, text=text))

    return entries


def parse_srt_file(path: str) -> List[SRTEntry]:
    """Read SRT file → list of SRTEntry."""
    with open(path, "r", encoding="utf-8-sig") as f:
        content = f.read()
    return parse_srt(content)


def entries_to_srt(entries: List[SRTEntry]) -> str:
    """Convert list of SRTEntry → SRT string."""
    blocks = []
    for i, e in enumerate(entries, start=1):
        block = f"{i}\n{e.tc_in} --> {e.tc_out}\n{e.text}"
        blocks.append(block)
    return "\n\n".join(blocks) + "\n"


def write_srt(entries: List[SRTEntry], path: str) -> None:
    """Write list of SRTEntry → SRT file."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(entries_to_srt(entries))


def validate_entry_count(before: List[SRTEntry], after: List[SRTEntry]) -> None:
    """
    Raise ValueError if entry count changed.
    Called after LLM correction to enforce CRITICAL RULE.
    """
    if len(before) != len(after):
        raise ValueError(
            f"[SRT VALIDATION FAILED] Entry count changed: "
            f"{len(before)} before → {len(after)} after. "
            f"LLM must not add or remove entries!"
        )


def count_fillers(text: str, filler_words: List[str]) -> int:
    """Count filler word occurrences in text (case-insensitive)."""
    text_lower = text.lower()
    count = 0
    for fw in filler_words:
        # Word boundary matching
        pattern = r"\b" + re.escape(fw.lower()) + r"\b"
        count += len(re.findall(pattern, text_lower))
    return count
