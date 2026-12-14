"""不确定度评定：抽稀外推修正内插偏差、95% 区间、补测点推荐、报表与导出。"""
import math

import numpy as np
import pytest
from openpyxl import load_workbook

from core.calculator import COMPARE_DESIGN, SurveyPoint, TINEarthworkCalculator
from core.uncertainty import (
    Z95,
    AnalyticalJacobianResult,
    _area_weights2,
    _nearest_cv,
    analytical_jacobian_and_rectification,
    evaluate_uncertainty,
)
from gui.uncertainty_window import export_recommendations_csv, export_recommendations_dxf
from utils.data_handler import DataExporter, load_project, save_project

SIZE = 100.0
SQUARE = [(0.0, 0.0), (SIZE, 0.0), (SIZE, SIZE), (0.0, SIZE)]


def hill(x, y):
    """场地中间一个高斯山包，设计高程 50 时只有挖方。"""
    return 50 + 3 * np.exp(-((x - 50) ** 2 + (y - 50) ** 2) / (2 * 20 ** 2))


def hill_volume():
    # ∫∫ 3·exp(−r²/2s²) 在 [0,100]² 上：3·2πs²·(erf(50/(s√2)))²
    s = 20.0
    return 3 * 2 * math.pi * s * s * math.erf(50 / (s * math.sqrt(2))) ** 2


def _points(func, n=300, seed=1, noise=0.0, prefix="P"):
    rng = np.random.default_rng(seed)
    xy = np.vstack([SQUARE, rng.uniform(0, SIZE, (n, 2))])
    z = func(xy[:, 0], xy[:, 1]) + rng.normal(0, noise, len(xy)) * (noise > 0)
    return [SurveyPoint(f"{prefix}{i}", float(x), float(y), float(v)) for i, ((x, y), v) in enumerate(zip(xy, z))]


def _calc(func=hill, n=300, seed=1, noise=0.0, holes=None):
    calc = TINEarthworkCalculator(50.0)
    calc.add_points(_points(func, n, seed, noise))
    calc.set_boundary(SQUARE)
    if holes:
        calc.set_holes(holes)
    return calc, calc.run_full_calculation()


def test_bias_correction_moves_toward_truth():
    truth = hill_volume()
    errors = []
    for seed in range(4):
        calc, result = _calc(n=200, seed=seed)
        u = evaluate_uncertainty(calc, result, sigma_measure=0.0, seed=seed)
        assert u.tin[0] == pytest.approx(result.total_cut)
        assert u.bias[0] < 0                 # 山包被削平：TIN 法挖方偏小
        assert abs(u.estimate[0] - truth) < 1.96 * u.sigma[0]
        errors.append((abs(result.total_cut - truth), abs(u.estimate[0] - truth)))
    before, after = np.array(errors).mean(axis=0)
    assert after < 0.8 * before


def test_plane_has_no_interpolation_error():
    calc, result = _calc(lambda x, y: 49 + 0.02 * x + 0.01 * y)
    u = evaluate_uncertainty(calc, result, sigma_measure=0.01, recommend=5)
    assert all(abs(b) < 1e-6 for b in u.bias)
    assert all(s < 1e-6 for s in u.interp_sigma)
    # 只有测量误差：σ ≈ σm·√Σw²，约为 σm·A/√n
    assert u.sigma[2] == pytest.approx(u.measure_sigma[2])
    assert 0.3 < u.sigma[2] / (0.01 * SIZE * SIZE / math.sqrt(304)) < 3
    assert not u.recommendations          # 留一残差只是测量误差，不推荐
    assert any("看不出内插误差" in w for w in u.warnings)


def test_recommendations_inside_and_decreasing():
    hole = [(60.0, 60.0), (80.0, 60.0), (80.0, 80.0), (60.0, 80.0)]
    calc, result = _calc(n=250, holes=[hole])
    u = evaluate_uncertainty(calc, result, sigma_measure=0.005, recommend=15)
    assert len(u.recommendations) == 15
    remaining = [r.remaining for r in u.recommendations]
    assert remaining == sorted(remaining, reverse=True) and 0 < remaining[-1] < 1
    gains = [r.reduction for r in u.recommendations]
    assert all(g > 0 for g in gains)
    for r in u.recommendations:
        assert 0 <= r.x <= SIZE and 0 <= r.y <= SIZE
        assert not (60 < r.x < 80 and 60 < r.y < 80)
    assert u.triangle_sigma and u.indicator > 0


def test_recommended_points_beat_random_points():
    truth = hill_volume()
    gains = []
    for seed in range(3):
        rng = np.random.default_rng(100 + seed)
        points = _points(hill, 150, seed)
        calc = TINEarthworkCalculator(50.0)
        calc.add_points(points)
        calc.set_boundary(SQUARE)
        result = calc.run_full_calculation()
        u = evaluate_uncertainty(calc, result, sigma_measure=0.0, recommend=20, seed=seed)
        errors = []
        for extra in ([(r.x, r.y) for r in u.recommendations], rng.uniform(0, SIZE, (20, 2))):
            more = points + [SurveyPoint(f"N{k}", float(x), float(y), float(hill(x, y))) for k, (x, y) in enumerate(extra)]
            again = TINEarthworkCalculator(50.0)
            again.add_points(more)
            again.set_boundary(SQUARE)
            errors.append(abs(again.run_full_calculation().total_cut - truth))
        gains.append(errors)
    recommended, random_points = np.array(gains).mean(axis=0)
    assert recommended < random_points


def test_too_few_points_measurement_only():
    calc, result = _calc(n=8)
    u = evaluate_uncertainty(calc, result, sigma_measure=0.02)
    assert u.repeats == 0 and u.bias == (0.0, 0.0, 0.0)
    assert u.sigma[2] > 0
    assert any("内部测点少于" in w for w in u.warnings)


def test_compare_modes():
    calc = TINEarthworkCalculator()
    calc.add_points(_points(hill, 200, 1))
    calc.set_compare_points(_points(lambda x, y: 50 + 0 * x, 150, 2, prefix="Q"))
    calc.set_boundary(SQUARE)
    result = calc.run_full_calculation()
    u = evaluate_uncertainty(calc, result, sigma_measure=0.01, recommend=3)
    assert u.repeats >= 2 and u.bias[0] < 0
    assert len(u.recommendations) == 0 or len(u.recommendations) == 3   # 后期为平面，不一定推荐
    # 两期对比测量误差计两次，大于只有一期
    single, _ = _calc(n=200)
    assert u.measure_sigma[2] > evaluate_uncertainty(single, single.run_full_calculation(), 0.01).measure_sigma[2]

    design = TINEarthworkCalculator()
    design.add_points(_points(hill, 200, 1))
    design.set_compare_points(_points(lambda x, y: 50 + 0 * x, 30, 3, prefix="D"), kind=COMPARE_DESIGN)
    design.set_boundary(SQUARE)
    result = design.run_full_calculation()
    u = evaluate_uncertainty(design, result, sigma_measure=0.01, recommend=3)
    assert u.bias[0] < 0 and len(u.recommendations) == 3


def test_helpers_and_validation():
    calc, result = _calc(n=50)
    with pytest.raises(ValueError):
        evaluate_uncertainty(calc, result, sigma_measure=-1)
    with pytest.raises(ValueError):
        evaluate_uncertainty(calc, result, recommend=5000)
    grid = [SurveyPoint(f"G{i}", float(i % 10), float(i // 10), 0.0) for i in range(100)]
    assert _nearest_cv(grid) < 0.05
    assert _nearest_cv(_points(hill, 300)) > 0.3
    # 1 m 格网：64 个内部点各分担 1 m²，边上的点分担更少，Σw = 81
    assert 64 < _area_weights2(grid, 81.0) < 81
    assert _area_weights2(grid, 162.0) == pytest.approx(4 * _area_weights2(grid, 81.0))


def test_reports_and_exports(tmp_path):
    calc, result = _calc(n=200)
    result.uncertainty = evaluate_uncertainty(calc, result, sigma_measure=0.01, recommend=4)
    rows = DataExporter.summary_rows(result)
    assert any(row[0] == "不确定度评定" for row in rows)
    path = tmp_path / "u.xlsx"
    assert DataExporter("测试").export_summary_excel(result, str(path), calc.points)
    sheet = load_workbook(path)["不确定度评定"]
    values = [c.value for row in sheet.iter_rows() for c in row if c.value is not None]
    assert "挖方" in values and "R4" in values
    assert "【不确定度评定】" in DataExporter("测试").generate_report_text(result, len(calc.points))

    csv_path = tmp_path / "r.csv"
    export_recommendations_csv(result.uncertainty, str(csv_path))
    assert csv_path.read_text(encoding="utf-8-sig").splitlines()[1].startswith("R1,")
    dxf = tmp_path / "r.dxf"
    export_recommendations_dxf(result.uncertainty, str(dxf))
    assert dxf.read_text().count("POINT") == 4

    project = tmp_path / "p.tinproj.json"
    save_project(str(project), calc.points, SQUARE, uncertainty={"enabled": True, "sigma_measure": 0.01, "recommend": 4})
    assert load_project(str(project))["uncertainty"]["recommend"] == 4


def test_recommendations_drawn_on_result_plot():
    from matplotlib.figure import Figure
    from utils.plotter import PLOT_COLORS, draw_result

    calc, result = _calc(n=200)
    result.uncertainty = evaluate_uncertainty(calc, result, sigma_measure=0.005, recommend=6)
    ax = Figure().add_subplot(111)
    artists = draw_result(ax, result, calc.points, result.boundary_points, dict(PLOT_COLORS), fine=False)
    assert len(artists["recommend"].get_xdata()) == 6
    assert any("推荐补测点" in str(h.get_label()) for h in artists["legend"])


def test_progress_callback_and_greedy_matches_full_heap():
    calc, result = _calc(n=250)
    steps = []
    u = evaluate_uncertainty(calc, result, 0.005, recommend=12, progress=lambda f, text: steps.append((f, text)))
    fractions = [f for f, _ in steps]
    assert fractions == sorted(fractions) and len(steps) == 9 and 0 <= fractions[-1] < 1
    # 只把初始收益前 recommend 名放进堆：多推荐几个点时，前 12 个应完全相同
    more = evaluate_uncertainty(calc, result, 0.005, recommend=40)
    assert [(r.x, r.y) for r in u.recommendations] == [(r.x, r.y) for r in more.recommendations[:12]]


# ---------------------------------------------------------------------------
# 解析 IDW 耦合雅可比与 7 点 Dunavant Fubini 薄层零线整流高精度数学单测
# ---------------------------------------------------------------------------

def _build_idw_strip_mesh(x_offset: float = 0.0, y_offset: float = 0.0, dh_val: float = 0.020):
    """构建狭长站场网格（内部实测点 + IDW 边口点）及精确 IDW 耦合矩阵 B。"""
    from scipy.spatial import Delaunay, cKDTree

    rng = np.random.default_rng(1234)
    # 内部 36 个实测点分布在 (4..96) × (3..17)
    mx = np.linspace(6.0, 94.0, 12)
    my = np.linspace(4.0, 16.0, 3)
    gx, gy = np.meshgrid(mx, my)
    meas_xy = np.column_stack([
        gx.ravel() + rng.uniform(-0.8, 0.8, gx.size),
        gy.ravel() + rng.uniform(-0.6, 0.6, gy.size),
    ])
    # 沿 0..100 × 0..20 四周布设 48 个边口加密点
    top = np.column_stack([np.linspace(0.0, 100.0, 19), np.full(19, 20.0)])
    bot = np.column_stack([np.linspace(0.0, 100.0, 19), np.full(19, 0.0)])
    left = np.column_stack([np.zeros(5), np.linspace(4.0, 16.0, 5)])
    right = np.column_stack([np.full(5, 100.0), np.linspace(4.0, 16.0, 5)])
    bnd_xy = np.vstack([bot, top, left, right])

    all_xy = np.vstack([meas_xy, bnd_xy])
    tri = Delaunay(all_xy)
    tris = tri.simplices.astype(np.int64)

    n_meas = len(meas_xy)
    n_bnd = len(bnd_xy)
    bnd_mask = np.zeros(n_meas + n_bnd, dtype=bool)
    bnd_mask[n_meas:] = True

    k_eff = min(12, n_meas)
    dists, idxs = cKDTree(meas_xy).query(bnd_xy, k=k_eff)
    inv = 1.0 / (dists ** 2 + 1e-12)
    weights = inv / inv.sum(axis=1, keepdims=True)
    b_mat = np.zeros((n_bnd, n_meas), dtype=np.float64)
    for row_i in range(n_bnd):
        b_mat[row_i, idxs[row_i]] = weights[row_i]

    dh_meas = np.full(n_meas, dh_val, dtype=np.float64)
    dh_all = np.concatenate([dh_meas, b_mat @ dh_meas])
    pts = np.column_stack([all_xy[:, 0] + x_offset, all_xy[:, 1] + y_offset, dh_all])
    return pts, tris, bnd_mask, b_mat


def _exact_zero_line_fill_volumes(areas: np.ndarray, tri_dh: np.ndarray) -> np.ndarray:
    """精确闭式零填挖线剖分：批量计算 (S, M, 3) 高差数组下每次采样的总填方量 (S,)。"""
    h = np.sort(tri_dh, axis=-1)
    h0, h1, h2 = h[..., 0], h[..., 1], h[..., 2]
    all_fill = h2 <= 0.0
    one_neg = (h0 < 0.0) & (h1 >= 0.0) & (h2 > 0.0)
    two_neg = (h0 < 0.0) & (h1 < 0.0) & (h2 > 0.0)

    a = areas[None, :]
    v_fill = np.zeros_like(h0)
    v_fill = np.where(all_fill, -a * (h0 + h1 + h2) / 3.0, v_fill)

    denom_1 = np.where(one_neg, (h1 - h0) * (h2 - h0), 1.0)
    v_one = a * ((-h0) ** 3) / (3.0 * denom_1)
    v_fill = np.where(one_neg, v_one, v_fill)

    denom_2 = np.where(two_neg, (h2 - h0) * (h2 - h1), 1.0)
    v_cut_two = a * (h2 ** 3) / (3.0 * denom_2)
    v_net_two = a * (h0 + h1 + h2) / 3.0
    v_fill = np.where(two_neg, np.maximum(v_cut_two - v_net_two, 0.0), v_fill)
    return v_fill.sum(axis=1)


def test_analytical_jacobian_area_conservation_and_cgcs2000_invariance():
    pts_local, tris, bnd_mask, _ = _build_idw_strip_mesh(0.0, 0.0, dh_val=0.018)
    pts_cgcs, _, _, _ = _build_idw_strip_mesh(38451350.0, 3504500.0, dh_val=0.018)

    r_loc = analytical_jacobian_and_rectification(pts_local, tris, sigma_z=0.004, boundary_nodes=bnd_mask)
    r_big = analytical_jacobian_and_rectification(pts_cgcs, tris, sigma_z=0.004, boundary_nodes=bnd_mask)

    assert isinstance(r_loc, AnalyticalJacobianResult)
    # 面积严格守恒：Σ α_i == A_eff == 100 * 20 = 2000 m²
    assert r_loc.effective_area_m2 == pytest.approx(2000.0, rel=1e-12, abs=1e-9)
    assert float(r_loc.alpha.sum()) == pytest.approx(r_loc.effective_area_m2, rel=1e-12, abs=1e-9)
    assert r_loc.alpha_norm_m2 == pytest.approx(float(np.linalg.norm(r_loc.alpha)), rel=1e-12)
    assert r_loc.sigma_v_lin_m3 == pytest.approx(0.004 * r_loc.alpha_norm_m2, rel=1e-12)
    assert r_loc.ci95_m3 == pytest.approx(Z95 * r_loc.sigma_v_lin_m3, rel=1e-12)

    # CGCS2000 8 位大坐标质心平移不变性：
    # 在 3.85e7 m 量级 IEEE-754 float64 1-ULP 为 2^-27 ≈ 7.45e-9 m，
    # 输入加偏移本身即引入 ~2e-10 不可消除量化舍入，故平移对比采用物理 ULP 界限 rtol=1e-8/atol=1e-8
    assert r_big.effective_area_m2 == pytest.approx(2000.0, rel=1e-12, abs=1e-9)
    assert float(r_big.alpha.sum()) == pytest.approx(r_big.effective_area_m2, rel=1e-12, abs=1e-9)
    assert np.allclose(r_big.alpha, r_loc.alpha, rtol=1e-8, atol=1e-8)
    assert r_big.alpha_norm_m2 == pytest.approx(r_loc.alpha_norm_m2, rel=1e-8)
    assert r_big.fubini_false_fill_m3 == pytest.approx(r_loc.fubini_false_fill_m3, rel=1e-8)


def test_analytical_jacobian_idw_coupling_amplification_and_finite_diff_exactness():
    pts, tris, bnd_mask, b_mat = _build_idw_strip_mesh(dh_val=0.025)
    n_meas = int((~bnd_mask).sum())
    n_bnd = int(bnd_mask.sum())

    res = analytical_jacobian_and_rectification(pts, tris, sigma_z=0.004, boundary_nodes=bnd_mask, idw_k=12, idw_p=2.0)
    assert res.measured_count == n_meas
    assert res.boundary_count == n_bnd
    assert np.all(res.alpha[bnd_mask] == 0.0)
    assert float(res.alpha[~bnd_mask].sum()) == pytest.approx(res.effective_area_m2, rel=1e-12)
    # IDW 边口耦合放大效应（相对仅计内点与全节点独立假设均严格 > 1）
    assert res.idw_amp_vs_interior > 1.05
    assert res.idw_amp_vs_independent > 1.02

    # 索引集合传参与布尔掩码结果逐位一致
    bnd_indices = set(np.flatnonzero(bnd_mask).tolist())
    res_set = analytical_jacobian_and_rectification(pts, tris, sigma_z=0.004, boundary_nodes=bnd_indices, idw_k=12, idw_p=2.0)
    assert np.allclose(res_set.alpha, res.alpha, rtol=0.0, atol=1e-12)

    # 链式法则逐点有限差分精确检验：∂V_net/∂z_i == alpha[i]
    p0, p1, p2 = pts[tris[:, 0], :2], pts[tris[:, 1], :2], pts[tris[:, 2], :2]
    areas = 0.5 * np.abs((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1]))

    def net_volume_from_meas(z_meas: np.ndarray) -> float:
        z_all = np.concatenate([z_meas, b_mat @ z_meas])
        return float(np.dot(areas, z_all[tris].mean(axis=1)))

    base_meas = pts[:n_meas, 2].copy()
    v0 = net_volume_from_meas(base_meas)
    eps = 1e-4
    for idx in (0, 5, 17, n_meas - 1):
        perturbed = base_meas.copy()
        perturbed[idx] += eps
        fd_alpha = (net_volume_from_meas(perturbed) - v0) / eps
        assert fd_alpha == pytest.approx(res.alpha[idx], rel=1e-9, abs=1e-9)


def test_analytical_thin_layer_safety_threshold_and_fubini_monotonicity():
    pts, tris, bnd_mask, _ = _build_idw_strip_mesh(dh_val=0.020)
    # 极小噪声 1 mm 下满足安全判据且虚补非负（高信噪比 t>30 处浮点下溢至 0 属正常）
    r_tiny = analytical_jacobian_and_rectification(pts, tris, sigma_z=0.001, boundary_nodes=bnd_mask)
    assert r_tiny.eta == pytest.approx(20.0, rel=1e-12)
    assert r_tiny.thin_layer_safe is True
    assert r_tiny.fubini_false_fill_m3 >= 0.0

    sigmas = [0.0, 0.003, 0.004, 0.005, 0.006, 0.010, 0.020, 0.030]
    results = [
        analytical_jacobian_and_rectification(pts, tris, sigma_z=s, boundary_nodes=bnd_mask)
        for s in sigmas
    ]

    for s, r in zip(sigmas, results):
        assert r.hbar_m == pytest.approx(0.020, rel=1e-12)
        if s == 0.0:
            assert math.isinf(r.eta) and r.thin_layer_safe is True
            assert r.fubini_false_fill_m3 == 0.0
        elif s <= 0.005:
            # σ_z <= 0.25 h̄ (5 mm) 处于安全区
            assert r.eta >= 4.0 - 1e-12
            assert r.thin_layer_safe is True
        else:
            # σ_z > 0.25 h̄ 越过临界阈值
            assert r.eta < 4.0
            assert r.thin_layer_safe is False

    # Fubini 期望虚补方量随观测噪声 σ_z 严格单调递增
    fills = [r.fubini_false_fill_m3 for r in results]
    assert all(fills[i] < fills[i + 1] for i in range(len(fills) - 1))
    # 4 mm 安全区虚补微弱，升至 30 mm 时显著激增
    assert fills[2] < 0.1
    assert fills[-1] > fills[2] * 50.0

    # 零高差无边界耦合时的 Fubini 精确闭式恒等：E[V_-] == A * σ_z * mean_local_sigma_ratio / √(2π)
    pts_zero = pts.copy()
    pts_zero[:, 2] = 0.0
    r_zero = analytical_jacobian_and_rectification(pts_zero, tris, sigma_z=0.015, boundary_nodes=None)
    expected_zero = r_zero.effective_area_m2 * 0.015 * r_zero.mean_local_sigma_ratio / math.sqrt(2.0 * math.pi)
    assert r_zero.fubini_false_fill_m3 == pytest.approx(expected_zero, rel=1e-12)


def test_analytical_jacobian_and_fubini_match_monte_carlo():
    pts, tris, bnd_mask, b_mat = _build_idw_strip_mesh(dh_val=0.020)
    sigma_z = 0.018
    analytical = analytical_jacobian_and_rectification(
        pts, tris, sigma_z=sigma_z, boundary_nodes=bnd_mask, idw_k=12, idw_p=2.0
    )

    n_meas = int((~bnd_mask).sum())
    p0, p1, p2 = pts[tris[:, 0], :2], pts[tris[:, 1], :2], pts[tris[:, 2], :2]
    areas = 0.5 * np.abs((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1]))

    rng = np.random.default_rng(2026)
    n_mc = 1600
    noise_meas = rng.normal(0.0, sigma_z, size=(n_mc, n_meas))
    noise_bnd = noise_meas @ b_mat.T
    dh_samples = pts[:, 2][None, :] + np.concatenate([noise_meas, noise_bnd], axis=1)
    tri_dh = dh_samples[:, tris]  # (n_mc, M, 3)

    mc_net = (tri_dh.mean(axis=2) * areas[None, :]).sum(axis=1)
    mc_fill = _exact_zero_line_fill_volumes(areas, tri_dh)

    mc_sd_net = float(mc_net.std(ddof=1))
    mc_mean_fill = float(mc_fill.mean())
    assert mc_sd_net == pytest.approx(analytical.sigma_v_lin_m3, rel=0.06)
    assert mc_mean_fill == pytest.approx(analytical.fubini_false_fill_m3, rel=0.06)


def test_analytical_jacobian_with_clipped_calculator_triangles():
    # 1) 外边界精确裁剪 + 倾斜薄层地面：解析面积、雅可比和与面积加权均厚精确一致
    calc_outer = TINEarthworkCalculator(50.0)
    calc_outer.add_points(_points(lambda x, y: 50.03 + 0.0002 * x, n=120, seed=5))
    calc_outer.set_boundary([(10.0, 10.0), (90.0, 10.0), (90.0, 90.0), (10.0, 90.0)])
    res_outer = calc_outer.run_full_calculation()
    assert any(t.is_clipped and not t.is_boundary for t in res_outer.triangles)
    ana_outer = analytical_jacobian_and_rectification(calc_outer.points, res_outer.triangles, sigma_z=0.005)
    assert ana_outer.effective_area_m2 == pytest.approx(res_outer.computed_area, rel=1e-9, abs=1e-6)
    assert float(ana_outer.alpha.sum()) == pytest.approx(ana_outer.effective_area_m2, rel=1e-10)
    assert ana_outer.hbar_m == pytest.approx(res_outer.net_volume / res_outer.computed_area, rel=1e-9)
    assert ana_outer.thin_layer_safe is True

    # 2) 内部挖空岛屿裁剪 + 恒定薄层 30 mm：面积守恒、均厚精确且满足 σ_z=5 mm <= 0.25*30 mm
    hole = [(35.0, 35.0), (55.0, 35.0), (55.0, 55.0), (35.0, 55.0)]
    calc_hole, res_hole = _calc(func=lambda x, y: 50.03 + 0.0 * x, n=120, seed=5, holes=[hole])
    ana_hole = analytical_jacobian_and_rectification(calc_hole.points, res_hole.triangles, sigma_z=0.005)
    assert ana_hole.effective_area_m2 == pytest.approx(res_hole.computed_area, rel=1e-9, abs=1e-6)
    assert float(ana_hole.alpha.sum()) == pytest.approx(ana_hole.effective_area_m2, rel=1e-10)
    assert ana_hole.hbar_m == pytest.approx(0.03, rel=1e-10)
    assert ana_hole.thin_layer_safe is True


def test_analytical_jacobian_edge_cases_and_validation():
    empty = analytical_jacobian_and_rectification([], [], sigma_z=0.01)
    assert empty.effective_area_m2 == 0.0 and empty.alpha_norm_m2 == 0.0 and empty.fubini_false_fill_m3 == 0.0

    pts = np.array([[0.0, 0.0, 0.02], [10.0, 0.0, 0.02], [0.0, 10.0, 0.02]])
    tris = np.array([[0, 1, 2]])
    with pytest.raises(ValueError):
        analytical_jacobian_and_rectification(pts, tris, sigma_z=-0.01)
    with pytest.raises(ValueError):
        analytical_jacobian_and_rectification(pts, tris, sigma_z=float("nan"))
    with pytest.raises(ValueError):
        analytical_jacobian_and_rectification(pts, tris, sigma_z=0.01, idw_k=0)
    with pytest.raises(ValueError):
        analytical_jacobian_and_rectification(pts, tris, sigma_z=0.01, idw_k=True)
    with pytest.raises(ValueError):
        analytical_jacobian_and_rectification(pts, tris, sigma_z=0.01, idw_p=0.0)
    with pytest.raises(ValueError):
        analytical_jacobian_and_rectification(pts, tris, sigma_z=0.01, boundary_nodes=[True, True, True])
    bad_pts = np.array([[float("nan"), 0.0, 0.02], [10.0, 0.0, 0.02], [0.0, 10.0, 0.02]])
    with pytest.raises(ValueError):
        analytical_jacobian_and_rectification(bad_pts, tris, sigma_z=0.01)


def test_analytical_mixed_cut_fill_rectification_excess_and_mean_abs_depth():
    # 线性跨零斜坡：x ∈ [0, 100], y ∈ [0, 20]，dh(x) = 0.002 * (x - 50) ∈ [-0.10, +0.10] m
    # 偶数网格点（20 列）使中央条带三角形严格跨越 x=50 零线，真实触发跨零同号子剖分路径；
    # 因 dh(x) 为仿射函数，精确解析基准恒为：A = 2000 m²，V_net = 0，V_{-,det} = 50.0 m³，mean_abs_depth = 0.050 m
    from scipy.spatial import Delaunay

    gx, gy = np.meshgrid(np.linspace(0.0, 100.0, 20), np.linspace(0.0, 20.0, 5))
    xy = np.column_stack([gx.ravel(), gy.ravel()])
    dh = 0.002 * (xy[:, 0] - 50.0)
    pts = np.column_stack([xy, dh])
    tris = Delaunay(xy).simplices.astype(np.int64)
    assert np.any((dh[tris] > 0.0).any(axis=1) & (dh[tris] < 0.0).any(axis=1))

    sigma_z = 0.015
    res = analytical_jacobian_and_rectification(pts, tris, sigma_z=sigma_z)
    assert res.effective_area_m2 == pytest.approx(2000.0, rel=1e-12)
    assert abs(res.hbar_m) < 1e-12
    assert res.mean_abs_depth_m == pytest.approx(0.050, rel=1e-10, abs=1e-10)
    assert res.mean_abs_depth_m > abs(res.hbar_m)
    # 纯噪声半波整流增量严格不含 50.0 m³ 真实设计填方，且恒满足 fubini == V_{-,det} + excess
    assert 0.2 < res.rectification_excess_m3 < 2.0
    assert res.fubini_false_fill_m3 == pytest.approx(50.0 + res.rectification_excess_m3, rel=1e-10, abs=1e-9)

    # 对偶变量蒙特卡洛（1000 对 ±ε 精确消除线性方差）无偏校核纯噪声整流增量
    p0, p1, p2 = xy[tris[:, 0]], xy[tris[:, 1]], xy[tris[:, 2]]
    areas = 0.5 * np.abs((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1]))
    rng = np.random.default_rng(2027)
    eps = rng.normal(0.0, sigma_z, size=(1000, len(xy)))
    fill_pos = _exact_zero_line_fill_volumes(areas, (dh[None, :] + eps)[:, tris])
    fill_neg = _exact_zero_line_fill_volumes(areas, (dh[None, :] - eps)[:, tris])
    mc_mean_fill = float(0.5 * (fill_pos + fill_neg).mean())
    mc_excess = mc_mean_fill - 50.0
    assert mc_excess == pytest.approx(res.rectification_excess_m3, rel=0.05)
    assert mc_mean_fill == pytest.approx(res.fubini_false_fill_m3, rel=0.01)

    # 纯正余量薄层上：rectification_excess_m3 == fubini_false_fill_m3，mean_abs_depth_m == hbar_m
    pts_pos, tris_pos, bnd_pos, _ = _build_idw_strip_mesh(dh_val=0.020)
    r_pos = analytical_jacobian_and_rectification(pts_pos, tris_pos, sigma_z=0.012, boundary_nodes=bnd_pos)
    assert r_pos.rectification_excess_m3 == pytest.approx(r_pos.fubini_false_fill_m3, rel=1e-12)
    assert r_pos.mean_abs_depth_m == pytest.approx(r_pos.hbar_m, rel=1e-12)


def test_analytical_spatial_correlation_and_datum_drift():
    pts, tris, bnd_mask, _ = _build_idw_strip_mesh(dh_val=0.020)
    sigma_z = 0.010

    r0 = analytical_jacobian_and_rectification(pts, tris, sigma_z=sigma_z, boundary_nodes=bnd_mask)
    assert r0.sigma_v_corr_m3 == pytest.approx(r0.sigma_v_lin_m3, rel=1e-12)
    assert r0.ci95_corr_m3 == pytest.approx(r0.ci95_m3, rel=1e-12)

    # 指数核空间相关长度 L 递增：净方总标准差与面内局部噪声比严格单调递增，L→∞ 趋近完全相干极限
    corr_lengths = [0.0, 2.0, 8.0, 25.0, 100.0, 1e6]
    corr_results = [
        analytical_jacobian_and_rectification(
            pts, tris, sigma_z=sigma_z, boundary_nodes=bnd_mask, corr_length_m=L
        )
        for L in corr_lengths
    ]
    sigmas_corr = [r.sigma_v_corr_m3 for r in corr_results]
    ratios_loc = [r.mean_local_sigma_ratio for r in corr_results]
    assert all(sigmas_corr[i] < sigmas_corr[i + 1] for i in range(len(sigmas_corr) - 1))
    assert all(ratios_loc[i] < ratios_loc[i + 1] for i in range(len(ratios_loc) - 1))
    for r in corr_results:
        assert r.ci95_corr_m3 == pytest.approx(Z95 * r.sigma_v_corr_m3, rel=1e-12)
    # L = 1e6 m（远大于 100 m 场宽）下趋近完全相干极限：σ_V → σ_z * A_eff，局部比 → 1.0
    assert corr_results[-1].sigma_v_corr_m3 == pytest.approx(sigma_z * r0.effective_area_m2, rel=1e-3)
    assert corr_results[-1].mean_local_sigma_ratio == pytest.approx(1.0, abs=1e-3)

    # 全局基准漂移 datum_sigma_m 校验：纯漂移极限与正交方差叠加恒等式
    datum_sig = 0.006
    r_dat = analytical_jacobian_and_rectification(
        pts, tris, sigma_z=0.0, boundary_nodes=bnd_mask, datum_sigma_m=datum_sig
    )
    assert r_dat.sigma_v_corr_m3 == pytest.approx(datum_sig * r_dat.effective_area_m2, rel=1e-12)
    assert r_dat.mean_local_sigma_ratio == pytest.approx(1.0, rel=1e-12)
    assert r_dat.eta == pytest.approx(0.020 / datum_sig, rel=1e-12)
    assert r_dat.thin_layer_safe is False  # 6 mm > 0.25 * 20 mm = 5 mm

    r_corr = analytical_jacobian_and_rectification(
        pts, tris, sigma_z=0.004, boundary_nodes=bnd_mask, corr_length_m=10.0, datum_sigma_m=0.0
    )
    r_both = analytical_jacobian_and_rectification(
        pts, tris, sigma_z=0.004, boundary_nodes=bnd_mask, corr_length_m=10.0, datum_sigma_m=0.005
    )
    expected_var = r_corr.sigma_v_corr_m3 ** 2 + (0.005 * r_both.effective_area_m2) ** 2
    assert r_both.sigma_v_corr_m3 ** 2 == pytest.approx(expected_var, rel=1e-12)

    # 非法空间相关与基准漂移参数拦截
    for bad_kwargs in (
        {"corr_length_m": -1.0},
        {"corr_length_m": float("nan")},
        {"corr_length_m": True},
        {"datum_sigma_m": -0.01},
        {"datum_sigma_m": float("inf")},
        {"datum_sigma_m": True},
    ):
        with pytest.raises(ValueError):
            analytical_jacobian_and_rectification(pts, tris, sigma_z=0.01, **bad_kwargs)


def test_analytical_high_snr_laplace_mills_continued_fraction():
    # 利用纯全局漂移 σ_loc ≡ σ = 0.002 m，在全场地精确构造 t = h / σ ∈ [7, 25] 高信噪比区，
    # 校验 12 阶 Laplace Mills 连分式严格正值、单调递减且落在经典渐近双侧严格界内
    pts_base, tris, bnd_mask, _ = _build_idw_strip_mesh(dh_val=0.020)
    sigma = 0.002
    t_values = [7.0, 9.0, 12.0, 16.0, 20.0, 25.0]
    excess_vals = []
    for t in t_values:
        pts_t = pts_base.copy()
        pts_t[:, 2] = t * sigma
        r = analytical_jacobian_and_rectification(pts_t, tris, sigma_z=0.0, datum_sigma_m=sigma)
        assert r.rectification_excess_m3 > 0.0
        assert r.fubini_false_fill_m3 == pytest.approx(r.rectification_excess_m3, rel=1e-12)
        phi_t = math.exp(-0.5 * t * t) / math.sqrt(2.0 * math.pi)
        # g(t*σ, σ) / (σ * φ(t)) = 1 - t*M(t) ∈ (1/t² - 3/t⁴, 1/t² - 3/t⁴ + 15/t⁶)
        normalized = r.rectification_excess_m3 / (r.effective_area_m2 * sigma * phi_t)
        lower = 1.0 / (t ** 2) - 3.0 / (t ** 4)
        upper = lower + 15.0 / (t ** 6)
        assert lower < normalized < upper
        excess_vals.append(r.rectification_excess_m3)
    assert all(excess_vals[i] > excess_vals[i + 1] for i in range(len(excess_vals) - 1))

    # IDW 耦合 + 独立点噪声下高信噪比区（σ_z ∈ [1.2, 3.0] mm, h̄ = 20 mm）同样严格为正且随 σ_z 单调递增
    idw_sigmas = [0.0012, 0.0015, 0.0020, 0.0025, 0.0030]
    idw_excess = [
        analytical_jacobian_and_rectification(pts_base, tris, sigma_z=s, boundary_nodes=bnd_mask).rectification_excess_m3
        for s in idw_sigmas
    ]
    assert all(v > 0.0 for v in idw_excess)
    assert all(idw_excess[i] < idw_excess[i + 1] for i in range(len(idw_excess) - 1))
