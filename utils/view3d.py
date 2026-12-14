"""
三维视图：地面（实测/前期）与设计面（后期面）的三维三角面。

只画参与计算的范围：三角形先按计算边界裁剪；被挖空区切到的三角形细分后去掉落在挖空区内的小三角形
（仅用于显示，方量仍按精确裁剪计算）。高程夸张只改变显示比例，坐标轴刻度仍是真实高程。
"""
import math
from typing import List, Optional, Tuple

import numpy as np
import matplotlib
from matplotlib.cm import ScalarMappable
from matplotlib.colors import Normalize
from matplotlib.path import Path

from core.calculator import CalculationResult, TINEarthworkCalculator
from core.geometry import linear_plane
from utils.plotter import _SurveyCoordFormatter

HOLE_SUBDIVISION = 3      # 挖空区附近的三角形每条边等分 2³ = 8 份
MAX_FACES = 60000         # 超过时提示：matplotlib 三维绘制较慢
_DESIGN_EDGE_LIMIT = 15000  # 设计面超过该面数时省略边框线，提升大图旋转与导出性能


def _subdivide_batch(tris: np.ndarray, level: int) -> np.ndarray:
    """批量将三角形 [N, 3, 2] 每级四等分，返回 [N * 4^level, 3, 2]。"""
    for _ in range(level):
        a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
        ab, bc, ca = (a + b) / 2, (b + c) / 2, (c + a) / 2
        tris = np.concatenate([np.stack(t, axis=1) for t in
                               ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca))])
    return tris


def _subdivide(tri: np.ndarray, level: int) -> np.ndarray:
    """三角形 [3, 2] 每级四等分，返回 [4^level, 3, 2]。"""
    return _subdivide_batch(tri[None], level)


def _valid_faces(faces: Optional[List[np.ndarray]]) -> List[np.ndarray]:
    """过滤空面、不足 3 顶点或含非有限坐标的面片，避免绘图除零/NaN 崩溃。"""
    if not faces:
        return []
    result: List[np.ndarray] = []
    for face in faces:
        if face is None:
            continue
        arr = np.asarray(face, dtype=float)
        if arr.ndim == 2 and arr.shape[0] >= 3 and arr.shape[1] >= 3 and np.isfinite(arr[:, :3]).all():
            result.append(arr[:, :3])
    return result


def _format_origin_label(axis_name: str, offset: float) -> str:
    """格式化 3D 坐标轴局部偏移标签，避免负偏移出现双重负号或非有限值污染。"""
    try:
        val = float(offset)
    except (TypeError, ValueError):
        return f"{axis_name} (m)"
    if not math.isfinite(val) or abs(val) < 1e-9:
        return f"{axis_name} (m)"
    mag = abs(val)
    rounded = round(mag)
    mag_str = f"{int(rounded)}" if abs(mag - rounded) < 1e-6 else f"{mag:.3f}".rstrip("0").rstrip(".")
    sign = "−" if val > 0.0 else "+"
    return f"{axis_name} {sign} {mag_str} (m)"


def surface_faces(calculator: TINEarthworkCalculator) -> Tuple[List[np.ndarray], List[np.ndarray]]:
    """(地面三维面, 设计面三维面)，每个面为 [k, 3] 的局部坐标顶点 (x, y, z)。须在计算之后调用。"""
    if calculator is None or not getattr(calculator, "triangles", None):
        return [], []
    raw_origin = getattr(calculator, "origin", (0.0, 0.0)) or (0.0, 0.0)
    try:
        ox, oy = float(raw_origin[0]), float(raw_origin[1])
    except (TypeError, ValueError, IndexError):
        ox, oy = 0.0, 0.0
    if not (math.isfinite(ox) and math.isfinite(oy)):
        ox, oy = 0.0, 0.0
    eps_raw = float(getattr(calculator, "_eps", 1e-6) or 1e-6)
    eps = eps_raw * eps_raw if math.isfinite(eps_raw) else 1e-12
    natural: List[np.ndarray] = []
    design: List[np.ndarray] = []
    for tri in calculator.triangles:
        if tri.is_boundary or not tri.vertex_points or len(tri.vertex_points) < 3:
            continue
        corners = np.array([(float(p.x) - ox, float(p.y) - oy) for p in tri.vertex_points[:3]], dtype=float)
        if not np.isfinite(corners).all():
            continue
        planes = []
        valid_tri = True
        for key in ("z", "design_z"):
            try:
                values = [float(getattr(p, key)) for p in tri.vertex_points[:3]]
            except (AttributeError, TypeError, ValueError):
                valid_tri = False
                break
            if not all(math.isfinite(v) for v in values):
                valid_tri = False
                break
            plane = linear_plane(*map(tuple, corners), *values, eps=eps)
            if plane is None or not all(math.isfinite(c) for c in plane):
                planes.append((0.0, 0.0, sum(values) / 3.0))
            else:
                planes.append(plane)
        if not valid_tri:
            continue
        region = calculator._regions.get(tri.id)
        region = corners if region is None else np.asarray(region, dtype=float)
        if region.ndim != 2 or len(region) < 3 or region.shape[1] < 2:
            continue
        region = region[:, :2]
        if not np.isfinite(region).all():
            continue
        holes = calculator._hole_regions.get(tri.id)
        if holes:
            fan = np.array([(region[0], region[i], region[i + 1]) for i in range(1, len(region) - 1)], dtype=float)
            small = _subdivide_batch(fan, HOLE_SUBDIVISION)
            centers = small.mean(axis=1)
            inside = np.zeros(len(small), dtype=bool)
            for hole in holes:
                hole_arr = np.asarray(hole, dtype=float)
                if hole_arr.ndim == 2 and len(hole_arr) >= 3 and hole_arr.shape[1] >= 2 and np.isfinite(hole_arr[:, :2]).all():
                    inside |= Path(hole_arr[:, :2]).contains_points(centers)
            kept = small[~inside]
            if len(kept):
                for faces, (a, b, c) in ((natural, planes[0]), (design, planes[1])):
                    z = kept[:, :, 0] * a + kept[:, :, 1] * b + c
                    faces.extend(np.concatenate([kept, z[:, :, None]], axis=2))
        else:
            for faces, (a, b, c) in ((natural, planes[0]), (design, planes[1])):
                z = region[:, 0] * a + region[:, 1] * b + c
                faces.append(np.column_stack([region, z]))
    return natural, design


def draw_3d(ax, natural: List[np.ndarray], design: List[np.ndarray], result: CalculationResult,
            exaggeration: float = 1.0, show_natural: bool = True, show_design: bool = True,
            origin: Tuple[float, float] = (0.0, 0.0), cmap: str = "terrain"):
    """在 3D 坐标轴上画两个面；地面按高程着色，设计面半透明。"""
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    ax.clear()
    nat_faces = _valid_faces(natural) if show_natural else []
    des_faces = _valid_faces(design) if show_design else []
    shown = nat_faces + des_faces
    if not shown:
        ax.set_axis_off()
        return None

    all_xyz = np.concatenate(shown, axis=0)
    zmin, zmax = float(all_xyz[:, 2].min()), float(all_xyz[:, 2].max())
    flat_z = zmax <= zmin or np.isclose(zmax, zmin, rtol=1e-12, atol=1e-12)
    z_pad = max(abs(zmin) * 1e-6, 0.5)
    z_lo, z_hi = (zmin - z_pad, zmin + z_pad) if flat_z else (zmin, zmax)

    mappable = None
    if nat_faces:
        norm = Normalize(vmin=z_lo, vmax=z_hi)
        z_means = np.fromiter((face[:, 2].mean() for face in nat_faces), dtype=float, count=len(nat_faces))
        colors = matplotlib.colormaps[cmap](norm(z_means))
        nat_aa = len(nat_faces) <= _DESIGN_EDGE_LIMIT
        collection = Poly3DCollection(
            nat_faces, facecolors=colors, edgecolors="none", linewidths=0, antialiased=nat_aa
        )
        ax.add_collection3d(collection)
        mappable = ScalarMappable(norm=norm, cmap=cmap)
        mappable.set_array([])
    if des_faces:
        is_compare = bool(getattr(result, "is_compare", False))
        is_design_tin = bool(getattr(result, "is_design_tin", False))
        label_design = "后期面" if is_compare and not is_design_tin else "设计面"
        show_edges = len(des_faces) <= _DESIGN_EDGE_LIMIT
        collection = Poly3DCollection(
            des_faces,
            facecolors="#4C72B0",
            edgecolors="#2F4A73" if show_edges else "none",
            linewidths=0.1 if show_edges else 0,
            alpha=0.45,
            label=label_design,
            antialiased=show_edges,
        )
        ax.add_collection3d(collection)

    ax.set_axis_on()
    xmin, ymin = (float(v) for v in all_xyz[:, :2].min(axis=0))
    xmax, ymax = (float(v) for v in all_xyz[:, :2].max(axis=0))
    if np.isclose(xmax, xmin, rtol=1e-12, atol=1e-9):
        x_pad = max(abs(xmin) * 1e-6, 0.5)
        x_lo, x_hi = xmin - x_pad, xmin + x_pad
    else:
        x_lo, x_hi = xmin, xmax
    if np.isclose(ymax, ymin, rtol=1e-12, atol=1e-9):
        y_pad = max(abs(ymin) * 1e-6, 0.5)
        y_lo, y_hi = ymin - y_pad, ymin + y_pad
    else:
        y_lo, y_hi = ymin, ymax
    ax.set_xlim(x_lo, x_hi)
    ax.set_ylim(y_lo, y_hi)
    ax.set_zlim(z_lo, z_hi)

    # CGCS2000 大坐标与微高差 3D 刻度采用纯十进制/整基数偏移，关闭 1e7 科学计数法
    ax.xaxis.set_major_formatter(_SurveyCoordFormatter())
    ax.yaxis.set_major_formatter(_SurveyCoordFormatter())
    ax.zaxis.set_major_formatter(_SurveyCoordFormatter(large_threshold=1e5, ratio_threshold=10.0, zoom_ratio=1e6))

    try:
        exag = float(exaggeration)
    except (TypeError, ValueError):
        exag = 1.0
    if not np.isfinite(exag) or exag <= 0:
        exag = 1.0

    dx, dy = max(x_hi - x_lo, 1e-9), max(y_hi - y_lo, 1e-9)
    dz = max(zmax - zmin, 1e-9) * exag
    scale = max(dx, dy)
    # 极端长宽比铁路廊道保底水平视觉宽度 0.08，避免退化为细线并防全平场 Z 轴刻度重叠
    ax.set_box_aspect((max(dx / scale, 0.08), max(dy / scale, 0.08), max(min(dz / scale, 3.0), 0.05)))
    try:
        ox, oy = (origin if origin is not None else (0.0, 0.0))
    except (TypeError, ValueError):
        ox, oy = 0.0, 0.0
    ax.set_xlabel(_format_origin_label("X", ox))
    ax.set_ylabel(_format_origin_label("Y", oy))
    ax.set_zlabel("高程 (m)")
    return mappable


def face_count(natural: List[np.ndarray], design: List[np.ndarray]) -> int:
    return len(natural or ()) + len(design or ())


def exaggeration_value(text: str) -> Optional[float]:
    """高程夸张倍数：0.1~100 的数字，其他返回 None。"""
    if isinstance(text, bool):
        return None
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if np.isfinite(value) and 0.1 <= value <= 100 else None
