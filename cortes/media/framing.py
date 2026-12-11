from __future__ import annotations

from ..config import RenderConfig


def clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def build_short_video_filter(config: RenderConfig, source_width: int = 0, source_height: int = 0) -> str:
    """Build a 9:16 filter that preserves aspect ratio by scaling up then cropping.

    The crop position is configurable.
    """
    w = config.short_width
    h = config.short_height
    crop_mode = (config.short_crop or "center").lower()
    if crop_mode not in {"center", "left", "right", "custom"}:
        crop_mode = "center"

    if crop_mode == "left":
        x_expr = "0"
    elif crop_mode == "right":
        x_expr = f"(in_w-{w})"
    elif crop_mode == "custom":
        # clamp in expression via min/max
        crop_x = clamp(config.short_crop_x, 0.0, 1.0)
        x_expr = f"min(max(trunc((in_w-{w})*{crop_x:.4f}),0),in_w-{w})"
    else:
        x_expr = f"(in_w-{w})/2"

    # Same idea for Y (future); default center
    y_expr = f"(in_h-{h})/2"

    filters = [
        f"scale={w}:{h}:force_original_aspect_ratio=increase",
        f"crop={w}:{h}:{x_expr}:{y_expr}",
        "setsar=1",
        f"fps={config.short_fps}",
        "format=yuv420p",
    ]
    return ",".join(filters)
