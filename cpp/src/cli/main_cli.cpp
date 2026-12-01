#include "core/ai_assistant.hpp"
#include "core/ai_optimizer.hpp"
#include "core/analysis.hpp"
#include "core/calculator.hpp"
#include "core/engineering.hpp"
#include "io/io.hpp"
#include "nlohmann/json.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <filesystem>
#include <iostream>
#include <optional>
#include <string>
#include <vector>

namespace {

void print_usage() {
    std::cout << "TIN Earthwork CLI v10.0 (C++20 Million-Tri, Flood, Phasing & Bedrock Engine)\n"
              << "Usage:\n"
              << "  tin_earthwork_cli --input <points.xlsx|csv|dat|las|xml|asc> [options]\n"
              << "Options:\n"
              << "  --design-z <elev>     Set flat design elevation (default: median/balance)\n"
              << "  --balance             Solve zero cut/fill balance elevation H0\n"
              << "  --ai-opt              Run joint grade & haul cost optimizer\n"
              << "  --pareto              Compute 3D Pareto non-dominated plans\n"
              << "  --multi-bench <K>     Run principal-slope K-bench DP optimizer (2..4)\n"
              << "  --corridor            Run sample corridor earthwork & grade optimization\n"
              << "  --strata              Compute multi-stratum geotechnical excavation cost\n"
              << "  --bishop              Compute Bishop simplified circular slope stability\n"
              << "  --stormwater          Compute watershed stormwater peak & ditch/culvert sizing\n"
              << "  --carbon              Compute borrow/spoil balance & diesel/CO2e footprint\n"
              << "  --storage             Compute detention pond elevation-area-storage curve\n"
              << "  --pad                 Compute building pad grading & auto-balance FFE\n"
              << "  --stakeout            Generate construction stakeout table & stakeout.csv\n"
              << "  --trench              Compute municipal pipe trench excavation, backfill & shoring\n"
              << "  --progress            Run two-stage terrain progress & over-excavation audit\n"
              << "  --stage-file <path>   Optional stage survey file for --progress\n"
              << "  --stockpile           Compute sloping-base stockpile volume & asset value\n"
              << "  --solar               Compute 360 viewshed & solar aspect suitability\n"
              << "  --flood               Simulate flood inundation depth bands & shoreline\n"
              << "  --phasing             Schedule phased construction zones & S-curve\n"
              << "  --borehole            Compute 3D IDW borehole bedrock & rock blasting volumes\n"
              << "  --out-dir <dir>       Export BOQ/Trench/Phasing/Stakeout CSV, HTML, GeoJSON, LandXML, OBJ, STL, GLB, DEM, DXF\n"
              << "  --json                Emit machine-readable JSON summary to stdout\n";
}

std::string lower_ext(const std::string& p) {
    std::string ext = std::filesystem::path(tin::utf8_to_wide(p)).extension().string();
    for (char& c : ext) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return ext;
}

} // namespace

int main(int argc, char** argv) {
    std::string input_path;
    std::string out_dir;
    std::optional<double> design_z;
    bool solve_bal = false;
    bool run_ai_opt = false;
    bool run_pareto = false;
    int multi_k = 0;
    bool run_corridor = false;
    bool run_strata = false;
    bool run_bishop = false;
    bool run_stormwater = false;
    bool run_carbon = false;
    bool run_storage = false;
    bool run_pad = false;
    bool run_stakeout = false;
    bool run_trench = false;
    bool run_progress = false;
    std::string stage_file;
    bool run_stockpile = false;
    bool run_solar = false;
    bool run_flood = false;
    bool run_phasing = false;
    bool run_borehole = false;
    bool json_mode = false;

    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if (a == "--help" || a == "-h") {
            print_usage();
            return 0;
        } else if (a == "--input" && i + 1 < argc) {
            input_path = argv[++i];
        } else if (a == "--out-dir" && i + 1 < argc) {
            out_dir = argv[++i];
        } else if (a == "--design-z" && i + 1 < argc) {
            design_z = std::stod(argv[++i]);
        } else if (a == "--balance") {
            solve_bal = true;
        } else if (a == "--ai-opt") {
            run_ai_opt = true;
        } else if (a == "--pareto") {
            run_pareto = true;
        } else if (a == "--multi-bench" && i + 1 < argc) {
            multi_k = std::stoi(argv[++i]);
        } else if (a == "--corridor") {
            run_corridor = true;
        } else if (a == "--strata") {
            run_strata = true;
        } else if (a == "--bishop") {
            run_bishop = true;
        } else if (a == "--stormwater") {
            run_stormwater = true;
        } else if (a == "--carbon") {
            run_carbon = true;
        } else if (a == "--storage") {
            run_storage = true;
        } else if (a == "--pad") {
            run_pad = true;
        } else if (a == "--stakeout") {
            run_stakeout = true;
        } else if (a == "--trench") {
            run_trench = true;
        } else if (a == "--progress") {
            run_progress = true;
        } else if (a == "--stage-file" && i + 1 < argc) {
            stage_file = argv[++i];
        } else if (a == "--stockpile") {
            run_stockpile = true;
        } else if (a == "--solar") {
            run_solar = true;
        } else if (a == "--flood") {
            run_flood = true;
        } else if (a == "--phasing") {
            run_phasing = true;
        } else if (a == "--borehole") {
            run_borehole = true;
        } else if (a == "--json") {
            json_mode = true;
        }
    }

    if (input_path.empty()) {
        std::cerr << "Error: --input is required\n";
        print_usage();
        return 2;
    }

    try {
        tin::ImportPointsResult imp;
        std::string ext = lower_ext(input_path);
        if (ext == ".xml") {
            auto xml = tin::import_landxml_12(input_path);
            imp.points = std::move(xml.points);
            imp.detected_format = "LandXML 1.2 Surface (.xml)";
        } else if (ext == ".asc") {
            imp = tin::import_dem_asc(input_path, 1);
        } else {
            imp = tin::import_points_file(input_path);
        }
        tin::ProjectData proj;
        proj.project_name = std::filesystem::path(tin::utf8_to_wide(input_path)).stem().string();
        proj.points = imp.points;

        tin::TINEarthworkCalculator calc(design_z.value_or(0.0));
        calc.add_points(proj.points);
        calc.build_tin();

        double used_z = design_z.value_or(0.0);
        if (solve_bal || !design_z.has_value()) {
            auto bal = tin::solve_balance_elevation(calc, proj.settings.soil_factors);
            used_z = bal.elevation;
        }
        proj.settings.design_elevation = used_z;
        calc.set_design_elevation(used_z);

        auto res = calc.run_full_calculation();
        auto haul = tin::compute_haul_plan_routed(res, 4, 3);
        auto health = tin::detect_survey_anomalies(proj.points);
        auto uncert = tin::analyze_uncertainty_and_recommend(calc, 0.03, 6, 6);
        auto sig = tin::analyze_change_significance(calc, 0.03);
        auto drain = tin::analyze_drainage_and_ponding(res, 0.3, false);

        std::optional<tin::GradeOptimizationResult> grade_opt;
        if (run_ai_opt) grade_opt = tin::optimize_grade_cost(calc);

        std::optional<tin::GradeParetoResult> pareto;
        if (run_pareto) pareto = tin::compute_grade_pareto_frontier(calc);

        std::optional<tin::MultiBenchResult> mb;
        if (multi_k >= 2) mb = tin::optimize_multi_bench_terraces(calc, tin::HaulCostParams{}, multi_k, 220.0);

        std::optional<tin::CorridorResult> cor;
        if (run_corridor && !proj.points.empty()) {
            double x0 = proj.points[0].x, x1 = x0, y0 = proj.points[0].y, y1 = y0;
            for (const auto& p : proj.points) {
                x0 = std::min(x0, p.x); x1 = std::max(x1, p.x);
                y0 = std::min(y0, p.y); y1 = std::max(y1, p.y);
            }
            double ym = 0.5 * (y0 + y1);
            cor = tin::compute_corridor_earthwork(calc, {{x0 + 2.0, ym}, {x1 - 2.0, ym}});
        }

        std::optional<tin::GeoStrataResult> geo_strata;
        if (run_strata) geo_strata = tin::compute_geological_strata_volumes(res);

        std::optional<tin::BishopStabilityResult> bishop_stab;
        if (run_bishop) bishop_stab = tin::compute_slope_stability_bishop();

        std::optional<tin::StormwaterDesignResult> stormwater;
        if (run_stormwater) stormwater = tin::compute_watershed_stormwater(res);

        std::optional<tin::CarbonBalanceResult> carbon;
        if (run_carbon) carbon = tin::compute_carbon_and_borrow_balance(res, &haul);

        std::optional<tin::StorageCurveResult> storage;
        if (run_storage) storage = tin::compute_storage_curve(res, 21, 0.0);

        std::optional<tin::BuildingPadResult> pad;
        if (run_pad && !proj.points.empty()) {
            double x0 = proj.points[0].x, x1 = x0, y0 = proj.points[0].y, y1 = y0;
            for (const auto& p : proj.points) {
                x0 = std::min(x0, p.x); x1 = std::max(x1, p.x);
                y0 = std::min(y0, p.y); y1 = std::max(y1, p.y);
            }
            double cx = 0.5 * (x0 + x1), cy = 0.5 * (y0 + y1);
            double hx = std::max(5.0, 0.18 * (x1 - x0)), hy = std::max(5.0, 0.18 * (y1 - y0));
            pad = tin::compute_building_pad_grading(
                calc, {{cx - hx, cy - hy}, {cx + hx, cy - hy}, {cx + hx, cy + hy}, {cx - hx, cy + hy}});
        }

        std::optional<tin::StakeoutTableResult> stakeout;
        if (run_stakeout) stakeout = tin::generate_stakeout_table(res, proj.boundary, 20.0);

        std::optional<tin::PipeTrenchResult> trench;
        if (run_trench) trench = tin::compute_pipe_trench(calc);

        std::optional<tin::ProgressAuditResult> progress;
        if (run_progress && !proj.points.empty()) {
            std::vector<tin::SurveyPoint> spts;
            if (!stage_file.empty()) {
                spts = tin::import_points_file(stage_file).points;
            } else {
                spts = proj.points;
                for (auto& pt : spts) pt.z = pt.z + 0.6 * (used_z - pt.z);
            }
            if (spts.size() >= 3) {
                progress = tin::compute_progress_audit(calc, res, spts);
            }
        }

        std::optional<tin::StockpileResult> stockpile;
        if (run_stockpile) stockpile = tin::compute_stockpile_volume(calc);

        std::optional<tin::ViewshedResult> viewshed;
        std::optional<tin::SolarSuitabilityResult> solar;
        if (run_solar && !proj.points.empty()) {
            double sx = 0.0, sy = 0.0;
            for (const auto& pt : proj.points) { sx += pt.x; sy += pt.y; }
            viewshed = tin::compute_viewshed_analysis(
                calc, {sx / static_cast<double>(proj.points.size()), sy / static_cast<double>(proj.points.size())});
            solar = tin::compute_solar_suitability(res);
        }

        std::optional<tin::FloodSimResult> flood;
        if (run_flood) flood = tin::compute_flood_simulation(res);

        std::optional<tin::PhasingPlanResult> phasing;
        if (run_phasing) phasing = tin::compute_earthwork_phasing(res);

        std::optional<tin::BoreholeBedrockResult> borehole;
        if (run_borehole) borehole = tin::compute_borehole_bedrock_volumes(res);

        auto fleet = tin::estimate_earthwork_fleet(res, &haul);
        auto diag = tin::generate_site_diagnosis(
            proj, &res, &health,
            grade_opt ? &(*grade_opt) : nullptr,
            &uncert);

        if (!out_dir.empty()) {
            std::filesystem::path od(tin::utf8_to_wide(out_dir));
            std::filesystem::create_directories(od);
            auto j = [&](const wchar_t* name) { return tin::wide_to_utf8((od / name).wstring()); };
            tin::export_boq_csv(proj, res, &haul, tin::HaulCostParams{}, nullptr, nullptr, &fleet, j(L"boq.csv"));
            tin::export_ai_report_html(
                proj, &res,
                grade_opt ? &(*grade_opt) : nullptr,
                &health, &uncert, &sig, &drain, &diag, j(L"ai_report.html"),
                nullptr, &fleet,
                pareto ? &(*pareto) : nullptr,
                mb ? &(*mb) : nullptr,
                geo_strata ? &(*geo_strata) : nullptr,
                bishop_stab ? &(*bishop_stab) : nullptr,
                stormwater ? &(*stormwater) : nullptr,
                carbon ? &(*carbon) : nullptr,
                storage ? &(*storage) : nullptr,
                pad ? &(*pad) : nullptr,
                stakeout ? &(*stakeout) : nullptr,
                trench ? &(*trench) : nullptr,
                progress ? &(*progress) : nullptr,
                stockpile ? &(*stockpile) : nullptr,
                viewshed ? &(*viewshed) : nullptr,
                solar ? &(*solar) : nullptr,
                flood ? &(*flood) : nullptr,
                phasing ? &(*phasing) : nullptr,
                borehole ? &(*borehole) : nullptr);
            tin::export_geojson(
                proj, &res, &health, &uncert,
                mb ? &(*mb) : nullptr,
                cor ? &(*cor) : nullptr,
                nullptr,
                j(L"site.geojson"));
            tin::export_landxml_12(proj, res, j(L"terrain.xml"));
            tin::export_obj_mesh(res, j(L"terrain.obj"), 1.0);
            tin::export_stl_binary(res, j(L"terrain.stl"), 1.0, 1.0);
            tin::export_glb_mesh(res, j(L"terrain.glb"), 1.0, true);
            tin::export_dem_asc(res, j(L"terrain.asc"), 0.0, false);
            if (stakeout) tin::export_stakeout_csv(*stakeout, j(L"stakeout.csv"));
            if (trench) tin::export_trench_csv(*trench, j(L"trench.csv"));
            if (phasing) tin::export_phasing_csv(*phasing, j(L"phasing.csv"));
            tin::export_ai_overlays_dxf(&res, &health, &uncert, &haul, nullptr, j(L"ai_overlays.dxf"));
            if (pareto) tin::export_pareto_csv(*pareto, j(L"pareto.csv"));
            if (cor) tin::export_corridor_csv(*cor, j(L"corridor.csv"));
        }

        if (json_mode) {
            nlohmann::json js;
            js["project"] = proj.project_name;
            js["format"] = imp.detected_format;
            js["points"] = proj.points.size();
            js["design_elevation"] = used_z;
            js["total_cut"] = res.total_cut;
            js["total_fill"] = res.total_fill;
            js["net_volume"] = res.net_volume;
            js["computed_area"] = res.computed_area;
            js["haul_cost"] = haul.estimated_cost;
            js["health_score"] = health.health_score;
            js["elapsed_ms"] = res.elapsed_ms;
            if (grade_opt) js["grade_opt_cost"] = grade_opt->optimized.total_cost;
            if (pareto) js["pareto_count"] = pareto->plans.size();
            if (mb) js["multi_bench_count"] = mb->bench_count;
            if (cor) js["corridor_cut"] = cor->total_cut;
            if (geo_strata) {
                js["geo_strata_cost"] = geo_strata->total_cost;
                js["rock_ratio_pct"] = geo_strata->rock_ratio_pct;
            }
            if (bishop_stab) js["bishop_fs_min"] = bishop_stab->fs_min;
            if (stormwater) {
                js["stormwater_qp_m3s"] = stormwater->peak_discharge_m3s;
                js["culvert_dn_mm"] = stormwater->culvert_dn_mm;
            }
            if (carbon) js["total_co2e_ton"] = carbon->total_co2e_ton;
            if (storage) js["storage_max_vol_m3"] = storage->max_storage_m3;
            if (pad) js["pad_total_vol_m3"] = pad->total_cut_m3 + pad->total_fill_m3;
            if (stakeout) js["stakeout_count"] = stakeout->points.size();
            if (trench) js["trench_exc_m3"] = trench->excavation_m3;
            if (progress) js["progress_pct"] = progress->overall_completion_pct;
            if (stockpile) js["stockpile_vol_m3"] = stockpile->volume_above_m3;
            if (viewshed) js["viewshed_visible_pct"] = viewshed->visible_ratio_pct;
            if (solar) js["solar_optimal_area_pct"] = solar->optimal_area_pct;
            if (flood) js["flooded_ratio_pct"] = flood->flooded_ratio_pct;
            if (phasing) js["phasing_days"] = phasing->total_days;
            if (borehole) js["hard_rock_ratio_pct"] = borehole->hard_rock_ratio_pct;
            std::cout << js.dump(2) << "\n";
        } else {
            std::cout << "[" << proj.project_name << "] pts=" << proj.points.size()
                      << " H=" << used_z << "m cut=" << res.total_cut
                      << "m3 fill=" << res.total_fill << "m3 haul_cost=¥" << haul.estimated_cost << "\n";
        }
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "CLI Error: " << e.what() << "\n";
        return 1;
    }
}
