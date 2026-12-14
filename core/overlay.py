"""
两个三角网的叠加（overlay）：两期土方对比用。

前期、后期各自是分片线性曲面，但折线（三角形边）位置不同。把两个三角网叠在一起，
每个前期三角形与每个相交的后期三角形求交，得到的凸多边形内两期地面都是线性的，
高差也就是线性的；再扇形剖分成三角形，交给现有的 TIN 方量计算，结果是精确的。
"""
import math
from collections import defaultdict
from typing import DefaultDict, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np

from core import parallel

XY = Tuple[float, float]
_Edge = Tuple[float, float, float, float]
_TriEdges = Tuple[_Edge, _Edge, _Edge]

# 网格单边最大格数：避免极端狭长/局部超密点云导致格距过小或 int64 溢出
_MAX_GRID_SIDE = 4096.0
# 单个三角形覆盖网格数超过该值时改入 oversized 列表，防止超长边三角形撑爆哈希表
_MAX_CELLS_PER_TRI = 64
# 前期大三角形查询网格数超过该值且 Python 格网循环代价高于向量化筛选时，退化为 numpy 包围盒筛选
_MAX_QUERY_CELLS = 256
_VECTOR_FALLBACK_RATIO = 16
# 退化/共线狭长三角形的相对叉积阈值（高于 IEEE 754 float64 舍入噪声 ~1e-15）
_DEGEN_DET_REL = 1e-14
# 超过该绝对坐标量级（如 CGCS2000 7~8 位大地坐标）时先平移至局部锚点再裁剪
_LARGE_COORD_THRESHOLD = 1e4


def _ccw(triangle: Sequence[XY]) -> List[XY]:
    (x0, y0), (x1, y1), (x2, y2) = triangle
    if (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0) < 0:
        return [(x0, y0), (x2, y2), (x1, y1)]
    return [(x0, y0), (x1, y1), (x2, y2)]


def clip_convex(subject: List[XY], clip: List[XY]) -> List[XY]:
    """Sutherland–Hodgman：凸多边形 subject 与逆时针凸多边形 clip 的交。"""
    count = len(clip)
    if not subject or count < 3:
        return []
    ox, oy = clip[0]
    shift = (
        math.isfinite(ox)
        and math.isfinite(oy)
        and (abs(ox) > _LARGE_COORD_THRESHOLD or abs(oy) > _LARGE_COORD_THRESHOLD)
    )
    if shift:
        output = [(x - ox, y - oy) for x, y in subject]
        clip_pts = [(x - ox, y - oy) for x, y in clip]
    else:
        output = subject
        clip_pts = clip
    applied = False
    for i in range(count):
        if not output:
            return []
        ax, ay = clip_pts[i]
        bx, by = clip_pts[(i + 1) % count]
        ex, ey = bx - ax, by - ay
        if ex == 0.0 and ey == 0.0:
            continue
        applied = True
        points = output
        output = []
        px, py = points[-1]
        prev_side = ex * (py - ay) - ey * (px - ax)
        for cx, cy in points:
            side = ex * (cy - ay) - ey * (cx - ax)
            if side >= 0.0:
                if prev_side < 0.0 and side > 0.0:
                    denom = prev_side - side
                    t = prev_side / denom if denom != 0.0 else 0.5
                    if t < 0.0:
                        t = 0.0
                    elif t > 1.0:
                        t = 1.0
                    output.append((px + t * (cx - px), py + t * (cy - py)))
                output.append((cx, cy))
            elif prev_side > 0.0:
                denom = prev_side - side
                t = prev_side / denom if denom != 0.0 else 0.5
                if t < 0.0:
                    t = 0.0
                elif t > 1.0:
                    t = 1.0
                output.append((px + t * (cx - px), py + t * (cy - py)))
            px, py, prev_side = cx, cy, side
    if not applied:
        return []
    return [(x + ox, y + oy) for x, y in output] if shift else output


def _clip_by_edges(subject: List[XY], edges: _TriEdges) -> List[XY]:
    """使用预计算的逆时针三角形边 (ax, ay, ex, ey) 执行 Sutherland–Hodgman 裁剪。"""
    output = subject
    for ax, ay, ex, ey in edges:
        if not output:
            return []
        points = output
        output = []
        px, py = points[-1]
        prev_side = ex * (py - ay) - ey * (px - ax)
        for cx, cy in points:
            side = ex * (cy - ay) - ey * (cx - ax)
            if side >= 0.0:
                if prev_side < 0.0 and side > 0.0:
                    denom = prev_side - side
                    t = prev_side / denom if denom != 0.0 else 0.5
                    if t < 0.0:
                        t = 0.0
                    elif t > 1.0:
                        t = 1.0
                    output.append((px + t * (cx - px), py + t * (cy - py)))
                output.append((cx, cy))
            elif prev_side > 0.0:
                denom = prev_side - side
                t = prev_side / denom if denom != 0.0 else 0.5
                if t < 0.0:
                    t = 0.0
                elif t > 1.0:
                    t = 1.0
                output.append((px + t * (cx - px), py + t * (cy - py)))
            px, py, prev_side = cx, cy, side
    return output


def _polygon_area(poly: Sequence[XY]) -> float:
    """以首顶点作扇形剖分求有向面积，大坐标下无相消精度损失。"""
    count = len(poly)
    if count < 3:
        return 0.0
    x0, y0 = poly[0]
    x1, y1 = poly[1]
    dx1, dy1 = x1 - x0, y1 - y0
    total = 0.0
    for i in range(2, count):
        x2, y2 = poly[i]
        dx2, dy2 = x2 - x0, y2 - y0
        total += dx1 * dy2 - dx2 * dy1
        dx1, dy1 = dx2, dy2
    return total * 0.5


class _TriangleIndex:
    """后期三角形的均匀网格索引，按包围盒查询候选。"""

    def __init__(self, tri_b: np.ndarray, area_tol: float = 0.0):
        v0 = tri_b[:, 0]
        v1 = tri_b[:, 1]
        v2 = tri_b[:, 2]
        e0 = v1 - v0
        e1 = v2 - v0
        e2 = v2 - v1
        cross = e0[:, 0] * e1[:, 1] - e0[:, 1] * e1[:, 0]
        scale = np.maximum(
            np.maximum(e0[:, 0] * e0[:, 0] + e0[:, 1] * e0[:, 1], e1[:, 0] * e1[:, 0] + e1[:, 1] * e1[:, 1]),
            e2[:, 0] * e2[:, 0] + e2[:, 1] * e2[:, 1],
        )
        min_cross = max(2.0 * float(area_tol), 0.0)
        valid = (np.abs(cross) > min_cross) & (np.abs(cross) > scale * _DEGEN_DET_REL) & np.isfinite(cross)
        if not valid.any():
            self.empty = True
            return
        self.empty = False
        self.valid = valid

        b_min = tri_b.min(axis=1)
        b_max = tri_b.max(axis=1)
        self.b_xmin = b_min[:, 0]
        self.b_ymin = b_min[:, 1]
        self.b_xmax = b_max[:, 0]
        self.b_ymax = b_max[:, 1]

        vb_min = b_min[valid]
        vb_max = b_max[valid]
        ox = float(vb_min[:, 0].min())
        oy = float(vb_min[:, 1].min())
        xmax = float(vb_max[:, 0].max())
        ymax = float(vb_max[:, 1].max())
        self.ox = ox
        self.oy = oy
        self.xmax = xmax
        self.ymax = ymax

        spans = np.maximum(vb_max - vb_min, 0.0).max(axis=1)
        pos_spans = spans[spans > 0.0]
        median_span = float(np.median(pos_spans)) if len(pos_spans) else 1.0
        extent = max(xmax - ox, ymax - oy)
        min_cell = extent / _MAX_GRID_SIDE if (extent > 0.0 and math.isfinite(extent)) else 0.0
        cell = max(median_span, min_cell) if (median_span > 0.0 and math.isfinite(median_span)) else (min_cell or 1.0)
        self.cell = cell

        valid_indices = np.nonzero(valid)[0]
        lo_x = np.floor((vb_min[:, 0] - ox) / cell).astype(np.int64)
        lo_y = np.floor((vb_min[:, 1] - oy) / cell).astype(np.int64)
        hi_x = np.floor((vb_max[:, 0] - ox) / cell).astype(np.int64)
        hi_y = np.floor((vb_max[:, 1] - oy) / cell).astype(np.int64)
        self.grid_max_x = int(hi_x.max())
        self.grid_max_y = int(hi_y.max())

        buckets: DefaultDict[Tuple[int, int], List[int]] = defaultdict(list)
        oversized: List[int] = []
        entries: List[Optional[Tuple[float, float, float, float, _TriEdges]]] = [None] * len(tri_b)

        for idx, tri, cr, bxmin, bymin, bxmax, bymax, ix0, iy0, ix1, iy1 in zip(
            valid_indices.tolist(),
            tri_b[valid_indices].tolist(),
            cross[valid_indices].tolist(),
            vb_min[:, 0].tolist(),
            vb_min[:, 1].tolist(),
            vb_max[:, 0].tolist(),
            vb_max[:, 1].tolist(),
            lo_x.tolist(),
            lo_y.tolist(),
            hi_x.tolist(),
            hi_y.tolist(),
        ):
            (px0, py0), (px1, py1), (px2, py2) = tri
            if cr < 0.0:
                px1, py1, px2, py2 = px2, py2, px1, py1
            edges: _TriEdges = (
                (px0, py0, px1 - px0, py1 - py0),
                (px1, py1, px2 - px1, py2 - py1),
                (px2, py2, px0 - px2, py0 - py2),
            )
            entries[idx] = (bxmin, bymin, bxmax, bymax, edges)
            if (ix1 - ix0 + 1) * (iy1 - iy0 + 1) > _MAX_CELLS_PER_TRI:
                oversized.append(idx)
            else:
                for i in range(ix0, ix1 + 1):
                    for j in range(iy0, iy1 + 1):
                        buckets[(i, j)].append(idx)

        self.buckets = buckets
        self.oversized = oversized
        self.entries = entries
        self.has_oversized = bool(oversized)
        if oversized:
            ov_idx = np.array(oversized, dtype=np.int64)
            ov_xmin = self.b_xmin[ov_idx]
            ov_ymin = self.b_ymin[ov_idx]
            ov_xmax = self.b_xmax[ov_idx]
            ov_ymax = self.b_ymax[ov_idx]
            self.ov_gxmin = float(ov_xmin.min())
            self.ov_gymin = float(ov_ymin.min())
            self.ov_gxmax = float(ov_xmax.max())
            self.ov_gymax = float(ov_ymax.max())
            if len(oversized) <= 64:
                self.ov_boxes: Optional[List[Tuple[int, float, float, float, float]]] = list(
                    zip(oversized, ov_xmin.tolist(), ov_ymin.tolist(), ov_xmax.tolist(), ov_ymax.tolist())
                )
                self.ov_arrays = None
            else:
                self.ov_boxes = None
                self.ov_arrays = (ov_idx, ov_xmin, ov_ymin, ov_xmax, ov_ymax)
        else:
            self.ov_gxmin = self.ov_gymin = self.ov_gxmax = self.ov_gymax = 0.0
            self.ov_boxes = None
            self.ov_arrays = None


class OverlayCells(NamedTuple):
    """叠加结果，按 (前期三角形序号, 后期三角形序号) 排序。

    第 k 个交集多边形的顶点是 points[offsets[k]:offsets[k] + sizes[k]]。
    """
    points: np.ndarray   # (顶点总数, 2)
    sizes: np.ndarray    # 每个多边形的顶点数
    tri_a: np.ndarray    # 所在前期三角形序号
    tri_b: np.ndarray    # 所在后期三角形序号

    @property
    def count(self) -> int:
        return len(self.sizes)


def _empty_cells() -> OverlayCells:
    return OverlayCells(
        points=np.empty((0, 2), dtype=float),
        sizes=np.empty(0, dtype=np.int64),
        tri_a=np.empty(0, dtype=np.int64),
        tri_b=np.empty(0, dtype=np.int64),
    )


def _pack(cells: List[Tuple[List[XY], int, int]]) -> OverlayCells:
    """多边形列表转为紧凑数组（浮点值不变），便于进程间传输和批量处理。"""
    count = len(cells)
    if not count:
        return _empty_cells()
    return OverlayCells(
        points=np.array([point for polygon, _, _ in cells for point in polygon], dtype=float).reshape(-1, 2),
        sizes=np.fromiter((len(polygon) for polygon, _, _ in cells), dtype=np.int64, count=count),
        tri_a=np.fromiter((ia for _, ia, _ in cells), dtype=np.int64, count=count),
        tri_b=np.fromiter((ib for _, _, ib in cells), dtype=np.int64, count=count),
    )


def _overlay_range(tri_a: np.ndarray, rows: range, index: _TriangleIndex, area_tol: float) -> OverlayCells:
    if index.empty or not len(rows):
        return _empty_cells()

    cell = index.cell
    ox, oy = index.ox, index.oy
    gb_xmax, gb_ymax = index.xmax, index.ymax
    grid_max_x, grid_max_y = index.grid_max_x, index.grid_max_y
    buckets_get = index.buckets.get
    has_oversized = index.has_oversized
    ov_gxmin, ov_gymin, ov_gxmax, ov_gymax = (
        index.ov_gxmin, index.ov_gymin, index.ov_gxmax, index.ov_gymax
    )
    ov_boxes = index.ov_boxes
    ov_arrays = index.ov_arrays
    entries = index.entries
    b_xmin_arr, b_ymin_arr = index.b_xmin, index.b_ymin
    b_xmax_arr, b_ymax_arr = index.b_xmax, index.b_ymax
    valid_b = index.valid
    b_count = len(entries)
    floor = math.floor
    min_cross = max(2.0 * area_tol, 0.0)

    pts: List[XY] = []
    sizes: List[int] = []
    tri_a_out: List[int] = []
    tri_b_out: List[int] = []

    tri_list = tri_a[rows.start:rows.stop:rows.step].tolist()
    with parallel.gc_paused():
        for ia, tri in zip(rows, tri_list):
            (x0, y0), (x1, y1), (x2, y2) = tri
            e0x, e0y = x1 - x0, y1 - y0
            e1x, e1y = x2 - x0, y2 - y0
            cross_a = e0x * e1y - e0y * e1x
            abs_cross = -cross_a if cross_a < 0.0 else cross_a
            if abs_cross <= min_cross:
                continue
            e2x, e2y = x2 - x1, y2 - y1
            scale_a = e0x * e0x + e0y * e0y
            s1 = e1x * e1x + e1y * e1y
            if s1 > scale_a:
                scale_a = s1
            s2 = e2x * e2x + e2y * e2y
            if s2 > scale_a:
                scale_a = s2
            if abs_cross <= scale_a * _DEGEN_DET_REL:
                continue

            axmin = x0 if x0 < x1 else x1
            if x2 < axmin:
                axmin = x2
            axmax = x0 if x0 > x1 else x1
            if x2 > axmax:
                axmax = x2
            if axmax < ox or axmin > gb_xmax:
                continue
            aymin = y0 if y0 < y1 else y1
            if y2 < aymin:
                aymin = y2
            aymax = y0 if y0 > y1 else y1
            if y2 > aymax:
                aymax = y2
            if aymax < oy or aymin > gb_ymax:
                continue

            subject = [(x0, y0), (x2, y2), (x1, y1)] if cross_a < 0.0 else [(x0, y0), (x1, y1), (x2, y2)]

            i0 = 0 if axmin <= ox else floor((axmin - ox) / cell)
            i1 = grid_max_x if axmax >= gb_xmax else floor((axmax - ox) / cell)
            j0 = 0 if aymin <= oy else floor((aymin - oy) / cell)
            j1 = grid_max_y if aymax >= gb_ymax else floor((aymax - oy) / cell)
            if i0 < 0:
                i0 = 0
            elif i0 > grid_max_x:
                i0 = grid_max_x
            if i1 < i0:
                i1 = i0
            elif i1 > grid_max_x:
                i1 = grid_max_x
            if j0 < 0:
                j0 = 0
            elif j0 > grid_max_y:
                j0 = grid_max_y
            if j1 < j0:
                j1 = j0
            elif j1 > grid_max_y:
                j1 = grid_max_y

            query_cells = (i1 - i0 + 1) * (j1 - j0 + 1)
            if query_cells > _MAX_QUERY_CELLS and query_cells * _VECTOR_FALLBACK_RATIO > b_count:
                mask = (
                    (b_xmax_arr >= axmin)
                    & (b_xmin_arr <= axmax)
                    & (b_ymax_arr >= aymin)
                    & (b_ymin_arr <= aymax)
                    & valid_b
                )
                if not mask.any():
                    continue
                candidates = np.nonzero(mask)[0].tolist()
            else:
                ov_hits: Optional[List[int]] = None
                if has_oversized and not (
                    axmax < ov_gxmin or axmin > ov_gxmax or aymax < ov_gymin or aymin > ov_gymax
                ):
                    if ov_boxes is not None:
                        ov_hits = [
                            ib
                            for ib, bx0, by0, bx1, by1 in ov_boxes
                            if bx1 >= axmin and bx0 <= axmax and by1 >= aymin and by0 <= aymax
                        ]
                    elif ov_arrays is not None:
                        ov_idx_arr, ov_xmin_arr, ov_ymin_arr, ov_xmax_arr, ov_ymax_arr = ov_arrays
                        ov_mask = (
                            (ov_xmax_arr >= axmin)
                            & (ov_xmin_arr <= axmax)
                            & (ov_ymax_arr >= aymin)
                            & (ov_ymin_arr <= aymax)
                        )
                        if ov_mask.any():
                            ov_hits = ov_idx_arr[ov_mask].tolist()

                if query_cells == 1:
                    bucket = buckets_get((i0, j0))
                    if not ov_hits:
                        if not bucket:
                            continue
                        candidates = bucket
                    elif not bucket:
                        candidates = ov_hits
                    else:
                        candidates = sorted(bucket + ov_hits)
                else:
                    cand_set = set(ov_hits) if ov_hits else set()
                    for i in range(i0, i1 + 1):
                        for j in range(j0, j1 + 1):
                            bucket = buckets_get((i, j))
                            if bucket is not None:
                                cand_set.update(bucket)
                    if not cand_set:
                        continue
                    candidates = sorted(cand_set)

            for ib in candidates:
                entry = entries[ib]
                if entry is None:
                    continue
                bxmin, bymin, bxmax, bymax, edges = entry
                if bxmax < axmin or bxmin > axmax or bymax < aymin or bymin > aymax:
                    continue
                polygon = _clip_by_edges(subject, edges)
                n_verts = len(polygon)
                if n_verts >= 3 and _polygon_area(polygon) > area_tol:
                    pts.extend(polygon)
                    sizes.append(n_verts)
                    tri_a_out.append(ia)
                    tri_b_out.append(ib)

    if not sizes:
        return _empty_cells()
    return OverlayCells(
        points=np.array(pts, dtype=float).reshape(-1, 2),
        sizes=np.array(sizes, dtype=np.int64),
        tri_a=np.array(tri_a_out, dtype=np.int64),
        tri_b=np.array(tri_b_out, dtype=np.int64),
    )


def _overlay_task(task) -> OverlayCells:
    """子进程任务：前期三角形的一个连续区段与全部后期三角形求交。"""
    tri_a, offset, tri_b, area_tol = task
    cells = _overlay_range(tri_a, range(len(tri_a)), _TriangleIndex(tri_b, area_tol), area_tol)
    return cells._replace(tri_a=cells.tri_a + offset)


def _as_triangles(triangles: np.ndarray, label: str) -> np.ndarray:
    raw = np.asarray(triangles, dtype=float)
    if raw.size == 0:
        return np.empty((0, 3, 2), dtype=float)
    if raw.ndim != 3 or raw.shape[1:] != (3, 2):
        raise ValueError(f"{label}三角网数组形状应为 (N, 3, 2)，实际为 {raw.shape}")
    if not np.isfinite(raw).all():
        raise ValueError(f"{label}三角网坐标包含非有限值（NaN/Inf），无法叠加")
    return raw


def overlay_triangulations(tri_a: np.ndarray, tri_b: np.ndarray, area_tol: float) -> OverlayCells:
    """前期、后期三角网求交，面积不大于 area_tol 的碎片丢弃。

    三角形多时按前期三角形分段多进程计算，拼接后与串行结果逐位一致。
    """
    area_tol = float(area_tol)
    if not math.isfinite(area_tol) or area_tol < 0.0:
        raise ValueError("面积容差 area_tol 必须为非负有限数字")
    tri_a = _as_triangles(tri_a, "前期")
    tri_b = _as_triangles(tri_b, "后期")
    if not len(tri_a) or not len(tri_b):
        return _empty_cells()

    # 计算各自三角形包围盒与两期共同重叠包围盒，提前剔除无交集区域并避免无谓建索引/进程传输
    a_tri_min = tri_a.min(axis=1)
    a_tri_max = tri_a.max(axis=1)
    b_tri_min = tri_b.min(axis=1)
    b_tri_max = tri_b.max(axis=1)
    a_min = a_tri_min.min(axis=0)
    a_max = a_tri_max.max(axis=0)
    b_min = b_tri_min.min(axis=0)
    b_max = b_tri_max.max(axis=0)
    ov_xmin = max(float(a_min[0]), float(b_min[0]))
    ov_ymin = max(float(a_min[1]), float(b_min[1]))
    ov_xmax = min(float(a_max[0]), float(b_max[0]))
    ov_ymax = min(float(a_max[1]), float(b_max[1]))
    if ov_xmin > ov_xmax or ov_ymin > ov_ymax:
        return _empty_cells()

    keep_a = (
        (a_tri_max[:, 0] >= ov_xmin)
        & (a_tri_min[:, 0] <= ov_xmax)
        & (a_tri_max[:, 1] >= ov_ymin)
        & (a_tri_min[:, 1] <= ov_ymax)
    )
    keep_b = (
        (b_tri_max[:, 0] >= ov_xmin)
        & (b_tri_min[:, 0] <= ov_xmax)
        & (b_tri_max[:, 1] >= ov_ymin)
        & (b_tri_min[:, 1] <= ov_ymax)
    )
    if not keep_a.any() or not keep_b.any():
        return _empty_cells()

    idx_a: Optional[np.ndarray] = None
    idx_b: Optional[np.ndarray] = None
    if keep_a.all():
        work_a = tri_a
    else:
        idx_a = np.nonzero(keep_a)[0]
        work_a = tri_a[idx_a]
    if keep_b.all():
        work_b = tri_b
    else:
        idx_b = np.nonzero(keep_b)[0]
        work_b = tri_b[idx_b]

    # 大坐标（如 CGCS2000 直接调用或远点导致的大偏移）先平移至重叠区左下角再裁剪，消除中间插值舍入误差
    max_abs = max(
        abs(ov_xmin), abs(ov_xmax), abs(ov_ymin), abs(ov_ymax),
        float(np.max(np.abs(work_a))), float(np.max(np.abs(work_b))),
    )
    ov_span = max(ov_xmax - ov_xmin, ov_ymax - ov_ymin)
    shift: Optional[np.ndarray] = None
    if max_abs > _LARGE_COORD_THRESHOLD and ov_span < max_abs * 0.1:
        shift = np.array([ov_xmin, ov_ymin], dtype=float)
        work_a = work_a - shift
        work_b = work_b - shift

    if len(work_a) >= 2 and parallel.use_processes(len(work_a) + len(work_b)):
        # 每个进程只分一段：每段都要重建后期三角形索引
        tasks = [(work_a[rows.start:rows.stop], rows.start, work_b, area_tol)
                 for rows in parallel.chunk_bounds(len(work_a), parallel.worker_count())]
        parts = parallel.process_map(_overlay_task, tasks)
        cells = OverlayCells(*(np.concatenate(column) for column in zip(*parts)))
    else:
        cells = _overlay_range(work_a, range(len(work_a)), _TriangleIndex(work_b, area_tol), area_tol)

    if not cells.count:
        return cells
    points = cells.points + shift if shift is not None else cells.points
    out_a = idx_a[cells.tri_a] if idx_a is not None else cells.tri_a
    out_b = idx_b[cells.tri_b] if idx_b is not None else cells.tri_b
    return OverlayCells(points=points, sizes=cells.sizes, tri_a=out_a, tri_b=out_b)
