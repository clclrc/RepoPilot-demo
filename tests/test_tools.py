from __future__ import annotations

from pathlib import Path
import sys

from app.tools.command_tools import run_command
from app.tools.file_tools import list_files, read_file
from app.tools.search_tools import search_code


def test_file_tools_and_search(tmp_path: Path):
    sample = tmp_path / "sample.py"
    sample.write_text("def hello():\n    return 'world'\n", encoding="utf-8")

    files = list_files(str(tmp_path))
    assert files == ["sample.py"]

    snippet = read_file(str(sample), 1, 1)
    assert "def hello" in snippet.content

    hits = search_code("hello", str(tmp_path), 10)
    assert hits
    assert hits[0].line_number == 1


def test_run_command(tmp_path: Path):
    result = run_command("python -c \"print('ok')\"", str(tmp_path), 10)
    assert result.exit_code == 0
    assert "ok" in result.stdout


def test_run_command_prefers_current_python(tmp_path: Path):
    result = run_command(
        "python -c \"import sys; print(sys.executable)\"",
        str(tmp_path),
        10,
    )
    assert result.exit_code == 0
    assert result.stdout.strip() == sys.executable
