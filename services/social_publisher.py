from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

import httpx

from config import SOCIAL_AUTH_FILE
from models import HighlightCandidate, ProjectRecord, PublishResult, SuggestCaptionResponse


def _load_auth() -> dict:
    if not SOCIAL_AUTH_FILE.exists():
        return {}
    try:
        return json.loads(SOCIAL_AUTH_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_auth(data: dict) -> None:
    SOCIAL_AUTH_FILE.parent.mkdir(parents=True, exist_ok=True)
    SOCIAL_AUTH_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def get_social_status() -> dict:
    """Return non-sensitive connection status for YouTube and Instagram."""
    data = _load_auth()
    yt = data.get("youtube") or {}
    ig = data.get("instagram") or {}
    return {
        "youtube": {
            "has_oauth_client": bool(yt.get("client_id") and yt.get("client_secret")),
            "connected": bool(yt.get("refresh_token") or yt.get("access_token")),
            "channel_title": yt.get("channel_title") or "",
            "channel_id": yt.get("channel_id") or "",
        },
        "instagram": {
            "connected": bool(ig.get("ig_user_id") and ig.get("access_token")),
            "username": ig.get("username") or "",
            "ig_user_id": ig.get("ig_user_id") or "",
            "public_base_url": ig.get("public_base_url") or "",
        },
    }


def save_youtube_oauth_client(client_id: str, client_secret: str) -> None:
    data = _load_auth()
    yt = data.get("youtube") or {}
    yt["client_id"] = client_id.strip()
    yt["client_secret"] = client_secret.strip()
    data["youtube"] = yt
    _save_auth(data)


def build_youtube_auth_url(redirect_uri: str) -> str:
    data = _load_auth()
    yt = data.get("youtube") or {}
    client_id = (yt.get("client_id") or "").strip()
    if not client_id:
        raise ValueError("Save your Google OAuth Client ID and Client Secret first.")
    state = secrets.token_urlsafe(24)
    yt["pending_state"] = state
    data["youtube"] = yt
    _save_auth(data)

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly",
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    return f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"


def complete_youtube_oauth(code: str, state: str, redirect_uri: str) -> dict:
    data = _load_auth()
    yt = data.get("youtube") or {}
    expected = yt.get("pending_state")
    if expected and state != expected:
        raise ValueError("OAuth state mismatch. Please retry connecting YouTube.")

    client_id = yt.get("client_id")
    client_secret = yt.get("client_secret")
    if not client_id or not client_secret:
        raise ValueError("YouTube OAuth client credentials are missing.")

    resp = httpx.post(
        "https://oauth2.googleapis.com/token",
        data={
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
        timeout=20.0,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Google token exchange failed: {resp.text}")

    tok = resp.json()
    yt["access_token"] = tok["access_token"]
    if tok.get("refresh_token"):
        yt["refresh_token"] = tok["refresh_token"]
    yt["expires_at"] = time.time() + float(tok.get("expires_in", 3600)) - 60.0
    yt.pop("pending_state", None)

    # Fetch connected channel info
    ch_resp = httpx.get(
        "https://www.googleapis.com/youtube/v3/channels",
        params={"part": "snippet", "mine": "true"},
        headers={"Authorization": f"Bearer {yt['access_token']}"},
        timeout=15.0,
    )
    if ch_resp.status_code == 200:
        items = ch_resp.json().get("items") or []
        if items:
            yt["channel_id"] = items[0].get("id", "")
            yt["channel_title"] = ((items[0].get("snippet") or {}).get("title")) or "YouTube Channel"

    data["youtube"] = yt
    _save_auth(data)
    return get_social_status()["youtube"]


def _get_valid_youtube_token() -> str:
    data = _load_auth()
    yt = data.get("youtube") or {}
    access_token = yt.get("access_token")
    refresh_token = yt.get("refresh_token")
    expires_at = float(yt.get("expires_at") or 0.0)

    if access_token and time.time() < expires_at:
        return access_token

    if not refresh_token or not yt.get("client_id") or not yt.get("client_secret"):
        raise RuntimeError("YouTube channel is not connected. Click 'Connect Channels' first.")

    resp = httpx.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": yt["client_id"],
            "client_secret": yt["client_secret"],
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=20.0,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Failed to refresh YouTube token: {resp.text}")
    tok = resp.json()
    yt["access_token"] = tok["access_token"]
    yt["expires_at"] = time.time() + float(tok.get("expires_in", 3600)) - 60.0
    data["youtube"] = yt
    _save_auth(data)
    return yt["access_token"]


def disconnect_channel(platform: str) -> dict:
    data = _load_auth()
    if platform == "youtube":
        yt = data.get("youtube") or {}
        for k in ("access_token", "refresh_token", "expires_at", "channel_title", "channel_id", "pending_state"):
            yt.pop(k, None)
        data["youtube"] = yt
    elif platform == "instagram":
        data.pop("instagram", None)
    _save_auth(data)
    return get_social_status()


def save_instagram_connection(
    ig_user_id: str,
    access_token: str,
    username: Optional[str] = None,
    public_base_url: Optional[str] = None,
) -> dict:
    data = _load_auth()
    ig_id = ig_user_id.strip()
    token = access_token.strip()
    resolved_user = (username or "").strip()

    if not resolved_user:
        try:
            r = httpx.get(
                f"https://graph.facebook.com/v21.0/{ig_id}",
                params={"fields": "username", "access_token": token},
                timeout=12.0,
            )
            if r.status_code == 200:
                resolved_user = r.json().get("username") or ""
        except Exception:
            pass

    data["instagram"] = {
        "ig_user_id": ig_id,
        "access_token": token,
        "username": resolved_user or f"IG:{ig_id}",
        "public_base_url": (public_base_url or "").strip().rstrip("/"),
    }
    _save_auth(data)
    return get_social_status()["instagram"]


def suggest_publish_metadata(
    project: ProjectRecord,
    hl: Optional[HighlightCandidate],
    platform: str = "youtube",
    gemini_api_key: Optional[str] = None,
) -> SuggestCaptionResponse:
    """Generate an editable viral title, description, and hashtags for the clip."""
    raw_title = (hl.title if hl else project.title) or "Epic Stream Moment"
    cat = hl.category if hl else "hype"
    cat_tags = {
        "funny": ["funny", "comedy", "laugh", "streamclips", "memes"],
        "new_find": ["newfind", "discovery", "gaming", "tips", "viral"],
        "hidden": ["hiddendetail", "easteregg", "secret", "gaming", "mindblown"],
        "hype": ["hype", "insane", "reaction", "clutch", "viral"],
        "mixed": ["highlights", "clips", "stream", "trending"],
    }.get(cat, ["highlights", "clips"])

    base_tags = (["shorts", "youtubeshorts"] if platform == "youtube" else ["reels", "instagramreels"]) + cat_tags
    if project.channel:
        slug = re.sub(r"[^a-zA-Z0-9]", "", project.channel).lower()
        if slug:
            base_tags.append(slug)

    # Optional Gemini enhancement
    key = (gemini_api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if key:
        try:
            from google import genai

            client = genai.Client(api_key=key)
            context = {
                "source_title": project.title,
                "creator": project.channel,
                "clip_title": raw_title,
                "category": cat,
                "reason": hl.reason if hl else "",
                "transcript": (hl.transcript_excerpt if hl else "")[:350],
                "top_chat": (hl.sample_comments if hl else [])[:4],
                "platform": platform,
            }
            prompt = (
                f"Write a punchy {platform} {'Short' if platform == 'youtube' else 'Reel'} title (max 70 chars), "
                "an engaging 2-3 line description with a hook and call-to-action, and 5-7 relevant hashtags (without #).\n"
                'Return strictly JSON: {"title": "...", "description": "...", "tags": ["tag1", ...]}.\n'
                f"Context: {json.dumps(context, ensure_ascii=False)}"
            )
            resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
            raw = (resp.text or "").strip()
            if raw.startswith("```"):
                raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.DOTALL)
            parsed = json.loads(raw)
            if parsed.get("description"):
                tags = [re.sub(r"^#", "", str(t).strip()) for t in (parsed.get("tags") or base_tags)[:8] if str(t).strip()]
                hashtags_str = " ".join(f"#{t}" for t in tags)
                desc = str(parsed["description"]).strip()
                if "#" not in desc and hashtags_str:
                    desc = f"{desc}\n\n{hashtags_str}"
                return SuggestCaptionResponse(
                    title=str(parsed.get("title") or raw_title)[:95],
                    description=desc,
                    tags=tags,
                )
        except Exception:
            pass

    # Deterministic local smart caption builder
    clean_title = raw_title[:85]
    if "#shorts" not in clean_title.lower() and platform == "youtube":
        yt_title = f"{clean_title[:82]} #shorts"
    else:
        yt_title = clean_title

    lines: list[str] = [clean_title]
    if project.channel:
        lines.append(f"Clip from {project.channel} — {project.title}")
    else:
        lines.append(f"Clip from {project.title}")

    if hl and hl.transcript_excerpt:
        lines.append(f'"{hl.transcript_excerpt[:140].strip()}..."')
    elif hl and hl.sample_comments:
        lines.append(f"Chat reaction: {hl.sample_comments[0][:100]}")

    lines.append("")
    lines.append("Drop a comment if you caught this moment! 👇")
    lines.append(" ".join(f"#{t}" for t in base_tags[:7]))

    return SuggestCaptionResponse(
        title=yt_title if platform == "youtube" else clean_title,
        description="\n".join(lines),
        tags=base_tags[:7],
    )


def upload_to_youtube(
    video_path: Path,
    title: str,
    description: str,
    tags: list[str],
    privacy_status: str = "private",
    made_for_kids: bool = False,
    contains_synthetic_media: bool = False,
) -> PublishResult:
    """Upload an exported MP4 to the connected YouTube channel via Data API v3 resumable upload."""
    token = _get_valid_youtube_token()
    file_size = video_path.stat().st_size

    snippet = {
        "title": (title or "ClipCutter Short")[:100],
        "description": description or "",
        "tags": [t.lstrip("#") for t in tags if t.strip()][:15],
        "categoryId": "24",  # Entertainment
    }
    status = {
        "privacyStatus": privacy_status,
        "selfDeclaredMadeForKids": bool(made_for_kids),
        "containsSyntheticMedia": bool(contains_synthetic_media),
    }

    init_resp = httpx.post(
        "https://www.googleapis.com/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(file_size),
            "X-Upload-Content-Type": "video/mp4",
        },
        json={"snippet": snippet, "status": status},
        timeout=30.0,
    )
    if init_resp.status_code not in (200, 201):
        return PublishResult(
            platform="youtube",
            ok=False,
            message=f"YouTube upload init failed ({init_resp.status_code}): {init_resp.text[:300]}",
        )

    upload_url = init_resp.headers.get("Location")
    if not upload_url:
        return PublishResult(platform="youtube", ok=False, message="YouTube did not return an upload URL.")

    video_bytes = video_path.read_bytes()
    up_resp = httpx.put(
        upload_url,
        headers={
            "Content-Length": str(file_size),
            "Content-Type": "video/mp4",
        },
        content=video_bytes,
        timeout=300.0,
    )
    if up_resp.status_code not in (200, 201):
        return PublishResult(
            platform="youtube",
            ok=False,
            message=f"YouTube video upload failed ({up_resp.status_code}): {up_resp.text[:300]}",
        )

    vid_id = up_resp.json().get("id")
    return PublishResult(
        platform="youtube",
        ok=True,
        post_id=vid_id,
        post_url=f"https://www.youtube.com/shorts/{vid_id}" if vid_id else None,
        message=f"Uploaded to YouTube ({privacy_status})!",
    )


def upload_to_instagram(
    export_filename: str,
    caption: str,
    public_video_url: Optional[str] = None,
) -> PublishResult:
    """Publish a Reel to the connected Instagram Business/Creator account via Graph API."""
    data = _load_auth()
    ig = data.get("instagram") or {}
    ig_user_id = ig.get("ig_user_id")
    token = ig.get("access_token")
    if not ig_user_id or not token:
        return PublishResult(
            platform="instagram",
            ok=False,
            message="Instagram account is not connected. Click 'Connect Channels' first.",
        )

    video_url = (public_video_url or "").strip()
    if not video_url:
        base = (ig.get("public_base_url") or "").strip().rstrip("/")
        if base:
            video_url = f"{base}/media/exports/{export_filename}"

    if not video_url.startswith("http"):
        return PublishResult(
            platform="instagram",
            ok=False,
            message=(
                "Instagram Graph API requires a public HTTPS video_url that Meta's servers can fetch. "
                "Set your Public Tunnel Base URL (e.g. ngrok/Cloudflare Tunnel) in Connect Channels or paste a direct video URL."
            ),
        )

    create_resp = httpx.post(
        f"https://graph.facebook.com/v21.0/{ig_user_id}/media",
        data={
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption or "",
            "access_token": token,
        },
        timeout=30.0,
    )
    if create_resp.status_code != 200:
        return PublishResult(
            platform="instagram",
            ok=False,
            message=f"Instagram container creation failed: {create_resp.text[:300]}",
        )

    creation_id = create_resp.json().get("id")
    if not creation_id:
        return PublishResult(platform="instagram", ok=False, message="Instagram did not return a container ID.")

    # Poll until Meta finishes processing the Reel
    for _ in range(25):
        st_resp = httpx.get(
            f"https://graph.facebook.com/v21.0/{creation_id}",
            params={"fields": "status_code", "access_token": token},
            timeout=15.0,
        )
        if st_resp.status_code == 200:
            code = st_resp.json().get("status_code")
            if code == "FINISHED":
                break
            if code == "ERROR":
                return PublishResult(platform="instagram", ok=False, message="Instagram failed processing the video.")
        time.sleep(2.0)

    pub_resp = httpx.post(
        f"https://graph.facebook.com/v21.0/{ig_user_id}/media_publish",
        data={"creation_id": creation_id, "access_token": token},
        timeout=30.0,
    )
    if pub_resp.status_code != 200:
        return PublishResult(
            platform="instagram",
            ok=False,
            message=f"Instagram publish failed: {pub_resp.text[:300]}",
        )

    media_id = pub_resp.json().get("id")
    return PublishResult(
        platform="instagram",
        ok=True,
        post_id=media_id,
        post_url=f"https://www.instagram.com/reel/{media_id}/" if media_id else None,
        message="Published Reel to Instagram!",
    )
