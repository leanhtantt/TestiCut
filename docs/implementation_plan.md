# TestiCut — Phân tích & Kế hoạch Cải thiện Toàn diện

## Tổng quan

Rà soát toàn bộ project TestiCut: 8 vấn đề chính cần fix + 7 điểm cải thiện backend/logic.

---

## 🔴 Nhóm A — 8 Vấn đề chính cần Fix

---

### A1: Đề xuất câu hỏi luôn ~9, không theo số lượng content đã trim

**Root cause:** [app.py:398-408](file:///f:/Code/MyWork/TestiCut/app.py#L398-L408)

Prompt hardcode `"6-10 câu hỏi"`. Không đọc markers.json nên không biết có bao nhiêu segments/blocks.

**Fix:**
- Đọc `markers.json` → đếm segments đã trim
- Prompt: `"Đề xuất ĐÚNG {n} câu hỏi"` với `n = số segments`
- Fallback nếu chưa có markers: đếm chủ đề từ transcript

---

### A2: Đề xuất câu hỏi xong phải lưu vào hệ thống luôn

**Root cause:** [app.js:586-609](file:///f:/Code/MyWork/TestiCut/frontend/app.js#L586-L609)

`suggestQuestions()` chỉ populate mảng frontend `questions[]`, không ghi vào markers.json. User phải export → import — bất tiện.

**Fix:**
- Backend: `/api/suggest-questions` tự động ghi câu hỏi vào `markers.json`
  - Mỗi câu hỏi map với 1 nhóm segments tương ứng (chia đều hoặc Gemini tự map)
- Frontend: Sau suggest → auto-call `saveMarkers()` + cập nhật textarea ngữ cảnh Step 2

---

### A3: Gemini cắt theo timeline 1 chiều, không reorder cho mạch lạc

**Root cause:** [analyze.py:446-525](file:///f:/Code/MyWork/TestiCut/analyze.py#L446-L525)

Segments luôn sort chronological. Pass 3 chỉ loại bỏ clip, **không reorder**.

**Fix:**
- Pass 3 prompt thêm tiêu chí sắp xếp: _"Trả về `approved` theo thứ tự kể chuyện: mở đầu → phát triển → cao trào → kết"_
- Parse Pass 3: reorder `final_segments` theo thứ tự `approved` list
- Cập nhật `timeline_start/end` sau reorder

---

### A4: Duration sau cắt quá ngắn — muốn 3-4p nhưng ra <2p

**Root cause:** [analyze.py:165-194](file:///f:/Code/MyWork/TestiCut/analyze.py#L165-L194)

Pass 2 yêu cầu `"TỐI ĐA 2-3 câu đỉnh nhất"` per block → mỗi peak chỉ ~3-8s. 
Tổng: 5-7 blocks × 2-3 câu × ~5s ≈ 50-100s < 2 phút.

**Fix:**
- Thay chiến lược Pass 2: extract **đoạn trả lời hoàn chỉnh** chứa câu vàng, không phải chỉ 1-2 câu
- Thêm **duration budget** vào prompt: tính `target / số_blocks` → mỗi block nên giữ ~X giây
- Pass 3 chỉ trim nếu vượt target, KHÔNG aggressive cắt khi đã dưới target
- **Duration guard** sau Pass 3: nếu tổng < 70% target → fallback giữ thêm segments từ Pass 2

---

### A5: XML export tạo sequence AUTO + MASTER trùng nhau, không có cấu trúc Q&A

**Root cause:** [analyze.py:535-548](file:///f:/Code/MyWork/TestiCut/analyze.py#L535-L548) + [export.py:131-228](file:///f:/Code/MyWork/TestiCut/export.py#L131-L228)

`analyze.py` nhét tất cả segments vào **1 question duy nhất** `id="AUTO"`. Khi export:
- `export.py` tạo 1 per-question sequence `AUTO` (chứa K01-K22)
- Rồi tạo 1 sequence `MASTER` (cũng chứa K01-K22) → **y hệt nhau**
- Không có phân nhóm theo câu hỏi, không có markers ý nghĩa

**Fix:**
- Sau khi có suggested questions (A2), **nhóm segments theo câu hỏi** trong markers.json
- Mỗi question group → 1 per-question sequence trong XML
- MASTER sequence = tổng hợp tất cả Q, **có markers tại ranh giới câu hỏi**
- Nếu chưa có questions → tạo 1 sequence duy nhất (không tạo MASTER trùng)

---

### A6: Thiếu bước tự đánh giá chất lượng (self-evaluation)

**Hiện tại:** Pipeline kết thúc sau Pass 3. Không có kiểm tra: "output đã đạt chưa? Có coherent không? Duration có ok không?"

**Fix — thêm Pass 4 (Evaluation):**
- Input: danh sách final segments + transcript gốc + target duration
- Gemini đánh giá: flow, coherence, duration coverage, emotional arc
- Output JSON:
  ```json
  {
    "overall_score": 8.5,
    "flow_score": 9,
    "coverage_score": 7,
    "duration_ok": true,
    "issues": ["Thiếu phần kết, nên thêm segment cuối"],
    "suggestion": "Có thể thêm K12 để có câu chúc mừng kết thúc"
  }
  ```
- Nếu `overall_score < 6` → tự động re-run Pass 2+3 với params điều chỉnh
- Hiển thị điểm đánh giá ở frontend Step 3

---

### A7: Model selection — chỉ dùng 2 model + swap chậm

**Root cause:** [app.py:620-635](file:///f:/Code/MyWork/TestiCut/app.py#L620-L635) + [index.html:29-34](file:///f:/Code/MyWork/TestiCut/frontend/index.html#L29-L34)

1. UI liệt kê 4 model cũ (`2.0-flash`, `1.5-pro`, `3.1-pro-preview`, `3-flash-preview`)
2. Swap chậm vì `gemini_health()` gọi `generate_content("Hi")` mỗi lần check (line 631) — tốn 2-5s
3. Mỗi module hardcode model default khác nhau
4. `checkGeminiHealth()` chạy mỗi 60s → cũng gọi `generate_content("Hi")`

**Fix:**
- UI chỉ giữ 2 model: `gemini-3.1-flash-preview` và `gemini-3.1-pro-preview`
- Health check: **không gọi `generate_content`** — chỉ verify API key hợp lệ bằng `client.models.get(model_name)` (lightweight, <200ms)
- Swap model: chỉ update env + module vars, **không re-check health**
- Centralize model config: tất cả module đọc `os.getenv("GEMINI_MODEL")` realtime, bỏ biến `GEMINI_MODEL` module-level

---

### A8: Transcript dài → tràn context window → output tệ

**Hiện tại:** [analyze.py:401](file:///f:/Code/MyWork/TestiCut/analyze.py#L401) Pass 1 gửi **toàn bộ transcript** cho Gemini. Transcript 20+ phút có thể là 10,000+ words → tiệm cận hoặc vượt context limit.

**Fix — Chunked analysis cho transcript dài:**
- Tính `len(transcript)` trước khi gửi
- Nếu > 8000 chars → chia transcript thành chunks overlap:
  - Mỗi chunk ~6000 chars, overlap 500 chars ở đầu/cuối
  - Chạy Pass 1 trên từng chunk → merge blocks (dedup overlap regions)
- Pass 2 và 3: input đã nhỏ (chỉ các blocks) nên không cần chunk
- Thêm prompt engineering: _"Đây là phần {i}/{n} của transcript. Hãy xử lý phần này."_
- Alternative: dùng `gemini-3.1-pro-preview` có context window lớn hơn cho transcript dài, tự switch

---

## 🟡 Nhóm B — 7 Điểm cải thiện Backend/Logic

### B1: `match_qa.py` dùng SDK cũ `google.generativeai`
[match_qa.py:13](file:///f:/Code/MyWork/TestiCut/match_qa.py#L13) — Tất cả module khác dùng `google.genai`. Cần thống nhất.

### B2: Không có error boundary cho Gemini API
[analyze.py:402](file:///f:/Code/MyWork/TestiCut/analyze.py#L402) — Không wrap try/except. API timeout → crash thread, task treo.

### B3: Task memory leak
[app.py:22](file:///f:/Code/MyWork/TestiCut/app.py#L22) — `_tasks: dict = {}` chỉ tăng. Thêm TTL cleanup.

### B4: GEMINI_MODEL hardcode khác nhau mỗi module
- `analyze.py:24` → `"gemini-2.0-flash"`
- `correct_srt.py:17` → `"gemini-3-flash-preview"`
- `match_qa.py:23` → `"gemini-2.0-flash"`
- `generate_content.py:12` → `"gemini-3-flash-preview"`

→ Centralize: tất cả đọc `os.getenv()` realtime.

### B5: Mouth-safe padding bug
[analyze.py:323-324](file:///f:/Code/MyWork/TestiCut/analyze.py#L323-L324) — Dùng `out_seconds` chưa cập nhật của segment trước.

### B6: Frontend không show tổng duration sau analyze
User không biết tổng thời lượng trim cho đến khi export. Cần show ở Step 3.

### B7: Project session isolation
Hiện tại `_tasks` là global dict, shared giữa mọi project. Gemini client tạo mới mỗi lần nhưng không có namespace riêng. Nếu 2 project chạy song song → task IDs có thể xung đột log.

**Fix:**
- Prefix task ID bằng project name: `{project_name}_{uuid[:8]}`
- Mỗi task lưu `project_name` metadata
- Frontend filter log theo project hiện tại

---

## Proposed Changes

### Component 1: analyze.py — Fix duration + reorder + chunking + self-eval

#### [MODIFY] [analyze.py](file:///f:/Code/MyWork/TestiCut/analyze.py)

1. **Pass 2 refactor**: "Đoạn trả lời hoàn chỉnh" thay vì "2-3 câu vàng"
   - Duration budget: `target_per_block = target_duration / num_blocks`
   - Prompt: giữ đoạn hoàn chỉnh context → peak → kết ý
2. **Pass 3 refactor**: Thêm reorder
   - `"approved"` = ordered list theo narrative flow
   - Duration guard: nếu < 70% target → giữ thêm
3. **Pass 4 (NEW)**: Self-evaluation
   - Đánh giá flow, coverage, duration → score + suggestions
4. **Chunked Pass 1**: Nếu transcript > 8000 chars → chia chunk overlap
5. **Markers output refactor**: Nhóm segments theo topic (chuẩn bị cho question mapping)
6. **Error boundary**: Wrap tất cả Gemini calls trong try/except
7. **Bỏ module-level GEMINI_MODEL**: Đọc `os.getenv()` realtime

---

### Component 2: app.py — Questions auto-save + model swap + session isolation

#### [MODIFY] [app.py](file:///f:/Code/MyWork/TestiCut/app.py)

1. **`/api/suggest-questions`**: Đọc markers → đếm segments → prompt dynamic → auto-save
2. **`/api/gemini/health`**: Bỏ `generate_content("Hi")` → dùng `client.models.get()`
3. **`/api/gemini/model`**: Chỉ set env, không re-check
4. **Bỏ module-level `GEMINI_MODEL`** ở tất cả modules (B4)
5. **Task isolation**: Prefix task ID bằng project name
6. **Task cleanup**: Xóa tasks cũ hơn 1 giờ

---

### Component 3: export.py — Fix XML duplicate sequences

#### [MODIFY] [export.py](file:///f:/Code/MyWork/TestiCut/export.py)

1. Nếu markers chỉ có 1 question (`AUTO`) → tạo 1 MASTER sequence duy nhất, **không tạo per-question sequence trùng**
2. Khi có nhiều questions → per-question sequences + MASTER tổng hợp
3. MASTER sequence thêm markers tại ranh giới câu hỏi

---

### Component 4: match_qa.py — Thống nhất SDK

#### [MODIFY] [match_qa.py](file:///f:/Code/MyWork/TestiCut/match_qa.py)

- Chuyển từ `google.generativeai` → `google.genai` (SDK mới)

---

### Component 5: Frontend — Model UI + auto-save + duration display

#### [MODIFY] [index.html](file:///f:/Code/MyWork/TestiCut/frontend/index.html)

- Model dropdown: chỉ 2 options: `gemini-3.1-flash-preview`, `gemini-3.1-pro-preview`

#### [MODIFY] [app.js](file:///f:/Code/MyWork/TestiCut/frontend/app.js)

1. `suggestQuestions()` → auto-save vào markers
2. Hiển thị tổng duration + eval score ở Step 3
3. Bỏ nút "Xuất câu hỏi .txt"
4. Health check: bỏ `generate_content` ping

---

## Thứ tự thực hiện

| # | Task | Priority | Effort |
|---|------|----------|--------|
| 1 | B4: Centralize GEMINI_MODEL + bỏ module-level vars | Prereq | Nhỏ |
| 2 | A7: Model UI + fast swap | High | Nhỏ |
| 3 | B1: match_qa.py SDK migration | High | Nhỏ |
| 4 | A4: Fix duration (Pass 2 refactor) | Critical | Lớn |
| 5 | A3: Reorder segments (Pass 3 refactor) | Critical | TB |
| 6 | A8: Chunked transcript handling | High | TB |
| 7 | A6: Pass 4 self-evaluation | High | TB |
| 8 | A5: Fix XML duplicate sequences | High | TB |
| 9 | A1+A2: Questions dynamic count + auto-save | High | TB |
| 10 | B2+B3+B5+B6+B7: Error boundary, cleanup, padding, UI, isolation | Medium | TB |

---

## Verification Plan

### Automated Tests
- Chạy pipeline end-to-end với audio file thực tế
- Kiểm tra duration output nằm trong ±30% target
- Verify XML chỉ có 1 MASTER sequence khi dùng analyze mode
- Verify model swap < 500ms (không có `generate_content` call)
- Verify câu hỏi suggest → auto-save vào markers.json

### Manual Verification
- So sánh segment order trước/sau reorder (có mạch lạc hơn không)
- Test transcript dài (20+ phút) → verify không bị tràn
- Test 2 project chạy song song → verify không xung đột
