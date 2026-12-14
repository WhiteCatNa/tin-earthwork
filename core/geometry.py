"""
平面几何工具：多边形面积与积分、半平面裁剪、点在多边形内、边界相交检测。

大多边形（计算边界）用 numpy 向量化处理；三角形级的小多边形用纯 Python，
避免 numpy 小数组的调用开销。
"""
from fractions import Fraction
import math
from typing import List, Optional, Sequence, Tuple

import numpy as np

XY = Tuple[float, float]
_ORIENT_ERRBOUND = 1e-14  # 保守自适应过滤阈值（大于 IEEE 754 机器精度，仅近共线时回退精确有理数）
_EPS64 = 2.220446049250313e-16
_DEKKER_SPLIT = 134217729.0  # 2**27 + 1，用于无损乘法分解
_SWEEP_THRESHOLD = 64


def _two_prod(a: float, b: float) -> Tuple[float, float]:
    """Dekker 无损乘积分解：a * b = p + err（要求两因子非零且在安全量级范围内）。"""
    p = a * b
    ca = _DEKKER_SPLIT * a
    ah = ca - (ca - a)
    al = a - ah
    cb = _DEKKER_SPLIT * b
    bh = cb - (cb - b)
    bl = b - bh
    err = ((ah * bh - p) + ah * bl + al * bh) + al * bl
    return p, err


def _exact_mul_terms(a: float, x: float) -> Optional[Tuple[float, float]]:
    if a == 0.0 or x == 0.0:
        return 0.0, 0.0
    aa, ax = abs(a), abs(x)
    if 1e-140 <= aa <= 1e150 and 1e-140 <= ax <= 1e150:
        return _two_prod(a, x)
    return None


def _halfplane_value_exact(a: float, b: float, c: float, x: float, y: float) -> float:
    """高精度求 a*x + b*y + c，消除 CGCS2000 大坐标相消误差。"""
    t1 = _exact_mul_terms(a, x)
    t2 = _exact_mul_terms(b, y)
    if t1 is not None and t2 is not None:
        res = math.fsum((t1[0], t1[1], t2[0], t2[1], c))
        if math.isfinite(res):
            return res
    exact = Fraction(a) * Fraction(x) + Fraction(b) * Fraction(y) + Fraction(c)
    val = float(exact)
    if val == 0.0 and exact != 0:
        return 1e-300 if exact > 0 else -1e-300
    return val


def _interp_zero_edge(
    xi: float, yi: float, vi: float, xj: float, yj: float, vj: float
) -> XY:
    """沿异号边求线性过零点：从 |v| 较小端插值并在 |vi|==|vj| 时按端点序消歧，保证共享边一致与精度。"""
    avi = abs(vi)
    avj = abs(vj)
    if avi < avj or (avi == avj and (xi < xj or (xi == xj and yi <= yj))):
        denom = vi - vj
        if not math.isfinite(denom) or denom == 0.0:
            alt = 0.5 * vi - 0.5 * vj
            t = (0.5 * vi) / alt if (alt != 0.0 and math.isfinite(alt)) else 0.5
        else:
            t = vi / denom
        if not math.isfinite(t):
            t = 0.5
        elif t < 0.0:
            t = 0.0
        elif t > 1.0:
            t = 1.0
        return (xi + t * (xj - xi), yi + t * (yj - yi))
    denom = vj - vi
    if not math.isfinite(denom) or denom == 0.0:
        alt = 0.5 * vj - 0.5 * vi
        s = (0.5 * vj) / alt if (alt != 0.0 and math.isfinite(alt)) else 0.5
    else:
        s = vj / denom
    if not math.isfinite(s):
        s = 0.5
    elif s < 0.0:
        s = 0.0
    elif s > 1.0:
        s = 1.0
    return (xj + s * (xi - xj), yj + s * (yi - yj))


def _orient_exact_sign(
    px: float, py: float, qx: float, qy: float, rx: float, ry: float
) -> float:
    """对近共线三点用精确有理数求方向符号 (-1.0 / 0.0 / 1.0)，消除大坐标相消误差。"""
    if not (
        math.isfinite(px)
        and math.isfinite(py)
        and math.isfinite(qx)
        and math.isfinite(qy)
        and math.isfinite(rx)
        and math.isfinite(ry)
    ):
        return float("nan")
    exact = (Fraction(qx) - Fraction(px)) * (Fraction(ry) - Fraction(py)) - (
        Fraction(qy) - Fraction(py)
    ) * (Fraction(rx) - Fraction(px))
    if exact > 0:
        return 1.0
    if exact < 0:
        return -1.0
    return 0.0


def _orient_scalar(
    px: float, py: float, qx: float, qy: float, rx: float, ry: float
) -> float:
    """标量版方向判定，大坐标、近共线或上下溢时自动降级到精确有理数。"""
    ax = qx - px
    ay = qy - py
    bx = rx - px
    by = ry - py
    left = ax * by
    right = ay * bx
    value = left - right
    detsum = abs(left) + abs(right)
    if math.isfinite(value) and abs(value) > _ORIENT_ERRBOUND * detsum:
        return 1.0 if value > 0.0 else -1.0
    if detsum == 0.0 and math.isfinite(value) and (ax == 0.0 or by == 0.0) and (ay == 0.0 or bx == 0.0):
        return 0.0
    return _orient_exact_sign(px, py, qx, qy, rx, ry)


# ---------------------------------------------------------------------------
# 小多边形（纯 Python）
# ---------------------------------------------------------------------------

def polygon_integral(poly: Sequence[XY], values: Sequence[float]) -> Tuple[float, float]:
    """返回多边形的 (面积, ∫v dA)，v 为顶点上给定、在多边形内线性变化的函数。

    以第一个顶点作扇形剖分并保留有向面积，对凹多边形和 Sutherland–Hodgman
    产生的退化"桥边"同样精确；同时分离首顶点常值项以降低大基准值下的相消误差。
    """
    n = len(poly)
    if n < 3:
        return 0.0, 0.0
    if isinstance(poly, np.ndarray) and n > 16:
        arr = poly if poly.dtype == np.float64 else np.asarray(poly, dtype=float)
        vals = np.asarray(values, dtype=float)
        dx = arr[1:, 0] - arr[0, 0]
        dy = arr[1:, 1] - arr[0, 1]
        parts = (dx[:-1] * (dy[1:] - dy[:-1]) - dy[:-1] * (dx[1:] - dx[:-1])) * 0.5
        area = float(parts.sum())
        v0 = float(vals[0])
        dv = vals[1:] - v0
        integral = area * v0 + float(np.dot(parts, dv[:-1] + dv[1:]) / 3.0)
        if area < 0.0:
            return -area, -integral
        return area, integral
    pts = poly.tolist() if isinstance(poly, np.ndarray) else poly
    vals_seq = values.tolist() if isinstance(values, np.ndarray) else values
    x0, y0 = float(pts[0][0]), float(pts[0][1])
    v0 = float(vals_seq[0])
    area = 0.0
    delta_integral = 0.0
    for i in range(1, n - 1):
        x1, y1 = float(pts[i][0]) - x0, float(pts[i][1]) - y0
        x2, y2 = float(pts[i + 1][0]) - x0, float(pts[i + 1][1]) - y0
        part = (x1 * (y2 - y1) - y1 * (x2 - x1)) * 0.5
        area += part
        delta_integral += part * ((float(vals_seq[i]) - v0) + (float(vals_seq[i + 1]) - v0)) / 3.0
    integral = area * v0 + delta_integral
    if area < 0.0:
        return -area, -integral
    return float(area), float(integral)


def clip_by_sign(
    poly: Sequence[XY], values: Sequence[float], positive: bool
) -> Tuple[List[XY], List[float]]:
    """按线性函数的正负裁剪多边形，保留 v>=0（positive）或 v<=0 的部分。"""
    out_points: List[XY] = []
    out_values: List[float] = []
    count = len(poly)
    if not count:
        return out_points, out_values
    for i in range(count):
        j = i + 1 if i + 1 < count else 0
        vi, vj = float(values[i]), float(values[j])
        in_i = vi >= 0.0 if positive else vi <= 0.0
        in_j = vj >= 0.0 if positive else vj <= 0.0
        if in_i:
            out_points.append(poly[i])
            out_values.append(vi)
        # 端点恰为 0 时交点就是端点本身，已经（或即将）加入
        if in_i != in_j and vi != 0.0 and vj != 0.0 and math.isfinite(vi) and math.isfinite(vj):
            (xi, yi), (xj, yj) = poly[i], poly[j]
            out_points.append(_interp_zero_edge(float(xi), float(yi), vi, float(xj), float(yj), vj))
            out_values.append(0.0)
    return out_points, out_values


def zero_crossing_points(poly: Sequence[XY], values: Sequence[float]) -> List[XY]:
    """凸多边形边上线性函数为 0 的点（去重）；对挖填混合的三角形恰好两个。"""
    points: List[XY] = []
    count = len(poly)
    for i in range(count):
        j = i + 1 if i + 1 < count else 0
        vi, vj = float(values[i]), float(values[j])
        if vi == 0.0:
            xi, yi = poly[i]
            candidate = (float(xi), float(yi))
        elif (vi > 0.0 > vj) or (vi < 0.0 < vj):
            (xi, yi), (xj, yj) = poly[i], poly[j]
            candidate = _interp_zero_edge(float(xi), float(yi), vi, float(xj), float(yj), vj)
        else:
            continue
        if candidate not in points:
            points.append(candidate)
    return points


def linear_plane(p0: XY, p1: XY, p2: XY, v0: float, v1: float, v2: float, eps: float):
    """由三角形三顶点求线性函数 v = a*x + b*y + c；三角形退化或数值无效时返回 None。"""
    x0, y0 = float(p0[0]), float(p0[1])
    x1, y1 = float(p1[0]) - x0, float(p1[1]) - y0
    x2, y2 = float(p2[0]) - x0, float(p2[1]) - y0
    det = x1 * y2 - x2 * y1
    if det == 0.0 or not (abs(det) > eps) or not math.isfinite(det):
        return None
    fv0, fv1, fv2 = float(v0), float(v1), float(v2)
    dv1 = fv1 - fv0
    dv2 = fv2 - fv0
    a = (dv1 * y2 - dv2 * y1) / det
    b = (dv2 * x1 - dv1 * x2) / det
    c = fv0 - a * x0 - b * y0
    if not (math.isfinite(a) and math.isfinite(b) and math.isfinite(c)):
        return None
    return a, b, c


# ---------------------------------------------------------------------------
# 计算边界（numpy）
# ---------------------------------------------------------------------------

def signed_area(ring: np.ndarray) -> float:
    """多边形有向面积，逆时针为正（平移至首顶点并以边差分抑制大坐标与狭长多边形相消误差）。"""
    arr = np.asarray(ring, dtype=float)
    if arr.ndim != 2 or arr.shape[1] != 2 or len(arr) < 3:
        return 0.0
    x = arr[1:, 0] - arr[0, 0]
    y = arr[1:, 1] - arr[0, 1]
    terms = x[:-1] * (y[1:] - y[:-1]) - y[:-1] * (x[1:] - x[:-1])
    return float(np.sum(terms)) * 0.5


def normalize_ring(points: Sequence[XY]) -> np.ndarray:
    """去掉首尾重复与相邻重复顶点，并统一为逆时针方向。"""
    ring = [(float(point[0]), float(point[1])) for point in points]
    if len(ring) >= 2 and ring[0] == ring[-1]:
        ring = ring[:-1]
    cleaned: List[XY] = []
    for point in ring:
        if not cleaned or cleaned[-1] != point:
            cleaned.append(point)
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1]:
        cleaned.pop()
    array = np.array(cleaned, dtype=float).reshape(-1, 2)
    if signed_area(array) < 0.0:
        array = array[::-1].copy()
    return array


def _orientation(p: np.ndarray, q: np.ndarray, r: np.ndarray) -> np.ndarray:
    p_arr = np.asarray(p, dtype=float)
    q_arr = np.asarray(q, dtype=float)
    r_arr = np.asarray(r, dtype=float)
    ax = q_arr[..., 0] - p_arr[..., 0]
    ay = q_arr[..., 1] - p_arr[..., 1]
    bx = r_arr[..., 0] - p_arr[..., 0]
    by = r_arr[..., 1] - p_arr[..., 1]
    left = ax * by
    right = ay * bx
    value = left - right
    detsum = np.abs(left) + np.abs(right)
    bound = _ORIENT_ERRBOUND * detsum
    finite_in = (
        np.isfinite(p_arr[..., 0])
        & np.isfinite(p_arr[..., 1])
        & np.isfinite(q_arr[..., 0])
        & np.isfinite(q_arr[..., 1])
        & np.isfinite(r_arr[..., 0])
        & np.isfinite(r_arr[..., 1])
    )
    underflow = (detsum == 0.0) & (((ax != 0.0) & (by != 0.0)) | ((ay != 0.0) & (bx != 0.0)))
    uncertain = finite_in & (((np.abs(value) <= bound) & (bound > 0.0)) | ~np.isfinite(value) | underflow)
    if not np.any(uncertain):
        return np.sign(value)
    if np.ndim(value) == 0:
        return np.float64(
            _orient_exact_sign(
                float(p_arr[0]),
                float(p_arr[1]),
                float(q_arr[0]),
                float(q_arr[1]),
                float(r_arr[0]),
                float(r_arr[1]),
            )
        )
    sign = np.sign(value)
    bp, bq, br = np.broadcast_arrays(p_arr, q_arr, r_arr)
    for idx in np.argwhere(uncertain):
        key = tuple(idx)
        sign[key] = _orient_exact_sign(
            float(bp[key + (0,)]),
            float(bp[key + (1,)]),
            float(bq[key + (0,)]),
            float(bq[key + (1,)]),
            float(br[key + (0,)]),
            float(br[key + (1,)]),
        )
    return sign


def segments_cross(a: XY, b: XY, c: XY, d: XY) -> bool:
    """线段 ab 与 cd 是否严格相交（仅端点接触不算）。"""
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    cx, cy = float(c[0]), float(c[1])
    dx, dy = float(d[0]), float(d[1])
    if (
        max(ax, bx) < min(cx, dx)
        or max(cx, dx) < min(ax, bx)
        or max(ay, by) < min(cy, dy)
        or max(cy, dy) < min(ay, by)
    ):
        return False
    return (
        _orient_scalar(ax, ay, bx, by, cx, cy) * _orient_scalar(ax, ay, bx, by, dx, dy) < 0.0
        and _orient_scalar(cx, cy, dx, dy, ax, ay) * _orient_scalar(cx, cy, dx, dy, bx, by) < 0.0
    )


def _choose_sweep_x(
    xmin: np.ndarray, xmax: np.ndarray, ymin: np.ndarray, ymax: np.ndarray
) -> bool:
    """自适应选择 X/Y 扫描轴：避免南北向狭长廊道在单轴 X 扫描下退化为 O(N^2)。"""
    x_span = float(xmax.max() - xmin.min())
    y_span = float(ymax.max() - ymin.min())
    if x_span == 0.0 and y_span > 0.0:
        return False
    if y_span == 0.0:
        return True
    mean_dx = float((xmax - xmin).mean())
    mean_dy = float((ymax - ymin).mean())
    return mean_dx * y_span <= mean_dy * x_span


def ring_self_intersects(points: Sequence[XY]) -> bool:
    """闭合多边形是否有不相邻的边严格相交（大边数自动启用自适应 X/Y 扫描线加速）。"""
    ring = np.asarray(points, dtype=float).reshape(-1, 2)
    count = len(ring)
    if count < 4:
        return False
    starts = ring
    ends = np.roll(ring, -1, axis=0)
    exmin = np.minimum(starts[:, 0], ends[:, 0])
    exmax = np.maximum(starts[:, 0], ends[:, 0])
    eymin = np.minimum(starts[:, 1], ends[:, 1])
    eymax = np.maximum(starts[:, 1], ends[:, 1])
    valid = np.isfinite(exmin) & np.isfinite(exmax) & np.isfinite(eymin) & np.isfinite(eymax)
    valid_idx = np.flatnonzero(valid)
    if len(valid_idx) < 2:
        return False
    if len(valid_idx) >= _SWEEP_THRESHOLD:
        use_x = _choose_sweep_x(exmin[valid_idx], exmax[valid_idx], eymin[valid_idx], eymax[valid_idx])
        pmin, pmax, qmin, qmax = (exmin, exmax, eymin, eymax) if use_x else (eymin, eymax, exmin, exmax)
        order = valid_idx[np.argsort(pmin[valid_idx], kind="stable")]
        sorted_pmin = pmin[order]
        for pos in range(len(order) - 1):
            i = int(order[pos])
            hi = int(np.searchsorted(sorted_pmin, pmax[i], side="right"))
            if hi <= pos + 1:
                continue
            cand = order[pos + 1:hi]
            diff = np.abs(cand - i)
            mask = (diff > 1) & (diff < count - 1) & (qmax[cand] >= qmin[i]) & (qmin[cand] <= qmax[i])
            if not mask.any():
                continue
            cand = cand[mask]
            a, b = starts[i], ends[i]
            c, d = starts[cand], ends[cand]
            crossing = (_orientation(a, b, c) * _orientation(a, b, d) < 0.0) & (
                _orientation(c, d, a) * _orientation(c, d, b) < 0.0
            )
            if crossing.any():
                return True
        return False
    for i in range(count - 2):
        if not valid[i]:
            continue
        stop = count - 1 if i == 0 else count
        if i + 2 >= stop:
            continue
        cand = (
            valid[i + 2:stop]
            & (exmax[i + 2:stop] >= exmin[i])
            & (exmin[i + 2:stop] <= exmax[i])
            & (eymax[i + 2:stop] >= eymin[i])
            & (eymin[i + 2:stop] <= eymax[i])
        )
        if not cand.any():
            continue
        c = starts[i + 2:stop][cand]
        d = ends[i + 2:stop][cand]
        a, b = starts[i], ends[i]
        crossing = (_orientation(a, b, c) * _orientation(a, b, d) < 0.0) & (
            _orientation(c, d, a) * _orientation(c, d, b) < 0.0
        )
        if crossing.any():
            return True
    return False


def points_in_ring(xy: np.ndarray, ring: np.ndarray) -> np.ndarray:
    """射线法批量判断点是否在多边形内（无除法叉积判定 + 近边精确有理数降级，消除大坐标误差）。

    点按 y 排序后，每条边只处理 y 落在该边纵向范围内的点，
    总工作量约为 点数 × 水平线穿过边界的次数。
    """
    xy = np.asarray(xy, dtype=float).reshape(-1, 2)
    ring_arr = np.asarray(ring, dtype=float).reshape(-1, 2)
    if not len(xy) or len(ring_arr) < 3:
        return np.zeros(len(xy), dtype=bool)
    order = np.argsort(xy[:, 1], kind="stable")
    xs = xy[order, 0]
    ys = xy[order, 1]
    inside_sorted = np.zeros(len(xy), dtype=bool)
    ring_pts = ring_arr.tolist()
    n_ring = len(ring_pts)
    for i in range(n_ring):
        x1, y1 = ring_pts[i]
        x2, y2 = ring_pts[i + 1 if i + 1 < n_ring else 0]
        if not (math.isfinite(x1) and math.isfinite(y1) and math.isfinite(x2) and math.isfinite(y2)):
            continue
        if y1 == y2:
            continue
        upward = y2 > y1
        low, high = (y1, y2) if upward else (y2, y1)
        start = int(np.searchsorted(ys, low, side="left"))
        stop = int(np.searchsorted(ys, high, side="left"))
        if start >= stop:
            continue
        dx = x2 - x1
        dy = y2 - y1
        lx = xs[start:stop] - x1
        ly = ys[start:stop] - y1
        left = dx * ly
        right = dy * lx
        det = left - right
        # 向上边 (dy > 0)：x < x_edge <=> det > 0；向下边 (dy < 0)：x < x_edge <=> det < 0
        cross = (det > 0.0) if upward else (det < 0.0)
        detsum = np.abs(left) + np.abs(right)
        bound = _ORIENT_ERRBOUND * detsum
        finite_pts = np.isfinite(lx) & np.isfinite(ly)
        underflow = (detsum == 0.0) & (((dx != 0.0) & (ly != 0.0)) | ((dy != 0.0) & (lx != 0.0)))
        uncertain = finite_pts & (((np.abs(det) <= bound) & (bound > 0.0)) | ~np.isfinite(det) | underflow)
        if uncertain.any():
            for rel_idx in np.flatnonzero(uncertain).tolist():
                idx = start + rel_idx
                s = _orient_exact_sign(x1, y1, x2, y2, float(xs[idx]), float(ys[idx]))
                cross[rel_idx] = (s > 0.0) if upward else (s < 0.0)
        inside_sorted[start:stop] ^= cross
    inside = np.empty_like(inside_sorted)
    inside[order] = inside_sorted
    return inside


def clip_ring_halfplane(poly: np.ndarray, a: float, b: float, c: float) -> np.ndarray:
    """Sutherland–Hodgman：保留 a*x + b*y + c >= 0 的部分（局部锚点平移消除大坐标相消）。"""
    poly_arr = np.asarray(poly, dtype=float)
    if poly_arr.size == 0:
        return np.empty((0, 2), dtype=float)
    poly_arr = poly_arr.reshape(-1, 2)
    n = len(poly_arr)
    fa, fb, fc = float(a), float(b), float(c)
    if not (math.isfinite(fa) and math.isfinite(fb) and math.isfinite(fc)):
        return poly_arr[:0]

    # 选择首个有限顶点作为局部锚点并高精度求锚点处平面值 c0
    x0 = float(poly_arr[0, 0])
    y0 = float(poly_arr[0, 1])
    use_anchor = math.isfinite(x0) and math.isfinite(y0)
    if not use_anchor:
        finite_rows = np.flatnonzero(np.isfinite(poly_arr[:, 0]) & np.isfinite(poly_arr[:, 1]))
        if len(finite_rows):
            x0 = float(poly_arr[finite_rows[0], 0])
            y0 = float(poly_arr[finite_rows[0], 1])
            use_anchor = True

    if use_anchor:
        if x0 == 0.0 and y0 == 0.0:
            c0 = fc
        else:
            t1 = fa * x0
            t2 = fb * y0
            c0 = t1 + t2 + fc
            mag = abs(t1) + abs(t2) + abs(fc)
            if mag > 0.0 and (not math.isfinite(c0) or abs(c0) <= 1e-2 * mag):
                c0 = _halfplane_value_exact(fa, fb, fc, x0, y0)
    else:
        c0 = fc

    if n <= 32:
        pts = poly_arr.tolist()
        if use_anchor:
            sides = [(x - x0) * fa + (y - y0) * fb + c0 for x, y in pts]
        else:
            sides = [x * fa + y * fb + fc for x, y in pts]
        in_flags = [s >= 0.0 for s in sides]
        if all(in_flags):
            return poly_arr
        if not any(in_flags):
            return poly_arr[:0]
        out: List[XY] = []
        for i in range(n):
            j = i + 1 if i + 1 < n else 0
            in_i = in_flags[i]
            in_j = in_flags[j]
            si = sides[i]
            sj = sides[j]
            if in_i:
                out.append(pts[i])
            if in_i != in_j and si != 0.0 and sj != 0.0 and math.isfinite(si) and math.isfinite(sj):
                xi, yi = pts[i]
                xj, yj = pts[j]
                out.append(_interp_zero_edge(xi, yi, si, xj, yj, sj))
        return np.array(out, dtype=float).reshape(-1, 2)

    if use_anchor:
        side = (poly_arr[:, 0] - x0) * fa + (poly_arr[:, 1] - y0) * fb + c0
    else:
        side = poly_arr[:, 0] * fa + poly_arr[:, 1] * fb + fc
    inside = side >= 0.0
    if inside.all():
        return poly_arr
    if not inside.any():
        return poly_arr[:0]
    next_side = np.roll(side, -1)
    next_inside = np.roll(inside, -1)
    crossing = (
        (inside != next_inside)
        & (side != 0.0)
        & (next_side != 0.0)
        & np.isfinite(side)
        & np.isfinite(next_side)
    )
    if not crossing.any():
        return poly_arr[inside]
    cross_idx = np.flatnonzero(crossing)
    next_idx = (cross_idx + 1) % n
    s_curr = side[cross_idx]
    s_next = next_side[cross_idx]
    p_curr = poly_arr[cross_idx]
    p_next = poly_arr[next_idx]
    abs_c = np.abs(s_curr)
    abs_n = np.abs(s_next)
    tie_le = (p_curr[:, 0] < p_next[:, 0]) | ((p_curr[:, 0] == p_next[:, 0]) & (p_curr[:, 1] <= p_next[:, 1]))
    from_curr = (abs_c < abs_n) | ((abs_c == abs_n) & tie_le)
    denom = np.where(from_curr, s_curr - s_next, s_next - s_curr)
    num = np.where(from_curr, s_curr, s_next)
    valid_denom = np.isfinite(denom) & (denom != 0.0)
    safe_denom = np.where(valid_denom, denom, 1.0)
    alt_denom = np.where(from_curr, 0.5 * s_curr - 0.5 * s_next, 0.5 * s_next - 0.5 * s_curr)
    safe_alt = np.where(np.isfinite(alt_denom) & (alt_denom != 0.0), alt_denom, 1.0)
    w = np.where(valid_denom, num / safe_denom, (0.5 * num) / safe_alt)
    w = np.where(np.isfinite(w), np.clip(w, 0.0, 1.0), 0.5)
    inter_pts = np.where(
        from_curr[:, None],
        p_curr + w[:, None] * (p_next - p_curr),
        p_next + w[:, None] * (p_curr - p_next),
    )
    keep = np.empty(2 * n, dtype=bool)
    keep[0::2] = inside
    keep[1::2] = crossing
    pos = np.cumsum(keep) - 1
    out_arr = np.empty((int(pos[-1]) + 1, 2), dtype=float)
    out_arr[pos[0::2][inside]] = poly_arr[inside]
    out_arr[pos[1::2][cross_idx]] = inter_pts
    return out_arr


def clip_ring_to_triangle(ring: np.ndarray, triangle: Sequence[XY]) -> np.ndarray:
    """计算边界（可为凹多边形）与三角形的交。

    三条半平面均平移至对应边起点使常项恒为 0，彻底消除大坐标与狭长三角形相消误差；
    结果可能含零宽度的退化边，但面积和线性函数积分精确。
    """
    ring_arr = np.asarray(ring, dtype=float).reshape(-1, 2)
    if len(ring_arr) < 3:
        return ring_arr[:0]
    v0, v1, v2 = (np.asarray(point, dtype=float) for point in triangle)
    orient = _orient_scalar(
        float(v0[0]), float(v0[1]), float(v1[0]), float(v1[1]), float(v2[0]), float(v2[1])
    )
    if not math.isfinite(orient) or orient == 0.0:
        return ring_arr[:0]
    if orient < 0.0:
        v1, v2 = v2, v1
    # 包围盒快速剪枝
    txmin = min(float(v0[0]), float(v1[0]), float(v2[0]))
    txmax = max(float(v0[0]), float(v1[0]), float(v2[0]))
    tymin = min(float(v0[1]), float(v1[1]), float(v2[1]))
    tymax = max(float(v0[1]), float(v1[1]), float(v2[1]))
    if (
        ring_arr[:, 0].max() < txmin
        or ring_arr[:, 0].min() > txmax
        or ring_arr[:, 1].max() < tymin
        or ring_arr[:, 1].min() > tymax
    ):
        return ring_arr[:0]

    e0 = v1 - v0
    e2 = v0 - v2
    e1 = v2 - v1
    poly = ring_arr - v0
    # 边 v0->v1 与 v2->v0 均过 v0 原点，半平面常项精确为 0
    poly = clip_ring_halfplane(poly, -float(e0[1]), float(e0[0]), 0.0)
    if not len(poly):
        return poly
    poly = clip_ring_halfplane(poly, -float(e2[1]), float(e2[0]), 0.0)
    if not len(poly):
        return poly
    # 平移至 v1 原点后裁剪边 v1->v2，半平面常项亦精确为 0
    poly = poly - e0
    poly = clip_ring_halfplane(poly, -float(e1[1]), float(e1[0]), 0.0)
    if not len(poly):
        return poly
    return poly + v1


def _segment_hits_triangles(start: np.ndarray, end: np.ndarray, triangles: np.ndarray, eps: float) -> np.ndarray:
    """分离轴法判断线段与一批三角形是否接触（含边界，放宽 eps；局部差分消除大坐标误差）。"""
    count = len(triangles)
    hit = np.ones(count, dtype=bool)
    if not count:
        return hit
    rel_tri = triangles - start
    dx = float(end[0] - start[0])
    dy = float(end[1] - start[1])
    seg_len = math.hypot(dx, dy)
    if seg_len > 0.0:
        ux = dx / seg_len
        uy = dy / seg_len
        proj_n = -uy * rel_tri[:, :, 0] + ux * rel_tri[:, :, 1]
        hit &= (proj_n.max(axis=1) >= -eps) & (proj_n.min(axis=1) <= eps)
        if not hit.any():
            return hit
        proj_t = ux * rel_tri[:, :, 0] + uy * rel_tri[:, :, 1]
        hit &= (proj_t.max(axis=1) >= -eps) & (proj_t.min(axis=1) <= seg_len + eps)
        if not hit.any():
            return hit

    active = np.flatnonzero(hit)
    for i in range(3):
        if not len(active):
            break
        tris = triangles[active]
        v0 = tris[:, i]
        v1 = tris[:, (i + 1) % 3]
        v2 = tris[:, (i + 2) % 3]
        ex = v1[:, 0] - v0[:, 0]
        ey = v1[:, 1] - v0[:, 1]
        length = np.hypot(ex, ey)
        nonzero = length > 0.0
        if not nonzero.any():
            continue
        nx = np.zeros_like(ex)
        ny = np.zeros_like(ey)
        nx[nonzero] = -ey[nonzero] / length[nonzero]
        ny[nonzero] = ex[nonzero] / length[nonzero]
        opp_proj = (v2[:, 0] - v0[:, 0]) * nx + (v2[:, 1] - v0[:, 1]) * ny
        tri_min = np.minimum(0.0, opp_proj)
        tri_max = np.maximum(0.0, opp_proj)
        s0_proj = (start[0] - v0[:, 0]) * nx + (start[1] - v0[:, 1]) * ny
        s1_proj = (end[0] - v0[:, 0]) * nx + (end[1] - v0[:, 1]) * ny
        seg_min = np.minimum(s0_proj, s1_proj)
        seg_max = np.maximum(s0_proj, s1_proj)
        keep = (tri_max >= seg_min - eps) & (tri_min <= seg_max + eps)
        hit[active[~keep]] = False
        active = active[keep]
    return hit


def triangles_touching_ring(triangles: np.ndarray, ring: np.ndarray, eps: float) -> np.ndarray:
    """找出与边界线接触的三角形（保守：宁多勿漏，多出的只会多做一次精确裁剪）。

    三角形按 xmin 排序，每条边界边只检查 x 方向滑窗内的三角形；
    个别特别宽的三角形（凸包边缘的狭长三角形）单独全量检查。
    """
    triangles = np.asarray(triangles, dtype=float)
    ring = np.asarray(ring, dtype=float).reshape(-1, 2)
    count = len(triangles)
    touched = np.zeros(count, dtype=bool)
    if not count or len(ring) < 2:
        return touched
    eps_f = float(eps)
    if not math.isfinite(eps_f):
        return touched
    if eps_f < 0.0:
        eps_f = 0.0
    xmin = triangles[:, :, 0].min(axis=1)
    xmax = triangles[:, :, 0].max(axis=1)
    ymin = triangles[:, :, 1].min(axis=1)
    ymax = triangles[:, :, 1].max(axis=1)
    valid_tri = np.isfinite(xmin) & np.isfinite(xmax) & np.isfinite(ymin) & np.isfinite(ymax)
    if not valid_tri.any():
        return touched
    width = xmax - xmin
    limit = float(np.percentile(width[valid_tri], 99))
    wide = np.nonzero(valid_tri & (width > limit))[0]
    narrow = np.nonzero(valid_tri & (width <= limit))[0]
    order = narrow[np.argsort(xmin[narrow], kind="stable")]
    sorted_xmin = xmin[order]
    has_wide = len(wide) > 0

    for start, end in zip(ring, np.roll(ring, -1, axis=0)):
        if not (np.isfinite(start).all() and np.isfinite(end).all()):
            continue
        exmin, exmax = min(float(start[0]), float(end[0])) - eps_f, max(float(start[0]), float(end[0])) + eps_f
        eymin, eymax = min(float(start[1]), float(end[1])) - eps_f, max(float(start[1]), float(end[1])) + eps_f
        # 大坐标下给滑窗左界留出浮点余量，避免 ULP 舍入漏掉恰好宽于 limit 的三角形
        pad_limit = limit + 1e-9 * max(1.0, abs(exmin), limit)
        lo = np.searchsorted(sorted_xmin, exmin - pad_limit, side="left")
        hi = np.searchsorted(sorted_xmin, exmax, side="right")
        candidates = np.concatenate([order[lo:hi], wide]) if has_wide else order[lo:hi]
        if not len(candidates):
            continue
        overlap = (
            (xmax[candidates] >= exmin)
            & (xmin[candidates] <= exmax)
            & (ymax[candidates] >= eymin)
            & (ymin[candidates] <= eymax)
            & ~touched[candidates]
        )
        candidates = candidates[overlap]
        if not len(candidates):
            continue
        hit = _segment_hits_triangles(start, end, triangles[candidates], eps_f)
        touched[candidates[hit]] = True
    return touched


def _interp_segment_point(p: np.ndarray, q: np.ndarray, direction: np.ndarray, t: float) -> XY:
    """沿线段 p -> q 在参数 t 处取值，按近端点差分以保护大坐标精度。"""
    if t <= 0.5:
        return (float(p[0] + t * direction[0]), float(p[1] + t * direction[1]))
    s = t - 1.0
    return (float(q[0] + s * direction[0]), float(q[1] + s * direction[1]))


def clip_segment_to_ring(start: XY, end: XY, ring: np.ndarray, inside: bool = True) -> List[Tuple[XY, XY]]:
    """把线段裁剪到多边形内部，返回位于多边形内的子线段；inside=False 时返回位于多边形外的部分。"""
    p = np.asarray(start, dtype=float)
    q = np.asarray(end, dtype=float)
    if not (np.isfinite(p).all() and np.isfinite(q).all()):
        return []
    ring_arr = np.asarray(ring, dtype=float).reshape(-1, 2)
    if len(ring_arr) < 3:
        if inside:
            return []
        return [((float(p[0]), float(p[1])), (float(q[0]), float(q[1])))]
    direction = q - p
    seg_len = float(np.hypot(direction[0], direction[1]))
    params = [0.0, 1.0]
    if seg_len > 0.0:
        a = ring_arr
        b = np.roll(ring_arr, -1, axis=0)
        sxmin, sxmax = (float(p[0]), float(q[0])) if p[0] <= q[0] else (float(q[0]), float(p[0]))
        symin, symax = (float(p[1]), float(q[1])) if p[1] <= q[1] else (float(q[1]), float(p[1]))
        scale = max(1.0, abs(sxmin), abs(sxmax), abs(symin), abs(symax), seg_len)
        pad = 1e-11 * scale
        exmin = np.minimum(a[:, 0], b[:, 0])
        exmax = np.maximum(a[:, 0], b[:, 0])
        eymin = np.minimum(a[:, 1], b[:, 1])
        eymax = np.maximum(a[:, 1], b[:, 1])
        box_hit = (
            np.isfinite(exmin)
            & np.isfinite(exmax)
            & np.isfinite(eymin)
            & np.isfinite(eymax)
            & (exmax >= sxmin - pad)
            & (exmin <= sxmax + pad)
            & (eymax >= symin - pad)
            & (eymin <= symax + pad)
        )
        if box_hit.any():
            a_hit = a[box_hit]
            b_hit = b[box_hit]
            edge = b_hit - a_hit
            edge_len = np.hypot(edge[:, 0], edge[:, 1])
            denom = direction[0] * edge[:, 1] - direction[1] * edge[:, 0]
            diff = a_hit - p
            valid = np.abs(denom) > 1e-15 * seg_len * edge_len
            if valid.any():
                d_v = denom[valid]
                t = (diff[valid, 0] * edge[valid, 1] - diff[valid, 1] * edge[valid, 0]) / d_v
                u = (diff[valid, 0] * direction[1] - diff[valid, 1] * direction[0]) / d_v
                hits = (t > 1e-12) & (t < 1.0 - 1e-12) & (u >= -1e-12) & (u <= 1.0 + 1e-12)
                if hits.any():
                    params.extend(t[hits].tolist())
    params.sort()
    dedup: List[float] = [params[0]]
    for tp in params[1:]:
        if tp - dedup[-1] > 1e-12:
            dedup.append(tp)
    if dedup[-1] < 1.0:
        dedup[-1] = 1.0
    if len(dedup) < 2:
        return []
    t_arr = np.asarray(dedup, dtype=float)
    t_mids = 0.5 * (t_arr[:-1] + t_arr[1:])
    mids = np.where(
        (t_mids <= 0.5)[:, None],
        p + direction * t_mids[:, None],
        q + direction * (t_mids - 1.0)[:, None],
    )
    keep = points_in_ring(mids, ring_arr) == inside
    pieces: List[Tuple[XY, XY]] = []
    for t0, t1, inside_piece in zip(dedup, dedup[1:], keep.tolist()):
        if not inside_piece:
            continue
        piece = (
            _interp_segment_point(p, q, direction, t0),
            _interp_segment_point(p, q, direction, t1),
        )
        if pieces and pieces[-1][1] == piece[0]:
            pieces[-1] = (pieces[-1][0], piece[1])
        else:
            pieces.append(piece)
    return pieces


def rings_cross(a: np.ndarray, b: np.ndarray) -> bool:
    """两个闭合多边形是否有边严格相交（仅端点接触不算；大边数启用自适应 X/Y 扫描线）。"""
    a_arr = np.asarray(a, dtype=float).reshape(-1, 2)
    b_arr = np.asarray(b, dtype=float).reshape(-1, 2)
    if len(a_arr) < 2 or len(b_arr) < 2:
        return False
    a_start, a_end = a_arr, np.roll(a_arr, -1, axis=0)
    b_start, b_end = b_arr, np.roll(b_arr, -1, axis=0)
    axmin = np.minimum(a_start[:, 0], a_end[:, 0])
    axmax = np.maximum(a_start[:, 0], a_end[:, 0])
    aymin = np.minimum(a_start[:, 1], a_end[:, 1])
    aymax = np.maximum(a_start[:, 1], a_end[:, 1])
    bxmin = np.minimum(b_start[:, 0], b_end[:, 0])
    bxmax = np.maximum(b_start[:, 0], b_end[:, 0])
    bymin = np.minimum(b_start[:, 1], b_end[:, 1])
    bymax = np.maximum(b_start[:, 1], b_end[:, 1])
    va = np.flatnonzero(np.isfinite(axmin) & np.isfinite(axmax) & np.isfinite(aymin) & np.isfinite(aymax))
    vb = np.flatnonzero(np.isfinite(bxmin) & np.isfinite(bxmax) & np.isfinite(bymin) & np.isfinite(bymax))
    if not len(va) or not len(vb):
        return False
    if (
        axmax[va].max() < bxmin[vb].min()
        or bxmax[vb].max() < axmin[va].min()
        or aymax[va].max() < bymin[vb].min()
        or bymax[vb].max() < aymin[va].min()
    ):
        return False

    if len(va) * len(vb) >= _SWEEP_THRESHOLD * _SWEEP_THRESHOLD:
        all_xmin = np.concatenate([axmin[va], bxmin[vb]])
        all_xmax = np.concatenate([axmax[va], bxmax[vb]])
        all_ymin = np.concatenate([aymin[va], bymin[vb]])
        all_ymax = np.concatenate([aymax[va], bymax[vb]])
        use_x = _choose_sweep_x(all_xmin, all_xmax, all_ymin, all_ymax)
        if use_x:
            apmin, apmax, aqmin, aqmax = axmin, axmax, aymin, aymax
            bpmin, bpmax, bqmin, bqmax = bxmin, bxmax, bymin, bymax
        else:
            apmin, apmax, aqmin, aqmax = aymin, aymax, axmin, axmax
            bpmin, bpmax, bqmin, bqmax = bymin, bymax, bxmin, bxmax
        a_order = va[np.argsort(apmin[va], kind="stable")]
        b_order = vb[np.argsort(bpmin[vb], kind="stable")]
        a_spmin = apmin[a_order]
        b_spmin = bpmin[b_order]
        for i in a_order.tolist():
            lo = int(np.searchsorted(b_spmin, apmin[i], side="left"))
            hi = int(np.searchsorted(b_spmin, apmax[i], side="right"))
            if lo >= hi:
                continue
            cand = b_order[lo:hi]
            mask = (bqmax[cand] >= aqmin[i]) & (bqmin[cand] <= aqmax[i])
            if not mask.any():
                continue
            cand = cand[mask]
            p, q = a_start[i], a_end[i]
            bs, be = b_start[cand], b_end[cand]
            crossing = (_orientation(p, q, bs) * _orientation(p, q, be) < 0.0) & (
                _orientation(bs, be, p) * _orientation(bs, be, q) < 0.0
            )
            if crossing.any():
                return True
        for j in b_order.tolist():
            lo = int(np.searchsorted(a_spmin, bpmin[j], side="right"))
            hi = int(np.searchsorted(a_spmin, bpmax[j], side="right"))
            if lo >= hi:
                continue
            cand = a_order[lo:hi]
            mask = (aqmax[cand] >= bqmin[j]) & (aqmin[cand] <= bqmax[j])
            if not mask.any():
                continue
            cand = cand[mask]
            p, q = b_start[j], b_end[j]
            as_, ae = a_start[cand], a_end[cand]
            crossing = (_orientation(p, q, as_) * _orientation(p, q, ae) < 0.0) & (
                _orientation(as_, ae, p) * _orientation(as_, ae, q) < 0.0
            )
            if crossing.any():
                return True
        return False

    if len(va) > len(vb):
        a_start, a_end, b_start, b_end = b_start, b_end, a_start, a_end
        bxmin, bxmax, bymin, bymax = axmin, axmax, aymin, aymax
        va, vb = vb, va
    b_start_v = b_start[vb]
    b_end_v = b_end[vb]
    bxmin_v = bxmin[vb]
    bxmax_v = bxmax[vb]
    bymin_v = bymin[vb]
    bymax_v = bymax[vb]
    for i in va.tolist():
        p, q = a_start[i], a_end[i]
        pxmin, pxmax = (p[0], q[0]) if p[0] <= q[0] else (q[0], p[0])
        pymin, pymax = (p[1], q[1]) if p[1] <= q[1] else (q[1], p[1])
        cand = (bxmax_v >= pxmin) & (bxmin_v <= pxmax) & (bymax_v >= pymin) & (bymin_v <= pymax)
        if not cand.any():
            continue
        bs = b_start_v[cand]
        be = b_end_v[cand]
        crossing = (_orientation(p, q, bs) * _orientation(p, q, be) < 0.0) & (
            _orientation(bs, be, p) * _orientation(bs, be, q) < 0.0
        )
        if crossing.any():
            return True
    return False


def _points_on_ring_boundary(xy: np.ndarray, ring: np.ndarray) -> np.ndarray:
    """判断点集是否落在多边形边界边上（含端点，兼容大坐标浮点舍入容差）。"""
    xy = np.asarray(xy, dtype=float).reshape(-1, 2)
    ring_arr = np.asarray(ring, dtype=float).reshape(-1, 2)
    if not len(xy) or not len(ring_arr):
        return np.zeros(len(xy), dtype=bool)
    order = np.argsort(xy[:, 0], kind="stable")
    sx = xy[order, 0]
    sy = xy[order, 1]
    on_sorted = np.zeros(len(xy), dtype=bool)
    ring_pts = ring_arr.tolist()
    n_ring = len(ring_pts)
    for i in range(n_ring):
        x1, y1 = ring_pts[i]
        x2, y2 = ring_pts[i + 1 if i + 1 < n_ring else 0]
        if not (math.isfinite(x1) and math.isfinite(y1) and math.isfinite(x2) and math.isfinite(y2)):
            continue
        dx = x2 - x1
        dy = y2 - y1
        length = math.hypot(dx, dy)
        scale = max(1.0, abs(x1), abs(y1), abs(x2), abs(y2))
        tol = 8.0 * _EPS64 * scale + 1e-12 * length
        exmin, exmax = (x1, x2) if x1 <= x2 else (x2, x1)
        eymin, eymax = (y1, y2) if y1 <= y2 else (y2, y1)
        lo = int(np.searchsorted(sx, exmin - tol, side="left"))
        hi = int(np.searchsorted(sx, exmax + tol, side="right"))
        if lo >= hi:
            continue
        y_slice = sy[lo:hi]
        mask = (y_slice >= eymin - tol) & (y_slice <= eymax + tol) & (~on_sorted[lo:hi])
        if not mask.any():
            continue
        sub_idx = np.flatnonzero(mask) + lo
        px = sx[sub_idx]
        py = sy[sub_idx]
        rx = px - x1
        ry = py - y1
        if length == 0.0:
            hit = np.hypot(rx, ry) <= tol
        else:
            ux = dx / length
            uy = dy / length
            perp = np.abs(rx * uy - ry * ux)
            proj = rx * ux + ry * uy
            hit = (perp <= tol) & (proj >= -tol) & (proj <= length + tol)
        on_sorted[sub_idx[hit]] = True
    on = np.empty(len(xy), dtype=bool)
    on[order] = on_sorted
    return on


def _edge_split_midpoints(ring_a: np.ndarray, ring_b: np.ndarray) -> np.ndarray:
    """将 ring_a 每条边在被 ring_b 顶点穿过的内部位置拆分，返回全部子段中点。"""
    n_a = len(ring_a)
    if n_a < 2:
        return np.empty((0, 2), dtype=float)
    b_order = np.argsort(ring_b[:, 0], kind="stable") if len(ring_b) else np.empty(0, dtype=np.int64)
    bx = ring_b[b_order, 0] if len(ring_b) else np.empty(0, dtype=float)
    by = ring_b[b_order, 1] if len(ring_b) else np.empty(0, dtype=float)
    a_pts = ring_a.tolist()
    mids: List[XY] = []
    for i in range(n_a):
        x1, y1 = a_pts[i]
        x2, y2 = a_pts[i + 1 if i + 1 < n_a else 0]
        dx = x2 - x1
        dy = y2 - y1
        length = math.hypot(dx, dy)
        if length == 0.0 or not math.isfinite(length):
            continue
        ts = [0.0, 1.0]
        if len(bx):
            scale = max(1.0, abs(x1), abs(y1), abs(x2), abs(y2))
            tol = 8.0 * _EPS64 * scale + 1e-12 * length
            exmin, exmax = (x1, x2) if x1 <= x2 else (x2, x1)
            eymin, eymax = (y1, y2) if y1 <= y2 else (y2, y1)
            lo = int(np.searchsorted(bx, exmin - tol, side="left"))
            hi = int(np.searchsorted(bx, exmax + tol, side="right"))
            if lo < hi:
                y_slice = by[lo:hi]
                ymask = (y_slice >= eymin - tol) & (y_slice <= eymax + tol)
                if ymask.any():
                    ux = dx / length
                    uy = dy / length
                    rx = bx[lo:hi][ymask] - x1
                    ry = y_slice[ymask] - y1
                    perp = np.abs(rx * uy - ry * ux)
                    proj = rx * ux + ry * uy
                    hit = (perp <= tol) & (proj > tol) & (proj < length - tol)
                    if hit.any():
                        ts.extend((proj[hit] / length).tolist())
        if len(ts) == 2:
            mids.append((x1 + 0.5 * dx, y1 + 0.5 * dy))
        else:
            ts.sort()
            prev = ts[0]
            for curr in ts[1:]:
                if curr - prev > 1e-12:
                    tm = 0.5 * (prev + curr)
                    if tm <= 0.5:
                        mids.append((x1 + tm * dx, y1 + tm * dy))
                    else:
                        mids.append((x2 + (tm - 1.0) * dx, y2 + (tm - 1.0) * dy))
                    prev = curr
    return np.array(mids, dtype=float).reshape(-1, 2) if mids else np.empty((0, 2), dtype=float)


def _interior_point(ring: np.ndarray) -> Optional[Tuple[float, float]]:
    """在任意简单闭合多边形内部取一个严格内点（最大唯一 y 间距水平扫描线法）。"""
    if len(ring) < 3:
        return None
    ys = np.unique(ring[:, 1])
    if len(ys) < 2:
        return None
    gaps = np.diff(ys)
    best = int(np.argmax(gaps))
    y0, y1 = float(ys[best]), float(ys[best + 1])
    y_mid = y0 + 0.5 * (y1 - y0)
    if y_mid <= y0 or y_mid >= y1:
        return None
    ox = float(ring[0, 0])
    pts = ring.tolist()
    n = len(pts)
    xs: List[float] = []
    for i in range(n):
        x1, ye1 = pts[i]
        x2, ye2 = pts[i + 1 if i + 1 < n else 0]
        if (ye1 < y_mid < ye2) or (ye2 < y_mid < ye1):
            xs.append((x1 - ox) + (x2 - x1) * (y_mid - ye1) / (ye2 - ye1))
    if len(xs) < 2:
        return None
    xs.sort()
    best_span = 0.0
    best_x: Optional[float] = None
    for k in range(0, len(xs) - 1, 2):
        span = xs[k + 1] - xs[k]
        if span > best_span:
            best_span = span
            best_x = xs[k] + 0.5 * span
    if best_x is None:
        return None
    return (ox + best_x, y_mid)


def ring_inside_ring(inner: np.ndarray, outer: np.ndarray) -> bool:
    """inner 是否整个位于 outer 之内（允许共享边界顶点/边，兼容凹外边界与大坐标）。"""
    inner_arr = np.asarray(inner, dtype=float).reshape(-1, 2)
    outer_arr = np.asarray(outer, dtype=float).reshape(-1, 2)
    if not len(inner_arr) or len(outer_arr) < 3:
        return False
    if not (np.isfinite(inner_arr).all() and np.isfinite(outer_arr).all()):
        return False
    if signed_area(outer_arr) == 0.0:
        return False
    scale = max(1.0, float(np.max(np.abs(outer_arr))))
    bbox_tol = 16.0 * _EPS64 * scale
    if (
        inner_arr[:, 0].min() < outer_arr[:, 0].min() - bbox_tol
        or inner_arr[:, 0].max() > outer_arr[:, 0].max() + bbox_tol
        or inner_arr[:, 1].min() < outer_arr[:, 1].min() - bbox_tol
        or inner_arr[:, 1].max() > outer_arr[:, 1].max() + bbox_tol
    ):
        return False
    if len(inner_arr) >= 2 and rings_cross(inner_arr, outer_arr):
        return False
    verts_ok = points_in_ring(inner_arr, outer_arr) | _points_on_ring_boundary(inner_arr, outer_arr)
    if not verts_ok.all():
        return False
    if len(inner_arr) < 2:
        return True
    mids = _edge_split_midpoints(inner_arr, outer_arr)
    if len(mids):
        mids_ok = points_in_ring(mids, outer_arr) | _points_on_ring_boundary(mids, outer_arr)
        if not mids_ok.all():
            return False
    return True


def rings_overlap(a: np.ndarray, b: np.ndarray) -> bool:
    """两个多边形内部是否有正面积重叠（仅共顶点或共边不算重叠；修复完全重合与内接漏检）。"""
    a_arr = np.asarray(a, dtype=float).reshape(-1, 2)
    b_arr = np.asarray(b, dtype=float).reshape(-1, 2)
    if not len(a_arr) or not len(b_arr):
        return False
    if not (np.isfinite(a_arr).all() and np.isfinite(b_arr).all()):
        return False
    if (
        a_arr[:, 0].max() <= b_arr[:, 0].min()
        or b_arr[:, 0].max() <= a_arr[:, 0].min()
        or a_arr[:, 1].max() <= b_arr[:, 1].min()
        or b_arr[:, 1].max() <= a_arr[:, 1].min()
    ):
        return False
    if len(a_arr) >= 2 and len(b_arr) >= 2 and rings_cross(a_arr, b_arr):
        return True
    if len(b_arr) >= 3:
        if (points_in_ring(a_arr, b_arr) & ~_points_on_ring_boundary(a_arr, b_arr)).any():
            return True
    if len(a_arr) >= 3:
        if (points_in_ring(b_arr, a_arr) & ~_points_on_ring_boundary(b_arr, a_arr)).any():
            return True
    if len(a_arr) >= 2 and len(b_arr) >= 3:
        mids_a = _edge_split_midpoints(a_arr, b_arr)
        if len(mids_a) and (points_in_ring(mids_a, b_arr) & ~_points_on_ring_boundary(mids_a, b_arr)).any():
            return True
    if len(b_arr) >= 2 and len(a_arr) >= 3:
        mids_b = _edge_split_midpoints(b_arr, a_arr)
        if len(mids_b) and (points_in_ring(mids_b, a_arr) & ~_points_on_ring_boundary(mids_b, a_arr)).any():
            return True
    if len(a_arr) >= 3 and len(b_arr) >= 3:
        pt_a = _interior_point(a_arr)
        if pt_a is not None:
            pa = np.array([pt_a], dtype=float)
            if bool((points_in_ring(pa, b_arr) & ~_points_on_ring_boundary(pa, b_arr))[0]):
                return True
        pt_b = _interior_point(b_arr)
        if pt_b is not None:
            pb = np.array([pt_b], dtype=float)
            if bool((points_in_ring(pb, a_arr) & ~_points_on_ring_boundary(pb, a_arr))[0]):
                return True
    return False
