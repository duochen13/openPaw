"""Events stage: time/event-aware recommendations (issue #193).

Evergreen places answer "what is generally loved here"; events answer
"what should I do on *this* trip, on *these* dates". An events file is a
JSON list (or {"events": [...]}) of records collected during research,
each tracing to a real source URL — never invented, like places:

    {"name": "Winter Market", "place_name": "Williamsburg Roasters",
     "start_date": "2026-12-10", "end_date": "2026-12-12",
     "source_url": "https://example.com/market"}

apply_events(analysis, events, dates):
- no trip dates -> no-op (the evergreen flow is untouched);
- events outside the window are excluded; events already past at trip
  start are reported as expired and never shown as upcoming;
- an in-window event attaches to its place (place["event"]), boosts
  its fit_score so it re-ranks upward, and adds a fit reason;
- events naming a place the analysis does not contain are reported as
  dropped, not attached to a guessed place.
"""
import json
from datetime import date

from .. import schema
from ..run_inputs import _norm_name

EVENT_BOOST = 10.0


def _iso(value, field, idx):
    try:
        return date.fromisoformat(str(value)).isoformat()
    except (TypeError, ValueError):
        raise ValueError(f"events[{idx}].{field} must be YYYY-MM-DD, got {value!r}")


def validate_events(events):
    """Normalize event records or raise ValueError on the first bad one."""
    out = []
    for i, ev in enumerate(events or []):
        if not ev.get("name"):
            raise ValueError(f"events[{i}].name is required")
        if not ev.get("place_name"):
            raise ValueError(f"events[{i}].place_name is required")
        if not schema.is_safe_url(ev.get("source_url") or ""):
            raise ValueError(
                f"events[{i}].source_url must be an http(s) URL, "
                f"got {ev.get('source_url')!r}")
        start = _iso(ev.get("start_date"), "start_date", i)
        end = _iso(ev.get("end_date") or start, "end_date", i)
        if end < start:
            raise ValueError(f"events[{i}] ends {end} before it starts {start}")
        out.append({"name": str(ev["name"]), "place_name": str(ev["place_name"]),
                    "start_date": start, "end_date": end,
                    "source_url": ev["source_url"]})
    return out


def load_events(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("events", [])
    return validate_events(data)


def apply_events(analysis, events, dates):
    """Attach in-window events to their places, in place. See module doc."""
    report = {"attached": [], "expired": [], "outside_window": [],
              "dropped_unattached": [], "skipped_no_dates": False}
    events = validate_events(events)
    if not dates or not dates.get("start"):
        report["skipped_no_dates"] = True
        return report
    start = dates["start"]
    end = dates.get("end") or start

    by_name = {_norm_name(p.get("name")): p
               for p in analysis.get("places", [])}
    attached = []
    for ev in events:
        if ev["end_date"] < start:
            report["expired"].append(ev["name"])
            continue
        if ev["start_date"] > end:
            report["outside_window"].append(ev["name"])
            continue
        place = by_name.get(_norm_name(ev["place_name"]))
        if place is None:
            report["dropped_unattached"].append(ev["name"])
            continue
        place["event"] = {k: ev[k] for k in
                          ("name", "start_date", "end_date", "source_url")}
        base = place.get("fit_score")
        place["fit_score"] = (float(base) if base is not None
                              else float(place.get("mention_count") or 0)) \
            + EVENT_BOOST
        reasons = list(place.get("fit_reasons") or [])
        reasons.append(
            f"event during your trip: {ev['name']} "
            f"({ev['start_date']} → {ev['end_date']})")
        place["fit_reasons"] = reasons
        attached.append(ev)
        report["attached"].append(ev["name"])

    if attached:
        analysis["places"].sort(
            key=lambda p: (-(p.get("fit_score")
                             if p.get("fit_score") is not None
                             else p.get("mention_count") or 0),
                           -(p.get("mention_count") or 0),
                           str(p.get("name") or "")))
        analysis["events"] = attached
    return report
