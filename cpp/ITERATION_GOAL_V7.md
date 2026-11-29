# TIN-CASS-BIM v7.0 数字孪生与绿色工程工作站迭代目标规范（100 分制）

## 北极星量化目标（Target >= 96.00 / 100.00，同时保持 v3.0 / v4.0 / v5.0 / v6.0 四榜均 100.00）

围绕「BIM/GIS 双向互通 + 雨洪排洪与绿色碳排放工程核算 + 十万点级超大规模空间引擎 + 南方CASS 数字孪生桌面工作站体验」，通过 `python3 tools/eval_cpp_goal.py` 自动构建、CTest 全测及基准实测输出第 5 张量化评分卡：

### 1. BIM / GIS 双向无损互通与 glTF 2.0 导出（25 分 `bim_gis_bidirectional`）
- **9 分** — **LandXML 1.2** 双向闭环（`export_landxml_12` + `import_landxml_12`）：无依赖解析 `<Surface>` / `<P id>` / `<F>`，点号、面片与三维坐标往返误差 `< 1e-3 m`。
- **8 分** — **Esri ASCII DEM (`.asc`)** 栅格高程导出与重采样回读（`export_dem_asc` + `import_dem_asc`）：结合 `TriangleSpatialIndex` 规则栅格化并支持 `NODATA` 跳过，斜坡往返高程精度 `< 1e-2 m`。
- **8 分** — 标准 **Binary glTF 2.0 (`.glb`)** 三维实景模型原生导出（`export_glb_mesh`）：生成 Y-up 右手系 `POSITION` + `NORMAL` + `COLOR_0` 挖填/高程着色二进制网格，严格符合 `0x46546C67` v2 规范。

### 2. 流域排洪水力设计与借弃土绿色碳核算（25 分 `hydrology_carbon_eng`）
- **13 分** — **TIN 流域汇水 + Rational 洪峰流量 + Manning 梯形边沟/标准圆管涵洞尺寸设计**（`compute_watershed_stormwater`）：按共享边最陡下坡拓扑追踪汇水盆地与前 5 大出水口，计算 Kirpich 汇流历时 `tc`、设计暴雨洪峰 `Qp`、梯形边沟底宽/水深与标准管径 `DN`（400–2000 mm），求解耗时 **`<= 20.0 ms`** 且满足暴雨强度/径流系数单调物理一致性。
- **12 分** — **多阶段借弃土平衡与施工柴油/碳排全周期核算**（`compute_carbon_and_borrow_balance`）：关联松散/压实系数核算场内回用方量 `internal_reuse`、场外借方 `external_borrow`、场外弃方 `external_spoil`，细分挖装/场内调配/外运/碾压柴油消耗 `diesel_l` 与二氧化碳当量 `tCO2e`（满足质量守恒与运距单调性）。

### 3. 十万点级全流程引擎与 `O(1)` 测点捕捉索引（20 分 `mega_scale_perf`）
- **10 分** — `O(1)` CSR **`PointSpatialIndex`** 对象捕捉加速器（`nearest_within`）：50,176 测点规模 OSNAP 点捕捉与暴力最近邻结果完全一致，实测提速 **`>= 20.0 倍`**，并协同 2D 画布视锥裁剪实现十万点级流畅交互。
- **10 分** — **100,489 测点（317×317 规则网格，200,344 个三角面）真实全流程** `add_points + run_full_calculation` 耗时 **`<= 200.0 ms`**。

### 4. 南方 CASS v7.0 数字孪生工作站 UI/UX（20 分 `workstation_v7_ux`）
- **8 分** — 保持 v6 UI 基线全部通过（CTest Pass + 7 标签页 + 工业 CAD 石墨灰主题 + Geo-Strata/Bishop + 3D 视口拾取 + 无头回归通过）。
- **12 分** — Tab 6 集成排洪边沟水力断面与碳排 ESG 分解可视化、菜单支持 LandXML/DEM 导入与 GLB/DEM 导出、HTML 决策报告升级纳入岩土/边坡/排洪/碳排卡片、CLI 扩展 `--stormwater` / `--carbon` 与 `.glb` / `.asc` 输出，并在无头回归中验证有效（`ui_has_v7_features = true`）。

### 5. 工程质量与 v7 递归迭代规范（10 分 `engineering_audit_v7`）
- **4 分** — 项目源码与测试零编译器警告（`warnings == 0`）。
- **3 分** — 跨平台 CMake 构建与 `ITERATION_GOAL_V7.md` 就绪。
- **3 分** — `docs/cpp_iteration_log.md` 累计记录 `>= 3` 轮实测可复现的 `v7.x.y` 迭代历程。
