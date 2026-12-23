import { api } from "./api.js";

const PREVIEW_SIZES = {
  "9:16": [540, 960],
  "1:1": [640, 640],
  "4:5": [540, 675],
  "16:9": [960, 540],
};

export class ClipStudioEditor {
  constructor(callbacks) {
    this.callbacks = callbacks;
    this.canvas = document.getElementById("editorPreviewCanvas");
    this.ctx = this.canvas.getContext("2d");
    this.video = document.getElementById("editorHiddenVideo");
    this.overlayVideo = document.getElementById("editorOverlayVideo");
    this.tlCanvas = document.getElementById("proTimelineCanvas");
    this.tlCtx = this.tlCanvas ? this.tlCanvas.getContext("2d") : null;

    this.project = null;
    this.clip = null;
    this.edit = null;
    this.editorMode = "quick"; // 'quick' | 'pro'
    this.activeOverlayId = null;
    this.isDragging = false;
    this.dragOffset = { x: 0, y: 0 };
    this.overlayBoxes = [];

    // Pro Timeline state
    this.timelineZoom = 1.0;
    this.selectedPro = null; // { kind: 'seg'|'vov'|'aov'|'txt', id: string }
    this.tlDrag = null; // { kind, id, startX, origTime }
    this.tlHitBoxes = [];
    this.isPlaying = false;
    this.curTlTime = 0;
    this.lastRafTs = 0;
    this.triggeredAudioIds = new Set();
    this.activeSfxPlayers = new Map();
    this.assetLookup = new Map();
    this.imageCache = new Map();
    this.currentOverlayAssetId = null;

    this.rafId = null;
    this._bindControls();
    this._bindProTimelineControls();
    this._startRenderLoop();
  }

  setAssets(assetsList) {
    this.assetLookup.clear();
    for (const a of assetsList || []) {
      this.assetLookup.set(a.id, a);
      if (a.kind === "image" && !this.imageCache.has(a.id)) {
        const img = new Image();
        img.crossOrigin = "anonymous";
        img.src = a.url;
        this.imageCache.set(a.id, img);
      }
    }
  }

  setEditorMode(mode) {
    this.editorMode = mode === "pro" ? "pro" : "quick";
    document.querySelectorAll(".mode-pill").forEach((b) => {
      b.classList.toggle("active", b.dataset.editorMode === this.editorMode);
    });
    const dock = document.getElementById("proTimelineDock");
    if (dock) {
      dock.classList.toggle("hidden", this.editorMode !== "pro");
    }
    if (this.editorMode === "pro") {
      this._ensureSegmentsInitialized();
      this._drawProTimeline();
    }
  }

  loadClip(project, clip) {
    this.project = project;
    this.clip = clip;
    this.stopAllExtraAudio();
    this.selectedPro = null;
    this.currentOverlayAssetId = null;

    const saved = (project.edits && project.edits[clip.id]) || null;
    this.edit = saved
      ? JSON.parse(JSON.stringify(saved))
      : {
          aspect_ratio: "9:16",
          background_mode: "blur",
          background_color: "#000000",
          blur_strength: 24,
          bg_dim: 0.35,
          video_scale: 1.0,
          video_offset_x: 0.0,
          video_offset_y: 0.0,
          corner_radius: 18,
          trim_start: 0.0,
          trim_end: clip.duration || 30.0,
          mute_original: false,
          main_audio_volume: 1.0,
          text_overlays: [],
          segments: [],
          video_overlays: [],
          audio_overlays: [],
        };

    if (!this.edit.segments) this.edit.segments = [];
    if (!this.edit.video_overlays) this.edit.video_overlays = [];
    if (!this.edit.audio_overlays) this.edit.audio_overlays = [];
    if (this.edit.main_audio_volume == null) this.edit.main_audio_volume = 1.0;

    this.activeOverlayId = this.edit.text_overlays[0]?.id || null;
    document.getElementById("editorClipLabel").textContent = `Editing: ${clip.title}`;

    this.video.src = clip.clip_url;
    this.video.muted = !!this.edit.mute_original;
    this.video.volume = Math.min(1.0, Math.max(0.0, this.edit.main_audio_volume ?? 1.0));
    this.video.load();
    this.video.onloadedmetadata = () => {
      const dur = this.video.duration || clip.duration || 30;
      if (!this.edit.trim_end || this.edit.trim_end > dur) {
        this.edit.trim_end = Number(dur.toFixed(2));
      }
      if (!this.edit.segments.length && this.editorMode === "pro") {
        this._ensureSegmentsInitialized();
      }
      const tlDur = this.getTimelineDuration();
      const scrub = document.getElementById("editorScrubSlider");
      scrub.max = String(tlDur);
      scrub.value = "0";
      this.seekTimeline(0);
      this._syncInputsFromState();
      this._updateTimeReadout();
      this._drawProTimeline();
    };

    this._syncInputsFromState();
    this._renderLayerList();
    this._renderProInspector();
  }

  _ensureSegmentsInitialized() {
    if (!this.edit) return;
    if (!this.edit.segments || !this.edit.segments.length) {
      const dur = this.video.duration || this.clip?.duration || 30;
      const s = Math.max(0, this.edit.trim_start || 0);
      const e = Math.max(s + 0.5, Math.min(dur, this.edit.trim_end || dur));
      this.edit.segments = [
        {
          id: `seg_${Math.random().toString(36).slice(2, 7)}`,
          source_start: Number(s.toFixed(2)),
          source_end: Number(e.toFixed(2)),
        },
      ];
    }
  }

  getEffectiveSegments() {
    if (!this.edit) return [];
    if (this.edit.segments && this.edit.segments.length) {
      return this.edit.segments;
    }
    const dur = this.video.duration || this.clip?.duration || 30;
    const s = Math.max(0, this.edit.trim_start || 0);
    const e = Math.max(s + 0.5, Math.min(dur, this.edit.trim_end || dur));
    return [{ id: "seg_default", source_start: s, source_end: e }];
  }

  getTimelineDuration() {
    const segs = this.getEffectiveSegments();
    const sum = segs.reduce((acc, s) => acc + Math.max(0.1, s.source_end - s.source_start), 0);
    return Math.max(0.5, Number(sum.toFixed(3)));
  }

  sourceToTimeline(srcTime) {
    const segs = this.getEffectiveSegments();
    let acc = 0;
    for (const seg of segs) {
      const len = Math.max(0.1, seg.source_end - seg.source_start);
      if (!seg.asset_id && srcTime >= seg.source_start - 0.05 && srcTime <= seg.source_end + 0.05) {
        return acc + Math.max(0, Math.min(len, srcTime - seg.source_start));
      }
      acc += len;
    }
    return this.curTlTime || 0;
  }

  timelineToSource(tlTime) {
    const segs = this.getEffectiveSegments();
    let acc = 0;
    const clamped = Math.max(0, tlTime);
    for (let i = 0; i < segs.length; i++) {
      const seg = segs[i];
      const len = Math.max(0.1, seg.source_end - seg.source_start);
      if (clamped <= acc + len || i === segs.length - 1) {
        const local = Math.max(0, Math.min(len, clamped - acc));
        return { srcTime: seg.source_start + local, segStartTl: acc, segEndTl: acc + len, segIndex: i, seg };
      }
      acc += len;
    }
    return { srcTime: 0, segStartTl: 0, segEndTl: 1, segIndex: 0, seg: segs[0] };
  }

  seekTimeline(tlTime) {
    if (!this.edit) return;
    const maxD = this.getTimelineDuration();
    const t = Math.max(0, Math.min(maxD - 0.02, tlTime));
    this.curTlTime = t;
    const { srcTime, seg } = this.timelineToSource(t);
    if (seg && !seg.asset_id) {
      this.video.currentTime = srcTime;
    }
    this.triggeredAudioIds.clear();
    this._updateTimeReadout();
    this._drawProTimeline();
  }

  stopAllExtraAudio() {
    for (const aud of this.activeSfxPlayers.values()) {
      try {
        aud.pause();
      } catch (_) {}
    }
    this.activeSfxPlayers.clear();
    this.triggeredAudioIds.clear();
    if (this.overlayVideo) {
      try {
        this.overlayVideo.pause();
      } catch (_) {}
    }
  }

  insertAssetBetweenClips(asset, durationSec = null) {
    if (!this.edit || !asset || asset.kind === "audio") return;
    this.setEditorMode("pro");
    this._ensureSegmentsInitialized();
    const dur = Number(Math.max(0.5, Math.min(15.0, durationSec || asset.duration || 3.0)).toFixed(2));
    const insertedSeg = {
      id: `seg_${Math.random().toString(36).slice(2, 7)}`,
      asset_id: asset.id,
      source_start: 0.0,
      source_end: dur,
    };

    const tlTime = this.curTlTime;
    const { srcTime, segIndex, seg } = this.timelineToSource(tlTime);
    if (!seg) return;

    if (!seg.asset_id && srcTime - seg.source_start >= 0.35 && seg.source_end - srcTime >= 0.35) {
      const left = {
        id: seg.id,
        asset_id: null,
        source_start: Number(seg.source_start.toFixed(2)),
        source_end: Number(srcTime.toFixed(2)),
      };
      const right = {
        id: `seg_${Math.random().toString(36).slice(2, 7)}`,
        asset_id: null,
        source_start: Number(srcTime.toFixed(2)),
        source_end: Number(seg.source_end.toFixed(2)),
      };
      this.edit.segments.splice(segIndex, 1, left, insertedSeg, right);
    } else {
      const insertAt = tlTime > 0.2 ? segIndex + 1 : 0;
      this.edit.segments.splice(insertAt, 0, insertedSeg);
    }

    this.selectedPro = { kind: "seg", id: insertedSeg.id };
    this._syncInputsFromState();
    this._renderProInspector();
    this._drawProTimeline();
    this.callbacks.onToast(`Inserted "${asset.name}" (${dur}s) directly into Track V1!`);
  }

  addAssetToTimeline(asset, options = {}) {
    if (!this.edit || !asset) return;
    this.setEditorMode("pro");
    this._ensureSegmentsInitialized();
    const tlDur = this.getTimelineDuration();
    const curTl = this.curTlTime || 0;
    const tStart = Math.max(0, Math.min(Math.max(0, tlDur - 0.5), curTl));

    if (asset.kind === "audio") {
      const aov = {
        id: `aov_${Math.random().toString(36).slice(2, 8)}`,
        asset_id: asset.id,
        name: asset.name || "SFX",
        timeline_start: Number(tStart.toFixed(2)),
        source_start: 0.0,
        duration: Number(Math.min(asset.duration || 2.0, Math.max(0.5, tlDur - tStart)).toFixed(2)),
        volume: 1.0,
      };
      this.edit.audio_overlays.push(aov);
      this.selectedPro = { kind: "aov", id: aov.id };
      this.callbacks.onToast(`Added "${asset.name}" to Audio Track A2 @ ${aov.timeline_start}s`);
    } else {
      const vov = {
        id: `vov_${Math.random().toString(36).slice(2, 8)}`,
        asset_id: asset.id,
        name: asset.name || (asset.kind === "image" ? "Photo" : "Extra Video"),
        timeline_start: Number(tStart.toFixed(2)),
        source_start: 0.0,
        duration: Number(Math.min(asset.duration || 3.0, Math.max(0.8, tlDur - tStart)).toFixed(2)),
        mode: options.mode || "cutaway",
        pip_scale: 0.4,
        pip_x: 0.74,
        pip_y: 0.22,
        mute_audio: asset.kind === "image",
      };
      this.edit.video_overlays.push(vov);
      this.selectedPro = { kind: "vov", id: vov.id };
      this.callbacks.onToast(`Added "${asset.name}" (${vov.mode}) to Video Track V2 @ ${vov.timeline_start}s`);
    }
    this._renderProInspector();
    this._drawProTimeline();
  }

  _splitAtPlayhead() {
    if (!this.edit) return;
    this._ensureSegmentsInitialized();
    const { srcTime, segIndex, seg } = this.timelineToSource(this.curTlTime);
    if (!seg || seg.asset_id) {
      this.callbacks.onToast("Move playhead inside a main clip segment to split it.");
      return;
    }
    if (srcTime - seg.source_start < 0.35 || seg.source_end - srcTime < 0.35) {
      this.callbacks.onToast("Move playhead at least 0.35s inside a segment to split.");
      return;
    }
    const left = {
      id: seg.id,
      asset_id: null,
      source_start: Number(seg.source_start.toFixed(2)),
      source_end: Number(srcTime.toFixed(2)),
    };
    const right = {
      id: `seg_${Math.random().toString(36).slice(2, 7)}`,
      asset_id: null,
      source_start: Number(srcTime.toFixed(2)),
      source_end: Number(seg.source_end.toFixed(2)),
    };
    this.edit.segments.splice(segIndex, 1, left, right);
    this.selectedPro = { kind: "seg", id: right.id };
    this._renderProInspector();
    this._drawProTimeline();
    this.callbacks.onToast("Split clip at playhead! Select any middle section and click 'Cut Selected' to remove it.");
  }

  _deleteSelectedProItem() {
    if (!this.edit || !this.selectedPro) {
      this.callbacks.onToast("Click a segment or overlay block on the timeline first.");
      return;
    }
    const { kind, id } = this.selectedPro;
    if (kind === "seg") {
      if (this.edit.segments.length <= 1) {
        this.callbacks.onToast("Cannot delete the only remaining video segment.");
        return;
      }
      this.edit.segments = this.edit.segments.filter((s) => s.id !== id);
      this.selectedPro = null;
      this.seekTimeline(0);
      this.callbacks.onToast("Cut middle portion cleanly (ripple-deleted).");
    } else if (kind === "vov") {
      this.edit.video_overlays = this.edit.video_overlays.filter((v) => v.id !== id);
      this.selectedPro = null;
    } else if (kind === "aov") {
      this.edit.audio_overlays = this.edit.audio_overlays.filter((a) => a.id !== id);
      this.selectedPro = null;
    } else if (kind === "txt") {
      this.edit.text_overlays = this.edit.text_overlays.filter((t) => t.id !== id);
      if (this.activeOverlayId === id) {
        this.activeOverlayId = this.edit.text_overlays[0]?.id || null;
      }
      this.selectedPro = null;
      this._renderLayerList();
    }
    this._syncInputsFromState();
    this._renderProInspector();
    this._drawProTimeline();
  }

  _syncInputsFromState() {
    if (!this.edit) return;
    document.querySelectorAll("#aspectPresetGrid .preset-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.aspect === this.edit.aspect_ratio);
    });
    document.querySelectorAll("#bgModeGrid .preset-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.bg === this.edit.background_mode);
    });

    document.getElementById("blurControlsGroup").classList.toggle("hidden", this.edit.background_mode !== "blur");
    document.getElementById("colorBgGroup").classList.toggle("hidden", this.edit.background_mode !== "color");

    document.getElementById("rngBlurStrength").value = String(this.edit.blur_strength);
    document.getElementById("valBlurStrength").textContent = String(this.edit.blur_strength);

    const dimPct = Math.round((this.edit.bg_dim || 0) * 100);
    document.getElementById("rngBgDim").value = String(dimPct);
    document.getElementById("valBgDim").textContent = String(dimPct);

    document.getElementById("inpBgColor").value = this.edit.background_color || "#000000";

    document.getElementById("rngVideoScale").value = String(this.edit.video_scale);
    document.getElementById("valVideoScale").textContent = Number(this.edit.video_scale).toFixed(2);

    document.getElementById("rngPanX").value = String(this.edit.video_offset_x);
    document.getElementById("valPanX").textContent = String(Math.round(this.edit.video_offset_x * 100));

    document.getElementById("rngPanY").value = String(this.edit.video_offset_y);
    document.getElementById("valPanY").textContent = String(Math.round(this.edit.video_offset_y * 100));

    document.getElementById("rngCornerRadius").value = String(this.edit.corner_radius);
    document.getElementById("valCornerRadius").textContent = String(this.edit.corner_radius);

    document.getElementById("numTrimStart").value = String(this.edit.trim_start ?? 0);
    document.getElementById("numTrimEnd").value = String(this.edit.trim_end ?? 30);
    document.getElementById("chkEditorMute").checked = !!this.edit.mute_original;

    const volPct = Math.round((this.edit.main_audio_volume ?? 1.0) * 100);
    const rngVol = document.getElementById("rngMainVol");
    if (rngVol) {
      rngVol.value = String(volPct);
      document.getElementById("valMainVol").textContent = String(volPct);
    }

    const scrub = document.getElementById("editorScrubSlider");
    if (scrub) scrub.max = String(this.getTimelineDuration());

    this._syncActiveTextEditor();
  }

  _renderLayerList() {
    const list = document.getElementById("textLayerList");
    list.innerHTML = "";
    if (!this.edit) return;
    for (const ov of this.edit.text_overlays) {
      const div = document.createElement("div");
      div.className = `layer-pill ${ov.id === this.activeOverlayId ? "active" : ""}`;
      div.innerHTML = `<span>${(ov.text || "Empty text").slice(0, 26)}</span><span class="muted-hint">${ov.start_time.toFixed(1)}s</span>`;
      div.onclick = () => {
        this.activeOverlayId = ov.id;
        this._renderLayerList();
        this._syncActiveTextEditor();
      };
      list.appendChild(div);
    }
    this._syncActiveTextEditor();
  }

  _getActiveOverlay() {
    if (!this.edit) return null;
    return this.edit.text_overlays.find((o) => o.id === this.activeOverlayId) || null;
  }

  _syncActiveTextEditor() {
    const ov = this._getActiveOverlay();
    const box = document.getElementById("activeTextEditor");
    if (!ov) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    document.getElementById("txtOverlayContent").value = ov.text || "";
    document.getElementById("selOverlayFont").value = ov.font_family || "Impact";
    document.getElementById("rngFontSize").value = String(ov.font_size || 54);
    document.getElementById("valFontSize").textContent = String(ov.font_size || 54);
    document.getElementById("inpTextColor").value = ov.color || "#FFFFFF";
    document.getElementById("inpStrokeColor").value = ov.stroke_color || "#000000";
    document.getElementById("rngStrokeWidth").value = String(ov.stroke_width ?? 5);
    document.getElementById("valStrokeWidth").textContent = String(ov.stroke_width ?? 5);
    document.getElementById("chkTextBgEnabled").checked = !!ov.bg_enabled;
    document.getElementById("inpTextBgColor").value = ov.bg_color || "#000000";
    const opPct = Math.round((ov.bg_opacity ?? 0.55) * 100);
    document.getElementById("rngTextBgOpacity").value = String(opPct);
    document.getElementById("valTextBgOpacity").textContent = String(opPct);
    document.getElementById("numTextStart").value = String(ov.start_time ?? 0);
    document.getElementById("numTextEnd").value = String(ov.end_time ?? (this.edit.trim_end || 30));
  }

  _addOverlay(text = "WAIT FOR IT 😂", y = 0.16, bgColor = "#000000") {
    if (!this.edit) return;
    const id = `txt_${Math.random().toString(36).slice(2, 8)}`;
    const dur = this.getTimelineDuration();
    const ov = {
      id,
      text,
      x: 0.5,
      y,
      font_family: "Impact",
      font_size: 54,
      color: "#FFFFFF",
      stroke_color: "#000000",
      stroke_width: 5,
      bg_enabled: true,
      bg_color: bgColor,
      bg_opacity: 0.6,
      start_time: 0.0,
      end_time: Number(dur.toFixed(2)),
      align: "center",
    };
    this.edit.text_overlays.push(ov);
    this.activeOverlayId = id;
    this._renderLayerList();
    this._drawProTimeline();
  }

  _renderProInspector() {
    const bar = document.getElementById("proSelectedInspector");
    const titleEl = document.getElementById("proSelTitle");
    const ctrls = document.getElementById("proSelControls");
    if (!bar || !this.edit || !this.selectedPro) {
      if (bar) bar.classList.add("hidden");
      return;
    }

    const { kind, id } = this.selectedPro;
    ctrls.innerHTML = "";

    if (kind === "seg") {
      const seg = this.edit.segments.find((s) => s.id === id);
      if (!seg) return bar.classList.add("hidden");
      bar.classList.remove("hidden");
      titleEl.textContent = `Main Segment (${seg.source_start.toFixed(1)}s – ${seg.source_end.toFixed(1)}s)`;
      ctrls.innerHTML = `<span class="muted-hint">Duration: ${(seg.source_end - seg.source_start).toFixed(2)}s • Click 'Cut Selected' to remove this section</span>`;
      return;
    }

    if (kind === "vov") {
      const vov = this.edit.video_overlays.find((v) => v.id === id);
      if (!vov) return bar.classList.add("hidden");
      bar.classList.remove("hidden");
      titleEl.textContent = `V2 Video: ${vov.name}`;
      ctrls.innerHTML = `
        <label>Start(s) <input type="number" step="0.1" min="0" value="${vov.timeline_start}" id="proVovStart" style="width:62px"/></label>
        <label>Dur(s) <input type="number" step="0.1" min="0.2" value="${vov.duration}" id="proVovDur" style="width:62px"/></label>
        <select id="proVovMode">
          <option value="cutaway" ${vov.mode === "cutaway" ? "selected" : ""}>Full Cutaway</option>
          <option value="pip" ${vov.mode === "pip" ? "selected" : ""}>Picture-in-Pic</option>
        </select>
        <label><input type="checkbox" id="proVovMute" ${vov.mute_audio ? "checked" : ""}/> Mute V2 Audio</label>
      `;
      ctrls.querySelector("#proVovStart").oninput = (e) => {
        vov.timeline_start = Math.max(0, parseFloat(e.target.value) || 0);
        this._drawProTimeline();
      };
      ctrls.querySelector("#proVovDur").oninput = (e) => {
        vov.duration = Math.max(0.2, parseFloat(e.target.value) || 1);
        this._drawProTimeline();
      };
      ctrls.querySelector("#proVovMode").onchange = (e) => {
        vov.mode = e.target.value;
      };
      ctrls.querySelector("#proVovMute").onchange = (e) => {
        vov.mute_audio = e.target.checked;
      };
      return;
    }

    if (kind === "aov") {
      const aov = this.edit.audio_overlays.find((a) => a.id === id);
      if (!aov) return bar.classList.add("hidden");
      bar.classList.remove("hidden");
      titleEl.textContent = `A2 Audio: ${aov.name}`;
      ctrls.innerHTML = `
        <label>Start(s) <input type="number" step="0.1" min="0" value="${aov.timeline_start}" id="proAovStart" style="width:62px"/></label>
        <label>Dur(s) <input type="number" step="0.1" min="0.2" value="${aov.duration}" id="proAovDur" style="width:62px"/></label>
        <label>Vol <input type="range" min="0" max="200" value="${Math.round(aov.volume * 100)}" id="proAovVol" style="width:76px"/></label>
      `;
      ctrls.querySelector("#proAovStart").oninput = (e) => {
        aov.timeline_start = Math.max(0, parseFloat(e.target.value) || 0);
        this._drawProTimeline();
      };
      ctrls.querySelector("#proAovDur").oninput = (e) => {
        aov.duration = Math.max(0.2, parseFloat(e.target.value) || 0.5);
        this._drawProTimeline();
      };
      ctrls.querySelector("#proAovVol").oninput = (e) => {
        aov.volume = parseInt(e.target.value, 10) / 100;
      };
      return;
    }

    if (kind === "txt") {
      const txt = this.edit.text_overlays.find((t) => t.id === id);
      if (!txt) return bar.classList.add("hidden");
      bar.classList.remove("hidden");
      titleEl.textContent = `Text: "${txt.text.slice(0, 22)}"`;
      ctrls.innerHTML = `
        <label>From(s) <input type="number" step="0.1" min="0" value="${txt.start_time}" id="proTxtStart" style="width:62px"/></label>
        <label>Until(s) <input type="number" step="0.1" min="0.2" value="${txt.end_time ?? 10}" id="proTxtEnd" style="width:62px"/></label>
      `;
      ctrls.querySelector("#proTxtStart").oninput = (e) => {
        txt.start_time = Math.max(0, parseFloat(e.target.value) || 0);
        this._syncActiveTextEditor();
        this._drawProTimeline();
      };
      ctrls.querySelector("#proTxtEnd").oninput = (e) => {
        txt.end_time = Math.max(0.2, parseFloat(e.target.value) || 1);
        this._syncActiveTextEditor();
        this._drawProTimeline();
      };
    }
  }

  _bindProTimelineControls() {
    document.querySelectorAll(".mode-pill").forEach((btn) => {
      btn.onclick = () => this.setEditorMode(btn.dataset.editorMode);
    });

    const btnSplit = document.getElementById("btnProSplit");
    if (btnSplit) btnSplit.onclick = () => this._splitAtPlayhead();

    const btnDel = document.getElementById("btnProDeleteSelected");
    if (btnDel) btnDel.onclick = () => this._deleteSelectedProItem();

    const btnReset = document.getElementById("btnProResetSegments");
    if (btnReset) {
      btnReset.onclick = () => {
        if (!this.edit) return;
        this.edit.segments = [];
        this._ensureSegmentsInitialized();
        this.selectedPro = null;
        this.seekTimeline(0);
        this._renderProInspector();
        this._drawProTimeline();
        this.callbacks.onToast("Restored full unsplit clip.");
      };
    }

    const rngVol = document.getElementById("rngMainVol");
    if (rngVol) {
      rngVol.oninput = (e) => {
        if (!this.edit) return;
        const v = parseInt(e.target.value, 10) / 100;
        this.edit.main_audio_volume = v;
        this.video.volume = Math.min(1.0, Math.max(0.0, v));
        document.getElementById("valMainVol").textContent = e.target.value;
      };
    }

    const rngZoom = document.getElementById("rngTlZoom");
    if (rngZoom) {
      rngZoom.oninput = (e) => {
        this.timelineZoom = parseFloat(e.target.value) || 1.0;
        this._drawProTimeline();
      };
    }

    if (!this.tlCanvas) return;

    this.tlCanvas.addEventListener("mousedown", (ev) => {
      if (!this.edit) return;
      const r = this.tlCanvas.getBoundingClientRect();
      const x = ev.clientX - r.left;
      const y = ev.clientY - r.top;
      const labelW = 68;
      const trackW = Math.max(100, r.width - labelW - 12);
      const dur = this.getTimelineDuration();

      // Ruler click -> scrub playhead
      if (y <= 24 && x >= labelW) {
        const tlTime = ((x - labelW) / trackW) * dur;
        this.seekTimeline(tlTime);
        return;
      }

      const hit = [...this.tlHitBoxes].reverse().find(
        (b) => x >= b.x && x <= b.x + b.w && y >= b.y && y <= b.y + b.h
      );
      if (hit) {
        this.selectedPro = { kind: hit.kind, id: hit.id };
        if (hit.kind === "txt") {
          this.activeOverlayId = hit.id;
          this._renderLayerList();
        }
        this.tlDrag = {
          kind: hit.kind,
          id: hit.id,
          startX: x,
          origTime: hit.origStart,
          trackW,
          dur,
        };
        this._renderProInspector();
        this._drawProTimeline();
      } else if (x >= labelW) {
        const tlTime = ((x - labelW) / trackW) * dur;
        this.seekTimeline(tlTime);
      }
    });

    window.addEventListener("mousemove", (ev) => {
      if (!this.tlDrag || !this.edit) return;
      const { kind, id, startX, origTime, trackW, dur } = this.tlDrag;
      if (kind === "seg") return; // V1 segments stay ripple-contiguous
      const r = this.tlCanvas.getBoundingClientRect();
      const x = ev.clientX - r.left;
      const dt = ((x - startX) / trackW) * dur;
      const nextT = Math.max(0, Math.min(Math.max(0, dur - 0.2), origTime + dt));

      if (kind === "vov") {
        const item = this.edit.video_overlays.find((v) => v.id === id);
        if (item) item.timeline_start = Number(nextT.toFixed(2));
      } else if (kind === "aov") {
        const item = this.edit.audio_overlays.find((a) => a.id === id);
        if (item) item.timeline_start = Number(nextT.toFixed(2));
      } else if (kind === "txt") {
        const item = this.edit.text_overlays.find((t) => t.id === id);
        if (item) {
          const span = Math.max(0.5, (item.end_time ?? dur) - (item.start_time ?? 0));
          item.start_time = Number(nextT.toFixed(2));
          item.end_time = Number(Math.min(dur, nextT + span).toFixed(2));
        }
      }
      this._renderProInspector();
      this._drawProTimeline();
    });

    window.addEventListener("mouseup", () => {
      this.tlDrag = null;
    });
  }

  _drawProTimeline() {
    if (!this.tlCanvas || !this.tlCtx || this.editorMode !== "pro" || !this.edit) return;
    const scrollBox = document.getElementById("proTimelineScroll");
    const baseW = Math.max(520, (scrollBox?.clientWidth || 720) - 4);
    const w = Math.round(baseW * (this.timelineZoom || 1.0));
    const h = 172;
    const dpr = window.devicePixelRatio || 1;
    this.tlCanvas.style.width = `${w}px`;
    this.tlCanvas.width = w * dpr;
    this.tlCanvas.height = h * dpr;

    const ctx = this.tlCtx;
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, h);

    const labelW = 68;
    const trackW = Math.max(100, w - labelW - 12);
    const dur = this.getTimelineDuration();
    this.tlHitBoxes = [];

    const tracks = [
      { name: "V2 B-Roll", y: 26, h: 32, bg: "#141824" },
      { name: "V1 Clip", y: 62, h: 34, bg: "#161b26" },
      { name: "A1 Audio", y: 100, h: 30, bg: "#111821" },
      { name: "A2 SFX", y: 134, h: 32, bg: "#181520" },
    ];

    for (const tr of tracks) {
      ctx.fillStyle = tr.bg;
      ctx.fillRect(labelW, tr.y, trackW, tr.h);
      ctx.fillStyle = "#1b2232";
      ctx.fillRect(0, tr.y, labelW - 2, tr.h);
      ctx.fillStyle = "#9aa7bf";
      ctx.font = "600 10.5px Segoe UI, sans-serif";
      ctx.fillText(tr.name, 6, tr.y + tr.h / 2 + 4);
    }

    // Time Ruler
    ctx.fillStyle = "#0e121a";
    ctx.fillRect(labelW, 0, trackW, 24);
    ctx.fillStyle = "#76849e";
    ctx.font = "10px Consolas, monospace";
    const step = dur > 60 ? 10 : dur > 25 ? 5 : 2;
    for (let t = 0; t <= dur; t += step) {
      const tx = labelW + (t / dur) * trackW;
      ctx.fillRect(tx, 16, 1, 8);
      ctx.fillText(`${t.toFixed(0)}s`, tx + 3, 13);
    }

    // V2: Extra Video Overlays & Text Overlays
    for (const vov of this.edit.video_overlays || []) {
      const bx = labelW + (vov.timeline_start / dur) * trackW;
      const bw = Math.max(22, (vov.duration / dur) * trackW);
      const sel = this.selectedPro?.kind === "vov" && this.selectedPro.id === vov.id;
      ctx.fillStyle = sel ? "#8b5cf6" : "#6d28d9";
      ctx.fillRect(bx, 29, bw, 26);
      ctx.strokeStyle = sel ? "#fff" : "#a78bfa";
      ctx.strokeRect(bx, 29, bw, 26);
      ctx.fillStyle = "#fff";
      ctx.font = "600 10.5px Segoe UI, sans-serif";
      ctx.fillText(`🎬 ${vov.name}`.slice(0, 18), bx + 5, 46);
      this.tlHitBoxes.push({ kind: "vov", id: vov.id, x: bx, y: 29, w: bw, h: 26, origStart: vov.timeline_start });
    }
    for (const txt of this.edit.text_overlays || []) {
      const st = txt.start_time || 0;
      const en = Math.min(dur, txt.end_time ?? dur);
      const bx = labelW + (st / dur) * trackW;
      const bw = Math.max(18, ((en - st) / dur) * trackW);
      const sel = this.selectedPro?.kind === "txt" && this.selectedPro.id === txt.id;
      ctx.fillStyle = sel ? "rgba(14, 165, 233, 0.8)" : "rgba(14, 165, 233, 0.42)";
      ctx.fillRect(bx, 31, bw, 22);
      ctx.fillStyle = "#e0f2fe";
      ctx.font = "10px Segoe UI, sans-serif";
      ctx.fillText(`T: ${txt.text}`.slice(0, 16), bx + 4, 45);
      this.tlHitBoxes.push({ kind: "txt", id: txt.id, x: bx, y: 31, w: bw, h: 22, origStart: st });
    }

    // V1 & A1: Main Kept Segments & Inserted V1 Video/Photo Segments
    const segs = this.getEffectiveSegments();
    let acc = 0;
    segs.forEach((seg, idx) => {
      const len = Math.max(0.1, seg.source_end - seg.source_start);
      const bx = labelW + (acc / dur) * trackW;
      const bw = Math.max(16, (len / dur) * trackW);
      const sel = this.selectedPro?.kind === "seg" && this.selectedPro.id === seg.id;
      const ast = seg.asset_id ? this.assetLookup.get(seg.asset_id) : null;

      ctx.fillStyle = ast ? (sel ? "#38bdf8" : "#0284c7") : (sel ? "#fb7185" : "#e11d48");
      ctx.fillRect(bx + 1, 65, Math.max(4, bw - 2), 28);
      if (sel) {
        ctx.strokeStyle = "#fff";
        ctx.lineWidth = 1.5;
        ctx.strokeRect(bx + 1, 65, Math.max(4, bw - 2), 28);
      }
      ctx.fillStyle = "#fff";
      ctx.font = "600 10.5px Segoe UI, sans-serif";
      const segLabel = ast ? `${ast.kind === "image" ? "🖼️" : "🎞️"} ${ast.name.slice(0, 10)} (${len.toFixed(1)}s)` : `Clip ${idx + 1} (${len.toFixed(1)}s)`;
      ctx.fillText(segLabel, bx + 6, 83);

      // A1 synced bar
      const isSilent = this.edit.mute_original || (ast && ast.kind === "image");
      ctx.fillStyle = isSilent ? "#334155" : "#059669";
      ctx.fillRect(bx + 1, 104, Math.max(4, bw - 2), 22);
      ctx.fillStyle = "#d1fae5";
      ctx.font = "10px Segoe UI, sans-serif";
      ctx.fillText(isSilent ? "Silent" : "Audio", bx + 6, 118);

      this.tlHitBoxes.push({ kind: "seg", id: seg.id, x: bx, y: 65, w: bw, h: 28, origStart: acc });
      acc += len;
    });

    // A2: SFX / Noises
    for (const aov of this.edit.audio_overlays || []) {
      const bx = labelW + (aov.timeline_start / dur) * trackW;
      const bw = Math.max(20, (aov.duration / dur) * trackW);
      const sel = this.selectedPro?.kind === "aov" && this.selectedPro.id === aov.id;
      ctx.fillStyle = sel ? "#fbbf24" : "#d97706";
      ctx.fillRect(bx, 137, bw, 26);
      ctx.strokeStyle = sel ? "#fff" : "#fcd34d";
      ctx.strokeRect(bx, 137, bw, 26);
      ctx.fillStyle = "#111827";
      ctx.font = "700 10.5px Segoe UI, sans-serif";
      ctx.fillText(`🔊 ${aov.name}`.slice(0, 16), bx + 5, 154);
      this.tlHitBoxes.push({ kind: "aov", id: aov.id, x: bx, y: 137, w: bw, h: 26, origStart: aov.timeline_start });
    }

    // Playhead
    const px = labelW + Math.min(1, (this.curTlTime || 0) / dur) * trackW;
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(px, 0);
    ctx.lineTo(px, h);
    ctx.stroke();

    ctx.fillStyle = "#ff3b5c";
    ctx.beginPath();
    ctx.moveTo(px - 6, 0);
    ctx.lineTo(px + 6, 0);
    ctx.lineTo(px, 10);
    ctx.closePath();
    ctx.fill();
  }

  _bindControls() {
    // Inspector tabs
    document.querySelectorAll(".insp-tab").forEach((tab) => {
      tab.onclick = () => {
        document.querySelectorAll(".insp-tab").forEach((t) => t.classList.remove("active"));
        document.querySelectorAll(".insp-panel").forEach((p) => p.classList.remove("active"));
        tab.classList.add("active");
        document.getElementById(`insp-${tab.dataset.insp}`).classList.add("active");
      };
    });

    // Aspect ratio & BG mode
    document.querySelectorAll("#aspectPresetGrid .preset-btn").forEach((btn) => {
      btn.onclick = () => {
        if (!this.edit) return;
        this.edit.aspect_ratio = btn.dataset.aspect;
        this._syncInputsFromState();
      };
    });

    document.querySelectorAll("#bgModeGrid .preset-btn").forEach((btn) => {
      btn.onclick = () => {
        if (!this.edit) return;
        this.edit.background_mode = btn.dataset.bg;
        this._syncInputsFromState();
      };
    });

    const bindRange = (id, labelId, prop, scale = 1, fixed = 0) => {
      document.getElementById(id).oninput = (e) => {
        if (!this.edit) return;
        const val = parseFloat(e.target.value) / scale;
        this.edit[prop] = val;
        document.getElementById(labelId).textContent = fixed ? val.toFixed(fixed) : String(Math.round(val * scale));
      };
    };
    bindRange("rngBlurStrength", "valBlurStrength", "blur_strength", 1, 0);
    bindRange("rngBgDim", "valBgDim", "bg_dim", 100, 0);
    bindRange("rngVideoScale", "valVideoScale", "video_scale", 1, 2);
    bindRange("rngPanX", "valPanX", "video_offset_x", 1, 0);
    bindRange("rngPanY", "valPanY", "video_offset_y", 1, 0);
    bindRange("rngCornerRadius", "valCornerRadius", "corner_radius", 1, 0);

    document.getElementById("rngPanX").addEventListener("input", (e) => {
      document.getElementById("valPanX").textContent = String(Math.round(parseFloat(e.target.value) * 100));
    });
    document.getElementById("rngPanY").addEventListener("input", (e) => {
      document.getElementById("valPanY").textContent = String(Math.round(parseFloat(e.target.value) * 100));
    });
    document.getElementById("inpBgColor").oninput = (e) => {
      if (this.edit) this.edit.background_color = e.target.value;
    };

    document.getElementById("btnResetFrame").onclick = () => {
      if (!this.edit) return;
      this.edit.video_scale = 1.0;
      this.edit.video_offset_x = 0.0;
      this.edit.video_offset_y = 0.0;
      this.edit.corner_radius = 18;
      this._syncInputsFromState();
    };

    // Text overlay actions
    document.getElementById("btnAddTextOverlay").onclick = () => this._addOverlay("NEW TEXT OVERLAY");
    document.querySelectorAll(".quick-text-presets .chip-btn").forEach((b) => {
      b.onclick = () => {
        if (b.dataset.preset === "hook") this._addOverlay("WATCH UNTIL THE END 🔥", 0.14, "#e11d48");
        else if (b.dataset.preset === "laugh") this._addOverlay("BRO LOST IT 😂💀", 0.82, "#000000");
        else this._addOverlay("HIDDEN DETAIL 👀", 0.16, "#6d28d9");
      };
    });

    const bindOv = (id, fn) => {
      document.getElementById(id).oninput = (e) => {
        const ov = this._getActiveOverlay();
        if (!ov) return;
        fn(ov, e.target);
        this._renderLayerList();
        this._drawProTimeline();
      };
    };
    bindOv("txtOverlayContent", (ov, el) => (ov.text = el.value));
    bindOv("selOverlayFont", (ov, el) => (ov.font_family = el.value));
    bindOv("rngFontSize", (ov, el) => {
      ov.font_size = parseInt(el.value, 10);
      document.getElementById("valFontSize").textContent = el.value;
    });
    bindOv("inpTextColor", (ov, el) => (ov.color = el.value));
    bindOv("inpStrokeColor", (ov, el) => (ov.stroke_color = el.value));
    bindOv("rngStrokeWidth", (ov, el) => {
      ov.stroke_width = parseInt(el.value, 10);
      document.getElementById("valStrokeWidth").textContent = el.value;
    });
    bindOv("chkTextBgEnabled", (ov, el) => (ov.bg_enabled = el.checked));
    bindOv("inpTextBgColor", (ov, el) => (ov.bg_color = el.value));
    bindOv("rngTextBgOpacity", (ov, el) => {
      ov.bg_opacity = parseInt(el.value, 10) / 100;
      document.getElementById("valTextBgOpacity").textContent = el.value;
    });
    bindOv("numTextStart", (ov, el) => (ov.start_time = Math.max(0, parseFloat(el.value) || 0)));
    bindOv("numTextEnd", (ov, el) => (ov.end_time = Math.max(0.2, parseFloat(el.value) || 1)));

    document.querySelectorAll("[data-snap-y]").forEach((b) => {
      b.onclick = () => {
        const ov = this._getActiveOverlay();
        if (!ov) return;
        ov.x = 0.5;
        ov.y = parseFloat(b.dataset.snapY);
      };
    });

    document.getElementById("btnDeleteTextLayer").onclick = () => {
      if (!this.edit || !this.activeOverlayId) return;
      this.edit.text_overlays = this.edit.text_overlays.filter((o) => o.id !== this.activeOverlayId);
      this.activeOverlayId = this.edit.text_overlays[0]?.id || null;
      this._renderLayerList();
      this._drawProTimeline();
    };

    // Trim & Transport
    const playBtn = document.getElementById("btnEditorPlayPause");
    playBtn.onclick = () => {
      if (!this.video.src) return;
      if (!this.isPlaying) {
        if (this.curTlTime >= this.getTimelineDuration() - 0.1) {
          this.seekTimeline(0);
        }
        this.isPlaying = true;
        this.lastRafTs = performance.now();
        this.triggeredAudioIds.clear();
        playBtn.textContent = "⏸ Pause";
        const { seg } = this.timelineToSource(this.curTlTime);
        if (seg && !seg.asset_id) {
          this.video.play().catch(() => {});
        }
      } else {
        this.isPlaying = false;
        this.video.pause();
        this.stopAllExtraAudio();
        playBtn.textContent = "▶ Play";
      }
    };

    document.getElementById("editorScrubSlider").oninput = (e) => {
      this.seekTimeline(parseFloat(e.target.value));
    };
    document.getElementById("chkEditorMute").onchange = (e) => {
      this.video.muted = e.target.checked;
      if (this.edit) this.edit.mute_original = e.target.checked;
      this._drawProTimeline();
    };

    document.getElementById("numTrimStart").oninput = (e) => {
      if (this.edit) this.edit.trim_start = Math.max(0, parseFloat(e.target.value) || 0);
    };
    document.getElementById("numTrimEnd").oninput = (e) => {
      if (this.edit) this.edit.trim_end = Math.max(0.5, parseFloat(e.target.value) || 1);
    };
    document.getElementById("btnSetTrimIn").onclick = () => {
      if (!this.edit) return;
      this.edit.trim_start = Number(this.video.currentTime.toFixed(2));
      this._syncInputsFromState();
    };
    document.getElementById("btnSetTrimOut").onclick = () => {
      if (!this.edit) return;
      this.edit.trim_end = Number(this.video.currentTime.toFixed(2));
      this._syncInputsFromState();
    };

    document.getElementById("btnSaveEditState").onclick = async () => {
      if (!this.project || !this.clip || !this.edit) return;
      await api.saveClipEdit(this.project.id, this.clip.id, this.edit);
      this.callbacks.onToast("Draft edits saved!");
    };

    document.getElementById("btnRenderExport").onclick = async () => {
      if (!this.project || !this.clip || !this.edit) return;
      const btn = document.getElementById("btnRenderExport");
      const status = document.getElementById("exportStatusText");
      btn.disabled = true;
      status.classList.remove("hidden");
      status.textContent = "Rendering with FFmpeg (cuts/layers/SFX/frame)...";
      try {
        const exp = await api.exportClip(this.project.id, this.clip.id, this.edit);
        this.callbacks.onExportComplete(exp);
      } catch (err) {
        this.callbacks.onToast(`Export error: ${err.message}`);
      } finally {
        btn.disabled = false;
        status.classList.add("hidden");
      }
    };

    // Canvas drag-and-drop for text overlays
    this.canvas.addEventListener("mousedown", (ev) => {
      if (!this.edit) return;
      const pos = this._canvasCoords(ev);
      const hit = [...this.overlayBoxes].reverse().find(
        (b) => pos.x >= b.x0 && pos.x <= b.x1 && pos.y >= b.y0 && pos.y <= b.y1
      );
      if (hit) {
        this.activeOverlayId = hit.id;
        this.isDragging = true;
        const ov = this._getActiveOverlay();
        this.dragOffset = {
          x: pos.x - ov.x * this.canvas.width,
          y: pos.y - ov.y * this.canvas.height,
        };
        this._renderLayerList();
      }
    });

    window.addEventListener("mousemove", (ev) => {
      if (!this.isDragging || !this.edit) return;
      const ov = this._getActiveOverlay();
      if (!ov) return;
      const pos = this._canvasCoords(ev);
      ov.x = Math.max(0.05, Math.min(0.95, (pos.x - this.dragOffset.x) / this.canvas.width));
      ov.y = Math.max(0.05, Math.min(0.95, (pos.y - this.dragOffset.y) / this.canvas.height));
    });

    window.addEventListener("mouseup", () => {
      this.isDragging = false;
    });
  }

  _canvasCoords(ev) {
    const r = this.canvas.getBoundingClientRect();
    return {
      x: ((ev.clientX - r.left) / r.width) * this.canvas.width,
      y: ((ev.clientY - r.top) / r.height) * this.canvas.height,
    };
  }

  _updateTimeReadout() {
    const cur = this.curTlTime || 0;
    const dur = this.getTimelineDuration();
    document.getElementById("editorTimeReadout").textContent = `${cur.toFixed(1)}s / ${dur.toFixed(1)}s`;
    document.getElementById("editorScrubSlider").max = String(dur);
    document.getElementById("editorScrubSlider").value = String(cur);
  }

  _startRenderLoop() {
    const draw = (ts) => {
      this._renderFrame(ts);
      this.rafId = requestAnimationFrame(draw);
    };
    this.rafId = requestAnimationFrame(draw);
  }

  _syncExtraTracksAt(tlTime) {
    if (!this.edit || !this.isPlaying) return;

    // Trigger A2 SFX / Audio Overlays when playhead enters
    for (const aov of this.edit.audio_overlays || []) {
      const start = aov.timeline_start || 0;
      const end = start + (aov.duration || 1);
      if (tlTime >= start && tlTime <= start + 0.15 && !this.triggeredAudioIds.has(aov.id)) {
        const asset = this.assetLookup.get(aov.asset_id);
        if (asset) {
          this.triggeredAudioIds.add(aov.id);
          const aud = new Audio(asset.url);
          aud.currentTime = aov.source_start || 0;
          aud.volume = Math.max(0, Math.min(1, aov.volume ?? 1.0));
          aud.play().catch(() => {});
          this.activeSfxPlayers.set(aov.id, aud);
        }
      } else if (tlTime > end && this.activeSfxPlayers.has(aov.id)) {
        try {
          this.activeSfxPlayers.get(aov.id).pause();
        } catch (_) {}
        this.activeSfxPlayers.delete(aov.id);
      }
    }
  }

  _drawMediaFitted(media, mw, mh, cw, ch, mode = "fit") {
    const scale = mode === "cover" ? Math.max(cw / mw, ch / mh) : Math.min(cw / mw, ch / mh) * (this.edit.video_scale || 1.0);
    const dw = mw * scale;
    const dh = mh * scale;
    const dx = (cw - dw) / 2 + (mode === "fit" ? (this.edit.video_offset_x || 0) * cw : 0);
    const dy = (ch - dh) / 2 + (mode === "fit" ? (this.edit.video_offset_y || 0) * ch : 0);
    this.ctx.drawImage(media, dx, dy, dw, dh);
  }

  _renderFrame(rafTs = performance.now()) {
    if (!this.edit) return;
    const [cw, ch] = PREVIEW_SIZES[this.edit.aspect_ratio] || [540, 960];
    if (this.canvas.width !== cw || this.canvas.height !== ch) {
      this.canvas.width = cw;
      this.canvas.height = ch;
    }

    const ctx = this.ctx;
    ctx.clearRect(0, 0, cw, ch);

    const tlDur = this.getTimelineDuration();
    const dt = this.lastRafTs ? Math.min(0.1, (rafTs - this.lastRafTs) / 1000) : 0.016;
    this.lastRafTs = rafTs;

    let info = this.timelineToSource(this.curTlTime);
    if (this.isPlaying) {
      if (info.seg && !info.seg.asset_id) {
        if (this.video.paused) {
          this.video.currentTime = info.srcTime;
          this.video.play().catch(() => {});
        }
        const curSrc = this.video.currentTime || 0;
        const local = curSrc - info.seg.source_start;
        this.curTlTime = info.segStartTl + Math.max(0, local);
        if (curSrc >= info.seg.source_end - 0.04) {
          this.curTlTime = info.segEndTl + 0.01;
        }
      } else {
        if (!this.video.paused) this.video.pause();
        this.curTlTime += dt;
      }

      if (this.curTlTime >= tlDur) {
        this.curTlTime = 0;
        this.triggeredAudioIds.clear();
        info = this.timelineToSource(0);
        if (info.seg && !info.seg.asset_id) {
          this.video.currentTime = info.seg.source_start;
        }
      } else {
        info = this.timelineToSource(this.curTlTime);
      }

      this._syncExtraTracksAt(this.curTlTime);
      this._updateTimeReadout();
      if (this.editorMode === "pro") this._drawProTimeline();
    }

    const curTlTime = this.curTlTime;
    const activeSeg = info.seg;
    const segAsset = activeSeg?.asset_id ? this.assetLookup.get(activeSeg.asset_id) : null;

    // Resolve active V1 visual source (main clip OR inserted video OR inserted photo)
    let v1DrawSource = null;
    let v1W = this.video.videoWidth || 1280;
    let v1H = this.video.videoHeight || 720;

    if (segAsset && segAsset.kind === "image") {
      const img = this.imageCache.get(segAsset.id);
      if (img && img.complete && img.naturalWidth > 0) {
        v1DrawSource = img;
        v1W = img.naturalWidth;
        v1H = img.naturalHeight;
      }
    } else if (segAsset && segAsset.kind === "video" && this.overlayVideo) {
      if (this.currentOverlayAssetId !== segAsset.id) {
        this.currentOverlayAssetId = segAsset.id;
        this.overlayVideo.src = segAsset.url;
        this.overlayVideo.load();
      }
      if (this.overlayVideo.readyState >= 2) {
        if (Math.abs((this.overlayVideo.currentTime || 0) - info.srcTime) > 0.35) {
          this.overlayVideo.currentTime = info.srcTime;
        }
        if (this.isPlaying && this.overlayVideo.paused) {
          this.overlayVideo.muted = !!this.edit.mute_original;
          this.overlayVideo.play().catch(() => {});
        } else if (!this.isPlaying && !this.overlayVideo.paused) {
          this.overlayVideo.pause();
        }
        v1DrawSource = this.overlayVideo;
        v1W = this.overlayVideo.videoWidth || 1280;
        v1H = this.overlayVideo.videoHeight || 720;
      }
    } else if (this.video.readyState >= 2) {
      v1DrawSource = this.video;
    }

    // 1. Background Layer
    if (this.edit.background_mode === "blur" && v1DrawSource) {
      const coverScale = Math.max(cw / v1W, ch / v1H);
      const bw = v1W * coverScale;
      const bh = v1H * coverScale;
      ctx.save();
      ctx.filter = `blur(${Math.max(2, Math.round(this.edit.blur_strength * 0.55))}px)`;
      ctx.drawImage(v1DrawSource, (cw - bw) / 2, (ch - bh) / 2, bw, bh);
      ctx.restore();
      ctx.fillStyle = `rgba(0,0,0,${this.edit.bg_dim ?? 0.35})`;
      ctx.fillRect(0, 0, cw, ch);
    } else if (this.edit.background_mode === "color") {
      ctx.fillStyle = this.edit.background_color || "#000000";
      ctx.fillRect(0, 0, cw, ch);
    } else {
      ctx.fillStyle = "#000000";
      ctx.fillRect(0, 0, cw, ch);
    }

    // 2. Foreground V1 Layer (with scale, pan, rounded corners)
    if (v1DrawSource) {
      const fitScale = Math.min(cw / v1W, ch / v1H) * (this.edit.video_scale || 1.0);
      const fgW = v1W * fitScale;
      const fgH = v1H * fitScale;
      const fgX = (cw - fgW) / 2 + (this.edit.video_offset_x || 0) * cw;
      const fgY = (ch - fgH) / 2 + (this.edit.video_offset_y || 0) * ch;
      const rad = Math.min((this.edit.corner_radius || 0) * (cw / 1080), fgW / 2, fgH / 2);

      ctx.save();
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(fgX, fgY, fgW, fgH, rad);
      else ctx.rect(fgX, fgY, fgW, fgH);
      ctx.clip();
      ctx.drawImage(v1DrawSource, fgX, fgY, fgW, fgH);
      ctx.restore();
    }

    // 2b. V2 Extra Video / Photo Overlays (Cutaway or PiP)
    const activeVov = (this.edit.video_overlays || []).find(
      (v) => curTlTime >= v.timeline_start && curTlTime <= v.timeline_start + v.duration
    );
    if (activeVov) {
      const asset = this.assetLookup.get(activeVov.asset_id);
      if (asset && asset.kind === "image") {
        const img = this.imageCache.get(asset.id);
        if (img && img.complete && img.naturalWidth > 0) {
          if (activeVov.mode === "pip") {
            const pipW = cw * (activeVov.pip_scale || 0.4);
            const pipH = pipW * (img.naturalHeight / img.naturalWidth);
            const px = (activeVov.pip_x || 0.74) * cw - pipW / 2;
            const py = (activeVov.pip_y || 0.22) * ch - pipH / 2;
            ctx.drawImage(img, px, py, pipW, pipH);
          } else {
            this._drawMediaFitted(img, img.naturalWidth, img.naturalHeight, cw, ch, "cover");
          }
        }
      } else if (asset && asset.kind === "video" && this.overlayVideo) {
        if (this.currentOverlayAssetId !== asset.id) {
          this.currentOverlayAssetId = asset.id;
          this.overlayVideo.src = asset.url;
          this.overlayVideo.load();
        }
        const targetT = (activeVov.source_start || 0) + (curTlTime - activeVov.timeline_start);
        if (this.overlayVideo.readyState >= 2) {
          if (Math.abs((this.overlayVideo.currentTime || 0) - targetT) > 0.35) {
            this.overlayVideo.currentTime = targetT;
          }
          if (this.isPlaying && this.overlayVideo.paused) {
            this.overlayVideo.muted = !!activeVov.mute_audio;
            this.overlayVideo.play().catch(() => {});
          } else if (!this.isPlaying && !this.overlayVideo.paused) {
            this.overlayVideo.pause();
          }

          const ovw = this.overlayVideo.videoWidth || 1280;
          const ovh = this.overlayVideo.videoHeight || 720;
          if (activeVov.mode === "pip") {
            const pipW = cw * (activeVov.pip_scale || 0.4);
            const pipH = pipW * (ovh / ovw);
            const px = (activeVov.pip_x || 0.74) * cw - pipW / 2;
            const py = (activeVov.pip_y || 0.22) * ch - pipH / 2;
            ctx.drawImage(this.overlayVideo, px, py, pipW, pipH);
          } else {
            this._drawMediaFitted(this.overlayVideo, ovw, ovh, cw, ch, "cover");
          }
        }
      }
    } else if (!segAsset && this.overlayVideo && !this.overlayVideo.paused) {
      this.overlayVideo.pause();
    }

    // 3. Timed Text Overlays
    this.overlayBoxes = [];
    const scaleFactor = cw / 1080;

    for (const ov of this.edit.text_overlays || []) {
      const endT = ov.end_time ?? 9999;
      if (curTlTime < (ov.start_time || 0) || curTlTime > endT) continue;
      if (!(ov.text || "").trim()) continue;

      const fontPx = Math.max(12, Math.round((ov.font_size || 54) * scaleFactor));
      ctx.font = `bold ${fontPx}px "${ov.font_family || "Impact"}", Impact, sans-serif`;
      ctx.textBaseline = "top";
      const maxW = cw * 0.86;
      const lines = this._wrapLines(ctx, ov.text, maxW);
      const lineGap = Math.max(4, Math.round(fontPx * 0.22));
      const widths = lines.map((l) => ctx.measureText(l).width);
      const blockW = Math.max(...widths, 20);
      const blockH = lines.length * fontPx + Math.max(0, lines.length - 1) * lineGap;

      const cx = (ov.x ?? 0.5) * cw;
      const cy = (ov.y ?? 0.16) * ch;
      const padX = Math.max(10, Math.round(fontPx * 0.45));
      const padY = Math.max(6, Math.round(fontPx * 0.28));
      const rx0 = cx - blockW / 2 - padX;
      const ry0 = cy - blockH / 2 - padY;
      const rw = blockW + padX * 2;
      const rh = blockH + padY * 2;

      if (ov.bg_enabled && (ov.bg_opacity ?? 0.55) > 0) {
        ctx.save();
        ctx.globalAlpha = ov.bg_opacity ?? 0.55;
        ctx.fillStyle = ov.bg_color || "#000000";
        ctx.beginPath();
        if (ctx.roundRect) ctx.roundRect(rx0, ry0, rw, rh, Math.max(6, fontPx * 0.32));
        else ctx.rect(rx0, ry0, rw, rh);
        ctx.fill();
        ctx.restore();
      }

      ctx.lineWidth = Math.max(0, (ov.stroke_width ?? 5) * scaleFactor * 1.4);
      ctx.strokeStyle = ov.stroke_color || "#000000";
      ctx.fillStyle = ov.color || "#FFFFFF";
      ctx.lineJoin = "round";

      let curY = cy - blockH / 2;
      for (let i = 0; i < lines.length; i++) {
        const lw = widths[i];
        const lx = cx - lw / 2;
        if (ctx.lineWidth > 0) ctx.strokeText(lines[i], lx, curY);
        ctx.fillText(lines[i], lx, curY);
        curY += fontPx + lineGap;
      }

      if (ov.id === this.activeOverlayId) {
        ctx.save();
        ctx.strokeStyle = "#a78bfa";
        ctx.setLineDash([5, 4]);
        ctx.lineWidth = 1.5;
        ctx.strokeRect(rx0 - 3, ry0 - 3, rw + 6, rh + 6);
        ctx.restore();
      }

      this.overlayBoxes.push({ id: ov.id, x0: rx0, y0: ry0, x1: rx0 + rw, y1: ry0 + rh });
    }
  }

  _wrapLines(ctx, text, maxW) {
    const out = [];
    for (const para of String(text).split("\n")) {
      const words = para.split(" ");
      let line = "";
      for (const w of words) {
        const test = line ? `${line} ${w}` : w;
        if (ctx.measureText(test).width <= maxW || !line) line = test;
        else {
          out.push(line);
          line = w;
        }
      }
      if (line || !out.length) out.push(line);
    }
    return out;
  }
}
