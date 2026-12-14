// Binary input is native float64, ordered as (x,y) pairs.
#include "core/calculator.hpp"
#include <array>
#include <chrono>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <sys/resource.h>

using Clock = std::chrono::steady_clock;
using Triple = std::array<tin::XY, 3>;
static double elapsed_ms(Clock::time_point start) {
  return std::chrono::duration<double, std::milli>(Clock::now() - start)
      .count();
}
static long peak_rss() {
  rusage usage{};
  if (getrusage(RUSAGE_SELF, &usage))
    throw std::runtime_error("getrusage");
  return usage.ru_maxrss;
}
static double naive(const tin::XY &a, const tin::XY &b, const tin::XY &c) {
  return (a.x * b.y - b.x * a.y) + (b.x * c.y - c.x * b.y) +
         (c.x * a.y - a.x * c.y);
}
static double anchor(const tin::XY &a, const tin::XY &b, const tin::XY &c) {
  return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
}
static double shifted(const tin::XY &a, const tin::XY &b, const tin::XY &c) {
  const double x = (a.x + b.x + c.x) / 3, y = (a.y + b.y + c.y) / 3;
  return naive({a.x - x, a.y - y}, {b.x - x, b.y - y}, {c.x - x, c.y - y});
}
template <class T> static std::vector<T> read_file(const char *path) {
  std::ifstream in(path, std::ios::binary | std::ios::ate);
  auto bytes = in.tellg();
  if (bytes <= 0 || size_t(bytes) % sizeof(T))
    throw std::runtime_error("invalid input size");
  std::vector<T> result(size_t(bytes) / sizeof(T));
  in.seekg(0);
  if (!in.read(reinterpret_cast<char *>(result.data()), bytes))
    throw std::runtime_error("short read");
  return result;
}
int main(int argc, char **argv) try {
  if (argc < 3)
    throw std::runtime_error("mode and input file required");
  std::cout << std::setprecision(17);
  const std::string mode = argv[1];
  if (mode == "predicate") {
    auto triples = read_file<Triple>(argv[2]);
    for (auto predicate : {naive, anchor, shifted, tin::robust_orient2d}) {
      std::string signs;
      for (const auto &[a, b, c] : triples) {
        double value = predicate(a, b, c);
        signs += value > 0 ? '+' : value < 0 ? '-' : '0';
      }
      double sum = 0;
      auto start = Clock::now();
      for (int repeat = 0; repeat < 250; ++repeat)
        for (const auto &[a, b, c] : triples)
          sum += predicate(a, b, c);
      auto ns = elapsed_ms(start) * 1e6 / (250 * triples.size());
      std::cout << ns << ' ' << sum << ' ' << signs << '\n';
    }
  } else if (mode == "mesh") {
    auto xy = read_file<tin::XY>(argv[2]);
    for (int repeat = 0; repeat < 4; ++repeat) {
      auto start = Clock::now();
      auto tri = tin::build_delaunay(xy);
      double ms = elapsed_ms(start);
      auto rss = peak_rss();
      double area = 0;
      for (const auto &t : tri)
        area += std::abs(anchor(xy[t.a], xy[t.b], xy[t.c])) / 2;
      std::cout << ms << ' ' << tri.size() << ' ' << area << ' ' << rss << '\n';
    }
  } else if (mode == "scale" && argc == 5) {
    auto xy = read_file<tin::XY>(argv[2]);
    unsigned threads = std::stoul(argv[3]);
    std::vector<tin::SurveyPoint> points;
    auto depths = read_file<double>(argv[4]);
    if (depths.size() != xy.size()) throw std::runtime_error("depth count mismatch");
    for (auto [x, y] : xy)
      points.push_back({std::to_string(points.size()), x, y,
                        depths[points.size()]});
    tin::TINEarthworkCalculator calc;
    calc.set_num_threads(threads);
    calc.add_points(points);
    calc.build_tin();
    for (int repeat = 0; repeat < 4; ++repeat) {
      auto start = Clock::now();
      auto v = calc.calculate_volumes();
      std::cout << elapsed_ms(start) << ' ' << v.total_cut << ' '
                << v.total_fill << ' ' << peak_rss() << '\n';
    }
  } else
    throw std::runtime_error("invalid mode");
} catch (const std::exception &e) {
  std::cerr << e.what() << '\n';
  return 1;
}
