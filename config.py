from __future__ import annotations

import os
import shutil
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = BASE_DIR / "workspace_data"
UPLOADS_DIR = DATA_DIR / "uploads"
CLIPS_DIR = DATA_DIR / "clips"
EXPORTS_DIR = DATA_DIR / "exports"
TEMP_DIR = DATA_DIR / "temp"
PROJECTS_DIR = DATA_DIR / "projects"
BIN_DIR = DATA_DIR / "bin"
ASSETS_DIR = DATA_DIR / "assets"
SFX_DIR = ASSETS_DIR / "sfx"
SOCIAL_AUTH_FILE = DATA_DIR / "social_auth.json"

for _d in (STATIC_DIR, DATA_DIR, UPLOADS_DIR, CLIPS_DIR, EXPORTS_DIR, TEMP_DIR, PROJECTS_DIR, BIN_DIR, ASSETS_DIR, SFX_DIR):
    _d.mkdir(parents=True, exist_ok=True)

MAX_CLIP_HARD_LIMIT_SEC = 120.0
DEFAULT_SHORTS_TARGET_SEC = 58.0
DEFAULT_MIN_CLIP_SEC = 18.0

WINDOWS_FONT_MAP = {
    "Impact": r"C:\Windows\Fonts\impact.ttf",
    "Segoe UI Bold": r"C:\Windows\Fonts\segoeuib.ttf",
    "Segoe UI": r"C:\Windows\Fonts\segoeui.ttf",
    "Arial Bold": r"C:\Windows\Fonts\arialbd.ttf",
    "Arial": r"C:\Windows\Fonts\arial.ttf",
    "Consolas Bold": r"C:\Windows\Fonts\consolab.ttf",
}


def get_ffmpeg_exe() -> str:
    """Resolve a real ffmpeg.exe path (creating workspace_data/bin/ffmpeg.exe from imageio-ffmpeg if needed)."""
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    local_ffmpeg = BIN_DIR / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if not local_ffmpeg.exists():
        try:
            import imageio_ffmpeg

            src = Path(imageio_ffmpeg.get_ffmpeg_exe())
            shutil.copy2(src, local_ffmpeg)
        except Exception as exc:
            raise RuntimeError(
                "FFmpeg executable not found. Install ffmpeg on PATH or `pip install imageio-ffmpeg`."
            ) from exc

    bin_str = str(BIN_DIR)
    if bin_str not in os.environ.get("PATH", ""):
        os.environ["PATH"] = bin_str + os.pathsep + os.environ.get("PATH", "")
    return str(local_ffmpeg)


def get_ffprobe_exe() -> str | None:
    """Return ffprobe path if available on PATH or adjacent to ffmpeg."""
    system_ffprobe = shutil.which("ffprobe")
    if system_ffprobe:
        return system_ffprobe
    ffmpeg_path = Path(get_ffmpeg_exe())
    candidate = ffmpeg_path.with_name(ffmpeg_path.name.replace("ffmpeg", "ffprobe"))
    if candidate.exists():
        return str(candidate)
    return None


CROSS_PLATFORM_FONT_FALLBACKS = [
    "/System/Library/Fonts/Supplemental/Impact.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]


def resolve_font_path(font_name: str) -> str | None:
    """Resolve a UI font name to a readable TTF path on Windows, macOS, or Linux."""
    candidate = WINDOWS_FONT_MAP.get(font_name)
    if candidate and os.path.exists(candidate):
        return candidate
    for fallback in (*WINDOWS_FONT_MAP.values(), *CROSS_PLATFORM_FONT_FALLBACKS):
        if os.path.exists(fallback):
            return fallback
    return None
