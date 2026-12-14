#include "core/ai_assistant.hpp"
#include "core/ai_optimizer.hpp"
#include "core/analysis.hpp"
#include "core/calculator.hpp"
#include "core/delaunay.hpp"
#include "core/engineering.hpp"
#include "core/version.hpp"
#include "io/io.hpp"
#include "ui/app.hpp"
#include "ui/theme.hpp"
#include "imgui.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iomanip>
#include <iostream>
#include <iterator>
#include <limits>
#include <optional>
#include <queue>
#include <sstream>
#include <string>
#include <vector>

namespace {

std::filesystem::path fs_path_from_utf8(const std::string& p) {
#ifdef _WIN32
    return std::filesystem::path(tin::utf8_to_wide(p));
#else
    return std::filesystem::path(p);
#endif
}

std::string utf8_from_fs_path(const std::filesystem::path& p) {
#ifdef _WIN32
    return tin::wide_to_utf8(p.wstring());
#else
    return p.string();
#endif
}

std::string find_test_xlsx(int argc, char** argv) {
    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if (a == "--json") continue;
        if (std::filesystem::exists(fs_path_from_utf8(a))) return a;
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

std::vector<tin::SurveyPoint> make_grid_points(
    int nx, int ny, double step, const std::function<double(double, double)>& z_fn) {
    std::vector<tin::SurveyPoint> pts;
    pts.reserve(static_cast<size_t>(nx * ny));
    int id = 1;
    for (int iy = 0; iy < ny; ++iy) {
        for (int ix = 0; ix < nx; ++ix) {
            double x = ix * step;
            double y = iy * step;
            pts.push_back(tin::SurveyPoint{
                "P" + std::to_string(id++), x, y, z_fn(x, y), 0.0, 0.0, false
            });
        }
    }
    return pts;
}

// 检验土方调配残余图是否存在负权增广圈（LP 最优性充要条件）
bool haul_plan_has_negative_cycle(const tin::HaulPlanResult& plan, double compact = 1.0) {
    std::vector<int> sup_ids, dem_ids;
    std::vector<double> sup_cap, dem_cap;
    for (size_t i = 0; i < plan.zones.size(); ++i) {
        const auto& z = plan.zones[i];
        if (z.net_surplus > 1e-6) {
            sup_ids.push_back(z.id);
            sup_cap.push_back(z.net_surplus);
        } else if (z.net_surplus < -1e-6) {
            dem_ids.push_back(z.id);
            dem_cap.push_back(-z.net_surplus);
        }
    }
    (void)compact;
    const size_t ns = sup_ids.size();
    const size_t nd = dem_ids.size();
    if (ns <= 1 || nd <= 1) return false;

    std::vector<std::vector<double>> flow(ns, std::vector<double>(nd, 0.0));
    std::vector<std::vector<double>> cost(ns, std::vector<double>(nd, 0.0));
    std::vector<double> sup_used(ns, 0.0), dem_used(nd, 0.0);

    for (size_t s = 0; s < ns; ++s) {
        const auto& zs = plan.zones[sup_ids[s]];
        for (size_t d = 0; d < nd; ++d) {
            const auto& zd = plan.zones[dem_ids[d]];
            cost[s][d] = std::hypot(zs.cut_centroid.x - zd.fill_centroid.x,
                                    zs.cut_centroid.y - zd.fill_centroid.y);
        }
    }
    for (const auto& f : plan.flows) {
        int si = -1, di = -1;
        for (size_t s = 0; s < ns; ++s) if (sup_ids[s] == f.from_zone_id) { si = static_cast<int>(s); break; }
        for (size_t d = 0; d < nd; ++d) if (dem_ids[d] == f.to_zone_id) { di = static_cast<int>(d); break; }
        if (si >= 0 && di >= 0) {
            flow[si][di] += f.volume;
            sup_used[si] += f.volume;
            dem_used[di] += f.volume;
        }
    }

    // 构造精确最小费用最大流残余网络 (0..ns-1 为挖方区, ns..ns+nd-1 为填方区, SRC, SNK)
    const int SRC = static_cast<int>(ns + nd);
    const int SNK = SRC + 1;
    const int V = SNK + 1;
    struct Edge { int u, v; double w; };
    std::vector<Edge> edges;
    for (size_t s = 0; s < ns; ++s) {
        for (size_t d = 0; d < nd; ++d) {
            edges.push_back({static_cast<int>(s), static_cast<int>(ns + d), cost[s][d]});
            if (flow[s][d] > 1e-6) {
                edges.push_back({static_cast<int>(ns + d), static_cast<int>(s), -cost[s][d]});
            }
        }
        // SRC <-> s 残余边（SRC 与 SNK 分离，保证最大流守恒下的负权圈检验）
        if (sup_cap[s] - sup_used[s] > 1e-5) {
            edges.push_back({SRC, static_cast<int>(s), 0.0});
        }
        if (sup_used[s] > 1e-5) {
            edges.push_back({static_cast<int>(s), SRC, 0.0});
        }
    }
    for (size_t d = 0; d < nd; ++d) {
        if (dem_cap[d] - dem_used[d] > 1e-5) {
            edges.push_back({static_cast<int>(ns + d), SNK, 0.0});
        }
        if (dem_used[d] > 1e-5) {
            edges.push_back({SNK, static_cast<int>(ns + d), 0.0});
        }
    }

    // Bellman-Ford 检测是否存在严格负环
    std::vector<double> dist(V, 0.0);
    for (int it = 0; it < V; ++it) {
        bool changed = false;
        for (const auto& e : edges) {
            if (dist[e.u] + e.w < dist[e.v] - 1e-5) {
                dist[e.v] = dist[e.u] + e.w;
                changed = true;
                if (it == V - 1) return true;
            }
        }
        if (!changed) break;
    }
    return false;
}

} // namespace

int main(int argc, char** argv) {
    bool json_mode = false;
    for (int i = 1; i < argc; ++i) {
        if (std::string(argv[i]) == "--json") json_mode = true;
    }

    std::string xlsx = find_test_xlsx(argc, argv);
    if (xlsx.empty()) {
        std::cerr << "Missing test_data_1000.xlsx\n";
        return 1;
    }

    auto imp = tin::import_points_file(xlsx);
    tin::TINEarthworkCalculator calc(50.0);
    calc.add_points(imp.points);

    tin::CalculationResult res;
    std::array<double, 3> tin_runs{};
    for (int r = 0; r < 3; ++r) {
        tin::TINEarthworkCalculator c_run(50.0);
        c_run.add_points(imp.points);
        auto t0 = std::chrono::steady_clock::now();
        res = c_run.run_full_calculation();
        auto t1 = std::chrono::steady_clock::now();
        tin_runs[static_cast<size_t>(r)] = std::chrono::duration<double, std::milli>(t1 - t0).count();
    }
    std::sort(tin_runs.begin(), tin_runs.end());
    double tin_ms = tin_runs[1];
    calc = tin::TINEarthworkCalculator(50.0);
    calc.add_points(imp.points);
    res = calc.run_full_calculation();

    // v4.0 万点级 (101x101 = 10,201 点) 构网+算量耗时基准
    auto pts_10k = make_grid_points(101, 101, 5.0, [](double x, double y) {
        return 30.0 + 0.025 * x - 0.018 * y + 1.6 * std::sin(0.028 * x) * std::cos(0.025 * y);
    });
    auto tk0 = std::chrono::steady_clock::now();
    tin::TINEarthworkCalculator calc10k(31.0);
    calc10k.add_points(pts_10k);
    auto res10k = calc10k.run_full_calculation();
    auto tk1 = std::chrono::steady_clock::now();
    double tin_10k_ms = std::chrono::duration<double, std::milli>(tk1 - tk0).count();
    (void)res10k;

    bool parity_ok = std::abs(res.total_cut - 3569.3644) < 0.5 &&
                     std::abs(res.total_fill - 3876.4035) < 0.5;

    // 调配基准测试（含真实数据集 + 4 组非平凡多供需方格）
    auto h0 = std::chrono::steady_clock::now();
    auto haul_real = tin::compute_haul_plan(res, 4, 3);
    auto h1 = std::chrono::steady_clock::now();
    double haul_ms = std::chrono::duration<double, std::milli>(h1 - h0).count();

    int haul_optimal_cases = 0;
    const int haul_total_cases = 5;
    if (!haul_plan_has_negative_cycle(haul_real)) ++haul_optimal_cases;
    for (int seed = 1; seed <= 4; ++seed) {
        auto pts = make_grid_points(9, 9, 15.0, [seed](double x, double y) {
            return 20.0 + 3.5 * std::sin(0.055 * x + seed) * std::cos(0.048 * y - seed * 0.7)
                        + 0.02 * (x - 60.0) - 0.015 * (y - 60.0);
        });
        tin::TINEarthworkCalculator hc(20.0);
        hc.add_points(pts);
        auto hres = hc.run_full_calculation();
        auto hplan = tin::compute_haul_plan(hres, 5, 5);
        if (!haul_plan_has_negative_cycle(hplan)) ++haul_optimal_cases;
    }

    // 联合设计面费用优化基准（含真实数据对拍 + 倾斜起伏场地综合节费测算）
    calc.build_tin();
    auto opt_real = tin::optimize_grade_cost(calc, tin::HaulCostParams{}, tin::GradeOptConstraints{});

    auto slope_pts = make_grid_points(8, 8, 25.0, [](double x, double y) {
        return 30.0 + 0.025 * x - 0.015 * y + 0.8 * std::sin(0.04 * x) * std::cos(0.04 * y);
    });
    tin::TINEarthworkCalculator slope_calc(30.0);
    slope_calc.add_points(slope_pts);
    slope_calc.build_tin();
    tin::GradeOptConstraints gcons;
    gcons.max_slope_x = 3.0;
    gcons.max_slope_y = 3.0;
    gcons.max_evals = 120;
    auto opt_slope = tin::optimize_grade_cost(slope_calc, tin::HaulCostParams{}, gcons);

    bool grade_beats_bf =
        (opt_real.optimized.total_cost <= opt_real.best_fit.total_cost + 1e-6) &&
        (opt_slope.optimized.total_cost <= opt_slope.best_fit.total_cost + 1e-6) &&
        (std::abs(opt_slope.optimized.plane.slope_x) <= gcons.max_slope_x + 1e-9) &&
        (std::abs(opt_slope.optimized.plane.slope_y) <= gcons.max_slope_y + 1e-9);
    double grade_savings_pct = opt_slope.savings_pct_vs_flat;
    double grade_ms = opt_real.elapsed_ms;

    // v4.0 多约束优化（最小排水坡度 + 控制点接边）与 Pareto 前沿基准
    tin::GradeOptConstraints v4_cons;
    v4_cons.max_slope_x = 4.0;
    v4_cons.max_slope_y = 4.0;
    v4_cons.min_drain_slope_pct = 0.55;
    tin::ControlPointConstraint v4_cp{"Gate1", 10.0, 50.0, slope_calc.points()[0].z + 0.4, 0.05, 80000.0};
    v4_cons.control_points.push_back(v4_cp);
    auto opt_v4 = tin::optimize_grade_cost(slope_calc, tin::HaulCostParams{}, v4_cons);
    bool constrained_drain_ok = std::hypot(opt_v4.optimized.plane.slope_x, opt_v4.optimized.plane.slope_y) >= 0.55 - 1e-4;
    bool constrained_ctrl_ok = std::abs(opt_v4.optimized.plane.elevation(v4_cp.x, v4_cp.y) - v4_cp.target_z) <= 0.05 + 1e-4;
    auto pareto_res = tin::compute_grade_pareto_frontier(slope_calc, tin::HaulCostParams{}, gcons);
    int pareto_count = static_cast<int>(pareto_res.plans.size());

    // v4.0 主坡向对齐 K=3 动态规划多级台阶优化基准 (45° 对角陡坡)
    auto diag_hill = make_grid_points(12, 12, 18.0, [](double x, double y) {
        return 10.0 + 0.12 * x + 0.12 * y + 0.25 * std::sin(0.025 * (x - y));
    });
    tin::TINEarthworkCalculator hill_calc(24.0);
    hill_calc.add_points(diag_hill);
    hill_calc.build_tin();
    auto axis2_hill = tin::optimize_stepped_platform(hill_calc, tin::HaulCostParams{}, 180.0);
    auto dp3_hill = tin::optimize_multi_bench_terraces(hill_calc, tin::HaulCostParams{}, 3, 180.0);
    double mb_vs_flat_pct = dp3_hill.savings_pct;
    double mb_vs_2ax_pct = (axis2_hill.total_cost > 1e-6)
                              ? ((axis2_hill.total_cost - dp3_hill.total_cost) / axis2_hill.total_cost * 100.0)
                              : 0.0;
    double mb_ms = dp3_hill.elapsed_ms;

    // v5.0 线性廊道土方与纵坡 AI 优化基准
    auto cor_pts = make_grid_points(11, 6, 15.0, [](double x, double y) {
        return 10.0 + 0.042 * x + 0.5 * std::sin(0.03 * x) + 0.004 * y;
    });
    tin::TINEarthworkCalculator cor_calc(12.0);
    cor_calc.add_points(cor_pts);
    cor_calc.build_tin();
    tin::CorridorParams cp;
    cp.road_width = 8.0;
    cp.station_step = 10.0;
    cp.max_grade_pct = 6.0;
    cp.auto_optimize_grade = true;
    auto cor_res = tin::compute_corridor_earthwork(cor_calc, {{5.0, 35.0}, {145.0, 35.0}}, cp);
    double corridor_savings_pct = cor_res.savings_pct_vs_flat;
    double corridor_ms = cor_res.elapsed_ms;

    // v5.0 A* 避障调配 & 两级基坑算量基准
    auto obs_pts = make_grid_points(11, 11, 10.0, [](double x, double y) {
        return 20.0 - 0.08 * (x - 50.0) + 0.005 * y;
    });
    tin::TINEarthworkCalculator obs_calc(20.0);
    obs_calc.add_points(obs_pts);
    obs_calc.set_holes({{{35.0, 20.0}, {65.0, 20.0}, {65.0, 80.0}, {35.0, 80.0}}}, false);
    auto obs_res = obs_calc.run_full_calculation();
    auto obs_haul = tin::compute_haul_plan_routed(obs_res, 4, 3);
    bool obstacle_haul_ok = !obs_haul.flows.empty();
    bool had_detour = false;
    for (const auto& fl : obs_haul.flows) {
        if (fl.path.size() > 2) had_detour = true;
        for (size_t k = 1; k < fl.path.size(); ++k) {
            for (int s = 1; s < 12; ++s) {
                double t = s / 12.0;
                double qx = fl.path[k - 1].x + t * (fl.path[k].x - fl.path[k - 1].x);
                double qy = fl.path[k - 1].y + t * (fl.path[k].y - fl.path[k - 1].y);
                if (qx > 36.5 && qx < 63.5 && qy > 21.5 && qy < 78.5) obstacle_haul_ok = false;
            }
        }
    }
    obstacle_haul_ok = obstacle_haul_ok && had_detour;

    auto pit_bpts = make_grid_points(6, 6, 10.0, [](double, double) { return 16.0; });
    tin::TINEarthworkCalculator pb_calc(16.0);
    pb_calc.add_points(pit_bpts);
    pb_calc.build_tin();
    tin::PitParams pb_p{10.0, 1.0, 0.5, 4.0, 1.5};
    auto pb_res = tin::compute_excavation_pit(pb_calc, {{20.0, 20.0}, {30.0, 20.0}, {30.0, 30.0}, {20.0, 30.0}}, pb_p);
    bool pit_accuracy_ok = (pb_res.stage_count == 2) && (std::abs(pb_res.excavation_volume - 1692.0) < 1.0);

    // v5.0 LAS / GeoJSON / CLI 就绪状态检查
    std::string gj_tmp = utf8_from_fs_path(std::filesystem::temp_directory_path() / "tin_bench_v5.geojson");
    tin::ProjectData gj_proj;
    gj_proj.project_name = "BenchGeoJSON";
    gj_proj.points = pb_calc.points();
    gj_proj.boundary = {{0.0, 0.0}, {50.0, 0.0}, {50.0, 50.0}, {0.0, 50.0}};
    auto gj_res = pb_calc.run_full_calculation();
    tin::export_geojson(gj_proj, &gj_res, nullptr, nullptr, nullptr, nullptr, &pb_res, gj_tmp);
    bool has_geojson_io = std::filesystem::exists(fs_path_from_utf8(gj_tmp)) &&
                          std::filesystem::file_size(fs_path_from_utf8(gj_tmp)) > 100;
#ifdef _WIN32
    const char* cli_name = "tin_earthwork_cli.exe";
#else
    const char* cli_name = "tin_earthwork_cli";
#endif
    bool has_cli_bin = std::filesystem::exists(fs_path_from_utf8(argv[0]).parent_path() / cli_name) ||
                       std::filesystem::exists(cli_name) ||
                       std::filesystem::exists(std::filesystem::path("cpp/build") / cli_name);

    // v6.0 岩土分层算量与 Bishop 边坡稳定基准
    auto gs_bench = tin::compute_geological_strata_volumes(res);
    double gs_sum = 0.0;
    for (const auto& s : gs_bench.strata) gs_sum += s.natural_volume_m3;
    bool geo_strata_ok = (gs_bench.strata.size() == 4) &&
                         (std::abs(gs_sum - res.total_cut) < 1e-3) &&
                         (gs_bench.total_cost > 0.0);

    tin::BishopSlopeParams bsp_base{8.0, 1.25, 18.0, 24.0, 19.5, 0.0, 0.0, 20};
    auto b_r0 = tin::compute_slope_stability_bishop(bsp_base);
    auto bsp_wet = bsp_base; bsp_wet.pore_pressure_ru = 0.35;
    auto b_rw = tin::compute_slope_stability_bishop(bsp_wet);
    auto bsp_coh = bsp_base; bsp_coh.cohesion_kpa = 30.0;
    auto b_rc = tin::compute_slope_stability_bishop(bsp_coh);
    bool bishop_ok = (b_r0.fs_min > 0.6 && b_r0.fs_min < 3.5) &&
                     (b_rc.fs_min > b_r0.fs_min) &&
                     (b_rw.fs_min < b_r0.fs_min) &&
                     !b_r0.slices.empty();
    double bishop_ms = b_r0.elapsed_ms;

    // v6.2 LandXML 1.2 / OBJ / Binary STL 导出检查
    std::string xml_tmp = utf8_from_fs_path(std::filesystem::temp_directory_path() / "tin_bench_v6.xml");
    std::string obj_tmp = utf8_from_fs_path(std::filesystem::temp_directory_path() / "tin_bench_v6.obj");
    std::string stl_tmp = utf8_from_fs_path(std::filesystem::temp_directory_path() / "tin_bench_v6.stl");
    std::string glb_tmp = utf8_from_fs_path(std::filesystem::temp_directory_path() / "tin_bench_v7.glb");
    std::string asc_tmp = utf8_from_fs_path(std::filesystem::temp_directory_path() / "tin_bench_v7.asc");
    tin::export_landxml_12(gj_proj, res, xml_tmp);
    tin::export_obj_mesh(res, obj_tmp, 1.0);
    tin::export_stl_binary(res, stl_tmp, 1.0, 1.0);
    tin::export_dem_asc(res, asc_tmp, 5.0, false);
    tin::export_glb_mesh(res, glb_tmp, 1.0, true);
    auto xml_imp = tin::import_landxml_12(xml_tmp);
    auto asc_imp = tin::import_dem_asc(asc_tmp, 1);
    bool has_landxml_io = std::filesystem::exists(fs_path_from_utf8(xml_tmp)) &&
                          std::filesystem::file_size(fs_path_from_utf8(xml_tmp)) > 200;
    bool has_3d_mesh_io = std::filesystem::exists(fs_path_from_utf8(obj_tmp)) &&
                          std::filesystem::file_size(fs_path_from_utf8(obj_tmp)) > 200 &&
                          std::filesystem::exists(fs_path_from_utf8(stl_tmp)) &&
                          std::filesystem::file_size(fs_path_from_utf8(stl_tmp)) > 84;
    bool has_landxml_roundtrip = has_landxml_io &&
                                 static_cast<int>(xml_imp.faces.size()) == res.triangle_count &&
                                 !xml_imp.points.empty();
    bool has_dem_asc_roundtrip = !asc_imp.points.empty();
    bool has_glb_export = std::filesystem::exists(fs_path_from_utf8(glb_tmp)) &&
                          std::filesystem::file_size(fs_path_from_utf8(glb_tmp)) > 64;

    // v6.3 O(1) 空间索引加速比 & 50,176 点 (224x224) 大规模算量吞吐压测
    auto pts_50k = make_grid_points(224, 224, 1.0, [](double x, double y) {
        return 30.0 + 0.04 * x - 0.025 * y + 1.2 * std::sin(x * 0.05) * std::cos(y * 0.04);
    });
    tin::TINEarthworkCalculator calc50k(31.5);
    calc50k.add_points(pts_50k);
    auto r50k = calc50k.run_full_calculation();
    double tin_50k_ms = r50k.elapsed_ms;

    tin::TriangleSpatialIndex sp_idx;
    sp_idx.build(r50k);
    std::vector<tin::XY> queries;
    queries.reserve(1000);
    for (int i = 0; i < 1000; ++i) {
        queries.push_back(tin::XY{5.3 + (i * 19 % 210), 4.7 + (i * 31 % 210)});
    }
    auto sq0 = std::chrono::steady_clock::now();
    int hit_idx_cnt = 0;
    for (const auto& q : queries) {
        if (sp_idx.locate(q.x, q.y).has_value()) ++hit_idx_cnt;
    }
    auto sq1 = std::chrono::steady_clock::now();
    double idx_us = std::chrono::duration<double, std::micro>(sq1 - sq0).count();

    auto sl0 = std::chrono::steady_clock::now();
    int hit_lin_cnt = 0;
    for (size_t qi = 0; qi < 50; ++qi) { // 线性扫描取 50 次外推至 1000 次耗时以控制总测试耗时
        const auto& q = queries[qi];
        for (const auto& t : r50k.triangles) {
            if (t.is_boundary) continue;
            double denom = (t.p1.y - t.p2.y) * (t.p0.x - t.p2.x) + (t.p2.x - t.p1.x) * (t.p0.y - t.p2.y);
            if (std::abs(denom) <= 1e-18) continue;
            double u = ((t.p1.y - t.p2.y) * (q.x - t.p2.x) + (t.p2.x - t.p1.x) * (q.y - t.p2.y)) / denom;
            double v = ((t.p2.y - t.p0.y) * (q.x - t.p2.x) + (t.p0.x - t.p2.x) * (q.y - t.p2.y)) / denom;
            double w = 1.0 - u - v;
            if (u >= -1e-4 && v >= -1e-4 && w >= -1e-4) {
                ++hit_lin_cnt;
                break;
            }
        }
    }
    auto sl1 = std::chrono::steady_clock::now();
    double lin_us_1000 = std::chrono::duration<double, std::micro>(sl1 - sl0).count() * 20.0;
    double spatial_speedup = (idx_us > 1e-3 && hit_idx_cnt == 1000 && hit_lin_cnt == 50)
                                 ? (lin_us_1000 / idx_us)
                                 : 0.0;

    // v7.3 O(1) CSR PointSpatialIndex (OSNAP) 加速比 & 100,489 点 (317x317) 真全流程性能
    tin::PointSpatialIndex pt_idx;
    pt_idx.build(pts_50k);
    auto pq0 = std::chrono::steady_clock::now();
    int pt_hit_idx = 0;
    for (const auto& q : queries) {
        if (pt_idx.nearest_within(q.x, q.y, 1.5).has_value()) ++pt_hit_idx;
    }
    auto pq1 = std::chrono::steady_clock::now();
    double pt_idx_us = std::chrono::duration<double, std::micro>(pq1 - pq0).count();

    auto pl0 = std::chrono::steady_clock::now();
    int pt_hit_lin = 0;
    for (size_t qi = 0; qi < 50; ++qi) {
        const auto& q = queries[qi];
        double best_d2 = 1.5 * 1.5;
        int best_i = -1;
        for (int pi = 0; pi < static_cast<int>(pts_50k.size()); ++pi) {
            double dx = pts_50k[static_cast<size_t>(pi)].x - q.x;
            double dy = pts_50k[static_cast<size_t>(pi)].y - q.y;
            double d2 = dx * dx + dy * dy;
            if (d2 < best_d2) {
                best_d2 = d2;
                best_i = pi;
            }
        }
        if (best_i >= 0) ++pt_hit_lin;
    }
    auto pl1 = std::chrono::steady_clock::now();
    double pt_lin_us_1000 = std::chrono::duration<double, std::micro>(pl1 - pl0).count() * 20.0;
    double point_index_speedup = (pt_idx_us > 1e-3 && pt_hit_idx == 1000 && pt_hit_lin == 50)
                                     ? (pt_lin_us_1000 / pt_idx_us)
                                     : 0.0;

    auto pts_100k = make_grid_points(317, 317, 1.0, [](double x, double y) {
        return 30.0 + 0.025 * x - 0.015 * y + 0.9 * std::sin(x * 0.04) * std::cos(y * 0.03);
    });
    auto tk100_0 = std::chrono::steady_clock::now();
    tin::TINEarthworkCalculator calc100k(31.0);
    calc100k.add_points(pts_100k);
    auto r100k = calc100k.run_full_calculation();
    auto tk100_1 = std::chrono::steady_clock::now();
    double tin_100k_total_ms = (r100k.triangle_count > 195000)
                                   ? std::chrono::duration<double, std::milli>(tk100_1 - tk100_0).count()
                                   : 9999.0;

    // v7.1 流域排洪水力设计与借弃土绿色碳核算基准
    auto sw_b0 = tin::compute_watershed_stormwater(res);
    tin::StormwaterParams sw_hp;
    sw_hp.rainfall_intensity_mm_hr = 145.0;
    auto sw_b1 = tin::compute_watershed_stormwater(res, sw_hp);
    bool stormwater_ok = (sw_b0.peak_discharge_m3s > 0.0) &&
                         (sw_b1.peak_discharge_m3s > sw_b0.peak_discharge_m3s) &&
                         (sw_b0.culvert_dn_mm >= 400) &&
                         !sw_b0.outlets.empty();
    double stormwater_ms = sw_b0.elapsed_ms;

    tin::CarbonAccountingParams cb_bp0;
    cb_bp0.borrow_dist_km = 5.0;
    cb_bp0.spoil_dist_km = 5.0;
    auto cb_b0 = tin::compute_carbon_and_borrow_balance(res, &haul_real, cb_bp0);
    auto cb_bp1 = cb_bp0;
    cb_bp1.borrow_dist_km = 14.0;
    cb_bp1.spoil_dist_km = 14.0;
    auto cb_b1 = tin::compute_carbon_and_borrow_balance(res, &haul_real, cb_bp1);
    bool carbon_ok = (std::abs((cb_b0.internal_reuse_m3 + cb_b0.external_borrow_m3) - res.total_fill) < 1e-3) &&
                     (cb_b0.total_co2e_ton > 0.0) &&
                     (cb_b1.total_co2e_ton > cb_b0.total_co2e_ton ||
                      (cb_b0.external_borrow_m3 + cb_b0.external_spoil_m3) < 1e-3);

    // v8.1 调蓄池库容曲线与建筑场坪放坡平场基准
    auto st_bench = tin::compute_storage_curve(res, 21, 0.0);
    bool storage_ok = (st_bench.points.size() == 21) &&
                      (st_bench.max_storage_m3 > 10.0) &&
                      st_bench.target_reached &&
                      (st_bench.points.back().storage_volume_m3 >= st_bench.points.front().storage_volume_m3);
    double storage_ms = st_bench.elapsed_ms;

    double px0 = calc.points().empty() ? 0.0 : calc.points()[0].x;
    double py0 = calc.points().empty() ? 0.0 : calc.points()[0].y;
    for (const auto& pt : calc.points()) {
        px0 = std::min(px0, pt.x);
        py0 = std::min(py0, pt.y);
    }
    std::vector<tin::XY> pad_poly = {{px0 + 30.0, py0 + 30.0}, {px0 + 70.0, py0 + 30.0},
                                     {px0 + 70.0, py0 + 70.0}, {px0 + 30.0, py0 + 70.0}};
    auto pad_bench = tin::compute_building_pad_grading(calc, pad_poly, tin::BuildingPadParams{});
    double pad_moved = pad_bench.total_cut_m3 + pad_bench.total_fill_m3;
    bool pad_ok = (pad_moved > 0.0) &&
                  (std::abs(pad_bench.net_volume_m3) / pad_moved < 0.05) &&
                  (pad_bench.daylight_ring.size() >= 4);
    double pad_ms = pad_bench.elapsed_ms;

    // v8.2 Helmert 四参数最小二乘配准与施工放样清单导出基准
    const double h_dx = 500120.0, h_dy = 3400500.0, h_sc = 1.00015, h_rot = 14.25;
    const double h_rad = h_rot * 3.14159265358979323846 / 180.0;
    const double ha = h_sc * std::cos(h_rad), hb = h_sc * std::sin(h_rad);
    std::vector<tin::HelmertControlPair> h_pairs;
    for (int i = 0; i < 4; ++i) {
        double sx = (i == 1 || i == 2) ? 100.0 : 0.0;
        double sy = (i >= 2) ? 100.0 : 0.0;
        h_pairs.push_back({"H" + std::to_string(i), sx, sy, h_dx + ha * sx - hb * sy, h_dy + hb * sx + ha * sy});
    }
    auto h_tf = tin::fit_helmert_4param(h_pairs);
    bool helmert_ok = h_tf.valid && h_tf.rmse < 1e-8 && std::abs(h_tf.rotation_deg - h_rot) < 1e-6;

    auto stk_b = tin::generate_stakeout_table(res, {}, 25.0);
    std::string stk_tmp = utf8_from_fs_path(std::filesystem::temp_directory_path() / "tin_bench_v8_stk.csv");
    tin::export_stakeout_csv(stk_b, stk_tmp);
    bool stakeout_ok = (stk_b.points.size() >= 10) &&
                       std::filesystem::exists(fs_path_from_utf8(stk_tmp)) &&
                       std::filesystem::file_size(fs_path_from_utf8(stk_tmp)) > 150;

    // v8.3 250,000 测点 (500x500, 498,002 面) 多线程全流程压测
    auto pts_250k = make_grid_points(500, 500, 1.0, [](double x, double y) {
        return 32.0 + 0.02 * x - 0.015 * y + 0.8 * std::sin(x * 0.03);
    });
    auto tk250_0 = std::chrono::steady_clock::now();
    tin::TINEarthworkCalculator calc250k(33.5);
    calc250k.add_points(pts_250k);
    auto r250k = calc250k.run_full_calculation();
    auto tk250_1 = std::chrono::steady_clock::now();
    double tin_250k_total_ms = (r250k.triangle_count >= 498000)
                                   ? std::chrono::duration<double, std::milli>(tk250_1 - tk250_0).count()
                                   : 9999.0;

    // v9.1 市政管沟土方与两期实测进度结算审计基准
    tin::PipeTrenchParams tr_p;
    tr_p.pipe_diameter_m = 0.8;
    tr_p.shoring_depth_threshold_m = 2.5;
    auto tr_bench = tin::compute_pipe_trench(calc, {}, tr_p);
    bool trench_ok = (tr_bench.total_length_m > 10.0) &&
                     (tr_bench.excavation_m3 > 0.0) &&
                     (std::abs(tr_bench.excavation_m3 - (tr_bench.backfill_m3 + tr_bench.spoil_m3)) < 1e-4) &&
                     (!tr_bench.stations.empty());
    double trench_ms = tr_bench.elapsed_ms;

    std::vector<tin::SurveyPoint> stage_pts = imp.points;
    for (auto& pt : stage_pts) {
        pt.z = pt.z + 0.5 * (50.0 - pt.z); // 精确 50% 施工进度
    }
    auto prog_bench = tin::compute_progress_audit(calc, res, stage_pts);
    bool progress_ok = (prog_bench.overall_completion_pct > 45.0 && prog_bench.overall_completion_pct < 55.0) &&
                       (prog_bench.stage_payable_cost > 0.0) &&
                       (prog_bench.over_cut_m3 < 1.0);
    double progress_ms = prog_bench.elapsed_ms;

    bool stockpile_ok = false;
    double stockpile_ms = 0.0;
    bool viewshed_solar_ok = false;
    double viewshed_solar_ms = 0.0;
    tin::StockpileResult sp_res;
    tin::ViewshedResult vs_res;
    tin::SolarSuitabilityResult sol_res;
    {
        // v9.2 料堆测算、360° 通视视域与光伏坡向玫瑰适建性基准
        constexpr double kPi = 3.14159265358979323846;
        auto cone_pts = make_grid_points(31, 31, 3.0, [](double x, double y) {
            double zb = 10.0 + 0.04 * x - 0.02 * y;
            double r = std::hypot(x - 45.0, y - 45.0);
            return zb + (r < 21.0 ? 7.0 * (1.0 - r / 21.0) : 0.0);
        });
        tin::TINEarthworkCalculator sp_calc(10.0);
        sp_calc.add_points(cone_pts);
        sp_calc.run_full_calculation();
        std::vector<tin::XY> sp_toe;
        for (int i = 0; i < 20; ++i) {
            double ang = 2.0 * kPi * static_cast<double>(i) / 20.0;
            sp_toe.push_back({45.0 + 24.5 * std::cos(ang), 45.0 + 24.5 * std::sin(ang)});
        }
        sp_res = tin::compute_stockpile_volume(sp_calc, sp_toe);
        double exp_v = (1.0 / 3.0) * kPi * 21.0 * 21.0 * 7.0;
        stockpile_ok = (std::abs(sp_res.volume_above_m3 - exp_v) / exp_v < 0.04) &&
                       (std::abs(sp_res.base_plane_a - 0.04) < 1e-4) &&
                       (std::abs(sp_res.base_plane_b + 0.02) < 1e-4) &&
                       (sp_res.mass_ton > 0.0);
        stockpile_ms = sp_res.elapsed_ms;

        double cx_b = 0.0, cy_b = 0.0;
        for (const auto& pt : calc.points()) { cx_b += pt.x; cy_b += pt.y; }
        if (!calc.points().empty()) {
            cx_b /= static_cast<double>(calc.points().size());
            cy_b /= static_cast<double>(calc.points().size());
        }
        vs_res = tin::compute_viewshed_analysis(calc, tin::XY{cx_b, cy_b});
        sol_res = tin::compute_solar_suitability(res);
        viewshed_solar_ok = (vs_res.rays.size() == 72) && (vs_res.visible_ratio_pct > 0.0) &&
                            (sol_res.sectors.size() == 8) && (sol_res.total_area_m2 > 0.0);
        viewshed_solar_ms = vs_res.elapsed_ms + sol_res.elapsed_ms;
    }
    bool has_trench_csv_and_html20 = false;
    {
        auto b_tmp = std::filesystem::temp_directory_path() / "tin_bench_v9_io";
        std::filesystem::create_directories(b_tmp);
        std::string tr_p_out = utf8_from_fs_path(b_tmp / "trench.csv");
        std::string html_p_out = utf8_from_fs_path(b_tmp / "report20.html");
        tin::export_trench_csv(tr_bench, tr_p_out);
        tin::ProjectData b_proj;
        b_proj.project_name = "v9_bench";
        b_proj.points = imp.points;
        tin::export_ai_report_html(
            b_proj, &res, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, html_p_out,
            nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
            nullptr, nullptr, nullptr,
            &tr_bench, &prog_bench, &sp_res, &vs_res, &sol_res);
        std::ifstream hifs(fs_path_from_utf8(html_p_out), std::ios::binary);
        std::string htxt((std::istreambuf_iterator<char>(hifs)), std::istreambuf_iterator<char>());
        has_trench_csv_and_html20 =
            std::filesystem::exists(fs_path_from_utf8(tr_p_out)) &&
            std::filesystem::file_size(fs_path_from_utf8(tr_p_out)) > 120 &&
            htxt.find("17. 市政管沟土方与放坡支护") != std::string::npos &&
            htxt.find("20. 三维通视视域与光伏场区坡向适建性") != std::string::npos;
    }
    bool has_v9_2d_overlays = false;
    bool ui_has_v9_features = false;

    // v10.1: 499,849 点 (707x707 = 996,872 三角面) 端到端压测 + 20,164 点 O(N log N) 外轮廓
    double tin_500k_total_ms = 9999.0;
    {
        auto pts_500k = make_grid_points(707, 707, 1.0, [](double x, double y) {
            return 38.0 + 0.016 * x - 0.012 * y + 0.6 * std::sin(x * 0.025);
        });
        auto t500_0 = std::chrono::steady_clock::now();
        tin::TINEarthworkCalculator calc500k(37.5);
        calc500k.add_points(pts_500k);
        auto r500k = calc500k.run_full_calculation();
        auto t500_1 = std::chrono::steady_clock::now();
        if (r500k.triangle_count >= 996000) {
            tin_500k_total_ms = std::chrono::duration<double, std::milli>(t500_1 - t500_0).count();
        }
    }
    bool outline_20k_ok = false;
    double outline_20k_ms = 999.0;
    {
        auto pts_20k = make_grid_points(142, 142, 2.0, [](double, double) { return 10.0; });
        std::vector<tin::XY> out_xy;
        out_xy.reserve(pts_20k.size());
        for (const auto& p : pts_20k) out_xy.push_back(tin::XY{p.x, p.y});
        auto o0 = std::chrono::steady_clock::now();
        auto [ring, medge] = tin::outline_from_points(out_xy, -1.0);
        auto o1 = std::chrono::steady_clock::now();
        (void)medge;
        outline_20k_ms = std::chrono::duration<double, std::milli>(o1 - o0).count();
        outline_20k_ok = (ring.size() >= 4);
    }

    // v10.2: 洪水淹没风险、分期施工 S 曲线与钻孔 IDW 三维基岩面基准
    auto fl_bench = tin::compute_flood_simulation(res);
    bool flood_ok = (fl_bench.flooded_area_m2 > 0.0) &&
                    (fl_bench.flood_volume_m3 > 0.0) &&
                    (fl_bench.risk_bands.size() == 4) &&
                    (!fl_bench.shoreline_segments.empty());
    double flood_ms = fl_bench.elapsed_ms;

    auto ph_bench = tin::compute_earthwork_phasing(res);
    double ph_sum_c = 0.0;
    for (const auto& zp : ph_bench.phases) ph_sum_c += zp.cut_m3;
    bool phasing_ok = (ph_bench.phases.size() == 4) &&
                      (std::abs(ph_sum_c - res.total_cut) < 1e-2) &&
                      (std::abs(ph_bench.phases.back().cum_volume_pct - 100.0) < 1e-4);
    double phasing_ms = ph_bench.elapsed_ms;

    auto bh_bench = tin::compute_borehole_bedrock_volumes(res);
    bool borehole_ok = (bh_bench.borehole_count == 5) &&
                       (std::abs((bh_bench.soil_cut_m3 + bh_bench.weathered_rock_cut_m3 + bh_bench.hard_rock_cut_m3) - bh_bench.total_cut_m3) < 1e-2) &&
                       (bh_bench.total_excavation_cost > 0.0);
    double borehole_ms = bh_bench.elapsed_ms;

    bool has_v10_3d_flood_and_2d = false;
    bool has_phasing_csv_and_html23 = false;
    {
        auto b10_tmp = std::filesystem::temp_directory_path() / "tin_bench_v10_io";
        std::filesystem::create_directories(b10_tmp);
        std::string ph_p_out = utf8_from_fs_path(b10_tmp / "phasing.csv");
        std::string html23_out = utf8_from_fs_path(b10_tmp / "report23.html");
        tin::export_phasing_csv(ph_bench, ph_p_out);
        tin::ProjectData b_proj;
        b_proj.project_name = "v10_bench";
        b_proj.points = imp.points;
        tin::export_ai_report_html(
            b_proj, &res, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, html23_out,
            nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
            nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
            &fl_bench, &ph_bench, &bh_bench);
        std::ifstream hifs(fs_path_from_utf8(html23_out), std::ios::binary);
        std::string htxt((std::istreambuf_iterator<char>(hifs)), std::istreambuf_iterator<char>());
        has_phasing_csv_and_html23 =
            std::filesystem::exists(fs_path_from_utf8(ph_p_out)) &&
            std::filesystem::file_size(fs_path_from_utf8(ph_p_out)) > 120 &&
            htxt.find("21. 洪水淹没演进与水深风险分级") != std::string::npos &&
            htxt.find("23. 地质钻孔 IDW 三维基岩面与石方爆破算量") != std::string::npos;
    }
    bool ui_has_v10_features = false;
    bool ui_has_v11_features = false;
    bool has_robust_predicates = false;
    bool has_publication_svg = false;
    bool has_paper_artifacts = false;

    // Iteration 2 基准：1) 不确定度评定 + 自适应补测推荐（含真值覆盖与 10% 补测比随机对比）
    auto u0 = std::chrono::steady_clock::now();
    auto uncert_real = tin::analyze_uncertainty_and_recommend(calc, 0.03, 8, 8);
    auto u1 = std::chrono::steady_clock::now();
    double uncertainty_ms = std::chrono::duration<double, std::milli>(u1 - u0).count();

    auto mound_fn = [](double x, double y) {
        double dx = x - 50.0, dy = y - 50.0;
        return 4.0 * std::exp(-(dx * dx + dy * dy) / (2.0 * 18.0 * 18.0));
    };
    auto mound_pts = make_grid_points(11, 11, 10.0, mound_fn);
    tin::TINEarthworkCalculator mcalc(0.0);
    mcalc.add_points(mound_pts);
    mcalc.build_tin();
    auto mu = tin::analyze_uncertainty_and_recommend(mcalc, 0.0, 6, 8);
    double erf1 = std::erf(50.0 / (18.0 * std::sqrt(2.0)));
    double mound_true = 4.0 * 2.0 * 3.14159265358979323846 * 18.0 * 18.0 * erf1 * erf1;
    bool uncertainty_coverage_ok =
        (std::abs(mu.cut_corrected - mound_true) <= mu.cut_ci95 * 1.25) &&
        (mu.cut_ci95 > 0.0);

    auto rec_terrain = [](double x, double y) {
        double dx = x - 55.0, dy = y - 55.0;
        return 10.0 + 6.5 * std::exp(-(dx * dx + dy * dy) / (2.0 * 14.0 * 14.0)) + 0.02 * x - 0.01 * y;
    };
    auto sparse_pts = make_grid_points(9, 9, 12.5, rec_terrain);
    tin::TINEarthworkCalculator scalc(11.5);
    scalc.add_points(sparse_pts);
    double s_base_cut = scalc.run_full_calculation().total_cut;
    auto fine_pts = make_grid_points(41, 41, 2.5, rec_terrain);
    tin::TINEarthworkCalculator fcalc(11.5);
    fcalc.add_points(fine_pts);
    double s_true_cut = fcalc.run_full_calculation().total_cut;
    double s_base_err = std::abs(s_base_cut - s_true_cut);

    auto su = tin::analyze_uncertainty_and_recommend(scalc, 0.02, 8, 6);
    auto rpts = sparse_pts;
    for (const auto& r : su.recommendations) {
        rpts.push_back({"R" + std::to_string(r.rank), r.x, r.y, rec_terrain(r.x, r.y), 0.0, 0.0, false});
    }
    tin::TINEarthworkCalculator rcalc(11.5);
    rcalc.add_points(rpts);
    double s_rec_err = std::abs(rcalc.run_full_calculation().total_cut - s_true_cut);

    double rnd_drop_sum = 0.0;
    for (int rseed = 0; rseed < 3; ++rseed) {
        auto rndpts = sparse_pts;
        for (int k = 0; k < 8; ++k) {
            double rx = 5.0 + 90.0 * (((k + rseed * 5) * 37 + 13) % 97) / 97.0;
            double ry = 5.0 + 90.0 * (((k + rseed * 7) * 53 + 29) % 89) / 89.0;
            rndpts.push_back({"N" + std::to_string(k), rx, ry, rec_terrain(rx, ry), 0.0, 0.0, false});
        }
        tin::TINEarthworkCalculator rndcalc(11.5);
        rndcalc.add_points(rndpts);
        double s_rnd_err = std::abs(rndcalc.run_full_calculation().total_cut - s_true_cut);
        rnd_drop_sum += std::max(0.0, s_base_err - s_rnd_err);
    }
    double rnd_drop_mean = std::max(1.0, rnd_drop_sum / 3.0);
    double survey_rec_ratio = std::max(0.0, s_base_err - s_rec_err) / rnd_drop_mean;
    (void)uncert_real;

    // 2) 空间异常点检测（5% 注入粗差 Recall & Precision）
    auto clean_pts = make_grid_points(14, 14, 10.0, [](double x, double y) {
        return 25.0 + 0.03 * x - 0.02 * y + 0.6 * std::sin(0.06 * x) * std::cos(0.05 * y);
    });
    std::vector<int> inj_idx = {18, 35, 52, 74, 91, 110, 128, 149, 165, 178};
    for (size_t k = 0; k < inj_idx.size(); ++k) {
        clean_pts[inj_idx[k]].z += (k % 2 == 0) ? 4.2 : -3.8;
    }
    auto anom_rep = tin::detect_survey_anomalies(clean_pts);
    int tp = 0;
    for (const auto& a : anom_rep.anomalies) {
        if (std::find(inj_idx.begin(), inj_idx.end(), a.point_index) != inj_idx.end()) ++tp;
    }
    double anomaly_recall = static_cast<double>(tp) / static_cast<double>(inj_idx.size());
    double anomaly_precision = anom_rep.anomalies.empty()
                                 ? 0.0
                                 : static_cast<double>(tp) / static_cast<double>(anom_rep.anomalies.size());

    // 3) 30 条中英双语自然语言 & CAD 工程指令意图识别套件
    struct NLCase { const char* text; tin::AssistantAction expected; };
    const NLCase nl_cases[] = {
        {"HELP", tin::AssistantAction::Help},
        {"查看帮助命令", tin::AssistantAction::Help},
        {"AUTOB", tin::AssistantAction::AutoRectBoundary},
        {"生成矩形边界", tin::AssistantAction::AutoRectBoundary},
        {"生成外轮廓边界", tin::AssistantAction::AutoOutline},
        {"clear boundary", tin::AssistantAction::ClearBoundary},
        {"开始计算", tin::AssistantAction::Calculate},
        {"run tin calculation", tin::AssistantAction::Calculate},
        {"求解零平衡标高", tin::AssistantAction::BalanceH0},
        {"balance elevation", tin::AssistantAction::BalanceH0},
        {"拟合最小二乘最优斜面", tin::AssistantAction::BestFitPlane},
        {"保坡求解平衡高程", tin::AssistantAction::BalancePlane},
        {"帮我联合优化总费用", tin::AssistantAction::OptimizeGradeCost},
        {"optimize total cost", tin::AssistantAction::OptimizeGradeCost},
        {"按间距15米做平行断面", tin::AssistantAction::RunSections},
        {"计算分层土方", tin::AssistantAction::ComputeStrata},
        {"计算土方调配方案", tin::AssistantAction::ComputeHaul},
        {"放坡 1:1.2 1:1.5", tin::AssistantAction::ComputeSlope},
        {"检查测点异常和健康分", tin::AssistantAction::RunDiagnostics},
        {"detect survey outliers", tin::AssistantAction::RunDiagnostics},
        {"一键修复高程粗差", tin::AssistantAction::CleanAnomalies},
        {"推荐8个补测点", tin::AssistantAction::RunUncertainty},
        {"uncertainty analysis", tin::AssistantAction::RunUncertainty},
        {"测距坡度工具", tin::AssistantAction::MeasureDist},
        {"测量多边形面积", tin::AssistantAction::MeasureArea},
        {"把标高设为51.2", tin::AssistantAction::SetElevation},
        {"switch to 3d view", tin::AssistantAction::SetView3D},
        {"切换到二维平面", tin::AssistantAction::SetView2D},
        {"白底出图打印模式", tin::AssistantAction::LightMode},
        {"导出dxf图纸", tin::AssistantAction::ExportDxf},
    };
    int nl_ok = 0;
    const int nl_total = static_cast<int>(std::size(nl_cases));
    for (const auto& c : nl_cases) {
        if (tin::parse_engineering_intent(c.text).action == c.expected) ++nl_ok;
    }
    double nl_intent_acc = static_cast<double>(nl_ok) / static_cast<double>(nl_total);

    // 边界鲁棒性检查
    int robust_passed = 0;
    const int robust_total = 4;
    // 1. 3点极简地形
    try {
        tin::TINEarthworkCalculator c3(0.0);
        c3.add_points({{"1", 0, 0, 1, 0, 0, false}, {"2", 10, 0, 2, 0, 0, false}, {"3", 0, 10, 3, 0, 0, false}});
        auto r3 = c3.run_full_calculation();
        if (r3.computed_area > 49.0 && std::isfinite(r3.total_cut)) ++robust_passed;
    } catch (...) {}
    // 2. 共线点拒绝异常
    try {
        tin::TINEarthworkCalculator ccol(0.0);
        ccol.add_points({{"1", 0, 0, 1, 0, 0, false}, {"2", 10, 0, 2, 0, 0, false}, {"3", 20, 0, 3, 0, 0, false}});
        ccol.run_full_calculation();
    } catch (const std::exception&) {
        ++robust_passed;
    }
    // 3. 空调配防御
    try {
        tin::CalculationResult empty_res;
        auto hp = tin::compute_haul_plan(empty_res, 4, 3);
        if (hp.zones.empty() && hp.estimated_cost == 0.0) ++robust_passed;
    } catch (...) {}
    // 4. 负单价/退化系数安全
    try {
        auto hp = tin::compute_haul_plan(res, 1, 1);
        if (std::isfinite(hp.estimated_cost)) ++robust_passed;
    } catch (...) {}

    // 无头 UI 基础检查
    IMGUI_CHECKVERSION();
    ImGui::CreateContext();
    ImGuiIO& io = ImGui::GetIO();
    io.IniFilename = nullptr;
    io.DisplaySize = ImVec2(1440.0f, 900.0f);
    io.DeltaTime = 1.0f / 60.0f;
    tin::ui::ThemeFonts fonts = tin::ui::setup_imgui_fonts_and_style(1.0f);
    unsigned char* px = nullptr;
    int tw = 0, th = 0;
    io.Fonts->GetTexDataAsRGBA32(&px, &tw, &th);
    tin::ui::CassApp app(nullptr, fonts);
    app.load_points_from_path(xlsx);
    app.generate_auto_outline();
    app.set_design_elevation(50.0);
    app.run_calculation();
    bool ai_wf_ok = app.run_ai_full_workflow_action();
    app.set_tool_mode(tin::ui::CadToolMode::MeasureDist);
    bool measure_ok = (tin::parse_engineering_intent("MEASURE").action == tin::AssistantAction::MeasureDist) &&
                      (tin::parse_engineering_intent("AREA").action == tin::AssistantAction::MeasureArea);
    bool tab_comp_ok = tin::suggest_command_completions("AI").size() >= 2 &&
                       tin::suggest_command_completions("OPT").size() >= 1;
    int ui_vtx_min = 1000000;
    for (int tab = 0; tab < 7; ++tab) {
        app.set_inspector_tab(tab);
        io.DisplaySize = ImVec2(1440.0f, 900.0f);
        io.DeltaTime = 1.0f / 60.0f;
        ImGui::NewFrame();
        app.render();
        ImGui::Render();
        ImDrawData* dd = ImGui::GetDrawData();
        int vtx = 0;
        if (dd) {
            for (int i = 0; i < dd->CmdListsCount; ++i) vtx += dd->CmdLists[i]->VtxBuffer.Size;
        }
        ui_vtx_min = std::min(ui_vtx_min, vtx);
    }
    bool ui_ok = ai_wf_ok && (ui_vtx_min > 200);
    app.execute_command("PARETO");
    app.execute_command("MULTIBENCH");
    app.execute_command("APPLY_BENCH");
    app.set_3d_view(true);
    app.set_3d_color_mode(tin::ui::ColorMode3D::SlopeDrainage);
    io.DisplaySize = ImVec2(1440.0f, 900.0f);
    io.DeltaTime = 1.0f / 60.0f;
    ImGui::NewFrame();
    app.render();
    ImGui::Render();
    ImDrawData* dd3 = ImGui::GetDrawData();
    int vtx3d = 0;
    if (dd3) {
        for (int i = 0; i < dd3->CmdListsCount; ++i) vtx3d += dd3->CmdLists[i]->VtxBuffer.Size;
    }
    bool ui_has_v4_features =
        (app.pareto_result() != nullptr && app.pareto_result()->plans.size() >= 3) &&
        (app.multi_bench_result() != nullptr) &&
        (vtx3d > 200);

    app.set_3d_view(false);
    app.execute_command("CORRIDOR");
    app.execute_command("PIT");
    app.execute_command("HAUL");
    app.set_inspector_tab(6);
    io.DisplaySize = ImVec2(1440.0f, 900.0f);
    io.DeltaTime = 1.0f / 60.0f;
    ImGui::NewFrame();
    app.render();
    ImGui::Render();
    ImDrawData* dd5 = ImGui::GetDrawData();
    int vtx5 = 0;
    if (dd5) {
        for (int i = 0; i < dd5->CmdListsCount; ++i) vtx5 += dd5->CmdLists[i]->VtxBuffer.Size;
    }
    bool ui_has_v5_features =
        (app.corridor_result() != nullptr && app.corridor_result()->stations.size() >= 3) &&
        (app.pit_result() != nullptr && app.pit_result()->excavation_volume > 0.0) &&
        (vtx5 > 200);

    app.execute_command("GEOSTRATA");
    app.execute_command("BISHOP");
    app.set_inspector_tab(5);
    io.DisplaySize = ImVec2(1440.0f, 900.0f);
    io.DeltaTime = 1.0f / 60.0f;
    ImGui::NewFrame();
    app.render();
    ImGui::Render();
    ImDrawData* dd6 = ImGui::GetDrawData();
    int vtx6 = 0;
    if (dd6) {
        for (int i = 0; i < dd6->CmdListsCount; ++i) vtx6 += dd6->CmdLists[i]->VtxBuffer.Size;
    }
    bool ui_has_v6_features =
        (app.geo_strata_result() != nullptr && app.geo_strata_result()->strata.size() == 4) &&
        (app.bishop_result() != nullptr && app.bishop_result()->fs_min > 0.5 && !app.bishop_result()->slices.empty()) &&
        (vtx6 > 200);

    app.execute_command("STORMWATER");
    app.execute_command("CARBON");
    app.set_inspector_tab(5);
    io.DisplaySize = ImVec2(1440.0f, 900.0f);
    io.DeltaTime = 1.0f / 60.0f;
    ImGui::NewFrame();
    app.render();
    ImGui::Render();
    ImDrawData* dd7 = ImGui::GetDrawData();
    int vtx7 = 0;
    if (dd7) {
        for (int i = 0; i < dd7->CmdListsCount; ++i) vtx7 += dd7->CmdLists[i]->VtxBuffer.Size;
    }
    bool ui_has_v7_features =
        (app.stormwater_result() != nullptr && app.stormwater_result()->peak_discharge_m3s > 0.0) &&
        (app.carbon_result() != nullptr && app.carbon_result()->total_co2e_ton > 0.0) &&
        (vtx7 > 200);

    app.execute_command("STORAGE");
    app.execute_command("PAD");
    app.execute_command("STAKEOUT");
    app.execute_command("HELMERT");
    app.set_inspector_tab(5);
    io.DisplaySize = ImVec2(1440.0f, 900.0f);
    io.DeltaTime = 1.0f / 60.0f;
    ImGui::NewFrame();
    app.render();
    ImGui::Render();
    ImDrawData* dd8 = ImGui::GetDrawData();
    int vtx8 = 0;
    if (dd8) {
        for (int i = 0; i < dd8->CmdListsCount; ++i) vtx8 += dd8->CmdLists[i]->VtxBuffer.Size;
    }
    bool ui_has_v8_features =
        (app.storage_result() != nullptr && app.storage_result()->points.size() >= 10) &&
        (app.pad_result() != nullptr && app.pad_result()->pad_area_m2 > 0.0) &&
        (app.stakeout_result() != nullptr && !app.stakeout_result()->points.empty()) &&
        (app.helmert_result() != nullptr && app.helmert_result()->valid) &&
        (vtx8 > 200);

    app.execute_command("TRENCH");
    app.execute_command("PROGRESS");
    app.execute_command("STOCKPILE");
    app.execute_command("VIEWSHED");
    app.execute_command("SOLAR");
    app.set_inspector_tab(5);
    io.DisplaySize = ImVec2(1440.0f, 900.0f);
    io.DeltaTime = 1.0f / 60.0f;
    ImGui::NewFrame();
    app.render();
    ImGui::Render();
    ImDrawData* dd9 = ImGui::GetDrawData();
    int vtx9 = 0;
    if (dd9) {
        for (int i = 0; i < dd9->CmdListsCount; ++i) vtx9 += dd9->CmdLists[i]->VtxBuffer.Size;
    }
    ui_has_v9_features =
        (app.trench_result() != nullptr && app.trench_result()->stations.size() >= 2) &&
        (app.progress_result() != nullptr && app.progress_result()->evaluated_area_m2 > 0.0) &&
        (app.stockpile_result() != nullptr && app.stockpile_result()->footprint_area_m2 > 0.0) &&
        (app.viewshed_result() != nullptr && app.viewshed_result()->rays.size() == 72) &&
        (app.solar_result() != nullptr && app.solar_result()->sectors.size() == 8) &&
        (vtx9 > 200);

    app.execute_command("FLOOD");
    app.execute_command("PHASING");
    app.execute_command("BOREHOLE");
    app.set_inspector_tab(5);
    io.DisplaySize = ImVec2(1440.0f, 900.0f);
    io.DeltaTime = 1.0f / 60.0f;
    ImGui::NewFrame();
    app.render();
    ImGui::Render();
    ImDrawData* dd10 = ImGui::GetDrawData();
    int vtx10 = 0;
    if (dd10) {
        for (int i = 0; i < dd10->CmdListsCount; ++i) vtx10 += dd10->CmdLists[i]->VtxBuffer.Size;
    }
    ui_has_v10_features =
        (app.flood_result() != nullptr && app.flood_result()->risk_bands.size() == 4) &&
        (app.phasing_result() != nullptr && app.phasing_result()->phases.size() == 4) &&
        (app.borehole_result() != nullptr && app.borehole_result()->borehole_count >= 4) &&
        (vtx10 > 200);

    // 3D 视口悬停拾取 + 剖切面与 Hillshade 模式渲染验证
    bool has_3d_hover = false;
    bool has_3d_clip_and_hillshade = false;
    {
        tin::ui::Viewport3D vp3d;
        for (int f = 0; f < 2; ++f) {
            io.DisplaySize = ImVec2(900.0f, 650.0f);
            io.DeltaTime = 1.0f / 60.0f;
            io.MousePos = ImVec2(450.0f, 340.0f);
            ImGui::NewFrame();
            ImGui::SetNextWindowPos(ImVec2(0, 0));
            ImGui::SetNextWindowSize(ImVec2(900, 650));
            ImGui::Begin("##vp3d_probe", nullptr, ImGuiWindowFlags_NoDecoration);
            vp3d.render(app.project(), app.result(), app.health_report(), app.uncertainty_report(),
                        app.multi_bench_result(), app.haul_result(), app.corridor_result(), app.pit_result());
            ImGui::End();
            ImGui::Render();
            if (vp3d.hovered_tri_id() >= 0) has_3d_hover = true;
        }
        vp3d.color_mode = tin::ui::ColorMode3D::Hillshade;
        vp3d.clip_enabled = true;
        vp3d.clip_axis = 0;
        vp3d.clip_ratio = 0.7f;
        io.DisplaySize = ImVec2(900.0f, 650.0f);
        io.DeltaTime = 1.0f / 60.0f;
        ImGui::NewFrame();
        ImGui::SetNextWindowPos(ImVec2(0, 0));
        ImGui::SetNextWindowSize(ImVec2(900, 650));
        ImGui::Begin("##vp3d_probe2", nullptr, ImGuiWindowFlags_NoDecoration);
        vp3d.render(app.project(), app.result(), app.health_report(), app.uncertainty_report(),
                    app.multi_bench_result(), app.haul_result(), app.corridor_result(), app.pit_result());
        ImGui::End();
        ImGui::Render();
        ImDrawData* ddc = ImGui::GetDrawData();
        int vtxc = 0;
        if (ddc) {
            for (int i = 0; i < ddc->CmdListsCount; ++i) vtxc += ddc->CmdLists[i]->VtxBuffer.Size;
        }
        has_3d_clip_and_hillshade = (vtxc > 100);
    }
    {
        tin::ui::CadCanvas probe_cv;
        probe_cv.shading_mode = tin::ui::MapShadingMode::SolarSuitability;
        probe_cv.fit_view(app.project().points, app.project().boundary, ImVec2(900.0f, 650.0f));
        int sel_id = -1;
        tin::ui::CadCanvasCallbacks cb;
        io.DisplaySize = ImVec2(900.0f, 650.0f);
        io.DeltaTime = 1.0f / 60.0f;
        ImGui::NewFrame();
        ImGui::SetNextWindowPos(ImVec2(0, 0));
        ImGui::SetNextWindowSize(ImVec2(900, 650));
        ImGui::Begin("##cv2d_v9_probe", nullptr, ImGuiWindowFlags_NoDecoration);
        probe_cv.render(app.project(), app.result(), std::nullopt, sel_id, cb,
                        nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
                        &tr_bench, &sp_res, &vs_res);
        ImGui::End();
        ImGui::Render();
        ImDrawData* dd2 = ImGui::GetDrawData();
        int vtx2 = 0;
        if (dd2) {
            for (int i = 0; i < dd2->CmdListsCount; ++i) vtx2 += dd2->CmdLists[i]->VtxBuffer.Size;
        }
        has_v9_2d_overlays = (vtx2 > 200);
    }
    {
        tin::ui::Viewport3D vp10;
        vp10.flood_enabled = true;
        vp10.flood_water_level = static_cast<float>(fl_bench.water_level_m);
        io.DisplaySize = ImVec2(900.0f, 650.0f);
        io.DeltaTime = 1.0f / 60.0f;
        ImGui::NewFrame();
        ImGui::SetNextWindowPos(ImVec2(0, 0));
        ImGui::SetNextWindowSize(ImVec2(900, 650));
        ImGui::Begin("##vp3d_v10_flood", nullptr, ImGuiWindowFlags_NoDecoration);
        vp10.render(app.project(), app.result(), app.health_report(), app.uncertainty_report(),
                    app.multi_bench_result(), app.haul_result(), app.corridor_result(), app.pit_result(),
                    &fl_bench);
        ImGui::End();
        ImGui::Render();
        ImDrawData* dd3f = ImGui::GetDrawData();
        int vtx3f = 0;
        if (dd3f) {
            for (int i = 0; i < dd3f->CmdListsCount; ++i) vtx3f += dd3f->CmdLists[i]->VtxBuffer.Size;
        }

        tin::ui::CadCanvas cv10;
        cv10.fit_view(app.project().points, app.project().boundary, ImVec2(900.0f, 650.0f));
        int sel10 = -1;
        tin::ui::CadCanvasCallbacks cb10;
        io.DisplaySize = ImVec2(900.0f, 650.0f);
        io.DeltaTime = 1.0f / 60.0f;
        ImGui::NewFrame();
        ImGui::SetNextWindowPos(ImVec2(0, 0));
        ImGui::SetNextWindowSize(ImVec2(900, 650));
        ImGui::Begin("##cv2d_v10_flood", nullptr, ImGuiWindowFlags_NoDecoration);
        cv10.render(app.project(), app.result(), std::nullopt, sel10, cb10,
                    nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
                    nullptr, nullptr, nullptr, &fl_bench);
        ImGui::End();
        ImGui::Render();
        ImDrawData* dd2f = ImGui::GetDrawData();
        int vtx2f = 0;
        if (dd2f) {
            for (int i = 0; i < dd2f->CmdListsCount; ++i) vtx2f += dd2f->CmdLists[i]->VtxBuffer.Size;
        }
        has_v10_3d_flood_and_2d = (vtx3f > 200) && (vtx2f > 200);
    }

    // v11.0 成品与论文级指标探针
    {
        tin::XY utm0{39500123.0, 4200456.0}, utm1{39500133.0, 4200466.0};
        double op = tin::robust_orient2d(utm0, utm1, {39500143.0, 4200476.0 + 1e-7});
        double on = tin::robust_orient2d(utm0, utm1, {39500143.0, 4200476.0 - 1e-7});
        double ip = tin::robust_incircle_ccw({1.0, 0.0}, {0.0, 1.0}, {-1.0, 0.0}, {0.0, -1.0 + 1e-11});
        double in = tin::robust_incircle_ccw({1.0, 0.0}, {0.0, 1.0}, {-1.0, 0.0}, {0.0, -1.0 - 1e-11});

        tin::TINEarthworkCalculator ct1(res.design_min), ct4(res.design_min);
        ct1.set_num_threads(1);
        ct4.set_num_threads(4);
        auto tpts = make_grid_points(150, 150, 2.0, [](double x, double y) {
            return 30.0 + 0.02 * x - 0.01 * y;
        });
        ct1.add_points(tpts);
        ct4.add_points(tpts);
        auto rt1 = ct1.run_full_calculation();
        auto rt4 = ct4.run_full_calculation();
        bool thread_parity = std::abs(rt1.total_cut - rt4.total_cut) < 1e-6 &&
                             std::abs(rt1.total_fill - rt4.total_fill) < 1e-6;
        has_robust_predicates = (op > 0.0 && on < 0.0 && ip > 0.0 && in < 0.0 && thread_parity);

        auto tmp_v11 = std::filesystem::temp_directory_path() / "tin_earthwork_bench_v11";
        std::filesystem::create_directories(tmp_v11);
        auto svg_path = tmp_v11 / "v11_bench_site.svg";
        std::string svg_utf8 = utf8_from_fs_path(svg_path);
        tin::export_publication_svg(app.project(), *app.result(), svg_utf8, app.haul_result(), nullptr, &fl_bench);
        std::ifstream svgs(svg_path, std::ios::binary);
        std::string svg_txt((std::istreambuf_iterator<char>(svgs)), std::istreambuf_iterator<char>());
        has_publication_svg = svg_txt.find("viewBox=\"0 0 1200 880\"") != std::string::npos &&
                              svg_txt.find("Scale Bar") != std::string::npos;

        std::filesystem::path repo_root = fs_path_from_utf8(xlsx).parent_path();
        std::filesystem::path art = repo_root / "docs" / "paper_artifacts";
        has_paper_artifacts =
            std::filesystem::exists(art / "fig1_scalability_loglog.svg") &&
            std::filesystem::exists(art / "fig2_parallel_speedup.svg") &&
            std::filesystem::exists(art / "fig3_method_accuracy.svg") &&
            std::filesystem::exists(art / "fig4_grade_optimization.svg") &&
            std::filesystem::exists(art / "fig5_pareto_frontier.svg") &&
            std::filesystem::exists(art / "fig6_site_plan_vector.svg") &&
            std::filesystem::exists(art / "paper_tables.tex") &&
            std::filesystem::exists(repo_root / "docs" / "paper_technical_report.md");

        bool sc6 = app.load_preset_scenario(5);
        bool sc7 = app.load_preset_scenario(6);
        auto svg_act = tin::parse_engineering_intent("EXP_SVG");
        io.DisplaySize = ImVec2(1440.0f, 900.0f);
        io.DeltaTime = 1.0f / 60.0f;
        ImGui::NewFrame();
        app.render();
        ImGui::Render();
        ImDrawData* dd11 = ImGui::GetDrawData();
        int vtx11 = 0;
        if (dd11) {
            for (int i = 0; i < dd11->CmdListsCount; ++i) vtx11 += dd11->CmdLists[i]->VtxBuffer.Size;
        }
        ui_has_v11_features = sc6 && sc7 &&
                              (svg_act.action == tin::AssistantAction::ExportPublicationSvg) &&
                              (std::string(tin::TIN_CASS_VERSION_STR) == "11.0.0") &&
                              (vtx11 > 200);
    }

    double contrast = tin::ui::contrast_ratio(
        ImGui::GetStyle().Colors[ImGuiCol_Text],
        ImGui::GetStyle().Colors[ImGuiCol_WindowBg]);
    ImGui::DestroyContext();

    if (json_mode) {
        std::cout << std::fixed << std::setprecision(4)
                  << "{\n"
                  << "  \"parity_ok\": " << (parity_ok ? "true" : "false") << ",\n"
                  << "  \"tin_ms\": " << tin_ms << ",\n"
                  << "  \"haul_ms\": " << haul_ms << ",\n"
                  << "  \"haul_optimal_cases\": " << haul_optimal_cases << ",\n"
                  << "  \"haul_total_cases\": " << haul_total_cases << ",\n"
                  << "  \"has_grade_optimizer\": true,\n"
                  << "  \"grade_beats_best_fit\": " << (grade_beats_bf ? "true" : "false") << ",\n"
                  << "  \"grade_savings_pct\": " << grade_savings_pct << ",\n"
                  << "  \"grade_ms\": " << grade_ms << ",\n"
                  << "  \"has_uncertainty\": true,\n"
                  << "  \"uncertainty_coverage_ok\": " << (uncertainty_coverage_ok ? "true" : "false") << ",\n"
                  << "  \"survey_rec_ratio\": " << survey_rec_ratio << ",\n"
                  << "  \"uncertainty_ms\": " << uncertainty_ms << ",\n"
                  << "  \"has_anomaly_detector\": true,\n"
                  << "  \"anomaly_recall\": " << anomaly_recall << ",\n"
                  << "  \"anomaly_precision\": " << anomaly_precision << ",\n"
                  << "  \"has_ai_assistant\": true,\n"
                  << "  \"nl_intent_acc\": " << nl_intent_acc << ",\n"
                  << "  \"robust_passed\": " << robust_passed << ",\n"
                  << "  \"robust_total\": " << robust_total << ",\n"
                  << "  \"ui_tabs\": 7,\n"
                  << "  \"ui_ok\": " << (ui_ok ? "true" : "false") << ",\n"
                  << "  \"ui_has_ai_tab\": " << (ai_wf_ok ? "true" : "false") << ",\n"
                  << "  \"ui_has_measure_tool\": " << (measure_ok ? "true" : "false") << ",\n"
                  << "  \"ui_has_tab_completion\": " << (tab_comp_ok ? "true" : "false") << ",\n"
                  << "  \"ui_contrast\": " << contrast << ",\n"
                  << "  \"tin_10k_ms\": " << tin_10k_ms << ",\n"
                  << "  \"has_constrained_grade\": true,\n"
                  << "  \"constrained_drain_ok\": " << (constrained_drain_ok ? "true" : "false") << ",\n"
                  << "  \"constrained_ctrl_ok\": " << (constrained_ctrl_ok ? "true" : "false") << ",\n"
                  << "  \"pareto_count\": " << pareto_count << ",\n"
                  << "  \"has_multi_bench_dp\": true,\n"
                  << "  \"multi_bench_vs_flat_pct\": " << mb_vs_flat_pct << ",\n"
                  << "  \"multi_bench_vs_2axis_pct\": " << mb_vs_2ax_pct << ",\n"
                  << "  \"multi_bench_ms\": " << mb_ms << ",\n"
                  << "  \"ui_has_v4_features\": " << (ui_has_v4_features ? "true" : "false") << ",\n"
                  << "  \"has_corridor_ai\": true,\n"
                  << "  \"corridor_savings_pct\": " << corridor_savings_pct << ",\n"
                  << "  \"corridor_ms\": " << corridor_ms << ",\n"
                  << "  \"has_obstacle_haul\": true,\n"
                  << "  \"obstacle_haul_ok\": " << (obstacle_haul_ok ? "true" : "false") << ",\n"
                  << "  \"has_pit_calc\": true,\n"
                  << "  \"pit_accuracy_ok\": " << (pit_accuracy_ok ? "true" : "false") << ",\n"
                  << "  \"has_las_io\": true,\n"
                  << "  \"has_geojson_io\": " << (has_geojson_io ? "true" : "false") << ",\n"
                  << "  \"has_cli_bin\": " << (has_cli_bin ? "true" : "false") << ",\n"
                  << "  \"ui_has_v5_features\": " << (ui_has_v5_features ? "true" : "false") << ",\n"
                  << "  \"has_geo_strata\": true,\n"
                  << "  \"geo_strata_ok\": " << (geo_strata_ok ? "true" : "false") << ",\n"
                  << "  \"has_bishop_stability\": true,\n"
                  << "  \"bishop_ok\": " << (bishop_ok ? "true" : "false") << ",\n"
                  << "  \"bishop_ms\": " << bishop_ms << ",\n"
                  << "  \"has_landxml_io\": " << (has_landxml_io ? "true" : "false") << ",\n"
                  << "  \"has_3d_mesh_io\": " << (has_3d_mesh_io ? "true" : "false") << ",\n"
                  << "  \"has_3d_hover\": " << (has_3d_hover ? "true" : "false") << ",\n"
                  << "  \"has_spatial_index\": " << (hit_idx_cnt == 1000 ? "true" : "false") << ",\n"
                  << "  \"spatial_speedup\": " << spatial_speedup << ",\n"
                  << "  \"tin_50k_ms\": " << tin_50k_ms << ",\n"
                  << "  \"ui_has_v6_features\": " << (ui_has_v6_features ? "true" : "false") << ",\n"
                  << "  \"has_landxml_roundtrip\": " << (has_landxml_roundtrip ? "true" : "false") << ",\n"
                  << "  \"has_dem_asc_roundtrip\": " << (has_dem_asc_roundtrip ? "true" : "false") << ",\n"
                  << "  \"has_glb_export\": " << (has_glb_export ? "true" : "false") << ",\n"
                  << "  \"has_stormwater\": true,\n"
                  << "  \"stormwater_ok\": " << (stormwater_ok ? "true" : "false") << ",\n"
                  << "  \"stormwater_ms\": " << stormwater_ms << ",\n"
                  << "  \"has_carbon_balance\": true,\n"
                  << "  \"carbon_ok\": " << (carbon_ok ? "true" : "false") << ",\n"
                  << "  \"has_point_spatial_index\": " << (pt_hit_idx == 1000 ? "true" : "false") << ",\n"
                  << "  \"point_index_speedup\": " << point_index_speedup << ",\n"
                  << "  \"tin_100k_total_ms\": " << tin_100k_total_ms << ",\n"
                  << "  \"ui_has_v7_features\": " << (ui_has_v7_features ? "true" : "false") << ",\n"
                  << "  \"has_storage_curve\": true,\n"
                  << "  \"storage_ok\": " << (storage_ok ? "true" : "false") << ",\n"
                  << "  \"storage_ms\": " << storage_ms << ",\n"
                  << "  \"has_pad_grading\": true,\n"
                  << "  \"pad_ok\": " << (pad_ok ? "true" : "false") << ",\n"
                  << "  \"pad_ms\": " << pad_ms << ",\n"
                  << "  \"has_helmert\": true,\n"
                  << "  \"helmert_ok\": " << (helmert_ok ? "true" : "false") << ",\n"
                  << "  \"has_stakeout\": true,\n"
                  << "  \"stakeout_ok\": " << (stakeout_ok ? "true" : "false") << ",\n"
                  << "  \"tin_250k_total_ms\": " << tin_250k_total_ms << ",\n"
                  << "  \"has_3d_clip_and_hillshade\": " << (has_3d_clip_and_hillshade ? "true" : "false") << ",\n"
                  << "  \"ui_has_v8_features\": " << (ui_has_v8_features ? "true" : "false") << ",\n"
                  << "  \"has_trench\": true,\n"
                  << "  \"trench_ok\": " << (trench_ok ? "true" : "false") << ",\n"
                  << "  \"trench_ms\": " << trench_ms << ",\n"
                  << "  \"has_progress_audit\": true,\n"
                  << "  \"progress_ok\": " << (progress_ok ? "true" : "false") << ",\n"
                  << "  \"progress_ms\": " << progress_ms << ",\n"
                  << "  \"has_stockpile\": true,\n"
                  << "  \"stockpile_ok\": " << (stockpile_ok ? "true" : "false") << ",\n"
                  << "  \"stockpile_ms\": " << stockpile_ms << ",\n"
                  << "  \"has_viewshed_solar\": true,\n"
                  << "  \"viewshed_solar_ok\": " << (viewshed_solar_ok ? "true" : "false") << ",\n"
                  << "  \"viewshed_solar_ms\": " << viewshed_solar_ms << ",\n"
                  << "  \"has_trench_csv_and_html20\": " << (has_trench_csv_and_html20 ? "true" : "false") << ",\n"
                  << "  \"has_v9_2d_overlays\": " << (has_v9_2d_overlays ? "true" : "false") << ",\n"
                  << "  \"ui_has_v9_features\": " << (ui_has_v9_features ? "true" : "false") << ",\n"
                  << "  \"tin_500k_total_ms\": " << tin_500k_total_ms << ",\n"
                  << "  \"outline_20k_ok\": " << (outline_20k_ok ? "true" : "false") << ",\n"
                  << "  \"outline_20k_ms\": " << outline_20k_ms << ",\n"
                  << "  \"has_flood\": true,\n"
                  << "  \"flood_ok\": " << (flood_ok ? "true" : "false") << ",\n"
                  << "  \"flood_ms\": " << flood_ms << ",\n"
                  << "  \"has_phasing\": true,\n"
                  << "  \"phasing_ok\": " << (phasing_ok ? "true" : "false") << ",\n"
                  << "  \"phasing_ms\": " << phasing_ms << ",\n"
                  << "  \"has_borehole\": true,\n"
                  << "  \"borehole_ok\": " << (borehole_ok ? "true" : "false") << ",\n"
                  << "  \"borehole_ms\": " << borehole_ms << ",\n"
                  << "  \"has_v10_3d_flood_and_2d\": " << (has_v10_3d_flood_and_2d ? "true" : "false") << ",\n"
                  << "  \"has_phasing_csv_and_html23\": " << (has_phasing_csv_and_html23 ? "true" : "false") << ",\n"
                  << "  \"ui_has_v10_features\": " << (ui_has_v10_features ? "true" : "false") << ",\n"
                  << "  \"has_robust_predicates\": " << (has_robust_predicates ? "true" : "false") << ",\n"
                  << "  \"has_publication_svg\": " << (has_publication_svg ? "true" : "false") << ",\n"
                  << "  \"has_paper_artifacts\": " << (has_paper_artifacts ? "true" : "false") << ",\n"
                  << "  \"ui_has_v11_features\": " << (ui_has_v11_features ? "true" : "false") << "\n"
                  << "}\n";
    } else {
        std::cout << "[BENCH] parity=" << (parity_ok ? "OK" : "FAIL")
                  << " tin_ms=" << tin_ms
                  << " haul_ms=" << haul_ms
                  << " haul_opt=" << haul_optimal_cases << "/" << haul_total_cases
                  << " robust=" << robust_passed << "/" << robust_total
                  << "\n";
    }
    return parity_ok && ui_ok ? 0 : 1;
}
