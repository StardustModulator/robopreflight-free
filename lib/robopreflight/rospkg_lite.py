"""Minimal ROS package discovery and path resolution without a ROS install.

* discover packages (directories containing package.xml) under given roots,
  honouring COLCON_IGNORE / AMENT_IGNORE / CATKIN_IGNORE like colcon does;
* resolve `$(find pkg)`, `$(find-pkg-share pkg)`, `package://pkg/...` and
  `file://...` to source-tree paths. A package's share directory is
  approximated by its source directory (true for the usual
  `install(DIRECTORY x DESTINATION share/${PROJECT_NAME})` layout).
"""

from __future__ import annotations

import atexit
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field

from .xmlutil import XMLError, parse_xml_file
from .core import walk as _walk

IGNORE_MARKERS = ("COLCON_IGNORE", "AMENT_IGNORE", "CATKIN_IGNORE")
SKIP_DIRS = {
    ".git", ".hg", ".svn", "build", "install", "log", "node_modules",
    "__pycache__", ".venv", "venv", ".tox", ".mypy_cache", ".pytest_cache",
}
MAX_DIRS = 20000

FIND_RE = re.compile(r"\$\((find|find-pkg-share|find-pkg-prefix)\s+([A-Za-z0-9_\-]+)\)")
PACKAGE_URL_RE = re.compile(r"^package://([^/]+)/?(.*)$")


@dataclass
class PackageIndex:
    roots: list[str] = field(default_factory=list)
    packages: dict[str, str] = field(default_factory=dict)  # name -> dir
    duplicates: dict[str, list[str]] = field(default_factory=dict)
    invalid: list[str] = field(default_factory=list)  # dirs whose package.xml has no readable <name>

    _layouts: dict = field(default_factory=dict, repr=False)
    _overlay_root: str | None = field(default=None, repr=False)

    def find(self, name: str) -> str | None:
        return self.packages.get(name)

    def layout(self, name: str) -> dict[str, str]:
        """share/<pkg>/<key> -> source path, from CMake install() rules."""
        if name not in self._layouts:
            from .cmake_lite import share_layout

            d = self.packages.get(name)
            self._layouts[name] = share_layout(d, name) if d else {}
        return self._layouts[name]

    def share_path(self, name: str, rel: str) -> str | None:
        """Best source-tree path for share/<pkg>/<rel> (None if package unknown)."""
        d = self.find(name)
        if d is None:
            return None
        rel = rel.strip("/")
        direct = os.path.normpath(os.path.join(d, rel))
        if not rel or os.path.exists(direct):
            return direct
        parts = rel.split("/")
        lay = self.layout(name)
        for k in range(len(parts), 0, -1):
            key = "/".join(parts[:k])
            if key in lay:
                return os.path.normpath(os.path.join(lay[key], *parts[k:]))
        return direct

    def overlay(self, name: str) -> str | None:
        """A temp dir mimicking the installed share/<pkg> (symlinks into the source)."""
        d = self.find(name)
        if d is None:
            return None
        if self._overlay_root is None:
            self._overlay_root = tempfile.mkdtemp(prefix="rpf-share-")
            atexit.register(shutil.rmtree, self._overlay_root, True)
        dst = os.path.join(self._overlay_root, name)
        if os.path.isdir(dst):
            return dst
        os.makedirs(dst)
        for e in os.listdir(d):
            os.symlink(os.path.join(d, e), os.path.join(dst, e))
        for key, src in sorted(self.layout(name).items()):
            target = os.path.join(dst, key)
            parent = os.path.dirname(target)
            if os.path.lexists(target):
                continue
            if os.path.islink(parent):
                continue
            os.makedirs(parent, exist_ok=True)
            if os.path.exists(src):
                os.symlink(src, target)
        return dst

    def substitute(self, text: str) -> tuple[str, list[str]]:
        """Replace $(find pkg)/$(find-pkg-share pkg). Returns (text, unresolved pkgs)."""
        missing: list[str] = []

        def repl(m):
            d = self.find(m.group(2))
            if d is None:
                missing.append(m.group(2))
                return m.group(0)
            return d

        return FIND_RE.sub(repl, text), missing

    def resolve_url(self, url: str, base_dir: str | None = None) -> tuple[str | None, str | None]:
        """Resolve a mesh/texture URL. Returns (path, reason_if_unresolved).

        path is returned even if the file does not exist; reason is set when
        the package is unknown or the URL scheme is unsupported.
        """
        url = url.strip()
        m = PACKAGE_URL_RE.match(url)
        if m:
            p = self.share_path(m.group(1), m.group(2))
            if p is None:
                return None, f"package '{m.group(1)}' not found under the given roots"
            return p, None
        if url.startswith("file://"):
            return os.path.normpath(url[len("file://"):]), None
        if "://" in url:
            return None, f"unsupported URL scheme in '{url}'"
        fm = FIND_RE.match(url)
        if fm:
            p = self.share_path(fm.group(2), url[fm.end():])
            if p is None:
                return None, f"package '{fm.group(2)}' not found under the given roots"
            return p, None
        sub, missing = self.substitute(url)
        if missing:
            return None, f"package '{missing[0]}' not found under the given roots"
        if os.path.isabs(sub):
            return os.path.normpath(sub), None
        if base_dir:
            return os.path.normpath(os.path.join(base_dir, sub)), None
        return os.path.normpath(sub), None


def read_package_name(package_xml: str) -> str | None:
    try:
        root = parse_xml_file(package_xml)
    except (XMLError, OSError):
        return None
    el = root.find("name")
    if el is None or not (el.text or "").strip():
        return None
    return el.text.strip()


def iter_package_dirs(root: str):
    """Yield directories containing package.xml, colcon-style (no descent into packages)."""
    count = 0
    root = os.path.abspath(root)
    if os.path.isfile(os.path.join(root, "package.xml")):
        yield root
        return
    for dirpath, dirnames, filenames in _walk(root):
        count += 1
        if count > MAX_DIRS:
            return
        if any(m in filenames for m in IGNORE_MARKERS):
            dirnames[:] = []
            continue
        if "package.xml" in filenames and dirpath != root:
            dirnames[:] = []
            yield dirpath
            continue
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))


def discover(roots: list[str]) -> PackageIndex:
    idx = PackageIndex(roots=[os.path.abspath(r) for r in roots])
    seen_dirs = set()
    for r in idx.roots:
        if not os.path.isdir(r):
            continue
        for d in iter_package_dirs(r):
            if d in seen_dirs:
                continue
            seen_dirs.add(d)
            name = read_package_name(os.path.join(d, "package.xml"))
            if not name:
                idx.invalid.append(d)
                continue
            if name in idx.packages and idx.packages[name] != d:
                idx.duplicates.setdefault(name, [idx.packages[name]]).append(d)
                continue
            idx.packages[name] = d
    return idx


def find_enclosing_package(path: str) -> str | None:
    d = os.path.dirname(os.path.abspath(path)) if os.path.isfile(path) else os.path.abspath(path)
    while True:
        if os.path.isfile(os.path.join(d, "package.xml")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def _git_root(start: str) -> str | None:
    d = os.path.abspath(start)
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def auto_roots(path: str) -> list[str]:
    """Guess search roots for a file: its repo (git root) or its package's parent dir."""
    pkg = find_enclosing_package(path)
    start = pkg or (os.path.dirname(os.path.abspath(path)) if os.path.isfile(path) else path)
    git = _git_root(start)
    if git and git != os.path.expanduser("~") and git != "/":
        return [git]
    if pkg:
        return [os.path.dirname(pkg)]
    return [start]


def build_index(pkg_paths: list[str] | None, target: str | None = None) -> tuple[PackageIndex, bool]:
    """Index from explicit --pkg-path roots, else auto-discovered. Returns (index, explicit)."""
    if pkg_paths:
        return discover(pkg_paths), True
    if target:
        return discover(auto_roots(target)), False
    return PackageIndex(), False
