#!/usr/bin/env python3
"""
自动化测试脚本：完整跑通数据导入 -> 边界设置 -> 计算 -> 导出全流程。
无需 GUI 交互，直接在命令行运行。
"""
import argparse
import json
import os
import re
import sys
import traceback
import warnings
from pathlib import Path

_ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

import numpy as np
import pandas as pd
from openpyxl import load_workbook

from core.balance import SoilFactors, balance_elevation, best_fit_plane
from core.calculator import COMPARE_DESIGN, TINEarthworkCalculator, SurveyPoint
from core.contours import trace_contours
from core.grid_check import run_grid_check
from core.sections import run_sections
from core.haul import run_haul
from core.layers import run_layers
from core.slope import Platform, run_slope
from core.surface import PlaneDesign
from core.uncertainty import evaluate_uncertainty
from core.survey_plan import plan_survey
from utils.data_handler import DataImporter, DataExporter
from utils.web_report import export_interactive_3d_html


_CJK_FONT_CANDIDATES = (
    "PingFang SC",
    "Hiragino Sans GB",
    "Heiti SC",
    "Songti SC",
    "Microsoft YaHei",
    "SimHei",
    "SimSun",
    "Noto Sans CJK SC",
    "Noto Sans CJK JP",
    "Noto Sans CJK TC",
    "Noto Serif CJK SC",
    "WenQuanYi Micro Hei",
    "WenQuanYi Zen Hei",
    "Droid Sans Fallback",
    "Source Han Sans SC",
    "Source Han Sans CN",
    "AR PL UMing CN",
    "AR PL UKai CN",
)


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _configure_headless_environment() -> None:
    """配置 Linux/Colab 无头运行环境（UTF-8 输出、Agg 后端与中文字体回退）。

    仅在执行端到端流程时调用，避免 GUI 测试导入 generate_test_data 时覆盖 TkAgg 后端。
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    os.environ["MPLBACKEND"] = "Agg"
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.font_manager as fm
    from utils.plotter import setup_chinese_font

    setup_chinese_font(force_refresh=True)
    matplotlib.rcParams["axes.unicode_minus"] = False
    available = {font.name for font in fm.fontManager.ttflist}
    cjk_fonts = [name for name in _CJK_FONT_CANDIDATES if name in available]
    fallback_fonts = list(cjk_fonts)
    for latin in ("Arial Unicode MS", "DejaVu Sans", "Liberation Sans", "Arial"):
        if latin in available and latin not in fallback_fonts:
            fallback_fonts.append(latin)
    if not fallback_fonts:
        fallback_fonts = ["DejaVu Sans"]

    matplotlib.rcParams["font.sans-serif"] = fallback_fonts
    matplotlib.rcParams["font.family"] = fallback_fonts

    if not cjk_fonts:
        warnings.filterwarnings(
            "ignore",
            message=r"Glyph .* missing from font.*",
            category=UserWarning,
        )
        print("    环境提示：当前无头环境未检测到中文字体，已回退至拉丁字体（不影响 PDF/数据校验）。")


def _prepare_output_dir(output_dir) -> Path:
    """规范化并创建测试输出目录，确认路径可写。"""
    path = Path(output_dir).expanduser().resolve()
    if path.exists() and not path.is_dir():
        raise RuntimeError(f"输出路径已存在且不是目录: {path}")
    path.mkdir(parents=True, exist_ok=True)
    _require(path.is_dir(), f"输出目录创建失败: {path}")
    _require(os.access(path, os.W_OK), f"输出目录不可写: {path}")
    return path


def _verify_pdf_file(pdf_path: Path) -> int:
    """严格校验 PDF 计算书文件头、尾标与页数，返回页数。"""
    _require(pdf_path.is_file() and pdf_path.stat().st_size > 0, f"PDF 计算书不存在或为空: {pdf_path}")
    pdf_bytes = pdf_path.read_bytes()
    _require(pdf_bytes.startswith(b"%PDF-"), f"PDF 计算书文件头无效: {pdf_path}")
    _require(b"%%EOF" in pdf_bytes[-1024:], f"PDF 计算书缺少 %%EOF 结束标记: {pdf_path}")
    pages = len(re.findall(rb"/Type\s*/Page(?![A-Za-z])", pdf_bytes))
    _require(pages >= 3, f"PDF 计算书页数异常（仅检测到 {pages} 页）: {pdf_path}")
    return pages


def _verify_html_twin_file(html_path: Path) -> int:
    """严格校验离线三维交互 HTML 数字孪生报告（非空、零外链、含 <canvas 与内嵌三角网）。"""
    _require(html_path.is_file() and html_path.stat().st_size > 0, f"三维交互 HTML 报告不存在或为空: {html_path}")
    html = html_path.read_text(encoding="utf-8")
    _require(html.startswith("<!DOCTYPE html>"), f"三维交互 HTML 文件头无效: {html_path}")
    _require("http://" not in html and "https://" not in html, f"三维交互 HTML 检测到外链依赖: {html_path}")
    _require("<canvas" in html, f"三维交互 HTML 缺少 <canvas 视口元素: {html_path}")
    _require("安徽铁建工程有限公司" in html and "蒋志伟" in html, f"三维交互 HTML 缺少标准单位/作者落款: {html_path}")
    match = re.search(r'<script id="tin-data" type="application/json">(.*?)</script>', html, re.S)
    _require(match is not None, f"三维交互 HTML 缺少内嵌 tin-data JSON 数据块: {html_path}")
    payload = json.loads(match.group(1))
    tri_count = len(payload.get("tris") or [])
    _require(tri_count > 0, f"三维交互 HTML 内嵌三角网为空: {html_path}")
    return tri_count


def generate_test_data(seed=42):
    """生成 1000 条确定性测试数据。"""
    rng = np.random.default_rng(seed)
    points = []
    for i in range(25):
        for j in range(20):
            x = i * 8 + rng.uniform(-1, 1)
            y = j * 7.5 + rng.uniform(-1, 1)
            terrain = 0.5 * np.sin(x / 20) * np.cos(y / 15)
            noise = rng.normal(0, 0.3)
            points.append(SurveyPoint(f"G{len(points) + 1}", round(x, 3), round(y, 3), round(50 + terrain + noise, 3)))

    for _ in range(500):
        x = rng.uniform(0, 200)
        y = rng.uniform(0, 150)
        terrain = 0.5 * np.sin(x / 20) * np.cos(y / 15)
        noise = rng.normal(0, 0.3)
        points.append(SurveyPoint(f"R{len(points) + 1}", round(x, 3), round(y, 3), round(50 + terrain + noise, 3)))
    return points


def save_test_excel(points, filepath):
    """保存为 Excel 文件。"""
    pd.DataFrame([{"点号": p.id, "X坐标": p.x, "Y坐标": p.y, "实测高程": p.z} for p in points]).to_excel(filepath, index=False)
    return filepath


def run_full_pipeline(output_dir="."):
    """运行完整流程并将所有产物写入 output_dir。"""
    _configure_headless_environment()
    output_dir = _prepare_output_dir(output_dir)
    print("=" * 60)
    print("TIN 土方自动算量系统 - 自动化全流程测试")
    print("=" * 60)

    points = generate_test_data()
    excel_path = save_test_excel(points, output_dir / "test_data_1000.xlsx")
    print(f"\n[1/13] 生成测试数据: {excel_path} ({len(points)} 点)")

    imported_points, issues, _ = DataImporter.import_file(excel_path)
    _require(len(imported_points) == len(points), "导入点数与生成点数不一致")
    blocking_issues = {
        name: values for name, values in issues.items()
        if name not in {"coord_outliers", "elevation_outliers"} and values
    }
    _require(not blocking_issues, f"导入数据存在阻断问题: {blocking_issues}")
    if issues["coord_outliers"] or issues["elevation_outliers"]:
        print("    导入质量检查提示：检测到统计离群值，继续使用确定性测试数据。")
    print(f"[2/13] 导入并验证通过: {len(imported_points)} 点")

    boundary = [(0, 0), (200, 0), (200, 150), (0, 150)]
    print(f"[3/13] 设置矩形边界: {len(boundary)} 点")

    design_elevation = 50.0
    calc = TINEarthworkCalculator(design_elevation)
    calc.add_points(imported_points)
    calc.set_boundary(boundary)
    result = calc.run_full_calculation()
    _require(result.triangle_count > 0, "边界内没有可计算三角形")
    _require(abs(result.computed_area - 200 * 150) < 1e-6 or result.warnings, "计算面积与边界面积不符且没有提示")
    print(f"[4/13] 计算通过: {result.triangle_count} 个三角形，计算面积 {result.computed_area:.1f} m²")
    for warning in result.warnings:
        print(f"    提示: {warning}")

    exporter = DataExporter("TIN土方计算项目 - 自动化测试")
    report_path = output_dir / "计算报告_自动化测试.xlsx"
    csv_path = output_dir / "计算明细_自动化测试.csv"
    txt_path = output_dir / "计算报告_自动化测试.txt"
    _require(exporter.export_summary_excel(result, report_path, imported_points), "Excel 报告导出失败")
    _require(exporter.export_triangles_csv(result, csv_path), "CSV 明细导出失败")
    txt_path.write_text(exporter.generate_report_text(result, len(imported_points)), encoding="utf-8")
    _require(report_path.is_file() and report_path.stat().st_size > 0, "Excel 报告为空")
    _require(csv_path.is_file() and csv_path.stat().st_size > 0, "CSV 明细为空")
    _require(txt_path.is_file() and txt_path.stat().st_size > 0, "文本报告为空")
    wb_report = load_workbook(report_path)
    try:
        _require(wb_report.sheetnames == ["土方量汇总表", "计算边界", "三角形计算明细", "异常数据检查"], "Excel 工作表不完整")
    finally:
        wb_report.close()
    _require(not pd.read_csv(csv_path, encoding="utf-8-sig").empty, "CSV 明细没有数据")
    print(f"[5/13] Excel/CSV/文本报告导出通过")

    # 斜面设计面：地形起伏很小时，设计面抬高 0.1 m 的斜面净方量应接近 −面积×(平均高差)
    plane = PlaneDesign(x0=100.0, y0=75.0, h0=50.0, slope_x=0.5, slope_y=-0.3)
    calc.set_design_plane(plane)
    plane_result = calc.run_full_calculation()
    _require(plane_result.total_cut > 0 and plane_result.total_fill > 0, "斜面设计面计算结果异常")
    _require("斜面" in plane_result.design_text, "斜面设计面说明缺失")
    print(f"[6/13] 斜面设计面计算通过: 挖方 {plane_result.total_cut:.1f} m³，填方 {plane_result.total_fill:.1f} m³")

    # 挖空区 + 挖填平衡：考虑可松性系数时，平衡标高下挖方自然方恰好够回填
    calc.set_holes([[(40, 40), (80, 40), (80, 70), (40, 70)]])
    factors = SoilFactors(1.25, 1.05)
    flat = balance_elevation(calc, factors)
    best = best_fit_plane(calc, factors)
    calc.set_design_elevation(flat.elevation)
    balanced = calc.run_full_calculation()
    gap = balanced.total_cut - balanced.total_fill / factors.compact
    _require(abs(gap) < 1.0, f"平衡标高下挖填不平衡，相差 {gap:.3f} m³")
    _require(abs(result.computed_area - balanced.computed_area - 1200) < 1e-6, "挖空区面积未扣除")
    _require(abs(best.cut - best.fill / factors.compact) < 1.0, "最优斜面未挖填平衡")
    calc.set_holes([])
    print(f"[7/13] 挖空区与挖填平衡通过: 平衡标高 {flat.elevation:.4f} m，"
          f"最优斜面坡度 {best.plane.slope_x:+.3f}% / {best.plane.slope_y:+.3f}%")

    # 两期对比：后期在前期基础上整体下挖约 0.5 m，测点位置不同
    after = generate_after_data()
    calc.set_design_elevation(design_elevation)
    calc.set_compare_points(after)
    compare = calc.run_full_calculation()
    _require(compare.is_compare, "两期对比未生效")
    _require(compare.total_cut > compare.total_fill * 10, "两期对比：整体下挖时挖方应远大于填方")
    mean_cut = compare.net_volume / compare.computed_area
    _require(0.3 < mean_cut < 0.7, f"两期对比平均下挖深度 {mean_cut:.3f} m 不在预期范围")
    print(f"[8/13] 两期对比通过: 后期 {len(after)} 点，挖方 {compare.total_cut:.1f} m³，平均下挖 {mean_cut:.3f} m")

    # 等高线、断面法；同一批后期测点作为“设计三角网”时方量应与两期对比完全一致
    compare.contours = trace_contours(calc, 0.5)
    _require(compare.contours.natural and compare.contours.design, "等高线未生成")
    compare.sections = run_sections(calc, compare, 10.0)
    section_relative = abs(compare.sections.net_volume - compare.net_volume) / abs(compare.net_volume)
    _require(section_relative < 0.05, f"断面法与 TIN 法净方量相差 {section_relative:.1%}，超出预期")
    calc.set_compare_points(after, kind=COMPARE_DESIGN)
    design_tin = calc.run_full_calculation()
    _require(design_tin.is_design_tin and abs(design_tin.total_cut - compare.total_cut) < 1e-6,
             "设计三角网与两期对比方量不一致")
    calc.set_compare_points(after)
    calc.run_full_calculation()
    print(f"[9/13] 等高线（{len(compare.contours.natural)} 条）、断面法（{len(compare.sections.sections)} 个断面，"
          f"净方量相差 {section_relative:.2%}）、设计三角网通过")

    # 方格网校核并导出全部格式
    compare.grid_check = run_grid_check(calc, compare, 10.0)
    grid = compare.grid_check
    relative = abs(grid.net_volume - compare.net_volume) / abs(compare.net_volume)
    _require(relative < 0.05, f"方格网与 TIN 法净方量相差 {relative:.1%}，超出预期")
    exporter = DataExporter("TIN土方计算项目 - 两期对比")
    compare_excel = output_dir / "两期对比_方格网校核.xlsx"
    compare_dxf = output_dir / "两期对比_方格网.dxf"
    compare_pdf = output_dir / "两期对比_计算书.pdf"
    _require(exporter.export_summary_excel(compare, compare_excel, imported_points), "两期对比 Excel 导出失败")
    _require(exporter.export_boundary_dxf(compare, compare_dxf), "两期对比 DXF 导出失败")
    _require(
        exporter.export_pdf_report(compare, len(imported_points), imported_points, boundary, compare_pdf),
        "两期对比 PDF 计算书导出失败",
    )
    _require(compare_excel.is_file() and compare_excel.stat().st_size > 0, "两期对比 Excel 文件为空")
    _require(compare_dxf.is_file() and compare_dxf.stat().st_size > 0, "两期对比 DXF 文件为空")
    wb_compare = load_workbook(compare_excel)
    try:
        sheets = wb_compare.sheetnames
    finally:
        wb_compare.close()
    _require(sheets[-4:] == ["方格网校核", "方格网角点", "方格网方格", "断面法"], f"方格网/断面法工作表不完整: {sheets}")
    dxf_text = compare_dxf.read_text(encoding="utf-8")
    _require("GRID_HEIGHT" in dxf_text and "CONTOUR" in dxf_text and "SECTION" in dxf_text, "DXF 缺少方格网、等高线或断面线")
    pdf_pages = _verify_pdf_file(compare_pdf)
    print(f"[10/13] 方格网校核（边长 10 m，{len(grid.cells)} 格，净方量相差 {relative:.2%}）与导出通过"
          f"（PDF {pdf_pages} 页，{compare_pdf.stat().st_size:,} B）")
    # 分层土方、土方调配、场地放坡
    calc.set_compare_points(None)
    calc.set_design_elevation(design_elevation)
    flat_result = calc.run_full_calculation()
    layers = run_layers(calc, "elevation", [49.5, 50.5])
    _require(abs(layers.total_cut - flat_result.total_cut) < 1e-6 * max(1, flat_result.total_cut), "分层挖方之和与总挖方不符")
    haul = run_haul(calc, 50.0)
    _require(abs(sum(z.cut for z in haul.zones) - flat_result.total_cut) < 1e-6 * max(1, flat_result.total_cut),
             "调配区挖方之和与总挖方不符")
    platform = Platform("平台", [(60, 45), (140, 45), (140, 105), (60, 105)], design_elevation, 1.0, 1.5)
    slope = run_slope(imported_points, [platform])
    _require(slope.total_cut >= slope.platform_cut and slope.total_fill >= slope.platform_fill, "放坡方量小于平台方量")
    print(f"[11/13] 分层土方（{len(layers.rows)} 层）、土方调配（{len(haul.zones)} 区，平均运距 {haul.average_distance:.1f} m）、"
          f"场地放坡（挖 {slope.total_cut:.1f} / 填 {slope.total_fill:.1f} m³）通过")
    uncertainty = evaluate_uncertainty(calc, flat_result, sigma_measure=0.02, recommend=10)
    estimate, half = uncertainty.estimate[2], uncertainty.rows()[2][3]
    _require(half > 0 and len(uncertainty.recommendations) == 10, "不确定度评定或补测点推荐未完成")
    significance = uncertainty.significance
    _require(significance is not None and significance.area > 0, "变化显著性未完成")
    plan = plan_survey(uncertainty, len(calc.points), 0.02)
    plan_summary = plan.summary_text()
    _require(bool(plan_summary and plan_summary.strip()), "规划补测摘要为空")
    print(f"[12/13] 不确定度评定：挖填差值 {estimate:.1f} ± {half:.1f} m³（95%），推荐补测 {len(uncertainty.recommendations)} 点；"
          f"{significance.uncertain_ratio:.0%} 面积高差不显著；\n        规划补测：{plan_summary}")
    twin_html = output_dir / "三维数字孪生报告_自动化测试.html"
    export_interactive_3d_html(
        flat_result,
        twin_html,
        title="TIN土方计算项目 - 自动化测试三维交互数字孪生报告",
        points=imported_points,
        boundary=boundary,
    )
    twin_tris = _verify_html_twin_file(twin_html)
    expected_artifacts = (
        excel_path,
        report_path,
        csv_path,
        txt_path,
        compare_excel,
        compare_dxf,
        compare_pdf,
        twin_html,
    )
    for artifact in expected_artifacts:
        _require(artifact.is_file() and artifact.stat().st_size > 0, f"预期产物缺失或为空: {artifact}")
    print(f"[13/13] 全流程通过，共校验 {len(expected_artifacts)} 项产物"
          f"（含离线三维交互 HTML：{twin_tris} 三角面，{twin_html.stat().st_size:,} B，零外链），输出目录: {output_dir}")
    return result


def generate_after_data(seed=7):
    """后期测量：与前期同一地形整体下挖约 0.5 m，测点位置、数量不同。"""
    rng = np.random.default_rng(seed)
    points = []
    for x, y in [(-2, -2), (202, -2), (202, 152), (-2, 152)]:
        points.append(SurveyPoint(f"H{len(points) + 1}", x, y, 49.5 + 0.5 * np.sin(x / 20) * np.cos(y / 15)))
    for _ in range(700):
        x = rng.uniform(0, 200)
        y = rng.uniform(0, 150)
        terrain = 0.5 * np.sin(x / 20) * np.cos(y / 15)
        points.append(SurveyPoint(f"H{len(points) + 1}", round(x, 3), round(y, 3),
                                  round(49.5 + terrain + rng.normal(0, 0.1), 3)))
    return points


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="运行 TIN 土方全流程自动化测试")
    parser.add_argument("--output-dir", default=".", help="测试产物输出目录")
    args = parser.parse_args(argv)
    try:
        run_full_pipeline(args.output_dir)
    except KeyboardInterrupt:
        print("自动化测试被中断。", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"自动化测试失败: {exc}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
