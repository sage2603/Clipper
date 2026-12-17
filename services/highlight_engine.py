from __future__ import annotations

import json
import math
import os
import re
from typing import Iterable, Optional

import numpy as np

from config import MAX_CLIP_HARD_LIMIT_SEC
from models import (
    ChatMessage,
    HighlightCandidate,
    HighlightCategory,
    TimelineBin,
    TranscriptSegment,
)

LAUGH_EMOJIS = set("😂🤣💀☠️😭😹😆🤭😅")
HYPE_EMOJIS = set("🔥😱🤯👀😮😲🚨⚡👏💯👑💎🧠🕵️❗‼⁉")

LAUGH_WORDS_RE = re.compile(
    r"\b(kekw|lulw?|omegalul|icant|lmfao|lmao|rofl|ha(ha)+|jaja+|xd+|pepelaugh|bruh+|crying|deadass)\b",
    re.IGNORECASE,
)
DISCOVERY_WORDS_RE = re.compile(
    r"\b(hidden|secret|easter\s*egg|just\s+found|new\s+find|found\s+(this|it|a|out)|"
    r"look\s+(at|closely|behind)|did\s+you\s+see|spotted|glitch|bug|exploit|"
    r"secret\s+room|clue|lore|nobody\s+noticed|trick|method|broken|op|underrated|discovery)\b",
    re.IGNORECASE,
)
HYPE_WORDS_RE = re.compile(
    r"\b(clip\s*it|clip\s+that|no\s+way|ain'?t\s+no\s+way|what\s+the|wtf|insane|crazy|"
    r"clutch|poggers?|pogchamp|pog|holy+|unreal|goat|monkas|let'?s\s+go+|what\s+just\s+happened)\b",
    re.IGNORECASE,
)
TRANSCRIPT_FUNNY_RE = re.compile(
    r"(\[laughter\]|\[chuckle\]|haha+|wait\s+what|are\s+you\s+kidding|i\s+can'?t|"
    r"oh\s+my\s+god|what\s+is\s+that|no\s+way|bro\s+what|stop\s+it|you\s+lied|how\s+did)",
    re.IGNORECASE,
)
EXCITEMENT_PUNCT_RE = re.compile(r"([!?]{2,}|[A-Z]{5,}|(.)\2{3,})")


def analyze_message_signals(msg: ChatMessage) -> ChatMessage:
    """Populate emoji, laugh, hype, and discovery signal counts on a ChatMessage."""
    text = msg.text or ""
    laugh_emojis = sum(1 for ch in text if ch in LAUGH_EMOJIS)
    hype_emojis = sum(1 for ch in text if ch in HYPE_EMOJIS)
    laugh_words = len(LAUGH_WORDS_RE.findall(text))
    disc_words = len(DISCOVERY_WORDS_RE.findall(text))
    hype_words = len(HYPE_WORDS_RE.findall(text))
    punct_hits = 1 if EXCITEMENT_PUNCT_RE.search(text) else 0

    msg.emoji_count = laugh_emojis + hype_emojis
    msg.laugh_hits = laugh_emojis * 2 + laugh_words * 2
    msg.discovery_hits = disc_words * 3
    msg.hype_hits = hype_emojis + hype_words * 2 + punct_hits
    return msg


def parse_timestamp_from_comment(text: str) -> list[float]:
    """Extract YouTube comment timestamps like 12:34 or 1:02:45 into seconds."""
    matches = re.findall(r"(?<!\d)(\d{1,2}):(\d{2})(?::(\d{2}))?(?!\d)", text or "")
    results: list[float] = []
    for h_or_m, m_or_s, maybe_s in matches:
        try:
            if maybe_s:
                sec = int(h_or_m) * 3600 + int(m_or_s) * 60 + int(maybe_s)
            else:
                sec = int(h_or_m) * 60 + int(m_or_s)
            if 0 <= sec <= 86400:
                results.append(float(sec))
        except ValueError:
            continue
    return results


def _smooth_array(arr: np.ndarray, radius: int = 1) -> np.ndarray:
    if len(arr) == 0 or radius <= 0:
        return arr.copy()
    kernel = np.ones(2 * radius + 1, dtype=float)
    kernel /= kernel.sum()
    return np.convolve(arr, kernel, mode="same")


def _robust_z_scores(arr: np.ndarray) -> np.ndarray:
    if len(arr) == 0 or np.all(arr == 0):
        return np.zeros_like(arr, dtype=float)
    median = float(np.median(arr))
    mad = float(np.median(np.abs(arr - median)))
    std = float(np.std(arr))
    scale = max(mad * 1.4826, std * 0.65, 1e-6)
    z = (arr - median) / scale
    return np.clip(z, 0.0, None)


def _score_transcript_text(text: str) -> tuple[float, float, float, float]:
    """Return (total, funny, discovery, hype) scores for a transcript string."""
    if not text:
        return 0.0, 0.0, 0.0, 0.0
    funny = len(TRANSCRIPT_FUNNY_RE.findall(text)) * 2.5 + len(LAUGH_WORDS_RE.findall(text)) * 2.0
    discovery = len(DISCOVERY_WORDS_RE.findall(text)) * 3.0
    hype = len(HYPE_WORDS_RE.findall(text)) * 2.2
    punct = text.count("!") * 0.8 + text.count("?") * 0.6
    total = funny + discovery + hype + punct
    return total, funny, discovery, hype


def _format_timecode(sec: float) -> str:
    sec = max(0, int(round(sec)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _snap_clip_window(
    peak_time: float,
    duration: float,
    max_clip_duration: float,
    min_clip_duration: float,
    transcript: list[TranscriptSegment],
    combined_scores: np.ndarray,
    bin_size: float,
) -> tuple[float, float]:
    """Snap start/end around a peak to keep context setup + reaction payoff under max_clip_duration."""
    hard_max = min(float(max_clip_duration), MAX_CLIP_HARD_LIMIT_SEC)
    target_dur = min(hard_max, max(min_clip_duration, min(52.0, hard_max)))

    # Look around peak_time in combined_scores to find where the burst begins and ends
    peak_idx = min(len(combined_scores) - 1, max(0, int(peak_time / bin_size)))
    peak_val = float(combined_scores[peak_idx]) if len(combined_scores) else 0.0
    thresh = peak_val * 0.28

    burst_start_idx = peak_idx
    while burst_start_idx > 0 and (peak_idx - burst_start_idx) * bin_size < 22.0:
        if combined_scores[burst_start_idx - 1] >= thresh:
            burst_start_idx -= 1
        else:
            break

    burst_end_idx = peak_idx
    while burst_end_idx < len(combined_scores) - 1 and (burst_end_idx - peak_idx) * bin_size < 18.0:
        if combined_scores[burst_end_idx + 1] >= thresh:
            burst_end_idx += 1
        else:
            break

    # Lead-in for setup/context (12-18s before burst) and reaction tail (7-12s after burst)
    raw_start = max(0.0, burst_start_idx * bin_size - 14.0)
    raw_end = min(duration, (burst_end_idx + 1) * bin_size + 9.0)

    # Snap to clean transcript boundaries if nearby
    if transcript:
        best_start = raw_start
        best_start_dist = 5.5
        for seg in transcript:
            d = abs(seg.start - raw_start)
            if d < best_start_dist and seg.start <= peak_time - 4.0:
                best_start = max(0.0, seg.start - 0.35)
                best_start_dist = d
        raw_start = best_start

        best_end = raw_end
        best_end_dist = 5.5
        for seg in transcript:
            d = abs(seg.end - raw_end)
            if d < best_end_dist and seg.end >= peak_time + 3.0:
                best_end = min(duration, seg.end + 0.5)
                best_end_dist = d
        raw_end = best_end

    # Enforce duration limits without ever exceeding hard_max
    if raw_end - raw_start > hard_max:
        # Center biased slightly toward setup before peak (58% before, 42% after)
        raw_start = max(0.0, peak_time - hard_max * 0.58)
        raw_end = min(duration, raw_start + hard_max)
        if raw_end - raw_start < hard_max and duration >= hard_max:
            raw_start = max(0.0, raw_end - hard_max)

    if duration > min_clip_duration and (raw_end - raw_start) < min_clip_duration:
        needed = min_clip_duration - (raw_end - raw_start)
        raw_start = max(0.0, raw_start - needed * 0.6)
        raw_end = min(duration, raw_start + min(target_dur, min_clip_duration))
        if (raw_end - raw_start) < min_clip_duration:
            raw_start = max(0.0, raw_end - min_clip_duration)

    raw_start = round(max(0.0, raw_start), 2)
    raw_end = round(min(duration, raw_start + hard_max, raw_end), 2)
    if raw_end <= raw_start:
        raw_end = round(min(duration, raw_start + min(15.0, hard_max)), 2)
    return raw_start, raw_end


def _optional_gemini_refine(
    candidates: list[HighlightCandidate],
    title: str,
    api_key: Optional[str],
) -> list[HighlightCandidate]:
    """Use Gemini 2.5 Flash (when an API key is provided) to sharpen titles and editorial judgment."""
    key = (api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if not key or not candidates:
        return candidates
    try:
        from google import genai

        client = genai.Client(api_key=key)
        payload = [
            {
                "id": c.id,
                "time": f"{_format_timecode(c.start)}-{_format_timecode(c.end)}",
                "category": c.category,
                "transcript": c.transcript_excerpt[:350],
                "top_chat": c.sample_comments[:4],
                "score": c.score,
            }
            for c in candidates
        ]
        prompt = (
            f"You are a viral YouTube Shorts & Twitch clip editor reviewing candidate clips from '{title}'.\n"
            "For each clip id, write a short punchy viral hook title (max 7 words), confirm or refine category "
            "(one of: funny, new_find, hidden, hype), and a 1-sentence editor note why viewers will watch.\n"
            "Return strictly a JSON list of objects: [{\"id\": ..., \"title\": ..., \"category\": ..., \"reason\": ...}].\n"
            f"Candidates:\n{json.dumps(payload, ensure_ascii=False)}"
        )
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
        )
        raw = (resp.text or "").strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.DOTALL)
        updates = json.loads(raw)
        by_id = {item["id"]: item for item in updates if isinstance(item, dict) and "id" in item}
        for c in candidates:
            upd = by_id.get(c.id)
            if not upd:
                continue
            if upd.get("title"):
                c.title = str(upd["title"])[:80]
            if upd.get("category") in ("funny", "new_find", "hidden", "hype"):
                c.category = upd["category"]
            if upd.get("reason"):
                c.reason = f"AI Editor: {upd['reason']}"
    except Exception:
        # Never fail analysis if optional Gemini enhancement fails or quota is missing
        pass
    return candidates


def detect_highlights(
    duration: float,
    chat_messages: Iterable[ChatMessage],
    transcript: list[TranscriptSegment],
    audio_rms_bins: Optional[list[tuple[float, float]]] = None,
    *,
    video_title: str = "Stream",
    max_clip_duration: float = 58.0,
    min_clip_duration: float = 18.0,
    max_highlights: int = 8,
    twitch_offset_sec: float = 0.0,
    gemini_api_key: Optional[str] = None,
) -> tuple[list[TimelineBin], list[HighlightCandidate], dict]:
    """
    Fuse live chat surges, emoji/reaction density, Twitch chat alignment,
    transcript humor/discovery cues, and audio energy into ranked <=2min highlights.
    """
    messages = [analyze_message_signals(m.model_copy()) for m in chat_messages]

    # Infer duration if missing
    if duration <= 0:
        max_chat_t = max((m.timestamp for m in messages), default=0.0)
        max_tr_t = max((s.end for s in transcript), default=0.0)
        max_au_t = max((t for t, _ in (audio_rms_bins or [])), default=0.0)
        duration = max(max_chat_t, max_tr_t, max_au_t, 60.0)

    bin_size = 5.0
    num_bins = max(1, int(math.ceil(duration / bin_size)))

    yt_counts = np.zeros(num_bins, dtype=float)
    tw_counts = np.zeros(num_bins, dtype=float)
    laugh_arr = np.zeros(num_bins, dtype=float)
    disc_arr = np.zeros(num_bins, dtype=float)
    hype_arr = np.zeros(num_bins, dtype=float)
    emoji_arr = np.zeros(num_bins, dtype=float)

    binned_msgs: list[list[ChatMessage]] = [[] for _ in range(num_bins)]

    for m in messages:
        ts = m.timestamp + (twitch_offset_sec if m.source == "twitch_chat" else 0.0)
        if ts < 0 or ts > duration + bin_size:
            continue
        idx = min(num_bins - 1, max(0, int(ts / bin_size)))
        m_aligned = m.model_copy(update={"timestamp": ts})
        binned_msgs[idx].append(m_aligned)
        if m.source == "twitch_chat":
            tw_counts[idx] += 1.0
        else:
            # Timestamped YouTube comments carry strong deliberate highlight signal!
            weight = 2.5 if m.source == "youtube_comment" else 1.0
            yt_counts[idx] += weight
        laugh_arr[idx] += m.laugh_hits
        disc_arr[idx] += m.discovery_hits
        hype_arr[idx] += m.hype_hits
        emoji_arr[idx] += m.emoji_count

    total_chat_arr = yt_counts + tw_counts * 1.15
    smooth_chat = _smooth_array(total_chat_arr, radius=1)
    smooth_twitch = _smooth_array(tw_counts, radius=1)
    smooth_emoji = _smooth_array(emoji_arr + laugh_arr * 0.5, radius=1)

    chat_z = _robust_z_scores(smooth_chat)
    twitch_z = _robust_z_scores(smooth_twitch)
    emoji_z = _robust_z_scores(smooth_emoji)

    # Transcript signals per bin
    tr_total_arr = np.zeros(num_bins, dtype=float)
    tr_funny_arr = np.zeros(num_bins, dtype=float)
    tr_disc_arr = np.zeros(num_bins, dtype=float)
    tr_hype_arr = np.zeros(num_bins, dtype=float)

    for seg in transcript:
        tot, fun, dis, hyp = _score_transcript_text(seg.text)
        if tot <= 0:
            continue
        mid = max(0.0, min(duration - 0.01, (seg.start + seg.end) * 0.5))
        idx = min(num_bins - 1, max(0, int(mid / bin_size)))
        tr_total_arr[idx] += tot
        tr_funny_arr[idx] += fun
        tr_disc_arr[idx] += dis
        tr_hype_arr[idx] += hyp

    smooth_tr = _smooth_array(tr_total_arr, radius=1)
    tr_z = _robust_z_scores(smooth_tr)

    # Audio energy signals per bin
    au_arr = np.zeros(num_bins, dtype=float)
    if audio_rms_bins:
        au_counts = np.zeros(num_bins, dtype=float)
        for t, val in audio_rms_bins:
            if 0 <= t <= duration:
                idx = min(num_bins - 1, max(0, int(t / bin_size)))
                au_arr[idx] += val
                au_counts[idx] += 1.0
        nz = au_counts > 0
        au_arr[nz] /= au_counts[nz]
    au_z = _robust_z_scores(_smooth_array(au_arr, radius=1))

    has_chat = float(total_chat_arr.sum()) > 0
    has_twitch = float(tw_counts.sum()) > 0
    has_transcript = len(transcript) > 0
    has_audio = float(au_arr.sum()) > 0

    # Adaptive weights depending on available signals (livestream w/ chat vs regular video w/ transcript+audio)
    if has_chat and (has_transcript or has_audio):
        w_chat, w_emoji, w_tr, w_au, w_tw = 0.42, 0.24, 0.16, 0.10, 0.08
    elif has_chat:
        w_chat, w_emoji, w_tr, w_au, w_tw = 0.52, 0.34, 0.0, 0.0, 0.14
    elif has_transcript and has_audio:
        w_chat, w_emoji, w_tr, w_au, w_tw = 0.0, 0.0, 0.58, 0.42, 0.0
    elif has_transcript:
        w_chat, w_emoji, w_tr, w_au, w_tw = 0.0, 0.0, 1.0, 0.0, 0.0
    else:
        w_chat, w_emoji, w_tr, w_au, w_tw = 0.0, 0.0, 0.0, 1.0, 0.0

    combined_raw = (
        w_chat * chat_z
        + w_emoji * emoji_z
        + w_tr * tr_z
        + w_au * au_z
        + w_tw * (twitch_z if has_twitch else 0.0)
    )

    # Boost discovery/funny density bonuses explicitly
    combined_raw += 0.15 * _robust_z_scores(_smooth_array(disc_arr + tr_disc_arr, radius=1))
    combined_raw += 0.12 * _robust_z_scores(_smooth_array(laugh_arr + tr_funny_arr, radius=1))

    max_comb = float(combined_raw.max()) if len(combined_raw) else 0.0
    if max_comb > 0:
        combined_norm = np.clip((combined_raw / max_comb) * 100.0, 0.0, 100.0)
    else:
        combined_norm = np.zeros_like(combined_raw)

    # Build timeline bins (downsample cleanly if > 360 bins so UI remains super fast)
    timeline: list[TimelineBin] = []
    for i in range(num_bins):
        timeline.append(
            TimelineBin(
                time=round(i * bin_size, 2),
                chat_count=int(yt_counts[i]),
                twitch_count=int(tw_counts[i]),
                emoji_density=round(float(emoji_arr[i] + laugh_arr[i] * 0.5), 2),
                audio_energy=round(float(au_z[i]), 2),
                transcript_score=round(float(tr_z[i]), 2),
                combined_score=round(float(combined_norm[i]), 2),
            )
        )

    # Peak picking with non-maximum suppression (minimum separation = max(25s, max_clip_duration * 0.55))
    min_sep_sec = max(24.0, min(40.0, max_clip_duration * 0.55))
    min_sep_bins = max(2, int(min_sep_sec / bin_size))

    sorted_indices = np.argsort(-combined_norm)
    selected_peaks: list[int] = []
    for idx in sorted_indices:
        idx_int = int(idx)
        if combined_norm[idx_int] <= 4.0 and len(selected_peaks) > 0:
            break
        if any(abs(idx_int - p) < min_sep_bins for p in selected_peaks):
            continue
        selected_peaks.append(idx_int)
        if len(selected_peaks) >= max_highlights:
            break

    # Fallback: if the video had completely flat signals (e.g. silent test video with no transcript/chat),
    # evenly propose 1-3 evenly spaced candidate preview segments so the user can always preview & cut!
    if not selected_peaks and duration > 5.0:
        step = max(duration / 3.0, 20.0)
        t = min(duration * 0.2, 10.0)
        while t < duration - 5.0 and len(selected_peaks) < min(3, max_highlights):
            selected_peaks.append(min(num_bins - 1, int(t / bin_size)))
            t += step

    candidates: list[HighlightCandidate] = []
    baseline_rate = float(np.median(smooth_chat)) if has_chat else 0.0

    for rank, peak_idx in enumerate(selected_peaks, start=1):
        peak_time = peak_idx * bin_size + bin_size * 0.5
        start, end = _snap_clip_window(
            peak_time=peak_time,
            duration=duration,
            max_clip_duration=max_clip_duration,
            min_clip_duration=min(min_clip_duration, duration),
            transcript=transcript,
            combined_scores=combined_norm,
            bin_size=bin_size,
        )

        # Aggregate window signals
        w_start_idx = max(0, int(start / bin_size))
        w_end_idx = min(num_bins - 1, int(end / bin_size))

        win_msgs: list[ChatMessage] = []
        for bi in range(w_start_idx, w_end_idx + 1):
            win_msgs.extend(binned_msgs[bi])

        laugh_sum = float(laugh_arr[w_start_idx : w_end_idx + 1].sum() + tr_funny_arr[w_start_idx : w_end_idx + 1].sum())
        disc_sum = float(disc_arr[w_start_idx : w_end_idx + 1].sum() + tr_disc_arr[w_start_idx : w_end_idx + 1].sum())
        hype_sum = float(hype_arr[w_start_idx : w_end_idx + 1].sum() + tr_hype_arr[w_start_idx : w_end_idx + 1].sum())

        category: HighlightCategory = "hype"
        if disc_sum >= max(laugh_sum * 0.85, hype_sum * 0.9, 2.0):
            category = "hidden" if any(k in " ".join(m.text.lower() for m in win_msgs) for k in ("hidden", "secret", "easter", "behind", "glitch")) else "new_find"
        elif laugh_sum >= max(hype_sum * 0.75, 2.0):
            category = "funny"
        elif hype_sum > 0:
            category = "hype"
        elif tr_funny_arr[w_start_idx : w_end_idx + 1].sum() > 0:
            category = "funny"

        # Sample top expressive chat messages
        win_msgs_sorted = sorted(
            win_msgs,
            key=lambda m: (m.laugh_hits + m.discovery_hits + m.hype_hits + m.emoji_count + (2 if m.source == "youtube_comment" else 0)),
            reverse=True,
        )
        seen_texts: set[str] = set()
        sample_comments: list[str] = []
        for m in win_msgs_sorted:
            clean = m.text.strip()
            if not clean or clean.lower() in seen_texts:
                continue
            seen_texts.add(clean.lower())
            prefix = "[Twitch] " if m.source == "twitch_chat" else ("[Comment] " if m.source == "youtube_comment" else "")
            sample_comments.append(f"{prefix}{m.author}: {clean[:110]}")
            if len(sample_comments) >= 5:
                break

        # Transcript excerpt around peak
        win_segs = [s for s in transcript if s.end >= start and s.start <= end]
        transcript_excerpt = " ".join(s.text.strip() for s in win_segs[:8])[:360]

        # Build human-readable reason & viral title
        reasons: list[str] = []
        peak_chat = float(smooth_chat[peak_idx])
        if has_chat and peak_chat > 0:
            mult = (peak_chat / max(baseline_rate, 0.5)) if baseline_rate > 0 else peak_chat
            reasons.append(f"Chat surge ({mult:.1f}x baseline, {len(win_msgs)} msgs)")
        if emoji_arr[w_start_idx : w_end_idx + 1].sum() > 0 or laugh_sum >= 4:
            reasons.append("High 😂/reaction density")
        if has_twitch and tw_counts[w_start_idx : w_end_idx + 1].sum() > 0:
            reasons.append(f"Twitch chat synced ({int(tw_counts[w_start_idx : w_end_idx + 1].sum())} msgs)")
        if tr_total_arr[w_start_idx : w_end_idx + 1].sum() > 0:
            reasons.append("Strong transcript hook")
        if au_z[peak_idx] > 1.3:
            reasons.append("Audio excitement spike")
        if not reasons:
            reasons.append("Balanced pacing window")

        cat_titles = {
            "funny": "Hilarious Moment",
            "new_find": "Crazy New Find",
            "hidden": "Hidden Detail Spotted",
            "hype": "Insane Peak Reaction",
            "mixed": "Top Stream Highlight",
        }
        auto_title = f"{cat_titles[category]} @ {_format_timecode(peak_time)}"
        if transcript_excerpt:
            words = transcript_excerpt.split()
            snippet = " ".join(words[:7])
            if len(words) > 7:
                snippet += "..."
            auto_title = f"{cat_titles[category]}: \"{snippet}\""

        candidates.append(
            HighlightCandidate(
                id=f"hl_{rank}_{int(start)}",
                title=auto_title[:85],
                category=category,
                reason=" • ".join(reasons),
                start=start,
                end=end,
                duration=round(end - start, 2),
                peak_time=round(peak_time, 2),
                score=round(float(combined_norm[peak_idx]), 1),
                chat_surge_score=round(min(100.0, float(chat_z[peak_idx]) * 18.0), 1),
                emoji_score=round(min(100.0, float(emoji_z[peak_idx]) * 20.0), 1),
                transcript_score=round(min(100.0, float(tr_z[peak_idx]) * 22.0), 1),
                audio_score=round(min(100.0, float(au_z[peak_idx]) * 22.0), 1),
                twitch_boost=round(min(100.0, float(twitch_z[peak_idx]) * 20.0) if has_twitch else 0.0, 1),
                sample_comments=sample_comments,
                transcript_excerpt=transcript_excerpt,
            )
        )

    candidates = _optional_gemini_refine(candidates, video_title, gemini_api_key)

    stats = {
        "total_chat_messages": len(messages),
        "youtube_messages": sum(1 for m in messages if m.source in ("youtube_chat", "youtube_comment")),
        "twitch_messages": sum(1 for m in messages if m.source == "twitch_chat"),
        "transcript_segments": len(transcript),
        "has_audio_analysis": has_audio,
        "peak_combined_score": round(float(combined_norm.max()) if len(combined_norm) else 0.0, 1),
    }

    return timeline, candidates, stats
