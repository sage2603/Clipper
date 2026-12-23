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
  builtinSfx: [],
  socialStatus: null,
  publishingExport: null,
  publishPlatform: "youtube",
};

const editor = new ClipStudioEditor({
  onToast: showToast,
  onExportComplete: (exp) => {
    if (!state.project) return;
    state.project.exports = [exp, ...(state.project.exports || [])];
    updateNavAvailability();
    renderEditorRails();
    showToast(`Export ready! Opening Step 4: Publish...`);
    openPublishStep(exp);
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
  const hasExports = hasProject && (state.project.exports || []).length > 0;
  document.getElementById("navPreviewBtn").disabled = !hasProject;
  document.getElementById("navEditorBtn").disabled = !hasProject;
  const pubNav = document.getElementById("navPublishBtn");
  if (pubNav) pubNav.disabled = !hasExports;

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
  ensureSfxAndAssetsSynced();
  renderEditorRails(clip.id);
  editor.loadClip(state.project, clip);
  switchView("editor");
}

async function ensureSfxAndAssetsSynced() {
  if (!state.builtinSfx.length) {
    try {
      state.builtinSfx = await api.listBuiltinSfx();
    } catch (_) {}
  }
  const allAssets = [...state.builtinSfx, ...(state.project?.assets || [])];
  editor.setAssets(allAssets);
  renderMediaBin();
}

function renderMediaBin() {
  const sfxBox = document.getElementById("builtinSfxList");
  const userBox = document.getElementById("userAssetsList");
  if (!sfxBox || !userBox) return;

  const renderAssetCard = (asset) => {
    const card = document.createElement("div");
    card.className = "asset-card";
    const icon = asset.kind === "audio" ? "🔊" : asset.kind === "image" ? "🖼️" : "🎬";
    card.innerHTML = `
      <div><strong>${icon} ${escapeHtml(asset.name)}</strong> <span class="muted-hint">${asset.duration.toFixed(1)}s</span></div>
      <div class="asset-card-actions">
        ${
          asset.kind === "audio"
            ? `<button type="button" class="chip-btn btn-prev-aud">▶ Play</button>
               <button type="button" class="chip-btn btn-add-sfx">+ Add to Track A2</button>`
            : `<button type="button" class="chip-btn btn-ins-between">+ Insert Between</button>
               <button type="button" class="chip-btn btn-add-cut">+ Cutaway V2</button>
               <button type="button" class="chip-btn btn-add-pip">+ PiP V2</button>`
        }
      </div>
    `;
    if (asset.kind === "audio") {
      card.querySelector(".btn-prev-aud").onclick = () => {
        new Audio(asset.url).play().catch(() => {});
      };
      card.querySelector(".btn-add-sfx").onclick = () => editor.addAssetToTimeline(asset);
    } else {
      card.querySelector(".btn-ins-between").onclick = () => editor.insertAssetBetweenClips(asset);
      card.querySelector(".btn-add-cut").onclick = () => editor.addAssetToTimeline(asset, { mode: "cutaway" });
      card.querySelector(".btn-add-pip").onclick = () => editor.addAssetToTimeline(asset, { mode: "pip" });
    }
    return card;
  };

  sfxBox.innerHTML = "";
  for (const sfx of state.builtinSfx) {
    sfxBox.appendChild(renderAssetCard(sfx));
  }

  userBox.innerHTML = "";
  const userAssets = state.project?.assets || [];
  if (!userAssets.length) {
    userBox.innerHTML = `<div class="muted-hint" style="margin-left:0">No custom files imported yet.</div>`;
  } else {
    for (const ast of userAssets) {
      userBox.appendChild(renderAssetCard(ast));
    }
  }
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
      <div class="export-btn-row">
        <a class="btn btn-primary btn-sm" href="${exp.url}" download="${exp.filename}">⬇ Download</a>
        <button type="button" class="btn btn-accent btn-sm btn-pub-exp">🚀 Publish</button>
      </div>
    `;
    row.querySelector(".btn-pub-exp").onclick = () => openPublishStep(exp);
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
    if (pill.dataset.view === "publish") {
      const exps = state.project?.exports || [];
      if (exps.length) openPublishStep(exps[0]);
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

// Left Rail Tabs & Pro Media Asset Upload
function switchRailTab(tabName) {
  document.querySelectorAll(".rail-tab").forEach((t) => {
    t.classList.toggle("active", t.dataset.railTab === tabName);
  });
  document.querySelectorAll(".rail-pane").forEach((p) => {
    p.classList.toggle("active", p.id === `rail-pane-${tabName}`);
  });
}

document.querySelectorAll(".rail-tab").forEach((tab) => {
  tab.onclick = () => switchRailTab(tab.dataset.railTab);
});

const btnProOpenMedia = document.getElementById("btnProOpenMediaBin");
if (btnProOpenMedia) {
  btnProOpenMedia.onclick = () => {
    switchRailTab("media");
    ensureSfxAndAssetsSynced();
  };
}

const inpAssetUpload = document.getElementById("inpAssetUpload");
document.getElementById("btnUploadAsset").onclick = () => inpAssetUpload.click();
inpAssetUpload.onchange = async () => {
  const f = inpAssetUpload.files?.[0];
  if (!f || !state.project) return;
  try {
    showToast(`Importing ${f.name}...`);
    const asset = await api.uploadProjectAsset(state.project.id, f);
    state.project.assets = [...(state.project.assets || []), asset];
    await ensureSfxAndAssetsSynced();
    if (asset.kind === "audio") {
      editor.addAssetToTimeline(asset);
    } else {
      editor.insertAssetBetweenClips(asset);
    }
  } catch (err) {
    showToast(`Import failed: ${err.message}`);
  } finally {
    inpAssetUpload.value = "";
  }
};

// Social Channel Connections & Publishing
async function refreshSocialStatus() {
  try {
    state.socialStatus = await api.getSocialStatus();
  } catch (_) {
    state.socialStatus = null;
  }
  const st = state.socialStatus || {};
  const yt = st.youtube || {};
  const ig = st.instagram || {};

  const ytBadge = document.getElementById("ytConnStatus");
  const igBadge = document.getElementById("igConnStatus");
  if (ytBadge) {
    ytBadge.textContent = yt.connected ? `Connected: ${yt.channel_title || "YouTube"}` : "Not connected";
    ytBadge.classList.toggle("connected", !!yt.connected);
    document.getElementById("btnDisconnectYouTube").classList.toggle("hidden", !yt.connected);
  }
  if (igBadge) {
    igBadge.textContent = ig.connected ? `Connected: @${ig.username || ig.ig_user_id}` : "Not connected";
    igBadge.classList.toggle("connected", !!ig.connected);
    document.getElementById("btnDisconnectInstagram").classList.toggle("hidden", !ig.connected);
  }
  const redirHint = document.getElementById("ytRedirectHint");
  if (redirHint) {
    redirHint.textContent = `${window.location.origin}/api/social/youtube/callback`;
  }
  updatePublishConnBanner();
}

function updatePublishConnBanner() {
  const banner = document.getElementById("pubConnBanner");
  if (!banner) return;
  const st = state.socialStatus || {};
  if (state.publishPlatform === "youtube") {
    const yt = st.youtube || {};
    banner.innerHTML = yt.connected
      ? `✅ Connected YouTube Channel: <strong>${escapeHtml(yt.channel_title || "YouTube")}</strong>`
      : `⚠️ No YouTube channel connected yet. Click <strong>Connect Channels</strong> to authorize your YouTube account.`;
  } else {
    const ig = st.instagram || {};
    banner.innerHTML = ig.connected
      ? `✅ Connected Instagram Account: <strong>@${escapeHtml(ig.username || ig.ig_user_id)}</strong>`
      : `⚠️ No Instagram account connected yet. Click <strong>Connect Channels</strong> to add your Instagram Graph credentials.`;
  }
}

document.getElementById("btnChannelsModal").onclick = async () => {
  await refreshSocialStatus();
  document.getElementById("channelsModal").classList.remove("hidden");
};

document.getElementById("btnOpenChannelsFromPub").onclick = async () => {
  await refreshSocialStatus();
  document.getElementById("channelsModal").classList.remove("hidden");
};

document.getElementById("btnConnectYouTube").onclick = async () => {
  const cid = document.getElementById("inpYtClientId").value.trim();
  const csec = document.getElementById("inpYtClientSecret").value.trim();
  try {
    if (cid && csec) {
      await api.saveYouTubeConfig(cid, csec);
    }
    const { auth_url } = await api.getYouTubeAuthUrl();
    window.open(auth_url, "yt_oauth", "width=540,height=680");
  } catch (err) {
    showToast(err.message);
  }
};

document.getElementById("btnDisconnectYouTube").onclick = async () => {
  await api.disconnectChannel("youtube");
  await refreshSocialStatus();
  showToast("YouTube channel disconnected.");
};

document.getElementById("btnConnectInstagram").onclick = async () => {
  const igId = document.getElementById("inpIgUserId").value.trim();
  const tok = document.getElementById("inpIgAccessToken").value.trim();
  const baseUrl = document.getElementById("inpIgPublicBase").value.trim();
  if (!igId || !tok) {
    showToast("Enter your Instagram User ID and Access Token.");
    return;
  }
  await api.connectInstagram({
    ig_user_id: igId,
    access_token: tok,
    public_base_url: baseUrl || null,
  });
  await refreshSocialStatus();
  showToast("Instagram account connected!");
};

document.getElementById("btnDisconnectInstagram").onclick = async () => {
  await api.disconnectChannel("instagram");
  await refreshSocialStatus();
  showToast("Instagram account disconnected.");
};

window.addEventListener("message", (ev) => {
  if (ev.data?.type === "social_connected") {
    refreshSocialStatus();
    showToast("YouTube channel connected successfully!");
  }
});

async function openPublishStep(exp) {
  if (!state.project) return;
  const exportsList = state.project.exports || [];
  if (!exportsList.length) {
    showToast("Export a clip first to reach Step 4: Publish.");
    return;
  }
  const target = exp || exportsList[0];
  state.publishingExport = target;

  const sel = document.getElementById("selPublishExport");
  sel.innerHTML = exportsList
    .map((e, i) => `<option value="${e.id}" ${e.id === target.id ? "selected" : ""}>Export #${i + 1} (${e.aspect_ratio} • ${e.background_mode} • ${Math.round(e.duration)}s)</option>`)
    .join("");

  _loadExportIntoStep4Preview(target);
  document.getElementById("pubResultBox").classList.add("hidden");
  await refreshSocialStatus();
  setPublishPlatform(state.publishPlatform || "youtube");
  switchView("publish");
  await runSuggestCaption();
}

function _loadExportIntoStep4Preview(exp) {
  if (!exp) return;
  state.publishingExport = exp;
  const vid = document.getElementById("publishPreviewVideo");
  if (vid) {
    vid.src = exp.url;
    vid.load();
  }
  const dl = document.getElementById("btnDownloadFinalExport");
  if (dl) {
    dl.href = exp.url;
    dl.setAttribute("download", exp.filename);
  }
  const meta = document.getElementById("publishExportMeta");
  if (meta) {
    meta.textContent = `${exp.aspect_ratio} • ${exp.background_mode} • ${Math.round(exp.duration)}s MP4`;
  }
}

document.getElementById("selPublishExport").onchange = async (e) => {
  const exp = (state.project?.exports || []).find((x) => x.id === e.target.value);
  if (exp) {
    _loadExportIntoStep4Preview(exp);
    await runSuggestCaption();
  }
};

document.getElementById("btnBackToEditor").onclick = () => {
  const vid = document.getElementById("publishPreviewVideo");
  if (vid) vid.pause();
  switchView("editor");
};

function setPublishPlatform(plat) {
  state.publishPlatform = plat;
  document.querySelectorAll("[data-pub-platform]").forEach((b) => {
    b.classList.toggle("active", b.dataset.pubPlatform === plat);
  });
  document.getElementById("pubPrivacyField").classList.toggle("hidden", plat !== "youtube");
  document.getElementById("pubIgUrlField").classList.toggle("hidden", plat !== "instagram");
  const compRow = document.getElementById("pubComplianceRow");
  if (compRow) compRow.classList.toggle("hidden", plat !== "youtube");
  const upBtn = document.getElementById("btnUploadSocialNow");
  if (upBtn) {
    upBtn.textContent = plat === "youtube" ? "🚀 Upload to YouTube Channel" : "📸 Upload to Instagram Page";
  }
  updatePublishConnBanner();
}

document.querySelectorAll("[data-pub-platform]").forEach((b) => {
  b.onclick = async () => {
    setPublishPlatform(b.dataset.pubPlatform);
    await runSuggestCaption();
  };
});

async function runSuggestCaption() {
  if (!state.project || !state.publishingExport) return;
  const btn = document.getElementById("btnSuggestCaption");
  btn.disabled = true;
  btn.textContent = "✨ Generating...";
  try {
    const sug = await api.suggestCaption(
      state.project.id,
      state.publishingExport.clip_id,
      state.publishPlatform,
      state.geminiKey || null
    );
    document.getElementById("inpPubTitle").value = sug.title || "";
    document.getElementById("txtPubDescription").value = sug.description || "";
    document.getElementById("inpPubTags").value = (sug.tags || []).join(", ");
  } catch (err) {
    showToast(`Suggestion failed: ${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "✨ Re-Suggest Caption & Description";
  }
}

document.getElementById("btnSuggestCaption").onclick = runSuggestCaption;

document.getElementById("btnUploadSocialNow").onclick = async () => {
  if (!state.project || !state.publishingExport) return;
  const btn = document.getElementById("btnUploadSocialNow");
  const resBox = document.getElementById("pubResultBox");
  btn.disabled = true;
  btn.textContent = "Uploading...";
  resBox.classList.add("hidden");
  try {
    const tags = document
      .getElementById("inpPubTags")
      .value.split(",")
      .map((s) => s.trim())
      .filter(Boolean);

    const res = await api.publishExport(state.project.id, state.publishingExport.id, {
      platform: state.publishPlatform,
      title: document.getElementById("inpPubTitle").value.trim(),
      description: document.getElementById("txtPubDescription").value.trim(),
      tags,
      privacy_status: document.getElementById("selPubPrivacy").value,
      made_for_kids: !!document.getElementById("chkPubMadeForKids")?.checked,
      contains_synthetic_media: !!document.getElementById("chkPubSyntheticMedia")?.checked,
      public_video_url: document.getElementById("inpPubIgVideoUrl").value.trim() || null,
    });

    resBox.classList.remove("hidden");
    resBox.classList.toggle("error", !res.ok);
    resBox.innerHTML = res.ok
      ? `✅ ${escapeHtml(res.message)} ${res.post_url ? `<a href="${res.post_url}" target="_blank" style="color:#fff;text-decoration:underline">View Post ↗</a>` : ""}`
      : `❌ ${escapeHtml(res.message)}`;
  } catch (err) {
    resBox.classList.remove("hidden");
    resBox.classList.add("error");
    resBox.textContent = `❌ ${err.message}`;
  } finally {
    btn.disabled = false;
    btn.textContent =
      state.publishPlatform === "youtube"
        ? "🚀 Upload to YouTube Channel"
        : "📸 Upload to Instagram Page";
  }
};

updateNavAvailability();
refreshSocialStatus();
