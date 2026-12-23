from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


HighlightCategory = Literal["funny", "new_find", "hidden", "hype", "mixed"]
AspectPreset = Literal["9:16", "1:1", "4:5", "16:9"]
BackgroundMode = Literal["blur", "black", "color"]
ClipMode = Literal["shorts", "extended"]


class ChatMessage(BaseModel):
    timestamp: float = Field(..., description="Seconds from start of media")
    author: str = "viewer"
    text: str = ""
    source: Literal["youtube_chat", "youtube_comment", "twitch_chat", "custom"] = "youtube_chat"
    emoji_count: int = 0
    laugh_hits: int = 0
    hype_hits: int = 0
    discovery_hits: int = 0


class TranscriptSegment(BaseModel):
    start: float
    end: float
    text: str


class TimelineBin(BaseModel):
    time: float
    chat_count: int = 0
    twitch_count: int = 0
    emoji_density: float = 0.0
    audio_energy: float = 0.0
    transcript_score: float = 0.0
    combined_score: float = 0.0


class HighlightCandidate(BaseModel):
    id: str
    title: str
    category: HighlightCategory
    reason: str
    start: float
    end: float
    duration: float
    peak_time: float
    score: float = Field(..., ge=0.0, le=100.0)
    chat_surge_score: float = 0.0
    emoji_score: float = 0.0
    transcript_score: float = 0.0
    audio_score: float = 0.0
    twitch_boost: float = 0.0
    sample_comments: list[str] = Field(default_factory=list)
    transcript_excerpt: str = ""
    approved: bool = False
    clipped: bool = False
    clip_filename: Optional[str] = None
    clip_url: Optional[str] = None


class TwitchMatchCandidate(BaseModel):
    vod_id: str
    url: str
    title: str
    channel: str
    duration: float = 0.0
    upload_date: Optional[str] = None
    match_confidence: float = 0.0
    suggested_offset_sec: float = 0.0
    chat_message_count: int = 0


class TextOverlay(BaseModel):
    id: str
    text: str
    x: float = Field(0.5, ge=0.0, le=1.0, description="Normalized horizontal center 0..1")
    y: float = Field(0.16, ge=0.0, le=1.0, description="Normalized vertical center 0..1")
    font_family: str = "Impact"
    font_size: int = Field(54, ge=14, le=160)
    color: str = "#FFFFFF"
    stroke_color: str = "#000000"
    stroke_width: int = Field(5, ge=0, le=20)
    bg_enabled: bool = True
    bg_color: str = "#000000"
    bg_opacity: float = Field(0.55, ge=0.0, le=1.0)
    start_time: float = Field(0.0, ge=0.0)
    end_time: Optional[float] = None
    align: Literal["left", "center", "right"] = "center"


class MediaAsset(BaseModel):
    id: str
    kind: Literal["audio", "video", "image"]
    name: str
    filename: str
    url: str
    duration: float = 0.0
    is_builtin: bool = False


class VideoSegment(BaseModel):
    id: str
    source_start: float = Field(..., ge=0.0)
    source_end: float = Field(..., gt=0.0)
    asset_id: Optional[str] = None  # None = main cut clip; set = inserted video/image between clips


class VideoOverlayClip(BaseModel):
    id: str
    asset_id: str
    name: str = "Extra Video"
    timeline_start: float = Field(0.0, ge=0.0)
    source_start: float = Field(0.0, ge=0.0)
    duration: float = Field(3.0, gt=0.1)
    mode: Literal["cutaway", "pip"] = "cutaway"
    pip_scale: float = Field(0.4, ge=0.15, le=0.95)
    pip_x: float = Field(0.74, ge=0.05, le=0.95)
    pip_y: float = Field(0.22, ge=0.05, le=0.95)
    mute_audio: bool = False


class AudioOverlayClip(BaseModel):
    id: str
    asset_id: str
    name: str = "SFX"
    timeline_start: float = Field(0.0, ge=0.0)
    source_start: float = Field(0.0, ge=0.0)
    duration: float = Field(2.0, gt=0.1)
    volume: float = Field(1.0, ge=0.0, le=3.0)


class ClipEditSpec(BaseModel):
    aspect_ratio: AspectPreset = "9:16"
    background_mode: BackgroundMode = "blur"
    background_color: str = "#000000"
    blur_strength: int = Field(24, ge=2, le=60)
    bg_dim: float = Field(0.35, ge=0.0, le=0.85)
    video_scale: float = Field(1.0, ge=0.4, le=2.8)
    video_offset_x: float = Field(0.0, ge=-0.5, le=0.5)
    video_offset_y: float = Field(0.0, ge=-0.5, le=0.5)
    corner_radius: int = Field(18, ge=0, le=80)
    trim_start: float = Field(0.0, ge=0.0)
    trim_end: Optional[float] = None
    mute_original: bool = False
    main_audio_volume: float = Field(1.0, ge=0.0, le=2.5)
    text_overlays: list[TextOverlay] = Field(default_factory=list)
    segments: list[VideoSegment] = Field(default_factory=list)
    video_overlays: list[VideoOverlayClip] = Field(default_factory=list)
    audio_overlays: list[AudioOverlayClip] = Field(default_factory=list)


class RenderedExport(BaseModel):
    id: str
    clip_id: str
    filename: str
    url: str
    aspect_ratio: AspectPreset
    background_mode: BackgroundMode
    duration: float
    created_at: str


class ProjectRecord(BaseModel):
    id: str
    source_type: Literal["youtube", "twitch", "upload"]
    source_url: Optional[str] = None
    video_id: Optional[str] = None
    title: str = "Untitled Stream"
    channel: str = ""
    duration: float = 0.0
    thumbnail_url: Optional[str] = None
    is_livestream: bool = False
    local_video_path: Optional[str] = None
    local_video_url: Optional[str] = None
    twitch_url: Optional[str] = None
    twitch_offset_sec: float = 0.0
    twitch_matches: list[TwitchMatchCandidate] = Field(default_factory=list)
    clip_mode: ClipMode = "shorts"
    max_clip_duration: float = 58.0
    status: Literal["queued", "analyzing", "ready", "error"] = "queued"
    progress: int = 0
    status_message: str = "Initialized"
    stats: dict = Field(default_factory=dict)
    timeline: list[TimelineBin] = Field(default_factory=list)
    highlights: list[HighlightCandidate] = Field(default_factory=list)
    transcript: list[TranscriptSegment] = Field(default_factory=list)
    assets: list[MediaAsset] = Field(default_factory=list)
    edits: dict[str, ClipEditSpec] = Field(default_factory=dict)
    exports: list[RenderedExport] = Field(default_factory=list)
    created_at: str = ""


class AnalyzeUrlRequest(BaseModel):
    url: str
    twitch_url: Optional[str] = None
    twitch_channel_hint: Optional[str] = None
    auto_search_twitch: bool = True
    clip_mode: ClipMode = "shorts"
    max_clip_duration: float = Field(58.0, ge=15.0, le=120.0)
    max_highlights: int = Field(8, ge=1, le=20)
    gemini_api_key: Optional[str] = None


class ApproveAndCutRequest(BaseModel):
    highlight_ids: list[str]
    custom_ranges: dict[str, tuple[float, float]] = Field(default_factory=dict)


class TwitchSyncRequest(BaseModel):
    twitch_url: Optional[str] = None
    offset_sec: float = 0.0


class SuggestCaptionRequest(BaseModel):
    clip_id: str
    platform: Literal["youtube", "instagram"] = "youtube"
    gemini_api_key: Optional[str] = None


class SuggestCaptionResponse(BaseModel):
    title: str
    description: str
    tags: list[str] = Field(default_factory=list)


class YouTubeOAuthConfigRequest(BaseModel):
    client_id: str
    client_secret: str


class InstagramConnectRequest(BaseModel):
    ig_user_id: str
    access_token: str
    username: Optional[str] = None
    public_base_url: Optional[str] = None


class PublishExportRequest(BaseModel):
    platform: Literal["youtube", "instagram"]
    title: str = ""
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    privacy_status: Literal["public", "unlisted", "private"] = "private"
    made_for_kids: bool = False
    contains_synthetic_media: bool = False
    public_video_url: Optional[str] = None


class PublishResult(BaseModel):
    platform: Literal["youtube", "instagram"]
    ok: bool
    post_id: Optional[str] = None
    post_url: Optional[str] = None
    message: str
