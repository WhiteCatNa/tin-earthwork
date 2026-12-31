#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成《高铁两期土方约束TIN软件应用与精度分析》投稿稿（A4 单栏，按《附件2：论文格式相关要求》）。

正文数字取自 docs/paper_cahsr/ 下的归档试验结果：
  cahsr_master_benchmark.json     整体精度、误差传递、点云抽稀
  cahsr_rework_experiments.json   分区误差、构网性能（Apple M4）
  cahsr_sampling_fairness.json    同一批测点下的布点方式对比（run_cahsr_sampling_fairness.py）
  cahsr_kernel_recheck.json       判号与构网复测（run_cahsr_kernel_recheck.py）
插图由 generate_cahsr_rework_figures.py 生成。
"""
from __future__ import annotations

import html
import json
import re
import shutil
import struct
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
CAHSR_DIR = ROOT / "docs" / "paper_cahsr"
FIG_DIR = CAHSR_DIR / "figures_rework_1mb"
OUT_DOCX = ROOT / "docs" / "paper" / "高铁两期土方约束TIN软件应用与精度分析_安徽铁建_蒋志伟、李邵岩.docx"

STANDARD_REFS: List[str] = [
    "[1]国家铁路局《铁路路基工程施工质量验收标准（TB 10414—2018）》《中国铁道出版社有限公司》2018年;",
    "[2]国家铁路局《铁路工程测量规范（TB 10101—2018）》《中国铁道出版社有限公司》2018年;",
    "[3]中华人民共和国住房和城乡建设部《工程测量标准（GB 50026—2020）》《中国计划出版社有限公司》2020年;",
    "[4]李志林，朱庆《数字高程模型（第2版）》《武汉大学出版社》2003年;",
    "[5]张剑波，刘修国，吴信才《约束Delaunay三角剖分在土方量计算中的应用》《测绘通报》2001年第8期;",
    "[6]蒲浩，宋占峰，詹振炎《基于Delaunay三角网数字地面模型的路线三维建模方法》《铁道学报》2001年第23卷第4期;",
    "[7]吕希奎，白娇娇，庄建杰，等《铁路大范围复杂地质区域环境三维建模方法研究》《铁道学报》2024年第46卷第2期;",
    "[8]EASA S M《Estimating Earthwork Volumes of Curved Roadways: Mathematical Model》《Journal of Transportation Engineering》1992年第118卷第6期;",
    "[9]YANALAK M《Computing Pit Excavation Volume》《Journal of Surveying Engineering》2005年第131卷第1期;",
    "[10]BLANCO-VALCARCEL P, CASTRO A, VÁZQUEZ-MÉNDEZ M E《On the numerical computation of earthworks in road and railway projects》《Results in Engineering》2025年第27卷;",
    "[11]SLOAN S W《A fast algorithm for constructing Delaunay triangulations in the plane》《Advances in Engineering Software》1987年第9卷第1期;",
    "[12]CHEW L P《Constrained Delaunay triangulations》《Algorithmica》1989年第4卷第1-4期;",
    "[13]DEKKER T J《A floating-point technique for extending the available precision》《Numerische Mathematik》1971年第18卷第3期;",
    "[14]SHEWCHUK J R《Adaptive Precision Floating-Point Arithmetic and Fast Robust Geometric Predicates》《Discrete & Computational Geometry》1997年第18卷第3期;",
    "[15]AMENTA N, CHOI S, ROTE G《Incremental constructions con BRIO》《Proceedings of the Nineteenth Annual Symposium on Computational Geometry》2003年;",
    "[16]黄诠，刘浩，梁平元《Delaunay三角网的并行构网算法》《测绘科学》2017年第42卷第6期;",
    "[17]COLL N, GUERRIERI M《Parallel constrained Delaunay triangulation on the GPU》《International Journal of Geographical Information Science》2017年第31卷第7期;",
    "[18]ZHAO J, WANG X, WANG D K, et al《A precise TIN clipping algorithm for the digital mining design of the opencast coal mine》《PLOS ONE》2023年第18卷第2期;",
    "[19]SHEPARD D《A two-dimensional interpolation function for irregularly-spaced data》《Proceedings of the 1968 23rd ACM National Conference》1968年;",
    "[20]WECHSLER S P《Uncertainties associated with digital elevation models for hydrologic applications: a review》《Hydrology and Earth System Sciences》2007年第11卷第4期;",
    "[21]WHEATON J M, BRASINGTON J, DARBY S E, et al《Accounting for uncertainty in DEMs from repeat topographic surveys: improved sediment budgets》《Earth Surface Processes and Landforms》2010年第35卷第2期;",
    "[22]LI P F, LI D, HU J F, et al《Improving the application of UAV-LiDAR for erosion monitoring through accounting for uncertainty in DEM of difference》《CATENA》2024年第234卷;",
    "[23]ZEYBEK M, ŞANLIOĞLU İ《Point cloud filtering on UAV based point cloud》《Measurement》2019年第133卷;",
    "[24]ERSÖZ A B, PEKCAN O《UAV-based automated earthwork progress monitoring using deep learning with image inpainting》《Automation in Construction》2025年第175卷;",
    "[25]U.S. Geological Survey《USGS 3D Elevation Program (3DEP) 1-Meter Digital Elevation Model (DOI: 10.5066/P13LJKFS)》《ScienceBase Catalog》2024年;",
    "[26]STOKER J, MILLER B《The Accuracy and Consistency of 3D Elevation Program Data: A Systematic Analysis》《Remote Sensing》2022年第14卷第4期;",
    "[27]BARBER C B, DOBKIN D P, HUHDANPAA H《The Quickhull Algorithm for Convex Hulls》《ACM Transactions on Mathematical Software》1996年第22卷第4期。",
]


def fraction(num: str, den: str) -> str:
    return f'<span class="frac"><span class="num">{num}</span><span class="den">{den}</span></span>'


def fmt_num(v: float, nd: int = 2) -> str:
    return f"{v:,.{nd}f}".replace(",", " ").replace("-", "−")


def build_doc_data() -> Dict[str, Any]:
    def load(name: str) -> Any:
        return json.loads((CAHSR_DIR / name).read_text(encoding="utf-8"))

    bm = load("cahsr_master_benchmark.json")
    rw = load("cahsr_rework_experiments.json")
    fair = load("cahsr_sampling_fairness.json")["strategies"]
    kern = load("cahsr_kernel_recheck.json")

    sA, sB = bm["static_shared"]["A"], bm["static_shared"]["B"]
    zones = rw["geomorphic_zones"]["case_1B_zones"]

    meta = {
        "title": "高铁两期土方约束TIN软件应用与精度分析",
        "authors": [("蒋志伟", "助理工程师"), ("李邵岩", "助理工程师")],
        "unit": "安徽铁建工程有限公司",
        "abstract": (
            "为减小高铁复杂工点两期土方收方中边界越界、挖填抵消和高程基准偏移引起的偏差，"
            "研制了约束不规则三角网（TIN）土方软件，并以美国加州高铁美利坚大道立交2019年、2021年两期1 m激光雷达地形数据检验其精度。"
            "软件先用稳定地表改正两期高程基准，再按凹形边界构网，沿填挖零线剖分三角形算量，并与同一批测点插值的方格网对比。"
            "结果表明：8.5万m²全线工况的挖、填方误差为2.03%和1.45%，低于2～20 m方格网；"
            "差距集中在零线与边界带，TIN误差为7.50%，方格网为17.06%～73.55%；"
            "沿坡肩、坡脚等坡折线布点，达到同等精度可少布约三成内部测点；"
            "两期高程基准相差−80.86 mm，不改正将使挖填相抵后的净方多计6 880 m³。"
            "结论是：两期收方应先配准高程基准，再沿坡折线布点，最后按约束边界和零线剖分算量。"
        ),
        "keywords": "高速铁路　土方工程　两期收方　约束不规则三角网　方格网法　高程基准配准",
    }

    # 表1 整体误差（仅列相对误差，参照方量写入表注）
    t1_rows = [
        [label]
        + [f"{abs(v):.2f}" for v in sA[key]["error_pct"]]
        + [f"{abs(v):.2f}" for v in sB[key]["error_pct"]]
        for key, label in [
            ("split", "约束零线TIN（本文）"),
            ("unsplit", "TIN，跨零单元不剖分"),
            ("hull", "TIN，不裁剪凹边界"),
            ("indep_grid_2m", "方格网 2 m"),
            ("indep_grid_5m", "方格网 5 m"),
            ("indep_grid_10m", "方格网 10 m"),
            ("indep_grid_20m", "方格网 20 m"),
            ("outer_grid_5m", "方格网 5 m，边界不裁剪"),
            ("section10", "横断面 10 m*"),
            ("section25", "横断面 25 m*"),
            ("section50", "横断面 50 m*"),
            ("grid0.5_tin_ctrl", "TIN面上0.5 m采高*"),
        ]
    ]

    # 表2 分区误差
    gross = sum(z["true_gross_m3"] for z in zones)
    t2_rows = []
    for z, name in zip(zones, ("平缓主体区", "陡坡台阶区", "零线与边界带")):
        t2_rows.append(
            [name, f"{z['area_share_pct']:.1f}", f"{z['true_gross_m3'] / gross * 100:.1f}", f"{z['tin']['err_pct']:.2f}"]
            + [f"{z['grids'][f'grid_{g}m']['err_pct']:.2f}" for g in (2, 5, 10, 20)]
        )

    # 表3 布点方式对比：各方法使用同一批测点
    t3_rows = []
    for key, name in (("uniform", "均匀布点"), ("breakline", "坡折线布点")):
        for i, r in enumerate(fair[key]):
            t3_rows.append(
                [name if i == 0 else "", str(r["n"]), f"{r['mean']['tin']:.2f} ± {r['sd']['tin']:.2f}"]
                + [f"{r['mean'][f'grid_{g}m']:.2f}" for g in (2, 5, 10, 20)]
            )

    # 表4 构网性能
    recheck = {r["n"]: r["speedup"] for r in kern["meshing"]}
    t4_rows = []
    for r in rw["cahsr_scaling"]["triangulation"]:
        if r["n"] not in (1000, 10000, 100000, 600000):
            continue
        t4_rows.append([
            f"{r['n']:,}".replace(",", " "),
            f"{r['cpp_median_ms']:.2f}", f"{r['qhull_median_ms']:.2f}", f"{r['speedup']:.1f}",
            f"{r['cpp_rss_mb']:.1f}", f"{r['qhull_rss_mb']:.1f}", f"{recheck[r['n']]:.1f}",
        ])

    # 表5 误差传递
    reg = {(r["kind"], r["mm"], r.get("length", 0)): r for r in bm["rtk_case_1B"]["regimes"]}
    base = reg[("iid", 4, 0)]["mean"]
    t5_rows = []
    for kind, mm, lc, label in [
        ("iid", 4, 0, "独立噪声"), ("iid", 10, 0, "独立噪声"), ("iid", 30, 0, "独立噪声"),
        ("correlated", 10, 20, "空间相关噪声"), ("correlated", 10, 50, "空间相关噪声"), ("correlated", 10, 100, "空间相关噪声"),
        ("datum", 10, 0, "整体基准偏移"), ("datum_real_uncorrected", 80.86, 0, "本工点实测偏移"),
    ]:
        r = reg[(kind, mm, lc)]
        if kind.startswith("datum"):
            tail = ["+" + fmt_num(r["mean"][2] - base[2], 0), "—"]
        else:
            tail = ["—", fmt_num(r["sd"][2], 1)]
        t5_rows.append([label, f"{mm:g}", str(lc) if lc else "—"] + tail)

    # 表6 抽稀
    t6_rows = []
    for tol in (0.08, 0.15, 0.30):
        sub = [r for r in bm["thinning_cahsr_200k"]["trials"] if abs(r["tolerance"] - tol) < 1e-6]
        for method, mlabel in (("adaptive", "容差抽稀"), ("grid", "等点数格网抽稀")):
            avg = lambda f: sum(f(r[method]) for r in sub) / len(sub)
            t6_rows.append([
                f"{tol:.2f}" if method == "adaptive" else "", mlabel,
                f"{avg(lambda x: x['retention_pct']):.2f}",
                f"{avg(lambda x: x['pct_error_full'][0]):.2f}", f"{avg(lambda x: x['pct_error_full'][1]):.2f}",
                f"{avg(lambda x: x['max_residual_m']):.2f}",
            ])

    P = lambda *s: {"type": "p", "text": "".join(s)}
    L = lambda *s: [P(x) for x in s]  # 分条陈述，每条单独成段
    H1 = lambda s: {"type": "h1", "text": s}
    H2 = lambda s: {"type": "h2", "text": s}
    EQ = lambda n, h: {"type": "eq", "num": f"({n})", "html": h}
    FIG = lambda i, title, path, alt: {"type": "figure", "id": f"图{i}", "title": title, "path": path, "width_cm": 14.6, "alt": alt}

    sections: List[Dict[str, Any]] = [
        H1("1 引言"),
        P(
            "高速铁路路基填筑、引道修筑和取土坑开挖，均以施工前后两期实测地形的高差计算挖方、填方和净方（挖方减填方），相关规范对高程控制、地形测量和土方复核有明确要求[1-3]。",
            "在等宽、平缓的路基段，方格网法和横断面法一般能满足收方需要。但在变宽桥头引道、路堤两侧边沟、跨线缺口和填挖交界地段，不同方法的结果常有明显出入，影响验工计价。",
        ),
        *L(
            "这类工点的计算偏差主要有四个来源。",
            "（1）边界失真：无约束三角网会在凹形边界外侧生成跨接三角形，方格网在斜边界处则出现锯齿[4-7]。",
            "（2）跨零抵消与平滑：同一单元内既有挖又有填时，用单元平均高差计算会使两者相互抵消；方格网还要先把离散测点插值到格点，会削平坡肩和沟底[8-10]。",
            "（3）高程基准偏移：两期起算基准相差‹δ›时，面积为‹A›的工点净方会产生大小为‹Aδ›的系统偏差。",
            "（4）大坐标舍入：国家坐标系平面坐标达百万米级，双精度数的有效位数大多被整数部分占用，近共线点的方位判断可能出错[11-14]。",
        ),
        P(
            "已有方法对比还有两点不足。一是多在单期地形上叠加人工设计面，缺少施工前后两期实测数据，无法同时检验基准配准和填挖转换。",
            "二是部分对比先建三角网，再在三角网面上读取方格高程，得到的只是同一曲面的数值积分误差，不能反映方格网直接由测点插值时的真实偏差。",
            "为此，本文研制了约束不规则三角网（TIN）土方软件tin-earthwork，并以美国加州高速铁路一处跨线立交的两期公开激光雷达数字高程模型（DEM）为统一数据，",
            "依次检验整体精度、误差的空间分布、布点方式、构网性能、高程误差传递和点云抽稀，给出现场作业建议。",
        ),

        H1("2 软件设计与计算模型"),
        H2("2.1 软件组成与作业流程"),
        P(
            "软件由C++20计算内核、桌面工作站和命令行程序三部分组成，桌面端与命令行端调用同一内核（图1）。",
            "桌面端运行于macOS和Windows，可读写RTK测点CSV、CASS DAT、Excel、LAS点云、DXF和LandXML等格式。",
            "针对上述误差来源，内核设三个模块：构网与零线算量模块处理凹边界、跨零单元和大坐标判号；基准配准与误差传递模块估计两期基准偏移并评定方量中误差；加密与抽稀模块给出补测点建议，并按容差压缩点云。",
        ),
        P(
            "内业处理分四步。（1）载入两期测点和收方边界，检查重号点、界外点和边界自交。",
            "（2）构网并剖分零线，得到挖方、填方、净方和逐三角形明细。",
            "（3）在同一图上用方格网、断面或三维视图复核。",
            "（4）导出三角网与零线DXF图、点表和计算明细。",
            "图2为本文两个工况的运行界面。工况1A共1 109个测点、1 707个三角形，其中191个跨零；工况1B共2 363个测点、3 563个三角形，其中509个跨零。",
            "从构网、裁剪到零线算量的全过程分别用时6.9 ms（毫秒，下同）和14.7 ms，其中零线积分本身仅占0.1 ms和0.2 ms。",
            "C++内核与独立编写的Python参考程序相比，挖、填方之差小于10⁻⁶ m³。",
        ),
        FIG(1, "两期土方误差来源与软件模块的对应关系", "fig1_rework_arch.png", "误差来源、软件模块与输出成果的对应关系图"),
        FIG(2, "桌面工作站计算本文两个工况的运行界面", "fig2_rework_ui.png", "桌面工作站二维与三维界面截图"),

        H2("2.2 判号、边界裁剪与零线剖分"),
        P(
            "内核先将坐标平移、缩放到局部范围，再按偏置随机插入顺序（BRIO）和Hilbert曲线重排点序，以提高构网效率[15-17]。",
            "三角剖分反复判断点‹c›位于有向边‹ab›的哪一侧，判据为式(1)的符号。",
            "内核采用三级计算：先用双精度快速求值；当|‹D›|小于舍入误差界时改用106位双双精度；仍不能确定时用精确浮点展开求号[13-14]。",
            "构网后，以三角形内点是否落在收方边界内为准，剔除凹边界外侧的跨接三角形[12,18]。",
        ),
        EQ(1, "<i>D</i>(<i>a</i>,<i>b</i>,<i>c</i>) = (<i>b</i><sub><i>x</i></sub> &minus; <i>a</i><sub><i>x</i></sub>)(<i>c</i><sub><i>y</i></sub> &minus; <i>a</i><sub><i>y</i></sub>) &minus; (<i>b</i><sub><i>y</i></sub> &minus; <i>a</i><sub><i>y</i></sub>)(<i>c</i><sub><i>x</i></sub> &minus; <i>a</i><sub><i>x</i></sub>)"),
        P(
            "设三角形平面面积为‹A›，三顶点高差为‹d›₁、‹d›₂、‹d›₃，以挖为正、填为负。单元内高差按线性变化时，净方量‹S›由式(2)给出[9]。",
            "三顶点同号时，挖方或填方直接等于|‹S›|。三顶点异号时，若仍按平均高差整体计为挖或填，两部分会相互抵消，挖方和填方同时偏小。",
            "软件沿两条异号边线性内插零点，用零线把单元分成一个锥体和一个楔体。以‹p›、‹q›、‹r›表示三顶点高差的绝对值，一正两负（+‹p›，−‹q›，−‹r›）时按式(3)计算，两正一负（+‹p›，+‹q›，−‹r›）时按式(4)计算。",
        ),
        EQ(2, "<i>S</i> = <i>V</i><sub>+</sub> &minus; <i>V</i><sub>&minus;</sub> = " + fraction("<i>A</i>", "3") + "(<i>d</i><sub>1</sub> + <i>d</i><sub>2</sub> + <i>d</i><sub>3</sub>)"),
        EQ(3, "<i>V</i><sub>+</sub> = " + fraction("<i>A</i><i>p</i><sup>3</sup>", "3(<i>p</i> + <i>q</i>)(<i>p</i> + <i>r</i>)") + ",&ensp;<i>V</i><sub>&minus;</sub> = <i>V</i><sub>+</sub> &minus; <i>S</i>"),
        EQ(4, "<i>V</i><sub>&minus;</sub> = " + fraction("<i>A</i><i>r</i><sup>3</sup>", "3(<i>r</i> + <i>p</i>)(<i>r</i> + <i>q</i>)") + ",&ensp;<i>V</i><sub>+</sub> = <i>S</i> + <i>V</i><sub>&minus;</sub>"),
        P(
            "作为对照的方格网法以Δ‹s›为格距，由测点按最近4点反距离平方加权（IDW）插值各格四角高差[19]，再按四角平均高差计算挖方（式(5)），填方同理。",
            "格心落在边界内的方格参与计算。由式(5)可见，方格网在平缓且无填挖转换的区域应与TIN接近，在陡坎、窄沟、零线和斜边界处则同时受插值平滑、跨零抵消和边界锯齿影响。",
        ),
        EQ(5, "<i>V</i><sub>+,grid</sub> = &Delta;<i>s</i><sup>2</sup> <span class=\"nary\"><span><i>c</i>&isin;&Omega;<sub>grid</sub></span><span></span><span>max(<span class=\"bar\"><i>h</i></span><sub><i>c</i></sub>, 0)</span></span>,&ensp;<span class=\"bar\"><i>h</i></span><sub><i>c</i></sub> = " + fraction("1", "4") + "<span class=\"nary\"><span><i>r</i>=1</span><span>4</span><span><span class=\"hat\"><i>h</i></span><sub>IDW</sub>(<i>q</i><sub><i>c</i>,<i>r</i></sub>)</span></span>"),

        H2("2.3 基准配准、误差传递与点云抽稀"),
        P(
            "记施工前、后高程为‹z›₁、‹z›₂。在施工区外选取未扰动的稳定地表Ω_{stable}，取两期高程差的中位数作为基准偏移δ_{datum}，改正后再求高差‹h›（式(6)）。",
            "离散程度用归一化中位绝对偏差（NMAD）表示，它对少量异常值不敏感[20-22]。",
        ),
        EQ(6, "&delta;<sub>datum</sub> = median<sub><i>x</i>&isin;&Omega;<sub>stable</sub></sub>[<i>z</i><sub>2</sub>(<i>x</i>) &minus; <i>z</i><sub>1</sub>(<i>x</i>)]<br/><i>h</i>(<i>x</i>) = <i>z</i><sub>1</sub>(<i>x</i>) &minus; [<i>z</i><sub>2</sub>(<i>x</i>) &minus; &delta;<sub>datum</sub>]"),
        P(
            "RTK高程误差往往在空间上相关。设测点高程中误差为σ_z，两点间距为r_{ij}，相关长度为L_c，协方差取式(7)的高斯型函数；三角形内任一点的高差方差由重心坐标向量λ和三顶点协方差矩阵Σ_{T}求得。",
        ),
        EQ(7, "<i>C</i><sub><i>ij</i></sub> = &sigma;<sub><i>z</i></sub><sup>2</sup> exp[&minus;<i>r</i><sub><i>ij</i></sub><sup>2</sup> / (2<i>L</i><sub><i>c</i></sub><sup>2</sup>)],&ensp;&sigma;<sub><i>T</i></sub><sup>2</sup>(<i>x</i>) = <b>&lambda;</b>(<i>x</i>)<sup>T</sup><b>&Sigma;</b><sub><i>T</i></sub><b>&lambda;</b>(<i>x</i>)"),
        P(
            "无人机和机载激光雷达点云数据量大，算量前通常需要抽稀[23-24]。软件从凸包顶点开始构网，每轮在超限三角形内补入残差最大的原始点，直至保留点集‹K›构成的曲面I_{K}对全部原始点‹P›的最大残差不超过容差‹τ›（式(8)）。",
        ),
        EQ(8, "<i>R</i>(<i>K</i>) = max<sub><i>i</i>&isin;<i>P</i></sub> |<i>z</i><sub><i>i</i></sub> &minus; <i>I</i><sub><i>K</i></sub><i>z</i>(<i>x</i><sub><i>i</i></sub>)| &le; &tau;"),

        H1("3 试验数据与评价方法"),
        H2("3.1 工点与两期数据"),
        P(
            "试验工点为美国加州弗雷斯诺县高速铁路CP1标段的美利坚大道（American Avenue）跨线立交，2020年11月通车。",
            "两期数据取自美国地质调查局3DEP项目的1 m裸地DEM[25-26]，分别于2019年和2021年采集，数据集编号为CA_FEMAR9Fresno_2019_D20和CA_SanJoaquin_2021_A21，平面坐标系为NAD83 / UTM 11N。",
            "截取范围为1 060 m × 620 m，共657 200个像元，无空洞。",
        ),
        P(
            "在施工区外取295 857个稳定像元，按式(6)求得两期基准偏移为−80.86 mm，NMAD为39.48 mm。改正该偏移后，沿施工变形边界划定两个凹形工况（图3）。",
            "工况1A为西引道变宽路堤及两侧边沟，面积25 192 m²，宽度由约15 m增至110 m以上，边沟宽3～6 m。",
            "工况1B为全线引道与北侧取土坑，面积85 075 m²，中部有宽46 m的跨线缺口，最大填高10.60 m，最大挖深8.06 m，挖填方量接近平衡。",
        ),

        H2("3.2 参照值与对照方法"),
        P(
            "参照值由两期DEM在凹边界内按0.10 m步长高斯求积得到，与0.20 m步长的结果相差不足0.01 m³。",
            "测点从同一DEM中抽取，用以模拟外业采点：工况1A有600个内部测点，工况1B有1 200个；边界每隔2 m另设一点，两工况分别为509个和1 163个。",
            "各方法使用完全相同的测点。",
        ),
        P(
            "挖方、填方误差均以各自的参照值为分母。净方误差在工况1A以净方参照值为分母；工况1B挖填接近平衡，净方本身较小，以挖填总量271 808 m³为分母。",
            "横断面法的地面线取自TIN面，“TIN面上0.5 m采高”也依赖TIN面，两者都不是独立方法，仅供参考。",
        ),
        FIG(3, "两期高差、典型剖面及两种离散方式对比", "fig3_rework_site_anatomy.png", "工点两期高差图、剖面图、约束TIN与10 m方格网对比图"),

        H1("4 结果与分析"),
        H2("4.1 整体精度"),
        P("两工况各方法的误差见表1。约束TIN与方格网在填挖交界处的离散差别见图3c、图3d：前者沿零线切分单元，后者整格取四角平均。"),
        *L(
            "由表1可得三点认识。",
            "（1）同一批测点下，约束零线TIN的挖、填、净方误差均低于直接插值的2～20 m方格网，两工况皆然。差别最大的是工况1A的挖方：该项来自宽3～6 m的边沟，TIN误差为10.31%，2 m和20 m方格网分别为14.39%和66.94%。TIN在窄沟处的误差也超过10%，说明沟底仍需专门布点。",
            "（2）零线剖分有效但作用有限。不剖分时，工况1A挖方误差由10.31%增至12.21%，工况1B由2.03%增至2.29%；净方不受影响，与式(2)一致。",
            "（3）边界裁剪的影响因工点而异。工况1A不裁剪凹边界时，净方误差由0.93%增至2.05%。工况1B不裁剪时误差反而降为0.44%、0.73%和0.10%，但此时计算面积多出35.7%，是缺口处多计的挖填恰好补偿了界内误差，不能据此省去裁剪。",
        ),
        {
            "type": "table", "id": "表1", "title": "两工况各方法的相对误差（%）",
            "headers": ["计算方法", "挖方", "填方", "净方", "挖方", "填方", "净方"],
            "groups": [("", 1), ("工况1A", 3), ("工况1B", 3)],
            "rows": t1_rows, "col_ws": [2606, 950, 950, 950, 950, 950, 950], "size": 18, "bold_rows": [0], "rule_before": [3, 8],
            "note": "注：参照挖、填、净方，工况1A为5 796.5、58 126.7、−52 330.1 m³，工况1B为146 257.8、125 550.4、+20 707.5 m³。带*者的地面高程取自TIN面，非独立方法。",
        },
        P(
            "边界测点对结论也有影响。若不提供边界实测高程，仅由内部测点外推，工况1B中TIN的挖、填方误差为0.70%和1.15%，2 m方格网为0.14%和1.07%，两者相当；20 m方格网仍达8.24%和5.38%。",
            "因此，在测点较密、边界条件相同时，2～5 m细方格网可以达到与TIN相近的总量精度，TIN的优势主要体现在局部。",
        ),

        H2("4.2 误差的空间分布"),
        P(
            "将工况1B按高差、坡度和距边界距离分为三区，分别统计误差（表2、图4a）。",
            "平缓主体区占总方量的50.3%，TIN与2 m方格网的误差为1.82%和2.21%，差别很小。",
            "陡坡台阶区的差距开始拉开，10 m方格网误差约为TIN的2.9倍。",
            "零线与边界带的方量仅占7.1%，面积却占39.9%，误差最为集中：TIN为7.50%，2～10 m方格网为17%～19%，20 m方格网达73.55%。",
            "在这一带把格距由10 m加密到2 m，误差几乎不变，说明误差主要来自跨零抵消、边界锯齿和测点插值，而不是格距本身。",
        ),
        {
            "type": "table", "id": "表2", "title": "工况1B三类分区的误差（%）",
            "headers": ["分区", "面积占比", "方量占比", "约束零线TIN", "方格2 m", "方格5 m", "方格10 m", "方格20 m"],
            "rows": t2_rows, "col_ws": [1506, 950, 950, 1300, 900, 900, 900, 900], "size": 18,
            "note": "注：方量占比按挖填总量计；分区误差为挖、填方绝对误差之和与该区挖填总量之比。",
        },

        H2("4.3 布点方式的影响"),
        P(
            "在工况1B内比较三种布点方式：均匀布点；坡折线布点，55%的点均匀控制，45%的点沿坡肩、坡脚和沟底布设；残差补点，逐轮在误差最大处加点。",
            "坡折线仅由竣工地形的坡度变化识别，外业可以实现；残差补点需要预先知道完整地形，只作为理想上限。",
            "每档重复5次，TIN与方格网均使用同一批测点，边界点始终为1 163个（表3、图4b）。",
        ),
        {
            "type": "table", "id": "表3", "title": "同一批测点下不同布点方式的挖填平均误差（%）",
            "headers": ["布点方式", "内部点数", "约束零线TIN", "方格2 m", "方格5 m", "方格10 m", "方格20 m"],
            "rows": t3_rows, "col_ws": [1506, 1100, 1700, 1000, 1000, 1000, 1000], "size": 18, "rule_before": [5],
            "note": "注：误差为挖方、填方相对误差绝对值的平均，5组随机测点取均值；TIN列另给标准差；残差补点结果见图4b。",
        },
        *L(
            "三点结论如下。",
            "（1）测点相同时，TIN在各档的误差均低于方格网。以800点为例，均匀布点下TIN为2.48%，5 m方格网为4.80%；坡折线布点下分别为1.78%和4.24%。",
            "（2）测点达到800个以上时，坡折线布点才显出效果。按内插估算，800～1 600点时达到同等精度可比均匀布点少布27%～31%的内部测点；仅200点时，坡折线占用了面上控制点，误差反而由6.56%升至8.15%。因此应先保证均匀控制，再沿坡折线加密。",
            "（3）加密测点不能消除粗格距的误差。内部测点增至3 200个，20 m方格网的误差仍在7.3%以上。",
        ),

        FIG(4, "工况1B分区误差与不同布点方式下的收敛", "fig4_rework_grid_zones_conv.png", "分区误差柱状图与三种布点方式误差收敛曲线"),

        H2("4.4 判号可靠性与构网性能"),
        P(
            "在工点实测坐标附近构造6档近共线点组，每档2 000组，以有理数精确计算结果为准检验判号（图5a）。",
            "未平移坐标的展开式在扰动量为10⁻⁷ m时误判75.4%，在10⁻⁹ m时误判84.3%；先作差再相乘的常规写法和本文三级算法均未出现误判。",
            "可见大坐标下的首要措施是先平移再计算，三级算法的意义在于为极端点位提供判号保证。",
        ),
        P(
            "构网性能以Python环境常用的SciPy/Qhull为基线[27]，点集取自2021年DEM，并加入±0.1 mm微小扰动以避免规则格点共圆。",
            "测试主机为Apple M4处理器、16 GB内存，各规模预热后计时3次取中位数（表4、图5b）。60万点时，本文内核用时132.7 ms，峰值内存70.3 MB；Qhull为5 913.1 ms和1 135.8 MB。",
            "在另一台x86服务器上复测，加速比为8.9～59.0倍，规律一致。Qhull是面向任意维数的通用程序，且计时含Python调用开销，加速比不宜外推到其他专用二维构网程序。",
        ),
        FIG(5, "近共线点判号误判率与构网用时", "fig5_rework_cahsr_kernel.png", "判号误判率折线图与构网用时对比图"),
        {
            "type": "table", "id": "表4", "title": "构网用时与峰值内存",
            "headers": ["测点数", "本文\n（ms）", "Qhull\n（ms）", "加速比", "本文内存\n（MB）", "Qhull内存\n（MB）", "x86复测\n加速比"],
            "rows": t4_rows, "col_ws": [1306, 1100, 1200, 1100, 1200, 1200, 1200], "size": 18, "left_cols": [], "note": "",
        },

        H2("4.5 高程基准与观测误差的影响"),
        P(
            "在工况1B上比较三类高程误差对净方的影响，随机误差各模拟300次（表5、图6a）。",
            "10 mm独立噪声在大量测点间相互抵消，净方标准差仅24.0 m³；同样10 mm的误差若在100 m范围内相关，标准差增至450.8 m³，约为前者的19倍。",
            "整体基准偏移完全不能抵消，10 mm即产生851 m³偏差。",
            "稳定区两期高程之差的分布见图6b，其中位数明显偏离零。",
            "本工点−80.86 mm的偏移若不改正，净方将多计6 880 m³，相当于净方参照值的33.2%、挖填总量的2.5%，约为10 mm独立噪声标准差的287倍。",
        ),
        {
            "type": "table", "id": "表5", "title": "工况1B高程误差对净方的影响",
            "headers": ["误差类型", "幅值\n（mm）", "相关长度\n（m）", "净方系统偏差\n（m³）", "净方标准差\n（m³）"],
            "rows": t5_rows, "col_ws": [2306, 1300, 1300, 1700, 1700], "size": 18, "rule_before": [3, 6], "bold_rows": [7],
            "note": "注：噪声幅值为单点高程中误差；基准偏移为确定性误差，无标准差。",
        },
        FIG(6, "高程误差传递、稳定区高差分布与点云抽稀残差", "fig6_rework_datum_thinning.png", "净方误差条形图、稳定区高差直方图与抽稀最大残差对比图"),

        H2("4.6 点云抽稀"),
        P(
            "从2021年DEM中抽取3组各20万点，对比容差抽稀与保留点数相同的格网抽稀（表6、图6c）。",
            "两种方法的方量偏差都不大，区别在于局部形态：容差为0.08、0.15、0.30 m时，容差抽稀保留15.50%、7.36%和3.18%的点，最大残差与容差相当；格网抽稀丢失坡肩和台阶点，最大残差达4.3～5.3 m。",
            "容差取0.08 m时，复核残差平均为0.087 m，略超限值。原因是DEM像元规则排列、四点共圆，复核时重新构网所取的对角线与抽稀时不同，个别点因此超限；对残差有严格要求时，应沿用抽稀时的三角网。",
        ),
        {
            "type": "table", "id": "表6", "title": "20万点抽稀结果（3组平均）",
            "headers": ["容差\n（m）", "抽稀方法", "保留率\n（%）", "挖方偏差\n（%）", "填方偏差\n（%）", "最大残差\n（m）"],
            "rows": t6_rows, "col_ws": [1106, 2200, 1250, 1250, 1250, 1250], "size": 18, "left_cols": [1], "rule_before": [2, 4],
            "note": "注：方量偏差相对于20万点全部参与计算的结果。",
        },

        H1("5 作业建议与适用范围"),
        *L(
            "依据上述结果，两期收方宜按三步进行。",
            "（1）先配准基准。每期测量均联测施工区外的稳定点，算量前检核并改正两期高程偏移。",
            "（2）再沿坡折线布点。先均匀布设控制全面的测点，再沿坡肩、坡脚、边沟底和桥台缺口加密，收方边界须实测高程。",
            "（3）最后按凹边界和零线算量。平缓、等宽地段可用2～5 m方格网复核；零线附近、窄沟和斜边界处以约束TIN为准，不宜采用10 m以上格距。点云先按容差抽稀，不用固定格距抽稀。",
        ),
        P(
            "本文结论有以下限制。一是仅检验了一处工点，误差的具体数值不宜直接套用到其他地形。",
            "二是测点抽自1 m裸地DEM，参照值也由该DEM求得，反映的是离散与计算误差，不含外业立尺误差；桥梁上部结构和轨面细部也已被滤除。",
            "三是−80.86 mm偏移只作为两期数据间的基准差处理，未区分地面沉降和测量系统差各自的份额。后续应以国内在建工点的RTK实测数据作进一步检验。",
        ),

        H1("6 结论"),
        P("（1）研制的约束TIN土方软件可完成两期测点载入、凹边界裁剪、零线剖分和成果导出。在加州高铁立交实测地形上，全线工况的挖、填、净方误差为2.03%、1.45%和0.42%，低于由同一批测点直接插值的2～20 m方格网。"),
        P("（2）两类方法的差别主要在局部。平缓主体区两者接近；零线与边界带TIN误差为7.50%，方格网为17.06%～73.55%。不提供边界实测高程时，2～5 m方格网的总量精度与TIN相当。"),
        P("（3）坡折线布点在测点足够时有效。800个内部测点下TIN误差由2.48%降至1.78%，800～1 600点时达到同等精度可少布约三成内部测点；测点过少时不宜优先布设坡折线。"),
        P("（4）高程基准偏移是本工点净方最大的误差来源。−80.86 mm偏移不改正将使净方多计6 880 m³，远大于10 mm独立观测噪声24.0 m³的影响，两期收方必须先作基准配准。"),
        P("（5）内核在12 000组近共线点上无误判，60万点构网用时132.7 ms，可满足机载点云的内业处理需要。容差抽稀保留3%～16%的点即可把最大残差控制在容差附近，优于等点数格网抽稀。"),
    ]
    return {"meta": meta, "sections": sections, "refs": STANDARD_REFS}


# Reuse clean OOXML writer from build_paper_cahsr_first_principles with updated table widths & assertions
SUBSCRIPT = str.maketrans("₀₁₂₃₄₅₆₇₈₉ᵢⱼ₊₋", "0123456789ij+−")
SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻·ᵖ⁽ᵏ⁾", "0123456789−.p(k)")
SUB_RUN = r"[₀₁₂₃₄₅₆₇₈₉ᵢⱼ₊₋]+"
SUP_RUN = r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁻ᵖ⁽ᵏ⁾]+(?:·[⁰¹²³⁴⁵⁶⁷⁸⁹]+)*"

_NOBREAK_TOKENS = (
    "C++20", "tin-earthwork", "tin_earthwork_cass", "tin_earthwork_cli",
    "106-bit", "Double-Double", "IEEE-754",
    "BRIO+Hilbert", "EPSG:26911", "TB 10414—2018", "TB 10101—2018", "GB 50026—2020",
    "CA_FEMAR9Fresno_2019_D20", "CA_SanJoaquin_2021_A21",
)


def group_digits(text: str) -> str:
    """整数部分 4 位以内不分节，5 位及以上每三位用不间断空格分节（GB/T 15835）。"""
    def one(m: "re.Match[str]") -> str:
        digits = m.group(0).replace(" ", "")
        return digits if len(digits) <= 4 else m.group(0).replace(" ", "\u00a0")

    return re.sub(r"(?<![\d.])\d{1,3}(?: \d{3})+(?!\d)", one, text)


def protect_nobreak_docx(text: str) -> str:
    """防止数字与单位、引文号、型号在行末被拆开。"""
    text = group_digits(text)
    for tok in _NOBREAK_TOKENS:
        if tok in text:
            text = text.replace(tok, tok.replace(" ", "\u00a0"))
    text = re.sub(r"(?<=\d)-(?=\d+\])", "\u2011", text)
    return re.sub(r"(?<=[\d⁰¹²³⁴⁵⁶⁷⁸⁹]) (?=(?:mm|cm|km|ms|GB|MB|m³|m²|m(?![A-Za-z])))", "\u00a0", text)


def png_dimensions(path: Path) -> Tuple[int, int]:
    w, h = struct.unpack(">II", path.read_bytes()[16:24])
    return w, h


def xml_esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def make_runs(
    text: str,
    font_zh: str = "宋体",
    font_en: str = "Times New Roman",
    size_hp: int = 24,
    color: str = "000000",
    base_bold: bool = False,
    base_italic: bool = False,
    format_citations: bool = True,
    highlight: str = "",
) -> str:
    text = protect_nobreak_docx(text)
    pattern = (
        r"(‹[^›]+›|h\u0302_IDW|h\u0304_c|h\u0302|h\u0304|\[\d+(?:[\-,—\u2011]+\d+)*\]|"
        + SUB_RUN + "|" + SUP_RUN
        + r"|(?<![A-Za-z0-9_])(?:[A-Za-zΔγσεαwℝ∑Σ])\^\{[^}]+\}"
        + r"|(?<![A-Za-z0-9_])(?:det|[A-Za-zΔγσεαδΩwZEVBNLsqugITBRdκσ∑ΣC])\s*_\{[^}]+\}"
        + r"|(?<![A-Za-z0-9_])(?:det|[A-Za-zΔγσεαδΩwZEVBNLsqugITBRdκσC])_[A-Za-z0-9+−\-]+(?![A-Za-z0-9_]))"
    )
    tokens = re.split(pattern, text)
    out: List[str] = []

    def emit(val: str, bold: bool = False, italic: bool = base_italic, vert: str = "", c: str = color, sz: int = size_hp) -> None:
        if not val:
            return
        b_xml = "<w:b/>" if bold else ""
        i_xml = "<w:i/>" if italic else ""
        v_xml = f'<w:vertAlign w:val="{vert}"/>' if vert else ""
        hl_xml = f'<w:highlight w:val="{highlight}"/>' if highlight else ""
        rpr = (
            f"<w:rPr>"
            f'<w:rFonts w:ascii="{font_en}" w:hAnsi="{font_en}" w:eastAsia="{font_zh}" w:cs="{font_en}"/>'
            f"{b_xml}{i_xml}"
            f'<w:color w:val="{c}"/><w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/>'
            f"{hl_xml}{v_xml}</w:rPr>"
        )
        # 弯引号按中文全角显示；\u2011、\t 换成 Word 自带的不间断连字符和制表符
        for part in re.split(r"([“”‘’]|\u2011|\t)", val):
            if not part:
                continue
            if part in "“”‘’":
                zh = rpr.replace(f'w:ascii="{font_en}" w:hAnsi="{font_en}"', f'w:hint="eastAsia" w:ascii="{font_zh}" w:hAnsi="{font_zh}"')
                out.append(f"<w:r>{zh}<w:t>{part}</w:t></w:r>")
            elif part == "\u2011":
                out.append(f"<w:r>{rpr}<w:noBreakHyphen/></w:r>")
            elif part == "\t":
                out.append(f"<w:r>{rpr}<w:tab/></w:r>")
            else:
                out.append(f'<w:r>{rpr}<w:t xml:space="preserve">{xml_esc(part)}</w:t></w:r>')

    for index, tok in enumerate(tokens):
        if not tok:
            continue
        if index % 2 == 0:
            emit(tok, bold=base_bold)
        elif tok[0] == "‹":
            emit(tok[1:-1], bold=base_bold, italic=True)
        elif tok == "h\u0302_IDW":
            h_sz = max(16, size_hp - 2)
            out.append(
                '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                "<m:sSub><m:e>"
                '<m:acc><m:accPr><m:chr m:val="^"/></m:accPr>'
                f'<m:e><m:r><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr><m:t>h</m:t></m:r></m:e></m:acc></m:e>'
                f'<m:sub><m:r><m:rPr><m:nor/></m:rPr><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr><m:t>IDW</m:t></m:r></m:sub></m:sSub></m:oMath>'
            )
        elif tok == "h\u0304_c":
            h_sz = max(16, size_hp - 2)
            out.append(
                '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                "<m:sSub><m:e>"
                '<m:bar><m:barPr><m:pos m:val="top"/></m:barPr>'
                f'<m:e><m:r><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr><m:t>h</m:t></m:r></m:e></m:bar></m:e>'
                f'<m:sub><m:r><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr><m:t>c</m:t></m:r></m:sub></m:sSub></m:oMath>'
            )
        elif ord(tok[0]) in SUBSCRIPT:
            emit(tok.translate(SUBSCRIPT), bold=base_bold, vert="subscript")
        elif ord(tok[0]) in SUPERSCRIPT:
            emit(tok.translate(SUPERSCRIPT), bold=base_bold, vert="superscript")
        elif format_citations and re.fullmatch(r"\[\d+(?:[\-,—\u2011]+\d+)*\]", tok):
            emit(tok, bold=base_bold, vert="superscript")
        elif "^{" in tok and tok.endswith("}"):
            bp, sp = tok.split("^{", 1)
            emit(bp, bold=base_bold, italic=(bp not in ("ℝ", "∑", "Σ", "Ω")))
            emit(sp[:-1].replace("-", "−"), bold=base_bold, vert="superscript")
        elif "_" in tok:
            bp, sp = tok.split("_", 1)
            bp = bp.strip()
            emit(bp, bold=base_bold, italic=(bp not in ("det", "ℝ", "∑", "Σ", "Ω")))
            emit(sp.strip("{}").replace("-", "−"), bold=base_bold, vert="subscript")
        else:
            emit(tok, bold=base_bold)
    return "".join(out)


def make_para(
    runs_xml: str, *, align: str = "both", first_line_chars: int = 0, first_line_twips: int = 0,
    left_twips: int = 0, hanging_twips: int = 0, before_twips: int = 0, after_twips: int = 0,
    line: int = 360, line_rule: str = "auto", keep_next: bool = False, keep_lines: bool = False,
    style: str = "", grid: bool = False, mark_hp: int = 0,
) -> str:
    ppr = ["<w:pPr>"]
    if style:
        ppr.append(f'<w:pStyle w:val="{style}"/>')
    if keep_next:
        ppr.append("<w:keepNext/>")
    if keep_lines:
        ppr.append("<w:keepLines/>")
    if not grid:
        ppr.append('<w:snapToGrid w:val="0"/>')
    ppr.append(f'<w:spacing w:before="{before_twips}" w:after="{after_twips}" w:line="{line}" w:lineRule="{line_rule}"/>')
    ind_attrs = []
    if left_twips:
        ind_attrs.append(f'w:left="{left_twips}"')
    if hanging_twips:
        ind_attrs.append(f'w:hanging="{hanging_twips}"')
    else:
        if first_line_twips:
            ind_attrs.append(f'w:firstLine="{first_line_twips}"')
        if first_line_chars:
            ind_attrs.append(f'w:firstLineChars="{first_line_chars}"')
    if ind_attrs:
        ppr.append(f'<w:ind {" ".join(ind_attrs)}/>')
    first_sz = re.search(r'<w:sz w:val="(\d+)"/>', runs_xml)
    hp = mark_hp or (int(first_sz.group(1)) if first_sz else 24)
    ppr.append(f'<w:jc w:val="{align}"/><w:rPr><w:sz w:val="{hp}"/><w:szCs w:val="{hp}"/></w:rPr></w:pPr>')
    return f"<w:p>{''.join(ppr)}{runs_xml}</w:p>"


def _sign_script(node: ET.Element, sz: int) -> str:
    return (
        '<m:r><m:rPr><m:nor/></m:rPr><w:rPr><w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math"/>'
        f'<w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/></w:rPr><m:t>{node.text}</m:t></m:r>'
    )


def word_math(node: ET.Element, *, italic: bool = False, bold: bool = False, sz: int = 22) -> str:
    def _emit_run(tok: str) -> str:
        m_rpr = '<m:rPr><m:sty m:val="b"/></m:rPr>' if bold else ('<m:rPr><m:nor/></m:rPr>' if (tok == "|" or (not italic and re.fullmatch(r"[A-Za-z]+", tok))) else "")
        return f'<m:r>{m_rpr}<w:rPr><w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math"/><w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/></w:rPr><m:t xml:space="preserve">{xml_esc(tok)}</m:t></m:r>'

    def tokens(text: str | None) -> List[str]:
        if not text:
            return []
        return [_emit_run(t) for t in re.findall(r"\d+(?:\.\d+)?|[A-Za-z]+|[\u0370-\u03ff\u2200-\u22ff]|.", text)]

    parts = tokens(node.text)
    children = list(node)
    idx = 0
    while idx < len(children):
        child = children[idx]
        if child.get("class") == "frac":
            num, den = child
            parts.append(f"<m:f><m:num>{word_math(num, italic=italic, bold=bold, sz=sz)}</m:num><m:den>{word_math(den, italic=italic, bold=bold, sz=sz)}</m:den></m:f>")
            parts.extend(tokens(child.tail))
            idx += 1
        elif child.get("class") == "nary":
            lo, hi, operand = child
            inner = [word_math(x, italic=italic, bold=bold, sz=sz) for x in (lo, hi, operand)]
            hide = "" if inner[1] else '<m:supHide m:val="1"/>'
            parts.append(
                f'<m:nary><m:naryPr><m:chr m:val="∑"/><m:limLoc m:val="undOvr"/>{hide}</m:naryPr>'
                f"<m:sub>{inner[0]}</m:sub><m:sup>{inner[1]}</m:sup><m:e>{inner[2]}</m:e></m:nary>"
            )
            parts.extend(tokens(child.tail))
            idx += 1
        elif child.get("class") == "bar":
            parts.append(f'<m:bar><m:barPr><m:pos m:val="top"/></m:barPr><m:e>{word_math(child, italic=italic, bold=bold, sz=sz)}</m:e></m:bar>')
            parts.extend(tokens(child.tail))
            idx += 1
        elif child.get("class") == "hat":
            parts.append(f'<m:acc><m:accPr><m:chr m:val="^"/></m:accPr><m:e>{word_math(child, italic=italic, bold=bold, sz=sz)}</m:e></m:acc>')
            parts.extend(tokens(child.tail))
            idx += 1
        elif child.tag in ("sub", "sup"):
            base = parts.pop()
            if not (child.tail or "") and idx + 1 < len(children) and children[idx + 1].tag in ("sub", "sup") and children[idx + 1].tag != child.tag:
                nxt = children[idx + 1]
                sub_el = child if child.tag == "sub" else nxt
                sup_el = nxt if child.tag == "sub" else child
                parts.append(f"<m:sSubSup><m:e>{base}</m:e><m:sub>{word_math(sub_el, italic=italic, bold=bold, sz=sz)}</m:sub><m:sup>{word_math(sup_el, italic=italic, bold=bold, sz=sz)}</m:sup></m:sSubSup>")
                parts.extend(tokens(nxt.tail))
                idx += 2
            else:
                name = "sSub" if child.tag == "sub" else "sSup"
                script = _sign_script(child, sz) if (child.text or "") in ("+", "−") and not len(child) else word_math(child, italic=italic, bold=bold, sz=sz)
                parts.append(f"<m:{name}><m:e>{base}</m:e><m:{child.tag}>{script}</m:{child.tag}></m:{name}>")
                parts.extend(tokens(child.tail))
                idx += 1
        elif child.tag == "i":
            parts.append(word_math(child, italic=True, bold=bold, sz=sz))
            parts.extend(tokens(child.tail))
            idx += 1
        elif child.tag == "b":
            parts.append(word_math(child, italic=italic, bold=True, sz=sz))
            parts.extend(tokens(child.tail))
            idx += 1
        else:
            parts.append(word_math(child, italic=italic, bold=bold, sz=sz))
            parts.extend(tokens(child.tail))
            idx += 1
    return "".join(parts)


def make_equation(eq_html: str, eq_num: str) -> str:
    w_pad, w_eq, w_num = 640, 7026, 640
    eq_paras = []
    for ln in eq_html.split("<br/>"):
        node = ET.fromstring("<math>" + html.unescape(ln).replace("\u2002", "\u2003") + "</math>")
        math_xml = '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">' + word_math(node, sz=24) + "</m:oMath>"
        eq_paras.append(f'<w:p><w:pPr><w:snapToGrid w:val="0"/><w:spacing w:before="30" w:after="30" w:line="270" w:lineRule="auto"/><w:jc w:val="center"/></w:pPr>{math_xml}</w:p>')
    r_eq = "".join(eq_paras)
    r_num = make_runs(eq_num, font_zh="宋体", font_en="Times New Roman", size_hp=24)
    return f"""
    <w:tbl>
      <w:tblPr>
        <w:tblW w:w="{w_pad + w_eq + w_num}" w:type="dxa"/><w:tblLayout w:type="fixed"/>
                <w:tblCellMar><w:top w:w="60" w:type="dxa"/><w:left w:w="0" w:type="dxa"/><w:bottom w:w="80" w:type="dxa"/><w:right w:w="0" w:type="dxa"/></w:tblCellMar>
      </w:tblPr>
      <w:tblGrid><w:gridCol w:w="{w_pad}"/><w:gridCol w:w="{w_eq}"/><w:gridCol w:w="{w_num}"/></w:tblGrid>
      <w:tr><w:trPr><w:cantSplit/></w:trPr>
        <w:tc><w:tcPr><w:tcW w:w="{w_pad}" w:type="dxa"/><w:vAlign w:val="center"/></w:tcPr><w:p/></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="{w_eq}" w:type="dxa"/><w:vAlign w:val="center"/></w:tcPr>{r_eq}</w:tc>
        <w:tc><w:tcPr><w:tcW w:w="{w_num}" w:type="dxa"/><w:vAlign w:val="center"/></w:tcPr>{make_para(r_num, align="right", line=260)}</w:tc>
      </w:tr>
    </w:tbl>
    """


def make_three_line_table(blk: Dict[str, Any]) -> str:
    """三线表。blk 可给出 col_ws / size / groups（上层合并表头）/ bold_rows / rule_before / left_cols。"""
    total_w = 8306
    headers, rows, col_ws, sz_hp = blk["headers"], blk["rows"], blk["col_ws"], blk["size"]
    assert sum(col_ws) == total_w and len(col_ws) == len(headers), f"{blk['id']} 列宽有误"
    groups = blk.get("groups")
    bold_rows, rule_before = blk.get("bold_rows", []), blk.get("rule_before", [])
    left_cols = blk.get("left_cols", [0])

    def cell(text: str, width: int, *, span: int = 1, top: int = 0, bottom: int = 0, align: str = "center",
             bold: bool = False, keep: bool = True, color: str = "000000", vmerge: str = "") -> str:
        span_xml = f'<w:gridSpan w:val="{span}"/>' if span > 1 else ""
        span_xml += {"start": '<w:vMerge w:val="restart"/>', "on": "<w:vMerge/>"}.get(vmerge, "")
        edges = ""
        for name, sz in (("top", top), ("left", 0), ("bottom", bottom), ("right", 0)):
            edges += f'<w:{name} w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>' if sz else f'<w:{name} w:val="nil"/>'
        paras = "".join(
            make_para(make_runs(ln, size_hp=sz_hp, base_bold=bold), align=align, line=240, keep_next=keep, mark_hp=sz_hp)
            for ln in text.split("\n")
        )
        return (
            f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{span_xml}<w:tcBorders>{edges}</w:tcBorders>'
            f'<w:vAlign w:val="center"/></w:tcPr>{paras}</w:tc>'
        )

    trs: List[str] = []
    merged = [headers[sum(n for _, n in groups[:i])] for i, (t, _) in enumerate(groups) if not t] if groups else []
    if groups:
        cells, k = [], 0
        for text, span in groups:
            cells.append(cell(text or headers[k], sum(col_ws[k:k + span]), span=span, top=12, bottom=4 if text else 6, bold=True, vmerge="" if text else "start"))
            k += span
        trs.append(f'<w:tr><w:trPr><w:cantSplit/><w:tblHeader/></w:trPr>{"".join(cells)}</w:tr>')
    trs.append(
        '<w:tr><w:trPr><w:cantSplit/><w:tblHeader/></w:trPr>'
        + "".join(
            cell("" if h in merged else h, w, top=0 if groups else 12, bottom=6, bold=True, vmerge="on" if h in merged else "")
            for h, w in zip(headers, col_ws)
        )
        + "</w:tr>"
    )
    for r_i, row in enumerate(rows):
        last = r_i == len(rows) - 1
        cells = []
        for c_i, val in enumerate(row):
            cells.append(cell(
                val, col_ws[c_i], top=4 if r_i in rule_before else 0, bottom=12 if last else 0,
                color="888888" if (r_i in rule_before and not last) else "000000",
                align="left" if c_i in left_cols else "center", bold=r_i in bold_rows,
                keep=(not last) or bool(blk.get("note")),
            ))
        trs.append(f'<w:tr><w:trPr><w:cantSplit/></w:trPr>{"".join(cells)}</w:tr>')

    grid_xml = "".join(f'<w:gridCol w:w="{w}"/>' for w in col_ws)
    return (
        f'<w:tbl><w:tblPr><w:tblW w:w="{total_w}" w:type="dxa"/><w:jc w:val="center"/><w:tblLayout w:type="fixed"/>'
        f'<w:tblCellMar><w:top w:w="40" w:type="dxa"/><w:left w:w="40" w:type="dxa"/><w:bottom w:w="40" w:type="dxa"/><w:right w:w="40" w:type="dxa"/></w:tblCellMar>'
        f'</w:tblPr><w:tblGrid>{grid_xml}</w:tblGrid>{"".join(trs)}</w:tbl>'
    )


def make_inline_image(rid: str, docpr_id: int, name: str, png_path: Path, width_cm: float = 14.2, alt: str = "") -> str:
    pw, ph = png_dimensions(png_path)
    cx = int(width_cm * 360000)
    cy = int(cx * (ph / pw))
    return f"""
    <w:p>
      <w:pPr><w:keepNext/><w:snapToGrid w:val="0"/><w:spacing w:before="140" w:after="60" w:line="240" w:lineRule="auto"/><w:jc w:val="center"/></w:pPr>
      <w:r><w:drawing>
        <wp:inline distT="0" distB="0" distL="0" distR="0" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">
          <wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>
          <wp:docPr id="{docpr_id}" name="{xml_esc(name)}" descr="{xml_esc(alt)}"/>
          <wp:cNvGraphicFramePr><a:graphicFrameLocks xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" noChangeAspect="1"/></wp:cNvGraphicFramePr>
          <a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
            <a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">
              <pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">
                <pic:nvPicPr><pic:cNvPr id="{docpr_id}" name="{xml_esc(name)}"/><pic:cNvPicPr/></pic:nvPicPr>
                <pic:blipFill><a:blip r:embed="{rid}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>
                <pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>
              </pic:pic>
            </a:graphicData>
          </a:graphic>
        </wp:inline>
      </w:drawing></w:r>
    </w:p>
    """


def export_standard_docx(doc: Dict[str, Any]) -> None:
    OUT_DOCX.parent.mkdir(parents=True, exist_ok=True)
    # Skip creating another backup if one was already created in the last 10 minutes
    recent_baks = sorted(OUT_DOCX.parent.glob(f"{OUT_DOCX.stem}.agy-backup-*.docx"))
    if OUT_DOCX.exists() and not recent_baks:
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        bak = OUT_DOCX.with_name(f"{OUT_DOCX.stem}.agy-backup-{ts}.docx")
        shutil.copy2(OUT_DOCX, bak)
        print(f"Created timestamped backup: {bak.name}")

    m = doc["meta"]
    body: List[str] = []
    media: List[Tuple[str, str, Path]] = []
    next_rid = 3
    docpr_id = 1

    body.append(make_para(make_runs(m["title"], font_zh="方正小标宋简体", size_hp=32), style="Title", align="center", after_twips=140, keep_next=True))
    author_runs = []
    for idx, (name, tp) in enumerate(m["authors"]):
        if idx > 0:
            author_runs.append(make_runs("　", font_zh="仿宋", size_hp=24))
        author_runs.append(make_runs(f"{name}（", font_zh="仿宋", size_hp=24))
        author_runs.append(make_runs(tp, font_zh="仿宋", size_hp=24))
        author_runs.append(make_runs("）", font_zh="仿宋", size_hp=24))
    body.append(make_para("".join(author_runs), align="center", after_twips=40, keep_next=True))
    body.append(make_para(make_runs(m["unit"], font_zh="仿宋", size_hp=24), align="center", after_twips=160, keep_next=True))
    body.append(make_para(make_runs("摘要：" + m["abstract"], font_zh="黑体", size_hp=21), align="both", left_twips=630, hanging_twips=630, before_twips=40, after_twips=80))
    body.append(make_para(make_runs("关键词：" + m["keywords"], font_zh="黑体", size_hp=21), align="left", left_twips=840, hanging_twips=840, after_twips=160))

    for blk in doc["sections"]:
        t = blk["type"]
        if t == "h1":
            body.append(make_para(make_runs(blk["text"], font_zh="黑体", font_en="黑体", size_hp=28), style="Heading1", align="left", before_twips=180, after_twips=60, keep_next=True))
        elif t == "h2":
            body.append(make_para(make_runs(blk["text"], font_zh="黑体", font_en="黑体", size_hp=24), style="Heading2", align="left", before_twips=120, after_twips=40, keep_next=True))
        elif t == "p":
            body.append(make_para(make_runs(blk["text"], font_zh="宋体", size_hp=24), align="both", first_line_twips=480, first_line_chars=200, grid=True))
        elif t == "eq":
            body.append(make_equation(blk["html"], blk["num"]))
        elif t == "table":
            body.append(make_para(make_runs(f"{blk['id']}  {blk['title']}", font_zh="楷体", size_hp=21), style="Caption", align="center", before_twips=140, after_twips=60, line=300, keep_next=True))
            body.append(make_three_line_table(blk))
            if blk.get("note"):
                body.append(make_para(make_runs(blk["note"], font_zh="宋体", size_hp=18), align="both", before_twips=40, after_twips=120, line=260, keep_lines=True))
            else:
                body.append(make_para("", align="left", after_twips=80, line=120, line_rule="exact"))
        elif t == "figure":
            src_png = FIG_DIR / blk["path"]
            assert src_png.exists() and src_png.stat().st_size >= 1_048_576, f"Missing or <1MB figure: {src_png}"
            rid = f"rId{next_rid}"
            next_rid += 1
            mname = f"image{docpr_id}.png"
            media.append((rid, mname, src_png))
            body.append(make_inline_image(rid, docpr_id, blk["id"], src_png, width_cm=blk["width_cm"], alt=blk["alt"]))
            docpr_id += 1
            body.append(make_para(make_runs(f"{blk['id']}  {blk['title']}", font_zh="楷体", size_hp=21), style="Caption", align="center", before_twips=20, after_twips=140, line=300))

    body.append(make_para(make_runs("参考文献", font_zh="黑体", font_en="黑体", size_hp=28), style="Heading1", align="left", before_twips=200, after_twips=80, keep_next=True))
    for ref in doc["refs"]:
        body.append(make_para(make_runs(re.sub(r"^(\[\d+\])\s*", "\\1\t", ref), font_zh="楷体", size_hp=21, format_citations=False), align="left", left_twips=420, hanging_twips=420, after_twips=20, line=285, keep_lines=True))

    sect_pr = '<w:sectPr><w:footerReference w:type="default" r:id="rId2"/><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:bottom="1440" w:left="1800" w:right="1800" w:header="851" w:footer="992" w:gutter="0"/><w:cols w:space="425"/><w:docGrid w:type="lines" w:linePitch="312"/></w:sectPr>'
    document_xml = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><w:body>{"".join(body)}{sect_pr}</w:body></w:document>'
    def pstyle(sid: str, name: str, zh: str, hp: int, bold: bool = False, outline: int = -1) -> str:
        lvl = f'<w:outlineLvl w:val="{outline}"/>' if outline >= 0 else ""
        return (
            f'<w:style w:type="paragraph" w:styleId="{sid}"><w:name w:val="{name}"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>'
            f'<w:pPr><w:keepNext/>{lvl}</w:pPr><w:rPr><w:rFonts w:ascii="Times New Roman" w:eastAsia="{zh}" w:hAnsi="Times New Roman"/>'
            f'{"<w:b/>" if bold else ""}<w:sz w:val="{hp}"/><w:szCs w:val="{hp}"/></w:rPr></w:style>'
        )

    named_styles = (
        pstyle("Title", "Title", "方正小标宋简体", 32)
        + pstyle("Heading1", "heading 1", "黑体", 28, False, 0)
        + pstyle("Heading2", "heading 2", "黑体", 24, False, 1)
        + pstyle("Caption", "caption", "楷体", 21)
    )
    styles_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体" w:hAnsi="Times New Roman" w:cs="Times New Roman"/><w:sz w:val="24"/><w:szCs w:val="24"/><w:lang w:val="en-US" w:eastAsia="zh-CN"/></w:rPr></w:rPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/><w:pPr><w:widowControl w:val="0"/></w:pPr></w:style>' + named_styles + '</w:styles>'
    rp = '<w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/><w:sz w:val="21"/><w:szCs w:val="21"/></w:rPr>'
    footer_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:p><w:pPr><w:snapToGrid w:val="0"/><w:jc w:val="center"/>{rp}</w:pPr><w:r>{rp}<w:fldChar w:fldCharType="begin"/></w:r><w:r>{rp}<w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
        f'<w:r>{rp}<w:fldChar w:fldCharType="separate"/></w:r><w:r>{rp}<w:t>1</w:t></w:r><w:r>{rp}<w:fldChar w:fldCharType="end"/></w:r></w:p></w:ftr>'
    )
    # 文档设置：按 Word 2013 以上版式打开（不进兼容模式）；行首禁则加入“[”，引文号不会单独落到下一行
    after = "$([{£¥·‘“〈《「『【〔〖〝﹙﹛﹝＄（．［｛￡￥"
    before = "[!%),.:;>?]}¢¨°·ˇˉ―‖’”…‰′″›℃∶、。〃〉》」』】〕〗〞︶︺︾﹀﹄﹚﹜﹞！＂％＇），．：；？］｀｜｝～￠"
    settings_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:zoom w:percent="100"/><w:bordersDoNotSurroundHeader/><w:bordersDoNotSurroundFooter/><w:defaultTabStop w:val="420"/><w:drawingGridVerticalSpacing w:val="156"/>'
        '<w:characterSpacingControl w:val="compressPunctuation"/>'
        f'<w:noLineBreaksAfter w:lang="zh-CN" w:val="{xml_esc(after)}"/><w:noLineBreaksBefore w:lang="zh-CN" w:val="{xml_esc(before)}"/>'
        '<w:compat><w:spaceForUL/><w:balanceSingleByteDoubleByteWidth/><w:doNotLeaveBackslashAlone/><w:ulTrailSpace/><w:doNotExpandShiftReturn/><w:adjustLineHeightInTable/><w:useFELayout/>'
        '<w:compatSetting w:name="compatibilityMode" w:uri="http://schemas.microsoft.com/office/word" w:val="15"/>'
        '<w:compatSetting w:name="overrideTableStyleFontSizeAndJustification" w:uri="http://schemas.microsoft.com/office/word" w:val="1"/>'
        '<w:compatSetting w:name="enableOpenTypeFeatures" w:uri="http://schemas.microsoft.com/office/word" w:val="1"/>'
        '<w:compatSetting w:name="doNotFlipMirrorIndents" w:uri="http://schemas.microsoft.com/office/word" w:val="1"/></w:compat>'
        '<w:themeFontLang w:val="en-US" w:eastAsia="zh-CN"/></w:settings>'
    )

    rels = [
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>',
        '<Relationship Id="rIdSet" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>',
    ] + [f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{mname}"/>' for rid, mname, _ in media]
    doc_rels_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(rels) + "</Relationships>"
    root_rels_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>'
    ct_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/><Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/><Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>'

    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:title>{xml_esc(m["title"])}</dc:title><dc:creator>{xml_esc("；".join(n for n, _ in m["authors"]))}</dc:creator></cp:coreProperties>'
    )

    with tempfile.TemporaryDirectory(dir=OUT_DOCX.parent) as tmp:
        pkg = Path(tmp) / "rework_paper.docx"
        with zipfile.ZipFile(pkg, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", ct_xml)
            zf.writestr("_rels/.rels", root_rels_xml)
            zf.writestr("docProps/core.xml", core_xml)
            zf.writestr("word/document.xml", document_xml)
            zf.writestr("word/styles.xml", styles_xml)
            zf.writestr("word/footer1.xml", footer_xml)
            zf.writestr("word/settings.xml", settings_xml)
            zf.writestr("word/_rels/document.xml.rels", doc_rels_xml)
            for _, mname, src in media:
                zf.write(src, f"word/media/{mname}", compress_type=zipfile.ZIP_STORED)
        with zipfile.ZipFile(pkg) as zf:
            assert zf.testzip() is None
            for part in zf.namelist():
                if part.endswith((".xml", ".rels")):
                    ET.fromstring(zf.read(part))
        pkg.replace(OUT_DOCX)
    print(f"已生成: {OUT_DOCX} ({OUT_DOCX.stat().st_size / 1024 / 1024:.2f} MB)")


def verify_docx(doc: Dict[str, Any]) -> None:
    m = doc["meta"]
    assert len(m["title"]) <= 20
    a = m["abstract"]
    cjk = re.findall(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]", a)
    asc = re.findall(r"[A-Za-z0-9_]+(?:[.\-+][A-Za-z0-9_]+)*", a)
    wc = len(cjk) + len(asc)
    print(f"Title={len(m['title'])} chars | Abstract MS-Word≈{wc} (CJK+punct={len(cjk)}, ASCII={len(asc)})")
    assert 260 <= wc <= 385, f"Abstract word count out of target: {wc}"

    with zipfile.ZipFile(OUT_DOCX) as zf:
        media_entries = [i for i in zf.infolist() if i.filename.startswith("word/media/")]
        assert len(media_entries) == 6
        for entry in media_entries:
            assert entry.file_size >= 1_048_576, f"Image < 1MB: {entry.filename}"
        xml_str = zf.read("word/document.xml").decode("utf-8")
        assert xml_str.count("<wp:inline") == 6
        assert xml_str.count('<w:gridCol w:w="7026"/>') == 8

    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    txt = "\n".join("".join("-" if t.tag == f"{w}noBreakHyphen" else (t.text or "") for t in p.iter() if t.tag in (f"{w}t", f"{w}noBreakHyphen")) for p in ET.fromstring(xml_str).iter(f"{w}p"))
    assert "\u2060" not in txt, "不可见连接符在部分字体下会显示成方框"
    txt_norm = txt.replace("\u00a0", " ")
    forbidden = [
        "log2", "六安电厂", "芜铜线", "卡洪山口", "Cajon Pass",
        "0.00%", "0.000", "0.00 m", "5.00%", "100.0%", "第一性", "剥离", "不可约",
        "飙升", "跃升", "巨额", "尤为醒目", "零翻转", "零闭合差", "零失误", "！", "受控配对地形",
    ]
    hits = [w for w in forbidden if w.lower() in txt_norm.lower()]
    assert not hits, f"Forbidden token found: {hits}"
    assert "_{" not in txt_norm and "^{" not in txt_norm, "Raw math markup found"

    body_part, ref_part = txt_norm.split("\n参考文献\n", 1)
    cited_order: List[int] = []
    for raw_grp in re.findall(r"\[(\d+(?:[\-,—]\d+)*)\]", body_part):
        for seg in raw_grp.split(","):
            if "-" in seg or "—" in seg:
                a_i, b_i = re.split(r"[\-—]", seg, maxsplit=1)
                for n in range(int(a_i), int(b_i) + 1):
                    if n not in cited_order:
                        cited_order.append(n)
            else:
                n = int(seg)
                if n not in cited_order:
                    cited_order.append(n)
    expected = list(range(1, len(STANDARD_REFS) + 1))
    assert cited_order == expected, f"Citation mismatch: {cited_order} vs {expected}"
    print(f"Citations & References OK: 1..{len(STANDARD_REFS)} 顺序连续")


def main() -> None:
    doc = build_doc_data()
    export_standard_docx(doc)
    verify_docx(doc)


if __name__ == "__main__":
    main()
