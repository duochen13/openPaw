"""Text-summary tests (issue #195): the no-map deliverable."""
import os
import tempfile

os.environ.setdefault("TA_OFFLINE", "1")

from travel_assistant import text_summary as ts


def _place(name, type_, area, mentions, **kw):
    p = {"name": name, "type": type_, "area": area,
         "why_loved": f"verbatim love for {name}",
         "source_urls": ["https://src.example/post"],
         "mention_count": mentions, "sentiment": "positive", "tags": [],
         "map_link": f"https://maps.example/{name.replace(' ', '+')}",
         "rating": 4.5, "lat": 40.7, "lng": -73.9}
    p.update(kw)
    return p


def analysis():
    return {"destination": "New York City", "generated_at": "2026-01-01T00:00:00Z",
            "source_mode": "fallback",
            "places": [
                _place("No Coords Gem", "restaurant", "Williamsburg", 9,
                       lat=None, lng=None),
                _place("Midtown Museum", "sight", "Midtown", 8),
                _place("Williamsburg Roasters", "cafe", "Williamsburg", 6),
            ]}


def test_summary_has_everything_the_map_cannot_show():
    out = ts.render_summary(analysis())
    # coord-less place appears (dropped from map pins today)
    assert "No Coords Gem" in out
    # verbatim quote, per-place maps link, source link, rating
    assert "> verbatim love for Midtown Museum" in out
    assert "[Google Maps](https://maps.example/Midtown+Museum)" in out
    assert "[Source](https://src.example/post)" in out
    assert "⭐ 4.5" in out
    # grouped by area, ranked within group (9-mention gem leads overall)
    assert "## Williamsburg" in out and "## Midtown" in out
    assert out.index("No Coords Gem") < out.index("Williamsburg Roasters")


def test_summary_uses_fit_reasons_and_inputs_line():
    a = analysis()
    a["places"][1]["fit_reasons"] = ["matches your sight interest"]
    a["inputs"] = {"dates": {"start": "2026-12-10", "end": "2026-12-12"},
                    "budget_tier": "mid", "interests": ["sight"],
                    "base_area": "Midtown"}
    out = ts.render_summary(a)
    assert "2026-12-10 → 2026-12-12" in out
    assert "Why it fits: matches your sight interest" in out


def test_summary_renders_event_dates_inline():
    a = analysis()
    a["places"][0]["event"] = {"name": "Winter Market",
                               "start_date": "2026-12-10",
                               "end_date": "2026-12-12",
                               "source_url": "https://src.example/ev"}
    out = ts.render_summary(a)
    assert "**Event:** Winter Market (2026-12-10 → 2026-12-12)" in out


def test_write_summary_lands_next_to_maps(tmp_path):
    path = ts.write_summary(analysis(), out_dir=str(tmp_path), ts="20260101_000000")
    assert path.endswith("new_york_city_summary_20260101_000000.md")
    assert "Travel — New York City" in open(path, encoding="utf-8").read()


def test_research_run_produces_summary_artifact():
    from travel_assistant import paths
    from travel_assistant.research import research as research_fn

    fixture = paths.PROJECT_DIR / "data" / "analysis" / \
        "vancouver_places_20260709_030913.json"
    old = os.environ.get("TA_DATA_ROOT")
    tmp = tempfile.mkdtemp(prefix="ta_summary_")
    os.environ["TA_DATA_ROOT"] = tmp
    try:
        rec = research_fn(destination="Vancouver, BC",
                          from_analysis=str(fixture), skip_geocode=True,
                          region="BC, Canada")
        text_path = rec["artifacts"]["text_path"]
        assert os.path.exists(text_path)
        body = open(text_path, encoding="utf-8").read()
        assert body.startswith("# Travel — Vancouver, BC")
        assert rec["text_path"] == text_path  # recorded on the run row
        # all 39 places incl. the 14 without coords
        assert body.count("\n### ") == 39
    finally:
        if old is None:
            os.environ.pop("TA_DATA_ROOT", None)
        else:
            os.environ["TA_DATA_ROOT"] = old
