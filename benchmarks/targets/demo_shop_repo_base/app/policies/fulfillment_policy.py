from __future__ import annotations


def estimate_eta_days(region: str) -> int:
    mapping = {
        "east": 2,
        "west": 3,
        "central": 2,
    }
    return mapping.get(region, 5)
