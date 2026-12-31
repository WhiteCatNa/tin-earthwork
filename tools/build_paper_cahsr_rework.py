#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Clean-slate rework of the single-column A4 railway earthwork paper strictly
complying with 《附件2：论文格式相关要求》.

Key improvements over the earlier draft:
  1. 100% Single-Site Data Unity: EVERY experiment, table, and figure runs on the
     same real two-epoch USGS 3DEP 1 m California High-Speed Rail (CAHSR) CP1 East
     American Avenue Grade Separation dataset (2019 pre-construction vs 2021
     post-construction, 657,200 pixels, EPSG:26911) — zero stitched Cajon Pass or
     synthetic Gaussian-hill detours.
  2. Deep Railway Engineering Insight: Adds physical geomorphic sub-zone error
     decomposition (flat embankment/pit core vs steep slopes vs zero-line/boundary
     belt) and breakline-guided field survey efficiency (800 pts = 1.30% error,
     saving >=50% field RTK points vs uniform sampling and beating 3,200-pt grids).
  3. Crisp, Focused Academic Prose: 8 essential equations, 6 tables, 6 figures
     (every PNG >= 1.05 MB), zero fake '0.00%' / '0.000 00%' claims, zero AI hype.
"""
from __future__ import annotations

import html
import json
import re
import shutil
import struct
import subprocess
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
    "[10]BLANCO-VALCÁRCEL P, CASTRO A, VÁZQUEZ-MÉNDEZ M E《On the numerical computation of earthworks in road and railway projects》《Results in Engineering》2025年第27卷;",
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
    "[27]BARBER C B, DOBKIN D P, HUHDANPAA H《The Quickhull Algorithm for Convex Hulls》《ACM Transactions on Mathematical Software》1996年第22卷第4期;",
]


def fraction(num: str, den: str) -> str:
    return f'<span class="frac"><span class="num">{num}</span><span class="den">{den}</span></span>'


def fmt_num(v: float, nd: int = 2) -> str:
    return f"{v:,.{nd}f}".replace(",", " ").replace("-", "−")


def build_doc_data() -> Dict[str, Any]:
    bm = json.loads((CAHSR_DIR / "cahsr_master_benchmark.json").read_text(encoding="utf-8"))
    rw = json.loads((CAHSR_DIR / "cahsr_rework_experiments.json").read_text(encoding="utf-8"))

    refB = bm["references"]["B"]
    sA, sB = bm["static_shared"]["A"], bm["static_shared"]["B"]
    zones = rw["geomorphic_zones"]["case_1B_zones"]
    fconv = rw["feature_guided_convergence"]

    meta = {
        "title": "高铁两期土方约束TIN软件应用与精度分析",  # 20 chars strictly
        "authors": [
            ("蒋志伟", "[职称待确认]"),
            ("李邵岩", "[职称待确认]"),
        ],
        "unit": "安徽铁建工程有限公司",
        "abstract": (
            "针对高铁跨线立交与变宽路基两期土方收方中凹边界越界、跨零填挖抵消、规则方格网重采样平滑、高程基准偏移及大坐标判号退化问题，"
            "研制C++20约束不规则三角网（TIN）软件tin-earthwork，全部试验基于美国加州高铁（CAHSR）CP1美利坚大道立交2019与2021年两期USGS 1 m实测DEM（65.72万像元）同源开展。"
            "由外围29.59万稳定像元改正−80.86 mm基准偏置后，以0.10 m高斯求积对比软件与独立2～20 m方格网及横断面精度。"
            "结果表明：桌面端0.1～0.2 ms完成构网与零线剖分，60万实测点构网耗时132.69 ms（较Qhull快44.6倍）；"
            "平缓主体区细方格网与TIN偏差接近（2.21%～3.11%对比1.82%），但在窄边沟与零线凹边界带，独立方格网误差达14.39%～73.55%（TIN为7.50%～10.31%）；"
            "坡肩沟底特征加密结合约束TIN在800点时误差降至1.30%，优于3 200点5～20 m方格网（1.90%～7.80%）；未改正基准偏置引入+6 880 m³（+33.2%）净方偏差。"
            "先期稳定点基准配准配合特征约束零线TIN可兼顾外业减点与复杂工点收方精度。"
        ),
        "keywords": (
            "高速铁路土方　两期地形收方　约束不规则三角网　"
            + "\u2060".join("规则方格网对比")
            + "　"
            + "\u2060".join("高程基准配准")
            + "　"
            + "\u2060".join("工程算量软件")
        ),
    }

    def trip_vol(arr: List[float]) -> str:
        return f"{fmt_num(arr[0], 1)} / {fmt_num(arr[1], 1)} / {fmt_num(arr[2], 1)}"

    def trip_err(arr: List[float]) -> str:
        return f"{abs(arr[0]):.2f} / {abs(arr[1]):.2f} / {abs(arr[2]):.2f}"

    # Table 2: Static accuracy comparison on CAHSR Case 1A & Case 1B
    t2_spec = [
        ("reference", "两期DEM连续参照值"),
        ("split", "约束零线TIN（自研）"),
        ("unsplit", "未剖分单元均高TIN"),
        ("hull", "未裁剪凸包TIN"),
        ("indep_grid_2m", "独立方格网 2.0 m"),
        ("indep_grid_5m", "独立方格网 5.0 m"),
        ("indep_grid_10m", "独立方格网 10.0 m"),
        ("indep_grid_20m", "独立方格网 20.0 m"),
        ("outer_grid_5m", "外接未裁剪方格 5 m"),
        ("outer_grid_10m", "外接未裁剪方格 10 m"),
        ("section10", "传统横断面法 10 m"),
        ("section25", "传统横断面法 25 m"),
        ("section50", "传统横断面法 50 m"),
        ("grid0.5_tin_ctrl", "借TIN面 0.5 m校核*"),
    ]
    t2_rows = []
    for key, label in t2_spec:
        va, vb = sA[key]["volume"], sB[key]["volume"]
        ea = "参照基准" if key == "reference" else trip_err(sA[key]["error_pct"])
        eb = "参照基准" if key == "reference" else trip_err(sB[key]["error_pct"])
        t2_rows.append([label, trip_vol(va), ea, trip_vol(vb), eb])

    # Table 3: Geomorphic Sub-Zone Error Breakdown + Breakline-Guided Multi-Density Convergence on Case 1B
    t3_zone_rows = []
    for z in zones:
        g = z["grids"]
        t3_zone_rows.append([
            z["zone"],
            f"{fmt_num(z['area_m2'], 0)} ({z['area_share_pct']:.1f}%)",
            f"{fmt_num(z['true_gross_m3'], 0)}",
            f"{z['tin']['err_pct']:.2f}",
            f"{g['grid_2m']['err_pct']:.2f}",
            f"{g['grid_5m']['err_pct']:.2f}",
            f"{g['grid_10m']['err_pct']:.2f}",
            f"{g['grid_20m']['err_pct']:.2f}",
        ])

    t3b_conv_rows = []
    conv_raw = bm["convergence_case_1B"]
    for fr, cr in zip(fconv, conv_raw):
        mc = cr["mean_cut_fill_error_pct"]
        t3b_conv_rows.append([
            f"{fr['n']}",
            f"{fr['h']:.2f}",
            f"{fr['breakline_tin_err_pct']:.2f}",
            f"{fr['uniform_tin_err_pct']:.2f}",
            f"{mc['unsplit']:.2f}",
            f"{mc['indep_grid_2m']:.2f}",
            f"{fr['grid_5m_err_pct']:.2f}",
            f"{fr['grid_10m_err_pct']:.2f}",
            f"{fr['grid_20m_err_pct']:.2f}",
            f"{mc['section25']:.2f}",
        ])

    # Table 4: 100%-CAHSR 1k..600k C++20 vs SciPy/Qhull scaling
    t4_rows = []
    for r in rw["cahsr_scaling"]["triangulation"]:
        ppm = r["area_diff_ppm"]
        ppm_s = "<0.1" if ppm < 0.1 else f"{ppm:.1f}"
        t4_rows.append([
            f"{r['n']:,}".replace(",", " "),
            f"{r['cpp_median_ms']:.2f} ({r['cpp_iqr_ms']:.2f})",
            f"{r['qhull_median_ms']:.2f} ({r['qhull_iqr_ms']:.2f})",
            f"{r['speedup']:.1f}×",
            f"{r['cpp_rss_mb']:.1f} / {r['qhull_rss_mb']:.1f}",
            ppm_s,
        ])

    # Table 5: Real CAHSR Case 1B RTK noise & datum shift + 200k thinning summary
    t5_rows = []
    reg_map = {(r["kind"], r["mm"], r.get("length", 0)): r for r in bm["rtk_case_1B"]["regimes"]}
    for kind, mm, lc, klabel, lc_str in [
        ("iid", 4, 0, "独立高斯噪声", "—"),
        ("iid", 10, 0, "独立高斯噪声", "—"),
        ("iid", 30, 0, "独立高斯噪声", "—"),
        ("correlated", 4, 20, "空间相关噪声", "20"),
        ("correlated", 4, 100, "空间相关噪声", "100"),
        ("correlated", 10, 20, "空间相关噪声", "20"),
        ("correlated", 10, 50, "空间相关噪声", "50"),
        ("correlated", 10, 100, "空间相关噪声", "100"),
        ("datum", 2, 0, "全局基准偏移", "—"),
        ("datum", 5, 0, "全局基准偏移", "—"),
        ("datum", 10, 0, "全局基准偏移", "—"),
        ("datum_real_uncorrected", 80.86, 0, "未改正实测沉降差", "—"),
    ]:
        r = reg_map[(kind, mm, lc)]
        sd_str = "确定性偏置" if kind.startswith("datum") else f"{r['sd'][0]:.2f} / {r['sd'][1]:.2f} / {r['sd'][2]:.2f}"
        mm_str = f"{mm:.2f}" if kind == "datum_real_uncorrected" else f"{mm}"
        t5_rows.append([
            klabel, mm_str, lc_str,
            f"{fmt_num(r['mean'][0], 1)} / {fmt_num(r['mean'][1], 1)} / {fmt_num(r['mean'][2], 1)}",
            sd_str,
        ])

    t6_rows = []
    thin_trials = bm["thinning_cahsr_200k"]["trials"]
    for tol in (0.08, 0.15, 0.30):
        sub = [r for r in thin_trials if abs(r["tolerance"] - tol) < 1e-6]
        ad_mr = sum(r["adaptive"]["max_residual_m"] for r in sub) / len(sub)
        for method, mlabel in (("adaptive", "自适应贪心TIN"), ("grid", "等点数规则格网")):
            cnt = sum(r[method]["count"] for r in sub) / len(sub)
            ret = sum(r[method]["retention_pct"] for r in sub) / len(sub)
            ec = sum(r[method]["pct_error_full"][0] for r in sub) / len(sub)
            ef = sum(r[method]["pct_error_full"][1] for r in sub) / len(sub)
            sec = sum(r[method]["seconds"] for r in sub) / len(sub)
            mr = sum(r[method]["max_residual_m"] for r in sub) / len(sub)
            ratio_str = "1.0×" if method == "adaptive" else f"{mr / ad_mr:.1f}×"
            t6_rows.append([
                f"{tol:.2f}", mlabel,
                f"{cnt:,.0f}".replace(",", " ") + f" ({ret:.2f}%)",
                f"{ec:.3f} / {ef:.3f}", f"{sec:.2f}", f"{mr:.3f}", ratio_str,
            ])

    base_net = reg_map[("iid", 4, 0)]["mean"][2]
    d81_net = reg_map[("datum_real_uncorrected", 80.86, 0)]["mean"][2] - base_net
    d81_pct = d81_net / refB["reference_010"][2] * 100.0

    sections: List[Dict[str, Any]] = [
        {"type": "h1", "text": "1 引言"},
        {
            "type": "p",
            "text": (
                "高速铁路路基填筑、跨线立交引道修筑与配套取土滞洪坑开挖均依据施工前、后两期实测地形高差结算土方工程量，铁路路基验收与工程测量规范对高程控制网复测、地形模型构建及土方复核精度均有明确规定[1-3]。"
                "在区间等宽平缓路基地段，现场常用的规则方格网法与平行横断面法通常能够满足常规收方要求；但在楔形变宽桥头引道、路堤两侧狭长排水边沟、既有铁路跨线通道凹口以及高填深挖紧邻转换地段，不同软件与不同计算方法所得挖填方量常出现显著分歧，给施工单位成本归集与验工计价带来困扰。"
            ),
        },
        {
            "type": "p",
            "text": (
                "综合现场实操与数值计算过程分析，复杂工点两期土方算量偏差主要来自四个方面："
                "（1）非凸收方边界失真：无约束凸包三角网会在既有铁路跨线桥缺口与折角凹口外侧生成跨接三角形，而正交规则方格网在斜向变宽坡脚处存在阶梯状锯齿截断或整格外溢[4-7]；"
                "（2）重采样平滑与跨零抵消：净方量是两期高差h = z₁ − z₂的线性积分，而挖方V₊与填方V₋是凸函数max(±h, 0)的面积积分，由Jensen不等式可知，单元均高不剖分或方格四角均高定性会在填挖零线过渡带产生正负抵消[8-10]，同时工程独立方格网须先对离散测点执行反距离加权（IDW）重采样，易平滑陡坡坡肩与窄边沟沟底；"
                "（3）跨期高程基准偏移与空间相关误差：跨年度两期施测时，区域地面沉降或期次起算水准差异引入的系统垂向偏移δ会按收方域面积A累积为Aδ的净方系统偏差，大气延迟等引起的空间相关高程误差也会放大方量不确定度；"
                "（4）大坐标浮点字长受限：在通用横轴墨卡托（UTM）或2000国家大地坐标系（CGCS2000）百万米级平面坐标下，IEEE-754双精度53位尾数中逾20位被整数坐标占据，直接求取二次定向与四次空外接圆行列式易在近共线点集上发生判号错误[11-14]。"
            ),
        },
        {
            "type": "p",
            "text": (
                "此外，既有土方算法对比研究还存在两点不足：一是多在单期地形上叠加人工设定的平坡面构造测试算例，缺少“施工前—竣工后”真实两期施工变形数据，难以同步检验跨期基准配准与复杂填挖转换；二是部分文献评测方格网法时，先由离散测点构建三角网再将方格中心落于同一三角网上采高求和，该“借TIN面采高”口径仅反映了同一分片线性曲面的数值积分误差，掩盖了独立规则方格网二次插值与四角均高抵消的真实偏差。"
                "为此，本文研制了跨平台C++20约束不规则三角网（TIN）土方计算软件tin-earthwork，并统一基于美国地质调查局（USGS）公开的加州高速铁路（CAHSR）CP1标段东美利坚大道（East American Avenue）跨线立交2019年施工前与2021年竣工后两期1 m激光雷达数字高程模型（DEM），"
                "在同一工点数据上系统开展软件应用流程检验、同源测点独立方格网与地貌分区误差拆解、坡肩沟底特征加密布点收敛分析、60万点级大坐标构网性能测试以及跨期基准偏置与20万点机载点云抽稀试验。"
            ),
        },

        {"type": "h1", "text": "2 软件总体设计与核心计算模型"},
        {"type": "h2", "text": "2.1 双端共享内核架构与两期收方作业流程"},
        {
            "type": "p",
            "text": (
                "针对上述四类误差成因，tin-earthwork采用“共享C++20计算内核（libtin_earthwork_core） + 南方CASS风格桌面工作站（tin_earthwork_cass） + 命令行批处理端（tin_earthwork_cli）”架构，划分为稳健构网与零线算量、两期基准配准与误差传递、特征加密与点云抽稀三个核心模块（表1、图1）。"
                "桌面端基于macOS（Metal）与Windows（Direct3D 11）硬件加速渲染，支持实时动态载波相位差分（RTK）CSV、南方CASS DAT、Excel、机载LAS点云、R12 DXF及LandXML 1.2等格式读写，内置“两期实测对比模式（compare）”以及同图规则方格网、纵横断面交叉复核接口。"
            ),
        },
        {
            "type": "table",
            "id": "表1",
            "title": "tin-earthwork三大功能模块与应对的两期土方误差成因",
            "headers": ["功能模块", "核心算法与实现方式", "针对的误差成因", "工程输入 / 输出成果"],
            "rows": [
                ["稳健构网与\n零线算量", "包围盒归一化、BRIO+Hilbert构网、三级自适应谓词、凹边界裁剪与跨零线解析剖分", "凹边界跨接越界、跨零均高抵消与大坐标浮点判号退化", "两期测点CSV/DAT/LAS与边界；输出挖填净方、逐三角明细与DXF图"],
                ["基准配准与\n误差传递", "外围稳定像元/控制点中位数配准、空间相关RTK协方差仿真与同图方格/断面校核", "两期沉降/基准偏置Aδ、空间相关噪声放大与单一方法盲区", "基准偏置诊断报告、方量标准差评定与分区方法差异对照"],
                ["特征加密与\n容差抽稀", "坡肩沟底高残差三角形优先补测规划与分批贪心最大残差受控点云抽稀", "陡坡窄沟欠采样与机载大体量点云规则抽稀削峰失真", "外业优先补测坐标表（E/N/估Z）与受控容差τ轻量化点云"],
            ],
            "note": "",
        },
        {
            "type": "figure",
            "id": "图1",
            "title": "高铁两期土方四类误差成因与tin-earthwork双端软件模块架构",
            "path": "fig1_rework_arch.png",
            "width_cm": 14.4,
        },
        {
            "type": "p",
            "text": (
                "在实际两期收方内业处理中，测量人员通过桌面工作站（tin_earthwork_cass）按四步流程完成算量与复核（加州高铁CP1美利坚大道立交两工况实机运行界面见图2）："
                "（1）两期数据载入与拓扑检核：导入前期原地面测点、后期基准配准后竣工测点及凹多边形收方边界，自动检出重号点、界外点与多边形自交线段；"
                "（2）快速构网与零填挖线剖分：触发算量后，C++20内核在工况1A（西引道狭长变宽路堤与两侧排水沟，1 109个测点、32个边界顶点）耗时0.1 ms生成1 707个有效约束三角形（含191个跨零混合单元），输出总挖方5 199.12 m³、总填方57 042.29 m³、净方−51 843.17 m³、有效面积25 192.25 m²（离散测点顶点最大挖深1.42 m、最大填高10.38 m，计算面积与多边形解析面积差值小于10⁻¹⁰ m²，图2a）；"
                "在工况1B（全线跨线立交与北侧取土滞洪坑联合区，2 363个测点、66个边界顶点）耗时0.2 ms生成3 563个有效约束三角形（含510个跨零混合单元），输出总挖方143 282.65 m³、总填方123 729.54 m³、净方+19 553.11 m³、有效面积85 074.94 m²（127.61亩），右侧面板同步给出离散测点最大挖深8.03 m、最大填高10.49 m的八级深度直方图与逐三角形明细（图2b）；"
                "（3）同图多法交叉复核：支持通过工具栏或CAD命令行（LIGHT、3D、GRID、PROFILE、UNCERT等快捷指令）一键叠加规则方格网、提取任意纵横断面及切换三维填挖视图；"
                "（4）工程图纸导出与批处理核验：导出R12 DXF三角网及零线图、CASS DAT点表与逐单元计算明细；命令行端（tin_earthwork_cli）链接同一C++20静态库处理数十万点级机载激光雷达数据。"
                "双端独立比对表明，C++20内核与Python双精度参考实现在工况1A、1B上的挖方和填方绝对差值均不超过3.1×10⁻⁷ m³（相对差异小于2.6×10⁻⁹%），有效面积与多边形边界理论面积之差小于4.4×10⁻¹¹ m²。"
            ),
        },
        {
            "type": "figure",
            "id": "图2",
            "title": "桌面工作站（tin_earthwork_cass）在加州高铁CP1两期工况的实机运行界面",
            "path": "fig2_rework_ui.png",
            "width_cm": 13.8,
        },

        {"type": "h2", "text": "2.2 大坐标三级自适应谓词、凹边界裁剪与跨零线解析剖分"},
        {
            "type": "p",
            "text": (
                "为避免百万米级投影坐标下的浮点尾数消减，C++20内核先按测区包围盒尺度将平面坐标平移缩放至局部无量纲区间，并采用偏置随机插入顺序（BRIO）与希尔伯特（Hilbert）空间填充曲线重排点序以提高缓存命中率[15-17]。"
                "对Delaunay构网核心的二维定向谓词（orient2d）与四次齐次空外接圆谓词（incircle），构建“IEEE-754双精度快速过滤 → 106位双双精度（Double-Double）硬件乘加（FMA）扩展 → 栈上定长数组Shewchuk精确浮点展开”三级自适应判号流程[13-14]：对归一化三角形三顶点平面坐标a = (a_x, a_y)、b = (b_x, b_y)、c = (c_x, c_y)，常规点集直接计算双精度有向面积行列式D(a, b, c)（式(1)），仅当|D|落入动态浮点舍入误差界内时逐级转入双双精度与定长精确展开求号。构网完成后，利用简单多边形凸耳内对角线定理构造严格内点，结合精确谓词守护的射线奇偶法则剔除凹边界外侧跨接三角形[12,18]。"
            ),
        },
        {
            "type": "eq",
            "num": "(1)",
            "html": "<i>D</i>(<i>a</i>,<i>b</i>,<i>c</i>) = (<i>b</i><sub><i>x</i></sub> &minus; <i>a</i><sub><i>x</i></sub>)(<i>c</i><sub><i>y</i></sub> &minus; <i>a</i><sub><i>y</i></sub>) &minus; (<i>b</i><sub><i>y</i></sub> &minus; <i>a</i><sub><i>y</i></sub>)(<i>c</i><sub><i>x</i></sub> &minus; <i>a</i><sub><i>x</i></sub>)",
        },
        {
            "type": "p",
            "text": (
                "在基准配准后的单个三角形单元内采用分片线性高差插值时，设单元平面面积为A，三顶点有符号高差为d₁、d₂、d₃（规定开挖为正、填筑为负），则单元有符号净方量S严格等于面积与三顶点高差均值之积（式(2)）[9]。"
                "对于三顶点异号的跨零混合三角形，若直接按单元均高S/A定性整单元挖填，由凸函数Jensen不等式max(S/A, 0)·A ≤ V₊可知必然抵消部分挖方与填方。"
                "软件沿两条异号边按线性截距比精确找出零填挖线交点，将混合单元分割为单侧锥体与异侧楔体：设异号顶点高差绝对值为正实数p、q、r > 0，一正两负（+p，−q，−r）按式(3)解析求取，一负两正（−r，+p，+q）按式(4)解析求取（当某顶点恰落于零面即d_k = 0时，自动退化为单侧子三角形或同号棱柱公式），全网汇总采用Neumaier补偿分块求和以抑制大体量三角形累加舍入误差："
            ),
        },
        {
            "type": "eq",
            "num": "(2)",
            "html": "<i>S</i> = <i>V</i><sub>+</sub> &minus; <i>V</i><sub>&minus;</sub> = " + fraction("<i>A</i>", "3") + "(<i>d</i><sub>1</sub> + <i>d</i><sub>2</sub> + <i>d</i><sub>3</sub>)",
        },
        {
            "type": "eq",
            "num": "(3)",
            "html": (
                "<i>V</i><sub>+</sub> = "
                + fraction("<i>A</i><i>p</i><sup>3</sup>", "3(<i>p</i> + <i>q</i>)(<i>p</i> + <i>r</i>)")
                + ",&ensp;<i>V</i><sub>&minus;</sub> = <i>V</i><sub>+</sub> &minus; <i>S</i>"
            ),
        },
        {
            "type": "eq",
            "num": "(4)",
            "html": (
                "<i>V</i><sub>&minus;</sub> = "
                + fraction("<i>A</i><i>r</i><sup>3</sup>", "3(<i>r</i> + <i>p</i>)(<i>r</i> + <i>q</i>)")
                + ",&ensp;<i>V</i><sub>+</sub> = <i>S</i> + <i>V</i><sub>&minus;</sub>"
            ),
        },
        {
            "type": "p",
            "text": (
                "作为对照，现场普遍使用的独立规则方格网法按固定步长Δs在有效方格集Ω_grid（格心落入收方域Ω的裁剪方格集或未裁剪外接整格集）上布设正交网格，由原始离散测点按k邻近反距离平方加权（IDW，k = 4、p = 2，距离分母含10⁻¹² m²防零除项）[19]独立插值各方格c四个角点q_{c,r}（r = 1,…,4）的高差ĥ_IDW(q_{c,r})，再取四角均高h̄_c计算整格挖填量（式(5)）。"
                "对比式(3)～式(5)可知，在地形平缓且无跨零转换的主体填挖区，细步长方格网与TIN结果理应接近；但在陡坎窄沟、跨零过渡带及斜向凹边界处，式(5)同时引入了IDW重采样平滑、四角均高正负抵消与正交网格锯齿三项偏差。"
            ),
        },
        {
            "type": "eq",
            "num": "(5)",
            "html": (
                "<i>V</i><sub>+,grid</sub> = &Delta;<i>s</i><sup>2</sup> &Sigma;<sub><i>c</i>&isin;&Omega;<sub>grid</sub></sub> max(<span class=\"bar\"><i>h</i></span><sub><i>c</i></sub>, 0),&ensp;"
                "<span class=\"bar\"><i>h</i></span><sub><i>c</i></sub> = "
                + fraction("1", "4")
                + "&Sigma;<sub><i>r</i>=1</sub><sup>4</sup> <span class=\"hat\"><i>h</i></span><sub>IDW</sub>(<i>q</i><sub><i>c</i>,<i>r</i></sub>)"
            ),
        },

        {"type": "h2", "text": "2.3 两期基准配准、空间相关误差传递与点云容差抽稀"},
        {
            "type": "p",
            "text": (
                "在跨期两期土方收方中，记施工前第一期高程为z₁(x, y)、竣工后第二期原始高程为z₂(x, y)。若两期之间存在区域地面沉降或起算基准差异δ_datum而未予改正，净方量将产生ΔV_net = A·δ_datum的系统偏置。"
                "为此，软件先提取施工扰动区外围稳定硬质地表与未扰动农田像元（或外围稳定水准控制点）集合Ω_stable，按式(6)求取稳健中位数垂向偏置δ_datum及归一化中位绝对偏差（NMAD = 1.482 6×MAD）并完成配准改正[20-22]："
            ),
        },
        {
            "type": "eq",
            "num": "(6)",
            "html": (
                "&delta;<sub>datum</sub> = median<sub><i>x</i>&isin;&Omega;<sub>stable</sub></sub>[<i>z</i><sub>2</sub>(<i>x</i>) &minus; <i>z</i><sub>1</sub>(<i>x</i>)]<br/>"
                "<i>h</i>(<i>x</i>) = <i>z</i><sub>1</sub>(<i>x</i>) &minus; [<i>z</i><sub>2</sub>(<i>x</i>) &minus; &delta;<sub>datum</sub>]"
            ),
        },
        {
            "type": "p",
            "text": (
                "针对外业RTK高程观测误差的空间相关性（对流层残余延迟与基站起算波动），设两测点xᵢ、xⱼ间距离为r_{ij}、高程中误差为σ_z、空间相关长度为L_c，采用指数核协方差C_{ij} = σ_z² exp(−r_{ij}/L_c)建模；在单个三角形T内，任意点x处线性插值高差方差σ_T²(x)由三维重心坐标列向量λ(x)与三顶点协方差矩阵Σ_T按式(7)传递。"
                "针对无人机与机载激光雷达大体量裸地点云[23-24]，采用分批贪心容差抽稀算法：从点集P的平面凸包顶点起步构建初始三角网K，每轮在各超差三角形内补入高程残差最大的原始点并局部更新网格，直至保留子集K的分片线性插值曲面I_K z对全集P满足式(8)逐点最大残差约束τ："
            ),
        },
        {
            "type": "eq",
            "num": "(7)",
            "html": (
                "<i>C</i><sub><i>ij</i></sub> = &sigma;<sub><i>z</i></sub><sup>2</sup> exp(&minus;<i>r</i><sub><i>ij</i></sub> / <i>L</i><sub><i>c</i></sub>),&ensp;"
                "&sigma;<sub><i>T</i></sub><sup>2</sup>(<i>x</i>) = <b>&lambda;</b>(<i>x</i>)<sup>T</sup><b>&Sigma;</b><sub><i>T</i></sub><b>&lambda;</b>(<i>x</i>)"
            ),
        },
        {
            "type": "eq",
            "num": "(8)",
            "html": "<i>R</i>(<i>K</i>) = max<sub><i>i</i>&isin;<i>P</i></sub> |<i>z</i><sub><i>i</i></sub> &minus; <i>I</i><sub><i>K</i></sub><i>z</i>(<i>x</i><sub><i>i</i></sub>)| &le; &tau;",
        },

        {"type": "h1", "text": "3 加州高铁两期实测数据与规则方格网精度对比"},
        {"type": "h2", "text": "3.1 东美利坚大道立交两期 1 m DEM、基准配准与工况划分"},
        {
            "type": "p",
            "text": (
                "本文全部精度对比与性能试验统一采用USGS 3DEP公开的同一图幅（x25y407，NAD83 / UTM 11N，EPSG:26911，NAVD88高程基准，DOI: 10.5066/P13LJKFS）前后两期1 m裸地激光雷达DEM[25-26]："
                "第一期为2019年施工前扫描成果CA_FEMAR9Fresno_2019_D20（2021年11月发布），第二期为2021年竣工后扫描成果CA_SanJoaquin_2021_A21（2024年1月发布）。"
                "工点位于美国加州弗雷斯诺县（36.663°N，119.748°W）加州高速铁路（CAHSR）CP1标段东美利坚大道（East American Avenue）跨BNSF铁路与高铁双线立交（2019—2020年集中完成路堤填筑与取土坑开挖，2020年11月通车，完整处于两期扫描时间窗内）。"
                "截取1 060 m × 620 m范围（共657 200个1 m有效像元，无缺失空洞），按式(6)对施工区外围295 857个稳定道路与未扰动农田像元进行基准核验，测得两期原始中位数垂向偏移δ_datum = −80.86 mm（均值−77.38 mm，MAD = 26.63 mm，NMAD = 39.48 mm，RMSE = 60.90 mm），与圣华金河谷弗雷斯诺段年均约30～40 mm的区域地面沉降量级一致。"
            ),
        },
        {
            "type": "p",
            "text": (
                "改正−80.86 mm系统基准偏移后，沿真实两期施工变形界线（|h| > 0.25 m）提取两类非凸工程收方域（图3a、图3b）："
                "（1）工况1A（西引道狭长变宽路堤与两侧排水边沟，Ω_1A）：全长约305 m，宽度由西端坡脚约15 m渐扩至西桥台处逾110 m，有效面积25 192.25 m²，凸包超额面积+20.15%；1 m连续DEM全像元中部梯形路堤最高填筑+11.07 m，南北两侧紧邻全像元最大挖深1.44 m、宽约3～6 m的狭长排水边沟，挖方面积占比38.72%；"
                "（2）工况1B（全线跨线立交与北侧取土滞洪坑联合区，Ω_1B）：涵盖西引道、既有BNSF/高铁跨线桥46 m宽凹口通道、东引道高路堤（全像元最高填筑+10.60 m）及紧邻北侧的阶梯状取土滞洪深坑（全像元最深开挖−8.06 m），有效面积85 074.94 m²，凸包超额面积+35.74%（外溢30 402.8 m²），挖方面积占比60.07%，整体接近填挖平衡（南北典型剖面A—A'见图3b）。"
                "采用凹多边形精确裁剪的0.10 m步长2×2高斯—勒让德求积作为连续参照值（与0.20 m步长求积核对，两工况各分量差值均小于0.008 m³，相对差异小于1.6×10⁻⁵%），求得工况1A参照挖/填/净方为5 796.54 / 58 126.68 / −52 330.14 m³，工况1B为146 257.80 / 125 550.35 / +20 707.45 m³（工况1B净方相对误差按挖填总量271 808.15 m³归一化）。"
            ),
        },
        {
            "type": "figure",
            "id": "图3",
            "title": "加州高铁CP1美利坚大道立交2019—2021两期高差、南北剖面A—A'及约束TIN与10 m方格网离散对比",
            "path": "fig3_rework_site_anatomy.png",
            "width_cm": 14.4,
        },

        {"type": "h2", "text": "3.2 同源测点整体精度与三类地貌分区误差拆解"},
        {
            "type": "p",
            "text": (
                "图3c展示了东引道高路堤—零填挖线—北侧取土坑过渡带的局部网格叠置关系：约束零线TIN以实测点为直接节点贴合46 m跨线通道凹口，并在每个跨零混合单元内沿边截距分割出连续红色零线；10 m独立规则方格网则在斜向坡脚与深坑折角处出现边界锯齿（橙色斜线外溢与浅橙漏算），且在跨零方格内将路堤填高与边沟/深坑挖深按四角均高相互抵消。"
                "在相同实测点输入（工况1A为600个内点+2 m边口点共1 109点；工况1B为1 200个内点+2 m边口点共2 363点）下，表2汇总了约束零线TIN与独立2.0～20.0 m规则方格网、未裁剪外接方格网、10～50 m横断面法及借TIN面0.5 m校核口径的整体精度对比；表3上半部分与图4a进一步将工况1B拆解为“平缓路堤顶与坑底主体区”“高路堤陡坡与深坑台阶区”“零线过渡、边沟与凹边界带”三类地貌分区，定量定位两类方法的真实差异来源。"
            ),
        },
        {
            "type": "table",
            "id": "表2",
            "title": "加州高铁CP1两期土方同源测点静态算量对比（约束TIN、独立规则方格网与横断面法）",
            "headers": [
                "计算方法",
                "工况1A 挖/填/净方\n（m³）",
                "工况1A误差\n（%）",
                "工况1B 挖/填/净方\n（m³）",
                "工况1B误差\n（%）",
            ],
            "rows": t2_rows,
            "note": (
                "注：误差列依次为挖方/填方/净方相对0.10 m连续高斯参照值的绝对相对误差（工况1B净方误差按挖填总量271 808.2 m³归一化）；"
                "“独立方格网”由原始离散测点按式(5)独立四角IDW（k=4、p=2）计算；*“借TIN面0.5 m校核”系先构TIN再于其上采高，仅作口径对照。"
            ),
        },
        {
            "type": "p",
            "text": (
                "结合表2、表3上半部分与图4a可以得出三点具体认识："
                "（1）在地形平缓的主体填挖区，细步长方格网与约束TIN精度接近，但在复杂过渡带差距迅速拉大：如表3所示，在占工况1B总方量50.3%的“平缓路堤顶与坑底主体区”（|h| ≥ 1.0 m且坡度平缓），2 m与5 m独立方格网的分区体积误差分别为2.21%与3.11%，与约束零线TIN（1.82%）相差不大；在占总方量42.5%的“高路堤陡坡与深坑台阶区”，5 m与10 m方格网因IDW平滑坡肩使误差升至3.66%与5.61%（约束TIN为1.94%）；而在占工点面积39.9%的“零线过渡、边沟与凹边界带”，受四角均高跨零抵消与斜边界正交锯齿共同影响，2、5、10、20 m独立方格网分区误差分别达18.60%、17.06%、19.44%与73.55%，为约束零线TIN（7.50%）的2.3～9.8倍。"
                "（2）窄排水边沟与未裁剪外接方格对格距尤为敏感：在工况1A两侧宽仅3～6 m的狭长排水边沟上，约束零线TIN挖方误差为10.31%（未剖分均高TIN因191个混合单元抵消增至12.21%），而独立2、5、10、20 m方格网挖方误差分别达14.39%、18.54%、29.95%与66.94%；若不作边界裁剪直接取外接整格，5 m与10 m方格网使工况1A计算面积多出12.0%与22.7%，净方误差扩大至2.91%与4.11%。"
                "（3）评测口径与纯内点实操核验：表2末行“借TIN面0.5 m校核”误差（2.04% / 1.45% / 0.43%）与约束TIN（2.03% / 1.45% / 0.42%）几乎一致，说明先构TIN再采高无法评估独立方格网的真实重采样误差；在仅提供内部测点（工况1B 1 200点）条件下，软件k=12 IDW边口结合约束TIN挖/填误差为0.70% / 1.15%，同样优于独立10 m（填方3.41%）与20 m（挖方8.24%、填方5.38%）方格网。"
            ),
        },
        {
            "type": "table",
            "id": "表3",
            "title": "工况1B三类地貌分区体积误差拆解（%）",
            "headers": [
                "地貌分区名称",
                "分区面积\n（m² / 占比）",
                "分区挖填总方量\n（m³）",
                "约束零线\nTIN",
                "独立方格\n2 m",
                "独立方格\n5 m",
                "独立方格\n10 m",
                "独立方格\n20 m",
            ],
            "rows": t3_zone_rows,
            "note": "注：以0.5 m加密子网格按高差幅值|h|、坡度|∇h|与距边界距离划分三区；分区误差为(|ΔV+|+|ΔV−|)/(V++V−)×100%。",
        },
        {
            "type": "figure",
            "id": "图4",
            "title": "加州高铁CP1地貌分区误差拆解与不同外业布点策略下的多密度收敛对比",
            "path": "fig4_rework_grid_zones_conv.png",
            "width_cm": 14.4,
        },

        {"type": "h2", "text": "3.3 特征优先布点效率与固定方格网离散误差下限"},
        {
            "type": "p",
            "text": (
                "为评估外业测量布点策略与内业算量方法的配合效益，在工况1B（85 074.94 m²）内将内部测点数N由200逐步加密至3 200（名义间距h = √(A/N)由20.62 m缩至5.16 m，每档5组独立随机种子），对比“坡肩沟底特征加密 + 约束零线TIN”（55%基础分层点配合45%高残差坡肩/沟底特征加密点，模拟现场测量工优先采集地形特征线作业）与“均匀分层布点”下各算量方法的挖填平均相对误差（表4、图4b）。"
                "试验表明：均匀分层布点下，约束零线TIN误差由6.56%单调降至0.68%（幂律收敛阶α = 1.69，R² = 0.990）；引入坡肩沟底特征加密后，约束零线TIN在仅用800个内点（名义间距10.31 m）时误差已降至1.30%，与1 600个均匀内点（1.21%）相当，外业采点工作量减少约50%，至3 200点时进一步降至0.24%。"
                "反观独立5、10、20 m规则方格网，随格距增大收敛阶依次退化至1.43、1.11与0.59，在3 200点高密度下仍分别停滞于1.90%、3.10%与7.80%（均劣于800点特征加密TIN的1.30%），表明固定粗步长方格网的边界锯齿与四角均高偏差无法单靠加密外业测点消除；25 m横断面法则在1 600点增至3 200点时由1.53%回弹至1.65%。"
            ),
        },
        {
            "type": "table",
            "id": "表4",
            "title": "工况1B不同布点密度（N = 200～3 200）下各方法挖填平均相对误差对比（%）",
            "headers": [
                "内点数\nN",
                "名义间距\nh / m",
                "特征加密\n+约束TIN",
                "均匀分层\n+约束TIN",
                "均匀分层\n未剖分TIN",
                "独立方格\n2 m",
                "独立方格\n5 m",
                "独立方格\n10 m",
                "独立方格\n20 m",
                "横断面\n25 m",
            ],
            "rows": t3b_conv_rows,
            "note": "注：各档均为5组随机种子在工况1B上的挖、填方绝对相对误差均值；“特征加密+约束TIN”与其余各列保持完全相同的总内点数N。",
        },

        {"type": "h1", "text": "4 同源大坐标数值稳定性、跨期基准误差与点云抽稀试验"},
        {"type": "h2", "text": "4.1 加州高铁工点大坐标谓词判号与 60 万点级构网性能"},
        {
            "type": "p",
            "text": (
                "直接在加州高铁CP1工点实测UTM 11N坐标范围（E ≈ 2.542×10⁵ m，N ≈ 4.061×10⁶ m）内生成10⁻³～10⁻¹³ m共6个近共线扰动档位（每档2 000组测试三元组，含500组二进制格点近平行退化三元组，以Python有理数精确行列式符号为基准），检验四类定向谓词的判号稳定性（图5a）。"
                "未平移全局鞋带展开式在扰动ε = 10⁻⁷ m时即出现51.10%符号误判，ε ≤ 10⁻⁹ m时误判率达77.05%～78.55%；常规差向量行列式与质心平移双精度在ε = 10⁻¹¹～10⁻¹³ m档位仍分别出现24.75%～24.85%与5.40%～5.70%误判；"
                "本软件三级自适应精确谓词在6个档位共12 000组测试三元组中均未出现误判（误判组数0 / 12 000），单次判号平均耗时1.76～3.03 ns。"
            ),
        },
        {
            "type": "figure",
            "id": "图5",
            "title": "加州高铁CP1实测坐标量级定向谓词误判率与60万点实测裸地点云C++20构网性能对比",
            "path": "fig5_rework_cahsr_kernel.png",
            "width_cm": 14.4,
        },
        {
            "type": "p",
            "text": (
                "在同一测试主机（Apple M4 arm64十核处理器、16 GB内存、macOS平台，C++20内核采用Apple Clang 21.0以-std=c++20 -O3 -ffp-contract=off编译，Python 3.13 / SciPy 1.18）上，直接从加州高铁CP1工点2021年657 200个1 m实测裸地激光雷达像元中无放回抽取1 000～600 000点二进制坐标流，对比自研C++20专用二维构网内核与工程脚本常用基线SciPy/Qhull[27]（含Python封装与通用高维凸包结构开销）的构网耗时与峰值常驻内存（表5、图5b）。"
                "C++20内核在10万实测点下中位耗时23.43 ms（较Qhull的685.61 ms快29.3倍），在60万实测点（生成1 199 784个三角形）下中位耗时132.69 ms、峰值内存仅70.3 MB，较SciPy/Qhull（5 913.07 ms、1 135.8 MB）提速44.6倍、内存占用降低16.2倍，凸包总面积相对差异均在0.5 ppm以内；在60万点预构网格上执行4线程并行方量归约耗时由单线程35.95 ms缩短至28.05 ms，分块确定性Neumaier归约保证了多线程结果与单线程一致。"
            ),
        },
        {
            "type": "table",
            "id": "表5",
            "title": "加州高铁CP1实测激光雷达点云（1 000～600 000点）C++20内核与SciPy/Qhull构网对比",
            "headers": [
                "实测点规模\nN / 个",
                "C++20中位耗时\n（IQR）/ ms",
                "Qhull中位耗时\n（IQR）/ ms",
                "加速比",
                "峰值内存 C++ / Qhull\n（MB）",
                "面积差异\n（ppm）",
            ],
            "rows": t4_rows,
            "note": "注：点集直接抽自加州高铁CP1 2021年实测1 m裸地DEM；各规模独立进程执行1次预热+3次正式计时取中位数与四分位距（IQR）；1 ppm = 10⁻⁴%。",
        },

        {"type": "h2", "text": "4.2 跨期基准偏置、RTK空间相关误差与 20 万点机载点云抽稀"},
        {
            "type": "p",
            "text": (
                "在加州高铁工况1B（85 074.94 m²、1 200个内点）上开展300次蒙特卡洛高程误差传递试验，对比独立随机白噪声、指数协方差空间相关噪声（式(7)，相关长度L_c = 20、50、100 m）、+2～+10 mm全局基准偏移以及本工点实测−80.86 mm未改正沉降/基准偏置的影响（表6、图6a、图6b），并对工点2021年实测裸地DEM抽取的3组200 000点子云开展式(8)容差抽稀与等点数规则格网抽稀对比（表7、图6c）。"
            ),
        },
        {
            "type": "table",
            "id": "表6",
            "title": "加州高铁工况1B下RTK随机误差、空间相关性与跨期高程基准偏置的土方传递统计",
            "headers": [
                "误差类型",
                "高程幅值\n（mm）",
                "相关长度\nL_c / m",
                "挖/填/净方均值\n（m³）",
                "挖/填/净方标准差\n（m³）",
            ],
            "rows": t5_rows,
            "note": "注：随机与空间相关工况各执行300次蒙特卡洛仿真并经k=12 IDW传递至边界节点；全局基准偏移及未改正实测沉降差为确定性系统偏置。",
        },
        {
            "type": "figure",
            "id": "图6",
            "title": "加州高铁CP1空间相关误差传递、外围29.6万稳定像元基准配准分布与20万点裸地点云抽稀对比",
            "path": "fig6_rework_datum_thinning.png",
            "width_cm": 14.4,
        },
        {
            "type": "p",
            "text": (
                "综合表6、表7与图6结果可见："
                "（1）跨期高程基准未配准是两期净方收方最主要的系统误差源，空间相关噪声次之：当RTK高程中误差为10 mm时，独立白噪声引起的净方标准差仅为23.96 m³；当误差在L_c = 100 m尺度上空间相关时，净方标准差增大18.8倍至450.81 m³（σ_z = 4 mm时增大18.0倍至186.71 m³）。相比之下，+2、+5、+10 mm全局基准偏移即产生+171、+426与+851 m³确定性净方偏差；"
                f"若未通过外围295 857个稳定像元（图6b）检出并改正−80.86 mm沉降与基准偏置，工况1B净方将由19 558 m³增至26 438 m³，引入+{d81_net:,.0f} m³（占参照净方的+{d81_pct:.1f}%）的系统偏差，约为10 mm独立RTK随机噪声标准差的287倍。".replace(",", " ")
                + "（2）大体量机载点云自适应容差抽稀显著优于等点数规则格网抽稀：如表7与图6c所示，在容差τ = 0.08、0.15、0.30 m下，自适应贪心TIN分别仅保留原始20万点的15.50%、7.36%与3.18%，全点云逐点最大高程残差即控制在0.087、0.150与0.300 m，挖填方量相对全点云偏差为0.05%/0.01%、0.13%/0.12%与0.54%/0.09%；而在相同保留点数下，规则格网因按固定步长舍弃了路堤坡肩与深坑台阶特征点，全点云最大高程残差达4.315、5.060与5.298 m（为自适应TIN的17.7～49.6倍）。"
            ),
        },
        {
            "type": "table",
            "id": "表7",
            "title": "加州高铁CP1 20万点实测裸地激光雷达点云等点数抽稀精度对比（3组均值）",
            "headers": [
                "高程容差\nτ / m",
                "抽稀方法",
                "保留点数\n（保留率）",
                "相对全点云挖/填\n偏差（%）",
                "抽稀耗时\n（s）",
                "全点云最大\n残差（m）",
                "最大残差\n倍数",
            ],
            "rows": t6_rows,
            "note": "注：3组随机种子各从加州高铁2021年657 200个有效裸地像元中抽取200 000点+4角点；规则格网通过二分调参严格匹配与自适应TIN相同的保留点数。",
        },
        {
            "type": "p",
            "text": (
                "USGS 3DEP公开1 m裸地激光雷达DEM完整记录了加州高铁CP1跨线立交与取土深坑的两期宏观地形演变，但裸地滤波已剔除跨线桥上部梁体与既有铁路轨面细节，且1 m格距对厘米级道床表层微起伏有一定平滑。结合上述实证规律，铁路施工测量班组在现场应用本软件开展两期收方时，宜执行三步作业规程：一是每期施测前联测施工区外围稳定水准控制点或硬质未扰动地表，先行检核并改正跨期垂向基准偏置；二是外业按“基础均匀控面 + 坡肩、坡脚、边沟底及桥台挡墙凹口特征线加密”采点，并在软件内启用凹边界裁剪与跨零线解析剖分；三是对无人机或机载激光雷达大体量点云采用受控容差贪心抽稀替代固定步长格网抽稀，在压缩85%～97%数据量的同时保留陡坎与窄沟几何特征。"
            ),
        },

        {"type": "h1", "text": "5 结论"},
        {
            "type": "p",
            "text": (
                "（1）研制了双端共享C++20计算内核的约束TIN土方软件tin-earthwork，并在美国加州高铁CP1东美利坚大道立交2019—2021年两期1 m实测激光雷达DEM（657 200像元）上完成了全流程同源验证。桌面工作站在工况1A（25 192.25 m²）与工况1B（85 074.94 m²）上构网与零线剖分耗时分别为0.1 ms与0.2 ms，计算面积与多边形边界理论面积之差小于10⁻¹⁰ m²，与独立双精度参考实现的方量差值不超过3.1×10⁻⁷ m³。"
            ),
        },
        {
            "type": "p",
            "text": (
                "（2）地貌分区拆解与同源测点对比澄清了约束零线TIN与独立规则方格网的适用差异：在占工况1B总方量50.3%的平缓路堤顶与坑底主体区，2 m、5 m独立方格网误差（2.21%、3.11%）与约束零线TIN（1.82%）较为接近；但在零线过渡与凹边界带（占面积39.9%）及工况1A宽3～6 m的狭长排水边沟上，独立2～20 m方格网受IDW重采样削峰、四角均高抵消与斜边锯齿影响，误差达14.39%～73.55%（约束TIN为7.50%～10.31%），工况1B整体20 m方格网净方误差（4.22%）约为约束TIN（0.42%）的10.0倍。坡肩沟底特征加密结合约束TIN仅用800个内点即可将工况1B误差降至1.30%，较均匀布点减少约50%外业测点，并优于3 200点高密度下的5～20 m规则方格网（停滞于1.90%～7.80%）。"
            ),
        },
        {
            "type": "p",
            "text": (
                "（3）在加州高铁CP1工点实测UTM 11N百万米坐标量级下，包围盒归一化结合三级自适应精确谓词在6档共12 000组近共线与退化格点测试中未出现符号误判（单次调用1.76～3.03 ns，未平移全局鞋带式误判率达78.55%）；在该工点60万实测激光雷达点上，C++20内核构网中位耗时132.69 ms、峰值内存70.3 MB，较SciPy/Qhull提速44.6倍、内存占用降低16.2倍，4线程并行方量归约耗时28.05 ms。"
            ),
        },
        {
            "type": "p",
            "text": (
                "（4）跨期垂向基准未配准是两期土方净方计量的首要系统误差源：本工点若未利用外围295 857个稳定像元检出并改正−80.86 mm沉降与基准偏置，工况1B净方将多计+6 880 m³（+33.2%），约为10 mm独立RTK随机噪声标准差（23.96 m³）的287倍，而L_c = 100 m空间相关噪声使净方标准差增大18.8倍；在20万点实测裸地点云抽稀中，自适应贪心TIN保留3.18%～15.50%测点即可将全点云最大高程残差控制在0.087～0.300 m，较等点数规则格网抽稀降低17.7～49.6倍。"
            ),
        },
    ]

    return {"meta": meta, "sections": sections, "refs": STANDARD_REFS}


# Reuse clean OOXML writer from build_paper_cahsr_first_principles with updated table widths & assertions
SUBSCRIPT = str.maketrans("₀₁₂₃₄₅₆₇₈₉ᵢⱼ₊₋", "0123456789ij+−")
SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻·ᵖ⁽ᵏ⁾", "0123456789−.p(k)")
SUB_RUN = r"[₀₁₂₃₄₅₆₇₈₉ᵢⱼ₊₋]+"
SUP_RUN = r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁻ᵖ⁽ᵏ⁾]+(?:·[⁰¹²³⁴⁵⁶⁷⁸⁹]+)*"

_NOBREAK_TOKENS = (
    "C++20", "tin-earthwork", "tin_earthwork_cass", "tin_earthwork_cli",
    "libtin_earthwork_core", "106-bit", "Double-Double", "IEEE-754",
    "BRIO+Hilbert", "EPSG:26911", "TB 10414—2018", "TB 10101—2018", "GB 50026—2020",
    "CA_FEMAR9Fresno_2019_D20", "CA_SanJoaquin_2021_A21",
)


def protect_thousands_nbsp(text: str) -> str:
    text = re.sub(r"(?<=\d) (?=\d{3}(?!\d))", "\u00a0", text)
    return re.sub(r"\d+(?:\u00a0\d{3})+(?:\.\d+)?", lambda m: "\u2060".join(m.group(0)), text)


def protect_nobreak_docx(text: str) -> str:
    text = protect_thousands_nbsp(text)
    wj = "\u2060"
    for tok in _NOBREAK_TOKENS:
        if tok in text:
            protected = tok.replace(" ", "\u00a0")
            for sep in ("+", "-", "—", "～", ":"):
                protected = protected.replace(sep, f"{wj}{sep}{wj}")
            text = text.replace(tok, protected)
    text = re.sub(
        r"([\d⁰¹²³⁴⁵⁶⁷⁸⁹%]) (mm|cm|km|ms|ns|MB|GB|ppm|m³|m²|亩|m(?![A-Za-z]))",
        lambda m: f"{m.group(1)}{wj}\u00a0{wj}{m.group(2)}",
        text,
    )
    return text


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
        r"(h\u0302_IDW|h\u0304_c|h\u0302|h\u0304|\[\d+(?:[\-,—]\d+)*\]|"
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
        out.append(f'<w:r>{rpr}<w:t xml:space="preserve">{xml_esc(val)}</w:t></w:r>')

    for index, tok in enumerate(tokens):
        if not tok:
            continue
        if index % 2 == 0:
            emit(tok, bold=base_bold)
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
        elif format_citations and re.fullmatch(r"\[\d+(?:[\-,—]\d+)*\]", tok):
            emit(tok, bold=base_bold, vert="superscript", sz=max(14, size_hp - 4))
        elif "^{" in tok and tok.endswith("}"):
            bp, sp = tok.split("^{", 1)
            emit(bp, bold=base_bold, italic=(bp not in ("ℝ", "∑", "Σ", "Ω")))
            emit(sp[:-1].replace("-", "−"), bold=base_bold, vert="superscript", sz=max(14, size_hp - 4))
        elif "_" in tok:
            bp, sp = tok.split("_", 1)
            bp = bp.strip()
            emit(bp, bold=base_bold, italic=(bp not in ("det", "ℝ", "∑", "Σ", "Ω")))
            emit(sp.strip("{}").replace("-", "−"), bold=base_bold, vert="subscript", sz=max(14, size_hp - 4))
        else:
            emit(tok, bold=base_bold)
    return "".join(out)


def make_para(
    runs_xml: str, *, align: str = "both", first_line_chars: int = 0, first_line_twips: int = 0,
    left_twips: int = 0, hanging_twips: int = 0, before_twips: int = 0, after_twips: int = 0,
    line: int = 360, line_rule: str = "auto", keep_next: bool = False, keep_lines: bool = False,
) -> str:
    ppr = ["<w:pPr>"]
    if keep_next:
        ppr.append("<w:keepNext/>")
    if keep_lines:
        ppr.append("<w:keepLines/>")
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
    ppr.append(f'<w:jc w:val="{align}"/></w:pPr>')
    return f"<w:p>{''.join(ppr)}{runs_xml}</w:p>"


def word_math(node: ET.Element, *, italic: bool = False, bold: bool = False, sz: int = 22) -> str:
    def _emit_run(tok: str) -> str:
        m_rpr = '<m:rPr><m:sty m:val="b"/></m:rPr>' if bold else ('<m:rPr><m:nor/></m:rPr>' if (not italic and re.fullmatch(r"[A-Za-z]+", tok)) else "")
        return f'<m:r>{m_rpr}<w:rPr><w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/></w:rPr><m:t xml:space="preserve">{xml_esc(tok)}</m:t></m:r>'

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
                parts.append(f"<m:{name}><m:e>{base}</m:e><m:{child.tag}>{word_math(child, italic=italic, bold=bold, sz=sz)}</m:{child.tag}></m:{name}>")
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
        node = ET.fromstring("<math>" + html.unescape(ln).replace("\u2002", "   ") + "</math>")
        math_xml = '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">' + word_math(node, sz=22) + "</m:oMath>"
        eq_paras.append(f'<w:p><w:pPr><w:snapToGrid w:val="0"/><w:spacing w:before="30" w:after="30" w:line="270" w:lineRule="auto"/><w:jc w:val="center"/></w:pPr>{math_xml}</w:p>')
    r_eq = "".join(eq_paras)
    r_num = make_runs(eq_num, font_zh="宋体", font_en="Times New Roman", size_hp=24)
    return f"""
    <w:tbl>
      <w:tblPr>
        <w:tblW w:w="{w_pad + w_eq + w_num}" w:type="dxa"/><w:tblLayout w:type="fixed"/>
        <w:tblBorders><w:top w:val="none"/><w:left w:val="none"/><w:bottom w:val="none"/><w:right w:val="none"/><w:insideH w:val="none"/><w:insideV w:val="none"/></w:tblBorders>
        <w:tblCellMar><w:top w:w="40" w:type="dxa"/><w:bottom w:w="40" w:type="dxa"/></w:tblCellMar>
      </w:tblPr>
      <w:tblGrid><w:gridCol w:w="{w_pad}"/><w:gridCol w:w="{w_eq}"/><w:gridCol w:w="{w_num}"/></w:tblGrid>
      <w:tr><w:trPr><w:cantSplit/></w:trPr>
        <w:tc><w:tcPr><w:tcW w:w="{w_pad}" w:type="dxa"/><w:vAlign w:val="center"/></w:tcPr><w:p/></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="{w_eq}" w:type="dxa"/><w:vAlign w:val="center"/></w:tcPr>{r_eq}</w:tc>
        <w:tc><w:tcPr><w:tcW w:w="{w_num}" w:type="dxa"/><w:vAlign w:val="center"/></w:tcPr>{make_para(r_num, align="right", line=260)}</w:tc>
      </w:tr>
    </w:tbl>
    """


def make_three_line_table(headers: List[str], rows: List[List[str]], tbl_id: str, has_note: bool = False) -> str:
    total_w = 8306
    if tbl_id == "表1":
        col_ws, sz_hp = [1280, 2400, 2240, 2386], 18
    elif tbl_id == "表2":
        col_ws, sz_hp = [1680, 2010, 1280, 2056, 1280], 15
    elif tbl_id == "表3":
        col_ws, sz_hp = [1940, 1340, 1120, 786, 780, 780, 780, 780], 16
    elif tbl_id == "表4":
        col_ws, sz_hp = [740, 780, 960, 920, 880, 800, 800, 810, 810, 806], 15
    elif tbl_id == "表5":
        col_ws, sz_hp = [1140, 1480, 1660, 960, 1920, 1146], 18
    elif tbl_id == "表6":
        col_ws, sz_hp = [1580, 820, 820, 2820, 2266], 17
    elif tbl_id == "表7":
        col_ws, sz_hp = [900, 1520, 1500, 1440, 920, 1020, 1006], 17
    else:
        col_ws, sz_hp = [total_w // len(headers)] * len(headers), 18
    assert sum(col_ws) == total_w, f"{tbl_id} sum {sum(col_ws)} != {total_w}"

    grid_xml = "".join(f'<w:gridCol w:w="{w}"/>' for w in col_ws)
    hdr_cells = []
    for i, h in enumerate(headers):
        paras = [make_para(make_runs(ln, size_hp=sz_hp, base_bold=True), align="center", line=225, keep_next=True) for ln in h.split("\n")]
        hdr_cells.append(
            f'<w:tc><w:tcPr><w:tcW w:w="{col_ws[i]}" w:type="dxa"/>'
            f'<w:tcBorders><w:top w:val="single" w:sz="12" w:space="0" w:color="000000"/>'
            f'<w:bottom w:val="single" w:sz="6" w:space="0" w:color="000000"/>'
            f'<w:left w:val="none"/><w:right w:val="none"/></w:tcBorders><w:vAlign w:val="center"/></w:tcPr>{"".join(paras)}</w:tc>'
        )
    trs = [f'<w:tr><w:trPr><w:tblHeader/><w:cantSplit/></w:trPr>{"".join(hdr_cells)}</w:tr>']

    for r_i, row in enumerate(rows):
        is_last = r_i == len(rows) - 1
        is_div = (tbl_id == "表2" and r_i in (4, len(rows) - 1)) or (tbl_id == "表6" and r_i == len(rows) - 1)
        is_hl = (tbl_id == "表2" and r_i in (0, 1)) or (tbl_id == "表6" and r_i == len(rows) - 1)
        row_kn = (not is_last) or has_note
        cells = []
        for c_i, val in enumerate(row):
            align = "left" if (tbl_id == "表1" or c_i == 0 or (tbl_id == "表7" and c_i == 1)) else "center"
            runs = make_runs(val, size_hp=sz_hp, base_bold=is_hl)
            top_b = '<w:top w:val="single" w:sz="4" w:space="0" w:color="888888"/>' if is_div else '<w:top w:val="none"/>'
            bot_b = '<w:bottom w:val="single" w:sz="12" w:space="0" w:color="000000"/>' if is_last else '<w:bottom w:val="none"/>'
            cells.append(
                f'<w:tc><w:tcPr><w:tcW w:w="{col_ws[c_i]}" w:type="dxa"/>'
                f'<w:tcBorders>{top_b}{bot_b}<w:left w:val="none"/><w:right w:val="none"/></w:tcBorders><w:vAlign w:val="center"/></w:tcPr>'
                f'{make_para(runs, align=align, line=220, keep_next=row_kn)}</w:tc>'
            )
        trs.append(f'<w:tr><w:trPr><w:cantSplit/></w:trPr>{"".join(cells)}</w:tr>')

    return (
        f'<w:tbl><w:tblPr><w:tblW w:w="{total_w}" w:type="dxa"/><w:jc w:val="center"/><w:tblLayout w:type="fixed"/>'
        f'<w:tblBorders><w:top w:val="single" w:sz="12" w:space="0" w:color="000000"/><w:bottom w:val="single" w:sz="12" w:space="0" w:color="000000"/>'
        f'<w:left w:val="none"/><w:right w:val="none"/><w:insideH w:val="none"/><w:insideV w:val="none"/></w:tblBorders>'
        f'<w:tblCellMar><w:top w:w="50" w:type="dxa"/><w:bottom w:w="50" w:type="dxa"/><w:left w:w="30" w:type="dxa"/><w:right w:w="30" w:type="dxa"/></w:tblCellMar>'
        f'</w:tblPr><w:tblGrid>{grid_xml}</w:tblGrid>{"".join(trs)}</w:tbl>'
    )


def make_inline_image(rid: str, docpr_id: int, name: str, png_path: Path, width_cm: float = 14.2) -> str:
    pw, ph = png_dimensions(png_path)
    cx = int(width_cm * 360000)
    cy = int(cx * (ph / pw))
    return f"""
    <w:p>
      <w:pPr><w:snapToGrid w:val="0"/><w:keepNext/><w:spacing w:before="140" w:after="60" w:line="240" w:lineRule="auto"/><w:jc w:val="center"/></w:pPr>
      <w:r><w:drawing>
        <wp:inline distT="0" distB="0" distL="0" distR="0" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">
          <wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>
          <wp:docPr id="{docpr_id}" name="{xml_esc(name)}"/>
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

    body.append(make_para(make_runs(m["title"], font_zh="方正小标宋简体", size_hp=32), align="center", after_twips=140, keep_next=True))
    author_runs = []
    for idx, (name, tp) in enumerate(m["authors"]):
        if idx > 0:
            author_runs.append(make_runs("　", font_zh="仿宋", size_hp=24))
        author_runs.append(make_runs(f"{name}（", font_zh="仿宋", size_hp=24))
        author_runs.append(make_runs(tp, font_zh="仿宋", size_hp=24, highlight="yellow"))
        author_runs.append(make_runs("）", font_zh="仿宋", size_hp=24))
    body.append(make_para("".join(author_runs), align="center", after_twips=40, keep_next=True))
    body.append(make_para(make_runs(m["unit"], font_zh="仿宋", size_hp=24), align="center", after_twips=160, keep_next=True))
    body.append(make_para(make_runs("摘要：" + m["abstract"], font_zh="黑体", size_hp=21), align="both", left_twips=630, hanging_twips=630, before_twips=40, after_twips=80))
    body.append(make_para(make_runs("关键词：" + m["keywords"], font_zh="黑体", size_hp=21), align="left", left_twips=840, hanging_twips=840, after_twips=160))

    for blk in doc["sections"]:
        t = blk["type"]
        if t == "h1":
            body.append(make_para(make_runs(blk["text"], font_zh="黑体", size_hp=28, base_bold=True), align="left", before_twips=180, after_twips=60, keep_next=True))
        elif t == "h2":
            body.append(make_para(make_runs(blk["text"], font_zh="黑体", size_hp=24, base_bold=True), align="left", before_twips=120, after_twips=40, keep_next=True))
        elif t == "p":
            body.append(make_para(make_runs(blk["text"], font_zh="宋体", size_hp=24), align="both", first_line_twips=480, first_line_chars=200))
        elif t == "eq":
            body.append(make_equation(blk["html"], blk["num"]))
        elif t == "table":
            body.append(make_para(make_runs(f"{blk['id']}  {blk['title']}", font_zh="楷体", size_hp=21), align="center", before_twips=140, after_twips=60, line=300, keep_next=True))
            body.append(make_three_line_table(blk["headers"], blk["rows"], blk["id"], has_note=bool(blk.get("note"))))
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
            body.append(make_inline_image(rid, docpr_id, blk["id"], src_png, width_cm=blk["width_cm"]))
            docpr_id += 1
            body.append(make_para(make_runs(f"{blk['id']}  {blk['title']}", font_zh="楷体", size_hp=21), align="center", before_twips=20, after_twips=140, line=300))

    body.append(make_para(make_runs("参考文献", font_zh="黑体", size_hp=28, base_bold=True), align="left", before_twips=200, after_twips=80, keep_next=True))
    for ref in doc["refs"]:
        body.append(make_para(make_runs(ref, font_zh="楷体", size_hp=21, format_citations=False), align="both", left_twips=420, hanging_twips=420, after_twips=20, line=285, keep_lines=True))

    sect_pr = '<w:sectPr><w:footerReference w:type="default" r:id="rId2"/><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:bottom="1440" w:left="1800" w:right="1800" w:header="851" w:footer="992" w:gutter="0"/><w:cols w:space="425"/><w:docGrid w:type="lines" w:linePitch="312"/></w:sectPr>'
    document_xml = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><w:body>{"".join(body)}{sect_pr}</w:body></w:document>'
    styles_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体" w:hAnsi="Times New Roman" w:cs="Times New Roman"/><w:sz w:val="24"/><w:szCs w:val="24"/><w:lang w:val="en-US" w:eastAsia="zh-CN"/></w:rPr></w:rPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style></w:styles>'
    footer_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/><w:sz w:val="21"/><w:color w:val="222222"/></w:rPr><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p></w:ftr>'

    rels = [
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>',
    ] + [f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{mname}"/>' for rid, mname, _ in media]
    doc_rels_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(rels) + "</Relationships>"
    root_rels_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
    ct_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/><Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/></Types>'

    with tempfile.TemporaryDirectory(dir=OUT_DOCX.parent) as tmp:
        pkg = Path(tmp) / "rework_paper.docx"
        with zipfile.ZipFile(pkg, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", ct_xml)
            zf.writestr("_rels/.rels", root_rels_xml)
            zf.writestr("word/document.xml", document_xml)
            zf.writestr("word/styles.xml", styles_xml)
            zf.writestr("word/footer1.xml", footer_xml)
            zf.writestr("word/_rels/document.xml.rels", doc_rels_xml)
            for _, mname, src in media:
                zf.write(src, f"word/media/{mname}", compress_type=zipfile.ZIP_STORED)
        with zipfile.ZipFile(pkg) as zf:
            assert zf.testzip() is None
            for part in zf.namelist():
                if part.endswith((".xml", ".rels")):
                    ET.fromstring(zf.read(part))
        pkg.replace(OUT_DOCX)
    print(f"Wrote Reworked Unified CAHSR DOCX: {OUT_DOCX} ({OUT_DOCX.stat().st_size / 1024 / 1024:.2f} MB)")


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

    txt = subprocess.run(["/usr/bin/textutil", "-convert", "txt", "-stdout", str(OUT_DOCX)], capture_output=True, text=True, check=True).stdout
    txt_norm = txt.replace("\u2060", "").replace("\u00a0", " ")
    forbidden = [
        "log2", "六安电厂", "芜铜线", "卡洪山口", "Cajon Pass", "工程师",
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
    print(f"Citations & References OK: 1..{len(STANDARD_REFS)} strictly sequential; zero AI hype; 100% CAHSR unified!")


def main() -> None:
    doc = build_doc_data()
    export_standard_docx(doc)
    verify_docx(doc)


if __name__ == "__main__":
    main()
