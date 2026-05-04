# TestiCut — Testimonial Auto Cut Tool
## Implementation Plan v3 (Final)

**Tóm tắt:** Công cụ tự động hóa quy trình phỏng vấn testimonial: setup project → extract audio (nếu input là video) → bóc băng Whisper → sửa sub LLM → đánh dấu in/out theo Q&A → xuất FCP7 XML + re-timed SRT cho Premiere Pro + markers report cho CapCut. **Không cắt file vật lý.**

---

## Nguyên Tắc Thiết Kế

> [!IMPORTANT]
> **Không cắt file vật lý — XML reference-based**
>
> FCP7 XML chỉ lưu: đường dẫn file gốc + timecode IN/OUT + label. Premiere Pro tự dựng timeline và trim từ file nguồn — không tốn disk space, không mất chất lượng.

> [!NOTE]
> **ffmpeg được dùng có giới hạn** — chỉ cho 2 việc tiện ích:
> 1. **Extract audio** từ video (2-4GB → WAV 16kHz ~20MB, xử lý trong vài giây)
> 2. **Đọc metadata** (FPS, codec, duration) qua `ffprobe` từ header file — không đọc toàn bộ file

---

## Quyết Định Kỹ Thuật (Final)

| Hạng mục | Lựa chọn |
|---|---|
| **Whisper** | Docker HTTP API — `http://localhost:9000/asr` |
| **LLM** | Gemini API (`gemini-2.0-flash` / `gemini-1.5-pro`) |
| **Input file** | **Video (MP4/MOV/MXF) HOẶC Audio (MP3/WAV/M4A)** |
| **Audio extract** | ffmpeg tự tách audio từ video — user không cần làm thủ công |
| **FPS detect** | ffprobe tự đọc từ metadata file — có thể override thủ công |
| **Nhập câu hỏi** | File `.txt`/`.json` HOẶC nhập tay trên UI |
| **Giao diện** | Web UI (Flask + HTML/CSS/JS) |
| **Export PR** | FCP7 XML + `sequence.srt` re-timed |
| **Export CapCut** | Markers report HTML (CapCut không hỗ trợ XML) |
| **ffmpeg** | ✅ Dùng — nhưng CHỈ cho extract audio + đọc metadata |

---

## Ràng Buộc Quan Trọng

> [!CAUTION]
> **Phase 2 — LLM Correction: KHÔNG ĐƯỢC XÓA BẤT KỲ ENTRY NÀO**
> LLM chỉ được phép **sửa text**. Tuyệt đối **không được**:
> - Xóa hoặc gộp các entry bị lỗi (ậm ừ, ngập ngừng)
> - Xóa các entry câm / tiếng ồn
> - Xóa các câu hỏi của người phỏng vấn
> - Thay đổi timestamp của bất kỳ entry nào
>
> Sau Phase 2 sẽ có **validation tự động**: so sánh entry count trước/sau — lệch là báo lỗi, không chạy tiếp.

---

## Architecture Pipeline (Revised)

```
INPUT
  └── File video (MP4/MOV/MXF 2-4GB) HOẶC Audio (MP3/WAV/M4A)
  └── Danh sách câu hỏi (file hoặc UI)
        │
        ▼
[Phase 0] PROJECT SETUP
  ffprobe tự đọc FPS, codec, duration từ file header
  Nếu là video → ffmpeg extract audio → working_audio.wav (16kHz mono)
  User xác nhận / override thông số: FPS, tên project
        │
        ▼
[Phase 1] TRANSCRIPTION
  Gửi working_audio.wav → Whisper Docker API → raw.srt
        │
        ▼
[Phase 2] LLM CORRECTION  ⚠️ CHỈ SỬA TEXT, GIỮ NGUYÊN TIMECODE
  Gemini API → corrected.srt + summary.txt
  → Validate: entry count trước = sau
        │
        ▼
[Phase 3] Q&A MATCHING
  Gemini API map câu hỏi → markers.json
  (in/out timestamp từng đoạn A01, A02...)
  → User review & chỉnh sửa markers trên UI
        │
        ▼
[Phase 4] EXPORT
  ├── premiere_sequence.xml   (FCP7 XML — PR tự dựng timeline từ file GỐC)
  ├── sequence.srt            ⭐ SRT re-timed khớp với sequence timeline
  ├── markers_report.html     (Report cho CapCut — đọc và cắt tay)
  └── markers_report.pdf      (Optional)
```

> [!NOTE]
> **Tại sao cần `sequence.srt`?**
> Sau khi PR import XML và dựng sequence (ví dụ 7 phút), timecode của sequence bắt đầu từ `00:00:00` — không còn khớp với `corrected.srt` gốc (timecode từ file 20 phút nữa).
> `sequence.srt` được re-calculate: ánh xạ từng entry SRT gốc sang vị trí tương ứng trên sequence timeline → import vào PR là subtitle khớp ngay, **không cần làm lại auto-sub.**

---

## Proposed Changes

### Phase 0 — Project Setup

#### [NEW] `project_setup.py`

**Bước 1 — Nhận file input (video hoặc audio):**
- User upload hoặc chọn đường dẫn file trên UI
- Detect loại file: video (MP4/MOV/MXF) hay audio (MP3/WAV/M4A)

**Bước 2 — Đọc metadata bằng ffprobe:**
```bash
ffprobe -v quiet -print_format json -show_streams input.mp4
```
- Đọc ngay từ header file, không cần đọc toàn bộ 4GB — gần như tức thì
- Lấy: `fps` (ví dụ 29.97), `duration`, `codec`, `resolution`
- Hiển thị lên UI để user xác nhận hoặc override thủ công

**Bước 3 — Extract audio nếu input là video:**
```bash
ffmpeg -i input.mp4 -vn -acodec pcm_s16le -ar 16000 -ac 1 working_audio.wav
```
- `-vn`: bỏ qua video stream, chỉ lấy audio
- `-ar 16000 -ac 1`: convert sang 16kHz mono — format tối ưu cho Whisper
- File 4GB video → WAV ~25MB trong vài giây
- Nếu input đã là audio: skip bước này

**Bước 4 — Lưu project config:**
```json
{
  "project_name": "interview_client_A",
  "source_file": "C:/footage/interview.mp4",
  "working_audio": "workspace/interview_client_A/working_audio.wav",
  "fps": 29.97,
  "duration": 1203.5,
  "codec": "h264",
  "resolution": "1920x1080"
}
```

**Thư viện:** `subprocess` (ffmpeg/ffprobe), `json`

---

### Phase 1 — Transcription

#### [NEW] `transcribe.py`

- POST `working_audio.wav` đến Whisper Docker API:
  ```
  POST http://localhost:9000/asr
  Body: { audio: <working_audio.wav>, response_format: "srt", language: "vi" }
  ```
- Lưu → `/workspace/<project>/raw.srt`
- Polling progress trên UI

**Thư viện:** `requests`

---

### Phase 2 — LLM Correction

#### [NEW] `correct_srt.py`

- Parse `raw.srt` → list `{index, timestamp_in, timestamp_out, text}`
- Chunk ~80 entry/lần → gửi Gemini với prompt cứng:

```
LUẬT BẮT BUỘC:
- Trả về ĐÚNG số lượng entry như input (không thêm, không xóa)
- KHÔNG thay đổi bất kỳ index hay timestamp nào
- Chỉ sửa TEXT nếu có lỗi chính tả / nhận dạng sai tiếng Việt
- Giữ nguyên entry câm, tiếng ừ, câu hỏi của người phỏng vấn
```

- Gộp chunks → `corrected.srt`
- **Validate:** `len(raw_entries) == len(corrected_entries)` → lỗi thì dừng
- Call thêm Gemini tóm tắt toàn bộ → `summary.txt`

---

### Phase 3 — Q&A Matching + Intelligence Analysis

#### [NEW] `match_qa.py`

**3A — Q&A Matching cơ bản + Phân loại chất lượng segment**

- Đọc `corrected.srt` + danh sách câu hỏi
- Gửi Gemini với prompt mở rộng:

```
Đây là transcript buổi phỏng vấn (SRT format với timestamp).

DANH SÁCH CÂU HỊI (do user nhập):
  Q01: "Bạn cảm thấy thế nào khi dùng sản phẩm?"
  Q02: "Lý do bạn chọn thương hiệu chúng tôi?"
  ...

Nhiệm vụ:
1. Nhận diện đoạn người PHỊNG VẤN đang hỏi — kể cả khi Whisper transcribe mờ/sai
   → So sánh NỘI DUNG SRT với danh sách câu hỏi (fuzzy match, không cần khớp chính xác)
   → Dùng NGỮ CẢNH (xuất hiện ngay trước câu trả lời tương ứng) để xác định nếu text mờ
   → Đánh type = "interviewer_question" + khớp với Q-id nào
2. Xác định TẤT CẢ đoạn câu trả lời (kể cả take lỗi, ngập ngừng)
3. Phân loại từng đoạn theo type (xem schema)
4. Đề xuất best_take — đoạn hoàn chỉnh, tự nhiên nhất

Phân loại type:
- "interviewer_question" → Đoạn người phỏng vấn đang hỏi — LOẠI KHỜI EXPORT 🚧
- "clean"                → Câu trả lời trôi chảy, đầy đủ ✅ (mặc định xuất ra XML)
- "filler_heavy"         → Nhiều "ừm ờ à thì là", ngập ngừng ⚠️
- "retry_rejected"       → Người nói bắt đầu lại vì nói sai/lỡ ❌
- "best_take"            → LLM chọn là take tốt nhất cho câu hỏi này ⭐

Trả về JSON theo schema.
```

- Output: `markers.json` với schema mở rộng:

```json
{
  "source_file": "interview_01.mp4",
  "filler_option": "mark_only",
  "questions": [
    {
      "id": "Q01",
      "question": "Bạn cảm thấy thế nào khi dùng sản phẩm?",
      "best_take_label": "A02",
      "segments": [
        {
          "label": "IQ",
          "type": "interviewer_question",
          "matched_question_id": "Q01",
          "in": "00:02:08,000",
          "out": "00:02:14,500",
          "in_seconds": 128.0,
          "out_seconds": 134.5,
          "whisper_text": "mghm bạn m cảm thấy nhờ ản phẩm nh thế n...",
          "note": "Whisper transcribe mờ nhưng khớp ngữ cảnh với Q01. Đây là ranh giới IN của nhóm Q01.",
          "include_in_export": false
        },
        {
          "label": "A01",
          "type": "retry_rejected",
          "in": "00:02:14,600",
          "out": "00:02:18,000",
          "in_seconds": 134.6,
          "out_seconds": 138.0,
          "filler_count": 3,
          "note": "Người nói dừng lại 'Tôi cảm... xin lỗi để tôi nói lại'",
          "include_in_export": false
        },
        {
          "label": "A02",
          "type": "best_take",
          "in": "00:02:18,100",
          "out": "00:02:45,000",
          "in_seconds": 138.1,
          "out_seconds": 165.0,
          "filler_count": 1,
          "note": "Take hoàn chỉnh, tự nhiên",
          "include_in_export": true
        }
      ]
    }
  ]
}
```

---

**3B — Filler Word Option (cấu hình trước khi chạy Phase 3)**

> [!NOTE]
> Whisper là AI — nó **sẽ detect** các từ đệm tiếng Việt: "ừm", "ờ", "à", "thì là", "cái là", "kiểu như"...
> Các từ này xuất hiện trong `corrected.srt` với timestamp riêng.
> User chọn 1 trong 3 chế độ trên UI **trước khi** gửi Gemini:

| Mode | Hành vi |
|---|---|
| `keep_all` | Giữ nguyên mọi filler trong SRT + trong segment — tự nhiên nhất |
| `mark_only` | Giữ nhưng đánh dấu `filler_count` để user biết đoạn nào nhiều filler |
| `exclude_heavy` | Tự động bỏ segment có `filler_count > threshold` khỏi export list |

Threshold mặc định: `filler_count > 3` → coi là `filler_heavy`

---

**3C — Best-Take Selection Logic của LLM**

Gemini đọc SRT theo thứ tự thời gian, hiểu được các pattern:

```
Pattern 1 — Signal rõ ràng (dễ detect):
  "Xin lỗi để tôi nói lại"
  "Ý tôi muốn nói là..."
  "Thật ra thì..."
  → Đánh dấu đoạn TRƯỚC là retry_rejected

Pattern 2 — Nội dung lặp lại (context-based):
  A01: "Tôi thích sản phẩm vì chất lượng..."  ← incomplete, câu bị cắt
  A02: "Tôi thích sản phẩm vì chất lượng rất tốt và giá hợp lý"  ← hoàn chỉnh hơn
  → LLM chọn A02 là best_take

Pattern 3 — Nội dung bổ sung (cả hai đều giữ):
  A01: Trả lời câu hỏi chính  ← clean
  A02: Thêm ví dụ cụ thể      ← cũng clean, bổ sung cho A01
  → Cả hai đều include_in_export: true
```

**User có thể override** trên UI:
- Thay đổi `include_in_export` của từng segment
- Thay đổi `best_take_label`
- Xem note của LLM để hiểu lý do

- **Web UI hiển thị markers** với color-coding theo type:
  - 🚧 `interviewer_question` → xám — tự động bỏ, định ranh giới nhóm
  - 🟢 `best_take` / `clean` → xanh
  - 🟡 `filler_heavy` → vàng
  - 🔴 `retry_rejected` → đỏ, mặc định bỏ qua

---

**3D — Interviewer Question Detection (Nhận diện câu hỏi người phỏng vấn)**

> [!IMPORTANT]
> **Người phỏng vấn không đeo mic → Whisper nghe mờ** — text có thể sai hoàn toàn.
> Tuy nhiên LLM vẫn nhận ra được nhờ **2 dấu hiệu kết hợp**:
> 1. **Fuzzy text match**: SRT text có vài từ khớp gần đúng với câu hỏi trong list
> 2. **Vị trí ngữ cảnh**: xuất hiện ngay TRƯỜC đoạn trả lời của câu hỏi tương ứng

**Tại sao việc này quan trọng?**

Việc phát hiện đoạn người phỏng vấn giúp xác định chính xác điểm IN/OUT của từng nhóm câu hỏi:

```
Timeline thực tế (Whisper SRT):

  [im lặng / noise]  [❓ IQ01 — mờ]  [A01 retry]  [A02 best] ... [❓ IQ02 — mờ]  [A01 best] ...
  ───────────────────────────────────────────────────────────────────────────
                   └── Q01 GROUP IN                               └── Q02 GROUP IN
                              └─────────────── Q01 GROUP OUT ──┘

Không có IQ detection:  IN = đầu đoạn trả lời (sau retry)
  → bỏ sót câu hỏi để xuất trong sequence

Có IQ detection:        IN = đầu đoạn câu hỏi (IQ)
  → XML sequence có thể include cả IQ nếu muốn, hoặc chỉ answer
  → User chọn: include câu hỏi trong clip xuất ra hay chỉ answer?
```

**Option trên UI cho IQ:**

| Option | Hành vi trong XML export |
|---|---|
| `answer_only` | IN = đầu câu trả lời (sau IQ), IQ bỏ hẳn |
| `include_question` | IN = đầu đoạn IQ, clip gồm cả câu hỏi — để context đầy đủ hơn |

Default: `answer_only` (testimonial thường chỉ cần phần trả lời)

---

### Phase 4 — Export Module (XML + Re-timed SRT + Report)

#### [NEW] `export.py`

**4A — FCP7 XML cho Premiere Pro (3 lớp nhận diện)**

> [!NOTE]
> File XML xuất ra **2 loại structure song song**:
> 1. **N sequences riêng** — mỗi câu hỏi = 1 sequence độc lập, tên là nội dung câu hỏi
> 2. **1 master sequence tổng** — toàn bộ clip xếp liền nhau, có marker đánh dấu ranh giới từng Q

---

**Lớp 1 — Sequence riêng per câu hỏi (quan trọng nhất)**

```xml
<xmeml version="5">

  <!-- ===== SEQUENCE RIÊNG CHO TỪNG CÂU HỎI ===== -->

  <sequence id="seq_Q01">
    <name>Q01 — Bạn cảm thấy thế nào khi dùng sản phẩm?</name>
    <media>
      <audio><track>
        <clipitem id="Q01_A01">
          <name>A01 | Q01 — Cảm nhận sản phẩm</name>
          <in>4053</in>   <!-- 135.2s × 30fps -->
          <out>4950</out> <!-- 165.0s × 30fps -->
          <file id="src"><pathurl>file:///C:/footage/interview.mp4</pathurl></file>
        </clipitem>
        <clipitem id="Q01_A02">
          <name>A02 | Q01 — Cảm nhận sản phẩm (sửa lại)</name>
          <in>5163</in>   <!-- 172.1s × 30fps -->
          <out>5715</out> <!-- 190.5s × 30fps -->
          <file id="src"/>
        </clipitem>
      </track></audio>
    </media>
  </sequence>

  <sequence id="seq_Q02">
    <name>Q02 — Lý do bạn chọn thương hiệu chúng tôi?</name>
    <media>
      <audio><track>
        <clipitem id="Q02_A01">
          <name>A01 | Q02 — Lý do chọn thương hiệu</name>
          <in>9300</in>   <!-- 310.0s × 30fps -->
          <out>10500</out><!-- 350.0s × 30fps -->
          <file id="src"/>
        </clipitem>
      </track></audio>
    </media>
  </sequence>

  <!-- ===== MASTER SEQUENCE TỔNG HỢP (có markers) ===== -->

  <sequence id="seq_master">
    <name>MASTER — TestiCut_Interview_01 (All Q&amp;A)</name>
    <media>
      <audio><track>
        <!-- Q01 clips -->
        <clipitem id="m_Q01_A01">
          <name>Q01 | A01 — Cảm nhận sản phẩm</name>
          <start>0</start>    <!-- vị trí trên timeline master -->
          <end>894</end>      <!-- 29.8s × 30fps -->
          <in>4053</in>
          <out>4950</out>
          <file id="src"/>
        </clipitem>
        <clipitem id="m_Q01_A02">
          <name>Q01 | A02 — Cảm nhận sản phẩm</name>
          <start>894</start>
          <end>1506</end>     <!-- 894 + 612 (20.4s) -->
          <in>5163</in>
          <out>5715</out>
          <file id="src"/>
        </clipitem>
        <!-- Q02 clips -->
        <clipitem id="m_Q02_A01">
          <name>Q02 | A01 — Lý do chọn thương hiệu</name>
          <start>1506</start>
          <end>2706</end>     <!-- 1506 + 1200 (40s) -->
          <in>9300</in>
          <out>10500</out>
          <file id="src"/>
        </clipitem>
      </track></audio>
    </media>

    <!-- ===== SEQUENCE MARKERS — Ranh giới từng câu hỏi ===== -->
    <marker>
      <name>🟢 Q01 — Cảm nhận sản phẩm</name>
      <comment>Câu hỏi 1: Bạn cảm thấy thế nào khi dùng sản phẩm? | 2 đoạn trả lời</comment>
      <in>0</in>   <!-- frame bắt đầu Q01 trên master timeline -->
    </marker>
    <marker>
      <name>🔵 Q02 — Lý do chọn thương hiệu</name>
      <comment>Câu hỏi 2: Lý do bạn chọn thương hiệu chúng tôi? | 1 đoạn trả lời</comment>
      <in>1506</in> <!-- frame bắt đầu Q02 trên master timeline -->
    </marker>

  </sequence>

</xmeml>
```

**Kết quả sau khi import vào Premiere Pro:**

```
📁 Project Panel
└── 📁 TestiCut_Interview_01/
    ├── 🎬 Q01 — Bạn cảm thấy thế nào khi dùng sản phẩm?
    │       Timeline: [A01 29.8s][A02 20.4s]
    ├── 🎬 Q02 — Lý do bạn chọn thương hiệu chúng tôi?
    │       Timeline: [A01 40s]
    └── 🎬 MASTER — TestiCut_Interview_01 (All Q&A)
            Timeline: [Q01|A01][Q01|A02]▲[Q02|A01]▲
                                        M1         M2
                               "🟢 Q01..." "🔵 Q02..."
```

→ User **double click vào sequence Q01** → chỉ thấy clips của câu hỏi 1  
→ Mở **MASTER sequence** → thấy toàn bộ, markers màu đánh dấu ranh giới rõ ràng  
→ **Không cần dò thủ công** bất kỳ clip nào

---

**4B ⭐ — Re-timed SRT (`sequence.srt`)**

Vấn đề: Sau khi PR dựng sequence 7 phút từ file gốc 20 phút, timecode sequence bắt đầu từ `00:00:00` — `corrected.srt` gốc không còn khớp nữa.

Giải pháp: Tính lại timecode từng entry SRT theo công thức:
```
timeline_start[i] = Σ duration của tất cả đoạn trước đoạn i

new_timecode = original_timecode - segment_in + timeline_start
```

Ví dụ:
```
markers.json:
  Q01_A01: in=135.2s → out=165.0s  (duration=29.8s, timeline_start=0s)
  Q01_A02: in=172.1s → out=192.5s  (duration=20.4s, timeline_start=29.8s)
  Q02_A01: in=310.0s → out=350.0s  (duration=40.0s, timeline_start=50.2s)

corrected.srt entry gốc:
  #47: 00:02:17,000→00:02:20,000 "Tôi cảm thấy rất hài lòng"
  (nằm trong Q01_A01, original=137s)

sequence.srt entry mới:
  new = 137.0 - 135.2 + 0 = 1.8s
  → 00:00:01,800→00:00:04,800 "Tôi cảm thấy rất hài lòng" ✅

corrected.srt entry gốc:
  #98: 00:05:12,000→00:05:15,000 "Đặc biệt là chất lượng dịch vụ"
  (nằm trong Q02_A01, original=312s)

sequence.srt entry mới:
  new = 312.0 - 310.0 + 50.2 = 52.2s
  → 00:00:52,200→00:00:55,200 "Đặc biệt là chất lượng dịch vụ" ✅
```

Output `sequence.srt`: import thẳng vào Premiere cùng với XML → subtitle khớp hoàn hảo, **không cần làm lại auto-sub, không cần sửa lại.**

---

**4C — Markers Report cho CapCut**

File `markers_report.html`:
- Bảng danh sách từng câu hỏi
- Từng đoạn: timestamp IN – OUT gốc, duration, label
- Audio player inline để nghe preview từng đoạn
- Nút in PDF

---

### Web UI — Giao Diện (6 bước)

#### [NEW] `app.py` — Flask

Routes:
| Route | Chức năng |
|---|---|
| `GET /` | Dashboard / Stepper UI |
| `POST /api/setup` | Upload file + detect metadata + extract audio |
| `POST /api/transcribe` | Trigger Phase 1 |
| `POST /api/correct` | Trigger Phase 2 |
| `POST /api/questions` | Lưu câu hỏi |
| `POST /api/match` | Trigger Phase 3 |
| `GET /api/markers` | Lấy markers để hiển thị/edit |
| `POST /api/markers` | Lưu markers đã chỉnh sửa |
| `POST /api/export` | Trigger Phase 4 → xuất XML + SRT + Report |
| `GET /api/download/<file>` | Download file output |
| `GET /api/status/<task_id>` | Polling progress |

#### [NEW] `frontend/`

**Stepper UI (6 bước):**
```
Step 1: Upload File (video hoặc audio)
        → ffprobe đọc metadata → hiển thị FPS/duration/codec
        → Nếu video: extract audio tự động
        → User xác nhận / override FPS
Step 2: Transcribe (Whisper)
Step 3: Review & Fix Subtitle (editable SRT viewer)
Step 4: Add Questions (file upload hoặc nhập tay)
Step 5: Review Markers (bảng in/out, có thể chỉnh tay)
Step 6: Export → XML + sequence.srt + CapCut Report
```

- **Step 1**: Hiển thị card thông số file: FPS, duration, codec, resolution. Input box override FPS nếu cần
- **Step 3**: SRT dạng editable table, user có thể sửa text (không sửa timestamp)
- **Step 5**: Bảng markers, chỉnh IN/OUT bằng input number hoặc timecode
- **Step 6**: 2 nút riêng: **"Export cho Premiere Pro"** + **"Export Report CapCut"**

---

### Cấu Trúc File Dự Án

```
TestiCut/
  ├── app.py                    # Flask server
  ├── config.py                 # WHISPER_URL, GEMINI_API_KEY, OUTPUT_DIR
  ├── .env                      # API keys (gitignore)
  ├── project_setup.py          # Phase 0 — ffprobe detect + ffmpeg extract audio
  ├── transcribe.py             # Phase 1 — Whisper
  ├── correct_srt.py            # Phase 2 — Gemini sửa SRT
  ├── match_qa.py               # Phase 3 — Gemini map Q&A
  ├── export.py                 # Phase 4 — XML + re-timed SRT + HTML report
  ├── utils/
  │   ├── srt_parser.py         # Parse/write SRT, validate entry count
  │   ├── timecode.py           # timecode ↔ seconds ↔ frames
  │   └── ffmpeg_helper.py      # Wrapper: extract audio + ffprobe metadata
  ├── frontend/
  │   ├── index.html
  │   ├── style.css
  │   └── app.js
  ├── workspace/                # gitignore
  │   └── <project_name>/
  │       ├── project.json      # Config: source_file, fps, duration...
  │       ├── working_audio.wav # Audio đã extract (16kHz mono)
  │       ├── raw.srt
  │       ├── corrected.srt
  │       ├── summary.txt
  │       ├── markers.json
  │       ├── premiere_sequence.xml
  │       ├── sequence.srt      ← Re-timed SRT cho sequence PR
  │       └── markers_report.html
  ├── requirements.txt
  └── README.md
```

---

## Tech Stack (Final)

| Thành phần | Công nghệ | Ghi chú |
|---|---|---|
| Language | Python 3.10+ | |
| Transcription | Whisper Docker HTTP API | `http://localhost:9000/asr` |
| LLM | Gemini API | `google-generativeai` |
| LLM Model | `gemini-2.0-flash` | Flash nhanh, đủ tốt cho tiếng Việt |
| Audio extract | ffmpeg | Từ video → WAV 16kHz mono, vài giây |
| Metadata detect | ffprobe | Đọc FPS/codec từ header, tức thì |
| Video cutting | ❌ Không dùng | XML reference-based, không cắt file |
| Timeline export | FCP7 XML + `sequence.srt` | PR import trực tiếp |
| CapCut export | HTML report | Thủ công, CapCut không hỗ trợ XML |
| Web server | Flask | |
| Frontend | HTML + Vanilla CSS + JS | |
| Config | `.env` + `python-dotenv` | |

---

## Verification Plan

### Automated
- `srt_parser.py`: parse → write → entry count không đổi
- `timecode.py`: test convert `00:02:15,200` ↔ `135.2` seconds ↔ frame số

### Manual End-to-End
1. Upload audio ~5 phút → transcribe → kiểm tra `raw.srt`
2. Correct → validate entry count bằng nhau
3. Nhập 3 câu hỏi → review `markers.json` trên UI
4. Export → **import `premiere_sequence.xml` vào Premiere Pro thực tế**
5. Kiểm tra PR tạo đúng sequence, đúng in/out point, đúng thứ tự Q01/Q02
6. Mở `markers_report.html` → kiểm tra bảng markers hiển thị đúng
