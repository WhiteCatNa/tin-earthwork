"""Wave 1 (#98) 不确定度 / 变化显著性 / 补测规划深度对抗测试（纯合成确定性数据）。"""
from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.spatial import Delaunay

from core.calculator import SurveyPoint, TINEarthworkCalculator, Triangle
from core.significance import _nice, detect_changes
from core.survey_plan import _half_widths, plan_survey
from core.uncertainty import (
    ErrorMap,
    UncertaintyResult,
    analytical_jacobian_and_rectification,
    error_map,
    evaluate_uncertainty,
)

CGCS_OX = 38_451_350.0
CGCS_OY = 3_504_500.0


def _hill_pts(n=180, seed=7, ox=0.0, oy=0.0, noise=0.005, prefix="P"):
    rng = np.random.default_rng(seed)
    corners = np.array([[0.0, 0.0], [100.0, 0.0], [100.0, 100.0], [0.0, 100.0]], dtype=float)
    xy = np.vstack([corners, rng.uniform(0.0, 100.0, (n, 2))])
    z = 50.0 + 2.5 * np.exp(-((xy[:, 0] - 50.0) ** 2 + (xy[:, 1] - 50.0) ** 2) / (2.0 * 22.0 ** 2))
    if noise > 0.0:
        z = z + rng.normal(0.0, noise, len(xy))
    return [
        SurveyPoint(f"{prefix}{i}", float(x + ox), float(y + oy), float(v))
        for i, ((x, y), v) in enumerate(zip(xy, z))
    ]


def test_uncertainty_significance_and_errormap_cgcs2000_invariance():
    """CGCS2000 8位大坐标平移不变性：evaluate_uncertainty / error_map / detect_changes / analytical_jacobian。"""
    sq_loc = [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)]
    sq_cgcs = [(x + CGCS_OX, y + CGCS_OY) for x, y in sq_loc]

    pts_loc = _hill_pts(n=150, seed=11, ox=0.0, oy=0.0, noise=0.005)
    pts_cgcs = _hill_pts(n=150, seed=11, ox=CGCS_OX, oy=CGCS_OY, noise=0.005)

    c0 = TINEarthworkCalculator(50.0)
    c0.add_points(pts_loc)
    c0.set_boundary(sq_loc)
    r0 = c0.run_full_calculation()

    c1 = TINEarthworkCalculator(50.0)
    c1.add_points(pts_cgcs)
    c1.set_boundary(sq_cgcs)
    r1 = c1.run_full_calculation()

    u0 = evaluate_uncertainty(c0, r0, sigma_measure=0.01, recommend=8, repeats=4, seed=42)
    u1 = evaluate_uncertainty(c1, r1, sigma_measure=0.01, recommend=8, repeats=4, seed=42)

    assert u1.bias == pytest.approx(u0.bias, rel=1e-5, abs=1e-4)
    assert u1.sigma == pytest.approx(u0.sigma, rel=1e-5, abs=1e-4)
    assert len(u1.recommendations) == len(u0.recommendations) == 8
    for rec0, rec1 in zip(u0.recommendations, u1.recommendations):
        assert rec1.x - CGCS_OX == pytest.approx(rec0.x, abs=1e-5)
        assert rec1.y - CGCS_OY == pytest.approx(rec0.y, abs=1e-5)

    em0 = error_map(pts_loc, 0.01, np.random.default_rng(9))
    em1 = error_map(pts_cgcs, 0.01, np.random.default_rng(9))
    assert em0 is not None and em1 is not None
    assert em1.loo.kappa == pytest.approx(em0.loo.kappa, rel=1e-6, abs=1e-6)

    sig0 = detect_changes(c0, r0, u0)
    sig1 = detect_changes(c1, r1, u1)
    assert sig1.significant_cut == pytest.approx(sig0.significant_cut, rel=1e-5, abs=1e-3)
    assert math.isfinite(sig1.significant_fill)

    # Analytical Jacobian with clipped triangles + IDW + spatial corr + datum drift
    gx, gy = np.meshgrid(np.linspace(0.0, 60.0, 7), np.linspace(0.0, 20.0, 3))
    xy_loc = np.column_stack([gx.ravel(), gy.ravel()])
    dh = 0.020 + 0.0005 * (xy_loc[:, 0] - 30.0)
    tris = Delaunay(xy_loc).simplices.astype(np.int64)
    bnd = (xy_loc[:, 1] == 0.0) | (xy_loc[:, 1] == 20.0)

    a0 = analytical_jacobian_and_rectification(
        np.column_stack([xy_loc, dh]), tris, sigma_z=0.01, boundary_nodes=bnd,
        corr_length_m=12.0, datum_sigma_m=0.002,
    )
    a1 = analytical_jacobian_and_rectification(
        np.column_stack([xy_loc + np.array([CGCS_OX, CGCS_OY]), dh]), tris, sigma_z=0.01,
        boundary_nodes=bnd, corr_length_m=12.0, datum_sigma_m=0.002,
    )
    assert a1.effective_area_m2 == pytest.approx(a0.effective_area_m2, rel=1e-9)
    assert a1.sigma_v_corr_m3 == pytest.approx(a0.sigma_v_corr_m3, rel=1e-7)
    assert a1.fubini_false_fill_m3 == pytest.approx(a0.fubini_false_fill_m3, rel=1e-7)


def test_analytical_jacobian_extreme_underflow_overflow_and_nan_triangle():
    """Wave 1 (#98): 极端 sigma/corr_length/idw_p=500/共线零面积与 area=NaN 裁剪三角形全矩阵。"""
    gx, gy = np.meshgrid(np.linspace(0.0, 40.0, 5), np.linspace(0.0, 20.0, 3))
    xy = np.column_stack([gx.ravel(), gy.ravel()])
    dh = np.full(len(xy), 0.020)
    pts = np.column_stack([xy, dh])
    tris = Delaunay(xy).simplices.astype(np.int64)
    bnd = (xy[:, 1] == 0.0) | (xy[:, 1] == 20.0)

    # 1) sigma_z == 0 + datum_sigma_m > 0 + corr_length_m > 0
    r_drift = analytical_jacobian_and_rectification(
        pts, tris, sigma_z=0.0, boundary_nodes=bnd, corr_length_m=15.0, datum_sigma_m=0.005
    )
    assert r_drift.sigma_v_corr_m3 == pytest.approx(0.005 * r_drift.effective_area_m2, rel=1e-12)
    assert math.isfinite(r_drift.fubini_false_fill_m3)

    # 2) sigma_z = 1e-180 无平方下溢归零
    r_tiny = analytical_jacobian_and_rectification(pts, tris, sigma_z=1e-180, corr_length_m=10.0)
    assert r_tiny.sigma_v_lin_m3 > 0.0
    assert r_tiny.sigma_v_corr_m3 >= r_tiny.sigma_v_lin_m3
    assert math.isfinite(r_tiny.sigma_v_corr_m3)

    # 3) 极端 corr_length_m ∈ {1e-300, 1e-12, 1e18, 1e300} 全部严格有限
    for cl in (1e-300, 1e-12, 1e18, 1e300):
        r_cl = analytical_jacobian_and_rectification(pts, tris, sigma_z=0.01, corr_length_m=cl)
        assert math.isfinite(r_cl.sigma_v_corr_m3) and r_cl.sigma_v_corr_m3 > 0.0
        assert math.isfinite(r_cl.fubini_false_fill_m3)

    # 4) idw_p = 500.0 溢出回退对称最近邻且权重严格守恒 sum(alpha) == A_eff
    r_idw = analytical_jacobian_and_rectification(
        pts, tris, sigma_z=0.01, boundary_nodes=bnd, idw_p=500.0
    )
    assert math.isfinite(r_idw.sigma_v_lin_m3) and r_idw.sigma_v_lin_m3 > 0.0
    assert float(np.sum(r_idw.alpha_coupled)) == pytest.approx(r_idw.effective_area_m2, rel=1e-9)

    # 5) 共线零面积三角形（det <= 1e-18）与带 area=NaN 的畸形裁剪 Triangle 不污染结果
    tris_col = np.vstack([tris, np.array([[0, 1, 2]], dtype=np.int64)])  # y=0 共线三点
    r_col = analytical_jacobian_and_rectification(pts, tris_col, sigma_z=0.01)
    assert r_col.effective_area_m2 == pytest.approx(800.0, rel=1e-9)
    assert math.isfinite(r_col.sigma_v_lin_m3)

    bad_tri = Triangle(
        id=999,
        vertices=(0, 1, 5),
        vertex_points=(
            SurveyPoint("A", 0.0, 0.0, 10.0),
            SurveyPoint("B", 10.0, 0.0, 10.0),
            SurveyPoint("C", 0.0, 10.0, 10.0),
        ),
        area=float("nan"),
        avg_delta_z=0.02,
        volume=float("nan"),
        is_clipped=True,
        cut_polygon=[(0.0, 0.0), (10.0, 0.0), (0.0, 10.0)],
    )
    r_bad_clip = analytical_jacobian_and_rectification(
        pts, tris, sigma_z=0.01, clipped_triangles=[bad_tri]
    )
    assert math.isfinite(r_bad_clip.effective_area_m2) and math.isfinite(r_bad_clip.sigma_v_lin_m3)


def test_error_map_empty_and_evaluate_uncertainty_extreme_sigmas():
    """Wave 1 (#98): ErrorMap.at 空三角形与 NaN 查询不抛 IndexError；极端 sigma_measure 无 NaN。"""
    em_empty = ErrorMap(
        center=np.zeros(2, dtype=float),
        tri=None,
        sigma=np.zeros(0, dtype=float),
        kappa=np.zeros(0, dtype=float),
        loo=None,
    )
    out = em_empty.at(np.array([[0.0, 0.0], [float("nan"), 1.0], [float("inf"), 2.0]], dtype=float))
    assert out.shape == (3,)
    assert np.isnan(out).all()

    # sigma_measure=0 全平场 + sigma_measure=1e150 纯挖方（防 inf*0=NaN）
    pts_flat = [SurveyPoint(f"F{i}_{j}", i * 10.0, j * 10.0, 50.0) for i in range(6) for j in range(6)]
    c_flat = TINEarthworkCalculator(50.0)
    c_flat.add_points(pts_flat)
    r_flat = c_flat.run_full_calculation()
    u_flat = evaluate_uncertainty(c_flat, r_flat, sigma_measure=0.0, repeats=4, seed=1)
    assert all(math.isfinite(v) for v in u_flat.sigma)

    pts_cut = [SurveyPoint(f"C{i}_{j}", i * 10.0, j * 10.0, 52.0) for i in range(6) for j in range(6)]
    c_cut = TINEarthworkCalculator(50.0)
    c_cut.add_points(pts_cut)
    r_cut = c_cut.run_full_calculation()
    u_huge = evaluate_uncertainty(c_cut, r_cut, sigma_measure=1e150, repeats=4, seed=1)
    assert all(not math.isnan(v) for v in u_huge.measure_sigma)
    assert all(not math.isnan(v) for v in u_huge.sigma)
    assert u_huge.measure_sigma[1] == 0.0  # 纯挖方填方分量为 0，不是 inf*0=NaN


def test_significance_boundary_adversarial():
    """Wave 1 (#98): confidence=1-1e-16 有限 LoD、极小手动 cell 防 OOM、1D 退化边界、_nice(1.5e308)。"""
    assert math.isfinite(_nice(1.5e308)) and _nice(1.5e308) > 0.0

    pts = _hill_pts(n=120, seed=5, noise=0.01)
    sq = [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)]
    calc = TINEarthworkCalculator(50.0)
    calc.add_points(pts)
    calc.set_boundary(sq)
    res = calc.run_full_calculation()
    u = evaluate_uncertainty(calc, res, sigma_measure=0.01, recommend=0, repeats=4, seed=3)

    sig_hi = detect_changes(calc, res, u, confidence=1.0 - 1e-16)
    assert math.isfinite(sig_hi.significant_cut)
    assert math.isfinite(sig_hi.significant_fill)
    assert math.isfinite(sig_hi.fixed_lod)

    # 极小手动 cell 必拦截而非 OOM
    with pytest.raises(ValueError):
        detect_changes(calc, res, u, cell=1e-6)


def test_survey_plan_nan_rejection_exact_conservative_bracket_and_huge_point_count():
    """Wave 1 (#98): 非有限不确定度不可误判达标 + 保守点数单点精确闭式解 + 10^16 点数无 int64 溢出。"""
    u_nan = UncertaintyResult(
        tin=(1000.0, 0.0, 1000.0),
        bias=(0.0, 0.0, 0.0),
        estimate=(1000.0, 0.0, 1000.0),
        interp_sigma=(float("nan"), 0.0, float("nan")),
        measure_sigma=(1.0, 0.0, 1.0),
        sigma=(float("nan"), 0.0, float("nan")),
        sigma_measure=0.01,
        repeats=4,
    )
    p_nan = plan_survey(u_nan, point_count=200, target=0.05)
    assert p_nan.reached is False
    assert math.isnan(p_nan.current)

    # 正常合成不确定度校验单点精确边界：_half_widths(k) <= target < _half_widths(k-1)
    u_ok = UncertaintyResult(
        tin=(1000.0, 800.0, 200.0),
        bias=(0.0, 0.0, 0.0),
        estimate=(1000.0, 800.0, 200.0),
        interp_sigma=(40.0, 30.0, 50.0),
        measure_sigma=(5.0, 4.0, 6.0),
        sigma=(math.hypot(40.0, 5.0), math.hypot(30.0, 4.0), math.hypot(50.0, 6.0)),
        sigma_measure=0.01,
        repeats=8,
    )
    n0 = 200
    target = 0.03
    plan = plan_survey(u_ok, point_count=n0, target=target, item="cut_fill")
    assert plan.conservative is not None and plan.conservative >= 1
    k = plan.conservative
    indices = (0, 1)
    hw_k = float(_half_widths(u_ok, indices, np.array([n0 / (n0 + k)]), np.array([math.sqrt(n0 / (n0 + k))]))[0])
    hw_prev = float(
        _half_widths(u_ok, indices, np.array([n0 / (n0 + k - 1)]), np.array([math.sqrt(n0 / (n0 + k - 1))]))[0]
    )
    assert hw_k <= target + 1e-12
    assert hw_prev > target - 1e-12

    # 超大 point_count = 10**16 不发生 int64 溢出
    plan_huge = plan_survey(u_ok, point_count=10**16, target=0.03, item="cut_fill")
    assert plan_huge.conservative is not None and plan_huge.conservative > 0
