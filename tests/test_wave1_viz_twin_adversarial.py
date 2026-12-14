"""Wave 1 (#99) 可视化与离线 3D 数字孪生深度对抗测试（纯合成确定性数据）。"""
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
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

matplotlib.use("Agg")

from core.calculator import SurveyPoint, TINEarthworkCalculator
from utils.plotter import EarthworkPlotter, create_standalone_figure, setup_chinese_font
from utils.view3d import draw_3d, exaggeration_value, surface_faces
from utils.web_report import export_interactive_3d_html

CGCS_OX = 38_451_350.0
CGCS_OY = 3_504_500.0
_FORBIDDEN_WORDS_RE = re.compile(r"log2|对数|构造|顺直|处理过|修正后|拟合|合成|模拟|工程师")


def _extract_strict_json(html: str) -> dict:
    m = re.search(r'<script id="tin-data" type="application/json">(.*?)</script>', html, re.S)
    assert m is not None, "Embedded JSON script tag missing"

    def _reject_constant(token: str):
        raise ValueError(f"Non-RFC8259 JSON constant encountered: {token}")

    return json.loads(m.group(1), parse_constant=_reject_constant)


def _grid_pts(z_fn, nx=6, ny=6, step_x=20.0, step_y=20.0, ox=0.0, oy=0.0):
    return [
        SurveyPoint(f"P{i}_{j}", ox + i * step_x, oy + j * step_y, float(z_fn(i * step_x, j * step_y)))
        for i in range(nx)
        for j in range(ny)
    ]


# ---------------------------------------------------------------------------
# 1. plotter.py: CGCS2000 刻度格式化、零高差不误标填方、NaN/Inf 过滤与 >5000 面去重描边
# ---------------------------------------------------------------------------

def test_plotter_cgcs2000_ticks_zero_delta_nan_and_large_mesh():
    setup_chinese_font()

    # 1) CGCS2000 8 位大坐标（X∈[38451350,38451470], Y∈[3504500,3504817]）刻度无科学计数法且 0 warnings
    pts_cgcs = _grid_pts(
        lambda lx, ly: 57.50 + 0.0005 * lx - 0.0002 * ly,
        nx=7, ny=7, step_x=20.0, step_y=52.8, ox=CGCS_OX, oy=CGCS_OY,
    )
    calc = TINEarthworkCalculator(57.52)
    calc.add_points(pts_cgcs)
    res = calc.run_full_calculation()

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        plotter = EarthworkPlotter()
        FigureCanvasAgg(plotter.fig)
        plotter.plot_result(res, pts_cgcs)
        plotter.fig.canvas.draw()

        for axis in (plotter.ax.xaxis, plotter.ax.yaxis):
            offset_txt = axis.get_offset_text().get_text()
            assert "e+" not in offset_txt.lower() and "e7" not in offset_txt.lower() and "1e" not in offset_txt.lower()
            if offset_txt:
                assert offset_txt.startswith("+") or offset_txt.startswith("-")
            for lbl in axis.get_ticklabels():
                txt = lbl.get_text()
                assert "e+" not in txt.lower() and "1e" not in txt.lower()

        fig_stand = create_standalone_figure(res, pts_cgcs, res.boundary_points, "CGCS2000 站场")
        buf = io.BytesIO()
        fig_stand.savefig(buf, format="png")
        assert buf.tell() > 0

    bad_warns = [w for w in caught if issubclass(w.category, (RuntimeWarning, UserWarning))]
    assert bad_warns == [], f"Unexpected warnings on CGCS2000 plot: {bad_warns}"

    # 2) 全平场零高差（z == design_z == 57.5）：严禁误标蓝色填方区！
    pts_flat = _grid_pts(lambda x, y: 57.5, nx=5, ny=5, step_x=10.0, step_y=10.0)
    c_flat = TINEarthworkCalculator(57.5)
    c_flat.add_points(pts_flat)
    r_flat = c_flat.run_full_calculation()
    p_flat = EarthworkPlotter()
    FigureCanvasAgg(p_flat.fig)
    p_flat.plot_result(r_flat, pts_flat)
    p_flat.fig.canvas.draw()
    artists = getattr(p_flat, "_result_artists", None) or {}
    if "cut" in artists or "fill" in artists:
        assert artists.get("cut") is None and artists.get("fill") is None

    # 3) 高海拔平场（z=5000）与含 NaN/Inf 测点/边界不抛 ValueError/除零
    pts_bad = [
        SurveyPoint("H1", 0.0, 0.0, 5000.0),
        SurveyPoint("H2", 10.0, 0.0, 5000.0),
        SurveyPoint("H3", 0.0, 10.0, 5000.0),
        SurveyPoint("BAD", float("inf"), float("nan"), 5000.0),
    ]
    p_bad = EarthworkPlotter()
    FigureCanvasAgg(p_bad.fig)
    p_bad.plot_points_only(pts_bad)
    p_bad.fig.canvas.draw()
    if p_bad.colorbar is not None:
        assert p_bad.colorbar.norm.vmax > p_bad.colorbar.norm.vmin

    # 4) > 5000 面大三角网绘制正常且关闭冗余 PolyCollection 描边与抗锯齿
    pts_big = _grid_pts(lambda x, y: 50.0 + 0.02 * x - 0.01 * y, nx=54, ny=54, step_x=2.0, step_y=2.0)
    c_big = TINEarthworkCalculator(50.5)
    c_big.add_points(pts_big)
    r_big = c_big.run_full_calculation()
    assert r_big.triangle_count > 5000
    p_big = EarthworkPlotter()
    FigureCanvasAgg(p_big.fig)
    p_big.plot_result(r_big, pts_big)
    p_big.fig.canvas.draw()
    buf_big = io.BytesIO()
    p_big.fig.savefig(buf_big, format="png")
    assert buf_big.tell() > 0


# ---------------------------------------------------------------------------
# 2. view3d.py: 高海拔平场、共线/CGCS2000、100:1 铁路廊道与非法 exaggeration_value
# ---------------------------------------------------------------------------

def test_view3d_cgcs2000_flat_corridor_and_degenerate_inputs():
    assert exaggeration_value(True) is None
    assert exaggeration_value(False) is None
    assert exaggeration_value("NaN") is None
    assert exaggeration_value("inf") is None

    # 100:1 狭长铁路廊道（2000m × 20m）+ CGCS2000 未平移大坐标
    pts_corr = _grid_pts(
        lambda lx, ly: 5000.0, nx=21, ny=3, step_x=100.0, step_y=10.0, ox=CGCS_OX, oy=CGCS_OY
    )
    calc = TINEarthworkCalculator(5000.0)
    calc.add_points(pts_corr)
    res = calc.run_full_calculation()
    natural, design = surface_faces(calc)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        fig = Figure()
        ax = fig.add_subplot(projection="3d")
        draw_3d(ax, natural, design, res, 2.0, origin=(-120.5, float("nan")))
        buf = io.BytesIO()
        fig.savefig(buf, format="png")
        assert buf.tell() > 0

        # 直接传未平移 CGCS2000 面片（测试 3D 刻度格式化器不冒出 1e7）
        raw_cgcs_faces = [f + np.array([CGCS_OX, CGCS_OY, 0.0]) for f in natural[:10]]
        fig2 = Figure()
        ax2 = fig2.add_subplot(projection="3d")
        draw_3d(ax2, raw_cgcs_faces, [], res, 1.0, show_design=False)
        buf2 = io.BytesIO()
        fig2.savefig(buf2, format="png")
        assert buf2.tell() > 0
        for axis in (ax2.xaxis, ax2.yaxis):
            off = axis.get_offset_text().get_text()
            assert "1e7" not in off.lower() and "e+07" not in off.lower()

        # 共线/单点退化面片不崩溃
        degen = [np.array([[10.0, 20.0, 50.0], [10.0, 20.0, 50.0], [10.0, 20.0, 50.0]])]
        fig3 = Figure()
        ax3 = fig3.add_subplot(projection="3d")
        draw_3d(ax3, degen, [], res, 1.0, show_design=False)
        buf3 = io.BytesIO()
        fig3.savefig(buf3, format="png")
        assert buf3.tell() > 0

    rt_warns = [w for w in caught if issubclass(w.category, RuntimeWarning)]
    assert rt_warns == [], f"Unexpected RuntimeWarning in view3d: {rt_warns}"


# ---------------------------------------------------------------------------
# 3. web_report.py: XSS/占位符二次注入/CSV注入、全链路 NaN 净化、南北廊道与深挖填
# ---------------------------------------------------------------------------

def test_web_report_xss_placeholder_injection_nan_and_ns_corridor(tmp_path: Path):
    evil = '</script><!--__EMBED_JSON__<img onerror=1>'
    csv_inj = '=CMD(),"quoted"\nline2'

    # 1) XSS + 占位符 __EMBED_JSON__ 注入 + 全链路 NaN/Inf + CGCS2000 包围盒保护
    pts_cgcs = [
        {"id": f"P1{evil}", "x": CGCS_OX + 0.0, "y": CGCS_OY + 0.0, "zm": 57.5, "zd": 57.4, "dh": 0.1},
        {"id": f"P2{csv_inj}", "x": CGCS_OX + 50.0, "y": CGCS_OY + 0.0, "zm": 57.6, "zd": 57.4, "dh": 0.2},
        {"id": "P3", "x": CGCS_OX + 0.0, "y": CGCS_OY + 40.0, "zm": 57.5, "zd": 57.4, "dh": 0.1},
        {"id": "BAD_NAN", "x": float("nan"), "y": float("inf"), "zm": float("nan"), "zd": 57.4, "dh": float("inf")},
    ]
    dummy_res = {
        "total_cut": 120.0,
        "total_fill": float("nan"),
        "net_volume": 120.0,
        "computed_area": 1000.0,
        "triangles": [
            {
                "vertices": [
                    [CGCS_OX, CGCS_OY, 0.1],
                    [CGCS_OX + 50.0, CGCS_OY, 0.2],
                    [CGCS_OX, CGCS_OY + 40.0, 0.1],
                ],
                "dh": 0.133,
            },
            {
                "vertices": [[float("nan"), 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
                "dh": float("inf"),
            },
        ],
    }
    out_xss = tmp_path / "xss_nan.html"
    export_interactive_3d_html(
        dummy_res,
        out_xss,
        title=f"站场项目{evil}",
        subtitle=f"副题{evil}",
        points=pts_cgcs,
        boundary=[(CGCS_OX, CGCS_OY), (CGCS_OX + 50.0, CGCS_OY), (CGCS_OX, CGCS_OY + 40.0)],
        holes=[[], None, [(CGCS_OX + 1.0, CGCS_OY + 1.0)]],
        uncertainty={"alpha_norm": np.float64("nan"), "hbar_mm": float("inf"), "curve": [[4.0, float("nan")]]},
        method_comparison=[{"name": f"方法{evil}", "area": float("nan"), "net": 10.0, "dev_pct": 0.0, "dev_str": "基准", "note": csv_inj}],
        stakeout_targets=[{
            "rank": 1, "station": f"K0+{evil}", "n": CGCS_OY, "e": CGCS_OX,
            "zm": 57.5, "dh_mm": float("nan"), "alpha": float("inf"), "curv_mm": 2.0,
            "x_loc": 0.0, "y_loc": 0.0, "note": csv_inj,
        }],
        extra_meta={"bad_num": np.float64("inf"), "tag": evil},
    )
    html = out_xss.read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>")
    assert "http://" not in html and "https://" not in html
    assert "安徽铁建工程有限公司" in html and "集团" not in html
    assert not _FORBIDDEN_WORDS_RE.search(html)
    assert html.count("</script>") == 2
    assert "<img onerror=1>" not in html
    title_m = re.search(r"<title>(.*?)</title>", html, re.S)
    assert title_m is not None and '"summary"' not in title_m.group(1)

    payload = _extract_strict_json(html)
    assert payload["meta"]["span_x"] < 1000.0
    assert payload["meta"]["span_y"] < 1000.0
    assert payload["holes"] == []

    # 2) 南北向 100:1 铁路廊道 + 米级深挖填（±8m）+ 全填场
    pts_ns = _grid_pts(
        lambda lx, ly: 50.0 - 8.0 + 0.008 * ly,
        nx=3, ny=21, step_x=10.0, step_y=100.0, ox=CGCS_OX, oy=CGCS_OY,
    )
    c_ns = TINEarthworkCalculator(50.0)
    c_ns.add_points(pts_ns)
    r_ns = c_ns.run_full_calculation()
    out_ns = tmp_path / "ns_deep.html"
    export_interactive_3d_html(r_ns, out_ns, title="南北向铁路深挖填", points=pts_ns)
    html_ns = out_ns.read_text(encoding="utf-8")
    assert "http://" not in html_ns and "https://" not in html_ns
    assert "安徽铁建工程有限公司" in html_ns and "集团" not in html_ns
    for token in ("xStretch", "sliceAxis", "autoZEx", "Math.max(0.45, 3.6 - py * 0.55)", "touch-action:none"):
        assert token in html_ns
    payload_ns = _extract_strict_json(html_ns)
    assert payload_ns["meta"]["span_y"] > payload_ns["meta"]["span_x"] * 50.0
