"""
约束 Delaunay 三角剖分（特征线 / 地性线构网）。

先用 scipy 得到普通 Delaunay，再逐条插入约束边：删除被约束边穿过的三角形，
约束边两侧的空腔各自按 Delaunay 准则重新三角化（Anglada 1997 的伪多边形法）。
结果中每条约束边都是三角网的边，不受约束的部分仍是 Delaunay 三角网。

插入前先整理约束边：
- 恰好经过某个测点（距离不超过容差）的约束边在该点处拆开；
- 两条约束边在内部相交时，在交点处新增顶点并把两条边都拆开。
新增顶点记录它位于哪条（输入）约束边的什么位置，调用方据此给出高程。

所有坐标应为局部坐标（已减去原点），容差为绝对长度。
"""
from dataclasses import dataclass, field
from fractions import Fraction
import math
from typing import Dict, List, Optional, Sequence, Set, Tuple

import numpy as np
from scipy.spatial import Delaunay, QhullError

Edge = Tuple[int, int]
_ORIENT_ERRBOUND = 1e-14
_INCIRCLE_ERRBOUND = 1.1102230246251565e-14
_MAX_PREPARE_PASSES = 4


@dataclass
class AddedVertex:
    """约束边相交处新增的顶点：parents 为 [(输入约束边序号, 沿该边的参数 t ∈ (0, 1)), ...]。"""
    index: int
    parents: List[Tuple[int, float]]


@dataclass
class ConstrainedTriangulation:
    points: np.ndarray                    # (n + k, 2)：输入点 + 新增交点
    simplices: np.ndarray                 # (m, 3)，逆时针
    constrained_edges: Set[Edge] = field(default_factory=set)  # (小序号, 大序号)
    added: List[AddedVertex] = field(default_factory=list)
    coplanar: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))  # 未参与构网的点


def _orient(p, q, r) -> float:
    """>0：r 在 p→q 左侧（带精确有理数自适应降级，与 C++ 内核判定一致）。"""
    px, py = float(p[0]), float(p[1])
    qx, qy = float(q[0]), float(q[1])
    rx, ry = float(r[0]), float(r[1])
    ax, ay = qx - px, qy - py
    bx, by = rx - px, ry - py
    left = ax * by
    right = ay * bx
    det = left - right
    detsum = abs(left) + abs(right)
    if math.isfinite(det) and abs(det) > _ORIENT_ERRBOUND * detsum:
        return det
    if detsum == 0.0 and math.isfinite(det) and (ax == 0.0 or by == 0.0) and (ay == 0.0 or bx == 0.0):
        return 0.0
    exact = (Fraction(qx) - Fraction(px)) * (Fraction(ry) - Fraction(py)) - (
        Fraction(qy) - Fraction(py)
    ) * (Fraction(rx) - Fraction(px))
    val = float(exact)
    if val == 0.0 and exact != 0:
        return 1e-300 if exact > 0 else -1e-300
    return val


def _in_circle(a, b, c, d) -> float:
    """a、b、c 逆时针时，>0 表示 d 在其外接圆内（带精确有理数自适应降级）。"""
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    cx, cy = float(c[0]), float(c[1])
    dx, dy = float(d[0]), float(d[1])
    adx, ady = ax - dx, ay - dy
    bdx, bdy = bx - dx, by - dy
    cdx, cdy = cx - dx, cy - dy
    ad = adx * adx + ady * ady
    bd = bdx * bdx + bdy * bdy
    cd = cdx * cdx + cdy * cdy
    bdxcdy = bdx * cdy
    bdycdx = bdy * cdx
    cdxady = cdx * ady
    cdyadx = cdy * adx
    adxbdy = adx * bdy
    adybdx = ady * bdx
    det = ad * (bdxcdy - bdycdx) + bd * (cdxady - cdyadx) + cd * (adxbdy - adybdx)
    permanent = (
        (abs(bdxcdy) + abs(bdycdx)) * ad
        + (abs(cdxady) + abs(cdyadx)) * bd
        + (abs(adxbdy) + abs(adybdx)) * cd
    )
    if math.isfinite(det) and abs(det) > _INCIRCLE_ERRBOUND * permanent:
        return det
    if permanent == 0.0 and math.isfinite(det) and (
        (adx == 0.0 and ady == 0.0)
        or (bdx == 0.0 and bdy == 0.0)
        or (cdx == 0.0 and cdy == 0.0)
    ):
        return 0.0
    # 严格轴对齐矩形四顶点恒精确共圆，避免规则格网频繁进入有理数路径
    if (ax == dx and cy == dy and bx == cx and by == ay) or (
        ay == dy and cx == dx and by == cy and bx == ax
    ):
        return 0.0
    fadx, fady = Fraction(ax) - Fraction(dx), Fraction(ay) - Fraction(dy)
    fbdx, fbdy = Fraction(bx) - Fraction(dx), Fraction(by) - Fraction(dy)
    fcdx, fcdy = Fraction(cx) - Fraction(dx), Fraction(cy) - Fraction(dy)
    fad = fadx * fadx + fady * fady
    fbd = fbdx * fbdx + fbdy * fbdy
    fcd = fcdx * fcdx + fcdy * fcdy
    exact = (
        fad * (fbdx * fcdy - fbdy * fcdx)
        + fbd * (fcdx * fady - fcdy * fadx)
        + fcd * (fadx * fbdy - fady * fbdx)
    )
    val = float(exact)
    if val == 0.0 and exact != 0:
        return 1e-300 if exact > 0 else -1e-300
    return val


def _segment_crossing_params(
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    q1: Tuple[float, float],
    q2: Tuple[float, float],
) -> Optional[Tuple[float, float]]:
    """两线段在双方开区间内部严格相交时返回 (t, u) ∈ (0, 1)^2（小夹角自动回退精确有理数）。"""
    if (
        max(p1[0], p2[0]) < min(q1[0], q2[0])
        or max(q1[0], q2[0]) < min(p1[0], p2[0])
        or max(p1[1], p2[1]) < min(q1[1], q2[1])
        or max(q1[1], q2[1]) < min(p1[1], p2[1])
    ):
        return None
    if not (_orient(p1, p2, q1) * _orient(p1, p2, q2) < 0.0):
        return None
    if not (_orient(q1, q2, p1) * _orient(q1, q2, p2) < 0.0):
        return None
    rx = p2[0] - p1[0]
    ry = p2[1] - p1[1]
    sx = q2[0] - q1[0]
    sy = q2[1] - q1[1]
    len_r = math.hypot(rx, ry)
    len_s = math.hypot(sx, sy)
    denom = rx * sy - ry * sx
    if abs(denom) > 1e-12 * len_r * len_s:
        qpx = q1[0] - p1[0]
        qpy = q1[1] - p1[1]
        t = (qpx * sy - qpy * sx) / denom
        u = (qpx * ry - qpy * rx) / denom
    else:
        fp1x, fp1y = Fraction(p1[0]), Fraction(p1[1])
        fq1x, fq1y = Fraction(q1[0]), Fraction(q1[1])
        frx, fry = Fraction(p2[0]) - fp1x, Fraction(p2[1]) - fp1y
        fsx, fsy = Fraction(q2[0]) - fq1x, Fraction(q2[1]) - fq1y
        fdenom = frx * fsy - fry * fsx
        if fdenom == 0:
            return None
        fqpx, fqpy = fq1x - fp1x, fq1y - fp1y
        t = float((fqpx * fsy - fqpy * fsx) / fdenom)
        u = float((fqpx * fry - fqpy * frx) / fdenom)
    if not (math.isfinite(t) and math.isfinite(u)):
        return None
    if t <= 0.0:
        t = 1e-15
    elif t >= 1.0:
        t = 1.0 - 1e-15
    if u <= 0.0:
        u = 1e-15
    elif u >= 1.0:
        u = 1.0 - 1e-15
    return t, u


def _segment_crossing(p1, p2, q1, q2, tol: float) -> Optional[Tuple[float, float]]:
    """两线段在双方内部（离端点超过 tol）真正相交时返回 (t, u)，否则 None。"""
    p1t = (float(p1[0]), float(p1[1]))
    p2t = (float(p2[0]), float(p2[1]))
    q1t = (float(q1[0]), float(q1[1]))
    q2t = (float(q2[0]), float(q2[1]))
    hit = _segment_crossing_params(p1t, p2t, q1t, q2t)
    if hit is None:
        return None
    t, u = hit
    len_r = math.hypot(p2t[0] - p1t[0], p2t[1] - p1t[1])
    len_s = math.hypot(q2t[0] - q1t[0], q2t[1] - q1t[1])
    if (
        t * len_r <= tol
        or (1.0 - t) * len_r <= tol
        or u * len_s <= tol
        or (1.0 - u) * len_s <= tol
    ):
        return None
    return t, u


def _nearby(
    cells: Dict[Tuple[int, int], List[int]],
    points: List[Tuple[float, float]],
    px: float,
    py: float,
    tol: float,
    cell_size: float,
) -> Optional[int]:
    cx = math.floor(px / cell_size)
    cy = math.floor(py / cell_size)
    best: Optional[int] = None
    best_dist = tol
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for k in cells.get((cx + dx, cy + dy), ()):
                pk = points[k]
                dist = math.hypot(pk[0] - px, pk[1] - py)
                if dist <= best_dist and (best is None or dist < best_dist or k < best):
                    best_dist = dist
                    best = k
    return best


def _candidate_crossing_pairs(
    segs: Sequence[Edge], pts_local: Sequence[Tuple[float, float]], pad_tol: float
) -> List[Tuple[int, int]]:
    """自适应 X/Y 扫描线筛选可能相交的约束边对，避免南北向廊道退化为 O(S^2)。"""
    n_segs = len(segs)
    if n_segs < 2:
        return []
    xmins = [0.0] * n_segs
    xmaxs = [0.0] * n_segs
    ymins = [0.0] * n_segs
    ymaxs = [0.0] * n_segs
    sum_dx = 0.0
    sum_dy = 0.0
    for idx, (a, b) in enumerate(segs):
        ax, ay = pts_local[a]
        bx, by = pts_local[b]
        x0, x1 = (ax, bx) if ax <= bx else (bx, ax)
        y0, y1 = (ay, by) if ay <= by else (by, ay)
        xmins[idx] = x0
        xmaxs[idx] = x1
        ymins[idx] = y0
        ymaxs[idx] = y1
        sum_dx += x1 - x0
        sum_dy += y1 - y0
    x_span = max(xmaxs) - min(xmins)
    y_span = max(ymaxs) - min(ymins)
    if x_span == 0.0 and y_span > 0.0:
        use_x = False
    elif y_span == 0.0:
        use_x = True
    else:
        use_x = (sum_dx / n_segs) * y_span <= (sum_dy / n_segs) * x_span

    if use_x:
        boxes = [(xmins[i], ymins[i], xmaxs[i], ymaxs[i], i) for i in range(n_segs)]
    else:
        boxes = [(ymins[i], xmins[i], ymaxs[i], xmaxs[i], i) for i in range(n_segs)]
    boxes.sort(key=lambda item: item[0])

    pairs: List[Tuple[int, int]] = []
    for pos_i in range(n_segs):
        pmin_i, qmin_i, pmax_i, qmax_i, i = boxes[pos_i]
        pmax_pad = pmax_i + pad_tol
        qmin_pad = qmin_i - pad_tol
        qmax_pad = qmax_i + pad_tol
        a1, a2 = segs[i]
        for pos_j in range(pos_i + 1, n_segs):
            pmin_j, qmin_j, pmax_j, qmax_j, j = boxes[pos_j]
            if pmin_j > pmax_pad:
                break
            if qmax_j < qmin_pad or qmin_j > qmax_pad:
                continue
            b1, b2 = segs[j]
            if a1 == b1 or a1 == b2 or a2 == b1 or a2 == b2:
                continue
            pairs.append((i, j) if i < j else (j, i))
    pairs.sort()
    return pairs


def _project_param(
    px: float, py: float, p1: Tuple[float, float], p2: Tuple[float, float]
) -> float:
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    len2 = dx * dx + dy * dy
    if len2 <= 0.0:
        return 0.5
    t = ((px - p1[0]) * dx + (py - p1[1]) * dy) / len2
    if t <= 0.0:
        return 1e-15
    if t >= 1.0:
        return 1.0 - 1e-15
    return t


def prepare_segments(
    xy: np.ndarray, segments: Sequence[Edge], tol: float
) -> Tuple[np.ndarray, List[Edge], List[AddedVertex]]:
    """整理约束边：在交点处加点，在经过的测点处拆开。

    所有几何计算在局部平移坐标系下完成以保证 CGCS2000 大坐标精度；
    多轮收敛（最多 4 轮）保证近端点相交及容差吸附产生的次生交叉彻底消解。
    返回 (扩充后的点, 拆分后互不交叉、内部不含任何点的约束边, 新增顶点)。
    """
    tol = float(tol)
    if not math.isfinite(tol) or tol < 0.0:
        raise ValueError(f"容差 tol 必须为非负有限数：{tol}")
    xy = np.asarray(xy, dtype=float)
    if xy.size == 0:
        xy = np.empty((0, 2), dtype=float)
    elif xy.ndim != 2 or xy.shape[1] != 2:
        raise ValueError("测量点坐标应为二维 (x, y) 形式")
    if len(xy) and not np.all(np.isfinite(xy)):
        raise ValueError("测量点坐标包含无效数值，请检查坐标")

    n_xy = len(xy)
    ox = float(xy[0, 0]) if n_xy else 0.0
    oy = float(xy[0, 1]) if n_xy else 0.0
    local_base = xy - np.array([ox, oy], dtype=float) if n_xy else np.empty((0, 2), dtype=float)
    pts_local: List[Tuple[float, float]] = [(float(x), float(y)) for x, y in local_base.tolist()]

    segs: List[Edge] = []
    source: List[int] = []  # segs[k] 对应的输入约束边序号
    orig_endpoints: Dict[int, Edge] = {}
    for k, (a, b) in enumerate(segments):
        a, b = int(a), int(b)
        if not (0 <= a < n_xy and 0 <= b < n_xy):
            raise ValueError(f"约束边端点序号越界：({a}, {b})")
        if a != b:
            pa, pb = pts_local[a], pts_local[b]
            if math.hypot(pb[0] - pa[0], pb[1] - pa[1]) > tol:
                segs.append((a, b))
                source.append(k)
                orig_endpoints[k] = (a, b)

    if not segs:
        return xy.copy(), [], []

    new_points_local: List[Tuple[float, float]] = []
    new_points_global: List[Tuple[float, float]] = []
    added: List[AddedVertex] = []
    cells: Dict[Tuple[int, int], List[int]] = {}
    cell_size = tol if tol > 0.0 else 1e-12

    base_x_order: Optional[np.ndarray] = None
    base_x_sorted: Optional[np.ndarray] = None
    base_y_sorted: Optional[np.ndarray] = None

    for pass_idx in range(_MAX_PREPARE_PASSES):
        pass_tol = tol if pass_idx == 0 else 0.0
        pass_cell_size = pass_tol if pass_tol > 0.0 else 1e-12
        candidate_pairs = _candidate_crossing_pairs(segs, pts_local, pass_tol)
        seg_splits: List[Set[int]] = [set() for _ in range(len(segs))]
        found_crossing = False

        if pass_idx > 0 and candidate_pairs:
            # 次生交叉清理轮次用精确零容差索引全部已有新点
            exact_cells: Dict[Tuple[int, int], List[int]] = {}
            for v_i, (vx, vy) in enumerate(new_points_local):
                exact_cells.setdefault((math.floor(vx / pass_cell_size), math.floor(vy / pass_cell_size)), []).append(v_i)
            active_cells = exact_cells
        else:
            active_cells = cells

        # 1. 约束边两两求交（自适应扫描线 + 精确方向判定）
        for i, j in candidate_pairs:
            a1, a2 = segs[i]
            b1, b2 = segs[j]
            p1, p2 = pts_local[a1], pts_local[a2]
            q1, q2 = pts_local[b1], pts_local[b2]
            hit = _segment_crossing_params(p1, p2, q1, q2)
            if hit is None:
                continue
            found_crossing = True
            t, u = hit
            if t <= 0.5:
                px_l = p1[0] + t * (p2[0] - p1[0])
                py_l = p1[1] + t * (p2[1] - p1[1])
            else:
                s = t - 1.0
                px_l = p2[0] + s * (p2[0] - p1[0])
                py_l = p2[1] + s * (p2[1] - p1[1])

            # 交点落在既有测点容差内时复用最近测点并强制登记拆分（消除近端点漏拆导致残余交叉）
            existing_vertex: Optional[int] = None
            if base_x_order is None:
                base_x_order = np.argsort(local_base[:, 0], kind="stable")
                base_x_sorted = local_base[base_x_order, 0]
                base_y_sorted = local_base[base_x_order, 1]
            scale_pt = max(1.0, abs(px_l), abs(py_l))
            pad = pass_tol * (1.0 + 1e-9) + 1e-12 * scale_pt
            lo_e = int(np.searchsorted(base_x_sorted, px_l - pad, side="left"))
            hi_e = int(np.searchsorted(base_x_sorted, px_l + pad, side="right"))
            if lo_e < hi_e:
                dx_e = base_x_sorted[lo_e:hi_e] - px_l
                dy_e = base_y_sorted[lo_e:hi_e] - py_l
                dists_e = np.hypot(dx_e, dy_e)
                min_pos = int(np.argmin(dists_e))
                if float(dists_e[min_pos]) <= pass_tol:
                    existing_vertex = int(base_x_order[lo_e + min_pos])

            if existing_vertex is not None:
                if existing_vertex != a1 and existing_vertex != a2:
                    seg_splits[i].add(existing_vertex)
                if existing_vertex != b1 and existing_vertex != b2:
                    seg_splits[j].add(existing_vertex)
                continue

            src_i = source[i]
            src_j = source[j]
            if pass_idx == 0:
                parents = [(src_i, t), (src_j, u)]
            else:
                oa1, oa2 = orig_endpoints[src_i]
                ob1, ob2 = orig_endpoints[src_j]
                parents = [
                    (src_i, _project_param(px_l, py_l, pts_local[oa1], pts_local[oa2])),
                    (src_j, _project_param(px_l, py_l, pts_local[ob1], pts_local[ob2])),
                ]
            vertex = _nearby(active_cells, new_points_local, px_l, py_l, pass_tol, pass_cell_size)
            if vertex is not None:
                known = {k for k, _ in added[vertex].parents}
                added[vertex].parents.extend(item for item in parents if item[0] not in known)
                v_idx = added[vertex].index
            else:
                v_idx = n_xy + len(new_points_local)
                new_i = len(new_points_local)
                cell = (math.floor(px_l / pass_cell_size), math.floor(py_l / pass_cell_size))
                active_cells.setdefault(cell, []).append(new_i)
                if active_cells is not cells:
                    cells.setdefault((math.floor(px_l / cell_size), math.floor(py_l / cell_size)), []).append(new_i)
                added.append(AddedVertex(index=v_idx, parents=parents))
                new_points_local.append((px_l, py_l))
                new_points_global.append((ox + px_l, oy + py_l))
                pts_local.append((px_l, py_l))
            if v_idx != a1 and v_idx != a2:
                seg_splits[i].add(v_idx)
            if v_idx != b1 and v_idx != b2:
                seg_splits[j].add(v_idx)

        # 2. 在约束边内部经过的点（测点、交点、其他约束边的端点、以及精确共线点）处拆开
        all_local_arr = np.array(pts_local, dtype=float).reshape(-1, 2)
        x_order = np.argsort(all_local_arr[:, 0], kind="stable")
        sorted_x = all_local_arr[x_order, 0]
        sorted_y = all_local_arr[x_order, 1]

        edge_to_source: Dict[Edge, int] = {}
        any_bent = False
        any_split = False
        for idx, (a, b) in enumerate(segs):
            pa, pb = pts_local[a], pts_local[b]
            dx = pb[0] - pa[0]
            dy = pb[1] - pa[1]
            length = math.hypot(dx, dy)
            if length == 0.0:
                continue
            ux = dx / length
            uy = dy / length
            scale = max(1.0, length, abs(pa[0]), abs(pb[0]), abs(pa[1]), abs(pb[1]))
            col_eps = max(pass_tol, 1e-12 * scale)
            pad = col_eps * (1.0 + 1e-9) + 1e-12 * scale
            sxmin, sxmax = (pa[0], pb[0]) if pa[0] <= pb[0] else (pb[0], pa[0])
            symin, symax = (pa[1], pb[1]) if pa[1] <= pb[1] else (pb[1], pa[1])
            lo = int(np.searchsorted(sorted_x, sxmin - pad, side="left"))
            hi = int(np.searchsorted(sorted_x, sxmax + pad, side="right"))

            hit_set: Set[int] = set(seg_splits[idx])
            hit_set.discard(a)
            hit_set.discard(b)
            if lo < hi:
                y_slice = sorted_y[lo:hi]
                y_mask = (y_slice >= symin - pad) & (y_slice <= symax + pad)
                if y_mask.any():
                    cand = x_order[lo:hi][y_mask]
                    rel_x = all_local_arr[cand, 0] - pa[0]
                    rel_y = all_local_arr[cand, 1] - pa[1]
                    along = rel_x * ux + rel_y * uy
                    across = np.abs(rel_x * uy - rel_y * ux)
                    not_end = (cand != a) & (cand != b)
                    if pass_tol > 0.0:
                        tol_hit = not_end & (across <= pass_tol) & (along > pass_tol) & (along < length - pass_tol)
                        if tol_hit.any():
                            for k_val, ac_val in zip(cand[tol_hit].tolist(), across[tol_hit].tolist()):
                                hit_set.add(int(k_val))
                                if ac_val > 0.0:
                                    any_bent = True
                    else:
                        tol_hit = np.zeros(len(cand), dtype=bool)
                    # 补检精确共线点（覆盖 tol==0 非轴向边及 0 < along <= tol 的共线点，防止 _Mesh.insert 崩溃）
                    exact_cand = not_end & (~tol_hit) & (across <= col_eps) & (along > 0.0) & (along < length)
                    if exact_cand.any():
                        for k_val in cand[exact_cand].tolist():
                            k_int = int(k_val)
                            if _orient(pa, pb, pts_local[k_int]) == 0.0:
                                hit_set.add(k_int)

            if hit_set:
                any_split = True
                if seg_splits[idx]:
                    any_bent = True
                ordered_hits = sorted(
                    hit_set,
                    key=lambda k_int: ((pts_local[k_int][0] - pa[0]) * ux + (pts_local[k_int][1] - pa[1]) * uy, k_int),
                )
                chain = [a, *ordered_hits, b]
            else:
                chain = [a, b]
            src_k = source[idx]
            for u_v, v_v in zip(chain, chain[1:]):
                if u_v != v_v:
                    canon = (u_v, v_v) if u_v < v_v else (v_v, u_v)
                    edge_to_source.setdefault(canon, src_k)

        sorted_edges = sorted(edge_to_source)
        segs = sorted_edges
        source = [edge_to_source[e] for e in sorted_edges]
        if not found_crossing and not any_bent:
            break

    points = np.vstack([xy, np.array(new_points_global, dtype=float)]) if new_points_global else xy.copy()
    return points, sorted(segs), added


class _Mesh:
    """以有向边表示的三角网：half[(u, v)] = w 表示存在逆时针三角形 (u, v, w)。"""

    def __init__(self, points: np.ndarray, simplices: np.ndarray):
        self.p = points
        self._pts: List[Tuple[float, float]] = [(float(x), float(y)) for x, y in points.tolist()]
        self.half: Dict[Edge, int] = {}
        self.out: Dict[int, Set[int]] = {}
        self.locked: Set[Edge] = set()
        pts = self._pts
        deferred: List[Tuple[int, int, int]] = []
        for tri in simplices.tolist():
            a, b, c = tri
            o = _orient(pts[a], pts[b], pts[c])
            if o == 0.0:
                deferred.append((a, b, c))
                continue
            if o < 0.0:
                b, c = c, b
            self._add(a, b, c)
        # 延迟注册极罕见的零面积边界退化三角形，确保方向与邻接半边一致且绝不覆盖已有半边
        for a, b, c in deferred:
            if (a, b) in self.half or (b, c) in self.half or (c, a) in self.half:
                b, c = c, b
            if (a, b) not in self.half and (b, c) not in self.half and (c, a) not in self.half:
                self._add(a, b, c)

    def _add(self, a: int, b: int, c: int):
        for u, v, w in ((a, b, c), (b, c, a), (c, a, b)):
            self.half[(u, v)] = w
            self.out.setdefault(u, set()).add(v)

    def _remove(self, a: int, b: int, c: int):
        for u, v in ((a, b), (b, c), (c, a)):
            self.half.pop((u, v), None)
            adj = self.out.get(u)
            if adj is not None:
                adj.discard(v)

    def has_edge(self, a: int, b: int) -> bool:
        return (a, b) in self.half or (b, a) in self.half

    def insert(self, a: int, b: int, tol: float):
        pts = self._pts
        pending: List[Edge] = [(a, b)]
        max_splits = max(4, len(pts) + 1)
        splits = 0
        while pending:
            u, v = pending.pop()
            if u == v:
                continue
            canon = (u, v) if u < v else (v, u)
            if self.has_edge(u, v):
                self.locked.add(canon)
                continue
            if u not in self.out or v not in self.out:
                raise ValueError("约束边无法插入三角网：端点未参与构网")
            pu, pv = pts[u], pts[v]
            dx = pv[0] - pu[0]
            dy = pv[1] - pu[1]
            len2 = dx * dx + dy * dy
            if len2 == 0.0:
                continue

            # 若从 u 出发（或指向 u 的边界半边）存在精确共线且指向 v 方向的邻居，直接沿该点拆分避免报错
            collinear_mid: Optional[int] = None
            start: Optional[Tuple[int, int]] = None
            for nb in self.out.get(u, ()):
                pnb = pts[nb]
                o_nb = _orient(pu, pv, pnb)
                if o_nb == 0.0:
                    proj = (pnb[0] - pu[0]) * dx + (pnb[1] - pu[1]) * dy
                    if 0.0 < proj < len2:
                        collinear_mid = nb
                        break
                w = self.half[(u, nb)]
                pw = pts[w]
                if _orient(pu, pv, pw) == 0.0:
                    proj_w = (pw[0] - pu[0]) * dx + (pw[1] - pu[1]) * dy
                    if 0.0 < proj_w < len2:
                        collinear_mid = w
                        break
                if start is None and _orient(pu, pnb, pv) > 0.0 and _orient(pu, pw, pv) < 0.0:
                    start = (nb, w)
            if collinear_mid is not None:
                self.locked.add((u, collinear_mid) if u < collinear_mid else (collinear_mid, u))
                splits += 1
                if splits > max_splits:
                    raise ValueError("约束边插入未收敛，请检查特征线或测点拓扑")
                pending.append((collinear_mid, v))
                continue
            if start is None:
                raise ValueError("约束边无法插入三角网：端点不在网中，或约束边与测点共线")

            r, l = start
            crossed = [(u, r, l)]
            right = [r]
            left = [l]
            visited_diags: Set[Edge] = set()
            max_steps = len(self.half) + 1
            steps = 0
            while True:
                steps += 1
                diag = (l, r)
                if steps > max_steps or diag in visited_diags:
                    raise ValueError("约束边插入未收敛，请检查特征线或测点拓扑")
                visited_diags.add(diag)
                diag_canon = (l, r) if l < r else (r, l)
                if diag_canon in self.locked:
                    raise ValueError("约束边存在未消解的相交冲突，无法插入三角网")
                x = self.half.get(diag)
                if x is None:
                    raise ValueError("约束边超出三角网范围")
                crossed.append((l, r, x))
                if x == v:
                    for tri in crossed:
                        self._remove(*tri)
                    self._fill(u, v, left[::-1])
                    self._fill(v, u, right)
                    self.locked.add(canon)
                    break
                px = pts[x]
                side = _orient(pu, pv, px)
                if side == 0.0:
                    proj = (px[0] - pu[0]) * dx + (px[1] - pu[1]) * dy
                    if not (0.0 < proj < len2):
                        raise ValueError("约束边插入未收敛，请检查特征线或测点拓扑")
                    for tri in crossed:
                        self._remove(*tri)
                    self._fill(u, x, left[::-1])
                    self._fill(x, u, right)
                    self.locked.add((u, x) if u < x else (x, u))
                    splits += 1
                    if splits > max_splits:
                        raise ValueError("约束边插入未收敛，请检查特征线或测点拓扑")
                    pending.append((x, v))
                    break
                if side < 0.0:
                    r = x
                    right.append(x)
                else:
                    l = x
                    left.append(x)

    def _fill(self, u: int, v: int, chain: List[int]):
        """逆时针多边形 u→v→chain[0]→…→chain[-1]→u 的约束 Delaunay 三角化（用栈代替递归）。"""
        pts = self._pts
        stack = [(u, v, chain)]
        while stack:
            u, v, chain = stack.pop()
            if not chain:
                continue
            pu, pv = pts[u], pts[v]
            best = 0
            p_best = pts[chain[0]]
            for i in range(1, len(chain)):
                pi = pts[chain[i]]
                if _in_circle(pu, pv, p_best, pi) > 0.0:
                    best = i
                    p_best = pi
            c = chain[best]
            self._add(u, v, c)
            if best > 0:
                stack.append((c, v, chain[:best]))
            if best + 1 < len(chain):
                stack.append((u, c, chain[best + 1:]))

    def simplices(self) -> np.ndarray:
        """每个三角形只取一次（以最小序号顶点开头），保持逆时针。"""
        tris = [(u, v, w) for (u, v), w in self.half.items() if u < v and u < w]
        return np.array(sorted(tris), dtype=np.int64).reshape(-1, 3)


def constrained_delaunay(
    xy: np.ndarray, segments: Sequence[Edge] = (), tol: float = 1e-3
) -> ConstrainedTriangulation:
    """对点集 xy 做约束 Delaunay 三角剖分，segments 为必须保留为三角网边的点对。

    没有约束边时结果与 scipy.spatial.Delaunay 完全相同。
    """
    xy = np.asarray(xy, dtype=float)
    if xy.size == 0:
        xy = np.empty((0, 2), dtype=float)
    elif xy.ndim != 2 or xy.shape[1] != 2:
        raise ValueError("测量点坐标应为二维 (x, y) 形式")
    points, edges, added = prepare_segments(xy, segments, tol)
    if len(points) < 3:
        raise ValueError("测量点共线、重复或分布不足以构成三角形，请检查坐标")
    if not np.all(np.isfinite(points)):
        raise ValueError("测量点坐标包含无效数值，请检查坐标")
    # 大坐标（如 CGCS2000 7-8 位坐标）平移至局部原点后再交由 Qhull 构网，避免平方项精度损失；
    # 局部小坐标保持原值，确保无约束时与 scipy.spatial.Delaunay 结果完全一致。
    max_abs = float(np.max(np.abs(points)))
    span = float(np.max(points.max(axis=0) - points.min(axis=0)))
    if max_abs > 1e5 and span < max_abs * 0.5:
        origin = points[0] + (points - points[0]).mean(axis=0)
        tri_points = points - origin
    else:
        tri_points = points
    try:
        delaunay = Delaunay(tri_points)
    except QhullError as exc:
        raise ValueError("测量点共线、重复或分布不足以构成三角形，请检查坐标") from exc
    coplanar = delaunay.coplanar[:, 0].astype(np.int64) if len(delaunay.coplanar) else np.zeros(0, dtype=np.int64)
    if not edges:
        return ConstrainedTriangulation(points, delaunay.simplices.astype(np.int64), set(), added, coplanar)
    skipped = set(coplanar.tolist())
    bad = sorted({k for edge in edges for k in edge if k in skipped})
    if bad:
        raise ValueError(f"特征线端点与相邻测点距离过近，未参与构网（点序号 {bad[:10]}）")
    mesh = _Mesh(tri_points, delaunay.simplices)
    for a, b in edges:
        mesh.insert(a, b, tol)
    return ConstrainedTriangulation(points, mesh.simplices(), set(mesh.locked), added, coplanar)
