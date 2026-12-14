"""Wave 1 全栈对抗回归测试（纯合成确定性数据）：
- CGCS2000 8位大坐标（~3.8e7）跨模块平移不变性（几何/CDT/算量/方格网/等高线/断面/调配/分层/平衡/外轮廓/不确定度）
- 全平场（z == design_z）/全挖/全填/极端长宽比铁路廊道（166:1）与可视化/离线 3D HTML 容错
- 鞍点与顶点精确落于等高值的等高线拓扑稳定性
- UTF-8 BOM/CRLF、os.PathLike、非有限值过滤与损坏工程 JSON 拦截
"""
from __future__ import annotations

import io
import json
import math
import re
import warnings
from pathlib import Path

import matplotlib
import numpy as np
import pytest
from matplotlib.figure import Figure
from scipy.spatial import ConvexHull, Delaunay

matplotlib.use("Agg")

from core.balance import SoilFactors, balance_elevation, best_fit_plane
from core.boundary_check import convex_hull, covered_area
from core.calculator import SurveyPoint, TINEarthworkCalculator
from core.cdt import constrained_delaunay
from core.contours import trace_contours
from core.geometry import (
    clip_by_sign,
    clip_ring_to_triangle,
    clip_segment_to_ring,
    normalize_ring,
    points_in_ring,
    polygon_integral,
    ring_self_intersects,
    signed_area,
    triangles_touching_ring,
    zero_crossing_points,
)
from core.grid_check import run_grid_check
from core.haul import check_balance, run_haul
from core.layers import LAYER_DEPTH, LAYER_ELEVATION, run_layers
from core.outline import outline_from_points
from core.sections import run_sections
from core.surface import PlaneDesign
from core.uncertainty import analytical_jacobian_and_rectification
from utils.data_handler import DataImporter, load_project, save_project
from utils.plotter import EarthworkPlotter, create_standalone_figure, setup_chinese_font
from utils.view3d import draw_3d, surface_faces
from utils.web_report import export_interactive_3d_html

CGCS_OX = 38_451_350.0
CGCS_OY = 3_504_500.0


def _shift_pts(pts, ox=CGCS_OX, oy=CGCS_OY):
    return [(x + ox, y + oy) for x, y in pts]


def _grid_survey(z_func, nx=11, ny=11, step=10.0, ox=0.0, oy=0.0, prefix="P"):
    points = []
    for i in range(nx):
        for j in range(ny):
            lx, ly = i * step, j * step
            points.append(SurveyPoint(f"{prefix}{i}_{j}", ox + lx, oy + ly, float(z_func(lx, ly))))
    return points


def _extract_html_json(html: str) -> dict:
    m = re.search(r'<script id="tin-data" type="application/json">(.*?)</script>', html, re.S)
    assert m is not None, "Embedded JSON script tag missing"
    return json.loads(m.group(1))


# ---------------------------------------------------------------------------
# 1. CGCS2000 8位大坐标平移不变性（~3.8e7，x^2 逼近 float64 尾数上限）
# ---------------------------------------------------------------------------

def test_geometry_cgcs2000_8digit_invariance():
    l_local = [(0.0, 0.0), (40.0, 0.0), (40.0, 10.0), (10.0, 10.0), (10.0, 40.0), (0.0, 40.0)]
    ring_local = normalize_ring(l_local)
    ring_cgcs = normalize_ring(_shift_pts(l_local))

    assert signed_area(ring_cgcs) == pytest.approx(signed_area(ring_local), rel=1e-12, abs=1e-9)
    assert not ring_self_intersects(ring_cgcs)

    bowtie = [(0.0, 0.0), (20.0, 20.0), (20.0, 0.0), (0.0, 20.0)]
    assert ring_self_intersects(_shift_pts(bowtie))

    probes_local = np.array([[5.0, 5.0], [30.0, 5.0], [5.0, 30.0], [30.0, 30.0], [50.0, 50.0]], dtype=float)
    probes_cgcs = probes_local + np.array([CGCS_OX, CGCS_OY])
    assert points_in_ring(probes_cgcs, ring_cgcs).tolist() == [True, True, True, False, False]

    tri_local = [(0.0, 0.0), (40.0, 0.0), (0.0, 40.0)]
    tri_cgcs = _shift_pts(tri_local)
    reg_local = clip_ring_to_triangle(ring_local, tri_local)
    reg_cgcs = clip_ring_to_triangle(ring_cgcs, tri_cgcs)
    assert abs(signed_area(reg_cgcs)) == pytest.approx(abs(signed_area(reg_local)), rel=1e-11, abs=1e-9)

    vals_local = [0.02 * x - 0.01 * y + 0.5 for x, y in reg_local]
    vals_cgcs = [0.02 * (x - CGCS_OX) - 0.01 * (y - CGCS_OY) + 0.5 for x, y in reg_cgcs]
    a_loc, i_loc = polygon_integral(reg_local, vals_local)
    a_cgcs, i_cgcs = polygon_integral(reg_cgcs, vals_cgcs)
    assert a_cgcs == pytest.approx(a_loc, rel=1e-11, abs=1e-9)
    assert i_cgcs == pytest.approx(i_loc, rel=1e-11, abs=1e-9)

    t_mix = [(0.0, 0.0), (10.0, 0.0), (0.0, 10.0)]
    v_mix = [1.0, -1.0, -1.0]
    pos_cgcs, _ = clip_by_sign(_shift_pts(t_mix), v_mix, positive=True)
    zc_cgcs = zero_crossing_points(_shift_pts(t_mix), v_mix)
    assert len(pos_cgcs) == 3
    assert len(zc_cgcs) == 2
    for px, py in zc_cgcs:
        lx, ly = px - CGCS_OX, py - CGCS_OY
        assert (abs(lx - 5.0) < 1e-9 and abs(ly) < 1e-9) or (abs(lx) < 1e-9 and abs(ly - 5.0) < 1e-9)

    pieces = clip_segment_to_ring((CGCS_OX + 5.0, CGCS_OY + 30.0), (CGCS_OX + 30.0, CGCS_OY + 5.0), ring_cgcs)
    expected_len = 2.0 * math.dist((5.0, 30.0), (10.0, 25.0))
    assert len(pieces) == 2
    assert sum(math.dist(a, b) for a, b in pieces) == pytest.approx(expected_len, rel=1e-9)

    slot = normalize_ring(_shift_pts([
        (0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (5.1, 10.0),
        (5.1, 1.0), (4.9, 1.0), (4.9, 10.0), (0.0, 10.0),
    ]))
    tris = np.array([
        _shift_pts([(2.0, 2.0), (8.0, 2.0), (4.0, 8.0)]),
        _shift_pts([(0.5, 0.5), (1.5, 0.5), (1.0, 1.5)]),
    ], dtype=float)
    assert triangles_touching_ring(tris, slot, 1e-9).tolist() == [True, False]


def test_cdt_cgcs2000_8digit_crossing_and_v_ditch():
    # V-ditch along lx = 50 with crossing breaklines shifted to CGCS2000 8-digit coordinates
    ys = np.arange(5.0, 100.0, 10.0)
    xy_local = np.vstack([
        [[50.0, 0.0], [50.0, 100.0], [40.0, 50.0], [60.0, 50.0]],
        np.column_stack([np.full_like(ys, 40.0), ys]),
        np.column_stack([np.full_like(ys, 60.0), ys]),
    ])
    xy_cgcs = xy_local + np.array([CGCS_OX, CGCS_OY])
    result = constrained_delaunay(xy_cgcs, [(0, 1), (2, 3)], tol=1e-6)

    tri_xy = result.points[result.simplices] - np.array([CGCS_OX, CGCS_OY])
    areas = 0.5 * (
        (tri_xy[:, 1, 0] - tri_xy[:, 0, 0]) * (tri_xy[:, 2, 1] - tri_xy[:, 0, 1])
        - (tri_xy[:, 1, 1] - tri_xy[:, 0, 1]) * (tri_xy[:, 2, 0] - tri_xy[:, 0, 0])
    )
    assert (areas > 0.0).all()
    hull_area = ConvexHull(result.points - np.array([CGCS_OX, CGCS_OY])).volume
    assert areas.sum() == pytest.approx(hull_area, rel=1e-9)

    edges = set()
    for a, b, c in result.simplices.tolist():
        edges.update([(min(a, b), max(a, b)), (min(b, c), max(b, c)), (min(c, a), max(c, a))])
    assert result.constrained_edges <= edges
    assert len(result.added) == 1
    np.testing.assert_allclose(result.points[result.added[0].index] - np.array([CGCS_OX, CGCS_OY]), [50.0, 50.0], atol=1e-7)


def test_calculator_and_downstream_cgcs2000_8digit_invariance():
    terrain = lambda lx, ly: 57.5 + 0.02 * lx - 0.01 * ly
    boundary_loc = [(10.0, 10.0), (90.0, 10.0), (90.0, 45.0), (55.0, 45.0), (55.0, 90.0), (10.0, 90.0)]
    hole_loc = [(20.0, 20.0), (35.0, 20.0), (35.0, 35.0), (20.0, 35.0)]

    def _build_run(ox, oy):
        calc = TINEarthworkCalculator(58.0)
        calc.add_points(_grid_survey(terrain, nx=11, ny=11, step=10.0, ox=ox, oy=oy))
        calc.set_boundary(_shift_pts(boundary_loc, ox, oy))
        calc.set_holes([_shift_pts(hole_loc, ox, oy)])
        res = calc.run_full_calculation()
        grid = run_grid_check(calc, res, 10.0)
        contours = trace_contours(calc, 0.5)
        sections = run_sections(calc, res, 10.0, 0.0)
        haul = run_haul(calc, 20.0)
        layers_e = run_layers(calc, LAYER_ELEVATION, [57.8, 58.4])
        layers_d = run_layers(calc, LAYER_DEPTH, [0.3])
        bal = balance_elevation(calc, SoilFactors(1.2, 1.05))
        fit = best_fit_plane(calc)
        return calc, res, grid, contours, sections, haul, layers_e, layers_d, bal, fit

    c0, r0, g0, ct0, s0, h0, le0, ld0, b0, f0 = _build_run(0.0, 0.0)
    c1, r1, g1, ct1, s1, h1, le1, ld1, b1, f1 = _build_run(CGCS_OX, CGCS_OY)

    # Core TIN earthwork invariance
    assert r1.computed_area == pytest.approx(r0.computed_area, rel=1e-9, abs=1e-6)
    assert r1.total_cut == pytest.approx(r0.total_cut, rel=1e-9, abs=1e-6)
    assert r1.total_fill == pytest.approx(r0.total_fill, rel=1e-9, abs=1e-6)
    assert r1.net_volume == pytest.approx(r0.net_volume, rel=1e-9, abs=1e-6)
    assert r1.hole_area == pytest.approx(r0.hole_area, rel=1e-9, abs=1e-6)

    # Grid check invariance & exact match to TIN on planar terrain
    assert g1.computed_area == pytest.approx(g0.computed_area, rel=1e-9, abs=1e-6)
    assert g1.total_cut == pytest.approx(r1.total_cut, rel=1e-9, abs=1e-6)
    assert g1.total_fill == pytest.approx(r1.total_fill, rel=1e-9, abs=1e-6)

    # Contours invariance
    assert sorted({c.level for c in ct1.natural}) == sorted({c.level for c in ct0.natural})

    # Sections invariance
    assert s1.total_cut == pytest.approx(s0.total_cut, rel=1e-9, abs=1e-6)
    assert s1.total_fill == pytest.approx(s0.total_fill, rel=1e-9, abs=1e-6)

    # Haul mass conservation & work invariance
    assert max(check_balance(h1).values()) < 1e-6
    assert h1.work == pytest.approx(h0.work, rel=1e-6, abs=1e-4)
    assert h1.waste == pytest.approx(h0.waste, rel=1e-6, abs=1e-4)
    assert h1.borrow == pytest.approx(h0.borrow, rel=1e-6, abs=1e-4)

    # Layers invariance
    assert [row.cut for row in le1.rows] == pytest.approx([row.cut for row in le0.rows], rel=1e-9, abs=1e-6)
    assert [row.fill for row in ld1.rows] == pytest.approx([row.fill for row in ld0.rows], rel=1e-9, abs=1e-6)

    # Balance & best-fit plane invariance
    assert b1.elevation == pytest.approx(b0.elevation, abs=1e-4)
    assert f1.plane.slope_x == pytest.approx(f0.plane.slope_x, abs=1e-4)
    assert f1.plane.slope_y == pytest.approx(f0.plane.slope_y, abs=1e-4)

    # PlaneDesign & Two-Period Compare at CGCS2000 8-digit coords
    plane_loc = PlaneDesign(50.0, 50.0, 58.1, slope_x=1.0, slope_y=-0.5)
    plane_cgcs = PlaneDesign(CGCS_OX + 50.0, CGCS_OY + 50.0, 58.1, slope_x=1.0, slope_y=-0.5)
    c0.set_design_plane(plane_loc)
    c1.set_design_plane(plane_cgcs)
    rp0, rp1 = c0.run_full_calculation(), c1.run_full_calculation()
    assert rp1.total_cut == pytest.approx(rp0.total_cut, rel=1e-9, abs=1e-6)
    assert rp1.total_fill == pytest.approx(rp0.total_fill, rel=1e-9, abs=1e-6)

    after_fn = lambda lx, ly: 57.3 + 0.01 * lx + 0.005 * ly
    c0.set_compare_points(_grid_survey(after_fn, nx=9, ny=9, step=12.5, ox=0.0, oy=0.0, prefix="Q"))
    c1.set_compare_points(_grid_survey(after_fn, nx=9, ny=9, step=12.5, ox=CGCS_OX, oy=CGCS_OY, prefix="Q"))
    rc0, rc1 = c0.run_full_calculation(), c1.run_full_calculation()
    assert rc1.total_cut == pytest.approx(rc0.total_cut, rel=1e-9, abs=1e-6)
    assert rc1.total_fill == pytest.approx(rc0.total_fill, rel=1e-9, abs=1e-6)

    # Outline & boundary_check coverage at CGCS2000 8-digit coords
    raw_xy_loc = [(p.x, p.y) for p in c0.points if not (p.x > 50 and p.y > 50)]
    raw_xy_cgcs = _shift_pts(raw_xy_loc)
    out_loc = outline_from_points(raw_xy_loc, max_edge=12.0)
    out_cgcs = outline_from_points(raw_xy_cgcs, max_edge=12.0)
    assert abs(signed_area(normalize_ring(out_cgcs))) == pytest.approx(
        abs(signed_area(normalize_ring(out_loc))), rel=1e-9
    )
    hull_cgcs = convex_hull(raw_xy_cgcs)
    assert hull_cgcs is not None
    assert covered_area(_shift_pts(boundary_loc), hull_cgcs) == pytest.approx(
        covered_area(boundary_loc, convex_hull(raw_xy_loc)), rel=1e-9
    )


def test_uncertainty_cgcs2000_8digit_and_degenerate_params():
    gx, gy = np.meshgrid(np.linspace(0.0, 100.0, 11), np.linspace(0.0, 40.0, 5))
    xy_loc = np.column_stack([gx.ravel(), gy.ravel()])
    dh = 0.018 + 0.0002 * (xy_loc[:, 0] - 50.0)
    tris = Delaunay(xy_loc).simplices.astype(np.int64)

    pts_loc = np.column_stack([xy_loc, dh])
    pts_cgcs = np.column_stack([xy_loc + np.array([CGCS_OX, CGCS_OY]), dh])

    r_loc = analytical_jacobian_and_rectification(
        pts_loc, tris, sigma_z=0.012, corr_length_m=15.0, datum_sigma_m=0.003
    )
    r_cgcs = analytical_jacobian_and_rectification(
        pts_cgcs, tris, sigma_z=0.012, corr_length_m=15.0, datum_sigma_m=0.003
    )
    assert r_cgcs.effective_area_m2 == pytest.approx(r_loc.effective_area_m2, rel=1e-9)
    assert r_cgcs.sigma_v_lin_m3 == pytest.approx(r_loc.sigma_v_lin_m3, rel=1e-9)
    assert r_cgcs.sigma_v_corr_m3 == pytest.approx(r_loc.sigma_v_corr_m3, rel=1e-7)
    assert r_cgcs.ci95_corr_m3 == pytest.approx(r_loc.ci95_corr_m3, rel=1e-7)
    assert r_cgcs.fubini_false_fill_m3 == pytest.approx(r_loc.fubini_false_fill_m3, rel=1e-7)
    assert r_cgcs.rectification_excess_m3 == pytest.approx(r_loc.rectification_excess_m3, rel=1e-7)
    assert r_cgcs.eta == pytest.approx(r_loc.eta, rel=1e-7)
    assert r_cgcs.thin_layer_safe == r_loc.thin_layer_safe

    # Degenerate sigma=0, tiny/huge corr_length, and appended zero-area triangle
    r_zero = analytical_jacobian_and_rectification(pts_loc, tris, sigma_z=0.0, corr_length_m=0.0, datum_sigma_m=0.0)
    assert r_zero.sigma_v_lin_m3 == 0.0 and r_zero.sigma_v_corr_m3 == 0.0
    assert r_zero.rectification_excess_m3 == 0.0
    assert math.isfinite(r_zero.fubini_false_fill_m3)

    for cl in (1e-6, 1e9):
        r_ext = analytical_jacobian_and_rectification(pts_loc, tris, sigma_z=0.01, corr_length_m=cl)
        assert math.isfinite(r_ext.sigma_v_corr_m3) and r_ext.sigma_v_corr_m3 > 0.0
        assert math.isfinite(r_ext.fubini_false_fill_m3) and r_ext.fubini_false_fill_m3 >= 0.0

    # Zero-area degenerate triangle (collinear indices [0, 0, 1]) must not produce NaN/Inf
    tris_degen = np.vstack([tris, np.array([[0, 0, 1]], dtype=np.int64)])
    r_deg = analytical_jacobian_and_rectification(pts_loc, tris_degen, sigma_z=0.012, corr_length_m=15.0)
    assert r_deg.effective_area_m2 == pytest.approx(r_loc.effective_area_m2, rel=1e-9)
    assert math.isfinite(r_deg.sigma_v_corr_m3) and math.isfinite(r_deg.fubini_false_fill_m3)


# ---------------------------------------------------------------------------
# 2. 全平场（z == design_z）、全挖/全填、极端长宽比铁路廊道与鞍点等高线
# ---------------------------------------------------------------------------

def test_flat_zero_delta_full_pipeline_no_divzero_or_warnings(tmp_path: Path):
    pts = _grid_survey(lambda x, y: 50.0, nx=5, ny=5, step=5.0)
    boundary = [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0)]
    calc = TINEarthworkCalculator(50.0)
    calc.add_points(pts)
    calc.set_boundary(boundary)
    res = calc.run_full_calculation()

    assert res.computed_area == pytest.approx(400.0, rel=1e-12)
    assert res.total_cut == pytest.approx(0.0, abs=1e-12)
    assert res.total_fill == pytest.approx(0.0, abs=1e-12)
    assert res.net_volume == pytest.approx(0.0, abs=1e-12)

    grid = run_grid_check(calc, res, 5.0)
    assert grid.total_cut == pytest.approx(0.0, abs=1e-12)
    assert grid.total_fill == pytest.approx(0.0, abs=1e-12)

    contours = trace_contours(calc, 0.5)
    assert isinstance(contours.natural, list)

    sections = run_sections(calc, res, 5.0, 0.0)
    assert sections.total_cut == pytest.approx(0.0, abs=1e-12)
    assert sections.total_fill == pytest.approx(0.0, abs=1e-12)

    layers = run_layers(calc, LAYER_DEPTH, [0.5])
    assert layers.total_cut == pytest.approx(0.0, abs=1e-12)
    assert layers.total_fill == pytest.approx(0.0, abs=1e-12)

    bal = balance_elevation(calc)
    assert bal.elevation == pytest.approx(50.0, abs=1e-4)

    setup_chinese_font()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        plotter = EarthworkPlotter()
        plotter.plot_result(res, pts)
        buf = io.BytesIO()
        plotter.fig.savefig(buf, format="png")
        assert buf.tell() > 0

        fig = create_standalone_figure(res, pts, boundary, "全平场零高差验证")
        buf2 = io.BytesIO()
        fig.savefig(buf2, format="png")
        assert buf2.tell() > 0

        natural, design = surface_faces(calc)
        ax3d = Figure().add_subplot(projection="3d")
        draw_3d(ax3d, natural, design, res, 1.0)
        buf3 = io.BytesIO()
        ax3d.figure.savefig(buf3, format="png")
        assert buf3.tell() > 0

    bad_warns = [
        w for w in caught
        if issubclass(w.category, RuntimeWarning) or "Glyph" in str(w.message)
    ]
    assert bad_warns == [], f"Unexpected runtime/glyph warnings on flat terrain: {bad_warns}"

    out_html = tmp_path / "flat_zero.html"
    export_interactive_3d_html(res, out_html, title="全平场验证", points=pts, boundary=boundary, holes=[])
    html = out_html.read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>")
    assert "http://" not in html and "https://" not in html
    assert "安徽铁建工程有限公司" in html
    assert "集团" not in html
    payload = _extract_html_json(html)
    assert payload["summary"]["cut_m3"] == 0.0
    assert payload["summary"]["fill_m3"] == 0.0


@pytest.mark.parametrize("z_ground,expect_cut", [(52.0, True), (48.0, False)], ids=["all_cut", "all_fill"])
def test_all_cut_and_all_fill_haul_and_viz_conservation(tmp_path: Path, z_ground: float, expect_cut: bool):
    pts = _grid_survey(lambda x, y: z_ground, nx=5, ny=5, step=10.0)
    boundary = [(0.0, 0.0), (40.0, 0.0), (40.0, 40.0), (0.0, 40.0)]
    calc = TINEarthworkCalculator(50.0)
    calc.add_points(pts)
    calc.set_boundary(boundary)
    res = calc.run_full_calculation()

    expected_vol = 1600.0 * 2.0
    if expect_cut:
        assert res.total_cut == pytest.approx(expected_vol, rel=1e-9)
        assert res.total_fill == pytest.approx(0.0, abs=1e-9)
    else:
        assert res.total_fill == pytest.approx(expected_vol, rel=1e-9)
        assert res.total_cut == pytest.approx(0.0, abs=1e-9)

    haul = run_haul(calc, 20.0)
    assert max(check_balance(haul).values()) < 1e-6
    if expect_cut:
        assert haul.waste == pytest.approx(expected_vol, rel=1e-6)
        assert haul.borrow == pytest.approx(0.0, abs=1e-6)
    else:
        assert haul.borrow == pytest.approx(expected_vol, rel=1e-6)
        assert haul.waste == pytest.approx(0.0, abs=1e-6)

    plotter = EarthworkPlotter()
    plotter.plot_result(res, pts)
    buf = io.BytesIO()
    plotter.fig.savefig(buf, format="png")
    assert buf.tell() > 0

    out_html = tmp_path / f"twin_{'cut' if expect_cut else 'fill'}.html"
    export_interactive_3d_html(res, out_html, title="单向土方验证", points=pts, boundary=boundary)
    html = out_html.read_text(encoding="utf-8")
    assert "http://" not in html and "https://" not in html
    assert "安徽铁建工程有限公司" in html and "集团" not in html
    payload = _extract_html_json(html)
    assert payload["summary"]["area_m2"] == pytest.approx(1600.0, abs=0.05)


def test_extreme_aspect_ratio_railway_corridor_cgcs2000(tmp_path: Path):
    # 2000m x 12m narrow railway corridor (aspect ratio > 166:1) at CGCS2000 8-digit coordinates
    xs = np.linspace(0.0, 2000.0, 41)
    ys = np.linspace(0.0, 12.0, 4)
    pts = [
        SurveyPoint(f"R{i}_{j}", CGCS_OX + float(x), CGCS_OY + float(y), 57.50 + 0.015 + 0.00001 * float(x))
        for i, x in enumerate(xs)
        for j, y in enumerate(ys)
    ]
    boundary = _shift_pts([(0.0, 0.0), (2000.0, 0.0), (2000.0, 12.0), (0.0, 12.0)])
    calc = TINEarthworkCalculator(57.50)
    calc.add_points(pts)
    calc.set_boundary(boundary)
    res = calc.run_full_calculation()

    expected_area = 2000.0 * 12.0
    expected_cut = expected_area * (0.015 + 0.00001 * 1000.0)
    assert res.computed_area == pytest.approx(expected_area, rel=1e-9)
    assert res.total_cut == pytest.approx(expected_cut, rel=1e-7)
    assert res.total_fill == pytest.approx(0.0, abs=1e-9)

    secs = run_sections(calc, res, spacing=100.0, angle=90.0)
    assert secs.total_cut == pytest.approx(expected_cut, rel=1e-6)

    out_html = tmp_path / "corridor_166x.html"
    export_interactive_3d_html(
        res, out_html, title="铁路狭长廊道 2000m×12m", points=pts, boundary=boundary, holes=[[]]
    )
    html = out_html.read_text(encoding="utf-8")
    assert "http://" not in html and "https://" not in html
    assert "安徽铁建工程有限公司" in html and "集团" not in html
    payload = _extract_html_json(html)
    assert payload["summary"]["area_m2"] == pytest.approx(expected_area, abs=0.1)
    assert payload["holes"] == []
    # Local centering keeps embedded vertices bounded around half-span (~1000m), not 3.8e7
    for tri in payload["tris"][:20]:
        for val in tri:
            assert math.isfinite(val)
        assert abs(tri[0]) <= 1050.0 and abs(tri[1]) <= 20.0


def test_contours_saddle_and_exact_vertex_level_topology():
    # Saddle z = 10 + 0.002 * (x - 50) * (y - 50): vertices along x=50 and y=50 lie EXACTLY on level 10.0
    pts = _grid_survey(lambda x, y: 10.0 + 0.002 * (x - 50.0) * (y - 50.0), nx=11, ny=11, step=10.0)
    calc = TINEarthworkCalculator(10.0)
    calc.add_points(pts)
    calc.run_full_calculation()

    cset = trace_contours(calc, 0.5)
    assert cset.natural
    assert any(abs(c.level - 10.0) < 1e-9 for c in cset.natural)
    for contour in cset.natural:
        assert len(contour.polyline) >= 2
        for px, py in contour.polyline:
            assert math.isfinite(px) and math.isfinite(py)
            assert -1e-6 <= px <= 100.0 + 1e-6 and -1e-6 <= py <= 100.0 + 1e-6
        for a, b in zip(contour.polyline, contour.polyline[1:]):
            assert math.hypot(a[0] - b[0], a[1] - b[1]) > 1e-12


# ---------------------------------------------------------------------------
# 3. I/O 鲁棒性：UTF-8 BOM + CRLF + 非有限值过滤 + PathLike + 损坏 JSON 拦截
# ---------------------------------------------------------------------------

def test_io_utf8_bom_crlf_pathlike_and_corrupt_project_rejection(tmp_path: Path):
    csv_path = tmp_path / "bom_crlf.csv"
    csv_text = (
        "\ufeff点号,X,Y,Z\r\n"
        f"P1,{CGCS_OX + 0.0},{CGCS_OY + 0.0},50.1\r\n"
        f"P2,{CGCS_OX + 10.0},{CGCS_OY + 0.0},50.2\r\n"
        f"P3,{CGCS_OX + 0.0},{CGCS_OY + 10.0},50.3\r\n"
        "BAD_NAN,nan,1.0,50.0\r\n"
        "BAD_INF,1.0,inf,50.0\r\n"
        "BAD_NINF,1.0,2.0,-inf\r\n"
    )
    csv_path.write_bytes(csv_text.encode("utf-8"))
    pts, issues, _ = DataImporter.import_file(csv_path)
    assert [p.id for p in pts] == ["P1", "P2", "P3"]
    assert all(math.isfinite(p.x) and math.isfinite(p.y) and math.isfinite(p.z) for p in pts)
    assert len(issues["format_errors"]) >= 3

    # save_project with pathlib.Path leaves zero stray temp files
    proj_dir = tmp_path / "proj_atomic"
    proj_dir.mkdir()
    proj_path = proj_dir / "site.tinproj.json"
    boundary = _shift_pts([(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)])
    save_project(proj_path, pts, boundary, design_elevation=50.0, project_name="CGCS原子保存校验")
    assert list(proj_dir.iterdir()) == [proj_path]

    loaded = load_project(proj_path)
    assert loaded["project_name"] == "CGCS原子保存校验"
    assert [(p.x, p.y, p.z) for p in loaded["points"]] == [(p.x, p.y, p.z) for p in pts]
    assert loaded["boundary"] == boundary

    # Corrupt JSON / non-dict / wrong format / future version must raise ValueError cleanly
    for idx, content in enumerate([
        "{truncated json",
        "[]",
        '"just a string"',
        json.dumps({"format": "other-app", "points": []}),
        json.dumps({"format": "tin-earthwork-project", "format_version": 999, "points": []}),
    ]):
        bad = tmp_path / f"bad_{idx}.tinproj.json"
        bad.write_text(content, encoding="utf-8")
        with pytest.raises(ValueError):
            load_project(bad)
