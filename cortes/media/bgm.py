from __future__ import annotations

import random
from pathlib import Path

from ..config import RenderConfig


AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}


def list_tracks(bgm_dir: Path) -> list[Path]:
    if not bgm_dir.exists():
        return []
    tracks = [p for p in bgm_dir.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS]
    tracks.sort()
    return tracks


def pick_track(config: RenderConfig, seed: str = "") -> Path | None:
    bgm_dir = Path(config.bgm_dir)
    tracks = list_tracks(bgm_dir)
    if not tracks:
        return None
    if config.bgm_mode == "fixed" and config.bgm_track:
        wanted = config.bgm_track.strip().lower()
        for t in tracks:
            if t.name.lower() == wanted or t.stem.lower() == wanted:
                return t
        # allow absolute/relative path
        p = Path(config.bgm_track)
        if p.exists() and p.is_file():
            return p
        return None
    rnd = random.Random(seed or config.bgm_track or None)
    return rnd.choice(tracks)


def build_bgm_audio_filter(config: RenderConfig, total_duration: float, has_voice: bool = True) -> str:
    """Returns an ffmpeg filter_complex snippet for BGM mixing.

    Inputs expected:
      [1:a] = music
      [0:a] = voice/original clip audio (optional)
    Output:
      [aout]
    """
    vol = config.bgm_volume_db
    fade_in = max(0.0, float(config.bgm_fade_in))
    fade_out = max(0.0, float(config.bgm_fade_out))
    fade_out_start = max(0.0, total_duration - fade_out)

    music_chain = (
        f"[1:a]aresample={config.audio_rate},aformat=sample_fmts=fltp:sample_rates={config.audio_rate}:channel_layouts=stereo,"
        f"volume={vol}dB,afade=t=in:st=0:d={fade_in:.3f},afade=t=out:st={fade_out_start:.3f}:d={fade_out:.3f}[bgm]"
    )

    if not has_voice:
        return music_chain + ";[bgm]anull[aout]"

    # Voice passes through; music ducks when voice is present.
    voice_chain = (
        f"[0:a]aresample={config.audio_rate},aformat=sample_fmts=fltp:sample_rates={config.audio_rate}:channel_layouts=stereo,"
        f"volume=1.0[voice]"
    )
    duck = (
        f"[bgm][voice]sidechaincompress=threshold={config.bgm_duck_threshold}:ratio={config.bgm_duck_ratio}:"
        f"attack={config.bgm_duck_attack_ms}:release={config.bgm_duck_release_ms}:makeup=1[ducked]"
    )
    mix = "[voice][ducked]amix=inputs=2:duration=first:dropout_transition=2,alimiter=limit=0.95[aout]"
    return ";".join([music_chain, voice_chain, duck, mix])
