"""The dashboard's entities: companies' website and review signals, software,
job ads across niches, and the background task runner."""

import json
import threading

import pytest
from fastapi.testclient import TestClient

from prospector import calls, db, jobs, pains, signals, software, tasks
from prospector.server import app
from tests.conftest import make_record


@pytest.fixture(autouse=True)
def folders(tmp_path, monkeypatch):
    monkeypatch.setattr(calls, "GUIDES", tmp_path / "guides")
    monkeypatch.setattr(calls, "PAINS", tmp_path / "pains")
    monkeypatch.setattr(pains, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(jobs, "JOBS", tmp_path / "jobs")
    monkeypatch.delenv("GOOGLE_PLACES_API_KEY", raising=False)
    monkeypatch.setattr(signals, "load_env", lambda: None)


def _company(name="Arola", domain="arola.es", niche="Customs agencies"):
    cat = db.find_or_create_category(niche)
    run = db.create_run("discover", "x", 1, category_id=cat["id"])
    pid = db.insert_prospect(make_record(name), run_id=run)
    with db._connect() as conn:
        conn.execute("UPDATE prospects SET domain=? WHERE id=?", (domain, pid))
    return cat, pid


def _saved_run(cat, **run):
    pains._save(pains._run_path(cat["slug"]), {**pains.EMPTY_RUN, **run})


# --- signals ---

PAGE = "Envíenos su pedido por correo a pedidos@arola.es o por WhatsApp y lo preparamos."
REVIEW = "Tardaron tres semanas en mandarme la factura corregida, nadie contestaba."


def test_signals_keep_only_quotes_that_are_there(monkeypatch):
    monkeypatch.setattr(signals, "_structure", lambda *a, **k: {"opening": "¿Quién los pasa?", "signals": [
        {"source": "web", "n": 1, "kind": "channel", "what": "Pedidos por correo",
         "quote": "Envíenos su pedido por correo a pedidos@arola.es"},
        {"source": "web", "n": 1, "kind": "manual", "what": "Inventado",
         "quote": "Tecleamos cada pedido a mano en el programa"},
        {"source": "web", "n": 1, "kind": "complaint", "what": "Una queja en su propia web no vale",
         "quote": "o por WhatsApp y lo preparamos"},
        {"source": "review", "n": 1, "kind": "complaint", "what": "Facturas lentas",
         "quote": "Tardaron tres semanas en mandarme la factura corregida"}]})
    out = signals.extract(None, "Arola", [{"url": "https://arola.es/", "text": PAGE}],
                          [{"text": REVIEW, "rating": 2, "author": "Ana", "url": "https://maps"}])
    assert [s["kind"] for s in out["signals"]] == ["channel", "complaint"]
    assert out["signals"][1]["author"] == "Ana" and out["dropped"] == 2
    assert out["opening"] == "¿Quién los pasa?"


def test_place_must_be_clearly_the_company():
    class Http:
        def __init__(self, places): self.places = places
        def post(self, *a, **k):
            return type("R", (), {"status_code": 200, "json": lambda s: {"places": self.places}})()
    other = {"id": "x", "displayName": {"text": "Arola Abogados"}, "websiteUri": "https://otra.es"}
    mine = {"id": "y", "displayName": {"text": "Transportes Arola"}, "websiteUri": "https://www.arola.es/",
            "reviews": [{"text": {"text": REVIEW}, "rating": 2, "authorAttribution": {"displayName": "Ana"}}]}
    assert signals.place("Arola", "arola.es", "k", Http([other, mine]))["id"] == "y"
    assert signals.place("Arola", "arola.es", "k", Http([other, {**mine, "websiteUri": None}])) is None
    assert signals.place("Arola", None, "k", Http([other]))["matched_by"] == "nombre"


def test_google_content_is_dropped_after_30_days():
    old = {"place": {"id": "y", "fetched": "2020-01-01T00:00:00+00:00", "phone": "960"},
           "signals": [{"source": "review"}, {"source": "web"}]}
    out = signals.fresh(old)
    assert out["place"] == {"id": "y", "expired": True} and out["signals"] == [{"source": "web"}]


def test_reading_companies_stores_their_signals(monkeypatch):
    cat, pid = _company()
    monkeypatch.setattr(signals, "places_key", lambda: None)   # whatever the local .env says
    monkeypatch.setattr(signals, "web_pages", lambda d: [{"url": f"https://{d}/", "text": PAGE}])
    monkeypatch.setattr(signals, "extract", lambda c, name, pages, reviews: {
        "signals": [{"source": "web", "kind": "channel", "what": "w", "quote": "q", "url": "u"}],
        "opening": "o", "dropped": 0})
    lines = []
    signals.read_companies([pid], lambda http: None, reviews=True, log=lines.append)
    assert "Sin GOOGLE_PLACES_API_KEY" in lines[0]
    assert signals.load(pid)["opening"] == "o"
    row = [c for c in db.all_companies() if c["id"] == pid][0]
    assert row["signals"] == 1 and row["signals_at"]
    with TestClient(app) as client:
        related = client.get(f"/api/companies/{pid}/related").json()
    assert related["signals"]["signals"][0]["kind"] == "channel" and related["places"] is False


# --- software ---

def test_software_gathers_what_every_niche_knows(monkeypatch):
    cat, pid = _company()
    _saved_run(cat, software=[{"name": "Visual Trans", "what": "ERP", "core": True, "companies": ["Arola"]}],
               ads=[{"url": "https://p.es/1", "text": "x", "posted": None, "reading": {
                   "relevant": True, "title": "Administrativo", "employer": "Arola", "is_agency": False,
                   "place": "Valencia", "software": ["VisualTrans", "Excel"], "tasks": []}}],
               pages=[{"url": "https://vt.es", "text": "t", "facts": [
                   {"kind": "software_does", "voice": "vendor", "software": "Visual Trans",
                    "fact": "Lee PDFs", "quote": "lee los PDF"}]}])
    found = {s["key"]: s for s in software.catalog()}
    vt = found["visualtrans"]                          # "VisualTrans" in the ad is the same program
    assert (vt["companies"], vt["ads"], vt["does"], vt["core"]) == (1, 1, 1, True)
    assert "excel" in found and not found["excel"]["core"]
    d = software.detail("visualtrans")
    assert d["companies"][0]["id"] == pid and d["ads"][0]["employer"] == "Arola"
    assert d["facts"]["software_does"][0]["fact"] == "Lee PDFs"


def test_software_research_counts_for_its_niches(monkeypatch):
    cat, _ = _company()
    _saved_run(cat, software=[{"name": "Visual Trans", "what": "ERP", "core": True, "companies": ["Arola"]}])
    monkeypatch.setattr(pains, "read_page", lambda u: {"url": u, "text": "texto", "error": None})

    def extract(client, niche, pages):
        for p in pages:
            p["facts"] = [{"kind": "software_does", "voice": "vendor", "software": "Visual Trans",
                           "fact": "Trae el DUA", "quote": "importa el DUA"}]
        return 0
    monkeypatch.setattr(pains, "extract", extract)
    software.research("visualtrans", lambda http: None, ["https://vt.es/novedades"], log=lambda m: None)
    run = json.loads(pains._run_path(cat["slug"]).read_text())
    assert [f["fact"] for f in pains.features(run)] == ["Trae el DUA"]
    # Read once: a second pass reads nothing new.
    monkeypatch.setattr(pains, "extract", lambda *a: pytest.fail("read twice"))
    software.research("visualtrans", lambda http: None, ["https://vt.es/novedades"], log=lambda m: None)


def test_software_can_be_added_by_hand():
    with TestClient(app) as client:
        key = client.post("/api/software", json={"name": "GO!Manage", "what": "ERP"}).json()["key"]
        assert key == "gomanage"
        assert client.get("/api/software/gomanage").json()["what"] == "ERP"
        assert client.post("/api/software", json={"name": "!!"}).status_code == 400
        assert client.get("/api/software/nada").status_code == 404


# --- job ads and niches ---

def test_ads_are_listed_across_niches_once_per_post():
    cat, _ = _company()
    reading = {"relevant": True, "title": "Administrativo", "employer": "Arola", "is_agency": False,
               "place": "", "software": [], "tasks": [{"task": "t", "automatable": "yes",
                                                       "family": "documents", "quote": "q"}]}
    _saved_run(cat, ads=[{"url": f"https://p.es/{i}", "text": "x", "posted": None, "reading": reading}
                         for i in (1, 2)] + [{"url": "https://p.es/3", "text": "x", "posted": None}])
    with TestClient(app) as client:
        ads = client.get("/api/ads").json()
        assert len(ads) == 1 and ads[0]["doable"] == 1          # unread and repeated posts left out
        assert client.get(f"/api/ads/{ads[0]['id']}").json()["tasks"][0]["task"] == "t"
        assert client.get("/api/ads/nope").status_code == 404


def test_niche_overview_counts_each_kind_of_research():
    cat, pid = _company()
    _company("Bilbo", niche="Customs agencies")
    db.set_signals(pid, {"signals": [], "read": "2026-12-18"})
    _saved_run(cat, software=[{"name": "Visual Trans", "what": "ERP", "core": True, "companies": ["Arola"]}])
    with TestClient(app) as client:
        n = {x["id"]: x for x in client.get("/api/niches").json()}[cat["id"]]
        d = client.get(f"/api/niches/{cat['id']}").json()
    assert (n["companies"], n["good"], n["signals"], n["software"]) == (2, 2, 1, ["Visual Trans"])
    assert d["software"][0]["key"] == "visualtrans" and len(d["companies"]) == 2


def test_more_companies_are_filed_under_the_niche(monkeypatch):
    from prospector import service
    cat, _ = _company()
    called = {}
    monkeypatch.setattr(service, "start_run_async", lambda *a, **k: called.update(a=a, k=k) or 7)
    with TestClient(app) as client:
        r = client.post(f"/api/niches/{cat['id']}/companies", json={"query": "aduanas Bilbao", "count": 5})
    assert r.json() == {"run_id": 7} and called["k"]["category_id"] == cat["id"]


# --- tasks ---

def test_one_task_at_a_time_and_errors_are_shown():
    gate = threading.Event()
    tasks.start("a", "Primera", lambda log: (log("empezando"), gate.wait(5)))
    with pytest.raises(RuntimeError):
        tasks.start("b", "Segunda", lambda log: None)
    gate.set()
    for _ in range(100):
        if not tasks.status()["running"]:
            break
        threading.Event().wait(0.02)
    assert tasks.status()["log"] == ["empezando"]
    tasks.start("c", "Falla", lambda log: 1 / 0)
    for _ in range(100):
        if not tasks.status()["running"]:
            break
        threading.Event().wait(0.02)
    assert tasks.status()["error"] and tasks.status()["kind"] == "c"
