"""
Service layer: bridges the agent (agent.py) and persistence (db.py) for the web
server (server.py).

- run_batch(): qualify a list of prospects, persisting each result and updating
  run progress as it goes. One bad company doesn't kill the batch.
- start_run_async(): kick off a discovery-and/or-qualification run on a background
  thread and return immediately with a run id the frontend can poll.
- friendly_api_error(): translation of common API failures into actionable text.
"""

import fcntl
import threading
import time
from datetime import datetime, timezone

import anthropic

from . import db, gmailer
from .agent import (
    categorize_niche,
    discover_candidates,
    draft_email_body,
    draft_email_subject,
    draft_followup_email,
    draft_outreach_email,
    find_contact,
    review_outreach_email,
    run_prospect,
    suggest_niches,
)
from .config import (
    ROOT,
    email_review_enabled,
    get_auto_mark_tiers,
    get_output_language,
    get_review_model,
    make_client,
    scheduler_enabled,
    using_proxy,
)
from .email_lint import lint_email
from .icp import ICP


def friendly_api_error(e: Exception) -> str:
    """Turn common API failures into something actionable instead of a traceback."""
    msg = str(e)
    if isinstance(e, anthropic.APIConnectionError):
        cause = repr(e.__cause__ or "")
        if "CERTIFICATE_VERIFY_FAILED" in cause:
            return ("TLS verification failed — this network likely runs an intercepting "
                    "proxy. Point Python at your system CA bundle:\n"
                    "  export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt")
        return f"Could not reach the API (check your network): {msg}"
    if isinstance(e, anthropic.AuthenticationError):
        return "ANTHROPIC_API_KEY is invalid or revoked. Check .env / console.anthropic.com."
    if "credit balance is too low" in msg:
        return ("Your Anthropic account is out of credits. Add credits at\n"
                "  https://console.anthropic.com -> Plans & Billing\n"
                "(Or point ANTHROPIC_BASE_URL at your LiteLLM instance instead.)")
    if isinstance(e, anthropic.RateLimitError):
        return "Rate limited. Wait a moment and retry, or use a smaller count."
    if isinstance(e, anthropic.NotFoundError) and using_proxy():
        return (f"Endpoint or model not found on the proxy: {msg}\n"
                "Run `python scripts/check_setup.py` to list models it actually "
                "serves, then set PROSPECT_MODEL in .env.")
    return msg


def run_batch(client: anthropic.Anthropic, prospects: list[dict], icp: str = ICP,
              run_id: int | None = None, thorough: bool = False) -> list[dict]:
    """Research + qualify each prospect, persisting results as they land.

    `prospects` is a list of {'company', 'hint'}. Returns the list of result
    records (qualified verdicts or {'company', 'error'}). If run_id is given, each
    completed company bumps that run's progress counter. `thorough` deepens the
    research stage (see agent.run_prospect).
    """
    results = []
    for p in prospects:
        company = p["company"]
        try:
            record = run_prospect(client, company, icp, p.get("hint", ""),
                                  thorough=thorough)
        except Exception as e:  # one bad company shouldn't kill the batch
            record = {"company": company, "error": friendly_api_error(e)}
        if p.get("website"):  # keep the discovered domain for future dedup
            record.setdefault("website", p["website"])
        pid = db.insert_prospect(record, run_id=run_id)
        db.mark_if_fit(pid, get_auto_mark_tiers())
        if run_id is not None:
            db.bump_run_progress(run_id)
        results.append(record)
    return results


MAX_DISCOVERY_ATTEMPTS = 4     # times to re-ask discovery for fresh names
DISCOVERY_OVERSHOOT = 5        # ask for a few extra so filtering still leaves enough
MAX_EXCLUDE_HINTS = 60         # cap on the 'already have' list sent to the model


def _discover_unresearched(client: anthropic.Anthropic, niche: str,
                           count: int) -> list[dict]:
    """Discover up to `count` companies we haven't researched yet.

    A single discovery pass tends to re-find companies already in the DB, so a
    repeated search on the same niche can yield nothing new. This retries
    discovery, each pass telling the model which names to avoid (the ones we
    already have plus those found so far), until it has `count` fresh companies or
    stops making progress. Returns candidate dicts — possibly fewer than `count`,
    or empty if the niche is genuinely exhausted.
    """
    avoid = db.researched_company_names(limit=MAX_EXCLUDE_HINTS)
    fresh: list[dict] = []
    for _ in range(MAX_DISCOVERY_ATTEMPTS):
        need = count - len(fresh)
        if need <= 0:
            break
        exclude = avoid + [c["company"] for c in fresh]
        batch = discover_candidates(client, niche, ICP, need + DISCOVERY_OVERSHOOT,
                                    exclude=exclude)
        if not batch:
            break  # the model genuinely found nothing — stop hitting the API
        # A pass that only re-finds known companies isn't a dead end: the growing
        # exclusion list steers the next pass elsewhere, so keep going until we hit
        # the target or run out of attempts.
        fresh = db.filter_unresearched(fresh + batch)  # drop known + dups, keep order
    return fresh[:count]


def _execute_run(client: anthropic.Anthropic, run_id: int, kind: str,
                 query: str, count: int, thorough: bool = False) -> None:
    """Body of a run, executed on the worker thread. Persists via run_batch and
    marks the run done/error at the end."""
    try:
        if kind == "discover":
            candidates = _discover_unresearched(client, query, count)
            if not candidates:
                db.finish_run(run_id, "error",
                              "No new companies found for this niche — you may have "
                              "already researched the ones out there. Try a "
                              "different or broader niche.")
                return
            prospects = [{"company": c["company"], "hint": c.get("hint", ""),
                          "website": c.get("website", "")} for c in candidates]
            # Discovery skips companies already in the DB (by name or domain) so a
            # repeated search never re-researches them. The Research-companies tab
            # deliberately does NOT filter — naming a known company re-researches it.
            prospects = db.filter_unresearched(prospects)
            if not prospects:
                db.finish_run(run_id, "done")  # everything was already researched
                return
        else:  # 'companies' — query is a comma/newline separated list of names
            names = [n.strip() for n in query.replace("\n", ",").split(",")
                     if n.strip()]
            prospects = [{"company": n, "hint": ""} for n in names]

        if not prospects:
            db.finish_run(run_id, "error", "No companies to process.")
            return

        db.set_run_total(run_id, len(prospects))
        run_batch(client, prospects, ICP, run_id=run_id, thorough=thorough)
        db.finish_run(run_id, "done")
    except Exception as e:  # discovery itself failed, or something unexpected
        db.finish_run(run_id, "error", friendly_api_error(e))


def categorize_run(client: anthropic.Anthropic, query: str) -> int | None:
    """Resolve a discovery query to a niche category id, creating one if needed.

    Best-effort: a categorization hiccup returns None (the run just starts
    uncategorized and can be filed later) rather than blocking the search. Only
    discovery runs are categorized — the companies tab stays run-grouped.
    """
    try:
        existing = [c["name"] for c in db.list_categories()]
        name = categorize_niche(client, query, existing)
        if not name:
            return None
        return db.find_or_create_category(name)["id"]
    except Exception:
        return None


def start_run_async(kind: str, query: str, count: int = 10, thorough: bool = False,
                    client: anthropic.Anthropic | None = None,
                    category_id: int | None = None) -> int:
    """Create a run row and launch it on a daemon thread. Returns the run id
    immediately so the caller (HTTP handler) can respond and the frontend can poll
    GET /api/runs/{id} for progress. Discovery runs are filed under a niche
    category first (a quick reasoning call, unless `category_id` names it) so
    results group by niche, not run."""
    if kind not in ("discover", "companies"):
        raise ValueError(f"unknown run kind: {kind!r}")
    client = client or make_client()
    if category_id is None and kind == "discover":
        category_id = categorize_run(client, query)
    run_id = db.create_run(kind, query, count, category_id=category_id)
    threading.Thread(
        target=_execute_run,
        args=(client, run_id, kind, query, count, thorough),
        daemon=True,
    ).start()
    return run_id


def suggest_niches_for(location: str, count: int = 8,
                       client: anthropic.Anthropic | None = None) -> list:
    """Suggest B2B niches for a location, ready to feed into a discovery run.

    Synchronous and quick (a single reasoning call) — unlike a research run, so
    the HTTP handler can return the niches directly.
    """
    client = client or make_client()
    return suggest_niches(client, location, ICP, count)


def next_draft_language(rec: dict) -> str:
    """The language a prospect's next draft is written in: the drawer's pick
    (draft_lang), else the current draft's language, else OUTPUT_LANGUAGE."""
    return (rec.get("draft_lang") or (rec.get("email") or {}).get("language")
            or get_output_language())


def draft_email_for(prospect_id: int, language: str | None = None,
                    client: anthropic.Anthropic | None = None) -> dict:
    """Draft, review, and store an outreach email for one prospect. Returns
    {'subject','body','language','review','contact'}.

    Synchronous. Drafts the email from the saved research (EMAIL_PROVIDER), runs
    the playbook checks + Claude review over it (see _review_draft), stores the
    reviewed text, then looks up where to send it (the contact search only runs
    once — a stored contact is reused across regenerations). `language` is
    'english' or 'spanish'; None uses next_draft_language. A prospect already
    emailed (a follow-up due or pending) gets a follow-up instead
    (draft_followup_for).
    Raises LookupError if the prospect is gone, ValueError if it's a
    failed-research row.
    """
    rec = db.get_prospect(prospect_id)
    if rec is None:
        raise LookupError("prospect not found")
    if rec.get("error"):
        raise ValueError("This entry is a failed research record — there's nothing "
                         "to write an email from.")
    if rec.get("sends"):                 # already emailed: the next one is a follow-up
        return draft_followup_for(prospect_id, language, client)
    language = language or next_draft_language(rec)
    client = client or make_client()
    draft = draft_outreach_email(client, rec, ICP, language)
    email = _store_reviewed(prospect_id, rec, draft, language, client)
    email["contact"] = _resolve_contact(prospect_id, rec, client)
    return email


def _followup_sends(rec: dict) -> list[dict] | None:
    """The emails already sent, when the prospect's current draft is a pending
    follow-up (drafting and review need them); None for a first email."""
    return rec.get("sends") if (rec.get("email") or {}).get("followup") else None


def draft_followup_for(prospect_id: int, language: str | None = None,
                       client: anthropic.Anthropic | None = None) -> dict:
    """Draft, review, and store a follow-up to the emails already sent to a
    prospect. Returns the same shape as draft_email_for.

    The follow-up becomes the prospect's current draft, marked pending
    (db.set_followup_draft), so it shows in To do until it's sent — as a reply
    in the same Gmail thread — or discarded. Redrafting a pending follow-up
    passes the current one so the new take differs. Raises LookupError if the
    prospect is gone, ValueError if nothing was sent yet or they already replied.
    """
    rec = db.get_prospect(prospect_id)
    if rec is None:
        raise LookupError("prospect not found")
    sends = rec.get("sends") or []
    if not sends:
        raise ValueError("Nothing sent yet — send the first email before a follow-up.")
    if rec.get("replied_at"):
        raise ValueError("They already replied — answer them in Gmail instead.")
    language = language or next_draft_language(rec)
    current = (rec["email"] or {}).get("body", "") if _followup_sends(rec) else ""
    client = client or make_client()
    draft = draft_followup_email(client, rec, sends, ICP, language, current)
    final, review = _review_draft(client, rec, draft, language, sends)
    db.set_followup_draft(prospect_id, final["subject"], final["body"], language)
    db.set_email_review(prospect_id, review)
    return {**final, "language": language, "review": review, "followup": True,
            "contact": (rec.get("email") or {}).get("contact")}


def discard_followup_for(prospect_id: int) -> None:
    """Drop a prospect's pending follow-up draft (it goes back to Sent).
    Raises LookupError if the prospect is gone, ValueError if none is pending."""
    if db.get_prospect(prospect_id) is None:
        raise LookupError("prospect not found")
    if not db.discard_followup(prospect_id):
        raise ValueError("No follow-up pending for this company.")


def save_email_edits(prospect_id: int, subject: str, body: str) -> dict:
    """Store hand edits to a prospect's drafted email (the drawer's autosave).

    Like redraft_subject_for, refreshes the stored review's `remaining` rule
    findings so the Pipeline status tracks the edited text. Returns
    {'subject', 'body', 'remaining'}. Raises LookupError if the prospect is
    gone, ValueError if there's no draft yet or it's already scheduled.
    """
    rec = db.get_prospect(prospect_id)
    if rec is None:
        raise LookupError("prospect not found")
    email = rec.get("email")
    if not email:
        raise ValueError("No drafted email yet — draft one first.")
    if email.get("scheduled_at"):
        # The scheduler holds its own copy of the text. Saving here would show
        # the edit while the old words are what actually go out.
        raise ValueError("This email is scheduled — cancel the schedule to edit it.")
    db.set_email_text(prospect_id, subject, body)
    remaining = lint_email(subject, body, email.get("language") or get_output_language(),
                           followup=bool(email.get("followup")))
    review = email.get("review")
    if review:
        db.set_email_review(prospect_id, {**review, "remaining": remaining})
    return {"subject": subject, "body": body, "remaining": remaining}


def redraft_subject_for(prospect_id: int, body: str | None = None,
                        subject: str | None = None,
                        client: anthropic.Anthropic | None = None) -> dict:
    """Write a new subject for a prospect's drafted email and store it.

    `body`/`subject` are what's in the editor (unsent edits included), else the
    stored draft. Only the subject is saved; the stored review's `remaining`
    rule findings are refreshed so the queue status tracks the new subject.
    Returns {'subject', 'remaining'}. Raises LookupError if the prospect is
    gone, ValueError if there's no draft yet.
    """
    rec = db.get_prospect(prospect_id)
    if rec is None:
        raise LookupError("prospect not found")
    email = rec.get("email")
    if not email or not (body or email.get("body")):
        raise ValueError("No drafted email yet — draft one first.")
    if email.get("followup"):
        raise ValueError("A follow-up keeps the thread's subject (“Re: …”).")
    body = body if body is not None else email.get("body", "")
    current = subject if subject is not None else email.get("subject", "")
    language = email.get("language") or get_output_language()
    new = draft_email_subject(client or make_client(), rec, body, ICP, language, current)
    db.set_email_subject(prospect_id, new)
    remaining = lint_email(new, email.get("body", ""), language)
    review = email.get("review")
    if review:
        db.set_email_review(prospect_id, {**review, "remaining": remaining})
    return {"subject": new, "remaining": remaining}


def redraft_body_for(prospect_id: int, subject: str | None = None,
                     body: str | None = None,
                     client: anthropic.Anthropic | None = None) -> dict:
    """Write a new body for a prospect's drafted email, keep its subject, store both.

    `subject`/`body` are what's in the editor (unsaved edits included), else the
    stored draft; the body is passed so the new one differs from it. The new
    body gets the same playbook checks + review as a full draft, but only the
    body is taken from the review — the subject stays as given. Clears a hand
    approval, like a full redraft does. Returns
    {'subject', 'body', 'review'}. Raises LookupError if the prospect is gone,
    ValueError if there's no draft yet.
    """
    rec = db.get_prospect(prospect_id)
    if rec is None:
        raise LookupError("prospect not found")
    email = rec.get("email")
    if not email:
        raise ValueError("No drafted email yet — draft one first.")
    subject = subject if subject is not None else email.get("subject", "")
    current = body if body is not None else email.get("body", "")
    language = email.get("language") or get_output_language()
    client = client or make_client()
    sends = _followup_sends(rec)
    if sends:
        new = draft_followup_email(client, rec, sends, ICP, language, current)["body"]
    else:
        new = draft_email_body(client, rec, subject, ICP, language, current)
    final, review = _review_draft(client, rec, {"subject": subject, "body": new},
                                  language, sends)
    review["remaining"] = lint_email(subject, final["body"], language,
                                     followup=bool(sends))
    db.set_email_text(prospect_id, subject, final["body"])
    db.set_email_review(prospect_id, review)
    db.set_draft_approved(prospect_id, False)   # a new body needs a fresh look
    return {"subject": subject, "body": final["body"], "review": review}


def review_email_for(prospect_id: int,
                     client: anthropic.Anthropic | None = None) -> dict:
    """Re-run the review on a prospect's stored draft, without redrafting.

    Reviews the ORIGINAL draft kept by the last review when there is one (so a
    retry after a failed review starts from what the drafter wrote), else the
    stored text. Backs the auto-draft retry for reviews that errored. Returns the
    same shape as draft_email_for, minus 'contact'.
    """
    rec = db.get_prospect(prospect_id)
    if rec is None:
        raise LookupError("prospect not found")
    email = rec.get("email")
    if not email:
        raise ValueError("No drafted email to review — generate one first.")
    original = (email.get("review") or {}).get("original") or {
        "subject": email.get("subject", ""), "body": email.get("body", "")}
    language = email.get("language") or get_output_language()
    return _store_reviewed(prospect_id, rec, original, language,
                           client or make_client(), _followup_sends(rec))


def _store_reviewed(prospect_id: int, rec: dict, draft: dict, language: str,
                    client: anthropic.Anthropic,
                    sends: list[dict] | None = None) -> dict:
    """Review a draft and persist the result (final text + review record).
    `sends` marks it as a follow-up (see _review_draft); a pending follow-up
    stays pending, since set_prospect_email leaves followup_at alone."""
    final, review = _review_draft(client, rec, draft, language, sends)
    db.set_prospect_email(prospect_id, final["subject"], final["body"], language)
    db.set_email_review(prospect_id, review)
    return {**final, "language": language, "review": review}


def _review_draft(client: anthropic.Anthropic, rec: dict, draft: dict,
                  language: str, sends: list[dict] | None = None) -> tuple[dict, dict]:
    """Run the playbook checks and the Claude review over one draft.

    `sends` (the emails already sent) marks the draft as a follow-up: it's
    checked with the follow-up rules and reviewed against the follow-up brief.

    Returns (final {'subject','body'}, review record). The record keeps the
    drafter's original text, the deterministic findings before (`lint`) and after
    (`remaining`) review, and Claude's fixes (`issues`). A review failure never
    loses the draft: it's stored unreviewed with `error` set, so the queue shows it
    as needing attention and the auto-draft job retries just the review.
    """
    original = {"subject": draft.get("subject", ""), "body": draft.get("body", "")}
    followup = bool(sends)
    lint = lint_email(original["subject"], original["body"], language, followup=followup)
    review = {
        "original": original, "lint": lint, "issues": [], "remaining": lint,
        "changed": False, "model": None, "error": None,
        "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if not email_review_enabled():
        review["skipped"] = True
        return original, review
    try:
        out = review_outreach_email(client, rec, original, ICP, language, lint,
                                    sends=sends)
    except Exception as e:  # keep the draft; mark it unreviewed
        review["error"] = friendly_api_error(e)
        return original, review
    final = {"subject": out["subject"], "body": out["body"]}
    review.update(
        issues=out["issues"], model=get_review_model(),
        remaining=lint_email(final["subject"], final["body"], language, followup=followup),
        changed=final != original,
    )
    return final, review


def _resolve_contact(prospect_id: int, rec: dict,
                     client: anthropic.Anthropic) -> dict | None:
    """Where to send the email. Reuse a stored contact, else search for one.

    Best-effort: a lookup failure never breaks email generation — it just means
    we return no contact yet. Retrying is a separate, explicit action
    (find_contact_for / the "Find contact" button).
    """
    existing = (rec.get("email") or {}).get("contact")
    if existing and existing.get("email"):
        return existing
    try:
        found = find_contact(client, rec)
    except Exception:
        return existing
    return _persist_found(prospect_id, found) if found else existing


def find_contact_for(prospect_id: int,
                     client: anthropic.Anthropic | None = None) -> dict | None:
    """Search the web for where to send outreach and store it. Returns the contact
    dict, or None if no real address was found.

    Unlike the search folded into email generation, this always runs a fresh
    search and lets errors propagate — it backs the on-demand "Find contact"
    button, so the caller can surface a failure and let the user retry.
    """
    rec = db.get_prospect(prospect_id)
    if rec is None:
        raise LookupError("prospect not found")
    found = find_contact(client or make_client(), rec)
    return _persist_found(prospect_id, found) if found else None


def _persist_found(prospect_id: int, found: dict) -> dict:
    """Store a find_contact() result, normalizing blank fields to NULL."""
    return db.set_prospect_contact(prospect_id, found["email"],
                                   found.get("phone") or None,
                                   found.get("website") or None,
                                   found.get("source_url") or None)


# --- Auto-draft the "to contact" queue ----------------------------------------
# One job, two triggers: scripts/draft_queued.py (cron / terminal) and the
# dashboard's "Draft now" button (start_draft_queued_async). Both take the same
# file lock, so a cron run and a button press never draft the same queue twice.

DRAFT_LOCK = ROOT / ".draft_queued.lock"
DRAFT_PACE_SECONDS = 2.0          # gap between prospects (be gentle)
DRAFT_MAX_CONSECUTIVE_ERRORS = 3  # abort the batch — the endpoint is likely down

# Progress of the dashboard-started job, polled by GET /api/outreach/draft-status.
# Only this process's job is tracked; a cron run shows up as the lock being held.
_draft_job: dict = {"running": False}
_draft_job_guard = threading.Lock()


def acquire_draft_lock():
    """Return an open, flock'd file handle, or None if a draft run holds it."""
    fh = open(DRAFT_LOCK, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    return fh


def release_draft_lock(fh) -> None:
    fcntl.flock(fh, fcntl.LOCK_UN)
    fh.close()


def draft_queued(limit: int | None = 10, client: anthropic.Anthropic | None = None,
                 log=None, on_progress=None, pace: float = DRAFT_PACE_SECONDS,
                 ids: list[int] | None = None, followups: bool = True) -> dict:
    """Draft + review emails for up to `limit` queued prospects. Caller holds the lock.

    Never-drafted prospects get a full draft (draft_email_for); ones whose review
    failed last time only get the review re-run (review_email_for). limit=None
    drafts until nothing is left: after each pass it re-reads the queue (catching
    prospects marked meanwhile), skipping ones already tried this run so a
    failing prospect isn't retried in a loop. `log(level, msg)` receives one line
    per prospect; `on_progress(counts, current)` is called before each prospect
    and once at the end with current=None. A burst of consecutive failures
    (including failed reviews — usually the Anthropic side being down) aborts the
    run. `ids` drafts exactly those prospects instead (one pass, full redraft
    each — see db.prospects_to_draft), ignoring `limit`. followups=False skips
    follow-ups, drafting first emails only. Returns {'total','done',
    'ok','blocked','failed','aborted'}; 'blocked' drafts were stored but failed
    review or rule checks.
    """
    log = log or (lambda level, msg: None)
    tried: set[int] = set()

    def next_work() -> list[dict]:
        if ids is not None:
            return [] if tried else db.prospects_to_draft(ids)
        if limit is not None:
            return db.queued_needing_draft(limit, followups)
        return [w for w in db.queued_needing_draft(None, followups)
                if w["id"] not in tried]

    work = next_work()
    counts = {"total": len(work), "done": 0, "ok": 0, "blocked": 0, "failed": 0,
              "aborted": False}
    if not work:
        log("info", "Queue empty — nothing to draft.")
        return counts
    client = client or make_client()
    consecutive = 0
    while work:
        for i, w in enumerate(work):
            tried.add(w["id"])
            if on_progress:
                on_progress(counts, w["company"])
            try:
                if w["drafted"]:
                    email = review_email_for(w["id"], client=client)
                else:
                    email = draft_email_for(w["id"], client=client)
            except Exception as e:
                consecutive += 1
                counts["failed"] += 1
                log("warning", f"✗ {w['company']} — {friendly_api_error(e).splitlines()[0][:160]}")
            else:
                review = email["review"]
                if review.get("error"):
                    consecutive += 1
                    counts["blocked"] += 1
                    log("warning", f"~ {w['company']} — drafted, review failed: "
                                   f"{review['error'].splitlines()[0][:160]}")
                else:
                    consecutive = 0
                    counts["blocked" if review["remaining"] else "ok"] += 1
                    contact = (email.get("contact") or {}).get("email") or "no contact"
                    log("info", f"✓ {w['company']} — {len(review['issues'])} fix(es), "
                                f"{len(review['remaining'])} rule(s) still broken, {contact}")
            counts["done"] += 1
            if consecutive >= DRAFT_MAX_CONSECUTIVE_ERRORS:
                counts["aborted"] = True
                log("error", f"Aborting after {consecutive} consecutive failures.")
                break
            if i < len(work) - 1:
                time.sleep(pace)
        if counts["aborted"] or limit is not None:
            break
        work = next_work()          # anything marked while we were drafting
        if work:
            counts["total"] += len(work)
            time.sleep(pace)
    if on_progress:
        on_progress(counts, None)
    return counts


def start_draft_queued_async(limit: int | None = None,
                             client: anthropic.Anthropic | None = None,
                             ids: list[int] | None = None) -> dict:
    """Run draft_queued on a background thread for the dashboard — the whole
    queue, or just `ids` when given ("Draft selected"). Returns the
    initial job status. Raises RuntimeError if a draft run (this process's, or a
    cron/terminal one) is already going, SystemExit if the API key is missing."""
    with _draft_job_guard:
        if _draft_job.get("running"):
            raise RuntimeError("A draft run is already in progress.")
        if _queue_job.get("running"):
            raise RuntimeError("Emails are being queued — wait for that to finish.")
        lock = acquire_draft_lock()
        if lock is None:
            raise RuntimeError("A draft run (cron or terminal) is already in progress.")
        try:
            client = client or make_client()
        except SystemExit:
            release_draft_lock(lock)
            raise
        _draft_job.clear()
        _draft_job.update(running=True, total=0, done=0, ok=0, blocked=0, failed=0,
                          aborted=False, current=None, error=None,
                          started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          finished_at=None)

    def progress(counts, current):
        _draft_job.update(counts, current=current)

    def work():
        try:
            draft_queued(limit, client=client, on_progress=progress, ids=ids)
        except Exception as e:  # unexpected — surface it instead of a stuck job
            _draft_job["error"] = friendly_api_error(e)
        finally:
            release_draft_lock(lock)
            _draft_job.update(running=False, current=None,
                              finished_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))

    # Snapshot before starting: a fast job (empty queue) can finish before a
    # post-start read, making the "initial" status look already done.
    status = draft_job_status()
    threading.Thread(target=work, daemon=True).start()
    return status


def draft_job_status() -> dict:
    """The dashboard job's progress, plus whether another run holds the lock."""
    status = dict(_draft_job)
    if not status.get("running"):
        lock = acquire_draft_lock()
        status["locked_elsewhere"] = lock is None
        if lock is not None:
            release_draft_lock(lock)
    return status


# --- Gmail outreach: send + reply tracking -----------------------------------

def _ms_epoch_to_iso(ms: str | None) -> str:
    """Gmail's internalDate (ms since epoch, as a string) -> our UTC ISO format.

    Falls back to 'now' if Gmail ever hands back something unparseable, so a
    detected reply is never dropped for want of a timestamp.
    """
    try:
        return (datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc)
                .isoformat(timespec="seconds"))
    except (TypeError, ValueError):
        return datetime.now(timezone.utc).isoformat(timespec="seconds")


def send_outreach(prospect_id: int, subject: str | None = None,
                  body: str | None = None) -> dict:
    """Send a prospect's outreach email via Gmail and record the send.

    subject/body override the stored draft (the user's in-editor edits); when
    given they're persisted before sending so the stored copy matches what went
    out. Uses the stored contact address. A pending follow-up goes out as a
    reply in the thread of the earlier emails. Returns {'id', 'sent_at', 'thread_id'}.
    Raises LookupError if the prospect is gone, ValueError if there's no draft or
    no address, and gmailer.GmailNotConfigured if the account isn't connected.
    """
    rec = db.get_prospect(prospect_id)
    if rec is None:
        raise LookupError("prospect not found")
    email = rec.get("email")
    if not email:
        raise ValueError("No drafted email to send — generate one first.")
    contact = email.get("contact") or {}
    to = contact.get("email")
    if not to:
        raise ValueError("No contact address — use “Find contact” first.")

    subject = subject if subject is not None else email.get("subject", "")
    body = body if body is not None else email.get("body", "")
    if not body.strip():
        raise ValueError("The email body is empty — nothing to send.")
    sends = _followup_sends(rec)
    if sends and rec.get("replied_at"):
        raise ValueError("They replied meanwhile — the follow-up wasn't sent.")
    thread_id = sends[0].get("thread_id") if sends else None
    # Persist the edited text so the stored draft matches what we actually send.
    db.set_prospect_email(prospect_id, subject, body,
                          email.get("language") or get_output_language())

    sent = gmailer.send_email(to, subject, body, thread_id=thread_id)
    db.mark_sent(prospect_id, sent["message_id"], sent["thread_id"],
                 subject=subject, body=body, contact_email=to)
    updated = db.get_prospect(prospect_id)
    return {
        "id": prospect_id,
        "sent_at": (updated.get("email") or {}).get("sent_at"),
        "thread_id": sent["thread_id"],
    }


# --- Scheduled sends (via the prospector-scheduler service) ------------------
#
# Outreach goes out through an always-on scheduler service, not from here: the
# dashboard freezes a draft and queues it, and the scheduler picks the slot
# (send windows, daily cap, spacing: docs/email-deliverability.md) and sends it.
# The prospect database stays ours: we record the schedule, and a later
# reconcile pass turns a finished job into a normal send.


def schedule_outreach(prospect_id: int, send_at: str | None = None) -> dict:
    """Freeze a prospect's draft and queue it on the scheduler.

    Without `send_at` the scheduler gives it the next paced slot; with one, it
    goes out at that moment. Same preconditions as send_outreach — a draft, a
    contact address, and (for a follow-up) no reply yet — checked here so a bad
    email fails now rather than silently at 10:00 on Monday.
    Returns {'id', 'scheduled_at', 'job_id'}.

    Raises LookupError if the prospect is gone, ValueError if it can't be sent,
    and scheduler.SchedulerUnavailable if the service can't be reached.
    """
    from . import scheduler

    rec = db.get_prospect(prospect_id)
    if rec is None:
        raise LookupError("prospect not found")
    email = rec.get("email")
    if not email:
        raise ValueError("No drafted email to schedule — generate one first.")
    if email.get("scheduled_at"):
        raise ValueError("Already scheduled — cancel it first to reschedule.")
    to = (email.get("contact") or {}).get("email")
    if not to:
        raise ValueError("No contact address — use “Find contact” first.")
    subject, body = email.get("subject", ""), email.get("body", "")
    if not body.strip():
        raise ValueError("The email body is empty — nothing to schedule.")

    when = _utc_iso(send_at) if send_at else None
    if when and when <= _now_iso():
        raise ValueError("That time has already passed — pick a future one.")

    sends = _followup_sends(rec)
    if sends and rec.get("replied_at"):
        raise ValueError("They replied — the follow-up wasn't scheduled.")
    thread_id = sends[0].get("thread_id") if sends else None

    job = scheduler.queue(
        to=to, subject=subject, body=body, send_at=when, thread_id=thread_id,
        # A follow-up to someone who answers over the weekend must not go out.
        skip_if_replied=bool(thread_id),
        # One key per email in the sequence: a retried request gets the same
        # job back instead of a second copy. The scheduler frees the key once
        # a job is canceled, skipped or failed, so queueing again still works.
        idempotency_key=f"prospect-{prospect_id}-send-{len(sends or []) + 1}",
    )
    db.set_scheduled(prospect_id, job["send_at"], job["id"])
    return {"id": prospect_id, "scheduled_at": job["send_at"], "job_id": job["id"]}


def unschedule_outreach(prospect_id: int) -> dict:
    """Withdraw a queued send, so the draft is editable and sendable again.

    Raises ValueError if the prospect isn't scheduled, LookupError if it's gone,
    and SchedulerUnavailable if the job can't be cancelled — including when it
    has already gone out, which must not be reported as cancelled.
    """
    from . import scheduler

    rec = db.get_prospect(prospect_id)
    if rec is None:
        raise LookupError("prospect not found")
    email = rec.get("email") or {}
    job_id = email.get("scheduler_job_id")
    if not email.get("scheduled_at") or not job_id:
        raise ValueError("That email isn't scheduled.")

    scheduler.cancel(job_id)          # raises if it already went out
    db.clear_scheduled(prospect_id)
    return {"id": prospect_id, "scheduled_at": None}


def reconcile_scheduled() -> dict:
    """Ask the scheduler what became of every queued send, and record it.

    This is how a scheduled email becomes a normal one: a job reporting 'sent'
    is written through db.mark_sent with the Gmail ids it carried back and the
    moment it actually went out — so the row lands in Sent and the follow-up
    schedule counts from the right date.

    A job that was skipped or failed clears the schedule and leaves the draft in
    To do, where it shows its reason; the email hasn't gone, so it stays sendable.

    Returns {'checked', 'sent', 'skipped', 'failed', 'pending', 'notes'}. One
    unreadable job doesn't abort the sweep.
    """
    from . import scheduler

    worklist = db.scheduled_prospects()
    counts = {"checked": len(worklist), "sent": 0, "skipped": 0, "failed": 0,
              "pending": 0, "notes": []}
    for item in worklist:
        try:
            job = scheduler.get(item["job_id"]) if item["job_id"] else None
        except scheduler.SchedulerUnavailable:
            # The box is down: leave the schedule alone and try again later.
            # Reporting these as pending is honest — we simply don't know yet.
            counts["pending"] += 1
            continue
        if job is None:
            # The scheduler has no such job (pruned, or rebuilt from empty). The
            # email may or may not have gone; say so rather than guess.
            db.clear_scheduled(item["id"])
            counts["failed"] += 1
            counts["notes"].append(
                f"{item['company']}: the scheduler lost job {item['job_id']} — "
                "check Gmail before resending.")
            continue

        status = job.get("status")
        if status == "pending":
            counts["pending"] += 1
        elif status == "sent":
            db.mark_sent(item["id"], job["gmail_message_id"], job["gmail_thread_id"],
                         subject=job.get("subject"), body=job.get("body"),
                         contact_email=job.get("recipient"),
                         sent_at=job.get("finished_at"))
            counts["sent"] += 1
        else:                                   # skipped, failed, canceled
            db.clear_scheduled(item["id"])
            counts["skipped" if status == "skipped" else "failed"] += 1
            counts["notes"].append(
                f"{item['company']}: {job.get('error') or status}")
    return counts


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _utc_iso(value: str) -> str:
    """Normalize a client timestamp to UTC ISO.

    The dashboard sends the local time the user picked with its offset, so
    "Monday 10:00" in Madrid arrives as 08:00Z. A value without an offset is
    read as UTC rather than guessed at.
    """
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"Not a valid date/time: {value!r}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


QUEUE_MAX_CONSECUTIVE_ERRORS = 3  # abort the batch — the scheduler is likely down

# Progress of the dashboard's "Queue all" job, polled by GET /api/outreach/queue-status.
_queue_job: dict = {"running": False}


def sendable(ids: list[int] | None = None, followups: bool = True) -> list[dict]:
    """The "Queue all" worklist: pipeline rows whose status is 'ready' (reviewed,
    no broken rules, has a contact), limited to `ids` when given, first emails
    only when not `followups`. Same order as the Pipeline table. Returns
    [{'id', 'company'}]."""
    wanted = set(ids) if ids is not None else None
    return [{"id": r["id"], "company": r["company"]} for r in db.active_contacts()
            if r["status"] == "ready" and (wanted is None or r["id"] in wanted)
            and (followups or not r["followup"])]


def queue_ready(ids: list[int] | None = None, on_progress=None,
                limit: int | None = None, followups: bool = True) -> dict:
    """Hand every ready draft (or just the ready ones of `ids`, or the first
    `limit` of them) to the scheduler, one by one, in Pipeline order, which is
    also the order they'll go out. A prospect sent or queued meanwhile is
    skipped, never queued twice.
    `on_progress(counts, current)` is called before each one and once at the
    end with current=None. Stops after QUEUE_MAX_CONSECUTIVE_ERRORS failures in
    a row. Returns {'total', 'done', 'queued', 'skipped', 'failed', 'aborted',
    'last_error', 'first_at', 'last_at'}; the last two are the send times of the
    first and last email queued.
    """
    work = sendable(ids, followups)[:limit]
    counts = {"total": len(work), "done": 0, "queued": 0, "skipped": 0, "failed": 0,
              "aborted": False, "last_error": None, "first_at": None, "last_at": None}
    consecutive = 0
    for w in work:
        if on_progress:
            on_progress(counts, w["company"])
        rec = db.get_prospect(w["id"])
        email = (rec or {}).get("email") or {}
        if rec is None or email.get("sent_at") or email.get("scheduled_at"):
            counts["skipped"] += 1
        else:
            try:
                out = schedule_outreach(w["id"])
            except Exception as e:
                consecutive += 1
                counts["failed"] += 1
                counts["last_error"] = f"{w['company']}: {friendly_api_error(e).splitlines()[0][:160]}"
            else:
                consecutive = 0
                counts["queued"] += 1
                counts["first_at"] = counts["first_at"] or out["scheduled_at"]
                counts["last_at"] = out["scheduled_at"]
        counts["done"] += 1
        if consecutive >= QUEUE_MAX_CONSECUTIVE_ERRORS:
            counts["aborted"] = True
            break
    if on_progress:
        on_progress(counts, None)
    return counts


def start_queue_ready_async(ids: list[int] | None = None) -> dict:
    """Run queue_ready on a background thread for the dashboard's "Queue all".
    Returns the initial job status. Raises RuntimeError if a queue or draft job
    is already running, scheduler.SchedulerUnavailable if it isn't configured."""
    from . import scheduler

    with _draft_job_guard:
        if _queue_job.get("running") or _auto_queue.get("running"):
            raise RuntimeError("Emails are already being queued.")
        if _draft_job.get("running"):
            raise RuntimeError("A draft run is in progress — wait for it to finish.")
        if not scheduler_enabled():
            raise scheduler.SchedulerUnavailable(
                "Sending goes through the scheduler, and it isn't set up. Set "
                "SCHEDULER_URL and SCHEDULER_TOKEN in .env.")
        _queue_job.clear()
        _queue_job.update(running=True, total=0, done=0, queued=0, skipped=0, failed=0,
                          aborted=False, last_error=None, first_at=None, last_at=None,
                          current=None, error=None,
                          started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          finished_at=None)

    def progress(counts, current):
        _queue_job.update(counts, current=current)

    def work():
        try:
            queue_ready(ids, on_progress=progress)
        except Exception as e:  # unexpected — surface it instead of a stuck job
            _queue_job["error"] = friendly_api_error(e)
        finally:
            _queue_job.update(running=False, current=None,
                              finished_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))

    status = queue_job_status()   # snapshot first, as in start_draft_queued_async
    threading.Thread(target=work, daemon=True).start()
    return status


def queue_job_status() -> dict:
    """The dashboard "Queue all" job's progress."""
    return dict(_queue_job)


# --- Auto-queue: keep the scheduler's queue topped up ------------------------
#
# With AUTO_QUEUE_TARGET=n the server wakes every AUTO_QUEUE_INTERVAL minutes
# and, while the scheduler holds fewer than n pending emails, queues drafts that
# are already 'ready', then drafts more from To do and queues the ones that pass
# review. A draft that needs review is never queued by the loop — it waits for a
# hand approval, after which it's 'ready' like any other. Follow-ups stay manual:
# the loop neither drafts nor queues them. With AUTO_DRAFT_BUFFER=m it also keeps
# m 'ready' drafts in reserve beyond what the scheduler holds, so there's always
# a stock to read over and to queue from.

# The loop's last tick and whether one is running, for GET /api/outreach/auto-queue.
_auto_queue: dict = {"running": False}
_auto_queue_stop = threading.Event()


def auto_queue_tick(target: int, client: anthropic.Anthropic | None = None,
                    buffer: int = 0) -> dict:
    """One top-up pass: bring the scheduler's pending queue up to `target`, then
    draft until `buffer` ready first emails are left over, not yet queued.

    Reconciles finished jobs first, so a sent email frees its slot and a
    follow-up counts from the right day. Skips the pass (reporting why) when the
    scheduler is unreachable, or a draft or queue run is already going — the
    next tick tries again. Returns {'pending', 'queued', 'drafted', 'blocked',
    'ready', 'skipped', 'errors'}; 'ready' is the reserve left after the pass,
    'skipped' the reason nothing was attempted.
    """
    from . import scheduler

    out = {"pending": None, "queued": 0, "drafted": 0, "blocked": 0,
           "ready": None, "skipped": None, "errors": []}
    with _draft_job_guard:
        if _draft_job.get("running") or _queue_job.get("running"):
            out["skipped"] = "a draft or queue run from the dashboard is going"
            return out
        lock = acquire_draft_lock()
        if lock is None:
            out["skipped"] = "a draft run (cron or terminal) holds the lock"
            return out
        _auto_queue["running"] = True
    try:
        reconcile_scheduled()
        status = scheduler.status()
        if not status["connected"]:
            out["skipped"] = status.get("reason") or "scheduler unreachable"
            return out
        out["pending"] = status["pending"]

        def top_up():
            need = target - out["pending"] - out["queued"]
            if need <= 0:
                return 0
            counts = queue_ready(limit=need, followups=False)
            out["queued"] += counts["queued"]
            if counts["last_error"]:
                out["errors"].append(counts["last_error"])
            return target - out["pending"] - out["queued"]

        # Whatever the scheduler still lacks comes out of the reserve, so draft
        # both: the shortfall and what brings the reserve back up to `buffer`.
        short = top_up()
        want = short + max(0, buffer - len(sendable(followups=False)))
        if want > 0:
            drafted = draft_queued(want, client=client or make_client(), followups=False)
            out["drafted"], out["blocked"] = drafted["ok"], drafted["blocked"]
            top_up()
        out["ready"] = len(sendable(followups=False))
    except (Exception, SystemExit) as e:     # SystemExit: API key missing
        out["errors"].append((friendly_api_error(e) or repr(e)).splitlines()[0][:200])
    finally:
        release_draft_lock(lock)
        _auto_queue["running"] = False
    return out


def _auto_queue_loop(target: int, interval_s: float, buffer: int) -> None:
    while not _auto_queue_stop.is_set():
        started = datetime.now(timezone.utc).isoformat(timespec="seconds")
        result = auto_queue_tick(target, buffer=buffer)
        _auto_queue.update(last_run=started, last_result=result)
        print(f"[auto-queue] {started} {result}", flush=True)
        _auto_queue_stop.wait(interval_s)


def start_auto_queue(target: int, interval_minutes: float, buffer: int = 0) -> None:
    """Start the top-up loop on a daemon thread (server startup). The first
    pass runs right away."""
    _auto_queue_stop.clear()
    _auto_queue.update(enabled=True, target=target, buffer=buffer,
                       interval_minutes=interval_minutes)
    threading.Thread(target=_auto_queue_loop,
                     args=(target, interval_minutes * 60, buffer), daemon=True).start()


def stop_auto_queue() -> None:
    _auto_queue_stop.set()


def auto_queue_status() -> dict:
    """{'enabled', 'target', 'buffer', 'interval_minutes', 'running', 'last_run',
    'last_result'} — 'enabled' is False when AUTO_QUEUE_TARGET is off."""
    return {"enabled": False, **_auto_queue}


def refresh_replies() -> dict:
    """Poll every sent-but-unanswered thread for a reply, recording any found.

    Returns {'checked', 'new_replies'}. Raises gmailer.GmailNotConfigured if the
    account isn't connected. A per-thread lookup failure is swallowed so one bad
    thread doesn't abort the sweep.
    """
    gmailer.ensure_authorized()       # fail clearly rather than silently no-op
    worklist = db.sent_awaiting_reply()
    me = gmailer.my_addresses()       # resolve once; reused for every thread
    new_replies = 0
    for item in worklist:
        try:
            reply_ms = gmailer.check_reply(item["thread_id"], me)
        except Exception:
            continue
        if reply_ms:
            db.mark_replied(item["id"], _ms_epoch_to_iso(reply_ms))
            new_replies += 1
    return {"checked": len(worklist), "new_replies": new_replies}
