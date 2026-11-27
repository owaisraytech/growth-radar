# Growth Radar

Demo web app on synthetic sales data. Plan, decisions and status: `docs/PLAN.md`.
Freeze Sun 29 Nov 2026 night; demo Mon 30 Nov / Tue 1 Dec 2026.

## Commands (Windows: `uv` may only work as `python -m uv`)

- `python -m uv run pytest` - all tests; they set `RADAR_LLM_MODE=offline` and never call a live model
- `python -m uv run ruff check . ; python -m uv run ruff format --check . ; python -m uv run pyright` - must all be clean
- `python -m uv run radar generate` then `python -m uv run radar refresh` - synthetic data into DuckDB
- `python -m uv run radar --help` - CLI (`info`, `generate`, `refresh`, `validate`, `load`, `contract`, `brief`, `ask`, `chat-eval`, `llm-check`)
- `python -m uv run radar chat-eval` - live chat eval (costs tokens); run after changing chat prompts so demo questions are cached for offline
- `python -m uv run streamlit run app/main.py` - the app
- After changing `src/radar/ingest/contract.py`, regenerate `docs/data-contract.md` with `radar contract --out docs/data-contract.md`

## Hard rules (from the client brief)

- Synthetic data only: "Synthetic data" banner on every screen, no real company names, logos or brand colours.
- Every figure comes from SQL or code. The LLM only writes words: numbers go through `FactPack` placeholders (`{F1}`) and `fill()`; never let model text with digits reach the screen.
- Reload from a fresh CSV set with no code change. Time windows are relative to the data's `as_of` date, never `date.today()`.
- No dependency on Salesforce or any client system. Runs offline on a laptop (LLM answers come from the cache when offline).
- Out of scope: logins, real integrations, forecasting, lead scoring, mobile layout.

## Conventions

- `src/radar/` never imports Streamlit. UI code lives in `app/` (pages in `app/views/`, shared chrome in `app/ui/`).
- The app opens DuckDB read-only via `radar.db.connect_read_only` (external file access disabled). Use the same helper in tests: DuckDB refuses two configs for one file in a process.
- Every number on screen comes from `radar.metrics.queries` (returns `Query` with `display()` for Show SQL) over the views in `src/radar/metrics/views.sql`.
- Story strength is tuned in `config/stories.yaml` and `src/radar/generate/model.py`; `tests/test_generator.py` checks each story in plain SQL.
- `config/stories.yaml` is the answer key for tests and the generator only; detectors and the app must not read it.
- Chat SQL must pass `radar.chat.guard.check_sql` (one SELECT, allowed views only, no today's date). Out-of-scope rules live in `radar/chat/ask.py`.
- LLM calls go through `radar.llm.get_llm_client()`; handle `result.ok == False` with template wording.
- Default provider is OpenAI (`gpt-5.5`, Responses API with `text_format` structured output, `store=False`); a Claude adapter is kept as an option. Provider and model come from env vars (`RADAR_LLM_PROVIDER`, `RADAR_LLM_MODEL`), not code.
