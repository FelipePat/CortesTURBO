from __future__ import annotations

import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from ..utils.subprocessx import CmdResult, run_cmd


@dataclass(slots=True)
class DownloadResult:
    ok: bool
    source_path: Path | None
    info_path: Path | None
    info: dict
    error: str = ""
    command: list[str] | None = None


def _yt_dlp_base_cmd() -> list[str]:
    if shutil.which("yt-dlp"):
        return ["yt-dlp"]
    return [sys.executable, "-m", "yt_dlp"]


def get_video_info(url: str) -> tuple[dict, CmdResult]:
    cmd = _yt_dlp_base_cmd() + ["--dump-single-json", "--no-playlist", url]
    res = run_cmd(cmd, timeout=180)
    if not res.ok:
        return {}, res
    try:
        info = json.loads(res.stdout)
    except json.JSONDecodeError as e:
        # sometimes extra lines; try last json-like line
        info = {}
        for line in reversed(res.stdout.splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    info = json.loads(line)
                    break
                except json.JSONDecodeError:
                    continue
        if not info:
            raise ValueError(f"Falha ao parsear JSON do yt-dlp: {e}") from e
    return info, res


def download_source(url: str, source_dir: Path) -> DownloadResult:
    source_dir.mkdir(parents=True, exist_ok=True)
    out_tpl = str(source_dir / "%(id)s.%(ext)s")
    cmd = _yt_dlp_base_cmd() + [
        "--no-playlist",
        "-f",
        "bv*+ba/best",
        "--merge-output-format",
        "mp4",
        "-o",
        out_tpl,
        "--write-info-json",
        "--write-thumbnail",
        "--no-overwrites",
        "--retries",
        "5",
        "--fragment-retries",
        "5",
        "--print",
        "after_move:filepath",
        url,
    ]
    res = run_cmd(cmd, timeout=3600)
    if not res.ok:
        return DownloadResult(False, None, None, {}, error=res.output or "yt-dlp falhou", command=cmd)

    # Determine output file from printed filepath or by scanning dir
    source_path: Path | None = None
    for line in reversed((res.stdout or "").splitlines()):
        line = line.strip().strip('"')
        if not line:
            continue
        p = Path(line)
        if p.exists() and p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}:
            source_path = p
            break
    if source_path is None:
        candidates = [p for p in source_dir.iterdir() if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}]
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        if candidates:
            source_path = candidates[0]
    if source_path is None:
        return DownloadResult(False, None, None, {}, error="Download concluído mas arquivo de vídeo não localizado.", command=cmd)

    info_path = None
    # yt-dlp may name info json as <id>.info.json
    possible = list(source_dir.glob("*.info.json"))
    if possible:
        possible.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        info_path = possible[0]
    info: dict = {}
    if info_path and info_path.exists():
        try:
            info = json.loads(info_path.read_text(encoding="utf-8"))
        except Exception:
            info = {}
    return DownloadResult(True, source_path, info_path, info, command=cmd)
