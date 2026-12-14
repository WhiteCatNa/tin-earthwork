"""
方格网法校核。

在计算范围上铺正方形方格网，角点的地面高程和设计（或后期）高程由三角网线性插值；
每个方格沿左下—右上对角线分成两个三角形（三角棱柱体法），按与 TIN 法相同的方式
精确裁剪、按零线分割挖填。计算范围与 TIN 法一致：计算边界 ∩ 测点覆盖范围。
测区外的角点按最近三角形的平面外推取值，只用来确定方格内的插值，测区外部分不计方量。
方格网只在角点取样，结果与 TIN 法的差异反映了取样密度的影响，用来互相校核。
"""
import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np

from core import parallel
from core.calculator import CalculationResult, SurveyPoint, TINEarthworkCalculator
from core.geometry import normalize_ring, points_in_ring, ring_self_intersects, rings_overlap, signed_area
from core.overlay import clip_convex

XY = Tuple[float, float]

# 方格数上限，防止边长填得过小导致长时间计算
MAX_GRID_CELLS = 200_000
# 方格网计入面积低于 TIN 计算面积的该比例时提示
GRID_COVERAGE_WARN_RATIO = 0.995


@dataclass
class GridCorner:
    name: str          # “行-列”，从左下角起算
    row: int
    col: int
    x: float
    y: float
    natural: float     # 地面（前期）高程
    design: float      # 设计（后期）高程
    extrapolated: bool = False   # 位于测点覆盖范围外，按最近三角形平面外推

    @property
    def valid(self) -> bool:
        return math.isfinite(self.natural) and math.isfinite(self.design)

    @property
    def height(self) -> float:
        """施工高度 = 地面 − 设计，正为挖、负为填。"""
        return self.natural - self.design


@dataclass
class GridCell:
    name: str
    row: int
    col: int
    corners: Tuple[str, str, str, str]  # 左下、右下、右上、左上
    area: float = 0.0                   # 计算边界内的面积
    cut: float = 0.0
    fill: float = 0.0
    clipped: bool = False               # 被计算边界裁剪

    @property
    def net(self) -> float:
        return self.cut - self.fill


@dataclass
class GridCheckResult:
    spacing: float
    origin: XY
    rows: int
    cols: int
    corners: List[GridCorner] = field(default_factory=list)
    cells: List[GridCell] = field(default_factory=list)   # 只含面积大于 0 的方格
    total_cut: float = 0.0
    total_fill: float = 0.0
    computed_area: float = 0.0
    skipped_cells: int = 0     # 角点无法取值而未计入的方格
    warnings: List[str] = field(default_factory=list)
    mesh_result: Optional[CalculationResult] = None      # 方格三角形的逐个计算结果

    @property
    def net_volume(self) -> float:
        return self.total_cut - self.total_fill

    def comparison(self, tin: CalculationResult) -> List[Tuple[str, float, float, float, Optional[float]]]:
        """[(项目, TIN 法, 方格网法, 差值, 相对差 %)]；TIN 值接近 0 时相对差为 None。"""
        rows = []
        for label, tin_value, grid_value in (
            ("挖方", tin.total_cut, self.total_cut),
            ("填方", tin.total_fill, self.total_fill),
            ("挖填差值", tin.net_volume, self.net_volume),
            ("计算面积", tin.computed_area, self.computed_area),
        ):
            diff = grid_value - tin_value
            relative = diff / abs(tin_value) * 100 if abs(tin_value) > 1e-6 else None
            rows.append((label, tin_value, grid_value, diff, relative))
        return rows


def suggest_spacing(width: float, height: float) -> float:
    """按场地尺寸建议边长：常用 5/10/20/50 m，方格数控制在约 2500 个以内。"""
    width = float(width)
    height = float(height)
    if not (math.isfinite(width) and math.isfinite(height)):
        return 200.0
    width = max(width, 0.0)
    height = max(height, 0.0)
    for spacing in (5.0, 10.0, 20.0, 50.0, 100.0):
        if math.ceil(width / spacing) * math.ceil(height / spacing) <= 2500:
            return spacing
    return 200.0


def _poly_area_local(poly: List[XY]) -> float:
    """局部坐标多边形有向面积（首顶点扇形剖分，无大坐标相消误差）。"""
    n = len(poly)
    if n < 3:
        return 0.0
    x0, y0 = poly[0]
    dx1, dy1 = poly[1][0] - x0, poly[1][1] - y0
    total = 0.0
    for i in range(2, n):
        dx2, dy2 = poly[i][0] - x0, poly[i][1] - y0
        total += dx1 * dy2 - dx2 * dy1
        dx1, dy1 = dx2, dy2
    return total * 0.5


def _clip_halfplane(poly: List[XY], ax: float, ay: float, ex: float, ey: float) -> List[XY]:
    """Sutherland–Hodgman 单半平面裁剪，保留 ex*(y - ay) - ey*(x - ax) >= 0 的一侧。"""
    if not poly or (ex == 0.0 and ey == 0.0):
        return list(poly) if poly else []
    out: List[XY] = []
    px, py = poly[-1]
    prev_side = ex * (py - ay) - ey * (px - ax)
    for cx, cy in poly:
        side = ex * (cy - ay) - ey * (cx - ax)
        if side >= 0.0:
            if prev_side < 0.0 and side > 0.0:
                t = prev_side / (prev_side - side)
                if t < 0.0:
                    t = 0.0
                elif t > 1.0:
                    t = 1.0
                out.append((px + t * (cx - px), py + t * (cy - py)))
            out.append((cx, cy))
        elif prev_side > 0.0:
            t = prev_side / (prev_side - side)
            if t < 0.0:
                t = 0.0
            elif t > 1.0:
                t = 1.0
            out.append((px + t * (cx - px), py + t * (cy - py)))
        px, py, prev_side = cx, cy, side
    return out


def _is_convex_ccw(poly: List[XY]) -> bool:
    """判断局部坐标多边形是否为严格正向（逆时针）凸多边形。"""
    n = len(poly)
    if n < 3 or _poly_area_local(poly) <= 0.0:
        return False
    for i in range(n):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n]
        cx, cy = poly[(i + 2) % n]
        if (bx - ax) * (cy - by) - (by - ay) * (cx - bx) < 0.0:
            return False
    return True


def _subtract_convex_polygon(subject: List[XY], convex_ccw: List[XY], area_tol: float) -> List[List[XY]]:
    """把 subject \\ convex_ccw 分解为两两不相交的多边形片（逐边半平面切分）。"""
    rem = subject
    pieces: List[List[XY]] = []
    count = len(convex_ccw)
    for i in range(count):
        if len(rem) < 3:
            break
        ax, ay = convex_ccw[i]
        bx, by = convex_ccw[(i + 1) % count]
        ex, ey = bx - ax, by - ay
        if ex == 0.0 and ey == 0.0:
            continue
        outside = _clip_halfplane(rem, ax, ay, -ex, -ey)
        if len(outside) >= 3 and abs(_poly_area_local(outside)) > area_tol:
            pieces.append(outside)
        rem = _clip_halfplane(rem, ax, ay, ex, ey)
    return pieces


def _triangulate_simple_ccw(poly: List[XY], area_tol: float) -> List[List[XY]]:
    """简单逆时针多边形耳切三角剖分，用于把凹挖空区拆成互不重叠的凸三角形。"""
    dedup: List[XY] = []
    for pt in poly:
        if not dedup or dedup[-1] != pt:
            dedup.append(pt)
    if len(dedup) >= 2 and dedup[0] == dedup[-1]:
        dedup.pop()
    if len(dedup) < 3:
        return []
    # 剔除共线冗余顶点，避免耳切陷入零面积耳
    cleaned: List[XY] = []
    n = len(dedup)
    for i in range(n):
        prev_pt = dedup[(i - 1) % n]
        curr_pt = dedup[i]
        next_pt = dedup[(i + 1) % n]
        cross = (curr_pt[0] - prev_pt[0]) * (next_pt[1] - curr_pt[1]) - (
            curr_pt[1] - prev_pt[1]
        ) * (next_pt[0] - curr_pt[0])
        if abs(cross) <= area_tol:
            continue
        cleaned.append(curr_pt)
    verts = cleaned
    if len(verts) < 3:
        return []
    if len(verts) == 3:
        return [verts] if _poly_area_local(verts) > area_tol else []

    triangles: List[List[XY]] = []
    guard = len(verts) * len(verts) + 16
    while len(verts) > 3 and guard > 0:
        guard -= 1
        m = len(verts)
        ear_found = False
        for i in range(m):
            a = verts[(i - 1) % m]
            b = verts[i]
            c = verts[(i + 1) % m]
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if cross <= 0.0:
                continue
            abx, aby = b[0] - a[0], b[1] - a[1]
            bcx, bcy = c[0] - b[0], c[1] - b[1]
            cax, cay = a[0] - c[0], a[1] - c[1]
            contains_other = False
            for j in range(m):
                if j == i or j == (i - 1) % m or j == (i + 1) % m:
                    continue
                px, py = verts[j]
                if (px, py) == a or (px, py) == b or (px, py) == c:
                    continue
                if (
                    abx * (py - a[1]) - aby * (px - a[0]) >= 0.0
                    and bcx * (py - b[1]) - bcy * (px - b[0]) >= 0.0
                    and cax * (py - c[1]) - cay * (px - c[0]) >= 0.0
                ):
                    contains_other = True
                    break
            if contains_other:
                continue
            if cross * 0.5 > area_tol:
                triangles.append([a, b, c])
            verts.pop(i)
            ear_found = True
            break
        if not ear_found:
            break
    if len(verts) == 3 and _poly_area_local(verts) > area_tol:
        triangles.append(verts)
    return triangles


def _subtract_polygon_local(pieces: List[List[XY]], hole_ccw: List[XY], area_tol: float) -> List[List[XY]]:
    """从一组局部多边形中精确扣除一个（可凹）逆时针挖空区，返回互不重叠的剩余多边形片。"""
    if not pieces or len(hole_ccw) < 3:
        return pieces
    if _is_convex_ccw(hole_ccw):
        convex_parts = [hole_ccw]
    else:
        convex_parts = _triangulate_simple_ccw(hole_ccw, area_tol)
        if not convex_parts:
            return pieces
    current = pieces
    for part in convex_parts:
        next_pieces: List[List[XY]] = []
        for poly in current:
            next_pieces.extend(_subtract_convex_polygon(poly, part, area_tol))
        current = next_pieces
        if not current:
            break
    return current


def _clip_convex_local(subject: List[XY], clip_ccw: List[XY], origin: XY) -> List[XY]:
    """在以 origin 为原点的局部坐标系中执行凸裁剪，消除 CGCS2000 大坐标舍入误差。"""
    if len(subject) < 3 or len(clip_ccw) < 3:
        return []
    ox, oy = origin
    local_sub = [(float(x) - ox, float(y) - oy) for x, y in subject]
    local_clip = [(float(x) - ox, float(y) - oy) for x, y in clip_ccw]
    if _poly_area_local(local_clip) < 0.0:
        local_clip.reverse()
    all_inside = True
    n_clip = len(local_clip)
    for i in range(n_clip):
        ax, ay = local_clip[i]
        bx, by = local_clip[(i + 1) % n_clip]
        ex, ey = bx - ax, by - ay
        if ex == 0.0 and ey == 0.0:
            continue
        for px, py in local_sub:
            if ex * (py - ay) - ey * (px - ax) < 0.0:
                all_inside = False
                break
        if not all_inside:
            break
    if all_inside:
        return [(float(x), float(y)) for x, y in subject]
    clipped = clip_convex(local_sub, local_clip)
    return [(x + ox, y + oy) for x, y in clipped]


def grid_region(calculator: TINEarthworkCalculator) -> List[XY]:
    """方格网的计算范围：计算边界 ∩ 测点覆盖范围，与 TIN 法实际计算的范围一致。"""
    coverage = calculator.coverage_polygon()
    if len(coverage) < 3:
        return []
    if not calculator.boundary_polygon:
        return coverage
    boundary = [(float(x), float(y)) for x, y in calculator.boundary_polygon]
    return _clip_convex_local(boundary, coverage, calculator.origin)


def _excluded_areas(calculator: TINEarthworkCalculator, region: List[XY]) -> List[List[XY]]:
    """TIN 法不计方量的区域（挖空区、剔除的长边三角形），裁剪到方格网计算范围以内。

    挖空区在计算边界之内，与凸的测点覆盖范围求交即可；剔除的三角形是凸的，用它去裁剪计算范围。
    全部在局部坐标系下裁剪，且当长边三角形与挖空区重叠时先扣除挖空区，防止双重扣减。
    """
    has_holes = bool(calculator.holes)
    has_trimmed = not calculator.compare_points and bool(calculator.trimmed_triangles)
    if not has_holes and not has_trimmed:
        return []
    ox, oy = calculator.origin
    region_local = [(float(x) - ox, float(y) - oy) for x, y in region]
    if len(region_local) < 3:
        return []
    rxmin = min(x for x, _ in region_local)
    rxmax = max(x for x, _ in region_local)
    rymin = min(y for _, y in region_local)
    rymax = max(y for _, y in region_local)
    extent = max(rxmax - rxmin, rymax - rymin, 1.0)
    area_tol = (extent * 1e-9) * extent * 1e-3

    areas_local: List[List[XY]] = []
    hole_entries: List[Tuple[float, float, float, float, List[XY], np.ndarray]] = []
    if has_holes:
        coverage = calculator.coverage_polygon()
        if len(coverage) >= 3:
            cov_local = [(float(x) - ox, float(y) - oy) for x, y in coverage]
            if _poly_area_local(cov_local) < 0.0:
                cov_local.reverse()
            for hole in calculator.holes:
                h_ring = normalize_ring(hole)
                if len(h_ring) < 3:
                    continue
                h_local = [(float(x) - ox, float(y) - oy) for x, y in h_ring.tolist()]
                clipped_hole = clip_convex(h_local, cov_local)
                if len(clipped_hole) < 3 or abs(_poly_area_local(clipped_hole)) <= area_tol:
                    continue
                if _poly_area_local(clipped_hole) < 0.0:
                    clipped_hole.reverse()
                areas_local.append(clipped_hole)
                if has_trimmed:
                    h_arr = np.asarray(clipped_hole, dtype=float)
                    hole_entries.append((
                        float(h_arr[:, 0].min()),
                        float(h_arr[:, 0].max()),
                        float(h_arr[:, 1].min()),
                        float(h_arr[:, 1].max()),
                        clipped_hole,
                        h_arr,
                    ))

    if has_trimmed:
        for tri in calculator.trimmed_triangles:
            tri_ring = normalize_ring(tri)
            if len(tri_ring) < 3:
                continue
            tri_local = [(float(x) - ox, float(y) - oy) for x, y in tri_ring.tolist()]
            txmin = min(p[0] for p in tri_local)
            txmax = max(p[0] for p in tri_local)
            if txmax < rxmin or txmin > rxmax:
                continue
            tymin = min(p[1] for p in tri_local)
            tymax = max(p[1] for p in tri_local)
            if tymax < rymin or tymin > rymax:
                continue
            clipped_tri = clip_convex(region_local, tri_local)
            if len(clipped_tri) < 3 or abs(_poly_area_local(clipped_tri)) <= area_tol:
                continue
            if not hole_entries:
                areas_local.append(clipped_tri)
                continue
            pieces = [clipped_tri]
            tri_arr = np.asarray(clipped_tri, dtype=float)
            cxmin, cxmax = float(tri_arr[:, 0].min()), float(tri_arr[:, 0].max())
            cymin, cymax = float(tri_arr[:, 1].min()), float(tri_arr[:, 1].max())
            for hxmin, hxmax, hymin, hymax, hole_ccw, hole_arr in hole_entries:
                if hxmax < cxmin or hxmin > cxmax or hymax < cymin or hymin > cymax:
                    continue
                if not rings_overlap(tri_arr, hole_arr):
                    continue
                pieces = _subtract_polygon_local(pieces, hole_ccw, area_tol)
                if not pieces:
                    break
            areas_local.extend(pieces)

    return [[(x + ox, y + oy) for x, y in area] for area in areas_local if len(area) >= 3]


def _mark_ring_edge_hits(
    edge_hit: np.ndarray, local_ring: np.ndarray, rows: int, cols: int, spacing: float, eps: float
) -> None:
    """将与多边形边线距离在半格 + eps 内的方格置为 True（O(周长)）。"""
    count = len(local_ring)
    if count < 2:
        return
    ring_list = local_ring.tolist()
    for i in range(count):
        ax, ay = ring_list[i]
        bx, by = ring_list[(i + 1) % count]
        c_lo = math.floor((min(ax, bx) - eps) / spacing)
        c_hi = math.floor((max(ax, bx) + eps) / spacing)
        r_lo = math.floor((min(ay, by) - eps) / spacing)
        r_hi = math.floor((max(ay, by) + eps) / spacing)
        if c_hi < 0 or c_lo >= cols or r_hi < 0 or r_lo >= rows:
            continue
        c0 = max(0, c_lo)
        c1 = min(cols - 1, c_hi)
        r0 = max(0, r_lo)
        r1 = min(rows - 1, r_hi)
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        if length == 0.0:
            edge_hit[r0:r1 + 1, c0:c1 + 1] = True
            continue
        nx, ny = -dy / length, dx / length
        thresh = 0.5 * spacing * (abs(nx) + abs(ny)) + eps
        span_r = r1 - r0 + 1
        span_c = c1 - c0 + 1
        if span_r * span_c <= 4096 or abs(nx) <= 1e-9:
            cx = (np.arange(c0, c1 + 1, dtype=float) + 0.5) * spacing
            cy = (np.arange(r0, r1 + 1, dtype=float) + 0.5) * spacing
            dist = np.abs((cx[None, :] - ax) * nx + (cy[:, None] - ay) * ny)
            edge_hit[r0:r1 + 1, c0:c1 + 1] |= dist <= thresh
        else:
            # 长斜边按行直接解析求命中的列区间，保持 O(周长) 复杂度
            cy = (np.arange(r0, r1 + 1, dtype=float) + 0.5) * spacing
            cx_mid = ax - (cy - ay) * (ny / nx)
            half_x = thresh / abs(nx)
            lo_cols = np.clip(np.floor((cx_mid - half_x) / spacing), c0, c1 + 1).astype(np.int64)
            hi_cols = np.clip(np.ceil((cx_mid + half_x) / spacing), c0 - 1, c1).astype(np.int64)
            for r_idx, lo_c, hi_c in zip(range(r0, r1 + 1), lo_cols.tolist(), hi_cols.tolist()):
                if lo_c <= hi_c:
                    edge_hit[r_idx, lo_c:hi_c + 1] = True


def _cells_touching_or_inside_region(
    ring: np.ndarray,
    x0: float,
    y0: float,
    rows: int,
    cols: int,
    spacing: float,
    complete: np.ndarray,
    clip_ring: Optional[np.ndarray] = None,
) -> np.ndarray:
    """保守筛选与计算范围有交集的方格：边线命中的方格 ∪ 非边线方格中格心落入范围的方格。

    全部在以 (x0, y0) 为原点的局部坐标下进行，避免大坐标系舍入误差，且对边线放宽 eps
    保证不会漏掉任何与边界相交或切触的方格，同时消除了格心恰好落在边线上的射线法歧义。
    当传入 clip_ring 时，按 ring ∩ clip_ring 判定，避免凹边界裁剪产生的退化桥边干扰。
    """
    origin_arr = np.array([x0, y0], dtype=float)
    local_ring = ring - origin_arr
    local_clip = clip_ring - origin_arr if clip_ring is not None else None
    extent = max(cols * spacing, rows * spacing, 1.0)
    eps = max(extent * 1e-8, max(abs(x0), abs(y0), 1.0) * 1e-13)
    edge_hit = np.zeros((rows, cols), dtype=bool)
    _mark_ring_edge_hits(edge_hit, local_ring, rows, cols, spacing, eps)
    if local_clip is not None:
        _mark_ring_edge_hits(edge_hit, local_clip, rows, cols, spacing, eps)

    active = complete & edge_hit
    interior_mask = complete & ~edge_hit
    if interior_mask.any():
        ir, ic = np.nonzero(interior_mask)
        centers = np.column_stack([(ic.astype(float) + 0.5) * spacing, (ir.astype(float) + 0.5) * spacing])
        inside = points_in_ring(centers, local_ring)
        if local_clip is not None and inside.any():
            inside[inside] = points_in_ring(centers[inside], local_clip)
        if inside.any():
            active[ir[inside], ic[inside]] = True
    return active


@parallel.gc_paused()
def run_grid_check(calculator: TINEarthworkCalculator, tin: CalculationResult, spacing: float) -> GridCheckResult:
    """在 TIN 法计算完成后运行方格网校核（calculator 须已构网）。"""
    spacing = float(spacing)
    if not math.isfinite(spacing) or spacing <= 0:
        raise ValueError("方格边长必须是大于 0 的数字")
    region = grid_region(calculator)
    if len(region) < 3:
        raise ValueError("计算边界内没有测点覆盖，无法铺设方格网")
    region_ring = normalize_ring(region)
    if len(region_ring) < 3 or abs(signed_area(region_ring)) <= 0:
        raise ValueError("计算边界内没有测点覆盖，无法铺设方格网")
    xmin, ymin = float(region_ring[:, 0].min()), float(region_ring[:, 1].min())
    xmax, ymax = float(region_ring[:, 0].max()), float(region_ring[:, 1].max())
    if not (
        math.isfinite(xmin / spacing)
        and math.isfinite(ymin / spacing)
        and math.isfinite((xmax - xmin) / spacing)
        and math.isfinite((ymax - ymin) / spacing)
    ):
        raise ValueError(f"方格边长 {spacing:g} m 过小，超出可计算范围，请加大边长")
    # 方格线对齐到边长的整数倍坐标，便于和图纸对照；同时保证 CGCS2000 大坐标下绝不裁切计算范围边缘
    tol_xmin = max(1e-12 * spacing, 1e-14 * abs(xmin))
    tol_ymin = max(1e-12 * spacing, 1e-14 * abs(ymin))
    kx0 = math.floor(xmin / spacing)
    if (kx0 + 1) * spacing <= xmin + tol_xmin:
        kx0 += 1
    x0 = kx0 * spacing
    while x0 > xmin + tol_xmin:
        kx0 -= 1
        x0 = kx0 * spacing
    ky0 = math.floor(ymin / spacing)
    if (ky0 + 1) * spacing <= ymin + tol_ymin:
        ky0 += 1
    y0 = ky0 * spacing
    while y0 > ymin + tol_ymin:
        ky0 -= 1
        y0 = ky0 * spacing
    cols = max(1, math.ceil((xmax - x0) / spacing - 1e-12))
    rows = max(1, math.ceil((ymax - y0) / spacing - 1e-12))
    if rows * cols > MAX_GRID_CELLS:
        raise ValueError(
            f"方格边长 {spacing:g} m 过小：需要 {rows * cols} 个方格，超过 {MAX_GRID_CELLS} 个上限，请加大边长"
        )
    tol_xmax = max(1e-12 * spacing, 1e-14 * abs(xmax))
    tol_ymax = max(1e-12 * spacing, 1e-14 * abs(ymax))
    while x0 + cols * spacing < xmax - tol_xmax:
        cols += 1
        if rows * cols > MAX_GRID_CELLS:
            raise ValueError(
                f"方格边长 {spacing:g} m 过小：需要 {rows * cols} 个方格，超过 {MAX_GRID_CELLS} 个上限，请加大边长"
            )
    while y0 + rows * spacing < ymax - tol_ymax:
        rows += 1
        if rows * cols > MAX_GRID_CELLS:
            raise ValueError(
                f"方格边长 {spacing:g} m 过小：需要 {rows * cols} 个方格，超过 {MAX_GRID_CELLS} 个上限，请加大边长"
            )

    xs = x0 + spacing * np.arange(cols + 1)
    ys = y0 + spacing * np.arange(rows + 1)
    grid_x, grid_y = np.meshgrid(xs, ys)          # [行, 列]
    corner_xy = np.column_stack([grid_x.ravel(), grid_y.ravel()])
    plain_natural, plain_design = calculator.sample_surfaces(corner_xy)
    missing_natural = np.isnan(plain_natural)
    missing_design = np.isnan(plain_design)
    missing = missing_natural | missing_design
    covered = (~missing).reshape(rows + 1, cols + 1)
    if missing.any():
        outside_idx = np.nonzero(missing)[0]
        ext_natural, ext_design = calculator.sample_surfaces(corner_xy[outside_idx], extrapolate=True)
        natural = plain_natural.copy()
        design = plain_design.copy()
        natural[outside_idx] = np.where(missing_natural[outside_idx], ext_natural, plain_natural[outside_idx])
        analytical_design = (
            not calculator.compare_points
            and not calculator.design_overrides
            and not any(pt.has_design_z for pt in calculator.points)
        )
        if analytical_design:
            out_des_idx = np.nonzero(missing_design)[0]
            if len(out_des_idx):
                if calculator.design_plane is not None:
                    design[out_des_idx] = np.asarray(
                        calculator.design_plane.elevation(corner_xy[out_des_idx, 0], corner_xy[out_des_idx, 1]),
                        dtype=float,
                    )
                else:
                    design[out_des_idx] = float(calculator.design_elevation)
        else:
            design[outside_idx] = np.where(missing_design[outside_idx], ext_design, plain_design[outside_idx])
    else:
        natural, design = plain_natural, plain_design
    natural = natural.reshape(rows + 1, cols + 1)
    design = design.reshape(rows + 1, cols + 1)

    valid_mask = np.isfinite(natural) & np.isfinite(design)
    complete = (
        valid_mask[:-1, :-1]
        & valid_mask[:-1, 1:]
        & valid_mask[1:, 1:]
        & valid_mask[1:, :-1]
    )
    if not complete.any():
        raise ValueError("方格网内没有四个角点都在测区内的方格，请减小边长或检查计算范围")

    # 凹边界部分超出测点凸包时，Sutherland–Hodgman 可能产生沿裁剪边来回的退化桥边；
    # 局部/全局浮点舍入下若桥边触发自交检测，改为以原合法边界 + 精确互不重叠的外侧补片扣减，避免崩库。
    use_split_boundary = bool(calculator.boundary_polygon) and ring_self_intersects(region_ring)
    all_cells = np.ones((rows, cols), dtype=bool)
    if use_split_boundary:
        boundary_ring = normalize_ring(calculator.boundary_polygon)
        coverage_ring = normalize_ring(calculator.coverage_polygon())
        in_region = _cells_touching_or_inside_region(
            boundary_ring, x0, y0, rows, cols, spacing, all_cells, clip_ring=coverage_ring
        )
    else:
        in_region = _cells_touching_or_inside_region(region_ring, x0, y0, rows, cols, spacing, all_cells)

    active = in_region & complete
    cell_rows, cell_cols = np.nonzero(active)
    if not len(cell_rows):
        raise ValueError("方格网内没有四个角点都在测区内的方格，请减小边长或检查计算范围")
    skipped_cells = int((in_region & ~complete).sum())

    # 仅把活跃方格实际引用的角点构建为构网顶点，大幅降低狭长廊道/凹边界的冗余顶点与内存
    used_corners = np.zeros((rows + 1, cols + 1), dtype=bool)
    used_corners[:-1, :-1] |= active
    used_corners[:-1, 1:] |= active
    used_corners[1:, 1:] |= active
    used_corners[1:, :-1] |= active
    vertex_index = np.full((rows + 1, cols + 1), -1, dtype=np.int64)
    vertex_index[used_corners] = np.arange(int(used_corners.sum()), dtype=np.int64)

    xs_list = xs.tolist()
    ys_list = ys.tolist()
    nat_list = natural.tolist()
    des_list = design.tolist()
    cov_list = covered.tolist()
    used_list = used_corners.tolist()

    corners: List[GridCorner] = []
    vertex_points: List[SurveyPoint] = []
    for r in range(rows + 1):
        yr = ys_list[r]
        r1 = r + 1
        nat_row = nat_list[r]
        des_row = des_list[r]
        cov_row = cov_list[r]
        used_row = used_list[r]
        for c in range(cols + 1):
            name = f"{r1}-{c + 1}"
            nr = nat_row[c]
            dr = des_row[c]
            xc = xs_list[c]
            corner = GridCorner(name, r1, c + 1, xc, yr, nr, dr, extrapolated=not cov_row[c])
            corners.append(corner)
            if used_row[c]:
                vertex_points.append(SurveyPoint(
                    name, xc, yr, nr, design_z=dr, delta_z=nr - dr, has_design_z=True,
                ))

    ll = vertex_index[:-1, :-1]
    lr = vertex_index[:-1, 1:]
    ur = vertex_index[1:, 1:]
    ul = vertex_index[1:, :-1]
    simplices = np.concatenate([
        np.column_stack([ll[active], lr[active], ur[active]]),
        np.column_stack([ll[active], ur[active], ul[active]]),
    ])

    mesh = TINEarthworkCalculator()
    excluded = _excluded_areas(calculator, region)
    if use_split_boundary:
        ox, oy = calculator.origin
        b_local = [(float(x) - ox, float(y) - oy) for x, y in boundary_ring.tolist()]
        c_local = [(float(x) - ox, float(y) - oy) for x, y in coverage_ring.tolist()]
        extent = max(cols * spacing, rows * spacing, 1.0)
        area_tol = (extent * 1e-9) * extent * 1e-3
        outside_pieces = _subtract_convex_polygon(b_local, c_local, area_tol)
        excluded.extend([[(px + ox, py + oy) for px, py in piece] for piece in outside_pieces])
        mesh.set_boundary([tuple(p) for p in boundary_ring.tolist()])
    else:
        mesh.set_boundary(region)
    mesh.set_holes(excluded, validate=False)
    mesh.build_from_mesh(vertex_points, simplices)
    mesh_result = mesh.calculate_volumes()

    count = len(cell_rows)
    triangles = mesh_result.triangles
    cells: List[GridCell] = []
    for k, (r, c) in enumerate(zip(cell_rows.tolist(), cell_cols.tolist())):
        t1 = triangles[k]
        t2 = triangles[k + count]
        area = (0.0 if t1.is_boundary else t1.area) + (0.0 if t2.is_boundary else t2.area)
        if area <= 0:
            continue
        r1 = r + 1
        c1 = c + 1
        r2 = r + 2
        c2 = c + 2
        cells.append(GridCell(
            name=f"{r1}-{c1}", row=r1, col=c1,
            corners=(f"{r1}-{c1}", f"{r1}-{c2}", f"{r2}-{c2}", f"{r2}-{c1}"),
            area=area,
            cut=(0.0 if t1.is_boundary else t1.cut_volume) + (0.0 if t2.is_boundary else t2.cut_volume),
            fill=(0.0 if t1.is_boundary else t1.fill_volume) + (0.0 if t2.is_boundary else t2.fill_volume),
            clipped=t1.is_clipped or t1.is_boundary or t2.is_clipped or t2.is_boundary,
        ))

    result = GridCheckResult(
        spacing=spacing, origin=(float(x0), float(y0)), rows=rows, cols=cols,
        corners=corners, cells=cells,
        total_cut=mesh_result.total_cut, total_fill=mesh_result.total_fill,
        computed_area=mesh_result.computed_area,
        skipped_cells=skipped_cells, mesh_result=mesh_result,
    )
    if calculator.compare_points and calculator.trimmed_triangles:
        result.warnings.append("两期对比时，方格网校核没有扣除剔除的长边三角形，与 TIN 法的面积会有差异。")
    if tin.computed_area > 0 and result.computed_area < tin.computed_area * GRID_COVERAGE_WARN_RATIO:
        missing = tin.computed_area - result.computed_area
        result.warnings.append(
            f"方格网少计 {missing:.1f} m²（{missing / tin.computed_area * 100:.1f}%）："
            "有方格的角点无法取得高程，整格未计入。"
        )
    return result
