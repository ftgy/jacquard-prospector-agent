"""
A company's phone number, read from its own website.

The number on a company's own site is the one it publishes for calls, so it is
kept for good and marked confirmed. Google Maps also gives a number, but Google's
terms allow keeping it for 30 days only: that one is never stored here, the call
list shows it while the company's signals are fresh (see calls.niche_detail).
"""

import re
from collections import Counter

from . import db

# A Spanish number: optional +34 / 0034, then nine digits starting 6–9, in groups.
NUMBER = re.compile(r"(?<![\d+])(?:(?:\+|00)\s?34[\s.\-]?)?(?:\(?\d\)?[\s.\-]?){9}(?!\d)")
FAX = re.compile(r"fax", re.I)


def _digits(raw: str) -> str | None:
    d = re.sub(r"\D", "", raw)
    if d.startswith("0034"):
        d = d[4:]
    elif d.startswith("34") and len(d) == 11:
        d = d[2:]
    return d if len(d) == 9 and d[0] in "6789" else None


def _pretty(d: str) -> str:
    if d[:2] in ("91", "93"):                     # Madrid and Barcelona: two-digit prefix
        return f"{d[:2]} {d[2:5]} {d[5:7]} {d[7:]}"
    return f"{d[:3]} {d[3:5]} {d[5:7]} {d[7:]}" if d[0] in "89" else f"{d[:3]} {d[3:6]} {d[6:]}"


def from_pages(pages: list[dict]) -> str | None:
    """The office number on these pages: a landline before a mobile, then the one
    repeated most, skipping numbers labelled as fax."""
    seen = Counter()
    for p in pages:
        text = p.get("text") or ""
        for m in NUMBER.finditer(text):
            d = _digits(m.group())
            if d and not FAX.search(text[max(0, m.start() - 20):m.start()]):
                seen[d] += 1
    if not seen:
        return None
    best = max(seen, key=lambda d: (d[0] in "89", seen[d]))
    return _pretty(best)


def has_phone(prospect_id: int) -> bool:
    with db._connect() as conn:
        row = conn.execute("SELECT contact_phone FROM prospects WHERE id=?", (prospect_id,)).fetchone()
    return bool(row and row["contact_phone"])


def store(prospect_id: int, phone: str) -> bool:
    """Keep the number unless the company already has one. True if kept."""
    with db._connect() as conn:
        return conn.execute("UPDATE prospects SET contact_phone=?, phone_status='confirmed' "
                     "WHERE id=? AND (contact_phone IS NULL OR contact_phone='')",
                     (phone, prospect_id)).rowcount > 0


def find(ids: list[int], log=print) -> dict:
    """Read the website of each company without a phone and keep the number found."""
    from .signals import web_pages
    found = missing = 0
    for pid in ids:
        p = db.get_prospect(pid)
        if not p or has_phone(pid):
            continue
        domain = db.company_site(pid)
        phone = from_pages(web_pages(domain)) if domain else None
        if phone:
            store(pid, phone)
            found += 1
            log(f"{p['company']}: {phone}")
        else:
            missing += 1
            log(f"{p['company']}: sin teléfono en su web")
    log(f"Teléfonos encontrados: {found}, sin teléfono: {missing}. Gasto: 0 $")
    return {"found": found, "missing": missing}
