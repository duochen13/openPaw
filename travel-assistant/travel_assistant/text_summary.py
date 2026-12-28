"""First-class text rendering of a research run (issue #195).

Google offers no API that writes pins into a user's own Maps account, and
the generated map HTML needs a Maps JS key — so when the map can't render
for the user, the run still needs a deliverable that reads like a trip
plan, not a raw JSON dump. This module renders that Markdown summary
from the same validated analysis object the map/KML/CSV are built from:

- ranked (fit_score, then mention count) and grouped by area;
- every place keeps its verbatim why-loved quote, a tappable per-place
  Google Maps link (map_link), and its source link — tapping a link on a
  phone opens that place in the user's own Maps app;
- places without coordinates are included (they never reach map pins);
- fit reasons (issue #196) and event dates (issue #193) render inline
  when present.

CLI: python -m travel_assistant.text_summary <analysis.json> [-o out.md]
With no -o, the summary is written next to the map artifacts as
data/maps/{slug}_summary_{ts}.md and also printed.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import paths


def _rank_key(p):
    return (-(p.get("fit_score") if p.get("fit_score") is not None
              else p.get("mention_count") or 0),
            -(p.get("mention_count") or 0),
            str(p.get("name") or ""))


def _inputs_line(inputs):
    if not inputs:
        return None
    bits = []
    dates = inputs.get("dates") or {}
    if dates.get("start"):
        bits.append(f"{dates['start']} → {dates.get('end') or dates['start']}")
    if inputs.get("budget_tier"):
        bits.append(f"budget: {inputs['budget_tier']}")
    if inputs.get("interests"):
        bits.append("interests: " + ", ".join(inputs["interests"]))
    if inputs.get("base_area"):
        bits.append(f"base: {inputs['base_area']}")
    return " · ".join(bits) if bits else None


def render_summary(analysis, inputs=None):
    """Render the Markdown summary for one analysis object."""
    inputs = inputs if inputs is not None else analysis.get("inputs")
    dest = analysis.get("destination", "Trip")
    places = sorted(analysis.get("places", []), key=_rank_key)

    lines = [f"# Travel — {dest}", ""]
    line = _inputs_line(inputs)
    if line:
        lines += [f"_{line}_", ""]
    lines += [f"{len(places)} places, ranked by fit and mentions. "
              f"Tap a Maps link to open the place in your Google Maps app.",
              ""]

    # Group by area; groups ordered by their best-ranked place.
    groups, order = {}, []
    for p in places:
        area = (p.get("area") or "Other areas").strip() or "Other areas"
        if area not in groups:
            groups[area] = []
            order.append(area)
        groups[area].append(p)

    n = 0
    for area in order:
        lines += [f"## {area}", ""]
        for p in groups[area]:
            n += 1
            meta = " · ".join(x for x in [p.get("type"), p.get("area")] if x)
            rating = f" ⭐ {p['rating']}" if isinstance(p.get("rating"),
                                                         (int, float)) else ""
            lines.append(f"### {n}. {p.get('name', 'Unnamed')} — {meta}{rating}")
            if p.get("why_loved"):
                lines.append(f"> {p['why_loved']}")
            ev = p.get("event")
            if ev:
                when = ev.get("start_date") or ""
                if ev.get("end_date") and ev["end_date"] != when:
                    when += f" → {ev['end_date']}"
                lines.append(f"**Event:** {ev.get('name', 'Event')} ({when})")
            if p.get("fit_reasons"):
                lines.append("Why it fits: " + "; ".join(p["fit_reasons"]))
            links = []
            if p.get("map_link"):
                links.append(f"[Google Maps]({p['map_link']})")
            src = (p.get("source_urls") or [None])[0]
            if src:
                links.append(f"[Source]({src})")
            if links:
                lines.append(" · ".join(links))
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_summary(analysis, out_dir=None, ts=None):
    """Write {slug}_summary_{ts}.md next to the map artifacts."""
    out_dir = Path(out_dir) if out_dir else paths.maps_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = ts or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    slug = paths.slugify(analysis.get("destination", "trip"))
    path = out_dir / f"{slug}_summary_{ts}.md"
    path.write_text(render_summary(analysis), encoding="utf-8")
    return str(path)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Render the Markdown text summary for a places file.")
    ap.add_argument("file", help="data/analysis/{slug}_places_*.json")
    ap.add_argument("-o", "--out", default=None,
                    help="output path (default: data/maps/{slug}_summary_{ts}.md)")
    a = ap.parse_args(argv)
    with open(a.file, encoding="utf-8") as f:
        analysis = json.load(f)
    text = render_summary(analysis)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
        print(a.out)
    else:
        print(write_summary(analysis))
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
