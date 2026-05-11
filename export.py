"""
export.py — Phase 4: Generate FCP7 XML + re-timed SRT + HTML report.

Outputs:
  - premiere_sequence.xml  (FCP7 XML — reference-based, no physical cutting)
  - sequence.srt           (re-timed SRT matching the sequence timeline)
  - markers_report.html    (CapCut-friendly visual report)
"""
import json
import os
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Optional

from utils.srt_parser import parse_srt_file, SRTEntry
from utils.timecode import (
    srt_tc_to_seconds, seconds_to_srt_tc, seconds_to_frames
)


# ─────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────

def _get_export_segments(markers: dict) -> list:
    """
    Flatten all segments with include_in_export=true across all questions.
    Returns list of dicts with added 'question_id', 'question_text', 'timeline_start'.
    """
    segments = []
    timeline_cursor = 0.0  # seconds from start of sequence

    for q in markers.get("questions", []):
        qid = q.get("id", "Q?")
        qtext = q.get("question", "")
        for seg in q.get("segments", []):
            if not seg.get("include_in_export", False):
                continue
            seg_in = seg.get("in_seconds", 0.0)
            seg_out = seg.get("out_seconds", 0.0)
            duration = seg_out - seg_in
            segments.append({
                **seg,
                "question_id": qid,
                "question_text": qtext,
                "timeline_start": timeline_cursor,
                "timeline_end": timeline_cursor + duration,
            })
            timeline_cursor += duration

    return segments


# ─────────────────────────────────────────────────
# 4A: FCP7 XML
# ─────────────────────────────────────────────────

def _build_fcp7_xml(
    markers: dict,
    source_file: str,
    project_name: str,
    fps: float,
    export_segments: list,
) -> str:
    """Build high-quality FCP7 XML with bins and nested sequences."""
    import re
    tb = round(fps)   # timebase (integer FPS, e.g. 30)
    ntsc = "TRUE" if abs(fps - round(fps)) > 0.01 else "FALSE"
    source_name = Path(source_file).name
    source_url = Path(source_file).as_uri().replace("file://", "file://localhost/")

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE xmeml>',
        '<xmeml version="4">',
        '  <project>',
        f'    <name>INEC Interview - {project_name}</name>',
        '    <children>',
        '',
        '      <!-- ============================================================ -->',
        '      <!-- BIN 1: Clip gốc                                              -->',
        '      <!-- ============================================================ -->',
        '      <bin>',
        '        <name>Clip gốc</name>',
        '        <children>',
        f'          <clip id="masterclip-1" explodedTracks="true">',
        '            <ismasterclip>TRUE</ismasterclip>',
        f'            <name>{source_name}</name>',
        '            <rate>',
        f'              <timebase>{tb}</timebase>',
        f'              <ntsc>{ntsc}</ntsc>',
        '            </rate>',
        '            <in>-1</in>',
        '            <out>-1</out>',
        '            <media>',
        '              <video>',
        '                <track>',
        '                  <clipitem id="clipitem-master-v">',
        f'                    <name>{source_name}</name>',
        '                    <rate>',
        f'                      <timebase>{tb}</timebase>',
        f'                      <ntsc>{ntsc}</ntsc>',
        '                    </rate>',
        '                    <file id="file-1">',
        f'                      <name>{source_name}</name>',
        f'                      <pathurl>{source_url}</pathurl>',
        '                      <rate>',
        f'                        <timebase>{tb}</timebase>',
        f'                        <ntsc>{ntsc}</ntsc>',
        '                      </rate>',
        '                      <media>',
        '                        <video>',
        '                          <samplecharacteristics>',
        '                            <rate>',
        f'                              <timebase>{tb}</timebase>',
        f'                              <ntsc>{ntsc}</ntsc>',
        '                            </rate>',
        '                            <width>1920</width>',
        '                            <height>1080</height>',
        '                            <pixelaspectratio>square</pixelaspectratio>',
        '                          </samplecharacteristics>',
        '                        </video>',
        '                        <audio>',
        '                          <samplecharacteristics>',
        '                            <depth>16</depth>',
        '                            <samplerate>44100</samplerate>',
        '                          </samplecharacteristics>',
        '                          <channelcount>2</channelcount>',
        '                        </audio>',
        '                      </media>',
        '                    </file>',
        '                  </clipitem>',
        '                </track>',
        '              </video>',
        '              <audio>',
        '                <track>',
        f'                  <clipitem id="clipitem-master-a1">',
        f'                    <name>{source_name}</name>',
        '                    <rate>',
        f'                      <timebase>{tb}</timebase>',
        f'                      <ntsc>{ntsc}</ntsc>',
        '                    </rate>',
        '                    <file id="file-1" />',
        '                    <sourcetrack>',
        '                      <mediatype>audio</mediatype>',
        '                      <trackindex>1</trackindex>',
        '                    </sourcetrack>',
        '                  </clipitem>',
        '                </track>',
        '                <track>',
        f'                  <clipitem id="clipitem-master-a2">',
        f'                    <name>{source_name}</name>',
        '                    <rate>',
        f'                      <timebase>{tb}</timebase>',
        f'                      <ntsc>{ntsc}</ntsc>',
        '                    </rate>',
        '                    <file id="file-1" />',
        '                    <sourcetrack>',
        '                      <mediatype>audio</mediatype>',
        '                      <trackindex>2</trackindex>',
        '                    </sourcetrack>',
        '                  </clipitem>',
        '                </track>',
        '              </audio>',
        '            </media>',
        '          </clip>',
        '        </children>',
        '      </bin>',
        '',
        '      <!-- ============================================================ -->',
        '      <!-- BIN 2: Nested sequences (A sq)                               -->',
        '      <!-- Mỗi A sq = 1 câu hỏi, chứa các đoạn A được cắt từ clip gốc  -->',
        '      <!-- Tên sq = đoạn đầu ngắn gọn của câu hỏi Q                     -->',
        '      <!-- ============================================================ -->',
        '      <bin>',
        '        <name>Sequences</name>',
        '        <children>'
    ]

    q_sequences_data = [] # List of (qid, qtext, total_frames, id_safe, qid_formatted)
    
    valid_q_idx = 1
    for q in markers.get("questions", []):
        qid_raw = q.get("id", f"Q{valid_q_idx:02d}")
        # Skip MASTER from auto-analysis, but keep others
        if qid_raw == "MASTER" and len(markers.get("questions", [])) > 1:
            continue
            
        qtext = q.get("question", "")
        qsegs = [s for s in q.get("segments", []) if s.get("include_in_export")]
        if not qsegs:
            continue

        # Format QID to Q01, Q02, etc.
        match = re.search(r'\d+', qid_raw)
        if match:
            num = int(match.group())
            qid_formatted = f"Q{num:02d}"
        else:
            qid_formatted = f"Q{valid_q_idx:02d}"
            
        # Pre-compute frames
        q_frames_list = []
        for seg in qsegs:
            seg_in_f  = seconds_to_frames(seg.get("in_seconds", 0), fps)
            seg_out_f = seconds_to_frames(seg.get("out_seconds", 0), fps)
            dur_f = seg_out_f - seg_in_f
            if dur_f > 0:
                q_frames_list.append((seg, seg_in_f, seg_out_f, dur_f))
        
        if not q_frames_list:
            continue

        q_total_frames = sum(d for _, _, _, d in q_frames_list)
        qid_safe = qid_formatted.replace(" ", "_").lower()
        q_name_xml = f"{qid_formatted} | {qtext[:60]}"
        
        q_sequences_data.append((qid_raw, qtext, q_total_frames, qid_safe, qid_formatted))

        # Build cool comments
        frame_ranges = ", ".join([f"frame {in_f}-{out_f}" for _, in_f, out_f, _ in q_frames_list])
        if len(q_frames_list) > 1:
            dur_calc_parts = " + ".join([f"({out_f}-{in_f})" for _, in_f, out_f, _ in q_frames_list])
            dur_calc_vals = " + ".join([f"{d}" for _, _, _, d in q_frames_list])
            dur_comment = f"<!-- duration = tổng các đoạn A: {dur_calc_parts} = {dur_calc_vals} = {q_total_frames} -->"
        else:
            in_f, out_f, d = q_frames_list[0][1], q_frames_list[0][2], q_frames_list[0][3]
            dur_comment = f"<!-- duration = ({out_f}-{in_f}) = {d} -->"
        
        lines += [
            '',
            '          <!-- ─────────────────────────────────────────────────────── -->',
            f'          <!-- A sq {valid_q_idx}: {qid_formatted} = "{qtext[:50]}{"..." if len(qtext)>50 else ""}" -->',
            f'          <!-- {len(q_frames_list)} đoạn A: {frame_ranges} -->',
            '          <!-- ─────────────────────────────────────────────────────── -->',
            f'          <sequence id="seq-{qid_safe}">',
            f'            <name>{q_name_xml}</name>',
            f'            <duration>{q_total_frames}</duration>',
            f'            {dur_comment}',
            '            <rate>',
            f'              <timebase>{tb}</timebase>',
            f'              <ntsc>{ntsc}</ntsc>',
            '            </rate>',
            '            <timecode>',
            '              <rate>',
            f'                <timebase>{tb}</timebase>',
            f'                <ntsc>{ntsc}</ntsc>',
            '              </rate>',
            '              <string>00:00:00:00</string>',
            '              <frame>0</frame>',
            '              <displayformat>NDF</displayformat>',
            '            </timecode>',
            '            <media>',
            '              <video>',
            '                <format>',
            '                  <samplecharacteristics>',
            '                    <rate>',
            f'                      <timebase>{tb}</timebase>',
            f'                      <ntsc>{ntsc}</ntsc>',
            '                    </rate>',
            '                    <width>1920</width>',
            '                    <height>1080</height>',
            '                    <pixelaspectratio>square</pixelaspectratio>',
            '                  </samplecharacteristics>',
            '                </format>',
            '                <track>'
        ]

        tl_cursor = 0
        for si, (seg, seg_in_f, seg_out_f, dur_f) in enumerate(q_frames_list, 1):
            comment_start = f"<!-- vị trí trên timeline của sq này: bắt đầu từ {tl_cursor} -->" if si == 1 else f"<!-- nối tiếp đoạn {si-1}: {tl_cursor} -->"
            comment_end = f"<!-- {tl_cursor} + duration = {tl_cursor + dur_f} -->"
            lines += [
                f'                  <!-- Đoạn A thứ {si} của {qid_formatted} -->',
                f'                  <clipitem id="{qid_safe}-clip{si}-v">',
                f'                    <name>{q_name_xml}</name>',
                f'                    <duration>{dur_f}</duration>',
                '                    <rate>',
                f'                      <timebase>{tb}</timebase>',
                f'                      <ntsc>{ntsc}</ntsc>',
                '                    </rate>',
                f'                    <start>{tl_cursor}</start>       {comment_start}',
                f'                    <end>{tl_cursor + dur_f}</end>         {comment_end}',
                f'                    <in>{seg_in_f}</in>           <!-- timecode IN trên clip gốc -->',
                f'                    <out>{seg_out_f}</out>        <!-- timecode OUT trên clip gốc -->',
                '                    <masterclipid>masterclip-1</masterclipid>',
                '                    <file id="file-1" />',
                '                  </clipitem>'
            ]
            tl_cursor += dur_f

        lines += [
            '                </track>',
            '              </video>',
            '              <audio>'
        ]

        # Audio Track 1
        lines.append('                <track>')
        tl_cursor = 0
        for si, (seg, seg_in_f, seg_out_f, dur_f) in enumerate(q_frames_list, 1):
            lines += [
                f'                  <clipitem id="{qid_safe}-clip{si}-a1">',
                f'                    <name>{q_name_xml}</name>',
                f'                    <duration>{dur_f}</duration>',
                f'                    <rate><timebase>{tb}</timebase><ntsc>{ntsc}</ntsc></rate>',
                f'                    <start>{tl_cursor}</start>',
                f'                    <end>{tl_cursor + dur_f}</end>',
                f'                    <in>{seg_in_f}</in>',
                f'                    <out>{seg_out_f}</out>',
                '                    <masterclipid>masterclip-1</masterclipid>',
                '                    <file id="file-1" />',
                '                    <sourcetrack>',
                '                      <mediatype>audio</mediatype>',
                '                      <trackindex>1</trackindex>',
                '                    </sourcetrack>',
                '                  </clipitem>'
            ]
            tl_cursor += dur_f
        lines.append('                </track>')

        # Audio Track 2
        lines.append('                <track>')
        tl_cursor = 0
        for si, (seg, seg_in_f, seg_out_f, dur_f) in enumerate(q_frames_list, 1):
            lines += [
                f'                  <clipitem id="{qid_safe}-clip{si}-a2">',
                f'                    <name>{q_name_xml}</name>',
                f'                    <duration>{dur_f}</duration>',
                f'                    <rate><timebase>{tb}</timebase><ntsc>{ntsc}</ntsc></rate>',
                f'                    <start>{tl_cursor}</start>',
                f'                    <end>{tl_cursor + dur_f}</end>',
                f'                    <in>{seg_in_f}</in>',
                f'                    <out>{seg_out_f}</out>',
                '                    <masterclipid>masterclip-1</masterclipid>',
                '                    <file id="file-1" />',
                '                    <sourcetrack>',
                '                      <mediatype>audio</mediatype>',
                '                      <trackindex>2</trackindex>',
                '                    </sourcetrack>',
                '                  </clipitem>'
            ]
            tl_cursor += dur_f
        lines.append('                </track>')

        lines += [
            '              </audio>',
            '            </media>',
            '          </sequence>'
        ]
        
        valid_q_idx += 1

    lines += [
        '        </children>',
        '      </bin>',
        ''
    ]

    # MASTER Sequence
    total_master_frames = sum(d for _, _, d, _, _ in q_sequences_data)
    if len(q_sequences_data) > 1:
        dur_calc_vals = " + ".join([f"{d}" for _, _, d, _, _ in q_sequences_data])
        master_dur_comment = f"<!-- duration = tổng duration của tất cả A sq: {dur_calc_vals} = {total_master_frames} -->"
    else:
        master_dur_comment = f"<!-- duration = {total_master_frames} -->"
        
    lines += [
        '      <!-- ============================================================ -->',
        '      <!-- MASTER SEQUENCE                                              -->',
        '      <!-- Chứa tất cả A sq nested theo thứ tự Q1 → Q2 → ... → Qn     -->',
        '      <!-- Mỗi clipitem ở đây KHÔNG reference file-1 mà reference seq-qX-->',
        '      <!-- ============================================================ -->',
        '      <sequence id="seq-master">',
        f'        <name>MASTER - {project_name}</name>',
        f'        <duration>{total_master_frames}</duration>',
        f'        {master_dur_comment}',
        '        <rate>',
        f'          <timebase>{tb}</timebase>',
        f'          <ntsc>{ntsc}</ntsc>',
        '        </rate>',
        '        <timecode>',
        '          <rate>',
        f'            <timebase>{tb}</timebase>',
        f'            <ntsc>{ntsc}</ntsc>',
        '          </rate>',
        '          <string>00:00:00:00</string>',
        '          <frame>0</frame>',
        '          <displayformat>NDF</displayformat>',
        '        </timecode>',
        '        <media>',
        '          <video>',
        '            <format>',
        '              <samplecharacteristics>',
        '                <rate>',
        f'                  <timebase>{tb}</timebase>',
        f'                  <ntsc>{ntsc}</ntsc>',
        '                </rate>',
        '                <width>1920</width>',
        '                <height>1080</height>',
        '                <pixelaspectratio>square</pixelaspectratio>',
        '              </samplecharacteristics>',
        '            </format>',
        '            <track>'
    ]

    tl_cursor = 0
    for qi, (qid, qtext, q_dur, qid_safe, qid_formatted) in enumerate(q_sequences_data, 1):
        comment_start = f"<!-- bắt đầu ngay sau Q{qi-1} -->" if qi > 1 else ""
        comment_end = f"<!-- {tl_cursor} + {q_dur} -->" if qi > 1 else ""
        lines += [
            f'              <!-- Nested sq {qid_formatted} đặt vào Master{", nối tiếp Q" + str(qi-1) if qi > 1 else ""} -->',
            f'              <clipitem id="master-q{qi}-v">',
            f'                <name>A{qi:02d}</name>',
            f'                <duration>{q_dur}</duration>',
            '                <rate>',
            f'                  <timebase>{tb}</timebase>',
            f'                  <ntsc>{ntsc}</ntsc>',
            '                </rate>',
            f'                <start>{tl_cursor}</start>          {comment_start}'.rstrip(),
            f'                <end>{tl_cursor + q_dur}</end>             {comment_end}'.rstrip(),
            '                <in>0</in>',
            f'                <out>{q_dur}</out>',
            f'                <sequence id="seq-{qid_safe}" />   <!-- KEY: reference tới A sq, không phải file -->' if qi == 1 else f'                <sequence id="seq-{qid_safe}" />   <!-- KEY: reference tới A sq -->',
            '              </clipitem>'
        ]
        tl_cursor += q_dur

    lines += [
        '            </track>',
        '          </video>',
        '          <audio>'
    ]

    # Master Audio Track 1
    lines.append('            <track>')
    tl_cursor = 0
    for qi, (qid, qtext, q_dur, qid_safe, qid_formatted) in enumerate(q_sequences_data, 1):
        lines += [
            f'              <clipitem id="master-q{qi}-a1">',
            f'                <name>A{qi:02d}</name>',
            f'                <duration>{q_dur}</duration>',
            f'                <rate><timebase>{tb}</timebase><ntsc>{ntsc}</ntsc></rate>',
            f'                <start>{tl_cursor}</start><end>{tl_cursor + q_dur}</end>',
            f'                <in>0</in><out>{q_dur}</out>',
            f'                <sequence id="seq-{qid_safe}" />',
            '                <sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>',
            '              </clipitem>'
        ]
        tl_cursor += q_dur
    lines.append('            </track>')

    # Master Audio Track 2
    lines.append('            <track>')
    tl_cursor = 0
    for qi, (qid, qtext, q_dur, qid_safe, qid_formatted) in enumerate(q_sequences_data, 1):
        lines += [
            f'              <clipitem id="master-q{qi}-a2">',
            f'                <name>A{qi:02d}</name>',
            f'                <duration>{q_dur}</duration>',
            f'                <rate><timebase>{tb}</timebase><ntsc>{ntsc}</ntsc></rate>',
            f'                <start>{tl_cursor}</start><end>{tl_cursor + q_dur}</end>',
            f'                <in>0</in><out>{q_dur}</out>',
            f'                <sequence id="seq-{qid_safe}" />',
            '                <sourcetrack><mediatype>audio</mediatype><trackindex>2</trackindex></sourcetrack>',
            '              </clipitem>'
        ]
        tl_cursor += q_dur
    lines.append('            </track>')

    lines += [
        '          </audio>',
        '        </media>',
        '      </sequence>',
        '',
        '    </children>',
        '  </project>',
        '</xmeml>',
        ''
    ]

    return "\n".join(lines)


# ─────────────────────────────────────────────────
# 4B: Re-timed SRT
# ─────────────────────────────────────────────────

def _build_sequence_srt(corrected_entries: List[SRTEntry], export_segments: list) -> str:
    """
    Re-time corrected SRT entries to match the sequence timeline.

    For each export segment: new_tc = original_tc - seg_in + timeline_start
    Only include entries that fall within an export segment's [in, out] range.
    """
    new_entries = []
    entry_index = 1

    for seg in export_segments:
        seg_in = seg.get("in_seconds", 0.0)
        seg_out = seg.get("out_seconds", 0.0)
        tl_start = seg["timeline_start"]
        offset = tl_start - seg_in

        for e in corrected_entries:
            # Include entry if it overlaps with this segment
            if e.tc_out_sec <= seg_in or e.tc_in_sec >= seg_out:
                continue

            new_in = max(0.0, e.tc_in_sec + offset)
            new_out = max(0.0, e.tc_out_sec + offset)

            # Clamp to segment boundaries
            seg_tl_end = seg["timeline_end"]
            new_in = min(new_in, seg_tl_end)
            new_out = min(new_out, seg_tl_end)

            if new_out <= new_in:
                continue

            new_entries.append(
                f"{entry_index}\n"
                f"{seconds_to_srt_tc(new_in)} --> {seconds_to_srt_tc(new_out)}\n"
                f"{e.text}"
            )
            entry_index += 1

    return "\n\n".join(new_entries) + "\n"


# ─────────────────────────────────────────────────
# 4C: HTML Report for CapCut
# ─────────────────────────────────────────────────

SEGMENT_TYPE_META = {
    "interviewer_question": ("⬜", "#6b7280", "Câu hỏi người phỏng vấn"),
    "best_take":            ("🟢", "#16a34a", "Best take"),
    "clean":                ("🟢", "#22c55e", "Câu trả lời tốt"),
    "filler_heavy":         ("🟡", "#ca8a04", "Nhiều filler"),
    "retry_rejected":       ("🔴", "#dc2626", "Lỗi / nói lại"),
}


def _build_html_report(markers: dict, project_name: str, source_file_name: str) -> str:
    questions = markers.get("questions", [])
    rows = []

    for q in questions:
        qid = q.get("id", "")
        qtext = q.get("question", "")
        best = q.get("best_take_label", "")
        segs = q.get("segments", [])

        rows.append(f"""
        <div class="question-group" id="{qid}">
          <div class="q-header">
            <span class="q-badge">{qid}</span>
            <span class="q-text">{qtext}</span>
            <span class="q-meta">{len([s for s in segs if s.get('include_in_export')])} đoạn xuất • Best: {best}</span>
          </div>
          <table class="seg-table">
            <thead><tr>
              <th>Label</th><th>Type</th><th>IN</th><th>OUT</th>
              <th>Duration</th><th>Fillers</th><th>Export</th><th>Note</th>
            </tr></thead>
            <tbody>""")

        for seg in segs:
            t = seg.get("type", "clean")
            emoji, color, label_text = SEGMENT_TYPE_META.get(t, ("⬜", "#666", t))
            in_tc = seg.get("in", "—")
            out_tc = seg.get("out", "—")
            in_s = seg.get("in_seconds", 0)
            out_s = seg.get("out_seconds", 0)
            dur = out_s - in_s
            fillers = seg.get("filler_count", "—")
            note = seg.get("note", "")
            whisper_text = seg.get("whisper_text", "")
            inc = "✅" if seg.get("include_in_export") else "❌"
            badge_style = f"background:{color}22;color:{color};border:1px solid {color}"

            rows.append(f"""
              <tr class="seg-row {'export-yes' if seg.get('include_in_export') else 'export-no'}">
                <td><strong>{seg.get('label','')}</strong></td>
                <td><span class="type-badge" style="{badge_style}">{emoji} {label_text}</span></td>
                <td class="mono">{in_tc}</td>
                <td class="mono">{out_tc}</td>
                <td class="mono">{dur:.1f}s</td>
                <td>{fillers}</td>
                <td style="text-align:center;font-size:1.2em">{inc}</td>
                <td class="note-cell">{note}{(' <br><em class="whisper-text">' + whisper_text + '</em>') if whisper_text else ''}</td>
              </tr>""")

        rows.append("            </tbody></table></div>")

    q_html = "\n".join(rows)

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>TestiCut Report — {project_name}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: 'Segoe UI', system-ui, sans-serif; background: #0f172a; color: #e2e8f0; padding: 24px; }}
  h1 {{ font-size: 1.8em; color: #f8fafc; margin-bottom: 4px; }}
  .meta {{ color: #94a3b8; font-size: 0.9em; margin-bottom: 24px; }}
  .question-group {{ background: #1e293b; border-radius: 12px; margin-bottom: 20px; overflow: hidden; border: 1px solid #334155; }}
  .q-header {{ display: flex; align-items: center; gap: 12px; padding: 14px 20px; background: #1e3a5f; flex-wrap: wrap; }}
  .q-badge {{ background: #3b82f6; color: white; border-radius: 6px; padding: 3px 10px; font-weight: 700; font-size: 0.9em; white-space: nowrap; }}
  .q-text {{ font-weight: 600; color: #f0f9ff; flex: 1; }}
  .q-meta {{ color: #93c5fd; font-size: 0.8em; white-space: nowrap; }}
  .seg-table {{ width: 100%; border-collapse: collapse; font-size: 0.85em; }}
  .seg-table th {{ background: #0f172a; color: #64748b; padding: 8px 12px; text-align: left; font-weight: 600; font-size: 0.8em; text-transform: uppercase; letter-spacing: 0.05em; }}
  .seg-table td {{ padding: 10px 12px; border-bottom: 1px solid #1e293b; vertical-align: top; }}
  .seg-row.export-yes {{ background: #0f2a1a; }}
  .seg-row.export-no {{ background: #1e293b; opacity: 0.7; }}
  .seg-row:hover {{ background: #1e3a5f !important; opacity: 1 !important; }}
  .type-badge {{ border-radius: 20px; padding: 3px 10px; font-size: 0.8em; font-weight: 600; white-space: nowrap; }}
  .mono {{ font-family: 'Courier New', monospace; font-size: 0.9em; color: #7dd3fc; }}
  .note-cell {{ color: #94a3b8; font-size: 0.85em; max-width: 300px; }}
  .whisper-text {{ color: #475569; font-size: 0.85em; }}
  .summary-bar {{ display: flex; gap: 16px; background: #1e293b; border-radius: 10px; padding: 16px 24px; margin-bottom: 24px; flex-wrap: wrap; }}
  .summary-item {{ text-align: center; }}
  .summary-item .val {{ font-size: 2em; font-weight: 700; color: #38bdf8; }}
  .summary-item .lbl {{ font-size: 0.75em; color: #64748b; text-transform: uppercase; }}
</style>
</head>
<body>
<h1>🎬 TestiCut Report</h1>
<p class="meta">Project: <strong>{project_name}</strong> | Source: {source_file_name}</p>

<div class="summary-bar">
  <div class="summary-item"><div class="val">{len(questions)}</div><div class="lbl">Câu hỏi</div></div>
  <div class="summary-item"><div class="val">{sum(len([s for s in q.get('segments',[]) if s.get('include_in_export')]) for q in questions)}</div><div class="lbl">Đoạn xuất</div></div>
  <div class="summary-item"><div class="val">{sum(len(q.get('segments',[])) for q in questions)}</div><div class="lbl">Tổng segments</div></div>
</div>

{q_html}

<p style="color:#334155;font-size:0.8em;margin-top:24px;text-align:center">Generated by TestiCut</p>
</body>
</html>"""


# ─────────────────────────────────────────────────
# Main export function
# ─────────────────────────────────────────────────

def run_export(
    markers_json_path: str,
    corrected_srt_path: str,
    source_file: str,
    project_name: str,
    fps: float,
    xml_output_path: str,
    srt_output_path: str,
    report_output_path: str,
    progress_callback=None,
) -> tuple[bool, str]:
    """
    Phase 4 full export pipeline.

    Returns: (success, message)
    """
    # Load markers
    if not os.path.exists(markers_json_path):
        return False, f"markers.json not found: {markers_json_path}"

    with open(markers_json_path, "r", encoding="utf-8") as f:
        markers = json.load(f)
    markers["source_file"] = source_file

    # Load corrected SRT
    if not os.path.exists(corrected_srt_path):
        return False, f"SRT file not found: {corrected_srt_path}"
    corrected_entries = parse_srt_file(corrected_srt_path)

    # Build export segments (ordered, with timeline positions)
    export_segments = _get_export_segments(markers)
    if not export_segments:
        return False, "No segments marked for export. Check markers.json and include_in_export flags."

    if progress_callback:
        progress_callback(f"Exporting {len(export_segments)} segments @ {fps:.3f} fps...")

    os.makedirs(Path(xml_output_path).parent, exist_ok=True)

    # 4A — FCP7 XML
    xml_content = _build_fcp7_xml(markers, source_file, project_name, fps, export_segments)
    with open(xml_output_path, "w", encoding="utf-8") as f:
        f.write(xml_content)
    if progress_callback:
        progress_callback(f"✓ FCP7 XML saved → {Path(xml_output_path).name}")

    # 4B — Re-timed SRT
    sequence_srt = _build_sequence_srt(corrected_entries, export_segments)
    with open(srt_output_path, "w", encoding="utf-8") as f:
        f.write(sequence_srt)
    if progress_callback:
        progress_callback(f"✓ sequence.srt saved ({sequence_srt.count(chr(10)+chr(10))+1} entries)")

    # 4C — HTML Report
    html_content = _build_html_report(
        markers, project_name, Path(source_file).name
    )
    with open(report_output_path, "w", encoding="utf-8") as f:
        f.write(html_content)
    if progress_callback:
        progress_callback(f"✓ markers_report.html saved")

    total_duration = export_segments[-1]["timeline_end"] if export_segments else 0
    return True, (
        f"Phase 4 complete: {len(export_segments)} segments exported, "
        f"total duration {total_duration:.1f}s ({total_duration/60:.1f} min)"
    )
