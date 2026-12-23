from __future__ import annotations

import json
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from config import (
    ASSETS_DIR,
    CLIPS_DIR,
    DATA_DIR,
    EXPORTS_DIR,
    MAX_CLIP_HARD_LIMIT_SEC,
    SFX_DIR,
    STATIC_DIR,
    UPLOADS_DIR,
)
from models import (
    AnalyzeUrlRequest,
    ApproveAndCutRequest,
    ChatMessage,
    ClipEditSpec,
    InstagramConnectRequest,
    MediaAsset,
    ProjectRecord,
    PublishExportRequest,
    PublishResult,
    RenderedExport,
    SuggestCaptionRequest,
    SuggestCaptionResponse,
    TextOverlay,
    TranscriptSegment,
    TwitchSyncRequest,
    YouTubeOAuthConfigRequest,
)
from services.ffmpeg_service import (
    cut_clip,
    ensure_builtin_sfx_pack,
    extract_audio_rms_bins,
    probe_video,
    render_edited_clip,
)
from services.social_publisher import (
    build_youtube_auth_url,
    complete_youtube_oauth,
    disconnect_channel,
    get_social_status,
    save_instagram_connection,
    save_youtube_oauth_client,
    suggest_publish_metadata,
    upload_to_instagram,
    upload_to_youtube,
)
from services.highlight_engine import detect_highlights
from services.media_intake import (
    detect_source_type,
    download_clip_section,
    extract_youtube_id,
    fetch_url_metadata_and_comments,
    fetch_youtube_live_chat,
    fetch_youtube_transcript,
    parse_vtt_or_srt,
    transcribe_local_audio_with_gemini,
)
from services.project_store import delete_project, list_projects, load_project, save_project
from services.twitch_matcher import (
    estimate_twitch_offset,
    fetch_twitch_vod_chat,
    search_matching_twitch_vods,
)

app = FastAPI(title="ClipCutter Pro Studio", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _no_cache_static(request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/media/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")
app.mount("/media/clips", StaticFiles(directory=str(CLIPS_DIR)), name="clips")
app.mount("/media/exports", StaticFiles(directory=str(EXPORTS_DIR)), name="exports")
app.mount("/media/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")


def _cache_path(project_id: str) -> Path:
    cache_dir = DATA_DIR / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{project_id}_signals.json"


def _save_signal_cache(
    project_id: str,
    chat_messages: list[ChatMessage],
    audio_rms_bins: list[tuple[float, float]],
) -> None:
    payload = {
        "chat_messages": [m.model_dump() for m in chat_messages],
        "audio_rms_bins": audio_rms_bins,
    }
    _cache_path(project_id).write_text(json.dumps(payload), encoding="utf-8")


def _load_signal_cache(project_id: str) -> tuple[list[ChatMessage], list[tuple[float, float]]]:
    p = _cache_path(project_id)
    if not p.exists():
        return [], []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        msgs = [ChatMessage.model_validate(m) for m in data.get("chat_messages", [])]
        bins = [(float(t), float(v)) for t, v in data.get("audio_rms_bins", [])]
        return msgs, bins
    except Exception:
        return [], []


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _update_progress(project: ProjectRecord, progress: int, message: str, status: Optional[str] = None) -> None:
    project.progress = progress
    project.status_message = message
    if status:
        project.status = status  # type: ignore[assignment]
    save_project(project)


def _run_url_analysis_job(project_id: str, req: AnalyzeUrlRequest) -> None:
    project = load_project(project_id)
    if not project:
        return
    try:
        _update_progress(project, 10, "Fetching video metadata & comments...", "analyzing")
        meta, yt_comments = fetch_url_metadata_and_comments(req.url)
        project.title = meta["title"]
        project.channel = meta["channel"]
        project.duration = meta["duration"]
        project.thumbnail_url = meta["thumbnail"]
        project.video_id = meta["id"] or project.video_id
        project.is_livestream = bool(meta["was_live"] or project.source_type == "twitch")
        save_project(project)

        all_chat: list[ChatMessage] = list(yt_comments)

        if project.source_type == "twitch":
            _update_progress(project, 35, "Downloading Twitch VOD chat messages...")
            tw_msgs = fetch_twitch_vod_chat(req.url)
            all_chat.extend(tw_msgs)
            project.twitch_url = req.url
        else:
            _update_progress(project, 30, "Pulling YouTube live chat replay...")
            yt_live = fetch_youtube_live_chat(req.url)
            all_chat.extend(yt_live)
            if yt_live:
                project.is_livestream = True

            # Cross-platform Twitch VOD matching for livestreams or when requested
            tw_url = (req.twitch_url or "").strip()
            if not tw_url and req.auto_search_twitch and (project.is_livestream or project.duration >= 1200):
                _update_progress(project, 48, "Searching Twitch for matching VOD chat...")
                matches = search_matching_twitch_vods(
                    yt_title=project.title,
                    yt_channel=project.channel,
                    yt_duration=project.duration,
                    yt_description=meta.get("description", ""),
                    yt_upload_date=meta.get("upload_date"),
                    twitch_hint=req.twitch_channel_hint,
                )
                project.twitch_matches = matches
                if matches and matches[0].match_confidence >= 0.45:
                    tw_url = matches[0].url
                    project.twitch_offset_sec = matches[0].suggested_offset_sec

            if tw_url:
                _update_progress(project, 58, "Downloading & aligning Twitch VOD chat...")
                tw_msgs = fetch_twitch_vod_chat(tw_url)
                if tw_msgs:
                    project.twitch_url = tw_url
                    if yt_live and project.twitch_offset_sec == 0.0:
                        project.twitch_offset_sec = estimate_twitch_offset(
                            yt_live, tw_msgs, project.duration
                        )
                    if project.twitch_matches:
                        project.twitch_matches[0].chat_message_count = len(tw_msgs)
                    all_chat.extend(tw_msgs)

        transcript: list[TranscriptSegment] = []
        if project.source_type == "youtube":
            _update_progress(project, 72, "Fetching transcript & captions...")
            transcript = fetch_youtube_transcript(project.video_id, req.url)
            project.transcript = transcript

        _update_progress(project, 88, "Scoring comment surges, emojis, & funny/hidden hooks...")
        timeline, highlights, stats = detect_highlights(
            duration=project.duration,
            chat_messages=all_chat,
            transcript=transcript,
            audio_rms_bins=[],
            video_title=project.title,
            max_clip_duration=min(req.max_clip_duration, MAX_CLIP_HARD_LIMIT_SEC),
            max_highlights=req.max_highlights,
            twitch_offset_sec=project.twitch_offset_sec,
            gemini_api_key=req.gemini_api_key,
        )

        _save_signal_cache(project.id, all_chat, [])
        project.timeline = timeline
        project.highlights = highlights
        project.stats = stats
        _update_progress(project, 100, "Ready for timestamp preview & approval", "ready")
    except Exception as exc:
        project.status = "error"
        project.status_message = f"Analysis error: {exc}"
        save_project(project)


def _run_upload_analysis_job(
    project_id: str,
    twitch_url: Optional[str],
    max_clip_duration: float,
    max_highlights: int,
    gemini_api_key: Optional[str],
) -> None:
    project = load_project(project_id)
    if not project or not project.local_video_path:
        return
    try:
        _update_progress(project, 15, "Probing uploaded video...", "analyzing")
        meta = probe_video(project.local_video_path)
        project.duration = float(meta["duration"])
        save_project(project)

        _update_progress(project, 40, "Analyzing audio energy & excitement peaks...")
        audio_bins = extract_audio_rms_bins(project.local_video_path, bin_sec=1.0)

        if not project.transcript and gemini_api_key:
            _update_progress(project, 58, "Transcribing uploaded video audio with Gemini...")
            project.transcript = transcribe_local_audio_with_gemini(project.local_video_path, gemini_api_key)

        all_chat: list[ChatMessage] = []
        if twitch_url and twitch_url.strip():
            _update_progress(project, 72, "Downloading Twitch VOD chat to match timestamps...")
            all_chat = fetch_twitch_vod_chat(twitch_url.strip())
            project.twitch_url = twitch_url.strip()

        _update_progress(project, 88, "Detecting best moments under duration target...")
        timeline, highlights, stats = detect_highlights(
            duration=project.duration,
            chat_messages=all_chat,
            transcript=project.transcript,
            audio_rms_bins=audio_bins,
            video_title=project.title,
            max_clip_duration=min(max_clip_duration, MAX_CLIP_HARD_LIMIT_SEC),
            max_highlights=max_highlights,
            twitch_offset_sec=project.twitch_offset_sec,
            gemini_api_key=gemini_api_key,
        )

        _save_signal_cache(project.id, all_chat, audio_bins)
        project.timeline = timeline
        project.highlights = highlights
        project.stats = stats
        _update_progress(project, 100, "Ready for timestamp preview & approval", "ready")
    except Exception as exc:
        project.status = "error"
        project.status_message = f"Upload analysis failed: {exc}"
        save_project(project)


@app.get("/")
def serve_index():
    return FileResponse(
        str(STATIC_DIR / "index.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.get("/api/health")
def health():
    return {"ok": True, "service": "ClipCutter Pro Studio"}


@app.get("/api/projects")
def api_list_projects():
    projects = list_projects()
    return [
        {
            "id": p.id,
            "title": p.title,
            "channel": p.channel,
            "source_type": p.source_type,
            "duration": p.duration,
            "status": p.status,
            "progress": p.progress,
            "highlight_count": len(p.highlights),
            "clipped_count": sum(1 for h in p.highlights if h.clipped),
            "export_count": len(p.exports),
            "thumbnail_url": p.thumbnail_url,
            "created_at": p.created_at,
        }
        for p in projects
    ]


@app.get("/api/projects/{project_id}", response_model=ProjectRecord)
def api_get_project(project_id: str):
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    return p


@app.delete("/api/projects/{project_id}")
def api_delete_project(project_id: str):
    if not delete_project(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    cache = _cache_path(project_id)
    if cache.exists():
        cache.unlink(missing_ok=True)
    return {"deleted": True}


@app.post("/api/analyze/url", response_model=ProjectRecord)
def api_analyze_url(req: AnalyzeUrlRequest, background_tasks: BackgroundTasks):
    url = req.url.strip()
    if not url.startswith("http"):
        raise HTTPException(status_code=400, detail="Please enter a valid YouTube or Twitch URL.")

    source_type = detect_source_type(url)
    pid = f"proj_{uuid.uuid4().hex[:10]}"
    project = ProjectRecord(
        id=pid,
        source_type=source_type,  # type: ignore[arg-type]
        source_url=url,
        video_id=extract_youtube_id(url) if source_type == "youtube" else None,
        title="Analyzing link...",
        clip_mode=req.clip_mode,
        max_clip_duration=min(req.max_clip_duration, MAX_CLIP_HARD_LIMIT_SEC),
        status="queued",
        progress=2,
        status_message="Queued for analysis...",
        created_at=_now_iso(),
    )
    save_project(project)
    background_tasks.add_task(_run_url_analysis_job, pid, req)
    return project


@app.post("/api/analyze/upload", response_model=ProjectRecord)
async def api_analyze_upload(
    background_tasks: BackgroundTasks,
    video: UploadFile = File(...),
    subtitle: Optional[UploadFile] = File(None),
    title: Optional[str] = Form(None),
    twitch_url: Optional[str] = Form(None),
    clip_mode: str = Form("shorts"),
    max_clip_duration: float = Form(58.0),
    max_highlights: int = Form(8),
    gemini_api_key: Optional[str] = Form(None),
):
    pid = f"proj_{uuid.uuid4().hex[:10]}"
    ext = Path(video.filename or "upload.mp4").suffix or ".mp4"
    dest_name = f"{pid}{ext}"
    dest_path = UPLOADS_DIR / dest_name

    with dest_path.open("wb") as out_f:
        shutil.copyfileobj(video.file, out_f)

    transcript: list[TranscriptSegment] = []
    if subtitle and subtitle.filename:
        raw_sub = (await subtitle.read()).decode("utf-8", errors="replace")
        transcript = parse_vtt_or_srt(raw_sub)

    project = ProjectRecord(
        id=pid,
        source_type="upload",
        title=(title or Path(video.filename or "Uploaded Video").stem),
        local_video_path=str(dest_path),
        local_video_url=f"/media/uploads/{dest_name}",
        twitch_url=twitch_url.strip() if twitch_url else None,
        clip_mode="extended" if clip_mode == "extended" else "shorts",
        max_clip_duration=min(max(15.0, float(max_clip_duration)), MAX_CLIP_HARD_LIMIT_SEC),
        transcript=transcript,
        status="queued",
        progress=5,
        status_message="Uploaded video saved. Starting analysis...",
        created_at=_now_iso(),
    )
    save_project(project)
    background_tasks.add_task(
        _run_upload_analysis_job,
        pid,
        twitch_url,
        project.max_clip_duration,
        max_highlights,
        gemini_api_key,
    )
    return project


@app.post("/api/projects/{project_id}/twitch-sync", response_model=ProjectRecord)
def api_twitch_sync(project_id: str, req: TwitchSyncRequest):
    project = load_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    chat_msgs, audio_bins = _load_signal_cache(project_id)
    if req.twitch_url and req.twitch_url.strip() and req.twitch_url.strip() != project.twitch_url:
        # Replace previous twitch chat messages with the newly selected VOD's chat
        chat_msgs = [m for m in chat_msgs if m.source != "twitch_chat"]
        tw_msgs = fetch_twitch_vod_chat(req.twitch_url.strip())
        chat_msgs.extend(tw_msgs)
        project.twitch_url = req.twitch_url.strip()
        _save_signal_cache(project_id, chat_msgs, audio_bins)

    project.twitch_offset_sec = float(req.offset_sec)
    timeline, highlights, stats = detect_highlights(
        duration=project.duration,
        chat_messages=chat_msgs,
        transcript=project.transcript,
        audio_rms_bins=audio_bins,
        video_title=project.title,
        max_clip_duration=project.max_clip_duration,
        twitch_offset_sec=project.twitch_offset_sec,
    )
    project.timeline = timeline
    project.highlights = highlights
    project.stats = stats
    save_project(project)
    return project


@app.post("/api/projects/{project_id}/rescore", response_model=ProjectRecord)
def api_rescore_project(
    project_id: str,
    max_clip_duration: float = 58.0,
    max_highlights: int = 8,
):
    project = load_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    chat_msgs, audio_bins = _load_signal_cache(project_id)
    capped = min(max(15.0, float(max_clip_duration)), MAX_CLIP_HARD_LIMIT_SEC)
    project.max_clip_duration = capped
    project.clip_mode = "extended" if capped > 60.0 else "shorts"

    timeline, highlights, stats = detect_highlights(
        duration=project.duration,
        chat_messages=chat_msgs,
        transcript=project.transcript,
        audio_rms_bins=audio_bins,
        video_title=project.title,
        max_clip_duration=capped,
        max_highlights=max_highlights,
        twitch_offset_sec=project.twitch_offset_sec,
    )
    project.timeline = timeline
    project.highlights = highlights
    project.stats = stats
    save_project(project)
    return project


@app.post("/api/projects/{project_id}/approve-cut", response_model=ProjectRecord)
def api_approve_and_cut(project_id: str, req: ApproveAndCutRequest):
    project = load_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if not req.highlight_ids:
        raise HTTPException(status_code=400, detail="Select at least one highlight timestamp to clip.")

    by_id = {h.id: h for h in project.highlights}
    for hid in req.highlight_ids:
        hl = by_id.get(hid)
        if not hl:
            continue

        if hid in req.custom_ranges:
            s_val, e_val = req.custom_ranges[hid]
            s_val = max(0.0, float(s_val))
            e_val = max(s_val + 2.0, min(s_val + MAX_CLIP_HARD_LIMIT_SEC, float(e_val)))
            hl.start = round(s_val, 2)
            hl.end = round(e_val, 2)
            hl.duration = round(e_val - s_val, 2)

        hl.approved = True
        clip_filename = f"{project.id}_{hl.id}.mp4"
        clip_path = CLIPS_DIR / clip_filename

        try:
            if project.source_type == "upload" and project.local_video_path:
                cut_clip(project.local_video_path, hl.start, hl.end, clip_path)
            elif project.source_url:
                download_clip_section(project.source_url, hl.start, hl.end, clip_path)
            else:
                raise HTTPException(status_code=400, detail="No video source available to cut.")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Clip cutting failed: {exc}") from exc

        hl.clipped = True
        hl.clip_filename = clip_filename
        hl.clip_url = f"/media/clips/{clip_filename}"

        # Create sensible default edit spec for immediate On-the-Spot editing
        if hl.id not in project.edits:
            hook_label = hl.title.split(":")[0] if ":" in hl.title else hl.title
            project.edits[hl.id] = ClipEditSpec(
                aspect_ratio="9:16",
                background_mode="blur",
                blur_strength=24,
                bg_dim=0.35,
                trim_start=0.0,
                trim_end=round(hl.duration, 2),
                text_overlays=[
                    TextOverlay(
                        id=f"txt_{uuid.uuid4().hex[:6]}",
                        text=hook_label.upper()[:42],
                        x=0.5,
                        y=0.14,
                        font_family="Impact",
                        font_size=56,
                        color="#FFFFFF",
                        stroke_color="#000000",
                        stroke_width=5,
                        bg_enabled=True,
                        bg_color="#000000",
                        bg_opacity=0.6,
                        start_time=0.0,
                        end_time=round(hl.duration, 2),
                    )
                ],
            )

    save_project(project)
    return project


@app.put("/api/projects/{project_id}/clips/{clip_id}/edit", response_model=ProjectRecord)
def api_save_clip_edit(project_id: str, clip_id: str, edit: ClipEditSpec):
    project = load_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    project.edits[clip_id] = edit
    save_project(project)
    return project


@app.post("/api/projects/{project_id}/clips/{clip_id}/export", response_model=RenderedExport)
def api_export_edited_clip(project_id: str, clip_id: str, edit: ClipEditSpec):
    project = load_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    hl = next((h for h in project.highlights if h.id == clip_id), None)
    if not hl or not hl.clip_filename:
        raise HTTPException(status_code=404, detail="Clip has not been cut yet.")

    src_clip = CLIPS_DIR / hl.clip_filename
    if not src_clip.exists():
        raise HTTPException(status_code=404, detail="Source clip file is missing on disk.")

    project.edits[clip_id] = edit
    export_id = f"exp_{uuid.uuid4().hex[:8]}"
    out_name = f"{project.id}_{clip_id}_{export_id}.mp4"
    out_path = EXPORTS_DIR / out_name

    asset_paths: dict[str, Path] = {}
    for sfx in ensure_builtin_sfx_pack():
        asset_paths[sfx["id"]] = SFX_DIR / sfx["filename"]
    for asset in project.assets:
        asset_paths[asset.id] = ASSETS_DIR / project.id / asset.filename

    render_edited_clip(src_clip, edit, out_path, asset_paths=asset_paths)
    meta = probe_video(out_path)

    exported = RenderedExport(
        id=export_id,
        clip_id=clip_id,
        filename=out_name,
        url=f"/media/exports/{out_name}",
        aspect_ratio=edit.aspect_ratio,
        background_mode=edit.background_mode,
        duration=float(meta.get("duration") or hl.duration),
        created_at=_now_iso(),
    )
    project.exports.insert(0, exported)
    save_project(project)
    return exported


@app.get("/api/sfx")
def api_list_builtin_sfx():
    return ensure_builtin_sfx_pack()


@app.post("/api/projects/{project_id}/assets", response_model=MediaAsset)
async def api_upload_project_asset(
    project_id: str,
    file: UploadFile = File(...),
    kind: Optional[str] = Form(None),
):
    project = load_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    orig_name = file.filename or "asset"
    ext = Path(orig_name).suffix.lower() or ".bin"
    if kind in ("audio", "video", "image"):
        inferred_kind = kind
    elif ext in (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac"):
        inferred_kind = "audio"
    elif ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        inferred_kind = "image"
    else:
        inferred_kind = "video"

    asset_id = f"ast_{uuid.uuid4().hex[:8]}"
    dest_dir = ASSETS_DIR / project.id
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_name = f"{asset_id}{ext}"
    dest_path = dest_dir / safe_name

    with dest_path.open("wb") as out_f:
        shutil.copyfileobj(file.file, out_f)

    if inferred_kind == "image":
        dur = 3.0
    else:
        meta = probe_video(dest_path)
        dur = max(0.2, float(meta.get("duration") or 2.0))

    asset = MediaAsset(
        id=asset_id,
        kind=inferred_kind,  # type: ignore[arg-type]
        name=Path(orig_name).stem[:40],
        filename=safe_name,
        url=f"/media/assets/{project.id}/{safe_name}",
        duration=round(dur, 2),
        is_builtin=False,
    )
    project.assets.append(asset)
    save_project(project)
    return asset


@app.get("/api/social/status")
def api_social_status():
    return get_social_status()


@app.post("/api/social/youtube/config")
def api_youtube_config(req: YouTubeOAuthConfigRequest):
    save_youtube_oauth_client(req.client_id, req.client_secret)
    return get_social_status()


@app.get("/api/social/youtube/auth-url")
def api_youtube_auth_url(request: Request):
    redirect_uri = str(request.url_for("api_youtube_callback"))
    try:
        return {"auth_url": build_youtube_auth_url(redirect_uri), "redirect_uri": redirect_uri}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/social/youtube/callback", name="api_youtube_callback")
def api_youtube_callback(request: Request, code: Optional[str] = None, state: str = "", error: Optional[str] = None):
    if error:
        return HTMLResponse(f"<h3>YouTube connection cancelled: {error}</h3><script>window.close();</script>")
    if not code:
        raise HTTPException(status_code=400, detail="Missing authorization code.")
    redirect_uri = str(request.url_for("api_youtube_callback"))
    try:
        yt_info = complete_youtube_oauth(code, state, redirect_uri)
        ch = yt_info.get("channel_title") or "YouTube Channel"
        return HTMLResponse(
            f"<html><body style='font-family:sans-serif;background:#0a0c10;color:#fff;padding:30px'>"
            f"<h2>Connected to {ch}!</h2><p>You can close this tab and return to ClipCutter Pro Studio.</p>"
            "<script>if(window.opener){window.opener.postMessage({type:'social_connected',platform:'youtube'},'*');}setTimeout(()=>window.close(),1200);</script>"
            "</body></html>"
        )
    except Exception as exc:
        return HTMLResponse(f"<h3>YouTube OAuth Error</h3><pre>{exc}</pre>", status_code=400)


@app.post("/api/social/instagram/connect")
def api_instagram_connect(req: InstagramConnectRequest):
    save_instagram_connection(req.ig_user_id, req.access_token, req.username, req.public_base_url)
    return get_social_status()


@app.post("/api/social/{platform}/disconnect")
def api_social_disconnect(platform: str):
    if platform not in ("youtube", "instagram"):
        raise HTTPException(status_code=400, detail="Unsupported platform")
    return disconnect_channel(platform)


@app.post("/api/projects/{project_id}/suggest-caption", response_model=SuggestCaptionResponse)
def api_suggest_caption(project_id: str, req: SuggestCaptionRequest):
    project = load_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    hl = next((h for h in project.highlights if h.id == req.clip_id), None)
    return suggest_publish_metadata(project, hl, req.platform, req.gemini_api_key)


@app.post("/api/projects/{project_id}/exports/{export_id}/publish", response_model=PublishResult)
def api_publish_export(project_id: str, export_id: str, req: PublishExportRequest):
    project = load_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    exp = next((e for e in project.exports if e.id == export_id), None)
    if not exp:
        raise HTTPException(status_code=404, detail="Exported video not found")

    exp_path = EXPORTS_DIR / exp.filename
    if not exp_path.exists():
        raise HTTPException(status_code=404, detail="Exported MP4 file missing on disk")

    if req.platform == "youtube":
        try:
            return upload_to_youtube(
                exp_path,
                req.title,
                req.description,
                req.tags,
                req.privacy_status,
                req.made_for_kids,
                req.contains_synthetic_media,
            )
        except Exception as exc:
            return PublishResult(platform="youtube", ok=False, message=str(exc))

    caption = f"{req.title}\n\n{req.description}".strip() if req.title else req.description
    return upload_to_instagram(exp.filename, caption, req.public_video_url)


def _find_free_port(start_port: int = 8765, end_port: int = 8799) -> int:
    import socket

    env_port = os.environ.get("CLIP_CUTTER_PORT")
    if env_port and env_port.isdigit():
        return int(env_port)

    for port in range(start_port, end_port + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return start_port


def _open_browser_when_ready(port: int) -> None:
    import threading
    import time
    import webbrowser
    import httpx

    def _wait_and_open() -> None:
        url = f"http://127.0.0.1:{port}"
        health_url = f"{url}/api/health"
        for _ in range(40):
            try:
                resp = httpx.get(health_url, trust_env=False, timeout=1.0)
                if resp.status_code == 200 and "ClipCutter Pro Studio" in resp.text:
                    webbrowser.open(url)
                    return
            except Exception:
                pass
            time.sleep(0.25)

    threading.Thread(target=_wait_and_open, daemon=True).start()


if __name__ == "__main__":
    import uvicorn

    port = _find_free_port()
    print(f"\n  ClipCutter Pro Studio starting at http://127.0.0.1:{port}\n")
    if os.environ.get("CLIP_CUTTER_NO_BROWSER") != "1":
        _open_browser_when_ready(port)
    uvicorn.run(app, host="127.0.0.1", port=port, reload=False)
