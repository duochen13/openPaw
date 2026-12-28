"""Events-stage tests (issue #193): time/event-aware recommendations."""
import os
import tempfile

os.environ.setdefault("TA_OFFLINE", "1")

import pytest

from travel_assistant.stages import events as ev_mod

DATES = {"start": "2026-12-10", "end": "2026-12-12"}


def _place(name, mentions):
    return {"name": name, "type": "cafe", "area": "Williamsburg",
            "why_loved": f"love {name}", "source_urls": ["https://x.example/1"],
            "mention_count": mentions, "sentiment": "positive", "tags": [],
            "map_link": None, "rating": None, "lat": 40.7, "lng": -73.9}


def analysis():
    return {"destination": "New York City", "generated_at": "2026-01-01T00:00:00Z",
            "source_mode": "fallback",
            "places": [_place("Big Museum", 9), _place("Tiny Cafe", 3)]}


def _ev(name, place, start, end=None, url="https://events.example/x"):
    return {"name": name, "place_name": place, "start_date": start,
            "end_date": end or start, "source_url": url}


def test_in_window_event_attaches_boosts_and_explains():
    a = analysis()
    rep = ev_mod.apply_events(
        a, [_ev("Winter Market", "Tiny Cafe", "2026-12-11")], DATES)
    cafe = a["places"][0]
    assert cafe["name"] == "Tiny Cafe"  # boosted above the 9-mention museum
    assert cafe["event"]["name"] == "Winter Market"
    assert cafe["event"]["source_url"].startswith("https://")
    assert any("Winter Market" in r for r in cafe["fit_reasons"])
    assert rep["attached"] == ["Winter Market"]
    assert a["events"][0]["place_name"] == "Tiny Cafe"


def test_expired_and_future_events_never_shown_as_upcoming():
    a = analysis()
    rep = ev_mod.apply_events(a, [
        _ev("Last Month Fair", "Tiny Cafe", "2026-11-01", "2026-11-02"),
        _ev("Next Year Gala", "Tiny Cafe", "2027-01-05"),
    ], DATES)
    assert rep["expired"] == ["Last Month Fair"]
    assert rep["outside_window"] == ["Next Year Gala"]
    assert all("event" not in p for p in a["places"])
    assert "events" not in a


def test_no_dates_is_evergreen_noop():
    a = analysis()
    rep = ev_mod.apply_events(a, [_ev("Fair", "Tiny Cafe", "2026-12-11")], None)
    assert rep["skipped_no_dates"] is True
    assert all("event" not in p for p in a["places"])


def test_unattached_event_is_dropped_not_guessed():
    a = analysis()
    rep = ev_mod.apply_events(
        a, [_ev("Ghost Fest", "No Such Place", "2026-12-11")], DATES)
    assert rep["dropped_unattached"] == ["Ghost Fest"]


def test_event_validation_rejects_invented_or_unsafe_records():
    with pytest.raises(ValueError):
        ev_mod.validate_events([_ev("X", "Tiny Cafe", "2026-12-11",
                                    url="javascript:alert(1)")])
    with pytest.raises(ValueError):
        ev_mod.validate_events([_ev("X", "Tiny Cafe", "Dec 11")])
    with pytest.raises(ValueError):
        ev_mod.validate_events(
            [{"place_name": "Tiny Cafe", "start_date": "2026-12-11",
              "source_url": "https://e.example"}])  # missing name


def test_research_replay_attaches_events_end_to_end():
    from travel_assistant import paths
    from travel_assistant.research import research as research_fn

    fixture = paths.PROJECT_DIR / "data" / "analysis" / \
        "vancouver_places_20260709_030913.json"
    old = os.environ.get("TA_DATA_ROOT")
    os.environ["TA_DATA_ROOT"] = tempfile.mkdtemp(prefix="ta_events_")
    try:
        rec = research_fn(
            destination="Vancouver, BC", from_analysis=str(fixture),
            skip_geocode=True, region="BC, Canada",
            dates={"start": "2026-12-08", "end": "2026-12-12"},
            events=[_ev("Festive Lights", "Capilano Suspension Bridge",
                        "2026-12-09", "2026-12-11",
                        url="https://capbridge.example/lights"),
                    _ev("Old Fair", "Revolver", "2026-10-01", "2026-10-02")])
        assert rec["events_report"]["attached"] == ["Festive Lights"]
        assert rec["events_report"]["expired"] == ["Old Fair"]
        # event fields ride along into the KML export
        kml = open(rec["artifacts"]["kml_path"], encoding="utf-8").read()
        assert "Festive Lights" in kml and "2026-12-09" in kml
        html = open(rec["artifacts"]["map_html_path"], encoding="utf-8").read()
        assert "Festive Lights" in html
        summary = open(rec["artifacts"]["text_path"], encoding="utf-8").read()
        assert "Festive Lights (2026-12-09" in summary
    finally:
        if old is None:
            os.environ.pop("TA_DATA_ROOT", None)
        else:
            os.environ["TA_DATA_ROOT"] = old
