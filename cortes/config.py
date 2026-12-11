from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class RenderConfig:
    mode: str = "accurate"  # accurate|fast
    margin_before: float = 1.5
    margin_after: float = 2.5
    video_encoder: str = "libx264"
    video_preset: str = "medium"
    video_crf: int = 18
    audio_codec: str = "aac"
    audio_bitrate: str = "192k"
    audio_rate: int = 48000
    short_width: int = 1080
    short_height: int = 1920
    short_fps: int = 30
    short_crop: str = "center"  # center|left|right|custom
    short_crop_x: float = 0.5  # used when short_crop=custom (0..1)
    short_crop_y: float = 0.5  # reserved for future use
    max_workers: int = 1
    # Thumbnails (local/free)
    thumbnails_enabled: bool = True
    thumb_candidates: int = 3
    thumb_offset_sec: float = 1.0
    thumb_step_sec: float = 2.0
    thumb_min_brightness: float = 25.0
    thumb_min_sharpness: float = 80.0


DEFAULT_RENDER = RenderConfig()

SUPPORTED_MODES = {"accurate", "fast"}
SUPPORTED_CROPS = {"center", "left", "right", "custom"}
LONG_MIN_WARN_SEC = 20
LONG_MAX_WARN_SEC = 20 * 60
SHORT_MIN_WARN_SEC = 10
SHORT_MAX_WARN_SEC = 120
