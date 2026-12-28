"""Run-inputs schema for a research run (issue #196).

A run used to take essentially one input — a destination string — so a
backpacker on $40/day and a foodie on $400/day got the same list for the
same city. This module defines the v1 input schema, normalizes and
validates it, parses a free-text brief into it, and applies it to an
analysis object (filter + re-rank + per-place fit reasons).

Schema (all fields optional except `destination`):

    destination    str   required, e.g. "New York City"
    brief          str   original free-text brief, recorded verbatim
    dates          dict  {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}
    budget_tier    str   "shoestring" | "mid" | "splurge"
    budget_per_day float per-day budget in the user's currency units
    interests      list  place types / vibe words (see INTEREST_ALIASES)
    base_area      str   neighbourhood the user stays in / anchors to
    base_lat/lng   float optional coordinates of the base
    exclude_visited bool drop places marked visited in earlier runs
    visited        list  explicit place names to exclude (e.g. from Notion)

Missing optional inputs degrade to the pre-#196 behaviour: mention-count
ranking, no filtering. `apply_inputs` never invents data — a place only
earns a fit reason from fields it actually carries (type, area, tags,
price_hint).
"""
import re
from datetime import date

BUDGET_TIERS = ("shoestring", "mid", "splurge")

# User-facing interest words -> analyzer place types (schema.TYPES).
INTEREST_ALIASES = {
    "food": "restaurant", "restaurant": "restaurant", "restaurants": "restaurant",
    "eat": "restaurant", "eats": "restaurant", "dining": "restaurant",
    "sight": "sight", "sights": "sight", "sightseeing": "sight",
    "outdoors": "sight", "museum": "sight", "museums": "sight",
    "cafe": "cafe", "cafes": "cafe", "coffee": "cafe", "bakery": "cafe",
    "bar": "bar", "bars": "bar", "nightlife": "bar", "drinks": "bar",
    "shop": "shop", "shops": "shop", "shopping": "shop", "market": "shop",
    "markets": "shop", "other": "other",
}

# Tag/price words that mark a place as splurge-tier for budget filtering.
_SPLURGE_WORDS = ("splurge", "luxury", "expensive", "upscale", "fine dining",
                  "$$$", "$$$$")
_CHEAP_WORDS = ("cheap", "budget", "shoestring", "$", "affordable")

_SEASON_TAGS = {"summer-only": (6, 7, 8), "winter-only": (12, 1, 2)}

# Interest keyword -> collector search-term word (rednote-style queries are
# destination + intent word; keep the English intent word here, the
# collector layer owns translation).
_QUERY_WORDS = {"restaurant": "food", "sight": "must see", "cafe": "cafe",
                "bar": "nightlife", "shop": "shopping", "other": "guide"}


def _norm_interest(word):
    return INTEREST_ALIASES.get(str(word).strip().lower())


def tier_for_per_day(amount):
    """Map a per-day budget to a tier. Thresholds are per-day, whole-trip
    spend divided by days belongs to the caller."""
    if amount is None:
        return None
    if amount < 60:
        return "shoestring"
    if amount <= 200:
        return "mid"
    return "splurge"


def _parse_iso(value, field):
    if value is None:
        return None
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise ValueError(f"inputs.dates.{field} must be YYYY-MM-DD, got {value!r}")


def normalize_inputs(raw, *, destination=None):
    """Validate + normalize a raw inputs dict into the canonical schema.

    Raises ValueError on an unknown budget tier, malformed or reversed
    dates, or a missing destination. Unknown interests are dropped (they
    cannot match a place type); everything else passes through.
    """
    raw = dict(raw or {})
    dest = raw.get("destination") or destination
    if not dest:
        raise ValueError("run inputs require a destination")
    out = {"destination": dest, "brief": raw.get("brief")}

    dates_in = raw.get("dates") or {}
    start = _parse_iso(dates_in.get("start") or raw.get("date_start"), "start")
    end = _parse_iso(dates_in.get("end") or raw.get("date_end"), "end")
    if start and end and end < start:
        raise ValueError(f"inputs.dates end {end} is before start {start}")
    out["dates"] = {"start": start, "end": end} if (start or end) else None

    tier = raw.get("budget_tier")
    per_day = raw.get("budget_per_day")
    if per_day is not None:
        per_day = float(per_day)
        tier = tier or tier_for_per_day(per_day)
    if tier is not None:
        tier = str(tier).strip().lower()
        if tier not in BUDGET_TIERS:
            raise ValueError(
                f"budget_tier must be one of {list(BUDGET_TIERS)}, got {tier!r}")
    out["budget_tier"] = tier
    out["budget_per_day"] = per_day

    interests = []
    for w in raw.get("interests") or []:
        t = _norm_interest(w)
        if t and t not in interests:
            interests.append(t)
    # Legacy single-word vibe maps onto interests when it names a type.
    vibe_t = _norm_interest(raw.get("vibe") or "")
    if vibe_t and vibe_t not in interests:
        interests.append(vibe_t)
    out["interests"] = interests

    out["base_area"] = (str(raw["base_area"]).strip() or None) \
        if raw.get("base_area") else None
    out["base_lat"] = float(raw["base_lat"]) if raw.get("base_lat") is not None else None
    out["base_lng"] = float(raw["base_lng"]) if raw.get("base_lng") is not None else None
    out["exclude_visited"] = bool(raw.get("exclude_visited"))
    out["visited"] = [str(v) for v in raw.get("visited") or []]
    return out


_MONEY_RE = re.compile(r"\$\s*(\d+(?:\.\d+)?)\s*(?:/\s*day|per day|a day)?", re.I)
_BASE_RE = re.compile(r"(?:staying|based|stay|hotel)\s+(?:in|near|around)\s+"
                      r"([A-Z][A-Za-z'’\- ]+?)(?=[,.;]|$|\s+for\s|\s+on\s)", re.M)


def parse_brief(brief):
    """Extract structured inputs from a free-text brief (deterministic).

    The brief itself is always recorded verbatim by the caller; this only
    lifts out what it can state plainly — a $/day figure, a staying-in
    area, and interest keywords — and leaves the rest to assumptions.
    """
    text = brief or ""
    out = {"brief": brief}
    m = _MONEY_RE.search(text)
    if m:
        out["budget_per_day"] = float(m.group(1))
    m = _BASE_RE.search(text)
    if m:
        out["base_area"] = m.group(1).strip()
    low = " " + text.lower() + " "
    interests = []
    for word, ptype in INTEREST_ALIASES.items():
        if f" {word} " in low or f" {word}," in low or f" {word}." in low:
            if ptype not in interests:
                interests.append(ptype)
    if interests:
        out["interests"] = interests
    return out


def merge_inputs(*layers):
    """Merge input dicts left-to-right; later non-empty values win.

    `dates` merges per-key and `interests`/`visited` union, so a brief can
    supply the base and explicit flags only override what they set.
    """
    out = {}
    for layer in layers:
        if not layer:
            continue
        for k, v in layer.items():
            if v in (None, "", [], {}):
                continue
            if k == "dates" and isinstance(v, dict):
                merged = dict(out.get("dates") or {})
                merged.update({kk: vv for kk, vv in v.items() if vv})
                out["dates"] = merged
            elif k in ("interests", "visited"):
                cur = list(out.get(k) or [])
                for item in v:
                    if item not in cur:
                        cur.append(item)
                out[k] = cur
            else:
                out[k] = v
    return out


def build_queries(destination, inputs):
    """Collector search terms derived from the inputs.

    Falls back to destination-only terms (today's behaviour) when no
    interests or base area are known.
    """
    inputs = inputs or {}
    terms, seen = [], set()

    def add(t):
        t = " ".join(str(t).split())
        if t and t.lower() not in seen:
            seen.add(t.lower())
            terms.append(t)

    add(destination)
    for ptype in inputs.get("interests") or []:
        add(f"{destination} {_QUERY_WORDS.get(ptype, ptype)}")
    if inputs.get("base_area"):
        add(f"{inputs['base_area']} {destination} guide")
    return terms


def price_tier_of(place):
    """Best-effort price tier of a place from price_hint/tags, else None."""
    text = " ".join([str(place.get("price_hint") or "")]
                    + [str(t) for t in place.get("tags") or []]).lower()
    if any(w in text for w in _SPLURGE_WORDS):
        return "splurge"
    if any(w in text for w in _CHEAP_WORDS):
        return "shoestring"
    return None


def _norm_name(name):
    return " ".join(str(name or "").lower().split())


def _season_mismatch(place, dates):
    if not dates or not dates.get("start"):
        return None
    month = date.fromisoformat(dates["start"]).month
    for tag in place.get("tags") or []:
        months = _SEASON_TAGS.get(str(tag).lower())
        if months and month not in months:
            return str(tag)
    return None


def apply_inputs(analysis, inputs, visited_names=()):
    """Filter + re-rank analysis["places"] in place per the inputs.

    Stamps every kept place with `fit_score` and `fit_reasons` (why it made
    the cut relative to the inputs). Returns a report dict. With empty /
    destination-only inputs this is a no-op beyond mention-count order.
    """
    inputs = inputs or {}
    visited = {_norm_name(v) for v in (inputs.get("visited") or [])}
    visited |= {_norm_name(v) for v in visited_names or ()}
    interests = list(inputs.get("interests") or [])
    base = (inputs.get("base_area") or "").lower()
    tier = inputs.get("budget_tier")
    dates = inputs.get("dates")

    report = {"excluded_visited": [], "excluded_budget": [], "n_ranked": 0}
    kept = []
    for p in analysis.get("places", []):
        if _norm_name(p.get("name")) in visited:
            report["excluded_visited"].append(p.get("name"))
            continue
        if tier == "shoestring" and price_tier_of(p) == "splurge":
            report["excluded_budget"].append(p.get("name"))
            continue
        kept.append(p)

    for p in kept:
        score = float(p.get("mention_count") or 0)
        reasons = []
        if interests and p.get("type") in interests:
            score += 5.0
            reasons.append(f"matches your {p['type']} interest")
        if base and base in str(p.get("area") or "").lower():
            score += 3.0
            reasons.append(f"near your base in {inputs['base_area']}")
        ptier = price_tier_of(p)
        if tier and ptier and ptier == tier:
            score += 1.0
            reasons.append(f"fits your {tier} budget")
        bad_season = _season_mismatch(p, dates)
        if bad_season:
            score -= 4.0
            reasons.append(f"heads-up: tagged {bad_season}, check dates")
        p["fit_score"] = score
        p["fit_reasons"] = reasons

    kept.sort(key=lambda p: (-(p.get("fit_score") or 0),
                             -(p.get("mention_count") or 0),
                             str(p.get("name") or "")))
    analysis["places"] = kept
    report["n_ranked"] = len(kept)
    return report
