from __future__ import annotations

import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class CmdResult:
    cmd: list[str]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def output(self) -> str:
        parts = [self.stdout.strip(), self.stderr.strip()]
        return "\n".join([p for p in parts if p]).strip()


_current_proc_lock = threading.Lock()
_current_proc: subprocess.Popen[str] | None = None
_cancel_lock = threading.Lock()
_cancel_requested = False


def set_current_process(proc: subprocess.Popen[str] | None) -> None:
    global _current_proc
    with _current_proc_lock:
        _current_proc = proc


def get_current_process() -> subprocess.Popen[str] | None:
    with _current_proc_lock:
        return _current_proc


def request_cancel() -> None:
    global _cancel_requested
    with _cancel_lock:
        _cancel_requested = True


def clear_cancel() -> None:
    global _cancel_requested
    with _cancel_lock:
        _cancel_requested = False


def is_cancelled() -> bool:
    with _cancel_lock:
        return _cancel_requested


def terminate_current_process() -> bool:
    request_cancel()
    proc = get_current_process()
    if proc is None:
        return False
    try:
        if proc.poll() is None:
            # Windows: kill process tree for ffmpeg
            try:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, text=True, timeout=10)
            except Exception:
                proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        return True
    except Exception:
        try:
            proc.kill()
        except Exception:
            return False
        return True


def run_cmd(cmd: list[str], cwd: Path | None = None, timeout: int | None = None) -> CmdResult:
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
    )
    set_current_process(proc)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        return CmdResult(cmd=cmd, returncode=124, stdout=stdout or "", stderr=(stderr or "") + "\nTimeout")
    finally:
        set_current_process(None)
    return CmdResult(cmd=cmd, returncode=proc.returncode, stdout=stdout or "", stderr=stderr or "")
