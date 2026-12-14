"""
等高线：在参与计算的三角网上按等高距追踪等高线，只取计算范围（边界以内、挖空区以外）。

三角网内高程线性变化，等高线在每个三角形内是直线段，结果与 TIN 精确一致。
每 5 条取一条计曲线（高程是 5 倍等高距的整数倍）。
"""
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np

from core.calculator import TINEarthworkCalculator, Triangle

XY = Tuple[float, float]

# 一张图最多追踪的等高线条数，防止等高距填得过小
MAX_LEVELS = 400
MAJOR_EVERY = 5
NICE_STEPS = (0.1, 0.2, 0.25, 0.5, 1.0, 2.0, 2.5, 5.0, 10.0, 20.0, 25.0, 50.0)


@dataclass
class Contour:
    level: float
    major: bool
    polyline: List[XY]


@dataclass
class ContourSet:
    interval: float
    natural: List[Contour] = field(default_factory=list)   # 实测（两期对比时为前期）地面
    design: List[Contour] = field(default_factory=list)    # 设计面（两期对比时为后期地面）


def suggest_interval(zmin: float, zmax: float) -> float:
    """按高差选常用等高距，约 10～25 条。"""
    if not (math.isfinite(zmin) and math.isfinite(zmax)):
        return 1.0
    span = max(zmax - zmin, 1e-9)
    for step in NICE_STEPS:
        if span / step <= 25:
            return step
    # 超大高差按十进制 1/2/2.5/5 向上扩展，避免自动等高距触发 MAX_LEVELS 报错
    scale = 100.0
    while True:
        for base in (1.0, 2.0, 2.5, 5.0):
            step = base * scale
            if span / step <= 25:
                return step
        next_scale = scale * 10.0
        if not math.isfinite(next_scale):
            return span / 20.0
        scale = next_scale


def levels(zmin: float, zmax: float, interval: float) -> List[float]:
    interval = float(interval)
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("等高距必须大于 0")
    if not (math.isfinite(zmin) and math.isfinite(zmax)) or zmax < zmin:
        return []
    lo_scaled = zmin / interval
    hi_scaled = zmax / interval
    if not (math.isfinite(lo_scaled) and math.isfinite(hi_scaled)):
        raise ValueError(f"等高距 {interval:g} m 过小，超出可计算范围，请加大等高距")
    first = math.ceil(lo_scaled - 1e-9)
    last = math.floor(hi_scaled + 1e-9)
    if last - first + 1 > MAX_LEVELS:
        raise ValueError(f"等高距 {interval:g} m 过小：需要 {last - first + 1} 条等高线，请加大等高距")
    decimals = 6 if interval >= 1e-3 else max(6, -math.floor(math.log10(interval)) + 4)
    return [round(k * interval, decimals) for k in range(first, last + 1)]


def is_major(level: float, interval: float) -> bool:
    if not (math.isfinite(level) and math.isfinite(interval)) or interval <= 0:
        return False
    denom = interval * MAJOR_EVERY
    if denom <= 0.0 or not math.isfinite(denom):
        return False
    ratio = level / denom
    if not math.isfinite(ratio):
        return False
    return abs(ratio - round(ratio)) < 1e-6


def _canonical_crossing(
    p0: XY, p1: XY, p2: XY, d0: float, d1: float, d2: float
) -> List[XY]:
    """按规范边端点顺序计算等高线与三角形的交点，保证共享边两侧求得逐位一致的坐标。"""
    if d0 == 0.0 and d1 == 0.0 and d2 == 0.0:
        return []
    pts: List[XY] = []
    for a, b, va, vb in ((p0, p1, d0, d1), (p1, p2, d1, d2), (p2, p0, d2, d0)):
        if va == 0.0:
            cand = a
        elif (va > 0.0 > vb) or (va < 0.0 < vb):
            if a <= b:
                t = va / (va - vb)
                if t < 0.0:
                    t = 0.0
                elif t > 1.0:
                    t = 1.0
                cand = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
            else:
                t = vb / (vb - va)
                if t < 0.0:
                    t = 0.0
                elif t > 1.0:
                    t = 1.0
                cand = (b[0] + t * (a[0] - b[0]), b[1] + t * (a[1] - b[1]))
        else:
            continue
        if cand not in pts:
            pts.append(cand)
    return pts


def _orient_high_left(
    u: XY, v: XY, p0: XY, p1: XY, p2: XY, d0: float, d1: float, d2: float
) -> Tuple[XY, XY, bool]:
    """按“高侧在左、低侧在右”规范定向等高线段，返回 (start, end, is_directed)。"""
    ad0, ad1, ad2 = abs(d0), abs(d1), abs(d2)
    if ad0 >= ad1 and ad0 >= ad2:
        px, py, d_ref = p0[0], p0[1], d0
    elif ad1 >= ad2:
        px, py, d_ref = p1[0], p1[1], d1
    else:
        px, py, d_ref = p2[0], p2[1], d2
    if d_ref == 0.0:
        return u, v, False
    cross = (v[0] - u[0]) * (py - u[1]) - (v[1] - u[1]) * (px - u[0])
    if cross == 0.0:
        return u, v, False
    if cross * d_ref < 0.0:
        return v, u, True
    return u, v, True


def _chain_segments(
    segments: List[Tuple[XY, XY]],
    tol: float = 1e-8,
    oriented: Optional[List[bool]] = None,
) -> List[List[XY]]:
    """把端点相接的等高线段连成多段线：O(N) 空间哈希并查集焊接、高侧在左鞍点非交叉追踪、精确闭合。"""
    if not segments:
        return []
    weld_tol = float(tol)
    if not math.isfinite(weld_tol) or weld_tol <= 0.0:
        weld_tol = 1e-8
    tol_sq = weld_tol * weld_tol
    min_sep_sq = (0.25 * weld_tol) ** 2
    inv_cell = 1.0 / weld_tol

    parent: List[int] = []
    rep_x: List[float] = []
    rep_y: List[float] = []
    buckets: Dict[Tuple[int, int], List[int]] = {}

    def find(idx: int) -> int:
        while parent[idx] != idx:
            parent[idx] = parent[parent[idx]]
            idx = parent[idx]
        return idx

    def union(a: int, b: int) -> int:
        ra, rb = find(a), find(b)
        if ra == rb:
            return ra
        if ra < rb:
            parent[rb] = ra
            return ra
        parent[ra] = rb
        return rb

    def register_point(x: float, y: float) -> int:
        cx = math.floor(x * inv_cell)
        cy = math.floor(y * inv_cell)
        matched_root = -1
        min_d2 = float("inf")
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                bucket = buckets.get((cx + dx, cy + dy))
                if bucket is None:
                    continue
                for rid in bucket:
                    rx = x - rep_x[rid]
                    ry = y - rep_y[rid]
                    d2 = rx * rx + ry * ry
                    if d2 <= tol_sq:
                        if d2 < min_d2:
                            min_d2 = d2
                        if matched_root < 0:
                            matched_root = find(rid)
                        else:
                            matched_root = union(matched_root, rid)
        if matched_root >= 0 and min_d2 <= min_sep_sq:
            return matched_root
        new_id = len(parent)
        parent.append(new_id)
        rep_x.append(x)
        rep_y.append(y)
        buckets.setdefault((cx, cy), []).append(new_id)
        if matched_root >= 0:
            return union(matched_root, new_id)
        return new_id

    raw_edges: List[Tuple[int, int, bool]] = []
    if oriented is None:
        for start, end in segments:
            sx, sy = float(start[0]), float(start[1])
            ex, ey = float(end[0]), float(end[1])
            if not (math.isfinite(sx) and math.isfinite(sy) and math.isfinite(ex) and math.isfinite(ey)):
                continue
            raw_edges.append((register_point(sx, sy), register_point(ex, ey), False))
    else:
        for (start, end), is_dir in zip(segments, oriented):
            sx, sy = float(start[0]), float(start[1])
            ex, ey = float(end[0]), float(end[1])
            if not (math.isfinite(sx) and math.isfinite(sy) and math.isfinite(ex) and math.isfinite(ey)):
                continue
            raw_edges.append((register_point(sx, sy), register_point(ex, ey), bool(is_dir)))

    # edge_dir[(u, v)] (u < v): +1 表示规范方向 u->v，-1 表示 v->u，0 表示无向/双向折痕
    edge_dir: Dict[Tuple[int, int], int] = {}
    for ia, ib, is_dir in raw_edges:
        ra = find(ia)
        rb = find(ib)
        if ra == rb:
            continue
        if ra < rb:
            key = (ra, rb)
            d = 1 if is_dir else 0
        else:
            key = (rb, ra)
            d = -1 if is_dir else 0
        prev_d = edge_dir.get(key)
        if prev_d is None:
            edge_dir[key] = d
        elif prev_d != d:
            edge_dir[key] = 0

    if not edge_dir:
        return []

    # adj[u] 元素为 (nbr, edge_key, out_dir, angle)
    adj: Dict[int, List[Tuple[int, Tuple[int, int], int, float]]] = {}
    for key, d in edge_dir.items():
        u, v = key
        dx = rep_x[v] - rep_x[u]
        dy = rep_y[v] - rep_y[u]
        ang_uv = math.atan2(dy, dx)
        ang_vu = math.atan2(-dy, -dx)
        adj.setdefault(u, []).append((v, key, d, ang_uv))
        adj.setdefault(v, []).append((u, key, -d, ang_vu))

    two_pi = 2.0 * math.pi
    visited = set()

    def pick_next(
        prev: int, current: int, travel_dir: int
    ) -> Optional[Tuple[int, Tuple[int, int], int, float]]:
        cands = [item for item in adj[current] if item[1] not in visited]
        if not cands:
            return None
        if len(cands) == 1:
            return cands[0]
        back_ang = math.atan2(rep_y[prev] - rep_y[current], rep_x[prev] - rep_x[current])
        if travel_dir > 0:
            preferred = [item for item in cands if item[2] >= 0] or cands
            return min(
                preferred,
                key=lambda item: two_pi if (back_ang - item[3]) % two_pi == 0.0 else (back_ang - item[3]) % two_pi,
            )
        if travel_dir < 0:
            preferred = [item for item in cands if item[2] <= 0] or cands
            return min(
                preferred,
                key=lambda item: two_pi if (item[3] - back_ang) % two_pi == 0.0 else (item[3] - back_ang) % two_pi,
            )
        return min(
            cands,
            key=lambda item: two_pi if (back_ang - item[3]) % two_pi == 0.0 else (back_ang - item[3]) % two_pi,
        )

    def walk(origin: int, first_item: Tuple[int, Tuple[int, int], int, float]) -> List[XY]:
        nbr, edge_key, travel_dir, _ = first_item
        visited.add(edge_key)
        path_ids = [origin, nbr]
        while True:
            current = path_ids[-1]
            if current == origin:
                break
            prev = path_ids[-2]
            nxt_item = pick_next(prev, current, travel_dir)
            if nxt_item is None:
                break
            nxt_node, nxt_edge, travel_dir, _ = nxt_item
            visited.add(nxt_edge)
            path_ids.append(nxt_node)
        coords = [(rep_x[nid], rep_y[nid]) for nid in path_ids]
        # 闭合环首尾共用同一个坐标元组，确保首尾逐位相等
        if len(coords) >= 2 and path_ids[0] == path_ids[-1]:
            coords[-1] = coords[0]
        return coords

    deg1_out: List[int] = []
    deg1_other: List[int] = []
    odd_high: List[int] = []
    deg2: List[int] = []
    even_high: List[int] = []
    for node, items in adj.items():
        deg = len(items)
        if deg == 1:
            if items[0][2] > 0:
                deg1_out.append(node)
            else:
                deg1_other.append(node)
        elif deg % 2 == 1:
            odd_high.append(node)
        elif deg == 2:
            deg2.append(node)
        else:
            even_high.append(node)

    polylines: List[List[XY]] = []
    for node in deg1_out + deg1_other + odd_high + deg2 + even_high:
        items = adj[node]
        ordered_items = [it for it in items if it[2] > 0] + [it for it in items if it[2] <= 0]
        for item in ordered_items:
            if item[1] in visited:
                continue
            polylines.append(walk(node, item))
    return polylines


def _extract_tri_values(active_tris: List[Triangle], key: str) -> np.ndarray:
    if key == "z":
        return np.array(
            [(p0.z, p1.z, p2.z) for tri in active_tris for p0, p1, p2 in (tri.vertex_points,)],
            dtype=float,
        ).reshape(-1, 3)
    if key == "design_z":
        return np.array(
            [(p0.design_z, p1.design_z, p2.design_z) for tri in active_tris for p0, p1, p2 in (tri.vertex_points,)],
            dtype=float,
        ).reshape(-1, 3)
    return np.array(
        [[getattr(p, key) for p in tri.vertex_points] for tri in active_tris],
        dtype=float,
    ).reshape(-1, 3)


def _trace(
    calculator: TINEarthworkCalculator,
    key: str,
    interval: float,
    active_tris: Optional[List[Triangle]] = None,
) -> List[Contour]:
    if active_tris is None:
        active_tris = [tri for tri in calculator.triangles if not tri.is_boundary]
    if not active_tris:
        return []
    tri_z = _extract_tri_values(active_tris, key)
    finite = np.isfinite(tri_z).all(axis=1)
    if not finite.any():
        return []
    if not finite.all():
        active_tris = [tri for tri, ok in zip(active_tris, finite.tolist()) if ok]
        tri_z = tri_z[finite]

    zmin = float(tri_z.min())
    zmax = float(tri_z.max())
    level_list = levels(zmin, zmax, interval)
    if not level_list or zmax <= zmin:
        return []

    z_scale = max(abs(zmin), abs(zmax), zmax - zmin, 1.0)
    z_tol = min(interval * 1e-9, z_scale * 1e-12)

    tri_min = tri_z.min(axis=1)
    tri_max = tri_z.max(axis=1)
    level_arr = np.asarray(level_list, dtype=float)
    idx_lo = np.searchsorted(level_arr, tri_min - z_tol, side="left")
    idx_hi = np.searchsorted(level_arr, tri_max + z_tol, side="right")
    keep = np.nonzero((tri_max - tri_min > z_tol) & (idx_hi > idx_lo))[0]
    if not len(keep):
        return []

    k_lo = idx_lo[keep]
    k_counts = (idx_hi - idx_lo)[keep]
    total = int(k_counts.sum())
    starts = np.cumsum(k_counts) - k_counts
    pair_tri = np.repeat(keep, k_counts)
    pair_lvl = np.repeat(k_lo, k_counts) + (np.arange(total, dtype=np.int64) - np.repeat(starts, k_counts))
    order = np.argsort(pair_lvl, kind="stable")
    pair_lvl = pair_lvl[order]
    pair_tri = pair_tri[order]

    bucket_counts = np.bincount(pair_lvl, minlength=len(level_list)).tolist()
    pair_tri_list = pair_tri.tolist()

    # 只为实际跨越至少一条等高线的三角形提取局部坐标，避免无用分配，同时统计局部跨度确定统一焊接容差
    ox, oy = calculator.origin
    local_corners: Dict[int, Tuple[XY, XY, XY]] = {}
    lxmin = lymin = float("inf")
    lxmax = lymax = float("-inf")
    for tid in keep.tolist():
        p0, p1, p2 = active_tris[tid].vertex_points
        c0 = (p0.x - ox, p0.y - oy)
        c1 = (p1.x - ox, p1.y - oy)
        c2 = (p2.x - ox, p2.y - oy)
        local_corners[tid] = (c0, c1, c2)
        for lx, ly in (c0, c1, c2):
            if lx < lxmin:
                lxmin = lx
            if lx > lxmax:
                lxmax = lx
            if ly < lymin:
                lymin = ly
            if ly > lymax:
                lymax = ly
    extent = max(lxmax - lxmin, lymax - lymin, 1.0) if lxmin <= lxmax else 1.0
    ulp_floor = max(abs(ox), abs(oy)) * 2e-14
    if ulp_floor > 0.0:
        weld_tol = max(extent * 1e-9, ulp_floor)
    else:
        weld_tol = max(extent * 1e-9, min(extent * 1e-6, 1e-8))
    tri_z_list = tri_z.tolist()

    contours: List[Contour] = []
    pos = 0
    for level, bcount in zip(level_list, bucket_counts):
        if not bcount:
            continue
        tri_ids = pair_tri_list[pos:pos + bcount]
        pos += bcount

        lvl_z_tol = min(interval * 1e-9, max(abs(level), zmax - zmin, 1.0) * 1e-12)
        segments: List[Tuple[XY, XY]] = []
        oriented_flags: List[bool] = []
        for tid in tri_ids:
            z0, z1, z2 = tri_z_list[tid]
            d0 = z0 - level
            d1 = z1 - level
            d2 = z2 - level
            if abs(d0) <= lvl_z_tol:
                d0 = 0.0
            if abs(d1) <= lvl_z_tol:
                d1 = 0.0
            if abs(d2) <= lvl_z_tol:
                d2 = 0.0
            if (d0 == 0.0 and d1 == 0.0 and d2 == 0.0) or (
                d0 > 0.0 and d1 > 0.0 and d2 > 0.0
            ) or (d0 < 0.0 and d1 < 0.0 and d2 < 0.0):
                continue
            p0, p1, p2 = local_corners[tid]
            crossing = _canonical_crossing(p0, p1, p2, d0, d1, d2)
            if len(crossing) != 2:
                continue
            u_pt, v_pt, is_dir = _orient_high_left(crossing[0], crossing[1], p0, p1, p2, d0, d1, d2)
            tri = active_tris[tid]
            if tri.is_clipped:
                clipped = calculator.clip_to_region(tri, u_pt, v_pt)
                for a, b in clipped:
                    segments.append(((a[0] - ox, a[1] - oy), (b[0] - ox, b[1] - oy)))
                    oriented_flags.append(is_dir)
            else:
                segments.append((u_pt, v_pt))
                oriented_flags.append(is_dir)

        if not segments:
            continue
        major = is_major(level, interval)
        for polyline in _chain_segments(segments, tol=weld_tol, oriented=oriented_flags):
            if len(polyline) >= 2:
                global_poly = [(px + ox, py + oy) for px, py in polyline]
                if polyline[0] == polyline[-1]:
                    global_poly[-1] = global_poly[0]
                contours.append(Contour(level, major, global_poly))
    return contours


def trace_contours(calculator: TINEarthworkCalculator, interval: Optional[float] = None,
                   design: bool = True) -> ContourSet:
    """在已计算的三角网上追踪地面（及设计面）等高线。interval 为空时自动选取。"""
    if not calculator.triangles:
        raise ValueError("请先计算")
    active_tris = [tri for tri in calculator.triangles if not tri.is_boundary]
    if interval is None:
        if not active_tris:
            return ContourSet(1.0)
        tri_z = _extract_tri_values(active_tris, "z")
        finite = tri_z[np.isfinite(tri_z)]
        if not len(finite):
            return ContourSet(1.0)
        interval = suggest_interval(float(finite.min()), float(finite.max()))
    else:
        interval = float(interval)
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("等高距必须大于 0")
    result = ContourSet(interval, natural=_trace(calculator, "z", interval, active_tris))
    if design:
        result.design = _trace(calculator, "design_z", interval, active_tris)
    return result

