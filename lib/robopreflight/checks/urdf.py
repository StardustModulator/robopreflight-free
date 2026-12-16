"""`urdf` check: static preflight of URDF / xacro robot descriptions."""

from __future__ import annotations

import contextlib
import io
import math
import os
import re
import shutil
import subprocess
from collections import defaultdict

from .. import geom
from ..core import ERROR, INFO, WARN, Report, rules_table
from ..rospkg_lite import PackageIndex, build_index
from ..xmlutil import XMLError, line_of, parse_xml_string
from ..core import walk as _walk

TIER = "free"
NAME = "urdf"
SUMMARY = "URDF/xacro preflight: tree, inertia, limits, axes, mesh paths, ros2_control refs"

RULES = rules_table(
    ("URDF001", ERROR, "XML parse error"),
    ("URDF002", ERROR, "Root element is not <robot>"),
    ("URDF003", ERROR, "xacro expansion failed"),
    ("URDF004", ERROR, "No root link (no links, or every link has a parent)"),
    ("URDF005", ERROR, "Multiple root links"),
    ("URDF006", ERROR, "Kinematic loop / link with several parent joints"),
    ("URDF007", ERROR, "Orphan link not connected by any joint"),
    ("URDF008", ERROR, "Joint references a missing link"),
    ("URDF009", ERROR, "Duplicate link name"),
    ("URDF010", ERROR, "Duplicate joint name"),
    ("URDF011", WARN, "Moving link without <inertial>"),
    ("URDF012", ERROR, "Negative or non-finite mass"),
    ("URDF013", WARN, "Zero mass on a moving link"),
    ("URDF014", ERROR, "Inertia matrix not positive semi-definite"),
    ("URDF015", WARN, "Singular inertia (a principal moment is zero)"),
    ("URDF016", ERROR, "Inertia violates the triangle inequality"),
    ("URDF017", WARN, "Implausible inertia magnitude for the link's mass and size"),
    ("URDF018", ERROR, "Revolute/prismatic joint without <limit>"),
    ("URDF019", ERROR, "<limit> missing effort or velocity"),
    ("URDF020", ERROR, "Joint lower limit greater than upper limit"),
    ("URDF021", WARN, "Joint range is empty (lower == upper)"),
    ("URDF022", WARN, "Continuous joint with lower/upper limits (ignored)"),
    ("URDF023", ERROR, "Zero-length joint axis"),
    ("URDF024", WARN, "Joint axis not normalized"),
    ("URDF025", WARN, "Mesh/texture file not found"),
    ("URDF026", INFO, "Mesh/texture package not found under the search roots"),
    ("URDF027", WARN, "Mesh scale looks wrong (millimetres vs metres)"),
    ("URDF028", ERROR, "Non-numeric, NaN or infinite value"),
    ("URDF029", WARN, "rpy value larger than 2*pi (degrees instead of radians?)"),
    ("URDF030", INFO, "REP-103 orientation hint (wheel axis)"),
    ("URDF031", INFO, "Link has a visual but no collision"),
    ("URDF032", INFO, "Material name defined with different colors"),
    ("URDF033", WARN, "Material referenced but never defined"),
    ("URDF034", ERROR, "Unknown joint type"),
    ("URDF035", ERROR, "Joint missing <parent> or <child>"),
    ("URDF036", ERROR, "Element missing its name attribute"),
    ("URDF037", ERROR, "Mimic joint references an unknown joint"),
    ("URDF038", WARN, "ros2_control/transmission joint not defined in the URDF"),
    ("URDF039", WARN, "<gazebo reference> names an unknown link or joint"),
    ("URDF040", ERROR, "Invalid geometry (non-positive size or missing mesh filename)"),
    ("URDF041", INFO, "Absolute mesh path (not portable)"),
)

JOINT_TYPES = {"revolute", "continuous", "prismatic", "fixed", "floating", "planar"}
MOVING = {"revolute", "continuous", "prismatic", "floating", "planar"}
TWO_PI = 2 * math.pi


def add_arguments(p):
    p.add_argument("file", help=".urdf or .xacro file")
    p.add_argument(
        "--pkg-path",
        action="append",
        default=[],
        metavar="DIR",
        help="root(s) to search for ROS packages (package.xml); repeatable. "
        "Default: the repository/package containing FILE",
    )
    p.add_argument(
        "--xacro-arg",
        action="append",
        default=[],
        metavar="NAME:=VALUE",
        help="xacro argument mapping, repeatable (e.g. --xacro-arg prefix:=robot1_)",
    )
    p.add_argument("--no-tree", action="store_true", help="omit the link/joint tree section")


# ---------------------------------------------------------------- loading


class _Source:
    """Maps findings back to the source files (handles xacro-expanded docs)."""

    def __init__(self, main: str, files: list[str], expanded: bool):
        self.main = main
        self.expanded = expanded
        self.texts: list[tuple[str, str]] = []
        for f in files:
            try:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    self.texts.append((f, fh.read()))
            except OSError:
                pass

    def locate(self, el, tag: str | None = None, name: str | None = None):
        """Return (file, line, approx_note)."""
        if not self.expanded:
            return self.main, line_of(el), None
        if tag and name:
            esc = re.escape(name)
            pat = re.compile(rf"<{tag}\b[^>]*\bname\s*=\s*[\"']{esc}[\"']")
            for f, text in self.texts:
                m = pat.search(text)
                if m:
                    return f, text.count("\n", 0, m.start()) + 1, None
            # macro-generated names like name="${prefix}link1": match the literal tail
            for k in range(len(name), 2, -1):
                tail = re.escape(name[-k:])
                pat = re.compile(rf"<{tag}\b[^>]*\bname\s*=\s*[\"'][^\"']*\}}{tail}[\"']")
                for f, text in self.texts:
                    m = pat.search(text)
                    if m:
                        note = None if k == len(name) else "location approximate (xacro macro)"
                        return f, text.count("\n", 0, m.start()) + 1, note
            # macro call site passing the name as an argument, e.g. <xacro:create_link link_name="link_4"/>
            pat = re.compile(rf"<[\w:]+\b[^>]*=\s*[\"']{esc}[\"']")
            for f, text in self.texts:
                m = pat.search(text)
                if m:
                    return f, text.count("\n", 0, m.start()) + 1, "xacro macro call site"
        return self.main, None, "generated by xacro; line unknown"


def _is_xacro(path: str, text: str) -> bool:
    return path.endswith(".xacro") or "xmlns:xacro" in text or "<xacro:" in text


SRDF_TAGS = {"group", "group_state", "disable_collisions", "virtual_joint", "end_effector", "passive_joint",
             "disable_default_collisions"}
FRAGMENT_TAGS = {"gazebo", "ros2_control", "transmission", "material"}
# cross-reference rules that cannot be judged on a fragment (the other half lives in the including file)
FRAGMENT_SUPPRESSED = {"URDF005", "URDF007", "URDF008", "URDF033", "URDF038", "URDF039"}
_PLACEHOLDER_ARGS = 8


def _xacro_tag(el) -> str | None:
    t = el.tag if isinstance(el.tag, str) else ""
    return t.split(":", 1)[1] if t.startswith("xacro:") else None


def _source_kind(path: str, root) -> tuple[str | None, list[str]]:
    """Classify the raw (unexpanded) document: 'srdf', 'macro' (macro library) or None."""
    def flat(el, depth=0):  # look through include guards: <xacro:if value="${guard}"> ... </xacro:if>
        for c in el:
            if not isinstance(c.tag, str):
                continue
            if _xacro_tag(c) in ("if", "unless") and depth < 3:
                yield from flat(c, depth + 1)
            else:
                yield c

    kids = list(flat(root))
    tags = {c.tag for c in kids}
    top_macros = [c.get("name") or "?" for c in kids if _xacro_tag(c) == "macro"]
    if ".srdf" in os.path.basename(path).lower() or (tags & SRDF_TAGS and "link" not in tags):
        return "srdf", top_macros
    if kids and all(_xacro_tag(c) in ("macro", "property", "include", "arg") for c in kids) and \
            any(_xacro_tag(c) != "include" for c in kids):
        return "macro", top_macros
    return None, top_macros


_INCLUDE_RE = re.compile(r"<xacro:include\b[^>]*\bfilename\s*=\s*[\"']([^\"']+)[\"']")
_includer_cache: dict[tuple, list[str]] = {}


def _includers(path: str, roots: list[str], limit: int = 4000) -> list[str]:
    """Files under `roots` that <xacro:include> `path` (comments ignored). Bounded, memoized."""
    key = (path, tuple(roots))
    if key in _includer_cache:
        return _includer_cache[key]
    base = os.path.basename(path)
    out: list[str] = []
    seen = 0
    for top in roots:
        for dp, dns, fns in _walk(top):
            if seen > limit:  # the bound covers the whole walk, not just one directory
                break
            dns[:] = sorted(d for d in dns if not d.startswith(".") and d not in ("build", "install", "log"))
            for fn in sorted(fns):
                if not fn.endswith((".xacro", ".urdf")):
                    continue
                seen += 1
                if seen > limit:
                    break
                fp = os.path.join(dp, fn)
                if os.path.abspath(fp) == path or not os.path.isfile(fp):  # a fifo would block open()
                    continue
                try:
                    with open(fp, encoding="utf-8", errors="replace") as fh:
                        text = fh.read()
                except OSError:
                    continue
                if base not in text:
                    continue
                text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
                for inc in _INCLUDE_RE.findall(text):
                    if os.path.basename(inc) != base:
                        continue
                    if "$(" not in inc and "${" not in inc:
                        if os.path.normpath(os.path.join(dp, inc)) != path:
                            continue
                    else:
                        tail = re.sub(r"^.*[)}]/?", "", inc)
                        if tail and not path.endswith(os.sep + tail.lstrip("/")):
                            continue
                    out.append(fp)
                    break
    _includer_cache[key] = out
    return out


def _companions(path: str, root, roots: list[str]) -> list[str]:
    """Sibling files that define every link this file's joints reference but does not define itself
    (a fragment whose include is commented out / done by a generator). Same directory only."""
    links = {el.get("name") for el in root.findall("link")}
    refs = set()
    for j in root.findall("joint"):
        for tag in ("parent", "child"):
            e = j.find(tag)
            if e is not None and e.get("link") and e.get("link") not in links:
                refs.add(e.get("link"))
    if not refs or not links:
        return []
    d = os.path.dirname(path)
    found, files = set(), []
    for fn in sorted(os.listdir(d)):
        fp = os.path.join(d, fn)
        if fp == path or not fn.endswith((".xacro", ".urdf")):
            continue
        try:
            with open(fp, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        hit = {r for r in refs if re.search(r"<link\b[^>]*\bname\s*=\s*[\"']" + re.escape(r) + "[\"']", text)}
        if hit - found:
            files.append(fp)
            found |= hit
    return files if found == refs else []


def _skip(report: Report, what: str, path: str, includers: list[str]):
    inc = ""
    if includers:
        inc = f"; it is included by {os.path.relpath(includers[0])}" + (
            f" (+{len(includers) - 1} more)" if len(includers) > 1 else "")
    report.notes.append(f"{what}, skipped: {os.path.relpath(path)}{inc}. Run the check on the top-level "
                        "robot description instead.")
    report.meta["skipped"] = what


def _parse_mappings(items: list[str]) -> dict[str, str]:
    out = {}
    for it in items:
        if ":=" in it:
            k, v = it.split(":=", 1)
            out[k.strip()] = v
    return out


def _expand_xacro(path: str, idx: PackageIndex, mappings: dict[str, str]):
    """Return (xml_text, included_files, notes) or raise RuntimeError(msg)."""
    try:
        import xacro  # type: ignore
        import xacro.substitution_args as sa  # type: ignore
    except ImportError:
        exe = shutil.which("xacro")
        if not exe:
            raise RuntimeError(
                "this is a xacro file but the 'xacro' Python module/CLI is not available; "
                "install it with `pip install xacro` (or source ROS 2), or pass a pre-expanded .urdf"
            ) from None
        cmd = [exe, path] + [f"{k}:={v}" for k, v in mappings.items()]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "xacro failed")
        return proc.stdout, [path], ["expanded with the xacro CLI ($(find) uses your sourced ROS env)"]

    def eval_find(pkg):
        d = idx.overlay(pkg)
        if d is None:
            raise xacro.XacroException(
                f"package '{pkg}' not found under the search roots "
                f"({', '.join(idx.roots) or 'none'}); pass --pkg-path DIR"
            )
        return d

    old_find, old_dict_find = sa._eval_find, sa._eval_dict.get("find")
    sa._eval_find = eval_find
    sa._eval_dict["find"] = eval_find
    xacro.all_includes = []
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            doc = xacro.process_file(path, mappings=dict(mappings))
        text = doc.toxml()
    except Exception as e:  # xacro raises many exception types
        msg = re.sub(r"^<class '[^']+'>:\s*", "", str(e) or type(e).__name__).strip()
        if idx._overlay_root:  # never leak the temporary share/ overlay path into findings
            msg = msg.replace(idx._overlay_root + "/", "package://")
        half = len(msg) // 2
        if len(msg) > 20 and msg[:half].strip() == msg[half:].strip():
            msg = msg[:half].strip()  # xacro repeats the message when re-raising
        m = re.search(r"Undefined substitution argument\s+'?([\w-]+)", msg)
        if m:
            msg = f"undefined xacro argument '{m.group(1)}'; pass --xacro-arg {m.group(1)}:=VALUE"
        raise RuntimeError(msg) from None
    finally:
        sa._eval_find = old_find
        if old_dict_find is not None:
            sa._eval_dict["find"] = old_dict_find
        try:
            xacro.init_stacks(None)
        except Exception:
            pass
    includes = [path] + [os.path.realpath(f) for f in xacro.all_includes if isinstance(f, str)]
    # $(find) paths point into the share overlay; map them back to the source tree
    if idx._overlay_root:
        text = text.replace("file://" + idx._overlay_root + "/", "package://")
    notes = []
    warn_lines = [ln for ln in err.getvalue().splitlines() if ln.strip()]
    if warn_lines:
        notes.append("xacro said: " + " | ".join(warn_lines[:3]))
    return text, includes, notes


# ---------------------------------------------------------------- helpers


def _floats(s: str | None, n: int):
    """Parse n floats. Returns (values|None, problem|None)."""
    if s is None:
        return None, None
    parts = s.split()
    if len(parts) != n:
        return None, f"expected {n} numbers, got '{s.strip()}'"
    try:
        vals = [float(x) for x in parts]
    except ValueError:
        return None, f"not a number: '{s.strip()}'"
    if any(math.isnan(v) or math.isinf(v) for v in vals):
        return None, f"NaN/inf in '{s.strip()}'"
    return vals, None


def _float(s: str | None):
    if s is None:
        return None, None
    try:
        v = float(s)
    except ValueError:
        return None, f"not a number: '{s}'"
    if math.isnan(v) or math.isinf(v):
        return None, f"NaN/inf: '{s}'"
    return v, None


class _Ctx:
    def __init__(self, report: Report, src: _Source, fragment_of: list[str] | None = None):
        self.r = report
        self.src = src
        self.fragment_of = fragment_of or []
        self.suppressed = 0
        self.missing: dict[str, list] = {}

    def add(self, rule, msg, el=None, tag=None, name=None, fix="", evidence=None, severity=None):
        if self.fragment_of and rule in FRAGMENT_SUPPRESSED:
            self.suppressed += 1
            return
        f, line, approx = self.src.locate(el, tag, name) if el is not None or name else (self.src.main, None, None)
        if approx:
            evidence = f"{evidence}; {approx}" if evidence else approx
        self.r.add(rule, msg, file=f, line=line, fix=fix, evidence=evidence, severity=severity)


# ---------------------------------------------------------------- the check


def run(args) -> Report:
    report = Report(check=NAME, targets=[args.file], rules=RULES)
    _includer_cache.clear()  # per run: the MCP server is long-lived and files change between calls
    _basename_cache.clear()
    path = os.path.abspath(args.file)
    if os.path.isdir(path):
        cands: list[str] = []
        for d, subdirs, fs in _walk(path):  # bounded: a hint, not a scan; sorted = deterministic
            subdirs.sort()
            cands += [os.path.relpath(os.path.join(d, f), path) for f in sorted(fs)
                      if f.endswith((".urdf", ".xacro"))]
            if len(cands) > 5:
                break
        hint = f" (candidates: {', '.join(cands[:5])}{', ...' if len(cands) > 5 else ''})" if cands else ""
        report.tool_error = f"{args.file} is a directory; pass one .urdf or .urdf.xacro file{hint}"
        return report
    if not os.path.isfile(path):
        report.tool_error = f"file not found: {args.file}"
        return report
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        report.tool_error = f"cannot read {args.file}: {e.strerror or e}"
        return report
    text = raw.decode("utf-8", errors="replace")
    idx, explicit = build_index(args.pkg_path, path)
    report.meta["package_roots"] = idx.roots
    report.meta["packages_indexed"] = len(idx.packages)
    if not explicit:
        report.notes.append(
            f"package search roots auto-detected: {', '.join(idx.roots) or 'none'} "
            f"({len(idx.packages)} packages); use --pkg-path to override"
        )
    try:
        raw_root = parse_xml_string(raw)
    except XMLError as e:
        report.add("URDF001", f"XML parse error: {e}", file=path, line=e.line,
                   fix="fix the malformed XML (unclosed tag, self-closed element that is closed again later, "
                       "bad attribute quoting, stray '&')")
        return report
    is_xacro = _is_xacro(path, text)
    kind, _macros = _source_kind(path, raw_root)
    if kind == "srdf":
        _skip(report, "SRDF (MoveIt semantic description, not a URDF) file", path, [])
        return report
    if kind == "macro":
        report.meta["macros"] = _macros
        what = (f"macro file (defines {', '.join(_macros[:6])}{', ...' if len(_macros) > 6 else ''} and "
                "instantiates nothing)") if _macros else "definitions-only xacro file (args/properties, no links)"
        _skip(report, what, path, _includers(path, idx.roots))
        return report
    files = [path]
    expanded = False
    if is_xacro:
        mappings = _parse_mappings(args.xacro_arg)
        placeholders: list[str] = []

        def note_placeholders():
            if placeholders:
                report.notes.append("xacro argument(s) without default filled with placeholders: "
                                    + ", ".join(f"{a}:={mappings[a]!r}" for a in placeholders)
                                    + "; pass --xacro-arg NAME:=VALUE for the real values")
                report.meta["xacro_placeholders"] = placeholders

        while True:
            try:
                text, files, notes = _expand_xacro(path, idx, mappings)
                break
            except RuntimeError as e:
                msg = str(e)
                if "not available" in msg:
                    report.tool_error = msg
                    return report
                m = re.match(r"undefined xacro argument '([\w-]+)'", msg)
                bm = re.search(r'conditional "\$\(arg ([\w-]+)\)" evaluated to', msg)
                if bm and bm.group(1) in placeholders and mappings[bm.group(1)] != "false":
                    mappings[bm.group(1)] = "false"  # the arg is used as a boolean
                    continue
                if m and len(placeholders) < _PLACEHOLDER_ARGS and m.group(1) not in mappings:
                    a = m.group(1)
                    mappings[a] = "" if re.search(r"prefix|namespace|^ns$", a) else a
                    placeholders.append(a)
                    continue
                note_placeholders()
                pm = re.search(r"package '([^']+)' not found under the search roots", msg)
                if pm:
                    report.add("URDF003", f"xacro expansion stopped: package '{pm.group(1)}' is not under the "
                               "search roots (external dependency?); nothing else was checked", file=path,
                               severity=WARN, evidence=msg,
                               fix=f"pass --pkg-path to a checkout/workspace that contains '{pm.group(1)}' "
                                   "(in addition to this repo)")
                elif m:
                    report.add("URDF003", f"xacro argument '{m.group(1)}' has no default and could not be "
                               "guessed; nothing was checked", file=path, severity=WARN,
                               fix=f"pass --xacro-arg {m.group(1)}:=VALUE (as your launch file does)")
                elif re.search(r"name '[\w]+' is not defined|Undefined substitution", msg) and \
                        _includers(path, idx.roots):
                    inc = os.path.relpath(_includers(path, idx.roots)[0])
                    report.add("URDF003", f"xacro expansion failed on its own: {msg}; this file is included by "
                               f"{inc} and probably uses properties/args defined there", file=path, severity=WARN,
                               fix=f"run the check on {inc} (or pass the missing values with --xacro-arg)")
                else:
                    fix = ("fix the xacro error (see message); pass --pkg-path / --xacro-arg if a package or "
                           "argument could not be resolved")
                    if "No such file" in msg:
                        declared = re.findall(rb"<xacro:arg\s+name=[\"']([\w-]+)", raw)
                        if declared:
                            fix += ("; the missing path may be built from xacro args whose defaults are "
                                    "placeholders (declared: " + ", ".join(a.decode() for a in declared[:8]) + ")")
                    report.add("URDF003", f"xacro expansion failed: {msg}", file=path, fix=fix)
                return report
        report.notes.extend(notes)
        note_placeholders()
        expanded = True
        report.meta["xacro_includes"] = len(files) - 1
    src = _Source(path, files, expanded)
    try:
        root = parse_xml_string(text)
    except XMLError as e:
        report.add("URDF001", f"XML parse error: {e}", file=path, line=None if expanded else e.line,
                   fix="fix the malformed XML (unclosed tag, bad attribute quoting, stray '&')")
        return report
    if root.tag != "robot":
        report.add("URDF002", f"root element is <{root.tag}>, expected <robot>", file=path,
                   line=line_of(root), fix="wrap the description in <robot name=\"...\">")
        return report
    if expanded and root.find("link") is None:
        kids = {c.tag for c in root if isinstance(c.tag, str)}
        if _macros or b"<xacro:macro" in raw:
            _skip(report, "macro file (no links after expansion; it only defines macros)", path,
                  _includers(path, idx.roots))
            return report
        if kids <= FRAGMENT_TAGS | SRDF_TAGS:
            what = ", ".join(f"<{t}>" for t in sorted(kids)) or "nothing"
            _skip(report, f"fragment file (expands to {what} only, no links)", path, _includers(path, idx.roots))
            return report
    includers = _includers(path, idx.roots)
    # sibling fragments never include anything themselves; a file that includes is a top-level description
    companions = [] if includers or b"<xacro:include" in raw else _companions(path, root, idx.roots)
    ctx = _Ctx(report, src, includers or companions)
    model = _check_model(ctx, root, idx, explicit, os.path.dirname(path))
    _flush_missing(ctx, idx)
    if ctx.suppressed:
        rel = "is included by" if includers else "attaches to links defined in"
        frag = includers or companions
        report.notes.append(
            f"fragment: {os.path.relpath(path)} {rel} {os.path.relpath(frag[0])}"
            + (f" (+{len(frag) - 1} more)" if len(frag) > 1 else "")
            + f"; {ctx.suppressed} cross-reference finding(s) (missing/orphan links, multiple roots, undefined "
              "materials, gazebo/ros2_control refs) were not reported because the other half lives in the "
              "including file. Run the check on that file for the full tree.")
        report.meta["fragment_of"] = [os.path.relpath(i) for i in frag]
    if model and not args.no_tree:
        report.sections.append(("Link/joint tree", _render_tree(*model)))
    return report


def _check_model(ctx: _Ctx, robot, idx: PackageIndex, explicit: bool, base_dir: str):
    links: dict[str, object] = {}
    joints: dict[str, object] = {}
    for el in robot.findall("link"):
        name = el.get("name")
        if not name:
            ctx.add("URDF036", "<link> without a name attribute", el,
                    fix='add name="..." to the <link>')
            continue
        if name in links:
            ctx.add("URDF009", f"duplicate link name '{name}'", el, "link", name,
                    fix="rename one of the links (xacro: check the prefix argument of repeated macro calls)")
            continue
        links[name] = el
    joint_info = {}  # name -> (type, parent, child, el)
    for el in robot.findall("joint"):
        name = el.get("name")
        if not name:
            ctx.add("URDF036", "<joint> without a name attribute", el, fix='add name="..." to the <joint>')
            continue
        if name in joints:
            ctx.add("URDF010", f"duplicate joint name '{name}'", el, "joint", name,
                    fix="rename one of the joints (xacro: check the prefix of repeated macro calls)")
            continue
        joints[name] = el
        jtype = el.get("type", "")
        if jtype not in JOINT_TYPES:
            ctx.add("URDF034", f"joint '{name}' has unknown type '{jtype}'", el, "joint", name,
                    fix=f"use one of: {', '.join(sorted(JOINT_TYPES))}")
        p = el.find("parent")
        c = el.find("child")
        parent = p.get("link") if p is not None else None
        child = c.get("link") if c is not None else None
        if not parent or not child:
            ctx.add("URDF035", f"joint '{name}' is missing <parent link=...> or <child link=...>",
                    el, "joint", name, fix="add both <parent link=\"...\"/> and <child link=\"...\"/>")
            continue
        joint_info[name] = (jtype, parent, child, el)

    # --- references
    valid_joints = {}
    for name, (jtype, parent, child, el) in joint_info.items():
        bad = [lk for lk in (parent, child) if lk not in links]
        for lk in bad:
            ctx.add("URDF008", f"joint '{name}' references missing link '{lk}'", el, "joint", name,
                    fix=f"define <link name=\"{lk}\"/> or fix the typo/prefix in the joint")
        if not bad:
            valid_joints[name] = (jtype, parent, child, el)

    # --- tree structure
    parents_of = defaultdict(list)
    children_of = defaultdict(list)
    for name, (jtype, parent, child, el) in valid_joints.items():
        parents_of[child].append(name)
        children_of[parent].append(name)
    for lk, js in parents_of.items():
        if len(js) > 1:
            el = valid_joints[js[1]][3]
            ctx.add("URDF006", f"link '{lk}' has {len(js)} parent joints ({', '.join(js)}): "
                    "URDF must be a tree", el, "joint", js[1],
                    fix="close kinematic loops in the controller/simulator (e.g. a mimic joint or "
                        "an SDF/MJCF equality constraint), not in the URDF tree")
    roots = [lk for lk in links if lk not in parents_of]
    connected = {lk for lk in links if lk in parents_of or lk in children_of}
    if not links:
        ctx.add("URDF004", "robot has no <link> elements (macro-only xacro file?)", robot,
                fix="point the check at the top-level robot description that instantiates the macros")
        return None
    if not roots:
        ctx.add("URDF004", "no root link: every link has a parent joint (kinematic loop)", robot,
                fix="remove the joint that closes the loop")
    orphans = [lk for lk in roots if lk not in connected] if len(links) > 1 else []
    tree_roots = [lk for lk in roots if lk in connected] or roots[:1]
    for lk in orphans:
        ctx.add("URDF007", f"link '{lk}' is not connected by any joint", links[lk], "link", lk,
                fix=f"attach '{lk}' with a joint (e.g. fixed) or delete it; urdfdom rejects multiple roots")
    if len(tree_roots) > 1:
        ctx.add("URDF005", f"multiple root links: {', '.join(tree_roots)}", links[tree_roots[1]], "link",
                tree_roots[1], fix="connect the sub-trees with a joint so there is exactly one root link")
    # cycles not reachable from any root
    reachable = set()
    stack = list(tree_roots)
    while stack:
        lk = stack.pop()
        if lk in reachable:
            continue
        reachable.add(lk)
        for j in children_of.get(lk, []):
            stack.append(valid_joints[j][2])
    if roots:
        loop_links = sorted(lk for lk in connected if lk not in reachable)
        if loop_links:
            ctx.add("URDF006", f"links in a kinematic loop (unreachable from root): {', '.join(loop_links[:8])}",
                    links[loop_links[0]], "link", loop_links[0], fix="break the cycle: a link may have only one parent")

    root_set = set(roots)
    # --- joints
    for name, (jtype, parent, child, el) in joint_info.items():
        _check_joint(ctx, name, jtype, el, joints)
    # --- links
    fixed_children = defaultdict(list)
    for name, (jtype, parent, child, el) in valid_joints.items():
        if jtype == "fixed":
            fixed_children[parent].append(child)
    parent_type = {child: jtype for (jtype, parent, child, el) in valid_joints.values()}
    for lk, el in links.items():
        _check_link(ctx, lk, el, lk in root_set, parent_type.get(lk), fixed_children, links, idx, base_dir)
    no_col = [lk for lk, el in links.items() if el.find("visual") is not None and el.find("collision") is None]
    if no_col:
        ctx.add("URDF031", f"{len(no_col)} link(s) have a visual but no collision geometry: "
                f"{', '.join(no_col[:10])}{' ...' if len(no_col) > 10 else ''}", links[no_col[0]], "link",
                no_col[0], fix="add a (simplified) <collision> to links that can touch anything; "
                "ignore for purely visual parts")
    _check_materials(ctx, robot, links)
    _check_refs(ctx, robot, links, joints)
    _check_rep103(ctx, valid_joints, tree_roots)
    _check_numbers(ctx, robot)
    return links, valid_joints, tree_roots


def _check_joint(ctx, name, jtype, el, joints):
    def add(rule, msg, fix, evidence=None):
        ctx.add(rule, msg, el, "joint", name, fix=fix, evidence=evidence)

    lim = el.find("limit")
    if jtype in ("revolute", "prismatic"):
        if lim is None:
            add("URDF018", f"{jtype} joint '{name}' has no <limit>",
                "add <limit lower=\"..\" upper=\"..\" effort=\"..\" velocity=\"..\"/> "
                "(urdfdom rejects revolute/prismatic joints without limits)")
    if lim is not None:
        missing = [a for a in ("effort", "velocity") if lim.get(a) is None]
        if missing:
            add("URDF019", f"joint '{name}' <limit> is missing {' and '.join(missing)}",
                "add " + " and ".join(a + '="..."' for a in missing) + "; urdfdom requires both")
        lo, e1 = _float(lim.get("lower"))
        hi, e2 = _float(lim.get("upper"))
        if jtype in ("revolute", "prismatic") and not (e1 or e2):
            lo_v = 0.0 if lo is None else lo
            hi_v = 0.0 if hi is None else hi
            if lo_v > hi_v:
                add("URDF020", f"joint '{name}' lower limit {lo_v} > upper limit {hi_v}",
                    "swap lower/upper (check sign conventions and degrees vs radians)")
            elif lo_v == hi_v:
                why = " (lower/upper omitted: both default to 0)" if lo is None and hi is None else ""
                add("URDF021", f"joint '{name}' cannot move: lower == upper == {lo_v}{why}",
                    "set a real range, or make the joint type=\"fixed\" if it is not meant to move")
        if jtype == "continuous" and (lim.get("lower") is not None or lim.get("upper") is not None):
            add("URDF022", f"continuous joint '{name}' has lower/upper limits, which are ignored",
                "use type=\"revolute\" if the range must be limited, else drop lower/upper")
    ax = el.find("axis")
    if ax is not None and jtype in ("revolute", "continuous", "prismatic", "planar"):
        vals, prob = _floats(ax.get("xyz"), 3)
        if vals is not None:
            n = math.sqrt(sum(v * v for v in vals))
            if n < 1e-9:
                add("URDF023", f"joint '{name}' axis is zero-length ({ax.get('xyz')})",
                    "set a unit axis, e.g. xyz=\"0 0 1\"")
            elif abs(n - 1.0) > 1e-3:
                add("URDF024", f"joint '{name}' axis {ax.get('xyz')} has length {n:.4g}, not 1",
                    "normalize the axis vector (some parsers do not normalize it for you)")
    mim = el.find("mimic")
    if mim is not None:
        target = mim.get("joint")
        if not target or target not in joints:
            add("URDF037", f"joint '{name}' mimics unknown joint '{target}'",
                "point <mimic joint=...> at an existing joint name")


def _group_has_inertial(lk, links, fixed_children, seen=None):
    seen = seen or set()
    if lk in seen:
        return False
    seen.add(lk)
    if links[lk].find("inertial") is not None:
        return True
    return any(_group_has_inertial(c, links, fixed_children, seen) for c in fixed_children.get(lk, []))


def _origin(el):
    o = el.find("origin") if el is not None else None
    xyz, _ = _floats(o.get("xyz") if o is not None else None, 3)
    rpy, _ = _floats(o.get("rpy") if o is not None else None, 3)
    return (xyz or [0.0, 0.0, 0.0]), (rpy or [0.0, 0.0, 0.0])


def _check_link(ctx, lk, el, is_root, ptype, fixed_children, links, idx, base_dir):
    def add(rule, msg, fix, evidence=None):
        ctx.add(rule, msg, el, "link", lk, fix=fix, evidence=evidence)

    moving = ptype in MOVING
    inertial = el.find("inertial")
    bbox = _link_bbox(ctx, lk, el, idx, base_dir)
    if inertial is None:
        if moving and not _group_has_inertial(lk, links, fixed_children):
            add("URDF011", f"link '{lk}' (child of a {ptype} joint) has no <inertial>",
                "add <inertial> with mass/inertia; simulators (Gazebo) drop links without one")
    else:
        mass_el = inertial.find("mass")
        mass, prob = _float(mass_el.get("value") if mass_el is not None else None)
        if mass_el is None or mass_el.get("value") is None:
            add("URDF012", f"link '{lk}' <inertial> has no <mass value=...>",
                "add <mass value=\"...\"/> in kilograms")
            mass = None
        elif prob:
            mass = None  # reported by URDF028
        elif mass < 0:
            add("URDF012", f"link '{lk}' has negative mass {mass}", "use a positive mass in kg")
            mass = None
        elif mass == 0 and moving:
            add("URDF013", f"link '{lk}' (child of a {ptype} joint) has zero mass",
                "give it a small positive mass; zero-mass moving links destabilise physics engines")
        _check_inertia(ctx, lk, el, inertial, mass, bbox)


def _check_inertia(ctx, lk, el, inertial, mass, bbox):
    def add(rule, msg, fix, evidence=None):
        ctx.add(rule, msg, el, "link", lk, fix=fix, evidence=evidence)

    it = inertial.find("inertia")
    if it is None or mass is None or mass <= 0:
        return
    keys = ("ixx", "ixy", "ixz", "iyy", "iyz", "izz")
    vals = {}
    for k in keys:
        v, prob = _float(it.get(k, "0"))
        if prob:
            return
        vals[k] = v
    m = [
        [vals["ixx"], vals["ixy"], vals["ixz"]],
        [vals["ixy"], vals["iyy"], vals["iyz"]],
        [vals["ixz"], vals["iyz"], vals["izz"]],
    ]
    ev = geom.sym_eigenvalues(m)
    scale = max(abs(x) for x in ev) or 0.0
    evid = "principal moments " + ", ".join(f"{x:.3g}" for x in ev)
    if scale == 0.0:
        add("URDF015", f"link '{lk}' has mass {mass:g} but an all-zero inertia tensor",
            "compute the inertia from the geometry (e.g. box: m(y²+z²)/12 ...) or the CAD tool", evid)
        return
    # URDF values are typed with a few significant digits: a principal moment of -1e-12 next to 1e-6 is
    # rounding of a singular (zero-moment) tensor, not a negative one. Only clearly negative is URDF014.
    tol = 1e-6 * scale
    if ev[0] < -1e-4 * scale:
        add("URDF014", f"link '{lk}' inertia tensor is not positive semi-definite", (
            "recompute the inertia; check sign of products of inertia (ixy/ixz/iyz) and units"), evid)
        return
    if ev[0] <= tol:
        add("URDF015", f"link '{lk}' inertia has a zero principal moment",
            "use a full 3D inertia (MuJoCo/Drake reject singular inertia; Gazebo may explode)", evid)
    a, b, c = ev
    if a + b < c * (1 - 1e-3) - tol:
        add("URDF016", f"link '{lk}' inertia violates the triangle inequality ({a:.3g} + {b:.3g} < {c:.3g})",
            "no rigid body can have these moments; recompute the inertia from geometry/CAD", evid)
    if bbox is not None:
        bbox, full = bbox
        dims = [bbox[1][i] - bbox[0][i] for i in range(3)]
        diag2 = sum(d * d for d in dims)
        big = max(dims)
        if full is not None:
            dims_full = [full[1][i] - full[0][i] for i in range(3)]
            upper = mass * sum(d * d for d in dims_full)
        else:
            upper = math.inf  # a mesh we could not measure: the link may be larger than the shapes we know
        if diag2 > 0:
            lower = mass * big * big / 12.0
            if c > 10 * upper:
                dims = dims_full
                add("URDF017", f"link '{lk}' inertia ({c:.3g} kg·m²) is >10x larger than possible for "
                    f"{mass:g} kg within its {_dims(dims)} geometry",
                    "check units (kg·m², not g·mm²/kg·mm²) and that the values belong to this link", evid)
            elif c < 1e-3 * lower:
                add("URDF017", f"link '{lk}' inertia ({c:.3g} kg·m²) is >1000x smaller than expected for "
                    f"{mass:g} kg spread over its {_dims(dims)} geometry",
                    "placeholder inertia? compute it from the geometry; tiny inertia makes simulation "
                    "unstable", evid)


_UNMEASURED = object()


def _dims(d):
    return "x".join(f"{v:.3g}" for v in d) + " m"


def _link_bbox(ctx, lk, el, idx, base_dir):
    """Validate geometry/meshes of a link and return its bbox (collision preferred)."""
    boxes = {"collision": [], "visual": []}
    complete = {"collision": True, "visual": True}
    unresolved = {"collision": False, "visual": False}  # a shape we could not even locate (missing pkg/file)
    for kind in ("collision", "visual"):
        for part in el.findall(kind):
            g = part.find("geometry")
            if g is None or len(g) == 0:
                ctx.add("URDF040", f"link '{lk}' has a <{kind}> without geometry", el, "link", lk,
                        fix="add <geometry> with a box/cylinder/sphere/mesh")
                complete[kind] = False
                continue
            shape = g[0]
            half = _shape_half_extents(ctx, lk, el, kind, shape, idx, base_dir)
            if half is _UNMEASURED:
                complete[kind] = False
                continue
            if half is None:
                complete[kind] = False
                unresolved[kind] = True
                continue
            center, h = half
            xyz, rpy = _origin(part)
            boxes[kind].append(geom.transform_box(center, h, geom.rpy_to_matrix(*rpy), tuple(xyz)))
        mat = None
        if kind == "visual":
            for part in el.findall("visual"):
                mat = part.find("material")
                if mat is not None:
                    tex = mat.find("texture")
                    if tex is not None and tex.get("filename"):
                        _check_uri(ctx, lk, el, tex.get("filename"), idx, base_dir, "texture")
    def union(bs):
        return (tuple(min(b[0][i] for b in bs) for i in range(3)), tuple(max(b[1][i] for b in bs) for i in range(3)))

    pref = next((union(boxes[k]) for k in ("collision", "visual") if boxes[k] and complete[k]), None)
    # the "too large for its size" test needs the full extent: every visual and collision shape measured
    # unknown size only matters when a shape could not be located at all (baxter: dummy collision sphere,
    # real size in a mesh from a package outside the roots); an existing mesh in an unreadable format is the
    # same file the collision approximates, so the measured shapes stand in for it
    full = None
    if pref and not (unresolved["collision"] or unresolved["visual"]):
        full = union(boxes["collision"] + boxes["visual"])
    return (pref, full) if pref else None


def _shape_half_extents(ctx, lk, el, kind, shape, idx, base_dir):
    def bad(msg):
        ctx.add("URDF040", f"link '{lk}' {kind}: {msg}", el, "link", lk,
                fix="use strictly positive dimensions in metres")

    t = shape.tag
    if t == "box":
        v, prob = _floats(shape.get("size"), 3)
        if v is None:
            if not prob:
                bad("<box> without size")
            return None
        if min(v) <= 0:
            bad(f"<box size=\"{shape.get('size')}\"> has a non-positive dimension")
            return None
        return (0.0, 0.0, 0.0), (v[0] / 2, v[1] / 2, v[2] / 2)
    if t == "cylinder":
        r, p1 = _float(shape.get("radius"))
        h, p2 = _float(shape.get("length"))
        if r is None or h is None:
            if not (p1 or p2):
                bad("<cylinder> needs radius and length")
            return None
        if r <= 0 or h <= 0:
            bad(f"<cylinder radius=\"{r}\" length=\"{h}\"> has a non-positive dimension")
            return None
        return (0.0, 0.0, 0.0), (r, r, h / 2)
    if t == "sphere":
        r, p1 = _float(shape.get("radius"))
        if r is None:
            if not p1:
                bad("<sphere> needs radius")
            return None
        if r <= 0:
            bad(f"<sphere radius=\"{r}\"> is non-positive")
            return None
        return (0.0, 0.0, 0.0), (r, r, r)
    if t == "mesh":
        fn = shape.get("filename")
        if not fn:
            bad("<mesh> without filename")
            return None
        scale, prob = _floats(shape.get("scale"), 3)
        if scale is None:
            scale = [1.0, 1.0, 1.0]
        resolved = _check_uri(ctx, lk, el, fn, idx, base_dir, "mesh")
        if not resolved:
            return None
        bb = geom.mesh_bbox(resolved)
        if bb is None:
            return _UNMEASURED  # the file exists, we just cannot read its extent (e.g. .dae)
        lo = [bb[0][i] * scale[i] for i in range(3)]
        hi = [bb[1][i] * scale[i] for i in range(3)]
        lo, hi = [min(a, b) for a, b in zip(lo, hi)], [max(a, b) for a, b in zip(lo, hi)]
        extent = max(hi[i] - lo[i] for i in range(3))
        ev = f"mesh bbox {_dims([hi[i] - lo[i] for i in range(3)])} after scale {shape.get('scale') or '1 1 1'}"
        if extent > 10.0:
            ctx.add("URDF027", f"link '{lk}' {kind} mesh is {extent:.3g} m across — likely modelled in "
                    "millimetres", el, "link", lk,
                    fix='add scale="0.001 0.001 0.001" to the <mesh> (or re-export the mesh in metres)',
                    evidence=ev + f"; {fn}")
        elif 0 < extent < 1e-3:
            ctx.add("URDF027", f"link '{lk}' {kind} mesh is only {extent * 1000:.3g} mm across — scale "
                    "applied twice?", el, "link", lk,
                    fix="remove the scale attribute if the mesh is already in metres",
                    evidence=ev + f"; {fn}")
        center = tuple((lo[i] + hi[i]) / 2 for i in range(3))
        half = tuple((hi[i] - lo[i]) / 2 for i in range(3))
        return center, half
    return None


def _check_uri(ctx, lk, el, uri, idx, base_dir, what):
    path, reason = idx.resolve_url(uri, base_dir)
    if path is None:
        if reason and "not found" in reason:
            ctx.add("URDF026", f"link '{lk}' {what} '{uri}': {reason}", el, "link", lk,
                    fix="pass --pkg-path pointing at the workspace that contains this package "
                        "(external packages are fine; this is informational)")
        return None
    if uri.startswith("file://") or os.path.isabs(uri):
        ctx.add("URDF041", f"link '{lk}' {what} uses an absolute path '{uri}'", el, "link", lk,
                fix="use package://<pkg>/... so the description works on other machines")
    if not os.path.isfile(path):
        ctx.missing.setdefault(os.path.dirname(path), []).append((lk, what, uri, el, path))
        return None
    return path


_MISSING_GROUP = 4
_basename_cache: dict[tuple, dict] = {}


def _basename_index(roots, limit=60000):
    key = tuple(roots)
    if key not in _basename_cache:
        out: dict[str, list[str]] = defaultdict(list)
        n = 0
        for top in roots:
            for dp, dns, fns in _walk(top):
                dns[:] = sorted(d for d in dns if not d.startswith(".") and d not in ("build", "install", "log"))
                for fn in sorted(fns):
                    out[fn.lower()].append(os.path.join(dp, fn))
                n += len(fns)
                if n > limit:
                    break
        _basename_cache[key] = out
    return _basename_cache[key]


def _flush_missing(ctx, idx):
    """Report missing mesh/texture files; many misses in one directory become one finding."""
    fix = ("fix the path/case of the file name, or add the file; check install(DIRECTORY ...) puts it under "
           "share/<pkg>/")
    for d, items in sorted(ctx.missing.items()):
        if len(items) < _MISSING_GROUP:
            for lk, what, uri, el, path in items:
                hint = _elsewhere(idx, path, ctx.src.main)
                ctx.add("URDF025", f"link '{lk}' {what} file not found: '{uri}'", el, "link", lk, fix=fix,
                        evidence=f"resolved to {path}" + (f"; a file with this name exists at {hint}" if hint else ""))
            continue
        lk, what, uri, el, path = items[0]
        state = "does not exist" if not os.path.isdir(d) else (
            "is empty" if not os.listdir(d) else "exists but lacks these files")
        links = sorted({it[0] for it in items})
        hint = _elsewhere(idx, path, ctx.src.main)
        ctx.add("URDF025", f"{len(items)} mesh/texture files not found under '{uri.rsplit('/', 1)[0]}/' "
                f"(links {', '.join(links[:5])}{', ...' if len(links) > 5 else ''})", el, "link", lk,
                fix=fix + "; if the meshes are generated, downloaded or copied at install time, run that step "
                "or point --pkg-path at the installed share/ tree",
                evidence=f"directory {d} {state}" + (f"; e.g. {os.path.basename(path)} exists at {hint}" if hint
                                                       else ""))


def _elsewhere(idx, path, near=None):
    hits = [h for h in _basename_index(idx.roots).get(os.path.basename(path).lower(), []) if h != path]
    if not hits:
        return None
    if near:  # prefer the copy closest to the file being checked (e.g. batch/hank/meshes for batch/hank/urdf)
        hits.sort(key=lambda h: (-len(os.path.commonpath([os.path.abspath(h), os.path.abspath(near)])), h))
    return os.path.relpath(hits[0]) + (f" (+{len(hits) - 1} more)" if len(hits) > 1 else "")


def _color_key(mat):
    c = mat.find("color")
    if c is not None:
        vals, _ = _floats(c.get("rgba"), 4)
        return ("rgba", tuple(round(v, 4) for v in vals) if vals else c.get("rgba"))
    t = mat.find("texture")
    if t is not None:
        return ("texture", t.get("filename"))
    return None


def _check_materials(ctx, robot, links):
    defs: dict[str, list] = defaultdict(list)
    for mat in robot.findall("material"):
        key = _color_key(mat)
        if mat.get("name") and key:
            defs[mat.get("name")].append((key, mat, None))
    refs = []
    for lk, el in links.items():
        for vis in el.findall("visual"):
            mat = vis.find("material")
            if mat is None or not mat.get("name"):
                continue
            key = _color_key(mat)
            if key:
                defs[mat.get("name")].append((key, mat, lk))
            else:
                refs.append((mat.get("name"), lk, el))
    for name, entries in defs.items():
        keys = {k for k, _, _ in entries}
        if len(keys) > 1:
            _, mat, lk = entries[1]
            ctx.add("URDF032", f"material '{name}' is defined with {len(keys)} different colors/textures",
                    mat if lk is None else links[lk], "material", name,
                    fix="give each distinct color its own material name; the first definition wins",
                    evidence="; ".join(f"{k[0]}={k[1]}" for k in sorted(keys, key=str)))
    for name, lk, el in refs:
        if name not in defs:
            ctx.add("URDF033", f"link '{lk}' uses material '{name}' which is never defined", el, "link", lk,
                    fix=f"define <material name=\"{name}\"><color rgba=\"...\"/></material> at robot level "
                        "(did you forget to include the materials xacro?)")


def _check_refs(ctx, robot, links, joints):
    for rc in robot.iter("ros2_control"):
        for j in rc.findall("joint"):
            n = j.get("name")
            if n and n not in joints:
                ctx.add("URDF038", f"<ros2_control name=\"{rc.get('name')}\"> joint '{n}' is not a URDF joint",
                        j, "joint", n,
                        fix="match the joint name exactly (including any xacro prefix) or remove it")
    for tr in robot.iter("transmission"):
        for j in tr.findall("joint"):
            n = j.get("name")
            if n and n not in joints:
                ctx.add("URDF038", f"<transmission name=\"{tr.get('name')}\"> joint '{n}' is not a URDF joint",
                        j, "joint", n, fix="match the joint name exactly or remove the transmission")
    for gz in robot.findall("gazebo"):
        ref = gz.get("reference")
        if ref and ref not in links and ref not in joints:
            ctx.add("URDF039", f"<gazebo reference=\"{ref}\"> matches no link or joint", gz, "gazebo", None,
                    fix="use the exact link/joint name; note fixed-joint children are merged into the parent "
                        "in Gazebo")


def _check_numbers(ctx, robot):
    for el in robot.iter():
        for attr, n in (("xyz", 3), ("rpy", 3), ("rgba", 4), ("size", 3), ("scale", 3)):
            s = el.get(attr)
            if s is None:
                continue
            vals, prob = _floats(s, n)
            if prob:
                ctx.add("URDF028", f"<{el.tag} {attr}=\"{s}\">: {prob}", el, fix="use plain decimal numbers "
                        "(radians, metres); check xacro math produced a number")
            elif attr == "rpy" and any(abs(v) > TWO_PI + 1e-3 for v in vals):
                ctx.add("URDF029", f"<{el.tag} rpy=\"{s}\"> has |angle| > 2π — degrees instead of radians?",
                        el, fix="URDF angles are radians: use ${radians(90)} in xacro or 1.5708")
        for attr in ("value", "ixx", "ixy", "ixz", "iyy", "iyz", "izz", "lower", "upper", "effort",
                     "velocity", "radius", "length", "multiplier", "offset"):
            s = el.get(attr)
            if s is None or el.tag in ("param", "plugin", "state_interface", "command_interface"):
                continue
            if el.tag not in ("mass", "inertia", "limit", "cylinder", "sphere", "mimic", "safety_controller"):
                continue
            _, prob = _float(s)
            if prob:
                ctx.add("URDF028", f"<{el.tag} {attr}=\"{s}\">: {prob}", el,
                        fix="use a plain decimal number; check xacro math produced a number")


def _check_rep103(ctx, valid_joints, tree_roots):
    """Info-level: wheel spin axes should be ±Y in the base frame (x forward, z up)."""
    if len(tree_roots) != 1:
        return
    children = defaultdict(list)
    for name, (jtype, parent, child, el) in valid_joints.items():
        children[parent].append(name)
    rot_of = {tree_roots[0]: geom.IDENTITY}
    stack = [tree_roots[0]]
    hits = []
    while stack:
        lk = stack.pop()
        for j in children.get(lk, []):
            jtype, parent, child, el = valid_joints[j]
            _, rpy = _origin(el)
            r = geom.mat_mul(rot_of[lk], geom.rpy_to_matrix(*rpy))
            rot_of[child] = r
            stack.append(child)
            low = (j + " " + child).lower()
            if jtype == "continuous" and "wheel" in low and not any(
                k in low for k in ("caster", "steer", "swivel", "pivot")
            ):
                ax = el.find("axis")
                vals, _ = _floats(ax.get("xyz") if ax is not None else "1 0 0", 3)
                if not vals:
                    continue
                w = geom.mat_vec(r, vals)
                n = math.sqrt(sum(x * x for x in w)) or 1.0
                w = [x / n for x in w]
                dom = max(range(3), key=lambda i: abs(w[i]))
                if dom != 1 and abs(w[dom]) > 0.9:
                    hits.append((j, el, "xyz"[dom]))
    for j, el, axis in hits[:4]:
        ctx.add("URDF030", f"wheel joint '{j}' spins about the base {axis.upper()} axis; with REP-103 "
                f"(x forward, y left, z up) drive wheels spin about Y", el, "joint", j,
                fix="if the robot is modelled Y-up or Y-forward, rotate the base so x is forward and z up; "
                    "ignore for omni/mecanum or steering designs")


def _render_tree(links, valid_joints, roots, limit=300):
    children = defaultdict(list)
    for name, (jtype, parent, child, el) in valid_joints.items():
        children[parent].append((name, jtype, child))
    lines = []
    types = defaultdict(int)
    for _, (jtype, _, _, _) in valid_joints.items():
        types[jtype] += 1
    dof = sum(1 for j in valid_joints.values() if j[0] in ("revolute", "continuous", "prismatic")
              and j[3].find("mimic") is None)
    lines.append(f"{len(links)} links, {len(valid_joints)} joints "
                 f"({', '.join(f'{v} {k}' for k, v in sorted(types.items()))}); {dof} actuated DOF")

    def walk(lk, prefix, seen):
        for i, (jn, jt, ch) in enumerate(sorted(children.get(lk, []), key=lambda x: x[0])):
            if len(lines) >= limit:
                return
            last = i == len(children[lk]) - 1
            lines.append(f"{prefix}{'└── ' if last else '├── '}{ch}  [{jt} {jn}]")
            if ch not in seen:
                walk(ch, prefix + ("    " if last else "│   "), seen | {ch})

    for r in roots:
        lines.append(r)
        walk(r, "", {r})
    if len(lines) >= limit:
        lines.append("... (truncated)")
    return "\n".join(lines)
