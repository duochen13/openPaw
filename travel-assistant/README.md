# Travel Research

A Claude Code skill that mines rednote (Xiaohongshu) for the places and restaurants
people love in a destination, publishes them to a Notion database, and marks them
as pins on a Google Map.

## Quickstart

```bash
cd travel-assistant
make setup   # creates .venv and installs requirements (fastapi/uvicorn/httpx + mcp);
             # see "Setup" below for the manual path
source .venv/bin/activate   # then plain `python` resolves to the venv

# 1. Research pipeline (CLI) — mines rednote for loved places in a destination.
#    The analyze step is the LLM subagent pass (SKILL.md Step 3): the package
#    ships no default analyzer, so collect from the CLI, analyze via the
#    travel-research agent skill, then replay the saved analysis file:
python -m travel_assistant.research --destination "Kyoto" --vibe food --queries "京都美食,京都必去,Kyoto food" --no-analyze
python -m travel_assistant.research --from-analysis data/analysis/kyoto_places_<ts>.json
python -m travel_assistant.runs list                 # past runs
python -m travel_assistant.runs show 3 --places      # one run + its places

# 2. Local dashboard — maps of past runs in the browser (stdlib only, no keys)
python -m travel_assistant ui                        # serves http://127.0.0.1:8000

# 3. API service — async HTTP API over the pipeline (Bearer-key auth)
python -m travel_assistant.apikeys create --name dev # mint a key (raw key printed once)
python -m travel_assistant.service --port 8000       # or: uvicorn travel_assistant.service:app --port 8000
# POST /v1/research  -> 202 {job_id};  GET /v1/research/{job_id} -> poll for done

# 4. MCP server — one config line for Claude Code / Claude Desktop
# {"mcpServers": {"travel-assistant": {"command": "<absolute path to travel-assistant>/.venv/bin/python", "args": ["-m", "travel_assistant.mcp_server"], "cwd": "<absolute path to travel-assistant>"}}}
```
## Setup

One command (recommended):

```bash
cd travel-assistant
make setup   # creates .venv and installs requirements.txt
```

Manual path (same thing `make setup` does):

```bash
cd travel-assistant
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Always work inside the venv and invoke pip as `python -m pip` — never bare
`pip`/`pip3`. Homebrew does not link an unversioned `pip` name, and the
system `pip3` is the thing that breaks (see "Troubleshooting" below).

Makefile targets (all run inside `.venv`, no activation needed):

| Target      | What it does                                             |
|-------------|----------------------------------------------------------|
| `make` / `make help` | list all targets (default goal)                 |
| `make setup`| create `.venv` + `pip install -r requirements.txt`       |
| `make test` | install `requirements-dev.txt` + run the test suite       |
| `make run ARGS="…"` | run the pipeline CLI, e.g. `make run ARGS="runs list"` |
| `make ui`   | local map dashboard (http://127.0.0.1:8000)              |
| `make api`  | async API service (http://127.0.0.1:8000)                |
| `make research ARGS="…"` | research pipeline module, e.g. `ARGS="--from-analysis data/analysis/<file>.json"` |
| `make runs-list` | `runs list`                                           |
| `make runs-show N=3` | `runs show N --places`                             |
| `make apikeys-create NAME=dev` | mint an API key (raw key printed once)   |
| `make api-docs` | regenerate `docs/api-reference.md` + `docs/openapi.json` |
| `make test-research` | end-to-end research test module                   |
| `make test-mcp` | MCP server end-to-end test module                     |
| `make install` | `pip install -e .` (the `travel-assistant` console script) |
| `make clean`| remove `.venv`                                           |

## API documentation

Full HTTP API docs live in [`docs/`](docs/): authentication, 5-minute
quickstart, the agent call pattern, idempotency/caching/metering, the error
catalog, and versioning — plus a generated endpoint reference
([`docs/api-reference.md`](docs/api-reference.md)) and the machine-readable
contract ([`docs/openapi.json`](docs/openapi.json)).

After changing any `/v1` route, re-run the generator so the reference can't
drift from the code:

```bash
cd travel-assistant && python3 docs/generate_api_docs.py
```
## Usage
```
/travel-research <destination> [--vibe food|sights|cafes|nightlife|all] [--no-publish]
```

## Prerequisites
- gstack `browse` binary (`~/.claude/skills/gstack/browse/dist/browse`).
- A logged-in `xiaohongshu.com` session imported via `/setup-browser-cookies`
  (otherwise the collector hits the login wall and the skill falls back to WebSearch).
- `notion` MCP tools connected (for publishing).

## How it works
scope → collect (rednote via headless browser) → fallback (WebSearch + Maps) →
analyze (subagent dedup/rank with cited quotes) → validate → geocode →
build map (KML for Google My Maps) → build interactive Google Map HTML →
publish (Notion database + a map page with the HTML/KML attached).

See `SKILL.md` for the full workflow and
`docs/superpowers/specs/2026-07-02-travel-assistant-design.md` for rationale.
Booking and multi-day route *sequencing* are planned future phases.

## Run inputs (issue #196)

A run takes more than a destination.
The v1 schema lives in `travel_assistant/run_inputs.py`.
Every field except the destination is optional.
A destination-only run behaves exactly as before.

| Field | CLI | Effect |
|---|---|---|
| `brief` | `--brief "..."` | Free text parsed into the fields below and recorded verbatim |
| `dates` | `--dates-start/--dates-end` | Trip window; drives seasonal flags now and events (#193) |
| `budget_tier` / `budget_per_day` | `--budget-tier` / `--budget-per-day` | `shoestring` drops splurge-tier places; tier matches earn a fit reason |
| `interests` | `--interests food,cafes` | Matching place types are boosted and earn a fit reason |
| `base_area` | `--base-area Williamsburg` | Places in the base area are boosted and earn a fit reason |
| `exclude_visited` | `--exclude-visited` | Drops places marked visited in earlier runs |

Each kept place is stamped with `fit_reasons`, so the output can say why it made the cut.
Runs record their normalized inputs in the run store.
Mark places visited with `python -m travel_assistant.runs mark-visited <run_id> "<name>"`.
A later run for the same destination can then exclude them.

## Text summary (issue #195)

Every run also writes a phone-first Markdown summary next to the map artifacts.
The file is `data/maps/{slug}_summary_{ts}.md`.
It renders from the same validated analysis as the map, KML, and CSV.
Places are ranked and grouped by area.
Each entry carries the verbatim why-loved quote, a tappable Google Maps link, and the source link.
Places without coordinates appear here even though they never become map pins.
Regenerate one from any saved analysis with `python -m travel_assistant.text_summary <analysis.json>`.

## Events (issue #193)

Recommendations can be scoped to the trip dates from the run inputs.
Pass an events file with `--from-events events.json`.
Each event names the place it attaches to and carries a real source URL.
Events outside the trip window are excluded.
Events that already ended before the trip starts are reported as expired and never shown as upcoming.
An in-window event boosts its place, stamps an `event` record on it, and adds a fit reason.
On the map, event pins get a gold ring and the popup shows the event name, dates, and source.
The KML, CSV, and text summary carry the event fields too.
With no trip dates, the flow stays evergreen and events are untouched.

## Getting the places into Google Maps

Google has no public API that writes pins into a user's account.
Every route ends in either a file import or a browser driving the UI while signed in.
There are two destinations, and they are not interchangeable.

**My Maps** — import `data/maps/{slug}.kml` or `data/maps/{slug}_mymaps.csv` at
mymaps.google.com (Create a new map → Import).
Keeps per-type pin colors and the why-loved quote in each popup.
Renders in the Google Maps app on both iOS and Android, but only under
*Saved → Maps*; a custom map cannot be overlaid on the default map view.

**Saved list** — renders directly on the main map and stays visible during navigation.
This is what you want for a trip you are actually walking around with.
There is no bulk import: places go in one at a time, so 23 places means 23 saves.
Automating it needs a signed-in browser (see "Driving Google Maps signed in").

Prefer the **CSV** over the KML for My Maps.
The KML carries only the places that geocoded locally, while the CSV has an
`Address` column that Google geocodes on import — its coverage of small northern
businesses is far better than Nominatim's.
On the Yellowknife run that was the difference between 16 and 23 placed pins.

## Known gotchas

**Geocoding is the weak link outside major cities.**
For Yellowknife, Nominatim placed 2 of 23 on the default query and 8 with looser
query forms.
Pulling named POIs from the Overpass API and fuzzy-matching locally got it to 16.
Use `overpass-api.de` or `overpass.kumi.systems` — *not* `overpass.osm.ch`, which
is Switzerland-only and silently returns zero elements for anywhere else.
Google's Geocoding API is a separate product from the Maps JS API and is not
enabled on the key embedded in the generated HTML.

**Notion cannot take the map files as attachments.**
`notion-create-attachment` rejects `.kml` (unsupported extension) and Cloudflare
returns 403 on the `.html` because its inline JavaScript trips the WAF.
Publish the database and keep the map files local, or use `upload_to_notion.py`
with a `NOTION_TOKEN`.

**Paths are relative to this directory, not your working directory.**
`~/.claude/skills/travel-research` is a symlink here, and the scripts write
relative to themselves, so outputs land under this repo no matter where you
invoked the skill from.
Report absolute paths to the user.

**`pip3` crashes with `Symbol not found: _XML_SetAllocTrackerActivationThreshold`.**
Not a travel-assistant bug — the Homebrew `python@3.14` installation is
broken: its `pyexpat` extension was built against a newer libexpat API than
the one loaded at runtime, so *any* `pip3` / `python3 -m pip` invocation dies
while importing `xmlrpc` → `pyexpat`. Repair the interpreter on the Mac:

```bash
brew update
brew reinstall expat
brew reinstall python@3.14
python3 -c "import xmlrpc.client"   # must print nothing and exit 0
```

If the import still fails, rebuild Python against the fixed expat:

```bash
brew reinstall --build-from-source python@3.14
python3 -c "import xmlrpc.client"
```

Only after that import succeeds, create the venv (`make setup`). And keep
using `python -m pip` inside the venv — never bare `pip`/`pip3`.

## Security notes

Analyzer output is untrusted input, and several outputs land in HTML/CSV a
browser or spreadsheet will act on:

- `scripts/validate_places.py` rejects place `source_urls` / `map_link`
  values that are not `http(s)` URLs — a `javascript:` URL fails validation.
- `scripts/build_gmap_html.py` and the `travel-assistant ui` dashboard
  additionally drop non-`http(s)` URLs before rendering, so one never reaches
  an `href` even from unvalidated input.
- `scripts/build_mymaps_csv.py` prefixes cells starting with `= + - @`
  (or tab/CR) with a single quote per OWASP, so spreadsheet imports can't
  execute place names as formulas.
- The map bundle's `<title>` HTML-escapes the destination name.

## Driving Google Maps signed in

`browse cookie-import-browser chrome --domain google.com` has two failure modes
that look like one:

1. It refuses unless the browser is already on that domain — `goto
   https://www.google.com` first, or you get a "does not match current page
   domain" error that reads like a permissions problem.
2. It needs its own Keychain ACL entry for "Chrome Safe Storage" and prompts for it.

The `security` CLI usually already has that ACL, so the reliable path is to read
the key through it and decrypt Chrome's cookie jar directly:
PBKDF2-HMAC-SHA1(key, salt `saltysalt`, 1003 iterations, 16 bytes), AES-128-CBC,
IV of 16 spaces, then strip PKCS7 padding.
Chrome 130+ prefixes the plaintext with a 32-byte SHA-256 of the host — drop it
if the UTF-8 decode fails.
Filter to exactly `.google.com`; `cookie-import` aborts on the first cookie whose
domain does not match the page, and subdomain cookies like `.workspace.google.com`
will kill the whole import.

When automating the save loop, drive the DOM by `aria-label` and `role` rather
than snapshot refs — refs are invalidated on every navigation.
Google will also drop the session partway through a long run, so detect a
redirect to `accounts.google.com` and re-import before retrying.

## Python package (`travel_assistant`)

The same pipeline as an importable package with clean stages
(collect → analyze → validate → geocode → map). Every run is recorded in a
SQLite run store at `data/runs/runs.db` (params, per-place results, artifact
paths, timing, status).

```bash
cd travel-assistant
# replay a saved analysis (no browser / LLM / network with --skip-geocode)
python3 -m travel_assistant.research --from-analysis data/analysis/vancouver_places_20260709_030913.json --skip-geocode
# live collect only (needs the browse browser + logged-in xiaohongshu session);
# the analyze step is the LLM subagent pass (SKILL.md Step 3) — analyze via the
# travel-research agent skill, then replay with --from-analysis as above
python3 -m travel_assistant.research --destination "Kyoto" --vibe food --queries "京都美食,京都必去,Kyoto food" --no-analyze
# query past runs
python3 -m travel_assistant.runs list
python3 -m travel_assistant.runs show 3 --places
```

Programmatic use:

```python
from travel_assistant import research
rec = research(destination="Kyoto", vibe="food",
               from_analysis="data/analysis/kyoto_places_20260701.json",
               skip_geocode=True)
```

Notes:
- The analyze step is the LLM subagent pass (SKILL.md Step 3); the package
  defines the stage interface but ships no default analyzer — pass
  `analyzer=<callable>` or replay with `--from-analysis`.
- Set `TA_OFFLINE=1` to forbid network geocoding (raises instead of calling
  Nominatim); `TA_DATA_ROOT` redirects the whole data tree (tests use this).
- `python3 -m travel_assistant.tests.test_research` runs the end-to-end test
  (replays the Vancouver fixture; asserts the KML pins match the committed
  `data/maps/vancouver_bc.kml`).
- `python3 -m travel_assistant.tests.test_mcp_server` drives both MCP tools
  end-to-end through a real stdio client (fixture replay, offline).

## Local dashboard (`travel-assistant ui`)

An MLflow-style local dashboard over the run store — the same core pipeline,
rendered as maps instead of metrics. Stdlib only (`http.server`); the server
reads `data/runs/runs.db` and takes no API keys. Pure renderer: no pipeline
changes, no auth, no network service.

Install (once) and run:

```bash
cd travel-assistant
pip install -e .
travel-assistant ui                      # serves http://127.0.0.1:8000
travel-assistant ui --port 8899 --db /tmp/demo/runs.db
python -m travel_assistant ui           # same, without installing
```

Pages:

- `/` — every past run (destination, vibe, date, # places, status), plus a
  two-run picker for side-by-side comparison.
- `/runs/<id>` — run detail: keyless self-contained SVG map with per-type
  colored pins (same palette as `scripts/build_gmap_html.py`), click-a-pin
  popups with the "why people love it" quote + source link, a cost rollup,
  and the full place list (places without coordinates are listed too).
- `/compare?a=<id>&b=<id>` — both trips' maps, rollups, and place lists
  side by side.

Why SVG instead of the Google Maps embeds from `scripts/build_gmap_html.py`:
those need `GOOGLE_MAPS_API_KEY` in the viewer's browser and render nothing
without one; the dashboard is keyless by design, so it draws its own map and
works fully offline.

Cost rollup: an estimate aggregated from the per-place `price_hint` values
recorded in the run store. The v1 analyzer never emits price hints, so v1
runs show "no price hints recorded" rather than invented totals. If a future
stage fills `price_hint`, the rollup picks it up with no code changes.

## MCP server (`travel_assistant.mcp_server`)

A thin MCP wrapper around the local package — the zero-friction way for an
MCP-capable client (Claude Code, Claude Desktop) to use the pipeline with one
config line. No API keys, no network service, no signup: it runs the local
package in-process over stdio.

Tools:
- `research_destination(destination, vibe="all", queries=None,
  from_analysis=None, from_raw=None, skip_geocode=False, region="",
  n_per_query=6)` — runs the research pipeline and returns run_id, status,
  structured places (name, category, lat/lng, why_loved, source_urls,
  price_hint), and the map bundle paths (KML + map HTML + CSV). A live
  collect takes several minutes of headless-browser time and runs
  synchronously; replaying a saved analysis with `from_analysis` +
  `skip_geocode=true` is the fast offline path.
- `get_research_result(run_id, include_places=true)` — fetches the run record
  and places from the SQLite run store (poll/fetch semantics).

Install the SDK (`pip install -r requirements.txt` — only the official `mcp`
package), then add one line to the client's `mcpServers` config
(Claude Code: `.mcp.json`; Claude Desktop: `claude_desktop_config.json`):

```json
{"mcpServers": {"travel-assistant": {"command": "<absolute path to travel-assistant>/.venv/bin/python", "args": ["-m", "travel_assistant.mcp_server"], "cwd": "<absolute path to travel-assistant>"}}}
```

Optional `env` entries: `TA_DATA_ROOT` to point the server at a different
data tree, `TA_RUNS_DB` to point at a different run-store SQLite file.

## Scripts
- `scripts/collect_rednote.py` — rednote collector (drives the browse browser).
- `scripts/validate_places.py` — validates analyzer output before publishing.
- `scripts/build_map.py` — geocodes places and emits the Google My Maps KML.
- `scripts/build_gmap_html.py` — renders places as a self-contained interactive Google Maps HTML viewer: pins + popups, a clickable category legend that filters, a Places search box for adding your own stops, and a driving-route overlay with per-leg times.
- `scripts/build_mymaps_csv.py` — emits `data/maps/{slug}_mymaps.csv` for Google My Maps import (position on the `Address` column, title on `Name`).
- `scripts/upload_to_notion.py` — uploads the map HTML/KML to Notion (File Upload API) and creates the destination's "Map" page. Needs `NOTION_TOKEN`.
- `python3 scripts/test_*.py` — run the unit tests for the pure helpers.
