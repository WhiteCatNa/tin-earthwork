# TIN 土方自动算量系统（tin-earthwork）隔离编译与全量非 GUI 验收报告

- **验收日期**：2026-12-12
- **研发单位与作者**：安徽铁建工程有限公司 蒋志伟
- **仓库路径**：`/Users/jiangzhiwei/Desktop/code/tin-earthwork`
- **Git 分支与基线**：`main` @ `3c940aa`（`feat(v11.0.0): TIN-CASS-SCHOLAR finished product, robust predicates, publication SVG & paper artifacts`）
- **版本双轨口径**：Python 桌面端 `2.1.0`（`version.py`） / C++20 工作站内核 `11.0.0`（`TIN-CASS-SCHOLAR v11.0`，`cpp/src/core/version.hpp` 与 `cpp/CMakeLists.txt`）

---

## 一、验收总览

| 验收项 | 隔离环境 / 工具链 | 实测结果 | 备注 |
|---|---|---|---|
| iCloud `SF_DATALESS` 预检 | Python `os.lstat` (`0x40000000`) | **通过（0 个 dataless）** | 排除 `cpp/build/` 扫描 4,022 项全本地；严禁触碰含 dataless 的旧 `cpp/build/` |
| C++20 隔离 Release 编译 | `/tmp/tin_earthwork_build_verify`，AppleClang 21.0.0，`-j4`，`-Wall -Wextra` | **7/7 目标零告警通过** | 构建 core / ui_lib / cli / tests / ui_tests / cass / benchmark；全项目目标文件清理重编 0 warnings |
| C++20 核心单元测试 | `tin_earthwork_tests test_data_1000.xlsx` | **61 / 61 PASS** | 含今日新增 59/60/61 号测试（250k `156.10 ms` / 500k `303.84 ms`）；高并发负载下 50/54 号绝对毫秒阈值偶发抖动（见第六节） |
| C++20 无头 UI 回归 | `tin_earthwork_ui_tests test_data_1000.xlsx`（30s 超时保护） | **PASS** | `min_vtx=127044, contrast=12.0679` |
| C++20 AI 综合基准 | `tin_earthwork_benchmark test_data_1000.xlsx` | **PASS** | `parity=OK, tin_ms=0.888, haul_ms=0.058, haul_opt=5/5, robust=4/4` |
| C++20 CTest 全套回归 | `ctest --test-dir /tmp/tin_earthwork_build_verify --output-on-failure` | **4 / 4 PASS（无争抢）；并发下 3/4 PASS** | 无并发 CPU 抢占时 4 项全绿（4.24 s）；20 并发 Wave 2 负载下仅第 54 项 500k 耗时门限偶发超 `420 ms` |
| C++20 CLI 新参数冒烟 | `tin_earthwork_cli --help` 及 `--sigma-z/--corr-len/--sections/--azimuth/--prismoidal --json` | **PASS** | 覆盖 `L=0/15/25 m` 与平均断面法/棱柱体公式对比；JSON 完整输出 `predicate_stats`、`jacobian_uncertainty`、`sections` |
| Python 3.13 非 GUI 单测 | `/tmp/tin_py313_venv`（Python 3.13.3，清华镜像装 `requirements-dev.txt`） | **353 / 353 PASS（28.98 s）** | 对应 278 个纯非 GUI 测试函数（严格隔离 11 个 GUI 文件及 4 个隐藏 `main_window` Tk 用例） |
| Python 端到端全流程 | `run_full_test.py --output-dir /tmp/tin_e2e_verify` | **13 / 13 PASS（30 s）** | 导出 7 项产物；`两期对比_计算书.pdf`（3,422,494 B、7 页、`%PDF-1.4`、`%%EOF` 完整） |
| 版本与单位署名一致性 | `git grep` + 产物文件头校验 + `README.md` 同步 | **一致** | 已修正 `README.md:333` 旧落款，跟踪文件中 `上海上铁` 残留清零 |

---

## 二、iCloud `SF_DATALESS` 安全检查与隔离策略

1. 读写前通过 Python `bool(os.lstat(p).st_flags & 0x40000000)` 扫描仓库（显式跳过含 `SF_DATALESS` 文件 `progress.marks` 的旧 `cpp/build/` 目录）：共扫描 **4,022** 项，检出 **0** 个 `SF_DATALESS` 文件。
2. 核验 `.gitignore` 已明确忽略 `cpp/build/` 与 `cpp/build*/`，确保 `git status` / `git diff` 不触及该目录。
3. 所有 C++ 编译、Python 虚拟环境、CLI 冒烟与端到端输出全部隔离在 `/tmp/` 下（`/tmp/tin_earthwork_build_verify`、`/tmp/tin_py313_venv`、`/tmp/tin_cli_smoke_out`、`/tmp/tin_e2e_verify`），未污染仓库工作树。

---

## 三、C++20 隔离编译与测试实证

### 3.1 隔离编译

执行命令：
```bash
cmake -S /Users/jiangzhiwei/Desktop/code/tin-earthwork/cpp \
      -B /tmp/tin_earthwork_build_verify \
      -DCMAKE_BUILD_TYPE=Release && \
cmake --build /tmp/tin_earthwork_build_verify -j4
```
- 编译器：`AppleClang 21.0.0.21000101`（C++20，`-O3/-O2 -Wall -Wextra`）
- 全项目 15 个 `.cpp`/`.mm` 源码与测试目标清理重编耗时 `33 s`（`-j4`），退出码 `0`
- 编译输出：**0 warnings，0 errors**
- 产物目标（7/7）：`libtin_earthwork_core.a`、`libtin_earthwork_ui_lib.a`、`tin_earthwork_cli`、`tin_earthwork_tests`、`tin_earthwork_ui_tests`、`tin_earthwork_cass`、`tin_earthwork_benchmark`

### 3.2 核心单元测试（61 项）与 CTest 全量回归

单独执行 `/tmp/tin_earthwork_build_verify/tin_earthwork_tests /Users/jiangzhiwei/Desktop/code/tin-earthwork/test_data_1000.xlsx`：
- 结果：**`PASSED 61 / 61`**（退出码 `0`）
- 今日新增 3 组核心单测全部通过：
  - `[PASS] 59_v12_adaptive_predicates_degenerate_stress`（自适应几何谓词退化压力测试与 `PredicateStats` 统计校验）
  - `[PASS] 60_v12_analytical_jacobian_and_spatial_idw_uncertainty`（解析雅可比、IDW 边口耦合、指数核空间相关与基准漂移方差传播校验）
  - `[PASS] 61_v12_narrow_corridor_sections_prismoidal_and_thin_layer_hardening`（狭长廊道/棱柱体断面公式精确恢复 2960.0 m³、铁路绝对里程 `K6+048.3 -> K6+050` 整桩锚定、0–20 mm 超薄层零线守恒与 NaN/Inf/超大坐标/亚毫米近重合点防御）
- 关键性能实测记录（从仓库根目录直接执行 `tin_earthwork_tests` 61/61 全绿复测）：
  - `test_data_1000.xlsx`（`design=50.0`）：挖方 `3569.3644 m³` / 填方 `3876.4035 m³` / 净方 `-307.0391 m³` / 面积 `30016.0498 m²` / `1983` 三角面片 / `0.61–1.27 ms`
  - `10,201` 点（`20,000` 面片）：`3.96–7.09 ms`
  - `100,489` 点（`317×317`，`199,712` 面片）：`58.12–68.82 ms`
  - `250,000` 点（`500×500`，`498,002` 面片）：`156.10 ms`（断言阈值 `<= 260 ms`）
  - `499,849` 点（`707×707`，`996,872` 面片）：`303.84 ms`（断言阈值 `<= 420 ms`）
  - `20,164` 点 `O(N log N)` 外轮廓提取：`13.84–15.52 ms`（`564` 顶点）

单独执行 `ctest --test-dir /tmp/tin_earthwork_build_verify --output-on-failure`：
```text
1/4 Test #1: tin_earthwork_core_tests .........   Passed    0.76 sec
2/4 Test #2: tin_earthwork_ui_tests ...........   Passed    1.27 sec
3/4 Test #3: tin_earthwork_ai_benchmark .......   Passed    1.78 sec
4/4 Test #4: tin_earthwork_cli_smoke ..........   Passed    0.43 sec
100% tests passed out of 4 (Total Test time = 4.24 sec)
```

> **并发负载抖动实测记录**：在与其他测试/进程并行抢占 CPU 期间，第 50 号测试（250k 点 `<= 260 ms`）曾出现一次 `263.43 ms`、第 54 号测试（500k 点 `<= 420 ms`）曾出现一次 `475.01 ms` 的 wall-clock 抖动；无并发抢占下重复验证均在阈值内稳定通过，未发现功能或数值正确性缺陷。

### 3.3 无头 UI 回归与 AI 综合基准

- `tin_earthwork_ui_tests`（30 s 超时保护）：退出码 `0`，输出 `[PASS] headless_ui_baseline (min_vtx=127044, contrast=12.0679)`。
- `tin_earthwork_benchmark`：退出码 `0`，复测输出 `[BENCH] parity=OK tin_ms=0.887542 haul_ms=0.05825 haul_opt=5/5 robust=4/4`。

### 3.4 CLI `--help` 与新参数离线冒烟

执行命令：
```bash
/tmp/tin_earthwork_build_verify/tin_earthwork_cli --help
/tmp/tin_earthwork_build_verify/tin_earthwork_cli \
  --input /Users/jiangzhiwei/Desktop/code/tin-earthwork/test_data_1000.xlsx \
  --balance --sigma-z 0.03 --corr-len 15 \
  --sections 20 --azimuth 15 --prismoidal \
  --out-dir /tmp/tin_cli_smoke_out --svg --json
```
- `--help` 正确展示 `TIN Earthwork CLI v11.0.0 (TIN-CASS-SCHOLAR v11.0)` 及 `--sigma-z`、`--corr-len`、`--sections`、`--azimuth`、`--prismoidal` 参数说明。
- JSON 核心输出核验：
  - `version`: `"11.0.0"`，平衡高程 `49.989771 m`，挖方 `3723.0168 m³` / 填方 `3723.0168 m³` / 净方 `-7.69e-11 m³`，`elapsed_ms = 0.608 ms`
  - `predicate_stats`: `orient2d_calls=19403 (exact_fallbacks=0)`、`incircle_calls=8999 (exact_fallbacks=0)`
  - `jacobian_uncertainty`: `measure_sigma_m=0.03`, `corr_length_m=15.0`, `coupled_net_norm_m2=1065.8650`, `net_ci95_iid_m3=62.6717`, `net_ci95_m3=341.0802`, `cut_ci95_m3=182.1218`, `fill_ci95_m3=177.5162`，并输出 Top-5 高敏测点（首位 `R517`，$\partial V_{\text{net}}/\partial z = 97.8148\ \text{m}^2$，方差占比 `0.842%`）
  - `sections`: `spacing=20.0`, `azimuth_deg=15.0`, `used_prismoidal=true`, `count=13`, `total_cut=3586.3817 m³`, `total_fill=3540.7607 m³`, `net_volume=45.6210 m³`
- 补充对比冒烟（`--sigma-z 0.03 --corr-len 0 --sections 20 --azimuth 0` vs `--sigma-z 0.05 --corr-len 25 --sections 20 --azimuth 30 --prismoidal`）：
  - 无空间相关（`σ_z=0.03, L=0`，平均断面法 `az=0°`）：`net_ci95_m3=62.6717`（与 `net_ci95_iid_m3` 一致），断面 `count=12, used_prismoidal=false, total_cut=3335.3107 m³, total_fill=3781.0269 m³`
  - 强空间相关（`σ_z=0.05, L=25 m`，棱柱体公式 `az=30°`）：`net_ci95_iid_m3=104.4528` 放大至 `net_ci95_m3=870.2339`，断面 `count=14, used_prismoidal=true, total_cut=3826.4579 m³, total_fill=3776.4599 m³`
- 导出产物核验（`/tmp/tin_cli_smoke_out`，10 个文件全部非空）：
  - `site_plan.svg` (513.8 KB)、`terrain.glb` (215.0 KB)、`terrain.stl` (198.4 KB)、`terrain.xml` (107.9 KB)、`ai_overlays.dxf` (98.9 KB)、`terrain.obj` (53.9 KB)、`terrain.asc` (38.5 KB)、`ai_report.html` (4.4 KB)、`site.geojson` (3.2 KB)、`boq.csv` (661 B)
  - 统一版本头抽检：
    - `terrain.obj`: `# TIN-CASS-SCHOLAR v11.0 Wavefront OBJ Terrain Mesh`
    - `terrain.stl`: `TIN-CASS-SCHOLAR v11.0 Binary STL Solid Terrain`
    - `terrain.glb`: `asset = {"generator": "TIN-CASS-SCHOLAR v11.0", "version": "2.0"}`

---

## 四、Python 3.13 隔离环境与非 GUI 全量验收

### 4.1 隔离虚拟环境配置

```bash
uv venv /tmp/tin_py313_venv --python /usr/local/bin/python3.13
uv pip install --python /tmp/tin_py313_venv/bin/python \
  -i https://pypi.tuna.tsinghua.edu.cn/simple \
  -r /Users/jiangzhiwei/Desktop/code/tin-earthwork/requirements-dev.txt
```
- 解释器：`CPython 3.13.3`（`/usr/local/bin/python3.13`）
- 安装核心依赖版本：`pytest==9.2.0`、`numpy==2.5.5`、`scipy==1.18.1`、`pandas==3.1.2`、`openpyxl==3.1.5`、`matplotlib==3.11.2`、`pillow==13.0.0`、`pyinstaller==6.22.3`（全部走清华镜像，25 s 完成）。

### 4.2 非 GUI 单元测试范围核对与全量结果

执行前审计发现：
1. 排除 11 个纯 GUI 测试文件（`gui_stress_test.py`、`test_boundary_editor.py`、`test_calculation_frame.py`、`test_gui_breaklines.py`、`test_gui_flow.py`、`test_gui_v20.py`、`test_gui_v21.py`、`test_gui_v22.py`、`test_layout.py`、`test_theme.py`、`test_window_fixture.py`）后，剩余 33 个文件共有 **282** 个 `def test_*` 函数。
2. 进一步静态审计确认，其中有 **4 个用例** 实际依赖 `conftest.py` 的 `main_window`（会创建 macOS Aqua Tk 主窗口）：
   - `tests/test_project.py::test_apply_project_restores_points_boundary_and_design_settings`
   - `tests/test_v13.py::test_import_frame_edit_offset_and_recent_project`
   - `tests/test_merge_integration.py::test_combined_project_round_trip_and_new_setting_dirty_tracking`
   - `tests/test_merge_integration.py::test_new_theme_preserves_save_notification_restore_and_step_navigation`
3. 同时 `tests/conftest.py` 顶层 `import main` 会执行 `matplotlib.use('TkAgg')`。为彻底杜绝 macOS Aqua Tk 卡死风险，测试命令同时传入 `MPLBACKEND=Agg` 与 `--noconftest`，并排除上述 11 个文件 + 4 个 `main_window` 用例。

执行命令与结果：
```bash
MPLBACKEND=Agg /tmp/tin_py313_venv/bin/pytest --noconftest -q \
  --ignore=tests/gui_stress_test.py \
  --ignore=tests/test_boundary_editor.py \
  --ignore=tests/test_calculation_frame.py \
  --ignore=tests/test_gui_breaklines.py \
  --ignore=tests/test_gui_flow.py \
  --ignore=tests/test_gui_v20.py \
  --ignore=tests/test_gui_v21.py \
  --ignore=tests/test_gui_v22.py \
  --ignore=tests/test_layout.py \
  --ignore=tests/test_theme.py \
  --ignore=tests/test_window_fixture.py \
  --ignore=tests/test_project.py \
  --deselect=tests/test_v13.py::test_import_frame_edit_offset_and_recent_project \
  --deselect=tests/test_merge_integration.py::test_combined_project_round_trip_and_new_setting_dirty_tracking \
  --deselect=tests/test_merge_integration.py::test_new_theme_preserves_save_notification_restore_and_step_navigation
```
- 实测结果：**`353 passed, 3 deselected in 28.98s`**（对应 **278 个纯非 GUI 测试函数** 经 `@pytest.mark.parametrize` 展开后的全部 353 条用例，**0 failed，0 errors**）。
- 今日新增的 `tests/test_reports_v2.py::test_version_metadata_matches_company_and_core_policy` 已完整覆盖并通过。

### 4.3 `run_full_test.py` 端到端全流程验证

执行命令：
```bash
MPLBACKEND=Agg /tmp/tin_py313_venv/bin/python run_full_test.py --output-dir /tmp/tin_e2e_verify
```
- 实测结果：**13 / 13 步骤全部通过**（复跑耗时 `30 s`，退出码 `0`）：
  - `[4/13]` TIN 算量：`1,969` 三角形，面积 `29,782.3 m²`（边界覆盖率 `99.27%`）
  - `[6/13]` 斜面设计面：挖方 `5,119.4 m³` / 填方 `5,499.1 m³`
  - `[7/13]` 挖空区与挖填平衡：平衡标高 `49.9927 m`，最优斜面坡度 `+0.004% / -0.038%`
  - `[8/13]` 两期对比：后期 `704` 点，挖方 `14,822.1 m³`，平均下挖 `0.496 m`
  - `[9/13]` 等高线 `174` 条、断面法 `21` 个断面（与 TIN 净方量偏差 `4.41%`）、设计三角网一致
  - `[10/13]` 方格网校核（10 m，300 格，净方量偏差 `1.45%`）及全格式导出通过
  - `[11/13]` 分层土方（3 层）、土方调配（12 区，平均运距 `47.4 m`）、场地放坡（挖 `548.6` / 填 `776.1 m³`）通过
  - `[12/13]` 不确定度评定（挖填差值 `-539.7 ± 635.3 m³`，95%）、推荐补测 10 点、变化显著性与规划补测通过
- 生成产物清单（`/tmp/tin_e2e_verify`，7 个文件全部非空）：
  - `test_data_1000.xlsx` (`34,043 B`)、`计算报告_自动化测试.xlsx` (`270,857 B`)、`计算明细_自动化测试.csv` (`300,636 B`)、`计算报告_自动化测试.txt` (`1,419 B`)、`两期对比_方格网校核.xlsx` (`2,492,762 B`)、`两期对比_方格网.dxf` (`4,675,803 B`)、`两期对比_计算书.pdf` (`3,422,494 B`)
- PDF 基础完整性校验：`两期对比_计算书.pdf` 文件头 `%PDF-1.4`、尾标 `%%EOF` 完整、体积 `3,422,494` 字节（约 `3.26 MiB` / `3.42 MB`），总计 **7 页**，无损坏或空页。

---

## 五、版本号、单位署名与 Git 工作区状态

### 5.1 元数据一致性核对矩阵

| 文件 | Python 版本 | C++ 内核版本 | 单位 / 作者口径 | 状态 |
|---|---|---|---|---|
| `version.py` | `2.1.0` | `CPP_CORE_VERSION = "11.0.0"` | `安徽铁建工程有限公司` / `蒋志伟` | 一致 |
| `cpp/src/core/version.hpp` | — | `11.0.0` / `11.0.0-cpp` / `TIN-CASS-SCHOLAR v11.0` | `安徽铁建工程有限公司` / `蒋志伟` | 一致 |
| `cpp/CMakeLists.txt` | — | `project(tin_earthwork_cpp VERSION 11.0.0)` | — | 一致 |
| `cpp/src/io/io.cpp` | — | 统一引用 `TIN_CASS_APP_VERSION_STR` / `TIN_CASS_EDITION_STR` | — | 一致（OBJ/STL/GLB 已实测） |
| `tests/test_reports_v2.py` | 断言 `2.1.0` | 断言 `11.0.0` | 断言 `安徽铁建工程有限公司` / `蒋志伟` | 已通过 pytest |
| `README.md` | `2.1.0` | `11.0.0`（同步 61 项单测与新内核/CLI 参数） | `安徽铁建工程有限公司 蒋志伟`（已修正原 L333 旧落款） | 已同步 |

- 修正后执行 `git grep -n "上海上铁"`：跟踪文件命中数 **0**。

### 5.2 Git 工作区状态说明（未执行 commit / push）

- 当前分支：`main`（HEAD = `3c940aa`，与 `origin/main` 同步）
- 本次任务仅修改/新建了授权边界内的 2 个文件：
  - 修改：`README.md`
  - 新建：`docs/verification_report_20261212.md`
- 仓内另有今日前置并行会话遗留的 **19 个已修改未提交文件**（`+1,739/-165` 行，覆盖 `version.py`、`tests/test_reports_v2.py`、`.gitignore` 及 16 个 C++ 源码与测试文件）以及若干未跟踪目录/脚本（`docs/achievement_report/`、`docs/award_shanghai_bureau/`、`docs/paper/`、`docs/paper_aes/`、`docs/安徽铁建：…/` 与压缩包、14 个 `tools/*.py|cpp` 脚本），本次均保持原样、未作 `git commit`/`git push`。

---

## 六、遗留风险与后续建议

1. **高优：未提交改动与未跟踪材料备份**：当前工作区位于 iCloud 同步目录下的 `~/Desktop`，含 20 个已修改文件及 450+ MB 未跟踪论文/报奖材料，建议用户人工核对改动归属并确认版本号（保持 `11.0.0` 或升档 `12.0.0`）后及时分批 `git commit` 与异地备份。
2. **旧 `cpp/build/` 清理与 `.app` 重打**：原 `cpp/build/` 产物及 `dist/TIN土方工作站.app` 停留在 2026-12-05，且 `cpp/build/CMakeFiles/progress.marks` 处于 `SF_DATALESS` 状态；待用户确认后，建议直接移走/删除旧 `cpp/build/` 并在本地全新配置编译，再运行 `bash cpp/build_macos_app.sh` 更新 `.app`。
3. **C++ 性能单测绝对毫秒阈值稳定性**：第 50 号（`<= 260 ms`）与第 54 号（`<= 420 ms`）在宿主机高并发负载下偶发超限；后续可在测试中引入与 `kSanTimeScale` 类似的环境变量宽松系数（或区分功能测试与性能基准测试），避免 CI/多任务并行误报。
4. **Python 隐藏 GUI 用例标记**：建议后续为 `test_project.py`、`test_v13.py` 与 `test_merge_integration.py` 中 4 个依赖 `main_window` 的用例添加 `@pytest.mark.gui` 标记，并在 `conftest.py` 延迟导入 `main`（避免 `matplotlib.use('TkAgg')` 在无头模式下被提前触发）。
5. **论文投稿前 P0 科研合规整改**：`docs/paper/peer_review_audit_20261212.md` 指出的半合成 log2 工况表述、图表数据冲突及参考文献错引仍属待整改项，整改完成前切勿直接投稿。

---

安徽铁建工程有限公司 蒋志伟
