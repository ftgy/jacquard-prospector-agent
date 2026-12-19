"""Pains as the centre: evidence collected and sorted under a niche's pains, how proven
each is per company, and call outcomes."""

import json

import pytest

from prospector import calls, db, pain_map, pains


@pytest.fixture
def niche(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "p.db")
    monkeypatch.setattr(calls, "PAINS", tmp_path / "pains")
    monkeypatch.setattr(pains, "RUNS", tmp_path / "runs")
    (tmp_path / "pains").mkdir()
    (tmp_path / "runs").mkdir()
    db.init_db()
    cat = db.find_or_create_category("Customs agencies")
    run = db.create_run("discover", "aduanas", 3, cat["id"])
    ids = {}
    for name, tier, pain in [("Aduanas Llobet", "A", "Copia manual de facturas al DUA"),
                             ("Logisber", "B", "Respuestas por teléfono sobre envíos"),
                             ("Fuera SL", "disqualified", "Nada")]:
        ids[name] = db.insert_prospect({
            "company": name, "tier": tier, "fit_score": 80, "one_line": "x",
            "pain_points": [{"pain": pain, "evidence": "lo dice la investigación"}]}, run)
    return cat, ids, tmp_path


def _sheet(tmp_path, cat, companies=("Aduanas Llobet",)):
    sheet = {"niche": "Aduanas", "updated": "2026-12-18", "problems": [{
        "title": "Copiar a mano los datos de la factura al DUA", "task": "Teclear la factura",
        "who": "administrativo", "scene": "Llega una factura en PDF", "question": "¿Quién la teclea?",
        "gap_question": "¿El programa la lee solo?",
        "ad_quotes": [{"quote": "Grabación de DUAs a partir de facturas comerciales",
                       "url": "https://x.es/1", "employer": "Logisber"}],
        "proof": [], "companies": list(companies),
        "solved_by": [{"software": "Visual Trans Suite", "quote": "Ingesta automática de PDF",
                       "url": "https://vt.es"}]}]}
    calls.pains_path(cat["slug"]).write_text(json.dumps(sheet), encoding="utf-8")


def test_sheet_becomes_pains_with_their_evidence(niche):
    cat, ids, tmp = niche
    _sheet(tmp, cat)
    found = pain_map.niche_pains(cat)
    [p] = found["pains"]
    assert p["title"].startswith("Copiar a mano")
    # Llobet: guessed by research. Logisber: its own job ad proves it. Disqualified: not listed.
    by = {c["company"]: c["status"] for c in p["companies"]}
    assert by == {"Logisber": "proven", "Aduanas Llobet": "guessed"}
    assert p["covered"] == ["Visual Trans Suite"]
    # Logisber's own research guess is unrelated and waits to be sorted.
    assert found["pending"] >= 1


def test_import_runs_once_and_survives_an_edited_title(niche):
    cat, ids, tmp = niche
    _sheet(tmp, cat)
    pain_map.niche_pains(cat)
    [p] = pain_map.niche_pains(cat)["pains"]
    pain_map.edit(p["id"], {"title": "Teclear facturas en el DUA"})
    pain_map.import_sheet(cat, force=True)
    assert [x["title"] for x in pain_map.niche_pains(cat)["pains"]] == ["Teclear facturas en el DUA"]


def test_calls_confirm_or_rule_out_and_the_last_one_counts(niche):
    cat, ids, tmp = niche
    _sheet(tmp, cat)
    [p] = pain_map.niche_pains(cat)["pains"]
    llobet = ids["Aduanas Llobet"]
    got = pain_map.record_call(llobet, p["id"], "has_it", "lo teclea Marta")
    assert got["pains"][0]["status"] == "confirmed"
    pain_map.record_call(llobet, p["id"], "unsure")
    assert pain_map.company_pains(llobet)["pains"][0]["status"] == "confirmed"
    pain_map.record_call(llobet, p["id"], "solved")
    assert pain_map.company_pains(llobet)["pains"][0]["status"] == "ruled_out"
    with pytest.raises(ValueError):
        pain_map.record_call(llobet, p["id"], "maybe")


def test_company_without_evidence_gets_the_niche_strongest_pains(niche):
    cat, ids, tmp = niche
    _sheet(tmp, cat, companies=())
    got = pain_map.company_pains(ids["Aduanas Llobet"])
    assert [p["status"] for p in got["pains"]] == ["niche_only"]
    line = pain_map.call_lines(cat)[ids["Aduanas Llobet"]]
    assert line["status"] == "niche_only"


class FakeClient:
    def __init__(self, answer):
        self.answer = answer


def test_sorting_links_evidence_and_creates_new_pains(niche, monkeypatch):
    cat, ids, tmp = niche
    _sheet(tmp, cat)
    pain_map.refresh(cat)
    waiting = pain_map._pending(cat["id"], 50)
    [p] = pain_map._catalog(cat["id"])
    answer = {"new_pains": [{"ref": "N1", "title": "Contestar dónde va un envío", "task": "t",
                             "who": "w", "scene": "s", "question": "q", "scope": "between"},
                            {"ref": "N2", "title": "Sin uso", "task": "", "who": "", "scene": "",
                             "question": "", "scope": "unclear"}],
              "items": [{"n": i + 1, "pain": "N1" if "teléfono" in e["what"] else
                         str(p["id"]) if "DUA" in e["what"] else "none"}
                        for i, e in enumerate(waiting)] + [{"n": 99, "pain": "N1"}]}
    monkeypatch.setattr(pain_map, "_structure", lambda *a, **k: answer)
    got = pain_map.sort_batch(None, cat, waiting)
    assert got["new"] == 1          # N2 was proposed but nothing used it
    titles = [x["title"] for x in pain_map.niche_pains(cat)["pains"]]
    assert "Contestar dónde va un envío" in titles and "Sin uso" not in titles
    assert pain_map._pending(cat["id"], 50) == []


def test_merge_moves_evidence_and_unlink_keeps_it_sorted(niche):
    cat, ids, tmp = niche
    _sheet(tmp, cat)
    [p] = pain_map.niche_pains(cat)["pains"]
    other = pain_map.add(cat, {"title": "Teclear facturas"})
    assert pain_map.merge(p["id"], other)
    [moved] = pain_map.niche_pains(cat)["pains"]
    assert moved["id"] == other and moved["counts"]["proven"] == 1
    detail = pain_map.pain_detail(other)
    ad = detail["companies_detail"][0]["evidence"][0]
    assert pain_map.unlink(ad["id"])
    assert pain_map.pain_detail(other)["counts"]["proven"] == 0
    assert pain_map._pending(cat["id"], 50) == [] or all(e["id"] != ad["id"] for e in pain_map._pending(cat["id"], 50))


def test_pain_api(niche):
    from fastapi.testclient import TestClient
    from prospector import server
    cat, ids, tmp = niche
    _sheet(tmp, cat)
    c = TestClient(server.app)
    listed = c.get(f"/api/niches/{cat['id']}/pains").json()
    pid = listed["pains"][0]["id"]
    assert c.get(f"/api/pains/{pid}").json()["title"].startswith("Copiar")
    r = c.post(f"/api/companies/{ids['Logisber']}/pains/{pid}/call", json={"verdict": "has_it"})
    assert r.status_code == 200 and r.json()["pains"][0]["status"] == "confirmed"
    assert c.post(f"/api/companies/{ids['Logisber']}/pains/{pid}/call",
                  json={"verdict": "x"}).status_code == 422
    assert c.patch(f"/api/pains/{pid}", json={"title": " "}).status_code == 400
    assert c.patch(f"/api/pains/{pid}", json={"archived": True}).json()["archived"] is True
    assert any(n["id"] == cat["id"] for n in c.get("/api/pains").json())


def test_search_reads_sources_from_grounding_metadata():
    from types import SimpleNamespace
    from prospector import search
    resp = SimpleNamespace(model_extra={"vertex_ai_grounding_metadata": [{"groundingChunks": [
        {"web": {"uri": "https://r/1", "title": "visualtrans.com"}},
        {"web": {"uri": "https://r/2", "title": "visualtrans.com"}},
        {"web": {"uri": "https://r/3", "title": "transportexxi.com"}}]}]})
    assert search._sources_from_grounding(resp) == [
        {"title": "visualtrans.com", "url": "https://r/1"},
        {"title": "transportexxi.com", "url": "https://r/3"}]


def test_every_automatable_task_of_the_sector_ads_waits_to_be_sorted(niche):
    cat, ids, tmp = niche
    run = {"ads": [
        {"url": "https://x.es/a", "reading": {"relevant": True, "employer": "Logisber S.L.",
         "is_agency": False, "title": "Administrativo", "place": "", "software": [],
         "tasks": [{"task": "Grabar DUAs", "automatable": "yes", "family": "documents",
                    "quote": "Grabación de DUAs en el sistema"},
                   {"task": "Atender visitas", "automatable": "no", "family": "other",
                    "quote": "Atención presencial a clientes"}]}},
        {"url": "https://x.es/b", "reading": {"relevant": True, "employer": "Randstad",
         "is_agency": True, "title": "Aux", "place": "", "software": [],
         "tasks": [{"task": "Cotejar facturas", "automatable": "partly", "family": "documents",
                    "quote": "Cotejo de facturas con albaranes"}]}}]}
    pains._run_path(cat["slug"]).write_text(json.dumps(run), encoding="utf-8")
    pain_map.collect(cat)
    ads = [e for e in pain_map._pending(cat["id"], 50) if e["kind"] == "job_ad"]
    assert {(e["what"], e["prospect_id"]) for e in ads} == {
        ("Grabar DUAs", ids["Logisber"]), ("Cotejar facturas", None)}


def test_tidy_merges_duplicates_and_archives_vague_pains(niche, monkeypatch):
    cat, ids, tmp = niche
    _sheet(tmp, cat)
    pain_map.niche_pains(cat)
    extra = [pain_map.add(cat, {"title": f"Dolor {i}"}) for i in range(16)]
    [first] = [p["id"] for p in pain_map._catalog(cat["id"]) if p["title"].startswith("Copiar")]
    answer = {"merges": [{"keep": first, "absorb": [extra[0], extra[1], 9999], "title": "Teclear facturas"},
                         {"keep": extra[2], "absorb": [first], "title": ""}],   # first already used
              "archive": [{"id": extra[3], "why": "vago"}, {"id": extra[0], "why": "ya unido"}]}
    monkeypatch.setattr(pain_map, "_structure", lambda *a, **k: answer)
    monkeypatch.setattr(pain_map.pains, "CostMeter", lambda cap: type("M", (), {
        "spent": 0.0, "watch": lambda self, h: h, "require": lambda self, r: None})())
    got = pain_map.tidy(cat, lambda http: None, 0.3, lambda l: None)
    assert (got["merged"], got["archived"]) == (2, 1)
    live = {p["id"]: p for p in pain_map.niche_pains(cat)["pains"]}
    assert extra[0] not in live and live[first]["title"] == "Teclear facturas"
    assert live[extra[3]]["archived"] and live[first]["counts"]["proven"] == 1


def test_how_work_reaches_them_is_only_a_guess(niche, monkeypatch):
    cat, ids, tmp = niche
    _sheet(tmp, cat, companies=())
    [p] = pain_map.niche_pains(cat)["pains"]
    llobet = ids["Aduanas Llobet"]
    sig = {"signals": [{"source": "web", "kind": "channel", "what": "Presupuestos por web",
                        "quote": "Solicite su presupuesto por correo", "url": "https://l.es"}]}
    monkeypatch.setattr(pain_map.signals, "load", lambda pid: sig if pid == llobet else None)
    pain_map.collect(cat)
    [e] = [x for x in pain_map._pending(cat["id"], 50) if x["kind"] == "website"]
    with db._connect() as conn:
        conn.execute("UPDATE evidence SET pain_id=?, sorted_at='x' WHERE id=?", (p["id"], e["id"]))
    assert pain_map.company_pains(llobet)["pains"][0]["status"] == "guessed"
    sig["signals"][0]["kind"] = "manual"          # read again: now it shows the work itself
    pain_map.collect(cat)
    assert pain_map.company_pains(llobet)["pains"][0]["status"] == "proven"


def test_website_and_review_evidence_follows_the_current_signals(niche, monkeypatch):
    cat, ids, tmp = niche
    llobet = ids["Aduanas Llobet"]
    sig = {"signals": [{"source": "review", "kind": "complaint", "what": "w", "author": "Ana",
                        "quote": "Nunca contestan los correos que les mando", "url": "https://m"}]}
    monkeypatch.setattr(pain_map.signals, "load", lambda pid: sig if pid == llobet else None)
    pain_map.collect(cat)
    assert any(e["kind"] == "review" for e in pain_map._pending(cat["id"], 50))
    sig["signals"] = []                        # read again, or the review is past 30 days
    pain_map.collect(cat)
    assert not any(e["kind"] == "review" for e in pain_map._pending(cat["id"], 50))


def test_phone_from_the_company_website():
    from prospector import phones
    assert phones.from_pages([{"text": "Tel. 93 412 55 66 · Fax: 93 412 55 67"}]) == "93 412 55 66"
    assert phones.from_pages([{"text": "Móvil 600 123 456 · oficina +34 961.234.567"}]) == "961 23 45 67"
    assert phones.from_pages([{"text": "CP 08001, CIF B12345678"}]) is None


def test_search_sources_are_read_through_googles_redirector(monkeypatch):
    from prospector import pains, webpages
    link = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AbC"
    assert webpages.is_redirector(link) and not webpages.is_redirector("https://a3.es/x")
    failed = {"url": link, "asked": link, "text": "", "error": "robots.txt", "kind": "software"}
    monkeypatch.setattr(pains, "read_page", lambda u: {"url": "https://a3.es/x", "text": "hola", "error": None})
    got = pains.read_pages([{"kind": "software", "sources": [{"url": link}]}], [], [failed])
    assert [p["url"] for p in got] == ["https://a3.es/x"]
