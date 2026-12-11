from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ..utils.subprocessx import run_cmd


@dataclass(slots=True)
class MediaInfo:
    path: Path
    duration_sec: float
    width: int
    height: int
    fps: float
    has_audio: bool


def _parse_fps(value: str) -> float:
    if not value or value == "0/0":
        return 0.0
    if "/" in value:
        a, b = value.split("/", 1)
        try:
            num = float(a)
            den = float(b)
            return (num / den) if den else 0.0
        except ValueError:
            return 0.0
    try:
        return float(value)
    except ValueError:
        return 0.0


def probe_media(path: Path) -> MediaInfo:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-show_entries",
        "stream=codec_type,width,height,avg_frame_rate,r_frame_rate",
        "-of",
        "json",
        str(path),
    ]
    res = run_cmd(cmd, timeout=60)
    if not res.ok:
        raise RuntimeError(f"ffprobe falhou para {path}: {res.output}")
    data = json.loads(res.stdout or "{}")
    fmt = data.get("format", {}) or {}
    duration = float(fmt.get("duration") or 0.0)
    width = 0
    height = 0
    fps = 0.0
    has_audio = False
    for st in data.get("streams", []) or []:
        codec_type = st.get("codec_type")
        if codec_type == "video" and width == 0:
            width = int(st.get("width") or 0)
            height = int(st.get("height") or 0)
            fps = _parse_fps(st.get("avg_frame_rate") or "") or _parse_fps(st.get("r_frame_rate") or "")
        if codec_type == "audio":
            has_audio = True
    return MediaInfo(path=path, duration_sec=duration, width=width, height=height, fps=fps, has_audio=has_audio)
