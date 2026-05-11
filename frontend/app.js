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
  if (n === 2) { loadSRT(); loadProposedScript(); }
  if (n === 3) { loadSRT(); }
  if (n === 4) { loadMarkers(); loadSummary(); }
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
    pill.innerHTML = `<span class="status-dot"></span> ${d.online ? "Gemini ✓" : "Gemini Offline"}`;
    pill.title = d.message || "";
    
    // Sync dropdown with current backend model
    if (d.model) {
      const sel = document.getElementById("gemini-model-select");
      if (sel && sel.value !== d.model) {
        // If the model is not in the list, add it
        if (!Array.from(sel.options).find(o => o.value === d.model)) {
          const opt = document.createElement("option");
          opt.value = d.model;
          opt.textContent = d.model;
          sel.appendChild(opt);
        }
        sel.value = d.model;
      }
    }
  } catch {
    pill.className = "status-pill status-offline";
    pill.innerHTML = `<span class="status-dot"></span> Gemini Offline`;
  }
}

async function changeGeminiModel(model) {
  const pill = document.getElementById("gemini-status");
  pill.className = "status-pill status-checking";
  pill.innerHTML = `<span class="status-dot"></span> Switching...`;
  try {
    await fetch("/api/gemini/model", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model })
    });
    await checkGeminiHealth();
  } catch (e) {
    console.error(e);
    await checkGeminiHealth();
  }
}

// ─── Project List ─────────────────────────────────────────
async function loadProjectList() {
  const r = await fetch("/api/projects");
  const d = await r.json();
  const sel = document.getElementById("project-select");
  sel.innerHTML = `
    <option value="">— Chọn project —</option>
    <option value="__new__">[+] Tạo Project Mới</option>
  `;
  d.projects.forEach(p => {
    const opt = document.createElement("option");
    const id = p.id || (typeof p === "string" ? p : p.name);
    const name = typeof p === "string" ? p : p.name;
    
    // Add folder path hint to disambiguate
    let pathHint = "";
    if (typeof p === "object" && p.project_dir) {
      const parts = p.project_dir.split(/[\\\\/]/);
      if (parts.length >= 2) {
        pathHint = ` (${parts[parts.length - 2]}/${parts[parts.length - 1]})`;
      }
    }
    
    opt.value = id;
    opt.textContent = name + pathHint;
    if (id === currentProject) opt.selected = true;
    sel.appendChild(opt);
  });
}

function handleProjectSelect(val) {
  if (val === "__new__") {
    createNewProject();
  } else if (val) {
    loadProject(val);
  }
}

function createNewProject() {
  currentProject = "";
  document.getElementById("project-select").value = "";
  
  // Clear Setup inputs
  document.getElementById("project-name").value = "";
  document.getElementById("fps-override").value = "";
  document.getElementById("source-path").value = "";
  document.getElementById("file-info").textContent = "";
  document.getElementById("file-info").classList.add("hidden");
  window._selectedFile = null;
  document.getElementById("meta-card").classList.add("hidden");
  
  // Reset Step 2
  document.getElementById("s2-glossary").value = "";
  document.getElementById("s2-questions").value = "";
  document.getElementById("srt-editor").value = "";
  document.getElementById("srt-count").textContent = "";
  document.getElementById("words-status").textContent = "";
  document.getElementById("summary-text").textContent = "";
  
  // Clear Step 3 (Review & Edit)
  document.getElementById("s1-project").textContent = "—";
  document.getElementById("markers-view").innerHTML = '<p class="placeholder">Markers sẽ xuất hiện sau khi chạy Step 2 AI Analysis...</p>';
  document.getElementById("questions-list").innerHTML = "";
  
  goStep(0);
  log("Tạo project mới — form đã được clear", "ok");
}

async function loadProject(name) {
  try {
    const r = await fetch(`/api/project/${name}`);
    const d = await r.json();
    if (d.error) throw new Error(d.error);
    
    const c = d.config;
    currentProject = name;
    
    // Setup inputs
    document.getElementById("project-name").value = name;
    document.getElementById("s1-project").textContent = name;
    
    if (c.fps_override) {
      document.getElementById("fps-override").value = c.fps_override;
    }
    
    showMetaCard(c);
    
    // Output type
    if (c.output_type) {
      const typeRadio = document.querySelector(`input[name='output-type'][value='${c.output_type}']`);
      if (typeRadio) typeRadio.checked = true;
      const s2sel = document.getElementById("s2-output-type");
      if (s2sel) s2sel.value = c.output_type;
      updateOutputTypeBadge();
    }
    
    // Restore data if available and auto-advance steps
    let targetStep = 1;
    const encName = encodeURIComponent(name);
    
    // Restore glossary
    if (c.glossary) {
      document.getElementById("s2-glossary").value = c.glossary;
    }

    if (c.filler_option) {
      const fillerEl = document.getElementById("filler-option");
      if (fillerEl) fillerEl.value = c.filler_option;
    }
    
    if (c.iq_option) {
      const iqEl = document.getElementById("iq-option");
      if (iqEl) iqEl.value = c.iq_option;
    }

    const rSRT = await fetch(`/api/srt/${encName}`);
    if (rSRT.ok) {
      const dSRT = await rSRT.json();
      if (dSRT.srt) {
        document.getElementById("srt-editor").value = dSRT.srt;
        const count = (dSRT.srt.match(/\n\n/g) || []).length + 1;
        document.getElementById("srt-count").textContent = `${count} entries`;
        targetStep = 2; // Has transcript -> go to Script Proposal
      }
    }
    
    const rScript = await fetch(`/api/script-proposal/${encName}`);
    if (rScript.ok) {
      const dScript = await rScript.json();
      if (dScript.ok && dScript.script) {
        document.getElementById("script-proposal-editor").value = dScript.script;
        targetStep = 3; // Has script -> go to Precise Cut
      }
    }
    
    const rMarkers = await fetch(`/api/markers/${encName}`);
    if (rMarkers.ok) {
      const dMarkers = await rMarkers.json();
      if (dMarkers && dMarkers.questions && dMarkers.questions.length > 0) {
        markers = dMarkers;
        renderMarkers();
        targetStep = 4; // Has markers -> go to Review & Edit
        
        // Restore questions into Step 2 textarea
        const qTexts = dMarkers.questions.map(q => q.text).join("\\n");
        document.getElementById("s2-questions").value = qTexts;
      }
    }

    const rDesc = await fetch(`/api/desc/${encName}`);
    if (rDesc.ok) {
      const dDesc = await rDesc.json();
      if (dDesc.ok && dDesc.content) {
        document.getElementById("content-output").value = dDesc.content;
        document.getElementById("content-result").classList.remove("hidden");
      }
    }
    
    loadSummary();
    goStep(targetStep);
    
    log(`Loaded project: ${name}`, "ok");
  } catch (err) {
    log(`Lỗi khi load project: ${err.message}`, "err");
  }
}

async function importProjectFolder() {
  const path = prompt("Nhập đường dẫn tuyệt đối đến folder project (ví dụ: F:/footage/TestiCut_my_project):");
  if (!path) return;
  
  try {
    const r = await fetch("/api/projects/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ project_dir: path })
    });
    const d = await r.json();
    if (d.success) {
      log(`Đã import project: ${d.project_name}`, "ok");
      await loadProjectList();
      loadProject(d.project_name);
    } else {
      alert("Lỗi import: " + d.error);
    }
  } catch (err) {
    alert("Lỗi: " + err);
  }
}

async function clearProjects() {
  if (!confirm("Bạn có chắc chắn muốn xóa danh sách project? (File của bạn vẫn còn trên ổ cứng)")) return;
  
  try {
    const r = await fetch("/api/projects/clear", { method: "POST" });
    const d = await r.json();
    if (d.success) {
      currentProject = "";
      document.getElementById("project-select").value = "";
      await loadProjectList();
      createNewProject();
      log("Đã xóa danh sách project", "ok");
    }
  } catch (err) {
    alert("Lỗi: " + err);
  }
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

  // If browser exposes absolute local path (e.g. Chromium local drag&drop), use it directly
  if (file.path) {
    document.getElementById("source-path").value = file.path;
    window._selectedFile = null; // No need to upload
  } else {
    // Store file reference for upload
    window._selectedFile = file;
  }
}

// ─── Button Loading Helper ─────────────────────────────────
function _setLoading(btnEl, loading, loadingText = "Đang xử lý...") {
  if (!btnEl) return;
  if (loading) {
    btnEl.dataset.origHtml = btnEl.innerHTML;
    btnEl.innerHTML = `<span class="btn-spinner"></span>&nbsp;${loadingText}`;
    btnEl.disabled = true;
  } else {
    if (btnEl.dataset.origHtml) btnEl.innerHTML = btnEl.dataset.origHtml;
    btnEl.disabled = false;
  }
}

// ─── Phase 0: Setup ───────────────────────────────────────
async function runSetup() {
  const btn = document.querySelector("#panel-0 .btn-primary");
  if (btn?.disabled) return;  // prevent double-click

  const projectName = document.getElementById("project-name").value.trim();
  const fpsOverride = document.getElementById("fps-override").value.trim();
  const sourcePath = document.getElementById("source-path").value.trim();

  if (!projectName) { alert("Vui lòng nhập Project Name"); return; }
  if (!window._selectedFile && !sourcePath) { alert("Vui lòng chọn file hoặc nhập đường dẫn"); return; }

  _setLoading(btn, true, "Khởi tạo...");
  setProgressTitle("Setup project...");

  const fd = new FormData();
  fd.append("project_name", projectName);
  if (fpsOverride) fd.append("fps_override", fpsOverride);
  if (window._selectedFile) fd.append("file", window._selectedFile);
  if (sourcePath) fd.append("source_path", sourcePath);
  // Output type
  const outputType = document.querySelector("input[name='output-type']:checked")?.value || "testimonial";
  fd.append("output_type", outputType);

  const r = await fetch("/api/setup", { method: "POST", body: fd });
  const d = await r.json();

  if (!d.task_id) {
    _setLoading(btn, false);
    log("Setup failed: " + (d.error || "unknown"), "err"); return;
  }

  currentProject = d.project_name || projectName;
  document.getElementById("s1-project").textContent = currentProject;

  pollTask(d.task_id, (task) => {
    if (task.config) {
      const c = task.config;
      showMetaCard(c);
      currentProject = c.project_name;
      loadProjectList();
    }
    if (task.status === "done" || task.status === "error") {
      _setLoading(btn, false);
    }
    if (task.status === "done") {
      // Sync output type badge in Step 2
      const savedType = task.config?.output_type || "testimonial";
      const s2sel = document.getElementById("s2-output-type");
      if (s2sel) s2sel.value = savedType;
      updateOutputTypeBadge();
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
  const dirRow = document.getElementById("meta-card");
  // Remove existing output row if any
  dirRow.querySelectorAll(".output-dir-row").forEach(el => el.remove());
  // Add new row
  const row = document.createElement("div");
  row.className = "meta-row output-dir-row";
  row.style.cssText = "grid-column:1/-1";
  row.innerHTML = `<span class="meta-key">Output Folder</span><span class="meta-val" style="color:#86efac;word-break:break-all">${c.project_dir}</span>`;
  dirRow.appendChild(row);
}

// ─── Output Type Badge ──────────────────────────────

const OUTPUT_TYPE_META = {
  testimonial: { icon: "💬", label: "Testimonial" },
  review:      { icon: "⭐",    label: "Review" },
  experience:  { icon: "📖",    label: "Kinh nghiệm" },
  highlight:   { icon: "✨",    label: "Tổng hợp" },
};

function updateOutputTypeBadge() {
  const sel = document.getElementById("s2-output-type");
  if (!sel) return;
  const meta = OUTPUT_TYPE_META[sel.value] || OUTPUT_TYPE_META.testimonial;
  document.getElementById("s2-type-icon").textContent  = meta.icon;
  document.getElementById("s2-type-label").textContent = meta.label;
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
      loadSRT();  // Load raw.srt for preview
      goStep(2);
      log("Transcription done — proceed to AI Analysis", "ok");
    }
  });
}

// ─── Phase 2: Script Proposal ───────────────────────────────
async function runProposeScript() {
  if (!currentProject) { alert("Chưa có project"); return; }
  const btn = document.getElementById("btn-propose-script");

  const outputType = document.getElementById("s2-output-type")?.value || "testimonial";
  const glossary   = document.getElementById("s2-glossary")?.value.trim() || "";
  const qCtx       = document.getElementById("s2-questions")?.value.trim() || "";
  const targetSec  = parseInt(document.getElementById("s2-target-duration")?.value || "210");

  _setLoading(btn, true, "Đang xử lý...");
  setProgressTitle(`🤖 Proposing Script (${OUTPUT_TYPE_META[outputType]?.label || outputType})...`);

  const r = await fetch("/api/propose-script", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_name: currentProject,
      output_type: outputType,
      glossary,
      questions_context: qCtx,
      target_duration_sec: targetSec,
    }),
  });
  const d = await r.json();
  if (d.error) { log(d.error, "err"); _setLoading(btn, false); return; }

  pollTask(d.task_id, (task) => {
    if (task.status === "done" || task.status === "error") {
      _setLoading(btn, false);
    }
    if (task.status === "done") {
      loadProposedScript();
      log("✓ Kịch bản đề xuất đã sẵn sàng! Bạn có thể chỉnh sửa và lưu lại.", "ok");
    }
  });
}

async function loadProposedScript() {
  if (!currentProject) return;
  const r = await fetch(`/api/script-proposal/${currentProject}`);
  const d = await r.json();
  const editor = document.getElementById("script-proposal-editor");
  if (editor) {
    editor.value = d.ok ? d.script : "Chưa có kịch bản đề xuất nào. Hãy chạy AI để tạo.";
  }
}

function importScriptFile(event) {
  const file = event.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = e => {
    const editor = document.getElementById("script-proposal-editor");
    if (editor) {
      editor.value = e.target.result;
      log("Đã tải kịch bản từ file. Vui lòng bấm 'Lưu Kịch Bản' để tiếp tục.", "ok");
    }
  };
  reader.readAsText(file);
  event.target.value = ""; // Reset input so the same file can be selected again if needed
}

async function saveProposedScript() {
  if (!currentProject) return;
  const editor = document.getElementById("script-proposal-editor");
  if (!editor) return;

  const r = await fetch(`/api/save-script-proposal/${currentProject}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ script: editor.value })
  });
  const d = await r.json();
  if (d.ok) {
    log("Đã lưu kịch bản. Chuyển sang bước 3 để cắt.", "ok");
    goStep(3);
  } else {
    log("Lỗi khi lưu kịch bản: " + d.error, "err");
  }
}

// ─── Phase 3: Precise Cut ─────────────────────────────────
async function runPreciseCut() {
  if (!currentProject) { alert("Chưa có project"); return; }
  const btn = document.getElementById("btn-precise-cut");

  _setLoading(btn, true, "Đang xử lý...");
  setProgressTitle(`🤖 Cutting precisely using proposed script...`);

  const r = await fetch("/api/precise-cut", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_name: currentProject,
    }),
  });
  const d = await r.json();
  if (d.error) { log(d.error, "err"); _setLoading(btn, false); return; }

  pollTask(d.task_id, (task) => {
    if (task.status === "done" || task.status === "error") {
      _setLoading(btn, false);
    }
    if (task.status === "done") {
      loadMarkers();
      loadSummary();
      goStep(4);  // Go to Review & Edit Segments step
      if (task.extra?.segments) {
        const dur = task.extra.duration || 0;
        const m = Math.floor(dur / 60), s = Math.round(dur % 60);
        log(`✓ Cut complete: ${task.extra.segments} segments, ${m}:${String(s).padStart(2,"0")}`, "ok");
      }
    }
  });
}

async function refreshWords() {
  if (!currentProject) { alert("Chưa có project"); return; }
  const btn = document.getElementById("btn-refresh-words");
  _setLoading(btn, true, "Fetching...");
  setProgressTitle("🔤 Fetching word timestamps...");

  const r = await fetch("/api/refresh-words", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project_name: currentProject }),
  });
  const d = await r.json();
  if (d.error) { _setLoading(btn, false); log(d.error, "err"); return; }

  pollTask(d.task_id, (task) => {
    if (task.status === "done" || task.status === "error") {
      _setLoading(btn, false);
    }
    if (task.status === "done") {
      const wc = task.extra?.words || 0;
      document.getElementById("words-status").textContent = `✓ ${wc} words — word-level precision`;
      log(`✓ Word timestamps updated: ${wc} words`, "ok");
    }
  });
}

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
    // Auto-open the details element
    const det = document.getElementById("summary-details");
    if (det) det.open = true;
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

async function suggestQuestions() {
  if (!currentProject) { alert("Chưa có project"); return; }
  setProgressTitle("🧠 Đề xuất câu hỏi từ nội dung...");

  const r = await fetch("/api/suggest-questions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project_name: currentProject }),
  });
  const d = await r.json();
  if (d.error) { log(d.error, "err"); return; }

  pollTask(d.task_id, (task) => {
    if (task.status === "done" && task.extra?.questions) {
      // Replace current question list with suggestions
      questions = task.extra.questions.map((text, i) => ({
        id: `Q${String(i + 1).padStart(2, "00")}`,
        text,
      }));
      renderQuestions();
      const savedNote = task.extra.saved_to_markers ? " (đã lưu vào markers)" : "";
      log(`✓ Đề xuất ${questions.length} câu hỏi từ nội dung${savedNote}`, "ok");
      // A2: Reload markers to reflect auto-saved questions
      if (task.extra.saved_to_markers) {
        loadMarkers();
      }
    }
  });
}

function exportQuestions() {
  // Sync current textarea values
  document.querySelectorAll(".q-input").forEach((el, i) => {
    if (questions[i]) questions[i].text = el.value.trim();
  });
  const validQ = questions.filter(q => q.text.length > 2);
  if (validQ.length === 0) { alert("Chưa có câu hỏi để xuất"); return; }

  const content = validQ.map((q, i) => `${i + 1}. ${q.text}`).join("\n");
  const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${currentProject || "questions"}_questions.txt`;
  a.click();
  URL.revokeObjectURL(url);
  log(`✓ Xuất ${validQ.length} câu hỏi ra file`, "ok");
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
    view.innerHTML = `<p class="placeholder">Không có markers. Chạy Step 2 AI Analysis trước.</p>`;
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

// ─── Phase 4: Export ──────────────────────────────────────
async function runExport() {
  if (!currentProject) { alert("Chưa có project"); return; }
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
      showExportDuration();
      log("✓ Export complete!", "ok");
    }
  });
}

function showExportDuration() {
  if (!markers || !markers.questions) return;
  let totalSec = 0, segCount = 0;
  markers.questions.forEach(q => {
    (q.segments || []).forEach(seg => {
      if (seg.include_in_export) {
        const dur = (seg.out_seconds || 0) - (seg.in_seconds || 0);
        if (dur > 0) { totalSec += dur; segCount++; }
      }
    });
  });
  if (segCount === 0) return;
  const m = Math.floor(totalSec / 60);
  const s = Math.round(totalSec % 60);
  document.getElementById("export-duration-val").textContent =
    `${m}:${String(s).padStart(2,"0")} (${totalSec.toFixed(1)}s)`;
  document.getElementById("export-seg-count").textContent = `${segCount} đoạn`;
  document.getElementById("export-duration-row").classList.remove("hidden");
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

// ─── Log ─────────────────────────────────────────────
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

function clearLog() {
  document.getElementById("progress-log").innerHTML = "";
}

function setProgressTitle(title) {
  document.getElementById("progress-title").textContent = title;
}

// ─── AI Content Generation ──────────────────────────
let _savedDescPath = null;

async function loadContent() {
  if (!currentProject) { alert("Chưa có project"); return; }
  
  try {
    // Attempt to load from the static file endpoint (assuming desc.txt exists)
    // Wait, the backend doesn't serve desc.txt directly. Let's create an API endpoint in app.py to get desc.txt, or we can reuse get_script_proposal logic.
    // Let's use the fetch /api/desc/ endpoint. Oh wait, we don't have one yet.
    // Let's create it in app.js as fetch(`/api/desc/${currentProject}`) and add the endpoint in app.py.
    const r = await fetch(`/api/desc/${currentProject}`);
    const d = await r.json();
    if (d.ok) {
      document.getElementById("content-output").value = d.content;
      document.getElementById("content-result").classList.remove("hidden");
    } else {
      log("Không tìm thấy file desc.txt. Vui lòng chạy lại Step 2.", "warn");
    }
  } catch (err) {
    log("Lỗi: " + err, "err");
  }
}

function copyContent() {
  const ta = document.getElementById("content-output");
  ta.select();
  document.execCommand("copy");
  log("Copied to clipboard ✓", "ok");
}

async function saveContent() {
  if (!currentProject) return;
  const content = document.getElementById("content-output").value;
  const r = await fetch(`/api/save-desc/${currentProject}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content }),
  });
  const d = await r.json();
  if (d.ok) log("✓ Lưu desc.txt thành công", "ok");
  else log("Lỗi lưu: " + (d.error || "?"), "err");
}
