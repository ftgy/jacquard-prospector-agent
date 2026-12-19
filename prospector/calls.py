"""
The Outreach tab's call view: niches, the companies to phone, and each niche's
call guide.

Guides are JSON files in prospector/guides/, one per niche category, named after
the category's slug. They're plain files so they can be read, edited and kept in
git; the shape is the one the dashboard renders (see renderGuide in index.html).
"""

import json
import re
from pathlib import Path

from . import db

GUIDES = Path(__file__).parent / "guides"
# What research found about each niche's problems (see pains.py), same naming.
PAINS = Path(__file__).parent / "pains"

# Companies researched by name belong to no niche. They get their own list, under
# an id no category can have (category ids start at 1).
UNFILED_ID = 0
UNFILED_NAME = "Empresas investigadas por nombre"


def _file_name(slug: str) -> str:
    """A category slug as a file name. Reduced to [a-z0-9-], so a slug can never
    point outside its directory."""
    name = re.sub(r"[^a-z0-9]+", "-", (slug or "").lower()).strip("-")
    return f"{name or '_'}.json"


def _guide_path(slug: str) -> Path:
    """The guide file for a category slug."""
    return GUIDES / _file_name(slug)


def pains_path(slug: str) -> Path:
    """The problem sheet for a category slug."""
    return PAINS / _file_name(slug)


def load_pains(slug: str) -> dict | None:
    """The niche's problem sheet, or None if it hasn't been researched yet."""
    path = pains_path(slug)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def load_guide(slug: str) -> dict | None:
    """The call guide for a category slug, or None if it doesn't have one yet."""
    path = _guide_path(slug)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def move_guide(old_slug: str, new_slug: str, *more) -> None:
    """Keep a guide and problem sheet attached to their niche when the category is
    renamed, and the files of `more` (functions from a slug to a path). Existing
    files at the new name win (renaming onto a name merges niches)."""
    for path in (_guide_path, pains_path, *more):
        old, new = path(old_slug), path(new_slug)
        if old != new and old.exists() and not new.exists():
            old.rename(new)


def niches() -> list[dict]:
    """Niches with companies worth calling. Those with a guide come first, then
    the list of companies with no niche, then the most numbers to dial."""
    rows = db.call_niches()
    for n in rows:
        guide = load_guide(n["slug"])
        n["has_guide"] = guide is not None
        # The guide's title is the niche's Spanish name; the category name stays
        # as research named it, since new runs match categories by that name.
        n["title"] = guide.get("title") if guide else None
    unfiled = db.call_list(None)
    if unfiled:
        rows.append({"id": UNFILED_ID, "name": UNFILED_NAME, "slug": "", "has_guide": False,
                     "companies": len(unfiled),
                     "with_phone": sum(1 for c in unfiled if c["phone"])})
    return sorted(rows, key=lambda n: (not n["has_guide"], n["id"] != UNFILED_ID,
                                       -n["with_phone"], n["name"]))


def _google_phone(c: dict) -> dict:
    """A company with no number of its own shows Google Maps' while its signals are
    fresh: Google's terms let us keep it 30 days, so it's never stored as a contact."""
    if c["phone"]:
        return c
    from . import signals
    spot = (signals.load(c["id"]) or {}).get("place") or {}
    return {**c, "phone": spot["phone"], "phone_status": "google"} if spot.get("phone") else c


def niche_detail(category_id: int) -> dict | None:
    """One niche's companies and call guide, or None if the category is unknown."""
    if category_id == UNFILED_ID:
        return {"category": {"id": UNFILED_ID, "name": UNFILED_NAME, "slug": ""},
                "companies": db.call_list(None), "guide": None, "pains": None}
    category = db.get_category(category_id)
    if category is None:
        return None
    pains = load_pains(category["slug"])
    ads = {h["company_id"]: h for h in (pains["jobs"]["hiring"] if pains else []) if h["company_id"]}
    from . import pain_map
    lines = pain_map.call_lines(category)
    companies = [_google_phone({**c, "hiring": ads.get(c["id"]), "top_pain": lines.get(c["id"])})
                 for c in db.call_list(category_id)]
    return {"category": category, "companies": companies,
            "guide": load_guide(category["slug"]), "pains": pains}
