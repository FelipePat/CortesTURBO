from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..utils.fs import read_json, write_json_atomic


@dataclass
class Manifest:
    path: Path
    data: dict[str, Any]

    @property
    def clips(self) -> dict[str, dict[str, Any]]:
        return self.data.setdefault("clips", {})

    def save(self) -> None:
        write_json_atomic(self.path, self.data)

    def get_clip(self, clip_id: str) -> dict[str, Any]:
        return self.clips.setdefault(clip_id, {})

    def set_clip_status(self, clip_id: str, **fields: Any) -> dict[str, Any]:
        entry = self.get_clip(clip_id)
        entry.update(fields)
        self.save()
        return entry


def load_manifest(path: Path) -> Manifest:
    if path.exists():
        data = read_json(path)
        if not isinstance(data, dict):
            data = {}
        return Manifest(path=path, data=data)
    return Manifest(path=path, data={})


def init_manifest(base: dict[str, Any], existing: Manifest | None = None) -> Manifest:
    if existing and existing.data:
        # merge base keys without destroying clip statuses
        merged = dict(base)
        merged_clips = dict(existing.data.get("clips", {}) or {})
        merged["clips"] = merged_clips
        # preserve created_at
        if existing.data.get("created_at") and not merged.get("created_at"):
            merged["created_at"] = existing.data["created_at"]
        existing.data = merged
        existing.save()
        return existing
    assert existing is not None
    existing.data = base
    existing.data.setdefault("clips", {})
    existing.save()
    return existing
