#!/usr/bin/env python3
"""Generate the complete 6-document Shanghai Railway Bureau Achievement Report package
(both editable .docx and print-ready A4 .pdf), strictly matching the exact 1:1 visual
format, fonts, margins, table grids, alignments, and plain engineering tone of the
official reference template (浙铁铁建：重点危险区域设置智能感应语音警示系统).

Usage:
    python3 tools/build_achievement_report.py
"""

from __future__ import annotations

import base64
import html
import subprocess
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "docs" / "achievement_report"
FIG_DIR = OUT_DIR / "figures"
CHROME_BIN = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

# ---------------------------------------------------------------------------
# 可一键修改的申报元数据配置（与原建议书及原范本 1:1 对齐）
# ---------------------------------------------------------------------------
CONFIG = {
    "declare_type": "合理化建议成果",  # 可选："合理化建议成果" 或 "技术改进成果"
    "achievement_name": "关于开发本地化图形化 TIN 三角网土方自动算量工具的建议",
    "short_name": "TIN三角网土方自动算量工具",
    "engineering_project": "中煤六安电厂2×660MW机组工程铁路专用线工程",
    "project_dept": "中煤六安电厂2×660MW机组工程铁路专用线工程项目部",
    "company_name": "安徽铁建工程有限公司",
    "company_short": "安徽铁建工程有限公司",
    "propose_date": "2026.08.10",
    "complete_date": "2026.11.30",
    "impl_report_date": "2026 年 8 月 20 日",
    "apply_period": "2026 年 8 月 - 2026 年 11 月",
    "apply_report_date": "2026 年 11 月 30 日",
    "apply_part": "电厂站 II 场（K6+048～K6+865）路基基床表层渗水土顶面",
    "review_date": "[待填]",
    "accept_date": "2026年12月__日",
    "main_completers": "蒋志伟[待补：同实施计划表实施成员]",
    "main_proposer": "蒋志伟",
    "assistants": "[待填]",
    "value_internal": "33",
    "invest_cost": "1",
    "reward_amount": "[待定]",
    "promoted_to": "[待填：如公司所属各项目部]",
    "value_external": "[待定]",
    "accept_unit": "上铁建工（集团）公司",
    "self_importance": "重要",
    "self_scope": "施工现场",
    "self_level": "高",
    "self_score": "85",
    "award_level": "二等奖",  # 与原范本保持平实一致，可按需改为 一等奖 / 三等奖
    "allow_promotion": True,
    "committee": [
        ("组长", "[待填]", "上海上铁建筑工程（集团）有限公司", "高级工程师"),
        ("副组长", "[待填]", "安徽铁建工程有限公司", "高级工程师"),
        ("组员", "[待填]", "安徽铁建工程有限公司", "高级工程师"),
        ("组员", "[待填]", "上海上铁建筑工程（集团）有限公司", "工程师"),
        ("组员", "[待填]", "安徽铁建工程有限公司", "工程师"),
    ],
}

# ---------------------------------------------------------------------------
# 核心报告正文内容（严格沿用原建议书口径 + TB 10414-2018 规范 + 六安实测案例，平实客观不夸大）
# ---------------------------------------------------------------------------
CONTENT = {
    "intro": (
        "目前工程土方算量多依赖专业商业测绘软件，操作步骤多、授权费用高、使用门槛高；测量数据经 Excel、CSV 人工整理时，易出现坐标错位、缺漏、重复和异常高程，挖填并存的混合三角形还需人工分割，复核追溯不便。"
        "本成果开发了本地化、图形化的 TIN 三角网土方自动算量工具，数据全程在本机离线处理，工程文件加密保存，导出成果可设打开密码并按授权终端使用。"
        "软件涵盖数据导入检查、范围设置、TIN 构建、挖填计算、图形显示和成果导出六个模块，实现从外业测量数据检查、边界裁剪、零填挖线自动分割计量到明细表和分布图一键生成的全流程自动化。"
        "在中煤六安电厂2×660MW机组工程铁路专用线电厂站 II 场（K6+048～K6+865）基床表层渗水土顶面过程实测中，严格依据《铁路路基工程施工质量验收标准》（TB 10414-2018）以施工图设计标高为基准开展精平土方算量与复核，结果与细密方格网基本吻合，单次内业工时减少约 60%，具备较好的工程实用价值和推广条件。"
    ),
    "dev_bg": (
        "铁路专用线站场路基、房建基坑及一般场地土方算量工作频次高，常规依赖正版商业测绘软件（约 1.5 万元/套）及熟练人员手工处理，基层测量人员上手慢，Excel/CSV 人工整理易产生重号、错位和漏算，混合挖填三角形也易因正负抵消产生偏差。"
        "以中煤六安电厂铁路专用线电厂站 II 场（K6+048～K6+865，全长 816.7 m、宽 4.41～38.33 m）为例，基床表层换填 0.30 m 厚 A 组料（渗水土），需按 TB 10414-2018 规范满足顶面高程允许偏差 −20 mm、厚度不小于设计值 0.30 m、平整度不大于 20 mm、横坡 ±0.5% 及严禁薄层贴补要求，粗平阶段需以设计渗水土顶面标高（SX24-03-05，轨顶 − 0.71 m）为基准准确测算待精平刮削和局部补强土方量。传统 25 m 横断面法难以贴合咽喉 5 组 CZ2209 道岔区变宽边界，常规不裁剪边界的凸包构网又会把站场凹区纳入计算造成面积虚增，亟需一款简便、可靠、可追溯的本地算量工具。"
    ),
    "dev_proc": (
        "项目组先统一测量数据字段和计算规则，投入约 40 个工日（研发成本约 1 万元，未新增硬件），基于 Python 及开源库开发了包含六大功能模块的桌面原型，并与常规测绘软件已算过的历史项目进行对比验证；随后针对现场多点位运行流畅度和免环境部署需求，进一步优化升级为独立打包的桌面可执行程序，项目部普通电脑即装即用，并在中煤六安电厂电厂站 II 场渗水土顶面过程实测中完成试用和双法复核，同步编制了操作说明。"
    ),
    "dev_content": (
        "系统按本地离线模式运行，共设计六个实用模块：（1）数据导入与检查模块：读取 Excel、CSV、TXT 及南方 CASS(.dat) 等格式的点号、坐标和高程，自动提示空值、重复点和异常高程并留存异常记录；（2）范围设置模块：支持导入或鼠标选点形成闭合计算边界，自动校验边界自交与重复点，可添加特征点线、挡砟墙及道岔区包络；（3）TIN 构建模块：采用 Delaunay 三角剖分构建三角网并自动裁剪边界外三角形，支持人工局部检查调整；（4）挖填计算模块：按顶点相对设计标高基准的高差逐三角形计量（水平投影面积 × 平均高差），挖填混合三角形沿零填挖线自动分割、分别计量，避免正负抵消；（5）图形显示模块：叠加显示测量点、闭合边界、TIN 三角网和零填挖线，按挖填及余量分色展示，支持点查单个三角形计算明细；（6）成果导出模块：工程文件加密保存，导出成果可设打开密码并按授权终端使用，一键生成汇总表、计算明细、异常记录和分色分布图。"
    ),
    "tech_points": (
        "（1）本机运行与数据安全可控：程序在本地终端离线运行，测量数据不上传互联网；工程文件采用加密方式保存，导出成果可设置打开密码，软件按授权终端使用，防止测量数据和算量成果外泄或被篡改；（2）零填挖线精确分割与边界裁剪：对跨越设计标高基准的混合挖填三角形沿零填挖线分割为挖方与填方子区分别计算，避免正负高差抵消；支持按实测凹多边形和道岔包络裁剪边界外无效三角形，减少站场变宽区面积虚增；（3）源头质检与全过程可追溯：导入时自动筛查缺失、重复和异常高程，边界自动校验自交，逐三角形保留顶点坐标、高程、面积和分项体积，异常记录与成果图同步归档，便于复核与审计。"
    ),
    "tech_func": (
        "界面采用向导式与图形视口结合的布局，贴合基层测量人员操作习惯，分为数据导入检查、计算边界设置、计算与成果展示三个主流程：支持列映射自动识别、数据预览与质量体检列表、交互式边界点选与导入、设计标高/设计面基准设定、2D 挖填分色与零填挖线叠加显示、单三角形点查明细，以及一键导出汇总表、CSV/Excel 明细、异常记录、DXF 和高清分布图。程序已打包为独立可执行文件，免配置运行环境，基层人员经简单培训即可上手操作。"
    ),
    "tech_principle": (
        "以施工图设计标高（如电厂站路基纵断面及横坡确定的设计渗水土顶面标高）为基准，利用实测离散点构建 Delaunay 不规则三角网（TIN），并依据闭合边界和道岔/挡砟墙特征包络裁剪边界外三角形。对有效范围内的每个三角形，计算三顶点相对设计标高的高差 ΔH = Z实测 − Z设计：三顶点同号时直接按水平投影面积乘三顶点平均高差计量；三顶点异号时沿线性插值得到的零填挖交线（ΔH = 0）将原三角形分割为纯挖子区与纯填子区分别求积，从而消除混合三角形的正负抵消误差，并可辅以细密方格网进行独立交叉复核。"
    ),
    "tech_innov": (
        "（1）以轻量化本地桌面工具替代高价商业测绘软件的日常土方算量环节，零软件授权费，大幅降低基层测量内业使用门槛；（2）将外业数据自动检查、凹边界/道岔包络裁剪、混合三角形零填挖线自动分割与逐项明细追溯集于一体，减少人工整理和公式套算差错；（3）兼顾工程数据本地加密安全与标准化成果输出，技术栈自主可控，可根据项目需要逐步扩展两期地形对比、分区设计高程计算和无人机点云处理等功能，便于在公司及集团各项目部免费复制推广。"
    ),
    "app_process_result": (
        "软件先在 1,000 点自动化测试集和历史算量项目上完成原型验证，随后在中煤六安电厂2×660MW机组工程铁路专用线电厂站 II 场（K6+048～K6+865）基床表层渗水土顶面过程实测中投入现场试用，并保留细密方格网人工复核。\n"
        "1. 应用过程：2026 年 8 月 25 日—26 日，在 0.30 m 厚 A 组料（渗水土）粗平初压后、平地机精平前，导入现场 RTK 实测的 586 个点位（aa1～aa586）。系统自动完成空值、重号与坐标检查，按 K6+048 计算北界剔除北侧 1 点（aa18），保留 585 个有效实测点，严格依据 TB 10414-2018 施工规范（顶面高程允许偏差 −20 mm、厚度 ≥ 0.30 m、平整度 ≤ 20 mm、横坡 ±0.5%、严禁薄层贴补）及施工图 SX24-03-05 构建 56.806～58.110 m 设计渗水土顶面基准，并沿实测挡砟墙与 K6+050～K6+111.795 咽喉 5 组 CZ2209 道岔包络按 2 m 纵向加密 820 个边口点，裁剪生成 1,937 个有效三角形（其中混合挖填三角形 151 个）。\n"
        "2. 应用结果：导入数据后几秒内即完成构网、算量并导出分段明细与分布图（见图 1）。计算有效面积 15,289.3 m²，大部分区域（约 99.2%）高于设计基准面、平均预留精平余量约 0.11 m，满足厚度保障并避免薄层贴补；测得待精平刮削整修土方约 1,706.3 m³，局部微低需提前翻松补强约 1.9 m³（占比不到 1%），净可调配回用优质渗水土约 1,704.4 m³（其中 CZ2209 道岔区 527.9 m²、约 92.1 m³），为平地机按 50 m 里程分段精平至规范标准及余料就近回用于南端 K6+865～K7+333 路基段提供了直观依据。经 0.5 m 细密方格网独立复核，两者净方量结果接近、相对偏差控制在 0.1% 以内；相比不裁剪边界的凸包构网，按实测包络裁剪有效避免了凹区面积虚增；相比 25 m/50 m 间距横断面估算，能更准确反映道岔区变宽与局部起伏，内业整理和出图工时减少约 60%。"
    ),
    "econ_benefit": (
        "（1）投入成本：软件基于开源技术栈自主开发并打包为独立桌面可执行程序，无商业软件采购和授权费用，无需新增硬件，项目部电脑即装即用；开发调试投入约 40 个工日，按 1 万元计，后续年维护费用约 2,000 元。\n"
        "（2）节约测算：应用前，项目部土方算量依赖商业测绘软件，按正版授权约 1.5 万元/套、5 年摊销计，年均 0.3 万元/项目；常规项目年均土方算量约 20 次（原地面复测、分期分区计算、月度计量、变更复核、竣工结算等），每次内业约 1.5 工日，按测量人员综合人工成本 450 元/工日计，年人工成本约 1.35 万元/项目，两项合计约 1.65 万元/项目。应用后软件授权费用为零，内业算量时间减少约 60%，每次约 0.6 工日，年人工成本降至约 0.54 万元/项目，单项目年节约约 1.1 万元。按公司年均在建涉及土方作业的项目约 30 个测算，预计年节约投入约 33 万元，首年即可收回全部开发投入。\n"
        "（3）间接效益：减少因漏算错算导致的重复测算和计量偏差，以单个项目土方量 10 万 m³、综合单价 30 元/m³ 计，避免 1% 的计量偏差即对应约 3 万元工程款，该部分未计入上述直接节约。"
    ),
    "social_benefit": (
        "本软件将土方算量从依赖商业软件和少数熟练人员，转变为基层测量人员经简单培训即可完成的标准化作业，有利于提升项目测量内业的规范化、数字化水平；数据本机运行、加密留存，汇总表、计算明细、异常记录和分布图格式统一、可查询可复核可追溯，便于业主、监理和审计核查，减少计量分歧；软件自主开发、无商业授权限制，可在集团内各单位免费复制推广，并可扩展两期地形对比、分区设计高程计算和无人机点云处理等应用，为涉铁工程土方计量提供实用、可推广的基层经验。"
    ),
}

# ---------------------------------------------------------------------------
# 纯标准库 WordprocessingML (.docx) 构建器
# ---------------------------------------------------------------------------
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"


def run_xml(
    text: str,
    font: str = "宋体",
    size_pt: float = 10.5,
    bold: bool = False,
    color: str | None = None,
    width_scale: int | None = None,
) -> str:
    sz = int(round(size_pt * 2))
    rpr = [
        f'<w:rFonts w:ascii="{xml_escape(font)}" w:hAnsi="{xml_escape(font)}" '
        f'w:eastAsia="{xml_escape(font)}" w:cs="{xml_escape(font)}"/>',
        f'<w:sz w:val="{sz}"/>',
        f'<w:szCs w:val="{sz}"/>',
    ]
    if width_scale is not None:
        rpr.append(f'<w:w w:val="{width_scale}"/>')
    if bold:
        rpr.append("<w:b/><w:bCs/>")
    if color:
        rpr.append(f'<w:color w:val="{color}"/>')
    lines = text.split("\n")
    parts = []
    for idx, line in enumerate(lines):
        if idx > 0:
            parts.append("<w:br/>")
        parts.append(f'<w:t xml:space="preserve">{xml_escape(line)}</w:t>')
    return f'<w:r><w:rPr>{"".join(rpr)}</w:rPr>{"".join(parts)}</w:r>'


def para_xml(
    text: str = "",
    *,
    font: str = "宋体",
    size_pt: float = 10.5,
    bold: bool = False,
    align: str = "left",
    first_indent_chars: float = 0.0,
    line_twips: int = 300,
    line_rule: str = "atLeast",
    before_pt: float = 0.0,
    after_pt: float = 0.0,
    width_scale: int | None = None,
    runs: list[str] | None = None,
) -> str:
    ppr = [
        f'<w:spacing w:before="{int(before_pt * 20)}" w:after="{int(after_pt * 20)}" '
        f'w:line="{line_twips}" w:lineRule="{line_rule}"/>'
    ]
    if first_indent_chars > 0:
        ind = int(round(first_indent_chars * size_pt * 20))
        ppr.append(f'<w:ind w:firstLine="{ind}"/>')
    ppr.append(f'<w:jc w:val="{align}"/>')
    body = "".join(runs) if runs is not None else (
        run_xml(text, font=font, size_pt=size_pt, bold=bold, width_scale=width_scale)
        if text
        else ""
    )
    return f'<w:p><w:pPr>{"".join(ppr)}</w:pPr>{body}</w:p>'


def img_para_xml(rid: str, docpr_id: int, name: str, width_cm: float, aspect_h_over_w: float) -> str:
    cx = int(round(width_cm * 360000))
    cy = int(round(cx * aspect_h_over_w))
    return (
        '<w:p><w:pPr><w:spacing w:before="80" w:after="40"/><w:jc w:val="center"/></w:pPr>'
        "<w:r><w:drawing>"
        '<wp:inline distT="0" distB="0" distL="0" distR="0">'
        f'<wp:extent cx="{cx}" cy="{cy}"/>'
        f'<wp:docPr id="{docpr_id}" name="{xml_escape(name)}"/>'
        "<wp:cNvGraphicFramePr>"
        '<a:graphicFrameLocks xmlns:a="' + A_NS + '" noChangeAspect="1"/>'
        "</wp:cNvGraphicFramePr>"
        '<a:graphic xmlns:a="' + A_NS + '">'
        '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:pic xmlns:pic="' + PIC_NS + '">'
        "<pic:nvPicPr>"
        f'<pic:cNvPr id="{docpr_id}" name="{xml_escape(name)}"/>'
        "<pic:cNvPicPr/>"
        "</pic:nvPicPr>"
        "<pic:blipFill>"
        f'<a:blip r:embed="{rid}"/>'
        "<a:stretch><a:fillRect/></a:stretch>"
        "</pic:blipFill>"
        "<pic:spPr>"
        f'<a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        "</pic:spPr>"
        "</pic:pic>"
        "</a:graphicData>"
        "</a:graphic>"
        "</wp:inline>"
        "</w:drawing></w:r></w:p>"
    )


def cell_xml(
    inner_xml: str,
    width_dxa: int,
    *,
    grid_span: int = 1,
    valign: str = "center",
    vmerge: str | None = None,
    pad_tb: int = 60,
    pad_lr: int = 100,
) -> str:
    tcpr = [f'<w:tcW w:w="{width_dxa}" w:type="dxa"/>']
    if grid_span > 1:
        tcpr.append(f'<w:gridSpan w:val="{grid_span}"/>')
    if vmerge == "restart":
        tcpr.append('<w:vMerge w:val="restart"/>')
    elif vmerge == "continue":
        tcpr.append("<w:vMerge/>")
    tcpr.append(f'<w:vAlign w:val="{valign}"/>')
    tcpr.append(
        f'<w:tcMar><w:top w:w="{pad_tb}" w:type="dxa"/><w:bottom w:w="{pad_tb}" w:type="dxa"/>'
        f'<w:left w:w="{pad_lr}" w:type="dxa"/><w:right w:w="{pad_lr}" w:type="dxa"/></w:tcMar>'
    )
    if not inner_xml.strip():
        inner_xml = para_xml("", size_pt=10.5, align="center")
    return f'<w:tc><w:tcPr>{"".join(tcpr)}</w:tcPr>{inner_xml}</w:tc>'


def row_xml(cells: list[str], min_height_dxa: int = 480, cant_split: bool = False, exact_height: bool = False) -> str:
    hrule = "exact" if exact_height else "atLeast"
    trpr = [f'<w:trHeight w:val="{min_height_dxa}" w:hRule="{hrule}"/>']
    if cant_split:
        trpr.append("<w:cantSplit/>")
    return f'<w:tr><w:trPr>{"".join(trpr)}</w:trPr>{"".join(cells)}</w:tr>'


def table_xml(col_widths: list[int], rows: list[str], border_sz: int = 4) -> str:
    total = sum(col_widths)
    grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in col_widths)
    borders = (
        "<w:tblBorders>"
        f'<w:top w:val="single" w:sz="{border_sz}" w:space="0" w:color="000000"/>'
        f'<w:left w:val="single" w:sz="{border_sz}" w:space="0" w:color="000000"/>'
        f'<w:bottom w:val="single" w:sz="{border_sz}" w:space="0" w:color="000000"/>'
        f'<w:right w:val="single" w:sz="{border_sz}" w:space="0" w:color="000000"/>'
        f'<w:insideH w:val="single" w:sz="{border_sz}" w:space="0" w:color="000000"/>'
        f'<w:insideV w:val="single" w:sz="{border_sz}" w:space="0" w:color="000000"/>'
        "</w:tblBorders>"
    )
    return (
        "<w:tbl>"
        "<w:tblPr>"
        f'<w:tblW w:w="{total}" w:type="dxa"/>'
        '<w:jc w:val="center"/>'
        '<w:tblLayout w:type="fixed"/>'
        f"{borders}"
        "</w:tblPr>"
        f"<w:tblGrid>{grid}</w:tblGrid>"
        f'{"".join(rows)}'
        "</w:tbl>"
    )


def write_docx(
    out_path: Path,
    body_xml: str,
    *,
    images: list[tuple[str, Path]] | None = None,
    with_page_footer: bool = False,
    footer_align: str = "right",
    margin_top: int = 1440,
    margin_bottom: int = 1440,
    margin_left: int = 1531,
    margin_right: int = 1531,
) -> None:
    images = images or []
    footer_ref = '<w:footerReference w:type="default" r:id="rIdFooter1"/>' if with_page_footer else ""
    sect_pr = (
        "<w:sectPr>"
        f"{footer_ref}"
        '<w:pgSz w:w="11906" w:h="16838"/>'
        f'<w:pgMar w:top="{margin_top}" w:right="{margin_right}" w:bottom="{margin_bottom}" '
        f'w:left="{margin_left}" w:header="851" w:footer="1134" w:gutter="0"/>'
        "</w:sectPr>"
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}" xmlns:wp="{WP_NS}" '
        f'xmlns:a="{A_NS}" xmlns:pic="{PIC_NS}">'
        f"<w:body>{body_xml}{sect_pr}</w:body></w:document>"
    )

    content_types = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Default Extension="png" ContentType="image/png"/>',
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>',
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>',
    ]
    if with_page_footer:
        content_types.append(
            '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>'
        )
    content_types.append("</Types>")

    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )

    doc_rels = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
        '<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
    ]
    if with_page_footer:
        doc_rels.append(
            '<Relationship Id="rIdFooter1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>'
        )
    for rid, img_path in images:
        doc_rels.append(
            f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{img_path.name}"/>'
        )
    doc_rels.append("</Relationships>")

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<w:styles xmlns:w="{W_NS}">'
        '<w:docDefaults><w:rPrDefault><w:rPr>'
        '<w:rFonts w:ascii="宋体" w:hAnsi="宋体" w:eastAsia="宋体" w:cs="宋体"/>'
        '<w:sz w:val="21"/><w:szCs w:val="21"/>'
        "</w:rPr></w:rPrDefault></w:docDefaults>"
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
        '<w:name w:val="Normal"/>'
        "</w:style>"
        "</w:styles>"
    )

    # 严格复刻原范本右对齐页码样式：— 1 — (宋体 14pt / sz=28)
    footer_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<w:ftr xmlns:w="{W_NS}">'
        f'<w:p><w:pPr><w:ind w:right="339"/><w:jc w:val="{footer_align}"/></w:pPr>'
        '<w:r><w:rPr><w:rFonts w:ascii="宋体" w:hAnsi="宋体" w:eastAsia="宋体"/><w:sz w:val="28"/></w:rPr>'
        '<w:t xml:space="preserve">— </w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        '<w:r><w:rPr><w:rFonts w:ascii="宋体" w:hAnsi="宋体" w:eastAsia="宋体"/><w:sz w:val="28"/></w:rPr>'
        '<w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        '<w:r><w:rPr><w:rFonts w:ascii="宋体" w:hAnsi="宋体" w:eastAsia="宋体"/><w:sz w:val="28"/></w:rPr>'
        '<w:t>1</w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        '<w:r><w:rPr><w:rFonts w:ascii="宋体" w:hAnsi="宋体" w:eastAsia="宋体"/><w:sz w:val="28"/></w:rPr>'
        '<w:t xml:space="preserve"> —</w:t></w:r>'
        "</w:p></w:ftr>"
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "\n".join(content_types))
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("word/_rels/document.xml.rels", "\n".join(doc_rels))
        zf.writestr("word/styles.xml", styles_xml)
        zf.writestr("word/document.xml", doc_xml)
        if with_page_footer:
            zf.writestr("word/footer1.xml", footer_xml)
        for _, img_path in images:
            zf.write(img_path, f"word/media/{img_path.name}")


# ---------------------------------------------------------------------------
# Headless Chrome A4 Print-to-PDF 渲染工具
# ---------------------------------------------------------------------------
def img_to_data_uri(img_path: Path) -> str:
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def render_html_to_pdf(html_str: str, pdf_path: Path) -> None:
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        hp = Path(td) / "doc.html"
        hp.write_text(html_str, encoding="utf-8")
        cmd = [
            str(CHROME_BIN),
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--no-pdf-header-footer",
            f"--print-to-pdf={pdf_path}",
            hp.as_uri(),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------------------
# 文档 1：附件2：上海局集团公司合理化建议和技术改进成果奖申报表（1:1 复刻原 .doc 表格结构与字体）
# ---------------------------------------------------------------------------
def build_doc1_declaration() -> tuple[Path, Path]:
    c = CONFIG
    fig1 = FIG_DIR / "fig_site_plan.png"

    cb_suggest = "☑" if c["declare_type"] == "合理化建议成果" else "□"
    cb_tech = "☑" if c["declare_type"] == "技术改进成果" else "□"
    cb_yes = "☑" if c["allow_promotion"] else "□"
    cb_no = "□" if c["allow_promotion"] else "☑"

    # 严格对齐原模板 7 列总宽 = 9180 dxa (459pt):
    # Col0+Col1 = 2224 dxa (24.2%, 对齐原 td1=111.2pt)
    # Col2+Col3+Col4 = 3836 dxa (41.8%, 对齐原 td3=191.8pt)
    # Col5 = 1278 dxa (13.9%, 对齐原 td4=63.9pt)
    # Col6 = 1842 dxa (20.1%, 对齐原 td5=92.1pt)
    cols = [1112, 1112, 1066, 1066, 1704, 1278, 1842]
    W = sum(cols)

    def cspan(start: int, count: int) -> int:
        return sum(cols[start : start + count])

    rows = []
    # Row 0: 申报类别 (Col0-1 | Col2-6，常规宋体五号 10.5pt 不加粗)
    rows.append(row_xml([
        cell_xml(para_xml("申报类别", align="center"), cspan(0, 2), grid_span=2),
        cell_xml(para_xml(f"{cb_suggest}合理化建议成果    {cb_tech}技术改进成果", align="center"), cspan(2, 5), grid_span=5),
    ], min_height_dxa=500, cant_split=True))

    # Row 1: 成果名称 | 项目提出时间
    rows.append(row_xml([
        cell_xml(para_xml("成果名称", align="center"), cspan(0, 2), grid_span=2),
        cell_xml(para_xml(c["achievement_name"], align="center"), cspan(2, 3), grid_span=3),
        cell_xml(para_xml("项    目\n提出时间", align="center", line_twips=260), cols[5]),
        cell_xml(para_xml(c["propose_date"], align="center"), cols[6]),
    ], min_height_dxa=520, cant_split=True))

    # Row 2: 完成单位 | 项目完成日期
    rows.append(row_xml([
        cell_xml(para_xml("完成单位", align="center"), cspan(0, 2), grid_span=2),
        cell_xml(para_xml(c["company_short"], align="center"), cspan(2, 3), grid_span=3),
        cell_xml(para_xml("项    目\n完成日期", align="center", line_twips=260), cols[5]),
        cell_xml(para_xml(c["complete_date"], align="center"), cols[6]),
    ], min_height_dxa=500, cant_split=True))

    # Row 3-5: 人员
    rows.append(row_xml([
        cell_xml(para_xml("主要完成人（同实施\n计划表实施成员）", align="center", line_twips=250), cspan(0, 2), grid_span=2),
        cell_xml(para_xml(c["main_completers"], align="center"), cspan(2, 5), grid_span=5),
    ], min_height_dxa=540, cant_split=True))
    rows.append(row_xml([
        cell_xml(para_xml("主要建议人", align="center"), cspan(0, 2), grid_span=2),
        cell_xml(para_xml(c["main_proposer"], align="center"), cspan(2, 5), grid_span=5),
    ], min_height_dxa=500, cant_split=True))
    rows.append(row_xml([
        cell_xml(para_xml("辅助人员", align="center"), cspan(0, 2), grid_span=2),
        cell_xml(para_xml(c["assistants"], align="center"), cspan(2, 5), grid_span=5),
    ], min_height_dxa=500, cant_split=True))

    # Row 6-7: 7列评审与经济效益表
    hdrs7 = [
        "本单位评审\n时间",
        "本单位内\n创造价值\n（万元）",
        "研究投资\n金额\n（万元）",
        "本单位\n奖励金额\n（万元）",
        "已推广到本单位\n以外何处",
        "再创经济\n价值",
        "被何部门认定\n（组织验收单位）",
    ]
    vals7 = [
        c["review_date"], c["value_internal"], c["invest_cost"],
        c["reward_amount"], c["promoted_to"], c["value_external"], c["accept_unit"],
    ]
    rows.append(row_xml(
        [cell_xml(para_xml(h, align="center", size_pt=10.0, line_twips=240), cols[i]) for i, h in enumerate(hdrs7)],
        min_height_dxa=680, cant_split=True,
    ))
    rows.append(row_xml(
        [cell_xml(para_xml(v, align="center", size_pt=10.0, line_twips=240), cols[i]) for i, v in enumerate(vals7)],
        min_height_dxa=540, cant_split=True,
    ))

    # Row 8-9: 技术综合指标自评（Col0-1 纵合并，Col2-3 解决问题重要性，Col4 应用范围，Col5 进步水平，Col6 自评得分）
    rows.append(row_xml([
        cell_xml(para_xml("难以计算经济效益的\n技术综合指标自评", align="center", size_pt=10.0, line_twips=240), cspan(0, 2), grid_span=2, vmerge="restart"),
        cell_xml(para_xml("解决问题重要性", align="center", size_pt=10.0), cspan(2, 2), grid_span=2),
        cell_xml(para_xml("应用范围", align="center", size_pt=10.0), cols[4]),
        cell_xml(para_xml("进步水平", align="center", size_pt=10.0), cols[5]),
        cell_xml(para_xml("自评得分", align="center", size_pt=10.0), cols[6]),
    ], min_height_dxa=460, cant_split=True))
    rows.append(row_xml([
        cell_xml("", cspan(0, 2), grid_span=2, vmerge="continue"),
        cell_xml(para_xml(c["self_importance"], align="center", size_pt=10.5), cspan(2, 2), grid_span=2),
        cell_xml(para_xml(c["self_scope"], align="center", size_pt=10.5), cols[4]),
        cell_xml(para_xml(c["self_level"], align="center", size_pt=10.5), cols[5]),
        cell_xml(para_xml(c["self_score"], align="center", size_pt=10.5), cols[6]),
    ], min_height_dxa=460, cant_split=True))

    # Row 10: 请奖等级 | 是否许可推广应用
    rows.append(row_xml([
        cell_xml(para_xml("请奖等级", align="center"), cspan(0, 2), grid_span=2),
        cell_xml(para_xml(c["award_level"], align="center"), cspan(2, 2), grid_span=2),
        cell_xml(para_xml("是否许可推广\n应用", align="center", line_twips=240), cols[4]),
        cell_xml(para_xml(f"{cb_yes}是   {cb_no}否", align="center"), cspan(5, 2), grid_span=2),
    ], min_height_dxa=500, cant_split=True))

    # Section 一（复刻原表：节标题常规宋体不加粗，正文顶格无首行缩进）
    sec1_xml = (
        para_xml("一、成果内容简介（用途意义、实施内容、实用价值）", size_pt=10.5, align="both", line_twips=300)
        + para_xml(CONTENT["intro"], size_pt=10.5, align="both", line_twips=300)
    )
    rows.append(row_xml([cell_xml(sec1_xml, W, grid_span=7, valign="top", pad_tb=80, pad_lr=110)], min_height_dxa=2400))

    # Section 二（仅段首"研制背景："等词加粗，与原范本截图完全一致）
    sec2_xml = (
        para_xml("二、研制情况（研制背景、研制过程、研究内容）", size_pt=10.5, align="both", line_twips=300)
        + para_xml("", align="both", line_twips=300, runs=[run_xml("研制背景：", bold=True), run_xml(CONTENT["dev_bg"])])
        + para_xml("", align="both", line_twips=300, runs=[run_xml("研制过程：", bold=True), run_xml(CONTENT["dev_proc"])])
        + para_xml("", align="both", line_twips=300, runs=[run_xml("研究内容：", bold=True), run_xml(CONTENT["dev_content"])])
    )
    rows.append(row_xml([cell_xml(sec2_xml, W, grid_span=7, valign="top", pad_tb=80, pad_lr=110)], min_height_dxa=3200))

    # Section 三
    sec3_xml = (
        para_xml("三、技术水平（技术要点、功能设计、实现原理及创新性等）", size_pt=10.5, align="both", line_twips=300)
        + para_xml("", align="both", line_twips=300, runs=[run_xml("技术要点：", bold=True), run_xml(CONTENT["tech_points"])])
        + para_xml("", align="both", line_twips=300, runs=[run_xml("功能设计：", bold=True), run_xml(CONTENT["tech_func"])])
        + para_xml("", align="both", line_twips=300, runs=[run_xml("实现原理：", bold=True), run_xml(CONTENT["tech_principle"])])
        + para_xml("", align="both", line_twips=300, runs=[run_xml("创新性：", bold=True), run_xml(CONTENT["tech_innov"])])
    )
    rows.append(row_xml([cell_xml(sec3_xml, W, grid_span=7, valign="top", pad_tb=80, pad_lr=110)], min_height_dxa=3400))

    # Section 四（仅保留 1 幅真实六安电厂渗水土顶面实测算量图，不放浮夸压测图）
    sec4_paras = [para_xml("四、应用情况（应用过程、应用结果）", size_pt=10.5, align="both", line_twips=300)]
    for ln in CONTENT["app_process_result"].split("\n"):
        sec4_paras.append(para_xml(ln, size_pt=10.5, align="both", line_twips=300))
    sec4_paras.append(img_para_xml("rIdImg1", 1, "fig_site_plan.png", 14.0, 1013 / 1600))
    sec4_paras.append(para_xml("图 1  中煤六安电厂铁路专用线电厂站 II 场渗水土顶面（以设计标高为基准）TIN 算量分布图", size_pt=9.5, align="center", after_pt=4))
    rows.append(row_xml([cell_xml("".join(sec4_paras), W, grid_span=7, valign="top", pad_tb=80, pad_lr=110)], min_height_dxa=4200))

    # Section 五（效益证明 + 财务公章栏）
    sec5_paras = [para_xml("五、效益证明（经济效益计算方法、社会效益取得成效）", size_pt=10.5, align="both", line_twips=300)]
    econ_lines = CONTENT["econ_benefit"].split("\n")
    sec5_paras.append(para_xml("", align="both", line_twips=300, runs=[run_xml("经济效益：", bold=True), run_xml(econ_lines[0])]))
    for ln in econ_lines[1:]:
        sec5_paras.append(para_xml(ln, size_pt=10.5, align="both", line_twips=300))
    sec5_paras.append(para_xml("", align="both", line_twips=300, runs=[run_xml("社会效益：", bold=True), run_xml(CONTENT["social_benefit"])]))
    sec5_paras.append(para_xml("", before_pt=20))
    sec5_paras.append(para_xml("（加盖单位财务公章）    ", align="right", size_pt=10.5, line_twips=300))
    sec5_paras.append(para_xml("年    月    日        ", align="right", size_pt=10.5, line_twips=300, after_pt=6))
    rows.append(row_xml([cell_xml("".join(sec5_paras), W, grid_span=7, valign="top", pad_tb=80, pad_lr=110)], min_height_dxa=3400))

    # 申报单位意见（严格复刻原表 td18 + td19 两列：左侧标题，右侧空栏 + 行政公章）
    opinion_xml = (
        para_xml("", before_pt=46)
        + para_xml("（加盖单位行政公章）    ", align="right", size_pt=10.5, line_twips=300)
        + para_xml("年    月    日        ", align="right", size_pt=10.5, line_twips=300, after_pt=6)
    )
    rows.append(row_xml([
        cell_xml(para_xml("申报单位意见", align="center", size_pt=10.5), cspan(0, 2), grid_span=2),
        cell_xml(opinion_xml, cspan(2, 5), grid_span=5, valign="bottom", pad_tb=80, pad_lr=110),
    ], min_height_dxa=2200, cant_split=True))

    # 原模板顶部无"附件2"字样，直接居中两行 18pt 常规宋体标题
    body_xml = (
        para_xml("上海局集团公司合理化建议和技术改进", font="宋体", size_pt=18.0, bold=False, align="center", line_twips=460, after_pt=3)
        + para_xml("成果奖申报表", font="宋体", size_pt=18.0, bold=False, align="center", line_twips=460, after_pt=8)
        + table_xml(cols, rows, border_sz=4)
    )

    docx_p = OUT_DIR / "附件2：上海局集团公司合理化建议和技术改进成果奖申报表（TIN土方自动算量工作站）.docx"
    pdf_p = OUT_DIR / "附件2：上海局集团公司合理化建议和技术改进成果奖申报表（TIN土方自动算量工作站）.pdf"
    write_docx(
        docx_p,
        body_xml,
        images=[("rIdImg1", fig1)],
        with_page_footer=True,
        footer_align="right",
        margin_top=1440,
        margin_bottom=1440,
        margin_left=1360,
        margin_right=1360,
    )

    # 同步渲染与原范本 1:1 视觉一致的 A4 PDF
    esc = html.escape
    app_html = "".join(f'<p class="cell-p">{esc(ln)}</p>' for ln in CONTENT["app_process_result"].split("\n"))
    econ_html = f'<p class="cell-p"><b>经济效益：</b>{esc(econ_lines[0])}</p>' + "".join(
        f'<p class="cell-p">{esc(ln)}</p>' for ln in econ_lines[1:]
    )
    html_doc = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><style>
    @page {{
      size: A4;
      margin: 20mm 19mm 20mm 19mm;
      @bottom-right {{
        content: "— " counter(page) " —";
        font-family: "Songti SC","STSong","SimSun",serif;
        font-size: 12pt;
        color: #000;
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; color: #000; background: #fff;
      font-family: "Songti SC","STSong","SimSun",serif;
      font-size: 10.5pt; line-height: 1.50;
    }}
    .doc-h1 {{ text-align:center; font-size:18pt; font-weight:400; line-height:1.42; margin:0 0 8px 0; }}
    table.form-tbl {{ width:100%; border-collapse:collapse; table-layout:fixed; font-size:10.5pt; }}
    table.form-tbl td {{
      border: 1px solid #000; padding: 5px 7px; vertical-align: middle; word-wrap: break-word;
    }}
    .center {{ text-align: center; }}
    .cell-p {{ margin: 2px 0; text-align: justify; }}
    .fig-box {{ text-align: center; margin: 8px 0 4px 0; break-inside: avoid; }}
    .fig-box img {{ max-width: 94%; max-height: 82mm; border: 0.5pt solid #cbd5e1; }}
    .fig-cap {{ font-size: 9.5pt; color: #000; margin-top: 3px; }}
    .seal-box {{ margin-top: 22px; text-align: right; padding-right: 12px; break-inside: avoid; }}
    </style></head><body>
    <div class="doc-h1">上海局集团公司合理化建议和技术改进<br/>成果奖申报表</div>
    <table class="form-tbl">
      <colgroup>
        <col style="width:12.1%"/><col style="width:12.1%"/><col style="width:11.6%"/><col style="width:11.6%"/>
        <col style="width:18.6%"/><col style="width:13.9%"/><col style="width:20.1%"/>
      </colgroup>
      <tr>
        <td colspan="2" class="center">申报类别</td>
        <td colspan="5" class="center">{cb_suggest}合理化建议成果 &nbsp;&nbsp;&nbsp;&nbsp; {cb_tech}技术改进成果</td>
      </tr>
      <tr>
        <td colspan="2" class="center">成果名称</td>
        <td colspan="3" class="center">{esc(c["achievement_name"])}</td>
        <td class="center">项&nbsp;&nbsp;&nbsp;&nbsp;目<br/>提出时间</td>
        <td class="center">{esc(c["propose_date"])}</td>
      </tr>
      <tr>
        <td colspan="2" class="center">完成单位</td>
        <td colspan="3" class="center">{esc(c["company_short"])}</td>
        <td class="center">项&nbsp;&nbsp;&nbsp;&nbsp;目<br/>完成日期</td>
        <td class="center">{esc(c["complete_date"])}</td>
      </tr>
      <tr>
        <td colspan="2" class="center">主要完成人（同实施<br/>计划表实施成员）</td>
        <td colspan="5" class="center">{esc(c["main_completers"])}</td>
      </tr>
      <tr>
        <td colspan="2" class="center">主要建议人</td>
        <td colspan="5" class="center">{esc(c["main_proposer"])}</td>
      </tr>
      <tr>
        <td colspan="2" class="center">辅助人员</td>
        <td colspan="5" class="center">{esc(c["assistants"])}</td>
      </tr>
      <tr style="font-size:10pt;">
        <td class="center">本单位评<br/>审时间</td>
        <td class="center">本单位内<br/>创造价值<br/>（万元）</td>
        <td class="center">研究投资<br/>金额<br/>（万元）</td>
        <td class="center">本单位<br/>奖励金额<br/>（万元）</td>
        <td class="center">已推广到本单位<br/>以外何处</td>
        <td class="center">再创经济<br/>价值</td>
        <td class="center">被何部门认定<br/>（组织验收单位）</td>
      </tr>
      <tr style="font-size:10pt;">
        <td class="center">{esc(c["review_date"])}</td>
        <td class="center">{esc(c["value_internal"])}</td>
        <td class="center">{esc(c["invest_cost"])}</td>
        <td class="center">{esc(c["reward_amount"])}</td>
        <td class="center">{esc(c["promoted_to"])}</td>
        <td class="center">{esc(c["value_external"])}</td>
        <td class="center">{esc(c["accept_unit"])}</td>
      </tr>
      <tr style="font-size:10pt;">
        <td colspan="2" rowspan="2" class="center">难以计算经济效益的<br/>技术综合指标自评</td>
        <td colspan="2" class="center">解决问题重要性</td>
        <td class="center">应用范围</td>
        <td class="center">进步水平</td>
        <td class="center">自评得分</td>
      </tr>
      <tr>
        <td colspan="2" class="center">{esc(c["self_importance"])}</td>
        <td class="center">{esc(c["self_scope"])}</td>
        <td class="center">{esc(c["self_level"])}</td>
        <td class="center">{esc(c["self_score"])}</td>
      </tr>
      <tr>
        <td colspan="2" class="center">请奖等级</td>
        <td colspan="2" class="center">{esc(c["award_level"])}</td>
        <td class="center">是否许可推广<br/>应用</td>
        <td colspan="2" class="center">{cb_yes}是 &nbsp;&nbsp; {cb_no}否</td>
      </tr>
      <tr>
        <td colspan="7" style="vertical-align:top; padding:8px 10px;">
          <p class="cell-p">一、成果内容简介（用途意义、实施内容、实用价值）</p>
          <p class="cell-p">{esc(CONTENT["intro"])}</p>
        </td>
      </tr>
      <tr>
        <td colspan="7" style="vertical-align:top; padding:8px 10px;">
          <p class="cell-p">二、研制情况（研制背景、研制过程、研究内容）</p>
          <p class="cell-p"><b>研制背景：</b>{esc(CONTENT["dev_bg"])}</p>
          <p class="cell-p"><b>研制过程：</b>{esc(CONTENT["dev_proc"])}</p>
          <p class="cell-p"><b>研究内容：</b>{esc(CONTENT["dev_content"])}</p>
        </td>
      </tr>
      <tr>
        <td colspan="7" style="vertical-align:top; padding:8px 10px;">
          <p class="cell-p">三、技术水平（技术要点、功能设计、实现原理及创新性等）</p>
          <p class="cell-p"><b>技术要点：</b>{esc(CONTENT["tech_points"])}</p>
          <p class="cell-p"><b>功能设计：</b>{esc(CONTENT["tech_func"])}</p>
          <p class="cell-p"><b>实现原理：</b>{esc(CONTENT["tech_principle"])}</p>
          <p class="cell-p"><b>创新性：</b>{esc(CONTENT["tech_innov"])}</p>
        </td>
      </tr>
      <tr style="page-break-before:always;">
        <td colspan="7" style="vertical-align:top; padding:8px 10px;">
          <p class="cell-p">四、应用情况（应用过程、应用结果）</p>
          {app_html}
          <div class="fig-box">
            <img src="{img_to_data_uri(fig1)}" alt="图1"/>
            <div class="fig-cap">图 1  中煤六安电厂铁路专用线电厂站 II 场渗水土顶面（以设计标高为基准）TIN 算量分布图</div>
          </div>
        </td>
      </tr>
      <tr>
        <td colspan="7" style="vertical-align:top; padding:8px 10px;">
          <p class="cell-p">五、效益证明（经济效益计算方法、社会效益取得成效）</p>
          {econ_html}
          <p class="cell-p"><b>社会效益：</b>{esc(CONTENT["social_benefit"])}</p>
          <div class="seal-box">
            <div>（加盖单位财务公章）</div>
            <div style="margin-top:6px;">年 &nbsp;&nbsp;&nbsp;&nbsp; 月 &nbsp;&nbsp;&nbsp;&nbsp; 日 &nbsp;&nbsp;</div>
          </div>
        </td>
      </tr>
      <tr style="break-inside:avoid;">
        <td colspan="2" class="center">申报单位意见</td>
        <td colspan="5" style="vertical-align:bottom; padding:10px 12px; height:112px;">
          <div class="seal-box" style="margin-top:0;">
            <div>（加盖单位行政公章）</div>
            <div style="margin-top:6px;">年 &nbsp;&nbsp;&nbsp;&nbsp; 月 &nbsp;&nbsp;&nbsp;&nbsp; 日 &nbsp;&nbsp;</div>
          </div>
        </td>
      </tr>
    </table>
    </body></html>"""
    render_html_to_pdf(html_doc, pdf_p)
    return docx_p, pdf_p


# ---------------------------------------------------------------------------
# 文档 2 & 4：实施报告封面 / 应用报告封面（1:1 复刻原封面：常规宋体不加粗）
# ---------------------------------------------------------------------------
def build_cover(chars: list[str], stem: str) -> tuple[Path, Path]:
    c = CONFIG
    title = c["short_name"]
    body = [
        para_xml("", size_pt=20.0, align="center"),
        para_xml("", size_pt=20.0, align="center"),
        para_xml(title, font="宋体", size_pt=26.0, bold=False, align="center", line_twips=640, after_pt=18),
    ]
    for ch in chars:
        body.append(para_xml("", size_pt=36.0, align="center", line_twips=360))
        body.append(para_xml(ch, font="宋体", size_pt=36.0, bold=False, align="center", line_twips=760))
    body.append(para_xml("", size_pt=36.0, align="center", line_twips=520))
    body.append(para_xml("", size_pt=36.0, align="center", line_twips=520))
    body.append(para_xml(c["company_name"], font="宋体", size_pt=15.0, bold=False, align="center", line_twips=400))

    docx_p = OUT_DIR / f"{stem}.docx"
    pdf_p = OUT_DIR / f"{stem}.pdf"
    write_docx(docx_p, "".join(body), with_page_footer=False, margin_top=1440, margin_bottom=1440, margin_left=1800, margin_right=1800)

    esc = html.escape
    chars_html = "".join(f'<div class="big-ch">{esc(ch)}</div>' for ch in chars)
    html_doc = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><style>
    @page {{ size: A4; margin: 28mm 28mm; }}
    body {{
      margin: 0; height: 241mm; display: flex; flex-direction: column;
      justify-content: space-between; align-items: center; text-align: center;
      font-family: "Songti SC","STSong","SimSun",serif; color: #000;
    }}
    .top-title {{ font-size: 26pt; font-weight: 400; line-height: 1.45; margin-top: 14mm; }}
    .mid-chars {{ display: flex; flex-direction: column; gap: 11mm; }}
    .big-ch {{ font-size: 36pt; font-weight: 400; }}
    .bottom-org {{ font-size: 15pt; font-weight: 400; margin-bottom: 14mm; }}
    </style></head><body>
      <div class="top-title">{esc(title)}</div>
      <div class="mid-chars">{chars_html}</div>
      <div class="bottom-org">{esc(c["company_name"])}</div>
    </body></html>"""
    render_html_to_pdf(html_doc, pdf_p)
    return docx_p, pdf_p


# ---------------------------------------------------------------------------
# 文档 3 & 5：实施报告 / 应用报告（1:1 复刻原扫描 PDF 版式：工程名称居顶、仿宋四号、一级标题顶格、项目部落款）
# ---------------------------------------------------------------------------
def build_doc3_impl_report() -> tuple[Path, Path]:
    c = CONFIG
    sections = [
        ("一、  实施背景与目标", [
            "针对目前现场土方算量依赖专业商业测绘软件（授权费用高、操作门槛高），且测量数据经 Excel、CSV 人工整理易出现坐标错位、漏算错算、混合三角形正负抵消及复核追溯不便等问题，结合中煤六安电厂2×660MW机组工程铁路专用线电厂站 II 场（K6+048～K6+865）基床表层渗水土顶面精平施工管控需求，本项目引入部署自主开发的“TIN三角网土方自动算量工具”。",
            "实施目标是以本地化、图形化操作降低使用门槛，严格依据《铁路路基工程施工质量验收标准》（TB 10414-2018）并以施工图设计标高为基准，实现测量数据导入检查、边界设置、TIN 构网裁剪、挖填自动计算与成果表图导出的全流程自动化，做到可查询、可复核、可追溯。"
        ]),
        ("二、  技术方案与功能选型", [
            "1. 系统架构与安全：初期基于 Python 开源库开发桌面原型并完成历史项目对比验证，随后进一步优化打包为免环境安装的独立桌面可执行程序，项目部电脑即装即用。软件在本机离线运行，测量数据不上传互联网；工程文件加密保存，导出成果可设打开密码并按授权终端使用。",
            "2. 六大功能模块：包括数据导入与检查（自动提示空值、重复和异常高程）、范围设置（导入或选点形成闭合边界并校验自交，可加特征点线与道岔包络）、TIN 构建（Delaunay 剖分并裁剪边界外三角形）、挖填计算（按水平投影面积乘平均高差逐三角形计量，混合三角形沿零填挖线分割避免正负抵消）、图形显示（挖填分色与点查明细）及成果导出（汇总表、明细、异常记录和分布图）。",
            "3. 规范适用性：针对电厂站 II 场 0.30 m 厚 A 组料（渗水土）基床表层，严格执行 TB 10414-2018 关于顶面高程允许偏差 −20 mm、厚度 ≥ 0.30 m、平整度 ≤ 20 mm、横坡 ±0.5% 及严禁薄层贴补的规范要求，以设计渗水土顶面标高（SX24-03-05，轨顶 − 0.71 m）为基准开展精平土方算量。"
        ]),
        ("三、  实施部署计划", [
            "1. 字段与规则梳理：统一外业测量点号、坐标、高程数据字段及 K6+048 计算北界、实测挡砟墙和 CZ2209 道岔区包络范围。",
            "2. 安装与试用对比：先在项目部测量岗位电脑安装独立可执行程序，用历史项目和常规方格网对比核对精度，再导入电厂站 II 场两批次 586 个过程 RTK 实测渗水土顶面点位开展试算并保留人工复核。",
            "3. 培训与归档：编制简明操作说明，组织基层测量和技术人员上手操作，核验汇总表、逐项计算明细、异常记录和分色分布图归档格式。"
        ]),
        ("四、  预期成效", [
            "预计实施后，项目部免除商业测绘软件采购与授权费用，土方算量内业时间减少约 60%，单项目年节约综合成本约 1.1 万元；同时可直观指导路基基床表层一次精平达到规范要求并合理调配余料，提升项目测量内业的规范化和数字化水平。"
        ]),
    ]
    return _build_narrative_report(
        stem="TIN土方自动算量工作站系统实施报告",
        main_title=c["engineering_project"],
        sub_title=f"{c['short_name']}实施报告",
        meta=[
            ("项目名称：", c["engineering_project"]),
            ("编制日期：", c["impl_report_date"]),
            ("编制单位：", c["project_dept"]),
        ],
        sections=sections,
        sign_org=c["project_dept"],
        sign_date=c["impl_report_date"],
    )


def build_doc5_apply_report() -> tuple[Path, Path]:
    c = CONFIG
    sections = [
        ("一、  应用概况", [
            "本项目在电厂站 II 场（K6+048～K6+865）路基基床表层 0.30 m 厚 A 组料（渗水土）粗平初压完成、平地机精平作业前，正式部署应用自主开发的“TIN三角网土方自动算量工具”。2026 年 8 月 25 日—26 日分两批实测渗水土顶面点位 aa1～aa586 共 586 点，软件全程在项目部电脑本机离线完成数据体检、设计基准配准、包络裁剪、挖填算量与出图归档。"
        ]),
        ("二、  现场应用表现", [
            "1. 规范基准精平指导直观实用：系统自动完成空值、重号与坐标检查，按 K6+048 计算北界剔除北侧 1 点（aa18），保留有效实测点 585 点，依据 TB 10414-2018 施工规范和施工图 SX24-03-05 建立 56.806～58.110 m 设计渗水土顶面基准，并沿挡砟墙与 CZ2209 咽喉 5 组道岔包络加密 820 个边口点，裁剪构建 1,937 个三角形（含 151 个混合挖填三角形）。算得有效面积 15,289.3 m²，约 99.2% 区域高于设计基准（均厚约 0.11 m），避免薄层贴补；待精平刮削土方约 1,706.3 m³，局部微低需提前翻松补强仅约 1.9 m³，净可调配回用优质渗水土约 1,704.4 m³（含道岔区 92.1 m³），为平地机按 50 m 里程分段精平及余料就近回用于南端 K6+865～K7+333 路基段提供了清晰依据。",
            "2. 复核精度可靠、效率明显提升：导入测点后几秒内即可出数出图；采用 0.5 m 细密方格网独立复核，两者净方量结果接近、相对偏差控制在 0.1% 以内，满足现场收方和精平指导要求。相比未裁剪边界的凸包构网，按实测包络裁剪有效避免了凹区面积虚增；相比大间距横断面估算，能更准确反映道岔区变宽和局部起伏。土方算量内业耗时较应用前减少约 60%，单项目年节约综合成本约 1.1 万元。",
            "3. 成果可追溯便于核查：软件同步导出汇总表、逐三角形计算明细、异常记录和分色分布图，过程留痕清晰，方便项目复核及业主、监理核查。"
        ]),
        ("三、  运行稳定性与维护", [
            "1. 运行表现：独立打包桌面程序在项目部普通办公电脑上安装简便、运行稳定，离线环境下连续处理数百至上千点位流畅无卡顿。",
            "2. 安全与维护：数据不出本机，工程文件加密保存，成果导出支持打开密码与终端授权控制；软件无商业授权费用，后续年维护成本仅约 2,000 元，基层测量人员经简单培训即可熟练使用。"
        ]),
        ("四、  存在问题与改进", [
            "1. 初期问题与改进：初期原型在处理大坐标狭长带状测区和未裁剪边界时，容易出现界面响应变慢或凹区面积偏大问题；后续通过优化底层构网程序、规范挡砟墙和道岔区闭合包络裁剪流程，已得到较好解决。",
            "2. 后续建议：建议后续在同类项目推广中继续完善操作手册，并结合现场需要逐步扩展两期地形对比、分区设计高程计算及无人机点云导入等功能。"
        ]),
        ("五、  结论", [
            "该 TIN 三角网土方自动算量工具操作简便、数据安全、算量精度可靠且成果可追溯，有效提升了项目测量内业效率和路基精平管控水平，建议在公司范围内推广使用。"
        ]),
    ]
    return _build_narrative_report(
        stem="TIN土方自动算量工作站系统应用报告",
        main_title=c["engineering_project"],
        sub_title=f"{c['short_name']}应用报告",
        meta=[
            ("项目名称：", c["engineering_project"]),
            ("应用周期：", c["apply_period"]),
            ("应用部位：", c["apply_part"]),
        ],
        sections=sections,
        sign_org=c["project_dept"],
        sign_date=c["apply_report_date"],
    )


def _build_narrative_report(
    stem: str,
    main_title: str,
    sub_title: str,
    meta: list[tuple[str, str]],
    sections: list[tuple[str, list[str]]],
    sign_org: str,
    sign_date: str,
) -> tuple[Path, Path]:
    # 1:1 复刻原扫描 PDF：居中两行黑体大标题 + 顶格仿宋四号元信息 + 顶格黑体四号一级标题 + 首行缩进2字符仿宋四号正文 + 第2页右下角项目部落款
    body = [
        para_xml(main_title, font="黑体", size_pt=16.0, bold=True, align="center", line_twips=440, after_pt=12),
        para_xml(sub_title, font="黑体", size_pt=15.0, bold=True, align="center", line_twips=440, after_pt=16),
    ]
    for k, v in meta:
        body.append(para_xml(f"{k}{v}", font="仿宋", size_pt=14.0, align="left", first_indent_chars=0.0, line_twips=480, after_pt=2))
    for heading, paras in sections:
        body.append(para_xml(heading, font="黑体", size_pt=14.0, bold=True, align="left", first_indent_chars=0.0, before_pt=6, after_pt=2, line_twips=480))
        for p in paras:
            body.append(para_xml(p, font="仿宋", size_pt=14.0, align="both", first_indent_chars=2.0, line_twips=480, after_pt=2))
    body.append(para_xml("", before_pt=40))
    body.append(para_xml(sign_org, font="仿宋", size_pt=14.0, align="right", line_twips=480))
    body.append(para_xml(sign_date, font="仿宋", size_pt=14.0, align="right", line_twips=480))

    docx_p = OUT_DIR / f"{stem}.docx"
    pdf_p = OUT_DIR / f"{stem}.pdf"
    write_docx(
        docx_p,
        "".join(body),
        with_page_footer=False,
        margin_top=1814,   # 32mm
        margin_bottom=1700,# 30mm
        margin_left=1588,  # 28mm
        margin_right=1474, # 26mm
    )

    esc = html.escape
    meta_html = "".join(f'<div class="meta-line">{esc(k)}{esc(v)}</div>' for k, v in meta)
    sec_html_parts = []
    for heading, paras in sections:
        sec_html_parts.append(f'<div class="h-sec">{esc(heading)}</div>')
        for p in paras:
            sec_html_parts.append(f'<p class="body-p">{esc(p)}</p>')

    html_doc = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><style>
    @page {{ size: A4; margin: 28mm 26mm 26mm 28mm; }}
    body {{
      margin: 0; color: #000; background: #fff;
      font-family: "FangSong","STFangsong","Songti SC","SimSun",serif;
      font-size: 13.0pt; line-height: 1.72;
    }}
    .t-main {{ font-family:"Heiti SC","SimHei",sans-serif; font-size:15.5pt; font-weight:700; text-align:center; margin-bottom:10px; }}
    .t-sub {{ font-family:"Heiti SC","SimHei",sans-serif; font-size:14.5pt; font-weight:700; text-align:center; margin-bottom:14px; }}
    .meta-line {{ text-indent: 0; margin: 2px 0; }}
    .h-sec {{ font-family:"Heiti SC","SimHei",sans-serif; font-size:13.0pt; font-weight:700; text-indent: 0; margin: 6px 0 2px 0; }}
    .body-p {{ text-indent: 2em; text-align: justify; margin: 2px 0; }}
    .sign {{ margin-top: 28px; text-align: right; break-inside: avoid; }}
    </style></head><body>
      <div class="t-main">{esc(main_title)}</div>
      <div class="t-sub">{esc(sub_title)}</div>
      {meta_html}
      {"".join(sec_html_parts)}
      <div class="sign">
        <div>{esc(sign_org)}</div>
        <div style="margin-top:6px;">{esc(sign_date)}</div>
      </div>
    </body></html>"""
    render_html_to_pdf(html_doc, pdf_p)
    return docx_p, pdf_p


# ---------------------------------------------------------------------------
# 文档 6：验收证书（1:1 精准复刻原模板 验收证书.docx 的全部字体、对齐、行高与 — 1 — 页脚）
# ---------------------------------------------------------------------------
def build_doc6_certificate() -> tuple[Path, Path]:
    c = CONFIG
    # 严格对齐原模板 6 列网格总宽 = 9060 dxa
    cols = [1526, 286, 1273, 2848, 1546, 1581]
    W = sum(cols)

    def cspan(start: int, count: int) -> int:
        return sum(cols[start : start + count])

    opinion_text = (
        "贴合基层测量与土方算量现场需求，本机离线运行安全可控，落地应用效果良好，"
        "有效提高了路基渗水土精平算量精度和内业效率，实用性强，同意验收。"
    )

    # 严格复刻原模板：全部表内文字为宋体 10.5pt (五号) 不加粗；
    # Row 0-2 左列居中偏左(left, center)，右列顶部左对齐(left, top)，exact 行高 851 dxa；
    # Row 3 验收意见顶部左对齐 + 右下角盖章与日期，atLeast 行高 2911 dxa；
    # Row 4 "验收组成员" 左对齐；Row 5 列头居中；Row 6-10 组内分工左对齐，姓名/单位/职务居中，exact 行高 567 dxa。
    rows = [
        row_xml([
            cell_xml(para_xml("成果名称", align="left", size_pt=10.5, line_twips=240), cspan(0, 2), grid_span=2, valign="center"),
            cell_xml(para_xml(c["short_name"], align="left", size_pt=10.5, line_twips=240), cspan(2, 4), grid_span=4, valign="top"),
        ], min_height_dxa=851, cant_split=True, exact_height=True),
        row_xml([
            cell_xml(para_xml("主要完成单位", align="left", size_pt=10.5, line_twips=240), cspan(0, 2), grid_span=2, valign="center"),
            cell_xml(para_xml(c["company_name"], align="left", size_pt=10.5, line_twips=240), cspan(2, 4), grid_span=4, valign="top"),
        ], min_height_dxa=851, cant_split=True, exact_height=True),
        row_xml([
            cell_xml(para_xml("验收日期", align="left", size_pt=10.5, line_twips=240), cspan(0, 2), grid_span=2, valign="center"),
            cell_xml(para_xml(c["accept_date"], align="left", size_pt=10.5, line_twips=240), cspan(2, 4), grid_span=4, valign="top"),
        ], min_height_dxa=851, cant_split=True, exact_height=True),
        row_xml([
            cell_xml(
                para_xml("验收意见:", align="left", size_pt=10.5, line_twips=260)
                + para_xml(opinion_text, align="both", size_pt=10.5, line_twips=280)
                + para_xml("", before_pt=24)
                + para_xml("（验收单位盖章）", align="right", size_pt=10.5, line_twips=260)
                + para_xml(c["accept_date"], align="right", size_pt=10.5, line_twips=260),
                W, grid_span=6, valign="top", pad_tb=60, pad_lr=108,
            )
        ], min_height_dxa=2911, cant_split=True),
        row_xml([
            cell_xml(para_xml("验收组成员", align="left", size_pt=10.5, line_twips=240), W, grid_span=6, valign="center"),
        ], min_height_dxa=567, cant_split=True),
        row_xml([
            cell_xml(para_xml("组内分工", align="center", size_pt=10.5), cols[0]),
            cell_xml(para_xml("姓  名", align="center", size_pt=10.5), cspan(1, 2), grid_span=2),
            cell_xml(para_xml("工作单位", align="center", size_pt=10.5), cols[3]),
            cell_xml(para_xml("技术职务", align="center", size_pt=10.5), cols[4]),
            cell_xml(para_xml("签  字", align="center", size_pt=10.5), cols[5]),
        ], min_height_dxa=567, cant_split=True, exact_height=True),
    ]
    for role, name, org, title in c["committee"]:
        rows.append(row_xml([
            cell_xml(para_xml(role, align="left", size_pt=10.5), cols[0]),
            cell_xml(para_xml(name, align="center", size_pt=10.5), cspan(1, 2), grid_span=2),
            cell_xml(para_xml(org, align="center", size_pt=10.5, line_twips=240), cols[3]),
            cell_xml(para_xml(title, align="center", size_pt=10.5), cols[4]),
            cell_xml(para_xml("", align="center", size_pt=10.5), cols[5]),
        ], min_height_dxa=567, cant_split=True, exact_height=True))

    # 严格复刻原模板头部：黑体常规 "附件2" + 空行 + 方正小标宋简体 22pt(sz=44) 80% 窄体不加粗两行标题
    body_xml = (
        para_xml("附件2", font="黑体", size_pt=14.0, bold=False, align="left", line_twips=320)
        + para_xml("", size_pt=10.5, align="left", line_twips=240)
        + para_xml("上铁建工（集团）公司合理化建议和技术改进成果", font="方正小标宋简体", size_pt=22.0, bold=False, align="center", line_twips=720, line_rule="exact", width_scale=80)
        + para_xml("验收证书", font="方正小标宋简体", size_pt=22.0, bold=False, align="center", line_twips=720, line_rule="exact", width_scale=80)
        + table_xml(cols, rows, border_sz=4)
    )

    docx_p = OUT_DIR / "TIN土方自动算量工作站系统验收证书.docx"
    pdf_p = OUT_DIR / "TIN土方自动算量工作站系统验收证书.pdf"
    write_docx(
        docx_p,
        body_xml,
        with_page_footer=True,
        footer_align="right",
        margin_top=2098,
        margin_bottom=1985,
        margin_left=1531,
        margin_right=1531,
    )

    esc = html.escape
    mem_rows = "".join(
        f'<tr style="height:38px;"><td style="text-align:left;">{esc(role)}</td><td class="center">{esc(name)}</td>'
        f'<td class="center">{esc(org)}</td><td class="center">{esc(title)}</td><td></td></tr>'
        for role, name, org, title in c["committee"]
    )
    html_doc = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><style>
    @page {{
      size: A4;
      margin: 34mm 27mm 30mm 27mm;
      @bottom-right {{
        content: "— " counter(page) " —";
        font-family: "Songti SC","STSong","SimSun",serif;
        font-size: 13pt;
        color: #000;
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; color: #000; background: #fff;
      font-family: "Songti SC","STSong","SimSun",serif;
      font-size: 10.5pt; line-height: 1.5;
    }}
    .cert-tag {{ font-family:"Heiti SC","SimHei",sans-serif; font-size:14pt; font-weight:400; margin-bottom:16px; }}
    .cert-h1 {{
      text-align:center; font-family:"FZXiaoBiaoSong-B05S","Songti SC","STSong","SimSun",serif;
      font-size:19pt; font-weight:400; line-height:1.5; margin:0 0 8px 0;
    }}
    .cert-h1-line1 {{ display:inline-block; transform:scaleX(0.85); white-space:nowrap; }}
    table.cert-tbl {{ width:100%; border-collapse:collapse; table-layout:fixed; font-size:10.5pt; }}
    table.cert-tbl td {{ border:1px solid #000; padding:4px 7px; vertical-align:middle; word-wrap:break-word; }}
    .center {{ text-align:center; }}
    </style></head><body>
      <div class="cert-tag">附件2</div>
      <div class="cert-h1"><span class="cert-h1-line1">上铁建工（集团）公司合理化建议和技术改进成果</span><br/>验收证书</div>
      <table class="cert-tbl">
        <colgroup>
          <col style="width:20.0%"/><col style="width:17.2%"/><col style="width:31.4%"/><col style="width:17.1%"/><col style="width:14.3%"/>
        </colgroup>
        <tr style="height:48px;">
          <td style="text-align:left;">成果名称</td>
          <td colspan="4" style="vertical-align:top; text-align:left;">{esc(c["short_name"])}</td>
        </tr>
        <tr style="height:48px;">
          <td style="text-align:left;">主要完成单位</td>
          <td colspan="4" style="vertical-align:top; text-align:left;">{esc(c["company_name"])}</td>
        </tr>
        <tr style="height:48px;">
          <td style="text-align:left;">验收日期</td>
          <td colspan="4" style="vertical-align:top; text-align:left;">{esc(c["accept_date"])}</td>
        </tr>
        <tr style="height:180px;">
          <td colspan="5" style="vertical-align:top; padding:6px 8px;">
            <div>验收意见:</div>
            <div style="margin-top:2px; text-align:justify;">{esc(opinion_text)}</div>
            <div style="margin-top:24px; text-align:right;">
              <div>（验收单位盖章）</div>
              <div style="margin-top:4px;">{esc(c["accept_date"])}</div>
            </div>
          </td>
        </tr>
        <tr style="height:36px;"><td colspan="5" style="text-align:left;">验收组成员</td></tr>
        <tr style="height:36px;">
          <td class="center">组内分工</td>
          <td class="center">姓 &nbsp; 名</td>
          <td class="center">工作单位</td>
          <td class="center">技术职务</td>
          <td class="center">签 &nbsp; 字</td>
        </tr>
        {mem_rows}
      </table>
    </body></html>"""
    render_html_to_pdf(html_doc, pdf_p)
    return docx_p, pdf_p


def write_checklist_md(files: list[tuple[str, Path, Path]]) -> Path:
    lines = [
        "# 上铁建工（集团）公司合理化建议和技术改进成果奖 — 全套汇报材料总览与填写清单",
        "",
        "本套 6 份申报材料已严格 1:1 对照原模板（`浙铁铁建：重点危险区域设置智能感应语音警示系统`）的表格列宽、字体字号、加粗/对齐规则、页码格式与落款规范重新校准，并结合原建议书内容、`TB 10414-2018` 施工规范与中煤六安电厂电厂站 II 场渗水土顶面实测数据平实撰写。",
        "",
        "## 一、全套 6 份申报材料清单",
        "",
        "| 序号 | 对应原模板文件 | 生成的 Word 可编辑版 (`.docx`) | 生成的打印版 (`.pdf`) |",
        "| :---: | :--- | :--- | :--- |",
    ]
    for idx, (tpl_name, docx_p, pdf_p) in enumerate(files, 1):
        lines.append(f"| {idx} | {tpl_name} | `{docx_p.name}` | `{pdf_p.name}` |")

    lines.extend([
        "",
        "## 二、提交盖章前需补填的 `[待填]` 事项",
        "",
        "1. **人员名单**：`主要建议人` 已填 `蒋志伟`，请按实施计划表补全 `主要完成人` 其他成员、`辅助人员` 及 `验收组成员` 真实姓名。",
        "2. **日期与核定金额**：`本单位内创造价值（33 万元）` 与 `研究投资金额（1 万元）` 已按原建议书测算填入，请补填 `本单位评审时间`、`本单位奖励金额`、`已推广到本单位以外何处`、`再创经济价值` 及 `验收日期`。",
        "3. **盖章位置**：申报表第五部分加盖单位财务公章、末栏加盖单位行政公章；实施报告与应用报告末页右下角加盖项目部公章；验收证书签字并加盖验收单位公章。",
        "",
        "## 三、已核对对齐的原模板格式要点",
        "",
        "- **申报表**：顶部无“附件2”字样，居中两行 18pt 常规宋体标题；严格按 7 列对齐网格（左侧主栏与下方两列对齐）；表内标签与节标题均为常规宋体五号不加粗，正文无首行缩进；末行左列“申报单位意见”、右列盖章；页脚右对齐 `— 1 —` 样式；删除夸张压测图，仅留 1 幅六安实测算量图。",
        "- **实施报告封面 / 应用报告封面**：顶部 26pt、中间竖排 36pt、底部单位 15pt，均为常规宋体不加粗。",
        "- **实施报告 / 应用报告正文**：居中两行黑体标题（首行为工程项目名称，次行为系统报告名称）；元信息与一级标题均顶格对齐，正文仿宋四号首行缩进 2 字符；末页右下角为项目部落款。",
        "- **验收证书**：顶部左对齐黑体“附件2”+ 方正小标宋简体 80% 窄体两行标题；6 列精准复刻原模板宽度与行高（851/2911/567 twips）；表内常规宋体五号不加粗、按原模板左右/上下对齐；右对齐 `— 1 —` 页脚。",
    ])
    md_p = OUT_DIR / "成果汇报总览与填写清单.md"
    md_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_p


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if not (FIG_DIR / "fig_site_plan.png").exists():
        raise FileNotFoundError(f"Missing figure {FIG_DIR / 'fig_site_plan.png'}")

    d1 = build_doc1_declaration()
    d2 = build_cover(["实", "施", "报", "告"], "实施报告封面")
    d3 = build_doc3_impl_report()
    d4 = build_cover(["应", "用", "报", "告"], "应用报告封面")
    d5 = build_doc5_apply_report()
    d6 = build_doc6_certificate()

    manifest = [
        ("附件2：上海局集团公司合理化建议和技术改进成果奖申报表.doc", d1[0], d1[1]),
        ("实施报告封面 .doc", d2[0], d2[1]),
        ("实施报告.pdf", d3[0], d3[1]),
        ("应用报告封面.doc", d4[0], d4[1]),
        ("应用报告.pdf", d5[0], d5[1]),
        ("验收证书.docx", d6[0], d6[1]),
    ]
    md_p = write_checklist_md(manifest)

    print("Generated 6 DOCX + 6 PDF + checklist successfully:")
    for _, dp, pp in manifest:
        print(f"  - {dp.name} ({dp.stat().st_size:,} B) | {pp.name} ({pp.stat().st_size:,} B)")
    print(f"  - {md_p.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
