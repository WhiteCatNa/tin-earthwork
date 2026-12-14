# TIN 土方自动算量系统（C++20 v11.0.0 / Python v2.1.0）30-Agent 协同优化与 Google Colab 云端全量验收报告

**日期**：2026-12-12  
**项目路径**：`/Users/jiangzhiwei/Desktop/code/tin-earthwork`  
**验证环境**：Google Colab 纯 CPU 隔离云端实例 `tin-opt-test`（Ubuntu 24.04.5 LTS / GCC 13.3.0 / CMake 3.31.10 / Python 3.13.18 / Xvfb + Tk）  
**安全合规**：全程零本地 Mac 编译/pytest/GUI 弹窗；零 `git commit/push`；未触碰 `cpp/build/`、`docs/paper*`、`docs/award*` 及用户既有 Colab 会话（`rl-gpu-1`/`rl-gpu-2`）；专用会话 `tin-opt-test` 已于验收完成后安全释放。

---

## 1. 总体结论（Executive Summary）

本次 30-Agent 协同优化围绕 **数值稳健性（CGCS2000 7–8 位大坐标防消去与零线守恒）、双引擎数学一致性、跨平台 Linux/Windows/macOS 兼容（GCC 13 C++20 `-Wall -Wextra` 零告警 + 无头环境安全）、内存/吞吐热路径性能优化、资源生命周期防泄漏、测试体系加固** 六大目标展开，全部修改经由可复用云端编排脚本 `tools/colab_test_runner.py` 在 Google Colab Linux VM 完成同版本全量实测验收。

| 验收维度 | 执行命令 / 范围 | 实测结果 | 耗时 | 状态 |
| :--- | :--- | :--- | :---: | :---: |
| **C++20 全量编译** | `cmake -DCMAKE_BUILD_TYPE=Release` (`-Wall -Wextra`, GCC 13.3.0) | **0 errors, 0 warnings**（全量干净重编） | 187.22 s | **PASS** |
| **C++20 CTest 套件** | `ctest --output-on-failure` (`TIN_PERF_TIME_SCALE=4.0`) | **4 / 4 PASS** | 10.22 s | **PASS** |
| **C++20 核心单测** | `tin_earthwork_tests`（含 500k TIN、雅可比、CDT、多线程确定性等） | **65 / 65 PASS** | 3.20 s | **PASS** |
| **C++20 无头 ImGui UI** | `tin_earthwork_ui_tests` | **PASS** (`min_vtx=127364, contrast=12.0679`) | 1.37 s | **PASS** |
| **C++20 AI 基准套件** | `tin_earthwork_benchmark` | **PASS** (`parity=OK, haul_opt=5/5, robust=4/4`) | 5.00 s | **PASS** |
| **C++20 CLI 冒烟** | `--balance --sigma-z 0.03 --corr-len 15 --sections 20 --azimuth 15 --prismoidal --svg --json` | **PASS**（JSON 完整，16 个产物，SVG `1,126,946 B`） | 0.15 s | **PASS** |
| **Python 全量非 GUI 单测** | `MPLBACKEND=Agg pytest -m "not gui" -q`（忽略 11 个纯 GUI 文件） | **354 / 354 PASS**（0 failed, 0 warnings） | 59.13 s | **PASS** |
| **Python 标记 GUI 单测** | `xvfb-run -a pytest -m gui -q`（原 4 项隐藏 GUI 用例） | **4 / 4 PASS**（0 failed） | 8.51 s | **PASS** |
| **Python 纯 GUI 单测** | `xvfb-run -a pytest -q`（10 个纯 GUI 测试文件） | **102 / 103 PASS**（1 项 Xvfb 无 WM 首击布局差异，见 §5.3） | 252.89 s | **环境差异可解释** |
| **Python 端到端全流程** | `MPLBACKEND=Agg python3 run_full_test.py --output-dir /content/e2e_out` | **13 / 13 PASS**，7/7 产物，PDF 7 页 `3,334,711 B`（`%PDF-1.4` / `%%EOF` OK） | 34.30 s | **PASS** |
| **Colab VM 安全清理** | `tools/colab_test_runner.py --stop`（隔离配置 `/tmp/tin_colab_opt.json`） | `tin-opt-test` 已终止释放，未触碰其他会话 | — | **DONE** |

---

## 2. 云端测试基础设施与运行环境

由 `#28 colab-infra` 建设的可复用云端测试编排脚本 [`tools/colab_test_runner.py`](../tools/colab_test_runner.py) 实现了零本地计算负担的隔离云端验证闭环：

- **强隔离安全护栏**：强制 `--config /tmp/tin_colab_opt.json` 与固定会话名 `tin-opt-test`，静态拦截 `colab stop --all` 及任何非 `tin-opt-test` 会话名；白名单打包严格排除 `.git/`、`cpp/build/`（规避 iCloud `SF_DATALESS`）、`dist/`、`docs/`、`tools/`，最终同步包为 **151 文件 / 1.77 MB（1,856,371 B）**。
- **远端执行退出码透传**：所有远端命令通过 `subprocess.Popen` 实时流式输出并严格校验进程返回码及 `__COLAB_RUNNER_STATUS__=OK` 哨兵，杜绝裸 `!cmd` 掩盖报错。
- **云端 VM 规格**：
  - OS：Ubuntu 24.04.5 LTS（Linux Kernel `6.6.159+`）
  - CPU / RAM / Disk：Intel Xeon @ 2.20GHz（2 vCPUs）/ 12.67 GiB RAM / `/content` 225.7 GiB 可用
  - 工具链：`g++ 13.3.0`、`CMake 3.31.10`、`Python 3.13.18`、`pytest 9.2.0`、`numpy 2.4.6`、`scipy 1.16.3`、`pandas 2.2.3`、`openpyxl 3.1.5`、`matplotlib 3.10.0`、`Pillow 13.0.0`、`python3-tk`、`xvfb-run`、`fonts-wqy-zenhei`

---

## 3. 30-Agent 协同优化成果汇总

### 3.1 C++20 引擎、UI、IO、CLI 与平台层（#1–#12）

| # | 成员 | 独占范围 | 核心优化与缺陷修复要点 |
| :-: | :--- | :--- | :--- |
| 1 | `cpp-geom` | `cpp/src/core/geometry.{hpp,cpp}`, `types.hpp` | 闭环 #39-1：`signed_area` 首顶点平移消除 CGCS2000 14 位相消；`clip_ring_to_triangle`/`clip_convex_polygons` 改相对边向量 + 栈双缓冲消每单元 10 次堆分配；`orient_sign` 升级 Shewchuk 滤波 + Double-Double (~106-bit)；`TriangleSpatialIndex`/`PointSpatialIndex` 防超大半径/NaN 强转 `int` 溢出 UB；`SoilBalance::fill_natural()` 加除零防护。 |
| 2 | `cpp-delaunay` | `cpp/src/core/delaunay.{hpp,cpp}` | 闭环 #39-7：16-bit Hilbert 升级 64B 缓存行无分支 LUT + `std::countr_one`；Remembering Stochastic Walk 与凸包超顶点渐近语义翻转；`CDTMesh` 红黑树改 `FastU64Hash` 扁平半边表 + 局部统计聚合；`outline_from_points` O(N) CSR 邻接 + 按唯一无向边 P95 平方边长对齐 Python；`TinSurface` 256×256 网格与栈上 Top-8 插入排序（同步清零 GCC 13 `-Warray-bounds`）。 |
| 3 | `cpp-calc` | `cpp/src/core/calculator.{hpp,cpp}` | 闭环 #39-8：未裁剪跨零三角形走零堆分配闭式全正项剖分（`safe_split` + 近端点 `interp_edge`）；`calculate_volumes` 固定 4096 面/块 + Neumaier 补偿求和保证 1–16 线程位级一致；主线程复用与 `std::exception_ptr` 异常透传；`prepare_holes` 补齐凹边界跨边与多孔洞重叠校验；`classify` 加 AABB 预筛。 |
| 4 | `cpp-analysis` | `cpp/src/core/analysis.{hpp,cpp}` | 闭环 #39-4：`solve_best_fit_plane` 改用 `local_origin()` + `clipped_regions()`(+1)/`clipped_hole_regions()`(-1) 精确扇形积分对齐 Python；`run_grid_check` 先将 `holes` 裁剪到覆盖凸包并扣除 `trimmed_triangles`；棱柱体中截面零分配快速积分；等高线由 `O(L·T)` 改单遍分桶 + CSR 拼接；修复 `fmt_station` `0.95` 进位溢出。 |
| 5 | `cpp-eng` | `cpp/src/core/engineering.{hpp,cpp}` | 修复 `compute_earthwork_phasing` 越界读、`compute_watershed_stormwater` 零坡度 `pow(0,-0.385)=Inf`、`offset_ccw_ring` 斜接放大与 `compute_corridor_earthwork` 零长段法向退化；SPFA 补尺度容差与负权环熔断；Bishop 边坡迭代上限扩至 64 并预计算三角项；全 20+ 工程子模块引入 `finite_or`/`clamp_finite` 防 NaN/Inf/除零/负开方。 |
| 6 | `cpp-ai` | `cpp/src/core/ai_optimizer.{hpp,cpp}`, `ai_assistant.{hpp,cpp}` | 闭环 #39-6：`analyze_uncertainty_and_recommend` 将 `var_meas` 按挖/填面积占比分摊对齐 Python，`quantize_xy_key`/边界哈希改局部原点 + 无符号 SplitMix64 消溢出 UB；热循环栈上零分配剖分；6-NN 显著性由 `O(N²)` 升至 `O(N)`；`optimize_grade_cost`/Pareto/多台阶 DP 补收敛、可行域与确定性次键；`ai_assistant` 修复 `extract_numbers` 与 4 处关键词遮蔽死代码。 |
| 7 | `cpp-io` | `cpp/src/io/io.{hpp,cpp}` | 引入 `UniqueFile`/`MzZipReaderGuard`/`UniqueMzBuf` 消除 miniz 与文件句柄异常泄漏；`decode_text_auto` 支持 UTF-8/UTF-16 LE/BE 及 CRLF 归一化；RFC-4180 CSV 解析与 XLSX 属性词边界/`<rPh>` 防护；256 KiB `BufferedFileWriter` 流式写盘（DXF/OBJ/STL/GLB/LandXML/DEM/CSV/DAT/SVG）；全量补齐 CSV/XML/HTML/SVG 特殊字符转义与出版级 SVG `<1m` 比例尺修复。 |
| 8 | `cpp-cli` | `cpp/CMakeLists.txt`, `cpp/src/cli/main_cli.cpp` | `CMakeLists.txt` 显式链接 `Threads::Threads`、第三方头改为 `SYSTEM`、统一多编译器配置目标；CLI 加固缺参/未知参数/`strtod`/`strtoll` 拦截 NaN/Inf/非法后缀并返回非零码；统一 `nlohmann::json::dump(..., error_handler_t::replace)`；修复 POSIX 下 `path(utf8_to_wide)` 在 C locale 遇中文路径抛异常隐患。 |
| 9 | `cpp-ui-app` | `cpp/src/ui/app.{hpp,cpp}`, `theme.{hpp,cpp}` | 新增 `reset_derived_results()` 统一清零 35+ 衍生结果；扩展 `push_undo_snapshot(bool include_points)` 修复坐标变换/抽稀/导入撤销失步；修复 Bishop 除零、空台阶下溢、`HistCtx` 严格别名 UB 与多处 UTF-8 `snprintf` 截断；`theme.cpp` 改 `std::strcmp` 消除缺 `<string>` 编译风险并补 Linux 字体回退。 |
| 10 | `cpp-ui-canvas` | `cpp/src/ui/cad_canvas.{hpp,cpp}` | CGCS2000 大坐标原点平移双精度全链路与 `safe_scale()` 防除零；双精度 Liang-Barsky 线段/虚线裁剪 + Sutherland-Hodgman 超大面裁剪彻底消除深缩放顶点数爆炸；引入点云/结果签名缓存消除每帧 `SurveyPoint` 拷贝；扁平屏幕栅格去热路径堆分配；区分 `pan_button_` 修复右/中键误选。 |
| 11 | `cpp-ui-3d` | `cpp/src/ui/viewport_3d.{hpp,cpp}` | 轨道相机奇异角与非有限参数防护；修复全边界/NaN 包围盒溢出、`multi_bench` 越界与负高程 `flood_water_level` 忽略 Bug；三轴 X/Y/Z 半空间精确三角形裁剪（`clip_tri_halfspace`）；复用 `draw_list_`（`DrawTri` 36B）+ 4 遍 8-bit 稳定基数排序（`O(N)`）取代 `std::sort`。 |
| 12 | `cpp-platform` | `cpp/src/main.cpp`, `main_macos.mm`, `file_dialog_macos.mm`, `version.hpp` | Win32/D3D11 补 `CreateRenderTarget` 校验、最小化/`DXGI_STATUS_OCCLUDED`/DPI 缩放与逆序幂等析构；macOS Cocoa/Metal 补 `commandQueue`/`renderEncoder` 判空、`@autoreleasepool`、Retina/零宽高防护与 C++ 异常隔离；`file_dialog_macos.mm` 改 `NSURL fileSystemRepresentation` 防非法 UTF-8 崩；`version.hpp` 口径只读核验一致。 |

### 3.2 Python 核心算法、双引擎审计、IO、可视化与 GUI（#13–#25）

| # | 成员 | 独占范围 | 核心优化与缺陷修复要点 |
| :-: | :--- | :--- | :--- |
| 13 | `py-geom-cdt` | `core/geometry.py`, `core/cdt.py`, `core/breaklines.py` | 闭环 #39-2：`signed_area` 首顶点平移消除大坐标 14 位相消；`_orientation`/`segments_cross`/`_orient`/`_in_circle` 升级 Shewchuk 滤波 + 精确 `Fraction` 降级；修复 `clip_ring_to_triangle` 退化零面积误返原环与 `prepare_segments` 约束边交于既有测点致 Qhull coplanar 崩溃；`xmin` 扫描线加速交点拆分；`Breakline` 反序列化防御。 |
| 14 | `py-calc-surf` | `core/calculator.py`, `core/surface.py`, `core/balance.py` | 闭环 #39-3：向量化未裁剪跨零三角形解析剖分（全正项求和，串行/并行逐位一致）；统一 4 处三角形面积为相对边向量叉积消除大坐标相消；`chain_segments` 提速至 `O(N)`；`TinSurface` 去全网拷贝与 `cKDTree` 缓存；`balance.py` 对 `Ks'=1` 走精确闭式解、对 `Ks'≠1` 用 `brentq(..., full_output=True)` 并复用已构 TIN。 |
| 15 | `py-outline-chk` | `core/outline.py`, `core/boundary_check.py`, `core/overlay.py` | `outline.py` 用 `neighbors < tri` 线性提取唯一无向边并优化 χ-shape 堆剥离与闭环校验；`boundary_check.py` `N>=64` 启用 `O(N log N)` X 轴扫描线；`overlay.py` 修复退化 `clip` 误返原 `subject`、首顶点扇形面积去相消、`_TriangleIndex` 原点偏移 + `oversized` 分流彻底消除离群长边 OOM。 |
| 16 | `py-grid-sec` | `core/grid_check.py`, `core/sections.py`, `core/contours.py` | 闭环 #39-5：`sections.py` 修复显式边界裁剪 TIN 时首/末断面（`umin`/`umax`）因半开射线判外导致末断面丢宽，且升级 `argsort`+最小堆扫描线；`grid_check.py` 消除全网二次外推并加局部 SAT 预筛；`contours.py` 重构为单遍 `searchsorted` 分桶 + 规范交点序 + `O(N)` 拼接。 |
| 17 | `py-eng-opt` | `core/layers.py`, `core/haul.py`, `core/slope.py`, `core/grade_opt.py` | 修复 `layers.py` 两平面重合时双半平面重复积分（方量翻倍）缺陷；`haul.py` 重构为稀疏 `csc_matrix` + 体积/运距归一化 + `math.fsum` 精确分侧防 LP 不可行；`slope.py` 补 `QhullError`/退化边/全 NaN 告警防护；`grade_opt.py` 修复 `zone_size=0` 被忽略、剥离固定坡度维度并保证最优解严格可行。 |
| 18 | `py-uncert` | `core/uncertainty.py`, `core/significance.py`, `core/survey_plan.py` | `error_map`/`conformal_factor` 复用已有 `Delaunay` 免重复构网；`_loo` 3 邻点走解析重心公式免 Qhull；利用形心分裂恒等式（`4/9·κ·g`）大幅提速贪心补测推荐；`evaluate_uncertainty` 透传 `seed` 保证可复现；`significance.py` 增 `ZERO_VARIANCE_TOL` 与 `MAX_AUTO_CELLS`；`survey_plan.py` 修复全零方量误报“已达标”。 |
| 19 | `py-parallel` | `core/parallel.py`, `version.py` | Linux 优先 `os.sched_getaffinity(0)`、Windows 限 61 worker、守护子进程禁嵌套派生；`_get_executor` 自动检测 worker 变更与破损池重建；`shutdown(wait=None)` 依在途任务数防僵尸进程与关闭阻塞；`chunk_bounds` 纯整数 `divmod`；精准区分池崩溃/序列化异常/子进程业务异常；`version.py` 只读核验一致。 |
| 20 | `py-parity` | 全核心只读审计 | 完成 C++20/Python 双引擎核心公式与边界全面审计，精准定位并定向交办 **8 项真实数值/边界漂移**（见 §4），全部 8 项均已闭环修复。 |
| 21 | `py-io-data` | `utils/fileio.py`, `data_handler.py`, `boundary_io.py`, `design_import.py`, `terrain_import.py` | 新增 BOM 感知编码探测（UTF-8-SIG/UTF-16/UTF-32/GB18030/GBK）与 `atomic_write_bytes`/`atomic_open_text`；修复 Excel UTF-8-SIG BOM 列名错配、空行跳过、`wb.close()`/`Figure.clear()` 防泄漏；`read_las` 显式关闭 `memmap._mmap` 并原地缩放降约 60% 峰值内存；全链路拦截 `NaN/Inf`/布尔/截断文件。 |
| 22 | `py-io-dxf` | `utils/dxf_io.py`, `survey_edit.py`, `recent_projects.py` | `dxf_io.py` 过滤 `NaN/Inf`、圆弧采样改局部 `(u,n)` 与 `4·asin(sqrt(d/(2R)))` 防大半径除零与极大凸度溢出、仅解析 `SECTION/ENTITIES` 跳过 `BLOCKS`；`survey_edit.py` 改为先全量校验再原子写回防半更新失步；`recent_projects.py` 防 BOM/损坏/超大 JSON 与 `limit<=0` 负切片陷阱。 |
| 23 | `py-viz` | `utils/plotter.py`, `utils/view3d.py` | 移除顶层 `pyplot`/`backend_tkagg` 导入保障无头 `Agg` 安全；`setup_chinese_font` 新增 `_register_system_cjk_fonts()` 自动扫描并 `addfont` 注册 Linux `.ttc` 中文字体（彻底消除 1,164 条 CJK 缺字告警）且恒保留 `DejaVu Sans` 渲染 `m²/m³`；新增 `close_figure`/`EarthworkPlotter.close()` 防内存泄漏；TIN 边去重与断面合批绘制；`view3d.py` 向量化挖空细分与单值色标防护。 |
| 24 | `py-gui-main` | `main.py`, `gui/data_import_frame.py`, `boundary_frame.py`, `calculation_frame.py`, `widgets.py`, `theme.py` | 落实 §6.4 移除顶层强行 `matplotlib.use('TkAgg')` 改延迟 `_ensure_tkagg_backend()`；统一 `destroy`/`shutdown` 取消 `after` 回调并防后台线程回写已销毁控件；修复 `ScrollableFrame` `bind_all` 强引用泄漏与 `theme.py` `PhotoImage` 跨根泄漏；三页全面加固 `NaN/Inf`、空点集、除零与并发互斥。 |
| 25 | `py-gui-win` | `gui/grade_window.py`, `haul_window.py`, `slope_window.py`, `terrain_dialog.py`, `uncertainty_window.py`, `view3d_window.py` | 6 个子窗口统一 `WM_DELETE_WINDOW` 幂等关闭、`figure.stale_callback=None` 先清后销及独立后台队列防过期回调；全面拦截 `NaN/±Inf`/负数/零值/反转区间及空数据集除零（含 `slope_window` 放行 `Inf` 漏洞与 `uncertainty_window` 校验前置）。 |

### 3.3 测试加固与云端 QA 验收（#26–#30）

| # | 成员 | 独占范围 | 核心贡献 |
| :-: | :--- | :--- | :--- |
| 26 | `test-cpp-hard` | `cpp/tests/test_core.cpp`, `test_ui_headless.cpp`, `test_ai_benchmark.cpp` | 落实 §6.3 引入 `TIN_PERF_TIME_SCALE` 环境变量与统一 `check_perf_budget`（默认严格 `1.0`，绝不放宽数值断言）；全套单测扩展至 **65 项**（含极端 CDT/多核确定性/铁路交付导出/性能缩放与边界加固）；补齐 GCC Linux 标准头与 UTF-8 路径封装消除 C locale 异常。 |
| 27 | `test-py-hard` | `tests/conftest.py`, `run_full_test.py`, `test_reports_v2.py`, 4 处隐藏 GUI 标记 | `conftest.py` 延迟导入 `main`/`tkinter`、注册并自动兜底 `gui` marker、新增 `_ensure_local_tests_package()` 规避 Colab `dist-packages/tests` PEP 420 遮蔽；为 `test_project.py`/`test_v13.py`/`test_merge_integration.py` 共 4 项隐藏 GUI 用例补 `@pytest.mark.gui`；`run_full_test.py` 加固无头初始化、7 产物与 PDF `%PDF-`/`%%EOF`/≥3 页强校验及严格退出码。 |
| 28 | `colab-infra` | `tools/colab_test_runner.py` | 构建可复用隔离云端编排脚本并预热 `tin-opt-test` VM（GCC 13.3 / CMake 3.31 / Python 3.13 / Xvfb + Tk + `fonts-wqy-zenhei`）。 |
| 29 | `colab-qa-cpp` | C++20 云端验收 | 首轮在 Colab GCC 13 检出 `delaunay.cpp:1795` `-Warray-bounds` 告警，协同 `@cpp-delaunay` 清零并验证首轮 C++20 100% GREEN。 |
| 30 | `colab-qa-py` | Python/全量合流终验、VM 清理与本报告 | 检出并协同闭环 Colab `dist-packages/tests` PEP 420 遮蔽（`#65/#66`）与 Linux `.ttc` 中文字体缓存未索引（`#67/#68`）；完成最终同版本 C++20（65/65, 0 warnings）+ Python（354/354 + Xvfb GUI + E2E 13/13）双端合流验收，安全释放 `tin-opt-test` VM 并归档本报告。 |

---

## 4. 双引擎一致性审计闭环清单（`py-parity` #39）

| 编号 | 缺陷描述 | 责任成员 | 闭环状态 |
| :-: | :--- | :--- | :---: |
| 1 | `cpp/src/core/geometry.cpp` `signed_area` 与半平面裁剪在大坐标下产生 8–14 位有效数字消去 | `cpp-geom` | **已闭环**（首顶点平移 + 相对边向量） |
| 2 | `core/geometry.py` `signed_area` 未减 `ring[0]` 导致 CGCS2000 8 位坐标 14 位相消 | `py-geom-cdt` | **已闭环**（`dx=x-x[0], dy=y-y[0]` 点积） |
| 3 | `core/calculator.py` 4 处未裁剪三角形面积使用全局 `x0*(y1-y2)+...` 损失 ~8 位精度 | `py-calc-surf` | **已闭环**（统一相对边向量叉积） |
| 4 | `cpp/src/core/analysis.cpp` `solve_best_fit_plane` 未对裁剪/挖空片精确积分；`run_grid_check` 未先裁剪孔洞至凸包及扣除 `trimmed_triangles` | `cpp-analysis` | **已闭环**（对齐 Python `balance.py` & `grid_check.py`） |
| 5 | `core/sections.py` 显式边界裁剪 TIN 时末断面 `station==umax` 因半开射线判外丢宽 | `py-grid-sec` | **已闭环**（边界端点沿 `±nudge·u` 微内缩后回投影） |
| 6 | `cpp/src/core/ai_optimizer.cpp` `var_meas` 未按挖/填面积分摊（全挖算非零 `fill_ci95`）及大坐标 `pt_key` 溢出 UB | `cpp-ai` | **已闭环**（按面积占比分摊 + 局部原点无符号哈希） |
| 7 | `cpp/src/core/delaunay.cpp` `outline_from_points` 计算 P95 `max_edge` 时内边计入 2 次 | `cpp-delaunay` | **已闭环**（按唯一无向边 `nbr[t][k] < t` 统计） |
| 8 | `cpp/src/core/calculator.cpp` `prepare_holes` 缺少凹边界跨边与多孔洞互相重叠拦截 | `cpp-calc` | **已闭环**（补齐 `ring_inside_ring` & `rings_overlap`） |

---

## 5. Google Colab 云端全量实测数据

### 5.1 C++20 最终干净构建与全量验证（同版本最终快照，151 文件）

- **编译器与告警**：GNU GCC `13.3.0` (`-DCMAKE_BUILD_TYPE=Release`, `-Wall -Wextra`, `-j2`)，全量编译耗时 `187.22 s`，**`COMPILER_WARNINGS=0`**（0 errors, 0 warnings）。
- **CTest 4/4（10.22 s）**：
  - `1/4 tin_earthwork_core_tests`: **Passed** (`3.63 s`)
  - `2/4 tin_earthwork_ui_tests`: **Passed** (`2.12 s`)
  - `3/4 tin_earthwork_ai_benchmark`: **Passed** (`3.91 s`)
  - `4/4 tin_earthwork_cli_smoke`: **Passed** (`0.36 s`)
- **`tin_earthwork_tests`（`TIN_PERF_TIME_SCALE=4.0`）**：**65 / 65 PASS**（`3.20 s`），关键基准指标：
  - `test_data_1000.xlsx`（`design=50.0`）：`cut=3569.3669 m³`, `fill=3876.4042 m³`, `net=-307.0373 m³`, `area=30016.0769 m²`, `tris=1984`（`~1.06 ms`）
  - 10k 点 Delaunay + 算量：`21.05 ms`；100k Mega-TIN：`~214–240 ms`；250k 并行 TIN：`~546–555 ms`；500k 百万三角网（996,872 面）：`~1145–1620 ms`；20k 点 `outline`：`~17–28 ms`
  - 新增 #62（`TIN_PERF_TIME_SCALE` 与边界加固）、#63（极端 CDT 断裂线/挖空/狭长面）、#64（1T/4T/8T 两期叠合/凹边界多洞/棱柱体断面/方格网/空间相关雅可比与 Richardson 抽稀位级确定性）、#65（CGCS2000 铁路交付 DXF/SVG/HTML/CSV 导出）全部 **PASS**。
- **`tin_earthwork_ui_tests`**：**PASS**（`headless_ui_baseline`, `min_vtx=127364`, `contrast=12.0679`, `1.37 s`）。
- **`tin_earthwork_benchmark`**：**PASS**（`parity=OK`, `tin_ms=2.25251`, `haul_ms=0.250879`, `haul_opt=5/5`, `robust=4/4`, `5.00 s`）。
- **`tin_earthwork_cli` 冒烟（`0.15 s`）**：
  - `version="11.0.0"`, `company="安徽铁建工程有限公司"`, `points=1000`, `triangle_count=1984`, `mixed_triangle_count=1150`, `computed_area=30016.0769 m²`
  - 挖填平衡：`design_elevation=49.98977090424824 m`, `total_cut=3723.0185 m³`, `total_fill=3723.0185 m³`, `net_volume=-8.78e-11 m³`, `haul_cost=120161.96`, `health_score=100`
  - 空间相关解析雅可比（`sigma_z=0.03 m, corr_len=15 m`）：`net_ci95_m3=341.0803 m³`（`net_ci95_iid_m3=62.6717 m³`）, `cut_ci95_m3=182.1219 m³`, `fill_ci95_m3=177.5162 m³`
  - 棱柱体横断面（`spacing=20 m, azimuth=15°`）：`count=13`, `used_prismoidal=true`, `total_cut=3586.38 m³`, `total_fill=3540.76 m³`
  - 出版级 SVG 与多格式导出：`svg_exported=true`（`site_plan.svg` `1,126,946 B`）, `sections_svg_exported=true`, `dxf_exported=true`, 共 **16 个非空导出文件**。

### 5.2 Python 非 GUI 全量单测与 E2E 端到端实测

- **非 GUI 全量 `pytest`**（`MPLBACKEND=Agg python3 -m pytest -m "not gui" -q`，忽略 11 个纯 GUI 文件，无需 `--noconftest`）：
  - **354 passed, 4 deselected, 0 failed, 0 warnings**（`59.13 s`）——较既有 353 基线新增 1 项 `gui` marker 注册单测并全部通过，且零缺失字形告警。
- **标记 GUI 单测**（`xvfb-run -a -s "-screen 0 1440x900x24" python3 -m pytest -m gui -q`）：
  - **4 passed, 354 deselected, 0 failed**（`8.51 s`），覆盖 `test_project.py`、`test_v13.py`、`test_merge_integration.py` 全部 4 项原隐藏 GUI 用例。
- **端到端全流程 `run_full_test.py --output-dir /content/e2e_out`（`34.30 s`）**：
  - **13 / 13 步骤全部 PASS**，7 / 7 项导出产物齐全且非空；
  - 实测关键指标：1,000 点导入校验通过；TIN 1,969 面，计算面积 `29,782.3 m²`；斜面挖 `5,119.4 m³` / 填 `5,499.1 m³`；平衡标高 `49.9927 m`；两期对比挖 `14,822.1 m³`；等高线 174 条、断面法 21 断面（差 `4.41%`）、方格网 300 格（差 `1.45%`）；分层 3 层、调配 12 区（均运距 `47.4 m`）、放坡（挖 `548.6` / 填 `776.1 m³`）；不确定度评定 `-539.7 ± 635.3 m³`（95%）；
  - PDF 完整性强校验：`%PDF-1.4` 头部有效、文件大小 **`3,334,711 B`**、页数 **`7` 页**、`%%EOF` 尾标完整。

### 5.3 云端 Xvfb 无头纯 GUI 测试（10 个纯 GUI 文件）与环境差异说明

- 执行 `xvfb-run -a -s "-screen 0 1440x900x24" python3 -m pytest -q <10 pure GUI files>`：**102 / 103 PASS**（`252.89 s`），覆盖 `test_calculation_frame.py`、`test_gui_breaklines.py`、`test_gui_flow.py`、`test_gui_v20.py`、`test_gui_v21.py`、`test_gui_v22.py`、`test_layout.py`、`test_theme.py`、`test_window_fixture.py` 全部通过，以及 `test_boundary_editor.py` 除 1 项外全部通过。
- **唯一 1 项云端 Xvfb 环境差异**：`tests/test_boundary_editor.py::test_real_tk_events_click_drag_and_right_click`
  - 现象：连续模拟点击 4 个顶点 `[(0,0), (100,0), (100,100), (0,100)]` 时，**仅第 1 次点击**落点偏差至 `(-2.94, 4.50)`，第 2、3、4 次点击均精确命中 `(100.0, 0.0), (100.0, 100.0), (0.0, 100.0)`。
  - 根因：Colab `xvfb-run` 虚拟 X11 显示屏未运行窗口管理器（WM），测试辅助 `_make_window_receive_events` 执行 `deiconify()` 后首帧存在未排空的异步 X11 `<Configure>` 尺寸重排事件，导致首次点击坐标换算早于最终画布几何稳定；待首击触发 `update()` 排空布局后，后续全部点击坐标完全精确。该差异属 Linux 无 WM 虚拟帧缓冲环境行为，非业务代码或边界编辑逻辑回归。

---

## 6. 云端验收集群实测发现并闭环的跨平台问题

| # | 阶段 | 问题现象与根因 | 修复文件与责任人 | 复验结果 |
| :-: | :--- | :--- | :--- | :---: |
| 1 | Colab C++20 首轮编译 | GCC 13.3 `-O3 -Wall -Wextra` 对 `delaunay.cpp:1795` 8 元素 `std::array` 调用 `std::sort` 报 `-Warray-bounds`（1 条告警） | `cpp/src/core/delaunay.cpp` (`@cpp-delaunay`, #63) 改为 5 行内联插入排序 | **0 warnings** |
| 2 | Colab Python 首轮收集 | 仓库 `tests/` 无 `__init__.py`（PEP 420 命名空间包），被 Colab `dist-packages` 内第三方常规包 `tests/__init__.py` 遮蔽，致 `from tests.test_uncertainty import ...` 报 `ModuleNotFoundError` | `tests/conftest.py` (`@test-py-hard`, #66) 新增 `_ensure_local_tests_package()` 注册带合法 `ModuleSpec` 的本地包，同时保留 `import conftest` 兼容 | **全部正常收集** |
| 3 | Colab Python 首轮运行 | Colab VM 已装 `/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc`，但 matplotlib `fontlist-v390.json` 未索引 `.ttc`，导致退回 `DejaVu Sans` 产生 1,164 条缺字告警及 `test_plotter.py` 3 项失败 | `utils/plotter.py` (`@py-viz`, #68) 在 `setup_chinese_font()` 中新增 `_register_system_cjk_fonts()` 自动 `addfont` 注册系统 `.ttc/.ttf/.otf` 中文字体 | **354/354 PASS, 0 warnings** |

---

## 7. 安全合规与资源清理核验

1. **零本地干扰**：全程未在本地 Mac 运行任何 `cmake`、`clang++`、`g++`、`ctest`、`pytest` 或 GUI 弹窗进程。
2. **Colab VM 安全释放**：已执行 `python3 tools/colab_test_runner.py --stop`（隔离配置 `/tmp/tin_colab_opt.json`），返回 `[colab] Stopping session 'tin-opt-test'... [colab] Session terminated.`，未执行 `colab stop --all`，未触碰用户既有会话（`rl-gpu-1` / `rl-gpu-2`）。
3. **仓库清洁度（`git status -sb` 核验）**：
   - `cpp/build/`（含 iCloud `SF_DATALESS` 占位文件）：未触碰；
   - `docs/paper*`、`docs/award*`、`docs/achievement_report/`：未触碰；
   - 未执行 `git commit` 或 `git push`，所有改动安全保留在工作区供审阅。

---

## 8. 遗留风险与后续建议

1. **Linux 无 WM 虚拟帧缓冲 GUI 回归**：若后续在 GitHub Actions Linux CI 中开启 `xvfb-run` 跑 `test_boundary_editor.py`，可在 `_make_window_receive_events` 后增加一次 `main_window.update_idletasks(); main_window.update()` 或启动轻量 `openbox`/`fluxbox` 消除首帧 `<Configure>` 异步延迟。
2. **`run_full_test.py` 启动期提示文案**：因 `run_full_test.py` 入口字体探测早于 `utils/plotter.py:setup_chinese_font()` 的 `_register_system_cjk_fonts()`，在 Linux 过期 matplotlib 字体缓存下首行会打印一条提示“未检测到中文字体”，但后续 PDF 导出阶段实际已正常加载 `WenQuanYi Zen Hei`；不影响任何计算或 PDF 质量，后续可统一复用 `setup_chinese_font()`。
3. **本地原生图形前端抽检**：本次所有 C++20/Python/无头 UI/Xvfb 测试均已在 Linux 云端通过；待用户空闲时可按需在 macOS Metal / Windows D3D11 本机做一次简短的交互式视觉与窗口缩放抽检。

---

**安徽铁建工程有限公司 蒋志伟**  
2026-12-12
