from __future__ import annotations

import re
from dataclasses import dataclass

from ..models import Category, Clip
from .normalize import clean_line, normalize_text, strip_markdown
from .timeparse import find_all_ranges, find_first_range, format_ts


LONG_HINTS = re.compile(r"\b(cortes?\s+longos?|longos?|horizontal|16\s*:\s*9|long\s*form)\b", re.IGNORECASE)
SHORT_HINTS = re.compile(r"\b(shorts?|curtos?|vertical|9\s*:\s*16|reels?|tiktok)\b", re.IGNORECASE)
TITLE_HINT = re.compile(r"^(t[íi]tulo|title|nome)\s*[:\-]\s*(.+)$", re.IGNORECASE)
HOOK_HINT = re.compile(r"^(gancho|hook)\s*[:\-]\s*(.+)$", re.IGNORECASE)
CONTEXT_HINT = re.compile(r"^(contexto|por\s*qu[eê]|motivo|why)\s*[:\-]\s*(.+)$", re.IGNORECASE)
TIME_LABEL_RE = re.compile(r"^(tempo|minutagem|trecho|timestamp|intervalo)\s*[:\-]\s*(.+)$", re.IGNORECASE)


@dataclass(slots=True)
class ParseReport:
    clips: list[Clip]
    errors: list[dict]
    warnings: list[str]


def _detect_category(line: str, current: Category) -> Category:
    raw = strip_markdown(clean_line(line)).lower()
    if not raw:
        return current
    is_long = bool(LONG_HINTS.search(raw))
    is_short = bool(SHORT_HINTS.search(raw))
    # heading-like lines get priority
    if raw.startswith("#") or raw.endswith(":") or len(raw) <= 60:
        if is_short and not is_long:
            return "short"
        if is_long and not is_short:
            return "long"
    else:
        if is_short and not is_long:
            return "short"
        if is_long and not is_short:
            return "long"
    return current


def _is_noise_line(line: str) -> bool:
    s = strip_markdown(clean_line(line)).strip()
    if not s:
        return True
    if re.fullmatch(r"[-=*_]{3,}", s):
        return True
    return False


def _extract_field(line: str) -> tuple[str, str] | None:
    s = strip_markdown(clean_line(line))
    for key, rx in (("title", TITLE_HINT), ("hook", HOOK_HINT), ("context", CONTEXT_HINT)):
        m = rx.match(s)
        if m:
            return key, m.group(2).strip()
    m = TIME_LABEL_RE.match(s)
    if m:
        return "time", m.group(2).strip()
    return None


def _looks_like_title(line: str) -> bool:
    s = strip_markdown(clean_line(line))
    if not s:
        return False
    if find_first_range(s):
        # may contain title + range; caller decides
        pass
    if _extract_field(s):
        return False
    if len(s) > 180:
        return False
    # avoid pure metadata lines
    if re.match(r"^(https?://|www\.)", s, re.IGNORECASE):
        return False
    return True


def _title_from_line(line: str) -> str:
    s = strip_markdown(clean_line(line))
    # remove range and common separators
    rng = find_first_range(s)
    if rng:
        s = s.replace(rng.raw, " ")
    s = re.sub(r"^\s*[-*•\d.)]+\s*", "", s)
    s = re.sub(r"\b(tempo|minutagem|trecho|timestamp|intervalo)\s*[:\-]\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip(" -:|\t")
    # if still has "Titulo: ..." style remnants
    m = TITLE_HINT.match(s)
    if m:
        s = m.group(2).strip()
    return s.strip()


def _guess_category_for_clip(text: str, current: Category) -> Category:
    if current in ("long", "short"):
        return current
    if re.search(r"\bshorts?|vertical|9\s*:\s*16\b", text, re.IGNORECASE):
        return "short"
    if re.search(r"\blongo|horizontal|16\s*:\s*9\b", text, re.IGNORECASE):
        return "long"
    return "unknown"


def _parse_table(lines: list[str], start_idx: int, current: Category) -> tuple[list[Clip], int]:
    # Very small markdown table parser: header + separator + rows.
    # Returns (clips, next_index)
    header = [c.strip().lower() for c in lines[start_idx].strip().strip("|").split("|")]
    if len(header) < 2:
        return [], start_idx + 1
    has_time = any(re.search(r"tempo|in[ií]cio|inicio|start|fim|end|minut", h) for h in header)
    if not has_time:
        return [], start_idx + 1

    def col_idx(*names: str) -> int | None:
        for i, h in enumerate(header):
            for name in names:
                if name in h:
                    return i
        return None

    idx_title = col_idx("título", "titulo", "title", "nome", "gancho")
    idx_hook = col_idx("hook", "gancho")
    idx_ctx = col_idx("contexto", "por que", "porque", "motivo")
    idx_time = col_idx("tempo", "trecho", "intervalo", "minutagem", "timestamp")
    idx_start = col_idx("início", "inicio", "start")
    idx_end = col_idx("fim", "end")

    clips: list[Clip] = []
    i = start_idx + 2  # skip header + separator
    while i < len(lines):
        line = lines[i].strip()
        if not line.startswith("|"):
            break
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 1 and not cells[0]:
            i += 1
            continue
        row_text = " | ".join(cells)
        rng = None
        if idx_time is not None and idx_time < len(cells):
            rng = find_first_range(cells[idx_time])
        if rng is None and idx_start is not None and idx_end is not None and idx_start < len(cells) and idx_end < len(cells):
            rng = find_first_range(f"{cells[idx_start]} - {cells[idx_end]}")
        if rng is None:
            rng = find_first_range(row_text)
        if rng is None:
            i += 1
            continue
        title = cells[idx_title].strip() if idx_title is not None and idx_title < len(cells) else ""
        title = strip_markdown(title) or _title_from_line(row_text)
        hook = cells[idx_hook].strip() if idx_hook is not None and idx_hook < len(cells) else ""
        ctx = cells[idx_ctx].strip() if idx_ctx is not None and idx_ctx < len(cells) else ""
        cat = _guess_category_for_clip(row_text, current)
        clips.append(
            Clip(
                id="",
                category=cat,
                title=title or f"Clipe {format_ts(rng.start_sec)}",
                start_sec=rng.start_sec,
                end_sec=rng.end_sec,
                hook=strip_markdown(hook),
                context=strip_markdown(ctx),
                source_line=row_text,
                raw_block=line,
                confidence=0.9,
            )
        )
        i += 1
    return clips, i


def parse_gemini_text(text: str) -> ParseReport:
    normalized = normalize_text(text)
    lines = normalized.split("\n")
    clips: list[Clip] = []
    errors: list[dict] = []
    warnings: list[str] = []
    current_category: Category = "unknown"

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue

        # Table detection
        if stripped.startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|?\s*[-: ]+\|[-:| ]+\s*$", lines[i + 1]):
            table_clips, next_i = _parse_table(lines, i, current_category)
            if table_clips:
                for c in table_clips:
                    if c.category == "unknown":
                        c.category = _guess_category_for_clip(c.raw_block, current_category)
                clips.extend(table_clips)
                i = next_i
                continue

        current_category = _detect_category(stripped, current_category)
        rng = find_first_range(stripped)
        if not rng:
            i += 1
            continue

        # Build a block around this range line.
        block_lines = [stripped]
        # Look back for title/hook/context (up to 4 lines) until another range or blank separator.
        lookback = []
        j = i - 1
        saw_blank = False
        while j >= 0 and len(lookback) < 4:
            prev = lines[j].strip()
            if not prev:
                saw_blank = True
                j -= 1
                # A blank line marks a block boundary unless we haven't collected anything
                # and the next non-blank might still be this block's title (title above range).
                if lookback:
                    break
                continue
            if find_first_range(prev):
                break
            if prev.startswith("|"):
                break
            # stop if it's a section heading that changed category
            cat_prev = _detect_category(prev, current_category)
            if cat_prev != current_category and (prev.startswith("#") or prev.endswith(":")):
                break
            # if we crossed a blank line, only accept a title-like line (belongs to this clip), not metadata fields
            if saw_blank and lookback == []:
                fld = _extract_field(clean_line(prev))
                if fld and fld[0] in {"hook", "context", "time"}:
                    break
                # accept possible title above blank line
                lookback.append(prev)
                j -= 1
                break
            lookback.append(prev)
            j -= 1
        lookback.reverse()

        # Look forward for metadata (up to 4 lines).
        lookahead = []
        k = i + 1
        while k < len(lines) and len(lookahead) < 4:
            nxt = lines[k].strip()
            if not nxt:
                if lookahead:
                    break
                k += 1
                continue
            if find_first_range(nxt):
                break
            if nxt.startswith("|"):
                break
            maybe_cat = _detect_category(nxt, current_category)
            if (nxt.startswith("#") or nxt.endswith(":")) and maybe_cat != current_category:
                break
            lookahead.append(nxt)
            k += 1

        block_text_lines = lookback + [stripped] + lookahead
        block_text = "\n".join(block_text_lines)

        title = ""
        hook = ""
        context = ""
        notes_parts: list[str] = []
        for bl in block_text_lines:
            # Also inspect pipe-separated segments (common in Gemini lists)
            segments = [seg.strip() for seg in re.split(r"\s*\|\s*", bl)] if "|" in bl else [bl]
            for seg in segments:
                if not seg:
                    continue
                field = _extract_field(seg)
                if field:
                    key, value = field
                    if key == "title" and not title:
                        title = value
                    elif key == "hook" and not hook:
                        hook = value
                    elif key == "context" and not context:
                        context = value
                    elif key == "time":
                        pass
                    continue
                # non-field segment: maybe title candidate
                if seg == bl and bl == stripped:
                    candidate = _title_from_line(seg)
                    if candidate and not title:
                        if not (LONG_HINTS.search(candidate) or SHORT_HINTS.search(candidate)) or len(candidate) > 30:
                            title = candidate
                    continue
                if seg == bl and bl != stripped and not title and _looks_like_title(seg):
                    candidate = _title_from_line(seg)
                    if candidate and not LONG_HINTS.search(candidate) and not SHORT_HINTS.search(candidate):
                        title = candidate
                        continue
                if seg != bl:
                    # extra segment from same line
                    candidate = _title_from_line(seg)
                    if candidate and not title and _looks_like_title(seg):
                        # only use as title if it doesn't look like metadata noise
                        if not LONG_HINTS.search(candidate) and not SHORT_HINTS.search(candidate):
                            title = candidate
                            continue
                    if candidate and candidate != title:
                        notes_parts.append(candidate)
                    continue
                if _looks_like_title(seg):
                    candidate = _title_from_line(seg)
                    if candidate and candidate != title and candidate != title:
                        notes_parts.append(candidate)

        cat = _guess_category_for_clip(block_text, current_category)
        # if duration strongly suggests short and unknown
        if cat == "unknown":
            dur = rng.end_sec - rng.start_sec
            if 0 < dur <= 75:
                cat = "short"
                warnings.append(f"Clip {format_ts(rng.start_sec)}-{format_ts(rng.end_sec)} sem categoria explícita; inferido como short pela duração.")
            else:
                cat = "long"
                warnings.append(f"Clip {format_ts(rng.start_sec)}-{format_ts(rng.end_sec)} sem categoria explícita; inferido como long.")

        if rng.end_sec <= rng.start_sec:
            errors.append({
                "reason": "intervalo inválido (fim <= início)",
                "line": stripped,
                "range": rng.raw,
            })
            i += 1
            continue

        clip = Clip(
            id="",
            category=cat,
            title=title or f"Clip {format_ts(rng.start_sec)}",
            start_sec=rng.start_sec,
            end_sec=rng.end_sec,
            hook=hook,
            context=context,
            notes=" | ".join(notes_parts[:3]),
            source_line=stripped,
            raw_block=block_text,
            confidence=0.85 if title else 0.65,
        )
        clips.append(clip)
        i += 1

    # Deduplicate identical ranges/categories
    deduped: list[Clip] = []
    seen: set[tuple[str, float, float, str]] = set()
    for c in clips:
        key = (c.category, round(c.start_sec, 3), round(c.end_sec, 3), c.title.lower())
        if key in seen:
            warnings.append(f"Clip duplicado ignorado: {c.category} {format_ts(c.start_sec)}-{format_ts(c.end_sec)} {c.title}")
            continue
        seen.add(key)
        deduped.append(c)

    # assign ids per category
    counters: dict[str, int] = {"long": 0, "short": 0, "unknown": 0}
    for c in deduped:
        counters[c.category] = counters.get(c.category, 0) + 1
        prefix = {"long": "L", "short": "S", "unknown": "U"}[c.category]
        c.id = f"{prefix}{counters[c.category]:03d}"

    if not deduped and not errors:
        errors.append({"reason": "nenhum intervalo de tempo encontrado no texto", "line": "", "range": ""})

    return ParseReport(clips=deduped, errors=errors, warnings=warnings)
