from __future__ import annotations

import os
import subprocess
import sys
import time

from app.state import CommandResult


def _build_command_env() -> dict[str, str]:
    env = os.environ.copy()
    python_bin_dir = os.path.dirname(sys.executable)
    current_path = env.get("PATH", "")
    path_parts = [part for part in current_path.split(os.pathsep) if part]
    if python_bin_dir not in path_parts:
        env["PATH"] = os.pathsep.join([python_bin_dir, *path_parts])
    return env


def _coerce_stream(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def run_command(cmd: str, cwd: str, timeout: int) -> CommandResult:
    started = time.time()
    try:
        completed = subprocess.run(
            cmd,
            cwd=cwd,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=_build_command_env(),
        )
        return CommandResult(
            command=cmd,
            cwd=cwd,
            exit_code=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
            duration_seconds=time.time() - started,
            timed_out=False,
        )
    except subprocess.TimeoutExpired as exc:
        stderr = _coerce_stream(exc.stderr)
        return CommandResult(
            command=cmd,
            cwd=cwd,
            exit_code=124,
            stdout=_coerce_stream(exc.stdout),
            stderr=stderr + "\nCommand timed out.",
            duration_seconds=time.time() - started,
            timed_out=True,
        )
