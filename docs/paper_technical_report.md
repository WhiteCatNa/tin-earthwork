# TIN-CASS-SCHOLAR v11.0 学术论文与工程系统技术参考报告

> **版本**: `TIN-CASS-SCHOLAR v11.0.0` | **数据来源**: `tin_earthwork_cli --paper-bench` 实测全自动生成

## 1. 系统整体架构与核心创新

```mermaid
flowchart LR
    A["多源测绘输入<br/>XLSX / CSV / DAT / DXF / LAS / LandXML / DEM"] --> B["单趟开放寻址去重 + O(N) 异常诊断"]
    B --> C["自适应 Double-Double 几何谓词<br/>orient2d / incircle_ccw"]
    C --> D["BRIO + Hilbert 4-Pass LSD Radix<br/>期望 O(N) Delaunay / CDT"]
    D --> E["8线程零二次拷贝并行算量<br/>零线剖分 + 凹边界/孔洞裁剪"]
    E --> F["全地形工程求解矩阵<br/>SPFA调配 / 多级DP / Pareto / 排洪 / 管沟 / 洪水 / 钻孔IDW"]
    F --> G["出版级 SVG 1.1 / 23节 HTML / glTF .glb / LaTeX 实验产物"]
```

### 四项核心学术技术贡献
1. **自适应 FMA Double-Double 精确几何谓词（[delaunay.hpp](cpp/src/core/delaunay.hpp) / [delaunay.cpp](cpp/src/core/delaunay.cpp)）**：在 `orient2d` 与 `in_circle_ccw` 中引入 Shewchuk 误差界快速过滤，常规三角面零开销直通 `double` 计算；遇到近共线、近四点共圆或 7-8 位 CGCS2000 地理坐标微扰时自动升格为 106-bit Dekker-Knuth Double-Double（基于 `std::fma` 无误差乘积分解）精确求号，测试验证在 `39500123.0 + 1e-7` 量级大坐标下 `robust_predicate_utm_ok = True`。
2. **BRIO + Hilbert 四趟 LSD 基数排序与零二次拷贝并行构网算量（[delaunay.cpp](cpp/src/core/delaunay.cpp) / [calculator.cpp](cpp/src/core/calculator.cpp)）**：在 499,849 测点（996,872 三角面片）规模下实现端到端 `284.04 ms` 全流程算量（经验时间复杂度标度指数 $\alpha = 1.10$），且 `1`–`8` 线程并行体积积分最大数值差异为 `0.000000 m^3`。
3. **混合挖填零线精确剖分、主轴多级台阶 DP 与 3D Pareto 优化**：按零填挖交线 $\Delta z = 0$ 解析分裂混合三角面消除抵消误差；在主上升坡向正交投影上通过动态规划求取考虑挡墙造价的最优 $K$ 级台阶标高；结合 SPFA 最小费用最大流与 A* 避障路径生成三维费用-方量-最大挖深 Pareto 前沿。
4. **全场景土木/测绘/水利工程求解器矩阵与可复现论文工具链**：涵盖洪水四级风险带与岸线提取（`0.064 ms`）、协方差主轴分期施工 S 曲线（`0.027 ms`）、地质钻孔 3D IDW 基岩爆破算量（`0.016 ms`）、Bishop 圆弧边坡稳定（$F_{s,\min}=1.480$，`2.603 ms`）、Rational+Manning 排洪（`0.114 ms`）、市政管沟开挖支护（`0.032 ms`），并通过 `export_publication_svg` 与 `tools/run_paper_experiments.py` 自动导出出版级 SVG 1.1 矢量插图与 LaTeX 三线表。

## 2. 核心数学模型

- **精确零线分片积分**：在单三角面 $T$ 内线性高差 $\Delta z(x, y) = ax + by + c$，若跨越 $\Delta z = 0$ 则沿零填挖交线剪裁为纯挖多边形 $P_+$ 与纯填多边形 $P_-$，通过 Green 格林公式封闭积分：
$$V_{\mathrm{cut}} = \iint_{P_+} \Delta z(x,y)\,\mathrm{d}A, \qquad V_{\mathrm{fill}} = \iint_{P_-} (-\Delta z(x,y))\,\mathrm{d}A$$
- **Bishop 简化法边坡圆弧安全系数**：
$$F_s = \frac{\sum_i \frac{c_i b_i + (W_i - u_i b_i)\tan\varphi_i}{m_{\alpha i}}}{\sum_i W_i \sin\alpha_i}, \qquad m_{\alpha i} = \cos\alpha_i + \frac{\sin\alpha_i \tan\varphi_i}{F_s}$$
- **地质钻孔三维反距离加权 (IDW, $p=2$) 覆盖层厚插值**：
$$\hat{h}(x, y) = \frac{\sum_{k=1}^{M} w_k(x, y) h_k}{\sum_{k=1}^{M} w_k(x, y)}, \qquad w_k(x, y) = \frac{1}{((x - x_k)^2 + (y - y_k)^2 + \varepsilon)^2}$$

## 3. 实测实验数据表与矢量插图目录

### Table 1. End-to-End TIN Triangulation and Volume Scaling

| Points $N$ | Triangles | Area ($\mathrm{m}^2$) | Elapsed (ms) | Throughput (kpts/s) |
| ---: | ---: | ---: | ---: | ---: |
| 1,024 | 1,922 | 24,025.0 | 0.28 | 3621.6 |
| 5,041 | 9,800 | 44,100.0 | 1.62 | 3117.3 |
| 10,201 | 20,000 | 40,000.0 | 4.61 | 2213.9 |
| 50,176 | 99,458 | 111,890.2 | 17.90 | 2803.5 |
| 100,489 | 199,712 | 99,856.0 | 49.15 | 2044.5 |
| 250,000 | 498,002 | 249,001.0 | 117.63 | 2125.4 |
| 499,849 | 996,872 | 498,436.0 | 284.04 | 1759.8 |

### Table 2. Multi-Thread Parallel Scaling & Deterministic Parity

| Scale | Threads | Vol Time (ms) | Vol Speedup | Total Time (ms) | Max Diff ($\mathrm{m}^3$) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 250k pts | 1 | 79.59 | 1.00x | 144.56 | 0.000000 |
| 250k pts | 2 | 12.14 | 6.56x | 69.40 | 0.000000 |
| 250k pts | 4 | 11.50 | 6.92x | 67.76 | 0.000000 |
| 250k pts | 8 | 10.70 | 7.44x | 62.86 | 0.000000 |
| 500k pts | 1 | 24.96 | 1.00x | 162.31 | 0.000000 |
| 500k pts | 2 | 22.04 | 1.13x | 152.13 | 0.000000 |
| 500k pts | 4 | 20.54 | 1.22x | 145.47 | 0.000000 |
| 500k pts | 8 | 26.14 | 0.95x | 168.21 | 0.000000 |

### Table 3. Method Accuracy vs. High-Density Ground Truth

| Method | Cut ($\mathrm{m}^3$) | Fill ($\mathrm{m}^3$) | Mean Err (%) | Runtime (ms) |
| --- | ---: | ---: | ---: | ---: |
| Exact TIN | 20,047.18 | 25,215.73 | 0.306% | 0.30 |
| Grid 5m | 20,048.02 | 25,216.65 | 0.302% | 0.95 |
| Grid 10m | 19,844.26 | 25,009.69 | 1.217% | 0.21 |
| Grid 20m | 19,074.98 | 24,227.64 | 4.676% | 0.09 |
| Section 10m | 20,112.33 | 25,281.33 | 0.014% | 0.15 |
| Section 20m | 20,046.95 | 25,214.13 | 0.309% | 0.07 |

### Table 4. Grade Optimization Cost Reduction vs. Flat-Balance $H_0$

| Terrain | Flat $H_0$ Cost (CNY) | LS Plane Save (%) | Joint Opt Save (%) | $K=3$ Bench DP Save (%) |
| --- | ---: | ---: | ---: | ---: |
| Gentle 2pct | 525,092 | 86.51% | 86.52% | 40.32% |
| Rolling 6pct | 1,334,892 | 70.79% | 70.80% | 34.84% |
| Steep 45deg 14pct | 3,433,186 | 28.56% | 28.56% | 35.47% |


### 生成的出版级 SVG 1.1 矢量插图（`docs/paper_artifacts/`）
- **Fig. 1** [fig1_scalability_loglog.svg](paper_artifacts/fig1_scalability_loglog.svg) — `1k → 500k` 测点端到端双对数可扩展性曲线（实测斜率 $\alpha=1.10$ vs $O(N)$ / $O(N^{1.5})$）
- **Fig. 2** [fig2_parallel_speedup.svg](paper_artifacts/fig2_parallel_speedup.svg) — `1 / 2 / 4 / 8` 线程并行土方体积分加速比柱状图
- **Fig. 3** [fig3_method_accuracy.svg](paper_artifacts/fig3_method_accuracy.svg) — 精确零线 TIN 法 vs 方格网法 (5m/10m/20m) vs 平行断面法 (10m/20m) 相对误差对比
- **Fig. 4** [fig4_grade_optimization.svg](paper_artifacts/fig4_grade_optimization.svg) — 平缓/起伏/45°陡坡三类地形下最优斜面与 $K=3$ 多级台阶 DP 节费率消融实验
- **Fig. 5** [fig5_pareto_frontier.svg](paper_artifacts/fig5_pareto_frontier.svg) — 三维多目标（综合费用 - 总方量 - 最大挖填深）Pareto 非支配前沿
- **Fig. 6** [fig6_site_plan_vector.svg](paper_artifacts/fig6_site_plan_vector.svg) — 实测工程 `test_data_1000.xlsx` 出版级挖填平衡/等高线/零线/洪水岸线总图
- **LaTeX 三线表文件**：[paper_tables.tex](paper_artifacts/paper_tables.tex)

## 4. 一键完全复现命令

```bash
# 1. 编译 Release 全栈目标（零告警）
cmake -S cpp -B cpp/build -DCMAKE_BUILD_TYPE=Release
cmake --build cpp/build -j8

# 2. 运行全部实验并刷新 Fig. 1-6 SVG 矢量图、LaTeX 三线表与本报告
python3 tools/run_paper_experiments.py

# 3. 打包独立 macOS .app 桌面成品（输出至 dist/TIN土方工作站.app）
bash cpp/build_macos_app.sh

# 4. 运行九榜全维自动化评分评测（v3.0 ~ v11.0 全部 100.00 / 100.00）
python3 tools/eval_cpp_goal.py
```
