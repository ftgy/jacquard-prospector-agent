"""
Niches as the hub of the dashboard: for each, how far each kind of research has
gone (companies, job ads, problems, software, call guide), and all of it together
for one niche.
"""

import json

from . import calls, db, pain_map, job_ads, jobs, pains, signals, software


def _run(cat: dict) -> dict:
    path = pains._run_path(cat["slug"])
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _pain_counts() -> dict[int, dict]:
    """Per niche: pains in the catalogue, and pains confirmed on a call somewhere."""
    with db._connect() as conn:
        rows = conn.execute(
            """SELECT d.category_id AS id, COUNT(DISTINCT d.id) AS pains,
                      COUNT(DISTINCT CASE WHEN e.verdict = 'has_it' THEN d.id END) AS confirmed
               FROM pains d LEFT JOIN evidence e ON e.pain_id = d.id AND e.kind = 'call'
               WHERE d.archived_at IS NULL GROUP BY d.category_id""").fetchall()
    return {r["id"]: dict(r) for r in rows}


def overview() -> list[dict]:
    companies = db.all_companies()
    counted = _pain_counts()
    runs = db.list_runs()
    out = []
    for cat in db.list_categories():
        mine = [c for c in companies if c["niche"] and c["niche"]["id"] == cat["id"] and not c["error"]]
        sheet = jobs.load(cat["slug"]) or {}
        pains_sheet = calls.load_pains(cat["slug"]) or {}
        run = _run(cat)
        out.append({
            "id": cat["id"], "name": cat["name"], "title": pains.niche_title(cat),
            "companies": len(mine),
            "good": sum(c["tier"] in ("A", "B") for c in mine),
            "phones": sum(bool(c["phone"]) for c in mine),
            "signals": sum(bool(c["signals_at"]) for c in mine),
            # Ads read so far, even before they've been analysed in the job-ads sheet.
            "ads": (sheet.get("ads") or {}).get("sector")
                   or len({job_ads.ad_key(a) for a in job_ads.relevant(run.get("ads") or [])}),
            "analysed": bool(sheet),
            "doable": sum(t["verdict"] == "yes" for t in sheet.get("tasks", [])),
            "problems": len(pains_sheet.get("problems", [])),
            "pains": counted.get(cat["id"], {}).get("pains", 0),
            "confirmed": counted.get(cat["id"], {}).get("confirmed", 0),
            "software": [s["name"] for s in run.get("software") or [] if s["core"]][:3],
            "guide": calls.load_guide(cat["slug"]) is not None,
            "spent": round(run.get("spent", 0.0), 2),
            "running": any(r["category_id"] == cat["id"] and r["status"] == "running" for r in runs),
            "updated": max(filter(None, [sheet.get("updated"), pains_sheet.get("updated")]
                                  + [c["created_at"][:10] for c in mine]), default=None),
        })
    return sorted(out, key=lambda n: (-n["good"], -n["companies"], n["title"]))


def detail(category_id: int) -> dict | None:
    cat = db.get_category(category_id)
    if cat is None:
        return None
    run = _run(cat)
    return {
        "id": cat["id"], "name": cat["name"], "slug": cat["slug"], "title": pains.niche_title(cat),
        "companies": [c for c in db.all_companies() if c["niche"] and c["niche"]["id"] == cat["id"]],
        "runs": [r for r in db.list_runs() if r["category_id"] == cat["id"]],
        "software": [{"name": s["name"], "what": s["what"], "core": s["core"],
                      "companies": len(s["companies"]),
                      "key": software.key(s["name"])}
                     for s in run.get("software") or []],
        "jobs": jobs.load(cat["slug"]),
        "ads_read": len({job_ads.ad_key(a) for a in job_ads.relevant(run.get("ads") or [])}),
        "pains": calls.load_pains(cat["slug"]),
        "pain_map": _pains_summary(cat),
        "guide": calls.load_guide(cat["slug"]),
        "spent": round(run.get("spent", 0.0), 2),
        "places": signals.places_key() is not None,
    }


def _pains_summary(cat: dict) -> dict:
    found = pain_map.niche_pains(cat)
    live = [d for d in found["pains"] if not d["archived"]]
    return {"count": len(live), "pending": found["pending"],
            "proven": sum(1 for d in live if d["counts"]["proven"] or d["counts"]["confirmed"]),
            "confirmed": sum(1 for d in live if d["counts"]["confirmed"]),
            "top": [d["title"] for d in live[:2]]}
