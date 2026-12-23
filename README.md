# DigiTwin — Self-Hosted Digital Twin Personal OS

[![DigiTwin CI](https://github.com/vzz95900/DigiTwin/actions/workflows/ci.yml/badge.svg)](https://github.com/vzz95900/DigiTwin/actions/workflows/ci.yml)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-Render-111114?style=flat&logo=render)](https://digitwin-ireo.onrender.com)

> **Live App:** https://digitwin-ireo.onrender.com *(Click **Explore Live Demo** for instant 120-day sandbox access — no signup required!)*

**DigiTwin** is a privacy-first, self-hosted **Django 5.2** platform with a minimalist graphite command center that connects your everyday apps—email receipts, calendars, coding activity, music, browsing, maps, and bank statements—into one searchable timeline, uncovers **statistically verified behavioral correlations**, answers questions via **hybrid RAG (Gemini 2.5 Flash / Ollama / offline grounded)**, generates **Weekly Briefing & Roast Reports**, and executes **safe declarative automation rules**.

> **Stack:** Python 3.12 · Django 5.2 · PostgreSQL / `pgvector` (SQLite in local dev) · Pandas · SciPy · scikit-learn · HTMX · Plotly · Celery + Beat · Gunicorn + WhiteNoise · Docker · Render Blueprint · GitHub Actions CI

---

## Core Features

### Multi-App Data Ingestion (`apps/connectors`)
Every connector implements the same `BaseConnector` adapter contract with **deterministic SHA-256 deduplication**, **lossless `raw_payload` retention**, **Fernet-encrypted credentials at rest**, and `IngestionRun` audit logging.

| App / Source | Mode | Data Captured |
|---|---|---|
| **Gmail Receipts** | Google OAuth 2.0 | Auto-extracts `₹` / `$` amounts & merchant tags from Swiggy, Zomato, Uber, Amazon, Netflix, etc. |
| **Google Calendar (Live)** | Google OAuth 2.0 | Past 90 days of meetings, durations & deep-work blocks (with refresh-token auto-renewal) |
| **Spotify** | Spotify OAuth 2.0 | Recently played tracks, artists, durations & late-night listening flags |
| **GitHub** | Public / PAT REST API v3 | Commits & pull requests deduplicated by SHA |
| **WakaTime** | Encrypted API Key | Daily coding hours, top languages & active projects |
| **Bank & Card CSV** | File Upload / CLI | Expenses, income & automatic merchant categorization |
| **Calendar (`.ics`)** | File Upload | Pure-Python RFC 5545 parser (folded lines, UTC, `TZID`, `DURATION`) |
| **Chrome / Edge History** | JSON / SQLite Upload | Productive vs. rabbit-hole domains + late-night browsing detection |
| **Google Maps Timeline** | JSON Upload | Both Takeout `timelineObjects` & on-device `semanticSegments` |
| **YouTube Watch History** | JSON Upload | Takeout `watch-history.json` channels & late-night watching |
| **Custom Webhooks** | HMAC-SHA256 API | Constant-time signature verification (`X-DigiTwin-Signature`) for Shortcuts/Tasker/scripts |
| **Manual Check-In** | Quick `+ Log Activity` | Fast 5-second dashboard logging |

### Intelligence, Automation & UX
- **Command Center (`/`):** Personal activity feed, `+ Log Activity` quick-add, connected apps panel, HTMX `30D / 90D / 120D / All` switcher, and 4 dark-themed interactive Plotly charts with SciPy OLS trendlines.
- **Insights Engine (`/insights/`):** Same-day & lag-1 Pearson correlations, Welch's t-test threshold comparisons (`n ≥ 14`, `p < 0.05`), 21-day rolling z-score anomaly detection, and a monochrome correlation heatmap. Preserves user Saved/Dismissed state across recomputations.
- **Ask My Twin (`Ctrl+K` Floating Popup + `/memory/`):** Hybrid retrieval (`0.65 × TF-IDF n-gram cosine + 0.35 × keyword overlap`) + **Google Gemini 2.5 Flash** (via `x-goog-api-key` header), local **Ollama**, or 100% offline grounded synthesis—always citing clickable `LifeEvent` sources.
- **Weekly Reports (`/reports/`):** Automated week-over-week digests with **Briefing Mode** & **Roast Mode** toggle, best deep-work day, and most chaotic day.
- **Automation Rules (`/automations/`):** Safe declarative JSON condition tree (`and`/`or`, whitelisted fields & comparators—**zero `eval()`**) with **Dry Run** testing, cooldown protection, Discord Webhook / Email / Log actions, and execution audit logs.
- **Auth & Privacy (`apps/accounts` + `/settings/`):** Email signup with **24-hour signed verification tokens** (`TimestampSigner` + SMTP), **Continue with Google (OAuth 2.0)**, **1-click Live Demo Sandbox** for instant exploration, cache-backed IP rate limiting (`429`), timezone & tone preferences, **full GDPR JSON export**, per-source wipe, and account deletion.

---

## Quickstart (Local Development)

```powershell
git clone <your-repo-url>
cd DigitalTwin
copy .env.example .env
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo_data --days 120
python manage.py compute_insights --user demo
python manage.py runserver 127.0.0.1:8000
```

Open **http://127.0.0.1:8000/** and click **`Explore Live Demo (120-day sandbox) →`** (or sign up with email / Google).

### Useful Commands
```powershell
python manage.py check
python manage.py test                                                # 39 automated tests
python manage.py import_bank_csv data\sample_bank_statement.csv --user demo
python manage.py sync_github <your-github-username>
python manage.py compute_insights --user demo
```

---

## Pages & API Endpoints

| Route | Purpose |
|---|---|
| `/` | Activity home, KPIs, Recent Activity, Connected Apps & 4 Plotly charts |
| `/insights/` | Correlation heatmap, SciPy insights & anomalies |
| `/memory/` | Full **Ask My Twin** RAG page *(also available everywhere via `Ctrl+K`)* |
| `/reports/` | Weekly digests (**Briefing** / **Roast Mode**) |
| `/automations/` | Declarative JSON rules, Dry Run & audit log |
| `/timeline/` | Searchable unified event stream, lossless JSON inspector & CSV export |
| `/sources/` | Apps & Data Sources catalog (OAuth, API keys, CSV/JSON/SQLite uploads, webhooks) |
| `/settings/` | Preferences, full JSON data export, source wipe & account deletion |
| `/auth/login/` | Email login, Google OAuth, Signup & 1-click Live Demo |
| `GET /api/health/` | Service & database health check |
| `POST /api/v1/ingest/webhook/<source_id>/` | HMAC-SHA256 authenticated ingestion webhook |
| `POST /api/v1/memory/search/` | Authenticated hybrid search JSON API |
| `POST /api/v1/memory/ask/` | Authenticated RAG Q&A JSON API |

---

## Environment Configuration (`.env`)

Copy [`.env.example`](.env.example) to `.env` and fill in only the integrations you want:
- **Core / Security:** `DJANGO_SECRET_KEY`, `DIGITWIN_ENCRYPTION_KEY` (Fernet key), `DIGITWIN_DEMO_ENABLED=true`
- **Google OAuth + Calendar + Gmail:** `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`
  - Add both redirect URIs in Google Cloud Console:
    - `/auth/google/callback/`
    - `/api/v1/connectors/google/callback/`
  - Enable **Gmail API** & **Google Calendar API** in Google Cloud Library.
- **Spotify OAuth:** `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`, `SPOTIFY_REDIRECT_URI` (`/api/v1/connectors/spotify/callback/`)
- **Email Verification (SMTP):** `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS=true`, `DEFAULT_FROM_EMAIL`
- **AI Provider (Optional):** `DIGITWIN_LLM_PROVIDER=gemini` + `GEMINI_API_KEY` *(or `ollama` / `none`)*

---

## Deployment

### Option 1: 1-Click Render Blueprint
Push this repo to GitHub, open **Render → New + → Blueprint**, and select the repo. [`render.yaml`](render.yaml) provisions PostgreSQL + a Dockerized `gunicorn` + `whitenoise` web service automatically.

### Option 2: Self-Hosted Docker Compose (Postgres + `pgvector` + Redis)
```powershell
docker compose up --build
```
Non-root container entrypoint ([`start.sh`](start.sh)) automatically runs migrations, `collectstatic`, optional demo seeding (`DIGITWIN_SEED_DEMO_ON_START=true`), and starts `gunicorn`.

---

## Verification & CI
- **39/39 automated tests** covering auth flows, email verification, Google OAuth, rate limiting, Fernet encryption, all 10+ connector adapters, HMAC webhook replay protection, M2M-safe rollups, SciPy correlations/anomalies, hybrid RAG, weekly reports, safe rule evaluation, quick logging, and GDPR export/deletion.
- **GitHub Actions CI** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs `manage.py check`, `makemigrations --check --dry-run`, and `manage.py test` on every push & pull request.

---

## Security Highlights
- Secrets never committed (`.gitignore` excludes `.env*`, keys, SQLite DBs, logs)
- Fernet symmetric encryption for stored OAuth tokens, API keys & webhook secrets
- Constant-time `hmac.compare_digest` verification for webhook signatures & OAuth `state`
- Gemini API key sent via `x-goog-api-key` header (never leaked in URL query logs)
- Cache-backed IP rate limiting (`429`) on login, signup & verification resend endpoints
- Zero `eval()`/`exec()` in the automation rule engine; strict HTTPS/HSTS/CSRF in `prod.py`
