from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..models import Clip
from ..utils.fs import ensure_dir, write_json_atomic, write_text_atomic
from ..parsing.timeparse import format_ts


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def clip_metadata_dict(
    *,
    clip: Clip,
    url: str,
    video_id: str,
    source_title: str,
    channel: str,
    margin_before: float,
    margin_after: float,
    padded_start: float,
    padded_end: float,
    render_mode: str,
    resolution: str,
    crop: str,
    encoder: str,
    ffmpeg_cmd: list[str],
    output_file: str,
    thumbnail: dict[str, Any] | None = None,
    shorts_v1: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data = {
        "video_url": url,
        "video_id": video_id,
        "source_title": source_title,
        "channel": channel,
        "clip_id": clip.id,
        "category": clip.category,
        "title": clip.title,
        "hook": clip.hook,
        "context": clip.context,
        "notes": clip.notes,
        "start": format_ts(clip.start_sec),
        "end": format_ts(clip.end_sec),
        "start_sec": round(clip.start_sec, 3),
        "end_sec": round(clip.end_sec, 3),
        "duration_sec": round(clip.duration_sec, 3),
        "margin_before_sec": margin_before,
        "margin_after_sec": margin_after,
        "padded_start": format_ts(padded_start),
        "padded_end": format_ts(padded_end),
        "padded_start_sec": round(padded_start, 3),
        "padded_end_sec": round(padded_end, 3),
        "render": {
            "mode": render_mode,
            "resolution": resolution,
            "crop": crop,
            "encoder": encoder,
            "ffmpeg_cmd": ffmpeg_cmd,
        },
        "output_file": output_file,
        "status": clip.status,
        "error": clip.error,
        "thumbnail": thumbnail or {},
        "shorts_v1": shorts_v1 or {},
        "created_at": now_iso(),
    }
    return data


def write_clip_metadata(clip_dir: Path, meta: dict[str, Any]) -> None:
    ensure_dir(clip_dir)
    write_json_atomic(clip_dir / "metadata.json", meta)
    lines = [
        f"Título: {meta.get('title', '')}",
        f"Categoria: {meta.get('category', '')}",
        f"Hook: {meta.get('hook', '')}",
        f"Contexto: {meta.get('context', '')}",
        f"Minutagem original: {meta.get('start')} - {meta.get('end')} ({meta.get('duration_sec')}s)",
        f"Minutagem com margem: {meta.get('padded_start')} - {meta.get('padded_end')}",
        f"Fonte: {meta.get('video_url', '')}",
        f"Arquivo: {meta.get('output_file', '')}",
        f"Status: {meta.get('status', '')}",
    ]
    thumb = meta.get("thumbnail") or {}
    if thumb:
        if thumb.get("thumb_path"):
            lines.append(f"Thumbnail: {thumb.get('thumb_path')}")
        if thumb.get("prompt_path"):
            lines.append(f"Prompt thumbnail: {thumb.get('prompt_path')}")
        if thumb.get("selected_time_sec") is not None:
            lines.append(f"Thumbnail frame (s): {thumb.get('selected_time_sec')}")
    if meta.get("error"):
        lines.append(f"Erro: {meta['error']}")
    write_text_atomic(clip_dir / "metadata.txt", "\n".join(lines) + "\n")


def write_summary_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    ensure_dir(path.parent)
    fieldnames = [
        "clip_id",
        "category",
        "status",
        "title",
        "start",
        "end",
        "duration_sec",
        "output_file",
        "thumb_path",
        "thumb_prompt_path",
        "error",
    ]
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow(row)
    tmp.replace(path)
