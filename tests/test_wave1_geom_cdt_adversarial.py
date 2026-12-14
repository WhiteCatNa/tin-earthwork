"""Wave 1 (#110) 核心几何 / CDT / 特征线 / 外轮廓 / 边界检查深度对抗测试（纯合成确定性数据）。"""
from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.spatial import ConvexHull

from core.boundary_check import covered_area, find_crossings, untangle
from core.breaklines import Breakline
from core.cdt import constrained_delaunay
from core.geometry import (
    clip_by_sign,
    clip_ring_halfplane,
    clip_ring_to_triangle,
    normalize_ring,
    polygon_integral,
    ring_inside_ring,
    ring_self_intersects,
    rings_cross,
    rings_overlap,
    signed_area,
    zero_crossing_points,
)
from core.outline import outline_from_points

CGCS_OX = 38_451_350.0
CGCS_OY = 3_504_500.0


def _edges(simplices):
    out = set()
    for a, b, c in simplices.tolist():
        out.update([(min(a, b), max(a, b)), (min(b, c), max(b, c)), (min(c, a), max(c, a))])
    return out


# ---------------------------------------------------------------------------
# 1. CGCS2000 裁剪、狭长三角、大基准凹积分与共享边过零点正反向逐位一致
# ---------------------------------------------------------------------------

def test_geometry_cgcs2000_halfplane_sliver_corridor_and_symmetric_zero():
    # 1) 45° 斜半平面裁剪于 CGCS2000 大坐标下严格保持面积
    sq_loc = normalize_ring([(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)])
    sq_cgcs = sq_loc + np.array([CGCS_OX, CGCS_OY])
    # x + y <= 10 (local) => (x - OX) + (y - OY) <= 10 => -x - y + (OX + OY + 10) >= 0
    clipped = clip_ring_halfplane(sq_cgcs, -1.0, -1.0, CGCS_OX + CGCS_OY + 10.0)
    assert abs(signed_area(clipped)) == pytest.approx(50.0, rel=1e-10, abs=1e-8)

    # 2) 1000:1 狭长三角形裁剪于 CGCS2000 下精确保持面积
    sliver_loc = [(0.0, 0.0), (1000.0, 0.0), (500.0, 1.0)]
    sliver_cgcs = [(x + CGCS_OX, y + CGCS_OY) for x, y in sliver_loc]
    box_cgcs = normalize_ring([
        (CGCS_OX + 0.0, CGCS_OY - 5.0),
        (CGCS_OX + 500.0, CGCS_OY - 5.0),
        (CGCS_OX + 500.0, CGCS_OY + 5.0),
        (CGCS_OX + 0.0, CGCS_OY + 5.0),
    ])
    half_sliver = clip_ring_to_triangle(box_cgcs, sliver_cgcs)
    assert abs(signed_area(half_sliver)) == pytest.approx(250.0, rel=1e-10, abs=1e-8)

    # 3) 10km x 1m 狭长廊道面积与大基准高程 (v ≈ 2000 ± 0.01) 凹多边形积分
    corr = normalize_ring([
        (CGCS_OX, CGCS_OY),
        (CGCS_OX + 10000.0, CGCS_OY),
        (CGCS_OX + 10000.0, CGCS_OY + 1.0),
        (CGCS_OX, CGCS_OY + 1.0),
    ])
    assert signed_area(corr) == pytest.approx(10000.0, rel=1e-12)

    l_loc = [(0.0, 0.0), (4.0, 0.0), (4.0, 1.0), (1.0, 1.0), (1.0, 4.0), (0.0, 4.0)]
    l_cgcs = [(x + CGCS_OX, y + CGCS_OY) for x, y in l_loc]
    vals = [2000.0 + 0.002 * x - 0.001 * y for x, y in l_loc]
    a0, i0 = polygon_integral(l_loc, vals)
    a1, i1 = polygon_integral(l_cgcs, vals)
    assert a1 == pytest.approx(a0, rel=1e-12)
    assert i1 == pytest.approx(i0, rel=1e-12)

    # 4) 共享边正反向 zero_crossing_points / clip_by_sign 逐位一致
    tri_fwd = [(CGCS_OX + 0.0, CGCS_OY + 0.0), (CGCS_OX + 10.0, CGCS_OY + 0.0), (CGCS_OX + 0.0, CGCS_OY + 10.0)]
    val_fwd = [1e-4, -1.0, -1.0]
    tri_rev = [(CGCS_OX + 10.0, CGCS_OY + 0.0), (CGCS_OX + 0.0, CGCS_OY + 0.0), (CGCS_OX + 10.0, CGCS_OY - 10.0)]
    val_rev = [-1.0, 1e-4, -1.0]
    zc_fwd = zero_crossing_points(tri_fwd, val_fwd)
    zc_rev = zero_crossing_points(tri_rev, val_rev)
    # 共享边 (0,0)-(10,0) 的过零点在两侧完全逐位一致
    p_fwd = next(p for p in zc_fwd if abs(p[1] - CGCS_OY) < 1e-12)
    p_rev = next(p for p in zc_rev if abs(p[1] - CGCS_OY) < 1e-12)
    assert p_fwd == p_rev
    pos_f, _ = clip_by_sign(tri_fwd, val_fwd, positive=True)
    assert len(pos_f) == 3


# ---------------------------------------------------------------------------
# 2. ring_inside_ring & rings_overlap 拓扑矩阵（含 CGCS2000）
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("shift", [(0.0, 0.0), (CGCS_OX, CGCS_OY)], ids=["local", "cgcs2000"])
def test_ring_inside_and_overlap_topology_matrix(shift):
    ox, oy = shift
    sh = lambda pts: normalize_ring([(x + ox, y + oy) for x, y in pts])

    outer_sq = sh([(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)])
    # 共享顶/右边孔洞 rect(50,50,100,100) ⊂ rect(0,0,100,100) 必须为 True
    corner_hole = sh([(50.0, 50.0), (100.0, 50.0), (100.0, 100.0), (50.0, 100.0)])
    assert ring_inside_ring(corner_hole, outer_sq) is True

    # 凹 L 形外边界下弦跨越凹口外部的三角形必须为 False
    l_outer = sh([(0.0, 0.0), (4.0, 0.0), (4.0, 1.0), (1.0, 1.0), (1.0, 4.0), (0.0, 4.0)])
    notch_chord = sh([(0.5, 0.5), (3.5, 1.0), (1.0, 3.5)])
    assert ring_inside_ring(notch_chord, l_outer) is False

    # 完全重合的右上三角形必须判重叠 True
    ur_tri = sh([(0.0, 10.0), (10.0, 0.0), (10.0, 10.0)])
    assert rings_overlap(ur_tri, ur_tri.copy()) is True

    # 旋转 45° 内接正方形与外正方形必判重叠 True
    sq10 = sh([(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)])
    inscribed = sh([(5.0, 0.0), (10.0, 5.0), (5.0, 10.0), (0.0, 5.0)])
    assert rings_overlap(sq10, inscribed) is True

    # 仅共边邻接的两个矩形与共享斜边的两个三角形必须判不重叠 False
    sq_right = sh([(10.0, 0.0), (20.0, 0.0), (20.0, 10.0), (10.0, 10.0)])
    assert rings_overlap(sq10, sq_right) is False
    tri_lo = sh([(0.0, 0.0), (10.0, 0.0), (0.0, 10.0)])
    assert rings_overlap(tri_lo, ur_tri) is False


# ---------------------------------------------------------------------------
# 3. CDT 极端强制边（距端点 0.9*tol 垂直相交、浅夹角、共线重复、tol=0、CGCS2000）与 Breakline
# ---------------------------------------------------------------------------

def test_cdt_extreme_constraints_and_breakline_validation():
    # 1) 两特征线在距各自端点 0.9*tol 处垂直相交（dist(a1,b1) > tol）：必须全部保留、无丢失、铺满凸包
    tol = 1e-3
    d = 0.9 * tol
    xy = np.array([
        [0.0, 0.0],
        [10.0, 0.0],
        [10.0, 10.0],
        [0.0, 10.0],
        [5.0 - d, 5.0],
        [9.0, 5.0],
        [5.0, 5.0 - d],
        [5.0, 9.0],
    ], dtype=float)
    res = constrained_delaunay(xy, [(4, 5), (6, 7)], tol=tol)
    assert res.constrained_edges <= _edges(res.simplices)
    t = res.points[res.simplices]
    areas = 0.5 * ((t[:, 1, 0] - t[:, 0, 0]) * (t[:, 2, 1] - t[:, 0, 1]) -
                   (t[:, 1, 1] - t[:, 0, 1]) * (t[:, 2, 0] - t[:, 0, 0]))
    assert (areas > 0).all()
    assert areas.sum() == pytest.approx(ConvexHull(res.points).volume, rel=1e-9)

    # 2) 重叠/反向重复/顶边逆向凸包共线特征线 + 浅夹角 (1e-8 rad) 交叉特征线 + CGCS2000 极小 tol=1e-9
    xy_shallow = np.array([
        [CGCS_OX + 0.0, CGCS_OY + 0.0],
        [CGCS_OX + 100.0, CGCS_OY + 0.0],
        [CGCS_OX + 100.0, CGCS_OY + 100.0],
        [CGCS_OX + 0.0, CGCS_OY + 100.0],
        [CGCS_OX + 10.0, CGCS_OY + 50.0],
        [CGCS_OX + 90.0, CGCS_OY + 50.0],
        [CGCS_OX + 10.0, CGCS_OY + 50.0 - 4e-7],
        [CGCS_OX + 90.0, CGCS_OY + 50.0 + 4e-7],
        [CGCS_OX + 50.0, CGCS_OY + 100.0],
    ], dtype=float)
    res2 = constrained_delaunay(xy_shallow, [(4, 5), (5, 4), (6, 7), (2, 3)], tol=1e-9)
    assert res2.constrained_edges <= _edges(res2.simplices)

    # 3) tol=0 非轴向共线测点
    xy_diag = np.array([
        [0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0],
        [2.0, 2.0], [5.0, 5.0], [8.0, 8.0],
    ], dtype=float)
    res3 = constrained_delaunay(xy_diag, [(0, 2)], tol=0.0)
    assert res3.constrained_edges <= _edges(res3.simplices)

    # 4) Breakline & Breakline.from_dict 拦截 NaN / Inf / bool / 非列表
    for bad_verts in (
        [(float("nan"), 0.0, None), (1.0, 0.0, None)],
        [(0.0, float("inf"), None), (1.0, 0.0, None)],
        [(True, 0.0, None), (1.0, 0.0, None)],
        "not-a-list",
    ):
        with pytest.raises(ValueError):
            Breakline(bad_verts)
    with pytest.raises(ValueError):
        Breakline.from_dict({"points": [{"x": float("nan"), "y": 0.0}]})
    with pytest.raises(ValueError):
        Breakline.from_dict({"points": "bad"})


# ---------------------------------------------------------------------------
# 4. 外轮廓极小尺度/CCW/缓曲线 与 200+ 顶点南北向廊道边界检查
# ---------------------------------------------------------------------------

def test_outline_tiny_scale_ccw_and_ns_corridor_boundary_check():
    # 1) 极小尺度点集（1e-309 级）不触发 ZeroDivisionError
    tiny_pts = [(0.0, 0.0), (1e-309, 0.0), (1e-309, 1e-309), (0.0, 1e-309)]
    try:
        out_tiny = outline_from_points(tiny_pts)
        assert len(out_tiny) >= 3
    except ValueError:
        pass

    # 2) CCW 方向一致 + 缓曲线圆弧不坍缩
    angles = np.linspace(0.0, 2.0 * math.pi, 36, endpoint=False)
    circle_pts = [(50.0 + 30.0 * math.cos(a), 50.0 + 30.0 * math.sin(a)) for a in angles]
    circle_pts.append((50.0, 50.0))
    ring_c = outline_from_points(circle_pts, max_edge=10.0)
    assert signed_area(np.array(ring_c)) > 0.0
    assert len(ring_c) >= 18  # 缓曲线不被过度抽稀坍缩

    # 3) 200+ 顶点南北向狭长廊道 find_crossings / ring_self_intersects / rings_cross / untangle
    ys = np.linspace(0.0, 2000.0, 105)
    ns_ring = [(0.0, float(y)) for y in ys] + [(10.0, float(y)) for y in reversed(ys)]
    assert not ring_self_intersects(ns_ring)
    assert find_crossings(ns_ring) == []
    # 交换一对相邻顶点制造局部交叉 -> find_crossings 精确检出，untangle 迅速解开
    tangled = list(ns_ring)
    tangled[50], tangled[51] = tangled[51], tangled[50]
    assert find_crossings(tangled)
    fixed = untangle(tangled)
    assert not ring_self_intersects(fixed)
    assert not rings_cross(normalize_ring(ns_ring), normalize_ring([(20.0, 0.0), (30.0, 0.0), (30.0, 100.0), (20.0, 100.0)]))

    # 含 NaN 顶点不崩溃
    bad_ring = [(0.0, 0.0), (10.0, 0.0), (float("nan"), 5.0), (0.0, 10.0)]
    assert isinstance(find_crossings(bad_ring), list)
    assert covered_area([(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)],
                        [(0.0, 0.0), (5.0, 0.0), (5.0, 5.0), (0.0, 5.0)]) == pytest.approx(25.0, rel=1e-9)
