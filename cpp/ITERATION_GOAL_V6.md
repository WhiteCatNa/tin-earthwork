# TIN-CASS-ENG v6.0 工业级工程工作站迭代目标规范（100 分制）

## 北极星量化目标（Target >= 96.00 / 100.00，同时保持 v3.0 / v4.0 / v5.0 三榜均 100.00）

围绕「全岩土工程算量 + 边坡安全校验 + BIM/3D 工业互通 + 万点/五万点超大规模实时交互 + 南方CASS工业制图工作站体验」，通过 `python3 tools/eval_cpp_goal.py` 自动构建、CTest 全测及基准实测输出第 4 张量化评分卡：

### 1. 岩土分层算量与边坡稳定分析（25 分 `subgrade_geology_3d`）
- **12 分** — 多岩土层精确体积积分与分类造价统计（`compute_geological_strata_volumes`）：按深度区间解析积分各岩土层自然方、松散方与岩石占比，`sum(natural_volume_m3)` 与 TIN 总挖方 `total_cut` 相对/绝对误差 `< 1e-3 m³`。
- **13 分** — Bishop 简化圆弧条分法边坡稳定分析（`compute_slope_stability_bishop`）：自动搜索最危险圆弧滑裂面，输出最小安全系数 `Fs_min`、滑弧圆心/半径/入出口、条块分解结果；满足粘聚力/放坡缓坡率单调增强、孔隙水压力 `r_u` 单调衰减的岩土力学一致性，求解耗时 `< 20 ms`。

### 2. BIM / 3D 网格工业级互通与三维交互检视（25 分 `bim_cad_3d_interchange`）
- **8 分** — 标准 **LandXML 1.2** 地形曲面与三角网导出（`export_landxml_12`，含 `<CgPoints>` 与 `<Faces>`，可直接对接 Civil 3D / InfraWorks / 南方 CASS BIM）。
- **8 分** — **Wavefront OBJ** 三维地形曲面（`export_obj_mesh`）与 **Binary STL** 封闭实体 3D 打印网格（`export_stl_binary`）无依赖原生导出。
- **9 分** — 3D 视口支持 **鼠标悬停三角面实时拾取与工程浮窗**（`has_3d_hover`）及调配/廊道/基坑三维实体叠绘。

### 3. 空间网格加速与 50,000 点规模压测（20 分 `spatial_perf_scale`）
- **10 分** — 均匀网格 `TriangleSpatialIndex` 定位器：与暴力遍历三角网结果完全一致，大规模（≥ 5,000 面）查询较线性扫描提速 **>= 10.0 倍**（支持 2D CAD 零卡顿全图元悬停检视）。
- **10 分** — **50,176 测点（224×224 规模，~100,000 三角面）** 全量 Delaunay 构网 + 体积算量耗时 **`< 80.0 ms`**。

### 4. 南方 CASS v6 工业制图工作站 UI/UX（20 分 `workstation_v6_ux`）
- **8 分** — 保持 v5 UI 基线全部通过（CTest Pass + 7 标签页 + Bruckner 曲线 + 4 色调模式 + 无头回归通过）。
- **12 分** — 岩土分层造价交互面板、Bishop 圆弧滑面可视化剖面图、LandXML/OBJ/STL 菜单及 CLI 命令在无头回归与基准测试中全部验证有效（`ui_has_v6_features = true`）。

### 5. 工程质量与 v6 递归迭代规范（10 分 `engineering_audit_v6`）
- **4 分** — 项目源码与测试零编译器警告（`warnings == 0`）。
- **3 分** — 跨平台 CMake 构建（`tin_earthwork_cass` / `tin_earthwork_cli` / CTest 全通）与 `ITERATION_GOAL_V6.md` 就绪。
- **3 分** — `docs/cpp_iteration_log.md` 累计记录 `>= 3` 轮实测可复现的 `v6.x.y` 迭代历程。
