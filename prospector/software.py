"""
Software as an entity of its own: the programs the niches use, what they already
do, and who uses them.

What we know about a program is spread over the niches' saved runs (pains.py):
which researched companies use it, which job ads ask for it, and what pages read
for a niche say it does. catalog() and detail() put that together by program,
across niches. research() reads more about one program (pages given by hand,
optional paid searches) into its own file in pain_runs/software/, and those
facts then count for every niche that uses it (pains.features).

A program is known by its key: its name in lower case with only letters and
digits, so "Visual Trans" and "VisualTrans" are the same one.
"""

import json
import re
from datetime import date

import anthropic
import openai

from . import calls, db, job_ads, pains
from .quotes import mentions, plain

STORE = "software"   # folder under pains.RUNS


def key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", plain(name))


def _path(k: str):
    return pains.RUNS / STORE / calls._file_name(k)


def load(k: str) -> dict | None:
    path = _path(k)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _stored() -> list[dict]:
    folder = pains.RUNS / STORE
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))] \
        if folder.exists() else []


def niche_runs() -> list[tuple[dict, dict]]:
    """(category, saved run) for every niche that has been researched."""
    out = []
    for cat in db.list_categories():
        path = pains._run_path(cat["slug"])
        if path.exists():
            out.append((cat, json.loads(path.read_text(encoding="utf-8"))))
    return out


def facts_for(names: list[str], kinds=("software_does",)) -> list[dict]:
    """Facts read for these programs on their own research, with their page."""
    wanted = {key(n) for n in names}
    return [{**f, "url": p["url"]} for s in _stored() if s["key"] in wanted
            for p in s.get("pages", []) for f in p.get("facts") or [] if f["kind"] in kinds]


def _gather() -> dict[str, dict]:
    """Everything we know, by program key."""
    found: dict[str, dict] = {}

    def entry(name: str) -> dict:
        k = key(name)
        return found.setdefault(k, {"key": k, "names": {}, "what": "", "core": False,
                                    "niches": {}, "companies": set(), "ads": {},
                                    "facts": [], "researched": None, "spent": 0.0,
                                    "website": ""})

    for cat, run in niche_runs():
        title = pains.niche_title(cat)
        for s in run.get("software") or []:
            e = entry(s["name"])
            e["names"][s["name"]] = e["names"].get(s["name"], 0) + len(s["companies"])
            e["what"] = e["what"] or s["what"]
            e["core"] |= s["core"]
            e["niches"][cat["id"]] = title
            e["companies"].update((cat["id"], c) for c in s["companies"])
        for ad in job_ads.relevant(run.get("ads") or []):
            for name in ad["reading"]["software"]:
                if not key(name):
                    continue
                e = entry(name)
                e["names"].setdefault(name, 0)
                e["niches"].setdefault(cat["id"], title)
                e["ads"][ad["url"]] = (cat["id"], ad)
        for p in run.get("pages") or []:
            for f in p.get("facts") or []:
                if f.get("software") and key(f["software"]):
                    e = entry(f["software"])
                    e["names"].setdefault(f["software"], 0)
                    e["facts"].append({**f, "url": p["url"]})
    for s in _stored():
        e = entry(s["name"])
        e["names"].setdefault(s["name"], 0)
        e["what"] = s.get("what") or e["what"]
        e["website"] = s.get("website") or ""
        e["researched"], e["spent"] = s.get("updated"), s.get("spent", 0.0)
        e["facts"] += [{**f, "url": p["url"]} for p in s.get("pages", [])
                       for f in p.get("facts") or []]
    for e in found.values():
        e["name"] = max(e["names"], key=lambda n: (e["names"][n], -len(n)))
        # A fact is about this program only if it names it.
        e["facts"] = list({(f["quote"], f["url"]): f for f in e["facts"]
                           if mentions(e["name"], f.get("software") or "")
                           or key(f.get("software") or "") == e["key"]}.values())
    return found


def catalog() -> list[dict]:
    """Every program we've heard of, most used first."""
    out = [{"key": e["key"], "name": e["name"], "what": e["what"], "core": e["core"],
            "niches": [{"id": i, "title": t} for i, t in e["niches"].items()],
            "companies": len(e["companies"]), "ads": len(e["ads"]),
            "does": sum(f["kind"] == "software_does" for f in e["facts"]),
            "researched": e["researched"]} for e in _gather().values()]
    return sorted(out, key=lambda s: (not s["core"], -s["companies"], -s["ads"], s["name"].lower()))


def detail(k: str) -> dict | None:
    e = _gather().get(k)
    if e is None:
        return None
    by_niche = {}
    for cat_id, name in e["companies"]:
        by_niche.setdefault(cat_id, set()).add(plain(name))
    companies = [{"id": c["id"], "company": c["company"], "tier": c["tier"],
                  "phone": c["phone"], "niche": e["niches"].get(cat_id, "")}
                 for cat_id, names in by_niche.items() for c in db.call_list(cat_id)
                 if plain(c["company"]) in names]
    ads = [{"id": job_ads.ad_id(ad["url"]), "url": ad["url"], "title": ad["reading"]["title"],
            "employer": ad["reading"]["employer"], "agency": ad["reading"]["is_agency"],
            "place": ad["reading"]["place"], "posted": ad["posted"],
            "niche": e["niches"].get(cat_id, "")} for cat_id, ad in e["ads"].values()]
    facts = {kind: [{k2: f.get(k2) for k2 in ("fact", "quote", "url", "voice")}
                    for f in e["facts"] if f["kind"] == kind]
             for kind in ("software_does", "software_lacks", "complaint", "manual_task")}
    stored = load(k) or {}
    return {"key": k, "name": e["name"], "what": e["what"], "core": e["core"],
            "website": e["website"], "researched": e["researched"], "spent": e["spent"],
            "niches": [{"id": i, "title": t} for i, t in e["niches"].items()],
            "companies": companies, "ads": ads, "facts": facts,
            "pages": [{"url": p["url"], "read": bool(p["text"])} for p in stored.get("pages", [])]}


def add(name: str, what: str = "", website: str = "") -> dict:
    """Start a program's file by hand, for one no research has named yet."""
    k = key(name)
    if not k:
        raise ValueError("Ponle un nombre al programa.")
    stored = load(k) or {"key": k, "name": name.strip(), "what": "", "website": "",
                         "pages": [], "hunts": [], "spent": 0.0, "updated": None}
    stored["what"] = what.strip() or stored["what"]
    stored["website"] = website.strip() or stored["website"]
    pains._save(_path(k), stored)
    return stored


# --- research ----------------------------------------------------------------------

def questions(name: str, what: str) -> list[dict]:
    return [
        {"kind": "software", "ask": f"El programa {name} ({what or 'software de gestión'}, "
         "España): ¿qué tareas de oficina automatiza? ¿Qué puede importar de un fichero, leer "
         "de un PDF o un correo, o hacer con inteligencia artificial? Busca su web, manuales "
         "y novedades."},
        {"kind": "reseña", "ask": f"Opiniones y quejas de usuarios sobre el programa {name}."},
    ]


def research(k: str, make_client, urls: list[str], searches: int = 0,
             max_usd: float = 1.0, log=print) -> dict:
    """Read more about one program: the pages given, and up to `searches` paid
    searches. Adds to what earlier research found. Returns the detail."""
    e = _gather().get(k)
    stored = load(k) or {"key": k, "name": e["name"] if e else k, "what": (e or {}).get("what", ""),
                         "website": "", "pages": [], "hunts": [], "spent": 0.0, "updated": None}
    name = stored["name"]
    meter = pains.CostMeter(max_usd)
    search_http = meter.watch(openai.DefaultHttpxClient())
    client = make_client(meter.watch(anthropic.DefaultHttpxClient()))
    before = stored["spent"]

    def keep():
        stored["spent"] = before + meter.spent
        stored["updated"] = date.today().isoformat()
        pains._save(_path(k), stored)

    try:
        done = {h["ask"] for h in stored["hunts"]}
        for q in [q for q in questions(name, stored["what"]) if q["ask"] not in done][:searches]:
            meter.require(pains.SEARCH_RESERVE + pains.TEXT_RESERVE)
            stored["hunts"].append(pains.hunt(q, search_http))
            keep()
            log(f"Búsqueda ({q['kind']}): {len(stored['hunts'][-1]['sources'])} fuentes")
        wanted = list(urls) + ([stored["website"]] if stored["website"] else [])
        stored["pages"] = pains.read_pages(stored["hunts"], wanted, stored["pages"])
        keep()
        unread = [p for p in stored["pages"] if p["text"] and "facts" not in p]
        if unread:
            meter.require(pains.TEXT_RESERVE)
            pains.extract(client, f"las empresas que usan {name}", unread)
            log(f"Páginas leídas: {len(unread)}")
        else:
            log("No había páginas nuevas que leer.")
    finally:
        keep()
        log(f"Gasto: {meter.spent:.2f} $ · total de {name}: {stored['spent']:.2f} $")
    return detail(k)
