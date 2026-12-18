# Clay CPL CLI

Terminal CLI for Clay's Companies, People, and Jobs source workflows. It is built for agent-friendly list creation, table inspection, and exports from Clay's internal CPL source APIs.

This is a CLI-first project. The Python package exists as the implementation layer behind the `clay-cpl` command.

## Quick Install

```bash
curl -sSf https://raw.githubusercontent.com/neomhr/autoclay/main/install.sh | bash
clay-cpl setup
```

Manual install:

```bash
git clone https://github.com/neomhr/autoclay.git clay-cpl
cd clay-cpl
pip install -e .
clay-cpl setup
```

Update:

```bash
clay-cpl update
```

## Setup

```bash
clay-cpl setup
clay-cpl auth status
```

You can also set credentials directly:

```bash
export CLAY_EMAIL=you@example.com
export CLAY_PASSWORD=yourpassword
export CLAY_WORKSPACE_ID=your_workspace_id
```

`CLAY_WORKSPACE_ID` can also come from `~/.clay-cpl/credentials.json`. Session cookies are cached in `~/.clay-cpl/session.json`.

## Commands

```bash
clay-cpl companies search --countries "United States" --industries "Software Development" --limit 25 --output json
clay-cpl people search --domains openai.com --title-keywords "Engineer" --limit 25 --output csv -f people.csv
clay-cpl jobs search --domains openai.com --title-keywords "Engineer" --limit 25 --output sqlite -f jobs.db
```

All three search commands support:

```bash
--mode preview|full|auto
--limit N
--output csv|json|sqlite
--output-file PATH
--cleanup
--wait-timeout SECONDS
--detach
--quiet
--inputs-json '{"exact":"Clay inputs"}'
--inputs-file inputs.json
```

Company and people searches use Clay's upgraded Find Leads query language and table import. Jobs keep the original source. No public Search API key or enrichment step is used. Clay tracks imported entities against a separate workspace allowance. These internal routes can change.

`--inputs-json` and `--inputs-file` accept CPJ filter objects instead of typed filters. For companies and people the smaller of the JSON and CLI limits applies. Unsupported active filters fail explicitly. Use JSON for industry names or titles containing commas.

Previews return at most 50 sample records. In auto mode, a partial preview shorter than the requested sample stops with instructions to choose full import or explicit preview. For Python callers, `count(identifiers, filters)` counts the rows of a complete preview and uses Clay's estimate for a partial preview. The estimate can differ in either direction from the full table. Use `--mode full` for actual rows, including domains. Split searches above 50,000 rows. Export reads the source field, checks each batch and compares the full result with the number of rows Clay wrote before cleanup.

Output columns are stable but coverage has changed. Companies have a primary industry, size bracket and headquarters when available. The new source does not supply the old website, specialties, employee count or follower count. People use the matching role for title, employer, domain and start month.

Full-mode searches create durable Clay workbooks and tables before local polling starts. If `--wait-timeout` is reached, the CLI exits successfully with the remote run marked pending and writes a non-secret run manifest to `~/.clay-cpl/runs/`. Use `--detach` to create the Clay table and exit immediately without waiting.

## Entity Outputs

JSON output is entity-shaped:

```json
{ "count": 1, "companies": [] }
{ "count": 1, "people": [] }
{ "count": 1, "jobs": [] }
```

SQLite output writes to `clay_companies`, `clay_people`, and `clay_jobs`.

## People Search

```bash
clay-cpl people search \
  --domains "openai.com,anthropic.com" \
  --title-keywords "Engineer,Developer Advocate" \
  --exclude-titles "Intern" \
  --countries "United States" \
  --company-sizes "51-200,201-500,501-1000" \
  --mode full \
  --limit 100 \
  --cleanup
```

Use `--title-mode smart` for semantic expansion, `contain` for whole tokens or `exact` for exact job titles. Company domains apply to the matching current role. A domain can match multiple entities. `--limit-per-company` applies per Clay company ID, so a group domain may return more people. Use separate searches for domains and LinkedIn company URLs. `--domains-file` accepts a domain column or a plain list.

Use structured location filters, titles, seniority levels, company sizes and industries. Legacy job functions, profile-wide keywords, certifications and past roles combined with company identifiers have no direct translation here.

## Company Search

Use country, city, state, region, postal code, type, size, revenue, headcount, industry, description or AI-derived filters. Add `--location-headquarters-only` for the main office. Legacy funding, domain status, free-text locations and technology filters are unsupported.

Examples:

```bash
clay-cpl companies search --countries Germany --company-sizes "51-200,201-500" --industries "Software Development"
clay-cpl companies search --semantic-description "B2B SaaS companies selling to HR teams" --limit 50 --output json
```

## Company Signals

Founding year, headcount growth and estimated employee count for companies you already have:

```bash
clay-cpl companies signals --in companies.csv -f signals.csv
clay-cpl companies signals --in companies.csv --fields year_founded,employee_growth_12mo --growth-step 1 -f signals.csv
```

`--in` takes a CSV with a domain and/or LinkedIn column (any common header spelling) or one domain or LinkedIn URL per line. With both, the LinkedIn page decides which entity is meant (a subsidiary page stays the subsidiary); the domain is the fallback when the LinkedIn page in the input is not the one Clay has (for example a renamed slug). `matched_by` says which one matched. One output row per distinct domain/LinkedIn pair, in input order.

Output per input: `input_domain`, `input_linkedin`, `matched_by`, `clay_company_id`, `clay_name`, `clay_domain`, `clay_linkedin_url`, `estimated_employee_count`, `year_founded` (exact year, or `<1800`), and per growth field `headcount_growth_<n>mo_pct_min` / `_max` - the range in percentage points that the value lies in (`--growth-step` 1, 5, 10 or 25; default 5). Growth below -50 % or at/above +200 % is reported as an open range. An empty value means Clay has none.

How it works, and its limits:

- Clay's search can filter on `year_founded` and `employee_growth_{3,6,12,24}mo` but never returns them. The command asks, for blocks of up to 200 companies, which of them fall in each range of a coarse-to-fine grid and reports the finest range each company came back in. The number of queries depends on how spread the values are, not on the number of companies; one query takes about 2 seconds, `--workers` (default 6) run in parallel. 46 companies with three fields: 176 queries, about 2 minutes.
- It uses the endpoint behind the app's "Find leads" screen (`search-dsl/query`) with the clay-cpl session. That endpoint does not book the public API's yearly record quota (measured: 238 queries, counter unchanged). It is an internal endpoint and can change without notice.
- When a query matches more than about 30 companies, Clay answers from part of its index (`previewCoverage: partial`) and silently drops matches. Such answers are halved and repeated until complete; the run summary reports how often that happened. At most 250 rows come back per query, so blocks are capped at 200 companies.
- Growth is Clay's LinkedIn-based headcount ratio. For small companies a single hire or departure moves it by several percent.

## Job Search

Jobs expose the current Clay source inputs:

```bash
clay-cpl jobs search \
  --domains openai.com \
  --title-keywords Engineer \
  --locations "San Francisco" \
  --employment-type "Full-time" \
  --max-num-days-since-posted 30
```

## Company Table Joins

People and jobs can start from an existing company table by extracting domains:

```bash
clay-cpl jobs search --from-company-table t_xxx --company-domain-field Domain --title-keywords Engineer
clay-cpl people search --from-company-table t_xxx --company-domain-field Domain --title-keywords CEO
```

Outputs include `source_company_table_id` and `source_company_domain` when this join path is used.

## Table Management

```bash
clay-cpl table list
clay-cpl table info <table_id>
clay-cpl table count <table_id>
clay-cpl table export <table_id> --entity companies --output csv -f companies.csv
clay-cpl table delete <table_id>
```

Use `table export` after a detached or timed-out full-mode run completes in Clay:

```bash
clay-cpl table export <table_id> --entity jobs --output sqlite -f jobs.db
clay-cpl table export <table_id> --entity people --output json -f people.json
```

## Proxy for Clay requests

Since 2026-12-04 Clay answers the search action from data-center addresses (for example a Hetzner server) with `HTTP 405` and the header `x-clay-waf-action: challenge`. From a normal ISP address the same request passes. To run searches from a server, route this tool's Clay requests through a static ISP proxy:

```bash
umask 077; echo 'http://USER:PASS@HOST:PORT' > ~/.clay-cpl/proxy
```

- `CLAY_CPL_PROXY=<url>` overrides the file for one call, `CLAY_CPL_PROXY=off` disables the proxy.
- Only the requests `clay-cpl` itself sends go through the proxy. Other HTTPS traffic of a process that imports `clay_cpl` stays direct.
