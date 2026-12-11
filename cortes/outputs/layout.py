from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..utils.fs import ensure_dir, slugify


@dataclass(slots=True)
class VideoLayout:
    root: Path

    @property
    def source_dir(self) -> Path:
        return self.root / "source"

    @property
    def input_dir(self) -> Path:
        return self.root / "input"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def long_dir(self) -> Path:
        return self.root / "long"

    @property
    def shorts_dir(self) -> Path:
        return self.root / "shorts"

    @property
    def exports_dir(self) -> Path:
        return self.root / "exports"

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    @property
    def parsed_path(self) -> Path:
        return self.input_dir / "parsed_clips.json"

    @property
    def gemini_raw_path(self) -> Path:
        return self.input_dir / "gemini_raw.txt"

    def ensure(self) -> "VideoLayout":
        for p in [self.root, self.source_dir, self.input_dir, self.logs_dir, self.long_dir, self.shorts_dir, self.exports_dir]:
            ensure_dir(p)
        return self

    def clip_dir(self, category: str, index: int, title: str) -> Path:
        base = self.longs_dir if category == "long" else self.shorts_dir
        name = f"{index:03d}_{slugify(title, max_len=60)}"
        return base / name

    @property
    def longs_dir(self) -> Path:
        # alias for clarity
        return self.long_dir


def make_video_root(output_base: Path, video_id: str, title: str) -> Path:
    safe_title = slugify(title or video_id, max_len=50, default=video_id or "video")
    safe_id = slugify(video_id or "video", max_len=40, default="video")
    return output_base / f"{safe_id}_{safe_title}"
