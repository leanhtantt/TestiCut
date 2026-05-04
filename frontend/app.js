// TestiCut — app.js

// ─── State ───────────────────────────────────────────────
let currentStep = 0;
let currentProject = "";
let currentTaskId = null;
let pollInterval = null;
let questions = []; // [{id:"Q01", text:"..."}]
let markers = null;

// ─── Init ─────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", () => {
  checkWhisperHealth();
  checkGeminiHealth();
  loadProjectList();
  setupDropzone();

  document.getElementById("project-select").addEventListener("change", e => {
    if (e.target.value) loadProject(e.target.value);
  });

  // Initial question
  addQuestion();
  setInterval(checkWhisperHealth, 30000);
  setInterval(checkGeminiHealth, 60000);
});

// ─── Step Navigation ──────────────────────────────────────
function goStep(n) {
  currentStep = n;
  document.querySelectorAll(".step-panel").forEach((p, i) => {
    p.classList.toggle("active", i === n);
  });
  document.querySelectorAll(".step").forEach((s, i) => {
    s.classList.remove("active", "done");
    if (i === n) s.classList.add("active");
    else if (i < n) s.classList.add("done");
  });
  // Load data when switching to certain panels
  if (n === 2) { loadSRT(); loadSummary(); }
  if (n === 4) loadMarkers();
}

function nextStep() { goStep(currentStep + 1); }

// ─── Whisper Health ───────────────────────────────────────
async function checkWhisperHealth() {
  const pill = document.getElementById("whisper-status");
  try {
    const r = await fetch("/api/whisper/health");
    const d = await r.json();
    pill.className = "status-pill " + (d.online ? "status-online" : "status-offline");
    pill.innerHTML = `<span class="status-dot"></span> ${d.online ? "Whisper Online" : "Whisper Offline"}`;
  } catch {
    pill.className = "status-pill status-offline";
    pill.innerHTML = `<span class="status-dot"></span> Whisper Offline`;
  }
}

// ─── Gemini Health ────────────────────────────────────────
async function checkGeminiHealth() {
  const pill = document.getElementById("gemini-status");
  try {
    const r = await fetch("/api/gemini/health");
    const d = await r.json();
    pill.className = "status-pill " + (d.online ? "status-online" : "status-offline");
    const label = d.online
      ? `Gemini ✓ <span style="font-size:0.75em;opacity:0.75">${(d.model || "").replace("gemini-","").replace("-preview","")}</span>`
      : "Gemini Offline";
    pill.innerHTML = `<span class="status-dot"></span> ${label}`;
    pill.title = d.message || "";
  } catch {
    pill.className = "status-pill status-offline";
    pill.innerHTML = `<span class="status-dot"></span> Gemini Offline`;
  }
}

// ─── Project List ─────────────────────────────────────────
async function loadProjectList() {
  const r = await fetch("/api/projects");
  const d = await r.json();
  const sel = document.getElementById("project-select");
  sel.innerHTML = `<option value="">— Chọn project —</option>`;
  d.projects.forEach(p => {
    const opt = document.createElement("option");
    const name = typeof p === "string" ? p : p.name;
    const mode = typeof p === "object" ? p.output_mode : "workspace";
    const modeLabel = mode === "beside_source" ? " [cạnh clip]" : mode === "custom" ? " [tùy chọn]" : "";
    opt.value = name;
    opt.textContent = name + modeLabel;
    if (name === currentProject) opt.selected = true;
    sel.appendChild(opt);
  });
}

function loadProject(name) {
  currentProject = name;
  document.getElementById("project-name").value = name;
  document.getElementById("s1-project").textContent = name;
  log(`Loaded project: ${name}`, "ok");
}

// ─── Output Mode ────────────────────────────────────────────────
function onOutputModeChange() {
  const mode = document.querySelector("input[name='output-mode']:checked")?.value;
  const wrapper = document.getElementById("custom-output-wrapper");
  wrapper.classList.toggle("hidden", mode !== "custom");
}

// ─── Dropzone ─────────────────────────────────────────────
function setupDropzone() {
  const zone = document.getElementById("dropzone");
  const fileInput = document.getElementById("file-input");

  zone.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", e => handleFileSelect(e.target.files[0]));

  zone.addEventListener("dragover", e => { e.preventDefault(); zone.classList.add("drag-over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("drag-over"));
  zone.addEventListener("drop", e => {
    e.preventDefault(); zone.classList.remove("drag-over");
    if (e.dataTransfer.files.length) handleFileSelect(e.dataTransfer.files[0]);
  });
}

function handleFileSelect(file) {
  if (!file) return;
  const info = document.getElementById("file-info");
  const mb = (file.size / 1024 / 1024).toFixed(1);
  info.textContent = `✓ ${file.name} (${mb} MB)`;
  info.classList.remove("hidden");

  if (!document.getElementById("project-name").value) {
    document.getElementById("project-name").value = file.name.replace(/\.[^.]+$/, "");
  }
  // Store file reference for upload
  window._selectedFile = file;
}

// ─── Phase 0: Setup ───────────────────────────────────────
async function runSetup() {
  const projectName = document.getElementById("project-name").value.trim();
  const fpsOverride = document.getElementById("fps-override").value.trim();
  const sourcePath = document.getElementById("source-path").value.trim();
  const outputMode = document.querySelector("input[name='output-mode']:checked")?.value || "workspace";
  const customOutputDir = document.getElementById("custom-output-dir").value.trim();

  if (!projectName) { alert("Vui lòng nhập Project Name"); return; }
  if (!window._selectedFile && !sourcePath) { alert("Vui lòng chọn file hoặc nhập đường dẫn"); return; }
  if (outputMode === "custom" && !customOutputDir) { alert("Vui lòng nhập đường dẫn output"); return; }

  setProgressTitle("Setup project...");

  const fd = new FormData();
  fd.append("project_name", projectName);
  if (fpsOverride) fd.append("fps_override", fpsOverride);
  if (window._selectedFile) fd.append("file", window._selectedFile);
  if (sourcePath) fd.append("source_path", sourcePath);
  fd.append("output_mode", outputMode);
  if (customOutputDir) fd.append("custom_output_dir", customOutputDir);

  const r = await fetch("/api/setup", { method: "POST", body: fd });
  const d = await r.json();

  if (!d.task_id) { log("Setup failed: " + (d.error || "unknown"), "err"); return; }

  currentProject = d.project_name || projectName;
  document.getElementById("s1-project").textContent = currentProject;

  pollTask(d.task_id, (task) => {
    if (task.config) {
      const c = task.config;
      showMetaCard(c);
      currentProject = c.project_name;
      loadProjectList();
    }
    if (task.status === "done") {
      goStep(1);
      log("✓ Project setup complete — proceed to Transcribe", "ok");
    }
  });
}

function showMetaCard(c) {
  document.getElementById("meta-fps").textContent = c.fps ? `${c.fps.toFixed(3)} fps${c.fps_override ? " (override)" : " (auto)"}` : "—";
  document.getElementById("meta-dur").textContent = c.duration ? `${c.duration.toFixed(1)}s (${(c.duration/60).toFixed(1)} min)` : "—";
  document.getElementById("meta-codec").textContent = c.codec || (c.is_video ? "video" : "audio");
  document.getElementById("meta-res").textContent = c.resolution || (c.is_video ? "—" : "audio only");
  document.getElementById("meta-card").classList.remove("hidden");

  // Show output dir
  const modeLabels = { beside_source: "Cạnh clip", workspace: "App workspace", custom: "Tùy chọn" };
  const modeLabel = modeLabels[c.output_mode] || c.output_mode;
  const dirRow = document.getElementById("meta-card");
  // Remove existing output row if any
  dirRow.querySelectorAll(".output-dir-row").forEach(el => el.remove());
  // Add new row
  const row = document.createElement("div");
  row.className = "meta-row output-dir-row";
  row.style.cssText = "grid-column:1/-1";
  row.innerHTML = `<span class="meta-key">Output (${modeLabel})</span><span class="meta-val" style="color:#86efac;word-break:break-all">${c.project_dir}</span>`;
  dirRow.appendChild(row);
}

// ─── Phase 1: Transcribe ──────────────────────────────────
async function runTranscribe() {
  if (!currentProject) { alert("Chưa có project"); return; }
  setProgressTitle("Transcribing with Whisper...");

  const lang = document.getElementById("s1-lang")?.value || "vi";
  const threshold = document.getElementById("s1-threshold")?.value || "-15dB";

  const r = await fetch("/api/transcribe", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_name: currentProject,
      language: lang,
      silence_threshold: threshold,
    }),
  });
  const d = await r.json();
  if (d.error) { log(d.error, "err"); return; }

  pollTask(d.task_id, (task) => {
    if (task.status === "done") {
      goStep(2);
      log("Transcription done — reviewing SRT", "ok");
    }
  });
}

// ─── Phase 2: Review SRT ──────────────────────────────────
async function loadSRT() {
  if (!currentProject) return;
  const r = await fetch(`/api/srt/${currentProject}`);
  const d = await r.json();
  if (d.srt) {
    document.getElementById("srt-editor").value = d.srt;
    const count = (d.srt.match(/\n\n/g) || []).length + 1;
    document.getElementById("srt-count").textContent = `${count} entries`;
  }
}

async function loadSummary() {
  if (!currentProject) return;
  const r = await fetch(`/api/summary/${currentProject}`);
  const d = await r.json();
  if (d.summary) {
    document.getElementById("summary-text").textContent = d.summary;
    document.getElementById("summary-box").classList.remove("hidden");
  }
}

async function saveSRT() {
  if (!currentProject) return;
  const srt = document.getElementById("srt-editor").value;
  await fetch(`/api/srt/${currentProject}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ srt }),
  });
  log("SRT saved ✓", "ok");
}

async function runCorrect() {
  if (!currentProject) { alert("Chưa có project"); return; }
  setProgressTitle("🤖 Running Gemini correction...");

  const glossary = document.getElementById("s2-glossary")?.value.trim() || "";
  const questionsCtx = document.getElementById("s2-questions")?.value.trim() || "";

  const r = await fetch("/api/correct", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_name: currentProject,
      glossary,
      questions_context: questionsCtx,
    }),
  });
  const d = await r.json();
  if (d.error) { log(d.error, "err"); return; }

  pollTask(d.task_id, (task) => {
    if (task.status === "done") {
      loadSRT(); loadSummary();
      log("✓ Correction done", "ok");
    }
  });
}

// ─── Phase 3: Questions ───────────────────────────────────
function addQuestion(text = "") {
  const num = questions.length + 1;
  const id = `Q${String(num).padStart(2, "0")}`;
  questions.push({ id, text });
  renderQuestions();
}

function renderQuestions() {
  const list = document.getElementById("questions-list");
  list.innerHTML = "";
  questions.forEach((q, i) => {
    const div = document.createElement("div");
    div.className = "q-item";
    div.innerHTML = `
      <span class="q-num">${q.id}</span>
      <textarea class="q-input" rows="2" placeholder="Nhập câu hỏi ${i+1}..."
        onchange="questions[${i}].text=this.value">${q.text}</textarea>
      <button class="q-del" onclick="deleteQuestion(${i})" title="Xóa">✕</button>
    `;
    list.appendChild(div);
  });
}

function deleteQuestion(i) {
  questions.splice(i, 1);
  // Re-number
  questions = questions.map((q, idx) => ({ ...q, id: `Q${String(idx+1).padStart(2,"0")}` }));
  renderQuestions();
}

function importQFile() { document.getElementById("q-file-input").click(); }

function handleQFileImport(event) {
  const file = event.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = e => {
    const content = e.target.result;
    if (file.name.endsWith(".json")) {
      try {
        const data = JSON.parse(content);
        if (Array.isArray(data)) {
          questions = data.map((item, i) => ({
            id: item.id || `Q${String(i+1).padStart(2,"0")}`,
            text: item.text || item.question || String(item),
          }));
          renderQuestions();
        }
      } catch { alert("Invalid JSON"); }
    } else {
      // Plain text: one question per line
      questions = content.split("\n")
        .map(l => l.trim())
        .filter(l => l.length > 3)
        .map((l, i) => ({
          id: `Q${String(i+1).padStart(2,"0")}`,
          text: l.replace(/^[\d.]+[\.\)]\s*/, ""), // strip "1." prefix
        }));
      renderQuestions();
    }
    log(`Imported ${questions.length} questions`, "ok");
  };
  reader.readAsText(file, "utf-8");
}

async function runMatch() {
  if (!currentProject) { alert("Chưa có project"); return; }
  // Sync textarea values to questions array
  document.querySelectorAll(".q-input").forEach((el, i) => {
    if (questions[i]) questions[i].text = el.value.trim();
  });
  const validQ = questions.filter(q => q.text.length > 2);
  if (validQ.length === 0) { alert("Vui lòng nhập ít nhất 1 câu hỏi"); return; }

  setProgressTitle("🔍 Matching Q&A with Gemini...");

  const r = await fetch("/api/match", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_name: currentProject,
      questions: validQ,
      filler_option: document.getElementById("filler-option").value,
      iq_option: document.getElementById("iq-option").value,
    }),
  });
  const d = await r.json();
  if (d.error) { log(d.error, "err"); return; }

  pollTask(d.task_id, (task) => {
    if (task.status === "done") {
      goStep(4);
      log("✓ Q&A matching done — review markers", "ok");
    }
  });
}

// ─── Phase 4: Review Markers ─────────────────────────────
const TYPE_META = {
  "interviewer_question": ["⬜", "#6b7280", "Interviewer Q"],
  "best_take":            ["🟢", "#16a34a", "Best take"],
  "clean":                ["🟢", "#22c55e", "Clean"],
  "filler_heavy":         ["🟡", "#ca8a04", "Filler heavy"],
  "retry_rejected":       ["🔴", "#dc2626", "Retry/rejected"],
};

async function loadMarkers() {
  if (!currentProject) return;
  const r = await fetch(`/api/markers/${currentProject}`);
  if (!r.ok) return;
  markers = await r.json();
  renderMarkers();
}

function renderMarkers() {
  const view = document.getElementById("markers-view");
  if (!markers || !markers.questions || markers.questions.length === 0) {
    view.innerHTML = `<p class="placeholder">Không có markers. Chạy Step 3 trước.</p>`;
    return;
  }

  view.innerHTML = "";
  markers.questions.forEach(q => {
    const qid = q.id || "";
    const qtext = q.question || "";
    const best = q.best_take_label || "";
    const segs = q.segments || [];

    const group = document.createElement("div");
    group.className = "mq-group";

    let segsHtml = segs.map((seg, si) => {
      const [emoji, color, lbl] = TYPE_META[seg.type] || ["⬜", "#666", seg.type];
      const inc = seg.include_in_export;
      const dur = ((seg.out_seconds || 0) - (seg.in_seconds || 0)).toFixed(1);
      const fillers = seg.filler_count != null ? `${seg.filler_count} fillers` : "";
      const badgeStyle = `background:${color}22;color:${color};border:1px solid ${color}`;
      return `
        <div class="mq-seg ${inc ? "included" : "excluded"}">
          <span class="seg-label">${seg.label || `A${si+1}`}</span>
          <span class="seg-type-badge" style="${badgeStyle}">${emoji} ${lbl}</span>
          <div style="display:flex;flex-direction:column;gap:3px">
            <input class="seg-tc-edit" value="${seg.in || ""}"
              onchange="updateSegTC('${qid}','${seg.label}','in',this.value)" title="IN timecode">
            <input class="seg-tc-edit" value="${seg.out || ""}"
              onchange="updateSegTC('${qid}','${seg.label}','out',this.value)" title="OUT timecode">
          </div>
          <span class="seg-dur">${dur}s ${fillers}</span>
          <span class="seg-note">${seg.note || seg.whisper_text || ""}</span>
          <div class="seg-toggle">
            <label style="font-size:0.8em;display:flex;align-items:center;gap:5px;cursor:pointer">
              <input type="checkbox" ${inc ? "checked" : ""}
                onchange="toggleExport('${qid}','${seg.label}',this.checked)">
              Export
            </label>
          </div>
        </div>`;
    }).join("");

    group.innerHTML = `
      <div class="mq-header">
        <span class="mq-badge">${qid}</span>
        <span class="mq-qtext">${qtext}</span>
        <span class="mq-best">Best: ${best}</span>
      </div>
      ${segsHtml}
    `;
    view.appendChild(group);
  });
}

function updateSegTC(qid, label, field, value) {
  if (!markers) return;
  const q = markers.questions.find(q => q.id === qid);
  if (!q) return;
  const seg = q.segments.find(s => s.label === label);
  if (!seg) return;
  seg[field] = value;
  // Recalculate seconds
  try {
    const parts = value.replace(",",".").split(":");
    const secs = parseInt(parts[0])*3600 + parseInt(parts[1])*60 + parseFloat(parts[2]);
    seg[field === "in" ? "in_seconds" : "out_seconds"] = secs;
  } catch {}
}

function toggleExport(qid, label, checked) {
  if (!markers) return;
  const q = markers.questions.find(q => q.id === qid);
  if (!q) return;
  const seg = q.segments.find(s => s.label === label);
  if (seg) seg.include_in_export = checked;
}

async function saveMarkers() {
  if (!currentProject || !markers) return;
  await fetch(`/api/markers/${currentProject}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(markers),
  });
  log("Markers saved ✓", "ok");
}

// ─── Phase 5: Export ──────────────────────────────────────
async function runExport() {
  if (!currentProject) { alert("Chưa có project"); return; }
  // Save markers first
  if (markers) await saveMarkers();

  setProgressTitle("📤 Exporting XML + SRT + Report...");

  const r = await fetch("/api/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project_name: currentProject }),
  });
  const d = await r.json();
  if (d.error) { log(d.error, "err"); return; }

  pollTask(d.task_id, (task) => {
    if (task.status === "done") {
      showExportResults();
      log("✓ Export complete!", "ok");
    }
  });
}

function showExportResults() {
  const files = [
    { name: "premiere_sequence.xml", label: "FCP7 XML (Premiere Pro)", icon: "🎞" },
    { name: "sequence.srt",          label: "sequence.srt (re-timed subtitle)", icon: "📝" },
    { name: "markers_report.html",   label: "markers_report.html (CapCut report)", icon: "📊" },
  ];

  const list = document.getElementById("export-file-list");
  list.innerHTML = files.map(f => `
    <div class="export-file-item">
      <span>${f.icon} ${f.label}</span>
      <div style="display:flex;gap:8px">
        <a href="/api/download/${currentProject}/${f.name}" class="btn btn-sm" download>⬇ Download</a>
        ${f.name.endsWith(".html") ? `<a href="/api/report/${currentProject}" class="btn btn-sm" target="_blank">👁 View</a>` : ""}
      </div>
    </div>`).join("");

  document.getElementById("export-results").classList.remove("hidden");
}

// ─── Task Polling ─────────────────────────────────────────
function pollTask(taskId, onUpdate) {
  currentTaskId = taskId;
  if (pollInterval) clearInterval(pollInterval);

  let lastMsgCount = 0;

  pollInterval = setInterval(async () => {
    const r = await fetch(`/api/status/${taskId}`);
    const task = await r.json();

    // Log new messages
    const newMsgs = task.messages.slice(lastMsgCount);
    newMsgs.forEach(m => {
      const cls = m.startsWith("✓") ? "ok" : m.startsWith("⚠") ? "warn" : m.startsWith("✕") || m.includes("error") || m.includes("failed") ? "err" : "";
      log(m, cls);
    });
    lastMsgCount = task.messages.length;

    if (task.status === "done" || task.status === "error") {
      clearInterval(pollInterval);
      pollInterval = null;
      onUpdate(task);
    }
  }, 1500);
}

// ─── Log ──────────────────────────────────────────────────
function log(msg, type = "") {
  const el = document.getElementById("progress-log");
  const line = document.createElement("div");
  if (type === "ok") line.className = "log-ok";
  else if (type === "err") line.className = "log-err";
  else if (type === "warn") line.className = "log-warn";
  const now = new Date().toLocaleTimeString("vi-VN");
  line.textContent = `[${now}] ${msg}`;
  el.appendChild(line);
  el.scrollTop = el.scrollHeight;
}

function clearLog() { document.getElementById("progress-log").innerHTML = ""; }

function setProgressTitle(title) {
  document.getElementById("progress-title").textContent = title;
}
