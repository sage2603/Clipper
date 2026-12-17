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
    this.project = null;
    this.clip = null;
    this.edit = null;
    this.activeOverlayId = null;
    this.isDragging = false;
    this.dragOffset = { x: 0, y: 0 };
    this.overlayBoxes = [];
    this.rafId = null;

    this._bindControls();
    this._startRenderLoop();
  }

  loadClip(project, clip) {
    this.project = project;
    this.clip = clip;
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
          text_overlays: [],
        };

    this.activeOverlayId = this.edit.text_overlays[0]?.id || null;
    document.getElementById("editorClipLabel").textContent = `Editing: ${clip.title}`;

    this.video.src = clip.clip_url;
    this.video.muted = !!this.edit.mute_original;
    this.video.load();
    this.video.onloadedmetadata = () => {
      const dur = this.video.duration || clip.duration || 30;
      if (!this.edit.trim_end || this.edit.trim_end > dur) {
        this.edit.trim_end = Number(dur.toFixed(2));
      }
      const scrub = document.getElementById("editorScrubSlider");
      scrub.max = String(dur);
      scrub.value = String(this.edit.trim_start || 0);
      this.video.currentTime = this.edit.trim_start || 0;
      this._syncInputsFromState();
      this._updateTimeReadout();
    };

    this._syncInputsFromState();
    this._renderLayerList();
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
    const dur = this.video.duration || this.clip?.duration || 30;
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
    };

    // Trim & Transport
    const playBtn = document.getElementById("btnEditorPlayPause");
    playBtn.onclick = () => {
      if (!this.video.src) return;
      if (this.video.paused) {
        if (this.video.currentTime >= (this.edit?.trim_end || this.video.duration)) {
          this.video.currentTime = this.edit?.trim_start || 0;
        }
        this.video.play();
      } else {
        this.video.pause();
      }
    };
    this.video.onplay = () => (playBtn.textContent = "⏸ Pause");
    this.video.onpause = () => (playBtn.textContent = "▶ Play");

    document.getElementById("editorScrubSlider").oninput = (e) => {
      this.video.currentTime = parseFloat(e.target.value);
      this._updateTimeReadout();
    };
    document.getElementById("chkEditorMute").onchange = (e) => {
      this.video.muted = e.target.checked;
      if (this.edit) this.edit.mute_original = e.target.checked;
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
      status.textContent = "Rendering with FFmpeg (blur/frame/text)...";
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
    const cur = this.video.currentTime || 0;
    const dur = this.video.duration || this.clip?.duration || 0;
    document.getElementById("editorTimeReadout").textContent = `${cur.toFixed(1)}s / ${dur.toFixed(1)}s`;
    document.getElementById("editorScrubSlider").value = String(cur);
  }

  _startRenderLoop() {
    const draw = () => {
      this._renderFrame();
      this.rafId = requestAnimationFrame(draw);
    };
    this.rafId = requestAnimationFrame(draw);
  }

  _renderFrame() {
    if (!this.edit) return;
    const [cw, ch] = PREVIEW_SIZES[this.edit.aspect_ratio] || [540, 960];
    if (this.canvas.width !== cw || this.canvas.height !== ch) {
      this.canvas.width = cw;
      this.canvas.height = ch;
    }

    const ctx = this.ctx;
    ctx.clearRect(0, 0, cw, ch);

    if (!this.video.paused) {
      if (this.edit.trim_end && this.video.currentTime >= this.edit.trim_end) {
        this.video.currentTime = this.edit.trim_start || 0;
      }
      this._updateTimeReadout();
    }

    const vw = this.video.videoWidth || 1280;
    const vh = this.video.videoHeight || 720;

    // 1. Background Layer
    if (this.edit.background_mode === "blur" && this.video.readyState >= 2) {
      const coverScale = Math.max(cw / vw, ch / vh);
      const bw = vw * coverScale;
      const bh = vh * coverScale;
      ctx.save();
      ctx.filter = `blur(${Math.max(2, Math.round(this.edit.blur_strength * 0.55))}px)`;
      ctx.drawImage(this.video, (cw - bw) / 2, (ch - bh) / 2, bw, bh);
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

    // 2. Foreground Video Layer (with scale, pan, rounded corners)
    if (this.video.readyState >= 2) {
      const fitScale = Math.min(cw / vw, ch / vh) * (this.edit.video_scale || 1.0);
      const fgW = vw * fitScale;
      const fgH = vh * fitScale;
      const fgX = (cw - fgW) / 2 + (this.edit.video_offset_x || 0) * cw;
      const fgY = (ch - fgH) / 2 + (this.edit.video_offset_y || 0) * ch;
      const rad = Math.min((this.edit.corner_radius || 0) * (cw / 1080), fgW / 2, fgH / 2);

      ctx.save();
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(fgX, fgY, fgW, fgH, rad);
      else ctx.rect(fgX, fgY, fgW, fgH);
      ctx.clip();
      ctx.drawImage(this.video, fgX, fgY, fgW, fgH);
      ctx.restore();
    }

    // 3. Timed Text Overlays
    const nowT = this.video.currentTime || 0;
    this.overlayBoxes = [];
    const scaleFactor = cw / 1080;

    for (const ov of this.edit.text_overlays || []) {
      const endT = ov.end_time ?? 9999;
      if (nowT < (ov.start_time || 0) || nowT > endT) continue;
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
