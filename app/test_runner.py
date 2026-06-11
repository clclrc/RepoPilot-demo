from __future__ import annotations

from pathlib import Path

from app.config import AppConfig
from app.state import CommandResult, Plan
from app.tools.command_tools import run_command

__test__ = False


class TestRunner:
    def __init__(self, config: AppConfig):
        self._config = config

    def run(self, repo_path: Path, plan: Plan, explicit_command: str | None) -> CommandResult:
        command = explicit_command or plan.validation_command or "pytest"
        return run_command(command, str(repo_path), self._config.command_timeout)
