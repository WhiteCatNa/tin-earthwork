"""
土方调配：把计算范围划成方格调配区，统计每区挖方、填方及其重心，
区内先自行平衡，余缺部分按“运量 × 运距”最小求调配方案（运输问题，线性规划求解）。

每区的挖方、填方由三角形按方格精确切分后积分得到，重心是体积加权的精确重心；
运距取挖方区挖方重心到填方区填方重心的直线距离。考虑可松性时，填方区需要的自然方 = 填方 ÷ Ks'。
挖方多于填方需要时，余土外运（弃土）；不足时由外部借土，二者都不计入场内运距。
"""
import math
import string
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np

from core.calculator import TINEarthworkCalculator
from core.geometry import clip_ring_halfplane, linear_plane
from core.surface import PlaneDesign

XY = Tuple[float, float]
MAX_ZONES = 900
MIN_MOVE = 1e-6           # 小于该方量的调配不列出 (m³)


@dataclass
class HaulZone:
    name: str
    row: int
    col: int
    bounds: Tuple[float, float, float, float]      # xmin, ymin, xmax, ymax（全局坐标）
    cut: float = 0.0
    fill: float = 0.0
    cut_center: Optional[XY] = None
    fill_center: Optional[XY] = None
    local: float = 0.0          # 区内自行平衡的自然方
    supply: float = 0.0         # 可调出的自然方
    demand: float = 0.0         # 需调入的自然方


@dataclass
class HaulMove:
    source: str
    target: str                 # 目标区名称；“弃土”表示外运
    volume: float               # 自然方 (m³)
    distance: float             # 运距 (m)；弃土、借土为 0（不计场内运距）

    @property
    def work(self) -> float:
        return self.volume * self.distance


@dataclass
class HaulResult:
    zone_size: float
    compact: float
    zones: List[HaulZone] = field(default_factory=list)
    moves: List[HaulMove] = field(default_factory=list)
    waste: float = 0.0          # 余土外运（自然方）
    borrow: float = 0.0         # 外部借土（自然方）

    @property
    def hauled(self) -> float:
        return sum(m.volume for m in self.moves if m.target != WASTE and m.source != BORROW)

    @property
    def work(self) -> float:
        """场内总运输量 (m³·m)。"""
        return sum(m.work for m in self.moves)

    @property
    def average_distance(self) -> float:
        hauled = self.hauled
        return self.work / hauled if hauled > 0 else 0.0

    def zone(self, name: str) -> HaulZone:
        for z in self.zones:
            if z.name == name:
                return z
        raise KeyError(f"未找到调配区: {name}")


WASTE = "弃土"
BORROW = "借土"


def _zone_name(row: int, col: int) -> str:
    """列用字母（A、B…、AA…），行用数字，与图上一致：A1 在左下角。"""
    letters = ""
    col += 1
    while col:
        col, rest = divmod(col - 1, 26)
        letters = string.ascii_uppercase[rest] + letters
    return f"{letters}{row + 1}"


def _nice_step(raw: float) -> float:
    """将步长向上圆整到 1/2/2.5/5/10 × 10ⁿ 的整齐值。"""
    if not math.isfinite(raw) or raw <= 0:
        return 1.0
    exponent = math.floor(math.log10(raw))
    if exponent >= 307:
        return float(raw)
    for nice in (1, 2, 2.5, 5, 10):
        step = nice * (10.0 ** exponent)
        if step >= raw:
            return float(step)
    return float(10.0 ** (exponent + 1))


def _moments(polygon: np.ndarray, plane: Tuple[float, float, float]) -> Tuple[float, float, float]:
    """∫h、∫x·h、∫y·h（h 为线性函数，多边形按扇形剖分，有向面积保证凹多边形精确）。"""
    if len(polygon) < 3:
        return 0.0, 0.0, 0.0
    a, b, c = plane
    h = polygon[:, 0] * a + polygon[:, 1] * b + c
    p0, h0 = polygon[0], h[0]
    total_area = total = mx = my = 0.0
    for i in range(1, len(polygon) - 1):
        p1, p2 = polygon[i], polygon[i + 1]
        area = ((p1[0] - p0[0]) * (p2[1] - p0[1]) - (p2[0] - p0[0]) * (p1[1] - p0[1])) / 2
        total_area += area
        hs = (h0, h[i], h[i + 1])
        xs = (p0[0], p1[0], p2[0])
        ys = (p0[1], p1[1], p2[1])
        sum_h = sum(hs)
        total += area * sum_h / 3
        # ∫_T f·g = A/12 · (Σ f_i g_i + Σf_i · Σg_i)
        mx += area / 12 * (sum(x * v for x, v in zip(xs, hs)) + sum(xs) * sum_h)
        my += area / 12 * (sum(y * v for y, v in zip(ys, hs)) + sum(ys) * sum_h)
    if total_area == 0.0:
        return 0.0, 0.0, 0.0
    if total_area < 0:
        total, mx, my = -total, -mx, -my
    if total <= 0.0:
        return 0.0, 0.0, 0.0
    return total, mx, my


def _active_outer_bounds(calculator: TINEarthworkCalculator) -> Optional[Tuple[float, float, float, float]]:
    """计算范围内外边界多边形的局部包围盒 (xmin, ymin, xmax, ymax)，无有效三角形时返回 None。"""
    ox, oy = calculator.origin
    regions = calculator._regions
    xmin = math.inf
    ymin = math.inf
    xmax = -math.inf
    ymax = -math.inf
    found = False
    for tri in calculator.triangles:
        if tri.is_boundary:
            continue
        region = regions.get(tri.id)
        if region is not None:
            arr = np.asarray(region, dtype=float)
            if len(arr) < 3:
                continue
            x0, x1 = float(arr[:, 0].min()), float(arr[:, 0].max())
            y0, y1 = float(arr[:, 1].min()), float(arr[:, 1].max())
        else:
            p0, p1, p2 = tri.vertex_points
            xs = (p0.x - ox, p1.x - ox, p2.x - ox)
            ys = (p0.y - oy, p1.y - oy, p2.y - oy)
            x0, x1 = min(xs), max(xs)
            y0, y1 = min(ys), max(ys)
        if not (math.isfinite(x0) and math.isfinite(x1) and math.isfinite(y0) and math.isfinite(y1)):
            raise ValueError("计算范围内包含无效坐标，无法调配")
        if x0 < xmin:
            xmin = x0
        if x1 > xmax:
            xmax = x1
        if y0 < ymin:
            ymin = y0
        if y1 > ymax:
            ymax = y1
        found = True
    return (xmin, ymin, xmax, ymax) if found else None


def suggest_zone_size(calculator: TINEarthworkCalculator, target: int = 36) -> float:
    """调配区边长：使计算范围大约分成 target 个区，取 5/10/20/25/50×10ⁿ 的整齐值。"""
    if isinstance(target, bool) or not isinstance(target, (int, float, np.integer, np.floating)):
        raise ValueError("目标调配区数量必须是大于 0 的数字")
    target_val = float(target)
    if not math.isfinite(target_val) or target_val <= 0:
        raise ValueError("目标调配区数量必须大于 0")
    try:
        bounds = _active_outer_bounds(calculator)
    except ValueError:
        return 10.0
    if bounds is None:
        return 10.0
    xmin, ymin, xmax, ymax = bounds
    span_x = max(xmax - xmin, 0.0)
    span_y = max(ymax - ymin, 0.0)
    if not (math.isfinite(span_x) and math.isfinite(span_y)):
        return 10.0
    raw = math.sqrt(max(span_x * span_y, 1e-6) / target_val)
    step = _nice_step(raw)
    # 极端长宽比（如狭长铁路廊道）保护：确保建议边长满足 rows * cols <= MAX_ZONES
    def _grid_count(s: float) -> int:
        c = max(1, math.ceil(span_x / s - 1e-9))
        r = max(1, math.ceil(span_y / s - 1e-9))
        return r * c

    if _grid_count(step) > MAX_ZONES:
        step = _nice_step(max(span_x, span_y) / MAX_ZONES)
        for _ in range(32):
            if _grid_count(step) <= MAX_ZONES:
                break
            next_step = _nice_step(step * 1.25)
            step = next_step if next_step > step else step * 2.0
    return step


@dataclass
class _HaulGrid:
    """预裁剪到调配区方格的扇形三角片缓存，供 run_haul 与 grade_opt 向量化复用。"""
    zone_size: float
    rows: int
    cols: int
    ox: float
    oy: float
    xmin: float
    ymin: float
    xmax: float
    ymax: float
    cell_idx: np.ndarray        # (M,) int64: r * cols + c
    xy_rel: np.ndarray          # (M, 3, 2) float64: 相对 (xmin, ymin) 的局部坐标
    z_nat: np.ndarray           # (M, 3) float64
    z_des: np.ndarray           # (M, 3) float64
    signed_area: np.ndarray     # (M,) float64: 含挖空符号 (-1) 与凹多边形扇形符号

    def solve_current(self, compact: float) -> HaulResult:
        return _solve_haul_from_grid(self, self.z_nat - self.z_des, compact)

    def solve_plane(self, plane: PlaneDesign, compact: float) -> HaulResult:
        sx = float(plane.slope_x) / 100.0
        sy = float(plane.slope_y) / 100.0
        # 先在全局同量级下相减 (ox - plane.x0)，避免 CGCS2000 大坐标相消误差
        dx0 = self.xmin + (self.ox - float(plane.x0))
        dy0 = self.ymin + (self.oy - float(plane.y0))
        c_rel = float(plane.h0) + sx * dx0 + sy * dy0
        z_des = self.xy_rel[:, :, 0] * sx + self.xy_rel[:, :, 1] * sy + c_rel
        return _solve_haul_from_grid(self, self.z_nat - z_des, compact)


def prepare_haul_grid(calculator: TINEarthworkCalculator, zone_size: float) -> _HaulGrid:
    """将计算范围精确裁剪到调配区方格并打包为向量化三角片（不依赖设计面参数）。"""
    if isinstance(zone_size, bool):
        raise ValueError("调配区边长必须大于 0")
    try:
        zone_size = float(zone_size)
    except (TypeError, ValueError):
        raise ValueError("调配区边长必须大于 0") from None
    if not math.isfinite(zone_size) or zone_size <= 0:
        raise ValueError("调配区边长必须大于 0")

    ox, oy = calculator.origin
    regions = calculator._regions
    hole_regions = calculator._hole_regions
    eps = calculator._eps * calculator._eps

    unclipped = []
    complex_tris = []
    for tri in calculator.triangles:
        if tri.is_boundary:
            continue
        if tri.id in regions or tri.id in hole_regions:
            complex_tris.append(tri)
        else:
            unclipped.append(tri)

    xmin = math.inf
    ymin = math.inf
    xmax = -math.inf
    ymax = -math.inf
    has_outer = False

    u_xy = np.empty((0, 3, 2), dtype=float)
    u_zn = np.empty((0, 3), dtype=float)
    u_zd = np.empty((0, 3), dtype=float)
    if unclipped:
        u_xy = np.array(
            [[(p.x - ox, p.y - oy) for p in tri.vertex_points] for tri in unclipped],
            dtype=float,
        )
        u_zn = np.array(
            [[p.z for p in tri.vertex_points] for tri in unclipped],
            dtype=float,
        )
        u_zd = np.array(
            [[p.design_z for p in tri.vertex_points] for tri in unclipped],
            dtype=float,
        )
        if not (np.all(np.isfinite(u_xy)) and np.all(np.isfinite(u_zn)) and np.all(np.isfinite(u_zd))):
            raise ValueError("计算范围内包含无效坐标或高程，无法调配")
        xmin = float(u_xy[:, :, 0].min())
        xmax = float(u_xy[:, :, 0].max())
        ymin = float(u_xy[:, :, 1].min())
        ymax = float(u_xy[:, :, 1].max())
        has_outer = True

    complex_items = []
    for tri in complex_tris:
        pts = tri.vertex_points
        corners = np.array([(p.x - ox, p.y - oy) for p in pts], dtype=float)
        zs = (pts[0].z, pts[1].z, pts[2].z)
        dzs = (pts[0].design_z, pts[1].design_z, pts[2].design_z)
        if not (np.all(np.isfinite(corners)) and all(math.isfinite(v) for v in zs)
                and all(math.isfinite(v) for v in dzs)):
            raise ValueError("计算范围内包含无效坐标或高程，无法调配")
        nat_plane = linear_plane(
            (corners[0, 0], corners[0, 1]), (corners[1, 0], corners[1, 1]), (corners[2, 0], corners[2, 1]),
            zs[0], zs[1], zs[2], eps=eps,
        )
        if nat_plane is None or not all(math.isfinite(v) for v in nat_plane):
            nat_plane = (0.0, 0.0, (zs[0] + zs[1] + zs[2]) / 3.0)
        des_plane = linear_plane(
            (corners[0, 0], corners[0, 1]), (corners[1, 0], corners[1, 1]), (corners[2, 0], corners[2, 1]),
            dzs[0], dzs[1], dzs[2], eps=eps,
        )
        if des_plane is None or not all(math.isfinite(v) for v in des_plane):
            des_plane = (0.0, 0.0, (dzs[0] + dzs[1] + dzs[2]) / 3.0)

        region = regions.get(tri.id)
        outer = corners if region is None else np.asarray(region, dtype=float)
        if len(outer) >= 3:
            if not np.all(np.isfinite(outer)):
                raise ValueError("计算范围内包含无效边界坐标，无法调配")
            xmin = min(xmin, float(outer[:, 0].min()))
            xmax = max(xmax, float(outer[:, 0].max()))
            ymin = min(ymin, float(outer[:, 1].min()))
            ymax = max(ymax, float(outer[:, 1].max()))
            has_outer = True
            complex_items.append((outer, nat_plane, des_plane, 1.0))
        for hole in hole_regions.get(tri.id, []):
            hole_arr = np.asarray(hole, dtype=float)
            if len(hole_arr) >= 3:
                if not np.all(np.isfinite(hole_arr)):
                    raise ValueError("计算范围内包含无效挖空区坐标，无法调配")
                complex_items.append((hole_arr, nat_plane, des_plane, -1.0))

    if not has_outer:
        raise ValueError("计算范围内没有三角形，无法调配")

    span_x = (xmax - xmin) / zone_size
    span_y = (ymax - ymin) / zone_size
    if not (math.isfinite(span_x) and math.isfinite(span_y)):
        raise ValueError(f"调配区边长 {zone_size:g} m 过小，超出可计算范围，请加大边长")
    cols = max(1, math.ceil(span_x - 1e-9))
    rows = max(1, math.ceil(span_y - 1e-9))
    if rows * cols > MAX_ZONES:
        raise ValueError(f"调配区边长 {zone_size:g} m 过小：需要 {rows * cols} 个区，请加大边长")

    cell_chunks: List[np.ndarray] = []
    xy_chunks: List[np.ndarray] = []
    zn_chunks: List[np.ndarray] = []
    zd_chunks: List[np.ndarray] = []
    area_chunks: List[np.ndarray] = []
    origin_shift = np.array([xmin, ymin], dtype=float)

    if len(u_xy):
        u_xmin = u_xy[:, :, 0].min(axis=1)
        u_xmax = u_xy[:, :, 0].max(axis=1)
        u_ymin = u_xy[:, :, 1].min(axis=1)
        u_ymax = u_xy[:, :, 1].max(axis=1)
        c0 = np.clip(np.floor((u_xmin - xmin) / zone_size).astype(np.int64), 0, cols - 1)
        c1 = np.clip(np.floor((u_xmax - xmin) / zone_size).astype(np.int64), 0, cols - 1)
        r0 = np.clip(np.floor((u_ymin - ymin) / zone_size).astype(np.int64), 0, rows - 1)
        r1 = np.clip(np.floor((u_ymax - ymin) / zone_size).astype(np.int64), 0, rows - 1)
        inside_one = (
            (c0 == c1)
            & (r0 == r1)
            & ((c0 == 0) | (u_xmin >= xmin + c0 * zone_size))
            & ((c0 == cols - 1) | (u_xmax <= xmin + (c0 + 1) * zone_size))
            & ((r0 == 0) | (u_ymin >= ymin + r0 * zone_size))
            & ((r0 == rows - 1) | (u_ymax <= ymin + (r0 + 1) * zone_size))
        )
        if inside_one.any():
            f_xy = u_xy[inside_one]
            f_area = 0.5 * np.abs(
                (f_xy[:, 1, 0] - f_xy[:, 0, 0]) * (f_xy[:, 2, 1] - f_xy[:, 0, 1])
                - (f_xy[:, 2, 0] - f_xy[:, 0, 0]) * (f_xy[:, 1, 1] - f_xy[:, 0, 1])
            )
            valid = f_area > 0.0
            if valid.any():
                cell_chunks.append((r0[inside_one] * cols + c0[inside_one])[valid])
                xy_chunks.append(f_xy[valid] - origin_shift)
                zn_chunks.append(u_zn[inside_one][valid])
                zd_chunks.append(u_zd[inside_one][valid])
                area_chunks.append(f_area[valid])

        for idx in np.flatnonzero(~inside_one).tolist():
            corners = u_xy[idx]
            zs = (float(u_zn[idx, 0]), float(u_zn[idx, 1]), float(u_zn[idx, 2]))
            dzs = (float(u_zd[idx, 0]), float(u_zd[idx, 1]), float(u_zd[idx, 2]))
            nat_plane = linear_plane(
                (corners[0, 0], corners[0, 1]), (corners[1, 0], corners[1, 1]), (corners[2, 0], corners[2, 1]),
                zs[0], zs[1], zs[2], eps=eps,
            )
            if nat_plane is None or not all(math.isfinite(v) for v in nat_plane):
                nat_plane = (0.0, 0.0, (zs[0] + zs[1] + zs[2]) / 3.0)
            des_plane = linear_plane(
                (corners[0, 0], corners[0, 1]), (corners[1, 0], corners[1, 1]), (corners[2, 0], corners[2, 1]),
                dzs[0], dzs[1], dzs[2], eps=eps,
            )
            if des_plane is None or not all(math.isfinite(v) for v in des_plane):
                des_plane = (0.0, 0.0, (dzs[0] + dzs[1] + dzs[2]) / 3.0)
            complex_items.append((corners, nat_plane, des_plane, 1.0))

    for polygon, nat_plane, des_plane, sign in complex_items:
        px = polygon[:, 0]
        py = polygon[:, 1]
        p_xmin = float(px.min())
        p_xmax = float(px.max())
        p_ymin = float(py.min())
        p_ymax = float(py.max())
        c0_i = max(0, int(math.floor((p_xmin - xmin) / zone_size)))
        c1_i = min(cols - 1, int(math.floor((p_xmax - xmin) / zone_size)))
        r0_i = max(0, int(math.floor((p_ymin - ymin) / zone_size)))
        r1_i = min(rows - 1, int(math.floor((p_ymax - ymin) / zone_size)))
        na, nb, nc = nat_plane
        da, db, dc = des_plane
        for r in range(r0_i, r1_i + 1):
            y0 = ymin + r * zone_size
            y1 = y0 + zone_size
            need_y_lo = r > 0 and p_ymin < y0
            need_y_hi = r < rows - 1 and p_ymax > y1
            for c in range(c0_i, c1_i + 1):
                x0 = xmin + c * zone_size
                x1 = x0 + zone_size
                part = polygon
                if c > 0 and p_xmin < x0:
                    part = clip_ring_halfplane(part, 1.0, 0.0, -x0)
                if c < cols - 1 and p_xmax > x1 and len(part) >= 3:
                    part = clip_ring_halfplane(part, -1.0, 0.0, x1)
                if need_y_lo and len(part) >= 3:
                    part = clip_ring_halfplane(part, 0.0, 1.0, -y0)
                if need_y_hi and len(part) >= 3:
                    part = clip_ring_halfplane(part, 0.0, -1.0, y1)
                if len(part) < 3:
                    continue
                x0_v, y0_v = float(part[0, 0]), float(part[0, 1])
                p1 = part[1:-1]
                p2 = part[2:]
                areas = 0.5 * ((p1[:, 0] - x0_v) * (p2[:, 1] - y0_v) - (p2[:, 0] - x0_v) * (p1[:, 1] - y0_v))
                total_a = float(areas.sum())
                if total_a == 0.0 or not math.isfinite(total_a):
                    continue
                if total_a < 0.0:
                    areas = -areas
                nz = areas != 0.0
                if not nz.any():
                    continue
                k = int(nz.sum())
                p_nat = part[:, 0] * na + part[:, 1] * nb + nc
                p_des = part[:, 0] * da + part[:, 1] * db + dc
                sub_xy = np.empty((k, 3, 2), dtype=float)
                sub_xy[:, 0, 0] = x0_v - xmin
                sub_xy[:, 0, 1] = y0_v - ymin
                sub_xy[:, 1, 0] = p1[nz, 0] - xmin
                sub_xy[:, 1, 1] = p1[nz, 1] - ymin
                sub_xy[:, 2, 0] = p2[nz, 0] - xmin
                sub_xy[:, 2, 1] = p2[nz, 1] - ymin
                sub_zn = np.empty((k, 3), dtype=float)
                sub_zn[:, 0] = p_nat[0]
                sub_zn[:, 1] = p_nat[1:-1][nz]
                sub_zn[:, 2] = p_nat[2:][nz]
                sub_zd = np.empty((k, 3), dtype=float)
                sub_zd[:, 0] = p_des[0]
                sub_zd[:, 1] = p_des[1:-1][nz]
                sub_zd[:, 2] = p_des[2:][nz]
                cell_chunks.append(np.full(k, r * cols + c, dtype=np.int64))
                xy_chunks.append(sub_xy)
                zn_chunks.append(sub_zn)
                zd_chunks.append(sub_zd)
                area_chunks.append(sign * areas[nz])

    if cell_chunks:
        all_cells = np.concatenate(cell_chunks)
        all_xy = np.concatenate(xy_chunks, axis=0)
        all_zn = np.concatenate(zn_chunks, axis=0)
        all_zd = np.concatenate(zd_chunks, axis=0)
        all_areas = np.concatenate(area_chunks)
    else:
        all_cells = np.empty(0, dtype=np.int64)
        all_xy = np.empty((0, 3, 2), dtype=float)
        all_zn = np.empty((0, 3), dtype=float)
        all_zd = np.empty((0, 3), dtype=float)
        all_areas = np.empty(0, dtype=float)

    return _HaulGrid(
        zone_size=zone_size, rows=rows, cols=cols,
        ox=ox, oy=oy, xmin=xmin, ymin=ymin, xmax=xmax, ymax=ymax,
        cell_idx=all_cells, xy_rel=all_xy, z_nat=all_zn, z_des=all_zd, signed_area=all_areas,
    )


def _accumulate_moments(grid: _HaulGrid, dh: np.ndarray) -> np.ndarray:
    """向量化精确积分每格的 (挖 ∫h, ∫x_rel·h, ∫y_rel·h, 填 ∫h, ∫x_rel·h, ∫y_rel·h)。"""
    n_cells = grid.rows * grid.cols
    acc = np.zeros((n_cells, 6), dtype=float)
    if not len(grid.cell_idx):
        return acc
    if not np.all(np.isfinite(dh)):
        raise ValueError("计算范围内存在非有限高差，无法调配")

    pos = dh > 0.0
    neg = dh < 0.0
    has_pos = pos.any(axis=1)
    has_neg = neg.any(axis=1)
    pure_cut = has_pos & ~has_neg
    pure_fill = has_neg & ~has_pos
    mixed = has_pos & has_neg

    if pure_cut.any():
        idx = np.flatnonzero(pure_cut)
        a = grid.signed_area[idx]
        h = dh[idx]
        p = grid.xy_rel[idx]
        c = grid.cell_idx[idx]
        sum_h = h[:, 0] + h[:, 1] + h[:, 2]
        x = p[:, :, 0]
        y = p[:, :, 1]
        a12 = a / 12.0
        vol = a * (sum_h / 3.0)
        mx = a12 * (x[:, 0] * h[:, 0] + x[:, 1] * h[:, 1] + x[:, 2] * h[:, 2] + (x[:, 0] + x[:, 1] + x[:, 2]) * sum_h)
        my = a12 * (y[:, 0] * h[:, 0] + y[:, 1] * h[:, 1] + y[:, 2] * h[:, 2] + (y[:, 0] + y[:, 1] + y[:, 2]) * sum_h)
        acc[:, 0] += np.bincount(c, weights=vol, minlength=n_cells)
        acc[:, 1] += np.bincount(c, weights=mx, minlength=n_cells)
        acc[:, 2] += np.bincount(c, weights=my, minlength=n_cells)

    if pure_fill.any():
        idx = np.flatnonzero(pure_fill)
        a = grid.signed_area[idx]
        h = -dh[idx]
        p = grid.xy_rel[idx]
        c = grid.cell_idx[idx]
        sum_h = h[:, 0] + h[:, 1] + h[:, 2]
        x = p[:, :, 0]
        y = p[:, :, 1]
        a12 = a / 12.0
        vol = a * (sum_h / 3.0)
        mx = a12 * (x[:, 0] * h[:, 0] + x[:, 1] * h[:, 1] + x[:, 2] * h[:, 2] + (x[:, 0] + x[:, 1] + x[:, 2]) * sum_h)
        my = a12 * (y[:, 0] * h[:, 0] + y[:, 1] * h[:, 1] + y[:, 2] * h[:, 2] + (y[:, 0] + y[:, 1] + y[:, 2]) * sum_h)
        acc[:, 3] += np.bincount(c, weights=vol, minlength=n_cells)
        acc[:, 4] += np.bincount(c, weights=mx, minlength=n_cells)
        acc[:, 5] += np.bincount(c, weights=my, minlength=n_cells)

    if mixed.any():
        idx = np.flatnonzero(mixed)
        a = grid.signed_area[idx]
        h = dh[idx]
        p = grid.xy_rel[idx]
        c = grid.cell_idx[idx]
        m_pos = pos[idx]
        m_neg = neg[idx]
        solo_is_cut = m_pos.sum(axis=1) == 1
        solo_idx = np.where(solo_is_cut, np.argmax(m_pos, axis=1), np.argmax(m_neg, axis=1))
        a_idx = (solo_idx + 1) % 3
        b_idx = (solo_idx + 2) % 3
        row_ids = np.arange(len(idx))

        p_solo = p[row_ids, solo_idx]
        p_a = p[row_ids, a_idx]
        p_b = p[row_ids, b_idx]
        h_solo = h[row_ids, solo_idx]
        h_a = h[row_ids, a_idx]
        h_b = h[row_ids, b_idx]

        denom_a = h_solo - h_a
        denom_b = h_solo - h_b
        t_a = np.clip(h_solo / denom_a, 0.0, 1.0)
        s_a = np.clip(-h_a / denom_a, 0.0, 1.0)
        t_b = np.clip(h_solo / denom_b, 0.0, 1.0)
        s_b = np.clip(-h_b / denom_b, 0.0, 1.0)

        q_a = np.where((h_a == 0.0)[:, None], p_a, p_solo + t_a[:, None] * (p_a - p_solo))
        q_b = np.where((h_b == 0.0)[:, None], p_b, p_solo + t_b[:, None] * (p_b - p_solo))

        abs_s = np.abs(h_solo)
        abs_a = np.abs(h_a)
        abs_b = np.abs(h_b)

        a_solo = a * (t_a * t_b)
        v_solo = a_solo * (abs_s / 3.0)
        a_solo_12 = (a_solo / 12.0) * abs_s
        mx_solo = a_solo_12 * (2.0 * p_solo[:, 0] + q_a[:, 0] + q_b[:, 0])
        my_solo = a_solo_12 * (2.0 * p_solo[:, 1] + q_a[:, 1] + q_b[:, 1])

        a1 = a * s_a
        a2 = a * (t_a * s_b)
        sum_ab = abs_a + abs_b
        v_quad = (a1 * sum_ab + a2 * abs_b) / 3.0
        a1_12 = a1 / 12.0
        a2_12 = (a2 / 12.0) * abs_b
        mx_quad = (
            a1_12 * (p_a[:, 0] * abs_a + p_b[:, 0] * abs_b + (q_a[:, 0] + p_a[:, 0] + p_b[:, 0]) * sum_ab)
            + a2_12 * (q_a[:, 0] + 2.0 * p_b[:, 0] + q_b[:, 0])
        )
        my_quad = (
            a1_12 * (p_a[:, 1] * abs_a + p_b[:, 1] * abs_b + (q_a[:, 1] + p_a[:, 1] + p_b[:, 1]) * sum_ab)
            + a2_12 * (q_a[:, 1] + 2.0 * p_b[:, 1] + q_b[:, 1])
        )

        acc[:, 0] += np.bincount(c, weights=np.where(solo_is_cut, v_solo, v_quad), minlength=n_cells)
        acc[:, 1] += np.bincount(c, weights=np.where(solo_is_cut, mx_solo, mx_quad), minlength=n_cells)
        acc[:, 2] += np.bincount(c, weights=np.where(solo_is_cut, my_solo, my_quad), minlength=n_cells)
        acc[:, 3] += np.bincount(c, weights=np.where(solo_is_cut, v_quad, v_solo), minlength=n_cells)
        acc[:, 4] += np.bincount(c, weights=np.where(solo_is_cut, mx_quad, mx_solo), minlength=n_cells)
        acc[:, 5] += np.bincount(c, weights=np.where(solo_is_cut, my_quad, my_solo), minlength=n_cells)

    return acc


def _solve_haul_from_grid(grid: _HaulGrid, dh: np.ndarray, compact: float) -> HaulResult:
    if isinstance(compact, bool):
        raise ValueError("最终可松性系数 Ks' 必须大于 0")
    try:
        compact = float(compact)
    except (TypeError, ValueError):
        raise ValueError("最终可松性系数 Ks' 必须大于 0") from None
    if not math.isfinite(compact) or compact <= 0:
        raise ValueError("最终可松性系数 Ks' 必须大于 0")

    acc = _accumulate_moments(grid, dh)
    rows, cols = grid.rows, grid.cols
    zone_size = grid.zone_size
    ox, oy = grid.ox, grid.oy
    xmin, ymin = grid.xmin, grid.ymin
    span_x = max(grid.xmax - xmin, 0.0)
    span_y = max(grid.ymax - ymin, 0.0)

    result = HaulResult(zone_size=zone_size, compact=compact)
    cut_rel_centers: Dict[str, XY] = {}
    fill_rel_centers: Dict[str, XY] = {}

    for r in range(rows):
        ly0 = r * zone_size
        ly1 = max(ly0 + zone_size, span_y) if r == rows - 1 else (ly0 + zone_size)
        for c in range(cols):
            cut_raw, cmx, cmy, fill_raw, fmx, fmy = acc[r * cols + c]
            cut = float(cut_raw) if (math.isfinite(cut_raw) and cut_raw > 0.0) else 0.0
            fill = float(fill_raw) if (math.isfinite(fill_raw) and fill_raw > 0.0) else 0.0
            need = fill / compact
            if cut <= MIN_MOVE and fill <= MIN_MOVE and need <= MIN_MOVE:
                continue
            lx0 = c * zone_size
            lx1 = max(lx0 + zone_size, span_x) if c == cols - 1 else (lx0 + zone_size)
            x0, y0 = xmin + lx0 + ox, ymin + ly0 + oy
            zone = HaulZone(_zone_name(r, c), r, c, (x0, y0, x0 + zone_size, y0 + zone_size), cut, fill)
            zone.local = min(cut, need)
            zone.supply = cut - zone.local
            zone.demand = need - zone.local
            if cut > 0.0 and (cut > MIN_MOVE or zone.supply > MIN_MOVE):
                cx = cmx / cut
                cy = cmy / cut
                cx = min(max(cx, lx0), lx1) if math.isfinite(cx) else 0.5 * (lx0 + lx1)
                cy = min(max(cy, ly0), ly1) if math.isfinite(cy) else 0.5 * (ly0 + ly1)
                cut_rel_centers[zone.name] = (cx, cy)
                zone.cut_center = (xmin + cx + ox, ymin + cy + oy)
            if fill > 0.0 and (fill > MIN_MOVE or zone.demand > MIN_MOVE):
                fx = fmx / fill
                fy = fmy / fill
                fx = min(max(fx, lx0), lx1) if math.isfinite(fx) else 0.5 * (lx0 + lx1)
                fy = min(max(fy, ly0), ly1) if math.isfinite(fy) else 0.5 * (ly0 + ly1)
                fill_rel_centers[zone.name] = (fx, fy)
                zone.fill_center = (xmin + fx + ox, ymin + fy + oy)
            result.zones.append(zone)

    sources = [z for z in result.zones if z.supply > MIN_MOVE]
    sinks = [z for z in result.zones if z.demand > MIN_MOVE]
    supply = np.array([z.supply for z in sources], dtype=float)
    demand = np.array([z.demand for z in sinks], dtype=float)
    moved = np.zeros((len(sources), len(sinks)), dtype=float)
    if sources and sinks:
        src_xy = np.array([cut_rel_centers[s.name] for s in sources], dtype=float)
        dst_xy = np.array([fill_rel_centers[t.name] for t in sinks], dtype=float)
        distance = np.hypot(src_xy[:, 0:1] - dst_xy[None, :, 0], src_xy[:, 1:2] - dst_xy[None, :, 1])
        moved = _transport(supply, demand, distance)
        # 丢弃 <= MIN_MOVE 的微尘调配后再计算余土/借土，确保各区严格守恒
        moved = np.where(moved > MIN_MOVE, moved, 0.0)
        for i, s in enumerate(sources):
            for j, t in enumerate(sinks):
                vol = float(moved[i, j])
                if vol > MIN_MOVE:
                    result.moves.append(HaulMove(s.name, t.name, vol, float(distance[i, j])))
    for i, s in enumerate(sources):
        left = max(float(supply[i] - moved[i].sum()) if sinks else float(supply[i]), 0.0)
        if left > MIN_MOVE:
            result.moves.append(HaulMove(s.name, WASTE, left, 0.0))
            result.waste += left
    for j, t in enumerate(sinks):
        short = max(float(demand[j] - moved[:, j].sum()) if sources else float(demand[j]), 0.0)
        if short > MIN_MOVE:
            result.moves.append(HaulMove(BORROW, t.name, short, 0.0))
            result.borrow += short
    return result


def run_haul(calculator: TINEarthworkCalculator, zone_size: float, compact: float = 1.0) -> HaulResult:
    """按方格调配区求最小运输量的调配方案（calculator 须已完成计算）。"""
    grid = prepare_haul_grid(calculator, zone_size)
    return grid.solve_current(compact)


def _transport(supply: np.ndarray, demand: np.ndarray, distance: np.ndarray) -> np.ndarray:
    """运输问题：场内调运量取最大（= min(总供, 总需)），在此前提下运量×运距最小。"""
    from scipy.optimize import linprog
    from scipy.sparse import csc_matrix

    supply = np.asarray(supply, dtype=float)
    demand = np.asarray(demand, dtype=float)
    distance = np.asarray(distance, dtype=float)
    if distance.ndim != 2:
        raise ValueError("运距矩阵必须是二维数组")
    m, n = distance.shape
    if supply.shape != (m,) or demand.shape != (n,):
        raise ValueError("供需向量尺寸与运距矩阵不匹配")
    if m == 0 or n == 0:
        return np.zeros((m, n), dtype=float)
    if not (np.all(np.isfinite(supply)) and np.all(np.isfinite(demand)) and np.all(np.isfinite(distance))):
        raise ValueError("供需量或运距包含无效数值")
    if np.any(supply < 0) or np.any(demand < 0) or np.any(distance < 0):
        raise ValueError("供需量与运距不能为负数")

    s_sum = math.fsum(supply)
    d_sum = math.fsum(demand)
    if s_sum <= 0.0 or d_sum <= 0.0:
        return np.zeros((m, n), dtype=float)

    # 单源或单汇：按运距升序贪心分配即为严格全局最优，免除 LP 求解开销与容差漂移
    if m == 1:
        moved = np.zeros((1, n), dtype=float)
        rem = float(supply[0])
        for j in np.argsort(distance[0], kind="mergesort"):
            if rem <= 0.0:
                break
            take = min(rem, float(demand[j]))
            if take > 0.0:
                moved[0, j] = take
                rem -= take
        return moved
    if n == 1:
        moved = np.zeros((m, 1), dtype=float)
        rem = float(demand[0])
        for i in np.argsort(distance[:, 0], kind="mergesort"):
            if rem <= 0.0:
                break
            take = min(float(supply[i]), rem)
            if take > 0.0:
                moved[i, 0] = take
                rem -= take
        return moved

    # 按总量与最大运距归一化，并用精确和决定等式/不等式侧，消除稠密冗余行与浮点舍入不可行
    vol_scale = max(s_sum, d_sum)
    supply_s = supply / vol_scale
    demand_s = demand / vol_scale
    num_vars = m * n
    cols_idx = np.arange(num_vars)
    ones = np.ones(num_vars, dtype=float)
    mat_s = csc_matrix((ones, (np.repeat(np.arange(m), n), cols_idx)), shape=(m, num_vars))
    mat_t = csc_matrix((ones, (np.tile(np.arange(n), m), cols_idx)), shape=(n, num_vars))
    if s_sum <= d_sum:
        a_eq, b_eq, a_ub, b_ub = mat_s, supply_s, mat_t, demand_s
    else:
        a_eq, b_eq, a_ub, b_ub = mat_t, demand_s, mat_s, supply_s
    eq_sum = math.fsum(b_eq)
    ub_sum = math.fsum(b_ub)
    if eq_sum > ub_sum and eq_sum > 0.0:
        b_eq = b_eq * (ub_sum / eq_sum)

    dist_scale = max(float(distance.max()), 1.0)
    cost = distance.ravel() / dist_scale
    solution = linprog(cost, A_ub=a_ub, b_ub=b_ub, A_eq=a_eq, b_eq=b_eq, bounds=(0.0, None), method="highs")
    if not solution.success and abs(s_sum - d_sum) <= 1e-6 * vol_scale:
        # 供需近乎相等时的极端浮点容差保护：略微收紧等式右侧，确保严格满足双边上限
        solution = linprog(cost, A_ub=a_ub, b_ub=b_ub, A_eq=a_eq, b_eq=b_eq * (1.0 - 1e-12),
                           bounds=(0.0, None), method="highs")
    if not solution.success:
        solution = linprog(cost, A_ub=a_ub, b_ub=b_ub, A_eq=a_eq, b_eq=b_eq * (1.0 - 1e-10),
                           bounds=(0.0, None), method="highs", options={"presolve": False})
    if not solution.success or solution.x is None:
        raise ValueError(f"调配方案求解失败：{solution.message}")
    moved = np.clip(solution.x.reshape(m, n) * vol_scale, 0.0, None)
    # 严格裁剪至供需上界，防止大方量下 HiGHS 容差引起行/列和微超供需而破坏质量守恒
    row_sums = moved.sum(axis=1)
    over_r = row_sums > supply
    if over_r.any():
        moved[over_r] *= (supply[over_r] / row_sums[over_r])[:, None]
    col_sums = moved.sum(axis=0)
    over_c = col_sums > demand
    if over_c.any():
        moved[:, over_c] *= (demand[over_c] / col_sums[over_c])[None, :]
    return moved


def haul_rows(result: HaulResult) -> Tuple[List[list], List[list]]:
    """(调配区表, 调配方案表)，用于界面和 Excel。"""
    zones = [[z.name, round(z.cut, 3), round(z.fill, 3), round(z.local, 3), round(z.supply, 3), round(z.demand, 3),
              "" if z.cut_center is None else f"{z.cut_center[0]:.2f}, {z.cut_center[1]:.2f}",
              "" if z.fill_center is None else f"{z.fill_center[0]:.2f}, {z.fill_center[1]:.2f}"]
             for z in result.zones]
    moves = [[m.source, m.target, round(m.volume, 3), round(m.distance, 2) if m.distance else "",
              round(m.work, 1) if m.distance else ""] for m in result.moves]
    return zones, moves


ZONE_HEADERS = ["调配区", "挖方(m³)", "填方(m³)", "区内平衡(自然方)", "可调出(自然方)", "需调入(自然方)",
                "挖方重心 X, Y", "填方重心 X, Y"]
MOVE_HEADERS = ["从", "到", "调运量(自然方 m³)", "运距(m)", "运输量(m³·m)"]


def export_haul_excel(result: HaulResult, filepath: str, project_name: str = "") -> None:
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Font

    from utils.fileio import atomic_write_bytes

    wb = Workbook()
    ws = wb.active
    ws.title = "土方调配"
    ws.append([f"{project_name} 土方调配".strip()])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([f"调配区边长 {result.zone_size:g} m，最终可松性系数 Ks' = {result.compact:g}；"
               f"场内调运 {result.hauled:.2f} m³，总运输量 {result.work:.1f} m³·m，平均运距 {result.average_distance:.2f} m；"
               f"余土外运 {result.waste:.2f} m³，外部借土 {result.borrow:.2f} m³（均为自然方）"])
    ws.append([])
    zones, moves = haul_rows(result)
    ws.append(MOVE_HEADERS)
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for row in moves:
        ws.append(row)
    ws.append([])
    ws.append(ZONE_HEADERS)
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for row in zones:
        ws.append(row)
    for column, width in zip("ABCDEFGH", (10, 10, 18, 16, 16, 16, 24, 24)):
        ws.column_dimensions[column].width = width
    with io.BytesIO() as buffer:
        wb.save(buffer)
        with buffer.getbuffer() as view:
            atomic_write_bytes(filepath, view, create_parents=False)


def zone_grid(result: HaulResult) -> List[Tuple[str, Tuple[float, float, float, float]]]:
    return [(z.name, z.bounds) for z in result.zones]


def moves_between_zones(result: HaulResult) -> List[Tuple[XY, XY, float]]:
    """场内调运的箭头：(起点, 终点, 方量)。"""
    zone_map = {z.name: z for z in result.zones}
    out = []
    for move in result.moves:
        if move.target == WASTE or move.source == BORROW:
            continue
        src = zone_map.get(move.source)
        dst = zone_map.get(move.target)
        if src is not None and dst is not None and src.cut_center is not None and dst.fill_center is not None:
            out.append((src.cut_center, dst.fill_center, move.volume))
    return out


def check_balance(result: HaulResult) -> Dict[str, float]:
    """守恒检查：各区挖方 = 区内平衡 + 调出 + 弃土；填方需要 = 区内平衡 + 调入 + 借土。"""
    sent_by: Dict[str, float] = {}
    recv_by: Dict[str, float] = {}
    for move in result.moves:
        sent_by[move.source] = sent_by.get(move.source, 0.0) + move.volume
        recv_by[move.target] = recv_by.get(move.target, 0.0) + move.volume
    out = {}
    for zone in result.zones:
        sent = sent_by.get(zone.name, 0.0)
        received = recv_by.get(zone.name, 0.0)
        out[zone.name] = max(abs(zone.cut - zone.local - sent), abs(zone.fill / result.compact - zone.local - received))
    return out


def summary_text(result: HaulResult) -> str:
    return (f"场内调运 {result.hauled:.2f} m³，总运输量 {result.work:.1f} m³·m，平均运距 {result.average_distance:.2f} m；"
            f"余土外运 {result.waste:.2f} m³，外部借土 {result.borrow:.2f} m³")
