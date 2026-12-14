#pragma once

#include "core/ai_assistant.hpp"
#include "core/ai_optimizer.hpp"
#include "core/engineering.hpp"
#include "core/types.hpp"
#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace tin {

std::wstring utf8_to_wide(const std::string& s);
std::string wide_to_utf8(const std::wstring& ws);

struct ImportPointsResult {
    std::vector<SurveyPoint> points;
    ValidationIssues issues;
    std::string detected_format;
};

// 数据导入与质量检查
ImportPointsResult import_points_file(const std::string& utf8_path);
ImportPointsResult import_las_points(const std::string& utf8_path, bool ground_only = false, int max_points = 50000);
ValidationIssues validate_points(const std::vector<SurveyPoint>& points);

// 边界与特征线导入（支持 DXF / CSV / TXT / DAT）
std::vector<XY> import_boundary_file(const std::string& utf8_path);
std::vector<Breakline> import_breaklines_dxf(const std::string& utf8_path);

// 工程文件存取（兼容 Python 版 .tinproj.json v2/v3）
ProjectData load_project_json(const std::string& utf8_path);
void save_project_json(const std::string& utf8_path, const ProjectData& project);

// 成果导出
void export_summary_csv(const CalculationResult& result, const std::string& utf8_path);
void export_detail_csv(const CalculationResult& result, const std::string& utf8_path);
void export_report_txt(const CalculationResult& result, int point_count,
                       const std::string& project_name, const std::string& utf8_path);
void export_dxf_r12(const CalculationResult& result, const std::string& utf8_path);
void export_cass_dat(const std::vector<SurveyPoint>& points, const std::string& utf8_path,
                     const std::string& code = "");
void export_sections_csv(const SectionMethodResult& sections, const std::string& utf8_path);
void export_corridor_csv(const CorridorResult& corridor, const std::string& utf8_path);
void export_survey_recommendations_csv(const UncertaintyReport& uncertainty, const std::string& utf8_path);
void export_sensitivity_csv(const SensitivityCurveResult& curve, const std::string& utf8_path);
void export_pareto_csv(const GradeParetoResult& pareto, const std::string& utf8_path);
void export_geojson(
    const ProjectData& project,
    const CalculationResult* result,
    const SiteHealthReport* health,
    const UncertaintyReport* uncertainty,
    const MultiBenchResult* multi_bench,
    const CorridorResult* corridor,
    const PitResult* pit,
    const std::string& utf8_path);
void export_ai_overlays_dxf(
    const CalculationResult* result,
    const SiteHealthReport* health,
    const UncertaintyReport* uncertainty,
    const HaulPlanResult* haul,
    const SlopeGradingResult* slope,
    const std::string& utf8_path);
void export_ai_report_html(
    const ProjectData& project,
    const CalculationResult* result,
    const GradeOptimizationResult* grade_opt,
    const SiteHealthReport* health,
    const UncertaintyReport* uncertainty,
    const SignificanceReport* significance,
    const DrainageReport* drainage,
    const DiagnosisSummary* diagnosis,
    const std::string& utf8_path,
    const SteppedPlatformResult* stepped = nullptr,
    const FleetEstimateResult* fleet = nullptr,
    const GradeParetoResult* pareto = nullptr,
    const MultiBenchResult* multi_bench = nullptr,
    const GeoStrataResult* geo_strata = nullptr,
    const BishopStabilityResult* bishop = nullptr,
    const StormwaterDesignResult* stormwater = nullptr,
    const CarbonBalanceResult* carbon = nullptr,
    const StorageCurveResult* storage = nullptr,
    const BuildingPadResult* pad = nullptr,
    const StakeoutTableResult* stakeout = nullptr,
    const PipeTrenchResult* trench = nullptr,
    const ProgressAuditResult* progress = nullptr,
    const StockpileResult* stockpile = nullptr,
    const ViewshedResult* viewshed = nullptr,
    const SolarSuitabilityResult* solar = nullptr,
    const FloodSimResult* flood = nullptr,
    const PhasingPlanResult* phasing = nullptr,
    const BoreholeBedrockResult* borehole = nullptr);
void export_boq_csv(
    const ProjectData& project,
    const CalculationResult& result,
    const HaulPlanResult* haul,
    const HaulCostParams& costs,
    const SlopeGradingResult* slope,
    const SteppedPlatformResult* stepped,
    const FleetEstimateResult* fleet,
    const std::string& utf8_path);

// 高清 PNG 保存（用于成果图导出与实机截图）
void save_rgba_png(const std::uint8_t* rgba, int width, int height, const std::string& utf8_path);

// BIM / 3D 工业模型互通导出 (v6.2) & v7.0 双向互通
void export_landxml_12(const ProjectData& project, const CalculationResult& result, const std::string& utf8_path);
void export_obj_mesh(const CalculationResult& result, const std::string& utf8_path, double z_scale = 1.0);
void export_stl_binary(const CalculationResult& result, const std::string& utf8_path,
                       double z_scale = 1.0, double base_thickness_m = 1.0);

struct LandXmlSurfaceImport {
    std::vector<SurveyPoint> points;
    std::vector<std::array<int, 3>> faces;
    std::string surface_name;
};

LandXmlSurfaceImport import_landxml_12(const std::string& utf8_path);
void export_dem_asc(const CalculationResult& result, const std::string& utf8_path,
                    double cell_size = 0.0, bool delta_mode = false);
ImportPointsResult import_dem_asc(const std::string& utf8_path, int stride = 1);
void export_glb_mesh(const CalculationResult& result, const std::string& utf8_path,
                     double z_scale = 1.0, bool color_by_cut_fill = true);
void export_stakeout_csv(const StakeoutTableResult& stakeout, const std::string& utf8_path);
void export_trench_csv(const PipeTrenchResult& trench, const std::string& utf8_path);
void export_phasing_csv(const PhasingPlanResult& phasing, const std::string& utf8_path);

// 论文出版级矢量图导出（SVG 1.1：坐标网、挖填分色、零线、等高线、特征线、断面线、比例尺、指北针、色带与可选专题叠层）
void export_publication_svg(
    const ProjectData& project,
    const CalculationResult& result,
    const std::string& utf8_path,
    const HaulPlanResult* haul = nullptr,
    const MultiBenchResult* multi_bench = nullptr,
    const FloodSimResult* flood = nullptr);

// 无依赖高清矢量 SVG 横断面图集（支持平均断面法/辛普森棱柱体法、挖填色谱剖面、凹边界/挖空断续缺口与计量汇总）
void export_sections_svg(
    const ProjectData& project,
    const SectionMethodResult& sections,
    const std::string& utf8_path,
    const CalculationResult* tin_result = nullptr,
    int max_panels = 24);

} // namespace tin
