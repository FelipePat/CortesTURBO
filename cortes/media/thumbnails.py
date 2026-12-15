from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

from ..config import RenderConfig
from ..models import Clip
from ..utils.fs import ensure_dir, file_size, write_text_atomic
from ..utils.subprocessx import run_cmd


@dataclass(slots=True)
class FrameCandidate:
    index: int
    time_sec: float
    path: Path
    brightness: float | None = None
    sharpness: float | None = None
    score: float | None = None
    dark: bool = False
    error: str = ""


@dataclass(slots=True)
class ThumbnailResult:
    ok: bool
    thumb_path: str = ""
    prompt_path: str = ""
    selected_time_sec: float = 0.0
    selected_candidate: int = 0
    method: str = ""
    candidates: list[dict[str, Any]] | None = None
    prompt_text: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _candidate_times(clip_duration: float, config: RenderConfig) -> list[float]:
    count = max(1, int(config.thumb_candidates))
    offset = max(0.0, float(config.thumb_offset_sec))
    step = max(0.5, float(config.thumb_step_sec))
    # keep within clip bounds (clip.mp4 starts at 0)
    max_t = max(0.0, clip_duration - 0.5)
    t0 = _clamp(offset, 0.0, max_t)
    times = [t0]
    for i in range(1, count):
        times.append(_clamp(t0 + (i * step), 0.0, max_t))
    # dedupe while preserving order
    out: list[float] = []
    seen: set[float] = set()
    for t in times:
        key = round(t, 3)
        if key in seen:
            continue
        seen.add(key)
        out.append(round(t, 3))
    return out


def _extract_frame(video_path: Path, time_sec: float, out_path: Path) -> tuple[bool, str]:
    ensure_dir(out_path.parent)
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{time_sec:.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-update",
        "1",
        "-vf",
        "scale=iw:ih,format=rgb24",
        "-compression_level",
        "0",
        str(out_path),
    ]
    res = run_cmd(cmd, timeout=120)
    if not res.ok:
        return False, res.output or f"ffmpeg falhou ao extrair frame ({time_sec}s)"
    if not out_path.exists() or file_size(out_path) == 0:
        return False, "frame não foi gerado"
    return True, ""


def _parse_signalstats(output: str) -> dict[str, float]:
    # ffmpeg metadata print lines like: lavfi.signalstats.YAVG=123.45
    values: dict[str, float] = {}
    for key in ("YAVG", "YMIN", "YMAX", "YDIF", "YSAT", "YUVDIF"):
        m = re.findall(rf"lavfi\.signalstats\.{key}=([0-9.+-]+)", output)
        if m:
            try:
                values[key] = float(m[-1])
            except ValueError:
                pass
    return values


def _measure_brightness_ffmpeg(image_path: Path) -> tuple[float | None, str]:
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-v",
        "info",
        "-i",
        str(image_path),
        "-vf",
        "signalstats,metadata=print",
        "-f",
        "null",
        "-",
    ]
    res = run_cmd(cmd, timeout=60)
    text = (res.stdout or "") + "\n" + (res.stderr or "")
    stats = _parse_signalstats(text)
    yavg = stats.get("YAVG")
    return yavg, ("" if yavg is not None else "não foi possível medir brilho")


def _measure_sharpness_ffmpeg(image_path: Path) -> tuple[float | None, str]:
    # Proxy: apply sobel then measure average luminance of edges via signalstats.YAVG.
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-v",
        "info",
        "-i",
        str(image_path),
        "-vf",
        "format=gray,sobel,signalstats,metadata=print",
        "-f",
        "null",
        "-",
    ]
    res = run_cmd(cmd, timeout=60)
    text = (res.stdout or "") + "\n" + (res.stderr or "")
    stats = _parse_signalstats(text)
    yavg = stats.get("YAVG")
    return yavg, ("" if yavg is not None else "não foi possível medir nitidez")


def _measure_with_opencv(image_path: Path) -> tuple[float | None, float | None, str]:
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception:
        return None, None, "opencv indisponível"

    img = cv2.imdecode(np.fromfile(str(image_path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        # fallback for unicode path
        img = cv2.imread(str(image_path))
    if img is None:
        return None, None, "opencv não conseguiu ler a imagem"
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    brightness = float(gray.mean())
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    return brightness, sharpness, "opencv"


def _score_candidate(c: FrameCandidate, config: RenderConfig, method: str) -> float:
    brightness = c.brightness if c.brightness is not None else 0.0
    sharpness = c.sharpness if c.sharpness is not None else 0.0
    c.dark = brightness < float(config.thumb_min_brightness)

    # Normalize roughly to 0..1 ranges for common values.
    # Brightness target around 60-180; sharpness depends on method.
    brightness_norm = _clamp((brightness - 20.0) / 180.0, 0.0, 1.0)
    if method == "opencv":
        sharp_norm = _clamp(sharpness / 1200.0, 0.0, 1.0)
        min_sharp = float(config.thumb_min_sharpness)
        sharp_penalty = 0.25 if sharpness < min_sharp else 0.0
    else:
        # ffmpeg sobel+signalstats YAVG tends to be lower (edges average)
        sharp_norm = _clamp(sharpness / 40.0, 0.0, 1.0)
        sharp_penalty = 0.0

    dark_penalty = 0.45 if c.dark else 0.0
    # Slightly prefer earlier candidate on ties (closer to hook start).
    time_bonus = max(0.0, 0.03 - (c.index * 0.01))
    score = (sharp_norm * 0.7) + (brightness_norm * 0.3) + time_bonus - dark_penalty - sharp_penalty
    return score


def select_best_frame(candidates: list[FrameCandidate], config: RenderConfig) -> tuple[FrameCandidate, str]:
    if not candidates:
        raise ValueError("Nenhum candidato de frame")

    method = "ffmpeg-signalstats"
    # Try OpenCV for all candidates first.
    opencv_ok = 0
    for c in candidates:
        b, s, m = _measure_with_opencv(c.path)
        if b is not None and s is not None:
            c.brightness = b
            c.sharpness = s
            opencv_ok += 1
    if opencv_ok == len(candidates):
        method = "opencv-laplacian+brightness"
    else:
        # Fallback: ffmpeg signalstats for missing metrics.
        for c in candidates:
            if c.brightness is None:
                b, err_b = _measure_brightness_ffmpeg(c.path)
                c.brightness = b
                if err_b and not c.error:
                    c.error = err_b
            s, err_s = _measure_sharpness_ffmpeg(c.path)
            if c.sharpness is None:
                c.sharpness = s
            if err_s and not c.error:
                c.error = err_s
        method = "opencv-partial+ffmpeg" if opencv_ok > 0 else "ffmpeg-signalstats"

    for c in candidates:
        c.score = _score_candidate(c, config, "opencv" if method.startswith("opencv-laplacian") else "ffmpeg")

    # Pick highest score; if all dark/invalid, pick first.
    valid = [c for c in candidates if c.score is not None]
    valid.sort(key=lambda x: (x.score if x.score is not None else -9999), reverse=True)
    best = valid[0] if valid else candidates[0]
    # If best is dark but another is not, prefer the non-dark one with best score.
    non_dark = [c for c in valid if not c.dark]
    if best.dark and non_dark:
        best = non_dark[0]
    return best, method


def _suggest_short_text(title: str, hook: str) -> str:
    base = (hook or title or "").strip()
    base = re.sub(r"[^\w\s?-?-]+", " ", base, flags=re.UNICODE)
    base = re.sub(r"[_-]+", " ", base)
    words = [w for w in base.split() if len(w) > 1]
    stop = {"que", "para", "com", "uma", "uns", "umas", "dos", "das", "por", "isso", "essa", "esse", "este", "esta", "como", "mais", "menos", "muito", "sobre", "quando", "depois", "antes", "porque", "sobre", "the", "and"}
    punch = [w for w in words if w.lower() not in stop]
    pick = punch[:4] if punch else (words[:4] if words else ["MOMENTO", "CHAVE"])
    return " ".join(pick).upper()


def _thumbnail_text_ideas(title: str, hook: str) -> list[str]:
    base = (hook or title or "").strip()
    words = [w for w in re.sub(r"[^\w\s?-?-]+", " ", base, flags=re.UNICODE).split() if len(w) > 2]
    # simple, local heuristics (no API): create punchy variants
    t = (title or "").strip()
    ideas = []
    if t:
        ideas.append(_suggest_short_text(t, t))
    if hook and hook != t:
        ideas.append(_suggest_short_text(hook, hook))
    if words:
        ideas.append(" ".join(words[:3]).upper())
        ideas.append(("ISSO MUDA TUDO" if len(words) > 2 else "OLHA ISSO"))
    # dedupe
    out = []
    seen = set()
    for i in ideas:
        k = i.strip().upper()
        if not k or k in seen:
            continue
        seen.add(k)
        out.append(k)
    return out[:4] or ["MOMENTO CHAVE"]


def build_thumbnail_prompt(*, clip: Clip, video_title: str, url: str, frame_filename: str) -> str:
    is_short = clip.category == "short"
    fmt = "9:16 (1080x1920)" if is_short else "16:9 (1280x720)"
    tipo = "Short vertical" if is_short else "Corte longo horizontal"
    safe_hook = clip.hook or clip.context or clip.title
    safe_context = clip.context or "(sem contexto adicional informado)"
    ideas = _thumbnail_text_ideas(clip.title, safe_hook)
    suggestion = ideas[0]

    header = [
        "THUMBNAIL PREP (gerado automaticamente)",
        f"Tipo: {tipo}",
        f"Formato: {fmt}",
        f"T?tulo do corte: {clip.title}",
        f"Gancho/frase principal: {safe_hook}",
        f"Contexto: {safe_context}",
        f"V?deo fonte: {video_title}",
        f"URL: {url}",
        f"Frame base (anexar no Gemini): {frame_filename}",
        "",
        "Ideias de texto curto (2-4 palavras, escolha 1):",
        *[f"- {x}" for x in ideas],
        "",
        "PROMPT (copiar e colar no Gemini com a imagem anexada):",
        "",
    ]

    prompt = (
        f"Use a imagem anexada ({frame_filename}) como refer?ncia fiel do rosto, da express?o facial, da identidade da pessoa e do cen?rio real do v?deo. "
        "N?o invente outra pessoa, n?o troque o rosto, n?o altere a identidade e n?o crie um personagem diferente. "
        f"Crie uma thumbnail MUITO chamativa e profissional para YouTube no formato {fmt}, estilo {tipo.lower()}, com foco em alto CTR. "
        f"Tema/t?tulo do corte: \"{clip.title}\". "
        f"Gancho principal: \"{safe_hook}\". "
        f"Contexto do trecho: \"{safe_context}\". "
        "Objetivo visual: gerar curiosidade imediata e emo??o forte em 1 segundo (no celular). "
        "Composi??o: close forte no rosto/express?o (surpresa, tens?o, indigna??o ou foco), olhar direcionado, fundo desfocado/simplificado, "
        "contraste alto, ilumina??o dram?tica mas realista, cores vibrantes (sem ficar artificial), nitidez alta, recorte limpo. "
        "Adicione profundidade e destaque no sujeito (leve brilho/contorno sutil), sem exagerar. "
        "Adapte o enquadramento ao formato sem distorcer o rosto. "
        "Reserve espa?o para TEXTO CURTO de 2 a 4 palavras, gigante, leg?vel no celular, com contraste m?ximo (ex.: branco/amarelo com contorno preto). "
        f"Use uma destas ideias de texto (ou uma varia??o melhor): {', '.join(ideas)}. "
        "Regras: sem texto longo, sem logos/marcas d'?gua inventadas, sem muitos elementos, sem poluir. "
        "Se o tema permitir, use um elemento visual sutil de contexto no fundo (tecnologia/automobilismo/geopol?tica) sem tirar o foco do rosto."
    )
    return "\n".join(header) + prompt + "\n"


def prepare_thumbnail(
    *,
    clip: Clip,
    clip_video_path: Path,
    clip_dir: Path,
    config: RenderConfig,
    video_title: str,
    url: str,
) -> ThumbnailResult:
    ensure_dir(clip_dir)
    if not clip_video_path.exists():
        return ThumbnailResult(ok=False, error=f"clip.mp4 não encontrado: {clip_video_path}")

    # Duration from ffprobe? we can approximate from clip duration by probing; but keep local/simple.
    duration = _probe_duration(clip_video_path)
    if duration <= 0:
        duration = max(1.0, clip.duration_sec)

    times = _candidate_times(duration, config)
    candidates: list[FrameCandidate] = []
    for i, t in enumerate(times, start=1):
        cand_path = clip_dir / f"thumb_candidate_{i:02d}.png"
        ok, err = _extract_frame(clip_video_path, t, cand_path)
        c = FrameCandidate(index=i, time_sec=t, path=cand_path, error=err)
        if not ok:
            c.error = err
        candidates.append(c)

    valid_candidates = [c for c in candidates if c.path.exists() and file_size(c.path) > 0]
    if not valid_candidates:
        return ThumbnailResult(ok=False, error="nenhum frame candidato pôde ser extraído", candidates=[asdict(c) | {"path": str(c.path)} for c in candidates])

    best, method = select_best_frame(valid_candidates, config)
    thumb_path = clip_dir / "thumb_base.png"
    # copy/replace
    data = best.path.read_bytes()
    thumb_path.write_bytes(data)

    # Cleanup candidates (keep only base)
    for c in candidates:
        try:
            if c.path.exists():
                c.path.unlink()
        except OSError:
            pass

    prompt_text = build_thumbnail_prompt(clip=clip, video_title=video_title, url=url, frame_filename=thumb_path.name)
    prompt_path = clip_dir / "thumb_prompt.txt"
    write_text_atomic(prompt_path, prompt_text)

    return ThumbnailResult(
        ok=True,
        thumb_path=str(thumb_path),
        prompt_path=str(prompt_path),
        selected_time_sec=best.time_sec,
        selected_candidate=best.index,
        method=method,
        candidates=[{
            "index": c.index,
            "time_sec": c.time_sec,
            "brightness": c.brightness,
            "sharpness": c.sharpness,
            "score": c.score,
            "dark": c.dark,
            "error": c.error,
        } for c in candidates],
        prompt_text=prompt_text,
    )


def _probe_duration(video_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(video_path),
    ]
    res = run_cmd(cmd, timeout=30)
    if not res.ok:
        return 0.0
    try:
        return float((res.stdout or "").strip().splitlines()[-1].strip())
    except Exception:
        return 0.0
