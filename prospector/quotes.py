"""Checking that a quote really is in a text, and that a name is mentioned in it."""

import html
import re
import unicodedata

MIN_QUOTE = 15  # shorter "quotes" match almost anything


def plain(text: str) -> str:
    """Lowercase, no accents, only letters and digits separated by single spaces: so
    a quote still matches when the page has other quotes, dashes or spacing."""
    text = unicodedata.normalize("NFKD", html.unescape(text or "")).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.findall(r"[^\W_]+", text))


def quoted_in(quote: str, text: str) -> bool:
    quote = plain(quote)
    return len(quote) >= MIN_QUOTE and quote in plain(text)


def mentions(name: str, text: str) -> bool:
    """Whether a name appears in a text, however it's spaced (Visual Trans, Visualtrans)."""
    words = plain(name).split()
    return bool(words) and re.search(
        r"\b" + r" ?".join(map(re.escape, words)) + r"\b", plain(text)) is not None
