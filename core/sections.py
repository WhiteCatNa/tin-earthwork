"""
断面法土方：沿推进方向按固定间距切一组平行横断面，算每个断面的挖方、填方面积，
相邻断面按平均断面法（(A1 + A2) / 2 × 间距）求方量。

断面线与三角网逐个三角形求交，三角形内地面和设计面都是线性的，断面面积是精确值；
断面法与 TIN 法的差异只来自“断面之间按线性过渡”的假设，用来校核，也用来出断面图。
计算范围与 TIN 法一致（边界以内、挖空区以外、有测点覆盖）。
"""
import heapq
import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np

from core.calculator import CalculationResult, TINEarthworkCalculator
from core.geometry import clip_segment_to_ring, normalize_ring, points_in_ring, zero_crossing_points

XY = Tuple[float, float]

MAX_SECTIONS = 2000


@dataclass
class SectionPiece:
    """断面上连续的一段：偏距 s0→s1，两端的地面高程与设计（后期）高程，段内线性。"""
    s0: float
    s1: float
    natural0: float
    natural1: float
    design0: float
    design1: float


@dataclass
class Section:
    index: int
    station: float              # 里程：沿推进方向到第一个断面的距离 (m)
    start: XY                   # 断面线两端（全局坐标），偏距 0 在 start
    end: XY
    pieces: List[SectionPiece] = field(default_factory=list)
    cut_area: float = 0.0       # 地面高于设计面部分的断面面积 (m²)
    fill_area: float = 0.0

    @property
    def width(self) -> float:
        return sum(p.s1 - p.s0 for p in self.pieces)


@dataclass
class SectionResult:
    spacing: float
    angle: float                # 推进方向与 +X 轴的夹角（度，逆时针）
    sections: List[Section] = field(default_factory=list)
    volumes: List[Tuple[float, float, float]] = field(default_factory=list)  # 相邻断面之间 (距离, 挖方, 填方)
    total_cut: float = 0.0
    total_fill: float = 0.0
    warnings: List[str] = field(default_factory=list)

    @property
    def net_volume(self) -> float:
        return self.total_cut - self.total_fill

    def comparison(self, tin: CalculationResult) -> List[Tuple[str, float, float, float, Optional[float]]]:
        """[(项目, TIN 法, 断面法, 差值, 相对差 %)]"""
        rows = []
        for label, tin_value, value in (
            ("挖方", tin.total_cut, self.total_cut),
            ("填方", tin.total_fill, self.total_fill),
            ("挖填差值", tin.net_volume, self.net_volume),
        ):
            diff = value - tin_value
            relative = diff / abs(tin_value) * 100 if abs(tin_value) > 1e-6 else None
            rows.append((label, tin_value, value, diff, relative))
        return rows


def _positive_integral(a: float, b: float, length: float) -> Tuple[float, float]:
    """线性函数从 a 变到 b，长度 length 上 ∫max(v,0) 与 ∫max(−v,0)。"""
    if length <= 0.0 or not (math.isfinite(a) and math.isfinite(b) and math.isfinite(length)):
        return 0.0, 0.0
    if a >= 0 and b >= 0:
        return (a + b) / 2 * length, 0.0
    if a <= 0 and b <= 0:
        return 0.0, -(a + b) / 2 * length
    if a > 0:
        denom = a - b
        if denom == 0.0:
            return 0.0, 0.0
        first = (a / denom) * length
        second = (-b / denom) * length
        return a * first / 2, -b * second / 2
    denom = b - a
    if denom == 0.0:
        return 0.0, 0.0
    first = (-a / denom) * length
    second = (b / denom) * length
    return b * second / 2, -a * first / 2


def _plane(tri, key: str, origin: XY):
    """三角形上 key 的线性函数 v = a·x + b·y + c（局部坐标）；退化时取平均值。"""
    ox, oy = origin
    pts = tri.vertex_points
    (x0, y0), (x1, y1), (x2, y2) = [(p.x - ox, p.y - oy) for p in pts]
    v0, v1, v2 = [float(getattr(p, key)) for p in pts]
    dx1, dy1 = x1 - x0, y1 - y0
    dx2, dy2 = x2 - x0, y2 - y0
    det = dx1 * dy2 - dx2 * dy1
    scale2 = max(dx1 * dx1 + dy1 * dy1, dx2 * dx2 + dy2 * dy2, 1.0)
    if not math.isfinite(det) or abs(det) <= scale2 * 1e-18:
        mean = (v0 + v1 + v2) / 3.0
        return lambda x, y: mean
    a = ((v1 - v0) * dy2 - (v2 - v0) * dy1) / det
    b = ((v2 - v0) * dx1 - (v1 - v0) * dx2) / det
    if not (math.isfinite(a) and math.isfinite(b)):
        mean = (v0 + v1 + v2) / 3.0
        return lambda x, y: mean
    return lambda x, y: v0 + a * (x - x0) + b * (y - y0)


def _precompute_planes(
    tri_xy: np.ndarray, nat_z: np.ndarray, des_z: np.ndarray, det_eps: float
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """批量预计算全部三角形的地面/设计面线性平面系数，退化三角形 (|det| <= det_eps) 安全回退为均值。"""
    x0, y0 = tri_xy[:, 0, 0], tri_xy[:, 0, 1]
    dx1, dy1 = tri_xy[:, 1, 0] - x0, tri_xy[:, 1, 1] - y0
    dx2, dy2 = tri_xy[:, 2, 0] - x0, tri_xy[:, 2, 1] - y0
    det = dx1 * dy2 - dx2 * dy1
    scale2 = np.maximum(np.maximum(dx1 * dx1 + dy1 * dy1, dx2 * dx2 + dy2 * dy2), 1.0)
    good = (np.abs(det) > np.maximum(det_eps, scale2 * 1e-18)) & np.isfinite(det)
    safe = np.where(good, det, 1.0)

    nv0 = nat_z[:, 0]
    dn1, dn2 = nat_z[:, 1] - nv0, nat_z[:, 2] - nv0
    na = np.where(good, (dn1 * dy2 - dn2 * dy1) / safe, 0.0)
    nb = np.where(good, (dn2 * dx1 - dn1 * dx2) / safe, 0.0)
    good_n = good & np.isfinite(na) & np.isfinite(nb)
    na = np.where(good_n, na, 0.0)
    nb = np.where(good_n, nb, 0.0)
    n_base = np.where(good_n, nv0, nat_z.mean(axis=1))

    dv0 = des_z[:, 0]
    dd1, dd2 = des_z[:, 1] - dv0, des_z[:, 2] - dv0
    da = np.where(good, (dd1 * dy2 - dd2 * dy1) / safe, 0.0)
    db = np.where(good, (dd2 * dx1 - dd1 * dx2) / safe, 0.0)
    good_d = good & np.isfinite(da) & np.isfinite(db)
    da = np.where(good_d, da, 0.0)
    db = np.where(good_d, db, 0.0)
    d_base = np.where(good_d, dv0, des_z.mean(axis=1))
    return na, nb, n_base, da, db, d_base


def _unit_direction(angle: float) -> Tuple[float, float]:
    """推进方向单位向量；0/90/180/270 度取精确轴向，其余保留全精度 double。"""
    angle_mod = angle % 360.0
    if angle_mod == 0.0:
        return 1.0, 0.0
    if angle_mod == 90.0:
        return 0.0, 1.0
    if angle_mod == 180.0:
        return -1.0, 0.0
    if angle_mod == 270.0:
        return 0.0, -1.0
    rad = math.radians(angle_mod)
    return math.cos(rad), math.sin(rad)


def _point_on_ring_boundary(px: float, py: float, ring_pts: List[XY], tol_sq: float) -> bool:
    """判断点 (px, py) 是否落在多边形边线的 tol 范围内。"""
    n = len(ring_pts)
    for i in range(n):
        ax, ay = ring_pts[i]
        bx, by = ring_pts[i + 1 if i + 1 < n else 0]
        dx, dy = bx - ax, by - ay
        len_sq = dx * dx + dy * dy
        if len_sq == 0.0:
            if (px - ax) ** 2 + (py - ay) ** 2 <= tol_sq:
                return True
            continue
        t = ((px - ax) * dx + (py - ay) * dy) / len_sq
        if t < 0.0:
            t = 0.0
        elif t > 1.0:
            t = 1.0
        qx = ax + t * dx
        qy = ay + t * dy
        if (px - qx) ** 2 + (py - qy) ** 2 <= tol_sq:
            return True
    return False


def _compute_section_bounds(
    calculator: TINEarthworkCalculator,
    triangles: list,
    xy: np.ndarray,
    along: np.ndarray,
    u: np.ndarray,
    v: np.ndarray,
    ox: float,
    oy: float,
) -> Tuple[float, float, float, float]:
    """求实际参与计算范围在 (u, v) 坐标系中的精确包围盒 (umin, umax, vmin, vmax)。

    无裁剪三角形时直接复用已提取的顶点坐标，避免调用 computed_pieces() 产生大量小数组分配；
    存在挖空区时扣除被挖空区吞掉的端头区域，避免首/末断面落入挖空区产生虚假过渡方量。
    """
    if not any(tri.is_clipped for tri in triangles):
        across = xy @ v
        return float(along.min()), float(along.max()), float(across.min()), float(across.max())

    pieces = calculator.computed_pieces()
    positive_pieces = [poly for poly, _, sign in pieces if sign > 0 and len(poly)]
    if not positive_pieces:
        raise ValueError("计算范围内没有三角形，无法切断面")

    has_hole_pieces = bool(calculator.holes) and any(sign < 0 and len(poly) for poly, _, sign in pieces)
    if not has_hole_pieces:
        region = np.concatenate(positive_pieces)
        region_u = region @ u
        region_v = region @ v
        return float(region_u.min()), float(region_u.max()), float(region_v.min()), float(region_v.max())

    origin_arr = np.array([ox, oy], dtype=float)
    hole_rings = [normalize_ring(h) - origin_arr for h in calculator.holes if len(h) >= 3]
    hole_rings = [hr for hr in hole_rings if len(hr) >= 3]
    if not hole_rings:
        region = np.concatenate(positive_pieces)
        region_u = region @ u
        region_v = region @ v
        return float(region_u.min()), float(region_u.max()), float(region_v.min()), float(region_v.max())

    raw_region = np.concatenate(positive_pieces)
    span_est = float(np.ptp(raw_region, axis=0).max()) if len(raw_region) else 1.0
    tol = max(span_est, 1.0) * 1e-8
    tol_sq = tol * tol

    bound_chunks: List[np.ndarray] = []
    extra_pts: List[XY] = []
    idx = 0
    n_pieces = len(pieces)
    while idx < n_pieces:
        poly, _, sign = pieces[idx]
        idx += 1
        if sign <= 0 or not len(poly):
            continue
        hole_polys: List[np.ndarray] = []
        while idx < n_pieces and pieces[idx][2] < 0:
            if len(pieces[idx][0]):
                hole_polys.append(pieces[idx][0])
            idx += 1
        if not hole_polys:
            bound_chunks.append(poly)
            continue
        pos_arr = np.asarray(poly, dtype=float).reshape(-1, 2)
        pos_list = [(float(px), float(py)) for px, py in pos_arr.tolist()]
        if len(pos_list) >= 3:
            # 统一为逆时针方向，确保边左法向 (-dy, dx) 指向多边形内部
            x0p, y0p = pos_list[0]
            area2 = 0.0
            for i in range(1, len(pos_list) - 1):
                area2 += (pos_list[i][0] - x0p) * (pos_list[i + 1][1] - y0p) - (
                    pos_list[i + 1][0] - x0p
                ) * (pos_list[i][1] - y0p)
            if area2 < 0.0:
                pos_list.reverse()
        n_pos = len(pos_list)
        for i in range(n_pos):
            a = pos_list[i]
            b = pos_list[i + 1 if i + 1 < n_pos else 0]
            edx, edy = b[0] - a[0], b[1] - a[1]
            elen = math.hypot(edx, edy)
            if elen <= 0.0:
                continue
            # 沿边内法向微内缩后再裁剪（缩量严格小于 eps 且远大于局部 ULP），
            # 既避免顶/右边与挖空区边重合时受射线法半开约定误判，又保持 1e-10 量级精确起止里程
            eps_in = min(elen * 1e-7, max(span_est, 1.0) * 1e-10)
            nx = (-edy / elen) * eps_in
            ny = (edx / elen) * eps_in
            segs = [((a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny))]
            for hr in hole_rings:
                segs = [part for sa, sb in segs for part in clip_segment_to_ring(sa, sb, hr, inside=False)]
                if not segs:
                    break
            for sa, sb in segs:
                extra_pts.append((sa[0] - nx, sa[1] - ny))
                extra_pts.append((sb[0] - nx, sb[1] - ny))
        for hp in hole_polys:
            hp_arr = np.asarray(hp, dtype=float).reshape(-1, 2)
            if not len(hp_arr):
                continue
            inside_pos = points_in_ring(hp_arr, poly)
            if inside_pos.any():
                for hx, hy in hp_arr[inside_pos].tolist():
                    if not _point_on_ring_boundary(hx, hy, pos_list, tol_sq):
                        extra_pts.append((float(hx), float(hy)))

    if extra_pts:
        bound_chunks.append(np.asarray(extra_pts, dtype=float).reshape(-1, 2))
    region = np.concatenate(bound_chunks) if bound_chunks else raw_region
    region_u = region @ u
    region_v = region @ v
    return float(region_u.min()), float(region_u.max()), float(region_v.min()), float(region_v.max())


def _triangle_section_crossing(
    p0: XY,
    p1: XY,
    p2: XY,
    o0: float,
    o1: float,
    o2: float,
    nz0: float,
    nz1: float,
    nz2: float,
    dz0: float,
    dz1: float,
    dz2: float,
) -> Optional[Tuple[Tuple[float, float, float, float], Tuple[float, float, float, float]]]:
    """求断面线与三角形的两个交点及精确 1D 边线性插值高程（对狭长退化三角形零放大误差）。"""
    pts: List[Tuple[float, float, float, float]] = []
    for a, b, oa, ob, na, nb, da, db in (
        (p0, p1, o0, o1, nz0, nz1, dz0, dz1),
        (p1, p2, o1, o2, nz1, nz2, dz1, dz2),
        (p2, p0, o2, o0, nz2, nz0, dz2, dz0),
    ):
        if oa == 0.0:
            cx, cy, cn, cd = a[0], a[1], na, da
        elif (oa > 0.0 > ob) or (oa < 0.0 < ob):
            if a <= b:
                t = oa / (oa - ob)
                if t < 0.0:
                    t = 0.0
                elif t > 1.0:
                    t = 1.0
                cx = a[0] + t * (b[0] - a[0])
                cy = a[1] + t * (b[1] - a[1])
                cn = na + t * (nb - na)
                cd = da + t * (db - da)
            else:
                t = ob / (ob - oa)
                if t < 0.0:
                    t = 0.0
                elif t > 1.0:
                    t = 1.0
                cx = b[0] + t * (a[0] - b[0])
                cy = b[1] + t * (a[1] - b[1])
                cn = nb + t * (na - nb)
                cd = db + t * (da - db)
        else:
            continue
        if not any(p[0] == cx and p[1] == cy for p in pts):
            pts.append((cx, cy, cn, cd))
    if len(pts) != 2:
        return None
    return pts[0], pts[1]


def run_sections(calculator: TINEarthworkCalculator, tin: CalculationResult, spacing: float,
                 angle: float = 0.0) -> SectionResult:
    """在已计算的三角网上切断面（calculator 须已完成 calculate_volumes）。

    angle 为推进方向（里程增加方向）与 +X 轴的夹角，断面线与推进方向垂直。
    """
    spacing = float(spacing)
    angle = float(angle)
    if not math.isfinite(spacing) or spacing <= 0:
        raise ValueError("断面间距必须是大于 0 的数字")
    if not math.isfinite(angle):
        raise ValueError("断面方向角必须是数字")
    triangles = [tri for tri in tin.triangles if not tri.is_boundary and tri.area > 0]
    if not triangles:
        raise ValueError("计算范围内没有三角形，无法切断面")

    ox, oy = calculator.origin
    ux, uy = _unit_direction(angle)
    vx, vy = -uy, ux
    u = np.array([ux, uy], dtype=float)
    v = np.array([vx, vy], dtype=float)

    n_tris = len(triangles)
    xy_flat: List[float] = []
    nat_flat: List[float] = []
    des_flat: List[float] = []
    for tri in triangles:
        p0, p1, p2 = tri.vertex_points
        xy_flat.extend((p0.x - ox, p0.y - oy, p1.x - ox, p1.y - oy, p2.x - ox, p2.y - oy))
        nat_flat.extend((p0.z, p1.z, p2.z))
        des_flat.extend((p0.design_z, p1.design_z, p2.design_z))
    xy = np.array(xy_flat, dtype=float).reshape(n_tris, 3, 2)
    nat_z = np.array(nat_flat, dtype=float).reshape(n_tris, 3)
    des_z = np.array(des_flat, dtype=float).reshape(n_tris, 3)
    if not (np.isfinite(xy).all() and np.isfinite(nat_z).all() and np.isfinite(des_z).all()):
        raise ValueError("三角形坐标或高程包含非有限值（NaN/Inf），无法切断面")

    along = xy @ u                      # 每个顶点的里程坐标
    umin, umax, vmin, vmax = _compute_section_bounds(calculator, triangles, xy, along, u, v, ox, oy)
    span_u = umax - umin
    if span_u <= 0.0:
        stations = [umin]
    else:
        ratio = span_u / spacing
        if not math.isfinite(ratio) or ratio > MAX_SECTIONS:
            raise ValueError(f"断面间距 {spacing:g} m 过小：断面数超过 {MAX_SECTIONS} 个上限，请加大间距")
        count = math.floor(ratio + 1e-9) + 1
        has_tail = span_u - (count - 1) * spacing > spacing * 1e-6
        total_stations = count + (1 if has_tail else 0)
        if total_stations > MAX_SECTIONS:
            raise ValueError(f"断面间距 {spacing:g} m 过小：需要 {total_stations} 个断面，请加大间距")
        stations = [umin + k * spacing for k in range(count)]
        if has_tail:
            stations.append(umax)
        elif count > 1:
            stations[-1] = umax

    tri_min, tri_max = along.min(axis=1), along.max(axis=1)
    eps = max(span_u, vmax - vmin, 1.0) * 1e-9

    corners_list = [
        ((row[0][0], row[0][1]), (row[1][0], row[1][1]), (row[2][0], row[2][1]))
        for row in xy.tolist()
    ]
    nat_list = nat_z.tolist()
    des_list = des_z.tolist()
    along_list = along.tolist()
    tri_min_list = tri_min.tolist()
    tri_max_list = tri_max.tolist()
    order = np.argsort(tri_min, kind="stable").tolist()
    span_v = vmax - vmin

    heap: List[Tuple[float, int]] = []
    active: set = set()
    ptr = 0
    if span_u > 0.0:
        cgcs_floor = max(abs(ox), abs(oy)) * 1e-13
        boundary_nudge = min(max(eps * 10.0, cgcs_floor), span_u * 0.25)
    else:
        boundary_nudge = 0.0

    result = SectionResult(spacing=spacing, angle=angle)
    for index, station in enumerate(stations, 1):
        base_x = ux * station + vx * vmin      # 偏距 0 处（局部坐标）
        base_y = uy * station + vy * vmin
        section = Section(
            index=index, station=station - umin,
            start=(base_x + ox, base_y + oy),
            end=(base_x + vx * span_v + ox, base_y + vy * span_v + oy),
        )
        boundary_shift = 0.0
        if boundary_nudge > 0.0:
            if station - umin <= eps:
                boundary_shift = boundary_nudge
            elif umax - station <= eps:
                boundary_shift = -boundary_nudge
        upper = station + eps
        lower = station - eps
        while ptr < n_tris and tri_min_list[order[ptr]] <= upper:
            idx = order[ptr]
            ptr += 1
            tmax = tri_max_list[idx]
            if tmax >= lower:
                heapq.heappush(heap, (tmax, idx))
                active.add(idx)
        while heap and heap[0][0] < lower:
            _, expired = heapq.heappop(heap)
            active.discard(expired)

        candidates: List[Tuple[float, float, float, float, float, float]] = []
        for k in active:
            a0, a1, a2 = along_list[k]
            o0 = a0 - station
            o1 = a1 - station
            o2 = a2 - station
            if abs(o0) <= eps:
                o0 = 0.0
            if abs(o1) <= eps:
                o1 = 0.0
            if abs(o2) <= eps:
                o2 = 0.0
            if (o0 > 0.0 and o1 > 0.0 and o2 > 0.0) or (o0 < 0.0 and o1 < 0.0 and o2 < 0.0):
                continue
            p0, p1, p2 = corners_list[k]
            nz0, nz1, nz2 = nat_list[k]
            dz0, dz1, dz2 = des_list[k]
            crossing = _triangle_section_crossing(p0, p1, p2, o0, o1, o2, nz0, nz1, nz2, dz0, dz1, dz2)
            if crossing is None:
                continue
            (c0x, c0y, cnat0, cdes0), (c1x, c1y, cnat1, cdes1) = crossing
            c0_pt = (c0x, c0y)
            c1_pt = (c1x, c1y)
            s_c0 = c0x * vx + c0y * vy - vmin
            s_c1 = c1x * vx + c1y * vy - vmin
            if s_c0 > s_c1:
                c0_pt, c1_pt = c1_pt, c0_pt
                s_c0, s_c1 = s_c1, s_c0
                cnat0, cnat1 = cnat1, cnat0
                cdes0, cdes1 = cdes1, cdes0
            s_span = s_c1 - s_c0
            if s_span <= eps:
                continue
            tri = triangles[k]
            if not tri.is_clipped:
                candidates.append((s_c0, s_c1, cnat0, cnat1, cdes0, cdes1))
                continue
            raw_segs = calculator.clip_to_region(tri, c0_pt, c1_pt)
            if not raw_segs and boundary_shift != 0.0:
                # 首/末断面恰好落于显式边界边上时，射线法半开约定可能误判为边界外；
                # 沿推进方向微内缩裁剪后再投影回当前断面里程，保持线性地形精确度。
                sx_shift = boundary_shift * ux
                sy_shift = boundary_shift * uy
                shifted = calculator.clip_to_region(
                    tri,
                    (c0_pt[0] + sx_shift, c0_pt[1] + sy_shift),
                    (c1_pt[0] + sx_shift, c1_pt[1] + sy_shift),
                )
                clipped_segs = [
                    ((seg_a[0] - ox - sx_shift, seg_a[1] - oy - sy_shift),
                     (seg_b[0] - ox - sx_shift, seg_b[1] - oy - sy_shift))
                    for seg_a, seg_b in shifted
                ]
            else:
                clipped_segs = [
                    ((seg_a[0] - ox, seg_a[1] - oy), (seg_b[0] - ox, seg_b[1] - oy))
                    for seg_a, seg_b in raw_segs
                ]
            inv_span = 1.0 / s_span
            for (ax, ay), (bx, by) in clipped_segs:
                s0 = ax * vx + ay * vy - vmin
                s1 = bx * vx + by * vy - vmin
                if s0 > s1:
                    s0, s1 = s1, s0
                if s1 - s0 <= eps:
                    continue
                tau0 = (s0 - s_c0) * inv_span
                tau1 = (s1 - s_c0) * inv_span
                if tau0 < 0.0:
                    tau0 = 0.0
                elif tau0 > 1.0:
                    tau0 = 1.0
                if tau1 < 0.0:
                    tau1 = 0.0
                elif tau1 > 1.0:
                    tau1 = 1.0
                nat0 = cnat0 + tau0 * (cnat1 - cnat0)
                nat1 = cnat0 + tau1 * (cnat1 - cnat0)
                des0 = cdes0 + tau0 * (cdes1 - cdes0)
                des1 = cdes0 + tau1 * (cdes1 - cdes0)
                candidates.append((s0, s1, nat0, nat1, des0, des1))

        if candidates:
            # 按偏距起点升序、段长降序确定性排序，再用 1D 扫描去重/裁切重叠段，
            # 彻底杜绝共享边、孔洞边缘或边界裁剪引起的局部双重计面积。
            candidates.sort(key=lambda item: (item[0], -item[1]))
            cursor = float("-inf")
            for s0, s1, nat0, nat1, des0, des1 in candidates:
                if s1 <= cursor + eps:
                    continue
                if s0 < cursor:
                    seg_span = s1 - s0
                    if seg_span <= 0.0:
                        continue
                    tau = (cursor - s0) / seg_span
                    if tau < 0.0:
                        tau = 0.0
                    elif tau > 1.0:
                        tau = 1.0
                    nat0 = nat0 + tau * (nat1 - nat0)
                    des0 = des0 + tau * (des1 - des0)
                    s0 = cursor
                    if s1 - s0 <= eps:
                        continue
                piece = SectionPiece(s0, s1, nat0, nat1, des0, des1)
                section.pieces.append(piece)
                cut, fill = _positive_integral(nat0 - des0, nat1 - des1, s1 - s0)
                section.cut_area += cut
                section.fill_area += fill
                cursor = s1
        result.sections.append(section)

    for first, second in zip(result.sections, result.sections[1:]):
        distance = second.station - first.station
        cut = (first.cut_area + second.cut_area) / 2 * distance
        fill = (first.fill_area + second.fill_area) / 2 * distance
        result.volumes.append((distance, cut, fill))
        result.total_cut += cut
        result.total_fill += fill
    if len(result.sections) < 3:
        result.warnings.append("断面少于 3 个，断面法结果误差较大，请减小断面间距")
    return result
