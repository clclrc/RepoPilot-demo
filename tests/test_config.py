from __future__ import annotations

from pathlib import Path

import pytest

from app.config import ConfigError, load_config


def test_load_config_requires_env_file(monkeypatch):
    monkeypatch.delenv("SILICONFLOW_API_KEY", raising=False)
    monkeypatch.delenv("REPOPILOT_ENV_FILE", raising=False)
    monkeypatch.chdir(Path(__file__).resolve().parents[1])
    env_path = Path(__file__).resolve().parents[1] / ".env"
    backup = env_path.read_text(encoding="utf-8") if env_path.exists() else None
    if env_path.exists():
        env_path.unlink()
    try:
        with pytest.raises(ConfigError):
            load_config()
    finally:
        if backup is not None:
            env_path.write_text(backup, encoding="utf-8")


def test_load_config_reads_llm_timeout_from_env_file(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    env_path = root / ".env"
    backup = env_path.read_text(encoding="utf-8") if env_path.exists() else None
    monkeypatch.delenv("REPOPILOT_ENV_FILE", raising=False)
    monkeypatch.delenv("SILICONFLOW_API_KEY", raising=False)
    monkeypatch.delenv("SILICONFLOW_BASE_URL", raising=False)
    monkeypatch.delenv("SILICONFLOW_MODEL", raising=False)
    monkeypatch.delenv("REPILOT_MAX_FILE_LINES", raising=False)
    monkeypatch.delenv("REPILOT_MAX_SEARCH_HITS", raising=False)
    monkeypatch.delenv("REPILOT_COMMAND_TIMEOUT", raising=False)
    monkeypatch.delenv("REPILOT_LLM_TIMEOUT", raising=False)
    try:
        env_path.write_text(
            "\n".join(
                [
                    "SILICONFLOW_API_KEY=test-key",
                    "SILICONFLOW_MODEL=test-model",
                    "REPILOT_LLM_TIMEOUT=240",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        config = load_config()

        assert config.llm_timeout == 240
    finally:
        if backup is None:
            env_path.unlink(missing_ok=True)
        else:
            env_path.write_text(backup, encoding="utf-8")


def test_load_config_supports_env_override(monkeypatch, tmp_path: Path):
    env_path = tmp_path / "custom.env"
    env_path.write_text(
        "\n".join(
            [
                "SILICONFLOW_API_KEY=override-key",
                "SILICONFLOW_MODEL=override-model",
                "REPILOT_COMMAND_TIMEOUT=90",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("REPOPILOT_ENV_FILE", str(env_path))
    monkeypatch.delenv("SILICONFLOW_API_KEY", raising=False)
    monkeypatch.delenv("SILICONFLOW_MODEL", raising=False)
    monkeypatch.delenv("REPILOT_COMMAND_TIMEOUT", raising=False)

    config = load_config()

    assert config.siliconflow_api_key == "override-key"
    assert config.siliconflow_model == "override-model"
    assert config.command_timeout == 90
