# Contributing to ClipCutter Pro Studio

Contributions, bug reports, and feature ideas are welcome!

## Local Development Setup

```bash
git clone https://github.com/sage2603/Clipper.git
cd Clipper
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

## Running Tests

Always run the full test suite before opening a pull request:

```bash
python -m pytest -v
```

## Pull Request Guidelines

1. Keep `workspace_data/`, media files, and `.env` out of commits (`.gitignore` already excludes them).
2. Add or update unit/integration tests in `tests/` when changing highlight scoring, Twitch matching, or FFmpeg rendering.
3. Keep PRs focused and include a short description of what changed and how it was tested.
