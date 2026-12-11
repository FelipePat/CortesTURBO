from __future__ import annotations

import re
from dataclasses import dataclass


_TIME_PART = r"(?:(?P<h>\d{1,2}):)?(?P<m>\d{1,2}):(?P<s>\d{2})(?:[.,](?P<ms>\d{1,3}))?"
_TIME_PART_UNNAMED = r"(?:(?:\d{1,2}):)?\d{1,2}:\d{2}(?:[.,]\d{1,3})?"
TIME_RE = re.compile(_TIME_PART)
RANGE_RE = re.compile(
    rf"(?P<start>{_TIME_PART_UNNAMED})\s*(?:-|–|—|até|ate|to|a)\s*(?P<end>{_TIME_PART_UNNAMED})",
    re.IGNORECASE,
)


@dataclass(slots=True)
class TimeRange:
    start_sec: float
    end_sec: float
    raw: str


def parse_timestamp(value: str) -> float:
    m = TIME_RE.fullmatch((value or "").strip())
    if not m:
        raise ValueError(f"Timestamp inválido: {value!r}")
    h = int(m.group("h") or 0)
    mi = int(m.group("m") or 0)
    s = int(m.group("s") or 0)
    ms_raw = m.group("ms")
    ms = int((ms_raw or "0").ljust(3, "0")) if ms_raw is not None else 0
    if s > 59:
        raise ValueError(f"Timestamp inválido (segundos): {value!r}")
    if m.group("h") is not None and mi > 59:
        raise ValueError(f"Timestamp inválido (minutos): {value!r}")
    # When hours are omitted, mi can be > 59 (ex.: 90:30). That's accepted.
    return h * 3600 + mi * 60 + s + (ms / 1000.0)


def find_first_range(text: str) -> TimeRange | None:
    m = RANGE_RE.search(text or "")
    if not m:
        return None
    start = parse_timestamp(m.group("start"))
    end = parse_timestamp(m.group("end"))
    return TimeRange(start_sec=start, end_sec=end, raw=m.group(0))


def find_all_ranges(text: str) -> list[TimeRange]:
    out: list[TimeRange] = []
    for m in RANGE_RE.finditer(text or ""):
        try:
            out.append(TimeRange(parse_timestamp(m.group("start")), parse_timestamp(m.group("end")), m.group(0)))
        except ValueError:
            continue
    return out


def format_ts(seconds: float) -> str:
    total_ms = int(round(max(0.0, seconds) * 1000))
    s, ms = divmod(total_ms, 1000)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h > 0:
        base = f"{h:02d}:{m:02d}:{sec:02d}"
    else:
        base = f"{m:02d}:{sec:02d}"
    if ms:
        return f"{base}.{ms:03d}".rstrip("0").rstrip(".")
    return base
