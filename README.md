# ClipCutter Pro Studio

An open-source, comment-surge and AI-assisted video clip cutter with a built-in **Quick & Pro Timeline Editor** and **One-Click YouTube/Instagram Publishing** for livestream VODs, YouTube videos, Twitch streams, and local recordings.

## Features
- **Comment Surge & Emoji Peak Detection**: Scans YouTube Live Chat Replay, timestamped YouTube comments, and Twitch VOD chat for message velocity spikes and reaction emojis (`😂`, `🤣`, `💀`, `🔥`, `KEKW`, `LUL`, `OMEGALUL`, `CLIP IT`).
- **Cross-Platform Twitch VOD Matching**: Searches Twitch for matching livestream VODs, downloads Twitch chat, and aligns timestamps with a live adjustable sync offset slider.
- **Funny Moments, New Finds & Hidden Details**: Combines chat surge, transcript semantic cues, and FFmpeg audio energy spikes (plus optional Gemini 2.5 Flash editorial review) to detect funny moments, discoveries, and hidden details—even on non-livestream or uploaded videos.
- **Step 2 — Preview & Approve First**: Inspect ranked timestamps on an interactive Surge Heatmap Timeline with instant scrubbing and trim handles before cutting any video.
- **Step 3 — On-the-Spot Editor (`⚡ Quick Edit` & `🎬 Pro Timeline`)**:
  - **Quick Edit**: Switch frames (`9:16` Shorts, `1:1`, `4:5`, `16:9`), apply **Blur**, **Black**, or custom color backgrounds, zoom/pan/round corners, add timed **Text Overlays**, and export MP4s via FFmpeg.
  - **Pro Timeline (NLE)**: Multi-track timeline (`V2 B-Roll / Text`, `V1 Main Clip`, `A1 Clip Audio`, `A2 SFX / Noises`) to split clips, cut out middle portions, insert local videos or photos in between clips, add Cutaway/PiP overlays, and mix sound effects.
- **Step 4 — Review, Auto-Suggest Description & Publish**: Download your final MP4 or upload directly to your connected **YouTube Shorts** (official OAuth 2.0 + Data API v3) or **Instagram Reels** (official Meta Graph API v21.0) page with an editable, auto-suggested title, description, hashtags, and COPPA/synthetic-media declarations.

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

## Connecting YouTube & Instagram (Optional Step 4)
- **YouTube**: Create a Google Cloud OAuth 2.0 Desktop/Web Client with **YouTube Data API v3** enabled, add `http://127.0.0.1:8765/api/social/youtube/callback` (matching your active port) as an authorized redirect URI, and enter your Client ID/Secret in **🔗 Channels**. All uploads default to `Private` and include COPPA (`selfDeclaredMadeForKids`) and synthetic-media disclosures.
- **Instagram**: Connect a Business/Creator account with `instagram_content_publish` permission in **🔗 Channels** (Meta's Graph API requires a public HTTPS URL such as a tunnel to fetch the rendered MP4).

## Optional Configuration
- See [.env.example](.env.example) for optional environment variables (`GEMINI_API_KEY`, `CLIP_CUTTER_PORT`, `CLIP_CUTTER_NO_BROWSER`).
- Everything works **100% locally without any API keys**. Adding a Gemini key (via `.env` or the **AI Key** modal) is strictly optional for enhanced viral titles, descriptions, and audio transcription of uncaptioned uploads.

## Running Tests
```bash
python -m pytest -v
```

## Legal, Platform Terms & Responsible Use Notice
- **Copyright & Rights**: Only download, clip, edit, or upload content that you own, have explicit permission from the rights holder to reuse, or that is legally permitted under applicable law (e.g., fair use / licensed content).
- **Platform Policies**: Users are responsible for complying with the [YouTube Terms of Service](https://www.youtube.com/t/terms), [Google Privacy Policy](https://policies.google.com/privacy), [Twitch Terms of Service](https://www.twitch.tv/p/legal/terms-of-service/), and [Instagram Terms of Use](https://help.instagram.com/581066165581870).
- **Zero Data Collection**: ClipCutter runs locally (`127.0.0.1`); OAuth tokens and media files never leave your machine except when you explicitly trigger an upload to YouTube or Instagram.

## Contributing & License
- Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).
- Security disclosures & OAuth privacy details: see [SECURITY.md](SECURITY.md).
- Licensed under the [MIT License](LICENSE).
