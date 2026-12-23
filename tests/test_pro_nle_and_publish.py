import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from config import SOCIAL_AUTH_FILE, get_ffmpeg_exe
from main import app
from services.ffmpeg_service import probe_video


def _make_mp4(out_path: Path, duration: int = 12, color: str = "testsrc") -> Path:
    exe = get_ffmpeg_exe()
    cmd = [
        exe,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"{color}=duration={duration}:size=640x360:rate=24",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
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


def test_pro_nle_middle_cut_broll_sfx_and_publish_apis(tmp_path: Path):
    client = TestClient(app)

    # 1. Starter SFX endpoint
    sfx_resp = client.get("/api/sfx")
    assert sfx_resp.status_code == 200
    sfx_list = sfx_resp.json()
    assert len(sfx_list) >= 4
    boom = sfx_list[0]

    # 2. Upload 12s test video & analyze
    src_vid = _make_mp4(tmp_path / "pro_source.mp4", duration=12)
    with src_vid.open("rb") as vf:
        up = client.post(
            "/api/analyze/upload",
            files={"video": ("pro_source.mp4", vf, "video/mp4")},
            data={"title": "Pro NLE Test", "clip_mode": "shorts", "max_clip_duration": "58"},
        )
    assert up.status_code == 200
    pid = up.json()["id"]

    for _ in range(30):
        r = client.get(f"/api/projects/{pid}")
        proj = r.json()
        if proj["status"] in ("ready", "error"):
            break
        time.sleep(0.25)
    assert proj["status"] == "ready"
    hl = proj["highlights"][0]

    # Cut full 10s source clip [0..10]
    cut_r = client.post(
        f"/api/projects/{pid}/approve-cut",
        json={"highlight_ids": [hl["id"]], "custom_ranges": {hl["id"]: [0.0, 10.0]}},
    )
    assert cut_r.status_code == 200

    # 3. Upload extra B-roll video asset to project
    broll_vid = _make_mp4(tmp_path / "broll.mp4", duration=4, color="smptebars")
    with broll_vid.open("rb") as bf:
        ast_r = client.post(
            f"/api/projects/{pid}/assets",
            files={"file": ("broll.mp4", bf, "video/mp4")},
            data={"kind": "video"},
        )
    assert ast_r.status_code == 200
    broll_asset = ast_r.json()
    assert broll_asset["kind"] == "video"

    # 4. Pro Export: keep [0..3] and [6..10] (removing middle 3..6s => ~7.0s output!)
    #    + V2 cutaway B-roll at 1.0s + A2 Vine Boom SFX at 1.5s
    pro_edit = {
        "aspect_ratio": "9:16",
        "background_mode": "blur",
        "blur_strength": 18,
        "bg_dim": 0.3,
        "video_scale": 1.0,
        "video_offset_x": 0.0,
        "video_offset_y": 0.0,
        "corner_radius": 12,
        "trim_start": 0.0,
        "trim_end": 10.0,
        "mute_original": False,
        "main_audio_volume": 0.9,
        "text_overlays": [],
        "segments": [
            {"id": "s1", "source_start": 0.0, "source_end": 3.0},
            {"id": "s2", "source_start": 6.0, "source_end": 10.0},
        ],
        "video_overlays": [
            {
                "id": "v1",
                "asset_id": broll_asset["id"],
                "name": "broll",
                "timeline_start": 1.0,
                "source_start": 0.0,
                "duration": 2.0,
                "mode": "cutaway",
                "mute_audio": True,
            }
        ],
        "audio_overlays": [
            {
                "id": "a1",
                "asset_id": boom["id"],
                "name": boom["name"],
                "timeline_start": 1.5,
                "source_start": 0.0,
                "duration": 1.0,
                "volume": 1.2,
            }
        ],
    }

    exp_r = client.post(f"/api/projects/{pid}/clips/{hl['id']}/export", json=pro_edit)
    assert exp_r.status_code == 200, exp_r.text
    exp = exp_r.json()
    meta = probe_video(Path("workspace_data/exports") / exp["filename"])
    assert meta["width"] == 1080
    assert meta["height"] == 1920
    assert meta["has_audio"] is True
    assert 6.5 <= meta["duration"] <= 7.5

    # 5. Caption suggestion API
    sug_yt = client.post(
        f"/api/projects/{pid}/suggest-caption",
        json={"clip_id": hl["id"], "platform": "youtube"},
    )
    assert sug_yt.status_code == 200
    assert "#shorts" in sug_yt.json()["title"].lower() or len(sug_yt.json()["tags"]) > 0
    assert sug_yt.json()["description"].strip() != ""

    sug_ig = client.post(
        f"/api/projects/{pid}/suggest-caption",
        json={"clip_id": hl["id"], "platform": "instagram"},
    )
    assert sug_ig.status_code == 200
    assert "reels" in [t.lower() for t in sug_ig.json()["tags"]]

    # 6. Social status & connect/disconnect smoke check (preserve/cleanup auth file)
    had_auth = SOCIAL_AUTH_FILE.exists()
    orig_auth = SOCIAL_AUTH_FILE.read_text(encoding="utf-8") if had_auth else None
    try:
        ig_conn = client.post(
            "/api/social/instagram/connect",
            json={"ig_user_id": "12345", "access_token": "tok_test", "username": "testcreator"},
        )
        assert ig_conn.status_code == 200
        st = client.get("/api/social/status").json()
        assert st["instagram"]["connected"] is True
        assert st["instagram"]["username"] == "testcreator"

        disc = client.post("/api/social/instagram/disconnect")
        assert disc.status_code == 200
        assert disc.json()["instagram"]["connected"] is False
    finally:
        if had_auth and orig_auth is not None:
            SOCIAL_AUTH_FILE.write_text(orig_auth, encoding="utf-8")
        elif SOCIAL_AUTH_FILE.exists():
            SOCIAL_AUTH_FILE.unlink(missing_ok=True)

    # Cleanup test project
    assert client.delete(f"/api/projects/{pid}").status_code == 200


def test_insert_photo_and_mixed_res_video_between_clips(tmp_path: Path):
    """Verify splitting a clip and inserting a portrait B-roll video + PNG photo between segments."""
    from PIL import Image

    client = TestClient(app)
    src_vid = _make_mp4(tmp_path / "main_16x9.mp4", duration=10)
    with src_vid.open("rb") as vf:
        up = client.post(
            "/api/analyze/upload",
            files={"video": ("main_16x9.mp4", vf, "video/mp4")},
            data={"title": "Insert Between Test", "clip_mode": "shorts", "max_clip_duration": "58"},
        )
    assert up.status_code == 200
    pid = up.json()["id"]

    for _ in range(30):
        proj = client.get(f"/api/projects/{pid}").json()
        if proj["status"] in ("ready", "error"):
            break
        time.sleep(0.25)
    assert proj["status"] == "ready"
    hl = proj["highlights"][0]

    assert client.post(
        f"/api/projects/{pid}/approve-cut",
        json={"highlight_ids": [hl["id"]], "custom_ranges": {hl["id"]: [0.0, 9.0]}},
    ).status_code == 200

    # Create a portrait 480x854 video WITHOUT audio + a PNG photo
    exe = get_ffmpeg_exe()
    portrait_vid = tmp_path / "portrait_silent.mp4"
    subprocess.run(
        [
            exe, "-y", "-f", "lavfi", "-i", "smptebars=duration=3:size=480x854:rate=60",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(portrait_vid),
        ],
        capture_output=True, check=True, timeout=60,
    )
    photo_path = tmp_path / "meme_photo.png"
    Image.new("RGB", (800, 600), (220, 40, 80)).save(photo_path, "PNG")

    with portrait_vid.open("rb") as pv:
        ast_vid = client.post(
            f"/api/projects/{pid}/assets",
            files={"file": ("portrait_silent.mp4", pv, "video/mp4")},
        ).json()
    with photo_path.open("rb") as ph:
        ast_img = client.post(
            f"/api/projects/{pid}/assets",
            files={"file": ("meme_photo.png", ph, "image/png")},
        ).json()

    assert ast_vid["kind"] == "video"
    assert ast_img["kind"] == "image"

    # V1 sequence: [Main 0..2] -> [Portrait Video 0..2] -> [Photo 0..2] -> [Main 6..9] = ~9.0s
    # + V2 Photo PiP at 0.5s for 1.5s
    edit = {
        "aspect_ratio": "9:16",
        "background_mode": "black",
        "corner_radius": 0,
        "segments": [
            {"id": "seg1", "source_start": 0.0, "source_end": 2.0},
            {"id": "seg_ins_vid", "asset_id": ast_vid["id"], "source_start": 0.0, "source_end": 2.0},
            {"id": "seg_ins_img", "asset_id": ast_img["id"], "source_start": 0.0, "source_end": 2.0},
            {"id": "seg2", "source_start": 6.0, "source_end": 9.0},
        ],
        "video_overlays": [
            {
                "id": "v_img_pip",
                "asset_id": ast_img["id"],
                "name": "meme_photo",
                "timeline_start": 0.5,
                "source_start": 0.0,
                "duration": 1.2,
                "mode": "pip",
                "mute_audio": True,
            }
        ],
    }

    exp_r = client.post(f"/api/projects/{pid}/clips/{hl['id']}/export", json=edit)
    assert exp_r.status_code == 200, exp_r.text
    meta = probe_video(Path("workspace_data/exports") / exp_r.json()["filename"])
    assert meta["width"] == 1080
    assert meta["height"] == 1920
    assert meta["has_audio"] is True
    assert 8.3 <= meta["duration"] <= 9.6

    assert client.delete(f"/api/projects/{pid}").status_code == 200
