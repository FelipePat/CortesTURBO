from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from ..config import LONG_MAX_WARN_SEC, LONG_MIN_WARN_SEC, SHORT_MAX_WARN_SEC, SHORT_MIN_WARN_SEC, RenderConfig
from ..download.ytdlp import download_source, get_video_info
from ..media.ffmpeg import build_cut_command, run_ffmpeg
from ..media.probe import probe_media
from ..media.thumbnails import prepare_thumbnail
from ..media.bgm import pick_track
from ..media.speaker_crop import plan_smart_crop
from ..media.subtitles import generate_subtitles_for_clip
from ..models import Clip, VideoJob
from ..outputs.layout import VideoLayout, make_video_root
from ..outputs.metadata import clip_metadata_dict, now_iso, write_clip_metadata, write_summary_csv
from ..parsing.gemini_parser import parse_gemini_text
from ..parsing.timeparse import format_ts
from ..utils.deps import check_all, missing_required
from ..utils.fs import ensure_dir, file_size, has_disk_space, read_text, slugify, write_json_atomic, write_text_atomic
from ..utils.log import get_logger, setup_logging
from ..utils.subprocessx import is_cancelled, run_cmd
from .checkpoint import init_manifest, load_manifest


class JobError(RuntimeError):
    pass


def _load_gemini_text(job: VideoJob) -> str:
    if job.gemini_text and job.gemini_text.strip():
        return job.gemini_text
    if job.gemini_path:
        return read_text(Path(job.gemini_path))
    raise JobError("Forneça --gemini <arquivo.txt> com a resposta do Gemini.")


def _select_clips(clips: list[Clip], only: str) -> list[Clip]:
    if only == "all":
        return clips
    return [c for c in clips if c.category == only]


def _publish_dir(layout: VideoLayout, category: str) -> Path:
    # Flat folder for upload/publishing (easy to find files)
    cat = "long" if category == "long" else "short"
    p = layout.root / "_publicar" / cat
    ensure_dir(p)
    return p


def _export_publish_files(*, layout: VideoLayout, clip: Clip, clip_index: int, out_file: Path, clip_dir: Path) -> dict[str, str]:
    import shutil
    pub_dir = _publish_dir(layout, clip.category)
    kind = "LONG" if clip.category == "long" else "SHORT"
    base = f"{clip_index:03d}_{kind}_{slugify(clip.title, max_len=70)}"
    published: dict[str, str] = {}

    pub_mp4 = pub_dir / f"{base}.mp4"
    shutil.copy2(out_file, pub_mp4)
    published["video"] = str(pub_mp4)

    # copy thumbnail assets if present
    for name, ext in [("thumb_base.png", ".thumb.png"), ("thumb_prompt.txt", ".thumb_prompt.txt")]:
        src = clip_dir / name
        if src.exists():
            dst = pub_dir / f"{base}{ext}"
            shutil.copy2(src, dst)
            published[name] = str(dst)

    # also copy metadata for convenience
    meta_src = clip_dir / "metadata.json"
    if meta_src.exists():
        dst = pub_dir / f"{base}.metadata.json"
        shutil.copy2(meta_src, dst)
        published["metadata"] = str(dst)
    return published


def _validate_clip_bounds(clip: Clip, duration_sec: float, warnings: list[str]) -> Clip:
    if duration_sec > 0 and clip.start_sec >= duration_sec:
        clip.status = "skipped"
        clip.error = f"início ({format_ts(clip.start_sec)}) está fora da duração do vídeo ({format_ts(duration_sec)})"
        return clip
    if duration_sec > 0 and clip.end_sec > duration_sec:
        old = clip.end_sec
        clip.end_sec = duration_sec
        warnings.append(f"{clip.id}: fim {format_ts(old)} excede duração do vídeo; ajustado para {format_ts(clip.end_sec)}")
    if clip.end_sec <= clip.start_sec:
        clip.status = "skipped"
        clip.error = "intervalo inválido após ajuste de duração"
        return clip

    dur = clip.duration_sec
    if clip.category == "long":
        if dur < LONG_MIN_WARN_SEC:
            warnings.append(f"{clip.id}: corte longo muito curto ({dur:.1f}s)")
        if dur > LONG_MAX_WARN_SEC:
            warnings.append(f"{clip.id}: corte longo muito longo ({dur:.1f}s)")
    elif clip.category == "short":
        if dur < SHORT_MIN_WARN_SEC:
            warnings.append(f"{clip.id}: short muito curto ({dur:.1f}s)")
        if dur > SHORT_MAX_WARN_SEC:
            warnings.append(f"{clip.id}: short muito longo ({dur:.1f}s)")
    return clip


def _ensure_source(job: VideoJob, layout: VideoLayout, logger) -> tuple[Path, dict[str, Any]]:
    if job.source_file:
        src = Path(job.source_file).expanduser().resolve()
        if not src.exists():
            raise JobError(f"Arquivo de fonte local não encontrado: {src}")
        logger.info("Usando fonte local: %s", src)
        return src, {}

    # Reuse existing source if present
    existing = sorted([p for p in layout.source_dir.glob("*") if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}])
    if existing:
        src = existing[0]
        info = {}
        info_json = sorted(layout.source_dir.glob("*.info.json"))
        if info_json:
            try:
                import json

                info = json.loads(info_json[0].read_text(encoding="utf-8"))
            except Exception:
                info = {}
        logger.info("Fonte já existente, reutilizando: %s", src)
        return src, info

    logger.info("Baixando fonte via yt-dlp: %s", job.url)
    dl = download_source(job.url, layout.source_dir)
    if not dl.ok or not dl.source_path:
        raise JobError(f"Falha no download: {dl.error}")
    logger.info("Fonte baixada: %s", dl.source_path)
    return dl.source_path, dl.info or {}


def _video_meta_from_info(info: dict[str, Any], url: str) -> dict[str, Any]:
    video_id = str(info.get("id") or "video")
    title = str(info.get("title") or video_id)
    channel = str(info.get("channel") or info.get("uploader") or "")
    duration = float(info.get("duration") or 0.0)
    webpage_url = str(info.get("webpage_url") or url)
    return {
        "video_id": video_id,
        "title": title,
        "channel": channel,
        "duration_sec": duration,
        "webpage_url": webpage_url,
    }


def _resolve_video_meta(job: VideoJob, logger) -> dict[str, Any]:
    if not job.url:
        return {"video_id": "video_local", "title": "video_local", "channel": "", "duration_sec": 0.0, "webpage_url": ""}
    logger.info("Consultando metadados do vídeo...")
    info, res = get_video_info(job.url)
    if not res.ok or not info:
        logger.warning("Não foi possível obter metadados via yt-dlp (%s). Seguindo com dados mínimos.", res.output[:300])
        # fallback: parse id from URL
        vid = "video"
        m = __import__("re").search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{6,})", job.url)
        if m:
            vid = m.group(1)
        return {"video_id": vid, "title": vid, "channel": "", "duration_sec": 0.0, "webpage_url": job.url}
    return _video_meta_from_info(info, job.url)


def run_job(
    job: VideoJob,
    output_base: Path,
    config: RenderConfig,
    *,
    dry_run: bool = False,
    force: bool = False,
    verbose: bool = False,
    only_ids: set[str] | None = None,
    retry_failed: bool = False,
    layout_root: Path | None = None,
) -> dict[str, Any]:
    if not job.url and not job.source_file:
        raise JobError("Informe --url ou --source-file.")

    # Preflight deps
    dep_statuses = check_all()
    missing = missing_required(dep_statuses)
    # For dry-run parsing-only we can relax ffmpeg/yt-dlp? but better enforce for real run.
    if not dry_run:
        missing_effective = [s for s in missing if not (job.source_file and s.name == "yt-dlp")]
        if missing_effective:
            msgs = [f"- {s.name}: {s.error}" for s in missing_effective]
            raise JobError("Depend?ncias ausentes:\n" + "\n".join(msgs))
    else:
        # in dry-run, allow missing yt-dlp only when local source is used and we won't download; ffprobe useful but not mandatory
        pass

    gemini_text = _load_gemini_text(job)
    report = parse_gemini_text(gemini_text)

    # Resolve metadata (best-effort; do not block dry-run parse)
    if job.url:
        try:
            meta = _resolve_video_meta(job, get_logger())
        except Exception:
            vid = "video"
            m = __import__("re").search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{6,})", job.url)
            if m:
                vid = m.group(1)
            meta = {"video_id": vid, "title": vid, "channel": "", "duration_sec": 0.0, "webpage_url": job.url}
    else:
        meta = {"video_id": "video_local", "title": Path(job.source_file or "video_local").stem, "channel": "", "duration_sec": 0.0, "webpage_url": ""}

    root = layout_root if layout_root is not None else make_video_root(output_base, meta["video_id"], meta["title"])
    layout = VideoLayout(root).ensure()
    logger = setup_logging(layout.logs_dir / f"run_{time.strftime('%Y%m%dT%H%M%S')}.log", verbose=verbose)

    logger.info("Vídeo: %s (%s)", meta.get("title"), meta.get("video_id"))
    logger.info("Clipes parseados: %d | Erros de parse: %d | Avisos: %d", len(report.clips), len(report.errors), len(report.warnings))
    for w in report.warnings:
        logger.warning("Parse: %s", w)
    for e in report.errors:
        logger.error("Parse erro: %s | linha=%r | range=%r", e.get("reason"), e.get("line"), e.get("range"))

    # Save inputs
    write_text_atomic(layout.gemini_raw_path, gemini_text)
    parsed_payload = {
        "video": meta,
        "job": job.to_dict(),
        "clips": [c.to_dict() for c in report.clips],
        "errors": report.errors,
        "warnings": report.warnings,
        "created_at": now_iso(),
    }
    write_json_atomic(layout.parsed_path, parsed_payload)

    # Manifest
    from dataclasses import asdict as _asdict

    manifest = load_manifest(layout.manifest_path)
    manifest = init_manifest({
        "job_id": f"{meta['video_id']}_{int(time.time())}",
        "created_at": manifest.data.get("created_at") or now_iso(),
        "updated_at": now_iso(),
        "url": job.url,
        "source_file": job.source_file,
        "video": meta,
        "config": _asdict(config),
        "gemini_path": str(job.gemini_path or ""),
        "clips": manifest.data.get("clips", {}),
    }, manifest)

    # Select clips
    clips = _select_clips(report.clips, job.only)
    if only_ids:
        clips = [c for c in clips if c.id in only_ids]
    if not clips:
        logger.warning("Nenhum clipe selecionado para processar (only=%s).", job.only)

    # Resolve source and duration for validation/render
    source_path: Path | None = None
    source_info: dict[str, Any] = {}
    duration_sec = float(meta.get("duration_sec") or 0.0)

    if not dry_run:
        if not has_disk_space(layout.root):
            logger.warning("Pouco espaço livre em disco no destino: %s", layout.root)
        source_path, source_info = _ensure_source(job, layout, logger)
        probe = probe_media(source_path)
        if probe.duration_sec > 0:
            duration_sec = probe.duration_sec
        meta["duration_sec"] = duration_sec
        meta["source_path"] = str(source_path)
        meta["source_width"] = probe.width
        meta["source_height"] = probe.height
        meta["source_fps"] = probe.fps
        meta["has_audio"] = probe.has_audio
        manifest.data["video"] = meta
        manifest.data["updated_at"] = now_iso()
        manifest.save()
    else:
        # best effort duration from metadata
        probe = None

    # Validate clips against duration
    warnings: list[str] = []
    for clip in clips:
        _validate_clip_bounds(clip, duration_sec, warnings)
    for w in warnings:
        logger.warning(w)

    # Dry-run output
    if dry_run:
        print("\n=== DRY RUN / PARSED CLIPS ===")
        for c in clips:
            padded_start = max(0.0, c.start_sec - config.margin_before)
            padded_end = c.end_sec + config.margin_after
            if duration_sec > 0:
                padded_end = min(duration_sec, padded_end)
            print(f"[{c.id}] {c.category:5s} {format_ts(c.start_sec)} -> {format_ts(c.end_sec)}  ({c.duration_sec:.1f}s)  |  margem: {format_ts(padded_start)}-{format_ts(padded_end)}  |  {c.title}")
            if c.hook:
                print(f"      hook: {c.hook}")
            if c.context:
                print(f"      contexto: {c.context}")
            if c.error:
                print(f"      erro: {c.error}")
        if report.errors:
            print("\nErros de parse:")
            for e in report.errors:
                print(f"- {e.get('reason')}: {e.get('line')}")
        print(f"\nParsed JSON: {layout.parsed_path}")
        print(f"Manifest: {layout.manifest_path}")
        return {
            "layout": str(layout.root),
            "parsed": str(layout.parsed_path),
            "clips": [c.to_dict() for c in clips],
            "errors": report.errors,
            "warnings": report.warnings + warnings,
            "dry_run": True,
        }

    assert source_path is not None
    summary_rows: list[dict[str, Any]] = []
    processed = 0
    skipped = 0
    failed = 0

    for idx, clip in enumerate(clips, start=1):
        if is_cancelled():
            logger.warning("Cancelamento solicitado; interrompendo job.")
            manifest.data["status"] = "cancelled"
            manifest.save()
            break
        if clip.status == "skipped":
            manifest.set_clip_status(clip.id, status="skipped", error=clip.error, title=clip.title, category=clip.category)
            summary_rows.append({"clip_id": clip.id, "category": clip.category, "status": "skipped", "title": clip.title, "start": format_ts(clip.start_sec), "end": format_ts(clip.end_sec), "duration_sec": round(clip.duration_sec, 3), "output_file": "", "error": clip.error})
            skipped += 1
            continue

        prev = manifest.data.get("clips", {}).get(clip.id, {})
        prev_status = prev.get("status")
        prev_output = Path(prev.get("output_path", "")) if prev.get("output_path") else None
        if not force and prev_status == "done" and prev_output and prev_output.exists() and file_size(prev_output) > 0:
            if not (retry_failed and prev_status == "failed"):
                clip.status = "done"
                clip.output_path = str(prev_output)
                # Backfill thumbnail if missing
                thumb_info = prev.get("thumbnail") if isinstance(prev.get("thumbnail"), dict) else {}
                thumb_path = Path(str(thumb_info.get("thumb_path") or ""))
                prompt_path = Path(str(thumb_info.get("prompt_path") or ""))
                needs_thumb = bool(config.thumbnails_enabled) and (not thumb_path.exists() or not prompt_path.exists())
                if needs_thumb:
                    logger.info("Gerando thumbnail pendente para %s", clip.id)
                    try:
                        clip_dir = prev_output.parent
                        thumb_res = prepare_thumbnail(
                            clip=clip,
                            clip_video_path=prev_output,
                            clip_dir=clip_dir,
                            config=config,
                            video_title=str(meta.get("title", "")),
                            url=job.url,
                        )
                        if thumb_res.ok:
                            # refresh metadata.json with thumbnail block
                            meta_path = clip_dir / "metadata.json"
                            if meta_path.exists():
                                try:
                                    import json as _json
                                    meta_out = _json.loads(meta_path.read_text(encoding="utf-8"))
                                except Exception:
                                    meta_out = {}
                            else:
                                meta_out = {}
                            meta_out.setdefault("clip_id", clip.id)
                            meta_out.setdefault("title", clip.title)
                            meta_out["thumbnail"] = thumb_res.to_dict()
                            from ..outputs.metadata import write_clip_metadata as _write_meta
                            _write_meta(clip_dir, meta_out)
                            manifest.set_clip_status(clip.id, status="done", output_path=str(prev_output), thumbnail=thumb_res.to_dict(), thumbnail_status="done")
                        else:
                            logger.warning("Thumbnail falhou para %s: %s", clip.id, thumb_res.error)
                            manifest.set_clip_status(clip.id, status="done", output_path=str(prev_output), thumbnail={"ok": False, "error": thumb_res.error}, thumbnail_status="failed")
                    except Exception as e:  # noqa: BLE001
                        logger.warning("Erro ao gerar thumbnail de %s: %s", clip.id, e)
                else:
                    logger.info("Pulando %s (já concluído): %s", clip.id, prev_output)
                summary_rows.append({"clip_id": clip.id, "category": clip.category, "status": "done", "title": clip.title, "start": format_ts(clip.start_sec), "end": format_ts(clip.end_sec), "duration_sec": round(clip.duration_sec, 3), "output_file": str(prev_output), "error": "", "thumb_path": str(thumb_info.get("thumb_path") or ""), "thumb_prompt_path": str(thumb_info.get("prompt_path") or "")})
                skipped += 1
                continue
        if not force and not retry_failed and prev_status == "failed":
            # default: don't auto-skip failed unless retry-failed? We'll retry failed by default? better skip only done.
            pass
        if (not force) and retry_failed is False and prev_status == "failed":
            # keep failed as pending for manual retry; process it
            pass

        # compute padded range
        padded_start = max(0.0, clip.start_sec - config.margin_before)
        padded_end = clip.end_sec + config.margin_after
        if duration_sec > 0:
            padded_end = min(duration_sec, padded_end)
        padded_dur = max(0.0, padded_end - padded_start)
        if padded_dur <= 0.1:
            clip.status = "failed"
            clip.error = "duração inválida após aplicar margens"
            manifest.set_clip_status(clip.id, status="failed", error=clip.error)
            failed += 1
            continue

        # output paths
        category_dir = layout.long_dir if clip.category == "long" else layout.shorts_dir
        clip_index = int(clip.id[1:]) if len(clip.id) > 1 and clip.id[1:].isdigit() else idx
        title_slug = slugify(clip.title, max_len=70) or clip.id.lower()
        clip_dir = category_dir / f"{clip_index:03d}_{title_slug}"
        ensure_dir(clip_dir)
        out_file = clip_dir / f"{clip_index:03d}_{title_slug}.mp4"
        tmp_file = clip_dir / f"{clip_index:03d}_{title_slug}.tmp.mp4"

        logger.info("Renderizando %s (%s) %s-%s -> %s", clip.id, clip.category, format_ts(padded_start), format_ts(padded_end), out_file)
        manifest.set_clip_status(clip.id, status="running", title=clip.title, category=clip.category, started_at=now_iso(), output_path=str(out_file), error="")

        try:
            crop_x_expr = None
            crop_y_expr = None
            bgm_path = None
            ass_path = None
            v1_meta: dict[str, Any] = {}

            if clip.category == "short":
                if config.smart_crop_enabled or config.short_crop == "smart":
                    plan = plan_smart_crop(source_path, config, start_sec=padded_start, duration_sec=padded_dur)
                    crop_x_expr = str(plan.get("x_expression")) if plan.get("x_expression") else None
                    crop_y_expr = str(plan.get("y_expression")) if plan.get("y_expression") else None
                    v1_meta["smart_crop"] = plan
                    logger.info("Smart crop (%s): %s", plan.get("method"), plan.get("note"))

                if config.bgm_enabled:
                    bgm_path = pick_track(config, seed=f"{meta.get('video_id','')}-{clip.id}")
                    if bgm_path:
                        v1_meta["bgm"] = {"path": str(bgm_path), "mode": config.bgm_mode, "volume_db": config.bgm_volume_db}
                        logger.info("BGM selecionada: %s", bgm_path.name)
                    else:
                        v1_meta["bgm"] = {"path": "", "note": "nenhuma música encontrada"}
                        logger.warning("BGM habilitada, mas nenhuma música encontrada em %s", config.bgm_dir)

            cmd_spec = build_cut_command(
                source=source_path,
                output=tmp_file,
                start_sec=padded_start,
                duration_sec=padded_dur,
                config=config,
                kind="short" if clip.category == "short" else "long",
                has_audio=bool(meta.get("has_audio", True)),
                crop_x_expr=crop_x_expr,
                crop_y_expr=crop_y_expr,
                bgm_path=bgm_path,
                subtitles_ass_path=None,
            )
            logger.debug("FFmpeg cmd: %s", " ".join(cmd_spec.cmd))
            res = run_ffmpeg(cmd_spec.cmd, timeout=3600)
            if not res.ok:
                raise RuntimeError(res.output or f"ffmpeg retornou código {res.returncode}")
            if not tmp_file.exists() or file_size(tmp_file) == 0:
                raise RuntimeError("ffmpeg finalizou mas o arquivo de saída não foi criado corretamente")

            # Subtitles (burn-in as second pass for perfect sync)
            if config.subs_enabled and clip.category == "short":
                try:
                    subs = generate_subtitles_for_clip(tmp_file, clip_dir, config)
                    v1_meta["subtitles"] = subs
                    ass_path = Path(subs["ass_path"]) if subs.get("ass_path") else None
                    if ass_path and ass_path.exists() and ass_path.stat().st_size > 0 and int(subs.get("words_count", 0)) > 0:
                        burned_tmp = clip_dir / "clip.subbed.tmp.mp4"
                        vf_sub = f"subtitles='{__import__('cortes.media.subtitles', fromlist=['ffmpeg_escape_filter_path']).ffmpeg_escape_filter_path(ass_path)}'"
                        sub_cmd = [
                            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                            "-i", str(tmp_file),
                            "-map", "0:v:0", "-map", "0:a:0?",
                            "-vf", vf_sub,
                            "-c:v", config.video_encoder, "-preset", config.video_preset, "-crf", str(config.video_crf),
                            "-c:a", "copy",
                            "-movflags", "+faststart",
                            str(burned_tmp),
                        ]
                        logger.debug("FFmpeg subtitle burn cmd: %s", " ".join(sub_cmd))
                        sub_res = run_ffmpeg(sub_cmd, timeout=3600)
                        if sub_res.ok and burned_tmp.exists() and file_size(burned_tmp) > 0:
                            tmp_file.unlink(missing_ok=True)
                            burned_tmp.replace(tmp_file)
                            v1_meta["subtitles_status"] = "burned"
                            logger.info("Legenda aplicada em %s (%d palavras).", clip.id, int(subs.get("words_count", 0)))
                        else:
                            logger.warning("Falha ao queimar legendas em %s: %s", clip.id, sub_res.output)
                            v1_meta["subtitles_status"] = "burn_failed"
                            v1_meta["subtitles"]["burn_error"] = sub_res.output
                            if burned_tmp.exists():
                                burned_tmp.unlink(missing_ok=True)
                    else:
                        logger.warning("Legenda gerada sem palavras/eventos para %s; mantendo sem burn-in.", clip.id)
                        v1_meta["subtitles_status"] = "empty"
                except Exception as e:
                    logger.warning("Legenda autom?tica falhou para %s: %s", clip.id, e)
                    v1_meta["subtitles"] = {"ok": False, "error": str(e)}
                    v1_meta["subtitles_status"] = "error"
            elif config.subs_enabled and clip.category != "short":
                v1_meta["subtitles_status"] = "skipped_non_short"

            # validate output is readable
            probe_out = run_cmd(["ffprobe", "-v", "error", "-show_format", "-of", "json", str(tmp_file)], timeout=60)
            if not probe_out.ok:
                raise RuntimeError(f"saída gerada, mas ffprobe não conseguiu ler: {probe_out.output}")

            tmp_file.replace(out_file)
            clip.status = "done"
            clip.output_path = str(out_file)

            resolution = f"{config.short_width}x{config.short_height}" if clip.category == "short" else "original"
            crop = config.short_crop if clip.category == "short" else "none"

            thumbnail_dict: dict[str, Any] = {}
            if config.thumbnails_enabled:
                logger.info("Gerando thumbnail/prompt para %s", clip.id)
                thumb_res = prepare_thumbnail(
                    clip=clip,
                    clip_video_path=out_file,
                    clip_dir=clip_dir,
                    config=config,
                    video_title=str(meta.get("title", "")),
                    url=job.url,
                )
                thumbnail_dict = thumb_res.to_dict()
                if thumb_res.ok:
                    logger.info("Thumbnail OK (%s): %s", thumb_res.method, thumb_res.thumb_path)
                else:
                    logger.warning("Thumbnail falhou para %s: %s", clip.id, thumb_res.error)

            meta_out = clip_metadata_dict(
                clip=clip,
                url=job.url,
                video_id=str(meta.get("video_id", "")),
                source_title=str(meta.get("title", "")),
                channel=str(meta.get("channel", "")),
                margin_before=config.margin_before,
                margin_after=config.margin_after,
                padded_start=padded_start,
                padded_end=padded_end,
                render_mode=config.mode,
                resolution=resolution,
                crop=crop,
                encoder=config.video_encoder,
                ffmpeg_cmd=cmd_spec.cmd,
                output_file=str(out_file),
                thumbnail=thumbnail_dict,
                shorts_v1=v1_meta,
            )
            write_clip_metadata(clip_dir, meta_out)
            publish_paths = {}
            try:
                publish_paths = _export_publish_files(layout=layout, clip=clip, clip_index=clip_index, out_file=out_file, clip_dir=clip_dir)
            except Exception as e:  # noqa: BLE001
                logger.warning("Falha ao exportar para pasta _publicar (%s): %s", clip.id, e)
            manifest.set_clip_status(clip.id, status="done", title=clip.title, category=clip.category, output_path=str(out_file), error="", finished_at=now_iso(), command=cmd_spec.cmd, thumbnail=thumbnail_dict, thumbnail_status=("done" if thumbnail_dict.get("ok") else ("failed" if thumbnail_dict else "skipped")), shorts_v1=v1_meta, publish=publish_paths)
            summary_rows.append({"clip_id": clip.id, "category": clip.category, "status": "done", "title": clip.title, "start": format_ts(clip.start_sec), "end": format_ts(clip.end_sec), "duration_sec": round(clip.duration_sec, 3), "output_file": str(out_file), "error": "", "thumb_path": thumbnail_dict.get("thumb_path", ""), "thumb_prompt_path": thumbnail_dict.get("prompt_path", ""), "publish_path": publish_paths.get("video", "")})
            processed += 1
        except Exception as e:  # noqa: BLE001
            err = str(e)
            logger.exception("Falha no clipe %s: %s", clip.id, err)
            if tmp_file.exists():
                try:
                    tmp_file.unlink()
                except OSError:
                    pass
            clip.status = "failed"
            clip.error = err
            manifest.set_clip_status(clip.id, status="failed", title=clip.title, category=clip.category, output_path=str(out_file), error=err, finished_at=now_iso())
            summary_rows.append({"clip_id": clip.id, "category": clip.category, "status": "failed", "title": clip.title, "start": format_ts(clip.start_sec), "end": format_ts(clip.end_sec), "duration_sec": round(clip.duration_sec, 3), "output_file": str(out_file), "error": err})
            failed += 1

    # summary
    summary_path = layout.exports_dir / "summary.csv"
    # include parse errors as info rows? no
    write_summary_csv(summary_path, summary_rows)
    manifest.data["updated_at"] = now_iso()
    manifest.data["summary"] = {"processed": processed, "skipped": skipped, "failed": failed, "total": len(clips)}
    manifest.save()

    cancelled = is_cancelled()
    if cancelled:
        logger.warning("Job cancelado pelo usuário. processados=%d pulados=%d falhos=%d", processed, skipped, failed)
    else:
        logger.info("Concluído. processados=%d pulados=%d falhos=%d", processed, skipped, failed)
    logger.info("Manifest: %s", layout.manifest_path)
    logger.info("Resumo CSV: %s", summary_path)

    return {
        "layout": str(layout.root),
        "manifest": str(layout.manifest_path),
        "summary_csv": str(summary_path),
        "processed": processed,
        "skipped": skipped,
        "failed": failed,
        "total": len(clips),
        "parse_errors": report.errors,
        "warnings": report.warnings + warnings,
        "cancelled": cancelled,
    }
