#include "core/ai_assistant.hpp"
#include "core/calculator.hpp"
#include "io/io.hpp"
#include "ui/app.hpp"
#include "ui/cad_canvas.hpp"
#include "ui/theme.hpp"
#include "ui/viewport_3d.hpp"
#include "imgui.h"

#include <algorithm>
#include <cfloat>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <thread>

namespace {

std::filesystem::path fs_path_from_utf8(const std::string& p) {
#ifdef _WIN32
    return std::filesystem::path(tin::utf8_to_wide(p));
#else
    return std::filesystem::path(p);
#endif
}

std::string find_test_xlsx(int argc, char** argv) {
    if (argc >= 2 && std::filesystem::exists(fs_path_from_utf8(argv[1]))) {
        return argv[1];
    }
    const char* candidates[] = {
        "test_data_1000.xlsx",
        "../test_data_1000.xlsx",
        "../../test_data_1000.xlsx",
    };
    for (const char* c : candidates) {
        if (std::filesystem::exists(c)) return c;
    }
    return "";
}

void check_true(bool cond, const std::string& msg) {
    if (!cond) {
        throw std::runtime_error("UI test assertion failed: " + msg);
    }
}

int render_one_frame(tin::ui::CassApp& app) {
    ImGuiIO& io = ImGui::GetIO();
    io.DisplaySize = ImVec2(1440.0f, 900.0f);
    io.DeltaTime = 1.0f / 60.0f;
    ImGui::NewFrame();
    app.render();
    ImGui::Render();
    ImDrawData* dd = ImGui::GetDrawData();
    if (!dd) return 0;
    int total_vtx = 0;
    for (int i = 0; i < dd->CmdListsCount; ++i) {
        total_vtx += dd->CmdLists[i]->VtxBuffer.Size;
    }
    return total_vtx;
}

} // namespace

int main(int argc, char** argv) {
    IMGUI_CHECKVERSION();
    ImGui::CreateContext();

    ImGuiIO& io = ImGui::GetIO();
    io.IniFilename = nullptr;
    io.DisplaySize = ImVec2(1440.0f, 900.0f);
    io.DeltaTime = 1.0f / 60.0f;

    tin::ui::ThemeFonts fonts = tin::ui::setup_imgui_fonts_and_style(1.0f, 2.0f);
    unsigned char* tex_pixels = nullptr;
    int tex_w = 0, tex_h = 0;
    io.Fonts->GetTexDataAsRGBA32(&tex_pixels, &tex_w, &tex_h);
    check_true(tex_pixels != nullptr && tex_w > 0 && tex_h > 0 && tex_w <= 16384 && tex_h <= 16384,
               "ImGui Retina font atlas built within GPU texture limit");

    tin::ui::CassApp app(nullptr, fonts);

    std::string xlsx = find_test_xlsx(argc, argv);
    check_true(!xlsx.empty(), "test_data_1000.xlsx found");
    check_true(app.load_points_from_path(xlsx), "load test_data_1000.xlsx");
    app.generate_auto_outline();
    app.set_design_elevation(50.0);
    app.enable_grid_check(true, 15.0);
    app.enable_contours(true, 0.0);
    check_true(app.run_calculation(), "run TIN calculation");

    // 触发完整 AI 全流程诊断与优化 + 专题模块，确保所有叠加图层与 Tab 7 渲染有效
    check_true(app.compute_haul_action(), "haul action");
    check_true(app.compute_slope_action(), "slope action");
    check_true(app.run_ai_full_workflow_action(), "AI full workflow action");
    check_true(app.grade_opt_result() != nullptr, "grade opt populated");
    check_true(app.health_report() != nullptr, "health report populated");
    check_true(app.uncertainty_report() != nullptr, "uncertainty report populated");

    // 渲染全部 7 个标签页（含新增「AI智能」页）
    int min_vtx = 1000000;
    for (int tab = 0; tab < 7; ++tab) {
        app.set_inspector_tab(tab);
        int vtx = render_one_frame(app);
        min_vtx = std::min(min_vtx, vtx);
        check_true(vtx > 200, "non-empty draw list on tab " + std::to_string(tab));
    }

    // 测试交互测距与测面积工具模式渲染
    app.set_tool_mode(tin::ui::CadToolMode::MeasureDist);
    check_true(render_one_frame(app) > 200, "MeasureDist frame renders");
    app.set_tool_mode(tin::ui::CadToolMode::MeasureArea);
    check_true(render_one_frame(app) > 200, "MeasureArea frame renders");
    app.set_tool_mode(tin::ui::CadToolMode::Select);

    app.set_dark_mode(false);
    check_true(render_one_frame(app) > 200, "light mode frame renders");
    app.set_dark_mode(true);

    app.set_3d_view(true);
    check_true(render_one_frame(app) > 200, "3D viewport with AI pins & legend renders");
    app.set_3d_view(false);

    // 命令行双语自然语言指令与 Tab 补全检查
    app.execute_command("HELP");
    app.execute_command("把标高设为50.2");
    check_true(app.result() != nullptr, "result valid after Chinese elevation command");
    app.execute_command("优化总费用");
    check_true(app.grade_opt_result() != nullptr, "grade opt valid after Chinese command");
    app.execute_command("检查测点异常");
    app.execute_command("推荐6个补测点");
    check_true(app.uncertainty_report() != nullptr && app.uncertainty_report()->recommendations.size() == 6,
               "Chinese survey rec command sets count=6");
    app.execute_command("SIGNIF");
    app.execute_command("THIN");
    app.execute_command("DRAIN");
    app.execute_command("SENSITIVITY");
    app.execute_command("BENCH");
    app.execute_command("FLEET");
    check_true(app.significance_report() != nullptr && app.thinning_result() != nullptr &&
               app.drainage_report() != nullptr && app.sensitivity_result() != nullptr &&
               app.stepped_result() != nullptr && app.fleet_result() != nullptr,
               "significance, thinning, drainage, sensitivity, stepped, fleet reports populated");
    app.set_inspector_tab(6);
    check_true(render_one_frame(app) > 200, "AI tab with sensitivity curve renders");
    app.execute_command("PARETO");
    app.execute_command("MULTIBENCH");
    check_true(app.pareto_result() != nullptr && app.pareto_result()->plans.size() >= 3,
               "PARETO UI command populates >=3 plans");
    check_true(app.multi_bench_result() != nullptr && !app.multi_bench_result()->benches.empty(),
               "MULTIBENCH UI command populates multi-bench result");
    app.execute_command("APPLY_BENCH");
    check_true(render_one_frame(app) > 200, "AI tab renders after Pareto & MultiBench apply");
    app.set_inspector_tab(0);
    check_true(render_one_frame(app) > 200, "CAD viewport with stepped/multibench overlay renders");
    app.set_3d_view(true);
    app.set_3d_color_mode(tin::ui::ColorMode3D::SlopeDrainage);
    check_true(render_one_frame(app) > 200, "3D SlopeDrainage risk color mode renders");
    app.set_3d_view(false);

    // v5.0 廊道/Bruckner曲线/多级基坑与避障调配路径 UI 回归验证
    app.execute_command("CORRIDOR");
    app.execute_command("PIT");
    app.execute_command("HAUL");
    check_true(app.corridor_result() != nullptr && app.corridor_result()->stations.size() >= 3,
               "CORRIDOR UI command populates stations");
    check_true(app.pit_result() != nullptr && app.pit_result()->excavation_volume > 0.0,
               "PIT UI command populates excavation volume");
    check_true(app.haul_result() != nullptr && !app.haul_result()->flows.empty(),
               "HAUL UI command populates haul flows");
    app.set_inspector_tab(6);
    check_true(render_one_frame(app) > 200, "Tab 7 with Bruckner chart and v5 2D CAD overlays renders");

    // v6.0 径流汇水 / 挡墙比选 / 框选局域算量 / 点查工具 / 深度直方图 & 示例场景渲染验证
    app.execute_command("RUNOFF");
    app.execute_command("WALL");
    app.execute_command("BOXQUERY");
    app.execute_command("QUERYPT");
    app.set_tool_mode(tin::ui::CadToolMode::Select);
    check_true(app.depth_histogram() != nullptr && app.depth_histogram()->bands.size() == 8,
               "depth histogram populated after calculation");
    check_true(app.runoff_result() != nullptr && !app.runoff_result()->arrows.empty(),
               "RUNOFF UI command populates runoff flow arrows");
    check_true(app.wall_compare_result() != nullptr && app.wall_compare_result()->wall_volume_m3 > 0.0,
               "WALL UI command populates retaining wall comparison");
    app.set_inspector_tab(2);
    check_true(render_one_frame(app) > 200, "Summary tab with depth histogram renders");
    app.set_inspector_tab(5);
    check_true(render_one_frame(app) > 200, "Engineering tab with runoff and wall compare renders");
    check_true(app.load_preset_scenario(2) && app.haul_result() != nullptr,
               "Preset obstacle haul scenario loads cleanly");
    check_true(render_one_frame(app) > 200, "Preset obstacle scenario renders cleanly");

    // v6.4 岩土分层算量造价 + Bishop 边坡圆弧稳定 + 3D 视口回归验证
    app.execute_command("GEOSTRATA");
    app.execute_command("BISHOP");
    check_true(app.geo_strata_result() != nullptr && app.geo_strata_result()->strata.size() == 4,
               "GEOSTRATA UI command populates 4 geological strata");
    check_true(app.bishop_result() != nullptr && app.bishop_result()->fs_min > 0.5,
               "BISHOP UI command populates slope stability Fs");
    app.execute_command("STORMWATER");
    app.execute_command("CARBON");
    check_true(app.stormwater_result() != nullptr && app.stormwater_result()->peak_discharge_m3s > 0.0 &&
               app.stormwater_result()->culvert_dn_mm >= 400,
               "STORMWATER UI command populates peak discharge & culvert DN");
    check_true(app.carbon_result() != nullptr && app.carbon_result()->total_co2e_ton > 0.0,
               "CARBON UI command populates borrow/spoil balance & CO2e");
    app.execute_command("STORAGE");
    app.execute_command("PAD");
    app.execute_command("STAKEOUT");
    app.execute_command("HELMERT");
    check_true(app.storage_result() != nullptr && app.storage_result()->points.size() >= 10,
               "STORAGE UI command populates curve points");
    check_true(app.pad_result() != nullptr && app.pad_result()->pad_area_m2 > 0.0,
               "PAD UI command populates building pad & daylight slope");
    check_true(app.stakeout_result() != nullptr && !app.stakeout_result()->points.empty(),
               "STAKEOUT UI command populates field stakeout table");
    check_true(app.helmert_result() != nullptr && app.helmert_result()->valid,
               "HELMERT UI command populates 4-param transform");
    app.set_inspector_tab(5);
    check_true(render_one_frame(app) > 200, "Engineering tab with v8 Storage, Pad, Stakeout & Helmert renders");
    app.set_3d_view(true);
    app.set_3d_color_mode(tin::ui::ColorMode3D::Hillshade);
    check_true(render_one_frame(app) > 200, "3D viewport with haul/corridor/Hillshade overlays renders cleanly");
    app.set_3d_view(false);

    // v9.4 市政管沟、两期进度结算、斜坡料堆、360°视域与光伏坡向玫瑰回归验证
    app.execute_command("TRENCH");
    app.execute_command("PROGRESS");
    app.execute_command("STOCKPILE");
    app.execute_command("VIEWSHED");
    app.execute_command("SOLAR");
    check_true(app.trench_result() != nullptr && app.trench_result()->stations.size() >= 2,
               "TRENCH UI command populates stations & volumes");
    check_true(app.progress_result() != nullptr && app.progress_result()->evaluated_area_m2 > 0.0,
               "PROGRESS UI command populates dynamic settlement audit");
    check_true(app.stockpile_result() != nullptr && app.stockpile_result()->footprint_area_m2 > 0.0,
               "STOCKPILE UI command populates heap volume & value");
    check_true(app.viewshed_result() != nullptr && app.viewshed_result()->rays.size() == 72,
               "VIEWSHED UI command populates 72-azimuth radar rays");
    check_true(app.solar_result() != nullptr && app.solar_result()->sectors.size() == 8,
               "SOLAR UI command populates 8 aspect rose sectors");
    app.set_inspector_tab(5);
    check_true(render_one_frame(app) > 200, "Engineering tab with v9 Trench, Progress, Stockpile & Solar Rose renders");

    // v10.4 洪水淹没风险、分期施工 S 曲线与钻孔 IDW 三维基岩面板回归验证
    app.execute_command("FLOOD");
    app.execute_command("PHASING");
    app.execute_command("BOREHOLE");
    check_true(app.flood_result() != nullptr && app.flood_result()->risk_bands.size() == 4,
               "FLOOD UI command populates inundation & 4 risk bands");
    check_true(app.phasing_result() != nullptr && app.phasing_result()->phases.size() == 4,
               "PHASING UI command populates 4 phases & S-curve");
    check_true(app.borehole_result() != nullptr && app.borehole_result()->borehole_count >= 4,
               "BOREHOLE UI command populates IDW bedrock excavation");
    app.set_inspector_tab(5);
    check_true(render_one_frame(app) > 200, "Engineering tab with v10 Flood, Phasing S-Curve & Borehole renders");
    app.set_3d_view(true);
    check_true(render_one_frame(app) > 200, "3D viewport with flood water plane renders cleanly");
    app.set_3d_view(false);

    // v11.0 成品新增示例场景 6/7 与 EXP_SVG 指令路由校验
    check_true(app.load_preset_scenario(5) && app.flood_result() != nullptr && app.phasing_result() != nullptr,
               "Preset Scenario 6 loads Flood + Phasing S-Curve cleanly");
    check_true(app.load_preset_scenario(6) && app.trench_result() != nullptr && app.borehole_result() != nullptr,
               "Preset Scenario 7 loads Pipe Trench + Borehole IDW cleanly");
    auto svg_intent = tin::parse_engineering_intent("EXP_SVG");
    check_true(svg_intent.action == tin::AssistantAction::ExportPublicationSvg,
               "EXP_SVG routes to ExportPublicationSvg action");
    check_true(render_one_frame(app) > 200, "Preset Scenario 7 renders cleanly");

    auto comps = tin::suggest_command_completions("AI");
    check_true(comps.size() >= 2, "Tab completion returns AI commands");

    // 边界回归：空指令/未知指令防御、Undo/Redo 往返、空间相关不确定度参数更新与日志清空
    app.execute_command("");
    app.execute_command("   ");
    app.execute_command("UNKNOWN_CMD_BOUNDARY_PROBE");
    check_true(render_one_frame(app) > 200, "Frame renders cleanly after empty/unknown commands");

    app.generate_rect_boundary();
    check_true(app.undo(), "Undo reverts boundary edit cleanly");
    check_true(app.redo(), "Redo reapplies boundary edit cleanly");
    check_true(render_one_frame(app) > 200, "Frame renders cleanly after Undo/Redo roundtrip");

    app.set_measure_sigma(0.03);
    app.set_corr_length(15.0);
    check_true(app.run_uncertainty_action() && app.uncertainty_report() != nullptr,
               "Uncertainty action with spatial correlation length succeeds");
    app.set_inspector_tab(6);
    check_true(render_one_frame(app) > 200, "AI tab renders after spatial-correlation uncertainty");

    // 棱柱体平行横断面模式 UI 闭环校验
    app.set_section_prismoidal(true);
    check_true(app.section_prismoidal(), "section_prismoidal getter reflects true");
    check_true(app.run_sections_action(25.0, 0.0) &&
               app.result() != nullptr && app.result()->sections.has_value() &&
               app.result()->sections->used_prismoidal &&
               !app.result()->sections->stations.empty(),
               "Prismoidal parallel sections populate in UI state");
    app.set_inspector_tab(3);
    check_true(render_one_frame(app) > 200, "Profile/Sections tab renders cleanly in prismoidal mode");

    app.clear_console_log();
    check_true(render_one_frame(app) > 200, "Frame renders cleanly after console log clear");

    // Wave 1 Viewport3D 对抗回归：CGCS2000 精度防坍缩 / 相机奇异角与 NaN 净化 / 退化地形 / 125k 水密 LOD 与 16-bit 顶点预算
    {
        auto render_vp3d_frame = [](tin::ui::Viewport3D& vp,
                                    const tin::ProjectData& proj,
                                    const tin::CalculationResult* res,
                                    const std::string& tag) {
            ImGuiIO& fio = ImGui::GetIO();
            fio.DisplaySize = ImVec2(1440.0f, 900.0f);
            fio.DeltaTime = 1.0f / 60.0f;
            ImGui::NewFrame();
            ImGui::SetNextWindowPos(ImVec2(0.0f, 0.0f), ImGuiCond_Always);
            ImGui::SetNextWindowSize(ImVec2(1100.0f, 760.0f), ImGuiCond_Always);
            ImGui::Begin("##vp3d_adv_host", nullptr,
                         ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoSavedSettings);
            vp.render(proj, res);
            ImGui::End();
            ImGui::Render();
            ImDrawData* dd = ImGui::GetDrawData();
            check_true(dd != nullptr, tag + ": ImDrawData non-null");
            int total_vtx = 0;
            for (int i = 0; i < dd->CmdListsCount; ++i) {
                const ImDrawList* cl = dd->CmdLists[i];
                check_true(cl->VtxBuffer.Size < 65536,
                           tag + ": 16-bit ImDrawIdx vertex budget < 65536 (got " +
                           std::to_string(cl->VtxBuffer.Size) + ")");
                for (int v = 0; v < cl->VtxBuffer.Size; ++v) {
                    const ImVec2& pos = cl->VtxBuffer[v].pos;
                    check_true(std::isfinite(pos.x) && std::isfinite(pos.y),
                               tag + ": all ImDrawList vertices finite");
                }
                total_vtx += cl->VtxBuffer.Size;
            }
            return total_vtx;
        };

        auto make_grid_result = [](int nx, int ny, double step, double ox, double oy,
                                   auto z_fn, double design_z) {
            tin::CalculationResult r;
            r.design_min = design_z;
            r.design_max = design_z;
            r.triangles.reserve(static_cast<size_t>(nx * ny * 2));
            int tid = 0;
            for (int ix = 0; ix < nx; ++ix) {
                for (int iy = 0; iy < ny; ++iy) {
                    const double x0 = ox + ix * step;
                    const double x1 = ox + (ix + 1) * step;
                    const double y0 = oy + iy * step;
                    const double y1 = oy + (iy + 1) * step;
                    auto mk_pt = [&](double x, double y) {
                        tin::SurveyPoint sp;
                        sp.x = x;
                        sp.y = y;
                        sp.z = z_fn(x - ox, y - oy);
                        sp.design_z = design_z;
                        sp.delta_z = sp.z - design_z;
                        sp.has_design_z = true;
                        return sp;
                    };
                    tin::SurveyPoint p00 = mk_pt(x0, y0);
                    tin::SurveyPoint p10 = mk_pt(x1, y0);
                    tin::SurveyPoint p11 = mk_pt(x1, y1);
                    tin::SurveyPoint p01 = mk_pt(x0, y1);
                    const double tri_area = 0.5 * step * step;
                    auto push_tri = [&](const tin::SurveyPoint& a,
                                        const tin::SurveyPoint& b,
                                        const tin::SurveyPoint& c) {
                        tin::Triangle t;
                        t.id = tid++;
                        t.p0 = a;
                        t.p1 = b;
                        t.p2 = c;
                        t.area = tri_area;
                        t.avg_delta_z = (a.delta_z + b.delta_z + c.delta_z) / 3.0;
                        t.volume = t.avg_delta_z * tri_area;
                        const bool has_pos = (a.delta_z > 0.0 || b.delta_z > 0.0 || c.delta_z > 0.0);
                        const bool has_neg = (a.delta_z < 0.0 || b.delta_z < 0.0 || c.delta_z < 0.0);
                        t.is_mixed = has_pos && has_neg;
                        if (t.volume >= 0.0) {
                            t.cut_volume = t.volume;
                            t.cut_area = tri_area;
                        } else {
                            t.fill_volume = -t.volume;
                            t.fill_area = tri_area;
                        }
                        r.total_cut += t.cut_volume;
                        r.total_fill += t.fill_volume;
                        r.computed_area += tri_area;
                        r.triangles.push_back(t);
                    };
                    push_tri(p00, p10, p11);
                    push_tri(p00, p11, p01);
                }
            }
            r.triangle_count = static_cast<int>(r.triangles.size());
            r.net_volume = r.total_cut - r.total_fill;
            return r;
        };

        tin::ProjectData empty_proj;

        // 1) CGCS2000 大坐标平移不变性与 0.01 m 防 float32 坍缩
        {
            constexpr double kShiftX = 38500000.0;
            constexpr double kShiftY = 3500000.0;
            auto slope_z = [](double lx, double ly) { return 50.0 + 0.1 * lx - 0.05 * ly; };
            tin::CalculationResult res_loc = make_grid_result(5, 5, 2.0, 0.0, 0.0, slope_z, 50.2);
            tin::CalculationResult res_cgcs = make_grid_result(5, 5, 2.0, kShiftX, kShiftY, slope_z, 50.2);

            tin::ui::Viewport3D vp_loc;
            tin::ui::Viewport3D vp_cgcs;
            vp_loc.reset_isometric();
            vp_cgcs.reset_isometric();
            render_vp3d_frame(vp_loc, empty_proj, &res_loc, "vp3d_local");
            render_vp3d_frame(vp_cgcs, empty_proj, &res_cgcs, "vp3d_cgcs2000");

            const double samples[3][2] = {{0.0, 0.0}, {5.0, 5.0}, {10.0, 10.0}};
            for (const auto& s : samples) {
                const double z = slope_z(s[0], s[1]);
                ImVec2 p_loc{0.0f, 0.0f}, p_cgcs{0.0f, 0.0f};
                double d_loc = 0.0, d_cgcs = 0.0;
                check_true(vp_loc.project_world_point(s[0], s[1], z, p_loc, &d_loc),
                           "vp3d_local project_world_point succeeds");
                check_true(vp_cgcs.project_world_point(s[0] + kShiftX, s[1] + kShiftY, z, p_cgcs, &d_cgcs),
                           "vp3d_cgcs2000 project_world_point succeeds");
                const float err = std::hypot(p_loc.x - p_cgcs.x, p_loc.y - p_cgcs.y);
                check_true(err < 1e-3f && std::abs(d_loc - d_cgcs) < 1e-6,
                           "CGCS2000 3D projection translation invariant < 1e-3 px");
            }
            // 相距 0.01 m 的两点在 3.85e7 大坐标下必须严格可区分（防 float32 4m 坍缩）
            ImVec2 pa{0.0f, 0.0f}, pb{0.0f, 0.0f};
            check_true(vp_cgcs.project_world_point(kShiftX, kShiftY, 50.0, pa) &&
                       vp_cgcs.project_world_point(kShiftX + 0.01, kShiftY, 50.0, pb),
                       "CGCS2000 0.01m pair projects cleanly");
            check_true(std::hypot(pa.x - pb.x, pa.y - pb.y) > 1e-3f,
                       "CGCS2000 0.01m separated points stay strictly distinguishable (no float32 collapse)");
        }

        // 2) 相机奇异角 / NaN / Inf / 除零 / 极端滚轮净化
        {
            const float kNaN = std::numeric_limits<float>::quiet_NaN();
            const float kInf = std::numeric_limits<float>::infinity();
            tin::CalculationResult res_small = make_grid_result(
                4, 4, 2.5, 0.0, 0.0, [](double lx, double ly) { return 20.0 + 0.05 * lx - 0.03 * ly; }, 20.1);
            tin::ui::Viewport3D vp;
            const float bad_pitches[3] = {90.0f, -90.0f, kNaN};
            const float bad_yaws[3] = {kInf, -kInf, kNaN};
            const float bad_zooms[3] = {0.0f, -5.0f, kNaN};
            const float bad_exags[3] = {0.0f, -2.0f, kNaN};
            for (int k = 0; k < 3; ++k) {
                vp.pitch_deg = bad_pitches[k];
                vp.yaw_deg = bad_yaws[k];
                vp.zoom = bad_zooms[k];
                vp.z_exaggeration = bad_exags[k];
                vp.flood_enabled = true;
                vp.flood_water_level = kNaN;
                vp.clip_enabled = true;
                vp.clip_axis = 99;
                vp.clip_ratio = kNaN;
                io.MousePos = ImVec2(550.0f, 380.0f);
                io.MouseDelta = ImVec2(kNaN, kInf);
                io.MouseWheel = 1e6f;
                render_vp3d_frame(vp, empty_proj, &res_small, "vp3d_camera_sanitize_" + std::to_string(k));
                check_true(std::isfinite(vp.pitch_deg) && vp.pitch_deg >= 2.0f && vp.pitch_deg <= 89.0f,
                           "Viewport3D pitch_deg sanitized into [2, 89]");
                check_true(std::isfinite(vp.yaw_deg), "Viewport3D yaw_deg finite");
                check_true(std::isfinite(vp.zoom) && vp.zoom >= 0.2f && vp.zoom <= 8.0f,
                           "Viewport3D zoom sanitized into [0.2, 8]");
                check_true(std::isfinite(vp.z_exaggeration) &&
                           vp.z_exaggeration >= 0.1f && vp.z_exaggeration <= 50.0f,
                           "Viewport3D z_exaggeration sanitized into [0.1, 50]");
                check_true(std::isfinite(vp.flood_water_level) && std::isfinite(vp.clip_ratio),
                           "Viewport3D flood/clip params sanitized finite");
            }
            io.MousePos = ImVec2(-FLT_MAX, -FLT_MAX);
            io.MouseDelta = ImVec2(0.0f, 0.0f);
            io.MouseWheel = 0.0f;
        }

        // 3) 空地形 / 单点退化 / 全 NaN / 全平场(z_min==z_max) / 竖向退化网格 + 5 种着色与三轴剖切
        {
            const double dNaN = std::numeric_limits<double>::quiet_NaN();
            tin::ui::Viewport3D vp;

            tin::CalculationResult res_empty;
            render_vp3d_frame(vp, empty_proj, &res_empty, "vp3d_empty");
            check_true(vp.rendered_tri_count() == 0, "Empty terrain renders 0 triangles");

            tin::CalculationResult res_single;
            tin::Triangle single_tri;
            single_tri.id = 0;
            single_tri.p0 = {"S0", 10.0, 20.0, 50.0, 50.0, 0.0, true};
            single_tri.p1 = single_tri.p0;
            single_tri.p2 = single_tri.p0;
            single_tri.area = 0.0;
            res_single.triangles.push_back(single_tri);
            res_single.triangle_count = 1;
            render_vp3d_frame(vp, empty_proj, &res_single, "vp3d_single_point");
            check_true(vp.rendered_tri_count() == 0, "Zero-area single-point terrain renders 0 triangles");

            tin::CalculationResult res_nan;
            tin::Triangle nan_tri = single_tri;
            nan_tri.p0.x = dNaN;
            nan_tri.p1.y = dNaN;
            nan_tri.p2.z = dNaN;
            nan_tri.area = dNaN;
            res_nan.triangles.push_back(nan_tri);
            res_nan.triangle_count = 1;
            render_vp3d_frame(vp, empty_proj, &res_nan, "vp3d_all_nan");
            check_true(vp.rendered_tri_count() == 0, "All-NaN terrain renders 0 triangles");

            tin::CalculationResult res_vert;
            tin::Triangle vert_tri;
            vert_tri.id = 0;
            vert_tri.p0 = {"V0", 10.0, 20.0, 50.0, 52.0, -2.0, true};
            vert_tri.p1 = {"V1", 10.0, 20.0, 55.0, 52.0, 3.0, true};
            vert_tri.p2 = {"V2", 10.0, 20.0, 60.0, 52.0, 8.0, true};
            vert_tri.area = 0.0;
            res_vert.triangles.push_back(vert_tri);
            res_vert.triangle_count = 1;
            render_vp3d_frame(vp, empty_proj, &res_vert, "vp3d_vertical_degenerate");

            tin::CalculationResult res_flat = make_grid_result(
                3, 3, 5.0, 0.0, 0.0, [](double, double) { return 50.0; }, 50.0);
            const tin::ui::ColorMode3D modes[5] = {
                tin::ui::ColorMode3D::CutFill,
                tin::ui::ColorMode3D::Elevation,
                tin::ui::ColorMode3D::Wireframe,
                tin::ui::ColorMode3D::SlopeDrainage,
                tin::ui::ColorMode3D::Hillshade,
            };
            for (int m = 0; m < 5; ++m) {
                vp.color_mode = modes[m];
                vp.clip_enabled = true;
                vp.clip_axis = m % 3;
                vp.clip_ratio = 0.8f;
                render_vp3d_frame(vp, empty_proj, &res_flat, "vp3d_flat_mode_" + std::to_string(m));
                check_true(vp.rendered_tri_count() > 0, "Flat terrain renders >0 triangles in mode " + std::to_string(m));
            }
        }

        // 4) 250×250 网格（125,000 三角面）无头 16-bit 顶点压力、水密 LOD 与中心悬停拾取
        {
            auto hill_z = [](double lx, double ly) {
                return 50.0 + 0.02 * lx - 0.01 * ly + 0.3 * std::sin(0.05 * lx);
            };
            tin::CalculationResult res_125k = make_grid_result(250, 250, 1.0, 0.0, 0.0, hill_z, 51.0);
            check_true(res_125k.triangles.size() == 125000, "125k synthetic mesh generated");

            tin::ui::Viewport3D vp;
            vp.reset_isometric();
            vp.color_mode = tin::ui::ColorMode3D::CutFill;
            vp.show_wireframe = true;
            vp.flood_enabled = true;
            vp.flood_water_level = 51.2f;
            render_vp3d_frame(vp, empty_proj, &res_125k, "vp3d_125k_shaded_flood");
            check_true(vp.is_lod_active(), "125k TIN activates watertight LOD");
            check_true(vp.rendered_tri_count() > 1000 && vp.rendered_tri_count() <= 16500,
                       "125k TIN LOD rendered_tri_count within (1000, 16500]");

            // 将鼠标移到中心投影点再渲染一帧验证悬停拾取
            ImVec2 center_scr{0.0f, 0.0f};
            check_true(vp.project_world_point(125.3, 125.7, hill_z(125.3, 125.7), center_scr),
                       "125k center point projects cleanly");
            io.MousePos = center_scr;
            render_vp3d_frame(vp, empty_proj, &res_125k, "vp3d_125k_hover");
            check_true(vp.hovered_tri_id() >= 0, "125k LOD center hover picks valid triangle id");

            // 线框模式同样必须守住 16-bit 顶点预算 < 65536
            vp.color_mode = tin::ui::ColorMode3D::Wireframe;
            render_vp3d_frame(vp, empty_proj, &res_125k, "vp3d_125k_wireframe");
            check_true(vp.rendered_tri_count() > 1000, "125k wireframe mode renders cleanly");

            io.MousePos = ImVec2(-FLT_MAX, -FLT_MAX);
        }
    }

    // Wave 1 CassApp / ThemePalette / CadCanvas 无头 UI 对抗回归 (#124 + #125)
    {
        const auto ui_tmp = std::filesystem::temp_directory_path() / "tin_wave1_ui_adv";
        std::error_code ec;
        std::filesystem::remove_all(ui_tmp, ec);
        std::filesystem::create_directories(ui_tmp, ec);
        auto to_utf8 = [](const std::filesystem::path& p) -> std::string {
#ifdef _WIN32
            return tin::wide_to_utf8(p.wstring());
#else
            return p.string();
#endif
        };

        // 1) R4 A->B 失败零污染 + 跳行持久 + 原子保存与修订号脏标记一致 (#124)
        {
            const auto csv_a = ui_tmp / "site_a.csv";
            {
                std::ofstream ofs(csv_a, std::ios::binary);
                ofs << "id,x,y,z\nA1,0,0,50.0\nA2,20,0,51.0\nA3,20,20,52.0\nA4,0,20,51.0\n";
            }
            const auto csv_b_skip = ui_tmp / "site_b_skip.csv";
            {
                std::ofstream ofs(csv_b_skip, std::ios::binary);
                ofs << "id,x,y,z\nB1,0,0,60.0\nBAD1,abc,0,60.0\nB2,30,0,61.0\nBAD2,0,nan,61.0\nB3,30,30,62.0\nB4,0,30,61.0\n";
            }
            const auto bad_file = ui_tmp / "corrupt.csv";
            {
                std::ofstream ofs(bad_file, std::ios::binary);
                ofs << "not_valid_data_at_all\n";
            }
            const auto bad_json = ui_tmp / "corrupt.tinproj.json";
            {
                std::ofstream ofs(bad_json, std::ios::binary);
                ofs << "{broken json";
            }
            const auto missing_file = ui_tmp / "does_not_exist.csv";

            tin::ui::CassApp a1(nullptr, fonts);
            check_true(a1.load_points_from_path(to_utf8(csv_a)), "Load valid dataset A");
            check_true(a1.import_state() == tin::ui::ImportState::Loaded, "Import state Loaded after A");
            a1.generate_rect_boundary();
            a1.set_design_elevation(50.5);
            check_true(a1.run_calculation(), "Run calculation on A");

            const size_t a_pts = a1.project().points.size();
            const size_t a_bnd = a1.project().boundary.size();
            const double a_cut = a1.result()->total_cut;
            const bool a_dirty = a1.is_dirty();
            const std::string a_src = a1.loaded_points_source();

            // 连续尝试导入损坏/不存在文件 B：全部返回 false 且 A 100% 不变
            check_true(!a1.load_points_from_path(to_utf8(missing_file)), "Missing points B fails");
            check_true(a1.import_state() == tin::ui::ImportState::Error, "Import state becomes Error on failed B");
            check_true(!a1.load_points_from_path(to_utf8(bad_file)), "Corrupt points B fails");
            check_true(!a1.load_compare_from_path(to_utf8(bad_file)), "Corrupt compare B fails");
            check_true(!a1.load_project_from_path(to_utf8(bad_json)), "Corrupt project B fails");
            check_true(!a1.load_landxml_from_path(to_utf8(bad_file)), "Corrupt LandXML B fails");
            check_true(!a1.load_dem_asc_from_path(to_utf8(bad_file)), "Corrupt DEM ASC B fails");
            check_true(a1.project().points.size() == a_pts &&
                       a1.project().boundary.size() == a_bnd &&
                       a1.result() != nullptr &&
                       std::abs(a1.result()->total_cut - a_cut) < 1e-12 &&
                       a1.is_dirty() == a_dirty &&
                       a1.loaded_points_source() == a_src,
                       "Failed B imports preserve A points/boundary/result/dirty/source 100%");
            a1.dismiss_import_error();
            check_true(a1.import_state() == tin::ui::ImportState::Loaded, "dismiss_import_error restores Loaded");

            // 原子工程保存 + 失败保脏 + 撤销回保存点自动干净
            const auto save_dir = ui_tmp / "save_atomic";
            std::filesystem::create_directories(save_dir, ec);
            const auto proj_file = save_dir / "site.tinproj.json";
            check_true(a1.is_dirty(), "Edited A is dirty before save");
            check_true(!a1.save_project_to_path(to_utf8(save_dir)), "Saving to directory fails cleanly");
            check_true(!a1.save_project_to_path(to_utf8(save_dir / "missing_sub" / "x.json")),
                       "Saving to missing parent fails cleanly");
            check_true(a1.is_dirty(), "Failed save keeps dirty flag true");
            check_true(a1.save_project_to_path(to_utf8(proj_file)), "Atomic save to valid path succeeds");
            check_true(!a1.is_dirty(), "Successful save clears dirty flag");
            int file_cnt = 0;
            for (const auto& ent : std::filesystem::directory_iterator(save_dir)) {
                (void)ent;
                ++file_cnt;
            }
            check_true(file_cnt == 1, "Atomic save leaves zero stray .tmp files");

            a1.generate_rect_boundary(1.5);
            check_true(a1.is_dirty(), "Boundary edit after save marks dirty");
            check_true(a1.undo(), "Undo edit back to saved revision");
            check_true(!a1.is_dirty(), "Undo back to saved revision automatically clears dirty flag");

            // 含 2 条坏行 CSV：import_skipped_count()==2 在撤销/重做后不洗白
            check_true(a1.load_points_from_path(to_utf8(csv_b_skip)), "Load CSV with 2 bad rows");
            check_true(a1.import_skipped_count() == 2, "import_skipped_count == 2 after load");
            a1.generate_rect_boundary(0.5);
            check_true(a1.undo() && a1.redo(), "Undo/Redo roundtrip after skip load");
            check_true(a1.import_skipped_count() == 2, "import_skipped_count preserved across edit/undo/redo");

            // 异步导入代数令牌竞争 + 析构中途安全收敛
            check_true(a1.start_async_import_points(to_utf8(csv_a)), "Start async import A");
            check_true(a1.start_async_import_points(to_utf8(csv_b_skip)), "Supersede with async import B");
            for (int iter = 0; iter < 500 && a1.is_async_busy(); ++iter) {
                a1.poll_async_tasks();
                std::this_thread::sleep_for(std::chrono::milliseconds(5));
            }
            a1.poll_async_tasks();
            check_true(!a1.is_async_busy(), "Async import settled cleanly");
            check_true(a1.loaded_points_source() == to_utf8(csv_b_skip),
                       "Only latest generation async import B committed");

            {
                tin::ui::CassApp ephemeral(nullptr, fonts);
                check_true(ephemeral.load_points_from_path(to_utf8(csv_a)), "Load points in ephemeral CassApp");
                (void)ephemeral.start_async_calculation();
                // 作用域结束立即析构：~CassApp 必须安全取消并 join 后台线程无崩溃
            }

            // 撤销栈上限 <= 50 & 空栈防御 & 全共线拒绝
            tin::ui::CassApp a_empty(nullptr, fonts);
            check_true(!a_empty.undo() && !a_empty.redo(), "Empty stack undo/redo return false");
            for (int k = 1; k <= 56; ++k) {
                a1.generate_rect_boundary(0.1 * static_cast<double>(k));
            }
            check_true(a1.undo_count() <= 50, "Undo stack strictly capped at <= 50");

            const auto col_csv = ui_tmp / "collinear.csv";
            {
                std::ofstream ofs(col_csv, std::ios::binary);
                ofs << "id,x,y,z\nC1,0,0,10\nC2,10,0,10\nC3,20,0,10\n";
            }
            tin::ui::CassApp a_col(nullptr, fonts);
            check_true(a_col.load_points_from_path(to_utf8(col_csv)), "Load collinear points");
            a_col.generate_rect_boundary();
            check_true(a_col.project().boundary.empty(), "Collinear points reject degenerate rect boundary");
        }

        // 2) 双主题 WCAG 对比度全矩阵（正文 >= 15.0，全语义色 >= 4.5）+ 1.5x/2.0x DPI 7 标签页渲染 (#124)
        {
            for (bool dark : {true, false}) {
                const auto& pal = tin::ui::theme_palette(dark);
                const double primary_cr = tin::ui::contrast_ratio(pal.text_primary, pal.window_bg);
                check_true(primary_cr >= 15.0,
                           std::string(dark ? "Dark" : "Light") + " primary text contrast >= 15.0");
                const ImVec4 surfaces[4] = {pal.window_bg, pal.surface_bg, pal.surface_elevated, pal.control_bg};
                const ImVec4 fg_tokens[6] = {
                    pal.text_secondary, pal.accent, pal.cut, pal.fill, pal.success, pal.warning
                };
                for (int si = 0; si < 4; ++si) {
                    for (int fi = 0; fi < 6; ++fi) {
                        const double cr = tin::ui::contrast_ratio(fg_tokens[fi], surfaces[si]);
                        check_true(cr >= 4.5, "Theme semantic contrast >= 4.5 across all 4 surfaces");
                    }
                }
            }
            for (float dpi : {1.5f, 2.0f}) {
                tin::ui::apply_cass_style(true, dpi);
                for (int tab = 0; tab < 7; ++tab) {
                    app.set_inspector_tab(tab);
                    check_true(render_one_frame(app) > 200, "High-DPI tab renders cleanly");
                }
            }
            tin::ui::apply_cass_style(true, 1.0f);
        }

        // 3) CadCanvas 对抗回归：CGCS2000 极端缩放、150k 点 + 200k 面 16-bit 预算/LOD、悬空索引与 NaN OSNAP (#125)
        {
            auto render_canvas_frame = [](tin::ui::CadCanvas& canvas,
                                          const tin::ProjectData& proj,
                                          const tin::CalculationResult* res,
                                          int& sel_id,
                                          const std::string& tag) {
                ImGuiIO& fio = ImGui::GetIO();
                fio.DisplaySize = ImVec2(1440.0f, 900.0f);
                fio.DeltaTime = 1.0f / 60.0f;
                ImGui::NewFrame();
                ImGui::SetNextWindowPos(ImVec2(0.0f, 0.0f), ImGuiCond_Always);
                ImGui::SetNextWindowSize(ImVec2(1100.0f, 760.0f), ImGuiCond_Always);
                ImGui::Begin("##cad_adv_host", nullptr,
                             ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoSavedSettings);
                tin::ui::CadCanvasCallbacks cbs;
                std::optional<tin::Segment> no_prof;
                canvas.render(proj, res, no_prof, sel_id, cbs);
                ImGui::End();
                ImGui::Render();
                ImDrawData* dd = ImGui::GetDrawData();
                check_true(dd != nullptr, tag + ": ImDrawData non-null");
                for (int i = 0; i < dd->CmdListsCount; ++i) {
                    const ImDrawList* cl = dd->CmdLists[i];
                    check_true(cl->VtxBuffer.Size < 65536,
                               tag + ": 16-bit VtxBuffer.Size < 65536 (got " +
                               std::to_string(cl->VtxBuffer.Size) + ")");
                    for (int v = 0; v < cl->VtxBuffer.Size; ++v) {
                        const ImVec2& pos = cl->VtxBuffer[v].pos;
                        check_true(std::isfinite(pos.x) && std::isfinite(pos.y),
                                   tag + ": all CadCanvas vertices finite");
                    }
                }
            };

            // (a) CGCS2000 (38451350.123456, 3504500.654321) 极端缩放（微米 & 百公里）双向逆变换 < 1e-10 m
            constexpr double kCx = 38451350.123456;
            constexpr double kCy = 3504500.654321;
            for (double span : {1e-4, 1e5}) {
                tin::ProjectData p_ext;
                p_ext.points = {
                    {"E0", kCx, kCy, 50.0, 50.0, 0.0, true},
                    {"E1", kCx + span, kCy, 50.0, 50.0, 0.0, true},
                    {"E2", kCx + span, kCy + span, 50.0, 50.0, 0.0, true},
                    {"E3", kCx, kCy + span, 50.0, 50.0, 0.0, true},
                };
                tin::ui::CadCanvas cv;
                cv.fit_view(p_ext.points, {}, ImVec2(1000.0f, 700.0f));
                int sel = -1;
                render_canvas_frame(cv, p_ext, nullptr, sel, "cad_cgcs_extreme_zoom");
                const tin::XY s = cv.world_to_screen_exact(kCx + 0.3 * span, kCy + 0.7 * span);
                const tin::XY w = cv.screen_to_world_exact(s.x, s.y);
                check_true(std::hypot(w.x - (kCx + 0.3 * span), w.y - (kCy + 0.7 * span)) < 1e-10,
                           "CadCanvas CGCS2000 extreme-zoom inverse transform error < 1e-10 m");
            }

            // (b) 150k 测点 + 200k 三角面 16-bit 顶点预算 + 双级 LOD + 悬空索引归零 + NaN OSNAP + 非法 MousePos
            tin::ProjectData p_mega;
            p_mega.points.reserve(150002);
            for (int i = 0; i < 150000; ++i) {
                const double x = static_cast<double>(i % 500) * 2.0;
                const double y = static_cast<double>(i / 500) * 2.0;
                p_mega.points.push_back({"", x, y, 50.0 + 0.01 * x, 50.0, 0.01 * x, true});
            }
            // 混入 2 个 NaN 测点测试 OSNAP 空间索引不失效
            const double dNaN = std::numeric_limits<double>::quiet_NaN();
            p_mega.points.push_back({"NAN1", dNaN, 10.0, 50.0, 50.0, 0.0, true});
            p_mega.points.push_back({"NAN2", 10.0, dNaN, 50.0, 50.0, 0.0, true});

            tin::CalculationResult r_200k;
            r_200k.triangles.reserve(200000);
            int tid = 0;
            for (int ix = 0; ix < 400; ++ix) {
                for (int iy = 0; iy < 250; ++iy) {
                    const double x0 = ix * 2.5, x1 = (ix + 1) * 2.5;
                    const double y0 = iy * 2.4, y1 = (iy + 1) * 2.4;
                    tin::SurveyPoint a{"", x0, y0, 51.0, 50.0, 1.0, true};
                    tin::SurveyPoint b{"", x1, y0, 51.0, 50.0, 1.0, true};
                    tin::SurveyPoint c{"", x1, y1, 49.0, 50.0, -1.0, true};
                    tin::SurveyPoint d{"", x0, y1, 49.0, 50.0, -1.0, true};
                    tin::Triangle t1;
                    t1.id = tid++; t1.p0 = a; t1.p1 = b; t1.p2 = c; t1.area = 3.0; t1.cut_volume = 1.0;
                    tin::Triangle t2;
                    t2.id = tid++; t2.p0 = a; t2.p1 = c; t2.p2 = d; t2.area = 3.0; t2.fill_volume = 1.0;
                    r_200k.triangles.push_back(t1);
                    r_200k.triangles.push_back(t2);
                }
            }
            r_200k.triangle_count = static_cast<int>(r_200k.triangles.size());

            tin::ui::CadCanvas cv_mega;
            cv_mega.fit_view(p_mega.points, {}, ImVec2(1000.0f, 700.0f));
            int sel_mega = -1;
            io.MousePos = ImVec2(500.0f, 350.0f);
            render_canvas_frame(cv_mega, p_mega, &r_200k, sel_mega, "cad_150k_pts_200k_tris");
            const auto st_mega = cv_mega.last_render_stats();
            check_true(st_mega.frame_vtx_count < 65536, "150k pts + 200k tris frame_vtx_count < 65536");
            check_true(st_mega.tri_lod_active && st_mega.point_lod_active,
                       "150k pts + 200k tris activates both triangle and point LOD");

            // result 置 nullptr 后悬空索引安全归零不崩溃；非法 MousePos=(-FLT_MAX,-FLT_MAX) 不污染中心
            render_canvas_frame(cv_mega, p_mega, nullptr, sel_mega, "cad_null_result_after_mega");
            io.MousePos = ImVec2(-FLT_MAX, -FLT_MAX);
            render_canvas_frame(cv_mega, p_mega, nullptr, sel_mega, "cad_invalid_mousepos");
        }

        std::filesystem::remove_all(ui_tmp, ec);
    }

    // WCAG 2.1 正文对比度校核
    const ImGuiStyle& st = ImGui::GetStyle();
    double cr_main = tin::ui::contrast_ratio(st.Colors[ImGuiCol_Text], st.Colors[ImGuiCol_WindowBg]);
    double cr_child = tin::ui::contrast_ratio(st.Colors[ImGuiCol_Text], st.Colors[ImGuiCol_ChildBg]);
    check_true(cr_main >= 4.5 && cr_child >= 4.5, "WCAG AA primary text contrast >= 4.5");

    std::cout << "[PASS] headless_ui_baseline (min_vtx=" << min_vtx
              << ", contrast=" << cr_main << ")\n";

    ImGui::DestroyContext();
    return 0;
}
