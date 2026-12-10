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

# Companies researched by name belong to no niche. They get their own list, under
# an id no category can have (category ids start at 1).
UNFILED_ID = 0
UNFILED_NAME = "Empresas investigadas por nombre"


def _guide_path(slug: str) -> Path:
    """The guide file for a category slug. The name is reduced to [a-z0-9-], so a
    slug can never point outside the guides directory."""
    name = re.sub(r"[^a-z0-9]+", "-", (slug or "").lower()).strip("-")
    return GUIDES / f"{name or '_'}.json"


def load_guide(slug: str) -> dict | None:
    """The call guide for a category slug, or None if it doesn't have one yet."""
    path = _guide_path(slug)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def move_guide(old_slug: str, new_slug: str) -> None:
    """Keep a guide attached to its niche when the category is renamed. An
    existing guide at the new name wins (renaming onto a name merges niches)."""
    old, new = _guide_path(old_slug), _guide_path(new_slug)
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


def niche_detail(category_id: int) -> dict | None:
    """One niche's companies and call guide, or None if the category is unknown."""
    if category_id == UNFILED_ID:
        return {"category": {"id": UNFILED_ID, "name": UNFILED_NAME, "slug": ""},
                "companies": db.call_list(None), "guide": None}
    category = db.get_category(category_id)
    if category is None:
        return None
    return {"category": category, "companies": db.call_list(category_id),
            "guide": load_guide(category["slug"])}
