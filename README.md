# Metering-provider M&A longlist pipeline

Builds the workbook `Heidi_Systems_MA_Metering_Providers.xlsx` for German metering providers. Spec: `PLAN.md`
(the workbook's Data Dictionary and Engineer Brief define the fields and rules).

## Setup

```bash
uv venv --python 3.12 .venv
uv pip install -p .venv/bin/python -r requirements.txt
.venv/bin/python -m playwright install chromium     # optional: JS-only sites
```

- The template workbook lives in `data/template/` (git-ignored, like all of `data/`).
- OpenAI key: read by path from `OPENAI_KEY_FILE` (default `../lead-scraper/openai.key`). Never printed or committed.
- Env: `MA_BUDGET_USD` (hard cap on summed usage cost, default 25), `MA_DB`, `MA_EXTRACT_MODEL`, `MA_BROWSER=0`.
- Tests (offline): `.venv/bin/python -m pytest`

## CLI

`.venv/bin/python -m ma_pipeline [--db PATH] <command>`

| Command | Status |
|---|---|
| `init-db` | creates `data/ma.sqlite` (idempotent) |
| `fields [--rebuild] [--list]` | shows `ma_pipeline/fields.json`; `--rebuild` re-parses the workbook |
| `cost` | usage and cost summary vs. budget |
| `sample list` | pilot cohorts |
| `discover dedup eligibility crawl extract gaps validate writeback qa` | not built yet |

## Layout

`ma_pipeline/core.py` config, OpenAI client, usage logging, budget guard · `fields.py` Data Dictionary + validators ·
`db.py` SQLite schema · `crawl.py` site crawler · `quotes.py` span-anchored quote checks · `cli.py`.
