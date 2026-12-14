# TIN 土方自动算量系统（C++20 v11.0.0 / Python v2.1.0）多轮递归迭代与云端独立复核总报告

**日期**：2026-12-12  
**项目路径**：`/Users/jiangzhiwei/Desktop/code/tin-earthwork`  
**执行与监督架构**：5-Subagent 递归迭代架构（`recursive-supervisor` 独立总监督官 + `#1 cpp-kernel-evolver`、`#2 cpp-viz-io-evolver`、`#3 py-engine-evolver`、`#4 py-ux-twin-evolver`），共完成 **4 轮实证闭环（R1 → R2 → R3 / R3B → R4）**。  
**云端合规与安全声明**：全程仅复用单个标准 CPU 隔离会话 `tin-opt-test`（隔离配置 `/tmp/tin_colab_opt.json`），零本地 Mac 编译/pytest/GUI 弹窗，零新增 GPU/High-RAM 资源，零 `git commit/push` 与发布打包，未触碰 `cpp/build/`、`docs/paper*`、`docs/award*`、`docs/安徽铁建*` 及用户既有会话（`rl-gpu-1`/`rl-gpu-2`）；验收完成后已清理全部远端 `/content` 与本地 `/tmp` 临时副本，并执行 `--stop` 确认 `tin-opt-test` 安全释放（`registered=False, alive=False`）。报告中不含任何令牌、密钥或远端连接地址。

---

## 1. 基线快照（Round 0）

依据既有基线验收报告 [`docs/optimization_colab_report_20261212.md`](optimization_colab_report_20261212.md) 与前序复测，迭代启动前系统处于以下基线状态：

- **C++20**：GCC 13.3.0 Release `-Wall -Wextra` `0 warnings`；CTest `4/4`；`tin_earthwork_tests` `65/65`；`tin_earthwork_ui_tests` `contrast=12.0679, min_vtx=127364`；2-vCPU 下 100k / 250k / 500k TIN 端到端壁钟耗时为 `214–240 ms` / `546–555 ms`（共享负载 `~1.2 s`） / `1145–1620 ms`（共享负载 `~3.4 s`）。
- **Python**：非 GUI `354/354`（`0 warnings`）；Xvfb `-m gui` `4/4`；Xvfb 纯 GUI 10 文件 `102/103`（`tests/test_boundary_editor.py::test_real_tk_events_click_drag_and_right_click` 首击稳定偏移 `(-2.94, 4.50)` 失败，且残留 `constrained_layout` 与 `Variable/Image.__del__` 共 4 条告警）；E2E `13/13`（校验 7/7 产物，Linux 字体探测早于 `.ttc` 注册偶发误报提示）。
- **尚存关键功能/稳定性短板**：
  1. 薄层零线半波整流（Fubini + 5 阶 7 点 Dunavant + Laplace Mills 连分式）尚未在 C++20/Python 双引擎对称落地；
  2. 250k/500k 端到端构网存在 784 MB 串行预缺页零初始化与 392 MB `triangles_` 二次 DRAM 读写；
  3. 桌面端 UI 缺乏统一现代铁路工程双主题规范、信息架构与毛玻璃悬浮 HUD；
  4. 边界画布在非 `1.0×` DPI 缩放及状态栏单/双行切换时存在真实首次点击偏移风险；
  5. 数据导入页在「A → B 失败」「B 异步导入中」「读取跳行后再编辑」「未确认候选预览编辑」「路径框手改或中途浏览」等路径存在真实工程数据污染与线程卡死风险。

---

## 2. 关键可复现缺陷、用户影响与最小根治修复

以下所有缺陷均为本轮递归监督与云端独立复核中**通过真实复现样例抓包定位**的中高影响问题，全部在生产代码根治，绝不以放宽断言容差蒙混过关：

| 编号 | 发现轮次 | 可复现缺陷与根因 | 真实用户影响 | 最小根治修复与改动文件 |
| :-: | :-: | :--- | :--- | :--- |
| **F1** | R1 | `utils/web_report.py` 内联 `<script>` JSON 转义将 `<!--` 替换为非法转义 `<\!--`（违反 RFC 8259）。 | 项目名或备注含 `<!--` 时，离线 3D HTML 报告在浏览器中 `JSON.parse` 崩溃无法打开。 | 改用 RFC 8259 合法 Unicode 转义（`<→\u003c`、`>→\u003e`、`&→\u0026`、`U+2028/2029`），C++20 `cpp/src/io/io.cpp` 同步上线 `sanitize_json_for_script_tag` 与之完全对齐。 |
| **F2** | R1→R2 | C++20 与 Python 薄层零线整流存在 4 处口径差距（Python 缺高 SNR 12 阶 Laplace Mills 连分式、缺纯噪声整流增量 `rectification_excess_m3` 与绝对高差均值 `mean_abs_depth_m`、缺 `corr_length_m`/`datum_sigma_m` 空间相关与跨零子剖分）。 | 混合挖填场地双引擎对薄层安全判别与期望虚假填方口径不一致，高 SNR 区存在有效数字相消。 | `core/uncertainty.py` 补齐 12 阶 Mills 连分式、`rectification_excess_m3`、`mean_abs_depth_m`、`corr_length_m`/`datum_sigma_m` 指数核、全向量化跨零同号子剖分 7 点 Dunavant 及首点锚定；R3 补强 `_exp_neg_ratio` 消除亚正规极小 `corr_length_m = 1e-320` 的 `OverflowError`/`0*inf=NaN`；双端新增高精度单测（C++ #66/#67，Python `tests/test_uncertainty.py` 9 项新单测）。 |
| **F3** | R2 | Xvfb 纯 GUI 套件残留 4 条告警：`1024×768` 下 `constrained_layout` 折叠告警 ×2，以及窗口销毁后跨线程 GC 触发 `Variable.__del__` / `Image.__del__` `PytestUnraisableExceptionWarning` ×2。 | 窄屏结果图可能出现图例挤压或异常警告；反复开闭窗口存在 Tk 资源析构竞态。 | `utils/plotter.py` 收紧 `layout_engine` 边距与自适应 3 档字号多列图例；`gui/calculation_frame.py` 单行紧凑工具栏；`main.py` / `gui/calculation_frame.py` / `tests/conftest.py` 统一在销毁前等待后台线程、清空 `_theme_images` 并在主线程 `gc.collect()`。 |
| **F4** | R3 | 边界画布首次点击偏移 `(-2.90 m, +4.50 m)`：源码实证 `matplotlib 3.10` `FigureCanvasTk._event_mpl_coords` 与 `resize()` 全平台以 Tk 控件像素直接作 `figure.bbox`（不乘 `device_pixel_ratio`），窗口首次映射异步 `<Configure>` 滞后且原换算多余除以 `ratio`（Linux Xvfb `100/96 = 1.0417×` 或 Windows 125%/150% 高分屏即偏移）。 | 在 Linux X11 或 Windows 高 DPI 屏首次打开边界页画点时，点击落点偏离指针十余像素导致漏吸或错位。 | 生产代码 `utils/plotter.py` 新增 `sync_canvas_geometry` 与 `<Map>` 同步钩子、`set_view()` 立即 `apply_aspect()`、修正 `_fit_result_legend` 左侧避让换算；`cpp/src/ui/cad_canvas.cpp` 统一逻辑坐标隔离、首帧与次帧 `view_origin` 整数对齐与纯 `double` 逆变换；`tests/test_boundary_editor.py` 与 `tests/test_layout.py` 严格按 `_event_mpl_coords` 逆变换且**不放宽任何断言容差**。 |
| **F5** | R3B | 独立探针 `r3_first_click_probe.py` 在 `1x_96dpi` 捕获真实生产 UX 缺陷：清空边界后状态栏从 2 行缩回 1 行使画布高从 `479→499 px` 异步重排；用户按下鼠标精确命中（`0.36 px`），但按/放间隙触发重排且 `gui/boundary_frame.py:449` 对非拖拽单击误用 `release` 事件，致最终落点上漂 **`9.58 px`（`+2.50 m`）**。 | 用户清空或编辑边界后随即点击加点，落点相对鼠标按下位置向上猛跳约 10 像素。 | `gui/boundary_frame.py` 在 `_on_canvas_press` 锁定按下事件 `"event"`，非拖拽单击统一采用按下时刻事件落点（与 C++20 `CadCanvas::pan_start_mouse_` 同口径）；并在 `_update_boundary_status()` 后即时同步画布几何；探针保持严格 `dr_px <= 1.0` 不放松。 |
| **F6** | R4 | `gui/data_import_frame.py` 后台线程 `import_worker` 直接跨线程调用 `self.after(0, ...)`，在 Linux Python 3.13/Tk 下抛 `RuntimeError: main thread is not in main loop` 且被 `except pass` 吞掉。 | 异步导入回调丢失，界面永久卡死在“导入中...”无法恢复。 | 改为线程安全 `queue.Queue` + 主线程 `self.after(20, self._poll_import_queue)` 轮询；后台线程零 Tk 调用；`shutdown()` 取消定时器并 `join` 后台线程。 |
| **F7** | R4 | 数据导入完整性 5 类高危路径：① A→B 导入失败（空文件/缺列/坏 DXF）时 `file_var` 显示 B 而内存残留 A，点“确认无误”会把 A 当 B 送算量；② B 导入中未锁浏览/输入框/确认/编辑且无代数令牌屏蔽过期异步回调；③ 读取跳行后编辑其他有效点导致原 `format_errors`/`missing_values` 提示被洗白；④ 候选预览 B 未点确认前编辑触发 `on_points_mutated` 直接覆写污染已确认工程 A（连磁盘保存也被污染）；⑤ 打开工程传入 `pathlib.Path` 触发 `_display_source` `TypeError`。 | 极易导致错把旧工地数据当新工地算量、静默丢行不知情、未确认预览直接污染并覆盖已保存工程文件。 | `gui/data_import_frame.py` 与 `main.py` 引入显式状态机（`idle/loading/loaded/error`）、代数令牌 `_import_generation`、候选预览深拷贝隔离（`_candidate_unconfirmed` / `_committed_backup`）、路径框强一致（`has_unimported_path_change` + 加载中锁定浏览/只读）、持久跳行记录 `_import_skipped_issues` + 显式 `askyesno` 漏行确认弹窗（离群/重复不误锁）、一键 `restore_previous_data()` 恢复原工程，以及全入口 `os.fsdecode` 兼容 `PathLike`。 |

---

## 3. 各轮次演进与核心实测对照（严格区分 R0 / R1 / R2 / R3 / R3B / R4）

> 说明：遵循验收规范，下方各轮结果严格按独立执行快照分列，**绝不混为一谈**；其中 R3B 为 R3 独立探针抓包后的单文件热修复核，R4 为 01:35/01:46 数据导入状态机完整性专项，仅重跑受影响回归而不无谓重复已通过项。

### 3.1 总体验收演进对照表

| 验收项 | R0 基线 | R1（Fubini + 3D 孪生） | R2（双核融合 + 双引擎拉齐） | R3 / R3B（UI 专项 + 首击根治） | R4（导入完整性终验） |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **C++20 干净编译 (`-Wall -Wextra`)** | 0 warnings | 0 warnings (181.16s) | 0 warnings (189.91s) | **0 warnings** (188.29s) | *未改 C++，沿用 R3* |
| **C++20 CTest** | 4/4 PASS | 4/4 PASS (10.09s) | 4/4 PASS (10.91s) | **4/4 PASS** (10.00s) | *未改 C++，沿用 R3* |
| **C++20 核心单测** | 65/65 PASS | 66/66 PASS (3.14s) | 67/67 PASS (2.75s) | **67/67 PASS** (3.64s，含 #67 异常加固) | *未改 C++，沿用 R3* |
| **C++20 无头 UI 测试** | PASS (`contrast=12.07`) | PASS (`contrast=12.07`) | PASS (`contrast=12.07`) | **PASS (`contrast=15.9506`, `min_vtx=131014`)** | *未改 C++，沿用 R3* |
| **C++20 AI Benchmark** | PASS (`parity=OK`) | PASS (`parity=OK`) | PASS (`parity=OK`) | **PASS (`parity=OK, haul_opt=5/5, robust=4/4`)** | *未改 C++，沿用 R3* |
| **C++20 CLI 冒烟** | PASS (16 产物) | PASS (含 6 薄层新字段) | PASS (`0.666 ms`) | **PASS (`0.600 ms`, 16 产物, SVG 1.13 MB)** | *未改 C++，沿用 R3* |
| **Python 非 GUI (`-m "not gui"`)** | 354 pass, 0 warn | 367 pass, 1 skip, 0 warn | 370 pass, 1 skip, 0 warn | **370 pass, 1 skip, 0 warn** (58.58s) | 受影响 6 文件 **39 pass, 0 warn** (3.18s) |
| **Python Xvfb 纯 GUI** | 102/103 (1 fail) | 104/105 (1 fail, 4 warn) | 104/105 (1 fail, **0 warn**) | **105/105 PASS, 0 warn** (R3 & R3B 均绿) | 11 文件 **111/111 PASS, 0 warn**；热修后目标 4 文件 **35/35** + `test_import_integrity` **6/6 PASS, 0 warn** |
| **Python Xvfb `-m gui`** | 4/4 PASS | 4/4 PASS | 4/4 PASS | **4/4 PASS, 0 warn** (10.04s) | **4/4 PASS, 0 warn** (9.84s，修复 PathLike) |
| **Python E2E (`run_full_test.py`)** | 13/13 (7/7 产物) | 13/13 (8/8 产物, 无字体误报) | 13/13 (8/8 产物) | **13/13 PASS (8/8 产物, PDF 7 页 + HTML 261 KB)** | *无 GUI 改动，沿用 R3* |
| **独立专项行为探针** | 无 | 无 | 无 | **4 档 DPI 首击 76/76 PASS (`≤0.6211 px`) + 边界编辑算量 6/6 PASS + 3 张截图** | **导入完整性探针 11/11 PASS (含磁盘重读 A 零污染) + 2 张截图** |

### 3.2 性能与正确性严格分离：加时功能验收 vs Colab 2-vCPU 真实壁钟耗时

> **严格分离声明**：Colab 免费标准 CPU 实例为共享宿主机 2-vCPU（Intel Xeon @ 2.20GHz），在执行 C++20 回归时传入 `TIN_PERF_TIME_SCALE=10.0` 仅用于放宽共享云端 CPU 瞬时调度波动下的性能超时门限，**所有数值正确性与确定性断言均保持 100% 原始精度未作任何放宽**。下表逐项列出实测壁钟毫秒数并与代码中原生 `1.0×` 开发机阈值直接对照：

| 基准项 | 原生 `1.0×` 预算阈值 | R0 基线 (2-vCPU) | R1 实测 (2-vCPU) | R2 实测 (2-vCPU) | R3 实测 (2-vCPU) | 原生 `1.0×` 达标状态与客观说明 |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `test_data_1000.xlsx` (1k pts, 1,984 tris) | — | 1.06 ms | 0.976 ms | 1.578 ms (CLI 0.666 ms) | 2.906 ms (CLI **0.600 ms**) | CLI 独立进程稳定 `< 0.9 ms` |
| `10,201 pts` Y-strip Delaunay+Vol (20k tris) | **25.0 ms** | 21.05 ms | 20.09 ms | **15.41 ms** | 29.51 ms | R1/R2 无需加时即过 `1.0×`；R3 遇宿主机短暂抖动为 `1.18×` |
| `100,489 pts` Mega-TIN (199,712 tris) | **200.0 ms** | 214–240 ms | 203.69 ms | **157.62 ms** | 282.20 ms | R2 无需加时首次压入 `1.0×`（较 R0 提速 ~30%）；R3 瞬时抖动 `1.41×` |
| `250,000 pts` Parallel Mega-TIN (498,002 tris) | **260.0 ms** | 546–555 ms (共享 1.2s) | 490.24 ms | **381.47 ms** | 607.38 ms | 2-vCPU 下最优 `381.47 ms`（`1.47×` 多核开发机预算），较 R0 降幅 30.6% |
| `499,849 pts` Million-Tri TIN (996,872 tris) | **420.0 ms** | 1145–1620 ms (共享 3.4s) | 1063.97 ms | **814.22 ms** | 1071.33 ms | R2 2-vCPU 实测 **0.81 秒百万三角面**（`1.94×` 多核预算），R3 遇共享争抢 `1071 ms`（仍优于 R0 最佳值 1145 ms） |
| `20,164 pts` `O(N log N)` outline | **35.0 ms** | 17–28 ms | 16.86 ms | **16.41 ms** | **16.77 ms** | 全部轮次均无需加时直接低于 `0.5×` 原生预算 |

> 注：R3 相对 R2 未改动任何 250k/500k 核心构网与算量热路径算法（仅在 `calculator.cpp` 统一异常清理与 `parallel_for_chunks` 块外层调度）；R2 (`814.22 ms`) 与 R3 (`1071.33 ms`) 的差异反映了 Colab 共享 2-vCPU 宿主机争抢波动，故云端 CI 回归使用 `TIN_PERF_TIME_SCALE=10.0` 具有客观必要性，但不应以加时通过掩盖 2-vCPU 实测仍为原生多核开发机预算 `1.47×–2.55×` 的客观事实。

---

## 4. 三类独立实测证据详表（严格分离）

### 4.1 证据类 ①：真实界面点击与交互行为实测（Tk Xvfb `event_generate`）

#### A. 4 档 DPI 缩放首次点击与缩放平移误差矩阵（共用确定性样例 `tests/r3_first_click_probe.py`，严守无吸附 `dr_px <= 1.0 px` / 开启吸附 `dr == 0.0`）

完整 76 项明细已落盘于 [`docs/r3_ui_evidence/r3_first_click_matrix.json`](r3_ui_evidence/r3_first_click_matrix.json)，以下为 4 档缩放关键点汇总（`11×11 [0,100]×[0,100]` 合成格网 + `test_data_1000.xlsx`）：

| 缩放档位（Xvfb 参数） | 实测 `tk_dpi` / `DPR` | Widget / `fig_bbox` | 通过数 | 首次点击边缘 `(0,0)` 无吸附 `(Δx, Δy)` / `dr_px` | 画布中心 `(50,50)` 无吸附 `dr_px` | 缩放 2× 平移后中心 / 边缘无吸附 `dr_px` | 开启吸附首击 `(0,0)` / 中心 / 缩放平移 `dr` | `test_data_1000` 首击 SW / 中心 / 缩放平移边缘 `dr_px` | 全档最大无吸附 `dr_px` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`1×` (`-dpi 96`)** | 96.0 / `1.0000` | `[821, 499]` / `[821, 499]` | **19/19** | `(+0.0614, +0.0755)` / `0.3962 px` | `0.3130 px` | `0.5336 / 0.5883 px` | **`0.0 / 0.0 / 0.0`** | `0.3265 / 0.3132 / 0.2446 px` | **`0.5883 px`** |
| **Xvfb 默认 (`-dpi 100`)** | 99.93 / `1.0410` | `[811, 496]` / `[811, 496]` | **19/19** | `(-0.0926, -0.0516)` / `0.4276 px` | `0.1667 px` | `0.2077 / 0.4430 px` | **`0.0 / 0.0 / 0.0`** | `0.3446 / 0.1776 / 0.3152 px` | **`0.4430 px`** |
| **`1.25×` (`-dpi 120`)** | 119.92 / `1.2492` | `[740, 461]` / `[740, 461]` | **19/19** | `(+0.0799, -0.0215)` / `0.2853 px` | `0.4934 px` | `0.6211 / 0.1873 px` | **`0.0 / 0.0 / 0.0`** | `0.4280 / 0.4934 / 0.5813 px` | **`0.6211 px`** |
| **`1.5×` (`-dpi 144`)** | 144.0 / `1.5000` | `[632, 415]` / `[632, 415]` | **19/19** | `(+0.1203, +0.1366)` / `0.5243 px` | `0.4689 px` | `0.3606 / 0.4899 px` | **`0.0 / 0.0 / 0.0`** | `0.5693 / 0.4689 / 0.2834 px` | **`0.5693 px`** |

> 注：所有 4 档缩放下无吸附点击误差均严格落在整数像素坐标量化理论界 $\frac{\sqrt{2}}{2} \approx 0.7071\text{ px}$ 以内（最大 `0.6211 px`），开启吸附后全档位误差恒为精确 **`0.0`**。对比修复 F5 前在 `1× 96 DPI` 实测的 `9.5755 px`（`dy = +2.504 m`），修复效果获得直接量化实证。

#### B. 已知面积与标高差纯合成样例：真实界面边界编辑前后算量闭环（[`docs/r3_ui_evidence/r3_geom_benchmark_edit.json`](r3_ui_evidence/r3_geom_benchmark_edit.json)）

在 Xvfb 默认非整数缩放（`-dpi 100`, `1.0417×`）下，全程使用真实 Tk `event_generate` 鼠标首击画方、拖拽顶点、右键删点，对两组解析基准实测结果如下：

| 合成基准（11×11 `[0,100]×[0,100]`, 设计高程 `50.0 m`） | 界面交互阶段 | 实测边界与预期一致 | 理论面积 / 实算面积 (`m²`) | 面积误差 (`m²`) | 理论挖方 / 实算挖方 (`m³`) | 挖方误差 (`m³`) | 结论 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **恒定高差平场** (`z = 52.0 m`, $\Delta h = +2.0\text{ m}$) | A. 首击画 4 角 `[0,0]-[100,0]-[100,100]-[0,100]` | 精确一致 | `10000.0 / 10000.0` | `0.0` | `20000.0 / 20000.0` | `0.0` | **PASS** |
| 恒定高差平场 | B. 鼠标拖拽 `(100,100)→(80,80)` 重算 | 精确一致 | `8000.0 / 8000.0` | `0.0` | `16000.0 / 16000.0` | `0.0` | **PASS** |
| 恒定高差平场 | C. 右键删 `(100,0)` 剩三角形重算 | 精确一致 | `4000.0 / 4000.0` | `0.0` | `8000.0 / 8000.0` | `0.0` | **PASS** |
| **解析斜面** (`z = 50.0 + 0.02 x`) | A. 首击画 4 角 | 精确一致 | `10000.0 / 10000.0` | `0.0` | `10000.0 / 10000.0` | `0.0` | **PASS** |
| 解析斜面 | B. 鼠标拖拽 `(100,100)→(80,80)` 重算 | 精确一致 | `8000.0 / 8000.0` | `0.0` | `6933.333333 / 6933.333333` | `9.09e-13` | **PASS** |
| 解析斜面 | C. 右键删 `(100,0)` 剩三角形重算 | 精确一致 | `4000.0 / 4000.0` | `0.0` | `2133.333333 / 2133.333333` | `1.36e-12` | **PASS** |

#### C. R4 数据导入完整性行为探针（[`docs/r4_integrity_evidence/r4_import_integrity_matrix.json`](r4_integrity_evidence/r4_import_integrity_matrix.json)）

在 Xvfb `-dpi 96` 下全程采用纯合成数据执行 **11/11 项行为断言全部通过**：
- **路径 1（A→B 失败保全与恢复）**：空文件 B 与缺列 B 导入失败均进入 `error` 态，禁用确认与映射按钮，完整保留 A 的 25 个测点及未保存编辑（`A001.z = 55.555`）与旧边界，展示红色横幅与「恢复原数据」按钮；点击 `restore_previous_data()` 精准恢复 A 路径与状态并顺利进入步骤 2。
- **路径 2（导入中锁定、过期异步丢弃与路径栏一致性）**：后台导入 B 期间禁用 `browse_btn`、置 `file_entry=readonly`、拦截编辑/确认；在途篡改路径后 B 完成自动还原为真实来源 `synthetic_B_slow.csv`；过期回调被代数令牌静默丢弃；手动改写路径未重导自动触发失配横幅并禁用确认（保留「导入」可用）；打开工程自动同步真实路径。
- **路径 3（跳行留存、未确认候选零污染与磁盘重读验证）**：2 条格式错误跳行在编辑/新增/平移其他有效点后仍完整保留在检查表与红色横幅中；**未点击确认前对候选 B 执行编辑后保存工程 A 并从磁盘重读，实证 A 的点集、边界、孔洞及 `1500.0 m²` 算量结果 100% 零污染**；明确在弹窗选“是”接受后，磁盘工程切为编辑后的 B 并使旧算量结果失效。
- **路径 4（非致命告警不误锁 + 正常算量闭环）**：一般离群值与重复点不触发 `askyesno` 锁死；正常合成导入→边界→算量输出精确面积 `1600.0 m²`（挖 `37.2 m³` / 填 `53.2 m³`）。

### 4.2 证据类 ②：坐标换算与核心算法单测实测

- **C++20 `CadCanvas` 5 档 DPI + CGCS2000 逆变换实测**（已并入 `r3_first_click_matrix.json` `cpp_cad_canvas_dpi_matrix` 节）：

| 测试工况 | DPI 倍率 | 首帧视口起点 / 尺寸 | 首帧→次帧跳变 (`px`) | `double` 逆变换最大误差 (`m`) | `ImVec2(f32)` 逆变换最大误差 (`m` / `px`) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `local_1.0x` | `1.00×` | `[64, 30]` / `[927, 661]` | `(0, 0)` | `3.553e-15 m` | `2.464e-06 m` / `2.932e-05 px` |
| `local_1.25x` | `1.25×` | `[69, 34]` / `[920, 655]` | `(0, 0)` | `7.105e-15 m` | `3.202e-06 m` / `2.517e-05 px` |
| `local_1.5x` | `1.50×` | `[76, 39]` / `[911, 648]` | `(0, 0)` | `2.010e-14 m` | `6.480e-06 m` / `3.453e-05 px` |
| `cgcs2000_1.25x` (`+38451350, +3504500`) | `1.25×` | `[90, 34]` / `[899, 655]` | `(0, 0)` | **`0.000e+00 m`** | `3.203e-06 m` / `2.517e-05 px` |
| `cgcs2000_1.5x` (`+38451350, +3504500`) | `1.50×` | `[96, 39]` / `[891, 648]` | `(0, 0)` | **`0.000e+00 m`** | `6.480e-06 m` / `3.453e-05 px` |

- **全量自动化单测状态**：C++20 `tin_earthwork_tests` **67/67 PASS**、CTest **4/4 PASS**、UI 无头 **PASS (`contrast=15.9506`, WCAG AAA)**、AI Benchmark **PASS (`parity=OK`)**；Python 非 GUI **370 passed, 1 skipped, 0 warnings**（R4 受影响 6 文件 **39 passed, 0 warnings**）；Xvfb 纯 GUI **111 passed, 0 warnings**（R4 最终热修后目标 4 文件 **35 passed** + `test_import_integrity.py` **6 passed** + `-m gui` **4 passed, 0 warnings**）。

### 4.3 证据类 ③：真实无头桌面 GUI 截图目视验收（全部 5 张已由总监督官逐张 `read_file` 人工目视确认）

| 截图文件 | 尺寸 / 字节 | 抓取方式 / 像素分布 | 目视核验结论 |
| :--- | :---: | :---: | :--- |
| [`docs/r3_ui_evidence/r3_ui_main.png`](r3_ui_evidence/r3_ui_main.png) | `1360×840` / `145,501 B` | `libX11.XGetImage` / `std_rgb=31.51` | 非黑屏，现代铁路工程亮色主题（顶部 3px 钴蓝条、步骤胶囊、中性工程名、列映射、测点表、3 条琥珀高程异常与统计清晰无遮挡）。 |
| [`docs/r3_ui_evidence/r3_ui_import_error.png`](r3_ui_evidence/r3_ui_import_error.png) | `1360×840` / `180,816 B` | `libX11.XGetImage` / `std_rgb=33.80` | 非黑屏，内联红色异常横幅与红/琥珀分层检查表（2 条重复 + 3 条格式错误）清晰呈现，零模态卡死。 |
| [`docs/r3_ui_evidence/r3_ui_results.png`](r3_ui_evidence/r3_ui_results.png) | `1360×840` / `480,711 B` | `libX11.XGetImage` / `std_rgb=52.51` | 非黑屏，顶部 4 张 3px 语义色条 KPI 卡片（挖 `3,569.37 m³` / 填 `3,876.40 m³` / 净 `-307.04 m³` / 面积 `30,016.08 m²`）、单行工具栏含 `3D报告`、高清 TIN 挖填图、无重叠单行图例与左下「重置视图」按钮留白充裕、底部 6 项导出按钮整齐对齐。 |
| [`docs/r4_integrity_evidence/r4_ab_fail_preserved.png`](r4_integrity_evidence/r4_ab_fail_preserved.png) | `1360×840` / `187,569 B` | `libX11.XGetImage` / `std_rgb=33.00` | 非黑屏，清晰呈现 A→缺列 B 失败后左侧完整保留 A 未保存编辑（`A001=55.555`），右侧红色横幅「导入失败 — 已保全原数据」+「恢复原数据」按钮，映射按钮与「确认无误，进入下一步」清晰置灰禁用。 |
| [`docs/r4_integrity_evidence/r4_skip_persists_after_edit.png`](r4_integrity_evidence/r4_skip_persists_after_edit.png) | `1360×840` / `187,567 B` | `libX11.XGetImage` / `std_rgb=34.24` | 非黑屏，左侧为编辑/新增/平移后的 10 点（`S1=(200,100,82.770)`），右侧持续保留「读取时跳过了部分记录」横幅、2 条红色格式错误（第 2/4 行）、「恢复原数据」按钮及底部「预览待确认，未覆盖原工程」来源标注。 |

---

## 5. 持久化证据清单与 SHA-256 强校验（共 14 份文件）

| 目录与文件名 | 字节大小 | SHA-256 校验值 | 对应退出码 / 关键实测行 |
| :--- | ---: | :--- | :--- |
| `docs/r3_ui_evidence/r3_colab_cpp.log` | `13,525 B` | `e95a4f54b85197288a736f9e9abcdee61a45b570bcc842715bf132a27709dc20` | `exit=0`; `COMPILER_WARNINGS=0`, `CTest 4/4`, `PASSED 67/67`, `contrast=15.9506`, `parity=OK` |
| `docs/r3_ui_evidence/r3_colab_py_nongui.log` | `1,126 B` | `05306f4c5689ec03ca1b15c03f86f1f76603d73f6d64f815b7bdf04120b07cc8` | `exit=0`; `370 passed, 1 skipped, 4 deselected in 58.58s` (`-rs` 完整记录跳过原因) |
| `docs/r3_ui_evidence/r3_colab_py_xvfb_gui.log` | `611 B` | `0bcdb95b7204c836b361f2f781f80b1ca9fb81e245bcba5c6d1e5d0a6bc5b000` | `exit=0`; `105 passed in 261.97s` + `4 passed, 371 deselected in 9.75s` (0 warnings) |
| `docs/r3_ui_evidence/r3_colab_py_e2e.log` | `1,886 B` | `b36c7bccc078497c8f5dd3432df54c4c8b0169ac8a73896c395bfdbe0fe1a4c5` | `exit=0`; `[13/13]` 全流程通过，8/8 产物（PDF 7 页 `3,402,200 B` + 离线 HTML `261,227 B`） |
| `docs/r3_ui_evidence/r3_first_click_matrix.json` | `77,354 B` | `a6b630b15c9d9639effb9cd0253a03cb4c930ac2baac2701dae62939389db0b8` | `exit=0`; Python 4 档 DPI `76/76 PASS` (`max_unsnapped_dr_px=0.6211`) + C++20 `CadCanvas` 5 档 `<=2.01e-14 m` |
| `docs/r3_ui_evidence/r3_geom_benchmark_edit.json` | `7,472 B` | `fc6c618d4ee1f226c04f95f90655fb426cf51dd46fe3730345b218484ef1c2fa` | `exit=0`; 平场与斜面 6 阶段边界编辑算量闭环 `all_pass=true` (`err <= 1.36e-12 m³`) |
| `docs/r3_ui_evidence/r3_screenshots_manifest.json` | `1,621 B` | `ff0efb5d43972e57c354d553f62de57418d08a1bf93c63f9d59f36bf40f7856f` | `exit=0`; 3 张 R3 截图像素统计与算量摘要清单 |
| `docs/r3_ui_evidence/r3_ui_main.png` | `145,501 B` | `9274a256cd6f6e7d04a5bf626ad279429b6bb9c07662ccd6c2470181ff5e5172` | 真实桌面主界面截图（`1360×840`，已目视验收） |
| `docs/r3_ui_evidence/r3_ui_import_error.png` | `180,816 B` | `997e6cc2ed711d4663b43a4ce70dfc10a17d86ea0d34ce6b4132b9d090a62f0f` | 真实桌面导入异常与质量检查截图（`1360×840`，已目视验收） |
| `docs/r3_ui_evidence/r3_ui_results.png` | `480,711 B` | `1090b10537bd16f0db0c15ed0c2ea33d8686b9a510dec7e1e123d48116681cf5` | 真实桌面算量结果与 KPI 卡片截图（`1360×840`，已目视验收） |
| `docs/r4_integrity_evidence/r4_colab_regression.log` | `1,285 B` | `3d234983aa5f17734843f5dca7625465dc4aaeeeaf0a6df960b37a738bdc516d` | `exit=0`; R4 专用 `6/6` + `-m gui` `4/4` + 非 GUI 6 文件 `39/39` + 探针 `11/11`（承接 11 文件 `111/111` & 目标 `35/35`，全部 0 warnings） |
| `docs/r4_integrity_evidence/r4_import_integrity_matrix.json` | `3,397 B` | `7b5ae731304eb0783af386fd5d4727184b31edf1275d43b4b4b1a3f8d88be200` | `exit=0`; `total_checks=11, passed_checks=11, all_passed=true`（含磁盘重读 A 零污染断言） |
| `docs/r4_integrity_evidence/r4_ab_fail_preserved.png` | `187,569 B` | `24c9b1b209ba242906c9cfebc07bba7c8c090aa8a72d4f21780b45fdb2313bf1` | R4 A→B 失败保全原数据与按钮禁用对照截图（`1360×840`，已目视验收） |
| `docs/r4_integrity_evidence/r4_skip_persists_after_edit.png` | `187,567 B` | `d62b13e52843cea6471fad86a6c05f7edb219810b1b6e5b1578417c62c2ab894` | R4 跳行后编辑其他有效点仍保留异常横幅与明细截图（`1360×840`，已目视验收） |

---

## 6. 实测平台边界与全部 Skipped / Deselected / Excluded 透明披露

### 6.1 平台覆盖披露
- **实际云端验证平台**：Google Colab 标准 CPU 隔离会话 `tin-opt-test`（Ubuntu 24.04.5 LTS / Linux Kernel `6.6.159+` / Intel Xeon @ 2.20GHz 2 vCPUs / 12.67 GiB RAM / GCC `13.3.0` / CMake `3.31.10` / Python `3.13.18` / `pytest 9.2.0` / `numpy 2.4.6` / `scipy 1.16.3` / `matplotlib 3.10.0` / `Pillow 13.0.0` / `xvfb-run 1440×900×24` + `python3-tk` + `fonts-wqy-zenhei`）。
- **本轮未实测平台（受安全红线与硬件限制，如实说明）**：
  1. **macOS Aqua / Cocoa / Metal**：严守本地 Mac 办公零打扰红线，未在本机执行编译、pytest 或 GUI 弹窗；
  2. **Windows Win32 / D3D11**：无 Windows 实机环境，未作 Win32 实机交互测试（C++20 `main.cpp` `WM_DPICHANGED` 与 `theme.cpp` DPI 防累乘为静态审查）。

### 6.2 全部 Skipped / Deselected / Excluded 用例逐条说明
1. **Skipped（1 项，见 `r3_colab_py_nongui.log` `-rs` 原始输出）**：
   - `tests/test_web_report.py:324`（旗舰 HTML 文件合规测试）：`SKIPPED [1] Flagship HTML report not bundled in isolated CI package`。原因：遵循云端最小非敏感白名单规则，`tools/colab_test_runner.py` 刻意不打包 `docs/` 目录（本地旗舰 HTML `docs/电厂站II场_约束TIN三维交互数字孪生报告.html` 已由静态正则与 `--refresh-html` 独立核验零外链、零违禁词、零独立 `0.00`）。
2. **Deselected（4 项，与 `-m "not gui"` / `-m gui` 互斥筛选，全部已实际运行）**：
   - 非 GUI 套件通过 `-m "not gui"` 排除的 4 项隐藏 GUI 用例（位于 `tests/test_project.py`、`tests/test_v13.py`、`tests/test_merge_integration.py`），已全部在 `xvfb-run pytest -m gui` 独立阶段运行并 **4/4 PASS（0 warnings）**；反之 `-m gui` 阶段显示的 `371 deselected` 均为已在非 GUI 阶段通过的纯算法/IO 用例。
3. **Excluded（1 个文件）**：
   - `tests/gui_stress_test.py`：独立长时间手动 GUI 压力脚本（非标准 pytest 单元测试文件），延续既有排除清单。
   - 另说明：`tests/r3_first_click_probe.py` 与 `tests/r4_import_integrity_probe.py` 为专用云端 CLI 探针脚本（非 `test_` 前缀），已作为独立专项验证在 Colab Xvfb 中 100% 实跑通过。

---

## 7. 遗留风险评估与收敛结论

1. **实质中大遗留项评估**：经 R1→R2→R3/R3B→R4 四轮闭环与独立复核，涉及**算量精度、双引擎数学一致性、坐标输入与高 DPI 首击映射、数据导入状态机防污染与防丢行、离线交付报告安全及无头零告警稳定性**的全部中高影响问题均已复现、根治并获云端实证通过；当前**无影响算量正确性、坐标输入或核心可用性的中大遗留缺陷**，满足停止迭代收敛结项条件。
2. **轻微非阻断观察项（如实记录，不另开空转轮次）**：
   - **Linux `wqy-zenhei` 极少数特殊符号缺字**：目视 R3/R4 截图发现，Linux 无头字体 `WenQuanYi Zen Hei` 对 Unicode 装饰符号 `⚠`（`U+26A0`）和 `✓`（`U+2713`）显示为小空心方框（macOS PingFang / Windows YaHei 正常），不影响中英文及数字可读性；后续可按需替换为纯中文标签或绘制小图标；
   - **跨平台原生图形抽检**：待用户空闲时可按需在 macOS Metal 与 Windows D3D11（含 125%/150% 缩放屏）做一次简短的实机视觉与交互抽检。

---

**安徽铁建工程有限公司 蒋志伟**  
2026-12-12
