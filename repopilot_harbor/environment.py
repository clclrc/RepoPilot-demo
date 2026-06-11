from __future__ import annotations

import asyncio
import json
from pathlib import Path

from harbor.environments.base import ExecResult
from harbor.environments.docker.docker import (
    DockerEnvironment,
    _sanitize_docker_compose_project_name,
)


class RepoPilotDockerEnvironment(DockerEnvironment):
    """Docker environment wrapper that can force Harbor tasks onto amd64."""

    def __init__(
        self,
        *args,
        docker_platform: str = "linux/amd64",
        **kwargs,
    ):
        self._docker_platform = docker_platform.strip() or None
        self._platform_compose_path: Path | None = None
        super().__init__(*args, **kwargs)
        if self._docker_platform:
            self._platform_compose_path = self._write_platform_compose_file()

    @property
    def _docker_compose_paths(self) -> list[Path]:
        paths = list(super()._docker_compose_paths)
        if self._platform_compose_path is not None:
            paths.append(self._platform_compose_path)
        return paths

    def _write_platform_compose_file(self) -> Path:
        compose = {
            "services": {
                "main": {
                    "platform": self._docker_platform,
                }
            }
        }
        path = self.trial_paths.trial_dir / "docker-compose-platform.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(compose, indent=2) + "\n", encoding="utf-8")
        return path

    async def _run_docker_build_command(self, timeout_sec: int | None = None) -> ExecResult:
        command = [
            "docker",
            "build",
            "--platform",
            self._docker_platform,
            "--tag",
            self._env_vars.main_image_name,
            "--file",
            str(self._dockerfile_path.resolve().absolute()),
            str(self.environment_dir.resolve().absolute()),
        ]

        process = await asyncio.create_subprocess_exec(
            *command,
            env=self._env_vars.to_env_dict(include_os_env=True),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )

        try:
            if timeout_sec:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    process.communicate(), timeout=timeout_sec
                )
            else:
                stdout_bytes, stderr_bytes = await process.communicate()
        except asyncio.TimeoutError:
            process.terminate()
            try:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    process.communicate(), timeout=5
                )
            except asyncio.TimeoutError:
                process.kill()
                stdout_bytes, stderr_bytes = await process.communicate()
            raise RuntimeError(f"Command timed out after {timeout_sec} seconds")

        stdout = stdout_bytes.decode(errors="replace") if stdout_bytes else None
        stderr = stderr_bytes.decode(errors="replace") if stderr_bytes else None
        result = ExecResult(
            stdout=stdout,
            stderr=stderr,
            return_code=process.returncode or 0,
        )
        if result.return_code != 0:
            raise RuntimeError(
                f"Docker build command failed for environment {self.environment_name}. "
                f"Command: {' '.join(command)}. "
                f"Return code: {result.return_code}. "
                f"Stdout: {result.stdout}. "
                f"Stderr: {result.stderr}. "
            )
        return result

    async def _run_docker_compose_command(
        self, command: list[str], check: bool = True, timeout_sec: int | None = None
    ) -> ExecResult:
        if not self._docker_platform:
            return await super()._run_docker_compose_command(
                command, check=check, timeout_sec=timeout_sec
            )

        full_command = [
            "docker",
            "compose",
            "--project-name",
            _sanitize_docker_compose_project_name(self.session_id),
            "--project-directory",
            str(self.environment_dir.resolve().absolute()),
        ]
        for path in self._docker_compose_paths:
            full_command.extend(["-f", str(path.resolve().absolute())])
        full_command.extend(command)

        env = self._env_vars.to_env_dict(include_os_env=True)
        env["DOCKER_DEFAULT_PLATFORM"] = self._docker_platform
        if self._compose_task_env:
            env.update(self._compose_task_env)
        if self._persistent_env:
            env.update(self._persistent_env)
        if self._windows_container_name:
            env["HARBOR_CONTAINER_NAME"] = self._windows_container_name

        process = await asyncio.create_subprocess_exec(
            *full_command,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )

        try:
            if timeout_sec:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    process.communicate(), timeout=timeout_sec
                )
            else:
                stdout_bytes, stderr_bytes = await process.communicate()
        except asyncio.TimeoutError:
            process.terminate()
            try:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    process.communicate(), timeout=5
                )
            except asyncio.TimeoutError:
                process.kill()
                stdout_bytes, stderr_bytes = await process.communicate()
            raise RuntimeError(f"Command timed out after {timeout_sec} seconds")

        stdout = stdout_bytes.decode(errors="replace") if stdout_bytes else None
        stderr = stderr_bytes.decode(errors="replace") if stderr_bytes else None
        result = ExecResult(
            stdout=stdout,
            stderr=stderr,
            return_code=process.returncode or 0,
        )

        if check and result.return_code != 0:
            raise RuntimeError(
                f"Docker compose command failed for environment {self.environment_name}. "
                f"Command: {' '.join(full_command)}. "
                f"Return code: {result.return_code}. "
                f"Stdout: {result.stdout}. "
                f"Stderr: {result.stderr}. "
            )

        return result

    async def start(self, force_build: bool):
        if self._mounts_json:
            self._mounts_compose_path = self._write_mounts_compose_file()

        self._use_prebuilt = not force_build and self.task_env_config.docker_image
        self._validate_daemon_mode()

        if not self._use_prebuilt:
            lock = self._image_build_locks.setdefault(
                self.environment_name, asyncio.Lock()
            )
            async with lock:
                if self._docker_platform and not self._uses_compose:
                    await self._run_docker_build_command()
                    self._env_vars.prebuilt_image_name = self._env_vars.main_image_name
                    self._use_prebuilt = True
                else:
                    await self._run_docker_compose_command(["build"])

        image_to_check = (
            self._env_vars.prebuilt_image_name
            if self._use_prebuilt
            else self._env_vars.main_image_name
        )
        if image_to_check:
            await self._validate_image_os(image_to_check)

        try:
            await self._run_docker_compose_command(["down", "--remove-orphans"])
        except RuntimeError:
            pass

        await self._run_docker_compose_command(["up", "--detach", "--wait"])

        if not self._is_windows_container:
            await self.exec(
                f"chmod 777 {self._env_paths.agent_dir} {self._env_paths.verifier_dir}"
            )
