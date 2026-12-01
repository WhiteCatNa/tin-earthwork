#include "core/calculator.hpp"
#include "io/io.hpp"
#include "ui/app.hpp"
#include "ui/theme.hpp"
#include "imgui.h"

#include <cmath>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {

std::string find_test_xlsx(int argc, char** argv) {
    if (argc >= 2 && std::filesystem::exists(argv[1])) {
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
