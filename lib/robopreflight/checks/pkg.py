"""`pkg` check: static audit of ROS 2 packages + colcon build-log classifier."""

from __future__ import annotations

import ast
import configparser
import os
import re
import stat
from dataclasses import dataclass, field

from .. import cmake_lite
from ..core import ERROR, INFO, WARN, Report, rules_table
from ..pkg_tables import (
    CMAKE_COMMAND_PROVIDERS,
    IGNORED_FIND_PACKAGES,
    PY_MODULE_KEYS,
    ROS_PY_PACKAGES,
    SYMBOL_HINTS,
    SYSTEM_FIND_PACKAGES,
    header_hint,
)
from ..rospkg_lite import discover
from ..xmlutil import XMLError, line_of, parse_xml_file
from ..core import walk as _walk

TIER = "free"
NAME = "pkg"
SUMMARY = "ROS 2 package audit (package.xml/CMake/setup.py) and colcon build-log classifier"

RULES = rules_table(
    ("PKG001", ERROR, "package.xml cannot be parsed or has no <name>"),
    ("PKG002", WARN, "find_package() dependency not declared in package.xml"),
    ("PKG003", WARN, "ament_target_dependencies() uses a package that was never find_package()d"),
    ("PKG004", INFO, "Declared dependency never referenced in the package"),
    ("PKG005", ERROR, "ament_cmake package without ament_package()"),
    ("PKG006", WARN, "Resource directory not installed by CMake"),
    ("PKG007", ERROR, "install(PROGRAMS) script has no shebang"),
    ("PKG008", ERROR, "install(PROGRAMS/FILES/DIRECTORY) source does not exist"),
    ("PKG009", WARN, "Resource directory not installed by setup.py data_files"),
    ("PKG010", ERROR, "console_scripts entry point module does not exist"),
    ("PKG011", WARN, "console_scripts entry point function not found in module"),
    ("PKG012", ERROR, "ament_python package missing resource/<name> marker file"),
    ("PKG013", ERROR, "Package name mismatch (package.xml / setup.py / setup.cfg / resource)"),
    ("PKG014", WARN, "setup.cfg does not install scripts to lib/<pkg> (ros2 run cannot find them)"),
    ("PKG015", INFO, "setup.cfg uses deprecated dash-separated keys"),
    ("PKG016", WARN, "Installed script is not executable in the source tree (breaks --symlink-install)"),
    ("PKG017", INFO, "install(DIRECTORY dir/ ...) trailing slash flattens the directory"),
    ("PKG018", WARN, "CMake command used without find_package() of its provider"),
    ("PKG019", WARN, "package.xml has no <export><build_type>"),
    ("PKG020", ERROR, "build_type does not match the build files present"),
    ("PKG021", WARN, "CMake project() name differs from package.xml name"),
    ("PKG022", ERROR, "Interface package missing <member_of_group>rosidl_interface_packages"),
    ("PKG023", WARN, "Interface package missing rosidl_default_generators buildtool dependency"),
    ("PKG024", WARN, "Interface package missing rosidl_default_runtime exec dependency"),
    ("PKG025", ERROR, "Duplicate package name in the workspace"),
    ("PKG026", WARN, "Python code imports a ROS package not declared in package.xml"),
    ("PKG027", INFO, "Launch file uses a package not declared as a run dependency"),
    ("PKG028", ERROR, "setup.py data_files lists a directory instead of files"),
    ("PKG029", INFO, "ROS 1 (catkin) package skipped"),
    ("PKG030", ERROR, "ament_python_install_package() target directory missing or not a package"),
    # ---- build log classifier
    ("LOG001", ERROR, "Missing header: dependency not declared/found"),
    ("LOG002", ERROR, "CMake could not find a package configuration file"),
    ("LOG003", ERROR, "Undefined reference at link time"),
    ("LOG004", ERROR, "Python module not found"),
    ("LOG005", ERROR, "setuptools / colcon --symlink-install incompatibility"),
    ("LOG006", ERROR, "ament_python install error (data_files / resource marker)"),
    ("LOG007", ERROR, "Unknown CMake command (provider package not found)"),
    ("LOG008", ERROR, "Interface package missing member_of_group"),
    ("LOG009", ERROR, "Compiler killed (out of memory)"),
    ("LOG010", ERROR, "Stale CMake cache (workspace moved or build dir reused)"),
    ("LOG011", ERROR, "empy 4.x incompatible with rosidl"),
    ("LOG012", ERROR, "ROS environment not sourced (ament_cmake not found)"),
    ("LOG013", ERROR, "Duplicate package names in workspace"),
    ("LOG014", INFO, "colcon summary: failed packages"),
    ("LOG015", ERROR, "ament_target_dependencies() package not found before"),
    ("LOG016", ERROR, "Source file listed in CMake does not exist"),
    ("LOG017", INFO, "Harmless setuptools deprecation warning"),
)

RESOURCE_DIRS = ("launch", "config", "params", "urdf", "meshes", "rviz", "maps", "worlds", "models",
                 "behavior_trees", "description")
# linters that ament_lint_common depends on (declaring it as test_depend provides them)
AMENT_LINT_COMMON = {"ament_cmake_copyright", "ament_cmake_cppcheck", "ament_cmake_cpplint", "ament_cmake_flake8",
                     "ament_cmake_lint_cmake", "ament_cmake_pep257", "ament_cmake_uncrustify", "ament_cmake_xmllint"}


def _provided_by_declared(p, dep) -> bool:
    """A declared dependency that is documented to bring `dep` with it."""
    if dep == "ament_cmake" and (p.declared("ament_cmake_ros") or p.declared("ament_cmake_auto")):
        return True
    if dep in AMENT_LINT_COMMON and p.declared("ament_lint_common"):
        return True
    return False


DEP_TAGS = ("depend", "build_depend", "build_export_depend", "buildtool_depend", "buildtool_export_depend",
            "exec_depend", "run_depend", "test_depend", "doc_depend")
TEXT_EXT = {".txt", ".cmake", ".py", ".xml", ".yaml", ".yml", ".xacro", ".urdf", ".cpp", ".hpp", ".h",
            ".c", ".cc", ".cxx", ".hh", ".launch", ".sdf", ".world", ".srdf", ".cfg", ".in", ".json", ".rviz",
            ".msg", ".srv", ".action", ".idl", ".md", ".sh", ".toml"}
UNUSED_EXEMPT_PREFIX = ("ament_", "rosidl_", "launch", "ros2", "python3-", "rclpy", "rclcpp", "rmw_",
                        "rcl", "builtin_interfaces")


def add_arguments(p):
    p.add_argument("paths", nargs="*", default=[], help="workspace/package directories (default: .)")
    p.add_argument("--package", action="append", default=[], metavar="NAME",
                   help="only audit these packages (repeatable)")
    p.add_argument("--log", metavar="FILE", help="classify errors in a colcon/CMake/compiler log file")
    p.add_argument("--no-unused", action="store_true", help="skip the declared-but-unused info rule (PKG004)")


# ------------------------------------------------------------------ model


@dataclass
class Pkg:
    name: str
    dir: str
    xml: str
    root: object
    build_type: str | None
    deps: dict[str, list[tuple[str, int | None]]] = field(default_factory=dict)  # key -> [(tag, line)]
    groups: list[str] = field(default_factory=list)

    def declared(self, key: str, tags=None) -> bool:
        if key not in self.deps:
            return False
        return tags is None or any(t in tags for t, _ in self.deps[key])

    def path(self, *p) -> str:
        return os.path.join(self.dir, *p)


def load_pkg(d: str, report: Report) -> Pkg | None:
    xml = os.path.join(d, "package.xml")
    try:
        root = parse_xml_file(xml)
    except XMLError as e:
        report.add("PKG001", f"package.xml is not valid XML: {e}", file=xml, line=e.line,
                   fix="fix the XML syntax; colcon ignores packages it cannot parse")
        return None
    name_el = root.find("name")
    if name_el is None or not (name_el.text or "").strip():
        report.add("PKG001", "package.xml has no <name>", file=xml, line=line_of(root),
                   fix="add <name>your_package</name>")
        return None
    bt = None
    exp = root.find("export")
    if exp is not None:
        b = exp.find("build_type")
        if b is not None and (b.text or "").strip():
            bt = b.text.strip()
    pkg = Pkg(name_el.text.strip(), d, xml, root, bt)
    for tag in DEP_TAGS:
        for el in root.findall(tag):
            key = (el.text or "").strip()
            if key:
                pkg.deps.setdefault(key, []).append((tag, line_of(el)))
    pkg.groups = [(el.text or "").strip() for el in root.findall("member_of_group")]
    return pkg


def _is_catkin(pkg: Pkg) -> bool:
    if pkg.build_type == "catkin":
        return True
    return pkg.build_type is None and pkg.declared("catkin")


def _ros_like(name: str) -> bool:
    return bool(re.fullmatch(r"[a-z][a-z0-9_]*", name))


# ------------------------------------------------------------------ run


def run(args) -> Report:
    targets = list(args.paths) + ([f"--log {args.log}"] if args.log else [])
    report = Report(check=NAME, targets=targets or ["."], rules=RULES)
    if args.log:
        if not os.path.isfile(args.log):
            report.tool_error = f"log file not found: {args.log}"
            return report
        classify_log(args.log, report)
        if not args.paths:
            return report
    roots = args.paths or ["."]
    for r in roots:
        if not os.path.isdir(r):
            report.tool_error = f"not a directory: {r}"
            return report
    idx = discover(roots)
    for name, dirs in idx.duplicates.items():
        for d in dirs[1:]:
            report.add("PKG025", f"package name '{name}' is used by {len(dirs)} directories",
                       file=os.path.join(d, "package.xml"),
                       fix="rename one package or add a COLCON_IGNORE file to the copy you do not want built",
                       evidence="; ".join(dirs))
    for d in idx.invalid:
        load_pkg(d, report)  # reports PKG001
    pkgs: list[Pkg] = []
    for name in sorted(idx.packages):
        if args.package and name not in args.package:
            continue
        p = load_pkg(idx.packages[name], report)
        if p:
            pkgs.append(p)
    if not idx.packages:
        report.notes.append("no package.xml found under: " + ", ".join(roots))
        if not idx.invalid and not idx.duplicates:  # nothing audited: never report that as CLEAN
            report.tool_error = ("no ROS 2 package (package.xml) found under: " + ", ".join(roots)
                                 + "; pass your workspace (or its src/) or a package directory")
            return report
    ws_names = set(idx.packages)
    _WS_DIRS.clear()
    _WS_DIRS.update(idx.packages)
    _DEP_CACHE.clear()
    report.meta["packages"] = len(pkgs)
    for p in pkgs:
        if _is_catkin(p):
            report.add("PKG029", f"'{p.name}' is a ROS 1 catkin package; not audited", file=p.xml,
                       fix="nothing to do for ROS 2 builds (add COLCON_IGNORE if colcon should skip it)")
            continue
        audit_package(p, report, ws_names, check_unused=not args.no_unused)
    report.notes.append(f"audited {len(pkgs)} package(s)")
    return report


def audit_package(p: Pkg, report: Report, ws_names: set[str], check_unused=True):
    has_cmake = os.path.isfile(p.path("CMakeLists.txt"))
    has_setup = os.path.isfile(p.path("setup.py"))
    bt = p.build_type
    if bt is None:
        guess = "ament_python" if has_setup and not has_cmake else "ament_cmake"
        exp = p.root.find("export")
        report.add("PKG019", f"'{p.name}' package.xml has no <build_type> export", file=p.xml,
                   line=line_of(exp) if exp is not None else None,
                   fix=f"add <export><build_type>{guess}</build_type></export>; without it colcon "
                       "treats the package as catkin")
        bt = guess
    if bt == "ament_python" and not has_setup:
        report.add("PKG020", f"'{p.name}' declares build_type ament_python but has no setup.py", file=p.xml,
                   fix="add setup.py/setup.cfg or change build_type to ament_cmake")
    if bt in ("ament_cmake", "cmake") and not has_cmake:
        report.add("PKG020", f"'{p.name}' declares build_type {bt} but has no CMakeLists.txt", file=p.xml,
                   fix="add CMakeLists.txt or change build_type to ament_python")
    cm = None
    if has_cmake and bt in ("ament_cmake", "cmake"):
        try:
            cm = cmake_lite.parse(p.path("CMakeLists.txt"))
        except OSError:
            cm = None
    if cm is not None:
        audit_cmake(p, cm, report, ws_names, bt)
    if bt == "ament_python" and has_setup:
        audit_python_pkg(p, report)
    audit_interfaces(p, cm, report)
    audit_imports(p, cm, report, ws_names, bt)
    if check_unused:
        audit_unused(p, cm, report)


# ------------------------------------------------------------------ CMake side


def _cmake_text_mentions(cm: cmake_lite.CMakeFile, word: str) -> bool:
    pat = re.compile(rf"(?<![A-Za-z0-9_\-]){re.escape(word)}(?![A-Za-z0-9_\-])")
    return any(pat.search(" ".join(c.expanded)) or pat.search(c.raw) for c in cm.commands)


def audit_cmake(p: Pkg, cm: cmake_lite.CMakeFile, report: Report, ws_names: set[str], bt: str):
    f = cm.path
    names = {c.name for c in cm.commands}
    uses_auto = "ament_auto_find_build_dependencies" in names
    found: dict[str, int] = {}
    if_stack: list[bool] = []  # True = BUILD_TESTING block
    for c in cm.commands:
        if c.name == "if":
            if_stack.append("BUILD_TESTING" in c.args)
        elif c.name == "endif" and if_stack:
            if_stack.pop()
        in_testing = any(if_stack)
        conditional = any(not t for t in if_stack)
        if c.name != "find_package" or not c.expanded:
            continue
        dep = c.expanded[0]
        if "${" in dep:
            continue
        found.setdefault(dep, c.line)
        optional = "QUIET" in c.expanded and "REQUIRED" not in c.expanded
        if optional or dep in IGNORED_FIND_PACKAGES or dep == p.name:
            continue
        if p.declared(dep + "_vendor") or p.declared(dep.lower()) or p.declared(dep.lower() + "_vendor"):
            continue
        if dep in SYSTEM_FIND_PACKAGES:
            keys = SYSTEM_FIND_PACKAGES[dep]
            if conditional:
                continue  # platform/distro-dependent branch: cannot tell which one is active
            if not any(p.declared(k) for k in keys) and not p.declared(dep):
                report.add("PKG002", f"find_package({dep}) but none of [{', '.join(keys[:3])}] is declared "
                           "in package.xml", file=f, line=c.line,
                           fix=f"add <depend>{keys[0]}</depend> (rosdep key; check with `rosdep resolve "
                               f"{keys[0]}`)")
            continue
        if not _ros_like(dep) and dep not in ws_names:
            continue  # unknown system library: cannot map to a rosdep key reliably
        if _provided_by_declared(p, dep):
            continue
        if not p.declared(dep):
            tag = "test_depend" if in_testing else ("buildtool_depend" if dep.startswith(
                ("ament_cmake", "rosidl_default_generators")) else "depend")
            report.add("PKG002", f"find_package({dep}) but '{dep}' is not declared in package.xml",
                       file=f, line=c.line,
                       fix=f"add <{tag}>{dep}</{tag}> to {os.path.relpath(p.xml, p.dir)} so rosdep installs "
                           "it and colcon builds it first")
    for c in cm.find("ament_target_dependencies"):
        args = c.expanded
        if not args:
            continue
        for dep in args[1:]:
            if dep in ("PUBLIC", "PRIVATE", "INTERFACE", "SYSTEM") or "${" in dep or not dep:
                continue
            if dep not in found and not uses_auto:
                report.add("PKG003", f"ament_target_dependencies({args[0]} ... {dep}) but find_package({dep}) "
                           "was never called", file=f, line=c.line,
                           fix=f"add find_package({dep} REQUIRED) before this line (and <depend>{dep}</depend>)")
    # command providers
    for cmd, provider in CMAKE_COMMAND_PROVIDERS.items():
        if cmd in names and provider not in found:
            if provider == "ament_cmake" and any(f.startswith(("ament_cmake", "rosidl_")) for f in found):
                continue  # ament_cmake_core / rosidl generators bring ament_package() etc.
            if provider == "rosidl_default_generators" and "rosidl_cmake" in found:
                continue
            # ament_cmake's config loads ament_cmake_python (one of its core extension packages)
            if provider == "ament_cmake_python" and ({"ament_cmake", "ament_cmake_auto", "ament_cmake_ros"} & set(found)):
                continue
            if provider == "ament_lint_auto":
                continue  # usually inside if(BUILD_TESTING) after find_package; skip if indirect
            line = next(c.line for c in cm.commands if c.name == cmd)
            report.add("PKG018", f"{cmd}() is used but find_package({provider}) is missing", file=f, line=line,
                       fix=f"add find_package({provider} REQUIRED) (and declare it in package.xml)")
    for c in cm.find("ament_python_install_package"):
        if not c.expanded or "${" in c.expanded[0]:
            continue
        mod = c.expanded[0]
        pdir = mod
        if "PACKAGE_DIR" in c.expanded:
            k = c.expanded.index("PACKAGE_DIR")
            pdir = c.expanded[k + 1] if k + 1 < len(c.expanded) else mod
        full = os.path.join(p.dir, pdir)
        if not os.path.isfile(os.path.join(full, "__init__.py")):
            report.add("PKG030", f"ament_python_install_package({mod}) but '{pdir}/__init__.py' does not exist",
                       file=f, line=c.line,
                       fix=f"create {pdir}/__init__.py (the Python package must sit next to CMakeLists.txt) or pass "
                           "PACKAGE_DIR <path>")
    is_ament = "ament_cmake" in found or "ament_cmake_auto" in found or bt == "ament_cmake"
    if is_ament and "ament_package" not in names and "ament_auto_package" not in names:
        report.add("PKG005", f"'{p.name}' CMakeLists.txt never calls ament_package()", file=f,
                   fix="add ament_package() as the last line; without it the package is not registered in the "
                       "ament index (ros2 run/launch cannot find it)")
    if cm.project and cm.project != p.name:
        line = next((c.line for c in cm.commands if c.name == "project"), None)
        report.add("PKG021", f"project({cm.project}) differs from package.xml name '{p.name}'", file=f, line=line,
                   fix=f"use project({p.name}); ${{PROJECT_NAME}} drives install paths under share/")
    # installs
    installed_text = " ".join(" ".join(c.expanded) + " " + c.raw for c in cm.commands
                              if c.name in ("install", "ament_auto_package"))
    for d in RESOURCE_DIRS:
        full = p.path(d)
        if not os.path.isdir(full) or not _has_files(full):
            continue
        if not re.search(rf"(?<![A-Za-z0-9_]){d}(?![A-Za-z0-9_])", installed_text):
            report.add("PKG006", f"directory '{d}/' exists but CMakeLists.txt never installs it", file=f,
                       fix=f"add install(DIRECTORY {d} DESTINATION share/${{PROJECT_NAME}}) so "
                           f"get_package_share_directory('{p.name}')/{d} exists after colcon build")
    for kind in ("DIRECTORY", "PROGRAMS", "FILES"):
        for srcs, dest, c in cmake_lite.install_entries(cm, kind):
            for s in srcs:
                if "${" in s or "*" in s or "$<" in s:
                    continue
                src = s.replace("${CMAKE_CURRENT_SOURCE_DIR}/", "")
                full = os.path.normpath(os.path.join(p.dir, src))
                if not os.path.exists(full):
                    report.add("PKG008", f"install({kind} {s} ...) but '{s}' does not exist", file=f, line=c.line,
                               fix="fix the path or create the file/directory; CMake fails at install time")
                    continue
                if kind == "DIRECTORY" and s.endswith("/") and dest:
                    base = os.path.basename(s.rstrip("/"))
                    if base in RESOURCE_DIRS and dest.rstrip("/").endswith(("share/${PROJECT_NAME}",
                                                                           f"share/{p.name}")):
                        report.add("PKG017", f"install(DIRECTORY {s} DESTINATION {dest}) copies the *contents* "
                                   f"of {base}/ into share/{p.name}/ (no {base}/ subfolder)", file=f, line=c.line,
                                   fix=f"drop the trailing slash ('{base}') unless you really want the files "
                                       f"at the share root; if intended, make sure no code joins "
                                       f"share/{p.name}/{base}/...")
                if kind == "PROGRAMS" and os.path.isfile(full):
                    _check_program(full, s, f, c.line, report)


def _has_files(d: str) -> bool:
    for _, _, files in _walk(d):
        if any(not f.startswith(".") for f in files):
            return True
    return False


def _check_program(full, s, cmfile, line, report):
    try:
        with open(full, "rb") as fh:
            head = fh.read(2)
    except OSError:
        return
    is_binary_like = os.path.splitext(full)[1] in (".so", ".bin")
    if head != b"#!" and not is_binary_like:
        report.add("PKG007", f"install(PROGRAMS {s}) but the script has no shebang line", file=full, line=1,
                   fix="add '#!/usr/bin/env python3' (or the right interpreter) as the first line; "
                       "otherwise ros2 run fails with 'Exec format error'")
    mode = os.stat(full).st_mode
    if not mode & stat.S_IXUSR:
        report.add("PKG016", f"'{s}' is installed as a program but is not executable in the source tree",
                   file=full, fix=f"chmod +x {s} (and commit the mode): with colcon --symlink-install the "
                                  "installed file is a symlink to this non-executable file",
                   evidence=f"mode {oct(mode & 0o777)}")


# ------------------------------------------------------------------ setup.py side


class _Glob(str):
    pass


def _eval(node, env):
    """Evaluate a small, safe subset of Python expressions found in setup.py."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return env.get(node.id)
    if isinstance(node, ast.JoinedStr):
        out = []
        for v in node.values:
            if isinstance(v, ast.Constant):
                out.append(str(v.value))
            elif isinstance(v, ast.FormattedValue):
                x = _eval(v.value, env)
                if x is None:
                    return None
                out.append(str(x))
        return "".join(out)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _eval(node.left, env), _eval(node.right, env)
        if isinstance(a, str) and isinstance(b, str):
            return a + b
        if isinstance(a, list) and isinstance(b, list):
            return a + b
        return None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        a, b = _eval(node.left, env), _eval(node.right, env)
        try:
            return a % b if isinstance(a, str) else None
        except (TypeError, ValueError):
            return None
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval(e, env) for e in node.elts]
    if isinstance(node, ast.Dict):
        return {_eval(k, env): _eval(v, env) for k, v in zip(node.keys, node.values) if k is not None}
    if isinstance(node, ast.Call):
        fn = node.func
        fname = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
        args = [_eval(a, env) for a in node.args]
        if fname == "join" and all(isinstance(a, str) for a in args) and args:
            if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Constant):
                return fn.value.value.join(args)
            return os.path.join(*args)
        if fname == "glob" and args and isinstance(args[0], str):
            return [_Glob(args[0])]
        if fname == "format" and isinstance(fn, ast.Attribute):
            base = _eval(fn.value, env)
            if isinstance(base, str) and all(a is not None for a in args):
                try:
                    return base.format(*args)
                except (IndexError, KeyError):
                    return None
    return None


def parse_setup_py(path: str):
    """Return (setup_kwargs: dict[str, (value, node)], module_env) without executing anything."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        src = fh.read()
    tree = ast.parse(src, filename=path)
    env: dict = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            env[node.targets[0].id] = _eval(node.value, env)
    kwargs = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            fname = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
            if fname == "setup":
                for kw in node.keywords:
                    if kw.arg:
                        kwargs[kw.arg] = (_eval(kw.value, env), kw.value)
    return kwargs, env, src


def _module_defines(path: str, attr: str) -> bool | None:
    """True/False if `attr` is a top-level name in module at path; None if unknown."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            tree = ast.parse(fh.read(), filename=path)
    except (OSError, SyntaxError, ValueError):
        return None
    unknown = False
    nodes = list(tree.body)
    while nodes:
        node = nodes.pop(0)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == attr:
            return True
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                for n in ast.walk(t):
                    if isinstance(n, ast.Name) and n.id == attr:
                        return True
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                if a.name == "*":
                    unknown = True
                elif (a.asname or a.name.split(".")[0]) == attr:
                    return True
        if isinstance(node, (ast.If, ast.Try, ast.With)):
            for fld in ("body", "orelse", "finalbody", "handlers"):
                nodes.extend(getattr(node, fld, []) or [])
        if isinstance(node, ast.ExceptHandler):
            nodes.extend(node.body)
    return None if unknown else False


def audit_python_pkg(p: Pkg, report: Report):
    setup = p.path("setup.py")
    try:
        kwargs, env, src = parse_setup_py(setup)
    except SyntaxError as e:
        report.add("PKG010", f"setup.py has a syntax error: {e.msg}", file=setup, line=e.lineno,
                   fix="fix the syntax error", severity=ERROR)
        return
    except OSError as e:
        report.add("PKG010", f"setup.py cannot be read ({e.strerror or e})", file=setup,
                   fix="check the file permissions", severity=WARN)
        return
    setup_line = {k: getattr(n, "lineno", None) for k, (v, n) in kwargs.items()}
    name = kwargs.get("name", (None, None))[0]
    if isinstance(name, str) and name != p.name:
        report.add("PKG013", f"setup.py name='{name}' but package.xml name is '{p.name}'", file=setup,
                   line=setup_line.get("name"), fix=f"use name='{p.name}' (package_name = '{p.name}')")
    # resource marker
    marker = p.path("resource", p.name)
    if not os.path.isfile(marker):
        others = os.listdir(p.path("resource")) if os.path.isdir(p.path("resource")) else []
        if others:
            report.add("PKG013", f"resource/ contains {others} but no marker named '{p.name}'", file=setup,
                       fix=f"rename the marker to resource/{p.name} (empty file)")
        else:
            report.add("PKG012", f"missing ament index marker resource/{p.name}", file=setup,
                       fix=f"create an empty file resource/{p.name} and install it via data_files "
                           f"('share/ament_index/resource_index/packages', ['resource/{p.name}'])")
    # setup.cfg
    cfg_path = p.path("setup.cfg")
    eps = kwargs.get("entry_points", (None, None))[0]
    scripts = []
    if isinstance(eps, dict):
        cs = eps.get("console_scripts")
        if isinstance(cs, list):
            scripts = [s for s in cs if isinstance(s, str)]
    if os.path.isfile(cfg_path):
        cp = configparser.ConfigParser()
        try:
            cp.read(cfg_path, encoding="utf-8")
        except configparser.Error:
            cp = None
        if cp is not None:
            raw = open(cfg_path, encoding="utf-8", errors="replace").read()
            for sect, key in (("develop", "script_dir"), ("install", "install_scripts")):
                dash = key.replace("_", "-")
                val = None
                if cp.has_section(sect):
                    if cp.has_option(sect, key):
                        val = cp.get(sect, key)
                    elif cp.has_option(sect, dash):
                        val = cp.get(sect, dash)
                        line = _line_of_text(raw, dash)
                        report.add("PKG015", f"setup.cfg [{sect}] uses '{dash}'", file=cfg_path, line=line,
                                   fix=f"rename to '{key}' (dash-separated keys are deprecated in setuptools)")
                if val is None:
                    if scripts:
                        report.add("PKG014", f"setup.cfg has no [{sect}] {key}=$base/lib/{p.name}", file=cfg_path,
                                   fix=f"add [{sect}]\\n{key}=$base/lib/{p.name} so `ros2 run {p.name} <exe>` "
                                       "finds the executables")
                elif val.strip().rstrip("/") != f"$base/lib/{p.name}":
                    report.add("PKG013", f"setup.cfg {key}={val.strip()} does not match package '{p.name}'",
                               file=cfg_path, line=_line_of_text(raw, val.strip()),
                               fix=f"use {key}=$base/lib/{p.name}")
    elif scripts:
        report.add("PKG014", f"no setup.cfg: console_scripts are installed to bin/, not lib/{p.name}", file=setup,
                   fix=f"add setup.cfg with [develop] script_dir=$base/lib/{p.name} and [install] "
                       f"install_scripts=$base/lib/{p.name}")
    # console scripts
    pkg_dirs = _package_dirs(kwargs)
    for s in scripts:
        m = re.match(r"\s*([^=\s]+)\s*=\s*([\w.]+)\s*:\s*([\w.]+)", s)
        if not m:
            continue
        exe, mod, func = m.groups()
        candidates = []
        for base in pkg_dirs:
            rel = mod.replace(".", "/")
            candidates += [p.path(base, rel + ".py"), p.path(base, rel, "__init__.py")]
        existing = [c for c in candidates if os.path.isfile(c)]
        if not existing:
            report.add("PKG010", f"console_scripts '{exe}' points to module '{mod}' which does not exist",
                       file=setup, line=setup_line.get("entry_points"),
                       fix=f"create {mod.replace('.', '/')}.py or fix the entry point; also make sure the "
                           f"package directory has an __init__.py",
                       evidence=f"looked for {', '.join(os.path.relpath(c, p.dir) for c in candidates[:2])}")
            continue
        defined = _module_defines(existing[0], func.split(".")[0])
        if defined is False:
            report.add("PKG011", f"console_scripts '{exe}' -> {mod}:{func} but '{func}' is not defined at module "
                       "top level", file=existing[0],
                       fix=f"add `def {func}(args=None):` (calling rclpy.init/spin) or fix the entry point")
    # data_files
    df = kwargs.get("data_files", (None, None))
    df_val, df_node = df
    if isinstance(df_val, list):
        for entry in df_val:
            if not isinstance(entry, list) or len(entry) != 2 or not isinstance(entry[1], list):
                continue
            for item in entry[1]:
                if isinstance(item, str) and not isinstance(item, _Glob) and os.path.isdir(p.path(item)):
                    report.add("PKG028", f"data_files entry '{item}' is a directory", file=setup,
                               line=setup_line.get("data_files"),
                               fix=f"list files instead, e.g. glob('{item.rstrip('/')}/*') — setuptools fails "
                                   "with \"can't copy ... not a regular file\"")
    for d in RESOURCE_DIRS:
        full = p.path(d)
        if not os.path.isdir(full) or not _has_files(full):
            continue
        if not re.search(rf"['\"/]{d}(?:['\"/*]|$)", src) and not re.search(rf"\b{d}\b", src):
            report.add("PKG009", f"directory '{d}/' exists but setup.py data_files never installs it", file=setup,
                       line=setup_line.get("data_files"),
                       fix=f"add (os.path.join('share', package_name, '{d}'), glob('{d}/*')) to data_files")


def _package_dirs(kwargs) -> list[str]:
    pd = kwargs.get("package_dir", (None, None))[0]
    if isinstance(pd, dict) and isinstance(pd.get(""), str):
        return [pd[""], "."]
    return ["."]


def _line_of_text(raw: str, needle: str) -> int | None:
    i = raw.find(needle)
    return raw.count("\n", 0, i) + 1 if i >= 0 else None


# ------------------------------------------------------------------ interfaces


def audit_interfaces(p: Pkg, cm, report: Report):
    has_rosidl = cm is not None and any(c.name == "rosidl_generate_interfaces" for c in cm.commands)
    if not has_rosidl:
        return
    line = next(c.line for c in cm.commands if c.name == "rosidl_generate_interfaces")
    if "rosidl_interface_packages" not in p.groups:
        report.add("PKG022", f"'{p.name}' generates interfaces but is not a member of rosidl_interface_packages",
                   file=p.xml, fix="add <member_of_group>rosidl_interface_packages</member_of_group>; "
                                   "rosidl_generate_interfaces() fails without it")
    if not p.declared("rosidl_default_generators"):
        report.add("PKG023", f"'{p.name}' calls rosidl_generate_interfaces() (CMakeLists.txt:{line}) but does not "
                   "declare rosidl_default_generators", file=p.xml,
                   fix="add <buildtool_depend>rosidl_default_generators</buildtool_depend>")
    if not p.declared("rosidl_default_runtime"):
        report.add("PKG024", f"'{p.name}' generates interfaces but does not declare rosidl_default_runtime",
                   file=p.xml, fix="add <exec_depend>rosidl_default_runtime</exec_depend>")


# ------------------------------------------------------------------ python imports / launch


def _iter_files(root: str, exts: tuple[str, ...], skip_tests=True):
    for dp, dn, fn in _walk(root):
        dn[:] = sorted(d for d in dn if not d.startswith(".") and d not in ("build", "install", "log", "__pycache__")
                       and not (skip_tests and d in ("test", "tests")))
        for f in sorted(fn):
            if f.endswith(exts):
                yield os.path.join(dp, f)


def _local_modules(p: Pkg) -> set[str]:
    mods = {p.name}
    for dp, dn, fn in _walk(p.dir):
        dn[:] = [d for d in dn if not d.startswith(".")]
        for f in fn:
            if f.endswith(".py"):
                mods.add(f[:-3])
        for d in dn:
            mods.add(d)
    return mods


def audit_imports(p: Pkg, cm, report: Report, ws_names: set[str], bt: str):
    py_files = list(_iter_files(p.dir, (".py",)))
    py_files = [f for f in py_files if os.path.basename(f) not in ("setup.py", "conftest.py")
                and "/doc/" not in f and "/docs/" not in f]
    if not py_files:
        return
    local = _local_modules(p)
    reported = set()
    for f in py_files:
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                tree = ast.parse(fh.read(), filename=f)
        except (SyntaxError, ValueError, OSError):
            continue
        is_launch = "/launch/" in f or f.endswith(".launch.py")
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.Import):
                mods = [(a.name.split(".")[0], node.lineno) for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                mods = [(node.module.split(".")[0], node.lineno)]
            for m, line in mods:
                if m in local and m not in ws_names - {p.name}:
                    continue
                if m == p.name:
                    continue
                ros = m in ROS_PY_PACKAGES or m in ws_names or re.fullmatch(r"[a-z0-9_]+_(msgs|srvs|interfaces|action)", m)
                if not ros or p.declared(m) or m in reported:
                    continue
                framework = is_launch and m in LAUNCH_FRAMEWORK
                if framework and p.declared("ros2launch"):
                    continue  # ros2launch exec-depends on launch/launch_ros
                reported.add(m)
                tag = "exec_depend"
                report.add("PKG026", f"'{os.path.relpath(f, p.dir)}' imports '{m}' but '{p.name}' does not declare it",
                           file=f, line=line, severity=INFO if framework else None,
                           fix=f"add <{tag}>{m}</{tag}> to package.xml (runtime dependency"
                               f"{' of the launch file' if is_launch else ''})"
                               + ("; low risk: it is present wherever `ros2 launch` works" if framework else ""))
            if is_launch and isinstance(node, ast.Call):
                _launch_call(node, f, p, report, reported)
    for f in _iter_files(p.dir, (".launch.xml", ".launch")):
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        for m in re.finditer(r"<node\b[^>]*\bpkg\s*=\s*\"([A-Za-z0-9_]+)\"", text):
            dep = m.group(1)
            if dep != p.name and ("L", dep) not in reported and not declared_transitively(p, dep):
                reported.add(("L", dep))
                report.add("PKG027", f"launch file starts a node from '{dep}' which is not a declared dependency",
                           file=f, line=text.count("\n", 0, m.start()) + 1,
                           fix=f"add <exec_depend>{dep}</exec_depend> so installing '{p.name}' pulls it in")


LAUNCH_FRAMEWORK = {"launch", "launch_ros", "launch_xml", "launch_yaml", "ament_index_python"}
_WS_DIRS: dict[str, str] = {}
_DEP_CACHE: dict[str, set[str]] = {}


def _ws_deps(name: str) -> set[str]:
    if name not in _DEP_CACHE:
        _DEP_CACHE[name] = set()
        d = _WS_DIRS.get(name)
        if d:
            try:
                root = parse_xml_file(os.path.join(d, "package.xml"))
                _DEP_CACHE[name] = {(e.text or "").strip() for t in ("depend", "exec_depend", "run_depend")
                                    for e in root.findall(t)}
            except (XMLError, OSError):
                pass
    return _DEP_CACHE[name]


def declared_transitively(p: Pkg, dep: str, depth: int = 3) -> bool:
    """dep declared by p, or by a workspace package p (transitively) depends on."""
    if p.declared(dep):
        return True
    frontier = {k for k in p.deps if k in _WS_DIRS}
    seen = set(frontier)
    for _ in range(depth):
        nxt = set()
        for n in frontier:
            ds = _ws_deps(n)
            if dep in ds:
                return True
            nxt |= {k for k in ds if k in _WS_DIRS and k not in seen}
        seen |= nxt
        frontier = nxt
    return False


_LAUNCH_PKG_CALLS = {"Node", "LifecycleNode", "ComposableNode", "ComposableNodeContainer", "FindPackageShare",
                     "get_package_share_directory", "get_package_prefix", "PathJoinSubstitution"}


def _launch_call(node, f, p, report, reported):
    fn = node.func
    fname = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
    if fname not in _LAUNCH_PKG_CALLS:
        return
    dep = None
    for kw in node.keywords:
        if kw.arg == "package" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
            dep = kw.value.value
    if dep is None and fname in ("FindPackageShare", "get_package_share_directory", "get_package_prefix"):
        if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            dep = node.args[0].value
    if not dep or dep == p.name or ("L", dep) in reported or declared_transitively(p, dep):
        return
    reported.add(("L", dep))
    report.add("PKG027", f"launch file uses package '{dep}' ({fname}) which is not a declared dependency",
               file=f, line=node.lineno,
               fix=f"add <exec_depend>{dep}</exec_depend> so installing '{p.name}' pulls it in")


# ------------------------------------------------------------------ unused deps


def audit_unused(p: Pkg, cm, report: Report):
    texts = []
    total = 0
    for dp, dn, fn in _walk(p.dir):
        dn[:] = sorted(d for d in dn if not d.startswith(".") and d not in ("build", "install", "log"))
        for f in sorted(fn):
            full = os.path.join(dp, f)
            if full == p.xml or os.path.splitext(f)[1] not in TEXT_EXT and f != "CMakeLists.txt":
                continue
            try:
                if os.path.getsize(full) > 512 * 1024:
                    continue
                with open(full, encoding="utf-8", errors="replace") as fh:
                    texts.append(fh.read())
            except OSError:
                continue
            total += 1
            if total > 3000:
                return
    blob = "\n".join(texts)
    if cm is not None and any(c.name == "ament_auto_find_build_dependencies" for c in cm.commands):
        return
    for key, entries in p.deps.items():
        tags = {t for t, _ in entries}
        if not tags & {"depend", "build_depend"}:
            continue  # exec-only deps are often used by name at runtime (plugins, controllers, GUIs)
        if tags & {"test_depend", "buildtool_depend", "buildtool_export_depend", "doc_depend"}:
            continue
        if key.startswith(UNUSED_EXEMPT_PREFIX) or not _ros_like(key):
            continue
        aliases = {key, key[:-len("_vendor")] if key.endswith("_vendor") else key}
        aliases |= {fp for fp, keys in SYSTEM_FIND_PACKAGES.items() if key in keys}
        if any(re.search(rf"(?<![A-Za-z0-9_]){re.escape(a)}(?![A-Za-z0-9_])", blob, re.I) for a in aliases):
            continue
        report.add("PKG004", f"'{key}' is declared ({', '.join(sorted(tags))}) but never referenced in "
                   f"'{p.name}'", file=p.xml, line=entries[0][1],
                   fix="remove it if it is really unused (faster builds, smaller installs); keep it if it is a "
                       "runtime plugin/metapackage dependency")


# ------------------------------------------------------------------ log classifier

_COLCON_STDERR = re.compile(r"^--- stderr: (\S+)")
_COLCON_FAILED = re.compile(r"^\s*Failed\s+<<<\s+(\S+)")
_PATH_PKG = re.compile(r"/src/(?:[^/\s]+/)*?([A-Za-z0-9_]+)/(?:src|include|CMakeLists\.txt|[A-Za-z0-9_]+\.(?:cpp|hpp|py))")
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def classify_log(path: str, report: Report):
    with open(path, encoding="utf-8", errors="replace") as fh:
        lines = [_ANSI.sub("", ln.rstrip("\n")) for ln in fh]
    cur_pkg = None
    seen = set()

    def add(rule, key, msg, ln, fix, evidence=None):
        k = (rule, key, cur_pkg)
        if k in seen:
            return
        seen.add(k)
        where = f" [package {cur_pkg}]" if cur_pkg else ""
        report.add(rule, msg + where, file=path, line=ln, fix=fix, evidence=evidence)

    failed = []
    failed_line = None
    for i, line in enumerate(lines, 1):
        m = _COLCON_STDERR.match(line)
        if m:
            cur_pkg = m.group(1)
            continue
        if line.strip() == "---":
            cur_pkg = None
            continue
        m = _COLCON_FAILED.match(line)
        if m:
            failed.append(m.group(1))
            failed_line = failed_line or i
            continue
        ev = line.strip()[:300]
        m = re.search(r"fatal error: ([^:\s]+): No such file or directory", line)
        if m:
            hdr = m.group(1)
            key, fp = header_hint(hdr)
            if key and key.startswith("("):
                fix = f"{key}"
            elif key:
                fix = (f"add <depend>{key}</depend> to package.xml, "
                       + (f"find_package({fp} REQUIRED) and add it to ament_target_dependencies()/"
                          f"target_link_libraries() in CMakeLists.txt; " if fp else "")
                       + f"then `rosdep install --from-paths src -y --ignore-src`")
            else:
                fix = ("find which package provides it (`apt-file search " + hdr + "`), declare it in package.xml "
                       "and link it in CMakeLists.txt")
            add("LOG001", hdr, f"missing header '{hdr}'" + (f" (provided by '{key}')" if key and
                                                             not key.startswith("(") else ""), i, fix, ev)
            continue
        m = re.search(r'Could not find a package configuration file provided by\s+"([^"]+)"', line) or \
            re.search(r'By not providing "Find([^"]+)\.cmake"', line)
        if m:
            name = m.group(1)
            if name in ("ament_cmake", "ament_cmake_core", "ament_cmake_python", "rclcpp") and \
                    "ament_cmake" in name:
                add("LOG012", name, f"CMake cannot find '{name}': the ROS 2 environment is not sourced", i,
                    "run `source /opt/ros/$ROS_DISTRO/setup.bash` (and your workspace install/setup.bash) in this "
                    "shell before `colcon build`", ev)
                continue
            keys = SYSTEM_FIND_PACKAGES.get(name)
            if keys:
                fix = f"declare <depend>{keys[0]}</depend> and run `rosdep install --from-paths src -y --ignore-src`"
            else:
                apt = "ros-$ROS_DISTRO-" + name.replace("_", "-")
                fix = (f"install it (`sudo apt install {apt}` or `rosdep install --from-paths src -y --ignore-src` "
                       f"after adding <depend>{name}</depend>), or build it from source in this workspace")
            add("LOG002", name, f"CMake could not find package '{name}'", i, fix, ev)
            continue
        m = re.search(r"undefined reference to [`'‘]([^'’`]+)", line)
        if m:
            sym = m.group(1)
            hint = next((lib for pre, lib in SYMBOL_HINTS if pre in sym), None)
            fix = (f"link the library that defines it: add '{hint}' to ament_target_dependencies(<target> ...) or "
                   f"target_link_libraries(<target> ...)" if hint else
                   "link the library that defines the symbol (target_link_libraries/ament_target_dependencies); "
                   "if it is your own code, make sure the .cpp is listed in add_executable/add_library")
            add("LOG003", hint or sym[:60], f"undefined reference to '{sym[:120]}'", i, fix, ev)
            continue
        m = re.search(r"(?:ModuleNotFoundError|ImportError): No module named '([^']+)'", line)
        if m:
            mod = m.group(1)
            top = mod.split(".")[0]
            if top == "em" or top == "catkin_pkg" or top == "ament_package" or top == "lark":
                fix = (f"'{top}' is a ROS build-tool dependency: if you use conda/venv, the build is running the wrong "
                       f"python3 — deactivate it (or `pip install {PY_MODULE_KEYS.get(top, top).replace('python3-', '')}`"
                       " into that env); otherwise `sudo apt install "
                       f"{PY_MODULE_KEYS.get(top, 'python3-' + top)}`")
            elif top in PY_MODULE_KEYS:
                fix = f"declare <exec_depend>{PY_MODULE_KEYS[top]}</exec_depend> and run rosdep install"
            else:
                fix = (f"if '{top}' is a ROS package: declare <exec_depend>{top}</exec_depend>, build it, and source "
                       "install/setup.bash; if it is your own module: check packages=[...] in setup.py and the "
                       "__init__.py file")
            add("LOG004", top, f"Python module '{mod}' not found", i, fix, ev)
            continue
        if re.search(r"option --(editable|uninstall) not recognized|error: option --build-directory not recognized",
                     line):
            add("LOG005", "setuptools", "setuptools rejected an option passed by colcon (symlink-install)", i,
                "your setuptools does not match what colcon-python-setup-py expects: remove build/<pkg> and "
                "install/<pkg>, then retry; if it persists use the distro's python3-setuptools (Humble expects "
                "58.2.0)", ev)
            continue
        if re.search(r"error: can't copy '([^']+)': doesn't exist or not a regular file", line) or \
                re.search(r"No such file or directory: 'resource/", line):
            add("LOG006", "data_files", "setup.py data_files references a missing file or a directory", i,
                "data_files must list files (use glob('launch/*.py')), and resource/<package_name> must exist", ev)
            continue
        m = re.search(r'Unknown CMake command "([A-Za-z0-9_]+)"', line)
        if m:
            cmd = m.group(1)
            prov = CMAKE_COMMAND_PROVIDERS.get(cmd)
            add("LOG007", cmd, f"unknown CMake command '{cmd}'", i,
                f"add find_package({prov} REQUIRED) before using it and <depend>{prov}</depend>" if prov else
                "find_package() the package that provides this command before calling it", ev)
            continue
        if "rosidl_interface_packages" in line and "member_of_group" in line:
            add("LOG008", "group", "interface package is not a member of rosidl_interface_packages", i,
                "add <member_of_group>rosidl_interface_packages</member_of_group> to package.xml", ev)
            continue
        if re.search(r"Killed signal terminated program cc1plus|internal compiler error: Killed|"
                     r"c\+\+: fatal error: Killed", line):
            add("LOG009", "oom", "the compiler was killed (out of memory)", i,
                "build with less parallelism: `MAKEFLAGS=-j1 colcon build --executor sequential "
                "--parallel-workers 1` or add swap", ev)
            continue
        if re.search(r"CMakeCache\.txt directory .* is different than the directory|"
                     r"does not match the source .* used to generate cache", line):
            add("LOG010", "cache", "stale CMake cache from a different source/build directory", i,
                "delete build/<pkg> (or the whole build/ install/ log/) and rebuild", ev)
            continue
        if re.search(r"module 'em' has no attribute '(BUFFERED_OPT|RAW_OPT)'|em\.Error|"
                     r"AttributeError: module 'em'", line):
            add("LOG011", "empy", "empy 4.x is installed but rosidl needs empy 3.x", i,
                "`pip install empy==3.3.4` in the python used by colcon (or use the distro's python3-empy)", ev)
            continue
        m = re.search(r"Duplicate package names not supported:?\s*(.*)", line)
        if m:
            add("LOG013", "dup", f"duplicate package names in workspace {m.group(1).strip()[:80]}", i,
                "rename or COLCON_IGNORE one copy; run `rpf pkg <ws>` to see both paths", ev)
            continue
        m = re.search(r"ament_target_dependencies\(\) the passed package name '([^']+)' was not found", line)
        if m:
            add("LOG015", m.group(1), f"ament_target_dependencies uses '{m.group(1)}' before find_package()", i,
                f"add find_package({m.group(1)} REQUIRED) above and <depend>{m.group(1)}</depend>", ev)
            continue
        m = re.search(r"Cannot find source file:?\s*(\S*)|No rule to make target '([^']+)'", line)
        if m:
            fname = (m.group(1) or m.group(2) or "").strip()
            if not fname:
                fname = next((x.strip() for x in lines[i:i + 3] if x.strip()), "?")
            add("LOG016", fname, f"CMake references a source file that does not exist: '{fname}'", i,
                "fix the path in add_executable/add_library (paths are relative to the package root)", ev)
            continue
        if re.search(r"SetuptoolsDeprecationWarning: setup\.py install is deprecated|EasyInstallDeprecationWarning",
                     line):
            add("LOG017", "deprec", "setuptools deprecation warning (harmless)", i,
                "ignore it; it does not cause the build failure — look for the first real error instead", ev)
            continue
        m = re.search(r"^\s*(\d+) packages? failed: (.+)", line)
        if m:
            failed += m.group(2).split()
            failed_line = failed_line or i
    if failed:
        uniq = sorted(set(failed))
        report.add("LOG014", f"{len(uniq)} package(s) failed: {', '.join(uniq)}", file=path, line=failed_line,
                   fix="fix the first error of the package that failed first; later failures are often knock-on "
                       "('Aborted' packages)")
