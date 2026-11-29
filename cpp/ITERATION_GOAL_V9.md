# TIN-CASS-PRO v9.0 市政管沟、进度结算与三维空间分析迭代目标规范（100 分制）

## 北极星量化目标（Target >= 96.00 / 100.00，同时保持 v3.0 ~ v8.0 六榜均 100.00）

围绕「市政管沟开挖支护土方 + 两期实测进度结算与超挖审计 + 斜坡基底料堆测算 + 360° 通视视域与光伏场区坡向适建性」，通过 `python3 tools/eval_cpp_goal.py` 自动构建、CTest 全测及基准实测输出第 7 张量化评分卡：

### 1. 市政管沟土方与两期进度结算审计（25 分 `trench_progress_eng`）
- **12 分** — **市政管沟土方、垫层回填与深基坑支护识别**（`compute_pipe_trench`）：沿管线平面中线按指定步距插值原地坪高程并按坡度推算管内底与沟底标高，精确计算梯形断面开挖方量、管道及垫层置换方量、回填/弃方量，当开挖深度超支护阈值时自动切换直槽支护并统计双侧支护面积，耗时 **`<= 10.0 ms`**。
- **13 分** — **两期实测地形动态进度结算与超挖超填审计**（`compute_progress_audit`）：利用原地形与后期实测地形 `TINEarthworkCalculator` 在所有工程三角面内作 4 点对称积分，精确拆分计划/已完成/剩余/超挖/超填/应结算方量及完工百分比与阶段应付工程款，耗时 **`<= 25.0 ms`**。

### 2. 料堆体积测算与通视/光伏空间分析（25 分 `stockpile_viewshed_solar`）
- **12 分** — **斜坡基底料堆/渣土堆体体积与价值核算**（`compute_stockpile_volume`）：沿坡脚多边形插值原始地面并最小二乘拟合倾斜基底平面，采用四档零交界面精确棱柱积分计算堆体上方体积、表面积、峰值高度及吨位货值，耗时 **`<= 15.0 ms`**。
- **13 分** — **视线通视剖面、360° 视域覆盖与光伏坡向适建性评估**（`compute_line_of_sight` / `compute_viewshed_analysis` / `compute_solar_suitability`）：支持两点通视遮挡判断、72 方位极坐标扇环视域覆盖率积分以及全场地 8 方位坡向玫瑰统计、A–D 适建等级划分与可装机容量估算，耗时 **`<= 20.0 ms`**。

### 3. 2D 适建着色/专题叠层、20 节 HTML 报告与 CLI v9（20 分 `cad_v9_overlays_io`）
- **10 分** — **`export_trench_csv` UTF-8 BOM 管沟表、HTML 报告升级至第 17–20 节及 CLI `--trench`/`--progress`/`--stockpile`/`--solar`**（`has_trench_csv_and_html20 = true`）。
- **10 分** — **2D CAD 画布新增 `MapShadingMode::SolarSuitability` 光伏适建着色与管沟/料堆/视域专题叠加渲染**（`has_v9_2d_overlays = true`）。

### 4. 南方 CASS v9.0 工作站 UI/UX 与交互可视化（20 分 `workstation_v9_ux`）
- **8 分** — 保持 v8 UI 基线全部通过（CTest Pass + 7 标签页 + 调蓄/场坪/放样/四参数与无头回归通过）。
- **12 分** — Tab 6 新增 4 组交互工程面板（含 ImGui DrawList 管沟纵断面图与悬停探针、两期进度与超挖警示条、料堆容重货值面板、8 方位坡向玫瑰极坐标图与悬停明细）、6 条 CAD/NL 命令与菜单导出，无头回归验证通过（`ui_has_v9_features = true`）。

### 5. 工程质量与 v9 递归迭代规范（10 分 `engineering_audit_v9`）
- **4 分** — 项目源码与测试零编译器警告（`warnings == 0`）。
- **3 分** — 跨平台 CMake 构建与 `ITERATION_GOAL_V9.md` 就绪。
- **3 分** — `docs/cpp_iteration_log.md` 累计记录 `>= 3` 轮实测可复现的 `v9.x.y` 迭代历程。
