from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from app.state import SearchHit


def search_code(query: str, base_path: str, max_hits: int) -> list[SearchHit]:
    if shutil.which("rg"):
        return _search_with_rg(query, base_path, max_hits)
    return _search_with_python(query, base_path, max_hits)


def _search_with_rg(query: str, base_path: str, max_hits: int) -> list[SearchHit]:
    command = [
        "rg",
        "--line-number",
        "--no-heading",
        "--color",
        "never",
        "-m",
        str(max_hits),
        query,
        base_path,
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    hits: list[SearchHit] = []
    for line in result.stdout.splitlines():
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        path, line_number, line_text = parts
        hits.append(SearchHit(path=path, line_number=int(line_number), line_text=line_text))
    return hits


def _search_with_python(query: str, base_path: str, max_hits: int) -> list[SearchHit]:
    root = Path(base_path)
    hits: list[SearchHit] = []
    for path in root.rglob("*"):
        if len(hits) >= max_hits:
            break
        if not path.is_file() or ".git" in path.parts:
            continue
        try:
            for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if query in line:
                    hits.append(SearchHit(path=str(path), line_number=idx, line_text=line))
                    if len(hits) >= max_hits:
                        break
        except UnicodeDecodeError:
            continue
    return hits

