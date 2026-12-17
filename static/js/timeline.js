import { fmtTime } from "./api.js";

export function drawSurgeTimeline(canvas, project, activeHighlightId, onSelectHighlightOrTime) {
  if (!canvas || !project) return;
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  const w = Math.max(320, Math.floor(rect.width));
  const h = 140;
  canvas.width = w * dpr;
  canvas.height = h * dpr;

  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);

  const bins = project.timeline || [];
  const dur = Math.max(project.duration || 1, bins.length ? bins[bins.length - 1].time + 5 : 60);
  const padB = 22;
  const plotH = h - padB - 10;

  // Background grid
  ctx.strokeStyle = "#1e2636";
  ctx.lineWidth = 1;
  for (let i = 1; i <= 3; i++) {
    const gy = 10 + (plotH * i) / 4;
    ctx.beginPath();
    ctx.moveTo(0, gy);
    ctx.lineTo(w, gy);
    ctx.stroke();
  }

  // Highlight region bands
  for (const hl of project.highlights || []) {
    const x0 = (hl.start / dur) * w;
    const x1 = (hl.end / dur) * w;
    const isActive = hl.id === activeHighlightId;
    ctx.fillStyle = isActive ? "rgba(255, 59, 92, 0.25)" : "rgba(255, 255, 255, 0.06)";
    ctx.fillRect(x0, 6, Math.max(4, x1 - x0), plotH + 4);
    if (isActive) {
      ctx.strokeStyle = "#ff3b5c";
      ctx.lineWidth = 1.5;
      ctx.strokeRect(x0, 6, Math.max(4, x1 - x0), plotH + 4);
    }
  }

  if (bins.length > 1) {
    const maxTwitch = Math.max(1, ...bins.map((b) => b.twitch_count || 0));
    const maxEmoji = Math.max(1, ...bins.map((b) => b.emoji_density || 0));

    // Twitch area curve (purple)
    if (bins.some((b) => b.twitch_count > 0)) {
      ctx.beginPath();
      ctx.moveTo(0, plotH + 10);
      for (const b of bins) {
        const x = (b.time / dur) * w;
        const y = plotH + 10 - (b.twitch_count / maxTwitch) * (plotH * 0.75);
        ctx.lineTo(x, y);
      }
      ctx.lineTo(w, plotH + 10);
      ctx.closePath();
      ctx.fillStyle = "rgba(139, 92, 246, 0.24)";
      ctx.fill();
    }

    // Emoji spikes (amber line)
    ctx.beginPath();
    bins.forEach((b, i) => {
      const x = (b.time / dur) * w;
      const y = plotH + 10 - (b.emoji_density / maxEmoji) * (plotH * 0.65);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = "rgba(245, 158, 11, 0.7)";
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Combined surge area & line (coral)
    ctx.beginPath();
    ctx.moveTo(0, plotH + 10);
    for (const b of bins) {
      const x = (b.time / dur) * w;
      const y = plotH + 10 - (b.combined_score / 100) * plotH;
      ctx.lineTo(x, y);
    }
    ctx.lineTo(w, plotH + 10);
    ctx.closePath();
    const grad = ctx.createLinearGradient(0, 10, 0, plotH + 10);
    grad.addColorStop(0, "rgba(255, 59, 92, 0.45)");
    grad.addColorStop(1, "rgba(255, 59, 92, 0.02)");
    ctx.fillStyle = grad;
    ctx.fill();

    ctx.beginPath();
    bins.forEach((b, i) => {
      const x = (b.time / dur) * w;
      const y = plotH + 10 - (b.combined_score / 100) * plotH;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = "#ff3b5c";
    ctx.lineWidth = 2;
    ctx.stroke();
  }

  // Peak pins
  for (const hl of project.highlights || []) {
    const px = (hl.peak_time / dur) * w;
    ctx.fillStyle = hl.id === activeHighlightId ? "#ffffff" : "#ff3b5c";
    ctx.beginPath();
    ctx.arc(px, 12, hl.id === activeHighlightId ? 5 : 3.5, 0, Math.PI * 2);
    ctx.fill();
  }

  // Bottom time axis
  ctx.fillStyle = "#76849e";
  ctx.font = "11px Consolas, monospace";
  const ticks = 6;
  for (let i = 0; i <= ticks; i++) {
    const t = (dur * i) / ticks;
    const tx = Math.min(w - 44, Math.max(4, (i / ticks) * w - 14));
    ctx.fillText(fmtTime(t), tx, h - 5);
  }

  canvas.onclick = (ev) => {
    const r = canvas.getBoundingClientRect();
    const clickTime = ((ev.clientX - r.left) / r.width) * dur;
    const hit = (project.highlights || []).find(
      (hl) => clickTime >= hl.start - 5 && clickTime <= hl.end + 5
    );
    if (hit) onSelectHighlightOrTime(hit.id, hit.start);
    else onSelectHighlightOrTime(null, clickTime);
  };
}

export function renderSourcePreviewPlayer(container, project, startSec, endSec) {
  if (!container || !project) return;
  const s = Math.max(0, Math.floor(startSec || 0));
  const e = Math.max(s + 2, Math.ceil(endSec || s + 30));

  if (project.source_type === "upload" && project.local_video_url) {
    let vid = container.querySelector("video");
    if (!vid) {
      container.innerHTML = "";
      vid = document.createElement("video");
      vid.controls = true;
      vid.src = project.local_video_url;
      container.appendChild(vid);
    }
    vid.ontimeupdate = () => {
      if (vid.currentTime >= e) {
        vid.pause();
      }
    };
    vid.currentTime = s;
    vid.play().catch(() => {});
    return;
  }

  if (project.source_type === "youtube" && project.video_id) {
    const embedUrl = `https://www.youtube.com/embed/${project.video_id}?start=${s}&end=${e}&autoplay=1&rel=0`;
    container.innerHTML = `<iframe src="${embedUrl}" allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen></iframe>`;
    return;
  }

  if (project.source_type === "twitch" && project.source_url) {
    const m = project.source_url.match(/videos\/(\d+)/);
    if (m) {
      const h = Math.floor(s / 3600);
      const min = Math.floor((s % 3600) / 60);
      const sec = s % 60;
      const parent = window.location.hostname || "localhost";
      const embedUrl = `https://player.twitch.tv/?video=v${m[1]}&parent=${parent}&time=${h}h${min}m${sec}s&autoplay=true`;
      container.innerHTML = `<iframe src="${embedUrl}" allowfullscreen></iframe>`;
      return;
    }
  }

  container.innerHTML = `<div class="player-placeholder">Timestamp ${fmtTime(s)} → ${fmtTime(e)} ready to approve &amp; cut.</div>`;
}
