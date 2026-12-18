"""Niche problem research: evidence checks, spending cap, and adding to past runs."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from prospector import calls, db, job_ads, pains, webpages
from prospector.quotes import mentions, quoted_in
from prospector.server import app
from tests.conftest import make_record


@pytest.fixture(autouse=True)
def folders(tmp_path, monkeypatch):
    monkeypatch.setattr(calls, "GUIDES", tmp_path / "guides")
    monkeypatch.setattr(calls, "PAINS", tmp_path / "pains")
    monkeypatch.setattr(pains, "RUNS", tmp_path / "runs")


@pytest.mark.parametrize("quote,found", [
    ("Introducción y validación de datos", True),
    ("introduccion  y validacion\nde “datos”", True),       # accents, spacing, quotes
    ("Introducción de datos en Visual Trans", False),      # reworded
    ("de datos", False),                                   # too short to prove anything
])
def test_quote_must_be_in_the_page(quote, found):
    assert quoted_in(quote, "Funciones: Introducción y validación de datos en el ERP.") is found


def test_mentions_ignores_spacing_but_not_word_limits():
    assert mentions("Visual Trans", "manejo de Visualtrans")
    assert not mentions("A3", "formato A35")


# --- spending cap ---

def _response(status=200, **headers):
    return httpx.Response(status, headers=headers)


def test_meter_adds_up_and_stops_before_the_cap():
    meter = pains.CostMeter(2.0)
    meter._on_response(_response(**{"x-litellm-response-cost": "1.24"}))
    meter.require(0.5)
    with pytest.raises(pains.BudgetStop):
        meter.require(1.3)


def test_meter_refuses_to_go_on_when_cost_is_unknown():
    meter = pains.CostMeter(2.0)
    meter._on_response(_response(500))     # an error isn't a paid call
    meter.require(0.5)
    meter._on_response(_response())
    with pytest.raises(pains.BudgetStop):
        meter.require(0.5)


# --- pages ---

@pytest.mark.parametrize("url", ["http://127.0.0.1:8082/", "http://localhost/", "http://10.0.0.5/",
                                 "http://169.254.169.254/latest", "file:///etc/passwd", "ftp://x.com/"])
def test_internal_addresses_are_not_fetched(url):
    assert webpages.is_public(url) is False


def test_page_text_survives_an_unclosed_head():
    markup = "<html><head><title>x</title><noscript><body><p>Hola</p><script>no()</script></body>"
    assert webpages.page_text(markup) == "Hola"


def test_decode_uses_the_declared_charset():
    body = "<meta charset='iso-8859-1'>logístico".encode("latin-1")
    assert "logístico" in webpages._decode(body, "text/html")


# --- job ads ---

def _ad(url, employer="Arola", tasks=(), agency=False, relevant=True):
    return {"url": url, "posted": None, "salary": None, "text": "",
            "reading": {"relevant": relevant, "title": "Administrativo", "employer": employer,
                        "is_agency": agency, "place": "Barcelona", "software": [],
                        "tasks": [{"task": t, "automatable": a, "family": "documents",
                                   "quote": f"cita sobre {t}"} for t, a in tasks]}}


def test_collect_skips_known_and_repeated_ads_and_shares_the_cap(monkeypatch):
    duties = "Introducción de datos en el ERP. " * 10
    web = {"/a": "/ad/1 /ad/2 /ad/3", "/b": "/ad/4 /ad/5",
           "/ad/2": duties + "dos", "/ad/3": duties + "tres", "/ad/4": duties + "dos",
           "/ad/5": duties + "cinco"}
    monkeypatch.setattr(job_ads, "PORTALS", {"p": (
        lambda term, page: f"http://p/{term}", r"/ad/\d",
        lambda m: {"text": m, "posted": None, "salary": None})})
    monkeypatch.setattr(job_ads, "fetch", lambda u: {
        "url": u, "html": web.get(u.removeprefix("http://p"), ""), "error": None})

    new = job_ads.collect(["a", "b"], [{"url": "http://p/ad/1", "text": "x"}], 10)
    assert [a["url"][-1] for a in new] == ["4", "5", "3"]   # 1 is known, 2 repeats 4

    assert len(job_ads.collect(["a", "b"], [], 2)) == 2


def test_infoempleo_ad_with_several_places():
    job = {"@type": "JobPosting", "title": "Administrativo", "datePosted": "2026-12-10",
           "jobLocation": [{"address": {"addressLocality": "Vigo"}}, {}],
           "baseSalary": {"value": {"minValue": 20000.0, "maxValue": 22000.0, "unitText": "YEAR"}},
           "hiringOrganization": "Arola", "description": "<p>Registrar facturas</p>"}
    ad = job_ads._infoempleo_ad(f'<script type="application/ld+json">{json.dumps(job)}</script>')
    assert "Vigo" in ad["text"] and "Registrar facturas" in ad["text"]
    assert (ad["posted"], ad["salary"]) == ("2026-12-10", [20000, 22000])


def test_tasks_with_made_up_quotes_are_dropped(monkeypatch):
    ad = {"url": "u", "text": "Funciones: registrar facturas de proveedores en el ERP."}
    task = {"task": "t", "automatable": "yes", "family": "documents"}
    monkeypatch.setattr(job_ads, "_structure", lambda *a, **k: {"ads": [{
        "ad": 1, "relevant": True, "title": "", "employer": "", "is_agency": False, "place": "",
        "software": [], "tasks": [{**task, "quote": "registrar facturas de proveedores"},
                                  {**task, "quote": "teclear pedidos a mano cada día"}]}]})

    assert job_ads.read_ads(None, "n", [ad]) == 1
    assert len(ad["reading"]["tasks"]) == 1


def test_groups_count_ads_not_tasks(monkeypatch):
    ads = [_ad("u1", tasks=[("a", "yes"), ("b", "yes"), ("vender", "no")]),
           _ad("u2", "Otra", [("c", "partly")]), _ad("u3", tasks=[("d", "yes")], relevant=False),
           _ad("u4", "Otra", [("e", "yes")])]      # the post in u2, on another portal
    monkeypatch.setattr(job_ads, "_structure", lambda *a, **k: {"groups": [
        {"name": "Teclear", "task_ids": [0, 1, 2, 3, 3, 99]}]})

    group, = job_ads.group(None, "n", job_ads.doable_tasks(ads))

    assert (group["ads"], group["automatable"]) == (2, "yes")


def test_hiring_links_our_companies_and_leaves_agencies_out():
    companies = [{"id": 7, "company": "Arola Aduanas y Consignaciones S.L."}]
    ads = [_ad("u1", "Grupo Arola", [("teclear", "yes")]),
           _ad("u2", "Adecco", [("teclear", "yes")], agency=True),
           _ad("u3", "Logística Aduanas SL", [("teclear", "yes")]),   # only generic words
           _ad("u4", "Otra", [("vender", "no")]),
           _ad("u5", "ADECCO", [("teclear", "yes")]),                  # an agency elsewhere
           _ad("u6", "Empresa Confidencial", [("teclear", "yes")])]

    rows = pains.hiring(ads, companies)

    assert [(r["employer"], r["company_id"]) for r in rows] == [
        ("Grupo Arola", 7), ("Logística Aduanas SL", None)]


# --- evidence ---

def _fact(kind="manual_task", voice="user", url="https://a.es/1", quote="q"):
    return {"kind": kind, "voice": voice, "fact": "f", "software": "Visual Trans",
            "quote": quote, "url": url}


def _problem(**over):
    return {"title": "t", "task": "k", "who": "w", "scene": "s", "question": "q",
            "gap_question": "g", "company_ids": [], **over}


def test_strength_counts_separate_sources():
    facts = [_fact(), _fact(), _fact(url="https://b.es/1")]    # two facts from one site
    assert pains.grade(_problem(), [], facts, [], [])["evidence"] == "some"
    assert pains.grade(_problem(), [], [], [], [])["evidence"] == "guess"

    asked = [{"ad": i, "quote": q, "url": "u", "employer": "e"}
             for i, q in ((1, "a"), (1, "b"), (2, "c"), (3, "d"), (4, "d"))]   # 4 copies 3
    out = pains.grade(_problem(), asked, [], [], [])
    assert (out["evidence"], out["ads"]) == ("strong", 3)


def test_sellers_and_features_are_not_proof_of_a_problem(monkeypatch):
    """Only testimony is judged as proof, and only feature facts as "already solved"."""
    facts = [_fact(quote="lo sufro"), _fact(voice="vendor", quote="publicidad"),
             _fact(kind="software_does", voice="vendor", quote="lo hace")]
    monkeypatch.setattr(pains, "_structure", lambda *a, **k: {"problems": [_problem(company_ids=[5])]})
    monkeypatch.setattr(pains, "_judge", lambda client, rules, task, items: items)

    out, = pains.synthesize(None, "n", [{"id": 5, "company": "Arola", "pains": []}], [], facts, [], [])

    assert [f["quote"] for f in out["proof"]] == ["lo sufro"]
    assert [f["quote"] for f in out["solved_by"]] == ["lo hace"]
    assert out["companies"] == ["Arola"]


def test_judge_keeps_only_what_passes(monkeypatch):
    monkeypatch.setattr(pains, "_structure", lambda *a, **k: {"ids": [2, 9]})
    assert pains._judge(None, "r", "t", [_fact(quote="a"), _fact(quote="b")]) == [_fact(quote="b")]
    assert pains._judge(None, "r", "t", []) == []


def test_software_needs_both_the_model_and_the_name(monkeypatch):
    companies = [{"id": 1, "company": "Uno", "research": "software Taric", "pains": []},
                 {"id": 2, "company": "Dos", "research": "sistema de códigos TARIC", "pains": []},
                 {"id": 3, "company": "Tres", "research": "ERP propio", "pains": []}]
    monkeypatch.setattr(pains, "_structure", lambda *a, **k: {"software": [
        {"name": "Taric", "what": "ERP", "core": True, "company_ids": [1, 3]}]})
    assert pains.software_map(None, companies)[0]["companies"] == ["Uno"]


# --- a whole run ---

@pytest.fixture
def niche(monkeypatch):
    """A niche with one company, and every outside call replaced."""
    cat = db.find_or_create_category("Customs agencies")
    run = db.create_run("discover", "x", 1, category_id=cat["id"])
    db.insert_prospect(make_record("Arola"), run_id=run)
    calls_made = {"terms": [], "read": 0, "pages": 0}

    def terms(client, niche, software, used, count):
        calls_made["terms"].append(list(used))
        return [f"término {len(used) + 1}"]

    def read(client, niche, ads, model=None):
        calls_made["read"] += len(ads)
        for a in ads:
            a["reading"] = _ad(a["url"], tasks=[("teclear", "yes")])["reading"]
            a["reading"]["title"] = a["url"]

    def extract(client, niche, pages):
        calls_made["pages"] += len(pages)
        for p in pages:
            p["facts"] = []
        return 0

    monkeypatch.setattr(pains, "software_map", lambda c, cs: [
        {"name": "Visual Trans", "what": "ERP", "core": True, "companies": ["Arola"]}])
    monkeypatch.setattr(job_ads, "suggest_terms", terms)
    monkeypatch.setattr(job_ads, "collect", lambda t, have, *a: [
        {"url": f"https://p.es/{len(have)}", "text": "x", "posted": None, "salary": None}])
    monkeypatch.setattr(job_ads, "read_ads", read)
    monkeypatch.setattr(job_ads, "group", lambda c, n, tasks, model: [
        {"name": "Teclear", "ads": 1, "automatable": "yes", "family": "documents", "quotes": []}])
    monkeypatch.setattr(pains, "read_page", lambda u: {"url": u, "text": "texto", "error": None})
    monkeypatch.setattr(pains, "extract", extract)
    monkeypatch.setattr(pains, "synthesize", lambda c, n, cs, s, facts, tasks, groups: [
        pains.grade(_problem(), tasks, facts, [], cs)])
    return cat, calls_made


def _research(cat, **options):
    return pains.research_niche(cat, lambda http: None, pains.Options(**options), log=lambda m: None)


def test_each_run_adds_to_the_last(niche):
    cat, made = niche
    _research(cat, urls=["https://a.es/1"])
    sheet = _research(cat, urls=["https://a.es/1"])

    assert made["terms"] == [[], ["término 1"]]      # the second run avoids the first's search
    assert (made["read"], made["pages"]) == (2, 1)   # nothing is read twice
    assert sheet["jobs"]["ads"] == 2


def test_spending_is_recorded_when_a_step_fails(niche, monkeypatch):
    cat, _ = niche
    monkeypatch.setattr(pains.CostMeter, "require", lambda self, r: setattr(self, "spent", 0.4))
    monkeypatch.setattr(pains, "synthesize", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        _research(cat)
    assert json.loads(pains._run_path(cat["slug"]).read_text())["spent"] == 0.4


def test_call_view_gets_the_sheet_and_marks_who_is_hiring(niche):
    cat, _ = niche
    with TestClient(app) as client:
        before = client.get(f"/api/calls/niches/{cat['id']}").json()
        _research(cat)
        after = client.get(f"/api/calls/niches/{cat['id']}").json()
    assert before["pains"] is None and before["companies"][0]["hiring"] is None
    assert after["pains"]["problems"][0]["title"] == "t"
    assert after["companies"][0]["hiring"]["employer"] == "Arola"


# --- the job-ads panel ---

from prospector import jobs  # noqa: E402


def _group(name="Teclear pedidos", automatable="yes"):
    return {"name": name, "ads": 3, "automatable": automatable, "family": "documents",
            "quotes": [{"quote": "Introducir pedidos", "url": "https://p.es/1", "employer": "X"}]}


def test_verdict_never_goes_above_what_the_ads_say(monkeypatch):
    monkeypatch.setattr(jobs, "_structure", lambda *a, **k: {"decisions": [
        {"group": 1, "verdict": "yes", "where": "between", "how": "h", "why_not": "x"},
        {"group": 2, "verdict": "no", "where": "inside", "how": "", "why_not": "a mano"}]})
    out = jobs.decide(None, "n", [], [_group(automatable="partly"), _group("Otra")])
    assert [(t["verdict"], t["why_not"]) for t in out] == [("partly", ""), ("no", "a mano")]
    # A group the model skipped is still shown, undecided.
    monkeypatch.setattr(jobs, "_structure", lambda *a, **k: {"decisions": []})
    assert jobs.decide(None, "n", [], [_group()])[0]["where"] == "unclear"


@pytest.fixture
def job_niche(niche, monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "JOBS", tmp_path / "jobs")
    monkeypatch.setattr(jobs, "_structure", lambda *a, **k: {"decisions": [
        {"group": 1, "verdict": "yes", "where": "between", "how": "Lee y teclea.", "why_not": ""}]})
    return niche


def test_job_sheet_shares_the_run_and_shows_who_already_does_it(job_niche, monkeypatch):
    cat, made = job_niche
    _research(cat, urls=["https://a.es/1"])                     # the problems sheet first

    def extract(client, niche, pages):
        for p in pages:
            p["facts"] = [{"kind": "software_does", "voice": "vendor", "software": "Visual Trans",
                           "fact": "f", "quote": "lee pedidos"}]
        return 0
    monkeypatch.setattr(pains, "extract", extract)
    monkeypatch.setattr(pains, "_judge", lambda client, rules, task, items: items)
    sheet = jobs.research(cat, lambda http: None, pains.Options(urls=["https://a.es/2"]),
                          log=lambda m: None)

    assert made["read"] == 2                                     # the first ad wasn't read again
    assert sheet["ads"]["sector"] == 2
    task = sheet["tasks"][0]
    assert (task["verdict"], task["where"]) == ("yes", "between")
    assert task["covered_by"][0]["software"] == "Visual Trans"
    assert jobs.load(cat["slug"])["tasks"][0]["name"] == "Teclear"


def test_job_ads_are_analysed_as_a_background_task(job_niche, monkeypatch):
    from prospector import tasks
    cat, _ = job_niche
    started = {}
    monkeypatch.setattr(tasks, "start", lambda kind, label, work, target: started.update(
        kind=kind, target=target, work=work) or {"running": True})
    with TestClient(app) as client:
        assert client.get(f"/api/niches/{cat['id']}").json()["jobs"] is None
        assert client.post(f"/api/niches/{cat['id']}/jobs",
                           json={"urls": ["file:///etc/passwd"]}).status_code == 400
        assert client.post(f"/api/niches/{cat['id']}/jobs", json={"max_ads": 0}).status_code == 200
        started["work"](lambda line: None)          # what the task would run
        listed = {n["id"]: n for n in client.get("/api/niches").json()}
    assert started["target"] == {"niche": cat["id"]}
    assert listed[cat["id"]]["doable"] == 1


def test_renaming_a_niche_keeps_its_runs_and_sheets(job_niche):
    cat, _ = job_niche
    jobs.research(cat, lambda http: None, pains.Options(), log=lambda m: None)
    with TestClient(app) as client:
        new = client.put(f"/api/categories/{cat['id']}", json={"name": "Aduanas"}).json()
    assert jobs.load(new["slug"]) and pains._run_path(new["slug"]).exists()
    assert not pains._run_path(cat["slug"]).exists()
