const els = {
  versionTag: document.getElementById("versionTag"),
  projectSelect: document.getElementById("projectSelect"),
  modeSelect: document.getElementById("modeSelect"),
  policySelect: document.getElementById("policySelect"),
  btnOffline: document.getElementById("btnOffline"),
  btnStepMode: document.getElementById("btnStepMode"),
  wsIndicator: document.getElementById("wsIndicator"),
  statusBadge: document.getElementById("statusBadge"),
  roundBadge: document.getElementById("roundBadge"),
  tokenBadge: document.getElementById("tokenBadge"),
  btnPause: document.getElementById("btnPause"),
  btnStepNext: document.getElementById("btnStepNext"),
  btnStop: document.getElementById("btnStop"),
  btnSettings: document.getElementById("btnSettings"),
  btnHealth: document.getElementById("btnHealth"),
  btnNewProject: document.getElementById("btnNewProject"),
  btnUploadFile: document.getElementById("btnUploadFile"),
  fileUploadInput: document.getElementById("fileUploadInput"),
  btnIndexWorkspace: document.getElementById("btnIndexWorkspace"),
  btnRefreshFiles: document.getElementById("btnRefreshFiles"),
  btnClearStream: document.getElementById("btnClearStream"),
  workspacePath: document.getElementById("workspacePath"),
  fileFilter: document.getElementById("fileFilter"),
  fileTree: document.getElementById("fileTree"),
  statsBar: document.getElementById("statsBar"),
  runMeta: document.getElementById("runMeta"),
  timeline: document.getElementById("timeline"),
  emptyHero: document.getElementById("emptyHero"),
  approvalDrawer: document.getElementById("approvalDrawer"),
  approvalTag: document.getElementById("approvalTag"),
  approvalTitle: document.getElementById("approvalTitle"),
  approvalCount: document.getElementById("approvalCount"),
  approvalDetail: document.getElementById("approvalDetail"),
  approvalDiff: document.getElementById("approvalDiff"),
  approvalNote: document.getElementById("approvalNote"),
  btnAllow: document.getElementById("btnAllow"),
  btnAlways: document.getElementById("btnAlways"),
  btnDeny: document.getElementById("btnDeny"),
  composerForm: document.getElementById("composerForm"),
  objectiveInput: document.getElementById("objectiveInput"),
  btnRun: document.getElementById("btnRun"),
  boardRendered: document.getElementById("boardRendered"),
  boardEditor: document.getElementById("boardEditor"),
  btnBoardEdit: document.getElementById("btnBoardEdit"),
  btnBoardSave: document.getElementById("btnBoardSave"),
  btnBoardCancel: document.getElementById("btnBoardCancel"),
  filePreviewHeader: document.getElementById("filePreviewHeader"),
  btnToggleMdPreview: document.getElementById("btnToggleMdPreview"),
  btnDownloadFile: document.getElementById("btnDownloadFile"),
  filePreviewMd: document.getElementById("filePreviewMd"),
  filePreviewCode: document.getElementById("filePreviewCode"),
  filePreviewText: document.getElementById("filePreviewText"),
  filePreviewImg: document.getElementById("filePreviewImg"),
  libSearchForm: document.getElementById("libSearchForm"),
  libSearchInput: document.getElementById("libSearchInput"),
  libSearchResults: document.getElementById("libSearchResults"),
  btnAddSource: document.getElementById("btnAddSource"),
  sourcesList: document.getElementById("sourcesList"),
  findingsList: document.getElementById("findingsList"),
  exportReportForm: document.getElementById("exportReportForm"),
  reportTitleInput: document.getElementById("reportTitleInput"),
  reportFormatSelect: document.getElementById("reportFormatSelect"),
  btnAddFact: document.getElementById("btnAddFact"),
  factsList: document.getElementById("factsList"),
  btnAddLesson: document.getElementById("btnAddLesson"),
  lessonsList: document.getElementById("lessonsList"),
  modelsBox: document.getElementById("modelsBox"),
  btnOpenSettingsInline: document.getElementById("btnOpenSettingsInline"),
  runsList: document.getElementById("runsList"),
  auditCategoryFilter: document.getElementById("auditCategoryFilter"),
  auditList: document.getElementById("auditList"),
  btnRefreshRecovery: document.getElementById("btnRefreshRecovery"),
  recoveryList: document.getElementById("recoveryList"),
  projectModal: document.getElementById("projectModal"),
  projectModalForm: document.getElementById("projectModalForm"),
  closeProjectModal: document.getElementById("closeProjectModal"),
  projectManageList: document.getElementById("projectManageList"),
  settingsModal: document.getElementById("settingsModal"),
  settingsForm: document.getElementById("settingsForm"),
  closeSettingsModal: document.getElementById("closeSettingsModal"),
  healthModal: document.getElementById("healthModal"),
  closeHealthModal: document.getElementById("closeHealthModal"),
  healthOutput: document.getElementById("healthOutput"),
  sourceModal: document.getElementById("sourceModal"),
  sourceModalTitle: document.getElementById("sourceModalTitle"),
  sourceModalMeta: document.getElementById("sourceModalMeta"),
  sourceModalBody: document.getElementById("sourceModalBody"),
  closeSourceModal: document.getElementById("closeSourceModal"),
  entryModal: document.getElementById("entryModal"),
  entryModalForm: document.getElementById("entryModalForm"),
  entryModalTitle: document.getElementById("entryModalTitle"),
  closeEntryModal: document.getElementById("closeEntryModal"),
  entryFieldPrimary: document.getElementById("entryFieldPrimary"),
  entryPrimaryLabel: document.getElementById("entryPrimaryLabel"),
  entryPrimaryInput: document.getElementById("entryPrimaryInput"),
  entryFieldSelect: document.getElementById("entryFieldSelect"),
  entrySelectLabel: document.getElementById("entrySelectLabel"),
  entrySelectInput: document.getElementById("entrySelectInput"),
  entryFieldSecondary: document.getElementById("entryFieldSecondary"),
  entrySecondaryLabel: document.getElementById("entrySecondaryLabel"),
  entrySecondaryInput: document.getElementById("entrySecondaryInput"),
  entryBodyLabel: document.getElementById("entryBodyLabel"),
  entryBodyInput: document.getElementById("entryBodyInput"),
  toastStack: document.getElementById("toastStack"),
};

let state = null;
let cachedFiles = [];
let selectedFile = null;
let boardRaw = "";
let previewRawText = "";
let previewIsMd = false;
let previewRenderMd = true;
let pendingQueue = [];
let activeTurnBody = null;
let activeTurnCard = null;
let activeTurnRawText = "";
let hydratedRunId = null;
let entryMode = "source";
let ws = null;

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(msg, kind = "info") {
  const t = document.createElement("div");
  t.className = `toast ${kind}`;
  t.textContent = msg;
  els.toastStack.appendChild(t);
  setTimeout(() => t.remove(), 3400);
}

/** Safe client-side Markdown renderer (escapes HTML before formatting). */
function renderMarkdown(raw) {
  const src = String(raw ?? "");
  if (!src.trim()) return "";
  const codeBlocks = [];
  const withTokens = src.replace(/```([\w-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = codeBlocks.length;
    codeBlocks.push(`<pre class="md-pre"><code>${escapeHtml(code.replace(/\n$/, ""))}</code></pre>`);
    return `\u0000CODEBLOCK_${idx}\u0000`;
  });

  const inlineFmt = (line) => {
    let out = escapeHtml(line);
    out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
    out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    out = out.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    return out;
  };

  const lines = withTokens.split("\n");
  const html = [];
  let inUl = false;
  const closeUl = () => {
    if (inUl) {
      html.push("</ul>");
      inUl = false;
    }
  };

  for (const line of lines) {
    const tokenMatch = line.match(/^\u0000CODEBLOCK_(\d+)\u0000$/);
    if (tokenMatch) {
      closeUl();
      html.push(codeBlocks[Number(tokenMatch[1])]);
      continue;
    }
    if (line.startsWith("### ")) {
      closeUl();
      html.push(`<h3>${inlineFmt(line.slice(4))}</h3>`);
    } else if (line.startsWith("## ")) {
      closeUl();
      html.push(`<h2>${inlineFmt(line.slice(3))}</h2>`);
    } else if (line.startsWith("# ")) {
      closeUl();
      html.push(`<h1>${inlineFmt(line.slice(2))}</h1>`);
    } else if (line.startsWith("> ")) {
      closeUl();
      html.push(`<blockquote>${inlineFmt(line.slice(2))}</blockquote>`);
    } else if (/^\s*[-*]\s+/.test(line)) {
      if (!inUl) {
        html.push("<ul>");
        inUl = true;
      }
      const itemText = line.replace(/^\s*[-*]\s+/, "");
      const checked = itemText.replace(/^\[x\]\s+/i, "☑ ").replace(/^\[ \]\s+/, "☐ ");
      html.push(`<li>${inlineFmt(checked)}</li>`);
    } else if (line.trim() === "") {
      closeUl();
    } else {
      closeUl();
      html.push(`<p>${inlineFmt(line)}</p>`);
    }
  }
  closeUl();
  return html.join("").replace(/\u0000CODEBLOCK_(\d+)\u0000/g, (_, idx) => codeBlocks[Number(idx)]);
}

function hideEmptyHero() {
  if (els.emptyHero) els.emptyHero.classList.add("hidden");
}

function clearTimeline() {
  els.timeline.innerHTML = "";
  activeTurnBody = null;
  activeTurnCard = null;
  activeTurnRawText = "";
  if (els.emptyHero) {
    els.timeline.appendChild(els.emptyHero);
    els.emptyHero.classList.remove("hidden");
  }
}

function addSystemLine(text, kind = "") {
  hideEmptyHero();
  const div = document.createElement("div");
  div.className = `sys-line ${kind}`;
  div.textContent = text;
  els.timeline.appendChild(div);
  els.timeline.scrollTop = els.timeline.scrollHeight;
}

function startTurnCard(role, round) {
  hideEmptyHero();
  const card = document.createElement("div");
  card.className = "turn-card";
  card.innerHTML = `
    <div class="turn-head">
      <span class="role-pill role-${escapeHtml(role)}">${escapeHtml(role)}</span>
      <span class="muted">${round !== "" && round !== undefined ? `round ${round}` : ""}</span>
    </div>
    <div class="turn-body"></div>
  `;
  els.timeline.appendChild(card);
  activeTurnCard = card;
  activeTurnBody = card.querySelector(".turn-body");
  activeTurnRawText = "";
  els.timeline.scrollTop = els.timeline.scrollHeight;
}

function finalizeActiveTurnMarkdown(text) {
  if (!activeTurnBody) return;
  const finalTxt = text ?? activeTurnRawText;
  if (finalTxt) {
    activeTurnBody.innerHTML = renderMarkdown(finalTxt);
  }
}

function appendToolBlock(label, content) {
  hideEmptyHero();
  const parent = activeTurnCard || els.timeline;
  const det = document.createElement("details");
  det.className = "tool-block";
  const sum = document.createElement("summary");
  sum.textContent = label;
  const pre = document.createElement("pre");
  pre.textContent = content;
  det.appendChild(sum);
  det.appendChild(pre);
  parent.appendChild(det);
  els.timeline.scrollTop = els.timeline.scrollHeight;
}

function renderState(s) {
  state = s;
  if (s.version) els.versionTag.textContent = `v${s.version}`;
  els.projectSelect.innerHTML = "";
  for (const p of s.projects || []) {
    const opt = document.createElement("option");
    opt.value = p.slug;
    opt.textContent = `${p.name} (${p.mode})`;
    if (p.slug === s.project.slug) opt.selected = true;
    els.projectSelect.appendChild(opt);
  }
  els.modeSelect.value = s.project.mode;
  els.policySelect.value = s.approval_mode;

  els.btnOffline.textContent = s.offline_mode ? "Offline: ON" : `Online (${s.net_used}/${s.net_budget})`;
  els.btnOffline.className = `pill pill-offline ${s.offline_mode ? "on" : "off"}`;

  els.btnStepMode.textContent = s.step_mode ? "Step: ON" : "Step: OFF";
  els.btnStepMode.className = `pill ${s.step_mode ? "active" : ""}`;

  els.statusBadge.textContent = s.status || "Idle";
  els.roundBadge.textContent = `${s.round ?? 0}/${s.max_rounds ?? 24}`;
  const totalTok = (s.prompt_tokens || 0) + (s.completion_tokens || 0);
  if (totalTok > 0) {
    els.tokenBadge.textContent = `${totalTok.toLocaleString()} tok`;
    els.tokenBadge.classList.remove("hidden");
  } else {
    els.tokenBadge.classList.add("hidden");
  }
  els.btnPause.disabled = !s.running;
  els.btnPause.textContent = s.paused ? "Resume" : "Pause";
  els.btnStepNext.disabled = !s.running;
  els.btnStop.disabled = !s.running;
  els.btnRun.textContent = s.running ? "Send" : "Run";

  els.workspacePath.textContent = s.project.workspace_dir;
  const st = s.stats || {};
  const f = st.findings || {};
  els.statsBar.innerHTML = `
    <span>Sources: ${st.docs ?? 0}</span>
    <span>Findings: ${f.total ?? 0} (${f.verified ?? 0} ok)</span>
    <span>Memory: ${st.facts ?? 0}</span>
    <span>Runs: ${st.runs ?? 0}</span>
  `;

  pendingQueue = s.pending_approvals || [];
  renderApprovalDrawer();
  renderProjectManagerList();
}

function renderProjectManagerList() {
  if (!state?.projects) return;
  els.projectManageList.innerHTML = "";
  for (const p of state.projects) {
    const card = document.createElement("div");
    card.className = "info-card";
    const isCurrent = p.slug === state.project.slug;
    card.innerHTML = `
      <div class="info-card-head">
        <strong>${escapeHtml(p.name)} ${isCurrent ? "(active)" : ""}</strong>
        <span>${escapeHtml(p.mode)}</span>
      </div>
      <div class="muted">${escapeHtml(p.workspace_dir)}</div>
      <div class="card-actions">
        ${!isCurrent ? `<button class="btn-xs" data-act="select">Switch</button>` : ""}
        ${p.slug !== "default" ? `<button class="btn-xs btn-danger" data-act="delete">Remove</button>` : ""}
      </div>
    `;
    card.querySelectorAll("button").forEach((btn) => {
      btn.onclick = async () => {
        try {
          if (btn.dataset.act === "select") {
            const s = await api("/api/projects/select", { method: "POST", body: JSON.stringify({ slug: p.slug }) });
            renderState(s);
            els.timeline.innerHTML = "";
            refreshFiles();
            refreshEvidence();
            refreshAudit();
            els.projectModal.close();
          } else if (btn.dataset.act === "delete") {
            const s = await api(`/api/projects/${encodeURIComponent(p.slug)}`, { method: "DELETE" });
            renderState(s);
            showToast(`Removed project '${p.slug}'`, "ok");
          }
        } catch (err) {
          showToast(err.message, "error");
        }
      };
    });
    els.projectManageList.appendChild(card);
  }
}

function renderApprovalDrawer() {
  if (!pendingQueue.length) {
    els.approvalDrawer.classList.add("hidden");
    return;
  }
  const req = pendingQueue[0];
  els.approvalDrawer.classList.remove("hidden");
  els.approvalTag.textContent = `${req.actor.toUpperCase()} / ${req.category.toUpperCase()}`;
  els.approvalTitle.textContent = req.title;
  els.approvalCount.textContent = pendingQueue.length > 1 ? `+${pendingQueue.length - 1} queued` : "";
  els.approvalDetail.textContent = req.detail || "";
  els.approvalNote.value = "";

  if (req.diff) {
    els.approvalDiff.classList.remove("hidden");
    els.approvalDiff.innerHTML = req.diff
      .split("\n")
      .map((line) => {
        const esc = escapeHtml(line);
        if (line.startsWith("+") && !line.startsWith("+++")) return `<span class="diff-add">${esc}</span>`;
        if (line.startsWith("-") && !line.startsWith("---")) return `<span class="diff-del">${esc}</span>`;
        if (line.startsWith("@@")) return `<span class="diff-hdr">${esc}</span>`;
        return esc;
      })
      .join("\n");
  } else {
    els.approvalDiff.classList.add("hidden");
  }

  const isQuestion = req.kind === "question";
  els.btnAllow.textContent = isQuestion ? "Send Answer" : "Allow";
  els.btnAlways.style.display = isQuestion ? "none" : "inline-block";
  els.btnDeny.textContent = isQuestion ? "Skip" : "Deny";
}

async function resolveCurrentApproval(decision) {
  if (!pendingQueue.length) return;
  const req = pendingQueue[0];
  await api(`/api/approvals/${req.request_id}`, {
    method: "POST",
    body: JSON.stringify({ decision, note: els.approvalNote.value }),
  });
  pendingQueue.shift();
  renderApprovalDrawer();
}

function formatSize(bytes) {
  if (bytes < 1024) return `${bytes}B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)}KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)}MB`;
}

function renderFileTree() {
  const q = (els.fileFilter.value || "").trim().toLowerCase();
  els.fileTree.innerHTML = "";
  const list = q ? cachedFiles.filter((f) => f.path.toLowerCase().includes(q)) : cachedFiles;
  if (!list.length) {
    els.fileTree.innerHTML = `<div class="muted" style="padding:10px 12px;">${q ? "No matching files." : "Workspace is empty."}</div>`;
    return;
  }
  for (const f of list) {
    const item = document.createElement("div");
    item.className = `file-item ${selectedFile === f.path ? "selected" : ""}`;
    item.title = f.path;
    item.innerHTML = `<span class="file-name">${escapeHtml(f.path)}</span><span class="file-size">${formatSize(f.size)}</span>`;
    item.onclick = () => openFilePreview(f.path);
    els.fileTree.appendChild(item);
  }
}

async function refreshFiles() {
  const data = await api("/api/files");
  cachedFiles = data.files || [];
  renderFileTree();

  const hasBoard = cachedFiles.some((f) => f.path === "board.md");
  if (hasBoard) {
    const b = await api(`/api/files/content?path=${encodeURIComponent("board.md")}`);
    boardRaw = b.content || "";
    els.boardRendered.innerHTML = renderMarkdown(boardRaw);
    els.boardRendered.classList.remove("muted");
  } else {
    boardRaw = "";
    els.boardRendered.textContent = "No board.md yet.";
    els.boardRendered.classList.add("muted");
  }
}

function renderLineNumberedCode(text) {
  const lines = text.split("\n");
  if (lines.length > 2500) {
    els.filePreviewCode.classList.add("hidden");
    els.filePreviewText.classList.remove("hidden");
    els.filePreviewText.textContent = text;
    return;
  }
  els.filePreviewText.classList.add("hidden");
  els.filePreviewCode.classList.remove("hidden");
  els.filePreviewCode.innerHTML = lines
    .map((ln, idx) => `<div class="code-line"><span class="ln-num">${idx + 1}</span><span class="ln-txt">${escapeHtml(ln)}</span></div>`)
    .join("");
}

function renderActiveFileView() {
  if (previewIsMd && previewRenderMd) {
    els.filePreviewMd.classList.remove("hidden");
    els.filePreviewCode.classList.add("hidden");
    els.filePreviewText.classList.add("hidden");
    els.filePreviewMd.innerHTML = renderMarkdown(previewRawText);
    els.btnToggleMdPreview.textContent = "Raw";
  } else {
    els.filePreviewMd.classList.add("hidden");
    els.btnToggleMdPreview.textContent = "Rendered";
    renderLineNumberedCode(previewRawText);
  }
}

async function openFilePreview(path) {
  selectedFile = path;
  renderFileTree();
  document.querySelector('[data-tab="file"]').click();
  els.filePreviewHeader.textContent = path;
  els.btnDownloadFile.href = `/api/files/download?path=${encodeURIComponent(path)}`;
  els.btnDownloadFile.classList.remove("hidden");

  const ext = path.split(".").pop().toLowerCase();
  if (["png", "jpg", "jpeg", "webp", "gif", "svg"].includes(ext)) {
    els.btnToggleMdPreview.classList.add("hidden");
    els.filePreviewMd.classList.add("hidden");
    els.filePreviewCode.classList.add("hidden");
    els.filePreviewText.classList.add("hidden");
    els.filePreviewImg.classList.remove("hidden");
    els.filePreviewImg.src = `/api/files/content?path=${encodeURIComponent(path)}&t=${Date.now()}`;
  } else {
    els.filePreviewImg.classList.add("hidden");
    const data = await api(`/api/files/content?path=${encodeURIComponent(path)}`);
    if (data.kind === "binary") {
      els.btnToggleMdPreview.classList.add("hidden");
      els.filePreviewMd.classList.add("hidden");
      els.filePreviewCode.classList.add("hidden");
      els.filePreviewText.classList.remove("hidden");
      els.filePreviewText.textContent = data.content || "";
      return;
    }
    previewRawText = data.content || "";
    previewIsMd = ext === "md" || ext === "markdown";
    previewRenderMd = previewIsMd;
    els.btnToggleMdPreview.classList.toggle("hidden", !previewIsMd);
    renderActiveFileView();
  }
}

async function openSourceModal(sid) {
  try {
    const data = await api(`/api/library/${sid}`);
    const d = data.doc;
    els.sourceModalTitle.textContent = `S${d.sid} — ${d.title}`;
    els.sourceModalMeta.textContent = `${d.source}${d.url ? ` · ${d.url}` : ""} · ${d.chars} chars · ${d.added_at}`;
    els.sourceModalBody.textContent = (d.text || "").slice(0, 60000);
    els.sourceModal.showModal();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function refreshEvidence() {
  const data = await api("/api/evidence");
  els.sourcesList.innerHTML = "";
  for (const d of data.docs || []) {
    const card = document.createElement("div");
    card.className = "info-card clickable";
    card.innerHTML = `
      <div class="info-card-head"><strong>S${d.sid}</strong><span>${d.chars} chars</span></div>
      <div>${escapeHtml(d.title)}</div>
      <div class="card-actions">
        <button class="btn-xs" data-act="view">View</button>
        <button class="btn-xs btn-danger" data-act="del">Remove</button>
      </div>
    `;
    card.querySelector('[data-act="view"]').onclick = (e) => {
      e.stopPropagation();
      openSourceModal(d.sid);
    };
    card.querySelector('[data-act="del"]').onclick = async (e) => {
      e.stopPropagation();
      await api(`/api/library/${d.sid}`, { method: "DELETE" });
      refreshEvidence();
      refreshState();
    };
    card.onclick = () => openSourceModal(d.sid);
    els.sourcesList.appendChild(card);
  }
  if (!(data.docs || []).length) {
    els.sourcesList.innerHTML = `<div class="muted">No indexed sources yet.</div>`;
  }

  els.findingsList.innerHTML = "";
  for (const f of data.findings || []) {
    const card = document.createElement("div");
    card.className = "info-card";
    card.innerHTML = `
      <div class="info-card-head">
        <strong>F${f.fid} <span class="badge badge-${escapeHtml(f.status)}">${escapeHtml(f.status)}</span></strong>
        <span>${escapeHtml((f.domains || []).join(", "))}</span>
      </div>
      <div>${escapeHtml(f.claim)}</div>
      ${f.quote ? `<div class="quote-box">${escapeHtml(f.quote.slice(0, 260))}</div>` : ""}
      <div class="card-actions">
        <button class="btn-xs" data-v="verified">Verify</button>
        <button class="btn-xs" data-v="needs_more_sources">Need Sources</button>
        <button class="btn-xs btn-danger" data-v="disputed">Dispute</button>
      </div>
    `;
    card.querySelectorAll("button").forEach((btn) => {
      btn.onclick = async () => {
        try {
          await api(`/api/findings/${f.fid}/rule`, {
            method: "POST",
            body: JSON.stringify({ verdict: btn.dataset.v, note: "UI ruling" }),
          });
          refreshEvidence();
          refreshState();
        } catch (err) {
          showToast(err.message, "error");
        }
      };
    });
    els.findingsList.appendChild(card);
  }
  if (!(data.findings || []).length) {
    els.findingsList.innerHTML = `<div class="muted">No findings recorded.</div>`;
  }

  els.factsList.innerHTML = "";
  for (const x of data.facts || []) {
    const card = document.createElement("div");
    card.className = "info-card";
    card.innerHTML = `
      <div class="info-card-head">
        <span>#${x.id} [${escapeHtml(x.kind)}]</span>
        <span>${escapeHtml(x.author)} <button class="btn-xs btn-danger" style="margin-left:4px;">×</button></span>
      </div>
      <div>${escapeHtml(x.text)}</div>
    `;
    card.querySelector("button").onclick = async () => {
      await api(`/api/facts/${x.id}`, { method: "DELETE" });
      refreshEvidence();
      refreshState();
    };
    els.factsList.appendChild(card);
  }
  if (!(data.facts || []).length) {
    els.factsList.innerHTML = `<div class="muted">No project memories yet.</div>`;
  }

  els.lessonsList.innerHTML = "";
  for (const l of data.lessons || []) {
    const card = document.createElement("div");
    card.className = "info-card";
    card.innerHTML = `
      <div class="info-card-head">
        <span class="role-pill role-${escapeHtml(l.role)}">${escapeHtml(l.role)}</span>
        <button class="btn-xs btn-danger">×</button>
      </div>
      <div>${escapeHtml(l.text)}</div>
    `;
    card.querySelector("button").onclick = async () => {
      await api(`/api/lessons/${l.id}`, { method: "DELETE" });
      refreshEvidence();
    };
    els.lessonsList.appendChild(card);
  }
  if (!(data.lessons || []).length) {
    els.lessonsList.innerHTML = `<div class="muted">No operational lessons yet.</div>`;
  }
}

async function replayRun(runId) {
  try {
    const data = await api(`/api/runs/${runId}`);
    const r = data.run;
    els.timeline.innerHTML = "";
    activeTurnCard = null;
    activeTurnBody = null;
    els.runMeta.textContent = `Replay: Run #${r.id} (${r.mode}, ${r.status}) — ${r.objective}`;
    addSystemLine(`Replaying Run #${r.id} (${r.status}, ${r.rounds} rounds, ${r.duration_sec}s)`, "ok");

    for (const ev of data.events || []) {
      const p = ev.payload || {};
      if (ev.event_type === "turn_start") {
        startTurnCard(p.role || ev.role, p.round);
      } else if (ev.event_type === "thinking") {
        appendToolBlock("Reasoning", p.text || "");
      } else if (ev.event_type === "message") {
        if (activeTurnBody) activeTurnBody.innerHTML = renderMarkdown(p.text || "");
      } else if (ev.event_type === "tool_call") {
        appendToolBlock(`Call: ${p.tool}`, JSON.stringify(p.args || {}, null, 2));
      } else if (ev.event_type === "tool_result") {
        appendToolBlock(`Result: ${p.tool}`, p.result || "");
      } else if (ev.event_type === "user_message") {
        startTurnCard("User", "");
        if (activeTurnBody) activeTurnBody.innerHTML = renderMarkdown(p.text || "");
      } else if (ev.event_type === "error") {
        addSystemLine(p.message || "Error", "error");
      } else if (ev.event_type === "run_finished") {
        addSystemLine(`Run #${r.id} ${p.status}: ${p.summary || ""}`, "ok");
      }
    }
    activeTurnCard = null;
    activeTurnBody = null;
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function refreshAudit() {
  const data = await api("/api/audit");
  if (state?.models) {
    const m = state.models;
    els.modelsBox.innerHTML = `<div class="info-card">
      <div class="info-card-head"><strong>Provider: ${escapeHtml(state.provider || "ollama")}</strong><span>Max ${state.max_rounds ?? 24}r</span></div>
      <div>Director: <code>${escapeHtml(m.director)}</code></div>
      <div>Engineer: <code>${escapeHtml(m.engineer)}</code></div>
      <div>Reviewer: <code>${escapeHtml(m.reviewer)}</code></div>
      <div>Embed: <code>${escapeHtml(m.embed)}</code> · Vision: <code>${escapeHtml(m.vision)}</code></div>
    </div>`;
  }

  els.runsList.innerHTML = "";
  for (const r of data.runs || []) {
    const card = document.createElement("div");
    card.className = "info-card clickable";
    const stars = [1, 2, 3, 4, 5]
      .map((n) => `<button class="star-btn ${(r.rating || 0) >= n ? "lit" : ""}" data-star="${n}" title="Rate ${n}/5">★</button>`)
      .join("");
    const runTok = (r.prompt_tokens || 0) + (r.completion_tokens || 0);
    card.innerHTML = `
      <div class="info-card-head">
        <strong>#${r.id} <span class="badge badge-${escapeHtml(r.status)}">${escapeHtml(r.status)}</span></strong>
        <span>${r.rounds}r / ${r.duration_sec}s${runTok ? ` · ${runTok.toLocaleString()} tok` : ""}</span>
      </div>
      <div>${escapeHtml(r.objective.slice(0, 120))}</div>
      <div class="card-actions">
        <span class="muted">Click to replay</span>
        <span class="star-bar">${stars}</span>
      </div>
    `;
    card.querySelectorAll(".star-btn").forEach((btn) => {
      btn.onclick = async (e) => {
        e.stopPropagation();
        await api(`/api/runs/${r.id}/rate`, {
          method: "POST",
          body: JSON.stringify({ rating: Number(btn.dataset.star) }),
        });
        refreshAudit();
        showToast(`Rated Run #${r.id} (${btn.dataset.star}/5)`, "ok");
      };
    });
    card.onclick = () => replayRun(r.id);
    els.runsList.appendChild(card);
  }
  if (!(data.runs || []).length) {
    els.runsList.innerHTML = `<div class="muted">No runs recorded.</div>`;
  }

  const catFilter = els.auditCategoryFilter.value;
  const auditItems = (data.audit || []).filter((a) => !catFilter || a.category === catFilter);
  els.auditList.innerHTML =
    auditItems
      .map(
        (a) => `<div class="info-card">
      <div class="info-card-head"><span>${escapeHtml(a.actor)} · ${escapeHtml(a.category)}</span><span>${escapeHtml(a.outcome)}</span></div>
      <div class="muted">${escapeHtml(a.target)}</div>
    </div>`
      )
      .join("") || `<div class="muted">No audit events.</div>`;
  refreshRecovery();
}

async function refreshRecovery() {
  try {
    const rec = await api("/api/recovery");
    const items = [
      ...(rec.backups || []).map((b) => ({ ...b, kind: "backup" })),
      ...(rec.trash || []).map((t) => ({ ...t, kind: "trash" })),
    ];
    els.recoveryList.innerHTML = "";
    for (const item of items) {
      const card = document.createElement("div");
      card.className = "info-card";
      card.innerHTML = `
        <div class="info-card-head">
          <strong>[${item.kind}] ${escapeHtml(item.rel_path)}</strong>
          <span>${formatSize(item.size)}</span>
        </div>
        <div class="card-actions">
          <span class="muted">${escapeHtml(item.name)}</span>
          <button class="btn-xs" style="margin-left:auto;">Restore</button>
        </div>
      `;
      card.querySelector("button").onclick = async () => {
        const ep = item.kind === "backup" ? "/api/recovery/restore-backup" : "/api/recovery/restore-trash";
        const res = await api(ep, { method: "POST", body: JSON.stringify({ name: item.name }) });
        showToast(`Restored ${res.restored}`, "ok");
        refreshFiles();
        refreshRecovery();
      };
      els.recoveryList.appendChild(card);
    }
    if (!items.length) {
      els.recoveryList.innerHTML = `<div class="muted">No backups or trashed files.</div>`;
    }
  } catch (_) {}
}

function connectWS() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onopen = () => {
    els.wsIndicator.className = "ws-indicator connected";
  };
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    const { type, data } = msg;
    if (type === "state_changed") {
      renderState(data);
    } else if (type === "run_started") {
      els.runMeta.textContent = `Run #${data.run_id} (${data.mode}): ${data.objective}`;
      addSystemLine(`Run #${data.run_id} started (${data.mode}).`, "ok");
      refreshState();
    } else if (type === "turn_start") {
      startTurnCard(data.role, data.round);
      refreshState();
    } else if (type === "token") {
      if (activeTurnBody) {
        activeTurnRawText += data.text || "";
        activeTurnBody.textContent = activeTurnRawText;
        els.timeline.scrollTop = els.timeline.scrollHeight;
      }
    } else if (type === "message") {
      finalizeActiveTurnMarkdown(data.text);
    } else if (type === "thinking") {
      appendToolBlock("Reasoning", data.text || "");
    } else if (type === "tool_call") {
      appendToolBlock(`Call: ${data.tool}`, JSON.stringify(data.args || {}, null, 2));
    } else if (type === "tool_result") {
      appendToolBlock(`Result: ${data.tool}`, data.result || "");
    } else if (type === "user_message") {
      startTurnCard("User", "");
      if (activeTurnBody) activeTurnBody.innerHTML = renderMarkdown(data.text || "");
    } else if (type === "approval_needed") {
      pendingQueue.push(data);
      renderApprovalDrawer();
    } else if (type === "approval_resolved") {
      pendingQueue = pendingQueue.filter((r) => r.request_id !== data.request_id);
      renderApprovalDrawer();
    } else if (type === "workspace_changed" || type === "board_updated") {
      refreshFiles();
    } else if (type === "findings_updated") {
      refreshEvidence();
    } else if (type === "error") {
      addSystemLine(data.message || "Error", "error");
    } else if (type === "run_finished") {
      finalizeActiveTurnMarkdown();
      addSystemLine(`Run #${data.run_id} ${data.status} (${data.rounds} rounds, ${data.duration_sec}s): ${data.summary || ""}`, "ok");
      activeTurnBody = null;
      activeTurnCard = null;
      activeTurnRawText = "";
      refreshState();
      refreshFiles();
      refreshEvidence();
      refreshAudit();
    }
  };
  ws.onclose = () => {
    els.wsIndicator.className = "ws-indicator disconnected";
    setTimeout(connectWS, 1500);
  };
}

async function refreshState() {
  const s = await api("/api/state");
  renderState(s);
}

async function openSettingsModal() {
  if (!state) await refreshState();
  document.getElementById("setProvider").value = state.provider || "ollama";
  document.getElementById("setMaxRounds").value = state.max_rounds || 24;
  document.getElementById("setOllamaUrl").value = state.ollama_url || "http://localhost:11434";
  document.getElementById("setApiBaseUrl").value = state.api_base_url || "";
  document.getElementById("setApiKey").value = "";
  document.getElementById("setDirectorModel").value = state.models?.director || "";
  document.getElementById("setEngineerModel").value = state.models?.engineer || "";
  document.getElementById("setReviewerModel").value = state.models?.reviewer || "";
  document.getElementById("setEmbedModel").value = state.models?.embed || "";
  document.getElementById("setVisionModel").value = state.models?.vision || "";
  els.settingsModal.showModal();
  try {
    const h = await api("/api/health");
    const dl = document.getElementById("modelSuggestions");
    dl.innerHTML = (h.installed_models || []).map((m) => `<option value="${escapeHtml(m)}"></option>`).join("");
  } catch (_) {}
}

// Event Listeners
document.querySelectorAll(".tab").forEach((tab) => {
  tab.onclick = () => {
    document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    tab.classList.add("active");
    document.getElementById(`tab-${tab.dataset.tab}`).classList.add("active");
    if (tab.dataset.tab === "evidence") refreshEvidence();
    if (tab.dataset.tab === "audit") refreshAudit();
  };
});

els.fileFilter.oninput = renderFileTree;

els.projectSelect.onchange = async () => {
  try {
    const s = await api("/api/projects/select", {
      method: "POST",
      body: JSON.stringify({ slug: els.projectSelect.value }),
    });
    renderState(s);
    clearTimeline();
    refreshFiles();
    refreshEvidence();
    refreshAudit();
  } catch (err) {
    showToast(err.message, "error");
    refreshState();
  }
};

els.modeSelect.onchange = async () => {
  renderState(await api("/api/settings", { method: "POST", body: JSON.stringify({ mode: els.modeSelect.value }) }));
};
els.policySelect.onchange = async () => {
  renderState(await api("/api/settings", { method: "POST", body: JSON.stringify({ approval_mode: els.policySelect.value }) }));
};
els.btnOffline.onclick = async () => {
  renderState(await api("/api/settings", { method: "POST", body: JSON.stringify({ offline_mode: !state.offline_mode }) }));
};
els.btnStepMode.onclick = async () => {
  renderState(await api("/api/settings", { method: "POST", body: JSON.stringify({ step_mode: !state.step_mode }) }));
};

els.btnPause.onclick = () => api("/api/run/pause", { method: "POST" }).then(refreshState);
els.btnStepNext.onclick = () => api("/api/run/step", { method: "POST" });
els.btnStop.onclick = () => api("/api/run/stop", { method: "POST" }).then(refreshState);
els.btnRefreshFiles.onclick = refreshFiles;
els.btnClearStream.onclick = clearTimeline;

els.btnUploadFile.onclick = () => els.fileUploadInput.click();
els.fileUploadInput.onchange = async () => {
  const files = Array.from(els.fileUploadInput.files || []);
  els.fileUploadInput.value = "";
  if (!files.length) return;
  for (const file of files) {
    try {
      const b64 = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => {
          const res = String(reader.result || "");
          resolve(res.includes(",") ? res.split(",", 2)[1] : res);
        };
        reader.onerror = () => reject(new Error(`Failed to read ${file.name}`));
        reader.readAsDataURL(file);
      });
      const out = await api("/api/files/upload", {
        method: "POST",
        body: JSON.stringify({
          filename: file.name,
          content_base64: b64,
          auto_index: state?.project?.mode === "research",
        }),
      });
      showToast(
        out.indexed_sid ? `Uploaded & indexed ${out.path} as S${out.indexed_sid}` : `Uploaded ${out.path}`,
        "ok"
      );
    } catch (err) {
      showToast(err.message, "error");
    }
  }
  refreshFiles();
  refreshEvidence();
  refreshState();
};

document.querySelectorAll(".hero-try").forEach((btn) => {
  btn.onclick = async () => {
    const mode = btn.dataset.mode;
    if (mode && state?.project?.mode !== mode) {
      renderState(await api("/api/settings", { method: "POST", body: JSON.stringify({ mode }) }));
    }
    els.objectiveInput.value = btn.dataset.prompt || "";
    els.objectiveInput.focus();
  };
});

els.btnIndexWorkspace.onclick = async () => {
  try {
    const res = await api("/api/library/index", { method: "POST" });
    showToast(`Indexed ${res.indexed} workspace document(s).`, "ok");
    refreshState();
    refreshEvidence();
  } catch (err) {
    showToast(err.message, "error");
  }
};

els.btnAllow.onclick = () => resolveCurrentApproval("allow");
els.btnAlways.onclick = () => resolveCurrentApproval("always");
els.btnDeny.onclick = () => resolveCurrentApproval("deny");

els.composerForm.onsubmit = async (e) => {
  e.preventDefault();
  const text = els.objectiveInput.value.trim();
  if (!text) return;
  els.objectiveInput.value = "";
  try {
    await api("/api/run/start", { method: "POST", body: JSON.stringify({ objective: text }) });
  } catch (err) {
    showToast(err.message, "error");
  }
};

els.objectiveInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || !e.shiftKey)) {
    e.preventDefault();
    els.composerForm.requestSubmit();
  }
});

// Board direct edit
els.btnBoardEdit.onclick = () => {
  els.boardEditor.value = boardRaw;
  els.boardRendered.classList.add("hidden");
  els.boardEditor.classList.remove("hidden");
  els.btnBoardEdit.classList.add("hidden");
  els.btnBoardSave.classList.remove("hidden");
  els.btnBoardCancel.classList.remove("hidden");
};
els.btnBoardCancel.onclick = () => {
  els.boardEditor.classList.add("hidden");
  els.boardRendered.classList.remove("hidden");
  els.btnBoardEdit.classList.remove("hidden");
  els.btnBoardSave.classList.add("hidden");
  els.btnBoardCancel.classList.add("hidden");
};
els.btnBoardSave.onclick = async () => {
  await api("/api/board", { method: "PUT", body: JSON.stringify({ content: els.boardEditor.value }) });
  els.btnBoardCancel.click();
  refreshFiles();
  showToast("Updated board.md", "ok");
};

els.btnToggleMdPreview.onclick = () => {
  previewRenderMd = !previewRenderMd;
  renderActiveFileView();
};

// Evidence actions
els.libSearchForm.onsubmit = async (e) => {
  e.preventDefault();
  const q = els.libSearchInput.value.trim();
  if (!q) {
    els.libSearchResults.innerHTML = "";
    return;
  }
  const data = await api("/api/library/search", { method: "POST", body: JSON.stringify({ query: q, top_k: 6 }) });
  els.libSearchResults.innerHTML =
    (data.results || [])
      .map(
        (r) => `<div class="info-card clickable" data-sid="${r.sid}">
      <div class="info-card-head"><strong>S${r.sid} · ${escapeHtml(r.doc?.title || "")}</strong><span>score ${r.rrf_score}</span></div>
      <div class="muted">${escapeHtml((r.text || "").slice(0, 220))}</div>
    </div>`
      )
      .join("") || `<div class="muted">No matching passages (${escapeHtml(data.mode)}).</div>`;
  els.libSearchResults.querySelectorAll("[data-sid]").forEach((el) => {
    el.onclick = () => openSourceModal(Number(el.dataset.sid));
  });
};

function openEntryModal(mode) {
  entryMode = mode;
  els.entryModalForm.reset();
  if (mode === "source") {
    els.entryModalTitle.textContent = "Add Text Source to Project Library";
    els.entryFieldPrimary.classList.remove("hidden");
    els.entryPrimaryLabel.textContent = "Title";
    els.entryPrimaryInput.placeholder = "e.g. Gleich et al. (2005) Notes";
    els.entryFieldSelect.classList.add("hidden");
    els.entryFieldSecondary.classList.remove("hidden");
    els.entrySecondaryLabel.textContent = "Source URL (optional)";
    els.entrySecondaryInput.placeholder = "https://...";
    els.entryBodyLabel.textContent = "Source Text";
  } else if (mode === "fact") {
    els.entryModalTitle.textContent = "Add Project Memory";
    els.entryFieldPrimary.classList.add("hidden");
    els.entryFieldSelect.classList.remove("hidden");
    els.entrySelectLabel.textContent = "Kind";
    els.entrySelectInput.innerHTML = `
      <option value="decision">decision</option>
      <option value="fact">fact</option>
      <option value="note">note</option>
      <option value="gotcha">gotcha</option>
    `;
    els.entryFieldSecondary.classList.remove("hidden");
    els.entrySecondaryLabel.textContent = "Tags (optional)";
    els.entrySecondaryInput.placeholder = "architecture, api";
    els.entryBodyLabel.textContent = "Memory Content";
  } else {
    els.entryModalTitle.textContent = "Add Operational Lesson";
    els.entryFieldPrimary.classList.add("hidden");
    els.entryFieldSelect.classList.remove("hidden");
    els.entrySelectLabel.textContent = "Target Role";
    els.entrySelectInput.innerHTML = `
      <option value="Engineer">Engineer</option>
      <option value="Reviewer">Reviewer</option>
      <option value="Director">Director</option>
    `;
    els.entryFieldSecondary.classList.add("hidden");
    els.entryBodyLabel.textContent = "Operational Rule / Lesson";
  }
  els.entryModal.showModal();
}

els.closeEntryModal.onclick = () => els.entryModal.close();
els.entryModalForm.onsubmit = async (e) => {
  e.preventDefault();
  try {
    const bodyText = els.entryBodyInput.value.trim();
    if (!bodyText) return;
    if (entryMode === "source") {
      await api("/api/library/add", {
        method: "POST",
        body: JSON.stringify({
          title: els.entryPrimaryInput.value.trim(),
          url: els.entrySecondaryInput.value.trim(),
          text: bodyText,
        }),
      });
      showToast("Added source to project library.", "ok");
    } else if (entryMode === "fact") {
      await api("/api/facts", {
        method: "POST",
        body: JSON.stringify({
          kind: els.entrySelectInput.value,
          tags: els.entrySecondaryInput.value.trim(),
          text: bodyText,
        }),
      });
      showToast("Saved project memory.", "ok");
    } else {
      await api("/api/lessons", {
        method: "POST",
        body: JSON.stringify({
          role: els.entrySelectInput.value,
          text: bodyText,
        }),
      });
      showToast("Saved operational lesson.", "ok");
    }
    els.entryModal.close();
    refreshEvidence();
    refreshState();
  } catch (err) {
    showToast(err.message, "error");
  }
};

els.btnAddSource.onclick = () => openEntryModal("source");

els.exportReportForm.onsubmit = async (e) => {
  e.preventDefault();
  const title = els.reportTitleInput.value.trim() || `${state?.project?.name || "Meridian"} Report`;
  const fmt = els.reportFormatSelect.value;
  try {
    const res = await api("/api/reports/export", { method: "POST", body: JSON.stringify({ title, format: fmt }) });
    showToast(`Exported ${res.path}`, "ok");
    refreshFiles();
    openFilePreview(res.path);
  } catch (err) {
    showToast(err.message, "error");
  }
};

els.btnAddFact.onclick = () => openEntryModal("fact");
els.btnAddLesson.onclick = () => openEntryModal("lesson");

els.auditCategoryFilter.onchange = refreshAudit;
els.btnRefreshRecovery.onclick = refreshRecovery;

// Modals
els.btnNewProject.onclick = () => {
  renderProjectManagerList();
  els.projectModal.showModal();
};
els.closeProjectModal.onclick = () => els.projectModal.close();
els.projectModalForm.onsubmit = async (e) => {
  e.preventDefault();
  try {
    const s = await api("/api/projects", {
      method: "POST",
      body: JSON.stringify({
        name: document.getElementById("projName").value,
        mode: document.getElementById("projMode").value,
        workspace_dir: document.getElementById("projWorkspace").value.trim() || null,
        description: document.getElementById("projDesc").value,
      }),
    });
    els.projectModalForm.reset();
    els.projectModal.close();
    renderState(s);
    refreshFiles();
    refreshEvidence();
    refreshAudit();
    showToast(`Active project: ${s.project.name}`, "ok");
  } catch (err) {
    showToast(err.message, "error");
  }
};

els.btnSettings.onclick = openSettingsModal;
els.btnOpenSettingsInline.onclick = openSettingsModal;
els.closeSettingsModal.onclick = () => els.settingsModal.close();
els.settingsForm.onsubmit = async (e) => {
  e.preventDefault();
  try {
    const body = {
      provider: document.getElementById("setProvider").value,
      max_rounds: Number(document.getElementById("setMaxRounds").value),
      ollama_url: document.getElementById("setOllamaUrl").value.trim(),
      api_base_url: document.getElementById("setApiBaseUrl").value.trim(),
      api_key: document.getElementById("setApiKey").value.trim() || null,
      director_model: document.getElementById("setDirectorModel").value.trim(),
      engineer_model: document.getElementById("setEngineerModel").value.trim(),
      reviewer_model: document.getElementById("setReviewerModel").value.trim(),
      embed_model: document.getElementById("setEmbedModel").value.trim(),
      vision_model: document.getElementById("setVisionModel").value.trim(),
      persist: true,
    };
    const s = await api("/api/settings", { method: "POST", body: JSON.stringify(body) });
    renderState(s);
    refreshAudit();
    els.settingsModal.close();
    showToast("Settings saved.", "ok");
  } catch (err) {
    showToast(err.message, "error");
  }
};

els.btnHealth.onclick = async () => {
  els.healthModal.showModal();
  els.healthOutput.innerHTML = `<div class="muted">Checking endpoint and models...</div>`;
  try {
    const h = await api("/api/health");
    const roleRows = Object.entries(h.roles || {})
      .map(
        ([role, info]) => `<div class="info-card">
        <div class="info-card-head"><strong>${escapeHtml(role.toUpperCase())}</strong><span class="badge ${info.installed ? "badge-verified" : "badge-disputed"}">${info.installed ? "Available" : "Missing"}</span></div>
        <div><code>${escapeHtml(info.model)}</code></div>
      </div>`
      )
      .join("");
    els.healthOutput.innerHTML = `
      <div class="info-card">
        <div class="info-card-head"><strong>Endpoint (${escapeHtml(h.provider)})</strong><span class="badge ${h.reachable ? "badge-verified" : "badge-disputed"}">${h.reachable ? "Online" : "Unreachable"}</span></div>
        <div class="muted">${escapeHtml(h.endpoint)}</div>
      </div>
      ${roleRows}
      <div class="info-card">
        <div class="info-card-head"><strong>Embeddings</strong><span class="badge ${h.embed_model?.installed ? "badge-verified" : "badge-unverified"}">${h.embed_model?.installed ? "Available" : "Missing"}</span></div>
        <div><code>${escapeHtml(h.embed_model?.model)}</code></div>
      </div>
      <div class="info-card">
        <div class="info-card-head"><strong>Vision</strong><span class="badge ${h.vision_model?.installed ? "badge-verified" : "badge-unverified"}">${h.vision_model?.installed ? "Available" : "Missing"}</span></div>
        <div><code>${escapeHtml(h.vision_model?.model)}</code></div>
      </div>
    `;
  } catch (err) {
    els.healthOutput.innerHTML = `<div class="sys-line error">${escapeHtml(err.message)}</div>`;
  }
};
els.closeHealthModal.onclick = () => els.healthModal.close();
els.closeSourceModal.onclick = () => els.sourceModal.close();

// Boot
await refreshState();
if (state?.running && state?.current_run_id && hydratedRunId !== state.current_run_id) {
  hydratedRunId = state.current_run_id;
  await replayRun(state.current_run_id);
}
await refreshFiles();
await refreshEvidence();
await refreshAudit();
connectWS();
