"""Deterministic preflight checks for robot code (product name/tiers: see product.json)."""


def _version() -> str:
    # single source of truth: "version" in product.json (repo / dist root, one level above lib/)
    import json
    import os

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "product.json")
    try:
        with open(path, encoding="utf-8") as fh:
            return str(json.load(fh)["version"])
    except (OSError, ValueError, KeyError):
        return "0+unknown"


__version__ = _version()
