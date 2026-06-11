from __future__ import annotations

from pathlib import Path

from app.state import FileSnippet


def list_files(base_path: str) -> list[str]:
    root = Path(base_path)
    if not root.exists():
        raise FileNotFoundError(f"Repository path does not exist: {base_path}")
    return sorted(
        str(path.relative_to(root))
        for path in root.rglob("*")
        if path.is_file() and ".git" not in path.parts
    )


def read_file(path: str, start_line: int | None = None, end_line: int | None = None) -> FileSnippet:
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"File does not exist: {path}")
    try:
        content = file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        content = file_path.read_text(encoding="utf-8", errors="replace")
    lines = content.splitlines()
    total_lines = len(lines)
    start = start_line or 1
    end = end_line or total_lines
    start = max(start, 1)
    end = min(end, total_lines)
    snippet_lines = lines[start - 1 : end]
    snippet_content = "\n".join(snippet_lines)
    if content.endswith("\n") and snippet_lines:
        snippet_content += "\n"
    return FileSnippet(
        path=str(file_path),
        start_line=start,
        end_line=end,
        content=snippet_content,
        total_lines=total_lines,
    )
