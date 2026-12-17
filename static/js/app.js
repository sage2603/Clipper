import { api, fmtTime } from "./api.js";
import { ClipStudioEditor } from "./editor.js";
import { drawSurgeTimeline, renderSourcePreviewPlayer } from "./timeline.js";

const CAT_LABELS = {
  funny: "😂 Funny",
  new_find: "🔍 New Find",
  hidden: "👁️ Hidden",
  hype: "🔥 Hype",
  mixed: "⭐ Highlight",
};

const state = {
  project: null,
  activeHighlightId: null,
  selectedApproveIds: new Set(),
  customRanges: {},
  filterCategory: "all",
  uploadFile: null,
  pollTimer: null,
  geminiKey: localStorage.getItem("clipcutter_gemini_key") || "",
};

const editor = new ClipStudioEditor({
  onToast: showToast,
  onExportComplete: (exp) => {
    if (!state.project) return;
    state.project.exports = [exp, ...(state.project.exports || [])];
    renderEditorRails();
    showToast(`Export ready! Click Download in Exported MP4s.`);
  },
});

function showToast(msg) {
  const box = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

function switchView(viewName) {
  document.querySelectorAll(".view-section").forEach((s) => s.classList.remove("active"));
  document.getElementById(`view-${viewName}`).classList.add("active");
  document.querySelectorAll("#stepperNav .step-pill").forEach((p) => {
    p.classList.toggle("active", p.dataset.view === viewName);
  });
  if (viewName === "preview" && state.project) {
    setTimeout(() => {
      drawSurgeTimeline(
        document.getElementById("surgeTimelineCanvas"),
        state.project,
        state.activeHighlightId,
        handleTimelineSelect
      );
    }, 30);
  }
}

function updateNavAvailability() {
  const hasProject = !!state.project && state.project.status === "ready";
  const clippedList = hasProject ? (state.project.highlights || []).filter((h) => h.clipped) : [];
  document.getElementById("navPreviewBtn").disabled = !hasProject;
  document.getElementById("navEditorBtn").disabled = !hasProject;

  const nextBtn = document.getElementById("btnNextToEditor");
  if (nextBtn) {
    nextBtn.textContent = clippedList.length
      ? `Open Editor (${clippedList.length}) →`
      : "Cut & Next →";
  }
}

// Intake Tab Switching & Drag-Drop
document.querySelectorAll("[data-intake-tab]").forEach((btn) => {
  btn.onclick = () => {
    document.querySelectorAll("[data-intake-tab]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const target = btn.dataset.intakeTab;
    document.getElementById("urlIntakeForm").classList.toggle("active", target === "url");
    document.getElementById("uploadIntakeForm").classList.toggle("active", target === "upload");
  };
});

const dropzone = document.getElementById("uploadDropzone");
const fileInput = document.getElementById("inputUploadFile");
dropzone.onclick = () => fileInput.click();
dropzone.ondragover = (e) => {
  e.preventDefault();
  dropzone.classList.add("dragover");
};
dropzone.ondragleave = () => dropzone.classList.remove("dragover");
dropzone.ondrop = (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragover");
  if (e.dataTransfer.files?.[0]) {
    state.uploadFile = e.dataTransfer.files[0];
    document.getElementById("uploadFileName").textContent = `Selected: ${state.uploadFile.name}`;
  }
};
fileInput.onchange = () => {
  if (fileInput.files?.[0]) {
    state.uploadFile = fileInput.files[0];
    document.getElementById("uploadFileName").textContent = `Selected: ${state.uploadFile.name}`;
  }
};

// URL Analysis Submit
document.getElementById("urlIntakeForm").onsubmit = async (e) => {
  e.preventDefault();
  const mode = document.getElementById("selectClipMode").value;
  const maxDur = mode === "extended" ? 115 : 58;
  try {
    showProgress(4, "Submitting link for analysis...");
    const proj = await api.analyzeUrl({
      url: document.getElementById("inputVideoUrl").value.trim(),
      twitch_url: document.getElementById("inputTwitchUrl").value.trim() || null,
      twitch_channel_hint: document.getElementById("inputTwitchHint").value.trim() || null,
      auto_search_twitch: document.getElementById("chkAutoTwitch").checked,
      clip_mode: mode,
      max_clip_duration: maxDur,
      max_highlights: parseInt(document.getElementById("inputMaxHighlights").value || "8", 10),
      gemini_api_key: state.geminiKey || null,
    });
    startPollingProject(proj.id);
  } catch (err) {
    hideProgress();
    showToast(err.message);
  }
};

// Upload Analysis Submit
document.getElementById("uploadIntakeForm").onsubmit = async (e) => {
  e.preventDefault();
  if (!state.uploadFile) {
    showToast("Please choose a video file to upload first.");
    return;
  }
  const fd = new FormData();
  fd.append("video", state.uploadFile);
  const subFile = document.getElementById("inputUploadSub").files?.[0];
  if (subFile) fd.append("subtitle", subFile);
  const titleVal = document.getElementById("inputUploadTitle").value.trim();
  if (titleVal) fd.append("title", titleVal);
  const twUrl = document.getElementById("inputUploadTwitchUrl").value.trim();
  if (twUrl) fd.append("twitch_url", twUrl);
  const mode = document.getElementById("selectUploadClipMode").value;
  fd.append("clip_mode", mode);
  fd.append("max_clip_duration", mode === "extended" ? "115" : "58");
  if (state.geminiKey) fd.append("gemini_api_key", state.geminiKey);

  try {
    showProgress(6, "Uploading video to ClipCutter Studio...");
    const proj = await api.analyzeUpload(fd);
    startPollingProject(proj.id);
  } catch (err) {
    hideProgress();
    showToast(err.message);
  }
};

function showProgress(pct, msg) {
  document.getElementById("analysisProgressPanel").classList.remove("hidden");
  document.getElementById("progressBarFill").style.width = `${pct}%`;
  document.getElementById("progressPct").textContent = `${pct}%`;
  document.getElementById("progressMessage").textContent = msg;
}

function hideProgress() {
  document.getElementById("analysisProgressPanel").classList.add("hidden");
}

function startPollingProject(projectId) {
  if (state.pollTimer) clearInterval(state.pollTimer);
  state.pollTimer = setInterval(async () => {
    try {
      const proj = await api.getProject(projectId);
      showProgress(proj.progress || 10, proj.status_message || "Analyzing...");
      if (proj.status === "ready") {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
        hideProgress();
        loadProjectIntoWorkspace(proj);
        switchView("preview");
      } else if (proj.status === "error") {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
        hideProgress();
        showToast(proj.status_message || "Analysis failed");
      }
    } catch (err) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
      hideProgress();
      showToast(err.message);
    }
  }, 1200);
}

function loadProjectIntoWorkspace(proj) {
  state.project = proj;
  state.customRanges = {};
  state.selectedApproveIds = new Set(
    (proj.highlights || []).slice(0, 3).map((h) => h.id)
  );
  state.activeHighlightId = proj.highlights?.[0]?.id || null;

  renderPreviewView();
  updateNavAvailability();

  const firstClipped = (proj.highlights || []).find((h) => h.clipped);
  if (firstClipped) {
    renderEditorRails();
    editor.loadClip(proj, firstClipped);
  }
}

function renderPreviewView() {
  const p = state.project;
  if (!p) return;

  document.getElementById("previewProjectTitle").textContent = p.title || "Stream Highlights";
  const st = p.stats || {};
  document.getElementById("previewProjectMeta").textContent =
    `${p.channel ? p.channel + " • " : ""}Duration: ${fmtTime(p.duration)} • ` +
    `Chat Msgs: ${st.total_chat_messages || 0} (Twitch: ${st.twitch_messages || 0}) • ` +
    `Transcript Lines: ${st.transcript_segments || 0}`;

  document.getElementById("rescoreModeSelect").value = p.max_clip_duration > 60 ? "115" : "58";

  // Twitch Sync Card
  const twCard = document.getElementById("twitchSyncCard");
  if (p.twitch_url || (p.twitch_matches && p.twitch_matches.length > 0)) {
    twCard.classList.remove("hidden");
    const best = p.twitch_matches?.[0];
    document.getElementById("twitchMatchTitle").textContent =
      best?.title || p.twitch_url || "Twitch VOD Connected";
    document.getElementById("twitchMatchStats").textContent = best
      ? `(${Math.round(best.match_confidence * 100)}% match, ${st.twitch_messages || 0} chat msgs)`
      : `(${st.twitch_messages || 0} chat msgs)`;

    const sel = document.getElementById("twitchMatchSelect");
    if (p.twitch_matches && p.twitch_matches.length > 1) {
      sel.classList.remove("hidden");
      sel.innerHTML = p.twitch_matches
        .map((m) => `<option value="${m.url}" ${m.url === p.twitch_url ? "selected" : ""}>${m.channel}: ${m.title.slice(0, 40)}</option>`)
        .join("");
    } else {
      sel.classList.add("hidden");
    }

    document.getElementById("twitchOffsetSlider").value = String(p.twitch_offset_sec || 0);
    document.getElementById("twitchOffsetVal").textContent = `${p.twitch_offset_sec || 0}s`;
  } else {
    twCard.classList.add("hidden");
  }

  renderHighlightList();
  drawSurgeTimeline(
    document.getElementById("surgeTimelineCanvas"),
    p,
    state.activeHighlightId,
    handleTimelineSelect
  );

  const activeHl = (p.highlights || []).find((h) => h.id === state.activeHighlightId);
  if (activeHl) previewHighlightTimestamp(activeHl);
}

function handleTimelineSelect(highlightId, timeSec) {
  if (highlightId) {
    const hl = state.project.highlights.find((h) => h.id === highlightId);
    if (hl) {
      state.activeHighlightId = hl.id;
      previewHighlightTimestamp(hl);
      renderHighlightList();
      drawSurgeTimeline(
        document.getElementById("surgeTimelineCanvas"),
        state.project,
        state.activeHighlightId,
        handleTimelineSelect
      );
      return;
    }
  }
  // Clicked empty spot on timeline -> preview 30s around clickTime
  renderSourcePreviewPlayer(
    document.getElementById("sourcePlayerBox"),
    state.project,
    Math.max(0, timeSec - 5),
    timeSec + 25
  );
  document.getElementById("activePreviewRange").textContent =
    `Timeline scrub: ${fmtTime(Math.max(0, timeSec - 5))} → ${fmtTime(timeSec + 25)}`;
}

function previewHighlightTimestamp(hl) {
  const range = state.customRanges[hl.id] || [hl.start, hl.end];
  renderSourcePreviewPlayer(
    document.getElementById("sourcePlayerBox"),
    state.project,
    range[0],
    range[1]
  );
  document.getElementById("activePreviewRange").textContent =
    `Previewing "${hl.title}" • ${fmtTime(range[0])} → ${fmtTime(range[1])} (${Math.round(range[1] - range[0])}s)`;
}

function renderHighlightList() {
  const p = state.project;
  if (!p) return;
  const listEl = document.getElementById("highlightList");
  listEl.innerHTML = "";

  const filtered = (p.highlights || []).filter(
    (h) => state.filterCategory === "all" || h.category === state.filterCategory
  );
  document.getElementById("highlightCount").textContent = String(filtered.length);

  for (const hl of filtered) {
    const range = state.customRanges[hl.id] || [hl.start, hl.end];
    const dur = Math.max(1, range[1] - range[0]);
    const isChecked = state.selectedApproveIds.has(hl.id);

    const card = document.createElement("div");
    card.className = `hl-card ${hl.id === state.activeHighlightId ? "active" : ""}`;
    card.innerHTML = `
      <div class="hl-card-top">
        <div class="hl-badges">
          <span class="cat-badge cat-${hl.category}">${CAT_LABELS[hl.category] || hl.category}</span>
          <span class="score-pill">Score ${Math.round(hl.score)}</span>
          ${hl.clipped ? `<span class="clipped-tag">✓ CUT</span>` : ""}
        </div>
        <label style="display:flex;align-items:center;gap:4px;font-size:11px;cursor:pointer">
          <input type="checkbox" class="hl-approve-chk" ${isChecked ? "checked" : ""} /> Approve
        </label>
      </div>
      <div class="hl-title">${escapeHtml(hl.title)}</div>
      <div class="hl-reason">${escapeHtml(hl.reason)}</div>
      <div class="hl-signals">
        ${hl.chat_surge_score > 0 ? `<span class="sig-chip">💬 Chat ${Math.round(hl.chat_surge_score)}</span>` : ""}
        ${hl.emoji_score > 0 ? `<span class="sig-chip">😂 Emoji ${Math.round(hl.emoji_score)}</span>` : ""}
        ${hl.transcript_score > 0 ? `<span class="sig-chip">📝 Transcript ${Math.round(hl.transcript_score)}</span>` : ""}
        ${hl.audio_score > 0 ? `<span class="sig-chip">🔊 Audio ${Math.round(hl.audio_score)}</span>` : ""}
        ${hl.twitch_boost > 0 ? `<span class="sig-chip">🟣 Twitch ${Math.round(hl.twitch_boost)}</span>` : ""}
      </div>
      ${
        hl.sample_comments?.length
          ? `<div class="hl-samples">${hl.sample_comments.slice(0, 3).map((c) => `<div>${escapeHtml(c)}</div>`).join("")}</div>`
          : hl.transcript_excerpt
          ? `<div class="hl-samples"><div>“${escapeHtml(hl.transcript_excerpt.slice(0, 140))}”</div></div>`
          : ""
      }
      <div class="hl-trim-row">
        <input type="number" class="inp-start" step="1" min="0" value="${range[0].toFixed(1)}" title="Start sec" />
        <input type="number" class="inp-end" step="1" min="2" value="${range[1].toFixed(1)}" title="End sec" />
        <span class="muted-hint">${Math.round(dur)}s</span>
      </div>
      <div class="hl-card-actions">
        <button class="btn btn-ghost btn-sm btn-preview-ts">▶ Preview Timestamp</button>
        ${
          hl.clipped
            ? `<button class="btn btn-accent btn-sm btn-open-editor">✨ Edit on Spot</button>`
            : `<button class="btn btn-primary btn-sm btn-cut-one">✂️ Cut Clip</button>`
        }
      </div>
    `;

    card.onclick = (ev) => {
      if (ev.target.closest("input, button, label")) return;
      state.activeHighlightId = hl.id;
      previewHighlightTimestamp(hl);
      renderHighlightList();
      drawSurgeTimeline(
        document.getElementById("surgeTimelineCanvas"),
        state.project,
        state.activeHighlightId,
        handleTimelineSelect
      );
    };

    card.querySelector(".hl-approve-chk").onchange = (ev) => {
      if (ev.target.checked) state.selectedApproveIds.add(hl.id);
      else state.selectedApproveIds.delete(hl.id);
      updateApproveCounter();
    };

    const sInp = card.querySelector(".inp-start");
    const eInp = card.querySelector(".inp-end");
    const syncRange = () => {
      let s = Math.max(0, parseFloat(sInp.value) || 0);
      let e = Math.max(s + 2, parseFloat(eInp.value) || s + 10);
      if (e - s > 120) {
        e = s + 120;
        eInp.value = e.toFixed(1);
        showToast("Clip length capped at 120 seconds (2 min max).");
      }
      state.customRanges[hl.id] = [s, e];
      card.querySelector(".hl-trim-row span").textContent = `${Math.round(e - s)}s`;
    };
    sInp.onchange = syncRange;
    eInp.onchange = syncRange;

    card.querySelector(".btn-preview-ts").onclick = () => {
      state.activeHighlightId = hl.id;
      previewHighlightTimestamp(hl);
      renderHighlightList();
    };

    const cutBtn = card.querySelector(".btn-cut-one");
    if (cutBtn) {
      cutBtn.onclick = () => executeCut([hl.id]);
    }
    const edBtn = card.querySelector(".btn-open-editor");
    if (edBtn) {
      edBtn.onclick = () => openClipInEditor(hl.id);
    }

    listEl.appendChild(card);
  }
  updateApproveCounter();
}

function updateApproveCounter() {
  document.getElementById("selectedApproveCount").textContent = String(state.selectedApproveIds.size);
}

let isCuttingInProgress = false;

async function executeCut(ids) {
  if (isCuttingInProgress) return;
  if (!state.project || !ids.length) {
    showToast("Check at least one highlight checkbox first.");
    return;
  }

  isCuttingInProgress = true;
  const btn = document.getElementById("btnApproveAndCutSelected");
  const singleBtn = document.getElementById("btnCutSingleNow");
  const nextBtn = document.getElementById("btnNextToEditor");
  const banner = document.getElementById("cutProgressBanner");
  const bannerText = document.getElementById("cutProgressText");
  const bannerBar = document.getElementById("cutProgressBar");

  btn.disabled = true;
  singleBtn.disabled = true;
  if (nextBtn) nextBtn.disabled = true;
  banner.classList.remove("hidden");

  let firstCutId = null;
  let successCount = 0;

  try {
    for (let i = 0; i < ids.length; i++) {
      const hid = ids[i];
      const hl = (state.project.highlights || []).find((h) => h.id === hid);
      const label = hl ? hl.title.slice(0, 32) : hid;
      const pct = Math.max(8, Math.round((i / ids.length) * 100));
      bannerText.textContent = `✂️ Cutting clip ${i + 1} of ${ids.length}: ${label}...`;
      bannerBar.style.width = `${pct}%`;

      const singleRange = state.customRanges[hid] ? { [hid]: state.customRanges[hid] } : {};
      const updated = await api.approveAndCut(state.project.id, [hid], singleRange);
      state.project = updated;
      if (!firstCutId) firstCutId = hid;
      successCount += 1;

      updateNavAvailability();
      renderHighlightList();
      renderEditorRails();
    }

    bannerBar.style.width = "100%";
    bannerText.textContent = `✅ Cut ${successCount} clip(s)! Opening Editor...`;
    showToast(`Cut ${successCount} clip(s) cleanly! Opening On-the-Spot Editor...`);
    if (firstCutId) openClipInEditor(firstCutId);
  } catch (err) {
    showToast(`Cut error: ${err.message}`);
  } finally {
    isCuttingInProgress = false;
    btn.disabled = false;
    singleBtn.disabled = false;
    if (nextBtn) nextBtn.disabled = false;
    setTimeout(() => banner.classList.add("hidden"), 1200);
  }
}

function goToEditorOrCutApproved() {
  if (!state.project) return;
  const clipped = (state.project.highlights || []).filter((h) => h.clipped);
  if (clipped.length > 0) {
    openClipInEditor(clipped[0].id);
    return;
  }
  const toCut = state.selectedApproveIds.size > 0
    ? [...state.selectedApproveIds]
    : state.activeHighlightId
    ? [state.activeHighlightId]
    : [];
  if (!toCut.length) {
    showToast("Select at least one highlight clip first.");
    return;
  }
  executeCut(toCut);
}

function openClipInEditor(clipId) {
  if (!state.project) return;
  const clip = (state.project.highlights || []).find((h) => h.id === clipId && h.clipped);
  if (!clip) return;
  renderEditorRails(clip.id);
  editor.loadClip(state.project, clip);
  switchView("editor");
}

function renderEditorRails(activeClipId = editor.clip?.id) {
  if (!state.project) return;
  const clipsList = document.getElementById("editorClipsList");
  clipsList.innerHTML = "";
  const clipped = (state.project.highlights || []).filter((h) => h.clipped);

  for (const h of clipped) {
    const item = document.createElement("div");
    item.className = `rail-item ${h.id === activeClipId ? "active" : ""}`;
    item.innerHTML = `
      <div><strong>${escapeHtml(h.title.slice(0, 32))}</strong></div>
      <div class="rail-item-sub">${fmtTime(h.start)}–${fmtTime(h.end)} (${Math.round(h.duration)}s)</div>
    `;
    item.onclick = () => openClipInEditor(h.id);
    clipsList.appendChild(item);
  }

  const exportsList = document.getElementById("editorExportsList");
  exportsList.innerHTML = "";
  for (const exp of state.project.exports || []) {
    const row = document.createElement("div");
    row.className = "rail-item export-item";
    row.innerHTML = `
      <div><strong>${exp.aspect_ratio} • ${exp.background_mode}</strong></div>
      <div class="rail-item-sub">${Math.round(exp.duration)}s MP4</div>
      <a class="btn btn-primary btn-sm" href="${exp.url}" download="${exp.filename}">⬇ Download MP4</a>
    `;
    exportsList.appendChild(row);
  }
}

// Preview Toolbar Actions
document.querySelectorAll("#categoryFilterPills .pill").forEach((pill) => {
  pill.onclick = () => {
    document.querySelectorAll("#categoryFilterPills .pill").forEach((p) => p.classList.remove("active"));
    pill.classList.add("active");
    state.filterCategory = pill.dataset.cat;
    renderHighlightList();
  };
});

document.getElementById("btnReplaySegment").onclick = () => {
  if (!state.project || !state.activeHighlightId) return;
  const hl = state.project.highlights.find((h) => h.id === state.activeHighlightId);
  if (hl) previewHighlightTimestamp(hl);
};

document.getElementById("btnCutSingleNow").onclick = () => {
  if (state.activeHighlightId) executeCut([state.activeHighlightId]);
};

document.getElementById("btnApproveAndCutSelected").onclick = () => {
  const ids = state.selectedApproveIds.size > 0
    ? [...state.selectedApproveIds]
    : state.activeHighlightId
    ? [state.activeHighlightId]
    : [];
  executeCut(ids);
};

document.getElementById("btnNextToEditor").onclick = () => {
  goToEditorOrCutApproved();
};

document.getElementById("btnSelectTop3").onclick = () => {
  if (!state.project) return;
  state.selectedApproveIds = new Set((state.project.highlights || []).slice(0, 3).map((h) => h.id));
  renderHighlightList();
};

document.getElementById("btnRescore").onclick = async () => {
  if (!state.project) return;
  const maxDur = parseFloat(document.getElementById("rescoreModeSelect").value || "58");
  const updated = await api.rescore(state.project.id, maxDur);
  loadProjectIntoWorkspace(updated);
  showToast(`Re-scored clips for <= ${maxDur}s target.`);
};

// Twitch Sync Controls
document.getElementById("twitchOffsetSlider").oninput = (e) => {
  document.getElementById("twitchOffsetVal").textContent = `${e.target.value}s`;
};

document.getElementById("btnApplyTwitchOffset").onclick = async () => {
  if (!state.project) return;
  const offset = parseFloat(document.getElementById("twitchOffsetSlider").value || "0");
  const sel = document.getElementById("twitchMatchSelect");
  const twUrl = !sel.classList.contains("hidden") ? sel.value : state.project.twitch_url;
  const updated = await api.syncTwitch(state.project.id, twUrl, offset);
  loadProjectIntoWorkspace(updated);
  showToast(`Applied Twitch sync offset (${offset}s).`);
};

// Stepper Navigation
document.querySelectorAll("#stepperNav .step-pill").forEach((pill) => {
  pill.onclick = () => {
    if (pill.disabled) return;
    if (pill.dataset.view === "editor") {
      goToEditorOrCutApproved();
      return;
    }
    switchView(pill.dataset.view);
  };
});
document.getElementById("brandHomeBtn").onclick = () => switchView("intake");

// Modals: Projects & AI Settings
document.getElementById("btnProjectsModal").onclick = async () => {
  const modal = document.getElementById("projectsModal");
  const list = document.getElementById("projectsModalList");
  list.innerHTML = "<div class='muted-hint'>Loading saved projects...</div>";
  modal.classList.remove("hidden");
  try {
    const rows = await api.listProjects();
    if (!rows.length) {
      list.innerHTML = "<div class='muted-hint'>No saved projects yet.</div>";
      return;
    }
    list.innerHTML = "";
    for (const r of rows) {
      const div = document.createElement("div");
      div.className = "project-row-item";
      div.innerHTML = `
        <div>
          <div><strong>${escapeHtml(r.title)}</strong></div>
          <div class="muted-hint">${r.source_type.toUpperCase()} • ${r.highlight_count} highlights • ${r.clipped_count} cut</div>
        </div>
        <button class="btn btn-ghost btn-sm">Open</button>
      `;
      div.onclick = async () => {
        const full = await api.getProject(r.id);
        modal.classList.add("hidden");
        loadProjectIntoWorkspace(full);
        switchView(full.highlights.some((h) => h.clipped) ? "editor" : "preview");
      };
      list.appendChild(div);
    }
  } catch (err) {
    list.innerHTML = `<div class='muted-hint'>Error: ${err.message}</div>`;
  }
};

document.getElementById("btnSettingsModal").onclick = () => {
  document.getElementById("inputGeminiKey").value = state.geminiKey;
  document.getElementById("settingsModal").classList.remove("hidden");
};

document.getElementById("btnSaveSettings").onclick = () => {
  state.geminiKey = document.getElementById("inputGeminiKey").value.trim();
  localStorage.setItem("clipcutter_gemini_key", state.geminiKey);
  document.getElementById("settingsModal").classList.add("hidden");
  showToast("AI key settings saved locally.");
};

document.querySelectorAll("[data-close-modal]").forEach((b) => {
  b.onclick = () => document.getElementById(b.dataset.closeModal).classList.add("hidden");
});

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

updateNavAvailability();
