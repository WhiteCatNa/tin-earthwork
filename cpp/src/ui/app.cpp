#include "ui/app.hpp"

#include "core/geometry.hpp"
#include "core/version.hpp"
#include "io/io.hpp"
#include "imgui.h"

#ifdef _WIN32
#include <commdlg.h>
#elif defined(__APPLE__)
namespace tin::ui {
std::optional<std::string> macos_open_file_dialog(const std::string& title);
std::optional<std::string> macos_save_file_dialog(const std::string& title,
                                                  const std::string& default_name);
void macos_terminate_app();
} // namespace tin::ui
#endif

#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <functional>
#include <iomanip>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <utility>

#ifndef _WIN32
#include <fcntl.h>
#include <unistd.h>
#endif

namespace tin::ui {

namespace {

double finite_or(double v, double fallback = 0.0) {
    return std::isfinite(v) ? v : fallback;
}

std::string format_num(double v, int decimals = 2) {
    if (!std::isfinite(v)) return "--";
    decimals = std::clamp(decimals, 0, 10);
    bool neg = v < 0.0;
    double abs_v = std::abs(v);
    if (abs_v >= 1e15) {
        std::ostringstream oss;
        oss << std::scientific << std::setprecision(std::min(decimals, 4)) << v;
        return oss.str();
    }
    std::ostringstream oss;
    oss << std::fixed << std::setprecision(decimals) << abs_v;
    std::string raw = oss.str();

    size_t dot = raw.find('.');
    std::string int_part = (dot == std::string::npos) ? raw : raw.substr(0, dot);
    std::string frac_part = (dot == std::string::npos) ? "" : raw.substr(dot);

    std::string grouped;
    grouped.reserve(int_part.size() + int_part.size() / 3 + 2);
    int cnt = 0;
    for (auto it = int_part.rbegin(); it != int_part.rend(); ++it) {
        if (cnt > 0 && cnt % 3 == 0) grouped.push_back(',');
        grouped.push_back(*it);
        ++cnt;
    }
    std::reverse(grouped.begin(), grouped.end());
    if (neg && abs_v >= 0.5 * std::pow(10.0, -decimals)) {
        grouped.insert(grouped.begin(), '-');
    }
    return grouped + frac_part;
}

std::filesystem::path fs_path_from_utf8(const std::string& utf8_path) {
#ifdef _WIN32
    return std::filesystem::path(utf8_to_wide(utf8_path));
#else
    return std::filesystem::path(utf8_path);
#endif
}

std::string utf8_from_fs_path(const std::filesystem::path& p) {
#ifdef _WIN32
    return wide_to_utf8(p.wstring());
#else
    return p.string();
#endif
}

std::string display_basename_utf8(const std::string& utf8_path) {
    if (utf8_path.empty()) return "(未命名)";
    std::filesystem::path p = fs_path_from_utf8(utf8_path);
    std::string fn = utf8_from_fs_path(p.filename());
    return fn.empty() ? utf8_path : fn;
}

std::string sanitize_filename_stem(const std::string& raw) {
    std::string out;
    out.reserve(raw.size());
    for (unsigned char ch : raw) {
        if (ch < 0x20 || ch == '/' || ch == '\\' || ch == ':' || ch == '*' ||
            ch == '?' || ch == '"' || ch == '<' || ch == '>' || ch == '|') {
            out.push_back('_');
        } else {
            out.push_back(static_cast<char>(ch));
        }
    }
    while (!out.empty() && (out.back() == ' ' || out.back() == '.')) {
        out.pop_back();
    }
    size_t lead = 0;
    while (lead < out.size() && (out[lead] == ' ' || out[lead] == '.')) ++lead;
    if (lead > 0) out.erase(0, lead);
    return out.empty() ? std::string("TIN土方计算项目") : out;
}

std::size_t count_finite_points(const std::vector<SurveyPoint>& pts) {
    std::size_t n = 0;
    for (const auto& p : pts) {
        if (std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(p.z)) ++n;
    }
    return n;
}

bool ring_is_valid_polygon(const std::vector<XY>& ring, double* area_out = nullptr) {
    if (ring.size() < 3) {
        if (area_out) *area_out = 0.0;
        return false;
    }
    for (const auto& pt : ring) {
        if (!std::isfinite(pt.x) || !std::isfinite(pt.y)) {
            if (area_out) *area_out = 0.0;
            return false;
        }
    }
    const double area = std::abs(signed_area(ring));
    if (area_out) *area_out = std::isfinite(area) ? area : 0.0;
    return std::isfinite(area) && area > 1e-6;
}

bool compute_points_bbox(const std::vector<SurveyPoint>& pts,
                         double& min_x, double& max_x, double& min_y, double& max_y) {
    bool ok = false;
    for (const auto& p : pts) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z)) continue;
        if (!ok) {
            min_x = max_x = p.x;
            min_y = max_y = p.y;
            ok = true;
        } else {
            min_x = std::min(min_x, p.x);
            max_x = std::max(max_x, p.x);
            min_y = std::min(min_y, p.y);
            max_y = std::max(max_y, p.y);
        }
    }
    return ok;
}

bool compute_ring_bbox(const std::vector<XY>& ring,
                       double& min_x, double& max_x, double& min_y, double& max_y) {
    bool ok = false;
    for (const auto& p : ring) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
        if (!ok) {
            min_x = max_x = p.x;
            min_y = max_y = p.y;
            ok = true;
        } else {
            min_x = std::min(min_x, p.x);
            max_x = std::max(max_x, p.x);
            min_y = std::min(min_y, p.y);
            max_y = std::max(max_y, p.y);
        }
    }
    return ok;
}

std::atomic<std::uint64_t> g_atomic_save_seq{0};

std::filesystem::path make_atomic_temp_path(const std::filesystem::path& target) {
    const std::uint64_t seq = g_atomic_save_seq.fetch_add(1, std::memory_order_relaxed) + 1;
    const auto now_ns = static_cast<std::uint64_t>(
        std::chrono::steady_clock::now().time_since_epoch().count());
#ifdef _WIN32
    const std::uint64_t pid = static_cast<std::uint64_t>(GetCurrentProcessId());
#else
    const std::uint64_t pid = static_cast<std::uint64_t>(::getpid());
#endif
    std::string base = utf8_from_fs_path(target.filename());
    if (base.empty()) base = "project.tinproj.json";
    std::string tmp_name = "." + base + ".tmp." + std::to_string(pid) + "." +
                           std::to_string(seq) + "." + std::to_string(now_ns);
    if (target.has_parent_path()) {
        return target.parent_path() / fs_path_from_utf8(tmp_name);
    }
    return fs_path_from_utf8(tmp_name);
}

void merge_unique_issues(std::vector<std::string>& dst, const std::vector<std::string>& extra) {
    for (const auto& msg : extra) {
        if (std::find(dst.begin(), dst.end(), msg) == dst.end()) {
            dst.push_back(msg);
        }
    }
}

float split_button_width(int count) {
    const int n = std::max(1, count);
    const float avail = std::max(40.0f, ImGui::GetContentRegionAvail().x);
    const float sp = ImGui::GetStyle().ItemSpacing.x;
    return std::max(36.0f, (avail - sp * static_cast<float>(n - 1)) / static_cast<float>(n));
}

std::string trim_copy(const std::string& s) {
    size_t a = 0;
    while (a < s.size() && std::isspace(static_cast<unsigned char>(s[a]))) ++a;
    size_t b = s.size();
    while (b > a && std::isspace(static_cast<unsigned char>(s[b - 1]))) --b;
    return s.substr(a, b - a);
}

std::string upper_ascii(std::string s) {
    for (char& ch : s) {
        ch = static_cast<char>(std::toupper(static_cast<unsigned char>(ch)));
    }
    return s;
}

const char* tool_name_cn(CadToolMode mode) {
    switch (mode) {
    case CadToolMode::Select: return "选择/查询";
    case CadToolMode::DrawBoundary: return "绘制计算边界";
    case CadToolMode::DrawHole: return "绘制挖空区";
    case CadToolMode::DrawBreakline: return "绘制特征线";
    case CadToolMode::PickProfile: return "拾取纵断面";
    case CadToolMode::MeasureDist: return "交互测距/坡度";
    case CadToolMode::MeasureArea: return "测面积/局部方量";
    case CadToolMode::BoxQuery: return "框选局部算量";
    case CadToolMode::QueryPoint: return "点查高程标注";
    }
    return "选择/查询";
}

void cad_tooltip(const char* desc) {
    if (desc && desc[0] != '\0' &&
        ImGui::IsItemHovered(ImGuiHoveredFlags_DelayShort | ImGuiHoveredFlags_AllowWhenDisabled)) {
        ImGui::SetTooltip("%s", desc);
    }
}

bool colored_button(const char* label, const ImVec4& bg, const ImVec4& hover, const ImVec4& active,
                    const ImVec2& size = ImVec2(0, 0)) {
    const ImVec4 white = rgba(0xFF, 0xFF, 0xFF);
    const ImVec4 ink = rgba(0x0F, 0x17, 0x2A);
    const ImVec4 fg = (contrast_ratio(white, bg) >= contrast_ratio(ink, bg)) ? white : ink;
    ImGui::PushStyleColor(ImGuiCol_Button, bg);
    ImGui::PushStyleColor(ImGuiCol_ButtonHovered, hover);
    ImGui::PushStyleColor(ImGuiCol_ButtonActive, active);
    ImGui::PushStyleColor(ImGuiCol_Text, fg);
    bool clicked = ImGui::Button(label, size);
    ImGui::PopStyleColor(4);
    return clicked;
}

void draw_section_bar(const char* title, ImU32 accent_override = 0) {
    const ThemePalette& pal = theme_palette(is_dark_theme());
    const float dpi = current_dpi_scale();
    ImDrawList* dl = ImGui::GetWindowDrawList();
    ImVec2 p = ImGui::GetCursorScreenPos();
    float w = std::max(40.0f, ImGui::GetContentRegionAvail().x);
    float pad_y = std::round(4.0f * dpi);
    float h = ImGui::GetTextLineHeight() + pad_y * 2.0f;
    ImU32 accent = (accent_override != 0) ? accent_override : pal.accent_u32;
    dl->AddRectFilled(p, ImVec2(p.x + w, p.y + h), pal.surface_elevated_u32, 5.0f);
    dl->AddRect(p, ImVec2(p.x + w, p.y + h), pal.border_u32, 5.0f);
    dl->AddRectFilled(ImVec2(p.x + 1.0f, p.y + 2.0f), ImVec2(p.x + 4.0f, p.y + h - 2.0f), accent, 1.5f);
    dl->PushClipRect(ImVec2(p.x + 8.0f * dpi, p.y), ImVec2(p.x + w - 4.0f * dpi, p.y + h), true);
    dl->AddText(ImVec2(p.x + 10.0f * dpi, p.y + pad_y), pal.text_primary_u32, title);
    dl->PopClipRect();
    ImGui::Dummy(ImVec2(w, h + 3.0f * dpi));
}

struct CommandHistCtx {
    std::vector<std::string>* list;
    int* pos;
    std::function<void(const std::string&)> on_log;
};

int command_history_callback(ImGuiInputTextCallbackData* data) {
    auto* ctx = static_cast<CommandHistCtx*>(data->UserData);
    if (!ctx) return 0;

    if (data->EventFlag == ImGuiInputTextFlags_CallbackCompletion) {
        std::string cur(data->Buf, static_cast<size_t>(std::max(0, data->BufTextLen)));
        auto cands = suggest_command_completions(cur);
        if (cands.size() == 1) {
            data->DeleteChars(0, data->BufTextLen);
            data->InsertChars(0, cands[0].c_str());
        } else if (cands.size() > 1) {
            // 计算最长公共前缀并输出候选清单
            std::string lcp = cands[0];
            for (size_t i = 1; i < cands.size(); ++i) {
                size_t k = 0;
                while (k < lcp.size() && k < cands[i].size() && lcp[k] == cands[i][k]) ++k;
                lcp.resize(k);
            }
            if (lcp.size() > cur.size()) {
                data->DeleteChars(0, data->BufTextLen);
                data->InsertChars(0, lcp.c_str());
            } else if (ctx->on_log) {
                std::string hint = "补全候选: ";
                for (size_t i = 0; i < std::min<size_t>(cands.size(), 10); ++i) {
                    if (i > 0) hint += " | ";
                    hint += cands[i];
                }
                ctx->on_log(hint);
            }
        }
        return 0;
    }

    if (data->EventFlag == ImGuiInputTextFlags_CallbackHistory && ctx->list && !ctx->list->empty()) {
        int n = static_cast<int>(ctx->list->size());
        int prev = *ctx->pos;
        if (data->EventKey == ImGuiKey_UpArrow) {
            if (*ctx->pos == -1) *ctx->pos = n - 1;
            else if (*ctx->pos > 0) --(*ctx->pos);
        } else if (data->EventKey == ImGuiKey_DownArrow) {
            if (*ctx->pos != -1) {
                ++(*ctx->pos);
                if (*ctx->pos >= n) *ctx->pos = -1;
            }
        }
        if (prev != *ctx->pos) {
            const char* text = (*ctx->pos >= 0 && *ctx->pos < n)
                                   ? (*ctx->list)[static_cast<size_t>(*ctx->pos)].c_str()
                                   : "";
            data->DeleteChars(0, data->BufTextLen);
            data->InsertChars(0, text);
        }
    }
    return 0;
}

void configure_calculator_with_settings(TINEarthworkCalculator& calc,
                                        const ProjectData& proj,
                                        const CalculationSettings& settings) {
    calc.add_points(proj.points);
    const double safe_elev = std::isfinite(settings.design_elevation)
                                 ? settings.design_elevation
                                 : 0.0;
    if (settings.design_mode == DesignMode::Flat) {
        if (settings.use_partition && !settings.partition.empty()) {
            calc.set_design_elevations(settings.partition, safe_elev);
        } else {
            calc.set_design_elevation(safe_elev);
        }
    } else if (settings.design_mode == DesignMode::Plane) {
        calc.set_design_plane(
            settings.design_plane,
            settings.use_partition ? settings.partition : std::map<std::string, double>{});
    } else if (settings.design_mode == DesignMode::Compare) {
        calc.set_compare_points(proj.compare_points);
    }

    if (!proj.boundary.empty()) {
        calc.set_boundary(proj.boundary);
    }
    if (!proj.holes.empty()) {
        calc.set_holes(proj.holes, true);
    }
    if (!proj.breaklines.empty()) {
        calc.set_breaklines(proj.breaklines);
    }
    if (std::isfinite(settings.max_edge_length) && settings.max_edge_length > 0.0) {
        calc.set_max_edge_length(settings.max_edge_length);
    }
    SoilFactors sf = settings.soil_factors;
    if (!std::isfinite(sf.loose) || sf.loose <= 1e-6) sf.loose = 1.0;
    if (!std::isfinite(sf.compact) || sf.compact <= 1e-6) sf.compact = 1.0;
    calc.set_soil_factors(sf);
}

} // namespace

CassApp::CassApp(NativeWindowHandle hwnd, const ThemeFonts& fonts)
    : hwnd_(hwnd), fonts_(fonts) {
    status_text_ = "就绪 — 请导入高程测点 (.xlsx/.csv/.dat) 或打开工程 (.tinproj.json)";
    sync_project_name_buffer();
    log_cmd(std::string("南方CASS TIN土方自动算量工作站 v") + TIN_CASS_VERSION_STR +
            " (" + TIN_CASS_EDITION_STR + " | " + TIN_CASS_BACKEND_STR + ")");
    log_cmd("输入 HELP 查看可用 CAD 快捷指令，按 F5 立即执行 TIN 算量，鼠标滚轮缩放，中键/左键拖拽平移。");
}

CassApp::~CassApp() {
    wait_async_tasks();
}

void CassApp::mark_dirty(bool mark_result_stale) {
    current_revision_ = ++next_revision_;
    if (mark_result_stale && result_.has_value()) {
        result_stale_ = true;
    }
    cached_pt_rev_ = 0;
}

void CassApp::dismiss_import_error() {
    last_import_error_.clear();
    if (import_state_ == ImportState::Error) {
        import_state_ = project_.points.empty() ? ImportState::Idle : ImportState::Loaded;
    }
    if (!project_.points.empty()) {
        std::ostringstream oss;
        oss << "已恢复原数据（" << (loaded_points_source_.empty() ? project_.project_name : display_basename_utf8(loaded_points_source_))
            << "，" << project_.points.size() << " 点）";
        status_text_ = oss.str();
    } else {
        status_text_ = "就绪 — 请导入高程测点 (.xlsx/.csv/.dat) 或打开工程 (.tinproj.json)";
    }
}

bool CassApp::has_degenerate_boundary(std::string* reason) const {
    if (project_.boundary.empty()) return false;
    if (project_.boundary.size() < 3) {
        if (reason) *reason = "计算边界顶点少于 3 个（退化边界）";
        return true;
    }
    double area = 0.0;
    if (!ring_is_valid_polygon(project_.boundary, &area)) {
        if (reason) *reason = "计算边界退化（面积为零或含非法坐标）";
        return true;
    }
    return false;
}

void CassApp::record_import_failure(const std::string& op_label,
                                    const std::string& path,
                                    const std::string& reason) {
    const std::string fname = display_basename_utf8(path);
    std::ostringstream oss;
    oss << op_label << "失败（" << fname << "）: " << reason;
    if (!project_.points.empty()) {
        const std::string kept = loaded_points_source_.empty()
                                     ? project_.project_name
                                     : display_basename_utf8(loaded_points_source_);
        oss << "  |  已保全原数据（来源: " << kept << "，" << project_.points.size() << " 点）";
    }
    import_state_ = ImportState::Error;
    last_import_error_ = oss.str();
    status_text_ = last_import_error_;
    log_cmd("错误: " + last_import_error_);
}

void CassApp::reap_retired_workers() {
    auto it = retired_workers_.begin();
    while (it != retired_workers_.end()) {
        if (it->slot && it->slot->finished.load(std::memory_order_acquire)) {
            if (it->thread.joinable()) it->thread.join();
            it = retired_workers_.erase(it);
        } else {
            ++it;
        }
    }
}

void CassApp::retire_active_async_worker() {
    if (async_slot_) {
        async_slot_->cancel.store(true, std::memory_order_release);
    }
    if (async_worker_.joinable()) {
        if (async_slot_ && async_slot_->finished.load(std::memory_order_acquire)) {
            async_worker_.join();
        } else {
            retired_workers_.push_back(RetiredWorker{async_slot_, std::move(async_worker_)});
        }
    }
    async_slot_.reset();
    reap_retired_workers();
}

void CassApp::cancel_async_tasks() {
    const bool was_busy = is_async_busy();
    ++async_generation_;
    retire_active_async_worker();
    if (import_state_ == ImportState::Loading) {
        import_state_ = project_.points.empty() ? ImportState::Idle : ImportState::Loaded;
    }
    if (was_busy) {
        status_text_ = "已取消后台任务，原工程状态未受影响";
        log_cmd("提示: " + status_text_);
    }
}

void CassApp::wait_async_tasks() {
    ++async_generation_;
    if (async_slot_) {
        async_slot_->cancel.store(true, std::memory_order_release);
    }
    if (async_worker_.joinable()) {
        async_worker_.join();
    }
    async_slot_.reset();
    for (auto& rw : retired_workers_) {
        if (rw.slot) rw.slot->cancel.store(true, std::memory_order_release);
        if (rw.thread.joinable()) rw.thread.join();
    }
    retired_workers_.clear();
    if (import_state_ == ImportState::Loading) {
        import_state_ = project_.points.empty() ? ImportState::Idle : ImportState::Loaded;
    }
}

bool CassApp::is_async_busy() const {
    return async_slot_ != nullptr && !async_slot_->finished.load(std::memory_order_acquire);
}

void CassApp::log_cmd(const std::string& line) {
    console_lines_.push_back(line);
    if (console_lines_.size() > 300) {
        console_lines_.erase(console_lines_.begin(), console_lines_.begin() + 100);
    }
}

void CassApp::sync_project_name_buffer() {
    const size_t n = std::min(project_.project_name.size(), sizeof(proj_name_buf_) - 1);
    std::memcpy(proj_name_buf_, project_.project_name.data(), n);
    proj_name_buf_[n] = '\0';
}

void CassApp::reset_derived_results(bool clear_profile) {
    result_.reset();
    if (clear_profile) {
        profile_result_.reset();
        profile_line_.reset();
    }
    last_balance_.reset();
    strata_result_.reset();
    haul_result_.reset();
    slope_result_.reset();
    grade_opt_result_.reset();
    health_report_.reset();
    uncertainty_report_.reset();
    jacobian_report_.reset();
    significance_report_.reset();
    thinning_result_.reset();
    drainage_report_.reset();
    sensitivity_result_.reset();
    pareto_result_.reset();
    stepped_result_.reset();
    multi_bench_result_.reset();
    fleet_result_.reset();
    corridor_result_.reset();
    pit_result_.reset();
    depth_hist_.reset();
    runoff_result_.reset();
    wall_result_.reset();
    geo_strata_result_.reset();
    bishop_result_.reset();
    stormwater_result_.reset();
    carbon_result_.reset();
    storage_result_.reset();
    pad_result_.reset();
    stakeout_result_.reset();
    helmert_result_.reset();
    trench_result_.reset();
    progress_result_.reset();
    stockpile_result_.reset();
    viewshed_result_.reset();
    solar_result_.reset();
    flood_result_.reset();
    phasing_result_.reset();
    borehole_result_.reset();
    diagnosis_summary_.reset();
    selected_tri_id_ = -1;
    selected_section_idx_ = -1;
    result_stale_ = false;
    ++result_serial_;
    cached_vis_tris_.clear();
    cached_tri_filter_ = -1;
    flood_water_level_ = std::numeric_limits<double>::quiet_NaN();
    viewport_3d_.flood_enabled = false;
    canvas_.clear_queries();
    canvas_.clear_draft();
}

void CassApp::update_point_stats() {
    cached_pt_rev_ = 0;
    if (project_.points.empty()) {
        min_nat_z_ = max_nat_z_ = avg_nat_z_ = 0.0;
        min_x_ = max_x_ = min_y_ = max_y_ = 0.0;
        finite_point_count_ = 0;
        issues_ = {};
        merge_unique_issues(issues_.format_errors, import_format_errors_);
        merge_unique_issues(issues_.missing_values, import_missing_values_);
        return;
    }
    bool has_valid = false;
    double sum_z = 0.0;
    size_t valid_count = 0;
    for (const auto& p : project_.points) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z)) continue;
        if (!has_valid) {
            min_nat_z_ = max_nat_z_ = p.z;
            min_x_ = max_x_ = p.x;
            min_y_ = max_y_ = p.y;
            has_valid = true;
        } else {
            min_nat_z_ = std::min(min_nat_z_, p.z);
            max_nat_z_ = std::max(max_nat_z_, p.z);
            min_x_ = std::min(min_x_, p.x);
            max_x_ = std::max(max_x_, p.x);
            min_y_ = std::min(min_y_, p.y);
            max_y_ = std::max(max_y_, p.y);
        }
        sum_z += p.z;
        ++valid_count;
    }
    finite_point_count_ = valid_count;
    if (valid_count == 0) {
        min_nat_z_ = max_nat_z_ = avg_nat_z_ = 0.0;
        min_x_ = max_x_ = min_y_ = max_y_ = 0.0;
    } else {
        avg_nat_z_ = sum_z / static_cast<double>(valid_count);
    }
    ValidationIssues v = validate_points(project_.points);
    // 持久保留本次导入解析阶段产生的跳行/格式错误记录，绝不因后续编辑或重检被洗白（对齐 Python R4）
    merge_unique_issues(v.format_errors, import_format_errors_);
    merge_unique_issues(v.missing_values, import_missing_values_);
    issues_ = std::move(v);
}

bool CassApp::commit_loaded_points(std::vector<SurveyPoint> pts,
                                   ValidationIssues raw_issues,
                                   const std::string& detected_format,
                                   const std::string& utf8_path,
                                   const char* cmd_tag,
                                   bool push_undo,
                                   const std::string& project_name_override) {
    if (pts.empty() || count_finite_points(pts) == 0) {
        record_import_failure("导入测点", utf8_path, "未解析到任何有效有限高程测点");
        return false;
    }

    // 确认新数据有效后再提交，保证 A->B 失败时旧工程 A 零污染
    ++async_generation_;
    retire_active_async_worker();

    if (push_undo && !project_.points.empty()) {
        push_undo_snapshot(true, false);
    } else if (!push_undo) {
        undo_stack_.clear();
        redo_stack_.clear();
    }

    // 若新测点范围与旧边界完全不相交，自动清理陈旧边界/挖空/特征线，避免跨工地残留边界致零面积
    bool cleared_disjoint_geom = false;
    double nmin_x = 0.0, nmax_x = 0.0, nmin_y = 0.0, nmax_y = 0.0;
    if (!project_.boundary.empty() && compute_points_bbox(pts, nmin_x, nmax_x, nmin_y, nmax_y)) {
        double bmin_x = 0.0, bmax_x = 0.0, bmin_y = 0.0, bmax_y = 0.0;
        if (!compute_ring_bbox(project_.boundary, bmin_x, bmax_x, bmin_y, bmax_y) ||
            bmax_x < nmin_x || nmax_x < bmin_x || bmax_y < nmin_y || nmax_y < bmin_y) {
            project_.boundary.clear();
            project_.holes.clear();
            project_.breaklines.clear();
            cleared_disjoint_geom = true;
        }
    }

    project_.points = std::move(pts);
    project_.settings.use_partition = false;
    project_.settings.partition.clear();
    compare_invert_ = 0;

    import_format_errors_ = std::move(raw_issues.format_errors);
    import_missing_values_ = std::move(raw_issues.missing_values);
    loaded_points_source_ = utf8_path;
    last_import_error_.clear();
    import_state_ = ImportState::Loaded;

    reset_derived_results(true);
    update_point_stats();

    // 若默认高程尚未配置或为0且实测高程明显不为0，设置合理初值
    if (finite_point_count_ > 0) {
        double mid_z = std::round(((min_nat_z_ + max_nat_z_) * 0.5) * 100.0) / 100.0;
        if (std::abs(project_.settings.design_elevation) < 1e-9 &&
            (min_nat_z_ > 1.0 || max_nat_z_ < -1.0)) {
            project_.settings.design_elevation = mid_z;
        }
        project_.settings.design_plane.x0 = (min_x_ + max_x_) * 0.5;
        project_.settings.design_plane.y0 = (min_y_ + max_y_) * 0.5;
        project_.settings.design_plane.h0 = mid_z;
    }

    if (!project_name_override.empty()) {
        project_.project_name = project_name_override;
        sync_project_name_buffer();
    } else if (project_.project_name == "TIN土方计算项目" || project_.project_name.empty()) {
        std::filesystem::path fp = fs_path_from_utf8(utf8_path);
        std::string stem = utf8_from_fs_path(fp.stem());
        if (!stem.empty()) {
            project_.project_name = stem;
            sync_project_name_buffer();
        }
    }

    mark_dirty(false);
    zoom_extents();

    std::ostringstream oss;
    oss << "已导入测点 " << project_.points.size() << " 个 [" << detected_format
        << "]，高程范围 " << format_num(min_nat_z_, 2) << " ~ " << format_num(max_nat_z_, 2)
        << " m，质量告警 " << issues_.total_count() << " 项";
    const std::size_t skipped = import_skipped_count();
    if (skipped > 0) {
        oss << "（含读取跳行 " << skipped << " 条）";
    }
    if (cleared_disjoint_geom) {
        oss << "；已清除与新测点不重叠的旧边界/挖空/特征线";
    }
    status_text_ = oss.str();
    log_cmd(std::string("命令: ") + cmd_tag + " -> " + oss.str());
    return true;
}

bool CassApp::commit_loaded_compare(std::vector<SurveyPoint> pts, const std::string& utf8_path) {
    if (count_finite_points(pts) < 3) {
        record_import_failure("导入对比期测点", utf8_path, "有效对比期测点少于 3 个");
        return false;
    }
    ++async_generation_;
    retire_active_async_worker();
    push_undo_snapshot(false, true);
    project_.compare_points = std::move(pts);
    project_.compare_source = utf8_path;
    project_.settings.design_mode = DesignMode::Compare;
    compare_invert_ = 0;
    last_import_error_.clear();
    if (!project_.points.empty()) import_state_ = ImportState::Loaded;
    reset_derived_results(false);
    mark_dirty(false);
    std::ostringstream oss;
    oss << "已加载对比期测点 " << project_.compare_points.size() << " 个，已切换至两期对比模式";
    status_text_ = oss.str();
    log_cmd("命令: IMPORT_COMPARE -> " + oss.str());
    return true;
}

bool CassApp::commit_loaded_project(ProjectData loaded, const std::string& utf8_path) {
    ++async_generation_;
    retire_active_async_worker();

    project_ = std::move(loaded);
    current_project_path_ = utf8_path;
    loaded_points_source_ = utf8_path;
    compare_invert_ = 0;
    import_format_errors_.clear();
    import_missing_values_.clear();
    last_import_error_.clear();
    import_state_ = project_.points.empty() ? ImportState::Idle : ImportState::Loaded;

    sync_project_name_buffer();
    update_point_stats();
    canvas_.layers.contours = project_.settings.contours_enabled;
    canvas_.layers.grid = project_.settings.grid_enabled;
    reset_derived_results(true);
    undo_stack_.clear();
    redo_stack_.clear();
    current_revision_ = ++next_revision_;
    saved_revision_ = current_revision_;
    zoom_extents();

    std::ostringstream oss;
    oss << "已打开工程 [" << project_.project_name << "]：" << project_.points.size()
        << " 个测点，边界顶点 " << project_.boundary.size()
        << " 个，挖空区 " << project_.holes.size()
        << " 个，特征线 " << project_.breaklines.size() << " 条";
    status_text_ = oss.str();
    log_cmd("命令: OPENPROJ -> " + oss.str());
    if (finite_point_count_ >= 3) {
        const std::uint64_t rev_before_calc = current_revision_;
        run_calculation();
        // 自动重算（含自动建议格网步长）不应使刚打开的干净工程变成未保存状态
        if (current_revision_ == rev_before_calc) {
            saved_revision_ = current_revision_;
        }
    }
    return true;
}

void CassApp::commit_calculation_result(CalculationResult res, std::optional<ProfileResult> prof) {
    if (prof.has_value()) {
        profile_result_ = std::move(*prof);
    }
    result_ = std::move(res);
    result_stale_ = false;
    ++result_serial_;
    cached_vis_tris_.clear();
    cached_tri_filter_ = -1;

    depth_hist_ = compute_depth_histogram(*result_);
    if (canvas_.layers.runoff) {
        try {
            runoff_result_ = compute_surface_runoff(*result_);
        } catch (...) {
            runoff_result_.reset();
        }
    } else {
        runoff_result_.reset();
    }
    bool sel_valid = false;
    if (selected_tri_id_ >= 0) {
        for (const auto& t : result_->triangles) {
            if (t.id == selected_tri_id_ && !t.is_boundary) {
                sel_valid = true;
                break;
            }
        }
    }
    if (!sel_valid) selected_tri_id_ = -1;
    selected_section_idx_ = -1;

    std::ostringstream oss;
    oss << "TIN 算量完成：挖方 " << format_num(result_->total_cut, 2)
        << " m3 | 填方 " << format_num(result_->total_fill, 2)
        << " m3 | 净方 " << format_num(result_->net_volume, 2)
        << " m3 | 有效面积 " << format_num(result_->computed_area, 2)
        << " m2 | 三角形 " << result_->triangle_count
        << " 个（耗时 " << format_num(result_->elapsed_ms, 1) << " ms）";
    status_text_ = oss.str();
    log_cmd("命令: _CALC -> " + oss.str());
    for (const auto& w : result_->warnings) {
        log_cmd("  [告警] " + w);
    }
}

bool CassApp::load_points_from_path(const std::string& utf8_path) {
    if (utf8_path.empty()) {
        record_import_failure("导入测点", utf8_path, "文件路径为空");
        return false;
    }
    try {
        auto imp = import_points_file(utf8_path);
        return commit_loaded_points(std::move(imp.points), std::move(imp.issues),
                                    imp.detected_format, utf8_path, "IMPORT_PTS", false);
    } catch (const std::exception& e) {
        record_import_failure("导入测点", utf8_path, e.what());
        return false;
    } catch (...) {
        record_import_failure("导入测点", utf8_path, "未知解析异常");
        return false;
    }
}

bool CassApp::load_compare_from_path(const std::string& utf8_path) {
    if (utf8_path.empty()) {
        record_import_failure("导入对比期测点", utf8_path, "文件路径为空");
        return false;
    }
    try {
        auto imp = import_points_file(utf8_path);
        return commit_loaded_compare(std::move(imp.points), utf8_path);
    } catch (const std::exception& e) {
        record_import_failure("导入对比期测点", utf8_path, e.what());
        return false;
    } catch (...) {
        record_import_failure("导入对比期测点", utf8_path, "未知解析异常");
        return false;
    }
}

bool CassApp::load_project_from_path(const std::string& utf8_path) {
    if (utf8_path.empty()) {
        record_import_failure("打开工程", utf8_path, "文件路径为空");
        return false;
    }
    try {
        ProjectData loaded = load_project_json(utf8_path);
        return commit_loaded_project(std::move(loaded), utf8_path);
    } catch (const std::exception& e) {
        record_import_failure("打开工程", utf8_path, e.what());
        return false;
    } catch (...) {
        record_import_failure("打开工程", utf8_path, "未知读取异常");
        return false;
    }
}

bool CassApp::load_boundary_from_path(const std::string& utf8_path) {
    if (utf8_path.empty()) {
        record_import_failure("导入边界", utf8_path, "文件路径为空");
        return false;
    }
    try {
        auto raw_ring = import_boundary_file(utf8_path);
        auto ring = normalize_ring(raw_ring);
        double area = 0.0;
        if (!ring_is_valid_polygon(ring, &area)) {
            throw std::runtime_error("边界多边形退化（有效顶点不足 3 个或面积为零）");
        }
        ++async_generation_;
        retire_active_async_worker();
        push_undo_snapshot();
        project_.boundary = std::move(ring);
        mark_dirty(true);
        status_text_ = "已导入计算边界（" + std::to_string(project_.boundary.size()) +
                       " 顶点，面积 " + format_num(area, 2) + " m²）";
        log_cmd("命令: IMPORT_BND -> " + status_text_);
        return true;
    } catch (const std::exception& e) {
        record_import_failure("导入边界", utf8_path, e.what());
        return false;
    } catch (...) {
        record_import_failure("导入边界", utf8_path, "未知边界解析异常");
        return false;
    }
}

bool CassApp::load_breaklines_dxf_from_path(const std::string& utf8_path) {
    if (utf8_path.empty()) {
        record_import_failure("导入特征线", utf8_path, "文件路径为空");
        return false;
    }
    try {
        auto bls = import_breaklines_dxf(utf8_path);
        std::vector<Breakline> valid_bls;
        valid_bls.reserve(bls.size());
        for (auto& bl : bls) {
            std::vector<SurveyPoint> clean_pts;
            clean_pts.reserve(bl.points.size());
            for (const auto& pt : bl.points) {
                if (std::isfinite(pt.x) && std::isfinite(pt.y) && std::isfinite(pt.z)) {
                    clean_pts.push_back(pt);
                }
            }
            if (clean_pts.size() >= 2) {
                bl.points = std::move(clean_pts);
                valid_bls.push_back(std::move(bl));
            }
        }
        if (valid_bls.empty()) {
            throw std::runtime_error("DXF 中未解析到有效特征线（需至少 2 个有限顶点）");
        }
        ++async_generation_;
        retire_active_async_worker();
        const std::size_t added = valid_bls.size();
        push_undo_snapshot();
        project_.breaklines.insert(project_.breaklines.end(),
                                   std::make_move_iterator(valid_bls.begin()),
                                   std::make_move_iterator(valid_bls.end()));
        mark_dirty(true);
        status_text_ = "已从 DXF 导入特征线 " + std::to_string(added) + " 条";
        log_cmd("命令: IMPORT_BL -> " + status_text_);
        return true;
    } catch (const std::exception& e) {
        record_import_failure("导入特征线", utf8_path, e.what());
        return false;
    } catch (...) {
        record_import_failure("导入特征线", utf8_path, "未知特征线解析异常");
        return false;
    }
}

bool CassApp::load_landxml_from_path(const std::string& utf8_path) {
    if (utf8_path.empty()) {
        record_import_failure("导入 LandXML", utf8_path, "文件路径为空");
        return false;
    }
    try {
        auto xml = import_landxml_12(utf8_path);
        if (xml.points.empty() || count_finite_points(xml.points) == 0) {
            throw std::runtime_error("LandXML 文件未包含有效三维曲面点");
        }
        if (!commit_loaded_points(std::move(xml.points), ValidationIssues{},
                                  "LandXML 1.2", utf8_path, "IMPORT_LANDXML", true,
                                  xml.surface_name)) {
            return false;
        }
        if (finite_point_count_ >= 3) {
            run_calculation();
        }
        return true;
    } catch (const std::exception& e) {
        record_import_failure("导入 LandXML", utf8_path, e.what());
        return false;
    } catch (...) {
        record_import_failure("导入 LandXML", utf8_path, "未知 LandXML 解析异常");
        return false;
    }
}

bool CassApp::load_dem_asc_from_path(const std::string& utf8_path) {
    if (utf8_path.empty()) {
        record_import_failure("导入 DEM", utf8_path, "文件路径为空");
        return false;
    }
    try {
        auto dem = import_dem_asc(utf8_path, 1);
        if (dem.points.empty() || count_finite_points(dem.points) == 0) {
            throw std::runtime_error("DEM 文件未包含有效高程栅格点");
        }
        if (!commit_loaded_points(std::move(dem.points), std::move(dem.issues),
                                  "Esri ASCII DEM", utf8_path, "IMPORT_DEM", true)) {
            return false;
        }
        if (finite_point_count_ >= 3) {
            run_calculation();
        }
        return true;
    } catch (const std::exception& e) {
        record_import_failure("导入 DEM", utf8_path, e.what());
        return false;
    } catch (...) {
        record_import_failure("导入 DEM", utf8_path, "未知 DEM 解析异常");
        return false;
    }
}

bool CassApp::save_project_to_path(const std::string& utf8_path) {
    if (utf8_path.empty()) {
        status_text_ = "保存工程失败: 目标路径为空";
        log_cmd("错误: " + status_text_);
        return false;
    }
    const std::filesystem::path target = fs_path_from_utf8(utf8_path);
    std::error_code ec;
    if (std::filesystem::is_directory(target, ec) && !ec) {
        status_text_ = "保存工程失败: 目标路径是目录而非文件: " + utf8_path;
        log_cmd("错误: " + status_text_);
        return false;
    }
    const std::filesystem::path tmp = make_atomic_temp_path(target);
    const std::string tmp_utf8 = utf8_from_fs_path(tmp);
    try {
        // 1. 写入同目录唯一临时文件，任何失败绝不截断/破坏已有工程文件
        save_project_json(tmp_utf8, project_);

        std::error_code sz_ec;
        const auto sz = std::filesystem::file_size(tmp, sz_ec);
        if (sz_ec || sz == 0) {
            throw std::runtime_error("临时工程文件校验失败（文件为空）");
        }

        // 2. 落盘并原子替换目标工程文件
#ifdef _WIN32
        const std::wstring tmp_w = tmp.wstring();
        const std::wstring dst_w = target.wstring();
        if (!MoveFileExW(tmp_w.c_str(), dst_w.c_str(),
                         MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
            throw std::runtime_error("原子替换工程文件失败 (Win32 MoveFileExW 错误码 " +
                                     std::to_string(GetLastError()) + ")");
        }
#else
        const int fd = ::open(tmp.c_str(), O_RDONLY);
        if (fd >= 0) {
            if (::fsync(fd) != 0) {}
            ::close(fd);
        }
        std::error_code ren_ec;
        std::filesystem::rename(tmp, target, ren_ec);
        if (ren_ec) {
            throw std::runtime_error("原子替换工程文件失败: " + ren_ec.message());
        }
#endif

        current_project_path_ = utf8_path;
        saved_revision_ = current_revision_;
        status_text_ = "已原子保存工程文件: " + utf8_path;
        log_cmd("命令: SAVEPROJ -> " + status_text_);
        return true;
    } catch (const std::exception& e) {
        std::error_code rm_ec;
        std::filesystem::remove(tmp, rm_ec);
        status_text_ = std::string("保存工程失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    } catch (...) {
        std::error_code rm_ec;
        std::filesystem::remove(tmp, rm_ec);
        status_text_ = "保存工程失败: 未知写入异常";
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::start_async_import_points(const std::string& utf8_path) {
    if (utf8_path.empty()) {
        record_import_failure("导入测点", utf8_path, "文件路径为空");
        return false;
    }
    retire_active_async_worker();
    auto slot = std::make_shared<AsyncSlot>();
    slot->generation = ++async_generation_;
    slot->kind = AsyncSlot::Kind::ImportPoints;
    slot->source_path = utf8_path;
    async_slot_ = slot;
    import_state_ = ImportState::Loading;
    last_import_error_.clear();
    status_text_ = "正在后台导入测点: " + display_basename_utf8(utf8_path) + " ...";

    // 工作线程仅持有 shared_ptr<AsyncSlot> 与值拷贝路径，绝不捕获 this 指针
    async_worker_ = std::thread([slot, path = utf8_path]() {
        struct FinishGuard {
            std::shared_ptr<AsyncSlot> s;
            ~FinishGuard() { s->finished.store(true, std::memory_order_release); }
        } guard{slot};
        if (slot->cancel.load(std::memory_order_acquire)) return;
        try {
            auto imp = import_points_file(path);
            if (slot->cancel.load(std::memory_order_acquire)) return;
            std::lock_guard<std::mutex> lk(slot->result_mutex);
            slot->imported_points = std::move(imp.points);
            slot->imported_issues = std::move(imp.issues);
            slot->detected_format = std::move(imp.detected_format);
        } catch (const std::exception& e) {
            if (!slot->cancel.load(std::memory_order_acquire)) {
                std::lock_guard<std::mutex> lk(slot->result_mutex);
                slot->error_msg = e.what();
            }
        } catch (...) {
            if (!slot->cancel.load(std::memory_order_acquire)) {
                std::lock_guard<std::mutex> lk(slot->result_mutex);
                slot->error_msg = "未知后台导入异常";
            }
        }
    });
    return true;
}

bool CassApp::start_async_import_compare(const std::string& utf8_path) {
    if (utf8_path.empty()) {
        record_import_failure("导入对比期测点", utf8_path, "文件路径为空");
        return false;
    }
    retire_active_async_worker();
    auto slot = std::make_shared<AsyncSlot>();
    slot->generation = ++async_generation_;
    slot->kind = AsyncSlot::Kind::ImportCompare;
    slot->source_path = utf8_path;
    async_slot_ = slot;
    import_state_ = ImportState::Loading;
    last_import_error_.clear();
    status_text_ = "正在后台导入对比期测点: " + display_basename_utf8(utf8_path) + " ...";

    async_worker_ = std::thread([slot, path = utf8_path]() {
        struct FinishGuard {
            std::shared_ptr<AsyncSlot> s;
            ~FinishGuard() { s->finished.store(true, std::memory_order_release); }
        } guard{slot};
        if (slot->cancel.load(std::memory_order_acquire)) return;
        try {
            auto imp = import_points_file(path);
            if (slot->cancel.load(std::memory_order_acquire)) return;
            std::lock_guard<std::mutex> lk(slot->result_mutex);
            slot->imported_points = std::move(imp.points);
        } catch (const std::exception& e) {
            if (!slot->cancel.load(std::memory_order_acquire)) {
                std::lock_guard<std::mutex> lk(slot->result_mutex);
                slot->error_msg = e.what();
            }
        } catch (...) {
            if (!slot->cancel.load(std::memory_order_acquire)) {
                std::lock_guard<std::mutex> lk(slot->result_mutex);
                slot->error_msg = "未知后台对比期导入异常";
            }
        }
    });
    return true;
}

bool CassApp::start_async_load_project(const std::string& utf8_path) {
    if (utf8_path.empty()) {
        record_import_failure("打开工程", utf8_path, "文件路径为空");
        return false;
    }
    retire_active_async_worker();
    auto slot = std::make_shared<AsyncSlot>();
    slot->generation = ++async_generation_;
    slot->kind = AsyncSlot::Kind::LoadProject;
    slot->source_path = utf8_path;
    async_slot_ = slot;
    import_state_ = ImportState::Loading;
    last_import_error_.clear();
    status_text_ = "正在后台打开工程: " + display_basename_utf8(utf8_path) + " ...";

    async_worker_ = std::thread([slot, path = utf8_path]() {
        struct FinishGuard {
            std::shared_ptr<AsyncSlot> s;
            ~FinishGuard() { s->finished.store(true, std::memory_order_release); }
        } guard{slot};
        if (slot->cancel.load(std::memory_order_acquire)) return;
        try {
            ProjectData loaded = load_project_json(path);
            if (slot->cancel.load(std::memory_order_acquire)) return;
            std::lock_guard<std::mutex> lk(slot->result_mutex);
            slot->loaded_project = std::move(loaded);
        } catch (const std::exception& e) {
            if (!slot->cancel.load(std::memory_order_acquire)) {
                std::lock_guard<std::mutex> lk(slot->result_mutex);
                slot->error_msg = e.what();
            }
        } catch (...) {
            if (!slot->cancel.load(std::memory_order_acquire)) {
                std::lock_guard<std::mutex> lk(slot->result_mutex);
                slot->error_msg = "未知后台读取工程异常";
            }
        }
    });
    return true;
}

bool CassApp::start_async_calculation() {
    if (finite_point_count_ < 3) {
        status_text_ = "有效测点少于 3 个，无法构建 TIN 三角网";
        log_cmd("警告: " + status_text_);
        return false;
    }
    if (project_.settings.design_mode == DesignMode::Compare &&
        count_finite_points(project_.compare_points) < 3) {
        status_text_ = "两期对比模式下需先导入至少 3 个有效对比期测点";
        log_cmd("警告: " + status_text_);
        return false;
    }
    std::string bnd_err;
    if (has_degenerate_boundary(&bnd_err)) {
        status_text_ = bnd_err + "，请修正或清除边界后再计算";
        log_cmd("警告: " + status_text_);
        return false;
    }

    retire_active_async_worker();
    auto slot = std::make_shared<AsyncSlot>();
    slot->generation = ++async_generation_;
    slot->kind = AsyncSlot::Kind::Calculate;
    async_slot_ = slot;
    status_text_ = "正在后台执行 TIN 构网与方量计算 ...";

    ProjectData proj_snapshot = project_;
    std::optional<Segment> prof_line = profile_line_;
    double span_x = std::max(max_x_ - min_x_, 10.0);
    double span_y = std::max(max_y_ - min_y_, 10.0);

    async_worker_ = std::thread([slot, proj = std::move(proj_snapshot), prof_line, span_x, span_y]() {
        struct FinishGuard {
            std::shared_ptr<AsyncSlot> s;
            ~FinishGuard() { s->finished.store(true, std::memory_order_release); }
        } guard{slot};
        if (slot->cancel.load(std::memory_order_acquire)) return;
        try {
            TINEarthworkCalculator calc(proj.settings.design_elevation);
            configure_calculator_with_settings(calc, proj, proj.settings);
            CalculationResult res = calc.run_full_calculation();
            if (slot->cancel.load(std::memory_order_acquire)) return;
            if (proj.settings.contours_enabled) {
                res.contours = extract_elevation_contours(res, proj.settings.contour_interval, 5);
            }
            if (slot->cancel.load(std::memory_order_acquire)) return;
            if (proj.settings.grid_enabled) {
                double sp = proj.settings.grid_spacing;
                if (!std::isfinite(sp) || sp <= 0.0) {
                    sp = suggest_grid_spacing(span_x, span_y);
                }
                res.grid_check = run_grid_check(calc, res, sp);
            }
            if (slot->cancel.load(std::memory_order_acquire)) return;
            std::optional<ProfileResult> prof;
            if (prof_line) {
                prof = sample_profile(calc, prof_line->first, prof_line->second, 240);
            }
            if (slot->cancel.load(std::memory_order_acquire)) return;
            std::lock_guard<std::mutex> lk(slot->result_mutex);
            slot->calc_result = std::move(res);
            slot->profile_result = std::move(prof);
        } catch (const std::exception& e) {
            if (!slot->cancel.load(std::memory_order_acquire)) {
                std::lock_guard<std::mutex> lk(slot->result_mutex);
                slot->error_msg = e.what();
            }
        } catch (...) {
            if (!slot->cancel.load(std::memory_order_acquire)) {
                std::lock_guard<std::mutex> lk(slot->result_mutex);
                slot->error_msg = "未知后台算量异常";
            }
        }
    });
    return true;
}

bool CassApp::poll_async_tasks() {
    reap_retired_workers();
    if (!async_slot_ || !async_slot_->finished.load(std::memory_order_acquire)) {
        return false;
    }
    auto slot = std::move(async_slot_);
    if (async_worker_.joinable()) {
        async_worker_.join();
    }
    // 过期代数或已取消的任务直接静默丢弃（零污染）
    if (slot->cancel.load(std::memory_order_acquire) || slot->generation != async_generation_) {
        if (import_state_ == ImportState::Loading) {
            import_state_ = project_.points.empty() ? ImportState::Idle : ImportState::Loaded;
        }
        return false;
    }

    std::string err;
    std::vector<SurveyPoint> pts;
    ValidationIssues raw_issues;
    std::string fmt;
    std::optional<ProjectData> proj;
    std::optional<CalculationResult> calc_res;
    std::optional<ProfileResult> prof_res;
    {
        std::lock_guard<std::mutex> lk(slot->result_mutex);
        err = std::move(slot->error_msg);
        pts = std::move(slot->imported_points);
        raw_issues = std::move(slot->imported_issues);
        fmt = std::move(slot->detected_format);
        proj = std::move(slot->loaded_project);
        calc_res = std::move(slot->calc_result);
        prof_res = std::move(slot->profile_result);
    }

    switch (slot->kind) {
    case AsyncSlot::Kind::ImportPoints:
        if (!err.empty()) {
            record_import_failure("导入测点", slot->source_path, err);
            return true;
        }
        commit_loaded_points(std::move(pts), std::move(raw_issues), fmt,
                             slot->source_path, "IMPORT_PTS", false);
        return true;
    case AsyncSlot::Kind::ImportCompare:
        if (!err.empty()) {
            record_import_failure("导入对比期测点", slot->source_path, err);
            return true;
        }
        commit_loaded_compare(std::move(pts), slot->source_path);
        return true;
    case AsyncSlot::Kind::LoadProject:
        if (!err.empty() || !proj.has_value()) {
            record_import_failure("打开工程", slot->source_path,
                                  err.empty() ? "工程解析结果为空" : err);
            return true;
        }
        commit_loaded_project(std::move(*proj), slot->source_path);
        return true;
    case AsyncSlot::Kind::Calculate:
        if (!err.empty() || !calc_res.has_value()) {
            status_text_ = std::string("算量执行失败: ") + (err.empty() ? "无结果" : err);
            log_cmd("错误: " + status_text_);
            return true;
        }
        if (project_.settings.grid_enabled && calc_res->grid_check &&
            (!std::isfinite(project_.settings.grid_spacing) || project_.settings.grid_spacing <= 0.0)) {
            project_.settings.grid_spacing = calc_res->grid_check->spacing;
        }
        commit_calculation_result(std::move(*calc_res), std::move(prof_res));
        return true;
    }
    return false;
}

void CassApp::push_undo_snapshot(bool include_points, bool include_compare) {
    EditSnapshot snap;
    snap.boundary = project_.boundary;
    snap.holes = project_.holes;
    snap.breaklines = project_.breaklines;
    snap.settings = project_.settings;
    snap.project_name = project_.project_name;
    snap.compare_invert = compare_invert_;
    snap.revision = current_revision_;
    if (include_points) {
        snap.points = project_.points;
        snap.import_format_errors = import_format_errors_;
        snap.import_missing_values = import_missing_values_;
        snap.loaded_points_source = loaded_points_source_;
    }
    if (include_compare) {
        snap.compare_points = project_.compare_points;
        snap.compare_source = project_.compare_source;
    }
    undo_stack_.push_back(std::move(snap));
    while (undo_stack_.size() > kMaxUndoDepth) {
        undo_stack_.erase(undo_stack_.begin());
    }
    redo_stack_.clear();
}

bool CassApp::undo() {
    if (undo_stack_.empty()) {
        status_text_ = "没有可撤销的操作";
        return false;
    }
    ++async_generation_;
    retire_active_async_worker();

    EditSnapshot prev = std::move(undo_stack_.back());
    undo_stack_.pop_back();
    const bool had_result = result_.has_value();

    EditSnapshot cur;
    cur.boundary = project_.boundary;
    cur.holes = project_.holes;
    cur.breaklines = project_.breaklines;
    cur.settings = project_.settings;
    cur.project_name = project_.project_name;
    cur.compare_invert = compare_invert_;
    cur.revision = current_revision_;
    if (prev.points.has_value()) {
        cur.points = project_.points;
        cur.import_format_errors = import_format_errors_;
        cur.import_missing_values = import_missing_values_;
        cur.loaded_points_source = loaded_points_source_;
    }
    if (prev.compare_points.has_value()) {
        cur.compare_points = project_.compare_points;
        cur.compare_source = project_.compare_source;
    }
    redo_stack_.push_back(std::move(cur));
    while (redo_stack_.size() > kMaxUndoDepth) {
        redo_stack_.erase(redo_stack_.begin());
    }

    const bool points_changed = prev.points.has_value();
    project_.boundary = std::move(prev.boundary);
    project_.holes = std::move(prev.holes);
    project_.breaklines = std::move(prev.breaklines);
    project_.settings = std::move(prev.settings);
    project_.project_name = std::move(prev.project_name);
    compare_invert_ = prev.compare_invert;
    current_revision_ = prev.revision;
    sync_project_name_buffer();
    canvas_.layers.contours = project_.settings.contours_enabled;
    canvas_.layers.grid = project_.settings.grid_enabled;
    if (points_changed) {
        project_.points = std::move(*prev.points);
        if (prev.import_format_errors.has_value()) {
            import_format_errors_ = std::move(*prev.import_format_errors);
        }
        if (prev.import_missing_values.has_value()) {
            import_missing_values_ = std::move(*prev.import_missing_values);
        }
        if (prev.loaded_points_source.has_value()) {
            loaded_points_source_ = std::move(*prev.loaded_points_source);
        }
        update_point_stats();
    }
    if (prev.compare_points.has_value()) {
        project_.compare_points = std::move(*prev.compare_points);
    }
    if (prev.compare_source.has_value()) {
        project_.compare_source = std::move(*prev.compare_source);
    }
    import_state_ = project_.points.empty() ? ImportState::Idle : ImportState::Loaded;
    last_import_error_.clear();

    // 撤销后统一清理所有派生专题分析，避免保留编辑前的过时算量/调配/优化结果
    reset_derived_results(points_changed);
    status_text_ = "已撤销上一步编辑 (Ctrl+Z)";
    log_cmd("命令: _UNDO -> " + status_text_);
    if (had_result && finite_point_count_ >= 3) {
        if (!run_calculation()) result_.reset();
    }
    return true;
}

bool CassApp::redo() {
    if (redo_stack_.empty()) {
        status_text_ = "没有可重做的操作";
        return false;
    }
    ++async_generation_;
    retire_active_async_worker();

    EditSnapshot next = std::move(redo_stack_.back());
    redo_stack_.pop_back();
    const bool had_result = result_.has_value();

    EditSnapshot cur;
    cur.boundary = project_.boundary;
    cur.holes = project_.holes;
    cur.breaklines = project_.breaklines;
    cur.settings = project_.settings;
    cur.project_name = project_.project_name;
    cur.compare_invert = compare_invert_;
    cur.revision = current_revision_;
    if (next.points.has_value()) {
        cur.points = project_.points;
        cur.import_format_errors = import_format_errors_;
        cur.import_missing_values = import_missing_values_;
        cur.loaded_points_source = loaded_points_source_;
    }
    if (next.compare_points.has_value()) {
        cur.compare_points = project_.compare_points;
        cur.compare_source = project_.compare_source;
    }
    undo_stack_.push_back(std::move(cur));
    while (undo_stack_.size() > kMaxUndoDepth) {
        undo_stack_.erase(undo_stack_.begin());
    }

    const bool points_changed = next.points.has_value();
    project_.boundary = std::move(next.boundary);
    project_.holes = std::move(next.holes);
    project_.breaklines = std::move(next.breaklines);
    project_.settings = std::move(next.settings);
    project_.project_name = std::move(next.project_name);
    compare_invert_ = next.compare_invert;
    current_revision_ = next.revision;
    sync_project_name_buffer();
    canvas_.layers.contours = project_.settings.contours_enabled;
    canvas_.layers.grid = project_.settings.grid_enabled;
    if (points_changed) {
        project_.points = std::move(*next.points);
        if (next.import_format_errors.has_value()) {
            import_format_errors_ = std::move(*next.import_format_errors);
        }
        if (next.import_missing_values.has_value()) {
            import_missing_values_ = std::move(*next.import_missing_values);
        }
        if (next.loaded_points_source.has_value()) {
            loaded_points_source_ = std::move(*next.loaded_points_source);
        }
        update_point_stats();
    }
    if (next.compare_points.has_value()) {
        project_.compare_points = std::move(*next.compare_points);
    }
    if (next.compare_source.has_value()) {
        project_.compare_source = std::move(*next.compare_source);
    }
    import_state_ = project_.points.empty() ? ImportState::Idle : ImportState::Loaded;
    last_import_error_.clear();

    reset_derived_results(points_changed);
    status_text_ = "已重做编辑 (Ctrl+Y)";
    log_cmd("命令: _REDO -> " + status_text_);
    if (had_result && finite_point_count_ >= 3) {
        if (!run_calculation()) result_.reset();
    }
    return true;
}

void CassApp::generate_rect_boundary(double margin) {
    update_point_stats();
    if (finite_point_count_ < 3) {
        status_text_ = "有效测点不足 3 个，无法生成外接矩形边界";
        log_cmd("提示: " + status_text_);
        return;
    }
    if (!std::isfinite(margin)) margin = 0.0;
    const double x0 = min_x_ - margin;
    const double x1 = max_x_ + margin;
    const double y0 = min_y_ - margin;
    const double y1 = max_y_ + margin;
    if (!std::isfinite(x0) || !std::isfinite(x1) || !std::isfinite(y0) || !std::isfinite(y1) ||
        (x1 - x0) <= 1e-6 || (y1 - y0) <= 1e-6) {
        status_text_ = "测点呈退化共线/重合分布或边距导致矩形退化，无法生成外接矩形边界";
        log_cmd("警告: " + status_text_);
        return;
    }
    std::vector<XY> rect = {
        {x0, y0},
        {x1, y0},
        {x1, y1},
        {x0, y1},
    };
    double area = 0.0;
    if (!ring_is_valid_polygon(rect, &area)) {
        status_text_ = "外接矩形边界面积为零，已拒绝生成退化边界";
        log_cmd("警告: " + status_text_);
        return;
    }
    push_undo_snapshot();
    project_.boundary = std::move(rect);
    mark_dirty(true);
    std::ostringstream oss;
    oss << "已生成外接矩形计算边界（面积 " << format_num(area, 2) << " m²）";
    status_text_ = oss.str();
    log_cmd("命令: _AUTOB -> " + oss.str());
}

void CassApp::generate_auto_outline() {
    update_point_stats();
    if (finite_point_count_ < 3) {
        status_text_ = "有效测点不足 3 个，无法提取自动轮廓边界";
        log_cmd("提示: " + status_text_);
        return;
    }
    try {
        std::vector<XY> pts;
        pts.reserve(finite_point_count_);
        for (const auto& p : project_.points) {
            if (std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(p.z)) {
                pts.push_back({p.x, p.y});
            }
        }
        auto [ring, used_edge] = outline_from_points(pts, -1.0);
        double area = 0.0;
        if (!ring_is_valid_polygon(ring, &area)) {
            status_text_ = "自动轮廓提取失败：有效边界顶点不足 3 个或面积退化为零";
            log_cmd("警告: " + status_text_);
            return;
        }
        push_undo_snapshot();
        project_.boundary = std::move(ring);
        mark_dirty(true);
        std::ostringstream oss;
        oss << "已自动提取凹轮廓边界：" << project_.boundary.size()
            << " 顶点（阈值边长 " << format_num(used_edge, 2)
            << " m，面积 " << format_num(area, 2) << " m²）";
        status_text_ = oss.str();
        log_cmd("命令: _OUTLINE -> " + oss.str());
    } catch (const std::exception& e) {
        status_text_ = std::string("自动轮廓提取失败: ") + e.what();
        log_cmd("错误: " + status_text_);
    }
}

void CassApp::clear_boundary() {
    if (project_.boundary.empty()) {
        status_text_ = "当前无计算边界可清除";
        return;
    }
    push_undo_snapshot();
    project_.boundary.clear();
    mark_dirty(true);
    status_text_ = "已清除计算边界（将按全部测点凸包统计）";
    log_cmd("命令: _CLRBND -> 已清除计算边界");
}

void CassApp::enable_grid_check(bool enabled, double spacing) {
    bool changed = (project_.settings.grid_enabled != enabled);
    project_.settings.grid_enabled = enabled;
    if (std::isfinite(spacing) && spacing > 0.0 &&
        std::abs(project_.settings.grid_spacing - spacing) > 1e-12) {
        project_.settings.grid_spacing = spacing;
        changed = true;
    }
    canvas_.layers.grid = enabled;
    if (changed) mark_dirty(true);
}

void CassApp::enable_contours(bool enabled, double interval) {
    const double safe_interval = (std::isfinite(interval) && interval >= 0.0) ? interval : 0.0;
    const bool changed = (project_.settings.contours_enabled != enabled) ||
                         (std::abs(project_.settings.contour_interval - safe_interval) > 1e-12);
    project_.settings.contours_enabled = enabled;
    project_.settings.contour_interval = safe_interval;
    canvas_.layers.contours = enabled;
    if (changed) mark_dirty(true);
}

void CassApp::set_design_elevation(double elev) {
    if (!std::isfinite(elev)) return;
    const bool changed = (project_.settings.design_mode != DesignMode::Flat) ||
                         (std::abs(project_.settings.design_elevation - elev) > 1e-12);
    if (!changed) return;
    push_undo_snapshot();
    project_.settings.design_mode = DesignMode::Flat;
    project_.settings.design_elevation = elev;
    mark_dirty(true);
}

void CassApp::configure_calculator(TINEarthworkCalculator& calc) const {
    configure_calculator_with_settings(calc, project_, project_.settings);
}

bool CassApp::run_calculation() {
    if (finite_point_count_ < 3) {
        status_text_ = "有效测点少于 3 个，无法构建 TIN 三角网";
        log_cmd("警告: " + status_text_);
        return false;
    }
    if (project_.settings.design_mode == DesignMode::Compare &&
        count_finite_points(project_.compare_points) < 3) {
        status_text_ = "两期对比模式下需先导入至少 3 个有效对比期测点";
        log_cmd("警告: " + status_text_);
        return false;
    }
    std::string bnd_err;
    if (has_degenerate_boundary(&bnd_err)) {
        status_text_ = bnd_err + "，请修正或清除边界后再计算";
        log_cmd("警告: " + status_text_);
        return false;
    }

    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);

        CalculationResult res = calc.run_full_calculation();
        if (project_.settings.contours_enabled) {
            res.contours = extract_elevation_contours(res, project_.settings.contour_interval, 5);
        }
        if (project_.settings.grid_enabled) {
            double sp = project_.settings.grid_spacing;
            if (!std::isfinite(sp) || sp <= 0.0) {
                sp = suggest_grid_spacing(std::max(max_x_ - min_x_, 10.0), std::max(max_y_ - min_y_, 10.0));
                project_.settings.grid_spacing = sp;
            }
            res.grid_check = run_grid_check(calc, res, sp);
        }
        std::optional<ProfileResult> prof;
        if (profile_line_) {
            prof = sample_profile(calc, profile_line_->first, profile_line_->second, 240);
        }

        commit_calculation_result(std::move(res), std::move(prof));
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("算量执行失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::solve_balance_h0() {
    if (finite_point_count_ < 3) {
        status_text_ = "有效测点少于 3 个，无法求解挖填平衡标高";
        log_cmd("警告: " + status_text_);
        return false;
    }
    std::string bnd_err;
    if (has_degenerate_boundary(&bnd_err)) {
        status_text_ = bnd_err + "，无法求解挖填平衡标高";
        log_cmd("警告: " + status_text_);
        return false;
    }
    try {
        CalculationSettings flat_settings = project_.settings;
        flat_settings.design_mode = DesignMode::Flat;
        flat_settings.use_partition = false;
        TINEarthworkCalculator calc(flat_settings.design_elevation);
        configure_calculator_with_settings(calc, project_, flat_settings);
        calc.build_tin();
        BalanceResult bal = solve_balance_elevation(calc, flat_settings.soil_factors);
        if (!std::isfinite(bal.elevation)) {
            throw std::runtime_error("求得的平衡标高无效");
        }
        push_undo_snapshot();
        last_balance_ = bal;
        project_.settings.design_mode = DesignMode::Flat;
        project_.settings.use_partition = false;
        project_.settings.design_elevation = bal.elevation;
        mark_dirty(true);

        std::ostringstream oss;
        oss << "零平衡高程 H0 = " << format_num(bal.elevation, 4)
            << " m（平衡挖方 " << format_num(bal.cut_volume, 2)
            << " m3，填方 " << format_num(bal.fill_volume, 2)
            << " m3，实测高程均值 " << format_num(bal.natural_mean, 3) << " m）";
        log_cmd("命令: _BALANCE -> " + oss.str());
        return run_calculation();
    } catch (const std::exception& e) {
        status_text_ = std::string("求解平衡标高失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::solve_best_fit_plane_action() {
    if (finite_point_count_ < 3) {
        status_text_ = "有效测点少于 3 个，无法求解最小二乘最优斜面";
        log_cmd("警告: " + status_text_);
        return false;
    }
    std::string bnd_err;
    if (has_degenerate_boundary(&bnd_err)) {
        status_text_ = bnd_err + "，无法求解最小二乘最优斜面";
        log_cmd("警告: " + status_text_);
        return false;
    }
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        auto res = solve_best_fit_plane(calc, project_.settings.soil_factors);
        push_undo_snapshot();
        project_.settings.design_mode = DesignMode::Plane;
        project_.settings.design_plane = res.plane;
        mark_dirty(true);
        std::ostringstream oss;
        oss << "最优斜面求解完成：基准(" << format_num(res.plane.x0, 2) << "," << format_num(res.plane.y0, 2)
            << ") H0=" << format_num(res.plane.h0, 4) << "m，坡度 X=" << format_num(res.plane.slope_x, 3)
            << "% Y=" << format_num(res.plane.slope_y, 3) << "%";
        log_cmd("命令: _FITPLANE -> " + oss.str());
        return run_calculation();
    } catch (const std::exception& e) {
        status_text_ = std::string("求解最优斜面失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::solve_balance_plane_action() {
    if (finite_point_count_ < 3) {
        status_text_ = "有效测点少于 3 个，无法求解保坡平衡斜面";
        log_cmd("警告: " + status_text_);
        return false;
    }
    std::string bnd_err;
    if (has_degenerate_boundary(&bnd_err)) {
        status_text_ = bnd_err + "，无法求解保坡平衡斜面";
        log_cmd("警告: " + status_text_);
        return false;
    }
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        const auto& pl = project_.settings.design_plane;
        auto res = solve_balance_plane(calc, pl.x0, pl.y0, pl.slope_x, pl.slope_y, project_.settings.soil_factors);
        push_undo_snapshot();
        project_.settings.design_mode = DesignMode::Plane;
        project_.settings.design_plane = res.plane;
        mark_dirty(true);
        std::ostringstream oss;
        oss << "保坡平衡斜面 H0=" << format_num(res.plane.h0, 4)
            << "m（X=" << format_num(res.plane.slope_x, 3) << "% Y=" << format_num(res.plane.slope_y, 3) << "%）";
        log_cmd("命令: _BALPLANE -> " + oss.str());
        return run_calculation();
    } catch (const std::exception& e) {
        status_text_ = std::string("保坡平衡斜面求解失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_sections_action(double spacing, double azimuth_deg) {
    if (project_.points.size() < 3) {
        status_text_ = "测点少于 3 个，无法执行平行断面法";
        return false;
    }
    if (!std::isfinite(spacing) || spacing < 0.5) spacing = 20.0;
    if (!std::isfinite(azimuth_deg)) azimuth_deg = 0.0;
    try {
        if (!result_) {
            if (!run_calculation()) return false;
        }
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        SectionOptions sopts;
        sopts.spacing = spacing;
        sopts.azimuth_deg = azimuth_deg;
        sopts.samples_per_section = 180;
        sopts.use_prismoidal = section_prismoidal_;
        SectionMethodResult sec = run_sections_ex(calc, sopts);
        section_spacing_ = spacing;
        section_azimuth_ = azimuth_deg;
        selected_section_idx_ = sec.stations.empty() ? -1 : static_cast<int>(sec.stations.size() / 2);
        if (selected_section_idx_ >= 0) {
            const auto& st = sec.stations[static_cast<size_t>(selected_section_idx_)];
            profile_line_ = Segment{st.start, st.end};
            profile_result_ = st.profile;
        }
        std::ostringstream oss;
        oss << "平行断面法完成（" << (sec.used_prismoidal ? "棱柱体法" : "平均断面法")
            << "，" << sec.stations.size() << " 条断面，间距 "
            << format_num(spacing, 1) << " m）：挖方 " << format_num(sec.total_cut, 2)
            << " m³ | 填方 " << format_num(sec.total_fill, 2) << " m³";
        result_->sections = std::move(sec);
        canvas_.layers.sections = true;
        status_text_ = oss.str();
        log_cmd("命令: _SECTIONS -> " + oss.str());
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("平行断面法执行失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

void CassApp::select_section(int idx) {
    if (!result_ || !result_->sections || result_->sections->stations.empty()) return;
    int n = static_cast<int>(result_->sections->stations.size());
    if (idx < 0 || idx >= n) return;
    selected_section_idx_ = idx;
    const auto& st = result_->sections->stations[static_cast<size_t>(idx)];
    profile_line_ = Segment{st.start, st.end};
    profile_result_ = st.profile;
}

bool CassApp::compute_strata_action() {
    if (!result_) {
        if (!run_calculation()) return false;
    }
    std::vector<double> bounds;
    std::string raw(strata_bounds_buf_);
    for (char& ch : raw) {
        if (ch == ',' || ch == ';' || ch == ' ') ch = ' ';
    }
    std::istringstream iss(raw);
    double v = 0.0;
    while (iss >> v) {
        if (std::isfinite(v)) bounds.push_back(v);
    }
    if (bounds.empty()) {
        bounds = (strata_mode_idx_ == 1) ? std::vector<double>{0.2, 0.4}
                                         : std::vector<double>{avg_nat_z_};
    }
    try {
        StrataMode mode = (strata_mode_idx_ == 0) ? StrataMode::ByElevation : StrataMode::ByDepth;
        strata_result_ = compute_strata_volumes(*result_, mode, bounds);
        std::ostringstream oss;
        oss << "分层土方统计完成（" << strata_result_->layers.size() << " 层，总挖 "
            << format_num(strata_result_->total_cut, 2) << " m³ / 总填 "
            << format_num(strata_result_->total_fill, 2) << " m³）";
        status_text_ = oss.str();
        log_cmd("命令: _STRATA -> " + oss.str());
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("分层土方计算失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::compute_haul_action() {
    if (!result_) {
        if (!run_calculation()) return false;
    }
    haul_cols_ = std::clamp(haul_cols_, 1, 20);
    haul_rows_ = std::clamp(haul_rows_, 1, 20);
    try {
        haul_result_ = !project_.holes.empty()
                           ? compute_haul_plan_routed(*result_, haul_cols_, haul_rows_, cost_params_)
                           : compute_haul_plan(*result_, haul_cols_, haul_rows_, cost_params_);
        canvas_.layers.haul = true;
        std::ostringstream oss;
        oss << "土方调配优化完成（" << haul_result_->zones.size() << " 区，"
            << haul_result_->flows.size() << " 条流向）：场内调配 "
            << format_num(haul_result_->cross_zone_hauled, 1) << " m³，平均运距 "
            << format_num(haul_result_->avg_haul_distance, 1) << " m，估算造价 "
            << format_num(haul_result_->estimated_cost / 10000.0, 2) << " 万元";
        status_text_ = oss.str();
        log_cmd("命令: _HAUL -> " + oss.str());
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("土方调配计算失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::compute_slope_action() {
    if (project_.points.size() < 3) {
        status_text_ = "测点不足，无法进行场地放坡设计";
        return false;
    }
    if (!std::isfinite(slope_cut_ratio_) || slope_cut_ratio_ < 0.05) slope_cut_ratio_ = 1.0;
    if (!std::isfinite(slope_fill_ratio_) || slope_fill_ratio_ < 0.05) slope_fill_ratio_ = 1.5;
    try {
        if (!result_) {
            if (!run_calculation()) return false;
        }
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        slope_result_ = compute_slope_grading(calc, slope_cut_ratio_, slope_fill_ratio_, 4.0);
        canvas_.layers.slope = true;
        std::ostringstream oss;
        oss << "场地周边放坡完成（挖 1:" << format_num(slope_cut_ratio_, 1)
            << " / 填 1:" << format_num(slope_fill_ratio_, 1)
            << "）：边坡挖方 " << format_num(slope_result_->slope_cut_volume, 1)
            << " m³，填方 " << format_num(slope_result_->slope_fill_volume, 1)
            << " m³，最大坡宽 " << format_num(slope_result_->max_slope_width, 2) << " m";
        status_text_ = oss.str();
        log_cmd("命令: _SLOPE -> " + oss.str());
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("场地放坡计算失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

void CassApp::set_3d_view(bool enabled) {
    show_3d_view_ = enabled;
    viewport_3d_.dark_mode = canvas_.dark_mode;
    status_text_ = enabled ? "已切换至 3D 实景地形与设计面透视视口" : "已返回 2D CAD 平面视口";
}

void CassApp::set_3d_color_mode(ColorMode3D mode) {
    viewport_3d_.color_mode = mode;
}

void CassApp::set_tool_mode(CadToolMode mode) {
    canvas_.clear_draft();
    canvas_.tool = mode;
    status_text_ = std::string("已切换到工具: ") + tool_name_cn(mode);
}

bool CassApp::run_grade_optimization_action() {
    if (project_.points.size() < 3) {
        status_text_ = "测点不足，无法执行联合费用优化";
        return false;
    }
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        grade_opt_result_ = optimize_grade_cost(calc, cost_params_, opt_constraints_);
        const auto& opt = grade_opt_result_->optimized;
        std::ostringstream oss;
        oss << "AI 联合费用优化完成（评估 " << grade_opt_result_->evaluations << " 次，"
            << format_num(grade_opt_result_->elapsed_ms, 1) << " ms）：最优总成本 ¥"
            << format_num(opt.total_cost, 0) << "（较平场平衡省 "
            << format_num(grade_opt_result_->savings_pct_vs_flat, 1) << "%）";
        status_text_ = oss.str();
        log_cmd("命令: _AIOPT -> " + oss.str());
        diagnosis_summary_ = generate_site_diagnosis(
            project_, result_ ? &(*result_) : nullptr,
            health_report_ ? &(*health_report_) : nullptr,
            &(*grade_opt_result_),
            uncertainty_report_ ? &(*uncertainty_report_) : nullptr);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("联合费用优化失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::apply_optimized_plane_action() {
    if (!grade_opt_result_) return false;
    push_undo_snapshot();
    project_.settings.design_mode = DesignMode::Plane;
    project_.settings.use_partition = false;
    project_.settings.design_plane = grade_opt_result_->optimized.plane;
    mark_dirty(true);
    bool ok = run_calculation();
    if (ok) compute_haul_action();
    status_text_ = "已将 AI 费用最优斜面写入工程参数并更新方量与调配";
    log_cmd("命令: _APPLY_OPT -> " + status_text_);
    return ok;
}

bool CassApp::run_anomaly_diagnosis_action() {
    if (project_.points.empty()) {
        status_text_ = "请先导入测点数据";
        return false;
    }
    try {
        health_report_ = detect_survey_anomalies(project_.points);
        canvas_.layers.anomalies = true;
        status_text_ = health_report_->summary;
        log_cmd("命令: _DIAG -> " + health_report_->summary);
        diagnosis_summary_ = generate_site_diagnosis(
            project_, result_ ? &(*result_) : nullptr,
            &(*health_report_),
            grade_opt_result_ ? &(*grade_opt_result_) : nullptr,
            uncertainty_report_ ? &(*uncertainty_report_) : nullptr);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("测点异常诊断失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::clean_anomalies_action() {
    if (!health_report_) {
        if (!run_anomaly_diagnosis_action()) return false;
    }
    if (!health_report_ || health_report_->anomalies.empty()) {
        status_text_ = "未检出需要修复的异常点";
        return true;
    }
    try {
        auto cleaned = clean_survey_anomalies(project_.points, *health_report_, true);
        if (cleaned.points.size() < 3 || count_finite_points(cleaned.points) < 3) {
            status_text_ = "异常修复后剩余有效测点不足 3 个，已取消修改以保全原数据";
            log_cmd("警告: " + status_text_);
            return false;
        }
        push_undo_snapshot(true);
        project_.points = std::move(cleaned.points);
        mark_dirty(true);
        const bool had_res = result_.has_value();
        reset_derived_results(true);
        update_point_stats();
        if (had_res) {
            if (!run_calculation()) result_.reset();
        }
        health_report_ = detect_survey_anomalies(project_.points);
        std::ostringstream oss;
        oss << "已局部插值修复 " << cleaned.repaired_count << " 个高程粗差、剔除 "
            << cleaned.removed_count << " 个飞点/冲突点（健康分 -> " << health_report_->health_score << "/100）";
        status_text_ = oss.str();
        log_cmd("命令: _CLEAN -> " + status_text_);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("异常点修复失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_uncertainty_action() {
    if (project_.points.size() < 4) {
        status_text_ = "至少需要 4 个测点才能评定不确定度";
        return false;
    }
    if (!std::isfinite(measure_sigma_) || measure_sigma_ < 0.0) measure_sigma_ = 0.03;
    if (!std::isfinite(corr_length_m_) || corr_length_m_ < 0.0) corr_length_m_ = 0.0;
    recommend_count_ = std::clamp(recommend_count_, 1, 50);
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        uncertainty_report_ = analyze_uncertainty_and_recommend(calc, measure_sigma_, recommend_count_, 8);
        JacobianUncertaintyOptions jopts;
        jopts.measure_sigma_m = std::max(0.0, measure_sigma_);
        jopts.corr_length_m = std::max(0.0, corr_length_m_);
        jopts.auto_detect_idw_boundary = true;
        jopts.top_k_sensitive = 8;
        jacobian_report_ = analyze_jacobian_uncertainty(calc, jopts);
        // 同步按界面当前空间相关长度 L 与薄层零线整流判别更新后的雅可比指标至导出报告对象
        uncertainty_report_->jacobian_net_sigma_m3 = jacobian_report_->net_sigma_m3;
        uncertainty_report_->jacobian_net_ci95_m3 = jacobian_report_->net_ci95_m3;
        uncertainty_report_->jacobian_cut_ci95_m3 = jacobian_report_->cut_ci95_m3;
        uncertainty_report_->jacobian_fill_ci95_m3 = jacobian_report_->fill_ci95_m3;
        uncertainty_report_->jacobian_alpha_norm_m2 = jacobian_report_->coupled_net_norm_m2;
        uncertainty_report_->jacobian_idw_amplification = jacobian_report_->idw_amplification;
        uncertainty_report_->jacobian_idw_boundary_points = jacobian_report_->idw_boundary_points;
        uncertainty_report_->jacobian_corr_length_m = jacobian_report_->corr_length_m;
        uncertainty_report_->top_sensitive_points = jacobian_report_->top_sensitive;
        auto sync_thin_layer = []<typename D, typename S>(D& dst, const S& src) {
            if constexpr (requires(D& d, const S& s) {
                d.analytical_false_fill_m3 = s.analytical_false_fill_m3;
                d.analytical_expected_fill_m3 = s.analytical_expected_fill_m3;
                d.thin_layer_mean_depth_m = s.thin_layer_mean_depth_m;
                d.thin_layer_local_sigma_ratio = s.thin_layer_local_sigma_ratio;
                d.thin_layer_eta = s.thin_layer_eta;
                d.thin_layer_safe = s.thin_layer_safe;
            }) {
                dst.analytical_false_fill_m3 = src.analytical_false_fill_m3;
                dst.analytical_expected_fill_m3 = src.analytical_expected_fill_m3;
                dst.thin_layer_mean_depth_m = src.thin_layer_mean_depth_m;
                dst.thin_layer_local_sigma_ratio = src.thin_layer_local_sigma_ratio;
                dst.thin_layer_eta = src.thin_layer_eta;
                dst.thin_layer_safe = src.thin_layer_safe;
            } else {
                (void)dst;
                (void)src;
            }
        };
        sync_thin_layer(*uncertainty_report_, *jacobian_report_);
        canvas_.layers.survey_recs = true;
        status_text_ = uncertainty_report_->summary;
        log_cmd("命令: _UNCERT -> " + uncertainty_report_->summary);
        log_cmd("解析雅可比: " + jacobian_report_->summary);
        diagnosis_summary_ = generate_site_diagnosis(
            project_, result_ ? &(*result_) : nullptr,
            health_report_ ? &(*health_report_) : nullptr,
            grade_opt_result_ ? &(*grade_opt_result_) : nullptr,
            &(*uncertainty_report_));
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("不确定度评定失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_significance_action() {
    if (project_.points.size() < 4) {
        status_text_ = "至少需要 4 个测点才能分析变化显著性";
        return false;
    }
    if (!std::isfinite(measure_sigma_) || measure_sigma_ < 0.0) measure_sigma_ = 0.03;
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        significance_report_ = analyze_change_significance(calc, measure_sigma_);
        status_text_ = significance_report_->summary;
        log_cmd("命令: _SIGNIF -> " + significance_report_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("显著性分析失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_thinning_action(double tol_m) {
    if (project_.points.size() < 5) {
        status_text_ = "测点太少，无需抽稀";
        return false;
    }
    try {
        thin_tol_m_ = std::isfinite(tol_m) ? std::max(0.01, tol_m) : 0.15;
        thinning_result_ = thin_points_preserve_accuracy(project_.points, thin_tol_m_);
        status_text_ = thinning_result_->summary;
        log_cmd("命令: _THIN -> " + thinning_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("保精度抽稀失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_drainage_action(double min_slope_pct) {
    if (!result_) {
        if (!run_calculation()) return false;
    }
    try {
        drain_min_slope_ = std::isfinite(min_slope_pct) ? std::max(0.05, min_slope_pct) : 0.3;
        bool use_design = (project_.settings.design_mode == DesignMode::Plane);
        drainage_report_ = analyze_drainage_and_ponding(*result_, drain_min_slope_, use_design);
        status_text_ = drainage_report_->summary;
        log_cmd("命令: _DRAIN -> " + drainage_report_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("排水积水分析失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_sensitivity_action() {
    if (project_.points.size() < 3) {
        status_text_ = "测点不足，无法计算标高敏感性曲线";
        return false;
    }
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        sensitivity_result_ = run_elevation_sensitivity_curve(calc, cost_params_, 17, 0.0);
        status_text_ = sensitivity_result_->summary;
        log_cmd("命令: _SENSITIVITY -> " + sensitivity_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("敏感性曲线计算失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_pareto_action() {
    if (project_.points.size() < 3) {
        status_text_ = "测点不足，无法计算 Pareto 多目标前沿";
        return false;
    }
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        pareto_result_ = compute_grade_pareto_frontier(calc, cost_params_, opt_constraints_);
        status_text_ = pareto_result_->summary;
        log_cmd("命令: _PARETO -> " + pareto_result_->summary);
        return !pareto_result_->plans.empty();
    } catch (const std::exception& e) {
        status_text_ = std::string("Pareto 多目标优化失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::apply_pareto_plan_action(size_t idx) {
    if (!pareto_result_ || idx >= pareto_result_->plans.size()) return false;
    push_undo_snapshot();
    const auto& chosen = pareto_result_->plans[idx];
    project_.settings.design_mode = DesignMode::Plane;
    project_.settings.use_partition = false;
    project_.settings.design_plane = chosen.summary.plane;
    mark_dirty(true);
    bool ok = run_calculation();
    if (ok) compute_haul_action();
    status_text_ = "已应用 Pareto 方案「" + chosen.tag + "」";
    log_cmd("命令: _APPLY_PARETO -> " + status_text_);
    return ok;
}

bool CassApp::run_multi_bench_action(int max_benches) {
    if (project_.points.size() < 4) {
        status_text_ = "测点不足，无法执行主坡向多级台阶优化";
        return false;
    }
    try {
        if (max_benches >= 2 && max_benches <= 4) {
            multi_bench_max_k_ = max_benches;
        }
        multi_bench_max_k_ = std::clamp(multi_bench_max_k_, 2, 4);
        if (!std::isfinite(wall_cost_per_m2_) || wall_cost_per_m2_ < 0.0) {
            wall_cost_per_m2_ = 220.0;
        }
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        multi_bench_result_ = optimize_multi_bench_terraces(calc, cost_params_, multi_bench_max_k_, wall_cost_per_m2_);
        canvas_.layers.stepped = true;
        status_text_ = multi_bench_result_->summary;
        log_cmd("命令: _MULTIBENCH -> " + multi_bench_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("多级台阶 DP 优化失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::apply_multi_bench_action() {
    if (!multi_bench_result_ || multi_bench_result_->benches.empty()) {
        if (!run_multi_bench_action()) return false;
    }
    if (!multi_bench_result_ || multi_bench_result_->benches.empty()) {
        status_text_ = "未生成有效多级台阶方案";
        return false;
    }
    const auto& mb = *multi_bench_result_;
    push_undo_snapshot();
    project_.settings.design_mode = DesignMode::Flat;
    project_.settings.use_partition = true;
    project_.settings.design_elevation = mb.benches.front().elevation;
    project_.settings.partition.clear();
    for (const auto& pt : project_.points) {
        double s = (pt.x - mb.origin_x) * mb.dir_x + (pt.y - mb.origin_y) * mb.dir_y;
        size_t zone_idx = 0;
        while (zone_idx < mb.dividers.size() && s > mb.dividers[zone_idx].s_coord) {
            ++zone_idx;
        }
        zone_idx = std::min(zone_idx, mb.benches.size() - 1);
        project_.settings.partition[pt.id] = mb.benches[zone_idx].elevation;
    }
    mark_dirty(true);
    bool ok = run_calculation();
    if (ok) compute_haul_action();
    status_text_ = "已将 " + std::to_string(mb.bench_count) + " 级台阶标高写入分区设计面并完成算量";
    log_cmd("命令: _APPLY_BENCH -> " + status_text_);
    return ok;
}

bool CassApp::run_stepped_platform_action(double wall_cost_per_m2) {
    if (project_.points.size() < 4) {
        status_text_ = "测点不足，无法执行双级台阶平场优化";
        return false;
    }
    try {
        if (std::isfinite(wall_cost_per_m2) && wall_cost_per_m2 >= 0.0) {
            wall_cost_per_m2_ = wall_cost_per_m2;
        }
        if (!std::isfinite(wall_cost_per_m2_) || wall_cost_per_m2_ < 0.0) {
            wall_cost_per_m2_ = 220.0;
        }
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        stepped_result_ = optimize_stepped_platform(calc, cost_params_, wall_cost_per_m2_);
        status_text_ = stepped_result_->summary;
        log_cmd("命令: _BENCH -> " + stepped_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("双级台阶优化失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_fleet_estimate_action(double target_days) {
    if (!result_) {
        if (!run_calculation()) return false;
    }
    if (!haul_result_) {
        compute_haul_action();
    }
    if (std::isfinite(target_days) && target_days > 0.5) {
        fleet_params_.target_days = target_days;
    }
    if (!std::isfinite(fleet_params_.target_days) || fleet_params_.target_days <= 0.5) {
        fleet_params_.target_days = 15.0;
    }
    if (!std::isfinite(fleet_params_.truck_speed_kmh) || fleet_params_.truck_speed_kmh <= 1.0) {
        fleet_params_.truck_speed_kmh = 25.0;
    }
    try {
        fleet_result_ = estimate_earthwork_fleet(
            *result_, haul_result_ ? &(*haul_result_) : nullptr, fleet_params_);
        status_text_ = fleet_result_->summary;
        log_cmd("命令: _FLEET -> " + fleet_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("机械排班工期估算失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_corridor_action() {
    if (project_.points.size() < 3) {
        status_text_ = "测点不足，无法进行线性廊道算量";
        return false;
    }
    if (!std::isfinite(corridor_params_.road_width) || corridor_params_.road_width < 1.0) {
        corridor_params_.road_width = 8.0;
    }
    if (!std::isfinite(corridor_params_.max_grade_pct) || corridor_params_.max_grade_pct < 0.1) {
        corridor_params_.max_grade_pct = 6.0;
    }
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        std::vector<XY> alignment;
        if (profile_line_.has_value()) {
            alignment = {profile_line_->first, profile_line_->second};
        } else {
            double dx = std::max(max_x_ - min_x_, 10.0);
            double cy = 0.5 * (min_y_ + max_y_);
            alignment = {
                XY{min_x_ + 0.08 * dx, cy},
                XY{max_x_ - 0.08 * dx, cy},
            };
        }
        corridor_result_ = compute_corridor_earthwork(calc, alignment, corridor_params_);
        status_text_ = corridor_result_->summary;
        log_cmd("命令: _CORRIDOR -> " + corridor_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("线性廊道算量失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_pit_action() {
    if (project_.points.size() < 3) {
        status_text_ = "测点不足，无法进行多级基坑算量";
        return false;
    }
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        std::vector<XY> ring;
        if (!project_.holes.empty() && project_.holes[0].size() >= 3) {
            ring = project_.holes[0];
        } else {
            double span_x = std::max(max_x_ - min_x_, 20.0);
            double span_y = std::max(max_y_ - min_y_, 20.0);
            double cx = 0.5 * (min_x_ + max_x_);
            double cy = 0.5 * (min_y_ + max_y_);
            double hx = 0.15 * span_x;
            double hy = 0.15 * span_y;
            ring = {
                XY{cx - hx, cy - hy},
                XY{cx + hx, cy - hy},
                XY{cx + hx, cy + hy},
                XY{cx - hx, cy + hy},
            };
        }
        if (!std::isfinite(pit_params_.slope_ratio) || pit_params_.slope_ratio < 0.0) {
            pit_params_.slope_ratio = 0.5;
        }
        if (!std::isfinite(pit_params_.bench_height_m) || pit_params_.bench_height_m < 0.5) {
            pit_params_.bench_height_m = 4.0;
        }
        if (!std::isfinite(pit_params_.bottom_elevation) ||
            pit_params_.bottom_elevation == 0.0 ||
            pit_params_.bottom_elevation < min_nat_z_ - 50.0 ||
            pit_params_.bottom_elevation > max_nat_z_) {
            pit_params_.bottom_elevation = avg_nat_z_ - 4.0;
        }
        pit_result_ = compute_excavation_pit(calc, ring, pit_params_);
        status_text_ = pit_result_->summary;
        log_cmd("命令: _PIT -> " + pit_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("基坑算量失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_runoff_action() {
    if (!result_) {
        if (!run_calculation()) return false;
    }
    try {
        runoff_result_ = compute_surface_runoff(*result_);
        canvas_.layers.runoff = true;
        status_text_ = runoff_result_->summary;
        log_cmd("命令: _RUNOFF -> " + runoff_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("地表汇水分析失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_wall_compare_action() {
    if (!std::isfinite(wall_params_.length_m) || wall_params_.length_m <= 0.1) wall_params_.length_m = 50.0;
    if (!std::isfinite(wall_params_.height_m) || wall_params_.height_m <= 0.1) wall_params_.height_m = 4.0;
    if (!std::isfinite(wall_params_.slope_ratio) || wall_params_.slope_ratio <= 0.05) wall_params_.slope_ratio = 1.25;
    if (!std::isfinite(wall_params_.land_cost_per_m2) || wall_params_.land_cost_per_m2 < 0.0) wall_params_.land_cost_per_m2 = 0.0;
    try {
        wall_result_ = compute_retaining_wall_comparison(wall_params_);
        status_text_ = wall_result_->summary;
        log_cmd("命令: _WALL -> " + wall_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("挡土墙比选失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_geo_strata_action() {
    if (!result_) {
        if (!run_calculation()) return false;
    }
    try {
        geo_strata_result_ = compute_geological_strata_volumes(*result_, geo_strata_defs_);
        status_text_ = geo_strata_result_->summary;
        log_cmd("命令: _GEOSTRATA -> " + geo_strata_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("岩土分层算量失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_bishop_stability_action() {
    if (!std::isfinite(bishop_params_.height_m) || bishop_params_.height_m < 0.5) bishop_params_.height_m = 8.0;
    if (!std::isfinite(bishop_params_.slope_ratio) || bishop_params_.slope_ratio < 0.2) bishop_params_.slope_ratio = 1.25;
    if (!std::isfinite(bishop_params_.cohesion_kpa) || bishop_params_.cohesion_kpa < 0.0) bishop_params_.cohesion_kpa = 0.0;
    bishop_params_.friction_deg = std::isfinite(bishop_params_.friction_deg)
                                      ? std::clamp(bishop_params_.friction_deg, 0.0, 60.0)
                                      : 24.0;
    bishop_params_.pore_pressure_ru = std::isfinite(bishop_params_.pore_pressure_ru)
                                          ? std::clamp(bishop_params_.pore_pressure_ru, 0.0, 0.8)
                                          : 0.0;
    try {
        bishop_result_ = compute_slope_stability_bishop(bishop_params_);
        status_text_ = bishop_result_->summary;
        log_cmd("命令: _BISHOP -> " + bishop_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("边坡稳定分析失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_stormwater_action() {
    if (!result_ && !run_calculation()) return false;
    if (!std::isfinite(stormwater_params_.rainfall_intensity_mm_hr) ||
        stormwater_params_.rainfall_intensity_mm_hr <= 0.0) {
        stormwater_params_.rainfall_intensity_mm_hr = 85.0;
    }
    stormwater_params_.runoff_coeff = std::isfinite(stormwater_params_.runoff_coeff)
                                          ? std::clamp(stormwater_params_.runoff_coeff, 0.05, 1.0)
                                          : 0.65;
    if (!std::isfinite(stormwater_params_.manning_n) || stormwater_params_.manning_n <= 0.001) {
        stormwater_params_.manning_n = 0.015;
    }
    try {
        stormwater_result_ = compute_watershed_stormwater(*result_, stormwater_params_);
        status_text_ = stormwater_result_->summary;
        log_cmd("命令: _STORMWATER -> " + stormwater_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("流域排洪计算失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_carbon_action() {
    if (!result_ && !run_calculation()) return false;
    if (!std::isfinite(carbon_params_.borrow_dist_km) || carbon_params_.borrow_dist_km < 0.0) {
        carbon_params_.borrow_dist_km = 0.0;
    }
    if (!std::isfinite(carbon_params_.spoil_dist_km) || carbon_params_.spoil_dist_km < 0.0) {
        carbon_params_.spoil_dist_km = 0.0;
    }
    if (!std::isfinite(carbon_params_.carbon_price_per_ton) || carbon_params_.carbon_price_per_ton < 0.0) {
        carbon_params_.carbon_price_per_ton = 0.0;
    }
    try {
        carbon_result_ = compute_carbon_and_borrow_balance(
            *result_, haul_result_ ? &(*haul_result_) : nullptr, carbon_params_);
        status_text_ = carbon_result_->summary;
        log_cmd("命令: _CARBON -> " + carbon_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("碳排放核算失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_storage_curve_action() {
    if (!result_ && !run_calculation()) return false;
    if (!std::isfinite(storage_target_vol_) || storage_target_vol_ < 0.0) storage_target_vol_ = 0.0;
    try {
        storage_result_ = compute_storage_curve(*result_, 21, storage_target_vol_);
        status_text_ = storage_result_->summary;
        log_cmd("命令: _STORAGE -> " + storage_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("库容曲线计算失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_pad_grading_action() {
    if (project_.points.size() < 4) {
        status_text_ = "测点不足，无法计算建筑场坪放坡";
        return false;
    }
    if (!std::isfinite(pad_params_.cut_slope_ratio) || pad_params_.cut_slope_ratio < 0.05) {
        pad_params_.cut_slope_ratio = 1.0;
    }
    if (!std::isfinite(pad_params_.fill_slope_ratio) || pad_params_.fill_slope_ratio < 0.05) {
        pad_params_.fill_slope_ratio = 1.5;
    }
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        update_point_stats();
        double cx = 0.5 * (min_x_ + max_x_), cy = 0.5 * (min_y_ + max_y_);
        double hx = std::max(5.0, 0.22 * (max_x_ - min_x_));
        double hy = std::max(5.0, 0.22 * (max_y_ - min_y_));
        std::vector<XY> pad_ring = {
            XY{cx - hx, cy - hy}, XY{cx + hx, cy - hy},
            XY{cx + hx, cy + hy}, XY{cx - hx, cy + hy}
        };
        if (!std::isfinite(pad_params_.ffe_elevation) ||
            pad_params_.ffe_elevation == 0.0 ||
            pad_params_.auto_balance_ffe) {
            pad_params_.ffe_elevation = avg_nat_z_;
        }
        pad_result_ = compute_building_pad_grading(calc, pad_ring, pad_params_);
        pad_params_.ffe_elevation = pad_result_->ffe_elevation;
        status_text_ = pad_result_->summary;
        log_cmd("命令: _PAD -> " + pad_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("建筑场坪设计失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_stakeout_action() {
    if (!result_ && !run_calculation()) return false;
    if (!std::isfinite(stakeout_grid_spacing_) || stakeout_grid_spacing_ < 1.0) {
        stakeout_grid_spacing_ = 20.0;
    }
    try {
        stakeout_result_ = generate_stakeout_table(*result_, project_.boundary, stakeout_grid_spacing_);
        status_text_ = stakeout_result_->summary;
        log_cmd("命令: _STAKEOUT -> " + stakeout_result_->summary);
        return true;
    } catch (const std::exception& e) {
        status_text_ = std::string("施工放样表生成失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_helmert_demo_action() {
    try {
        update_point_stats();
        double sx = std::max(10.0, max_x_ - min_x_);
        double sy = std::max(10.0, max_y_ - min_y_);
        const double rad = 1.5 * 3.14159265358979323846 / 180.0;
        const double ca = 1.0001 * std::cos(rad), sb = 1.0001 * std::sin(rad);
        std::vector<XY> loc = {
            {min_x_, min_y_}, {min_x_ + sx, min_y_},
            {min_x_ + sx, min_y_ + sy}, {min_x_, min_y_ + sy}
        };
        std::vector<HelmertControlPair> pairs;
        pairs.reserve(loc.size());
        for (size_t i = 0; i < loc.size(); ++i) {
            pairs.push_back(HelmertControlPair{
                "BM" + std::to_string(i + 1), loc[i].x, loc[i].y,
                500000.0 + ca * loc[i].x - sb * loc[i].y,
                3400000.0 + sb * loc[i].x + ca * loc[i].y
            });
        }
        helmert_result_ = fit_helmert_4param(pairs);
        status_text_ = helmert_result_->summary;
        log_cmd("命令: _HELMERT -> " + helmert_result_->summary);
        return helmert_result_->valid;
    } catch (const std::exception& e) {
        status_text_ = std::string("Helmert 四参数配准失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_trench_action() {
    if (project_.points.size() < 4) {
        status_text_ = "测点不足，无法计算市政管沟土方";
        return false;
    }
    if (!std::isfinite(trench_params_.pipe_diameter_m) || trench_params_.pipe_diameter_m < 0.1) {
        trench_params_.pipe_diameter_m = 0.8;
    }
    if (!std::isfinite(trench_params_.side_slope_ratio) || trench_params_.side_slope_ratio < 0.0) {
        trench_params_.side_slope_ratio = 0.5;
    }
    if (!std::isfinite(trench_params_.shoring_depth_threshold_m) ||
        trench_params_.shoring_depth_threshold_m < 0.5) {
        trench_params_.shoring_depth_threshold_m = 2.5;
    }
    if (!std::isfinite(trench_params_.min_cover_m) || trench_params_.min_cover_m < 0.0) {
        trench_params_.min_cover_m = 0.7;
    }
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        update_point_stats();
        std::vector<XY> align;
        if (profile_line_.has_value()) {
            align = {profile_line_->first, profile_line_->second};
        }
        trench_result_ = compute_pipe_trench(calc, align, trench_params_);
        canvas_.layers.trench = true;
        status_text_ = trench_result_->summary;
        log_cmd("命令: _TRENCH -> " + trench_result_->summary);
        return !trench_result_->stations.empty();
    } catch (const std::exception& e) {
        status_text_ = std::string("市政管沟计算失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_progress_audit_action() {
    if (!result_ && !run_calculation()) return false;
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        std::vector<SurveyPoint> stage_pts;
        std::string note;
        if (project_.compare_points.size() >= 3) {
            stage_pts = project_.compare_points;
            note = "实测对比曲面";
        } else {
            stage_pts = project_.points;
            double h_des = project_.settings.design_elevation;
            for (auto& pt : stage_pts) {
                pt.z = pt.z + 0.60 * (h_des - pt.z);
            }
            note = "60% 进度模拟地形";
        }
        progress_result_ = compute_progress_audit(calc, *result_, stage_pts, progress_params_);
        status_text_ = "[" + note + "] " + progress_result_->summary;
        log_cmd("命令: _PROGRESS -> " + status_text_);
        return progress_result_->evaluated_area_m2 > 0.0;
    } catch (const std::exception& e) {
        status_text_ = std::string("进度结算审计失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_stockpile_action() {
    if (project_.points.size() < 4) {
        status_text_ = "测点不足，无法测算料堆体体积";
        return false;
    }
    if (!std::isfinite(stockpile_params_.unit_price_per_ton) || stockpile_params_.unit_price_per_ton < 0.0) {
        stockpile_params_.unit_price_per_ton = 0.0;
    }
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.run_full_calculation();
        std::vector<XY> toe = project_.boundary.size() >= 3 ? project_.boundary : std::vector<XY>{};
        stockpile_result_ = compute_stockpile_volume(calc, toe, stockpile_params_);
        canvas_.layers.stockpile = true;
        status_text_ = stockpile_result_->summary;
        log_cmd("命令: _STOCKPILE -> " + stockpile_result_->summary);
        return stockpile_result_->footprint_area_m2 > 0.0;
    } catch (const std::exception& e) {
        status_text_ = std::string("料堆测算失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_viewshed_action() {
    if (!result_ && !run_calculation()) return false;
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        update_point_stats();
        XY obs{0.5 * (min_x_ + max_x_), 0.5 * (min_y_ + max_y_)};
        viewshed_result_ = compute_viewshed_analysis(calc, obs, viewshed_params_);
        canvas_.layers.viewshed = true;
        status_text_ = viewshed_result_->summary;
        log_cmd("命令: _VIEWSHED -> " + viewshed_result_->summary);
        return !viewshed_result_->rays.empty();
    } catch (const std::exception& e) {
        status_text_ = std::string("视域通视分析失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_solar_action() {
    if (!result_ && !run_calculation()) return false;
    try {
        solar_result_ = compute_solar_suitability(*result_, solar_params_);
        status_text_ = solar_result_->summary;
        log_cmd("命令: _SOLAR -> " + solar_result_->summary);
        return solar_result_->total_area_m2 > 0.0;
    } catch (const std::exception& e) {
        status_text_ = std::string("光伏坡向适建性评估失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_flood_sim_action() {
    if (!result_ && !run_calculation()) return false;
    try {
        flood_result_ = compute_flood_simulation(*result_, flood_water_level_);
        flood_water_level_ = flood_result_->water_level_m;
        viewport_3d_.flood_water_level = static_cast<float>(flood_result_->water_level_m);
        viewport_3d_.flood_enabled = true;
        canvas_.layers.flood = true;
        status_text_ = flood_result_->summary;
        log_cmd("命令: _FLOOD -> " + flood_result_->summary);
        return flood_result_->total_area_m2 > 0.0;
    } catch (const std::exception& e) {
        status_text_ = std::string("洪水淹没推演失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_phasing_action() {
    if (!result_ && !run_calculation()) return false;
    phasing_params_.num_phases = std::clamp(phasing_params_.num_phases, 1, 20);
    if (!std::isfinite(phasing_params_.daily_capacity_m3) || phasing_params_.daily_capacity_m3 < 1.0) {
        phasing_params_.daily_capacity_m3 = 1000.0;
    }
    try {
        phasing_result_ = compute_earthwork_phasing(*result_, phasing_params_);
        status_text_ = phasing_result_->summary;
        log_cmd("命令: _PHASING -> " + phasing_result_->summary);
        return !phasing_result_->phases.empty();
    } catch (const std::exception& e) {
        status_text_ = std::string("分期施工计划编排失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::run_borehole_action() {
    if (!result_ && !run_calculation()) return false;
    try {
        borehole_result_ = compute_borehole_bedrock_volumes(*result_, {}, borehole_pricing_);
        status_text_ = borehole_result_->summary;
        log_cmd("命令: _BOREHOLE -> " + borehole_result_->summary);
        return borehole_result_->borehole_count > 0;
    } catch (const std::exception& e) {
        status_text_ = std::string("钻孔基岩算量失败: ") + e.what();
        log_cmd("错误: " + status_text_);
        return false;
    }
}

bool CassApp::swap_compare_points_action() {
    if (project_.compare_points.empty()) {
        status_text_ = "提示: 当前未加载对比期测点";
        log_cmd(status_text_);
        return false;
    }
    ++async_generation_;
    retire_active_async_worker();
    const bool had_res = result_.has_value();
    push_undo_snapshot(true, true);
    std::swap(project_.points, project_.compare_points);
    compare_invert_ = 1 - compare_invert_;
    mark_dirty(true);
    update_point_stats();
    reset_derived_results(true);
    zoom_extents();
    bool ok = true;
    if (had_res && finite_point_count_ >= 3) {
        ok = run_calculation();
        if (!ok) result_.reset();
    }
    status_text_ = compare_invert_ != 0
                       ? "已互换前期/后期测点顺序 (可Ctrl+Z撤销)"
                       : "已恢复前期/后期测点默认顺序";
    log_cmd("命令: SWAP -> " + status_text_);
    return ok;
}

bool CassApp::apply_coord_transform(double dx, double dy, double dz, bool swap_xy) {
    if (project_.points.empty()) {
        status_text_ = "无测点可变换";
        return false;
    }
    if (!std::isfinite(dx) || !std::isfinite(dy) || !std::isfinite(dz)) {
        status_text_ = "坐标变换参数无效（含非有限数值）";
        log_cmd("警告: " + status_text_);
        return false;
    }
    ++async_generation_;
    retire_active_async_worker();
    push_undo_snapshot(true, !project_.compare_points.empty());
    for (auto& pt : project_.points) {
        if (swap_xy) std::swap(pt.x, pt.y);
        pt.x += dx;
        pt.y += dy;
        pt.z += dz;
        if (pt.has_design_z) pt.design_z += dz;
    }
    for (auto& pt : project_.compare_points) {
        if (swap_xy) std::swap(pt.x, pt.y);
        pt.x += dx;
        pt.y += dy;
        pt.z += dz;
    }
    for (auto& b : project_.boundary) {
        if (swap_xy) std::swap(b.x, b.y);
        b.x += dx;
        b.y += dy;
    }
    for (auto& h : project_.holes) {
        for (auto& p : h) {
            if (swap_xy) std::swap(p.x, p.y);
            p.x += dx;
            p.y += dy;
        }
    }
    for (auto& bl : project_.breaklines) {
        for (auto& p : bl.points) {
            if (swap_xy) std::swap(p.x, p.y);
            p.x += dx;
            p.y += dy;
            p.z += dz;
        }
    }
    project_.settings.design_elevation += dz;
    if (swap_xy) {
        std::swap(project_.settings.design_plane.x0, project_.settings.design_plane.y0);
        std::swap(project_.settings.design_plane.slope_x, project_.settings.design_plane.slope_y);
    }
    project_.settings.design_plane.x0 += dx;
    project_.settings.design_plane.y0 += dy;
    project_.settings.design_plane.h0 += dz;
    mark_dirty(true);
    update_point_stats();
    reset_derived_results(true);
    zoom_extents();
    bool ok = run_calculation();
    status_text_ = swap_xy ? "已执行全工程坐标 X/Y 互换并重算" : "已执行坐标批量平移并重算 (可Ctrl+Z撤销)";
    log_cmd("命令: _TRANSFORM -> " + status_text_);
    return ok;
}

bool CassApp::load_preset_scenario(int scenario_idx) {
    ++async_generation_;
    retire_active_async_worker();
    push_undo_snapshot(true, true);
    project_ = ProjectData{};
    current_project_path_.reset();
    loaded_points_source_.clear();
    import_format_errors_.clear();
    import_missing_values_.clear();
    last_import_error_.clear();
    compare_invert_ = 0;
    reset_derived_results(true);

    auto make_grid = [&](int nx, int ny, double sx, double sy, auto z_fn) {
        int idx = 1;
        for (int iy = 0; iy < ny; ++iy) {
            for (int ix = 0; ix < nx; ++ix) {
                double x = ix * sx;
                double y = iy * sy;
                project_.points.push_back(SurveyPoint{
                    "P" + std::to_string(idx++), x, y, z_fn(x, y), 0.0, 0.0, false});
            }
        }
    };
    auto set_preset_rect_boundary = [&]() {
        update_point_stats();
        project_.boundary = {
            {min_x_, min_y_},
            {max_x_, min_y_},
            {max_x_, max_y_},
            {min_x_, max_y_},
        };
    };

    if (scenario_idx == 1) {
        project_.project_name = "45度陡坡多级台阶示范场";
        make_grid(21, 21, 10.0, 10.0, [](double x, double y) {
            return 20.0 + 0.14 * x + 0.14 * y + 0.6 * std::sin(x * 0.05) * std::cos(y * 0.05);
        });
        project_.settings.design_elevation = 48.0;
        project_.settings.grid_enabled = true;
        project_.settings.grid_spacing = 20.0;
        project_.settings.contours_enabled = true;
        set_preset_rect_boundary();
        run_calculation();
        run_multi_bench_action(3);
        set_inspector_tab(6);
    } else if (scenario_idx == 2) {
        project_.project_name = "含水塘禁区避障调配场";
        make_grid(17, 13, 12.0, 12.0, [](double x, double y) {
            return 35.0 + 0.045 * (x - 96.0) + 0.025 * (y - 72.0) + 0.9 * std::sin(x * 0.06);
        });
        project_.holes.push_back({XY{78.0, 32.0}, XY{114.0, 32.0}, XY{114.0, 112.0}, XY{78.0, 112.0}});
        project_.settings.design_elevation = 35.0;
        project_.settings.grid_enabled = true;
        project_.settings.grid_spacing = 24.0;
        project_.settings.contours_enabled = true;
        set_preset_rect_boundary();
        run_calculation();
        compute_haul_action();
        set_inspector_tab(5);
    } else if (scenario_idx == 3) {
        project_.project_name = "丘陵道路廊道纵坡优化";
        make_grid(25, 13, 15.0, 15.0, [](double x, double y) {
            return 42.0 + 0.022 * x + 2.8 * std::sin(x * 0.025) + 0.4 * std::cos(y * 0.05);
        });
        project_.settings.design_elevation = 46.5;
        project_.settings.grid_enabled = false;
        project_.settings.contours_enabled = true;
        set_preset_rect_boundary();
        run_calculation();
        profile_line_ = Segment{XY{18.0, 90.0}, XY{342.0, 90.0}};
        run_corridor_action();
        set_inspector_tab(6);
    } else if (scenario_idx == 4) {
        project_.project_name = "深基坑多级放坡工程";
        make_grid(17, 17, 6.0, 6.0, [](double x, double y) {
            return 28.0 + 0.015 * x + 0.35 * std::sin((x + y) * 0.08);
        });
        project_.settings.design_elevation = 28.0;
        project_.settings.grid_enabled = true;
        project_.settings.grid_spacing = 12.0;
        project_.settings.contours_enabled = true;
        set_preset_rect_boundary();
        pit_params_.bottom_elevation = 19.5;
        pit_params_.bench_height_m = 4.0;
        pit_params_.slope_ratio = 0.6;
        run_calculation();
        run_pit_action();
        set_inspector_tab(6);
    } else if (scenario_idx == 5) {
        project_.project_name = "盆地洪水演进与分期S曲线示范工程";
        make_grid(23, 23, 8.0, 8.0, [](double x, double y) {
            double dx = x - 88.0, dy = y - 88.0;
            return 10.0 + 0.0018 * (dx * dx + dy * dy) + 0.55 * std::sin(x * 0.055);
        });
        project_.settings.design_elevation = 16.5;
        project_.settings.grid_enabled = false;
        project_.settings.contours_enabled = true;
        set_preset_rect_boundary();
        run_calculation();
        run_flood_sim_action();
        run_phasing_action();
        set_inspector_tab(5);
    } else if (scenario_idx == 6) {
        project_.project_name = "市政管沟与钻孔IDW基岩爆破综合体";
        make_grid(21, 21, 6.0, 6.0, [](double x, double y) {
            return 30.0 + 0.035 * x - 0.018 * y + 0.45 * std::cos(y * 0.06);
        });
        project_.settings.design_elevation = 24.5;
        project_.settings.grid_enabled = false;
        project_.settings.contours_enabled = true;
        set_preset_rect_boundary();
        run_calculation();
        run_trench_action();
        run_borehole_action();
        set_inspector_tab(5);
    } else {
        project_.project_name = "合成波浪形平场示范区";
        make_grid(21, 21, 10.0, 10.0, [](double x, double y) {
            return 50.0 + 1.8 * std::sin(x * 0.04) + 1.4 * std::cos(y * 0.045) + 0.01 * (x - y);
        });
        project_.settings.design_elevation = 50.0;
        project_.settings.grid_enabled = true;
        project_.settings.grid_spacing = 20.0;
        project_.settings.contours_enabled = true;
        set_preset_rect_boundary();
        run_calculation();
        compute_haul_action();
        run_runoff_action();
        set_inspector_tab(2);
    }
    import_state_ = ImportState::Loaded;
    loaded_points_source_ = "示例场景: " + project_.project_name;
    mark_dirty(false);
    sync_project_name_buffer();
    canvas_.layers.contours = project_.settings.contours_enabled;
    canvas_.layers.grid = project_.settings.grid_enabled;
    zoom_extents();
    log_cmd("命令: SCENARIO -> 已加载示例工程: " + project_.project_name);
    return true;
}

bool CassApp::run_ai_full_workflow_action() {
    if (finite_point_count_ < 4) {
        status_text_ = "请先导入不少于 4 个有效测点再运行一键 AI 全流程诊断";
        log_cmd("警告: " + status_text_);
        return false;
    }
    if (!result_ && !run_calculation()) return false;
    bool ok1 = run_anomaly_diagnosis_action();
    bool ok2 = run_grade_optimization_action();
    bool ok3 = run_uncertainty_action();
    run_significance_action();
    run_drainage_action(drain_min_slope_);
    diagnosis_summary_ = generate_site_diagnosis(
        project_, result_ ? &(*result_) : nullptr,
        health_report_ ? &(*health_report_) : nullptr,
        grade_opt_result_ ? &(*grade_opt_result_) : nullptr,
        uncertainty_report_ ? &(*uncertainty_report_) : nullptr);
    if (diagnosis_summary_) {
        status_text_ = diagnosis_summary_->headline;
        log_cmd("AI 全流程诊断完成 -> " + diagnosis_summary_->headline);
    }
    set_inspector_tab(6);
    return ok1 && ok2 && ok3;
}

bool CassApp::generate_quick_profile(bool horizontal) {
    if (project_.points.size() < 3) {
        status_text_ = "测点不足，无法生成纵断面";
        return false;
    }
    update_point_stats();
    XY a{}, b{};
    if (horizontal) {
        double ym = (min_y_ + max_y_) * 0.5;
        a = {min_x_, ym};
        b = {max_x_, ym};
    } else {
        double xm = (min_x_ + max_x_) * 0.5;
        a = {xm, min_y_};
        b = {xm, max_y_};
    }
    handle_profile_picked(a, b);
    return profile_result_.has_value();
}

void CassApp::handle_profile_picked(const XY& a, const XY& b) {
    if (project_.points.size() < 3) return;
    try {
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        configure_calculator(calc);
        calc.build_tin();
        profile_line_ = Segment{a, b};
        profile_result_ = sample_profile(calc, a, b, 240);
        canvas_.layers.profile = true;
        std::ostringstream oss;
        oss << "已生成纵断面（总长 " << format_num(profile_result_->length, 2)
            << " m，最大挖深 " << format_num(profile_result_->max_cut_depth, 2)
            << " m，最大填高 " << format_num(profile_result_->max_fill_depth, 2) << " m）";
        status_text_ = oss.str();
        log_cmd("命令: _PROFILE -> " + oss.str());
    } catch (const std::exception& e) {
        status_text_ = std::string("生成纵断面失败: ") + e.what();
        log_cmd("错误: " + status_text_);
    }
}

void CassApp::handle_draft_committed(const std::vector<XY>& pts, CadToolMode tool) {
    if (tool == CadToolMode::DrawBoundary) {
        std::vector<XY> ring = normalize_ring(pts);
        double area = 0.0;
        if (!ring_is_valid_polygon(ring, &area)) {
            status_text_ = "边界退化（有效顶点少于 3 个或面积为零），已忽略";
            log_cmd("警告: " + status_text_);
            canvas_.tool = CadToolMode::Select;
            return;
        }
        push_undo_snapshot();
        project_.boundary = std::move(ring);
        mark_dirty(true);
        status_text_ = "已设置手绘计算边界（" + std::to_string(project_.boundary.size()) +
                       " 顶点，面积 " + format_num(area, 2) + " m²）";
        log_cmd("命令: _DRAWBND -> " + status_text_);
    } else if (tool == CadToolMode::DrawHole) {
        std::vector<XY> ring = normalize_ring(pts);
        double area = 0.0;
        if (!ring_is_valid_polygon(ring, &area)) {
            status_text_ = "挖空区退化（有效顶点少于 3 个或面积为零），已忽略";
            log_cmd("警告: " + status_text_);
            canvas_.tool = CadToolMode::Select;
            return;
        }
        push_undo_snapshot();
        project_.holes.push_back(std::move(ring));
        mark_dirty(true);
        status_text_ = "已添加挖空岛屿 #" + std::to_string(project_.holes.size()) +
                       "（面积 " + format_num(area, 2) + " m²）";
        log_cmd("命令: _ADDHOLE -> " + status_text_);
    } else if (tool == CadToolMode::DrawBreakline) {
        std::vector<XY> valid_pts;
        valid_pts.reserve(pts.size());
        for (const auto& pt : pts) {
            if (std::isfinite(pt.x) && std::isfinite(pt.y)) valid_pts.push_back(pt);
        }
        if (valid_pts.size() < 2) {
            status_text_ = "特征线至少需要 2 个有效顶点";
            log_cmd("警告: " + status_text_);
            canvas_.tool = CadToolMode::Select;
            return;
        }
        push_undo_snapshot();
        Breakline bl;
        bl.name = "BL-" + std::to_string(project_.breaklines.size() + 1);
        bl.closed = false;
        TINEarthworkCalculator calc(project_.settings.design_elevation);
        bool can_sample = false;
        if (finite_point_count_ >= 3) {
            try {
                configure_calculator(calc);
                calc.build_tin();
                can_sample = true;
            } catch (...) {
                can_sample = false;
            }
        }
        for (size_t i = 0; i < valid_pts.size(); ++i) {
            double z_val = finite_or(avg_nat_z_, 0.0);
            if (can_sample) {
                auto [zn, _, ok] = calc.sample_surface(valid_pts[i].x, valid_pts[i].y, true);
                if (std::isfinite(zn)) z_val = zn;
                (void)ok;
            }
            SurveyPoint sp;
            sp.id = bl.name + "_" + std::to_string(i + 1);
            sp.x = valid_pts[i].x;
            sp.y = valid_pts[i].y;
            sp.z = z_val;
            bl.points.push_back(sp);
        }
        project_.breaklines.push_back(std::move(bl));
        mark_dirty(true);
        status_text_ = "已添加地形特征线（" + std::to_string(valid_pts.size()) + " 点）";
        log_cmd("命令: _ADDBL -> " + status_text_);
    }
    canvas_.tool = CadToolMode::Select;
}

void CassApp::set_inspector_tab(int idx) {
    pending_tab_ = std::clamp(idx, 0, 6);
}

void CassApp::set_dark_mode(bool dark) {
    canvas_.dark_mode = dark;
    viewport_3d_.dark_mode = dark;
    apply_cass_style(dark, current_dpi_scale());
    configure_win32_titlebar_theme(hwnd_, dark);
    status_text_ = dark ? "已切换至深海暗色工程工作站 (Deep Slate #0F141B)"
                        : "已切换至高对比日光亮色工作站 (Daylight Studio #EBF0F6)";
}

void CassApp::set_selected_triangle(int tri_id) {
    selected_tri_id_ = -1;
    if (!result_ || tri_id < 0) return;
    if (tri_id < static_cast<int>(result_->triangles.size()) &&
        result_->triangles[static_cast<size_t>(tri_id)].id == tri_id) {
        selected_tri_id_ = tri_id;
        canvas_.focus_triangle(result_->triangles[static_cast<size_t>(tri_id)]);
        return;
    }
    for (const auto& t : result_->triangles) {
        if (t.id == tri_id) {
            selected_tri_id_ = tri_id;
            canvas_.focus_triangle(t);
            return;
        }
    }
}

int CassApp::first_mixed_triangle_id() const {
    if (!result_) return -1;
    for (const auto& t : result_->triangles) {
        if (!t.is_boundary && t.is_mixed) return t.id;
    }
    for (const auto& t : result_->triangles) {
        if (!t.is_boundary) return t.id;
    }
    return -1;
}

void CassApp::zoom_extents() {
    if (canvas_.has_view_size()) {
        canvas_.fit_view(project_.points, project_.boundary, canvas_.last_view_size());
    } else {
        canvas_.fit_view(project_.points, project_.boundary, ImVec2(900.0f, 620.0f));
        canvas_.request_fit_view();
    }
}

void CassApp::execute_command(const std::string& raw_cmd) {
    std::string cmd = trim_copy(raw_cmd);
    if (cmd.empty()) return;
    cmd_history_.push_back(cmd);
    if (cmd_history_.size() > 200) {
        cmd_history_.erase(cmd_history_.begin(), cmd_history_.begin() + 50);
    }
    history_pos_ = -1;
    log_cmd("命令: " + cmd);

    {
        std::string up = cmd;
        for (char& ch : up) {
            if (ch >= 'a' && ch <= 'z') ch = static_cast<char>(ch - 'a' + 'A');
        }
        if (up == "EXP_SEC_SVG" || up == "SECTIONS_SVG") {
            action_export_sections_svg();
            return;
        }
    }

    AssistantIntent intent = parse_engineering_intent(cmd);
    if (!intent.reply.empty()) {
        log_cmd(intent.reply);
    }

    switch (intent.action) {
    case AssistantAction::Help:
        log_cmd("CAD 经典指令: AUTOB | OUTLINE | CLRBND | CALC(F5) | BALANCE/H0 | FITPLANE | BALPLANE | SECTIONS");
        log_cmd("专题与绘图   : STRATA | HAUL | SLOPE | GRID | CONTOUR | PROFILE | MEASURE | AREA | 3D | 2D | ZE");
        log_cmd("AI 智能指令  : OPT/AIOPT(联合费用优化) | DIAG/ANOMALY(异常体检) | CLEAN(修复粗差) | UNCERT(补测推荐)");
        log_cmd("实用分析指令 : SIGNIF(共形LoD) | THIN(抽稀) | DRAIN(排水) | SENSITIVITY(敏感性) | PARETO(多目标) | MULTIBENCH(多级台阶) | APPLY_BENCH | BENCH | FLEET");
        log_cmd("智能成果导出 : HTMLRPT(决策报告) | EXP_REC(补测点CSV) | EXP_AIDXF(AI图层) | EXP_BOQ(工程量报价清单CSV)");
        log_cmd("自然语言示例 : \"把标高设为50.8\" | \"优化总费用\" | \"检查测点异常\" | \"推荐10个补测点\" | \"放坡 1:1.2 1:1.5\"");
        log_cmd("视图与编辑   : DARK | LIGHT | SWAP | UNDO | REDO | DAT | DXF | CLEAR (支持 Tab 自动补全)");
        break;
    case AssistantAction::AutoRectBoundary:
        generate_rect_boundary();
        break;
    case AssistantAction::AutoOutline:
        generate_auto_outline();
        break;
    case AssistantAction::ClearBoundary:
        clear_boundary();
        break;
    case AssistantAction::Calculate:
        run_calculation();
        break;
    case AssistantAction::BalanceH0:
        solve_balance_h0();
        break;
    case AssistantAction::BestFitPlane:
        solve_best_fit_plane_action();
        break;
    case AssistantAction::BalancePlane:
        solve_balance_plane_action();
        break;
    case AssistantAction::OptimizeGradeCost:
        if (intent.has_param1 && std::isfinite(intent.param1) && intent.param1 > 0.0) {
            double lim = std::clamp(intent.param1, 0.1, 100.0);
            opt_constraints_.max_slope_x = lim;
            opt_constraints_.max_slope_y = lim;
        }
        run_grade_optimization_action();
        set_inspector_tab(6);
        break;
    case AssistantAction::RunSections:
        if (intent.has_param1 && std::isfinite(intent.param1)) {
            section_spacing_ = std::max(0.5, intent.param1);
        }
        if (intent.has_param2 && std::isfinite(intent.param2)) {
            section_azimuth_ = intent.param2;
        }
        run_sections_action(section_spacing_, section_azimuth_);
        set_inspector_tab(3);
        break;
    case AssistantAction::RunCorridor:
        if (intent.has_param1 && std::isfinite(intent.param1)) {
            corridor_params_.road_width = std::clamp(intent.param1, 2.0, 60.0);
        }
        run_corridor_action();
        set_inspector_tab(6);
        break;
    case AssistantAction::RunPit:
        if (intent.has_param1 && std::isfinite(intent.param1)) {
            if (intent.param1 > min_nat_z_ - 30.0 && intent.param1 < max_nat_z_) {
                pit_params_.bottom_elevation = intent.param1;
            } else {
                pit_params_.bottom_elevation = avg_nat_z_ - std::clamp(intent.param1, 0.5, 40.0);
            }
        }
        run_pit_action();
        set_inspector_tab(6);
        break;
    case AssistantAction::RunRunoff:
        run_runoff_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::RunWallCompare:
        run_wall_compare_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::ToggleBoxQuery:
        canvas_.tool = CadToolMode::BoxQuery;
        status_text_ = "框选局部算量: 在画布上按住左键拖框统计任意区域面积与挖填方量";
        break;
    case AssistantAction::ToggleQueryPoint:
        canvas_.tool = CadToolMode::QueryPoint;
        status_text_ = "点查高程: 左键点击画布放置高程/高差标注图钉，右键撤回";
        break;
    case AssistantAction::RunGeoStrata:
        run_geo_strata_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::RunSlopeStability:
        run_bishop_stability_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::ExportLandXml:
        action_export_landxml();
        break;
    case AssistantAction::ExportObjMesh:
        action_export_obj();
        break;
    case AssistantAction::ExportStlMesh:
        action_export_stl();
        break;
    case AssistantAction::ComputeStrata:
        compute_strata_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::ComputeHaul:
        compute_haul_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::ComputeSlope:
        if (intent.has_param1 && std::isfinite(intent.param1)) slope_cut_ratio_ = std::max(0.1, intent.param1);
        if (intent.has_param2 && std::isfinite(intent.param2)) slope_fill_ratio_ = std::max(0.1, intent.param2);
        compute_slope_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::RunDiagnostics:
        run_anomaly_diagnosis_action();
        set_inspector_tab(6);
        break;
    case AssistantAction::CleanAnomalies:
        clean_anomalies_action();
        set_inspector_tab(6);
        break;
    case AssistantAction::RunUncertainty:
        recommend_count_ = std::clamp(intent.count_param, 1, 50);
        run_uncertainty_action();
        set_inspector_tab(6);
        break;
    case AssistantAction::AnalyzeSignificance:
        run_significance_action();
        set_inspector_tab(6);
        break;
    case AssistantAction::ThinPoints:
        run_thinning_action(intent.has_param1 ? intent.param1 : thin_tol_m_);
        set_inspector_tab(6);
        break;
    case AssistantAction::CheckDrainage:
        run_drainage_action(intent.has_param1 ? intent.param1 : drain_min_slope_);
        set_inspector_tab(6);
        break;
    case AssistantAction::RunSensitivity:
        run_sensitivity_action();
        set_inspector_tab(6);
        break;
    case AssistantAction::RunPareto:
        run_pareto_action();
        set_inspector_tab(6);
        break;
    case AssistantAction::OptimizeStepped:
        run_stepped_platform_action(intent.has_param1 ? intent.param1 : -1.0);
        set_inspector_tab(6);
        break;
    case AssistantAction::OptimizeMultiBench:
        run_multi_bench_action(intent.count_param);
        set_inspector_tab(6);
        break;
    case AssistantAction::ApplyMultiBench:
        apply_multi_bench_action();
        set_inspector_tab(6);
        break;
    case AssistantAction::EstimateFleet:
        run_fleet_estimate_action(intent.has_param1 ? intent.param1 : -1.0);
        set_inspector_tab(6);
        break;
    case AssistantAction::MeasureDist:
        set_tool_mode(CadToolMode::MeasureDist);
        break;
    case AssistantAction::MeasureArea:
        set_tool_mode(CadToolMode::MeasureArea);
        break;
    case AssistantAction::SetElevation:
        if (std::isfinite(intent.param1)) {
            set_design_elevation(intent.param1);
            run_calculation();
        }
        break;
    case AssistantAction::SetView3D:
        set_3d_view(true);
        break;
    case AssistantAction::SetView2D:
        set_3d_view(false);
        break;
    case AssistantAction::ToggleGrid:
        enable_grid_check(!project_.settings.grid_enabled, project_.settings.grid_spacing);
        run_calculation();
        break;
    case AssistantAction::ToggleContours:
        enable_contours(!project_.settings.contours_enabled, project_.settings.contour_interval);
        run_calculation();
        break;
    case AssistantAction::QuickProfile:
        generate_quick_profile(true);
        set_inspector_tab(3);
        break;
    case AssistantAction::ZoomExtents:
        zoom_extents();
        log_cmd("视图已全图居中 (ZE)");
        break;
    case AssistantAction::DarkMode:
        set_dark_mode(true);
        break;
    case AssistantAction::LightMode:
        set_dark_mode(false);
        break;
    case AssistantAction::SwapCompare:
        swap_compare_points_action();
        break;
    case AssistantAction::ExportDat:
        action_export_cass_dat();
        break;
    case AssistantAction::ExportDxf:
        action_export_dxf();
        break;
    case AssistantAction::ExportHtmlReport:
        action_export_ai_report_html();
        break;
    case AssistantAction::ExportSurveyRecCsv:
        action_export_survey_rec_csv();
        break;
    case AssistantAction::ExportAiDxf:
        action_export_ai_dxf();
        break;
    case AssistantAction::ExportBoqCsv:
        action_export_boq_csv();
        break;
    case AssistantAction::ExportGeoJson:
        action_export_geojson();
        break;
    case AssistantAction::RunStormwater:
        run_stormwater_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::RunCarbonBalance:
        run_carbon_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::ExportGlbMesh:
        action_export_glb();
        break;
    case AssistantAction::ExportDemAsc:
        action_export_dem_asc();
        break;
    case AssistantAction::ImportLandXml:
        action_import_landxml();
        break;
    case AssistantAction::ImportDemAsc:
        action_import_dem_asc();
        break;
    case AssistantAction::RunStorageCurve:
        run_storage_curve_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::RunPadGrading:
        run_pad_grading_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::RunStakeout:
        run_stakeout_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::RunHelmert:
        run_helmert_demo_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::ExportStakeoutCsv:
        action_export_stakeout_csv();
        break;
    case AssistantAction::RunTrench:
        run_trench_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::RunProgressAudit:
        run_progress_audit_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::RunStockpile:
        run_stockpile_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::RunViewshed:
        run_viewshed_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::RunSolar:
        run_solar_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::ExportTrenchCsv:
        action_export_trench_csv();
        break;
    case AssistantAction::RunFloodSim:
        run_flood_sim_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::RunPhasing:
        run_phasing_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::RunBorehole:
        run_borehole_action();
        set_inspector_tab(5);
        break;
    case AssistantAction::ExportPhasingCsv:
        action_export_phasing_csv();
        break;
    case AssistantAction::ExportPublicationSvg:
        action_export_publication_svg();
        break;
    case AssistantAction::Undo:
        undo();
        break;
    case AssistantAction::Redo:
        redo();
        break;
    case AssistantAction::ClearConsole:
        console_lines_.clear();
        log_cmd("命令行历史记录已清空");
        break;
    case AssistantAction::None:
        break;
    }
}

std::optional<std::string> CassApp::open_file_dialog(const wchar_t* title, const wchar_t* filter) const {
#ifdef _WIN32
    wchar_t buf[4096] = {0};
    OPENFILENAMEW ofn{};
    ofn.lStructSize = sizeof(ofn);
    ofn.hwndOwner = hwnd_;
    ofn.lpstrFilter = filter;
    ofn.lpstrFile = buf;
    ofn.nMaxFile = static_cast<DWORD>(std::size(buf));
    ofn.lpstrTitle = title;
    ofn.Flags = OFN_NOCHANGEDIR | OFN_PATHMUSTEXIST | OFN_FILEMUSTEXIST;
    if (GetOpenFileNameW(&ofn)) {
        return wide_to_utf8(buf);
    }
#elif defined(__APPLE__)
    (void)filter;
    if (hwnd_ != nullptr) {
        return macos_open_file_dialog(title ? wide_to_utf8(title) : std::string{});
    }
#else
    (void)title;
    (void)filter;
#endif
    return std::nullopt;
}

std::optional<std::string> CassApp::save_file_dialog(const wchar_t* title, const wchar_t* filter,
                                                     const wchar_t* default_ext,
                                                     const std::string& default_name) const {
#ifdef _WIN32
    wchar_t buf[4096] = {0};
    std::wstring wdef = utf8_to_wide(default_name);
    if (!wdef.empty() && wdef.size() < std::size(buf) - 1) {
        std::copy(wdef.begin(), wdef.end(), buf);
    }
    OPENFILENAMEW ofn{};
    ofn.lStructSize = sizeof(ofn);
    ofn.hwndOwner = hwnd_;
    ofn.lpstrFilter = filter;
    ofn.lpstrFile = buf;
    ofn.nMaxFile = static_cast<DWORD>(std::size(buf));
    ofn.lpstrTitle = title;
    ofn.lpstrDefExt = default_ext;
    ofn.Flags = OFN_NOCHANGEDIR | OFN_OVERWRITEPROMPT | OFN_PATHMUSTEXIST;
    if (GetSaveFileNameW(&ofn)) {
        return wide_to_utf8(buf);
    }
#elif defined(__APPLE__)
    (void)filter;
    (void)default_ext;
    if (hwnd_ != nullptr) {
        return macos_save_file_dialog(title ? wide_to_utf8(title) : std::string{}, default_name);
    }
#else
    (void)title;
    (void)filter;
    (void)default_ext;
    (void)default_name;
#endif
    return std::nullopt;
}

void CassApp::action_open_project() {
    static const wchar_t filter[] = L"TIN 工程文件 (*.tinproj.json;*.json)\0*.tinproj.json;*.json\0所有文件 (*.*)\0*.*\0\0";
    if (auto p = open_file_dialog(L"打开 TIN 土方工程", filter)) {
        load_project_from_path(*p);
    }
}

void CassApp::action_save_project(bool save_as) {
    if (!save_as && current_project_path_) {
        save_project_to_path(*current_project_path_);
        return;
    }
    static const wchar_t filter[] = L"TIN 工程文件 (*.tinproj.json)\0*.tinproj.json\0JSON 文件 (*.json)\0*.json\0\0";
    std::string def = sanitize_filename_stem(project_.project_name) + ".tinproj.json";
    if (auto p = save_file_dialog(L"保存 TIN 土方工程", filter, L"json", def)) {
        save_project_to_path(*p);
    }
}

void CassApp::action_import_points() {
    static const wchar_t filter[] =
        L"高程测点文件 (*.xlsx;*.csv;*.txt;*.dat;*.las)\0*.xlsx;*.csv;*.txt;*.dat;*.las\0"
        L"Excel 工作簿 (*.xlsx)\0*.xlsx\0"
        L"南方CASS 坐标文件 (*.dat)\0*.dat\0"
        L"文本/CSV (*.csv;*.txt)\0*.csv;*.txt\0\0";
    if (auto p = open_file_dialog(L"导入高程测点数据", filter)) {
        load_points_from_path(*p);
    }
}

void CassApp::action_import_compare() {
    static const wchar_t filter[] =
        L"高程测点文件 (*.xlsx;*.csv;*.txt;*.dat;*.las)\0*.xlsx;*.csv;*.txt;*.dat;*.las\0所有文件 (*.*)\0*.*\0\0";
    if (auto p = open_file_dialog(L"导入对比期高程数据", filter)) {
        load_compare_from_path(*p);
    }
}

void CassApp::action_import_boundary() {
    static const wchar_t filter[] = L"边界文件 (*.dxf;*.csv;*.txt;*.dat)\0*.dxf;*.csv;*.txt;*.dat\0\0";
    if (auto p = open_file_dialog(L"导入计算边界多边形", filter)) {
        load_boundary_from_path(*p);
    }
}

void CassApp::action_import_breaklines_dxf() {
    static const wchar_t filter[] = L"CAD 交换文件 (*.dxf)\0*.dxf\0\0";
    if (auto p = open_file_dialog(L"导入特征线 (DXF)", filter)) {
        load_breaklines_dxf_from_path(*p);
    }
}

void CassApp::action_export_summary_csv() {
    if (!result_) { status_text_ = "请先执行 TIN 土方算量"; return; }
    static const wchar_t filter[] = L"CSV 文件 (*.csv)\0*.csv\0\0";
    if (auto p = save_file_dialog(L"导出方量汇总表 (CSV)", filter, L"csv", sanitize_filename_stem(project_.project_name) + "_汇总.csv")) {
        try {
            export_summary_csv(*result_, *p);
            status_text_ = "已导出汇总 CSV: " + *p;
            log_cmd("命令: EXP_SUM -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出汇总失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_detail_csv() {
    if (!result_) { status_text_ = "请先执行 TIN 土方算量"; return; }
    static const wchar_t filter[] = L"CSV 文件 (*.csv)\0*.csv\0\0";
    if (auto p = save_file_dialog(L"导出逐三角形明细 (CSV)", filter, L"csv", sanitize_filename_stem(project_.project_name) + "_明细.csv")) {
        try {
            export_detail_csv(*result_, *p);
            status_text_ = "已导出逐三角形明细 CSV: " + *p;
            log_cmd("命令: EXP_DETAIL -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出明细失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_report_txt() {
    if (!result_) { status_text_ = "请先执行 TIN 土方算量"; return; }
    static const wchar_t filter[] = L"工程报告 (*.txt)\0*.txt\0\0";
    if (auto p = save_file_dialog(L"导出工程计算报告 (TXT)", filter, L"txt", sanitize_filename_stem(project_.project_name) + "_报告.txt")) {
        try {
            export_report_txt(*result_, static_cast<int>(project_.points.size()), project_.project_name, *p);
            status_text_ = "已导出工程计算报告: " + *p;
            log_cmd("命令: EXP_RPT -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出报告失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_dxf() {
    if (!result_) { status_text_ = "请先执行 TIN 土方算量"; return; }
    static const wchar_t filter[] = L"AutoCAD R12 DXF (*.dxf)\0*.dxf\0\0";
    if (auto p = save_file_dialog(L"导出 CASS / AutoCAD R12 DXF", filter, L"dxf", sanitize_filename_stem(project_.project_name) + "_TIN.dxf")) {
        try {
            export_dxf_r12(*result_, *p);
            status_text_ = "已导出 R12 DXF 成果图: " + *p;
            log_cmd("命令: EXP_DXF -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出 DXF 失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_cass_dat() {
    if (project_.points.empty()) { status_text_ = "当前没有可导出的测点数据"; return; }
    static const wchar_t filter[] = L"南方CASS 坐标文件 (*.dat)\0*.dat\0\0";
    if (auto p = save_file_dialog(L"导出南方CASS DAT 文件", filter, L"dat", sanitize_filename_stem(project_.project_name) + ".dat")) {
        try {
            export_cass_dat(project_.points, *p, "");
            status_text_ = "已导出南方CASS DAT: " + *p;
            log_cmd("命令: EXP_DAT -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出 DAT 失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_sections_csv() {
    if (!result_ || !result_->sections || result_->sections->stations.empty()) {
        status_text_ = "请先执行平行断面法批量算量";
        return;
    }
    static const wchar_t filter[] = L"CSV 文件 (*.csv)\0*.csv\0\0";
    if (auto p = save_file_dialog(L"导出平行断面法汇总表 (CSV)", filter, L"csv", sanitize_filename_stem(project_.project_name) + "_断面法.csv")) {
        try {
            export_sections_csv(*result_->sections, *p);
            status_text_ = "已导出平行断面法表: " + *p;
            log_cmd("命令: EXP_SEC -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出断面表失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_sections_svg() {
    if (!result_ || !result_->sections || result_->sections->stations.empty()) {
        status_text_ = "请先执行平行断面法批量算量";
        return;
    }
    static const wchar_t filter[] = L"横断面矢量图集 SVG (*.svg)\0*.svg\0\0";
    if (auto p = save_file_dialog(L"导出横断面矢量图集 (SVG 1.1)", filter, L"svg", sanitize_filename_stem(project_.project_name) + "_横断面图集.svg")) {
        try {
            export_sections_svg(project_, *result_->sections, *p, &(*result_));
            status_text_ = "已导出横断面矢量图集 SVG: " + *p;
            log_cmd("命令: EXP_SEC_SVG -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出横断面图集失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_ai_report_html() {
    if (project_.points.empty() && !result_) {
        status_text_ = "请先导入测点或执行 TIN 算量后再导出 HTML 决策报告";
        return;
    }
    static const wchar_t filter[] = L"HTML 决策报告 (*.html)\0*.html\0\0";
    if (auto p = save_file_dialog(L"导出 AI 智能工程决策报告 (HTML)", filter, L"html", sanitize_filename_stem(project_.project_name) + "_AI决策报告.html")) {
        try {
            export_ai_report_html(
                project_,
                result_ ? &(*result_) : nullptr,
                grade_opt_result_ ? &(*grade_opt_result_) : nullptr,
                health_report_ ? &(*health_report_) : nullptr,
                uncertainty_report_ ? &(*uncertainty_report_) : nullptr,
                significance_report_ ? &(*significance_report_) : nullptr,
                drainage_report_ ? &(*drainage_report_) : nullptr,
                diagnosis_summary_ ? &(*diagnosis_summary_) : nullptr,
                *p,
                stepped_result_ ? &(*stepped_result_) : nullptr,
                fleet_result_ ? &(*fleet_result_) : nullptr,
                pareto_result_ ? &(*pareto_result_) : nullptr,
                multi_bench_result_ ? &(*multi_bench_result_) : nullptr,
                geo_strata_result_ ? &(*geo_strata_result_) : nullptr,
                bishop_result_ ? &(*bishop_result_) : nullptr,
                stormwater_result_ ? &(*stormwater_result_) : nullptr,
                carbon_result_ ? &(*carbon_result_) : nullptr,
                storage_result_ ? &(*storage_result_) : nullptr,
                pad_result_ ? &(*pad_result_) : nullptr,
                stakeout_result_ ? &(*stakeout_result_) : nullptr,
                trench_result_ ? &(*trench_result_) : nullptr,
                progress_result_ ? &(*progress_result_) : nullptr,
                stockpile_result_ ? &(*stockpile_result_) : nullptr,
                viewshed_result_ ? &(*viewshed_result_) : nullptr,
                solar_result_ ? &(*solar_result_) : nullptr,
                flood_result_ ? &(*flood_result_) : nullptr,
                phasing_result_ ? &(*phasing_result_) : nullptr,
                borehole_result_ ? &(*borehole_result_) : nullptr);
            status_text_ = "已导出 HTML 智能决策报告: " + *p;
            log_cmd("命令: HTMLRPT -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出 HTML 报告失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_survey_rec_csv() {
    if (!uncertainty_report_ || uncertainty_report_->recommendations.empty()) {
        status_text_ = "请先执行不确定度评定与补测点推荐";
        return;
    }
    static const wchar_t filter[] = L"CSV 文件 (*.csv)\0*.csv\0\0";
    if (auto p = save_file_dialog(L"导出补测推荐点位 (CSV)", filter, L"csv", sanitize_filename_stem(project_.project_name) + "_补测点推荐.csv")) {
        try {
            export_survey_recommendations_csv(*uncertainty_report_, *p);
            status_text_ = "已导出补测推荐表: " + *p;
            log_cmd("命令: EXP_REC -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出补测点失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_ai_dxf() {
    if (!result_ && !health_report_ && !uncertainty_report_ && !haul_result_ && !slope_result_) {
        status_text_ = "当前尚无任何可导出的 AI 专题图层数据";
        return;
    }
    static const wchar_t filter[] = L"AutoCAD R12 DXF (*.dxf)\0*.dxf\0\0";
    if (auto p = save_file_dialog(L"导出 AI 专题 DXF 图层", filter, L"dxf", sanitize_filename_stem(project_.project_name) + "_AI专题图层.dxf")) {
        try {
            export_ai_overlays_dxf(
                result_ ? &(*result_) : nullptr,
                health_report_ ? &(*health_report_) : nullptr,
                uncertainty_report_ ? &(*uncertainty_report_) : nullptr,
                haul_result_ ? &(*haul_result_) : nullptr,
                slope_result_ ? &(*slope_result_) : nullptr,
                *p);
            status_text_ = "已导出 AI 专题 DXF: " + *p;
            log_cmd("命令: EXP_AIDXF -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出 AI DXF 失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_boq_csv() {
    if (!result_) {
        if (!run_calculation()) return;
    }
    static const wchar_t filter[] = L"CSV 文件 (*.csv)\0*.csv\0\0";
    if (auto p = save_file_dialog(L"导出工程量清单报价表 (BOQ CSV)", filter, L"csv", sanitize_filename_stem(project_.project_name) + "_工程量报价清单.csv")) {
        try {
            export_boq_csv(
                project_,
                *result_,
                haul_result_ ? &(*haul_result_) : nullptr,
                cost_params_,
                slope_result_ ? &(*slope_result_) : nullptr,
                stepped_result_ ? &(*stepped_result_) : nullptr,
                fleet_result_ ? &(*fleet_result_) : nullptr,
                *p);
            status_text_ = "已导出工程量清单报价表: " + *p;
            log_cmd("命令: EXP_BOQ -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出工程量报价表失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_pareto_csv() {
    if (!pareto_result_ && !run_pareto_action()) return;
    if (!pareto_result_ || pareto_result_->plans.empty()) {
        status_text_ = "当前无有效的 Pareto 方案可导出";
        return;
    }
    static const wchar_t filter[] = L"CSV 文件 (*.csv)\0*.csv\0\0";
    if (auto p = save_file_dialog(L"导出 Pareto 多目标方案对比表 (CSV)", filter, L"csv", sanitize_filename_stem(project_.project_name) + "_Pareto方案.csv")) {
        try {
            export_pareto_csv(*pareto_result_, *p);
            status_text_ = "已导出 Pareto 多目标方案表: " + *p;
            log_cmd("命令: EXP_PARETO -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出 Pareto 方案失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_corridor_csv() {
    if (!corridor_result_ && !run_corridor_action()) return;
    if (!corridor_result_) return;
    static const wchar_t filter[] = L"CSV 文件 (*.csv)\0*.csv\0\0";
    if (auto p = save_file_dialog(L"导出线性廊道桩号土方表 (CSV)", filter, L"csv", sanitize_filename_stem(project_.project_name) + "_廊道土方.csv")) {
        try {
            export_corridor_csv(*corridor_result_, *p);
            status_text_ = "已导出线性廊道桩号土方表: " + *p;
            log_cmd("命令: EXP_CORRIDOR -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出廊道 CSV 失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_geojson() {
    if (project_.points.empty() && project_.boundary.empty() && !result_) {
        status_text_ = "当前工程无测点或成果可导出 GeoJSON";
        return;
    }
    static const wchar_t filter[] = L"GeoJSON 矢量文件 (*.geojson)\0*.geojson\0JSON (*.json)\0*.json\0\0";
    if (auto p = save_file_dialog(L"导出 GIS GeoJSON 矢量 (.geojson)", filter, L"geojson", sanitize_filename_stem(project_.project_name) + "_GIS成果.geojson")) {
        try {
            export_geojson(
                project_,
                result_ ? &(*result_) : nullptr,
                health_report_ ? &(*health_report_) : nullptr,
                uncertainty_report_ ? &(*uncertainty_report_) : nullptr,
                multi_bench_result_ ? &(*multi_bench_result_) : nullptr,
                corridor_result_ ? &(*corridor_result_) : nullptr,
                pit_result_ ? &(*pit_result_) : nullptr,
                *p);
            status_text_ = "已导出 RFC-7946 GeoJSON GIS 矢量: " + *p;
            log_cmd("命令: GEOJSON -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出 GeoJSON 失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_landxml() {
    if (!result_ && !run_calculation()) return;
    static const wchar_t filter[] = L"LandXML 1.2 (*.xml)\0*.xml\0\0";
    if (auto p = save_file_dialog(L"导出 LandXML 1.2 BIM 地形曲面 (.xml)", filter, L"xml", sanitize_filename_stem(project_.project_name) + "_BIM地形.xml")) {
        try {
            export_landxml_12(project_, *result_, *p);
            status_text_ = "已导出 LandXML 1.2 BIM 地形曲面: " + *p;
            log_cmd("命令: LANDXML -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出 LandXML 失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_obj() {
    if (!result_ && !run_calculation()) return;
    static const wchar_t filter[] = L"Wavefront OBJ (*.obj)\0*.obj\0\0";
    if (auto p = save_file_dialog(L"导出 Wavefront OBJ 三维地形 (.obj)", filter, L"obj", sanitize_filename_stem(project_.project_name) + "_3D曲面.obj")) {
        try {
            export_obj_mesh(*result_, *p, 1.0);
            status_text_ = "已导出 Wavefront OBJ 三维地形: " + *p;
            log_cmd("命令: OBJ -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出 OBJ 失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_stl() {
    if (!result_ && !run_calculation()) return;
    static const wchar_t filter[] = L"Binary STL (*.stl)\0*.stl\0\0";
    if (auto p = save_file_dialog(L"导出 Binary STL 3D 打印实体 (.stl)", filter, L"stl", sanitize_filename_stem(project_.project_name) + "_3D实体.stl")) {
        try {
            export_stl_binary(*result_, *p, 1.0, 1.5);
            status_text_ = "已导出 Binary STL 实体模型: " + *p;
            log_cmd("命令: STL -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出 STL 失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_glb() {
    if (!result_ && !run_calculation()) return;
    static const wchar_t filter[] = L"Binary glTF 2.0 (*.glb)\0*.glb\0\0";
    if (auto p = save_file_dialog(L"导出 Binary glTF 2.0 三维数字孪生模型 (.glb)", filter, L"glb", sanitize_filename_stem(project_.project_name) + "_数字孪生.glb")) {
        try {
            export_glb_mesh(*result_, *p, 1.0, true);
            status_text_ = "已导出 glTF 2.0 模型: " + *p;
            log_cmd("命令: GLB -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出 GLB 失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_dem_asc() {
    if (!result_ && !run_calculation()) return;
    static const wchar_t filter[] = L"Esri ASCII DEM (*.asc)\0*.asc\0\0";
    if (auto p = save_file_dialog(L"导出 Esri ASCII DEM 高程栅格 (.asc)", filter, L"asc", sanitize_filename_stem(project_.project_name) + "_DEM.asc")) {
        try {
            export_dem_asc(*result_, *p, 0.0, false);
            status_text_ = "已导出 Esri ASCII DEM: " + *p;
            log_cmd("命令: EXP_DEM -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出 DEM 失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_import_landxml() {
    static const wchar_t filter[] = L"LandXML 1.2 BIM 曲面 (*.xml)\0*.xml\0\0";
    if (auto p = open_file_dialog(L"导入 LandXML 1.2 三维地形曲面", filter)) {
        load_landxml_from_path(*p);
    }
}

void CassApp::action_import_dem_asc() {
    static const wchar_t filter[] = L"Esri ASCII DEM (*.asc)\0*.asc\0\0";
    if (auto p = open_file_dialog(L"导入 Esri ASCII DEM 高程栅格", filter)) {
        load_dem_asc_from_path(*p);
    }
}

void CassApp::action_export_stakeout_csv() {
    if (!stakeout_result_ && !run_stakeout_action()) return;
    if (!stakeout_result_) return;
    static const wchar_t filter[] = L"施工放样清单 CSV (*.csv)\0*.csv\0\0";
    if (auto p = save_file_dialog(L"导出施工放样清单 (CSV)", filter, L"csv", sanitize_filename_stem(project_.project_name) + "_放样清单.csv")) {
        try {
            export_stakeout_csv(*stakeout_result_, *p);
            status_text_ = "已导出施工放样清单 CSV: " + *p;
            log_cmd("命令: EXP_STAKEOUT -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出放样清单失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_trench_csv() {
    if (!trench_result_ && !run_trench_action()) return;
    if (!trench_result_) return;
    static const wchar_t filter[] = L"市政管沟土方 CSV (*.csv)\0*.csv\0\0";
    if (auto p = save_file_dialog(L"导出市政管沟土方表 (CSV)", filter, L"csv", sanitize_filename_stem(project_.project_name) + "_管沟土方.csv")) {
        try {
            export_trench_csv(*trench_result_, *p);
            status_text_ = "已导出市政管沟土方表 CSV: " + *p;
            log_cmd("命令: EXP_TRENCH -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出管沟表失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_phasing_csv() {
    if (!phasing_result_ && !run_phasing_action()) return;
    if (!phasing_result_) return;
    static const wchar_t filter[] = L"分期施工计划 CSV (*.csv)\0*.csv\0\0";
    if (auto p = save_file_dialog(L"导出分期施工计划表 (CSV)", filter, L"csv", sanitize_filename_stem(project_.project_name) + "_分期计划.csv")) {
        try {
            export_phasing_csv(*phasing_result_, *p);
            status_text_ = "已导出分期施工计划表 CSV: " + *p;
            log_cmd("命令: EXP_PHASING -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出分期表失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::action_export_publication_svg() {
    if (!result_ && !run_calculation()) return;
    static const wchar_t filter[] = L"论文出版级矢量图 SVG (*.svg)\0*.svg\0\0";
    if (auto p = save_file_dialog(L"导出论文出版级矢量图 (SVG 1.1)", filter, L"svg", sanitize_filename_stem(project_.project_name) + "_总图.svg")) {
        try {
            export_publication_svg(
                project_, *result_, *p,
                haul_result_ ? &(*haul_result_) : nullptr,
                multi_bench_result_ ? &(*multi_bench_result_) : nullptr,
                flood_result_ ? &(*flood_result_) : nullptr);
            status_text_ = "已导出论文出版级矢量图 SVG: " + *p;
            log_cmd("命令: EXP_SVG -> " + status_text_);
        } catch (const std::exception& e) {
            status_text_ = std::string("导出矢量图 SVG 失败: ") + e.what();
            log_cmd("错误: " + status_text_);
        }
    }
}

void CassApp::render() {
    poll_async_tasks();

    const bool busy = is_async_busy();
    // 全局快捷键处理（异步任务期间锁定编辑/IO，仅允许 Esc 取消）
    if (!ImGui::GetIO().WantTextInput) {
        const bool ctrl = ImGui::GetIO().KeyCtrl;
        const bool shift = ImGui::GetIO().KeyShift;
        if (!busy) {
            if (ctrl && ImGui::IsKeyPressed(ImGuiKey_Z)) {
                if (shift) redo();
                else undo();
            }
            if (ctrl && ImGui::IsKeyPressed(ImGuiKey_Y)) redo();
            if (ctrl && ImGui::IsKeyPressed(ImGuiKey_O)) action_open_project();
            if (ctrl && ImGui::IsKeyPressed(ImGuiKey_S)) action_save_project(false);
            if (ImGui::IsKeyPressed(ImGuiKey_F5)) {
                run_calculation();
            }
            if (ImGui::IsKeyPressed(ImGuiKey_Enter) && !canvas_.draft_points().empty()) {
                CadCanvasCallbacks cbs;
                cbs.on_draft_committed = [this](const std::vector<XY>& pts, CadToolMode t) {
                    handle_draft_committed(pts, t);
                };
                canvas_.commit_draft(cbs);
            }
        }
        if (ImGui::IsKeyPressed(ImGuiKey_Escape)) {
            if (busy) {
                cancel_async_tasks();
            } else if (!canvas_.draft_points().empty()) {
                canvas_.clear_draft();
                status_text_ = "已取消当前绘制草稿";
            } else if (canvas_.tool != CadToolMode::Select) {
                canvas_.tool = CadToolMode::Select;
                status_text_ = "已返回选择/查询模式";
            }
        }
    }

    render_menu_bar();

    ImGuiViewport* vp = ImGui::GetMainViewport();
    ImGui::SetNextWindowPos(vp->WorkPos);
    ImGui::SetNextWindowSize(vp->WorkSize);

    ImGuiWindowFlags host_flags =
        ImGuiWindowFlags_NoTitleBar | ImGuiWindowFlags_NoResize | ImGuiWindowFlags_NoMove |
        ImGuiWindowFlags_NoCollapse | ImGuiWindowFlags_NoBringToFrontOnFocus |
        ImGuiWindowFlags_NoNavFocus | ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse;

    const float dpi = current_dpi_scale();
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(std::round(6.0f * dpi), std::round(4.0f * dpi)));
    ImGui::Begin("##CASS_WORKSTATION_HOST", nullptr, host_flags);
    ImGui::PopStyleVar();

    render_quick_toolbar();

    const float line_h = ImGui::GetTextLineHeight();
    const float frame_h = ImGui::GetFrameHeight();
    const float avail_h = std::max(200.0f, ImGui::GetContentRegionAvail().y);
    const float status_h = std::ceil(line_h + 10.0f * dpi);
    const float min_console_h = std::ceil(frame_h + line_h * 2.2f + 18.0f * dpi);
    const float desired_console_h = std::max(std::round(100.0f * dpi),
                                             std::ceil(frame_h + line_h * 3.4f + 24.0f * dpi));
    const float console_h = std::clamp(desired_console_h, min_console_h, std::max(min_console_h, avail_h * 0.26f));
    const float gap_h = ImGui::GetStyle().ItemSpacing.y * 2.0f + 2.0f;
    const float mid_h = std::max(140.0f, avail_h - console_h - status_h - gap_h);

    const float avail_w = std::max(400.0f, ImGui::GetContentRegionAvail().x);
    const float spacing_x = ImGui::GetStyle().ItemSpacing.x;
    const float total_sp = show_screen_menu_ ? spacing_x * 2.0f : spacing_x;
    float left_w = show_screen_menu_ ? std::round(172.0f * dpi) : 0.0f;
    float right_w = std::clamp(avail_w * 0.26f, 345.0f * dpi, 460.0f * dpi);
    const float min_center_w = std::min(320.0f * dpi, avail_w * 0.42f);
    if (left_w + right_w + min_center_w + total_sp > avail_w) {
        const float budget = std::max(200.0f, avail_w - min_center_w - total_sp);
        const float sum_lr = std::max(1.0f, left_w + right_w);
        left_w = show_screen_menu_ ? std::max(120.0f, std::floor(budget * (left_w / sum_lr))) : 0.0f;
        right_w = std::max(220.0f, std::floor(budget - left_w));
    }
    const float center_w = std::max(180.0f, avail_w - left_w - right_w - total_sp);

    if (show_screen_menu_) {
        render_left_screen_menu(left_w, mid_h);
        ImGui::SameLine();
    }

    render_center_viewport(center_w, mid_h);
    ImGui::SameLine();
    render_right_inspector(right_w, mid_h);

    render_command_console(console_h);
    render_status_bar(status_h);
    render_modals();

    ImGui::End();
}

void CassApp::render_menu_bar() {
    if (!ImGui::BeginMainMenuBar()) return;

    const bool busy = is_async_busy();
    const bool has_pts = !project_.points.empty();
    const bool can_tin = !busy && finite_point_count_ >= 3;
    const bool can_calc = can_tin && !has_degenerate_boundary() &&
                          (project_.settings.design_mode != DesignMode::Compare ||
                           count_finite_points(project_.compare_points) >= 3);
    const bool has_res = result_.has_value();
    const bool has_sec = has_res && result_->sections && !result_->sections->stations.empty();

    if (ImGui::BeginMenu("文件(F)")) {
        if (ImGui::MenuItem("打开工程 (.tinproj.json)...", "Ctrl+O", false, !busy)) action_open_project();
        if (ImGui::MenuItem(is_dirty() ? "保存工程 *" : "保存工程", "Ctrl+S", false, !busy)) action_save_project(false);
        if (ImGui::MenuItem("工程另存为...", nullptr, false, !busy)) action_save_project(true);
        ImGui::Separator();
        if (ImGui::MenuItem("导入 LandXML 1.2 BIM 曲面 (.xml)...", nullptr, false, !busy)) action_import_landxml();
        if (ImGui::MenuItem("导入 Esri ASCII DEM 高程栅格 (.asc)...", nullptr, false, !busy)) action_import_dem_asc();
        if (busy) {
            ImGui::Separator();
            if (ImGui::MenuItem("取消当前后台任务", "Esc")) cancel_async_tasks();
        }
        ImGui::Separator();
        if (ImGui::MenuItem("退出工作站", "Alt+F4")) {
#ifdef _WIN32
            if (hwnd_) PostMessageW(hwnd_, WM_CLOSE, 0, 0);
#elif defined(__APPLE__)
            macos_terminate_app();
#endif
        }
        ImGui::EndMenu();
    }

    if (ImGui::BeginMenu("数据(D)")) {
        if (ImGui::MenuItem("导入高程测点 (.xlsx/.csv/.dat/.las)...", nullptr, false, !busy)) action_import_points();
        if (ImGui::MenuItem("导入对比期测点（两期土方）...", nullptr, false, !busy)) action_import_compare();
        if (ImGui::MenuItem("检查测点质量与重号")) set_inspector_tab(1);
        ImGui::Separator();
        if (ImGui::MenuItem("撤销编辑", "Ctrl+Z", false, !busy && !undo_stack_.empty())) undo();
        if (ImGui::MenuItem("重做编辑", "Ctrl+Y", false, !busy && !redo_stack_.empty())) redo();
        ImGui::EndMenu();
    }

    if (ImGui::BeginMenu("工程应用(E)")) {
        if (ImGui::MenuItem("执行 TIN 土方算量", "F5", false, can_calc)) run_calculation();
        if (ImGui::MenuItem("求解零平衡设计标高 H0", nullptr, false, can_tin && !has_degenerate_boundary())) solve_balance_h0();
        ImGui::Separator();
        bool grid_on = project_.settings.grid_enabled;
        if (ImGui::MenuItem("方格网法同步校核", nullptr, &grid_on, !busy)) {
            enable_grid_check(grid_on, project_.settings.grid_spacing);
            if (result_ && can_calc) run_calculation();
        }
        bool cont_on = project_.settings.contours_enabled;
        if (ImGui::MenuItem("自动追踪等高线", nullptr, &cont_on, !busy)) {
            enable_contours(cont_on, project_.settings.contour_interval);
            if (result_ && can_calc) run_calculation();
        }
        if (ImGui::MenuItem("生成水平中线纵断面", nullptr, false, can_tin)) {
            generate_quick_profile(true);
            set_inspector_tab(3);
        }
        ImGui::EndMenu();
    }

    if (ImGui::BeginMenu("边界与特征(B)")) {
        if (ImGui::MenuItem("生成外接矩形边界", nullptr, false, can_tin)) generate_rect_boundary();
        if (ImGui::MenuItem("自动提取凹轮廓边界", nullptr, false, can_tin)) generate_auto_outline();
        if (ImGui::MenuItem("导入计算边界 (.dxf/.csv/.dat)...", nullptr, false, !busy)) action_import_boundary();
        if (ImGui::MenuItem("导入特征线 (.dxf)...", nullptr, false, !busy)) action_import_breaklines_dxf();
        ImGui::Separator();
        if (ImGui::MenuItem("在图形区手绘边界", nullptr, false, !busy)) { canvas_.clear_draft(); canvas_.tool = CadToolMode::DrawBoundary; }
        if (ImGui::MenuItem("在图形区手绘挖空岛屿", nullptr, false, !busy)) { canvas_.clear_draft(); canvas_.tool = CadToolMode::DrawHole; }
        if (ImGui::MenuItem("在图形区手绘特征线", nullptr, false, !busy)) { canvas_.clear_draft(); canvas_.tool = CadToolMode::DrawBreakline; }
        if (ImGui::MenuItem("清除计算边界", nullptr, false, !busy && !project_.boundary.empty())) clear_boundary();
        ImGui::EndMenu();
    }

    if (ImGui::BeginMenu("视图(V)")) {
        if (ImGui::MenuItem("全图居中显示 (ZE)", nullptr, false, has_pts || !project_.boundary.empty())) zoom_extents();
        if (ImGui::MenuItem("CAD 深色模型空间 (#0F141B)", nullptr, canvas_.dark_mode)) set_dark_mode(true);
        if (ImGui::MenuItem("CAD 白底出图布局 (#EBF0F6)", nullptr, !canvas_.dark_mode)) set_dark_mode(false);
        ImGui::Separator();
        ImGui::MenuItem("显示南方CASS屏幕菜单", nullptr, &show_screen_menu_);
        ImGui::MenuItem("显示顶部汇总KPI卡片", nullptr, &show_kpi_strip_);
        ImGui::MenuItem("对象捕捉 (OSNAP)", nullptr, &canvas_.osnap_enabled);
        ImGui::EndMenu();
    }

    if (ImGui::BeginMenu("成果输出(O)")) {
        if (ImGui::MenuItem("导出 AutoCAD R12 DXF 成果图...", nullptr, false, !busy && has_res)) action_export_dxf();
        if (ImGui::MenuItem("导出方量汇总表 (CSV)...", nullptr, false, !busy && has_res)) action_export_summary_csv();
        if (ImGui::MenuItem("导出逐三角形明细 (CSV)...", nullptr, false, !busy && has_res)) action_export_detail_csv();
        if (ImGui::MenuItem("导出工程计算报告 (TXT)...", nullptr, false, !busy && has_res)) action_export_report_txt();
        if (ImGui::MenuItem("导出平行断面汇总表 (CSV)...", nullptr, false, !busy && has_sec)) action_export_sections_csv();
        if (ImGui::MenuItem("导出横断面矢量图集 (.svg)...", nullptr, false, !busy && has_sec)) action_export_sections_svg();
        if (ImGui::MenuItem("导出南方CASS 坐标点文件 (.dat)...", nullptr, false, !busy && has_pts)) action_export_cass_dat();
        ImGui::Separator();
        if (ImGui::MenuItem("导出 AI 智能决策报告 (HTML)...", nullptr, false, !busy && (has_pts || has_res))) action_export_ai_report_html();
        if (ImGui::MenuItem("导出补测推荐点表 (CSV)...", nullptr, false, !busy && uncertainty_report_ && !uncertainty_report_->recommendations.empty())) action_export_survey_rec_csv();
        if (ImGui::MenuItem("导出 AI 专题图层 (DXF)...", nullptr, false, !busy && (has_res || health_report_ || uncertainty_report_ || haul_result_ || slope_result_))) action_export_ai_dxf();
        if (ImGui::MenuItem("导出工程量清单报价表 (BOQ CSV)...", nullptr, false, !busy && (has_res || can_calc))) action_export_boq_csv();
        if (ImGui::MenuItem("导出多目标 Pareto 方案对比 (CSV)...", nullptr, false, !busy && (pareto_result_ || can_tin))) action_export_pareto_csv();
        if (ImGui::MenuItem("导出廊道桩号土方表 (CSV)...", nullptr, false, !busy && (corridor_result_ || can_tin))) action_export_corridor_csv();
        if (ImGui::MenuItem("导出 GIS GeoJSON 矢量 (.geojson)...", nullptr, false, !busy && (has_pts || !project_.boundary.empty() || has_res))) action_export_geojson();
        ImGui::Separator();
        if (ImGui::MenuItem("导出 LandXML 1.2 BIM 地形 (.xml)...", nullptr, false, !busy && (has_res || can_calc))) action_export_landxml();
        if (ImGui::MenuItem("导出 Wavefront OBJ 三维曲面 (.obj)...", nullptr, false, !busy && (has_res || can_calc))) action_export_obj();
        if (ImGui::MenuItem("导出 Binary STL 3D打印实体 (.stl)...", nullptr, false, !busy && (has_res || can_calc))) action_export_stl();
        if (ImGui::MenuItem("导出 Binary glTF 2.0 数字孪生模型 (.glb)...", nullptr, false, !busy && (has_res || can_calc))) action_export_glb();
        if (ImGui::MenuItem("导出 Esri ASCII DEM 高程栅格 (.asc)...", nullptr, false, !busy && (has_res || can_calc))) action_export_dem_asc();
        if (ImGui::MenuItem("导出施工现场放样清单 (.csv)...", nullptr, false, !busy && (stakeout_result_ || has_res || can_calc))) action_export_stakeout_csv();
        if (ImGui::MenuItem("导出市政管沟土方表 (.csv)...", nullptr, false, !busy && (trench_result_ || finite_point_count_ >= 4))) action_export_trench_csv();
        if (ImGui::MenuItem("导出分期施工计划表 (.csv)...", nullptr, false, !busy && (phasing_result_ || has_res || can_calc))) action_export_phasing_csv();
        if (ImGui::MenuItem("导出论文出版级矢量图 (.svg)...", nullptr, false, !busy && (has_res || can_calc))) action_export_publication_svg();
        ImGui::EndMenu();
    }

    if (ImGui::BeginMenu("示例场景(S)")) {
        ImGui::BeginDisabled(busy);
        if (ImGui::MenuItem("1. 波浪平场示范区 (含径流与方格网)")) load_preset_scenario(0);
        if (ImGui::MenuItem("2. 45°陡坡山地多级台阶优化")) load_preset_scenario(1);
        if (ImGui::MenuItem("3. 含水塘禁区 A* 避障土方调配")) load_preset_scenario(2);
        if (ImGui::MenuItem("4. 丘陵道路线性廊道与 Bruckner 曲线")) load_preset_scenario(3);
        if (ImGui::MenuItem("5. 深基坑多级安全马道放坡开挖")) load_preset_scenario(4);
        if (ImGui::MenuItem("6. 盆地洪水淹没演进与分期 S 曲线")) load_preset_scenario(5);
        if (ImGui::MenuItem("7. 市政管沟与地质钻孔 IDW 爆破综合体")) load_preset_scenario(6);
        ImGui::EndDisabled();
        ImGui::EndMenu();
    }

    if (ImGui::BeginMenu("帮助(H)")) {
        if (ImGui::MenuItem("CAD 命令与快捷键速查")) show_help_modal_ = true;
        if (ImGui::MenuItem("关于 TIN 土方自动算量工作站")) show_about_modal_ = true;
        ImGui::EndMenu();
    }

    ImGui::EndMainMenuBar();
}

void CassApp::render_quick_toolbar() {
    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    const float dpi = current_dpi_scale();
    const bool busy = is_async_busy();
    const bool has_pts = !project_.points.empty();
    const bool can_tin = !busy && finite_point_count_ >= 3;
    std::string bnd_err;
    const bool bad_bnd = has_degenerate_boundary(&bnd_err);
    const bool can_calc = can_tin && !bad_bnd &&
                          (project_.settings.design_mode != DesignMode::Compare ||
                           count_finite_points(project_.compare_points) >= 3);
    const ImVec4 primary_bg = canvas_.dark_mode ? pal.accent_active : pal.accent;
    const ImVec4 primary_hov = canvas_.dark_mode ? rgba(0x3B, 0x82, 0xF6) : pal.accent_hover;
    const ImVec4 primary_act = canvas_.dark_mode ? rgba(0x1D, 0x4E, 0xD8) : pal.accent_active;

    const float pad_x = std::round(8.0f * dpi);
    const float pad_y = std::round(4.0f * dpi);
    const float fp_x = std::round(8.0f * dpi);
    const float fp_y = std::round(3.0f * dpi);
    const float tb_h = std::ceil(ImGui::GetTextLineHeight() + fp_y * 2.0f + pad_y * 2.0f + 4.0f);

    ImGui::PushStyleColor(ImGuiCol_ChildBg, pal.surface_elevated);
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(pad_x, pad_y));
    ImGui::BeginChild("##quick_toolbar", ImVec2(0.0f, tb_h), ImGuiChildFlags_Borders,
                      ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse);

    ImGui::PushStyleVar(ImGuiStyleVar_FramePadding, ImVec2(fp_x, fp_y));
    ImGui::PushStyleVar(ImGuiStyleVar_ItemSpacing, ImVec2(std::round(5.0f * dpi), std::round(4.0f * dpi)));

    ImGui::BeginDisabled(busy);
    if (ImGui::Button("打开工程")) action_open_project();
    cad_tooltip(busy ? "后台任务执行中，暂时锁定工程切换" : "打开已保存的 .tinproj.json 工程文件 (Ctrl+O)");
    ImGui::SameLine();
    if (ImGui::Button(is_dirty() ? "保存工程*" : "保存工程")) action_save_project(false);
    cad_tooltip(is_dirty() ? "当前工程存在未保存修改，点击立即原子保存 (Ctrl+S)" : "工程修改已保存 (Ctrl+S)");
    ImGui::SameLine();
    if (ImGui::Button("导入测点")) action_import_points();
    cad_tooltip(busy ? "后台导入执行中，请稍候或点击取消" : "导入高程测点文件 (.xlsx/.csv/.txt/.dat/.las)");
    ImGui::EndDisabled();
    ImGui::SameLine();
    ImGui::TextDisabled("|");
    ImGui::SameLine();

    ImGui::BeginDisabled(!can_tin);
    if (ImGui::Button("矩形边界")) generate_rect_boundary();
    cad_tooltip(can_tin ? "按测点最小/最大外接包络生成矩形计算边界" : "需先导入至少 3 个有效测点");
    ImGui::SameLine();
    if (ImGui::Button("自动轮廓")) generate_auto_outline();
    cad_tooltip(can_tin ? "自动提取贴合测点边缘的凹凸外轮廓边界" : "需先导入至少 3 个有效测点");
    ImGui::EndDisabled();
    ImGui::SameLine();
    ImGui::TextDisabled("|");
    ImGui::SameLine();

    auto tool_btn = [&](const char* label, CadToolMode mode, const char* tip) {
        bool active = (canvas_.tool == mode);
        ImGui::BeginDisabled(busy);
        if (active) {
            if (colored_button(label, primary_bg, primary_hov, primary_act)) {
                canvas_.tool = CadToolMode::Select;
            }
        } else if (ImGui::Button(label)) {
            canvas_.clear_draft();
            canvas_.tool = mode;
            status_text_ = std::string("已切换到工具: ") + tool_name_cn(mode);
        }
        ImGui::EndDisabled();
        cad_tooltip(tip);
    };

    tool_btn("选择", CadToolMode::Select, "选择三角形/平移缩放视图（双击复位全图）");
    ImGui::SameLine();
    tool_btn("框选", CadToolMode::BoxQuery, "按住左键拖拽矩形框，实时统计框内面积/挖方/填方/高差");
    ImGui::SameLine();
    tool_btn("点查", CadToolMode::QueryPoint, "左键在图上任意点放置实测高程与挖填高差标注图钉");
    ImGui::SameLine();
    tool_btn("绘边界", CadToolMode::DrawBoundary, "在画布上逐点左键绘制计算边界多边形");
    ImGui::SameLine();
    tool_btn("绘挖空", CadToolMode::DrawHole, "绘制不参与算量的岛屿/水塘/建筑挖空区");
    ImGui::SameLine();
    tool_btn("特征线", CadToolMode::DrawBreakline, "绘制坎脚、路脊等强制约束三角网边界线");
    ImGui::SameLine();
    tool_btn("切断面", CadToolMode::PickProfile, "依次点击起点 A 与终点 A' 生成纵断面图");
    ImGui::SameLine();
    tool_btn("测距", CadToolMode::MeasureDist, "交互量测水平距离、两点高差与坡度");
    ImGui::SameLine();
    tool_btn("测面积", CadToolMode::MeasureArea, "围合多边形实时统计面积、周长与圈内土方");

    if (!canvas_.draft_points().empty() && !busy) {
        ImGui::SameLine();
        if (colored_button("确认闭合", pal.success, rgba(0x34, 0xD3, 0x99), rgba(0x15, 0x80, 0x3D))) {
            CadCanvasCallbacks cbs;
            cbs.on_draft_committed = [this](const std::vector<XY>& pts, CadToolMode t) {
                handle_draft_committed(pts, t);
            };
            canvas_.commit_draft(cbs);
        }
        ImGui::SameLine();
        if (ImGui::Button("取消草稿")) {
            canvas_.clear_draft();
            status_text_ = "已取消绘制草稿";
        }
    }

    ImGui::SameLine();
    ImGui::TextDisabled("|");
    ImGui::SameLine();

    ImGui::BeginDisabled(!can_calc);
    if (colored_button("开始计算 (F5)", primary_bg, primary_hov, primary_act)) {
        run_calculation();
    }
    ImGui::EndDisabled();
    cad_tooltip(can_calc ? "执行 Delaunay 三角构网、方格网校核、等高线追踪与挖填方量汇总"
                         : (bad_bnd ? bnd_err.c_str() : "请先导入至少 3 个有效测点（两期对比模式需同时导入对比期测点）"));
    ImGui::SameLine();
    ImGui::BeginDisabled(!(can_tin && !bad_bnd));
    if (ImGui::Button("平衡H0")) {
        solve_balance_h0();
    }
    ImGui::EndDisabled();
    cad_tooltip((can_tin && !bad_bnd) ? "自动搜索使净土方量 (挖方-填方) 趋近于零的最佳设计标高 H0"
                                      : "需至少 3 个有效测点且边界非退化");
    ImGui::SameLine();
    const bool can_ai = !busy && finite_point_count_ >= 4 && !bad_bnd;
    ImGui::BeginDisabled(!can_ai);
    if (ImGui::Button("全流程诊断")) {
        run_ai_full_workflow_action();
    }
    ImGui::EndDisabled();
    cad_tooltip(can_ai ? "一键执行测点粗差体检、费用联合优化与高价值补测点推荐"
                       : "一键全流程诊断需至少 4 个有效测点");
    ImGui::SameLine();
    ImGui::BeginDisabled(!has_pts && project_.boundary.empty());
    if (ImGui::Button("ZE全图")) zoom_extents();
    ImGui::EndDisabled();
    cad_tooltip("缩放并居中显示全部测点与边界");
    ImGui::SameLine();
    if (show_3d_view_) {
        if (colored_button("2D平面", primary_bg, primary_hov, primary_act)) {
            set_3d_view(false);
        }
    } else {
        ImGui::BeginDisabled(!has_pts);
        if (ImGui::Button("3D地形")) {
            set_3d_view(true);
        }
        ImGui::EndDisabled();
    }
    cad_tooltip("在 2D 南方CASS平面图与 3D 立体三维地形视口之间切换");
    ImGui::SameLine();
    if (ImGui::Button(canvas_.dark_mode ? "日光亮色" : "深海暗色")) {
        set_dark_mode(!canvas_.dark_mode);
    }
    cad_tooltip("在 Deep Slate 暗色与 Daylight Studio 高对比亮色工程主题间一键切换");
    ImGui::SameLine();
    if (ImGui::Button(show_screen_menu_ ? "隐藏流程" : "流程导航")) {
        show_screen_menu_ = !show_screen_menu_;
    }

    if (busy) {
        ImGui::SameLine();
        if (colored_button("取消后台任务", pal.cut, rgba(0xEF, 0x44, 0x44), rgba(0x99, 0x1B, 0x1B))) {
            cancel_async_tasks();
        }
        cad_tooltip("安全中止当前后台导入/算量，保持原工程完整不变 (Esc)");
    }

    // 右侧项目名输入框
    float right_rem = ImGui::GetContentRegionAvail().x;
    if (right_rem > 170.0f * dpi) {
        ImGui::SameLine();
        ImGui::TextDisabled("项目:");
        ImGui::SameLine();
        ImGui::SetNextItemWidth(std::min(210.0f * dpi, std::max(80.0f * dpi, right_rem - 62.0f * dpi)));
        ImGui::BeginDisabled(busy);
        if (ImGui::InputText("##proj_name_tb", proj_name_buf_, sizeof(proj_name_buf_))) {
            project_.project_name = proj_name_buf_;
            mark_dirty(false);
        }
        ImGui::EndDisabled();
    }

    ImGui::PopStyleVar(2);
    ImGui::EndChild();
    ImGui::PopStyleVar();
    ImGui::PopStyleColor();
}

void CassApp::render_left_screen_menu(float width, float height) {
    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    const float dpi = current_dpi_scale();
    const bool busy = is_async_busy();
    const bool has_pts = !project_.points.empty();
    const bool can_tin = !busy && finite_point_count_ >= 3;
    std::string bnd_err;
    const bool bad_bnd = has_degenerate_boundary(&bnd_err);
    const bool can_calc = can_tin && !bad_bnd &&
                          (project_.settings.design_mode != DesignMode::Compare ||
                           count_finite_points(project_.compare_points) >= 3);
    const bool has_res = result_.has_value();
    const ImVec4 primary_bg = canvas_.dark_mode ? pal.accent_active : pal.accent;
    const ImVec4 primary_hov = canvas_.dark_mode ? rgba(0x3B, 0x82, 0xF6) : pal.accent_hover;
    const ImVec4 primary_act = canvas_.dark_mode ? rgba(0x1D, 0x4E, 0xD8) : pal.accent_active;

    ImGui::PushStyleColor(ImGuiCol_ChildBg, pal.surface_bg);
    ImGui::BeginChild("##screen_menu", ImVec2(width, height), ImGuiChildFlags_Borders);

    // 顶部品牌标识条（高 DPI 自适应高度 + 文本防截断裁剪）
    ImDrawList* dl = ImGui::GetWindowDrawList();
    ImVec2 p = ImGui::GetCursorScreenPos();
    const float line_h = ImGui::GetTextLineHeight();
    const float hdr_pad_y = std::round(5.0f * dpi);
    const float hdr_h = std::ceil(line_h + hdr_pad_y * 2.0f);
    float cw = std::max(40.0f, ImGui::GetContentRegionAvail().x);
    dl->AddRectFilled(p, ImVec2(p.x + cw, p.y + hdr_h), pal.surface_elevated_u32, 5.0f);
    dl->AddRect(p, ImVec2(p.x + cw, p.y + hdr_h), pal.border_u32, 5.0f);
    dl->AddRectFilled(ImVec2(p.x + 1.0f, p.y + 2.0f), ImVec2(p.x + 4.0f, p.y + hdr_h - 2.0f), pal.accent_u32, 1.5f);
    dl->PushClipRect(ImVec2(p.x + 8.0f * dpi, p.y), ImVec2(p.x + cw - 4.0f * dpi, p.y + hdr_h), true);
    dl->AddText(ImVec2(p.x + 10.0f * dpi, p.y + hdr_pad_y), pal.text_primary_u32, "4步工程流程导航");
    dl->PopClipRect();
    ImGui::Dummy(ImVec2(cw, hdr_h + 4.0f * dpi));

    // 结构化 4 步工程流程条：1 导入 -> 2 边界 -> 3 算量 -> 4 校核交付
    const bool step_done[4] = {
        !project_.points.empty(),
        !project_.boundary.empty() && !bad_bnd,
        result_.has_value() && !result_stale_,
        uncertainty_report_.has_value() || (result_.has_value() && result_->sections.has_value())
    };
    int active_step = 3;
    for (int s = 0; s < 4; ++s) {
        if (!step_done[s]) {
            active_step = s;
            break;
        }
    }
    const char* step_titles[4] = {"1 导入", "2 边界", "3 算量", "4 校核交付"};
    std::string step_subs[4] = {
        step_done[0] ? (std::to_string(project_.points.size()) + " 点") : "待导入测点",
        bad_bnd ? "边界退化" : (step_done[1] ? (std::to_string(project_.boundary.size()) + " 顶点") : "自动/手绘"),
        step_done[2] ? (std::to_string(result_->triangle_count) + " 面") : (result_stale_ ? "待重算(F5)" : "F5 构网算量"),
        step_done[3] ? "已校核就绪" : "诊断与导出"
    };
    const char* step_tips[4] = {
        "步骤 1：切换至「测点」页检查或导入高程测点数据",
        "步骤 2：切换至「边界」页划定计算边界、挖空岛屿与特征线",
        "步骤 3：切换至「参数」页设置设计标高并执行 TIN 算量 (F5)",
        "步骤 4：切换至「方案优化」页执行不确定度核验、薄层判别与交付报告导出"
    };

    const float step_pad_y = std::round(3.0f * dpi);
    const float step_h = std::ceil(line_h * 2.0f + step_pad_y * 2.0f + 3.0f * dpi);
    const float dot_r = 4.5f * dpi;
    const float dot_x_off = 14.0f * dpi;
    const float txt_x_off = 25.0f * dpi;
    float prev_dot_y = 0.0f;
    for (int s = 0; s < 4; ++s) {
        ImVec2 sp = ImGui::GetCursorScreenPos();
        std::string sid = "##wf_step_" + std::to_string(s);
        const bool clicked = ImGui::InvisibleButton(sid.c_str(), ImVec2(cw, step_h));
        const bool hov = ImGui::IsItemHovered();
        const bool is_cur = (s == active_step);
        const ImU32 row_bg = is_cur
                                 ? (canvas_.dark_mode ? col32(0x1E, 0x2F, 0x47, 230) : col32(0xDB, 0xE8, 0xFC, 235))
                                 : (hov ? pal.surface_elevated_u32
                                        : (canvas_.dark_mode ? col32(0x17, 0x1E, 0x29, 220) : col32(0xF8, 0xFA, 0xFC, 240)));
        dl->AddRectFilled(sp, ImVec2(sp.x + cw, sp.y + step_h), row_bg, 5.0f);
        dl->AddRect(sp, ImVec2(sp.x + cw, sp.y + step_h), is_cur ? pal.accent_u32 : pal.border_u32, 5.0f);
        if (is_cur) {
            dl->AddRectFilled(ImVec2(sp.x + 1.0f, sp.y + 3.0f),
                              ImVec2(sp.x + 4.0f, sp.y + step_h - 3.0f), pal.accent_u32, 1.5f);
        }
        // 步骤状态点与精确 DPI 自适应连接竖线
        const ImVec2 dot_c(sp.x + dot_x_off, sp.y + step_h * 0.5f);
        if (s > 0) {
            dl->AddLine(ImVec2(dot_c.x, prev_dot_y + dot_r + 1.5f),
                        ImVec2(dot_c.x, dot_c.y - dot_r - 1.5f),
                        step_done[s - 1] ? pal.success_u32 : pal.border_u32, 1.6f);
        }
        prev_dot_y = dot_c.y;
        if (step_done[s]) {
            dl->AddCircleFilled(dot_c, dot_r, pal.success_u32, 16);
            dl->AddCircle(dot_c, dot_r, pal.text_primary_u32, 16, 0.8f);
        } else if (is_cur) {
            dl->AddCircleFilled(dot_c, dot_r, pal.accent_u32, 16);
        } else {
            dl->AddCircle(dot_c, dot_r * 0.9f, pal.text_secondary_u32, 16, 1.4f);
        }
        dl->PushClipRect(ImVec2(sp.x + txt_x_off - 2.0f, sp.y), ImVec2(sp.x + cw - 4.0f * dpi, sp.y + step_h), true);
        dl->AddText(ImVec2(sp.x + txt_x_off, sp.y + step_pad_y),
                    is_cur ? pal.accent_u32 : pal.text_primary_u32, step_titles[s]);
        const ImU32 sub_col = (s == 1 && bad_bnd) ? pal.cut_u32
                                                  : (step_done[s] ? pal.success_u32 : pal.text_secondary_u32);
        dl->AddText(ImVec2(sp.x + txt_x_off, sp.y + step_pad_y + line_h + 1.0f * dpi),
                    sub_col, step_subs[s].c_str());
        dl->PopClipRect();
        cad_tooltip(step_tips[s]);

        if (clicked && !busy) {
            if (s == 0) {
                set_inspector_tab(1);
                if (project_.points.empty()) action_import_points();
            } else if (s == 1) {
                set_inspector_tab(4);
            } else if (s == 2) {
                set_inspector_tab(0);
                if (can_calc && (!result_ || result_stale_)) run_calculation();
            } else {
                set_inspector_tab(6);
            }
        }
    }
    ImGui::Spacing();

    const float bw = -1.0f;

    draw_section_bar("文件与数据");
    ImGui::BeginDisabled(busy);
    if (ImGui::Button("导入高程测点", ImVec2(bw, 0))) action_import_points();
    cad_tooltip("导入 Excel (.xlsx)、CSV、TXT、CASS .dat 或 LAS 点云高程数据");
    if (ImGui::Button("导入对比期数据", ImVec2(bw, 0))) action_import_compare();
    cad_tooltip("导入第二期开挖/回填地形，按两期曲面差值计算精准方量");
    if (ImGui::Button("打开 TIN 工程", ImVec2(bw, 0))) action_open_project();
    cad_tooltip("打开保存的 .tinproj.json 工程文件");
    if (ImGui::Button(is_dirty() ? "保存工程 (.json) *" : "保存工程 (.json)", ImVec2(bw, 0))) action_save_project(false);
    cad_tooltip("原子保存当前测点、边界、设计标高与参数配置");
    ImGui::EndDisabled();

    ImGui::Spacing();
    draw_section_bar("边界与特征");
    ImGui::BeginDisabled(!can_tin);
    if (ImGui::Button("外接矩形边界", ImVec2(bw, 0))) generate_rect_boundary();
    cad_tooltip(can_tin ? "按当前所有测点的最小/最大 X、Y 外接包络自动闭合矩形边界" : "请先导入至少 3 个有效测点");
    if (ImGui::Button("自动轮廓边界", ImVec2(bw, 0))) generate_auto_outline();
    cad_tooltip(can_tin ? "使用 Alpha-Shape 自动提取贴合测点边缘的凹凸外轮廓" : "请先导入至少 3 个有效测点");
    ImGui::EndDisabled();
    ImGui::BeginDisabled(busy);
    if (ImGui::Button("手绘边界区域", ImVec2(bw, 0))) { canvas_.clear_draft(); canvas_.tool = CadToolMode::DrawBoundary; }
    cad_tooltip("在图形区依次左键点击绘出任意计算范围多边形");
    if (ImGui::Button("手绘挖空岛屿", ImVec2(bw, 0))) { canvas_.clear_draft(); canvas_.tool = CadToolMode::DrawHole; }
    cad_tooltip("绘出建筑物/水塘/保护区等禁区挖空岛屿");
    if (ImGui::Button("绘制地形特征线", ImVec2(bw, 0))) { canvas_.clear_draft(); canvas_.tool = CadToolMode::DrawBreakline; }
    cad_tooltip("添加坎脚、挡墙线等强制约束三角网断线");
    if (ImGui::Button("导入 DXF 特征线", ImVec2(bw, 0))) action_import_breaklines_dxf();
    cad_tooltip("从 AutoCAD DXF 图层读取多段线作为算量边界或特征线");
    ImGui::EndDisabled();

    ImGui::Spacing();
    draw_section_bar("方量与分析");
    ImGui::BeginDisabled(!can_calc);
    if (colored_button("构网与土方算量", primary_bg, primary_hov, primary_act, ImVec2(bw, 0))) {
        run_calculation();
    }
    ImGui::EndDisabled();
    cad_tooltip(can_calc ? "核心 TIN 算量引擎 (快捷键 F5)" : (bad_bnd ? bnd_err.c_str() : "请先导入至少 3 个有效测点"));
    ImGui::BeginDisabled(!(can_tin && !bad_bnd));
    if (ImGui::Button("求解平衡标高 H0", ImVec2(bw, 0))) solve_balance_h0();
    cad_tooltip("数值二分查找使总挖方量 = 总填方量的理想平场高程");
    ImGui::EndDisabled();
    ImGui::BeginDisabled(!can_calc);
    if (ImGui::Button("方格网法同步校核", ImVec2(bw, 0))) {
        enable_grid_check(true, project_.settings.grid_spacing);
        run_calculation();
    }
    cad_tooltip("按设定网格间距输出方格网角点高差及每小块挖填方量");
    if (ImGui::Button("自动追踪等高线", ImVec2(bw, 0))) {
        enable_contours(true, project_.settings.contour_interval);
        run_calculation();
    }
    cad_tooltip("按等高距追踪首曲线与计曲线并标注高程");
    if (ImGui::Button("地表径流汇水分析", ImVec2(bw, 0))) {
        run_runoff_action();
        set_inspector_tab(5);
    }
    cad_tooltip("计算自然坡面最速汇水流向矢与低洼积水汇点");
    ImGui::EndDisabled();
    ImGui::BeginDisabled(!can_tin);
    if (ImGui::Button("交互拾取纵断面", ImVec2(bw, 0))) {
        canvas_.clear_draft();
        canvas_.tool = CadToolMode::PickProfile;
        set_inspector_tab(3);
    }
    cad_tooltip("图上拾取 A-A' 剖切线查看原地面/设计标高对比纵断面");
    if (ImGui::Button("水平中线纵断面", ImVec2(bw, 0))) {
        generate_quick_profile(true);
        set_inspector_tab(3);
    }
    ImGui::EndDisabled();

    ImGui::Spacing();
    draw_section_bar("图形与输出");
    ImGui::BeginDisabled(busy || !has_res);
    if (ImGui::Button("导出 R12 DXF 图", ImVec2(bw, 0))) action_export_dxf();
    cad_tooltip(has_res ? "导出 AutoCAD R12 DXF 成果图" : "请先执行 TIN 土方算量");
    ImGui::EndDisabled();
    ImGui::BeginDisabled(busy || (!has_pts && !has_res));
    if (ImGui::Button("导出离线 3D 报告", ImVec2(bw, 0))) action_export_ai_report_html();
    cad_tooltip((has_pts || has_res) ? "导出离线交互式 3D HTML 工程决策报告" : "请先导入测点或执行算量");
    ImGui::EndDisabled();
    ImGui::BeginDisabled(busy || !has_pts);
    if (ImGui::Button("导出 CASS DAT 点", ImVec2(bw, 0))) action_export_cass_dat();
    cad_tooltip(has_pts ? "导出南方 CASS .dat 坐标点文件" : "当前无测点数据");
    ImGui::EndDisabled();
    ImGui::BeginDisabled(busy || !has_res);
    if (ImGui::Button("导出汇总表 CSV", ImVec2(bw, 0))) action_export_summary_csv();
    if (ImGui::Button("导出三角形明细", ImVec2(bw, 0))) action_export_detail_csv();
    if (ImGui::Button("导出工程报告 TXT", ImVec2(bw, 0))) action_export_report_txt();
    ImGui::EndDisabled();

    ImGui::EndChild();
    ImGui::PopStyleColor();
}

void CassApp::render_kpi_strip() {
    if (!show_kpi_strip_) return;

    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    const float dpi = current_dpi_scale();
    const bool has_res = result_.has_value();
    const double cut_v = has_res ? result_->total_cut : 0.0;
    const double fill_v = has_res ? result_->total_fill : 0.0;
    const double net_v = has_res ? result_->net_volume : 0.0;
    const double area_v = has_res ? result_->computed_area : 0.0;

    // 探测薄层零线整流判别状态（C++20 requires 安全解耦，支持从 jacobian_report_ 或 uncertainty_report_ 同步读取）
    bool has_tl = false;
    bool tl_safe = true;
    double tl_hbar = 0.0;
    double tl_eta = 0.0;
    double tl_ff = 0.0;
    double tl_ef = 0.0;
    double tl_loc = 0.0;
    auto probe_tl = [&]<typename R>(const R& rep) {
        if constexpr (requires(const R& r) {
            r.analytical_false_fill_m3;
            r.analytical_expected_fill_m3;
            r.thin_layer_mean_depth_m;
            r.thin_layer_local_sigma_ratio;
            r.thin_layer_eta;
            r.thin_layer_safe;
        }) {
            const double hb = std::isfinite(rep.thin_layer_mean_depth_m) ? rep.thin_layer_mean_depth_m : 0.0;
            const double ff = std::isfinite(rep.analytical_false_fill_m3) ? std::max(0.0, rep.analytical_false_fill_m3) : 0.0;
            const double ef = std::isfinite(rep.analytical_expected_fill_m3) ? std::max(0.0, rep.analytical_expected_fill_m3) : 0.0;
            const double et = std::isfinite(rep.thin_layer_eta) ? rep.thin_layer_eta : 0.0;
            const double lr = std::isfinite(rep.thin_layer_local_sigma_ratio) ? rep.thin_layer_local_sigma_ratio : 0.0;
            if (hb > 0.0 || ff > 0.0 || et > 0.0 || lr > 0.0) {
                has_tl = true;
                tl_safe = rep.thin_layer_safe;
                tl_hbar = hb;
                tl_eta = et;
                tl_ff = ff;
                tl_ef = ef;
                tl_loc = lr;
            }
        } else {
            (void)rep;
        }
    };
    if (jacobian_report_) probe_tl(*jacobian_report_);
    if (!has_tl && uncertainty_report_) probe_tl(*uncertainty_report_);

    const float strip_w = ImGui::GetContentRegionAvail().x;
    const bool compact_cards = (strip_w < 820.0f * dpi);
    const float line_h = ImGui::GetTextLineHeight();
    const float kpi_h = fonts_.kpi ? fonts_.kpi->FontSize : line_h;
    const float card_pad_x = std::round(9.0f * dpi);
    const float card_pad_y = std::round(5.0f * dpi);
    const float card_h = std::max(std::round(66.0f * dpi),
                                  std::ceil(line_h * 2.0f + kpi_h + ImGui::GetStyle().ItemSpacing.y * 2.0f +
                                            card_pad_y * 2.0f + 5.0f * dpi));
    if (ImGui::BeginTable("##kpi_strip", 5, ImGuiTableFlags_SizingStretchSame)) {
        auto draw_card = [&](int idx, const char* title, const std::string& val_str,
                             const std::string& sub_str, ImU32 accent_col, ImVec4 val_col,
                             const char* hover_hint, bool clickable = false) -> bool {
            ImGui::TableSetColumnIndex(idx);
            ImGui::PushStyleColor(ImGuiCol_ChildBg, pal.surface_bg);
            ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(card_pad_x, card_pad_y));
            std::string cid = "##kpi_card_" + std::to_string(idx);
            ImGui::BeginChild(cid.c_str(), ImVec2(0.0f, card_h), ImGuiChildFlags_Borders,
                              ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse);

            ImDrawList* dl = ImGui::GetWindowDrawList();
            ImVec2 wp = ImGui::GetWindowPos();
            ImVec2 ws = ImGui::GetWindowSize();
            const bool card_hovered = ImGui::IsWindowHovered(ImGuiHoveredFlags_AllowWhenBlockedByPopup);
            if (card_hovered) {
                dl->AddRect(wp, ImVec2(wp.x + ws.x, wp.y + ws.y), accent_col, 6.0f, 0, 1.3f);
            }
            // 顶部 3px 工程语义强调条
            dl->AddRectFilled(ImVec2(wp.x + 1.0f, wp.y + 1.0f),
                              ImVec2(wp.x + ws.x - 1.0f, wp.y + 1.0f + std::round(3.0f * dpi)), accent_col, 3.0f);

            ImGui::SetCursorPosY(ImGui::GetCursorPosY() + std::round(2.0f * dpi));
            ImGui::TextColored(pal.text_secondary, "%s", title);
            const bool use_kpi_font = (fonts_.kpi != nullptr && ws.x >= 148.0f * dpi);
            if (use_kpi_font) ImGui::PushFont(fonts_.kpi);
            ImGui::TextColored(val_col, "%s", val_str.c_str());
            if (use_kpi_font) ImGui::PopFont();
            ImGui::TextColored(pal.text_secondary, "%s", sub_str.c_str());

            const bool clicked = clickable && card_hovered && ImGui::IsMouseClicked(ImGuiMouseButton_Left);
            ImGui::EndChild();
            ImGui::PopStyleVar();
            ImGui::PopStyleColor();
            if (card_hovered && hover_hint && hover_hint[0] != '\0') {
                ImGui::SetTooltip("%s", hover_hint);
            }
            return clicked;
        };

        std::string cut_tip = has_res
            ? ("总挖方: " + format_num(cut_v, 2) + " m³\n单位面积挖方强度: " +
               format_num(cut_v / std::max(area_v, 1.0), 3) + " m³/m²" +
               (depth_hist_ ? ("\n最大挖深: " + format_num(depth_hist_->max_cut_depth, 2) + " m") : ""))
            : "点击「开始计算 (F5)」生成总挖方量与深度极值";
        std::string fill_tip = has_res
            ? ("总填方: " + format_num(fill_v, 2) + " m³\n单位面积填方强度: " +
               format_num(fill_v / std::max(area_v, 1.0), 3) + " m³/m²" +
               (depth_hist_ ? ("\n最大填高: " + format_num(depth_hist_->max_fill_depth, 2) + " m") : ""))
            : "点击「开始计算 (F5)」生成总填方量与深度极值";
        std::string net_tip = has_res
            ? ("挖填净方 = 挖方 - 填方 = " + format_num(net_v, 2) + " m³\n挖填总动土方: " +
               format_num(cut_v + fill_v, 1) + " m³\n平均高差 = " +
               format_num(net_v / std::max(area_v, 1.0), 3) + " m")
            : "点击「平衡H0」可自动求解净方为零的平场设计标高";
        std::string area_tip = has_res
            ? ("有效面积: " + format_num(area_v, 2) + " m² (" + format_num(area_v / 10000.0, 3) + " 公顷)\n" +
               "实测点总数: " + std::to_string(project_.points.size()) + " 个\n" +
               "三角面总数: " + std::to_string(result_->triangle_count) + " 个 (混合 " +
               std::to_string(result_->mixed_triangle_count) + " / 裁剪 " +
               std::to_string(result_->clipped_triangle_count) + ")")
            : ("当前已加载测点 " + std::to_string(project_.points.size()) + " 个");

        ImGui::TableNextRow();
        draw_card(0, compact_cards ? "总挖方 (m³)" : "总挖方量 (Cut)",
                  has_res ? (format_num(cut_v, 2) + (compact_cards ? "" : " m³")) : "--",
                  has_res && !result_->soil_balance.factors.is_default()
                      ? ("松散 " + format_num(result_->soil_balance.cut_loose(), 1))
                      : "高差 Δh > 0",
                  pal.cut_u32, pal.cut, cut_tip.c_str());

        draw_card(1, compact_cards ? "总填方 (m³)" : "总填方量 (Fill)",
                  has_res ? (format_num(fill_v, 2) + (compact_cards ? "" : " m³")) : "--",
                  has_res && !result_->soil_balance.factors.is_default()
                      ? ("需土 " + format_num(result_->soil_balance.fill_natural(), 1))
                      : "高差 Δh < 0",
                  pal.fill_u32, pal.fill, fill_tip.c_str());

        const bool net_balanced = has_res && std::abs(net_v) < 1e-2;
        const char* net_tag = !has_res ? "等待计算" : (net_balanced ? "挖填平衡" : (net_v >= 0.0 ? "余土外运" : "缺土外借"));
        ImU32 net_accent = !has_res ? pal.border_u32
                         : (net_balanced ? pal.success_u32
                         : (net_v >= 0.0 ? pal.warning_u32 : pal.fill_u32));
        ImVec4 net_col = !has_res ? pal.text_secondary
                       : (net_balanced ? pal.success
                       : (net_v >= 0.0 ? pal.warning : pal.fill));
        draw_card(2, compact_cards ? "挖填净方 (m³)" : "挖填净方 (Net)",
                  has_res ? (format_num(net_v, 2) + (compact_cards ? "" : " m³")) : "--",
                  net_tag, net_accent, net_col, net_tip.c_str());

        draw_card(3, compact_cards ? "有效面积 (m²)" : "有效面积 (Area)",
                  has_res ? (format_num(area_v, 2) + (compact_cards ? "" : " m²")) : "--",
                  has_res ? (std::to_string(result_->triangle_count) + "面 | " + format_num(area_v / 666.6667, 2) + "亩")
                          : ("测点 " + std::to_string(project_.points.size()) + " 个"),
                  pal.accent_u32, pal.text_primary, area_tip.c_str());

        std::string tl_val = !has_tl ? "待核验" : (tl_safe ? "安全" : "预警");
        std::string tl_sub = !has_tl
            ? "点击执行评定"
            : ((tl_eta > 1e-6 ? ("η=" + format_num(tl_eta, 2)) : std::string("无噪声")) + " | " +
               (tl_ff >= 0.005 ? ("+" + format_num(tl_ff, 2) + "m³") : std::string("ΔV<0.01")));
        std::string tl_tip = !has_tl
            ? "薄层零线整流判别尚未执行，点击卡片立即评定不确定度并定位至「方案优化」面板"
            : ("薄层零线整流判别: " + std::string(tl_safe ? "安全（线性传播有效）" : "预警（存在零线整流偏差）") +
               "\n平均高差厚度 h_avg = " + (tl_hbar >= 0.0005 ? (format_num(tl_hbar, 3) + " m") : std::string("< 0.001 m")) +
               "\n信噪比 η = " + (tl_eta > 1e-6 ? format_num(tl_eta, 2) : std::string("无噪声")) +
               "\n局部面内噪声比 σ_loc/σ_eff = " + (tl_loc > 1e-6 ? format_num(tl_loc, 3) : std::string("—")) +
               "\n期望虚假填方 ΔV_rect = " + (tl_ff >= 0.005 ? ("+" + format_num(tl_ff, 2) + " m³") : std::string("< 0.01 m³")) +
               "\n期望填方 E[V_fill] = " + (tl_ef >= 0.005 ? (format_num(tl_ef, 2) + " m³") : std::string("< 0.01 m³")));
        ImU32 tl_accent = !has_tl ? pal.border_u32 : (tl_safe ? pal.success_u32 : pal.cut_u32);
        ImVec4 tl_col = !has_tl ? pal.text_secondary : (tl_safe ? pal.success : pal.cut);
        if (draw_card(4, compact_cards ? "零线整流" : "薄层零线整流",
                      tl_val, tl_sub, tl_accent, tl_col, tl_tip.c_str(), true)) {
            set_inspector_tab(6);
            if (!has_tl && project_.points.size() >= 4) {
                run_uncertainty_action();
            }
        }

        ImGui::EndTable();
    }
}

void CassApp::render_layer_strip() {
    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    const float dpi = current_dpi_scale();
    const float pad_x = std::round(6.0f * dpi);
    const float pad_y = std::round(3.0f * dpi);
    const float fp_x = std::round(5.0f * dpi);
    const float fp_y = std::round(2.0f * dpi);
    const float strip_h = std::ceil(ImGui::GetTextLineHeight() + fp_y * 2.0f + pad_y * 2.0f + 4.0f);
    ImGui::PushStyleColor(ImGuiCol_ChildBg, pal.surface_elevated);
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(pad_x, pad_y));
    ImGui::PushStyleVar(ImGuiStyleVar_FramePadding, ImVec2(fp_x, fp_y));
    ImGui::PushStyleVar(ImGuiStyleVar_ItemSpacing, ImVec2(std::round(6.0f * dpi), std::round(2.0f * dpi)));
    ImGui::BeginChild("##layer_strip", ImVec2(0.0f, strip_h), ImGuiChildFlags_Borders,
                      ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse);

    ImGui::AlignTextToFramePadding();
    const char* shade_modes[] = {"挖填分区", "深度热力", "高程设色", "坡度分级", "光伏适建"};
    int sm_idx = static_cast<int>(canvas_.shading_mode);
    ImGui::SetNextItemWidth(std::round(90.0f * dpi));
    if (ImGui::Combo("##shading_mode", &sm_idx, shade_modes, IM_ARRAYSIZE(shade_modes))) {
        canvas_.shading_mode = static_cast<MapShadingMode>(sm_idx);
    }
    cad_tooltip("切换 2D CAD 底图填色专题模式（挖填/深度热力/高程/坡度/光伏适建）");

    auto lchk = [&](const char* lbl, bool* v, const char* tip) {
        ImGui::SameLine();
        bool ch = ImGui::Checkbox(lbl, v);
        cad_tooltip(tip);
        return ch;
    };
    lchk("填色", &canvas_.layers.cut_fill, "显示或隐藏底图专题三角网填充");
    lchk("TIN网", &canvas_.layers.tin, "显示 Delaunay 不规则三角网网格线");
    lchk("零线", &canvas_.layers.zero_contour, "显示挖方与填方的零填挖交界线");
    lchk("等高线", &canvas_.layers.contours, "显示自动追踪的首曲线与计曲线");
    lchk("方格网", &canvas_.layers.grid, "显示工程方格网校核网格（鼠标悬浮每小块看方量）");
    lchk("测点", &canvas_.layers.points, "显示原始高程测量控制点");
    lchk("点号", &canvas_.layers.point_labels, "在图上按稀疏规则标注测点高程值");
    lchk("边界", &canvas_.layers.boundary, "显示计算范围封闭多边形");
    lchk("挖空", &canvas_.layers.holes, "显示禁止开挖/不计入方量的挖空岛屿");
    lchk("特征线", &canvas_.layers.breaklines, "显示地形约束断线");
    lchk("断面", &canvas_.layers.profile, "显示 A-A' 纵断面剖切线");
    lchk("断面网", &canvas_.layers.sections, "显示平行横断面批算布置线");
    lchk("调配", &canvas_.layers.haul, "显示最小费用土方调配流向与避障路线");
    lchk("放坡", &canvas_.layers.slope, "显示场地周边放坡坡脚线与示坡线");
    if (lchk("径流", &canvas_.layers.runoff, "叠加显示地表最速汇水箭矢与低洼积水汇点")) {
        if (canvas_.layers.runoff && !runoff_result_ && result_) {
            try {
                runoff_result_ = compute_surface_runoff(*result_);
            } catch (const std::exception& e) {
                canvas_.layers.runoff = false;
                status_text_ = std::string("地表汇水分析失败: ") + e.what();
                log_cmd("错误: " + status_text_);
            }
        }
    }
    lchk("异常", &canvas_.layers.anomalies, "高亮显示空间邻域 Z-score 异常测点");
    lchk("补测", &canvas_.layers.survey_recs, "显示高不确定度自适应补测建议点位");
    lchk("台阶", &canvas_.layers.stepped, "显示多级台阶分界线与级差标高徽标");
    lchk("管沟", &canvas_.layers.trench, "叠加市政管沟开挖放坡廊道与支护高亮");
    lchk("料堆", &canvas_.layers.stockpile, "叠加料堆坡脚封闭多边形与峰值注记");
    lchk("视域", &canvas_.layers.viewshed, "叠加 360° 通视视域可达/遮挡雷达线");
    lchk("洪水", &canvas_.layers.flood, "叠加洪水淹没水深分级叠层与岸线轮廓");
    lchk("捕捉", &canvas_.osnap_enabled, "自动吸附距离光标最近的实测点 (OSNAP)");

    ImGui::EndChild();
    ImGui::PopStyleVar(3);
    ImGui::PopStyleColor();
}

void CassApp::render_center_viewport(float width, float height) {
    ImGui::BeginChild("##center_panel", ImVec2(width, height), ImGuiChildFlags_None,
                      ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse);

    render_kpi_strip();
    render_layer_strip();

    CadCanvasCallbacks callbacks;
    callbacks.on_triangle_selected = [this](int tri_id) {
        selected_tri_id_ = tri_id;
        if (result_ && tri_id >= 0 && tri_id < static_cast<int>(result_->triangles.size())) {
            const auto& t = result_->triangles[static_cast<size_t>(tri_id)];
            std::ostringstream oss;
            oss << "已选中三角形 #" << t.id << "：面积 " << format_num(t.area, 2)
                << " m2，挖方 " << format_num(t.cut_volume, 2)
                << " m3，填方 " << format_num(t.fill_volume, 2) << " m3";
            status_text_ = oss.str();
        }
    };
    callbacks.on_profile_picked = [this](const XY& a, const XY& b) {
        handle_profile_picked(a, b);
        set_inspector_tab(3);
    };
    callbacks.on_draft_committed = [this](const std::vector<XY>& pts, CadToolMode tool) {
        handle_draft_committed(pts, tool);
    };
    callbacks.on_status_hint = [this](const std::string& msg) {
        status_text_ = msg;
    };

    const CalculationResult* res_ptr = result_ ? &(*result_) : nullptr;
    const SiteHealthReport* health_ptr = health_report_ ? &(*health_report_) : nullptr;
    const UncertaintyReport* uncert_ptr = uncertainty_report_ ? &(*uncertainty_report_) : nullptr;
    const MultiBenchResult* mb_ptr = multi_bench_result_ ? &(*multi_bench_result_) : nullptr;
    const HaulPlanResult* haul_ptr = haul_result_ ? &(*haul_result_) : nullptr;
    const CorridorResult* corridor_ptr = corridor_result_ ? &(*corridor_result_) : nullptr;
    const PitResult* pit_ptr = pit_result_ ? &(*pit_result_) : nullptr;
    const FloodSimResult* flood_ptr = flood_result_ ? &(*flood_result_) : nullptr;
    if (show_3d_view_) {
        viewport_3d_.dark_mode = canvas_.dark_mode;
        viewport_3d_.render(project_, res_ptr, health_ptr, uncert_ptr, mb_ptr,
                            haul_ptr, corridor_ptr, pit_ptr, flood_ptr);
    } else {
        const SlopeGradingResult* slope_ptr = slope_result_ ? &(*slope_result_) : nullptr;
        const SteppedPlatformResult* stepped_ptr = stepped_result_ ? &(*stepped_result_) : nullptr;
        const RunoffAnalysisResult* runoff_ptr = runoff_result_ ? &(*runoff_result_) : nullptr;
        const PipeTrenchResult* trench_ptr = trench_result_ ? &(*trench_result_) : nullptr;
        const StockpileResult* stockpile_ptr = stockpile_result_ ? &(*stockpile_result_) : nullptr;
        const ViewshedResult* viewshed_ptr = viewshed_result_ ? &(*viewshed_result_) : nullptr;
        canvas_.render(project_, res_ptr, profile_line_, selected_tri_id_, callbacks,
                       haul_ptr, slope_ptr, health_ptr, uncert_ptr, stepped_ptr, mb_ptr,
                       corridor_ptr, pit_ptr, runoff_ptr,
                       trench_ptr, stockpile_ptr, viewshed_ptr, flood_ptr);
    }

    ImGui::EndChild();
}

void CassApp::render_right_inspector(float width, float height) {
    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    ImGui::PushStyleColor(ImGuiCol_ChildBg, pal.surface_bg);
    ImGui::BeginChild("##right_inspector", ImVec2(width, height), ImGuiChildFlags_Borders);

    if (ImGui::BeginTabBar("##inspector_tabs", ImGuiTabBarFlags_None)) {
        auto tab_flags = [&](int idx) -> ImGuiTabItemFlags {
            return (pending_tab_ == idx) ? ImGuiTabItemFlags_SetSelected : ImGuiTabItemFlags_None;
        };

        if (ImGui::BeginTabItem("参数", nullptr, tab_flags(0))) {
            render_tab_params();
            ImGui::EndTabItem();
        }
        if (ImGui::BeginTabItem("测点", nullptr, tab_flags(1))) {
            render_tab_points();
            ImGui::EndTabItem();
        }
        if (ImGui::BeginTabItem("汇总", nullptr, tab_flags(2))) {
            render_tab_summary();
            ImGui::EndTabItem();
        }
        if (ImGui::BeginTabItem("断面", nullptr, tab_flags(3))) {
            render_tab_profile();
            ImGui::EndTabItem();
        }
        if (ImGui::BeginTabItem("边界", nullptr, tab_flags(4))) {
            render_tab_boundary();
            ImGui::EndTabItem();
        }
        if (ImGui::BeginTabItem("专题", nullptr, tab_flags(5))) {
            render_tab_engineering();
            ImGui::EndTabItem();
        }
        if (ImGui::BeginTabItem("方案优化", nullptr, tab_flags(6))) {
            render_tab_ai();
            ImGui::EndTabItem();
        }
        pending_tab_ = -1;
        ImGui::EndTabBar();
    }

    ImGui::EndChild();
    ImGui::PopStyleColor();
}

void CassApp::render_tab_params() {
    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    const float dpi = current_dpi_scale();
    const bool busy = is_async_busy();
    const bool can_tin = !busy && finite_point_count_ >= 3;
    std::string bnd_err;
    const bool bad_bnd = has_degenerate_boundary(&bnd_err);
    const bool can_calc = can_tin && !bad_bnd &&
                          (project_.settings.design_mode != DesignMode::Compare ||
                           count_finite_points(project_.compare_points) >= 3);

    ImGui::BeginChild("##tab_params_scroll", ImVec2(0, 0), ImGuiChildFlags_None);

    if (bad_bnd) {
        ImGui::TextColored(pal.cut, "[边界退化] %s", bnd_err.c_str());
        ImGui::Spacing();
    }

    draw_section_bar("设计高程模式");
    ImGui::BeginDisabled(busy);
    int mode_idx = static_cast<int>(project_.settings.design_mode);
    if (ImGui::RadioButton("平场设计标高", &mode_idx, 0)) {
        project_.settings.design_mode = DesignMode::Flat;
        mark_dirty(true);
    }
    ImGui::SameLine();
    if (ImGui::RadioButton("倾斜设计面", &mode_idx, 1)) {
        project_.settings.design_mode = DesignMode::Plane;
        mark_dirty(true);
    }
    ImGui::SameLine();
    if (ImGui::RadioButton("两期对比", &mode_idx, 2)) {
        project_.settings.design_mode = DesignMode::Compare;
        mark_dirty(true);
    }
    ImGui::EndDisabled();

    ImGui::Spacing();
    if (project_.settings.design_mode == DesignMode::Flat) {
        ImGui::TextColored(pal.text_secondary, "平场设计标高 (m)");
        ImGui::SetNextItemWidth(-std::round(96.0f * dpi));
        ImGui::BeginDisabled(busy);
        if (ImGui::InputDouble("##flat_elev", &project_.settings.design_elevation, 0.5, 2.0, "%.3f")) {
            if (!std::isfinite(project_.settings.design_elevation)) {
                project_.settings.design_elevation = finite_or(avg_nat_z_, 0.0);
            }
            mark_dirty(true);
        }
        ImGui::EndDisabled();
        ImGui::SameLine();
        ImGui::BeginDisabled(!(can_tin && !bad_bnd));
        if (colored_button("求平衡H0", rgba(0x2B, 0x4E, 0x7A), rgba(0x36, 0x62, 0x99), rgba(0x21, 0x3D, 0x60), ImVec2(-1, 0))) {
            solve_balance_h0();
        }
        ImGui::EndDisabled();
        cad_tooltip((can_tin && !bad_bnd) ? "自动求解挖填净方为零的平场设计标高 H0" : "需至少 3 个有效测点且边界非退化");
        if (!project_.points.empty()) {
            ImGui::TextColored(pal.text_secondary,
                               "实测高程区间: %.2f ~ %.2f m（均值 %.2f m）",
                               min_nat_z_, max_nat_z_, avg_nat_z_);
        }
    } else if (project_.settings.design_mode == DesignMode::Plane) {
        auto& pl = project_.settings.design_plane;
        ImGui::BeginDisabled(busy);
        bool pl_changed = false;
        if (ImGui::InputDouble("基准点 X0", &pl.x0, 1.0, 10.0, "%.3f")) { pl.x0 = finite_or(pl.x0, 0.0); pl_changed = true; }
        if (ImGui::InputDouble("基准点 Y0", &pl.y0, 1.0, 10.0, "%.3f")) { pl.y0 = finite_or(pl.y0, 0.0); pl_changed = true; }
        if (ImGui::InputDouble("基准高程 H0", &pl.h0, 0.5, 2.0, "%.3f")) { pl.h0 = finite_or(pl.h0, 0.0); pl_changed = true; }
        if (ImGui::InputDouble("X 方向坡度(%)", &pl.slope_x, 0.1, 1.0, "%.3f")) { pl.slope_x = std::clamp(finite_or(pl.slope_x, 0.0), -200.0, 200.0); pl_changed = true; }
        if (ImGui::InputDouble("Y 方向坡度(%)", &pl.slope_y, 0.1, 1.0, "%.3f")) { pl.slope_y = std::clamp(finite_or(pl.slope_y, 0.0), -200.0, 200.0); pl_changed = true; }
        if (pl_changed) mark_dirty(true);
        ImGui::EndDisabled();
        const float half_w = split_button_width(2);
        ImGui::BeginDisabled(!(can_tin && !bad_bnd));
        if (colored_button("最小二乘最优斜面", rgba(0x2B, 0x4E, 0x7A), rgba(0x36, 0x62, 0x99), rgba(0x21, 0x3D, 0x60), ImVec2(half_w, 0))) {
            solve_best_fit_plane_action();
        }
        ImGui::SameLine();
        if (ImGui::Button("保坡求平衡H0", ImVec2(-1, 0))) {
            solve_balance_plane_action();
        }
        ImGui::EndDisabled();
    } else {
        ImGui::Text("对比期测点数: %zu 个", project_.compare_points.size());
        ImGui::BeginDisabled(busy);
        if (ImGui::Button("导入对比期测点...", ImVec2(-1, 0))) action_import_compare();
        if (!project_.compare_points.empty() && ImGui::Button("互换前后两期数据", ImVec2(-1, 0))) {
            swap_compare_points_action();
        }
        ImGui::EndDisabled();
        if (compare_invert_ != 0) {
            ImGui::TextColored(pal.warning, "提示: 已互换前期/后期测点顺序");
        }
    }

    ImGui::Spacing();
    draw_section_bar("构网约束与土方系数");
    ImGui::BeginDisabled(busy);
    if (ImGui::InputDouble("最大允许边长(m)", &project_.settings.max_edge_length, 5.0, 20.0, "%.1f")) {
        if (!std::isfinite(project_.settings.max_edge_length) || project_.settings.max_edge_length < 0.0) {
            project_.settings.max_edge_length = 0.0;
        }
        mark_dirty(true);
    }
    cad_tooltip("设为 0 不剔除超长边界外围畸形三角形；建议取测点平均间距的 2.5~4 倍");
    if (ImGui::InputDouble("最初可松性 Ks", &project_.settings.soil_factors.loose, 0.02, 0.1, "%.3f")) {
        if (!std::isfinite(project_.settings.soil_factors.loose) || project_.settings.soil_factors.loose < 0.1) {
            project_.settings.soil_factors.loose = 1.0;
        }
        mark_dirty(true);
    }
    if (ImGui::InputDouble("最终压实系数 Ks'", &project_.settings.soil_factors.compact, 0.02, 0.1, "%.3f")) {
        if (!std::isfinite(project_.settings.soil_factors.compact) || project_.settings.soil_factors.compact < 0.1) {
            project_.settings.soil_factors.compact = 1.0;
        }
        mark_dirty(true);
    }

    ImGui::Spacing();
    draw_section_bar("等高线与方格网校核");
    if (ImGui::Checkbox("计算后自动提取等高线", &project_.settings.contours_enabled)) {
        canvas_.layers.contours = project_.settings.contours_enabled;
        mark_dirty(true);
    }
    if (project_.settings.contours_enabled) {
        if (ImGui::InputDouble("等高距(0=自动)", &project_.settings.contour_interval, 0.5, 1.0, "%.2f")) {
            if (!std::isfinite(project_.settings.contour_interval) || project_.settings.contour_interval < 0.0) {
                project_.settings.contour_interval = 0.0;
            }
            mark_dirty(true);
        }
    }
    if (ImGui::Checkbox("启用方格网法同步校核", &project_.settings.grid_enabled)) {
        canvas_.layers.grid = project_.settings.grid_enabled;
        mark_dirty(true);
    }
    if (project_.settings.grid_enabled) {
        ImGui::TextColored(pal.text_secondary, "方格网边长 (m)");
        ImGui::SetNextItemWidth(-std::round(96.0f * dpi));
        if (ImGui::InputDouble("##grid_spacing", &project_.settings.grid_spacing, 1.0, 5.0, "%.1f")) {
            if (!std::isfinite(project_.settings.grid_spacing) || project_.settings.grid_spacing < 0.0) {
                project_.settings.grid_spacing = 0.0;
            }
            mark_dirty(true);
        }
        ImGui::SameLine();
        if (ImGui::Button("自动建议", ImVec2(-1, 0))) {
            project_.settings.grid_spacing = suggest_grid_spacing(
                std::max(max_x_ - min_x_, 10.0), std::max(max_y_ - min_y_, 10.0));
            mark_dirty(true);
        }
    }
    ImGui::EndDisabled();

    ImGui::Spacing();
    ImGui::BeginDisabled(!can_calc);
    if (colored_button("执行 TIN 构网与方量计算 (F5)", rgba(0x16, 0x7A, 0x55), rgba(0x1D, 0x99, 0x6B), rgba(0x12, 0x63, 0x45), ImVec2(-1, std::round(32.0f * dpi)))) {
        run_calculation();
    }
    ImGui::EndDisabled();
    cad_tooltip(can_calc ? "执行 TIN 构网与土方算量 (F5)" : (bad_bnd ? bnd_err.c_str() : "请先导入至少 3 个有效测点"));

    if (last_balance_) {
        ImGui::Spacing();
        draw_section_bar("零平衡标高结果");
        ImGui::Text("平衡标高 H0: %s m", format_num(last_balance_->elevation, 4).c_str());
        ImGui::Text("平衡挖方/填方: %s / %s m3",
                    format_num(last_balance_->cut_volume, 2).c_str(),
                    format_num(last_balance_->fill_volume, 2).c_str());
    }

    if (result_ && !result_->warnings.empty()) {
        ImGui::Spacing();
        draw_section_bar("构网与算量告警", pal.warning_u32);
        for (const auto& w : result_->warnings) {
            ImGui::TextWrapped("[!] %s", w.c_str());
        }
    }

    ImGui::EndChild();
}

void CassApp::render_tab_points() {
    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    const float dpi = current_dpi_scale();
    const bool busy = is_async_busy();

    // R4 导入失败保全横幅（A->B 失败时清晰提示已保全原数据 A，提供一键清除/恢复）
    if (import_state_ == ImportState::Error && !last_import_error_.empty()) {
        ImGui::PushStyleColor(ImGuiCol_ChildBg,
                              canvas_.dark_mode ? rgba(0x2D, 0x16, 0x1A) : rgba(0xFE, 0xF2, 0xF2));
        ImGui::PushStyleColor(ImGuiCol_Border, pal.cut);
        ImGui::BeginChild("##import_err_banner", ImVec2(0.0f, 0.0f),
                          ImGuiChildFlags_Borders | ImGuiChildFlags_AutoResizeY);
        ImGui::TextColored(pal.cut, "导入失败 — 已保全原数据");
        ImGui::TextWrapped("%s", last_import_error_.c_str());
        if (ImGui::SmallButton("确认恢复原数据 / 清除告警")) {
            dismiss_import_error();
        }
        ImGui::EndChild();
        ImGui::PopStyleColor(2);
        ImGui::Spacing();
    }

    // R4 持久跳行告警横幅（编辑其他点/重算后绝不被洗白）
    const std::size_t skipped_cnt = import_skipped_count();
    if (skipped_cnt > 0) {
        ImGui::PushStyleColor(ImGuiCol_ChildBg,
                              canvas_.dark_mode ? rgba(0x2B, 0x22, 0x12) : rgba(0xFF, 0xFB, 0xEB));
        ImGui::PushStyleColor(ImGuiCol_Border, pal.warning);
        ImGui::BeginChild("##import_skip_banner", ImVec2(0.0f, 0.0f),
                          ImGuiChildFlags_Borders | ImGuiChildFlags_AutoResizeY);
        ImGui::TextColored(pal.warning, "读取时跳过了 %zu 条异常/缺失记录（已持久留存）", skipped_cnt);
        if (ImGui::TreeNode("查看跳行明细##skip_list")) {
            const std::size_t max_show = 20;
            std::size_t shown = 0;
            for (const auto& msg : import_format_errors_) {
                if (shown++ >= max_show) break;
                ImGui::TextColored(pal.cut, "• %s", msg.c_str());
            }
            for (const auto& msg : import_missing_values_) {
                if (shown++ >= max_show) break;
                ImGui::TextColored(pal.warning, "• %s", msg.c_str());
            }
            if (skipped_cnt > max_show) {
                ImGui::TextColored(pal.text_secondary, "... 其余 %zu 条已省略", skipped_cnt - max_show);
            }
            ImGui::TreePop();
        }
        ImGui::EndChild();
        ImGui::PopStyleColor(2);
        ImGui::Spacing();
    }

    draw_section_bar("数据质量检查");
    ImGui::Text("测点总数: %zu  |  质量问题合计: %d 项", project_.points.size(), issues_.total_count());
    ImGui::TextColored((issues_.duplicate_coords.empty() && issues_.duplicate_ids.empty() &&
                        issues_.elevation_outliers.empty() && skipped_cnt == 0)
                           ? pal.success
                           : pal.warning,
                       "重复坐标: %zu   重号: %zu   高程异常: %zu   跳行: %zu",
                       issues_.duplicate_coords.size(),
                       issues_.duplicate_ids.size(),
                       issues_.elevation_outliers.size(),
                       skipped_cnt);
    if (!project_.points.empty()) {
        ImGui::TextColored(pal.text_secondary,
                           "坐标范围 X:[%.2f, %.2f]  Y:[%.2f, %.2f]  Z:[%.2f, %.2f]",
                           min_x_, max_x_, min_y_, max_y_, min_nat_z_, max_nat_z_);
    }

    ImGui::Spacing();
    if (ImGui::CollapsingHeader("坐标批量变换 (平移 / X-Y 互换)")) {
        const float tx_w = std::round(86.0f * dpi);
        ImGui::BeginDisabled(busy || project_.points.empty());
        ImGui::SetNextItemWidth(tx_w);
        ImGui::InputDouble("ΔX(m)##tx", &tx_dx_, 0.0, 0.0, "%.2f");
        ImGui::SameLine();
        ImGui::SetNextItemWidth(tx_w);
        ImGui::InputDouble("ΔY(m)##ty", &tx_dy_, 0.0, 0.0, "%.2f");
        ImGui::SetNextItemWidth(tx_w);
        ImGui::InputDouble("ΔZ(m)##tz", &tx_dz_, 0.0, 0.0, "%.2f");
        ImGui::SameLine();
        if (ImGui::Button("执行平移")) {
            apply_coord_transform(tx_dx_, tx_dy_, tx_dz_, false);
        }
        ImGui::SameLine();
        if (ImGui::Button("X/Y互换")) {
            apply_coord_transform(0.0, 0.0, 0.0, true);
        }
        ImGui::EndDisabled();
        cad_tooltip("测量坐标 N/E 与数学坐标 X/Y 互换或工程整体高程/平面平移，支持 Ctrl+Z 撤销");
    }

    ImGui::Spacing();
    ImGui::SetNextItemWidth(-1);
    ImGui::InputTextWithHint("##pt_filter", "按点号过滤检索...", point_filter_buf_, sizeof(point_filter_buf_));

    const std::string needle = upper_ascii(trim_copy(point_filter_buf_));
    const bool use_filter = !needle.empty();
    if (use_filter &&
        (cached_pt_needle_ != needle || cached_pt_rev_ != current_revision_ ||
         cached_pt_count_ != project_.points.size())) {
        cached_filtered_pts_.clear();
        cached_filtered_pts_.reserve(project_.points.size());
        for (std::size_t i = 0; i < project_.points.size(); ++i) {
            if (upper_ascii(project_.points[i].id).find(needle) != std::string::npos) {
                cached_filtered_pts_.push_back(static_cast<int>(i));
            }
        }
        cached_pt_needle_ = needle;
        cached_pt_rev_ = current_revision_;
        cached_pt_count_ = project_.points.size();
    }
    const int row_count = use_filter
                              ? static_cast<int>(cached_filtered_pts_.size())
                              : static_cast<int>(project_.points.size());

    ImGuiTableFlags tf = ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg |
                         ImGuiTableFlags_ScrollY | ImGuiTableFlags_SizingStretchSame;
    if (ImGui::BeginTable("##points_table", 5, tf, ImVec2(0, 0))) {
        ImGui::TableSetupScrollFreeze(0, 1);
        ImGui::TableSetupColumn("点号", ImGuiTableColumnFlags_WidthFixed, std::round(64.0f * dpi));
        ImGui::TableSetupColumn("东坐标 X", ImGuiTableColumnFlags_WidthStretch);
        ImGui::TableSetupColumn("北坐标 Y", ImGuiTableColumnFlags_WidthStretch);
        ImGui::TableSetupColumn("实测 Z", ImGuiTableColumnFlags_WidthFixed, std::round(68.0f * dpi));
        ImGui::TableSetupColumn("高差 ΔZ", ImGuiTableColumnFlags_WidthFixed, std::round(66.0f * dpi));
        ImGui::TableHeadersRow();

        ImGuiListClipper clipper;
        clipper.Begin(row_count);
        while (clipper.Step()) {
            for (int r = clipper.DisplayStart; r < clipper.DisplayEnd; ++r) {
                const std::size_t pt_idx = use_filter
                                               ? static_cast<std::size_t>(cached_filtered_pts_[static_cast<std::size_t>(r)])
                                               : static_cast<std::size_t>(r);
                const auto& p = project_.points[pt_idx];
                double des_z = project_.settings.design_elevation;
                if (p.has_design_z) {
                    des_z = p.design_z;
                } else if (project_.settings.use_partition) {
                    auto pit = project_.settings.partition.find(p.id);
                    if (pit != project_.settings.partition.end()) {
                        des_z = pit->second;
                    } else if (project_.settings.design_mode == DesignMode::Plane) {
                        des_z = project_.settings.design_plane.elevation(p.x, p.y);
                    }
                } else if (project_.settings.design_mode == DesignMode::Plane) {
                    des_z = project_.settings.design_plane.elevation(p.x, p.y);
                }
                const double dz = p.z - des_z;
                ImGui::TableNextRow();
                ImGui::TableSetColumnIndex(0); ImGui::TextUnformatted(p.id.c_str());
                ImGui::TableSetColumnIndex(1); ImGui::Text("%.3f", p.x);
                ImGui::TableSetColumnIndex(2); ImGui::Text("%.3f", p.y);
                ImGui::TableSetColumnIndex(3); ImGui::Text("%.3f", p.z);
                ImGui::TableSetColumnIndex(4);
                if (std::isfinite(dz)) {
                    ImGui::TextColored(dz >= 0.0 ? pal.cut : pal.fill, "%+.3f", dz);
                } else {
                    ImGui::TextColored(pal.text_secondary, "--");
                }
            }
        }
        ImGui::EndTable();
    }
}

void CassApp::render_tab_summary() {
    if (!result_) {
        ImGui::TextWrapped("尚未执行土方计算。请先导入高程测点并点击“开始计算 (F5)”。");
        return;
    }

    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    const float dpi = current_dpi_scale();
    draw_section_bar("TIN 算量汇总指标", pal.accent_u32);
    if (ImGui::BeginTable("##summary_kv", 2, ImGuiTableFlags_BordersInnerH | ImGuiTableFlags_SizingStretchSame)) {
        ImGui::TableSetupColumn("##k", ImGuiTableColumnFlags_WidthStretch, 0.42f);
        ImGui::TableSetupColumn("##v", ImGuiTableColumnFlags_WidthStretch, 0.58f);
        auto kv = [&](const char* k, const std::string& v, ImVec4 vc) {
            ImGui::TableNextRow();
            ImGui::TableSetColumnIndex(0); ImGui::TextColored(pal.text_secondary, "%s", k);
            ImGui::TableSetColumnIndex(1); ImGui::TextColored(vc, "%s", v.c_str());
        };
        kv("设计方式", result_->design_description, pal.text_primary);
        kv("总挖方量", format_num(result_->total_cut, 2) + " m³", pal.cut);
        kv("总填方量", format_num(result_->total_fill, 2) + " m³", pal.fill);
        kv("挖填净方", format_num(result_->net_volume, 2) + " m³", pal.warning);
        kv("有效面积", format_num(result_->computed_area, 2) + " m² (" + format_num(result_->computed_area / 666.6667, 3) + " 亩)", pal.text_primary);
        kv("三角网规模", std::to_string(result_->triangle_count) + " 个 (混合零线 " + std::to_string(result_->mixed_triangle_count) + " / 边界裁剪 " + std::to_string(result_->clipped_triangle_count) + ")", pal.text_primary);
        if (!result_->soil_balance.factors.is_default()) {
            kv("松散挖方(运出)", format_num(result_->soil_balance.cut_loose(), 2) + " m³", pal.text_primary);
            kv("压实需自然方", format_num(result_->soil_balance.fill_natural(), 2) + " m³", pal.text_primary);
        }
        if (result_->grid_check) {
            const auto& gc = *result_->grid_check;
            double diff_pct = (std::abs(result_->total_cut) > 1e-6)
                ? ((gc.total_cut - result_->total_cut) / result_->total_cut * 100.0) : 0.0;
            kv("方格网校核(挖/填)", format_num(gc.total_cut, 1) + " / " + format_num(gc.total_fill, 1) + " m³", pal.text_primary);
            kv("格网与TIN挖方偏差", format_num(diff_pct, 2) + " %", pal.text_primary);
        }
        ImGui::EndTable();
    }

    if (depth_hist_ && !depth_hist_->bands.empty()) {
        ImGui::Spacing();
        draw_section_bar("挖填深度分级分布直方图 (悬停查看各档方量)", pal.cut_u32);
        ImGui::TextColored(pal.text_secondary, "%s", depth_hist_->summary.c_str());
        double max_pct = 1.0;
        for (const auto& b : depth_hist_->bands) {
            max_pct = std::max(max_pct, finite_or(b.area_pct, 0.0));
        }
        ImDrawList* hdl = ImGui::GetWindowDrawList();
        const float avail_w = std::max(160.0f, ImGui::GetContentRegionAvail().x);
        const float row_h = std::max(std::round(18.0f * dpi), std::ceil(ImGui::GetTextLineHeight() + 4.0f * dpi));
        const float lbl_w = std::min(avail_w * 0.44f, std::round(114.0f * dpi));
        const float pct_w = std::round(56.0f * dpi);
        const ImU32 track_bg = canvas_.dark_mode ? col32(0x12, 0x18, 0x21) : col32(0xE2, 0xE8, 0xF0);
        for (size_t i = 0; i < depth_hist_->bands.size(); ++i) {
            const auto& b = depth_hist_->bands[i];
            ImVec2 rp = ImGui::GetCursorScreenPos();
            ImGui::InvisibleButton(("##dh_band_" + std::to_string(i)).c_str(), ImVec2(avail_w, row_h));
            bool b_hov = ImGui::IsItemHovered();
            if (b_hov) {
                hdl->AddRectFilled(rp, ImVec2(rp.x + avail_w, rp.y + row_h), pal.surface_elevated_u32, 3.0f);
            }
            hdl->PushClipRect(rp, ImVec2(rp.x + lbl_w - 4.0f, rp.y + row_h), true);
            hdl->AddText(ImVec2(rp.x + 2.0f, rp.y + 1.0f * dpi), pal.text_primary_u32, b.label.c_str());
            hdl->PopClipRect();
            const float bar_x0 = rp.x + lbl_w;
            const float bar_w = std::max(24.0f, avail_w - lbl_w - pct_w - 8.0f * dpi);
            const float fill_w = std::clamp(static_cast<float>(finite_or(b.area_pct, 0.0) / max_pct), 0.0f, 1.0f) * bar_w;
            const float bar_pad = std::round(3.0f * dpi);
            hdl->AddRectFilled(ImVec2(bar_x0, rp.y + bar_pad), ImVec2(bar_x0 + bar_w, rp.y + row_h - bar_pad), track_bg, 3.0f);
            if (fill_w > 1.0f) {
                ImU32 bcol = b.is_cut ? pal.cut_u32 : pal.fill_u32;
                hdl->AddRectFilled(ImVec2(bar_x0, rp.y + bar_pad), ImVec2(bar_x0 + fill_w, rp.y + row_h - bar_pad), bcol, 3.0f);
            }
            char pctb[48];
            std::snprintf(pctb, sizeof(pctb), "%.1f%%", finite_or(b.area_pct, 0.0));
            hdl->AddText(ImVec2(bar_x0 + bar_w + 6.0f * dpi, rp.y + 1.0f * dpi), pal.text_secondary_u32, pctb);
            if (b_hov) {
                ImGui::SetTooltip("%s\n三角面: %d 个\n占地面积: %.2f m² (%.1f%%)\n累计%s方量: %.2f m³",
                                  b.label.c_str(), b.tri_count, b.area, b.area_pct,
                                  b.is_cut ? "挖" : "填", b.volume);
            }
        }
    }

    ImGui::Spacing();
    draw_section_bar("逐三角形土方明细 (点击联动定位)");
    const char* filters[] = {"全部", "纯挖", "纯填", "混合", "边界裁剪"};
    ImGui::SetNextItemWidth(-1);
    ImGui::Combo("##tri_filter", &tri_filter_mode_, filters, IM_ARRAYSIZE(filters));

    if (cached_tri_filter_ != tri_filter_mode_ || cached_tri_serial_ != result_serial_) {
        cached_vis_tris_.clear();
        cached_vis_tris_.reserve(result_->triangles.size());
        for (int i = 0; i < static_cast<int>(result_->triangles.size()); ++i) {
            const auto& t = result_->triangles[static_cast<size_t>(i)];
            if (t.is_boundary) continue;
            if (tri_filter_mode_ == 1 && (t.is_mixed || t.cut_volume <= 0.0)) continue;
            if (tri_filter_mode_ == 2 && (t.is_mixed || t.fill_volume <= 0.0)) continue;
            if (tri_filter_mode_ == 3 && !t.is_mixed) continue;
            if (tri_filter_mode_ == 4 && !t.is_clipped) continue;
            cached_vis_tris_.push_back(i);
        }
        cached_tri_filter_ = tri_filter_mode_;
        cached_tri_serial_ = result_serial_;
    }

    ImGuiTableFlags tf = ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg |
                         ImGuiTableFlags_ScrollY | ImGuiTableFlags_SizingStretchSame;
    if (ImGui::BeginTable("##tri_detail_table", 5, tf, ImVec2(0, 0))) {
        ImGui::TableSetupScrollFreeze(0, 1);
        ImGui::TableSetupColumn("#ID", ImGuiTableColumnFlags_WidthFixed, std::round(50.0f * dpi));
        ImGui::TableSetupColumn("面积(m2)", ImGuiTableColumnFlags_WidthFixed, std::round(68.0f * dpi));
        ImGui::TableSetupColumn("挖方(m3)", ImGuiTableColumnFlags_WidthStretch);
        ImGui::TableSetupColumn("填方(m3)", ImGuiTableColumnFlags_WidthStretch);
        ImGui::TableSetupColumn("类型", ImGuiTableColumnFlags_WidthFixed, std::round(50.0f * dpi));
        ImGui::TableHeadersRow();

        ImGuiListClipper clipper;
        clipper.Begin(static_cast<int>(cached_vis_tris_.size()));
        while (clipper.Step()) {
            for (int r = clipper.DisplayStart; r < clipper.DisplayEnd; ++r) {
                const auto& t = result_->triangles[static_cast<size_t>(cached_vis_tris_[static_cast<size_t>(r)])];
                bool is_sel = (selected_tri_id_ == t.id);
                ImGui::TableNextRow();
                ImGui::TableSetColumnIndex(0);
                std::string lbl = std::to_string(t.id) + "##tr" + std::to_string(t.id);
                if (ImGui::Selectable(lbl.c_str(), is_sel, ImGuiSelectableFlags_SpanAllColumns)) {
                    set_selected_triangle(t.id);
                }
                ImGui::TableSetColumnIndex(1); ImGui::Text("%.2f", t.area);
                ImGui::TableSetColumnIndex(2); ImGui::TextColored(pal.cut, "%.2f", t.cut_volume);
                ImGui::TableSetColumnIndex(3); ImGui::TextColored(pal.fill, "%.2f", t.fill_volume);
                ImGui::TableSetColumnIndex(4);
                ImGui::TextUnformatted(t.is_mixed ? "混合" : (t.cut_volume > t.fill_volume ? "挖" : "填"));
            }
        }
        ImGui::EndTable();
    }
}

void CassApp::render_tab_profile() {
    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    const float dpi = current_dpi_scale();
    const bool busy = is_async_busy();
    const bool can_tin = !busy && finite_point_count_ >= 3;
    const bool has_sec = result_ && result_->sections && !result_->sections->stations.empty();

    draw_section_bar("单线纵断面剖切");
    const float bw3 = split_button_width(3);
    ImGui::BeginDisabled(!can_tin);
    if (ImGui::Button("水平中线", ImVec2(bw3, 0))) generate_quick_profile(true);
    ImGui::SameLine();
    if (ImGui::Button("垂直中线", ImVec2(bw3, 0))) generate_quick_profile(false);
    ImGui::SameLine();
    if (colored_button("图上拾取", rgba(0x2B, 0x4E, 0x7A), rgba(0x36, 0x62, 0x99), rgba(0x21, 0x3D, 0x60), ImVec2(-1, 0))) {
        canvas_.clear_draft();
        canvas_.tool = CadToolMode::PickProfile;
        status_text_ = "请在画布上依次左键点击断面起点与终点";
    }
    ImGui::EndDisabled();

    ImGui::Spacing();
    draw_section_bar("平行横断面法批量算量");
    ImGui::SetNextItemWidth(std::round(100.0f * dpi));
    if (ImGui::InputDouble("间距(m)##sec_sp", &section_spacing_, 5.0, 10.0, "%.1f")) {
        section_spacing_ = std::max(0.5, finite_or(section_spacing_, 20.0));
    }
    ImGui::SameLine();
    ImGui::SetNextItemWidth(std::round(86.0f * dpi));
    if (ImGui::InputDouble("方位(°)##sec_az", &section_azimuth_, 15.0, 45.0, "%.0f")) {
        section_azimuth_ = finite_or(section_azimuth_, 0.0);
    }
    ImGui::Checkbox("辛普森棱柱体公式 V=(L/6)(A1+4Am+A2)##sec_prism", &section_prismoidal_);
    const float sec_btn_w = std::max(std::round(130.0f * dpi), ImGui::GetContentRegionAvail().x * 0.44f);
    const float exp_btn_w = std::max(std::round(70.0f * dpi), (ImGui::GetContentRegionAvail().x - sec_btn_w - ImGui::GetStyle().ItemSpacing.x * 2.0f) * 0.5f);
    ImGui::BeginDisabled(!can_tin || has_degenerate_boundary());
    if (colored_button("执行断面法算量", rgba(0x16, 0x7A, 0x55), rgba(0x1D, 0x99, 0x6B), rgba(0x12, 0x63, 0x45), ImVec2(sec_btn_w, 0))) {
        run_sections_action(std::max(1.0, finite_or(section_spacing_, 20.0)), finite_or(section_azimuth_, 0.0));
    }
    ImGui::EndDisabled();
    ImGui::SameLine();
    ImGui::BeginDisabled(busy || !has_sec);
    if (ImGui::Button("断面 CSV", ImVec2(exp_btn_w, 0))) {
        action_export_sections_csv();
    }
    ImGui::SameLine();
    if (ImGui::Button("断面 SVG", ImVec2(-1, 0))) {
        action_export_sections_svg();
    }
    ImGui::EndDisabled();

    if (has_sec) {
        const auto& sec = *result_->sections;
        double cut_diff = (std::abs(result_->total_cut) > 1e-6)
            ? ((sec.total_cut - result_->total_cut) / result_->total_cut * 100.0) : 0.0;
        ImGui::TextColored(pal.accent,
                           "断面法 (%zu条): 挖 %s / 填 %s m³ (挖偏差 %+.2f%%)",
                           sec.stations.size(),
                           format_num(sec.total_cut, 1).c_str(),
                           format_num(sec.total_fill, 1).c_str(),
                           cut_diff);

        ImGuiTableFlags tf = ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg |
                             ImGuiTableFlags_ScrollY | ImGuiTableFlags_SizingStretchSame;
        if (ImGui::BeginTable("##sec_stations", 4, tf, ImVec2(0, std::round(118.0f * dpi)))) {
            ImGui::TableSetupScrollFreeze(0, 1);
            ImGui::TableSetupColumn("桩号", ImGuiTableColumnFlags_WidthFixed, std::round(70.0f * dpi));
            ImGui::TableSetupColumn("挖面积", ImGuiTableColumnFlags_WidthStretch);
            ImGui::TableSetupColumn("填面积", ImGuiTableColumnFlags_WidthStretch);
            ImGui::TableSetupColumn("段挖方", ImGuiTableColumnFlags_WidthStretch);
            ImGui::TableHeadersRow();
            for (int i = 0; i < static_cast<int>(sec.stations.size()); ++i) {
                const auto& st = sec.stations[static_cast<size_t>(i)];
                ImGui::TableNextRow();
                ImGui::TableSetColumnIndex(0);
                std::string lbl = st.name + "##sec" + std::to_string(i);
                if (ImGui::Selectable(lbl.c_str(), selected_section_idx_ == i, ImGuiSelectableFlags_SpanAllColumns)) {
                    selected_section_idx_ = i;
                    profile_line_ = Segment{st.start, st.end};
                    profile_result_ = st.profile;
                }
                ImGui::TableSetColumnIndex(1); ImGui::TextColored(pal.cut, "%.2f", st.cut_area);
                ImGui::TableSetColumnIndex(2); ImGui::TextColored(pal.fill, "%.2f", st.fill_area);
                ImGui::TableSetColumnIndex(3); ImGui::Text("%.1f", st.seg_cut_vol);
            }
            ImGui::EndTable();
        }
    }

    if (profile_result_) {
        ImGui::Spacing();
        ImGui::TextWrapped("长 %s m | 挖深 %s m | 填高 %s m | 挖/填面积 %s / %s m²",
                           format_num(profile_result_->length, 1).c_str(),
                           format_num(profile_result_->max_cut_depth, 2).c_str(),
                           format_num(profile_result_->max_fill_depth, 2).c_str(),
                           format_num(profile_result_->cut_area, 2).c_str(),
                           format_num(profile_result_->fill_area, 2).c_str());
    }

    ImGui::Spacing();
    const ProfileResult* prof_ptr = profile_result_ ? &(*profile_result_) : nullptr;
    float rem_h = std::max(std::round(200.0f * dpi), ImGui::GetContentRegionAvail().y - 4.0f);
    render_profile_chart(prof_ptr, canvas_.dark_mode, rem_h);
}

void CassApp::render_tab_boundary() {
    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    const bool busy = is_async_busy();
    const bool can_tin = !busy && finite_point_count_ >= 3;
    std::string bnd_err;
    const bool bad_bnd = has_degenerate_boundary(&bnd_err);

    ImGui::BeginChild("##tab_bnd_scroll", ImVec2(0, 0), ImGuiChildFlags_None);

    draw_section_bar("外部计算边界");
    double b_area = (project_.boundary.size() >= 3) ? std::abs(signed_area(project_.boundary)) : 0.0;
    ImGui::Text("当前边界顶点数: %zu 个  (闭合面积 %s m2)", project_.boundary.size(), format_num(b_area, 2).c_str());
    if (bad_bnd) {
        ImGui::TextColored(pal.cut, "[警告] %s", bnd_err.c_str());
    }
    const float bw3 = split_button_width(3);
    ImGui::BeginDisabled(!can_tin);
    if (ImGui::Button("外接矩形边界", ImVec2(bw3, 0))) generate_rect_boundary();
    ImGui::SameLine();
    if (ImGui::Button("自动轮廓边界", ImVec2(bw3, 0))) generate_auto_outline();
    ImGui::EndDisabled();
    ImGui::SameLine();
    ImGui::BeginDisabled(busy || project_.boundary.empty());
    if (ImGui::Button("清除边界", ImVec2(-1, 0))) clear_boundary();
    ImGui::EndDisabled();

    const float bw2 = split_button_width(2);
    ImGui::BeginDisabled(busy);
    if (ImGui::Button("图上手绘边界", ImVec2(bw2, 0))) { canvas_.clear_draft(); canvas_.tool = CadToolMode::DrawBoundary; }
    ImGui::SameLine();
    if (ImGui::Button("导入边界文件...", ImVec2(-1, 0))) action_import_boundary();
    ImGui::EndDisabled();

    ImGui::Spacing();
    draw_section_bar("内部挖空岛屿 (扣除面积)");
    ImGui::Text("已定义挖空区: %zu 个", project_.holes.size());
    ImGui::BeginDisabled(busy);
    if (ImGui::Button("图上手绘挖空区", ImVec2(bw2, 0))) { canvas_.clear_draft(); canvas_.tool = CadToolMode::DrawHole; }
    ImGui::EndDisabled();
    ImGui::SameLine();
    ImGui::BeginDisabled(busy || project_.holes.empty());
    if (ImGui::Button("清空全部挖空", ImVec2(-1, 0))) {
        if (!project_.holes.empty()) {
            push_undo_snapshot();
            project_.holes.clear();
            mark_dirty(true);
        }
    }
    ImGui::EndDisabled();

    for (size_t i = 0; i < project_.holes.size(); ++i) {
        double ha = (project_.holes[i].size() >= 3) ? std::abs(signed_area(project_.holes[i])) : 0.0;
        ImGui::BulletText("挖空 #%zu: %zu 顶点 (面积 %.2f m2)", i + 1, project_.holes[i].size(), ha);
        ImGui::SameLine();
        std::string del_lbl = "删除##h" + std::to_string(i);
        ImGui::BeginDisabled(busy);
        const bool del_hole = ImGui::SmallButton(del_lbl.c_str());
        ImGui::EndDisabled();
        if (del_hole) {
            push_undo_snapshot();
            project_.holes.erase(project_.holes.begin() + static_cast<ptrdiff_t>(i));
            mark_dirty(true);
            break;
        }
    }

    ImGui::Spacing();
    draw_section_bar("约束特征线 (Breaklines)");
    ImGui::Text("已加载特征线: %zu 条", project_.breaklines.size());
    ImGui::BeginDisabled(busy);
    if (ImGui::Button("图上绘制特征线", ImVec2(bw2, 0))) { canvas_.clear_draft(); canvas_.tool = CadToolMode::DrawBreakline; }
    ImGui::SameLine();
    if (ImGui::Button("导入 DXF 特征线", ImVec2(-1, 0))) action_import_breaklines_dxf();
    ImGui::EndDisabled();

    for (size_t i = 0; i < project_.breaklines.size(); ++i) {
        ImGui::BulletText("%s: %zu 顶点%s",
                          project_.breaklines[i].name.c_str(),
                          project_.breaklines[i].points.size(),
                          project_.breaklines[i].closed ? " (闭合)" : "");
        ImGui::SameLine();
        std::string del_lbl = "删除##bl" + std::to_string(i);
        ImGui::BeginDisabled(busy);
        const bool del_bl = ImGui::SmallButton(del_lbl.c_str());
        ImGui::EndDisabled();
        if (del_bl) {
            push_undo_snapshot();
            project_.breaklines.erase(project_.breaklines.begin() + static_cast<ptrdiff_t>(i));
            mark_dirty(true);
            break;
        }
    }

    ImGui::EndChild();
}

void CassApp::render_tab_engineering() {
    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    const float dpi = current_dpi_scale();
    const bool busy = is_async_busy();
    const bool bad_bnd = has_degenerate_boundary();
    const bool can_tin = !busy && finite_point_count_ >= 3 && !bad_bnd;
    const bool can_4 = !busy && finite_point_count_ >= 4 && !bad_bnd;
    const bool has_res = result_.has_value();

    ImGui::BeginChild("##tab_eng_scroll", ImVec2(0, 0), ImGuiChildFlags_None);

    draw_section_bar("分层土方统计 (Strata)");
    ImGui::RadioButton("按绝对标高", &strata_mode_idx_, 0);
    ImGui::SameLine();
    ImGui::RadioButton("按开挖深度", &strata_mode_idx_, 1);
    ImGui::InputText("分界值(逗号分隔)", strata_bounds_buf_, sizeof(strata_bounds_buf_));
    ImGui::BeginDisabled(!can_tin);
    if (colored_button("计算分层土方", rgba(0x2D, 0x5D, 0x8C), rgba(0x3B, 0x74, 0xAB), rgba(0x23, 0x4A, 0x70), ImVec2(-1, 0))) {
        compute_strata_action();
    }
    ImGui::EndDisabled();
    if (strata_result_) {
        for (const auto& l : strata_result_->layers) {
            ImGui::BulletText("%s: 挖 %s m³ (%.1f%%) | 填 %s m³ (%.1f%%)",
                              l.name.c_str(),
                              format_num(l.cut_volume, 1).c_str(), l.cut_ratio * 100.0,
                              format_num(l.fill_volume, 1).c_str(), l.fill_ratio * 100.0);
        }
    }

    ImGui::Spacing();
    draw_section_bar("土方调配优化 (Haul)");
    ImGui::SliderInt("横向分区数", &haul_cols_, 2, 8);
    ImGui::SliderInt("纵向分区数", &haul_rows_, 2, 8);
    ImGui::BeginDisabled(!can_tin);
    if (colored_button("计算最优土方调配", rgba(0x2D, 0x5D, 0x8C), rgba(0x3B, 0x74, 0xAB), rgba(0x23, 0x4A, 0x70), ImVec2(-1, 0))) {
        compute_haul_action();
    }
    ImGui::EndDisabled();
    if (haul_result_) {
        ImGui::Text("区内平衡 %s m³ | 跨区调配 %s m³",
                    format_num(haul_result_->internal_balanced, 1).c_str(),
                    format_num(haul_result_->cross_zone_hauled, 1).c_str());
        ImGui::Text("加权运距 %.2f m | 估算总费用 ¥%s",
                    haul_result_->avg_haul_distance,
                    format_num(haul_result_->estimated_cost, 0).c_str());
    }

    ImGui::Spacing();
    draw_section_bar("场地周边放坡设计 (Slope)");
    ImGui::InputDouble("挖方坡比 1:m", &slope_cut_ratio_, 0.1, 0.5, "%.2f");
    ImGui::InputDouble("填方坡比 1:m", &slope_fill_ratio_, 0.1, 0.5, "%.2f");
    ImGui::BeginDisabled(!can_tin);
    if (ImGui::Button("生成周边放坡与示坡线", ImVec2(-1, 0))) {
        compute_slope_action();
    }
    ImGui::EndDisabled();
    if (slope_result_) {
        ImGui::Text("周长 %.1f m | 最大坡宽 %.2f m | 边坡挖 %s / 填 %s m³",
                    slope_result_->perimeter, slope_result_->max_slope_width,
                    format_num(slope_result_->slope_cut_volume, 1).c_str(),
                    format_num(slope_result_->slope_fill_volume, 1).c_str());
    }

    ImGui::Spacing();
    draw_section_bar("地表汇水径流与积水检查 (Runoff)");
    ImGui::BeginDisabled(!can_tin);
    if (ImGui::Button("分析地表汇水流向与积水坑", ImVec2(-1, 0))) {
        run_runoff_action();
    }
    ImGui::EndDisabled();
    cad_tooltip("按自然三角面最速下降方向生成流向箭矢，并自动标出天然封闭积水洼地");
    if (runoff_result_) {
        ImGui::TextWrapped("%s", runoff_result_->summary.c_str());
        if (!runoff_result_->sinks.empty()) {
            size_t show_n = std::min<size_t>(runoff_result_->sinks.size(), 5);
            for (size_t i = 0; i < show_n; ++i) {
                const auto& sk = runoff_result_->sinks[i];
                ImGui::BulletText("积水点#%zu (%.1f, %.1f): Z=%.2fm, 洼深 %.2fm",
                                  i + 1, sk.x, sk.y, sk.z, sk.depression_depth);
            }
        }
    }

    ImGui::Spacing();
    draw_section_bar("重力式挡土墙 vs 自然放坡比选 (Wall)");
    ImGui::InputDouble("边坡长度(m)", &wall_params_.length_m, 5.0, 10.0, "%.1f");
    ImGui::InputDouble("支护高差(m)", &wall_params_.height_m, 0.5, 1.0, "%.2f");
    ImGui::InputDouble("放坡系数 1:m##wall", &wall_params_.slope_ratio, 0.1, 0.25, "%.2f");
    ImGui::InputDouble("占地单价(元/m²)", &wall_params_.land_cost_per_m2, 50.0, 100.0, "%.0f");
    if (ImGui::Button("执行经济与占地比选", ImVec2(-1, 0))) {
        run_wall_compare_action();
    }
    if (wall_result_) {
        ImGui::TextWrapped("%s", wall_result_->summary.c_str());
    }

    ImGui::Spacing();
    draw_section_bar("岩土分层开挖造价 (Geo-Strata)");
    if (geo_strata_defs_.empty()) {
        geo_strata_defs_ = {
            {"表土剥离", 0.5, 14.0, 1.15, "推土机剥离"},
            {"一般土方", 2.5, 20.0, 1.22, "挖掘机开挖"},
            {"强风化软岩", 5.0, 48.0, 1.35, "液压破碎锤"},
            {"中风化硬岩", 1e9, 92.0, 1.48, "控制爆破"},
        };
    }
    for (size_t i = 0; i < geo_strata_defs_.size(); ++i) {
        std::string uid = geo_strata_defs_[i].name + "单价(元/m³)##gs" + std::to_string(i);
        ImGui::InputDouble(uid.c_str(), &geo_strata_defs_[i].unit_cost_per_m3, 2.0, 10.0, "%.0f");
    }
    ImGui::BeginDisabled(!can_tin);
    if (colored_button("计算岩土分层方量与造价", rgba(0x2D, 0x5D, 0x8C), rgba(0x3B, 0x74, 0xAB), rgba(0x23, 0x4A, 0x70), ImVec2(-1, 0))) {
        run_geo_strata_action();
    }
    ImGui::EndDisabled();
    if (geo_strata_result_) {
        ImGui::TextWrapped("%s", geo_strata_result_->summary.c_str());
        if (geo_strata_result_->total_cut_m3 > 1e-6) {
            float bw = std::max(140.0f, ImGui::GetContentRegionAvail().x);
            float bh = 22.0f;
            ImVec2 bp0 = ImGui::GetCursorScreenPos();
            ImDrawList* bdl = ImGui::GetWindowDrawList();
            const ImU32 layer_cols[4] = {
                IM_COL32(0x5A, 0x8F, 0x70, 240),
                IM_COL32(0x4E, 0x8E, 0xC2, 240),
                IM_COL32(0xCC, 0x96, 0x3E, 240),
                IM_COL32(0xC4, 0x57, 0x46, 240),
            };
            float x_cur = bp0.x;
            const float x_max = bp0.x + bw;
            for (size_t i = 0; i < geo_strata_result_->strata.size(); ++i) {
                const auto& st = geo_strata_result_->strata[i];
                float seg_w = static_cast<float>(std::clamp(st.volume_pct, 0.0, 100.0) / 100.0) * bw;
                float x_end = std::min(x_max, x_cur + seg_w);
                float draw_w = x_end - x_cur;
                if (draw_w < 1.0f) continue;
                ImVec2 s0(x_cur, bp0.y);
                ImVec2 s1(x_end, bp0.y + bh);
                bdl->AddRectFilled(s0, s1, layer_cols[i % 4]);
                ImGui::SetCursorScreenPos(s0);
                ImGui::InvisibleButton(("##gs_bar_" + std::to_string(i)).c_str(), ImVec2(draw_w, bh));
                if (ImGui::IsItemHovered()) {
                    ImGui::SetTooltip("%s (%s)\n自然方: %.1f m³ (%.1f%%)\n松散方: %.1f m³\n造价小计: ¥%.0f 元",
                                      st.name.c_str(), st.method.c_str(),
                                      st.natural_volume_m3, st.volume_pct,
                                      st.loose_volume_m3, st.subtotal_cost);
                }
                x_cur = x_end;
            }
            ImGui::SetCursorScreenPos(ImVec2(bp0.x, bp0.y + bh + 4.0f));
            ImGui::Dummy(ImVec2(0.0f, 0.0f));
        }
    }

    ImGui::Spacing();
    draw_section_bar("边坡圆弧稳定分析 (Bishop 简化法)");
    ImGui::InputDouble("边坡高 H(m)##bs", &bishop_params_.height_m, 0.5, 1.0, "%.1f");
    ImGui::InputDouble("坡率 1:m##bs", &bishop_params_.slope_ratio, 0.1, 0.25, "%.2f");
    ImGui::InputDouble("粘聚力 c(kPa)##bs", &bishop_params_.cohesion_kpa, 1.0, 5.0, "%.1f");
    ImGui::InputDouble("内摩擦角 φ(°)##bs", &bishop_params_.friction_deg, 1.0, 2.0, "%.1f");
    ImGui::InputDouble("孔隙水压力 ru##bs", &bishop_params_.pore_pressure_ru, 0.05, 0.1, "%.2f");
    if (colored_button("搜索最危险滑面并计算 Fs", rgba(0x2D, 0x5D, 0x8C), rgba(0x3B, 0x74, 0xAB), rgba(0x23, 0x4A, 0x70), ImVec2(-1, 0))) {
        run_bishop_stability_action();
    }
    if (bishop_result_) {
        ImGui::TextWrapped("%s", bishop_result_->summary.c_str());
        if (!bishop_result_->slices.empty()) {
            float cw = std::max(160.0f, ImGui::GetContentRegionAvail().x);
            float ch = 138.0f;
            ImVec2 cp0 = ImGui::GetCursorScreenPos();
            ImVec2 cp1(cp0.x + cw, cp0.y + ch);
            ImGui::InvisibleButton("##bishop_canvas", ImVec2(cw, ch));
            ImDrawList* sdl = ImGui::GetWindowDrawList();
            sdl->AddRectFilled(cp0, cp1, IM_COL32(0x16, 0x18, 0x1C, 255), 1.0f);
            sdl->AddRect(cp0, cp1, IM_COL32(0x38, 0x3C, 0x43, 255), 1.0f);

            const double H = std::isfinite(bishop_params_.height_m) ? std::max(0.5, bishop_params_.height_m) : 8.0;
            const double m_safe = std::isfinite(bishop_params_.slope_ratio) ? std::max(0.2, bishop_params_.slope_ratio) : 1.25;
            const double Ls = H * m_safe;
            double x_lo = std::min(-0.6 * H, bishop_result_->entry_x - 0.5 * H);
            double x_hi = std::max(Ls + 0.8 * H, bishop_result_->exit_x + 0.5 * H);
            double y_lo = -0.35 * H;
            double y_hi = H * 1.45;
            if (bishop_result_->crit_radius > 0.0) {
                y_lo = std::min(y_lo, bishop_result_->crit_cy - bishop_result_->crit_radius - 0.15 * H);
            }
            float pad = 10.0f;
            float sx = (cw - 2.0f * pad) / static_cast<float>(std::max(1.0, x_hi - x_lo));
            float sy = (ch - 2.0f * pad - 16.0f) / static_cast<float>(std::max(1.0, y_hi - y_lo));
            float sc = std::min(sx, sy);
            auto to_sc = [&](double wx, double wy) -> ImVec2 {
                return ImVec2(cp0.x + pad + static_cast<float>(wx - x_lo) * sc,
                              cp1.y - pad - static_cast<float>(wy - y_lo) * sc);
            };

            sdl->AddLine(to_sc(x_lo, 0.0), to_sc(0.0, 0.0), IM_COL32(0x9C, 0xA6, 0xB4, 240), 2.0f);
            sdl->AddLine(to_sc(0.0, 0.0), to_sc(Ls, H), IM_COL32(0x9C, 0xA6, 0xB4, 240), 2.0f);
            sdl->AddLine(to_sc(Ls, H), to_sc(x_hi, H), IM_COL32(0x9C, 0xA6, 0xB4, 240), 2.0f);

            ImU32 arc_col = bishop_result_->is_safe ? IM_COL32(0x49, 0x9C, 0x6F, 245)
                          : (bishop_result_->fs_min >= 1.15 ? IM_COL32(0xCC, 0x96, 0x3E, 245)
                                                            : IM_COL32(0xC4, 0x57, 0x46, 245));
            for (size_t i = 0; i < bishop_result_->slices.size(); ++i) {
                const auto& sl = bishop_result_->slices[i];
                double xl = sl.x_mid - 0.5 * sl.width;
                double xr = sl.x_mid + 0.5 * sl.width;
                auto gy = [&](double x) { return (x <= 0.0) ? 0.0 : ((x >= Ls) ? H : x / m_safe); };
                auto ay = [&](double x) {
                    double u = bishop_result_->crit_radius * bishop_result_->crit_radius -
                               (x - bishop_result_->crit_cx) * (x - bishop_result_->crit_cx);
                    return bishop_result_->crit_cy - std::sqrt(std::max(0.0, u));
                };
                ImVec2 pl = to_sc(xl, ay(xl));
                ImVec2 pr = to_sc(xr, ay(xr));
                sdl->AddLine(pl, pr, arc_col, 2.4f);
                sdl->AddLine(to_sc(sl.x_mid, gy(sl.x_mid)), to_sc(sl.x_mid, ay(sl.x_mid)),
                             IM_COL32(0x63, 0xA4, 0xD8, 120), 1.0f);
            }
            char fbuf[64];
            std::snprintf(fbuf, sizeof(fbuf), "Bishop Fs_min = %.3f",
                          std::isfinite(bishop_result_->fs_min) ? bishop_result_->fs_min : 0.0);
            sdl->AddText(ImVec2(cp0.x + 8.0f, cp0.y + 4.0f), arc_col, fbuf);
        }
    }

    ImGui::Spacing();
    draw_section_bar("流域排洪水力与涵洞设计 (Rational + Manning)");
    ImGui::InputDouble("暴雨强度 q(mm/h)##sw", &stormwater_params_.rainfall_intensity_mm_hr, 5.0, 20.0, "%.1f");
    ImGui::InputDouble("径流系数 Ψ##sw", &stormwater_params_.runoff_coeff, 0.05, 0.1, "%.2f");
    ImGui::InputDouble("曼宁糙率 n##sw", &stormwater_params_.manning_n, 0.001, 0.005, "%.3f");
    ImGui::BeginDisabled(!can_tin);
    if (colored_button("计算流域汇水与涵洞尺寸", rgba(0x2B, 0x5B, 0x7A), rgba(0x36, 0x73, 0x99), rgba(0x20, 0x47, 0x60), ImVec2(-1, 0))) {
        run_stormwater_action();
    }
    ImGui::EndDisabled();
    if (stormwater_result_) {
        const auto& sw = *stormwater_result_;
        ImGui::TextWrapped("%s", sw.summary.c_str());

        // DrawList 梯形衬砌边沟水力断面图 + 悬停水深/过流检查
        float cw = std::max(160.0f, ImGui::GetContentRegionAvail().x);
        float ch = 92.0f;
        ImVec2 dp0 = ImGui::GetCursorScreenPos();
        ImVec2 dp1(dp0.x + cw, dp0.y + ch);
        ImGui::InvisibleButton("##ditch_section", ImVec2(cw, ch));
        bool ditch_hovered = ImGui::IsItemHovered();
        ImDrawList* ddl = ImGui::GetWindowDrawList();
        ddl->AddRectFilled(dp0, dp1, IM_COL32(0x16, 0x18, 0x1C, 255), 1.0f);
        ddl->AddRect(dp0, dp1, IM_COL32(0x38, 0x3C, 0x43, 255), 1.0f);

        const double H = std::max(0.3, sw.ditch_depth_m);
        const double hw = std::max(0.1, H - 0.20);
        const double b = std::max(0.3, sw.ditch_bottom_width_m);
        const double m = std::max(0.1, stormwater_params_.ditch_side_slope);
        const double top_w = b + 2.0 * m * H;
        const double water_w = b + 2.0 * m * hw;

        const float pad_x = 18.0f, pad_y = 14.0f;
        const float scx = (cw - 2.0f * pad_x) / static_cast<float>(top_w + 0.6);
        const float scy = (ch - pad_y - 24.0f) / static_cast<float>(H);
        const float cx = dp0.x + cw * 0.5f;
        const float yb = dp1.y - 12.0f;

        auto dpt = [&](double dx, double dy) -> ImVec2 {
            return ImVec2(cx + static_cast<float>(dx) * scx, yb - static_cast<float>(dy) * scy);
        };
        ImVec2 wl_l = dpt(-water_w * 0.5, hw);
        ImVec2 wl_r = dpt(water_w * 0.5, hw);
        ImVec2 bot_r = dpt(b * 0.5, 0.0);
        ImVec2 bot_l = dpt(-b * 0.5, 0.0);
        ddl->AddQuadFilled(wl_l, wl_r, bot_r, bot_l, IM_COL32(0x38, 0x7A, 0x99, 175));
        ddl->AddLine(wl_l, wl_r, IM_COL32(0x63, 0xB3, 0xD6, 235), 1.5f);

        ImVec2 top_l = dpt(-top_w * 0.5, H);
        ImVec2 top_r = dpt(top_w * 0.5, H);
        ddl->AddLine(dpt(-top_w * 0.5 - 0.25, H), top_l, IM_COL32(0x9C, 0xA6, 0xB4, 240), 2.0f);
        ddl->AddLine(top_l, bot_l, IM_COL32(0x9C, 0xA6, 0xB4, 240), 2.2f);
        ddl->AddLine(bot_l, bot_r, IM_COL32(0x9C, 0xA6, 0xB4, 240), 2.2f);
        ddl->AddLine(bot_r, top_r, IM_COL32(0x9C, 0xA6, 0xB4, 240), 2.2f);
        ddl->AddLine(top_r, dpt(top_w * 0.5 + 0.25, H), IM_COL32(0x9C, 0xA6, 0xB4, 240), 2.0f);

        char dbuf[128];
        std::snprintf(dbuf, sizeof(dbuf), "Qp=%.3fm³/s  DN%d  b=%.2fm  H=%.2fm",
                      sw.peak_discharge_m3s, sw.culvert_dn_mm, sw.ditch_bottom_width_m, sw.ditch_depth_m);
        ddl->AddText(ImVec2(dp0.x + 8.0f, dp0.y + 4.0f), IM_COL32(0xD8, 0xE0, 0xE8, 245), dbuf);
        if (ditch_hovered) {
            ImGui::BeginTooltip();
            ImGui::Text("汇水面积: %.3f ha | 汇流历时 tc: %.1f min", sw.total_catchment_ha, sw.tc_min);
            ImGui::Text("边沟设计流速: %.2f m/s | 圆管涵过流能力: %.3f m³/s",
                        sw.ditch_velocity_ms, sw.culvert_capacity_m3s);
            ImGui::Text("汇水盆地数: %d | 最长汇流路径: %.1f m", sw.basin_count, sw.longest_flow_path_m);
            ImGui::EndTooltip();
        }
    }

    ImGui::Spacing();
    draw_section_bar("绿色施工碳排放与借弃土平衡 (ESG)");
    ImGui::InputDouble("外借运距(km)##cb", &carbon_params_.borrow_dist_km, 0.5, 2.0, "%.1f");
    ImGui::InputDouble("外弃运距(km)##cb", &carbon_params_.spoil_dist_km, 0.5, 2.0, "%.1f");
    ImGui::InputDouble("碳价(元/tCO2e)##cb", &carbon_params_.carbon_price_per_ton, 10.0, 25.0, "%.0f");
    ImGui::BeginDisabled(!can_tin);
    if (colored_button("核算借弃土平衡与碳足迹", rgba(0x2F, 0x6B, 0x55), rgba(0x3C, 0x87, 0x6B), rgba(0x23, 0x52, 0x41), ImVec2(-1, 0))) {
        run_carbon_action();
    }
    ImGui::EndDisabled();
    if (carbon_result_) {
        const auto& cb = *carbon_result_;
        ImGui::TextWrapped("%s", cb.summary.c_str());

        double tot_c = std::max(cb.total_co2e_ton, 1e-9);
        float bw = std::max(140.0f, ImGui::GetContentRegionAvail().x);
        float bh = 18.0f;
        ImVec2 bp0 = ImGui::GetCursorScreenPos();
        ImDrawList* cdl = ImGui::GetWindowDrawList();
        const struct {
            const char* name;
            double co2;
            double diesel;
            ImU32 col;
        } segs[4] = {
            {"挖装", cb.co2e_excavation_t, cb.diesel_excavation_l, IM_COL32(0xC4, 0x57, 0x46, 240)},
            {"场内调配", cb.co2e_internal_haul_t, cb.diesel_internal_haul_l, IM_COL32(0x3B, 0x82, 0xA6, 240)},
            {"借弃外运", cb.co2e_external_t, cb.diesel_external_l, IM_COL32(0xCC, 0x96, 0x3E, 240)},
            {"碾压", cb.co2e_compaction_t, cb.diesel_compaction_l, IM_COL32(0x49, 0x9C, 0x6F, 240)},
        };
        ImGui::InvisibleButton("##carbon_bar", ImVec2(bw, bh));
        bool bar_hovered = ImGui::IsItemHovered();
        float mx = ImGui::GetIO().MousePos.x;
        float xcur = bp0.x;
        const float x_end_max = bp0.x + bw;
        bool tooltip_shown = false;
        for (int i = 0; i < 4; ++i) {
            double seg_co2 = std::isfinite(segs[i].co2) ? std::max(0.0, segs[i].co2) : 0.0;
            float seg_w = bw * static_cast<float>(seg_co2 / tot_c);
            float xnext = std::min(x_end_max, xcur + seg_w);
            if (xnext - xcur > 0.5f) {
                cdl->AddRectFilled(ImVec2(xcur, bp0.y), ImVec2(xnext, bp0.y + bh), segs[i].col);
            }
            if (bar_hovered && !tooltip_shown && mx >= xcur && mx <= std::min(x_end_max, xcur + std::max(seg_w, 2.0f))) {
                tooltip_shown = true;
                ImGui::BeginTooltip();
                ImGui::Text("%s阶段: %.3f tCO2e (柴油 %.1f L, %.1f%%)",
                            segs[i].name, seg_co2, segs[i].diesel, seg_co2 / tot_c * 100.0);
                ImGui::Text("总柴油: %.1f L | 场内回用率: %.1f%% | 碳成本: ¥%.0f",
                            cb.total_diesel_l, cb.reuse_ratio_pct, cb.carbon_cost);
                ImGui::EndTooltip();
            }
            xcur = xnext;
        }
        cdl->AddRect(bp0, ImVec2(bp0.x + bw, bp0.y + bh), IM_COL32(0x38, 0x3C, 0x43, 255));
    }

    ImGui::Spacing();
    draw_section_bar("调蓄池/库容水位曲线 (Storage Curve)");
    ImGui::InputDouble("目标调蓄库容(m³)##st", &storage_target_vol_, 100.0, 500.0, "%.0f");
    ImGui::BeginDisabled(!can_tin);
    if (colored_button("计算库容-面积-水位曲线", rgba(0x28, 0x5E, 0x7A), rgba(0x33, 0x78, 0x9C), rgba(0x1E, 0x4A, 0x60), ImVec2(-1, 0))) {
        run_storage_curve_action();
    }
    ImGui::EndDisabled();
    if (storage_result_ && storage_result_->points.size() >= 2) {
        const auto& st = *storage_result_;
        ImGui::TextWrapped("%s", st.summary.c_str());
        float cw = std::max(160.0f, ImGui::GetContentRegionAvail().x);
        float ch = std::round(96.0f * dpi);
        ImVec2 sp0 = ImGui::GetCursorScreenPos();
        ImVec2 sp1(sp0.x + cw, sp0.y + ch);
        ImGui::InvisibleButton("##storage_canvas", ImVec2(cw, ch));
        bool st_hov = ImGui::IsItemHovered();
        ImDrawList* sdl = ImGui::GetWindowDrawList();
        sdl->AddRectFilled(sp0, sp1, IM_COL32(0x16, 0x18, 0x1C, 255), 1.0f);
        sdl->AddRect(sp0, sp1, pal.border_u32, 1.0f);

        double vmax = std::max(finite_or(st.max_storage_m3, 0.0), 1.0);
        double amax = std::max(finite_or(st.max_flooded_area_m2, 0.0), 1.0);
        double zmin_s = finite_or(st.z_min, 0.0);
        double zspan = std::max(finite_or(st.z_max, zmin_s) - zmin_s, 1e-3);
        const float pad = 10.0f;
        const float pw = cw - 2.0f * pad;
        const float ph = std::max(10.0f, ch - 2.0f * pad - 14.0f * dpi);

        auto pt_v = [&](const StorageCurvePoint& pt) -> ImVec2 {
            float fx = std::clamp(static_cast<float>((finite_or(pt.elevation, zmin_s) - zmin_s) / zspan), 0.0f, 1.0f);
            float fy = std::clamp(static_cast<float>(finite_or(pt.storage_volume_m3, 0.0) / vmax), 0.0f, 1.0f);
            return ImVec2(sp0.x + pad + fx * pw, sp1.y - pad - fy * ph);
        };
        auto pt_a = [&](const StorageCurvePoint& pt) -> ImVec2 {
            float fx = std::clamp(static_cast<float>((finite_or(pt.elevation, zmin_s) - zmin_s) / zspan), 0.0f, 1.0f);
            float fy = std::clamp(static_cast<float>(finite_or(pt.flooded_area_m2, 0.0) / amax), 0.0f, 1.0f);
            return ImVec2(sp0.x + pad + fx * pw, sp1.y - pad - fy * ph);
        };
        for (size_t i = 1; i < st.points.size(); ++i) {
            sdl->AddLine(pt_a(st.points[i - 1]), pt_a(st.points[i]), IM_COL32(0x63, 0xB3, 0xD6, 175), 1.5f);
            sdl->AddLine(pt_v(st.points[i - 1]), pt_v(st.points[i]), IM_COL32(0xCC, 0x96, 0x3E, 240), 2.2f);
        }
        if (st.target_reached && std::isfinite(st.target_water_level)) {
            float tx = sp0.x + pad + std::clamp(static_cast<float>((st.target_water_level - zmin_s) / zspan), 0.0f, 1.0f) * pw;
            sdl->AddLine(ImVec2(tx, sp0.y + 18.0f), ImVec2(tx, sp1.y - pad), IM_COL32(0x49, 0x9C, 0x6F, 220), 1.3f);
        }
        char sbuf[128];
        std::snprintf(sbuf, sizeof(sbuf), "Vmax=%.0fm³  设计水位=%.2fm",
                      finite_or(st.max_storage_m3, 0.0), finite_or(st.target_water_level, 0.0));
        sdl->AddText(ImVec2(sp0.x + 8.0f, sp0.y + 4.0f), IM_COL32(0xD8, 0xE0, 0xE8, 245), sbuf);

        if (st_hov) {
            float frac = std::clamp((ImGui::GetIO().MousePos.x - (sp0.x + pad)) / std::max(pw, 1.0f), 0.0f, 1.0f);
            size_t idx = std::min(st.points.size() - 1, static_cast<size_t>(std::llround(frac * static_cast<float>(st.points.size() - 1))));
            const auto& hp = st.points[idx];
            ImGui::BeginTooltip();
            ImGui::Text("水位高程: %.2f m | 淹没面积: %.1f m² | 库容: %.1f m³",
                        hp.elevation, hp.flooded_area_m2, hp.storage_volume_m3);
            ImGui::EndTooltip();
        }
    }

    ImGui::Spacing();
    draw_section_bar("建筑场坪放坡与自动平场 (Building Pad)");
    ImGui::Checkbox("自动求解零平衡正负零 (FFE)##pad", &pad_params_.auto_balance_ffe);
    if (!pad_params_.auto_balance_ffe) {
        ImGui::InputDouble("正负零 FFE(m)##pad", &pad_params_.ffe_elevation, 0.2, 1.0, "%.2f");
    }
    ImGui::InputDouble("挖方边坡 1:m##pad", &pad_params_.cut_slope_ratio, 0.1, 0.25, "%.2f");
    ImGui::InputDouble("填方边坡 1:m##pad", &pad_params_.fill_slope_ratio, 0.1, 0.25, "%.2f");
    ImGui::BeginDisabled(!can_4);
    if (colored_button("计算场坪放坡与坡脚线", rgba(0x52, 0x5C, 0x7A), rgba(0x66, 0x73, 0x99), rgba(0x41, 0x4A, 0x63), ImVec2(-1, 0))) {
        run_pad_grading_action();
    }
    ImGui::EndDisabled();
    if (pad_result_) {
        ImGui::TextWrapped("%s", pad_result_->summary.c_str());
    }

    ImGui::Spacing();
    draw_section_bar("施工放样清单与四参数配准 (Stakeout & Helmert)");
    ImGui::InputDouble("控制网桩距(m)##stk", &stakeout_grid_spacing_, 5.0, 10.0, "%.1f");
    {
        const float bw2 = split_button_width(2);
        ImGui::BeginDisabled(!can_tin);
        if (ImGui::Button("生成放样清单", ImVec2(bw2, 0))) run_stakeout_action();
        ImGui::EndDisabled();
        ImGui::SameLine();
        ImGui::BeginDisabled(busy || (!stakeout_result_ && !can_tin));
        if (ImGui::Button("导出放样 CSV", ImVec2(-1, 0))) action_export_stakeout_csv();
        ImGui::EndDisabled();
    }
    if (ImGui::Button("Helmert 四参数配准验证", ImVec2(-1, 0))) run_helmert_demo_action();
    if (stakeout_result_) {
        ImGui::TextWrapped("%s", stakeout_result_->summary.c_str());
    }
    if (helmert_result_) {
        ImGui::TextWrapped("%s", helmert_result_->summary.c_str());
    }

    ImGui::Spacing();
    draw_section_bar("市政管沟土方与放坡支护 (Pipe Trench)");
    ImGui::InputDouble("管径 DN(m)##tr", &trench_params_.pipe_diameter_m, 0.1, 0.2, "%.2f");
    ImGui::InputDouble("边坡 1:m##tr", &trench_params_.side_slope_ratio, 0.1, 0.25, "%.2f");
    ImGui::InputDouble("支护深限(m)##tr", &trench_params_.shoring_depth_threshold_m, 0.5, 1.0, "%.1f");
    ImGui::InputDouble("最小覆土(m)##tr", &trench_params_.min_cover_m, 0.1, 0.5, "%.2f");
    {
        const float bw2 = split_button_width(2);
        ImGui::BeginDisabled(!can_4);
        if (colored_button("计算管沟开挖/回填/支护", rgba(0x1E, 0x62, 0x7A), rgba(0x28, 0x7E, 0x9C), rgba(0x16, 0x4C, 0x60), ImVec2(bw2, 0))) {
            run_trench_action();
        }
        ImGui::EndDisabled();
        ImGui::SameLine();
        ImGui::BeginDisabled(busy || (!trench_result_ && !can_4));
        if (ImGui::Button("导出管沟 CSV", ImVec2(-1, 0))) action_export_trench_csv();
        ImGui::EndDisabled();
    }
    if (trench_result_ && trench_result_->stations.size() >= 2) {
        const auto& tr = *trench_result_;
        ImGui::TextWrapped("%s", tr.summary.c_str());
        float cw = std::max(160.0f, ImGui::GetContentRegionAvail().x);
        float ch = std::round(92.0f * dpi);
        ImVec2 tp0 = ImGui::GetCursorScreenPos();
        ImVec2 tp1(tp0.x + cw, tp0.y + ch);
        ImGui::InvisibleButton("##trench_profile_canvas", ImVec2(cw, ch));
        bool tr_hov = ImGui::IsItemHovered();
        ImDrawList* tdl = ImGui::GetWindowDrawList();
        tdl->AddRectFilled(tp0, tp1, IM_COL32(0x16, 0x18, 0x1C, 255), 1.0f);
        tdl->AddRect(tp0, tp1, pal.border_u32, 1.0f);

        double zmin = 1e18, zmax = -1e18;
        for (const auto& s : tr.stations) {
            if (std::isfinite(s.trench_bottom_z)) zmin = std::min(zmin, s.trench_bottom_z);
            if (std::isfinite(s.natural_z)) zmax = std::max(zmax, s.natural_z);
        }
        if (!(zmin < zmax)) { zmin = 0.0; zmax = 1.0; }
        double zspan = std::max(zmax - zmin, 0.5);
        double lspan = std::max(finite_or(tr.total_length_m, 1.0), 1.0);
        const float pad = 10.0f;
        const float pw = cw - 2.0f * pad;
        const float ph = std::max(10.0f, ch - 2.0f * pad - 14.0f * dpi);
        auto to_pt = [&](double s, double z) -> ImVec2 {
            float fx = std::clamp(static_cast<float>(finite_or(s, 0.0) / lspan), 0.0f, 1.0f);
            float fy = std::clamp(static_cast<float>((finite_or(z, zmin) - zmin) / zspan), 0.0f, 1.0f);
            return ImVec2(tp0.x + pad + fx * pw, tp1.y - pad - fy * ph);
        };
        for (size_t i = 1; i < tr.stations.size(); ++i) {
            const auto& a = tr.stations[i - 1];
            const auto& b = tr.stations[i];
            tdl->AddLine(to_pt(a.chainage, a.natural_z), to_pt(b.chainage, b.natural_z), IM_COL32(0x49, 0x9C, 0x6F, 235), 2.0f);
            tdl->AddLine(to_pt(a.chainage, a.invert_z), to_pt(b.chainage, b.invert_z), IM_COL32(0x38, 0xBD, 0xF8, 220), 1.6f);
            ImU32 bot_col = (a.shored || b.shored) ? IM_COL32(0xF4, 0x3F, 0x5E, 240) : IM_COL32(0xCC, 0x96, 0x3E, 230);
            tdl->AddLine(to_pt(a.chainage, a.trench_bottom_z), to_pt(b.chainage, b.trench_bottom_z), bot_col, 2.0f);
        }
        char tbuf[128];
        std::snprintf(tbuf, sizeof(tbuf), "L=%.1fm 挖%.0fm³ 支护%.0fm²",
                      finite_or(tr.total_length_m, 0.0), finite_or(tr.excavation_m3, 0.0), finite_or(tr.shoring_area_m2, 0.0));
        tdl->AddText(ImVec2(tp0.x + 8.0f, tp0.y + 4.0f), IM_COL32(0xD8, 0xE0, 0xE8, 245), tbuf);

        if (tr_hov) {
            float frac = std::clamp((ImGui::GetIO().MousePos.x - (tp0.x + pad)) / std::max(pw, 1.0f), 0.0f, 1.0f);
            size_t idx = std::min(tr.stations.size() - 1, static_cast<size_t>(std::llround(frac * static_cast<float>(tr.stations.size() - 1))));
            const auto& hs = tr.stations[idx];
            ImGui::BeginTooltip();
            ImGui::Text("桩号 K0+%.1f | 挖深: %.2f m | 覆土: %.2f m | %s",
                        hs.chainage, hs.depth_m, hs.cover_m, hs.shored ? "需钢板桩支护" : "放坡明挖");
            ImGui::EndTooltip();
        }
    }

    ImGui::Spacing();
    draw_section_bar("两期实测进度结算与超挖审计 (Progress Audit)");
    ImGui::BeginDisabled(!can_tin);
    if (colored_button("执行两期实测进度与超挖审计", rgba(0x3E, 0x5E, 0x8A), rgba(0x4E, 0x76, 0xAD), rgba(0x2E, 0x47, 0x69), ImVec2(-1, 0))) {
        run_progress_audit_action();
    }
    ImGui::EndDisabled();
    if (progress_result_ && progress_result_->evaluated_area_m2 > 0.0) {
        const auto& pr = *progress_result_;
        ImGui::TextWrapped("%s", pr.summary.c_str());
        float frac = static_cast<float>(std::clamp(finite_or(pr.overall_completion_pct, 0.0) / 100.0, 0.0, 1.0));
        char pbuf[128];
        std::snprintf(pbuf, sizeof(pbuf), "工程结算进度 %.1f%% (¥%.0f)",
                      finite_or(pr.overall_completion_pct, 0.0), finite_or(pr.stage_payable_cost, 0.0));
        ImGui::ProgressBar(frac, ImVec2(-1, 0), pbuf);
        if (pr.over_cut_m3 > 1e-2 || pr.over_fill_m3 > 1e-2) {
            ImGui::TextColored(pal.cut,
                               "超挖/超填核减警示：超挖 %.1f m³ | 超填 %.1f m³",
                               pr.over_cut_m3, pr.over_fill_m3);
        }
    }

    ImGui::Spacing();
    draw_section_bar("料堆/渣土堆体体积测算 (Stockpile)");
    const char* mat_names[] = {"素土 (1.50 t/m³)", "碎石 (1.65 t/m³)", "河砂 (1.55 t/m³)", "原煤 (0.90 t/m³)"};
    const double mat_dens[] = {1.50, 1.65, 1.55, 0.90};
    if (ImGui::Combo("物料容重##sp", &stockpile_preset_idx_, mat_names, IM_ARRAYSIZE(mat_names))) {
        stockpile_preset_idx_ = std::clamp(stockpile_preset_idx_, 0, IM_ARRAYSIZE(mat_names) - 1);
        stockpile_params_.bulk_density_t_m3 = mat_dens[stockpile_preset_idx_];
        stockpile_params_.material_name = mat_names[stockpile_preset_idx_];
    }
    ImGui::InputDouble("物料单价(元/t)##sp", &stockpile_params_.unit_price_per_ton, 5.0, 20.0, "%.1f");
    ImGui::BeginDisabled(!can_4);
    if (colored_button("测算斜坡基底料堆体积与货值", rgba(0x82, 0x62, 0x26), rgba(0xA6, 0x7E, 0x33), rgba(0x63, 0x4A, 0x1C), ImVec2(-1, 0))) {
        run_stockpile_action();
    }
    ImGui::EndDisabled();
    if (stockpile_result_ && stockpile_result_->footprint_area_m2 > 0.0) {
        ImGui::TextWrapped("%s", stockpile_result_->summary.c_str());
    }

    ImGui::Spacing();
    draw_section_bar("360° 通视视域与光伏坡向适建性 (Viewshed & Solar)");
    {
        const float bw2 = split_button_width(2);
        ImGui::BeginDisabled(!can_tin);
        if (ImGui::Button("360° 视域覆盖分析", ImVec2(bw2, 0))) run_viewshed_action();
        ImGui::SameLine();
        if (ImGui::Button("光伏坡向适建评估", ImVec2(-1, 0))) run_solar_action();
        ImGui::EndDisabled();
    }
    if (viewshed_result_) {
        ImGui::TextWrapped("%s", viewshed_result_->summary.c_str());
    }
    if (solar_result_ && solar_result_->total_area_m2 > 0.0 && solar_result_->sectors.size() == 8) {
        const auto& sr = *solar_result_;
        ImGui::TextWrapped("%s", sr.summary.c_str());
        float cw = std::max(160.0f, ImGui::GetContentRegionAvail().x);
        float ch = std::round(128.0f * dpi);
        ImVec2 rp0 = ImGui::GetCursorScreenPos();
        ImVec2 rp1(rp0.x + cw, rp0.y + ch);
        ImGui::InvisibleButton("##solar_rose_canvas", ImVec2(cw, ch));
        bool rose_hov = ImGui::IsItemHovered();
        ImDrawList* rdl = ImGui::GetWindowDrawList();
        rdl->AddRectFilled(rp0, rp1, IM_COL32(0x16, 0x18, 0x1C, 255), 1.0f);
        rdl->AddRect(rp0, rp1, pal.border_u32, 1.0f);

        ImVec2 center(rp0.x + cw * 0.34f, rp0.y + ch * 0.52f);
        float max_r = std::min(44.0f * dpi, std::min(cw * 0.28f, ch * 0.36f));
        rdl->AddCircle(center, max_r, IM_COL32(0x45, 0x4C, 0x56, 180), 32, 1.0f);
        rdl->AddCircle(center, max_r * 0.5f, IM_COL32(0x35, 0x3B, 0x44, 150), 24, 1.0f);

        double max_pct = 1.0;
        for (const auto& sec : sr.sectors) max_pct = std::max(max_pct, finite_or(sec.area_pct, 0.0));

        constexpr float kPiF = 3.14159265f;
        for (int i = 0; i < 8; ++i) {
            const auto& sec = sr.sectors[static_cast<size_t>(i)];
            float rr = std::max(5.0f, max_r * std::clamp(static_cast<float>(finite_or(sec.area_pct, 0.0) / max_pct), 0.0f, 1.0f));
            float a0 = (static_cast<float>(i) * 45.0f - 20.0f - 90.0f) * kPiF / 180.0f;
            float a1 = (static_cast<float>(i) * 45.0f + 20.0f - 90.0f) * kPiF / 180.0f;
            ImVec2 p1(center.x + rr * std::cos(a0), center.y + rr * std::sin(a0));
            ImVec2 p2(center.x + rr * std::cos(a1), center.y + rr * std::sin(a1));
            bool is_south = (i >= 3 && i <= 5);
            ImU32 scol = is_south ? IM_COL32(0x22, 0xC5, 0x5E, 175) : IM_COL32(0xD8, 0xA2, 0x36, 155);
            rdl->AddTriangleFilled(center, p1, p2, scol);
        }
        rdl->AddText(ImVec2(center.x - 4.0f, center.y - max_r - 13.0f * dpi), IM_COL32(0xCB, 0xD5, 0xE1, 220), "N");
        rdl->AddText(ImVec2(center.x - 4.0f, center.y + max_r + 1.0f), IM_COL32(0x22, 0xC5, 0x5E, 235), "S");
        char solbuf[192];
        std::snprintf(solbuf, sizeof(solbuf), "优等区: %.1f%%\n主导坡向: %s\n装机: %.2f MWp\n%.0f MWh/yr",
                      finite_or(sr.optimal_area_pct, 0.0), sr.dominant_aspect.c_str(),
                      finite_or(sr.installable_mwp, 0.0), finite_or(sr.annual_mwh, 0.0));
        rdl->AddText(ImVec2(center.x + max_r + 14.0f * dpi, rp0.y + 18.0f * dpi), IM_COL32(0xD8, 0xE0, 0xE8, 245), solbuf);

        if (rose_hov) {
            ImVec2 mp = ImGui::GetIO().MousePos;
            double ang = std::atan2(mp.x - center.x, -(mp.y - center.y)) * 180.0 / 3.14159265;
            if (!std::isfinite(ang)) ang = 0.0;
            if (ang < 0.0) ang += 360.0;
            size_t si = static_cast<size_t>(std::floor((ang + 22.5) / 45.0)) % 8;
            const auto& hsec = sr.sectors[si];
            ImGui::BeginTooltip();
            ImGui::Text("方位 %s (%.0f°): 面积 %.1f m² (占比 %.1f%%) | 均坡 %.1f°",
                        hsec.label.c_str(), hsec.center_deg, hsec.area_m2, hsec.area_pct, hsec.avg_slope_deg);
            ImGui::EndTooltip();
        }
    }

    ImGui::Spacing();
    draw_section_bar("洪水淹没演进与风险分级 (Flood Inundation)");
    double cur_wl = std::isfinite(flood_water_level_) ? flood_water_level_ : avg_nat_z_;
    if (ImGui::InputDouble("蓄洪控制水位(m)##fl", &cur_wl, 0.2, 1.0, "%.2f")) {
        if (std::isfinite(cur_wl)) flood_water_level_ = cur_wl;
    }
    {
        const float bw2 = split_button_width(2);
        ImGui::BeginDisabled(!can_tin);
        if (colored_button("洪水淹没演进推演", rgba(0x0E, 0x62, 0x8F), rgba(0x16, 0x80, 0xBA), rgba(0x0A, 0x4A, 0x6E), ImVec2(bw2, 0))) {
            flood_water_level_ = cur_wl;
            run_flood_sim_action();
        }
        ImGui::SameLine();
        if (ImGui::Button("三维洪水视图", ImVec2(-1, 0))) {
            if (!flood_result_) {
                flood_water_level_ = cur_wl;
                run_flood_sim_action();
            }
            set_3d_view(true);
        }
        ImGui::EndDisabled();
    }
    if (flood_result_ && flood_result_->total_area_m2 > 0.0) {
        const auto& fl = *flood_result_;
        ImGui::TextWrapped("%s", fl.summary.c_str());
        if (fl.flooded_area_m2 > 0.0 && fl.risk_bands.size() == 4) {
            float cw = std::max(160.0f, ImGui::GetContentRegionAvail().x);
            float ch = std::round(22.0f * dpi);
            ImVec2 fp0 = ImGui::GetCursorScreenPos();
            ImVec2 fp1(fp0.x + cw, fp0.y + ch);
            ImGui::InvisibleButton("##flood_risk_bar", ImVec2(cw, ch));
            bool fl_hov = ImGui::IsItemHovered();
            ImDrawList* fdl = ImGui::GetWindowDrawList();
            const ImU32 bcols[4] = {
                IM_COL32(0x38, 0xBD, 0xF8, 230), IM_COL32(0x02, 0x84, 0xC7, 230),
                IM_COL32(0x1D, 0x4E, 0xD8, 230), IM_COL32(0x43, 0x38, 0xCA, 230)
            };
            float xcur = fp0.x;
            for (int i = 0; i < 4; ++i) {
                double pct = std::clamp(finite_or(fl.risk_bands[static_cast<size_t>(i)].area_pct, 0.0), 0.0, 100.0);
                float wseg = cw * static_cast<float>(pct / 100.0);
                if (wseg > 1.0f && xcur < fp1.x) {
                    fdl->AddRectFilled(ImVec2(xcur, fp0.y), ImVec2(std::min(fp1.x, xcur + wseg), fp1.y), bcols[i]);
                    xcur += wseg;
                }
            }
            fdl->AddRect(fp0, fp1, pal.border_u32, 1.0f);
            if (fl_hov) {
                ImGui::BeginTooltip();
                for (const auto& rb : fl.risk_bands) {
                    ImGui::Text("%s: %.1f m² (%.1f%%) | 水体 %.1f m³",
                                rb.label.c_str(), rb.area_m2, rb.area_pct, rb.volume_m3);
                }
                ImGui::EndTooltip();
            }
        }
    }

    ImGui::Spacing();
    draw_section_bar("分期分区施工计划与累计 S 曲线 (Phasing S-Curve)");
    ImGui::SliderInt("施工分期数##ph", &phasing_params_.num_phases, 2, 8);
    ImGui::InputDouble("日施工产能(m³/d)##ph", &phasing_params_.daily_capacity_m3, 200.0, 500.0, "%.0f");
    {
        const float bw2 = split_button_width(2);
        ImGui::BeginDisabled(!can_tin);
        if (colored_button("编排分期施工 S 曲线", rgba(0x2E, 0x62, 0x4A), rgba(0x3B, 0x7D, 0x5E), rgba(0x21, 0x4A, 0x38), ImVec2(bw2, 0))) {
            run_phasing_action();
        }
        ImGui::EndDisabled();
        ImGui::SameLine();
        ImGui::BeginDisabled(busy || (!phasing_result_ && !can_tin));
        if (ImGui::Button("导出分期 CSV", ImVec2(-1, 0))) action_export_phasing_csv();
        ImGui::EndDisabled();
    }
    if (phasing_result_ && !phasing_result_->phases.empty()) {
        const auto& ph = *phasing_result_;
        ImGui::TextWrapped("%s", ph.summary.c_str());
        float cw = std::max(160.0f, ImGui::GetContentRegionAvail().x);
        float ch = std::round(94.0f * dpi);
        ImVec2 pp0 = ImGui::GetCursorScreenPos();
        ImVec2 pp1(pp0.x + cw, pp0.y + ch);
        ImGui::InvisibleButton("##phasing_scurve_canvas", ImVec2(cw, ch));
        bool ph_hov = ImGui::IsItemHovered();
        ImDrawList* pdl = ImGui::GetWindowDrawList();
        pdl->AddRectFilled(pp0, pp1, IM_COL32(0x16, 0x18, 0x1C, 255), 1.0f);
        pdl->AddRect(pp0, pp1, pal.border_u32, 1.0f);

        const float pad = 10.0f;
        const float pw = cw - 2.0f * pad;
        const float chart_h = std::max(10.0f, ch - 2.0f * pad - 14.0f * dpi);
        const size_t np = ph.phases.size();
        const float slot = pw / static_cast<float>(np);
        double vmax = std::max(finite_or(ph.peak_phase_volume_m3, 0.0), 1.0);

        ImVec2 prev_s(0.0f, 0.0f);
        for (size_t i = 0; i < np; ++i) {
            const auto& zi = ph.phases[i];
            float x0 = pp0.x + pad + static_cast<float>(i) * slot;
            float cx = x0 + slot * 0.5f;
            float hc = std::clamp(static_cast<float>(finite_or(zi.cut_m3, 0.0) / vmax) * chart_h, 0.0f, chart_h);
            float hf = std::clamp(static_cast<float>(finite_or(zi.fill_m3, 0.0) / vmax) * chart_h, 0.0f, chart_h);
            pdl->AddRectFilled(ImVec2(cx - slot * 0.28f, pp1.y - pad - hc),
                               ImVec2(cx - 1.0f, pp1.y - pad), IM_COL32(0xDC, 0x5B, 0x4E, 200));
            pdl->AddRectFilled(ImVec2(cx + 1.0f, pp1.y - pad - hf),
                               ImVec2(cx + slot * 0.28f, pp1.y - pad), IM_COL32(0x2D, 0x9D, 0xA8, 200));
            float cum_frac = static_cast<float>(std::clamp(finite_or(zi.cum_volume_pct, 0.0), 0.0, 100.0) / 100.0);
            ImVec2 cur_s(cx, pp1.y - pad - cum_frac * chart_h);
            if (i > 0) pdl->AddLine(prev_s, cur_s, IM_COL32(0xFA, 0xCC, 0x15, 240), 2.2f);
            pdl->AddCircleFilled(cur_s, 3.0f, IM_COL32(0xFA, 0xCC, 0x15, 255));
            prev_s = cur_s;
        }
        pdl->AddText(ImVec2(pp0.x + 8.0f, pp0.y + 4.0f), IM_COL32(0xD8, 0xE0, 0xE8, 245), "分期挖填柱 + 累计 S 曲线");
        if (ph_hov) {
            float fx = std::clamp((ImGui::GetIO().MousePos.x - (pp0.x + pad)) / std::max(pw, 1.0f), 0.0f, 0.999f);
            size_t idx = std::min(np - 1, static_cast<size_t>(fx * static_cast<float>(np)));
            const auto& hz = ph.phases[idx];
            ImGui::BeginTooltip();
            ImGui::Text("%s: 挖 %.1f m³ / 填 %.1f m³ | 工期 %.1f 天 | 累计进度 %.1f%% (¥%.0f)",
                        hz.name.c_str(), hz.cut_m3, hz.fill_m3, hz.duration_days, hz.cum_volume_pct, hz.cum_cost);
            ImGui::EndTooltip();
        }
    }

    ImGui::Spacing();
    draw_section_bar("地质钻孔 IDW 三维基岩与爆破算量 (Borehole Bedrock)");
    ImGui::BeginDisabled(!can_tin && !has_res);
    if (colored_button("钻孔 IDW 基岩分层与爆破核算", rgba(0x63, 0x4E, 0x7A), rgba(0x7C, 0x62, 0x99), rgba(0x4D, 0x3C, 0x60), ImVec2(-1, 0))) {
        run_borehole_action();
    }
    ImGui::EndDisabled();
    if (borehole_result_ && borehole_result_->borehole_count > 0) {
        const auto& bh = *borehole_result_;
        ImGui::TextWrapped("%s", bh.summary.c_str());
        double tot = std::max(finite_or(bh.total_cut_m3, 0.0), 1e-6);
        float cw = std::max(160.0f, ImGui::GetContentRegionAvail().x);
        float ch = std::round(18.0f * dpi);
        ImVec2 bp0 = ImGui::GetCursorScreenPos();
        ImVec2 bp1(bp0.x + cw, bp0.y + ch);
        ImGui::InvisibleButton("##bh_strata_bar", ImVec2(cw, ch));
        ImDrawList* bdl = ImGui::GetWindowDrawList();
        float ws = std::clamp(cw * static_cast<float>(finite_or(bh.soil_cut_m3, 0.0) / tot), 0.0f, cw);
        float ww = std::clamp(cw * static_cast<float>(finite_or(bh.weathered_rock_cut_m3, 0.0) / tot), 0.0f, cw - ws);
        bdl->AddRectFilled(bp0, ImVec2(bp0.x + ws, bp1.y), IM_COL32(0xB4, 0x8A, 0x4E, 230));
        bdl->AddRectFilled(ImVec2(bp0.x + ws, bp0.y), ImVec2(bp0.x + ws + ww, bp1.y), IM_COL32(0xD9, 0x77, 0x06, 230));
        bdl->AddRectFilled(ImVec2(bp0.x + ws + ww, bp0.y), bp1, IM_COL32(0xDC, 0x26, 0x26, 230));
        bdl->AddRect(bp0, bp1, pal.border_u32, 1.0f);
        if (ImGui::IsItemHovered()) {
            ImGui::BeginTooltip();
            ImGui::Text("一般土方: %.1f m³ | 风化岩: %.1f m³ | 坚硬岩爆破: %.1f m³ (总造价 ¥%.0f)",
                        bh.soil_cut_m3, bh.weathered_rock_cut_m3, bh.hard_rock_cut_m3, bh.total_excavation_cost);
            ImGui::EndTooltip();
        }
    }

    ImGui::EndChild();
}

void CassApp::render_tab_ai() {
    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    const float dpi = current_dpi_scale();
    const bool busy = is_async_busy();
    const bool bad_bnd = has_degenerate_boundary();
    const bool can_tin = !busy && finite_point_count_ >= 3 && !bad_bnd;
    const bool can_4 = !busy && finite_point_count_ >= 4 && !bad_bnd;
    const bool can_5 = !busy && finite_point_count_ >= 5;

    ImGui::BeginChild("##tab_ai_scroll", ImVec2(0, 0), ImGuiChildFlags_None);

    ImGui::BeginDisabled(!can_4);
    if (colored_button("一键工程诊断与方案优化",
                       rgba(0x2D, 0x5D, 0x8C), rgba(0x3B, 0x74, 0xAB), rgba(0x23, 0x4A, 0x70),
                       ImVec2(-1, std::round(30.0f * dpi)))) {
        run_ai_full_workflow_action();
    }
    ImGui::EndDisabled();
    cad_tooltip(can_4 ? "一键执行粗差体检、费用联合优化、不确定度评定与排水分析"
                      : "需至少 4 个有效测点且边界非退化");

    if (health_report_) {
        float frac = std::clamp(static_cast<float>(health_report_->health_score) / 100.0f, 0.0f, 1.0f);
        ImVec4 bar_col = canvas_.dark_mode
                             ? ((health_report_->health_score >= 90) ? rgba(0x16, 0x65, 0x34)
                                : (health_report_->health_score >= 70) ? rgba(0x9A, 0x44, 0x04)
                                                                       : rgba(0x99, 0x1B, 0x1B))
                             : ((health_report_->health_score >= 90) ? rgba(0x86, 0xEF, 0xAC)
                                : (health_report_->health_score >= 70) ? rgba(0xFD, 0xE6, 0x8A)
                                                                       : rgba(0xFC, 0xA5, 0xA5));
        ImGui::PushStyleColor(ImGuiCol_PlotHistogram, bar_col);
        char hbuf[96];
        std::snprintf(hbuf, sizeof(hbuf), "场地数据健康分: %d / 100", health_report_->health_score);
        ImGui::ProgressBar(frac, ImVec2(-1, std::round(18.0f * dpi)), hbuf);
        ImGui::PopStyleColor();
    }

    ImGui::Spacing();
    draw_section_bar("1. 设计面-土方调配联合费用优化");
    ImGui::InputDouble("挖方单价(元/m³)", &cost_params_.cut_unit_cost, 1.0, 5.0, "%.1f");
    ImGui::InputDouble("填方单价(元/m³)", &cost_params_.fill_unit_cost, 1.0, 5.0, "%.1f");
    ImGui::InputDouble("运距单价(元/100m)", &cost_params_.haul_per_m3_100m, 0.5, 2.0, "%.1f");
    ImGui::InputDouble("外运单价(元/m³)", &cost_params_.export_unit_cost, 1.0, 5.0, "%.1f");
    ImGui::InputDouble("借土单价(元/m³)", &cost_params_.borrow_unit_cost, 1.0, 5.0, "%.1f");
    ImGui::InputDouble("最大坡度约束(%)", &opt_constraints_.max_slope_x, 0.5, 1.0, "%.1f");
    opt_constraints_.max_slope_y = opt_constraints_.max_slope_x;
    ImGui::InputDouble("最小排水坡(%)", &opt_constraints_.min_drain_slope_pct, 0.1, 0.5, "%.2f");

    {
        const float bw2 = split_button_width(2);
        ImGui::BeginDisabled(!can_tin);
        if (colored_button("开始联合费用优化", rgba(0x16, 0x7A, 0x55), rgba(0x1D, 0x99, 0x6B), rgba(0x12, 0x63, 0x45), ImVec2(bw2, 0))) {
            run_grade_optimization_action();
        }
        ImGui::SameLine();
        if (ImGui::Button("多目标 Pareto", ImVec2(-1, 0))) {
            run_pareto_action();
        }
        ImGui::EndDisabled();
    }
    if (grade_opt_result_) {
        const auto& g = *grade_opt_result_;
        ImGuiTableFlags tf = ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg | ImGuiTableFlags_SizingStretchSame;
        if (ImGui::BeginTable("##grade_cmp_tbl", 4, tf)) {
            ImGui::TableSetupColumn("方案", ImGuiTableColumnFlags_WidthStretch);
            ImGui::TableSetupColumn("总费用(元)", ImGuiTableColumnFlags_WidthFixed, std::round(76.0f * dpi));
            ImGui::TableSetupColumn("坡度ix/iy%", ImGuiTableColumnFlags_WidthFixed, std::round(74.0f * dpi));
            ImGui::TableSetupColumn("节费", ImGuiTableColumnFlags_WidthFixed, std::round(48.0f * dpi));
            ImGui::TableHeadersRow();
            auto row = [&](const GradePlanSummary& s, const char* sav_str, bool hl) {
                ImGui::TableNextRow();
                ImGui::TableSetColumnIndex(0);
                if (hl) ImGui::TextColored(pal.success, "%s", s.label.c_str());
                else ImGui::Text("%s", s.label.c_str());
                ImGui::TableSetColumnIndex(1); ImGui::Text("%s", format_num(s.total_cost, 0).c_str());
                ImGui::TableSetColumnIndex(2); ImGui::Text("%.2f/%.2f", s.plane.slope_x, s.plane.slope_y);
                ImGui::TableSetColumnIndex(3); ImGui::Text("%s", sav_str);
            };
            row(g.flat_balance, "--", false);
            row(g.best_fit, "--", false);
            char sbuf[48];
            std::snprintf(sbuf, sizeof(sbuf), "%.1f%%", finite_or(g.savings_pct_vs_flat, 0.0));
            row(g.optimized, sbuf, true);
            ImGui::EndTable();
        }
        ImGui::BeginDisabled(busy);
        if (colored_button("一键采纳 AI 最优斜面并重算", rgba(0x23, 0x5C, 0x9F), rgba(0x2E, 0x73, 0xC4), rgba(0x1C, 0x4B, 0x82), ImVec2(-1, 0))) {
            apply_optimized_plane_action();
        }
        ImGui::EndDisabled();
    }
    if (pareto_result_ && !pareto_result_->plans.empty()) {
        ImGui::TextWrapped("%s (点击行一键采纳)", pareto_result_->summary.c_str());
        ImGuiTableFlags ptf = ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg | ImGuiTableFlags_SizingStretchSame;
        if (ImGui::BeginTable("##pareto_tbl", 4, ptf)) {
            ImGui::TableSetupColumn("策略", ImGuiTableColumnFlags_WidthStretch);
            ImGui::TableSetupColumn("总费用", ImGuiTableColumnFlags_WidthFixed, std::round(70.0f * dpi));
            ImGui::TableSetupColumn("挖填方m³", ImGuiTableColumnFlags_WidthFixed, std::round(70.0f * dpi));
            ImGui::TableSetupColumn("坡度%", ImGuiTableColumnFlags_WidthFixed, std::round(46.0f * dpi));
            ImGui::TableHeadersRow();
            for (size_t i = 0; i < pareto_result_->plans.size(); ++i) {
                const auto& p = pareto_result_->plans[i];
                ImGui::TableNextRow();
                ImGui::TableSetColumnIndex(0);
                std::string lbl = p.tag + "##par" + std::to_string(i);
                if (ImGui::Selectable(lbl.c_str(), false, ImGuiSelectableFlags_SpanAllColumns) && !busy) {
                    apply_pareto_plan_action(i);
                }
                ImGui::TableSetColumnIndex(1); ImGui::Text("%s", format_num(p.summary.total_cost, 0).c_str());
                ImGui::TableSetColumnIndex(2); ImGui::Text("%s", format_num(p.total_moved_volume, 0).c_str());
                ImGui::TableSetColumnIndex(3); ImGui::Text("%.2f", p.slope_pct);
            }
            ImGui::EndTable();
        }
        ImGui::BeginDisabled(busy);
        if (ImGui::Button("导出 Pareto 方案 CSV", ImVec2(-1, 0))) {
            action_export_pareto_csv();
        }
        ImGui::EndDisabled();
    }

    ImGui::Spacing();
    draw_section_bar("2. 测点空间异常诊断 (点击定位)");
    {
        const float bw2 = split_button_width(2);
        ImGui::BeginDisabled(busy || project_.points.empty());
        if (ImGui::Button("检测异常测点", ImVec2(bw2, 0))) run_anomaly_diagnosis_action();
        ImGui::SameLine();
        if (ImGui::Button("一键局部修复", ImVec2(-1, 0))) clean_anomalies_action();
        ImGui::EndDisabled();
    }
    if (health_report_) {
        ImGui::TextWrapped("%s", health_report_->summary.c_str());
        if (!health_report_->anomalies.empty()) {
            ImGuiTableFlags tf = ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg |
                                 ImGuiTableFlags_ScrollY | ImGuiTableFlags_SizingStretchSame;
            if (ImGui::BeginTable("##anom_tbl", 3, tf, ImVec2(0, std::round(96.0f * dpi)))) {
                ImGui::TableSetupScrollFreeze(0, 1);
                ImGui::TableSetupColumn("点号", ImGuiTableColumnFlags_WidthFixed, std::round(62.0f * dpi));
                ImGui::TableSetupColumn("残差(m)", ImGuiTableColumnFlags_WidthFixed, std::round(62.0f * dpi));
                ImGui::TableSetupColumn("诊断说明", ImGuiTableColumnFlags_WidthStretch);
                ImGui::TableHeadersRow();
                for (size_t i = 0; i < health_report_->anomalies.size(); ++i) {
                    const auto& a = health_report_->anomalies[i];
                    ImGui::TableNextRow();
                    ImGui::TableSetColumnIndex(0);
                    std::string lbl = a.point_id + "##anom" + std::to_string(i);
                    if (ImGui::Selectable(lbl.c_str(), false, ImGuiSelectableFlags_SpanAllColumns)) {
                        canvas_.focus_point(a.x, a.y, 40.0);
                        status_text_ = "已定位异常点 " + a.point_id + ": " + a.reason;
                    }
                    ImGui::TableSetColumnIndex(1);
                    ImGui::TextColored(pal.cut, "%+.2f", a.residual);
                    ImGui::TableSetColumnIndex(2);
                    ImGui::TextUnformatted(a.reason.c_str());
                }
                ImGui::EndTable();
            }
        }
    }

    ImGui::Spacing();
    draw_section_bar("3. 不确定度评定 & 补测点推荐");
    if (ImGui::InputDouble("测量中误差 σm(m)", &measure_sigma_, 0.01, 0.05, "%.3f")) {
        measure_sigma_ = std::max(0.0, finite_or(measure_sigma_, 0.03));
    }
    if (ImGui::InputDouble("空间相关长度 L(m)", &corr_length_m_, 5.0, 20.0, "%.1f")) {
        corr_length_m_ = std::max(0.0, finite_or(corr_length_m_, 0.0));
    }
    ImGui::SliderInt("推荐补测点数", &recommend_count_, 3, 20);
    ImGui::BeginDisabled(!can_4);
    if (ImGui::Button("评定不确定度并推荐补测点", ImVec2(-1, 0))) run_uncertainty_action();
    ImGui::EndDisabled();
    if (uncertainty_report_) {
        const auto& u = *uncertainty_report_;
        ImGui::Text("挖方 95%%区间: %s ± %s m³ (±%.1f%%)",
                    format_num(u.cut_corrected, 1).c_str(), format_num(u.cut_ci95, 1).c_str(), u.cut_rel_ci95_pct);
        if (u.fill_corrected >= 1.0 && u.fill_rel_ci95_pct <= 200.0) {
            ImGui::Text("填方 95%%区间: %s ± %s m³ (±%.1f%%)",
                        format_num(u.fill_corrected, 1).c_str(), format_num(u.fill_ci95, 1).c_str(), u.fill_rel_ci95_pct);
        } else {
            ImGui::Text("净方 95%%区间: %s ± %s m³ (微填 %.2f m³)",
                        format_num(u.net_corrected, 1).c_str(), format_num(u.net_ci95, 1).c_str(), u.fill_raw);
        }
        if (jacobian_report_) {
            const auto& j = *jacobian_report_;
            std::string idw_tag = (j.idw_boundary_points > 0)
                                      ? (", IDW " + format_num(j.idw_amplification, 3) + "x")
                                      : std::string();
            ImGui::TextColored(pal.fill,
                               "解析雅可比 95%%区间: ±%.2f m³ (‖α‖₂=%.1f m²%s)",
                               j.net_ci95_m3, j.coupled_net_norm_m2, idw_tag.c_str());
            if (!j.top_sensitive.empty()) {
                const auto& top = j.top_sensitive.front();
                ImGui::TextDisabled("最高敏测点: %s (∂V/∂z=%.1f m², 方差占比 %.1f%%)",
                                    top.point_id.c_str(), top.d_net_dz, top.variance_share_pct);
            }
            auto render_thin_layer_ui = [&pal]<typename J>(const J& jr) {
                if constexpr (requires(const J& r) {
                    r.analytical_false_fill_m3;
                    r.analytical_expected_fill_m3;
                    r.thin_layer_mean_depth_m;
                    r.thin_layer_local_sigma_ratio;
                    r.thin_layer_eta;
                    r.thin_layer_safe;
                }) {
                    const double h_bar = std::isfinite(jr.thin_layer_mean_depth_m) ? jr.thin_layer_mean_depth_m : 0.0;
                    const double false_fill = std::isfinite(jr.analytical_false_fill_m3) ? std::max(0.0, jr.analytical_false_fill_m3) : 0.0;
                    const double exp_fill = std::isfinite(jr.analytical_expected_fill_m3) ? std::max(0.0, jr.analytical_expected_fill_m3) : 0.0;
                    const double eta = std::isfinite(jr.thin_layer_eta) ? jr.thin_layer_eta : 0.0;
                    const double loc_ratio = std::isfinite(jr.thin_layer_local_sigma_ratio) ? jr.thin_layer_local_sigma_ratio : 0.0;
                    if (h_bar > 0.0 || false_fill > 0.0 || eta > 0.0 || loc_ratio > 0.0) {
                        const bool safe = jr.thin_layer_safe;
                        const ImVec4 badge_col = safe ? pal.success : pal.cut;
                        ImGui::Spacing();
                        ImGui::TextColored(badge_col, "薄层零线整流判别: %s",
                                           safe ? "安全（线性传播有效）" : "预警（存在零线整流偏差）");
                        ImGuiTableFlags tl_flags = ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg |
                                                   ImGuiTableFlags_SizingStretchSame;
                        if (ImGui::BeginTable("##thin_layer_card", 2, tl_flags)) {
                            ImGui::TableSetupColumn("指标", ImGuiTableColumnFlags_WidthStretch, 1.0f);
                            ImGui::TableSetupColumn("数值", ImGuiTableColumnFlags_WidthStretch, 1.0f);

                            ImGui::TableNextRow();
                            ImGui::TableSetColumnIndex(0);
                            ImGui::TextDisabled("平均高差厚度 h_avg");
                            if (h_bar >= 0.0005) {
                                ImGui::Text("%.3f m", h_bar);
                            } else {
                                ImGui::Text("< 0.001 m");
                            }
                            ImGui::TableSetColumnIndex(1);
                            ImGui::TextDisabled("信噪比 η = h_avg/σ_eff");
                            if (eta > 1e-6) {
                                ImGui::TextColored(badge_col, "%.2f", eta);
                            } else {
                                ImGui::TextColored(badge_col, "无噪声");
                            }

                            ImGui::TableNextRow();
                            ImGui::TableSetColumnIndex(0);
                            ImGui::TextDisabled("局部面内噪声比 σ_loc/σ_eff");
                            if (loc_ratio > 1e-6) {
                                ImGui::Text("%.3f", loc_ratio);
                            } else {
                                ImGui::TextDisabled("—");
                            }
                            ImGui::TableSetColumnIndex(1);
                            ImGui::TextDisabled("期望虚假填方 ΔV_rect");
                            if (false_fill >= 0.005) {
                                ImGui::TextColored(safe ? pal.text_primary : pal.cut,
                                                   "+%.2f m³", false_fill);
                            } else {
                                ImGui::Text("< 0.01 m³");
                            }

                            ImGui::TableNextRow();
                            ImGui::TableSetColumnIndex(0);
                            ImGui::TextDisabled("期望填方 E[V_fill]");
                            if (exp_fill >= 0.005) {
                                ImGui::Text("%.2f m³", exp_fill);
                            } else {
                                ImGui::Text("< 0.01 m³");
                            }
                            ImGui::TableSetColumnIndex(1);
                            ImGui::TextDisabled("判别阈值 (η >= 4)");
                            ImGui::TextColored(badge_col, "%s", safe ? "通过" : "需整流核验");

                            ImGui::EndTable();
                        }
                    }
                } else {
                    (void)pal;
                    (void)jr;
                }
            };
            render_thin_layer_ui(j);
        }
        if (!u.recommendations.empty()) {
            ImGuiTableFlags tf = ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg |
                                 ImGuiTableFlags_ScrollY | ImGuiTableFlags_SizingStretchSame;
            if (ImGui::BeginTable("##rec_tbl", 4, tf, ImVec2(0, std::round(178.0f * dpi)))) {
                ImGui::TableSetupScrollFreeze(0, 1);
                ImGui::TableSetupColumn("#", ImGuiTableColumnFlags_WidthFixed, std::round(30.0f * dpi));
                ImGui::TableSetupColumn("X", ImGuiTableColumnFlags_WidthStretch);
                ImGui::TableSetupColumn("Y", ImGuiTableColumnFlags_WidthStretch);
                ImGui::TableSetupColumn("估Z", ImGuiTableColumnFlags_WidthFixed, std::round(56.0f * dpi));
                ImGui::TableHeadersRow();
                for (const auto& r : u.recommendations) {
                    ImGui::TableNextRow();
                    ImGui::TableSetColumnIndex(0);
                    std::string lbl = "#" + std::to_string(r.rank);
                    if (ImGui::Selectable(lbl.c_str(), false, ImGuiSelectableFlags_SpanAllColumns)) {
                        canvas_.focus_point(r.x, r.y, 40.0);
                        status_text_ = "已定位建议补测 #" + std::to_string(r.rank);
                    }
                    ImGui::TableSetColumnIndex(1); ImGui::Text("%.1f", r.x);
                    ImGui::TableSetColumnIndex(2); ImGui::Text("%.1f", r.y);
                    ImGui::TableSetColumnIndex(3); ImGui::Text("%.2f", r.estimated_z);
                }
                ImGui::EndTable();
            }
        }
    }

    if (diagnosis_summary_ && !diagnosis_summary_->items.empty()) {
        ImGui::Spacing();
        draw_section_bar("4. AI 工程综合建议清单");
        for (const auto& it : diagnosis_summary_->items) {
            ImVec4 col = (it.level == 1) ? pal.cut
                       : (it.level == 2) ? pal.warning
                                         : pal.success;
            ImGui::TextColored(col, "• [%s]", it.title.c_str());
            ImGui::TextWrapped("  %s", it.detail.c_str());
        }
    }

    ImGui::Spacing();
    draw_section_bar("5. 变化显著性 / 保精度抽稀 / 排水积水");
    {
        const float bw3 = split_button_width(3);
        ImGui::BeginDisabled(!can_4);
        if (ImGui::Button("显著性LoD", ImVec2(bw3, 0))) run_significance_action();
        ImGui::EndDisabled();
        ImGui::SameLine();
        ImGui::BeginDisabled(!can_5);
        if (ImGui::Button("保精度抽稀", ImVec2(bw3, 0))) run_thinning_action(thin_tol_m_);
        ImGui::EndDisabled();
        ImGui::SameLine();
        ImGui::BeginDisabled(!can_tin);
        if (ImGui::Button("排水积水", ImVec2(-1, 0))) run_drainage_action(drain_min_slope_);
        ImGui::EndDisabled();
    }

    if (ImGui::InputDouble("抽稀容差(m)", &thin_tol_m_, 0.02, 0.1, "%.2f")) {
        thin_tol_m_ = std::max(0.01, finite_or(thin_tol_m_, 0.15));
    }
    if (ImGui::InputDouble("最小排水坡(%)", &drain_min_slope_, 0.1, 0.5, "%.2f")) {
        drain_min_slope_ = std::max(0.05, finite_or(drain_min_slope_, 0.3));
    }

    if (significance_report_) {
        ImGui::TextWrapped("%s", significance_report_->summary.c_str());
    }
    if (thinning_result_) {
        ImGui::TextWrapped("%s", thinning_result_->summary.c_str());
        if (thinning_result_->retained_count < thinning_result_->original_count &&
            thinning_result_->points.size() >= 3 &&
            count_finite_points(thinning_result_->points) >= 3) {
            ImGui::BeginDisabled(busy);
            if (ImGui::Button("应用抽稀结果到当前工程 (可Ctrl+Z撤销)", ImVec2(-1, 0))) {
                const bool had_res = result_.has_value();
                push_undo_snapshot(true);
                project_.points = thinning_result_->points;
                mark_dirty(true);
                reset_derived_results(true);
                update_point_stats();
                if (had_res) {
                    if (!run_calculation()) result_.reset();
                }
            }
            ImGui::EndDisabled();
        }
    }
    if (drainage_report_) {
        ImGui::TextWrapped("%s", drainage_report_->summary.c_str());
    }

    ImGui::Spacing();
    draw_section_bar("6. 智能决策报告与专题导出");
    {
        const float bw2 = split_button_width(2);
        ImGui::BeginDisabled(busy || (project_.points.empty() && !result_));
        if (ImGui::Button("导出 HTML 决策报告", ImVec2(bw2, 0))) action_export_ai_report_html();
        ImGui::EndDisabled();
        ImGui::SameLine();
        ImGui::BeginDisabled(busy || !uncertainty_report_ || uncertainty_report_->recommendations.empty());
        if (ImGui::Button("导出补测 CSV", ImVec2(-1, 0))) action_export_survey_rec_csv();
        ImGui::EndDisabled();
    }
    ImGui::BeginDisabled(busy || (!result_ && !health_report_ && !uncertainty_report_ && !haul_result_ && !slope_result_));
    if (ImGui::Button("导出 AI 专题 DXF 图层 (异常/补测/调配/放坡)", ImVec2(-1, 0))) {
        action_export_ai_dxf();
    }
    ImGui::EndDisabled();
    ImGui::BeginDisabled(busy || (!result_ && !can_tin));
    if (ImGui::Button("导出工程量报价表 CSV (BOQ)", ImVec2(-1, 0))) {
        action_export_boq_csv();
    }
    ImGui::EndDisabled();

    ImGui::Spacing();
    draw_section_bar("7. 标高-方量/综合费用敏感性曲线");
    ImGui::BeginDisabled(!can_tin);
    if (ImGui::Button("生成标高敏感性曲线 (17档)", ImVec2(-1, 0))) {
        run_sensitivity_action();
    }
    ImGui::EndDisabled();
    if (sensitivity_result_ && sensitivity_result_->points.size() >= 2) {
        const auto& pts = sensitivity_result_->points;
        ImGui::TextWrapped("%s", sensitivity_result_->summary.c_str());

        ImVec2 avail = ImGui::GetContentRegionAvail();
        float cw = std::max(180.0f, avail.x);
        float ch = std::round(128.0f * dpi);
        ImVec2 p0 = ImGui::GetCursorScreenPos();
        ImVec2 p1(p0.x + cw, p0.y + ch);
        ImDrawList* dl = ImGui::GetWindowDrawList();
        dl->AddRectFilled(p0, p1, IM_COL32(0x11, 0x15, 0x1C, 255), 3.0f);
        dl->AddRect(p0, p1, pal.border_u32, 3.0f);

        double max_vol = 1.0, max_cost = 1.0, min_cost = finite_or(pts[0].total_cost, 0.0);
        for (const auto& sp : pts) {
            max_vol = std::max({max_vol, finite_or(sp.cut_volume, 0.0), finite_or(sp.fill_volume, 0.0)});
            double sc = finite_or(sp.total_cost, min_cost);
            max_cost = std::max(max_cost, sc);
            min_cost = std::min(min_cost, sc);
        }
        double cost_span = std::max(1.0, max_cost - min_cost);
        double h0 = finite_or(pts.front().elevation, 0.0);
        double h1 = std::max(h0 + 1e-6, finite_or(pts.back().elevation, h0 + 1.0));
        auto map_x = [&](double h) {
            float fx = std::clamp(static_cast<float>((finite_or(h, h0) - h0) / (h1 - h0)), 0.0f, 1.0f);
            return p0.x + 8.0f + fx * (cw - 16.0f);
        };
        auto map_yv = [&](double v) {
            float fy = std::clamp(static_cast<float>(finite_or(v, 0.0) / max_vol), 0.0f, 1.0f);
            return p1.y - 10.0f - fy * std::max(10.0f, ch - 28.0f * dpi);
        };
        auto map_yc = [&](double c) {
            float fy = std::clamp(static_cast<float>((finite_or(c, min_cost) - min_cost) / cost_span), 0.0f, 1.0f);
            return p1.y - 10.0f - fy * std::max(10.0f, ch - 28.0f * dpi);
        };

        for (size_t i = 0; i + 1 < pts.size(); ++i) {
            float x0s = map_x(pts[i].elevation), x1s = map_x(pts[i + 1].elevation);
            dl->AddLine(ImVec2(x0s, map_yv(pts[i].cut_volume)), ImVec2(x1s, map_yv(pts[i + 1].cut_volume)),
                        IM_COL32(0xF8, 0x71, 0x71, 230), 1.8f);
            dl->AddLine(ImVec2(x0s, map_yv(pts[i].fill_volume)), ImVec2(x1s, map_yv(pts[i + 1].fill_volume)),
                        IM_COL32(0x38, 0xBD, 0xF8, 230), 1.8f);
            dl->AddLine(ImVec2(x0s, map_yc(pts[i].total_cost)), ImVec2(x1s, map_yc(pts[i + 1].total_cost)),
                        IM_COL32(0x4A, 0xDE, 0x80, 240), 2.2f);
        }
        float bx = map_x(sensitivity_result_->best_cost_elevation);
        dl->AddLine(ImVec2(bx, p0.y + 6), ImVec2(bx, p1.y - 6), IM_COL32(0xFA, 0xCC, 0x15, 200), 1.4f);
        dl->AddText(ImVec2(p0.x + 8.0f, p0.y + 4.0f), IM_COL32(0xF8, 0x71, 0x71, 240), "挖方");
        dl->AddText(ImVec2(p0.x + 42.0f * dpi, p0.y + 4.0f), IM_COL32(0x38, 0xBD, 0xF8, 240), "填方");
        dl->AddText(ImVec2(p0.x + 76.0f * dpi, p0.y + 4.0f), IM_COL32(0x4A, 0xDE, 0x80, 240), "总费用");
        ImGui::SetCursorScreenPos(p0);
        ImGui::InvisibleButton("##sens_hover", ImVec2(cw, ch));
        if (ImGui::IsItemHovered()) {
            ImVec2 mp = ImGui::GetIO().MousePos;
            double frac = std::clamp((mp.x - p0.x - 8.0) / std::max<double>(cw - 16.0, 1.0), 0.0, 1.0);
            double hq = h0 + frac * (h1 - h0);
            size_t bi = 0;
            double bd = 1e30;
            for (size_t i = 0; i < pts.size(); ++i) {
                double d = std::abs(finite_or(pts[i].elevation, h0) - hq);
                if (d < bd) { bd = d; bi = i; }
            }
            const auto& sp = pts[bi];
            float sx = map_x(sp.elevation);
            dl->AddLine(ImVec2(sx, p0.y + 4), ImVec2(sx, p1.y - 4), IM_COL32(0xE4, 0xE7, 0xEC, 175), 1.0f);
            dl->AddCircleFilled(ImVec2(sx, map_yc(sp.total_cost)), 3.8f, IM_COL32(0x6F, 0xBF, 0x8F, 255));
            ImGui::BeginTooltip();
            ImGui::Text("设计标高 H=%.2f m", sp.elevation);
            ImGui::Text("挖方: %.1f m³  |  填方: %.1f m³  |  净方: %+.1f m³",
                        sp.cut_volume, sp.fill_volume, sp.cut_volume - sp.fill_volume);
            ImGui::Text("估算综合总费用: ¥%.0f 元", sp.total_cost);
            ImGui::EndTooltip();
        }
        ImGui::Dummy(ImVec2(cw, 4.0f));
    }

    ImGui::Spacing();
    draw_section_bar("8. 多级台阶自适应优化 & 机械排班工期估算");
    ImGui::InputDouble("挡墙护坡(元/m2)", &wall_cost_per_m2_, 10.0, 50.0, "%.0f");
    ImGui::SliderInt("最大台阶级数", &multi_bench_max_k_, 2, 4);
    {
        const float bw2 = split_button_width(2);
        ImGui::BeginDisabled(!can_4);
        if (ImGui::Button("正交两级台阶", ImVec2(bw2, 0))) {
            run_stepped_platform_action();
        }
        ImGui::SameLine();
        if (ImGui::Button("主坡向多级台阶(DP)", ImVec2(-1, 0))) {
            run_multi_bench_action();
        }
        ImGui::EndDisabled();
    }
    if (stepped_result_) {
        ImGui::TextWrapped("%s", stepped_result_->summary.c_str());
    }
    if (multi_bench_result_) {
        ImGui::TextWrapped("%s", multi_bench_result_->summary.c_str());
        if (multi_bench_result_->bench_count >= 2) {
            ImGui::BeginDisabled(busy);
            if (colored_button("一键应用多级台阶到当前工程(可Ctrl+Z)", rgba(0x2D, 0x5D, 0x8C), rgba(0x3B, 0x74, 0xAB), rgba(0x23, 0x4A, 0x70), ImVec2(-1, 0))) {
                apply_multi_bench_action();
            }
            ImGui::EndDisabled();
        }
    }

    ImGui::InputDouble("目标工期(天)", &fleet_params_.target_days, 1.0, 5.0, "%.0f");
    ImGui::InputDouble("自卸车速(km/h)", &fleet_params_.truck_speed_kmh, 2.0, 5.0, "%.0f");
    ImGui::BeginDisabled(!can_tin);
    if (ImGui::Button("机械配置与工期估算", ImVec2(-1, 0))) {
        run_fleet_estimate_action();
    }
    ImGui::EndDisabled();
    if (fleet_result_) {
        ImGui::TextWrapped("%s", fleet_result_->summary.c_str());
    }

    ImGui::Spacing();
    draw_section_bar("9. 线性廊道 / Bruckner曲线与多级基坑");
    ImGui::InputDouble("路基宽(m)", &corridor_params_.road_width, 1.0, 2.0, "%.1f");
    ImGui::InputDouble("最大纵坡(%)", &corridor_params_.max_grade_pct, 0.5, 1.0, "%.1f");
    ImGui::BeginDisabled(!can_tin);
    if (colored_button("计算廊道土方与最优纵坡", rgba(0x2D, 0x5D, 0x8C), rgba(0x3B, 0x74, 0xAB), rgba(0x23, 0x4A, 0x70), ImVec2(-1, 0))) {
        run_corridor_action();
    }
    ImGui::EndDisabled();
    ImGui::BeginDisabled(busy || (!corridor_result_ && !can_tin));
    if (ImGui::Button("导出廊道 CSV", ImVec2(-1, 0))) {
        action_export_corridor_csv();
    }
    ImGui::EndDisabled();
    if (corridor_result_) {
        ImGui::TextWrapped("%s", corridor_result_->summary.c_str());
        if (corridor_result_->stations.size() >= 2) {
            float cw = std::max(120.0f, ImGui::GetContentRegionAvail().x);
            float ch = std::round(115.0f * dpi);
            ImVec2 cp0 = ImGui::GetCursorScreenPos();
            ImVec2 cp1(cp0.x + cw, cp0.y + ch);
            ImGui::InvisibleButton("##bruckner_chart", ImVec2(cw, ch));
            ImDrawList* cdl = ImGui::GetWindowDrawList();
            cdl->AddRectFilled(cp0, cp1, IM_COL32(0x16, 0x18, 0x1C, 255), 1.0f);
            cdl->AddRect(cp0, cp1, pal.border_u32, 1.0f);

            double min_m = 0.0, max_m = 0.0;
            for (const auto& st : corridor_result_->stations) {
                double cm = finite_or(st.cum_mass, 0.0);
                min_m = std::min(min_m, cm);
                max_m = std::max(max_m, cm);
            }
            double span_m = std::max(max_m - min_m, 1.0);
            double total_len = std::max(finite_or(corridor_result_->total_length, 1.0), 1.0);
            float pad_x = 8.0f, pad_y = 20.0f * dpi;
            float plot_w = std::max(20.0f, cw - 2.0f * pad_x);
            float plot_h = std::max(20.0f, ch - pad_y - 8.0f);
            auto to_pt = [&](double chain, double mass) -> ImVec2 {
                float tx = std::clamp(static_cast<float>(finite_or(chain, 0.0) / total_len), 0.0f, 1.0f);
                float ty = std::clamp(static_cast<float>((finite_or(mass, 0.0) - min_m) / span_m), 0.0f, 1.0f);
                return ImVec2(cp0.x + pad_x + tx * plot_w,
                              cp1.y - 8.0f - ty * plot_h);
            };
            float zy = to_pt(0.0, 0.0).y;
            cdl->AddLine(ImVec2(cp0.x + pad_x, zy), ImVec2(cp1.x - pad_x, zy),
                         IM_COL32(0x6E, 0x76, 0x82, 170), 1.0f);
            for (size_t i = 0; i + 1 < corridor_result_->stations.size(); ++i) {
                const auto& a = corridor_result_->stations[i];
                const auto& b = corridor_result_->stations[i + 1];
                ImVec2 pa = to_pt(a.chainage, a.cum_mass);
                ImVec2 pb = to_pt(b.chainage, b.cum_mass);
                ImU32 seg_col = (0.5 * (finite_or(a.cum_mass, 0.0) + finite_or(b.cum_mass, 0.0)) >= 0.0)
                                    ? IM_COL32(0x49, 0x9C, 0x6F, 240)
                                    : IM_COL32(0x4E, 0x8E, 0xC2, 240);
                cdl->AddLine(pa, pb, seg_col, 2.2f);
            }
            if (ImGui::IsItemHovered()) {
                ImVec2 mp = ImGui::GetIO().MousePos;
                double frac = std::clamp((mp.x - cp0.x - pad_x) / static_cast<double>(plot_w), 0.0, 1.0);
                double cq = frac * total_len;
                size_t bi = 0;
                double bd = 1e30;
                for (size_t i = 0; i < corridor_result_->stations.size(); ++i) {
                    double d = std::abs(finite_or(corridor_result_->stations[i].chainage, 0.0) - cq);
                    if (d < bd) { bd = d; bi = i; }
                }
                const auto& st = corridor_result_->stations[bi];
                ImVec2 hp = to_pt(st.chainage, st.cum_mass);
                cdl->AddLine(ImVec2(hp.x, cp0.y + 4), ImVec2(hp.x, cp1.y - 4), IM_COL32(0xE4, 0xE7, 0xEC, 175), 1.0f);
                cdl->AddCircleFilled(hp, 4.0f, IM_COL32(0xCC, 0x96, 0x3E, 255));
                ImGui::BeginTooltip();
                ImGui::Text("桩号 %s (K0+%03d)", st.name.c_str(), static_cast<int>(std::round(st.chainage)));
                ImGui::Text("原地面 Z=%.2fm  设计 H=%.2fm", st.ground_z, st.design_z);
                ImGui::Text("横断面挖 %.2fm² / 填 %.2fm²", st.cut_area, st.fill_area);
                ImGui::Text("Bruckner 累积质量: %+.1f m³", st.cum_mass);
                ImGui::EndTooltip();
            }
            cdl->AddText(ImVec2(cp0.x + 8.0f, cp0.y + 4.0f),
                         IM_COL32(0xDC, 0xE2, 0xEA, 235), "Bruckner 累积质量曲线 (m³)");
        }
    }

    ImGui::InputDouble("坑底标高(m)", &pit_params_.bottom_elevation, 0.5, 1.0, "%.2f");
    ImGui::InputDouble("放坡系数 1:m", &pit_params_.slope_ratio, 0.1, 0.2, "%.2f");
    ImGui::InputDouble("分级高(m)", &pit_params_.bench_height_m, 0.5, 1.0, "%.1f");
    ImGui::BeginDisabled(!can_tin);
    if (colored_button("基坑多级放坡算量", rgba(0x31, 0x3A, 0x45), rgba(0x3E, 0x49, 0x57), rgba(0x27, 0x2F, 0x38), ImVec2(-1, 0))) {
        run_pit_action();
    }
    ImGui::EndDisabled();
    ImGui::BeginDisabled(busy || (project_.points.empty() && project_.boundary.empty() && !result_));
    if (ImGui::Button("导出 GIS GeoJSON", ImVec2(-1, 0))) {
        action_export_geojson();
    }
    ImGui::EndDisabled();
    if (pit_result_) {
        ImGui::TextWrapped("%s", pit_result_->summary.c_str());
    }

    ImGui::EndChild();
}

void CassApp::render_command_console(float height) {
    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    const float dpi = current_dpi_scale();
    const bool busy = is_async_busy();
    const float pad_x = std::round(8.0f * dpi);
    const float pad_y = std::round(5.0f * dpi);
    ImGui::PushStyleColor(ImGuiCol_ChildBg, pal.control_bg);
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(pad_x, pad_y));
    ImGui::BeginChild("##cmd_console", ImVec2(0.0f, height), ImGuiChildFlags_Borders,
                      ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse);

    const float input_row_h = ImGui::GetFrameHeight() + ImGui::GetStyle().ItemSpacing.y * 2.0f + pad_y * 2.0f + 4.0f;
    float log_h = std::max(ImGui::GetTextLineHeight() * 1.5f, height - input_row_h);
    ImGui::BeginChild("##cmd_log_scroll", ImVec2(0.0f, log_h), ImGuiChildFlags_None);
    if (fonts_.mono) ImGui::PushFont(fonts_.mono);
    for (const auto& line : console_lines_) {
        ImVec4 col = pal.text_secondary;
        if (line.rfind("错误:", 0) == 0) col = pal.cut;
        else if (line.rfind("警告:", 0) == 0 || line.find("[告警]") != std::string::npos) col = pal.warning;
        else if (line.rfind("命令:", 0) == 0) col = pal.accent;
        ImGui::TextColored(col, "%s", line.c_str());
    }
    if (ImGui::GetScrollY() >= ImGui::GetScrollMaxY() - 8.0f) {
        ImGui::SetScrollHereY(1.0f);
    }
    if (fonts_.mono) ImGui::PopFont();
    ImGui::EndChild();

    ImGui::Separator();
    ImGui::AlignTextToFramePadding();
    ImGui::TextColored(pal.accent, "命令:");
    ImGui::SameLine();

    if (focus_cmd_input_ && !busy) {
        ImGui::SetKeyboardFocusHere();
        focus_cmd_input_ = false;
    }

    CommandHistCtx hctx{&cmd_history_, &history_pos_, [this](const std::string& m) { log_cmd(m); }};

    if (fonts_.mono) ImGui::PushFont(fonts_.mono);
    ImGui::SetNextItemWidth(-1.0f);
    ImGuiInputTextFlags cflags = ImGuiInputTextFlags_EnterReturnsTrue |
                                 ImGuiInputTextFlags_CallbackHistory |
                                 ImGuiInputTextFlags_CallbackCompletion;
    ImGui::BeginDisabled(busy);
    if (ImGui::InputTextWithHint("##cad_cmd_input",
                                 busy ? "后台任务执行中（按 Esc 取消）..."
                                      : "输入 CAD 指令或中文如 \"优化总费用\" / \"把标高设为50.5\" (Tab自动补全, HELP查看清单)...",
                                 cmd_buf_, sizeof(cmd_buf_), cflags, command_history_callback, &hctx)) {
        std::string entered = cmd_buf_;
        cmd_buf_[0] = '\0';
        execute_command(entered);
        focus_cmd_input_ = true;
    }
    ImGui::EndDisabled();
    if (fonts_.mono) ImGui::PopFont();

    ImGui::EndChild();
    ImGui::PopStyleVar();
    ImGui::PopStyleColor();
}

void CassApp::render_status_bar(float height) {
    const ThemePalette& pal = theme_palette(canvas_.dark_mode);
    const float dpi = current_dpi_scale();
    ImGui::PushStyleColor(ImGuiCol_ChildBg, pal.surface_elevated);
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(std::round(8.0f * dpi), std::round(3.0f * dpi)));
    ImGui::BeginChild("##status_bar", ImVec2(0.0f, height), ImGuiChildFlags_Borders,
                      ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse);

    std::ostringstream coord_ss;
    if (canvas_.has_hover()) {
        XY hw = canvas_.hover_world();
        coord_ss << "X=" << std::fixed << std::setprecision(2) << hw.x
                 << "  Y=" << std::fixed << std::setprecision(2) << hw.y;
    } else {
        coord_ss << "X=--  Y=--";
    }

    std::ostringstream right_ss;
    right_ss << coord_ss.str()
             << "  |  捕捉:" << (canvas_.osnap_enabled ? "开" : "关")
             << "  |  工具:" << tool_name_cn(canvas_.tool)
             << "  |  " << (canvas_.dark_mode ? "Deep Slate 暗色" : "Daylight 亮色")
             << "  |  测点:" << project_.points.size();
    if (result_) {
        right_ss << " / 三角:" << result_->triangle_count;
    }
    if (health_report_) {
        right_ss << " | 健康:" << health_report_->health_score << "分";
    }

    std::string left_msg;
    if (is_async_busy()) left_msg += "[后台中] ";
    if (is_dirty()) left_msg += "[未保存*] ";
    if (result_stale_) left_msg += "[待重算] ";
    left_msg += status_text_;

    std::string right_str = right_ss.str();
    const float rw = ImGui::CalcTextSize(right_str.c_str()).x + 12.0f * dpi;
    const float avail_w = ImGui::GetContentRegionAvail().x;
    const bool show_right = (avail_w > rw + 160.0f * dpi);

    const ImVec2 left_p0 = ImGui::GetCursorScreenPos();
    const float max_left_w = show_right ? std::max(60.0f, avail_w - rw - 12.0f * dpi) : avail_w;
    const float bar_h = std::max(ImGui::GetTextLineHeight() + 4.0f, height);
    ImDrawList* sdl = ImGui::GetWindowDrawList();
    sdl->PushClipRect(left_p0, ImVec2(left_p0.x + max_left_w, left_p0.y + bar_h), true);
    const ImVec4 left_col = (import_state_ == ImportState::Error) ? pal.cut : pal.text_secondary;
    ImGui::TextColored(left_col, "%s", left_msg.c_str());
    sdl->PopClipRect();
    if (ImGui::IsItemHovered(ImGuiHoveredFlags_DelayShort) &&
        ImGui::CalcTextSize(left_msg.c_str()).x > max_left_w) {
        ImGui::SetTooltip("%s", left_msg.c_str());
    }
    if (show_right) {
        ImGui::SameLine(std::max(10.0f, avail_w - rw));
        ImGui::TextColored(pal.accent, "%s", right_str.c_str());
    }

    ImGui::EndChild();
    ImGui::PopStyleVar();
    ImGui::PopStyleColor();
}

void CassApp::render_modals() {
    if (show_help_modal_) {
        ImGui::OpenPopup("CAD 命令与快捷键速查");
        show_help_modal_ = false;
    }
    if (ImGui::BeginPopupModal("CAD 命令与快捷键速查", nullptr, ImGuiWindowFlags_AlwaysAutoResize)) {
        ImGui::Text("全局快捷键:");
        ImGui::BulletText("F5: 立即执行 TIN 构网与方量计算");
        ImGui::BulletText("Esc: 取消绘制草稿 / 返回选择工具");
        ImGui::BulletText("Enter: 闭合确认当前手绘边界/挖空区/特征线");
        ImGui::BulletText("鼠标滚轮: 以光标为中心缩放画布; 右键或滚轮点击触发平移");
        ImGui::Spacing();
        ImGui::Text("命令行常用指令:");
        ImGui::BulletText("AUTOB / OUTLINE: 自动生成矩形或凹轮廓边界");
        ImGui::BulletText("CALC / H0: 执行算量 / 求解零平衡标高");
        ImGui::BulletText("H=50.5: 直接修改平场标高并重算");
        ImGui::BulletText("ZE / DARK / LIGHT: 全图缩放 / 切换黑底白底");
        ImGui::Spacing();
        if (ImGui::Button("关闭", ImVec2(120, 0))) ImGui::CloseCurrentPopup();
        ImGui::EndPopup();
    }

    if (show_about_modal_) {
        ImGui::OpenPopup("关于 TIN 土方自动算量工作站");
        show_about_modal_ = false;
    }
    if (ImGui::BeginPopupModal("关于 TIN 土方自动算量工作站", nullptr, ImGuiWindowFlags_AlwaysAutoResize)) {
        ImGui::Text("%s — 南方CASS CAD 原生 C++20 版 (v%s)", TIN_CASS_EDITION_STR, TIN_CASS_VERSION_STR);
        ImGui::Separator();
        ImGui::Text("研发单位: %s (%s)", TIN_CASS_COMPANY_STR, TIN_CASS_AUTHOR_STR);
        ImGui::Text("架构栈: C++20 + %s + Dear ImGui + BRIO-Hilbert O(N) / 约束 CDT", TIN_CASS_BACKEND_STR);
        auto pstats = get_predicate_stats();
        ImGui::Text("核心精度: 自适应 FMA Double-Double 几何谓词、零线严格剖分、凹边界与挖空岛屿精确裁剪");
        ImGui::TextDisabled("精确谓词统计: orient2d=%llu (DD=%llu) | incircle=%llu (DD=%llu)",
                            static_cast<unsigned long long>(pstats.orient2d_calls),
                            static_cast<unsigned long long>(pstats.orient2d_exact_fallbacks),
                            static_cast<unsigned long long>(pstats.incircle_calls),
                            static_cast<unsigned long long>(pstats.incircle_exact_fallbacks));
        ImGui::Text("工程矩阵: 多级台阶 DP / 3D Pareto / A* 避障调配 / 管沟 / 洪水演进 / 分期 S 曲线 / 钻孔 IDW");
        ImGui::Text("标准成果: 论文级 SVG 1.1、24 节离线 3D HTML 报告、DXF R12 / LandXML / glTF .glb / DEM / GeoJSON");
        ImGui::Spacing();
        if (ImGui::Button("确定", ImVec2(120, 0))) ImGui::CloseCurrentPopup();
        ImGui::EndPopup();
    }
}

} // namespace tin::ui
