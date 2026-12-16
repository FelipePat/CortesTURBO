from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

from ..config import RenderConfig
from ..utils.fs import ensure_dir, write_text_atomic
from ..utils.subprocessx import run_cmd


@dataclass(slots=True)
class WordTS:
    start: float
    end: float
    text: str


def _sec_to_ass_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _pick_whisper_model(config: RenderConfig) -> tuple[str, str, str]:
    model = config.subs_model
    device = config.subs_device
    compute = config.subs_compute_type

    if model == "auto":
        model = "small"
    if device == "auto":
        device = "cpu"
        try:
            import ctranslate2  # type: ignore
            if "cuda" in (ctranslate2.get_supported_compute_types("cuda") or []):
                device = "cuda"
        except Exception:
            device = "cpu"
    if compute == "auto":
        compute = "float16" if device == "cuda" else "int8"
    return model, device, compute


def _patch_faster_whisper_av_compat() -> None:
    """Compatibilidade: faster-whisper 1.2.x passa metadata_errors para av.open(),
    mas algumas versões do PyAV não aceitam esse argumento."""
    try:
        import av  # type: ignore
        import faster_whisper.audio as fa  # type: ignore
        import faster_whisper.transcribe as ft  # type: ignore
    except Exception:
        return

    # Se já está ok, não faz nada
    try:
        # apenas teste de assinatura por chamada indireta; evitamos introspecção builtin
        pass
    except Exception:
        pass

    def decode_audio_compat(input_file, sampling_rate: int = 16000, split_stereo: bool = False):
        import io
        import gc
        import numpy as np  # type: ignore

        resampler = av.audio.resampler.AudioResampler(
            format="s16",
            layout="mono" if not split_stereo else "stereo",
            rate=sampling_rate,
        )
        raw_buffer = io.BytesIO()
        dtype = None

        try:
            container = av.open(input_file, mode="r", metadata_errors="ignore")
        except TypeError:
            container = av.open(input_file, mode="r")

        with container:
            frames = container.decode(audio=0)
            frames = fa._ignore_invalid_frames(frames)
            frames = fa._group_frames(frames, 500000)
            frames = fa._resample_frames(frames, resampler)
            for frame in frames:
                array = frame.to_ndarray()
                dtype = array.dtype
                raw_buffer.write(array)

        del resampler
        gc.collect()

        audio = np.frombuffer(raw_buffer.getbuffer(), dtype=dtype)
        audio = audio.astype(np.float32) / 32768.0
        if split_stereo:
            left_channel = audio[0::2]
            right_channel = audio[1::2]
            return left_channel, right_channel
        return audio

    # Aplica patch apenas se a implementação atual falhar nesse padrão
    fa.decode_audio = decode_audio_compat
    ft.decode_audio = decode_audio_compat


def transcribe_words(audio_or_video_path: Path, config: RenderConfig) -> list[WordTS]:
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(
            "faster-whisper não está instalado. Instale com: pip install faster-whisper"
        ) from e

    _patch_faster_whisper_av_compat()

    model_name, device, compute = _pick_whisper_model(config)
    last_err: Exception | None = None

    # Try a few safe configurations (model download may happen on first run).
    attempts = [
        {"word_timestamps": True, "vad_filter": True, "beam_size": 5},
        {"word_timestamps": True, "vad_filter": False, "beam_size": 5},
        {"word_timestamps": False, "vad_filter": False, "beam_size": 5},
    ]

    model = WhisperModel(model_name, device=device, compute_type=compute)
    for opts in attempts:
        try:
            segments, _info = model.transcribe(str(audio_or_video_path), **opts)
            # materialize generator safely
            seg_list = list(segments)
            words: list[WordTS] = []
            for seg in seg_list:
                seg_words = list(getattr(seg, "words", None) or [])
                if seg_words:
                    for w in seg_words:
                        text = (w.word or "").strip()
                        if not text:
                            continue
                        start = float(w.start or seg.start or 0.0)
                        end = float(w.end or start)
                        if end < start:
                            end = start
                        words.append(WordTS(start=start, end=end, text=text))
                else:
                    # Fallback from segment text (no word timestamps)
                    text = str(getattr(seg, "text", "") or "").strip()
                    if not text:
                        continue
                    start = float(getattr(seg, "start", 0.0) or 0.0)
                    end = float(getattr(seg, "end", start) or start)
                    if end <= start:
                        end = start + 0.5
                    tokens = [tok for tok in text.split() if tok.strip()]
                    if not tokens:
                        continue
                    step = max(0.08, (end - start) / max(1, len(tokens)))
                    cur = start
                    for tok in tokens:
                        nxt = min(end, cur + step)
                        if nxt <= cur:
                            nxt = min(end, cur + 0.08)
                        words.append(WordTS(start=cur, end=nxt, text=tok.strip()))
                        cur = nxt
            if words:
                return words
            last_err = RuntimeError("transcrição não retornou palavras")
        except Exception as e:  # noqa: BLE001
            last_err = e
            continue

    if last_err:
        raise RuntimeError(f"falha ao transcrever áudio: {last_err}") from last_err
    return []


def _group_words(words: list[WordTS], words_per_line: int, max_lines: int) -> list[list[WordTS]]:
    groups: list[list[WordTS]] = []
    if not words:
        return groups
    n = max(1, min(6, words_per_line))
    cur: list[WordTS] = []
    for w in words:
        cur.append(w)
        # break on punctuation or size
        if len(cur) >= n or w.text.endswith((".", "!", "?", ",", ":")):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)

    # merge into max_lines blocks by making display events (each event = 1-2 lines)
    # We'll keep groups as line-events; renderer will show sequentially.
    return groups


def _subs_style(config: RenderConfig) -> dict[str, int | str]:
    preset = str(getattr(config, "subs_preset", "clean") or "clean").lower().strip()
    # Professional defaults for 1080x1920 shorts: readable, small footprint, safe bottom margin.
    style = {
        "font": config.subs_font or "Arial Black",
        "size": int(config.subs_font_size or 74),
        "margin_v": int(config.subs_margin_v or 320),
        "margin_lr": 90,
        "outline": 4,
        "shadow": 1,
        "words_per_line": int(config.subs_words_per_line or 3),
        "max_lines": int(config.subs_max_lines or 2),
        "primary": "&H00FFFFFF",
        "secondary": "&H0000FFFF",  # yellow highlight
        "outline_colour": "&H00000000",
        "back_colour": "&H80000000",
    }
    if preset == "minimal":
        style.update({"size": max(58, int(style["size"]) - 8), "outline": 3, "shadow": 0, "margin_v": int(style["margin_v"]) + 20, "words_per_line": 3})
    elif preset == "karaoke":
        style.update({"size": int(style["size"]) + 2, "outline": 4, "shadow": 1, "secondary": "&H0000FFFF", "words_per_line": min(4, int(style["words_per_line"]))})
    else:  # clean
        style.update({"secondary": "&H0000FFFF"})
    # Clamp for safety
    style["size"] = max(48, min(96, int(style["size"])))
    style["margin_v"] = max(120, min(700, int(style["margin_v"])))
    style["words_per_line"] = max(1, min(6, int(style["words_per_line"])))
    style["max_lines"] = max(1, min(2, int(style["max_lines"])))
    return style


def build_ass_karaoke(words: list[WordTS], config: RenderConfig, play_res: tuple[int, int] = (1080, 1920)) -> str:
    w_res, h_res = play_res
    st = _subs_style(config)
    font = str(st["font"])
    size = int(st["size"])
    margin_v = int(st["margin_v"])
    margin_lr = int(st["margin_lr"])
    groups = _group_words(words, int(st["words_per_line"]), int(st["max_lines"]))

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w_res}
PlayResY: {h_res}
ScaledBorderAndShadow: yes
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{size},{st['primary']},{st['secondary']},{st['outline_colour']},{st['back_colour']},-1,0,0,0,100,100,0,0,1,{st['outline']},{st['shadow']},2,{margin_lr},{margin_lr},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    events: list[str] = []
    for grp in groups:
        if not grp:
            continue
        start = max(0.0, grp[0].start)
        end = max(start + 0.2, grp[-1].end)
        parts: list[str] = []
        for w in grp:
            dur_cs = max(1, int(round((max(0.05, w.end - w.start)) * 100)))
            token = w.text.strip().replace("{", "(").replace("}", ")").replace("\\", "/")
            if getattr(config, "subs_karaoke", True):
                parts.append(f"{{\\kf{dur_cs}}}{token}")
            else:
                parts.append(token)
        text = " ".join(parts).strip()
        if not text:
            continue
        line = f"Dialogue: 0,{_sec_to_ass_time(start)},{_sec_to_ass_time(end)},Default,,0,0,0,,{text}"
        events.append(line)

    return header + "\n".join(events) + ("\n" if events else "")


def ass_path_for_clip(clip_dir: Path) -> Path:
    return clip_dir / "captions.ass"


def words_cache_path_for_clip(clip_dir: Path) -> Path:
    return clip_dir / "subs_words.json"


def generate_subtitles_for_clip(clip_video_path: Path, clip_dir: Path, config: RenderConfig) -> dict[str, Any]:
    ensure_dir(clip_dir)
    cache = words_cache_path_for_clip(clip_dir)
    if cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            words = [WordTS(**w) for w in data.get("words", [])]
        except Exception:
            words = []
    else:
        words = transcribe_words(clip_video_path, config)
        cache.write_text(json.dumps({"words": [asdict(w) for w in words]}, ensure_ascii=False, indent=2), encoding="utf-8")

    ass = build_ass_karaoke(words, config, play_res=(1080, 1920))
    out = ass_path_for_clip(clip_dir)
    write_text_atomic(out, ass)
    return {"ok": True, "ass_path": str(out), "words_count": len(words), "cache_path": str(cache)}


def ffmpeg_escape_filter_path(path: Path) -> str:
    # Escape for ffmpeg filter argument on Windows: backslashes and colon.
    s = str(path.resolve())
    s = s.replace("\\", "/")
    s = s.replace(":", "\\:")
    s = s.replace("'", "\\'")
    return s
