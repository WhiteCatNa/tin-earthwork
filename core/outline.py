"""沿测点外轮廓生成计算边界。

从测点三角网的凸包出发，反复去掉“外边过长”的边缘三角形（χ-shape 算法），
得到一个贴着测点的单连通多边形：顶点全是测点，内部处处有三角网覆盖。
"""
import heapq
import math
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy.spatial import Delaunay, QhullError

from core.geometry import signed_area

XY = Tuple[float, float]

# 默认“最长边”= 三角网边长的 95% 分位数 × 该倍数：规则测网上约为 2 倍点距，
# 凹角处会留下一个对角三角形；想完全贴合可把“最长边”改到略大于点距
DEFAULT_EDGE_FACTOR = 1.4
DEFAULT_EDGE_PERCENTILE = 95.0
# 三点叉积与两边长乘积之比小于该值时视为共线
COLLINEAR_TOLERANCE = 1e-10


def _triangulate(xy: Sequence[XY]) -> Tuple[np.ndarray, Delaunay]:
    """去重后构网，返回（去重后的原始坐标, 以形心为原点的三角网）。"""
    if xy is None:
        raw = np.empty((0, 2), dtype=float)
    else:
        data = xy if isinstance(xy, (np.ndarray, list, tuple)) else list(xy)
        raw = np.asarray(data, dtype=float)
    if raw.size == 0:
        points = np.empty((0, 2), dtype=float)
    elif raw.ndim != 2 or raw.shape[1] != 2:
        raise ValueError("测点坐标应为二维 (x, y) 序列")
    else:
        points = raw
    if len(points) and not np.isfinite(points).all():
        raise ValueError("测点坐标中有空值或非数字")
    unique = np.unique(points, axis=0)
    if len(unique) < 3:
        raise ValueError("至少需要 3 个位置不同的测点才能生成外轮廓")
    # 以首点为锚做局部差分，避免 CGCS2000 大坐标均值溢出与共线判定精度损失
    deltas = unique - unique[0]
    origin = unique[0] + deltas.mean(axis=0)
    centered = unique - origin
    if not np.isfinite(centered).all():
        raise ValueError("测点坐标超出有效数值范围，无法生成外轮廓")
    # 数值共线防御：避免大地坐标浮点舍入让 Qhull 产出极窄零面积退化三角形
    dists = np.hypot(deltas[:, 0], deltas[:, 1])
    farthest = int(np.argmax(dists))
    span = float(dists[farthest])
    if span <= 0.0 or not math.isfinite(span):
        raise ValueError("至少需要 3 个位置不同的测点才能生成外轮廓")
    ux = float(deltas[farthest, 0]) / span
    uy = float(deltas[farthest, 1]) / span
    max_perp = float(np.abs(deltas[:, 0] * uy - deltas[:, 1] * ux).max())
    if max_perp <= COLLINEAR_TOLERANCE * span:
        raise ValueError("测点全部在一条直线上，无法生成外轮廓")
    try:
        delaunay = Delaunay(centered)
    except QhullError as exc:
        raise ValueError("测点全部在一条直线上，无法生成外轮廓") from exc
    if not len(delaunay.simplices):
        raise ValueError("测点全部在一条直线上，无法生成外轮廓")
    return unique, delaunay


def _edge_lengths(delaunay: Delaunay) -> np.ndarray:
    simplices = delaunay.simplices
    if not len(simplices):
        return np.empty(0, dtype=float)
    points = delaunay.points
    # 利用 neighbors < tri 一次线性提取每条无向边（外边 neighbors == -1 < tri，内边仅由较大序号三角形计入）
    mask = delaunay.neighbors < np.arange(len(simplices))[:, None]
    parts: List[np.ndarray] = []
    for k, (i, j) in enumerate(((1, 2), (2, 0), (0, 1))):
        selected = mask[:, k]
        if selected.any():
            diff = points[simplices[selected, i]] - points[simplices[selected, j]]
            parts.append(np.hypot(diff[:, 0], diff[:, 1]))
    return np.concatenate(parts) if parts else np.empty(0, dtype=float)


def _round_up(value: float) -> float:
    """向上取成两位有效数字，界面上好读、好改。"""
    if not math.isfinite(value) or value <= 0.0:
        return 0.0
    exp = math.floor(math.log10(value)) - 1
    if exp < -307:
        return float(value)
    step = 10.0 ** exp
    if step == 0.0 or not math.isfinite(step):
        return float(value)
    rounded = float(f"{math.ceil(value / step - 1e-9) * step:.10g}")
    return rounded if math.isfinite(rounded) and rounded > 0.0 else float(value)


def _suggested_edge(delaunay: Delaunay) -> float:
    lengths = _edge_lengths(delaunay)
    if not len(lengths):
        return 0.0
    return _round_up(DEFAULT_EDGE_FACTOR * float(np.percentile(lengths, DEFAULT_EDGE_PERCENTILE)))


def default_outline_edge(xy: Sequence[XY]) -> float:
    """按测点疏密给出“最长边”的建议值（米）。"""
    return _suggested_edge(_triangulate(xy)[1])


def _is_collinear_mid(before: XY, point: XY, after: XY) -> bool:
    ax, ay = point[0] - before[0], point[1] - before[1]
    bx, by = after[0] - point[0], after[1] - point[1]
    len_a = math.hypot(ax, ay)
    len_b = math.hypot(bx, by)
    if len_a == 0.0 or len_b == 0.0:
        return True
    cross = ax * by - ay * bx
    along = ax * bx + ay * by
    return abs(cross) <= COLLINEAR_TOLERANCE * len_a * len_b and along > 0.0


def _drop_collinear(ring: List[XY]) -> List[XY]:
    """去掉落在相邻两点连线上的中间点（以上一个保留点为基准防止缓曲线累积坍缩）。"""
    count = len(ring)
    if count < 3:
        return list(ring)
    kept: List[XY] = []
    for index, point in enumerate(ring):
        before = kept[-1] if kept else ring[index - 1]
        after = ring[(index + 1) % count]
        if not _is_collinear_mid(before, point, after):
            kept.append(point)
    # 闭合环首尾交界处的冗余共线点再收敛一次
    changed = True
    while changed and len(kept) >= 3:
        changed = False
        if _is_collinear_mid(kept[-1], kept[0], kept[1]):
            kept.pop(0)
            changed = True
        elif len(kept) >= 3 and _is_collinear_mid(kept[-2], kept[-1], kept[0]):
            kept.pop()
            changed = True
    return kept if len(kept) >= 3 else ring


def outline_from_points(xy: Sequence[XY], max_edge: Optional[float] = None) -> List[XY]:
    """沿测点外轮廓生成边界多边形，参数见 outline_with_edge()。"""
    return outline_with_edge(xy, max_edge)[0]


def outline_with_edge(xy: Sequence[XY], max_edge: Optional[float] = None) -> Tuple[List[XY], float]:
    """沿测点外轮廓生成边界多边形，返回（多边形, 实际采用的最长边）。

    max_edge：轮廓上相邻两点的连线不超过这个长度（米），除非再去掉就会把区域切断。
    None 取 default_outline_edge() 的建议值；0 或负数不收缩，返回凸包。
    """
    if max_edge is not None:
        max_edge = float(max_edge)
        if not math.isfinite(max_edge):
            raise ValueError("最长边必须是有限数字")
    unique, delaunay = _triangulate(xy)
    if max_edge is None:
        max_edge = _suggested_edge(delaunay)

    local = delaunay.points
    simplices = delaunay.simplices
    neighbors = delaunay.neighbors.copy()   # neighbors[t, k]：顶点 k 对面那条边另一侧的三角形，-1 为没有
    alive = np.ones(len(simplices), dtype=bool)
    on_outline = np.zeros(len(local), dtype=bool)

    bnd_tris, bnd_sides = np.nonzero(neighbors == -1)
    if len(bnd_tris):
        a_idx = simplices[bnd_tris, (bnd_sides + 1) % 3]
        b_idx = simplices[bnd_tris, (bnd_sides + 2) % 3]
        on_outline[a_idx] = True
        on_outline[b_idx] = True

    if max_edge > 0 and len(bnd_tris):
        lx = local[:, 0].tolist()
        ly = local[:, 1].tolist()
        next_side = (1, 2, 0)
        prev_side = (2, 0, 1)
        diff = local[a_idx] - local[b_idx]
        bnd_lens = np.hypot(diff[:, 0], diff[:, 1]).tolist()
        heap: List[Tuple[float, int, int]] = [
            (-length, t, s)
            for length, t, s in zip(bnd_lens, bnd_tris.tolist(), bnd_sides.tolist())
            if length > max_edge
        ]
        heapq.heapify(heap)
        while heap:
            negative_length, tri, k = heapq.heappop(heap)
            if -negative_length <= max_edge:
                break
            if not alive[tri]:
                continue
            apex = int(simplices[tri, k])
            if on_outline[apex]:
                continue   # 对面的顶点已在轮廓上：去掉这个三角形会把区域切断或挤成一个点相连
            alive[tri] = False
            on_outline[apex] = True
            for other in (next_side[k], prev_side[k]):
                inner = int(neighbors[tri, other])
                if inner < 0 or not alive[inner]:
                    continue
                nb_row = neighbors[inner]
                if nb_row[0] == tri:
                    side = 0
                elif nb_row[1] == tri:
                    side = 1
                elif nb_row[2] == tri:
                    side = 2
                else:
                    continue
                nb_row[side] = -1
                ea = int(simplices[inner, next_side[side]])
                eb = int(simplices[inner, prev_side[side]])
                length = math.hypot(lx[ea] - lx[eb], ly[ea] - ly[eb])
                if length > max_edge:
                    heapq.heappush(heap, (-length, inner, side))

    # 把剩下的外边首尾相接连成环
    links: Dict[int, List[int]] = {}
    out_tris, out_sides = np.nonzero((neighbors == -1) & alive[:, None])
    if len(out_tris):
        out_a = simplices[out_tris, (out_sides + 1) % 3].tolist()
        out_b = simplices[out_tris, (out_sides + 2) % 3].tolist()
        for a, b in zip(out_a, out_b):
            links.setdefault(a, []).append(b)
            links.setdefault(b, []).append(a)
    if not links:
        raise ValueError("无法从测点生成有效外轮廓")
    start = min(links)
    order = [start]
    previous, current = None, start
    limit = len(links)
    while len(order) <= limit:
        adj = links[current]
        if len(adj) != 2:
            raise ValueError("测点外轮廓拓扑退化，无法闭合为单连通边界")
        first, second = adj
        following = second if first == previous else first
        if following == start:
            break
        order.append(following)
        previous, current = current, following
    else:
        raise ValueError("测点外轮廓拓扑退化，无法闭合为单连通边界")

    if len(order) < 3 or len(order) != limit:
        raise ValueError("测点外轮廓拓扑退化，无法闭合为单连通边界")

    ring = _drop_collinear([(float(unique[index, 0]), float(unique[index, 1])) for index in order])
    if signed_area(np.asarray(ring, dtype=float)) < 0.0:
        ring = list(reversed(ring))
    return ring, float(max_edge)
