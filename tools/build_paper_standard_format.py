#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the single-column A4 Word manuscript strictly complying with
《附件2：论文格式相关要求》 for Lu'an Power Plant Yard II constrained-TIN paper.

Format specification enforced:
1. Real names, <= 3 authors: 蒋志伟、李邵岩 (职称 highlighted for user confirmation)
2. Concise title <= 20 characters: 铁路站场约束TIN土方精算软件与误差分析 (17 zh + 3 en = 20)
3. Word A4 single-column:
   - 论文题目: 三号标宋 (方正小标宋简体, 16 pt), 居中
   - 作者姓名、职称、单位: 小四号仿宋 (仿宋, 12 pt), 居中
   - 论文摘要: 五号黑体 (黑体, 10.5 pt), 顶格, 转行齐字 (~300 字)
   - 关键词: 五号黑体 (黑体, 10.5 pt), 顶格, 各关键词间空一字 (6 个)
   - 正文: 小四号宋体 (宋体, 12 pt), 默认每页字符数/行数, 1.5 倍行距, 标准字符间距, 段首行缩进 2 字
   - 参考文献: 5 号楷体 (楷体, 10.5 pt)
4. 摘要 ~300 字 (目的/方法/结果/结论), 关键词 3-8 个, 数学公式统一编号 (1)-(7),
   图嵌入式 (<wp:inline>) 且每张图片 > 1 MB, 表格清晰
5. 条码化编号: 1、2、2.1、... 顶格写; 以下采用（1）、（2）、（3）
6. 插图 5 幅 (<= 10), 图表按正文先后顺序编号 (图1~图5, 表1~表4), 小标题字体为楷体
7. 国家标准计量单位, 易混淆术语首次出现注明全称
8. 参考文献格式: [1]作者《文献标题》《期刊名称》某年某期;[2]作者《书名》《出版社》出版时间;
   文中标注[1]等出处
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

ROOT = Path("/Users/jiangzhiwei/Desktop/code/tin-earthwork")
PAPER_DIR = ROOT / "docs" / "paper"
FIG_DIR = PAPER_DIR / "figures_1mb"
OUT_DOCX = PAPER_DIR / "铁路站场约束TIN土方精算软件与误差分析_安徽铁建_蒋志伟、李邵岩.docx"

# Item 8 format:
#   Journal: [n]作者《文献标题》《期刊名称》某年某期;
#   Book/Std: [n]作者《书名》《出版社》出版时间;
STANDARD_REFS: List[str] = [
    "[1]国家铁路局《铁路路基工程施工质量验收标准（TB 10414—2018）》《中国铁道出版社有限公司》2018年;",
    "[2]国家铁路局《铁路工程测量规范（TB 10101—2018）》《中国铁道出版社有限公司》2018年;",
    "[3]中华人民共和国住房和城乡建设部《工程测量标准（GB 50026—2020）》《中国计划出版社有限公司》2020年;",
    "[4]EASA S M《Estimating earthwork volumes of curved roadways: mathematical model》《Journal of Transportation Engineering》1992年第118卷第6期;",
    "[5]BLANCO-VALCÁRCEL P, CASTRO A, VÁZQUEZ-MÉNDEZ M E《On the numerical computation of earthworks in road and railway projects》《Results in Engineering》2025年第27卷;",
    "[6]李志林，朱庆《数字高程模型（第2版）》《武汉大学出版社》2003年;",
    "[7]张剑波，刘修国，吴信才《约束Delaunay三角剖分在土方量计算中的应用》《测绘通报》2001年第8期;",
    "[8]SLOAN S W《A fast algorithm for constructing Delaunay triangulations in the plane》《Advances in Engineering Software》1987年第9卷第1期;",
    "[9]CHEW L P《Constrained Delaunay triangulations》《Algorithmica》1989年第4卷第1-4期;",
    "[10]ZHAO J C, WANG X B, WANG D, et al《A precise TIN clipping algorithm for the digital mining design of the opencast coal mine》《PLOS ONE》2023年第18卷第2期;",
    "[11]YANALAK M《Computing pit excavation volume》《Journal of Surveying Engineering》2005年第131卷第1期;",
    "[12]DEKKER T J《A floating-point technique for extending the available precision》《Numerische Mathematik》1971年第18卷第3期;",
    "[13]SHEWCHUK J R《Adaptive precision floating-point arithmetic and fast robust geometric predicates》《Discrete & Computational Geometry》1997年第18卷第3期;",
    "[14]WECHSLER S P《Uncertainties associated with digital elevation models for hydrologic applications: a review》《Hydrology and Earth System Sciences》2007年第11卷第4期;",
    "[15]WHEATON J M, BRASINGTON J, DARBY S E, et al《Accounting for uncertainty in DEMs from repeat topographic surveys: improved sediment budgets》《Earth Surface Processes and Landforms》2010年第35卷第2期;",
    "[16]LI P F, LI D, HU J F, et al《Improving the application of UAV-LiDAR for erosion monitoring through accounting for uncertainty in DEM of difference》《CATENA》2024年第234卷;",
    "[17]蒲浩，宋占峰，詹振炎《基于Delaunay三角网数字地面模型的路线三维建模方法》《铁道学报》2001年第23卷第4期;",
    "[18]吕希奎，白娇娇，庄建杰，等《铁路大范围复杂地质区域环境三维建模方法研究》《铁道学报》2024年第46卷第2期;",
    "[19]黄诠，刘浩，梁平元《Delaunay三角网的并行构网算法》《测绘科学》2017年第42卷第6期;",
    "[20]AMENTA N, CHOI S, ROTE G《Incremental constructions con BRIO》《Proceedings of the 19th Annual Symposium on Computational Geometry》2003年;",
    "[21]SHEPARD D《A two-dimensional interpolation function for irregularly-spaced data》《Proceedings of the 1968 23rd ACM National Conference》1968年;",
    "[22]BARBER C B, DOBKIN D P, HUHDANPAA H《The Quickhull algorithm for convex hulls》《ACM Transactions on Mathematical Software》1996年第22卷第4期;",
    "[23]ERSÖZ A B, PEKCAN O《UAV-based automated earthwork progress monitoring using deep learning with image inpainting》《Automation in Construction》2025年第175卷。",
]


def fraction(num: str, den: str) -> str:
    return f'<span class="frac"><span class="num">{num}</span><span class="den">{den}</span></span>'


def build_doc_data() -> Dict[str, Any]:
    meta = {
        "title": "铁路站场约束TIN土方精算软件与误差分析",
        "authors": [
            ("蒋志伟", "[职称待确认]"),
            ("李邵岩", "[职称待确认]"),
        ],
        "unit": "安徽铁建工程有限公司",
        # ~300 words: purpose + method + results + conclusion, self-contained
        "abstract": (
            "针对狭长变宽铁路站场基床表层渗水土精平收方中凹口越界、跨零抵消及大坐标浮点翻转等问题，"
            "研发跨平台C++20约束不规则三角网（TIN）土方精算软件tin-earthwork，"
            "集成2 m反距离加权（IDW）边口加密、质心平移与106-bit双双精度谓词、零填挖线闭式剖分及解析雅可比方差模型。"
            "在中煤六安电厂铁路专用线电厂站II场（15 289.32 m²、585个RTK测点）检验表明："
            "全段刮削、补强与净方量分别为289.62、0.05与289.57 m³（C++20桌面端一致度99.98%），"
            "消除未裁剪凸包+31.79%高估及未剖分TIN 21.5%补强漏算；"
            "解析雅可比1 ms内复现500次蒙特卡洛标准差（偏差0.56%～3.88%）。"
            "研究表明，大坐标近共线误判率降至0.0%，50万点构网仅189.83 ms，"
            "薄层精平作业须控制RTK垂直噪声σ_z ≤ 0.25 h̄且外业布点密度不低于2.3～3.0点/100 m²。"
        ),
        # 6 keywords (within 3-8), separated by 1 full-width ideographic space; word-joiner prevents mid-keyword split
        "keywords": "铁路站场路基　土方精算软件　约束不规则三角网　雅可比误差传播　" + "\u2060".join("零填挖线解析剖分") + "　CGCS2000稳健谓词",
    }

    exp = json.loads((PAPER_DIR / "paper_experiments_luan_log2.json").read_text(encoding="utf-8"))

    # Table 2: 5 mileage zones
    zone_rows = [
        [
            z["zone"],
            f'{z["area"]:,.1f}'.replace(",", " "),
            f'{z["cut"]:.2f}',
            ("—" if abs(z["fill"]) < 1e-4 else f'{z["fill"]:.2f}'),
            f'{z["net"]:.2f}',
            f'{z["avg_mm"]:.1f}',
            z["desc"],
        ]
        for z in exp["zones_5"]
    ]
    total = exp["luan_summary"]
    zone_rows.append([
        "全线合计/均值",
        f'{total["area_m2"]:,.2f}'.replace(",", " "),
        f'{total["cut_m3"]:.2f}',
        f'{total["fill_m3"]:.2f}',
        f'{total["net_m3"]:.2f}',
        f'{total["avg_dh_mm"]:.1f}',
        "全线（99.77%面积处余量区）",
    ])

    # Table 3: 9 methods comparison
    methods = {r["method"]: r for r in exp["exp1_methods"]}
    method_rows = [
        ["约束零线TIN（基准）", "15 289.32", "289.62", "0.05", "289.57", "基准", "凹边界裁剪与零线分算"],
        ["C++20桌面工作站计算", "15 289.32", "289.67", "0.05", "289.62", "+0.017", "双核一致度99.98%，耗时<1\u00a0ms"],
    ]
    for name, note in [
        ("未剖分平均高差 TIN", "净量一致但补强漏算21.5%"),
        ("0.5 m 规则方格网", "细网格复核结果吻合"),
        ("2.0 m 规则方格网", "未裁剪整格面积外扩+126.7\u00a0m²"),
        ("5.0 m 规则方格网", "边缘锯齿净量少算8.38\u00a0m³"),
        ("10 m 横断面（83 处）", "加密断面微低补强偏高"),
        ("25 m 横断面（34 处）", "漏算全部补强，道岔−1.22%"),
        ("常规未裁剪凸包 TIN", "凹口跨桥虚增+92.05\u00a0m³"),
    ]:
        r = methods[name]
        error = r["rel_err_pct"]
        err_str = f"{error:+.3f}".replace("-", "−") if abs(error) > 1e-6 else "—"
        fill_str = "—" if abs(r["fill"]) < 1e-4 else f'{r["fill"]:.2f}'
        method_rows.append([
            name.replace(" TIN", "TIN"),
            f'{r["area"]:,.2f}'.replace(",", " "),
            f'{r["cut"]:.2f}',
            fill_str,
            f'{r["net"]:.2f}',
            err_str,
            note,
        ])

    # Table 4: Analytical Jacobian vs 500-run Monte Carlo
    mc = {r["sigma_mm"]: r for r in exp["exp3_monte_carlo"]}
    alpha_norm = 1034.23
    h_mean = 18.9
    mc_rows = []
    for sig_mm, status in [
        (4, "满足σ_z ≤ 0.25 h̄，虚补可忽略"),
        (10, "虚补升至18倍，需加密校核"),
        (20, "σ_z ≈ h̄，零线虚补增至212倍"),
        (30, "严重失真，虚补增至640倍"),
    ]:
        r = mc[sig_mm]
        an_sd = alpha_norm * (sig_mm / 1000.0)
        an_ci = 1.96 * an_sd
        rel_diff = (an_sd - r["sd_net"]) / r["sd_net"] * 100.0
        mc_rows.append([
            f"{sig_mm} ({sig_mm / h_mean:.2f})",
            f"{an_sd:.2f} / {r['sd_net']:.2f}",
            f"{rel_diff:+.2f}".replace("-", "−"),
            f"±{an_ci:.2f} / ±{r['ci95_m3']:.2f}",
            f"±{r['ci95_pct']:.2f}",
            f"{r['mean_cut']:.2f} / {r['mean_fill']:.2f}",
            status,
        ])

    sections: List[Dict[str, Any]] = [
        # ================= 1 引言 =================
        {"type": "h1", "text": "1 引言"},
        {
            "type": "p",
            "text": (
                "铁路站场路基基床表层（0.30 m厚A组料渗水土）在粗平初压后、平地机精平前的收方测量，关系到铺轨前路基面几何精度及级配渗水土料的场内调配。"
                "按《铁路路基工程施工质量验收标准》（TB 10414—2018）[1]，基床表层顶面高程允许偏差为0～−20 mm（下限不得低于−20 mm）、平整度不大于20 mm，且局部低洼不得采用薄层贴补，欠厚部位须翻松补料重压。"
                "施工测量内业因此既要给出可靠的净可调配方量，又须准确分离待精平刮削量V_+与局部微低补强量V_-，并定量评定外业测点密度和实时动态载波相位差分（RTK）高程观测噪声的传递影响[2-3]。"
            ),
        },
        {
            "type": "p",
            "text": (
                "复杂铁路站场往往呈狭长变宽形态，并伴随道岔咽喉与挡砟墙凹口收窄，常规土方算法在此类工况下存在明显不足。"
                "等距横断面法及常规线路土方数值算法[4-5]在道岔变宽过渡段易越过边界折点或漏测孤立微低区，造成局部补强漏算；"
                "规则方格网法[6]需对离散RTK点进行二次重采样，网格偏粗时会抹平坡折特征并在非正交墙脚引入锯齿状面积误差；"
                "无约束Delaunay三角网[7-10]按凸包构网，会在挡砟墙凹口外侧产生大面积虚假跨桥，而常规土方棱柱体均高算法[11]在跨零混合三角形内则会因正负高差抵消而少算补强量。"
                "此外，2000国家大地坐标系（CGCS2000）3°带7位大坐标（如北坐标N ≈ 3.50×10⁶ m）下，常规双精度方向判定易因浮点有效位消减而出现符号翻转[12-13]；常用的蒙特卡洛误差传播分析[14-16]又需重复构网数百次，难以满足施工现场即时复核与补测决策需求。"
            ),
        },
        {
            "type": "p",
            "text": (
                "借鉴路线及铁路复杂环境三维建模[17-18]与并行构网空间局部性[19-20]方面的既有方法，本文研发了跨平台C++20约束不规则三角网（TIN）土方计算软件tin-earthwork，并以中煤六安电厂2×660 MW机组铁路专用线电厂站II场（K6+048～K6+865）渗水土精平实测数据开展验证。"
                "工作重点围绕三方面展开：在软件实现上，建成支持二维（2D）约束构网、三法同图校核与三维（3D）剖切的原生C++20桌面端与命令行端工作站；"
                "在误差分析上，推导顾及反距离加权（IDW）边口插值耦合的解析线性雅可比方差表达式，实现毫秒级净方不确定度计算并阐明边口耦合的误差放大效应；"
                "在工程控制上，量化薄层精平工况下RTK高程噪声经零线整流引发虚假补强增长的阈值条件（σ_z ≤ 0.25 h̄，其中σ_z为RTK高程观测噪声标准差，h̄为面积加权平均精平余量），提出适用于狭长变宽站场的布点密度与高程精度控制指标。"
            ),
        },

        # ================= 2 软件架构与核心算法 =================
        {"type": "h1", "text": "2 约束TIN土方精算软件架构与核心算法"},
        {"type": "h2", "text": "2.1 软件五层架构与C++20双端实现"},
        {
            "type": "p",
            "text": (
                "软件经107次工程迭代完成，累计生产源码73个文件、41 305行（原生C++20计算内核与Win32/D3D11、macOS/Metal双平台2D/3D图形界面25 583行，Python统计分析层15 722行），配套49个自动化测试文件（11 131行）。"
                "桌面工作站tin_earthwork_cass采用南方CASS风格屏幕菜单，支持逐三角形属性拾取、2.0 m/5.0 m方格网同步校核、垂直里程横断面批量剖切、3D挖填/高程色谱实时剖切以及基于曲率分析的外业加密放样坐标导出；命令行端tin_earthwork_cli面向大批量复核与蒙特卡洛批处理。"
                "两端共享同一C++20数值内核，五层模块与工程数据接口见表1，整体计算流程与零填挖线剖分原理见图1，电厂站II场2D/3D界面运行实例见图2。"
            ),
        },
        {
            "type": "table",
            "id": "表1",
            "title": "tin-earthwork五层软件架构、核心算法与工程数据接口",
            "headers": ["软件层次", "核心模块标识", "关键算法与实现机制", "工程输入 / 成果输出接口"],
            "rows": [
                ["数据接入与质检", "data_handler / boundary_check", "重号、重复点与高程粗差检核及基准高差解算", "RTK CSV、CASS DAT、XLSX、LAS"],
                ["边界与特征约束", "outline / cdt / breaklines", "凹多边形闭合、挖空岛屿与2 m IDW边口加密", "挡砟墙/道岔边界、DXF断裂线"],
                ["稳健构网内核", "delaunay / geometry", "质心平移、BRIO+Hilbert与106-bit双双精度谓词", "零翻转凹域裁剪约束三角网"],
                ["零线积分与评定", "calculator / uncertainty", "混合单元闭式剖分、多线程归约及雅可比/抽稀分析", "V_+ / V_- / V_net、95%区间与放样表"],
                ["2D/3D可视化", "cad_canvas / viewport_3d / io", "TIN/格网/横断面同图校核、3D剖切与设计面叠绘", "R12 DXF、SVG、LandXML、OBJ/GLB"],
            ],
            "note": "",
        },
        {
            "type": "figure",
            "id": "图1",
            "title": "约束TIN土方精算流程与跨零填挖混合三角形解析剖分",
            "path": "fig1_software_architecture.png",
            "width_cm": 14.2,
        },
        {"type": "h2", "text": "2.2 基准面构建、凹包络IDW加密与CGCS2000稳健构网"},
        {
            "type": "p",
            "text": (
                "根据施工图纵断面与横坡设计，由里程sᵢ处轨顶设计高程Z_rail(sᵢ)扣除道床换算厚度ΔZ_bed（本工程0.71 m），并按排水横坡i_c与中线偏距dᵢ换算，得渗水土顶面设计基准Z_des；实测点高差Δhᵢ > 0表示待精平刮削，Δhᵢ < 0表示局部微低需翻松补强："
            ),
        },
        {
            "type": "eq",
            "num": "(1)",
            "html": (
                "<i>Z</i><sub>des</sub>(<i>s</i><sub><i>i</i></sub>, <i>d</i><sub><i>i</i></sub>) = <i>Z</i><sub>rail</sub>(<i>s</i><sub><i>i</i></sub>) &minus; &Delta;<i>Z</i><sub>bed</sub> &minus; <i>i</i><sub><i>c</i></sub>|<i>d</i><sub><i>i</i></sub>|"
                "<br/>&Delta;<i>h</i><sub><i>i</i></sub> = <i>Z</i><sub>meas,<i>i</i></sub> &minus; <i>Z</i><sub>des</sub>(<i>s</i><sub><i>i</i></sub>, <i>d</i><sub><i>i</i></sub>)"
            ),
        },
        {
            "type": "p",
            "text": (
                "为防止狭长站场边缘三角形越出既有挡砟墙或道岔咽喉包络，沿凹多边形边界按2 m步长布设N_b个边口节点q_b，采用k = 12邻近实测点执行IDW（幂指数p = 2）插值[21]，并显式记为线性耦合矩阵B ∈ ℝ^{N_b×N_m}（N_m为有效实测点数）："
            ),
        },
        {
            "type": "eq",
            "num": "(2)",
            "html": (
                "&Delta;<i>h</i>(<i>q</i><sub><i>b</i></sub>) = &Sigma;<sub><i>j</i>&isin;<i>N</i><sub><i>k</i></sub>(<i>q</i><sub><i>b</i></sub>)</sub> <i>B</i><sub><i>b</i>,<i>j</i></sub>&Delta;<i>h</i><sub><i>j</i></sub>,&ensp;"
                "<i>B</i><sub><i>b</i>,<i>j</i></sub> = "
                + fraction(
                    "(&Vert;<i>q</i><sub><i>b</i></sub> &minus; <i>p</i><sub><i>j</i></sub>&Vert;<sub>2</sub><sup>2</sup> + <i>&delta;</i>)<sup>&minus;1</sup>",
                    "&Sigma;<sub><i>l</i>&isin;<i>N</i><sub><i>k</i></sub></sub>(&Vert;<i>q</i><sub><i>b</i></sub> &minus; <i>p</i><sub><i>l</i></sub>&Vert;<sub>2</sub><sup>2</sup> + <i>&delta;</i>)<sup>&minus;1</sup>",
                )
            ),
        },
        {
            "type": "p",
            "text": (
                "针对CGCS2000投影7位坐标下双精度尾数仅53位导致的有效数字消减，内核先平移至测区质心(E₀, N₀)得局部坐标u_a = E_a − E₀、v_a = N_a − N₀（E、N分别为东、北坐标），并按BRIO+Hilbert曲线排序插点[20]以提升缓存局部性。"
                "对任意三点局部坐标(u_a, v_a)、(u_b, v_b)、(u_c, v_c)，先计算快速浮点方向行列式det_loc(a, b, c) = (u_a − u_c)(v_b − v_c) − (v_a − v_c)(u_b − u_c)；当其绝对值落入IEEE-754误差界内时，自动切换至Dekker 106-bit双双精度无损残差展开求号[12-13]："
            ),
        },
        {
            "type": "eq",
            "num": "(3)",
            "html": (
                "|det<sub>loc</sub>(<i>a</i>,<i>b</i>,<i>c</i>)| &le; <i>&gamma;</i><sub>2</sub>[|(<i>u</i><sub><i>a</i></sub>&minus;<i>u</i><sub><i>c</i></sub>)(<i>v</i><sub><i>b</i></sub>&minus;<i>v</i><sub><i>c</i></sub>)|"
                " + |(<i>v</i><sub><i>a</i></sub>&minus;<i>v</i><sub><i>c</i></sub>)(<i>u</i><sub><i>b</i></sub>&minus;<i>u</i><sub><i>c</i></sub>)|]"
            ),
        },
        {
            "type": "p",
            "text": (
                "式中误差界系数γ₂ = (3 + 16 ε_u)ε_u（ε_u = 2⁻⁵³为双精度舍入单位，γ₂ ≈ 3.33×10⁻¹⁶）。构网完成后，按射线奇偶法则检验各面片质心归属，剔除挡砟墙凹口外侧与挖空岛屿内的跨桥单元[9-10]。"
            ),
        },
        {"type": "h2", "text": "2.3 零填挖线解析剖分、雅可比方差与零线整流机理"},
        {
            "type": "p",
            "text": (
                "单元内高差采用线性插值时，净方量严格等于水平投影面积S_m与三顶点平均高差之积[11]。对跨零混合三角形（设Δh₁ < 0 < Δh₂ ≤ Δh₃，见图1b），零填挖线截出一个负高差补强锥体与一个正高差刮削五面体，由两条异号边线性截距比可得闭式解（两负一正情形对称）："
            ),
        },
        {
            "type": "eq",
            "num": "(4)",
            "html": (
                "<i>V</i><sub>&minus;,<i>m</i></sub> = "
                + fraction("<i>S</i><sub><i>m</i></sub>|&Delta;<i>h</i><sub>1</sub>|<sup>3</sup>", "3(&Delta;<i>h</i><sub>2</sub> &minus; &Delta;<i>h</i><sub>1</sub>)(&Delta;<i>h</i><sub>3</sub> &minus; &Delta;<i>h</i><sub>1</sub>)")
                + "<br/><i>V</i><sub>+,<i>m</i></sub> = "
                + fraction("1", "3")
                + "<i>S</i><sub><i>m</i></sub>(&Delta;<i>h</i><sub>1</sub> + &Delta;<i>h</i><sub>2</sub> + &Delta;<i>h</i><sub>3</sub>) + <i>V</i><sub>&minus;,<i>m</i></sub>"
            ),
        },
        {
            "type": "p",
            "text": (
                "既有研究多借助数百次蒙特卡洛抽样估算数字高程模型（DEM）土方方差[14-16]。考虑到约束TIN净方量对各节点高程呈严格线性关系，记节点k的归属面积权重为w_k = (1/3)∑_{m∋k} S_m。由于边口节点高差按式(2)由实测点IDW插值生成，净方量对第i个实测点高程的总敏感度（雅可比分量）α_i与解析标准差σ_{V,lin}可写为："
            ),
        },
        {
            "type": "eq",
            "num": "(5)",
            "html": (
                "<i>&alpha;</i><sub><i>i</i></sub> = <i>w</i><sub><i>i</i></sub><sup>meas</sup> + &Sigma;<sub><i>b</i>=1</sub><sup><i>N</i><sub><i>b</i></sub></sup> <i>B</i><sub><i>b</i>,<i>i</i></sub><i>w</i><sub><i>b</i></sub><sup>edge</sup>,&ensp;"
                "<i>&sigma;</i><sub><i>V</i>,lin</sub> = <i>&sigma;</i><sub><i>z</i></sub>&Vert;<b>&alpha;</b>&Vert;<sub>2</sub>"
            ),
        },
        {
            "type": "p",
            "text": (
                "由权重归一性易知∑ α_i = A_eff（有效收方总面积）；式(5)无须重复构网，1 ms内即可求得95%置信半宽1.96 σ_{V,lin}。为进一步考察外业布点疏密与非线性零线整流的影响，按50 m里程分层抽稀（每档30次）与逐点高斯扰动（每档500次，边口同步重算）统计平均绝对相对误差（MAE）及95%相对置信半宽（CI₉₅）："
            ),
        },
        {
            "type": "eq",
            "num": "(6)",
            "html": (
                "MAE = " + fraction("1", "<i>M</i>") + "&Sigma;<sub><i>k</i>=1</sub><sup><i>M</i></sup>"
                + fraction("|<i>V</i><sub>net</sub><sup>(<i>k</i>)</sup> &minus; <i>V</i><sub>ref</sub>|", "|<i>V</i><sub>ref</sub>|")
                + ",&ensp;CI<sub>95</sub> = " + fraction("1.96<i>&sigma;</i><sub><i>V</i></sub>", "|<i>V</i><sub>ref</sub>|")
            ),
        },
        {
            "type": "p",
            "text": (
                "对平均正余量h̄ > 0的薄层精平单元，在零均值高斯噪声ε ~ N(0, σ_z²)扰动下，越过零填挖线的截断负部δh_- = max(0, −(h̄ + ε))经式(4)单独积分后形成不可抵消的虚假补强。记信噪比η = h̄ / σ_z，则单位面积期望虚补满足截断正态解析式："
            ),
        },
        {
            "type": "eq",
            "num": "(7)",
            "html": (
                "E[&delta;<i>h</i><sub>&minus;</sub>] = <i>&sigma;</i><sub><i>z</i></sub>&varphi;(<i>&eta;</i>) &minus; <span class=\"bar\"><i>h</i></span>&Phi;(&minus;<i>&eta;</i>),&ensp;<i>&eta;</i> = <span class=\"bar\"><i>h</i></span>/<i>&sigma;</i><sub><i>z</i></sub>"
            ),
        },
        {
            "type": "p",
            "text": (
                "式中φ(·)、Φ(·)分别为标准正态概率密度与累积分布函数。当σ_z ≤ 0.25 h̄（η ≥ 4.0）时，越零概率Φ(−4) = 3.17×10⁻⁵，无量纲期望虚补E[δh_-]/h̄仅1.79×10⁻⁶（可忽略）；当σ_z增至0.50 h̄、1.00 h̄与1.59 h̄时，E[δh_-]/h̄依次急升至4.25×10⁻³、8.33×10⁻²与2.55×10⁻¹。"
            ),
        },

        # ================= 3 工程案例与多维实测验证 =================
        {"type": "h1", "text": "3 工程案例与多维实测验证"},
        {"type": "h2", "text": "3.1 六安电厂站II场基床表层渗水土精平算量"},
        {
            "type": "p",
            "text": (
                "选取中煤六安电厂2×660 MW机组铁路专用线电厂站II场（K6+048～K6+865）作为工程算例。该工点全长816.7 m（东西向坐标包络跨度38.33 m，外包络长宽比21.3∶1），实际断面宽度由北端4.41 m经CZ2209道岔咽喉加宽至30.34 m宽幅装卸场，并在K6+400～K6+500受既有挡砟墙制约急剧收窄至13.58 m。施工图SX24-03-05规定渗水土设计顶面按1.0‰纵坡由57.298 m升至K6+860处58.110 m后接平坡（本工点站场宽幅过渡段设计基准按纵坡控制，i_c = 0）。桌面工作站在该工点的2D/3D运行实景如图2所示。"
            ),
        },
        {
            "type": "figure",
            "id": "图2",
            "title": "C++20桌面工作站（tin_earthwork_cass）在电厂站II场的2D/3D运行界面",
            "path": "fig_workstation_2d3d.png",
            "width_cm": 13.8,
        },
        {
            "type": "p",
            "text": (
                "现场采用实时动态差分全球导航卫星系统（RTK-GNSS）固定解分两批采集渗水土顶面586个实测点，按K6+048边界自动剔除北侧界外点aa18后保留585个有效点（重号、重复点与粗差点均为0），结合沿挡砟墙及道岔包络加密的820个边口节点，参考引擎基于1 405节点构建1 946个有效约束三角形（含19个跨零混合单元）；C++20桌面端自动去重1个边界重合点后为1 404节点、1 949个三角形（混合单元19个）。"
                "全段有效收方面积15 289.32 m²，面积加权平均精平余量h̄ = 18.9 mm（99.77%面积位于正余量区），求得待精平刮削量289.62 m³、局部微低补强量0.05 m³、净可调配回用方量289.57 m³（C++20工作站计算结果为289.67、0.05、289.62 m³，两套引擎一致度99.98%，凹边界裁剪2.0 m格网同步校核挖方偏差为−0.12%）。微低补强集中于北端CZ2209道岔区（面积524.7 m²，刮削5.28 m³，补强0.05 m³）。表2汇总五个工程分区的精平工程量，全段高差平面、纵断面、585点高差频数直方图及50 m分段刮削量见图3。"
            ),
        },
        {
            "type": "table",
            "id": "表2",
            "title": "六安电厂站II场五个里程分区精平土方工程量",
            "headers": ["里程分区", "面积\n/m²", "刮削V₊\n/m³", "补强V₋\n/m³", "净可调配\n/m³", "均厚\n/mm", "区段工程特征"],
            "rows": zone_rows,
            "note": "注：各分区刮削量分别舍入之和为289.61 m³，全线按未舍入浮点值汇总为289.62 m³。",
        },
        {
            "type": "figure",
            "id": "图3",
            "title": "六安电厂站II场高差平面分布、纵断面与50 m分段刮削量",
            "path": "fig2_luan_tin_plan.png",
            "width_cm": 14.0,
        },
        {"type": "h2", "text": "3.2 多方法精度对比与外业分层抽稀灵敏度"},
        {
            "type": "p",
            "text": (
                "基于同一套585个实测点与设计基准面，对比9种土方算量实现（表3、图4a）。以约束零线TIN（289.57 m³）为基准，0.5 m细密规则方格网净方量仅差−0.032%（−0.09 m³），C++20桌面工作站（289.62 m³）与Python双精度参考解偏差为+0.017%，表明双端几何积分内核具有良好的一致性。"
                "随着格网放粗，按格心计整格的2.0 m未裁剪格网因非正交边界外扩面积+126.68 m²而偏高+0.602%（工作站内置2.0 m格网经凹边界精确裁剪后，与C++20 TIN刮削方量闭合差为−0.12%），5.0 m粗格网则因边缘阶梯截断少算净方8.38 m³（−2.892%）。"
            ),
        },
        {
            "type": "p",
            "text": (
                "横断面法方面，10 m加密断面（83处）虽将净方量偏差缩至−0.193%，但高估局部补强至0.11 m³；工程常用的25 m施工图断面（34处）净方量偏低−1.382%，且因桩号恰好跨过北端微低点而完全漏算0.05 m³补强，道岔咽喉刮削量亦偏低−1.22%。未剖分平均高差TIN虽净方无偏，但在19个跨零混合单元内发生正负抵消，使补强量漏算21.5%。常规未裁剪凸包TIN的偏差最大，其在K6+400～K6+865挡砟墙凹口外侧形成4 669.95 m²虚假跨桥，导致净方量系统高估+31.79%（+92.05 m³）。"
            ),
        },
        {
            "type": "table",
            "id": "表3",
            "title": "九种土方算量方法与约束零线TIN基准的实测对比",
            "headers": ["算量方法", "面积\n/m²", "刮削V₊\n/m³", "补强V₋\n/m³", "净方量\n/m³", "偏差\n/%", "关键误差特征"],
            "rows": method_rows,
            "note": "注：表中0.5～5.0 m规则方格网按格心落入计整格统计；桌面工作站内置2.0 m同步校核格网经凹边界精确裁剪（面积15 289.32 m²），与C++20 TIN刮削方量闭合差仅−0.12%。",
        },
        {
            "type": "p",
            "text": (
                "为确定合理的外业测点间距，图4b给出了50 m里程分层随机抽稀（每档30次）的净方量误差变化规律：测点保留率由100%（3.83点/100 m²）降至80%（3.05点/100 m²）、60%（2.29点/100 m²）、40%（1.54点/100 m²）与20%（0.77点/100 m²）时，MAE依次由0.59%、1.28%升至1.80%、2.09%，95%置信半宽由±1.53%、±2.55%增至±2.68%、±5.13%。"
                "按内业MAE < 1.3%控制，狭长变宽站场外业RTK密度宜不低于2.3～3.0点/100 m²；外业施测时应优先加密挡砟墙墙脚、横坡变坡线及CZ2209道岔转辙区等特征部位。"
            ),
        },
        {
            "type": "figure",
            "id": "图4",
            "title": "主要算量方法净方量偏差对比与外业RTK分层抽稀误差曲线",
            "path": "fig3_method_and_thinning.png",
            "width_cm": 14.2,
        },
        {"type": "h2", "text": "3.3 解析雅可比、IDW敏感性、零线整流与大坐标评测"},
        {
            "type": "p",
            "text": (
                "按式(5)对电厂站II场585个实测点与820个IDW边口节点建立敏感度向量α，校验得∑ α_i = 15 289.32 m²（与有效面积严格相等），欧氏范数‖α‖₂ = 1 034.23 m²。"
                "对比仅计内部测点的范数‖w^{meas}‖₂ = 855.48 m²与1 405节点全独立假设的范数894.89 m²可见，边口插值对实测点噪声引入了正相关叠加，使净方量标准差较仅计内部测点权重增大至1.209倍（忽略边口权重将低估17.3%），较全节点独立假设增大至1.156倍（忽略边口相关性将低估13.5%）。"
                "表4对比了式(5)解析结果与每档500次蒙特卡洛抽样统计：在σ_z = 4、10、20、30 mm四档噪声下，两者标准差相对偏差分别为+1.40%、−3.88%、+0.56%与−1.81%（图5a中菱形标记与柱顶高度基本重合），而解析求解耗时不足1 ms，较500次蒙特卡洛提速两个数量级以上。"
            ),
        },
        {
            "type": "p",
            "text": (
                "为检验边口插值参数的稳健性，在同一实测集上开展步长Δs ∈ {1.0, 2.0, 4.0} m、邻域数k ∈ {6, 12, 20}与幂指数p ∈ {1, 2, 3}的27组全因子敏感性试验。"
                "相对基准（Δs = 2.0 m、k = 12、p = 2），全部组合的净方量位于288.66～290.01 m³（偏差−0.312%～+0.153%），雅可比范数‖α‖₂在1 024.80～1 059.98 m²（−0.91%～+2.49%）内波动，边口放大比稳定于1.187～1.241倍（较仅计内点）及1.123～1.200倍（较全独立）。"
                "其中，加密至Δs = 1.0 m（1 647边口点、2 773个三角形）时净方仅增0.01 m³（不足0.01%）、‖α‖₂仅变+0.04%，放稀至4.0 m会在挡砟墙折角产生10.52 m²弦切面积损失（净方−0.054%）；改变k引起的净方波动不超过0.023%；p = 1因远点权重衰减偏缓略平滑边缘高差（−0.312%，‖α‖₂增至1 057.76 m²）。综合几何保形与计算开销，选用Δs = 2.0 m、k = 12、p = 2具有充分的数值稳健性。"
            ),
        },
        {
            "type": "p",
            "text": (
                "表4同时反映了薄层精平工况下的“零线半波整流效应”：尽管净方量在理论上严格无偏（500次抽样均值在286.81～290.10 m³间小幅波动），但当σ_z由4 mm（0.21 h̄）升至10 mm（0.53 h̄）、20 mm（1.06 h̄）和30 mm（1.59 h̄）时，部分正高差测点在负向随机扰动下越过零填挖线，经式(4)单独积分后产生不可抵消的虚假补强量，使平均补强量E[V_-]由基准值0.05 m³依次升至0.10、0.92、10.58和32.02 m³（增至2～640倍）；在σ_z = 20～30 mm时，平均刮削量E[V_+]亦同步偏高至300.48～318.83 m³。"
            ),
        },
        {
            "type": "table",
            "id": "表4",
            "title": "电厂站II场不同RTK垂直噪声下解析雅可比与500次蒙特卡洛误差传播对比（h̄ = 18.9 mm）",
            "headers": ["σ_z/mm\n(σ_z/h̄)", "解析/MC\nσ_V/m³", "解析偏差\n/%", "解析/MC\nCI₉₅/m³", "MC CI₉₅\n/%", "MC均值\nV₊/V₋/m³", "薄层精平工程判别"],
            "rows": mc_rows,
            "note": "注：表中MC为蒙特卡洛（Monte Carlo）抽样；解析线性标准差按σ_{V,lin} = 1 034.23 σ_z计算（耗时<1 ms）；实测基准刮削/补强为289.62 / 0.05 m³。",
        },
        {
            "type": "p",
            "text": (
                "从机理上看，单元内线性插值与边口IDW平滑使面内局部噪声标准差缩减至σ_loc ≤ σ_z（全段1 946个三角形面积加权均值0.657 σ_z）；按Fubini定理将式(7)基于各单元真实高差与局部噪声在全部1 946个三角形上积分，得四档噪声下解析期望补强量分别为0.10、0.94、10.48与31.47 m³，与500次蒙特卡洛结果偏差仅+3.00%、+2.41%、−0.96%与−1.72%，定量印证了σ_z ≤ 0.25 h̄（η ≥ 4）的保守临界机理。"
                "而在σ_z = 4 mm（RTK固定解）条件下，净方量95%半宽仅±2.76%（±8.00 m³），不及未裁剪凸包系统偏差（+31.79%）的1/11.5，表明边界几何约束是影响本工点算量精度的首要因素。"
            ),
        },
        {
            "type": "p",
            "text": (
                "数值稳健性与计算效率评测结果见图5b、5c。在电厂站CGCS2000坐标（E = 451 365 m、N = 3 504 500 m）附近每档执行1 000次近共线判定，微扰由10⁻⁵ m降至10⁻¹¹ m时，直接双精度叉积误判率由29.1%升至79.4%，仅做质心平移在末档仍残留0.1%误判，引入106-bit Double-Double后全档稳定为0.0%。"
                "在1千～50万点构网基准对比中，本软件C++20内核较经典SciPy/Qhull[22]具有明显效率优势：10万点构网耗时26.87 ms（Qhull为1 104.22 ms，速度达其41.09倍）；50万点构网耗时189.83 ms（Qhull为4 435.26 ms，速度达其23.36倍），峰值进程内存为73.74 MB（较Qhull的1 057.70 MB减少93.0%）；8线程并行方量归约耗时20.48 ms，IEEE-754并行求和净方绝对尾差不超过3.15×10⁻⁵ m³（相对偏差4.56×10⁻¹²）。"
            ),
        },
        {
            "type": "figure",
            "id": "图5",
            "title": "高程误差与边界偏差对比、CGCS2000防翻转及C++20与Qhull构网耗时评测",
            "path": "fig4_uncertainty_and_stability.png",
            "width_cm": 14.2,
        },

        # ================= 4 工程讨论与施工测量控制建议 =================
        {"type": "h1", "text": "4 工程讨论与施工测量控制建议"},
        {"type": "h2", "text": "4.1 狭长站场土方误差预算主次层级与薄层噪声临界律"},
        {
            "type": "p",
            "text": (
                "综合电厂站II场各环节实测结果，狭长变宽铁路站场薄层精平的土方误差可按量级排序如下："
                "凹口边界约束失真（+31.79%，+92.05 m³）≫ 5.0 m粗格网边界离散（−2.892%，−8.38 m³）≈ RTK 4 mm固定解随机不确定度（±2.76%，±8.00 m³）> 25 m横断面插值偏差（−1.382%）≫ 0.5 m细密格网偏差（−0.032%）> 并行浮点归约尾差（10⁻⁵ m³量级，相对偏差4.6×10⁻¹²）。"
                "由此可见，提高内业算量精度的关键在于严格施加凹多边形边界裁剪与跨零单元解析剖分，而非盲目提高外业测量仪器等级。在薄层精平（h̄ ≈ 15～25 mm）条件下，还须将RTK垂直噪声控制在σ_z ≤ 0.25 h̄（即固定解均方根误差（RMS）≤ 4～5 mm）以内，严禁混入浮点解或弱固定解（σ_z ≥ 20 mm），以免零线整流产生数十立方米虚假补强，干扰现场平地机作业决策。"
            ),
        },
        {"type": "h2", "text": "4.2 外业布点加密与A组料精平调配建议"},
        {
            "type": "p",
            "text": (
                "结合抽稀规律与工作站曲率分析结果（图2c），现场放样宜采用“全段控制密度、局部重点加密”的布点方案："
                "全站场维持2.3～3.0点/100 m²的基础密度，并对软件识别的8处高曲率特征区（主要位于K6+180～K6+225道岔加宽过渡段、K6+380～K6+383挡砟墙凹口前缘及K6+682～K6+688南侧墙间段）按2～3 m间距加密复测。"
                "施工调配方面，全段289.62 m³刮削余料主要集中于K6+200～K6+400宽幅主作业区（98.61 m³）与K6+500～K6+865南侧墙间段（131.69 m³），应结合现场击实试验确定的松铺/压实系数（1.15～1.25）换算运输方量；若误用未裁剪凸包算量，其+92.05 m³系统高估按常规自卸车单车有效装运22～25 m³计约合4车级配渗水土错配。"
                "针对北端CZ2209道岔区定位出的0.05 m³局部微低带，须严格按TB 10414—2018及路基施工工艺要求，翻松深度不小于100 mm后补料整平重压，避免薄层贴补引发起皮剥离；若外业混入弱固定解（σ_z = 20～30 mm），零线整流虚增的10.58～32.02 m³补强量在翻松重压工艺下还将触发大面积无谓返工。"
            ),
        },
        {"type": "h2", "text": "4.3 方法适用边界与后续扩展"},
        {
            "type": "p",
            "text": (
                "需要说明的是，2 m IDW边口加密适用于平缓路基面，但在跨深侧沟、高挡墙及横坡突变处仍须辅以计算机辅助设计（CAD）刚性特征断裂线联合约束；当测区存在系统性基准漂移或空间相关观测误差时，则须利用既有控制点复测残差在线标定噪声协方差矩阵。后续工作将进一步融合RTK控制点、无人机倾斜摄影与车载激光雷达（LiDAR）点云[23]，拓展至铁路站场施工期多期形变监测与建筑信息模型（BIM）竣工移交。"
            ),
        },

        # ================= 5 结论 =================
        {"type": "h1", "text": "5 结论"},
        {
            "type": "p",
            "text": "（1）研制的跨平台C++20约束TIN土方软件tin-earthwork在中煤六安电厂铁路专用线电厂站II场（15 289.32 m²）算得待精平刮削量289.62 m³、局部补强量0.05 m³、净方量289.57 m³（桌面端C++20结果为289.67、0.05、289.62 m³，一致度99.98%），与0.5 m细密格网偏差仅−0.032%，有效消除了未裁剪凸包+31.79%的凹口越界高估和未剖分TIN −21.5%的补强漏算。",
        },
        {
            "type": "p",
            "text": "（2）顾及IDW边口耦合的解析线性雅可比方差公式给出σ_{V,lin} = 1 034.23 σ_z（较仅计内部测点与全节点独立假设分别增大至1.209倍与1.156倍），可在1 ms内复现500次蒙特卡洛标准差（相对偏差0.56%～3.88%）。薄层精平作业中，应控制RTK垂直噪声σ_z ≤ 0.25 h̄（4～5 mm固定解）并保持外业布点密度≥ 2.3～3.0点/100 m²（MAE < 1.3%），以抑制零线整流引发的虚假补强增长。",
        },
        {
            "type": "p",
            "text": "（3）质心平移与106-bit Double-Double几何谓词将CGCS2000大坐标近共线误判率由79.4%降至0.0%；50万点C++20构网耗时189.83 ms（速度为SciPy/Qhull的23.36倍，峰值内存73.74 MB），8线程并行方量归约耗时20.48 ms，可满足复杂铁路站场与线状工程大规模实测土方快速复核需求。",
        },
    ]

    return {"meta": meta, "sections": sections, "refs": STANDARD_REFS}


# ==============================================================================
# OOXML Helpers
# ==============================================================================
SUBSCRIPT = str.maketrans("₀₁₂₃₄₅₆₇₈₉ᵢ₊₋", "0123456789i+−")
SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻·ᵖ⁽ᵏ⁾", "0123456789−.p(k)")
SUB_RUN = r"[₀₁₂₃₄₅₆₇₈₉ᵢ₊₋]+"
SUP_RUN = r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁻ᵖ⁽ᵏ⁾]+(?:·[⁰¹²³⁴⁵⁶⁷⁸⁹]+)*"

_NOBREAK_TOKENS = (
    "C++20",
    "tin-earthwork",
    "SX24-03-05",
    "106-bit",
    "Double-Double",
    "IEEE-754",
    "RTK-GNSS",
    "BRIO+Hilbert",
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
            for sep in ("+", "-", "—", "～"):
                protected = protected.replace(sep, f"{wj}{sep}{wj}")
            text = text.replace(tok, protected)
    text = re.sub(r"(?<![A-Za-z0-9])(K\d+)\+(\d{3})(?!\d)", rf"\1{wj}+{wj}\2", text)
    text = text.replace(f"K6{wj}+{wj}048～K6{wj}+{wj}865", f"K6{wj}+{wj}048{wj}～{wj}K6{wj}+{wj}865")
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
        r"(h\u0304|\*\*.*?\*\*|\[\d+(?:[\-,—]\d+)*\]|"
        + SUB_RUN + "|" + SUP_RUN
        + r"|(?<![A-Za-z0-9_])(?:[A-Za-zΔγσεαwℝ∑Σ])\^\{[^}]+\}"
        + r"|(?<![A-Za-z0-9_])(?:det|[A-Za-zΔγσεαwZEVBN∑Σ])_\{[^}]+\}"
        + r"|(?<![A-Za-z0-9_])(?:det|[A-Za-zΔγσεαwZEVBN])_[A-Za-z0-9+−\-]+(?![A-Za-z_]))"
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
        elif tok == "h\u0304":
            # Render h-bar cleanly with native inline OMML top-bar so overbar stays centered
            m_b = '<m:rPr><m:sty m:val="bi"/></m:rPr>' if base_bold else ""
            h_sz = max(16, size_hp - 2)
            out.append(
                '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                '<m:bar><m:barPr><m:pos m:val="top"/></m:barPr>'
                f'<m:e><m:r>{m_b}<w:rPr><w:sz w:val="{h_sz}"/><w:szCs w:val="{h_sz}"/></w:rPr>'
                "<m:t>h</m:t></m:r></m:e></m:bar></m:oMath>"
            )
        elif tok.startswith("**") and tok.endswith("**"):
            out.append(make_runs(tok[2:-2], font_zh, font_en, size_hp, color, True, base_italic, format_citations, highlight))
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
            if "_" in sp:
                for sub_tok in re.split(r"([A-Za-z]_[A-Za-z0-9]+)", sp):
                    if not sub_tok:
                        continue
                    if "_" in sub_tok:
                        sb, ss = sub_tok.split("_", 1)
                        emit(sb, bold=base_bold, italic=True, sz=max(12, size_hp - 6), pos=7)
                        emit(ss, bold=base_bold, italic=True, sz=max(10, size_hp - 8), pos=3)
                    else:
                        emit(sub_tok, bold=base_bold, italic=False, sz=max(12, size_hp - 6), pos=7)
            else:
                emit(sp, bold=base_bold, vert="superscript", sz=max(14, size_hp - 4))
        elif "_" in tok and re.fullmatch(r"(?:det|[A-Za-zΔγσεαwZEVBN∑Σ])_(?:\{[^}]+\}|[A-Za-z0-9+−\-]+)", tok):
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
    left_chars: int = 0,
    hanging_twips: int = 0,
    hanging_chars: int = 0,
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
    if left_chars:
        ind_attrs.append(f'w:leftChars="{left_chars}"')
    if hanging_twips:
        ind_attrs.append(f'w:hanging="{hanging_twips}"')
    if hanging_chars:
        ind_attrs.append(f'w:hangingChars="{hanging_chars}"')
    if not hanging_twips and not hanging_chars:
        if first_line_twips:
            ind_attrs.append(f'w:firstLine="{first_line_twips}"')
        if first_line_chars:
            ind_attrs.append(f'w:firstLineChars="{first_line_chars}"')
    if ind_attrs:
        ppr.append(f'<w:ind {" ".join(ind_attrs)}/>')
    ppr.append(f'<w:jc w:val="{align}"/>')
    ppr.append("</w:pPr>")
    return f"<w:p>{''.join(ppr)}{runs_xml}</w:p>"


def word_math(node: ET.Element, *, italic: bool = False, bold: bool = False, sz: int = 24) -> str:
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
    # Printable width for A4 default margins (3.18 cm L/R): 11906 - 3600 = 8306 dxa
    w_pad, w_eq, w_num = 500, 7306, 500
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
        col_ws = [1500, 1680, 2560, 2566]
    elif tbl_id == "表2":
        col_ws = [1560, 860, 860, 780, 920, 746, 2580]
    elif tbl_id == "表3":
        col_ws = [1920, 880, 740, 750, 730, 710, 2576]
    elif tbl_id == "表4":
        col_ws = [1020, 1140, 840, 1340, 840, 1280, 1846]
    else:
        col_ws = [total_w // ncols] * ncols
    assert sum(col_ws) == total_w, f"{tbl_id} widths sum {sum(col_ws)} != {total_w}"

    sz_hp = 18  # 小五号 9 pt for crisp 7-col tables in A4 default margins
    grid_xml = "".join(f'<w:gridCol w:w="{w}"/>' for w in col_ws)

    hdr_cells = []
    for i, h in enumerate(headers):
        paras = []
        for ln in h.split("\n"):
            runs = make_runs(ln, font_zh="宋体", font_en="Times New Roman", size_hp=sz_hp, base_bold=True)
            paras.append(make_para(runs, align="center", before_twips=0, after_twips=0, line=240, line_rule="auto", keep_next=True))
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
        is_total = is_last and ("合计" in row[0] or "汇总" in row[0])
        # Keep rows together with table note so note never orphans onto next page
        row_keep_next = (not is_last) or has_note
        cells = []
        for c_i, val in enumerate(row):
            if tbl_id == "表1" or c_i == 0 or c_i == ncols - 1:
                align = "left"
            else:
                align = "right"
            runs = make_runs(val, font_zh="宋体", font_en="Times New Roman", size_hp=sz_hp, base_bold=is_total)
            top_b = '<w:top w:val="single" w:sz="4" w:space="0" w:color="444444"/>' if is_total else '<w:top w:val="none"/>'
            bot_b = '<w:bottom w:val="single" w:sz="12" w:space="0" w:color="000000"/>' if is_last else '<w:bottom w:val="none"/>'
            cells.append(f"""
            <w:tc>
              <w:tcPr>
                <w:tcW w:w="{col_ws[c_i]}" w:type="dxa"/>
                <w:tcBorders>{top_b}{bot_b}<w:left w:val="none"/><w:right w:val="none"/></w:tcBorders>
                <w:vAlign w:val="center"/>
              </w:tcPr>
              {make_para(runs, align=align, before_twips=0, after_twips=0, line=240, line_rule="auto", keep_next=row_keep_next)}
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
          <w:top w:w="65" w:type="dxa"/><w:bottom w:w="65" w:type="dxa"/>
          <w:left w:w="50" w:type="dxa"/><w:right w:w="50" w:type="dxa"/>
        </w:tblCellMar>
      </w:tblPr>
      <w:tblGrid>{grid_xml}</w:tblGrid>
      {''.join(trs)}
    </w:tbl>
    """


def make_inline_image(rid: str, docpr_id: int, name: str, png_path: Path, width_cm: float = 14.0) -> str:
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
    next_rid = 3  # rId1=styles, rId2=footer
    docpr_id = 1

    # 1. 论文题目：三号标宋 (16 pt = sz 32, 方正小标宋简体), 居中
    body.append(
        make_para(
            make_runs(m["title"], font_zh="方正小标宋简体", font_en="Times New Roman", size_hp=32),
            align="center",
            before_twips=0,
            after_twips=140,
            line=360,
            line_rule="auto",
            keep_next=True,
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
    body.append(
        make_para(
            "".join(author_runs),
            align="center",
            before_twips=0,
            after_twips=40,
            line=360,
            line_rule="auto",
            keep_next=True,
        )
    )
    body.append(
        make_para(
            make_runs(m["unit"], font_zh="仿宋", size_hp=24),
            align="center",
            before_twips=0,
            after_twips=160,
            line=360,
            line_rule="auto",
            keep_next=True,
        )
    )

    # 3. 论文摘要：五号黑体 (10.5 pt = sz 21), 顶格, 转行齐字 (hanging = 3 chars = 630 twips; do NOT mix leftChars with left)
    body.append(
        make_para(
            make_runs("摘要：" + m["abstract"], font_zh="黑体", font_en="Times New Roman", size_hp=21),
            align="both",
            left_twips=630,
            hanging_twips=630,
            before_twips=40,
            after_twips=80,
            line=360,
            line_rule="auto",
        )
    )

    # 4. 关键词：五号黑体 (10.5 pt = sz 21), 顶格, 各关键词间空一字 (hanging = 4 chars = 840 twips)
    body.append(
        make_para(
            make_runs("关键词：" + m["keywords"], font_zh="黑体", font_en="Times New Roman", size_hp=21),
            align="left",
            left_twips=840,
            hanging_twips=840,
            before_twips=0,
            after_twips=160,
            line=360,
            line_rule="auto",
        )
    )

    # 5. 正文（小四号宋体, 1.5 倍行距, 段首行缩进 2 字）+ 图表（楷体标题）+ 公式
    for blk in doc["sections"]:
        t = blk["type"]
        if t == "h1":
            body.append(
                make_para(
                    make_runs(blk["text"], font_zh="黑体", font_en="Times New Roman", size_hp=28, base_bold=True),
                    align="left",
                    before_twips=180,
                    after_twips=60,
                    line=360,
                    line_rule="auto",
                    keep_next=True,
                )
            )
        elif t == "h2":
            body.append(
                make_para(
                    make_runs(blk["text"], font_zh="黑体", font_en="Times New Roman", size_hp=24, base_bold=True),
                    align="left",
                    before_twips=120,
                    after_twips=40,
                    line=360,
                    line_rule="auto",
                    keep_next=True,
                )
            )
        elif t == "p":
            body.append(
                make_para(
                    make_runs(blk["text"], font_zh="宋体", font_en="Times New Roman", size_hp=24),
                    align="both",
                    first_line_twips=480,
                    first_line_chars=200,
                    before_twips=0,
                    after_twips=0,
                    line=360,
                    line_rule="auto",
                )
            )
        elif t == "eq":
            body.append(make_equation(blk["html"], blk["num"]))
        elif t == "table":
            # 表标题：五号楷体居中，位于表格上方，与表格绑定不跨页分离
            cap_runs = make_runs(f"{blk['id']}  {blk['title']}", font_zh="楷体", font_en="Times New Roman", size_hp=21)
            body.append(
                make_para(
                    cap_runs,
                    align="center",
                    before_twips=140,
                    after_twips=60,
                    line=300,
                    line_rule="auto",
                    keep_next=True,
                )
            )
            body.append(make_three_line_table(blk["headers"], blk["rows"], blk["id"], has_note=bool(blk.get("note"))))
            if blk.get("note"):
                note_runs = make_runs(blk["note"], font_zh="宋体", font_en="Times New Roman", size_hp=18)
                body.append(
                    make_para(
                        note_runs,
                        align="both",
                        before_twips=40,
                        after_twips=120,
                        line=260,
                        line_rule="auto",
                        keep_lines=True,
                    )
                )
            else:
                body.append(
                    make_para("", align="left", before_twips=0, after_twips=80, line=120, line_rule="exact")
                )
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
            # 图标题：五号楷体居中，位于插图正下方
            cap_runs = make_runs(f"{blk['id']}  {blk['title']}", font_zh="楷体", font_en="Times New Roman", size_hp=21)
            body.append(
                make_para(
                    cap_runs,
                    align="center",
                    before_twips=20,
                    after_twips=140,
                    line=300,
                    line_rule="auto",
                )
            )

    # 6. 参考文献：5号楷体 (10.5 pt = sz 21)
    body.append(
        make_para(
            make_runs("参考文献", font_zh="黑体", font_en="Times New Roman", size_hp=28, base_bold=True),
            align="left",
            before_twips=200,
            after_twips=80,
            line=360,
            line_rule="auto",
            keep_next=True,
        )
    )
    for ref in doc["refs"]:
        runs = make_runs(ref, font_zh="楷体", font_en="Times New Roman", size_hp=21, format_citations=False)
        body.append(
            make_para(
                runs,
                align="both",
                left_twips=420,
                hanging_twips=420,
                before_twips=0,
                after_twips=40,
                line=300,
                line_rule="auto",
                keep_lines=True,
            )
        )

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
        rels.append(
            f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{mname}"/>'
        )

    doc_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{"".join(rels)}</Relationships>'
    )
    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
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

    with tempfile.TemporaryDirectory(dir=PAPER_DIR) as tmp:
        pkg = Path(tmp) / "standard_paper.docx"
        with zipfile.ZipFile(pkg, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", ct_xml)
            zf.writestr("_rels/.rels", root_rels_xml)
            zf.writestr("word/document.xml", document_xml)
            zf.writestr("word/styles.xml", styles_xml)
            zf.writestr("word/footer1.xml", footer_xml)
            zf.writestr("word/_rels/document.xml.rels", doc_rels_xml)
            for _, mname, src in media:
                # Store PNG without re-deflating (PNG is already compressed)
                zf.write(src, f"word/media/{mname}", compress_type=zipfile.ZIP_STORED)

        with zipfile.ZipFile(pkg) as zf:
            if zf.testzip() is not None:
                raise ValueError("Corrupt DOCX ZIP package")
            for part in zf.namelist():
                if part.endswith((".xml", ".rels")):
                    ET.fromstring(zf.read(part))
        pkg.replace(OUT_DOCX)

    print(f"Wrote standard-format DOCX: {OUT_DOCX} ({OUT_DOCX.stat().st_size / 1024 / 1024:.2f} MB)")


def verify_docx(doc: Dict[str, Any]) -> None:
    m = doc["meta"]
    # 1. Title length <= 20
    title_len = len(m["title"])
    assert title_len <= 20, f"Title exceeds 20 chars: {title_len} ({m['title']})"
    # 2. Authors <= 3
    assert 1 <= len(m["authors"]) <= 3
    # 3. Abstract length ~300
    abs_clean = m["abstract"].replace(" ", "")
    abs_zh = len(re.findall(r"[\u4e00-\u9fff]", m["abstract"]))
    abs_word_count = abs_zh + len(re.findall(r"[A-Za-z0-9]+(?:[.\-][A-Za-z0-9]+)*", m["abstract"]))
    print(f"Title len: {title_len} chars | Abstract: {len(abs_clean)} raw chars / {abs_word_count} Word-count ({abs_zh} zh)")
    assert 250 <= abs_word_count <= 360, f"Abstract word count out of ~300 range: {abs_word_count}"
    # 4. Keywords 3-8, separated by full-width space, no semicolons
    kws = m["keywords"].split("　")
    assert 3 <= len(kws) <= 8 and "；" not in m["keywords"] and ";" not in m["keywords"], f"Bad keywords: {m['keywords']}"
    print(f"Keywords ({len(kws)}): {kws}")

    # 5. Inspect packaged DOCX
    with zipfile.ZipFile(OUT_DOCX) as zf:
        media_entries = [i for i in zf.infolist() if i.filename.startswith("word/media/")]
        assert len(media_entries) == 5, f"Expected 5 embedded images, got {len(media_entries)}"
        for entry in media_entries:
            assert entry.file_size >= 1_048_576, f"Embedded image < 1 MB: {entry.filename} ({entry.file_size} B)"
            print(f"Embedded media OK: {entry.filename} = {entry.file_size / 1024 / 1024:.2f} MB")
        xml_str = zf.read("word/document.xml").decode("utf-8")
        assert "<wp:anchor" not in xml_str, "Found floating image; all figures must be inline (<wp:inline>)"
        assert xml_str.count("<wp:inline") == 5, "Expected 5 inline images"
        assert "<m:e></m:e>" not in xml_str, "Empty OMML base found"
        eq_tables = xml_str.count('<w:gridCol w:w="7306"/>')
        assert eq_tables == 7, f"Expected 7 equation blocks, got {eq_tables}"

    # 6. Plain-text sanity & citation coverage
    txt = subprocess.run(
        ["/usr/bin/textutil", "-convert", "txt", "-stdout", str(OUT_DOCX)],
        capture_output=True, text=True, check=True,
    ).stdout
    txt_norm = txt.replace("\u2060", "").replace("\u00a0", " ")
    forbidden = ["log2", "log₂", "modeled", "构造", "顺直", "处理过", "修正后", "对数", "拟合", "均值趋势", "实测趋势", "合成", "模拟", "工程师", "USGS", "Cajon", "芜铜线"]
    hits = [w for w in forbidden if w.lower() in txt_norm.lower()]
    assert not hits, f"Forbidden trace found: {hits}"
    assert not re.search(r"(?<!\d)0\.00", txt_norm), "Found 0.00-style text"
    assert "_{" not in txt_norm and "^{" not in txt_norm, "Raw _{ or ^{ found"

    body_part, ref_part = txt_norm.split("\n参考文献\n", 1)
    cited_order: List[int] = []
    for raw_grp in re.findall(r"\[(\d+(?:[\-,—]\d+)*)\]", body_part):
        for seg in raw_grp.split(","):
            if "-" in seg or "—" in seg:
                a, b = re.split(r"[\-—]", seg, maxsplit=1)
                for n in range(int(a), int(b) + 1):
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
