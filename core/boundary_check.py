"""计算边界的检查：交叉、重复点、测点覆盖，以及把交叉的连线顺序理顺。"""
import math
from typing import List, Optional, Sequence, Tuple

import numpy as np
from scipy.spatial import ConvexHull, QhullError

from core.geometry import (
    _choose_sweep_x,
    _halfplane_value_exact,
    _orientation,
    clip_ring_halfplane,
    signed_area,
)

XY = Tuple[float, float]

# 有效边数达到该阈值时启用自适应 X/Y 扫描线加速自交检测
_SWEEP_THRESHOLD = 64
# 共线退化判定相对容差（与 outline.py 保持一致）
_COLLINEAR_TOL = 1e-10


def _as_xy_array(points: Sequence[XY]) -> np.ndarray:
    if points is None:
        return np.empty((0, 2), dtype=float)
    data = points if isinstance(points, (np.ndarray, list, tuple)) else list(points)
    raw = np.asarray(data, dtype=float)
    if raw.size == 0:
        return np.empty((0, 2), dtype=float)
    if raw.ndim != 2 or raw.shape[1] != 2:
        raise ValueError("坐标序列应为二维 (x, y) 形式")
    return raw


def _edge_boxes(starts: np.ndarray, ends: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    xmin = np.minimum(starts[:, 0], ends[:, 0])
    xmax = np.maximum(starts[:, 0], ends[:, 0])
    ymin = np.minimum(starts[:, 1], ends[:, 1])
    ymax = np.maximum(starts[:, 1], ends[:, 1])
    return xmin, xmax, ymin, ymax


def _first_crossing(points: np.ndarray) -> Optional[Tuple[int, int]]:
    """返回一对严格相交的边 (i, j)（i < j；大边数启用自适应 X/Y 扫描线加速），无交叉返回 None。"""
    count = len(points)
    if count < 4:
        return None
    starts = points
    ends = np.roll(points, -1, axis=0)
    xmin, xmax, ymin, ymax = _edge_boxes(starts, ends)
    valid = np.isfinite(xmin) & np.isfinite(xmax) & np.isfinite(ymin) & np.isfinite(ymax)
    valid_idx = np.flatnonzero(valid)
    if len(valid_idx) < 2:
        return None
    if len(valid_idx) >= _SWEEP_THRESHOLD:
        use_x = _choose_sweep_x(xmin[valid_idx], xmax[valid_idx], ymin[valid_idx], ymax[valid_idx])
        pmin, pmax, qmin, qmax = (xmin, xmax, ymin, ymax) if use_x else (ymin, ymax, xmin, xmax)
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
            hit = (_orientation(a, b, c) * _orientation(a, b, d) < 0.0) & (
                _orientation(c, d, a) * _orientation(c, d, b) < 0.0
            )
            if hit.any():
                j = int(cand[int(np.nonzero(hit)[0][0])])
                return (i, j) if i < j else (j, i)
        return None
    for i in range(count - 2):
        if not valid[i]:
            continue
        j_start = i + 2
        j_stop = count - 1 if i == 0 else count
        if j_start >= j_stop:
            continue
        overlap = (
            valid[j_start:j_stop]
            & (xmax[j_start:j_stop] >= xmin[i])
            & (xmin[j_start:j_stop] <= xmax[i])
            & (ymax[j_start:j_stop] >= ymin[i])
            & (ymin[j_start:j_stop] <= ymax[i])
        )
        if not overlap.any():
            continue
        cand = np.nonzero(overlap)[0] + j_start
        a, b = starts[i], ends[i]
        c, d = starts[cand], ends[cand]
        hit = (_orientation(a, b, c) * _orientation(a, b, d) < 0.0) & (
            _orientation(c, d, a) * _orientation(c, d, b) < 0.0
        )
        if hit.any():
            return i, int(cand[int(np.nonzero(hit)[0][0])])
    return None


def find_crossings(ring: Sequence[XY]) -> List[Tuple[int, int]]:
    """互相交叉的边（i, j），i < j；第 i 条边连接第 i 点和下一点，最后一条回到起点。

    判定与 ring_self_intersects 相同：只算严格相交，相邻的边不算。
    """
    points = _as_xy_array(ring)
    count = len(points)
    crossings: List[Tuple[int, int]] = []
    if count < 4:
        return crossings
    starts = points
    ends = np.roll(points, -1, axis=0)
    xmin, xmax, ymin, ymax = _edge_boxes(starts, ends)
    valid = np.isfinite(xmin) & np.isfinite(xmax) & np.isfinite(ymin) & np.isfinite(ymax)
    valid_idx = np.flatnonzero(valid)
    if len(valid_idx) < 2:
        return crossings

    if len(valid_idx) >= _SWEEP_THRESHOLD:
        use_x = _choose_sweep_x(xmin[valid_idx], xmax[valid_idx], ymin[valid_idx], ymax[valid_idx])
        pmin, pmax, qmin, qmax = (xmin, xmax, ymin, ymax) if use_x else (ymin, ymax, xmin, xmax)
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
            hit = (_orientation(a, b, c) * _orientation(a, b, d) < 0.0) & (
                _orientation(c, d, a) * _orientation(c, d, b) < 0.0
            )
            if hit.any():
                for j in cand[hit].tolist():
                    crossings.append((i, j) if i < j else (j, i))
        crossings.sort()
        return crossings

    for i in range(count - 2):
        if not valid[i]:
            continue
        j_start = i + 2
        j_stop = count - 1 if i == 0 else count
        if j_start >= j_stop:
            continue
        overlap = (
            valid[j_start:j_stop]
            & (xmax[j_start:j_stop] >= xmin[i])
            & (xmin[j_start:j_stop] <= xmax[i])
            & (ymax[j_start:j_stop] >= ymin[i])
            & (ymin[j_start:j_stop] <= ymax[i])
        )
        if not overlap.any():
            continue
        cand = np.nonzero(overlap)[0] + j_start
        a, b = starts[i], ends[i]
        c, d = starts[cand], ends[cand]
        hit = (_orientation(a, b, c) * _orientation(a, b, d) < 0.0) & (
            _orientation(c, d, a) * _orientation(c, d, b) < 0.0
        )
        if hit.any():
            crossings.extend((i, j) for j in cand[hit].tolist())
    return crossings


def duplicate_vertices(ring: Sequence[XY]) -> List[int]:
    """与前面某个点重合的顶点序号（第二次及以后出现的）。"""
    seen = set()
    duplicates = []
    for index, point in enumerate(ring):
        key = (float(point[0]), float(point[1]))
        if key in seen:
            duplicates.append(index)
        else:
            seen.add(key)
    return duplicates


def untangle(ring: Sequence[XY]) -> List[XY]:
    """在不增删点的前提下调整连线顺序，直到没有交叉（2-opt）。

    每次把一对交叉的边换成不交叉的连法（中间一段倒过来），周长严格变短，所以一定会停下。
    起点不变；原来的顺序大体对、只有几处接错时，改动也只在出错的地方。
    """
    points = [(float(x), float(y)) for x, y in ring]
    count = len(points)
    if any(not (math.isfinite(x) and math.isfinite(y)) for x, y in points):
        raise ValueError("边界坐标中有空值或非数字")
    if len(set(points)) != count:
        raise ValueError("边界里有重复的点，先删掉重复点再理顺")
    if count < 4:
        return points
    arr = np.array(points, dtype=float)
    for _ in range(max(1, 4 * count * count)):
        crossing = _first_crossing(arr)
        if crossing is None:
            return [(float(x), float(y)) for x, y in arr.tolist()]
        i, j = crossing
        arr[i + 1:j + 1] = arr[i + 1:j + 1][::-1].copy()
    raise ValueError("连线顺序理不顺，请检查边界点")


def convex_hull(xy: Sequence[XY]) -> Optional[List[XY]]:
    """测点的凸包（逆时针）——三角网覆盖的范围；测点不足或共线时返回 None。"""
    raw = _as_xy_array(xy)
    if len(raw) < 3 or not np.isfinite(raw).all():
        return None
    points = np.unique(raw, axis=0)
    if len(points) < 3:
        return None
    deltas = points - points[0]
    origin = points[0] + deltas.mean(axis=0)
    centered = points - origin
    if not np.isfinite(centered).all():
        return None
    dists = np.hypot(deltas[:, 0], deltas[:, 1])
    farthest = int(np.argmax(dists))
    span = float(dists[farthest])
    if span <= 0.0 or not math.isfinite(span):
        return None
    ux = float(deltas[farthest, 0]) / span
    uy = float(deltas[farthest, 1]) / span
    if float(np.abs(deltas[:, 0] * uy - deltas[:, 1] * ux).max()) <= _COLLINEAR_TOL * span:
        return None
    try:
        hull = ConvexHull(centered)
    except QhullError:
        return None
    if not math.isfinite(hull.volume) or hull.volume <= 0.0:
        return None
    return [(float(points[index, 0]), float(points[index, 1])) for index in hull.vertices]


def covered_area(ring: Sequence[XY], hull: Sequence[XY]) -> float:
    """边界内落在凸包（测点覆盖范围）里的面积。"""
    boundary = _as_xy_array(ring)
    region = _as_xy_array(hull)
    if len(boundary) < 3 or len(region) < 3:
        return 0.0
    if not (np.isfinite(boundary).all() and np.isfinite(region).all()):
        return 0.0
    # 包围盒不相交时直接短路
    if (
        boundary[:, 0].max() < region[:, 0].min()
        or boundary[:, 0].min() > region[:, 0].max()
        or boundary[:, 1].max() < region[:, 1].min()
        or boundary[:, 1].min() > region[:, 1].max()
    ):
        return 0.0
    origin = region[0] + (region - region[0]).mean(axis=0)  # 以凸包中心为原点且避免大坐标均值溢出
    clipped = boundary - origin
    region = region - origin
    region_area = signed_area(region)
    if region_area == 0.0:
        return 0.0
    if region_area < 0.0:
        region = region[::-1]
    for start, end in zip(region, np.roll(region, -1, axis=0)):
        # 逆时针凸包的每条边，保留左侧：a·x + b·y + c >= 0（高精度求常项 c 消除相消误差）
        a, b = float(start[1] - end[1]), float(end[0] - start[0])
        if a == 0.0 and b == 0.0:
            continue
        c = _halfplane_value_exact(-a, -b, 0.0, float(start[0]), float(start[1]))
        clipped = clip_ring_halfplane(clipped, a, b, c)
        if not len(clipped):
            return 0.0
    return abs(signed_area(clipped))


def edge_lengths(ring: Sequence[XY]) -> List[float]:
    """每个点到下一点的边长，最后一个是回到起点的闭合边。"""
    points = _as_xy_array(ring)
    if len(points) < 2:
        return []
    diff = np.roll(points, -1, axis=0) - points
    return np.hypot(diff[:, 0], diff[:, 1]).tolist()
