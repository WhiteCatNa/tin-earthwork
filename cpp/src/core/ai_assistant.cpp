#include "core/ai_assistant.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <initializer_list>
#include <iomanip>
#include <sstream>

namespace tin {

namespace {

std::string trim_str(const std::string& s) {
    size_t a = 0;
    while (a < s.size() && std::isspace(static_cast<unsigned char>(s[a]))) ++a;
    size_t b = s.size();
    while (b > a && std::isspace(static_cast<unsigned char>(s[b - 1]))) --b;
    return s.substr(a, b - a);
}

std::string upper_str(std::string s) {
    for (char& ch : s) {
        ch = static_cast<char>(std::toupper(static_cast<unsigned char>(ch)));
    }
    return s;
}

std::string lower_str(std::string s) {
    for (char& ch : s) {
        ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
    }
    return s;
}

bool contains_any(const std::string& hay, std::initializer_list<const char*> needles) {
    for (const char* nd : needles) {
        if (hay.find(nd) != std::string::npos) return true;
    }
    return false;
}

std::string truncate_utf8_preview(const std::string& s, size_t max_bytes) {
    if (s.size() <= max_bytes) return s;
    size_t cut = max_bytes;
    while (cut > 0 && (static_cast<unsigned char>(s[cut]) & 0xC0U) == 0x80U) {
        --cut;
    }
    return s.substr(0, cut) + "...";
}

std::vector<double> extract_numbers(const std::string& s) {
    std::vector<double> nums;
    size_t i = 0;
    while (i < s.size()) {
        unsigned char c = static_cast<unsigned char>(s[i]);
        bool leading_dot = (c == '.' && i + 1 < s.size() &&
                            std::isdigit(static_cast<unsigned char>(s[i + 1])) &&
                            (i == 0 || (!std::isdigit(static_cast<unsigned char>(s[i - 1])) && s[i - 1] != '.')));
        bool start_num = std::isdigit(c) || leading_dot ||
                         ((c == '-' || c == '+') && i + 1 < s.size() &&
                          (std::isdigit(static_cast<unsigned char>(s[i + 1])) ||
                           (s[i + 1] == '.' && i + 2 < s.size() &&
                            std::isdigit(static_cast<unsigned char>(s[i + 2])))));
        if (start_num) {
            size_t end = i + 1;
            bool has_dot = (c == '.');
            while (end < s.size()) {
                unsigned char ec = static_cast<unsigned char>(s[end]);
                if (std::isdigit(ec)) {
                    ++end;
                } else if (ec == '.' && !has_dot) {
                    has_dot = true;
                    ++end;
                } else {
                    break;
                }
            }
            // 仅忽略 "2D" / "3D" 视图词，避免误伤 "10d" / "10days" 等工期参数
            std::string tok = s.substr(i, end - i);
            if ((tok == "2" || tok == "3") && end < s.size() &&
                (s[end] == 'd' || s[end] == 'D') &&
                (end + 1 == s.size() || !std::isalpha(static_cast<unsigned char>(s[end + 1])))) {
                i = end + 1;
                continue;
            }
            try {
                double val = std::stod(tok);
                if (std::isfinite(val)) {
                    nums.push_back(val);
                }
            } catch (...) {}
            i = end;
        } else {
            ++i;
        }
    }
    return nums;
}

double boundary_ring_abs_area(const std::vector<XY>& ring, bool& has_non_finite) {
    has_non_finite = false;
    if (ring.size() < 3) return 0.0;
    for (const auto& p : ring) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) {
            has_non_finite = true;
            return 0.0;
        }
    }
    const double ox = ring[0].x;
    const double oy = ring[0].y;
    double area2 = 0.0;
    for (size_t i = 0; i < ring.size(); ++i) {
        const auto& a = ring[i];
        const auto& b = ring[(i + 1) % ring.size()];
        area2 += (a.x - ox) * (b.y - oy) - (b.x - ox) * (a.y - oy);
    }
    return std::abs(area2) * 0.5;
}

} // namespace

AssistantIntent parse_engineering_intent(const std::string& raw_input) {
    AssistantIntent out;
    std::string cmd = trim_str(raw_input);
    if (cmd.empty()) return out;

    std::string up = upper_str(cmd);
    std::string lo = lower_str(cmd);

    // 1. 精确匹配经典 CAD 命令
    if (up == "HELP" || up == "?") {
        out.action = AssistantAction::Help;
        return out;
    }
    if (up == "AUTOB" || up == "_AUTOB" || up == "RECT") {
        out.action = AssistantAction::AutoRectBoundary;
        return out;
    }
    if (up == "OUTLINE" || up == "_OUTLINE") {
        out.action = AssistantAction::AutoOutline;
        return out;
    }
    if (up == "CLRBND" || up == "_CLRBND") {
        out.action = AssistantAction::ClearBoundary;
        return out;
    }
    if (up == "CALC" || up == "_CALC" || up == "RUN") {
        out.action = AssistantAction::Calculate;
        return out;
    }
    if (up == "BALANCE" || up == "_BALANCE" || up == "H0") {
        out.action = AssistantAction::BalanceH0;
        return out;
    }
    if (up == "FITPLANE" || up == "_FITPLANE") {
        out.action = AssistantAction::BestFitPlane;
        return out;
    }
    if (up == "BALPLANE" || up == "_BALPLANE") {
        out.action = AssistantAction::BalancePlane;
        return out;
    }
    if (up == "OPT" || up == "AIOPT" || up == "_OPT" || up == "GRADEOPT") {
        out.action = AssistantAction::OptimizeGradeCost;
        return out;
    }
    if (up == "SECTIONS" || up == "_SECTIONS") {
        out.action = AssistantAction::RunSections;
        return out;
    }
    if (up == "CORRIDOR" || up == "ROAD" || up == "ALIGN") {
        out.action = AssistantAction::RunCorridor;
        return out;
    }
    if (up == "STRATA" || up == "_STRATA") {
        out.action = AssistantAction::ComputeStrata;
        return out;
    }
    if (up == "HAUL" || up == "_HAUL") {
        out.action = AssistantAction::ComputeHaul;
        return out;
    }
    if (up == "SLOPE" || up == "_SLOPE") {
        out.action = AssistantAction::ComputeSlope;
        return out;
    }
    if (up == "PIT" || up == "EXCAVATE") {
        out.action = AssistantAction::RunPit;
        return out;
    }
    if (up == "RUNOFF" || up == "_RUNOFF" || up == "HYDRO") {
        out.action = AssistantAction::RunRunoff;
        return out;
    }
    if (up == "WALL" || up == "_WALL") {
        out.action = AssistantAction::RunWallCompare;
        return out;
    }
    if (up == "BOXQUERY" || up == "BOX" || up == "_BOX") {
        out.action = AssistantAction::ToggleBoxQuery;
        return out;
    }
    if (up == "QUERYPT" || up == "QPT" || up == "_QPT") {
        out.action = AssistantAction::ToggleQueryPoint;
        return out;
    }
    if (up == "GEOSTRATA" || up == "ROCK" || up == "GEOLOGY") {
        out.action = AssistantAction::RunGeoStrata;
        return out;
    }
    if (up == "BISHOP" || up == "STABILITY" || up == "FS") {
        out.action = AssistantAction::RunSlopeStability;
        return out;
    }
    if (up == "STORMWATER" || up == "CULVERT" || up == "WATERSHED") {
        out.action = AssistantAction::RunStormwater;
        return out;
    }
    if (up == "CARBON" || up == "CO2" || up == "ESG") {
        out.action = AssistantAction::RunCarbonBalance;
        return out;
    }
    if (up == "STORAGE" || up == "POND" || up == "RESERVOIR") {
        out.action = AssistantAction::RunStorageCurve;
        return out;
    }
    if (up == "PAD" || up == "FFE" || up == "PADGRADE") {
        out.action = AssistantAction::RunPadGrading;
        return out;
    }
    if (up == "STAKEOUT" || up == "STAKE" || up == "LAYING") {
        out.action = AssistantAction::RunStakeout;
        return out;
    }
    if (up == "HELMERT" || up == "4PARAM") {
        out.action = AssistantAction::RunHelmert;
        return out;
    }
    if (up == "TRENCH" || up == "PIPETRENCH" || up == "PIPE") {
        out.action = AssistantAction::RunTrench;
        return out;
    }
    if (up == "PROGRESS" || up == "AUDIT" || up == "SETTLE") {
        out.action = AssistantAction::RunProgressAudit;
        return out;
    }
    if (up == "STOCKPILE" || up == "HEAP" || up == "PILE") {
        out.action = AssistantAction::RunStockpile;
        return out;
    }
    if (up == "VIEWSHED" || up == "LOS") {
        out.action = AssistantAction::RunViewshed;
        return out;
    }
    if (up == "SOLAR" || up == "ASPECT" || up == "PV") {
        out.action = AssistantAction::RunSolar;
        return out;
    }
    if (up == "FLOOD" || up == "INUNDATION" || up == "WATERLEVEL") {
        out.action = AssistantAction::RunFloodSim;
        return out;
    }
    if (up == "PHASING" || up == "SCURVE" || up == "PHASES") {
        out.action = AssistantAction::RunPhasing;
        return out;
    }
    if (up == "BOREHOLE" || up == "BEDROCK" || up == "BLAST") {
        out.action = AssistantAction::RunBorehole;
        return out;
    }
    if (up == "DIAG" || up == "ANOMALY" || up == "CHECK" || up == "AI") {
        out.action = AssistantAction::RunDiagnostics;
        return out;
    }
    if (up == "CLEAN" || up == "REPAIR") {
        out.action = AssistantAction::CleanAnomalies;
        return out;
    }
    if (up == "UNCERT" || up == "SURVEY" || up == "REC") {
        out.action = AssistantAction::RunUncertainty;
        return out;
    }
    if (up == "SIGNIF" || up == "LOD") {
        out.action = AssistantAction::AnalyzeSignificance;
        return out;
    }
    if (up == "THIN" || up == "DECIMATE") {
        out.action = AssistantAction::ThinPoints;
        return out;
    }
    if (up == "DRAIN" || up == "PONDING") {
        out.action = AssistantAction::CheckDrainage;
        return out;
    }
    if (up == "SENSITIVITY" || up == "CURVE") {
        out.action = AssistantAction::RunSensitivity;
        return out;
    }
    if (up == "PARETO" || up == "MULTIOBJ") {
        out.action = AssistantAction::RunPareto;
        return out;
    }
    if (up == "BENCH" || up == "STEPPED" || up == "TERRACE") {
        out.action = AssistantAction::OptimizeStepped;
        return out;
    }
    if (up == "MULTIBENCH" || up == "DPBENCH" || up == "TERRACES") {
        out.action = AssistantAction::OptimizeMultiBench;
        return out;
    }
    if (up == "APPLY_BENCH" || up == "APPLYBENCH") {
        out.action = AssistantAction::ApplyMultiBench;
        return out;
    }
    if (up == "FLEET" || up == "SCHEDULE" || up == "MACHINES") {
        out.action = AssistantAction::EstimateFleet;
        return out;
    }
    if (up == "MEASURE" || up == "DIST" || up == "DI") {
        out.action = AssistantAction::MeasureDist;
        return out;
    }
    if (up == "AREA" || up == "AA") {
        out.action = AssistantAction::MeasureArea;
        return out;
    }
    if (up == "3D") {
        out.action = AssistantAction::SetView3D;
        return out;
    }
    if (up == "2D") {
        out.action = AssistantAction::SetView2D;
        return out;
    }
    if (up == "GRID" || up == "_GRID") {
        out.action = AssistantAction::ToggleGrid;
        return out;
    }
    if (up == "CONTOUR" || up == "_CONTOUR") {
        out.action = AssistantAction::ToggleContours;
        return out;
    }
    if (up == "PROFILE" || up == "_PROFILE") {
        out.action = AssistantAction::QuickProfile;
        return out;
    }
    if (up == "ZE" || up == "Z" || up == "ZOOM") {
        out.action = AssistantAction::ZoomExtents;
        return out;
    }
    if (up == "DARK") {
        out.action = AssistantAction::DarkMode;
        return out;
    }
    if (up == "LIGHT") {
        out.action = AssistantAction::LightMode;
        return out;
    }
    if (up == "SWAP") {
        out.action = AssistantAction::SwapCompare;
        return out;
    }
    if (up == "DAT") {
        out.action = AssistantAction::ExportDat;
        return out;
    }
    if (up == "DXF") {
        out.action = AssistantAction::ExportDxf;
        return out;
    }
    if (up == "HTMLRPT" || up == "REPORT") {
        out.action = AssistantAction::ExportHtmlReport;
        return out;
    }
    if (up == "EXP_REC" || up == "RECCSV") {
        out.action = AssistantAction::ExportSurveyRecCsv;
        return out;
    }
    if (up == "EXP_AIDXF" || up == "AIDXF") {
        out.action = AssistantAction::ExportAiDxf;
        return out;
    }
    if (up == "EXP_BOQ" || up == "BOQ") {
        out.action = AssistantAction::ExportBoqCsv;
        return out;
    }
    if (up == "EXP_GEOJSON" || up == "GEOJSON") {
        out.action = AssistantAction::ExportGeoJson;
        return out;
    }
    if (up == "LANDXML" || up == "EXP_XML") {
        out.action = AssistantAction::ExportLandXml;
        return out;
    }
    if (up == "OBJ" || up == "EXP_OBJ") {
        out.action = AssistantAction::ExportObjMesh;
        return out;
    }
    if (up == "STL" || up == "EXP_STL") {
        out.action = AssistantAction::ExportStlMesh;
        return out;
    }
    if (up == "GLB" || up == "EXPORT_GLB" || up == "EXP_GLB" || up == "GLTF") {
        out.action = AssistantAction::ExportGlbMesh;
        return out;
    }
    if (up == "EXP_DEM" || up == "EXPORT_DEM" || up == "DEM_ASC") {
        out.action = AssistantAction::ExportDemAsc;
        return out;
    }
    if (up == "EXP_STAKEOUT" || up == "EXPORT_STAKEOUT") {
        out.action = AssistantAction::ExportStakeoutCsv;
        return out;
    }
    if (up == "EXP_TRENCH" || up == "EXPORT_TRENCH") {
        out.action = AssistantAction::ExportTrenchCsv;
        return out;
    }
    if (up == "EXP_PHASING" || up == "EXPORT_PHASING") {
        out.action = AssistantAction::ExportPhasingCsv;
        return out;
    }
    if (up == "EXP_SVG" || up == "EXPORT_SVG" || up == "SVG") {
        out.action = AssistantAction::ExportPublicationSvg;
        return out;
    }
    if (up == "IMPORT_LANDXML" || up == "IMP_XML") {
        out.action = AssistantAction::ImportLandXml;
        return out;
    }
    if (up == "IMPORT_DEM" || up == "IMP_DEM") {
        out.action = AssistantAction::ImportDemAsc;
        return out;
    }
    if (up == "UNDO" || up == "_UNDO" || up == "U") {
        out.action = AssistantAction::Undo;
        return out;
    }
    if (up == "REDO" || up == "_REDO") {
        out.action = AssistantAction::Redo;
        return out;
    }
    if (up == "CLEAR" || up == "CLS") {
        out.action = AssistantAction::ClearConsole;
        return out;
    }
    if (up.rfind("H=", 0) == 0 || up.rfind("Z=", 0) == 0) {
        std::string arg = trim_str(cmd.substr(2));
        try {
            size_t pos = 0;
            double v = std::stod(arg, &pos);
            if (pos == arg.size() && std::isfinite(v)) {
                out.param1 = v;
                out.has_param1 = true;
                out.action = AssistantAction::SetElevation;
                return out;
            }
        } catch (...) {}
        out.reply = "参数格式错误，示例: H=50.5";
        return out;
    }

    // 2. 中英双语自然语言工程意图解析 + 参数抽取
    auto nums = extract_numbers(cmd);

    if (contains_any(lo, {"帮助", "命令", "指令", "怎么用", "help", "commands"})) {
        out.action = AssistantAction::Help;
        return out;
    }
    if (contains_any(lo, {"清屏", "清空日志", "clear log", "clear console"})) {
        out.action = AssistantAction::ClearConsole;
        return out;
    }
    if (contains_any(lo, {"撤销", "回退", "undo"})) {
        out.action = AssistantAction::Undo;
        return out;
    }
    if (contains_any(lo, {"重做", "恢复上一步", "redo"})) {
        out.action = AssistantAction::Redo;
        return out;
    }
    if (contains_any(lo, {"修复", "清理粗差", "清洗异常", "clean anomaly", "repair outlier", "fix spike"})) {
        out.action = AssistantAction::CleanAnomalies;
        out.reply = "AI助手: 执行测点异常自动修复";
        return out;
    }
    if (contains_any(lo, {"异常", "粗差", "飞点", "体检", "诊断", "健康", "anomaly", "outlier", "diagnos", "health"})) {
        out.action = AssistantAction::RunDiagnostics;
        out.reply = "AI助手: 执行测点空间异常检测与场地健康诊断";
        return out;
    }
    if (contains_any(lo, {"显著性", "检测限", "lod", "conformal", "significance"})) {
        out.action = AssistantAction::AnalyzeSignificance;
        out.reply = "AI助手: 执行共形标定变化显著性 (LoD) 检验";
        return out;
    }
    if (contains_any(lo, {"抽稀", "精简点云", "thinning", "decimate"})) {
        out.action = AssistantAction::ThinPoints;
        if (!nums.empty()) {
            out.param1 = std::clamp(std::abs(nums[0]), 0.01, 2.0);
            out.has_param1 = true;
        }
        out.reply = "AI助手: 执行保精度点云抽稀";
        return out;
    }
    if (contains_any(lo, {"敏感性", "标高曲线", "sensitivity", "elevation curve"})) {
        out.action = AssistantAction::RunSensitivity;
        out.reply = "AI助手: 生成设计标高-方量/综合费用敏感性曲线";
        return out;
    }
    if (contains_any(lo, {"帕累托", "多目标", "方案比选", "pareto", "tradeoff"})) {
        out.action = AssistantAction::RunPareto;
        out.reply = "AI助手: 生成设计面多目标 Pareto 非支配方案前沿";
        return out;
    }
    if (contains_any(lo, {"应用台阶", "应用多级台阶", "采纳台阶", "apply bench", "apply terrace"})) {
        out.action = AssistantAction::ApplyMultiBench;
        out.reply = "AI助手: 将多级台阶设计标高写入当前工程分区设计面";
        return out;
    }
    if (contains_any(lo, {"多级台阶", "坡向台阶", "三级台阶", "四级台阶", "multi bench", "multibench", "dp terrace"}) ||
        (lo.find("级台阶") != std::string::npos && !contains_any(lo, {"双级台阶", "两级台阶"}))) {
        out.action = AssistantAction::OptimizeMultiBench;
        if (!nums.empty()) {
            out.count_param = static_cast<int>(std::lround(std::clamp(nums[0], 2.0, 4.0)));
        } else if (lo.find("四级") != std::string::npos) {
            out.count_param = 4;
        } else if (lo.find("二级") != std::string::npos) {
            out.count_param = 2;
        } else {
            out.count_param = 3;
        }
        out.reply = "AI助手: 执行主坡向自适应动态规划多级台阶优化";
        return out;
    }
    if (contains_any(lo, {"台阶", "阶梯", "二级平场", "双级", "stepped", "terrace", "bench"})) {
        out.action = AssistantAction::OptimizeStepped;
        if (!nums.empty()) {
            out.param1 = std::clamp(std::abs(nums[0]), 0.0, 2000.0);
            out.has_param1 = true;
        }
        out.reply = "AI助手: 执行双级台阶平场及挡土墙联合造价优化";
        return out;
    }
    if (contains_any(lo, {"机械", "挖机", "自卸车", "工期", "台班", "排班", "fleet", "schedule", "excavator", "truck"})) {
        out.action = AssistantAction::EstimateFleet;
        if (!nums.empty()) {
            out.param1 = std::clamp(std::abs(nums[0]), 1.0, 365.0);
            out.has_param1 = true;
        }
        out.reply = "AI助手: 执行土方施工机械配置与工期台班估算";
        return out;
    }
    if (contains_any(lo, {"工程量清单", "报价表", "清单", "boq", "bill of quantities"})) {
        out.action = AssistantAction::ExportBoqCsv;
        out.reply = "AI助手: 导出工程量清单报价表 (BOQ CSV)";
        return out;
    }
    if (contains_any(lo, {"导出论文矢量图", "导出矢量图", "导出svg", "export svg", "publication svg"})) {
        out.action = AssistantAction::ExportPublicationSvg;
        out.reply = "AI助手: 导出论文出版级矢量图 (SVG 1.1)";
        return out;
    }
    if (contains_any(lo, {"geojson", "矢量", "gis"})) {
        out.action = AssistantAction::ExportGeoJson;
        out.reply = "AI助手: 导出 RFC-7946 GeoJSON 矢量成果";
        return out;
    }
    if (contains_any(lo, {"导出管沟", "export trench"})) {
        out.action = AssistantAction::ExportTrenchCsv;
        return out;
    }
    if (contains_any(lo, {"管沟", "排水沟开挖", "电缆沟", "pipe trench", "trench"})) {
        out.action = AssistantAction::RunTrench;
        out.reply = "AI助手: 执行市政管沟开挖/回填/超深支护计算";
        return out;
    }
    if (contains_any(lo, {"积水", "排水", "drainage", "ponding"})) {
        out.action = AssistantAction::CheckDrainage;
        if (!nums.empty()) {
            out.param1 = std::clamp(std::abs(nums[0]), 0.05, 5.0);
            out.has_param1 = true;
        }
        out.reply = "AI助手: 执行场地排水坡度与积水风险检查";
        return out;
    }
    if (contains_any(lo, {"导出补测", "补测点csv", "export survey"})) {
        out.action = AssistantAction::ExportSurveyRecCsv;
        return out;
    }
    if (contains_any(lo, {"补测", "不确定度", "置信区间", "误差分布", "uncertainty", "recommend", "survey point"})) {
        out.action = AssistantAction::RunUncertainty;
        if (!nums.empty()) {
            out.count_param = static_cast<int>(std::lround(std::clamp(nums.back(), 1.0, 50.0)));
        }
        out.reply = "AI助手: 执行不确定度评定与自适应补测点推荐";
        return out;
    }
    if (contains_any(lo, {"费用", "省钱", "成本", "联合优化", "最优方案", "优化总费用", "grade opt", "cost opt", "minimize cost", "optimize cost", "optimize total cost", "total cost"})) {
        out.action = AssistantAction::OptimizeGradeCost;
        if (!nums.empty()) {
            out.param1 = std::clamp(std::abs(nums[0]), 0.2, 25.0);
            out.has_param1 = true;
        }
        out.reply = "AI助手: 启动设计面-土方调配联合费用优化";
        return out;
    }
    if (contains_any(lo, {"最小二乘", "最优斜面", "best fit", "best-fit", "fit plane"})) {
        out.action = AssistantAction::BestFitPlane;
        out.reply = "AI助手: 拟合最小二乘最优斜面";
        return out;
    }
    if (contains_any(lo, {"保坡", "balance plane", "slope balance"})) {
        out.action = AssistantAction::BalancePlane;
        out.reply = "AI助手: 保坡求解零平衡基准标高";
        return out;
    }
    if (contains_any(lo, {"平衡标高", "零平衡", "挖填平衡", "balance elevation", "zero balance"})) {
        out.action = AssistantAction::BalanceH0;
        out.reply = "AI助手: 求解挖填零平衡设计标高 H0";
        return out;
    }
    if (contains_any(lo, {"进度结算", "两期进度", "超挖", "进度审计", "progress audit", "over-excavation"})) {
        out.action = AssistantAction::RunProgressAudit;
        out.reply = "AI助手: 执行两期实测地形动态进度结算与超挖审计";
        return out;
    }
    if (contains_any(lo, {"料堆", "渣土堆", "煤堆", "砂石堆", "stockpile"})) {
        out.action = AssistantAction::RunStockpile;
        out.reply = "AI助手: 执行斜坡基底料堆体体积与价值测算";
        return out;
    }
    if (contains_any(lo, {"通视", "视域", "视线遮挡", "viewshed", "line of sight"})) {
        out.action = AssistantAction::RunViewshed;
        out.reply = "AI助手: 执行两点通视剖面与 360° 视域覆盖分析";
        return out;
    }
    if (contains_any(lo, {"光伏", "坡向", "太阳能", "日照", "solar", "aspect rose"})) {
        out.action = AssistantAction::RunSolar;
        out.reply = "AI助手: 执行光伏场区坡向玫瑰与适建性评估";
        return out;
    }
    if (contains_any(lo, {"导出分期", "export phasing"})) {
        out.action = AssistantAction::ExportPhasingCsv;
        return out;
    }
    if (contains_any(lo, {"洪水", "淹没", "内涝", "flood", "inundation"})) {
        out.action = AssistantAction::RunFloodSim;
        out.reply = "AI助手: 执行二维/三维洪水淹没演进与风险分级分析";
        return out;
    }
    if (contains_any(lo, {"分期", "s曲线", "施工计划", "phasing", "s-curve"})) {
        out.action = AssistantAction::RunPhasing;
        out.reply = "AI助手: 执行分期分区施工排产与累计 S 曲线规划";
        return out;
    }
    if (contains_any(lo, {"钻孔", "基岩", "爆破", "borehole", "bedrock"})) {
        out.action = AssistantAction::RunBorehole;
        out.reply = "AI助手: 执行地质钻孔 3D IDW 基岩面插值与石方爆破算量";
        return out;
    }
    if (contains_any(lo, {"基坑", "沟槽", "开挖算量", "马道", "pit", "excavation pit"})) {
        out.action = AssistantAction::RunPit;
        out.reply = "AI助手: 执行多级放坡基坑/沟槽开挖土方估算";
        return out;
    }
    if (contains_any(lo, {"廊道", "道路", "管线", "路基", "纵坡", "质量曲线", "corridor", "alignment", "mass haul"})) {
        out.action = AssistantAction::RunCorridor;
        out.reply = "AI助手: 执行线性廊道土方计算与纵断面坡度优化";
        return out;
    }
    if (contains_any(lo, {"导出放样", "export stakeout"})) {
        out.action = AssistantAction::ExportStakeoutCsv;
        return out;
    }
    if (contains_any(lo, {"放样", "桩号表", "stakeout"})) {
        out.action = AssistantAction::RunStakeout;
        out.reply = "AI助手: 生成施工放样坐标与高差指令清单";
        return out;
    }
    if (contains_any(lo, {"平行断面", "横断面", "断面法", "桩号", "cross section", "sections"})) {
        out.action = AssistantAction::RunSections;
        if (!nums.empty()) {
            out.param1 = std::clamp(std::abs(nums[0]), 2.0, 200.0);
            out.has_param1 = true;
        }
        if (nums.size() >= 2) {
            out.param2 = nums[1];
            out.has_param2 = true;
        }
        out.reply = "AI助手: 生成平行横断面与平均断面法方量表";
        return out;
    }
    if (contains_any(lo, {"纵断面", "剖面", "profile"})) {
        out.action = AssistantAction::QuickProfile;
        return out;
    }
    if (contains_any(lo, {"分层", "表土", "岩层", "strata", "layers"})) {
        out.action = AssistantAction::ComputeStrata;
        return out;
    }
    if (contains_any(lo, {"调配", "运距", "haul", "transport"})) {
        out.action = AssistantAction::ComputeHaul;
        return out;
    }
    if (contains_any(lo, {"库容", "蓄水", "调蓄池", "水位曲线", "storage curve", "detention pond"})) {
        out.action = AssistantAction::RunStorageCurve;
        out.reply = "AI助手: 计算调蓄池水位-面积-库容曲线";
        return out;
    }
    if (contains_any(lo, {"场坪", "正负零", "建筑平场", "building pad", "pad grading", "ffe"})) {
        out.action = AssistantAction::RunPadGrading;
        out.reply = "AI助手: 执行建筑场坪放坡与零平衡正负零优化";
        return out;
    }
    if (contains_any(lo, {"四参数", "坐标配准", "坐标转换", "helmert", "4-param"})) {
        out.action = AssistantAction::RunHelmert;
        out.reply = "AI助手: 执行大地测量 Helmert 四参数最小二乘配准";
        return out;
    }
    if (contains_any(lo, {"稳定", "安全系数", "滑坡", "bishop", "stability"})) {
        out.action = AssistantAction::RunSlopeStability;
        return out;
    }
    if (contains_any(lo, {"放坡", "边坡", "坡脚", "坡顶", "slope grading", "daylight"})) {
        out.action = AssistantAction::ComputeSlope;
        auto clamp_slope = [](double v) { return std::clamp(std::abs(v), 0.05, 50.0); };
        // 识别如 "1:1.2 1:1.5" 或 "1.2 1.5"
        if (nums.size() >= 4 && std::abs(nums[0] - 1.0) < 1e-6 && std::abs(nums[2] - 1.0) < 1e-6) {
            out.param1 = clamp_slope(nums[1]);
            out.param2 = clamp_slope(nums[3]);
            out.has_param1 = out.has_param2 = true;
        } else if (nums.size() >= 2) {
            out.param1 = clamp_slope(nums[0]);
            out.param2 = clamp_slope(nums[1]);
            out.has_param1 = out.has_param2 = true;
        } else if (nums.size() == 1) {
            out.param1 = out.param2 = clamp_slope(nums[0]);
            out.has_param1 = out.has_param2 = true;
        }
        return out;
    }
    if (contains_any(lo, {"测面积", "量面积", "多边形面积", "measure area", "polygon area"})) {
        out.action = AssistantAction::MeasureArea;
        return out;
    }
    if (contains_any(lo, {"测距", "量测", "距离", "坡度测量", "measure", "distance"})) {
        out.action = AssistantAction::MeasureDist;
        return out;
    }
    if (contains_any(lo, {"3d", "三维", "立体"})) {
        out.action = AssistantAction::SetView3D;
        return out;
    }
    if (contains_any(lo, {"2d", "二维", "平面视图"})) {
        out.action = AssistantAction::SetView2D;
        return out;
    }
    if (contains_any(lo, {"白底", "浅色", "出图", "打印模式", "light mode", "white background"})) {
        out.action = AssistantAction::LightMode;
        return out;
    }
    if (contains_any(lo, {"黑底", "深色", "模型空间", "dark mode", "dark background"})) {
        out.action = AssistantAction::DarkMode;
        return out;
    }
    if (contains_any(lo, {"全图", "居中", "缩放全部", "zoom extents", "fit view"})) {
        out.action = AssistantAction::ZoomExtents;
        return out;
    }
    if (contains_any(lo, {"外轮廓", "凹轮廓", "自动边界", "outline", "concave hull"})) {
        out.action = AssistantAction::AutoOutline;
        return out;
    }
    if (contains_any(lo, {"矩形边界", "rect boundary", "bounding box"})) {
        out.action = AssistantAction::AutoRectBoundary;
        return out;
    }
    if (contains_any(lo, {"清除边界", "删除边界", "clear boundary"})) {
        out.action = AssistantAction::ClearBoundary;
        return out;
    }
    if (contains_any(lo, {"方格网", "grid check"})) {
        out.action = AssistantAction::ToggleGrid;
        return out;
    }
    if (contains_any(lo, {"排洪", "洪峰", "暴雨", "涵洞", "明沟", "stormwater", "culvert"})) {
        out.action = AssistantAction::RunStormwater;
        out.reply = "AI助手: 执行流域汇水排洪与涵洞水力设计 (Rational + Manning)";
        return out;
    }
    if (contains_any(lo, {"径流", "汇水", "水流", "runoff", "watershed"})) {
        out.action = AssistantAction::RunRunoff;
        return out;
    }
    if (contains_any(lo, {"挡墙", "挡土墙", "retaining wall"})) {
        out.action = AssistantAction::RunWallCompare;
        return out;
    }
    if (contains_any(lo, {"框选", "局部算量", "box query"})) {
        out.action = AssistantAction::ToggleBoxQuery;
        return out;
    }
    if (contains_any(lo, {"查高程", "点查", "query point"})) {
        out.action = AssistantAction::ToggleQueryPoint;
        return out;
    }
    if (contains_any(lo, {"岩土", "地质分层", "软岩", "硬岩", "geological strata"})) {
        out.action = AssistantAction::RunGeoStrata;
        return out;
    }
    if (contains_any(lo, {"导入landxml", "import landxml"})) {
        out.action = AssistantAction::ImportLandXml;
        return out;
    }
    if (contains_any(lo, {"导入dem", "import dem", "import asc"})) {
        out.action = AssistantAction::ImportDemAsc;
        return out;
    }
    if (contains_any(lo, {"landxml", "导出xml"})) {
        out.action = AssistantAction::ExportLandXml;
        return out;
    }
    if (contains_any(lo, {"碳排", "借弃土", "绿色施工", "油耗", "co2", "carbon", "borrow spoil"})) {
        out.action = AssistantAction::RunCarbonBalance;
        out.reply = "AI助手: 执行借弃土平衡与绿色施工碳排放核算";
        return out;
    }
    if (contains_any(lo, {"导出glb", "glb", "gltf"})) {
        out.action = AssistantAction::ExportGlbMesh;
        return out;
    }
    if (contains_any(lo, {"导出dem", "高程栅格", "export dem", "export asc"})) {
        out.action = AssistantAction::ExportDemAsc;
        return out;
    }
    if (contains_any(lo, {"等高线", "contour"})) {
        out.action = AssistantAction::ToggleContours;
        return out;
    }
    if (contains_any(lo, {"html", "决策报告", "智能报告", "export report"})) {
        out.action = AssistantAction::ExportHtmlReport;
        return out;
    }
    if (contains_any(lo, {"导出dxf", "输出dxf", "export dxf", "save dxf"})) {
        out.action = AssistantAction::ExportDxf;
        return out;
    }
    if (contains_any(lo, {"导出dat", "cass坐标", "export dat"})) {
        out.action = AssistantAction::ExportDat;
        return out;
    }
    if (contains_any(lo, {"互换", "对调", "swap compare"})) {
        out.action = AssistantAction::SwapCompare;
        return out;
    }
    if (contains_any(lo, {"标高", "高程", "elevation", "design level", "flat level"}) && !nums.empty()) {
        out.param1 = nums.back();
        out.has_param1 = true;
        out.action = AssistantAction::SetElevation;
        return out;
    }
    if (contains_any(lo, {"计算", "算量", "构网", "运行", "calculate", "compute", "run tin"})) {
        out.action = AssistantAction::Calculate;
        return out;
    }

    out.reply = "未能识别指令 \"" + truncate_utf8_preview(cmd, 120) +
                "\"，输入 HELP 查看命令清单，或尝试中文如“优化总费用”、“检查异常点”、“把标高设为50.5”。";
    return out;
}

std::vector<std::string> suggest_command_completions(const std::string& prefix) {
    static const char* kCommands[] = {
        "AI", "AIOPT", "ANOMALY", "APPLY_BENCH", "AREA", "AUTOB", "BALANCE", "BALPLANE", "BENCH", "BISHOP", "BOREHOLE", "BOXQUERY",
        "CALC", "CARBON", "CLEAN", "CLEAR", "CLRBND", "CONTOUR", "CORRIDOR", "DARK", "DAT",
        "DIAG", "DIST", "DRAIN", "DXF", "EXP_AIDXF", "EXP_BOQ", "EXP_DEM", "EXP_GEOJSON", "EXP_GLB", "EXP_PHASING", "EXP_REC", "EXP_STAKEOUT", "EXP_SVG", "EXP_TRENCH", "FITPLANE", "FLEET", "FLOOD", "GEOJSON", "GEOSTRATA", "GLB", "GRID", "H0", "HAUL",
        "HELP", "HELMERT", "HTMLRPT", "IMPORT_DEM", "IMPORT_LANDXML", "LANDXML", "LIGHT", "LOS", "MEASURE", "MULTIBENCH", "OBJ", "OPT", "OUTLINE", "PAD", "PARETO", "PHASING", "PIT", "PROFILE", "PROGRESS",
        "QUERYPT", "REDO", "RUNOFF", "SCURVE", "SECTIONS", "SENSITIVITY", "SIGNIF", "SLOPE", "SOLAR", "STABILITY", "STAKEOUT", "STL", "STOCKPILE", "STORAGE", "STORMWATER", "STRATA", "SWAP", "THIN", "TRENCH", "UNCERT",
        "UNDO", "VIEWSHED", "WALL", "ZE", "2D", "3D"
    };
    std::string up = upper_str(trim_str(prefix));
    std::vector<std::string> matches;
    for (const char* cmd : kCommands) {
        std::string s(cmd);
        if (up.empty() || s.rfind(up, 0) == 0) {
            matches.push_back(s);
        }
    }
    return matches;
}

DiagnosisSummary generate_site_diagnosis(
    const ProjectData& project,
    const CalculationResult* calc_res,
    const SiteHealthReport* health,
    const GradeOptimizationResult* grade_opt,
    const UncertaintyReport* uncertainty) {
    DiagnosisSummary out;
    out.health_score = health ? std::clamp(health->health_score, 0, 100) : 100;

    if (project.points.size() < 3) {
        out.items.push_back({1, "缺少实测地形数据", "请先导入高程测点 (.xlsx / .csv / .dat) 或打开示范工程。"});
        out.headline = "等待导入测点数据";
        return out;
    }

    if (health) {
        if (health->anomalies.empty()) {
            out.items.push_back({0, "测点空间连续性良好", "未检出高程突刺、深坑或孤立坐标飞点。"});
        } else {
            const auto& first_a = health->anomalies.front();
            std::string pt_label = first_a.point_id.empty()
                                       ? ("#" + std::to_string(first_a.point_index))
                                       : first_a.point_id;
            std::ostringstream os;
            os << "检出 " << health->anomalies.size() << " 个疑似异常测点，首条: "
               << pt_label << " (" << first_a.reason << ")。";
            out.items.push_back({1, "存在疑似测量粗差", os.str()});
        }
    }

    if (project.boundary.size() < 3) {
        out.items.push_back({2, "建议设置计算边界", "当前按测点凸包计算；若场地边界呈凹形或有红线要求，建议执行 OUTLINE 或手绘边界。"});
    } else {
        bool bnd_non_finite = false;
        double bnd_area = boundary_ring_abs_area(project.boundary, bnd_non_finite);
        if (bnd_non_finite || bnd_area <= 1e-6) {
            out.items.push_back({1, "计算边界退化为零面积",
                                 "当前边界多边形面积接近 0 或包含非法坐标，请重新绘制边界或执行 OUTLINE 自动提取外轮廓。"});
        }
    }

    if (calc_res) {
        const double total_cut = std::isfinite(calc_res->total_cut) ? std::max(0.0, calc_res->total_cut) : 0.0;
        const double total_fill = std::isfinite(calc_res->total_fill) ? std::max(0.0, calc_res->total_fill) : 0.0;
        const double net_vol = std::isfinite(calc_res->net_volume) ? calc_res->net_volume : (total_cut - total_fill);
        const double comp_area = std::isfinite(calc_res->computed_area) ? calc_res->computed_area : 0.0;

        if (comp_area <= 1e-9 || calc_res->triangle_count <= 0) {
            out.items.push_back({1, "有效计算域为空",
                                 "当前有效计算面积或三角网数量为 0，请检查边界是否覆盖测点或挖空区是否过大。"});
        } else {
            double vol_sum = total_cut + total_fill;
            if (vol_sum > 1e-6) {
                double imbal = std::isfinite(vol_sum)
                                   ? (std::abs(net_vol) / vol_sum * 100.0)
                                   : (std::abs(0.5 * total_cut - 0.5 * total_fill) /
                                      (0.5 * total_cut + 0.5 * total_fill) * 100.0);
                if (!std::isfinite(imbal)) imbal = 0.0;
                std::ostringstream os;
                os << std::fixed << std::setprecision(1)
                   << "挖方 " << total_cut << " m³，填方 " << total_fill
                   << " m³，净余缺 " << net_vol << " m³（不平衡率 " << imbal << "%）。";
                if (imbal > 15.0 && !calc_res->is_compare) {
                    os << " 建议求解零平衡标高 H0 或运行联合费用优化降低外运/借土成本。";
                    out.items.push_back({2, "挖填不平衡度偏高", os.str()});
                } else {
                    out.items.push_back({0, "土方平衡度可控", os.str()});
                }
            } else {
                out.items.push_back({0, "挖填方量为零",
                                     "当前设计面与实测地形高度一致，挖填方量接近 0 m³。"});
            }
        }

        if (calc_res->grid_check.has_value()) {
            const double gc_cut = calc_res->grid_check->total_cut;
            const double gc_fill = calc_res->grid_check->total_fill;
            if (total_cut > 1e-6 && std::isfinite(gc_cut)) {
                double diff_pct = std::abs(gc_cut - total_cut) / total_cut * 100.0;
                if (std::isfinite(diff_pct)) {
                    std::ostringstream os;
                    os << std::fixed << std::setprecision(2)
                       << "方格网法校核挖方相对偏差 " << diff_pct << "%（TIN 法精确剖分零线，方格网仅作复核参考）。";
                    out.items.push_back({diff_pct > 5.0 ? 1 : 0, "双算法校核完成", os.str()});
                }
            } else if (total_fill > 1e-6 && std::isfinite(gc_fill)) {
                double diff_pct = std::abs(gc_fill - total_fill) / total_fill * 100.0;
                if (std::isfinite(diff_pct)) {
                    std::ostringstream os;
                    os << std::fixed << std::setprecision(2)
                       << "方格网法校核填方相对偏差 " << diff_pct << "%（TIN 法精确剖分零线，方格网仅作复核参考）。";
                    out.items.push_back({diff_pct > 5.0 ? 1 : 0, "双算法校核完成", os.str()});
                }
            }
        }
    }

    if (grade_opt && grade_opt->converged && std::isfinite(grade_opt->optimized.total_cost)) {
        const double sav = std::isfinite(grade_opt->savings_vs_flat) ? grade_opt->savings_vs_flat : 0.0;
        const double sav_pct = std::isfinite(grade_opt->savings_pct_vs_flat) ? grade_opt->savings_pct_vs_flat : 0.0;
        std::ostringstream os;
        os << std::fixed << std::setprecision(1)
           << "AI 联合费用最优斜面综合成本 ¥" << grade_opt->optimized.total_cost;
        if (sav >= 0.0) {
            os << "，较平场平衡节省 ¥" << sav << "（" << sav_pct << "%）。";
        } else {
            os << "，受约束条件影响较平场平衡高出 ¥" << (-sav) << "。";
        }
        out.items.push_back({sav_pct >= 5.0 ? 2 : 0, "设计面联合节费方案就绪", os.str()});
    }

    if (uncertainty) {
        const double cut_ci = std::isfinite(uncertainty->cut_rel_ci95_pct) ? uncertainty->cut_rel_ci95_pct : 0.0;
        const double fill_ci = std::isfinite(uncertainty->fill_rel_ci95_pct) ? uncertainty->fill_rel_ci95_pct : 0.0;
        std::ostringstream os;
        os << std::fixed << std::setprecision(1)
           << "95% 不确定度半宽：挖方 ±" << cut_ci
           << "%，填方 ±" << fill_ci << "%。";
        if (!uncertainty->recommendations.empty()) {
            os << " 已按曲率-面积误差尺度推荐 " << uncertainty->recommendations.size() << " 处高收益补测点。";
        }
        out.items.push_back({(cut_ci > 5.0 || fill_ci > 5.0) ? 2 : 0,
                             "精度不确定度与补测建议", os.str()});
    }

    out.headline = "场地健康分 " + std::to_string(out.health_score) + "/100 · 生成 " +
                   std::to_string(out.items.size()) + " 条工程诊断建议";
    return out;
}

} // namespace tin
