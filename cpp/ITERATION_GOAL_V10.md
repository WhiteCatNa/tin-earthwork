# TIN-CASS-APEX v10.0 百万面片引擎加速与洪水/分期/钻孔工作站迭代目标规范（100 分制）

## 北极星量化目标（Target >= 96.00 / 100.00，同时保持 v3.0 ~ v9.0 七榜均 100.00）

围绕「50 万点/百万三角面端到端高并发引擎 + O(N log N) 快速外轮廓提取 + 3D/2D 洪水淹没风险分析 + 施工分期 S 曲线排产 + 地质钻孔 IDW 三维基岩面与爆破算量」，通过 `python3 tools/eval_cpp_goal.py` 自动构建、CTest 全测及基准实测输出第 8 张量化评分卡：

### 1. 百万面片级核心引擎加速与 O(N log N) 外轮廓提取（25 分 `apex_perf_engine`）
- **13 分** — **50 万测点（707×707 = 499,849 点，996,872 三角面）真全流程算量压测**：引入 `TinSurface` 延迟 CSR 网格构建与 `classify` / `calculate_volumes` 8 线程并发加速，`add_points + run_full_calculation` 全流程耗时 **`<= 420.0 ms`**（`tin_500k_total_ms`）。
- **12 分** — **O(N log N) 快速凹包外轮廓提取**：将测点去重与邻接表构建改造为空间哈希网格 + 扁平排序配对，20,164 点（142×142）`outline_from_points` 耗时 **`<= 35.0 ms`**（`outline_20k_ok && outline_20k_ms <= 35.0`）。

### 2. 洪水淹没风险、分期施工 S 曲线与钻孔 IDW 三维基岩（25 分 `flood_phasing_borehole`）
- **8 分** — **洪水淹没演进、海岸线提取与四级水深风险统计**（`compute_flood_simulation`）：耗时 **`<= 10.0 ms`**。
- **8 分** — **主轴分区施工计划、累计方量 S 曲线与现金流排产**（`compute_earthwork_phasing`）：耗时 **`<= 10.0 ms`**。
- **9 分** — **地质钻孔 3D IDW 基岩覆盖层插值与爆破钻孔核算**（`compute_borehole_bedrock_volumes`）：耗时 **`<= 15.0 ms`**。

### 3. 3D 透明洪水面、2D 淹没叠层、23 节 HTML 报告与 CLI v10（20 分 `apex_3d_2d_io`）
- **10 分** — **3D 视口透明洪水淹没水面/岸线渲染与 2D 洪水淹没图元叠加**（`has_v10_3d_flood_and_2d = true`）。
- **10 分** — **`export_phasing_csv` UTF-8 BOM 导出、HTML 报告升级至第 21–23 节及 CLI `--flood`/`--phasing`/`--borehole`/`phasing.csv`**（`has_phasing_csv_and_html23 = true`）。

### 4. 南方 CASS v10.0 工业工作站 UI/UX（20 分 `workstation_v10_ux`）
- **8 分** — 保持 v9 UI 基线全部通过（CTest Pass + 7 标签页 + 管沟/进度/料堆/视域光伏与无头回归通过）。
- **12 分** — Tab 6 新增洪水风险堆叠条与水位调节、分期柱状图与累计 S 曲线 DrawList 悬停探针、钻孔 IDW 爆破面板及菜单/命令集成，无头回归验证通过（`ui_has_v10_features = true`）。

### 5. 工程质量与 v10 递归迭代规范（10 分 `engineering_audit_v10`）
- **4 分** — 项目源码与测试零编译器警告（`warnings == 0`）。
- **3 分** — 跨平台 CMake 构建与 `ITERATION_GOAL_V10.md` 就绪。
- **3 分** — `docs/cpp_iteration_log.md` 累计记录 `>= 3` 轮实测可复现的 `v10.x.y` 迭代历程。
