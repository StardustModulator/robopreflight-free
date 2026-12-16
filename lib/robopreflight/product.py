"""Product metadata (name, slug, tiers) read from product.json.

product.json lives at the repo / dist root (one level above lib/). It is the single place where
the product name, prices and tier membership are set; nothing in this package hardcodes the
display name. When the file is missing (e.g. the package was vendored alone) safe defaults apply.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache

_PKG = __name__.split(".")[0]  # the importable package name is the fallback identity
_DEFAULTS = {
    "product_name": _PKG,
    "slug": _PKG,
    "free_checks": [],
    "pro_checks": [],
}


def product_json_path() -> str | None:
    env = os.environ.get("RPF_PRODUCT_JSON")
    if env:
        return env if os.path.isfile(env) else None
    here = os.path.dirname(os.path.abspath(__file__))
    p = os.path.join(os.path.dirname(os.path.dirname(here)), "product.json")
    return p if os.path.isfile(p) else None


@lru_cache(maxsize=1)
def product() -> dict:
    data = dict(_DEFAULTS)
    p = product_json_path()
    if p:
        try:
            with open(p, encoding="utf-8") as fh:
                data.update(json.load(fh))
        except (OSError, ValueError):
            pass
    return data


def tier_of(check_name: str, default: str) -> str:
    """Tier of a check: product.json membership wins over the module's TIER default."""
    p = product()
    if check_name in p.get("free_checks", []):
        return "free"
    if check_name in p.get("pro_checks", []):
        return "pro"
    return default


def pro_upgrade_message(check_name: str) -> str | None:
    """Helpful refusal text when a Pro-only check is requested in an edition that lacks it.

    Returns None when `check_name` is not a known Pro check (then it is simply unknown).
    """
    p = product()
    if check_name not in p.get("pro_checks", []):
        return None
    name = p.get("product_name", _PKG)
    where = p.get("checkout_url") or p.get("site_url") or p.get("homepage")
    free = ", ".join(p.get("free_checks", [])) or "none"
    msg = (
        f"'{check_name}' is a {name} Pro check and is not included in this free edition "
        f"(free checks: {free})."
    )
    if where:
        msg += f" Pro adds all {len(p.get('pro_checks', []))} extra checks and skills: {where}"
    return msg
