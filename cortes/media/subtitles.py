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


def transcribe_words(audio_or_video_path: Path, config: RenderConfig) -> list[WordTS]:
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(
            "faster-whisper não está instalado. Instale com: pip install faster-whisper"
        ) from e

    model_name, device, compute = _pick_whisper_model(config)
    model = WhisperModel(model_name, device=device, compute_type=compute)
    segments, _info = model.transcribe(
        str(audio_or_video_path),
        word_timestamps=True,
        vad_filter=True,
        beam_size=5,
    )

    words: list[WordTS] = []
    for seg in segments:
        for w in (seg.words or []):
            text = (w.word or "").strip()
            if not text:
                continue
            start = float(w.start or 0.0)
            end = float(w.end or start)
            if end < start:
                end = start
            words.append(WordTS(start=start, end=end, text=text))
    return words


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


def build_ass_karaoke(words: list[WordTS], config: RenderConfig, play_res: tuple[int, int] = (1080, 1920)) -> str:
    w_res, h_res = play_res
    font = config.subs_font
    size = config.subs_font_size
    margin_v = config.subs_margin_v
    groups = _group_words(words, config.subs_words_per_line, config.subs_max_lines)

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w_res}
PlayResY: {h_res}
ScaledBorderAndShadow: yes
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{size},&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,1.5,2,60,60,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    events: list[str] = []
    for grp in groups:
        if not grp:
            continue
        start = max(0.0, grp[0].start)
        end = max(start + 0.2, grp[-1].end)
        # Karaoke tags: {\kXX} duration in centiseconds per word
        parts: list[str] = []
        prev_end = start
        for i, w in enumerate(grp):
            # small gap handling
            gap = max(0.0, w.start - prev_end)
            if gap > 0.05 and i == 0:
                # shift start by using leading empty timing not necessary; keep simple
                pass
            dur_cs = max(1, int(round((max(0.05, w.end - w.start)) * 100)))
            token = w.text.strip().replace("{", "(").replace("}", ")")
            # highlight current word color via override: yellow secondary with \kf
            parts.append(f"{{\\kf{dur_cs}}}{token}")
            prev_end = w.end
        text = " ".join(parts)
        # center-bottom, with subtle boxless style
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
