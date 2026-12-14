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
#include <cctype>
#include <cerrno>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdlib>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <system_error>
#include <utility>
#include <vector>

namespace {

void print_usage(std::ostream& os = std::cout) {
    os << "TIN Earthwork CLI v" << tin::TIN_CASS_VERSION_STR
       << " (" << tin::TIN_CASS_EDITION_STR << ")\n"
       << "Usage:\n"
       << "  tin_earthwork_cli --input <points.xlsx|csv|dat|las|xml|asc|tinproj.json> [options]\n"
       << "  tin_earthwork_cli --paper-bench <out.json>\n"
       << "Options:\n"
       << "  -h, --help            Show this help message and exit\n"
       << "  -v, --version         Show version information and exit\n"
       << "  --design-z <elev>     Set flat design elevation (default: median/balance)\n"
       << "  --balance             Solve zero cut/fill balance elevation H0\n"
       << "  --sigma-z <m>         Vertical RTK/survey noise sigma_z in meters (default: 0.03, >= 0)\n"
       << "  --corr-len <m>        Spatial exponential correlation length L in meters (default: 0, >= 0)\n"
       << "  --threads <N>         Worker thread count for parallel engine (0=auto, 1..16)\n"
       << "  --sections <spacing>  Compute clipped parallel cross-sections at given spacing (m, > 0)\n"
       << "  --azimuth <deg>       Advancing azimuth in degrees for --sections (default: 0)\n"
       << "  --start-station <m>   Starting absolute railway mileage in meters (e.g. 6048.3 -> K6+048.3)\n"
       << "  --anchor-grid         Snap subsequent section stations to multiples of spacing\n"
       << "  --prismoidal          Use prismoidal formula V=(L/6)(A1+4Am+A2) for --sections\n"
       << "  --contours            Extract elevation contours (automatically enabled with --out-dir)\n"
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

std::filesystem::path path_from_utf8(const std::string& p) {
#ifdef _WIN32
    return std::filesystem::path(tin::utf8_to_wide(p));
#else
    return std::filesystem::path(p);
#endif
}

std::string path_to_utf8(const std::filesystem::path& p) {
#ifdef _WIN32
    return tin::wide_to_utf8(p.wstring());
#else
    return p.string();
#endif
}

std::string lower_ext(const std::string& p) {
    std::string ext = path_to_utf8(path_from_utf8(p).extension());
    for (char& c : ext) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return ext;
}

constexpr size_t kMaxCliPathBytes = 32768;

void sanitize_json_numbers(nlohmann::json& j) {
    if (j.is_number_float()) {
        double v = j.get<double>();
        if (!std::isfinite(v) || v == 0.0) {
            j = 0.0;
        }
    } else if (j.is_array()) {
        for (auto& elem : j) {
            sanitize_json_numbers(elem);
        }
    } else if (j.is_object()) {
        for (auto it = j.begin(); it != j.end(); ++it) {
            sanitize_json_numbers(it.value());
        }
    }
}

std::string safe_json_dump(nlohmann::json j) {
    sanitize_json_numbers(j);
    return j.dump(2, ' ', false, nlohmann::json::error_handler_t::replace);
}

bool require_value(int argc, char** argv, int& i, const std::string& flag,
                   const char*& out, std::string& err) {
    if (i + 1 >= argc) {
        err = "missing value for " + flag;
        return false;
    }
    out = argv[++i];
    if (out == nullptr || out[0] == '\0') {
        err = "empty value for " + flag;
        return false;
    }
    return true;
}

bool require_path_value(int argc, char** argv, int& i, const std::string& flag,
                        std::string& out, std::string& err) {
    const char* raw = nullptr;
    if (!require_value(argc, argv, i, flag, raw, err)) return false;
    std::string s(raw);
    bool all_space = true;
    for (unsigned char ch : s) {
        if (!std::isspace(ch)) {
            all_space = false;
            break;
        }
    }
    if (all_space) {
        err = "whitespace-only path for " + flag;
        return false;
    }
    if (s.size() > kMaxCliPathBytes) {
        err = "path too long for " + flag + " (" + std::to_string(s.size()) + " bytes)";
        return false;
    }
    out = std::move(s);
    return true;
}

void validate_input_file_path(const std::string& raw, const std::string& flag) {
    if (raw.empty() || raw.size() > kMaxCliPathBytes) {
        throw std::runtime_error("Invalid or oversized path for " + flag);
    }
    std::filesystem::path p = path_from_utf8(raw);
    std::error_code ec;
    auto st = std::filesystem::status(p, ec);
    if (ec) {
        if (ec == std::errc::no_such_file_or_directory) {
            throw std::runtime_error(flag + " file does not exist: " + raw);
        }
        throw std::runtime_error("Failed to access " + flag + " path '" + raw + "': " + ec.message());
    }
    if (!std::filesystem::exists(st)) {
        throw std::runtime_error(flag + " file does not exist: " + raw);
    }
    if (std::filesystem::is_directory(st)) {
        throw std::runtime_error(flag + " path is a directory, expected a file: " + raw);
    }
    if (!std::filesystem::is_regular_file(st)) {
        throw std::runtime_error(flag + " path is not a regular file: " + raw);
    }
    ec.clear();
    auto fsize = std::filesystem::file_size(p, ec);
    if (!ec && fsize == 0) {
        throw std::runtime_error(flag + " file is empty: " + raw);
    }
}

std::filesystem::path prepare_output_file_path(const std::string& raw, const std::string& flag) {
    if (raw.empty() || raw.size() > kMaxCliPathBytes) {
        throw std::runtime_error("Invalid or oversized output path for " + flag);
    }
    std::filesystem::path op = path_from_utf8(raw);
    std::error_code ec;
    auto st = std::filesystem::status(op, ec);
    if (ec && ec != std::errc::no_such_file_or_directory) {
        throw std::runtime_error("Invalid output path for " + flag + " '" + raw + "': " + ec.message());
    }
    if (!ec && std::filesystem::is_directory(st)) {
        throw std::runtime_error(flag + " output path is an existing directory: " + raw);
    }
    if (op.has_parent_path()) {
        ec.clear();
        std::filesystem::create_directories(op.parent_path(), ec);
        if (ec) {
            throw std::runtime_error("Failed to create parent directory for " + flag + " '" + raw + "': " + ec.message());
        }
    }
    return op;
}

std::filesystem::path prepare_output_dir(const std::string& raw) {
    if (raw.empty() || raw.size() > kMaxCliPathBytes) {
        throw std::runtime_error("Invalid or oversized path for --out-dir");
    }
    std::filesystem::path od = path_from_utf8(raw);
    std::error_code ec;
    auto st = std::filesystem::status(od, ec);
    if (ec && ec != std::errc::no_such_file_or_directory) {
        throw std::runtime_error("Invalid --out-dir path '" + raw + "': " + ec.message());
    }
    if (!ec && std::filesystem::exists(st) && !std::filesystem::is_directory(st)) {
        throw std::runtime_error("--out-dir exists and is not a directory: " + raw);
    }
    ec.clear();
    std::filesystem::create_directories(od, ec);
    if (ec) {
        throw std::runtime_error("Failed to create --out-dir '" + raw + "': " + ec.message());
    }
    return od;
}

std::vector<tin::SurveyPoint> load_points_any(const std::string& raw_path, const std::string& flag) {
    validate_input_file_path(raw_path, flag);
    std::string ext = lower_ext(raw_path);
    if (ext == ".json") {
        return tin::load_project_json(raw_path).points;
    }
    if (ext == ".xml") {
        return tin::import_landxml_12(raw_path).points;
    }
    if (ext == ".asc") {
        return tin::import_dem_asc(raw_path, 1).points;
    }
    return tin::import_points_file(raw_path).points;
}

bool parse_strict_double(const std::string& flag, const char* raw, double& out, std::string& err) {
    if (raw == nullptr) {
        err = "missing numeric value for " + flag;
        return false;
    }
    const char* p = raw;
    while (*p != '\0' && std::isspace(static_cast<unsigned char>(*p))) ++p;
    if (*p == '\0') {
        err = "empty numeric value for " + flag;
        return false;
    }
    const char* check_hex = (*p == '+' || *p == '-') ? (p + 1) : p;
    if (check_hex[0] == '0' && (check_hex[1] == 'x' || check_hex[1] == 'X')) {
        err = "hexadecimal float not allowed for " + flag + ": '" + raw + "'";
        return false;
    }
    errno = 0;
    char* end = nullptr;
    double val = std::strtod(p, &end);
    if (end == p) {
        err = "invalid numeric value for " + flag + ": '" + raw + "'";
        return false;
    }
    while (*end != '\0' && std::isspace(static_cast<unsigned char>(*end))) ++end;
    if (*end != '\0') {
        err = "invalid trailing characters in " + flag + ": '" + raw + "'";
        return false;
    }
    if (!std::isfinite(val) || (errno == ERANGE && val == 0.0)) {
        err = "non-finite or out-of-range numeric value for " + flag + ": '" + raw + "'";
        return false;
    }
    if (val == 0.0) val = 0.0;
    out = val;
    return true;
}

bool parse_strict_int(const std::string& flag, const char* raw, int& out, std::string& err) {
    if (raw == nullptr) {
        err = "missing integer value for " + flag;
        return false;
    }
    const char* p = raw;
    while (*p != '\0' && std::isspace(static_cast<unsigned char>(*p))) ++p;
    if (*p == '\0') {
        err = "empty integer value for " + flag;
        return false;
    }
    errno = 0;
    char* end = nullptr;
    long long val = std::strtoll(p, &end, 10);
    if (end == p) {
        err = "invalid integer value for " + flag + ": '" + raw + "'";
        return false;
    }
    while (*end != '\0' && std::isspace(static_cast<unsigned char>(*end))) ++end;
    if (*end != '\0') {
        err = "invalid integer value for " + flag + ": '" + raw + "'";
        return false;
    }
    if (errno == ERANGE ||
        val < static_cast<long long>(std::numeric_limits<int>::min()) ||
        val > static_cast<long long>(std::numeric_limits<int>::max())) {
        err = "integer out of range for " + flag + ": '" + raw + "'";
        return false;
    }
    out = static_cast<int>(val);
    return true;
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
    // 前置校验输出路径与可写性，避免耗尽十余秒基准计算后才在写盘时报错
    std::filesystem::path op = prepare_output_file_path(out_json_path, "--paper-bench");
    {
        std::ofstream probe(op, std::ios::binary | std::ios::trunc);
        if (!probe) {
            throw std::runtime_error("Failed to open paper benchmark output file: " + out_json_path);
        }
    }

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

    // 1b. 50 万点纯构网 (build_delaunay) 与自适应精确谓词统计对照
    {
        auto pts_500k = make_synth_grid(707, 707, 1.0, [](double x, double y) {
            return 40.0 + 0.015 * x - 0.011 * y;
        });
        std::vector<tin::XY> xy_500k;
        xy_500k.reserve(pts_500k.size());
        for (const auto& p : pts_500k) xy_500k.push_back({p.x, p.y});

        tin::reset_predicate_stats();
        auto tp0 = std::chrono::steady_clock::now();
        auto tris_500k = tin::build_delaunay(xy_500k);
        auto tp1 = std::chrono::steady_clock::now();
        double pure_ms = std::chrono::duration<double, std::milli>(tp1 - tp0).count();
        auto pstats = tin::get_predicate_stats();
        root["pure_triangulation_500k"] = {
            {"points", xy_500k.size()},
            {"triangles", tris_500k.size()},
            {"elapsed_ms", pure_ms},
            {"throughput_kpts_per_sec", pure_ms > 0.0 ? (static_cast<double>(xy_500k.size()) / pure_ms) : 0.0},
            {"orient2d_calls", pstats.orient2d_calls},
            {"orient2d_exact_fallbacks", pstats.orient2d_exact_fallbacks},
            {"incircle_calls", pstats.incircle_calls},
            {"incircle_exact_fallbacks", pstats.incircle_exact_fallbacks}
        };
    }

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

    // 6. W4-2 确定性多核加速对比基准 (1T vs 4T vs 8T: 两期叠合 / 凹边界多洞 / 批量棱柱体断面 / 空间相关雅可比)
    {
        nlohmann::json w42;
        auto run_threads_bench = [](const auto& fn) {
            nlohmann::json arr = nlohmann::json::array();
            double base_ms = 0.0;
            double ref_val = 0.0;
            for (unsigned nt : {1u, 4u, 8u}) {
                auto t0 = std::chrono::steady_clock::now();
                double val = fn(nt);
                double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
                if (nt == 1u) { base_ms = ms; ref_val = val; }
                arr.push_back({
                    {"threads", nt},
                    {"elapsed_ms", ms},
                    {"speedup", (ms > 0.0) ? (base_ms / ms) : 1.0},
                    {"value", val},
                    {"max_diff", std::abs(val - ref_val)}
                });
            }
            return arr;
        };

        auto cmp_p1 = make_synth_grid(80, 80, 2.0, [](double x, double y) {
            return 30.0 + 0.015 * x - 0.01 * y + 0.8 * std::sin(0.04 * x);
        });
        auto cmp_p2 = make_synth_grid(80, 80, 2.0, [](double x, double y) {
            return 29.5 + 0.015 * (x + 0.6) - 0.01 * (y + 0.4) + 0.8 * std::sin(0.04 * (x + 0.6));
        });
        for (auto& pt : cmp_p2) { pt.x += 0.6; pt.y += 0.4; }
        w42["compare_overlay_6400"] = run_threads_bench([&](unsigned nt) {
            tin::TINEarthworkCalculator c(0.0);
            c.set_num_threads(nt);
            c.add_points(cmp_p1);
            c.set_compare_points(cmp_p2);
            return c.run_full_calculation().total_cut;
        });

        auto sec_pts = make_synth_grid(200, 200, 2.0, [](double x, double y) {
            return 30.0 + 0.015 * x - 0.011 * y + 1.1 * std::sin(0.03 * x) * std::cos(0.025 * y);
        });
        tin::TINEarthworkCalculator sec_calc(30.5);
        sec_calc.add_points(sec_pts);
        sec_calc.set_boundary({{2.0, 2.0}, {396.0, 2.0}, {396.0, 200.0}, {210.0, 200.0}, {210.0, 396.0}, {2.0, 396.0}});
        sec_calc.set_holes({{{60.0, 60.0}, {120.0, 60.0}, {120.0, 120.0}, {60.0, 120.0}}}, true);
        sec_calc.build_tin();
        w42["sections_prismoidal_300"] = run_threads_bench([&](unsigned nt) {
            sec_calc.set_num_threads(nt);
            tin::SectionOptions opt;
            opt.spacing = 1.32;
            opt.samples_per_section = 320;
            opt.use_prismoidal = true;
            return tin::run_sections_ex(sec_calc, opt).total_cut;
        });

        auto jac_pts = make_synth_grid(50, 50, 4.0, [](double x, double y) {
            return 30.0 + 0.02 * x - 0.015 * y + std::sin(0.03 * x);
        });
        tin::TINEarthworkCalculator jac_calc(30.5);
        jac_calc.add_points(jac_pts);
        jac_calc.build_tin();
        w42["jacobian_corr_2500"] = run_threads_bench([&](unsigned nt) {
            jac_calc.set_num_threads(nt);
            tin::JacobianUncertaintyOptions jo;
            jo.measure_sigma_m = 0.02;
            jo.corr_length_m = 20.0;
            return tin::analyze_jacobian_uncertainty(jac_calc, jo).net_ci95_m3;
        });

        root["w42_parallel_benchmarks"] = std::move(w42);
    }

    std::ofstream ofs(op, std::ios::binary | std::ios::trunc);
    if (!ofs) {
        throw std::runtime_error("Failed to open paper benchmark output file: " + out_json_path);
    }
    ofs << safe_json_dump(root) << "\n";
    ofs.flush();
    if (!ofs) {
        throw std::runtime_error("Failed to write paper benchmark output file: " + out_json_path);
    }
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
    double sigma_z = 0.03;
    double corr_len = 0.0;
    unsigned num_threads = 0u;
    double section_spacing = 0.0;
    double section_azimuth = 0.0;
    double section_start_m = 0.0;
    bool section_anchor_grid = false;
    bool section_prismoidal = false;
    bool run_contours = false;

    auto fail_arg = [](const std::string& msg) -> int {
        std::cerr << "Error: " << msg << "\n";
        print_usage(std::cerr);
        return 2;
    };

    for (int i = 1; i < argc; ++i) {
        if (argv[i] == nullptr) {
            return fail_arg("null argument encountered");
        }
        std::string a = argv[i];
        const char* val_str = nullptr;
        std::string err;
        if (a == "--help" || a == "-h") {
            print_usage(std::cout);
            return 0;
        } else if (a == "--version" || a == "-v") {
            std::cout << "TIN Earthwork CLI v" << tin::TIN_CASS_VERSION_STR
                      << " (" << tin::TIN_CASS_EDITION_STR << ")\n";
            return 0;
        } else if (a == "--input") {
            if (!require_path_value(argc, argv, i, a, input_path, err)) return fail_arg(err);
        } else if (a == "--out-dir") {
            if (!require_path_value(argc, argv, i, a, out_dir, err)) return fail_arg(err);
        } else if (a == "--paper-bench") {
            if (!require_path_value(argc, argv, i, a, paper_bench_out, err)) return fail_arg(err);
        } else if (a == "--design-z") {
            double v = 0.0;
            if (!require_value(argc, argv, i, a, val_str, err) ||
                !parse_strict_double(a, val_str, v, err)) {
                return fail_arg(err);
            }
            design_z = v;
        } else if (a == "--balance") {
            solve_bal = true;
        } else if (a == "--sigma-z") {
            double v = 0.0;
            if (!require_value(argc, argv, i, a, val_str, err) ||
                !parse_strict_double(a, val_str, v, err)) {
                return fail_arg(err);
            }
            if (v < 0.0) {
                return fail_arg("--sigma-z must be >= 0 (got '" + std::string(val_str) + "')");
            }
            sigma_z = v;
        } else if (a == "--corr-len") {
            double v = 0.0;
            if (!require_value(argc, argv, i, a, val_str, err) ||
                !parse_strict_double(a, val_str, v, err)) {
                return fail_arg(err);
            }
            if (v < 0.0) {
                return fail_arg("--corr-len must be >= 0 (got '" + std::string(val_str) + "')");
            }
            corr_len = v;
        } else if (a == "--threads") {
            int t = 0;
            if (!require_value(argc, argv, i, a, val_str, err) ||
                !parse_strict_int(a, val_str, t, err)) {
                return fail_arg(err);
            }
            if (t < 0 || t > 16) {
                return fail_arg("--threads must be in 0..16 (got '" + std::string(val_str) + "')");
            }
            num_threads = static_cast<unsigned>(t);
        } else if (a == "--sections") {
            double v = 0.0;
            if (!require_value(argc, argv, i, a, val_str, err) ||
                !parse_strict_double(a, val_str, v, err)) {
                return fail_arg(err);
            }
            if (v <= 0.0) {
                return fail_arg("--sections spacing must be > 0 (got '" + std::string(val_str) + "')");
            }
            section_spacing = v;
        } else if (a == "--azimuth") {
            double v = 0.0;
            if (!require_value(argc, argv, i, a, val_str, err) ||
                !parse_strict_double(a, val_str, v, err)) {
                return fail_arg(err);
            }
            section_azimuth = v;
        } else if (a == "--start-station") {
            double v = 0.0;
            if (!require_value(argc, argv, i, a, val_str, err) ||
                !parse_strict_double(a, val_str, v, err)) {
                return fail_arg(err);
            }
            section_start_m = v;
        } else if (a == "--anchor-grid") {
            section_anchor_grid = true;
        } else if (a == "--prismoidal") {
            section_prismoidal = true;
        } else if (a == "--contours") {
            run_contours = true;
        } else if (a == "--ai-opt") {
            run_ai_opt = true;
        } else if (a == "--pareto") {
            run_pareto = true;
        } else if (a == "--multi-bench") {
            int k = 0;
            if (!require_value(argc, argv, i, a, val_str, err) ||
                !parse_strict_int(a, val_str, k, err)) {
                return fail_arg(err);
            }
            if (k < 2 || k > 4) {
                return fail_arg("--multi-bench K must be between 2 and 4 (got '" + std::string(val_str) + "')");
            }
            multi_k = k;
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
        } else if (a == "--stage-file") {
            if (!require_path_value(argc, argv, i, a, stage_file, err)) return fail_arg(err);
            run_progress = true;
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
        } else {
            return fail_arg("unknown argument '" + a + "'");
        }
    }

    if (!paper_bench_out.empty()) {
        try {
            return run_paper_benchmarks(paper_bench_out);
        } catch (const std::exception& e) {
            std::cerr << "Paper Benchmark Error: " << e.what() << "\n";
            return 1;
        } catch (...) {
            std::cerr << "Paper Benchmark Error: unknown exception\n";
            return 1;
        }
    }

    if (input_path.empty()) {
        return fail_arg("--input is required");
    }

    try {
        validate_input_file_path(input_path, "--input");

        tin::ImportPointsResult imp;
        tin::ProjectData proj;
        bool loaded_project_file = false;
        std::string ext = lower_ext(input_path);
        if (ext == ".json") {
            proj = tin::load_project_json(input_path);
            imp.points = proj.points;
            imp.detected_format = "TIN Project JSON (.tinproj.json)";
            loaded_project_file = true;
        } else if (ext == ".xml") {
            auto xml = tin::import_landxml_12(input_path);
            imp.points = std::move(xml.points);
            imp.detected_format = "LandXML 1.2 Surface (.xml)";
            proj.project_name = path_to_utf8(path_from_utf8(input_path).stem());
            proj.points = imp.points;
        } else if (ext == ".asc") {
            imp = tin::import_dem_asc(input_path, 1);
            proj.project_name = path_to_utf8(path_from_utf8(input_path).stem());
            proj.points = imp.points;
        } else {
            imp = tin::import_points_file(input_path);
            proj.project_name = path_to_utf8(path_from_utf8(input_path).stem());
            proj.points = imp.points;
        }

        if (proj.points.size() < 3) {
            throw std::runtime_error("Input file contains fewer than 3 valid survey points: " + input_path);
        }

        bool any_per_point_design = false;
        for (const auto& pt : proj.points) {
            if (pt.has_design_z) { any_per_point_design = true; break; }
        }

        double init_design_z = design_z.value_or(proj.settings.design_elevation);
        if (!std::isfinite(init_design_z)) {
            throw std::runtime_error("Invalid non-finite design elevation in project settings");
        }

        tin::TINEarthworkCalculator calc(init_design_z);
        calc.set_num_threads(num_threads);
        calc.add_points(proj.points);
        if (!proj.boundary.empty()) calc.set_boundary(proj.boundary);
        if (!proj.holes.empty()) calc.set_holes(proj.holes, true);
        if (!proj.breaklines.empty()) calc.set_breaklines(proj.breaklines);
        if (std::isfinite(proj.settings.max_edge_length) && proj.settings.max_edge_length > 0.0) {
            calc.set_max_edge_length(proj.settings.max_edge_length);
        }
        calc.set_soil_factors(proj.settings.soil_factors);
        if (loaded_project_file && proj.settings.design_mode == tin::DesignMode::Compare && !proj.compare_points.empty()) {
            calc.set_compare_points(proj.compare_points);
        } else if (loaded_project_file && proj.settings.design_mode == tin::DesignMode::Plane && !design_z.has_value() && !solve_bal) {
            calc.set_design_plane(proj.settings.design_plane, proj.settings.use_partition ? proj.settings.partition : std::map<std::string, double>{});
        }

        tin::reset_predicate_stats();
        calc.build_tin();
        auto pstats = tin::get_predicate_stats();

        double used_z = init_design_z;
        if (solve_bal || (!design_z.has_value() && !loaded_project_file && !any_per_point_design)) {
            auto bal = tin::solve_balance_elevation(calc, proj.settings.soil_factors);
            used_z = bal.elevation;
            proj.settings.design_elevation = used_z;
            calc.set_design_elevation(used_z);
        } else if (design_z.has_value()) {
            proj.settings.design_elevation = used_z;
            calc.set_design_elevation(used_z);
        }

        auto res = calc.run_full_calculation();
        if (run_contours || !out_dir.empty()) {
            try {
                res.contours = tin::extract_elevation_contours(res, proj.settings.contour_interval, 5);
            } catch (...) {
            }
        }
        auto haul = tin::compute_haul_plan_routed(res, 4, 3);
        auto health = tin::detect_survey_anomalies(proj.points);
        tin::UncertaintyReport uncert;
        uncert.cut_raw = res.total_cut;
        uncert.fill_raw = res.total_fill;
        uncert.net_raw = res.net_volume;
        uncert.cut_corrected = res.total_cut;
        uncert.fill_corrected = res.total_fill;
        uncert.net_corrected = res.net_volume;
        uncert.measure_sigma = sigma_z;
        if (proj.points.size() >= 4) {
            uncert = tin::analyze_uncertainty_and_recommend(calc, sigma_z, 6, 6);
        }
        tin::JacobianUncertaintyOptions jopts;
        jopts.measure_sigma_m = sigma_z;
        jopts.corr_length_m = corr_len;
        jopts.auto_detect_idw_boundary = true;
        jopts.top_k_sensitive = 5;
        auto jac = tin::analyze_jacobian_uncertainty(calc, jopts);
        // 将带 --corr-len 与 --sigma-z 的解析雅可比结果同步回填到导出报表结构体
        uncert.jacobian_net_sigma_m3 = jac.net_sigma_m3;
        uncert.jacobian_net_ci95_m3 = jac.net_ci95_m3;
        uncert.jacobian_cut_ci95_m3 = jac.cut_ci95_m3;
        uncert.jacobian_fill_ci95_m3 = jac.fill_ci95_m3;
        uncert.jacobian_alpha_norm_m2 = jac.coupled_net_norm_m2;
        uncert.jacobian_idw_amplification = jac.idw_amplification;
        uncert.jacobian_idw_boundary_points = jac.idw_boundary_points;
        uncert.jacobian_corr_length_m = jac.corr_length_m;
        uncert.top_sensitive_points = jac.top_sensitive;
        uncert.analytical_false_fill_m3 = jac.analytical_false_fill_m3;
        uncert.analytical_expected_fill_m3 = jac.analytical_expected_fill_m3;
        uncert.thin_layer_mean_depth_m = jac.thin_layer_mean_depth_m;
        uncert.thin_layer_local_sigma_ratio = jac.thin_layer_local_sigma_ratio;
        uncert.thin_layer_eta = jac.thin_layer_eta;
        uncert.thin_layer_safe = jac.thin_layer_safe;
        tin::SignificanceReport sig;
        if (proj.points.size() >= 4) {
            sig = tin::analyze_change_significance(calc, sigma_z);
        }
        auto drain = tin::analyze_drainage_and_ponding(res, 0.3, false);

        std::optional<tin::SectionMethodResult> sections_res;
        if (section_spacing > 0.0) {
            tin::SectionOptions sopts;
            sopts.spacing = section_spacing;
            sopts.azimuth_deg = section_azimuth;
            sopts.samples_per_section = 180;
            sopts.start_station_m = section_start_m;
            sopts.anchor_to_spacing_grid = section_anchor_grid;
            sopts.use_prismoidal = section_prismoidal;
            sections_res = tin::run_sections_ex(calc, sopts);
            res.sections = *sections_res;
        }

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
            double ym = y0 + 0.5 * (y1 - y0);
            double dx = x1 - x0;
            if (dx > 1e-6) {
                double margin = std::min(2.0, 0.1 * dx);
                cor = tin::compute_corridor_earthwork(calc, {{x0 + margin, ym}, {x1 - margin, ym}});
            }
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
            double span_x = x1 - x0;
            double span_y = y1 - y0;
            if (span_x > 1e-6 && span_y > 1e-6) {
                double cx = x0 + 0.5 * span_x, cy = y0 + 0.5 * span_y;
                double hx = std::max(5.0, 0.18 * span_x), hy = std::max(5.0, 0.18 * span_y);
                pad = tin::compute_building_pad_grading(
                    calc, {{cx - hx, cy - hy}, {cx + hx, cy - hy}, {cx + hx, cy + hy}, {cx - hx, cy + hy}});
            }
        }

        std::optional<tin::StakeoutTableResult> stakeout;
        if (run_stakeout) stakeout = tin::generate_stakeout_table(res, proj.boundary, 20.0);

        std::optional<tin::PipeTrenchResult> trench;
        if (run_trench) trench = tin::compute_pipe_trench(calc);

        std::optional<tin::ProgressAuditResult> progress;
        if (run_progress && !proj.points.empty()) {
            std::vector<tin::SurveyPoint> spts;
            if (!stage_file.empty()) {
                spts = load_points_any(stage_file, "--stage-file");
                if (spts.size() < 3) {
                    throw std::runtime_error("Stage file has fewer than 3 valid survey points: " + stage_file);
                }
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
            const double ox0 = proj.points[0].x;
            const double oy0 = proj.points[0].y;
            double dx_sum = 0.0, dy_sum = 0.0;
            for (const auto& pt : proj.points) {
                dx_sum += (pt.x - ox0);
                dy_sum += (pt.y - oy0);
            }
            const double npts_d = static_cast<double>(proj.points.size());
            viewshed = tin::compute_viewshed_analysis(
                calc, {ox0 + dx_sum / npts_d, oy0 + dy_sum / npts_d});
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
            std::filesystem::path od = prepare_output_dir(out_dir);
            auto j = [&](const char* name) { return path_to_utf8(od / name); };
            tin::export_summary_csv(res, j("summary.csv"));
            tin::export_detail_csv(res, j("detail.csv"));
            tin::export_report_txt(res, static_cast<int>(proj.points.size()), proj.project_name, j("report.txt"));
            tin::export_dxf_r12(res, j("site_tin.dxf"));
            tin::export_boq_csv(proj, res, &haul, tin::HaulCostParams{}, nullptr, nullptr, &fleet, j("boq.csv"));
            if (sections_res && !sections_res->stations.empty()) {
                tin::export_sections_csv(*sections_res, j("sections.csv"));
                tin::export_sections_svg(proj, *sections_res, j("sections.svg"), &res);
            }
            tin::export_ai_report_html(
                proj, &res,
                grade_opt ? &(*grade_opt) : nullptr,
                &health, &uncert, &sig, &drain, &diag, j("ai_report.html"),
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
                j("site.geojson"));
            tin::export_landxml_12(proj, res, j("terrain.xml"));
            tin::export_obj_mesh(res, j("terrain.obj"), 1.0);
            tin::export_stl_binary(res, j("terrain.stl"), 1.0, 1.0);
            tin::export_glb_mesh(res, j("terrain.glb"), 1.0, true);
            tin::export_dem_asc(res, j("terrain.asc"), 0.0, false);
            if (stakeout) tin::export_stakeout_csv(*stakeout, j("stakeout.csv"));
            if (trench) tin::export_trench_csv(*trench, j("trench.csv"));
            if (phasing) tin::export_phasing_csv(*phasing, j("phasing.csv"));
            tin::export_ai_overlays_dxf(&res, &health, &uncert, &haul, nullptr, j("ai_overlays.dxf"));
            if (run_svg) {
                tin::export_publication_svg(
                    proj, res, j("site_plan.svg"),
                    &haul,
                    mb ? &(*mb) : nullptr,
                    flood ? &(*flood) : nullptr);
            }
            if (pareto) tin::export_pareto_csv(*pareto, j("pareto.csv"));
            if (cor) tin::export_corridor_csv(*cor, j("corridor.csv"));
        }

        if (json_mode) {
            nlohmann::json js;
            js["project"] = proj.project_name;
            js["version"] = tin::TIN_CASS_VERSION_STR;
            js["company"] = tin::TIN_CASS_COMPANY_STR;
            js["threads"] = num_threads;
            js["svg_exported"] = (run_svg && !out_dir.empty());
            js["dxf_exported"] = !out_dir.empty();
            js["sections_svg_exported"] = (sections_res.has_value() && !sections_res->stations.empty() && !out_dir.empty());
            js["format"] = imp.detected_format;
            js["points"] = proj.points.size();
            js["design_elevation"] = used_z;
            js["total_cut"] = res.total_cut;
            js["total_fill"] = res.total_fill;
            js["net_volume"] = res.net_volume;
            js["computed_area"] = res.computed_area;
            js["triangle_count"] = res.triangle_count;
            js["mixed_triangle_count"] = res.mixed_triangle_count;
            js["haul_cost"] = haul.estimated_cost;
            js["health_score"] = health.health_score;
            js["elapsed_ms"] = res.elapsed_ms;
            js["predicate_stats"] = {
                {"orient2d_calls", pstats.orient2d_calls},
                {"orient2d_exact_fallbacks", pstats.orient2d_exact_fallbacks},
                {"incircle_calls", pstats.incircle_calls},
                {"incircle_exact_fallbacks", pstats.incircle_exact_fallbacks}
            };
            nlohmann::json top_sens = nlohmann::json::array();
            for (const auto& s : jac.top_sensitive) {
                top_sens.push_back({
                    {"id", s.point_id},
                    {"index", s.point_index},
                    {"d_net_dz", s.d_net_dz},
                    {"d_cut_dz", s.d_cut_dz},
                    {"d_fill_dz", s.d_fill_dz},
                    {"variance_share_pct", s.variance_share_pct}
                });
            }
            auto finite_or_zero = [](double v) noexcept -> double {
                return std::isfinite(v) ? v : 0.0;
            };
            js["jacobian_uncertainty"] = {
                {"measure_sigma_m", finite_or_zero(jac.measure_sigma_m)},
                {"corr_length_m", finite_or_zero(jac.corr_length_m)},
                {"measured_points", jac.measured_points},
                {"idw_boundary_points", jac.idw_boundary_points},
                {"raw_net_norm_m2", finite_or_zero(jac.raw_net_norm_m2)},
                {"coupled_net_norm_m2", finite_or_zero(jac.coupled_net_norm_m2)},
                {"idw_amplification", finite_or_zero(jac.idw_amplification)},
                {"net_sigma_iid_m3", finite_or_zero(jac.net_sigma_iid_m3)},
                {"net_sigma_m3", finite_or_zero(jac.net_sigma_m3)},
                {"net_ci95_iid_m3", finite_or_zero(jac.net_ci95_iid_m3)},
                {"net_ci95_m3", finite_or_zero(jac.net_ci95_m3)},
                {"cut_ci95_m3", finite_or_zero(jac.cut_ci95_m3)},
                {"fill_ci95_m3", finite_or_zero(jac.fill_ci95_m3)},
                {"analytical_false_fill_m3", finite_or_zero(jac.analytical_false_fill_m3)},
                {"analytical_expected_fill_m3", finite_or_zero(jac.analytical_expected_fill_m3)},
                {"thin_layer_mean_depth_m", finite_or_zero(jac.thin_layer_mean_depth_m)},
                {"thin_layer_local_sigma_ratio", finite_or_zero(jac.thin_layer_local_sigma_ratio)},
                {"thin_layer_eta", finite_or_zero(jac.thin_layer_eta)},
                {"thin_layer_safe", jac.thin_layer_safe},
                {"top_sensitive", top_sens}
            };
            if (sections_res) {
                js["sections"] = {
                    {"count", sections_res->stations.size()},
                    {"spacing", sections_res->spacing},
                    {"azimuth_deg", sections_res->azimuth_deg},
                    {"used_prismoidal", sections_res->used_prismoidal},
                    {"total_cut", sections_res->total_cut},
                    {"total_fill", sections_res->total_fill},
                    {"net_volume", sections_res->net_volume()}
                };
            }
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
            std::cout << safe_json_dump(js) << "\n";
        } else {
            std::cout << "[" << proj.project_name << "] pts=" << proj.points.size()
                      << " H=" << used_z << "m cut=" << res.total_cut
                      << "m3 fill=" << res.total_fill << "m3 haul_cost=¥" << haul.estimated_cost << "\n";
        }
        std::cout.flush();
        if (!std::cout) {
            std::cerr << "CLI Error: failed to write output to stdout\n";
            return 1;
        }
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "CLI Error: " << e.what() << "\n";
        return 1;
    } catch (...) {
        std::cerr << "CLI Error: unknown exception\n";
        return 1;
    }
}
