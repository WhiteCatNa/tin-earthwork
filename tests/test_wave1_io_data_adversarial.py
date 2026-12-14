"""Wave 1 (#104) 工程原子保存/反序列化、编码探测、列识别、导出安全与编辑/最近工程对抗测试。"""
from __future__ import annotations

import json
import math
import warnings
from pathlib import Path

import numpy as np
import pytest
from openpyxl import load_workbook

from core.calculator import SurveyPoint, TINEarthworkCalculator
from utils.boundary_io import read_boundary_points
from utils.data_handler import (
    DataExporter,
    DataImporter,
    DataValidator,
    load_project,
    save_project,
)
from utils.dxf_io import import_boundary_from_dxf
from utils.fileio import read_text_with_encodings
from utils.recent_projects import forget_recent, load_recent, remember_recent
from utils.survey_edit import add_survey_point, offset_survey_data, update_survey_point


def _tri_pts():
    return [
        SurveyPoint("P1", 0.0, 0.0, 12.0),
        SurveyPoint("P2", 10.0, 0.0, 10.0),
        SurveyPoint("P3", 0.0, 10.0, 11.0),
    ]


# ---------------------------------------------------------------------------
# 1. save_project / load_project 全矩阵安全校验与原子落盘
# ---------------------------------------------------------------------------

def test_save_and_load_project_adversarial_matrix(tmp_path: Path):
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    proj = proj_dir / "site.tinproj.json"
    bnd = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    save_project(proj, _tri_pts(), bnd, design_elevation=10.0, project_name="基准工程")
    orig_bytes = proj.read_bytes()

    # save_project 拦截 NaN / Inf / bool / 畸形边界且绝不破坏原文件、不留 .tmp
    bad_saves = [
        dict(points=[SurveyPoint("X", float("nan"), 0.0, 1.0)], boundary=bnd, design_elevation=10.0),
        dict(points=_tri_pts(), boundary=[(0.0, 0.0), (1.0, 0.0)], design_elevation=10.0),
        dict(points=_tri_pts(), boundary=bnd, design_elevation=float("inf")),
        dict(points=_tri_pts(), boundary=bnd, design_elevation=True),
        dict(points=_tri_pts(), boundary=bnd, design_elevation=10.0, holes=[[(1.0, 1.0), (2.0, 2.0)]]),
    ]
    for kwargs in bad_saves:
        with pytest.raises(ValueError):
            save_project(proj, **kwargs)
    assert proj.read_bytes() == orig_bytes
    assert list(proj_dir.iterdir()) == [proj]

    # load_project 拦截空文件、截断 JSON、非 UTF-8、NaN/Inf、任意 {}、缺 points、畸形结构等
    bad_payloads_raw = [
        b"",
        b"{bad",
        b"\xff\xfe\xfd\x80\x81",
        b'{"format":"tin-earthwork-project","format_version":2,"points":[{"id":"A","x":NaN,"y":0,"z":1}]}',
        b'{"format":"tin-earthwork-project","format_version":2,"points":[{"id":"A","x":Infinity,"y":0,"z":1}]}',
        b"{}",
        b'{"a": 1}',
    ]
    for idx, raw in enumerate(bad_payloads_raw):
        p = tmp_path / f"raw_bad_{idx}.tinproj.json"
        p.write_bytes(raw)
        with pytest.raises(ValueError):
            load_project(p)

    bad_dicts = [
        {"format": "tin-earthwork-project", "format_version": 2},  # 缺 points
        {"format": "tin-earthwork-project", "format_version": 2, "points": None},
        {"format": "tin-earthwork-project", "format_version": 2, "points": "not-list"},
        {"format": "tin-earthwork-project", "format_version": "abc", "points": []},
        {"format": "tin-earthwork-project", "format_version": True, "points": []},
        {"format": "tin-earthwork-project", "format_version": 0, "points": []},
        {"format": "tin-earthwork-project", "format_version": 99, "points": []},
        {"format": "tin-earthwork-project", "format_version": 2, "points": [{"id": "A", "x": 0, "y": 0}]},
        {"format": "tin-earthwork-project", "format_version": 2, "points": [{"id": "", "x": 0, "y": 0, "z": 1}]},
        {
            "format": "tin-earthwork-project", "format_version": 2,
            "points": [{"id": "A", "x": 0, "y": 0, "z": 1, "has_design_z": True, "design_z": None}],
        },
        {"format": "tin-earthwork-project", "format_version": 2, "points": [], "boundary": [[0, 0], [1, 0]]},
        {"format": "tin-earthwork-project", "format_version": 2, "points": [], "boundary": ["12", "34", "56"]},
        {"format": "tin-earthwork-project", "format_version": 2, "points": [], "holes": [[[0, 0], [1, 0]]]},
        {"format": "tin-earthwork-project", "format_version": 2, "points": [], "partition": []},
        {"format": "tin-earthwork-project", "format_version": 2, "points": [], "grid_check": "bad"},
        {"format": "tin-earthwork-project", "format_version": 2, "points": [], "contours": 123},
        {"format": "tin-earthwork-project", "format_version": 2, "points": [], "grid_check": {"enabled": True, "spacing": -5}},
        {"format": "tin-earthwork-project", "format_version": 2, "points": [], "soil_factors": {"loose": -1, "compact": 1}},
    ]
    for idx, obj in enumerate(bad_dicts):
        p = tmp_path / f"dict_bad_{idx}.tinproj.json"
        p.write_text(json.dumps(obj), encoding="utf-8")
        with pytest.raises(ValueError):
            load_project(p)


# ---------------------------------------------------------------------------
# 2. fileio 编码探测、DataImporter 列识别/重名列/注释/下划线点号与 1e200 离群点
# ---------------------------------------------------------------------------

def test_encoding_detection_column_mapping_underscore_ids_and_extreme_outliers(tmp_path: Path):
    # 1) UTF-8-SIG / GB18030 / UTF-16-LE BOM / 无 BOM UTF-16-LE
    sample = "点号,X,Y,Z\nA,0,0,10\nB,10,0,11\nC,0,10,12\n"
    for name, raw in (
        ("utf8_bom.csv", sample.encode("utf-8-sig")),
        ("gb18030.csv", sample.encode("gb18030")),
        ("utf16_bom.csv", sample.encode("utf-16")),
        ("utf16_nobom.csv", sample.encode("utf-16-le")),
    ):
        p = tmp_path / name
        p.write_bytes(raw)
        assert "点号" in read_text_with_encodings(p)
        pts, issues, _ = DataImporter.import_file(p)
        assert [pt.id for pt in pts] == ["A", "B", "C"]
        assert not issues["format_errors"]

    # 含 Latin-1 ° 且偶数长度文本绝不被盲试解成 UTF-16 乱码
    latin_p = tmp_path / "latin.txt"
    latin_p.write_bytes("A 10 20 30\n# 45\xb0!\n".encode("latin-1"))
    txt = read_text_with_encodings(latin_p)
    assert "A 10 20 30" in txt

    # 2) 重名表头 + 带单位表头 + 尾随空列 + 分号/#注释 CSV + 下划线点号 "1_1"
    dup_hdr = tmp_path / "dup_hdr.csv"
    dup_hdr.write_text("点号,X,Y,Z,X\n1_1,0,0,10,99\n1_2,10,0,11,99\n1_3,0,10,12,99\n", encoding="utf-8")
    pts_dup, issues_dup, _ = DataImporter.import_file(dup_hdr)
    assert [p.id for p in pts_dup] == ["1_1", "1_2", "1_3"]
    assert [p.x for p in pts_dup] == [0.0, 10.0, 0.0]
    assert not issues_dup["format_errors"]

    unit_hdr = tmp_path / "unit_hdr.csv"
    unit_hdr.write_text(
        "# 测区导出\n点名;X(m);Y（m）;实测高程(m);设计高程（m）;备注;\n"
        "K1;100;200;50.5;50.0;ok;\nK2;110;200;50.6;50.0;ok;\nK3;100;210;50.4;50.0;ok;\n",
        encoding="utf-8",
    )
    pts_u, issues_u, _ = DataImporter.import_file(unit_hdr)
    assert [p.id for p in pts_u] == ["K1", "K2", "K3"]
    assert all(p.has_design_z and p.design_z == 50.0 for p in pts_u)
    assert not issues_u["format_errors"]

    # 3) boundary_io: 下划线点号 "1_1" 不误认 X=11.0；[数字点号, 文本编码, X, Y] 4 列正确识别
    b_under = tmp_path / "b_under.csv"
    b_under.write_text("1_1,0,0\n1_2,10,0\n1_3,10,10\n1_4,0,10\n", encoding="utf-8")
    bres = read_boundary_points(b_under)
    assert bres.points == [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    assert bres.ids == ["1_1", "1_2", "1_3", "1_4"]

    b_code = tmp_path / "b_code.csv"
    b_code.write_text("1,KZ,100,200\n2,KZ,120,200\n3,KZ,120,220\n4,KZ,100,220\n", encoding="utf-8")
    bcode_res = read_boundary_points(b_code)
    assert bcode_res.points == [(100.0, 200.0), (120.0, 200.0), (120.0, 220.0), (100.0, 220.0)]

    # 4) DataValidator.validate_points 注入 x=1e200 极端离群点：无 RuntimeWarning 且命中 coord_outliers
    pts_out = [SurveyPoint(f"N{i}", float(i), float(i), 50.0) for i in range(25)]
    pts_out.append(SurveyPoint("EXTREME", 1e200, 0.0, 50.0))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        issues_ext = DataValidator.validate_points(pts_out)
    assert issues_ext["coord_outliers"]
    rt = [w for w in caught if issubclass(w.category, RuntimeWarning)]
    assert rt == []


# ---------------------------------------------------------------------------
# 3. 导出控制字符/换行安全、失败无残留 .tmp、survey_edit 与 recent_projects
# ---------------------------------------------------------------------------

def test_export_control_chars_survey_edit_and_recent_projects(tmp_path: Path, monkeypatch):
    pts = [
        SurveyPoint("P1\nLINE", 0.0, 0.0, 12.0),
        SurveyPoint("P2\x00CTRL", 10.0, 0.0, 8.0),
        SurveyPoint("P3\x0bBELL", 0.0, 10.0, 10.0),
    ]
    calc = TINEarthworkCalculator(10.0)
    calc.add_points(pts)
    bnd = [(0.0, 0.0), (10.0, 0.0), (0.0, 10.0)]
    calc.set_boundary(bnd)
    res = calc.run_full_calculation()

    exp = DataExporter("项目\x00\x0b\n名称")
    xlsx = tmp_path / "ctrl.xlsx"
    exp.export_summary_excel(res, xlsx, pts)
    wb = load_workbook(xlsx)
    try:
        assert wb.sheetnames
    finally:
        wb.close()

    dxf = tmp_path / "ctrl.dxf"
    exp.export_boundary_dxf(res, dxf, pts)
    assert import_boundary_from_dxf(dxf) == bnd

    # 流式 Excel 导出到不存在目录立即抛 OSError
    with pytest.raises(OSError):
        exp.export_summary_excel(res, tmp_path / "no_such_dir" / "out.xlsx", pts)

    # survey_edit 防呆：np.bool_ / "1_2" / 高差溢出 1e308 - (-1e308)
    base_pts = _tri_pts()
    with pytest.raises(ValueError):
        add_survey_point(base_pts, SurveyPoint("X", np.bool_(True), 0.0, 1.0))
    with pytest.raises(ValueError):
        add_survey_point(base_pts, SurveyPoint("X", "1_2", 0.0, 1.0))
    with pytest.raises(ValueError):
        add_survey_point(
            base_pts,
            SurveyPoint("X", 0.0, 0.0, 1e308, design_z=-1e308, has_design_z=True),
        )
    with pytest.raises(ValueError):
        update_survey_point(base_pts, 0, point_id="P1", x=0.0, y=0.0, z=1e308, design_z=-1e308)
    with pytest.raises(ValueError):
        offset_survey_data(base_pts, "1_0", 0.0, 0.0, boundary=bnd)

    # recent_projects: Path / 相对路径 / 符号链接去重与遗忘一致
    store = tmp_path / "recent.json"
    monkeypatch.setenv("TIN_EARTHWORK_RECENT", str(store))
    target = tmp_path / "demo.tinproj.json"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "demo_link.tinproj.json"
    link.symlink_to(target)

    remember_recent(target)
    remember_recent(link)
    items = load_recent()
    assert len(items) == 1
    forget_recent(target)
    assert load_recent() == []
