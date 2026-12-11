from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..config import RenderConfig
from ..utils.subprocessx import CmdResult, run_cmd
from .framing import build_short_video_filter


@dataclass(slots=True)
class RenderCommand:
    cmd: list[str]
    output_path: Path
    mode: str


def _common_audio_args(config: RenderConfig) -> list[str]:
    return [
        "-c:a",
        config.audio_codec,
        "-b:a",
        config.audio_bitrate,
        "-ac",
        "2",
        "-ar",
        str(config.audio_rate),
        "-af",
        "aresample=async=1:first_pts=0",
    ]


def _common_video_args(config: RenderConfig) -> list[str]:
    enc = config.video_encoder
    args = ["-c:v", enc]
    if enc == "libx264":
        args += ["-preset", config.video_preset, "-crf", str(config.video_crf), "-profile:v", "high", "-level", "4.2"]
    elif "nvenc" in enc:
        args += ["-preset", "p5", "-cq", str(config.video_crf), "-b:v", "0"]
    elif "qsv" in enc:
        args += ["-global_quality", str(config.video_crf)]
    elif "amf" in enc:
        args += ["-quality", "balanced"]
    else:
        args += ["-crf", str(config.video_crf)]
    return args


def build_cut_command(
    source: Path,
    output: Path,
    start_sec: float,
    duration_sec: float,
    config: RenderConfig,
    kind: str,  # long|short
    has_audio: bool = True,
) -> RenderCommand:
    if duration_sec <= 0:
        raise ValueError("duration_sec deve ser > 0")

    base = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{start_sec:.3f}",
        "-i",
        str(source),
        "-t",
        f"{duration_sec:.3f}",
        "-map",
        "0:v:0",
    ]
    if has_audio:
        base += ["-map", "0:a:0?"]
    base += ["-sn", "-dn"]

    if config.mode == "fast":
        # fast preview mode (may be keyframe-imprecise)
        cmd = base + ["-c", "copy", "-avoid_negative_ts", "make_zero", "-movflags", "+faststart", str(output)]
        return RenderCommand(cmd=cmd, output_path=output, mode=config.mode)

    # accurate mode
    cmd = base + _common_video_args(config)
    if kind == "short":
        vf = build_short_video_filter(config)
        cmd += ["-vf", vf]
    else:
        # preserve original frame; only normalize pixel format for compatibility
        cmd += ["-vf", "format=yuv420p"]

    if has_audio:
        cmd += _common_audio_args(config)
    else:
        cmd += ["-an"]

    cmd += ["-movflags", "+faststart", str(output)]
    return RenderCommand(cmd=cmd, output_path=output, mode=config.mode)


def run_ffmpeg(cmd: list[str], timeout: int = 3600) -> CmdResult:
    return run_cmd(cmd, timeout=timeout)
