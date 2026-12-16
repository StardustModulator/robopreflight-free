"""Small dependency-free math + mesh helpers (rotations, 3x3 eigenvalues, mesh bbox)."""

from __future__ import annotations

import math
import os
import struct

Vec = tuple[float, float, float]
Mat = list[list[float]]


def rpy_to_matrix(r: float, p: float, y: float) -> Mat:
    """URDF convention: R = Rz(yaw) * Ry(pitch) * Rx(roll)."""
    cr, sr = math.cos(r), math.sin(r)
    cp, sp = math.cos(p), math.sin(p)
    cy, sy = math.cos(y), math.sin(y)
    return [
        [cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
        [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
        [-sp, cp * sr, cp * cr],
    ]


def mat_mul(a: Mat, b: Mat) -> Mat:
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def mat_vec(a: Mat, v) -> Vec:
    return tuple(sum(a[i][k] * v[k] for k in range(3)) for i in range(3))  # type: ignore[return-value]


IDENTITY: Mat = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]


def sym_eigenvalues(m: Mat) -> list[float]:
    """Eigenvalues of a symmetric 3x3 matrix (Jacobi rotations), ascending."""
    a = [row[:] for row in m]
    for _ in range(60):
        off = abs(a[0][1]) + abs(a[0][2]) + abs(a[1][2])
        scale = abs(a[0][0]) + abs(a[1][1]) + abs(a[2][2]) or 1.0
        if off <= 1e-15 * scale:
            break
        for p, q in ((0, 1), (0, 2), (1, 2)):
            if a[p][q] == 0.0:
                continue
            theta = (a[q][q] - a[p][p]) / (2.0 * a[p][q])
            t = (1.0 if theta >= 0 else -1.0) / (abs(theta) + math.sqrt(theta * theta + 1.0))
            c = 1.0 / math.sqrt(t * t + 1.0)
            s = t * c
            for k in range(3):
                akp, akq = a[k][p], a[k][q]
                a[k][p] = c * akp - s * akq
                a[k][q] = s * akp + c * akq
            for k in range(3):
                apk, aqk = a[p][k], a[q][k]
                a[p][k] = c * apk - s * aqk
                a[q][k] = s * apk + c * aqk
    return sorted([a[0][0], a[1][1], a[2][2]])


def transform_box(center: Vec, half: Vec, rot: Mat, trans: Vec) -> tuple[Vec, Vec]:
    """AABB (min, max) of an oriented box after rotation+translation."""
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    for sx in (-1, 1):
        for sy in (-1, 1):
            for sz in (-1, 1):
                p = (center[0] + sx * half[0], center[1] + sy * half[1], center[2] + sz * half[2])
                q = mat_vec(rot, p)
                for i in range(3):
                    v = q[i] + trans[i]
                    lo[i] = min(lo[i], v)
                    hi[i] = max(hi[i], v)
    return tuple(lo), tuple(hi)  # type: ignore[return-value]


# ------------------------------------------------------------------ meshes

MAX_MESH_BYTES = 64 * 1024 * 1024
_bbox_cache: dict[str, tuple[Vec, Vec] | None] = {}


def _bbox_points(points) -> tuple[Vec, Vec] | None:
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    n = 0
    for p in points:
        n += 1
        for i in range(3):
            if p[i] < lo[i]:
                lo[i] = p[i]
            if p[i] > hi[i]:
                hi[i] = p[i]
    if not n or any(math.isinf(v) or math.isnan(v) for v in lo + hi):
        return None
    return tuple(lo), tuple(hi)  # type: ignore[return-value]


def _stl_points(data: bytes):
    if len(data) >= 84:
        (ntri,) = struct.unpack_from("<I", data, 80)
        if 84 + ntri * 50 == len(data):
            for t in range(ntri):
                off = 84 + t * 50 + 12
                for v in range(3):
                    yield struct.unpack_from("<fff", data, off + v * 12)
            return
    text = data.decode("ascii", errors="ignore")
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[0].lower() == "vertex":
            try:
                yield (float(parts[1]), float(parts[2]), float(parts[3]))
            except ValueError:
                continue


def _obj_points(data: bytes):
    for line in data.decode("utf-8", errors="ignore").splitlines():
        if line.startswith("v "):
            parts = line.split()
            try:
                yield (float(parts[1]), float(parts[2]), float(parts[3]))
            except (ValueError, IndexError):
                continue


def mesh_bbox(path: str) -> tuple[Vec, Vec] | None:
    """Axis-aligned bbox of an STL/OBJ mesh in file units, or None if unsupported."""
    if path in _bbox_cache:
        return _bbox_cache[path]
    result = None
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in (".stl", ".obj") and os.path.getsize(path) <= MAX_MESH_BYTES:
            with open(path, "rb") as fh:
                data = fh.read()
            pts = _stl_points(data) if ext == ".stl" else _obj_points(data)
            result = _bbox_points(pts)
    except (OSError, struct.error):
        result = None
    _bbox_cache[path] = result
    return result
