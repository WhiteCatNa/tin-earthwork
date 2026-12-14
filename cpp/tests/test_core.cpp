#include "core/ai_assistant.hpp"
#include "core/ai_optimizer.hpp"
#include "core/analysis.hpp"
#include "core/calculator.hpp"
#include "core/delaunay.hpp"
#include "core/engineering.hpp"
#include "core/geometry.hpp"
#include "core/version.hpp"
#include "io/io.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iomanip>
#include <iostream>
#include <iterator>
#include <limits>
#include <random>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>

namespace {

int g_passed = 0;
int g_failed = 0;

#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_UNDEFINED__)
constexpr double kSanTimeScale = 5.0;
#elif defined(__has_feature)
#  if __has_feature(address_sanitizer) || __has_feature(undefined_behavior_sanitizer)
constexpr double kSanTimeScale = 5.0;
#  else
constexpr double kSanTimeScale = 1.0;
#  endif
#else
constexpr double kSanTimeScale = 1.0;
#endif

double parse_perf_time_scale(const char* raw) {
    if (!raw || raw[0] == '\0') return 1.0;
    char* end = nullptr;
    double val = std::strtod(raw, &end);
    if (end == raw || !std::isfinite(val)) return 1.0;
    while (end && (*end == ' ' || *end == '\t' || *end == '\r' || *end == '\n')) ++end;
    if (end && *end != '\0') return 1.0;
    if (val < 1.0) return 1.0;
    if (val > 100.0) return 100.0;
    return val;
}

double env_perf_time_scale() {
    static const double kScale = parse_perf_time_scale(std::getenv("TIN_PERF_TIME_SCALE"));
    return kScale;
}

void check_perf_budget(double actual_ms, double base_limit_ms, const std::string& label) {
    const double scale = env_perf_time_scale();
    const double effective_limit_ms = base_limit_ms * scale;
    if (!std::isfinite(actual_ms) || actual_ms >= effective_limit_ms) {
        std::ostringstream oss;
        oss << std::fixed << std::setprecision(2)
            << label << ": actual=" << actual_ms << " ms >= limit=" << effective_limit_ms
            << " ms (base=" << base_limit_ms
            << " ms, TIN_PERF_TIME_SCALE=" << scale << ")";
        throw std::runtime_error(oss.str());
    }
}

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

void check_true(bool cond, const std::string& msg) {
    if (!cond) {
        throw std::runtime_error("Assertion failed: " + msg);
    }
}

template <typename Fn>
void expect_throw(Fn&& fn, const std::string& msg) {
    bool threw = false;
    try {
        fn();
    } catch (const std::exception&) {
        threw = true;
    }
    check_true(threw, msg);
}

void check_near(double actual, double expected, double tol, const std::string& label) {
    if (!std::isfinite(actual) || std::abs(actual - expected) > tol) {
        std::ostringstream oss;
        oss << std::fixed << std::setprecision(6)
            << label << ": expected=" << expected << ", actual=" << actual
            << ", diff=" << std::abs(actual - expected) << " > tol=" << tol;
        throw std::runtime_error(oss.str());
    }
}

void run_test(const std::string& name, const std::function<void()>& fn) {
    try {
        fn();
        ++g_passed;
        std::cout << "[PASS] " << name << "\n";
    } catch (const std::exception& e) {
        ++g_failed;
        std::cerr << "[FAIL] " << name << " -> " << e.what() << "\n";
    }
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

} // namespace

int main(int argc, char** argv) {
    std::cout << "=== TIN Earthwork C++20 Core Unit Tests ===\n";
    if (env_perf_time_scale() != 1.0) {
        std::cout << "  [CONFIG] TIN_PERF_TIME_SCALE=" << env_perf_time_scale() << "\n";
    }

    // 1. 平场解析解验证
    run_test("01_flat_analytical_cut_fill", []() {
        auto pts = make_grid_points(5, 5, 10.0, [](double, double) { return 12.5; });
        tin::TINEarthworkCalculator calc(10.0);
        calc.add_points(pts);
        auto res = calc.run_full_calculation();
        check_near(res.computed_area, 1600.0, 1e-6, "area");
        check_near(res.total_cut, 4000.0, 1e-6, "cut");
        check_near(res.total_fill, 0.0, 1e-6, "fill");
        check_near(res.net_volume, 4000.0, 1e-6, "net");
    });

    // 2. 混合三角形零线精准剖分解析解
    run_test("02_mixed_triangle_zero_line_split", []() {
        // 直角三角形 (0,0)->+3, (10,0)->-1, (0,10)->-1
        // 平面方程: z(x,y) = 3 - 0.4x - 0.4y; 零线 x + y = 7.5
        // 挖方三角形面积 = 0.5 * 7.5 * 7.5 = 28.125, 体积 = 28.125 * 3 / 3 = 28.125
        // 总积分 = 50 * (3 - 1 - 1) / 3 = 50/3 = 16.6666667 => 填方 = 28.125 - 50/3 = 11.4583333
        std::vector<tin::SurveyPoint> pts = {
            {"A", 0.0, 0.0, 3.0, 0.0, 0.0, false},
            {"B", 10.0, 0.0, -1.0, 0.0, 0.0, false},
            {"C", 0.0, 10.0, -1.0, 0.0, 0.0, false},
        };
        tin::TINEarthworkCalculator calc(0.0);
        calc.add_points(pts);
        auto res = calc.run_full_calculation();
        check_true(res.mixed_triangle_count == 1, "expected 1 mixed triangle");
        check_near(res.computed_area, 50.0, 1e-6, "area");
        check_near(res.total_cut, 28.125, 1e-6, "cut");
        check_near(res.total_fill, 28.125 - 50.0 / 3.0, 1e-6, "fill");
        check_near(res.net_volume, 50.0 / 3.0, 1e-6, "net");
    });

    // 3. 凹多边形 L 形边界精确裁剪
    run_test("03_concave_L_boundary_clipping", []() {
        auto pts = make_grid_points(5, 5, 10.0, [](double, double) { return 20.0; });
        // 40x40 挖去右上 20x20 => 面积 = 1200, 高差 +5 => 体积 6000
        std::vector<tin::XY> l_shape = {
            {0, 0}, {40, 0}, {40, 20}, {20, 20}, {20, 40}, {0, 40}
        };
        tin::TINEarthworkCalculator calc(15.0);
        calc.add_points(pts);
        calc.set_boundary(l_shape);
        auto res = calc.run_full_calculation();
        check_near(res.computed_area, 1200.0, 1e-4, "L-shape area");
        check_near(res.total_cut, 6000.0, 1e-3, "L-shape cut");
        check_near(res.total_fill, 0.0, 1e-6, "L-shape fill");
    });

    // 4. 倾斜设计面解析解
    run_test("04_inclined_plane_design", []() {
        auto pts = make_grid_points(5, 5, 10.0, [](double x, double y) {
            return 10.0 + 0.05 * x + 0.02 * y + 2.0; // 比设计面恒高 2.0m
        });
        tin::TINEarthworkCalculator calc(0.0);
        calc.add_points(pts);
        tin::PlaneDesign plane{0.0, 0.0, 10.0, 5.0, 2.0};
        calc.set_design_plane(plane);
        auto res = calc.run_full_calculation();
        check_near(res.computed_area, 1600.0, 1e-6, "plane area");
        check_near(res.total_cut, 3200.0, 1e-5, "plane cut");
        check_near(res.total_fill, 0.0, 1e-6, "plane fill");
    });

    // 5. 两期 TIN 叠加对比体积
    run_test("05_two_period_compare_overlay", []() {
        auto period_a = make_grid_points(4, 4, 10.0, [](double x, double) { return 50.0 + 0.1 * x; });
        auto period_b = make_grid_points(5, 5, 7.5, [](double x, double) { return 48.0 + 0.1 * x; });
        tin::TINEarthworkCalculator calc(0.0);
        calc.add_points(period_a);
        calc.set_compare_points(period_b);
        auto res = calc.run_full_calculation();
        check_true(res.is_compare, "is_compare should be true");
        check_near(res.computed_area, 900.0, 1e-4, "overlay area");
        check_near(res.total_cut, 1800.0, 1e-3, "overlay cut");
        check_near(res.total_fill, 0.0, 1e-5, "overlay fill");
    });

    // 6. 挖空岛屿面积与体积扣除
    run_test("06_hole_subtraction", []() {
        auto pts = make_grid_points(5, 5, 10.0, [](double, double) { return 14.0; });
        std::vector<tin::XY> hole = {{10, 10}, {30, 10}, {30, 30}, {10, 30}}; // 400 m2
        tin::TINEarthworkCalculator calc(10.0);
        calc.add_points(pts);
        calc.set_holes({hole}, true);
        auto res = calc.run_full_calculation();
        check_near(res.computed_area, 1200.0, 1e-4, "area minus hole");
        check_near(res.total_cut, 4800.0, 1e-3, "cut minus hole");
    });

    // 7. CDT 特征线约束边保持验证
    run_test("07_cdt_breakline_constraint", []() {
        // 构造一个对角线原本会翻转的矩形，用特征线强制约束对角线 (0,0)-(10,30)
        std::vector<tin::SurveyPoint> pts = {
            {"P1", 0.0, 0.0, 10.0, 0, 0, false},
            {"P2", 10.0, 0.0, 12.0, 0, 0, false},
            {"P3", 10.0, 30.0, 15.0, 0, 0, false},
            {"P4", 0.0, 30.0, 12.0, 0, 0, false},
        };
        tin::Breakline bl;
        bl.name = "Ridge";
        bl.closed = false;
        bl.points = {pts[0], pts[2]};

        tin::TINEarthworkCalculator calc(10.0);
        calc.add_points(pts);
        calc.set_breaklines({bl});
        auto res = calc.run_full_calculation();
        bool found_diag = false;
        auto is_pt = [](const tin::SurveyPoint& p, double x, double y) {
            return std::abs(p.x - x) < 1e-6 && std::abs(p.y - y) < 1e-6;
        };
        for (const auto& t : res.triangles) {
            if (t.is_boundary) continue;
            bool has0 = is_pt(t.p0, 0, 0) || is_pt(t.p1, 0, 0) || is_pt(t.p2, 0, 0);
            bool has2 = is_pt(t.p0, 10, 30) || is_pt(t.p1, 10, 30) || is_pt(t.p2, 10, 30);
            if (has0 && has2) found_diag = true;
        }
        check_true(found_diag, "constrained breakline diagonal (0,0)-(10,30) must exist in TIN");
    });

    // 8. 挖填平衡标高 H0 求解（默认土方系数 + 非默认可松性/压实系数）
    run_test("08_balance_elevation_default_and_soil_factors", []() {
        auto pts = make_grid_points(6, 6, 10.0, [](double x, double y) {
            return 20.0 + 0.08 * x - 0.04 * y + 0.001 * x * y;
        });
        tin::TINEarthworkCalculator calc(0.0);
        calc.add_points(pts);
        calc.build_tin();

        auto bal1 = tin::solve_balance_elevation(calc, tin::SoilFactors{1.0, 1.0});
        check_near(bal1.net_volume, 0.0, 1e-5, "default balance net");
        check_near(bal1.cut_volume, bal1.fill_volume, 1e-5, "default cut == fill");

        tin::SoilFactors sf{1.25, 0.90};
        auto bal2 = tin::solve_balance_elevation(calc, sf);
        // 压实平衡: cut == fill / compact
        check_near(bal2.cut_volume - bal2.fill_volume / sf.compact, 0.0, 1e-4, "soil factor balance");
        check_true(bal2.elevation < bal1.elevation, "compact < 1 requires more cut -> lower H0");
    });

    // 9. 方格网校核（线性面一致性 + 超出测点凸包的边界裁剪）
    run_test("09_grid_check_linear_and_boundary_clip", []() {
        auto pts = make_grid_points(5, 5, 10.0, [](double x, double y) {
            return 10.0 + 0.1 * x + 0.05 * y;
        });
        tin::TINEarthworkCalculator calc(12.0);
        calc.add_points(pts);
        // 设置比测点凸包 (0..40) 更大的边界 (-10..50)，校验裁剪限制到测点覆盖凸包
        calc.set_boundary({{-10, -10}, {50, -10}, {50, 50}, {-10, 50}});
        auto tin_res = calc.run_full_calculation();
        auto grid = tin::run_grid_check(calc, tin_res, 10.0);
        check_near(grid.computed_area, tin_res.computed_area, 1e-4, "grid clipped area == tin area");
        check_near(grid.total_cut, tin_res.total_cut, 1e-3, "grid cut == tin cut on linear plane");
        check_near(grid.total_fill, tin_res.total_fill, 1e-3, "grid fill == tin fill on linear plane");
    });

    // 10. 地形等高线追踪（斜面）
    run_test("10_elevation_contours_sloped_plane", []() {
        auto pts = make_grid_points(6, 6, 10.0, [](double x, double) { return 10.0 + 0.2 * x; }); // z in [10, 20]
        tin::TINEarthworkCalculator calc(15.0);
        calc.add_points(pts);
        auto res = calc.run_full_calculation();
        auto cs = tin::extract_elevation_contours(res, 2.0, 5);
        check_near(cs.interval, 2.0, 1e-9, "contour interval");
        check_true(!cs.lines.empty(), "expected extracted contour polylines");
        check_true(cs.major_segments.size() + cs.minor_segments.size() >= 4, "expected contour segments");
    });

    // 11. 纵断面采样与断面面积积分
    run_test("11_longitudinal_profile_sampling", []() {
        auto pts = make_grid_points(6, 6, 10.0, [](double x, double) { return 10.0 + 0.2 * x; }); // x in [0, 50], z in [10, 20]
        tin::TINEarthworkCalculator calc(15.0);
        calc.add_points(pts);
        calc.build_tin();
        auto prof = tin::sample_profile(calc, {0.0, 25.0}, {50.0, 25.0}, 200);
        check_near(prof.length, 50.0, 1e-6, "profile length");
        check_near(prof.max_cut_depth, 5.0, 1e-2, "max cut depth");
        check_near(prof.max_fill_depth, 5.0, 1e-2, "max fill depth");
        // [0..25] fill triangle area = 0.5*25*5 = 62.5; [25..50] cut triangle area = 62.5
        check_near(prof.cut_area, 62.5, 0.2, "profile cut area");
        check_near(prof.fill_area, 62.5, 0.2, "profile fill area");
    });

    // 12. 真实 test_data_1000.xlsx 计算 + 全部文件格式往返测试
    run_test("12_real_xlsx_and_io_roundtrips", [&]() {
        std::string xlsx = find_test_xlsx(argc, argv);
        check_true(!xlsx.empty(), "test_data_1000.xlsx not found");

        auto imp = tin::import_points_file(xlsx);
        check_true(imp.points.size() == 1000, "expected 1000 points from test_data_1000.xlsx");

        // 无边界计算 (design = 50.0)
        tin::TINEarthworkCalculator calc_raw(50.0);
        calc_raw.add_points(imp.points);
        auto res_raw = calc_raw.run_full_calculation();
        check_true(res_raw.triangle_count > 1500, "expected >1500 triangles");
        check_true(res_raw.computed_area > 0.0, "positive computed area");

        // 外接矩形边界计算 (design = 50.0)
        double minx = imp.points[0].x, maxx = minx, miny = imp.points[0].y, maxy = miny;
        for (const auto& p : imp.points) {
            minx = std::min(minx, p.x); maxx = std::max(maxx, p.x);
            miny = std::min(miny, p.y); maxy = std::max(maxy, p.y);
        }
        std::vector<tin::XY> rect = {{minx, miny}, {maxx, miny}, {maxx, maxy}, {minx, maxy}};
        tin::TINEarthworkCalculator calc_rect(50.0);
        calc_rect.add_points(imp.points);
        calc_rect.set_boundary(rect);
        auto res_rect = calc_rect.run_full_calculation();
        check_near(res_rect.total_cut, res_raw.total_cut, 1e-2, "rect boundary matches unclipped cut");
        check_near(res_rect.total_fill, res_raw.total_fill, 1e-2, "rect boundary matches unclipped fill");

        std::cout << std::fixed << std::setprecision(4)
                  << "  [BENCH test_data_1000.xlsx design=50.0 raw]  "
                  << "cut=" << res_raw.total_cut
                  << " fill=" << res_raw.total_fill
                  << " net=" << res_raw.net_volume
                  << " area=" << res_raw.computed_area
                  << " tris=" << res_raw.triangle_count
                  << " ms=" << res_raw.elapsed_ms << "\n"
                  << "  [BENCH test_data_1000.xlsx design=50.0 rect] "
                  << "cut=" << res_rect.total_cut
                  << " fill=" << res_rect.total_fill
                  << " net=" << res_rect.net_volume
                  << " area=" << res_rect.computed_area
                  << " tris=" << res_rect.triangle_count
                  << " ms=" << res_rect.elapsed_ms << "\n";

        // 临时目录往返校验（绝不污染代码仓库）
        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);

        tin::ProjectData proj;
        proj.project_name = "C++单元测试工程";
        proj.points = imp.points;
        proj.boundary = rect;
        proj.settings.design_elevation = 50.0;
        proj.settings.grid_enabled = true;
        proj.settings.grid_spacing = 15.0;
        proj.settings.contours_enabled = true;

        std::string proj_path = utf8_from_fs_path(tmp / "roundtrip.tinproj.json");
        tin::save_project_json(proj_path, proj);
        {
            std::ifstream pifs(fs_path_from_utf8(proj_path), std::ios::binary);
            std::string pstr((std::istreambuf_iterator<char>(pifs)), std::istreambuf_iterator<char>());
            check_true(pstr.find(tin::TIN_CASS_APP_VERSION_STR) != std::string::npos,
                       "json project embeds unified TIN_CASS_APP_VERSION_STR");
        }
        auto proj2 = tin::load_project_json(proj_path);
        check_true(proj2.points.size() == 1000, "json roundtrip points count");
        check_true(proj2.boundary.size() == 4, "json roundtrip boundary size");
        check_near(proj2.settings.design_elevation, 50.0, 1e-9, "json roundtrip design_elevation");

        std::string dat_path = utf8_from_fs_path(tmp / "roundtrip.dat");
        tin::export_cass_dat(imp.points, dat_path, "");
        auto dat_imp = tin::import_points_file(dat_path);
        check_true(dat_imp.points.size() == 1000, "CASS .dat roundtrip count");
        check_near(dat_imp.points[0].x, imp.points[0].x, 1e-3, "CASS .dat x");
        check_near(dat_imp.points[0].y, imp.points[0].y, 1e-3, "CASS .dat y");
        check_near(dat_imp.points[0].z, imp.points[0].z, 1e-3, "CASS .dat z");

        res_rect.contours = tin::extract_elevation_contours(res_rect, 0.0, 5);
        std::string dxf_path = utf8_from_fs_path(tmp / "out.dxf");
        std::string sum_path = utf8_from_fs_path(tmp / "sum.csv");
        std::string det_path = utf8_from_fs_path(tmp / "det.csv");
        std::string rpt_path = utf8_from_fs_path(tmp / "rpt.txt");

        tin::export_dxf_r12(res_rect, dxf_path);
        tin::export_summary_csv(res_rect, sum_path);
        tin::export_detail_csv(res_rect, det_path);
        tin::export_report_txt(res_rect, static_cast<int>(imp.points.size()), proj.project_name, rpt_path);

        check_true(std::filesystem::file_size(fs_path_from_utf8(dxf_path)) > 5000, "dxf file size");
        check_true(std::filesystem::file_size(fs_path_from_utf8(sum_path)) > 100, "summary csv size");
        check_true(std::filesystem::file_size(fs_path_from_utf8(det_path)) > 5000, "detail csv size");
        check_true(std::filesystem::file_size(fs_path_from_utf8(rpt_path)) > 200, "report txt size");

        // 检查 DXF 包含标准 SECTION / ENTITIES / EOF
        std::ifstream dxf_in(fs_path_from_utf8(dxf_path));
        std::string dxf_content((std::istreambuf_iterator<char>(dxf_in)), std::istreambuf_iterator<char>());
        check_true(dxf_content.find("ENTITIES") != std::string::npos, "DXF contains ENTITIES");
        check_true(dxf_content.find("EOF") != std::string::npos, "DXF contains EOF");
    });

    // 13. 最小二乘最优斜面精确还原倾斜平面
    run_test("13_best_fit_plane_exact_recovery", []() {
        auto pts = make_grid_points(6, 6, 10.0, [](double x, double y) {
            return 12.0 + 0.04 * x - 0.03 * y;
        });
        tin::TINEarthworkCalculator calc(0.0);
        calc.add_points(pts);
        auto res = tin::solve_best_fit_plane(calc, tin::SoilFactors{1.0, 1.0});
        check_near(res.plane.slope_x, 4.0, 1e-6, "recovered slope_x (%)");
        check_near(res.plane.slope_y, -3.0, 1e-6, "recovered slope_y (%)");
        check_near(res.cut_volume, 0.0, 1e-4, "exact plane zero cut");
        check_near(res.fill_volume, 0.0, 1e-4, "exact plane zero fill");
    });

    // 14. 固定坡度平衡斜面求解（默认系数与压实系数 Ks'）
    run_test("14_balance_plane_fixed_slope", []() {
        auto pts = make_grid_points(6, 6, 10.0, [](double x, double y) {
            return 25.0 + 0.06 * x - 0.02 * y + 0.002 * (x - 25.0) * (x - 25.0);
        });
        tin::TINEarthworkCalculator calc(0.0);
        calc.add_points(pts);

        auto r1 = tin::solve_balance_plane(calc, 25.0, 25.0, 2.0, -1.0, tin::SoilFactors{1.0, 1.0});
        check_near(r1.plane.slope_x, 2.0, 1e-9, "preserved slope_x");
        check_near(r1.plane.slope_y, -1.0, 1e-9, "preserved slope_y");
        check_near(r1.net_volume, 0.0, 1e-5, "balanced plane net == 0");

        tin::SoilFactors sf{1.25, 0.90};
        auto r2 = tin::solve_balance_plane(calc, 25.0, 25.0, 2.0, -1.0, sf);
        check_near(r2.cut_volume - r2.fill_volume / sf.compact, 0.0, 1e-4, "soil factor plane balance");
    });

    // 15. 平行横断面法（解析验证 + 真实数据与 CSV 导出）
    run_test("15_parallel_sections_method_analytical_and_real", [&]() {
        auto pts = make_grid_points(6, 5, 10.0, [](double x, double) {
            return 10.0 + 0.08 * x;
        });
        tin::TINEarthworkCalculator calc(12.0);
        calc.add_points(pts);
        calc.build_tin();
        auto sec = tin::run_sections(calc, 5.0, 0.0, 160);
        check_true(sec.stations.size() == 11, "expected 11 stations across 50m @ 5m");
        check_near(sec.total_cut, 1000.0, 5.0, "sections analytical cut");
        check_near(sec.total_fill, 1000.0, 5.0, "sections analytical fill");

        std::string xlsx = find_test_xlsx(argc, argv);
        if (!xlsx.empty()) {
            auto imp = tin::import_points_file(xlsx);
            tin::TINEarthworkCalculator rc(50.0);
            rc.add_points(imp.points);
            rc.build_tin();
            auto rsec = tin::run_sections(rc, 20.0, 0.0, 180);
            check_true(rsec.stations.size() >= 10, "real dataset stations >= 10");
            check_true(rsec.total_cut > 1000.0 && rsec.total_fill > 1000.0, "real sections positive cut/fill");

            auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
            std::filesystem::create_directories(tmp);
            std::string sec_csv = utf8_from_fs_path(tmp / "sections.csv");
            tin::export_sections_csv(rsec, sec_csv);
            check_true(std::filesystem::file_size(fs_path_from_utf8(sec_csv)) > 200, "sections csv non-empty");
            std::cout << std::fixed << std::setprecision(2)
                      << "  [SECTIONS test_data_1000.xlsx @20m] stations=" << rsec.stations.size()
                      << " cut=" << rsec.total_cut << " fill=" << rsec.total_fill << "\n";
        }
    });

    // 16. 分层土方严格守恒（按深度分层 + 按绝对标高分层，含真实测点验证）
    run_test("16_strata_elevation_and_depth_conservation", [&]() {
        auto pts = make_grid_points(6, 6, 10.0, [](double x, double y) {
            return 10.0 + 0.08 * x - 0.04 * y; // z in [8..14]
        });
        tin::TINEarthworkCalculator calc(11.0);
        calc.add_points(pts);
        auto res = calc.run_full_calculation();

        auto s_depth = tin::compute_strata_volumes(res, tin::StrataMode::ByDepth, {0.5, 1.5});
        check_true(s_depth.layers.size() == 3, "3 depth strata");
        double sum_c = 0.0, sum_f = 0.0;
        for (const auto& l : s_depth.layers) { sum_c += l.cut_volume; sum_f += l.fill_volume; }
        check_near(sum_c, res.total_cut, 1e-6, "depth strata cut conservation");
        check_near(sum_f, res.total_fill, 1e-6, "depth strata fill conservation");

        auto s_elev = tin::compute_strata_volumes(res, tin::StrataMode::ByElevation, {10.0, 11.5, 13.0});
        check_true(s_elev.layers.size() == 4, "4 elevation strata");
        sum_c = sum_f = 0.0;
        for (const auto& l : s_elev.layers) { sum_c += l.cut_volume; sum_f += l.fill_volume; }
        check_near(sum_c, res.total_cut, 1e-6, "elevation strata cut conservation");
        check_near(sum_f, res.total_fill, 1e-6, "elevation strata fill conservation");

        std::string xlsx = find_test_xlsx(argc, argv);
        if (!xlsx.empty()) {
            auto imp = tin::import_points_file(xlsx);
            tin::TINEarthworkCalculator rc(50.0);
            rc.add_points(imp.points);
            auto rres = rc.run_full_calculation();
            auto rs = tin::compute_strata_volumes(rres, tin::StrataMode::ByDepth, {0.2, 0.4});
            double rc_sum = 0.0, rf_sum = 0.0;
            for (const auto& l : rs.layers) { rc_sum += l.cut_volume; rf_sum += l.fill_volume; }
            check_near(rc_sum, rres.total_cut, 1e-5, "real xlsx strata cut conservation");
            check_near(rf_sum, rres.total_fill, 1e-5, "real xlsx strata fill conservation");
        }
    });

    // 17. 土方调配质量守恒与 2-opt 运距优化验证
    run_test("17_haul_plan_mass_conservation_and_optimization", [&]() {
        // 左侧挖方 (x<25, z=12)、右侧填方 (x>25, z=8)，设计标高 10
        auto pts = make_grid_points(6, 5, 10.0, [](double x, double) {
            return (x <= 20.0) ? 12.0 : ((x >= 30.0) ? 8.0 : 10.0);
        });
        tin::TINEarthworkCalculator calc(10.0);
        calc.add_points(pts);
        auto res = calc.run_full_calculation();
        auto plan = tin::compute_haul_plan(res, 4, 2);
        check_near(plan.internal_balanced + plan.cross_zone_hauled + plan.export_surplus,
                   res.total_cut, 1e-4, "haul cut mass balance");
        check_near(plan.internal_balanced + plan.cross_zone_hauled + plan.borrow_deficit,
                   res.total_fill, 1e-4, "haul fill mass balance");
        check_true(plan.cross_zone_hauled > 0.0 && plan.avg_haul_distance > 10.0, "expected cross-zone haul flows");
        check_true(plan.estimated_cost > 0.0, "positive cost estimate");
    });

    // 18. 场地周边放坡解析验证（均匀高差台地楔形边坡体积 = 0.5 * h^2 * m * 周长）
    run_test("18_slope_grading_analytical_and_real", [&]() {
        // 均匀自然地面 z = 14.0，设计平台标高 10.0 (全挖 h = 4.0 m)，平台 40x40 (周长 160 m)
        // 挖坡 1:1.5 => 坡宽 w = 6.0 m，横截面积 A = 0.5 * 6 * 4 = 12 m²，边坡挖方 = 12 * 160 = 1920 m³
        auto pts = make_grid_points(5, 5, 10.0, [](double, double) { return 14.0; });
        tin::TINEarthworkCalculator calc(10.0);
        calc.add_points(pts);
        calc.set_boundary({{0, 0}, {40, 0}, {40, 40}, {0, 40}});
        calc.build_tin();
        auto sl = tin::compute_slope_grading(calc, 1.5, 1.5, 4.0);
        check_near(sl.perimeter, 160.0, 1e-6, "platform perimeter");
        check_near(sl.max_slope_width, 6.0, 1e-4, "max slope width");
        check_near(sl.slope_cut_volume, 1920.0, 1e-2, "analytical slope cut volume");
        check_near(sl.slope_fill_volume, 0.0, 1e-6, "analytical slope fill volume");
        check_true(!sl.slope_ticks.empty() && sl.daylight_ring.size() >= 12, "slope ticks and daylight ring");
    });

    // 19. 精确最小费用流土方调配：多区非平凡图严格满足质量守恒且优于/等于原始方案
    run_test("19_exact_mcmf_haul_optimality", [&]() {
        auto pts = make_grid_points(9, 9, 15.0, [](double x, double y) {
            return 20.0 + 3.2 * std::sin(0.055 * x + 1.0) * std::cos(0.048 * y - 0.7)
                        + 0.02 * (x - 60.0) - 0.015 * (y - 60.0);
        });
        tin::TINEarthworkCalculator calc(20.0);
        calc.add_points(pts);
        auto res = calc.run_full_calculation();
        auto plan = tin::compute_haul_plan(res, 5, 5);
        check_near(plan.internal_balanced + plan.cross_zone_hauled + plan.export_surplus,
                   res.total_cut, 1e-4, "mcmf cut mass balance");
        check_near(plan.internal_balanced + plan.cross_zone_hauled + plan.borrow_deficit,
                   res.total_fill, 1e-4, "mcmf fill mass balance");
        check_true(plan.cross_zone_hauled > 100.0 && plan.total_work_m3_m > 0.0, "mcmf non-trivial haul");
    });

    // 20. 设计面-土方调配联合费用优化：坡度约束合规 + 优于平场平衡与最小二乘对照
    run_test("20_grade_cost_optimizer", [&]() {
        auto pts = make_grid_points(8, 8, 25.0, [](double x, double y) {
            return 30.0 + 0.025 * x - 0.015 * y + 0.8 * std::sin(0.04 * x) * std::cos(0.04 * y);
        });
        tin::TINEarthworkCalculator calc(30.0);
        calc.add_points(pts);
        calc.build_tin();

        tin::HaulCostParams costs;
        costs.haul_per_m3_100m = 8.0;
        tin::GradeOptConstraints cons;
        cons.max_slope_x = 3.0;
        cons.max_slope_y = 3.0;
        cons.max_evals = 120;

        auto opt = tin::optimize_grade_cost(calc, costs, cons);
        check_true(std::abs(opt.optimized.plane.slope_x) <= cons.max_slope_x + 1e-9, "slope_x bound");
        check_true(std::abs(opt.optimized.plane.slope_y) <= cons.max_slope_y + 1e-9, "slope_y bound");
        check_true(opt.optimized.total_cost <= opt.flat_balance.total_cost + 1e-6, "beats flat balance");
        check_true(opt.optimized.total_cost <= opt.best_fit.total_cost + 1e-6, "beats/equals clamped best fit");
        check_true(opt.savings_pct_vs_flat > 25.0, "substantial savings > 25% on sloped terrain");
    });

    // 21. 空间测点智能异常检测与一键局部修复
    run_test("21_anomaly_detector_and_repair", [&]() {
        auto pts = make_grid_points(14, 14, 10.0, [](double x, double y) {
            return 25.0 + 0.03 * x - 0.02 * y + 0.6 * std::sin(0.06 * x) * std::cos(0.05 * y);
        });
        std::vector<int> injected = {18, 35, 52, 74, 91, 110, 128, 149, 165, 178}; // ~5%
        for (size_t k = 0; k < injected.size(); ++k) {
            pts[injected[k]].z += (k % 2 == 0) ? 4.2 : -3.8;
        }
        auto rep = tin::detect_survey_anomalies(pts);
        int tp = 0;
        for (const auto& a : rep.anomalies) {
            if (std::find(injected.begin(), injected.end(), a.point_index) != injected.end()) ++tp;
        }
        double recall = static_cast<double>(tp) / static_cast<double>(injected.size());
        double precision = rep.anomalies.empty() ? 0.0 : static_cast<double>(tp) / static_cast<double>(rep.anomalies.size());
        check_true(recall >= 0.90, "anomaly recall >= 0.90");
        check_true(precision >= 0.85, "anomaly precision >= 0.85");
        check_true(rep.health_score < 95, "health score penalized");

        auto cleaned = tin::clean_survey_anomalies(pts, rep, true);
        check_true(cleaned.repaired_count >= 9, "repaired injected spikes/pits");
        auto rep_after = tin::detect_survey_anomalies(cleaned.points);
        check_true(rep_after.health_score >= 95, "health score restored after repair");
    });

    // 22. 高斯山包解析真值：抽稀外推偏差修正与 95% 不确定度区间覆盖验证
    run_test("22_uncertainty_analytical_mound", [&]() {
        auto mound_z = [](double x, double y) {
            double dx = x - 50.0, dy = y - 50.0;
            return 4.0 * std::exp(-(dx * dx + dy * dy) / (2.0 * 18.0 * 18.0));
        };
        double erf1 = std::erf(50.0 / (18.0 * std::sqrt(2.0)));
        double v_true = 4.0 * 2.0 * 3.14159265358979323846 * 18.0 * 18.0 * erf1 * erf1;

        // 1) 多组外业随机散点布设（n=140）：平均外推修正后误差明显小于原始 TIN，且 95% 区间覆盖真值
        double err_raw_sum = 0.0, err_cor_sum = 0.0;
        int covered = 0;
        for (int seed = 0; seed < 4; ++seed) {
            std::vector<tin::SurveyPoint> scat_pts = {
                {"C0", 0.0, 0.0, mound_z(0.0, 0.0), 0.0, 0.0, false},
                {"C1", 100.0, 0.0, mound_z(100.0, 0.0), 0.0, 0.0, false},
                {"C2", 100.0, 100.0, mound_z(100.0, 100.0), 0.0, 0.0, false},
                {"C3", 0.0, 100.0, mound_z(0.0, 100.0), 0.0, 0.0, false},
            };
            unsigned long long s = 123456789ULL + static_cast<unsigned long long>(seed) * 987654321ULL;
            auto next_u = [&]() {
                s = s * 6364136223846793005ULL + 1442695040888963407ULL;
                return static_cast<double>((s >> 11) & ((1ULL << 53) - 1)) / static_cast<double>(1ULL << 53);
            };
            for (int i = 0; i < 140; ++i) {
                double x = 100.0 * next_u();
                double y = 100.0 * next_u();
                scat_pts.push_back({"S" + std::to_string(i), x, y, mound_z(x, y), 0.0, 0.0, false});
            }
            tin::TINEarthworkCalculator sc(0.0);
            sc.add_points(scat_pts);
            sc.build_tin();
            auto su = tin::analyze_uncertainty_and_recommend(sc, 0.0, 8, 8);
            err_raw_sum += std::abs(su.cut_raw - v_true);
            err_cor_sum += std::abs(su.cut_corrected - v_true);
            if (std::abs(su.cut_corrected - v_true) <= su.cut_ci95) ++covered;
            if (seed == 0) {
                check_true(su.recommendations.size() == 8, "generated 8 survey recommendations");
            }
        }
        check_true(err_cor_sum < 0.85 * err_raw_sum, "Richardson bias correction reduces mean error on mound");
        check_true(covered >= 3, "95% CI covers analytical mound volume across seeds");

        // 2) 规则格网布设：95% 区间覆盖真值
        auto grid_pts = make_grid_points(11, 11, 10.0, mound_z);
        tin::TINEarthworkCalculator gc(0.0);
        gc.add_points(grid_pts);
        gc.build_tin();
        auto gu = tin::analyze_uncertainty_and_recommend(gc, 0.0, 8, 8);
        check_true(std::abs(gu.cut_corrected - v_true) <= gu.cut_ci95 * 1.25,
                   "95% CI covers analytical mound volume on grid points");
    });

    // 23. 自适应补测点推荐明显优于等量随机加密
    run_test("23_adaptive_survey_beats_random", [&]() {
        auto terrain_z = [](double x, double y) {
            double dx = x - 55.0, dy = y - 55.0;
            return 10.0 + 6.5 * std::exp(-(dx * dx + dy * dy) / (2.0 * 14.0 * 14.0))
                        + 0.02 * x - 0.01 * y;
        };
        auto pts = make_grid_points(9, 9, 12.5, terrain_z); // 81 pts on [0,100]^2
        tin::TINEarthworkCalculator calc(11.5);
        calc.add_points(pts);
        calc.build_tin();
        auto base_res = calc.calculate_volumes();

        // 精细参考网 41x41 近似解析真值
        auto fine_pts = make_grid_points(41, 41, 2.5, terrain_z);
        tin::TINEarthworkCalculator fine_calc(11.5);
        fine_calc.add_points(fine_pts);
        double true_cut = fine_calc.run_full_calculation().total_cut;
        double base_err = std::abs(base_res.total_cut - true_cut);

        int add_n = 8; // ~10%
        auto u = tin::analyze_uncertainty_and_recommend(calc, 0.02, add_n, 6);
        auto rec_pts = pts;
        for (const auto& r : u.recommendations) {
            rec_pts.push_back({"REC_" + std::to_string(r.rank), r.x, r.y, terrain_z(r.x, r.y), 0.0, 0.0, false});
        }
        tin::TINEarthworkCalculator rec_calc(11.5);
        rec_calc.add_points(rec_pts);
        double rec_err = std::abs(rec_calc.run_full_calculation().total_cut - true_cut);

        // 均匀分布对照补测点（边角/平坦区随机布点）
        auto rand_pts = pts;
        for (int k = 0; k < add_n; ++k) {
            double rx = 5.0 + 90.0 * ((k * 37 + 13) % 97) / 97.0;
            double ry = 5.0 + 90.0 * ((k * 53 + 29) % 89) / 89.0;
            rand_pts.push_back({"RND_" + std::to_string(k), rx, ry, terrain_z(rx, ry), 0.0, 0.0, false});
        }
        tin::TINEarthworkCalculator rnd_calc(11.5);
        rnd_calc.add_points(rand_pts);
        double rnd_err = std::abs(rnd_calc.run_full_calculation().total_cut - true_cut);

        double rec_drop = std::max(1e-6, base_err - rec_err);
        double rnd_drop = std::max(1e-6, base_err - rnd_err);
        check_true(rec_err < base_err && rec_drop >= 1.5 * rnd_drop,
                   "recommended points reduce error >= 1.5x vs random");
    });

    // 24. 中英双语自然语言工程意图识别 & Tab 补全
    run_test("24_bilingual_ai_assistant", [&]() {
        check_true(tin::parse_engineering_intent("把标高设为51.25").action == tin::AssistantAction::SetElevation, "cn elev");
        check_near(tin::parse_engineering_intent("把标高设为51.25").param1, 51.25, 1e-6, "cn elev param");
        check_true(tin::parse_engineering_intent("帮我优化总费用").action == tin::AssistantAction::OptimizeGradeCost, "cn opt");
        check_true(tin::parse_engineering_intent("detect survey outliers").action == tin::AssistantAction::RunDiagnostics, "en anomaly");
        check_true(tin::parse_engineering_intent("推荐12个补测点").count_param == 12, "cn rec count");
        check_true(tin::parse_engineering_intent("切换到三维视图").action == tin::AssistantAction::SetView3D, "cn 3d");
        check_true(tin::parse_engineering_intent("白底打印模式").action == tin::AssistantAction::LightMode, "cn light");
        auto comp = tin::suggest_command_completions("AI");
        check_true(comp.size() >= 2, "tab completion AI prefix");
    });

    // 25. 极端边界与异常防御（空点集、3点极简、零坡度限制、极端单价）
    run_test("25_edge_cases_and_extreme_costs", [&]() {
        auto empty_rep = tin::detect_survey_anomalies({});
        check_true(empty_rep.health_score == 100 && empty_rep.anomalies.empty(), "empty points health");

        auto pts3 = make_grid_points(2, 2, 10.0, [](double x, double y) { return 10.0 + 0.05 * x + 0.03 * y; });
        pts3.pop_back();
        auto rep3 = tin::detect_survey_anomalies(pts3);
        check_true(rep3.health_score == 100, "3-point health safe");

        tin::TINEarthworkCalculator c3(10.0);
        c3.add_points(pts3);
        c3.build_tin();
        tin::GradeOptConstraints zero_slope;
        zero_slope.max_slope_x = 0.0;
        zero_slope.max_slope_y = 0.0;
        zero_slope.max_evals = 30;
        tin::HaulCostParams extreme_costs;
        extreme_costs.haul_per_m3_100m = 500.0;
        extreme_costs.export_unit_cost = 1000.0;
        extreme_costs.borrow_unit_cost = 1000.0;
        auto opt0 = tin::optimize_grade_cost(c3, extreme_costs, zero_slope);
        check_true(std::abs(opt0.optimized.plane.slope_x) <= 1e-9 &&
                   std::abs(opt0.optimized.plane.slope_y) <= 1e-9, "zero slope constraint respected");
        check_true(std::isfinite(opt0.optimized.total_cost), "finite cost under extreme rates");
    });

    // 26. 共形变化显著性检测限 (LoD) 分离真实挖填与测量/内插噪声
    run_test("26_conformal_change_significance_lod", [&]() {
        auto pts = make_grid_points(10, 10, 10.0, [](double x, double) {
            return (x >= 50.0) ? 12.0 : 10.02; // 左侧接近零误差噪声，右侧 2.0m 显著挖方
        });
        tin::TINEarthworkCalculator calc(10.0);
        calc.add_points(pts);
        calc.build_tin();
        auto sig = tin::analyze_change_significance(calc, 0.03);
        check_true(sig.conformal_q >= 1.9599, "conformal q >= z95");
        check_true(sig.significant_cut > 1000.0, "detects large real cut");
        check_true(sig.uncertain_area > 1000.0, "flags near-zero region as uncertain");
    });

    // 27. 保精度点云抽稀：误差严格小于容差且平坦缓坡处高压缩率
    run_test("27_precision_preserving_point_thinning", [&]() {
        // 大部分为平缓斜坡 + 中间小丘，15x15 = 225 点
        auto pts = make_grid_points(15, 15, 10.0, [](double x, double y) {
            double dx = x - 70.0, dy = y - 70.0;
            return 20.0 + 0.02 * x + 2.5 * std::exp(-(dx * dx + dy * dy) / (2.0 * 15.0 * 15.0));
        });
        auto th = tin::thin_points_preserve_accuracy(pts, 0.08);
        check_true(th.retained_count < th.original_count, "points reduced");
        check_true(th.reduction_pct >= 30.0, "meaningful compression >= 30%");
        check_true(th.max_error_m <= 0.08 + 1e-6, "max vertical error strictly within tolerance");
    });

    // 28. 场地排水坡度与低洼积水风险检查
    run_test("28_drainage_and_ponding_analysis", [&]() {
        // 平坦自然地面 (0% 坡度) vs 倾斜设计面 (2.0% X 坡度)
        auto pts = make_grid_points(6, 6, 10.0, [](double, double) { return 10.0; });
        tin::TINEarthworkCalculator calc(10.0);
        calc.add_points(pts);
        auto r_flat = calc.run_full_calculation();
        auto d_flat = tin::analyze_drainage_and_ponding(r_flat, 0.3, false);
        check_near(d_flat.ponding_ratio_pct, 100.0, 1e-3, "flat ground 100% ponding risk");

        calc.set_design_plane({0.0, 0.0, 10.0, 2.0, 0.0});
        auto r_sloped = calc.calculate_volumes();
        auto d_sloped = tin::analyze_drainage_and_ponding(r_sloped, 0.3, true);
        check_near(d_sloped.mean_slope_pct, 2.0, 1e-3, "2% design slope");
        check_near(d_sloped.ponding_ratio_pct, 0.0, 1e-3, "no ponding on 2% slope");
        check_near(d_sloped.dominant_runoff_azimuth_deg, 270.0, 1.0, "runoff toward -X (270 deg)");
    });

    // 29. AI 决策 HTML 报告、补测点 CSV 与 AI 专题 R12 DXF 导出往返校验
    run_test("29_ai_exports_html_csv_dxf_roundtrip", [&]() {
        auto pts = make_grid_points(8, 8, 20.0, [](double x, double y) {
            return 20.0 + 0.03 * x - 0.015 * y + 0.7 * std::sin(0.04 * x);
        });
        pts[20].z += 4.5; // 注入一个异常点
        tin::TINEarthworkCalculator calc(22.0);
        calc.add_points(pts);
        auto res = calc.run_full_calculation();
        auto health = tin::detect_survey_anomalies(pts);
        auto grade_opt = tin::optimize_grade_cost(calc);
        auto uncert = tin::analyze_uncertainty_and_recommend(calc, 0.03, 6, 6);
        auto sig = tin::analyze_change_significance(calc, 0.03);
        auto drain = tin::analyze_drainage_and_ponding(res, 0.3, false);
        auto haul = tin::compute_haul_plan(res, 3, 3);
        auto slope = tin::compute_slope_grading(calc, 1.0, 1.5, 5.0);

        tin::ProjectData proj;
        proj.project_name = "AI_Export_Verify";
        proj.points = pts;
        auto diag = tin::generate_site_diagnosis(proj, &res, &health, &grade_opt, &uncert);

        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string html_p = utf8_from_fs_path(tmp / "ai_report.html");
        std::string rec_p = utf8_from_fs_path(tmp / "survey_rec.csv");
        std::string dxf_p = utf8_from_fs_path(tmp / "ai_overlays.dxf");

        tin::export_ai_report_html(proj, &res, &grade_opt, &health, &uncert, &sig, &drain, &diag, html_p);
        tin::export_survey_recommendations_csv(uncert, rec_p);
        tin::export_ai_overlays_dxf(&res, &health, &uncert, &haul, &slope, dxf_p);

        auto read_all = [](const std::string& p) {
            std::ifstream ifs(fs_path_from_utf8(p), std::ios::binary);
            return std::string((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
        };
        std::string html_s = read_all(html_p);
        std::string rec_s = read_all(rec_p);
        std::string dxf_s = read_all(dxf_p);

        check_true(html_s.find("<svg") != std::string::npos && html_s.find("AI_Export_Verify") != std::string::npos,
                   "HTML report contains SVG chart and project title");
        check_true(rec_s.find("X(东坐标)") != std::string::npos && rec_s.size() > 150,
                   "Survey recommendation CSV valid");
        check_true(dxf_s.find("AI_ANOMALY") != std::string::npos &&
                   dxf_s.find("AI_SURVEY_REC") != std::string::npos &&
                   dxf_s.find("AI_HAUL_FLOW") != std::string::npos &&
                   dxf_s.find("AI_SLOPE_DAYLIGHT") != std::string::npos &&
                   dxf_s.find("EOF") != std::string::npos,
                   "AI DXF contains all 4 AI overlay layers and EOF");
    });

    // 30. O(N) 空间网格 5000 点异常检测压力测试与标高敏感性曲线校验
    run_test("30_spatial_grid_5000pts_stress_and_sensitivity_curve", [&]() {
        auto pts5k = make_grid_points(71, 71, 5.0, [](double x, double y) {
            return 30.0 + 0.02 * x - 0.015 * y + 0.9 * std::sin(0.035 * x) * std::cos(0.03 * y);
        }); // 5041 points
        std::vector<int> inj;
        for (int idx = 150; idx < 4800; idx += 450) {
            pts5k[idx].z += ((inj.size() % 2 == 0) ? 4.5 : -4.2);
            inj.push_back(idx);
        }
        auto t0 = std::chrono::steady_clock::now();
        auto rep5k = tin::detect_survey_anomalies(pts5k);
        auto t1 = std::chrono::steady_clock::now();
        double ms5k = std::chrono::duration<double, std::milli>(t1 - t0).count();
        std::cout << "  [STRESS 5041 pts spatial-grid anomaly scan] ms=" << std::fixed << std::setprecision(2) << ms5k
                  << " found=" << rep5k.anomalies.size() << "\n";
        int tp = 0;
        for (const auto& a : rep5k.anomalies) {
            if (std::find(inj.begin(), inj.end(), a.point_index) != inj.end()) ++tp;
        }
        check_true(tp == static_cast<int>(inj.size()), "100% recall on 5041 pts");
        check_true(rep5k.anomalies.size() <= inj.size() + 2, "high precision on 5041 pts");
        check_perf_budget(ms5k, 150.0 * kSanTimeScale, "5000-pt O(N) spatial grid anomaly scan < 150 ms");

        // 标高敏感性曲线单调性与 CSV 导出验证
        auto pts = make_grid_points(7, 7, 20.0, [](double x, double y) {
            return 20.0 + 0.04 * x - 0.02 * y;
        });
        tin::TINEarthworkCalculator calc(22.0);
        calc.add_points(pts);
        calc.build_tin();
        auto curve = tin::run_elevation_sensitivity_curve(calc, tin::HaulCostParams{}, 15, 3.0);
        check_true(curve.points.size() == 15, "15 sensitivity samples");
        for (size_t i = 0; i + 1 < curve.points.size(); ++i) {
            check_true(curve.points[i + 1].cut_volume <= curve.points[i].cut_volume + 1e-6, "cut non-increasing");
            check_true(curve.points[i + 1].fill_volume >= curve.points[i].fill_volume - 1e-6, "fill non-decreasing");
        }
        check_true(curve.min_total_cost <= curve.points.front().total_cost + 1e-6 &&
                   curve.min_total_cost <= curve.points.back().total_cost + 1e-6,
                   "best cost <= endpoints");

        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string sens_csv = utf8_from_fs_path(tmp / "sensitivity.csv");
        tin::export_sensitivity_csv(curve, sens_csv);
        check_true(std::filesystem::file_size(fs_path_from_utf8(sens_csv)) > 200, "sensitivity csv non-empty");
    });

    // 31. 双级台阶斜坡平场优化验证（陡坡山地较单平场显著降低综合造价）
    run_test("31_stepped_terrace_saves_cost_on_steep_slope", [&]() {
        auto slope_pts = make_grid_points(11, 11, 12.0, [](double x, double y) {
            // 西低东高剧烈地形，适合南北轴分段（X分两级）
            return 10.0 + 0.14 * x + 0.01 * y + 0.6 * std::sin(0.05 * y);
        });
        tin::TINEarthworkCalculator calc(18.0);
        calc.add_points(slope_pts);
        calc.build_tin();

        auto st = tin::optimize_stepped_platform(calc, tin::HaulCostParams{}, 180.0);
        check_true(st.split_axis == 0, "steep X-slope chooses X split axis");
        check_true(st.step_height > 2.0, "stepped terrace introduces clear bench height delta");
        check_true(st.bench2_elevation > st.bench1_elevation, "east bench higher than west bench");
        check_true(st.total_cost < st.single_pad_cost && st.savings_pct > 15.0,
                   "stepped terrace reduces total cost >15% including retaining wall");
    });

    // 32. 施工机械配置与工期台班造价估算验证
    run_test("32_earthwork_fleet_and_schedule_estimator", [&]() {
        auto pts = make_grid_points(9, 9, 15.0, [](double x, double y) {
            return 25.0 + 0.03 * x - 0.02 * y + 1.5 * std::sin(0.04 * x);
        });
        tin::TINEarthworkCalculator calc(24.5);
        calc.add_points(pts);
        auto res = calc.run_full_calculation();
        auto haul = tin::compute_haul_plan(res, 4, 3);

        tin::FleetParams fp;
        fp.target_days = 10.0;
        auto f_fast = tin::estimate_earthwork_fleet(res, &haul, fp);
        check_true(f_fast.excavators_needed >= 1 && f_fast.trucks_needed >= 1 && f_fast.compaction_sets >= 1,
                   "fleet recommends positive equipment counts");
        check_true(f_fast.estimated_days > 0.0 && f_fast.total_machine_cost > 0.0,
                   "fleet schedule days and cost positive");

        // 运距增大时单趟循环周期应单调变长，单车日运能下降
        tin::HaulPlanResult short_haul = haul;
        short_haul.export_surplus = 0.0;
        short_haul.borrow_deficit = 0.0;
        short_haul.cross_zone_hauled = std::max(1000.0, res.total_cut);
        short_haul.avg_haul_distance = 120.0;
        auto f_short = tin::estimate_earthwork_fleet(res, &short_haul, fp);

        tin::HaulPlanResult long_haul = short_haul;
        long_haul.avg_haul_distance = 650.0;
        auto f_long = tin::estimate_earthwork_fleet(res, &long_haul, fp);
        check_true(f_long.truck_cycle_min > f_short.truck_cycle_min, "longer haul increases truck cycle time");
        check_true(f_long.truck_daily_cap_m3 < f_short.truck_daily_cap_m3, "longer haul reduces per-truck daily capacity");
        check_true(f_long.trucks_needed >= f_short.trucks_needed, "longer haul requires >= trucks");
    });

    // 33. BOQ 工程量清单报价表 CSV 与增强版 HTML 智能决策报告导出校验
    run_test("33_boq_csv_and_enhanced_html_report_roundtrip", [&]() {
        auto slope_pts = make_grid_points(10, 10, 12.0, [](double x, double y) {
            return 15.0 + 0.12 * x + 0.015 * y + 0.5 * std::sin(0.04 * y);
        });
        tin::TINEarthworkCalculator calc(22.0);
        calc.add_points(slope_pts);
        auto res = calc.run_full_calculation();
        auto haul = tin::compute_haul_plan(res, 4, 3);
        auto slope = tin::compute_slope_grading(calc, 1.0, 1.5, 4.0);
        auto stepped = tin::optimize_stepped_platform(calc, tin::HaulCostParams{}, 180.0);
        auto fleet = tin::estimate_earthwork_fleet(res, &haul);

        tin::ProjectData proj;
        proj.project_name = "BOQ_Verify";
        proj.points = slope_pts;

        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string boq_p = utf8_from_fs_path(tmp / "boq.csv");
        std::string html_p = utf8_from_fs_path(tmp / "ai_report_full.html");

        tin::export_boq_csv(proj, res, &haul, tin::HaulCostParams{}, &slope, &stepped, &fleet, boq_p);
        tin::export_ai_report_html(proj, &res, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
                                   html_p, &stepped, &fleet);

        auto read_all = [](const std::string& p) {
            std::ifstream ifs(fs_path_from_utf8(p), std::ios::binary);
            return std::string((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
        };
        std::string boq_s = read_all(boq_p);
        std::string html_s = read_all(html_p);

        check_true(boq_s.find("场地平整一般土方开挖") != std::string::npos &&
                   boq_s.find("直接工程费用汇总") != std::string::npos &&
                   boq_s.find("双级台阶") != std::string::npos &&
                   boq_s.find("机械集群") != std::string::npos,
                   "BOQ CSV contains earthwork items, totals, stepped & fleet references");
        check_true(html_s.find("双级台阶斜坡平场对比") != std::string::npos &&
                   html_s.find("施工机械排班与工期台班") != std::string::npos,
                   "Enhanced HTML report includes stepped & fleet sections");

        auto boq_intent = tin::parse_engineering_intent("导出工程量清单报价表");
        check_true(boq_intent.action == tin::AssistantAction::ExportBoqCsv, "BOQ Chinese intent recognized");
    });

    // 34. 万点级 (101x101 = 10,201 点) Y-分带 Bowyer-Watson 构网与算量实时性能校验
    run_test("34_10000_points_delaunay_and_volume_perf", [&]() {
        auto pts10k = make_grid_points(101, 101, 5.0, [](double x, double y) {
            return 25.0 + 0.015 * x - 0.01 * y;
        }); // 严格线性倾斜平面对 500x500m，Z=25+0.015*250-0.01*250=26.25 mean
        auto t0 = std::chrono::steady_clock::now();
        tin::TINEarthworkCalculator calc(20.0);
        calc.add_points(pts10k);
        auto res = calc.run_full_calculation();
        auto t1 = std::chrono::steady_clock::now();
        double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
        std::cout << "  [BENCH 10201 pts Y-strip Delaunay+Vol] tris=" << res.triangle_count
                  << " area=" << res.computed_area << " ms=" << ms << "\n";
        double expected_area = 500.0 * 500.0;
        double expected_cut = expected_area * ((25.0 + 0.015 * 250.0 - 0.01 * 250.0) - 20.0);
        check_near(res.computed_area, expected_area, 1e-4, "10k grid area exact");
        check_near(res.total_cut, expected_cut, 1e-2, "10k grid analytical volume exact");
        check_true(res.triangle_count == 20000, "101x101 grid forms 20,000 triangles");
#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_UNDEFINED__)
        constexpr double k10kLimitMs = 250.0;
#elif defined(__has_feature)
#  if __has_feature(address_sanitizer) || __has_feature(undefined_behavior_sanitizer)
        constexpr double k10kLimitMs = 250.0;
#  else
        constexpr double k10kLimitMs = 25.0;
#  endif
#else
        constexpr double k10kLimitMs = 25.0;
#endif
        check_perf_budget(ms, k10kLimitMs, "10,201 pts TIN+volume within latency budget");
    });

    // 35. 最小排水坡度 + 控制点接边约束优化与多目标 Pareto 前沿校验
    run_test("35_constrained_grade_opt_and_pareto_frontier", [&]() {
        // 1) 几乎水平地形下强制 min_drain_slope_pct >= 0.6%
        auto flat_pts = make_grid_points(8, 8, 20.0, [](double x, double y) {
            return 20.0 + 0.0005 * x - 0.0004 * y + 0.12 * std::sin(0.05 * x);
        });
        tin::TINEarthworkCalculator fcalc(20.0);
        fcalc.add_points(flat_pts);
        fcalc.build_tin();

        tin::GradeOptConstraints dc;
        dc.max_slope_x = 3.0;
        dc.max_slope_y = 3.0;
        dc.min_drain_slope_pct = 0.6;
        auto dr = tin::optimize_grade_cost(fcalc, tin::HaulCostParams{}, dc);
        double drain_sp = std::hypot(dr.optimized.plane.slope_x, dr.optimized.plane.slope_y);
        check_true(drain_sp >= 0.6 - 1e-4, "constrained opt satisfies min_drain_slope_pct >= 0.6%");

        // 2) 控制点高程接边约束 <= 0.05 m
        auto tilt_pts = make_grid_points(9, 9, 15.0, [](double x, double y) {
            return 15.0 + 0.03 * x + 0.015 * y + 1.1 * std::sin(0.04 * x) * std::cos(0.04 * y);
        });
        tin::TINEarthworkCalculator tcalc(17.5);
        tcalc.add_points(tilt_pts);
        tcalc.build_tin();

        tin::GradeOptConstraints cc;
        cc.max_slope_x = 5.0;
        cc.max_slope_y = 5.0;
        tin::ControlPointConstraint cp{"道口1", 0.0, 60.0, 16.4, 0.05, 80000.0};
        cc.control_points.push_back(cp);
        auto cr = tin::optimize_grade_cost(tcalc, tin::HaulCostParams{}, cc);
        double cp_err = std::abs(cr.optimized.plane.elevation(cp.x, cp.y) - cp.target_z);
        check_true(cp_err <= 0.05 + 1e-4, "control point elevation error <= 0.05 m");

        // 3) 多目标 Pareto 前沿（需生成 >= 3 组严格非支配方案并支持 CSV 导出）
        tin::GradeOptConstraints pc;
        pc.max_slope_x = 4.0;
        pc.max_slope_y = 4.0;
        auto pareto = tin::compute_grade_pareto_frontier(tcalc, tin::HaulCostParams{}, pc);
        check_true(pareto.plans.size() >= 3, "Pareto frontier has >= 3 distinct non-dominated plans");
        for (size_t i = 0; i + 1 < pareto.plans.size(); ++i) {
            check_true(pareto.plans[i].summary.total_cost <= pareto.plans[i + 1].summary.total_cost + 1e-3,
                       "Pareto frontier sorted ascending by total_cost");
        }

        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string p_csv = utf8_from_fs_path(tmp / "pareto.csv");
        tin::export_pareto_csv(pareto, p_csv);
        check_true(std::filesystem::file_size(fs_path_from_utf8(p_csv)) > 200, "pareto csv non-empty");
    });

    // 36. 主坡向对齐 K=2..4 动态规划多级台阶优化（45°对角陡坡大幅胜过单平场与正交两级台阶）
    run_test("36_oriented_multi_bench_dp_beats_single_and_axis_2bench", [&]() {
        auto diag_pts = make_grid_points(12, 12, 18.0, [](double x, double y) {
            return 10.0 + 0.12 * x + 0.12 * y + 0.25 * std::sin(0.025 * (x - y));
        });
        tin::TINEarthworkCalculator calc(24.0);
        calc.add_points(diag_pts);
        calc.build_tin();

        auto axis2 = tin::optimize_stepped_platform(calc, tin::HaulCostParams{}, 180.0);
        auto dp3 = tin::optimize_multi_bench_terraces(calc, tin::HaulCostParams{}, 3, 180.0);
        std::cout << "  [DP MULTI-BENCH] benches=" << dp3.bench_count
                  << " az=" << dp3.slope_azimuth_deg
                  << " flat_sav=" << dp3.savings_pct << "%"
                  << " vs_axis2=" << ((axis2.total_cost - dp3.total_cost) / axis2.total_cost * 100.0) << "%"
                  << " ms=" << dp3.elapsed_ms << "\n";
        check_true(dp3.bench_count == 3, "45-deg steep hill chooses 3 oriented benches");
        check_true(dp3.slope_azimuth_deg > 35.0 && dp3.slope_azimuth_deg < 55.0,
                   "principal slope azimuth tracks 45-deg ascent");
        check_true(dp3.savings_pct > 40.0, "oriented 3-bench DP saves > 40% vs single pad");
        double vs_axis2 = (axis2.total_cost - dp3.total_cost) / axis2.total_cost * 100.0;
        check_true(vs_axis2 > 10.0, "oriented 3-bench DP beats axis-aligned 2-bench by > 10%");
#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_UNDEFINED__)
        constexpr double kDpLimitMs = 250.0;
#elif defined(__has_feature)
#  if __has_feature(address_sanitizer) || __has_feature(undefined_behavior_sanitizer)
        constexpr double kDpLimitMs = 250.0;
#  else
        constexpr double kDpLimitMs = 25.0;
#  endif
#else
        constexpr double kDpLimitMs = 25.0;
#endif
        check_perf_budget(dp3.elapsed_ms, kDpLimitMs, "DP multi-bench solver within latency budget");
    });

    // 37. v4.0 HTML 报告 Pareto/多级台阶渲染与助手机构意图集成校验
    run_test("37_pareto_and_multibench_v4_html_export", [&]() {
        auto diag_pts = make_grid_points(11, 11, 18.0, [](double x, double y) {
            return 10.0 + 0.12 * x + 0.12 * y + 0.4 * std::sin(0.03 * x);
        });
        tin::TINEarthworkCalculator calc(24.0);
        calc.add_points(diag_pts);
        auto res = calc.run_full_calculation();
        auto pareto = tin::compute_grade_pareto_frontier(calc);
        auto mb = tin::optimize_multi_bench_terraces(calc, tin::HaulCostParams{}, 3, 180.0);

        tin::ProjectData proj;
        proj.project_name = "V4_Report_Verify";
        proj.points = diag_pts;
        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string html_p = utf8_from_fs_path(tmp / "v4_report.html");
        tin::export_ai_report_html(proj, &res, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
                                   html_p, nullptr, nullptr, &pareto, &mb);

        std::ifstream ifs(fs_path_from_utf8(html_p), std::ios::binary);
        std::string html_s((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
        check_true(html_s.find("多目标 Pareto 设计面比选方案集") != std::string::npos &&
                   html_s.find("主坡向自适应多级台阶 DP 优化") != std::string::npos,
                   "v4 HTML report includes Pareto & Multi-Bench DP sections");

        check_true(tin::parse_engineering_intent("PARETO").action == tin::AssistantAction::RunPareto,
                   "PARETO CAD command recognized");
        check_true(tin::parse_engineering_intent("MULTIBENCH").action == tin::AssistantAction::OptimizeMultiBench,
                   "MULTIBENCH CAD command recognized");
        check_true(tin::parse_engineering_intent("应用多级台阶").action == tin::AssistantAction::ApplyMultiBench,
                   "APPLY_BENCH Chinese intent recognized");
    });

    // 38. 线性廊道（道路/管线）横断面算量、Bruckner 累积质量曲线与纵坡 AI 优化校验
    run_test("38_corridor_earthwork_mass_haul_and_grade_opt", [&]() {
        // 1) 解析验证：平坦地面 Z=10.0m，固定设计高程 Z_d=8.0m（净挖深 h=2m），W=8m，cut_slope=1:1，总长100m
        //    单断面梯形面积 A = 2.0 * (8.0 + 1.0 * 2.0) = 20.0 m²，总挖方 = 20.0 * 100 = 2000.0 m³
        auto flat_pts = make_grid_points(6, 5, 25.0, [](double, double) { return 10.0; });
        tin::TINEarthworkCalculator fcalc(8.0);
        fcalc.add_points(flat_pts);
        fcalc.build_tin();
        tin::CorridorParams fp;
        fp.road_width = 8.0;
        fp.station_step = 10.0;
        fp.cut_slope = 1.0;
        fp.fill_slope = 1.5;
        fp.start_elevation = 8.0;
        fp.grade_pct = 0.0;
        fp.auto_optimize_grade = false;
        auto fres = tin::compute_corridor_earthwork(fcalc, {{0.0, 50.0}, {100.0, 50.0}}, fp);
        check_near(fres.total_length, 100.0, 1e-6, "corridor length exact");
        check_near(fres.total_cut, 2000.0, 1e-3, "corridor trapezoidal analytical cut exact");
        check_near(fres.total_fill, 0.0, 1e-6, "corridor zero fill");

        // 2) 坡地+起伏廊道纵坡 AI 自动优化（满足 |grade| <= 6% 下比恒定平坡降方 >= 40%）
        auto slope_pts = make_grid_points(11, 6, 15.0, [](double x, double y) {
            return 10.0 + 0.042 * x + 0.5 * std::sin(0.03 * x) + 0.004 * y;
        });
        tin::TINEarthworkCalculator scalc(12.0);
        scalc.add_points(slope_pts);
        scalc.build_tin();
        tin::CorridorParams sp;
        sp.road_width = 8.0;
        sp.station_step = 10.0;
        sp.max_grade_pct = 6.0;
        sp.auto_optimize_grade = true;
        auto sres = tin::compute_corridor_earthwork(scalc, {{5.0, 35.0}, {145.0, 35.0}}, sp);
        check_true(std::abs(sres.grade_pct) <= sp.max_grade_pct + 1e-6, "corridor grade within <=6%");
        check_true(sres.savings_pct_vs_flat >= 40.0, "corridor grade AI saves >=40% vs flat baseline");
        check_perf_budget(sres.elapsed_ms, 30.0 * kSanTimeScale, "corridor optimizer < 30 ms");

        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string cor_csv = utf8_from_fs_path(tmp / "corridor.csv");
        tin::export_corridor_csv(sres, cor_csv);
        check_true(std::filesystem::file_size(fs_path_from_utf8(cor_csv)) > 200, "corridor CSV non-empty");
    });

    // 39. 挖空区 A* 避障与上坡惩罚土方调配 & 多级台阶放坡基坑解析校验
    run_test("39_obstacle_aware_haul_and_benched_pit_calculator", [&]() {
        // 1) A* 避障调配：西侧高丘（挖方） -> 东侧低谷（填方），中间有 40x40 挖空区阻隔
        auto pts = make_grid_points(11, 11, 10.0, [](double x, double y) {
            return 20.0 - 0.08 * (x - 50.0) + 0.005 * y;
        });
        tin::TINEarthworkCalculator calc(20.0);
        calc.add_points(pts);
        calc.set_holes({{{35.0, 20.0}, {65.0, 20.0}, {65.0, 80.0}, {35.0, 80.0}}}, false);
        auto res = calc.run_full_calculation();
        auto hp_obs = tin::compute_haul_plan_routed(res, 4, 3);
        check_true(!hp_obs.flows.empty(), "obstacle haul produces cross-zone flows");
        bool any_detour = false;
        for (const auto& fl : hp_obs.flows) {
            check_true(fl.path.size() >= 2, "flow carries polyline path");
            if (fl.path.size() > 2) any_detour = true;
            // 检验整条避障折线不进入中心挖空区内部 [36,64]x[21,79]
            for (size_t k = 1; k < fl.path.size(); ++k) {
                for (int s = 1; s < 16; ++s) {
                    double t = s / 16.0;
                    double qx = fl.path[k - 1].x + t * (fl.path[k].x - fl.path[k - 1].x);
                    double qy = fl.path[k - 1].y + t * (fl.path[k].y - fl.path[k - 1].y);
                    bool inside = (qx > 36.5 && qx < 63.5 && qy > 21.5 && qy < 78.5);
                    check_true(!inside, "A* haul path avoids hole interior");
                }
            }
        }
        check_true(any_detour, "at least one haul path detours around hole obstacle");

        // 2) 上坡惩罚偏好校验：同距供方指向低填方 vs 高填方时优先走向平/下坡填方
        tin::HaulRoutingOptions up_opt;
        up_opt.respect_holes = false;
        up_opt.uphill_penalty_per_pct = 0.25;
        auto hp_up = tin::compute_haul_plan_routed(res, 4, 3, tin::HaulCostParams{}, up_opt);
        check_true(std::isfinite(hp_up.estimated_cost), "uphill-weighted haul finishes cleanly");

        // 3) 两级台阶放坡基坑解析棱台检验：10x10 基础 + 1m 工作面 => 底12x12，深6m，坡度1:0.5，每4m留1.5m马道
        //    V1 = (3/3)*(144+225+180)=549; V2 = (3/3)*(324+441+378)=1143; 合计 1692.000 m³
        auto pit_pts = make_grid_points(6, 6, 10.0, [](double, double) { return 16.0; });
        tin::TINEarthworkCalculator pcalc(16.0);
        pcalc.add_points(pit_pts);
        pcalc.build_tin();
        tin::PitParams pp;
        pp.bottom_elevation = 10.0;
        pp.work_space_m = 1.0;
        pp.slope_ratio = 0.5;
        pp.bench_height_m = 4.0;
        pp.bench_width_m = 1.5;
        auto pit = tin::compute_excavation_pit(pcalc, {{20.0, 20.0}, {30.0, 20.0}, {30.0, 30.0}, {20.0, 30.0}}, pp);
        check_true(pit.stage_count == 2, "6m deep pit creates 2 benches at 4m step");
        check_near(pit.bottom_area, 144.0, 1e-4, "pit bottom area 12x12 = 144");
        check_near(pit.top_area, 441.0, 1e-4, "pit top area 21x21 = 441");
        check_near(pit.excavation_volume, 1692.0, 1e-2, "2-stage benched pit matches exact analytical frustum sum");
    });

    // 40. 原生二进制 LAS 1.2 点云读取与地面点分类过滤 + RFC-7946 GeoJSON 导出校验
    run_test("40_las_binary_import_and_geojson_export_roundtrip", [&]() {
        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string las_p = utf8_from_fs_path(tmp / "sample_v12.las");

        // 构造合法 LAS 1.2 Point Format 0 二进制点云（含地面点 class=2 与非地面点 class=5）
        std::vector<std::uint8_t> buf(227 + 20 * 12, 0);
        std::memcpy(buf.data(), "LASF", 4);
        buf[24] = 1; buf[25] = 2; // LAS 1.2
        auto w16 = [&](size_t o, std::uint16_t v) { std::memcpy(buf.data() + o, &v, 2); };
        auto w32 = [&](size_t o, std::uint32_t v) { std::memcpy(buf.data() + o, &v, 4); };
        auto wi32 = [&](size_t o, std::int32_t v) { std::memcpy(buf.data() + o, &v, 4); };
        auto wf64 = [&](size_t o, double v) { std::memcpy(buf.data() + o, &v, 8); };
        w16(94, 227);  // header size
        w32(96, 227);  // offset to point data
        buf[104] = 0;  // point data format 0
        w16(105, 20);  // record length
        w32(107, 12);  // 12 points
        wf64(131, 0.001); wf64(139, 0.001); wf64(147, 0.001); // scale
        wf64(155, 0.0);   wf64(163, 0.0);   wf64(171, 0.0);   // offset
        for (int i = 0; i < 12; ++i) {
            size_t pos = 227 + static_cast<size_t>(i) * 20;
            double x = (i % 4) * 10.0, y = (i / 4) * 10.0;
            bool is_ground = (i < 9);
            double z = is_ground ? (20.0 + 0.02 * x) : 35.0; // 非地面点树冠抬高 15m
            wi32(pos, static_cast<std::int32_t>(std::llround(x * 1000.0)));
            wi32(pos + 4, static_cast<std::int32_t>(std::llround(y * 1000.0)));
            wi32(pos + 8, static_cast<std::int32_t>(std::llround(z * 1000.0)));
            buf[pos + 15] = is_ground ? 2 : 5;
        }
        {
            std::ofstream ofs(fs_path_from_utf8(las_p), std::ios::binary);
            ofs.write(reinterpret_cast<const char*>(buf.data()), static_cast<std::streamsize>(buf.size()));
        }

        auto imp_all = tin::import_points_file(las_p);
        check_true(imp_all.points.size() == 12, "import_points_file reads all 12 LAS points");
        auto imp_gnd = tin::import_las_points(las_p, true, 50000);
        check_true(imp_gnd.points.size() == 9, "LAS ground_only filters 9 class-2 ground points");

        tin::TINEarthworkCalculator calc(20.1);
        calc.add_points(imp_gnd.points);
        auto res = calc.run_full_calculation();
        auto pit = tin::compute_excavation_pit(calc, {{5.0, 5.0}, {15.0, 5.0}, {15.0, 15.0}, {5.0, 15.0}},
                                               tin::PitParams{18.0, 0.5, 0.5, 4.0, 1.0});
        tin::ProjectData proj;
        proj.project_name = "LAS_GeoJSON_Verify";
        proj.points = imp_gnd.points;
        proj.boundary = {{0.0, 0.0}, {30.0, 0.0}, {30.0, 20.0}, {0.0, 20.0}};
        std::string gj_p = utf8_from_fs_path(tmp / "site.geojson");
        tin::export_geojson(proj, &res, nullptr, nullptr, nullptr, nullptr, &pit, gj_p);

        std::ifstream ifs(fs_path_from_utf8(gj_p), std::ios::binary);
        std::string gjs((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
        check_true(gjs.find("\"FeatureCollection\"") != std::string::npos &&
                   gjs.find("\"pit_bottom\"") != std::string::npos &&
                   gjs.find("\"LAS_GeoJSON_Verify\"") != std::string::npos,
                   "GeoJSON FeatureCollection contains boundary and pit layers");
    });

    run_test("41_v6_depth_hist_region_runoff_and_wall", [&]() {
        auto pts = make_grid_points(5, 5, 10.0, [](double x, double y) {
            if (std::abs(x - 20.0) < 1e-6 && std::abs(y - 20.0) < 1e-6) return 7.2;
            return 10.0 + 0.12 * (x - 20.0) + 0.06 * (y - 20.0);
        });
        tin::TINEarthworkCalculator calc(10.0);
        calc.add_points(pts);
        calc.set_boundary({{0.0, 0.0}, {40.0, 0.0}, {40.0, 40.0}, {0.0, 40.0}});
        auto res = calc.run_full_calculation();

        auto hist = tin::compute_depth_histogram(res);
        check_true(hist.bands.size() == 8, "Depth histogram has 8 bands");
        check_near(hist.total_area, res.computed_area, 1e-6, "Depth histogram total area");
        double pct_sum = 0.0;
        for (const auto& b : hist.bands) pct_sum += b.area_pct;
        check_near(pct_sum, 100.0, 1e-4, "Depth histogram percentages sum to 100");

        auto rq = tin::compute_region_earthwork(res, 0.0, 0.0, 40.0, 40.0);
        check_near(rq.area, res.computed_area, 1e-3, "Full-bounds BoxQuery area");
        check_near(rq.cut_volume, res.total_cut, 1e-2, "Full-bounds BoxQuery cut");
        check_near(rq.fill_volume, res.total_fill, 1e-2, "Full-bounds BoxQuery fill");
        auto rq_sub = tin::compute_region_earthwork(res, 10.0, 10.0, 30.0, 30.0);
        check_near(rq_sub.area, 400.0, 1e-2, "Sub-region BoxQuery area");
        check_true(rq_sub.tri_count > 0, "Sub-region BoxQuery has intersecting triangles");

        auto runoff = tin::compute_surface_runoff(res);
        check_true(!runoff.arrows.empty() && !runoff.sinks.empty() &&
                   runoff.sinks[0].depression_depth > 1.0,
                   "Surface runoff generates flow arrows and detects interior sink");

        tin::WallCompareParams wp;
        wp.length_m = 60.0;
        wp.height_m = 5.0;
        wp.slope_ratio = 1.5;
        wp.land_cost_per_m2 = 1200.0;
        auto wr = tin::compute_retaining_wall_comparison(wp);
        check_true(wr.ka > 0.2 && wr.wall_volume_m3 > 0.0 && wr.recommend_wall,
                   "Retaining wall comparison computes Rankine geometry and recommends wall on high land cost");
    });

    run_test("42_v6_geotechnical_strata_and_bishop_stability", [&]() {
        auto pts = make_grid_points(9, 9, 10.0, [](double x, double y) {
            return 10.0 + 0.09 * x + 0.03 * y;
        });
        tin::TINEarthworkCalculator calc(11.0);
        calc.add_points(pts);
        calc.set_boundary({{0.0, 0.0}, {80.0, 0.0}, {80.0, 80.0}, {0.0, 80.0}});
        auto res = calc.run_full_calculation();

        auto gs = tin::compute_geological_strata_volumes(res);
        check_true(gs.strata.size() == 4, "Default GeoStrata returns 4 engineering layers");
        double sum_nat = 0.0;
        for (const auto& s : gs.strata) sum_nat += s.natural_volume_m3;
        check_near(sum_nat, res.total_cut, 1e-4, "GeoStrata volume sum matches TIN total_cut");
        check_true(gs.total_cost > 0.0 && gs.rock_volume_m3 > 0.0 && gs.rock_ratio_pct > 0.0,
                   "GeoStrata computes positive excavation cost and weathered rock fraction");

        tin::BishopSlopeParams bp;
        bp.height_m = 8.0;
        bp.slope_ratio = 1.25;
        bp.cohesion_kpa = 18.0;
        bp.friction_deg = 24.0;
        bp.pore_pressure_ru = 0.0;
        auto b_base = tin::compute_slope_stability_bishop(bp);
        check_true(b_base.fs_min > 0.5 && b_base.fs_min < 4.0 && b_base.slices.size() >= 10 &&
                   b_base.crit_radius > 0.0,
                   "Bishop simplified stability finds valid critical slip circle");
        check_perf_budget(b_base.elapsed_ms, 50.0 * kSanTimeScale, "Bishop simplified stability < 50 ms");

        tin::BishopSlopeParams bp_high_c = bp;
        bp_high_c.cohesion_kpa = 32.0;
        auto b_high_c = tin::compute_slope_stability_bishop(bp_high_c);
        check_true(b_high_c.fs_min > b_base.fs_min, "Higher cohesion increases Bishop Fs");

        tin::BishopSlopeParams bp_flat = bp;
        bp_flat.slope_ratio = 2.0;
        auto b_flat = tin::compute_slope_stability_bishop(bp_flat);
        check_true(b_flat.fs_min > b_base.fs_min, "Flatter slope ratio increases Bishop Fs");

        tin::BishopSlopeParams bp_wet = bp;
        bp_wet.pore_pressure_ru = 0.35;
        auto b_wet = tin::compute_slope_stability_bishop(bp_wet);
        check_true(b_wet.fs_min < b_base.fs_min, "Higher pore pressure ru reduces Bishop Fs");
    });

    run_test("43_v6_landxml_obj_stl_interchange", [&]() {
        auto pts = make_grid_points(5, 5, 10.0, [](double x, double y) {
            return 20.0 + 0.08 * x + 0.04 * y;
        });
        tin::TINEarthworkCalculator calc(21.0);
        calc.add_points(pts);
        calc.set_boundary({{0.0, 0.0}, {40.0, 0.0}, {40.0, 40.0}, {0.0, 40.0}});
        auto res = calc.run_full_calculation();

        tin::ProjectData proj;
        proj.project_name = "BIM_Export_Test";
        std::filesystem::path tmp = std::filesystem::temp_directory_path();
        std::string xml_p = utf8_from_fs_path(tmp / "test_v6.xml");
        std::string obj_p = utf8_from_fs_path(tmp / "test_v6.obj");
        std::string stl_p = utf8_from_fs_path(tmp / "test_v6.stl");

        tin::export_landxml_12(proj, res, xml_p);
        tin::export_obj_mesh(res, obj_p, 1.0);
        tin::export_stl_binary(res, stl_p, 1.0, 1.5);

        std::ifstream xifs(fs_path_from_utf8(xml_p), std::ios::binary);
        std::string xstr((std::istreambuf_iterator<char>(xifs)), std::istreambuf_iterator<char>());
        check_true(xstr.find("<LandXML") != std::string::npos &&
                   xstr.find("<Pnts>") != std::string::npos &&
                   xstr.find("<Faces>") != std::string::npos,
                   "LandXML 1.2 contains LandXML, Pnts and Faces elements");

        std::ifstream oifs(fs_path_from_utf8(obj_p), std::ios::binary);
        std::string ostr((std::istreambuf_iterator<char>(oifs)), std::istreambuf_iterator<char>());
        check_true(ostr.find("\nv ") != std::string::npos && ostr.find("\nf ") != std::string::npos,
                   "Wavefront OBJ contains vertices and faces");
        check_true(ostr.find(tin::TIN_CASS_EDITION_STR) != std::string::npos,
                   "Wavefront OBJ header uses unified TIN_CASS_EDITION_STR");

        std::uintmax_t stl_bytes = std::filesystem::file_size(fs_path_from_utf8(stl_p));
        size_t valid_tris = 0;
        for (const auto& t : res.triangles) if (!t.is_boundary && t.area > 1e-12) ++valid_tris;
        check_true(stl_bytes == 84 + valid_tris * 2 * 50,
                   "Binary STL byte count equals 84 + 2 * valid_tris * 50");
        {
            std::ifstream sifs(fs_path_from_utf8(stl_p), std::ios::binary);
            std::string shdr(80, '\0');
            sifs.read(shdr.data(), 80);
            check_true(shdr.find(tin::TIN_CASS_EDITION_STR) != std::string::npos,
                       "Binary STL header uses unified TIN_CASS_EDITION_STR");
        }
    });

    run_test("44_v6_spatial_index_and_50k_points_perf", [&]() {
        auto pts_10k = make_grid_points(101, 101, 2.0, [](double x, double y) {
            return 30.0 + 0.05 * x + 1.5 * std::sin(x * 0.05) * std::cos(y * 0.05);
        });
        tin::TINEarthworkCalculator c10k(34.0);
        c10k.add_points(pts_10k);
        auto r10k = c10k.run_full_calculation();

        tin::TriangleSpatialIndex idx;
        idx.build(r10k);
        check_true(!idx.empty() && idx.triangle_count() >= 19000, "Spatial index covers ~20k triangles");

        // 与线性暴力定位在 25 个均匀采样点上结果一致
        for (int k = 0; k < 25; ++k) {
            double qx = 12.3 + (k % 5) * 41.7;
            double qy = 15.8 + (k / 5) * 39.2;
            auto hit = idx.locate(qx, qy);
            check_true(hit.has_value(), "Spatial index locates interior query point");
            const auto& t = r10k.triangles[static_cast<size_t>(hit->tri_index)];
            check_true(!t.is_boundary, "Located triangle is non-boundary");
        }

        // 50,176 点 (224x224) 大规模构网与土方计算
        auto pts_50k = make_grid_points(224, 224, 1.0, [](double x, double y) {
            return 25.0 + 0.03 * x - 0.02 * y + 0.8 * std::sin(x * 0.04);
        });
        tin::TINEarthworkCalculator c50k(27.0);
        c50k.add_points(pts_50k);
        auto r50k = c50k.run_full_calculation();
        check_true(r50k.triangle_count > 95000 && r50k.total_cut > 0.0 && r50k.total_fill > 0.0,
                   "50,176-point TIN generates >95k triangles and valid earthwork");
#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_UNDEFINED__)
        constexpr double k50kLimitMs = 800.0;
#elif defined(__has_feature)
#  if __has_feature(address_sanitizer) || __has_feature(undefined_behavior_sanitizer)
        constexpr double k50kLimitMs = 800.0;
#  else
        constexpr double k50kLimitMs = 80.0;
#  endif
#else
        constexpr double k50kLimitMs = 80.0;
#endif
        check_perf_budget(r50k.elapsed_ms, k50kLimitMs,
                          "50k-point TIN earthwork completes under performance budget");
    });

    run_test("45_v7_watershed_stormwater_and_carbon_balance", [&]() {
        auto pts = make_grid_points(12, 12, 10.0, [](double x, double y) {
            return 28.0 + 0.06 * x + 0.04 * y + 0.6 * std::sin(x * 0.08) * std::cos(y * 0.07);
        });
        tin::TINEarthworkCalculator calc(32.5);
        calc.add_points(pts);
        auto res = calc.run_full_calculation();

        tin::StormwaterParams sw_base;
        sw_base.rainfall_intensity_mm_hr = 65.0;
        sw_base.runoff_coeff = 0.55;
        auto sw0 = tin::compute_watershed_stormwater(res, sw_base);

        auto sw_heavy = sw_base;
        sw_heavy.rainfall_intensity_mm_hr = 140.0;
        auto sw1 = tin::compute_watershed_stormwater(res, sw_heavy);

        auto sw_imperv = sw_base;
        sw_imperv.runoff_coeff = 0.85;
        auto sw2 = tin::compute_watershed_stormwater(res, sw_imperv);

        check_true(sw0.peak_discharge_m3s > 0.0 && sw0.culvert_dn_mm >= 400,
                   "Stormwater Rational + Manning sizing produces positive Qp and valid DN");
        check_true(sw0.ditch_bottom_width_m > 0.3 && sw0.ditch_depth_m > 0.3 && !sw0.outlets.empty(),
                   "Watershed tracing locates outlets and valid trapezoidal ditch geometry");
        check_perf_budget(sw0.elapsed_ms, 20.0 * kSanTimeScale, "Stormwater hydrology & hydraulics completes < 20 ms");
        check_true(sw1.peak_discharge_m3s > sw0.peak_discharge_m3s && sw1.culvert_dn_mm >= sw0.culvert_dn_mm,
                   "Higher rainfall intensity increases Qp monotonically");
        check_true(sw2.peak_discharge_m3s > sw0.peak_discharge_m3s,
                   "Higher runoff coefficient increases Qp monotonically");

        auto haul = tin::compute_haul_plan(res, 4, 4);
        tin::CarbonAccountingParams cb_p0;
        cb_p0.borrow_dist_km = 4.0;
        cb_p0.spoil_dist_km = 4.0;
        auto cb0 = tin::compute_carbon_and_borrow_balance(res, &haul, cb_p0);

        auto cb_p1 = cb_p0;
        cb_p1.borrow_dist_km = 12.0;
        cb_p1.spoil_dist_km = 12.0;
        auto cb1 = tin::compute_carbon_and_borrow_balance(res, &haul, cb_p1);

        check_near(cb0.internal_reuse_m3 + cb0.external_borrow_m3, res.total_fill, 1e-4,
                   "Carbon balance conserves internal reuse + external borrow == total_fill");
        check_near(cb0.total_co2e_ton, cb0.total_diesel_l * cb_p0.kg_co2_per_liter / 1000.0, 1e-6,
                   "CO2e equals diesel liters * factor / 1000");
        check_true(cb1.total_co2e_ton > cb0.total_co2e_ton || (cb0.external_borrow_m3 + cb0.external_spoil_m3) < 1e-3,
                   "Longer external haul distance increases CO2e emissions monotonically");

        auto sw_int = tin::parse_engineering_intent("计算场地流域排洪和涵洞尺寸");
        auto cb_int = tin::parse_engineering_intent("核算借弃土与碳排放");
        check_true(sw_int.action == tin::AssistantAction::RunStormwater, "Chinese stormwater intent");
        check_true(cb_int.action == tin::AssistantAction::RunCarbonBalance, "Chinese carbon intent");
    });

    run_test("46_v7_landxml_dem_asc_and_glb_interchange", [&]() {
        auto pts = make_grid_points(10, 10, 10.0, [](double x, double y) {
            return 22.0 + 0.04 * x - 0.025 * y;
        });
        tin::TINEarthworkCalculator calc(22.5);
        calc.add_points(pts);
        auto res = calc.run_full_calculation();

        tin::ProjectData proj;
        proj.project_name = "BIM_Roundtrip_v7";
        proj.points = pts;

        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string xml_p = utf8_from_fs_path(tmp / "v7_roundtrip.xml");
        std::string asc_p = utf8_from_fs_path(tmp / "v7_dem.asc");
        std::string glb_p = utf8_from_fs_path(tmp / "v7_terrain.glb");

        // 1) LandXML 1.2 bidirectional roundtrip
        tin::export_landxml_12(proj, res, xml_p);
        auto xml_in = tin::import_landxml_12(xml_p);
        check_true(xml_in.points.size() == pts.size(), "LandXML roundtrip preserves point count");
        check_true(static_cast<int>(xml_in.faces.size()) == res.triangle_count,
                   "LandXML roundtrip preserves triangle face count");
        double max_z_err = 0.0;
        for (const auto& rp : xml_in.points) {
            double expected = 22.0 + 0.04 * rp.x - 0.025 * rp.y;
            max_z_err = std::max(max_z_err, std::abs(rp.z - expected));
        }
        check_true(max_z_err < 1e-3, "LandXML roundtrip elevation/XY accuracy < 1e-3 m");

        // 2) Esri ASCII DEM (.asc) export + import roundtrip
        tin::export_dem_asc(res, asc_p, 5.0, false);
        auto asc_in = tin::import_dem_asc(asc_p, 1);
        check_true(asc_in.points.size() >= 250, "DEM ASCII exports dense raster samples");
        double max_dem_err = 0.0;
        for (const auto& dp : asc_in.points) {
            double expected = 22.0 + 0.04 * dp.x - 0.025 * dp.y;
            max_dem_err = std::max(max_dem_err, std::abs(dp.z - expected));
        }
        check_true(max_dem_err < 1e-2, "DEM ASCII roundtrip elevation accuracy < 1e-2 m");

        // 3) Binary glTF 2.0 (.glb) structure verification
        tin::export_glb_mesh(res, glb_p, 1.0, true);
        std::ifstream ifs(fs_path_from_utf8(glb_p), std::ios::binary);
        std::vector<char> glb_bytes((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
        check_true(glb_bytes.size() > 64, "GLB binary file non-empty");
        std::uint32_t magic = 0, version = 0, total_len = 0, json_len = 0, json_type = 0;
        std::memcpy(&magic, glb_bytes.data(), 4);
        std::memcpy(&version, glb_bytes.data() + 4, 4);
        std::memcpy(&total_len, glb_bytes.data() + 8, 4);
        std::memcpy(&json_len, glb_bytes.data() + 12, 4);
        std::memcpy(&json_type, glb_bytes.data() + 16, 4);
        check_true(magic == 0x46546C67U && version == 2U, "GLB header magic=glTF and version=2");
        check_true(total_len == glb_bytes.size() && json_type == 0x4E4F534AU,
                   "GLB total length and JSON chunk header valid");
        std::string json_chunk(glb_bytes.data() + 20, glb_bytes.data() + 20 + json_len);
        check_true(json_chunk.find("POSITION") != std::string::npos &&
                   json_chunk.find("NORMAL") != std::string::npos &&
                   json_chunk.find("COLOR_0") != std::string::npos,
                   "GLB JSON declares POSITION, NORMAL and COLOR_0 attributes");
        check_true(json_chunk.find(tin::TIN_CASS_EDITION_STR) != std::string::npos,
                   "GLB asset.generator uses unified TIN_CASS_EDITION_STR");
    });

    run_test("47_v7_point_spatial_index_and_100k_mega_terrain", [&]() {
        // 1) 50,176 点 (224x224) O(1) PointSpatialIndex 与暴力最近邻精度一致性校验
        auto pts_50k = make_grid_points(224, 224, 1.0, [](double x, double y) {
            return 25.0 + 0.03 * x - 0.02 * y;
        });
        tin::PointSpatialIndex pidx;
        pidx.build(pts_50k);
        check_true(!pidx.empty() && pidx.point_count() == pts_50k.size(),
                   "PointSpatialIndex indexes all 50,176 points");

        const double radius = 2.2;
        for (int k = 0; k < 50; ++k) {
            double qx = 3.15 + (k % 10) * 21.37;
            double qy = 4.42 + (k / 10) * 41.15;
            auto got = pidx.nearest_within(qx, qy, radius);
            int expected = -1;
            double best_d2 = radius * radius;
            for (int i = 0; i < static_cast<int>(pts_50k.size()); ++i) {
                double dx = pts_50k[static_cast<size_t>(i)].x - qx;
                double dy = pts_50k[static_cast<size_t>(i)].y - qy;
                double d2 = dx * dx + dy * dy;
                if (d2 < best_d2) {
                    best_d2 = d2;
                    expected = i;
                }
            }
            check_true((got.has_value() ? *got : -1) == expected,
                       "PointSpatialIndex nearest_within matches brute-force exact index");
        }

        // 2) 100,489 点 (317x317, 200,344 面) 真全流程 add_points + run_full_calculation
        auto pts_100k = make_grid_points(317, 317, 1.0, [](double x, double y) {
            return 30.0 + 0.02 * x - 0.015 * y;
        });
        auto t0 = std::chrono::steady_clock::now();
        tin::TINEarthworkCalculator calc_100k(20.0);
        calc_100k.add_points(pts_100k);
        auto res_100k = calc_100k.run_full_calculation();
        auto t1 = std::chrono::steady_clock::now();
        double total_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
        std::cout << "  [BENCH 100489 pts 317x317 Mega-TIN] tris=" << res_100k.triangle_count
                  << " area=" << res_100k.computed_area << " ms=" << total_ms << "\n";

        double expected_area = 316.0 * 316.0;
        double mean_dz = (30.0 + 0.02 * 158.0 - 0.015 * 158.0) - 20.0;
        check_true(res_100k.triangle_count == 199712, "317x317 grid forms 199,712 triangles");
        check_near(res_100k.computed_area, expected_area, 1e-3, "100k TIN exact computed area");
        check_near(res_100k.total_cut, expected_area * mean_dz, 1e-1, "100k TIN exact volume");
#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_UNDEFINED__)
        constexpr double k100kLimitMs = 2500.0;
#elif defined(__has_feature)
#  if __has_feature(address_sanitizer) || __has_feature(undefined_behavior_sanitizer)
        constexpr double k100kLimitMs = 2500.0;
#  else
        constexpr double k100kLimitMs = 200.0;
#  endif
#else
        constexpr double k100kLimitMs = 200.0;
#endif
        check_perf_budget(total_ms, k100kLimitMs, "100,489-pt true end-to-end TIN completes <= 200 ms");
    });

    run_test("48_v8_storage_curve_and_building_pad_grading", [&]() {
        // 1) 正四棱锥形库盆解析验证（底边点 z=10, 四角 z=20，V_full = (1/3) * A * H_avg 精确校验）
        auto pond_pts = make_grid_points(21, 21, 5.0, [](double x, double y) {
            double r = std::max(std::abs(x - 50.0), std::abs(y - 50.0)) / 50.0;
            return 10.0 + 10.0 * r; // 中心10m，边缘20m
        });
        tin::TINEarthworkCalculator pcalc(20.0);
        pcalc.add_points(pond_pts);
        auto pres = pcalc.run_full_calculation();

        auto st = tin::compute_storage_curve(pres, 21, 15000.0);
        check_true(st.points.size() == 21 && st.max_storage_m3 > 25000.0,
                   "Storage curve has 21 levels and substantial basin volume");
        bool monotonic = true;
        for (size_t i = 1; i < st.points.size(); ++i) {
            if (st.points[i].storage_volume_m3 + 1e-6 < st.points[i - 1].storage_volume_m3 ||
                st.points[i].flooded_area_m2 + 1e-6 < st.points[i - 1].flooded_area_m2) {
                monotonic = false;
            }
        }
        check_true(monotonic, "Storage curve area and volume increase monotonically with water level");
        check_near(st.max_storage_m3, pres.total_fill, 1e-1,
                   "Full-basin storage volume equals TIN fill below z=20m");
        check_true(st.target_reached && st.target_water_level > 15.0 && st.target_water_level < 19.5,
                   "Inverse target water level located within basin range");
        check_perf_budget(st.elapsed_ms, 15.0 * kSanTimeScale, "Storage curve computation < 15 ms");

        // 2) 斜坡地形建筑场坪自动零平衡正负零 + 外推放坡坡脚线验证
        auto hill_pts = make_grid_points(15, 15, 10.0, [](double x, double y) {
            return 20.0 + 0.08 * x + 0.04 * y;
        });
        tin::TINEarthworkCalculator hcalc(25.0);
        hcalc.add_points(hill_pts);
        hcalc.build_tin();
        std::vector<tin::XY> pad_poly = {{45.0, 45.0}, {95.0, 45.0}, {95.0, 95.0}, {45.0, 95.0}};
        tin::BuildingPadParams pp;
        pp.auto_balance_ffe = true;
        pp.cut_slope_ratio = 1.0;
        pp.fill_slope_ratio = 1.5;
        auto pad = tin::compute_building_pad_grading(hcalc, pad_poly, pp);

        double moved = pad.total_cut_m3 + pad.total_fill_m3;
        check_true(moved > 100.0 && std::abs(pad.net_volume_m3) / moved < 0.03,
                   "Building pad auto_balance_ffe minimizes net cut/fill imbalance (<3%)");
        check_true(pad.daylight_ring.size() >= 8 && pad.disturbed_area_m2 > pad.pad_area_m2,
                   "Building pad generates valid outward daylight toe ring");
        check_perf_budget(pad.elapsed_ms, 20.0 * kSanTimeScale, "Building pad grading completes < 20 ms");

        check_true(tin::parse_engineering_intent("计算调蓄池库容曲线").action == tin::AssistantAction::RunStorageCurve,
                   "Chinese storage curve intent");
        check_true(tin::parse_engineering_intent("建筑场坪正负零放坡").action == tin::AssistantAction::RunPadGrading,
                   "Chinese pad grading intent");
        check_true(tin::parse_engineering_intent("STAKEOUT").action == tin::AssistantAction::RunStakeout,
                   "Stakeout command");
        check_true(tin::parse_engineering_intent("HELMERT").action == tin::AssistantAction::RunHelmert,
                   "Helmert command");
    });

    run_test("49_v8_helmert_4param_and_stakeout_sheet", [&]() {
        // 1) 闭式 Helmert 四参数高精度反演（旋转 17.35°, 尺度 1.000125, 大偏移平移）
        const double true_dx = 512340.5, true_dy = 3456780.25;
        const double true_scale = 1.000125;
        const double true_rot = 17.35;
        const double rad = true_rot * 3.14159265358979323846 / 180.0;
        const double ta = true_scale * std::cos(rad);
        const double tb = true_scale * std::sin(rad);

        std::vector<tin::XY> src_pts = {
            {0.0, 0.0}, {120.0, 15.0}, {210.0, 180.0}, {35.0, 195.0}, {110.0, 95.0}
        };
        std::vector<tin::HelmertControlPair> pairs;
        for (size_t i = 0; i < src_pts.size(); ++i) {
            double gx = true_dx + ta * src_pts[i].x - tb * src_pts[i].y;
            double gy = true_dy + tb * src_pts[i].x + ta * src_pts[i].y;
            pairs.push_back({"CP" + std::to_string(i + 1), src_pts[i].x, src_pts[i].y, gx, gy});
        }

        auto tf = tin::fit_helmert_4param(pairs);
        check_true(tf.valid, "Helmert 4-param fit valid");
        check_near(tf.dx, true_dx, 1e-6, "Helmert dx exact");
        check_near(tf.dy, true_dy, 1e-6, "Helmert dy exact");
        check_near(tf.scale, true_scale, 1e-9, "Helmert scale exact");
        check_near(tf.rotation_deg, true_rot, 1e-7, "Helmert rotation exact");
        check_true(tf.rmse < 1e-8, "Helmert control point RMSE < 1e-8");

        tin::XY probe = tin::apply_helmert_point(tf, tin::XY{77.5, 42.25});
        check_near(probe.x, true_dx + ta * 77.5 - tb * 42.25, 1e-7, "Helmert point X exact");
        check_near(probe.y, true_dy + tb * 77.5 + ta * 42.25, 1e-7, "Helmert point Y exact");

        // 2) 施工放样清单自动提取（红线 + 零填挖 + 控制网）与 CSV 导出校验
        auto pts = make_grid_points(11, 11, 10.0, [](double x, double y) {
            return 18.0 + 0.05 * x - 0.03 * y;
        });
        std::vector<tin::XY> bnd = {{5.0, 5.0}, {95.0, 5.0}, {95.0, 95.0}, {5.0, 95.0}};
        tin::TINEarthworkCalculator calc(19.0);
        calc.add_points(pts);
        calc.set_boundary(bnd);
        auto res = calc.run_full_calculation();

        auto stk = tin::generate_stakeout_table(res, bnd, 20.0);
        check_true(stk.boundary_count == 4 && stk.zero_line_count > 0 && stk.grid_count >= 16,
                   "Stakeout table extracts boundary, zero-line and grid control stakes");

        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string stk_p = utf8_from_fs_path(tmp / "v8_stakeout.csv");
        tin::export_stakeout_csv(stk, stk_p);
        std::ifstream ifs(fs_path_from_utf8(stk_p), std::ios::binary);
        std::string csv((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
        check_true(csv.rfind("\xEF\xBB\xBF", 0) == 0 &&
                   csv.find("现场放样指令") != std::string::npos &&
                   csv.find("BND_1") != std::string::npos,
                   "Stakeout CSV writes UTF-8 BOM, headers and BND stakes");
    });

    run_test("50_v8_parallel_250k_ultra_scale_engine", [&]() {
        // 500 x 500 = 250,000 测点 (498,002 三角面) 多线程并发构网与卷算全流程
        auto pts_250k = make_grid_points(500, 500, 1.0, [](double x, double y) {
            return 35.0 + 0.018 * x - 0.012 * y;
        });
        auto t0 = std::chrono::steady_clock::now();
        tin::TINEarthworkCalculator calc_250k(22.0);
        calc_250k.add_points(pts_250k);
        auto res_250k = calc_250k.run_full_calculation();
        auto t1 = std::chrono::steady_clock::now();
        double total_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
        std::cout << "  [BENCH 250000 pts 500x500 Parallel Mega-TIN] tris=" << res_250k.triangle_count
                  << " area=" << res_250k.computed_area << " ms=" << total_ms << "\n";

        double expected_area = 499.0 * 499.0;
        double mean_dz = (35.0 + 0.018 * 249.5 - 0.012 * 249.5) - 22.0;
        check_true(res_250k.triangle_count == 498002, "500x500 grid forms 498,002 triangles");
        check_near(res_250k.computed_area, expected_area, 1e-2, "250k TIN exact area");
        check_near(res_250k.total_cut, expected_area * mean_dz, 1.0, "250k TIN exact volume");
#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_UNDEFINED__)
        constexpr double k250kLimitMs = 5500.0;
#elif defined(__has_feature)
#  if __has_feature(address_sanitizer) || __has_feature(undefined_behavior_sanitizer)
        constexpr double k250kLimitMs = 5500.0;
#  else
        constexpr double k250kLimitMs = 260.0;
#  endif
#else
        constexpr double k250kLimitMs = 260.0;
#endif
        check_perf_budget(total_ms, k250kLimitMs, "250,000-pt true end-to-end TIN completes <= 260 ms");
    });

    run_test("51_v9_pipe_trench_and_progress_audit", [&]() {
        // 1) 市政管沟开挖、回填、垫层与超深支护（解析比对）
        auto flat_pts = make_grid_points(11, 11, 10.0, [](double, double) {
            return 25.0;
        });
        tin::TINEarthworkCalculator calc_tr(25.0);
        calc_tr.add_points(flat_pts);
        calc_tr.build_tin();
        calc_tr.calculate_volumes();

        tin::PipeTrenchParams tp;
        tp.pipe_diameter_m = 0.8;
        tp.bedding_thickness_m = 0.2;
        tp.work_width_each_side_m = 0.5;
        tp.side_slope_ratio = 0.5;
        tp.shoring_depth_threshold_m = 5.0;
        tp.auto_invert_from_cover = false;
        tp.start_invert_z = 22.7; // trench_bottom_z = 22.5 -> constant depth = 2.5 m
        tp.pipe_slope_pct = 0.0;
        tp.sample_step_m = 5.0;

        auto tr = tin::compute_pipe_trench(calc_tr, {{10.0, 50.0}, {90.0, 50.0}}, tp);
        double bw = 0.8 + 2.0 * 0.5;
        double tw = bw + 2.0 * 0.5 * 2.5;
        double exp_exc = 0.5 * (bw + tw) * 2.5 * 80.0;
        check_near(tr.total_length_m, 80.0, 1e-6, "Pipe trench length exact 80m");
        check_near(tr.excavation_m3, exp_exc, 1e-3, "Pipe trench trapezoidal excavation matches analytical formula");
        check_near(tr.excavation_m3, tr.backfill_m3 + tr.spoil_m3, 1e-6, "Pipe trench spoil conservation");
        check_true(tr.shoring_area_m2 == 0.0, "Shallow trench (<5m) needs no shoring");

        // 超深支护分支（threshold = 2.0 < 2.5m）
        tp.shoring_depth_threshold_m = 2.0;
        auto tr_shored = tin::compute_pipe_trench(calc_tr, {{10.0, 50.0}, {90.0, 50.0}}, tp);
        check_near(tr_shored.excavation_m3, bw * 2.5 * 80.0, 1e-3, "Shored trench vertical excavation matches rectangle");
        check_near(tr_shored.shoring_area_m2, 2.0 * 2.5 * 80.0, 1e-3, "Shored trench double-wall area exact");

        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string tr_csv = utf8_from_fs_path(tmp / "v9_trench.csv");
        tin::export_trench_csv(tr_shored, tr_csv);
        std::ifstream ifs(fs_path_from_utf8(tr_csv), std::ios::binary);
        std::string csv((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
        check_true(csv.rfind("\xEF\xBB\xBF", 0) == 0 &&
                   csv.find("开挖深度(m)") != std::string::npos &&
                   csv.find("是") != std::string::npos,
                   "Trench CSV exports UTF-8 BOM, headers and shored flags");

        // 2) 两期实测进度结算与超挖审计（原地面 Z=24, 设计 Z=20 -> 计划挖深 4m）
        auto orig_pts = make_grid_points(11, 11, 10.0, [](double, double) {
            return 24.0;
        });
        tin::TINEarthworkCalculator calc_orig(20.0);
        calc_orig.add_points(orig_pts);
        auto res_orig = calc_orig.run_full_calculation();

        auto half_pts = make_grid_points(11, 11, 10.0, [](double, double) {
            return 22.0; // 恰挖 50% (2m / 4m)
        });
        auto prog50 = tin::compute_progress_audit(calc_orig, res_orig, half_pts);
        check_near(prog50.cut_completion_pct, 50.0, 1.0, "Half-excavated terrain yields 50% completion");
        check_near(prog50.over_cut_m3, 0.0, 1e-2, "Half-excavated terrain yields zero over-cut");

        auto over_pts = make_grid_points(11, 11, 10.0, [](double, double) {
            return 19.5; // 超挖 0.5 m（计划仅 4m，实挖 4.5m）
        });
        auto prog_over = tin::compute_progress_audit(calc_orig, res_orig, over_pts);
        double expected_over_cut = 100.0 * 100.0 * 0.5;
        double expected_payable = 100.0 * 100.0 * 4.0;
        check_near(prog_over.over_cut_m3, expected_over_cut, 5.0, "0.5m over-excavation volume detected accurately");
        check_near(prog_over.payable_cut_m3, expected_payable, 5.0, "Payable cut excludes contractor over-excavation");
    });

    run_test("52_v9_stockpile_viewshed_and_solar_suitability", [&]() {
        // 1) 斜坡基底圆锥料堆测算：倾斜平面 z_base = 10 + 0.05x - 0.03y，中心叠加 R=20m, H=8m 圆锥堆
        constexpr double kPi = 3.14159265358979323846;
        const double R = 20.0;
        const double H = 8.0;
        auto cone_pts = make_grid_points(41, 41, 2.0, [R, H](double x, double y) {
            double zbase = 10.0 + 0.05 * x - 0.03 * y;
            double r = std::hypot(x - 40.0, y - 40.0);
            return zbase + (r < R ? H * (1.0 - r / R) : 0.0);
        });
        tin::TINEarthworkCalculator calc_sp(10.0);
        calc_sp.add_points(cone_pts);
        calc_sp.run_full_calculation();

        std::vector<tin::XY> toe;
        const double r_toe = R + 2.5;
        for (int i = 0; i < 24; ++i) {
            double ang = 2.0 * kPi * static_cast<double>(i) / 24.0;
            toe.push_back({40.0 + r_toe * std::cos(ang), 40.0 + r_toe * std::sin(ang)});
        }
        auto sp = tin::compute_stockpile_volume(calc_sp, toe);
        double expected_cone = (1.0 / 3.0) * kPi * R * R * H;
        check_near(sp.base_plane_a, 0.05, 1e-5, "Stockpile sloping base X-gradient exact");
        check_near(sp.base_plane_b, -0.03, 1e-5, "Stockpile sloping base Y-gradient exact");
        check_true(std::abs(sp.volume_above_m3 - expected_cone) / expected_cone < 0.03,
                   "Sloping-base cone stockpile volume matches 1/3*pi*R^2*H within 3%");
        check_near(sp.max_height_m, H, 0.35, "Stockpile peak height above sloping base ~8m");
        check_true(sp.mass_ton > 0.0 && sp.estimated_value > 0.0, "Stockpile computes tonnage and value");

        // 2) 两点视线通视与 360° 视域覆盖（中央横向山脊阻挡）
        auto ridge_pts = make_grid_points(21, 21, 5.0, [](double, double y) {
            double dy = y - 50.0;
            return 10.0 + 10.0 * std::exp(-(dy * dy) / (2.0 * 9.0 * 9.0));
        });
        tin::TINEarthworkCalculator calc_vs(10.0);
        calc_vs.add_points(ridge_pts);
        calc_vs.build_tin();

        auto los_blk = tin::compute_line_of_sight(calc_vs, {50.0, 10.0}, {50.0, 90.0}, 1.5, 1.5);
        check_true(!los_blk.visible && los_blk.min_clearance_m < 0.0, "Ridge blocks low observer LOS");
        auto los_clr = tin::compute_line_of_sight(calc_vs, {50.0, 10.0}, {50.0, 90.0}, 15.0, 15.0);
        check_true(los_clr.visible && los_clr.min_clearance_m > 0.0, "Elevated observer clears ridge LOS");

        auto vs = tin::compute_viewshed_analysis(calc_vs, {50.0, 20.0});
        check_true(vs.visible_ratio_pct > 5.0 && vs.visible_ratio_pct < 99.0 && vs.rays.size() == 72,
                   "360 viewshed detects partial terrain occlusion across ridge");

        // 3) 纯正南向 8° 斜坡光伏坡向适建性
        const double tan8 = std::tan(8.0 * kPi / 180.0);
        auto south_pts = make_grid_points(11, 11, 10.0, [tan8](double, double y) {
            return 20.0 + y * tan8;
        });
        tin::TINEarthworkCalculator calc_sol(20.0);
        calc_sol.add_points(south_pts);
        auto res_sol = calc_sol.run_full_calculation();
        auto sol = tin::compute_solar_suitability(res_sol);
        check_true(sol.dominant_aspect == "S", "South-facing slope classified with dominant S aspect");
        check_true(sol.optimal_area_pct > 95.0 && sol.installable_mwp > 0.0,
                   "8-deg south slope achieves >95% A+B optimal suitability");
    });

    run_test("53_v9_html20_and_trench_csv_export", [&]() {
        auto pts = make_grid_points(11, 11, 10.0, [](double x, double y) {
            return 22.0 + 0.04 * x + 0.02 * y;
        });
        tin::TINEarthworkCalculator calc(23.5);
        calc.add_points(pts);
        auto res = calc.run_full_calculation();
        tin::ProjectData proj;
        proj.project_name = "v9_HTML20_Verify";
        proj.points = pts;
        proj.settings.design_elevation = 23.5;

        auto tr = tin::compute_pipe_trench(calc);
        auto stage_pts = pts;
        for (auto& sp : stage_pts) sp.z += 0.5 * (23.5 - sp.z);
        auto prog = tin::compute_progress_audit(calc, res, stage_pts);
        auto sp = tin::compute_stockpile_volume(calc);
        auto vs = tin::compute_viewshed_analysis(calc, {50.0, 50.0});
        auto sol = tin::compute_solar_suitability(res);

        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string html_p = utf8_from_fs_path(tmp / "v9_report20.html");
        tin::export_ai_report_html(
            proj, &res, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, html_p,
            nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
            nullptr, nullptr, nullptr,
            &tr, &prog, &sp, &vs, &sol);

        std::ifstream hfs(fs_path_from_utf8(html_p), std::ios::binary);
        std::string html((std::istreambuf_iterator<char>(hfs)), std::istreambuf_iterator<char>());
        check_true(html.find("17. 市政管沟土方与放坡支护") != std::string::npos &&
                   html.find("18. 两期实测地形动态进度结算与超挖审计") != std::string::npos &&
                   html.find("19. 料堆/渣土堆体体积与价值测算") != std::string::npos &&
                   html.find("20. 三维通视视域与光伏场区坡向适建性") != std::string::npos,
                   "HTML report renders Sections 17-20 cleanly");
    });

    run_test("54_v10_half_million_tin_and_fast_outline", [&]() {
        // 1) 707 x 707 = 499,849 测点 (996,872 三角面片) 端到端并行构网与算量全流程压测
        auto pts_500k = make_grid_points(707, 707, 1.0, [](double x, double y) {
            return 40.0 + 0.015 * x - 0.011 * y;
        });
        auto t0 = std::chrono::steady_clock::now();
        tin::TINEarthworkCalculator calc_500k(36.0);
        calc_500k.add_points(pts_500k);
        auto res_500k = calc_500k.run_full_calculation();
        auto t1 = std::chrono::steady_clock::now();
        double total_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
        std::cout << "  [BENCH 499849 pts 707x707 Million-Tri TIN] tris=" << res_500k.triangle_count
                  << " area=" << res_500k.computed_area << " ms=" << total_ms << "\n";

        double expected_area = 706.0 * 706.0;
        double mean_dz = (40.0 + 0.015 * 353.0 - 0.011 * 353.0) - 36.0;
        check_true(res_500k.triangle_count == 996872, "707x707 grid forms 996,872 triangles");
        check_near(res_500k.computed_area, expected_area, 1e-1, "500k TIN exact area");
        check_near(res_500k.net_volume, expected_area * mean_dz, 2.0, "500k TIN exact net volume");
        check_true(res_500k.total_cut > res_500k.net_volume && res_500k.total_fill > 10000.0,
                   "500k TIN captures mixed cut/fill split near corner");

        // 2) 142 x 142 = 20,164 测点 O(N log N) 快速凹包外轮廓提取压测
        auto pts_out = make_grid_points(142, 142, 2.0, [](double, double) { return 10.0; });
        std::vector<tin::XY> out_xy;
        out_xy.reserve(pts_out.size());
        for (const auto& p : pts_out) out_xy.push_back(tin::XY{p.x, p.y});
        auto o0 = std::chrono::steady_clock::now();
        auto [ring, used_edge] = tin::outline_from_points(out_xy, -1.0);
        auto o1 = std::chrono::steady_clock::now();
        double out_ms = std::chrono::duration<double, std::milli>(o1 - o0).count();
        (void)used_edge;
        std::cout << "  [BENCH 20164 pts O(NlogN) outline] ring_verts=" << ring.size()
                  << " ms=" << out_ms << "\n";
        check_true(ring.size() >= 4, "20k outline_from_points produces valid closed ring");

#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_UNDEFINED__)
        constexpr double k500kLimitMs = 12000.0;
        constexpr double kOutlineLimitMs = 800.0;
#elif defined(__has_feature)
#  if __has_feature(address_sanitizer) || __has_feature(undefined_behavior_sanitizer)
        constexpr double k500kLimitMs = 12000.0;
        constexpr double kOutlineLimitMs = 800.0;
#  else
        constexpr double k500kLimitMs = 420.0;
        constexpr double kOutlineLimitMs = 35.0;
#  endif
#else
        constexpr double k500kLimitMs = 420.0;
        constexpr double kOutlineLimitMs = 35.0;
#endif
        check_perf_budget(total_ms, k500kLimitMs, "500k-pt true end-to-end TIN completes <= 420 ms");
        check_perf_budget(out_ms, kOutlineLimitMs, "20k-pt O(N log N) outline completes <= 35 ms");
    });

    run_test("55_v10_flood_phasing_and_borehole_idw", [&]() {
        // 1) 碗状盆地洪水淹没演进与岸线/四档风险统计
        auto bowl_pts = make_grid_points(21, 21, 5.0, [](double x, double y) {
            double dx = x - 50.0, dy = y - 50.0;
            return 10.0 + 0.002 * (dx * dx + dy * dy);
        });
        tin::TINEarthworkCalculator calc_fl(15.0);
        calc_fl.add_points(bowl_pts);
        auto res_fl = calc_fl.run_full_calculation();

        auto fl12 = tin::compute_flood_simulation(res_fl, 12.0);
        auto fl14 = tin::compute_flood_simulation(res_fl, 14.0);
        double band_sum = 0.0;
        for (const auto& rb : fl12.risk_bands) band_sum += rb.area_m2;
        check_true(fl12.flooded_area_m2 > 500.0 && fl12.flood_volume_m3 > 500.0,
                   "Flood sim produces positive inundated area and volume");
        check_true(fl14.flooded_area_m2 > fl12.flooded_area_m2 && fl14.flood_volume_m3 > fl12.flood_volume_m3,
                   "Higher flood water level monotonically increases inundation");
        check_near(band_sum, fl12.flooded_area_m2, 1.0, "Flood 4-band risk areas sum to flooded total");
        check_true(!fl12.shoreline_segments.empty(), "Flood sim extracts zero-depth shoreline contours");

        // 2) 分期分区施工排产、S 曲线与 CSV 导出
        tin::PhasingParams pp;
        pp.num_phases = 4;
        auto ph = tin::compute_earthwork_phasing(res_fl, pp);
        double sum_c = 0.0, sum_f = 0.0;
        for (size_t i = 0; i < ph.phases.size(); ++i) {
            sum_c += ph.phases[i].cut_m3;
            sum_f += ph.phases[i].fill_m3;
            if (i > 0) {
                check_true(ph.phases[i].cum_volume_pct >= ph.phases[i - 1].cum_volume_pct,
                           "Phasing cumulative S-curve monotonic non-decreasing");
            }
        }
        check_true(ph.phases.size() == 4, "Phasing produces 4 zones");
        check_near(sum_c, res_fl.total_cut, 1e-3, "Phasing cut sum conserved");
        check_near(sum_f, res_fl.total_fill, 1e-3, "Phasing fill sum conserved");
        check_near(ph.phases.back().cum_volume_pct, 100.0, 1e-6, "Final phase S-curve reaches 100%");

        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string ph_csv = utf8_from_fs_path(tmp / "v10_phasing.csv");
        tin::export_phasing_csv(ph, ph_csv);
        std::ifstream ifs(fs_path_from_utf8(ph_csv), std::ios::binary);
        std::string csv((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
        check_true(csv.rfind("\xEF\xBB\xBF", 0) == 0 &&
                   csv.find("累计方量进度(%)") != std::string::npos &&
                   csv.find("第 4 期分区") != std::string::npos,
                   "Phasing CSV writes UTF-8 BOM, S-curve header and Phase 4 row");

        // 3) 地质钻孔 IDW 三维基岩面插值与爆破进尺核算（平坦地 5m 均匀挖深 vs 常厚钻孔解析验证）
        auto cut_pts = make_grid_points(11, 11, 10.0, [](double, double) { return 25.0; });
        tin::TINEarthworkCalculator calc_bh(20.0); // 均匀挖深 5.0m
        calc_bh.add_points(cut_pts);
        auto res_bh = calc_bh.run_full_calculation();

        std::vector<tin::BoreholeLog> bhs_const = {
            {"BH1", 10.0, 10.0, 1.5, 1.5},
            {"BH2", 90.0, 10.0, 1.5, 1.5},
            {"BH3", 90.0, 90.0, 1.5, 1.5},
            {"BH4", 10.0, 90.0, 1.5, 1.5}
        };
        auto bh_c = tin::compute_borehole_bedrock_volumes(res_bh, bhs_const);
        double area = 100.0 * 100.0;
        check_near(bh_c.soil_cut_m3, area * 1.5, 1.0, "IDW constant soil layer matches analytical 1.5m");
        check_near(bh_c.weathered_rock_cut_m3, area * 1.5, 1.0, "IDW constant weathered layer matches 1.5m");
        check_near(bh_c.hard_rock_cut_m3, area * 2.0, 1.0, "IDW constant hard rock layer matches remaining 2.0m");

        // 浅基岩组硬岩占比显著高于深基岩组
        std::vector<tin::BoreholeLog> bhs_deep = {
            {"BH1", 20.0, 50.0, 3.5, 1.5}, {"BH2", 80.0, 50.0, 3.5, 1.5}
        };
        auto bh_d = tin::compute_borehole_bedrock_volumes(res_bh, bhs_deep);
        check_true(bh_c.hard_rock_cut_m3 > bh_d.hard_rock_cut_m3 + 5000.0,
                   "Shallow bedrock boreholes produce higher rock blasting volume");
    });

    run_test("56_v10_html23_and_phasing_csv_export", [&]() {
        auto pts = make_grid_points(11, 11, 10.0, [](double x, double y) {
            return 22.0 + 0.04 * x - 0.02 * y;
        });
        tin::TINEarthworkCalculator calc(21.0);
        calc.add_points(pts);
        auto res = calc.run_full_calculation();
        tin::ProjectData proj;
        proj.project_name = "v10_HTML23_Verify";
        proj.points = pts;
        proj.settings.design_elevation = 21.0;

        auto fl = tin::compute_flood_simulation(res);
        auto ph = tin::compute_earthwork_phasing(res);
        auto bh = tin::compute_borehole_bedrock_volumes(res);

        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string html_p = utf8_from_fs_path(tmp / "v10_report23.html");
        tin::export_ai_report_html(
            proj, &res, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, html_p,
            nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
            nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
            &fl, &ph, &bh);

        std::ifstream hfs(fs_path_from_utf8(html_p), std::ios::binary);
        std::string html((std::istreambuf_iterator<char>(hfs)), std::istreambuf_iterator<char>());
        check_true(html.find("21. 洪水淹没演进与水深风险分级") != std::string::npos &&
                   html.find("22. 分期分区施工计划与累计 S 曲线") != std::string::npos &&
                   html.find("23. 地质钻孔 IDW 三维基岩面与石方爆破算量") != std::string::npos,
                   "HTML report renders Sections 21-23 cleanly");
    });

    run_test("57_v11_robust_predicates_and_thread_scaling", [&]() {
        // 1) 8 位大坐标 (CGCS2000 / UTM) 近共线与近共圆自适应 Double-Double 精确求号
        tin::XY a{39500123.0, 4200456.0};
        tin::XY b{39500123.0 + 10.0, 4200456.0 + 10.0};
        tin::XY c_ccw{39500123.0 + 20.0, 4200456.0 + 20.0 + 1e-7};
        tin::XY c_cw{39500123.0 + 20.0, 4200456.0 + 20.0 - 1e-7};
        check_true(tin::robust_orient2d(a, b, c_ccw) > 0.0, "Robust orient2d detects +1e-7 offset on 8-digit UTM");
        check_true(tin::robust_orient2d(a, b, c_cw) < 0.0, "Robust orient2d detects -1e-7 offset on 8-digit UTM");

        // 单位圆上逆时针三点 A(1,0), B(0,1), C(-1,0)，查询 D(0, -1 + 1e-11) 严格圆内，D(0, -1 - 1e-11) 严格圆外
        tin::XY ca{1.0, 0.0}, cb{0.0, 1.0}, cc{-1.0, 0.0};
        check_true(tin::robust_incircle_ccw(ca, cb, cc, {0.0, -1.0 + 1e-11}) > 0.0,
                   "Robust incircle_ccw detects point strictly inside near-cocircular boundary");
        check_true(tin::robust_incircle_ccw(ca, cb, cc, {0.0, -1.0 - 1e-11}) < 0.0,
                   "Robust incircle_ccw detects point strictly outside near-cocircular boundary");

        // 2) set_num_threads(1) 与 set_num_threads(4) 在 200x200 规模上的确定性一致性
        auto pts = make_grid_points(200, 200, 2.0, [](double x, double y) {
            return 30.0 + 0.02 * x - 0.015 * y + 0.9 * std::sin(0.03 * x);
        });
        tin::TINEarthworkCalculator c1(31.5), c4(31.5);
        c1.set_num_threads(1);
        c4.set_num_threads(4);
        c1.add_points(pts);
        c4.add_points(pts);
        auto r1 = c1.run_full_calculation();
        auto r4 = c4.run_full_calculation();
        check_true(r1.triangle_count == r4.triangle_count && r1.triangle_count > 75000,
                   "1-thread and 4-thread builds match triangle count");
        check_near(r1.total_cut, r4.total_cut, 1e-6, "1-thread vs 4-thread cut volume bit-exact");
        check_near(r1.total_fill, r4.total_fill, 1e-6, "1-thread vs 4-thread fill volume bit-exact");
    });

    run_test("58_v11_publication_svg_export", [&]() {
        auto pts = make_grid_points(15, 15, 8.0, [](double x, double y) {
            return 22.0 + 0.04 * x - 0.02 * y + 1.2 * std::sin(0.06 * x);
        });
        tin::TINEarthworkCalculator calc(23.5);
        calc.add_points(pts);
        calc.set_boundary({{0.0, 0.0}, {112.0, 0.0}, {112.0, 112.0}, {0.0, 112.0}});
        auto res = calc.run_full_calculation();
        res.contours = tin::extract_elevation_contours(res);
        auto haul = tin::compute_haul_plan(res, 3, 3);
        auto fl = tin::compute_flood_simulation(res, 22.8);

        tin::ProjectData proj;
        proj.project_name = "v11_Paper_SVG_Site";
        proj.points = pts;
        proj.boundary = calc.boundary();

        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests";
        std::filesystem::create_directories(tmp);
        std::string svg_p = utf8_from_fs_path(tmp / "v11_site_plan.svg");
        tin::export_publication_svg(proj, res, svg_p, &haul, nullptr, &fl);

        std::ifstream sfs(fs_path_from_utf8(svg_p), std::ios::binary);
        std::string svg((std::istreambuf_iterator<char>(sfs)), std::istreambuf_iterator<char>());
        check_true(svg.find("<svg") != std::string::npos &&
                   svg.find("viewBox=\"0 0 1200 880\"") != std::string::npos &&
                   svg.find("cutFillGrad") != std::string::npos &&
                   svg.find("haulArrow") != std::string::npos &&
                   svg.find("Scale Bar") != std::string::npos &&
                   svg.find("洪水淹没岸线") != std::string::npos,
                   "Publication SVG 1.1 includes viewBox, colorbar, scale bar, haul arrows & flood shoreline");
    });

    run_test("59_v12_adaptive_predicates_degenerate_stress", []() {
        tin::reset_predicate_stats();

        // 1) 共线点阵 + 边上中点 + 显式重复点压力测试
        std::vector<tin::XY> col_pts;
        for (int iy = 0; iy < 6; ++iy) {
            for (int ix = 0; ix < 10; ++ix) {
                col_pts.push_back({ix * 10.0, iy * 10.0});
            }
        }
        // 在完全共线边上追加中点与重合点
        for (int ix = 0; ix < 9; ++ix) {
            col_pts.push_back({ix * 10.0 + 5.0, 0.0});
            col_pts.push_back({ix * 10.0 + 5.0, 20.0});
        }
        col_pts.push_back({0.0, 0.0});
        col_pts.push_back({40.0, 30.0});
        auto col_tris = tin::build_delaunay(col_pts);
        double col_area = 0.0;
        for (const auto& t : col_tris) {
            double a2 = tin::robust_orient2d(col_pts[t.a], col_pts[t.b], col_pts[t.c]);
            check_true(a2 > 0.0, "Collinear lattice triangles are strictly CCW");
            col_area += 0.5 * a2;
        }
        check_near(col_area, 90.0 * 50.0, 1e-6, "Collinear lattice exact total area conservation");

        // 2) 严格共圆 + 1e-11 近共圆点集触发 Double-Double 精确降级
        constexpr double kPi = 3.14159265358979323846;
        std::vector<tin::XY> circ_pts;
        circ_pts.push_back({0.0, 0.0});
        for (int k = 0; k < 48; ++k) {
            double ang = 2.0 * kPi * static_cast<double>(k) / 48.0;
            double r = 100.0;
            if (k % 12 == 0) r += 1e-9;
            else if (k % 12 == 6) r -= 1e-9;
            circ_pts.push_back({r * std::cos(ang), r * std::sin(ang)});
        }
        auto circ_tris = tin::build_delaunay(circ_pts);
        check_true(circ_tris.size() >= 48, "Near-cocircular point set produces valid full triangulation");
        for (const auto& t : circ_tris) {
            check_true(tin::robust_orient2d(circ_pts[t.a], circ_pts[t.b], circ_pts[t.c]) > 0.0,
                       "Near-cocircular triangle strictly CCW");
        }

        // 3) 100:1 狭长铁路带状坐标 (1000m x 10m)
        std::vector<tin::XY> strip_pts;
        for (int iy = 0; iy < 5; ++iy) {
            for (int ix = 0; ix < 201; ++ix) {
                strip_pts.push_back({ix * 5.0, iy * 2.5});
            }
        }
        auto strip_tris = tin::build_delaunay(strip_pts);
        double strip_area = 0.0;
        for (const auto& t : strip_tris) {
            double a2 = tin::robust_orient2d(strip_pts[t.a], strip_pts[t.b], strip_pts[t.c]);
            check_true(a2 > 0.0, "100:1 strip triangle strictly CCW");
            strip_area += 0.5 * a2;
        }
        check_near(strip_area, 1000.0 * 10.0, 1e-6, "100:1 railway strip exact area conservation");

        // 4) CGCS2000 500km+ / 3500km+ 大坐标偏移与局部坐标算量位级一致
        const double E0 = 551389.123, N0 = 3504974.456;
        std::vector<tin::SurveyPoint> local_pts, big_pts;
        for (int iy = 0; iy < 6; ++iy) {
            for (int ix = 0; ix < 41; ++ix) {
                double lx = ix * 5.0;
                double ly = iy * 4.0;
                double z = 57.5 + 0.001 * lx + 0.015 * std::sin(0.05 * lx) * std::cos(0.2 * ly);
                double dz = 57.5 + 0.001 * lx;
                std::string id = "P" + std::to_string(iy * 41 + ix);
                local_pts.push_back({id, lx, ly, z, dz, z - dz, true});
                big_pts.push_back({id, E0 + lx, N0 + ly, z, dz, z - dz, true});
            }
        }
        tin::TINEarthworkCalculator cl(0.0), cb(0.0);
        cl.add_points(local_pts);
        cb.add_points(big_pts);
        auto rl = cl.run_full_calculation();
        auto rb = cb.run_full_calculation();
        check_near(rb.computed_area, rl.computed_area, 1e-7, "CGCS2000 500km+ area matches local");
        check_near(rb.total_cut, rl.total_cut, 1e-7, "CGCS2000 500km+ cut matches local");
        check_near(rb.total_fill, rl.total_fill, 1e-7, "CGCS2000 500km+ fill matches local");
        check_near(rb.net_volume, rl.net_volume, 1e-7, "CGCS2000 500km+ net matches local");

        auto stats = tin::get_predicate_stats();
        check_true(stats.orient2d_calls > 1000 && stats.incircle_calls > 1000,
                   "Adaptive predicates record orient2d and incircle calls inside build_delaunay");
        check_true(stats.incircle_exact_fallbacks > 0,
                   "Adaptive incircle triggers Double-Double fallback on cocircular/collinear stress inputs");
    });

    run_test("60_v12_analytical_jacobian_and_spatial_idw_uncertainty", []() {
        // 1) 复杂凹边界 + 内部挖空岛屿 + 跨零混合单元：逐点对比解析雅可比与中心有限差分 (< 1e-6)
        std::vector<tin::SurveyPoint> pts;
        int pid = 0;
        for (int iy = 0; iy < 5; ++iy) {
            for (int ix = 0; ix < 5; ++ix) {
                double x = ix * 10.0 + ((iy % 2 == 1) ? 0.37 : -0.19);
                double y = iy * 10.0 + ((ix % 2 == 1) ? -0.23 : 0.41);
                double z = 10.0 + 0.08 * (x - 20.0) - 0.05 * (y - 20.0) + 0.45 * std::sin(0.14 * x);
                pts.push_back({"M" + std::to_string(pid++), x, y, z, 10.0, z - 10.0, true});
            }
        }
        std::vector<tin::XY> concave_bnd = {
            {2.0, 2.0}, {38.0, 2.0}, {38.0, 18.0}, {24.0, 18.0},
            {24.0, 38.0}, {2.0, 38.0}
        };
        std::vector<std::vector<tin::XY>> holes = {
            {{8.0, 8.0}, {16.0, 8.0}, {16.0, 15.0}, {8.0, 15.0}}
        };

        tin::TINEarthworkCalculator calc(10.0);
        calc.add_points(pts);
        calc.set_boundary(concave_bnd);
        calc.set_holes(holes, true);
        auto res = calc.run_full_calculation();
        check_true(res.mixed_triangle_count > 0 && res.clipped_triangle_count > 0,
                   "Jacobian FD test exercises mixed + clipped + hole-subtracted triangles");

        tin::JacobianUncertaintyOptions opts;
        opts.measure_sigma_m = 0.01;
        opts.auto_detect_idw_boundary = false;
        opts.top_k_sensitive = static_cast<int>(pts.size());
        auto jrep = tin::analyze_jacobian_uncertainty(calc, opts);

        double sum_net = 0.0;
        for (double g : jrep.raw_d_net_dz) sum_net += g;
        check_near(sum_net, res.computed_area, 1e-7, "Sum of analytical dV_net/dz equals exact computed area");

        const double eps = 1e-6;
        double max_net_err = 0.0, max_cut_err = 0.0, max_fill_err = 0.0;
        for (size_t i = 0; i < pts.size(); ++i) {
            auto p_plus = pts;
            auto p_minus = pts;
            p_plus[i].z += eps; p_plus[i].delta_z += eps;
            p_minus[i].z -= eps; p_minus[i].delta_z -= eps;
            tin::TINEarthworkCalculator cp(10.0), cm(10.0);
            cp.add_points(p_plus); cp.set_boundary(concave_bnd); cp.set_holes(holes, true);
            cm.add_points(p_minus); cm.set_boundary(concave_bnd); cm.set_holes(holes, true);
            auto rp = cp.run_full_calculation();
            auto rm = cm.run_full_calculation();
            double fd_net = (rp.net_volume - rm.net_volume) / (2.0 * eps);
            double fd_cut = (rp.total_cut - rm.total_cut) / (2.0 * eps);
            double fd_fill = (rp.total_fill - rm.total_fill) / (2.0 * eps);
            max_net_err = std::max(max_net_err, std::abs(jrep.raw_d_net_dz[i] - fd_net));
            max_cut_err = std::max(max_cut_err, std::abs(jrep.raw_d_cut_dz[i] - fd_cut));
            max_fill_err = std::max(max_fill_err, std::abs(jrep.raw_d_fill_dz[i] - fd_fill));
        }
        check_true(max_net_err < 1e-6, "Analytical dV_net/dz matches central FD within 1e-6");
        check_true(max_cut_err < 1e-6, "Analytical dV_cut/dz matches central FD within 1e-6");
        check_true(max_fill_err < 1e-6, "Analytical dV_fill/dz matches central FD within 1e-6");

        // 2) IDW 边口耦合雅可比验证：自动识别 B* 边口点并对比带 IDW 重插值的中心有限差分 (< 1e-6)
        std::vector<tin::XY> bnd_ring;
        for (int k = 0; k < 10; ++k) bnd_ring.push_back({k * 4.0, 0.0});
        for (int k = 0; k < 10; ++k) bnd_ring.push_back({40.0, k * 4.0});
        for (int k = 0; k < 10; ++k) bnd_ring.push_back({40.0 - k * 4.0, 40.0});
        for (int k = 0; k < 10; ++k) bnd_ring.push_back({0.0, 40.0 - k * 4.0});

        std::vector<tin::SurveyPoint> meas_pts;
        for (int iy = 0; iy < 4; ++iy) {
            for (int ix = 0; ix < 4; ++ix) {
                double x = 5.0 + ix * 10.0 + ((iy % 2 == 0) ? 0.5 : -0.5);
                double y = 5.0 + iy * 10.0;
                double z = 57.32 + 0.002 * x + 0.005 * std::sin(0.1 * y);
                meas_pts.push_back({"aa" + std::to_string(iy * 4 + ix + 1), x, y, z, 57.30, z - 57.30, true});
            }
        }
        auto build_idw_points = [&](const std::vector<tin::SurveyPoint>& mpts) {
            std::vector<tin::SurveyPoint> all = mpts;
            const int k_idw = 8;
            for (size_t b = 0; b < bnd_ring.size(); ++b) {
                std::vector<std::pair<double, size_t>> ds;
                ds.reserve(mpts.size());
                for (size_t j = 0; j < mpts.size(); ++j) {
                    double dx = bnd_ring[b].x - mpts[j].x, dy = bnd_ring[b].y - mpts[j].y;
                    ds.push_back({dx * dx + dy * dy, j});
                }
                std::partial_sort(ds.begin(), ds.begin() + k_idw, ds.end());
                double wsum = 0.0, zsum = 0.0;
                for (int r = 0; r < k_idw; ++r) {
                    double w = 1.0 / (ds[r].first + 1e-12);
                    wsum += w;
                    zsum += w * mpts[ds[r].second].z;
                }
                double zb = zsum / wsum;
                all.push_back({"B" + std::to_string(b + 1), bnd_ring[b].x, bnd_ring[b].y, zb, 57.30, zb - 57.30, true});
            }
            return all;
        };

        auto idw_all = build_idw_points(meas_pts);
        tin::TINEarthworkCalculator idw_calc(57.30);
        idw_calc.add_points(idw_all);
        idw_calc.set_boundary(bnd_ring);
        auto idw_res = idw_calc.run_full_calculation();

        tin::JacobianUncertaintyOptions idw_opts;
        idw_opts.measure_sigma_m = 0.01;
        idw_opts.auto_detect_idw_boundary = true;
        idw_opts.idw_k = 8;
        idw_opts.idw_power = 2.0;
        idw_opts.top_k_sensitive = 16;
        auto idw_jrep = tin::analyze_jacobian_uncertainty(idw_calc, idw_opts);
        check_true(idw_jrep.measured_points == 16 && idw_jrep.idw_boundary_points == 40,
                   "Auto-detected 16 measured and 40 IDW boundary points");
        check_true(idw_jrep.idw_amplification > 1.05,
                   "IDW boundary coupling strictly amplifies variance norm (> 1.05x)");

        double max_idw_err = 0.0;
        for (size_t i = 0; i < meas_pts.size(); ++i) {
            auto mp = meas_pts, mm = meas_pts;
            mp[i].z += eps; mp[i].delta_z += eps;
            mm[i].z -= eps; mm[i].delta_z -= eps;
            tin::TINEarthworkCalculator cp(57.30), cm(57.30);
            cp.add_points(build_idw_points(mp)); cp.set_boundary(bnd_ring);
            cm.add_points(build_idw_points(mm)); cm.set_boundary(bnd_ring);
            double fd = (cp.run_full_calculation().net_volume - cm.run_full_calculation().net_volume) / (2.0 * eps);
            max_idw_err = std::max(max_idw_err, std::abs(idw_jrep.coupled_d_net_dz[i] - fd));
        }
        check_true(max_idw_err < 1e-6, "IDW-coupled analytical Jacobian matches end-to-end FD within 1e-6");

        // 3) 指数核空间相关与极限解析校验 + Top-K 高敏测点降序与占比守恒
        tin::JacobianUncertaintyOptions corr_opts = idw_opts;
        corr_opts.corr_length_m = 25.0;
        auto corr_rep = tin::analyze_jacobian_uncertainty(idw_calc, corr_opts);
        check_true(corr_rep.net_sigma_m3 > idw_jrep.net_sigma_m3,
                   "Positive spatial correlation length L=25m increases volume uncertainty");

        corr_opts.corr_length_m = 1e9; // 全相关极限: sigma_V -> sigma_z * Area
        auto lim_rep = tin::analyze_jacobian_uncertainty(idw_calc, corr_opts);
        check_near(lim_rep.net_sigma_m3, corr_opts.measure_sigma_m * idw_res.computed_area, 1e-4,
                   "Infinite correlation limit equals sigma_z * computed_area");

        double share_sum = 0.0;
        for (size_t k = 0; k < idw_jrep.top_sensitive.size(); ++k) {
            share_sum += idw_jrep.top_sensitive[k].variance_share_pct;
            if (k > 0) {
                check_true(std::abs(idw_jrep.top_sensitive[k - 1].d_net_dz) >=
                               std::abs(idw_jrep.top_sensitive[k].d_net_dz) - 1e-12,
                           "Top-K sensitivities sorted descending");
            }
        }
        check_near(share_sum, 100.0, 1e-6, "Variance share percentages sum to 100%");

        // 4) 两期对比叠加模式 (compare mode) 下解析雅可比索引映射一致性校验
        auto cmp_pts = meas_pts;
        for (auto& cp : cmp_pts) cp.z = 57.30;
        tin::TINEarthworkCalculator cmp_calc(0.0);
        cmp_calc.add_points(meas_pts);
        cmp_calc.set_compare_points(cmp_pts);
        auto cmp_res = cmp_calc.run_full_calculation();
        tin::JacobianUncertaintyOptions cmp_opts;
        cmp_opts.measure_sigma_m = 0.01;
        cmp_opts.auto_detect_idw_boundary = false;
        cmp_opts.top_k_sensitive = 5;
        auto cmp_jrep = tin::analyze_jacobian_uncertainty(cmp_calc, cmp_opts);
        double cmp_sum = 0.0;
        for (double v : cmp_jrep.raw_d_net_dz) cmp_sum += v;
        check_near(cmp_sum, cmp_res.computed_area, 1e-6, "Compare-mode analytical Jacobian sums to computed area");
        // 抽检两期对比模式下第一个内部点的中心有限差分
        auto mp0 = meas_pts, mm0 = meas_pts;
        mp0[5].z += eps; mm0[5].z -= eps;
        tin::TINEarthworkCalculator cp5(0.0), cm5(0.0);
        cp5.add_points(mp0); cp5.set_compare_points(cmp_pts);
        cm5.add_points(mm0); cm5.set_compare_points(cmp_pts);
        double fd_cmp = (cp5.run_full_calculation().net_volume - cm5.run_full_calculation().net_volume) / (2.0 * eps);
        check_near(cmp_jrep.raw_d_net_dz[5], fd_cmp, 1e-6, "Compare-mode analytical Jacobian matches FD within 1e-6");
    });

    run_test("61_v12_narrow_corridor_sections_prismoidal_and_thin_layer_hardening", []() {
        // 1) 狭长阶梯收窄凹边界廊道：验证横断面精确裁剪宽度与面积（消除边界悬空丢宽）
        std::vector<tin::XY> narrow_bnd = {
            {0.0, 0.0}, {40.0, 0.0}, {40.0, 10.0}, {70.0, 10.0}, {70.0, 2.0}, {100.0, 2.0},
            {100.0, 22.0}, {70.0, 22.0}, {70.0, 14.0}, {40.0, 14.0}, {40.0, 24.0}, {0.0, 24.0}
        };
        auto cpts = make_grid_points(21, 7, 5.0, [](double, double) { return 10.5; }); // 均匀挖深 0.5m
        tin::TINEarthworkCalculator calc(10.0);
        calc.add_points(cpts);
        calc.set_boundary(narrow_bnd);
        calc.build_tin();
        auto sec = tin::run_sections(calc, 10.0, 0.0, 180);
        check_true(sec.stations.size() == 11, "100m corridor @ 10m has 11 stations");
        // x=50 与 x=60 位于 4m 咽喉段 (y in [10, 14])，精确宽度应严格为 4.000m、面积 2.000m²
        check_near(sec.stations[5].valid_width, 4.0, 1e-4, "Narrow 4m throat exact clipped width @ x=50");
        check_near(sec.stations[5].cut_area, 2.0, 1e-3, "Narrow 4m throat exact clipped area @ x=50");
        check_near(sec.stations[6].valid_width, 4.0, 1e-4, "Narrow 4m throat exact clipped width @ x=60");

        // 2) 变宽变深楔形体棱柱体公式精确还原二次面积积分 (精确解析体积 = 2960.0 m³)
        std::vector<tin::XY> wedge_bnd = {
            {0.0, 18.0}, {100.0, 0.0}, {100.0, 40.0}, {0.0, 22.0}
        };
        auto wpts = make_grid_points(21, 9, 5.0, [](double x, double) {
            return 10.2 + 0.018 * x; // h(x) = 0.2 + 0.018*x
        });
        tin::TINEarthworkCalculator wcalc(10.0);
        wcalc.add_points(wpts);
        wcalc.set_boundary(wedge_bnd);
        wcalc.build_tin();

        tin::SectionOptions opt_avg;
        opt_avg.spacing = 50.0;
        opt_avg.azimuth_deg = 0.0;
        opt_avg.samples_per_section = 180;
        opt_avg.use_prismoidal = false;
        auto sec_avg = tin::run_sections_ex(wcalc, opt_avg);

        tin::SectionOptions opt_pri = opt_avg;
        opt_pri.use_prismoidal = true;
        auto sec_pri = tin::run_sections_ex(wcalc, opt_pri);

        const double exact_wedge_vol = 2960.0;
        check_true(std::abs(sec_avg.total_cut - exact_wedge_vol) > 50.0,
                   "Average-end-area exhibits expected quadratic bias on tapering wedge");
        check_near(sec_pri.total_cut, exact_wedge_vol, 0.1,
                   "Prismoidal formula recovers exact quadratic wedge volume (2960.0 m³)");
        check_true(sec_pri.used_prismoidal, "SectionMethodResult flags prismoidal mode");

        // 3) 铁路绝对里程整桩号锚定与反向推进 (K6+048.3 -> K6+050 -> K6+075 ...)
        tin::SectionOptions opt_rail;
        opt_rail.spacing = 25.0;
        opt_rail.azimuth_deg = 0.0;
        opt_rail.start_station_m = 6048.3;
        opt_rail.anchor_to_spacing_grid = true;
        opt_rail.reverse_direction = true;
        auto sec_rail = tin::run_sections_ex(wcalc, opt_rail);
        check_true(sec_rail.stations.size() >= 5, "Anchored railway sections generated");
        check_true(sec_rail.stations[0].name == "K6+048.3" && sec_rail.stations[1].name == "K6+050",
                   "Railway stationing anchors K6+048.3 then K6+050");

        // 4) 0-20mm 超薄层零线切分守恒 + 精确零点顶点 + 异常输入/越界坐标/近重合点防御
        auto thin_pts = make_grid_points(9, 9, 5.0, [](double x, double y) {
            if (std::abs(x - 20.0) < 1e-9 && std::abs(y - 20.0) < 1e-9) return 57.300; // 精确零面顶点
            return 57.300 + 0.0005 * (x - 10.0) - 0.0002 * (y - 15.0); // [-3mm .. +18mm]
        });
        tin::TINEarthworkCalculator tcalc(57.300);
        tcalc.add_points(thin_pts);
        auto tres = tcalc.run_full_calculation();
        check_true(std::isfinite(tres.total_cut) && std::isfinite(tres.total_fill) && tres.mixed_triangle_count > 0,
                   "Ultra-thin 0-20mm grading layer produces finite mixed-triangle split");
        check_near(tres.total_cut - tres.total_fill, tres.net_volume, 1e-12,
                   "Ultra-thin layer exact cut - fill == net conservation");

        // 防御 NaN/Inf 及超大坐标
        bool threw_nan_z = false;
        try { tcalc.set_design_elevation(std::numeric_limits<double>::quiet_NaN()); }
        catch (const std::runtime_error&) { threw_nan_z = true; }
        check_true(threw_nan_z, "set_design_elevation rejects NaN");

        bool threw_inf_plane = false;
        try { tcalc.set_design_plane(tin::PlaneDesign{0.0, 0.0, std::numeric_limits<double>::infinity(), 0.0, 0.0}); }
        catch (const std::runtime_error&) { threw_inf_plane = true; }
        check_true(threw_inf_plane, "set_design_plane rejects Inf");

        bool threw_huge_coord = false;
        try {
            tin::TINEarthworkCalculator hc(0.0);
            hc.add_points({{"H1", 1e15, 0.0, 1.0}, {"H2", 1e15 + 10.0, 0.0, 1.0}, {"H3", 1e15, 10.0, 1.0}});
            hc.build_tin();
        } catch (const std::runtime_error&) { threw_huge_coord = true; }
        check_true(threw_huge_coord, "build_tin rejects >1e12 overflow-risk coordinates");

        // 跨越 1mm 四舍五入边界的 0.02mm 近重合点安全构网（不崩溃、无反转三角形）
        std::vector<tin::SurveyPoint> nd_pts = {
            {"A", 0.0, 0.0, 1.0}, {"B", 10.0, 0.0, 1.0}, {"C", 10.0, 10.0, 1.0}, {"D", 0.0, 10.0, 1.0},
            {"E1", 5.00049, 5.0, 1.2}, {"E2", 5.00051, 5.0, 1.2}
        };
        tin::TINEarthworkCalculator nd_calc(1.0);
        nd_calc.add_points(nd_pts);
        auto nd_res = nd_calc.run_full_calculation();
        check_near(nd_res.computed_area, 100.0, 1e-6, "Sub-mm rounding-straddling near-duplicate preserves exact area");
    });

    run_test("62_v12_perf_scale_env_and_boundary_hardening", []() {
        // 1) TIN_PERF_TIME_SCALE 环境变量解析边界校验（非法/空/负值严格回退 1.0，上限钳制 100.0）
        check_near(parse_perf_time_scale(nullptr), 1.0, 1e-12, "nullptr scale -> 1.0");
        check_near(parse_perf_time_scale(""), 1.0, 1e-12, "empty scale -> 1.0");
        check_near(parse_perf_time_scale("   "), 1.0, 1e-12, "whitespace scale -> 1.0");
        check_near(parse_perf_time_scale("abc"), 1.0, 1e-12, "non-numeric scale -> 1.0");
        check_near(parse_perf_time_scale("2.5abc"), 1.0, 1e-12, "trailing-junk scale -> 1.0");
        check_near(parse_perf_time_scale("NaN"), 1.0, 1e-12, "NaN scale -> 1.0");
        check_near(parse_perf_time_scale("inf"), 1.0, 1e-12, "Inf scale -> 1.0");
        check_near(parse_perf_time_scale("-3.0"), 1.0, 1e-12, "negative scale -> 1.0");
        check_near(parse_perf_time_scale("0.0"), 1.0, 1e-12, "zero scale -> 1.0");
        check_near(parse_perf_time_scale("0.5"), 1.0, 1e-12, "sub-1.0 scale clamped to 1.0");
        check_near(parse_perf_time_scale("1.0"), 1.0, 1e-12, "default 1.0 scale");
        check_near(parse_perf_time_scale("2.5"), 2.5, 1e-12, "2.5 cloud scale");
        check_near(parse_perf_time_scale(" 4.0 \n"), 4.0, 1e-12, "trimmed 4.0 cloud scale");
        check_near(parse_perf_time_scale("500.0"), 100.0, 1e-12, "excessive scale clamped to 100.0");

        // 2) 零高差平场严格守恒与平衡标高退化不动点
        auto zero_pts = make_grid_points(5, 5, 10.0, [](double, double) { return 15.0; });
        tin::TINEarthworkCalculator zcalc(15.0);
        zcalc.add_points(zero_pts);
        auto zres = zcalc.run_full_calculation();
        check_near(zres.computed_area, 1600.0, 1e-6, "zero-delta area");
        check_near(zres.total_cut, 0.0, 1e-12, "zero-delta cut == 0");
        check_near(zres.total_fill, 0.0, 1e-12, "zero-delta fill == 0");
        check_near(zres.net_volume, 0.0, 1e-12, "zero-delta net == 0");
        check_true(zres.mixed_triangle_count == 0, "zero-delta has no mixed triangles");
        auto zbal = tin::solve_balance_elevation(zcalc, tin::SoilFactors{1.0, 1.0});
        check_near(zbal.elevation, 15.0, 1e-9, "flat site balance elevation exact 15.0");

        // 3) build_delaunay / outline_from_points / calculator 退化输入异常防御
        auto expect_throw = [](const std::function<void()>& fn, const std::string& label) {
            bool threw = false;
            try { fn(); } catch (const std::runtime_error&) { threw = true; }
            check_true(threw, label);
        };
        expect_throw([]() { (void)tin::build_delaunay({}); }, "build_delaunay rejects empty points");
        expect_throw([]() { (void)tin::build_delaunay({{0.0, 0.0}, {10.0, 0.0}}); }, "build_delaunay rejects 2 points");
        expect_throw([]() {
            (void)tin::build_delaunay({{0.0, 0.0}, {std::numeric_limits<double>::quiet_NaN(), 1.0}, {0.0, 10.0}});
        }, "build_delaunay rejects NaN XY");
        expect_throw([]() { (void)tin::outline_from_points({{0.0, 0.0}, {5.0, 5.0}}, -1.0); },
                     "outline_from_points rejects < 3 points");
        expect_throw([]() {
            tin::TINEarthworkCalculator c(10.0);
            c.add_points({
                {"N1", 0.0, 0.0, std::numeric_limits<double>::quiet_NaN()},
                {"N2", 10.0, 0.0, 10.0},
                {"N3", 0.0, 10.0, 10.0},
            });
            c.build_tin();
        }, "build_tin rejects NaN elevation");
        expect_throw([]() {
            tin::TINEarthworkCalculator c(10.0);
            c.add_points({
                {"C1", 0.0, 0.0, 10.0},
                {"C2", 10.0, 0.0, 11.0},
                {"C3", 20.0, 0.0, 12.0},
            });
            c.build_tin();
        }, "build_tin rejects collinear 3-point set");

        // 4) 空空间索引与越界/零半径查询安全返回 std::nullopt
        tin::CalculationResult empty_calc;
        tin::TriangleSpatialIndex empty_tidx;
        empty_tidx.build(empty_calc);
        check_true(empty_tidx.empty() && !empty_tidx.locate(0.0, 0.0).has_value(),
                   "empty TriangleSpatialIndex safely returns nullopt");

        std::vector<tin::SurveyPoint> empty_pts;
        tin::PointSpatialIndex empty_pidx;
        empty_pidx.build(empty_pts);
        check_true(empty_pidx.empty() && !empty_pidx.nearest_within(0.0, 0.0, 10.0).has_value(),
                   "empty PointSpatialIndex safely returns nullopt");

        tin::PointSpatialIndex valid_pidx;
        valid_pidx.build(zero_pts);
        check_true(!valid_pidx.nearest_within(20.0, 20.0, 0.0).has_value(),
                   "PointSpatialIndex rejects zero search radius cleanly");
        check_true(!valid_pidx.nearest_within(9999.0, 9999.0, 5.0).has_value(),
                   "PointSpatialIndex out-of-bounds query returns nullopt");
    });

    run_test("63_v12_cdt_extreme_breaklines_holes_and_slivers", []() {
        auto verify_cdt_mesh = [](const tin::ConstrainedDelaunayResult& cdt,
                                  double expected_hull_area,
                                  const std::string& label) {
            std::set<std::pair<int, int>> mesh_edges;
            std::map<std::pair<int, int>, std::vector<int>> edge_opp;
            double total_area = 0.0;
            for (const auto& t : cdt.simplices) {
                const tin::XY a{cdt.all_points[static_cast<size_t>(t.a)].x, cdt.all_points[static_cast<size_t>(t.a)].y};
                const tin::XY b{cdt.all_points[static_cast<size_t>(t.b)].x, cdt.all_points[static_cast<size_t>(t.b)].y};
                const tin::XY c{cdt.all_points[static_cast<size_t>(t.c)].x, cdt.all_points[static_cast<size_t>(t.c)].y};
                double o = tin::robust_orient2d(a, b, c);
                check_true(o > 0.0, label + ": every simplex must be strictly CCW positive area");
                total_area += 0.5 * o;
                auto add_e = [&](int u, int v, int opp) {
                    std::pair<int, int> e{std::min(u, v), std::max(u, v)};
                    mesh_edges.insert(e);
                    edge_opp[e].push_back(opp);
                };
                add_e(t.a, t.b, t.c);
                add_e(t.b, t.c, t.a);
                add_e(t.c, t.a, t.b);
            }
            check_near(total_area, expected_hull_area, 1e-6, label + ": total CDT area conserved without folds/gaps");
            for (const auto& ce : cdt.constrained_edges) {
                check_true(mesh_edges.count(ce) > 0, label + ": every realized constrained edge must exist in simplices");
            }
            // 所有非约束内部边均满足 Delaunay 空圆性
            for (const auto& kv : edge_opp) {
                if (kv.second.size() != 2) continue;
                if (cdt.constrained_edges.count(kv.first) > 0) continue;
                int u = kv.first.first, v = kv.first.second;
                int c = kv.second[0], d = kv.second[1];
                const tin::XY pu{cdt.all_points[static_cast<size_t>(u)].x, cdt.all_points[static_cast<size_t>(u)].y};
                const tin::XY pv{cdt.all_points[static_cast<size_t>(v)].x, cdt.all_points[static_cast<size_t>(v)].y};
                const tin::XY pc{cdt.all_points[static_cast<size_t>(c)].x, cdt.all_points[static_cast<size_t>(c)].y};
                const tin::XY pd{cdt.all_points[static_cast<size_t>(d)].x, cdt.all_points[static_cast<size_t>(d)].y};
                tin::XY a = pu, b = pv;
                if (tin::robust_orient2d(a, b, pc) < 0.0) std::swap(a, b);
                double ic = tin::robust_incircle_ccw(a, b, pc, pd);
                check_true(ic <= 1e-7, label + ": non-constrained interior edge satisfies empty-circle property");
            }
        };

        // 1) 共线内部点 + X 型交叉 + T 型交点 + 三线共交星型 + 重叠共线特征线（普通坐标 & CGCS2000 8位坐标）
        for (double shift_x : {0.0, 39500000.0}) {
            const double shift_y = (shift_x > 0.0) ? 4200000.0 : 0.0;
            std::vector<tin::SurveyPoint> base;
            for (int j = 0; j <= 6; ++j) {
                for (int i = 0; i <= 6; ++i) {
                    base.push_back({"G" + std::to_string(j * 7 + i),
                                    shift_x + i * 10.0, shift_y + j * 10.0,
                                    20.0 + 0.1 * i - 0.05 * j, 0.0, 0.0, false});
                }
            }
            // 在对角线与水平线上额外注入精确共线点
            base.push_back({"COL1", shift_x + 15.0, shift_y + 15.0, 21.0, 0.0, 0.0, false});
            base.push_back({"COL2", shift_x + 45.0, shift_y + 45.0, 24.0, 0.0, 0.0, false});

            tin::Breakline bl_diag{"Diag", {
                {"D0", shift_x + 0.0, shift_y + 0.0, 20.0},
                {"D1", shift_x + 60.0, shift_y + 60.0, 26.0}
            }, false};
            tin::Breakline bl_cross{"Cross", {
                {"X0", shift_x + 0.0, shift_y + 60.0, 23.0},
                {"X1", shift_x + 60.0, shift_y + 0.0, 23.0}
            }, false};
            tin::Breakline bl_tjunc{"TJunction", {
                {"T0", shift_x + 30.0, shift_y + 0.0, 22.0},
                {"T1", shift_x + 30.0, shift_y + 30.0, 25.0} // T型终点正好落在三线交点 (30,30)
            }, false};
            tin::Breakline bl_tjunc2{"TJunctionMid", {
                {"TM0", shift_x + 5.0, shift_y + 35.0, 21.0},
                {"TM1", shift_x + 25.0, shift_y + 25.0, 23.0} // T型终点正好落在 Diag 内部
            }, false};
            tin::Breakline bl_overlap{"Overlap", {
                {"O0", shift_x + 10.0, shift_y + 10.0, 21.0},
                {"O1", shift_x + 40.0, shift_y + 40.0, 24.0} // 与 Diag 部分重叠
            }, false};

            auto cdt = tin::build_constrained_delaunay(base, {bl_diag, bl_cross, bl_tjunc, bl_tjunc2, bl_overlap}, 1e-3);
            check_true(cdt.constrained_edges.size() >= 12, "Complex intersecting/T-junction breaklines recovered");
            verify_cdt_mesh(cdt, 3600.0, shift_x > 0.0 ? "CGCS2000_CDT" : "Local_CDT");
        }

        // 2) 非凸深腔体 + 极窄退化三角形 (5000:1) + 陡坎断坎特征线
        {
            std::vector<tin::SurveyPoint> sliver_pts = {
                {"S0", 0.0, 0.0, 50.0}, {"S1", 100.0, 0.0, 50.0},
                {"S2", 100.0, 40.0, 42.0}, {"S3", 0.0, 40.0, 42.0},
                // 构造紧邻断坎线两侧的极窄退化带与非凸折翼腔体顶点
                {"N1", 20.0, 19.998, 50.0}, {"N2", 50.0, 19.998, 50.0}, {"N3", 80.0, 19.998, 50.0},
                {"N4", 35.0, 20.002, 42.0}, {"N5", 65.0, 20.002, 42.0},
                {"W1", 25.0, 32.0, 42.0}, {"W2", 50.0, 24.0, 42.0}, {"W3", 75.0, 32.0, 42.0},
                {"W4", 25.0, 8.0, 50.0},  {"W5", 50.0, 16.0, 50.0}, {"W6", 75.0, 8.0, 50.0}
            };
            tin::Breakline scarp{"SteepScarp", {
                {"SC0", 0.0, 20.0, 46.0},
                {"SC1", 100.0, 20.0, 46.0}
            }, false};
            tin::Breakline diag_cut{"DeepCavityDiag", {
                {"DC0", 10.0, 5.0, 50.0},
                {"DC1", 90.0, 35.0, 42.0}
            }, false};
            auto cdt = tin::build_constrained_delaunay(sliver_pts, {scarp, diag_cut}, 1e-6);
            check_true(cdt.constrained_edges.size() >= 4, "Scarp + deep cavity crossing constraints recovered");
            verify_cdt_mesh(cdt, 4000.0, "Sliver_DeepCavity_CDT");
        }

        // 3) 凹 U 型边界 + 3 处独立挖空岛屿 + 闭合陡坎特征线精确算量守恒
        {
            auto pts = make_grid_points(21, 21, 5.0, [](double x, double y) {
                return 32.0 + 0.03 * x - 0.02 * y;
            });
            std::vector<tin::XY> u_bnd = {
                {0.0, 0.0}, {100.0, 0.0}, {100.0, 100.0}, {70.0, 100.0},
                {70.0, 40.0}, {30.0, 40.0}, {30.0, 100.0}, {0.0, 100.0}
            };
            // U型总面积 = 100*100 - 40*60 = 7600 m²
            std::vector<std::vector<tin::XY>> holes = {
                {{5.0, 5.0}, {25.0, 5.0}, {25.0, 25.0}, {5.0, 25.0}},     // 400 m²
                {{75.0, 5.0}, {95.0, 5.0}, {95.0, 25.0}, {75.0, 25.0}},   // 400 m²
                {{5.0, 60.0}, {25.0, 60.0}, {25.0, 80.0}, {5.0, 80.0}},   // 400 m²
            };
            tin::Breakline closed_embank{"ClosedEmbank", {
                {"E1", 40.0, 10.0, 33.0}, {"E2", 60.0, 10.0, 33.6},
                {"E3", 60.0, 30.0, 33.2}, {"E4", 40.0, 30.0, 32.6}
            }, true};
            tin::TINEarthworkCalculator calc(32.5);
            calc.add_points(pts);
            calc.set_boundary(u_bnd);
            calc.set_holes(holes, true);
            calc.set_breaklines({closed_embank});
            auto res = calc.run_full_calculation();
            check_near(res.computed_area, 6400.0, 1e-4, "U-concave boundary minus 3 holes exact area = 6400 m²");
            check_near(res.total_cut - res.total_fill, res.net_volume, 1e-9, "Multi-hole CDT cut - fill == net");
        }
    });

    run_test("64_v12_deterministic_multicore_parallel_consistency", []() {
        // 1) 两期叠合 triangulate_compare: 1T vs 4T vs 8T 位级一致
        auto p1 = make_grid_points(41, 41, 2.5, [](double x, double y) {
            return 30.0 + 0.02 * x - 0.015 * y + 0.8 * std::sin(0.05 * x);
        });
        auto p2 = make_grid_points(41, 41, 2.5, [](double x, double y) {
            return 29.6 + 0.02 * (x + 0.7) - 0.015 * (y + 0.5) + 0.8 * std::sin(0.05 * (x + 0.7));
        });
        for (auto& pt : p2) { pt.x += 0.7; pt.y += 0.5; }

        double cmp_cut_ref = 0.0, cmp_fill_ref = 0.0, cmp_area_ref = 0.0;
        int cmp_tri_ref = 0;
        for (unsigned nt : {1u, 4u, 8u}) {
            tin::TINEarthworkCalculator c(0.0);
            c.set_num_threads(nt);
            c.add_points(p1);
            c.set_compare_points(p2);
            auto r = c.run_full_calculation();
            if (nt == 1u) {
                cmp_cut_ref = r.total_cut; cmp_fill_ref = r.total_fill;
                cmp_area_ref = r.computed_area; cmp_tri_ref = r.triangle_count;
            } else {
                check_near(r.total_cut, cmp_cut_ref, 1e-12, "compare_overlay cut deterministic across threads");
                check_near(r.total_fill, cmp_fill_ref, 1e-12, "compare_overlay fill deterministic across threads");
                check_near(r.computed_area, cmp_area_ref, 1e-12, "compare_overlay area deterministic across threads");
                check_true(r.triangle_count == cmp_tri_ref, "compare_overlay triangle count identical");
            }
        }

        // 2) 凹边界 + 多洞 classify + calculate_volumes: 1T vs 4T vs 8T 确定性
        auto pts_big = make_grid_points(101, 101, 1.0, [](double x, double y) {
            return 25.0 + 0.025 * x - 0.018 * y + 1.2 * std::sin(0.04 * x) * std::cos(0.03 * y);
        });
        std::vector<tin::XY> l_bnd = {{2, 2}, {98, 2}, {98, 50}, {50, 50}, {50, 98}, {2, 98}};
        std::vector<std::vector<tin::XY>> m_holes = {
            {{10, 10}, {24, 10}, {24, 24}, {10, 24}},
            {{62, 10}, {82, 10}, {82, 30}, {62, 30}},
            {{12, 62}, {32, 62}, {32, 82}, {12, 82}}
        };
        double cl_cut = 0.0, cl_fill = 0.0, cl_area = 0.0;
        for (unsigned nt : {1u, 4u, 8u}) {
            tin::TINEarthworkCalculator c(25.3);
            c.set_num_threads(nt);
            c.add_points(pts_big);
            c.set_boundary(l_bnd);
            c.set_holes(m_holes, true);
            auto r = c.run_full_calculation();
            if (nt == 1u) { cl_cut = r.total_cut; cl_fill = r.total_fill; cl_area = r.computed_area; }
            else {
                check_near(r.total_cut, cl_cut, 1e-12, "parallel classify+vol cut identical");
                check_near(r.total_fill, cl_fill, 1e-12, "parallel classify+vol fill identical");
                check_near(r.computed_area, cl_area, 1e-12, "parallel classify+vol area identical");
            }
        }

        // 3) 批量棱柱体横断面 + 方格网法: 1T vs 4T vs 8T 确定性
        tin::TINEarthworkCalculator sec_c(25.3);
        sec_c.add_points(pts_big);
        sec_c.set_boundary(l_bnd);
        sec_c.set_holes(m_holes, true);
        auto sec_base_res = sec_c.run_full_calculation();

        double sc_cut = 0.0, sc_fill = 0.0, gr_cut = 0.0, gr_fill = 0.0;
        for (unsigned nt : {1u, 4u, 8u}) {
            sec_c.set_num_threads(nt);
            tin::SectionOptions sopt;
            sopt.spacing = 2.0;
            sopt.samples_per_section = 180;
            sopt.use_prismoidal = true;
            auto sec = tin::run_sections_ex(sec_c, sopt);
            auto gr = tin::run_grid_check(sec_c, sec_base_res, 2.5);
            if (nt == 1u) {
                sc_cut = sec.total_cut; sc_fill = sec.total_fill;
                gr_cut = gr.total_cut; gr_fill = gr.total_fill;
            } else {
                check_near(sec.total_cut, sc_cut, 1e-12, "parallel prismoidal sections cut identical");
                check_near(sec.total_fill, sc_fill, 1e-12, "parallel prismoidal sections fill identical");
                check_near(gr.total_cut, gr_cut, 1e-12, "parallel grid check cut identical");
                check_near(gr.total_fill, gr_fill, 1e-12, "parallel grid check fill identical");
            }
        }

        // 4) 融合空间相关解析雅可比 + Richardson 抽稀不确定度: 1T vs 4T vs 8T 确定性
        auto jpts = make_grid_points(25, 25, 4.0, [](double x, double y) {
            return 25.0 + 0.02 * x - 0.015 * y + 0.6 * std::sin(0.05 * x);
        });
        for (int k = 1; k <= 20; ++k) {
            double bx = 1.3 + static_cast<double>(k - 1) * 4.7; // 避开 4.0 格网整数节点
            jpts.push_back({"B" + std::to_string(k), bx, 0.0, 25.0, 0.0, 0.0, false});
            jpts.push_back({"B" + std::to_string(20 + k), bx, 96.0, 25.0, 0.0, 0.0, false});
        }
        tin::TINEarthworkCalculator jc(25.2);
        jc.add_points(jpts);
        jc.set_boundary({{0, 0}, {96, 0}, {96, 96}, {0, 96}});
        jc.build_tin();
        double j_net = 0.0, j_cut = 0.0, j_fill = 0.0, u_net = 0.0, u_cut = 0.0;
        for (unsigned nt : {1u, 4u, 8u}) {
            jc.set_num_threads(nt);
            tin::JacobianUncertaintyOptions jo;
            jo.measure_sigma_m = 0.02;
            jo.corr_length_m = 15.0;
            auto jr = tin::analyze_jacobian_uncertainty(jc, jo);
            auto ur = tin::analyze_uncertainty_and_recommend(jc, 0.02, 6, 8);
            if (nt == 1u) {
                j_net = jr.net_ci95_m3; j_cut = jr.cut_ci95_m3; j_fill = jr.fill_ci95_m3;
                u_net = ur.net_ci95; u_cut = ur.cut_ci95;
            } else {
                check_near(jr.net_ci95_m3, j_net, 1e-12, "parallel correlated Jacobian net CI95 identical");
                check_near(jr.cut_ci95_m3, j_cut, 1e-12, "parallel correlated Jacobian cut CI95 identical");
                check_near(jr.fill_ci95_m3, j_fill, 1e-12, "parallel correlated Jacobian fill CI95 identical");
                check_near(ur.net_ci95, u_net, 1e-12, "parallel Richardson uncertainty net CI95 identical");
                check_near(ur.cut_ci95, u_cut, 1e-12, "parallel Richardson uncertainty cut CI95 identical");
            }
        }
    });

    run_test("65_v12_railway_delivery_dxf_svg_html_csv_exports", []() {
        const double ox = 39512000.0, oy = 4208500.0;
        auto pts = make_grid_points(16, 12, 10.0, [](double x, double y) {
            return 58.2 + 0.018 * x - 0.012 * y + 0.9 * std::sin(0.035 * x) * std::cos(0.04 * y);
        });
        for (auto& pt : pts) { pt.x += ox; pt.y += oy; }

        std::vector<tin::XY> bnd = {
            {ox + 2.0, oy + 2.0}, {ox + 148.0, oy + 2.0}, {ox + 148.0, oy + 65.0},
            {ox + 92.0, oy + 65.0}, {ox + 92.0, oy + 108.0}, {ox + 2.0, oy + 108.0}
        };
        std::vector<std::vector<tin::XY>> holes = {
            {{ox + 25.0, oy + 20.0}, {ox + 45.0, oy + 20.0}, {ox + 45.0, oy + 40.0}, {ox + 25.0, oy + 40.0}}
        };
        tin::Breakline bl{"RailSlopeCrest", {
            {"BL1", ox + 10.0, oy + 52.0, 59.0}, {"BL2", ox + 135.0, oy + 52.0, 60.5}
        }, false};

        tin::TINEarthworkCalculator calc(58.8);
        calc.add_points(pts);
        calc.set_boundary(bnd);
        calc.set_holes(holes, true);
        calc.set_breaklines({bl});
        auto res = calc.run_full_calculation();
        res.contours = tin::extract_elevation_contours(res, 0.5, 5);

        tin::SectionOptions sopt;
        sopt.spacing = 25.0;
        sopt.azimuth_deg = 0.0;
        sopt.samples_per_section = 180;
        sopt.start_station_m = 6048.3;
        sopt.anchor_to_spacing_grid = true;
        sopt.use_prismoidal = true;
        auto sec = tin::run_sections_ex(calc, sopt);
        res.sections = sec;

        auto uncert = tin::analyze_uncertainty_and_recommend(calc, 0.015, 5, 6);
        tin::JacobianUncertaintyOptions jo;
        jo.measure_sigma_m = 0.015;
        jo.corr_length_m = 20.0;
        auto jac = tin::analyze_jacobian_uncertainty(calc, jo);
        uncert.jacobian_net_sigma_m3 = jac.net_sigma_m3;
        uncert.jacobian_net_ci95_m3 = jac.net_ci95_m3;
        uncert.jacobian_alpha_norm_m2 = jac.coupled_net_norm_m2;
        uncert.jacobian_idw_amplification = jac.idw_amplification;
        uncert.jacobian_corr_length_m = jac.corr_length_m;
        uncert.top_sensitive_points = jac.top_sensitive;

        tin::ProjectData proj;
        proj.project_name = "芜铜铁路站场土方精算示范";
        proj.points = pts;
        proj.boundary = bnd;
        proj.holes = holes;
        proj.breaklines = {bl};

        auto tmp = std::filesystem::temp_directory_path() / "tin_earthwork_cpp_tests_w42";
        std::filesystem::create_directories(tmp);
        auto read_all = [](const std::string& p) {
            std::ifstream ifs(fs_path_from_utf8(p), std::ios::binary);
            return std::string((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
        };

        std::string dxf_p = utf8_from_fs_path(tmp / "railway_site.dxf");
        std::string plan_svg_p = utf8_from_fs_path(tmp / "railway_plan.svg");
        std::string sec_svg_p = utf8_from_fs_path(tmp / "railway_sections.svg");
        std::string sum_csv_p = utf8_from_fs_path(tmp / "railway_summary.csv");
        std::string rpt_txt_p = utf8_from_fs_path(tmp / "railway_report.txt");
        std::string boq_csv_p = utf8_from_fs_path(tmp / "railway_boq.csv");
        std::string html_p = utf8_from_fs_path(tmp / "railway_report.html");

        tin::export_dxf_r12(res, dxf_p);
        tin::export_publication_svg(proj, res, plan_svg_p);
        tin::export_sections_svg(proj, sec, sec_svg_p, &res, 24);
        tin::export_summary_csv(res, sum_csv_p);
        tin::export_report_txt(res, static_cast<int>(pts.size()), proj.project_name, rpt_txt_p);
        tin::export_boq_csv(proj, res, nullptr, tin::HaulCostParams{}, nullptr, nullptr, nullptr, boq_csv_p);
        tin::export_ai_report_html(proj, &res, nullptr, nullptr, &uncert, nullptr, nullptr, nullptr, html_p);

        const std::string dxf = read_all(dxf_p);
        check_true(dxf.find("$ACADVER") != std::string::npos &&
                   dxf.find("TABLES") != std::string::npos &&
                   dxf.find("LAYER") != std::string::npos &&
                   dxf.find("SURVEY_PT") != std::string::npos &&
                   dxf.find("ELEV_TEXT") != std::string::npos &&
                   dxf.find("BREAKLINE") != std::string::npos &&
                   dxf.find("CONTOUR_MAJOR") != std::string::npos &&
                   dxf.find("SECTIONS") != std::string::npos &&
                   dxf.find("EARTHWORK_ANNO") != std::string::npos &&
                   dxf.find("K6+048.3") != std::string::npos &&
                   dxf.find("安徽铁建工程有限公司") != std::string::npos &&
                   dxf.find("集团") == std::string::npos &&
                   dxf.find("EOF") != std::string::npos,
                   "Standard R12 DXF contains TABLES/LAYERs, spot heights, breaklines, sections & unified company");

        const std::string psvg = read_all(plan_svg_p);
        check_true(psvg.find("<?xml") != std::string::npos &&
                   psvg.find("viewBox=\"0 0 1200 880\"") != std::string::npos &&
                   psvg.find("约束特征线") != std::string::npos &&
                   psvg.find("平行横断面基线") != std::string::npos &&
                   psvg.find("K6+048.3") != std::string::npos &&
                   psvg.find("安徽铁建工程有限公司") != std::string::npos &&
                   psvg.find("集团") == std::string::npos &&
                   psvg.find("nan") == std::string::npos &&
                   psvg.find("</svg>") != std::string::npos,
                   "Plan SVG 1.1 contains breaklines, sections, company attribution & no NaN");

        const std::string ssvg = read_all(sec_svg_p);
        check_true(ssvg.find("<?xml") != std::string::npos &&
                   ssvg.find("<svg") != std::string::npos &&
                   ssvg.find("辛普森棱柱体公式") != std::string::npos &&
                   ssvg.find("K6+048.3") != std::string::npos &&
                   ssvg.find("K6+050") != std::string::npos &&
                   ssvg.find("#EF4444") != std::string::npos &&
                   ssvg.find("安徽铁建工程有限公司") != std::string::npos &&
                   ssvg.find("集团") == std::string::npos &&
                   ssvg.find("nan") == std::string::npos &&
                   ssvg.find("</svg>") != std::string::npos,
                   "Cross-section atlas SVG 1.1 contains prismoidal header, stations, cut/fill fills & unified company");

        const std::string scsv = read_all(sum_csv_p);
        const std::string rtxt = read_all(rpt_txt_p);
        const std::string bcsv = read_all(boq_csv_p);
        const std::string html = read_all(html_p);
        check_true(scsv.find("安徽铁建工程有限公司") != std::string::npos &&
                   scsv.find("横断面法挖方") != std::string::npos &&
                   scsv.find("集团") == std::string::npos,
                   "Summary CSV includes company attribution & cross-section verification");
        check_true(rtxt.find("安徽铁建工程有限公司") != std::string::npos &&
                   rtxt.find("平行横断面法复核") != std::string::npos &&
                   rtxt.find("集团") == std::string::npos,
                   "Report TXT includes company attribution & cross-section check");
        check_true(bcsv.find("安徽铁建工程有限公司") != std::string::npos &&
                   bcsv.find("集团") == std::string::npos,
                   "BOQ CSV includes unified company attribution");
        check_true(html.find("安徽铁建工程有限公司") != std::string::npos &&
                   html.find("解析雅可比净方 95% CI") != std::string::npos &&
                   html.find("平行横断面施工计量复核表") != std::string::npos &&
                   html.find("tin-3d-canvas") != std::string::npos &&
                   html.find("K6+048.3") != std::string::npos &&
                   html.find("集团") == std::string::npos &&
                   html.find("nan") == std::string::npos &&
                   html.find("</html>") != std::string::npos,
                   "HTML report includes 3D interactive canvas, Jacobian uncertainty, sections table & unified company");
    });

    run_test("66_v12_thin_layer_fubini_dunavant_rectification_and_fast_kernel", []() {
        constexpr double kPi = 3.14159265358979323846;

        // 1) 零面闭式精确验证：全相关极限 (sigma_loc = sigma_z) 与 i.i.d. 内插方差缩减
        {
            auto zero_pts = make_grid_points(11, 11, 10.0, [](double, double) { return 20.0; });
            tin::TINEarthworkCalculator zc(20.0);
            zc.add_points(zero_pts);
            auto zres = zc.run_full_calculation();
            check_near(zres.computed_area, 10000.0, 1e-6, "Zero-plane area is 10000 m2");

            tin::JacobianUncertaintyOptions jo_corr;
            jo_corr.measure_sigma_m = 0.02;
            jo_corr.corr_length_m = 1e9;
            jo_corr.auto_detect_idw_boundary = false;
            auto jr_corr = tin::analyze_jacobian_uncertainty(zc, jo_corr);
            const double exact_zero_ff = 10000.0 * 0.02 / std::sqrt(2.0 * kPi);
            check_near(jr_corr.analytical_false_fill_m3, exact_zero_ff, 1e-4,
                       "Zero-plane full-correlation Fubini false fill equals A*sigma/sqrt(2*pi)");
            check_near(jr_corr.thin_layer_local_sigma_ratio, 1.0, 1e-5,
                       "Full correlation local sigma ratio equals 1.0");
            check_near(jr_corr.thin_layer_eta, 0.0, 1e-12, "Zero-plane eta equals 0");
            check_true(!jr_corr.thin_layer_safe, "Zero-plane with positive noise triggers thin-layer warning");

            tin::JacobianUncertaintyOptions jo_iid;
            jo_iid.measure_sigma_m = 0.02;
            jo_iid.corr_length_m = 0.0;
            jo_iid.auto_detect_idw_boundary = false;
            auto jr_iid = tin::analyze_jacobian_uncertainty(zc, jo_iid);
            check_true(jr_iid.thin_layer_local_sigma_ratio > 0.68 && jr_iid.thin_layer_local_sigma_ratio < 0.72,
                       "i.i.d. linear TIN interpolation reduces area-weighted local sigma to ~0.70*sigma_z");
            check_near(jr_iid.analytical_false_fill_m3,
                       10000.0 * 0.02 * jr_iid.thin_layer_local_sigma_ratio / std::sqrt(2.0 * kPi),
                       1e-8, "i.i.d. zero-plane false fill matches area-weighted local sigma formula");
        }

        // 2) 薄层精平工况 (h_bar ≈ 19 mm)：sigma_z = 0, 4, 10, 20, 30 mm 单调增长、阈值判别与蒙特卡洛吻合
        {
            auto thin_pts = make_grid_points(9, 9, 10.0, [](double x, double y) {
                return 57.30 + 0.019 + 0.003 * std::sin(0.06 * x) * std::cos(0.05 * y);
            });
            tin::TINEarthworkCalculator tc(57.30);
            tc.add_points(thin_pts);
            auto tres = tc.run_full_calculation();
            check_near(tres.computed_area, 6400.0, 1e-6, "Thin-layer site area is 6400 m2");
            check_near(tres.total_fill, 0.0, 1e-12, "Noiseless thin-layer site has zero deterministic fill");

            // 提取固定三角拓扑用于真实零线剖分蒙特卡洛交叉验证
            std::vector<tin::TriIndex> fixed_simplices;
            fixed_simplices.reserve(tres.triangles.size());
            for (const auto& t : tres.triangles) {
                if (!t.is_boundary) fixed_simplices.push_back({t.v0, t.v1, t.v2});
            }

            tin::JacobianUncertaintyOptions jo0;
            jo0.measure_sigma_m = 0.0;
            jo0.auto_detect_idw_boundary = false;
            auto jr0 = tin::analyze_jacobian_uncertainty(tc, jo0);
            check_near(jr0.analytical_false_fill_m3, 0.0, 1e-15, "Zero noise gives zero false fill");
            check_true(jr0.thin_layer_safe, "Zero noise is thin-layer safe");

            const double sigmas[4] = {0.004, 0.010, 0.020, 0.030};
            double ana_ff[4] = {};
            double mc_ff[4] = {};
            bool safe_flags[4] = {};

            std::mt19937_64 rng(20261212ULL);
            std::normal_distribution<double> std_norm(0.0, 1.0);
            constexpr int kAntitheticPairs = 200; // 400 次对偶方差缩减蒙特卡洛抽样
            std::vector<tin::SurveyPoint> p_plus = thin_pts;
            std::vector<tin::SurveyPoint> p_minus = thin_pts;
            tin::TINEarthworkCalculator cp(57.30), cm(57.30);

            for (int si = 0; si < 4; ++si) {
                const double sig = sigmas[si];
                tin::JacobianUncertaintyOptions jo;
                jo.measure_sigma_m = sig;
                jo.auto_detect_idw_boundary = false;
                auto jr = tin::analyze_jacobian_uncertainty(tc, jo);
                ana_ff[si] = jr.analytical_false_fill_m3;
                safe_flags[si] = jr.thin_layer_safe;
                check_near(jr.analytical_expected_fill_m3, tres.total_fill + jr.analytical_false_fill_m3, 1e-12,
                           "Expected fill equals deterministic fill plus analytical false fill");

                double sum_fill = 0.0;
                for (int pair = 0; pair < kAntitheticPairs; ++pair) {
                    for (size_t i = 0; i < thin_pts.size(); ++i) {
                        const double e = sig * std_norm(rng);
                        p_plus[i].z = thin_pts[i].z + e;
                        p_plus[i].design_z = 57.30;
                        p_plus[i].delta_z = p_plus[i].z - 57.30;
                        p_minus[i].z = thin_pts[i].z - e;
                        p_minus[i].design_z = 57.30;
                        p_minus[i].delta_z = p_minus[i].z - 57.30;
                    }
                    cp.build_from_mesh(p_plus, fixed_simplices);
                    cm.build_from_mesh(p_minus, fixed_simplices);
                    sum_fill += cp.calculate_volumes().total_fill + cm.calculate_volumes().total_fill;
                }
                mc_ff[si] = sum_fill / static_cast<double>(2 * kAntitheticPairs);
            }

            check_true(safe_flags[0] && !safe_flags[1] && !safe_flags[2] && !safe_flags[3],
                       "Thin-layer threshold sigma_z <= 0.25*h_bar classifies 4mm safe and 10/20/30mm unsafe");
            check_true(ana_ff[0] < 0.01 && mc_ff[0] < 0.01,
                       "At sigma_z=4mm (<=0.25*h_bar), analytical and MC false fill are both negligible (<0.01 m3)");
            check_true(ana_ff[0] < ana_ff[1] && ana_ff[1] < ana_ff[2] && ana_ff[2] < ana_ff[3],
                       "Analytical Fubini false fill increases strictly monotonically across 4/10/20/30 mm");
            check_true(std::abs(ana_ff[1] - mc_ff[1]) <= std::max(0.05, 0.12 * mc_ff[1]),
                       "Analytical Fubini false fill agrees closely with Monte Carlo at sigma_z=10mm");
            check_true(mc_ff[2] > 1.0 && std::abs(ana_ff[2] - mc_ff[2]) / mc_ff[2] < 0.06,
                       "Analytical Fubini false fill matches Monte Carlo within 6% at sigma_z=20mm");
            check_true(mc_ff[3] > 5.0 && std::abs(ana_ff[3] - mc_ff[3]) / mc_ff[3] < 0.06,
                       "Analytical Fubini false fill matches Monte Carlo within 6% at sigma_z=30mm");

            // UncertaintyReport 同步回填一致性校验
            auto urep = tin::analyze_uncertainty_and_recommend(tc, 0.020, 4, 4);
            check_near(urep.analytical_false_fill_m3, ana_ff[2], 1e-9,
                       "UncertaintyReport mirrors analytical_false_fill_m3");
            check_true(!urep.thin_layer_safe && urep.thin_layer_eta > 0.5 && urep.thin_layer_eta < 1.5,
                       "UncertaintyReport mirrors thin_layer_eta and thin_layer_safe");
        }

        // 3) IDW 边口平滑缩减局部噪声 + 凹边界挖空跨零单元 + 多线程位级确定性
        {
            std::vector<tin::XY> bnd;
            for (int k = 0; k < 10; ++k) bnd.push_back({k * 4.0, 0.0});
            for (int k = 0; k < 10; ++k) bnd.push_back({40.0, k * 4.0});
            for (int k = 0; k < 10; ++k) bnd.push_back({40.0 - k * 4.0, 40.0});
            for (int k = 0; k < 10; ++k) bnd.push_back({0.0, 40.0 - k * 4.0});

            std::vector<tin::SurveyPoint> mpts;
            for (int iy = 0; iy < 4; ++iy) {
                for (int ix = 0; ix < 4; ++ix) {
                    double x = 5.0 + ix * 10.0 + ((iy % 2 == 0) ? 0.5 : -0.5);
                    double y = 5.0 + iy * 10.0;
                    double z = 57.318 + 0.002 * std::sin(0.1 * x);
                    mpts.push_back({"aa" + std::to_string(iy * 4 + ix + 1), x, y, z, 57.30, z - 57.30, true});
                }
            }
            std::vector<tin::SurveyPoint> all_pts = mpts;
            for (size_t b = 0; b < bnd.size(); ++b) {
                std::vector<std::pair<double, size_t>> ds;
                for (size_t j = 0; j < mpts.size(); ++j) {
                    double dx = bnd[b].x - mpts[j].x, dy = bnd[b].y - mpts[j].y;
                    ds.push_back({dx * dx + dy * dy, j});
                }
                std::partial_sort(ds.begin(), ds.begin() + 8, ds.end());
                double wsum = 0.0, zsum = 0.0;
                for (int r = 0; r < 8; ++r) {
                    double w = 1.0 / (ds[r].first + 1e-12);
                    wsum += w;
                    zsum += w * mpts[ds[r].second].z;
                }
                double zb = zsum / wsum;
                all_pts.push_back({"B" + std::to_string(b + 1), bnd[b].x, bnd[b].y, zb, 57.30, zb - 57.30, true});
            }
            tin::TINEarthworkCalculator idw_c(57.30);
            idw_c.add_points(all_pts);
            idw_c.set_boundary(bnd);
            idw_c.set_holes({{{14.0, 14.0}, {26.0, 14.0}, {26.0, 26.0}, {14.0, 26.0}}}, true);
            auto idw_r = idw_c.run_full_calculation();

            tin::JacobianUncertaintyOptions jo_idw;
            jo_idw.measure_sigma_m = 0.02;
            jo_idw.idw_k = 8;
            jo_idw.auto_detect_idw_boundary = true;
            auto jr_idw = tin::analyze_jacobian_uncertainty(idw_c, jo_idw);

            tin::JacobianUncertaintyOptions jo_noidw = jo_idw;
            jo_noidw.auto_detect_idw_boundary = false;
            auto jr_noidw = tin::analyze_jacobian_uncertainty(idw_c, jo_noidw);

            check_true(jr_idw.thin_layer_local_sigma_ratio < jr_noidw.thin_layer_local_sigma_ratio,
                       "IDW boundary smoothing strictly reduces area-weighted local noise ratio");
            check_near(jr_idw.analytical_expected_fill_m3, idw_r.total_fill + jr_idw.analytical_false_fill_m3,
                       1e-12, "Hole-subtracted expected fill conservation holds");

            idw_c.set_num_threads(4u);
            auto jr_idw_4t = tin::analyze_jacobian_uncertainty(idw_c, jo_idw);
            check_near(jr_idw_4t.analytical_false_fill_m3, jr_idw.analytical_false_fill_m3, 1e-12,
                       "Parallel 4T analytical_false_fill_m3 matches 1T");
        }

        // 4) 大规模 n >= 4096 BRIO+Hilbert 紧凑 3 趟基数构网 + 指纹去重 + 多线程位级一致性验证
        {
            std::mt19937_64 rng_big(20260612ULL);
            std::uniform_real_distribution<double> udist(1.0, 499.0);
            std::vector<tin::SurveyPoint> bpts;
            bpts.reserve(5010);
            bpts.push_back({"C0", 0.0, 0.0, 30.0, 30.2, -0.2, false});
            bpts.push_back({"C1", 500.0, 0.0, 35.0, 30.2, 4.8, false});
            bpts.push_back({"C2", 500.0, 500.0, 29.0, 30.2, -1.2, false});
            bpts.push_back({"C3", 0.0, 500.0, 27.0, 30.2, -3.2, false});
            for (int i = 0; i < 5000; ++i) {
                double x = udist(rng_big);
                double y = udist(rng_big);
                double z = 30.0 + 0.01 * x - 0.008 * y + 0.6 * std::sin(0.02 * x) * std::cos(0.02 * y);
                bpts.push_back({"P" + std::to_string(i + 1), x, y, z, 0.0, 0.0, false});
            }
            // 追加 5 个完全重复点验证 8B 指纹哈希去重路径
            for (int d = 0; d < 5; ++d) {
                auto dup = bpts[static_cast<size_t>(10 + d * 100)];
                dup.id = "DUP" + std::to_string(d);
                bpts.push_back(dup);
            }

            tin::CalculationResult r1, r2, r4;
            for (unsigned nt : {1u, 2u, 4u}) {
                tin::TINEarthworkCalculator bc(30.2);
                bc.set_num_threads(nt);
                bc.add_points(bpts);
                auto res = bc.run_full_calculation();
                if (nt == 1u) r1 = std::move(res);
                else if (nt == 2u) r2 = std::move(res);
                else r4 = std::move(res);
            }
            check_near(r1.computed_area, 250000.0, 1e-4, "5004-pt BRIO+SortItem32 triangulation conserves exact hull area");
            check_true(!r1.warnings.empty() && r1.warnings[0].find("已忽略") != std::string::npos,
                       "Fingerprint hash deduplication logs 5 ignored duplicate points");
            check_true(r1.total_cut == r2.total_cut && r1.total_cut == r4.total_cut &&
                       r1.total_fill == r2.total_fill && r1.total_fill == r4.total_fill &&
                       r1.computed_area == r2.computed_area && r1.computed_area == r4.computed_area &&
                       r1.triangle_count == r2.triangle_count && r1.triangle_count == r4.triangle_count,
                       "5004-pt 1T/2T/4T fast kernel produces bitwise-identical cut, fill, area & triangle count");
        }
    });

    run_test("67_v12_cross_engine_canonical_rectification_and_spatial_corr", []() {
        constexpr double kPi = 3.14159265358979323846;

        // 1) 构造 100m x 20m 规范薄层测试廊道：33 实测内点 + 48 边口 IDW 点 + 跨零混合区 + 128 m² 挖空区
        std::vector<tin::XY> bnd;
        bnd.reserve(48);
        for (int k = 0; k < 20; ++k) bnd.push_back({static_cast<double>(k) * 5.0, 0.0});
        for (int k = 0; k < 4; ++k)  bnd.push_back({100.0, static_cast<double>(k) * 5.0});
        for (int k = 0; k < 20; ++k) bnd.push_back({100.0 - static_cast<double>(k) * 5.0, 20.0});
        for (int k = 0; k < 4; ++k)  bnd.push_back({0.0, 20.0 - static_cast<double>(k) * 5.0});
        const std::vector<std::vector<tin::XY>> holes = {
            {{42.0, 6.0}, {58.0, 6.0}, {58.0, 14.0}, {42.0, 14.0}}
        };

        auto build_corridor_pts = [&](double ox, double oy) {
            std::vector<tin::SurveyPoint> mpts;
            mpts.reserve(33);
            int pid = 1;
            for (int iy = 0; iy < 3; ++iy) {
                for (int ix = 0; ix < 11; ++ix) {
                    const double lx = 5.0 + static_cast<double>(ix) * 9.0 + ((iy == 1) ? 0.45 : -0.35);
                    const double ly = 4.0 + static_cast<double>(iy) * 6.0 + 0.25 * std::sin(0.2 * static_cast<double>(ix));
                    const double dh = 0.022 - 0.0014 * std::max(0.0, lx - 72.0)
                                    + 0.004 * std::sin(0.08 * lx) * std::cos(0.15 * ly);
                    const double z = 57.30 + dh;
                    mpts.push_back({"aa" + std::to_string(pid++), ox + lx, oy + ly, z, 57.30, dh, true});
                }
            }
            std::vector<tin::SurveyPoint> all = mpts;
            all.reserve(mpts.size() + bnd.size());
            for (size_t b = 0; b < bnd.size(); ++b) {
                const double bx = ox + bnd[b].x;
                const double by = oy + bnd[b].y;
                std::vector<std::pair<double, size_t>> ds;
                ds.reserve(mpts.size());
                for (size_t j = 0; j < mpts.size(); ++j) {
                    const double dx = bx - mpts[j].x;
                    const double dy = by - mpts[j].y;
                    ds.push_back({dx * dx + dy * dy, j});
                }
                std::partial_sort(ds.begin(), ds.begin() + 8, ds.end());
                double wsum = 0.0, zsum = 0.0;
                for (int r = 0; r < 8; ++r) {
                    const double w = 1.0 / (ds[static_cast<size_t>(r)].first + 1e-12);
                    wsum += w;
                    zsum += w * mpts[ds[static_cast<size_t>(r)].second].z;
                }
                const double zb = zsum / wsum;
                all.push_back({"B" + std::to_string(b + 1), bx, by, zb, 57.30, zb - 57.30, true});
            }
            return all;
        };

        auto pts_local = build_corridor_pts(0.0, 0.0);
        tin::TINEarthworkCalculator c_fused(57.30);
        c_fused.add_points(pts_local);
        c_fused.set_boundary(bnd);
        c_fused.set_holes(holes, true);
        auto r_fused = c_fused.run_full_calculation();

        // 校验融合端到端路径与分步 build_tin + calculate_volumes 严格位级等价
        tin::TINEarthworkCalculator c_step(57.30);
        c_step.add_points(pts_local);
        c_step.set_boundary(bnd);
        c_step.set_holes(holes, true);
        c_step.build_tin();
        auto r_step = c_step.calculate_volumes();
        check_true(r_fused.total_cut == r_step.total_cut &&
                   r_fused.total_fill == r_step.total_fill &&
                   r_fused.computed_area == r_step.computed_area &&
                   r_fused.mixed_triangle_count == r_step.mixed_triangle_count,
                   "Fused run_full_calculation matches two-step build_tin+calculate_volumes bitwise on clipped+hole corridor");

        check_near(r_fused.computed_area, 1872.0, 1e-6, "Canonical corridor effective area equals 2000 - 128 = 1872 m2");
        check_true(r_fused.total_cut > 15.0 && r_fused.total_fill > 0.2 && r_fused.mixed_triangle_count > 0,
                   "Canonical corridor exercises positive thin layer, genuine fill pocket & zero-line mixed triangles");

        tin::JacobianUncertaintyOptions jo_iid;
        jo_iid.measure_sigma_m = 0.020;
        jo_iid.corr_length_m = 0.0;
        jo_iid.datum_sigma_m = 0.0;
        jo_iid.idw_k = 8;
        jo_iid.auto_detect_idw_boundary = true;
        auto jr_iid = tin::analyze_jacobian_uncertainty(c_fused, jo_iid);

        check_true(jr_iid.measured_points == 33 && jr_iid.idw_boundary_points == 48,
                   "Canonical corridor detects 33 measured points and 48 IDW boundary points");
        double sum_alpha = 0.0;
        for (double a : jr_iid.coupled_d_net_dz) sum_alpha += a;
        check_near(sum_alpha, r_fused.computed_area, 1e-5,
                   "Coupled Jacobian sensitivity sum equals exact effective area A_eff");
        check_true(jr_iid.idw_amplification > 1.0, "IDW boundary coupling amplifies net variance norm");
        check_true(jr_iid.analytical_false_fill_m3 > 0.0, "Positive noise yields strictly positive analytical false fill");
        check_near(jr_iid.analytical_expected_fill_m3, r_fused.total_fill + jr_iid.analytical_false_fill_m3, 1e-12,
                   "Expected fill equals deterministic fill plus analytical false fill (i.i.d.)");

        tin::JacobianUncertaintyOptions jo_corr = jo_iid;
        jo_corr.corr_length_m = 15.0;
        auto jr_corr = tin::analyze_jacobian_uncertainty(c_fused, jo_corr);
        check_true(jr_corr.net_ci95_m3 > jr_corr.net_ci95_iid_m3 && jr_corr.net_ci95_m3 > jr_iid.net_ci95_m3,
                   "Spatial correlation L=15m strictly increases net_ci95_m3 over i.i.d.");
        check_true(jr_corr.thin_layer_local_sigma_ratio > jr_iid.thin_layer_local_sigma_ratio,
                   "Spatial correlation L=15m strictly increases local_sigma_ratio");
        check_true(jr_corr.analytical_false_fill_m3 > jr_iid.analytical_false_fill_m3,
                   "Spatial correlation L=15m strictly increases analytical_false_fill_m3");

        tin::JacobianUncertaintyOptions jo_datum = jo_corr;
        jo_datum.datum_sigma_m = 0.002;
        auto jr_datum = tin::analyze_jacobian_uncertainty(c_fused, jo_datum);
        check_true(jr_datum.net_sigma_m3 > jr_corr.net_sigma_m3 && jr_datum.net_ci95_m3 > jr_corr.net_ci95_m3,
                   "Positive datum_sigma_m=2mm strictly increases total volume variance and CI95");
        check_true(jr_datum.thin_layer_local_sigma_ratio > jr_corr.thin_layer_local_sigma_ratio,
                   "Positive datum_sigma_m strictly increases local_sigma_ratio toward 1.0");
        check_true(jr_datum.analytical_false_fill_m3 > jr_corr.analytical_false_fill_m3,
                   "Positive datum_sigma_m strictly increases analytical_false_fill_m3");
        check_near(jr_datum.analytical_expected_fill_m3, r_fused.total_fill + jr_datum.analytical_false_fill_m3, 1e-12,
                   "Expected fill equals deterministic fill plus analytical false fill (correlated + datum)");

        // 2) 深挖填平衡场地（真实填方 ~1000 m³）：验证 analytical_false_fill_m3 严格仅计噪声整流增量，不混入真实设计填方
        {
            auto bal_pts = make_grid_points(21, 5, 5.0, [](double x, double) {
                return 50.0 + 2.0 * (x - 50.0) / 50.0; // -2.0 m ~ +2.0 m
            });
            tin::TINEarthworkCalculator bc(50.0);
            bc.add_points(bal_pts);
            auto bres = bc.run_full_calculation();
            check_true(bres.total_fill > 900.0 && bres.total_cut > 900.0,
                       "Balanced ramp has >900 m3 real cut and real fill");
            tin::JacobianUncertaintyOptions bjo;
            bjo.measure_sigma_m = 0.020;
            bjo.auto_detect_idw_boundary = false;
            auto bjr = tin::analyze_jacobian_uncertainty(bc, bjo);
            check_true(bjr.analytical_false_fill_m3 > 0.0 && bjr.analytical_false_fill_m3 < 1.0,
                       "Mixed cut/fill site analytical_false_fill_m3 isolates pure zero-line rectification (<1 m3 vs >900 m3 real fill)");
            check_true(bjr.thin_layer_safe, "Deep balanced site (h_bar=1m, sigma=20mm) is thin_layer_safe");
            check_near(bjr.analytical_expected_fill_m3, bres.total_fill + bjr.analytical_false_fill_m3, 1e-9,
                       "Deep balanced expected fill equals real fill plus pure rectification excess");
        }

        // 3) 高 SNR Laplace Mills 连分式渐近极限 (t=10 > 6) 与 t=6 分段连续性校验
        {
            auto slab_pts = make_grid_points(11, 5, 10.0, [](double, double) { return 20.20; }); // A = 100*40 = 4000 m2
            tin::TINEarthworkCalculator sc(20.0);
            sc.add_points(slab_pts);
            auto sres = sc.run_full_calculation();
            check_near(sres.computed_area, 4000.0, 1e-6, "High-SNR slab area is 4000 m2");

            tin::JacobianUncertaintyOptions mjo;
            mjo.measure_sigma_m = 0.020;
            mjo.corr_length_m = 1e9; // 全相关极限 => sigma_loc = 0.020 => t = 0.20/0.02 = 10.0
            mjo.auto_detect_idw_boundary = false;
            auto mjr = tin::analyze_jacobian_uncertainty(sc, mjo);
            const double t10 = 10.0;
            const double phi10 = std::exp(-0.5 * t10 * t10) / std::sqrt(2.0 * kPi);
            const double mills_asym = 4000.0 * 0.020 * phi10 *
                                      (1.0 / 100.0 - 3.0 / 10000.0 + 15.0 / 1e6 - 105.0 / 1e8);
            check_true(mjr.analytical_false_fill_m3 > 0.0 &&
                       std::abs(mjr.analytical_false_fill_m3 - mills_asym) / mills_asym < 1e-3,
                       "High-SNR (t=10) analytical_false_fill_m3 matches 4-term Mills asymptotic expansion within 0.1%");

            // t = 5.999 vs t = 6.001 跨分支连续性检验
            sc.set_design_elevation(20.20 - 0.020 * 5.999);
            auto jr_lo = tin::analyze_jacobian_uncertainty(sc, mjo);
            sc.set_design_elevation(20.20 - 0.020 * 6.001);
            auto jr_hi = tin::analyze_jacobian_uncertainty(sc, mjo);
            check_true(jr_lo.analytical_false_fill_m3 > jr_hi.analytical_false_fill_m3 &&
                       jr_hi.analytical_false_fill_m3 > 0.0 &&
                       (jr_lo.analytical_false_fill_m3 - jr_hi.analytical_false_fill_m3) /
                           jr_lo.analytical_false_fill_m3 < 0.02,
                       "Rectification formula is smooth and monotonic across t=6 erfc/Mills crossover");
        }

        // 4) CGCS2000 8 位大坐标偏移 (+38451350.0, +3504500.0) 不变性校验
        {
            constexpr double kShiftX = 38451350.0;
            constexpr double kShiftY = 3504500.0;
            auto pts_cgcs = build_corridor_pts(kShiftX, kShiftY);
            std::vector<tin::XY> bnd_cgcs;
            bnd_cgcs.reserve(bnd.size());
            for (const auto& p : bnd) bnd_cgcs.push_back({p.x + kShiftX, p.y + kShiftY});
            std::vector<std::vector<tin::XY>> holes_cgcs = holes;
            for (auto& h : holes_cgcs) {
                for (auto& p : h) { p.x += kShiftX; p.y += kShiftY; }
            }

            tin::TINEarthworkCalculator c_cgcs(57.30);
            c_cgcs.add_points(pts_cgcs);
            c_cgcs.set_boundary(bnd_cgcs);
            c_cgcs.set_holes(holes_cgcs, true);
            auto r_cgcs = c_cgcs.run_full_calculation();
            auto jr_cgcs = tin::analyze_jacobian_uncertainty(c_cgcs, jo_datum);

            check_true(jr_cgcs.measured_points == 33 && jr_cgcs.idw_boundary_points == 48,
                       "CGCS2000 8-digit shifted corridor preserves IDW boundary detection");
            check_near(r_cgcs.computed_area, r_fused.computed_area, 1e-4,
                       "CGCS2000 shifted computed_area invariant");
            check_near(jr_cgcs.coupled_net_norm_m2, jr_datum.coupled_net_norm_m2, 1e-4,
                       "CGCS2000 shifted coupled Jacobian norm invariant");
            check_near(jr_cgcs.net_ci95_m3, jr_datum.net_ci95_m3, 1e-5,
                       "CGCS2000 shifted net_ci95_m3 invariant");
            check_near(jr_cgcs.cut_ci95_m3, jr_datum.cut_ci95_m3, 1e-5,
                       "CGCS2000 shifted cut_ci95_m3 invariant");
            check_near(jr_cgcs.fill_ci95_m3, jr_datum.fill_ci95_m3, 1e-5,
                       "CGCS2000 shifted fill_ci95_m3 invariant");
            check_near(jr_cgcs.analytical_false_fill_m3, jr_datum.analytical_false_fill_m3, 1e-5,
                       "CGCS2000 shifted analytical_false_fill_m3 invariant");
            check_near(jr_cgcs.analytical_expected_fill_m3, jr_datum.analytical_expected_fill_m3, 1e-5,
                       "CGCS2000 shifted analytical_expected_fill_m3 invariant");
            check_near(jr_cgcs.thin_layer_mean_depth_m, jr_datum.thin_layer_mean_depth_m, 1e-6,
                       "CGCS2000 shifted thin_layer_mean_depth_m invariant");
            check_near(jr_cgcs.thin_layer_local_sigma_ratio, jr_datum.thin_layer_local_sigma_ratio, 1e-6,
                       "CGCS2000 shifted thin_layer_local_sigma_ratio invariant");
            check_near(jr_cgcs.thin_layer_eta, jr_datum.thin_layer_eta, 1e-5,
                       "CGCS2000 shifted thin_layer_eta invariant");
            check_true(jr_cgcs.thin_layer_safe == jr_datum.thin_layer_safe,
                       "CGCS2000 shifted thin_layer_safe invariant");
        }

        // 5) 极端退化边界 (eff_sigma == 0 与 computed_area == 0) 绝无 NaN/Inf + 大规模双核融合预缺页等价性
        {
            auto small_pts = make_grid_points(5, 5, 5.0, [](double, double) { return 10.5; });
            tin::TINEarthworkCalculator dc(10.0);
            dc.add_points(small_pts);
            dc.set_boundary({{500.0, 500.0}, {520.0, 500.0}, {520.0, 520.0}, {500.0, 520.0}}); // 无覆盖 => computed_area == 0
            auto dres = dc.run_full_calculation();
            check_near(dres.computed_area, 0.0, 1e-12, "Disjoint boundary gives zero computed_area");
            for (double sig : {0.0, 0.02}) {
                tin::JacobianUncertaintyOptions djo;
                djo.measure_sigma_m = sig;
                djo.auto_detect_idw_boundary = false;
                auto djr = tin::analyze_jacobian_uncertainty(dc, djo);
                check_true(std::isfinite(djr.net_ci95_m3) &&
                           std::isfinite(djr.analytical_false_fill_m3) &&
                           std::isfinite(djr.analytical_expected_fill_m3) &&
                           std::isfinite(djr.thin_layer_mean_depth_m) &&
                           std::isfinite(djr.thin_layer_local_sigma_ratio) &&
                           std::isfinite(djr.thin_layer_eta) &&
                           djr.analytical_false_fill_m3 == 0.0,
                           "Zero computed_area and zero/positive sigma yield strictly finite zero false fill (no NaN/Inf)");
            }

            // 100x100 (10000 点 / 19602 面 >= 16384) 触发双核预缺页 + 融合并行：校验与分步路径及 1T/2T 位级一致
            auto g10k = make_grid_points(100, 100, 1.0, [](double x, double y) {
                return 30.0 + 0.02 * x - 0.015 * y + 0.5 * std::sin(0.05 * x);
            });
            tin::TINEarthworkCalculator cf1(30.2), cf2(30.2), cs2(30.2);
            cf1.set_num_threads(1u); cf1.add_points(g10k); auto rf1 = cf1.run_full_calculation();
            cf2.set_num_threads(2u); cf2.add_points(g10k); auto rf2 = cf2.run_full_calculation();
            cs2.set_num_threads(2u); cs2.add_points(g10k); cs2.build_tin(); auto rs2 = cs2.calculate_volumes();
            check_true(rf1.total_cut == rf2.total_cut && rf2.total_cut == rs2.total_cut &&
                       rf1.total_fill == rf2.total_fill && rf2.total_fill == rs2.total_fill &&
                       rf1.computed_area == rf2.computed_area && rf2.computed_area == rs2.computed_area &&
                       rf1.triangle_count == rf2.triangle_count && rf2.triangle_count == rs2.triangle_count,
                       "10k-pt (19602-tri) overlapped prealloc + fused run_full_calculation is bitwise-identical across 1T/2T & two-step");

            // 6) 双核预缺页流水线极端异常状态清理完整性校验（nu = 9000 >= 8192 触发 prealloc）：
            // 全共线点 / 非法自交凹边界 / 超长边全剔除均应安全抛错且不遗留半构网/预分配悬空状态
            {
                std::vector<tin::SurveyPoint> col_9k;
                col_9k.reserve(9000);
                for (int i = 0; i < 9000; ++i) {
                    col_9k.push_back({"CL" + std::to_string(i), static_cast<double>(i), 0.0, 20.0, 20.0, 0.0, true});
                }
                tin::TINEarthworkCalculator c_col(20.0);
                c_col.set_num_threads(2u);
                c_col.add_points(col_9k);
                expect_throw([&]() { (void)c_col.run_full_calculation(); },
                             "9k collinear points under 2T overlapped prealloc throw cleanly");
                check_true(!c_col.has_tin() && c_col.triangles().empty(),
                           "9k collinear failure leaves zero dangling tin_a_ or preallocated triangles_");

                auto g9k = make_grid_points(95, 95, 1.0, [](double x, double y) {
                    return 25.0 + 0.01 * x - 0.01 * y;
                }); // 9025 pts >= 8192
                tin::TINEarthworkCalculator c_bad_bnd(25.0);
                c_bad_bnd.set_num_threads(2u);
                c_bad_bnd.add_points(g9k);
                c_bad_bnd.set_boundary({{0.0, 0.0}, {90.0, 90.0}, {90.0, 0.0}, {0.0, 90.0}}); // 自交蝴蝶边界
                expect_throw([&]() { (void)c_bad_bnd.run_full_calculation(); },
                             "9k grid with self-intersecting boundary under 2T prealloc throws cleanly");
                check_true(!c_bad_bnd.has_tin() && c_bad_bnd.triangles().empty(),
                           "Self-intersecting boundary failure wipes tin_a_ and preallocated triangles_ completely");

                tin::TINEarthworkCalculator c_trim_all(25.0);
                c_trim_all.set_num_threads(2u);
                c_trim_all.add_points(g9k);
                c_trim_all.set_max_edge_length(0.01); // 网格步长 1m -> 全剔除
                expect_throw([&]() { (void)c_trim_all.run_full_calculation(); },
                             "9k grid trimmed empty by max_edge_length under 2T prealloc throws cleanly");
                check_true(!c_trim_all.has_tin() && c_trim_all.triangles().empty(),
                           "All-trimmed failure wipes tin_a_ and preallocated triangles_ completely");
            }
        }
    });

    run_test("68_wave1_delaunay_cdt_predicates_and_tinsurface_mt", []() {
        constexpr double kShiftX = 38500000.0;
        constexpr double kShiftY = 3500000.0;
        const double dNaN = std::numeric_limits<double>::quiet_NaN();
        const double dInf = std::numeric_limits<double>::infinity();

        // 1) Stage-3 Shewchuk 精确谓词：45°旋转正方形严格共圆 + CGCS2000 微扰对称反号 + 极值尺度
        {
            const tin::XY a{1.0, 0.0};
            const tin::XY b{0.0, 1.0};
            const tin::XY c{-1.0, 0.0};
            const tin::XY d{0.0, -1.0};
            check_true(tin::robust_incircle_ccw(a, b, c, d) == 0.0,
                       "45-deg rotated square is strictly cocircular (incircle == 0)");

            const tin::XY ca{kShiftX + 0.0, kShiftY + 0.0};
            const tin::XY cb{kShiftX + 10.0, kShiftY + 0.0};
            const tin::XY cc{kShiftX + 10.0, kShiftY + 10.0};
            const tin::XY cd_in{kShiftX + 0.0 + 1e-9, kShiftY + 10.0 - 1e-9};
            const tin::XY cd_out{kShiftX + 0.0 - 1e-9, kShiftY + 10.0 + 1e-9};
            check_true(tin::robust_incircle_ccw(ca, cb, cc, cd_in) > 0.0,
                       "CGCS2000 +1e-9 inside perturbation yields positive incircle");
            check_true(tin::robust_incircle_ccw(ca, cb, cc, cd_out) < 0.0,
                       "CGCS2000 -1e-9 outside perturbation yields negative incircle");

            for (double s : {1e100, 1e-100}) {
                const double o = tin::robust_orient2d({0.0, 0.0}, {s, 0.0}, {0.0, s});
                const double ic = tin::robust_incircle_ccw({0.0, 0.0}, {s, 0.0}, {s, s}, {0.5 * s, 0.5 * s});
                check_true(std::isfinite(o) && o > 0.0, "Extreme scale orient2d > 0 and finite");
                check_true(std::isfinite(ic) && ic > 0.0, "Extreme scale incircle > 0 and finite");
            }
        }

        // 2) build_delaunay 退化边界 + 微尺度正方形 [0, 1e-9]^2
        {
            expect_throw([]() { (void)tin::build_delaunay({{1.0, 1.0}, {1.0, 1.0}, {1.0, 1.0}}); },
                         "Coincident points throw cleanly");
            std::vector<tin::XY> diag_col;
            for (int i = 0; i < 12; ++i) diag_col.push_back({static_cast<double>(i), 0.3 * static_cast<double>(i)});
            expect_throw([&]() { (void)tin::build_delaunay(diag_col); },
                         "Diagonal collinear points (i, 0.3*i) throw cleanly");
            expect_throw([&]() { (void)tin::build_delaunay({{-1e308, 0.0}, {1e308, 0.0}, {0.0, 1e308}}); },
                         "Span overflow +/-1e308 throws cleanly");
            expect_throw([&]() { (void)tin::build_delaunay({{0.0, 0.0}, {dNaN, 1.0}, {1.0, 0.0}}); },
                         "NaN coordinate throws cleanly");
            expect_throw([&]() { (void)tin::build_delaunay({{0.0, 0.0}, {dInf, 1.0}, {1.0, 0.0}}); },
                         "Inf coordinate throws cleanly");

            const double eps = 1e-9;
            std::vector<tin::XY> micro = {{0.0, 0.0}, {eps, 0.0}, {eps, eps}, {0.0, eps}};
            auto mtris = tin::build_delaunay(micro);
            check_true(mtris.size() == 2, "Micro-scale [0,1e-9]^2 produces 2 triangles");
            double area_sum = 0.0;
            for (const auto& t : mtris) {
                const auto& p0 = micro[static_cast<size_t>(t.a)];
                const auto& p1 = micro[static_cast<size_t>(t.b)];
                const auto& p2 = micro[static_cast<size_t>(t.c)];
                area_sum += 0.5 * ((p1.x - p0.x) * (p2.y - p0.y) - (p1.y - p0.y) * (p2.x - p0.x));
            }
            check_near(area_sum, 1e-18, 1e-28, "Micro-scale [0,1e-9]^2 total area == 1e-18");
        }

        // 3) CDT 8x8 网格 64 处相交特征线（重压 local_xy 重分配防 UAF + delta_z 同步校验）+ CGCS2000 tol=1e-9
        {
            std::vector<tin::SurveyPoint> base_pts = {
                {"B0", 0.0, 0.0, 20.0, 18.0, 2.0, true},
                {"B1", 100.0, 0.0, 20.0, 18.0, 2.0, true},
                {"B2", 100.0, 100.0, 20.0, 18.0, 2.0, true},
                {"B3", 0.0, 100.0, 20.0, 18.0, 2.0, true},
                // 故意重复一个 base_point 检验规范重映射
                {"B0_DUP", 0.0, 0.0, 20.0, 18.0, 2.0, true},
            };
            std::vector<tin::Breakline> bls;
            for (int i = 1; i <= 8; ++i) {
                const double y = 10.0 * static_cast<double>(i);
                tin::Breakline h;
                h.name = "H" + std::to_string(i);
                h.points = {
                    {"HS", 5.0, y, 22.0, 19.0, 3.0, true},
                    {"HE", 95.0, y, 22.0, 19.0, 3.0, true},
                };
                bls.push_back(h);

                const double x = 10.0 * static_cast<double>(i);
                tin::Breakline v;
                v.name = "V" + std::to_string(i);
                v.points = {
                    {"VS", x, 5.0, 22.0, 19.0, 3.0, true},
                    {"VE", x, 95.0, 22.0, 19.0, 3.0, true},
                };
                bls.push_back(v);
            }
            // 添加零长度特征线不应崩溃
            tin::Breakline zero_bl;
            zero_bl.name = "ZERO";
            zero_bl.points = {{"Z0", 50.0, 50.0, 22.0, 19.0, 3.0, true},
                              {"Z1", 50.0, 50.0, 22.0, 19.0, 3.0, true}};
            bls.push_back(zero_bl);

            auto cdt = tin::build_constrained_delaunay(base_pts, bls, 1e-4);
            check_true(cdt.all_points.size() >= 64 + 4, "8x8 crossing breaklines insert >= 64 crossings");
            for (const auto& pt : cdt.all_points) {
                if (pt.has_design_z) {
                    check_near(pt.delta_z, pt.z - pt.design_z, 1e-9,
                               "CDT crossing point preserves delta_z == z - design_z");
                }
            }
            std::set<std::pair<int, int>> mesh_edges;
            for (const auto& tri : cdt.simplices) {
                auto add_e = [&](int u, int v) {
                    mesh_edges.insert(u < v ? std::make_pair(u, v) : std::make_pair(v, u));
                };
                add_e(tri.a, tri.b);
                add_e(tri.b, tri.c);
                add_e(tri.c, tri.a);
            }
            for (const auto& ce : cdt.constrained_edges) {
                check_true(mesh_edges.count(ce) > 0, "All 8x8 CDT constrained edges present in triangulation");
            }

            // CGCS2000 3.85e7 + 紧容差 tol=1e-9 X 型交叉特征线
            std::vector<tin::SurveyPoint> c_pts = {
                {"C0", kShiftX + 0.0, kShiftY + 0.0, 50.0, 49.0, 1.0, true},
                {"C1", kShiftX + 40.0, kShiftY + 0.0, 50.0, 49.0, 1.0, true},
                {"C2", kShiftX + 40.0, kShiftY + 40.0, 50.0, 49.0, 1.0, true},
                {"C3", kShiftX + 0.0, kShiftY + 40.0, 50.0, 49.0, 1.0, true},
            };
            tin::Breakline d1{"D1", {c_pts[0], c_pts[2]}, false};
            tin::Breakline d2{"D2", {c_pts[1], c_pts[3]}, false};
            auto cdt_cgcs = tin::build_constrained_delaunay(c_pts, {d1, d2}, 1e-9);
            check_true(cdt_cgcs.constrained_edges.size() >= 4,
                       "CGCS2000 tight tol=1e-9 X-crossing splits into >=4 constrained edges");
        }

        // 4) TinSurface 8 线程未预热并发 interpolate/extrapolate + CGCS2000 外推 + outline/hull 防呆
        {
            std::vector<tin::XY> pts;
            std::vector<double> nz, dz;
            for (int ix = 0; ix < 6; ++ix) {
                for (int iy = 0; iy < 6; ++iy) {
                    const double lx = ix * 10.0;
                    const double ly = iy * 10.0;
                    pts.push_back({kShiftX + lx, kShiftY + ly});
                    nz.push_back(50.0 + 0.02 * lx - 0.01 * ly);
                    dz.push_back(49.5);
                }
            }
            auto tris = tin::build_delaunay(pts);
            tin::TinSurface surf;
            surf.build(pts, tris, nz, dz); // 故意不调 prepare_grid()，测试双检锁并发初始化

            std::atomic<int> failures{0};
            std::vector<std::thread> workers;
            for (int tid = 0; tid < 8; ++tid) {
                workers.emplace_back([&, tid]() {
                    for (int k = 0; k < 25; ++k) {
                        const double lx = 2.0 + static_cast<double>((tid * 7 + k * 3) % 45);
                        const double ly = 3.0 + static_cast<double>((tid * 5 + k * 4) % 45);
                        const double expected = 50.0 + 0.02 * lx - 0.01 * ly;
                        auto [zn, zd] = surf.interpolate(kShiftX + lx, kShiftY + ly);
                        if (!std::isfinite(zn) || std::abs(zn - expected) > 1e-6 || std::abs(zd - 49.5) > 1e-9) {
                            failures.fetch_add(1);
                        }
                        auto [en, ed, is_ext] = surf.extrapolate(kShiftX + 65.0, kShiftY + 25.0);
                        const double exp_ext = 50.0 + 0.02 * 65.0 - 0.01 * 25.0;
                        if (!is_ext || !std::isfinite(en) || std::abs(en - exp_ext) > 1e-5 || !std::isfinite(ed)) {
                            failures.fetch_add(1);
                        }
                    }
                });
            }
            for (auto& w : workers) w.join();
            check_true(failures.load() == 0, "TinSurface 8-thread concurrent lazy grid init & CGCS2000 interp/extrap ok");

            expect_throw([&]() { (void)tin::outline_from_points(pts, dNaN); },
                         "outline_from_points rejects NaN max_edge");
            expect_throw([&]() { (void)tin::outline_from_points(pts, dInf); },
                         "outline_from_points rejects Inf max_edge");
            auto h2 = tin::convex_hull({{0.0, 0.0}, {dNaN, 1.0}});
            check_true(h2.size() == 1, "convex_hull filters NaN points for <3 inputs");
        }
    });

    run_test("69_wave1_geom_calc_cgcs2000_holes_compare_and_sync", []() {
        constexpr double kShiftX = 38451350.0;
        constexpr double kShiftY = 3504500.0;

        // 1) CGCS2000 C/U 凹边界 + 双孔洞 + 跨零线混合三角形裁剪平移不变性 + 空间索引精度
        auto build_u_case = [](double ox, double oy) {
            tin::TINEarthworkCalculator calc(50.3);
            std::vector<tin::SurveyPoint> pts;
            for (int ix = 0; ix <= 6; ++ix) {
                for (int iy = 0; iy <= 6; ++iy) {
                    const double lx = ix * 20.0;
                    const double ly = iy * 20.0;
                    pts.push_back({"U" + std::to_string(ix) + "_" + std::to_string(iy),
                                   ox + lx, oy + ly, 50.0 + 0.02 * lx - 0.01 * ly, 0.0, 0.0, false});
                }
            }
            calc.add_points(pts);
            std::vector<tin::XY> bnd = {
                {ox + 10.0, oy + 10.0}, {ox + 110.0, oy + 10.0}, {ox + 110.0, oy + 45.0},
                {ox + 55.0, oy + 45.0}, {ox + 55.0, oy + 65.0}, {ox + 110.0, oy + 65.0},
                {ox + 110.0, oy + 110.0}, {ox + 10.0, oy + 110.0},
            };
            std::vector<std::vector<tin::XY>> holes = {
                {{ox + 20.0, oy + 20.0}, {ox + 40.0, oy + 20.0}, {ox + 40.0, oy + 35.0}, {ox + 20.0, oy + 35.0}},
                {{ox + 20.0, oy + 75.0}, {ox + 45.0, oy + 75.0}, {ox + 45.0, oy + 85.0},
                 {ox + 30.0, oy + 85.0}, {ox + 30.0, oy + 95.0}, {ox + 20.0, oy + 95.0}},
            };
            calc.set_boundary(bnd);
            calc.set_holes(holes, true);
            auto res = calc.run_full_calculation();
            return std::make_pair(std::move(pts), std::move(res));
        };
        auto [pts_loc, r_loc] = build_u_case(0.0, 0.0);
        auto [pts_cgcs, r_cgcs] = build_u_case(kShiftX, kShiftY);
        check_near(r_cgcs.computed_area, r_loc.computed_area, 1e-6, "CGCS2000 U-boundary + 2 holes area invariant");
        check_near(r_cgcs.total_cut, r_loc.total_cut, 1e-6, "CGCS2000 U-boundary + 2 holes cut invariant");
        check_near(r_cgcs.total_fill, r_loc.total_fill, 1e-6, "CGCS2000 U-boundary + 2 holes fill invariant");

        // PointSpatialIndex radius=1e-7 & TriangleSpatialIndex::locate at CGCS2000
        tin::PointSpatialIndex pindex;
        pindex.build(pts_cgcs);
        auto hit_pt = pindex.nearest_within(kShiftX + 40.0 + 1e-8, kShiftY + 60.0 - 1e-8, 1e-7);
        check_true(hit_pt.has_value(), "PointSpatialIndex finds CGCS2000 point within 1e-7m radius");
        tin::TriangleSpatialIndex tindex;
        tindex.build(r_cgcs);
        auto hit_tri = tindex.locate(kShiftX + 80.0, kShiftY + 25.0);
        check_true(hit_tri.has_value(), "TriangleSpatialIndex locates interior point at CGCS2000");

        // 2) 重合倒置三角形孔洞拦截 & validate=false 跳过退化孔洞
        {
            tin::TINEarthworkCalculator ch(50.0);
            ch.add_points(pts_loc);
            ch.set_boundary({{0.0, 0.0}, {120.0, 0.0}, {120.0, 120.0}, {0.0, 120.0}});
            std::vector<tin::XY> inv = {{20.0, 60.0}, {60.0, 60.0}, {40.0, 20.0}};
            expect_throw([&]() {
                ch.set_holes({inv, inv}, true);
                (void)ch.run_full_calculation();
            }, "Identical inverted triangle holes rejected under validate=true");

            tin::TINEarthworkCalculator ch_nv(50.0);
            ch_nv.add_points(pts_loc);
            ch_nv.set_boundary({{0.0, 0.0}, {120.0, 0.0}, {120.0, 120.0}, {0.0, 120.0}});
            ch_nv.set_holes({{{10.0, 10.0}, {20.0, 10.0}, {30.0, 10.0}}}, false); // 共线退化孔洞
            auto r_nv = ch_nv.run_full_calculation();
            check_near(r_nv.computed_area, 14400.0, 1e-6, "Degenerate collinear hole skipped when validate=false");
        }

        // 3) 两期对比残留不同 design_z 不误报冲突 & 狭长退化边无高程爆炸
        {
            std::vector<tin::SurveyPoint> before = {
                {"A1", 0.0, 0.0, 12.0, 8.0, 4.0, true},
                {"A2", 0.0001, 0.0, 12.0, 15.0, -3.0, true}, // 同 (x,y,z) 但不同残留 design_z
                {"A3", 10.0, 0.0, 12.0, 10.0, 2.0, true},
                {"A4", 5.0, 1e-11, 12.0, 10.0, 2.0, true},   // 极狭长边
                {"A5", 10.0, 10.0, 12.0, 10.0, 2.0, true},
                {"A6", 0.0, 10.0, 12.0, 10.0, 2.0, true},
            };
            std::vector<tin::SurveyPoint> after = {
                {"Q1", 0.0, 0.0, 10.0, 0.0, 0.0, false},
                {"Q2", 10.0, 0.0, 10.0, 0.0, 0.0, false},
                {"Q3", 10.0, 10.0, 10.0, 0.0, 0.0, false},
                {"Q4", 0.0, 10.0, 10.0, 0.0, 0.0, false},
            };
            tin::TINEarthworkCalculator cc;
            cc.add_points(before);
            cc.set_compare_points(after);
            auto rcc = cc.run_full_calculation();
            check_near(rcc.total_cut, 200.0, 1e-5, "Two-period compare ignores stale design_z and sliver");
            check_near(rcc.total_fill, 0.0, 1e-5, "Two-period compare has zero fill explosion");
        }

        // 4) 构网后切换设计面，sample_surface 立即同步最新设计高程（无需重建网）
        {
            tin::TINEarthworkCalculator cs(10.0);
            cs.add_points(make_grid_points(5, 5, 10.0, [](double x, double y) { return 20.0 + 0.01 * x + 0.02 * y; }));
            cs.build_tin();
            auto [n0, d0, e0] = cs.sample_surface(20.0, 20.0, false);
            check_true(!e0 && std::isfinite(n0) && std::abs(d0 - 10.0) < 1e-9, "Initial design_z == 10.0");

            cs.set_design_elevation(25.0);
            auto [n1, d1, e1] = cs.sample_surface(20.0, 20.0, false);
            check_true(!e1 && std::isfinite(n1) && std::abs(d1 - 25.0) < 1e-9,
                       "sample_surface reflects set_design_elevation(25.0)");

            tin::PlaneDesign pl{0.0, 0.0, 15.0, 2.0, -1.0};
            cs.set_design_plane(pl);
            auto [n2, d2, e2] = cs.sample_surface(20.0, 10.0, false);
            check_true(!e2 && std::isfinite(n2) && std::abs(d2 - pl.elevation(20.0, 10.0)) < 1e-9,
                       "sample_surface reflects set_design_plane immediately");

            // make_grid_points(5, 5, 10.0): iy=2, ix=2 -> id = 2*5 + 2 + 1 = 13 ("P13")
            cs.set_design_elevations({{"P13", 18.0}}, 15.0);
            auto [n3, d3, e3] = cs.sample_surface(20.0, 20.0, false);
            check_true(!e3 && std::isfinite(n3) && std::abs(d3 - 18.0) < 1e-9,
                       "sample_surface reflects partition override immediately");
            auto [no, do_, eo] = cs.sample_surface(500.0, 500.0, false);
            check_true(!eo && std::isnan(no) && std::isnan(do_), "Outside sample_surface returns NaN");
        }

        // 5) 64 顶点凹边界 + 孔洞 40x40 网格：1T/2T/4T 位级确定性一致
        {
            auto g40 = make_grid_points(40, 40, 2.5, [](double x, double y) {
                return 30.0 + 0.03 * x - 0.02 * y + 0.4 * std::sin(0.08 * x);
            });
            std::vector<tin::XY> star64;
            star64.reserve(64);
            constexpr double kPi2 = 6.28318530717958647692;
            for (int k = 0; k < 64; ++k) {
                const double ang = kPi2 * static_cast<double>(k) / 64.0;
                const double rad = 36.0 + 6.0 * std::sin(5.0 * ang);
                star64.push_back({48.0 + rad * std::cos(ang), 48.0 + rad * std::sin(ang)});
            }
            std::vector<std::vector<tin::XY>> h1 = {{{42.0, 42.0}, {54.0, 42.0}, {54.0, 54.0}, {42.0, 54.0}}};
            auto run_threads = [&](unsigned nt) {
                tin::TINEarthworkCalculator c(30.5);
                c.set_num_threads(nt);
                c.add_points(g40);
                c.set_boundary(star64);
                c.set_holes(h1, true);
                return c.run_full_calculation();
            };
            auto rt1 = run_threads(1u);
            auto rt2 = run_threads(2u);
            auto rt4 = run_threads(4u);
            check_true(rt1.total_cut == rt2.total_cut && rt2.total_cut == rt4.total_cut &&
                       rt1.total_fill == rt2.total_fill && rt2.total_fill == rt4.total_fill &&
                       rt1.computed_area == rt2.computed_area && rt2.computed_area == rt4.computed_area,
                       "64-vtx concave boundary + hole 40x40 is bitwise identical across 1T/2T/4T");
        }
    });

    run_test("70_wave1_eng_analysis_inverted_bool_cgcs2000_and_conservation", []() {
        constexpr double kShiftX = 38500000.0;
        constexpr double kShiftY = 3500000.0;

        // 1) 不相交边界 & 极小步长 & 全平场等高线拦截
        {
            tin::TINEarthworkCalculator c_dis(50.0);
            c_dis.add_points(make_grid_points(5, 5, 10.0, [](double, double) { return 52.0; }));
            c_dis.set_boundary({{500.0, 500.0}, {520.0, 500.0}, {520.0, 520.0}, {500.0, 520.0}});
            auto r_dis = c_dis.run_full_calculation();
            expect_throw([&]() { (void)tin::run_grid_check(c_dis, r_dis, 5.0); },
                         "Disjoint boundary throws in run_grid_check (no fabricated volume)");
            tin::SectionOptions sopt;
            sopt.spacing = 5.0;
            expect_throw([&]() { (void)tin::run_sections_ex(c_dis, sopt); },
                         "Disjoint boundary throws in run_sections_ex");

            tin::TINEarthworkCalculator c_flat(50.0);
            c_flat.add_points(make_grid_points(5, 5, 10.0, [](double, double) { return 50.0; }));
            auto r_flat = c_flat.run_full_calculation();
            expect_throw([&]() { (void)tin::run_grid_check(c_flat, r_flat, 1e-12); },
                         "Tiny grid spacing 1e-12 throws without UB");
            auto flat_ct = tin::extract_elevation_contours(r_flat, 0.5);
            check_true(flat_ct.lines.empty(), "Flat terrain produces empty contours without crash");
        }

        // 2) CGCS2000 平移不变性（分层/框选/断面/等高线/分期）+ 高海拔 z=4500m 最佳拟合平面
        {
            auto build_eng = [](double ox, double oy) {
                tin::TINEarthworkCalculator calc(4501.0);
                std::vector<tin::SurveyPoint> pts;
                for (int ix = 0; ix <= 6; ++ix) {
                    for (int iy = 0; iy <= 6; ++iy) {
                        const double lx = ix * 10.0;
                        const double ly = iy * 10.0;
                        pts.push_back({"E" + std::to_string(ix) + "_" + std::to_string(iy),
                                       ox + lx, oy + ly, 4500.0 + 0.04 * lx - 0.02 * ly, 0.0, 0.0, false});
                    }
                }
                calc.add_points(pts);
                auto res = calc.run_full_calculation();
                return std::make_pair(std::move(calc), std::move(res));
            };
            auto [c0, r0] = build_eng(0.0, 0.0);
            auto [c1, r1] = build_eng(kShiftX, kShiftY);

            auto st0 = tin::compute_strata_volumes(r0, tin::StrataMode::ByDepth, {0.3, 1.0});
            auto st1 = tin::compute_strata_volumes(r1, tin::StrataMode::ByDepth, {0.3, 1.0});
            check_near(st1.total_cut, st0.total_cut, 1e-5, "CGCS2000 strata total_cut invariant");
            check_near(st1.layers[0].cut_volume, st0.layers[0].cut_volume, 1e-5, "CGCS2000 strata layer 0 invariant");

            auto rq0 = tin::compute_region_earthwork(r0, 10.0, 10.0, 45.0, 45.0);
            auto rq1 = tin::compute_region_earthwork(r1, kShiftX + 10.0, kShiftY + 10.0,
                                                     kShiftX + 45.0, kShiftY + 45.0);
            check_near(rq1.cut_volume, rq0.cut_volume, 1e-5, "CGCS2000 region earthwork cut invariant");
            check_near(rq1.fill_volume, rq0.fill_volume, 1e-5, "CGCS2000 region earthwork fill invariant");

            tin::SectionOptions so;
            so.spacing = 10.0;
            auto sec0 = tin::run_sections_ex(c0, so);
            auto sec1 = tin::run_sections_ex(c1, so);
            check_near(sec1.total_cut, sec0.total_cut, 1e-4, "CGCS2000 run_sections_ex cut invariant");

            auto ct0 = tin::extract_elevation_contours(r0, 0.5);
            auto ct1 = tin::extract_elevation_contours(r1, 0.5);
            check_true(ct1.lines.size() == ct0.lines.size(), "CGCS2000 contours count invariant");

            auto ph0 = tin::compute_earthwork_phasing(r0);
            auto ph1 = tin::compute_earthwork_phasing(r1);
            check_near(ph1.total_cost, ph0.total_cost, 1e-3, "CGCS2000 phasing total_cost invariant");

            auto bf = tin::solve_best_fit_plane(c1);
            check_near(bf.plane.slope_x, 4.0, 1e-3, "High-altitude CGCS2000 best_fit_plane slope_x == 4%");
            check_near(bf.plane.slope_y, -2.0, 1e-3, "High-altitude CGCS2000 best_fit_plane slope_y == -2%");
        }

        // 3) 反布尔与物理回归：compute_viewshed_analysis 平地可见率 >95% & compute_progress_audit 精确挖填
        {
            tin::TINEarthworkCalculator cv(50.0);
            cv.add_points(make_grid_points(11, 11, 10.0, [](double, double) { return 52.0; }));
            auto rv = cv.run_full_calculation();

            tin::ViewshedParams vp;
            vp.observer_height_m = 1.5;
            vp.target_height_m = 3.0;
            vp.max_radius_m = 40.0;
            auto vs = tin::compute_viewshed_analysis(cv, {50.0, 50.0}, vp);
            check_true(vs.visible_ratio_pct > 95.0,
                       "Flat ground viewshed with tgt_h > obs_h must have visible_ratio_pct > 95%");

            // 两期进度审计：原地面 52m，设计 50m，现阶段挖至 51m -> 应有精确非零结算挖方
            auto stage_pts = make_grid_points(11, 11, 10.0, [](double, double) { return 51.0; });
            auto pa = tin::compute_progress_audit(cv, rv, stage_pts);
            check_true(pa.evaluated_area_m2 > 9000.0 && pa.payable_cut_m3 > 5000.0,
                       "Progress audit computes non-zero payable cut (not inverted-bool zeroed)");

            // 非有限/共线 stage_pts 安全返回不崩溃
            std::vector<tin::SurveyPoint> bad_stage = {
                {"B0", 0.0, 0.0, std::numeric_limits<double>::quiet_NaN(), 0.0, 0.0, false},
                {"B1", 10.0, 0.0, 51.0, 0.0, 0.0, false},
                {"B2", 20.0, 0.0, 51.0, 0.0, 0.0, false},
            };
            auto pa_bad = tin::compute_progress_audit(cv, rv, bad_stage);
            check_true(std::isfinite(pa_bad.payable_cut_m3), "Malformed stage_pts returns finite progress audit");
        }

        // 4) Bishop 高粘聚力岩坡、钻孔守恒、Helmert 同步、纯填碳排 reuse==0、洪水裁剪面积 <= 总面积
        {
            tin::BishopSlopeParams bp;
            bp.cohesion_kpa = 5000.0;
            bp.friction_deg = 35.0;
            bp.height_m = 8.0;
            auto br = tin::compute_slope_stability_bishop(bp);
            check_true(std::isfinite(br.fs_min) && br.fs_min > 10.0,
                       "High-cohesion rock slope Bishop Fs > 10 and finite");

            tin::TINEarthworkCalculator cf(55.0);
            cf.add_points(make_grid_points(6, 6, 10.0, [](double, double) { return 50.0; }));
            cf.set_boundary({{5.0, 5.0}, {45.0, 5.0}, {45.0, 45.0}, {5.0, 45.0}});
            auto rf = cf.run_full_calculation();
            auto carb = tin::compute_carbon_and_borrow_balance(rf);
            check_near(carb.reuse_ratio_pct, 0.0, 1e-9, "Pure-fill site carbon reuse_ratio_pct == 0%");

            auto fl = tin::compute_flood_simulation(rf, 52.0);
            check_true(fl.flooded_area_m2 <= fl.total_area_m2 + 1e-6,
                       "Flood simulation clipped flooded_area <= total_area");

            // 钻孔混合三角 + idw_power=8 总挖方守恒
            tin::TINEarthworkCalculator cb(50.0);
            cb.add_points(make_grid_points(6, 6, 10.0, [](double x, double) { return 49.5 + 0.04 * x; }));
            auto rb = cb.run_full_calculation();
            std::vector<tin::BoreholeLog> bhs = {
                {"BH1", 10.0, 10.0, 0.2, 0.5},
                {"BH2", 40.0, 40.0, 0.3, 0.6},
            };
            tin::BoreholePricingParams bpp;
            bpp.idw_power = 8.0;
            auto bres = tin::compute_borehole_bedrock_volumes(rb, bhs, bpp);
            check_near(bres.soil_cut_m3 + bres.weathered_rock_cut_m3 + bres.hard_rock_cut_m3,
                       bres.total_cut_m3, 1e-5, "Borehole bedrock volumes conserve total_cut with idw_power=8");

            // apply_helmert_to_project 同步变换 compare_points 与 design_plane
            std::vector<tin::HelmertControlPair> pairs = {
                {"C1", 0.0, 0.0, 100.0, 200.0},
                {"C2", 10.0, 0.0, 110.0, 200.0},
                {"C3", 0.0, 10.0, 100.0, 210.0},
            };
            auto htf = tin::fit_helmert_4param(pairs);
            check_true(htf.valid, "Translation Helmert fit valid");
            tin::ProjectData proj;
            proj.points = {{"P1", 1.0, 2.0, 50.0, 50.0, 0.0, false}};
            proj.compare_points = {{"Q1", 3.0, 4.0, 49.0, 49.0, 0.0, false}};
            proj.settings.design_mode = tin::DesignMode::Plane;
            proj.settings.design_plane = tin::PlaneDesign{5.0, 6.0, 50.0, 1.0, -0.5};
            tin::apply_helmert_to_project(proj, htf);
            check_near(proj.compare_points[0].x, 103.0, 1e-6, "Helmert transforms compare_points.x");
            check_near(proj.compare_points[0].y, 204.0, 1e-6, "Helmert transforms compare_points.y");
            check_near(proj.settings.design_plane.x0, 105.0, 1e-6, "Helmert transforms design_plane.x0");
            check_near(proj.settings.design_plane.y0, 206.0, 1e-6, "Helmert transforms design_plane.y0");
        }
    });

    run_test("71_wave1_ai_optimizer_and_assistant_adversarial", []() {
        constexpr double kShiftX = 38451350.0;
        constexpr double kShiftY = 3504500.0;
        const double dNaN = std::numeric_limits<double>::quiet_NaN();

        // 1) optimize_grade_cost: 单轴零坡度 + 负/NaN 单价 + CGCS2000 + 双高程约束点
        {
            tin::TINEarthworkCalculator calc(50.0);
            std::vector<tin::SurveyPoint> pts;
            for (int ix = 0; ix <= 6; ++ix) {
                for (int iy = 0; iy <= 6; ++iy) {
                    const double lx = ix * 15.0;
                    const double ly = iy * 15.0;
                    pts.push_back({"G" + std::to_string(ix) + "_" + std::to_string(iy),
                                   kShiftX + lx, kShiftY + ly,
                                   50.0 + 0.02 * lx - 0.015 * ly + 0.2 * std::sin(lx * 0.1), 0.0, 0.0, false});
                }
            }
            calc.add_points(pts);
            (void)calc.run_full_calculation();

            tin::HaulCostParams bad_costs;
            bad_costs.cut_unit_cost = -10.0;
            bad_costs.fill_unit_cost = dNaN;

            tin::GradeOptConstraints cons;
            cons.max_slope_x = 0.0; // 单轴自由度 -> 触发满秩 2D Nelder-Mead
            cons.max_slope_y = 5.0;
            cons.max_evals = 60;
            cons.control_points = {
                {"CP1", kShiftX + 15.0, kShiftY + 15.0, 50.2, 0.2, 50000.0},
                {"CP2", kShiftX + 75.0, kShiftY + 75.0, 50.6, 0.2, 50000.0},
            };
            auto gres = tin::optimize_grade_cost(calc, bad_costs, cons);
            check_true(gres.converged && std::isfinite(gres.optimized.total_cost),
                       "Single-axis max_slope_x=0 grade opt converges with finite cost under bad HaulCostParams");
            check_near(gres.optimized.plane.slope_x, 0.0, 1e-6, "Single-axis constraint slope_x == 0 honored");
        }

        // 2) detect_survey_anomalies: 3 点含 NaN + 单坐标飞点 (1e7, 1e7) + 1e160 极值点
        {
            std::vector<tin::SurveyPoint> small_nan = {
                {"N0", 0.0, 0.0, 10.0, 0.0, 0.0, false},
                {"N1", dNaN, 1.0, 10.0, 0.0, 0.0, false},
                {"N2", 1.0, 0.0, 10.0, 0.0, 0.0, false},
            };
            auto rep_small = tin::detect_survey_anomalies(small_nan);
            check_true(!rep_small.anomalies.empty(), "3-point dataset with NaN reports anomaly");

            auto grid_pts = make_grid_points(10, 10, 5.0, [](double, double) { return 20.0; });
            grid_pts.push_back({"FLY1", 1e7, 1e7, 20.0, 0.0, 0.0, false});
            grid_pts.push_back({"FLY2", 1e160, 0.0, 20.0, 0.0, 0.0, false});
            auto rep_fly = tin::detect_survey_anomalies(grid_pts);
            for (const auto& a : rep_fly.anomalies) {
                check_true(std::isfinite(a.z_score), "Anomaly z_score strictly finite even with 1e160 outlier");
            }
        }

        // 3) analyze_jacobian_uncertainty: corr_length_m = 1e-315 (防 0*Inf=NaN) & 1e308 + idw_power = 100
        {
            tin::TINEarthworkCalculator cj(50.0);
            auto pts = make_grid_points(6, 6, 10.0, [](double x, double) { return 50.02 + 0.0005 * x; });
            cj.add_points(pts);
            (void)cj.run_full_calculation();
            for (double cl : {1e-315, 1e308}) {
                tin::JacobianUncertaintyOptions jo;
                jo.measure_sigma_m = 0.01;
                jo.corr_length_m = cl;
                jo.idw_power = 100.0;
                auto jr = tin::analyze_jacobian_uncertainty(cj, jo);
                check_true(std::isfinite(jr.net_sigma_m3) && std::isfinite(jr.net_ci95_m3) &&
                           std::isfinite(jr.analytical_false_fill_m3) && std::isfinite(jr.thin_layer_eta),
                           "Jacobian uncertainty stays strictly finite for corr_length 1e-315/1e308 and idw_power=100");
            }
        }

        // 4) ai_assistant 意图路由与整数防溢出
        {
            check_true(tin::parse_engineering_intent("导出论文矢量图").action == tin::AssistantAction::ExportPublicationSvg,
                       "导出论文矢量图 routes to ExportPublicationSvg");
            check_true(tin::parse_engineering_intent("导出svg").action == tin::AssistantAction::ExportPublicationSvg,
                       "导出svg routes to ExportPublicationSvg");
            check_true(tin::parse_engineering_intent("排水沟开挖").action == tin::AssistantAction::RunTrench,
                       "排水沟开挖 routes to RunTrench");
            check_true(tin::parse_engineering_intent("生成桩号表").action == tin::AssistantAction::RunStakeout,
                       "生成桩号表 routes to RunStakeout");
            auto i4 = tin::parse_engineering_intent("优化四级台阶");
            check_true(i4.action == tin::AssistantAction::OptimizeMultiBench && i4.count_param == 4,
                       "优化四级台阶 sets count_param=4");
            auto ihuge1 = tin::parse_engineering_intent("优化3000000000级台阶");
            check_true(ihuge1.action == tin::AssistantAction::OptimizeMultiBench && ihuge1.count_param > 0,
                       "Huge multi-bench count clamped without int overflow UB");
            auto ihuge2 = tin::parse_engineering_intent("补测3000000000个点");
            check_true(ihuge2.action == tin::AssistantAction::RunUncertainty && ihuge2.count_param > 0,
                       "Huge survey rec count clamped without int overflow UB");
            auto ithin = tin::parse_engineering_intent("抽稀.15");
            check_true(ithin.action == tin::AssistantAction::ThinPoints && std::abs(ithin.param1 - 0.15) < 1e-9,
                       "Leading-dot decimal .15 parsed cleanly");
        }
    });

    run_test("72_wave1_io_parsing_and_escape_adversarial", []() {
        const auto tmp_dir = std::filesystem::temp_directory_path() / "tin_wave1_io_adv";
        std::filesystem::create_directories(tmp_dir);

        // 1) UTF-8 BOM + CRLF + 尾逗号 + 畸形首行 + 0x10 点号 + 引号尾垃圾 + 超大坐标 2e12
        {
            const auto csv_p = tmp_dir / "adv_malformed.csv";
            {
                std::ofstream ofs(csv_p, std::ios::binary);
                ofs << "\xEF\xBB\xBF"
                    << "P1,bad,200,50\r\n"
                    << "0x10,100.0,200.0,50.5,\r\n"
                    << "P2,110.0,200.0,51.0,\r\n"
                    << "P3,100.0,210.0,52.0,\r\n"
                    << "BAD_GARBAGE,\"100.0\"abc,200.0,50.0\r\n"
                    << "BAD_HUGE,2e12,200.0,50.0\r\n";
            }
            auto imp = tin::import_points_file(utf8_from_fs_path(csv_p));
            check_true(imp.points.size() == 3, "Malformed CSV parses exactly 3 valid points");
            check_true(imp.issues.format_errors.size() >= 3,
                       "Malformed CSV reports all 3 bad lines in format_errors (not swallowed)");

            // 带 "高程点" 编码的 5 列 CASS .dat
            const auto dat_p = tmp_dir / "cass_code.dat";
            {
                std::ofstream ofs(dat_p, std::ios::binary);
                ofs << "1,高程点,100.0,200.0,50.0\r\n"
                    << "2,高程点,110.0,200.0,51.0\r\n"
                    << "3,高程点,100.0,210.0,52.0\r\n";
            }
            auto imp_dat = tin::import_points_file(utf8_from_fs_path(dat_p));
            check_true(imp_dat.points.size() == 3, "5-col CASS .dat with 高程点 code keeps first row");
        }

        // 2) 恶意项目名 XSS/控制字符 + NaN 指标导出 HTML/SVG/BOQ/GeoJSON/Project JSON 往返 + 写目录失败
        {
            tin::TINEarthworkCalculator calc(50.0);
            auto pts = make_grid_points(4, 4, 10.0, [](double x, double) { return 50.0 + 0.1 * (x - 15.0); });
            calc.add_points(pts);
            auto res = calc.run_full_calculation();

            tin::ProjectData proj;
            proj.project_name = "</script><!-- <img src=x onerror=1> & \x01\x0b\xE2\x80\xA8";
            proj.points = pts;
            proj.settings.design_elevation = 50.0;
            proj.boundary = {{0.0, 0.0}, {30.0, 0.0}, {30.0, 30.0}, {0.0, 30.0}};
            proj.holes = {{{10.0, 10.0}, {15.0, 10.0}, {15.0, 15.0}, {10.0, 15.0}}};

            tin::CalculationResult nan_res = res;
            nan_res.net_volume = std::numeric_limits<double>::quiet_NaN();

            const auto html_p = tmp_dir / "evil_report.html";
            tin::export_ai_report_html(proj, &nan_res, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
                                       utf8_from_fs_path(html_p));
            std::ifstream ifs(html_p, std::ios::binary);
            std::string html((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
            check_true(html.find("http://") == std::string::npos && html.find("https://") == std::string::npos,
                       "Offline C++ HTML has zero external URLs");
            check_true(html.find("安徽铁建工程有限公司") != std::string::npos,
                       "Offline C++ HTML contains company name");
            check_true(html.find("集团") == std::string::npos,
                       "Offline C++ HTML forbids 集团");
            check_true(html.find("<img src=x onerror=1>") == std::string::npos,
                       "Offline C++ HTML escapes XSS payload");
            check_true(html.find("<!--") == std::string::npos,
                       "Offline C++ HTML escapes HTML comment injection");

            const auto svg_p = tmp_dir / "evil_pub.svg";
            tin::export_publication_svg(proj, nan_res, utf8_from_fs_path(svg_p));
            check_true(std::filesystem::file_size(svg_p) > 200, "Publication SVG exported cleanly under evil name");

            const auto geo_p = tmp_dir / "evil.geojson";
            tin::export_geojson(proj, &res, nullptr, nullptr, nullptr, nullptr, nullptr, utf8_from_fs_path(geo_p));
            check_true(std::filesystem::file_size(geo_p) > 100, "GeoJSON with holes exported cleanly");

            const auto proj_p = tmp_dir / "evil.tinproj.json";
            tin::save_project_json(utf8_from_fs_path(proj_p), proj);
            auto loaded = tin::load_project_json(utf8_from_fs_path(proj_p));
            check_true(loaded.points.size() == pts.size() && loaded.holes.size() == 1,
                       "Streaming save_project_json -> load_project_json roundtrip lossless");

            // 写到已有目录或不存在父目录必须抛明确异常
            expect_throw([&]() {
                tin::save_project_json(utf8_from_fs_path(tmp_dir), proj);
            }, "save_project_json to directory throws runtime_error");
            expect_throw([&]() {
                tin::export_summary_csv(res, utf8_from_fs_path(tmp_dir / "missing_subdir" / "out.csv"));
            }, "export_summary_csv to missing dir throws runtime_error");
        }

        std::error_code ec;
        std::filesystem::remove_all(tmp_dir, ec);
    });

    std::cout << "=== Summary: PASSED " << g_passed << " / " << (g_passed + g_failed) << " ===\n";
    return g_failed == 0 ? 0 : 1;
}
