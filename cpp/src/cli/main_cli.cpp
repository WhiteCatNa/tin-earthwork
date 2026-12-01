#include "core/ai_assistant.hpp"
#include "core/ai_optimizer.hpp"
#include "core/analysis.hpp"
#include "core/calculator.hpp"
#include "core/delaunay.hpp"
#include "core/engineering.hpp"
#include "core/version.hpp"
#include "io/io.hpp"
#include "nlohmann/json.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cctype>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <optional>
#include <string>
#include <vector>

namespace {

void print_usage() {
    std::cout << "TIN Earthwork CLI v" << tin::TIN_CASS_VERSION_STR
              << " (" << tin::TIN_CASS_EDITION_STR << ")\n"
              << "Usage:\n"
              << "  tin_earthwork_cli --input <points.xlsx|csv|dat|las|xml|asc> [options]\n"
              << "  tin_earthwork_cli --paper-bench <out.json>\n"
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
              << "  --svg                 Export publication-grade vector cartographic map (site_plan.svg)\n"
              << "  --paper-bench <json>  Run reproducible C++20 paper ablation & scalability benchmarks\n"
              << "  --out-dir <dir>       Export BOQ/Trench/Phasing/Stakeout CSV, HTML, SVG, GeoJSON, LandXML, OBJ, STL, GLB, DEM, DXF\n"
              << "  --json                Emit machine-readable JSON summary to stdout\n";
}

std::string lower_ext(const std::string& p) {
    std::string ext = std::filesystem::path(tin::utf8_to_wide(p)).extension().string();
    for (char& c : ext) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return ext;
}

template <typename Fn>
std::vector<tin::SurveyPoint> make_synth_grid(int nx, int ny, double step, Fn zfn) {
    std::vector<tin::SurveyPoint> pts;
    pts.reserve(static_cast<size_t>(nx) * static_cast<size_t>(ny));
    int id = 1;
    for (int j = 0; j < ny; ++j) {
        double y = static_cast<double>(j) * step;
        for (int i = 0; i < nx; ++i) {
            double x = static_cast<double>(i) * step;
            pts.push_back(tin::SurveyPoint{"P" + std::to_string(id++), x, y, zfn(x, y), 0.0, 0.0, false});
        }
    }
    return pts;
}

int run_paper_benchmarks(const std::string& out_json_path) {
    nlohmann::json root;
    root["version"] = tin::TIN_CASS_VERSION_STR;
    root["edition"] = tin::TIN_CASS_EDITION_STR;

    // 预热
    {
        auto warm = make_synth_grid(32, 32, 2.0, [](double x, double y) { return 30.0 + 0.02 * x - 0.01 * y; });
        tin::TINEarthworkCalculator cw(30.0);
        cw.add_points(warm);
        cw.run_full_calculation();
    }

    // 1. 端到端规模扩展性基准 (1k ~ 500k 点)
    nlohmann::json scale_arr = nlohmann::json::array();
    struct ScaleCfg { int nx; int ny; double step; };
    const ScaleCfg scale_cfgs[] = {
        {32, 32, 5.0},
        {71, 71, 3.0},
        {101, 101, 2.0},
        {224, 224, 1.5},
        {317, 317, 1.0},
        {500, 500, 1.0},
        {707, 707, 1.0}
    };
    for (const auto& cfg : scale_cfgs) {
        auto pts = make_synth_grid(cfg.nx, cfg.ny, cfg.step, [](double x, double y) {
            return 40.0 + 0.015 * x - 0.011 * y + 0.4 * std::sin(0.03 * x);
        });
        auto t0 = std::chrono::steady_clock::now();
        tin::TINEarthworkCalculator c(36.0);
        c.add_points(pts);
        auto r = c.run_full_calculation();
        auto t1 = std::chrono::steady_clock::now();
        double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
        double kpts_s = (ms > 0.0) ? (static_cast<double>(pts.size()) / ms) : 0.0;
        scale_arr.push_back({
            {"points", pts.size()},
            {"triangles", r.triangle_count},
            {"area_m2", r.computed_area},
            {"net_volume_m3", r.net_volume},
            {"elapsed_ms", ms},
            {"throughput_kpts_per_sec", kpts_s}
        });
    }
    root["scalability"] = scale_arr;

    // 2. 并行强扩展性基准 (1 / 2 / 4 / 8 线程 @ 250k & 500k 点)
    nlohmann::json par_obj;
    for (int side : {500, 707}) {
        auto pts = make_synth_grid(side, side, 1.0, [](double x, double y) {
            return 40.0 + 0.015 * x - 0.011 * y;
        });
        double base_vol_ms = 0.0;
        double base_total_ms = 0.0;
        double ref_cut = 0.0;
        double ref_fill = 0.0;
        nlohmann::json t_arr = nlohmann::json::array();
        for (unsigned nt : {1u, 2u, 4u, 8u}) {
            auto t0 = std::chrono::steady_clock::now();
            tin::TINEarthworkCalculator c(36.0);
            c.set_num_threads(nt);
            c.add_points(pts);
            c.build_tin();
            auto tv0 = std::chrono::steady_clock::now();
            auto r = c.calculate_volumes();
            auto tv1 = std::chrono::steady_clock::now();
            double vol_ms = std::chrono::duration<double, std::milli>(tv1 - tv0).count();
            double total_ms = std::chrono::duration<double, std::milli>(tv1 - t0).count();
            if (nt == 1u) {
                base_vol_ms = vol_ms;
                base_total_ms = total_ms;
                ref_cut = r.total_cut;
                ref_fill = r.total_fill;
            }
            double max_diff = std::max(std::abs(r.total_cut - ref_cut), std::abs(r.total_fill - ref_fill));
            t_arr.push_back({
                {"threads", nt},
                {"vol_ms", vol_ms},
                {"total_ms", total_ms},
                {"vol_speedup", (vol_ms > 0.0) ? (base_vol_ms / vol_ms) : 1.0},
                {"total_speedup", (total_ms > 0.0) ? (base_total_ms / total_ms) : 1.0},
                {"max_diff_m3", max_diff}
            });
        }
        par_obj[side == 500 ? "pts_250k" : "pts_500k"] = t_arr;
    }
    root["parallel_scaling"] = par_obj;

    // 3. 工程方法精度对照 (精确 TIN vs 方格网 5m/10m/20m vs 平行断面 10m/20m)
    auto surf_fn = [](double x, double y) {
        return 25.0 + 3.2 * std::sin(0.038 * x) * std::cos(0.032 * y) + 0.025 * (x - 80.0);
    };
    auto ref_pts = make_synth_grid(161, 161, 1.0, surf_fn);
    tin::TINEarthworkCalculator c_ref(25.2);
    c_ref.add_points(ref_pts);
    auto r_ref = c_ref.run_full_calculation();

    auto surv_pts = make_synth_grid(33, 33, 5.0, surf_fn);
    tin::TINEarthworkCalculator c_m(25.2);
    c_m.add_points(surv_pts);
    c_m.set_boundary({{0.0, 0.0}, {160.0, 0.0}, {160.0, 160.0}, {0.0, 160.0}});
    auto r_tin = c_m.run_full_calculation();

    nlohmann::json acc_arr = nlohmann::json::array();
    auto push_acc = [&](const std::string& name, double cut, double fill, double el_ms) {
        double ec = (r_ref.total_cut > 0.0) ? (100.0 * std::abs(cut - r_ref.total_cut) / r_ref.total_cut) : 0.0;
        double ef = (r_ref.total_fill > 0.0) ? (100.0 * std::abs(fill - r_ref.total_fill) / r_ref.total_fill) : 0.0;
        acc_arr.push_back({
            {"method", name},
            {"cut_m3", cut},
            {"fill_m3", fill},
            {"cut_err_pct", ec},
            {"fill_err_pct", ef},
            {"mean_err_pct", 0.5 * (ec + ef)},
            {"elapsed_ms", el_ms}
        });
    };
    push_acc("Exact_TIN", r_tin.total_cut, r_tin.total_fill, r_tin.elapsed_ms);
    for (double sp : {5.0, 10.0, 20.0}) {
        auto t0 = std::chrono::steady_clock::now();
        auto gc = tin::run_grid_check(c_m, r_tin, sp);
        auto t1 = std::chrono::steady_clock::now();
        double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
        push_acc("Grid_" + std::to_string(static_cast<int>(sp)) + "m", gc.total_cut, gc.total_fill, ms);
    }
    for (double sp : {10.0, 20.0}) {
        auto t0 = std::chrono::steady_clock::now();
        auto sc = tin::run_sections(c_m, sp, 0.0, 200);
        auto t1 = std::chrono::steady_clock::now();
        double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
        push_acc("Section_" + std::to_string(static_cast<int>(sp)) + "m", sc.total_cut, sc.total_fill, ms);
    }
    root["method_accuracy"] = {
        {"ref_cut_m3", r_ref.total_cut},
        {"ref_fill_m3", r_ref.total_fill},
        {"methods", acc_arr}
    };

    // 4. 设计面优化消融实验（3 类典型地形 + 3D Pareto 非支配前沿）
    nlohmann::json opt_arr = nlohmann::json::array();
    struct TerrainCase { std::string name; int n; double step; double sx; double sy; double amp; };
    const TerrainCase tcases[] = {
        {"Gentle_2pct", 15, 12.0, 0.02, -0.015, 0.4},
        {"Rolling_6pct", 15, 12.0, 0.055, 0.035, 1.4},
        {"Steep_45deg_14pct", 17, 10.0, 0.14, 0.14, 0.6}
    };
    tin::HaulCostParams cost_p;
    for (const auto& tc : tcases) {
        auto pts = make_synth_grid(tc.n, tc.n, tc.step, [&](double x, double y) {
            return 20.0 + tc.sx * x + tc.sy * y + tc.amp * std::sin(0.05 * x) * std::cos(0.05 * y);
        });
        tin::TINEarthworkCalculator co(20.0);
        co.add_points(pts);
        co.build_tin();
        tin::GradeOptConstraints gc;
        gc.max_slope_x = 4.0;
        gc.max_slope_y = 4.0;
        auto go = tin::optimize_grade_cost(co, cost_p, gc);
        auto mb = tin::optimize_multi_bench_terraces(co, cost_p, 3, 220.0);
        double flat_cost = go.flat_balance.total_cost;
        double ls_cost = go.best_fit.total_cost;
        double opt_cost = go.optimized.total_cost;
        double mb_cost = std::min(flat_cost, mb.total_cost);
        opt_arr.push_back({
            {"terrain", tc.name},
            {"flat_cost", flat_cost},
            {"best_fit_cost", ls_cost},
            {"grade_opt_cost", opt_cost},
            {"multi_bench_k3_cost", mb_cost},
            {"ls_savings_pct", (flat_cost > 0.0) ? 100.0 * (flat_cost - ls_cost) / flat_cost : 0.0},
            {"grade_opt_savings_pct", (flat_cost > 0.0) ? 100.0 * (flat_cost - opt_cost) / flat_cost : 0.0},
            {"multi_bench_savings_pct", (flat_cost > 0.0) ? 100.0 * (flat_cost - mb_cost) / flat_cost : 0.0}
        });
    }
    auto pf_pts = make_synth_grid(15, 15, 12.0, [](double x, double y) {
        return 22.0 + 0.045 * x + 0.03 * y + 1.5 * std::sin(0.05 * x) * std::cos(0.045 * y);
    });
    tin::TINEarthworkCalculator cp(24.0);
    cp.add_points(pf_pts);
    cp.build_tin();
    auto pareto = tin::compute_grade_pareto_frontier(cp, cost_p);
    nlohmann::json pf_arr = nlohmann::json::array();
    for (const auto& pl : pareto.plans) {
        pf_arr.push_back({
            {"name", pl.tag},
            {"total_volume_m3", pl.total_moved_volume},
            {"total_cost", pl.summary.total_cost},
            {"max_depth_m", std::max(pl.max_cut_depth, pl.max_fill_depth)}
        });
    }
    root["optimization_ablation"] = {
        {"terrains", opt_arr},
        {"pareto_frontier", pf_arr}
    };

    // 5. 工程全模块性能与鲁棒几何谓词验证
    auto bowl = make_synth_grid(21, 21, 5.0, [](double x, double y) {
        double dx = x - 50.0, dy = y - 50.0;
        return 10.0 + 0.002 * (dx * dx + dy * dy);
    });
    tin::TINEarthworkCalculator ce(15.0);
    ce.add_points(bowl);
    auto re = ce.run_full_calculation();
    auto fl = tin::compute_flood_simulation(re, 12.5);
    auto ph = tin::compute_earthwork_phasing(re);
    auto bh = tin::compute_borehole_bedrock_volumes(re);
    auto sw = tin::compute_watershed_stormwater(re);
    auto bi = tin::compute_slope_stability_bishop();
    auto tr = tin::compute_pipe_trench(ce);

    // 7-8 位大坐标 CGCS2000 UTM 共线微扰判定校验
    double o_pos = tin::robust_orient2d({39500123.0, 4200456.0}, {39500123.0 + 10.0, 4200456.0 + 10.0},
                                       {39500123.0 + 20.0, 4200456.0 + 20.0 + 1e-7});
    double o_neg = tin::robust_orient2d({39500123.0, 4200456.0}, {39500123.0 + 10.0, 4200456.0 + 10.0},
                                       {39500123.0 + 20.0, 4200456.0 + 20.0 - 1e-7});

    root["engineering_validation"] = {
        {"flood_ms", fl.elapsed_ms},
        {"flooded_ratio_pct", fl.flooded_ratio_pct},
        {"phasing_ms", ph.elapsed_ms},
        {"phasing_days", ph.total_days},
        {"borehole_ms", bh.elapsed_ms},
        {"hard_rock_ratio_pct", bh.hard_rock_ratio_pct},
        {"stormwater_ms", sw.elapsed_ms},
        {"stormwater_qp_m3s", sw.peak_discharge_m3s},
        {"bishop_ms", bi.elapsed_ms},
        {"bishop_fs_min", bi.fs_min},
        {"trench_ms", tr.elapsed_ms},
        {"trench_exc_m3", tr.excavation_m3},
        {"robust_predicate_utm_ok", (o_pos > 0.0 && o_neg < 0.0)}
    };

    std::filesystem::path op(tin::utf8_to_wide(out_json_path));
    if (op.has_parent_path()) std::filesystem::create_directories(op.parent_path());
    std::ofstream ofs(op, std::ios::binary);
    ofs << root.dump(2) << "\n";
    std::cout << "Paper benchmarks written to: " << out_json_path << "\n";
    return 0;
}

} // namespace

int main(int argc, char** argv) {
    std::string input_path;
    std::string out_dir;
    std::string paper_bench_out;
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
    bool run_svg = false;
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
        } else if (a == "--paper-bench" && i + 1 < argc) {
            paper_bench_out = argv[++i];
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
        } else if (a == "--svg") {
            run_svg = true;
        } else if (a == "--json") {
            json_mode = true;
        }
    }

    if (!paper_bench_out.empty()) {
        try {
            return run_paper_benchmarks(paper_bench_out);
        } catch (const std::exception& e) {
            std::cerr << "Paper Benchmark Error: " << e.what() << "\n";
            return 1;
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
            if (run_svg) {
                tin::export_publication_svg(
                    proj, res, j(L"site_plan.svg"),
                    &haul,
                    mb ? &(*mb) : nullptr,
                    flood ? &(*flood) : nullptr);
            }
            if (pareto) tin::export_pareto_csv(*pareto, j(L"pareto.csv"));
            if (cor) tin::export_corridor_csv(*cor, j(L"corridor.csv"));
        }

        if (json_mode) {
            nlohmann::json js;
            js["project"] = proj.project_name;
            js["version"] = tin::TIN_CASS_VERSION_STR;
            js["svg_exported"] = (run_svg && !out_dir.empty());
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
