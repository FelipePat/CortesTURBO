from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from ..config import RenderConfig
from ..models import VideoJob
from ..utils.fs import read_json
from .runner import run_job


def load_queue(path: Path) -> list[dict[str, Any]]:
    data = read_json(path)
    if isinstance(data, dict) and "jobs" in data:
        jobs = data["jobs"]
    else:
        jobs = data
    if not isinstance(jobs, list):
        raise ValueError("Fila inválida: esperado JSON com lista de jobs (ou objeto com chave 'jobs').")
    out: list[dict[str, Any]] = []
    for item in jobs:
        if not isinstance(item, dict):
            raise ValueError("Cada item da fila deve ser um objeto JSON.")
        out.append(item)
    return out


def run_queue(
    queue_path: Path,
    output_base: Path,
    default_config: RenderConfig,
    *,
    dry_run: bool = False,
    force: bool = False,
    verbose: bool = False,
) -> dict[str, Any]:
    items = load_queue(queue_path)
    results: list[dict[str, Any]] = []
    failed_jobs = 0

    for i, item in enumerate(items, start=1):
        url = str(item.get("url") or "").strip()
        gemini = str(item.get("gemini") or item.get("gemini_path") or "").strip()
        source_file = str(item.get("source_file") or "").strip()
        only = str(item.get("only") or "all").strip().lower()
        if only not in {"all", "long", "short"}:
            only = "all"

        cfg = RenderConfig(**asdict(default_config))
        # per-job overrides
        for key in ["margin_before", "margin_after", "mode", "short_crop", "short_crop_x", "video_encoder", "video_preset", "video_crf"]:
            if key in item and item[key] is not None:
                setattr(cfg, key, item[key])
        cfg.margin_before = float(cfg.margin_before)
        cfg.margin_after = float(cfg.margin_after)
        cfg.short_crop_x = float(cfg.short_crop_x)
        cfg.video_crf = int(cfg.video_crf)

        job = VideoJob(url=url, gemini_path=gemini, source_file=source_file, only=only)  # type: ignore[arg-type]
        print(f"\n=== JOB {i}/{len(items)} ===")
        print(f"URL: {url or source_file}")
        try:
            res = run_job(job, output_base=output_base, config=cfg, dry_run=dry_run, force=force, verbose=verbose)
            res["job_index"] = i
            res["url"] = url
            results.append(res)
            if int(res.get("failed", 0)) > 0:
                failed_jobs += 1
        except Exception as e:  # noqa: BLE001
            failed_jobs += 1
            results.append({"job_index": i, "url": url, "error": str(e), "failed": 1})
            print(f"ERRO no job {i}: {e}")

    return {"total_jobs": len(items), "failed_jobs": failed_jobs, "results": results}
