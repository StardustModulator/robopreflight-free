"""Check modules. Each exposes TIER, NAME, SUMMARY, RULES, add_arguments(parser), run(args)."""

import importlib
import pkgutil


def iter_check_modules():
    """Yield (name, module) for every check module present in this package."""
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda i: i.name):
        if info.name.startswith("_"):
            continue
        mod = importlib.import_module(f"{__name__}.{info.name}")
        if hasattr(mod, "run") and hasattr(mod, "NAME"):
            yield mod.NAME, mod
