"""Wave 1 (#105) 方格网校核 / 等高线追踪 / 纵横断面深度对抗测试（纯合成确定性数据）。"""
from __future__ import annotations

import math

import numpy as np
import pytest

from core.calculator import SurveyPoint, TINEarthworkCalculator
from core.contours import trace_contours
from core.geometry import segments_cross
from core.grid_check import run_grid_check
from core.sections import run_sections
from core.surface import PlaneDesign

CGCS_OX = 38_451_350.0
CGCS_OY = 3_504_500.0


def _grid(z_fn, nx=11, ny=11, step=10.0, ox=0.0, oy=0.0):
    return [
        SurveyPoint(f"P{i}_{j}", ox + i * step, oy + j * step, float(z_fn(i * step, j * step)))
        for i in range(nx)
        for j in range(ny)
    ]


# ---------------------------------------------------------------------------
# 1. grid_check.py: 凹 U 形边界跨斜凸包边、挖空区与长边剔除重叠、PlaneDesign 外推
# ---------------------------------------------------------------------------

def test_grid_check_u_boundary_cross_hull_holes_trim_and_plane_extrapolation():
    # 1) 凹 U 形边界跨斜凸包边裁剪（拆为两块）+ CGCS2000 8位大坐标：绝不抛自交异常且线性地形精确匹配 TIN
    # 测点构成右下方三角形凸包 x+y <= 120（斜凸包边 x+y=120）
    terrain = lambda lx, ly: 50.0 + 0.02 * lx - 0.01 * ly
    pts = [
        SurveyPoint(f"T{i}_{j}", CGCS_OX + i * 10.0, CGCS_OY + j * 10.0, terrain(i * 10.0, j * 10.0))
        for i in range(13)
        for j in range(13)
        if i * 10.0 + j * 10.0 <= 120.0 + 1e-9
    ]
    # 凹 U 形边界底部在凸包内、双臂伸出斜凸包边 x+y=120 之外
    u_local = [
        (10.0, 10.0), (130.0, 10.0), (130.0, 35.0),
        (55.0, 35.0), (55.0, 55.0), (130.0, 55.0),
        (130.0, 95.0), (10.0, 95.0),
    ]
    u_cgcs = [(x + CGCS_OX, y + CGCS_OY) for x, y in u_local]
    calc = TINEarthworkCalculator(50.3)
    calc.add_points(pts)
    calc.set_boundary(u_cgcs)
    tin = calc.run_full_calculation()
    grid = run_grid_check(calc, tin, 10.0)
    assert grid.computed_area == pytest.approx(tin.computed_area, rel=1e-9, abs=1e-6)
    assert grid.total_cut == pytest.approx(tin.total_cut, rel=1e-9, abs=1e-6)
    assert grid.total_fill == pytest.approx(tin.total_fill, rel=1e-9, abs=1e-6)

    # 2) 挖空区（L形凹孔）与 max_edge_length 剔除长边三角形重叠：绝无双重扣减
    pts2 = _grid(lambda x, y: 10.0 + 0.05 * x, nx=11, ny=11, step=10.0)
    pts2.append(SurveyPoint("FAR", 200.0, 50.0, 20.0))  # 产生长边三角形覆盖 x ∈ [100, 200]
    c2 = TINEarthworkCalculator(10.0)
    c2.add_points(pts2)
    c2.set_boundary([(0.0, 0.0), (160.0, 0.0), (160.0, 100.0), (0.0, 100.0)])
    # L 形孔洞同时横跨 x<100 保留区与 x>100 被长边剔除区
    l_hole = [(80.0, 30.0), (130.0, 30.0), (130.0, 50.0), (110.0, 50.0), (110.0, 70.0), (80.0, 70.0)]
    c2.set_holes([l_hole])
    c2.set_max_edge_length(15.0)
    tin2 = c2.run_full_calculation()
    grid2 = run_grid_check(c2, tin2, 10.0)
    assert grid2.computed_area == pytest.approx(tin2.computed_area, rel=1e-9, abs=1e-6)
    assert grid2.total_cut == pytest.approx(tin2.total_cut, rel=1e-9, abs=1e-6)

    # 3) PlaneDesign 外推角点高程精确到解析值 (< 1e-12)
    plane = PlaneDesign(x0=50.0, y0=50.0, h0=50.5, slope_x=2.0, slope_y=-1.0)
    c3 = TINEarthworkCalculator()
    c3.add_points(_grid(lambda x, y: 50.0 + 0.01 * x, nx=11, ny=11, step=10.0))
    c3.set_design_plane(plane)
    tin3 = c3.run_full_calculation()
    grid3 = run_grid_check(c3, tin3, 15.0)
    extrap = [corner for corner in grid3.corners if corner.extrapolated]
    assert extrap
    for corner in extrap:
        assert corner.design == pytest.approx(plane.elevation(corner.x, corner.y), abs=1e-12)


# ---------------------------------------------------------------------------
# 2. contours.py: 鞍点非交叉、双峰相切分离、CGCS2000 微段闭环无断口与超大高差自动距
# ---------------------------------------------------------------------------

def test_contours_saddle_noncrossing_micro_gap_cgcs2000_and_huge_range():
    # 1) 4 路鞍点 z = 10 + 0.01*(x-50)*(y-50)：同高程折线绝不严格相交
    pts_sad = _grid(lambda x, y: 10.0 + 0.01 * (x - 50.0) * (y - 50.0), nx=11, ny=11, step=10.0)
    c_sad = TINEarthworkCalculator(10.0)
    c_sad.add_points(pts_sad)
    c_sad.run_full_calculation()
    cs_sad = trace_contours(c_sad, 1.0)
    lvl10 = [c.polyline for c in cs_sad.natural if abs(c.level - 10.0) < 1e-9]
    assert lvl10
    segs_10 = [(a, b) for poly in lvl10 for a, b in zip(poly, poly[1:])]
    for i in range(len(segs_10)):
        for j in range(i + 1, len(segs_10)):
            a, b = segs_10[i]
            c, d = segs_10[j]
            if a in (c, d) or b in (c, d):
                continue
            assert not segments_cross(a, b, c, d)

    # 2) 双峰在鞍点 (50, 50) 处精确相切于 level = 11.0：产出两条各自闭合环，不粘成 8 字环
    def twin_peaks(x, y):
        d1 = math.hypot(x - 25.0, y - 50.0)
        d2 = math.hypot(x - 75.0, y - 50.0)
        return 10.0 + max(0.0, 2.0 - d1 / 25.0) + max(0.0, 2.0 - d2 / 25.0)

    pts_tp = _grid(twin_peaks, nx=21, ny=21, step=5.0)
    c_tp = TINEarthworkCalculator(10.0)
    c_tp.add_points(pts_tp)
    c_tp.run_full_calculation()
    cs_tp = trace_contours(c_tp, 0.5)
    rings_11 = [c.polyline for c in cs_tp.natural if abs(c.level - 11.0) < 1e-9]
    assert len(rings_11) == 2
    for poly in rings_11:
        assert poly[0] == poly[-1]

    # 3) CGCS2000 8位大坐标锥面近顶点微段（5e-7 m 位于原 1e-8~1e-6 撕裂带）：闭合环不断口
    pts_cone = _grid(
        lambda lx, ly: 10.0 + math.hypot(lx - 50.0, ly - 50.0) * 0.1 + 5e-8,
        nx=11, ny=11, step=10.0, ox=CGCS_OX, oy=CGCS_OY,
    )
    c_cone = TINEarthworkCalculator(10.0)
    c_cone.add_points(pts_cone)
    c_cone.run_full_calculation()
    cs_cone = trace_contours(c_cone, 1.0)
    lvl12 = [c.polyline for c in cs_cone.natural if abs(c.level - 12.0) < 1e-9]
    assert len(lvl12) == 1
    assert lvl12[0][0] == lvl12[0][-1]

    # 4) 超大高差 z ∈ [0, 30000] 自动等高距不触发 MAX_LEVELS 报错
    pts_tall = _grid(lambda x, y: 300.0 * x, nx=5, ny=5, step=25.0)
    c_tall = TINEarthworkCalculator(0.0)
    c_tall.add_points(pts_tall)
    c_tall.run_full_calculation()
    cs_tall = trace_contours(c_tall, interval=None)
    assert cs_tall.interval > 0.0 and len(cs_tall.natural) > 0


# ---------------------------------------------------------------------------
# 3. sections.py: 共享边与孔洞防双计、端头覆盖型挖空区、CGCS2000 狭长三角无高程爆炸
# ---------------------------------------------------------------------------

def test_sections_shared_edge_no_double_count_end_holes_and_sliver_cgcs2000():
    # 1) 共享边 + 非网格对齐孔洞 [20,40]x[25,45]，angle=0, spacing=5：station=20 无双计且 pieces 严格有序无重叠
    bnd = [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)]
    c1 = TINEarthworkCalculator(10.0)
    c1.add_points(_grid(lambda x, y: 12.0, nx=11, ny=11, step=10.0))
    c1.set_boundary(bnd)
    c1.set_holes([[(20.0, 25.0), (40.0, 25.0), (40.0, 45.0), (20.0, 45.0)]])
    tin1 = c1.run_full_calculation()
    secs1 = run_sections(c1, tin1, spacing=5.0, angle=0.0)
    for sec in secs1.sections:
        for p_cur, p_nxt in zip(sec.pieces, sec.pieces[1:]):
            assert p_cur.s1 <= p_nxt.s0 + 1e-12
    at20 = next(s for s in secs1.sections if abs(s.station - 20.0) < 1e-6)
    assert at20.width == pytest.approx(100.0, abs=1e-6)

    # 2) 端头覆盖型挖空区 [0,30]x[0,100]（或 [70,100]x[0,100]）：起止里程缩至有效区且体积精确 14000
    for end_hole in ([(0.0, 0.0), (30.0, 0.0), (30.0, 100.0), (0.0, 100.0)],
                     [(70.0, 0.0), (100.0, 0.0), (100.0, 100.0), (70.0, 100.0)]):
        ce = TINEarthworkCalculator(10.0)
        ce.add_points(_grid(lambda x, y: 12.0, nx=6, ny=6, step=20.0))
        ce.set_boundary(bnd)
        ce.set_holes([end_hole])
        tine = ce.run_full_calculation()
        sece = run_sections(ce, tine, spacing=10.0, angle=90.0)
        assert sece.total_cut == pytest.approx(14000.0, rel=1e-9)
        assert sece.sections[-1].station - sece.sections[0].station == pytest.approx(70.0, abs=1e-6)

    # 3) CGCS2000 8位大坐标 + 极薄狭长三角形（高 1e-9 m）：断面高程严格界于 [min_z, max_z] 无爆炸/NaN
    pts_sliver = [
        SurveyPoint("S0", CGCS_OX + 0.0, CGCS_OY + 0.0, 50.0),
        SurveyPoint("S1", CGCS_OX + 100.0, CGCS_OY + 0.0, 52.0),
        SurveyPoint("S2", CGCS_OX + 50.0, CGCS_OY + 1e-9, 51.0),
        SurveyPoint("S3", CGCS_OX + 100.0, CGCS_OY + 50.0, 53.0),
        SurveyPoint("S4", CGCS_OX + 0.0, CGCS_OY + 50.0, 51.0),
    ]
    cs = TINEarthworkCalculator(50.5)
    cs.add_points(pts_sliver)
    cs.set_boundary([
        (CGCS_OX + 0.0, CGCS_OY + 0.0),
        (CGCS_OX + 100.0, CGCS_OY + 0.0),
        (CGCS_OX + 100.0, CGCS_OY + 50.0),
        (CGCS_OX + 0.0, CGCS_OY + 50.0),
    ])
    tins = cs.run_full_calculation()
    secss = run_sections(cs, tins, spacing=10.0, angle=0.0)
    assert math.isfinite(secss.total_cut) and math.isfinite(secss.total_fill)
    for sec in secss.sections:
        for piece in sec.pieces:
            for val in (piece.n0, piece.n1, piece.d0, piece.d1):
                assert math.isfinite(val)
                assert 49.99 <= val <= 53.01
