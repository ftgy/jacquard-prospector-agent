#!/usr/bin/env python3
"""
FastAPI backend for the prospector dashboard.

Serves a JSON API over the SQLite store (db.py) plus the single-page dashboard
(static/index.html). Research runs launched from the browser execute on background
threads (service.start_run_async); the page polls GET /api/runs/{id} for progress.

Run it:
  python server.py                 # http://localhost:8000
  uvicorn server:app --reload      # dev autoreload
"""

import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import calls, db
from .config import (
    describe_target,
    email_outreach_enabled,
    get_auto_draft_buffer,
    get_auto_queue_interval,
    get_auto_queue_target,
    load_env,
    make_client,
    scheduler_enabled,
)

HERE = Path(__file__).parent
STATIC = HERE / "static"

# Loose sanity check on a hand-typed address — enough to catch a typo'd or
# half-pasted one, not a spec-complete validation.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$")


def require_email_outreach() -> None:
    """Refuse a route that drafts or sends email while that feature is archived."""
    if not email_outreach_enabled():
        raise HTTPException(410, "El contacto por correo está archivado. "
                                 "Pon EMAIL_OUTREACH_ENABLED=1 para recuperarlo.")


EMAIL_ROUTE = [Depends(require_email_outreach)]


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_env()
    db.init_db()
    # Fail fast & loud if the API key/client is misconfigured, but don't block
    # read-only browsing of existing data — just warn.
    try:
        make_client()
        print(f"Prospector ready — {describe_target()}")
    except SystemExit as e:
        print(f"[warn] API client not configured: {e}\n"
              "       Browsing works; launching new runs will fail until fixed.")
    from . import service
    target = get_auto_queue_target()
    if target and scheduler_enabled() and email_outreach_enabled():
        buffer = get_auto_draft_buffer()
        service.start_auto_queue(target, get_auto_queue_interval(), buffer)
        print(f"Auto-queue on: topping the scheduler up to {target} "
              f"every {get_auto_queue_interval():g} min, {buffer} ready in reserve")
    yield
    service.stop_auto_queue()


app = FastAPI(title="Prospector", lifespan=lifespan)


# --- API models --------------------------------------------------------------

class RunRequest(BaseModel):
    kind: str = Field(..., pattern="^(discover|companies)$")
    query: str = Field(..., min_length=1)
    count: int = Field(10, ge=1, le=50)
    thorough: bool = False  # deeper research pass (Research-companies tab opt-in)


class JobsRequest(BaseModel):
    """How far one job-ads analysis goes (see pains.Options). All zero = just
    decide again with what's already read."""
    max_usd: float = Field(1.0, gt=0, le=20)
    max_ads: int = Field(60, ge=0, le=400)
    job_terms: int = Field(5, ge=0, le=20)
    terms: list[str] = Field(default_factory=list, max_length=30)
    ad_pages: int = Field(1, ge=1, le=3)
    urls: list[str] = Field(default_factory=list, max_length=30)


class ProblemsRequest(BaseModel):
    """How far one problems research goes (see pains.Options)."""
    max_usd: float = Field(2.0, gt=0, le=20)
    max_ads: int = Field(0, ge=0, le=400)
    job_terms: int = Field(0, ge=0, le=20)
    searches: int = Field(0, ge=0, le=7)
    urls: list[str] = Field(default_factory=list, max_length=30)


class FindCompaniesRequest(BaseModel):
    query: str = Field(..., min_length=1)
    count: int = Field(10, ge=1, le=50)


class SignalsRequest(BaseModel):
    ids: list[int] = Field(..., min_length=1, max_length=200)
    reviews: bool = True
    max_usd: float = Field(1.0, gt=0, le=20)


class SortRequest(BaseModel):
    max_usd: float = Field(0.5, gt=0, le=10)


class PainEdit(BaseModel):
    title: str | None = None
    task: str | None = None
    who: str | None = None
    scene: str | None = None
    question: str | None = None
    gap_question: str | None = None
    archived: bool | None = None


class PainMerge(BaseModel):
    into: int


class CallOutcome(BaseModel):
    verdict: str = Field(..., pattern="^(has_it|solved|unsure)$")
    note: str = Field("", max_length=2000)


class SoftwareRequest(BaseModel):
    name: str = Field(..., min_length=1)
    what: str = ""
    website: str = ""


class SoftwareResearchRequest(BaseModel):
    urls: list[str] = Field(default_factory=list, max_length=30)
    searches: int = Field(0, ge=0, le=2)
    max_usd: float = Field(1.0, gt=0, le=20)


class NicheRequest(BaseModel):
    location: str = Field(..., min_length=1)
    count: int = Field(8, ge=1, le=20)


class NotesRequest(BaseModel):
    notes: str = Field("", max_length=5000)


class CategoryRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)


class RunCategoryRequest(BaseModel):
    # Refile a run: give an existing category_id (null un-files), or a name to
    # find/create. `name` wins when both are present.
    category_id: int | None = None
    name: str | None = Field(None, max_length=120)


class EmailRequest(BaseModel):
    # Omitted / null -> follow the global config.OUTPUT_LANGUAGE.
    language: str | None = Field(None, pattern="^(english|spanish)$")


class ApprovalRequest(BaseModel):
    approved: bool


class LanguageRequest(BaseModel):
    language: Literal["english", "spanish"]


class QueueRequest(BaseModel):
    queued: bool


class DraftRequest(BaseModel):
    # Prospect ids to draft ("Draft selected") or queue ("Queue selected").
    # Omitted -> the whole queue / every ready draft.
    ids: list[int] | None = Field(None, max_length=500)


class EmailEditRequest(BaseModel):
    # The drawer's edited subject/body (autosaved).
    subject: str = Field(..., max_length=500)
    body: str = Field(..., max_length=20000)


class SendRequest(BaseModel):
    # The edited subject/body to send. Omitted -> send the stored draft as-is.
    subject: str | None = Field(None, max_length=500)
    body: str | None = Field(None, max_length=20000)


class ContactEditRequest(BaseModel):
    # The drawer's hand-edited contact details. An empty email clears the contact.
    email: str = Field("", max_length=320)
    phone: str | None = Field(None, max_length=120)
    website: str | None = Field(None, max_length=500)


class ScheduleRequest(BaseModel):
    # When to send, ISO 8601 with its offset ("2026-09-28T10:00:00+02:00"); a
    # naive value is read as UTC. Omitted -> the scheduler's next paced slot.
    send_at: str | None = Field(None, max_length=64)


# --- prospects ---------------------------------------------------------------

@app.get("/api/prospects")
def api_prospects(tier: str | None = None, min_score: int | None = None,
                  q: str | None = None, sort: str = "fit"):
    return db.list_prospects(tier=tier, min_score=min_score, q=q, sort=sort)


@app.get("/api/prospects/{prospect_id}")
def api_prospect(prospect_id: int):
    from .service import next_draft_language
    rec = db.get_prospect(prospect_id)
    if not rec:
        raise HTTPException(404, "empresa no encontrada")
    return {**rec, "next_language": next_draft_language(rec)}


@app.delete("/api/prospects/{prospect_id}")
def api_delete_prospect(prospect_id: int):
    if not db.delete_prospect(prospect_id):
        raise HTTPException(404, "empresa no encontrada")
    return {"deleted": prospect_id}


@app.put("/api/prospects/{prospect_id}/notes")
def api_set_notes(prospect_id: int, req: NotesRequest):
    if not db.set_prospect_notes(prospect_id, req.notes):
        raise HTTPException(404, "empresa no encontrada")
    return {"id": prospect_id, "notes": req.notes.strip() or None}


@app.put("/api/prospects/{prospect_id}/approval")
def api_set_approval(prospect_id: int, req: ApprovalRequest):
    """Approve the draft by hand so it's ready to send despite review findings
    (the drawer's status selector), or go back to the review's verdict.
    Returns the prospect's resulting Pipeline status."""
    if not db.set_draft_approved(prospect_id, req.approved):
        raise HTTPException(404, "empresa no encontrada")
    return {"id": prospect_id, "approved": req.approved,
            "status": db.get_prospect(prospect_id)["draft_status"]}


@app.put("/api/prospects/{prospect_id}/language")
def api_set_language(prospect_id: int, req: LanguageRequest):
    """Pick the language the prospect's next draft is written in (the drawer's
    EN/ES switch). The current draft is left as it is until it's redrafted."""
    if not db.set_draft_language(prospect_id, req.language):
        raise HTTPException(404, "empresa no encontrada")
    return {"id": prospect_id, "language": req.language}


@app.put("/api/prospects/{prospect_id}/queue")
def api_set_queued(prospect_id: int, req: QueueRequest):
    """Mark (or unmark) a prospect "to contact" — the auto-draft job
    (scripts/draft_queued.py) writes and reviews emails for marked prospects."""
    if not db.set_queued(prospect_id, req.queued):
        raise HTTPException(404, "empresa no encontrada")
    return {"id": prospect_id, "queued": req.queued}


@app.post("/api/prospects/{prospect_id}/email", dependencies=EMAIL_ROUTE)
def api_draft_email(prospect_id: int, req: EmailRequest | None = None):
    """Draft a cold outreach email from a prospect's research. Synchronous.

    Optional body {language: english|spanish}; omitted follows the global
    config.OUTPUT_LANGUAGE.
    """
    from .service import draft_email_for, friendly_api_error
    language = (req or EmailRequest()).language
    try:
        return draft_email_for(prospect_id, language)
    except LookupError:
        raise HTTPException(404, "empresa no encontrada")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except SystemExit as e:  # make_client() with no API key
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, friendly_api_error(e))


@app.post("/api/prospects/{prospect_id}/followup", dependencies=EMAIL_ROUTE)
def api_draft_followup(prospect_id: int):
    """Draft a follow-up to the emails already sent to a prospect. Synchronous.
    It's stored as the prospect's pending draft (back in To do) and goes out as a
    reply in the same Gmail thread when sent."""
    from .service import draft_followup_for, friendly_api_error
    try:
        return draft_followup_for(prospect_id)
    except LookupError:
        raise HTTPException(404, "empresa no encontrada")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except SystemExit as e:  # make_client() with no API key
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, friendly_api_error(e))


@app.delete("/api/prospects/{prospect_id}/followup")
def api_discard_followup(prospect_id: int):
    """Drop a pending follow-up draft; the prospect goes back to Sent."""
    from .service import discard_followup_for
    try:
        discard_followup_for(prospect_id)
    except LookupError:
        raise HTTPException(404, "empresa no encontrada")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"id": prospect_id, "followup": False}


@app.put("/api/prospects/{prospect_id}/email")
def api_save_email(prospect_id: int, req: EmailEditRequest):
    """Save hand edits to the drafted email (the drawer autosaves as you type).
    Returns {subject, body, remaining} — the rule checks re-run on the edit."""
    from .service import save_email_edits
    try:
        return save_email_edits(prospect_id, req.subject, req.body)
    except LookupError:
        raise HTTPException(404, "empresa no encontrada")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/prospects/{prospect_id}/email/subject", dependencies=EMAIL_ROUTE)
def api_redraft_subject(prospect_id: int, req: SendRequest | None = None):
    """Write a new subject for the drafted email, keeping the body. Synchronous.

    Optional body {subject, body}: the editor's current text, so the subject
    fits unsaved edits. Stores and returns the new subject.
    """
    from .service import redraft_subject_for, friendly_api_error
    req = req or SendRequest()
    try:
        return redraft_subject_for(prospect_id, req.body, req.subject)
    except LookupError:
        raise HTTPException(404, "empresa no encontrada")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except SystemExit as e:  # make_client() with no API key
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, friendly_api_error(e))


@app.post("/api/prospects/{prospect_id}/email/body", dependencies=EMAIL_ROUTE)
def api_redraft_body(prospect_id: int, req: SendRequest | None = None):
    """Write a new body for the drafted email, keeping the subject. Synchronous.

    Optional body {subject, body}: the editor's current text (the new body is
    written for that subject and differs from that body). The new body is
    reviewed like a full draft. Returns {subject, body, review}.
    """
    from .service import redraft_body_for, friendly_api_error
    req = req or SendRequest()
    try:
        return redraft_body_for(prospect_id, req.subject, req.body)
    except LookupError:
        raise HTTPException(404, "empresa no encontrada")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except SystemExit as e:  # make_client() with no API key
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, friendly_api_error(e))


@app.post("/api/prospects/{prospect_id}/contact", dependencies=EMAIL_ROUTE)
def api_find_contact(prospect_id: int):
    """Search the web for where to send outreach. Synchronous.

    Runs a fresh search and overwrites any stored contact — backs the on-demand
    "Find contact" button so a failed lookup can be retried. Returns
    {id, contact} where contact is null if no real address was found.
    """
    from .service import find_contact_for, friendly_api_error
    try:
        return {"id": prospect_id, "contact": find_contact_for(prospect_id)}
    except LookupError:
        raise HTTPException(404, "empresa no encontrada")
    except SystemExit as e:  # make_client() with no API key
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, friendly_api_error(e))


@app.put("/api/prospects/{prospect_id}/contact")
def api_edit_contact(prospect_id: int, req: ContactEditRequest):
    """Hand-edit where the outreach goes (the drawer's contact form), for when
    the search got it wrong or found nothing. An empty email clears the contact.
    Returns {id, contact}, shaped like the search's answer."""
    email = req.email.strip()
    if email and not EMAIL_RE.match(email):
        raise HTTPException(400, f"«{email}» no parece una dirección de correo")
    try:
        contact = db.edit_prospect_contact(prospect_id, email, req.phone, req.website)
    except LookupError:
        raise HTTPException(404, "empresa no encontrada")
    return {"id": prospect_id, "contact": contact}


@app.post("/api/prospects/{prospect_id}/send", dependencies=EMAIL_ROUTE)
def api_send_outreach(prospect_id: int, req: SendRequest | None = None):
    """Send the prospect's outreach email via Gmail and record the send.

    Optional body {subject, body} sends (and persists) the edited text; omitted
    sends the stored draft. Requires a found contact and a connected Gmail account
    (see docs/gmail-setup.md). Returns {id, sent_at, thread_id}.
    """
    from .gmailer import GmailNotConfigured
    from .service import friendly_api_error, send_outreach
    req = req or SendRequest()
    try:
        return send_outreach(prospect_id, subject=req.subject, body=req.body)
    except LookupError:
        raise HTTPException(404, "empresa no encontrada")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except GmailNotConfigured as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, friendly_api_error(e))


@app.post("/api/prospects/{prospect_id}/schedule", dependencies=EMAIL_ROUTE)
def api_schedule_outreach(prospect_id: int, req: ScheduleRequest | None = None):
    """Queue this prospect's draft on the scheduler: at `send_at` if given,
    else in the next paced slot.

    The draft is frozen at this point: editing it is refused until the schedule
    is cancelled. Returns {id, scheduled_at, job_id}.
    """
    from .scheduler import SchedulerUnavailable
    from .service import schedule_outreach
    try:
        return schedule_outreach(prospect_id, (req or ScheduleRequest()).send_at)
    except LookupError:
        raise HTTPException(404, "empresa no encontrada")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except SchedulerUnavailable as e:
        raise HTTPException(502, str(e))


@app.delete("/api/prospects/{prospect_id}/schedule")
def api_unschedule_outreach(prospect_id: int):
    """Withdraw a queued send, making the draft editable and sendable again.

    502 if the scheduler can't be reached or the email has already gone out —
    either way we must not show it as cancelled.
    """
    from .scheduler import SchedulerUnavailable
    from .service import unschedule_outreach
    try:
        return unschedule_outreach(prospect_id)
    except LookupError:
        raise HTTPException(404, "empresa no encontrada")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except SchedulerUnavailable as e:
        raise HTTPException(502, str(e))


@app.get("/api/scheduler/status")
def api_scheduler_status():
    """Whether scheduling is available, for the Outreach tab's controls."""
    from . import scheduler
    return scheduler.status()


@app.post("/api/scheduler/reconcile")
def api_reconcile_scheduled():
    """Ask the scheduler what became of every queued send and record it.

    This is what turns a scheduled email into a normal sent one. Never fails on
    an unreachable scheduler — those jobs are simply reported as still pending.
    """
    from .service import reconcile_scheduled
    return reconcile_scheduled()


@app.get("/api/gmail/status")
def api_gmail_status():
    """Whether the app can send as you, and which account, for the Outreach tab."""
    from . import gmailer
    if not gmailer.authorized():
        return {"connected": False, "email": None}
    return {"connected": True, "email": gmailer.sender_address()}


@app.get("/api/llm/budget")
def api_llm_budget(refresh: bool = False):
    """How much of the LiteLLM key's (shared, all-model) budget is left."""
    from . import budget
    return budget.llm_budget(force=refresh)


@app.get("/api/outreach")
def api_outreach():
    """Send/reply statistics for the Outreach tab."""
    return db.outreach_stats()


@app.post("/api/outreach/draft-queued", dependencies=EMAIL_ROUTE)
def api_draft_queued(req: DraftRequest | None = None):
    """Start drafting emails for the "to contact" queue in the background (the
    same job as scripts/draft_queued.py, but with no limit: it runs until the
    queue is empty). Optional body {ids: [...]} drafts just those prospects.
    Returns the job status; poll
    GET /api/outreach/draft-status. 409 if a draft run is already going."""
    from .service import start_draft_queued_async
    try:
        ids = (req or DraftRequest()).ids
        return start_draft_queued_async(ids=ids) if ids else start_draft_queued_async()
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    except SystemExit as e:  # make_client() with no API key
        raise HTTPException(400, str(e))


@app.get("/api/outreach/draft-status")
def api_draft_status():
    """Progress of the dashboard-started draft job."""
    from .service import draft_job_status
    return draft_job_status()


@app.post("/api/outreach/queue-ready", dependencies=EMAIL_ROUTE)
def api_queue_ready(req: DraftRequest | None = None):
    """Hand every draft whose status is "ready" to the scheduler, in the
    background; it picks each one's send slot. Optional body {ids: [...]} limits
    it to those prospects (others are skipped). Returns the job status; poll
    GET /api/outreach/queue-status. 409 if a queue or draft job is already
    running, 400 if the scheduler isn't set up."""
    from .scheduler import SchedulerUnavailable
    from .service import start_queue_ready_async
    try:
        ids = (req or DraftRequest()).ids
        return start_queue_ready_async(ids=ids) if ids else start_queue_ready_async()
    except SchedulerUnavailable as e:  # a RuntimeError too — catch it first
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@app.get("/api/outreach/queue-status")
def api_queue_status():
    """Progress of the dashboard-started "Queue all" job."""
    from .service import queue_job_status
    return queue_job_status()


@app.get("/api/outreach/auto-queue")
def api_auto_queue_status():
    """The auto-queue loop: whether it's on, its target, and its last pass."""
    from .service import auto_queue_status
    return auto_queue_status()


@app.get("/api/outreach/blocked")
def api_outreach_blocked():
    """Unsent drafts that failed the review or the rule checks, with reasons."""
    return db.blocked_drafts()


@app.get("/api/outreach/active")
def api_outreach_active():
    """The pipeline: queued-but-unsent prospects plus everyone already emailed,
    with draft status and last send."""
    return db.active_contacts()


@app.post("/api/outreach/refresh-replies")
def api_refresh_replies():
    """Poll sent-but-unanswered threads for replies; record any found."""
    from .gmailer import GmailNotConfigured
    from .service import friendly_api_error, refresh_replies
    try:
        return refresh_replies()
    except GmailNotConfigured as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, friendly_api_error(e))


# --- calls --------------------------------------------------------------------

@app.get("/api/calls/niches")
def api_call_niches():
    """Niches with companies to phone, for the Outreach tab's picker."""
    return calls.niches()


@app.get("/api/calls/niches/{category_id}")
def api_call_niche(category_id: int):
    """One niche's companies, phone numbers and call guide."""
    detail = calls.niche_detail(category_id)
    if detail is None:
        raise HTTPException(404, "nicho no encontrado")
    return detail


# --- research by entity: niches, companies, job ads, software -----------------
# Every "Investigar" in the page starts one background task (tasks.py); the page
# polls GET /api/tasks for its log.

def _start_task(kind: str, label: str, work, target: dict) -> dict:
    from . import tasks
    try:
        return tasks.start(kind, label, work, target)
    except RuntimeError as e:
        raise HTTPException(409, str(e))


def _client_maker():
    return lambda http: make_client(http_client=http)


def _clean_urls(urls: list[str]) -> list[str]:
    urls = [u.strip() for u in urls if u.strip()]
    if any(not re.match(r"^https?://", u) for u in urls):
        raise HTTPException(400, "Las páginas tienen que empezar por http:// o https://")
    return urls


def _category(category_id: int) -> dict:
    cat = db.get_category(category_id)
    if cat is None:
        raise HTTPException(404, "nicho no encontrado")
    return cat


@app.get("/api/tasks")
def api_tasks():
    """The research task running in the background, if any, with its log."""
    from . import tasks
    return tasks.status()


@app.get("/api/niches")
def api_niches_overview():
    """Every niche, with how far each kind of research has gone."""
    from . import niches
    return niches.overview()


@app.get("/api/niches/{category_id}")
def api_niche_detail(category_id: int):
    from . import niches
    found = niches.detail(category_id)
    if found is None:
        raise HTTPException(404, "nicho no encontrado")
    return found


@app.post("/api/niches/{category_id}/companies")
def api_niche_find_companies(category_id: int, req: FindCompaniesRequest):
    """Look for more companies of this niche (a discovery run filed under it)."""
    from .service import start_run_async
    _category(category_id)
    try:
        run_id = start_run_async("discover", req.query, req.count, category_id=category_id)
    except SystemExit as e:  # make_client() with no API key
        raise HTTPException(400, str(e))
    return {"run_id": run_id}


@app.post("/api/niches/{category_id}/jobs")
def api_niche_jobs(category_id: int, req: JobsRequest):
    """Read more of the niche's job ads and decide what an agent can do."""
    from . import jobs, pains
    cat = _category(category_id)
    options = pains.Options(max_usd=req.max_usd, max_ads=req.max_ads, job_terms=req.job_terms,
                            terms=[t.strip() for t in req.terms if t.strip()],
                            ad_pages=req.ad_pages, urls=_clean_urls(req.urls), searches=0)
    return _start_task("jobs", f"Ofertas · {pains.niche_title(cat)}",
                       lambda log: jobs.research(cat, _client_maker(), options, log),
                       {"niche": category_id})


@app.post("/api/niches/{category_id}/problems")
def api_niche_problems(category_id: int, req: ProblemsRequest):
    """Research the niche's problems: the sheet the call view shows."""
    from . import pains
    cat = _category(category_id)
    options = pains.Options(max_usd=req.max_usd, max_ads=req.max_ads, job_terms=req.job_terms,
                            searches=req.searches, urls=_clean_urls(req.urls))
    def work(log):
        pains.research_niche(cat, _client_maker(), options, log)
        _sort_after([cat], log)
    return _start_task("problems", f"Dolores del sector · {pains.niche_title(cat)}", work,
                       {"niche": category_id})


@app.get("/api/companies")
def api_companies():
    """Every company researched, once each, with its niche and signals."""
    from . import pains
    rows, titles = db.all_companies(), {}
    for r in rows:
        if r["niche"]:
            n = r["niche"]
            n["title"] = titles.setdefault(n["id"], pains.niche_title(n))
    return rows


@app.get("/api/companies/{prospect_id}/related")
def api_company_related(prospect_id: int):
    """What the other entities say about one company: its website and review
    signals, the programs it uses, and the job ads it has published."""
    from . import signals, software
    from .quotes import plain
    p = db.get_prospect(prospect_id)
    if p is None:
        raise HTTPException(404, "empresa no encontrada")
    name = plain(p["company"])
    programs, ads = [], []
    for cat, run in software.niche_runs():
        for s in run.get("software") or []:
            if name in {plain(c) for c in s["companies"]}:
                programs.append({"key": software.key(s["name"]), "name": s["name"],
                                 "what": s["what"]})
    from . import jobs
    for ad in jobs.ads_catalog():
        if ad["relevant"] and not ad["agency"] and ad["employer"] and \
                (plain(ad["employer"]) in name or name in plain(ad["employer"])):
            ads.append(ad)
    return {"signals": signals.load(prospect_id), "software": programs, "ads": ads,
            "places": signals.places_key() is not None}


@app.post("/api/companies/signals")
def api_companies_signals(req: SignalsRequest):
    """Read the website and Google reviews of these companies, in the background."""
    from . import signals
    ids = list(dict.fromkeys(req.ids))
    label = (db.get_prospect(ids[0]) or {}).get("company", "") if len(ids) == 1 \
        else f"{len(ids)} empresas"
    def work(log):
        signals.read_companies(ids, _client_maker(), req.max_usd, req.reviews, log)
        _sort_after(_niches_of(ids), log)
    return _start_task("signals", f"Web y reseñas · {label}", work, {"companies": ids})


class PhonesRequest(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)


@app.post("/api/companies/phones")
def api_companies_phones(req: PhonesRequest):
    """Look for the phone of these companies on their own websites. Free: no model."""
    from . import phones
    ids = list(dict.fromkeys(req.ids))
    return _start_task("phones", f"Teléfonos en sus webs · {len(ids)} empresas",
                       lambda log: phones.find(ids, log), {"companies": ids})


def _niches_of(ids: list[int]) -> list[dict]:
    found = {}
    for pid in ids:
        cid = db.prospect_category(pid)
        if cid is not None and cid not in found:
            found[cid] = db.get_category(cid)
    return [c for c in found.values() if c]


SORT_AFTER_USD = 0.3


def _sort_after(categories: list[dict], log) -> None:
    """After research that adds evidence, put it under the niche's pains."""
    from . import pain_map
    for cat in categories:
        log(f"Ordenando pruebas en dolores · {cat['name']}")
        pain_map.sort_pending(cat, _client_maker(), SORT_AFTER_USD, log)


# --- pains (pain_map.py): the centre of the app ------------------------------------

@app.get("/api/pains")
def api_pains_overview():
    from . import pain_map
    return pain_map.overview()


@app.get("/api/niches/{category_id}/pains")
def api_niche_pains(category_id: int):
    from . import pain_map
    return pain_map.niche_pains(_category(category_id))


@app.post("/api/niches/{category_id}/pains")
def api_add_pain(category_id: int, req: PainEdit):
    from . import pain_map
    try:
        return {"id": pain_map.add(_category(category_id), req.model_dump())}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/niches/{category_id}/pains/sort")
def api_sort_pains(category_id: int, req: SortRequest):
    from . import pain_map, pains
    cat = _category(category_id)
    return _start_task("pains", f"Ordenar pruebas · {pains.niche_title(cat)}",
                       lambda log: pain_map.sort_pending(cat, _client_maker(), req.max_usd, log),
                       {"niche": category_id})


@app.get("/api/pains/{pain_id}")
def api_pain(pain_id: int):
    from . import pain_map
    found = pain_map.pain_detail(pain_id)
    if found is None:
        raise HTTPException(404, "dolor no encontrado")
    return found


@app.patch("/api/pains/{pain_id}")
def api_edit_pain(pain_id: int, req: PainEdit):
    from . import pain_map
    try:
        if not pain_map.edit(pain_id, req.model_dump()):
            raise HTTPException(404, "dolor no encontrado")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return pain_map.pain_detail(pain_id)


@app.post("/api/pains/{pain_id}/merge")
def api_merge_pain(pain_id: int, req: PainMerge):
    from . import pain_map
    if not pain_map.merge(pain_id, req.into):
        raise HTTPException(400, "solo se pueden unir dos dolores distintos del mismo nicho")
    return pain_map.pain_detail(req.into)


@app.get("/api/companies/{prospect_id}/pains")
def api_company_pains(prospect_id: int):
    from . import pain_map
    found = pain_map.company_pains(prospect_id)
    if found is None:
        raise HTTPException(404, "empresa no encontrada")
    return found


@app.post("/api/companies/{prospect_id}/pains/{pain_id}/call")
def api_call_outcome(prospect_id: int, pain_id: int, req: CallOutcome):
    from . import pain_map
    if db.get_prospect(prospect_id) is None:
        raise HTTPException(404, "empresa no encontrada")
    try:
        return pain_map.record_call(prospect_id, pain_id, req.verdict, req.note)
    except LookupError as e:
        raise HTTPException(404, str(e))


@app.delete("/api/evidence/{evidence_id}")
def api_drop_proof(evidence_id: int):
    """A call outcome is deleted; any other evidence is only untied from its pain."""
    from . import pain_map
    if not (pain_map.delete_call(evidence_id) or pain_map.unlink(evidence_id)):
        raise HTTPException(404, "prueba no encontrada")
    return {"ok": True}


@app.get("/api/ads")
def api_ads():
    """Every job ad read, across niches."""
    from . import jobs
    return jobs.ads_catalog()


@app.get("/api/ads/{ad_id}")
def api_ad(ad_id: str):
    from . import jobs
    found = jobs.ad_detail(ad_id)
    if found is None:
        raise HTTPException(404, "oferta no encontrada")
    return found


@app.get("/api/software")
def api_software():
    """Every program the research has named, most used first."""
    from . import software
    return software.catalog()


@app.post("/api/software")
def api_software_add(req: SoftwareRequest):
    """Add a program by hand, to research it."""
    from . import software
    try:
        stored = software.add(req.name, req.what, req.website)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"key": stored["key"]}


@app.get("/api/software/{key}")
def api_software_detail(key: str):
    from . import software
    found = software.detail(key)
    if found is None:
        raise HTTPException(404, "programa no encontrado")
    return found


@app.post("/api/software/{key}/research")
def api_software_research(key: str, req: SoftwareResearchRequest):
    """Read more about one program: pages given by hand, optional paid searches."""
    from . import software
    found = software.detail(key)
    if found is None:
        raise HTTPException(404, "programa no encontrado")
    urls = _clean_urls(req.urls)
    return _start_task("software", f"Software · {found['name']}",
                       lambda log: software.research(key, _client_maker(), urls, req.searches,
                                                     req.max_usd, log),
                       {"software": key})


@app.get("/api/stats")
def api_stats():
    return db.stats()


@app.get("/api/results/{kind}")
def api_results(kind: str):
    """Results for one kind. Discovery groups by niche category (across runs);
    companies stays grouped by the query (run) that produced them."""
    if kind == "discover":
        return db.categorized_results()
    if kind == "companies":
        return db.grouped_results(kind)
    raise HTTPException(404, "unknown kind")


# --- categories --------------------------------------------------------------

@app.get("/api/categories")
def api_categories():
    """All niche categories — backs the 'move to category' picker."""
    return db.list_categories()


@app.put("/api/categories/{category_id}")
def api_rename_category(category_id: int, req: CategoryRequest):
    """Rename a category; renaming onto an existing name merges the two."""
    old = db.get_category(category_id)
    try:
        cat = db.rename_category(category_id, req.name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if cat is None:
        raise HTTPException(404, "nicho no encontrado")
    from . import jobs, pains
    calls.move_guide(old["slug"], cat["slug"], jobs.jobs_path, pains._run_path)
    return cat


@app.delete("/api/categories/{category_id}")
def api_delete_category(category_id: int):
    """Delete a category with every search and prospect filed under it."""
    if not db.delete_category(category_id):
        raise HTTPException(404, "nicho no encontrado")
    return {"deleted": category_id}


@app.put("/api/runs/{run_id}/category")
def api_set_run_category(run_id: int, req: RunCategoryRequest):
    """Refile one search under a different category (by id, or a new name).

    Backs fixing a miscategorized search and manual merges. Body carries either
    category_id (an existing category, or null to un-file) or name (find/create).
    """
    if req.name is not None and req.name.strip():
        try:
            category_id = db.find_or_create_category(req.name)["id"]
        except ValueError as e:
            raise HTTPException(400, str(e))
    else:
        category_id = req.category_id
        if category_id is not None and db.get_category(category_id) is None:
            raise HTTPException(404, "nicho no encontrado")
    if not db.set_run_category(run_id, category_id):
        raise HTTPException(404, "run not found")
    return {"id": run_id, "category_id": category_id}


# --- runs --------------------------------------------------------------------

@app.post("/api/runs")
def api_create_run(req: RunRequest):
    # Import here so browsing works even if the agent stack can't be built.
    from .service import start_run_async
    try:
        run_id = start_run_async(req.kind, req.query, req.count,
                                 thorough=req.thorough)
    except SystemExit as e:  # make_client() with no API key
        raise HTTPException(400, str(e))
    return {"run_id": run_id}


@app.post("/api/niches")
def api_niches(req: NicheRequest):
    """Suggest niches for a city — a fast, synchronous reasoning call (no run)."""
    from .service import friendly_api_error, suggest_niches_for
    try:
        niches = suggest_niches_for(req.location, req.count)
    except SystemExit as e:  # make_client() with no API key
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, friendly_api_error(e))
    return {"niches": niches}


@app.get("/api/runs")
def api_runs():
    return db.list_runs()


@app.get("/api/runs/{run_id}")
def api_run(run_id: int):
    run = db.get_run(run_id)
    if not run:
        raise HTTPException(404, "run not found")
    return run


@app.delete("/api/runs/{run_id}")
def api_delete_run(run_id: int):
    """Delete a whole search (run) and all the prospects it produced."""
    if not db.delete_run(run_id):
        raise HTTPException(404, "run not found")
    return {"deleted": run_id}


# --- static / dashboard ------------------------------------------------------

@app.get("/")
def index():
    # no-cache so dashboard edits always load fresh (the browser revalidates).
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


# Serve any other static assets (none required today, but future-proof).
if STATIC.exists():
    app.mount("/static", StaticFiles(directory=STATIC), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
