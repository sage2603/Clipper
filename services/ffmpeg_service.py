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

from config import SFX_DIR, TEMP_DIR, get_ffmpeg_exe, resolve_font_path
from models import AspectPreset, ClipEditSpec, TextOverlay, VideoSegment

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


def ensure_builtin_sfx_pack() -> list[dict]:
    """Generate a starter pack of crisp WAV sound effects inside workspace_data/assets/sfx/."""
    sr = 44100
    specs = [
        ("sfx_boom", "Vine Boom", "vine_boom.wav", 1.15),
        ("sfx_pop", "Pop / Bubble", "pop_sfx.wav", 0.22),
        ("sfx_whoosh", "Whoosh Transition", "whoosh.wav", 0.55),
        ("sfx_beep", "Censor Beep", "censor_beep.wav", 0.70),
    ]
    out: list[dict] = []
    for asset_id, name, fname, dur in specs:
        fpath = SFX_DIR / fname
        if not fpath.exists():
            n = int(sr * dur)
            t = np.linspace(0.0, dur, n, endpoint=False)
            if asset_id == "sfx_boom":
                freq = 120.0 * np.exp(-4.2 * t) + 38.0
                phase = 2.0 * np.pi * np.cumsum(freq) / sr
                sig = np.sin(phase) * np.exp(-2.8 * t) * 0.85
            elif asset_id == "sfx_pop":
                freq = 280.0 + 950.0 * (t / max(dur, 0.01))
                phase = 2.0 * np.pi * np.cumsum(freq) / sr
                sig = np.sin(phase) * np.exp(-14.0 * t) * 0.75
            elif asset_id == "sfx_whoosh":
                rng = np.random.default_rng(42)
                noise = rng.normal(0.0, 1.0, n)
                env = np.sin(np.pi * t / dur) ** 2
                # Simple moving-average lowpass sweep feel
                kernel = np.ones(18) / 18.0
                sig = np.convolve(noise, kernel, mode="same") * env * 0.7
            else:
                sig = np.sin(2.0 * np.pi * 1000.0 * t) * 0.45
                fade = min(400, n // 6)
                sig[:fade] *= np.linspace(0.0, 1.0, fade)
                sig[-fade:] *= np.linspace(1.0, 0.0, fade)

            pcm = np.clip(sig * 32767.0, -32767.0, 32767.0).astype(np.int16)
            with wave.open(str(fpath), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm.tobytes())

        out.append(
            {
                "id": asset_id,
                "kind": "audio",
                "name": name,
                "filename": fname,
                "url": f"/media/assets/sfx/{fname}",
                "duration": dur,
                "is_builtin": True,
            }
        )
    return out


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def _is_image_file(p: Path) -> bool:
    return p.suffix.lower() in IMAGE_EXTS


def _assemble_segments(
    src_p: Path,
    segments: list[VideoSegment],
    orig_meta: dict,
    asset_paths: dict[str, Path],
    out_path: Path,
) -> Path:
    """
    Concatenate kept V1 timeline segments (removing cut middle portions)
    and any inserted video or photo segments seamlessly, normalizing resolution, FPS, and audio.
    """
    target_w = max(2, int(orig_meta["width"]) // 2 * 2)
    target_h = max(2, int(orig_meta["height"]) // 2 * 2)
    src_dur = max(0.5, float(orig_meta["duration"]))
    src_has_audio = bool(orig_meta["has_audio"])

    inputs: list[str] = ["-i", str(src_p)]
    asset_input_map: dict[str, tuple[int, dict, bool]] = {}
    next_in = 1

    valid: list[tuple[int, float, float, bool, bool]] = []
    for seg in segments:
        if seg.asset_id and seg.asset_id in asset_paths and asset_paths[seg.asset_id].exists():
            ap = asset_paths[seg.asset_id]
            is_img = _is_image_file(ap)
            if seg.asset_id not in asset_input_map:
                if is_img:
                    # For looped image, pass max duration needed across segments
                    inputs.extend(["-loop", "1", "-t", "120", "-i", str(ap)])
                    meta_a = probe_video(ap)
                    asset_input_map[seg.asset_id] = (next_in, meta_a, True)
                else:
                    inputs.extend(["-i", str(ap)])
                    meta_a = probe_video(ap)
                    asset_input_map[seg.asset_id] = (next_in, meta_a, False)
                next_in += 1

            in_idx, meta_a, is_img = asset_input_map[seg.asset_id]
            max_d = 120.0 if is_img else max(0.5, float(meta_a.get("duration") or 10.0))
            s = max(0.0, min(max_d - 0.1, float(seg.source_start)))
            e = max(s + 0.1, min(max_d, float(seg.source_end)))
            valid.append((in_idx, s, e, False if is_img else bool(meta_a.get("has_audio")), is_img))
        else:
            s = max(0.0, min(src_dur - 0.1, float(seg.source_start)))
            e = max(s + 0.1, min(src_dur, float(seg.source_end)))
            valid.append((0, s, e, src_has_audio, False))

    if not valid:
        raise ValueError("At least one video segment is required to render.")

    filter_parts: list[str] = []
    concat_inputs: list[str] = []
    for i, (in_idx, s, e, seg_has_audio, is_img) in enumerate(valid):
        dur = e - s
        if is_img:
            filter_parts.append(
                f"[{in_idx}:v]trim=duration={dur:.3f},setpts=PTS-STARTPTS,"
                f"fps=30,scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
                f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p[v{i}]"
            )
        else:
            filter_parts.append(
                f"[{in_idx}:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS,"
                f"fps=30,scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
                f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p[v{i}]"
            )

        if seg_has_audio:
            filter_parts.append(
                f"[{in_idx}:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS,"
                f"aresample=44100,aformat=channel_layouts=stereo[a{i}]"
            )
        else:
            filter_parts.append(f"anullsrc=r=44100:cl=stereo:d={dur:.3f}[a{i}]")
        concat_inputs.append(f"[v{i}][a{i}]")

    filter_parts.append(f"{''.join(concat_inputs)}concat=n={len(valid)}:v=1:a=1[vout][aout]")
    _run_ffmpeg(
        [
            *inputs,
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(out_path),
        ],
        timeout=300,
    )
    return out_path


def render_edited_clip(
    source_clip_path: str | Path,
    edit: ClipEditSpec,
    out_path: str | Path,
    asset_paths: Optional[dict[str, Path]] = None,
) -> Path:
    """
    Render the edited clip with exact aspect frame, black/blur/color background,
    scale/pan/rounded corners, multi-segment middle-cut assembly, V2 video overlays,
    A2 SFX/noise audio mixes, and timed text overlay PNG layers.
    """
    src_p = Path(source_clip_path)
    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    asset_paths = asset_paths or {}

    temp_files: list[Path] = []
    try:
        orig_meta = probe_video(src_p)
        orig_dur = max(0.5, float(orig_meta["duration"]))
        orig_has_audio = bool(orig_meta["has_audio"])

        # Step A: If V1 segments are specified (split & middle-cut or inserted B-roll/photos), assemble them first
        work_src = src_p
        if edit.segments:
            assembled = TEMP_DIR / f"assembled_{uuid.uuid4().hex[:10]}.mp4"
            _assemble_segments(src_p, edit.segments, orig_meta, asset_paths, assembled)
            temp_files.append(assembled)
            work_src = assembled
            meta = probe_video(work_src)
            src_dur = max(0.5, float(meta["duration"]))
            trim_start = 0.0
            trim_end = src_dur
        else:
            meta = orig_meta
            src_dur = orig_dur
            trim_start = max(0.0, min(src_dur - 0.5, float(edit.trim_start)))
            trim_end = float(edit.trim_end) if edit.trim_end is not None else src_dur
            trim_end = max(trim_start + 0.5, min(src_dur, trim_end))

        src_w = max(2, int(meta["width"]))
        src_h = max(2, int(meta["height"]))
        has_audio = bool(meta["has_audio"])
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

        inputs: list[str] = [
            "-ss",
            f"{trim_start:.3f}",
            "-t",
            f"{render_dur:.3f}",
            "-i",
            str(work_src),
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

        # V2 Extra Video / Photo Overlays (cutaway or PiP)
        v_overlay_entries: list[tuple[int, object, dict, bool]] = []
        for vov in edit.video_overlays:
            ap = asset_paths.get(vov.asset_id)
            if not ap or not ap.exists():
                continue
            is_img = _is_image_file(ap)
            vov_meta = probe_video(ap)
            if is_img:
                inputs.extend(["-loop", "1", "-t", f"{max(0.5, float(vov.duration)):.3f}", "-i", str(ap)])
                vov_meta["has_audio"] = False
            else:
                inputs.extend(["-i", str(ap)])
            v_overlay_entries.append((next_idx, vov, vov_meta, is_img))
            next_idx += 1

        # A2 Extra Audio / SFX Overlays
        a_overlay_entries: list[tuple[int, object]] = []
        for aov in edit.audio_overlays:
            ap = asset_paths.get(aov.asset_id)
            if not ap or not ap.exists():
                continue
            inputs.extend(["-i", str(ap)])
            a_overlay_entries.append((next_idx, aov))
            next_idx += 1

        # Text Overlay PNGs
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

        # Composite V1 foreground onto background
        filter_parts.append(f"[bg][fg]overlay=x={pos_x}:y={pos_y}:shortest=1[stage0]")
        cur_label = "stage0"
        stage_num = 1

        # Composite V2 extra video/photo overlays
        for in_idx, vov, vov_meta, is_img in v_overlay_entries:
            t_start = max(0.0, float(vov.timeline_start))
            t_dur = max(0.1, min(render_dur - t_start, float(vov.duration)))
            if t_dur <= 0.05 or t_start >= render_dur:
                continue
            t_end = t_start + t_dur
            s_start = 0.0 if is_img else max(0.0, float(vov.source_start))
            s_end = t_dur if is_img else s_start + t_dur
            vov_label = f"vov_{stage_num}"
            next_label = f"stage{stage_num}"

            trim_expr = (
                f"trim=duration={t_dur:.3f},setpts=PTS-STARTPTS+{t_start:.3f}/TB"
                if is_img
                else f"trim=start={s_start:.3f}:end={s_end:.3f},setpts=PTS-STARTPTS+{t_start:.3f}/TB"
            )

            if vov.mode == "pip":
                pip_w = max(40, int(round(canvas_w * float(vov.pip_scale) / 2.0)) * 2)
                aspect = max(0.2, float(vov_meta["height"]) / max(1, float(vov_meta["width"])))
                pip_h = max(40, int(round(pip_w * aspect / 2.0)) * 2)
                px = int(round(float(vov.pip_x) * canvas_w - pip_w / 2.0))
                py = int(round(float(vov.pip_y) * canvas_h - pip_h / 2.0))
                filter_parts.append(
                    f"[{in_idx}:v]{trim_expr},scale={pip_w}:{pip_h},format=rgba[{vov_label}]"
                )
                filter_parts.append(
                    f"[{cur_label}][{vov_label}]overlay=x={px}:y={py}:enable='between(t,{t_start:.3f},{t_end:.3f})':eof_action=pass[{next_label}]"
                )
            else:
                filter_parts.append(
                    f"[{in_idx}:v]{trim_expr},"
                    f"scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase,"
                    f"crop={canvas_w}:{canvas_h},format=rgba[{vov_label}]"
                )
                filter_parts.append(
                    f"[{cur_label}][{vov_label}]overlay=x=0:y=0:enable='between(t,{t_start:.3f},{t_end:.3f})':eof_action=pass[{next_label}]"
                )
            cur_label = next_label
            stage_num += 1

        # Composite Text Overlays on top of V1+V2
        for in_idx, ov_s, ov_e in overlay_entries:
            next_label = f"stage{stage_num}"
            filter_parts.append(
                f"[{cur_label}][{in_idx}:v]overlay=x=0:y=0:enable='between(t,{ov_s:.2f},{ov_e:.2f})':shortest=1[{next_label}]"
            )
            cur_label = next_label
            stage_num += 1

        filter_parts.append(f"[{cur_label}]format=yuv420p[vout]")

        # Audio Track Mixing (A1 main + A2 SFX/noises + optional V2 overlay audio)
        audio_labels: list[str] = []
        extra_audio_exists = bool(a_overlay_entries) or any(
            not vov.mute_audio and bool(vov_meta.get("has_audio")) for _, vov, vov_meta, _ in v_overlay_entries
        )

        if has_audio and not edit.mute_original:
            vol = max(0.0, float(edit.main_audio_volume))
            filter_parts.append(f"[0:a]aresample=44100,aformat=channel_layouts=stereo,volume={vol:.2f}[a_base]")
            audio_labels.append("[a_base]")
        elif extra_audio_exists:
            filter_parts.append(f"anullsrc=r=44100:cl=stereo:d={render_dur:.3f}[a_base]")
            audio_labels.append("[a_base]")

        a_idx = 0
        for in_idx, aov in a_overlay_entries:
            t_start = max(0.0, float(aov.timeline_start))
            t_dur = max(0.1, min(render_dur - t_start, float(aov.duration)))
            if t_dur <= 0.05 or t_start >= render_dur:
                continue
            s_start = max(0.0, float(aov.source_start))
            s_end = s_start + t_dur
            delay_ms = int(round(t_start * 1000.0))
            alabel = f"a_sfx_{a_idx}"
            filter_parts.append(
                f"[{in_idx}:a]atrim=start={s_start:.3f}:end={s_end:.3f},asetpts=PTS-STARTPTS,"
                f"aresample=44100,aformat=channel_layouts=stereo,volume={float(aov.volume):.2f},"
                f"adelay={delay_ms}|{delay_ms}[{alabel}]"
            )
            audio_labels.append(f"[{alabel}]")
            a_idx += 1

        for in_idx, vov, vov_meta, _ in v_overlay_entries:
            if vov.mute_audio or not vov_meta.get("has_audio"):
                continue
            t_start = max(0.0, float(vov.timeline_start))
            t_dur = max(0.1, min(render_dur - t_start, float(vov.duration)))
            if t_dur <= 0.05 or t_start >= render_dur:
                continue
            s_start = max(0.0, float(vov.source_start))
            s_end = s_start + t_dur
            delay_ms = int(round(t_start * 1000.0))
            alabel = f"a_vov_{a_idx}"
            filter_parts.append(
                f"[{in_idx}:a]atrim=start={s_start:.3f}:end={s_end:.3f},asetpts=PTS-STARTPTS,"
                f"aresample=44100,aformat=channel_layouts=stereo,adelay={delay_ms}|{delay_ms}[{alabel}]"
            )
            audio_labels.append(f"[{alabel}]")
            a_idx += 1

        has_final_audio = len(audio_labels) > 0
        if len(audio_labels) == 1:
            filter_parts.append(f"{audio_labels[0]}acopy[aout]")
        elif len(audio_labels) > 1:
            filter_parts.append(
                f"{''.join(audio_labels)}amix=inputs={len(audio_labels)}:duration=first:dropout_transition=0:normalize=0[aout]"
            )

        filter_complex = ";".join(filter_parts)

        args = [
            *inputs,
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
        ]
        if has_final_audio:
            args.extend(["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"])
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
