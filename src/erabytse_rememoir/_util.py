"""Small helpers: text normalisation, dates, FTS query building."""

from __future__ import annotations

import calendar
import re
import unicodedata
from collections.abc import Iterable
from datetime import date, datetime, timezone

DateLike = str | date | datetime | None

_WORD = re.compile(r"\w+", re.UNICODE)

# Minimal FR/EN/DE stop-words: they would make OR-queries match everything.
STOPWORDS = frozenset(
    ["a", "au", "aux", "avec", "ce", "ces", "cet", "cette", "dans", "de", "des", "du", "elle", "en", "est", "et", "eu", "il", "ils", "je", "la", "le", "les", "leur", "lui", "ma", "mais", "me", "mes", "moi", "mon", "ne", "nos", "notre", "nous", "on", "ou", "par", "pas", "pour", "qu", "que", "qui", "sa", "se", "ses", "son", "sur", "ta", "te", "tes", "toi", "ton", "tu", "un", "une", "vos", "votre", "vous", "y", "l", "d", "j", "m", "n", "s", "t", "c", "qu", "est-ce", "quoi", "quel", "quelle", "quels", "quelles", "combien", "comment", "montre", "montrer", "moi", "affiche", "afficher", "trouve", "trouver", "cherche", "chercher", "donne", "the", "of", "and", "or", "to", "in", "on", "for", "with", "is", "are", "was", "were", "be", "an", "at", "by", "from", "this", "that", "it", "my", "me", "show", "find", "der", "die", "das", "und", "oder", "ist", "ein", "eine", "zu", "im", "mit", "von", "den", "dem"]
)


def norm_key(text: str) -> str:
    """Lowercase + strip accents: 'Léo' -> 'leo'. Used for tags and people."""
    decomposed = unicodedata.normalize("NFKD", text.strip().lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()  # noqa: DTZ005 - naive local time by design


def _parse(value: DateLike) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime(value.year, value.month, value.day)  # noqa: DTZ001 - naive local time by design
    else:
        s = str(value).strip().replace("Z", "+00:00")
        if re.fullmatch(r"\d{4}", s):
            s += "-01-01"
        elif re.fullmatch(r"\d{4}-\d{2}", s):
            s += "-01"
        try:
            dt = datetime.fromisoformat(s)
        except ValueError as exc:
            raise ValueError(f"Invalid date {value!r}: use ISO 8601 (YYYY, YYYY-MM, YYYY-MM-DD...)") from exc
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.replace(microsecond=0)


def to_iso(value: DateLike) -> str | None:
    dt = _parse(value)
    return dt.isoformat() if dt else None


def period_start(value: DateLike) -> str | None:
    return to_iso(value)


def period_end(value: DateLike) -> str | None:
    """Inclusive end of a period: '2016' -> 2016-12-31T23:59:59, '2016-02' -> 2016-02-29T23:59:59."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        s = value.strip()
        if re.fullmatch(r"\d{4}", s):
            return f"{s}-12-31T23:59:59"
        if re.fullmatch(r"\d{4}-\d{2}", s):
            y, m = int(s[:4]), int(s[5:7])
            return f"{s}-{calendar.monthrange(y, m)[1]:02d}T23:59:59"
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            return f"{s}T23:59:59"
    if isinstance(value, date) and not isinstance(value, datetime):
        return f"{value.isoformat()}T23:59:59"
    return to_iso(value)


def clean_labels(values: Iterable[str] | None) -> list[str]:
    """Deduplicate labels (case/accent-insensitive) while keeping the first spelling."""
    seen, out = set(), []
    for v in values or []:
        v = str(v).strip()
        if v and norm_key(v) not in seen:
            seen.add(norm_key(v))
            out.append(v)
    return out


def _light_stem(token: str) -> str:
    # 'photos' -> 'photo', 'factures' -> 'facture'; prefix search does the rest.
    if len(token) > 4 and token[-1] in "sx":
        return token[:-1]
    return token


def fts_query(text: str) -> str | None:
    """Turn free text into a safe FTS5 OR-query of quoted prefix terms (no injection)."""
    terms = []
    for tok in _WORD.findall(norm_key(text)):
        if len(tok) < 2 or tok in STOPWORDS:
            continue
        tok = _light_stem(tok).replace('"', "")
        if tok and f'"{tok}"*' not in terms:
            terms.append(f'"{tok}"*')
    return " OR ".join(terms) if terms else None
