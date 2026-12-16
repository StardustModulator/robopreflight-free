"""Command line entry: python3 lib/rpf.py <check> [args] [--format text|md|json]."""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .checks import iter_check_modules
from .core import EXIT_TOOL, RENDERERS, internal_error_report, precheck_inputs, render, run_deep
from .product import pro_upgrade_message, product, tier_of

try:  # the free edition ships without the licence module (build_dist.py leaves it out)
    from . import license as _license
except ImportError:  # pragma: no cover - exercised in the free dist tree
    _license = None


def _add_common(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("output")
    g.add_argument("--format", choices=sorted(RENDERERS), default="text", help="output format")
    g.add_argument("-o", "--output", help="write the report to this file instead of stdout")
    g.add_argument(
        "--relative-to",
        metavar="DIR",
        help="print finding paths relative to DIR (default: current directory)",
    )


EXIT_HELP = "exit codes: 0 clean, 1 warnings, 2 errors, 3 tool/usage error (bad path, nothing to check)"


def build_parser(checks: dict) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="rpf",
        description=f"{product()['product_name']}: deterministic preflight checks for robot code.",
        epilog=f"Run `rpf <check> --help` for a check's options. {EXIT_HELP}.",
    )
    p.add_argument("--version", action="version", version=f"{product()['slug']} {__version__}")
    sub = p.add_subparsers(dest="check", metavar="<check>")
    sub.add_parser("list", help="list available checks")
    rp = sub.add_parser("rules", help="list the rules of a check")
    rp.add_argument("name", choices=sorted(checks))
    lp = sub.add_parser("license", help="show or verify the Pro licence key (offline)")
    lp.add_argument("action", choices=["status", "verify"])
    lp.add_argument("key", nargs="?", help="key to verify (verify); default: the configured key")
    lp.add_argument("--license-file", metavar="FILE", help="read the key from FILE")
    for name, mod in checks.items():
        cp = sub.add_parser(name, help=f"[{tier_of(name, mod.TIER)}] {mod.SUMMARY}", description=mod.SUMMARY,
                            epilog=f"Rules: `rpf rules {name}`. {EXIT_HELP}.")
        mod.add_arguments(cp)
        _add_common(cp)
    return p


def _safe_streams() -> None:
    """Findings contain non-ASCII text (kg·m², em dashes, tree glyphs) and file names may not be valid
    UTF-8. On a stdout that cannot encode them (Windows consoles when output is piped, Latin-1 locales,
    PYTHONIOENCODING=ascii) printing used to die with a UnicodeEncodeError traceback and exit 1, which
    means "warnings". Escape what cannot be encoded instead."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if getattr(stream, "errors", None) == "strict":
                stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError, OSError):  # not a TextIOWrapper (captured, replaced): leave it
            pass


def main(argv: list[str] | None = None) -> int:
    _safe_streams()
    checks = dict(iter_check_modules())
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] not in checks:
        upgrade = pro_upgrade_message(argv[0])
        if upgrade:  # a Pro check asked of the free edition
            print(f"rpf: {upgrade}", file=sys.stderr)
            return EXIT_TOOL
    parser = build_parser(checks)
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:  # argparse usage error -> exit 3, --help -> 0
        return 0 if e.code == 0 else EXIT_TOOL
    if not args.check:
        parser.print_help()
        return EXIT_TOOL
    if args.check == "list":
        for name, mod in checks.items():
            print(f"{name:12s} [{tier_of(name, mod.TIER)}] {mod.SUMMARY}")
        return 0
    if args.check == "rules":
        mod = checks[args.name]
        for r in mod.RULES.values():
            print(f"{r.rule_id}  {r.severity:5s}  {r.title}")
        return 0

    if args.check == "license":
        return _license_cmd(args)

    mod = checks[args.check]
    if _license is not None and tier_of(args.check, mod.TIER) == "pro":
        _license.notice_once(product(), sys.stderr)  # honour system: never blocks, never alters results
    try:
        report = precheck_inputs(args.check, args) or run_deep(mod.run, args)
    except KeyboardInterrupt:
        raise
    except Exception as e:  # never crash with a traceback in front of the agent
        report = internal_error_report(args.check, e)
        if "RPF_DEBUG" in __import__("os").environ:
            raise
    report.relativize(args.relative_to or ".")
    text = render(report, args.format)
    if args.output:
        try:
            with open(args.output, "w", encoding="utf-8", errors="backslashreplace") as fh:
                fh.write(text)
        except OSError as e:  # e.g. missing directory: a usage error (3), not "warnings" (1) + traceback
            print(f"rpf: cannot write --output {args.output}: {e.strerror or e}", file=sys.stderr)
            return EXIT_TOOL
    else:
        sys.stdout.write(text)
    return report.exit_code()


def _license_cmd(args) -> int:
    p = product()
    name = p["product_name"]
    if _license is None or p.get("edition") == "free":
        print(f"{name} {__version__}: free tier (MIT); no licence key needed.")
        return 0
    if args.action == "verify" and args.key:
        st = _license.parse_and_verify(args.key, p.get("license_public_key"), p.get("release_date"))
        st.source = "command line"
    else:
        st = _license.status(p, args.license_file)
    src = f" [from {st.source}]" if st.source and st.valid else ""
    print(f"{name} {__version__}: {st.summary(__version__, p.get('release_date'))}{src}")
    if not st.valid and args.action == "status":
        print("Checks run normally without a key (honour system). Activate: put the key in "
              f"{_license.default_key_file()} or ${_license.ENV_VAR}.")
    return 0 if st.valid or args.action == "status" else 1
