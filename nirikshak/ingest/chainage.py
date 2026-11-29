"""Chainage normalisation.

Indian highway DPRs are inconsistent about chainage notation. The same bundle
uses at least four forms:

    116+670        kilometre + metre   -> 116 670 m
    118/745        kilometre / metre   -> 118 745 m
    Km 172.900     decimal kilometre   -> 172 900 m
    172.900 km     decimal kilometre   -> 172 900 m

Everything downstream compares integers in metres. Parsing is deliberately
conservative: the ``+``/``/`` form is unambiguous, so it is always accepted.
The bare-decimal form is ambiguous with widths, spans and quantities, so it is
only accepted when the caller says the column is a chainage column.
"""

from __future__ import annotations

import re
from typing import Optional, Iterable

# 116+670, 116 / 670, 116/670, 0+000
_KM_METRE = re.compile(r"(?<![\d.])(\d{1,3})\s*[+/]\s*(\d{1,3})(?![\d.])")

# "Km 172.900", "km. 172.9", "CH 12.345", "Ch. 5.250"
_DECIMAL_KM = re.compile(
    r"(?:\b(?:km|ch|chainage)\b\.?\s*)(\d{1,3}\.\d{1,3})\b", re.IGNORECASE
)

# bare decimal, only used when the column is known to be chainage
_BARE_DECIMAL = re.compile(r"(?<![\d.])(\d{1,3}\.\d{1,3})(?![\d.])")

# A printed range: "124+000 to 124+850", "124+000-124+850"
_RANGE = re.compile(
    r"(\d{1,3}\s*[+/]\s*\d{1,3})\s*(?:to|TO|To|-|–|—|and)\s*(\d{1,3}\s*[+/]\s*\d{1,3})"
)


def parse_chainage(text: str, allow_bare_decimal: bool = False) -> Optional[int]:
    """Return chainage in metres, or None.

    >>> parse_chainage("116+670")
    116670
    >>> parse_chainage("118/745")
    118745
    >>> parse_chainage("Km 172.900")
    172900
    >>> parse_chainage("5.50")            # a width, not a chainage
    """
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None

    m = _KM_METRE.search(s)
    if m:
        km = int(m.group(1))
        mtr = int(m.group(2).ljust(3, "0")[:3])
        if mtr >= 1000:
            return None
        return km * 1000 + mtr

    m = _DECIMAL_KM.search(s)
    if m:
        return _decimal_km_to_m(m.group(1))

    if allow_bare_decimal:
        m = _BARE_DECIMAL.search(s)
        if m:
            return _decimal_km_to_m(m.group(1))

    return None


def _decimal_km_to_m(token: str) -> Optional[int]:
    try:
        v = float(token)
    except ValueError:
        return None
    # highway chainages in this bundle live between 0 and 400 km
    if v < 0 or v > 400:
        return None
    return int(round(v * 1000))


def parse_range(text: str) -> Optional[tuple[int, int]]:
    """Parse a printed chainage range into (start_m, end_m)."""
    if not text:
        return None
    m = _RANGE.search(str(text))
    if not m:
        return None
    a = parse_chainage(m.group(1))
    b = parse_chainage(m.group(2))
    if a is None or b is None:
        return None
    return (a, b)


def parse_all(text: str, allow_bare_decimal: bool = False) -> list[int]:
    """All chainages in a string, in order of appearance."""
    if not text:
        return []
    out: list[int] = []
    for m in _KM_METRE.finditer(str(text)):
        km = int(m.group(1))
        mtr = int(m.group(2).ljust(3, "0")[:3])
        if mtr < 1000:
            out.append(km * 1000 + mtr)
    if out:
        return out
    for m in _DECIMAL_KM.finditer(str(text)):
        v = _decimal_km_to_m(m.group(1))
        if v is not None:
            out.append(v)
    if out:
        return out
    if allow_bare_decimal:
        for m in _BARE_DECIMAL.finditer(str(text)):
            v = _decimal_km_to_m(m.group(1))
            if v is not None:
                out.append(v)
    return out


def fmt(metres: Optional[int]) -> str:
    """Format metres as an Indian chainage string: 116670 -> '116+670'."""
    if metres is None:
        return "—"
    sign = "-" if metres < 0 else ""
    m = abs(int(metres))
    return f"{sign}{m // 1000}+{m % 1000:03d}"


def fmt_km(metres: Optional[int]) -> str:
    """Format metres as kilometres: 116670 -> '116.670 km'."""
    if metres is None:
        return "—"
    return f"{metres / 1000:.3f} km"


def overlap(a: tuple[int, int], b: tuple[int, int]) -> int:
    """Overlap length in metres between two ranges."""
    lo = max(a[0], b[0])
    hi = min(a[1], b[1])
    return max(0, hi - lo)


def contains(extent: tuple[int, int], ch: int) -> bool:
    return extent[0] <= ch <= extent[1]


def nearest(ch: int, candidates: Iterable[int], tol: int = 50) -> Optional[int]:
    """Nearest candidate within tolerance metres."""
    best = None
    best_d = tol + 1
    for c in candidates:
        d = abs(c - ch)
        if d < best_d:
            best, best_d = c, d
    return best
