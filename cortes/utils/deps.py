from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass

from .subprocessx import run_cmd


@dataclass(slots=True)
class DepStatus:
    name: str
    path: str | None
    version: str
    ok: bool
    error: str = ""


def _version_line(text: str) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line
    return ""


def check_binary(name: str, version_args: list[str] | None = None) -> DepStatus:
    path = shutil.which(name)
    if not path:
        return DepStatus(name=name, path=None, version="", ok=False, error=f"{name} não encontrado no PATH")
    args = [name] + (version_args or ["-version"])
    try:
        res = run_cmd(args, timeout=30)
    except Exception as e:  # noqa: BLE001
        return DepStatus(name=name, path=path, version="", ok=False, error=str(e))
    text = res.stdout or res.stderr
    version = _version_line(text)
    if res.returncode != 0:
        return DepStatus(name=name, path=path, version=version, ok=False, error=(res.output or f"falha ao executar {name}"))
    return DepStatus(name=name, path=path, version=version, ok=True)


def check_yt_dlp() -> DepStatus:
    # Prefer binary on PATH; fallback to python -m yt_dlp.
    path = shutil.which("yt-dlp")
    if path:
        try:
            res = run_cmd(["yt-dlp", "--version"], timeout=30)
        except Exception as e:  # noqa: BLE001
            return DepStatus(name="yt-dlp", path=path, version="", ok=False, error=str(e))
        version = _version_line(res.stdout or res.stderr)
        return DepStatus(name="yt-dlp", path=path, version=version, ok=res.returncode == 0, error="" if res.returncode == 0 else res.output)
    # fallback
    try:
        res = run_cmd([sys.executable, "-m", "yt_dlp", "--version"], timeout=30)
    except Exception as e:  # noqa: BLE001
        return DepStatus(name="yt-dlp", path=None, version="", ok=False, error=str(e))
    if res.returncode == 0:
        version = _version_line(res.stdout or res.stderr)
        return DepStatus(name="yt-dlp", path=f"{sys.executable} -m yt_dlp", version=version, ok=True)
    return DepStatus(name="yt-dlp", path=None, version="", ok=False, error="yt-dlp não encontrado no PATH nem como módulo Python (yt_dlp)")


def check_all() -> list[DepStatus]:
    return [
        check_binary("ffmpeg", ["-version"]),
        check_binary("ffprobe", ["-version"]),
        check_yt_dlp(),
    ]


def missing_required(statuses: list[DepStatus]) -> list[DepStatus]:
    return [s for s in statuses if not s.ok]
