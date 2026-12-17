export const api = {
  async listProjects() {
    const r = await fetch("/api/projects");
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },

  async getProject(id) {
    const r = await fetch(`/api/projects/${id}`);
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },

  async deleteProject(id) {
    const r = await fetch(`/api/projects/${id}`, { method: "DELETE" });
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },

  async analyzeUrl(payload) {
    const r = await fetch("/api/analyze/url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!r.ok) {
      const err = await r.json().catch(() => ({ detail: r.statusText }));
      throw new Error(err.detail || "Failed to start URL analysis");
    }
    return r.json();
  },

  async analyzeUpload(formData) {
    const r = await fetch("/api/analyze/upload", {
      method: "POST",
      body: formData,
    });
    if (!r.ok) {
      const err = await r.json().catch(() => ({ detail: r.statusText }));
      throw new Error(err.detail || "Failed to upload video");
    }
    return r.json();
  },

  async syncTwitch(projectId, twitchUrl, offsetSec) {
    const r = await fetch(`/api/projects/${projectId}/twitch-sync`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ twitch_url: twitchUrl || null, offset_sec: offsetSec }),
    });
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },

  async rescore(projectId, maxClipDuration, maxHighlights = 8) {
    const q = new URLSearchParams({
      max_clip_duration: String(maxClipDuration),
      max_highlights: String(maxHighlights),
    });
    const r = await fetch(`/api/projects/${projectId}/rescore?${q}`, { method: "POST" });
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },

  async approveAndCut(projectId, highlightIds, customRanges = {}) {
    const r = await fetch(`/api/projects/${projectId}/approve-cut`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ highlight_ids: highlightIds, custom_ranges: customRanges }),
    });
    if (!r.ok) {
      const err = await r.json().catch(() => ({ detail: r.statusText }));
      throw new Error(err.detail || "Cutting failed");
    }
    return r.json();
  },

  async saveClipEdit(projectId, clipId, editSpec) {
    const r = await fetch(`/api/projects/${projectId}/clips/${clipId}/edit`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(editSpec),
    });
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },

  async exportClip(projectId, clipId, editSpec) {
    const r = await fetch(`/api/projects/${projectId}/clips/${clipId}/export`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(editSpec),
    });
    if (!r.ok) {
      const err = await r.json().catch(() => ({ detail: r.statusText }));
      throw new Error(err.detail || "Export render failed");
    }
    return r.json();
  },
};

export function fmtTime(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  return `${m}:${String(r).padStart(2, "0")}`;
}
