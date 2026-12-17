from __future__ import annotations

import json
import mimetypes
import re
import subprocess
import sys
import threading
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import shutil
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from cortes.config import RenderConfig
from cortes.models import VideoJob
from cortes.pipeline.runner import JobError, run_job
from cortes.utils.deps import check_all, check_optional, missing_required

ROOT = Path(__file__).resolve().parent
FRONTEND_DIR = ROOT / "frontend"
OUTPUT_DIR = ROOT / "output"
ASSETS_MUSICAS_DIR = ROOT / "assets" / "musicas"
JOBS_DIR = ROOT / "jobs"
HOST = "127.0.0.1"
PORT = 8000
MAX_GEMINI_CHARS = 200_000

_job_lock = threading.Lock()
_jobs: dict[str, dict] = {}


def _json_response(handler: BaseHTTPRequestHandler, status: int, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    origin = handler.headers.get("Origin", "")
    if origin in {"http://127.0.0.1:8000", "http://localhost:8000"}:
        handler.send_header("Access-Control-Allow-Origin", origin)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type")
    handler.end_headers()
    handler.wfile.write(body)


def _error(handler: BaseHTTPRequestHandler, status: int, message: str) -> None:
    _json_response(handler, status, {"error": message})


def _read_json_body(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length", "0") or "0")
    if length < 0:
        raise ValueError("Content-Length inválido.")
    if length > 2_500_000:
        raise ValueError("Corpo da requisição muito grande.")
    raw = handler.rfile.read(length) if length else b""
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        raise ValueError("JSON inválido.") from e
    if not isinstance(data, dict):
        raise ValueError("JSON deve ser um objeto.")
    return data


def _is_youtube_url(url: str) -> bool:
    u = (url or "").strip()
    try:
        p = urlparse(u)
    except Exception:
        return False
    host = (p.netloc or "").lower()
    path = (p.path or "").lower()
    if host not in {"www.youtube.com", "youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}:
        return False
    if host == "youtu.be":
        return len(path.strip("/")) > 0
    return path.startswith("/watch") or path.startswith("/shorts/") or path.startswith("/live/") or path.startswith("/embed/") or path.startswith("/v/")


def _safe_float(value, default: float, min_v: float, max_v: float, name: str) -> float:
    if value is None or value == "":
        return default
    try:
        v = float(value)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"{name} inválido.") from e
    if v < min_v or v > max_v:
        raise ValueError(f"{name} fora da faixa permitida ({min_v}..{max_v}).")
    return v


def _safe_int(value, default: int, min_v: int, max_v: int, name: str) -> int:
    if value is None or value == "":
        return default
    try:
        v = int(value)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"{name} inválido.") from e
    if v < min_v or v > max_v:
        raise ValueError(f"{name} fora da faixa permitida ({min_v}..{max_v}).")
    return v


def _validate_common_payload(data: dict, *, require_gemini: bool) -> dict:
    url = str(data.get("url") or "").strip()
    source_file = str(data.get("source_file") or "").strip()
    gemini_text = str(data.get("gemini_text") or "")
    only = str(data.get("only") or "all").strip().lower() or "all"

    if not url and not source_file:
        raise ValueError("Informe a URL do YouTube ou um source_file local.")
    if url and not _is_youtube_url(url):
        raise ValueError("URL inválida. Use um link do YouTube (watch, shorts ou youtu.be).")
    if source_file:
        sf = Path(source_file).expanduser()
        if not sf.exists() or not sf.is_file():
            raise ValueError("source_file não encontrado no disco.")
    if require_gemini and not gemini_text.strip():
        raise ValueError("gemini_text é obrigatório.")
    if len(gemini_text) > MAX_GEMINI_CHARS:
        raise ValueError(f"gemini_text muito grande (máx. {MAX_GEMINI_CHARS} caracteres).")
    if only not in {"all", "long", "short"}:
        raise ValueError("only deve ser all, long ou short.")

    cfg = RenderConfig()
    cfg.margin_before = _safe_float(data.get("margin_before"), cfg.margin_before, 0.0, 10.0, "margin_before")
    cfg.margin_after = _safe_float(data.get("margin_after"), cfg.margin_after, 0.0, 10.0, "margin_after")
    mode = str(data.get("mode") or cfg.mode).strip().lower()
    if mode not in {"accurate", "fast"}:
        raise ValueError("mode deve ser accurate ou fast.")
    cfg.mode = mode

    short_crop = str(data.get("short_crop") or cfg.short_crop).strip().lower()
    if short_crop not in {"center", "left", "right", "custom", "smart"}:
        raise ValueError("short_crop inválido.")
    cfg.short_crop = short_crop
    cfg.short_crop_x = _safe_float(data.get("crop_x"), cfg.short_crop_x, 0.0, 1.0, "crop_x")

    if bool(data.get("smart_crop")) or short_crop == "smart":
        cfg.smart_crop_enabled = True
        cfg.short_crop = "smart"
    if bool(data.get("no_smart_crop")):
        cfg.smart_crop_enabled = False
        if cfg.short_crop == "smart":
            cfg.short_crop = "center"

    bgm = str(data.get("bgm") or "").strip()
    if bgm:
        if bgm.lower() in {"off", "none", "disabled", "false", "0", ""}:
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
    if bool(data.get("no_bgm")):
        cfg.bgm_enabled = False
    cfg.bgm_dir = str(data.get("bgm_dir") or cfg.bgm_dir)
    cfg.bgm_volume_db = _safe_float(data.get("bgm_volume_db"), cfg.bgm_volume_db, -60.0, 0.0, "bgm_volume_db")

    if bool(data.get("subs")):
        cfg.subs_enabled = True
    if bool(data.get("no_subs")):
        cfg.subs_enabled = False
    cfg.subs_model = str(data.get("subs_model") or cfg.subs_model).strip() or "auto"

    if "no_thumbs" in data:
        cfg.thumbnails_enabled = not bool(data.get("no_thumbs"))
    cfg.thumb_candidates = _safe_int(data.get("thumb_candidates"), cfg.thumb_candidates, 1, 10, "thumb_candidates")
    cfg.thumb_offset_sec = _safe_float(data.get("thumb_offset"), cfg.thumb_offset_sec, 0.0, 30.0, "thumb_offset")
    cfg.thumb_step_sec = _safe_float(data.get("thumb_step"), cfg.thumb_step_sec, 0.5, 30.0, "thumb_step")

    return {
        "url": url,
        "source_file": source_file,
        "gemini_text": gemini_text,
        "only": only,
        "config": cfg,
        "force": bool(data.get("force")),
    }
def _resolve_inside(base: Path, rel: str) -> Path:
    # rel may be URL path like /output/...
    rel = (rel or "").lstrip("/\\")
    candidate = (base / rel).resolve()
    base_resolved = base.resolve()
    try:
        candidate.relative_to(base_resolved)
    except Exception as e:  # noqa: BLE001
        raise PermissionError("Caminho fora do diretório permitido.") from e
    return candidate


def _safe_manifest_path(manifest_value: str) -> Path:
    if not manifest_value:
        raise ValueError("manifest é obrigatório.")
    p = Path(manifest_value)
    if not p.is_absolute():
        p = (ROOT / p).resolve()
    else:
        p = p.resolve()
    try:
        p.relative_to(OUTPUT_DIR.resolve())
    except Exception as e:  # noqa: BLE001
        raise ValueError("manifest deve estar dentro de output/.") from e
    if not p.exists() or not p.is_file() or p.name.lower() != "manifest.json":
        raise ValueError("manifest.json não encontrado em output/.")
    return p


def _job_public(job: dict) -> dict:
    return {
        "job_id": job.get("job_id"),
        "status": job.get("status"),
        "manifest": job.get("manifest", ""),
        "layout": job.get("layout", ""),
        "processed": job.get("processed", 0),
        "skipped": job.get("skipped", 0),
        "failed": job.get("failed", 0),
        "total": job.get("total", 0),
        "errors": job.get("errors", []),
        "warnings": job.get("warnings", []),
        "error": job.get("error", ""),
    }


def _start_job(target, *args) -> str:
    from cortes.utils.subprocessx import clear_cancel
    with _job_lock:
        for j in _jobs.values():
            if j.get("status") == "running":
                raise RuntimeError("RUNNING")
        job_id = uuid.uuid4().hex[:12]
        _jobs[job_id] = {"job_id": job_id, "status": "running", "manifest": "", "layout": "", "processed": 0, "skipped": 0, "failed": 0, "total": 0, "errors": [], "warnings": [], "error": ""}
    clear_cancel()

    def worker():
        try:
            result = target(*args)
            with _job_lock:
                job = _jobs.get(job_id, {})
                if job.get("status") == "cancelled":
                    return
                if isinstance(result, dict) and result.get("cancelled"):
                    job.update({"status": "cancelled", "error": "Cancelado pelo usuário."})
                else:
                    job.update({"status": "done"})
                if isinstance(result, dict):
                    for k in ["manifest", "layout", "processed", "skipped", "failed", "total", "errors", "warnings"]:
                        if k in result:
                            job[k] = result[k]
                _jobs[job_id] = job
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if isinstance(e, JobError):
                msg = str(e)
            with _job_lock:
                job = _jobs.get(job_id, {})
                if job.get("status") == "cancelled":
                    return
                job.update({"status": "failed", "error": msg[:1000]})
                _jobs[job_id] = job

    t = threading.Thread(target=worker, daemon=True, name=f"cortes-job-{job_id}")
    t.start()
    return job_id


def _run_job_payload(data: dict, dry_run: bool) -> dict:
    parsed = _validate_common_payload(data, require_gemini=True)
    job = VideoJob(
        url=parsed["url"],
        gemini_text=parsed["gemini_text"],
        source_file=parsed["source_file"],
        only=parsed["only"],
    )
    return run_job(job, output_base=OUTPUT_DIR, config=parsed["config"], dry_run=dry_run, force=parsed["force"], verbose=False)


def _clips_payload(result: dict) -> list[dict]:
    clips = []
    for c in result.get("clips", []) or []:
        clips.append({
            "id": c.get("id"),
            "category": c.get("category"),
            "title": c.get("title"),
            "start_sec": c.get("start_sec"),
            "end_sec": c.get("end_sec"),
            "duration_sec": c.get("duration_sec"),
            "hook": c.get("hook", ""),
            "context": c.get("context", ""),
            "status": c.get("status", "pending"),
        })
    return clips


def _list_bgm_tracks() -> list[str]:
    exts = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
    if not ASSETS_MUSICAS_DIR.exists():
        return []
    return sorted([p.name for p in ASSETS_MUSICAS_DIR.iterdir() if p.is_file() and p.suffix.lower() in exts])


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00','Z')


def _is_under_root(p: Path) -> bool:
    try:
        p.resolve().relative_to(ROOT.resolve())
        return True
    except Exception:
        return False


def _safe_delete_path(p: Path) -> bool:
    # Only delete files/dirs inside project output root
    try:
        rp = p.resolve()
        rp.relative_to((ROOT / "output").resolve())
    except Exception:
        return False
    if not rp.exists():
        return False
    if rp.is_dir():
        shutil.rmtree(rp, ignore_errors=False)
    else:
        rp.unlink()
    return True


def _files_for_manifest(manifest_path: Path) -> list[dict]:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    clips = data.get("clips", {}) or {}
    items: list[dict] = []
    def rel_url(p: Path) -> str:
        try:
            rp = p.resolve().relative_to(ROOT.resolve())
        except Exception:
            return ""
        return "/" + rp.as_posix()

    for clip_id, entry in clips.items():
        out = str(entry.get("output_path") or "")
        if not out:
            continue
        clip_mp4 = Path(out)
        if not clip_mp4.exists():
            continue
        clip_dir = clip_mp4.parent
        thumb = clip_dir / "thumb_base.png"
        prompt = clip_dir / "thumb_prompt.txt"
        publish = entry.get("publish") if isinstance(entry.get("publish"), dict) else {}
        publish_video = Path(str(publish.get("video") or "")) if publish.get("video") else None
        publish_thumb = Path(str(publish.get("thumb_base.png") or "")) if publish.get("thumb_base.png") else None
        publish_prompt = Path(str(publish.get("thumb_prompt.txt") or "")) if publish.get("thumb_prompt.txt") else None
        items.append({
            "clip_id": clip_id,
            "category": entry.get("category", ""),
            "title": entry.get("title", ""),
            "url": rel_url(clip_mp4),
            "video_url": rel_url(clip_mp4),
            "thumb_url": rel_url(publish_thumb) if publish_thumb and publish_thumb.exists() else (rel_url(thumb) if thumb.exists() else ""),
            "prompt_url": rel_url(publish_prompt) if publish_prompt and publish_prompt.exists() else (rel_url(prompt) if prompt.exists() else ""),
            "status": entry.get("status", ""),
            "output_path": str(clip_mp4),
            "publish_path": str(publish_video) if publish_video and publish_video.exists() else "",
            "publish_url": rel_url(publish_video) if publish_video and publish_video.exists() else "",
            "publish_dir": str((publish_video.parent) if publish_video and publish_video.exists() else (manifest_path.parent / "_publicar")),
        })
    items.sort(key=lambda x: (str(x.get("category")), str(x.get("clip_id"))))
    return items
class Handler(BaseHTTPRequestHandler):
    server_version = "CortesTURBO/0.5b"

    def log_message(self, fmt: str, *args) -> None:  # quieter
        msg = fmt % args
        if "/api/jobs/" in msg and "GET" in msg:
            return
        sys.stdout.write(f"[server] {self.address_string()} - {msg}\n")

    def _send_cors_preflight(self) -> None:
        self.send_response(204)
        origin = self.headers.get("Origin", "")
        if origin in {"http://127.0.0.1:8000", "http://localhost:8000"}:
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send_cors_preflight()

    def _serve_file(self, path: Path, *, download: bool = False) -> None:
        if not path.exists() or not path.is_file():
            return _error(self, 404, "Arquivo não encontrado.")
        ctype, _ = mimetypes.guess_type(str(path))
        ctype = ctype or "application/octet-stream"
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path or "/")
        qs = parse_qs(parsed.query or "")

        if path == "/api/check":
            statuses = check_all()
            optional = check_optional()
            missing = [s.name for s in missing_required(statuses)]
            by = {s.name: s.ok for s in statuses}
            return _json_response(self, 200, {
                "ffmpeg": bool(by.get("ffmpeg")),
                "ffprobe": bool(by.get("ffprobe")),
                "ytdlp": bool(by.get("yt-dlp")),
                "missing": missing,
                "optional": [{"name": s.name, "ok": s.ok, "version": s.version, "error": s.error} for s in optional],
            })

        if path == "/api/bgm":
            return _json_response(self, 200, {"tracks": _list_bgm_tracks()})

        m = re.fullmatch(r"/api/jobs/([a-f0-9]{6,32})", path)
        if m:
            job_id = m.group(1)
            with _job_lock:
                job = _jobs.get(job_id)
                if not job:
                    return _error(self, 404, "Job não encontrado.")
                payload = _job_public(dict(job))

            # Enrich progress from manifest.json while job is running/completed.
            manifest = str(payload.get("manifest") or "")
            mp = Path(manifest) if manifest else None
            if (not mp or not mp.exists()) and payload.get("status") == "running":
                # best effort: pick most recently modified manifest in output/
                try:
                    candidates = sorted(OUTPUT_DIR.glob("*/manifest.json"), key=lambda p: p.stat().st_mtime, reverse=True)
                    if candidates:
                        mp = candidates[0]
                        payload["manifest"] = str(mp)
                        with _job_lock:
                            if job_id in _jobs:
                                _jobs[job_id]["manifest"] = str(mp)
                except Exception:
                    mp = None
            if mp and mp.exists():
                try:
                    data = json.loads(mp.read_text(encoding="utf-8"))
                    clips = data.get("clips", {}) or {}
                    if isinstance(clips, dict) and clips:
                        total = len(clips)
                        done = sum(1 for c in clips.values() if isinstance(c, dict) and c.get("status") == "done")
                        failed = sum(1 for c in clips.values() if isinstance(c, dict) and c.get("status") == "failed")
                        running = sum(1 for c in clips.values() if isinstance(c, dict) and c.get("status") == "running")
                        payload["total"] = total
                        payload["processed"] = done
                        payload["failed"] = failed
                        payload["running"] = running
                except Exception:
                    pass
            return _json_response(self, 200, payload)

        m = re.fullmatch(r"/api/jobs/([a-f0-9]{6,32})/files", path)
        if m:
            job_id = m.group(1)
            with _job_lock:
                job = _jobs.get(job_id)
                if not job:
                    return _error(self, 404, "Job não encontrado.")
                manifest = str(job.get("manifest") or "")
            if not manifest:
                return _json_response(self, 200, [])
            mp = Path(manifest)
            if not mp.exists():
                return _json_response(self, 200, [])
            try:
                files = _files_for_manifest(mp)
            except Exception:
                files = []
            # Frontend expects a plain array; keep compatibility by returning array.
            return _json_response(self, 200, files)

        if path == "/":
            index = FRONTEND_DIR / "index.html"
            if index.exists():
                return self._serve_file(index)
            return _json_response(self, 200, {"ok": True, "service": "CortesTURBO local", "version": "v0.1"})

        if path.startswith("/output/"):
            try:
                rel = path[len("/output/"):]
                fs_path = _resolve_inside(OUTPUT_DIR, rel)
            except PermissionError:
                return _error(self, 403, "Acesso negado.")
            download = qs.get("download", ["0"])[0] in {"1", "true", "yes"}
            return self._serve_file(fs_path, download=download)

        if path.startswith("/frontend/"):
            try:
                rel = path[len("/frontend/"):]
                fs_path = _resolve_inside(FRONTEND_DIR, rel)
            except PermissionError:
                return _error(self, 403, "Acesso negado.")
            return self._serve_file(fs_path)

        # Serve static assets from frontend/ (e.g. /style.css, /app.js)
        if path != "/":
            name = path.lstrip("/")
            if name and "/" not in name and not name.startswith("api"):
                candidate = (FRONTEND_DIR / name).resolve()
                try:
                    candidate.relative_to(FRONTEND_DIR.resolve())
                except Exception:
                    candidate = None
                if candidate and candidate.exists() and candidate.is_file():
                    return self._serve_file(candidate)

        return _error(self, 404, "Rota não encontrada.")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path or "/")
        try:
            data = _read_json_body(self)
        except ValueError as e:
            return _error(self, 400, str(e))

        if path == "/api/parse":
            try:
                result = _run_job_payload(data, dry_run=True)
            except ValueError as e:
                return _error(self, 400, str(e))
            except JobError as e:
                return _error(self, 400, str(e))
            except Exception as e:  # noqa: BLE001
                return _error(self, 500, f"Falha no parse: {e}")
            return _json_response(self, 200, {
                "clips": _clips_payload(result),
                "errors": result.get("errors", []),
                "warnings": result.get("warnings", []),
                "layout": result.get("layout", ""),
                "parsed": result.get("parsed", ""),
            })

        if path == "/api/run":
            try:
                # validate before starting thread
                _validate_common_payload(data, require_gemini=True)
                job_id = _start_job(_run_job_payload, data, False)
            except RuntimeError as e:
                if str(e) == "RUNNING":
                    return _error(self, 409, "Já há um job em execução")
                return _error(self, 500, "Falha ao iniciar job.")
            except ValueError as e:
                return _error(self, 400, str(e))
            except JobError as e:
                return _error(self, 400, str(e))
            return _json_response(self, 202, {"job_id": job_id, "status": "running"})

        if path == "/api/resume":
            try:
                manifest = _safe_manifest_path(str(data.get("manifest") or ""))
            except ValueError as e:
                return _error(self, 400, str(e))
            try:
                manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
            except Exception:
                return _error(self, 400, "manifest.json inválido.")
            video = manifest_data.get("video", {}) or {}
            cfg_dict = manifest_data.get("config", {}) or {}
            cfg = RenderConfig()
            for k, v in cfg_dict.items():
                if hasattr(cfg, k):
                    setattr(cfg, k, v)
            # simple overrides
            only_ids = {s.strip() for s in str(data.get("only") or "").split(",") if s.strip()} or None
            job = VideoJob(
                url=str(manifest_data.get("url") or video.get("webpage_url") or ""),
                gemini_path=str(manifest_data.get("gemini_path") or ""),
                source_file=str(manifest_data.get("source_file") or video.get("source_path") or ""),
                only="all",
            )
            gemini_raw = manifest.parent / "input" / "gemini_raw.txt"
            if (not job.gemini_path or not Path(job.gemini_path).exists()) and gemini_raw.exists():
                job.gemini_path = str(gemini_raw)
            if not job.url and not job.source_file and not job.gemini_path:
                return _error(self, 400, "Manifest sem dados suficientes para retomar.")
            def do_resume():
                return run_job(job, output_base=manifest.parent.parent, config=cfg, dry_run=False, force=bool(data.get("force")), verbose=False, only_ids=only_ids, retry_failed=bool(data.get("retry_failed")), layout_root=manifest.parent)
            try:
                job_id = _start_job(do_resume)
            except RuntimeError as e:
                if str(e) == "RUNNING":
                    return _error(self, 409, "Já há um job em execução")
                return _error(self, 500, "Falha ao iniciar job.")
            return _json_response(self, 202, {"job_id": job_id, "status": "running"})

        if path == "/api/thumbs":
            try:
                manifest = _safe_manifest_path(str(data.get("manifest") or ""))
            except ValueError as e:
                return _error(self, 400, str(e))
            cmd = [sys.executable, "-m", "cortes", "thumbs", "--manifest", str(manifest)]
            only = str(data.get("only") or "").strip()
            if only:
                cmd += ["--only", only]
            if bool(data.get("force")):
                cmd += ["--force"]
            try:
                proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
            except subprocess.TimeoutExpired:
                return _error(self, 500, "Timeout ao gerar thumbnails (10 min).")
            out = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
            return _json_response(self, 200, {"ok": proc.returncode == 0, "output": out[-8000:], "error": "" if proc.returncode == 0 else out[-2000:]})

        if path == "/api/cancel":
            from cortes.utils.subprocessx import terminate_current_process
            killed = terminate_current_process()
            with _job_lock:
                running = [j for j in _jobs.values() if j.get("status") == "running"]
                for j in running:
                    j["status"] = "cancelled"
                    j["error"] = "Cancelado pelo usuário."
                if not running:
                    return _json_response(self, 200, {"ok": True, "message": "Nenhum job em execução.", "killed_process": killed})
            return _json_response(self, 200, {"ok": True, "message": "Job cancelado. Você já pode iniciar outro.", "killed_process": killed})

        if path == "/api/open-path":
            raw = str((data or {}).get("path") or "").strip()
            if not raw:
                return _error(self, 400, "path é obrigatório.")
            try:
                pth = Path(raw)
                if not pth.is_absolute():
                    pth = (ROOT / pth).resolve()
                else:
                    pth = pth.resolve()
                pth.relative_to(ROOT.resolve())
            except Exception:
                return _error(self, 400, "Caminho inválido.")
            if not pth.exists():
                return _error(self, 404, "Caminho não encontrado.")
            try:
                import os
                if os.name == "nt":
                    if pth.is_file():
                        subprocess.Popen(["explorer", "/select,", str(pth)])
                    else:
                        subprocess.Popen(["explorer", str(pth)])
                else:
                    subprocess.Popen(["xdg-open", str(pth)])
            except Exception as e:
                return _error(self, 500, f"Falha ao abrir caminho: {e}")
            return _json_response(self, 200, {"ok": True, "path": str(pth)})

        if path == "/api/delete-clip":
            manifest_raw = str((data or {}).get("manifest") or "").strip()
            clip_id = str((data or {}).get("clip_id") or "").strip()
            if not manifest_raw or not clip_id:
                return _error(self, 400, "manifest e clip_id são obrigatórios.")
            try:
                manifest_path = _safe_manifest_path(manifest_raw)
            except Exception as e:
                return _error(self, 400, str(e))
            try:
                manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                return _error(self, 400, "manifest.json inválido.")
            clips = manifest_data.get("clips", {}) or {}
            entry = clips.get(clip_id)
            if not isinstance(entry, dict):
                return _error(self, 404, "Clip não encontrado no manifest.")

            deleted = []
            errors = []

            # Delete clip output directory (contains mp4/thumb/prompt/metadata/temp)
            out = str(entry.get("output_path") or "")
            if out:
                outp = Path(out)
                clip_dir = outp.parent
                try:
                    if _safe_delete_path(clip_dir):
                        deleted.append(str(clip_dir))
                except Exception as e:
                    errors.append(f"Falha ao apagar pasta do clip: {e}")

            # Delete publish copies
            publish = entry.get("publish") if isinstance(entry.get("publish"), dict) else {}
            for key in ["video", "thumb_base.png", "thumb_prompt.txt", "metadata"]:
                pval = str(publish.get(key) or "").strip()
                if not pval:
                    continue
                pp = Path(pval)
                try:
                    if pp.exists() and _safe_delete_path(pp):
                        deleted.append(str(pp))
                except Exception as e:
                    errors.append(f"Falha ao apagar publish ({key}): {e}")

            # Also remove common publish sidecars if present
            pub_video = str(publish.get("video") or "")
            if pub_video:
                pv = Path(pub_video)
                for extra in [pv.with_suffix(".thumb.png"), pv.with_suffix(".thumb_prompt.txt"), pv.with_suffix(".metadata.json")]:
                    try:
                        if extra.exists() and _safe_delete_path(extra):
                            deleted.append(str(extra))
                    except Exception:
                        pass

            # Update manifest entry (keep history)
            entry["status"] = "deleted"
            entry["deleted_at"] = now_iso()
            entry["output_path"] = ""
            entry["publish"] = {}
            entry["thumbnail"] = entry.get("thumbnail") or {}
            clips[clip_id] = entry
            manifest_data["clips"] = clips
            manifest_data["updated_at"] = now_iso()
            try:
                atomic = manifest_path.with_suffix(".json.tmp")
                atomic.write_text(json.dumps(manifest_data, ensure_ascii=False, indent=2), encoding="utf-8")
                atomic.replace(manifest_path)
            except Exception as e:
                return _error(self, 500, f"Falha ao atualizar manifest: {e}")

            return _json_response(self, 200, {"ok": True, "clip_id": clip_id, "deleted": deleted, "errors": errors})

        return _error(self, 404, "Rota não encontrada.")

def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    statuses = check_all()
    missing = [s.name for s in missing_required(statuses)]
    print(f"CortesTURBO local em http://{HOST}:{PORT}")
    for s in statuses:
        mark = "OK" if s.ok else "FALTA"
        print(f"- {s.name}: {mark}")
    if missing:
        print(f"Aviso: dependências faltando: {', '.join(missing)}")
    print("Pressione Ctrl+C para parar.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrando servidor...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
