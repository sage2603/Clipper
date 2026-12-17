from __future__ import annotations

import os
import re
import subprocess
import tempfile
import uuid
import wave
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from config import TEMP_DIR, get_ffmpeg_exe, resolve_font_path
from models import AspectPreset, ClipEditSpec, TextOverlay

ASPECT_DIMENSIONS: dict[AspectPreset, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
    "16:9": (1920, 1080),
}


def _run_ffmpeg(args: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    exe = get_ffmpeg_exe()
    cmd = [exe, "-y", *args]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg failed (code {proc.returncode}): {proc.stderr[-1200:]}")
    return proc


def probe_video(video_path: str | Path) -> dict:
    """Inspect duration, resolution, fps, and audio presence using ffmpeg stderr."""
    exe = get_ffmpeg_exe()
    proc = subprocess.run(
        [exe, "-i", str(video_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    stderr = proc.stderr or ""
    duration = 0.0
    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if m_dur:
        duration = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))

    width, height = 1920, 1080
    m_res = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", stderr)
    if m_res:
        width, height = int(m_res.group(1)), int(m_res.group(2))

    fps = 30.0
    m_fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", stderr)
    if m_fps:
        fps = float(m_fps.group(1))

    has_audio = bool(re.search(r"Stream #\d+:\d+.*Audio:", stderr))
    return {
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "fps": fps,
        "has_audio": has_audio,
    }


def extract_audio_rms_bins(video_path: str | Path, bin_sec: float = 1.0) -> list[tuple[float, float]]:
    """Extract 16kHz mono PCM audio via FFmpeg and compute per-second RMS excitement curve."""
    meta = probe_video(video_path)
    if not meta.get("has_audio"):
        return []

    tmp_wav = TEMP_DIR / f"audio_{uuid.uuid4().hex[:10]}.wav"
    try:
        _run_ffmpeg(
            [
                "-i",
                str(video_path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "wav",
                str(tmp_wav),
            ],
            timeout=240,
        )
        with wave.open(str(tmp_wav), "rb") as wf:
            sr = wf.getframerate()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if len(samples) == 0:
            return []

        step = max(1, int(sr * bin_sec))
        out: list[tuple[float, float]] = []
        for idx in range(0, len(samples), step):
            chunk = samples[idx : idx + step]
            rms = float(np.sqrt(np.mean(chunk * chunk)))
            t = round(idx / sr, 2)
            out.append((t, rms))
        return out
    except Exception:
        return []
    finally:
        if tmp_wav.exists():
            tmp_wav.unlink(missing_ok=True)


def cut_clip(source_path: str | Path, start: float, end: float, out_path: str | Path) -> Path:
    """Cut a precise MP4 subclip suitable for real-time HTML5 video playback and editing."""
    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    dur = max(0.5, float(end) - float(start))

    # Seek before input for speed, then re-encode cleanly so keyframes and timestamps start at 0.0
    _run_ffmpeg(
        [
            "-ss",
            f"{max(0.0, start):.3f}",
            "-i",
            str(source_path),
            "-t",
            f"{dur:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            str(out_p),
        ],
        timeout=300,
    )
    return out_p


def _hex_to_rgba(hex_color: str, alpha: float = 1.0) -> tuple[int, int, int, int]:
    c = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        return (255, 255, 255, int(alpha * 255))
    r = int(c[0:2], 16)
    g = int(c[2:4], 16)
    b = int(c[4:6], 16)
    return (r, g, b, max(0, min(255, int(round(alpha * 255)))))


def _load_font(font_family: str, font_size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_path = resolve_font_path(font_family)
    if font_path:
        try:
            return ImageFont.truetype(font_path, font_size)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size=font_size)
    except TypeError:
        return ImageFont.load_default()


def _wrap_text_lines(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in (text or "").splitlines() or [""]:
        words = paragraph.split(" ")
        current = ""
        for w in words:
            trial = f"{current} {w}".strip()
            bbox = draw.textbbox((0, 0), trial, font=font)
            if bbox[2] - bbox[0] <= max_width or not current:
                current = trial
            else:
                lines.append(current)
                current = w
        if current or not lines:
            lines.append(current)
    return lines


def _render_text_overlay_png(overlay: TextOverlay, canvas_w: int, canvas_h: int, out_png: Path) -> None:
    """Render a crisp transparent RGBA PNG for a TextOverlay matching Canvas2D preview."""
    img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    scale_factor = canvas_w / 1080.0
    font_px = max(16, int(round(overlay.font_size * scale_factor)))
    font = _load_font(overlay.font_family, font_px)

    max_text_w = int(canvas_w * 0.86)
    lines = _wrap_text_lines(draw, overlay.text, font, max_text_w)
    line_heights: list[int] = []
    line_widths: list[int] = []
    for line in lines:
        bbox = draw.textbbox((0, 0), line or " ", font=font, stroke_width=overlay.stroke_width)
        line_widths.append(bbox[2] - bbox[0])
        line_heights.append(bbox[3] - bbox[1])

    line_gap = max(6, int(font_px * 0.22))
    block_w = max(line_widths, default=0)
    block_h = sum(line_heights) + line_gap * max(0, len(lines) - 1)

    cx = int(round(overlay.x * canvas_w))
    cy = int(round(overlay.y * canvas_h))

    if overlay.bg_enabled and overlay.bg_opacity > 0 and block_w > 0:
        pad_x = max(18, int(font_px * 0.45))
        pad_y = max(12, int(font_px * 0.28))
        rx0 = max(0, cx - block_w // 2 - pad_x)
        ry0 = max(0, cy - block_h // 2 - pad_y)
        rx1 = min(canvas_w, cx + block_w // 2 + pad_x)
        ry1 = min(canvas_h, cy + block_h // 2 + pad_y)
        bg_rgba = _hex_to_rgba(overlay.bg_color, overlay.bg_opacity)
        draw.rounded_rectangle([rx0, ry0, rx1, ry1], radius=max(12, int(font_px * 0.32)), fill=bg_rgba)

    fill_rgba = _hex_to_rgba(overlay.color, 1.0)
    stroke_rgba = _hex_to_rgba(overlay.stroke_color, 1.0)
    stroke_w = max(0, int(round(overlay.stroke_width * scale_factor)))

    cur_y = cy - block_h // 2
    for i, line in enumerate(lines):
        lw = line_widths[i]
        lh = line_heights[i]
        if overlay.align == "left":
            lx = cx - block_w // 2
        elif overlay.align == "right":
            lx = cx + block_w // 2 - lw
        else:
            lx = cx - lw // 2
        draw.text(
            (lx, cur_y),
            line,
            font=font,
            fill=fill_rgba,
            stroke_width=stroke_w,
            stroke_fill=stroke_rgba,
        )
        cur_y += lh + line_gap

    img.save(out_png, "PNG")


def _render_rounded_mask_png(w: int, h: int, radius: int, out_png: Path) -> None:
    """Create a grayscale alpha mask PNG for rounded video corners."""
    img = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(img)
    r = min(radius, w // 2, h // 2)
    draw.rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=255)
    img.save(out_png, "PNG")


def render_edited_clip(
    source_clip_path: str | Path,
    edit: ClipEditSpec,
    out_path: str | Path,
) -> Path:
    """
    Render the edited clip with exact aspect frame, black/blur/color background,
    scale/pan/rounded corners, trim range, and timed text overlay PNG layers.
    """
    src_p = Path(source_clip_path)
    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    meta = probe_video(src_p)
    src_w = max(2, int(meta["width"]))
    src_h = max(2, int(meta["height"]))
    src_dur = max(0.5, float(meta["duration"]))
    has_audio = bool(meta["has_audio"])

    trim_start = max(0.0, min(src_dur - 0.5, float(edit.trim_start)))
    trim_end = float(edit.trim_end) if edit.trim_end is not None else src_dur
    trim_end = max(trim_start + 0.5, min(src_dur, trim_end))
    render_dur = round(trim_end - trim_start, 3)

    canvas_w, canvas_h = ASPECT_DIMENSIONS.get(edit.aspect_ratio, (1080, 1920))

    # Fit source video inside canvas maintaining aspect ratio, then apply video_scale
    fit_ratio = min(canvas_w / src_w, canvas_h / src_h) * float(edit.video_scale)
    fg_w = max(2, int(round(src_w * fit_ratio / 2.0)) * 2)
    fg_h = max(2, int(round(src_h * fit_ratio / 2.0)) * 2)

    center_x = (canvas_w - fg_w) / 2.0 + float(edit.video_offset_x) * canvas_w
    center_y = (canvas_h - fg_h) / 2.0 + float(edit.video_offset_y) * canvas_h
    pos_x = int(round(center_x))
    pos_y = int(round(center_y))

    temp_files: list[Path] = []
    try:
        inputs: list[str] = [
            "-ss",
            f"{trim_start:.3f}",
            "-t",
            f"{render_dur:.3f}",
            "-i",
            str(src_p),
        ]

        mask_input_idx: Optional[int] = None
        next_idx = 1

        if edit.corner_radius > 0:
            mask_png = TEMP_DIR / f"mask_{uuid.uuid4().hex[:10]}.png"
            _render_rounded_mask_png(fg_w, fg_h, int(edit.corner_radius), mask_png)
            temp_files.append(mask_png)
            inputs.extend(["-loop", "1", "-t", f"{render_dur:.3f}", "-i", str(mask_png)])
            mask_input_idx = next_idx
            next_idx += 1

        overlay_entries: list[tuple[int, float, float]] = []
        for ov in edit.text_overlays:
            if not (ov.text or "").strip():
                continue
            ov_png = TEMP_DIR / f"ov_{uuid.uuid4().hex[:10]}.png"
            _render_text_overlay_png(ov, canvas_w, canvas_h, ov_png)
            temp_files.append(ov_png)
            inputs.extend(["-loop", "1", "-t", f"{render_dur:.3f}", "-i", str(ov_png)])
            ov_start = max(0.0, float(ov.start_time) - trim_start)
            ov_end = (float(ov.end_time) - trim_start) if ov.end_time is not None else render_dur
            ov_end = max(ov_start + 0.1, min(render_dur, ov_end))
            overlay_entries.append((next_idx, ov_start, ov_end))
            next_idx += 1

        filter_parts: list[str] = []

        # Foreground stream
        filter_parts.append(f"[0:v]scale={fg_w}:{fg_h},format=rgba[fg_raw]")
        if mask_input_idx is not None:
            filter_parts.append(f"[{mask_input_idx}:v]format=gray[fg_mask]")
            filter_parts.append("[fg_raw][fg_mask]alphamerge[fg]")
        else:
            filter_parts.append("[fg_raw]copy[fg]")

        # Background stream
        if edit.background_mode == "blur":
            sigma = max(2, min(60, int(edit.blur_strength)))
            dim = max(0.0, min(0.85, float(edit.bg_dim)))
            filter_parts.append(
                f"[0:v]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase,"
                f"crop={canvas_w}:{canvas_h},gblur=sigma={sigma}:steps=2,"
                f"drawbox=x=0:y=0:w=iw:h=ih:color=black@{dim:.2f}:t=fill,format=rgba[bg]"
            )
        elif edit.background_mode == "color":
            c_hex = (edit.background_color or "#000000").strip().lstrip("#")
            if len(c_hex) != 6:
                c_hex = "000000"
            filter_parts.append(f"color=c=0x{c_hex}:s={canvas_w}x{canvas_h}:d={render_dur:.3f},format=rgba[bg]")
        else:
            filter_parts.append(f"color=c=black:s={canvas_w}x{canvas_h}:d={render_dur:.3f},format=rgba[bg]")

        # Composite foreground onto background
        filter_parts.append(f"[bg][fg]overlay=x={pos_x}:y={pos_y}:shortest=1[stage0]")
        cur_label = "stage0"

        for idx_num, (in_idx, ov_s, ov_e) in enumerate(overlay_entries, start=1):
            next_label = f"stage{idx_num}"
            filter_parts.append(
                f"[{cur_label}][{in_idx}:v]overlay=x=0:y=0:enable='between(t,{ov_s:.2f},{ov_e:.2f})':shortest=1[{next_label}]"
            )
            cur_label = next_label

        filter_parts.append(f"[{cur_label}]format=yuv420p[vout]")
        filter_complex = ";".join(filter_parts)

        args = [
            *inputs,
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
        ]
        if has_audio and not edit.mute_original:
            args.extend(["-map", "0:a?", "-c:a", "aac", "-b:a", "192k"])
        else:
            args.append("-an")

        args.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "19",
                "-movflags",
                "+faststart",
                str(out_p),
            ]
        )
        _run_ffmpeg(args, timeout=600)
        return out_p
    finally:
        for tf in temp_files:
            if tf.exists():
                tf.unlink(missing_ok=True)
