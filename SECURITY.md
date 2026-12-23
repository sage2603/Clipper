# Security & Privacy Policy

## Reporting a Vulnerability

If you discover a security vulnerability in this repository, please **do not** open a public issue. Instead, report it privately via GitHub's **Security Advisories** tab on this repository (`Security -> Advisories -> Report a vulnerability`).

## Privacy, OAuth Tokens & API Keys

- **Local-only processing & storage**: Uploaded videos, cut clips, exported MP4s, and project metadata stay locally inside `workspace_data/` (excluded from Git via `.gitignore`). This app sends **zero** telemetry or analytics to any third-party server.
- **Google / YouTube OAuth 2.0**: When you connect a YouTube channel in Step 4, you use your own Google Cloud OAuth Client ID/Secret with minimal scopes (`youtube.upload`, `youtube.readonly`). OAuth tokens are stored exclusively on your local machine in `workspace_data/social_auth.json` (gitignored) and used only when you explicitly click **Upload**. You can disconnect locally or revoke access anytime at https://myaccount.google.com/permissions.
- **Instagram Graph API**: Uses official Meta Graph API v21.0 Business/Creator credentials (`instagram_content_publish`) stored only locally in `workspace_data/social_auth.json`.
- **Optional Gemini API Key**: Stored only in your browser's `localStorage` (or local `.env`) and sent only when you run an analysis or caption suggestion. Never commit `.env` or `workspace_data/`.
- **Local-only server**: By default, `main.py` binds exclusively to `127.0.0.1` so it is not exposed on your local network or the public internet.
