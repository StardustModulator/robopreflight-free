"""Core data model and renderers shared by every check.

Exit codes: 0 clean (info only), 1 warnings, 2 errors, 3 tool/usage error.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any

from . import __version__
from .product import product

ERROR = "error"
WARN = "warn"
INFO = "info"
SEVERITIES = (ERROR, WARN, INFO)
_SEV_RANK = {ERROR: 0, WARN: 1, INFO: 2}

EXIT_CLEAN = 0
EXIT_WARN = 1
EXIT_ERROR = 2
EXIT_TOOL = 3


@dataclass(frozen=True)
class Rule:
    """Static description of a rule. `severity` is the default severity."""

    rule_id: str
    severity: str
    title: str


def rules_table(*rules: tuple[str, str, str]) -> dict[str, Rule]:
    out = {}
    for rid, sev, title in rules:
        assert sev in SEVERITIES, (rid, sev)
        assert rid not in out, rid
        out[rid] = Rule(rid, sev, title)
    return out


@dataclass
class Finding:
    check: str
    rule_id: str
    severity: str
    message: str
    file: str | None = None
    line: int | None = None
    fix: str = ""
    evidence: str | None = None

    def location(self) -> str:
        if not self.file:
            return "-"
        return f"{self.file}:{self.line}" if self.line else self.file

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return {k: v for k, v in d.items() if v is not None}


@dataclass
class Report:
    check: str
    targets: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    # free-form titled text blocks (e.g. a link/joint tree)
    sections: list[tuple[str, str]] = field(default_factory=list)
    # notes about how the check ran (degraded modes, roots used, ...)
    notes: list[str] = field(default_factory=list)
    # set when the check itself could not run (bad usage, missing input)
    tool_error: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    rules: dict[str, Rule] = field(default_factory=dict)

    def add(
        self,
        rule_id: str,
        message: str,
        *,
        file: str | None = None,
        line: int | None = None,
        fix: str = "",
        evidence: str | None = None,
        severity: str | None = None,
    ) -> Finding:
        if severity is None:
            rule = self.rules.get(rule_id)
            if rule is None:
                raise KeyError(f"unknown rule {rule_id} for check {self.check}")
            severity = rule.severity
        f = Finding(self.check, rule_id, severity, message, file, line, fix, evidence)
        self.findings.append(f)
        return f

    def counts(self) -> dict[str, int]:
        c = {s: 0 for s in SEVERITIES}
        for f in self.findings:
            c[f.severity] += 1
        return c

    def sorted_findings(self) -> list[Finding]:
        return sorted(
            self.findings,
            key=lambda f: (_SEV_RANK[f.severity], f.file or "", f.line or 0, f.rule_id),
        )

    def exit_code(self) -> int:
        if self.tool_error:
            return EXIT_TOOL
        c = self.counts()
        if c[ERROR]:
            return EXIT_ERROR
        if c[WARN]:
            return EXIT_WARN
        return EXIT_CLEAN

    def rule_ids(self) -> set[str]:
        return {f.rule_id for f in self.findings}

    def relativize(self, base: str | None) -> None:
        """Make file paths relative to `base` (for stable, short output)."""
        if not base:
            return
        base = os.path.abspath(base)

        def rel(p):
            if isinstance(p, str) and os.path.isabs(p):
                r = os.path.relpath(p, base)
                return p if r.startswith("..") else r
            return p

        for k, v in list(self.meta.items()):
            if isinstance(v, list):
                self.meta[k] = [rel(x) for x in v]
        for f in self.findings:
            if f.file and os.path.isabs(f.file):
                try:
                    rel = os.path.relpath(f.file, base)
                except ValueError:
                    continue
                if not rel.startswith(".."):
                    f.file = rel
        # absolute paths inside free text (notes, evidence, messages) would make output machine-dependent
        prefix = base.rstrip(os.sep) + os.sep

        def strip(t):
            return t.replace(prefix, "") if isinstance(t, str) else t

        self.notes = [strip(n) for n in self.notes]
        for f in self.findings:
            f.message, f.evidence, f.fix = strip(f.message), strip(f.evidence), strip(f.fix)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": product()["slug"],
            "version": __version__,
            "check": self.check,
            "targets": self.targets,
            "exit_code": self.exit_code(),
            "counts": self.counts(),
            "tool_error": self.tool_error,
            "notes": self.notes,
            "meta": self.meta,
            "findings": [f.to_dict() for f in self.sorted_findings()],
            "sections": [{"title": t, "text": x} for t, x in self.sections],
        }


# ---------------------------------------------------------------- renderers


def _summary_line(r: Report) -> str:
    c = r.counts()
    status = {0: "CLEAN", 1: "WARNINGS", 2: "ERRORS", 3: "TOOL ERROR"}[r.exit_code()]
    return f"{status}: {c[ERROR]} error(s), {c[WARN]} warning(s), {c[INFO]} info"


def render_text(r: Report) -> str:
    out = [f"{product()['slug']} {r.check} — {', '.join(r.targets) or '-'}"]
    if r.tool_error:
        out.append(f"TOOL ERROR: {r.tool_error}")
    for n in r.notes:
        out.append(f"note: {n}")
    for f in r.sorted_findings():
        out.append(f"{f.location()}: {f.severity} {f.rule_id}: {f.message}")
        if f.evidence:
            out.append(f"    evidence: {f.evidence}")
        if f.fix:
            out.append(f"    fix: {f.fix}")
    for title, text in r.sections:
        out.append(f"\n== {title} ==")
        out.append(text.rstrip())
    out.append(_summary_line(r))
    return "\n".join(out) + "\n"


def _md_escape(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def _longest_backtick_run(s: str) -> int:
    import re

    return max((len(m) for m in re.findall(r"`+", s)), default=0)


def _md_code(s: str) -> str:
    """Inline code span that survives backticks in the text (a file named a`b.urdf)."""
    fence = "`" * (_longest_backtick_run(s) + 1)
    pad = " " if s.startswith("`") or s.endswith("`") else ""
    return f"{fence}{pad}{s}{pad}{fence}"


def render_markdown(r: Report) -> str:
    out = [f"# {product()['slug']} `{r.check}`", ""]
    out.append("**Targets:** " + (", ".join(_md_code(t.replace("\n", " ")) for t in r.targets) or "-"))
    out.append("")
    out.append(f"**Result:** {_summary_line(r)}")
    out.append("")
    if r.tool_error:
        out += [f"> **Tool error:** {r.tool_error}", ""]
    if r.notes:
        out += ["**Notes:**", ""] + [f"- {n}" for n in r.notes] + [""]
    if r.findings:
        out += [
            "| Severity | Rule | Location | Message | Fix |",
            "|---|---|---|---|---|",
        ]
        for f in r.sorted_findings():
            msg = f.message + (f" — _{f.evidence}_" if f.evidence else "")
            out.append(
                f"| {f.severity} | {f.rule_id} | {_md_code(_md_escape(f.location()))} | "
                f"{_md_escape(msg)} | {_md_escape(f.fix)} |"
            )
        out.append("")
    else:
        out += ["No findings.", ""]
    for title, text in r.sections:
        fence = "`" * max(3, _longest_backtick_run(text) + 1)
        out += [f"## {title}", "", fence, text.rstrip(), fence, ""]
    return "\n".join(out)


def render_json(r: Report) -> str:
    return json.dumps(r.to_dict(), indent=2, sort_keys=False) + "\n"


RENDERERS = {"text": render_text, "md": render_markdown, "json": render_json}


def render(r: Report, fmt: str) -> str:
    return RENDERERS[fmt](r)


# ------------------------------------------------------------ input path guard

INPUT_PATH_DESTS = ("file", "paths", "log", "frames", "baseline")


def input_path_problem(path: str) -> str | None:
    """Why `path` cannot be used as a check input (None = fine or simply missing: the check itself
    reports "not found" with its own hint). Catches what would otherwise hang (a fifo blocks on
    open), be silently skipped (unreadable file -> "CLEAN") or say a misleading "not found"."""
    import stat

    if not isinstance(path, str) or not path:
        return None
    if os.path.islink(path) and not os.path.exists(path):
        return f"broken symlink (missing target or a symlink loop): {path}"
    try:
        st = os.stat(path)
    except OSError:
        return None
    if stat.S_ISDIR(st.st_mode):
        if not os.access(path, os.R_OK | os.X_OK):
            return f"cannot read directory {path}: permission denied"
        return None
    if not stat.S_ISREG(st.st_mode):
        kind = "fifo/pipe" if stat.S_ISFIFO(st.st_mode) else "socket" if stat.S_ISSOCK(st.st_mode) else "device"
        return f"not a regular file or directory ({kind}): {path}; pass the file or directory to check"
    if not os.access(path, os.R_OK):
        return f"cannot read {path}: permission denied (check the file's permissions)"
    return None


def precheck_inputs(check: str, args) -> Report | None:
    """A tool-error Report when an explicitly given input path is unusable, else None."""
    for dest in INPUT_PATH_DESTS:
        v = getattr(args, dest, None)
        for p in (v if isinstance(v, list) else [v]):
            msg = input_path_problem(p)
            if msg:
                return Report(check=check, tool_error=msg)
    return None


def walk(top: str):
    """Top-down os.walk (no symlinked dirs followed, unreadable dirs skipped) that lists only regular
    files (symlinks to regular files included). A fifo, socket or device file in a scanned tree would
    otherwise block open() forever or be read as garbage. Callers may prune the directory list in
    place, as with os.walk. Uses scandir's cached d_type: no extra stat per file."""
    stack = [top]
    while stack:
        dp = stack.pop()
        try:
            with os.scandir(dp) as it:
                entries = list(it)
        except OSError:
            continue
        dirs, files = [], []
        for e in entries:
            try:
                if e.is_dir():
                    dirs.append(e.name)
                elif e.is_file():
                    files.append(e.name)
            except OSError:
                continue
        yield dp, dirs, files
        for d in reversed(dirs):
            if not os.path.islink(os.path.join(dp, d)):
                stack.append(os.path.join(dp, d))


DEEP_RECURSION_LIMIT = 10000
_DEEP_STACK_BYTES = 512 * 1024 * 1024  # virtual; pages are only committed when used


def run_deep(fn, *args):
    """Call fn(*args) in a worker thread with a large stack and recursion limit, so deeply nested
    but legitimate inputs (a 1500-link serial chain, a rope of nested MJCF bodies) are checked
    instead of failing with RecursionError. Exceptions propagate to the caller."""
    import sys
    import threading

    box: dict = {}

    def target():
        try:
            box["value"] = fn(*args)
        except BaseException as e:  # re-raised in the caller's thread
            box["error"] = e

    old_limit = sys.getrecursionlimit()
    try:
        old_size = threading.stack_size(_DEEP_STACK_BYTES)
    except (ValueError, RuntimeError):  # platform refuses: run inline with the normal limits
        return fn(*args)
    try:
        t = threading.Thread(target=target, name="rpf-check", daemon=True)
        t.start()
    except RuntimeError:  # e.g. a ulimit -v too small for the big stack: run inline, normal limits
        t = None
    finally:
        threading.stack_size(old_size)
    if t is None:
        return fn(*args)
    try:
        sys.setrecursionlimit(max(old_limit, DEEP_RECURSION_LIMIT))
        t.join()
    finally:
        sys.setrecursionlimit(old_limit)
    if "error" in box:
        raise box["error"]
    return box.get("value")


def internal_error_report(check: str, e: BaseException) -> Report:
    if isinstance(e, RecursionError):
        return Report(check=check, tool_error="input is nested too deeply to analyse (thousands of "
                      "levels of nested elements/bodies/includes); check a smaller part "
                      "of the model, or report this case")
    return Report(check=check, tool_error=f"internal error: {type(e).__name__}: {e}")


# ------------------------------------------------------------ bounded numeric CLI options


class Number:
    """argparse `type=` for finite numbers with a lower bound. `base` and `schema()` let the MCP server
    publish the same bounds in the tool's JSON schema. Rejects nan/inf and out-of-range values with a
    usage error (exit 3) instead of silently skipping work (a negative --duration used to give CLEAN)."""

    def __init__(self, base, minimum, exclusive: bool = False):
        self.base, self.minimum, self.exclusive = base, minimum, exclusive
        self.__name__ = base.__name__  # argparse names the type in "invalid <name> value" messages

    def __call__(self, text):
        import argparse
        import math

        v = self.base(text)  # ValueError -> argparse's own "invalid float value: 'abc'"
        if isinstance(v, float) and not math.isfinite(v):
            raise argparse.ArgumentTypeError(f"must be a finite number, got {text!r}")
        if v < self.minimum or (self.exclusive and v == self.minimum):
            rel = ">" if self.exclusive else ">="
            raise argparse.ArgumentTypeError(f"must be {rel} {self.minimum}, got {text!r}")
        return v

    def schema(self) -> dict:
        key = "exclusiveMinimum" if self.exclusive else "minimum"
        return {key: self.minimum}


POSITIVE_FLOAT = Number(float, 0, exclusive=True)
NONNEG_FLOAT = Number(float, 0)
POSITIVE_INT = Number(int, 1)
NONNEG_INT = Number(int, 0)
