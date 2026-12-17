# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in this repository, please **do not** open a public issue. Instead, report it privately via GitHub's **Security Advisories** tab on this repository (`Security -> Advisories -> Report a vulnerability`).

## Privacy & API Keys

- **No telemetry or cloud storage**: Uploaded videos, cut clips, exported MP4s, and project metadata stay locally inside `workspace_data/` (gitignored by default).
- **Optional Gemini API Key**: If provided via the UI Settings modal, the key is stored only in your browser's `localStorage` and forwarded only when you run an analysis job. Never commit `.env` files containing real keys.
- **Local-only server**: By default, `main.py` binds exclusively to `127.0.0.1` so it is not exposed on your local network or the public internet.
