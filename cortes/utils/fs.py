from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any


INVALID_WIN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def slugify(text: str, max_len: int = 60, default: str = "clip") -> str:
    text = (text or "").strip().lower()
    text = re.sub(r"\s+", "-", text)
    text = INVALID_WIN.sub("", text)
    text = re.sub(r"[^a-z0-9\-_.]+", "-", text, flags=re.IGNORECASE)
    text = re.sub(r"-{2,}", "-", text).strip("-._")
    if not text:
        text = default
    return text[:max_len].rstrip("-._") or default


def safe_filename(name: str, max_len: int = 120) -> str:
    name = INVALID_WIN.sub("", (name or "").strip())
    name = re.sub(r"\s+", " ", name).strip()
    if not name:
        name = "arquivo"
    return name[:max_len].rstrip(" .") or "arquivo"


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def write_text_atomic(path: Path, content: str) -> None:
    ensure_dir(path.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        tmp.replace(path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def write_json_atomic(path: Path, data: Any) -> None:
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def read_json(path: Path) -> Any:
    return json.loads(read_text(path))


def file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def has_disk_space(path: Path, min_bytes: int = 500 * 1024 * 1024) -> bool:
    try:
        usage = shutil.disk_usage(str(path))
        return usage.free >= min_bytes
    except OSError:
        return True
