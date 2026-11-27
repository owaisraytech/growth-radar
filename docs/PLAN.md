# Growth Radar: plan and status

Demo freeze **Sun 29 Nov 2026, night**. Demo **Mon 30 Nov / Tue 1 Dec 2026**.
Demo path (5 min): live view → story 1 → story 4 on the 2x2 → weekly brief → one chat question.

## Done when (from the brief)

- [x] All 6 stories in the top 10 alerts, at most 4 noise alerts in the top 10 (tested on 4 seeds + moved stories)
- [x] Every number in the brief matches the live view exactly (tested; brief has a Number check tab)
- [x] A regenerated CSV set refreshes the whole app in under 5 minutes (about 10 s with live wording)
- [x] Chat shows its query for every answer and refuses at least 3 out-of-scope questions (6 in the eval set; 14/14 live)
- [ ] Runs offline; recorded backup video; 5-minute demo path rehearsed

## Schedule

| Phase | When | Scope | Status |
|---|---|---|---|
| 1 | Thu 26 | Repo, uv, CI, data contract + validator + loader, story config, LLM interface + cache + offline mode, number guard, Streamlit shell with banner, Docker | **Done** |
| 2 | Fri 27 | Generator (baseline + 6 stories + answer key), metrics views, live view with filters, Show SQL, Rows page, `radar refresh` | **Done** |
| 3 | Sat 28 | 6 detectors, scoring, dedupe, alert cards, LLM wording with guard, 2x2 white space; ranking test on 5 seeds + moved stories | **Done** |
| 4 | Sun 29 AM | Weekly brief (email + Teams card), chat (text to SQL, SQL guard, eval set) | **Done** (Sat 28) |
| 5 | Sun 29 PM | Offline run, timing, polish, demo script, 3 rehearsals, backup video, tag `v1.0-demo`, freeze | |

Cut order if late: Teams card → Azure deploy → live chat (keep 3 rehearsed questions cached).
Never cut: synthetic label, Show SQL, ranking test, offline mode.

## Decisions (change later if the client disagrees)

| # | Decision | Why |
|---|---|---|
| D1 | Added `unit_cost` to orders | Story 2 says "margin looks fine"; no cost column in the brief |
| D2 | "Share" = share of quoted value won, plus price-related losses | No market data in the brief |
| D3 | Added keys to quotes: `quote_id`, `customer_id`, `country`, `product_line`, `industry`, `order_type`, `salesperson_id` | Brief's quotes table has no keys; stories 2, 4, 6 need them |
| D4 | Added `order_id`, `signal_id` | Every alert must link to exact rows |
| D5 | Variance to plan uses `sales` (invoiced); orders get their own baselines | Plan is a monthly invoiced target |
| D6 | "Now" = last date in the data (`as_of` Fri 2026-11-20), never today's date | A fresh export must not break time windows |
| D7 | Story 4 customer has small, fast-growing catalogue orders, no quotes | Puts it in "Break in" (low base, rising spend) |
| D8 | 2x2 quadrants: Grow = high base, rising; Defend = high, falling; Break in = low, rising; Visit less = low, falling | |
| D9 | Streamlit + DuckDB + Python 3.12; engine package has no UI code | Speed now; UI can be swapped later |
| D10 | OpenAI `gpt-5.5` (Responses API, structured output, `store=False`) is the default; the Claude adapter stays as an option. Changed 26 Nov from Claude at the team's request | One interface, model swappable by env var |
| D11 | The LLM writes `{F1}` placeholders, never digits; violations fall back to templates | Enforces "LLM only writes words around numbers" |
| D12 | Laptop is the primary demo; Azure Container Apps is the backup | Offline requirement |
| D13 | Stories live in `config/stories.yaml` as an answer key the app never reads | Proves detectors are not hard-coded |
| D14 | Large customers buy half their spares through monthly frame call-offs; projects are many and mid-sized | Realistic, and keeps normal noise below the size of each story |
| D15 | Story 5's big order is sized automatically so the country lands on plan, and may move one month earlier | Normal project swings could otherwise hide the story |
| D17 | Orders-falling alerts need the order COUNT to at least halve (Poisson p < 0.05) and both halves of the period to fall | Lumpy project values alone created false alarms |
| D18 | Price is measured like for like (revenue per euro of standard cost) | Average price per unit moves with product mix |
| D19 | Alerts that are facets of a better explanation are folded into it (spares drop in a hidden-shortfall country, a segment drop explained by one declining customer, a country-wide project drop where the win rate collapsed) | One problem, one card |
| D20 | Brief KPIs = live view "Year to date", no filters; brief is built at refresh and stored with the alerts | One source for both, so numbers match by construction |
| D21 | Chat refuses forecasts, lead scores, outside data, data changes and personal data by rule, before the model | Refusals work offline and cannot be talked around |
| D22 | Chat SQL is checked by sqlglot (one SELECT, radar views only, no current_date) and runs read-only, max 500 rows, 15 s | Defence in depth on top of the read-only connection |
| D16 | Plan = expected sales from the generator's own model plus a yearly stretch of about 1% | Sales run a few percent around plan in normal months, as in real life |

## Later stages (after the demo)

- **Internet data.** Pull public data, such as company news and investment announcements, into
  `signals`. It plugs in as one more source that writes `signals.csv` in the existing contract, so
  the detectors and the app need no change. Keep it out of the demo build: the brief requires
  synthetic data only, no real company names, and offline running until the freeze.

## Open questions sent to the client

1. OK to add a unit cost column and use quote win rate as the share measure (D1, D2)?
2. OpenAI with our API key OK? Laptop demo enough, or Azure needed by Monday (D10, D12)?
