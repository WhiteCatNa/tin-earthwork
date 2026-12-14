"""
核心计算模块：TIN 三角网构建、按计算边界精确裁剪、挖填方计算

比较面（“设计面”）可以是统一高程、分区/逐点高程、斜面，或另一期测量的 TIN（两期土方对比）。
无论哪种，最终都落到“每个三角形顶点上的高差 = 实测 − 比较面”，三角形内线性变化，
由同一套边界裁剪与零线分割精确计算。
"""
import copy
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy.spatial import Delaunay, QhullError, cKDTree

from core import parallel
from core.breaklines import Breakline
from core.cdt import constrained_delaunay
from core.overlay import OverlayCells, clip_convex, overlay_triangulations
from core.surface import PlaneDesign, TinSurface
from core.geometry import (
    clip_by_sign,
    clip_ring_to_triangle,
    clip_segment_to_ring,
    normalize_ring,
    points_in_ring,
    polygon_integral,
    ring_inside_ring,
    ring_self_intersects,
    rings_overlap,
    signed_area,
    triangles_touching_ring,
    zero_crossing_points,
)

XY = Tuple[float, float]

# 退化/共线狭长三角形的相对行列式阈值（高于 IEEE 754 float64 叉积舍入噪声 ~1e-15）
_DEGEN_DET_REL = 1e-14

# 平面坐标重复判定容差 (m)，与导入时的数据检查一致
DUPLICATE_TOLERANCE = 1e-3
# 高程差在该范围内视为同一个点的重复记录 (m)
ELEVATION_TOLERANCE = 1e-3
# 边界内测点覆盖面积低于该比例时提示
COVERAGE_WARN_RATIO = 0.995
# 提示信息里最多列出的点号数量
MAX_LISTED = 10

MODE_DESIGN = "design"
MODE_COMPARE = "compare"
# 两期对比时，后期测点在明细中的点号前缀；叠加产生的交点命名前缀
COMPARE_ID_PREFIX = "后期-"
# 比较面是设计三角网（设计点、设计等高线等）时，设计点在明细中的点号前缀
DESIGN_TIN_ID_PREFIX = "设计-"
COMPARE_PERIOD = "period"   # 两期对比：前期 − 后期
COMPARE_DESIGN = "design"   # 设计三角网：实测 − 设计
CROSSING_ID_PREFIX = "交点"
# 特征线上新增的构网顶点（3D 折线顶点、特征线交点）的点号前缀
BREAKLINE_ID_PREFIX = "特征线"
# 两条特征线在交点处插值高程相差超过该值时提示 (m)
BREAKLINE_CROSS_WARN = 0.05


@dataclass
class SurveyPoint:
    """测量点"""
    id: str
    x: float
    y: float
    z: float  # 实测高程
    design_z: float = 0.0  # 设计高程
    delta_z: float = 0.0   # 高差 (实测 - 设计)
    has_design_z: bool = False  # 是否从文件带来逐点设计高程


@dataclass
class Triangle:
    """三角形单元。

    面积、方量均只统计计算边界以内的部分；跨边界的三角形按边界精确裁剪。
    """
    id: int
    vertex_ids: Tuple[int, int, int]  # 顶点索引
    vertex_points: Tuple[SurveyPoint, SurveyPoint, SurveyPoint]
    area: float = 0.0          # 边界内的水平投影面积
    avg_delta_z: float = 0.0   # 边界内的平均高差 (体积 / 面积)
    volume: float = 0.0
    cut_volume: float = 0.0
    fill_volume: float = 0.0
    cut_area: float = 0.0
    fill_area: float = 0.0
    is_boundary: bool = False  # 完全位于计算边界外，不参与计算
    is_clipped: bool = False   # 部分位于边界内（或部分落在挖空区内），已按边界裁剪
    is_mixed: bool = False     # 边界内部分同时有挖有填
    # 混合或被裁剪时，挖方/填方区域的平面多边形（用于绘图）
    cut_polygon: List[XY] = field(default_factory=list)
    fill_polygon: List[XY] = field(default_factory=list)
    # 边界内的零填挖线段
    zero_segments: List[Tuple[XY, XY]] = field(default_factory=list)


@dataclass
class CalculationResult:
    """计算结果汇总"""
    total_cut: float = 0.0
    total_fill: float = 0.0
    net_volume: float = 0.0
    triangle_count: int = 0
    mixed_triangle_count: int = 0
    clipped_triangle_count: int = 0
    computed_area: float = 0.0   # 实际参与计算的水平面积
    boundary_area: float = 0.0   # 计算边界面积，未设边界时为 0
    design_min: float = 0.0
    design_max: float = 0.0
    triangles: List[Triangle] = field(default_factory=list)
    boundary_points: List[XY] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    mode: str = MODE_DESIGN               # MODE_DESIGN：与设计面比较；MODE_COMPARE：两期对比
    design_description: str = ""          # 斜面、两期对比时的比较面说明
    compare_point_count: int = 0          # 两期对比时后期测点数
    grid_check: Optional[Any] = None      # 方格网校核结果（core.grid_check.GridCheckResult）
    breaklines: List[Breakline] = field(default_factory=list)          # 参与构网的特征线（前期）
    compare_breaklines: List[Breakline] = field(default_factory=list)  # 两期对比时后期的特征线
    without_breaklines: Optional[Tuple[float, float]] = None           # 不加特征线时的 (挖方, 填方)，供对比
    holes: List[List[XY]] = field(default_factory=list)            # 挖空区（不计方量）
    hole_area: float = 0.0                # 挖空区落在计算范围内的面积
    max_edge_length: Optional[float] = None                         # 三角网清理：剔除的最大边长
    trimmed_triangles: List[List[XY]] = field(default_factory=list)  # 因边长过大被剔除的三角形
    soil_balance: Optional[Any] = None    # 土方平衡（core.balance.SoilBalance）
    contours: Optional[Any] = None        # 等高线（core.contours.ContourSet）
    sections: Optional[Any] = None        # 断面法（core.sections.SectionResult）
    layers: Optional[Any] = None          # 分层土方（core.layers.LayerResult）
    uncertainty: Optional[Any] = None     # 不确定度评定（core.uncertainty.UncertaintyResult）
    compare_kind: str = COMPARE_PERIOD    # 三角网叠加时比较面的含义：后期测量或设计三角网

    @property
    def has_breaklines(self) -> bool:
        return bool(self.breaklines or self.compare_breaklines)

    @property
    def is_design_tin(self) -> bool:
        return self.is_compare and self.compare_kind == COMPARE_DESIGN

    @property
    def is_compare(self) -> bool:
        return self.mode == MODE_COMPARE

    @property
    def uniform_design(self) -> bool:
        return abs(self.design_max - self.design_min) < 1e-9

    @property
    def design_text(self) -> str:
        """报告中的设计高程（比较面）说明。"""
        if self.design_description:
            return self.design_description
        if self.uniform_design:
            return f"{self.design_min:.3f} m"
        return f"按点变化 {self.design_min:.3f} ~ {self.design_max:.3f} m（分区/逐点设计高程）"

    @property
    def coverage_ratio(self) -> Optional[float]:
        if self.boundary_area <= 0:
            return None
        return self.computed_area / self.boundary_area


def _signed_areas(tri_xy: np.ndarray) -> np.ndarray:
    p0, p1, p2 = tri_xy[:, 0], tri_xy[:, 1], tri_xy[:, 2]
    return ((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1])) / 2


def _triangle_planes(tri_xy: np.ndarray, tri_z: np.ndarray) -> np.ndarray:
    """每个三角形上 z = a·x + b·y + c 的系数 (n, 3)；退化/极端狭长三角形取三点平均高程。"""
    x0, y0 = tri_xy[:, 0, 0], tri_xy[:, 0, 1]
    x1, y1 = tri_xy[:, 1, 0] - x0, tri_xy[:, 1, 1] - y0
    x2, y2 = tri_xy[:, 2, 0] - x0, tri_xy[:, 2, 1] - y0
    z0, z1, z2 = tri_z[:, 0], tri_z[:, 1] - tri_z[:, 0], tri_z[:, 2] - tri_z[:, 0]
    det = x1 * y2 - x2 * y1
    e3x, e3y = x2 - x1, y2 - y1
    scale = np.maximum(
        np.maximum(x1 * x1 + y1 * y1, x2 * x2 + y2 * y2),
        e3x * e3x + e3y * e3y,
    )
    good = (np.abs(det) > scale * _DEGEN_DET_REL) & np.isfinite(det)
    safe = np.where(good, det, 1.0)
    a = np.where(good, (z1 * y2 - z2 * y1) / safe, 0.0)
    b = np.where(good, (z2 * x1 - z1 * x2) / safe, 0.0)
    good_ab = good & np.isfinite(a) & np.isfinite(b)
    a = np.where(good_ab, a, 0.0)
    b = np.where(good_ab, b, 0.0)
    mean_z = tri_z.mean(axis=1)
    c = np.where(good_ab, z0 - a * x0 - b * y0, mean_z)
    good_c = good_ab & np.isfinite(c)
    a = np.where(good_c, a, 0.0)
    b = np.where(good_c, b, 0.0)
    c = np.where(good_c, c, mean_z)
    return np.column_stack([a, b, c]).reshape(-1, 3)


def _triangle_local_planes(tri_xy: np.ndarray, tri_z: np.ndarray) -> np.ndarray:
    """每个三角形以首顶点为锚点的局部平面 (x0, y0, z0, a, b)，避免 z0 - a*x0 - b*y0 大数相消。"""
    x0, y0 = tri_xy[:, 0, 0], tri_xy[:, 0, 1]
    x1, y1 = tri_xy[:, 1, 0] - x0, tri_xy[:, 1, 1] - y0
    x2, y2 = tri_xy[:, 2, 0] - x0, tri_xy[:, 2, 1] - y0
    z0, z1, z2 = tri_z[:, 0], tri_z[:, 1] - tri_z[:, 0], tri_z[:, 2] - tri_z[:, 0]
    det = x1 * y2 - x2 * y1
    e3x, e3y = x2 - x1, y2 - y1
    scale = np.maximum(
        np.maximum(x1 * x1 + y1 * y1, x2 * x2 + y2 * y2),
        e3x * e3x + e3y * e3y,
    )
    good = (np.abs(det) > scale * _DEGEN_DET_REL) & np.isfinite(det)
    safe = np.where(good, det, 1.0)
    a = np.where(good, (z1 * y2 - z2 * y1) / safe, 0.0)
    b = np.where(good, (z2 * x1 - z1 * x2) / safe, 0.0)
    good_ab = good & np.isfinite(a) & np.isfinite(b)
    a = np.where(good_ab, a, 0.0)
    b = np.where(good_ab, b, 0.0)
    anchor_z = np.where(good_ab, z0, tri_z.mean(axis=1))
    return np.column_stack([x0, y0, anchor_z, a, b]).reshape(-1, 5)


def _triangle_local_plane(
    vertices: Sequence[XY], values: Sequence[float], eps_sq: float
) -> Optional[Tuple[float, float, float, float, float]]:
    """单个三角形以首顶点为锚点的局部线性平面 (x0, y0, v0, a, b)；退化/狭长时返回 None。"""
    x0, y0 = float(vertices[0][0]), float(vertices[0][1])
    x1, y1 = float(vertices[1][0]) - x0, float(vertices[1][1]) - y0
    x2, y2 = float(vertices[2][0]) - x0, float(vertices[2][1]) - y0
    det = x1 * y2 - x2 * y1
    e3x, e3y = x2 - x1, y2 - y1
    scale = max(x1 * x1 + y1 * y1, x2 * x2 + y2 * y2, e3x * e3x + e3y * e3y)
    if not math.isfinite(det) or not (abs(det) > max(eps_sq, scale * _DEGEN_DET_REL)):
        return None
    v0 = float(values[0])
    dv1 = float(values[1]) - v0
    dv2 = float(values[2]) - v0
    a = (dv1 * y2 - dv2 * y1) / det
    b = (dv2 * x1 - dv1 * x2) / det
    if not (math.isfinite(a) and math.isfinite(b)):
        return None
    return x0, y0, v0, a, b


def _on_ring_boundary(point: XY, ring: np.ndarray) -> bool:
    """判断点是否恰好落在多边形某条边（含端点）上，确保内点严格远离边界。"""
    px, py = point
    pts = ring.tolist()
    n = len(pts)
    for i in range(n):
        ax, ay = pts[i]
        bx, by = pts[i + 1 if i + 1 < n else 0]
        ex, ey = bx - ax, by - ay
        len_sq = ex * ex + ey * ey
        if len_sq == 0.0:
            if px == ax and py == ay:
                return True
            continue
        dx, dy = px - ax, py - ay
        dot = dx * ex + dy * ey
        if dot < -1e-12 * len_sq or dot > (1.0 + 1e-12) * len_sq:
            continue
        cross = dx * ey - dy * ex
        if cross * cross <= 1e-24 * len_sq * len_sq:
            return True
    return False


def _strict_interior_point(ring: np.ndarray) -> Optional[XY]:
    """返回简单逆时针多边形严格内部的一点，用于捕获完全重合或顶点全落边界的内接挖空区。"""
    n = len(ring)
    if n < 3:
        return None
    cx = float(ring[:, 0].mean())
    cy = float(ring[:, 1].mean())
    if bool(points_in_ring(np.array([[cx, cy]], dtype=float), ring)[0]) and not _on_ring_boundary((cx, cy), ring):
        return (cx, cy)
    pts = ring.tolist()
    order = sorted(range(n), key=lambda k: (pts[k][1], pts[k][0]))
    for idx in order:
        prev_i = (idx - 1) % n
        next_i = (idx + 1) % n
        px, py = pts[prev_i]
        ix, iy = pts[idx]
        nx, ny = pts[next_i]
        if (ix - px) * (ny - iy) - (iy - py) * (nx - ix) <= 0.0:
            continue
        ex, ey = nx - px, ny - py
        e0x, e0y = ix - px, iy - py
        e1x, e1y = nx - ix, ny - iy
        e2x, e2y = px - nx, py - ny
        best_q: Optional[XY] = None
        best_depth = -1.0
        for k in range(n):
            if k == prev_i or k == idx or k == next_i:
                continue
            qx, qy = pts[k]
            if (
                e0x * (qy - py) - e0y * (qx - px) >= 0.0
                and e1x * (qy - iy) - e1y * (qx - ix) >= 0.0
                and e2x * (qy - ny) - e2y * (qx - nx) >= 0.0
            ):
                depth = ey * (qx - px) - ex * (qy - py)
                if depth > best_depth:
                    best_depth = depth
                    best_q = (qx, qy)
        if best_q is None:
            cand = ((px + ix + nx) / 3.0, (py + iy + ny) / 3.0)
        else:
            cand = ((ix + best_q[0]) * 0.5, (iy + best_q[1]) * 0.5)
        if bool(points_in_ring(np.array([cand], dtype=float), ring)[0]) and not _on_ring_boundary(cand, ring):
            return cand
    return None


def _fan_triangles(index: np.ndarray, sizes: np.ndarray) -> np.ndarray:
    """把首尾相接存放的多边形（顶点序号 index，各自顶点数 sizes）扇形剖分成三角形。

    先去掉多边形内相邻重复的顶点和与起点重复的终点；三角形顺序为逐个多边形、逐个扇形。
    """
    if not len(index) or not len(sizes):
        return np.empty((0, 3), dtype=np.int64)
    cell = np.repeat(np.arange(len(sizes)), sizes)
    keep = np.ones(len(index), dtype=bool)
    keep[1:] = (index[1:] != index[:-1]) | (cell[1:] != cell[:-1])
    index, cell = index[keep], cell[keep]
    if not len(index):
        return np.empty((0, 3), dtype=np.int64)

    counts = np.bincount(cell, minlength=len(sizes))
    ends = np.cumsum(counts) - 1
    starts = ends - counts + 1
    closed = (counts >= 2) & (index[starts.clip(0, len(index) - 1)] == index[ends.clip(0)])
    keep = np.ones(len(index), dtype=bool)
    keep[ends[closed]] = False
    index, cell = index[keep], cell[keep]
    if not len(index):
        return np.empty((0, 3), dtype=np.int64)

    counts = np.bincount(cell, minlength=len(sizes))
    starts = np.cumsum(counts) - counts
    position = np.arange(len(index)) - starts[cell]
    middle = np.nonzero((position >= 1) & (position <= counts[cell] - 2))[0]
    return np.column_stack([index[starts[cell[middle]]], index[middle], index[middle + 1]]).astype(np.int64).reshape(-1, 3)


def format_id_list(ids: List[str]) -> str:
    """提示信息中列出点号，过多时截断。"""
    text = "、".join(ids[:MAX_LISTED])
    if len(ids) > MAX_LISTED:
        text += f" 等共 {len(ids)} 个"
    return text


def _to_global(polygon, origin: XY) -> List[XY]:
    ox, oy = origin
    return [(float(x) + ox, float(y) + oy) for x, y in polygon]


def _triangle_volume(points: Sequence[XY], dz: List[float], region: Optional[np.ndarray],
                     origin: XY, eps: float, ring: Optional[np.ndarray],
                     holes: Sequence[np.ndarray] = ()) -> tuple:
    """单个三角形在边界内部分的挖填方（挖空区部分另由 _subtract_holes 扣除）。

    points 为三个顶点的全局坐标，dz 为顶点高差，region 为被边界裁剪后的区域（局部坐标，未裁剪为 None），
    holes 为与该三角形相交的挖空区（只用于裁剪零线）。
    返回 (面积, 净体积, 挖方, 填方, 挖方面积, 填方面积, 平均高差, 是否混合, 挖方多边形, 填方多边形, 零线段)。
    """
    (x0, y0), (x1, y1), (x2, y2) = points
    ox, oy = origin
    vertices = [(x0 - ox, y0 - oy), (x1 - ox, y1 - oy), (x2 - ox, y2 - oy)]
    clipped = region is not None
    cut_volume = fill_volume = cut_area = fill_area = 0.0
    cut_polygon: List[XY] = []
    fill_polygon: List[XY] = []

    if clipped:
        local_plane = _triangle_local_plane(vertices, dz, eps * eps)
        polygon = [(float(x), float(y)) for x, y in region]
        if local_plane is None:
            values = [sum(dz) / 3.0] * len(polygon)
        else:
            px0, py0, pz0, a, b = local_plane
            values = [pz0 + a * (x - px0) + b * (y - py0) for x, y in polygon]
    else:
        polygon, values = vertices, dz

    has_cut = any(v > 0 for v in values)
    has_fill = any(v < 0 for v in values)

    if not (has_cut and has_fill):
        if clipped:
            area, volume = polygon_integral(polygon, values)
        else:
            (lx0, ly0), (lx1, ly1), (lx2, ly2) = vertices
            area = abs(((lx1 - lx0) * (ly2 - ly0) - (lx2 - lx0) * (ly1 - ly0)) / 2)
            volume = area * sum(dz) / 3
        if volume > 0:
            cut_volume, cut_area = volume, area
        elif volume < 0:
            fill_volume, fill_area = -volume, area
        if clipped:
            target = cut_polygon if volume > 0 else fill_polygon
            target.extend(_to_global(polygon, origin))
        average = volume / area if area > 0 and math.isfinite(area) else 0.0
        return (area, volume, cut_volume, fill_volume, cut_area, fill_area, average, False,
                cut_polygon, fill_polygon, [])

    cut_poly, cut_values = clip_by_sign(polygon, values, positive=True)
    fill_poly, fill_values = clip_by_sign(polygon, values, positive=False)
    cut_area, cut = polygon_integral(cut_poly, cut_values)
    fill_area, fill = polygon_integral(fill_poly, fill_values)
    cut_volume = max(cut, 0.0)
    fill_volume = max(-fill, 0.0)
    volume = cut_volume - fill_volume
    area = cut_area + fill_area
    average = volume / area if area > 0 and math.isfinite(area) else 0.0

    zero_segments: List[Tuple[XY, XY]] = []
    zero = zero_crossing_points(vertices, dz)
    if len(zero) == 2:
        # 与 TINEarthworkCalculator.clip_to_region 相同：先裁到边界以内，再去掉挖空区
        segments = [(zero[0], zero[1])]
        if clipped and ring is not None:
            segments = clip_segment_to_ring(zero[0], zero[1], ring)
        for hole in holes:
            segments = [part for a, b in segments for part in clip_segment_to_ring(a, b, hole, inside=False)]
        zero_segments = [tuple(_to_global(segment, origin)) for segment in segments]
    return (area, volume, cut_volume, fill_volume, cut_area, fill_area, average, True,
            _to_global(cut_poly, origin), _to_global(fill_poly, origin), zero_segments)


def _clip_task(task) -> List[Tuple[bool, Optional[np.ndarray]]]:
    """跨边界三角形按边界裁剪：[(是否落在边界外, 边界内区域；整个在边界内时为 None)]。"""
    ring, triangles, area_tol = task
    clips: List[Tuple[bool, Optional[np.ndarray]]] = []
    for triangle in triangles:
        region = clip_ring_to_triangle(ring, triangle)
        region_area = abs(signed_area(region))
        full_area = abs(signed_area(triangle))
        if region_area <= area_tol:
            clips.append((True, None))
        elif full_area - region_area > area_tol + full_area * 1e-9:
            clips.append((False, region))
        else:
            clips.append((False, None))
    return clips


def _hole_clip_task(task) -> List[Optional[np.ndarray]]:
    """与挖空区接触的三角形按挖空区裁剪：落在挖空区内的多边形（面积不大于 area_tol 时为 None）。"""
    ring, triangles, area_tol = task
    pieces: List[Optional[np.ndarray]] = []
    for triangle in triangles:
        piece = clip_ring_to_triangle(ring, triangle)
        if abs(signed_area(piece)) > area_tol:
            pieces.append(piece)
        else:
            pieces.append(None)
    return pieces


def _volume_batch(xy: np.ndarray, dz: np.ndarray, regions: List[Optional[np.ndarray]],
                  hole_indices: List[Tuple[int, ...]], context) -> list:
    origin, eps, ring, hole_rings = context
    return [
        _triangle_volume(
            points, values, region, origin, eps, ring,
            tuple(hole_rings[h] for h in h_ids) if h_ids else (),
        )
        for points, values, region, h_ids in zip(xy.tolist(), dz.tolist(), regions, hole_indices)
    ]


def _volume_task(task) -> tuple:
    """子进程任务：一批三角形的方量，打包成数组传回（浮点值不变，传输比逐个元组快得多）。"""
    results = _volume_batch(*task)
    scalars = np.array([values[:7] for values in results], dtype=float).reshape(-1, 7)
    mixed = np.fromiter((values[7] for values in results), dtype=bool, count=len(results))
    counts = np.array([(len(values[8]), len(values[9]), len(values[10])) for values in results],
                      dtype=np.int64).reshape(-1, 3)
    flat: List[XY] = []
    for values in results:
        flat.extend(values[8])
        flat.extend(values[9])
        for segment in values[10]:
            flat.extend(segment)
    return scalars, mixed, counts, np.array(flat, dtype=float).reshape(-1, 2)


def _unpack_volumes(packed: tuple):
    """_volume_task 结果还原为与 _triangle_volume 相同的元组。"""
    scalars, mixed, counts, flat = packed
    points = [tuple(point) for point in flat.tolist()]
    pos = 0
    for row, is_mixed, (cut_count, fill_count, segment_count) in zip(scalars.tolist(), mixed.tolist(), counts.tolist()):
        cut = points[pos:pos + cut_count]
        pos += cut_count
        fill = points[pos:pos + fill_count]
        pos += fill_count
        segments = [(points[pos + 2 * k], points[pos + 2 * k + 1]) for k in range(segment_count)]
        pos += 2 * segment_count
        yield (*row, is_mixed, cut, fill, segments)


class TINEarthworkCalculator:
    """TIN 土方计算核心类"""

    def __init__(self, design_elevation: float = 0.0):
        self.design_elevation = design_elevation
        self.design_plane: Optional[PlaneDesign] = None   # 斜面设计面；None 为统一高程
        self.design_overrides: Dict[str, float] = {}      # 分区：单独指定设计高程的点
        self.points: List[SurveyPoint] = []
        self.compare_points: List[SurveyPoint] = []       # 两期对比的后期测点；空表示与设计面比较
        self.compare_kind = COMPARE_PERIOD                 # compare_points 是后期测量，还是设计三角网的点
        self.boundary_polygon: List[XY] = []
        self.triangles: List[Triangle] = []
        self.warnings: List[str] = []
        self._origin: Tuple[float, float] = (0.0, 0.0)
        self._ring: Optional[np.ndarray] = None       # 局部坐标下的逆时针边界
        self._regions: Dict[int, np.ndarray] = {}     # 被裁剪三角形在边界内的部分（局部坐标）
        self._boundary_area = 0.0
        self._eps = 1e-9
        # 构网时的前期/后期三角网（曲面 + 参与构网的顶点），供任意位置插值（方格网校核）
        self._tin_a: Optional[Tuple[TinSurface, List[SurveyPoint]]] = None
        self._tin_b: Optional[Tuple[TinSurface, List[SurveyPoint]]] = None
        self.breaklines: List[Breakline] = []          # 前期（或唯一一期）测量的特征线
        self.compare_breaklines: List[Breakline] = []  # 两期对比时后期测量的特征线
        self.breakline_points: List[SurveyPoint] = []  # 最近一次构网时特征线上新增的顶点
        self._overlap_ratio: Optional[float] = None   # 两期对比：共同覆盖面积 / 前期范围面积
        self.holes: List[List[XY]] = []               # 挖空区：建筑物、水池等不计方量的区域
        self._validate_holes = True
        self._hole_regions: Dict[int, List[np.ndarray]] = {}  # 三角形落在挖空区内的部分（局部坐标）
        self._tri_hole_indices: Dict[int, List[int]] = {}     # 与各三角形实际相交的挖空区序号
        self._hole_rings: List[np.ndarray] = []
        self._hole_area = 0.0
        self.max_edge_length: Optional[float] = None  # 剔除边长大于该值的三角形（凸包边缘的狭长三角形）
        self.trimmed_triangles: List[List[XY]] = []   # 最近一次构网时被剔除的三角形（全局坐标）

    @property
    def mode(self) -> str:
        return MODE_COMPARE if self.compare_points else MODE_DESIGN

    def _apply_design(self):
        """按当前设计面（统一高程或斜面）和分区覆盖刷新每个测点的设计高程与高差。"""
        for pt in self.points:
            if pt.id in self.design_overrides:
                pt.design_z = float(self.design_overrides[pt.id])
            elif self.design_plane is not None:
                pt.design_z = float(self.design_plane.elevation(pt.x, pt.y))
            else:
                pt.design_z = self.design_elevation
            pt.delta_z = pt.z - pt.design_z
        # 特征线上新增的顶点不在分区里；分区、逐点设计高程要重新构网才能刷新
        if not self.design_overrides:
            for pt in self.breakline_points:
                if self.design_plane is not None:
                    pt.design_z = float(self.design_plane.elevation(pt.x, pt.y))
                else:
                    pt.design_z = self.design_elevation
                pt.delta_z = pt.z - pt.design_z

    def set_design_elevation(self, elevation: float):
        """设置统一设计高程"""
        value = float(elevation)
        if not math.isfinite(value):
            raise ValueError("设计高程必须是有限数字")
        self.design_elevation = value
        self.design_plane = None
        self.design_overrides = {}
        self._apply_design()

    def set_design_elevations(self, elevations: Dict[str, float], default: Optional[float] = None):
        """设置分区设计高程 (点号 -> 高程)。

        未列出的点使用 default；不传 default 时沿用当前的统一设计高程。
        """
        if default is not None:
            default_val = float(default)
            if not math.isfinite(default_val):
                raise ValueError("默认设计高程必须是有限数字")
            self.design_elevation = default_val
        cleaned_overrides: Dict[str, float] = {}
        for key, value in elevations.items():
            num = float(value)
            if not math.isfinite(num):
                raise ValueError(f"分区设计高程包含无效数字（点号 {key}）")
            cleaned_overrides[str(key)] = num
        self.design_plane = None
        self.design_overrides = cleaned_overrides
        self._apply_design()

    def set_design_plane(self, plane: PlaneDesign, overrides: Optional[Dict[str, float]] = None):
        """设置斜面设计面；overrides 中的点单独指定设计高程（分区）。"""
        for label, value in (
            ("基准点 X", plane.x0),
            ("基准点 Y", plane.y0),
            ("基准高程 H0", plane.h0),
            ("X 向坡度", plane.slope_x),
            ("Y 向坡度", plane.slope_y),
        ):
            if not math.isfinite(float(value)):
                raise ValueError(f"斜面设计面{label}必须是有限数字")
        cleaned_overrides: Dict[str, float] = {}
        for key, value in (overrides or {}).items():
            num = float(value)
            if not math.isfinite(num):
                raise ValueError(f"分区设计高程包含无效数字（点号 {key}）")
            cleaned_overrides[str(key)] = num
        self.design_plane = plane
        self.design_overrides = cleaned_overrides
        self._apply_design()

    def set_compare_points(self, points: Optional[Sequence[SurveyPoint]], kind: str = COMPARE_PERIOD):
        """设置两期对比的后期测点；传空则回到与设计面比较。

        kind=COMPARE_DESIGN 时这些点是设计面（设计点、设计等高线上的点）构成的设计三角网，
        计算方法与两期对比相同，只是报告用语为“实测 − 设计”。
        """
        self.compare_points = list(points or [])
        self.compare_kind = kind if kind in (COMPARE_PERIOD, COMPARE_DESIGN) else COMPARE_PERIOD

    def _period_labels(self) -> Tuple[str, str]:
        return ("实测", "设计") if self.compare_kind == COMPARE_DESIGN else ("前期", "后期")

    def add_points(self, points: List[SurveyPoint]):
        """添加测量点。

        若测点已带逐点设计高程，则保留并刷新高差；否则套用当前设计面。
        """
        self.points = points
        if any(pt.has_design_z for pt in points):
            for pt in self.points:
                pt.delta_z = pt.z - pt.design_z
            unique = {round(pt.design_z, 6) for pt in points if pt.has_design_z}
            if len(unique) == 1:
                self.design_elevation = next(iter(unique))
        else:
            self._apply_design()

    def set_breaklines(self, lines: Optional[Sequence[Breakline]], compare_lines: Optional[Sequence[Breakline]] = None):
        """设置特征线：lines 用于前期（或唯一一期）测量，compare_lines 用于两期对比的后期测量。"""
        self.breaklines = list(lines or [])
        self.compare_breaklines = list(compare_lines or [])

    def set_boundary(self, boundary: List[XY]):
        """设置计算边界"""
        self.boundary_polygon = boundary

    def set_holes(self, holes: Optional[Sequence[Sequence[XY]]], validate: bool = True):
        """设置挖空区（多个多边形）。挖空区内不计方量，须位于计算边界之内且互不重叠。

        validate=False 只供内部使用（方格网校核传入已裁剪好的区域）。
        """
        self.holes = [[(float(x), float(y)) for x, y in ring] for ring in (holes or []) if len(ring)]
        self._validate_holes = validate

    def set_max_edge_length(self, length: Optional[float]):
        """三角网清理：剔除任一边长大于 length 的三角形；None 或 0 表示不剔除。"""
        if length is not None:
            length = float(length)
            if not math.isfinite(length) or length < 0:
                raise ValueError("最大边长必须是不小于 0 的数字")
        self.max_edge_length = length or None

    # ------------------------------------------------------------------
    # 构网
    # ------------------------------------------------------------------

    @staticmethod
    def _check_finite(points: Sequence[SurveyPoint], label: str = ""):
        bad = [
            str(pt.id) for pt in points
            if not all(math.isfinite(value) for value in (pt.x, pt.y, pt.z, pt.design_z))
        ]
        if bad:
            raise ValueError(f"以下{label}测点的坐标或高程为空或不是数字，请修正后再计算：{format_id_list(bad)}")

    def _unique_point_indices(
        self,
        points: Sequence[SurveyPoint],
        coords: np.ndarray,
        label: str = "",
        *,
        check_design: bool = True,
    ) -> np.ndarray:
        """合并平面距离不超过 DUPLICATE_TOLERANCE 的重复测点；高程冲突时报错，避免随机丢点。

        先平移至局部原点，分两阶段 O(N log N) 去重：
        1) 字典序排序折叠完全同坐标点（避免大批量重合点在近邻查询中产生二次配对）；
        2) cKDTree(k=2) 筛出存在近邻的候选，用 9 邻格精确欧氏距离聚类，彻底消除
           round 分桶的 0.5mm 网格边界漏检与对角误合并，同时规避 int64 溢出。
        """
        n = len(coords)
        if n <= 1:
            return np.arange(n, dtype=np.int64)

        origin = coords.min(axis=0)
        local = coords - origin

        # 阶段 1：完全相同平面坐标 O(N log N) 折叠
        order = np.lexsort((local[:, 1], local[:, 0]))
        s_local = local[order]
        diff_exact = np.empty(n, dtype=bool)
        diff_exact[0] = True
        diff_exact[1:] = (s_local[1:, 0] != s_local[:-1, 0]) | (s_local[1:, 1] != s_local[:-1, 1])
        exact_starts = np.nonzero(diff_exact)[0]
        exact_multi: Dict[int, List[int]] = {}
        if len(exact_starts) == n:
            rep_orig_idx = np.arange(n, dtype=np.int64)
            rep_local = local
            has_exact_dups = False
        else:
            has_exact_dups = True
            exact_ends = np.append(exact_starts[1:], n)
            group_sizes = exact_ends - exact_starts
            rep_orig_idx = order[exact_starts].astype(np.int64, copy=True)
            multi = np.nonzero(group_sizes > 1)[0]
            for g in multi.tolist():
                members_idx = np.sort(order[exact_starts[g]:exact_ends[g]])
                first_idx = int(members_idx[0])
                rep_orig_idx[g] = first_idx
                exact_multi[first_idx] = members_idx.tolist()
            rep_orig_idx.sort()
            rep_local = local[rep_orig_idx]

        # 阶段 2：精确欧氏距离 <= DUPLICATE_TOLERANCE 近邻聚类
        tol = DUPLICATE_TOLERANCE
        tol_sq_eps = tol * tol * (1.0 + 1e-12)
        m = len(rep_orig_idx)
        has_near_dups = False
        near_mask: Optional[np.ndarray] = None
        if m >= 2:
            tree = cKDTree(rep_local)
            # SciPy cKDTree.query 的 distance_upper_bound 为严格小于，略微放宽后再精确比较 <= tol
            dists, _ = tree.query(rep_local, k=2, distance_upper_bound=tol * (1.0 + 1e-9))
            near_mask = dists[:, 1] <= tol * (1.0 + 1e-12)
            has_near_dups = bool(near_mask.any())

        if not has_exact_dups and not has_near_dups:
            return np.arange(n, dtype=np.int64)

        dup_clusters: List[List[int]] = []
        if not has_near_dups:
            kept = rep_orig_idx
            for first_idx in rep_orig_idx.tolist():
                members = exact_multi.get(first_idx)
                if members is not None:
                    dup_clusters.append(members)
        else:
            assert near_mask is not None
            kept_list: List[int] = []
            # 仅对有近邻的代表点做 9 邻格圆堆叠聚类（每格最多 O(1) 个已接受代表点）
            cell_reps: Dict[Tuple[int, int], List[Tuple[int, float, float, int]]] = {}
            near_clusters: List[List[int]] = []
            near_coords = rep_local.tolist()
            floor = math.floor
            for r_pos, (orig_idx, is_near) in enumerate(zip(rep_orig_idx.tolist(), near_mask.tolist())):
                members = exact_multi.get(orig_idx)
                if not is_near:
                    kept_list.append(orig_idx)
                    if members is not None:
                        dup_clusters.append(members)
                    continue
                rx, ry = near_coords[r_pos]
                sx, sy = rx / tol, ry / tol
                if not (math.isfinite(sx) and math.isfinite(sy)):
                    kept_list.append(orig_idx)
                    if members is not None:
                        dup_clusters.append(members)
                    continue
                cx = floor(sx)
                cy = floor(sy)
                best_cluster = -1
                best_d2 = tol_sq_eps
                best_owner_idx = -1
                for dcx in (-1, 0, 1):
                    for dcy in (-1, 0, 1):
                        bucket = cell_reps.get((cx + dcx, cy + dcy))
                        if not bucket:
                            continue
                        for owner_idx, ox, oy, cid in bucket:
                            ddx = rx - ox
                            ddy = ry - oy
                            d2 = ddx * ddx + ddy * ddy
                            if d2 <= tol_sq_eps and (
                                best_cluster < 0 or d2 < best_d2 or (d2 == best_d2 and owner_idx < best_owner_idx)
                            ):
                                best_d2 = d2
                                best_cluster = cid
                                best_owner_idx = owner_idx
                if best_cluster >= 0:
                    if members is not None:
                        near_clusters[best_cluster].extend(members)
                    else:
                        near_clusters[best_cluster].append(orig_idx)
                else:
                    cid = len(near_clusters)
                    near_clusters.append(list(members) if members is not None else [orig_idx])
                    cell_reps.setdefault((cx, cy), []).append((orig_idx, rx, ry, cid))
                    kept_list.append(orig_idx)
            for cluster in near_clusters:
                if len(cluster) > 1:
                    cluster.sort()
                    dup_clusters.append(cluster)
            kept_list.sort()
            kept = np.array(kept_list, dtype=np.int64)

        conflicts: List[str] = []
        ignored: List[str] = []
        dup_clusters.sort(key=lambda group: group[0])
        for members_idx in dup_clusters:
            members = [points[i] for i in members_idx]
            keep = members[0]
            zs = [pt.z for pt in members]
            same_z = (max(zs) - min(zs)) <= ELEVATION_TOLERANCE
            if check_design:
                dzs = [pt.design_z for pt in members]
                same_design = (max(dzs) - min(dzs)) <= ELEVATION_TOLERANCE
            else:
                same_design = True
            if same_z and same_design:
                ignored.extend(str(pt.id) for pt in members[1:])
            else:
                if same_z and not same_design:
                    detail = "、".join(f"{pt.id}(高程 {pt.z:.3f}，设计 {pt.design_z:.3f})" for pt in members)
                else:
                    detail = "、".join(f"{pt.id}(高程 {pt.z:.3f})" for pt in members)
                conflicts.append(detail + f" 位于 ({keep.x:.3f}, {keep.y:.3f})")
        if conflicts:
            listed = "\n".join(conflicts[:MAX_LISTED])
            more = f"\n……共 {len(conflicts)} 组" if len(conflicts) > MAX_LISTED else ""
            raise ValueError(
                f"以下{label}测点平面坐标相同但高程不同，无法确定该用哪个，"
                f"请在数据表中删除或修正后再计算：\n{listed}{more}"
            )
        if ignored:
            self.warnings.append(f"有 {len(ignored)} 个{label}测点与其他点完全重复，已忽略：{format_id_list(ignored)}")
        return kept

    def _delaunay(self, local_unique: np.ndarray, points: Sequence[SurveyPoint], unique: np.ndarray,
                  label: str = "") -> Delaunay:
        try:
            delaunay = Delaunay(local_unique)
        except QhullError as exc:
            raise ValueError(
                f"无法构建{label}三角网：测量点共线、重复或分布不足以构成三角形，请检查坐标"
            ) from exc
        if len(delaunay.coplanar):
            dropped = [str(points[unique[i]].id) for i in delaunay.coplanar[:, 0]]
            self.warnings.append(
                f"有 {len(dropped)} 个{label}测点与相邻点距离过近，未参与构网：{format_id_list(dropped)}"
            )
        return delaunay

    @staticmethod
    def _surface(local: np.ndarray, simplices: np.ndarray, vertex_points: Sequence[SurveyPoint],
                 design: bool) -> Tuple[TinSurface, List[SurveyPoint]]:
        """只保留参与构网的顶点（去掉重复点、未参与构网的点），供插值与求覆盖范围。"""
        used, compact = np.unique(simplices, return_inverse=True)
        vertices = [vertex_points[i] for i in used.tolist()]
        values = {"z": np.array([p.z for p in vertices], dtype=float)}
        if design:
            values["design_z"] = np.array([p.design_z for p in vertices], dtype=float)
        return TinSurface(local[used], compact.reshape(-1, 3), values), vertices

    def _design_at(self, local_xy: np.ndarray, points: Sequence[SurveyPoint], local: np.ndarray,
                   unique: np.ndarray) -> np.ndarray:
        """特征线上新增顶点的设计高程：统一高程、斜面按设计面取值；分区或逐点设计高程按测点三角网插值。"""
        local_xy = np.asarray(local_xy, dtype=float).reshape(-1, 2)
        if not len(local_xy):
            return np.empty(0, dtype=float)
        per_point = bool(self.design_overrides) or any(points[i].has_design_z for i in unique.tolist())
        if not per_point:
            if self.design_plane is not None:
                ox, oy = self._origin
                plane = self.design_plane
                # 先算原点与基准点之差再叠加局部坐标，避免 CGCS2000 大坐标中间加法舍入
                dx = local_xy[:, 0] + (ox - plane.x0)
                dy = local_xy[:, 1] + (oy - plane.y0)
                return np.asarray(
                    plane.h0 + plane.slope_x / 100.0 * dx + plane.slope_y / 100.0 * dy,
                    dtype=float,
                )
            return np.full(len(local_xy), float(self.design_elevation))
        design_vals = np.array([points[i].design_z for i in unique.tolist()], dtype=float)
        base_local = local[unique]
        simplices = np.empty((0, 3), dtype=np.int64)
        if len(unique) >= 3:
            try:
                simplices = Delaunay(base_local).simplices
            except QhullError:
                simplices = np.empty((0, 3), dtype=np.int64)
        surface = TinSurface(base_local, simplices, {"design_z": design_vals})
        return surface.extrapolate(local_xy, "design_z")

    def _period_tin(self, points: List[SurveyPoint], local: np.ndarray, unique: np.ndarray,
                    lines: Sequence[Breakline], label: str, design: bool,
                    id_prefix: str = "") -> Tuple[List[SurveyPoint], np.ndarray, np.ndarray]:
        """构建一期测量的三角网，有特征线时按约束构网。

        返回 (特征线上新增的顶点, 其局部坐标, 三角形)。三角形的顶点序号小于 len(points) 时指向 points，
        否则指向新增顶点（序号 − len(points)）。
        """
        if not lines:
            return [], np.zeros((0, 2)), unique[self._delaunay(local[unique], points, unique, label).simplices]

        tree = cKDTree(local[unique])
        # 构网用的点：unique 测点在前，特征线新增顶点在后
        node_xy: List[Tuple[float, float]] = [tuple(row) for row in local[unique].tolist()]
        node_z: List[float] = [points[i].z for i in unique.tolist()]
        node_names: List[str] = []
        virtual_cells: Dict[Tuple[int, int], List[int]] = {}
        segments: List[Tuple[int, int]] = []
        segment_line: List[int] = []
        ox, oy = self._origin
        prefix = f"{label}" if label else ""
        tol = DUPLICATE_TOLERANCE
        tol_sq = tol * tol

        for line_index, line in enumerate(lines):
            name = line.label(line_index)
            chain: List[int] = []
            for vertex_index, (x, y, z) in enumerate(line.vertices):
                if not (math.isfinite(x) and math.isfinite(y) and (z is None or math.isfinite(z))):
                    raise ValueError(f"{prefix}{name}的第 {vertex_index + 1} 个顶点坐标或高程不是数字")
                xy = (x - ox, y - oy)
                distance, nearest = tree.query(xy)
                if distance <= tol:
                    node = int(nearest)
                    if z is not None and abs(z - node_z[node]) > ELEVATION_TOLERANCE:
                        raise ValueError(
                            f"{prefix}{name}的第 {vertex_index + 1} 个顶点与测点 {points[unique[node]].id} 位置相同，"
                            f"但高程不同（{z:.3f} 与 {node_z[node]:.3f}），请核对"
                        )
                elif z is None:
                    raise ValueError(
                        f"{prefix}{name}的第 {vertex_index + 1} 个顶点 ({x:.3f}, {y:.3f}) 不在任何测点上，也没有高程。"
                        "不带高程的特征线，顶点必须落在测点上"
                    )
                else:
                    sx, sy = xy[0] / tol, xy[1] / tol
                    if not (math.isfinite(sx) and math.isfinite(sy)):
                        raise ValueError(f"{prefix}{name}的第 {vertex_index + 1} 个顶点坐标超出可计算范围")
                    cx = math.floor(sx)
                    cy = math.floor(sy)
                    node = -1
                    best_d2 = tol_sq * (1.0 + 1e-12)
                    for dcx in (-1, 0, 1):
                        for dcy in (-1, 0, 1):
                            for cand in virtual_cells.get((cx + dcx, cy + dcy), ()):
                                vx, vy = node_xy[cand]
                                ddx = xy[0] - vx
                                ddy = xy[1] - vy
                                d2 = ddx * ddx + ddy * ddy
                                if d2 <= tol_sq and (node < 0 or d2 < best_d2):
                                    best_d2 = d2
                                    node = cand
                    if node < 0:
                        node = len(node_xy)
                        virtual_cells.setdefault((cx, cy), []).append(node)
                        node_xy.append(xy)
                        node_z.append(z)
                        node_names.append(f"{id_prefix}{BREAKLINE_ID_PREFIX}{line_index + 1}-{vertex_index + 1}")
                    elif abs(node_z[node] - z) > ELEVATION_TOLERANCE:
                        raise ValueError(
                            f"{prefix}特征线在 ({x:.3f}, {y:.3f}) 处有两个高程不同的顶点（{node_z[node]:.3f} 与 {z:.3f}），请核对"
                        )
                if not chain or chain[-1] != node:
                    chain.append(node)
            for a, b in zip(chain, chain[1:]):
                segments.append((a, b))
                segment_line.append(line_index)

        try:
            cdt = constrained_delaunay(np.array(node_xy, dtype=float), segments, tol=DUPLICATE_TOLERANCE)
        except ValueError as exc:
            raise ValueError(f"无法按特征线构建{label}三角网：{exc}") from exc
        if len(cdt.coplanar):
            dropped = [str(points[unique[i]].id) for i in cdt.coplanar.tolist() if i < len(unique)]
            if dropped:
                self.warnings.append(
                    f"有 {len(dropped)} 个{label}测点与相邻点距离过近，未参与构网：{format_id_list(dropped)}"
                )

        # 特征线相交处的新增顶点：高程沿各自所在的特征线线性插值
        z_all = node_z + [0.0] * len(cdt.added)
        names = node_names + [""] * len(cdt.added)
        crossing = 0
        for vertex in cdt.added:
            estimates = []
            for segment, t in vertex.parents:
                a, b = segments[segment]
                estimates.append(z_all[a] + (z_all[b] - z_all[a]) * t)
            if not estimates:
                continue
            z_all[vertex.index] = sum(estimates) / len(estimates)
            crossing += 1
            names[vertex.index - len(unique)] = f"{id_prefix}{BREAKLINE_ID_PREFIX}交点{crossing}"
            spread = max(estimates) - min(estimates)
            if spread > BREAKLINE_CROSS_WARN:
                owners = sorted({segment_line[segment] for segment, _ in vertex.parents})
                listed = "、".join(lines[k].label(k) for k in owners)
                x, y = cdt.points[vertex.index]
                self.warnings.append(
                    f"{prefix}{listed}在 ({x + ox:.3f}, {y + oy:.3f}) 处相交，各线在交点的插值高程相差 {spread:.3f} m，"
                    "已取平均值。如果这几条线不应相交，请检查特征线"
                )

        extra_local = cdt.points[len(unique):]
        extra = [
            SurveyPoint(id=names[i], x=float(x + ox), y=float(y + oy), z=float(z_all[len(unique) + i]))
            for i, (x, y) in enumerate(extra_local.tolist())
        ]
        if design and extra:
            designs = self._design_at(extra_local, points, local, unique)
            for point, value in zip(extra, designs.tolist()):
                point.design_z = float(value)
                point.delta_z = point.z - point.design_z
        # 构网序号 → 返回约定的序号
        mapping = np.concatenate([unique, len(points) + np.arange(len(extra))]).astype(np.int64)
        return extra, extra_local, mapping[cdt.simplices]

    def _prepare_boundary(self) -> Optional[np.ndarray]:
        if not self.boundary_polygon:
            return None
        ring = normalize_ring(self.boundary_polygon)
        if len(ring) < 3:
            raise ValueError("计算边界无效：至少需要 3 个不重复的顶点")
        if not np.all(np.isfinite(ring)):
            raise ValueError("计算边界含有非数字坐标")
        local = ring - np.asarray(self._origin, dtype=float)
        if ring_self_intersects(local):
            raise ValueError("计算边界的边线相互交叉，请在边界页修正后再计算")
        if abs(signed_area(local)) <= 0.0:
            raise ValueError("计算边界无效：顶点共线，围不成面积")
        return local

    def _prepare_holes(self, outer: Optional[np.ndarray]) -> List[np.ndarray]:
        """挖空区转为局部坐标的逆时针多边形，并检查是否有效。"""
        rings: List[np.ndarray] = []
        interiors: List[Optional[XY]] = []
        origin_arr = np.asarray(self._origin, dtype=float)
        for index, hole in enumerate(self.holes, 1):
            ring = normalize_ring(hole)
            if not self._validate_holes:
                if len(ring) >= 3 and np.all(np.isfinite(ring)):
                    local = ring - origin_arr
                    if abs(signed_area(local)) > 0.0:
                        rings.append(local)
                continue
            name = f"第 {index} 个挖空区"
            if len(ring) < 3:
                raise ValueError(f"{name}无效：至少需要 3 个不重复的顶点")
            if not np.all(np.isfinite(ring)):
                raise ValueError(f"{name}含有非数字坐标")
            local = ring - origin_arr
            if ring_self_intersects(local):
                raise ValueError(f"{name}的边线相互交叉，请修正")
            if abs(signed_area(local)) <= 0.0:
                raise ValueError(f"{name}无效：顶点共线，围不成面积")
            if outer is not None and not ring_inside_ring(local, outer):
                raise ValueError(f"{name}超出了计算边界，挖空区必须完整位于计算边界之内")
            local_interior = _strict_interior_point(local)
            for other_index, (other, other_interior) in enumerate(zip(rings, interiors), 1):
                overlaps = rings_overlap(local, other)
                if not overlaps and local_interior is not None:
                    overlaps = bool(points_in_ring(np.array([local_interior], dtype=float), other)[0])
                if not overlaps and other_interior is not None:
                    overlaps = bool(points_in_ring(np.array([other_interior], dtype=float), local)[0])
                if overlaps:
                    raise ValueError(f"第 {other_index} 个和{name}相互重叠，请合并成一个")
            rings.append(local)
            interiors.append(local_interior)
        return rings

    @staticmethod
    def _long_edges(tri_xy: np.ndarray, limit: Optional[float]) -> np.ndarray:
        """任一边长大于 limit 的三角形。"""
        if not limit or not len(tri_xy):
            return np.zeros(len(tri_xy), dtype=bool)
        limit_f = float(limit)
        limit_sq = limit_f * limit_f
        p0, p1, p2 = tri_xy[:, 0], tri_xy[:, 1], tri_xy[:, 2]
        e0 = p1 - p0
        e1 = p2 - p1
        e2 = p0 - p2
        if not math.isfinite(limit_sq):
            return (
                (np.hypot(e0[:, 0], e0[:, 1]) > limit_f)
                | (np.hypot(e1[:, 0], e1[:, 1]) > limit_f)
                | (np.hypot(e2[:, 0], e2[:, 1]) > limit_f)
            )
        d0 = e0[:, 0] * e0[:, 0] + e0[:, 1] * e0[:, 1]
        d1 = e1[:, 0] * e1[:, 0] + e1[:, 1] * e1[:, 1]
        d2 = e2[:, 0] * e2[:, 0] + e2[:, 1] * e2[:, 1]
        return (d0 > limit_sq) | (d1 > limit_sq) | (d2 > limit_sq)

    def _trim(self, local: np.ndarray, simplices: np.ndarray) -> np.ndarray:
        """剔除长边三角形，并记下被剔除的部分。"""
        long = self._long_edges(local[simplices], self.max_edge_length)
        if long.any():
            self.trimmed_triangles += [self._to_global(tri) for tri in local[simplices[long]]]
        return simplices[~long]

    @parallel.gc_paused()
    def build_tin(self) -> List[Triangle]:
        """构建三角网，并按计算边界把三角形分为 边界内 / 跨边界 / 边界外。

        两期对比时，三角网是前期、后期两个 TIN 的叠加，每个三角形内两期地面都是线性的。
        """
        if len(self.points) < 3:
            raise ValueError("至少需要 3 个测量点才能构建三角网")
        self.warnings = []
        self.trimmed_triangles = []
        self._check_finite(self.points)
        if self.compare_points:
            vertex_points, local, simplices = self._triangulate_compare()
        else:
            vertex_points, local, simplices = self._triangulate_design()
            simplices = self._trim(local, simplices)
        if self.trimmed_triangles:
            self.warnings.append(
                f"三角网清理：剔除了 {len(self.trimmed_triangles)} 个边长超过 {self.max_edge_length:g} m 的三角形，"
                "这些区域不计方量"
            )
        if not len(simplices):
            if self.trimmed_triangles:
                raise ValueError("剔除长边三角形后没有剩余三角形，请加大最大边长")
            raise ValueError("无法构建有效三角网：没有非退化三角形，请检查测点坐标")
        return self._classify(vertex_points, local, simplices)

    @parallel.gc_paused()
    def build_from_mesh(self, vertex_points: List[SurveyPoint], simplices: np.ndarray) -> List[Triangle]:
        """用给定的三角剖分（如方格网）代替 Delaunay，其余计算完全相同。"""
        self.warnings = []
        self.trimmed_triangles = []
        self._check_finite(vertex_points)
        coords = np.array([[p.x, p.y] for p in vertex_points], dtype=float).reshape(-1, 2)
        origin = coords.min(axis=0) if len(coords) else np.zeros(2, dtype=float)
        self._origin = (float(origin[0]), float(origin[1]))
        self._tin_a = self._tin_b = None
        self.breakline_points = []
        return self._classify(vertex_points, coords - origin, np.asarray(simplices, dtype=np.int64).reshape(-1, 3))

    def _triangulate_design(self):
        coords = np.array([[p.x, p.y] for p in self.points], dtype=float)
        unique = self._unique_point_indices(self.points, coords)
        # 以左下角为局部原点，避免大地坐标（百万米量级）带来的舍入误差
        origin = coords[unique].min(axis=0)
        self._origin = (float(origin[0]), float(origin[1]))
        local = coords - origin
        self.breakline_points = []
        extra, extra_local, simplices = self._period_tin(self.points, local, unique, self.breaklines, "", design=True)
        self.breakline_points = extra
        vertex_points = self.points + extra
        local_all = np.vstack([local, extra_local]) if extra else local
        self._tin_a = self._surface(local_all, simplices, vertex_points, design=True)
        self._tin_b = None
        self._overlap_ratio = None
        return vertex_points, local_all, simplices

    def _triangulate_compare(self):
        """前期、后期各自构网后叠加；叠加后的顶点 z 为前期高程，design_z 为后期高程。"""
        before, after = self.points, self.compare_points
        first, second = self._period_labels()
        if len(after) < 3:
            raise ValueError(f"{second}三角网至少需要 3 个点")
        self._check_finite(after, second)
        coords_a = np.array([[p.x, p.y] for p in before], dtype=float)
        coords_b = np.array([[p.x, p.y] for p in after], dtype=float)
        # 两期对比/设计三角网模式只使用两期实测/设计点本身的 z，不受旧 design_z 残留干扰
        unique_a = self._unique_point_indices(before, coords_a, first, check_design=False)
        unique_b = self._unique_point_indices(after, coords_b, second, check_design=False)
        origin = np.minimum(coords_a[unique_a].min(axis=0), coords_b[unique_b].min(axis=0))
        self._origin = (float(origin[0]), float(origin[1]))
        local_a = coords_a - origin
        local_b = coords_b - origin
        extra_a, extra_local_a, simp_a = self._period_tin(before, local_a, unique_a, self.breaklines, first, design=False)
        extra_b, extra_local_b, simp_b = self._period_tin(
            after, local_b, unique_b, self.compare_breaklines, second, design=False, id_prefix=self._compare_prefix())
        self.breakline_points = extra_a + extra_b
        before_all, after_all = before + extra_a, after + extra_b
        local_a_all = np.vstack([local_a, extra_local_a]) if extra_a else local_a
        local_b_all = np.vstack([local_b, extra_local_b]) if extra_b else local_b
        self._tin_a = self._surface(local_a_all, simp_a, before_all, design=False)
        self._tin_b = self._surface(local_b_all, simp_b, after_all, design=False)

        tri_a = local_a_all[simp_a]
        tri_b = local_b_all[simp_b]
        long_a = self._long_edges(tri_a, self.max_edge_length)
        long_b = self._long_edges(tri_b, self.max_edge_length)
        if long_a.any() or long_b.any():
            self.trimmed_triangles += [self._to_global(tri) for tri in np.concatenate([tri_a[long_a], tri_b[long_b]])]
            if not (~long_a).any() or not (~long_b).any():
                raise ValueError("剔除长边三角形后没有剩余三角形，请加大最大边长")
            tri_a_active = tri_a[~long_a]
            simp_a_active = simp_a[~long_a]
            tri_b_active = tri_b[~long_b]
            simp_b_active = simp_b[~long_b]
        else:
            tri_a_active, simp_a_active = tri_a, simp_a
            tri_b_active, simp_b_active = tri_b, simp_b

        all_xy = np.vstack([local_a_all, local_b_all])
        extent = float(np.ptp(all_xy, axis=0).max()) if len(all_xy) else 1.0
        extent = extent or 1.0
        area_tol = (extent * 1e-9) * extent * 1e-3
        cells = overlay_triangulations(tri_a_active, tri_b_active, area_tol)
        if not cells.count:
            raise ValueError(
                f"{first}和{second}的范围没有重叠，无法对比。请检查坐标是否同一坐标系、X/Y 方向是否一致。"
            )
        planes_a = _triangle_local_planes(tri_a_active, np.array([p.z for p in before_all], dtype=float)[simp_a_active])
        planes_b = _triangle_local_planes(tri_b_active, np.array([p.z for p in after_all], dtype=float)[simp_b_active])

        # 所有交集多边形的顶点按坐标去重（批量处理，避免逐点 Python 调用）
        sizes = cells.sizes
        flat = cells.points
        cell_of = np.repeat(np.arange(cells.count), sizes)
        key_tol = extent * 1e-9
        keys = np.round(flat / key_tol).astype(np.int64)
        _, first_idx, inverse = np.unique(keys, axis=0, return_index=True, return_inverse=True)
        inverse = inverse.ravel()
        vertex_xy = flat[first_idx]
        # 每个顶点的两期高程以所属三角形首顶点为局部锚点线性求值，消除大偏移相消误差
        owner = cell_of[first_idx]
        pa = planes_a[cells.tri_a[owner]]
        pb = planes_b[cells.tri_b[owner]]
        z_before = pa[:, 2] + pa[:, 3] * (vertex_xy[:, 0] - pa[:, 0]) + pa[:, 4] * (vertex_xy[:, 1] - pa[:, 1])
        z_after = pb[:, 2] + pb[:, 3] * (vertex_xy[:, 0] - pb[:, 0]) + pb[:, 4] * (vertex_xy[:, 1] - pb[:, 1])

        simplices_array = _fan_triangles(inverse, sizes)
        areas = np.abs(_signed_areas(vertex_xy[simplices_array])) if len(simplices_array) else np.zeros(0)
        valid_area = areas > area_tol
        simplices_array = simplices_array[valid_area]
        if not len(simplices_array):
            raise ValueError(
                f"{first}和{second}的范围没有重叠，无法对比。请检查坐标是否同一坐标系、X/Y 方向是否一致。"
            )

        # 与原测点重合的顶点沿用原点号，便于在明细中核对；其余为两期三角网边线的交点
        names: Dict[Tuple[int, int], str] = {}
        for index, row in zip(unique_b, np.round(local_b[unique_b] / key_tol).astype(np.int64).tolist()):
            names[tuple(row)] = f"{self._compare_prefix()}{after[index].id}"
        for index, row in zip(unique_a, np.round(local_a[unique_a] / key_tol).astype(np.int64).tolist()):
            names[tuple(row)] = str(before[index].id)
        # 特征线新增顶点：用 setdefault 避免覆盖原测点号，先写前期再写后期保证前期优先
        for extra, extra_local in ((extra_a, extra_local_a), (extra_b, extra_local_b)):
            for point, row in zip(extra, np.round(np.asarray(extra_local).reshape(-1, 2) / key_tol).astype(np.int64).tolist()):
                names.setdefault(tuple(row), str(point.id))
        ox, oy = self._origin
        crossing = 0
        vertex_points: List[SurveyPoint] = []
        for (x, y), row, zb, za in zip(vertex_xy.tolist(), keys[first_idx].tolist(), z_after.tolist(), z_before.tolist()):
            name = names.get(tuple(row))
            if name is None:
                crossing += 1
                name = f"{CROSSING_ID_PREFIX}{crossing}"
            vertex_points.append(SurveyPoint(
                id=name, x=x + ox, y=y + oy, z=za, design_z=zb, delta_z=za - zb, has_design_z=True,
            ))

        hull_a = float(np.abs(_signed_areas(tri_a_active)).sum())
        self._overlap_ratio = float(areas[valid_area].sum()) / hull_a if hull_a > 0 else None
        return vertex_points, vertex_xy, simplices_array

    def _compare_prefix(self) -> str:
        return DESIGN_TIN_ID_PREFIX if self.compare_kind == COMPARE_DESIGN else COMPARE_ID_PREFIX

    def _classify(self, vertex_points: List[SurveyPoint], local: np.ndarray, simplices: np.ndarray) -> List[Triangle]:
        self._regions = {}
        self._hole_regions = {}
        self._tri_hole_indices = {}
        tri_xy = local[simplices]
        used = local[np.unique(simplices)] if len(simplices) else local
        extent = float(np.ptp(used, axis=0).max()) if len(used) else 1.0
        extent = extent or 1.0
        self._eps = extent * 1e-9

        self._ring = self._prepare_boundary()
        self._boundary_area = abs(signed_area(self._ring)) if self._ring is not None else 0.0
        self._hole_rings = self._prepare_holes(self._ring)
        self._hole_area = sum(abs(signed_area(ring)) for ring in self._hole_rings)
        if self._ring is not None:
            self._boundary_area = max(0.0, self._boundary_area - self._hole_area)
        outside = np.zeros(len(simplices), dtype=bool)
        area_tol = self._eps * extent * 1e-3

        tri_bboxes: Optional[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = None
        if len(simplices) and (self._ring is not None or self._hole_rings):
            tri_bboxes = (
                tri_xy[:, :, 0].min(axis=1),
                tri_xy[:, :, 0].max(axis=1),
                tri_xy[:, :, 1].min(axis=1),
                tri_xy[:, :, 1].max(axis=1),
            )

        if self._ring is not None and len(simplices):
            assert tri_bboxes is not None
            tri_xmin, tri_xmax, tri_ymin, tri_ymax = tri_bboxes
            rxmin = float(self._ring[:, 0].min()) - self._eps
            rxmax = float(self._ring[:, 0].max()) + self._eps
            rymin = float(self._ring[:, 1].min()) - self._eps
            rymax = float(self._ring[:, 1].max()) + self._eps
            in_bbox = (tri_xmax >= rxmin) & (tri_xmin <= rxmax) & (tri_ymax >= rymin) & (tri_ymin <= rymax)
            outside[~in_bbox] = True
            if in_bbox.all():
                cand = np.arange(len(simplices), dtype=np.int64)
                sub_xy = tri_xy
            elif in_bbox.any():
                cand = np.nonzero(in_bbox)[0]
                sub_xy = tri_xy[cand]
            else:
                cand = np.empty(0, dtype=np.int64)
                sub_xy = tri_xy[:0]

            if len(cand):
                touching = triangles_touching_ring(sub_xy, self._ring, self._eps)
                clear_local = np.nonzero(~touching)[0]
                if len(clear_local):
                    outside[cand[clear_local]] = ~points_in_ring(sub_xy[clear_local].mean(axis=1), self._ring)
                touch_local = np.nonzero(touching)[0]
                if len(touch_local):
                    indices = cand[touch_local]
                    if parallel.use_processes(len(indices), parallel.MIN_PARALLEL_CLIPS):
                        tasks = [(self._ring, sub_xy[touch_local[rows.start:rows.stop]], area_tol)
                                 for rows in parallel.process_chunks(len(indices))]
                        clips = [item for part in parallel.process_map(_clip_task, tasks) for item in part]
                    else:
                        clips = _clip_task((self._ring, sub_xy[touch_local], area_tol))
                    for index, (is_outside, region) in zip(indices.tolist(), clips):
                        if is_outside:
                            outside[index] = True
                        elif region is not None:
                            self._regions[index] = region
        self._classify_holes(tri_xy, outside, area_tol, tri_bboxes)

        # 水平投影面积直接用局部坐标 tri_xy 批量计算，避免大地坐标大数相减舍入与重复拷贝
        areas = np.abs(_signed_areas(tri_xy)).tolist() if len(simplices) else []

        self.triangles = []
        regions, hole_regions = self._regions, self._hole_regions
        for i, ((v0, v1, v2), is_outside, area) in enumerate(zip(simplices.tolist(), outside.tolist(), areas)):
            self.triangles.append(Triangle(
                id=i,
                vertex_ids=(v0, v1, v2),
                vertex_points=(vertex_points[v0], vertex_points[v1], vertex_points[v2]),
                area=area,
                is_boundary=is_outside,
                is_clipped=i in regions or i in hole_regions,
            ))
        return self.triangles

    def _classify_holes(
        self,
        tri_xy: np.ndarray,
        outside: np.ndarray,
        area_tol: float,
        tri_bboxes: Optional[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = None,
    ):
        """记下每个三角形落在挖空区内的部分；整个落在挖空区内的三角形视为边界外。"""
        self._hole_regions = {}
        self._tri_hole_indices = {}
        if not self._hole_rings or not len(tri_xy):
            return
        if tri_bboxes is None:
            tri_xmin = tri_xy[:, :, 0].min(axis=1)
            tri_xmax = tri_xy[:, :, 0].max(axis=1)
            tri_ymin = tri_xy[:, :, 1].min(axis=1)
            tri_ymax = tri_xy[:, :, 1].max(axis=1)
        else:
            tri_xmin, tri_xmax, tri_ymin, tri_ymax = tri_bboxes

        for hole_idx, ring in enumerate(self._hole_rings):
            hxmin = float(ring[:, 0].min()) - self._eps
            hxmax = float(ring[:, 0].max()) + self._eps
            hymin = float(ring[:, 1].min()) - self._eps
            hymax = float(ring[:, 1].max()) + self._eps
            cand = np.nonzero(
                ~outside & (tri_xmax >= hxmin) & (tri_xmin <= hxmax) & (tri_ymax >= hymin) & (tri_ymin <= hymax)
            )[0]
            if not len(cand):
                continue
            sub_xy = tri_xy[cand]
            touching = triangles_touching_ring(sub_xy, ring, self._eps)
            clear_local = np.nonzero(~touching)[0]
            if len(clear_local):
                in_hole = points_in_ring(sub_xy[clear_local].mean(axis=1), ring)
                if in_hole.any():
                    outside[cand[clear_local[in_hole]]] = True
            touch_local = np.nonzero(touching)[0]
            if not len(touch_local):
                continue
            touch_idx = cand[touch_local]
            if parallel.use_processes(len(touch_idx), parallel.MIN_PARALLEL_CLIPS):
                tasks = [(ring, sub_xy[touch_local[rows.start:rows.stop]], area_tol)
                         for rows in parallel.process_chunks(len(touch_idx))]
                pieces_list = [item for part in parallel.process_map(_hole_clip_task, tasks) for item in part]
            else:
                pieces_list = _hole_clip_task((ring, sub_xy[touch_local], area_tol))
            for index, piece in zip(touch_idx.tolist(), pieces_list):
                if piece is None:
                    continue
                region = self._regions.get(index)
                region_area = abs(signed_area(region if region is not None else tri_xy[index]))
                pieces = self._hole_regions.setdefault(index, [])
                pieces.append(piece)
                self._tri_hole_indices.setdefault(index, []).append(hole_idx)
                if region_area - sum(abs(signed_area(p)) for p in pieces) <= area_tol + region_area * 1e-9:
                    outside[index] = True
        for index in [i for i in self._hole_regions if outside[i]]:
            del self._hole_regions[index]
            self._tri_hole_indices.pop(index, None)
            self._regions.pop(index, None)

    def _triangle_area(self, points: Tuple[SurveyPoint, SurveyPoint, SurveyPoint]) -> float:
        """计算三角形的水平投影面积。"""
        p0, p1, p2 = points
        return abs(((p1.x - p0.x) * (p2.y - p0.y) - (p2.x - p0.x) * (p1.y - p0.y)) / 2)

    # ------------------------------------------------------------------
    # 方量
    # ------------------------------------------------------------------

    def _to_global(self, polygon) -> List[XY]:
        ox, oy = self._origin
        return [(float(x) + ox, float(y) + oy) for x, y in polygon]

    def _triangle_results(self, triangles: List[Triangle]) -> list:
        """每个三角形的计算结果，顺序与 triangles 相同。

        未被边界或挖空区裁剪的三角形（含全挖、全填及跨零混合三角形）全部用 numpy 向量化批量精确计算：
        - 单一挖/填三角形返回 7 项标量；
        - 跨零未裁剪三角形按孤立顶点与对侧四边形解析剖分，无除零/大数相消风险，返回 11 项完整元组；
        - 被边界或挖空区裁剪的三角形逐个裁剪积分，量大时分块交给进程池，串行与并行逐位一致。
        """
        n = len(triangles)
        if not n:
            return []
        points = {id(p): p for tri in triangles for p in tri.vertex_points}
        slot = {key: i for i, key in enumerate(points)}
        vertices = np.array([slot[id(p)] for tri in triangles for p in tri.vertex_points], dtype=np.int64).reshape(-1, 3)
        pt_list = list(points.values())
        xy = np.array([(p.x, p.y) for p in pt_list], dtype=float).reshape(-1, 2)[vertices]
        dz = np.array([p.delta_z for p in pt_list], dtype=float)[vertices]
        if not np.all(np.isfinite(dz)):
            raise ValueError("测点高差存在非数字（NaN/Inf），请检查实测高程与设计面设置")

        clipped = np.fromiter((tri.is_clipped for tri in triangles), dtype=bool, count=n)
        pos = dz > 0.0
        neg = dz < 0.0
        mixed = pos.any(axis=1) & neg.any(axis=1)
        simple = ~clipped & ~mixed
        unclipped_mixed = ~clipped & mixed

        # 使用相对边向量叉积计算面积，避免 CGCS2000 7 位大坐标相消误差
        x0, y0 = xy[:, 0, 0], xy[:, 0, 1]
        x1, y1 = xy[:, 1, 0], xy[:, 1, 1]
        x2, y2 = xy[:, 2, 0], xy[:, 2, 1]
        area = np.abs(((x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)) * 0.5)

        results: list = [None] * n

        if simple.all():
            volume = area * (dz[:, 0] + dz[:, 1] + dz[:, 2]) / 3.0
            cut, fill = volume > 0.0, volume < 0.0
            average = np.divide(volume, area, out=np.zeros_like(volume), where=area != 0.0)
            return np.column_stack([
                area, volume, np.where(cut, volume, 0.0), np.where(fill, -volume, 0.0),
                np.where(cut, area, 0.0), np.where(fill, area, 0.0), average,
            ]).tolist()

        if simple.any():
            simple_idx = np.nonzero(simple)[0]
            s_area = area[simple_idx]
            s_dz = dz[simple_idx]
            s_vol = s_area * (s_dz[:, 0] + s_dz[:, 1] + s_dz[:, 2]) / 3.0
            s_cut, s_fill = s_vol > 0.0, s_vol < 0.0
            s_avg = np.divide(s_vol, s_area, out=np.zeros_like(s_vol), where=s_area != 0.0)
            s_rows = np.column_stack([
                s_area, s_vol, np.where(s_cut, s_vol, 0.0), np.where(s_fill, -s_vol, 0.0),
                np.where(s_cut, s_area, 0.0), np.where(s_fill, s_area, 0.0), s_avg,
            ]).tolist()
            for i, row in zip(simple_idx.tolist(), s_rows):
                results[i] = row

        if unclipped_mixed.any():
            mixed_idx = np.nonzero(unclipped_mixed)[0]
            m_xy = xy[mixed_idx]
            m_dz = dz[mixed_idx]
            m_area = area[mixed_idx]
            m_pos = pos[mixed_idx]
            m_neg = neg[mixed_idx]
            # 跨零三角形三顶点正负个数仅可能为 (1+,2-)、(1+,1-,1零)、(2+,1-)：
            # n_pos == 1 时孤立顶点为正（挖方侧），n_pos == 2 时孤立顶点为负（填方侧）。
            solo_is_cut = m_pos.sum(axis=1) == 1
            solo_idx = np.where(solo_is_cut, np.argmax(m_pos, axis=1), np.argmax(m_neg, axis=1))
            a_idx = (solo_idx + 1) % 3
            b_idx = (solo_idx + 2) % 3
            rows = np.arange(len(mixed_idx))

            p_solo = m_xy[rows, solo_idx]
            p_a = m_xy[rows, a_idx]
            p_b = m_xy[rows, b_idx]
            h_solo = m_dz[rows, solo_idx]
            h_a = m_dz[rows, a_idx]
            h_b = m_dz[rows, b_idx]

            denom_a = h_solo - h_a
            denom_b = h_solo - h_b
            valid_a = (denom_a != 0.0) & np.isfinite(denom_a)
            valid_b = (denom_b != 0.0) & np.isfinite(denom_b)
            t_a = np.clip(np.divide(h_solo, denom_a, out=np.zeros_like(h_solo), where=valid_a), 0.0, 1.0)
            s_a = np.clip(np.divide(-h_a, denom_a, out=np.ones_like(h_solo), where=valid_a), 0.0, 1.0)
            t_b = np.clip(np.divide(h_solo, denom_b, out=np.zeros_like(h_solo), where=valid_b), 0.0, 1.0)
            s_b = np.clip(np.divide(-h_b, denom_b, out=np.ones_like(h_solo), where=valid_b), 0.0, 1.0)

            # 全部为正项求和，杜绝大数相消（含某顶点恰为 0 的情形，此时 t=1、s=0）
            solo_area = m_area * (t_a * t_b)
            solo_vol = solo_area * (np.abs(h_solo) / 3.0)
            quad_area = m_area * (s_a + t_a * s_b)
            quad_vol = m_area * (s_a * (np.abs(h_a) + np.abs(h_b)) + t_a * s_b * np.abs(h_b)) / 3.0

            cut_area = np.where(solo_is_cut, solo_area, quad_area)
            fill_area = np.where(solo_is_cut, quad_area, solo_area)
            cut_vol = np.where(solo_is_cut, solo_vol, quad_vol)
            fill_vol = np.where(solo_is_cut, quad_vol, solo_vol)
            net_vol = cut_vol - fill_vol
            tot_area = cut_area + fill_area
            avg_dz = np.divide(net_vol, tot_area, out=np.zeros_like(net_vol), where=tot_area != 0.0)

            ha_is_zero = h_a == 0.0
            hb_is_zero = h_b == 0.0
            q_a = np.where(ha_is_zero[:, None], p_a, p_solo + t_a[:, None] * (p_a - p_solo))
            q_b = np.where(hb_is_zero[:, None], p_b, p_solo + t_b[:, None] * (p_b - p_solo))

            m_scalars = np.column_stack([
                tot_area, net_vol, cut_vol, fill_vol, cut_area, fill_area, avg_dz,
            ]).tolist()
            for idx, row, ps, pa, pb, qa, qb, za, zb, is_solo_cut in zip(
                mixed_idx.tolist(),
                m_scalars,
                p_solo.tolist(),
                p_a.tolist(),
                p_b.tolist(),
                q_a.tolist(),
                q_b.tolist(),
                ha_is_zero.tolist(),
                hb_is_zero.tolist(),
                solo_is_cut.tolist(),
            ):
                ps_t = (ps[0], ps[1])
                pa_t = (pa[0], pa[1])
                pb_t = (pb[0], pb[1])
                qa_t = (qa[0], qa[1])
                qb_t = (qb[0], qb[1])
                solo_poly = [ps_t, qa_t, qb_t]
                if za:
                    quad_poly = [pa_t, pb_t, qb_t]
                elif zb:
                    quad_poly = [qa_t, pa_t, pb_t]
                else:
                    quad_poly = [qa_t, pa_t, pb_t, qb_t]
                cut_poly, fill_poly = (solo_poly, quad_poly) if is_solo_cut else (quad_poly, solo_poly)
                zseg = [(qa_t, qb_t)] if qa_t != qb_t else []
                results[idx] = (*row, True, cut_poly, fill_poly, zseg)

        others = np.nonzero(clipped)[0]
        if len(others):
            c_xy, c_dz = xy[others], dz[others]
            ids = [triangles[i].id for i in others.tolist()]
            regions = [self._regions.get(i) for i in ids]
            hole_indices = [tuple(self._tri_hole_indices.get(i, ())) for i in ids]
            context = (self._origin, self._eps, self._ring, self._hole_rings)
            if parallel.use_processes(len(others)):
                tasks = [(c_xy[rows.start:rows.stop], c_dz[rows.start:rows.stop], regions[rows.start:rows.stop],
                          hole_indices[rows.start:rows.stop], context)
                         for rows in parallel.process_chunks(len(others))]
                values = (v for part in parallel.process_map(_volume_task, tasks) for v in _unpack_volumes(part))
            else:
                values = _volume_batch(c_xy, c_dz, regions, hole_indices, context)
            for i, item in zip(others.tolist(), values):
                results[i] = item
        return results

    def clip_to_region(self, tri: Triangle, start: XY, end: XY) -> List[Tuple[XY, XY]]:
        """三角形内的线段（局部坐标）裁剪到计算范围（边界以内、挖空区以外），返回全局坐标。"""
        segments = [(start, end)]
        if tri.id in self._regions:
            segments = clip_segment_to_ring(start, end, self._ring)
        for hole_idx in self._tri_hole_indices.get(tri.id, ()):
            hole = self._hole_rings[hole_idx]
            segments = [part for a, b in segments for part in clip_segment_to_ring(a, b, hole, inside=False)]
        return [tuple(self._to_global(segment)) for segment in segments]

    def level_segments(self, key: str, level: float) -> List[Tuple[XY, XY]]:
        """计算范围内 key（"z" 实测/前期，"design_z" 设计/后期）等于 level 的线段，全局坐标。

        须在 calculate_volumes() 之后调用；沿三角形边的线段只出现一次。
        """
        ox, oy = self._origin
        segments: List[Tuple[XY, XY]] = []
        seen = set()
        for tri in self.triangles:
            if tri.is_boundary:
                continue
            values = [getattr(p, key) - level for p in tri.vertex_points]
            if min(values) > 0 or max(values) < 0:
                continue
            vertices = [(p.x - ox, p.y - oy) for p in tri.vertex_points]
            crossing = zero_crossing_points(vertices, values)
            if len(crossing) != 2:
                continue
            for a, b in self.clip_to_region(tri, crossing[0], crossing[1]):
                edge = tuple(sorted(((round(a[0], 6), round(a[1], 6)), (round(b[0], 6), round(b[1], 6)))))
                if edge[0] == edge[1] or edge in seen:
                    continue
                seen.add(edge)
                segments.append((a, b))
        return segments

    def _subtract_holes(self, tri: Triangle):
        """从三角形的方量中扣除落在挖空区内的部分（挖空区在计算边界之内，可直接相减）。"""
        p0, p1, p2 = tri.vertex_points
        ox, oy = self._origin
        vertices = [(p0.x - ox, p0.y - oy), (p1.x - ox, p1.y - oy), (p2.x - ox, p2.y - oy)]
        dz = [p0.delta_z, p1.delta_z, p2.delta_z]
        orig_cut_area, orig_fill_area = tri.cut_area, tri.fill_area
        orig_cut_vol, orig_fill_vol = tri.cut_volume, tri.fill_volume
        local_plane = _triangle_local_plane(vertices, dz, self._eps * self._eps)
        mean_dz = (dz[0] + dz[1] + dz[2]) / 3.0
        for piece in self._hole_regions[tri.id]:
            polygon = [(float(x), float(y)) for x, y in piece]
            if local_plane is None:
                values = [mean_dz] * len(polygon)
            else:
                px0, py0, pz0, a, b = local_plane
                values = [pz0 + a * (x - px0) + b * (y - py0) for x, y in polygon]
            has_pos = any(v > 0.0 for v in values)
            has_neg = any(v < 0.0 for v in values)
            if has_pos and has_neg:
                area, _ = polygon_integral(polygon, values)
                cut_area, cut = polygon_integral(*clip_by_sign(polygon, values, positive=True))
                fill_area, fill = polygon_integral(*clip_by_sign(polygon, values, positive=False))
                tri.area -= area
                if cut > 0.0:
                    tri.cut_volume -= cut
                    tri.cut_area -= cut_area
                if fill < 0.0:
                    tri.fill_volume += fill
                    tri.fill_area -= fill_area
            else:
                area, vol = polygon_integral(polygon, values)
                tri.area -= area
                if vol > 0.0:
                    tri.cut_volume -= vol
                    tri.cut_area -= area
                elif vol < 0.0:
                    tri.fill_volume += vol
                    tri.fill_area -= area
        tri.area = max(tri.area, 0.0)
        tri.cut_volume, tri.fill_volume = max(tri.cut_volume, 0.0), max(tri.fill_volume, 0.0)
        tri.cut_area, tri.fill_area = max(tri.cut_area, 0.0), max(tri.fill_area, 0.0)
        if orig_cut_vol > 0.0 and tri.cut_volume <= 1e-12 * orig_cut_vol and tri.cut_area <= 1e-12 * orig_cut_area:
            tri.cut_volume = 0.0
            tri.cut_area = 0.0
        if orig_fill_vol > 0.0 and tri.fill_volume <= 1e-12 * orig_fill_vol and tri.fill_area <= 1e-12 * orig_fill_area:
            tri.fill_volume = 0.0
            tri.fill_area = 0.0
        if tri.is_mixed and (tri.cut_volume <= 0.0 or tri.fill_volume <= 0.0):
            tri.is_mixed = False
        tri.volume = tri.cut_volume - tri.fill_volume
        tri.avg_delta_z = tri.volume / tri.area if tri.area > 0.0 else 0.0

    @parallel.gc_paused()
    def calculate_volumes(self) -> CalculationResult:
        """计算挖填方量"""
        if not self.triangles:
            self.build_tin()

        result = CalculationResult()
        result.boundary_points = self.boundary_polygon
        result.boundary_area = self._boundary_area

        active: List[Triangle] = []
        for tri in self.triangles:
            tri.volume = tri.cut_volume = tri.fill_volume = 0.0
            tri.cut_area = tri.fill_area = tri.avg_delta_z = 0.0
            tri.is_mixed = False
            tri.cut_polygon, tri.fill_polygon, tri.zero_segments = [], [], []
            if not tri.is_boundary:
                active.append(tri)

        # 逐个三角形的计算互不依赖，量大时分块多进程；汇总仍按原顺序累加，结果与串行逐位一致
        for tri, values in zip(active, self._triangle_results(active)):
            if len(values) == 7:
                (tri.area, tri.volume, tri.cut_volume, tri.fill_volume, tri.cut_area, tri.fill_area,
                 tri.avg_delta_z) = values
            else:
                (tri.area, tri.volume, tri.cut_volume, tri.fill_volume, tri.cut_area, tri.fill_area,
                 tri.avg_delta_z, tri.is_mixed, tri.cut_polygon, tri.fill_polygon, tri.zero_segments) = values
            if tri.id in self._hole_regions:
                self._subtract_holes(tri)
            result.total_cut += tri.cut_volume
            result.total_fill += tri.fill_volume
            result.computed_area += tri.area
            result.triangle_count += 1
            result.mixed_triangle_count += tri.is_mixed
            result.clipped_triangle_count += tri.is_clipped

        result.net_volume = result.total_cut - result.total_fill
        result.triangles = self.triangles
        if self.points:
            designs = [pt.design_z for pt in self.points]
            result.design_min, result.design_max = min(designs), max(designs)
        result.mode = self.mode
        result.compare_kind = self.compare_kind
        result.design_description = self._design_description()
        if self.compare_points:
            result.compare_point_count = len(self.compare_points)
            result.compare_breaklines = list(self.compare_breaklines)
        result.breaklines = list(self.breaklines)
        result.warnings = list(self.warnings) + self._coverage_warnings(result)
        if self._validate_holes:
            result.holes = [list(ring) for ring in self.holes]
        result.hole_area = self._hole_area
        result.max_edge_length = self.max_edge_length
        result.trimmed_triangles = list(self.trimmed_triangles)
        return result

    def volumes_without_breaklines(self) -> Tuple[float, float]:
        """同样的测点、比较面和边界，不加特征线时的 (挖方, 填方)，用于说明特征线的影响。"""
        plain = copy.copy(self)
        plain.breaklines, plain.compare_breaklines = [], []
        plain.build_tin()
        result = plain.calculate_volumes()
        return result.total_cut, result.total_fill

    def _design_description(self) -> str:
        if self.compare_points and self.compare_kind == COMPARE_DESIGN:
            return f"设计三角网：由 {len(self.compare_points)} 个设计点构网作为设计面，高差 = 实测 − 设计"
        if self.compare_points:
            return f"两期对比：以后期测量（{len(self.compare_points)} 个点）为比较面，高差 = 前期 − 后期"
        if self.design_plane is not None:
            text = self.design_plane.describe()
            listed = sum(1 for pt in self.points if pt.id in self.design_overrides)
            if listed:
                text += f"；另有 {listed} 个点单独指定设计高程"
            return text
        return ""

    def _coverage_warnings(self, result: CalculationResult) -> List[str]:
        ratio = result.coverage_ratio
        compare = self.mode == MODE_COMPARE
        if not compare:
            covered = "测点覆盖范围"
        elif self.compare_kind == COMPARE_DESIGN:
            covered = "实测与设计三角网共同覆盖的范围"
        else:
            covered = "两期测量共同覆盖的范围"
        if ratio is None:
            if compare and self._overlap_ratio is not None and self._overlap_ratio < COVERAGE_WARN_RATIO:
                if self.compare_kind == COMPARE_DESIGN:
                    return [
                        f"设计三角网只覆盖了实测范围的 {self._overlap_ratio * 100:.1f}%，"
                        "只计算两者都有点的部分。需要计算整个场地时，请补充设计点或设置计算边界。"
                    ]
                return [
                    f"后期测量只覆盖了前期测量范围的 {self._overlap_ratio * 100:.1f}%，"
                    "只计算两期都有测点的部分。需要对比整个场地时，请补测或设置计算边界。"
                ]
            return []
        if ratio >= COVERAGE_WARN_RATIO:
            return []
        missing = result.boundary_area - result.computed_area
        if result.computed_area <= 0:
            return [
                f"计算边界（{result.boundary_area:.1f} m²）内没有{covered}，方量为 0。"
                "请检查边界是否画错位置，或测点的 X/Y 方向是否与边界一致（可在数据导入页使用“X/Y 互换”）。"
            ]
        return [
            f"计算边界面积 {result.boundary_area:.1f} m²，其中 {missing:.1f} m²"
            f"（{(1 - ratio) * 100:.1f}%）不在{covered}内，这部分没有计入方量。"
            "请补测边界附近的点，或把边界收进测点范围。"
        ]

    def computed_pieces(self) -> List[Tuple[np.ndarray, np.ndarray, float]]:
        """参与计算的区域拆成多边形：(局部坐标顶点, 顶点处的实测/前期高程, 符号)。

        挖空区部分符号为 −1，与所在三角形相减即得实际计算范围。须在 build_tin() 之后调用。
        """
        ox, oy = self._origin
        eps_sq = self._eps * self._eps
        pieces: List[Tuple[np.ndarray, np.ndarray, float]] = []
        for tri in self.triangles:
            if tri.is_boundary:
                continue
            p0, p1, p2 = tri.vertex_points
            vertices = np.array(
                [(p0.x - ox, p0.y - oy), (p1.x - ox, p1.y - oy), (p2.x - ox, p2.y - oy)],
                dtype=float,
            )
            zs = (p0.z, p1.z, p2.z)
            region = self._regions.get(tri.id)
            holes = self._hole_regions.get(tri.id)
            if region is None and not holes:
                pieces.append((vertices, np.array(zs, dtype=float), 1.0))
                continue
            local_plane = _triangle_local_plane(
                (
                    (float(vertices[0, 0]), float(vertices[0, 1])),
                    (float(vertices[1, 0]), float(vertices[1, 1])),
                    (float(vertices[2, 0]), float(vertices[2, 1])),
                ),
                zs,
                eps_sq,
            )
            mean_z = (zs[0] + zs[1] + zs[2]) / 3.0
            if region is None:
                pieces.append((vertices, np.array(zs, dtype=float), 1.0))
            else:
                region_arr = np.asarray(region, dtype=float)
                if local_plane is None:
                    h_reg = np.full(len(region_arr), mean_z)
                else:
                    px0, py0, pz0, a, b = local_plane
                    h_reg = pz0 + (region_arr[:, 0] - px0) * a + (region_arr[:, 1] - py0) * b
                pieces.append((region_arr, h_reg, 1.0))
            if holes:
                for hole in holes:
                    hole_arr = np.asarray(hole, dtype=float)
                    if local_plane is None:
                        h_hole = np.full(len(hole_arr), mean_z)
                    else:
                        px0, py0, pz0, a, b = local_plane
                        h_hole = pz0 + (hole_arr[:, 0] - px0) * a + (hole_arr[:, 1] - py0) * b
                    pieces.append((hole_arr, h_hole, -1.0))
        return pieces

    @property
    def origin(self) -> Tuple[float, float]:
        """局部坐标原点（computed_pieces 等返回局部坐标）。"""
        return self._origin

    def _surfaces(self) -> Tuple[TinSurface, str, TinSurface, str]:
        """(地面曲面, 取值键, 比较面曲面, 取值键)，局部坐标。须在 build_tin() 之后调用。"""
        if self._tin_a is None:
            raise ValueError("请先构建三角网")
        surface_a, vertices_a = self._tin_a
        surface_a.values["z"] = np.array([p.z for p in vertices_a], dtype=float)
        # 设计高程可能在构网后被改过，取当前值
        surface_a.values["design_z"] = np.array([p.design_z for p in vertices_a], dtype=float)
        if self._tin_b is None:
            return surface_a, "z", surface_a, "design_z"
        surface_b, vertices_b = self._tin_b
        surface_b.values["z"] = np.array([p.z for p in vertices_b], dtype=float)
        return surface_a, "z", surface_b, "z"

    def sample_surfaces(self, xy: np.ndarray, extrapolate: bool = False) -> Tuple[np.ndarray, np.ndarray]:
        """在任意平面位置取 (实测/前期地面高程, 设计/后期高程)。

        设计高程在前期三角网上按顶点设计高程线性插值——与 TIN 法对设计面的处理一致，
        对统一高程和斜面是精确值。网外为 NaN；extrapolate=True 时按最近测点最小二乘平面外推。
        """
        local = np.asarray(xy, dtype=float).reshape(-1, 2) - np.asarray(self._origin)
        natural, natural_key, compare, compare_key = self._surfaces()
        if compare is natural:
            return natural.sample_many(local, (natural_key, compare_key), extrapolate=extrapolate)
        sample = (lambda s, k: s.extrapolate(local, k)) if extrapolate else (lambda s, k: s.interpolate(local, k))
        return sample(natural, natural_key), sample(compare, compare_key)

    def coverage_polygon(self) -> List[XY]:
        """参与计算的测点覆盖范围（全局坐标，逆时针）：前期凸包；两期对比时为两期凸包的交。"""
        natural, _, compare, _ = self._surfaces()
        region = [tuple(p) for p in natural.hull().tolist()]
        if compare is not natural:
            region = clip_convex(region, [tuple(p) for p in compare.hull().tolist()])
        ox, oy = self._origin
        return [(x + ox, y + oy) for x, y in region]

    def run_full_calculation(self, design_elevation: float = None) -> CalculationResult:
        """运行完整计算流程。

        仅在显式传入 design_elevation 时覆盖点上的设计高程，
        避免把 set_design_elevations() 的分区高程冲掉。
        """
        if design_elevation is not None:
            self.set_design_elevation(design_elevation)
        self.build_tin()
        return self.calculate_volumes()

    def balanced_design_elevation(self) -> float:
        """挖填平衡（净方量为 0）的统一设计高程。

        统一设计高程为 h 时，净方量 = ∫z dA − h·A，对 h 是线性的，
        所以任取一个 h 算一次，h + 净方量 / 计算面积 就是精确的平衡高程。
        会把测点改为统一设计高程。
        """
        if self.compare_points:
            raise ValueError("两期对比没有设计高程，不能求挖填平衡高程")
        base = self.design_elevation
        result = self.run_full_calculation(base)
        if result.computed_area <= 0:
            raise ValueError("计算边界内没有测点覆盖，无法求挖填平衡高程")
        return base + result.net_volume / result.computed_area


def check_holes(boundary: Sequence[XY], holes: Sequence[Sequence[XY]]):
    """检查挖空区是否有效（顶点、交叉、超出边界、互相重叠），无效时抛出 ValueError。"""
    calculator = TINEarthworkCalculator()
    calculator.set_boundary(list(boundary))
    calculator.set_holes(holes)
    # 选取首个有限坐标作为局部原点，确保 CGCS2000 大坐标下边界与孔洞合法性检查不失真
    for ring in (boundary, *holes):
        for pt in ring:
            x, y = float(pt[0]), float(pt[1])
            if math.isfinite(x) and math.isfinite(y):
                calculator._origin = (x, y)
                break
        else:
            continue
        break
    calculator._prepare_holes(calculator._prepare_boundary())


def _coord_round_decimals(points_iter) -> int:
    """CGCS2000 7~8 位大坐标下 float64 ULP 约 7.5e-9，改用 6 位小数（1 微米）避免零线端点断链。"""
    max_abs = 0.0
    for x, y in points_iter:
        ax = abs(float(x))
        ay = abs(float(y))
        if ax > max_abs:
            max_abs = ax
        if ay > max_abs:
            max_abs = ay
    return 6 if max_abs > 1e4 else 8


def extract_zero_contour_segments(result: CalculationResult) -> List[Tuple[XY, XY]]:
    """收集边界内所有零填挖线段（去重）。"""
    raw: List[Tuple[XY, XY]] = [
        (a, b)
        for tri in result.triangles
        if not tri.is_boundary
        for a, b in tri.zero_segments
    ]
    if not raw:
        return []
    decimals = _coord_round_decimals(pt for seg in raw for pt in seg)
    segments: List[Tuple[XY, XY]] = []
    seen = set()
    for a, b in raw:
        key = tuple(sorted(((round(a[0], decimals), round(a[1], decimals)), (round(b[0], decimals), round(b[1], decimals)))))
        if key[0] == key[1] or key in seen:
            continue
        seen.add(key)
        segments.append((a, b))
    return segments


def chain_segments(
    segments: List[Tuple[XY, XY]],
) -> List[List[XY]]:
    """把端点相接的线段连成多段线。"""
    if not segments:
        return []

    decimals = _coord_round_decimals(pt for seg in segments for pt in seg)

    def rk(point: XY) -> XY:
        return (round(float(point[0]), decimals), round(float(point[1]), decimals))

    adj: Dict[XY, List[XY]] = {}
    orig: Dict[XY, XY] = {}
    for start, end in segments:
        a, b = rk(start), rk(end)
        if a == b:
            continue
        orig.setdefault(a, (float(start[0]), float(start[1])))
        orig.setdefault(b, (float(end[0]), float(end[1])))
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)

    visited = set()

    def walk(origin: XY, first: XY) -> List[XY]:
        path = [origin, first]
        visited.add(tuple(sorted((origin, first))))
        while True:
            current = path[-1]
            prev = path[-2]
            nxt = None
            for cand in adj.get(current, []):
                edge = tuple(sorted((current, cand)))
                if edge in visited:
                    continue
                if cand == prev:
                    continue
                nxt = cand
                break
            if nxt is None:
                break
            visited.add(tuple(sorted((current, nxt))))
            path.append(nxt)
        return [orig[node] for node in path]

    polylines: List[List[XY]] = []
    endpoints = [node for node, nbrs in adj.items() if len(nbrs) == 1]
    endpoint_set = set(endpoints)
    ordered_starts = endpoints + [node for node in adj if node not in endpoint_set]
    for node in ordered_starts:
        for nbr in adj.get(node, []):
            edge = tuple(sorted((node, nbr)))
            if edge in visited:
                continue
            polylines.append(walk(node, nbr))
    return polylines


def create_sample_data() -> List[SurveyPoint]:
    """创建示例测试数据"""
    np.random.seed(42)
    points = []
    for i in range(50):
        x = np.random.uniform(0, 100)
        y = np.random.uniform(0, 100)
        z = np.random.uniform(10, 20)  # 实测高程
        points.append(SurveyPoint(id=f"P{i+1}", x=x, y=y, z=z))
    return points


if __name__ == "__main__":
    # 简单测试
    calc = TINEarthworkCalculator(design_elevation=15.0)
    points = create_sample_data()
    calc.add_points(points)

    # 设置一个矩形边界
    calc.set_boundary([(0, 0), (100, 0), (100, 100), (0, 100)])

    result = calc.run_full_calculation()
    print(f"总挖方量: {result.total_cut:.2f} m³")
    print(f"总填方量: {result.total_fill:.2f} m³")
    print(f"净挖填方: {result.net_volume:.2f} m³")
    print(f"三角形数: {result.triangle_count}")
    print(f"混合三角形: {result.mixed_triangle_count}")
