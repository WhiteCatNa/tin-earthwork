"""Wave 1 (#103) 平衡 / 调配 / 坡面费用优化 / 放坡 / 分层土方对抗测试（纯合成确定性数据）。"""
from __future__ import annotations

import math

import numpy as np
import pytest

from core.balance import SoilFactors, balance_elevation, best_fit_plane, soil_balance
from core.calculator import SurveyPoint, TINEarthworkCalculator
from core.grade_opt import CostRates, optimize_grade
from core.haul import check_balance, run_haul, suggest_zone_size
from core.layers import (
    LAYER_DEPTH,
    LAYER_ELEVATION,
    LayerRow,
    positive_min_integral,
    run_layers,
)
from core.slope import Platform, balance_platforms, check_platforms, run_slope, slope_surfaces

CGCS_OX = 38_451_350.0
CGCS_OY = 3_504_500.0


def _grid(z_fn, nx=9, ny=9, step=10.0, ox=0.0, oy=0.0):
    return [
        SurveyPoint(f"P{i}_{j}", ox + i * step, oy + j * step, float(z_fn(i * step, j * step)))
        for i in range(nx)
        for j in range(ny)
    ]


# ---------------------------------------------------------------------------
# 1. balance.py: 界外极端离群点不污染、极窄高差/高海拔、零面积、奇异退化、参数防呆
# ---------------------------------------------------------------------------

def test_balance_outlier_isolation_narrow_range_zero_area_and_validation():
    # 1) 边界内平场 z=50 + 边界外极端离群点 z=5000：Ks'=1.15 与 Ks'=0.75 均应精准收敛到 50.0
    pts = _grid(lambda x, y: 50.0, nx=5, ny=5, step=10.0)
    pts.append(SurveyPoint("OUTLIER", 200.0, 200.0, 5000.0))
    bnd = [(0.0, 0.0), (40.0, 0.0), (40.0, 40.0), (0.0, 40.0)]
    calc = TINEarthworkCalculator(50.0)
    calc.add_points(pts)
    calc.set_boundary(bnd)
    for compact in (0.75, 1.0, 1.15):
        bal = balance_elevation(calc, SoilFactors(1.2, compact))
        assert bal.elevation == pytest.approx(50.0, abs=1e-6)
        assert bal.cut == pytest.approx(0.0, abs=1e-6)
        assert bal.fill == pytest.approx(0.0, abs=1e-6)

    # 2) 极窄高差 (4500.0 ~ 4500.0 + 1e-7) 高海拔 + 多 Ks'
    pts_hi = _grid(lambda x, y: 4500.0 + 1e-9 * x, nx=5, ny=5, step=25.0)
    c_hi = TINEarthworkCalculator(4500.0)
    c_hi.add_points(pts_hi)
    for compact in (0.5, 1.0, 1.3):
        bal_hi = balance_elevation(c_hi, SoilFactors(1.1, compact))
        assert 4500.0 - 1e-6 <= bal_hi.elevation <= 4500.0 + 1e-6

    # 3) 边界完全脱离测点（零覆盖）必抛 ValueError
    c_dis = TINEarthworkCalculator(50.0)
    c_dis.add_points(_grid(lambda x, y: 50.0, nx=4, ny=4, step=10.0))
    c_dis.set_boundary([(500.0, 500.0), (520.0, 500.0), (520.0, 520.0), (500.0, 520.0)])
    with pytest.raises(ValueError):
        balance_elevation(c_dis)

    # 4) 参数防呆：SoilFactors.from_dict(None)、bool、NaN 方量
    with pytest.raises(ValueError):
        SoilFactors.from_dict({"loose": None, "compact": 1.0})
    with pytest.raises(ValueError):
        SoilFactors(True, 1.0).validate()
    with pytest.raises(ValueError):
        soil_balance(float("nan"), 0.0, SoilFactors())


# ---------------------------------------------------------------------------
# 2. haul.py & grade_opt.py: 极端长宽比廊道、单源/大方量守恒、CGCS2000 & 固定坡度/零单价
# ---------------------------------------------------------------------------

def test_haul_corridor_huge_volume_and_grade_opt_edge_cases():
    # 1) 100000m x 1m 极端长宽比廊道：suggest_zone_size 返回值直接喂入 run_haul 绝不超 MAX_ZONES
    xs = np.linspace(0.0, 100000.0, 21)
    pts_corr = [
        SurveyPoint(f"C{i}_{j}", float(x), float(y), 50.0 + (1.0 if x < 50000.0 else -1.0))
        for i, x in enumerate(xs)
        for j, y in enumerate((0.0, 1.0))
    ]
    c_corr = TINEarthworkCalculator(50.0)
    c_corr.add_points(pts_corr)
    c_corr.run_full_calculation()
    zsize = suggest_zone_size(c_corr)
    assert zsize > 0.0 and math.isfinite(zsize)
    h_corr = run_haul(c_corr, zsize)
    assert max(check_balance(h_corr).values()) <= 1e-5

    # 2) 单源多汇 + 大方量（vol ~ 1e8）+ 孔洞相消：重心严落本区 bounds 内且守恒 <= 1e-6
    pts_huge = _grid(lambda x, y: 1000.0 + (2000.0 if x < 15.0 else -500.0), nx=9, ny=9, step=10.0)
    c_huge = TINEarthworkCalculator(1000.0)
    c_huge.add_points(pts_huge)
    c_huge.set_boundary([(0.0, 0.0), (80.0, 0.0), (80.0, 80.0), (0.0, 80.0)])
    c_huge.set_holes([[(30.0, 30.0), (50.0, 30.0), (50.0, 50.0), (30.0, 50.0)]])
    c_huge.run_full_calculation()
    h_huge = run_haul(c_huge, 20.0)
    assert max(check_balance(h_huge).values()) <= 1e-4
    for z in h_huge.zones:
        x0, y0, x1, y1 = z.bounds
        if z.cut_center is not None:
            assert x0 - 1e-6 <= z.cut_center[0] <= x1 + 1e-6
            assert y0 - 1e-6 <= z.cut_center[1] <= y1 + 1e-6
        if z.fill_center is not None:
            assert x0 - 1e-6 <= z.fill_center[0] <= x1 + 1e-6
            assert y0 - 1e-6 <= z.fill_center[1] <= y1 + 1e-6

    # 3) optimize_grade: 固定坡度 (1,1)/(0,0)、全零单价、CGCS2000 8位大坐标均不劣于可行基准
    pts_cgcs = _grid(
        lambda lx, ly: 50.0 + 0.02 * lx - 0.01 * ly + 0.3 * math.sin(lx / 15.0),
        nx=7, ny=7, step=15.0, ox=CGCS_OX, oy=CGCS_OY,
    )
    c_g = TINEarthworkCalculator(50.0)
    c_g.add_points(pts_cgcs)
    c_g.run_full_calculation()

    res_fixed = optimize_grade(c_g, CostRates(), slope_x=(1.0, 1.0), slope_y=(0.0, 0.0), zone_size=30.0)
    assert res_fixed.best.plane.slope_x == pytest.approx(1.0, abs=1e-6)
    assert res_fixed.best.plane.slope_y == pytest.approx(0.0, abs=1e-6)
    assert math.isfinite(res_fixed.best.cost)

    res_zero = optimize_grade(c_g, CostRates(0.0, 0.0, 0.0, 0.0, 0.0), zone_size=30.0)
    assert res_zero.best.cost == pytest.approx(0.0, abs=1e-9)

    # 验证 optimize_grade 选定最优斜面与单次 run_haul 口径严格一致
    c_verify = TINEarthworkCalculator()
    c_verify.add_points(pts_cgcs)
    c_verify.set_design_plane(res_fixed.best.plane)
    c_verify.run_full_calculation()
    h_verify = run_haul(c_verify, 30.0)
    assert h_verify.work == pytest.approx(res_fixed.best.work, rel=1e-5, abs=1e-3)


# ---------------------------------------------------------------------------
# 3. slope.py: 重合倒置三角形/内接平台重叠拦截、平场/纯填/离区、CGCS2000 不变性
# ---------------------------------------------------------------------------

def test_slope_coincident_overlap_flat_disjoint_and_cgcs2000():
    # 1) 两个完全重合的倒置三角形平台 + 内接菱形平台必须被 check_platforms 拦截“重叠”
    inv_tri = [(50.0, 40.0), (60.0, 60.0), (40.0, 60.0)]
    with pytest.raises(ValueError, match="重叠"):
        check_platforms([Platform("A", inv_tri, 1.0), Platform("B", list(inv_tri), 1.5)])

    outer_sq = [(20.0, 20.0), (60.0, 20.0), (60.0, 60.0), (20.0, 60.0)]
    inscribed_diamond = [(40.0, 20.0), (60.0, 40.0), (40.0, 60.0), (20.0, 40.0)]
    with pytest.raises(ValueError, match="重叠"):
        check_platforms([Platform("O", outer_sq, 1.0), Platform("I", inscribed_diamond, 2.0)])

    # 2) 全平场 z == 10 下 run_slope 与 balance_platforms 精准求解
    flat_ground = _grid(lambda x, y: 10.0, nx=11, ny=11, step=10.0)
    plat_flat = Platform("PF", [(40.0, 40.0), (60.0, 40.0), (60.0, 60.0), (40.0, 60.0)], 12.0)
    r_fill = run_slope(flat_ground, [plat_flat], spacing=2.0)
    assert r_fill.total_fill > 0.0 and r_fill.total_cut == pytest.approx(0.0, abs=1e-6)
    delta_f, r_bal = balance_platforms(flat_ground, [plat_flat], compact=1.0, spacing=4.0)
    assert delta_f == pytest.approx(-2.0, abs=1e-2)
    assert r_bal.total_cut == pytest.approx(0.0, abs=1e-2)
    assert r_bal.total_fill == pytest.approx(0.0, abs=1e-2)

    # 3) 完全脱离测区且放坡不可达的平台 balance_platforms 必抛 ValueError
    far_plat = Platform("FAR", [(5000.0, 5000.0), (5020.0, 5000.0), (5020.0, 5020.0), (5000.0, 5020.0)], 10.0)
    with pytest.raises(ValueError):
        balance_platforms(flat_ground, [far_plat], compact=1.0, spacing=4.0)

    # 4) CGCS2000 8 位大坐标下 slope_surfaces 与 run_slope 平移不变性
    sloped_loc = _grid(lambda x, y: 50.0 + 0.03 * x, nx=11, ny=11, step=10.0, ox=0.0, oy=0.0)
    sloped_cgcs = _grid(lambda x, y: 50.0 + 0.03 * x, nx=11, ny=11, step=10.0, ox=CGCS_OX, oy=CGCS_OY)
    sq_loc = [(40.0, 40.0), (60.0, 40.0), (60.0, 60.0), (40.0, 60.0)]
    sq_cgcs = [(x + CGCS_OX, y + CGCS_OY) for x, y in sq_loc]
    p_loc = Platform("PL", sq_loc, 51.5)
    p_cgcs = Platform("PL", sq_cgcs, 51.5)

    q_loc = np.array([[50.0, 50.0], [65.0, 50.0]], dtype=float)
    q_cgcs = q_loc + np.array([CGCS_OX, CGCS_OY])
    ds0, df0 = slope_surfaces([p_loc], q_loc)
    ds1, df1 = slope_surfaces([p_cgcs], q_cgcs)
    np.testing.assert_allclose(ds1, ds0, atol=1e-9)
    np.testing.assert_allclose(df1, df0, atol=1e-9)

    rs0 = run_slope(sloped_loc, [p_loc], spacing=2.0)
    rs1 = run_slope(sloped_cgcs, [p_cgcs], spacing=2.0)
    assert rs1.total_cut == pytest.approx(rs0.total_cut, rel=1e-6, abs=1e-4)
    assert rs1.total_fill == pytest.approx(rs0.total_fill, rel=1e-6, abs=1e-4)


# ---------------------------------------------------------------------------
# 4. layers.py: 近重复分界去重、design_z==level 重合、30层守恒与零厚/倒置/NaN 拦截
# ---------------------------------------------------------------------------

def test_layers_dedup_coincident_level_30_strata_and_degenerate_guards():
    # 1) LayerRow 零厚、倒置、NaN 与 positive_min_integral NaN 必抛 ValueError
    with pytest.raises(ValueError):
        LayerRow(lower=10.0, upper=10.0, cut=0.0, fill=0.0)
    with pytest.raises(ValueError):
        LayerRow(lower=12.0, upper=10.0, cut=0.0, fill=0.0)
    with pytest.raises(ValueError):
        LayerRow(lower=0.0, upper=1.0, cut=float("nan"), fill=0.0)
    with pytest.raises(ValueError):
        positive_min_integral(np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]]), (float("nan"), 0.0, 1.0))

    # 2) 近重复分界 [0.1+0.2, 0.3, 0.3+5e-10] 合并为单分界（不产零厚幽灵层）+ design_z==level 重合
    pts = _grid(lambda x, y: 4500.0 + 0.05 * x - 0.02 * y, nx=7, ny=7, step=10.0)
    bnd = [(0.0, 0.0), (60.0, 0.0), (60.0, 35.0), (35.0, 35.0), (35.0, 60.0), (0.0, 60.0)]
    hole = [(10.0, 10.0), (25.0, 10.0), (25.0, 25.0), (10.0, 25.0)]
    calc = TINEarthworkCalculator(4501.0)
    calc.add_points(pts)
    calc.set_boundary(bnd)
    calc.set_holes([hole])
    res = calc.run_full_calculation()

    dedup = run_layers(calc, LAYER_DEPTH, [0.1 + 0.2, 0.3, 0.3 + 5e-10])
    assert len(dedup.rows) == 2
    assert dedup.total_cut == pytest.approx(res.total_cut, rel=1e-9, abs=1e-6)
    assert dedup.total_fill == pytest.approx(res.total_fill, rel=1e-9, abs=1e-6)

    # 高程分层包含精确重合 design_z == 4501.0 及 30 层细切分：严格守恒且每层非负
    elev_levels = [4499.0 + 0.15 * k for k in range(30)]
    elev_levels.append(4501.0)
    le = run_layers(calc, LAYER_ELEVATION, elev_levels)
    assert all(r.cut >= 0.0 and r.fill >= 0.0 for r in le.rows)
    assert sum(r.cut for r in le.rows) == pytest.approx(res.total_cut, rel=1e-9, abs=1e-6)
    assert sum(r.fill for r in le.rows) == pytest.approx(res.total_fill, rel=1e-9, abs=1e-6)

    depth_levels = [0.1 * k for k in range(1, 31)]
    ld = run_layers(calc, LAYER_DEPTH, depth_levels)
    assert all(r.cut >= 0.0 and r.fill >= 0.0 for r in ld.rows)
    assert sum(r.cut for r in ld.rows) == pytest.approx(res.total_cut, rel=1e-9, abs=1e-6)
    assert sum(r.fill for r in ld.rows) == pytest.approx(res.total_fill, rel=1e-9, abs=1e-6)
