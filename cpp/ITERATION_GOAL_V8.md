# TIN-CASS-ULTRA v8.0 超大规模并行与测绘放样工作站迭代目标规范（100 分制）

## 北极星量化目标（Target >= 96.00 / 100.00，同时保持 v3.0 ~ v7.0 五榜均 100.00）

围绕「调蓄池库容-面积曲线 + 建筑场坪放坡平场 + Helmert 四参数大地坐标配准 + 全自动施工放样清单 + 多线程 25 万点并发引擎 + 3D 实时剖切面与地形阴影」，通过 `python3 tools/eval_cpp_goal.py` 自动构建、CTest 全测及基准实测输出第 6 张量化评分卡：

### 1. 调蓄池库容曲线与建筑场坪放坡平场（25 分 `civil_site_storage_eng`）
- **12 分** — **调蓄池水位-面积-库容曲线及逆向设计水位反演**（`compute_storage_curve`）：对每个 TIN 三角面片按三顶点高程分四档精确解析积分湿润面积与水体库容，并在 `0 ~ max_storage` 间以二分法 1e-3 级精度反演目标蓄水位 `target_water_level`，单次 21 级曲线+反演耗时 **`<= 15.0 ms`**。
- **13 分** — **建筑场坪放坡与零平衡正负零 (FFE) 自动优化**（`compute_building_pad_grading`）：沿给定建筑底盘多边形与挖/填放坡系数自动外推放坡坡脚环线 `daylight_ring`，精确联立核算场地内方量与坡面楔形方量并支持自动搜寻最小净挖填 FFE，耗时 **`<= 20.0 ms`**。

### 2. 大地测量 Helmert 四参数配准与施工放样成果表（25 分 `survey_geodesy_stakeout`）
- **12 分** — **闭式最小二乘二维 Helmert 四参数坐标转换**（`fit_helmert_4param` / `apply_helmert_point`）：精确求解平移 `(ΔX, ΔY)`、旋转角 `θ`、尺度因子 `s (ppm)` 与各控制点残差及 `RMSE`（理想合成变换复原误差 `< 1e-8`）。
- **13 分** — **施工放样清单自动提取与标准 CSV 成果导出**（`generate_stakeout_table` / `export_stakeout_csv`）：利用 `TriangleSpatialIndex` 从红线拐点、零填挖线与规则控制网生成带原地坪/设计标高/挖填指令的 `StakeoutTableResult`，导出带 UTF-8 BOM 的标准化放样表。

### 3. `std::thread` 并发算量、25 万点级架构与 3D 剖切/地貌阴影（20 分 `ultra_scale_parallel`）
- **12 分** — **多线程并发卷算与 250,000 测点（500×500，498,002 三角面）真全流程压测**：在 `triangles_.size() >= 16384` 时启用 `std::thread` 无锁确定性分片并行算量，25 万点全流程 `add_points + run_full_calculation` 耗时 **`<= 260.0 ms`**。
- **8 分** — **3D 视口 X/Y 实时剖切面、制图地貌阴影着色（Hillshade）与 25 万点自动 LOD 抽稀**（`has_3d_clip_and_hillshade = true`）。

### 4. 南方 CASS v8.0 工作站 UI/UX 与 CLI 全流程（20 分 `workstation_v8_ux`）
- **8 分** — 保持 v7 UI 基线全部通过（CTest Pass + 7 标签页 + 流域排洪/碳排 ESG + 无头回归通过）。
- **12 分** — Tab 6 新增库容水位双曲线交互图（含悬停水位可读探针）、建筑场坪放坡面板与放样/四参数工具，升级 HTML 报告第 14–16 节并扩展 CLI `--storage`/`--pad`/`--stakeout`/`stakeout.csv`，无头回归验证通过（`ui_has_v8_features = true`）。

### 5. 工程质量与 v8 递归迭代规范（10 分 `engineering_audit_v8`）
- **4 分** — 项目源码与测试零编译器警告（`warnings == 0`）。
- **3 分** — 跨平台 CMake 构建与 `ITERATION_GOAL_V8.md` 就绪。
- **3 分** — `docs/cpp_iteration_log.md` 累计记录 `>= 3` 轮实测可复现的 `v8.x.y` 迭代历程。
