# Growth Radar

Clickable demo for a European industrial-automation sales and marketing team. It
tracks orders and sales by country, product line, industry and customer, flags what
changed and where the white space is, and explains each finding. **All data is
synthetic.** Every number traces back to rows.

Status and schedule: [docs/PLAN.md](docs/PLAN.md). Input format: [docs/data-contract.md](docs/data-contract.md).

## Quick start (Windows PowerShell, macOS or Linux)

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/). If `uv` is not on your
PATH, use `python -m uv` instead.

```bash
uv sync                                # install dependencies into .venv
copy .env.example .env                 # macOS/Linux: cp .env.example .env ; then add OPENAI_API_KEY
uv run radar llm-check                 # should print "reply": "ready"
uv run radar generate                  # synthetic CSVs into data/raw (about 5 s)
uv run radar refresh                   # validate + load into DuckDB (about 2 s)
uv run streamlit run app/main.py       # open http://localhost:8501
```

## Commands

| Command | What it does |
|---|---|
| `uv run radar info` | Settings, loaded database, data-as-of date, LLM status |
| `uv run radar generate [--seed N]` | Write the synthetic CSVs (baseline + six stories) to data/raw |
| `uv run radar refresh [folder]` | Validate and load the CSVs and rebuild everything the app shows; run after every new export |
| `uv run radar validate [folder]` | Check a CSV folder against the data contract |
| `uv run radar load [folder]` | Validate and load into a new database; the app switches to it on the next click |
| `uv run radar contract --out docs/data-contract.md` | Regenerate the data-contract doc from code |
| `uv run radar brief [--teams file.json]` | Write the weekly brief email (exports/weekly_brief.html) and optionally the Teams card |
| `uv run radar ask "question"` | Ask the data from the terminal: answer, SQL and rows |
| `uv run radar chat-eval` | Run the chat eval set (config/chat_eval.yaml) against the model; caches the answers for offline demos |
| `uv run radar llm-check` | Send one tiny request to the configured model |
| `uv run pytest` | Tests (never call a live model) |
| `uv run ruff check . ; uv run ruff format --check . ; uv run pyright` | Lint and types |

## Configuration

Environment variables or `.env` (see `.env.example`):

| Variable | Default | Notes |
|---|---|---|
| `OPENAI_API_KEY` | none | Without it the app runs offline on cached wording |
| `RADAR_LLM_PROVIDER` | `openai` | `openai`, `anthropic`, `foundry` (Claude on Azure) or `none` |
| `RADAR_LLM_MODEL` | provider default | `gpt-5.5` for OpenAI, `claude-opus-5-5` for Claude |
| `RADAR_OPENAI_BASE_URL` | none | OpenAI-compatible endpoint, e.g. Azure OpenAI (verify at deploy) |
| `ANTHROPIC_API_KEY` | none | Only if `RADAR_LLM_PROVIDER=anthropic` |
| `RADAR_LLM_MODE` | `auto` | `auto` cache then live, `offline` cache only, `live` always call |
| `RADAR_DATA_DIR` | `./data` | CSVs in `raw/`, databases in `db/`, LLM cache in `state/` |

## Layout

```
src/radar/        engine, no UI code
  ingest/         data contract, validation, CSV -> DuckDB loader
  llm/            one LLM interface; OpenAI adapter (default), Claude adapter; cache
  narrate/        fact packs and the number guard (the model writes words, code writes numbers)
  generate/       synthetic data generator (model.py = all assumptions) and story specs
  metrics/        views.sql (the metrics layer) and query builders that return their SQL
  alerts/         six detectors, ranking and folding of related alerts
  chat/           Ask the data: SQL guard, question -> SQL -> answer, eval runner
  brief.py        weekly brief (email HTML + Teams card), built at refresh
  formatting.py   one formatter per kind of number
app/              Streamlit pages (views/) and shared chrome (ui/)
config/           dataset.yaml, stories.yaml (answer key; never read by the app), chat_eval.yaml
tests/            pytest; fixtures/mini is a small valid CSV set
```

## How the hard rules are enforced

- **Synthetic data only**: banner on every page (tested); fictional names; neutral colours.
- **Numbers come from SQL, the LLM writes words**: the model sees a fact table and writes
  `{F1}` placeholders; any digit or number word it types is rejected and template wording
  is used instead (`radar/narrate/placeholders.py`).
- **Fresh CSVs, no code change**: one data contract, a validator with clear errors, and a
  loader that builds a new database file and switches to it atomically.
- **Chat stays in its lane**: out-of-scope questions (forecasts, lead scores, outside data,
  changes, personal data) are refused by rules before any model call; the model's SQL must be
  one SELECT over the radar's views (`radar/chat/guard.py`) and runs read-only with a row cap
  and a time limit. Every answer shows its SQL.
- **Offline**: every model answer is cached in SQLite; `RADAR_LLM_MODE=offline` uses only
  the cache; failures fall back to templates, never to an error screen.

## Docker / Azure

```bash
docker build -t growth-radar .
docker run -p 8501:8501 --env-file .env growth-radar
```

Target host: Azure Container Apps (one replica, minimum one, EU region), API key as a
secret, access limited by IP or the platform's Entra sign-in.
