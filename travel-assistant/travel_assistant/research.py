"""End-to-end research run: collect -> analyze -> validate -> geocode -> map.

Every run is recorded in the SQLite run store (see store.py). Analysis inputs
are never mutated: the enriched (geocoded) analysis is written to a new
timestamped file under data/analysis/.

Offline / test usage: replay a saved analysis file
    python -m travel_assistant.research --from-analysis data/analysis/vancouver_places_20260709_030913.json --skip-geocode
Live usage (needs the browse browser + logged-in xiaohongshu session).
The analyze step is the LLM subagent pass (SKILL.md Step 3) — the package
ships no default analyzer, so collect only, analyze via the travel-research
agent skill, then replay the saved analysis:
    python -m travel_assistant.research --destination "Kyoto" --vibe food \\
        --queries "京都美食,京都必去,Kyoto food" --no-analyze
    python -m travel_assistant.research --from-analysis data/analysis/kyoto_places_<ts>.json
"""
import argparse
import sys
import time
from datetime import datetime, timezone

from . import collectors as collectors_mod
from . import paths
from . import run_inputs as run_inputs_mod
from . import store as store_mod
from . import text_summary as text_summary_mod
from .stages import collect as st_collect
from .stages import analyze as st_analyze
from .stages import events as st_events
from .stages import validate as st_validate
from .stages import geocode as st_geocode
from .stages import map as st_map


def _utc_ts():
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def _collector_source_label(run_collector, raw):
    """Best-effort source label for the places of one run.

    Collector instance identity wins; otherwise the raw file's own
    "source" field (the rednote script writes "source": "rednote"). Returns
    None when nothing trustworthy is available — replayed analyses then keep
    the labels the analyzer already emitted.
    """
    if isinstance(run_collector, collectors_mod.Collector):
        return run_collector.source
    return (raw or {}).get("source")


def research(destination=None, *, vibe="all", dates=None, budget_tier=None,
             queries=None, n_per_query=6,
             from_raw=None, from_analysis=None, analyzer=None,
             collector=None, skip_geocode=False, region="", db_path=None,
             no_analyze=False, inputs=None, events=None, from_events=None):
    """Run the full pipeline and record it. Returns the completed run record.

    dates: optional {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}.
    inputs: optional run-inputs dict (issue #196, see run_inputs.py). May
        carry a free-text "brief", which is parsed into structured fields;
        the legacy vibe/dates/budget_tier arguments override it field by
        field. Normalized inputs are recorded on the run and stamped onto
        the analysis object. Filtering/re-ranking applies only when
        `inputs` is passed — the legacy arguments alone keep their
        record-only behaviour, so existing replay callers are unchanged.
    collector: a Collector instance (travel_assistant.collectors) or any
        callable with the signature collector(destination, queries,
        n_per_query=6) -> raw_path. Defaults to the rednote collector.
        A Collector's `source` label ("rednote" / "websearch") is stamped
        onto every place that does not already carry one.
    no_analyze: stop after the collect stage (the analyze step needs an
        analyzer callable for the LLM subagent pass — see stages/analyze.py —
        or research(..., from_analysis=<path>)). The run is recorded as
        complete with n_places=0 and the record carries raw_path.
    """
    t0 = time.monotonic()
    started_at = datetime.now(timezone.utc).isoformat()
    store = store_mod.RunStore(db_path)
    try:
        analysis, raw_path, analysis_path = None, None, None

        if from_analysis:
            analysis_path = str(from_analysis)
            analysis = st_analyze.load_analysis(analysis_path)
            destination = destination or analysis.get("destination")
        if not destination:
            if from_raw:
                raw = st_collect.load_raw(from_raw)
                destination = raw.get("destination")
            if not destination:
                raise ValueError(
                    "destination is required (pass --destination, or derive it "
                    "from --from-analysis / --from-raw)")
        slug = paths.slugify(destination)

        # -- run inputs (issue #196): brief -> parsed -> explicit legacy
        #    arguments win field by field. Destination-only runs normalize
        #    to the pre-#196 behaviour.
        norm_inputs = None
        if inputs or vibe != "all" or dates or budget_tier:
            merged = run_inputs_mod.merge_inputs(
                run_inputs_mod.parse_brief((inputs or {}).get("brief"))
                if (inputs or {}).get("brief") else {},
                inputs or {},
                {"vibe": vibe if vibe != "all" else None,
                 "dates": dates, "budget_tier": budget_tier})
            norm_inputs = run_inputs_mod.normalize_inputs(
                merged, destination=destination)
            dates = norm_inputs.get("dates") or {}
            budget_tier = norm_inputs.get("budget_tier") or budget_tier
        dates = dates or {}

        run_id = store.create_run(
            destination=destination, slug=slug, vibe=vibe,
            date_start=dates.get("start"), date_end=dates.get("end"),
            budget_tier=budget_tier, inputs=norm_inputs,
            source_mode=(analysis or {}).get("source_mode"),
            raw_path=raw_path, analysis_path=analysis_path,
            started_at=started_at)
        try:
            # -- collect + analyze (skipped when replaying a saved analysis)
            ran_collector = None
            if analysis is None:
                if from_raw:
                    raw_path = str(from_raw)
                    raw = st_collect.load_raw(raw_path)
                else:
                    if not queries and norm_inputs:
                        queries = run_inputs_mod.build_queries(
                            destination, norm_inputs)
                    if not queries:
                        raise ValueError(
                            "collect needs --queries (or --from-raw to replay "
                            "a saved raw file)")
                    run_collector = collector or st_collect.collect_rednote
                    raw_path = run_collector(destination, list(queries),
                                             n_per_query)
                    raw = st_collect.load_raw(raw_path)
                    ran_collector = run_collector
                n_discussions = len((raw or {}).get("discussions", []))
                # Record raw_path before analyze: analyze_raw may raise
                # (no analyzer configured) and the failed run should still
                # point at the collected output.
                store.update_run(run_id, raw_path=raw_path)
                if n_discussions == 0:
                    # Deliberately a warning, not an early exit: per SKILL.md
                    # Step 2 the analyzer (LLM subagent) is expected to fall
                    # back to web search when collection comes back empty.
                    print(
                        f"WARNING: collection yielded 0 posts ({raw_path}). "
                        f"The analyze step may fall back to web search "
                        f"(SKILL.md Step 2); if rednote was expected, check "
                        f"the logged-in xiaohongshu session.",
                        file=sys.stderr)
                if no_analyze:
                    store.complete_run(run_id, n_places=0, n_geocoded=0,
                                       started_at=started_at)
                    rec = store.get_run(run_id)
                    rec["duration_s"] = time.monotonic() - t0
                    rec["raw_path"] = raw_path
                    rec["no_analyze"] = True
                    return rec
                analysis = st_analyze.analyze_raw(
                    raw, destination=destination, vibe=vibe, analyzer=analyzer)
                store.update_run(run_id,
                                 source_mode=analysis.get("source_mode"))
            else:
                raw = None

            # -- per-place source label: the collector that produced the raw
            #    file stamps its label; replays keep the analyzer's own.
            collectors_mod.label_places(
                analysis, _collector_source_label(ran_collector, raw))

            # -- validate (raises on INVALID; run marked failed below)
            st_validate.check(analysis)

            # -- run inputs (issue #196): filter + re-rank + fit reasons.
            #    Runs before geocode/map so every artifact sees the same
            #    ordered, filtered set. Visited exclusion reads the store.
            #    Only when inputs= was passed (see docstring).
            inputs_report = None
            if norm_inputs and inputs is not None:
                analysis["inputs"] = norm_inputs
                visited = (store.visited_names(destination)
                           if norm_inputs.get("exclude_visited") else ())
                inputs_report = run_inputs_mod.apply_inputs(
                    analysis, norm_inputs, visited_names=visited)

            # -- events (issue #193): attach in-window events to places.
            #    No trip dates -> evergreen flow, events untouched.
            events_report = None
            if events is not None or from_events:
                ev_list = events if events is not None \
                    else st_events.load_events(from_events)
                trip_dates = (norm_inputs or {}).get("dates") or dates or None
                events_report = st_events.apply_events(
                    analysis, ev_list, trip_dates)

            # -- geocode: fill missing lat/lng
            n_geocoded, n_missing = st_geocode.enrich_places(
                analysis, skip=skip_geocode)

            # -- persist the enriched analysis as a NEW timestamped file
            out_analysis = (paths.analysis_dir()
                            / f"{slug}_places_{_utc_ts()}.json")
            out_analysis.parent.mkdir(parents=True, exist_ok=True)
            st_analyze.save_analysis(analysis, out_analysis)
            analysis_path = str(out_analysis)

            # -- map artifacts
            artifacts = st_map.build_artifacts(
                analysis, out_dir=paths.maps_dir(), region=region)

            # -- text summary (issue #195): the no-map deliverable, from
            #    the same validated data. Carries coord-less places too.
            artifacts["text_path"] = text_summary_mod.write_summary(
                analysis, out_dir=paths.maps_dir(), ts=_utc_ts())

            # -- record everything
            n_places = len(analysis.get("places", []))
            store.add_places(run_id, analysis.get("places", []))
            store.update_run(run_id, analysis_path=analysis_path,
                             source_mode=analysis.get("source_mode"))
            store.complete_run(
                run_id, n_places=n_places, n_geocoded=n_geocoded,
                kml_path=artifacts["kml_path"],
                map_html_path=artifacts["map_html_path"],
                csv_path=artifacts["csv_path"],
                text_path=artifacts["text_path"],
                started_at=started_at)

            rec = store.get_run(run_id)
            rec["duration_s"] = time.monotonic() - t0
            rec["artifacts"] = artifacts
            rec["n_missing_coords"] = n_missing
            if inputs_report is not None:
                rec["inputs_report"] = inputs_report
            if events_report is not None:
                rec["events_report"] = events_report
            return rec
        except Exception as e:
            store.fail_run(run_id, e)
            raise
    finally:
        store.close()


def _failed_run_raw_path(db_path):
    """Best-effort raw_path of the most recent run (the one that just failed
    in analyze). Returns None when the store is unreachable."""
    try:
        store = store_mod.RunStore(db_path)
        try:
            latest = store.latest_run()
            return (latest or {}).get("raw_path")
        finally:
            store.close()
    except Exception:
        return None


def _no_analyzer_message(raw_path):
    where = (f"\n\n  Collection output was saved to: {raw_path}"
             if raw_path else "")
    return (
        "ERROR: the analyze step is the LLM subagent pass (SKILL.md Step 3) "
        "and this CLI ships no default analyzer.\n"
        "  Run the full workflow via the travel-research agent skill, or "
        "re-run with:\n"
        "    python -m travel_assistant.research "
        "--from-analysis <data/analysis/*_places_*.json>" + where
    )


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Run the travel-assistant research pipeline.")
    ap.add_argument("--destination",
                    help="e.g. 'Kyoto' (optional with --from-analysis)")
    ap.add_argument("--vibe", default="all")
    ap.add_argument("--dates-start", default=None)
    ap.add_argument("--dates-end", default=None)
    ap.add_argument("--budget-tier", default=None)
    ap.add_argument("--brief", default=None,
                    help="free-text brief parsed into run inputs, e.g. "
                         "'3 foodie days, staying in Williamsburg, $150/day'")
    ap.add_argument("--interests", default=None,
                    help="comma-separated interests (food, sights, cafes, "
                         "nightlife, shopping, ...)")
    ap.add_argument("--base-area", default=None,
                    help="neighbourhood to anchor ranking to")
    ap.add_argument("--budget-per-day", type=float, default=None)
    ap.add_argument("--exclude-visited", action="store_true",
                    help="drop places marked visited in earlier runs")
    ap.add_argument("--from-events", default=None,
                    help="JSON events file (list or {events: [...]}) to "
                         "attach to places for the trip dates (issue #193)")
    ap.add_argument("--queries",
                    help="comma-separated rednote search terms for collect")
    ap.add_argument("--n", type=int, default=6, dest="n_per_query")
    ap.add_argument("--collector", default="rednote",
                    choices=["rednote", "websearch"],
                    help="which source collector to run (default: rednote); "
                         "websearch needs a configured search backend and "
                         "will fail loudly without one")
    ap.add_argument("--from-raw",
                    help="replay a saved data/raw/*.json (skip collect)")
    ap.add_argument("--from-analysis",
                    help="replay a saved data/analysis/*_places_*.json "
                         "(skip collect+analyze)")
    ap.add_argument("--no-analyze", action="store_true",
                    help="stop after collection and print the raw output "
                         "path (the analyze step needs the LLM subagent "
                         "pass — SKILL.md Step 3 — or --from-analysis)")
    ap.add_argument("--skip-geocode", action="store_true",
                    help="do not call Nominatim; places without coords are "
                         "skipped from the KML/HTML")
    ap.add_argument("--region", default="",
                    help="region appended to CSV addresses, e.g. 'BC, Canada'")
    ap.add_argument("--db", default=None, help="run-store SQLite path")
    a = ap.parse_args(argv)

    dates = None
    if a.dates_start or a.dates_end:
        dates = {"start": a.dates_start, "end": a.dates_end}
    inputs = None
    if a.brief or a.interests or a.base_area or a.budget_per_day \
            or a.exclude_visited or a.budget_tier or a.dates_start \
            or a.dates_end:
        inputs = {
            "brief": a.brief,
            "interests": [i.strip() for i in a.interests.split(",")]
            if a.interests else None,
            "base_area": a.base_area,
            "budget_per_day": a.budget_per_day,
            "exclude_visited": a.exclude_visited or None,
        }
    try:
        rec = research(
            destination=a.destination, vibe=a.vibe, dates=dates,
            budget_tier=a.budget_tier, inputs=inputs,
            from_events=a.from_events,
            queries=[q.strip() for q in a.queries.split(",")] if a.queries else None,
            n_per_query=a.n_per_query,
            from_raw=a.from_raw, from_analysis=a.from_analysis,
            collector=collectors_mod.collector_for(a.collector)(),
            skip_geocode=a.skip_geocode, region=a.region, db_path=a.db,
            no_analyze=a.no_analyze)
    except NotImplementedError as e:
        # analyze_raw deliberately raises when no analyzer is configured
        # (the LLM subagent pass); translate it into a clean CLI error.
        if "No analyzer configured" not in str(e):
            raise
        print(_no_analyzer_message(_failed_run_raw_path(a.db)),
              file=sys.stderr)
        return 2
    if rec.get("no_analyze"):
        print(f"run #{rec['id']} [{rec['status']}] {rec['destination']} "
              f"-- collection only (--no-analyze), "
              f"{rec['duration_s']:.1f}s")
        print(f"  raw      : {rec['raw_path']}")
        db = a.db or paths.runs_db_path()
        print(f"  run store: run #{rec['id']} recorded in {db}")
        return 0
    art = rec["artifacts"]
    print(f"run #{rec['id']} [{rec['status']}] {rec['destination']} "
          f"({rec['n_places']} places, {rec['n_geocoded']} geocoded, "
          f"{rec['n_missing_coords']} without coords, "
          f"{rec['duration_s']:.1f}s)")
    print(f"  analysis : {rec['analysis_path']}")
    print(f"  kml      : {art['kml_path']} ({art['n_pins']} pins)")
    print(f"  map html : {art['map_html_path']}")
    print(f"  csv      : {art['csv_path']} ({art['n_csv_rows']} rows)")
    print(f"  summary  : {art['text_path']}")
    db = a.db or paths.runs_db_path()
    print(f"  run store: run #{rec['id']} recorded in {db}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
