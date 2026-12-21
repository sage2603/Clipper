from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Optional

from config import CLIPS_DIR, TEMP_DIR, get_ffmpeg_exe
from models import ChatMessage, TranscriptSegment
from services.ffmpeg_service import cut_clip
from services.highlight_engine import parse_timestamp_from_comment


def extract_youtube_id(url: str) -> Optional[str]:
    patterns = [
        r"(?:v=|/v/|youtu\.be/|/live/|/shorts/|/embed/)([A-Za-z0-9_-]{11})",
    ]
    for pat in patterns:
        m = re.search(pat, url or "")
        if m:
            return m.group(1)
    return None


def detect_source_type(url: str) -> str:
    low = (url or "").lower()
    if "twitch.tv" in low:
        return "twitch"
    return "youtube"


def fetch_url_metadata_and_comments(url: str, max_comments: int = 250) -> tuple[dict, list[ChatMessage]]:
    """Fetch video metadata plus top YouTube comments (extracting any viewer timestamps)."""
    import yt_dlp

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": 15,
        "getcomments": True,
        "extractor_args": {
            "youtube": {
                "max_comments": [str(max_comments), "all", "100", "20"],
                "comment_sort": ["top"],
            }
        },
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False) or {}

    meta = {
        "id": info.get("id") or extract_youtube_id(url) or "",
        "title": info.get("title") or "Untitled Video",
        "channel": info.get("uploader") or info.get("channel") or "",
        "duration": float(info.get("duration") or 0.0),
        "upload_date": info.get("upload_date"),
        "thumbnail": info.get("thumbnail"),
        "description": info.get("description") or "",
        "was_live": bool(info.get("was_live") or info.get("is_live")),
    }

    comment_msgs: list[ChatMessage] = []
    for c in info.get("comments") or []:
        text = c.get("text") or ""
        author = c.get("author") or "commenter"
        timestamps = parse_timestamp_from_comment(text)
        for ts in timestamps:
            if meta["duration"] <= 0 or ts <= meta["duration"]:
                comment_msgs.append(
                    ChatMessage(
                        timestamp=ts,
                        author=author,
                        text=text,
                        source="youtube_comment",
                    )
                )

    return meta, comment_msgs


def fetch_youtube_live_chat(url: str, max_messages: int = 12000) -> list[ChatMessage]:
    """Fetch YouTube live chat replay messages with timestamps via chat-downloader, with yt-dlp live_chat fallback."""
    messages: list[ChatMessage] = []
    try:
        from chat_downloader import ChatDownloader

        chat = ChatDownloader().get_chat(
            url,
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
            author = (item.get("author") or {}).get("name") or "viewer"
            text = item.get("message") or ""
            if not text.strip():
                continue
            messages.append(
                ChatMessage(
                    timestamp=ts_f,
                    author=author,
                    text=text,
                    source="youtube_chat",
                )
            )
    except Exception:
        pass

    if messages:
        return messages

    # Fallback: yt-dlp live_chat JSON lines (works on Python 3.14 even if chat-downloader fails)
    try:
        import uuid
        import yt_dlp

        chat_stem = TEMP_DIR / f"livechat_{uuid.uuid4().hex[:8]}"
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "writesubtitles": True,
            "subtitleslangs": ["live_chat"],
            "outtmpl": str(chat_stem),
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])

        chat_files = list(TEMP_DIR.glob(f"{chat_stem.name}*.live_chat.json"))
        if chat_files:
            for line in chat_files[0].read_text(encoding="utf-8", errors="replace").splitlines():
                if len(messages) >= max_messages:
                    break
                try:
                    obj = json.loads(line)
                    action = (obj.get("replayChatItemAction") or {}).get("actions", [{}])[0]
                    renderer = (
                        ((action.get("addChatItemAction") or {}).get("item") or {}).get("liveChatTextMessageRenderer")
                    )
                    if not renderer:
                        continue
                    offset_ms = (obj.get("replayChatItemAction") or {}).get("videoOffsetTimeMsec")
                    if offset_ms is None:
                        continue
                    ts_f = float(offset_ms) / 1000.0
                    if ts_f < 0:
                        continue
                    runs = (renderer.get("message") or {}).get("runs") or []
                    text = "".join(r.get("text", "") for r in runs if isinstance(r, dict)).strip()
                    author = ((renderer.get("authorName") or {}).get("simpleText")) or "viewer"
                    if text:
                        messages.append(
                            ChatMessage(timestamp=ts_f, author=author, text=text, source="youtube_chat")
                        )
                except Exception:
                    continue
            for f in chat_files:
                f.unlink(missing_ok=True)
    except Exception:
        pass
    return messages


def fetch_youtube_transcript(video_id: Optional[str], url: str) -> list[TranscriptSegment]:
    """Fetch timed transcript segments via youtube-transcript-api, with yt-dlp VTT fallback."""
    segments: list[TranscriptSegment] = []
    if video_id:
        try:
            from youtube_transcript_api import YouTubeTranscriptApi

            api = YouTubeTranscriptApi()
            fetched = api.fetch(video_id, languages=["en", "en-US", "en-GB"])
            for item in fetched:
                start = float(getattr(item, "start", item.get("start", 0.0) if isinstance(item, dict) else 0.0))
                dur = float(getattr(item, "duration", item.get("duration", 2.0) if isinstance(item, dict) else 2.0))
                text = getattr(item, "text", item.get("text", "") if isinstance(item, dict) else "")
                if text and text.strip():
                    segments.append(
                        TranscriptSegment(
                            start=round(start, 2),
                            end=round(start + max(0.5, dur), 2),
                            text=text.strip(),
                        )
                    )
            if segments:
                return segments
        except Exception:
            pass

    # Fallback: yt-dlp auto-subtitles (.vtt)
    try:
        import yt_dlp

        sub_stem = TEMP_DIR / f"sub_{video_id or 'vid'}"
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": ["en", "en-US"],
            "subtitlesformat": "vtt",
            "outtmpl": str(sub_stem),
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])

        vtt_files = list(TEMP_DIR.glob(f"{sub_stem.name}*.vtt"))
        if vtt_files:
            segments = parse_vtt_or_srt(vtt_files[0].read_text(encoding="utf-8", errors="replace"))
            for f in vtt_files:
                f.unlink(missing_ok=True)
    except Exception:
        pass
    return segments


def parse_vtt_or_srt(content: str) -> list[TranscriptSegment]:
    """Parse WebVTT or SRT subtitle text into TranscriptSegments."""
    segments: list[TranscriptSegment] = []
    time_re = re.compile(
        r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})"
    )

    def _to_sec(h: Optional[str], m: str, s: str, ms: str) -> float:
        return (int(h or 0) * 3600) + int(m) * 60 + int(s) + int(ms) / 1000.0

    lines = content.splitlines()
    i = 0
    while i < len(lines):
        m = time_re.search(lines[i])
        if not m:
            i += 1
            continue
        start = _to_sec(m.group(1), m.group(2), m.group(3), m.group(4))
        end = _to_sec(m.group(5), m.group(6), m.group(7), m.group(8))
        i += 1
        text_buf: list[str] = []
        while i < len(lines) and lines[i].strip():
            clean = re.sub(r"<[^>]+>", "", lines[i]).strip()
            if clean and not clean.isdigit():
                text_buf.append(clean)
            i += 1
        joined = " ".join(text_buf).strip()
        if joined:
            if not segments or segments[-1].text != joined:
                segments.append(TranscriptSegment(start=round(start, 2), end=round(max(start + 0.5, end), 2), text=joined))
    return segments


def transcribe_local_audio_with_gemini(video_path: str | Path, api_key: Optional[str]) -> list[TranscriptSegment]:
    """Optional Gemini multimodal audio transcription for uploaded videos lacking captions."""
    key = (api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if not key:
        return []
    tmp_mp3 = TEMP_DIR / f"gemini_audio_{Path(video_path).stem}.mp3"
    try:
        from services.ffmpeg_service import _run_ffmpeg

        _run_ffmpeg(
            [
                "-i",
                str(video_path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-b:a",
                "48k",
                str(tmp_mp3),
            ],
            timeout=180,
        )
        # Keep payload reasonable (<18MB)
        if tmp_mp3.stat().st_size > 18 * 1024 * 1024:
            return []

        from google import genai
        from google.genai import types

        client = genai.Client(api_key=key)
        audio_bytes = tmp_mp3.read_bytes()
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                types.Part.from_bytes(data=audio_bytes, mime_type="audio/mp3"),
                (
                    "Transcribe this audio with timestamps. Return strictly a JSON array of objects "
                    '[{"start": <float_sec>, "end": <float_sec>, "text": "..."}] covering key spoken lines and reactions.'
                ),
            ],
        )
        raw = (resp.text or "").strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.DOTALL)
        data = json.loads(raw)
        out: list[TranscriptSegment] = []
        for item in data:
            if isinstance(item, dict) and "text" in item:
                s = float(item.get("start", 0.0))
                e = float(item.get("end", s + 2.0))
                out.append(TranscriptSegment(start=round(s, 2), end=round(max(s + 0.5, e), 2), text=str(item["text"])))
        return out
    except Exception:
        return []
    finally:
        if tmp_mp3.exists():
            tmp_mp3.unlink(missing_ok=True)


def download_clip_section(
    url: str,
    start: float,
    end: float,
    out_path: str | Path,
) -> Path:
    """
    Download ONLY the approved [start, end] clip section from YouTube/Twitch via yt-dlp
    so cutting a 45s highlight from a 4-hour livestream takes seconds instead of hours.
    Falls back to downloading & locally cutting if section-range download fails on a stream.
    """
    import uuid
    import yt_dlp
    from yt_dlp.utils import download_range_func

    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    stem_path = out_p.with_suffix("")
    ffmpeg_exe = get_ffmpeg_exe()
    ffmpeg_dir = str(Path(ffmpeg_exe).parent)

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "format": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best",
        "merge_output_format": "mp4",
        "outtmpl": f"{stem_path}.%(ext)s",
        "ffmpeg_location": ffmpeg_dir,
        "download_ranges": download_range_func(None, [(max(0.0, start), max(start + 1.0, end))]),
        "force_keyframes_at_cuts": True,
        "overwrites": True,
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])

        produced = list(out_p.parent.glob(f"{stem_path.name}.*"))
        if not produced:
            raise RuntimeError("yt-dlp did not produce a clip file for the requested section.")

        actual = produced[0]
        if actual.resolve() != out_p.resolve():
            cut_clip(actual, 0.0, max(1.0, end - start), out_p)
            actual.unlink(missing_ok=True)
        return out_p
    except Exception:
        # Clean up any partial files from range attempt
        for partial in out_p.parent.glob(f"{stem_path.name}.*"):
            partial.unlink(missing_ok=True)

        # Fallback: download source to TEMP_DIR and cut cleanly with FFmpeg
        tmp_stem = TEMP_DIR / f"full_{uuid.uuid4().hex[:8]}"
        fallback_opts = {
            "quiet": True,
            "no_warnings": True,
            "format": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best",
            "merge_output_format": "mp4",
            "outtmpl": f"{tmp_stem}.%(ext)s",
            "ffmpeg_location": ffmpeg_dir,
            "overwrites": True,
        }
        with yt_dlp.YoutubeDL(fallback_opts) as ydl:
            ydl.download([url])

        downloaded = list(TEMP_DIR.glob(f"{tmp_stem.name}.*"))
        if not downloaded:
            raise RuntimeError("Failed to download video section or fallback stream.")
        src_tmp = downloaded[0]
        try:
            cut_clip(src_tmp, start, end, out_p)
        finally:
            src_tmp.unlink(missing_ok=True)
        return out_p
