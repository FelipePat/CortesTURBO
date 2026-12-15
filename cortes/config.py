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
    short_crop: str = "center"  # center|left|right|custom|smart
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
    # v0.1 Shorts - smart crop (active speaker tracking)
    smart_crop_enabled: bool = False
    smart_crop_sample_fps: float = 4.0
    smart_crop_smooth_alpha: float = 0.18
    smart_crop_deadzone_px: int = 40
    smart_crop_max_pan_speed: int = 220
    smart_crop_switch_hysteresis_ms: int = 500
    smart_crop_fallback: str = "center"  # center|last_face
    # v0.1 Shorts - BGM
    bgm_enabled: bool = False
    bgm_dir: str = "assets/musicas"
    bgm_mode: str = "random"  # random|fixed
    bgm_track: str = ""
    bgm_volume_db: float = -20.0
    bgm_duck_threshold: float = 0.02
    bgm_duck_ratio: float = 8.0
    bgm_duck_attack_ms: int = 80
    bgm_duck_release_ms: int = 500
    bgm_fade_in: float = 0.5
    bgm_fade_out: float = 0.8
    # v0.1 Shorts - subtitles (karaoke)
    subs_enabled: bool = False
    subs_model: str = "auto"  # auto|small|medium
    subs_device: str = "auto"  # auto|cpu|cuda
    subs_compute_type: str = "auto"  # auto|int8|float16
    subs_words_per_line: int = 3
    subs_max_lines: int = 2
    subs_margin_v: int = 320
    subs_font: str = "Arial Black"
    subs_font_size: int = 74
    subs_karaoke: bool = True
    subs_preset: str = "clean"  # clean|karaoke|minimal


DEFAULT_RENDER = RenderConfig()

SUPPORTED_MODES = {"accurate", "fast"}
SUPPORTED_CROPS = {"center", "left", "right", "custom"}
LONG_MIN_WARN_SEC = 20
LONG_MAX_WARN_SEC = 20 * 60
SHORT_MIN_WARN_SEC = 10
SHORT_MAX_WARN_SEC = 120
