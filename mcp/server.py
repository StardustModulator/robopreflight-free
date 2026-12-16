#!/usr/bin/env python3
"""Stdlib-only MCP (Model Context Protocol) server over stdio.

Exposes every check module found in lib/<package>/checks as one MCP tool (`rpf_<check>`). Tool
input schemas are derived from each check's argparse definition. Path arguments must resolve
inside an allow-list of roots (``--root``, repeatable; default: $RPF_ROOT or the current
directory). Each call returns the Markdown report as text content and the JSON report as
``structuredContent``. The free distribution simply has no pro check modules, so only free checks
are exposed; ``--tier free`` filters the same way inside a pro tree.

Transport: newline-delimited JSON-RPC 2.0 on stdin/stdout (logging goes to stderr only).
Never executes user code; checks are static (MJCF probes run MuJoCo on the model, not user code).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "lib"))

from robopreflight import __version__  # noqa: E402
from robopreflight.checks import iter_check_modules  # noqa: E402
from robopreflight.core import (  # noqa: E402
    EXIT_TOOL, SEVERITIES, Report, internal_error_report, precheck_inputs, render, run_deep,
)
from robopreflight.product import product, pro_upgrade_message, tier_of  # noqa: E402

# Protocol eras. Handshake era: `initialize` negotiates one version per connection (we answer with
# the client's version when supported, else our newest). Modern era (2026-07-28): stateless; every
# request carries its version in params._meta and clients probe with `server/discover` first.
HANDSHAKE_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")  # oldest first
MODERN_VERSIONS = ("2026-07-28",)
KNOWN_VERSIONS = HANDSHAKE_VERSIONS + MODERN_VERSIONS
PV_META_KEY = "io.modelcontextprotocol/protocolVersion"
SERVER_INFO_META_KEY = "io.modelcontextprotocol/serverInfo"
UNSUPPORTED_PROTOCOL_VERSION = -32022
TOOL_PREFIX = "rpf_"


def at_least(version: str, ref: str) -> bool:
    """Version comparison through the known-version order (not string order)."""
    if version not in KNOWN_VERSIONS:
        return False
    return KNOWN_VERSIONS.index(version) >= KNOWN_VERSIONS.index(ref)

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = (
    -32700,
    -32600,
    -32601,
    -32602,
    -32603,
)

# argparse dests / metavars that denote filesystem paths (validated against the allow-list)
PATH_DESTS = {"file", "paths", "pkg_path", "log", "frames"}
PATH_METAVARS = {"DIR", "FILE"}


def _log(msg: str) -> None:
    sys.stderr.write(f"[{product()['slug']}-mcp] {msg}\n")
    sys.stderr.flush()


# ------------------------------------------------------------ argparse -> JSON schema


class ArgError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # never print usage / exit inside the server
        raise ArgError(message)

    def exit(self, status=0, message=None):
        raise ArgError(message or f"argument parsing stopped (status {status})")


def check_parser(name: str, mod) -> _Parser:
    p = _Parser(prog=name, add_help=False)
    mod.add_arguments(p)
    return p


def _prop_name(a: argparse.Action) -> str:
    if not a.option_strings:
        return a.dest
    longest = max(a.option_strings, key=len)
    return longest.lstrip("-").replace("-", "_")


def _is_path(a: argparse.Action) -> bool:
    return a.dest in PATH_DESTS or (isinstance(a.metavar, str) and a.metavar in PATH_METAVARS)


def _scalar_schema(a: argparse.Action) -> dict:
    base = getattr(a.type, "base", a.type)  # core.Number wraps int/float with a lower bound
    if base is int:
        s = {"type": "integer"}
    elif base is float:
        s = {"type": "number"}
    else:
        s = {"type": "string"}
    if hasattr(a.type, "schema"):
        s.update(a.type.schema())
    if a.choices:
        s["enum"] = list(a.choices)
    return s


class ToolSpec:
    """One check exposed as a tool: schema + the mapping back to argv."""

    def __init__(self, name: str, mod):
        self.check = name
        self.mod = mod
        self.name = TOOL_PREFIX + name
        self.tier = tier_of(name, getattr(mod, "TIER", "pro"))
        self.args: list[tuple[str, argparse.Action, str]] = []  # (prop, action, kind)
        props: dict[str, dict] = {}
        required: list[str] = []
        for a in check_parser(name, mod)._actions:
            if isinstance(a, argparse._HelpAction) or a.dest == argparse.SUPPRESS:
                continue
            prop = _prop_name(a)
            if isinstance(a, (argparse._StoreTrueAction, argparse._StoreFalseAction)):
                kind, schema = "flag", {"type": "boolean", "default": False}
            elif isinstance(a, argparse._AppendAction) or a.nargs in ("+", "*"):
                kind = "append" if isinstance(a, argparse._AppendAction) else "list"
                schema = {"type": "array", "items": _scalar_schema(a)}
                if a.nargs == "+" and not a.option_strings:
                    schema["minItems"] = 1
            elif isinstance(a, argparse._StoreAction) and a.nargs in (None, "?"):
                kind, schema = "scalar", _scalar_schema(a)
                if a.default is not None and isinstance(a.default, (str, int, float)):
                    schema["default"] = a.default
            else:  # count/const actions etc. are not exposed
                continue
            desc = (a.help or "").replace("%(default)s", str(a.default))
            if _is_path(a):
                kind += "+path"
                desc = (desc + " " if desc else "") + "(paths relative to the server root; must stay inside it)"
            if desc:
                schema["description"] = desc
            props[prop] = schema
            if (not a.option_strings and a.nargs not in ("*", "?")) or a.required:
                required.append(prop)
            self.args.append((prop, a, kind))
        props["format"] = {
            "type": "string",
            "enum": ["md", "json", "text"],
            "default": "md",
            "description": "format of the text content (structured JSON is always returned too)",
        }
        self.input_schema = {
            "type": "object",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        }

    def describe(self, proto: str) -> dict:
        p = product()
        d = {
            "name": self.name,
            "description": (
                f"{p['product_name']} `{self.check}` check — {self.mod.SUMMARY}. Static and "
                "deterministic: returns findings with severity (error|warn|info), stable rule id, "
                "file:line, message and a concrete fix. exit_code: 0 clean, 1 warnings, 2 errors, "
                "3 tool error."
            ),
            "inputSchema": self.input_schema,
        }
        if at_least(proto, "2025-03-26"):
            d["annotations"] = {
                "title": f"{p['product_name']}: {self.check}",
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            }
        if at_least(proto, "2025-06-18"):
            d["title"] = f"{p['product_name']}: {self.check}"
            d["outputSchema"] = OUTPUT_SCHEMA
        return d


_FINDING_SCHEMA = {
    "type": "object",
    "properties": {
        "check": {"type": "string"},
        "rule_id": {"type": "string"},
        "severity": {"type": "string", "enum": list(SEVERITIES)},
        "message": {"type": "string"},
        "file": {"type": "string"},
        "line": {"type": "integer"},
        "fix": {"type": "string"},
        "evidence": {"type": "string"},
    },
    "required": ["check", "rule_id", "severity", "message"],
}

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "tool": {"type": "string"},
        "version": {"type": "string"},
        "check": {"type": "string"},
        "targets": {"type": "array", "items": {"type": "string"}},
        "exit_code": {"type": "integer"},
        "counts": {
            "type": "object",
            "properties": {s: {"type": "integer"} for s in SEVERITIES},
        },
        "tool_error": {"type": ["string", "null"]},
        "notes": {"type": "array", "items": {"type": "string"}},
        "meta": {"type": "object"},
        "findings": {"type": "array", "items": _FINDING_SCHEMA},
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "text": {"type": "string"}},
            },
        },
    },
    "required": ["check", "exit_code", "counts", "findings"],
}


# ------------------------------------------------------------ path allow-list


class Roots:
    def __init__(self, roots: list[str]):
        self.roots = [os.path.realpath(r) for r in roots]
        for r in self.roots:
            if not os.path.isdir(r):
                raise SystemExit(f"--root {r}: not a directory")

    @property
    def primary(self) -> str:
        return self.roots[0]

    def contains(self, real: str) -> bool:
        return any(os.path.commonpath([real, r]) == r for r in self.roots)

    def resolve(self, value: str) -> str:
        if not isinstance(value, str) or not value or "\x00" in value:
            raise ArgError(f"invalid path {value!r}")
        p = os.path.expanduser(value)
        if not os.path.isabs(p):
            p = os.path.join(self.primary, p)
        real = os.path.realpath(p)
        if not self.contains(real):
            raise ArgError(
                f"path {value!r} resolves outside the allowed root(s) "
                f"{', '.join(self.roots)}; restart the server with --root to allow it"
            )
        # hand the check a short path (cwd == primary root) so reports match the CLI's
        p = os.path.abspath(p)
        if os.path.commonpath([p, self.primary]) == self.primary:
            return os.path.relpath(p, self.primary)
        return p


# ------------------------------------------------------------ server


class Server:
    def __init__(self, roots: Roots, tier: str = "all"):
        self.roots = roots
        self.tools: dict[str, ToolSpec] = {}
        for name, mod in iter_check_modules():
            spec = ToolSpec(name, mod)
            if tier == "all" or spec.tier == tier:
                self.tools[spec.name] = spec
        self.protocol = HANDSHAKE_VERSIONS[-1]  # set by initialize (handshake era)
        self.initialized = False

    # -- JSON-RPC plumbing
    def handle_raw(self, line: str):
        """Return the response object (dict/list) for one input line, or None."""
        try:
            msg = json.loads(line)
        except ValueError as e:
            return _error(None, PARSE_ERROR, f"parse error: {e}")
        if isinstance(msg, list):  # JSON-RPC batch (allowed by protocol 2025-03-26)
            if not msg:
                return _error(None, INVALID_REQUEST, "empty batch")
            out = [r for r in (self.handle(m) for m in msg) if r is not None]
            return out or None
        return self.handle(msg)

    def handle(self, msg):
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            mid = msg.get("id") if isinstance(msg, dict) else None
            return _error(mid, INVALID_REQUEST, "not a JSON-RPC 2.0 message")
        method = msg.get("method")
        mid = msg.get("id")
        is_request = "id" in msg
        if method is None:  # a response to a request we never send; ignore
            return None
        if not isinstance(method, str):
            return _error(mid, INVALID_REQUEST, "method must be a string") if is_request else None
        if not is_request:
            self.notification(method, msg.get("params") or {})
            return None
        if mid is None or isinstance(mid, bool) or not isinstance(mid, (str, int, float)):
            return _error(None, INVALID_REQUEST, "id must be a string or number")
        params = msg.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _error(mid, INVALID_PARAMS, "params must be an object")
        handler = {
            "initialize": self.initialize,
            "server/discover": self.discover,
            "ping": lambda p, v: {},
            "tools/list": self.tools_list,
            "tools/call": self.tools_call,
        }.get(method)
        if handler is None:
            return _error(mid, METHOD_NOT_FOUND, f"method not found: {method}")
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        version = meta.get(PV_META_KEY)
        if version is None and method == "server/discover":
            version = MODERN_VERSIONS[-1]
        if version is not None and version not in MODERN_VERSIONS:
            return {
                "jsonrpc": "2.0",
                "id": mid,
                "error": {
                    "code": UNSUPPORTED_PROTOCOL_VERSION,
                    "message": f"unsupported protocol version: {version!r}",
                    "data": {"supported": list(KNOWN_VERSIONS), "requested": str(version)},
                },
            }
        modern = version is not None
        try:
            result = handler(params, version or self.protocol)
            if modern:
                result["resultType"] = "complete"
            return {"jsonrpc": "2.0", "id": mid, "result": result}
        except RpcError as e:
            return _error(mid, e.code, e.message)
        except Exception as e:  # pragma: no cover - defensive
            _log(traceback.format_exc())
            return _error(mid, INTERNAL_ERROR, f"internal error: {type(e).__name__}: {e}")

    def notification(self, method: str, params: dict) -> None:
        if method == "notifications/initialized":
            self.initialized = True
        # notifications/cancelled, roots/list_changed, ...: calls run synchronously, nothing to do

    # -- methods
    def server_info(self, proto: str) -> dict:
        p = product()
        info = {"name": p["slug"], "version": __version__}
        if at_least(proto, "2025-06-18"):
            info["title"] = p["product_name"]
        return info

    def initialize(self, params: dict, _version: str) -> dict:
        requested = params.get("protocolVersion")
        self.protocol = requested if requested in HANDSHAKE_VERSIONS else HANDSHAKE_VERSIONS[-1]
        return {
            "protocolVersion": self.protocol,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": self.server_info(self.protocol),
            "instructions": self.instructions(),
        }

    def discover(self, params: dict, version: str) -> dict:
        return {
            "supportedVersions": list(KNOWN_VERSIONS),
            "capabilities": {"tools": {"listChanged": False}},
            "instructions": self.instructions(),
            "ttlMs": 0,
            "cacheScope": "private",
            "_meta": {SERVER_INFO_META_KEY: self.server_info(version)},
        }

    def instructions(self) -> str:
        p = product()
        checks = ", ".join(sorted(t.check for t in self.tools.values()))
        return (
                f"{p['product_name']}: deterministic static preflight checks for robot code "
                f"(checks: {checks}). Run the matching tool after editing URDF/xacro, package "
                "files, launch files, ros2_control/Nav2 YAML, QoS or message-handling code, MJCF or "
                "Gazebo SDF/bridge config (or when triaging a rosbag), and before "
                "claiming the work is done; fix error findings first. Path arguments must be "
                f"inside: {', '.join(self.roots.roots)} (relative paths resolve against "
                f"{self.roots.primary})."
        )

    def tools_list(self, params: dict, version: str) -> dict:
        out = {"tools": [t.describe(version) for t in self.tools.values()]}
        if version in MODERN_VERSIONS:
            out.update(ttlMs=0, cacheScope="private")
        return out

    def tools_call(self, params: dict, version: str) -> dict:
        name = params.get("name")
        spec = self.tools.get(name)
        if spec is None:
            upgrade = None
            if isinstance(name, str) and name.startswith(TOOL_PREFIX):
                upgrade = pro_upgrade_message(name[len(TOOL_PREFIX):])
            if upgrade:  # a Pro tool asked of the free edition: tell the agent why, not just "unknown"
                return {"content": [{"type": "text", "text": upgrade}], "isError": True}
            raise RpcError(INVALID_PARAMS, f"unknown tool: {name!r}")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise RpcError(INVALID_PARAMS, "arguments must be an object")
        try:
            argv, fmt = self.build_argv(spec, arguments)
            ns = check_parser(spec.check, spec.mod).parse_args(argv)
        except ArgError as e:
            return {"content": [{"type": "text", "text": f"invalid arguments: {e}"}], "isError": True}
        report = self.run_check(spec, ns)
        report.relativize(self.roots.primary)
        result = {
            "content": [{"type": "text", "text": render(report, fmt)}],
            "isError": report.exit_code() == EXIT_TOOL,
        }
        data = report.to_dict()
        if at_least(version, "2025-06-18"):
            result["structuredContent"] = data
        elif fmt != "json":  # older clients: structured data as a second text block
            result["content"].append({"type": "text", "text": json.dumps(data)})
        return result

    def build_argv(self, spec: ToolSpec, arguments: dict) -> tuple[list[str], str]:
        known = {prop for prop, _, _ in spec.args} | {"format"}
        unknown = sorted(set(arguments) - known)
        if unknown:
            req = spec.input_schema["required"]
            raise ArgError(
                f"unknown argument(s): {', '.join(unknown)}; valid: {', '.join(sorted(known))}"
                + (f" (required: {', '.join(req)})" if req else "")
            )
        fmt = arguments.get("format", "md")
        if fmt not in ("md", "json", "text"):
            raise ArgError("format must be one of md, json, text")
        opts: list[str] = []
        positionals: list[str] = []
        first_path = None
        has_pkg_path = False
        for prop, a, kind in spec.args:
            v = arguments.get(prop)
            if v is None:
                continue
            base, _, path = kind.partition("+")
            if base == "flag":
                if not isinstance(v, bool):
                    raise ArgError(f"{prop} must be a boolean")
                if v:
                    opts.append(max(a.option_strings, key=len))
                continue
            values = v if base in ("append", "list") else [v]
            if base in ("append", "list") and not isinstance(v, list):
                raise ArgError(f"{prop} must be an array")
            out = []
            for x in values:
                if isinstance(x, bool) or not isinstance(x, (str, int, float)):
                    raise ArgError(f"{prop}: unsupported value {x!r}")
                if path and not isinstance(x, str):
                    raise ArgError(f"{prop} must be a path string, got {x!r}")
                x = str(x)
                if path:
                    x = self.roots.resolve(x)
                    if first_path is None and not a.option_strings:
                        first_path = x
                out.append(x)
            if a.dest == "pkg_path" and out:
                has_pkg_path = True
            if not a.option_strings:
                positionals += out
            elif base == "append":
                opt = max(a.option_strings, key=len)
                for x in out:
                    opts += [opt, x]
            else:
                opts += [max(a.option_strings, key=len), *out]
        # keep package auto-discovery inside the allow-list
        if not has_pkg_path and any(a.dest == "pkg_path" for _, a, _ in spec.args):
            target = first_path or self.roots.primary
            for r in self.default_pkg_roots(target):
                opts += ["--pkg-path", r]
        return opts + (["--", *positionals] if positionals else []), fmt

    def default_pkg_roots(self, target: str) -> list[str]:
        """[] = let the check auto-discover (its guess is inside the roots); else clamp."""
        from robopreflight.rospkg_lite import auto_roots

        target = os.path.realpath(target)
        guess = [os.path.realpath(r) for r in auto_roots(target)]
        if all(self.roots.contains(g) for g in guess):
            return []
        return [r for r in self.roots.roots if os.path.commonpath([target, r]) == r][:1]

    def run_check(self, spec: ToolSpec, ns) -> Report:
        try:
            with contextlib.redirect_stdout(sys.stderr):
                return precheck_inputs(spec.check, ns) or run_deep(spec.mod.run, ns)
        except Exception as e:
            _log(traceback.format_exc())
            return internal_error_report(spec.check, e)


class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _error(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _protocol_stdout():
    """Keep fd 1 exclusively for JSON-RPC: stray prints (Python or C) go to stderr."""
    fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return os.fdopen(fd, "wb", buffering=0)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--root",
        action="append",
        metavar="DIR",
        help="allowed root for path arguments (repeatable). Default: $RPF_ROOT or the cwd",
    )
    ap.add_argument("--tier", choices=["all", "free", "pro"], default="all",
                    help="expose only checks of this tier (default: every check present)")
    ap.add_argument("--list-tools", action="store_true",
                    help="print the tool list as JSON and exit (debugging)")
    args = ap.parse_args(argv)
    roots = Roots(args.root or [os.environ.get("RPF_ROOT") or os.getcwd()])
    os.chdir(roots.primary)  # relative defaults of checks (e.g. pkg's ".") stay inside the root
    server = Server(roots, args.tier)
    if args.list_tools:
        print(json.dumps(server.tools_list({}, HANDSHAKE_VERSIONS[-1]), indent=2))
        return 0
    out = _protocol_stdout()
    _log(f"ready: {len(server.tools)} tools, roots={roots.roots}")
    if any(t.tier == "pro" for t in server.tools.values()):
        try:  # Pro edition only; the free tree has no licence module. Never blocks or alters results.
            from robopreflight import license as _license

            msg = _license.pro_notice(product())
            if msg:
                _log(msg)
        except Exception:
            pass
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        resp = server.handle_raw(line)
        if resp is not None:
            out.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
