# TIN-CASS-SCHOLAR v11.0 成品化与论文级可复现工程规范（100 分制）

## 北极星量化目标（Target >= 96.00 / 100.00，同时守护 v3.0 ~ v10.0 八榜均 100.00）

围绕「自适应 FMA Double-Double 精确几何谓词 + 多线程可控强扩展算量 + 论文出版级矢量图 (SVG 1.1) 与 CLI `--paper-bench` + 独立 macOS `.app` 成品打包与全栈可复现实验包」，通过 `python3 tools/eval_cpp_goal.py` 自动构建、CTest 全测及基准实测输出第 9 张量化评分卡：

### 1. 自适应精确几何谓词与多线程强扩展内核（25 分 `robust_predicates_threads`）
- **13 分** — **Double-Double 自适应几何谓词**：`robust_orient2d` / `robust_incircle_ccw` 在 Shewchuk 误差界快速过滤基础上采用 FMA 106-bit 补偿精确算术，在 7-8 位 CGCS2000 大坐标近共线/近共圆微扰下 `100%` 给出严格正确符号。
- **12 分** — **多线程可控强扩展与比特一致性**：支持 `set_num_threads(N)` 显式控核，`1` 线程与 `4` 线程在相同算例下输出完全一致的挖填方量（误差 `< 1e-6 m³`）。

### 2. 论文出版级矢量出图 (SVG 1.1) 与批处理基准 CLI（25 分 `publication_svg_cli`）
- **15 分** — **`export_publication_svg` 论文矢量图引擎**：输出白底、5×5 坐标网格与刻度、挖填连续渐变面片、加粗虚线零填挖线、等高线、可选洪水岸线/调配流向/多级台阶线、连续色标、指北针与比例尺的自包含 SVG 1.1 总图。
- **10 分** — **CLI `--svg` 与 `--paper-bench`**：`tin_earthwork_cli` 支持一键生成可复现实验 JSON 与论文总图矢量图，全套无头冒烟通过。

### 3. 可复现实验脚本、Fig.1–6 矢量插图、LaTeX 三线表与技术参考报告（20 分 `paper_experiments_artifacts`）
- **10 分** — **`tools/run_paper_experiments.py` 与 `docs/paper_artifacts/` 齐备**：生成 `fig1_scalability_loglog.svg` ~ `fig6_site_plan_vector.svg`（共 6 幅出版级矢量图）及 `paper_tables.tex`（LaTeX `booktabs` 三线表）与 `paper_benchmark_data.json`。
- **10 分** — **论文技术参考报告（`docs/paper_technical_report.md`）**：涵盖系统 Mermaid 架构图、精确积分/Bishop/IDW 数学公式、实测汇总表与一键复现脚本指南。

### 4. 跨平台成品化交互与桌面打包（20 分 `product_polish_ux`）
- **8 分** — 保持 v10 UI 基线全部通过（CTest Pass + 7 标签页 + 洪水/分期/钻孔面板回归通过）。
- **12 分** — 统一版本号 `TIN_CASS_VERSION_STR = "11.0.0"`、修复 macOS 菜单退出、新增 `EXP_SVG` 与示例场景 6–7（盆地洪水/分期 S 曲线、市政管沟/钻孔 IDW）、提供 `cpp/build_macos_app.sh` 桌面成品打包脚本并通过无头回归（`ui_has_v11_features = true`）。

### 5. 工程质量与 v11 递归迭代规范（10 分 `engineering_audit_v11`）
- **4 分** — 项目源码与测试零编译器警告（`warnings == 0`）。
- **3 分** — 跨平台 CMake 构建、`ITERATION_GOAL_V11.md` 与 `cpp/build_macos_app.sh` 就绪。
- **3 分** — `docs/cpp_iteration_log.md` 累计记录 `>= 2` 轮实测可复现的 `v11.x.y` 迭代历程。
