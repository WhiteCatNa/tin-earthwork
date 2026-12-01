#include "io/io.hpp"
#include "core/geometry.hpp"
#include "core/version.hpp"
#include "miniz.h"
#include "nlohmann/json.hpp"

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#endif

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <iomanip>
#include <map>
#include <sstream>
#include <stdexcept>

namespace tin {

using json = nlohmann::json;

#ifdef _WIN32
std::wstring utf8_to_wide(const std::string& s) {
    if (s.empty()) return {};
    int len = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
    if (len <= 0) return {};
    std::wstring out(len, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), out.data(), len);
    return out;
}

std::string wide_to_utf8(const std::wstring& ws) {
    if (ws.empty()) return {};
    int len = WideCharToMultiByte(CP_UTF8, 0, ws.data(), static_cast<int>(ws.size()), nullptr, 0, nullptr, nullptr);
    if (len <= 0) return {};
    std::string out(len, '\0');
    WideCharToMultiByte(CP_UTF8, 0, ws.data(), static_cast<int>(ws.size()), out.data(), len, nullptr, nullptr);
    return out;
}
#else
std::wstring utf8_to_wide(const std::string& s) {
    std::wstring out;
    out.reserve(s.size());
    size_t i = 0;
    while (i < s.size()) {
        std::uint32_t cp = 0;
        unsigned char c = static_cast<unsigned char>(s[i]);
        if (c < 0x80) {
            cp = c;
            ++i;
        } else if ((c & 0xE0) == 0xC0 && i + 1 < s.size()) {
            cp = ((c & 0x1F) << 6) | (static_cast<unsigned char>(s[i + 1]) & 0x3F);
            i += 2;
        } else if ((c & 0xF0) == 0xE0 && i + 2 < s.size()) {
            cp = ((c & 0x0F) << 12) |
                 ((static_cast<unsigned char>(s[i + 1]) & 0x3F) << 6) |
                 (static_cast<unsigned char>(s[i + 2]) & 0x3F);
            i += 3;
        } else if ((c & 0xF8) == 0xF0 && i + 3 < s.size()) {
            cp = ((c & 0x07) << 18) |
                 ((static_cast<unsigned char>(s[i + 1]) & 0x3F) << 12) |
                 ((static_cast<unsigned char>(s[i + 2]) & 0x3F) << 6) |
                 (static_cast<unsigned char>(s[i + 3]) & 0x3F);
            i += 4;
        } else {
            cp = c;
            ++i;
        }
        out.push_back(static_cast<wchar_t>(cp));
    }
    return out;
}

std::string wide_to_utf8(const std::wstring& ws) {
    std::string out;
    out.reserve(ws.size() * 2);
    for (wchar_t wc : ws) {
        std::uint32_t cp = static_cast<std::uint32_t>(wc);
        if (cp < 0x80) {
            out.push_back(static_cast<char>(cp));
        } else if (cp < 0x800) {
            out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else if (cp < 0x10000) {
            out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else {
            out.push_back(static_cast<char>(0xF0 | (cp >> 18)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        }
    }
    return out;
}
#endif

namespace {

std::vector<std::uint8_t> read_file_bytes(const std::string& utf8_path) {
#ifdef _WIN32
    std::wstring wp = utf8_to_wide(utf8_path);
    FILE* fp = _wfopen(wp.c_str(), L"rb");
#else
    FILE* fp = std::fopen(utf8_path.c_str(), "rb");
#endif
    if (!fp) {
        throw std::runtime_error("无法打开文件: " + utf8_path);
    }
    std::fseek(fp, 0, SEEK_END);
    long sz = std::ftell(fp);
    std::fseek(fp, 0, SEEK_SET);
    std::vector<std::uint8_t> buf(sz > 0 ? static_cast<size_t>(sz) : 0);
    if (!buf.empty()) {
        size_t n = std::fread(buf.data(), 1, buf.size(), fp);
        buf.resize(n);
    }
    std::fclose(fp);
    return buf;
}

void write_file_bytes(const std::string& utf8_path, const void* data, size_t size) {
#ifdef _WIN32
    std::wstring wp = utf8_to_wide(utf8_path);
    FILE* fp = _wfopen(wp.c_str(), L"wb");
#else
    FILE* fp = std::fopen(utf8_path.c_str(), "wb");
#endif
    if (!fp) {
        throw std::runtime_error("无法写入文件: " + utf8_path);
    }
    if (size > 0 && std::fwrite(data, 1, size, fp) != size) {
        std::fclose(fp);
        throw std::runtime_error("写入文件失败: " + utf8_path);
    }
    std::fclose(fp);
}

void write_utf8_text(const std::string& utf8_path, const std::string& text, bool with_bom = false) {
    std::string content = with_bom ? ("\xEF\xBB\xBF" + text) : text;
    write_file_bytes(utf8_path, content.data(), content.size());
}

std::string decode_text_auto(const std::vector<std::uint8_t>& bytes) {
    if (bytes.empty()) return {};
    size_t offset = 0;
    if (bytes.size() >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF) {
        offset = 3;
    } else if (bytes.size() >= 2 && bytes[0] == 0xFF && bytes[1] == 0xFE) {
        size_t n_u16 = (bytes.size() - 2) / 2;
        std::wstring ws(n_u16, L'\0');
        for (size_t i = 0; i < n_u16; ++i) {
            std::uint16_t u16 = static_cast<std::uint16_t>(bytes[2 + i * 2]) |
                                (static_cast<std::uint16_t>(bytes[2 + i * 2 + 1]) << 8);
            ws[i] = static_cast<wchar_t>(u16);
        }
        return wide_to_utf8(ws);
    }

    const char* ptr = reinterpret_cast<const char*>(bytes.data() + offset);
    int len = static_cast<int>(bytes.size() - offset);
    if (len <= 0) return {};

#ifdef _WIN32
    // 优先严格校验 UTF-8
    int wlen = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, ptr, len, nullptr, 0);
    if (wlen > 0) {
        return std::string(ptr, len);
    }
    // 回退 GBK (936)
    wlen = MultiByteToWideChar(936, 0, ptr, len, nullptr, 0);
    if (wlen > 0) {
        std::wstring ws(wlen, L'\0');
        MultiByteToWideChar(936, 0, ptr, len, ws.data(), wlen);
        return wide_to_utf8(ws);
    }
#endif
    return std::string(ptr, len);
}

std::string trim(const std::string& s) {
    size_t a = 0, b = s.size();
    while (a < b && (static_cast<unsigned char>(s[a]) <= ' ')) ++a;
    while (b > a && (static_cast<unsigned char>(s[b - 1]) <= ' ')) --b;
    return s.substr(a, b - a);
}

std::string to_lower_ascii(std::string s) {
    for (char& ch : s) {
        if (ch >= 'A' && ch <= 'Z') ch = static_cast<char>(ch - 'A' + 'a');
    }
    return s;
}

std::string file_extension_lower(const std::string& path) {
    size_t dot = path.find_last_of('.');
    size_t slash = path.find_last_of("/\\");
    if (dot == std::string::npos || (slash != std::string::npos && dot < slash)) return {};
    return to_lower_ascii(path.substr(dot));
}

bool parse_double_strict(const std::string& s, double& out) {
    std::string t = trim(s);
    if (t.empty()) return false;
    char* end = nullptr;
    out = std::strtod(t.c_str(), &end);
    if (end == t.c_str() || *end != '\0') return false;
    return std::isfinite(out);
}

std::vector<std::string> split_line_fields(const std::string& line) {
    std::vector<std::string> out;
    if (line.find(',') != std::string::npos) {
        std::stringstream ss(line);
        std::string item;
        while (std::getline(ss, item, ',')) {
            out.push_back(trim(item));
        }
        return out;
    }
    std::istringstream ss(line);
    std::string tok;
    while (ss >> tok) out.push_back(tok);
    return out;
}

std::string unescape_xml(const std::string& s) {
    std::string out;
    out.reserve(s.size());
    for (size_t i = 0; i < s.size(); ++i) {
        if (s[i] == '&') {
            size_t semi = s.find(';', i);
            if (semi != std::string::npos && semi - i <= 10) {
                std::string ent = s.substr(i + 1, semi - i - 1);
                if (ent == "amp") { out.push_back('&'); i = semi; continue; }
                if (ent == "lt") { out.push_back('<'); i = semi; continue; }
                if (ent == "gt") { out.push_back('>'); i = semi; continue; }
                if (ent == "quot") { out.push_back('"'); i = semi; continue; }
                if (ent == "apos") { out.push_back('\''); i = semi; continue; }
                if (!ent.empty() && ent[0] == '#') {
                    int code = 0;
                    if (ent.size() > 1 && (ent[1] == 'x' || ent[1] == 'X')) {
                        code = static_cast<int>(std::strtol(ent.c_str() + 2, nullptr, 16));
                    } else {
                        code = std::atoi(ent.c_str() + 1);
                    }
                    if (code > 0 && code < 0x10000) {
                        wchar_t wc = static_cast<wchar_t>(code);
                        out += wide_to_utf8(std::wstring(1, wc));
                        i = semi;
                        continue;
                    }
                }
            }
        }
        out.push_back(s[i]);
    }
    return out;
}

std::string extract_attr(const std::string& tag_body, const std::string& attr) {
    std::string pat1 = attr + "=\"";
    size_t p = tag_body.find(pat1);
    char quote = '"';
    if (p == std::string::npos) {
        std::string pat2 = attr + "='";
        p = tag_body.find(pat2);
        quote = '\'';
        if (p == std::string::npos) return {};
        p += pat2.size();
    } else {
        p += pat1.size();
    }
    size_t e = tag_body.find(quote, p);
    if (e == std::string::npos) return {};
    return tag_body.substr(p, e - p);
}

int col_index_from_ref(const std::string& ref) {
    int col = 0;
    bool has = false;
    for (char ch : ref) {
        if (ch >= 'A' && ch <= 'Z') {
            col = col * 26 + (ch - 'A' + 1);
            has = true;
        } else if (ch >= 'a' && ch <= 'z') {
            col = col * 26 + (ch - 'a' + 1);
            has = true;
        } else {
            break;
        }
    }
    return has ? (col - 1) : -1;
}

std::string collect_t_tags(const std::string& xml_slice) {
    std::string result;
    size_t pos = 0;
    while (true) {
        size_t t0 = xml_slice.find("<t", pos);
        if (t0 == std::string::npos) break;
        char nxt = (t0 + 2 < xml_slice.size()) ? xml_slice[t0 + 2] : '\0';
        if (nxt != '>' && nxt != ' ' && nxt != '/') {
            pos = t0 + 2;
            continue;
        }
        size_t gt = xml_slice.find('>', t0);
        if (gt == std::string::npos) break;
        if (gt > t0 && xml_slice[gt - 1] == '/') {
            pos = gt + 1;
            continue;
        }
        size_t t1 = xml_slice.find("</t>", gt + 1);
        if (t1 == std::string::npos) break;
        result += unescape_xml(xml_slice.substr(gt + 1, t1 - gt - 1));
        pos = t1 + 4;
    }
    return result;
}

std::vector<std::string> parse_shared_strings(const std::string& xml) {
    std::vector<std::string> list;
    size_t pos = 0;
    while (true) {
        size_t s0 = xml.find("<si", pos);
        if (s0 == std::string::npos) break;
        size_t gt = xml.find('>', s0);
        if (gt == std::string::npos) break;
        if (xml[gt - 1] == '/') {
            list.emplace_back();
            pos = gt + 1;
            continue;
        }
        size_t s1 = xml.find("</si>", gt + 1);
        if (s1 == std::string::npos) break;
        list.push_back(collect_t_tags(xml.substr(gt + 1, s1 - gt - 1)));
        pos = s1 + 5;
    }
    return list;
}

std::vector<std::vector<std::string>> parse_sheet_rows(const std::string& xml, const std::vector<std::string>& sst) {
    std::vector<std::vector<std::string>> rows;
    size_t pos = 0;
    while (true) {
        size_t r0 = xml.find("<row", pos);
        if (r0 == std::string::npos) break;
        char nxt = (r0 + 4 < xml.size()) ? xml[r0 + 4] : '\0';
        if (nxt != '>' && nxt != ' ') { pos = r0 + 4; continue; }
        size_t rgt = xml.find('>', r0);
        if (rgt == std::string::npos) break;
        if (xml[rgt - 1] == '/') { pos = rgt + 1; continue; }
        size_t r1 = xml.find("</row>", rgt + 1);
        if (r1 == std::string::npos) break;

        std::string row_xml = xml.substr(rgt + 1, r1 - rgt - 1);
        std::vector<std::string> row;
        size_t cpos = 0;
        int sequential_col = 0;
        while (true) {
            size_t c0 = row_xml.find("<c", cpos);
            if (c0 == std::string::npos) break;
            char cnxt = (c0 + 2 < row_xml.size()) ? row_xml[c0 + 2] : '\0';
            if (cnxt != '>' && cnxt != ' ' && cnxt != '/') { cpos = c0 + 2; continue; }
            size_t cgt = row_xml.find('>', c0);
            if (cgt == std::string::npos) break;
            std::string attrs = row_xml.substr(c0, cgt - c0);
            std::string ref = extract_attr(attrs, "r");
            std::string type = extract_attr(attrs, "t");
            int col = col_index_from_ref(ref);
            if (col < 0) col = sequential_col;
            sequential_col = col + 1;

            if (row_xml[cgt - 1] == '/') {
                cpos = cgt + 1;
                continue;
            }
            size_t c1 = row_xml.find("</c>", cgt + 1);
            if (c1 == std::string::npos) break;
            std::string cell_xml = row_xml.substr(cgt + 1, c1 - cgt - 1);

            std::string val;
            if (type == "inlineStr") {
                val = collect_t_tags(cell_xml);
            } else {
                size_t v0 = cell_xml.find("<v>");
                size_t v1 = (v0 != std::string::npos) ? cell_xml.find("</v>", v0 + 3) : std::string::npos;
                if (v0 != std::string::npos && v1 != std::string::npos) {
                    std::string raw_v = unescape_xml(cell_xml.substr(v0 + 3, v1 - (v0 + 3)));
                    if (type == "s") {
                        int idx = std::atoi(raw_v.c_str());
                        if (idx >= 0 && idx < static_cast<int>(sst.size())) val = sst[idx];
                    } else {
                        val = raw_v;
                    }
                }
            }
            if (col >= static_cast<int>(row.size())) {
                row.resize(col + 1);
            }
            row[col] = trim(val);
            cpos = c1 + 4;
        }
        bool any = false;
        for (const auto& cell : row) {
            if (!cell.empty()) { any = true; break; }
        }
        if (any) rows.push_back(std::move(row));
        pos = r1 + 6;
    }
    return rows;
}

struct ColumnMap {
    int id = -1;
    int x = -1;
    int y = -1;
    int z = -1;
    int design_z = -1;
};

ColumnMap detect_columns(const std::vector<std::string>& header) {
    ColumnMap m;
    for (int i = 0; i < static_cast<int>(header.size()); ++i) {
        std::string h = to_lower_ascii(trim(header[i]));
        if (m.id < 0 && (h == "点号" || h == "点名" || h == "id" || h == "pid" || h == "point" || h == "编号" || h == "name")) {
            m.id = i;
        } else if (m.x < 0 && (h == "x" || h == "x坐标" || h == "横坐标" || h == "东向" || h == "easting" || h == "x(m)")) {
            m.x = i;
        } else if (m.y < 0 && (h == "y" || h == "y坐标" || h == "纵坐标" || h == "北向" || h == "northing" || h == "y(m)")) {
            m.y = i;
        } else if (m.z < 0 && (h == "z" || h == "实测高程" || h == "高程" || h == "elevation" || h == "h")) {
            m.z = i;
        } else if (m.design_z < 0 && (h == "设计高程" || h == "设计标高" || h == "design_z")) {
            m.design_z = i;
        }
    }
    std::vector<bool> used(header.size(), false);
    for (int idx : {m.id, m.x, m.y, m.z, m.design_z}) {
        if (idx >= 0 && idx < static_cast<int>(used.size())) used[idx] = true;
    }
    std::vector<int> unused;
    for (int i = 0; i < static_cast<int>(header.size()); ++i) {
        if (!used[i]) unused.push_back(i);
    }
    int need = (m.x < 0) + (m.y < 0) + (m.z < 0);
    if (m.id < 0 && static_cast<int>(unused.size()) > need) {
        m.id = unused.front();
        unused.erase(unused.begin());
    }
    auto pop_unused = [&]() -> int {
        if (unused.empty()) return -1;
        int v = unused.front();
        unused.erase(unused.begin());
        return v;
    };
    if (m.x < 0) m.x = pop_unused();
    if (m.y < 0) m.y = pop_unused();
    if (m.z < 0) m.z = pop_unused();
    return m;
}

ImportPointsResult parse_table_rows(const std::vector<std::vector<std::string>>& rows, const std::string& fmt) {
    if (rows.empty()) throw std::runtime_error("数据表为空");
    ColumnMap cmap = detect_columns(rows[0]);
    if (cmap.x < 0 || cmap.y < 0 || cmap.z < 0) {
        throw std::runtime_error("文件列数不足，至少需要 X、Y、高程 3 列");
    }

    ImportPointsResult out;
    out.detected_format = fmt;
    for (size_t r = 1; r < rows.size(); ++r) {
        const auto& row = rows[r];
        auto get = [&](int col) -> std::string {
            return (col >= 0 && col < static_cast<int>(row.size())) ? row[col] : "";
        };
        double x = 0.0, y = 0.0, z = 0.0;
        if (!parse_double_strict(get(cmap.x), x) ||
            !parse_double_strict(get(cmap.y), y) ||
            !parse_double_strict(get(cmap.z), z)) {
            out.issues.format_errors.push_back("第" + std::to_string(r) + "行: 坐标或高程为空或无法解析，已跳过");
            continue;
        }
        std::string pid = get(cmap.id);
        if (pid.empty()) pid = "P" + std::to_string(r);

        double dz = 0.0;
        bool has_dz = false;
        std::string dzs = get(cmap.design_z);
        if (!dzs.empty() && parse_double_strict(dzs, dz)) {
            has_dz = true;
        }
        out.points.push_back(SurveyPoint{pid, x, y, z, dz, has_dz ? (z - dz) : 0.0, has_dz});
    }
    if (out.points.empty()) {
        throw std::runtime_error("没有解析到有效测量点");
    }
    auto val = validate_points(out.points);
    val.format_errors.insert(val.format_errors.end(),
                             out.issues.format_errors.begin(), out.issues.format_errors.end());
    out.issues = std::move(val);
    return out;
}

bool looks_like_header(const std::vector<std::string>& fields) {
    if (fields.empty()) return false;
    std::string joined;
    for (const auto& f : fields) joined += to_lower_ascii(f);
    for (const char* kw : {"点号", "点名", "编号", "实测", "高程", "坐标", "northing", "easting"}) {
        if (joined.find(kw) != std::string::npos) return true;
    }
    double dummy = 0.0;
    if (fields.size() >= 5 && parse_double_strict(fields[2], dummy) &&
        parse_double_strict(fields[3], dummy) && parse_double_strict(fields[4], dummy)) {
        return false;
    }
    if (fields.size() >= 4 && parse_double_strict(fields[1], dummy) &&
        parse_double_strict(fields[2], dummy) && parse_double_strict(fields.back(), dummy)) {
        return false;
    }
    if (fields.size() == 3 && parse_double_strict(fields[0], dummy) &&
        parse_double_strict(fields[1], dummy) && parse_double_strict(fields[2], dummy)) {
        return false;
    }
    return true;
}

bool looks_like_cass(const std::vector<std::string>& fields) {
    if (fields.size() < 5) return false;
    double d1, d2, d3, d4;
    if (!parse_double_strict(fields[2], d2) ||
        !parse_double_strict(fields[3], d3) ||
        !parse_double_strict(fields[4], d4)) {
        return false;
    }
    return !parse_double_strict(fields[1], d1);
}

ImportPointsResult import_xlsx_bytes(const std::vector<std::uint8_t>& bytes) {
    mz_zip_archive zip{};
    if (!mz_zip_reader_init_mem(&zip, bytes.data(), bytes.size(), 0)) {
        throw std::runtime_error("无效的 .xlsx 压缩包结构");
    }
    auto extract_str = [&](const char* name) -> std::string {
        size_t sz = 0;
        void* ptr = mz_zip_reader_extract_file_to_heap(&zip, name, &sz, 0);
        if (!ptr) return {};
        std::string s(static_cast<const char*>(ptr), sz);
        mz_free(ptr);
        return s;
    };

    std::vector<std::string> sst;
    std::string sst_xml = extract_str("xl/sharedStrings.xml");
    if (!sst_xml.empty()) sst = parse_shared_strings(sst_xml);

    std::string sheet_xml = extract_str("xl/worksheets/sheet1.xml");
    if (sheet_xml.empty()) {
        mz_uint nf = mz_zip_reader_get_num_files(&zip);
        for (mz_uint i = 0; i < nf; ++i) {
            mz_zip_archive_file_stat st{};
            if (mz_zip_reader_file_stat(&zip, i, &st)) {
                std::string fname(st.m_filename);
                if (fname.rfind("xl/worksheets/sheet", 0) == 0 && fname.size() > 4 &&
                    fname.substr(fname.size() - 4) == ".xml") {
                    sheet_xml = extract_str(st.m_filename);
                    break;
                }
            }
        }
    }
    mz_zip_reader_end(&zip);

    if (sheet_xml.empty()) {
        throw std::runtime_error(".xlsx 中未找到工作表 XML");
    }
    auto rows = parse_sheet_rows(sheet_xml, sst);
    return parse_table_rows(rows, "Excel (.xlsx)");
}

struct DxfPolyline {
    std::string layer;
    bool closed = false;
    std::vector<SurveyPoint> pts;
};

std::vector<DxfPolyline> parse_dxf_polylines(const std::string& text) {
    std::istringstream ss(text);
    std::vector<std::pair<int, std::string>> pairs;
    std::string code_line, val_line;
    while (std::getline(ss, code_line)) {
        if (!std::getline(ss, val_line)) break;
        int code = std::atoi(trim(code_line).c_str());
        pairs.emplace_back(code, trim(val_line));
    }

    std::vector<DxfPolyline> out;
    size_t i = 0;
    while (i < pairs.size()) {
        if (pairs[i].first == 0 && pairs[i].second == "LWPOLYLINE") {
            DxfPolyline poly;
            double cur_x = 0.0, cur_y = 0.0, cur_elev = 0.0;
            bool has_x = false, has_y = false;
            ++i;
            while (i < pairs.size() && pairs[i].first != 0) {
                int c = pairs[i].first;
                const std::string& v = pairs[i].second;
                if (c == 8) poly.layer = v;
                else if (c == 70) poly.closed = (std::atoi(v.c_str()) & 1) != 0;
                else if (c == 38) parse_double_strict(v, cur_elev);
                else if (c == 10) {
                    if (has_x && has_y) {
                        poly.pts.push_back(SurveyPoint{"", cur_x, cur_y, cur_elev});
                    }
                    has_x = parse_double_strict(v, cur_x);
                    has_y = false;
                } else if (c == 20) {
                    has_y = parse_double_strict(v, cur_y);
                }
                ++i;
            }
            if (has_x && has_y) {
                poly.pts.push_back(SurveyPoint{"", cur_x, cur_y, cur_elev});
            }
            if (poly.pts.size() >= 2) out.push_back(std::move(poly));
            continue;
        }
        if (pairs[i].first == 0 && pairs[i].second == "POLYLINE") {
            DxfPolyline poly;
            ++i;
            while (i < pairs.size() && pairs[i].first != 0) {
                if (pairs[i].first == 8) poly.layer = pairs[i].second;
                else if (pairs[i].first == 70) poly.closed = (std::atoi(pairs[i].second.c_str()) & 1) != 0;
                ++i;
            }
            while (i < pairs.size()) {
                if (pairs[i].first == 0 && pairs[i].second == "SEQEND") {
                    ++i;
                    break;
                }
                if (pairs[i].first == 0 && pairs[i].second == "VERTEX") {
                    double vx = 0.0, vy = 0.0, vz = 0.0;
                    bool hx = false, hy = false;
                    ++i;
                    while (i < pairs.size() && pairs[i].first != 0) {
                        int c = pairs[i].first;
                        if (c == 10) hx = parse_double_strict(pairs[i].second, vx);
                        else if (c == 20) hy = parse_double_strict(pairs[i].second, vy);
                        else if (c == 30) parse_double_strict(pairs[i].second, vz);
                        ++i;
                    }
                    if (hx && hy) poly.pts.push_back(SurveyPoint{"", vx, vy, vz});
                    continue;
                }
                ++i;
            }
            if (poly.pts.size() >= 2) out.push_back(std::move(poly));
            continue;
        }
        ++i;
    }
    return out;
}

std::string fmt3(double v) {
    std::ostringstream os;
    os << std::fixed << std::setprecision(3) << v;
    return os.str();
}

} // namespace

ValidationIssues validate_points(const std::vector<SurveyPoint>& points) {
    ValidationIssues issues;
    if (points.empty()) {
        issues.format_errors.push_back("没有数据");
        return issues;
    }

    std::map<std::pair<long long, long long>, int> coords_seen;
    std::map<std::string, int> ids_seen;
    double sx = 0.0, sy = 0.0, sz = 0.0;
    int valid_count = 0;
    for (const auto& p : points) {
        if (std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(p.z)) {
            sx += p.x;
            sy += p.y;
            sz += p.z;
            ++valid_count;
        }
    }
    double mx = valid_count ? sx / valid_count : 0.0;
    double my = valid_count ? sy / valid_count : 0.0;
    double mz = valid_count ? sz / valid_count : 0.0;
    double vx = 0.0, vy = 0.0, vz = 0.0;
    for (const auto& p : points) {
        if (std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(p.z)) {
            vx += (p.x - mx) * (p.x - mx);
            vy += (p.y - my) * (p.y - my);
            vz += (p.z - mz) * (p.z - mz);
        }
    }
    double stdx = valid_count ? std::sqrt(vx / valid_count) : 0.0;
    double stdy = valid_count ? std::sqrt(vy / valid_count) : 0.0;
    double stdz = valid_count ? std::sqrt(vz / valid_count) : 0.0;

    for (size_t i = 0; i < points.size(); ++i) {
        const auto& pt = points[i];
        if (!std::isfinite(pt.x) || !std::isfinite(pt.y) || !std::isfinite(pt.z)) {
            issues.missing_values.push_back("第" + std::to_string(i + 1) + "行: 坐标或高程缺失");
            continue;
        }
        auto key = std::make_pair(
            static_cast<long long>(std::llround(pt.x * 1000.0)),
            static_cast<long long>(std::llround(pt.y * 1000.0)));
        auto cit = coords_seen.find(key);
        if (cit != coords_seen.end()) {
            issues.duplicate_coords.push_back(
                "第" + std::to_string(i + 1) + "行与第" + std::to_string(cit->second + 1) + "行坐标重复");
        } else {
            coords_seen[key] = static_cast<int>(i);
        }
        auto iit = ids_seen.find(pt.id);
        if (iit != ids_seen.end()) {
            issues.duplicate_ids.push_back("第" + std::to_string(i + 1) + "行点号重复: " + pt.id);
        } else {
            ids_seen[pt.id] = static_cast<int>(i);
        }
        if (stdx > 0.0 && std::abs(pt.x - mx) > 3.0 * stdx) {
            issues.coord_outliers.push_back("第" + std::to_string(i + 1) + "行 X坐标异常: " + fmt3(pt.x));
        }
        if (stdy > 0.0 && std::abs(pt.y - my) > 3.0 * stdy) {
            issues.coord_outliers.push_back("第" + std::to_string(i + 1) + "行 Y坐标异常: " + fmt3(pt.y));
        }
        if (stdz > 0.0 && std::abs(pt.z - mz) > 3.0 * stdz) {
            issues.elevation_outliers.push_back("第" + std::to_string(i + 1) + "行 高程异常: " + fmt3(pt.z));
        }
    }
    return issues;
}

ImportPointsResult import_las_points(const std::string& utf8_path, bool ground_only, int max_points) {
    auto bytes = read_file_bytes(utf8_path);
    if (bytes.size() < 227 || std::memcmp(bytes.data(), "LASF", 4) != 0) {
        throw std::runtime_error("无效的 LAS 二进制点云文件（缺少 LASF 文件头）");
    }

    auto u16 = [&](size_t off) -> std::uint16_t {
        std::uint16_t v = 0;
        std::memcpy(&v, bytes.data() + off, 2);
        return v;
    };
    auto u32 = [&](size_t off) -> std::uint32_t {
        std::uint32_t v = 0;
        std::memcpy(&v, bytes.data() + off, 4);
        return v;
    };
    auto u64 = [&](size_t off) -> std::uint64_t {
        std::uint64_t v = 0;
        std::memcpy(&v, bytes.data() + off, 8);
        return v;
    };
    auto i32 = [&](size_t off) -> std::int32_t {
        std::int32_t v = 0;
        std::memcpy(&v, bytes.data() + off, 4);
        return v;
    };
    auto f64 = [&](size_t off) -> double {
        double v = 0.0;
        std::memcpy(&v, bytes.data() + off, 8);
        return v;
    };

    const std::uint8_t ver_major = bytes[24];
    const std::uint8_t ver_minor = bytes[25];
    const std::uint16_t header_sz = u16(94);
    const std::uint32_t pt_offset = u32(96);
    const std::uint8_t pt_fmt = static_cast<std::uint8_t>(bytes[104] & 0x3F);
    const std::uint16_t rec_len = u16(105);
    std::uint64_t pt_count = u32(107);
    if (ver_major >= 1 && ver_minor >= 4 && header_sz >= 375 && bytes.size() >= 255 && pt_count == 0) {
        pt_count = u64(247);
    }

    if (pt_offset >= bytes.size() || rec_len < 16 || pt_count == 0) {
        throw std::runtime_error("LAS 点云记录为空或偏移异常");
    }

    const double sx = f64(131), sy = f64(139), sz = f64(147);
    const double ox = f64(155), oy = f64(163), oz = f64(171);

    std::uint64_t avail = (bytes.size() - pt_offset) / rec_len;
    std::uint64_t total = std::min(pt_count, avail);
    if (total == 0) {
        throw std::runtime_error("LAS 文件字节长度不足");
    }

    std::uint64_t cap = (max_points > 0) ? static_cast<std::uint64_t>(max_points) : total;
    std::uint64_t stride = std::max<std::uint64_t>(1, (total + cap - 1) / cap);

    ImportPointsResult out;
    out.detected_format = "LAS " + std::to_string(ver_major) + "." + std::to_string(ver_minor) +
                          " (F" + std::to_string(pt_fmt) + (ground_only ? " 地面点" : "") + ")";
    out.points.reserve(static_cast<size_t>(std::min(total, cap)));

    for (std::uint64_t i = 0; i < total; i += stride) {
        size_t pos = pt_offset + static_cast<size_t>(i) * rec_len;
        std::uint8_t cls = 0;
        if (pt_fmt <= 5 && pos + 15 < bytes.size()) {
            cls = static_cast<std::uint8_t>(bytes[pos + 15] & 0x1F);
        } else if (pt_fmt >= 6 && pos + 16 < bytes.size()) {
            cls = bytes[pos + 16];
        }
        if (ground_only && cls != 2) continue;

        double x = static_cast<double>(i32(pos)) * sx + ox;
        double y = static_cast<double>(i32(pos + 4)) * sy + oy;
        double z = static_cast<double>(i32(pos + 8)) * sz + oz;
        if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) continue;

        SurveyPoint sp;
        sp.id = "L" + std::to_string(out.points.size() + 1);
        sp.x = x;
        sp.y = y;
        sp.z = z;
        out.points.push_back(std::move(sp));
    }

    if (out.points.empty()) {
        throw std::runtime_error(ground_only ? "LAS 中未找到分类=2 的地面点" : "LAS 未解析出有效测点");
    }
    out.issues = validate_points(out.points);
    return out;
}

ImportPointsResult import_points_file(const std::string& utf8_path) {
    std::string ext = file_extension_lower(utf8_path);
    if (ext == ".las") {
        return import_las_points(utf8_path, false, 50000);
    }
    auto bytes = read_file_bytes(utf8_path);

    if (ext == ".xlsx") {
        return import_xlsx_bytes(bytes);
    }
    if (ext != ".csv" && ext != ".txt" && ext != ".dat") {
        throw std::runtime_error("不支持的文件格式: " + ext + "（支持 .xlsx / .csv / .txt / .dat / .las）");
    }

    std::string text = decode_text_auto(bytes);
    std::vector<std::string> lines;
    std::istringstream ss(text);
    std::string raw;
    while (std::getline(ss, raw)) {
        std::string line = trim(raw);
        if (line.empty()) continue;
        if (line[0] == '#' || line[0] == '*' || line.rfind("//", 0) == 0) continue;
        std::string up = line;
        for (char& ch : up) ch = static_cast<char>(std::toupper(static_cast<unsigned char>(ch)));
        if (up == "BEGIN" || up == "END") continue;
        lines.push_back(std::move(line));
    }
    if (lines.empty()) throw std::runtime_error("文件为空");

    auto first = split_line_fields(lines[0]);
    bool has_header = looks_like_header(first);
    size_t start_row = has_header ? 1 : 0;
    if (start_row >= lines.size()) throw std::runtime_error("文件没有有效数据行");

    auto sample = split_line_fields(lines[start_row]);
    bool use_cass = (ext == ".dat") || looks_like_cass(sample);

    if (has_header && !use_cass) {
        std::vector<std::vector<std::string>> rows;
        rows.push_back(first);
        for (size_t i = start_row; i < lines.size(); ++i) {
            rows.push_back(split_line_fields(lines[i]));
        }
        return parse_table_rows(rows, ext == ".csv" ? "CSV 表格" : "文本表格");
    }

    ImportPointsResult out;
    out.detected_format = use_cass ? "南方CASS (.dat)" : "纯文本坐标";
    for (size_t i = start_row; i < lines.size(); ++i) {
        auto f = split_line_fields(lines[i]);
        double x = 0.0, y = 0.0, z = 0.0;
        std::string pid;
        bool ok = false;
        if (use_cass) {
            if (f.size() >= 5 && parse_double_strict(f[2], x) &&
                parse_double_strict(f[3], y) && parse_double_strict(f[4], z)) {
                pid = f[0].empty() ? ("P" + std::to_string(i + 1)) : f[0];
                ok = true;
            } else if (f.size() == 4 && parse_double_strict(f[1], x) &&
                       parse_double_strict(f[2], y) && parse_double_strict(f[3], z)) {
                pid = f[0].empty() ? ("P" + std::to_string(i + 1)) : f[0];
                ok = true;
            } else if (f.size() == 3 && parse_double_strict(f[0], x) &&
                       parse_double_strict(f[1], y) && parse_double_strict(f[2], z)) {
                pid = "P" + std::to_string(i + 1);
                ok = true;
            }
        } else {
            if (f.size() >= 4 && parse_double_strict(f[1], x) &&
                parse_double_strict(f[2], y) && parse_double_strict(f[3], z)) {
                pid = f[0].empty() ? ("P" + std::to_string(i + 1)) : f[0];
                ok = true;
            } else if (f.size() == 3 && parse_double_strict(f[0], x) &&
                       parse_double_strict(f[1], y) && parse_double_strict(f[2], z)) {
                pid = "P" + std::to_string(i + 1);
                ok = true;
            }
        }
        if (!ok) {
            out.issues.format_errors.push_back("第" + std::to_string(i + 1) + "行: 无法解析坐标或高程");
            continue;
        }
        out.points.push_back(SurveyPoint{pid, x, y, z});
    }
    if (out.points.empty()) throw std::runtime_error("没有可解析的测量点");
    auto val = validate_points(out.points);
    val.format_errors.insert(val.format_errors.end(),
                             out.issues.format_errors.begin(), out.issues.format_errors.end());
    out.issues = std::move(val);
    return out;
}

std::vector<XY> import_boundary_file(const std::string& utf8_path) {
    std::string ext = file_extension_lower(utf8_path);
    std::string text = decode_text_auto(read_file_bytes(utf8_path));
    if (ext == ".dxf") {
        auto polys = parse_dxf_polylines(text);
        if (polys.empty()) throw std::runtime_error("DXF 中未找到多段线 (LWPOLYLINE / POLYLINE)");
        auto best_it = polys.begin();
        double best_score = -1.0;
        for (auto it = polys.begin(); it != polys.end(); ++it) {
            if (it->pts.size() < 3) continue;
            std::vector<XY> ring;
            for (const auto& p : it->pts) ring.push_back({p.x, p.y});
            double area = std::abs(signed_area(ring));
            std::string llow = to_lower_ascii(it->layer);
            double bonus = (llow.find("boundary") != std::string::npos ||
                            it->layer.find("边界") != std::string::npos ||
                            it->layer.find("红线") != std::string::npos ||
                            llow.find("jzx") != std::string::npos) ? 1e18 : 0.0;
            if (bonus + area > best_score) {
                best_score = bonus + area;
                best_it = it;
            }
        }
        std::vector<XY> out;
        for (const auto& p : best_it->pts) out.push_back({p.x, p.y});
        if (out.size() >= 2 && out.front() == out.back()) out.pop_back();
        if (out.size() < 3) throw std::runtime_error("选中的 DXF 多段线顶点数不足 3 个");
        return out;
    }

    std::vector<XY> boundary;
    std::istringstream ss(text);
    std::string raw;
    while (std::getline(ss, raw)) {
        std::string line = trim(raw);
        if (line.empty()) continue;
        auto f = split_line_fields(line);
        double x = 0.0, y = 0.0;
        if (f.size() >= 2 && parse_double_strict(f[0], x) && parse_double_strict(f[1], y)) {
            boundary.push_back({x, y});
        } else if (f.size() >= 3 && parse_double_strict(f[1], x) && parse_double_strict(f[2], y)) {
            boundary.push_back({x, y});
        }
    }
    if (boundary.size() >= 2 && boundary.front() == boundary.back()) boundary.pop_back();
    if (boundary.size() < 3) throw std::runtime_error("边界至少需要 3 个有效坐标点");
    return boundary;
}

std::vector<Breakline> import_breaklines_dxf(const std::string& utf8_path) {
    std::string text = decode_text_auto(read_file_bytes(utf8_path));
    auto polys = parse_dxf_polylines(text);
    std::vector<Breakline> out;
    for (size_t i = 0; i < polys.size(); ++i) {
        if (polys[i].pts.size() < 2) continue;
        Breakline bl;
        bl.name = polys[i].layer.empty() ? ("DXF-" + std::to_string(i + 1)) : polys[i].layer;
        bl.points = std::move(polys[i].pts);
        bl.closed = polys[i].closed;
        out.push_back(std::move(bl));
    }
    return out;
}

namespace {

json points_to_json(const std::vector<SurveyPoint>& pts) {
    json arr = json::array();
    for (const auto& p : pts) {
        arr.push_back({
            {"id", p.id},
            {"x", p.x},
            {"y", p.y},
            {"z", p.z},
            {"design_z", p.design_z},
            {"has_design_z", p.has_design_z}
        });
    }
    return arr;
}

std::vector<SurveyPoint> points_from_json(const json& arr) {
    std::vector<SurveyPoint> pts;
    if (!arr.is_array()) return pts;
    for (const auto& row : arr) {
        double z = row.value("z", 0.0);
        double dz = row.value("design_z", 0.0);
        bool has_dz = row.value("has_design_z", row.contains("design_z"));
        pts.push_back(SurveyPoint{
            row.value("id", std::string("P")),
            row.value("x", 0.0),
            row.value("y", 0.0),
            z,
            dz,
            has_dz ? (z - dz) : 0.0,
            has_dz
        });
    }
    return pts;
}

} // namespace

ProjectData load_project_json(const std::string& utf8_path) {
    std::string text = decode_text_auto(read_file_bytes(utf8_path));
    json j = json::parse(text);
    if (j.contains("format") && !j["format"].is_null() && j["format"] != "tin-earthwork-project") {
        throw std::runtime_error("不是有效的 TIN 土方工程文件");
    }
    ProjectData p;
    p.project_name = j.value("project_name", std::string("TIN土方计算项目"));
    p.points = points_from_json(j.value("points", json::array()));
    p.compare_points = points_from_json(j.value("compare_points", json::array()));
    p.compare_source = j.value("compare_source", std::string(""));

    if (j.contains("boundary") && j["boundary"].is_array()) {
        for (const auto& pt : j["boundary"]) {
            if (pt.is_array() && pt.size() >= 2) {
                p.boundary.push_back({pt[0].get<double>(), pt[1].get<double>()});
            }
        }
    }
    if (j.contains("holes") && j["holes"].is_array()) {
        for (const auto& ring : j["holes"]) {
            if (!ring.is_array()) continue;
            std::vector<XY> poly;
            for (const auto& pt : ring) {
                if (pt.is_array() && pt.size() >= 2) {
                    poly.push_back({pt[0].get<double>(), pt[1].get<double>()});
                }
            }
            if (poly.size() >= 3) p.holes.push_back(std::move(poly));
        }
    }
    if (j.contains("breaklines") && j["breaklines"].is_array()) {
        for (const auto& blj : j["breaklines"]) {
            Breakline bl;
            bl.name = blj.value("name", std::string("特征线"));
            bl.closed = blj.value("closed", false);
            if (blj.contains("points") && blj["points"].is_array()) {
                for (const auto& pt : blj["points"]) {
                    if (pt.is_array() && pt.size() >= 3) {
                        bl.points.push_back(SurveyPoint{"", pt[0].get<double>(), pt[1].get<double>(), pt[2].get<double>()});
                    }
                }
            }
            if (bl.points.size() >= 2) p.breaklines.push_back(std::move(bl));
        }
    }

    std::string mode = j.value("design_mode", std::string("flat"));
    if (mode == "plane") p.settings.design_mode = DesignMode::Plane;
    else if (mode == "compare") p.settings.design_mode = DesignMode::Compare;
    else p.settings.design_mode = DesignMode::Flat;

    p.settings.design_elevation = j.value("design_elevation", 0.0);
    if (j.contains("design_plane") && j["design_plane"].is_object()) {
        const auto& dp = j["design_plane"];
        p.settings.design_plane = PlaneDesign{
            dp.value("x0", 0.0), dp.value("y0", 0.0), dp.value("h0", 0.0),
            dp.value("slope_x", 0.0), dp.value("slope_y", 0.0)
        };
    }
    p.settings.use_partition = j.value("use_partition", false);
    if (j.contains("partition") && j["partition"].is_object()) {
        for (auto it = j["partition"].begin(); it != j["partition"].end(); ++it) {
            p.settings.partition[it.key()] = it.value().get<double>();
        }
    }
    if (j.contains("grid_check") && j["grid_check"].is_object()) {
        const auto& gc = j["grid_check"];
        p.settings.grid_enabled = gc.value("enabled", false);
        if (gc.contains("spacing") && gc["spacing"].is_number()) {
            p.settings.grid_spacing = gc["spacing"].get<double>();
        }
    }
    if (j.contains("contours") && j["contours"].is_object()) {
        const auto& ct = j["contours"];
        p.settings.contours_enabled = ct.value("enabled", true);
        if (ct.contains("interval") && ct["interval"].is_number()) {
            p.settings.contour_interval = ct["interval"].get<double>();
        }
    }
    if (j.contains("max_edge_length") && j["max_edge_length"].is_number()) {
        p.settings.max_edge_length = j["max_edge_length"].get<double>();
    }
    if (j.contains("soil_factors") && j["soil_factors"].is_object()) {
        const auto& sf = j["soil_factors"];
        p.settings.soil_factors.loose = sf.value("loose", 1.0);
        p.settings.soil_factors.compact = sf.value("compact", 1.0);
    }
    return p;
}

void save_project_json(const std::string& utf8_path, const ProjectData& project) {
    std::string mode_str = "flat";
    if (project.settings.design_mode == DesignMode::Plane) mode_str = "plane";
    else if (project.settings.design_mode == DesignMode::Compare) mode_str = "compare";

    json boundary_j = json::array();
    for (const auto& pt : project.boundary) boundary_j.push_back({pt.x, pt.y});

    json holes_j = json::array();
    for (const auto& h : project.holes) {
        json ring = json::array();
        for (const auto& pt : h) ring.push_back({pt.x, pt.y});
        holes_j.push_back(std::move(ring));
    }

    json bl_j = json::array();
    for (const auto& bl : project.breaklines) {
        json pts = json::array();
        for (const auto& pt : bl.points) pts.push_back({pt.x, pt.y, pt.z});
        bl_j.push_back({{"name", bl.name}, {"closed", bl.closed}, {"points", std::move(pts)}});
    }

    json part_j = json::object();
    for (const auto& kv : project.settings.partition) {
        part_j[kv.first] = kv.second;
    }

    json payload = {
        {"format", "tin-earthwork-project"},
        {"format_version", 3},
        {"app_version", "2.1.0-cpp"},
        {"project_name", project.project_name},
        {"design_mode", mode_str},
        {"design_elevation", project.settings.design_elevation},
        {"design_plane", {
            {"x0", project.settings.design_plane.x0},
            {"y0", project.settings.design_plane.y0},
            {"h0", project.settings.design_plane.h0},
            {"slope_x", project.settings.design_plane.slope_x},
            {"slope_y", project.settings.design_plane.slope_y}
        }},
        {"use_partition", project.settings.use_partition},
        {"partition", part_j},
        {"grid_check", {{"enabled", project.settings.grid_enabled}, {"spacing", project.settings.grid_spacing}}},
        {"contours", {{"enabled", project.settings.contours_enabled},
                      {"interval", project.settings.contour_interval > 0 ? json(project.settings.contour_interval) : json(nullptr)}}},
        {"max_edge_length", project.settings.max_edge_length > 0 ? json(project.settings.max_edge_length) : json(nullptr)},
        {"soil_factors", {{"loose", project.settings.soil_factors.loose}, {"compact", project.settings.soil_factors.compact}}},
        {"compare_source", project.compare_source},
        {"boundary", boundary_j},
        {"holes", holes_j},
        {"breaklines", bl_j},
        {"points", points_to_json(project.points)},
        {"compare_points", points_to_json(project.compare_points)}
    };
    write_utf8_text(utf8_path, payload.dump(2), false);
}

void export_summary_csv(const CalculationResult& result, const std::string& utf8_path) {
    std::ostringstream os;
    os << "项目,数值,单位,说明\n";
    os << "总挖方量," << fmt3(result.total_cut) << ",m³,高于比较面部分\n";
    os << "总填方量," << fmt3(result.total_fill) << ",m³,低于比较面部分\n";
    os << "挖填净值," << fmt3(result.net_volume) << ",m³,正为净挖、负为净填\n";
    os << "有效计算面积," << fmt3(result.computed_area) << ",m²,参与计算的水平面积\n";
    if (result.boundary_area > 0.0) {
        os << "计算边界面积," << fmt3(result.boundary_area) << ",m²,已扣除挖空区\n";
    }
    os << "三角形总数," << result.triangle_count << ",个,参与计算的 TIN 单元\n";
    os << "混合挖填三角形," << result.mixed_triangle_count << ",个,按零填挖线精确分割\n";
    os << "比较面,\"" << result.design_description << "\",,\n";
    if (result.grid_check.has_value()) {
        const auto& g = *result.grid_check;
        os << "方格网法挖方," << fmt3(g.total_cut) << ",m³,边长 " << g.spacing << " m\n";
        os << "方格网法填方," << fmt3(g.total_fill) << ",m³,边长 " << g.spacing << " m\n";
        os << "方格网法净方量," << fmt3(g.net_volume()) << ",m³,与TIN法差 " << fmt3(g.net_volume() - result.net_volume) << " m³\n";
    }
    write_utf8_text(utf8_path, os.str(), true);
}

void export_detail_csv(const CalculationResult& result, const std::string& utf8_path) {
    std::ostringstream os;
    os << "三角形编号,顶点1,顶点2,顶点3,边界内面积(m²),平均高差(m),挖方量(m³),填方量(m³),净体积(m³),类型\n";
    for (const auto& tri : result.triangles) {
        if (tri.is_boundary) continue;
        std::string kind = tri.is_mixed ? "混合" : (tri.volume >= 0.0 ? "挖方" : "填方");
        if (tri.is_clipped) kind += "(裁剪)";
        os << tri.id << ","
           << tri.p0.id << "," << tri.p1.id << "," << tri.p2.id << ","
           << fmt3(tri.area) << "," << fmt3(tri.avg_delta_z) << ","
           << fmt3(tri.cut_volume) << "," << fmt3(tri.fill_volume) << ","
           << fmt3(tri.volume) << "," << kind << "\n";
    }
    write_utf8_text(utf8_path, os.str(), true);
}

void export_report_txt(const CalculationResult& result, int point_count,
                       const std::string& project_name, const std::string& utf8_path) {
    std::time_t now = std::time(nullptr);
    std::tm tm_now{};
#ifdef _WIN32
    localtime_s(&tm_now, &now);
#else
    localtime_r(&now, &tm_now);
#endif
    char tbuf[64]{};
    std::strftime(tbuf, sizeof(tbuf), "%Y-%m-%d %H:%M:%S", &tm_now);

    std::ostringstream os;
    os << "============================================================\n";
    os << "          " << project_name << " - TIN 土方计算报告 (C++ CAD版)\n";
    os << "============================================================\n\n";
    os << "【工程基本信息】\n";
    os << "计算时间: " << tbuf << "\n";
    os << "测点总数: " << point_count << "\n";
    os << "参与计算三角形数: " << result.triangle_count
       << "（其中混合挖填 " << result.mixed_triangle_count
       << " 个，边界裁剪 " << result.clipped_triangle_count << " 个）\n";
    os << "比较面说明: " << result.design_description << "\n";
    os << "有效计算面积: " << fmt3(result.computed_area) << " m²\n";
    if (result.boundary_area > 0.0) {
        os << "计算边界面积: " << fmt3(result.boundary_area) << " m²\n";
    }
    os << "\n【挖填方量汇总】\n";
    os << "总挖方量: " << fmt3(result.total_cut) << " m³\n";
    os << "总填方量: " << fmt3(result.total_fill) << " m³\n";
    os << "挖填净值: " << fmt3(result.net_volume) << " m³（"
       << (result.net_volume >= 0.0 ? "需外运土方" : "需外借土方") << "）\n";
    if (!result.soil_balance.factors.is_default()) {
        os << "挖方松方量: " << fmt3(result.soil_balance.cut_loose()) << " m³\n";
        os << "填方所需自然方: " << fmt3(result.soil_balance.fill_natural()) << " m³\n";
    }
    if (result.grid_check.has_value()) {
        const auto& g = *result.grid_check;
        os << "\n【方格网法校核】\n";
        os << "方格边长: " << g.spacing << " m（有效方格 " << g.cells.size() << " 个）\n";
        os << "方格网挖方: " << fmt3(g.total_cut) << " m³（差值 " << fmt3(g.total_cut - result.total_cut) << " m³）\n";
        os << "方格网填方: " << fmt3(g.total_fill) << " m³（差值 " << fmt3(g.total_fill - result.total_fill) << " m³）\n";
    }
    if (!result.warnings.empty()) {
        os << "\n【工程提示】\n";
        for (const auto& w : result.warnings) os << "- " << w << "\n";
    }
    os << "\n============================================================\n";
    write_utf8_text(utf8_path, os.str(), false);
}

void export_dxf_r12(const CalculationResult& result, const std::string& utf8_path) {
    std::ostringstream os;
    os << std::fixed << std::setprecision(4);

    auto write_polyline = [&](const std::vector<XY>& pts, const std::string& layer, int color, bool closed) {
        if (pts.size() < 2) return;
        os << "0\nPOLYLINE\n8\n" << layer << "\n62\n" << color << "\n66\n1\n70\n" << (closed ? 1 : 0) << "\n";
        for (const auto& p : pts) {
            os << "0\nVERTEX\n8\n" << layer << "\n10\n" << p.x << "\n20\n" << p.y << "\n30\n0.0\n";
        }
        os << "0\nSEQEND\n";
    };
    auto write_line = [&](const XY& a, const XY& b, const std::string& layer, int color) {
        os << "0\nLINE\n8\n" << layer << "\n62\n" << color
           << "\n10\n" << a.x << "\n20\n" << a.y << "\n30\n0.0"
           << "\n11\n" << b.x << "\n21\n" << b.y << "\n31\n0.0\n";
    };

    os << "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n0\nENDSEC\n";
    os << "0\nSECTION\n2\nENTITIES\n";

    if (result.boundary_points.size() >= 3) {
        write_polyline(result.boundary_points, "BOUNDARY", 4, true); // 青色边界
    }
    for (const auto& hole : result.holes) {
        write_polyline(hole, "HOLE", 1, true); // 红色挖空区
    }
    for (const auto& bl : result.breakline_polylines) {
        write_polyline(bl, "BREAKLINE", 5, false); // 蓝色特征线
    }
    for (const auto& tri : result.triangles) {
        if (tri.is_boundary) continue;
        XY a{tri.p0.x, tri.p0.y}, b{tri.p1.x, tri.p1.y}, c{tri.p2.x, tri.p2.y};
        write_line(a, b, "TIN", 8);
        write_line(b, c, "TIN", 8);
        write_line(c, a, "TIN", 8);
        for (const auto& zs : tri.zero_segments) {
            write_line(zs.first, zs.second, "ZERO_CONTOUR", 2); // 黄色零填挖线
        }
    }
    if (result.contours.has_value()) {
        for (const auto& line : result.contours->lines) {
            write_polyline(line.polyline,
                           line.major ? "CONTOUR_MAJOR" : "CONTOUR_MINOR",
                           line.major ? 30 : 34, false);
        }
    }
    if (result.grid_check.has_value()) {
        for (const auto& cell : result.grid_check->cells) {
            write_polyline(
                {{cell.x0, cell.y0}, {cell.x1, cell.y0}, {cell.x1, cell.y1}, {cell.x0, cell.y1}},
                "GRID", 4, true);
        }
    }
    os << "0\nENDSEC\n0\nEOF\n";
    write_utf8_text(utf8_path, os.str(), false);
}

void export_cass_dat(const std::vector<SurveyPoint>& points, const std::string& utf8_path, const std::string& code) {
    if (points.empty()) throw std::runtime_error("没有可导出的测量点");
    std::ostringstream os;
    os << std::fixed << std::setprecision(3);
    for (const auto& pt : points) {
        os << pt.id << "," << code << "," << pt.x << "," << pt.y << "," << pt.z << "\n";
    }
    write_utf8_text(utf8_path, os.str(), false);
}

void export_sections_csv(const SectionMethodResult& sections, const std::string& utf8_path) {
    if (sections.stations.empty()) throw std::runtime_error("没有可导出的平行断面数据");
    std::ostringstream os;
    os << std::fixed << std::setprecision(3);
    os << "桩号,里程(m),有效宽度(m),挖方面积(m²),填方面积(m²),最大挖深(m),最大填高(m),段间挖方(m³),段间填方(m³)\n";
    for (const auto& st : sections.stations) {
        os << st.name << ","
           << st.offset << ","
           << st.valid_width << ","
           << st.cut_area << ","
           << st.fill_area << ","
           << st.max_cut << ","
           << st.max_fill << ","
           << st.seg_cut_vol << ","
           << st.seg_fill_vol << "\n";
    }
    os << "合计," << sections.total_length << ",,,,,,"
       << sections.total_cut << "," << sections.total_fill << "\n";
    write_utf8_text(utf8_path, os.str(), true);
}

void export_corridor_csv(const CorridorResult& corridor, const std::string& utf8_path) {
    if (corridor.stations.empty()) throw std::runtime_error("没有可导出的廊道断面数据");
    std::ostringstream os;
    os << std::fixed << std::setprecision(3);
    os << "桩号,里程(m),原地面高程(m),设计标高(m),挖方面积(m²),填方面积(m²),段间挖方(m³),段间填方(m³),Bruckner累积土方(m³)\n";
    for (const auto& st : corridor.stations) {
        os << st.name << "," << st.chainage << "," << st.ground_z << "," << st.design_z << ","
           << st.cut_area << "," << st.fill_area << "," << st.seg_cut_vol << ","
           << st.seg_fill_vol << "," << st.cum_mass << "\n";
    }
    write_utf8_text(utf8_path, os.str(), true);
}

void export_survey_recommendations_csv(const UncertaintyReport& uncertainty, const std::string& utf8_path) {
    if (uncertainty.recommendations.empty()) {
        throw std::runtime_error("没有可导出的补测点推荐数据");
    }
    std::ostringstream os;
    os << std::fixed << std::setprecision(3);
    os << "序号,X(东坐标),Y(北坐标),预估高程Z(m),局部误差尺度(m3),预计降误差(m3),推荐原因\n";
    for (const auto& r : uncertainty.recommendations) {
        os << r.rank << "," << r.x << "," << r.y << "," << r.estimated_z << ","
           << r.error_scale << "," << r.expected_error_drop << ",\"" << r.reason << "\"\n";
    }
    write_utf8_text(utf8_path, os.str(), true);
}

void export_sensitivity_csv(const SensitivityCurveResult& curve, const std::string& utf8_path) {
    if (curve.points.empty()) {
        throw std::runtime_error("没有可导出的标高敏感性曲线数据");
    }
    std::ostringstream os;
    os << std::fixed << std::setprecision(3);
    os << "设计标高(m),挖方量(m³),填方量(m³),净方量(m³),估算综合费用(元)\n";
    for (const auto& p : curve.points) {
        os << p.elevation << "," << p.cut_volume << "," << p.fill_volume << ","
           << p.net_volume << "," << p.total_cost << "\n";
    }
    write_utf8_text(utf8_path, os.str(), true);
}

void export_ai_overlays_dxf(
    const CalculationResult* result,
    const SiteHealthReport* health,
    const UncertaintyReport* uncertainty,
    const HaulPlanResult* haul,
    const SlopeGradingResult* slope,
    const std::string& utf8_path) {
    std::ostringstream os;
    os << std::fixed << std::setprecision(4);
    os << "0\nSECTION\n2\nHEADER\n0\nENDSEC\n"
       << "0\nSECTION\n2\nENTITIES\n";

    auto emit_point_cross = [&](double x, double y, double z, const char* layer, int color, double r, const std::string& label) {
        os << "0\nLINE\n8\n" << layer << "\n62\n" << color << "\n"
           << "10\n" << (x - r) << "\n20\n" << (y - r) << "\n30\n" << z << "\n"
           << "11\n" << (x + r) << "\n21\n" << (y + r) << "\n31\n" << z << "\n";
        os << "0\nLINE\n8\n" << layer << "\n62\n" << color << "\n"
           << "10\n" << (x - r) << "\n20\n" << (y + r) << "\n30\n" << z << "\n"
           << "11\n" << (x + r) << "\n21\n" << (y - r) << "\n31\n" << z << "\n";
        os << "0\nCIRCLE\n8\n" << layer << "\n62\n" << color << "\n"
           << "10\n" << x << "\n20\n" << y << "\n30\n" << z << "\n40\n" << r << "\n";
        if (!label.empty()) {
            os << "0\nTEXT\n8\n" << layer << "\n62\n" << color << "\n"
               << "10\n" << (x + r * 1.2) << "\n20\n" << y << "\n30\n" << z << "\n"
               << "40\n" << std::max(0.8, r * 0.8) << "\n1\n" << label << "\n";
        }
    };

    if (result) {
        for (const auto& t : result->triangles) {
            if (t.is_boundary) continue;
            for (const auto& seg : t.zero_segments) {
                os << "0\nLINE\n8\nZERO_LINE\n62\n2\n"
                   << "10\n" << seg.first.x << "\n20\n" << seg.first.y << "\n30\n0.0\n"
                   << "11\n" << seg.second.x << "\n21\n" << seg.second.y << "\n31\n0.0\n";
            }
        }
    }
    if (health) {
        for (const auto& a : health->anomalies) {
            emit_point_cross(a.x, a.y, a.z, "AI_ANOMALY", 1, 2.5, a.point_id);
        }
    }
    if (uncertainty) {
        for (const auto& r : uncertainty->recommendations) {
            emit_point_cross(r.x, r.y, r.estimated_z, "AI_SURVEY_REC", 6, 2.2, "REC#" + std::to_string(r.rank));
        }
    }
    if (haul) {
        for (const auto& fl : haul->flows) {
            os << "0\nLINE\n8\nAI_HAUL_FLOW\n62\n3\n"
               << "10\n" << fl.from_xy.x << "\n20\n" << fl.from_xy.y << "\n30\n0.0\n"
               << "11\n" << fl.to_xy.x << "\n21\n" << fl.to_xy.y << "\n31\n0.0\n";
        }
    }
    if (slope && slope->daylight_ring.size() >= 3) {
        os << "0\nPOLYLINE\n8\nAI_SLOPE_DAYLIGHT\n62\n4\n66\n1\n70\n1\n";
        for (const auto& p : slope->daylight_ring) {
            os << "0\nVERTEX\n8\nAI_SLOPE_DAYLIGHT\n10\n" << p.x << "\n20\n" << p.y << "\n30\n0.0\n";
        }
        os << "0\nSEQEND\n";
        for (const auto& tk : slope->slope_ticks) {
            os << "0\nLINE\n8\nAI_SLOPE_DAYLIGHT\n62\n4\n"
               << "10\n" << tk.first.x << "\n20\n" << tk.first.y << "\n30\n0.0\n"
               << "11\n" << tk.second.x << "\n21\n" << tk.second.y << "\n31\n0.0\n";
        }
    }

    os << "0\nENDSEC\n0\nEOF\n";
    write_utf8_text(utf8_path, os.str(), false);
}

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
    const SteppedPlatformResult* stepped,
    const FleetEstimateResult* fleet,
    const GradeParetoResult* pareto,
    const MultiBenchResult* multi_bench,
    const GeoStrataResult* geo_strata,
    const BishopStabilityResult* bishop,
    const StormwaterDesignResult* stormwater,
    const CarbonBalanceResult* carbon,
    const StorageCurveResult* storage,
    const BuildingPadResult* pad,
    const StakeoutTableResult* stakeout,
    const PipeTrenchResult* trench,
    const ProgressAuditResult* progress,
    const StockpileResult* stockpile,
    const ViewshedResult* viewshed,
    const SolarSuitabilityResult* solar,
    const FloodSimResult* flood,
    const PhasingPlanResult* phasing,
    const BoreholeBedrockResult* borehole) {
    auto esc = [](const std::string& s) {
        std::string r;
        r.reserve(s.size());
        for (char c : s) {
            if (c == '&') r += "&amp;";
            else if (c == '<') r += "&lt;";
            else if (c == '>') r += "&gt;";
            else r.push_back(c);
        }
        return r;
    };

    std::ostringstream os;
    os << std::fixed << std::setprecision(2);
    os << "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"UTF-8\">"
       << "<title>" << esc(project.project_name) << " — AI 土方决策报告</title>"
       << "<style>"
       << "body{font-family:-apple-system,'Microsoft YaHei',sans-serif;background:#f8fafc;color:#0f172a;margin:32px auto;max-width:980px;line-height:1.55;}"
       << "h1{border-bottom:3px solid #2563eb;padding-bottom:8px;font-size:24px;}"
       << "h2{margin-top:26px;font-size:17px;border-left:4px solid #2563eb;padding-left:10px;}"
       << ".grid{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:14px 0;}"
       << ".card{background:#fff;border:1px solid #cbd5e1;border-radius:8px;padding:12px 14px;}"
       << ".card .k{font-size:12px;color:#475569;}.card .v{font-size:20px;font-weight:700;margin-top:4px;}"
       << "table{width:100%;border-collapse:collapse;background:#fff;margin-top:8px;font-size:13px;}"
       << "th,td{border:1px solid #cbd5e1;padding:7px 10px;text-align:left;}"
       << "th{background:#e2e8f0;}"
       << ".badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;background:#dbeafe;color:#1e40af;}"
       << "@media print{body{margin:12px;background:#fff;}}"
       << "</style></head><body>";

    os << "<h1>" << esc(project.project_name) << " — 南方CASS AI 土方智能决策报告</h1>";
    os << "<p>测点总数: <b>" << project.points.size() << "</b>";
    if (health) os << " &nbsp;|&nbsp; 数据健康分: <span class=\"badge\">" << health->health_score << " / 100</span>";
    os << "</p>";

    if (result) {
        os << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">总挖方 (Cut)</div><div class=\"v\" style=\"color:#dc2626\">" << result->total_cut << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">总填方 (Fill)</div><div class=\"v\" style=\"color:#0284c7\">" << result->total_fill << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">挖填净方 (Net)</div><div class=\"v\">" << result->net_volume << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">计算面积 (Area)</div><div class=\"v\">" << result->computed_area << " m²</div></div>"
           << "</div>";
    }

    if (grade_opt) {
        double max_c = std::max({grade_opt->flat_balance.total_cost, grade_opt->best_fit.total_cost, grade_opt->optimized.total_cost, 1.0});
        auto bar_w = [&](double c) { return 420.0 * (c / max_c); };
        os << "<h2>1. 设计面-土方调配联合费用优化对照</h2>"
           << "<svg width=\"660\" height=\"126\" viewBox=\"0 0 660 126\" xmlns=\"http://www.w3.org/2000/svg\" style=\"background:#fff;border:1px solid #cbd5e1;border-radius:8px;padding:6px\">"
           << "<text x=\"10\" y=\"28\" font-size=\"12\" fill=\"#334155\">平场平衡</text>"
           << "<rect x=\"120\" y=\"14\" width=\"" << bar_w(grade_opt->flat_balance.total_cost) << "\" height=\"20\" fill=\"#94a3b8\" rx=\"3\"/>"
           << "<text x=\"" << (128 + bar_w(grade_opt->flat_balance.total_cost)) << "\" y=\"28\" font-size=\"12\">¥" << grade_opt->flat_balance.total_cost << "</text>"
           << "<text x=\"10\" y=\"66\" font-size=\"12\" fill=\"#334155\">最小二乘</text>"
           << "<rect x=\"120\" y=\"52\" width=\"" << bar_w(grade_opt->best_fit.total_cost) << "\" height=\"20\" fill=\"#3b82f6\" rx=\"3\"/>"
           << "<text x=\"" << (128 + bar_w(grade_opt->best_fit.total_cost)) << "\" y=\"66\" font-size=\"12\">¥" << grade_opt->best_fit.total_cost << "</text>"
           << "<text x=\"10\" y=\"104\" font-size=\"12\" font-weight=\"700\" fill=\"#15803d\">AI 联合最优</text>"
           << "<rect x=\"120\" y=\"90\" width=\"" << bar_w(grade_opt->optimized.total_cost) << "\" height=\"20\" fill=\"#16a34a\" rx=\"3\"/>"
           << "<text x=\"" << (128 + bar_w(grade_opt->optimized.total_cost)) << "\" y=\"104\" font-size=\"12\" font-weight=\"700\">¥" << grade_opt->optimized.total_cost << " (省 " << grade_opt->savings_pct_vs_flat << "%)</text>"
           << "</svg>";

        os << "<table><tr><th>方案</th><th>H0 (m)</th><th>ix / iy (%)</th><th>挖方 (m³)</th><th>填方 (m³)</th><th>总费用 (元)</th></tr>";
        auto trow = [&](const GradePlanSummary& s) {
            os << "<tr><td>" << esc(s.label) << "</td><td>" << s.plane.h0 << "</td><td>"
               << s.plane.slope_x << " / " << s.plane.slope_y << "</td><td>"
               << s.cut_volume << "</td><td>" << s.fill_volume << "</td><td><b>" << s.total_cost << "</b></td></tr>";
        };
        trow(grade_opt->flat_balance);
        trow(grade_opt->best_fit);
        trow(grade_opt->optimized);
        os << "</table>";
    }

    if (health) {
        os << "<h2>2. 测点质量与空间异常诊断</h2><p>" << esc(health->summary) << "</p>";
        if (!health->anomalies.empty()) {
            os << "<table><tr><th>点号</th><th>X</th><th>Y</th><th>实测Z</th><th>预测Z</th><th>残差</th><th>说明</th></tr>";
            for (const auto& a : health->anomalies) {
                os << "<tr><td>" << esc(a.point_id) << "</td><td>" << a.x << "</td><td>" << a.y
                   << "</td><td>" << a.z << "</td><td>" << a.expected_z << "</td><td>" << a.residual
                   << "</td><td>" << esc(a.reason) << "</td></tr>";
            }
            os << "</table>";
        }
    }

    if (uncertainty) {
        os << "<h2>3. 不确定度评定与补测推荐</h2><p>" << esc(uncertainty->summary) << "</p>";
        if (!uncertainty->recommendations.empty()) {
            os << "<table><tr><th>序号</th><th>X</th><th>Y</th><th>预估 Z</th><th>预计降误差</th><th>推荐理由</th></tr>";
            for (const auto& r : uncertainty->recommendations) {
                os << "<tr><td>#" << r.rank << "</td><td>" << r.x << "</td><td>" << r.y
                   << "</td><td>" << r.estimated_z << "</td><td>" << r.expected_error_drop
                   << "</td><td>" << esc(r.reason) << "</td></tr>";
            }
            os << "</table>";
        }
    }

    if (significance || drainage) {
        os << "<h2>4. 变化显著性 LoD 与场地排水风险</h2>";
        if (significance) os << "<p><b>变化显著性：</b>" << esc(significance->summary) << "</p>";
        if (drainage) os << "<p><b>排水积水：</b>" << esc(drainage->summary) << "</p>";
    }

    if (diagnosis && !diagnosis->items.empty()) {
        os << "<h2>5. AI 工程综合建议</h2><ul>";
        for (const auto& it : diagnosis->items) {
            os << "<li><b>[" << esc(it.title) << "]</b> " << esc(it.detail) << "</li>";
        }
        os << "</ul>";
    }

    if (stepped) {
        os << "<h2>6. 双级台阶斜坡平场对比</h2>"
           << "<p>" << esc(stepped->summary) << "</p>"
           << "<table><tr><th>指标</th><th>单平场平衡 H0</th><th>双级台阶最优</th></tr>"
           << "<tr><td>设计标高 (m)</td><td>" << stepped->single_pad_elevation
           << "</td><td>H1=" << stepped->bench1_elevation << " / H2=" << stepped->bench2_elevation << "</td></tr>"
           << "<tr><td>土方及挡墙造价 (元)</td><td>" << stepped->single_pad_cost
           << "</td><td><b>" << stepped->total_cost << "</b> (省 " << stepped->savings_pct << "%)</td></tr></table>";
    }

    if (fleet) {
        os << "<h2>7. 施工机械排班与工期台班</h2>"
           << "<p>" << esc(fleet->summary) << "</p>"
           << "<table><tr><th>挖机 (台)</th><th>自卸车 (辆)</th><th>压实机组 (套)</th><th>平均运距 (m)</th><th>预计工期 (天)</th><th>机械台班费 (元)</th></tr>"
           << "<tr><td>" << fleet->excavators_needed << "</td><td>" << fleet->trucks_needed
           << "</td><td>" << fleet->compaction_sets << "</td><td>" << fleet->avg_haul_dist_m
           << "</td><td>" << fleet->estimated_days << "</td><td><b>" << fleet->total_machine_cost
           << "</b></td></tr></table>";
    }

    if (pareto && !pareto->plans.empty()) {
        os << "<h2>8. 多目标 Pareto 设计面比选方案集</h2>"
           << "<p>" << esc(pareto->summary) << "</p>"
           << "<table><tr><th>策略标签</th><th>H0(m)</th><th>坡度(%)</th><th>挖+填总方量(m³)</th><th>最大挖/填深(m)</th><th>综合成本(元)</th></tr>";
        for (const auto& p : pareto->plans) {
            os << "<tr><td>" << esc(p.tag) << "</td><td>" << p.summary.plane.h0
               << "</td><td>" << p.slope_pct << "</td><td>" << p.total_moved_volume
               << "</td><td>" << p.max_cut_depth << " / " << p.max_fill_depth
               << "</td><td><b>" << p.summary.total_cost << "</b></td></tr>";
        }
        os << "</table>";
    }

    if (multi_bench && multi_bench->bench_count >= 2) {
        os << "<h2>9. 主坡向自适应多级台阶 DP 优化</h2>"
           << "<p>" << esc(multi_bench->summary) << "</p>"
           << "<table><tr><th>台号</th><th>设计标高(m)</th><th>面积(m²)</th><th>挖方(m³)</th><th>填方(m³)</th></tr>";
        for (const auto& bz : multi_bench->benches) {
            os << "<tr><td>第" << bz.index << "级</td><td>" << bz.elevation
               << "</td><td>" << bz.area << "</td><td>" << bz.cut_volume
               << "</td><td>" << bz.fill_volume << "</td></tr>";
        }
        os << "</table>";
    }

    if (geo_strata && !geo_strata->strata.empty()) {
        os << "<h2>10. 三维岩土分层算量与开挖造价</h2>"
           << "<p>" << esc(geo_strata->summary) << "</p>"
           << "<table><tr><th>岩土层</th><th>深度区间(m)</th><th>自然方(m³)</th><th>松散方(m³)</th><th>单价(元/m³)</th><th>造价(元)</th></tr>";
        for (const auto& s : geo_strata->strata) {
            os << "<tr><td>" << esc(s.name) << "</td><td>" << s.depth_from_m << "~" << s.depth_to_m
               << "</td><td>" << s.natural_volume_m3 << "</td><td>" << s.loose_volume_m3
               << "</td><td>" << s.unit_cost_per_m3 << "</td><td><b>" << s.subtotal_cost << "</b></td></tr>";
        }
        os << "</table>";
    }

    if (bishop && bishop->fs_min > 0.0) {
        os << "<h2>11. 边坡圆弧稳定分析 (Bishop 简化法)</h2>"
           << "<p>" << esc(bishop->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">最小安全系数 Fs</div><div class=\"v\">" << bishop->fs_min << "</div></div>"
           << "<div class=\"card\"><div class=\"k\">滑弧半径 R</div><div class=\"v\">" << bishop->crit_radius << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">入坡/出坡 X</div><div class=\"v\">" << bishop->entry_x << " ~ " << bishop->exit_x << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">稳定等级</div><div class=\"v\" style=\"font-size:14px\">" << esc(bishop->grade) << "</div></div>"
           << "</div>";
    }

    if (stormwater && stormwater->peak_discharge_m3s > 0.0) {
        os << "<h2>12. 流域排洪与涵洞水力设计 (Rational + Manning)</h2>"
           << "<p>" << esc(stormwater->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">设计洪峰流量 Qp</div><div class=\"v\">" << stormwater->peak_discharge_m3s << " m³/s</div></div>"
           << "<div class=\"card\"><div class=\"k\">推荐圆管涵</div><div class=\"v\">DN" << stormwater->culvert_dn_mm << "</div></div>"
           << "<div class=\"card\"><div class=\"k\">梯形边沟 b×H</div><div class=\"v\">" << stormwater->ditch_bottom_width_m << "×" << stormwater->ditch_depth_m << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">汇流历时 / 盆地</div><div class=\"v\">" << stormwater->tc_min << " min / " << stormwater->basin_count << " 处</div></div>"
           << "</div>";
    }

    if (carbon) {
        os << "<h2>13. 绿色施工碳排放与借弃土平衡 (ESG)</h2>"
           << "<p>" << esc(carbon->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">场内回用 (压实)</div><div class=\"v\">" << carbon->internal_reuse_m3 << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">外部借土 / 弃土</div><div class=\"v\" style=\"font-size:16px\">借 " << carbon->external_borrow_m3 << " / 弃 " << carbon->external_spoil_m3 << "</div></div>"
           << "<div class=\"card\"><div class=\"k\">全周期总油耗</div><div class=\"v\">" << carbon->total_diesel_l << " L</div></div>"
           << "<div class=\"card\"><div class=\"k\">碳排放当量</div><div class=\"v\" style=\"color:#0f766e\">" << carbon->total_co2e_ton << " tCO2e</div></div>"
           << "</div>";
    }

    if (storage && !storage->points.empty()) {
        os << "<h2>14. 调蓄池/库容-面积-水位曲线</h2>"
           << "<p>" << esc(storage->summary) << "</p>"
           << "<table><tr><th>水位高程(m)</th><th>淹没面积(m²)</th><th>累计库容(m³)</th></tr>";
        size_t step = std::max<size_t>(1, storage->points.size() / 6);
        for (size_t i = 0; i < storage->points.size(); i += step) {
            const auto& sp = storage->points[i];
            os << "<tr><td>" << sp.elevation << "</td><td>" << sp.flooded_area_m2
               << "</td><td><b>" << sp.storage_volume_m3 << "</b></td></tr>";
        }
        os << "</table>";
    }

    if (pad && pad->pad_area_m2 > 0.0) {
        os << "<h2>15. 建筑场坪放坡与正负零优化 (Building Pad)</h2>"
           << "<p>" << esc(pad->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">优化正负零 FFE</div><div class=\"v\">" << pad->ffe_elevation << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">场坪 / 扰动面积</div><div class=\"v\" style=\"font-size:16px\">" << pad->pad_area_m2 << " / " << pad->disturbed_area_m2 << " m²</div></div>"
           << "<div class=\"card\"><div class=\"k\">总挖方 (含坡)</div><div class=\"v\" style=\"color:#dc2626\">" << pad->total_cut_m3 << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">总填方 (含坡)</div><div class=\"v\" style=\"color:#0284c7\">" << pad->total_fill_m3 << " m³</div></div>"
           << "</div>";
    }

    if (stakeout && !stakeout->points.empty()) {
        os << "<h2>16. 施工现场放样控制清单</h2>"
           << "<p>" << esc(stakeout->summary) << "</p>";
    }

    if (trench && !trench->stations.empty()) {
        os << "<h2>17. 市政管沟土方与放坡支护</h2>"
           << "<p>" << esc(trench->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">管线长度 / 均挖深</div><div class=\"v\" style=\"font-size:16px\">"
           << trench->total_length_m << " m / " << trench->avg_depth_m << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">开挖 / 回填方量</div><div class=\"v\" style=\"font-size:16px\">"
           << trench->excavation_m3 << " / " << trench->backfill_m3 << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">多余弃土 / 垫层</div><div class=\"v\" style=\"font-size:16px\">"
           << trench->spoil_m3 << " / " << trench->bedding_m3 << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">双侧支护面积</div><div class=\"v\">" << trench->shoring_area_m2 << " m²</div></div>"
           << "</div>";
    }

    if (progress && progress->evaluated_area_m2 > 0.0) {
        os << "<h2>18. 两期实测地形动态进度结算与超挖审计</h2>"
           << "<p>" << esc(progress->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">总体完工率</div><div class=\"v\">" << progress->overall_completion_pct << "%</div></div>"
           << "<div class=\"card\"><div class=\"k\">应结算挖方 / 填方</div><div class=\"v\" style=\"font-size:16px\">"
           << progress->payable_cut_m3 << " / " << progress->payable_fill_m3 << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">核减超挖 / 超填</div><div class=\"v\" style=\"color:#dc2626;font-size:16px\">"
           << progress->over_cut_m3 << " / " << progress->over_fill_m3 << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">阶段应付工程款</div><div class=\"v\">¥" << progress->stage_payable_cost << "</div></div>"
           << "</div>";
    }

    if (stockpile && stockpile->footprint_area_m2 > 0.0) {
        os << "<h2>19. 料堆/渣土堆体体积与价值测算</h2>"
           << "<p>" << esc(stockpile->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">净堆体积</div><div class=\"v\">" << stockpile->volume_above_m3 << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">坡脚面积 / 最大堆高</div><div class=\"v\" style=\"font-size:16px\">"
           << stockpile->footprint_area_m2 << " m² / " << stockpile->max_height_m << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">估算质量</div><div class=\"v\">" << stockpile->mass_ton << " t</div></div>"
           << "<div class=\"card\"><div class=\"k\">估算货值</div><div class=\"v\">¥" << stockpile->estimated_value << "</div></div>"
           << "</div>";
    }

    if ((viewshed && !viewshed->rays.empty()) || (solar && solar->total_area_m2 > 0.0)) {
        os << "<h2>20. 三维通视视域与光伏场区坡向适建性</h2><div class=\"grid\">";
        if (viewshed && !viewshed->rays.empty()) {
            os << "<div class=\"card\"><div class=\"k\">360° 视域可视率</div><div class=\"v\">"
               << viewshed->visible_ratio_pct << "%</div></div>"
               << "<div class=\"card\"><div class=\"k\">可视面积</div><div class=\"v\">"
               << viewshed->visible_area_m2 << " m²</div></div>";
        }
        if (solar && solar->total_area_m2 > 0.0) {
            os << "<div class=\"card\"><div class=\"k\">A+B 优等适建占比 (" << esc(solar->dominant_aspect)
               << ")</div><div class=\"v\">" << solar->optimal_area_pct << "%</div></div>"
               << "<div class=\"card\"><div class=\"k\">光伏装机 / 年发电</div><div class=\"v\" style=\"font-size:16px\">"
               << solar->installable_mwp << " MWp / " << solar->annual_mwh << " MWh</div></div>";
        }
        os << "</div>";
    }

    if (flood && flood->total_area_m2 > 0.0) {
        os << "<h2>21. 洪水淹没演进与水深风险分级</h2>"
           << "<p>" << esc(flood->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">设定蓄洪水位</div><div class=\"v\">" << flood->water_level_m << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">淹没面积 / 占比</div><div class=\"v\" style=\"font-size:16px\">"
           << flood->flooded_area_m2 << " m² (" << flood->flooded_ratio_pct << "%)</div></div>"
           << "<div class=\"card\"><div class=\"k\">总蓄洪量</div><div class=\"v\" style=\"color:#0284c7\">" << flood->flood_volume_m3 << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">最大 / 均淹没深</div><div class=\"v\" style=\"font-size:16px\">"
           << flood->max_depth_m << " / " << flood->mean_depth_m << " m</div></div>"
           << "</div>";
    }

    if (phasing && !phasing->phases.empty()) {
        os << "<h2>22. 分期分区施工计划与累计 S 曲线</h2>"
           << "<p>" << esc(phasing->summary) << "</p>"
           << "<table><tr><th>期数</th><th>挖方(m³)</th><th>填方(m³)</th><th>工期(天)</th><th>累计进度</th><th>累计直接费</th></tr>";
        for (const auto& ph : phasing->phases) {
            os << "<tr><td>" << esc(ph.name) << "</td><td>" << ph.cut_m3 << "</td><td>" << ph.fill_m3
               << "</td><td>" << ph.duration_days << "</td><td><b>" << ph.cum_volume_pct
               << "%</b></td><td>¥" << ph.cum_cost << "</td></tr>";
        }
        os << "</table>";
    }

    if (borehole && borehole->borehole_count > 0) {
        os << "<h2>23. 地质钻孔 IDW 三维基岩面与石方爆破算量</h2>"
           << "<p>" << esc(borehole->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">一般土方开挖</div><div class=\"v\">" << borehole->soil_cut_m3 << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">风化岩开挖</div><div class=\"v\">" << borehole->weathered_rock_cut_m3 << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">坚硬岩爆破 (" << borehole->hard_rock_ratio_pct << "%)</div><div class=\"v\" style=\"color:#dc2626\">"
           << borehole->hard_rock_cut_m3 << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">炮孔进尺 / 总造价</div><div class=\"v\" style=\"font-size:16px\">"
           << borehole->blast_drill_meters << " m / ¥" << borehole->total_excavation_cost << "</div></div>"
           << "</div>";
    }

    os << "</body></html>";
    write_utf8_text(utf8_path, os.str(), false);
}

void export_boq_csv(
    const ProjectData& project,
    const CalculationResult& result,
    const HaulPlanResult* haul,
    const HaulCostParams& costs,
    const SlopeGradingResult* slope,
    const SteppedPlatformResult* stepped,
    const FleetEstimateResult* fleet,
    const std::string& utf8_path) {
    std::ostringstream os;
    os << std::fixed << std::setprecision(2);
    os << "项号,分部分项工程及费用名称,单位,工程量,综合单价(元),合价(元),工程备注\n";

    int idx = 1;
    double grand_total = 0.0;
    auto emit = [&](const std::string& name, const std::string& unit, double qty,
                    double price, double amt, const std::string& note, bool add_total = true) {
        os << idx++ << ",\"" << name << "\"," << unit << "," << qty << "," << price << "," << amt
           << ",\"" << note << "\"\n";
        if (add_total) grand_total += amt;
    };

    double cut_amt = result.total_cut * costs.cut_unit_cost;
    double fill_amt = result.total_fill * costs.fill_unit_cost;
    emit("场地平整一般土方开挖", "m3", result.total_cut, costs.cut_unit_cost, cut_amt,
         "工程: " + project.project_name + " (TIN法计算面积 " + std::to_string(static_cast<long long>(result.computed_area)) + " m2)");
    emit("场地土方回填分层碾压", "m3", result.total_fill, costs.fill_unit_cost, fill_amt,
         "压实系数参考 " + std::to_string(result.soil_balance.factors.compact));

    if (haul) {
        if (haul->cross_zone_hauled > 1e-3) {
            double haul_rate = (haul->avg_haul_distance / 100.0) * costs.haul_per_m3_100m;
            double haul_amt = haul->cross_zone_hauled * haul_rate;
            emit("场内跨区平衡土方转运", "m3", haul->cross_zone_hauled, haul_rate, haul_amt,
                 "加权平均运距 " + std::to_string(static_cast<int>(std::llround(haul->avg_haul_distance))) + " m");
        }
        if (haul->export_surplus > 1e-3) {
            double exp_amt = haul->export_surplus * costs.export_unit_cost;
            emit("余土弃土外运消纳", "m3", haul->export_surplus, costs.export_unit_cost, exp_amt,
                 "场内富余土方外运");
        }
        if (haul->borrow_deficit > 1e-3) {
            double bor_amt = haul->borrow_deficit * costs.borrow_unit_cost;
            emit("场外合格土源借土填筑", "m3", haul->borrow_deficit, costs.borrow_unit_cost, bor_amt,
                 "场内亏缺土方外购/外借");
        }
    }

    if (slope && (slope->slope_cut_volume > 1e-3 || slope->slope_fill_volume > 1e-3)) {
        double sc_amt = slope->slope_cut_volume * costs.cut_unit_cost;
        double sf_amt = slope->slope_fill_volume * costs.fill_unit_cost;
        emit("周边边坡挖方修坡", "m3", slope->slope_cut_volume, costs.cut_unit_cost, sc_amt,
             "边坡比 1:" + std::to_string(slope->cut_ratio));
        emit("周边边坡填方刷坡压实", "m3", slope->slope_fill_volume, costs.fill_unit_cost, sf_amt,
             "边坡比 1:" + std::to_string(slope->fill_ratio));
    }

    if (stepped && stepped->step_wall_cost > 1e-3) {
        double wall_area = stepped->split_length * stepped->step_height;
        emit("【比选参考】双级台阶挡墙/护坡支护", "m2", wall_area, stepped->wall_cost_per_m2,
             stepped->step_wall_cost, stepped->summary, false);
    }

    if (fleet && fleet->total_machine_cost > 1e-3) {
        double day_cost = fleet->total_machine_cost / std::max(0.5, fleet->estimated_days);
        emit("【施工参考】土方机械集群台班租赁", "天", fleet->estimated_days, day_cost,
             fleet->total_machine_cost, fleet->summary, false);
    }

    os << "合计,\"直接工程费用汇总\",元,,,," << grand_total << "\n";
    write_utf8_text(utf8_path, os.str(), true);
}

void export_pareto_csv(const GradeParetoResult& pareto, const std::string& utf8_path) {
    if (pareto.plans.empty()) {
        throw std::runtime_error("没有可导出的 Pareto 多目标方案");
    }
    std::ostringstream os;
    os << std::fixed << std::setprecision(3);
    os << "方案标签,H0(m),X坡度(%),Y坡度(%),合成坡度(%),挖方(m³),填方(m³),总土方量(m³),最大挖深(m),最大填高(m),外运余土(m³),借土缺方(m³),综合成本(元)\n";
    for (const auto& p : pareto.plans) {
        os << "\"" << p.tag << "\","
           << p.summary.plane.h0 << ","
           << p.summary.plane.slope_x << ","
           << p.summary.plane.slope_y << ","
           << p.slope_pct << ","
           << p.summary.cut_volume << ","
           << p.summary.fill_volume << ","
           << p.total_moved_volume << ","
           << p.max_cut_depth << ","
           << p.max_fill_depth << ","
           << p.summary.export_surplus << ","
           << p.summary.borrow_deficit << ","
           << p.summary.total_cost << "\n";
    }
    write_utf8_text(utf8_path, os.str(), true);
}

void export_geojson(
    const ProjectData& project,
    const CalculationResult* result,
    const SiteHealthReport* health,
    const UncertaintyReport* uncertainty,
    const MultiBenchResult* multi_bench,
    const CorridorResult* corridor,
    const PitResult* pit,
    const std::string& utf8_path) {
    json fc;
    fc["type"] = "FeatureCollection";
    fc["name"] = project.project_name;
    json features = json::array();

    auto ring_to_json = [](const std::vector<XY>& ring) {
        json coords = json::array();
        for (const auto& p : ring) coords.push_back({p.x, p.y});
        if (!ring.empty() && (ring.front().x != ring.back().x || ring.front().y != ring.back().y)) {
            coords.push_back({ring.front().x, ring.front().y});
        }
        return json::array({coords});
    };

    if (project.boundary.size() >= 3) {
        json props = {{"layer", "boundary"}, {"project", project.project_name}};
        if (result) {
            props["total_cut"] = result->total_cut;
            props["total_fill"] = result->total_fill;
            props["net_volume"] = result->net_volume;
            props["computed_area"] = result->computed_area;
        }
        features.push_back({
            {"type", "Feature"},
            {"geometry", {{"type", "Polygon"}, {"coordinates", ring_to_json(project.boundary)}}},
            {"properties", props}
        });
    } else if (result) {
        features.push_back({
            {"type", "Feature"},
            {"geometry", nullptr},
            {"properties", {
                {"layer", "project_summary"},
                {"project", project.project_name},
                {"total_cut", result->total_cut},
                {"total_fill", result->total_fill},
                {"net_volume", result->net_volume},
                {"computed_area", result->computed_area}
            }}
        });
    }

    if (health) {
        for (const auto& a : health->anomalies) {
            features.push_back({
                {"type", "Feature"},
                {"geometry", {{"type", "Point"}, {"coordinates", {a.x, a.y, a.z}}}},
                {"properties", {
                    {"layer", "anomaly"},
                    {"point_id", a.point_id},
                    {"expected_z", a.expected_z},
                    {"residual", a.residual},
                    {"reason", a.reason}
                }}
            });
        }
    }

    if (uncertainty) {
        for (const auto& r : uncertainty->recommendations) {
            features.push_back({
                {"type", "Feature"},
                {"geometry", {{"type", "Point"}, {"coordinates", {r.x, r.y, r.estimated_z}}}},
                {"properties", {
                    {"layer", "survey_recommendation"},
                    {"rank", r.rank},
                    {"expected_error_drop", r.expected_error_drop},
                    {"reason", r.reason}
                }}
            });
        }
    }

    if (multi_bench && multi_bench->bench_count >= 2) {
        for (size_t i = 0; i < multi_bench->dividers.size(); ++i) {
            const auto& dv = multi_bench->dividers[i];
            features.push_back({
                {"type", "Feature"},
                {"geometry", {{"type", "LineString"}, {"coordinates", {{dv.start.x, dv.start.y}, {dv.end.x, dv.end.y}}}}},
                {"properties", {
                    {"layer", "multi_bench_divider"},
                    {"step_height", dv.step_height},
                    {"wall_cost", dv.wall_cost}
                }}
            });
        }
    }

    if (corridor && corridor->stations.size() >= 2) {
        json line_coords = json::array();
        for (const auto& st : corridor->stations) {
            line_coords.push_back({st.center.x, st.center.y, st.design_z});
        }
        features.push_back({
            {"type", "Feature"},
            {"geometry", {{"type", "LineString"}, {"coordinates", line_coords}}},
            {"properties", {
                {"layer", "corridor_alignment"},
                {"total_length", corridor->total_length},
                {"grade_pct", corridor->grade_pct},
                {"total_cut", corridor->total_cut},
                {"total_fill", corridor->total_fill}
            }}
        });
    }

    if (pit && pit->bottom_ring.size() >= 3) {
        features.push_back({
            {"type", "Feature"},
            {"geometry", {{"type", "Polygon"}, {"coordinates", ring_to_json(pit->bottom_ring)}}},
            {"properties", {
                {"layer", "pit_bottom"},
                {"stage_count", pit->stage_count},
                {"excavation_volume", pit->excavation_volume}
            }}
        });
        if (pit->top_ring.size() >= 3) {
            features.push_back({
                {"type", "Feature"},
                {"geometry", {{"type", "Polygon"}, {"coordinates", ring_to_json(pit->top_ring)}}},
                {"properties", {{"layer", "pit_top"}, {"top_area", pit->top_area}}}
            });
        }
    }

    fc["features"] = std::move(features);
    write_utf8_text(utf8_path, fc.dump(2), false);
}

void save_rgba_png(const std::uint8_t* rgba, int width, int height, const std::string& utf8_path) {
    size_t png_len = 0;
    void* png_buf = tdefl_write_image_to_png_file_in_memory_ex(
        rgba, width, height, 4, &png_len, MZ_DEFAULT_LEVEL, MZ_FALSE);
    if (!png_buf || png_len == 0) {
        throw std::runtime_error("PNG 图像编码失败");
    }
    try {
        write_file_bytes(utf8_path, png_buf, png_len);
    } catch (...) {
        mz_free(png_buf);
        throw;
    }
    mz_free(png_buf);
}

void export_landxml_12(const ProjectData& project, const CalculationResult& result, const std::string& utf8_path) {
    struct Vtx { double x, y, z; };
    std::vector<Vtx> verts;
    std::vector<std::array<int, 3>> faces;
    std::map<std::pair<long long, long long>, int> vmap;

    auto get_idx = [&](const SurveyPoint& p) -> int {
        long long kx = static_cast<long long>(std::llround(p.x * 1000.0));
        long long ky = static_cast<long long>(std::llround(p.y * 1000.0));
        std::pair<long long, long long> key{kx, ky};
        auto it = vmap.find(key);
        if (it != vmap.end()) return it->second;
        int id = static_cast<int>(verts.size()) + 1;
        verts.push_back(Vtx{p.x, p.y, p.z});
        vmap[key] = id;
        return id;
    };

    for (const auto& t : result.triangles) {
        if (t.is_boundary || t.area <= 1e-12) continue;
        int i0 = get_idx(t.p0);
        int i1 = get_idx(t.p1);
        int i2 = get_idx(t.p2);
        faces.push_back({i0, i1, i2});
    }

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(4);
    oss << "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        << "<LandXML xmlns=\"http://www.landxml.org/schema/LandXML-1.2\" version=\"1.2\">\n"
        << "  <Project name=\"" << (project.project_name.empty() ? "TIN_Earthwork" : project.project_name) << "\"/>\n"
        << "  <Units>\n"
        << "    <Metric areaUnit=\"squareMeter\" linearUnit=\"meter\" volumeUnit=\"cubicMeter\" temperatureUnit=\"celsius\" pressureUnit=\"milliBars\"/>\n"
        << "  </Units>\n"
        << "  <Surfaces>\n"
        << "    <Surface name=\"NaturalGround\">\n"
        << "      <Definition surfType=\"TIN\">\n"
        << "        <Pnts>\n";
    for (size_t i = 0; i < verts.size(); ++i) {
        const auto& v = verts[i];
        oss << "          <P id=\"" << (i + 1) << "\">" << v.y << " " << v.x << " " << v.z << "</P>\n";
    }
    oss << "        </Pnts>\n"
        << "        <Faces>\n";
    for (const auto& f : faces) {
        oss << "          <F>" << f[0] << " " << f[1] << " " << f[2] << "</F>\n";
    }
    oss << "        </Faces>\n"
        << "      </Definition>\n"
        << "    </Surface>\n"
        << "  </Surfaces>\n"
        << "</LandXML>\n";

    write_utf8_text(utf8_path, oss.str(), false);
}

void export_obj_mesh(const CalculationResult& result, const std::string& utf8_path, double z_scale) {
    struct Vtx { double x, y, z; };
    std::vector<Vtx> verts;
    std::vector<std::array<int, 3>> faces;
    std::map<std::pair<long long, long long>, int> vmap;

    auto get_idx = [&](const SurveyPoint& p) -> int {
        long long kx = static_cast<long long>(std::llround(p.x * 1000.0));
        long long ky = static_cast<long long>(std::llround(p.y * 1000.0));
        std::pair<long long, long long> key{kx, ky};
        auto it = vmap.find(key);
        if (it != vmap.end()) return it->second;
        int id = static_cast<int>(verts.size()) + 1;
        verts.push_back(Vtx{p.x, p.y, p.z * z_scale});
        vmap[key] = id;
        return id;
    };

    for (const auto& t : result.triangles) {
        if (t.is_boundary || t.area <= 1e-12) continue;
        faces.push_back({get_idx(t.p0), get_idx(t.p1), get_idx(t.p2)});
    }

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(4);
    oss << "# TIN-CASS-ENG v6.2 Wavefront OBJ Terrain Mesh\n"
        << "o TerrainSurface\n";
    for (const auto& v : verts) {
        oss << "v " << v.x << " " << v.y << " " << v.z << "\n";
    }
    for (const auto& f : faces) {
        oss << "f " << f[0] << " " << f[1] << " " << f[2] << "\n";
    }
    write_utf8_text(utf8_path, oss.str(), false);
}

void export_stl_binary(const CalculationResult& result, const std::string& utf8_path,
                       double z_scale, double base_thickness_m) {
    std::vector<const Triangle*> tris;
    double zmin = 1e30;
    for (const auto& t : result.triangles) {
        if (t.is_boundary || t.area <= 1e-12) continue;
        tris.push_back(&t);
        zmin = std::min({zmin, t.p0.z * z_scale, t.p1.z * z_scale, t.p2.z * z_scale});
    }
    if (tris.empty()) zmin = 0.0;
    double z_base = zmin - std::max(0.1, base_thickness_m);
    bool add_base = (base_thickness_m > 1e-6);
    std::uint32_t facet_count = static_cast<std::uint32_t>(tris.size() * (add_base ? 2 : 1));

    std::vector<std::uint8_t> buf(84 + static_cast<size_t>(facet_count) * 50, 0);
    const std::string hdr = "TIN-CASS-ENG v6.2 Binary STL Solid Terrain";
    std::memcpy(buf.data(), hdr.data(), std::min<size_t>(hdr.size(), 79));
    std::memcpy(buf.data() + 80, &facet_count, sizeof(facet_count));

    auto write_facet = [&](size_t idx, float ax, float ay, float az,
                           float bx, float by, float bz,
                           float cx, float cy, float cz) {
        float ux = bx - ax, uy = by - ay, uz = bz - az;
        float vx = cx - ax, vy = cy - ay, vz = cz - az;
        float nx = uy * vz - uz * vy;
        float ny = uz * vx - ux * vz;
        float nz = ux * vy - uy * vx;
        float nlen = std::sqrt(nx * nx + ny * ny + nz * nz);
        if (nlen > 1e-9f) {
            nx /= nlen; ny /= nlen; nz /= nlen;
        }
        float vals[12] = {nx, ny, nz, ax, ay, az, bx, by, bz, cx, cy, cz};
        std::memcpy(buf.data() + 84 + idx * 50, vals, sizeof(vals));
    };

    size_t fidx = 0;
    for (const Triangle* t : tris) {
        write_facet(fidx++,
                    static_cast<float>(t->p0.x), static_cast<float>(t->p0.y), static_cast<float>(t->p0.z * z_scale),
                    static_cast<float>(t->p1.x), static_cast<float>(t->p1.y), static_cast<float>(t->p1.z * z_scale),
                    static_cast<float>(t->p2.x), static_cast<float>(t->p2.y), static_cast<float>(t->p2.z * z_scale));
        if (add_base) {
            float zb = static_cast<float>(z_base);
            write_facet(fidx++,
                        static_cast<float>(t->p0.x), static_cast<float>(t->p0.y), zb,
                        static_cast<float>(t->p2.x), static_cast<float>(t->p2.y), zb,
                        static_cast<float>(t->p1.x), static_cast<float>(t->p1.y), zb);
        }
    }

    write_file_bytes(utf8_path, buf.data(), buf.size());
}

LandXmlSurfaceImport import_landxml_12(const std::string& utf8_path) {
    std::string text = decode_text_auto(read_file_bytes(utf8_path));
    LandXmlSurfaceImport out;

    auto extract_attr = [](const std::string& tag, const std::string& attr) -> std::string {
        std::string needle = attr + "=\"";
        size_t pos = tag.find(needle);
        if (pos == std::string::npos) return {};
        pos += needle.size();
        size_t end = tag.find('"', pos);
        if (end == std::string::npos) return {};
        return tag.substr(pos, end - pos);
    };

    size_t surf_pos = text.find("<Surface");
    if (surf_pos != std::string::npos) {
        size_t surf_end = text.find('>', surf_pos);
        if (surf_end != std::string::npos) {
            out.surface_name = extract_attr(text.substr(surf_pos, surf_end - surf_pos + 1), "name");
        }
    }

    std::map<std::string, int> id_to_idx;
    size_t pos = 0;
    while (pos < text.size()) {
        size_t p_start = text.find("<P", pos);
        if (p_start == std::string::npos) break;
        if (p_start + 2 < text.size() && !std::isspace(static_cast<unsigned char>(text[p_start + 2])) && text[p_start + 2] != '>') {
            pos = p_start + 2;
            continue;
        }
        size_t tag_end = text.find('>', p_start);
        size_t close_pos = text.find("</P>", p_start);
        if (tag_end == std::string::npos || close_pos == std::string::npos || close_pos < tag_end) {
            pos = p_start + 2;
            continue;
        }
        std::string pid = extract_attr(text.substr(p_start, tag_end - p_start + 1), "id");
        if (pid.empty()) pid = std::to_string(out.points.size() + 1);
        std::string inner = text.substr(tag_end + 1, close_pos - tag_end - 1);
        std::istringstream iss(inner);
        double n_val = 0.0, e_val = 0.0, z_val = 0.0;
        if (iss >> n_val >> e_val >> z_val) {
            int idx = static_cast<int>(out.points.size());
            out.points.push_back(SurveyPoint{pid, e_val, n_val, z_val, z_val, 0.0, false});
            id_to_idx[pid] = idx;
        }
        pos = close_pos + 4;
    }

    pos = 0;
    while (pos < text.size()) {
        size_t f_start = text.find("<F", pos);
        if (f_start == std::string::npos) break;
        if (f_start + 2 < text.size() && !std::isspace(static_cast<unsigned char>(text[f_start + 2])) && text[f_start + 2] != '>') {
            pos = f_start + 2;
            continue;
        }
        size_t tag_end = text.find('>', f_start);
        size_t close_pos = text.find("</F>", f_start);
        if (tag_end == std::string::npos || close_pos == std::string::npos || close_pos < tag_end) {
            pos = f_start + 2;
            continue;
        }
        std::string inner = text.substr(tag_end + 1, close_pos - tag_end - 1);
        std::istringstream iss(inner);
        std::string s0, s1, s2;
        if (iss >> s0 >> s1 >> s2) {
            auto i0 = id_to_idx.find(s0);
            auto i1 = id_to_idx.find(s1);
            auto i2 = id_to_idx.find(s2);
            if (i0 != id_to_idx.end() && i1 != id_to_idx.end() && i2 != id_to_idx.end()) {
                out.faces.push_back({i0->second, i1->second, i2->second});
            }
        }
        pos = close_pos + 4;
    }

    if (out.points.size() < 3) {
        throw std::runtime_error("LandXML 1.2 文件中未解析到足够的三维地形点 (<P>)");
    }
    return out;
}

void export_dem_asc(const CalculationResult& result, const std::string& utf8_path,
                    double cell_size, bool delta_mode) {
    double xmin = 1e30, ymin = 1e30, xmax = -1e30, ymax = -1e30;
    size_t valid_cnt = 0;
    for (const auto& t : result.triangles) {
        if (t.is_boundary || t.area <= 1e-12) continue;
        ++valid_cnt;
        xmin = std::min({xmin, t.p0.x, t.p1.x, t.p2.x});
        xmax = std::max({xmax, t.p0.x, t.p1.x, t.p2.x});
        ymin = std::min({ymin, t.p0.y, t.p1.y, t.p2.y});
        ymax = std::max({ymax, t.p0.y, t.p1.y, t.p2.y});
    }
    if (valid_cnt == 0 || xmax <= xmin || ymax <= ymin) {
        throw std::runtime_error("无有效构网三角面，无法导出 Esri ASCII DEM");
    }

    double span = std::max(xmax - xmin, ymax - ymin);
    double cs = (cell_size > 1e-6) ? cell_size : std::max(span / 80.0, 0.5);
    int ncols = std::clamp(static_cast<int>(std::ceil((xmax - xmin) / cs)), 1, 2048);
    int nrows = std::clamp(static_cast<int>(std::ceil((ymax - ymin) / cs)), 1, 2048);

    TriangleSpatialIndex idx;
    idx.build(result);

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(4)
        << "ncols         " << ncols << "\n"
        << "nrows         " << nrows << "\n"
        << "xllcorner     " << xmin << "\n"
        << "yllcorner     " << ymin << "\n"
        << "cellsize      " << cs << "\n"
        << "NODATA_value  -9999\n";

    oss << std::setprecision(4);
    for (int r = 0; r < nrows; ++r) {
        double y = ymin + (static_cast<double>(nrows - r) - 0.5) * cs;
        for (int c = 0; c < ncols; ++c) {
            double x = xmin + (static_cast<double>(c) + 0.5) * cs;
            auto hit = idx.locate(x, y);
            if (c > 0) oss << ' ';
            if (hit.has_value()) {
                double val = delta_mode ? (hit->nat_z - hit->des_z) : hit->nat_z;
                oss << val;
            } else {
                oss << "-9999";
            }
        }
        oss << '\n';
    }
    write_utf8_text(utf8_path, oss.str(), false);
}

ImportPointsResult import_dem_asc(const std::string& utf8_path, int stride) {
    std::string text = decode_text_auto(read_file_bytes(utf8_path));
    std::istringstream iss(text);

    int ncols = 0, nrows = 0;
    double xll = 0.0, yll = 0.0, cs = 0.0, nodata = -9999.0;
    bool x_center = false, y_center = false;
    bool got_cols = false, got_rows = false, got_cs = false;

    auto lower_copy = [](std::string s) {
        for (char& ch : s) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
        return s;
    };

    std::string tok;
    while (iss >> tok) {
        std::string lo = lower_copy(tok);
        if (lo == "ncols") {
            iss >> ncols;
            got_cols = true;
        } else if (lo == "nrows") {
            iss >> nrows;
            got_rows = true;
        } else if (lo == "xllcorner") {
            iss >> xll;
            x_center = false;
        } else if (lo == "xllcenter") {
            iss >> xll;
            x_center = true;
        } else if (lo == "yllcorner") {
            iss >> yll;
            y_center = false;
        } else if (lo == "yllcenter") {
            iss >> yll;
            y_center = true;
        } else if (lo == "cellsize") {
            iss >> cs;
            got_cs = true;
        } else if (lo == "nodata_value") {
            iss >> nodata;
        } else {
            // 回退该首个数据值，进入栅格读取
            iss.clear();
            iss.seekg(-static_cast<std::streamoff>(tok.size()), std::ios_base::cur);
            break;
        }
        if (got_cols && got_rows && got_cs) {
            // 继续查看下一词是否为 nodata_value
            std::streampos saved = iss.tellg();
            std::string peek_tok;
            if (iss >> peek_tok && lower_copy(peek_tok) == "nodata_value") {
                iss >> nodata;
            } else {
                iss.clear();
                if (saved != std::streampos(-1)) iss.seekg(saved);
            }
            break;
        }
    }

    if (!got_cols || !got_rows || !got_cs || ncols <= 0 || nrows <= 0 || cs <= 0.0) {
        throw std::runtime_error("Esri ASCII DEM 头部格式无效（缺少 ncols/nrows/cellsize）");
    }

    int step = std::max(1, stride);
    ImportPointsResult res;
    res.detected_format = "Esri ASCII DEM (.asc)";
    res.points.reserve(static_cast<size_t>((nrows / step + 1) * (ncols / step + 1)));

    for (int r = 0; r < nrows; ++r) {
        double y = y_center
            ? (yll + static_cast<double>(nrows - 1 - r) * cs)
            : (yll + (static_cast<double>(nrows - r) - 0.5) * cs);
        for (int c = 0; c < ncols; ++c) {
            double val = nodata;
            if (!(iss >> val)) break;
            if ((r % step) != 0 || (c % step) != 0) continue;
            if (!std::isfinite(val) || std::abs(val - nodata) <= 1e-6) continue;
            double x = x_center
                ? (xll + static_cast<double>(c) * cs)
                : (xll + (static_cast<double>(c) + 0.5) * cs);
            std::string pid = "DEM_" + std::to_string(r) + "_" + std::to_string(c);
            res.points.push_back(SurveyPoint{pid, x, y, val, val, 0.0, false});
        }
    }

    if (res.points.size() < 3) {
        throw std::runtime_error("DEM 栅格有效高程像元不足 3 个");
    }
    res.issues = validate_points(res.points);
    return res;
}

void export_glb_mesh(const CalculationResult& result, const std::string& utf8_path,
                     double z_scale, bool color_by_cut_fill) {
    std::vector<const Triangle*> tris;
    double xmin = 1e30, ymin = 1e30, zmin = 1e30;
    double xmax = -1e30, ymax = -1e30, zmax = -1e30;

    for (const auto& t : result.triangles) {
        if (t.is_boundary || t.area <= 1e-12) continue;
        tris.push_back(&t);
        xmin = std::min({xmin, t.p0.x, t.p1.x, t.p2.x});
        xmax = std::max({xmax, t.p0.x, t.p1.x, t.p2.x});
        ymin = std::min({ymin, t.p0.y, t.p1.y, t.p2.y});
        ymax = std::max({ymax, t.p0.y, t.p1.y, t.p2.y});
        zmin = std::min({zmin, t.p0.z, t.p1.z, t.p2.z});
        zmax = std::max({zmax, t.p0.z, t.p1.z, t.p2.z});
    }
    if (tris.empty()) {
        throw std::runtime_error("无有效构网三角面，无法导出 Binary glTF 2.0 (.glb)");
    }

    const double cx = 0.5 * (xmin + xmax);
    const double cy = 0.5 * (ymin + ymax);
    const double z_span = std::max(zmax - zmin, 1e-6);
    const size_t nv = tris.size() * 3;

    std::vector<float> pos_data;
    std::vector<float> norm_data;
    std::vector<float> col_data;
    pos_data.reserve(nv * 3);
    norm_data.reserve(nv * 3);
    col_data.reserve(nv * 3);

    float pmin[3] = {1e30f, 1e30f, 1e30f};
    float pmax[3] = {-1e30f, -1e30f, -1e30f};

    auto push_v = [&](const SurveyPoint& p, float nx, float ny, float nz, float r, float g, float b) {
        float px = static_cast<float>(p.x - cx);
        float py = static_cast<float>((p.z - zmin) * z_scale);
        float pz = static_cast<float>(-(p.y - cy));
        pmin[0] = std::min(pmin[0], px); pmin[1] = std::min(pmin[1], py); pmin[2] = std::min(pmin[2], pz);
        pmax[0] = std::max(pmax[0], px); pmax[1] = std::max(pmax[1], py); pmax[2] = std::max(pmax[2], pz);
        pos_data.push_back(px); pos_data.push_back(py); pos_data.push_back(pz);
        norm_data.push_back(nx); norm_data.push_back(ny); norm_data.push_back(nz);
        col_data.push_back(r); col_data.push_back(g); col_data.push_back(b);
    };

    for (const Triangle* t : tris) {
        double ax = t->p0.x - cx, ay = (t->p0.z - zmin) * z_scale, az = -(t->p0.y - cy);
        double bx = t->p1.x - cx, by = (t->p1.z - zmin) * z_scale, bz = -(t->p1.y - cy);
        double dx = t->p2.x - cx, dy = (t->p2.z - zmin) * z_scale, dz = -(t->p2.y - cy);
        double ux = bx - ax, uy = by - ay, uz = bz - az;
        double vx = dx - ax, vy = dy - ay, vz = dz - az;
        double nx = uy * vz - uz * vy;
        double ny = uz * vx - ux * vz;
        double nz = ux * vy - uy * vx;
        double nlen = std::sqrt(nx * nx + ny * ny + nz * nz);
        if (nlen > 1e-12) {
            nx /= nlen; ny /= nlen; nz /= nlen;
        } else {
            nx = 0.0; ny = 1.0; nz = 0.0;
        }
        float fnx = static_cast<float>(nx), fny = static_cast<float>(ny), fnz = static_cast<float>(nz);

        float cr = 0.58f, cg = 0.62f, cb = 0.66f;
        if (color_by_cut_fill) {
            double mean_dz = (t->p0.delta_z + t->p1.delta_z + t->p2.delta_z) / 3.0;
            if (mean_dz > 0.02) {
                cr = 0.86f; cg = 0.34f; cb = 0.26f;
            } else if (mean_dz < -0.02) {
                cr = 0.18f; cg = 0.68f; cb = 0.78f;
            } else {
                cr = 0.48f; cg = 0.74f; cb = 0.48f;
            }
        } else {
            double z_mean = (t->p0.z + t->p1.z + t->p2.z) / 3.0;
            float u = static_cast<float>(std::clamp((z_mean - zmin) / z_span, 0.0, 1.0));
            cr = 0.18f + 0.68f * u;
            cg = 0.52f + 0.30f * (1.0f - std::abs(2.0f * u - 1.0f));
            cb = 0.78f - 0.54f * u;
        }

        push_v(t->p0, fnx, fny, fnz, cr, cg, cb);
        push_v(t->p1, fnx, fny, fnz, cr, cg, cb);
        push_v(t->p2, fnx, fny, fnz, cr, cg, cb);
    }

    const std::uint32_t part_bytes = static_cast<std::uint32_t>(nv * 3 * sizeof(float));
    const std::uint32_t bin_len = part_bytes * 3;

    json gltf = {
        {"asset", {{"version", "2.0"}, {"generator", "TIN-CASS-BIM v7.2"}}},
        {"scene", 0},
        {"scenes", json::array({{{"nodes", json::array({0})}}})},
        {"nodes", json::array({{{"mesh", 0}, {"name", "TerrainSurface"}}})},
        {"meshes", json::array({
            {
                {"name", "TerrainSurface"},
                {"primitives", json::array({
                    {
                        {"attributes", {
                            {"POSITION", 0},
                            {"NORMAL", 1},
                            {"COLOR_0", 2}
                        }},
                        {"mode", 4}
                    }
                })}
            }
        })},
        {"buffers", json::array({{{"byteLength", bin_len}}})},
        {"bufferViews", json::array({
            {{"buffer", 0}, {"byteOffset", 0}, {"byteLength", part_bytes}, {"target", 34962}},
            {{"buffer", 0}, {"byteOffset", part_bytes}, {"byteLength", part_bytes}, {"target", 34962}},
            {{"buffer", 0}, {"byteOffset", part_bytes * 2}, {"byteLength", part_bytes}, {"target", 34962}}
        })},
        {"accessors", json::array({
            {
                {"bufferView", 0}, {"componentType", 5126}, {"count", nv}, {"type", "VEC3"},
                {"min", {pmin[0], pmin[1], pmin[2]}}, {"max", {pmax[0], pmax[1], pmax[2]}}
            },
            {{"bufferView", 1}, {"componentType", 5126}, {"count", nv}, {"type", "VEC3"}},
            {{"bufferView", 2}, {"componentType", 5126}, {"count", nv}, {"type", "VEC3"}}
        })}
    };

    std::string json_str = gltf.dump();
    while ((json_str.size() % 4) != 0) json_str.push_back(' ');

    const std::uint32_t json_len = static_cast<std::uint32_t>(json_str.size());
    const std::uint32_t total_len = 12U + 8U + json_len + 8U + bin_len;

    std::vector<std::uint8_t> out(total_len, 0);
    auto write_u32 = [&](size_t off, std::uint32_t v) {
        std::memcpy(out.data() + off, &v, 4);
    };

    write_u32(0, 0x46546C67U);  // "glTF"
    write_u32(4, 2U);           // version 2
    write_u32(8, total_len);
    write_u32(12, json_len);
    write_u32(16, 0x4E4F534AU); // "JSON"
    std::memcpy(out.data() + 20, json_str.data(), json_len);

    const size_t bin_hdr_off = 20 + json_len;
    write_u32(bin_hdr_off, bin_len);
    write_u32(bin_hdr_off + 4, 0x004E4942U); // "BIN\0"

    std::uint8_t* bin_ptr = out.data() + bin_hdr_off + 8;
    std::memcpy(bin_ptr, pos_data.data(), part_bytes);
    std::memcpy(bin_ptr + part_bytes, norm_data.data(), part_bytes);
    std::memcpy(bin_ptr + part_bytes * 2, col_data.data(), part_bytes);

    write_file_bytes(utf8_path, out.data(), out.size());
}

void export_stakeout_csv(const StakeoutTableResult& stakeout, const std::string& utf8_path) {
    std::ostringstream os;
    os << std::fixed << std::setprecision(4);
    os << "桩号,类别,东坐标X(m),北坐标Y(m),原地坪Z(m),设计标高H(m),挖填高差(m),现场放样指令\n";
    for (const auto& sp : stakeout.points) {
        os << sp.id << "," << sp.category << "," << sp.x << "," << sp.y << ","
           << sp.natural_z << "," << sp.design_z << "," << sp.delta_z << "," << sp.instruction << "\n";
    }
    write_utf8_text(utf8_path, os.str(), true);
}

void export_trench_csv(const PipeTrenchResult& trench, const std::string& utf8_path) {
    std::ostringstream os;
    os << std::fixed << std::setprecision(4);
    os << "桩号(m),东坐标X(m),北坐标Y(m),原地面Z(m),管内底Z(m),沟槽底Z(m),开挖深度(m),管顶覆土(m),槽底宽(m),槽顶宽(m),断面开挖(m2),断面回填(m2),支护\n";
    for (const auto& st : trench.stations) {
        os << st.chainage << "," << st.x << "," << st.y << ","
           << st.natural_z << "," << st.invert_z << "," << st.trench_bottom_z << ","
           << st.depth_m << "," << st.cover_m << "," << st.bottom_width_m << ","
           << st.top_width_m << "," << st.excavation_area_m2 << ","
           << st.backfill_area_m2 << "," << (st.shored ? "是" : "否") << "\n";
    }
    write_utf8_text(utf8_path, os.str(), true);
}

void export_phasing_csv(const PhasingPlanResult& phasing, const std::string& utf8_path) {
    std::ostringstream os;
    os << std::fixed << std::setprecision(3);
    os << "期数,分区名称,面积(m2),挖方(m3),填方(m3),场内回用(m3),净余缺(m3),工期(天),阶段费用(元),累计方量进度(%),累计费用(元)\n";
    for (const auto& ph : phasing.phases) {
        os << ph.phase_index << "," << ph.name << "," << ph.area_m2 << ","
           << ph.cut_m3 << "," << ph.fill_m3 << "," << ph.internal_reuse_m3 << ","
           << ph.net_m3 << "," << ph.duration_days << "," << ph.phase_cost << ","
           << ph.cum_volume_pct << "," << ph.cum_cost << "\n";
    }
    write_utf8_text(utf8_path, os.str(), true);
}

namespace {

std::string svg_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        if (c == '&') out += "&amp;";
        else if (c == '<') out += "&lt;";
        else if (c == '>') out += "&gt;";
        else if (c == '"') out += "&quot;";
        else out.push_back(c);
    }
    return out;
}

double nice_scale_length(double target_meters) {
    if (target_meters <= 0.0) return 1.0;
    double p = std::pow(10.0, std::floor(std::log10(target_meters)));
    double r = target_meters / p;
    if (r >= 5.0) return 5.0 * p;
    if (r >= 2.0) return 2.0 * p;
    return p;
}

std::string svg_fmt2(double v) {
    std::ostringstream s;
    s << std::fixed << std::setprecision(2) << v;
    return s.str();
}

std::string lerp_hex_rgb(int r0, int g0, int b0, int r1, int g1, int b1, double t) {
    t = std::clamp(t, 0.0, 1.0);
    int r = static_cast<int>(std::llround(r0 + (r1 - r0) * t));
    int g = static_cast<int>(std::llround(g0 + (g1 - g0) * t));
    int b = static_cast<int>(std::llround(b0 + (b1 - b0) * t));
    char buf[16];
    std::snprintf(buf, sizeof(buf), "#%02X%02X%02X",
                  std::clamp(r, 0, 255), std::clamp(g, 0, 255), std::clamp(b, 0, 255));
    return std::string(buf);
}

} // namespace

void export_publication_svg(
    const ProjectData& project,
    const CalculationResult& result,
    const std::string& utf8_path,
    const HaulPlanResult* haul,
    const MultiBenchResult* multi_bench,
    const FloodSimResult* flood) {

    double xmin = 1e30, ymin = 1e30, xmax = -1e30, ymax = -1e30;
    double max_abs_dz = 0.25;
    auto grow = [&](const XY& p) {
        xmin = std::min(xmin, p.x);
        ymin = std::min(ymin, p.y);
        xmax = std::max(xmax, p.x);
        ymax = std::max(ymax, p.y);
    };
    for (const auto& t : result.triangles) {
        if (t.is_boundary) continue;
        grow({t.p0.x, t.p0.y});
        grow({t.p1.x, t.p1.y});
        grow({t.p2.x, t.p2.y});
        max_abs_dz = std::max({max_abs_dz, std::abs(t.p0.delta_z),
                               std::abs(t.p1.delta_z), std::abs(t.p2.delta_z)});
    }
    for (const auto& p : result.boundary_points) grow(p);
    if (xmin > xmax) {
        for (const auto& p : project.points) grow({p.x, p.y});
    }
    if (xmin > xmax) {
        xmin = 0.0; xmax = 100.0; ymin = 0.0; ymax = 100.0;
    }

    double dx = std::max(xmax - xmin, 1.0);
    double dy = std::max(ymax - ymin, 1.0);
    xmin -= dx * 0.05; xmax += dx * 0.05;
    ymin -= dy * 0.05; ymax += dy * 0.05;
    dx = xmax - xmin;
    dy = ymax - ymin;

    const double map_x = 84.0, map_y = 66.0, map_w = 852.0, map_h = 708.0;
    const double scale = std::min(map_w / dx, map_h / dy);
    const double ox = map_x + 0.5 * (map_w - dx * scale);
    const double oy = map_y + 0.5 * (map_h - dy * scale);
    auto sx = [&](double x) -> double { return ox + (x - xmin) * scale; };
    auto sy = [&](double y) -> double { return oy + (ymax - y) * scale; };

    std::ostringstream os;
    os << std::fixed << std::setprecision(2);
    os << "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
       << "<svg xmlns=\"http://www.w3.org/2000/svg\" version=\"1.1\" "
       << "viewBox=\"0 0 1200 880\" width=\"1200\" height=\"880\">\n";

    os << "<defs>\n"
       << "  <clipPath id=\"mapClip\"><rect x=\"" << map_x << "\" y=\"" << map_y
       << "\" width=\"" << map_w << "\" height=\"" << map_h << "\"/></clipPath>\n"
       << "  <linearGradient id=\"cutFillGrad\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\">\n"
       << "    <stop offset=\"0%\" stop-color=\"#B91C1C\"/>\n"
       << "    <stop offset=\"35%\" stop-color=\"#F87171\"/>\n"
       << "    <stop offset=\"50%\" stop-color=\"#F8FAFC\"/>\n"
       << "    <stop offset=\"65%\" stop-color=\"#60A5FA\"/>\n"
       << "    <stop offset=\"100%\" stop-color=\"#1D4ED8\"/>\n"
       << "  </linearGradient>\n"
       << "  <marker id=\"haulArrow\" markerWidth=\"8\" markerHeight=\"8\" refX=\"6.5\" refY=\"3\" orient=\"auto\">\n"
       << "    <path d=\"M0,0 L7,3 L0,6 Z\" fill=\"#B45309\"/>\n"
       << "  </marker>\n"
       << "</defs>\n";

    os << "<style>\n"
       << "  text { font-family: 'PingFang SC','Microsoft YaHei','Noto Sans CJK SC','Helvetica Neue',Arial,sans-serif; }\n"
       << "  .title { font-size: 19px; font-weight: 700; fill: #0F172A; }\n"
       << "  .sub { font-size: 11.5px; fill: #475569; }\n"
       << "  .tick { font-size: 10px; fill: #475569; }\n"
       << "  .legend { font-size: 11px; fill: #1E293B; }\n"
       << "  .kpi-lbl { font-size: 10.5px; fill: #64748B; }\n"
       << "  .kpi-val { font-size: 14px; font-weight: 700; fill: #0F172A; }\n"
       << "</style>\n";

    os << "<rect x=\"0\" y=\"0\" width=\"1200\" height=\"880\" fill=\"#FFFFFF\"/>\n";

    std::string proj_name = project.project_name.empty() ? "TIN 土方算量示范工程" : project.project_name;
    os << "<text x=\"84\" y=\"32\" class=\"title\">" << svg_escape(proj_name)
       << " — TIN 土方挖填平衡与工程总图</text>\n";
    os << "<text x=\"84\" y=\"52\" class=\"sub\">" << TIN_CASS_EDITION_STR
       << " | 测点 " << project.points.size()
       << " | 有效三角面 " << result.triangle_count
       << " | 设计说明: " << svg_escape(result.design_description) << "</text>\n";

    // 底图框与 5x5 坐标网格
    os << "<rect x=\"" << map_x << "\" y=\"" << map_y << "\" width=\"" << map_w
       << "\" height=\"" << map_h << "\" fill=\"#F8FAFC\" stroke=\"#0F172A\" stroke-width=\"1.4\"/>\n";
    for (int i = 1; i < 5; ++i) {
        double wx = xmin + dx * (static_cast<double>(i) / 5.0);
        double wy = ymin + dy * (static_cast<double>(i) / 5.0);
        double gx = sx(wx), gy = sy(wy);
        if (gx > map_x + 12.0 && gx < map_x + map_w - 12.0) {
            os << "<line x1=\"" << gx << "\" y1=\"" << map_y << "\" x2=\"" << gx << "\" y2=\"" << (map_y + map_h)
               << "\" stroke=\"#CBD5E1\" stroke-width=\"0.7\" stroke-dasharray=\"3,3\"/>\n";
            os << "<text x=\"" << gx << "\" y=\"" << (map_y + map_h + 15.0)
               << "\" text-anchor=\"middle\" class=\"tick\">E " << std::setprecision(1) << wx << "</text>\n";
        }
        if (gy > map_y + 12.0 && gy < map_y + map_h - 12.0) {
            os << "<line x1=\"" << map_x << "\" y1=\"" << gy << "\" x2=\"" << (map_x + map_w) << "\" y2=\"" << gy
               << "\" stroke=\"#CBD5E1\" stroke-width=\"0.7\" stroke-dasharray=\"3,3\"/>\n";
            os << "<text x=\"" << (map_x - 6.0) << "\" y=\"" << (gy + 3.5)
               << "\" text-anchor=\"end\" class=\"tick\">N " << std::setprecision(1) << wy << "</text>\n";
        }
    }
    os << std::setprecision(2);

    os << "<g id=\"mapLayers\" clip-path=\"url(#mapClip)\">\n";

    // 1. TIN 挖填分色面片
    const size_t ntris = result.triangles.size();
    const size_t tri_stride = (ntris > 18000) ? (ntris / 14000) : 1;
    for (size_t ti = 0; ti < ntris; ti += tri_stride) {
        const auto& t = result.triangles[ti];
        if (t.is_boundary || t.area <= 1e-10) continue;
        auto emit_poly = [&](const std::vector<XY>& poly, const std::string& fill, const std::string& stroke, double sw) {
            if (poly.size() < 3) return;
            os << "<polygon points=\"";
            for (size_t k = 0; k < poly.size(); ++k) {
                if (k > 0) os << " ";
                os << sx(poly[k].x) << "," << sy(poly[k].y);
            }
            os << "\" fill=\"" << fill << "\" stroke=\"" << stroke << "\" stroke-width=\"" << sw << "\"/>\n";
        };
        if (!t.cut_polygon.empty() || !t.fill_polygon.empty()) {
            if (!t.cut_polygon.empty()) {
                double ratio = std::min(1.0, std::abs(t.cut_volume / std::max(t.cut_area, 1e-6)) / max_abs_dz);
                std::string col = lerp_hex_rgb(254, 215, 215, 185, 28, 28, std::sqrt(ratio));
                emit_poly(t.cut_polygon, col, "#CBD5E1", 0.30);
            }
            if (!t.fill_polygon.empty()) {
                double ratio = std::min(1.0, std::abs(t.fill_volume / std::max(t.fill_area, 1e-6)) / max_abs_dz);
                std::string col = lerp_hex_rgb(219, 234, 254, 29, 78, 216, std::sqrt(ratio));
                emit_poly(t.fill_polygon, col, "#CBD5E1", 0.30);
            }
        } else {
            double dz = t.avg_delta_z;
            double ratio = std::min(1.0, std::abs(dz) / max_abs_dz);
            std::string col = (dz >= 0.0)
                ? lerp_hex_rgb(254, 226, 226, 185, 28, 28, std::sqrt(ratio))
                : lerp_hex_rgb(219, 234, 254, 29, 78, 216, std::sqrt(ratio));
            emit_poly({{t.p0.x, t.p0.y}, {t.p1.x, t.p1.y}, {t.p2.x, t.p2.y}}, col, "#CBD5E1", 0.32);
        }
    }

    // 2. 等高线（计曲线加粗、首曲线细灰）
    if (result.contours.has_value()) {
        for (const auto& s : result.contours->minor_segments) {
            os << "<line x1=\"" << sx(s.first.x) << "\" y1=\"" << sy(s.first.y)
               << "\" x2=\"" << sx(s.second.x) << "\" y2=\"" << sy(s.second.y)
               << "\" stroke=\"#64748B\" stroke-width=\"0.55\" stroke-opacity=\"0.65\"/>\n";
        }
        for (const auto& s : result.contours->major_segments) {
            os << "<line x1=\"" << sx(s.first.x) << "\" y1=\"" << sy(s.first.y)
               << "\" x2=\"" << sx(s.second.x) << "\" y2=\"" << sy(s.second.y)
               << "\" stroke=\"#334155\" stroke-width=\"1.0\" stroke-opacity=\"0.85\"/>\n";
        }
    }

    // 3. 零填挖分界线（加粗虚线）
    for (size_t ti = 0; ti < ntris; ti += tri_stride) {
        for (const auto& zs : result.triangles[ti].zero_segments) {
            os << "<line x1=\"" << sx(zs.first.x) << "\" y1=\"" << sy(zs.first.y)
               << "\" x2=\"" << sx(zs.second.x) << "\" y2=\"" << sy(zs.second.y)
               << "\" stroke=\"#111827\" stroke-width=\"1.5\" stroke-dasharray=\"5,3\"/>\n";
        }
    }

    // 4. 洪水岸线叠层（可选）
    if (flood != nullptr) {
        for (const auto& seg : flood->shoreline_segments) {
            os << "<line x1=\"" << sx(seg.first.x) << "\" y1=\"" << sy(seg.first.y)
               << "\" x2=\"" << sx(seg.second.x) << "\" y2=\"" << sy(seg.second.y)
               << "\" stroke=\"#0284C7\" stroke-width=\"1.8\"/>\n";
        }
    }

    // 5. 多级台阶分界线（可选）
    if (multi_bench != nullptr) {
        for (const auto& dv : multi_bench->dividers) {
            os << "<line x1=\"" << sx(dv.start.x) << "\" y1=\"" << sy(dv.start.y)
               << "\" x2=\"" << sx(dv.end.x) << "\" y2=\"" << sy(dv.end.y)
               << "\" stroke=\"#7C3AED\" stroke-width=\"2.0\" stroke-dasharray=\"7,4\"/>\n";
        }
    }

    // 6. 土方调配流向矢量箭头（可选）
    if (haul != nullptr) {
        for (const auto& fl : haul->flows) {
            if (fl.volume < 1e-3) continue;
            if (fl.path.size() >= 2) {
                os << "<polyline points=\"";
                for (size_t k = 0; k < fl.path.size(); ++k) {
                    if (k > 0) os << " ";
                    os << sx(fl.path[k].x) << "," << sy(fl.path[k].y);
                }
                os << "\" fill=\"none\" stroke=\"#B45309\" stroke-width=\"1.8\" marker-end=\"url(#haulArrow)\"/>\n";
            } else {
                os << "<line x1=\"" << sx(fl.from_xy.x) << "\" y1=\"" << sy(fl.from_xy.y)
                   << "\" x2=\"" << sx(fl.to_xy.x) << "\" y2=\"" << sy(fl.to_xy.y)
                   << "\" stroke=\"#B45309\" stroke-width=\"1.8\" marker-end=\"url(#haulArrow)\"/>\n";
            }
        }
    }

    // 7. 计算边界与挖空岛屿
    if (result.boundary_points.size() >= 3) {
        os << "<polygon points=\"";
        for (size_t k = 0; k < result.boundary_points.size(); ++k) {
            if (k > 0) os << " ";
            os << sx(result.boundary_points[k].x) << "," << sy(result.boundary_points[k].y);
        }
        os << "\" fill=\"none\" stroke=\"#0F172A\" stroke-width=\"1.9\"/>\n";
    }
    for (const auto& h : result.holes) {
        if (h.size() < 3) continue;
        os << "<polygon points=\"";
        for (size_t k = 0; k < h.size(); ++k) {
            if (k > 0) os << " ";
            os << sx(h[k].x) << "," << sy(h[k].y);
        }
        os << "\" fill=\"#FFFFFF\" fill-opacity=\"0.85\" stroke=\"#475569\" stroke-width=\"1.4\" stroke-dasharray=\"4,2\"/>\n";
    }

    os << "</g>\n"; // mapClip

    // 右侧图例栏：指北针 + 连续色带 + 图元图例 + 比例尺
    const double rx = 954.0;
    os << "<rect x=\"" << rx << "\" y=\"" << map_y << "\" width=\"220\" height=\"" << map_h
       << "\" rx=\"6\" fill=\"#F8FAFC\" stroke=\"#CBD5E1\" stroke-width=\"1.1\"/>\n";

    // 指北针 (N)
    const double ncx = rx + 110.0, ncy = map_y + 42.0;
    os << "<polygon points=\"" << ncx << "," << (ncy - 22.0) << " " << (ncx - 8.0) << "," << (ncy + 8.0)
       << " " << ncx << "," << (ncy + 2.0) << "\" fill=\"#0F172A\"/>\n";
    os << "<polygon points=\"" << ncx << "," << (ncy - 22.0) << " " << (ncx + 8.0) << "," << (ncy + 8.0)
       << " " << ncx << "," << (ncy + 2.0) << "\" fill=\"#FFFFFF\" stroke=\"#0F172A\" stroke-width=\"1.1\"/>\n";
    os << "<text x=\"" << ncx << "\" y=\"" << (ncy + 24.0)
       << "\" text-anchor=\"middle\" font-size=\"12\" font-weight=\"700\" fill=\"#0F172A\">N</text>\n";

    // 高差连续色带
    os << "<text x=\"" << (rx + 18.0) << "\" y=\"" << (map_y + 92.0)
       << "\" font-size=\"12\" font-weight=\"700\" fill=\"#0F172A\">挖填高差色标 (m)</text>\n";
    os << "<rect x=\"" << (rx + 20.0) << "\" y=\"" << (map_y + 104.0)
       << "\" width=\"22\" height=\"160\" fill=\"url(#cutFillGrad)\" stroke=\"#64748B\" stroke-width=\"0.9\"/>\n";
    os << "<text x=\"" << (rx + 50.0) << "\" y=\"" << (map_y + 114.0) << "\" class=\"tick\">+" << max_abs_dz << " (深挖)</text>\n";
    os << "<text x=\"" << (rx + 50.0) << "\" y=\"" << (map_y + 188.0) << "\" class=\"tick\"> 0.00 (零填挖)</text>\n";
    os << "<text x=\"" << (rx + 50.0) << "\" y=\"" << (map_y + 262.0) << "\" class=\"tick\">-" << max_abs_dz << " (深填)</text>\n";

    // 图例条目
    double ly = map_y + 300.0;
    os << "<text x=\"" << (rx + 18.0) << "\" y=\"" << ly
       << "\" font-size=\"12\" font-weight=\"700\" fill=\"#0F172A\">图件要素图例</text>\n";
    ly += 20.0;
    os << "<rect x=\"" << (rx + 20.0) << "\" y=\"" << (ly - 9.0) << "\" width=\"22\" height=\"11\" fill=\"#F87171\" stroke=\"#B91C1C\" stroke-width=\"0.6\"/>\n"
       << "<text x=\"" << (rx + 50.0) << "\" y=\"" << ly << "\" class=\"legend\">挖方区 (Cut &gt; 0)</text>\n";
    ly += 22.0;
    os << "<rect x=\"" << (rx + 20.0) << "\" y=\"" << (ly - 9.0) << "\" width=\"22\" height=\"11\" fill=\"#60A5FA\" stroke=\"#1D4ED8\" stroke-width=\"0.6\"/>\n"
       << "<text x=\"" << (rx + 50.0) << "\" y=\"" << ly << "\" class=\"legend\">填方区 (Fill &gt; 0)</text>\n";
    ly += 22.0;
    os << "<line x1=\"" << (rx + 20.0) << "\" y1=\"" << (ly - 3.0) << "\" x2=\"" << (rx + 42.0) << "\" y2=\"" << (ly - 3.0)
       << "\" stroke=\"#111827\" stroke-width=\"1.6\" stroke-dasharray=\"5,3\"/>\n"
       << "<text x=\"" << (rx + 50.0) << "\" y=\"" << ly << "\" class=\"legend\">零填挖分界线</text>\n";
    ly += 22.0;
    os << "<line x1=\"" << (rx + 20.0) << "\" y1=\"" << (ly - 3.0) << "\" x2=\"" << (rx + 42.0) << "\" y2=\"" << (ly - 3.0)
       << "\" stroke=\"#334155\" stroke-width=\"1.1\"/>\n"
       << "<text x=\"" << (rx + 50.0) << "\" y=\"" << ly << "\" class=\"legend\">原地面等高线</text>\n";
    ly += 22.0;
    os << "<rect x=\"" << (rx + 20.0) << "\" y=\"" << (ly - 9.0) << "\" width=\"22\" height=\"11\" fill=\"none\" stroke=\"#0F172A\" stroke-width=\"1.8\"/>\n"
       << "<text x=\"" << (rx + 50.0) << "\" y=\"" << ly << "\" class=\"legend\">计算边界线</text>\n";
    if (flood != nullptr) {
        ly += 22.0;
        os << "<line x1=\"" << (rx + 20.0) << "\" y1=\"" << (ly - 3.0) << "\" x2=\"" << (rx + 42.0) << "\" y2=\"" << (ly - 3.0)
           << "\" stroke=\"#0284C7\" stroke-width=\"1.8\"/>\n"
           << "<text x=\"" << (rx + 50.0) << "\" y=\"" << ly << "\" class=\"legend\">洪水淹没岸线</text>\n";
    }
    if (multi_bench != nullptr) {
        ly += 22.0;
        os << "<line x1=\"" << (rx + 20.0) << "\" y1=\"" << (ly - 3.0) << "\" x2=\"" << (rx + 42.0) << "\" y2=\"" << (ly - 3.0)
           << "\" stroke=\"#7C3AED\" stroke-width=\"1.8\" stroke-dasharray=\"6,3\"/>\n"
           << "<text x=\"" << (rx + 50.0) << "\" y=\"" << ly << "\" class=\"legend\">多级台阶挡墙线</text>\n";
    }
    if (haul != nullptr && !haul->flows.empty()) {
        ly += 22.0;
        os << "<line x1=\"" << (rx + 20.0) << "\" y1=\"" << (ly - 3.0) << "\" x2=\"" << (rx + 42.0) << "\" y2=\"" << (ly - 3.0)
           << "\" stroke=\"#B45309\" stroke-width=\"1.8\" marker-end=\"url(#haulArrow)\"/>\n"
           << "<text x=\"" << (rx + 50.0) << "\" y=\"" << ly << "\" class=\"legend\">最优土方调配流向</text>\n";
    }

    // 比例尺 (Scale Bar)
    const double bar_m = nice_scale_length(150.0 / std::max(scale, 1e-9));
    const double bar_px = std::clamp(bar_m * scale, 40.0, 170.0);
    const double sbx = rx + 25.0, sby = map_y + map_h - 46.0;
    os << "<text x=\"" << sbx << "\" y=\"" << (sby - 10.0)
       << "\" font-size=\"11\" font-weight=\"700\" fill=\"#0F172A\">比例尺 (Scale Bar)</text>\n";
    os << "<rect x=\"" << sbx << "\" y=\"" << sby << "\" width=\"" << (bar_px * 0.5)
       << "\" height=\"7\" fill=\"#0F172A\" stroke=\"#0F172A\" stroke-width=\"0.8\"/>\n";
    os << "<rect x=\"" << (sbx + bar_px * 0.5) << "\" y=\"" << sby << "\" width=\"" << (bar_px * 0.5)
       << "\" height=\"7\" fill=\"#FFFFFF\" stroke=\"#0F172A\" stroke-width=\"0.8\"/>\n";
    os << "<text x=\"" << sbx << "\" y=\"" << (sby + 20.0) << "\" class=\"tick\">0</text>\n";
    os << "<text x=\"" << (sbx + bar_px) << "\" y=\"" << (sby + 20.0)
       << "\" text-anchor=\"end\" class=\"tick\">" << std::setprecision(0) << bar_m << " m</text>\n";
    os << std::setprecision(2);

    // 底部 5 项 KPI 汇总条
    const double ky = 804.0, kw = 208.0, kh = 54.0, gap = 12.0;
    struct KpiCard { std::string lbl; std::string val; std::string accent; };
    std::vector<KpiCard> cards = {
        {"总挖方量 (Cut)", svg_fmt2(result.total_cut) + " m3", "#B91C1C"},
        {"总填方量 (Fill)", svg_fmt2(result.total_fill) + " m3", "#1D4ED8"},
        {"净余缺 (Cut - Fill)", svg_fmt2(result.net_volume) + " m3", "#0F766E"},
        {"计算平面面积 (Area)", svg_fmt2(result.computed_area) + " m2", "#334155"},
        {"构网面片 / 设计范围", std::to_string(result.triangle_count) + " tris", "#475569"}
    };
    for (size_t i = 0; i < cards.size(); ++i) {
        double cx = 84.0 + static_cast<double>(i) * (kw + gap);
        os << "<rect x=\"" << cx << "\" y=\"" << ky << "\" width=\"" << kw << "\" height=\"" << kh
           << "\" rx=\"5\" fill=\"#F8FAFC\" stroke=\"#CBD5E1\" stroke-width=\"1.0\"/>\n";
        os << "<rect x=\"" << cx << "\" y=\"" << ky << "\" width=\"4\" height=\"" << kh
           << "\" rx=\"2\" fill=\"" << cards[i].accent << "\"/>\n";
        os << "<text x=\"" << (cx + 12.0) << "\" y=\"" << (ky + 19.0) << "\" class=\"kpi-lbl\">"
           << cards[i].lbl << "</text>\n";
        os << "<text x=\"" << (cx + 12.0) << "\" y=\"" << (ky + 41.0) << "\" class=\"kpi-val\">"
           << cards[i].val << "</text>\n";
    }

    os << "</svg>\n";
    write_utf8_text(utf8_path, os.str(), false);
}

} // namespace tin
