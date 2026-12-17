import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from config import TEMP_DIR, get_ffmpeg_exe
from main import app
from services.ffmpeg_service import probe_video


def _create_synthetic_video(out_path: Path, duration: int = 24) -> Path:
    """Create a 24s 1280x720 test MP4 with a loud audio tone spike at 10s-14s."""
    exe = get_ffmpeg_exe()
    cmd = [
        exe,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={duration}:size=1280x720:rate=24",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        "-af",
        "volume='if(between(t,10,14),1.0,0.08)':eval=frame",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return out_path


def test_full_upload_preview_cut_and_studio_export(tmp_path: Path):
    client = TestClient(app)
    src_vid = _create_synthetic_video(tmp_path / "sample_stream.mp4", duration=24)

    srt_content = (
        "1\n00:00:02,000 --> 00:00:06,000\nWalking around the map.\n\n"
        "2\n00:00:10,000 --> 00:00:15,000\nWait what?! No way! Hidden easter egg just found 😂\n"
    )

    with src_vid.open("rb") as vf:
        resp = client.post(
            "/api/analyze/upload",
            files={
                "video": ("sample_stream.mp4", vf, "video/mp4"),
                "subtitle": ("sample.srt", srt_content.encode("utf-8"), "text/plain"),
            },
            data={
                "title": "Integration Test Stream",
                "clip_mode": "shorts",
                "max_clip_duration": "58",
            },
        )
    assert resp.status_code == 200, resp.text
    project_id = resp.json()["id"]

    # Wait for background task completion
    proj = None
    for _ in range(30):
        r = client.get(f"/api/projects/{project_id}")
        assert r.status_code == 200
        proj = r.json()
        if proj["status"] in ("ready", "error"):
            break
        time.sleep(0.3)

    assert proj is not None
    assert proj["status"] == "ready", proj.get("status_message")
    assert len(proj["highlights"]) >= 1
    hl = proj["highlights"][0]
    assert hl["duration"] <= 58.0

    # Stage 2 -> Approve & Cut
    cut_resp = client.post(
        f"/api/projects/{project_id}/approve-cut",
        json={"highlight_ids": [hl["id"]], "custom_ranges": {hl["id"]: [6.0, 18.0]}},
    )
    assert cut_resp.status_code == 200, cut_resp.text
    cut_proj = cut_resp.json()
    cut_hl = next(h for h in cut_proj["highlights"] if h["id"] == hl["id"])
    assert cut_hl["clipped"] is True
    assert cut_hl["clip_url"].startswith("/media/clips/")

    # Stage 3 -> Edit on the spot (9:16 Blur + Text Overlay) & Export
    edit_spec = {
        "aspect_ratio": "9:16",
        "background_mode": "blur",
        "blur_strength": 20,
        "bg_dim": 0.3,
        "video_scale": 1.0,
        "video_offset_x": 0.0,
        "video_offset_y": 0.0,
        "corner_radius": 20,
        "trim_start": 1.0,
        "trim_end": 9.0,
        "mute_original": False,
        "text_overlays": [
            {
                "id": "t1",
                "text": "HIDDEN EASTER EGG",
                "x": 0.5,
                "y": 0.15,
                "font_family": "Impact",
                "font_size": 52,
                "color": "#FFFFFF",
                "stroke_color": "#000000",
                "stroke_width": 4,
                "bg_enabled": True,
                "bg_color": "#000000",
                "bg_opacity": 0.6,
                "start_time": 0.0,
                "end_time": 9.0,
                "align": "center",
            }
        ],
    }

    exp_resp = client.post(
        f"/api/projects/{project_id}/clips/{hl['id']}/export",
        json=edit_spec,
    )
    assert exp_resp.status_code == 200, exp_resp.text
    exp = exp_resp.json()
    assert exp["aspect_ratio"] == "9:16"
    assert exp["background_mode"] == "blur"

    exported_file = Path("workspace_data/exports") / exp["filename"]
    assert exported_file.exists()
    meta = probe_video(exported_file)
    assert meta["width"] == 1080
    assert meta["height"] == 1920
    assert 7.0 <= meta["duration"] <= 9.0

    # Also test Black background 1:1 export
    edit_spec["aspect_ratio"] = "1:1"
    edit_spec["background_mode"] = "black"
    exp_resp_black = client.post(
        f"/api/projects/{project_id}/clips/{hl['id']}/export",
        json=edit_spec,
    )
    assert exp_resp_black.status_code == 200, exp_resp_black.text
    exp_black = exp_resp_black.json()
    meta_black = probe_video(Path("workspace_data/exports") / exp_black["filename"])
    assert meta_black["width"] == 1080
    assert meta_black["height"] == 1080

    # Cleanup test project artifacts
    del_resp = client.delete(f"/api/projects/{project_id}")
    assert del_resp.status_code == 200
