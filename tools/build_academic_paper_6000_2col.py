#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Build ~6,000-Chinese-character Nature-style TWO-COLUMN final journal manuscript in 3 formats:
  1. Markdown (.md)   - clean LaTeX math, compact three-line tables, 18 verified GB/T 7714-2015 refs
  2. Word (.docx)     - genuine editable OOXML two-column layout with continuous 1-col spans for masthead/figs/tables
  3. PDF (.pdf)       - headless Chrome print-ready Nature-style two-column journal proof (~6-7 pages)

Targeting: 《测绘通报》《铁道建筑》《铁道标准设计》《铁道勘察》 (5,500-6,500 chars standard).
All data strictly verified from paper_experiments_luan.json & paper_benchmark_data.json.
"""

import base64
import html
import json
import re
import struct
import subprocess
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path("/Users/jiangzhiwei/Desktop/code/tin-earthwork")
PAPER_DIR = ROOT / "docs" / "paper"

BASENAME = "狭长变宽铁路站场路基渗水土精平土方约束TIN精算与误差传递分析_6000字双栏定稿"
MD_PATH = PAPER_DIR / f"{BASENAME}.md"
DOCX_PATH = PAPER_DIR / f"{BASENAME}.docx"
HTML_PATH = PAPER_DIR / f"{BASENAME}.html"
PDF_PATH = PAPER_DIR / f"{BASENAME}.pdf"

# 18 Verified GB/T 7714-2015 References (all verified via search_web; meets >=15 core-journal rule)
REFERENCES_18 = [
    "[1] 国家铁路局. 铁路路基工程施工质量验收标准: TB 10414—2018[S]. 北京: 中国铁道出版社有限公司, 2018.",
    "[2] 国家铁路局. 铁路工程测量规范: TB 10101—2018[S]. 北京: 中国铁道出版社有限公司, 2018.",
    "[3] 中华人民共和国住房和城乡建设部. 工程测量标准: GB 50026—2020[S]. 北京: 中国计划出版社有限公司, 2020.",
    "[4] 李志林, 朱庆. 数字高程模型[M]. 2版. 武汉: 武汉大学出版社, 2003.",
    "[5] 张剑波, 刘修国, 吴信才. 约束Delaunay三角剖分在土方量计算中的应用[J]. 测绘通报, 2001(8): 22-23.",
    "[6] 蒲浩, 宋占峰, 詹振炎. 基于Delaunay三角网数字地面模型的路线三维建模方法[J]. 铁道学报, 2001, 23(4): 81-87.",
    "[7] 田社权, 唐红军. 数字地面模型软件与横断面绘制[J]. 铁道勘察, 2005(2): 40-42.",
    "[8] 黄诠, 刘浩, 梁平元. Delaunay三角网的并行构网算法[J]. 测绘科学, 2017, 42(6): 171-177.",
    "[9] 李博, 徐敬海. 无人机倾斜摄影测量土方计算及精度评定[J]. 测绘通报, 2020(2): 102-106, 112.",
    "[10] 鲍榴, 杨斌, 杨威, 等. 基于BIM+GIS的铁路工程建设管理一张图关键技术研究及应用[J]. 铁道标准设计, 2021, 65(5): 55-60.",
    "[11] 王成, 施宇军, 权菲, 等. 无人机倾斜摄影测量土方量测算及精度评价[J]. 测绘通报, 2022(8): 139-142, 159.",
    "[12] 盛海泉, 覃婕, 周吕, 等. 无人机倾斜摄影测量与GNSS土方量测算精度对比分析[J]. 测绘通报, 2022(S2): 310-315.",
    "[13] SHEPARD D. A two-dimensional interpolation function for irregularly-spaced data[C]//Proceedings of the 1968 23rd ACM National Conference. New York: ACM, 1968: 517-524.",
    "[14] CHEW L P. Constrained Delaunay triangulations[J]. Algorithmica, 1989, 4(1): 97-108.",
    "[15] EASA S M. Estimating earthwork volumes of curved roadways: mathematical model[J]. Journal of Transportation Engineering, 1992, 118(6): 834-849.",
    "[16] SHEWCHUK J R. Adaptive precision floating-point arithmetic and fast robust geometric predicates[J]. Discrete & Computational Geometry, 1997, 18(3): 305-363.",
    "[17] YANALAK M. Computing pit excavation volume[J]. Journal of Surveying Engineering, 2005, 131(1): 15-19.",
    "[18] WECHSLER S P. Uncertainties associated with digital elevation models for hydrologic applications: a review[J]. Hydrology and Earth System Sciences, 2007, 11(4): 1481-1500.",
]


def build_condensed_doc() -> Dict[str, Any]:
    meta = {
        "category": "研究论文 | ORIGINAL RESEARCH ARTICLE",
        "title_zh": "狭长变宽铁路站场路基渗水土精平土方约束 TIN 精算与误差传递分析",
        "author_zh": "蒋志伟",
        "affil_zh": "安徽铁建工程有限公司，安徽 合肥 230000",
        "clc": "U213.1；P258",
        "doc_code": "A",
        "author_bio": "作者简介：蒋志伟，男，测量工，主要从事铁路路基与站场施工测量及数字化算量研究（E-mail：[投稿前填写]）。",
        "abstract_zh": (
            "针对狭长变宽铁路站场路基基床表层渗水土粗平初压后、平地机精平前土方算量中存在的凹口跨桥失真、跨零单元正负抵消、"
            "CGCS2000 大坐标构网退化及外业布点缺乏定量依据等问题，依据 TB 10414—2018 提出耦合凹包络 IDW 加密、质心平移自适应高精度谓词与"
            "零填挖线解析剖分的约束 TIN 精算方法，并建立抽稀灵敏度与蒙特卡洛高程误差传播模型。依托中煤六安电厂铁路专用线电厂站 II 场"
            "（K6+048～K6+865，长宽比 21.3∶1）585 个 RTK 实测点开展实证：算得有效面积 15 289.32 m²、待精平刮削量 1 706.26 m³、"
            "局部补强量 1.91 m³、净可调配方量 1 704.35 m³，与 0.5 m 细密方格网仅差 +0.008%；未裁剪凸包虚增 +31.41%，50 m 断面低估 −5.621%，"
            "未剖分 TIN 漏算补强量 −35.54%。不确定度分析表明，RTK 4 mm 随机高程误差仅致 ±0.48% 置信半宽（远低于边界系统偏差）；"
            "维持测点密度 ≥2.3～3.0 点/100 m² 可将抽稀 MAE 控于 2% 内；局部平移与精确谓词消除了大坐标下高达 79.4% 的符号翻转风险。"
        ),
        "keywords_zh": "铁路站场路基；渗水土精平；约束 TIN；零填挖线剖分；抽稀灵敏度；蒙特卡洛误差传播",
        "title_en": "Constrained TIN Earthwork Estimation and Error Propagation Analysis for Permeable Soil Fine Grading in Narrow Variable-Width Railway Yards",
        "author_en": "JIANG Zhiwei",
        "affil_en": "Anhui Railway Construction Engineering Co., Ltd. (Shanghai Railway Construction Engineering Group Co., Ltd.), Hefei 230000, China",
        "abstract_en": (
            "Fine-grading earthwork estimation for permeable soil (Group-A fill) subgrades in narrow variable-width railway yards often suffers from "
            "concave hull bridging, cut-fill cancellation in mixed triangles, large-coordinate CGCS2000 floating-point degradation, and subjective RTK "
            "survey spacing. Following TB 10414—2018, this paper integrates concave envelope IDW densification, centroid-shifted adaptive-precision "
            "predicates, and closed-form zero-line triangle subdivision into a constrained TIN framework, coupled with stratified thinning and Monte "
            "Carlo error propagation analyses. Validated on Yard II (K6+048–K6+865, aspect ratio 21.3:1) of the Lu'an Power Plant railway line using "
            "585 valid RTK points referenced to the SX24-03-05 design surface, the method yields 1,706.26 m³ trimming, 1.91 m³ localized replenishment, "
            "and 1,704.35 m³ net reusable volume over 15,289.32 m², matching a 0.5 m grid within +0.008%. Unclipped convex hull overestimates by "
            "+31.41%, 50 m sections underestimate by −5.621%, and unsplit TIN underestimates replenishment by −35.54%. Monte Carlo trials show 4 mm "
            "RTK noise contributes only ±0.48% (95% CI), whereas maintaining ≥2.3–3.0 points per 100 m² keeps thinning MAE below 2%."
        ),
        "keywords_en": "railway yard subgrade; permeable soil fine grading; constrained TIN; zero-line subdivision; point-thinning sensitivity; Monte Carlo error propagation",
    }

    sections = [
        # ---------------- SECTION 1 ----------------
        {"type": "h1", "text": "1  引言"},
        {"type": "p", "text": (
            "铁路专用线装卸站场路基基床表层普遍填筑 0.30 m 厚 A 组料（渗水土）。依据《铁路路基工程施工质量验收标准》（TB 10414—2018）[1]，"
            "顶面中线及路肩高程允许偏差为 −20 mm、厚度不小于 0.30 m、平整度不超过 20 mm、横坡偏差 ±0.5%，且严禁局部薄层贴补。"
            "现场通常在粗平初压后预留精平余量，经 RTK 加密实测渗水土顶面高程，以设计标高为基准核算平地机刮削量与局部翻松补强点位，并组织 A 组料场内调配。"
        )},
        {"type": "p", "text": (
            "与等宽区间路基不同，工业铁路站场兼具大长宽比、多段阶梯变宽及道岔咽喉不规则包络特征。工程常用横断面法、规则方格网法与不规则三角网（TIN）法算量[4-7,15,17]："
            "固定间距横断面法（25 m 或 50 m）易在变宽拐点与道岔咽喉漏采特征线[7,15]；规则方格网法对斜边界裁剪繁琐，粗网格平滑微地形而细网格计算冗余[9,11]；"
            "Delaunay TIN 法虽直接忠实于离散测点[4-6,8,12]，但用于狭长变宽站场精平算量时仍面临四项瓶颈："
            "（1）无约束凸包在变宽凹口处产生虚假长边跨桥，严重虚增面积与方量[14]；"
            "（2）跨零填挖线混合三角形若按顶点平均高差求解，正负抵消将漏算局部补强量[17]；"
            "（3）CGCS2000 百万级大坐标在双精度浮点叉积判定中易发有效位截断与符号翻转[16]；"
            "（4）缺少面向站场实测的测点抽稀灵敏度曲线与高程随机误差传播量化对比[18]。"
        )},
        {"type": "p", "text": (
            "为此，本文提出耦合变宽凹包络 IDW 加密、CGCS2000 质心平移自适应高精度谓词与跨零线解析剖分的约束 TIN 精算模型，"
            "依托中煤六安电厂铁路专用线电厂站 II 场真实过程实测数据开展 10 种方法对照、分层抽稀、蒙特卡洛仿真及大坐标稳定性验证，给出可复现的算量方法与布点密度准则。"
        )},

        # ---------------- SECTION 2 ----------------
        {"type": "h1", "text": "2  约束 TIN 精算模型与误差评估方法"},
        {"type": "p", "text": (
            "本文技术路线见图 1a，涵盖设计基准面构建、凹包络 IDW 边口加密、大坐标稳健构网裁剪、跨零线解析积分及多维不确定度评估四个环节。"
        )},
        {
            "type": "figure",
            "id": "图 1",
            "path": "figures/fig1_method_zero_line.png",
            "lead": "狭长变宽铁路站场约束包络 TIN 算量技术路线与混合三角形零线解析剖分原理。",
            "caption": "a，数据质检、凹包络 IDW 加密、大坐标稳健构网与零线解析积分四阶段流程；b，1 负 2 正型混合三角形沿 Δh = 0 零线交点（Q₁₂、Q₁₃）精确剖分为局部补强锥体（V₋）与刮削楔体（V₊）的几何关系。"
        },

        {"type": "h2", "text": "2.1  设计基准面与变宽凹包络 IDW 加密"},
        {"type": "p", "text": (
            "站场渗水土设计顶面随纵坡变坡点与横坡连续变化。设测点 Pᵢ 里程为 sᵢ、横向偏距为 dᵢ，按施工图轨顶高程 Z_rail(sᵢ)、道床换算高差 ΔZ_bed（0.71 m）及排水横坡 i_c，可得设计基准高程与精平高差："
        )},
        {
            "type": "eq",
            "num": "(1)",
            "latex": r"Z_{\mathrm{des}}(s_i,d_i)=Z_{\mathrm{rail}}(s_i)-\Delta Z_{\mathrm{bed}}-i_c|d_i|,\; \Delta h_i=Z_{\mathrm{meas},i}-Z_{\mathrm{des}}",
            "html": "<i>Z</i><sub>des</sub> = <i>Z</i><sub>rail</sub>(<i>s<sub>i</sub></i>) &minus; &Delta;<i>Z</i><sub>bed</sub> &minus; <i>i<sub>c</sub></i>|<i>d<sub>i</sub></i>|<br/>&Delta;<i>h<sub>i</sub></i> = <i>Z</i><sub>meas,<i>i</i></sub> &minus; <i>Z</i><sub>des</sub>(<i>s<sub>i</sub></i>, <i>d<sub>i</sub></i>)",
            "plain": "Z_des = Z_rail(s_i) − ΔZ_bed − i_c|d_i|,  Δh_i = Z_meas,i − Z_des",
        },
        {"type": "p", "text": (
            "其中 Δhᵢ ≥ 0 表示预留精平刮削余量，Δhᵢ < 0 表示需翻松补强点位。为防止边口稀疏导致边界锯齿失真，沿线路按纵向步长 Δs = 2 m 逐桩提取左右有效施工包络（咽喉区耦合 CZ2209 道岔布置参数 L、a、b 及 1/9 辙叉偏距），边口节点 q_b 高差由邻域实测点按反距离权重法（IDW，p = 2）[13]插值赋权，首尾闭合构成凹约束多边形 Ω："
        )},
        {
            "type": "eq",
            "num": "(2)",
            "latex": r"\Delta h(q_b)=\frac{\sum_{j\in\mathcal{N}_k} w_j\Delta h_j}{\sum_{j\in\mathcal{N}_k} w_j},\quad w_j=\left(\|q_b-p_j\|_2+\delta\right)^{-p}",
            "html": "&Delta;<i>h</i>(<i>q<sub>b</sub></i>) = &Sigma;<i>w<sub>j</sub></i>&Delta;<i>h<sub>j</sub></i> / &Sigma;<i>w<sub>j</sub></i> , &ensp; <i>w<sub>j</sub></i> = (&Vert;<i>q<sub>b</sub></i> &minus; <i>p<sub>j</sub></i>&Vert;<sub>2</sub> + &delta;)<sup>&minus;<i>p</i></sup>",
            "plain": "Δh(q_b) = Σ(w_j Δh_j) / Σ w_j,   w_j = (‖q_b − p_j‖_2 + δ)^(−p)",
        },

        {"type": "h2", "text": "2.2  CGCS2000 质心平移、稳健谓词与凹域裁剪"},
        {"type": "p", "text": (
            "CGCS2000 站场坐标常达 E ≈ 4.51×10⁵ m、N ≈ 3.50×10⁶ m，直接以双精度计算方向行列式易因大数相减截断 53 bit 尾数，引发近共线拓扑翻转[16]。"
            "本文先以测区质心 (E₀, N₀) 平移得局部坐标 (Ẽᵢ, Ñᵢ) = (Eᵢ − E₀, Nᵢ − N₀)，将动态范围压缩至 10² m 级；再引入 Shewchuk 自适应误差界过滤[16]："
        )},
        {
            "type": "eq",
            "num": "(3)",
            "latex": r"\mathrm{det}_{\mathrm{fast}}=(\tilde{E}_a-\tilde{E}_c)(\tilde{N}_b-\tilde{N}_c)-(\tilde{N}_a-\tilde{N}_c)(\tilde{E}_b-\tilde{E}_c)",
            "html": "det<sub>fast</sub> = (<i>&#x1EBC;<sub>a</sub></i>&minus;<i>&#x1EBC;<sub>c</sub></i>)(<i>&#x00D1;<sub>b</sub></i>&minus;<i>&#x00D1;<sub>c</sub></i>) &minus; (<i>&#x00D1;<sub>a</sub></i>&minus;<i>&#x00D1;<sub>c</sub></i>)(<i>&#x1EBC;<sub>b</sub></i>&minus;<i>&#x1EBC;<sub>c</sub></i>)",
            "plain": "det_fast = (Ẽ_a − Ẽ_c)(Ñ_b − Ñ_c) − (Ñ_a − Ñ_c)(Ẽ_b − Ẽ_c)",
        },
        {"type": "p", "text": (
            "当 |det_fast| ≤ γ₂ S_det（γ₂ = (3 + 16ε_mach)ε_mach）落入临界态时，自动切换无误差变换精确展开求值，兼顾计算效率与符号绝对正确。"
            "Delaunay 构网后计算各三角形质心 c_m，以奇偶射线法滤除质心落于凹边界 Ω 外部的虚假长边三角形，仅保留有效集合 T_valid = {T_m | c_m ∈ Ω ∧ S_m > 10⁻⁹ m²}。"
        )},

        {"type": "h2", "text": "2.3  跨零填挖线混合三角形封闭解析体积积分"},
        {"type": "p", "text": (
            "将有效三角形 T_m（水平投影面积 S_m）三顶点高差升序排为 Δh₁ ≤ Δh₂ ≤ Δh₃。同号三角形直接按三棱柱公式 V = S_m(|Δh₁| + |Δh₂| + |Δh₃|)/3 归入刮削量 V₊ 或补强量 V₋。"
            "对 1 负 2 正型混合三角形（Δh₁ < 0 < Δh₂ ≤ Δh₃，见图 1b），沿两异号边插值零点比例 t₁ = −Δh₁/(Δh₂ − Δh₁)、t₂ = −Δh₁/(Δh₃ − Δh₁)，"
            "零线切割出底面积 S_{−,m} = t₁ t₂ S_m 的局部补强三角锥与刮削楔体，由体积守恒得封闭解："
        )},
        {
            "type": "eq",
            "num": "(4)",
            "latex": r"V_{-,m}=\frac{S_m|\Delta h_1|^3}{3(\Delta h_2-\Delta h_1)(\Delta h_3-\Delta h_1)}",
            "html": "<i>V</i><sub>&minus;,<i>m</i></sub> = <i>S<sub>m</sub></i>|&Delta;<i>h</i><sub>1</sub>|<sup>3</sup> / [3(&Delta;<i>h</i><sub>2</sub>&minus;&Delta;<i>h</i><sub>1</sub>)(&Delta;<i>h</i><sub>3</sub>&minus;&Delta;<i>h</i><sub>1</sub>)]",
            "plain": "V_{−,m} = S_m |Δh_1|³ / [3(Δh_2 − Δh_1)(Δh_3 − Δh_1)]",
        },
        {
            "type": "eq",
            "num": "(5)",
            "latex": r"V_{+,m}=\frac{1}{3}S_m(\Delta h_1+\Delta h_2+\Delta h_3)+V_{-,m}",
            "html": "<i>V</i><sub>+,<i>m</i></sub> = (1/3)<i>S<sub>m</sub></i>(&Delta;<i>h</i><sub>1</sub> + &Delta;<i>h</i><sub>2</sub> + &Delta;<i>h</i><sub>3</sub>) + <i>V</i><sub>&minus;,<i>m</i></sub>",
            "plain": "V_{+,m} = (1/3) S_m (Δh_1 + Δh_2 + Δh_3) + V_{−,m}",
        },
        {"type": "p", "text": (
            "对 2 负 1 正型混合三角形（Δh₁ ≤ Δh₂ < 0 < Δh₃），对称切割出以高点 P₃ 为顶点的刮削锥体："
        )},
        {
            "type": "eq",
            "num": "(6)",
            "latex": r"V_{+,m}=\frac{S_m\Delta h_3^3}{3(\Delta h_3-\Delta h_1)(\Delta h_3-\Delta h_2)},\; V_{-,m}=V_{+,m}-\frac{S_m}{3}\sum_{i=1}^3\Delta h_i",
            "html": "<i>V</i><sub>+,<i>m</i></sub> = <i>S<sub>m</sub></i>&Delta;<i>h</i><sub>3</sub><sup>3</sup> / [3(&Delta;<i>h</i><sub>3</sub>&minus;&Delta;<i>h</i><sub>1</sub>)(&Delta;<i>h</i><sub>3</sub>&minus;&Delta;<i>h</i><sub>2</sub>)]<br/><i>V</i><sub>&minus;,<i>m</i></sub> = <i>V</i><sub>+,<i>m</i></sub> &minus; (1/3)<i>S<sub>m</sub></i>(&Delta;<i>h</i><sub>1</sub> + &Delta;<i>h</i><sub>2</sub> + &Delta;<i>h</i><sub>3</sub>)",
            "plain": "V_{+,m} = S_m Δh_3³ / [3(Δh_3 − Δh_1)(Δh_3 − Δh_2)],  V_{−,m} = V_{+,m} − (S_m/3)ΣΔh_i",
        },
        {"type": "p", "text": (
            "累加全部有效单元即得全线刮削总量 V₊、局部补强总量 V₋ 与净可调配方量 V_net = V₊ − V₋，彻底杜绝混合单元正负抵消。"
        )},

        {"type": "h2", "text": "2.4  分层抽稀与蒙特卡洛误差传播模型"},
        {"type": "p", "text": (
            "为量化外业布点密度与 RTK 观测噪声影响：（1）按 50 m 里程分层实施 r ∈ {80%, 60%, 40%, 20%} 无放回随机抽稀（每档 M = 30 次独立重建与积分），"
            "以全量解 V_ref 计算平均绝对相对误差 MAE 与 95% 置信半宽 CI₉₅；（2）依据 TB 10101—2018[2]与 GB 50026—2020[3]，"
            "对全部实测点叠加独立高斯高程噪声 εᵢ ~ N(0, σ_z²)（σ_z ∈ {4, 10, 20, 30} mm，每档 500 次独立仿真），并严格经由式（2）向边口节点同步传递："
        )},
        {
            "type": "eq",
            "num": "(7)",
            "latex": r"\mathrm{MAE}=\frac{1}{M}\sum_{k=1}^M\frac{|V_{\mathrm{net}}^{(k)}-V_{\mathrm{ref}}|}{|V_{\mathrm{ref}}|},\quad \mathrm{CI}_{95}=\frac{1.96\sigma_V}{|V_{\mathrm{ref}}|}",
            "html": "MAE = (1/<i>M</i>)&Sigma;|<i>V</i><sub>net</sub><sup>(<i>k</i>)</sup>&minus;<i>V</i><sub>ref</sub>| / |<i>V</i><sub>ref</sub>| , &ensp; CI<sub>95</sub> = 1.96&sigma;<sub><i>V</i></sub> / |<i>V</i><sub>ref</sub>|",
            "plain": "MAE = (1/M) Σ |V_net^(k) − V_ref| / |V_ref|,   CI_95 = 1.96 σ_V / |V_ref|",
        },

        # ---------------- SECTION 3 ----------------
        {"type": "h1", "text": "3  工程实测案例与多维对照实验"},

        {"type": "h2", "text": "3.1  工程概况与精平土方空间分布"},
        {"type": "p", "text": (
            "案例依托中煤六安电厂 2×660 MW 机组工程铁路专用线电厂站 II 场（K6+048～K6+865，全长 816.7 m，横向宽度 4.41～38.33 m，长宽比 21.3∶1）。"
            "基床表层换填 0.30 m 厚渗水土，设计基准采用施工图 SX24-03-05（修）渗水土顶面标高（56.806～58.110 m，轨顶 −0.71 m，VP2 K6+140 处纵坡由 4.5‰ 变至 1.0‰）。"
            "北端 K6+050.000～K6+111.795 为 5 组 CZ2209 单开道岔咽喉区（L = 28.848 m，a = 13.839 m，b = 15.009 m，R = 180 m）；中部 K6+200～K6+400 放宽为宽幅装卸作业区；K6+400 以南经挡砟墙急剧收窄形成显著东侧凹口。"
        )},
        {"type": "p", "text": (
            "2026 年 8 月 25—26 日在粗平初压完成、平地机精平前，采用 ComNav R50 RTK（固定解高程中误差 RMS = 4 mm，CGCS2000 / 1985 国家高程基准）实测 586 点，自动剔除北界外 1 点（aa18），保留 585 个有效点（密度 3.83 点/100 m²）。"
            "结合 2 m 步长 IDW 加密的 820 个边口点，共构建 1 937 个有效约束三角形（含 151 个混合三角形，占 7.80%）。空间分布见图 2，分区汇总列于表 1。"
        )},
        {
            "type": "figure",
            "id": "图 2",
            "path": "figures/fig2_luan_tin_plan.png",
            "lead": "电厂站 II 场（K6+048～K6+865）渗水土顶面约束 TIN 空间分布与分段精平土方特征。",
            "caption": "a，1 937 个有效约束三角形待精平刮削余量 Δh 平面分级分布（横向放大，黑线标示凹包络与 Δh = 0 零线）；b，设计基准线与 585 个粗平实测点纵断面对比；c，沿线路 50 m 分段待精平整修方量分布。"
        },
        {
            "type": "table",
            "id": "表 1",
            "title": "电厂站 II 场（K6+048～K6+865）主要工程分区精平整修与局部补强土方汇总",
            "headers": ["里程分区", "面积 / m²", "刮削量 V₊ / m³", "补强量 V₋ / m³", "净可调配 / m³", "均厚 / m", "主要工程特征"],
            "rows": [
                ["K6+048～K6+100", "384.5", "62.02", "0.00", "62.02", "0.161", "北端衔接与 CZ2209 咽喉首段"],
                ["K6+100～K6+200", "1 919.4", "309.25", "0.00", "309.25", "0.161", "道岔咽喉过渡与北侧加宽段"],
                ["K6+200～K6+400", "5 877.8", "666.41", "0.00", "666.41", "0.113", "宽幅装卸场主作业区（主产区）"],
                ["K6+400～K6+500", "1 579.0", "146.30", "0.00", "146.30", "0.093", "挡砟墙急剧收窄过渡凹口段"],
                ["K6+500～K6+865", "5 528.4", "522.28", "1.91", "520.37", "0.094", "南侧墙间段，全部补强斑块集中区"],
                ["全线合计 / 均值", "15 289.3*", "1 706.26", "1.91", "1 704.35", "0.112", "理论 0.30 m 渗水土总方量 4 586.79 m³"],
            ],
            "note": "* 注：各分区面积保留 1 位小数之和 15 289.1 m² 与双精度汇总 15 289.32 m² 间 0.2 m² 差值源于舍入；其中 CZ2209 道岔区（K6+050.000～K6+111.795）面积 527.9 m²、刮削量 92.12 m³。"
        },
        {"type": "p", "text": (
            "由图 2 与表 1 可见，全线 99.19% 面积（15 165.68 m²）高于设计基准面，平均预留精平余量 0.112 m，待精平刮削量 1 706.26 m³；"
            "仅 0.81% 面积（123.64 m²）局部微低于设计面且全部集中在 K6+500～K6+865（补强量 1.91 m³，尤以 K6+600～K6+650 段 0.82 m³ 和 K6+750～K6+800 段 0.48 m³ 显著），"
            "净可调配回用 A 组料 1 704.35 m³，满足 TB 10414—2018 避免薄层贴补的施工控制要求。"
        )},

        {"type": "h2", "text": "3.2  10 种土方算量方法横向精度对比"},
        {"type": "p", "text": (
            "基于同一组实测与边口数据，系统对比 10 种算量方法（见表 2 与图 3a），揭示三项核心规律："
            "（1）**凹边界约束起决定性作用**：未裁剪凸包 TIN 在 K6+400 东侧收窄凹口产生虚假跨桥，面积膨胀 +30.5% 至 19 955.02 m²，净方量虚增 **+31.41%（+535.34 m³）**；"
            "（2）**零线剖分不可替代**：本文方法与 0.5 m 细密方格网高度一致（净方量仅差 +0.008%，补强量均为 1.91 m³），而未剖分平均高差 TIN 虽净量相消持平，却将 151 个混合三角形内的局部补强量由 1.91 m³ 低估至 1.23 m³（**漏算 −35.54%**），易导致现场漏补隐患；"
            "（3）**横断面法与粗网格存在局部失真**：标准 25 m 横断面法全线净量偏差虽仅 −0.419%，但掩盖了 CZ2209 道岔区偏低 −3.45%（88.94 vs 92.12 m³）与补强量虚增 +117.8% 的局部错配；50 m 横断面法全线系统低估 **−5.621%（−95.80 m³）**；2.0 m 和 5.0 m 方格网则受斜边锯齿影响分别波动 −0.955% 与漏算补强 −18.8%。"
        )},
        {
            "type": "table",
            "id": "表 2",
            "title": "10 种土方算量方法全线（K6+048～K6+865）计算结果与偏差对比",
            "headers": ["算量方法", "面积 / m²", "刮削 V₊ / m³", "补强 V₋ / m³", "净方量 / m³", "偏差 / %", "关键误差特征"],
            "rows": [
                ["约束包络零线 TIN（本文）", "15 289.32", "1 706.26", "1.91", "1 704.35", "0.000", "基准解（1 937 三角形，151 混合）"],
                ["未剖分平均高差 TIN", "15 289.32", "1 705.58", "1.23", "1 704.35", "0.000", "混合正负抵消，补强漏算 −35.54%"],
                ["0.5 m 规则方格网", "15 289.50", "1 706.40", "1.91", "1 704.49", "+0.008", "高密格网与零线 TIN 高度吻合"],
                ["1.0 m 规则方格网", "15 321.00", "1 706.81", "2.21", "1 704.60", "+0.015", "面积微增，补强高估 +15.7%"],
                ["2.0 m 规则方格网", "15 212.00", "1 690.07", "1.99", "1 688.08", "−0.955", "斜边界锯齿截断致面积缩水"],
                ["5.0 m 规则方格网", "15 225.00", "1 711.07", "1.55", "1 709.52", "+0.303", "粗网格平滑微低，补强漏算 −18.8%"],
                ["10 m 横断面（84 处）", "15 255.79", "1 697.29", "2.10", "1 695.20", "−0.537", "高密断面在变宽处仍有微弱欠估"],
                ["25 m 横断面（34 处）", "15 126.50", "1 701.37", "4.16", "1 697.20", "−0.419", "道岔区 −3.45%；补强虚增 +117.8%"],
                ["50 m 横断面（18 处）", "15 661.01", "1 613.44", "4.90", "1 608.55", "−5.621", "跨越变宽拐点低估 95.80 m³"],
                ["常规未裁剪凸包 TIN", "19 955.02", "2 241.75", "2.06", "2 239.69", "+31.410", "东侧凹口跨桥虚增 535.34 m³"],
            ],
            "note": "注：相对偏差以约束包络零线 TIN 净方量 1 704.35 m³ 为基准；25 m 横断面在 CZ2209 道岔区算得 88.94 m³（较基准 92.12 m³ 偏低 −3.45%）。"
        },
        {
            "type": "figure",
            "id": "图 3",
            "path": "figures/fig3_method_and_thinning.png",
            "lead": "多方法净方量偏差对比与外业测点分层抽稀灵敏度分析。",
            "caption": "a，10 种方法相对零线 TIN 基准的全线净方量偏差（未裁剪凸包 +31.41% 轴截断展示）；b，实测点按 50 m 里程分层抽稀（30 次/档）后的平均绝对误差（MAE）与 95% 置信误差半宽随测点密度衰减曲线。"
        },

        {"type": "h2", "text": "3.3  抽稀灵敏度与蒙特卡洛高程误差传播"},
        {"type": "p", "text": (
            "分层抽稀（30 次/档）与蒙特卡洛 RTK 高程噪声传播（500 次/档）联合结果列于表 3，误差趋势与量级对比见图 3b 与图 4a。"
            "在测点抽稀方面，当密度由 3.83 降至 3.04（80%）和 2.29 点/100 m²（60%）时，净方量 MAE 仅为 1.32% 与 1.87%（均 < 2%）；"
            "一旦跌破 1.54 点/100 m²（40%，点距 > 8 m），MAE 升至 2.32%、95% 置信半宽达 ±5.45%；稀疏至 0.78 点/100 m²（20%）时，95% 置信半宽剧增至 **±10.76%**。"
            "故建议同类站场保持外业 RTK 密度 **≥2.3～3.0 点/100 m²**（等效点距 5.5～6.5 m），并在道岔与拐点加密，可在节省 20%～35% 采点工作量同时将抽样误差控于 2% 内。"
        )},
        {
            "type": "table",
            "id": "表 3",
            "title": "实测点云分层抽稀灵敏度（30 次/档）与蒙特卡洛 RTK 高程噪声传播（500 次/档）联合统计",
            "headers": ["实验类型", "工况参数", "有效点数 / 噪声 σ_z", "净方量均值±标准差 / m³", "MAE / 95% 半宽", "相对误差 / %", "附注指标"],
            "rows": [
                ["分层抽稀", "保留 100%（基准）", "585 点（3.83 点/100 m²）", "1 704.35 ± 0.00", "MAE 0.00%", "CI₉₅ ±0.00", "等效点距 5.11 m"],
                ["分层抽稀", "保留 80%", "465 点（3.04 点/100 m²）", "1 691.29 ± 23.94", "MAE 1.32%", "CI₉₅ ±2.75", "等效点距 5.73 m"],
                ["分层抽稀", "保留 60%", "350 点（2.29 点/100 m²）", "1 685.57 ± 34.94", "MAE 1.87%", "CI₉₅ ±4.02", "等效点距 6.61 m"],
                ["分层抽稀", "保留 40%", "235 点（1.54 点/100 m²）", "1 706.15 ± 47.39", "MAE 2.32%", "CI₉₅ ±5.45", "等效点距 8.06 m"],
                ["分层抽稀", "保留 20%", "120 点（0.78 点/100 m²）", "1 748.74 ± 93.57", "MAE 4.88%", "CI₉₅ ±10.76", "等效点距 11.29 m"],
                ["蒙特卡洛", "RTK 实测固定解", "σ_z = 4 mm", "1 704.35 ± 4.18", "±8.19 m³", "±0.48", "V₋ 均值 1.93 m³"],
                ["蒙特卡洛", "常规 RTK 上限", "σ_z = 10 mm", "1 704.00 ± 9.97", "±19.54 m³", "±1.15", "V₋ 均值 2.02 m³"],
                ["蒙特卡洛", "遮挡快速流动站", "σ_z = 20 mm", "1 703.00 ± 21.22", "±41.59 m³", "±2.44", "V₋ 均值 2.45 m³"],
                ["蒙特卡洛", "弱固定解极限", "σ_z = 30 mm", "1 703.11 ± 31.45", "±61.65 m³", "±3.62", "V₋ 均值 3.36 m³（+74%）"],
            ],
            "note": "注：蒙特卡洛仿真均令高程噪声经 IDW(p=2) 同步传递至 820 个边口加密点后再执行零线剖分积分。"
        },
        {"type": "p", "text": (
            "误差传递对比（图 4a）揭示了两项关键机制：（1）**系统误差主导总精度**：现场 RTK 4 mm 高程随机误差经空间积分抵消后仅致净方量 95% 置信半宽 **±0.48%（±8.19 m³）**，"
            "而未裁剪凸包系统偏差（+31.41%）与 50 m 断面偏差（−5.62%）分别约为其 **65 倍**与 **11.7 倍**，证明边界约束与拓扑模型是决定精度的首要因素；"
            "（2）**高程噪声在零面附近诱发整流偏置**：σ_z 增至 30 mm 时净方量仍近似无偏，但局部补强量 V₋ 由 1.93 m³ 抬升至 3.36 m³（+74%），因零面附近噪点随机跌破设计面后仅对负半轴积分，故精平复测阶段须确保 RTK 固定解 RMS ≤ 5～10 mm。"
        )},

        {"type": "h2", "text": "3.4  CGCS2000 数值稳定性与多规模算量效率"},
        {"type": "p", "text": (
            "以站场真实坐标（E = 451 365 m，N = 3 504 500 m）构造 20 m 跨度近共线点集，在 5 档横向微扰 ε 下各重复 1 000 次判定，并实测 1 024～499 849 点构网算量耗时（见表 4 及图 4b、图 4c）。"
            "原始直接叉积在 ε = 10⁻⁵ m 误判率即达 29.1%，在 10⁻⁷～10⁻¹¹ m 飙升至 76.6%～79.4%；局部平移将 10⁻⁹ m 以上误判降至 0.0%，叠加自适应精确谓词后全档降为 0.0%。"
            "多规模端到端耗时遵循近线性标度 T ∝ N¹·¹⁰，50 万点冷启 284.04 ms、4 线程热启 145.47 ms，六安站场 1 405 节点可在 1 ms 内完成核心求解。"
            "需客观指出，多线程改变 IEEE-754 累加次序在 25 万～50 万点上产生 3.26×10⁻⁹～2.14×10⁻⁸ m³ 正常浮点舍入尾差（相对总方量约 10⁻¹⁵ 级），工程可忽略。"
        )},
        {
            "type": "figure",
            "id": "图 4",
            "path": "figures/fig4_uncertainty_and_stability.png",
            "lead": "蒙特卡洛高程误差传播、CGCS2000 大坐标符号稳定性及多规模算量效率标度。",
            "caption": "a，高程随机噪声（95% 置信半宽）与 50 m 断面、未裁剪凸包系统偏差的对数量级对比；b，CGCS2000 坐标下不同微扰 ε 的符号误判率（1 000 次/档）；c，1 024～499 849 点端到端耗时双对数标度及 4 线程加速。"
        },
        {
            "type": "table",
            "id": "表 4",
            "title": "CGCS2000 大坐标近共线符号误判率与多规模点云算量效率实测",
            "headers": ["测试类别", "测试工况 / 点数", "原始 / 单线程", "本文 / 4 线程", "性能与误差评注"],
            "rows": [
                ["大坐标判定", "ε = 10⁻³ / 10⁻⁵ m", "0.0% / 29.1%", "0.0% / 0.0%", "原始公式在 0.01 mm 处即大幅失效"],
                ["大坐标判定", "ε = 10⁻⁷ / 10⁻⁹ m", "77.9% / 76.6%", "0.0% / 0.0%", "质心平移释放约 10 位尾数精度"],
                ["大坐标判定", "ε = 10⁻¹¹ m（1 000 次）", "79.4%", "0.1%（平移）/ 0.0%（精确）", "精确谓词消除残余符号翻转"],
                ["算量效率", "1 024 / 10 201 点", "0.28 / 4.61 ms", "3 621.6 / 2 213.9 k点/s", "中小型站场毫秒级实时响应"],
                ["算量效率", "100 489 / 250 000 点", "49.15 / 144.56 ms", "2 044.5 k点/s / 67.76 ms", "25 万点 4 线程舍入差 1.44×10⁻⁸ m³"],
                ["算量效率", "499 849 点（99.7 万片）", "284.04 ms（冷启）", "145.47 ms（4 线程热启）", "T ∝ N¹·¹⁰；浮点舍入 3.26×10⁻⁹ m³"],
            ],
            "note": "注：效率测试于 Apple Silicon 平台（C++20 -O3）执行；2/4/8 线程相对单线程差异处于 10⁻⁹～10⁻⁸ m³ 正常 IEEE-754 浮点舍入量级。"
        },

        # ---------------- SECTION 4 ----------------
        {"type": "h1", "text": "4  讨论与局限性"},
        {"type": "p", "text": (
            "本文方法在工程应用中仍存在三方面边界条件与待完善之处："
            "（1）**线性面片假设对特征点采集的依赖**：TIN 假定三角形内地形线性过渡，若粗平表层存在漏测洼坑或车辙则无法凭空恢复，外业仍须坚持边脚、坡折及道岔特征点优先布设；"
            "（2）**凹包络对先验几何的依赖及压实/松方换算**：本文咽喉区结合了 CZ2209 道岔参数与 2 m 步长边口加密，早期无挡砟墙填筑阶段可进一步融合 Alpha-Shape 与 BIM 设计边线实现全自动边界提取[10]；此外，算量结果为几何压实密实方量，现场装运调配须按试验室松铺/压实系数（1.15～1.25）换算；"
            "（3）**多源感知融合**：后续可依托本文 50 万点亚秒级构网引擎，融合无人机倾斜摄影或车载 LiDAR 点云与 RTK 高程基准[9,11-12]，提升大型编组站动态土方监测自动化水平。"
        )},

        # ---------------- SECTION 5 ----------------
        {"type": "h1", "text": "5  结论"},
        {"type": "p", "text": (
            "（1）在长宽比 21.3∶1 的六安电厂站 II 场，约束包络零线 TIN 法算得待精平刮削量 1 706.26 m³、局部补强量 1.91 m³、净可调配方量 1 704.35 m³，与 0.5 m 细密方格网仅差 +0.008%，且能沿 Δh = 0 零线精确定位全部微低补强区，契合 TB 10414—2018 施工控制要求。"
        )},
        {"type": "p", "text": (
            "（2）未裁剪凸包 TIN 因凹口跨桥虚增净量 +31.41%（+535.34 m³）；未剖分平均高差 TIN 漏算局部补强量 −35.54%；25 m 横断面法在道岔区偏低 −3.45% 且虚增补强 +117.8%，50 m 断面全线低估 −5.621%。凹域边界约束与零线解析剖分是精度保障核心。"
        )},
        {"type": "p", "text": (
            "（3）RTK 4 mm 随机高程误差仅传播为 ±0.48%（±8.19 m³）净方量置信半宽，约为未裁剪凸包系统偏差的 1/65；但较大高程噪声（20～30 mm）会在零面处诱发整流偏置虚增补强量。维持外业 RTK 密度 ≥2.3～3.0 点/100 m² 可将抽稀 MAE 稳控于 2% 内。"
        )},
        {"type": "p", "text": (
            "（4）质心局部平移结合自适应高精度谓词彻底消除了 CGCS2000 大坐标下高达 79.4% 的近共线符号误判风险；端到端构网算量满足 T ∝ N¹·¹⁰，50 万点 4 线程耗时 145.47 ms，兼具工程可靠性与大规模点云扩展潜力。"
        )},
    ]

    return {"meta": meta, "sections": sections, "refs": REFERENCES_18}


# ==============================================================================
# 1. Markdown Exporter (.md)
# ==============================================================================
def export_markdown(doc: Dict[str, Any]) -> None:
    m = doc["meta"]
    lines = [
        f"> **{m['category']}**（6 000 字双栏期刊定稿）",
        "",
        f"# {m['title_zh']}",
        "",
        f"**{m['author_zh']}**（{m['affil_zh']}）",
        "",
        f"**中图分类号：** {m['clc']}　　**文献标志码：** {m['doc_code']}",
        "",
        f"**摘　要：** {m['abstract_zh']}",
        "",
        f"**关键词：** {m['keywords_zh']}",
        "",
        "---",
        "",
        f"## {m['title_en']}",
        "",
        f"**{m['author_en']}** (*{m['affil_en']}*)",
        "",
        f"**Abstract:** {m['abstract_en']}",
        "",
        f"**Key words:** {m['keywords_en']}",
        "",
        f"*{m['author_bio']}*",
        "",
        "---",
        "",
    ]

    for blk in doc["sections"]:
        t = blk["type"]
        if t == "h1":
            lines.extend([f"## {blk['text']}", ""])
        elif t == "h2":
            lines.extend([f"### {blk['text']}", ""])
        elif t == "p":
            lines.extend([blk["text"], ""])
        elif t == "eq":
            lines.extend(["$$", f"{blk['latex']} \\tag{{{blk['num'].strip('()')}}}", "$$", ""])
        elif t == "figure":
            lines.extend([
                f"![{blk['id']} {blk['lead']}]({blk['path']})",
                "",
                f"**{blk['id']} | {blk['lead']}** {blk['caption']}",
                "",
            ])
        elif t == "table":
            lines.extend([f"**{blk['id']} | {blk['title']}**", ""])
            h = blk["headers"]
            lines.append("| " + " | ".join(h) + " |")
            lines.append("| " + " | ".join(["---"] * len(h)) + " |")
            for row in blk["rows"]:
                lines.append("| " + " | ".join(row) + " |")
            lines.append("")
            if blk.get("note"):
                lines.extend([f"*{blk['note']}*", ""])

    lines.extend(["## 参考文献", ""])
    for ref in doc["refs"]:
        lines.extend([ref, ""])

    lines.extend([
        "---",
        "",
        "**数据与方法可复现性说明：** 本文实测统计与多维实验均基于中煤六安电厂铁路专用线电厂站 II 场（K6+048～K6+865）过程实测与施工图 SX24-03-05 设计基准完成，所给解析公式与算法参数完整公开，支持独立复现。",
        "",
        "**利益冲突声明：** 作者声明不存在任何潜在利益冲突。",
        "",
    ])

    MD_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote 6000-word Markdown: {MD_PATH} ({MD_PATH.stat().st_size // 1024} KB)")


# ==============================================================================
# 2. Nature-Style Two-Column Print HTML -> Headless Chrome PDF (.pdf)
# ==============================================================================
def md_inline_to_html(text: str) -> str:
    esc = html.escape(text)
    esc = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc)
    esc = re.sub(r"\[(\d+(?:[\-,—]\d+)*)\]", r'<sup class="cite">[\1]</sup>', esc)
    esc = re.sub(r"([A-Za-zΔγσεẼÑ])_\{([^}]+)\}", r"<i>\1</i><sub>\2</sub>", esc)
    esc = re.sub(r"(det|[A-Za-zΔγσεẼÑ])_([A-Za-z0-9+−\-]+)", lambda m: (
        f"{m.group(1)}<sub>{m.group(2)}</sub>" if m.group(1) == "det"
        else f"<i>{m.group(1)}</i><sub>{m.group(2)}</sub>"
    ), esc)
    return esc


def img_to_data_uri(rel_path: str) -> str:
    p = PAPER_DIR / rel_path
    return f"data:image/png;base64,{base64.b64encode(p.read_bytes()).decode('ascii')}"


def export_html_and_pdf(doc: Dict[str, Any]) -> None:
    m = doc["meta"]

    masthead = f"""
    <header class="masthead">
      <div class="cat-bar">
        <span class="cat-tag">{html.escape(m['category'])}</span>
        <span class="cat-meta">中图分类号：{html.escape(m['clc'])} &ensp;|&ensp; 文献标志码：{html.escape(m['doc_code'])}</span>
      </div>
      <h1 class="paper-title">{html.escape(m['title_zh'])}</h1>
      <div class="author-row">
        <span class="author-name">{html.escape(m['author_zh'])}<sup>1</sup></span>
        <span class="affil-inline">（1. {html.escape(m['affil_zh'])}）</span>
      </div>
      <div class="abstract-box">
        <p class="abs-text"><span class="abs-tag">摘　要：</span>{md_inline_to_html(m['abstract_zh'])}</p>
        <p class="kw-line"><strong>关键词：</strong>{html.escape(m['keywords_zh'])}</p>
      </div>
      <div class="en-block">
        <div class="en-title">{html.escape(m['title_en'])}</div>
        <div class="en-author">{html.escape(m['author_en'])}<sup>1</sup> <span class="en-affil">({html.escape(m['affil_en'])})</span></div>
        <p class="en-abs"><strong>Abstract:</strong> {html.escape(m['abstract_en'])}</p>
        <p class="en-kw"><strong>Key words:</strong> {html.escape(m['keywords_en'])}</p>
      </div>
      <div class="bio-line">{html.escape(m['author_bio'])}</div>
    </header>
    """

    flow_parts = []
    for blk in doc["sections"]:
        t = blk["type"]
        if t == "h1":
            flow_parts.append(f'<h2 class="sec-h1">{html.escape(blk["text"])}</h2>')
        elif t == "h2":
            flow_parts.append(f'<h3 class="sec-h2">{html.escape(blk["text"])}</h3>')
        elif t == "p":
            flow_parts.append(f'<p class="body-p">{md_inline_to_html(blk["text"])}</p>')
        elif t == "eq":
            flow_parts.append(f"""
            <div class="eq-row">
              <div class="eq-math">{blk['html']}</div>
              <div class="eq-num">{html.escape(blk['num'])}</div>
            </div>
            """)
        elif t == "figure":
            uri = img_to_data_uri(blk["path"])
            flow_parts.append(f"""
            <figure class="fig-span">
              <img src="{uri}" alt="{html.escape(blk['id'])}"/>
              <figcaption>
                <span class="fig-lead">{html.escape(blk['id'])} | {html.escape(blk['lead'])}</span>
                <span>{md_inline_to_html(blk['caption'])}</span>
              </figcaption>
            </figure>
            """)
        elif t == "table":
            ths = "".join(f"<th>{md_inline_to_html(h)}</th>" for h in blk["headers"])
            trs = []
            for r_idx, row in enumerate(blk["rows"]):
                is_total = (r_idx == len(blk["rows"]) - 1 and ("合计" in row[0] or "汇总" in row[0]))
                cls = ' class="total-row"' if is_total else ""
                tds = []
                for c_idx, cell in enumerate(row):
                    if c_idx == 0 or c_idx == len(row) - 1:
                        align = "left"
                    elif blk["id"] in ("表 3", "表 4") and c_idx in (1, 2):
                        align = "left"
                    else:
                        align = "right"
                    nw = " white-space:nowrap;" if c_idx == 0 else ""
                    tds.append(f'<td style="text-align:{align};{nw}">{md_inline_to_html(cell)}</td>')
                trs.append(f"<tr{cls}>{''.join(tds)}</tr>")
            note_html = f'<div class="tbl-note">{md_inline_to_html(blk["note"])}</div>' if blk.get("note") else ""
            flow_parts.append(f"""
            <div class="tbl-span">
              <div class="tbl-cap"><strong>{html.escape(blk['id'])}</strong> &ensp; {md_inline_to_html(blk['title'])}</div>
              <table class="three-line">
                <thead><tr>{ths}</tr></thead>
                <tbody>{''.join(trs)}</tbody>
              </table>
              {note_html}
            </div>
            """)

    ref_items = "".join(f'<li class="ref-item">{html.escape(r)}</li>' for r in doc["refs"])
    flow_parts.append(f"""
    <h2 class="sec-h1">参考文献（References）</h2>
    <ul class="ref-list">{ref_items}</ul>
    <div class="nature-endnote">
      <p><strong>数据与方法可复现性说明</strong>　本文实测统计与多维实验均基于中煤六安电厂铁路专用线电厂站 II 场（K6+048～K6+865）过程实测与 SX24-03-05 设计基准完成，所给解析公式完整公开，支持独立复现。</p>
      <p><strong>利益冲突声明</strong>　作者声明不存在任何潜在利益冲突。</p>
    </div>
    """)

    full_html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>{html.escape(m['title_zh'])}</title>
<style>
  @page {{
    size: A4 portrait;
    margin: 15.5mm 14mm 15.5mm 14mm;
    @top-left {{
      content: "狭长变宽铁路站场路基渗水土精平土方约束 TIN 精算与误差传递分析";
      font-family: "Helvetica Neue", "PingFang SC", sans-serif;
      font-size: 7pt;
      color: #666666;
      border-bottom: 0.5pt solid #d4d4d8;
      padding-bottom: 2.5pt;
      margin-bottom: 5pt;
    }}
    @top-right {{
      content: "蒋志伟";
      font-family: "Helvetica Neue", "PingFang SC", sans-serif;
      font-size: 7pt;
      color: #666666;
      border-bottom: 0.5pt solid #d4d4d8;
      padding-bottom: 2.5pt;
      margin-bottom: 5pt;
    }}
    @bottom-center {{
      content: "— " counter(page) " —";
      font-family: "Helvetica Neue", "Times New Roman", serif;
      font-size: 8pt;
      color: #555555;
    }}
  }}
  @page :first {{
    @top-left {{ content: none; border: none; }}
    @top-right {{ content: none; border: none; }}
  }}

  * {{ box-sizing: border-box; }}
  body {{
    font-family: "Songti SC", "STSong", "SimSun", "Times New Roman", Georgia, serif;
    font-size: 8.85pt;
    line-height: 1.54;
    color: #1a1a1a;
    margin: 0;
    padding: 0;
    text-rendering: optimizeLegibility;
    -webkit-font-smoothing: antialiased;
  }}

  /* Full-width Nature Journal Masthead */
  .masthead {{
    margin-bottom: 9pt;
  }}
  .cat-bar {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    border-top: 2pt solid #1a1a1a;
    border-bottom: 0.5pt solid #d4d4d8;
    padding: 3.5pt 0 3pt 0;
    margin-bottom: 8pt;
  }}
  .cat-tag {{
    font-family: "Helvetica Neue", "PingFang SC", sans-serif;
    font-size: 7.5pt;
    font-weight: 700;
    letter-spacing: 0.6pt;
    color: #3C5488;
  }}
  .cat-meta {{
    font-family: "Helvetica Neue", "PingFang SC", sans-serif;
    font-size: 7.3pt;
    color: #555555;
  }}
  .paper-title {{
    font-family: "PingFang SC", "Heiti SC", "Helvetica Neue", sans-serif;
    font-size: 15.2pt;
    font-weight: 700;
    line-height: 1.28;
    color: #000000;
    margin: 0 0 5pt 0;
  }}
  .author-row {{
    margin-bottom: 7pt;
  }}
  .author-name {{
    font-family: "PingFang SC", sans-serif;
    font-size: 9.8pt;
    font-weight: 700;
    color: #1a1a1a;
  }}
  .affil-inline {{
    font-size: 8.2pt;
    color: #555555;
  }}
  .abstract-box {{
    background: #F8FAFC;
    border-left: 2.8pt solid #3C5488;
    padding: 6.5pt 10pt;
    margin-bottom: 6pt;
  }}
  .abs-tag {{
    font-family: "PingFang SC", sans-serif;
    font-weight: 700;
    color: #3C5488;
  }}
  .abs-text {{
    font-size: 8.1pt;
    line-height: 1.48;
    margin: 0 0 3.5pt 0;
    text-align: justify;
    color: #222222;
  }}
  .kw-line {{
    font-size: 7.9pt;
    margin: 0;
    color: #333333;
  }}
  .en-block {{
    border-top: 0.5pt solid #d4d4d8;
    border-bottom: 0.5pt solid #d4d4d8;
    padding: 5.5pt 0;
    margin-bottom: 4pt;
    font-family: "Times New Roman", Georgia, serif;
  }}
  .en-title {{
    font-family: "Helvetica Neue", Arial, sans-serif;
    font-size: 9.8pt;
    font-weight: 700;
    line-height: 1.26;
    color: #111111;
    margin-bottom: 2pt;
  }}
  .en-author {{
    font-size: 8.1pt;
    font-weight: 600;
    color: #222222;
    margin-bottom: 3pt;
  }}
  .en-affil {{
    font-weight: 400;
    font-style: italic;
    color: #555555;
  }}
  .en-abs, .en-kw {{
    font-size: 7.6pt;
    line-height: 1.38;
    text-align: justify;
    margin: 0 0 2.5pt 0;
    color: #262626;
  }}
  .en-kw {{ margin-bottom: 0; }}
  .bio-line {{
    font-size: 7.4pt;
    color: #666666;
    padding-bottom: 3pt;
    border-bottom: 0.7pt solid #1a1a1a;
  }}

  /* Authentic Two-Column Journal Body */
  .two-col {{
    column-count: 2;
    column-gap: 6.2mm;
    column-fill: balance;
  }}
  .sec-h1 {{
    font-family: "PingFang SC", "Helvetica Neue", sans-serif;
    font-size: 10.2pt;
    font-weight: 700;
    color: #000000;
    margin: 9pt 0 4pt 0;
    padding-bottom: 2pt;
    border-bottom: 0.7pt solid #3C5488;
    break-after: avoid;
    page-break-after: avoid;
  }}
  .sec-h2 {{
    font-family: "PingFang SC", "Helvetica Neue", sans-serif;
    font-size: 9.1pt;
    font-weight: 700;
    color: #1f2937;
    margin: 7pt 0 3pt 0;
    break-after: avoid;
    page-break-after: avoid;
  }}
  .body-p {{
    text-indent: 2em;
    text-align: justify;
    margin: 0 0 4.5pt 0;
    orphans: 2;
    widows: 2;
  }}
  .cite {{
    font-family: "Times New Roman", serif;
    font-size: 6.6pt;
    color: #3C5488;
    vertical-align: super;
    line-height: 0;
  }}

  /* Single-Column Equations (compact so zero column overflow!) */
  .eq-row {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin: 4.5pt 0 5pt 0;
    padding: 2.5pt 0;
    break-inside: avoid;
    page-break-inside: avoid;
  }}
  .eq-math {{
    flex: 1;
    text-align: center;
    font-family: "Times New Roman", "STIXGeneral", Georgia, serif;
    font-size: 8.3pt;
    line-height: 1.45;
    color: #111111;
  }}
  .eq-num {{
    width: 22pt;
    text-align: right;
    font-family: "Times New Roman", serif;
    font-size: 8.2pt;
    color: #333333;
  }}

  /* Full-Width Spanning Nature Figures */
  .fig-span {{
    column-span: all;
    margin: 7pt 0 8pt 0;
    padding: 0;
    break-inside: avoid;
    page-break-inside: avoid;
  }}
  .fig-span img {{
    display: block;
    width: 96%;
    max-height: 98mm;
    object-fit: contain;
    margin: 0 auto 4pt auto;
  }}
  .fig-span figcaption {{
    font-family: "Helvetica Neue", "PingFang SC", sans-serif;
    font-size: 7.7pt;
    line-height: 1.44;
    color: #333333;
    text-align: justify;
    padding-top: 2.5pt;
    border-top: 0.5pt solid #e5e7eb;
  }}
  .fig-lead {{
    font-weight: 700;
    color: #000000;
  }}

  /* Full-Width Spanning Three-Line Tables */
  .tbl-span {{
    column-span: all;
    margin: 6.5pt 0 7.5pt 0;
    break-inside: avoid;
    page-break-inside: avoid;
  }}
  .tbl-cap {{
    font-family: "PingFang SC", "Helvetica Neue", sans-serif;
    font-size: 8.2pt;
    color: #111111;
    margin-bottom: 3pt;
    break-after: avoid;
  }}
  table.three-line {{
    width: 100%;
    border-collapse: collapse;
    font-size: 7.5pt;
    line-height: 1.34;
    border-top: 1.2pt solid #1a1a1a;
    border-bottom: 1.2pt solid #1a1a1a;
  }}
  table.three-line thead th {{
    font-family: "PingFang SC", "Helvetica Neue", sans-serif;
    font-weight: 700;
    color: #111111;
    padding: 3.2pt 3.5pt;
    border-bottom: 0.6pt solid #1a1a1a;
    text-align: center;
    white-space: nowrap;
  }}
  table.three-line tbody td {{
    padding: 2.4pt 3.5pt;
    color: #222222;
    vertical-align: middle;
  }}
  table.three-line tbody tr.total-row td {{
    border-top: 0.5pt solid #666666;
    font-weight: 700;
    color: #000000;
    background: #F8FAFC;
  }}
  .tbl-note {{
    font-size: 7.1pt;
    color: #555555;
    margin-top: 2.5pt;
    line-height: 1.38;
    text-align: justify;
  }}

  /* Compact Two-Column References & Endnote */
  .ref-list {{
    list-style: none;
    padding: 0;
    margin: 0;
  }}
  .ref-item {{
    font-size: 7.35pt;
    line-height: 1.42;
    color: #262626;
    padding-left: 1.9em;
    text-indent: -1.9em;
    margin-bottom: 2pt;
    text-align: justify;
  }}
  .nature-endnote {{
    margin-top: 7pt;
    padding: 5.5pt 8pt;
    border-top: 0.7pt solid #3C5488;
    border-bottom: 0.5pt solid #d4d4d8;
    background: #F8FAFC;
    font-size: 7.2pt;
    line-height: 1.42;
    color: #333333;
    break-inside: avoid;
  }}
  .nature-endnote p {{ margin: 0 0 2.5pt 0; text-align: justify; }}
  .nature-endnote p:last-child {{ margin-bottom: 0; }}
</style>
</head>
<body>
{masthead}
<div class="two-col">
{''.join(flow_parts)}
</div>
</body>
</html>
"""
    HTML_PATH.write_text(full_html, encoding="utf-8")

    chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    subprocess.run([
        chrome,
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--no-pdf-header-footer",
        f"--print-to-pdf={PDF_PATH}",
        HTML_PATH.as_uri(),
    ], check=True)
    print(f"Rendered 6000-word 2-col Nature PDF: {PDF_PATH} ({PDF_PATH.stat().st_size // 1024} KB)")


# ==============================================================================
# 3. Genuine Editable Two-Column Nature Word (.docx) Exporter
# ==============================================================================
def png_dimensions(path: Path) -> Tuple[int, int]:
    w, h = struct.unpack(">II", path.read_bytes()[16:24])
    return w, h


def xml_esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def make_runs(text: str, font_zh: str = "宋体", font_en: str = "Times New Roman",
              size_hp: int = 18, color: str = "1A1A1A", base_bold: bool = False) -> str:
    pattern = r"(\*\*.*?\*\*|\[\d+(?:[\-,—]\d+)*\]|(?:det|[A-Za-zΔγσεẼÑ])_\{[^}]+\}|(?:det|[A-Za-zΔγσεẼÑ])_[A-Za-z0-9+−\-]+)"
    tokens = re.split(pattern, text)
    out = []

    def emit(val: str, bold: bool = False, italic: bool = False, vert: str = "", c: str = color, sz: int = size_hp):
        if not val:
            return
        b_xml = "<w:b/>" if bold else ""
        i_xml = "<w:i/>" if italic else ""
        v_xml = f'<w:vertAlign w:val="{vert}"/>' if vert else ""
        rpr = (
            f'<w:rPr>'
            f'<w:rFonts w:ascii="{font_en}" w:hAnsi="{font_en}" w:eastAsia="{font_zh}" w:cs="{font_en}"/>'
            f'{b_xml}{i_xml}'
            f'<w:color w:val="{c}"/>'
            f'<w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/>'
            f'{v_xml}'
            f'</w:rPr>'
        )
        out.append(f'<w:r>{rpr}<w:t xml:space="preserve">{xml_esc(val)}</w:t></w:r>')

    for tok in tokens:
        if not tok:
            continue
        if tok.startswith("**") and tok.endswith("**"):
            emit(tok[2:-2], bold=True)
        elif re.fullmatch(r"\[\d+(?:[\-,—]\d+)*\]", tok):
            emit(tok, bold=base_bold, vert="superscript", c="3C5488", sz=max(12, size_hp - 4))
        elif "_" in tok and re.fullmatch(r"(?:det|[A-Za-zΔγσεẼÑ])_(?:\{[^}]+\}|[A-Za-z0-9+−\-]+)", tok):
            bp, sp = tok.split("_", 1)
            sp = sp.strip("{}")
            emit(bp, bold=base_bold, italic=(bp != "det"))
            emit(sp, bold=base_bold, vert="subscript", sz=max(12, size_hp - 4))
        else:
            emit(tok, bold=base_bold)
    return "".join(out)


def make_para(runs_xml: str, align: str = "both", indent_chars: int = 0,
              before_twips: int = 0, after_twips: int = 70, line_twips: int = 270,
              keep_next: bool = False, keep_lines: bool = False,
              left_border: str = "", top_border: str = "", bottom_border: str = "",
              shading: str = "", left_indent: int = 0, hanging: int = 0,
              sect_break_cols: int = 0) -> str:
    """
    If sect_break_cols in (1, 2), attaches a continuous section break ending the PREVIOUS section
    with `sect_break_cols` columns (Word OOXML convention: sectPr in pPr terminates the preceding section!).
    """
    ppr = ["<w:pPr>"]
    if keep_next:
        ppr.append("<w:keepNext/>")
    if keep_lines:
        ppr.append("<w:keepLines/>")
    if left_border or top_border or bottom_border:
        ppr.append("<w:pBdr>")
        if top_border:
            ppr.append(f'<w:top w:val="single" w:sz="16" w:space="3" w:color="{top_border}"/>')
        if bottom_border:
            ppr.append(f'<w:bottom w:val="single" w:sz="6" w:space="3" w:color="{bottom_border}"/>')
        if left_border:
            ppr.append(f'<w:left w:val="single" w:sz="22" w:space="8" w:color="{left_border}"/>')
        ppr.append("</w:pBdr>")
    if shading:
        ppr.append(f'<w:shd w:val="clear" w:color="auto" w:fill="{shading}"/>')
    ppr.append(f'<w:spacing w:before="{before_twips}" w:after="{after_twips}" w:line="{line_twips}" w:lineRule="exact"/>')
    ind = []
    if left_indent:
        ind.append(f'w:left="{left_indent}"')
    if hanging:
        ind.append(f'w:hanging="{hanging}"')
    elif indent_chars:
        ind.append(f'w:firstLineChars="{indent_chars * 100}"')
    if ind:
        ppr.append(f'<w:ind {" ".join(ind)}/>')
    ppr.append(f'<w:jc w:val="{align}"/>')
    if sect_break_cols in (1, 2):
        cols_xml = '<w:cols w:num="1"/>' if sect_break_cols == 1 else '<w:cols w:num="2" w:space="360"/>'
        ppr.append(f"""
        <w:sectPr>
          <w:footerReference w:type="default" r:id="rId2" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/>
          <w:type w:val="continuous"/>
          <w:pgSz w:w="11906" w:h="16838"/>
          <w:pgMar w:top="900" w:right="850" w:bottom="900" w:left="850" w:header="500" w:footer="500" w:gutter="0"/>
          {cols_xml}
        </w:sectPr>
        """)
    ppr.append("</w:pPr>")
    return f"<w:p>{''.join(ppr)}{runs_xml}</w:p>"


def make_col_equation(eq_plain: str, eq_num: str) -> str:
    # Fits strictly inside a single 4923 dxa column!
    w_eq, w_num = 4323, 600
    r_eq = make_runs(eq_plain, font_zh="宋体", font_en="Cambria Math", size_hp=16, color="111111")
    r_num = make_runs(eq_num, font_zh="宋体", font_en="Times New Roman", size_hp=16, color="333333")
    return f"""
    <w:tbl>
      <w:tblPr>
        <w:tblW w:w="{w_eq+w_num}" w:type="dxa"/>
        <w:tblBorders>
          <w:top w:val="none"/><w:left w:val="none"/><w:bottom w:val="none"/>
          <w:right w:val="none"/><w:insideH w:val="none"/><w:insideV w:val="none"/>
        </w:tblBorders>
        <w:tblCellMar><w:top w:w="40" w:type="dxa"/><w:bottom w:w="40" w:type="dxa"/></w:tblCellMar>
      </w:tblPr>
      <w:tblGrid><w:gridCol w:w="{w_eq}"/><w:gridCol w:w="{w_num}"/></w:tblGrid>
      <w:tr>
        <w:trPr><w:cantSplit/></w:trPr>
        <w:tc><w:tcPr><w:tcW w:w="{w_eq}" w:type="dxa"/><w:vAlign w:val="center"/></w:tcPr>{make_para(r_eq, align="center", after_twips=20, line_twips=230)}</w:tc>
        <w:tc><w:tcPr><w:tcW w:w="{w_num}" w:type="dxa"/><w:vAlign w:val="center"/></w:tcPr>{make_para(r_num, align="right", after_twips=20, line_twips=230)}</w:tc>
      </w:tr>
    </w:tbl>
    """


def make_full_three_line_table(headers: List[str], rows: List[List[str]], tbl_id: str) -> str:
    total_w = 10206  # 180 mm full spanning width!
    ncols = len(headers)
    if ncols == 7 and tbl_id == "表 1":
        col_ws = [1650, 1050, 1200, 1150, 1200, 956, 3000]
    elif ncols == 7 and tbl_id == "表 2":
        col_ws = [2150, 1060, 1060, 960, 1080, 980, 2916]
    elif ncols == 7 and tbl_id == "表 3":
        col_ws = [1000, 1520, 1880, 1780, 1260, 1140, 1626]
    elif ncols == 5:
        col_ws = [1200, 2100, 1850, 2150, 2906]
    else:
        col_ws = [total_w // ncols] * ncols
        col_ws[-1] += total_w - sum(col_ws)

    grid_xml = "".join(f'<w:gridCol w:w="{w}"/>' for w in col_ws)
    hdr_cells = []
    for i, h in enumerate(headers):
        runs = make_runs(h, font_zh="黑体", font_en="Arial", size_hp=15, color="111111", base_bold=True)
        hdr_cells.append(f"""
        <w:tc>
          <w:tcPr>
            <w:tcW w:w="{col_ws[i]}" w:type="dxa"/>
            <w:tcBorders>
              <w:top w:val="single" w:sz="12" w:space="0" w:color="1A1A1A"/>
              <w:bottom w:val="single" w:sz="6" w:space="0" w:color="1A1A1A"/>
              <w:left w:val="none"/><w:right w:val="none"/>
            </w:tcBorders>
            <w:vAlign w:val="center"/>
          </w:tcPr>
          {make_para(runs, align="center", after_twips=0, line_twips=210)}
        </w:tc>
        """)
    trs = [f'<w:tr><w:trPr><w:tblHeader/><w:cantSplit/></w:trPr>{"".join(hdr_cells)}</w:tr>']

    for r_i, row in enumerate(rows):
        is_last = (r_i == len(rows) - 1)
        is_total = is_last and ("合计" in row[0] or "汇总" in row[0])
        cells = []
        for c_i, val in enumerate(row):
            if c_i == 0 or c_i == ncols - 1 or (tbl_id in ("表 3", "表 4") and c_i in (1, 2)):
                align = "left"
            else:
                align = "right"
            runs = make_runs(val, font_zh="宋体", font_en="Times New Roman", size_hp=15,
                             color="111111" if is_total else "222222", base_bold=is_total)
            top_b = '<w:top w:val="single" w:sz="4" w:space="0" w:color="666666"/>' if is_total else '<w:top w:val="none"/>'
            bot_b = '<w:bottom w:val="single" w:sz="12" w:space="0" w:color="1A1A1A"/>' if is_last else '<w:bottom w:val="none"/>'
            shd = '<w:shd w:val="clear" w:color="auto" w:fill="F8FAFC"/>' if is_total else ""
            cells.append(f"""
            <w:tc>
              <w:tcPr>
                <w:tcW w:w="{col_ws[c_i]}" w:type="dxa"/>
                <w:tcBorders>{top_b}{bot_b}<w:left w:val="none"/><w:right w:val="none"/></w:tcBorders>
                {shd}<w:vAlign w:val="center"/>
              </w:tcPr>
              {make_para(runs, align=align, after_twips=0, line_twips=205)}
            </w:tc>
            """)
        trs.append(f'<w:tr><w:trPr><w:cantSplit/></w:trPr>{"".join(cells)}</w:tr>')

    return f"""
    <w:tbl>
      <w:tblPr>
        <w:tblW w:w="{total_w}" w:type="dxa"/>
        <w:tblLayout w:type="fixed"/>
        <w:tblBorders>
          <w:top w:val="single" w:sz="12" w:space="0" w:color="1A1A1A"/>
          <w:bottom w:val="single" w:sz="12" w:space="0" w:color="1A1A1A"/>
          <w:left w:val="none"/><w:right w:val="none"/>
          <w:insideH w:val="none"/><w:insideV w:val="none"/>
        </w:tblBorders>
        <w:tblCellMar>
          <w:top w:w="40" w:type="dxa"/><w:bottom w:w="40" w:type="dxa"/>
          <w:left w:w="55" w:type="dxa"/><w:right w:w="55" w:type="dxa"/>
        </w:tblCellMar>
      </w:tblPr>
      <w:tblGrid>{grid_xml}</w:tblGrid>
      {''.join(trs)}
    </w:tbl>
    """


def make_full_image(rid: str, docpr_id: int, name: str, png_path: Path, width_cm: float = 17.2) -> str:
    pw, ph = png_dimensions(png_path)
    cx = int(width_cm * 360000)
    cy = int(cx * (ph / pw))
    return f"""
    <w:p>
      <w:pPr><w:keepNext/><w:spacing w:before="90" w:after="40" w:line="240" w:lineRule="auto"/><w:jc w:val="center"/></w:pPr>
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


def export_docx(doc: Dict[str, Any]) -> None:
    """
    Genuine OOXML Two-Column Nature Journal DOCX:
      - Masthead/Abstract in 1-col continuous section
      - Body prose & equations in 2-col continuous sections (4923 dxa/col)
      - Full-width Figures & Wide Three-Line Tables in 1-col continuous spanning sections
      - Final References + Endnote in 2-col terminal section
    """
    m = doc["meta"]
    body: List[str] = []
    media: List[Tuple[str, str, Path]] = []
    next_rid = 3
    docpr_id = 1

    # --- SECTION 1 (1-column full-width Masthead + Abstracts) ---
    cat_runs = (
        make_runs(m["category"], font_zh="黑体", font_en="Arial", size_hp=15, color="3C5488", base_bold=True)
        + make_runs(f"　　　中图分类号：{m['clc']}　|　文献标志码：{m['doc_code']}",
                    font_zh="宋体", font_en="Times New Roman", size_hp=15, color="555555")
    )
    body.append(make_para(cat_runs, align="left", after_twips=110, line_twips=230, top_border="1A1A1A", bottom_border="D4D4D8"))
    body.append(make_para(make_runs(m["title_zh"], font_zh="黑体", font_en="Arial", size_hp=30, color="000000", base_bold=True),
                          align="left", after_twips=80, line_twips=400, keep_next=True))
    body.append(make_para(
        make_runs(f"{m['author_zh']}¹", font_zh="黑体", font_en="Arial", size_hp=20, color="1A1A1A", base_bold=True)
        + make_runs(f"（1. {m['affil_zh']}）", font_zh="宋体", font_en="Times New Roman", size_hp=16, color="555555"),
        align="left", after_twips=110, line_twips=240
    ))
    body.append(make_para(
        make_runs("摘　要：", font_zh="黑体", font_en="Arial", size_hp=16, color="3C5488", base_bold=True)
        + make_runs(m["abstract_zh"], font_zh="宋体", font_en="Times New Roman", size_hp=16, color="222222"),
        align="both", after_twips=50, line_twips=245, left_border="3C5488", shading="F8FAFC", left_indent=140
    ))
    body.append(make_para(
        make_runs(f"**关键词：**{m['keywords_zh']}", font_zh="宋体", font_en="Times New Roman", size_hp=16, color="333333"),
        align="both", after_twips=100, line_twips=235, left_border="3C5488", shading="F8FAFC", left_indent=140
    ))
    body.append(make_para(make_runs(m["title_en"], font_zh="Arial", font_en="Arial", size_hp=19, color="111111", base_bold=True),
                          align="left", after_twips=35, line_twips=250, top_border="D4D4D8"))
    body.append(make_para(make_runs(f"{m['author_en']}¹ ({m['affil_en']})", font_zh="Times New Roman", font_en="Times New Roman", size_hp=16, color="555555"),
                          align="left", after_twips=45, line_twips=225))
    body.append(make_para(make_runs(f"**Abstract:** {m['abstract_en']}", font_zh="Times New Roman", font_en="Times New Roman", size_hp=15, color="262626"),
                          align="both", after_twips=35, line_twips=220))
    body.append(make_para(make_runs(f"**Key words:** {m['keywords_en']}", font_zh="Times New Roman", font_en="Times New Roman", size_hp=15, color="262626"),
                          align="both", after_twips=60, line_twips=220, bottom_border="D4D4D8"))
    # Terminate 1-col masthead section -> begin 2-col body!
    body.append(make_para(make_runs(m["author_bio"], font_zh="宋体", font_en="Times New Roman", size_hp=15, color="666666"),
                          align="left", after_twips=100, line_twips=220, bottom_border="1A1A1A", sect_break_cols=1))

    # --- FLOW SECTIONS: automatically switch 2-col <-> 1-col around wide figures/tables ---
    in_two_col = True

    def close_two_col():
        nonlocal in_two_col
        if in_two_col:
            # Attach continuous 2-col section end marker on a tiny zero-height break para
            body.append(make_para("", align="left", before_twips=0, after_twips=0, line_twips=20, sect_break_cols=2))
            in_two_col = False

    def close_one_col():
        nonlocal in_two_col
        if not in_two_col:
            body.append(make_para("", align="left", before_twips=0, after_twips=0, line_twips=20, sect_break_cols=1))
            in_two_col = True

    for blk in doc["sections"]:
        t = blk["type"]
        if t in ("figure", "table"):
            close_two_col()
            if t == "figure":
                rid = f"rId{next_rid}"
                next_rid += 1
                src_png = PAPER_DIR / blk["path"]
                mname = f"image_{docpr_id}.png"
                media.append((rid, mname, src_png))
                body.append(make_full_image(rid, docpr_id, blk["id"], src_png, width_cm=17.2))
                docpr_id += 1
                cap_runs = (
                    make_runs(f"{blk['id']} | {blk['lead']} ", font_zh="黑体", font_en="Arial", size_hp=15, color="000000", base_bold=True)
                    + make_runs(blk["caption"], font_zh="宋体", font_en="Times New Roman", size_hp=15, color="333333")
                )
                body.append(make_para(cap_runs, align="both", before_twips=20, after_twips=90, line_twips=225, keep_lines=True))
            else:
                cap_runs = make_runs(f"**{blk['id']}**　{blk['title']}", font_zh="黑体", font_en="Arial", size_hp=16, color="111111")
                body.append(make_para(cap_runs, align="left", before_twips=80, after_twips=40, line_twips=230, keep_next=True))
                body.append(make_full_three_line_table(blk["headers"], blk["rows"], blk["id"]))
                if blk.get("note"):
                    body.append(make_para(make_runs(blk["note"], font_zh="宋体", font_en="Times New Roman", size_hp=14, color="555555"),
                                          align="both", before_twips=35, after_twips=90, line_twips=210))
        else:
            close_one_col()
            if t == "h1":
                body.append(make_para(make_runs(blk["text"], font_zh="黑体", font_en="Arial", size_hp=20, color="000000", base_bold=True),
                                      align="left", before_twips=140, after_twips=60, line_twips=270, keep_next=True, bottom_border="3C5488"))
            elif t == "h2":
                body.append(make_para(make_runs(blk["text"], font_zh="黑体", font_en="Arial", size_hp=18, color="1F2937", base_bold=True),
                                      align="left", before_twips=100, after_twips=45, line_twips=255, keep_next=True))
            elif t == "p":
                body.append(make_para(make_runs(blk["text"], font_zh="宋体", font_en="Times New Roman", size_hp=18, color="1A1A1A"),
                                      align="both", indent_chars=2, after_twips=65, line_twips=270))
            elif t == "eq":
                body.append(make_col_equation(blk["plain"], blk["num"]))

    # Ensure References sit cleanly in 2-col terminal section
    close_one_col()
    body.append(make_para(make_runs("参考文献（References）", font_zh="黑体", font_en="Arial", size_hp=20, color="000000", base_bold=True),
                          align="left", before_twips=140, after_twips=65, line_twips=270, keep_next=True, bottom_border="3C5488"))
    for ref in doc["refs"]:
        body.append(make_para(make_runs(ref, font_zh="宋体", font_en="Times New Roman", size_hp=15, color="262626"),
                              align="both", after_twips=35, line_twips=215, left_indent=320, hanging=320))
    body.append(make_para(
        make_runs("**数据与方法可复现性说明**　本文实测统计与多维实验均基于中煤六安电厂铁路专用线电厂站 II 场（K6+048～K6+865）过程实测与 SX24-03-05 设计基准完成，所给解析公式完整公开，支持独立复现。",
                  font_zh="宋体", font_en="Times New Roman", size_hp=14, color="333333"),
        align="both", before_twips=100, after_twips=40, line_twips=215, top_border="3C5488", shading="F8FAFC", left_indent=80
    ))
    body.append(make_para(
        make_runs("**利益冲突声明**　作者声明不存在任何潜在利益冲突。",
                  font_zh="宋体", font_en="Times New Roman", size_hp=14, color="333333"),
        align="both", after_twips=40, line_twips=215, bottom_border="D4D4D8", shading="F8FAFC", left_indent=80
    ))

    # Terminal 2-column sectPr
    final_sect_pr = """
    <w:sectPr>
      <w:footerReference w:type="default" r:id="rId2" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/>
      <w:type w:val="continuous"/>
      <w:pgSz w:w="11906" w:h="16838"/>
      <w:pgMar w:top="900" w:right="850" w:bottom="900" w:left="850" w:header="500" w:footer="500" w:gutter="0"/>
      <w:cols w:num="2" w:space="360"/>
    </w:sectPr>
    """

    document_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
            xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <w:body>
    {''.join(body)}
    {final_sect_pr}
  </w:body>
</w:document>
"""

    styles_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:docDefaults>
    <w:rPrDefault>
      <w:rPr>
        <w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体" w:hAnsi="Times New Roman" w:cs="Times New Roman"/>
        <w:sz w:val="18"/><w:szCs w:val="18"/>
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
    <w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/><w:sz w:val="16"/><w:color w:val="555555"/></w:rPr><w:t xml:space="preserve">— </w:t></w:r>
    <w:r><w:fldChar w:fldCharType="begin"/></w:r>
    <w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>
    <w:r><w:fldChar w:fldCharType="separate"/></w:r>
    <w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/><w:sz w:val="16"/><w:color w:val="555555"/></w:rPr><w:t>1</w:t></w:r>
    <w:r><w:fldChar w:fldCharType="end"/></w:r>
    <w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/><w:sz w:val="16"/><w:color w:val="555555"/></w:rPr><w:t xml:space="preserve"> —</w:t></w:r>
  </w:p>
</w:ftr>
"""

    rels = [
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>',
    ]
    for rid, mname, _ in media:
        rels.append(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{mname}"/>')

    doc_rels_xml = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{"".join(rels)}</Relationships>'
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

    with zipfile.ZipFile(DOCX_PATH, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", ct_xml)
        zf.writestr("_rels/.rels", root_rels_xml)
        zf.writestr("word/document.xml", document_xml)
        zf.writestr("word/styles.xml", styles_xml)
        zf.writestr("word/footer1.xml", footer_xml)
        zf.writestr("word/_rels/document.xml.rels", doc_rels_xml)
        for _, mname, src in media:
            zf.write(src, f"word/media/{mname}")

    print(f"Wrote 6000-word 2-col Nature DOCX: {DOCX_PATH} ({DOCX_PATH.stat().st_size // 1024} KB)")


def main() -> None:
    doc = build_condensed_doc()
    export_markdown(doc)
    export_html_and_pdf(doc)
    export_docx(doc)

    # Remove intermediate scratch HTML so docs/paper stays spotless
    if HTML_PATH.exists():
        HTML_PATH.unlink()

    md = MD_PATH.read_text(encoding="utf-8")
    zh_total = len(re.findall(r"[\u4e00-\u9fff]", md))
    body_part = md.split("## 1  引言", 1)[1].split("## 参考文献", 1)[0]
    zh_body = len(re.findall(r"[\u4e00-\u9fff]", body_part))
    print(f"Chinese chars — Total (all sections/tables/refs): {zh_total} | Body (Sec 1-5 incl. tables/captions): {zh_body}")


if __name__ == "__main__":
    main()
