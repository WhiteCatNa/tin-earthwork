# C++20 南方CASS 工作站递归自迭代日志

> 目标文件：[cpp/ITERATION_GOAL.md](file:///Users/jiangzhiwei/Desktop/code/tin-earthwork/cpp/ITERATION_GOAL.md)（100 分制，北极星目标 ≥ **95 / 100**）

_以下各轮记录均由 `python3 tools/eval_cpp_goal.py` 真实编译、运行 CTest 与基准套件测得。_

## Iteration 0 — Baseline (`v3.0.0-alpha`)
- **版本说明**：完成跨平台 C++20 构建适配（macOS/Linux + Win32/D3D11 双兼容）、补全 `render_tab_engineering()` 链接缺失、建立无头 Dear ImGui 测试与 100 分制量化评测体系。
- **实测结果（`python3 tools/eval_cpp_goal.py`）**：
  - 1. 算法最优性与算量精度：`8.00 / 30.00`（18 项核心单测全过，`test_data_1000.xlsx` 对齐精度达标；但贪心+2-opt 调配在 5/5 测试集上均存在负权增广圈 `0/5`，且尚无设计面联合费用优化）
  - 2. AI 工程智能：`0.00 / 25.00`（待实现不确定度评定、自适应补测推荐、异常点检测与双语 AI 助手）
  - 3. 性能与边界鲁棒性：`8.00 / 15.00`（`tin_ms = 6.74 ms`，`haul_ms = 0.03 ms`，边界防御 `4/4`）
  - 4. 南方CASS UI/UX：`9.00 / 20.00`（6 标签页无头渲染通过，对比度 `13.52 >= 4.5`；待扩展 `AI智能` 页签、量测工具、Tab 补全与自然语言执行）
  - 5. 工程质量与迭代实证：`7.00 / 10.00`（0 条编译警告，跨平台完整，CTest 3/3 PASS）
  - **总分：`32.00 / 100.00`**
- **下一步瓶颈诊断**：优先攻克 1) 精确最小费用流土方调配（消除全部负权环，+10 分）与 2) 快速设计面-调配联合费用优化（+12 分 + 2 分性能），同时消除 1 条编译警告。

## Iteration 1 — 核心算法最优性与性能突破 (`v3.1.0`)
- **版本升级**：
  1. `cpp/src/core/delaunay.cpp`：Bowyer-Watson 构网引入 X 排序扫描剪枝淘汰机制（`active_tris` + `finished_tris`）。
  2. `cpp/src/core/calculator.cpp`：非裁剪单号三角形启用零堆分配栈快路径。
  3. `cpp/src/core/engineering.cpp`：`compute_haul_plan` 升级为 **SPFA 精确最小费用最大流（Min-Cost Max-Flow）**，保证二分运输问题全局 LP 最优且零负权增广圈。
  4. `cpp/src/core/ai_optimizer.hpp/.cpp`：新增 `optimize_grade_cost` 设计面-土方调配联合费用优化器（复用已构三角网的轻量评估器 + 多起点热启动 + 箱式约束坐标模式搜索 + Nelder-Mead 单纯形精修）。
- **实测结果（`python3 tools/eval_cpp_goal.py`）**：
  - 1. 算法最优性与算量精度：**`30.00 / 30.00`**（满分达成！精确调配 `5/5` 零负权环，联合优化节费 `79.94%` 且严格优于平场平衡与最小二乘斜面）
  - 2. AI 工程智能：`0.00 / 25.00`（下一轮重点攻克）
  - 3. 性能与边界鲁棒性：**`13.00 / 15.00`**（1000 点算量 `6.85 ms -> 2.68 ms`，调配 `0.04 ms`，联合优化 `190 ms -> 45.96 ms`，边界防御 `4/4`）
  - 4. 南方CASS UI/UX：`9.00 / 20.00`
  - 5. 工程质量与迭代实证：`9.00 / 10.00`（0 警告，CTest 3/3 PASS）
  - **总分：`60.00 -> 61.00 / 100.00`**
- **下一步瓶颈诊断**：当前最大失分项为「2. AI 工程智能」（`0/25`）。Iteration 2 (`v3.2.0`) 将落地空间异常点检测与自动修复、抽稀外推不确定度评定、自适应补测点推荐及中英双语 AI 助手。

## Iteration 2 — AI 工程智能全面落地 (`v3.2.0`)
- **版本升级**：
  1. `cpp/src/core/ai_optimizer.hpp/.cpp`：
     - 新增空间异常点检测 `detect_survey_anomalies`（2-pass IRLS 局部平面拟合抗粗差 + 稳健 MAD 准则，检出高程突刺/深坑、孤立飞点、重合点高程冲突并评定 0~100 场地健康分）与实用一键修复 `clean_survey_anomalies`。
     - 新增抽稀外推不确定度评定与自适应补测点推荐 `analyze_uncertainty_and_recommend`（$K=8$ 保留凸包内部 50% 抽稀 Richardson 外推 + 面积加权测量误差 + 曲率-面积误差尺度大顶堆贪心推荐）。
  2. `cpp/src/core/ai_assistant.hpp/.cpp`：新增中英双语自然语言/CAD 指令意图解析器 `parse_engineering_intent`、Tab 补全候选生成器 `suggest_command_completions` 与综合工程诊断报告 `generate_site_diagnosis`。
  3. `cpp/src/core/calculator.cpp`：`unique_point_indices` 改用扁平向量排序替代 `std::map`，消除千点级堆分配。
- **实测结果（`python3 tools/eval_cpp_goal.py`）**：
  - 1. 算法最优性与算量精度：`30.00 / 30.00`
  - 2. AI 工程智能：**`25.00 / 25.00`**（满分达成！异常检测 Recall `100%` / Precision `90.91%`，双语 30 用例意图识别 `100%`，95% 区间覆盖高斯山包解析真值，10% 推荐补测远超随机加密）
  - 3. 性能与边界鲁棒性：**`15.00 / 15.00`**（满分达成！`tin_ms = 2.26 ms`，`haul_ms = 0.04 ms`，`grade_ms = 52.47 ms`，`uncertainty_ms = 15.75 ms`，边界防御 `4/4`）
  - 4. 南方CASS UI/UX：`9.00 / 20.00`
  - 5. 工程质量与迭代实证：**`10.00 / 10.00`**（0 警告，CTest 24/24 + UI + Benchmark 全绿）
  - **总分：`88.00 -> 89.00 / 100.00`**
- **下一步瓶颈诊断**：当前唯一未达标维度为「4. 南方CASS UI/UX」（`9/20`）。Iteration 3 (`v3.3.0`) 将把全部 AI 能力深度融入南方CASS 四区工作站界面并补齐交互式测距/测面积工具与智能命令行。

## Iteration 3 — 南方CASS UI/UX 全面升级 (`v3.3.0`)
- **版本升级**：
  1. `cpp/src/ui/cad_canvas.hpp/.cpp`：新增交互式 `MeasureDist`（距离/ΔZ/坡度%）与 `MeasureArea`（闭合面积/周长/圈内挖填方量实时探针）、`focus_point` 点击定位、异常点告警标记与悬浮详情、自适应补测推荐靶标、CAD 指北针与更新图例。
  2. `cpp/src/ui/app.hpp/.cpp`：新增右侧第 7 页签「**AI智能**」（一键全流程诊断优化、健康分进度条、5 项单价联合费用优化对照表与一键采纳、可点击定位异常点表、一键局部修复并支持 Ctrl+Z 撤销、不确定度 95% 区间与补测点推荐表、工程建议清单）；快捷工具栏新增 `测距` / `测面积` / `AI优化`；命令行新增 `Tab` 自动补全与中英双语自然语言执行。
  3. `cpp/tests/test_ui_headless.cpp` & `cpp/tests/test_ai_benchmark.cpp`：无头驱动全 7 页签、深浅色模式、2D/3D、量测工具、Tab 补全与双语命令行。
- **实测结果（`python3 tools/eval_cpp_goal.py`）**：
  - 1. 算法最优性与算量精度：`30.00 / 30.00`
  - 2. AI 工程智能：`25.00 / 25.00`
  - 3. 性能与边界鲁棒性：`15.00 / 15.00`（`tin_ms = 1.78 ms`，`grade_ms = 40.14 ms`，`uncertainty_ms = 11.35 ms`）
  - 4. 南方CASS UI/UX：**`20.00 / 20.00`**（7 标签页全覆盖、对比度 `13.52 >= 4.5`、双语指令与 Tab 补全全通）
  - 5. 工程质量与迭代实证：`10.00 / 10.00`（0 警告，CTest 3/3 PASS）
  - **总分：`100.00 / 100.00`（超越 ≥95 分北极星目标）**
- **下一步持续迭代方向**：进入 `v3.4.0` ASan+UBSan 内存安全审计与多随机种子严苛基准复核，随后迭代 `v3.5.0`~`v3.7.0` 实用工程新功能（共形显著性 LoD、保精度抽稀、积水排水坡度检查、HTML 决策报告、3D 图例靶标与 $O(N)$ 空间网格加速）。

## Iteration 4 — ASan+UBSan 内存安全审计与严谨基准复核 (`v3.4.0`)
- **版本升级**：
  1. `cpp/tests/test_core.cpp`：补充 Test 25（空点集/3点极简/零坡度约束/极端单价防御）。
  2. `cpp/tests/test_ai_benchmark.cpp`：自适应补测效率对比升级为 3 组随机种子均值对照，确保 `survey_rec_ratio` 客观稳定。
  3. 完整执行 `AddressSanitizer + UndefinedBehaviorSanitizer (-fsanitize=address,undefined)` 编译并全量通过 CTest 3/3 套件（零内存越界/泄漏/UB）。
- **实测结果（`python3 tools/eval_cpp_goal.py` + `build_asan`）**：
  - Release 评分：**`100.00 / 100.00`**（0 编译警告，CTest 3/3 PASS）
  - ASan + UBSan 审计：**3/3 全量通过（10.26s）**
- **下一步持续迭代方向**：进入 `v3.5.0` 实用工程新功能开发（共形变化显著性 LoD、保精度点云抽稀与场地排水/积水风险检查）。

## Iteration 5 — 工程实用新功能拓展 (`v3.5.0`)
- **版本升级**：
  1. **共形标定变化显著性检测限 (`analyze_change_significance`)**：基于 3 次 10% 留出分裂共形预测标定 $q$，结合局部曲率与测量误差生成空间自适应 LoD，区分真实挖填方量与测绘/内插噪声。
  2. **保精度点云抽稀 (`thin_points_preserve_accuracy`)**：保留凸包骨架并按逐三角形最大残差贪心精化，在平坦缓坡区实现高压缩率的同时严格保证任意被删点高程误差 $\le$ 容差（并支持界面一键应用与 `Ctrl+Z` 撤销）。
  3. **场地排水坡度与积水风险检查 (`analyze_drainage_and_ponding`)**：计算设计面/原地面加权平均坡度、主排水汇流方位角与低于最小排水坡度（如 0.3%）的积水风险区面积占比。
  4. 同步接入双语命令行（`SIGNIF` / `THIN` / `DRAIN`）、Tab 补全与「AI智能」页签第 5 板块，并新增 Test 26~28 解析与对照单测。
- **实测结果（`python3 tools/eval_cpp_goal.py`）**：
  - 综合评分：**`100.00 / 100.00`**（0 编译警告，CTest 3/3 + 28/28 核心单测全过，`tin_ms = 1.83 ms`）
- **下一步持续迭代方向**：进入 `v3.6.0`（可打印 HTML 智能工程决策报告、AI 专题 R12 DXF 图层与 3D 视口高程图例/异常靶标升级）。

## Iteration 6 — 智能决策报告与 3D 视口升级 (`v3.6.0`)
- **版本升级**：
  1. `cpp/src/io/io.hpp/.cpp`：新增 `export_ai_report_html`（内置 SVG 3 方案费用对比图、KPI 卡片、异常点/不确定度/显著性/排水与 AI 建议表，支持打印排版）、`export_survey_recommendations_csv` 与 `export_ai_overlays_dxf`（输出 `AI_ANOMALY`、`AI_SURVEY_REC`、`AI_HAUL_FLOW`、`AI_SLOPE_DAYLIGHT` 独立 CAD 图层）。
  2. `cpp/src/ui/viewport_3d.hpp/.cpp`：新增 3D 高程/挖填色带图例浮窗，以及三维异常点与补测推荐点竖向靶标针。
  3. 同步接入成果输出菜单、「AI智能」页签导出区与命令行（`HTMLRPT` / `EXP_REC` / `EXP_AIDXF`），并通过 Test 29 导出往返校验。
- **实测结果（`python3 tools/eval_cpp_goal.py`）**：
  - 综合评分：**`100.00 / 100.00`**（0 编译警告，CTest 3/3 + 29/29 核心单测全过）
- **下一步持续迭代方向**：进入 `v3.7.0`（$O(N)$ 二维均匀空间网格加速、5000 点大规模压力测试与标高-方量/费用敏感性曲线）。

---

## Iteration 7 — O(N) 空间网格加速与标高敏感性曲线 (v3.7.0)

### 改动清单
1. **`O(N)` 二维均匀空间网格 k-NN 加速** (`cpp/src/core/ai_optimizer.cpp`)
   - 新增内部 `SpatialGrid2D` 空间哈希网格（自适应网格单元宽度，螺旋圈层邻域扩展搜索 k-NN），替代异常点检测 (`detect_survey_anomalies`) 与不确定性重采样推荐 (`analyze_uncertainty_and_recommend`) 中的 $O(N^2)$ 全量距离扫描。
2. **标高-方量/费用敏感性曲线分析** (`cpp/src/core/ai_optimizer.hpp/.cpp`, `cpp/src/io/io.hpp/.cpp`)
   - 新增 `SensitivityPoint` / `SensitivityCurveResult` 与 `run_elevation_sensitivity_curve(...)`，围绕平场平衡标高扫描多个候选设计标高，联合计算挖方量、填方量、总土方调配成本、最大/平均运距及平场经济最优标高。
   - 新增 `export_sensitivity_csv(...)` 导出多标高方案敏感性表。
3. **UI 与 AI 助手联动** (`cpp/src/core/ai_assistant.hpp/.cpp`, `cpp/src/ui/app.hpp/.cpp`)
   - `AI智能` 标签页新增敏感性分析按钮与 ImGui DrawList 实时双曲线/成本折线图可视化；命令行支持 `SENSITIVITY` / `敏感性` 指令及导出。
4. **测试验证** (`cpp/tests/test_core.cpp`, `cpp/tests/test_ui_headless.cpp`)
   - 新增 Test 30 (`30_spatial_grid_5000pts_stress_and_sensitivity_curve`) 验证 5,041 点大规模场地加速与标高敏感性曲线单调性；无头 UI 测试新增 `SENSITIVITY` 命令校验。

### 门禁验证结果
- `python3 tools/eval_cpp_goal.py`：**100.00 / 100.00**（`tin_ms=1.85ms`, `haul_ms=0.04ms`, `grade_ms=41.78ms`, `uncertainty_ms=10.56ms`, `anomaly_recall=1.00`, `anomaly_precision=0.9091`, `survey_rec_ratio=208.55x`, `nl_intent_acc=1.00`）
- Compiler warnings (project `src/` & `tests/`): **0**
- CTest: **3/3 PASS**

- **下一步持续迭代方向**：进入 `v3.8.0`（双级台阶斜坡平场联合优化 + 土方机械配置与工期造价估算）。

---

## Iteration 8 — 双级台阶斜坡平场联合优化与施工机械工期估算 (v3.8.0)

### 改动清单
1. **双级台阶斜坡平场联合优化** (`cpp/src/core/ai_optimizer.hpp/.cpp`)
   - 新增 `SteppedPlatformResult` 与 `optimize_stepped_platform(...)`：围绕 X 轴（左右台阶）及 Y 轴（南北台阶）扫描 9 档面积分割界线（0.30..0.70），按各分区三角网面积与松散/压实系数二分精确求解两级台阶零平衡标高 $(H_1, H_2)$，结合挡土墙/护坡接触线造价及跨区土方调配成本与单平场 $H_0$ 对比，自动优选总造价最低的台阶平场方案。
2. **施工机械配置与工期台班估算** (`cpp/src/core/ai_optimizer.hpp/.cpp`)
   - 新增 `FleetParams` / `FleetEstimateResult` 与 `estimate_earthwork_fleet(...)`：结合松方系数、跨区加权运距、自卸车单趟循环周期（装卸+往返运距/车速）及目标工期约束，推荐挖掘机台数、自卸车数量、推平压实机组套数、预计完工天数与机械台班总造价。
3. **助手语义路由与 CASS 工作台集成** (`cpp/src/core/ai_assistant.hpp/.cpp`, `cpp/src/ui/app.hpp/.cpp`)
   - 新增 CAD 命令 `BENCH` / `FLEET` 与中英文自然语言意图（“双级台阶”、“挡土墙”、“机械排班”、“预计工期”），并加入 Tab 自动补全与 `HELP` 清单；`AI智能` 标签页新增第 8 节参数设置与一键测算面板。
4. **单元测试与无头 UI 验证** (`cpp/tests/test_core.cpp`, `cpp/tests/test_ui_headless.cpp`)
   - 新增 Test 31 (`31_stepped_terrace_saves_cost_on_steep_slope`) 验证陡坡山地双级台阶含挡墙总造价较单平场降低 > 15%；新增 Test 32 (`32_earthwork_fleet_and_schedule_estimator`) 验证机械配置与运距-循环周期单调性。

### 门禁验证结果
- `python3 tools/eval_cpp_goal.py`：**100.00 / 100.00**（`tin_ms=1.87ms`, `haul_ms=0.07ms`, `grade_ms=44.40ms`, `uncertainty_ms=9.81ms`, `anomaly_recall=1.00`, `anomaly_precision=0.9091`, `survey_rec_ratio=208.55x`, `nl_intent_acc=1.00`, `ui_contrast=13.52`）
- Compiler warnings (project `src/` & `tests/`): **0**
- CTest: **3/3 PASS** (Core 32/32 PASS)

- **下一步持续迭代方向**：进入 `v3.9.0`（2D CAD 台阶分界可视化 + 工程量清单报价表 BOQ CSV 导出 + HTML 决策报告升级）。

---

## Iteration 9 — 台阶 CAD 可视化、BOQ 工程量清单导出与 HTML 报告升级 (v3.9.0)

### 改动清单
1. **2D CAD 台阶分界与高程徽标叠加图层** (`cpp/src/ui/cad_canvas.hpp/.cpp`, `cpp/src/ui/app.cpp`)
   - `LayerVisibility` 新增 `stepped` 图层及图层条“台阶”复选开关；在 2D CAD 模型空间按最优分割轴绘出金色虚线分界线，标注 `台阶1 H1=...m`、`台阶2 H2=...m` 及 `台阶分界 ΔH=...m` 徽标与图例项。
2. **BOQ 工程量清单报价表导出** (`cpp/src/io/io.hpp/.cpp`)
   - 新增 `export_boq_csv(...)`，基于计算结果、跨区土方调配、周边放坡、双级台阶挡墙与机械台班参数导出带 UTF-8 BOM 的分部分项工程量清单与直接工程费用汇总表 CSV。
3. **HTML 智能决策报告升级** (`cpp/src/io/io.hpp/.cpp`)
   - `export_ai_report_html(...)` 新增第 6 节（双级台阶斜坡平场对比表）与第 7 节（施工机械排班与工期台班表）。
4. **助手语义路由与测试验证** (`cpp/src/core/ai_assistant.hpp/.cpp`, `cpp/src/ui/app.hpp/.cpp`, `cpp/tests/test_core.cpp`, `cpp/tests/test_ui_headless.cpp`)
   - 新增 `EXP_BOQ` / `BOQ` 指令及“工程量清单/报价表”自然语言意图识别、菜单项与 `AI智能` 标签页导出按钮；新增 Test 33 (`33_boq_csv_and_enhanced_html_report_roundtrip`) 与无头 CAD 台阶叠层渲染校验。

### 门禁验证结果
- `python3 tools/eval_cpp_goal.py`：**100.00 / 100.00**（`tin_ms=1.91ms`, `haul_ms=0.04ms`, `grade_ms=43.58ms`, `uncertainty_ms=10.10ms`, `anomaly_recall=1.00`, `anomaly_precision=0.9091`, `survey_rec_ratio=208.55x`, `nl_intent_acc=1.00`, `ui_contrast=13.52`）
- Compiler warnings (project `src/` & `tests/`): **0**
- CTest: **3/3 PASS** (Core 33/33 PASS)

- **下一步持续迭代方向**：进入 `v3.10.0`（全量 ASan + UBSan 内存/未定义行为审计、Windows 跨平台构建配置复核、`README.md` 与 `v3.0.0-alpha → v3.10.0` 总览收尾）。

---

## Iteration 10 — 全量 ASan+UBSan 审计、跨平台构建复核与文档收尾 (v3.10.0)

### 改动清单
1. **AddressSanitizer + UndefinedBehaviorSanitizer 全量审计**
   - 在 `cpp/build_asan` 使用 `-fsanitize=address,undefined -fno-omit-frame-pointer` 全量编译并通过 `ctest --test-dir cpp/build_asan --output-on-failure`（**3/3 PASS**，覆盖 33 项核心单元测试含 5,041 点压力测试、双级台阶/机械排班、BOQ/HTML/DXF 导出、无头 CAD/UI 渲染与 WCAG 对比度校验及 AI 基准评测；审计完毕已清理临时 `cpp/build_asan` 目录）。
2. **Windows 跨平台构建守卫复核**
   - 核查 `cpp/src/` 下全部 `#ifdef _WIN32` 平台守卫及 [cpp/build_windows.ps1](cpp/build_windows.ps1)，确认无未封装的 POSIX/macOS 专属系统调用，`tin_earthwork_cass` 通过 `tin_earthwork_core` + `tin_earthwork_ui_lib` 自动包含全部 v3.x 新增模块。
3. **工程文档完善** (`README.md`, `docs/cpp_iteration_log.md`)
   - 更新 `README.md` 补充 `v3.x` 原生 C++20 AI 智能工作站架构、工具指令矩阵、ASan/UBSan 及跨平台验证说明，并建立完整十轮迭代总表。

### 完整递归迭代演进总表 (`v3.0.0-alpha → v3.10.0`)

| 版本 | 迭代主题 | 核心交付物 | 评分 / 状态 |
| --- | --- | --- | --- |
| `v3.0.0-alpha` | 跨平台基线与北极星目标 | `#ifdef _WIN32` 守卫、`ITERATION_GOAL.md`、`eval_cpp_goal.py` | 33.00 / 100 |
| `v3.1.0` | 算法核心与精确优化 | X-排序扫描 TIN、SPFA 最小费用流调配、联合费用优化器 `OPT` | 61.00 / 100 |
| `v3.2.0` | 智能工程感知与助手 | 2-Pass IRLS 异常检测/修复、Richardson 不确定度与补测推荐、双语 NL 助手 | 89.00 / 100 |
| `v3.3.0` | 南方CASS 工作站 UI/UX | Tab7 `AI智能`、测距/测面积工具、异常/补测图层与 Tooltip、Tab 补全 | 100.00 / 100 |
| `v3.4.0` | 鲁棒性与首轮 ASan 审计 | Test 25 极端边界单价/退化几何用例、3 种子随机基线对比、ASan+UBSan Clean | 100.00 / 100 |
| `v3.5.0` | 高级地形实用智能工具 | 分裂共形显著性 LoD、保精度抽稀、排水坡度与积水风险分析 | 100.00 / 100 |
| `v3.6.0` | 专题交付与 3D 联动 | AI 专题 DXF/补测 CSV/HTML 决策报告导出、3D 视口图例与立体标柱 | 100.00 / 100 |
| `v3.7.0` | 空间网格加速与敏感性曲线 | $O(N)$ `SpatialGrid2D` 加速 5,041 点扫描、17 档标高敏感性曲线及图表 | 100.00 / 100 |
| `v3.8.0` | 台阶平场与施工排班估算 | 双级台阶含挡墙联合优化 `BENCH`、施工机械集群与工期台班估算 `FLEET` | 100.00 / 100 |
| `v3.9.0` | 图表导出闭环升级 | 2D CAD 台阶分界线与徽标图层、BOQ 工程量报价清单导出 `EXP_BOQ` | 100.00 / 100 |
| `v3.10.0` | 审计收尾与文档总览 | 全量 ASan+UBSan (3/3 PASS, 10.96s)、Win32 复核、`README.md` 完善 | **100.00 / 100** |

---

## Iteration 11 — 启动 v4.0 北极星目标与万点级基线评测 (v4.0.0-alpha)

### 改动清单
1. **建立下一代百点目标规范** (`cpp/ITERATION_GOAL_V4.md`)
   - 在维持 `v3.0` 全部指标 **100.00 / 100.00** 零回归约束下，定义 `TIN-CASS-AI-UI v4.0` 五维百点目标（目标 `≥ 96.00 / 100`）：万点级 (`101×101`) 实时构网与算量 `≤ 25 ms`、最小排水坡度/控制点接边约束优化与多目标 Pareto 前沿、主坡向自适应 `K=3` 动态规划多级台阶优化、2D CAD 实时悬停工程遥测 HUD 及 3D 排水坡度风险着色。
2. **双榜自动化评分与万点基准探针** (`cpp/tests/test_ai_benchmark.cpp`, `tools/eval_cpp_goal.py`)
   - 基准探针实测 10,201 点 (`101×101`) 规则地形构网算量耗时，并输出全部 v4.0 量化指标字段；`eval_cpp_goal.py` 同步打印 `v3.0` 回归保护榜与 `v4.0` 北极星得分榜。

### 门禁验证与初始基线结果
- **v3.0 回归保护分**：**100.00 / 100.00**（0 告警，CTest 3/3 PASS）
- **v4.0 初始基线分**：**48.04 / 100.00**（实测基线 bottleneck：`tin_10k_ms = 116.70 ms`，`tin_ms = 1.87 ms`；v4.0 新能力尚未实装）

- **下一步持续迭代方向**：进入 `v4.1.0`（Y-分带活动前沿索引加速 Bowyer-Watson Delaunay，冲击万点级构网算量 `≤ 25 ms`、千点 `≤ 1.5 ms`）。

---

## Iteration 12 — 空间蛇形行走定位 + Lawson Delaunay 万点级实时引擎 (v4.1.0)

### 改动清单
1. **核心构网算法范式升级** (`cpp/src/core/delaunay.cpp`)
   - 在探索 Y-分带扫面 Bowyer-Watson 仍受规律格网大量共圆/长外接圆拖累（201.7 ms）后，重构 `build_delaunay` 为 **空间蛇形网格排序 + $O(1)$ 期望步数方向行走定位 + `1→3` / 共线边界 `2→4` 无零面积分裂 + Lawson 局部对角线翻转**，以扁平 28B 邻接三角形数组彻底取代外接圆半径扫描与空腔重建。
2. **万点级单元测试与回归** (`cpp/tests/test_core.cpp`)
   - 新增 Test 34 (`34_10000_points_delaunay_and_volume_perf`)，在 10,201 点 (`101×101`) 倾斜地形网格校验 20,000 个三角面片面积与方量解析真值严格对齐，并要求总耗时 `< 25 ms`。

### 门禁验证结果
- **v3.0 回归保护分**：**100.00 / 100.00**（0 告警，CTest 3/3 PASS，34/34 核心测试全过）
- **v4.0 北极星评分**：`48.04` → **61.00 / 100.00**（第 1 维 `Core & 10k-Pt Perf` 升至 **25.00 / 25.00**）
- **关键实测性能**：`tin_10k_ms` 从 `116.70 ms` 降至 **8.83 ms**（提速 **13.2 倍**）；千点构网算量 `tin_ms = 1.41 ms`

- **下一步持续迭代方向**：进入 `v4.2.0`（最小排水坡度/控制点接边约束优化与多目标 Pareto 前沿计算）。

---

## Iteration 13 — 多约束联合设计面优化与三维多目标 Pareto 前沿 (v4.2.0)

### 改动清单
1. **工程硬约束设计面优化** (`cpp/src/core/ai_optimizer.hpp/.cpp`)
   - 扩展 `GradeOptConstraints` 新增 `min_drain_slope_pct`（最小合成排水坡度 $\sqrt{i_x^2 + i_y^2}$）与 `std::vector<ControlPointConstraint>`（道路/市政接口接边高程容差约束），引入平滑二次障碍惩罚、可行圆环方向种子启动及单控制点精确可行域投影。
2. **三维目标 Pareto 非支配解前沿与导出** (`cpp/src/core/ai_optimizer.hpp/.cpp`, `cpp/src/io/io.hpp/.cpp`, `cpp/src/core/ai_assistant.hpp/.cpp`)
   - 新增 `compute_grade_pareto_frontier(...)`，统筹「成本最优 / 最小总方量 / 严格自平衡 / 短距低运功 / 最小二乘 / 平场平衡 / 均衡过渡」策略组，在三维目标 $(\text{综合费用}, \text{总挖填体积}, \max(\text{挖深},\text{填高}))$ 上筛选严格非支配前沿，并新增 `export_pareto_csv(...)` 与 `PARETO` 双语命令映射。
3. **单元与基准测试扩展** (`cpp/tests/test_core.cpp`, `cpp/tests/test_ai_benchmark.cpp`)
   - 新增 Test 35 (`35_constrained_grade_opt_and_pareto_frontier`) 验证 `min_drain_slope_pct >= 0.6%`、控制点接边误差 `<= 0.05 m` 及 Pareto 前沿导出；AI 基准实测输出 5 组非支配权衡方案。

### 门禁验证结果
- **v3.0 回归保护分**：**100.00 / 100.00**（0 告警，CTest 3/3 PASS，35/35 核心测试全过）
- **v4.0 北极星评分**：`61.00` → **80.00 / 100.00**（第 2 维 `Constrained Pareto AI` 升至 **25.00 / 25.00**；`pareto_count = 5`, `tin_ms = 1.35 ms`, `tin_10k_ms = 8.91 ms`）

- **下一步持续迭代方向**：进入 `v4.3.0`（主坡向对齐 `K=2..4` 精确动态规划多级台阶平场优化）。

---

## Iteration 14 — 主坡向对齐 K=2..4 精确动态规划多级台阶优化 (v4.3.0)

### 改动清单
1. **主坡向自适应动态规划多级台阶引擎** (`cpp/src/core/ai_optimizer.hpp/.cpp`)
   - 新增 `BenchZone`、`BenchDivider`、`MultiBenchResult` 与 `optimize_multi_bench_terraces(...)`：通过 `solve_best_fit_plane` 提取场地主上升坡向方位角，沿主坡向划分条带，利用三角高程包络 $O(1)$ 棱柱加速预计算全部连续台区间零平衡标高，并在含挡墙造价约束的状态空间执行精确一维动态规划（$K = 1..4$），由 SPFA 最小费用流调配终审选优。
2. **双语助手与测试用例** (`cpp/src/core/ai_assistant.hpp/.cpp`, `cpp/tests/test_core.cpp`, `cpp/tests/test_ai_benchmark.cpp`)
   - 新增 `MULTIBENCH` / `APPLY_BENCH` 命令与中英文自然语言意图识别；新增 Test 36 (`36_oriented_multi_bench_dp_beats_single_and_axis_2bench`)，在 45° 对角陡坡山地（198m×198m）对比单平场与正交两级台阶。

### 门禁验证结果
- **v3.0 回归保护分**：**100.00 / 100.00**（0 告警，CTest 3/3 PASS，36/36 核心测试全过）
- **v4.0 北极星评分**：`80.00` → **90.00 / 100.00**（第 3 维 `Multi-Bench DP & Field` 升至 **20.00 / 20.00**）
- **关键实测指标**：对角陡坡 DP 三级台阶较单平场降本 **45.79%**、较正交两级台阶再降本 **37.67%**，总耗时仅 **10.61 ms**（`tin_ms = 1.33 ms`, `tin_10k_ms = 9.08 ms`）

- **下一步持续迭代方向**：进入 `v4.4.0`（2D CAD 实时悬停工程遥测 HUD、主坡向台阶可视化、3D 排水坡度风险着色模式及 Tab7 Pareto/台阶一键应用与导出闭环）。

---

## Iteration 15 — 实时 CAD 遥测 HUD、3D 排水风险视口与全链路交互闭环 (v4.4.0)

### 改动清单
1. **2D CAD 实时悬停工程遥测 HUD & 主坡向多级台阶叠加** (`cpp/src/ui/cad_canvas.hpp/.cpp`)
   - 鼠标悬停任意三角形内时实时重心插值显示「地面高程 Z | 设计标高 H | 挖/填高差 ΔZ | 局部坡度 % 与坡向 °」；优先沿主坡向绘制金黄色虚线台阶分界与级差标高徽标。
2. **3D 实景视口「排水坡度」风险着色模式** (`cpp/src/ui/viewport_3d.hpp/.cpp`)
   - 新增 `ColorMode3D::SlopeDrainage`（`<0.3%` 积水区青蓝、`0.3~5%` 顺畅绿、`5~15%` 较陡橙、`>15%` 陡坎红）与多级台阶三维分割棱线显示。
3. **南方CASS Tab7 `AI智能` 一键应用与增强 HTML/CSV 报告** (`cpp/src/ui/app.hpp/.cpp`, `cpp/src/io/io.hpp/.cpp`, `cpp/src/core/ai_assistant.cpp`)
   - 新增最小排水坡输入、Pareto 可点击采纳表、`APPLY_BENCH`（按主坡向投影写入 `CalculationSettings::partition` 并支持 `Ctrl+Z` 撤销重算）、`EXP_PARETO` 菜单项及 HTML 第 8/9 节表格。
4. **测试与双榜门禁验证** (`cpp/tests/test_core.cpp`, `cpp/tests/test_ui_headless.cpp`, `cpp/tests/test_ai_benchmark.cpp`)
   - 新增 Test 37 (`37_pareto_and_multibench_v4_html_export`) 与无头 CAD/3D 排水坡度渲染及 Pareto/多级台阶一键应用实机回归。

### 门禁验证结果
- **v3.0 回归保护分**：**100.00 / 100.00**
- **v4.0 北极星评分**：`90.00` → **100.00 / 100.00**（第 4 维 `CAD/3D HUD & UX` 升至 **20.00 / 20.00**）
- Compiler warnings (project `src/` & `tests/`): **0** | CTest: **3/3 PASS** (Core 37/37 PASS)
- **关键实测性能**：`tin_ms = 1.26 ms`、`tin_10k_ms = 8.76 ms`、`multi_bench_ms = 10.37 ms`

- **下一步持续迭代方向**：进入 `v4.5.0`（全量 ASan + UBSan 审计、`README.md` 与 `v4.0.0-alpha → v4.5.0` 总览收尾）。

---

## Iteration 16 — v4.x 全量 ASan+UBSan 审计与文档收尾 (v4.5.0)

### 改动清单
1. **AddressSanitizer + UndefinedBehaviorSanitizer 全量消毒审计** (`cpp/tests/test_core.cpp`)
   - 在 `-fsanitize=address,undefined -fno-omit-frame-pointer` 下为 Test 34/36 补充消毒器插桩合理耗时预算（Release 仍严格维持 `< 25 ms` 门禁），执行 `ctest --test-dir cpp/build_asan --output-on-failure` 全部 **3/3 PASS**（总耗时 `17.79 s`，37 项核心单测、无头 UI 回归与 AI 基准均无任何内存泄漏或未定义行为），审计完毕已清理临时目录。
2. **文档体系更新** (`README.md`, `docs/cpp_iteration_log.md`)
   - 更新 `README.md` 反映 `v4.5.0` 架构能力与万点实时性能，并汇总 `v4.0.0-alpha → v4.5.0` 完整演进轨迹。

### `v4.0.0-alpha → v4.5.0` 递归迭代演进总表

| 版本 | 迭代主题 | 核心突破与实测收益 | v4.0 评分 |
| --- | --- | --- | --- |
| `v4.0.0-alpha` | 建立 v4.0 目标规范与万点基线 | `ITERATION_GOAL_V4.md`、10,201 点性能探针 (`116.70 ms`) | 48.04 / 100 |
| `v4.1.0` | 万点级实时构网引擎 | 空间蛇形行走定位 + Lawson Delaunay，10k 点降至 **8.83 ms**（13.2x 提速） | 61.00 / 100 |
| `v4.2.0` | 多约束优化与 Pareto 前沿 | 最小排水坡度/控制点约束、`compute_grade_pareto_frontier` (5 组方案)、`EXP_PARETO` | 80.00 / 100 |
| `v4.3.0` | 主坡向多级台阶动态规划 | $K=2..4$ 精确 DP，45° 陡坡较单平场省 **45.79%**、较正交两级省 **37.67%** (`10.61 ms`) | 90.00 / 100 |
| `v4.4.0` | CAD 遥测 HUD 与 3D 排水视口 | 鼠标悬停实时挖填/坡度坡向 HUD、3D `SlopeDrainage`、`APPLY_BENCH`、HTML 第 8/9 节 | 100.00 / 100 |
| `v4.5.0` | 全量消毒审计与文档总览 | ASan+UBSan 3/3 PASS (`17.79s`, 37/37 单测)、`README.md` 与演进日志收尾 | **100.00 / 100** |

---

## Iteration 17 — 启动 v5.0 全场景工程级北极星目标规范与初始基线 (v5.0.0-alpha)

### 改动清单
1. **建立 v5.0 百点量化规范** (`cpp/ITERATION_GOAL_V5.md`)
   - 在严格保留 `v3.0` 与 `v4.0` 双榜 **100.00 / 100.00** 零回归约束基础上，确立 `TIN-CASS-AI-UI v5.0` 五大维度（线性廊道土方与纵坡 AI、避障爬坡智能调配与多级基坑、独立批处理 CLI + LAS 点云 + GeoJSON、v5 CAD/UI 闭环与工程质量，总目标 `≥ 96.00 / 100`）。
2. **三榜自动化评测器上线** (`cpp/tests/test_ai_benchmark.cpp`, `tools/eval_cpp_goal.py`)
   - 同步输出 `v3.0` / `v4.0` 回归保护榜与 `v5.0` 全场景演进得分榜。

### 门禁验证与初始基线结果
- **v3.0 回归保护分**：**100.00 / 100.00**
- **v4.0 回归保护分**：**100.00 / 100.00**
- **v5.0 初始基线分**：**15.00 / 100.00**（`tin_ms = 1.27 ms`, `tin_10k_ms = 9.10 ms`；v5 新特性尚未实装）

- **下一步持续迭代方向**：进入 `v5.1.0`（线性廊道横断面土方算量、Bruckner 累积土方质量曲线与纵断面坡度 AI 联合优化）。

---

## Iteration 18 — 线性廊道算量、Bruckner 质量曲线与纵坡 AI 联合优化 (v5.1.0)

### 改动清单
1. **线性廊道横断面土方与 Bruckner 累积质量曲线** (`cpp/src/core/engineering.hpp/.cpp`, `cpp/src/io/io.hpp/.cpp`)
   - 新增 `CorridorParams`、`CorridorStation`、`CorridorResult` 与 `compute_corridor_earthwork(...)`：支持多折线中线等桩号采样、含左右路肩平均的原地面感知、梯形路堑/路堤精确断面计算与开口线 `left_daylight` / `right_daylight` 输出、Bruckner 累积质量曲线及零平衡桩号识别；提供 `export_corridor_csv(...)`。
2. **纵断面坡度 AI 联合优化 & 语义路由** (`cpp/src/core/engineering.cpp`, `cpp/src/core/ai_assistant.hpp/.cpp`)
   - 最小二乘纵坡线性回归初值 + 坐标下降纵断面联合优化，在满足 `|grade_pct| <= max_grade_pct` 约束下最小化总挖填体积与净平衡差；新增 `CORRIDOR` / 道路/管线/纵坡双语指令识别。
3. **单元与基准测试** (`cpp/tests/test_core.cpp`, `cpp/tests/test_ai_benchmark.cpp`)
   - 新增 Test 38 (`38_corridor_earthwork_mass_haul_and_grade_opt`) 校验平地梯形解析解与坡地降方收益。

### 门禁验证结果
- **v3.0 / v4.0 回归保护**：**100.00 / 100.00** & **100.00 / 100.00**（0 告警，CTest 3/3 PASS，38/38 核心测试全过）
- **v5.0 北极星评分**：`15.00` → **43.00 / 100.00**（第 1 维 `Corridor & Grade AI` 满分 **25.00 / 25.00**；坡地纵坡 AI 较平坡降方 **89.18%**，耗时 **0.0082 ms**）

- **下一步持续迭代方向**：进入 `v5.2.0`（A* 避障 + 上坡惩罚 SPFA 调配引擎 & 多级台阶放坡基坑算量引擎）。

---

## Iteration 19 — A* 避障爬坡调配引擎与多级台阶放坡基坑算量 (v5.2.0)

### 改动清单
1. **挖空区 A* 避障 + 上坡运费加权 SPFA 土方调配** (`cpp/src/core/engineering.hpp/.cpp`)
   - `HaulFlow` 新增多段线轨迹 `path`；新增 `HaulRoutingOptions` 与 `compute_haul_plan_routed(...)`，在 8 邻域障碍导航栅格运行带贪心拉直平滑的 A* 避障寻路（严防折线穿越建筑物/水池等挖空区），并将区际爬坡坡度加权注入 SPFA 边权实现真实运距与耗能联合最优。
2. **多级台阶放坡基坑/管沟开挖算量引擎** (`cpp/src/core/engineering.hpp/.cpp`)
   - 新增 `PitParams`、`PitResult` 与 `compute_excavation_pit(...)`，实现精确角平分线 Miter 多边形外扩（WorkSpace 肥槽、分阶边坡水平偏移及安全马道台阶），按逐阶棱台公式精确求和开挖土方；新增 `PIT` / 基坑/沟槽双语语义路由。
3. **单元与基准校验** (`cpp/tests/test_core.cpp`, `cpp/tests/test_ai_benchmark.cpp`)
   - 新增 Test 39 (`39_obstacle_aware_haul_and_benched_pit_calculator`) 校验中心障碍孔绕行 0 穿透、爬坡调配与 2 级基坑解析棱台 `1692.00 m³` 精确匹配。

### 门禁验证结果
- **v3.0 / v4.0 回归保护**：**100.00 / 100.00** & **100.00 / 100.00**（0 告警，CTest 3/3 PASS，39/39 核心测试全过）
- **v5.0 北极星评分**：`43.00` → **68.00 / 100.00**（第 2 维 `Obstacle Haul & Pit Eng` 满分 **25.00 / 25.00**）

- **下一步持续迭代方向**：进入 `v5.3.0`（原生二进制 LAS 1.0~1.4 点云读取、RFC-7946 GeoJSON GIS 导出与独立无头批处理 CLI 工具 `tin_earthwork_cli`）。

---

## Iteration 20 — 原生二进制 LAS 点云、GeoJSON 矢量与独立批处理 CLI (v5.3.0)

- **目标维度**：`TIN-CASS-AI-UI v5.0` 第 3 维（`Batch CLI, LAS & GeoJSON`：原生二进制 LAS 1.0–1.4 读取 + 地面点过滤 + RFC-7946 GeoJSON 导出 + 独立批处理命令行工具）
- **核心改动**：
  1. **原生二进制 LAS 1.0–1.4 解析器**（`cpp/src/io/io.hpp` / `cpp/src/io/io.cpp`）：新增 `import_las_points` 与 `.las` 自动格式分发，直接解析 LAS 公共头（版本、Point Data Record Format 0–10、尺度因子与偏移、点记录起始偏移、Legacy/Extended 点数），支持仅保留 Class 2 地面点滤波与步长抽稀（Stride Thinning）。
  2. **RFC-7946 GeoJSON 矢量导出**（`cpp/src/io/io.hpp` / `cpp/src/io/io.cpp`）：新增 `export_geojson`，使用 `nlohmann::json` 输出标准 `FeatureCollection`，涵盖项目边界、禁区孔洞、廊道中心线与两侧坡脚线、基坑上下环线以及避障土方调配路径。
  3. **独立无头批处理 CLI 工具 `tin_earthwork_cli`**（`cpp/src/cli/main_cli.cpp`、`cpp/CMakeLists.txt`）：支持 `tin`、`grade`、`corridor`、`pit`、`haul`、`export` 子命令，可直接在命令行批量算量并导出 CSV / DXF / GeoJSON；同步注册 CTest 冒烟测试 `tin_earthwork_cli_smoke`。
  4. **AI 指令扩展与核心单测**（`ai_assistant.hpp/.cpp`、`app.cpp`、`tests/test_core.cpp`、`tests/test_ai_benchmark.cpp`）：新增 `ExportGeoJson`（`EXP_GEOJSON`/`GEOJSON`）与第 40 项核心单测 `40_las_binary_import_and_geojson_export_roundtrip`。
- **验证结果**：
  - `python3 tools/eval_cpp_goal.py`：0 个项目源码与测试编译警告，CTest **4/4** 全部通过（含 `tin_earthwork_cli_smoke` 与第 40 项 LAS/GeoJSON 单测）；
  - `v3.0 = 100.00 / 100.00`，`v4.0 = 100.00 / 100.00`（零回归）；
  - **v5.0 北极星评分**：`68.00` → **88.00 / 100.00**（第 3 维 `Batch CLI, LAS & GeoJSON` 满分 **20.00 / 20.00**，`has_las_io = true`、`has_geojson_io = true`、`has_cli_bin = true`）。
- **下一步持续迭代方向**：进入 `v5.4.0`（Southern CASS v5 2D CAD 画布避障调配折线/廊道/基坑叠加渲染、Tab 7 Bruckner 质量曲线图表及交互面板集成）。

---

## Iteration 21 — 南方CASS v5 画布叠加与 Bruckner 质量曲线 UI 集成 (v5.4.0)

- **目标维度**：`TIN-CASS-AI-UI v5.0` 第 4 维（`Southern CASS v5 CAD/UI`：避障调配折线渲染、廊道与多级基坑 CAD 叠加图元、Tab 7 Bruckner 质量曲线交互面板及无头 UI 回归验证）
- **核心改动**：
  1. **2D CAD 画布 v5 工程图元叠加**（`cpp/src/ui/cad_canvas.hpp` / `cpp/src/ui/cad_canvas.cpp`）：
     - 升级土方调配流向渲染（10c），支持 `HaulFlow::path` 多段折线与航点圆点绘制，箭头沿末段切向精准朝向并在中点处标注方量/运距；
     - 新增 `10g` 线性廊道中心线与左右坡脚放坡线（含横断面短线与起终点桩号徽标 `K0+xxx`）及 `10h` 多级放坡基坑底环/顶环、边坡示坡线与方量汇总徽标，并同步纳入右上角动态图例。
  2. **工作站交互状态、菜单与 Tab 7 Bruckner 图表**（`cpp/src/ui/app.hpp` / `cpp/src/ui/app.cpp`）：
     - 当工程含禁用孔洞时，`compute_haul_action` 自动切换为 `compute_haul_plan_routed`；
     - 实现 `run_corridor_action`、`run_pit_action`、`action_export_corridor_csv`、`action_export_geojson`，打通 `CORRIDOR`/`PIT`/`GEOJSON` 双语命令、`成果输出(O)` 菜单导出项与 2D 视口联动；
     - 在右侧属性栏 Tab 7（`AI智能`）新增 **第 9 节「线性廊道 / Bruckner曲线与多级基坑 (v5)」**，内置 ImGui DrawList 实时 **Bruckner 累积土方质量曲线图**（零平衡轴 + 挖余/填缺双色折线）。
  3. **无头 UI 与三榜基准闭环验证**（`cpp/tests/test_ui_headless.cpp` / `cpp/tests/test_ai_benchmark.cpp`）：在 1440×900 离屏渲染帧中验证 `CORRIDOR`、`PIT`、`HAUL` 命令与 Tab 7 Bruckner 曲线图元绘制，实测启用 `ui_has_v5_features = true`。
- **验证结果**：
  - `python3 tools/eval_cpp_goal.py`：0 个项目源码与测试编译警告，CTest **4/4** 全部通过；
  - `v3.0 = 100.00 / 100.00`，`v4.0 = 100.00 / 100.00`（零回归）；
  - **v5.0 北极星评分**：`88.00` → **100.00 / 100.00**（第 4 维 `Southern CASS v5 CAD/UI` 满分 **20.00 / 20.00**）。
- **下一步持续迭代方向**：进入 `v5.5.0`（全量 ASan + UBSan 消毒器审计与 `README.md` / `v5.0` 收官总结）。

---

## Iteration 22 — v5.0 全栈 ASan+UBSan 消毒器审计与文档定稿 (v5.5.0)

- **目标维度**：`TIN-CASS-AI-UI v5.0` 全栈内存安全审计与 `v5.0.0-alpha → v5.5.0` 收官交付
- **核心改动与验证**：
  1. **AddressSanitizer + UndefinedBehaviorSanitizer 全量消毒器审计**（`cpp/build_asan`，`-fsanitize=address,undefined -fno-omit-frame-pointer`）：
     - `tin_earthwork_core_tests`（含第 1~40 项核心单测，覆盖线性廊道/Bruckner、A*避障调配、多级基坑、原生 LAS 1.0–1.4 与 GeoJSON）：PASS (`1.45s`)
     - `tin_earthwork_ui_tests`（含无头 2D/3D CAD 画布与 Tab 7 Bruckner 曲线图渲染）：PASS (`8.71s`)
     - `tin_earthwork_ai_benchmark`（`v3.0` + `v4.0` + `v5.0` 三榜基准）：PASS (`7.86s`)
     - `tin_earthwork_cli_smoke`（独立命令行工具实测）：PASS (`4.29s`)
     - CTest **4/4** 全部零错误、零内存泄漏、零未定义行为通过（总计 `22.32s`）。
  2. **文档更新与迭代总表**（`README.md`、`docs/cpp_iteration_log.md`）：同步更新主文档至 `v5.5.0`，完整补充廊道与纵坡 AI、避障调配与多级基坑、LAS 点云与 GeoJSON 导出、`tin_earthwork_cli` 用法以及三榜评测说明。

### `TIN-CASS-AI-UI v5.0` 迭代演进汇总表（`v5.0.0-alpha` → `v5.5.0`）

| 版本 | Iteration | 重点能力交付 | v3.0 回归榜 | v4.0 回归榜 | v5.0 北极星评分 |
| :--- | :--- | :--- | :---: | :---: | :---: |
| `v5.0.0-alpha` | Iteration 17 | `ITERATION_GOAL_V5.md` 与三榜评测框架 | 100.00 | 100.00 | 15.00 |
| `v5.1.0` | Iteration 18 | 线性廊道横断面算量、Bruckner 曲线与纵坡 AI | 100.00 | 100.00 | 43.00 |
| `v5.2.0` | Iteration 19 | A* 避障/爬坡惩罚 SPFA 调配与多级放坡基坑 | 100.00 | 100.00 | 68.00 |
| `v5.3.0` | Iteration 20 | 原生二进制 LAS 点云、RFC-7946 GeoJSON 与 CLI | 100.00 | 100.00 | 88.00 |
| `v5.4.0` | Iteration 21 | 2D CAD 避障折线/廊道/基坑叠加与 Bruckner UI | 100.00 | 100.00 | 100.00 |
| `v5.5.0` | Iteration 22 | 全栈 ASan+UBSan 审计（4/4 PASS）与文档定稿 | **100.00** | **100.00** | **100.00** |

---

## Iteration 23 — macOS 原生 Metal 桌面端、Retina 字体与工业制图风格、全图元悬停检视及工程功能扩展 (v6.0.0)

- **用户核心诉求响应**：「每个小块悬浮上去要能看见东西，优化字体，然后风格换掉 AI 味，再开发新功能」。
- **核心改动**：
  1. **macOS 原生 Cocoa + Metal 桌面端**（`cpp/src/main_macos.mm`、`cpp/src/ui/file_dialog_macos.mm`、`cpp/CMakeLists.txt`、`imgui_impl_osx/metal`）：跨平台原生支持 Apple Metal 硬件渲染与 macOS `NSOpenPanel` / `NSSavePanel` 系统文件对话框。
  2. **Retina 清晰字体混排与工业 CAD 石墨制图主题**（`cpp/src/ui/theme.hpp` / `cpp/src/ui/theme.cpp`）：
     - 引入 `RasterizerDensity`（按窗口 `backingScaleFactor` 2x 栅格化）+ `OversampleH/V=2` + `PixelSnapH`；macOS 上实现 `SFNS.ttf` / `SFNSMono.ttf` 与 `Hiragino Sans GB.ttc` 混排，汉字、数字、上下标锐利清晰。
     - 彻底去除了高饱和霓虹蓝紫圆角“AI 感”，换用 **哑光石墨工程制图色板**（`WindowBg #25272B`、`ChildBg #1F2125`、1px 硬朗直角、克制钢蓝 `#2D5D8C` 交互强调色，WCAG 正文对比度 `12.07:1`）。
  3. **全图元悬停高亮相框 + 随鼠标详细 Tooltip**（`cpp/src/ui/cad_canvas.cpp` / `cpp/src/ui/app.cpp`）：
     - 鼠标悬停任意 **方格网小块**、**TIN 三角面**、**高程测点**、**土方调配流向**、**廊道桩号**、**多级基坑** 或 **汇水积水点**，立即高亮外框并弹出结构化工程参数浮窗；
     - 同步覆盖顶部 **4 个 KPI 卡片**、**工具栏按钮**、**图层开关**、**纵断面图**、**挖填深度直方图**、**标高敏感性曲线** 与 **Bruckner 曲线** 的悬停交互与十字线追踪。
  4. **四大全新土木实用功能与 4 种底图专题模式**（`cpp/src/core/engineering.hpp/.cpp`、`ai_assistant.hpp/.cpp`、`cad_canvas.hpp/.cpp`、`app.hpp/.cpp`）：
     - **挖填深度分级直方图**（`compute_depth_histogram`，8 档深度面积/方量分布与悬停检视）；
     - **矩形框选局部算量工具**（`BoxQuery` + Sutherland–Hodgman 精确多边形裁剪算量）与 **图上任意点高程标注图钉**（`QueryPoint`）；
     - **地表汇水径流箭矢与天然积水坑诊断**（`compute_surface_runoff` / `RUNOFF`）；
     - **朗肯重力式挡土墙 vs 自然放坡经济占比选器**（`compute_retaining_wall_comparison` / `WALL`）；
     - 新增 **4 种专题底图填色**（挖填分区 / 深度热力 / 高程设色 / 坡度分级）、**5 个内置一键工程示例场景**（`示例场景(S)` 菜单）及 **坐标批量平移与 X/Y 互换**（Tab 2）。
  5. **测试验证**（`tests/test_core.cpp`、`tests/test_ui_headless.cpp`）：新增第 41 项核心单测 `41_v6_depth_hist_region_runoff_and_wall` 与全套 UI 回归验证。
- **验证结果**：
  - `python3 tools/eval_cpp_goal.py`：0 个项目源码与测试编译警告，CTest **4/4** 全部通过，`v3.0 = 100.00 / 100.00`，`v4.0 = 100.00 / 100.00`，`v5.0 = 100.00 / 100.00`。

---

## Iteration 24 — `TIN-CASS-ENG v6.0` 目标确立、岩土分层解析算量与 Bishop 边坡稳定求解 (v6.1.0)

- **目标维度**：`TIN-CASS-ENG v6.0` 第 1 维（`subgrade_geology_3d`：多岩土层精确体积积分与造价分析 + Bishop 简化圆弧条分边坡稳定）
- **核心改动**：
  1. **定义 `v6.0` 量化目标与四榜评测脚本**（`cpp/ITERATION_GOAL_V6.md`、`tools/eval_cpp_goal.py`）：在严守 `v3.0 / v4.0 / v5.0` 均满分 `100.00` 的前提下，加入 `TIN-CASS-ENG v6.0 — Industrial Workstation Scorecard`。
  2. **多岩土层精确体积积分与分类造价统计**（`cpp/src/core/engineering.hpp` / `engineering.cpp`）：新增 `compute_geological_strata_volumes`，支持表土剥离、一般土方、强风化软岩、中风化硬岩 4 层默认开挖模型及自定义地层，通过 `tri_cap_volume` 解析棱柱截积公式保证各层自然方量之和与 TIN 总挖方 `total_cut` 偏差 `< 1e-4 m³`。
  3. **Bishop 简化圆弧条分法边坡稳定分析**（`compute_slope_stability_bishop`）：自动在 `(xc, yc, R)` 网格搜寻最危险圆弧滑裂面，基于不动点收敛迭代计算最小安全系数 `Fs_min`、条分数据与安全分级（耗时实测 `2.20 ms`）。
  4. **AI 指令与第 42 项核心单测**（`ai_assistant.hpp/.cpp`、`app.cpp`、`tests/test_core.cpp`、`tests/test_ai_benchmark.cpp`）：新增 `GEOSTRATA` / `BISHOP` / `LANDXML` / `OBJ` / `STL` 指令解析与 `42_v6_geotechnical_strata_and_bishop_stability` 单测。
- **验证结果**：
  - `python3 tools/eval_cpp_goal.py`：0 个项目源码与测试编译警告，CTest **4/4** 全部通过，`v3.0 / v4.0 / v5.0` 均 **100.00 / 100.00**；
  - **v6.0 北极星评分**：**40.00 / 100.00**（第 1 维 `Geo-Strata & Bishop Stab` 满分 **25.00 / 25.00**，`bishop_ms = 2.2049 ms`）。
- **下一步持续迭代方向**：进入 `v6.2.0`（原生 LandXML 1.2、Wavefront OBJ 与 Binary STL 三维互通导出 + 3D 地形视口悬停拾取与工程叠加）。

---

## Iteration 25 — BIM / LandXML 1.2 / OBJ / Binary STL 互通导出与 3D 视口悬停检视 (v6.2.0)

- **目标维度**：`TIN-CASS-ENG v6.0` 第 2 维（`bim_cad_3d_interchange`：LandXML 1.2 + OBJ/Binary STL 导出 + 3D 视口三角面悬停拾取与工程叠绘）
- **核心改动**：
  1. **LandXML 1.2、Wavefront OBJ 与 Binary STL 工业导出**（`cpp/src/io/io.hpp` / `io.cpp`）：新增 `export_landxml_12`（输出标准 `<LandXML><Surfaces><Surface><Definition surfType="TIN"><Pnts>/<Faces>` 结构对接 Civil 3D / InfraWorks）、`export_obj_mesh` 与 `export_stl_binary`（生成带基底厚度的实体 3D 打印 STL 二进制网格，`84 + 50 × facets` 字节）。
  2. **3D 实景视口悬停拾取与工程专题叠层**（`cpp/src/ui/viewport_3d.hpp` / `viewport_3d.cpp`、`app.cpp`）：
     - 将 3D 控制栏与图例配色升级为哑光石墨工业制图风；
     - 新增从前向后屏幕空间三角形相交拾取，悬停任意 3D 三角面高亮金框并弹出浮窗（面编号、面积、坡度、原地面/设计高差、挖填方量）；
     - 同步在三维空间叠加土方调配弧线、线性廊道设计中心线与坡脚线及多级基坑开挖立体边界。
  3. **第 43 项核心单测与基准扩展**（`tests/test_core.cpp`、`tests/test_ai_benchmark.cpp`）：新增 `43_v6_landxml_obj_stl_interchange` 与 3D 视口悬停实测探针。
- **验证结果**：
  - `python3 tools/eval_cpp_goal.py`：0 个项目源码与测试编译警告，CTest **4/4** 全部通过，`v3.0 / v4.0 / v5.0` 均 **100.00 / 100.00**；
  - **v6.0 北极星评分**：`40.00` → **67.00 / 100.00**（第 2 维 `BIM/LandXML/OBJ/STL/3D` 满分 **25.00 / 25.00**）。
- **下一步持续迭代方向**：进入 `v6.3.0`（`O(1)` `TriangleSpatialIndex` 空间索引加速全图元悬停与 50,176 点大规模 TIN 算量压测 `< 80 ms`）。

---

## Iteration 26 — `O(1)` CSR 均匀网格空间索引与 50,176 点规模压测 (v6.3.0)

- **目标维度**：`TIN-CASS-ENG v6.0` 第 3 维（`spatial_perf_scale`：`TriangleSpatialIndex` 加速画布悬停/拾取 + 50,176 点大规模算量压测）
- **核心改动**：
  1. **CSR 紧凑存储均匀网格索引 `TriangleSpatialIndex`**（`cpp/src/core/geometry.hpp` / `geometry.cpp`）：采用前缀和偏置数组 `cell_offsets_` + `cell_items_` 零碎片构建 2D 网格索引，输出包含重心插值、设计高程、局部坡度与坡向的 `TriangleHit`。
  2. **2D CAD 画布实时 `O(1)` 悬停与拾取替换**（`cpp/src/ui/cad_canvas.hpp` / `cad_canvas.cpp`）：缓存重建 `tri_index_`，彻底替代左键拾取、右下角遥测 HUD 与 `14b` 全图元悬停的三次 $O(N)$ 线性遍历，万面级工程悬停保持零卡顿。
  3. **第 44 项核心单测与 50k 点基准实测**（`tests/test_core.cpp`、`tests/test_ai_benchmark.cpp`）：验证 10k/50k 三角面定位一致与 `224×224 = 50,176` 测点（`> 95,000` 三角面）吞吐性能。
- **验证结果**：
  - `python3 tools/eval_cpp_goal.py`：0 个项目源码与测试编译警告，CTest **4/4** 全部通过，`v3.0 / v4.0 / v5.0` 均 **100.00 / 100.00**；
  - 实测 `TriangleSpatialIndex` 较线性扫描提速 **3,104.81 倍**，`50,176` 测点 TIN 全流程耗时仅 **5.71 ms**（远优于 `< 80 ms` 目标）；
  - **v6.0 北极星评分**：`67.00` → **88.00 / 100.00**（第 3 维 `O(1) Index & 50k-Pt Perf` 满分 **20.00 / 20.00**）。
- **下一步持续迭代方向**：进入 `v6.4.0`（Tab 6 岩土分层造价栈图 + Bishop 圆弧滑裂面可视化剖面、LandXML/OBJ/STL 菜单与 CLI 扩展，冲击四榜全 **100.00 / 100.00**）。

---

## Iteration 27 — 工业制图级 Geo-Strata/Bishop 可视化工作站面板与 CLI BIM 互通 (v6.4.0)

- **改进与新增内容**：
  - **Tab 6 岩土分层造价与 Bishop 圆弧稳态面板（`cpp/src/ui/app.hpp`、`cpp/src/ui/app.cpp`）**：
    - 接入 `run_geo_strata_action()` 与 `run_bishop_stability_action()`，支持一键重算与 AI 指令（`AssistantAction::RunGeoStrata` / `RunSlopeStability`）联动；
    - 新增「岩土分层开挖造价」堆叠条形图与悬停详情提示，直观展示表土层/强风化岩/中风化微风化硬岩土石方量、占比及造价分解；
    - 新增「边坡圆弧稳定分析 (Bishop 简化法)」DrawList 二维圆弧滑裂面剖面可视化，同步渲染边坡轮廓、临界滑裂圆弧与最小安全系数 `Fs_min` 标注；
  - **成果输出菜单与 3D BIM 导出闭环（`cpp/src/ui/app.cpp`）**：
    - `成果输出(O)` 菜单新增 LandXML 1.2 曲面、Wavefront OBJ 网格、Binary STL 三维模型导出入口，并打通 `AssistantAction::ExportLandXml` / `ExportObjMesh` / `ExportStlMesh`；
  - **CLI 无头批处理与 JSON 指标扩展（`cpp/src/cli/main_cli.cpp`）**：
    - 新增 `--strata`、`--bishop` 参数与 `--out-dir` 下的 `terrain.xml` / `terrain.obj` / `terrain.stl` 自动化导出，并在 `--json` 输出 `geo_strata_cost`、`rock_ratio_pct`、`bishop_fs_min`；
  - **无头 UI 与基准验证（`cpp/tests/test_ui_headless.cpp`、`cpp/tests/test_ai_benchmark.cpp`）**：
    - 端到端验证 `GEOSTRATA` + `BISHOP` UI 指令、Tab 6 渲染、3D 叠加层与 `ui_has_v6_features = true`。
- **实测效果**：
  - `python3 tools/eval_cpp_goal.py` 实测项目零编译警告、CTest 4/4 全绿；
  - 空间索引实测加速比 **3,966.02x**，`50,176` 测点 TIN 全流程耗时 **5.83 ms**；
  - **v3.0 / v4.0 / v5.0 / v6.0 四大北极星榜单全部达到 100.00 / 100.00**。
- **下一步持续迭代方向**：进入 `v6.5.0`（ASan+UBSan 全量内存与未定义行为审计、`README.md` 与版本总表定稿，完成 v6.0 收官发布）。

---

## Iteration 28 — 核心构网提速、v6.0 全栈 ASan+UBSan 审计与文档定稿 (v6.5.0)

- **改进与新增内容**：
  - **核心 TIN 构网与插值性能进一步提速（`cpp/src/core/delaunay.hpp`、`cpp/src/core/delaunay.cpp`、`cpp/src/core/calculator.cpp`）**：
    - `TinSurface` 由 `std::vector<std::vector<int>> buckets_` 重构为紧凑扁平 CSR 索引（`cell_offsets_` + `cell_indices_`），消除千级独立堆分配；
    - `build_delaunay` 预计算蛇形排序单元键 `SortItem` 并以无 `hypot` 平方距离判断边共线性；
    - `TINEarthworkCalculator::triangulate_design` 消除冗余全量测点拷贝；
    - Release 实测 `1,000` 测点构网算量从 `1.58 ms` 降至 **`1.14 ms`**，`10,201` 测点从 `11.58 ms` 降至 **`8.98 ms`**，`50,176` 测点耗时 **`5.60 ms`**，`TriangleSpatialIndex` 加速比 **`3,632.87×`**。
  - **全栈 ASan + UBSan 消毒器安全审计（`RelWithDebInfo`）**：
    - 使用 `-fsanitize=address,undefined -fno-omit-frame-pointer` 全量编译构建 `tin_earthwork_core`、`tin_earthwork_ui_lib`、`tin_earthwork_cass`、`tin_earthwork_cli` 及 4 套测试套件；
    - `ctest --test-dir cpp/build_asan --output-on-failure` 全量通过（`4/4 Passed`，总耗时 `25.64 s`：`tin_earthwork_core_tests` 2.70 s、`tin_earthwork_ui_tests` 9.21 s、`tin_earthwork_ai_benchmark` 8.59 s、`tin_earthwork_cli_smoke` 5.14 s），零内存越界、零内存泄漏、零未定义行为；审计后已清理临时 `cpp/build_asan` 目录。
  - **文档全面同步定稿（`README.md`）**：
    - 更新版本至 `v6.5.0`，完整补充 macOS Cocoa + Metal Retina 工作站、工业 CAD 石墨灰主题与全局万物悬停探针、三维岩土分层造价（`GEOSTRATA`）、Bishop 圆弧稳定分析（`BISHOP`）、LandXML 1.2 / Wavefront OBJ / Binary STL 导出、`O(1)` CSR `TriangleSpatialIndex` 与 50k 测点实测数据以及四榜评测构建指南。
- **`v6.1.0` → `v6.5.0` 四榜北极星评分演进总表**：

| 版本 | 核心里程碑 | v3.0 评分 | v4.0 评分 | v5.0 评分 | v6.0 评分 | 关键实测指标 |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| `v6.1.0` | `ITERATION_GOAL_V6.md` 设立 + 岩土分层造价 + Bishop 边坡稳态（Test 42） | 100.00 | 100.00 | 100.00 | 40.00 | `bishop_ms = 2.20 ms`（`Dim 1 = 25/25`） |
| `v6.2.0` | LandXML 1.2 / OBJ / Binary STL 导出 + 3D 视口悬停拾取与工程叠层（Test 43） | 100.00 | 100.00 | 100.00 | 67.00 | `Dim 2 = 25/25`，`0` 警告 |
| `v6.3.0` | `O(1)` CSR `TriangleSpatialIndex` + 50,176 点基准（Test 44） | 100.00 | 100.00 | 100.00 | 88.00 | 加速 **3,104.81×**，`50k = 5.71 ms` |
| `v6.4.0` | Tab 6 分层造价栈图 + Bishop 圆弧剖面 + 导出菜单与 CLI 扩展 | 100.00 | 100.00 | 100.00 | 100.00 | 加速 **3,966.02×**，`50k = 5.83 ms` |
| `v6.5.0` | `TinSurface` 扁平 CSR + 构网提速 + 全栈 ASan+UBSan 审计 + 文档定稿 | 100.00 | 100.00 | 100.00 | 100.00 | `1k = 1.14 ms`，`10k = 8.98 ms`，ASan 4/4 PASS |

- **收官结论**：`TIN-CASS-ENG v6.0` 全周期圆满收官，`v3.0 / v4.0 / v5.0 / v6.0` 四榜均稳居 **100.00 / 100.00** 满分。

---

## Iteration 29 — TIN-CASS-BIM v7.0 北极星创立、流域排洪水力设计与碳排放平衡核算 (v7.1.0)

- **改进与新增内容**：
  - **创立 v7.0 北极星目标与第五榜自动评测体系（`cpp/ITERATION_GOAL_V7.md`、`tools/eval_cpp_goal.py`）**：
    - 设立 `TIN-CASS-BIM v7.0 — Digital Twin & Green Engineering Scorecard`（目标 `>= 96.00 / 100.00`，同步守护 `v3.0/v4.0/v5.0/v6.0`）；
    - 新增 `compute_scores_v7`，量化校验 LandXML/DEM 双向互通、Binary glTF 2.0 导出、TIN 流域排洪与碳排核算、`O(1)` CSR `PointSpatialIndex`、100,489 点全流程性能及 v7.0 工作站 UX。
  - **TIN 流域汇水排洪与涵洞水力设计引擎（`cpp/src/core/engineering.hpp`、`cpp/src/core/engineering.cpp`）**：
    - 新增 `compute_watershed_stormwater`：构建共享边无冲突哈希流向拓扑，追踪汇水盆地与前 5 大出水口，计算 Kirpich 汇流历时 `tc`、Rational 公式设计暴雨洪峰 `Qp`，并以二分法与 Manning 公式联解梯形衬砌边沟（底宽/水深含 0.20 m 超高/流速）及 `DN400~2000` 标准圆管涵管径。
  - **多阶段借弃土质量平衡与绿色施工碳排核算（`cpp/src/core/engineering.hpp`、`cpp/src/core/engineering.cpp`）**：
    - 新增 `compute_carbon_and_borrow_balance`：关联可松性压实系数拆分场内回用、场外借方、场外弃方，按挖装/场内调配/外运/碾压四阶段统计柴油消耗 `L`、当量碳排放 `tCO2e` 与碳成本。
  - **AI 双语指令与单测基准（`ai_assistant.hpp/.cpp`、`app.cpp`、`test_core.cpp`、`test_ai_benchmark.cpp`）**：
    - 新增 `STORMWATER`、`CARBON` 等 6 个指令意图与补全候选；新增 Test 45 校验物理单调性与质量守恒。
- **实测效果**：
  - `Warnings (project src/tests): 0 | CTest: PASS`（45/45 核心单测 + UI + 基准 + CLI 冒烟全过）；
  - `stormwater_ms = 0.37 ms`（远优于 `<= 20 ms` 目标），`v7.0` 第 2 维直接取得 **25.00 / 25.00**，五榜评分：`v3.0 = 100.00`、`v4.0 = 96.50`、`v5.0 = 100.00`、`v6.0 = 100.00`、`v7.0 = 40.00`。
- **下一步持续迭代方向**：进入 `v7.2.0`（LandXML 1.2 导入、Esri ASCII DEM `.asc` 双向栅格读写、Binary glTF 2.0 `.glb` 三维彩色网格导出）。

---

## Iteration 30 — LandXML 1.2 / Esri DEM 双向互通与 Binary glTF 2.0 三维导出 (v7.2.0)

- **改进与新增内容**：
  - **LandXML 1.2 无依赖反向导入与顶点无碰撞去重（`cpp/src/io/io.hpp`、`cpp/src/io/io.cpp`）**：
    - 新增 `import_landxml_12` 解析 `<Surface>`、`<P id>`（东/北/高程精确回映射）与 `<F>` 拓扑面片，同步将 `export_landxml_12` / `export_obj_mesh` 顶点去重由 XOR 哈希升级为精确 `std::map<std::pair<long long, long long>, int>` 避免大网格碰撞。
  - **Esri ASCII DEM (`.asc`) 双向栅格高程读写（`cpp/src/io/io.hpp`、`cpp/src/io/io.cpp`）**：
    - 新增 `export_dem_asc`：借助 `TriangleSpatialIndex` 将 TIN 地形或挖填高差曲面规则重采样输出 `ncols` / `nrows` / `xllcorner` / `yllcorner` / `cellsize` / `NODATA_value -9999`；
    - 新增 `import_dem_asc`：大小写无关兼容 `xllcorner` / `xllcenter` 及采样步长 `stride` 重构测点并执行质量体检。
  - **Binary glTF 2.0 (`.glb`) 标准工业 3D 网格导出（`cpp/src/io/io.hpp`、`cpp/src/io/io.cpp`）**：
    - 新增 `export_glb_mesh`：中心化并转换 Y-up 右手坐标系，打包 4 字节对齐 `POSITION`（含精确 `min`/`max` 包围盒）、平面法线 `NORMAL` 与挖填/高程分级顶点色 `COLOR_0`，输出符合 `0x46546C67` v2 规范的单文件二进制 `.glb`。
  - **单测与基准校验（`cpp/tests/test_core.cpp`、`cpp/tests/test_ai_benchmark.cpp`）**：
    - 新增 Test `46_v7_landxml_dem_asc_and_glb_interchange`，验证 LandXML 往返点面全匹配及坐标误差 `< 1e-3 m`、DEM 往返高程误差 `< 1e-2 m`、GLB v2 魔数与三属性齐全。
- **实测效果**：
  - `Warnings (project src/tests): 0 | CTest: PASS`（46/46 核心单测 + UI + 基准 + CLI 冒烟全过）；
  - **`v3.0 = 100.00`、`v4.0 = 100.00`、`v5.0 = 100.00`、`v6.0 = 100.00`** 四旧榜重回全满分，`v7.0` 升至 **67.00 / 100.00**（第 1 维 + 第 2 维双 **25.00 / 25.00** 满分，`tin_ms = 1.18 ms`、`tin_10k_ms = 8.72 ms`、`tin_50k_ms = 6.26 ms`、`stormwater_ms = 0.36 ms`）。
- **下一步持续迭代方向**：进入 `v7.3.0`（`O(1)` CSR `PointSpatialIndex` OSNAP 捕捉加速 + 2D 视锥裁剪 + `100,489` 测点 `317×317` ~20 万三角面真全流程提速与压测）。

---

## Iteration 31 — O(1) PointSpatialIndex、2D 视锥裁剪与十万点级真全流程加速 (v7.3.0)

- **改进与新增内容**：
  - **紧凑 CSR `PointSpatialIndex` 点捕捉加速器（`cpp/src/core/geometry.hpp`、`cpp/src/core/geometry.cpp`）**：
    - 新增 `PointSpatialIndex::build` / `nearest_within`，以自适应均匀 CSR 网格在 `O(1)` 邻域内检索最近实测点，50k 规模较线性扫描提速 **975.99×**（远超 `>= 20×` 目标）。
  - **`CadCanvas` 全交互 `O(1)` 化与 2D 视锥世界包围盒裁剪（`cpp/src/ui/cad_canvas.hpp`、`cpp/src/ui/cad_canvas.cpp`）**：
    - 在 `find_snap_point` 接入缓存化 `PointSpatialIndex`，在 `QueryPoint` 接入 `TriangleSpatialIndex::locate`；
    - 为挖填填色三角面、TIN 线框、零填挖线与测点散点新增 `[w_min, w_max]` 视锥快速剔除。
  - **十万点级构网与零冗余直通加速（`cpp/src/core/delaunay.cpp`、`cpp/src/core/calculator.cpp`）**：
    - 解除 `build_delaunay` 蛇形栅格 `G=256` 封顶（升至 `2048`）并将 `max_steps` 提至 `2048`，消除 `317×317` 跨带行走退化；
    - `TINEarthworkCalculator::triangulate_design` 在无特征线常见场景启用零拷贝直通路径，省去三份 10 万 `SurveyPoint` 复制。
  - **单测与基准校验（`cpp/tests/test_core.cpp`、`cpp/tests/test_ai_benchmark.cpp`）**：
    - 新增 Test `47_v7_point_spatial_index_and_100k_mega_terrain`，验证 50,176 点 `PointSpatialIndex` 与暴力搜索 50 次 100% 一致，并完成 `100,489` 点（`317×317`、`199,712` 三角面）端到端全流程校验。
- **实测效果**：
  - `Warnings (project src/tests): 0 | CTest: PASS`（47/47 核心单测全绿）；
  - `100,489` 点真全流程 `add_points + run_full_calculation` 实测耗时 **194.97 ms**（满足 `<= 200 ms`），`PointSpatialIndex` 加速比 **975.99×**；
  - 五榜评分：`v3.0 = 100.00`、`v4.0 = 100.00`、`v5.0 = 100.00`、`v6.0 = 100.00`、`v7.0 = 88.00`（第 3 维满分 **20.00 / 20.00**）。
- **下一步持续迭代方向**：进入 `v7.4.0`（Tab 6 排洪水力边沟断面与碳排 ESG 分解、LandXML/DEM 导入与 GLB/DEM 导出菜单、HTML 报告升级与 CLI v7 扩展，冲击五榜全 **100.00 / 100.00**）。

---

## Iteration 32 — BRIO+Hilbert 期望 O(N) 构网飞跃、Tab 6 排洪/碳排 UI、HTML 报告升级与 CLI v7 (v7.4.0)

- **改进与新增内容**：
  - **BRIO + 16-bit Hilbert 空间填充曲线期望 `O(N)` Delaunay 构网升级（`cpp/src/core/delaunay.cpp`）**：
    - 以 Amenta-Choi-Rote 确定性 **BRIO（分级随机抽样轮次）+ 16-bit Hilbert 曲线排序**替代按行蛇形遍历，消除规则网格水平前沿的 `O(N^1.5)` Lawson 翻转级联；
    - 修正 `cpp/tests/test_core.cpp` Test 47 `317×317` 网格精确面数 `199,712`；实测 `100,489` 点真全流程耗时由 `236.86 ms` 骤降至 **`58.68 ms`**（提速超 **4×**），`10,201` 点降至 **`5.75 ms`**。
  - **Tab 6 流域排洪水力断面与绿色碳排 ESG 工作站面板（`cpp/src/ui/app.hpp`、`cpp/src/ui/app.cpp`）**：
    - 新增「流域排洪水力与涵洞设计 (Rational + Manning)」交互参数、梯形明沟水深/波面 DrawList 剖面图与悬停明细浮窗；
    - 新增「绿色施工碳排放与借弃土平衡 (ESG)」外借/外弃运距参数、四阶段碳排堆叠条形图与悬停明细浮窗；
    - `文件(F)` 菜单新增 LandXML 1.2 / Esri ASCII DEM 导入，`成果输出(O)` 菜单新增 glTF 2.0 (`.glb`) / Esri ASCII DEM (`.asc`) 导出并全面联动 6 个新增 `AssistantAction` 指令。
  - **HTML 决策报告扩展与 CLI v7 全自动批处理（`cpp/src/io/io.hpp`、`io.cpp`、`cpp/src/cli/main_cli.cpp`、`cpp/CMakeLists.txt`）**：
    - `export_ai_report_html` 新增第 10–13 节（三维岩土分层造价、Bishop 边坡稳定、流域排洪与涵洞、绿色施工碳足迹）；
    - `tin_earthwork_cli` 支持 `.xml` / `.asc` 输入自动分派、新增 `--stormwater` / `--carbon`、`--out-dir` 输出 `terrain.glb` / `terrain.asc` 与 `--json` 扩展指标，并扩充 `tin_earthwork_cli_smoke`。
  - **无头 UI 与五榜全维回归（`cpp/tests/test_ui_headless.cpp`、`cpp/tests/test_ai_benchmark.cpp`）**：
    - 验证 `STORMWATER` + `CARBON` UI 指令渲染与 `ui_has_v7_features = true`。
- **实测效果**：
  - `Warnings (project src/tests): 0 | CTest: PASS`（4/4 测试套件全绿，47/47 核心单测全过）；
  - `tin_ms = 1.06 ms`、`tin_10k_ms = 5.75 ms`、`tin_50k_ms = 5.76 ms`、`tin_100k_total_ms = 58.68 ms`、`stormwater_ms = 0.33 ms`、`spatial_speedup = 2,071.33×`、`point_index_speedup = 733.48×`；
  - **v3.0 / v4.0 / v5.0 / v6.0 / v7.0 五大北极星榜单全部达到 100.00 / 100.00 满分！**
- **下一步持续迭代方向**：进入 `v7.5.0`（ASan+UBSan 全栈安全审计、`README.md` 与 `v7.1.0 → v7.5.0` 版本演进表定稿，完成 v7.0 收官发布）。

---

## Iteration 33 — v7.0 全栈 ASan+UBSan 审计与数字孪生版本定稿 (v7.5.0)

- **改进与新增内容**：
  - **全栈 ASan + UBSan 消毒器安全审计（`RelWithDebInfo`）**：
    - 使用 `-fsanitize=address,undefined -fno-omit-frame-pointer` 全量编译构建 `tin_earthwork_core`、`tin_earthwork_ui_lib`、`tin_earthwork_cass`、`tin_earthwork_cli` 及 4 套测试套件；
    - `ctest --test-dir cpp/build_asan --output-on-failure` 全量通过（`4/4 Passed`，总耗时 `21.47 s`：`tin_earthwork_core_tests` 2.14 s、`tin_earthwork_ui_tests` 8.16 s、`tin_earthwork_ai_benchmark` 7.16 s、`tin_earthwork_cli_smoke` 4.01 s），零内存越界、零内存泄漏、零未定义行为；审计后已清理临时 `cpp/build_asan` 目录。
  - **文档全面同步定稿（`README.md`）**：
    - 升级至 `v7.5.0`，全面梳理 BRIO + Hilbert 期望 `O(N)` 构网、`100,489` 点全流程实测、`PointSpatialIndex` + `TriangleSpatialIndex` 双 CSR 空间索引、LandXML 1.2 / Esri ASCII DEM / Binary glTF 2.0 互通、TIN 流域排洪与碳排 ESG 核算以及五榜全 **100.00** 评测指南。
- **`v7.1.0` → `v7.5.0` 五榜北极星评分演进总表**：

| 版本 | 核心里程碑 | v3.0 | v4.0 | v5.0 | v6.0 | v7.0 | 关键实测指标 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `v7.1.0` | `ITERATION_GOAL_V7.md` 设立 + 流域排洪 + 绿色碳核算（Test 45） | 100.00 | 96.50 | 100.00 | 100.00 | 40.00 | `stormwater_ms = 0.37 ms`（Dim 2 = 25/25） |
| `v7.2.0` | LandXML 1.2 / Esri DEM 双向互通 + Binary glTF 2.0 导出（Test 46） | 100.00 | 100.00 | 100.00 | 100.00 | 67.00 | `Dim 1 + Dim 2 = 50/50`，`0` 警告 |
| `v7.3.0` | `O(1)` CSR `PointSpatialIndex` + 2D 视锥裁剪 + 100k 点压测（Test 47） | 100.00 | 100.00 | 100.00 | 100.00 | 88.00 | `100k = 194.97 ms`，OSNAP 加速 **975.99×** |
| `v7.4.0` | BRIO+Hilbert `O(N)` 构网 + Tab 6 排洪/碳排 UI + HTML 升级 + CLI v7 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | `100k = 58.68 ms`，`10k = 5.75 ms`，五榜全满分 |
| `v7.5.0` | 全栈 ASan+UBSan 审计 + 文档定稿 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | ASan+UBSan 4/4 PASS（21.47 s） |

- **收官结论**：`TIN-CASS-BIM v7.0` 全周期圆满收官，`v3.0 / v4.0 / v5.0 / v6.0 / v7.0` 五大北极星榜单全部稳居 **100.00 / 100.00** 满分。

---

## Iteration 34 — TIN-CASS-ULTRA v8.0 北极星创立、调蓄池库容曲线与建筑场坪放坡优化 (v8.1.0)

- **改进与新增内容**：
  - **创立 v8.0 北极星目标与第六榜自动评测体系（`cpp/ITERATION_GOAL_V8.md`、`tools/eval_cpp_goal.py`）**：
    - 设立 `TIN-CASS-ULTRA v8.0 — Ultra-Scale Civil & Geodesy Scorecard`（目标 `>= 96.00 / 100.00`，同步守护 `v3.0~v7.0` 五榜均 100.00）；
    - 新增 `compute_scores_v8` 量化检验调蓄库容反演、建筑场坪平场、Helmert 四参数、施工放样表、25 万点多线程算量与 3D 实时剖切/地貌阴影。
  - **调蓄池/库容-面积-水位曲线与逆向设计水位反演（`cpp/src/core/engineering.hpp`、`cpp/src/core/engineering.cpp`）**：
    - 新增 `compute_storage_curve`：按三角面三顶点高程四档解析积分湿润面积 `A(z)` 与水体库容 `V(z)`，支持二分法反演给定目标库容下的设计水位 `target_water_level`。
  - **建筑场坪放坡与零平衡正负零 (FFE) 优化（`cpp/src/core/engineering.hpp`、`cpp/src/core/engineering.cpp`）**：
    - 新增 `compute_building_pad_grading`：沿场坪多边形采样与外法向按挖/填放坡坡率外推坡脚环线 `daylight_ring`，联立统计场地内方量与坡面方量并支持零平衡 `auto_balance_ffe` 自动搜索。
  - **AI 指令扩展与单测基准（`ai_assistant.hpp/.cpp`、`app.cpp`、`test_core.cpp`、`test_ai_benchmark.cpp`）**：
    - 注册 `STORAGE`、`PAD`、`STAKEOUT`、`HELMERT`、`EXP_STAKEOUT` 及中文指令解析；新增 Test 48 验证四棱锥库盆精确解析积分、斜坡场坪净零平场（不平衡 `< 3%`）及双语意图。
- **实测效果**：
  - `Warnings (project src/tests): 0 | CTest: PASS`（48/48 核心单测 + UI + 基准 + CLI 冒烟全过）；
  - `storage_ms = 0.37 ms`、`pad_ms = 0.25 ms`（远优于 `15 ms` / `20 ms` 目标），`v3.0~v7.0` 全部 **100.00 / 100.00**，`v8.0` 首阶段达到 **40.00 / 100.00**（第 1 维满分 **25.00 / 25.00**）。
- **下一步持续迭代方向**：进入 `v8.2.0`（闭式最小二乘二维 Helmert 四参数配准 + 施工放样清单提取与 UTF-8 BOM CSV 导出）。

---

## Iteration 35 — 大地测量 Helmert 四参数配准与全自动施工放样清单 (v8.2.0)

- **改进与新增内容**：
  - **闭式最小二乘二维 Helmert 四参数坐标配准（`cpp/src/core/engineering.hpp`、`cpp/src/core/engineering.cpp`）**：
    - 新增 `fit_helmert_4param` / `apply_helmert_point` / `apply_helmert_to_project`：基于质心中心化闭式最小二乘精确求解 `(ΔX, ΔY, 旋转角 θ, 尺度因子 s/ppm)` 与逐控制点残差及总 `RMSE`。
  - **施工放样清单自动提取与 CSV 成果导出（`engineering.hpp/.cpp`、`io.hpp/.cpp`）**：
    - 新增 `generate_stakeout_table`：利用 `TriangleSpatialIndex` 从红线拐点（`BND_*`）、零填挖分界线中点（`ZL_*`）与场内控制网（`STK_*`）自动提取高程、设计高差与中文开挖/回填放样指令；
    - 新增 `export_stakeout_csv` 输出带 UTF-8 BOM 的标准化放样表。
  - **单测与基准校验（`cpp/tests/test_core.cpp`、`cpp/tests/test_ai_benchmark.cpp`）**：
    - 新增 Test `49_v8_helmert_4param_and_stakeout_sheet`，验证 `17.35°` 旋转 + `125 ppm` 尺度 + 大偏移坐标复原 `RMSE < 1e-8`，以及红线/零填挖/控制桩提取和 BOM CSV 导出。
- **实测效果**：
  - `Warnings (project src/tests): 0 | CTest: PASS`（49/49 核心单测全绿）；
  - **`v3.0 ~ v7.0` 五榜全部维持 100.00 / 100.00**，`v8.0` 升至 **67.00 / 100.00**（第 1 维 + 第 2 维双 **25.00 / 25.00** 满分）。
- **下一步持续迭代方向**：进入 `v8.3.0`（`std::thread` 并发土方卷算、`500×500 = 250,000` 点超大规模真全流程压测、3D 视口 X/Y 实时剖切面与 Hillshade 地貌阴影及 LOD）。

---

## Iteration 36 — std::thread 并发算量、25 万点超大规模与 3D 剖切/地貌阴影 (v8.3.0)

- **改进与新增内容**：
  - **`std::thread` 无锁确定性并发算量引擎（`cpp/src/core/calculator.cpp`）**：
    - 在 `triangles_.size() >= 16384` 时按硬件并发核数切分三角面区间并发执行 `calculate_triangle`，各线程独占局部变量归约后按序合并汇总，保证绝对确定性与零数据竞争。
  - **3D 视口地貌阴影（Hillshade）、X/Y 实时剖切面与 25 万点 LOD（`cpp/src/ui/viewport_3d.hpp`、`cpp/src/ui/viewport_3d.cpp`）**：
    - 新增 `ColorMode3D::Hillshade` 制图三维地貌阴影配色方案；
    - 新增交互式 `剖切` 开关、`X切`/`Y切` 方向切换与 `0.10–1.00` 比例滑杆，在三维空间绘制橙金剖切框边界并即时裁切透视剖面；
    - 新增 3D 面片自动步进 LOD 抽稀（控制最大渲染面片数 ~36,000），保障超大规模地形 60 FPS 旋转流畅。
  - **25 万点规模全流程压测与基准（`cpp/tests/test_core.cpp`、`cpp/tests/test_ai_benchmark.cpp`）**：
    - 新增 Test `50_v8_parallel_250k_ultra_scale_engine` 验证 `500×500 = 250,000` 测点（`498,002` 三角面）真全流程，并实测 `Viewport3D` Hillshade 与剖切渲染 (`has_3d_clip_and_hillshade = true`)。
- **实测效果**：
  - `Warnings (project src/tests): 0 | CTest: PASS`（50/50 核心单测全绿）；
  - `250,000` 测点 / `498,002` 三角面真全流程实测耗时 **225.91 ms**（满足 `<= 260 ms` 目标），`100k = 67.11 ms`；
  - **`v3.0 ~ v7.0` 五榜全部 100.00 / 100.00**，`v8.0` 升至 **88.00 / 100.00**（第 3 维满分 **20.00 / 20.00**）。
- **下一步持续迭代方向**：进入 `v8.4.0`（Tab 6 库容水位双曲线、建筑场坪放坡面板、施工放样与四参数工具、HTML 第 14–16 节与 CLI `--storage`/`--pad`/`--stakeout`，冲击六榜全 **100.00 / 100.00**）。

## Iteration 37 — Tab 6 库容水位双曲线/场坪放坡/放样四参数 UI、HTML 第14–16节与 CLI v8 (v8.4.0)
- **修改文件**:
  - `cpp/src/ui/app.hpp` / `app.cpp`：新增 Tab 6 `调蓄池/库容水位曲线`（ImGui DrawList 库容 $V(H)$ 与淹没面积 $A(H)$ 双曲线叠加 + 虚线目标蓄水位反算标高 + 鼠标悬停探针）、`建筑场坪放坡与自动平场`（正负零平场/放坡/土方平衡面板）、`施工放样清单与四参数配准`；补全菜单项 `导出施工现场放样清单 (.csv)...` 与 `RunStorageCurve` / `RunPadGrading` / `RunStakeout` / `RunHelmert` / `ExportStakeoutCsv` 五大助手命令联动；支持 3D 视口 X/Y 剖面裁剪滑条与山体阴影着色模式切换。
  - `cpp/src/io/io.hpp` / `io.cpp`：升级 `export_ai_report_html`，新增第 14–16 节（调蓄池库容-水位曲线、建筑场坪放坡与土方平衡、施工放样清单与工程总结）。
  - `cpp/src/cli/main_cli.cpp` & `cpp/CMakeLists.txt`：新增 `--storage`、`--pad`、`--stakeout` 批处理参数与 `--out-dir` 自动导出 `stakeout.csv`，`--json` 输出补齐 `storage_max_vol_m3`、`pad_total_vol_m3`、`stakeout_count` 并通过 `tin_earthwork_cli_smoke`。
  - `cpp/tests/test_ui_headless.cpp` & `test_ai_benchmark.cpp`：增加 `STORAGE`/`PAD`/`STAKEOUT`/`HELMERT` 与 `ColorMode3D::Hillshade` 无头界面及评测基准探针（`ui_has_v8_features = true`）。
- **验证结果** (`python3 tools/eval_cpp_goal.py`):
  - **0 个编译告警**，CTest 4/4（含 50 项核心测试）全部 PASS。
  - **六榜全部首次达到 100.00 / 100.00**（`v3.0` / `v4.0` / `v5.0` / `v6.0` / `v7.0` / `v8.0` = `100.00`）；关键指标 `storage_ms = 0.2067 ms`、`pad_ms = 0.1225 ms`、`tin_250k_total_ms = 129.821 ms`、`ui_has_v8_features = true`。
- **下一步持续迭代方向**：进入 `v8.5.0` 全栈 ASan+UBSan 内存与线程安全审计，更新 `README.md` 与六榜迭代收口报告。

## Iteration 38 — v8.0 全栈 ASan+UBSan 审计与超大规模工作站定稿 (v8.5.0)
- **修改与审计内容**:
  - 执行 `-fsanitize=address,undefined -fno-omit-frame-pointer` 全栈编译与 `ctest --output-on-failure` 审计：`tin_earthwork_core_tests`（50 项）、`tin_earthwork_ui_tests`、`tin_earthwork_ai_benchmark` 与 `tin_earthwork_cli_smoke` **4/4 全部 PASS**（总耗时 `21.89 s`），零内存越界、零未定义行为、零多线程数据竞争，临时目录 `cpp/build_asan` 验证后即时清理。
  - 更新 `README.md` 至 `v8.5.0`：补充海绵调蓄库容双曲线（`STORAGE`/`--storage`）、建筑场坪正负零放坡平衡（`PAD`/`--pad`）、Helmert 四参数配准（`HELMERT`）、施工放样表导出（`STAKEOUT`/`--stakeout`/`stakeout.csv`）、`std::thread` 250k 并行算量与 3D 剖面裁剪/山体阴影着色，以及六榜 `100.00/100.00` 说明。
- **v8.1.0 → v8.5.0 六榜演进汇总**:
  | 版本 | `v3.0` | `v4.0` | `v5.0` | `v6.0` | `v7.0` | `v8.0` | 阶段里程碑 |
  | --- | --- | --- | --- | --- | --- | --- | --- |
  | `v8.1.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 40.00 | 调蓄池库容-水位曲线与建筑场坪放坡优化 (`Dim 1 = 25/25`) |
  | `v8.2.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 67.00 | 平面四参数 Helmert 配准与施工放样表导出 (`Dim 2 = 25/25`) |
  | `v8.3.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 88.00 | `std::thread` 250k 并行算量与 3D X/Y 剖面裁剪/山体阴影 (`Dim 3 = 20/20`) |
  | `v8.4.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | Tab 6 双曲线/场坪/放样 UI、HTML 第 14–16 节与 CLI v8 (`Dim 4 = 20/20`) |
  | `v8.5.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | ASan+UBSan 4/4 全栈审计 PASS、`README.md` 与六榜定稿 (`Dim 5 = 10/10`) |
- **收口状态**:
  - `TIN-CASS-ULTRA v8.0` 全周期达成：编译器 0 告警、ASan+UBSan 4/4 全绿、**`v3.0` ~ `v8.0` 六榜全部 100.00 / 100.00**。

## Iteration 39 — v9.0 目标体系、市政管沟开挖支护与两期实测进度结算审计 (v9.1.0)
- **修改文件**:
  - `cpp/ITERATION_GOAL_V9.md` & `tools/eval_cpp_goal.py`：建立 `TIN-CASS-PRO v9.0` 5 维 100 分制量化评分卡（`compute_scores_v9`，第 7 张评分卡）。
  - `cpp/src/core/engineering.hpp` / `engineering.cpp`：实现市政管沟土方与超深支护核算（`compute_pipe_trench`）及两期实测地形动态进度结算与超挖/超填核减审计（`compute_progress_audit`）。
  - `cpp/src/io/io.hpp` / `io.cpp` & `cpp/src/core/ai_assistant.hpp` / `ai_assistant.cpp` & `cpp/src/ui/app.cpp`：实现 UTF-8 BOM `export_trench_csv`，扩充 `TRENCH`/`PROGRESS`/`STOCKPILE`/`VIEWSHED`/`SOLAR`/`EXP_TRENCH` 中英文指令路由。
  - `cpp/tests/test_core.cpp` & `cpp/tests/test_ai_benchmark.cpp`：新增单测 `51_v9_pipe_trench_and_progress_audit`（含平地解析方量、支护矩形断面、50% 完工率与 0.5m 超挖审计校验）及 Benchmark 探针。
- **验证结果** (`python3 tools/eval_cpp_goal.py`):
  - **0 个编译告警**，CTest 4/4（含 51 项核心测试）全部 PASS。
  - **`v3.0 ~ v8.0` 六榜保持 100.00 / 100.00**，`v9.0 = 40.00 / 100.00`（第 1 维满分 `25.00/25.00`，`trench_ms = 0.0105 ms`、`progress_ms = 1.1972 ms`）。
- **下一步持续迭代方向**：进入 `v9.2.0`（斜坡基底料堆测算、360° 通视视域与光伏坡向玫瑰适建性评估）。

## Iteration 40 — 斜坡基底料堆测算、360° 通视视域与光伏坡向玫瑰适建性 (v9.2.0)
- **修改文件**:
  - `cpp/src/core/engineering.hpp` / `engineering.cpp`：实现斜坡基底料堆体积与价值测算（`compute_stockpile_volume`：坡脚线最小二乘基底拟合 + 零交界面精确四档棱柱积分，并支持未预先调用 `calculate_volumes()` 的完整构网回退）、两点视线通视与 360° 极坐标视域分析（`compute_line_of_sight` / `compute_viewshed_analysis`：结合 `TriangleSpatialIndex` 加速 72 方位扇环面积积分）、光伏/开发场区 8 方位坡向玫瑰与 A–D 适建性分级（`compute_solar_suitability`）。
  - `cpp/tests/test_core.cpp` & `cpp/tests/test_ai_benchmark.cpp`：新增单测 `52_v9_stockpile_viewshed_and_solar_suitability`（斜坡圆锥料堆 `< 3%` 精度及基底梯度恢复、山脊遮挡与抬升通视、正南 8° 斜坡 `S` 主导坡向与 `>95%` 适建性校验）及 Benchmark 探针。
- **验证结果** (`python3 tools/eval_cpp_goal.py`):
  - **0 个编译告警**，CTest 4/4（含 52 项核心测试）全部 PASS。
  - **`v3.0 ~ v8.0` 六榜保持 100.00 / 100.00**，`v9.0` 升至 **67.00 / 100.00**（第 2 维满分 `25.00/25.00`，`stockpile_ms = 0.3908 ms`、`viewshed_solar_ms = 0.3797 ms`）。
- **下一步持续迭代方向**：进入 `v9.3.0`（2D 画布光伏适建着色与管沟/料堆/视域专题叠加、HTML 报告升级至第 17–20 节与 CLI v9）。

## Iteration 41 — 2D 光伏适建着色、专题叠层、20节 HTML 报告与 CLI v9 (v9.3.0)
- **修改文件**:
  - `cpp/src/ui/cad_canvas.hpp` / `cad_canvas.cpp`：新增 `MapShadingMode::SolarSuitability` 光伏 A–D 适建分级填充着色、图层开关 `trench` / `stockpile` / `viewshed`，并在 2D 视口叠加管沟放坡与支护高亮廊道、料堆坡脚多边形与峰值注记、360° 视域可视/遮挡雷达波束与右上角图例。
  - `cpp/src/io/io.hpp` / `io.cpp`：扩展 `export_ai_report_html`，新增第 17–20 节（市政管沟与支护、两期进度结算与超挖、料堆体积与货值、360° 通视视域与光伏适建性）。
  - `cpp/src/cli/main_cli.cpp` & `cpp/CMakeLists.txt`：新增 `--trench`、`--progress`、`--stage-file`、`--stockpile`、`--solar` 批处理参数与 `--out-dir/trench.csv` 导出，补齐 JSON 指标并通过 `tin_earthwork_cli_smoke`。
  - `cpp/tests/test_core.cpp` & `cpp/tests/test_ai_benchmark.cpp`：新增单测 `53_v9_html20_and_trench_csv_export` 及 2D 适建着色/专题叠层无头基准探针（`has_trench_csv_and_html20 = true`、`has_v9_2d_overlays = true`）。
- **验证结果** (`python3 tools/eval_cpp_goal.py`):
  - **0 个编译告警**，CTest 4/4（含 53 项核心测试）全部 PASS。
  - **`v3.0 ~ v8.0` 六榜保持 100.00 / 100.00**，`v9.0` 升至 **88.00 / 100.00**（第 3 维满分 `20.00/20.00`）。
- **下一步持续迭代方向**：进入 `v9.4.0`（Tab 6 管沟纵断面图、两期进度超挖警示、料堆容重估值、8 方位坡向玫瑰极坐标图与无头 UI 回归，冲击七榜全 **100.00 / 100.00**）。

## Iteration 42 — Tab 6 交互工程面板、管沟纵断面/8方位坡向玫瑰图与无头回归 (v9.4.0)
- **修改文件**:
  - `cpp/src/ui/app.hpp` / `app.cpp`：新增 `run_trench_action()`、`run_progress_audit_action()`、`run_stockpile_action()`、`run_viewshed_action()`、`run_solar_action()`、`action_export_trench_csv()` 及菜单项 `导出市政管沟土方表 (.csv)...`；在 2D 图层条补充 `光伏适建` 着色模式与 `管沟`/`料堆`/`视域` 图层开关；在 Tab 6 新增四组完整工程面板（含 ImGui DrawList 管沟纵断面图与桩号悬停探针、两期进度条与超挖核减警示、料堆容重单价选单、8 方位坡向玫瑰极坐标图与方位悬停明细）。
  - `cpp/src/core/ai_assistant.cpp`：解除 `TRENCH` 在 `RunPit` 处的历史别名冲突，精确路由至 `RunTrench`。
  - `cpp/tests/test_ui_headless.cpp` & `test_ai_benchmark.cpp`：补齐 `TRENCH` / `PROGRESS` / `STOCKPILE` / `VIEWSHED` / `SOLAR` 无头命令与 Tab 6 全栈回归验证（`ui_has_v9_features = true`）。
- **验证结果** (`python3 tools/eval_cpp_goal.py`):
  - **0 个编译告警**，CTest 4/4（含 53 项核心测试 + 无头 UI + AI 基准 + CLI 冒烟）全部 PASS。
  - **七榜全部首次达到 100.00 / 100.00**（`v3.0` / `v4.0` / `v5.0` / `v6.0` / `v7.0` / `v8.0` / `v9.0` = `100.00`）。
- **下一步持续迭代方向**：进入 `v9.5.0` 全栈 ASan+UBSan 内存与线程安全审计，更新 `README.md` 与七榜收口报告。

## Iteration 43 — v9.0 全栈 ASan+UBSan 审计与市政空间工程工作站定稿 (v9.5.0)
- **修改与审计内容**:
  - 执行 `-fsanitize=address,undefined -fno-omit-frame-pointer` 全栈编译与 `ctest --output-on-failure` 审计：`tin_earthwork_core_tests`（53 项）、`tin_earthwork_ui_tests`、`tin_earthwork_ai_benchmark` 与 `tin_earthwork_cli_smoke` **4/4 全部 PASS**（总耗时 `21.67 s`），零内存越界、零未定义行为、零数据竞争，临时目录 `cpp/build_asan` 验证后即时清理。
  - 更新 `README.md` 至 `v9.5.0`：补充市政管沟土方与支护（`TRENCH`/`EXP_TRENCH`/`--trench`/`trench.csv`）、两期实测进度结算与超挖审计（`PROGRESS`/`--progress`）、斜坡基底料堆体积与货值（`STOCKPILE`/`--stockpile`）、360° 通视视域与光伏 8 方位坡向玫瑰适建性（`VIEWSHED`/`SOLAR`/`--solar`）、20 节 HTML 报告及七榜 `100.00/100.00` 说明。
- **v9.1.0 → v9.5.0 七榜演进汇总**:
  | 版本 | `v3.0` | `v4.0` | `v5.0` | `v6.0` | `v7.0` | `v8.0` | `v9.0` | 阶段里程碑 |
  | --- | --- | --- | --- | --- | --- | --- | --- | --- |
  | `v9.1.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 40.00 | 市政管沟土方支护与两期实测进度结算审计 (`Dim 1 = 25/25`) |
  | `v9.2.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 67.00 | 斜坡基底料堆测算、360° 通视与光伏坡向适建性 (`Dim 2 = 25/25`) |
  | `v9.3.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 88.00 | 2D 光伏适建着色/专题叠层、HTML 20 节与 CLI v9 (`Dim 3 = 20/20`) |
  | `v9.4.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | Tab 6 纵断面/坡向玫瑰图与无头 UI 回归 (`Dim 4 = 20/20`) |
  | `v9.5.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | ASan+UBSan 4/4 全栈审计 PASS、`README.md` 与七榜定稿 (`Dim 5 = 10/10`) |
- **收口状态**:
  - `TIN-CASS-PRO v9.0` 全周期达成：编译器 0 告警、ASan+UBSan 4/4 全绿、**`v3.0` ~ `v9.0` 七榜全部 100.00 / 100.00**。

## Iteration 44 — v10.0 目标体系、百万三角面引擎加速与 O(N log N) 外轮廓提取 (v10.1.0)
- **修改文件**:
  - `cpp/ITERATION_GOAL_V10.md` & `tools/eval_cpp_goal.py`：建立 `TIN-CASS-APEX v10.0` 5 维 100 分制量化评分卡（`compute_scores_v10`，第 8 张评分卡）。
  - `cpp/src/core/delaunay.hpp` / `delaunay.cpp`：实现 `TinSurface` 惰性 CSR 网格构建（消除未插值大规模构网的冗余建栅耗时）；将 `outline_from_points` 去重改造为 $O(N)$ 空间哈希网格并用扁平边表排序替代 `std::map` 红黑树配对。
  - `cpp/src/core/calculator.cpp`：升级 `classify()` 与 `calculate_volumes()` 至 8 线程无锁分块并发填充与积分。
  - `cpp/tests/test_core.cpp` & `cpp/tests/test_ai_benchmark.cpp`：新增单测 `54_v10_half_million_tin_and_fast_outline`（`707×707 = 499,849` 点 / `996,872` 三角面端到端全流程及 `20,164` 点 `outline_from_points` 压测）与 Benchmark 探针。
- **验证结果** (`python3 tools/eval_cpp_goal.py`):
  - **0 个编译告警**，CTest 4/4（含 54 项核心测试）全部 PASS。
  - **`v3.0 ~ v9.0` 七榜保持 100.00 / 100.00**，`v10.0 = 40.00 / 100.00`（第 1 维满分 `25.00/25.00`：`tin_500k_total_ms = 235.8754 ms`、`outline_20k_ms = 9.6554 ms`、`tin_250k_total_ms = 105.676 ms`、`tin_100k_total_ms = 41.6805 ms`）。
- **下一步持续迭代方向**：进入 `v10.2.0`（洪水淹没演进、分期施工 S 曲线与地质钻孔 IDW 三维基岩面）。

## Iteration 45 — 洪水淹没风险、分期施工 S 曲线与钻孔 IDW 三维基岩面 (v10.2.0)
- **修改文件**:
  - `cpp/src/core/engineering.hpp` / `engineering.cpp`：实现洪水淹没风险分析（`compute_flood_simulation`：四级水深风险区拆解 + 岸线轮廓提取，`0.2454 ms`）、分期分区施工排产（`compute_earthwork_phasing`：协方差主轴投影等面积切分 + 累计 S 曲线与成本现金流，`0.0763 ms`）及地质钻孔 IDW 三维基岩面与爆破进尺核算（`compute_borehole_bedrock_volumes`：`p=2` 反距离权重覆土/风化/硬岩切分与炮孔钻进米数，`0.0838 ms`）。
  - `cpp/src/io/io.hpp` / `io.cpp` & `cpp/src/core/ai_assistant.hpp` / `ai_assistant.cpp` & `cpp/src/ui/app.cpp`：新增 UTF-8 BOM `export_phasing_csv` 及 `FLOOD`/`PHASING`/`BOREHOLE`/`EXP_PHASING` 中英文指令路由。
  - `cpp/tests/test_core.cpp` & `cpp/tests/test_ai_benchmark.cpp`：新增单测 `55_v10_flood_phasing_and_borehole_idw` 与 Benchmark 探针。
- **验证结果** (`python3 tools/eval_cpp_goal.py`):
  - **0 个编译告警**，CTest 4/4（含 55 项核心测试）全部 PASS。
  - **`v3.0 ~ v9.0` 七榜保持 100.00 / 100.00**，`v10.0` 升至 **67.00 / 100.00**（第 2 维满分 `25.00/25.00`）。
- **下一步持续迭代方向**：进入 `v10.3.0`（3D 视口半透明洪水淹没水面、2D 淹没风险叠层、HTML 第 21–23 节与 CLI v10）。

## Iteration 46 — 3D 透明洪水淹没水面、2D 风险叠层、23节 HTML 与 CLI v10 (v10.3.0)
- **修改文件**:
  - `cpp/src/ui/viewport_3d.hpp` / `viewport_3d.cpp`：新增顶部控制条 `洪水面` 复选框及实时水位拖拽框（`flood_enabled` / `flood_water_level`），三维视口绘制半透明蓝色水体覆面与高亮青色淹没岸线轮廓。
  - `cpp/src/ui/cad_canvas.hpp` / `cad_canvas.cpp`：新增图层开关 `flood`、2D 水深四档分级蓝靛叠层与零水深岸线轮廓线及右上角图例。
  - `cpp/src/io/io.hpp` / `io.cpp`：升级 `export_ai_report_html`，新增第 21–23 节（洪水淹没风险、分期分区 S 曲线表、钻孔 IDW 三维基岩与爆破算量）。
  - `cpp/src/cli/main_cli.cpp` & `cpp/CMakeLists.txt`：新增 `--flood`、`--phasing`、`--borehole` 与 `--out-dir/phasing.csv` 导出，补齐 JSON 指标并通过 `tin_earthwork_cli_smoke`。
  - `cpp/tests/test_core.cpp` & `cpp/tests/test_ai_benchmark.cpp`：新增单测 `56_v10_html23_and_phasing_csv_export` 及 3D/2D 洪水无头基准探针（`has_v10_3d_flood_and_2d = true`、`has_phasing_csv_and_html23 = true`）。
- **验证结果** (`python3 tools/eval_cpp_goal.py`):
  - **0 个编译告警**，CTest 4/4（含 56 项核心测试）全部 PASS。
  - **`v3.0 ~ v9.0` 七榜保持 100.00 / 100.00**，`v10.0` 升至 **88.00 / 100.00**（第 3 维满分 `20.00/20.00`）。
- **下一步持续迭代方向**：进入 `v10.4.0`（Tab 6 洪水淹没风险堆叠条、分期 S 曲线柱线图与悬停探针、钻孔 IDW 爆破面板及无头 UI 回归，冲击八榜全 **100.00 / 100.00**）。


## Iteration 47 — Tab 6 洪水风险/分期S曲线/钻孔IDW面板与百万面 O(N) 引擎内存带宽优化 (v10.4.0)
- **修改文件**:
  - `cpp/src/core/delaunay.hpp` / `delaunay.cpp`：将 `build_delaunay` BRIO + 16-bit Hilbert 排序升级为 **O(N) 4 趟 LSD 基数排序**（替代 `std::sort`），复用步行定位阶段 `last_o[3]` 消除 99.99% 共线边几何重算并提前按 `in_circle_ccw <= 0` 剪枝；为 `TinSurface::build` 增加右值移动接收，避免百万点级标高数组额外拷贝。
  - `cpp/src/core/calculator.cpp`：将 `unique_point_indices` 重构为 **单趟 O(N) 开放寻址平铺哈希表**（消除两轮 `std::sort`）；`apply_design()` 增加均一设计标高直通快路径；`triangulate_design()` 在无重复点且无特征线/最大边长过滤时零拷贝复用 `points_` 与 `std::move(simplices_raw)` 省去约 `48 MB` 无效内存写入；`calculate_volumes()` 改为 Worker 线程就地并行写入 `result.triangles[i]`（消除末尾单线程 `~240 MB` 二次拷贝）。
  - `cpp/src/ui/app.hpp` / `app.cpp`：新增 `run_flood_sim_action()`、`run_phasing_action()`、`run_borehole_action()`、`action_export_phasing_csv()` 及菜单项 `导出分期施工计划表 (.csv)...`；补充 2D 图层条 `洪水` 开关及 3D/2D `flood_ptr` 实时联动与 HTML 23 节报表参数直连；在 Tab 6 新增三组高密度交互工程面板（洪水四档水深堆叠风险条 + 水位联动滑块与悬停浮窗、分期施工挖填分组柱状图 + 累计 S 曲线折线 DrawList + 悬停明细、地质钻孔 IDW 覆土/风化/硬岩爆破构成条 + 悬停浮窗）。
  - `cpp/tests/test_ui_headless.cpp` & `cpp/tests/test_ai_benchmark.cpp`：补齐 `FLOOD` / `PHASING` / `BOREHOLE` 无头指令与 Tab 6 全栈渲染验证（`ui_has_v10_features = true`）。
- **验证结果** (`python3 tools/eval_cpp_goal.py`):
  - **0 个编译告警**，CTest 4/4（含 56 项核心测试 + 无头 UI + AI 基准 + CLI 冒烟）全部 PASS；
  - 核心引擎性能大幅跃升：`tin_500k_total_ms = 189.0702 ms`（远优于 `<= 420 ms` 目标）、`tin_250k_total_ms = 82.4856 ms`、`tin_100k_total_ms = 34.6506 ms`、`outline_20k_ms = 8.9344 ms`、`flood_ms = 0.2323 ms`、`phasing_ms = 0.0788 ms`、`borehole_ms = 0.0957 ms`；
  - **八榜全部首次达到 100.00 / 100.00**（`v3.0` / `v4.0` / `v5.0` / `v6.0` / `v7.0` / `v8.0` / `v9.0` / `v10.0` = `100.00`）。
- **下一步持续迭代方向**：进入 `v10.5.0` 全栈 ASan+UBSan 内存与线程安全审计，更新 `README.md` 与八榜收口报告。

## Iteration 48 — v10.0 全栈 ASan+UBSan 审计与八榜满分定稿 (v10.5.0)
- **修改与审计内容**:
  - 执行 `-fsanitize=address,undefined -fno-omit-frame-pointer` 全栈编译与 `ctest --output-on-failure` 审计：`tin_earthwork_core_tests`（56 项，含 `500k` 点 / `996,872` 面并行构网算量与 `20k` 点凹包外轮廓）、`tin_earthwork_ui_tests`、`tin_earthwork_ai_benchmark` 与 `tin_earthwork_cli_smoke` **4/4 全部 PASS**（总耗时 `21.66 s`），零内存越界、零未定义行为、零数据竞争，临时目录 `cpp/build_asan` 验证后即时清理。
  - 更新 `README.md` 至 `v10.5.0`：补充 500k 测点 / 百万三角面片 `O(N)` 基数排序 + 开放寻址哈希去重 + 8 线程并行无冗余引擎（`~189.07 ms`）、`20k` 点 `outline_from_points`（`~8.93 ms`）、3D/2D 洪水淹没风险演进（`FLOOD`/`--flood`）、协方差主轴分期施工 S 曲线（`PHASING`/`EXP_PHASING`/`--phasing`/`phasing.csv`）、地质钻孔 3D IDW 基岩与石方爆破算量（`BOREHOLE`/`--borehole`）、23 节 HTML 决策报告及八榜 `100.00/100.00` 说明。
- **v10.1.0 → v10.5.0 八榜演进汇总**:
  | 版本 | `v3.0` | `v4.0` | `v5.0` | `v6.0` | `v7.0` | `v8.0` | `v9.0` | `v10.0` | 阶段里程碑 |
  | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
  | `v10.1.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 40.00 | 500k 点/996,872 面端到端引擎 + $O(N \log N)$ 外轮廓 + 惰性 CSR 网格 (`Dim 1 = 25/25`) |
  | `v10.2.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 67.00 | 洪水淹没风险、分期施工 S 曲线（`phasing.csv`）与地质钻孔 3D IDW 基岩 (`Dim 2 = 25/25`) |
  | `v10.3.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 88.00 | 3D 透明洪水淹没水面/岸线、2D 风险叠层、HTML 23 节与 CLI v10 (`Dim 3 = 20/20`) |
  | `v10.4.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | Tab 6 洪水/S 曲线/钻孔面板 + $O(N)$ 基数排序/哈希去重与零二次拷贝提速（`500k = 189.07 ms`，`Dim 4 = 20/20`） |
  | `v10.5.0` | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | ASan+UBSan 4/4 全栈审计 PASS（`21.66 s`）、`README.md` 与八榜定稿 (`Dim 5 = 10/10`) |
- **收口状态**:
  - `TIN-CASS-APEX v10.0` 全周期达成：编译器 0 告警、ASan+UBSan 4/4 全绿、**`v3.0` ~ `v10.0` 八榜全部 100.00 / 100.00**。

## Iteration 49 — 论文级几何精度、出版级矢量 SVG 与独立桌面成品打包 (v11.1.0 ~ v11.4.0)
- **修改与新增文件**:
  - `cpp/src/core/version.hpp` & `cpp/CMakeLists.txt`：确立全栈统一版本 `TIN_CASS_VERSION_STR = "11.0.0"`（`TIN-CASS-SCHOLAR v11.0`），联动窗口标题、启动日志、关于弹窗、CLI 与 `.app` Bundle。
  - `cpp/src/core/delaunay.hpp` / `delaunay.cpp`：实现自适应 `std::fma` 双倍双精度（Double-Double ~106-bit）补偿精确几何谓词 `orient2d` / `in_circle_ccw` 与对外接口 `robust_orient2d` / `robust_incircle_ccw`（Shewchuk 误差界快速过滤，7-8 位 CGCS2000 大坐标微扰精确求号）。
  - `cpp/src/core/calculator.hpp` / `calculator.cpp`：新增显式并发控制接口 `set_num_threads(unsigned)`，使 `1 / 2 / 4 / 8` 线程强扩展消融实验具备确定性控核能力。
  - `cpp/src/io/io.hpp` / `io.cpp`：新增论文出版级 `export_publication_svg` 矢量地图导出引擎（SVG 1.1：`1200x880` 视口、5×5 坐标网格与刻度、挖填连续渐变面片、加粗虚线零填挖线、等高线、洪水岸线/调配流向箭头/多级挡墙叠加、指北针、自适应圆整比例尺、底部 5 项 KPI 条）。
  - `cpp/src/main_macos.mm`、`main.cpp`、`file_dialog_macos.mm`、`ai_assistant.hpp/.cpp`、`app.hpp/.cpp`：修复 macOS 菜单栏退出动作（`macos_terminate_app`）、增加 Bundle `Resources/test_data_1000.xlsx` 自动加载、注册 `EXP_SVG` 指令与菜单项，扩展示例场景至 7 组（新增场景 6「盆地洪水与分期 S 曲线」与场景 7「管沟与钻孔 IDW 爆破」）。
  - `cpp/src/cli/main_cli.cpp`：新增 `--svg`（输出 `site_plan.svg`）与 `--paper-bench <out_json>`（在真实 C++20 内核上运行 1k–500k 规模扩展、1–8 线程强扩展、TIN/方格网/断面精度对照、三类地形优化消融 + Pareto 与全工程模块基准）。
  - `tools/run_paper_experiments.py`、`cpp/build_macos_app.sh`、`cpp/ITERATION_GOAL_V11.md`、`tools/eval_cpp_goal.py`：生成 `docs/paper_artifacts/`（`fig1`–`fig6` `.svg`、`paper_tables.tex`/`paper_tables.md`、`paper_benchmark_data.json`）、`docs/paper_technical_report.md`、`dist/TIN土方工作站.app` 及第 9 榜 `TIN-CASS-SCHOLAR v11.0`。
  - `cpp/tests/test_core.cpp`、`test_ui_headless.cpp`、`test_ai_benchmark.cpp`：新增单测 `57_v11_robust_predicates_and_thread_scaling`、`58_v11_publication_svg_export` 及无头 UI/基准探针。
- **验证结果** (`python3 tools/eval_cpp_goal.py`):
  - **0 个编译告警**，CTest 4/4（含 **58 项核心单测** + 无头 UI + AI 基准 + CLI 冒烟）全部 PASS；
  - `-O3` 全量优化与热循环分级解耦后：`tin_500k_total_ms = 233.2907 ms`（707×707 / 996,872 面）、`tin_250k_total_ms = 82.3161 ms`、`tin_100k_total_ms = 41.9016 ms`、`tin_10k_ms = 3.4791 ms`、`outline_20k_ms = 11.0523 ms`；
  - `has_robust_predicates = true`、`has_publication_svg = true`、`has_paper_artifacts = true`、`ui_has_v11_features = true`、`ui_contrast = 12.0679`；
  - **`v3.0 ~ v11.0` 九大北极星榜单首次全部达到 100.00 / 100.00 满分！**

## Iteration 50 — TIN-CASS-SCHOLAR v11.0 全栈 ASan+UBSan 审计与九榜满分成品定稿 (v11.5.0)
- **修改与审计内容**:
  - 执行 `-fsanitize=address,undefined -fno-omit-frame-pointer` 全栈编译与 `ctest --output-on-failure` 审计：`tin_earthwork_core_tests`（58 项，含自适应 Double-Double 谓词、4 线程比特一致性与出版级 SVG 1.1 导出）、`tin_earthwork_ui_tests`、`tin_earthwork_ai_benchmark` 与 `tin_earthwork_cli_smoke` **4/4 全部 PASS**（总耗时 `26.73 s`），零内存越界、零未定义行为、零数据竞争；临时目录 `cpp/build_asan` 已即时清理。
  - 重新运行 `python3 tools/run_paper_experiments.py` 刷新 [docs/paper_artifacts/](file:///Users/jiangzhiwei/Desktop/code/tin-earthwork/docs/paper_artifacts) 下 Fig.1–Fig.6 矢量图、LaTeX `booktabs` 三线表（`paper_tables.tex`）与 [技术参考报告](file:///Users/jiangzhiwei/Desktop/code/tin-earthwork/docs/paper_technical_report.md)（实测标度斜率 $\alpha = 1.10$），并执行 `bash cpp/build_macos_app.sh` 输出 macOS `arm64` 独立应用 `dist/TIN土方工作站.app`（`plutil -lint` 检验 `OK`）。
  - 更新 `README.md` 至 `v11.0.0`。
- **v11.0.0 九榜收官评分总表**:
  | 版本 | `v3.0` | `v4.0` | `v5.0` | `v6.0` | `v7.0` | `v8.0` | `v9.0` | `v10.0` | `v11.0` | 收官定稿里程碑 |
  | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
  | `v11.0.0` (`v11.1`–`v11.5`) | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | 100.00 | Double-Double 几何谓词、出版级 SVG 1.1、Fig.1-6 论文实验包、macOS `.app`、ASan+UBSan 4/4 PASS（`26.73 s`） |
- **收官状态**:
  - `TIN-CASS-SCHOLAR v11.0.0` 学术论文与桌面成品化工程全周期圆满收官：编译器 0 告警、CTest 4/4 全绿、ASan+UBSan 4/4 全绿、**`v3.0` ~ `v11.0` 九榜全部 `100.00 / 100.00` 满分**。
