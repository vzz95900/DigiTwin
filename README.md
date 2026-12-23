# DigiTwin — Self-Hosted Digital Twin Personal OS

A privacy-first, self-hosted **Django 5.2** backend and minimalist grayscale command center that unifies your digital life (bank CSVs, `.ics` calendars, GitHub commits, sleep logs, Spotify tracks, browser history, and HMAC webhooks) into a single queryable timeline, discovers **statistically verified behavioral correlations**, answers natural-language questions via **hybrid RAG**, generates **Weekly Briefing / Roast Reports**, and executes **safe declarative automation rules**.

> **Version:** `1.0.0` (All 6 Phases Complete) · **UI Theme:** Minimalist Graphite / Grayish-Black · **Stack:** Python 3.12 · Django 5.2 · Pandas · SciPy · scikit-learn · HTMX · Plotly · Celery/Beat · Docker (Postgres + `pgvector` + Redis)

---

## Key Engineering Highlights (Resume Talking Points)

- **Idempotent Multi-Source Ingestion Pipeline (`apps/connectors`):** Adapter pattern (`BaseConnector`) normalizing Bank CSVs, RFC 5545 `.ics` calendars (pure-Python folded-line/TZID/DURATION parser), live GitHub REST API v3 polling, and **HMAC-SHA256 authenticated webhooks** (`hmac.compare_digest`). Deduplicated via deterministic SHA-256 `dedup_hash` with lossless `raw_payload` retention and `IngestionRun` audit logs.
- **Secrets Encrypted at Rest:** `DataSource` credentials, OAuth tokens, and webhook secrets are encrypted with **Fernet symmetric encryption** (`cryptography`) and never exposed in UI or logs.
- **Fast Pre-Aggregated Rollups (`apps/timeline`):** SQL conditional aggregations (`Sum(..., filter=Q(...))`) populate `DailySnapshot` rows while isolating M2M tag filters to prevent join double-counting.
- **Statistical Correlation & Anomaly Engine (`apps/insights`):** Deterministic **Pandas + SciPy** engine discovering same-day & lag-1 Pearson correlations, Welch's t-test threshold comparisons (`p < 0.05`, `n >= 14`), and 21-day rolling z-score anomalies — rendered as an interactive Plotly correlation heatmap while preserving user Saved/Dismissed choices across recomputations.
- **Hybrid Semantic Memory & "Ask My Twin" RAG (`apps/memory`):** Combines `0.65 × TF-IDF n-gram cosine similarity + 0.35 × keyword overlap` with matched `Insight`s and SQL stats. Runs 100% offline with a deterministic grounded synthesizer and upgrades seamlessly to **Google Gemini** or **local Ollama** via `DIGITWIN_LLM_PROVIDER`.
- **Weekly Reports (`apps/reports`) & Safe Rules Engine (`apps/automations`):** Compiles week-over-week deltas into **Briefing Mode** & **Roast Mode** digests. Executes declarative JSON condition trees (`and`/`or`, whitelisted fields & comparators — **zero `eval()`**) with cooldown protection, dry-run mode, Discord webhook/email dispatch, and full audit logging.
- **Production-Ready Async Architecture:** Celery worker + Celery Beat schedules (`hourly sync`, `nightly insights`, `weekly reports`) with graceful fallback when running lightweight local SQLite dev.

---

## Quickstart (Local Dev — Zero External Keys Needed)

```powershell
cd D:\Pjts\DigitalTwin
python manage.py migrate
python manage.py seed_demo_data --days 120
python manage.py compute_insights --user demo
python manage.py runserver
```

### Explore Every Page
| Route | Description |
|---|---|
| `/` | Command Center Overview (HTMX `30D/90D/120D/All` + 4 Plotly charts + signal callout) |
| `/insights/` | Cross-domain correlation heatmap + SciPy correlations, thresholds & z-score anomalies |
| `/memory/` | **Ask My Twin** hybrid RAG Q&A with clickable cited `LifeEvent` sources |
| `/reports/` | Weekly digests with **Briefing / Roast Mode** toggle |
| `/automations/` | Declarative JSON rule builder, **Dry Run** tester & execution log |
| `/timeline/` | Live-filtered unified event stream + **CSV export** + lossless raw JSON inspector |
| `/sources/` | Bank CSV upload, `.ics` upload, live **GitHub** connect/sync & **HMAC webhook** creator |
| `/api/health/` | Live system & DB health JSON |
| `/admin/` | Django Admin (`demo` / `digitwin-demo`) |

### Useful CLI Commands
```powershell
python manage.py import_bank_csv data\sample_bank_statement.csv --user demo
python manage.py sync_github <your-github-username>
python manage.py compute_insights --user demo
python manage.py test
```

### API Endpoints
- `GET  /api/health/`
- `POST /api/v1/ingest/webhook/<source_id>/` *(HMAC header: `X-DigiTwin-Signature: sha256=<hex>`)*
- `POST /api/v1/memory/search/`
- `POST /api/v1/memory/ask/`

---

## Self-Hosted Docker Stack (Postgres + `pgvector` + Redis)

```powershell
copy .env.example .env
# Optional: set DIGITWIN_LLM_PROVIDER=gemini + GEMINI_API_KEY, or ollama
docker compose up --build
```

---

## Roadmap
- [x] **Phase 0:** Project skeleton, split settings, custom User, health API, Docker Compose
- [x] **Phase 1:** Unified timeline spine, Fernet encryption, idempotent Bank CSV importer & 120-day seeder
- [x] **Phase 2:** Grayish-black HTMX + Plotly Command Center, timeline stream & CSV export
- [x] **Phase 3:** Live GitHub + pure-Python `.ics` calendar connectors, HMAC webhooks & Celery Beat tasks
- [x] **Phase 4:** Statistical correlation & z-score anomaly engine (`SciPy` + heatmap)
- [x] **Phase 5:** Hybrid semantic memory & pluggable "Ask My Twin" RAG (`/memory/`)
- [x] **Phase 6:** Weekly Briefing/Roast reports (`/reports/`) & safe JSON automation rules (`/automations/`)
