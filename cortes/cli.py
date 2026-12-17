from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import RenderConfig
from .models import VideoJob
from .pipeline.queue import run_queue
from .pipeline.runner import JobError, run_job
from .utils.deps import check_all


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cortes", description="Automação de cortes YouTube (longos 16:9 + shorts 9:16) a partir de resposta do Gemini.")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("check", help="Verifica dependências locais (ffmpeg, ffprobe, yt-dlp)")

    def add_common_render_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--margin-before", type=float, default=1.5, help="Segundos antes do início (default: 1.5)")
        sp.add_argument("--margin-after", type=float, default=2.5, help="Segundos depois do fim (default: 2.5)")
        sp.add_argument("--mode", choices=["accurate", "fast"], default="accurate", help="accurate=re-encode preciso (default), fast=stream copy")
        sp.add_argument("--short-crop", choices=["center", "left", "right", "custom", "smart"], default="center", help="Enquadramento do short 9:16 (smart=foco em falante/rosto)")
        sp.add_argument("--crop-x", type=float, default=0.5, help="Posição horizontal do crop custom (0.0=esq, 1.0=dir)")
        sp.add_argument("--video-encoder", default="libx264", help="Encoder de vídeo (ex.: libx264, h264_nvenc)")
        sp.add_argument("--video-preset", default="medium", help="Preset do encoder (libx264)")
        sp.add_argument("--video-crf", type=int, default=18, help="CRF/CQ de qualidade (default: 18)")
        sp.add_argument("--only-longs", action="store_true", help="Processa apenas cortes longos")
        sp.add_argument("--only-shorts", action="store_true", help="Processa apenas shorts")
        sp.add_argument("--output", default="output", help="Pasta base de saída (default: output)")
        sp.add_argument("--no-thumbs", action="store_true", help="Não gerar thumbnail/prompt automaticamente")
        sp.add_argument("--thumb-candidates", type=int, default=3, help="Quantidade de frames candidatos por corte (default: 3)")
        sp.add_argument("--thumb-offset", type=float, default=1.0, help="Offset inicial (s) dentro do clip para o 1º frame (default: 1.0)")
        sp.add_argument("--thumb-step", type=float, default=2.0, help="Intervalo (s) entre candidatos de frame (default: 2.0)")
        # v0.1
        sp.add_argument("--smart-crop", action="store_true", help="Ativa enquadramento dinâmico (foco em rosto/falante) nos Shorts")
        sp.add_argument("--no-smart-crop", action="store_true", help="Desativa smart crop")
        sp.add_argument("--bgm", default="", help="Música de fundo: 'random', nome do arquivo em assets/musicas, ou vazio para desligar")
        sp.add_argument("--no-bgm", action="store_true", help="Desativa música de fundo")
        sp.add_argument("--bgm-dir", default="assets/musicas", help="Pasta de músicas livres (default: assets/musicas)")
        sp.add_argument("--bgm-volume-db", type=float, default=-20.0, help="Volume base da música em dB (default: -20)")
        sp.add_argument("--subs", action="store_true", help="Ativa legendas karaokê (faster-whisper local)")
        sp.add_argument("--no-subs", action="store_true", help="Desativa legendas")
        sp.add_argument("--subs-model", default="auto", help="Modelo whisper: auto|small|medium (default: auto)")

    sp_parse = sub.add_parser("parse", help="Faz dry-run do parsing do texto Gemini e gera parsed_clips.json")
    sp_parse.add_argument("--url", default="", help="URL do vídeo do YouTube")
    sp_parse.add_argument("--gemini", required=True, help="Arquivo .txt com a resposta do Gemini")
    sp_parse.add_argument("--source-file", default="", help="Arquivo de vídeo local (opcional)")
    sp_parse.add_argument("--out", default="", help="Caminho opcional para salvar JSON parseado")
    add_common_render_args(sp_parse)

    sp_run = sub.add_parser("run", help="Processa um vídeo (download + cortes)")
    sp_run.add_argument("--url", default="", help="URL do vídeo do YouTube")
    sp_run.add_argument("--gemini", required=True, help="Arquivo .txt com a resposta do Gemini")
    sp_run.add_argument("--source-file", default="", help="Usa vídeo local em vez de baixar")
    sp_run.add_argument("--dry-run", action="store_true", help="Não renderiza; só valida/mostra o plano")
    sp_run.add_argument("--force", action="store_true", help="Refaz clipes mesmo se já concluídos")
    sp_run.add_argument("--verbose", action="store_true", help="Log detalhado")
    add_common_render_args(sp_run)

    sp_batch = sub.add_parser("batch", help="Processa uma fila JSON de jobs")
    sp_batch.add_argument("--queue", required=True, help="Arquivo JSON da fila")
    sp_batch.add_argument("--dry-run", action="store_true", help="Não renderiza")
    sp_batch.add_argument("--force", action="store_true", help="Refaz clipes concluídos")
    sp_batch.add_argument("--verbose", action="store_true", help="Log detalhado")
    sp_batch.add_argument("--output", default="output", help="Pasta base de saída")

    sp_resume = sub.add_parser("resume", help="Retoma um job existente pelo manifest.json")
    sp_resume.add_argument("--manifest", required=True, help="Caminho para manifest.json")
    sp_resume.add_argument("--only", default="", help="IDs de clipes (separados por vírgula), ex.: S001,L002")
    sp_resume.add_argument("--retry-failed", action="store_true", help="Tenta novamente apenas/ inclusive falhos")
    sp_resume.add_argument("--force", action="store_true", help="Refaz tudo")
    sp_resume.add_argument("--verbose", action="store_true", help="Log detalhado")
    # v0.1 overrides
    sp_resume.add_argument("--short-crop", choices=["center", "left", "right", "custom", "smart"], default=None)
    sp_resume.add_argument("--crop-x", type=float, default=None)
    sp_resume.add_argument("--smart-crop", action="store_true")
    sp_resume.add_argument("--no-smart-crop", action="store_true")
    sp_resume.add_argument("--bgm", default="")
    sp_resume.add_argument("--no-bgm", action="store_true")
    sp_resume.add_argument("--bgm-dir", default="assets/musicas")
    sp_resume.add_argument("--bgm-volume-db", type=float, default=-20.0)
    sp_resume.add_argument("--subs", action="store_true")
    sp_resume.add_argument("--no-subs", action="store_true")
    sp_resume.add_argument("--subs-model", default="auto")
    sp_resume.add_argument("--no-thumbs", action="store_true")

    sp_thumbs = sub.add_parser("thumbs", help="Gera/rega thumbnails e prompts para clipes já renderizados")
    sp_thumbs.add_argument("--manifest", required=True, help="Caminho para manifest.json")
    sp_thumbs.add_argument("--only", default="", help="IDs de clipes (separados por vírgula), ex.: S001,L002")
    sp_thumbs.add_argument("--force", action="store_true", help="Regera mesmo se já existir")
    sp_thumbs.add_argument("--thumb-candidates", type=int, default=3, help="Quantidade de frames candidatos por corte (default: 3)")
    sp_thumbs.add_argument("--thumb-offset", type=float, default=1.0, help="Offset inicial (s) dentro do clip (default: 1.0)")
    sp_thumbs.add_argument("--thumb-step", type=float, default=2.0, help="Intervalo (s) entre candidatos (default: 2.0)")
    sp_thumbs.add_argument("--verbose", action="store_true", help="Log detalhado")

    return p


def _config_from_args(args: argparse.Namespace) -> RenderConfig:
    cfg = RenderConfig()
    if hasattr(args, "margin_before"):
        cfg.margin_before = float(args.margin_before)
    if hasattr(args, "margin_after"):
        cfg.margin_after = float(args.margin_after)
    if hasattr(args, "mode"):
        cfg.mode = str(args.mode)
    if hasattr(args, "short_crop"):
        cfg.short_crop = str(args.short_crop)
    if hasattr(args, "crop_x"):
        cfg.short_crop_x = float(args.crop_x)
    if hasattr(args, "video_encoder"):
        cfg.video_encoder = str(args.video_encoder)
    if hasattr(args, "video_preset"):
        cfg.video_preset = str(args.video_preset)
    if hasattr(args, "video_crf"):
        cfg.video_crf = int(args.video_crf)
    if hasattr(args, "no_thumbs"):
        cfg.thumbnails_enabled = not bool(args.no_thumbs)
    if hasattr(args, "thumb_candidates"):
        cfg.thumb_candidates = max(1, int(args.thumb_candidates))
    if hasattr(args, "thumb_offset"):
        cfg.thumb_offset_sec = float(args.thumb_offset)
    if hasattr(args, "thumb_step"):
        cfg.thumb_step_sec = float(args.thumb_step)

    # v0.1
    if getattr(args, "smart_crop", False) or str(getattr(args, "short_crop", "")) == "smart":
        cfg.smart_crop_enabled = True
        cfg.short_crop = "smart"
    if getattr(args, "no_smart_crop", False):
        cfg.smart_crop_enabled = False
        if cfg.short_crop == "smart":
            cfg.short_crop = "center"

    bgm = str(getattr(args, "bgm", "") or "").strip()
    if bgm:
        if bgm.lower() in {"off", "none", "disabled", "false", "0"}:
            cfg.bgm_enabled = False
            cfg.bgm_track = ""
        else:
            cfg.bgm_enabled = True
            if bgm.lower() == "random":
                cfg.bgm_mode = "random"
                cfg.bgm_track = ""
            else:
                cfg.bgm_mode = "fixed"
                cfg.bgm_track = bgm
    if getattr(args, "no_bgm", False):
        cfg.bgm_enabled = False
    if hasattr(args, "bgm_dir"):
        cfg.bgm_dir = str(getattr(args, "bgm_dir") or cfg.bgm_dir)
    if hasattr(args, "bgm_volume_db"):
        cfg.bgm_volume_db = float(getattr(args, "bgm_volume_db"))

    if getattr(args, "subs", False):
        cfg.subs_enabled = True
    if getattr(args, "no_subs", False):
        cfg.subs_enabled = False
    if hasattr(args, "subs_model"):
        cfg.subs_model = str(getattr(args, "subs_model") or "auto")
    return cfg


def _only_from_args(args: argparse.Namespace) -> str:
    only_longs = bool(getattr(args, "only_longs", False))
    only_shorts = bool(getattr(args, "only_shorts", False))
    if only_longs and only_shorts:
        return "all"
    if only_longs:
        return "long"
    if only_shorts:
        return "short"
    return "all"


def cmd_check() -> int:
    from .utils.deps import check_optional
    statuses = check_all()
    optional = check_optional()
    print("Depend?ncias (obrigat?rias):")
    ok = True
    for s in statuses:
        mark = "OK" if s.ok else "FALTA"
        loc = s.path or "-"
        ver = s.version or s.error
        print(f"- [{mark}] {s.name}: {loc}")
        if ver:
            print(f"       {ver}")
        if not s.ok:
            ok = False
    print("\nDepend?ncias (motores opcionais):")
    for s in optional:
        mark = "OK" if s.ok else "OFF"
        loc = s.path or "-"
        ver = s.version or s.error
        print(f"- [{mark}] {s.name}: {loc}")
        if ver:
            print(f"       {ver}")
    if not ok:
        print("\nDica: instale ffmpeg/ffprobe e yt-dlp e garanta que estejam no PATH.")
        print("Ex.: pip install -r requirements.txt (para yt-dlp via Python)")
        return 1
    print("\nTudo pronto (obrigat?rios).")
    return 0


def cmd_parse(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    job = VideoJob(url=args.url, gemini_path=args.gemini, source_file=args.source_file, only=_only_from_args(args))
    try:
        res = run_job(job, output_base=Path(args.output), config=cfg, dry_run=True, force=False, verbose=False)
    except JobError as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 2
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON salvo em: {out}")
    return 0 if not res.get("errors") else 1


def cmd_run(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    job = VideoJob(url=args.url, gemini_path=args.gemini, source_file=args.source_file, only=_only_from_args(args))
    try:
        res = run_job(job, output_base=Path(args.output), config=cfg, dry_run=bool(args.dry_run), force=bool(args.force), verbose=bool(args.verbose))
    except JobError as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 2
    if args.dry_run:
        return 0 if not res.get("errors") else 1
    print("\nResumo:")
    print(json.dumps({k: res.get(k) for k in ["layout", "manifest", "summary_csv", "processed", "skipped", "failed", "total"]}, ensure_ascii=False, indent=2))
    return 0 if int(res.get("failed", 0)) == 0 else 1


def cmd_batch(args: argparse.Namespace) -> int:
    cfg = RenderConfig()
    res = run_queue(Path(args.queue), output_base=Path(args.output), default_config=cfg, dry_run=bool(args.dry_run), force=bool(args.force), verbose=bool(args.verbose))
    print("\nResumo da fila:")
    print(json.dumps({"total_jobs": res["total_jobs"], "failed_jobs": res["failed_jobs"]}, ensure_ascii=False, indent=2))
    return 0 if int(res.get("failed_jobs", 0)) == 0 else 1


def cmd_resume(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest)
    if not manifest_path.exists():
        print(f"Manifest não encontrado: {manifest_path}", file=sys.stderr)
        return 2
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    video = data.get("video", {}) or {}
    cfg_dict = data.get("config", {}) or {}
    cfg = RenderConfig()
    for k, v in cfg_dict.items():
        if hasattr(cfg, k):
            setattr(cfg, k, v)
    # apply CLI overrides
    if getattr(args, "short_crop", None):
        cfg.short_crop = str(args.short_crop)
        if cfg.short_crop == "smart":
            cfg.smart_crop_enabled = True
    if getattr(args, "crop_x", None) is not None:
        cfg.short_crop_x = float(args.crop_x)
    if getattr(args, "smart_crop", False):
        cfg.smart_crop_enabled = True
        cfg.short_crop = "smart"
    if getattr(args, "no_smart_crop", False):
        cfg.smart_crop_enabled = False
        if cfg.short_crop == "smart":
            cfg.short_crop = "center"
    bgm = str(getattr(args, "bgm", "") or "").strip()
    if bgm:
        cfg.bgm_enabled = True
        if bgm.lower() == "random":
            cfg.bgm_mode = "random"; cfg.bgm_track = ""
        else:
            cfg.bgm_mode = "fixed"; cfg.bgm_track = bgm
    if getattr(args, "no_bgm", False):
        cfg.bgm_enabled = False
    if getattr(args, "bgm_dir", None):
        cfg.bgm_dir = str(args.bgm_dir)
    if getattr(args, "bgm_volume_db", None) is not None:
        cfg.bgm_volume_db = float(args.bgm_volume_db)
    if getattr(args, "subs", False):
        cfg.subs_enabled = True
    if getattr(args, "no_subs", False):
        cfg.subs_enabled = False
    if getattr(args, "subs_model", None):
        cfg.subs_model = str(args.subs_model)
    if getattr(args, "no_thumbs", False):
        cfg.thumbnails_enabled = False

    job = VideoJob(
        url=str(data.get("url") or video.get("webpage_url") or ""),
        gemini_path=str(data.get("gemini_path") or ""),
        source_file=str(data.get("source_file") or video.get("source_path") or ""),
        only="all",
    )
    # gemini raw fallback
    layout_root = manifest_path.parent
    gemini_raw = layout_root / "input" / "gemini_raw.txt"
    if (not job.gemini_path or not Path(job.gemini_path).exists()) and gemini_raw.exists():
        job.gemini_path = str(gemini_raw)

    only_ids = {s.strip() for s in str(args.only).split(",") if s.strip()} or None
    try:
        res = run_job(job, output_base=layout_root.parent, config=cfg, dry_run=False, force=bool(args.force), verbose=bool(args.verbose), only_ids=only_ids, retry_failed=bool(args.retry_failed), layout_root=layout_root)
    except JobError as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 2
    print(json.dumps({k: res.get(k) for k in ["manifest", "processed", "skipped", "failed", "total"]}, ensure_ascii=False, indent=2))
    return 0 if int(res.get("failed", 0)) == 0 else 1


def cmd_thumbs(args: argparse.Namespace) -> int:
    from .media.thumbnails import prepare_thumbnail
    from .models import Clip
    from .outputs.metadata import write_clip_metadata
    from .utils.fs import read_json, write_json_atomic

    manifest_path = Path(args.manifest)
    if not manifest_path.exists():
        print(f"Manifest não encontrado: {manifest_path}", file=sys.stderr)
        return 2
    data = read_json(manifest_path)
    video = data.get("video", {}) or {}
    clips = data.get("clips", {}) or {}
    only_ids = {s.strip() for s in str(args.only).split(",") if s.strip()} or None

    cfg = RenderConfig()
    cfg.thumbnails_enabled = True
    cfg.thumb_candidates = max(1, int(args.thumb_candidates))
    cfg.thumb_offset_sec = float(args.thumb_offset)
    cfg.thumb_step_sec = float(args.thumb_step)

    ok_count = 0
    fail_count = 0
    skip_count = 0
    for clip_id, entry in clips.items():
        if only_ids and clip_id not in only_ids:
            continue
        output_path = Path(str(entry.get("output_path") or ""))
        if not output_path.exists():
            print(f"[SKIP] {clip_id}: clip.mp4 não encontrado")
            skip_count += 1
            continue
        clip_dir = output_path.parent
        thumb_path = clip_dir / "thumb_base.png"
        prompt_path = clip_dir / "thumb_prompt.txt"
        if not args.force and thumb_path.exists() and prompt_path.exists():
            print(f"[OK]   {clip_id}: thumbnail já existe")
            skip_count += 1
            continue

        # Build clip object from manifest entry + metadata if available
        meta_path = clip_dir / "metadata.json"
        meta = {}
        if meta_path.exists():
            try:
                meta = read_json(meta_path)
            except Exception:
                meta = {}
        clip = Clip(
            id=clip_id,
            category=str(meta.get("category") or entry.get("category") or "unknown"),
            title=str(meta.get("title") or entry.get("title") or clip_id),
            start_sec=float(meta.get("start_sec") or 0.0),
            end_sec=float(meta.get("end_sec") or 0.0),
            hook=str(meta.get("hook") or ""),
            context=str(meta.get("context") or ""),
        )
        res = prepare_thumbnail(
            clip=clip,
            clip_video_path=output_path,
            clip_dir=clip_dir,
            config=cfg,
            video_title=str(video.get("title") or ""),
            url=str(data.get("url") or video.get("webpage_url") or ""),
        )
        if res.ok:
            if meta:
                meta["thumbnail"] = res.to_dict()
                write_clip_metadata(clip_dir, meta)
            entry["thumbnail"] = res.to_dict()
            entry["thumbnail_status"] = "done"
            print(f"[OK]   {clip_id}: {res.thumb_path} (método={res.method}, t={res.selected_time_sec}s)")
            ok_count += 1
        else:
            entry["thumbnail"] = {"ok": False, "error": res.error}
            entry["thumbnail_status"] = "failed"
            print(f"[FAIL] {clip_id}: {res.error}")
            fail_count += 1

    data["clips"] = clips
    data["updated_at"] = __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds")
    write_json_atomic(manifest_path, data)
    print(f"\nResumo thumbs: ok={ok_count} falhos={fail_count} pulados={skip_count}")
    return 0 if fail_count == 0 else 1


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "check":
        return cmd_check()
    if args.command == "parse":
        return cmd_parse(args)
    if args.command == "run":
        return cmd_run(args)
    if args.command == "batch":
        return cmd_batch(args)
    if args.command == "resume":
        return cmd_resume(args)
    if args.command == "thumbs":
        return cmd_thumbs(args)
    parser.print_help()
    return 2
