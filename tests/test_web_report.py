"""Tests for offline interactive 3D digital twin HTML report export."""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

from core.calculator import SurveyPoint, TINEarthworkCalculator
from utils.web_report import (
    _LUAN_IDW_SENSITIVITY_27,
    _MAX_EMBED_PTS,
    _MAX_EMBED_TRIS,
    export_interactive_3d_html,
    refresh_html_report_template,
)

_FORBIDDEN_WORDS_RE = re.compile(r"log2|对数|构造|顺直|处理过|修正后|拟合|合成|模拟|工程师")
_STANDALONE_ZERO_RE = re.compile(r"(?<![0-9.])0\.00(?![0-9])")


def _extract_embedded_json(html: str) -> dict:
    m = re.search(r'<script id="tin-data" type="application/json">(.*?)</script>', html, re.S)
    assert m is not None, "Embedded JSON script tag missing"
    return json.loads(m.group(1))


def test_export_interactive_3d_html_from_calculator_result(tmp_path: Path):
    rng = np.random.default_rng(42)
    xs = rng.uniform(451350.0, 451420.0, 64)
    ys = rng.uniform(3504500.0, 3504620.0, 64)
    zs = 57.5 + 0.015 * np.sin((xs - 451350.0) * 0.1) - 0.02 * np.cos((ys - 3504500.0) * 0.05)
    pts = [SurveyPoint(id=f"P{i+1}", x=float(x), y=float(y), z=float(z)) for i, (x, y, z) in enumerate(zip(xs, ys, zs))]

    calc = TINEarthworkCalculator(design_elevation=57.5)
    calc.add_points(pts)
    res = calc.run_full_calculation(design_elevation=57.5)

    out_html = tmp_path / "twin_report.html"
    written = export_interactive_3d_html(
        res,
        out_html,
        title="铁路站场 <script>测试</script> & 精平复核",
        points=pts,
        uncertainty={"alpha_norm": 1034.23, "hbar_mm": 18.9, "curve": [[4.0, 0.10], [20.0, 10.48]]},
    )
    assert written == out_html
    html = out_html.read_text(encoding="utf-8")

    # Self-contained offline guarantees: no external CDN scripts or links
    assert html.startswith("<!DOCTYPE html>")
    assert "http://" not in html and "https://" not in html
    assert "安徽铁建工程有限公司" in html
    assert "蒋志伟" in html
    assert "<canvas" in html
    assert not _FORBIDDEN_WORDS_RE.search(html)

    # Interactive features + unified R3 design tokens (dark & light workstation palettes)
    for token in (
        "animateCameraTo",
        "focusStakeout",
        "renderIdwSensitivity",
        "escHtml",
        "btn-reset-cam",
        'e.key === "Escape"',
        "clearHoverTooltip",
        "positionTooltip",
        "pointerleave",
        "pickStakeoutAt",
        "实测高程 Z",
        "设计高差 Δh",
        "--bg:#0F141B",
        "--panel:#1B2330",
        "--accent:#3B82F6",
        "--bg:#F3F6FA",
        "--accent:#1D4ED8",
        "--cut:#DC2626",
        "--fill:#0284C7",
    ):
        assert token in html

    # HTML escaping prevents script breakout
    assert "<script>测试</script>" not in html
    assert "&lt;script&gt;测试&lt;/script&gt;" in html

    payload = _extract_embedded_json(html)
    assert payload["summary"]["triangles"] == res.triangle_count
    assert abs(payload["summary"]["area_m2"] - round(res.computed_area, 2)) < 0.02
    assert len(payload["tris"]) > 0
    assert len(payload["pts"]) == 64
    assert payload["meta"]["embedded_tris"] == len(payload["tris"])
    assert payload["meta"]["embedded_pts"] == 64


def test_export_interactive_3d_html_handles_empty_and_nan(tmp_path: Path):
    out_html = tmp_path / "empty_twin.html"
    dummy = {
        "total_cut": float("nan"),
        "total_fill": float("inf"),
        "net_volume": 0.0,
        "computed_area": 0.0,
        "triangles": [],
    }
    export_interactive_3d_html(
        dummy,
        out_html,
        points=[(float("nan"), 1.0, 2.0)],
        boundary=[(0.0, 0.0), (float("nan"), 1.0), (10.0, 0.0), (10.0, 10.0)],
        holes=[[(1.0, 1.0), (float("inf"), 2.0), (3.0, 1.0)]],
    )
    html = out_html.read_text(encoding="utf-8")
    payload = _extract_embedded_json(html)
    assert payload["summary"]["cut_m3"] == 0.0
    assert payload["summary"]["fill_m3"] == 0.0
    assert payload["tris"] == []
    # Non-finite boundary/hole vertices are filtered out instead of pulled to origin
    assert len(payload["poly"]) == 3
    assert payload["holes"] == []


def test_export_interactive_3d_html_large_cgcs2000_coords_and_holes(tmp_path: Path):
    x0, y0 = 38451350.0, 3504500.0
    boundary = [(x0, y0), (x0 + 120.0, y0), (x0 + 120.0, y0 + 40.0), (x0, y0 + 40.0)]
    hole = [(x0 + 40.0, y0 + 12.0), (x0 + 60.0, y0 + 12.0), (x0 + 60.0, y0 + 28.0), (x0 + 40.0, y0 + 28.0)]
    pts = [
        SurveyPoint(f"C{i}-{j}", x0 + i * 20.0, y0 + j * 10.0, 57.52 + 0.001 * i - 0.002 * j)
        for i in range(7)
        for j in range(5)
    ]

    calc = TINEarthworkCalculator(design_elevation=57.5)
    calc.add_points(pts)
    calc.set_boundary(boundary)
    calc.set_holes([hole])
    res = calc.run_full_calculation(design_elevation=57.5)

    out_html = tmp_path / "cgcs2000_hole.html"
    export_interactive_3d_html(res, out_html, points=pts, boundary=boundary, holes=[hole])
    html = out_html.read_text(encoding="utf-8")
    assert "http://" not in html and "https://" not in html
    assert "DATA.holes" in html

    payload = _extract_embedded_json(html)
    assert abs(payload["meta"]["cx"] - (x0 + 60.0)) < 1.0
    assert abs(payload["meta"]["cy"] - (y0 + 20.0)) < 1.0
    # Local shifted coordinates prevent 7-8 digit jitter
    for tri in payload["tris"]:
        for coord in (tri[0], tri[1], tri[3], tri[4], tri[6], tri[7]):
            assert abs(coord) <= 100.0
    assert len(payload["holes"]) == 1
    assert len(payload["holes"][0]) == 4
    for hx, hy in payload["holes"][0]:
        assert abs(hx) <= 100.0 and abs(hy) <= 100.0


def test_export_interactive_3d_html_xss_escaping_across_all_fields(tmp_path: Path):
    evil = '</script><img src=x onerror="alert(1)"><!--\u2028\u2029'
    dummy = {
        "total_cut": 12.5,
        "total_fill": 1.2,
        "net_volume": 11.3,
        "computed_area": 500.0,
        "triangles": [
            {"vertices": [[0, 0, 0.02], [10, 0, 0.03], [0, 10, 0.01]], "dh": 0.02},
        ],
    }
    out_html = tmp_path / "xss.html"
    export_interactive_3d_html(
        dummy,
        out_html,
        title=f"标题{evil}",
        subtitle=f"副标题{evil}",
        points=[{"id": f"PT{evil}", "x": 1.0, "y": 2.0, "zm": 50.1, "zd": 50.0, "dh": 0.1}],
        method_comparison=[{"name": f"方法{evil}", "area": 500.0, "net": 11.3, "dev_pct": 0.0, "dev_str": "基准", "note": evil}],
        stakeout_targets=[{
            "rank": 1, "station": f"K1+{evil}", "n": 100.0, "e": 200.0,
            "zm": 50.1, "dh_mm": 12.0, "alpha": 55.0, "curv_mm": 5.0,
            "x_loc": 1.0, "y_loc": 2.0, "note": evil,
        }],
        idw_sensitivity={**_LUAN_IDW_SENSITIVITY_27, "conclusion": f"结论{evil}"},
    )
    html = out_html.read_text(encoding="utf-8")
    assert "http://" not in html and "https://" not in html
    assert '<img src=x onerror="alert(1)">' not in html
    assert html.count("<script id=\"tin-data\"") == 1
    assert html.count("</script>") == 2  # JSON script + main script only

    payload = _extract_embedded_json(html)
    assert payload["meta"]["title"] == f"标题{evil}"
    assert payload["pts"][0][7] == f"PT{evil}"
    assert payload["stakeout"][0]["note"] == evil


def test_export_interactive_3d_html_large_mesh_downsampling(tmp_path: Path):
    n_tris = _MAX_EMBED_TRIS * 2 + 500
    n_pts = _MAX_EMBED_PTS * 2 + 400
    raw_tris = [
        {"vertices": [[float(i % 100), float(i // 100), 0.02], [float(i % 100) + 1.0, float(i // 100), 0.02], [float(i % 100), float(i // 100) + 1.0, 0.03]], "dh": 0.023}
        for i in range(n_tris)
    ]
    raw_pts = [(float(i % 80), float(i // 80), 50.02, 50.0, 0.02) for i in range(n_pts)]
    dummy = {
        "total_cut": 1200.5,
        "total_fill": 10.25,
        "net_volume": 1190.25,
        "computed_area": 50000.0,
        "triangle_count": n_tris,
        "triangles": raw_tris,
    }
    out_html = tmp_path / "large_mesh.html"
    export_interactive_3d_html(dummy, out_html, points=raw_pts)
    html = out_html.read_text(encoding="utf-8")
    assert "http://" not in html and "https://" not in html

    payload = _extract_embedded_json(html)
    assert 0 < len(payload["tris"]) <= _MAX_EMBED_TRIS
    assert 0 < len(payload["pts"]) <= _MAX_EMBED_PTS
    # True engineering totals remain intact despite rendering downsampling
    assert payload["summary"]["triangles"] == n_tris
    assert payload["summary"]["point_count"] == n_pts
    assert payload["meta"]["embedded_tris"] == len(payload["tris"])
    assert payload["meta"]["embedded_pts"] == len(payload["pts"])


def test_export_interactive_3d_html_stakeout_flyto_and_idw_27_sensitivity(tmp_path: Path):
    dummy = {
        "total_cut": 289.62,
        "total_fill": 0.05,
        "net_volume": 289.57,
        "computed_area": 15289.32,
        "triangle_count": 1946,
        "mixed_triangle_count": 19,
        "triangles": [
            {"vertices": [[-10.0, -5.0, 0.018], [10.0, -5.0, 0.021], [0.0, 5.0, 0.019]], "dh": 0.0193},
        ],
    }
    stakeout = [
        {
            "rank": i,
            "station": f"K6+{120 + i * 25:.2f}",
            "n": 3504700.0 + i * 10.0,
            "e": 451360.0 + i,
            "zm": 57.52,
            "dh_mm": 12.5 + i,
            "alpha": 80.0 + i * 10.0,
            "curv_mm": 6.5,
            "x_loc": -5.0 + i,
            "y_loc": -2.0 + i * 0.5,
            "note": "道岔加宽过渡区",
        }
        for i in range(1, 9)
    ]
    out_html = tmp_path / "luan_features.html"
    export_interactive_3d_html(
        dummy,
        out_html,
        title="电厂站 II 场精平复核三维数字孪生报告",
        stakeout_targets=stakeout,
        idw_sensitivity=_LUAN_IDW_SENSITIVITY_27,
    )
    html = out_html.read_text(encoding="utf-8")
    assert "http://" not in html and "https://" not in html
    assert not _FORBIDDEN_WORDS_RE.search(html)
    assert not _STANDALONE_ZERO_RE.search(html)
    assert "安徽铁建工程有限公司" in html and "蒋志伟" in html
    for marker in (
        "data-stake-rank",
        "focusStakeout",
        "animateCameraTo",
        "sec-idw-sens",
        "27 组 IDW 边口参数敏感性验证摘要",
        "hud-unfocus-btn",
        "Esc取消聚焦",
    ):
        assert marker in html

    payload = _extract_embedded_json(html)
    assert len(payload["stakeout"]) == 8
    assert payload["idw_sensitivity"]["total_runs"] == 27
    assert len(payload["idw_sensitivity"]["factors"]) == 3


def test_refresh_html_report_template_preserves_payload_and_injects_idw(tmp_path: Path):
    src = tmp_path / "old_luan.html"
    dst = tmp_path / "new_luan.html"
    export_interactive_3d_html(
        {
            "total_cut": 289.62,
            "total_fill": 0.05,
            "net_volume": 289.57,
            "computed_area": 15289.32,
            "triangles": [{"vertices": [[0, 0, 0.02], [5, 0, 0.02], [0, 5, 0.02]], "dh": 0.02}],
        },
        src,
        title="中煤六安电厂铁路专用线电厂站 II 场（K6+048～K6+865）约束 TIN 报告",
    )
    before = _extract_embedded_json(src.read_text(encoding="utf-8"))
    assert before["idw_sensitivity"] == {}

    refresh_html_report_template(src, dst)
    after_html = dst.read_text(encoding="utf-8")
    after = _extract_embedded_json(after_html)
    assert after["summary"] == before["summary"]
    assert after["tris"] == before["tris"]
    assert after["idw_sensitivity"]["total_runs"] == 27
    assert not _FORBIDDEN_WORDS_RE.search(after_html)
    assert not _STANDALONE_ZERO_RE.search(after_html)

    bad = tmp_path / "broken.html"
    bad.write_text("<html><body>no embedded data</body></html>", encoding="utf-8")
    import pytest

    with pytest.raises(ValueError, match="tin-data"):
        refresh_html_report_template(bad)


def test_flagship_luan_digital_twin_html_compliance():
    import pytest

    flagship = Path(__file__).resolve().parents[1] / "docs" / "电厂站II场_约束TIN三维交互数字孪生报告.html"
    if not flagship.is_file():
        pytest.skip("Flagship HTML report not bundled in isolated CI package")
    html = flagship.read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>")
    assert "http://" not in html and "https://" not in html
    assert "<canvas" in html
    assert "安徽铁建工程有限公司" in html and "蒋志伟" in html
    assert not _FORBIDDEN_WORDS_RE.search(html)
    assert not _STANDALONE_ZERO_RE.search(html)
    for token in (
        'e.key === "Escape"',
        "clearHoverTooltip",
        "positionTooltip",
        "pointerleave",
        "--bg:#0F141B",
        "--bg:#F3F6FA",
        "--accent:#1D4ED8",
    ):
        assert token in html
    payload = _extract_embedded_json(html)
    assert payload["summary"]["triangles"] == 1946
    assert len(payload["stakeout"]) == 8
    assert payload["idw_sensitivity"]["total_runs"] == 27
