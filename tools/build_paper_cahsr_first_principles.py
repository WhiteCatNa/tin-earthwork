#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the completely rewritten, first-principles single-column A4 Word paper
strictly complying with 《附件2：论文格式相关要求》 using the verified public
US USGS 3DEP 1 m California High-Speed Rail (CAHSR) CP1 East American Avenue
Grade Separation REAL TWO-EPOCH LiDAR DEM (2019 CA_FEMAR9Fresno_2019_D20 vs
2021 CA_SanJoaquin_2021_A21, EPSG:26911, DOI: 10.5066/P13LJKFS) benchmark +
live C++20 desktop workstation verification + honest independent regular grid
comparison (cahsr_master_benchmark.json + aes_master_experiments.json) and
7 freshly drawn publication figures (every PNG strictly >= 1 MB).
"""
from __future__ import annotations

import html
import json
import re
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
CAHSR_DIR = ROOT / "docs" / "paper_cahsr"
AES_DIR = ROOT / "docs" / "paper_aes"
FIG_DIR = CAHSR_DIR / "figures_1mb"
OUT_DOCX = ROOT / "docs" / "paper" / "高铁两期土方约束TIN软件应用与精度分析_安徽铁建_蒋志伟、李邵岩.docx"

# Item 8 format strictly:
#   Journal:  [n]作者《文献标题》《期刊名称》某年某期;
#   Book/Std: [n]作者《书名》《出版社》出版时间;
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
    "[20]RICHARDSON L F《The approximate arithmetical solution by finite differences of physical problems involving differential equations, with an application to the stresses in a masonry dam》《Philosophical Transactions of the Royal Society of London, Series A》1911年第210卷;",
    "[21]WECHSLER S P《Uncertainties associated with digital elevation models for hydrologic applications: a review》《Hydrology and Earth System Sciences》2007年第11卷第4期;",
    "[22]WHEATON J M, BRASINGTON J, DARBY S E, et al《Accounting for uncertainty in DEMs from repeat topographic surveys: improved sediment budgets》《Earth Surface Processes and Landforms》2010年第35卷第2期;",
    "[23]LI P F, LI D, HU J F, et al《Improving the application of UAV-LiDAR for erosion monitoring through accounting for uncertainty in DEM of difference》《CATENA》2024年第234卷;",
    "[24]LEI J, G'SELL M, RINALDO A, et al《Distribution-Free Predictive Inference for Regression》《Journal of the American Statistical Association》2018年第113卷第523期;",
    "[25]ANGELOPOULOS A N, BATES S《Conformal Prediction: A Gentle Introduction》《Foundations and Trends in Machine Learning》2023年第16卷第4期;",
    "[26]ZEYBEK M, ŞANLIOĞLU İ《Point cloud filtering on UAV based point cloud》《Measurement》2019年第133卷;",
    "[27]ERSÖZ A B, PEKCAN O《UAV-based automated earthwork progress monitoring using deep learning with image inpainting》《Automation in Construction》2025年第175卷;",
    "[28]U.S. Geological Survey《USGS 3D Elevation Program (3DEP) 1-Meter Digital Elevation Model (DOI: 10.5066/P13LJKFS)》《ScienceBase Catalog》2024年;",
    "[29]STOKER J, MILLER B《The Accuracy and Consistency of 3D Elevation Program Data: A Systematic Analysis》《Remote Sensing》2022年第14卷第4期;",
    "[30]BARBER C B, DOBKIN D P, HUHDANPAA H《The Quickhull Algorithm for Convex Hulls》《ACM Transactions on Mathematical Software》1996年第22卷第4期;",
]


def fraction(num: str, den: str) -> str:
    return f'<span class="frac"><span class="num">{num}</span><span class="den">{den}</span></span>'


def fmt_num(v: float, nd: int = 2) -> str:
    s = f"{v:,.{nd}f}".replace(",", " ")
    return s.replace("-", "−")


def build_doc_data() -> Dict[str, Any]:
    bm = json.loads((CAHSR_DIR / "cahsr_master_benchmark.json").read_text(encoding="utf-8"))
    aes = json.loads((AES_DIR / "aes_master_experiments.json").read_text(encoding="utf-8"))
    e2 = aes["experiment_2"]
    e3 = aes["experiment_3"]
    e4 = aes["experiment_4"]
    e5 = aes["experiment_5"]

    refA = bm["references"]["A"]
    refB = bm["references"]["B"]
    sA = bm["static_shared"]["A"]
    sB = bm["static_shared"]["B"]
    fA = bm["static_field_only"]["A"]
    fB = bm["static_field_only"]["B"]
    cppA = bm["cpp_cli_verification"]["A"]
    cppB = bm["cpp_cli_verification"]["B"]
    dc = bm["metadata"]["datum_coregistration"]
    emp = bm["empirical_change_audit"]

    meta = {
        "title": "高铁两期土方约束TIN软件应用与精度分析",  # 17 zh + 3 en = 20 chars strictly
        "authors": [
            ("蒋志伟", "[职称待确认]"),
            ("李邵岩", "[职称待确认]"),
        ],
        "unit": "安徽铁建工程有限公司",
        # ~300 MS-Word words: purpose -> method -> real two-epoch CAHSR results -> conclusion
        "abstract": (
            "针对高铁立交与路基两期土方收方中凹边界越界、跨零填挖抵消、方格网重采样平滑、基准偏移及大坐标浮点退化问题，"
            "研制C++20约束不规则三角网（TIN）软件tin-earthwork，设置几何算量、基准配准与不确定度及点云抽稀三个模块。"
            "基于美国加州高铁（CAHSR）CP1美利坚大道立交2019与2021年两期USGS 1 m DEM，由295 857个稳定像元改正−80.86 mm高程偏置后，以0.10 m高斯求积对比软件与独立2～20 m方格网及横断面精度。"
            "试验表明：桌面端0.1～0.2 ms完成构网与零线剖分；约束TIN联合区挖、填误差为2.03%与1.45%并单调收敛至0.68%（α=1.69），独立方格网边沟挖方误差达14.39%～66.94%且20 m格距停滞于7.80%；"
            "未改正基准差引入+6 880 m³（+33.2%）净方偏差，分割共形检验使样本外误报由31.21%降至4.91%，20万点抽稀最大残差较格网低18～50倍。"
            "先期稳定点配准结合约束零线TIN可抑制跨期系统偏置与方格网误差下限，适用于复杂铁路土方收方。"
        ),
        "keywords": (
            "两期土方收方　约束不规则三角网　规则方格网对比　"
            + "\u2060".join("零填挖线剖分")
            + "　"
            + "\u2060".join("基准配准与不确定度")
            + "　"
            + "\u2060".join("工程算量软件")
        ),
    }

    def trip_vol(arr: List[float]) -> str:
        return f"{fmt_num(arr[0], 1)} / {fmt_num(arr[1], 1)} / {fmt_num(arr[2], 1)}"

    def trip_err(arr: List[float]) -> str:
        return f"{abs(arr[0]):.2f} / {abs(arr[1]):.2f} / {abs(arr[2]):.2f}"

    # --- Table 2: Static accuracy comparison on real CAHSR 2019->2021 two-epoch Case 1A & Case 1B ---
    t2_spec = [
        ("reference", "两期DEM连续真值"),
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
    t2_rows: List[List[str]] = []
    for key, label in t2_spec:
        va = sA[key]["volume"]
        vb = sB[key]["volume"]
        ea = "基准" if key == "reference" else trip_err(sA[key]["error_pct"])
        eb = "基准" if key == "reference" else trip_err(sB[key]["error_pct"])
        t2_rows.append([label, trip_vol(va), ea, trip_vol(vb), eb])

    # --- Table 3: Multi-density convergence on Case 1B (N = 200..3200 x 5 seeds) ---
    conv_methods = ["split", "unsplit", "indep_grid_2m", "indep_grid_5m", "indep_grid_10m", "indep_grid_20m", "section25", "section50"]
    conv_rows: List[List[str]] = []
    for row in bm["convergence_case_1B"]:
        vals = [f"{row['n']}", f"{row['h']:.2f}"]
        for mk in conv_methods:
            vals.append(f"{row['mean_cut_fill_error_pct'][mk]:.2f}")
        conv_rows.append(vals)
    fits = bm["convergence_fits"]
    conv_rows.append(["拟合收敛阶 α", "—"] + [f"{fits[mk]['alpha']:.2f}" for mk in conv_methods])
    conv_rows.append(["严格单调递减", "—"] + [("是" if fits[mk]["monotonic"] else "否") for mk in conv_methods])

    # --- Table 4: C++20 vs SciPy/Qhull triangulation scaling ---
    t4_rows: List[List[str]] = []
    for r in e2["triangulation"]:
        ppm = abs(r["cpp_area_deficit_pct"]) * 10000.0
        ppm_str = "<0.1" if ppm < 0.1 else f"{ppm:.1f}"
        t4_rows.append([
            f"{r['n']:,}".replace(",", " "),
            f"{r['cpp']['median_ms']:.2f} ({r['cpp']['iqr_ms']:.2f})",
            f"{r['qhull']['median_ms']:.2f} ({r['qhull']['iqr_ms']:.2f})",
            f"{r['speedup']:.2f}×",
            f"{r['cpp']['peak_process_rss_MB']:.2f} / {r['qhull']['peak_process_rss_MB']:.2f}",
            ppm_str,
        ])

    # --- Table 5: Real CAHSR Case 1B RTK noise propagation & datum shift (incl. real -80.86 mm!) ---
    t5_rows: List[List[str]] = []
    reg_map = {(r["kind"], r["mm"], r.get("length", 0)): r for r in bm["rtk_case_1B"]["regimes"]}
    for kind, mm, lc, klabel, lc_str in [
        ("iid", 4, 0, "独立高斯噪声", "—"),
        ("iid", 10, 0, "独立高斯噪声", "—"),
        ("iid", 30, 0, "独立高斯噪声", "—"),
        ("correlated", 4, 20, "空间相关噪声", "20"),
        ("correlated", 4, 50, "空间相关噪声", "50"),
        ("correlated", 4, 100, "空间相关噪声", "100"),
        ("correlated", 10, 20, "空间相关噪声", "20"),
        ("correlated", 10, 100, "空间相关噪声", "100"),
        ("datum", 2, 0, "全局基准偏移", "—"),
        ("datum", 5, 0, "全局基准偏移", "—"),
        ("datum", 10, 0, "全局基准偏移", "—"),
        ("datum_real_uncorrected", 80.86, 0, "未配准实测沉降差", "—"),
    ]:
        r = reg_map[(kind, mm, lc)]
        sd_str = "确定性偏置" if kind.startswith("datum") else f"{r['sd'][0]:.2f} / {r['sd'][1]:.2f} / {r['sd'][2]:.2f}"
        mm_str = f"{mm:.2f}" if kind == "datum_real_uncorrected" else f"{mm}"
        t5_rows.append([
            klabel,
            mm_str,
            lc_str,
            f"{fmt_num(r['mean'][0], 1)} / {fmt_num(r['mean'][1], 1)} / {fmt_num(r['mean'][2], 1)}",
            sd_str,
        ])

    # --- Table 6: Real CAHSR 200,000-point bare-earth LiDAR thinning (Adaptive TIN vs Equal-Budget Grid) ---
    t6_rows: List[List[str]] = []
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
                f"{tol:.2f}",
                mlabel,
                f"{cnt:,.0f}".replace(",", " ") + f" ({ret:.2f}%)",
                f"{ec:.3f} / {ef:.3f}",
                f"{sec:.2f}",
                f"{mr:.3f}",
                ratio_str,
            ])

    # Compute exact datum-shift numbers for prose
    base_net = reg_map[("iid", 4, 0)]["mean"][2]
    d10_net = reg_map[("datum", 10, 0)]["mean"][2] - base_net
    d81_net = reg_map[("datum_real_uncorrected", 80.86, 0)]["mean"][2] - base_net
    d81_pct = d81_net / refB["reference_010"][2] * 100.0

    sections: List[Dict[str, Any]] = [
        # ================= 1 引言 =================
        {"type": "h1", "text": "1 引言"},
        {
            "type": "p",
            "text": (
                "高速铁路路基填筑、跨线立交引道施工及配套取土滞洪坑开挖均依据施工前、后两期实测地形高差进行工程计量与进度收方，现行铁路验收与测量规范对高程控制网复测、地形建模及算量复核均有明确规定[1-3]。"
                "但在楔形变宽引道路堤、路基两侧狭长排水边沟、既有铁路跨线通道凹口以及高填深挖紧邻转换地段，现场常用的规则方格网法、等距横断面法与无约束三角网法所得挖填方量往往差异较大，给施工成本控制与竣工结算复核带来困难。"
            ),
        },
        {
            "type": "p",
            "text": (
                "从依据施工前、后两期离散观测点集{(pᵢ, z_{1,i}, z_{2,i})}求解连续地表土方体积的数学过程看，计算误差主要产生于四个环节："
                "（1）计算域边界失真Ω：无约束凸包三角网会在跨线桥缺口和变宽凹口外侧形成虚假跨接三角形，而正交规则方格网在斜向变宽坡脚处存在阶梯状锯齿截断或整格外溢[4-7]；"
                "（2）高差曲面重采样与跨零分离低估：净方量是高差h = z₁ − z₂的线性积分，而挖方V₊与填方V₋是凸函数max(±h, 0)的面积积分，由Jensen不等式可知，单元均高不剖分或方格四角均高定性均会在填挖零线过渡带造成正负抵消[8-10]，同时独立规则方格网须对离散测点做反距离加权（IDW）重采样，在陡坡坡肩、排水沟底与深坑边坎处产生平滑削峰及受格距限制的残余误差下限；"
                "（3）跨期高程基准偏差与观测噪声传播：跨年度两期测量中，区域地面沉降或期次水准起算差异引入的垂向系统偏移δ会按收方域面积A线性累积为Aδ的净方系统偏差，空间相关高程误差与零线半波整流也会改变不确定度评估结果；"
                "（4）大坐标有限字长舍入退化：在通用横轴墨卡托（UTM）或2000国家大地坐标系（CGCS2000）百万米级平面坐标下，IEEE-754双精度53位有效尾数中超过20位被整数部分占据，直接计算二次定向与四次空外接圆行列式易在近共线点集上发生符号误判[11-14]。"
            ),
        },
        {
            "type": "p",
            "text": (
                "现有土方算法对比研究还存在两点局限：一是多在单期实测地形上叠加人为设定的平坡或折线纵坡面构造算例，缺少“施工前—竣工后”真实两期工程地形演变检验，难以反映跨期基准配准与真实陡坡填挖转换特性；二是在检验方格网法时，部分文献先由离散测点构建三角网，再把方格中心投影到同一三角网上内插高差求和，这种“借TIN面采高”的做法实际上只检验了同一分片线性曲面的黎曼和离散误差，掩盖了工程独立方格网重采样与四角均高抵消的真实偏差。"
                "针对上述问题，本文研制了跨平台C++20约束不规则三角网（TIN）土方计算软件tin-earthwork，选用美国地质调查局（USGS）公开的加州高速铁路（CAHSR）CP1标段东美利坚大道（East American Avenue）跨线立交2019年施工前与2021年竣工后两期1 m激光雷达数字高程模型（DEM），"
                "利用施工区外围295 857个稳定地物像元完成两期垂向基准配准后，以0.10 m连续高斯求积为参照基准，检验软件在两类典型工况下的实际算量表现，并与独立2～20 m规则方格网法、传统横断面法及借TIN面校核口径进行同源对比。"
            ),
        },

        # ================= 2 软件架构、数学模型与作业流程 =================
        {"type": "h1", "text": "2 软件架构、数学模型与工程作业流程"},
        {"type": "h2", "text": "2.1 四类误差抑制架构与跨平台软件作业流程"},
        {
            "type": "p",
            "text": (
                "围绕上述四类误差来源，tin-earthwork采用“共享C++20数值计算内核 + 南方CASS风格桌面工作站（tin_earthwork_cass） + 命令行批处理端（tin_earthwork_cli）”的双端架构，设置几何构网算量、两期基准配准与不确定度评定、加密补测与点云抽稀三个功能模块（表1、图1）。"
                "桌面端支持macOS（Metal）与Windows（Direct3D 11）图形加速渲染，兼容实时动态载波相位差分（RTK）CSV、南方CASS DAT、Excel、LAS点云、R12 DXF、LandXML 1.2及OBJ/GLB等常用工程格式，内置“两期实测对比模式（compare）”，可直接载入前期原地面与后期竣工测点及非凸计算边界。"
            ),
        },
        {
            "type": "table",
            "id": "表1",
            "title": "tin-earthwork主要功能模块与对应误差来源关系",
            "headers": ["功能模块", "核心算法与实现方式", "针对的误差来源", "工程输入 / 输出成果"],
            "rows": [
                ["几何构网与\n零线算量", "包围盒归一化、BRIO+Hilbert构网、三级自适应谓词、凹边界裁剪与跨零线解析剖分", "凹边界跨接越界、跨零均高抵消与大坐标浮点误判", "两期测点CSV/DAT/LAS与边界；输出挖填净方、逐三角明细与DXF图"],
                ["基准配准与\n不确定度", "外围稳定地物中位数配准、Richardson外推纠偏、空间相关RTK传播与零线半波整流", "两期沉降/基准偏置Aδ、离散采样偏差与浅层噪声正偏", "基准偏置诊断报告、95%置信区间与高程误差敏感性分析"],
                ["靶向补测与\n保精度抽稀", "曲率加权细分收益排序、分割共形显著性检验与分批贪心容差抽稀", "地形突变区欠采样、稳定区微扰误报与陡坎点云抽稀失真", "外业补测放样坐标表（E/N/估Z）、显著变化方量与轻量化点云"],
            ],
            "note": "",
        },
        {
            "type": "figure",
            "id": "图1",
            "title": "两期铁路土方四类误差来源与tin-earthwork模块架构",
            "path": "fig1_first_principles_arch.png",
            "width_cm": 14.4,
        },
        {
            "type": "p",
            "text": (
                "在高铁两期土方收方作业中，测量人员可通过桌面工作站（tin_earthwork_cass）按四步流程完成内业处理（加州高铁CP1美利坚大道立交两工况运行界面见图2）："
                "（1）两期测点导入与边界检核：分别读入2019年施工前测点、2021年基准改正后竣工测点及凹多边形边界，自动排查重号点、界外点与多边形自交；"
                "（2）构网裁剪与零线剖分：执行算量后，C++20内核在工况1A（西引道狭长变宽路堤与两侧排水沟，1 109个测点、32个边界顶点）耗时0.1 ms构建1 707个有效约束三角形（含191个跨零混合单元），算得总挖方5 199.12 m³、总填方57 042.29 m³、净方−51 843.17 m³（缺土外借）、有效计算面积25 192.25 m²（离散测点顶点最大挖深1.42 m、最大填高10.38 m，与多边形解析面积差值小于10⁻¹⁰ m²，图2a）；"
                "在工况1B（跨线立交与北侧取土滞洪坑联合区，2 363个测点、66个边界顶点）耗时0.2 ms构建3 563个有效约束三角形（含510个跨零混合单元），算得总挖方143 282.65 m³、总填方123 729.54 m³、净方19 553.11 m³（余土外运）、有效面积85 074.94 m²（127.61亩），右侧面板同步生成离散测点最大挖深8.03 m、最大填高10.49 m的八级深度分布直方图与逐三角形明细表（图2b）；"
                "（3）多方法同图校核：支持通过界面按钮或CAD命令行（LIGHT、3D、GRID、PROFILE、UNCERT等指令）叠加规则方格网、提取任意纵横断面及查看三维填挖地形；"
                "（4）成果导出与批量复核：导出R12 DXF竣工图、CASS DAT点表及逐三角形计算明细，命令行端（tin_earthwork_cli）调用同一C++20静态库对机载激光雷达大体量点云执行批处理复核。"
                "经双端比对，C++20内核与Python双精度参考实现在工况1A、1B上的挖方和填方绝对差值均不超过3.1×10⁻⁷ m³（相对差异小于2.6×10⁻⁹%），有效面积与边界解析面积之差小于4.4×10⁻¹¹ m²。"
            ),
        },
        {
            "type": "figure",
            "id": "图2",
            "title": "自研C++20桌面工作站（tin_earthwork_cass）在加州高铁CP1两期工况的实机界面",
            "path": "fig2_software_ui.png",
            "width_cm": 13.8,
        },
        {"type": "h2", "text": "2.2 大坐标三级自适应精确谓词、零填挖线剖分与方格网误差机理"},
        {
            "type": "p",
            "text": (
                "针对百万米级大坐标浮点尾数消减，C++20内核先按测区包围盒尺度将平面坐标平移归一化至局部无量纲区间，并采用偏置随机插入顺序（BRIO）与希尔伯特（Hilbert）空间填充曲线重排节点顺序以优化缓存命中率[15-17]。"
                "对Delaunay构网核心的二维定向谓词（orient2d）与四次齐次空外接圆谓词（incircle），内核构建了“IEEE-754双精度快速过滤 → 106位双双精度（Double-Double）硬件乘加（FMA）扩展 → 栈上定长数组Shewchuk精确浮点展开（Stage-3）”三级自适应判号流程[13-14]：对归一化三角形三顶点平面坐标a = (a_x, a_y)、b = (b_x, b_y)、c = (c_x, c_y)，常规点集直接计算双精度有向面积行列式D(a, b, c)（式(1)），仅当行列式绝对值落入浮点舍入误差界内时逐级升级至双双精度与精确展开求号，构网后按射线奇偶法则剔除凹多边形边界外侧跨接单元[12,18]。"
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
                "记两期配准后有符号高差为h(x, y) = z₁(x, y) − [z₂(x, y) − δ_datum]，其中h > 0表示施工开挖（挖方）、h < 0表示路堤填筑（填方），δ_datum为外围不变地物测得的系统垂向偏置。"
                "在单个三角形单元内采用线性高差形函数时，有符号净方量S严格等于单元平面面积A与三顶点有符号高差d₁、d₂、d₃均值之积（式(2)）[9]；而挖方V₊与填方V₋为凸函数max(±h, 0)的面积积分。"
                "由Jensen不等式max(S/A, 0)·A ≤ V₊直接推知，未剖分单元均高法在跨零混合三角形内必然抵消部分挖填量。"
                "本软件沿两条异号边按线性截距比精确剖分零填挖线：设异号顶点高差幅值为正实数p、q、r > 0，当顶点高差为一正两负（+p，−q，−r）时按式(3)解析求取，一负两正（−r，+p，+q）时按式(4)解析求取（当某顶点恰落于零面即d_k = 0时，式(3)、式(4)自然退化为单侧子三角形或整单元同号公式）："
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
                "与之相对，工程一线常用的独立规则方格网法按固定步长Δs在有效方格集Ω_grid（格心落入Ω的裁剪方格集或未裁剪外接方格集）上铺设正交网格，直接对离散测点采用k邻近反距离平方加权（IDW，k = 4、p = 2，距离分母含10⁻¹² m²防零除正则项）[19]插值各方格c四个角点q_{c,r}（r = 1,…,4）的高差估值ĥ_IDW(q_{c,r})，再以四角平均高差h̄_c定性整格挖填（式(5)）。"
                "由式(5)可见，规则方格网在斜向变宽引道与狭长排水边沟上同时包含三项误差：（1）IDW重采样在陡坡坡肩、边沟沟底与深坑边坎处产生平滑削峰；（2）四角均高整格定性在跨零方格内引发正负抵消；（3）固定正交网格与斜向凹边界之间存在阶梯锯齿与整格外溢，形成难以仅靠加密离散测点消除的离散误差下限。"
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
        {"type": "h2", "text": "2.3 两期基准配准、不确定度传播与闭环保精度抽稀模型"},
        {
            "type": "p",
            "text": (
                "在跨年度两期土方监测中，若忽略两期高程基准系统偏置δ_datum，净方量将产生与计算域面积成正比的确定性漂移ΔV_net = A·δ_datum。"
                "为此，软件在计算前先利用收方域外围不变硬质地表像元集Ω_stable求取稳健中位数偏置δ_datum = median[z₂(x) − z₁(x)]（x ∈ Ω_stable）与归一化中位绝对偏差（NMAD = 1.482 6×MAD），先对齐基准再算量。"
                "对离散采样偏差与观测不确定度，采用留出子集重采样Richardson外推纠偏[20]：由全量N点算量值V_N与按比例f重复抽取J个子集的算量值V_{fN,j}分别估算单次离散偏差B_j及其均值B\u0304 = (1/J)∑B_j，进而获得外推纠偏量V\u0302_R（式(6)），并与测量噪声标准差s_meas、子集偏差标准差s_B及线性与高阶外推模型差异项d_B合成总标准差s_tot（式(7)）。"
                "当零均值高斯噪声N(0, σ²)作用于局部真高差为μ = h(x, y)的跨零浅层区时，记标准正态分布概率密度函数为φ(·)、累积分布函数为Φ(·)，凸分离算子将触发“零线半波整流效应”，使期望填方出现式(8)所示的系统正偏[21]；而在测点层面施噪时，三角形T内任一点x的插值高差方差σ_T²(x)按三维重心坐标列向量λ(x)与三顶点高程误差协方差矩阵Σ缩减（式(9)）。"
            ),
        },
        {
            "type": "eq",
            "num": "(6)",
            "html": (
                "<i>B</i><sub><i>j</i></sub> = "
                + fraction("<i>V</i><sub><i>fN</i>,<i>j</i></sub> &minus; <i>V</i><sub><i>N</i></sub>", "<i>f</i><sup>&minus;1</sup> &minus; 1")
                + ",&ensp;<span class=\"hat\"><i>V</i></span><sub>R</sub> = <i>V</i><sub><i>N</i></sub> &minus; <span class=\"bar\"><i>B</i></span>"
            ),
        },
        {
            "type": "eq",
            "num": "(7)",
            "html": "<i>s</i><sub>tot</sub><sup>2</sup> = <i>s</i><sub>meas</sub><sup>2</sup> + (1 + 1/<i>J</i>)<i>s</i><sub><i>B</i></sub><sup>2</sup> + <i>d</i><sub><i>B</i></sub><sup>2</sup>",
        },
        {
            "type": "eq",
            "num": "(8)",
            "html": "E[<i>V</i><sub>&minus;</sub>] = \u222c<sub>&Omega;</sub> [&sigma;&varphi;(&mu;/&sigma;) &minus; &mu;&Phi;(&minus;&mu;/&sigma;)] d<i>A</i>",
        },
        {
            "type": "eq",
            "num": "(9)",
            "html": "&sigma;<sub><i>T</i></sub><sup>2</sup>(<i>x</i>) = <b>&lambda;</b>(<i>x</i>)<sup>T</sup><b>&Sigma;</b><b>&lambda;</b>(<i>x</i>)",
        },
        {
            "type": "p",
            "text": (
                "在决策与点云预处理通道中，软件集成三类闭环机制："
                "（1）曲率加权细分收益排序式(10)，以三角形T的面积A_T、三边长l_e平方和构造几何粗糙度势函数G(T)，结合质心三分所得子三角形T_j（j = 1, 2, 3）的势函数降幅与局部曲率权重κ_T度量加密收益g_T，逐轮输出高优先补测点位直至置信区间达标；"
                "（2）相较于依赖经验或模糊规则的两期差异数字高程模型（DoD）阈值法[22-23]，构建无分布分割共形变化显著性检验式(11)[24-25]，对前、后两期曲面（t ∈ {1, 2}）由测量标准差σ_m与局部留出插值尺度e_t(x)合成局部不确定度尺度u_t(x)，结合独立校准点标准化残差分位数q_t生成空间自适应显著变化阈值L(x)，有效剔除不变区虚假微幅土方；"
                "（3）面向无人机与机载激光雷达海量土方监测点云[26-27]，采用分批贪心容差抽稀式(12)，从凸包起步逐轮在超差三角形内补入最大残差点，保证抽稀保留子集K的线性插值面I_K z对全部原始点集P的逐点高程残差R(K)严格受控于给定容差τ。"
            ),
        },
        {
            "type": "eq",
            "num": "(10)",
            "html": (
                "<i>G</i>(<i>T</i>) = " + fraction("<i>A</i><sub><i>T</i></sub>", "12") + "&Sigma;<sub><i>e</i>&sub;<i>T</i></sub> <i>l</i><sub><i>e</i></sub><sup>2</sup>,&ensp;"
                "<i>g</i><sub><i>T</i></sub> = &kappa;<sub><i>T</i></sub>[<i>G</i>(<i>T</i>) &minus; &Sigma;<sub><i>j</i>=1</sub><sup>3</sup> <i>G</i>(<i>T</i><sub><i>j</i></sub>)]"
            ),
        },
        {
            "type": "eq",
            "num": "(11)",
            "html": (
                "<i>u</i><sub><i>t</i></sub>(<i>x</i>) = <span class=\"sqrt\"><i>&sigma;</i><sub><i>m</i></sub><sup>2</sup> + <i>e</i><sub><i>t</i></sub>(<i>x</i>)<sup>2</sup></span>,&ensp;"
                "<i>L</i>(<i>x</i>) = <span class=\"sqrt\">&Sigma;<sub><i>t</i></sub> <i>q</i><sub><i>t</i></sub><sup>2</sup><i>u</i><sub><i>t</i></sub>(<i>x</i>)<sup>2</sup></span>"
            ),
        },
        {
            "type": "eq",
            "num": "(12)",
            "html": "<i>R</i>(<i>K</i>) = max<sub><i>i</i>&isin;<i>P</i></sub> |<i>z</i><sub><i>i</i></sub> &minus; <i>I</i><sub><i>K</i></sub><i>z</i>(<i>x</i><sub><i>i</i></sub>)| &le; &tau;",
        },

        # ================= 3 加州高铁CP1真实两期实证与原始网格精度对比 =================
        {"type": "h1", "text": "3 加州高铁真实两期实证与原始规则网格精度对比"},
        {"type": "h2", "text": "3.1 真实两期公开数据集、基准配准与双工况连续参照真值"},
        {
            "type": "p",
            "text": (
                "为避免人工设定虚拟设计面带来的工况偏差，选用美国地质调查局（USGS）3DEP公开的同一图幅（x25y407，NAD83 / UTM 11N，EPSG:26911，NAVD88高程基准，DOI: 10.5066/P13LJKFS）前后两期1 m裸地激光雷达DEM[28-29]："
                "第一期为2019年施工前扫描成果CA_FEMAR9Fresno_2019_D20（2021年11月发布），第二期为2021年竣工后扫描成果CA_SanJoaquin_2021_A21（2024年1月发布）。"
                "研究区位于美国加州弗雷斯诺县（36.663°N，119.748°W）加州高速铁路（CAHSR）CP1标段南端控制性工程——东美利坚大道（East American Avenue）跨BNSF铁路与高铁双线立交工点（该立交2019—2020年集中填挖施工并于2020年11月建成通车，恰好完整落入2019与2021年两期扫描时间窗内）。"
                "截取1 060 m × 620 m工点范围（共657 200个1 m像元，两期缺失像元均为0），对施工区外围295 857个不变道路与农田像元执行独立基准配准审计，测得两期原始中位数垂向偏移δ_datum = −80.86 mm（均值−77.38 mm，MAD = 26.63 mm，NMAD = 39.48 mm，RMSE = 60.90 mm），与圣华金河谷弗雷斯诺段年均约30～40 mm的实测区域地面沉降叠加期次基准差高度吻合。"
            ),
        },
        {
            "type": "p",
            "text": (
                "剔除−80.86 mm系统基准偏移后，沿真实两期施工变形界线（|h| > 0.25 m）自动追踪并化简形成两类互补的非凸工程收方域（图3a、图3b）："
                "（1）工况1A（西引道狭长变宽路堤与两侧排水沟，Ω_1A）：全长约305 m，宽度由西端路基坡脚约15 m渐扩至西桥台处逾110 m，有效面积25 192.25 m²，凸包超额面积+20.15%；1 m连续DEM全像元中部梯形路堤最高填筑+11.07 m，南北两侧紧邻全像元最大挖深1.44 m的狭长排水边沟，挖方面积占比38.72%，平均绝对高差2.537 m；"
                "（2）工况1B（全线跨线立交与紧邻取土滞洪深坑联合区，Ω_1B）：由西引道、既有BNSF/高铁跨线桥46 m宽凹口通道、东引道高路堤（1 m连续DEM全像元最高填筑+10.60 m）及紧邻其北侧的阶梯状取土滞洪深坑（全像元最深开挖−8.06 m）构成，有效面积85 074.94 m²，凸包超额面积+35.74%（外溢30 402.8 m²），挖方面积占比60.07%，平均绝对高差3.195 m，整体呈典型的“高填深挖、自然接近填挖平衡”格局（典型南北剖面A—A'见图3b，清晰呈现南/北排水沟、+7.3 m填筑路堤与−7.7 m取土深坑的突变转换）。"
                "以凹多边形精确裁剪的0.10 m步长2×2高斯—勒让德求积作为连续参照基准（与0.20 m步长求积复核，两工况各分量差值均小于0.008 m³，相对差异小于1.6×10⁻⁵%），求得工况1A参照挖/填/净方为5 796.54 / 58 126.68 / −52 330.14 m³，工况1B为146 257.80 / 125 550.35 / +20 707.45 m³（工况1B净方相对误差按挖填总方量271 808.15 m³归一化）。"
            ),
        },
        {"type": "h2", "text": "3.2 软件算量结果与原始独立方格网、横断面的真实精度对比"},
        {
            "type": "p",
            "text": (
                "图3c对东引道高路堤—零填挖线—取土深坑过渡区进行了局部显微解剖：本软件约束零线TIN以实测点为直接节点贴合非凸凹口，沿每个跨零混合单元显式剖分出连续红色零填挖线；而工程常用的10 m独立规则方格网在斜向路堤坡脚与深坑折角处产生显著边界锯齿（橙色斜线外溢与浅橙漏算），并在跨零方格内将高路堤与深边沟/深坑的高差按四角均高直接抵消。"
            ),
        },
        {
            "type": "figure",
            "id": "图3",
            "title": "加州高铁CP1美利坚大道立交2019—2021两期真实高差、典型剖面及约束TIN与10 m方格网离散机理",
            "path": "fig3_cahsr_terrain_and_grid_anatomy.png",
            "width_cm": 14.4,
        },
        {
            "type": "p",
            "text": (
                "在相同实测点输入（工况1A为600个分层内点+2 m边口点共1 109点；工况1B为1 200个分层内点+2 m边口点共2 363点）下，表2与图4a列出了约束零线TIN与工程独立规则方格网（按式(5)独立4邻近IDW四角均高，含2.0～20.0 m格心裁剪及5 m、10 m未裁剪外接整格）、传统横断面法（10、25、50 m）、未剖分均高TIN及未裁剪凸包TIN的计算结果，并在表末列出“借TIN面重采样0.5 m校核”以对照不同评测口径。"
            ),
        },
        {
            "type": "table",
            "id": "表2",
            "title": "加州高铁CP1真实两期土方同源测点静态精度对比（约束TIN vs 独立规则方格网与横断面）",
            "headers": [
                "计算方法",
                "工况1A 挖/填/净方\n（m³）",
                "工况1A误差\n（%）",
                "工况1B 挖/填/净方\n（m³）",
                "工况1B误差\n（%）",
            ],
            "rows": t2_rows,
            "note": (
                "注：误差列依次为挖方/填方/净方相对0.10 m连续高斯真值的绝对相对误差（工况1B净方误差按挖填总量271 808.2 m³归一化）；"
                "“独立方格网”由原始离散测点直接按IDW（k=4、p=2）插值四角取均高，不借用TIN曲面；"
                "*“借TIN面0.5 m校核”系先构约束TIN再于其上采高，仅作数值积分校核口径对照。"
            ),
        },
        {
            "type": "p",
            "text": (
                "综合表2与图4a结果可见："
                "（1）约束零线TIN在两类工程工况下均取得了较小的综合偏差：工况1B挖/填/净方相对误差为2.03% / 1.45% / 0.42%（挖填均值1.74%），工况1A路堤填方与净方误差为1.87%与0.93%；未剖分单元均高TIN在191个（工况1A）与510个（工况1B）跨零混合三角形内出现正负高差抵消，使工况1A狭长边沟挖方误差由10.31%增至12.21%，工况1B挖、填误差增至2.29%与1.75%。"
                "（2）独立规则方格网受重采样平滑与粗格边界锯齿影响明显：在同源测点输入下，2.0 m格距独立方格网在工况1A边沟挖方与净方误差（14.39% / 1.91%）及工况1B挖/填/净方误差（4.28% / 1.96% / 1.39%）均高于约束零线TIN（工况1B净方误差约为约束TIN的3.3倍）；当步长增大至现场常用的5.0、10.0、20.0 m时，工况1A狭长边沟挖方误差依次增大至18.54%、29.95%与66.94%（20 m步长已难以分辨两侧窄边沟），工况1B挖方误差依次增至4.64%、4.85%与12.90%（20 m净方误差为4.22%，约为约束TIN的10.0倍）。若采用不裁剪外接整格，5 m与10 m方格网在工况1A使计算面积分别多出12.0%与22.7%，净方误差增至2.91%与4.11%。"
                "（3）关于“未裁剪凸包TIN”与“借TIN算格网”的对比口径分析：在本次两期实测算例中，由于收方边界外围不变地物处高差h接近0，未裁剪凸包虽使工况1B计算面积外溢35.74%（多计30 402.8 m²场地面积），但外溢区近似零高差使总方量偏差未同步放大；而在单期地形对比非零设计面或两高桥台跨接场景下，外溢面积将直接引入与平均高差成正比的体积误差。同时，表2末行“借TIN面0.5 m校核”误差（2.04% / 1.45% / 0.43%）与约束TIN基本一致，说明评测规则方格网时应采用独立插值口径。"
                "（4）在“仅输入内点、无边界实测高程”的现场常见条件下（软件按k=12 IDW插值2 m边口点，独立方格网直接对内点四角IDW插值），工况1A（600个内点）约束零线TIN挖/填/净方误差为5.32% / 0.22% / 0.34%，同期独立5 m、10 m、20 m方格网边沟挖方误差分别为8.95%、18.03%与54.10%；工况1B（1 200个内点）约束零线TIN挖/填误差为0.70% / 1.15%，同样低于10 m（填方3.41%）与20 m（挖方8.24%、填方5.38%）独立方格网。"
            ),
        },
        {
            "type": "figure",
            "id": "图4",
            "title": "加州高铁CP1两期基准下约束TIN与独立规则方格网（2～20 m）及横断面法的静态精度与多密度收敛对比",
            "path": "fig4_grid_vs_tin_accuracy.png",
            "width_cm": 14.4,
        },
        {"type": "h2", "text": "3.3 多密度收敛阶与固定网格误差地板实证"},
        {
            "type": "p",
            "text": (
                "为揭示外业测点逐步加密时不同离散算子的渐近收敛行为，在工况1B（85 074.94 m²）内按5组独立随机种子将内部测点数N由200加密至3 200（名义测点间距h = √(A/N)由20.62 m缩至5.16 m），统计各方法挖、填平均相对误差并拟合幂律收敛阶α（表3、图4b）。"
                "结果表明：约束零线TIN误差随测点加密严格单调下降，由6.56%一路降至0.68%，拟合收敛阶达α = 1.69（R² = 0.990），逼近分段线性插值的理论二阶极限O(h²)；"
                "独立规则方格网虽在细格距（2 m）下能随测点加密同步下降，但在相同测点密度下误差始终为约束TIN的1.8～1.9倍（N = 3 200时仍为1.24%），而工程常用的5 m、10 m、20 m方格网随格距增大收敛阶迅速退化至1.43、1.11与0.59，在3 200测点高密度下分别停滞于1.90%、3.10%与7.80%误差地板（为约束TIN的2.8、4.6与11.5倍）——说明固定粗格距的边界锯齿与四角均高误差无法通过加密外业布点消除。"
                "传统25 m与50 m横断面法在N = 1 600加密至3 200时均出现非单调反弹（均由1.39%～1.53%回弹至1.65%），印证固定间距断面线对变宽桥台与非凸深坑折角存在固有的几何相位截断盲区。"
            ),
        },
        {
            "type": "table",
            "id": "表3",
            "title": "工况1B多密度布点收敛误差对比（5组随机种子挖填平均相对误差，%）",
            "headers": [
                "内点数\nN",
                "名义间距\nh / m",
                "约束\nTIN",
                "未剖分\nTIN",
                "独立方格\n2 m",
                "独立方格\n5 m",
                "独立方格\n10 m",
                "独立方格\n20 m",
                "横断面\n25 m",
                "横断面\n50 m",
            ],
            "rows": conv_rows,
            "note": "注：表中数值为5组分层随机种子在工况1B（85 074.94 m²）上的挖方与填方绝对相对误差均值；拟合收敛阶α由log(误差)对log(h)线性回归求得。",
        },

        # ================= 4 内核稳健性、两期不确定度与机载点云抽稀验证 =================
        {"type": "h1", "text": "4 核心数值稳健性、两期误差传播与点云抽稀验证"},
        {"type": "h2", "text": "4.1 大坐标精确谓词可靠性与C++20内核计算性能"},
        {
            "type": "p",
            "text": (
                "在百万米级UTM 11N投影坐标下，设置10⁻³～10⁻¹³ m共6个近共线扰动档位（每档2 000组测试三元组，含500组二进制格点退化三元组，以有理数精确运算符号为基准）检验四类定向谓词的判号稳定性（图5a）。"
                "未平移全局鞋带展开式在扰动ε = 10⁻⁷ m时即出现65.20%符号误判，ε ≤ 10⁻⁹ m时误判率达76.80%～78.00%；常规差向量行列式与质心平移双精度在ε = 10⁻¹¹～10⁻¹³ m档位仍分别出现24.85%与5.90%误判；"
                "本文采用的三级自适应精确谓词在6个档位共12 000组测试三元组中均未出现符号误判（误判组数0 / 12 000），单次调用平均耗时1.54～6.11 ns。"
            ),
        },
        {
            "type": "figure",
            "id": "图5",
            "title": "百万米级大坐标定向谓词符号误判率与C++20核心引擎构网性能扩展对比",
            "path": "fig5_predicates_and_perf.png",
            "width_cm": 14.4,
        },
        {
            "type": "p",
            "text": (
                "在同一硬件与编译环境（Apple M4 arm64十核处理器、16 GB内存、macOS平台，C++20内核采用Apple Clang 21.0以-std=c++20 -O3 -ffp-contract=off编译，Python 3.11 / SciPy 1.17）下，读取完全相同的USGS 3DEP 1 m真实裸地激光雷达点云字节流，对比自研C++20专用二维构网引擎与工程脚本常用科学计算基线SciPy/Qhull[30]（含Python解释器封装与通用高维凸包提升结构开销）在1 000～500 000点规模下的Delaunay构网耗时与峰值内存（表4、图5b）。"
                "C++20引擎在10万点仅耗时26.87 ms（较Qhull提速41.09倍），50万点仅耗时189.83 ms（提速23.36倍），峰值进程常驻内存（RSS）仅73.74 MB（较Qhull的1 057.70 MB降低14.3倍），凸包面积残差低于8.02×10⁻³%。"
                "此外，在50万点预构网格上执行1～8线程并行方量归约耗时由26.38 ms降至20.48 ms，跨线程浮点归约尾差不超过3.15×10⁻⁵ m³，满足铁路长大工点交互式实时复核需求。"
            ),
        },
        {
            "type": "table",
            "id": "表4",
            "title": "C++20核心引擎与SciPy/Qhull在大规模真实点云下的构网耗时与内存对比",
            "headers": [
                "点云规模\nN / 个",
                "C++20中位耗时\n（IQR）/ ms",
                "Qhull中位耗时\n（IQR）/ ms",
                "加速比",
                "峰值内存 C++ / Qhull\n（MB）",
                "面积残差\n（ppm）",
            ],
            "rows": t4_rows,
            "note": "注：测试平台为Apple M4（arm64，16 GB RAM，Clang 21.0 -O3）；各规模均执行1次预热+3次正式计时取中位数与四分位距（IQR）；1 ppm = 10⁻⁴%。",
        },
        {"type": "h2", "text": "4.2 两期实测基准漂移、RTK空间相关性与半波整流规律"},
        {
            "type": "p",
            "text": (
                "直接在加州高铁工况1B（85 074.94 m²、1 200内点）上开展300次蒙特卡洛RTK高程误差传播仿真，系统比较独立随机白噪声、指数高斯协方差空间相关噪声（相关长度L_c = 20、50、100 m）、微幅全局基准偏移（+2、+5、+10 mm）及本次实测若未配准的−80.86 mm真实沉降/基准偏置对挖、填、净方的影响（表5、图6）。"
            ),
        },
        {
            "type": "table",
            "id": "表5",
            "title": "加州高铁工况1B下RTK随机噪声、空间相关性与两期基准偏移的土方传递统计",
            "headers": [
                "误差类型",
                "高程幅值\n（mm）",
                "相关长度\nL_c / m",
                "挖/填/净方均值\n（m³）",
                "挖/填/净方标准差\n（m³）",
            ],
            "rows": t5_rows,
            "note": "注：随机与空间相关工况各执行300次蒙特卡洛仿真并经k=12 IDW传递至边界节点；全局基准偏移及未配准实测沉降差为确定性系统偏置。",
        },
        {
            "type": "figure",
            "id": "图6",
            "title": "加州高铁工况1B下空间相关噪声放大、外围不变地物两期基准配准诊断与零线半波整流验证",
            "path": "fig6_uncertainty_and_noise.png",
            "width_cm": 14.4,
        },
        {
            "type": "p",
            "text": (
                "由表5与图6可归纳出两期土方收方中的误差量级关系："
                "（1）空间相关高程误差的传递标准差显著大于独立白噪声：当RTK高程中误差为10 mm时，独立白噪声引起的净方标准差仅为23.96 m³（占挖填总量的0.009%）；当大气延迟或基站起算波动使误差在L_c = 100 m尺度上呈现空间相关时，净方标准差增大18.8倍至450.81 m³（σ_z = 4 mm时亦增大18.0倍至186.71 m³）。"
                "（2）跨期垂向基准系统偏置是影响两期净方精度的首要因素：+2、+5、+10 mm的全局基准偏移分别产生+171、+426与+851 m³的确定性净方偏差（近似服从A·δ ≈ 85 075 × δ）；"
                f"在本次弗雷斯诺工点实测数据中，若未利用外围295 857个稳定地物像元（图6b直方图）检出并改正−80.86 mm沉降与基准综合偏移，工况1B净方将由19 558 m³增至26 438 m³，引入+{d81_net:,.0f} m³（相当于参照净方的+{d81_pct:.1f}%）的系统偏差，约为10 mm独立RTK随机噪声标准差的287倍。".replace(",", " ")
                + "（3）逐点零线半波整流核验（图6b内嵌图）显示，在σ_z = 4～30 mm各档位下，式(8)解析积分值与300次蒙特卡洛均值之差均小于0.67 m³（相对差异介于6.8×10⁻⁷%～5.3×10⁻⁴%，处于随机抽样标准误范围内）；同时由于式(9)重心插值对顶点方差的平滑作用，测点级随机噪声引入的期望填方正偏明显小于逐像元施噪。另在20组受控多地形留出试验（400～1 600点）中，式(6)Richardson外推使挖、填方RMSE下降42.79%～70.62%，95%置信区间经验覆盖率为95%～100%，但在随机布点下净方RMSE上升34.59%～35.44%，因此软件仅对挖、填分量启用外推纠偏，净方保持两分量直接相减守恒。"
            ),
        },
        {"type": "h2", "text": "4.3 共形显著性变化检测、闭环补测与20万点机载点云抽稀"},
        {
            "type": "p",
            "text": (
                "在两期地形变化显著性检验中（图7a），先在10组受控配对地形（400～1 600测点）上对比：传统固定高斯阈值（1.96√2 σ_m = 55.4 mm）在400点随机布点下产生34.09%的不变区误报面积，而式(11)分割共形阈值将三类布点下的不变区误报率控制在0.02%～1.30%（变化区检出率83.4%～99.8%）；"
                "进一步对加州高铁施工区外围308 600个非施工像元按1∶1随机划分为独立校准集（154 300像元，标定95%共形阈值184.6 mm）与样本外测试集（154 300像元）进行检验：固定55.4 mm阈值受农田微起伏与植被残差影响，在测试集上产生31.21%的误报面积，而分割共形方法在样本外测试集上的实际误报率为4.91%，同时在工况1B施工区内保持88.74%的变化检出率。"
                "在15组受控地形的加密补测对比中，对各布局下需补测的算例，曲率加权策略（式(10)）均在有限轮次内收敛至目标置信区间（平均2.4～3.8轮），而随机加点策略收敛比例仅为36.4%～72.7%（平均4.5～6.9轮）。"
            ),
        },
        {
            "type": "figure",
            "id": "图7",
            "title": "分割共形变化显著性检验（受控地形与加州高铁样本外测试）及20万点机载点云抽稀对比",
            "path": "fig7_decision_and_thinning.png",
            "width_cm": 14.4,
        },
        {
            "type": "p",
            "text": (
                "针对无人机与机载激光雷达大体量点云导入场景，从加州高铁2021年裸地DEM（657 200个有效像元，含+11 m路堤边坡与−8 m深坑边坎）无放回随机抽取3组200 000点子云，对比式(12)自适应贪心TIN抽稀与等点数规则格网抽稀在容差τ = 0.08、0.15、0.30 m下的地形保持精度（表6、图7b）。"
                "试验显示：自适应贪心TIN分别保留原始点数的15.50%、7.36%与3.18%，全点云20万点最大逐点高程残差分别为0.087、0.150与0.300 m，挖填方量相对抽稀前全点云偏差分别为0.05%/0.01%、0.13%/0.12%与0.54%/0.09%；"
                "在相同保留点数约束下，规则格网因按固定空间步长均匀舍弃路堤坡肩与深坑陡坎特征点，全点云最大高程残差分别达到4.315、5.060与5.298 m（约为自适应TIN的17.7～49.6倍），方量相对偏差增至0.28%～1.09%。"
            ),
        },
        {
            "type": "table",
            "id": "表6",
            "title": "加州高铁20万点真实机载裸地点云等点数抽稀对比（3组均值）",
            "headers": [
                "高程容差\nτ / m",
                "抽稀方法",
                "保留点数\n（保留率）",
                "相对全点云挖/填\n误差（%）",
                "抽稀耗时\n（s）",
                "全点云最大\n残差（m）",
                "残差劣化\n倍数",
            ],
            "rows": t6_rows,
            "note": "注：3组随机种子各从加州高铁2021年657 200有效裸地像元中抽取200 000点+4角点；规则格网通过二分调参严格匹配与自适应TIN相同的保留点数。",
        },
        {
            "type": "p",
            "text": (
                "USGS 3DEP公开1 m裸地激光雷达DEM记录了加州高铁CP1跨线立交与取土深坑的两期宏观地形变化，但裸地滤波已剔除跨线桥梁上部结构与既有铁路轨面细节，且1 m格距对厘米级道床表层微起伏有一定平滑作用。"
                "在铁路施工现场应用本软件时，宜遵循“稳定控制点两期配准先行、坡肩坡脚与挡砟墙凹口特征线约束、曲率引导加密补测”的作业流程，结合高密RTK或车载/无人机点云容差抽稀接口完成站场与路基土方复核。"
            ),
        },

        # ================= 5 结论 =================
        {"type": "h1", "text": "5 结论"},
        {
            "type": "p",
            "text": (
                "（1）围绕两期土方计算中非凸边界界定、跨零填挖剖分、两期高程基准偏差与观测噪声、大坐标浮点判号四类误差来源，研制了跨平台C++20约束TIN土方计算软件tin-earthwork。在加州高铁CP1美利坚大道立交两期实测工况1A（25 192.25 m²）与1B（85 074.94 m²）上，桌面端构网与零线剖分耗时分别为0.1 ms与0.2 ms，有效计算面积与边界解析面积差值小于10⁻¹⁰ m²，C++20内核与独立双精度参考实现的方量差值不超过3.1×10⁻⁷ m³。"
            ),
        },
        {
            "type": "p",
            "text": (
                "（2）同源测点对比表明：约束零线TIN在工况1B挖/填/净方相对误差为2.03% / 1.45% / 0.42%，工况1A路堤填方与净方误差为1.87%与0.93%；独立2～20 m规则方格网（4邻近IDW四角均高法）在工况1A狭长排水沟挖方误差达14.39%～66.94%，20 m格距下工况1B净方误差为4.22%（约为约束TIN的10.0倍），未裁剪10 m外接方格网使工况1A面积多计22.7%。随内点由200加密至3 200，约束零线TIN误差单调降至0.68%（收敛阶α = 1.69，R² = 0.990），独立5、10、20 m规则方格网则分别停滞于1.90%、3.10%与7.80%，25 m与50 m横断面法在高密区出现非单调回弹。试验同时表明，“借TIN面采高”校核口径不能反映独立规则方格网的真实重采样偏差。"
            ),
        },
        {
            "type": "p",
            "text": (
                "（3）包围盒归一化结合三级自适应精确谓词在百万米级UTM 11N坐标下的6档共12 000组近共线与退化格点测试中未出现符号误判（未平移全局鞋带式误判率达78.00%）；50万真实点云C++20构网中位耗时189.83 ms、峰值内存73.74 MB，较SciPy/Qhull提速23.36倍、内存占用降低14.3倍，8线程并行方量归约耗时20.48 ms（跨线程浮点归约尾差不超过3.15×10⁻⁵ m³）。"
            ),
        },
        {
            "type": "p",
            "text": (
                "（4）跨期高程基准未配准是两期土方净方计量的主要系统误差源：在本次实测工点中，若未改正外围295 857个稳定像元检出的−80.86 mm沉降与基准偏移，工况1B净方将多计+6 880 m³（+33.2%），约为10 mm独立RTK随机噪声标准差（23.96 m³）的287倍，而空间相关噪声（L_c = 100 m）使净方标准差增大18.8倍；分割共形显著性检验在154 300个样本外测试像元上将不变区误报率由固定阈值的31.21%降至4.91%（施工区检出率88.74%）；在20万点加州高铁裸地点云抽稀中，自适应贪心TIN保留3.18%～15.50%测点即可将全点云最大高程残差控制在0.087～0.300 m，较等点数规则格网抽稀降低17.7～49.6倍。"
            ),
        },
    ]

    return {"meta": meta, "sections": sections, "refs": STANDARD_REFS}


# ==============================================================================
# OOXML Helpers (100% aligned with 《附件2：论文格式相关要求》)
# ==============================================================================
SUBSCRIPT = str.maketrans("₀₁₂₃₄₅₆₇₈₉ᵢ₊₋", "0123456789i+−")
SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻·ᵖ⁽ᵏ⁾", "0123456789−.p(k)")
SUB_RUN = r"[₀₁₂₃₄₅₆₇₈₉ᵢ₊₋]+"
SUP_RUN = r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁻ᵖ⁽ᵏ⁾]+(?:·[⁰¹²³⁴⁵⁶⁷⁸⁹]+)*"

_NOBREAK_TOKENS = (
    "C++20",
    "tin-earthwork",
    "tin_earthwork_cass",
    "tin_earthwork_cli",
    "106-bit",
    "Double-Double",
    "IEEE-754",
    "RTK-GNSS",
    "BRIO+Hilbert",
    "EPSG:26911",
    "SHA-256",
    "Stage-3",
    "TB 10414—2018",
    "TB 10101—2018",
    "GB 50026—2020",
    "CA_FEMAR9Fresno_2019_D20",
    "CA_SanJoaquin_2021_A21",
)


def protect_thousands_nbsp(text: str) -> str:
    # Protect thousands spaces with NBSP and prevent mid-number breaks in CJK justified paragraphs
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
    # Bind numbers/exponents tightly to SI units so units never orphan onto a new line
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
        r"(h\u0302_IDW|h\u0304_c|h\u0302|h\u0304|B\u0304|V\u0302_R|V\u0302|\[\d+(?:[\-,—]\d+)*\]|"
        + SUB_RUN + "|" + SUP_RUN
        + r"|(?<![A-Za-z0-9_])(?:[A-Za-zΔγσεαwℝ∑Σ])\^\{[^}]+\}"
        + r"|(?<![A-Za-z0-9_])(?:det|[A-Za-zΔγσεαδΩwZEVBNLsqugITBRdκσ∑Σ])_\{[^}]+\}"
        + r"|(?<![A-Za-z0-9_])(?:det|[A-Za-zΔγσεαδΩwZEVBNLsqugITBRdκσ])_[A-Za-z0-9+−\-]+(?![A-Za-z0-9_]))"
    )
    tokens = re.split(pattern, text)
    out: List[str] = []

    def emit(
        val: str,
        bold: bool = False,
        italic: bool = base_italic,
        vert: str = "",
        c: str = color,
        sz: int = size_hp,
        pos: int = 0,
    ) -> None:
        if not val:
            return
        b_xml = "<w:b/>" if bold else ""
        i_xml = "<w:i/>" if italic else ""
        v_xml = f'<w:vertAlign w:val="{vert}"/>' if vert else ""
        p_xml = f'<w:position w:val="{pos}"/>' if pos else ""
        hl_xml = f'<w:highlight w:val="{highlight}"/>' if highlight else ""
        rpr = (
            f"<w:rPr>"
            f'<w:rFonts w:ascii="{font_en}" w:hAnsi="{font_en}" w:eastAsia="{font_zh}" w:cs="{font_en}"/>'
            f"{b_xml}{i_xml}"
            f'<w:color w:val="{c}"/>'
            f'<w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/>'
            f"{hl_xml}{v_xml}{p_xml}"
            f"</w:rPr>"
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
                f'<m:e><m:r><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr>'
                "<m:t>h</m:t></m:r></m:e></m:acc></m:e>"
                f'<m:sub><m:r><m:rPr><m:nor/></m:rPr><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr>'
                "<m:t>IDW</m:t></m:r></m:sub></m:sSub></m:oMath>"
            )
        elif tok == "B\u0304":
            h_sz = max(16, size_hp - 2)
            out.append(
                '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                '<m:bar><m:barPr><m:pos m:val="top"/></m:barPr>'
                f'<m:e><m:r><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr>'
                "<m:t>B</m:t></m:r></m:e></m:bar></m:oMath>"
            )
        elif tok == "h\u0304_c":
            h_sz = max(16, size_hp - 2)
            out.append(
                '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                "<m:sSub><m:e>"
                '<m:bar><m:barPr><m:pos m:val="top"/></m:barPr>'
                f'<m:e><m:r><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr>'
                "<m:t>h</m:t></m:r></m:e></m:bar></m:e>"
                f'<m:sub><m:r><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr>'
                "<m:t>c</m:t></m:r></m:sub></m:sSub></m:oMath>"
            )
        elif tok == "h\u0302":
            h_sz = max(16, size_hp - 2)
            out.append(
                '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                '<m:acc><m:accPr><m:chr m:val="^"/></m:accPr>'
                f'<m:e><m:r><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr>'
                "<m:t>h</m:t></m:r></m:e></m:acc></m:oMath>"
            )
        elif tok == "h\u0304":
            h_sz = max(16, size_hp - 2)
            out.append(
                '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                '<m:bar><m:barPr><m:pos m:val="top"/></m:barPr>'
                f'<m:e><m:r><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr>'
                "<m:t>h</m:t></m:r></m:e></m:bar></m:oMath>"
            )
        elif tok == "V\u0302_R":
            h_sz = max(16, size_hp - 2)
            out.append(
                '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                "<m:sSub><m:e>"
                '<m:acc><m:accPr><m:chr m:val="^"/></m:accPr>'
                f'<m:e><m:r><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr>'
                "<m:t>V</m:t></m:r></m:e></m:acc></m:e>"
                f'<m:sub><m:r><m:rPr><m:nor/></m:rPr><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr>'
                "<m:t>R</m:t></m:r></m:sub></m:sSub></m:oMath>"
            )
        elif tok == "V\u0302":
            h_sz = max(16, size_hp - 2)
            out.append(
                '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                '<m:acc><m:accPr><m:chr m:val="^"/></m:accPr>'
                f'<m:e><m:r><w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr>'
                "<m:t>V</m:t></m:r></m:e></m:acc></m:oMath>"
            )
        elif ord(tok[0]) in SUBSCRIPT:
            emit(tok.translate(SUBSCRIPT), bold=base_bold, vert="subscript")
        elif ord(tok[0]) in SUPERSCRIPT:
            emit(tok.translate(SUPERSCRIPT), bold=base_bold, vert="superscript")
        elif format_citations and re.fullmatch(r"\[\d+(?:[\-,—]\d+)*\]", tok):
            emit(tok, bold=base_bold, vert="superscript", sz=max(14, size_hp - 4))
        elif "^{" in tok and tok.endswith("}"):
            bp, sp = tok.split("^{", 1)
            sp = sp[:-1].replace("-", "−")
            emit(bp, bold=base_bold, italic=(bp not in ("ℝ", "∑", "Σ", "Ω")))
            emit(sp, bold=base_bold, vert="superscript", sz=max(14, size_hp - 4))
        elif "_" in tok and re.fullmatch(r"(?:det|[A-Za-zΔγσεαδΩwZEVBNLsqugITBRdκσ∑Σ])_(?:\{[^}]+\}|[A-Za-z0-9+−\-]+)", tok):
            bp, sp = tok.split("_", 1)
            sp = sp.strip("{}").replace("-", "−")
            emit(bp, bold=base_bold, italic=(bp not in ("det", "ℝ", "∑", "Σ", "Ω")))
            emit(sp, bold=base_bold, vert="subscript", sz=max(14, size_hp - 4))
        else:
            emit(tok, bold=base_bold)
    return "".join(out)


def make_para(
    runs_xml: str,
    *,
    align: str = "both",
    first_line_chars: int = 0,
    first_line_twips: int = 0,
    left_twips: int = 0,
    hanging_twips: int = 0,
    before_twips: int = 0,
    after_twips: int = 0,
    line: int = 360,
    line_rule: str = "auto",
    keep_next: bool = False,
    keep_lines: bool = False,
) -> str:
    ppr = ["<w:pPr>"]
    if keep_next:
        ppr.append("<w:keepNext/>")
    if keep_lines:
        ppr.append("<w:keepLines/>")
    ppr.append('<w:snapToGrid w:val="0"/>')
    ppr.append(
        f'<w:spacing w:before="{before_twips}" w:after="{after_twips}" '
        f'w:line="{line}" w:lineRule="{line_rule}"/>'
    )
    ind_attrs: List[str] = []
    if left_twips:
        ind_attrs.append(f'w:left="{left_twips}"')
    if hanging_twips:
        ind_attrs.append(f'w:hanging="{hanging_twips}"')
    if not hanging_twips:
        if first_line_twips:
            ind_attrs.append(f'w:firstLine="{first_line_twips}"')
        if first_line_chars:
            ind_attrs.append(f'w:firstLineChars="{first_line_chars}"')
    if ind_attrs:
        ppr.append(f'<w:ind {" ".join(ind_attrs)}/>')
    ppr.append(f'<w:jc w:val="{align}"/>')
    ppr.append("</w:pPr>")
    return f"<w:p>{''.join(ppr)}{runs_xml}</w:p>"


def word_math(node: ET.Element, *, italic: bool = False, bold: bool = False, sz: int = 22) -> str:
    def _emit_run(tok: str) -> str:
        m_rpr = ""
        if bold:
            m_rpr = '<m:rPr><m:sty m:val="b"/></m:rPr>'
        elif not italic and re.fullmatch(r"[A-Za-z]+", tok):
            m_rpr = '<m:rPr><m:nor/></m:rPr>'
        return (
            f'<m:r>{m_rpr}<w:rPr><w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/></w:rPr>'
            f'<m:t xml:space="preserve">{xml_esc(tok)}</m:t></m:r>'
        )

    def tokens(text: str | None) -> List[str]:
        if not text:
            return []
        raw_toks = re.findall(r"\d+(?:\.\d+)?|[A-Za-z]+|[\u0370-\u03ff\u2200-\u22ff]|.", text)
        return [_emit_run(t) for t in raw_toks]

    parts = tokens(node.text)
    children = list(node)
    idx = 0
    while idx < len(children):
        child = children[idx]
        if child.get("class") == "frac":
            num, den = child
            parts.append(
                f"<m:f><m:num>{word_math(num, italic=italic, bold=bold, sz=sz)}</m:num>"
                f"<m:den>{word_math(den, italic=italic, bold=bold, sz=sz)}</m:den></m:f>"
            )
            parts.extend(tokens(child.tail))
            idx += 1
        elif child.get("class") == "bar":
            parts.append(
                f'<m:bar><m:barPr><m:pos m:val="top"/></m:barPr>'
                f'<m:e>{word_math(child, italic=italic, bold=bold, sz=sz)}</m:e></m:bar>'
            )
            parts.extend(tokens(child.tail))
            idx += 1
        elif child.get("class") == "hat":
            parts.append(
                f'<m:acc><m:accPr><m:chr m:val="^"/></m:accPr>'
                f'<m:e>{word_math(child, italic=italic, bold=bold, sz=sz)}</m:e></m:acc>'
            )
            parts.extend(tokens(child.tail))
            idx += 1
        elif child.get("class") == "sqrt":
            parts.append(
                f'<m:rad><m:radPr><m:degHide m:val="1"/></m:radPr><m:deg/>'
                f'<m:e>{word_math(child, italic=italic, bold=bold, sz=sz)}</m:e></m:rad>'
            )
            parts.extend(tokens(child.tail))
            idx += 1
        elif child.tag in ("sub", "sup"):
            base = parts.pop() if parts else ""
            if not base:
                raise ValueError(f"Empty base for <{child.tag}> in OMML")
            if (
                not (child.tail or "")
                and idx + 1 < len(children)
                and children[idx + 1].tag in ("sub", "sup")
                and children[idx + 1].tag != child.tag
            ):
                nxt = children[idx + 1]
                sub_el = child if child.tag == "sub" else nxt
                sup_el = nxt if child.tag == "sub" else child
                parts.append(
                    f"<m:sSubSup><m:e>{base}</m:e>"
                    f"<m:sub>{word_math(sub_el, italic=italic, bold=bold, sz=sz)}</m:sub>"
                    f"<m:sup>{word_math(sup_el, italic=italic, bold=bold, sz=sz)}</m:sup></m:sSubSup>"
                )
                parts.extend(tokens(nxt.tail))
                idx += 2
            else:
                name = "sSub" if child.tag == "sub" else "sSup"
                parts.append(
                    f"<m:{name}><m:e>{base}</m:e>"
                    f"<m:{child.tag}>{word_math(child, italic=italic, bold=bold, sz=sz)}</m:{child.tag}></m:{name}>"
                )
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
    equations = []
    for line in eq_html.split("<br/>"):
        node = ET.fromstring("<math>" + html.unescape(line).replace("\u2002", "   ") + "</math>")
        math_xml = (
            '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
            + word_math(node, sz=22)
            + "</m:oMath>"
        )
        equations.append(
            f'<w:p><w:pPr><w:snapToGrid w:val="0"/><w:spacing w:before="40" w:after="40" w:line="280" w:lineRule="auto"/>'
            f'<w:jc w:val="center"/></w:pPr>{math_xml}</w:p>'
        )
    r_eq = "".join(equations)
    r_num = make_runs(eq_num, font_zh="宋体", font_en="Times New Roman", size_hp=24)
    return f"""
    <w:tbl>
      <w:tblPr>
        <w:tblW w:w="{w_pad + w_eq + w_num}" w:type="dxa"/>
        <w:tblLayout w:type="fixed"/>
        <w:tblBorders>
          <w:top w:val="none"/><w:left w:val="none"/><w:bottom w:val="none"/>
          <w:right w:val="none"/><w:insideH w:val="none"/><w:insideV w:val="none"/>
        </w:tblBorders>
        <w:tblCellMar><w:top w:w="40" w:type="dxa"/><w:bottom w:w="40" w:type="dxa"/></w:tblCellMar>
      </w:tblPr>
      <w:tblGrid><w:gridCol w:w="{w_pad}"/><w:gridCol w:w="{w_eq}"/><w:gridCol w:w="{w_num}"/></w:tblGrid>
      <w:tr>
        <w:trPr><w:cantSplit/></w:trPr>
        <w:tc><w:tcPr><w:tcW w:w="{w_pad}" w:type="dxa"/><w:vAlign w:val="center"/></w:tcPr><w:p/></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="{w_eq}" w:type="dxa"/><w:vAlign w:val="center"/></w:tcPr>{r_eq}</w:tc>
        <w:tc><w:tcPr><w:tcW w:w="{w_num}" w:type="dxa"/><w:vAlign w:val="center"/></w:tcPr>{make_para(r_num, align="right", before_twips=0, after_twips=0, line=260, line_rule="auto")}</w:tc>
      </w:tr>
    </w:tbl>
    """


def make_three_line_table(headers: List[str], rows: List[List[str]], tbl_id: str, has_note: bool = False) -> str:
    total_w = 8306
    ncols = len(headers)
    if tbl_id == "表1":
        col_ws = [1280, 2400, 2240, 2386]
        sz_hp = 18
    elif tbl_id == "表2":
        col_ws = [1680, 2010, 1280, 2056, 1280]
        sz_hp = 15
    elif tbl_id == "表3":
        col_ws = [1060, 780, 810, 810, 810, 810, 810, 810, 800, 806]
        sz_hp = 16
    elif tbl_id == "表4":
        col_ws = [1120, 1480, 1660, 980, 1920, 1146]
        sz_hp = 18
    elif tbl_id == "表5":
        col_ws = [1580, 820, 820, 2820, 2266]
        sz_hp = 17
    elif tbl_id == "表6":
        col_ws = [900, 1520, 1500, 1440, 920, 1020, 1006]
        sz_hp = 17
    else:
        col_ws = [total_w // ncols] * ncols
        sz_hp = 18
    assert sum(col_ws) == total_w, f"{tbl_id} widths sum {sum(col_ws)} != {total_w}"

    grid_xml = "".join(f'<w:gridCol w:w="{w}"/>' for w in col_ws)
    hdr_cells = []
    for i, h in enumerate(headers):
        paras = []
        for ln in h.split("\n"):
            runs = make_runs(ln, font_zh="宋体", font_en="Times New Roman", size_hp=sz_hp, base_bold=True)
            paras.append(make_para(runs, align="center", before_twips=0, after_twips=0, line=225, line_rule="auto", keep_next=True))
        hdr_cells.append(f"""
        <w:tc>
          <w:tcPr>
            <w:tcW w:w="{col_ws[i]}" w:type="dxa"/>
            <w:tcBorders>
              <w:top w:val="single" w:sz="12" w:space="0" w:color="000000"/>
              <w:bottom w:val="single" w:sz="6" w:space="0" w:color="000000"/>
              <w:left w:val="none"/><w:right w:val="none"/>
            </w:tcBorders>
            <w:vAlign w:val="center"/>
          </w:tcPr>
          {''.join(paras)}
        </w:tc>
        """)
    trs = [f'<w:tr><w:trPr><w:tblHeader/><w:cantSplit/></w:trPr>{"".join(hdr_cells)}</w:tr>']

    for r_i, row in enumerate(rows):
        is_last = r_i == len(rows) - 1
        is_summary = (tbl_id == "表3" and r_i >= len(rows) - 2)
        is_divider_top = (
            (tbl_id == "表3" and r_i == len(rows) - 2)
            or (tbl_id == "表2" and r_i in (4, len(rows) - 1))
            or (tbl_id == "表5" and r_i == len(rows) - 1)
        )
        is_highlight_row = (tbl_id == "表2" and r_i in (0, 1)) or (tbl_id == "表5" and r_i == len(rows) - 1)
        row_keep_next = (not is_last) or has_note
        cells = []
        for c_i, val in enumerate(row):
            if tbl_id == "表1" or c_i == 0 or (tbl_id == "表6" and c_i == 1):
                align = "left"
            else:
                align = "center"
            runs = make_runs(val, font_zh="宋体", font_en="Times New Roman", size_hp=sz_hp, base_bold=(is_summary or is_highlight_row))
            top_b = '<w:top w:val="single" w:sz="4" w:space="0" w:color="888888"/>' if is_divider_top else '<w:top w:val="none"/>'
            bot_b = '<w:bottom w:val="single" w:sz="12" w:space="0" w:color="000000"/>' if is_last else '<w:bottom w:val="none"/>'
            cells.append(f"""
            <w:tc>
              <w:tcPr>
                <w:tcW w:w="{col_ws[c_i]}" w:type="dxa"/>
                <w:tcBorders>{top_b}{bot_b}<w:left w:val="none"/><w:right w:val="none"/></w:tcBorders>
                <w:vAlign w:val="center"/>
              </w:tcPr>
              {make_para(runs, align=align, before_twips=0, after_twips=0, line=220, line_rule="auto", keep_next=row_keep_next)}
            </w:tc>
            """)
        trs.append(f'<w:tr><w:trPr><w:cantSplit/></w:trPr>{"".join(cells)}</w:tr>')

    return f"""
    <w:tbl>
      <w:tblPr>
        <w:tblW w:w="{total_w}" w:type="dxa"/>
        <w:jc w:val="center"/>
        <w:tblLayout w:type="fixed"/>
        <w:tblBorders>
          <w:top w:val="single" w:sz="12" w:space="0" w:color="000000"/>
          <w:bottom w:val="single" w:sz="12" w:space="0" w:color="000000"/>
          <w:left w:val="none"/><w:right w:val="none"/>
          <w:insideH w:val="none"/><w:insideV w:val="none"/>
        </w:tblBorders>
        <w:tblCellMar>
          <w:top w:w="52" w:type="dxa"/><w:bottom w:w="52" w:type="dxa"/>
          <w:left w:w="32" w:type="dxa"/><w:right w:w="32" w:type="dxa"/>
        </w:tblCellMar>
      </w:tblPr>
      <w:tblGrid>{grid_xml}</w:tblGrid>
      {''.join(trs)}
    </w:tbl>
    """


def make_inline_image(rid: str, docpr_id: int, name: str, png_path: Path, width_cm: float = 14.2) -> str:
    pw, ph = png_dimensions(png_path)
    cx = int(width_cm * 360000)
    cy = int(cx * (ph / pw))
    return f"""
    <w:p>
      <w:pPr><w:snapToGrid w:val="0"/><w:keepNext/><w:spacing w:before="140" w:after="60" w:line="240" w:lineRule="auto"/><w:jc w:val="center"/></w:pPr>
      <w:r>
        <w:drawing>
          <wp:inline distT="0" distB="0" distL="0" distR="0"
                     xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">
            <wp:extent cx="{cx}" cy="{cy}"/>
            <wp:effectExtent l="0" t="0" r="0" b="0"/>
            <wp:docPr id="{docpr_id}" name="{xml_esc(name)}"/>
            <wp:cNvGraphicFramePr><a:graphicFrameLocks xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" noChangeAspect="1"/></wp:cNvGraphicFramePr>
            <a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
              <a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">
                <pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">
                  <pic:nvPicPr><pic:cNvPr id="{docpr_id}" name="{xml_esc(name)}"/><pic:cNvPicPr/></pic:nvPicPr>
                  <pic:blipFill>
                    <a:blip r:embed="{rid}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/>
                    <a:stretch><a:fillRect/></a:stretch>
                  </pic:blipFill>
                  <pic:spPr>
                    <a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>
                    <a:prstGeom prst="rect"><a:avLst/></a:prstGeom>
                  </pic:spPr>
                </pic:pic>
              </a:graphicData>
            </a:graphic>
          </wp:inline>
        </w:drawing>
      </w:r>
    </w:p>
    """


def export_standard_docx(doc: Dict[str, Any]) -> None:
    m = doc["meta"]
    body: List[str] = []
    media: List[Tuple[str, str, Path]] = []
    next_rid = 3
    docpr_id = 1

    # 1. 论文题目：三号标宋 (16 pt = sz 32, 方正小标宋简体), 居中
    body.append(
        make_para(
            make_runs(m["title"], font_zh="方正小标宋简体", font_en="Times New Roman", size_hp=32),
            align="center", before_twips=0, after_twips=140, line=360, line_rule="auto", keep_next=True,
        )
    )

    # 2. 作者姓名、职称、单位：小四号仿宋 (12 pt = sz 24, 仿宋), 居中
    author_runs: List[str] = []
    for idx, (name, title_placeholder) in enumerate(m["authors"]):
        if idx > 0:
            author_runs.append(make_runs("　", font_zh="仿宋", size_hp=24))
        author_runs.append(make_runs(f"{name}（", font_zh="仿宋", size_hp=24))
        author_runs.append(make_runs(title_placeholder, font_zh="仿宋", size_hp=24, highlight="yellow"))
        author_runs.append(make_runs("）", font_zh="仿宋", size_hp=24))
    body.append(make_para("".join(author_runs), align="center", before_twips=0, after_twips=40, line=360, line_rule="auto", keep_next=True))
    body.append(make_para(make_runs(m["unit"], font_zh="仿宋", size_hp=24), align="center", before_twips=0, after_twips=160, line=360, line_rule="auto", keep_next=True))

    # 3. 论文摘要：五号黑体 (10.5 pt = sz 21), 顶格, 转行齐字 (630 twips)
    body.append(
        make_para(
            make_runs("摘要：" + m["abstract"], font_zh="黑体", font_en="Times New Roman", size_hp=21),
            align="both", left_twips=630, hanging_twips=630, before_twips=40, after_twips=80, line=360, line_rule="auto",
        )
    )

    # 4. 关键词：五号黑体 (10.5 pt = sz 21), 顶格, 各关键词间空一字
    body.append(
        make_para(
            make_runs("关键词：" + m["keywords"], font_zh="黑体", font_en="Times New Roman", size_hp=21),
            align="left", left_twips=840, hanging_twips=840, before_twips=0, after_twips=160, line=360, line_rule="auto",
        )
    )

    # 5. 正文 + 图表 + 公式
    for blk in doc["sections"]:
        t = blk["type"]
        if t == "h1":
            body.append(make_para(make_runs(blk["text"], font_zh="黑体", font_en="Times New Roman", size_hp=28, base_bold=True), align="left", before_twips=180, after_twips=60, line=360, line_rule="auto", keep_next=True))
        elif t == "h2":
            body.append(make_para(make_runs(blk["text"], font_zh="黑体", font_en="Times New Roman", size_hp=24, base_bold=True), align="left", before_twips=120, after_twips=40, line=360, line_rule="auto", keep_next=True))
        elif t == "p":
            body.append(make_para(make_runs(blk["text"], font_zh="宋体", font_en="Times New Roman", size_hp=24), align="both", first_line_twips=480, first_line_chars=200, before_twips=0, after_twips=0, line=360, line_rule="auto"))
        elif t == "eq":
            body.append(make_equation(blk["html"], blk["num"]))
        elif t == "table":
            cap_runs = make_runs(f"{blk['id']}  {blk['title']}", font_zh="楷体", font_en="Times New Roman", size_hp=21)
            body.append(make_para(cap_runs, align="center", before_twips=140, after_twips=60, line=300, line_rule="auto", keep_next=True))
            body.append(make_three_line_table(blk["headers"], blk["rows"], blk["id"], has_note=bool(blk.get("note"))))
            if blk.get("note"):
                note_runs = make_runs(blk["note"], font_zh="宋体", font_en="Times New Roman", size_hp=18)
                body.append(make_para(note_runs, align="both", before_twips=40, after_twips=120, line=260, line_rule="auto", keep_lines=True))
            else:
                body.append(make_para("", align="left", before_twips=0, after_twips=80, line=120, line_rule="exact"))
        elif t == "figure":
            src_png = FIG_DIR / blk["path"]
            assert src_png.exists(), f"Missing figure: {src_png}"
            assert src_png.stat().st_size >= 1_048_576, f"Figure < 1 MB: {src_png} ({src_png.stat().st_size} B)"
            rid = f"rId{next_rid}"
            next_rid += 1
            mname = f"image{docpr_id}.png"
            media.append((rid, mname, src_png))
            body.append(make_inline_image(rid, docpr_id, blk["id"], src_png, width_cm=blk["width_cm"]))
            docpr_id += 1
            cap_runs = make_runs(f"{blk['id']}  {blk['title']}", font_zh="楷体", font_en="Times New Roman", size_hp=21)
            body.append(make_para(cap_runs, align="center", before_twips=20, after_twips=140, line=300, line_rule="auto"))

    # 6. 参考文献：5号楷体
    body.append(make_para(make_runs("参考文献", font_zh="黑体", font_en="Times New Roman", size_hp=28, base_bold=True), align="left", before_twips=200, after_twips=80, line=360, line_rule="auto", keep_next=True))
    for ref in doc["refs"]:
        runs = make_runs(ref, font_zh="楷体", font_en="Times New Roman", size_hp=21, format_citations=False)
        body.append(make_para(runs, align="both", left_twips=420, hanging_twips=420, before_twips=0, after_twips=40, line=300, line_rule="auto", keep_lines=True))

    sect_pr = """
    <w:sectPr>
      <w:footerReference w:type="default" r:id="rId2"/>
      <w:pgSz w:w="11906" w:h="16838"/>
      <w:pgMar w:top="1440" w:bottom="1440" w:left="1800" w:right="1800" w:header="851" w:footer="992" w:gutter="0"/>
      <w:cols w:space="425"/>
      <w:docGrid w:type="lines" w:linePitch="312"/>
    </w:sectPr>
    """

    document_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
            xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <w:body>
    {''.join(body)}
    {sect_pr}
  </w:body>
</w:document>
"""

    styles_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:docDefaults>
    <w:rPrDefault>
      <w:rPr>
        <w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体" w:hAnsi="Times New Roman" w:cs="Times New Roman"/>
        <w:sz w:val="24"/><w:szCs w:val="24"/>
        <w:lang w:val="en-US" w:eastAsia="zh-CN"/>
      </w:rPr>
    </w:rPrDefault>
  </w:docDefaults>
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
</w:styles>
"""

    footer_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:p>
    <w:pPr><w:jc w:val="center"/></w:pPr>
    <w:r><w:fldChar w:fldCharType="begin"/></w:r>
    <w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>
    <w:r><w:fldChar w:fldCharType="separate"/></w:r>
    <w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/><w:sz w:val="21"/><w:color w:val="222222"/></w:rPr><w:t>1</w:t></w:r>
    <w:r><w:fldChar w:fldCharType="end"/></w:r>
  </w:p>
</w:ftr>
"""

    rels = [
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>',
    ]
    for rid, mname, _ in media:
        rels.append(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{mname}"/>')

    doc_rels_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(rels) + "</Relationships>"
    root_rels_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
    ct_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Default Extension="png" ContentType="image/png"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
  <Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>
</Types>
"""

    OUT_DOCX.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT_DOCX.parent) as tmp:
        pkg = Path(tmp) / "cahsr_first_principles_paper.docx"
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
            if zf.testzip() is not None:
                raise ValueError("Corrupt DOCX ZIP package")
            for part in zf.namelist():
                if part.endswith((".xml", ".rels")):
                    ET.fromstring(zf.read(part))
        pkg.replace(OUT_DOCX)

    print(f"Wrote CAHSR First-Principles DOCX: {OUT_DOCX} ({OUT_DOCX.stat().st_size / 1024 / 1024:.2f} MB)")


def verify_docx(doc: Dict[str, Any]) -> None:
    m = doc["meta"]
    title_len = len(m["title"])
    assert title_len <= 20, f"Title exceeds 20 chars: {title_len}"
    assert 1 <= len(m["authors"]) <= 3

    a = m["abstract"]
    cjk_and_punct = re.findall(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]", a)
    ascii_words = re.findall(r"[A-Za-z0-9_]+(?:[.\-+][A-Za-z0-9_]+)*", a)
    ms_word_count = len(cjk_and_punct) + len(ascii_words)
    print(f"Title len: {title_len} chars | Abstract MS-Word 字数 ≈ {ms_word_count} (CJK+punct={len(cjk_and_punct)}, ASCII={len(ascii_words)})")
    assert 260 <= ms_word_count <= 385, f"Abstract word count out of ~300 target: {ms_word_count}"

    kws = [k.replace("\u2060", "") for k in m["keywords"].split("　")]
    assert 3 <= len(kws) <= 8 and "；" not in m["keywords"] and ";" not in m["keywords"]
    print(f"Keywords ({len(kws)}): {kws}")

    with zipfile.ZipFile(OUT_DOCX) as zf:
        media_entries = [i for i in zf.infolist() if i.filename.startswith("word/media/")]
        assert len(media_entries) == 7, f"Expected 7 embedded images, got {len(media_entries)}"
        for entry in media_entries:
            assert entry.file_size >= 1_048_576, f"Embedded image < 1 MB: {entry.filename} ({entry.file_size} B)"
            print(f"Embedded media OK: {entry.filename} = {entry.file_size / 1024 / 1024:.2f} MB")
        xml_str = zf.read("word/document.xml").decode("utf-8")
        assert "<wp:anchor" not in xml_str, "Found floating image"
        assert xml_str.count("<wp:inline") == 7, f"Expected 7 inline images, got {xml_str.count('<wp:inline')}"
        assert "<m:e></m:e>" not in xml_str, "Empty OMML base found"
        eq_tables = xml_str.count('<w:gridCol w:w="7026"/>')
        assert eq_tables == 12, f"Expected 12 equation blocks, got {eq_tables}"

    txt = subprocess.run(
        ["/usr/bin/textutil", "-convert", "txt", "-stdout", str(OUT_DOCX)],
        capture_output=True, text=True, check=True,
    ).stdout
    txt_norm = txt.replace("\u2060", "").replace("\u00a0", " ")
    forbidden = [
        "log2", "log₂", "六安电厂", "芜铜线", "卡洪山口", "Cajon Pass", "工程师",
        "0.00%", "0.000", "0.00 m", "5.00%", "100.0%", "第一性", "剥离", "不可约",
        "飙升", "跃升", "巨额", "尤为醒目", "零翻转", "零闭合差", "零失误", "！",
    ]
    hits = [w for w in forbidden if w.lower() in txt_norm.lower()]
    assert not hits, f"Forbidden stale trace found: {hits}"
    assert "_{" not in txt_norm and "^{" not in txt_norm and "V̂_" not in txt_norm and "h̄_" not in txt_norm and "ĥ_" not in txt_norm and "B̄" not in txt_norm, "Raw math markup found"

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
    assert cited_order == expected, f"Citation order mismatch: got {cited_order}, expected {expected}"
    for i in expected:
        assert f"[{i}]" in ref_part, f"Missing reference [{i}]"
    print(f"Citations & References OK: 1..{len(STANDARD_REFS)} strictly sequential and complete.")


def main() -> None:
    doc = build_doc_data()
    export_standard_docx(doc)
    verify_docx(doc)


if __name__ == "__main__":
    main()
