from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Category = Literal["long", "short", "unknown"]
ClipStatus = Literal["pending", "running", "done", "failed", "skipped", "parse_error"]


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


@dataclass(slots=True)
class Clip:
    id: str
    category: Category
    title: str
    start_sec: float
    end_sec: float
    hook: str = ""
    context: str = ""
    notes: str = ""
    source_line: str = ""
    confidence: float = 1.0
    raw_block: str = ""
    status: ClipStatus = "pending"
    error: str = ""
    output_path: str = ""

    @property
    def duration_sec(self) -> float:
        return max(0.0, self.end_sec - self.start_sec)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["duration_sec"] = self.duration_sec
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Clip":
        return cls(
            id=_clean_text(data.get("id")),
            category=data.get("category", "unknown"),
            title=_clean_text(data.get("title")) or "Sem título",
            start_sec=float(data.get("start_sec", 0.0)),
            end_sec=float(data.get("end_sec", 0.0)),
            hook=_clean_text(data.get("hook")),
            context=_clean_text(data.get("context")),
            notes=_clean_text(data.get("notes")),
            source_line=_clean_text(data.get("source_line")),
            confidence=float(data.get("confidence", 1.0)),
            raw_block=_clean_text(data.get("raw_block")),
            status=data.get("status", "pending"),
            error=_clean_text(data.get("error")),
            output_path=_clean_text(data.get("output_path")),
        )


@dataclass(slots=True)
class VideoJob:
    url: str
    gemini_path: str = ""
    gemini_text: str = ""
    source_file: str = ""
    only: Literal["all", "long", "short"] = "all"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RenderResult:
    clip_id: str
    status: ClipStatus
    output_path: str = ""
    command: list[str] = field(default_factory=list)
    error: str = ""
    elapsed_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
