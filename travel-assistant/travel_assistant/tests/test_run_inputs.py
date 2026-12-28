"""Run-inputs schema tests (issue #196).

Fixture: a tiny destination where each v1 input demonstrably changes the
output. Places carry only fields a real analyzer emits (type/area/tags/
price_hint), so a fit reason can only come from real data.
"""
import copy
import os
import tempfile

os.environ.setdefault("TA_OFFLINE", "1")

import pytest

from travel_assistant import run_inputs as ri
from travel_assistant import store as store_mod


def _place(name, type_, area, mentions, tags=(), price_hint=None):
    return {"name": name, "type": type_, "area": area,
            "why_loved": f"people love {name}", "source_urls": ["https://x.example/1"],
            "mention_count": mentions, "sentiment": "positive",
            "tags": list(tags), "map_link": None, "rating": None,
            "lat": 40.7, "lng": -73.9, "price_hint": price_hint}


def fixture_analysis():
    return {"destination": "New York City", "generated_at": "2026-01-01T00:00:00Z",
            "source_mode": "fallback",
            "places": [
                _place("Fancy Tasting Room", "restaurant", "Midtown", 9,
                       tags=["fine dining", "$$$"]),
                _place("Dollar Slice", "restaurant", "Williamsburg", 4,
                       tags=["cheap"]),
                _place("Williamsburg Roasters", "cafe", "Williamsburg", 6),
                _place("Midtown Museum", "sight", "Midtown", 8),
                _place("Summer Rooftop", "bar", "Williamsburg", 7,
                       tags=["summer-only"]),
            ]}


def names(analysis):
    return [p["name"] for p in analysis["places"]]


# -- normalize ------------------------------------------------------------
def test_normalize_destination_only_degrades_gracefully():
    out = ri.normalize_inputs({}, destination="Lisbon")
    assert out["destination"] == "Lisbon"
    assert out["dates"] is None and out["budget_tier"] is None
    assert out["interests"] == [] and out["base_area"] is None


def test_normalize_requires_destination():
    with pytest.raises(ValueError):
        ri.normalize_inputs({})


def test_normalize_rejects_bad_tier_and_dates():
    with pytest.raises(ValueError):
        ri.normalize_inputs({"budget_tier": "luxury"}, destination="X")
    with pytest.raises(ValueError):
        ri.normalize_inputs({"dates": {"start": "Jan 3"}}, destination="X")
    with pytest.raises(ValueError):
        ri.normalize_inputs(
            {"dates": {"start": "2026-02-02", "end": "2026-02-01"}},
            destination="X")


def test_normalize_maps_vibe_and_per_day():
    out = ri.normalize_inputs(
        {"vibe": "food", "budget_per_day": 150}, destination="X")
    assert out["interests"] == ["restaurant"]
    assert out["budget_tier"] == "mid" and out["budget_per_day"] == 150.0


def test_parse_brief_extracts_money_base_and_interests():
    parsed = ri.parse_brief(
        "3 foodie days in NYC, staying in Williamsburg, ~$150/day, love coffee")
    out = ri.normalize_inputs(parsed, destination="New York City")
    assert out["budget_per_day"] == 150.0 and out["budget_tier"] == "mid"
    assert out["base_area"] == "Williamsburg"
    assert "cafe" in out["interests"]


def test_build_queries_reflect_inputs():
    q = ri.build_queries("Kyoto", {"interests": ["restaurant"],
                                   "base_area": "Gion"})
    assert q[0] == "Kyoto" and any("food" in t for t in q)
    assert any("Gion" in t for t in q)
    assert ri.build_queries("Kyoto", {}) == ["Kyoto"]


# -- apply: each v1 input changes the output -------------------------------
def test_destination_only_keeps_mention_order():
    a = fixture_analysis()
    ri.apply_inputs(a, ri.normalize_inputs({}, destination="New York City"))
    assert names(a) == ["Fancy Tasting Room", "Midtown Museum",
                        "Summer Rooftop", "Williamsburg Roasters", "Dollar Slice"]


def test_interests_reorder_and_explain():
    a = fixture_analysis()
    inp = ri.normalize_inputs({"interests": ["cafe"]},
                              destination="New York City")
    ri.apply_inputs(a, inp)
    assert names(a)[0] == "Williamsburg Roasters"
    top = a["places"][0]
    assert any("cafe interest" in r for r in top["fit_reasons"])


def test_base_area_reorders_and_explains():
    a = fixture_analysis()
    inp = ri.normalize_inputs({"base_area": "Williamsburg"},
                              destination="New York City")
    ri.apply_inputs(a, inp)
    williamsburg = [p for p in a["places"] if p["area"] == "Williamsburg"]
    assert williamsburg[0]["fit_reasons"]
    assert any("base in Williamsburg" in r for r in williamsburg[0]["fit_reasons"])
    # base boost lifts the 6-mention cafe above the 8-mention museum
    assert names(a).index("Williamsburg Roasters") < names(a).index("Midtown Museum")


def test_shoestring_budget_filters_splurge():
    a = fixture_analysis()
    inp = ri.normalize_inputs({"budget_tier": "shoestring"},
                              destination="New York City")
    rep = ri.apply_inputs(a, inp)
    assert "Fancy Tasting Room" not in names(a)
    assert rep["excluded_budget"] == ["Fancy Tasting Room"]
    assert "Dollar Slice" in names(a)


def test_dates_flag_out_of_season_places():
    a = fixture_analysis()
    inp = ri.normalize_inputs(
        {"dates": {"start": "2026-12-10", "end": "2026-12-12"}},
        destination="New York City")
    ri.apply_inputs(a, inp)
    rooftop = next(p for p in a["places"] if p["name"] == "Summer Rooftop")
    assert any("summer-only" in r for r in rooftop["fit_reasons"])
    # demoted below the 6-mention cafe it used to beat on mentions alone
    assert names(a).index("Summer Rooftop") > names(a).index("Williamsburg Roasters")


def test_visited_exclusion_by_name():
    a = fixture_analysis()
    inp = ri.normalize_inputs(
        {"visited": ["midtown museum"], "exclude_visited": True},
        destination="New York City")
    rep = ri.apply_inputs(a, inp, visited_names=["Dollar Slice"])
    assert "Midtown Museum" not in names(a) and "Dollar Slice" not in names(a)
    assert sorted(rep["excluded_visited"]) == ["Dollar Slice", "Midtown Museum"]


# -- end-to-end through research() -----------------------------------------
def test_research_replay_honours_inputs_and_records_them():
    from travel_assistant import paths
    from travel_assistant.research import research as research_fn

    fixture = paths.PROJECT_DIR / "data" / "analysis" / \
        "vancouver_places_20260709_030913.json"
    old = os.environ.get("TA_DATA_ROOT")
    os.environ["TA_DATA_ROOT"] = tempfile.mkdtemp(prefix="ta_inputs_")
    try:
        rec = research_fn(
            destination="Vancouver, BC", from_analysis=str(fixture),
            skip_geocode=True, region="BC, Canada",
            inputs={"interests": ["cafes"], "base_area": "Gastown",
                    "budget_tier": "mid",
                    "dates": {"start": "2026-12-08", "end": "2026-12-12"}})
        assert rec["status"] == "complete"
        assert rec["inputs"]["interests"] == ["cafe"]
        assert rec["inputs"]["base_area"] == "Gastown"
        assert rec["date_start"] == "2026-12-08"
        assert rec["inputs_report"]["n_ranked"] == rec["n_places"]
        saved = store_mod.RunStore().get_run(rec["id"])
        assert saved["inputs"]["budget_tier"] == "mid"
        top = saved["places"][0]
        assert top["category"] == "cafe"  # interests re-ranked the fixture
    finally:
        if old is None:
            os.environ.pop("TA_DATA_ROOT", None)
        else:
            os.environ["TA_DATA_ROOT"] = old


# -- persistence + feedback loop -------------------------------------------
def test_store_inputs_roundtrip_and_visited_loop(tmp_path):
    db = str(tmp_path / "runs.db")
    st = store_mod.RunStore(db)
    try:
        inp = ri.normalize_inputs({"budget_tier": "mid", "interests": ["food"]},
                                  destination="New York City")
        rid = st.create_run(destination="New York City", slug="new_york_city",
                            inputs=inp)
        st.add_places(rid, fixture_analysis()["places"])
        assert st.get_run(rid)["inputs"]["budget_tier"] == "mid"
        assert st.mark_visited(rid, ["Dollar Slice", "No Such Place"]) == 1
        assert st.visited_names("New York City") == ["Dollar Slice"]
        assert st.visited_names("Elsewhere") == []
        # a later run with exclude_visited drops it
        a = fixture_analysis()
        inp2 = ri.normalize_inputs({"exclude_visited": True},
                                   destination="New York City")
        ri.apply_inputs(a, inp2, visited_names=st.visited_names("New York City"))
        assert "Dollar Slice" not in names(a)
    finally:
        st.close()
