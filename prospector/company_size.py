"""
Estimate a company's headcount from its research text, for the call list.

Research records have no size field, only prose, and one company often has
several figures (registered staff, a database's band, the parent group). This
scores every figure and keeps the likeliest, preferring labelled, direct
headcount over group totals. It needs no model call, so it costs nothing and
works on new research straight away. The result is an estimate, as the source is.
"""

import json
import re

_NUM = r"\d{1,3}(?:[.,]\d{3})+|\d+"
_STRONG = r"empleados?|trabajador(?:es|as)?|employees?|staff|FTEs?"
_SOFT = r"profesionales|colaboradores|professionals|personas?|people"
_FIGURE = re.compile(
    rf"(?P<lo>{_NUM})(?:\*\*)?(?:\s*(?:-|–|—|a|y|to|and)\s*(?P<hi>{_NUM}))?\s*\+?(?:\*\*)?\s+"
    rf"(?:(?:registered|direct|directos|active)\s+)?(?P<unit>{_STRONG}|{_SOFT})\b",
    re.I,
)
_LABEL = re.compile(r"plantilla|headcount|tama[nñ]o|\bsize\b|empleados\s*:|employees\s*:"
                    r"|equipo|\bteam\b|staff", re.I)
_GROUP = re.compile(r"\bgrupo\b|\bgroup\b|\bred\b|network|consolidad|holding|matriz|parent"
                    r"|a nivel nacional|worldwide|global", re.I)
_GROUP_AFTER = re.compile(r"a nivel|consolidad|de(?:l)? grupo|in the group|group-wide|worldwide|global", re.I)
_NOT_STAFF = re.compile(r"grupos? de|groups? of|hasta \d|up to \d|clientes|clients|plazas|guests"
                        r"|hu[eé]spedes|pasajeros|extranjeros|contrat", re.I)
_ICP_NOTE = re.compile(r"\bICP\b", re.I)  # "below the ICP's 10–500": our target, not their size


def _to_int(text: str) -> int:
    return int(re.sub(r"[.,]", "", text))


def _figures(text: str | None, base: int):
    """Yield (score, group, -position, low, high) for each headcount figure."""
    for line in (text or "").splitlines():
        for m in _FIGURE.finditer(line):
            lo = _to_int(m["lo"])
            hi = _to_int(m["hi"]) if m["hi"] else None
            if lo == 0 or lo > 100_000 or 1900 <= lo <= 2099:  # a year, not a count
                continue
            if hi is not None and hi <= lo:
                continue
            if _ICP_NOTE.search(line[m.end():m.end() + 40]) or _ICP_NOTE.search(line[max(0, m.start() - 40):m.start()]):
                continue
            strong = re.fullmatch(_STRONG, m["unit"], re.I) is not None
            labelled = bool(_LABEL.search(line))
            if not strong and not labelled:  # "8 people" alone could be a tour group
                continue
            # Only a group word right before the figure, or "...a nivel de grupo" right
            # after it, makes it a group total. Elsewhere in the sentence it says nothing.
            near = line[max(0, m.start() - 60):m.start()]
            group = (bool(_GROUP.search(near)) or bool(_GROUP_AFTER.search(line[m.end():m.end() + 30]))) \
                and not re.search(r"direct", line[m.start():m.end() + 12], re.I)
            score = base + (2 if strong else 0) + (3 if labelled else 0)
            score += 2 if re.search(r"direct", line, re.I) else 0
            score -= 3 if group else 0
            score -= 4 if _NOT_STAFF.search(line[max(0, m.start() - 25):m.end() + 25]) else 0
            yield score, group, -m.start(), lo, hi


def _flag_lines(red_flags: str | None) -> str:
    """Red flags are stored as a JSON list. Decode it, or \\u2013 in "2–9" reads as 20139."""
    return "\n".join(str(item) for item in json.loads(red_flags)) if red_flags else ""


def estimate_size(one_line: str | None, summary: str | None, red_flags: str | None) -> str | None:
    """A short label like "27 personas", "10–15 personas" or "800 en el grupo", or None."""
    figures = [*_figures(summary, 0), *_figures(one_line, 2), *_figures(_flag_lines(red_flags), 2)]
    if not figures:
        return None
    _, group, _, lo, hi = max(figures, key=lambda f: (f[0], f[2]))
    # Spanish thousands separator: 1.200, not 1,200.
    count = (f"{lo:,}" if hi is None else f"{lo:,}–{hi:,}").replace(",", ".")
    return f"{count} en el grupo" if group else f"{count} personas"
