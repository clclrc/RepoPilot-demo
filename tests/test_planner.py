from __future__ import annotations

from app.planner import Planner


def test_planner_normalizes_candidate_paths():
    repo_files = [
        "app/main.py",
        "app/routers/items.py",
        "tests/test_items_api.py",
    ]
    normalized = Planner._normalize_candidate_paths(
        ["./app/main.py", "app/routers/health.py", "missing.txt"],
        repo_files,
    )
    assert "app/main.py" in normalized
    assert "app/routers/health.py" in normalized
    assert "missing.txt" not in normalized
