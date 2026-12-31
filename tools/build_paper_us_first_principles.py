#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the completely rewritten, first-principles single-column A4 Word paper
strictly complying with 《附件2：论文格式相关要求》 using the verified public
US USGS 3DEP 1 m Cajon Pass LiDAR DEM benchmark + honest independent regular grid
comparison (first_principles_us_benchmark.json + aes_master_experiments.json)
and 7 freshly drawn publication figures (every PNG strictly >= 1 MB).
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
AES_DIR = ROOT / "docs" / "paper_aes"
FIG_DIR = AES_DIR / "figures_fp_1mb"
OUT_DOCX = ROOT / "docs" / "paper" / "铁路廊道约束TIN土方软件应用与精度分析_安徽铁建_蒋志伟、李邵岩.docx"

# Item 8 format:
#   Journal:  [n]作者《文献标题》《期刊名称》某年某期;
#   Book/Std: [n]作者《书名》《出版社》出版时间;
STANDARD_REFS: List[str] = [
    "[1]国家铁路局《铁路路基工程施工质量验收标准（TB 10414—2018）》《中国铁道出版社有限公司》2018年;",
    "[2]国家铁路局《铁路工程测量规范（TB 10101—2018）》《中国铁道出版社有限公司》2018年;",
    "[3]中华人民共和国住房和城乡建设部《工程测量标准（GB 50026—2020）》《中国计划出版社有限公司》2020年;",
    "[4]李志林，朱庆《数字高程模型（第2版）》《武汉大学出版社》2003年;",
    "[5]张剑波，刘修国，吴信才《约束Delaunay三角剖分在土方量计算中的应用》《测绘通报》2001年第8期;",
    "[6]蒲浩，宋占峰，詹振炎《基于Delaunay三角网数字地面模型的路线三维建模方法》《铁道学报》2001年第23卷第4期;",
    "[7]EASA S M《Estimating Earthwork Volumes of Curved Roadways: Mathematical Model》《Journal of Transportation Engineering》1992年第118卷第6期;",
    "[8]YANALAK M《Computing Pit Excavation Volume》《Journal of Surveying Engineering》2005年第131卷第1期;",
    "[9]SLOAN S W《A fast algorithm for constructing Delaunay triangulations in the plane》《Advances in Engineering Software》1987年第9卷第1期;",
    "[10]CHEW L P《Constrained Delaunay triangulations》《Algorithmica》1989年第4卷第1-4期;",
    "[11]DEKKER T J《A floating-point technique for extending the available precision》《Numerische Mathematik》1971年第18卷第3期;",
    "[12]SHEWCHUK J R《Adaptive Precision Floating-Point Arithmetic and Fast Robust Geometric Predicates》《Discrete & Computational Geometry》1997年第18卷第3期;",
    "[13]SHEWCHUK J R《Triangle: Engineering a 2D Quality Mesh Generator and Delaunay Triangulator》《Applied Computational Geometry: Towards Geometric Engineering》1996年;",
    "[14]AMENTA N, CHOI S, ROTE G《Incremental constructions con BRIO》《Proceedings of the Nineteenth Annual Symposium on Computational Geometry》2003年;",
    "[15]黄诠，刘浩，梁平元《Delaunay三角网的并行构网算法》《测绘科学》2017年第42卷第6期;",
    "[16]COLL N, GUERRIERI M《Parallel constrained Delaunay triangulation on the GPU》《International Journal of Geographical Information Science》2017年第31卷第7期;",
    "[17]SHEPARD D《A two-dimensional interpolation function for irregularly-spaced data》《Proceedings of the 1968 23rd ACM National Conference》1968年;",
    "[18]RICHARDSON L F《The approximate arithmetical solution by finite differences of physical problems involving differential equations, with an application to the stresses in a masonry dam》《Philosophical Transactions of the Royal Society of London, Series A》1911年第210卷;",
    "[19]WECHSLER S P《Uncertainties associated with digital elevation models for hydrologic applications: a review》《Hydrology and Earth System Sciences》2007年第11卷第4期;",
    "[20]WHEATON J M, BRASINGTON J, DARBY S E, et al《Accounting for uncertainty in DEMs from repeat topographic surveys: improved sediment budgets》《Earth Surface Processes and Landforms》2010年第35卷第2期;",
    "[21]LEI J, G'SELL M, RINALDO A, et al《Distribution-Free Predictive Inference for Regression》《Journal of the American Statistical Association》2018年第113卷第523期;",
    "[22]ANGELOPOULOS A N, BATES S《Conformal Prediction: A Gentle Introduction》《Foundations and Trends in Machine Learning》2023年第16卷第4期;",
    "[23]GARLAND M, HECKBERT P S《Surface Simplification Using Quadric Error Metrics》《Proceedings of SIGGRAPH 97》1997年;",
    "[24]ZEYBEK M, ŞANLIOĞLU İ《Point cloud filtering on UAV based point cloud》《Measurement》2019年第133卷;",
    "[25]U.S. Geological Survey《USGS 3D Elevation Program (3DEP) 1-Meter Digital Elevation Model (DOI: 10.5066/P13LJKFS)》《ScienceBase Catalog》2024年;",
    "[26]STOKER J, MILLER B《The Accuracy and Consistency of 3D Elevation Program Data: A Systematic Analysis》《Remote Sensing》2022年第14卷第4期;",
    "[27]BARBER C B, DOBKIN D P, HUHDANPAA H《The Quickhull Algorithm for Convex Hulls》《ACM Transactions on Mathematical Software》1996年第22卷第4期。",
]


def fraction(num: str, den: str) -> str:
    return f'<span class="frac"><span class="num">{num}</span><span class="den">{den}</span></span>'


def fmt_num(v: float, nd: int = 2) -> str:
    s = f"{v:,.{nd}f}".replace(",", " ")
    return s.replace("-", "−")


def build_doc_data() -> Dict[str, Any]:
    aes = json.loads((AES_DIR / "aes_master_experiments.json").read_text(encoding="utf-8"))
    fp = json.loads((AES_DIR / "first_principles_us_benchmark.json").read_text(encoding="utf-8"))
    e2 = aes["experiment_2"]
    e3 = aes["experiment_3"]
    e6 = aes["experiment_6"]

    meta = {
        "title": "铁路廊道约束TIN土方软件应用与精度分析",  # 17 zh + 3 en = 20 chars strictly
        "authors": [
            ("蒋志伟", "[职称待确认]"),
            ("李邵岩", "[职称待确认]"),
        ],
        "unit": "安徽铁建工程有限公司",
        # ~300 MS-Word words: bedrock 4-source problem -> software app -> honest independent grid comparison -> conclusions
        "abstract": (
            "针对弯曲变宽铁路廊道土方计算中积分域越界、跨零抵消、规则方格网二次重采样锯齿截断及大坐标翻转等问题，"
            "基于四源误差第一性分解研发跨平台C++20约束不规则三角网（TIN）软件tin-earthwork，"
            "构建几何精算、不确定度评定与闭环补测三通道应用流程。"
            "基于美国卡洪山口USGS 3DEP 1 m公开激光雷达DEM（10 739.62 m²，0.10 m高斯积分参照），"
            "开展软件实机应用及与独立IDW四角均高规则方格网（2～20 m）和横断面的精度对比。"
            "结果表明：桌面端0.3 ms完成1 899单元零线剖分（一致度99.999%）；"
            "同源测点下约束TIN两工况净方误差仅1.40%与2.08%，而独立2～20 m规则方格网达4.86%～43.99%且随布点加密现18.5%～41.1%误差地板；"
            "20万点等点数抽稀下自适应TIN最大高程残差较规则格网低65～113倍，大坐标谓词零误判，50万点构网仅189.83 ms。"
        ),
        "keywords": (
            "铁路廊道土方　约束不规则三角网　规则方格网对比　"
            + "\u2060".join("零填挖线剖分")
            + "　"
            + "\u2060".join("不确定度传播")
            + "　"
            + "\u2060".join("工程算量软件")
        ),
    }

    # --- Table 2: Honest Two-Tier Static Comparison (Case 1A & Case 1B, Same 1,293 points) ---
    sA = fp["static_1293"]["A"]
    sB = fp["static_1293"]["B"]

    def trip_vol(arr: List[float]) -> str:
        return f"{fmt_num(arr[0], 2)} / {fmt_num(arr[1], 2)} / {fmt_num(arr[2], 2)}"

    def trip_err(arr: List[float]) -> str:
        return f"{abs(arr[0]):.2f} / {abs(arr[1]):.2f} / {abs(arr[2]):.2f}"

    t2_spec = [
        ("reference", "DEM连续积分参照"),
        ("split", "约束零线TIN（自研）"),
        ("unsplit", "未剖分单元均高TIN"),
        ("hull", "未裁剪凸包TIN"),
        ("indep_grid_2m", "独立方格网 2.0 m"),
        ("indep_grid_5m", "独立方格网 5.0 m"),
        ("indep_grid_10m", "独立方格网 10.0 m"),
        ("indep_grid_20m", "独立方格网 20.0 m"),
        ("outer_grid_5m", "外接未裁剪方格网 5 m"),
        ("outer_grid_10m", "外接未裁剪方格网 10 m"),
        ("section25", "传统横断面法 25 m"),
        ("section50", "传统横断面法 50 m"),
        ("grid0.5", "借TIN面 0.5 m校核*"),
    ]
    t2_rows: List[List[str]] = []
    for key, label in t2_spec:
        va = sA[key]["volume"]
        vb = sB[key]["volume"]
        ea = "基准" if key == "reference" else trip_err(sA[key]["error_pct"])
        eb = "基准" if key == "reference" else trip_err(sB[key]["error_pct"])
        vb_str = f"{fmt_num(vb[0], 2)} / {fmt_num(vb[1], 2)} / 0.00" if key == "reference" else trip_vol(vb)
        t2_rows.append([label, trip_vol(va), ea, vb_str, eb])

    # --- Table 3: Multi-density convergence (Case 1B, N=150..2400, Constrained TIN vs Independent Grids!) ---
    conv_methods = ["split", "unsplit", "indep_grid_2m", "indep_grid_5m", "indep_grid_10m", "indep_grid_20m", "section25", "section50"]
    conv_rows: List[List[str]] = []
    for row in fp["convergence_case_1B"]:
        vals = [f"{row['n']}", f"{row['h']:.2f}"]
        for mk in conv_methods:
            vals.append(f"{row['mean_cut_fill_error_pct'][mk]:.2f}")
        conv_rows.append(vals)
    fits = fp["convergence_fits"]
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

    # --- Table 5: RTK noise propagation & datum shift on Cajon Pass Case 1A ---
    t5_rows: List[List[str]] = []
    reg_map = {(r["kind"], r["mm"], r.get("length", 0)): r for r in e3["rtk"]["regimes"]}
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
    ]:
        r = reg_map[(kind, mm, lc)]
        sd_str = "确定性偏置" if kind == "datum" else f"{r['sd'][0]:.2f} / {r['sd'][1]:.2f} / {r['sd'][2]:.2f}"
        t5_rows.append([
            klabel,
            f"{mm}",
            lc_str,
            f"{fmt_num(r['mean'][0], 2)} / {fmt_num(r['mean'][1], 2)} / {fmt_num(r['mean'][2], 2)}",
            sd_str,
        ])

    # --- Table 6: Equal-budget 200k-point LiDAR thinning vs grid thinning ---
    t6_rows: List[List[str]] = []
    for tol in (0.08, 0.15, 0.30):
        sub = [r for r in e6["trials"] if abs(r["tolerance"] - tol) < 1e-6]
        for method, mlabel in (("adaptive", "自适应贪心TIN"), ("grid", "等点数规则格网")):
            cnt = sum(r[method]["count"] for r in sub) / len(sub)
            ret = sum(r[method]["retention_pct"] for r in sub) / len(sub)
            ef0 = sum(r[method]["pct_error_full"][0] for r in sub) / len(sub) * 10.0
            ef1 = sum(r[method]["pct_error_full"][1] for r in sub) / len(sub) * 10.0
            et0 = sum(r[method]["pct_error_truth"][0] for r in sub) / len(sub) * 10.0
            et1 = sum(r[method]["pct_error_truth"][1] for r in sub) / len(sub) * 10.0
            sec = sum(r[method]["seconds"] for r in sub) / len(sub)
            mres = sum(r[method]["max_residual"] for r in sub) / len(sub)
            t6_rows.append([
                f"{tol:.2f}",
                mlabel,
                f"{cnt:,.1f}".replace(",", " ") + f" ({ret:.1f}%)",
                f"{ef0:.3f} / {ef1:.3f}",
                f"{et0:.3f} / {et1:.3f}",
                f"{sec:.2f}",
                f"{mres:.3f}",
            ])

    sections: List[Dict[str, Any]] = [
        # ================= 1 引言 =================
        {"type": "h1", "text": "1 引言"},
        {
            "type": "p",
            "text": (
                "铁路站场与廊道路基整平计量依赖实测地表相对设计面的有符号高差，相关铁路验收与工程测量规范明确了高程控制与收方复核要求[1-3]。"
                "然而在弯曲变宽铁路廊道、道岔咽喉及挡砟墙收窄地段，工程一线广泛沿用的原始规则方格网法、等距横断面法与无约束三角网法常给出悬殊的挖填工程量；在挖填接近平衡区段，看似相近的净方量背后往往隐藏着数十至数百立方米的挖运与回填双向计量失真。"
            ),
        },
        {
            "type": "p",
            "text": (
                "剥离各类商业软件的表面流程，回到计算几何与测绘误差的第一性原理，任何由有限离散观测点集{(pᵢ, Δhᵢ)}估算连续地表土方的算法，本质上均由四个不可约环节串联而成：首先界定非凸工程计算域Ω，再经采样插值算子将离散高程重构为连续曲面，随后通过积分与正负分离算子求取挖方V₊、填方V₋与净方V_net，最终在有限位宽浮点硬件上执行几何判号与归约。"
                "因此，复杂铁路廊道的全部土方误差严格归约于四个本源："
                "第一，积分域失真Ω，狭长弯曲廊道周长面积比极高，无约束凸包在凹口外侧产生大面积虚假跨桥，而原始规则方格网在斜向弯曲边界产生阶梯锯齿与整格越界[4-6]；"
                "第二，分离算子非线性引发的Jensen对称偏差，净方量是高差的严格线性泛函，而挖、填分量是凸函数max(±Δh, 0)的面积积分，由Jensen不等式可直接推知：空间平均（未剖分均高单元或方格四角均高）必然系统低估跨零挖填分量[7-8]，统计平均（零均值高程噪声经零线截断）则必然系统高估局部填方；"
                "第三，离散采样重采样失真与噪声传播耦合，工程中独立的原始规则方格网须对离散测点执行二次反距离加权（IDW）重采样，易在陡坡与变宽边界产生平滑偏置及与测点加密解耦的误差地板，同时空间相关高程噪声与三角插值方差衰减也会显著改变土方不确定度；"
                "第四，有限精度算术消减，在通用横轴墨卡托（UTM）或2000国家大地坐标系（CGCS2000）百万级坐标下，IEEE-754双精度53位尾数中有20余位被整数部分占用，直接计算二次定向与四次空外接圆谓词极易发生符号翻转[9-12]。"
            ),
        },
        {
            "type": "p",
            "text": (
                "值得注意的是，既有部分对比研究在评测方格网法时，常先构建三角网曲面再将方格中心落于同一三角网上采高求和——这种“借TIN算格网”的口径实质上仅检验了同一曲面的数值黎曼和逼近误差，抹去了原始方格网二次重采样与四角均高抵消的真实失真，导致文献中方格网与三角网的误差差距被人为缩小。"
                "为此，本文严格围绕上述四个第一性误差本源，研发了跨平台C++20约束不规则三角网（TIN）土方精算软件tin-earthwork，依托美国地质调查局公开的卡洪山口（Cajon Pass）1 m高分辨率激光雷达数字高程模型（DEM）与0.10 m连续高斯积分参照真值，重点阐述软件的双端工程计算应用流程，并建立“独立工程方格网（2～20 m IDW四角均高）+ 借TIN面细格网校核”的双层对照体系，从静态精度、多密度收敛、大坐标稳健构网、不确定度传播及20万点抽稀五个维度给出可复现的实证结论。"
            ),
        },

        # ================= 2 软件架构、第一性模型与工程应用 =================
        {"type": "h1", "text": "2 第一性原理求解架构、数学模型与软件应用"},
        {"type": "h2", "text": "2.1 四源误差映射架构与桌面端五步工程应用"},
        {
            "type": "p",
            "text": (
                "面向四个不可约误差本源，自研软件tin-earthwork采用“共享C++20数值内核 + 南方CASS风格桌面工作站（tin_earthwork_cass） + 批处理命令行端（tin_earthwork_cli）”架构，按输入输出解耦为几何构网与零线精算、不确定度与保精度抽稀、闭环补测与显著变化检测三条协同通道（表1、图1）。"
                "软件原生支持Windows（Direct3D 11）与macOS（Metal）硬件加速三维渲染，打通实时动态载波相位差分（RTK）CSV、南方CASS DAT、Excel、LAS点云、R12 DXF、LandXML 1.2及OBJ/GLB等主流工程数据格式。"
            ),
        },
        {
            "type": "table",
            "id": "表1",
            "title": "tin-earthwork三通道功能模块与四源误差第一性映射关系",
            "headers": ["功能通道", "核心算法与实现机制", "对应的第一性误差源", "工程应用输入 / 交付成果"],
            "rows": [
                ["几何构网与\n零线精算", "包围盒归一化、BRIO+Hilbert构网、三级稳健谓词、凹边界裁剪与跨零闭式剖分", "积分域失真Ω、跨零凸算子低估与大坐标算术翻转", "RTK CSV/DAT/LAS导入；输出挖填净方、逐三角明细与DXF图"],
                ["不确定度与\n保精度抽稀", "Richardson外推纠偏、空间相关RTK传播、零线半波整流与分批贪心容差抽稀", "重采样误差地板、噪声整流偏置与陡坡局部保形失真", "95%置信区间报告、高程噪声风险判别与轻量化保精度点云"],
                ["闭环补测与\n变化检测", "曲率加权细分收益排序、多轮区间达标判定与两期分割共形自适应阈值校准", "稀疏区欠采样盲区与固定阈值两期对比高假阳性误报", "外业优先加密放样坐标表（X/Y/估Z）与两期显著变化方量"],
            ],
            "note": "",
        },
        {
            "type": "figure",
            "id": "图1",
            "title": "土方误差四源第一性分解与tin-earthwork三通道协同架构",
            "path": "fig1_first_principles_arch.png",
            "width_cm": 14.4,
        },
        {
            "type": "p",
            "text": (
                "在实际铁路测量算量应用中，技术人员借助桌面工作站（tin_earthwork_cass）仅需五个连贯步骤即可完成从原始测点导入到外业放样回传的全流程作业（以美国卡洪山口工况1B的实机运行为例，见图2）："
                "（1）多格式导入与凹边界闭合：读取廊道内600个实测点、693个边口支撑点（共1 293节点）及凹多边形轮廓，自动检核重号、重复点与界外点；"
                "（2）亚毫秒构网与零线分算：按下F5后，C++20内核仅用0.3 ms即完成1 899个约束三角形构建（精确识别772个跨零混合单元），顶部汇总栏与右侧面板同步给出总挖方2 002.53 m³、总填方2 096.10 m³、净方−93.57 m³（缺土外借，不平衡率2.3%）、有效面积10 739.62 m²（16.109亩），并生成最大挖深2.64 m、最大填高3.88 m及七级挖填深度分布直方图，支持点击任意三角形联动定位至二维视口（图2a）；"
                "（3）同图多法复核与三维剖切：通过左侧屏幕菜单一键切换“方格网法校核”与“纵横断面拾取”，直接比对弯曲斜边界处的面积及方量差异，并切入三维挖填视口叠加设计面检查坡折异常（图2b）；"
                "（4）一键不确定度诊断与放样推荐：输入高程测量中误差（如图2b设σ_m = 0.030 m）后，面板即时输出Richardson纠偏后的挖方95%置信区间（2 080.7±228.1 m³）与填方95%置信区间（1 954.2±205.1 m³），并按曲率误差收益列出前8处优先加密补测点坐标（#1～#8，含X、Y及估算高程Z）直接导入外业RTK放样；"
                "（5）工程成果交付：一键导出R12 DXF竣工图、CASS DAT放样表、逐三角形计算书与三维模型；大批量多工点与数十万级点云复核则交由共享同一内核的命令行端（tin_earthwork_cli）自动执行。"
            ),
        },
        {
            "type": "figure",
            "id": "图2",
            "title": "跨平台C++20桌面工作站（tin_earthwork_cass）在卡洪山口工况1B的运行界面",
            "path": "fig2_software_ui.png",
            "width_cm": 14.4,
        },
        {"type": "h2", "text": "2.2 三级自适应精确谓词、零填挖线剖分与原始方格网误差机理"},
        {
            "type": "p",
            "text": (
                "针对百万级大坐标浮点尾数消减，C++20内核先按测区包围盒尺度将平面坐标归一化至局部单位区间，并采用偏置随机插入顺序（BRIO）与希尔伯特（Hilbert）空间填充曲线重排点序以改善缓存局部性[13-16]。"
                "对Delaunay构网核心的二维定向谓词（orient2d）与四次齐次空外接圆谓词（incircle），内核建立了“IEEE-754快速浮点过滤 → 零舍入证书与106位双双精度（Double-Double）硬件乘加（FMA）扩展 → 零堆分配Shewchuk精确浮点展开（Stage-3）”三级自适应判号链路[11-12]：常态点集走快速双精度行列式（式(1)），仅在行列式落入舍入误差界内时逐级回退至扩展与精确展开求号，构网后按射线奇偶法则严格剔除凹边界外侧跨桥单元[10]。"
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
                "三角形内采用线性高差形函数时，单元有符号净方量S严格等于面积A与三顶点高差d₁、d₂、d₃均值之积（式(2)）[8]，对高差呈线性；而挖方V₊与填方V₋为凸函数max(±Δh, 0)的积分。"
                "由Jensen不等式max(S/A, 0)·A ≤ V₊可知，未剖分均高法必然在跨零混合三角形内发生正负抵消而系统低估挖、填方量。"
                "本软件沿两条异号边按线性截距比精确剖分零填挖线：一正两负（p > 0，−q、−r < 0）按式(3)求解，一负两正（−r < 0，p、q > 0）按式(4)求解（顶点落零面时自动退化）："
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
                "作为对比，工程现场常用的原始规则方格网法并不基于三角网重构地表，而是按固定步长Δs铺设正交方格，直接对离散测点采用k邻近反距离平方加权（IDW，k = 4、p = 2）[17]推求各方格四个角点高差ĥ(q_{c,r})，再以四角平均高差h̄_c = (1/4)∑ĥ(q_{c,r})判定整格挖填（式(5)）。"
                "从第一性原理可见，原始方格网在弯曲变宽廊道上同时叠加了三重结构性误差：① 二次IDW重采样在非均匀测点与坡折处产生局部平滑及聚簇偏置；② 四角均高整格定性在跨零方格内触发Jensen挖填抵消；③ 固定正交方格与弯曲斜边界之间存在阶梯锯齿与相位混叠（不裁剪外接整格更会导致面积大幅外扩），且该边界与格距误差无法通过加密外业测点自动消除。"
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
        {"type": "h2", "text": "2.3 不确定度传播、零线半波整流与闭环抽稀模型"},
        {
            "type": "p",
            "text": (
                "为量化离散采样偏差与观测不确定度，软件采用留出子集重采样Richardson外推纠偏[18]：按比例f重复抽取J个子集，对挖、填分量分别估算偏差Bⱼ与纠偏量V̂_R（式(6)），并与测量误差标准差s_meas、偏差离散度s_B及模型差异项d_B合成总标准差s_tot（式(7)）。"
                "对于高程观测噪声N(0, σ²)，同样由凸算子Jensen不等式，真实高差为μ的薄层区在负向扰动越零后经式(3)–(4)单独积分，产生不可抵消的期望增补填方（“零线半波整流效应”，式(8)）[19-20]；当噪声施加于测点而非积分点时，三角形内任一点x的插值高差方差按重心坐标向量λ(x)与三顶点协方差矩阵Σ缩减（式(9)），故测点噪声经TIN插值后的期望虚补显著低于逐点独立施噪。"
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
                "在决策通道中，软件进一步集成三类闭环算法："
                "（1）曲率加权细分收益排序式(10)，以单元面积A_T、三边长平方和及局部曲率权重κ_T度量加密细分后的误差降幅g_T，逐轮引导补测直至置信区间达标；"
                "（2）两期分割共形自适应变化检测式(11)[21-22]，将两期测量标准差σ_m与局部插值尺度e_t(x)合成局部尺度u_t(x)，以校准点分位数q_t构建空间自适应阈值L(x)，压降稀疏区固定阈值假阳性；"
                "（3）分批贪心容差抽稀式(12)[23-24]，逐轮在超差三角形内补入最大残差点直至保留点集K的插值面I_K z对全部输入点P满足最大逐点高程残差不大于容差τ。"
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

        # ================= 3 美国卡洪山口基准实证与原始网格精度对比 =================
        {"type": "h1", "text": "3 美国卡洪山口实证基准与原始网格精度对比"},
        {"type": "h2", "text": "3.1 公开基准地形、双工况设计与连续参照真值"},
        {
            "type": "p",
            "text": (
                "选用美国地质调查局公开的加州卡洪山口（Cajon Pass）3DEP 1 m高分辨率激光雷达DEM[25-26]，采用NAD83 / UTM 11N投影（EPSG:26911，原数据经SHA-256校验，有效像元663 414个）。"
                "沿铁路走廊控制点构建弯曲变宽凹多边形计算域（图3a）：全长537.00 m，宽度16.52～23.48 m，有效面积10 739.62 m²，中线纵坡19.13‰，无约束凸包面积达31 951.0 m²（超额+197.51%），两域缺失像元数均为0。"
                "同一边界内设置两类互补工况：工况1A为全路权挖方主导整平（挖方面积占比90.00%，平均绝对高差0.716 m）；工况1B平移设计基准使挖填严格平衡（挖方面积占比54.81%，平均绝对高差0.418 m，连续真值净方0.00 m³，对跨零抵消与网格锯齿最为敏感）。"
            ),
        },
        {
            "type": "p",
            "text": (
                "以凹边界精确裁剪的0.10 m超细高斯求积作为独立于所有被测方法的连续DEM真值，并与0.20 m网格交叉核验——两级细网格在两工况各分量上的最大相对差均低于0.000 04%，真值离散误差可忽略。"
                "工况1B平衡算例的净方相对误差按总挖填土方量（4 489.38 m³）归一化。实验在macOS arm64平台执行，C++20内核经Apple Clang 21.0.0（-std=c++20 -O3 -ffp-contract=off）编译，对照脚本环境为Python 3.11.15、NumPy 1.26.4与SciPy 1.17.1。"
            ),
        },
        {"type": "h2", "text": "3.2 软件计算结果与原始规则方格网、横断面的真实精度对比"},
        {
            "type": "p",
            "text": (
                "图3b直观放大了卡洪山口弯道局部的几何离散机理：本软件约束零线TIN严格贴合弯曲凹边界并沿每个混合三角形显式剖分出红色零填挖线（Δh = 0）；而工程常用的10 m原始规则方格网在宽度仅16.5～23.5 m的弯曲廊道内横断面仅排布1～2个整格，不仅在斜边界产生大面积锯齿越界或欠覆盖，还在跨零方格内将挖填高差按四角平均粗暴抵消。"
            ),
        },
        {
            "type": "figure",
            "id": "图3",
            "title": "卡洪山口弯曲变宽廊道高差场与约束零线TIN对比10 m规则方格网局部机理放大",
            "path": "fig3_corridor_and_grid_anatomy.png",
            "width_cm": 14.4,
        },
        {
            "type": "p",
            "text": (
                "在完全相同的1 293个实测点输入（600个廊道分层内点 + 693个2 m边口支撑点）下，表2与图4a给出了本软件约束零线TIN与工程真实独立原始方格网（按式(5)独立IDW四角均高，覆盖2.0、5.0、10.0、20.0 m格心落入及5 m、10 m未裁剪外接整格）、传统横断面法（25 m、50 m）、未剖分均高TIN、未裁剪凸包TIN的全面精度对比，并在表末专列“借TIN面重采样0.5 m细格网”以揭示对比口径陷阱。"
                "同时，图2所示C++20桌面工作站在工况1B上的实机输出（2 002.53 / 2 096.10 / −93.57 m³，耗时0.3 ms）与表2约束零线TIN基准（2 002.55 / 2 096.09 / −93.54 m³）一致度达99.999%。"
            ),
        },
        {
            "type": "table",
            "id": "表2",
            "title": "卡洪山口工况1A与1B约束TIN与原始独立规则方格网、横断面精度全对比（同源1 293测点）",
            "headers": ["计算方法", "工况1A 挖/填/净\n/m³", "工况1A 误差\n/%", "工况1B 挖/填/净\n/m³", "工况1B 误差\n/%"],
            "rows": t2_rows,
            "note": "注：各项依次为挖/填/净方量及相对0.10 m连续DEM真值的绝对相对误差（工况1B净方误差按总挖填量4 489.38 m³归一化）；*末行“借TIN面0.5 m校核”系先建TIN曲面再以0.5 m格心采高求和的数值积分对照，而非独立方格网算法。",
        },
        {
            "type": "p",
            "text": (
                "表2与图4a的实证结果清晰暴露了原始方格网计算方式的真实误差量级："
                "第一，与工程真实独立规则方格网（格心落入）相比，本软件约束零线TIN在工况1A、1B的净方误差仅为1.40%与2.08%（工况1A挖方误差0.54%，工况1B挖/填误差10.79% / 6.62%）；而独立2.0 m、5.0 m规则方格网的净方误差即攀升至4.86%～5.66%（工况1A）与7.01%～8.81%（工况1B，为约束TIN的3.4～4.2倍），工程最常用的10.0 m独立方格网在工况1A、1B的挖方误差飙升至11.30%与42.34%、净方误差达11.89%与18.66%（为约束TIN的8.5～9.0倍），20.0 m粗方格网更是全面失真（挖方误差33.15%与65.68%，净方误差33.24%与43.99%）；"
                "第二，若采用传统CAD未裁剪外接整格方格网（凡与边界相交即计整格），5 m与10 m格网计算面积分别虚增至14 550 m²（+35.5%）与18 200 m²（+69.5%），工况1A填方误差高达196.90%～319.45%，工况1B净方误差达42.79%～82.17%；无约束凸包TIN因面积虚增+197.51%，工况1B净方偏差更是高达403.30%；"
                "第三，与未剖分单元均高TIN相比，二者净方严格相等，但工况1B跨零单元占比达40.7%（772/1 899），未剖分均高法因正负抵消使挖、填方同时少算124.3 m³，误差由10.79% / 6.62%恶化至16.33% / 12.16%，验证Jensen空间低估律；"
                "第四，表2末行同时解释了传统评测的“口径陷阱”——若借用已建TIN插值面做0.5 m细格网重采样（约需4.3万像元，为TIN单元数的22倍），误差仅为1.45% / 2.15%（与约束TIN相差不足0.07%），但这种对比实质上是拿黎曼和复算TIN自身，完全掩盖了真实独立方格网（IDW重采样 + 四角均高 + 粗步长）的真实精度落差。"
            ),
        },
        {
            "type": "p",
            "text": (
                "为进一步检验无边界实测真值时的纯粹外业场景，还开展了“仅输入600个均匀内点（不给任何方法提供693个DEM边口真值点）”的公平对照：本软件自动按2 m步长IDW加密凹边界构网，在工况1B上挖方误差为13.37%，而基于同一600点的独立2.0、5.0、10.0、20.0 m规则方格网挖方误差依次飙升至17.53%、28.50%、46.73%与80.74%，与1 293点试验规律完全一致。"
            ),
        },
        {
            "type": "p",
            "text": (
                "为排除单次布点下“正负误差偶然抵消”的偶然性，在工况1B上进一步开展5组随机种子、5档布点密度（内点数N = 150～2 400，名义点距h = √(A/N)由8.46 m缩至2.12 m）的多密度收敛对比（表3、图4b）。"
                "结果表明：随测点16倍加密，本软件约束零线TIN的平均挖填误差严格单调递减，由21.43%稳步降至4.99%（收敛指数α = 0.88）；"
                "相反，真实独立规则方格网暴露出不可逾越的“网格误差地板”——独立5.0 m与10.0 m方格网在N = 600加密至2 400时误差不降反升，分别反弹至18.47%与26.20%（为约束TIN的3.7倍与5.3倍）；20.0 m方格网即便打满2 400个测点，误差仍高达41.05%（8.2倍）；连2.0 m独立方格网在稀疏布点时误差高达46.09%（约束TIN的2.15倍），且在2 400点处仍反弹至7.54%（非单调），落后于约束零线TIN的4.99%。"
                "其第一性机理在于：测点加密虽降低了局部插值方差，却使粗方格网内部的四角均高跨零抵消与斜边界相位混叠误差充分暴露，无法像贴合边界且显式剖分零线的约束TIN那样持续收敛。"
            ),
        },
        {
            "type": "table",
            "id": "表3",
            "title": "工况1B多布点密度下约束零线TIN与原始独立方格网、横断面的平均挖填误差对比（%）",
            "headers": ["内点数\nN", "名义间距\nh/m", "约束零线\nTIN", "未剖分\n均高TIN", "独立格网\n2.0 m", "独立格网\n5.0 m", "独立格网\n10.0 m", "独立格网\n20.0 m", "横断面\n25 m", "横断面\n50 m"],
            "rows": conv_rows,
            "note": "注：表中误差为5组随机种子下挖、填分量绝对相对误差均值；未裁剪凸包TIN各密度误差均停滞在519.9%～525.0%（α = 0.003）。",
        },
        {
            "type": "figure",
            "id": "图4",
            "title": "约束零线TIN与原始独立规则方格网（2～20 m）的静态精度及多密度收敛对比",
            "path": "fig4_grid_vs_tin_accuracy.png",
            "width_cm": 14.4,
        },
        {"type": "h2", "text": "3.3 大坐标稳健谓词与大规模构网效率评测"},
        {
            "type": "p",
            "text": (
                "在卡洪山口UTM 11N百万级大坐标（E = 459 800 m、N = 3 799 350 m）附近，对扰动量ε = 10⁻³～10⁻¹³ m每档2 000组（合计12 000组）近共线三元组开展有理数精确符号检验（图5a）："
                "当ε降至10⁻¹¹～10⁻¹³ m时，全局鞋带公式误判率飙升至76.80%，直接坐标差分达24.85%，仅做质心平移仍残留5.90%误判；而本软件稳健谓词实现12 000/12 000次零翻转，平均单次判号耗时仅1.53～6.11 ns。"
                "在1千～50万真实激光雷达像元中心构网对比中（表4、图5b），C++20内核耗时0.11～189.83 ms、峰值内存1.72～73.74 MB，较通用科学计算基线SciPy/Qhull[27]（含Python封装与高维数据结构开销，50万点耗时4 435.26 ms、内存1 057.70 MB）实现14.52～41.09倍加速（10万点41.09×、50万点23.36×）并降低峰值内存14.3倍，凸包面积缺差不超过80.2 ppm。"
                "50万点网格上8线程并行体积归约仅耗时20.48 ms，分块求和尾差不超过3.15×10⁻⁵ m³。"
            ),
        },
        {
            "type": "table",
            "id": "表4",
            "title": "卡洪山口真实像元点集（1千～50万点）C++20内核与SciPy/Qhull构网性能对比",
            "headers": ["点集规模\nN", "C++20中位耗时\n(IQR)/ms", "Qhull中位耗时\n(IQR)/ms", "加速比", "峰值内存对比\nC++/Qhull /MB", "凸包面积差\n/ppm"],
            "rows": t4_rows,
            "note": "注：两端读入相同双精度点字节流，仅统计纯构网耗时；括号内为四分位距（IQR），峰值内存为进程常驻集峰值。",
        },
        {
            "type": "figure",
            "id": "图5",
            "title": "UTM 11N大坐标谓词防翻转评测及C++20与SciPy/Qhull构网和并行积分耗时",
            "path": "fig5_predicates_and_perf.png",
            "width_cm": 14.4,
        },
        {"type": "h2", "text": "3.4 不确定度传播、闭环决策与20万点等点数抽稀对比"},
        {
            "type": "p",
            "text": (
                "不确定度传播与零线整流实证见图6与表5。"
                "在20组独立留出地形的5类布点上（图6a），Richardson外推纠偏使全部布局的挖、填方均方根误差（RMSE）大幅降低42.79%～70.62%（均值降幅+53.6% / +52.8%，95%区间覆盖率95%～100%），但在400点与1 600点随机布点下净方RMSE反升+35.44%与+34.59%，表明挖填分量纠偏改变了误差协方差结构，分量与净方必须分别核查。"
                "在卡洪山口工况1A的RTK噪声传播中（表5、图6b），独立高斯噪声4～30 mm对应净方标准差1.85～14.25 m³；而当空间相关长度L_c由0增至100 m，4 mm与10 mm固定解噪声的净方标准差分别激增至28.77 m³（放大16.0倍）与64.10 m³（放大13.5倍）；全局基准偏移+2、+5、+10 mm则直接转化为+21.5、+53.7、+107.4 m³确定性净方偏置。"
                "零线半波整流验证（图6c）表明，逐点理论式(8)与蒙特卡洛相对差低于0.000 5%，而30 mm测点噪声经TIN线性插值方差衰减（式(9)）后仅增补填方0.582 m³（远低于逐点施噪的1.819 m³），证实两者不可混用。"
            ),
        },
        {
            "type": "table",
            "id": "表5",
            "title": "卡洪山口工况1A不同RTK噪声模型与基准偏移下的土方传播统计（300次/档）",
            "headers": ["噪声类型", "幅度\n/mm", "相关长度\nL_c/m", "均值 挖/填/净\n/m³", "标准差 挖/填/净\n/m³"],
            "rows": t5_rows,
            "note": "注：独立与空间相关噪声经2 m边口IDW与约束TIN传播；全局基准正向偏移产生确定性系统偏置（标准差为0）。",
        },
        {
            "type": "figure",
            "id": "图6",
            "title": "留出地形Richardson纠偏分化、RTK空间相关噪声传播与零线半波整流验证",
            "path": "fig6_uncertainty_and_noise.png",
            "width_cm": 14.4,
        },
        {
            "type": "p",
            "text": (
                "闭环决策与大规模点云抽稀对比见图7与表6。"
                "在两期变化检测中（图7a），分割共形自适应阈值将稳定区假阳性面积由固定阈值（1.96√2 σ_m）的3.88%～34.09%压降至0.02%～1.30%，并在1 600点下兼得99.76%～99.94%检出率（400点稀疏随机布局下检出率由98.28%降至83.44%）；"
                "在36组初始超差受控地形上（图7b），曲率引导补测达成36/36次（100.0%）区间目标（平均2.4～3.8轮），远高于随机补测的36.4%～72.7%（4.5～6.9轮）。"
                "在卡洪山口433 920有效像元山区矩形（高差106.92 m）3组200 000点真实激光雷达抽稀对比中（表6、图7c），相同保留点数下自适应贪心TIN与等点数规则格网的总方量误差均低于0.471‰，但自适应贪心TIN在全部9次试验中100%严格满足逐点高程容差（最大残差0.080、0.150与0.300 m），而传统等点数规则格网抽稀的最大逐点高程残差飙升至9.038、12.626与19.463 m——为自适应TIN的65～113倍（0.08 m容差下113×、0.15 m容差下84×、0.30 m容差下65×），再次印证均匀规则网格在大高差复杂坡折地形上的严重局部保形失真。"
            ),
        },
        {
            "type": "table",
            "id": "表6",
            "title": "20万点激光雷达地形等点数自适应TIN抽稀与原始规则格网抽稀对比（3组均值）",
            "headers": ["高程容差\nτ/m", "抽稀方式", "保留点数\n(保留率)", "对全网误差\n挖/填 /‰", "对真值误差\n挖/填 /‰", "选点耗时\n/s", "最大逐点\n残差/m"],
            "rows": t6_rows,
            "note": "注：各容差档内两种抽稀保留完全相同的点数，最大逐点残差为全部20万原始输入点相对抽稀插值面的垂向偏差最大值均值。",
        },
        {
            "type": "figure",
            "id": "图7",
            "title": "两期分割共形变化检测、曲率驱动闭环补测与20万点等点数TIN/格网抽稀残差对比",
            "path": "fig7_decision_and_thinning.png",
            "width_cm": 14.4,
        },

        # ================= 4 工程讨论与铁路土方算量选型建议 =================
        {"type": "h1", "text": "4 工程讨论与铁路土方算量控制建议"},
        {"type": "h2", "text": "4.1 四源误差优先级与内业核量闭环次序"},
        {
            "type": "p",
            "text": (
                "实测误差量级揭示了复杂铁路廊道土方误差的清晰主次层级：凹边界积分域失真（凸包净方偏差403.30%、外接10 m方格网净方偏差82.17%）与原始粗网格重采样及跨零抵消（独立10～20 m方格网净方误差11.89%～43.99%、挖方误差达65.68%）均属一阶结构性错误，远超毫米级独立随机观测噪声（4 mm独立噪声净方标准差仅1.85 m³）；"
                "而在观测误差层内部，全局基准偏移（+5 mm即产生53.7 m³确定性偏置）与长程空间相关噪声（L_c = 100 m使10 mm噪声标准差跃升至64.10 m³）的危害远大于纯随机白噪声。"
                "施工测量内业核量应严格遵循“先定域Ω、次核分离算子、再控基准漂移与空间相关、后验大坐标算术”的复核次序，尤其在挖填平衡或薄层精平地段须同步核验挖方、填方与净方，杜绝以净方偶然吻合掩盖双向失真。"
            ),
        },
        {"type": "h2", "text": "4.2 约束TIN软件与原始规则方格网的工程选型边界"},
        {
            "type": "p",
            "text": (
                "对比结果清晰界定了两类方法的工程适用边界：在弯曲变宽铁路廊道、道岔咽喉、挡砟墙凹口收窄段及大高差边坡点云工况下，应优先应用tin-earthwork约束零线TIN与分批贪心容差抽稀，既可无损保留原始实测点高程与特征坡折、避免粗网格误差地板，又能在亚毫秒至百毫秒内完成精准计量与三维复核；"
                "原始独立规则方格网法在5～20 m工程常用步长下会产生高达5.66%～43.99%的净方失真与最高65.68%的挖方失真，不宜直接用于弯曲变宽铁路廊道的土方结算，仅可在规则矩形平坦场地或采用凹边界精确裁剪的超细网格时作为辅助校核。"
            ),
        },
        {"type": "h2", "text": "4.3 公开数据局限与铁路现场落地衔接"},
        {
            "type": "p",
            "text": (
                "需要客观说明，USGS 3DEP公开1 m激光雷达DEM提供了透明可复现的真实弯曲廊道地形与连续真值参照，但不包含铁路既有轨顶实测中线与同期RTK外业联测成果。"
                "在铁路施工现场落地应用本软件时，对轨顶标高、站场排水变坡线及挡砟墙墙脚等亚米级刚性特征边界，须结合既有控制网复测、CAD刚性断裂线导入及软件输出的曲率引导放样坐标表开展外业联合校核，确保设计面基准与外业实测严密闭合。"
            ),
        },

        # ================= 5 结论 =================
        {"type": "h1", "text": "5 结论"},
        {
            "type": "p",
            "text": (
                "（1）从土方算量“积分域—分离算子—采样噪声—有限精度算术”四源误差第一性框架出发，研制的跨平台C++20约束TIN软件tin-earthwork建成几何精算、不确定度评定与闭环决策三通道体系；桌面端在美国卡洪山口弯曲变宽廊道（10 739.62 m²、1 293节点）上仅耗时0.3 ms完成1 899单元零线剖分算量（与参照解一致度99.999%），并可同图开展三法复核、三维剖切及高曲率补测放样坐标导出。"
            ),
        },
        {
            "type": "p",
            "text": (
                "（2）与工程真实独立原始规则方格网（IDW四角均高法）的同源对比证实：本软件约束零线TIN在工况1A、1B的净方误差仅1.40%与2.08%，而2.0～20.0 m独立规则方格网净方误差达4.86%～33.24%（工况1A）与7.01%～43.99%（工况1B），工程常用10 m独立方格网挖方误差达11.30%与42.34%，未裁剪外接10 m方格网净方误差达82.17%；随测点由150加密至2 400点，约束零线TIN误差严格单调降至4.99%（α = 0.88），而独立5 m、10 m、20 m规则方格网停滞反弹于18.47%、26.20%与41.05%误差地板。同时证实“借TIN面重采样细格网”会人为掩盖二者真实差距。"
            ),
        },
        {
            "type": "p",
            "text": (
                "（3）包围盒归一化结合三级自适应精确谓词在百万级UTM 11N坐标下实现12 000/12 000次零翻转（全局鞋带公式误判76.80%）；50万真实点C++20构网耗时189.83 ms（峰值内存73.74 MB），较SciPy/Qhull提速23.36倍且省内存14.3倍，8线程并行方量归约耗时20.48 ms（尾差不超过3.15×10⁻⁵ m³）。"
            ),
        },
        {
            "type": "p",
            "text": (
                "（4）不确定度与点云抽稀实证表明：Richardson纠偏使留出地形挖填RMSE降低42.79%～70.62%，但随机布局净方RMSE反增+34.59%～+35.44%；空间相关噪声（L_c = 100 m）与基准偏移对净方的放大远超独立白噪声，且测点施噪经TIN插值方差衰减后增补填方远低于逐点施噪。曲率引导补测达成100.0%目标率，分割共形阈值将误报压至0.02%～1.30%；在20万点等点数抽稀中，自适应贪心TIN最大逐点高程残差严格受控，较传统规则格网抽稀降低65～113倍。"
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
)


def protect_thousands_nbsp(text: str) -> str:
    return re.sub(r"(?<=\d) (?=\d{3}(?!\d))", "\u00a0", text)


def protect_nobreak_docx(text: str) -> str:
    text = protect_thousands_nbsp(text)
    wj = "\u2060"
    for tok in _NOBREAK_TOKENS:
        if tok in text:
            protected = tok.replace(" ", "\u00a0")
            for sep in ("+", "-", "—", "～", ":"):
                protected = protected.replace(sep, f"{wj}{sep}{wj}")
            text = text.replace(tok, protected)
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
        r"(h\u0304_c|h\u0302|h\u0304|V\u0302_R|V\u0302|\[\d+(?:[\-,—]\d+)*\]|"
        + SUB_RUN + "|" + SUP_RUN
        + r"|(?<![A-Za-z0-9_])(?:[A-Za-zΔγσεαwℝ∑Σ])\^\{[^}]+\}"
        + r"|(?<![A-Za-z0-9_])(?:det|[A-Za-zΔγσεαwZEVBNLsqugITBRdκσ∑Σ])_\{[^}]+\}"
        + r"|(?<![A-Za-z0-9_])(?:det|[A-Za-zΔγσεαwZEVBNLsqugITBRdκσ])_[A-Za-z0-9+−\-]+(?![A-Za-z_]))"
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
            emit(bp, bold=base_bold, italic=(bp not in ("ℝ", "∑", "Σ")))
            emit(sp, bold=base_bold, vert="superscript", sz=max(14, size_hp - 4))
        elif "_" in tok and re.fullmatch(r"(?:det|[A-Za-zΔγσεαwZEVBNLsqugITBRdκσ∑Σ])_(?:\{[^}]+\}|[A-Za-z0-9+−\-]+)", tok):
            bp, sp = tok.split("_", 1)
            sp = sp.strip("{}").replace("-", "−")
            emit(bp, bold=base_bold, italic=(bp not in ("det", "ℝ", "∑", "Σ")))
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
        col_ws = [1740, 2000, 1280, 2000, 1286]
        sz_hp = 16
    elif tbl_id == "表3":
        col_ws = [1060, 780, 810, 810, 810, 810, 810, 810, 800, 806]
        sz_hp = 16
    elif tbl_id == "表4":
        col_ws = [1120, 1480, 1660, 980, 1920, 1146]
        sz_hp = 18
    elif tbl_id == "表5":
        col_ws = [1320, 820, 920, 2860, 2386]
        sz_hp = 17
    elif tbl_id == "表6":
        col_ws = [920, 1480, 1460, 1280, 1280, 920, 966]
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
        is_divider_top = (tbl_id == "表3" and r_i == len(rows) - 2) or (tbl_id == "表2" and r_i in (4, len(rows) - 1))
        is_highlight_row = (tbl_id == "表2" and r_i in (0, 1))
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
          <w:left w:w="36" w:type="dxa"/><w:right w:w="36" w:type="dxa"/>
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

    # 3. 论文摘要：五号黑体 (10.5 pt = sz 21), 顶格, 转行齐字 (hanging = 3 chars = 630 twips)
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
        pkg = Path(tmp) / "us_first_principles_paper.docx"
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

    print(f"Wrote Rewritten First-Principles DOCX: {OUT_DOCX} ({OUT_DOCX.stat().st_size / 1024 / 1024:.2f} MB)")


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
    assert 260 <= ms_word_count <= 340, f"Abstract word count out of ~300 target: {ms_word_count}"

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
    forbidden = ["log2", "log₂", "六安电厂", "芜铜线", "工程师", "107次工程迭代", "41 305行"]
    hits = [w for w in forbidden if w.lower() in txt_norm.lower()]
    assert not hits, f"Forbidden trace found: {hits}"
    assert "_{" not in txt_norm and "^{" not in txt_norm and "V̂_" not in txt_norm and "h̄_" not in txt_norm, "Raw math markup found"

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
