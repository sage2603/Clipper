from __future__ import annotations

import re
from typing import Optional

import numpy as np

from models import ChatMessage, TwitchMatchCandidate


def extract_twitch_handles_from_text(text: str) -> list[str]:
    """Find twitch.tv/<username> handles mentioned in YouTube descriptions or links."""
    if not text:
        return []
    found = re.findall(r"twitch\.tv/([A-Za-z0-9_]{3,25})(?![A-Za-z0-9_])", text, flags=re.IGNORECASE)
    blocked = {"videos", "directory", "downloads", "jobs", "p", "clip", "clips"}
    out: list[str] = []
    for h in found:
        low = h.lower()
        if low not in blocked and low not in out:
            out.append(low)
    return out


def guess_twitch_channels(
    channel_name: str,
    description: str = "",
    hint: Optional[str] = None,
) -> list[str]:
    """Build an ordered list of plausible Twitch handles for a YouTube creator."""
    candidates: list[str] = []
    if hint:
        h = hint.strip().lstrip("@").lower()
        h = re.sub(r"^https?://(?:www\.)?twitch\.tv/", "", h).split("/")[0]
        if h:
            candidates.append(h)

    for h in extract_twitch_handles_from_text(description):
        if h not in candidates:
            candidates.append(h)

    if channel_name:
        cleaned = re.sub(
            r"\b(vods?|live|streams?|gaming|clips?|tv|yt|official|archives?|highlights?)\b",
            "",
            channel_name,
            flags=re.IGNORECASE,
        )
        for variant in (channel_name, cleaned):
            slug = re.sub(r"[^a-zA-Z0-9_]", "", variant).lower()
            if len(slug) >= 3 and slug not in candidates:
                candidates.append(slug)

    return candidates[:4]


def _title_similarity(a: str, b: str) -> float:
    words_a = set(re.findall(r"[a-z0-9]{2,}", (a or "").lower()))
    words_b = set(re.findall(r"[a-z0-9]{2,}", (b or "").lower()))
    if not words_a or not words_b:
        return 0.0
    inter = len(words_a & words_b)
    union = len(words_a | words_b)
    return inter / max(1, union)


def search_matching_twitch_vods(
    yt_title: str,
    yt_channel: str,
    yt_duration: float,
    yt_description: str = "",
    yt_upload_date: Optional[str] = None,
    twitch_hint: Optional[str] = None,
) -> list[TwitchMatchCandidate]:
    """Search Twitch VOD archives for a stream matching the given YouTube video."""
    channels = guess_twitch_channels(yt_channel, yt_description, twitch_hint)
    if not channels:
        return []

    import yt_dlp

    matches: list[TwitchMatchCandidate] = []
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "playlistend": 12,
        "socket_timeout": 10,
    }

    for ch in channels[:2]:
        archive_url = f"https://www.twitch.tv/{ch}/videos?filter=archives&sort=time"
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(archive_url, download=False)
        except Exception:
            continue

        entries = (info or {}).get("entries") or []
        for entry in entries:
            if not entry:
                continue
            vod_url = entry.get("url") or entry.get("webpage_url")
            vod_id = str(entry.get("id") or "")
            if not vod_url and vod_id:
                vod_url = f"https://www.twitch.tv/videos/{vod_id.lstrip('v')}"
            if not vod_url:
                continue

            tw_title = entry.get("title") or ""
            tw_dur = float(entry.get("duration") or 0.0)
            tw_date = entry.get("upload_date")

            title_sim = _title_similarity(yt_title, tw_title)
            dur_score = 0.0
            if yt_duration > 0 and tw_dur > 0:
                ratio = min(yt_duration, tw_dur) / max(yt_duration, tw_dur)
                dur_score = ratio * 0.45
            date_bonus = 0.15 if (yt_upload_date and tw_date and yt_upload_date == tw_date) else 0.0
            conf = round(min(0.99, title_sim * 0.55 + dur_score + date_bonus + 0.12), 2)

            suggested_offset = 0.0
            if tw_dur > yt_duration > 0 and (tw_dur - yt_duration) <= 1800:
                # Common case: Twitch VOD includes a 'Starting Soon' intro cut out of the YT upload
                suggested_offset = round(-(tw_dur - yt_duration), 1)

            matches.append(
                TwitchMatchCandidate(
                    vod_id=vod_id.lstrip("v"),
                    url=vod_url,
                    title=tw_title or f"Twitch VOD ({ch})",
                    channel=ch,
                    duration=tw_dur,
                    upload_date=tw_date,
                    match_confidence=conf,
                    suggested_offset_sec=suggested_offset,
                )
            )

    matches.sort(key=lambda m: m.match_confidence, reverse=True)
    return matches[:5]


def fetch_twitch_vod_chat(twitch_url: str, max_messages: int = 12000) -> list[ChatMessage]:
    """Download Twitch VOD chat messages with timestamps using chat-downloader."""
    messages: list[ChatMessage] = []
    try:
        from chat_downloader import ChatDownloader

        chat = ChatDownloader().get_chat(
            twitch_url,
            message_groups=["messages"],
            max_messages=max_messages,
            timeout=15,
        )
        for item in chat:
            ts = item.get("time_in_seconds")
            if ts is None:
                continue
            ts_f = float(ts)
            if ts_f < 0:
                continue
            author = (item.get("author") or {}).get("name") or "twitch_viewer"
            text = item.get("message") or ""
            if not text.strip():
                continue
            messages.append(
                ChatMessage(
                    timestamp=ts_f,
                    author=author,
                    text=text,
                    source="twitch_chat",
                )
            )
    except Exception:
        return messages
    return messages


def estimate_twitch_offset(
    yt_messages: list[ChatMessage],
    tw_messages: list[ChatMessage],
    duration: float,
    max_shift_sec: float = 900.0,
) -> float:
    """
    Estimate optimal timestamp shift (seconds added to Twitch timestamps)
    by cross-correlating YouTube and Twitch chat activity curves.
    """
    if len(yt_messages) < 25 or len(tw_messages) < 25 or duration <= 30:
        return 0.0

    bin_size = 5.0
    max_t = max(
        duration,
        max((m.timestamp for m in yt_messages), default=0.0),
        max((m.timestamp for m in tw_messages), default=0.0),
    )
    n = max(10, int(max_t / bin_size) + 1)

    yt_curve = np.zeros(n, dtype=float)
    tw_curve = np.zeros(n, dtype=float)

    for m in yt_messages:
        if 0 <= m.timestamp < max_t:
            yt_curve[min(n - 1, int(m.timestamp / bin_size))] += 1.0
    for m in tw_messages:
        if 0 <= m.timestamp < max_t:
            tw_curve[min(n - 1, int(m.timestamp / bin_size))] += 1.0

    if yt_curve.std() < 1e-6 or tw_curve.std() < 1e-6:
        return 0.0

    yt_norm = (yt_curve - yt_curve.mean()) / yt_curve.std()
    tw_norm = (tw_curve - tw_curve.mean()) / tw_curve.std()

    max_shift_bins = min(n // 2, int(max_shift_sec / bin_size))
    best_shift = 0
    best_corr = -1e9

    for shift in range(-max_shift_bins, max_shift_bins + 1):
        if shift >= 0:
            a = yt_norm[shift:]
            b = tw_norm[: n - shift]
        else:
            a = yt_norm[: n + shift]
            b = tw_norm[-shift:]
        if len(a) < 12:
            continue
        corr = float(np.dot(a, b)) / len(a)
        if corr > best_corr:
            best_corr = corr
            best_shift = shift

    return round(best_shift * bin_size, 1) if best_corr > 0.08 else 0.0
