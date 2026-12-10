"""The call view on the Outreach tab, and email outreach being archived."""

import json

import pytest
from fastapi.testclient import TestClient

from prospector import calls, db, service
from prospector.company_size import estimate_size
from prospector.server import app
from tests.conftest import make_record


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def guides(tmp_path, monkeypatch):
    monkeypatch.setattr(calls, "GUIDES", tmp_path)
    return tmp_path


def _niche(name="Customs agencies"):
    cat = db.find_or_create_category(name)
    return cat, db.create_run("discover", name, 3, category_id=cat["id"])


def _set_phone(pid, phone, status=None):
    with db._connect() as conn:
        conn.execute("UPDATE prospects SET contact_phone=?, phone_status=? WHERE id=?",
                     (phone, status, pid))


def test_call_list_orders_by_tier_and_hides_disqualified(client, guides):
    cat, run = _niche()
    db.insert_prospect(make_record("Bravo", tier="B", fit=90), run_id=run)
    db.insert_prospect(make_record("Alpha", tier="A", fit=70), run_id=run)
    db.insert_prospect(make_record("Gone", tier="disqualified", fit=5), run_id=run)

    body = client.get(f"/api/calls/niches/{cat['id']}").json()

    assert [c["company"] for c in body["companies"]] == ["Alpha", "Bravo"]
    assert body["guide"] is None


def test_call_list_shows_a_phone_with_no_email(client, guides):
    """Phones found for calling have no email, so they must not depend on one."""
    cat, run = _niche()
    pid = db.insert_prospect(make_record("Alpha"), run_id=run)
    _set_phone(pid, "+34 93 000 00 00", "unconfirmed")

    row = client.get(f"/api/calls/niches/{cat['id']}").json()["companies"][0]

    assert row["phone"] == "+34 93 000 00 00"
    assert row["phone_status"] == "unconfirmed"
    assert row["pain"]["pain"] == "Manual CV screening"
    assert row["signal"] == "Hiring an ops manager"


def test_niches_counts_and_puts_guides_first(client, guides):
    with_guide, run_a = _niche("Aaa no phones")
    other, run_b = _niche("Bbb phones")
    db.insert_prospect(make_record("One"), run_id=run_a)
    pid = db.insert_prospect(make_record("Two", tier="B"), run_id=run_b)
    _set_phone(pid, "930000000")
    (guides / "aaa-no-phones.json").write_text(json.dumps({"title": "T", "sections": []}))

    rows = client.get("/api/calls/niches").json()

    assert [r["id"] for r in rows] == [with_guide["id"], other["id"]]
    assert rows[0]["has_guide"] is True
    assert (rows[1]["companies"], rows[1]["with_phone"]) == (1, 1)


def test_guide_is_returned_and_survives_a_rename(client, guides):
    cat, run = _niche()
    db.insert_prospect(make_record("Alpha"), run_id=run)
    (guides / "customs-agencies.json").write_text(json.dumps({"title": "Guide", "sections": []}))

    assert client.get(f"/api/calls/niches/{cat['id']}").json()["guide"]["title"] == "Guide"

    assert client.put(f"/api/categories/{cat['id']}", json={"name": "Aduanas"}).status_code == 200
    assert client.get(f"/api/calls/niches/{cat['id']}").json()["guide"]["title"] == "Guide"


def test_companies_with_no_niche_get_their_own_list(client, guides):
    cat, run = _niche()
    db.insert_prospect(make_record("In a niche"), run_id=run)
    named = db.create_run("companies", "Solo", 1)
    pid = db.insert_prospect(make_record("Solo", fit=70), run_id=named)
    _set_phone(pid, "930000000")
    db.insert_prospect(make_record("Legacy", tier="B"))
    db.insert_prospect(make_record("Rejected", tier="disqualified"), run_id=named)

    entry = next(n for n in client.get("/api/calls/niches").json() if n["id"] == calls.UNFILED_ID)
    body = client.get(f"/api/calls/niches/{calls.UNFILED_ID}").json()

    assert (entry["companies"], entry["with_phone"]) == (2, 1)
    assert [c["company"] for c in body["companies"]] == ["Solo", "Legacy"]
    assert body["guide"] is None


def test_no_niche_list_is_absent_when_empty(client, guides):
    cat, run = _niche()
    db.insert_prospect(make_record("In a niche"), run_id=run)
    assert all(n["id"] != calls.UNFILED_ID for n in client.get("/api/calls/niches").json())


def test_company_researched_twice_is_listed_once(client, guides):
    first = db.create_run("companies", "Esan", 1)
    second = db.create_run("companies", "Esan", 1)
    best = db.insert_prospect(make_record("ESAN", fit=82), run_id=first)
    db.insert_prospect(make_record("Esan ", fit=75), run_id=second)

    rows = client.get(f"/api/calls/niches/{calls.UNFILED_ID}").json()["companies"]

    assert [r["id"] for r in rows] == [best]


def test_unknown_niche_is_404(client):
    assert client.get("/api/calls/niches/9999").status_code == 404


def test_guide_path_cannot_leave_the_guides_directory(guides):
    assert calls._guide_path("../../etc/passwd").parent == guides


@pytest.mark.parametrize("slug", ["freight forwarding and customs agencies",
                                  "accounting and tax advisory firms"])
def test_shipped_guides_are_valid(slug):
    guide = calls.load_guide(slug)
    assert guide and guide["sections"]
    known = {"say", "note", "list", "objection"}
    for section in guide["sections"]:
        assert section["title"]
        for block in section["blocks"]:
            assert block["type"] in known


@pytest.mark.parametrize("method,path", [
    ("post", "/api/prospects/1/email"),
    ("post", "/api/prospects/1/followup"),
    ("post", "/api/prospects/1/email/subject"),
    ("post", "/api/prospects/1/email/body"),
    ("post", "/api/prospects/1/contact"),
    ("post", "/api/prospects/1/send"),
    ("post", "/api/prospects/1/schedule"),
    ("post", "/api/outreach/draft-queued"),
    ("post", "/api/outreach/queue-ready"),
])
def test_email_routes_are_refused_while_archived(client, monkeypatch, method, path):
    monkeypatch.setenv("EMAIL_OUTREACH_ENABLED", "")
    assert getattr(client, method)(path, json={}).status_code == 410


def test_sent_history_stays_readable_while_archived(client, monkeypatch):
    monkeypatch.setenv("EMAIL_OUTREACH_ENABLED", "")
    assert client.get("/api/outreach").status_code == 200


def test_auto_queue_does_not_start_while_archived(monkeypatch):
    started = []
    monkeypatch.setenv("EMAIL_OUTREACH_ENABLED", "")
    monkeypatch.setenv("AUTO_QUEUE_TARGET", "10")
    monkeypatch.setattr("prospector.server.scheduler_enabled", lambda: True)
    monkeypatch.setattr(service, "start_auto_queue", lambda *a, **k: started.append(a))

    with TestClient(app):
        pass

    assert started == []


@pytest.mark.parametrize("one_line,summary,flags,expected", [
    (None, "* **Plantilla:** Entre **25 y 30 empleados** directos.", None, "25–30 personas"),
    (None, "* **Staff Size:** Approximately 1 to 10 employees.", None, "1–10 personas"),
    (None, "* **Plantilla:** Entre 1.000 y 1.200 trabajadores.", None, "1.000–1.200 personas"),
    ("Agencia de 27 empleados.", None, None, "27 personas"),
    (None, "* **Grupo matriz:** Euroports (más de 800 empleados).", None, "800 en el grupo"),
    (None, "El grupo tiene 700 empleados.\n* **Plantilla:** 40 empleados directos.", None, "40 personas"),
    # "Group" elsewhere in the sentence doesn't make a direct headcount a group total.
    (None, None, json.dumps(["Plantilla directa de solo 4-6 trabajadores, por debajo del rango de 10 personas, aunque el grupo operativo es mayor"]), "4–6 personas"),
    (None, "* **Empleados:** Entre 700 y 800 trabajadores a nivel consolidado de grupo.", None, "700–800 en el grupo"),
    # Encoded dashes in the stored JSON must not fuse "2–9" into 20139.
    (None, None, json.dumps(["Size is 2–9 employees."]), "2–9 personas"),
    # Our own target band, quoted in a red flag, isn't the company's size.
    (None, None, json.dumps(["Por debajo del rango típico de 10-500 empleados del ICP"]), None),
    # A year isn't a headcount, and "groups of 8 people" isn't staff.
    (None, "Grew from 2009 to 12 clients.", None, None),
    (None, "Tours for groups of 8 people.", None, None),
    (None, None, None, None),
])
def test_estimate_size(one_line, summary, flags, expected):
    assert estimate_size(one_line, summary, flags) == expected


def test_call_list_includes_size(client, guides):
    cat, run = _niche()
    db.insert_prospect(make_record("Alpha", one_line="Agencia de 27 empleados."), run_id=run)
    row = client.get(f"/api/calls/niches/{cat['id']}").json()["companies"][0]
    assert row["size"] == "27 personas"


def test_research_list_and_detail_include_size(client):
    pid = db.insert_prospect(make_record("Alpha", one_line="Agencia de 27 empleados."))
    assert client.get("/api/prospects").json()[0]["size"] == "27 personas"
    assert client.get(f"/api/prospects/{pid}").json()["size"] == "27 personas"
