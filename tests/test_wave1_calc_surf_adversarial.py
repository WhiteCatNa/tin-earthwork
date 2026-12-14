"""Wave 1 (#100) 核心算量 / TinSurface / 两期叠加 / 多进程池生命周期对抗测试（纯合成确定性数据）。"""
from __future__ import annotations

import concurrent.futures
import math
import threading
import time

import numpy as np
import pytest

from core import parallel
from core.breaklines import Breakline
from core.calculator import (
    SurveyPoint,
    TINEarthworkCalculator,
    chain_segments,
    check_holes,
    extract_zero_contour_segments,
)
from core.overlay import clip_convex, overlay_triangulations
from core.surface import TinSurface

CGCS_OX = 38_451_350.0
CGCS_OY = 3_504_500.0


def _slow_square(x: int) -> int:
    time.sleep(0.08)
    return x * x


def _fail_on_two(x: int) -> int:
    if x == 2:
        raise ValueError("synthetic_worker_boom")
    time.sleep(0.02)
    return x + 1


# ---------------------------------------------------------------------------
# 1. calculator.py: 跨 0.5mm 边界去重、对角不误并、3 点极差冲突、对比模式残留 design_z
# ---------------------------------------------------------------------------

def test_dedup_across_half_mm_boundary_diagonal_and_range_conflict():
    # 1) 跨 0.5mm 取整边界（间距 0.02mm <= 1mm）：同高程合并并告警，不同高程抛冲突
    p_base = [
        SurveyPoint("B1", CGCS_OX + 10.0, CGCS_OY + 0.0, 50.0),
        SurveyPoint("B2", CGCS_OX + 0.0, CGCS_OY + 10.0, 50.0),
    ]
    same_z = [
        SurveyPoint("D1", CGCS_OX + 0.00049, CGCS_OY + 0.0, 50.0),
        SurveyPoint("D2", CGCS_OX + 0.00051, CGCS_OY + 0.0, 50.0),
    ] + p_base
    c1 = TINEarthworkCalculator(49.0)
    c1.add_points(same_z)
    r1 = c1.run_full_calculation()
    assert r1.computed_area == pytest.approx(50.0, rel=1e-9)
    assert any("重复" in w or "合并" in w for w in r1.warnings)

    diff_z = [
        SurveyPoint("D1", CGCS_OX + 0.00049, CGCS_OY + 0.0, 50.0),
        SurveyPoint("D2", CGCS_OX + 0.00051, CGCS_OY + 0.0, 50.5),
    ] + p_base
    c2 = TINEarthworkCalculator(49.0)
    c2.add_points(diff_z)
    with pytest.raises(ValueError):
        c2.run_full_calculation()

    # 2) 对角距离 sqrt(0.98^2 + 0.98^2) = 1.386mm > 1mm：绝不误合并（即使不同高程也不报冲突）
    diag = [
        SurveyPoint("G1", CGCS_OX + 0.0, CGCS_OY + 0.0, 50.0),
        SurveyPoint("G2", CGCS_OX + 0.00098, CGCS_OY + 0.00098, 52.0),
    ] + p_base
    c3 = TINEarthworkCalculator(49.0)
    c3.add_points(diag)
    r3 = c3.run_full_calculation()
    assert r3.computed_area == pytest.approx(50.0, rel=1e-6)

    # 3) 3 点聚类 z=(10.0, 10.0008, 9.9992) 极差 1.6mm > 1mm 必报冲突
    cluster = [
        SurveyPoint("C1", CGCS_OX + 0.0, CGCS_OY + 0.0, 10.0),
        SurveyPoint("C2", CGCS_OX + 0.0001, CGCS_OY + 0.0, 10.0008),
        SurveyPoint("C3", CGCS_OX + 0.0002, CGCS_OY + 0.0, 9.9992),
        SurveyPoint("B1", CGCS_OX + 10.0, CGCS_OY + 0.0, 10.0),
        SurveyPoint("B2", CGCS_OX + 0.0, CGCS_OY + 10.0, 10.0),
    ]
    c4 = TINEarthworkCalculator(9.0)
    c4.add_points(cluster)
    with pytest.raises(ValueError):
        c4.run_full_calculation()

    # 4) 两期对比模式下前期存在残留不同 design_z 的同高程重复点不误报冲突
    before = [
        SurveyPoint("A1", 0.0, 0.0, 12.0, design_z=9.0, has_design_z=True),
        SurveyPoint("A2", 0.0002, 0.0, 12.0, design_z=11.0, has_design_z=True),
        SurveyPoint("A3", 10.0, 0.0, 12.0, design_z=10.0, has_design_z=True),
        SurveyPoint("A4", 0.0, 10.0, 12.0, design_z=10.0, has_design_z=True),
    ]
    after = [
        SurveyPoint("Q1", 0.0, 0.0, 10.0),
        SurveyPoint("Q2", 10.0, 0.0, 10.0),
        SurveyPoint("Q3", 0.0, 10.0, 10.0),
    ]
    c5 = TINEarthworkCalculator()
    c5.add_points(before)
    c5.set_compare_points(after)
    r5 = c5.run_full_calculation()
    assert r5.total_cut == pytest.approx(100.0, rel=1e-9)


# ---------------------------------------------------------------------------
# 2. 相同倒置孔洞重叠拦截、挖空后 is_mixed 清零、CGCS2000 零线成链与 3D 特征线共线兜底
# ---------------------------------------------------------------------------

def test_identical_inverted_holes_is_mixed_reset_and_cgcs2000_zero_chain():
    # 1) 两个完全相同的倒置三角形孔洞在局部与 CGCS2000 坐标均必拦截“重叠”
    bnd = [(0.0, 0.0), (50.0, 0.0), (50.0, 50.0), (0.0, 50.0)]
    inv_tri = [(10.0, 30.0), (30.0, 30.0), (20.0, 10.0)]
    with pytest.raises(ValueError, match="重叠"):
        check_holes(bnd, [inv_tri, list(inv_tri)])
    bnd_cgcs = [(x + CGCS_OX, y + CGCS_OY) for x, y in bnd]
    inv_cgcs = [(x + CGCS_OX, y + CGCS_OY) for x, y in inv_tri]
    with pytest.raises(ValueError, match="重叠"):
        check_holes(bnd_cgcs, [inv_cgcs, list(inv_cgcs)])

    # 2) 挖空区完全覆盖混合三角形的挖方侧后，tri.is_mixed 必须清零且 cut_volume == 0.0
    pts = [
        SurveyPoint("A", 0.0, 0.0, 1.0),
        SurveyPoint("B", 10.0, 0.0, -1.0),
        SurveyPoint("C", 0.0, 10.0, -1.0),
    ]
    # 挖方侧为三角形 {(0,0),(5,0),(0,5)}；用包含它的孔洞覆盖挖方区
    calc = TINEarthworkCalculator(0.0)
    calc.add_points(pts)
    calc.set_holes([[(0.0, 0.0), (5.5, 0.0), (0.0, 5.5)]])
    res = calc.run_full_calculation()
    assert res.total_cut == pytest.approx(0.0, abs=1e-9)
    assert res.total_fill > 0.0
    for tri in res.triangles:
        assert not tri.is_mixed
        assert tri.cut_volume == pytest.approx(0.0, abs=1e-12)

    # 3) CGCS2000 大坐标下零填挖线连续成链不断裂
    grid = [
        SurveyPoint(f"Z{i}_{j}", CGCS_OX + i * 10.0, CGCS_OY + j * 10.0, 50.0 + 0.1 * (i * 10.0 - 20.0))
        for i in range(5)
        for j in range(5)
    ]
    cz = TINEarthworkCalculator(50.0)
    cz.add_points(grid)
    rz = cz.run_full_calculation()
    segs = extract_zero_contour_segments(rz)
    chains = chain_segments(segs)
    assert len(chains) == 1
    total_len = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(chains[0], chains[0][1:]))
    assert total_len == pytest.approx(40.0, rel=1e-6)

    # 4) 共线测点 + 非共线 3D 特征线在分区设计高程下不崩 QhullError
    col_pts = [
        SurveyPoint("L0", 0.0, 0.0, 10.0),
        SurveyPoint("L1", 10.0, 0.0, 10.5),
        SurveyPoint("L2", 20.0, 0.0, 11.0),
    ]
    bl = Breakline([(0.0, 0.0, 10.0), (10.0, 10.0, 12.0), (20.0, 0.0, 11.0)], name="ridge")
    c_bl = TINEarthworkCalculator(10.0)
    c_bl.add_points(col_pts)
    c_bl.set_breaklines([bl])
    c_bl.set_design_elevations({"L0": 9.8}, default=10.0)
    r_bl = c_bl.run_full_calculation()
    assert r_bl.computed_area == pytest.approx(100.0, rel=1e-6)


# ---------------------------------------------------------------------------
# 3. surface.py & overlay.py: CGCS2000、未引用 NaN 脏点、零面积退化与串并行逐位一致
# ---------------------------------------------------------------------------

def test_tin_surface_and_overlay_cgcs2000_degenerate_and_parity(monkeypatch):
    # TinSurface: CGCS2000 + 未引用 NaN 脏点 + 共线零面积三角形
    xy = np.array([
        [CGCS_OX + 0.0, CGCS_OY + 0.0],
        [CGCS_OX + 20.0, CGCS_OY + 0.0],
        [CGCS_OX + 20.0, CGCS_OY + 20.0],
        [CGCS_OX + 0.0, CGCS_OY + 20.0],
        [CGCS_OX + 10.0, CGCS_OY + 0.0],     # 共线中点
        [float("nan"), float("inf")],         # 未引用脏点
    ], dtype=float)
    z = np.array([50.0, 52.0, 54.0, 52.0, 51.0, float("nan")], dtype=float)
    simplices = np.array([[0, 1, 2], [0, 2, 3], [0, 4, 1]], dtype=int)  # 第 3 个为零面积共线三角
    surf = TinSurface(xy, simplices, {"z": z})
    q = np.array([[CGCS_OX + 5.0, CGCS_OY + 10.0], [CGCS_OX + 15.0, CGCS_OY + 5.0]], dtype=float)
    vals = surf.interpolate(q, "z")
    expected = 50.0 + 0.1 * (q[:, 0] - CGCS_OX) + 0.1 * (q[:, 1] - CGCS_OY)
    np.testing.assert_allclose(vals, expected, atol=1e-9)

    # clip_convex & overlay_triangulations CGCS2000 平移不变性 + 退化零面积跳过 + 串并行一致
    t1_loc = [(0.0, 0.0), (10.0, 0.0), (0.0, 10.0)]
    t2_loc = [(2.0, 2.0), (12.0, 2.0), (2.0, 12.0)]
    poly_loc = clip_convex(t1_loc, t2_loc)
    poly_cgcs = clip_convex([(x + CGCS_OX, y + CGCS_OY) for x, y in t1_loc],
                            [(x + CGCS_OX, y + CGCS_OY) for x, y in t2_loc])
    assert len(poly_loc) == len(poly_cgcs) == 3

    tri_a = np.array([
        [[0.0, 0.0], [20.0, 0.0], [20.0, 20.0]],
        [[0.0, 0.0], [20.0, 20.0], [0.0, 20.0]],
        [[0.0, 0.0], [10.0, 0.0], [20.0, 0.0]],  # 退化零面积
    ], dtype=float)
    tri_b = np.array([
        [[5.0, 5.0], [25.0, 5.0], [25.0, 25.0]],
        [[5.0, 5.0], [25.0, 25.0], [5.0, 25.0]],
    ], dtype=float)
    shift = np.array([CGCS_OX, CGCS_OY])

    monkeypatch.setenv(parallel.WORKERS_ENV, "1")
    ov_loc = overlay_triangulations(tri_a, tri_b, area_tol=1e-12)
    ov_cgcs_s = overlay_triangulations(tri_a + shift, tri_b + shift, area_tol=1e-12)
    assert len(ov_loc.indices_a) == len(ov_cgcs_s.indices_a)
    assert ov_loc.sizes.tolist() == ov_cgcs_s.sizes.tolist()

    monkeypatch.setenv(parallel.WORKERS_ENV, "2")
    monkeypatch.setattr(parallel, "MIN_PARALLEL_TRIANGLES", 1)
    try:
        ov_cgcs_p = overlay_triangulations(tri_a + shift, tri_b + shift, area_tol=1e-12)
        assert ov_cgcs_p.sizes.tolist() == ov_cgcs_s.sizes.tolist()
        assert ov_cgcs_p.indices_a.tolist() == ov_cgcs_s.indices_a.tolist()
        assert ov_cgcs_p.indices_b.tolist() == ov_cgcs_s.indices_b.tolist()
        np.testing.assert_array_equal(ov_cgcs_p.vertices, ov_cgcs_s.vertices)
    finally:
        parallel.shutdown(wait=True)


# ---------------------------------------------------------------------------
# 4. parallel.py: 取消语义、并发 shutdown 不误禁进程池、异常透传与退休清理
# ---------------------------------------------------------------------------

def test_parallel_cancel_concurrent_shutdown_and_exception_propagation(monkeypatch):
    monkeypatch.setenv(parallel.WORKERS_ENV, "2")
    parallel.shutdown(wait=True, reset_disabled=True)

    try:
        # 1) 已置位 cancel_event 立即抛 CancelledError 且不误禁进程池
        ev_pre = threading.Event()
        ev_pre.set()
        with pytest.raises(concurrent.futures.CancelledError):
            parallel.process_map(_slow_square, [1, 2, 3, 4], cancel_event=ev_pre)
        assert not parallel._process_disabled

        # 2) 业务异常原样透传且不误禁进程池
        with pytest.raises(ValueError, match="synthetic_worker_boom"):
            parallel.process_map(_fail_on_two, [0, 1, 2, 3])
        assert not parallel._process_disabled

        # 3) 在途并发 shutdown() 抛 CancelledError 且不误禁，随后可正常重建进程池
        def _delayed_shutdown():
            time.sleep(0.05)
            parallel.shutdown(wait=False)

        t = threading.Thread(target=_delayed_shutdown, daemon=True)
        t.start()
        with pytest.raises(concurrent.futures.CancelledError):
            parallel.process_map(_slow_square, list(range(12)))
        t.join(timeout=2.0)
        assert not parallel._process_disabled

        # 重建进程池后正常并行完成
        assert parallel.process_map(abs, [-3, -1, 4, -2]) == [3, 1, 4, 2]
        assert not parallel._process_disabled
    finally:
        parallel.shutdown(wait=True, reset_disabled=True)
        assert not parallel._retired_executors
