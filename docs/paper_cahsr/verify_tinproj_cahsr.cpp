
#include "core/calculator.hpp"
#include "nlohmann/json.hpp"
#include <chrono>
#include <fstream>
#include <iomanip>
#include <iostream>
int main(int argc, char** argv) {
    if (argc < 2) return 2;
    std::ifstream ifs(argv[1]);
    nlohmann::json j;
    ifs >> j;
    std::vector<tin::SurveyPoint> pts, cpts;
    for (const auto& p : j.at("points")) {
        tin::SurveyPoint sp;
        sp.id = p.value("id", "");
        sp.x = p.at("x").get<double>();
        sp.y = p.at("y").get<double>();
        sp.z = p.at("z").get<double>();
        if (p.value("has_design_z", false)) {
            sp.has_design_z = true;
            sp.design_z = p.at("design_z").get<double>();
        }
        pts.push_back(sp);
    }
    if (j.contains("compare_points")) {
        for (const auto& p : j.at("compare_points")) {
            tin::SurveyPoint sp;
            sp.id = p.value("id", "");
            sp.x = p.at("x").get<double>();
            sp.y = p.at("y").get<double>();
            sp.z = p.at("z").get<double>();
            cpts.push_back(sp);
        }
    }
    std::vector<tin::XY> bnd;
    for (const auto& b : j.at("boundary")) {
        bnd.push_back({b.at(0).get<double>(), b.at(1).get<double>()});
    }
    double des_elev = j.value("design_elevation", 0.0);
    tin::CalculationResult res;
    double sum_ms = 0.0;
    for (int r = 0; r < 6; ++r) {
        tin::TINEarthworkCalculator calc(des_elev);
        calc.add_points(pts);
        if (!cpts.empty()) calc.set_compare_points(cpts);
        if (!bnd.empty()) calc.set_boundary(bnd);
        auto t0 = std::chrono::steady_clock::now();
        res = calc.run_full_calculation();
        auto t1 = std::chrono::steady_clock::now();
        if (r > 0) sum_ms += std::chrono::duration<double, std::milli>(t1 - t0).count();
    }
    std::cout << std::fixed << std::setprecision(6)
              << "{\"n_points\":" << pts.size()
              << ",\"n_boundary\":" << bnd.size()
              << ",\"computed_area_m2\":" << res.computed_area
              << ",\"boundary_area_m2\":" << res.boundary_area
              << ",\"total_cut_m3\":" << res.total_cut
              << ",\"total_fill_m3\":" << res.total_fill
              << ",\"net_volume_m3\":" << res.net_volume
              << ",\"active_triangles\":" << res.triangle_count
              << ",\"mixed_triangles\":" << res.mixed_triangle_count
              << ",\"clipped_triangles\":" << res.clipped_triangle_count
              << ",\"calc_ms\":" << (sum_ms / 5.0)
              << "}\n";
    return 0;
}
