"""Tiny CMakeLists.txt reader: command tokenizer + simple variable/foreach expansion.

Not a CMake interpreter. It understands enough for static audits:
`set()`, `list(APPEND)`, `foreach(... IN ITEMS/LISTS ...)`, `${VAR}` expansion
and `${PROJECT_NAME}`. Unknown variables are left as-is.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

_VAR_RE = re.compile(r"\$\{([A-Za-z0-9_]+)\}")


@dataclass
class Command:
    name: str  # lower-case
    args: list[str]
    line: int
    raw: str = ""
    expanded: list[str] = field(default_factory=list)


def tokenize(text: str) -> list[Command]:
    """Split CMake source into commands with raw (unexpanded) arguments."""
    cmds: list[Command] = []
    i, n, line = 0, len(text), 1
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if c.isspace():
            i += 1
            continue
        if c == "#":
            if text.startswith("#[[", i) or re.match(r"#\[=*\[", text[i:i + 10]):
                m = re.match(r"#\[(=*)\[", text[i:])
                close = "]" + m.group(1) + "]"
                j = text.find(close, i)
                j = n if j < 0 else j + len(close)
                line += text.count("\n", i, j)
                i = j
                continue
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", text[i:])
        if not m:
            i += 1
            continue
        name = m.group(0)
        start_line = line
        j = i + len(name)
        while j < n and text[j] in " \t":
            j += 1
        if j >= n or text[j] != "(":
            i = j
            continue
        # parse arguments until matching paren
        j += 1
        depth = 1
        args: list[str] = []
        cur = []
        raw_start = j
        while j < n and depth > 0:
            ch = text[j]
            if ch == "\n":
                line += 1
            if ch == '"':
                k = j + 1
                buf = []
                while k < n and text[k] != '"':
                    if text[k] == "\\" and k + 1 < n:
                        buf.append(text[k:k + 2])
                        k += 2
                        continue
                    if text[k] == "\n":
                        line += 1
                    buf.append(text[k])
                    k += 1
                cur.append("".join(buf))
                j = k + 1
                continue
            if ch == "#":
                k = text.find("\n", j)
                j = n if k < 0 else k
                continue
            if ch == "(":
                depth += 1
                cur.append(ch)
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    break
                cur.append(ch)
            elif ch.isspace():
                if cur:
                    args.append("".join(cur))
                    cur = []
            else:
                cur.append(ch)
            j += 1
        if cur:
            args.append("".join(cur))
        raw = text[raw_start:j]
        cmds.append(Command(name.lower(), args, start_line, raw))
        i = j + 1
    return cmds


def _expand(s: str, env: dict[str, list[str]]) -> list[str]:
    """Expand ${VAR}. A bare ${LIST} argument splats into several items."""
    m = _VAR_RE.fullmatch(s)
    if m and m.group(1) in env:
        return list(env[m.group(1)])
    out = _VAR_RE.sub(lambda mm: ";".join(env[mm.group(1)]) if mm.group(1) in env else mm.group(0), s)
    return [x for x in out.split(";") if x != ""] if ";" in out else [out]


@dataclass
class CMakeFile:
    path: str
    commands: list[Command]
    project: str | None
    variables: dict[str, list[str]]

    def find(self, name: str) -> list[Command]:
        return [c for c in self.commands if c.name == name]


def parse(path: str) -> CMakeFile:
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    return parse_text(text, path)


def parse_text(text: str, path: str = "CMakeLists.txt") -> CMakeFile:
    raw = tokenize(text)
    env: dict[str, list[str]] = {}
    project = None
    out: list[Command] = []
    # foreach handling: collect body, replay with loop var bound
    i = 0

    def process(cmds: list[Command]):
        nonlocal project
        k = 0
        while k < len(cmds):
            c = cmds[k]
            if c.name == "foreach":
                depth, body_end = 1, k + 1
                while body_end < len(cmds) and depth:
                    if cmds[body_end].name == "foreach":
                        depth += 1
                    elif cmds[body_end].name == "endforeach":
                        depth -= 1
                    body_end += 1
                body = cmds[k + 1:body_end - 1]
                exp = [x for a in c.args for x in _expand(a, env)]
                c.expanded = exp
                out.append(c)
                if exp:
                    var, rest = exp[0], exp[1:]
                    if rest and rest[0] in ("IN", "in"):
                        rest = rest[1:]
                        items = []
                        mode = None
                        for r in rest:
                            if r in ("ITEMS", "LISTS"):
                                mode = r
                                continue
                            if mode == "LISTS":
                                items += env.get(r, [])
                            else:
                                items.append(r)
                    elif rest and rest[0] == "RANGE":
                        items = []
                    else:
                        items = rest
                    for it in items[:200]:
                        saved = env.get(var)
                        env[var] = [it]
                        process([Command(b.name, list(b.args), b.line, b.raw) for b in body])
                        if saved is None:
                            env.pop(var, None)
                        else:
                            env[var] = saved
                    if not items:
                        process([Command(b.name, list(b.args), b.line, b.raw) for b in body])
                k = body_end
                continue
            c.expanded = [x for a in c.args for x in _expand(a, env)]
            if c.name == "project" and c.expanded:
                project = c.expanded[0]
                env["PROJECT_NAME"] = [project]
            elif c.name == "set" and c.expanded:
                vals = [v for v in c.expanded[1:] if v not in ("PARENT_SCOPE", "CACHE")]
                if "CACHE" in c.expanded:
                    vals = c.expanded[1:2]
                env[c.args[0]] = vals
            elif c.name == "list" and len(c.expanded) >= 2 and c.expanded[0] == "APPEND":
                env.setdefault(c.args[1], []).extend(c.expanded[2:])
            out.append(c)
            k += 1

    process(raw)
    del i
    return CMakeFile(path, out, project, env)


INSTALL_KEYWORDS = {
    "DESTINATION", "FILES_MATCHING", "PATTERN", "REGEX", "EXCLUDE", "PERMISSIONS", "USE_SOURCE_PERMISSIONS",
    "CONFIGURATIONS", "COMPONENT", "OPTIONAL", "MESSAGE_NEVER", "FILE_PERMISSIONS", "DIRECTORY_PERMISSIONS",
    "RENAME", "EXPORT", "ARCHIVE", "LIBRARY", "RUNTIME", "INCLUDES", "TARGETS", "NAMELINK_SKIP",
}


def install_entries(cm: CMakeFile, kind: str) -> list[tuple[list[str], str | None, Command]]:
    """install(<kind> a b c DESTINATION d) -> [([a,b,c], d, cmd)] for kind DIRECTORY/PROGRAMS/FILES."""
    out = []
    for c in cm.find("install"):
        a = c.expanded
        if not a or a[0] != kind:
            continue
        srcs, dest = [], None
        k = 1
        while k < len(a) and a[k] not in INSTALL_KEYWORDS:
            srcs.append(a[k])
            k += 1
        if "DESTINATION" in a:
            di = a.index("DESTINATION")
            if di + 1 < len(a):
                dest = a[di + 1]
        out.append((srcs, dest, c))
    return out


def share_layout(pkg_dir: str, pkg_name: str) -> dict[str, str]:
    """Map share/<pkg>/<entry> -> source path for install(DIRECTORY/FILES ...) rules."""
    cml = os.path.join(pkg_dir, "CMakeLists.txt")
    mapping: dict[str, str] = {}
    if not os.path.isfile(cml):
        return mapping
    try:
        cm = parse(cml)
    except OSError:
        return mapping
    prefixes = (f"share/{pkg_name}", f"share/{cm.project or pkg_name}")
    for kind in ("DIRECTORY", "FILES"):
        for srcs, dest, _ in install_entries(cm, kind):
            if not dest:
                continue
            dest = dest.replace("${CMAKE_INSTALL_PREFIX}/", "").rstrip("/")
            sub = None
            for p in prefixes:
                if dest == p:
                    sub = ""
                elif dest.startswith(p + "/"):
                    sub = dest[len(p) + 1:]
            if sub is None:
                continue
            for s in srcs:
                src = s.replace("${CMAKE_CURRENT_SOURCE_DIR}/", "").replace("${PROJECT_SOURCE_DIR}/", "")
                src_abs = os.path.normpath(os.path.join(pkg_dir, src.rstrip("/")))
                if kind == "DIRECTORY" and s.endswith("/"):
                    if os.path.isdir(src_abs):
                        for e in sorted(os.listdir(src_abs)):
                            mapping.setdefault(os.path.join(sub, e) if sub else e, os.path.join(src_abs, e))
                else:
                    name = os.path.basename(src_abs)
                    mapping.setdefault(os.path.join(sub, name) if sub else name, src_abs)
    return mapping
