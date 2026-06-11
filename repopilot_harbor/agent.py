from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import textwrap
from pathlib import Path, PurePosixPath

from harbor.agents.base import BaseAgent
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from harbor.models.trial.paths import EnvironmentPaths


REPOPILOT_RUNNER = textwrap.dedent(
    """
    from __future__ import annotations

    import argparse
    import json
    import sys
    from dataclasses import asdict, is_dataclass
    from pathlib import Path

    from app.config import ConfigError, load_config
    from app.failure_analyzer import FailureAnalyzer
    from app.llm.client import LLMClient
    from app.workflow import RepoPilotWorkflow


    def _to_jsonable(value):
        if value is None:
            return None
        if is_dataclass(value):
            return asdict(value)
        if hasattr(value, "model_dump"):
            return value.model_dump()
        return value


    def build_parser() -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(description="Run RepoPilot inside a Harbor task environment.")
        parser.add_argument("--repo", required=True, help="Target repository path inside the task environment.")
        parser.add_argument("--instruction-file", required=True, help="Path to the Harbor instruction.md file.")
        parser.add_argument("--command", required=True, help="Validation command wrapper used by RepoPilot.")
        parser.add_argument("--output-json", required=True, help="Path to write structured RepoPilot metadata.")
        parser.add_argument(
            "--agent-mode",
            choices=["single", "multi_v1", "multi_v2_critic"],
            default="single",
            help="RepoPilot execution mode.",
        )
        parser.add_argument("--disable-memory", action="store_true", help="Disable RepoPilot memory for this run.")
        return parser


    def main() -> int:
        parser = build_parser()
        args = parser.parse_args()
        output_path = Path(args.output_json)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            instruction = Path(args.instruction_file).read_text(encoding="utf-8")
            config = load_config()
            llm_client = LLMClient(config)
            workflow = RepoPilotWorkflow(
                config,
                llm_client,
                use_memory=not args.disable_memory,
                agent_mode=args.agent_mode,
            )
            state = workflow.run(
                args.repo,
                instruction,
                explicit_command=args.command,
                dry_run=False,
            )
            failure_summary = FailureAnalyzer().summarize(state.command_result)
            payload = {
                "status": "ok",
                "agent_mode": state.agent_mode,
                "disable_memory": args.disable_memory,
                "task_type": state.task_type,
                "final_summary": state.final_summary,
                "selected_files": state.selected_files,
                "modified_files": list(state.patch_result.files if state.patch_result is not None else []),
                "validation_command": state.command_result.command if state.command_result is not None else args.command,
                "validation_exit_code": state.command_result.exit_code if state.command_result is not None else None,
                "validation_timed_out": state.command_result.timed_out if state.command_result is not None else None,
                "validation_duration_seconds": (
                    state.command_result.duration_seconds if state.command_result is not None else None
                ),
                "initial_validation_exit_code": (
                    state.initial_command_result.exit_code if state.initial_command_result is not None else None
                ),
                "patch_attempts": state.patch_attempts,
                "retry_count": state.retry_count,
                "memory_matches": state.memory_matches,
                "memory_entries_used": state.memory_entries_used,
                "memory_influence_stages": state.memory_influence_stages,
                "failure_summary": _to_jsonable(failure_summary),
            }
            output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
            print(state.final_summary)
            return 0
        except (ConfigError, FileNotFoundError, NotADirectoryError, json.JSONDecodeError) as exc:
            payload = {"status": "error", "error": str(exc)}
            output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
            print(f"[RepoPilot Error] {exc}", file=sys.stderr)
            return 1
        except Exception as exc:
            payload = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
            output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
            print(f"[RepoPilot Error] {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1


    if __name__ == "__main__":
        raise SystemExit(main())
    """
).strip() + "\n"


CCBENCH_VALIDATE_WRAPPER = textwrap.dedent(
    """
    from __future__ import annotations

    import argparse
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path

    REWARD_PATH = Path("/logs/verifier/reward.txt")


    def _sync_repo(source: Path, target: Path) -> None:
        target.mkdir(parents=True, exist_ok=True)
        for child in target.iterdir():
            if child.is_symlink() or child.is_file():
                child.unlink()
            else:
                shutil.rmtree(child)
        for child in source.iterdir():
            destination = target / child.name
            if child.is_symlink():
                destination.symlink_to(child.resolve())
            elif child.is_dir():
                shutil.copytree(child, destination, symlinks=True)
            else:
                shutil.copy2(child, destination)


    def build_parser() -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(description="Validate a CCBench task from an arbitrary RepoPilot cwd.")
        parser.add_argument("--workspace", required=True, help="Canonical in-container task workspace, usually /app.")
        parser.add_argument("--test-script", required=True, help="CCBench verifier test script path, usually /tests/test.sh.")
        return parser


    def main() -> int:
        parser = build_parser()
        args = parser.parse_args()
        source_repo = Path.cwd().resolve()
        workspace = Path(args.workspace).resolve()
        test_script = Path(args.test_script)
        restore_root = None
        restore_source = source_repo
        if source_repo == workspace:
            restore_root = Path(tempfile.mkdtemp(prefix="repopilot_ccbench_restore_"))
            restore_source = restore_root / workspace.name
            shutil.copytree(workspace, restore_source, symlinks=True)
        if source_repo != workspace:
            _sync_repo(source_repo, workspace)
        try:
            REWARD_PATH.unlink(missing_ok=True)
            completed = subprocess.run(
                ["bash", str(test_script)],
                cwd=str(workspace),
                check=False,
            )
            if completed.returncode != 0:
                return completed.returncode
            reward = REWARD_PATH.read_text(encoding="utf-8").strip() if REWARD_PATH.exists() else ""
            return 0 if reward == "1" else 1
        finally:
            if restore_source.exists():
                _sync_repo(restore_source, workspace)
            if restore_root is not None:
                shutil.rmtree(restore_root, ignore_errors=True)


    if __name__ == "__main__":
        raise SystemExit(main())
    """
).strip() + "\n"


class RepoPilotHarborAgent(BaseAgent):
    """Run RepoPilot as a Harbor custom agent against a Harbor task environment."""

    SUPPORTS_WINDOWS: bool = False

    DEFAULT_BASE_URL = "https://api.siliconflow.cn/v1"
    DEFAULT_MODEL = "Qwen/Qwen3-Coder-30B-A3B-Instruct"
    DEFAULT_COMMAND_TIMEOUT = "900"
    DEFAULT_LLM_TIMEOUT = "1200"
    DEFAULT_MAX_FILE_LINES = "200"
    DEFAULT_MAX_SEARCH_HITS = "20"

    @staticmethod
    def name() -> str:
        return "repopilot"

    def __init__(
        self,
        logs_dir: Path,
        model_name: str | None = None,
        logger=None,
        extra_env: dict[str, str] | None = None,
        agent_mode: str = "single",
        disable_memory: bool = False,
        remote_root: str = "/tmp/repopilot-src",
        remote_support_dir: str = "/tmp/repopilot-support",
        **kwargs,
    ):
        super().__init__(logs_dir=logs_dir, model_name=model_name, logger=logger, **kwargs)
        self._repo_root = Path(__file__).resolve().parents[1]
        self._extra_env = dict(extra_env or {})
        self._agent_mode = agent_mode
        self._disable_memory = disable_memory
        self._remote_root = PurePosixPath(remote_root)
        self._remote_support_dir = PurePosixPath(remote_support_dir)
        self._python_cmd = "python3"

    def version(self) -> str | None:
        try:
            return subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=self._repo_root,
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        except Exception:
            return "local"

    @property
    def _remote_runner_path(self) -> PurePosixPath:
        return self._remote_root / "run_repopilot.py"

    @property
    def _remote_validation_wrapper_path(self) -> PurePosixPath:
        return self._remote_root / "support" / "ccbench_validate.py"

    @property
    def _remote_instruction_path(self) -> PurePosixPath:
        return EnvironmentPaths.agent_dir / "instruction.md"

    @property
    def _remote_result_json_path(self) -> PurePosixPath:
        return EnvironmentPaths.agent_dir / "repopilot-result.json"

    @property
    def _remote_log_path(self) -> PurePosixPath:
        return EnvironmentPaths.agent_dir / "repopilot.txt"

    @property
    def _remote_marker_path(self) -> PurePosixPath:
        return EnvironmentPaths.agent_dir / "repopilot-agent.json"

    def _bundle_dir(self) -> Path:
        return self.logs_dir / "__repopilot_bundle"

    def _build_bundle(self) -> Path:
        bundle_dir = self._bundle_dir()
        if bundle_dir.exists():
            shutil.rmtree(bundle_dir)
        bundle_dir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self._repo_root / "app", bundle_dir / "app")
        shutil.copytree(self._repo_root / "memory", bundle_dir / "memory")
        shutil.copy2(self._repo_root / "requirements.txt", bundle_dir / "requirements.txt")
        support_dir = bundle_dir / "support"
        support_dir.mkdir(parents=True, exist_ok=True)
        (bundle_dir / "run_repopilot.py").write_text(REPOPILOT_RUNNER, encoding="utf-8")
        (support_dir / "ccbench_validate.py").write_text(
            CCBENCH_VALIDATE_WRAPPER,
            encoding="utf-8",
        )
        (bundle_dir / ".env").write_text(self._render_env_file(), encoding="utf-8")
        return bundle_dir

    def _env_value(self, name: str, default: str | None = None) -> str | None:
        if name in self._extra_env and self._extra_env[name]:
            return self._extra_env[name]
        value = os.environ.get(name, "")
        if value:
            return value
        return default

    def _render_env_file(self) -> str:
        api_key = self._env_value("SILICONFLOW_API_KEY")
        if not api_key:
            raise RuntimeError(
                "RepoPilot Harbor adapter requires SILICONFLOW_API_KEY. "
                "Pass it via harbor --ae SILICONFLOW_API_KEY=... or export it before running harbor."
            )
        values = {
            "SILICONFLOW_API_KEY": api_key,
            "SILICONFLOW_BASE_URL": self._env_value("SILICONFLOW_BASE_URL", self.DEFAULT_BASE_URL),
            "SILICONFLOW_MODEL": self._env_value("SILICONFLOW_MODEL", self.DEFAULT_MODEL),
            "REPILOT_MAX_FILE_LINES": self._env_value(
                "REPILOT_MAX_FILE_LINES",
                self.DEFAULT_MAX_FILE_LINES,
            ),
            "REPILOT_MAX_SEARCH_HITS": self._env_value(
                "REPILOT_MAX_SEARCH_HITS",
                self.DEFAULT_MAX_SEARCH_HITS,
            ),
            "REPILOT_COMMAND_TIMEOUT": self._env_value(
                "REPILOT_COMMAND_TIMEOUT",
                self.DEFAULT_COMMAND_TIMEOUT,
            ),
            "REPILOT_LLM_TIMEOUT": self._env_value(
                "REPILOT_LLM_TIMEOUT",
                self.DEFAULT_LLM_TIMEOUT,
            ),
        }
        return "".join(f"{key}={value}\n" for key, value in values.items() if value is not None)

    async def _ensure_prerequisites(self, environment: BaseEnvironment) -> None:
        command = textwrap.dedent(
            """
            set -e
            has_cmd() { command -v "$1" >/dev/null 2>&1; }
            install_pkgs() {
              if has_cmd apt-get; then
                apt-get update
                apt-get install -y "$@"
              elif has_cmd apk; then
                apk add --no-cache "$@"
              elif has_cmd dnf; then
                dnf install -y "$@"
              elif has_cmd yum; then
                yum install -y "$@"
              elif has_cmd zypper; then
                zypper --non-interactive install "$@"
              else
                echo "No supported package manager found for installing: $*" >&2
                exit 1
              fi
            }

            if ! has_cmd bash; then
              install_pkgs bash
            fi

            if ! has_cmd tar; then
              install_pkgs tar
            fi

            PY_CMD=""
            if has_cmd python3; then
              PY_CMD="python3"
            elif has_cmd python; then
              PY_CMD="python"
            else
              if has_cmd apt-get; then
                install_pkgs python3
              elif has_cmd apk; then
                install_pkgs python3 py3-pip
              else
                install_pkgs python3
              fi
              PY_CMD="python3"
            fi

            NEEDS_MODERN_PYTHON=1
            if "$PY_CMD" - <<'PY' >/dev/null 2>&1
import sys
raise SystemExit(0 if sys.version_info >= (3, 10) else 1)
PY
            then
              NEEDS_MODERN_PYTHON=0
            fi

            if [ "$NEEDS_MODERN_PYTHON" -eq 1 ]; then
              if ! has_cmd curl; then
                if has_cmd apt-get; then
                  install_pkgs curl ca-certificates
                elif has_cmd apk; then
                  install_pkgs curl ca-certificates
                else
                  install_pkgs curl
                fi
              fi

              if has_cmd uv; then
                UV_CMD="$(command -v uv)"
              else
                curl -LsSf https://astral.sh/uv/install.sh | sh
                UV_CMD="$HOME/.local/bin/uv"
              fi

              "$UV_CMD" python install 3.12
              PY_CMD="$("$UV_CMD" python find 3.12)"
            fi

            printf '%s' "$PY_CMD" > /tmp/repopilot-python-cmd
            "$PY_CMD" --version
            """
        ).strip()
        await environment.exec(command=command, user="root")
        probe = await environment.exec(command="cat /tmp/repopilot-python-cmd")
        self._python_cmd = (probe.stdout or "python3").strip() or "python3"

    async def setup(self, environment: BaseEnvironment) -> None:
        await self._ensure_prerequisites(environment)
        bundle_dir = self._build_bundle()
        task_dir = environment.environment_dir.parent
        tests_dir = task_dir / "tests"

        await environment.exec(
            command=(
                f"rm -rf {self._remote_root.as_posix()} {self._remote_support_dir.as_posix()} /tests && "
                f"mkdir -p {self._remote_root.as_posix()} /tests"
            ),
            user="root",
        )
        await environment.upload_dir(
            source_dir=bundle_dir,
            target_dir=self._remote_root.as_posix(),
        )
        if tests_dir.exists():
            await environment.upload_dir(
                source_dir=tests_dir,
                target_dir=EnvironmentPaths.tests_dir.as_posix(),
            )
        await environment.exec(
            command=(
                f"chmod -R a+rwX {self._remote_root.as_posix()} {EnvironmentPaths.tests_dir.as_posix()}"
            ),
            user="root",
        )

    def _write_instruction_artifacts(self, instruction: str) -> None:
        (self.logs_dir / "instruction.md").write_text(instruction, encoding="utf-8")
        marker_payload = {
            "agent": self.name(),
            "version": self.version(),
            "agent_mode": self._agent_mode,
            "disable_memory": self._disable_memory,
            "remote_root": self._remote_root.as_posix(),
        }
        (self.logs_dir / "repopilot-agent.json").write_text(
            json.dumps(marker_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _read_result_payload(self) -> dict[str, object] | None:
        result_path = self.logs_dir / "repopilot-result.json"
        if not result_path.exists():
            return None
        try:
            return json.loads(result_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {"status": "error", "error": "Could not parse repopilot-result.json"}

    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        self._write_instruction_artifacts(instruction)
        workdir_result = await environment.exec("pwd")
        workspace = (workdir_result.stdout or "").strip() or "/app"
        validation_command = " ".join(
            [
                shlex.quote(self._python_cmd),
                shlex.quote(self._remote_validation_wrapper_path.as_posix()),
                "--workspace",
                shlex.quote(workspace),
                "--test-script",
                shlex.quote(f"{EnvironmentPaths.tests_dir.as_posix()}/test.sh"),
            ]
        )
        runner_args = [
            shlex.quote(self._python_cmd),
            shlex.quote(self._remote_runner_path.as_posix()),
            "--repo",
            shlex.quote(workspace),
            "--instruction-file",
            shlex.quote(self._remote_instruction_path.as_posix()),
            "--command",
            shlex.quote(validation_command),
            "--output-json",
            shlex.quote(self._remote_result_json_path.as_posix()),
            "--agent-mode",
            shlex.quote(self._agent_mode),
        ]
        if self._disable_memory:
            runner_args.append("--disable-memory")
        shell_command = (
            f"cd {shlex.quote(self._remote_root.as_posix())} && "
            + " ".join(runner_args)
            + f" 2>&1 | tee {shlex.quote(self._remote_log_path.as_posix())}"
        )

        result = await environment.exec(
            command=f"bash -lc {shlex.quote('set -o pipefail; ' + shell_command)}",
            env={"PYTHONUNBUFFERED": "1"},
        )
        payload = self._read_result_payload()
        if payload is not None:
            context.metadata = payload
        if result.return_code != 0:
            error_message = (
                payload.get("error") if isinstance(payload, dict) and payload.get("error") else "RepoPilot execution failed"
            )
            raise RuntimeError(str(error_message))
