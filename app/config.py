from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


DEFAULT_BASE_URL = "https://api.siliconflow.cn/v1"
DEFAULT_MODEL = "Qwen/Qwen3-Coder-30B-A3B-Instruct"
DEFAULT_MAX_FILE_LINES = 200
DEFAULT_MAX_SEARCH_HITS = 20
DEFAULT_COMMAND_TIMEOUT = 120
DEFAULT_LLM_TIMEOUT = 300


class ConfigError(RuntimeError):
    """Raised when RepoPilot configuration is invalid."""


@dataclass(slots=True)
class AppConfig:
    root_dir: Path
    siliconflow_api_key: str
    siliconflow_base_url: str
    siliconflow_model: str
    max_file_lines: int
    max_search_hits: int
    command_timeout: int
    llm_timeout: int = DEFAULT_LLM_TIMEOUT


def _parse_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer in the configured env file.") from exc


def _load_dotenv(env_path: Path) -> None:
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"").strip("'")
        os.environ.setdefault(key, value)


def _resolve_env_path(root_dir: Path) -> Path:
    override = os.getenv("REPOPILOT_ENV_FILE", "").strip()
    if not override:
        return root_dir / ".env"
    return Path(override).expanduser().resolve()


def load_config() -> AppConfig:
    root_dir = Path(__file__).resolve().parents[1]
    env_path = _resolve_env_path(root_dir)
    if not env_path.exists():
        raise ConfigError(
            f"Missing env file at {env_path}. Copy .env.example to .env or set REPOPILOT_ENV_FILE."
        )

    _load_dotenv(env_path)
    api_key = os.getenv("SILICONFLOW_API_KEY", "").strip()
    if not api_key:
        raise ConfigError("SILICONFLOW_API_KEY is required in the configured env file.")

    return AppConfig(
        root_dir=root_dir,
        siliconflow_api_key=api_key,
        siliconflow_base_url=os.getenv("SILICONFLOW_BASE_URL", DEFAULT_BASE_URL).strip(),
        siliconflow_model=os.getenv("SILICONFLOW_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
        max_file_lines=_parse_int("REPILOT_MAX_FILE_LINES", DEFAULT_MAX_FILE_LINES),
        max_search_hits=_parse_int("REPILOT_MAX_SEARCH_HITS", DEFAULT_MAX_SEARCH_HITS),
        command_timeout=_parse_int("REPILOT_COMMAND_TIMEOUT", DEFAULT_COMMAND_TIMEOUT),
        llm_timeout=_parse_int("REPILOT_LLM_TIMEOUT", DEFAULT_LLM_TIMEOUT),
    )
