# ClipCutter Pro Studio

An open-source, comment-surge and AI-assisted video clip cutter with a built-in **On-the-Spot Shorts Editor** for livestream VODs, YouTube videos, Twitch streams, and local recordings.

## Features
- **Comment Surge & Emoji Peak Detection**: Scans YouTube Live Chat Replay, timestamped YouTube comments, and Twitch VOD chat for message velocity spikes and reaction emojis (`😂`, `🤣`, `💀`, `🔥`, `KEKW`, `LUL`, `OMEGALUL`, `CLIP IT`).
- **Cross-Platform Twitch VOD Matching**: Searches Twitch for matching livestream VODs, downloads Twitch chat, and aligns timestamps with a live adjustable sync offset slider.
- **Funny Moments, New Finds & Hidden Details**: Combines chat surge, transcript semantic cues, and FFmpeg audio energy spikes (plus optional Gemini 2.5 Flash editorial review) to detect funny moments, discoveries, and hidden details—even on non-livestream or uploaded videos.
- **Preview & Approve First**: Inspect ranked timestamps on an interactive Surge Heatmap Timeline with instant scrubbing and trim handles before cutting any video.
- **On-the-Spot Studio Editor**: Real-time 60fps Canvas2D editor to switch frames (`9:16` Shorts, `1:1`, `4:5`, `16:9`), apply **Blur**, **Black**, or custom color backgrounds, zoom/pan/round corners, add timed multi-layer **Text Overlays**, and export MP4s via FFmpeg.

## Prerequisites
- **Python 3.10+** (Python 3.12 or 3.13 recommended; Python 3.14 is also supported via automatic `yt-dlp` live-chat fallback). When installing Python on Windows, check **"Add Python to PATH"** (or keep the Windows `py` launcher enabled).
- Internet access on first run to install packages and when analyzing YouTube or Twitch links (FFmpeg is bundled automatically via `imageio-ffmpeg` — no separate FFmpeg install needed).

## One-Click Start (Windows ZIP Download)
1. Download and extract the ZIP from GitHub (**Code → Download ZIP**).
2. Double-click **`start.bat`**:
   - Automatically finds Python and creates a local `.venv` folder inside the project.
   - Checks whether required packages from `requirements.txt` are already installed inside `.venv`, installs any missing packages (skipping what is already installed on subsequent launches), and opens **ClipCutter Pro Studio** in your browser.

## Manual Installation (Windows / macOS / Linux)
```bash
git clone https://github.com/sage2603/Clipper.git
cd Clipper
pip install -r requirements.txt
python main.py
```

`python main.py` automatically selects a free local port (starting at `8765`, avoiding `8000` conflicts) and opens **ClipCutter Pro Studio** in your browser once ready.

## Optional Configuration
- See [.env.example](.env.example) for optional environment variables (`GEMINI_API_KEY`, `CLIP_CUTTER_PORT`, `CLIP_CUTTER_NO_BROWSER`).
- Everything works **100% locally without any API keys**. Adding a Gemini key (via `.env` or the **AI Key** modal) is strictly optional for enhanced viral titles and audio transcription of uncaptioned uploads.

## Running Tests
```bash
python -m pytest -v
```

## Responsible Use Notice
This tool is intended for editing your own streams/videos or content you have permission to clip and transform. Users are responsible for complying with YouTube, Twitch, and applicable copyright/platform terms of service.

## Contributing & License
- Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).
- Security disclosures: see [SECURITY.md](SECURITY.md).
- Licensed under the [MIT License](LICENSE).
