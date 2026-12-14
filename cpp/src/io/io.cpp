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
#include <array>
#include <cctype>
#include <cerrno>
#include <climits>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <iomanip>
#include <iterator>
#include <limits>
#include <map>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <system_error>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace tin {

using json = nlohmann::json;

namespace {

void append_utf8_codepoint(std::string& out, std::uint32_t cp) {
    if (cp > 0x10FFFFU || (cp >= 0xD800U && cp <= 0xDFFFU)) {
        cp = 0xFFFDU;
    }
    if (cp < 0x80U) {
        out.push_back(static_cast<char>(cp));
    } else if (cp < 0x800U) {
        out.push_back(static_cast<char>(0xC0U | (cp >> 6)));
        out.push_back(static_cast<char>(0x80U | (cp & 0x3FU)));
    } else if (cp < 0x10000U) {
        out.push_back(static_cast<char>(0xE0U | (cp >> 12)));
        out.push_back(static_cast<char>(0x80U | ((cp >> 6) & 0x3FU)));
        out.push_back(static_cast<char>(0x80U | (cp & 0x3FU)));
    } else {
        out.push_back(static_cast<char>(0xF0U | (cp >> 18)));
        out.push_back(static_cast<char>(0x80U | ((cp >> 12) & 0x3FU)));
        out.push_back(static_cast<char>(0x80U | ((cp >> 6) & 0x3FU)));
        out.push_back(static_cast<char>(0x80U | (cp & 0x3FU)));
    }
}

} // namespace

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
        auto is_cont = [&](size_t idx) {
            return idx < s.size() && (static_cast<unsigned char>(s[idx]) & 0xC0U) == 0x80U;
        };
        if (c < 0x80U) {
            cp = c;
            ++i;
        } else if ((c & 0xE0U) == 0xC0U && is_cont(i + 1)) {
            std::uint32_t cand = ((c & 0x1FU) << 6) | (static_cast<unsigned char>(s[i + 1]) & 0x3FU);
            if (cand >= 0x80U) {
                cp = cand;
                i += 2;
            } else {
                cp = 0xFFFDU;
                ++i;
            }
        } else if ((c & 0xF0U) == 0xE0U && is_cont(i + 1) && is_cont(i + 2)) {
            std::uint32_t cand = ((c & 0x0FU) << 12) |
                                 ((static_cast<unsigned char>(s[i + 1]) & 0x3FU) << 6) |
                                 (static_cast<unsigned char>(s[i + 2]) & 0x3FU);
            if (cand >= 0x800U && !(cand >= 0xD800U && cand <= 0xDFFFU)) {
                cp = cand;
                i += 3;
            } else {
                cp = 0xFFFDU;
                ++i;
            }
        } else if ((c & 0xF8U) == 0xF0U && is_cont(i + 1) && is_cont(i + 2) && is_cont(i + 3)) {
            std::uint32_t cand = ((c & 0x07U) << 18) |
                                 ((static_cast<unsigned char>(s[i + 1]) & 0x3FU) << 12) |
                                 ((static_cast<unsigned char>(s[i + 2]) & 0x3FU) << 6) |
                                 (static_cast<unsigned char>(s[i + 3]) & 0x3FU);
            if (cand >= 0x10000U && cand <= 0x10FFFFU) {
                cp = cand;
                i += 4;
            } else {
                cp = 0xFFFDU;
                ++i;
            }
        } else {
            cp = 0xFFFDU;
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
        append_utf8_codepoint(out, static_cast<std::uint32_t>(wc));
    }
    return out;
}
#endif

namespace {

constexpr double kMaxSafeCoord = 1e12;
constexpr size_t kMaxRecordedFormatErrors = 5000;

bool is_safe_coord(double v) noexcept {
    return std::isfinite(v) && std::abs(v) <= kMaxSafeCoord;
}

std::string format_io_error(std::string_view action, const std::string& utf8_path, int err_code) {
    std::string msg(action);
    msg += ": ";
    msg += utf8_path;
    if (err_code != 0) {
        const char* sys_msg = std::strerror(err_code);
        if (sys_msg && sys_msg[0] != '\0') {
            msg += " (";
            msg += sys_msg;
            msg += ")";
        }
    }
    return msg;
}

bool is_directory_path(const std::string& utf8_path) {
    if (utf8_path.empty()) return false;
    std::error_code ec;
#ifdef _WIN32
    std::filesystem::path p(utf8_to_wide(utf8_path));
#else
    std::filesystem::path p(utf8_path);
#endif
    const auto st = std::filesystem::status(p, ec);
    return !ec && std::filesystem::is_directory(st);
}

struct FileDeleter {
    void operator()(FILE* fp) const noexcept {
        if (fp) std::fclose(fp);
    }
};
using UniqueFile = std::unique_ptr<FILE, FileDeleter>;

UniqueFile open_file_raii(const std::string& utf8_path, const char* mode, const wchar_t* wmode) {
    if (utf8_path.empty()) {
        errno = EINVAL;
        return {};
    }
    errno = 0;
#ifdef _WIN32
    (void)mode;
    std::wstring wp = utf8_to_wide(utf8_path);
    return UniqueFile(_wfopen(wp.c_str(), wmode));
#else
    (void)wmode;
    return UniqueFile(std::fopen(utf8_path.c_str(), mode));
#endif
}

struct MzHeapDeleter {
    void operator()(void* ptr) const noexcept {
        if (ptr) mz_free(ptr);
    }
};
using UniqueMzBuf = std::unique_ptr<void, MzHeapDeleter>;

class MzZipReaderGuard {
public:
    MzZipReaderGuard() = default;
    ~MzZipReaderGuard() {
        if (initialized_) {
            mz_zip_reader_end(&zip_);
        }
    }
    MzZipReaderGuard(const MzZipReaderGuard&) = delete;
    MzZipReaderGuard& operator=(const MzZipReaderGuard&) = delete;

    bool init_mem(const void* data, size_t size) {
        if (!data || size == 0) return false;
        initialized_ = (mz_zip_reader_init_mem(&zip_, data, size, 0) != MZ_FALSE);
        return initialized_;
    }

    mz_zip_archive* get() { return &zip_; }

private:
    mz_zip_archive zip_{};
    bool initialized_ = false;
};

struct CoordKey {
    long long x;
    long long y;
    bool operator==(const CoordKey& o) const noexcept { return x == o.x && y == o.y; }
};

struct CoordKeyHash {
    size_t operator()(const CoordKey& k) const noexcept {
        std::uint64_t a = static_cast<std::uint64_t>(k.x);
        std::uint64_t b = static_cast<std::uint64_t>(k.y);
        std::uint64_t h = a * 0x9E3779B97F4A7C15ULL ^
                          (b + 0x9E3779B97F4A7C15ULL + (a << 6) + (a >> 2));
        return static_cast<size_t>(h ^ (h >> 33));
    }
};

class BufferedFileWriter {
public:
    static constexpr size_t kFlushThreshold = 128 * 1024;
    static constexpr size_t kBufferReserve = 256 * 1024;

    explicit BufferedFileWriter(const std::string& utf8_path, bool with_utf8_bom = false)
        : path_(utf8_path) {
        if (utf8_path.empty()) {
            throw std::runtime_error("无法写入文件: 文件路径为空");
        }
        if (is_directory_path(utf8_path)) {
            throw std::runtime_error("无法写入文件（目标路径是目录）: " + utf8_path);
        }
        fp_ = open_file_raii(utf8_path, "wb", L"wb");
        if (!fp_) {
            const int err = errno;
            throw std::runtime_error(format_io_error("无法写入文件", utf8_path, err));
        }
        buf_.reserve(kBufferReserve);
        if (with_utf8_bom) {
            static constexpr unsigned char kBom[3] = {0xEFU, 0xBBU, 0xBFU};
            write(kBom, sizeof(kBom));
        }
    }

    BufferedFileWriter(const BufferedFileWriter&) = delete;
    BufferedFileWriter& operator=(const BufferedFileWriter&) = delete;

    void write(const void* data, size_t size) {
        if (size == 0) return;
        if (!fp_) {
            throw std::runtime_error("写入文件失败（文件句柄已关闭）: " + path_);
        }
        if (size >= kFlushThreshold) {
            flush();
            errno = 0;
            if (std::fwrite(data, 1, size, fp_.get()) != size) {
                const int err = errno;
                throw std::runtime_error(format_io_error("写入文件失败", path_, err));
            }
            return;
        }
        buf_.append(static_cast<const char*>(data), size);
        if (buf_.size() >= kFlushThreshold) {
            flush();
        }
    }

    void write(std::string_view sv) {
        write(sv.data(), sv.size());
    }

    void put(char c) {
        if (!fp_) {
            throw std::runtime_error("写入文件失败（文件句柄已关闭）: " + path_);
        }
        buf_.push_back(c);
        if (buf_.size() >= kFlushThreshold) {
            flush();
        }
    }

    void append_fixed(double v, int prec) {
        prec = std::clamp(prec, 0, 12);
        if (!std::isfinite(v) || v == 0.0) v = 0.0;
        auto emit_normalized = [&](char* p, size_t len) {
            for (size_t i = 0; i < len; ++i) {
                if (p[i] == ',') p[i] = '.';
            }
            if (len >= 2 && p[0] == '-') {
                bool all_zero = true;
                for (size_t i = 1; i < len; ++i) {
                    if (p[i] != '0' && p[i] != '.') {
                        all_zero = false;
                        break;
                    }
                }
                if (all_zero) {
                    write(p + 1, len - 1);
                    return;
                }
            }
            write(p, len);
        };
        char tmp[128];
        int n = std::snprintf(tmp, sizeof(tmp), "%.*f", prec, v);
        if (n > 0 && static_cast<size_t>(n) < sizeof(tmp)) {
            emit_normalized(tmp, static_cast<size_t>(n));
        } else if (n > 0) {
            std::string dyn(static_cast<size_t>(n) + 1, '\0');
            int n2 = std::snprintf(dyn.data(), dyn.size(), "%.*f", prec, v);
            if (n2 > 0) {
                emit_normalized(dyn.data(), static_cast<size_t>(std::min<int>(n2, n)));
            }
        }
    }

    void append_json_double(double v) {
        if (!std::isfinite(v) || v == 0.0) {
            write("0.0");
            return;
        }
        char tmp[64];
        int n = std::snprintf(tmp, sizeof(tmp), "%.17g", v);
        if (n > 0 && static_cast<size_t>(n) < sizeof(tmp)) {
            for (int i = 0; i < n; ++i) {
                if (tmp[i] == ',') tmp[i] = '.';
            }
            if (n >= 2 && tmp[0] == '-') {
                bool all_zero = true;
                for (int i = 1; i < n; ++i) {
                    if (tmp[i] != '0' && tmp[i] != '.') {
                        all_zero = false;
                        break;
                    }
                }
                if (all_zero) {
                    write(tmp + 1, static_cast<size_t>(n - 1));
                    return;
                }
            }
            write(tmp, static_cast<size_t>(n));
        } else {
            write("0.0");
        }
    }

    void append_json_string(std::string_view s) {
        static constexpr char kHex[] = "0123456789abcdef";
        put('"');
        size_t i = 0;
        const size_t n = s.size();
        while (i < n) {
            const unsigned char c = static_cast<unsigned char>(s[i]);
            if (c < 0x80U) {
                switch (c) {
                    case '"':  write("\\\""); break;
                    case '\\': write("\\\\"); break;
                    case '\b': write("\\b"); break;
                    case '\f': write("\\f"); break;
                    case '\n': write("\\n"); break;
                    case '\r': write("\\r"); break;
                    case '\t': write("\\t"); break;
                    default:
                        if (c < 0x20U) {
                            char esc_buf[6] = {'\\', 'u', '0', '0', kHex[(c >> 4) & 0xFU], kHex[c & 0xFU]};
                            write(esc_buf, 6);
                        } else {
                            put(static_cast<char>(c));
                        }
                        break;
                }
                ++i;
            } else {
                auto is_cont = [&](size_t idx) -> bool {
                    return idx < n && (static_cast<unsigned char>(s[idx]) & 0xC0U) == 0x80U;
                };
                if ((c & 0xE0U) == 0xC0U && is_cont(i + 1)) {
                    const std::uint32_t cp = ((c & 0x1FU) << 6) |
                                             (static_cast<unsigned char>(s[i + 1]) & 0x3FU);
                    if (cp >= 0x80U) {
                        write(s.data() + i, 2);
                        i += 2;
                        continue;
                    }
                } else if ((c & 0xF0U) == 0xE0U && is_cont(i + 1) && is_cont(i + 2)) {
                    const std::uint32_t cp = ((c & 0x0FU) << 12) |
                                             ((static_cast<unsigned char>(s[i + 1]) & 0x3FU) << 6) |
                                             (static_cast<unsigned char>(s[i + 2]) & 0x3FU);
                    if (cp >= 0x800U && !(cp >= 0xD800U && cp <= 0xDFFFU)) {
                        write(s.data() + i, 3);
                        i += 3;
                        continue;
                    }
                } else if ((c & 0xF8U) == 0xF0U && is_cont(i + 1) && is_cont(i + 2) && is_cont(i + 3)) {
                    const std::uint32_t cp = ((c & 0x07U) << 18) |
                                             ((static_cast<unsigned char>(s[i + 1]) & 0x3FU) << 12) |
                                             ((static_cast<unsigned char>(s[i + 2]) & 0x3FU) << 6) |
                                             (static_cast<unsigned char>(s[i + 3]) & 0x3FU);
                    if (cp >= 0x10000U && cp <= 0x10FFFFU) {
                        write(s.data() + i, 4);
                        i += 4;
                        continue;
                    }
                }
                static constexpr unsigned char kRepl[3] = {0xEFU, 0xBFU, 0xBDU};
                write(kRepl, 3);
                ++i;
            }
        }
        put('"');
    }

    void append_int(long long v) {
        char tmp[32];
        int n = std::snprintf(tmp, sizeof(tmp), "%lld", v);
        if (n > 0 && static_cast<size_t>(n) < sizeof(tmp)) {
            write(tmp, static_cast<size_t>(n));
        }
    }

    void append_uint(std::uint64_t v) {
        char tmp[32];
        int n = std::snprintf(tmp, sizeof(tmp), "%llu", static_cast<unsigned long long>(v));
        if (n > 0 && static_cast<size_t>(n) < sizeof(tmp)) {
            write(tmp, static_cast<size_t>(n));
        }
    }

    void flush() {
        if (buf_.empty()) return;
        if (!fp_) {
            throw std::runtime_error("刷新文件失败（文件句柄已关闭）: " + path_);
        }
        errno = 0;
        if (std::fwrite(buf_.data(), 1, buf_.size(), fp_.get()) != buf_.size()) {
            const int err = errno;
            throw std::runtime_error(format_io_error("写入文件失败", path_, err));
        }
        buf_.clear();
    }

    void close() {
        if (!fp_) return;
        flush();
        errno = 0;
        if (std::fflush(fp_.get()) != 0) {
            const int err = errno;
            fp_.reset();
            throw std::runtime_error(format_io_error("刷新写入文件失败", path_, err));
        }
        FILE* raw = fp_.release();
        errno = 0;
        if (std::fclose(raw) != 0) {
            const int err = errno;
            throw std::runtime_error(format_io_error("关闭写入文件失败", path_, err));
        }
    }

private:
    std::string path_;
    UniqueFile fp_;
    std::string buf_;
};

std::vector<std::uint8_t> read_file_bytes(const std::string& utf8_path) {
    if (utf8_path.empty()) {
        throw std::runtime_error("无法打开文件: 文件路径为空");
    }
    if (is_directory_path(utf8_path)) {
        throw std::runtime_error("无法读取文件（目标路径是目录）: " + utf8_path);
    }
    UniqueFile fp = open_file_raii(utf8_path, "rb", L"rb");
    if (!fp) {
        const int err = errno;
        throw std::runtime_error(format_io_error("无法打开文件", utf8_path, err));
    }
    errno = 0;
    if (std::fseek(fp.get(), 0, SEEK_END) != 0) {
        const int err = errno;
        throw std::runtime_error(format_io_error("无法定位文件末尾", utf8_path, err));
    }
    errno = 0;
    long sz = std::ftell(fp.get());
    constexpr long long kMaxReadBytes = 512LL * 1024 * 1024;
    if (sz < 0 || static_cast<long long>(sz) > kMaxReadBytes) {
        const int err = errno;
        throw std::runtime_error(format_io_error("文件大小异常或超出读取上限(512MB)", utf8_path, err));
    }
    errno = 0;
    if (std::fseek(fp.get(), 0, SEEK_SET) != 0) {
        const int err = errno;
        throw std::runtime_error(format_io_error("无法定位文件起始", utf8_path, err));
    }
    std::vector<std::uint8_t> buf(static_cast<size_t>(sz));
    if (!buf.empty()) {
        errno = 0;
        size_t n = std::fread(buf.data(), 1, buf.size(), fp.get());
        if (std::ferror(fp.get())) {
            const int err = errno;
            throw std::runtime_error(format_io_error("读取文件失败", utf8_path, err));
        }
        buf.resize(n);
    }
    return buf;
}

void write_file_bytes(const std::string& utf8_path, const void* data, size_t size) {
    BufferedFileWriter writer(utf8_path, false);
    if (size > 0 && data != nullptr) {
        writer.write(data, size);
    }
    writer.close();
}

void write_utf8_text(const std::string& utf8_path, const std::string& text, bool with_bom = false) {
    BufferedFileWriter writer(utf8_path, with_bom);
    writer.write(text);
    writer.close();
}

void normalize_line_endings(std::string& s) {
    if (s.find('\r') == std::string::npos) return;
    size_t w = 0;
    const size_t n = s.size();
    for (size_t r = 0; r < n; ++r) {
        if (s[r] == '\r') {
            if (r + 1 < n && s[r + 1] == '\n') ++r;
            s[w++] = '\n';
        } else {
            s[w++] = s[r];
        }
    }
    s.resize(w);
}

std::string decode_utf32_to_utf8(const std::vector<std::uint8_t>& bytes, size_t offset, bool little_endian) {
    std::string out;
    const size_t n_u32 = (bytes.size() - offset) / 4;
    out.reserve(n_u32 * 2);
    for (size_t i = 0; i < n_u32; ++i) {
        const size_t pos = offset + i * 4;
        std::uint32_t cp = 0;
        if (little_endian) {
            cp = static_cast<std::uint32_t>(bytes[pos]) |
                 (static_cast<std::uint32_t>(bytes[pos + 1]) << 8) |
                 (static_cast<std::uint32_t>(bytes[pos + 2]) << 16) |
                 (static_cast<std::uint32_t>(bytes[pos + 3]) << 24);
        } else {
            cp = (static_cast<std::uint32_t>(bytes[pos]) << 24) |
                 (static_cast<std::uint32_t>(bytes[pos + 1]) << 16) |
                 (static_cast<std::uint32_t>(bytes[pos + 2]) << 8) |
                 static_cast<std::uint32_t>(bytes[pos + 3]);
        }
        append_utf8_codepoint(out, cp);
    }
    normalize_line_endings(out);
    return out;
}

std::string decode_utf16_to_utf8(const std::vector<std::uint8_t>& bytes, size_t offset, bool little_endian) {
    std::string out;
    size_t n_u16 = (bytes.size() - offset) / 2;
    out.reserve(n_u16 * 2);
    auto read_u16 = [&](size_t idx) -> std::uint16_t {
        size_t pos = offset + idx * 2;
        if (little_endian) {
            return static_cast<std::uint16_t>(bytes[pos]) |
                   static_cast<std::uint16_t>(static_cast<std::uint16_t>(bytes[pos + 1]) << 8);
        }
        return static_cast<std::uint16_t>(static_cast<std::uint16_t>(bytes[pos]) << 8) |
               static_cast<std::uint16_t>(bytes[pos + 1]);
    };
    for (size_t i = 0; i < n_u16; ++i) {
        std::uint16_t u1 = read_u16(i);
        if (u1 >= 0xD800U && u1 <= 0xDBFFU && i + 1 < n_u16) {
            std::uint16_t u2 = read_u16(i + 1);
            if (u2 >= 0xDC00U && u2 <= 0xDFFFU) {
                std::uint32_t cp = 0x10000U +
                                   ((static_cast<std::uint32_t>(u1 - 0xD800U) << 10) |
                                    static_cast<std::uint32_t>(u2 - 0xDC00U));
                append_utf8_codepoint(out, cp);
                ++i;
                continue;
            }
        }
        append_utf8_codepoint(out, static_cast<std::uint32_t>(u1));
    }
    normalize_line_endings(out);
    return out;
}

std::string decode_text_auto(const std::vector<std::uint8_t>& bytes) {
    if (bytes.empty()) return {};
    size_t offset = 0;
    if (bytes.size() >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF) {
        offset = 3;
    } else if (bytes.size() >= 4 && bytes[0] == 0xFF && bytes[1] == 0xFE && bytes[2] == 0x00 && bytes[3] == 0x00) {
        return decode_utf32_to_utf8(bytes, 4, true);
    } else if (bytes.size() >= 4 && bytes[0] == 0x00 && bytes[1] == 0x00 && bytes[2] == 0xFE && bytes[3] == 0xFF) {
        return decode_utf32_to_utf8(bytes, 4, false);
    } else if (bytes.size() >= 2 && bytes[0] == 0xFF && bytes[1] == 0xFE) {
        return decode_utf16_to_utf8(bytes, 2, true);
    } else if (bytes.size() >= 2 && bytes[0] == 0xFE && bytes[1] == 0xFF) {
        return decode_utf16_to_utf8(bytes, 2, false);
    }

    const size_t len = bytes.size() - offset;
    if (len == 0) return {};
    const char* ptr = reinterpret_cast<const char*>(bytes.data() + offset);

    std::string text;
#ifdef _WIN32
    if (len <= static_cast<size_t>(INT_MAX)) {
        int ilen = static_cast<int>(len);
        // 优先严格校验 UTF-8
        int wlen = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, ptr, ilen, nullptr, 0);
        if (wlen > 0) {
            text.assign(ptr, len);
        } else {
            // 回退 GBK (936)
            wlen = MultiByteToWideChar(936, 0, ptr, ilen, nullptr, 0);
            if (wlen > 0) {
                std::wstring ws(static_cast<size_t>(wlen), L'\0');
                MultiByteToWideChar(936, 0, ptr, ilen, ws.data(), wlen);
                text = wide_to_utf8(ws);
            } else {
                text.assign(ptr, len);
            }
        }
    } else {
        text.assign(ptr, len);
    }
#else
    text.assign(ptr, len);
#endif
    normalize_line_endings(text);
    return text;
}

std::string_view trim_sv(std::string_view s) {
    size_t a = 0, b = s.size();
    while (a < b && (static_cast<unsigned char>(s[a]) <= ' ')) ++a;
    while (b > a && (static_cast<unsigned char>(s[b - 1]) <= ' ')) --b;
    return s.substr(a, b - a);
}

std::string_view strip_utf8_bom_sv(std::string_view s) {
    if (s.size() >= 3 &&
        static_cast<unsigned char>(s[0]) == 0xEF &&
        static_cast<unsigned char>(s[1]) == 0xBB &&
        static_cast<unsigned char>(s[2]) == 0xBF) {
        s.remove_prefix(3);
    }
    return s;
}

std::string trim(std::string_view s) {
    return std::string(trim_sv(s));
}

std::string to_lower_ascii(std::string_view sv) {
    std::string s(sv);
    for (char& ch : s) {
        if (ch >= 'A' && ch <= 'Z') ch = static_cast<char>(ch - 'A' + 'a');
    }
    return s;
}

std::string file_extension_lower(const std::string& path) {
    size_t dot = path.find_last_of('.');
    size_t slash = path.find_last_of("/\\");
    if (dot == std::string::npos || (slash != std::string::npos && dot < slash)) return {};
    return to_lower_ascii(std::string_view(path).substr(dot));
}

double safe_num(double v) {
    if (!std::isfinite(v) || v == 0.0) return 0.0;
    return v;
}

std::string xml_escape(std::string_view s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        const unsigned char uc = static_cast<unsigned char>(c);
        // 剔除 XML 1.0 非法控制字符（0x00~0x1F 中除 TAB/LF/CR 外均不合法）
        if (uc < 0x20U && uc != '\t' && uc != '\n' && uc != '\r') {
            continue;
        }
        switch (c) {
            case '&': out += "&amp;"; break;
            case '<': out += "&lt;"; break;
            case '>': out += "&gt;"; break;
            case '"': out += "&quot;"; break;
            case '\'': out += "&#39;"; break;
            default: out.push_back(c); break;
        }
    }
    return out;
}

// 按 RFC 8259 合法 Unicode 转义对嵌入 <script> 的 JSON 做安全硬化，彻底阻断 </script>、<!-- 逃逸与 U+2028/U+2029 行断
std::string sanitize_json_for_script_tag(std::string_view json_text) {
    std::string out;
    out.reserve(json_text.size() + 16);
    for (size_t i = 0; i < json_text.size(); ++i) {
        const unsigned char c = static_cast<unsigned char>(json_text[i]);
        if (c == '<') {
            out += "\\u003c";
        } else if (c == '>') {
            out += "\\u003e";
        } else if (c == '&') {
            out += "\\u0026";
        } else if (c == 0xE2U && i + 2 < json_text.size() &&
                   static_cast<unsigned char>(json_text[i + 1]) == 0x80U) {
            const unsigned char b2 = static_cast<unsigned char>(json_text[i + 2]);
            if (b2 == 0xA8U) {
                out += "\\u2028";
                i += 2;
                continue;
            }
            if (b2 == 0xA9U) {
                out += "\\u2029";
                i += 2;
                continue;
            }
            out.push_back(static_cast<char>(c));
        } else {
            out.push_back(static_cast<char>(c));
        }
    }
    return out;
}

std::string csv_escape_field(const std::string& s, bool always_quote = false) {
    bool need_quote = always_quote;
    if (!need_quote) {
        for (char c : s) {
            if (c == ',' || c == '"' || c == '\r' || c == '\n') {
                need_quote = true;
                break;
            }
        }
    }
    if (!need_quote) return s;
    std::string out;
    out.reserve(s.size() + 4);
    out.push_back('"');
    for (char c : s) {
        if (c == '"') out += "\"\"";
        else out.push_back(c);
    }
    out.push_back('"');
    return out;
}

std::string dxf_sanitize_text(const std::string& s) {
    std::string out;
    out.reserve(s.size());
    for (char c : s) {
        const unsigned char uc = static_cast<unsigned char>(c);
        if (uc < 0x20U || uc == 0x7FU) {
            out.push_back(' ');
        } else {
            out.push_back(c);
        }
    }
    return out;
}

std::string sanitize_single_line_token(const std::string& s) {
    std::string out;
    out.reserve(s.size());
    for (char c : s) {
        const unsigned char uc = static_cast<unsigned char>(c);
        if (c == '\r' || c == '\n' || uc == 0x00U) {
            out.push_back(' ');
        } else {
            out.push_back(c);
        }
    }
    return out;
}

bool parse_double_strict(std::string_view s, double& out) {
    const std::string_view tv = trim_sv(strip_utf8_bom_sv(s));
    if (tv.empty()) return false;
    // 禁止内嵌 NUL 字节与 C99 十六进制浮点（防止 "0x10" 类点号被误判为坐标）
    if (tv.find('\0') != std::string_view::npos) return false;
    size_t p = (tv[0] == '+' || tv[0] == '-') ? 1 : 0;
    if (p + 1 < tv.size() && tv[p] == '0' && (tv[p + 1] == 'x' || tv[p + 1] == 'X')) {
        return false;
    }
    std::string t(tv);
    errno = 0;
    char* end = nullptr;
    const double val = std::strtod(t.c_str(), &end);
    if (end != t.c_str() + t.size() || !std::isfinite(val)) {
        return false;
    }
    out = val;
    return true;
}

bool parse_int_strict(std::string_view s, int& out) {
    const std::string_view tv = trim_sv(strip_utf8_bom_sv(s));
    if (tv.empty() || tv.find('\0') != std::string_view::npos) return false;
    std::string t(tv);
    errno = 0;
    char* end = nullptr;
    long long v = std::strtoll(t.c_str(), &end, 10);
    if (end != t.c_str() + t.size() || errno == ERANGE) return false;
    if (v < INT_MIN || v > INT_MAX) return false;
    out = static_cast<int>(v);
    return true;
}

std::vector<std::string> split_delimited_fields(std::string_view line, char delim) {
    std::vector<std::string> out;
    size_t i = 0;
    const size_t n = line.size();
    while (true) {
        while (i < n && (line[i] == ' ' || line[i] == '\t')) ++i;
        if (i < n && line[i] == '"') {
            ++i;
            std::string field;
            while (i < n) {
                if (line[i] == '"') {
                    if (i + 1 < n && line[i + 1] == '"') {
                        field.push_back('"');
                        i += 2;
                    } else {
                        ++i;
                        break;
                    }
                } else {
                    field.push_back(line[i++]);
                }
            }
            while (i < n && (line[i] == ' ' || line[i] == '\t')) ++i;
            if (i < n && line[i] != delim) {
                // 保留引号后非法尾随字符，避免把 "100.0"abc 静默当作 100.0
                const size_t junk_start = i;
                while (i < n && line[i] != delim) ++i;
                field.append(line.data() + junk_start, i - junk_start);
            }
            out.push_back(trim(field));
        } else {
            size_t start = i;
            while (i < n && line[i] != delim) ++i;
            out.push_back(trim(line.substr(start, i - start)));
        }
        if (i < n && line[i] == delim) {
            ++i;
            continue;
        }
        break;
    }
    return out;
}

std::vector<std::string> split_line_fields(std::string_view line) {
    line = strip_utf8_bom_sv(line);
    if (line.find(',') != std::string_view::npos) {
        return split_delimited_fields(line, ',');
    }
    if (line.find(';') != std::string_view::npos) {
        return split_delimited_fields(line, ';');
    }
    std::vector<std::string> out;
    size_t i = 0;
    const size_t n = line.size();
    while (i < n) {
        while (i < n && static_cast<unsigned char>(line[i]) <= ' ') ++i;
        if (i >= n) break;
        const size_t start = i;
        while (i < n && static_cast<unsigned char>(line[i]) > ' ') ++i;
        out.emplace_back(line.substr(start, i - start));
    }
    return out;
}

std::string unescape_xml(std::string_view s) {
    std::string out;
    out.reserve(s.size());
    for (size_t i = 0; i < s.size(); ++i) {
        if (s[i] == '&') {
            size_t semi = s.find(';', i);
            if (semi != std::string_view::npos && semi - i <= 10) {
                std::string_view ent = s.substr(i + 1, semi - i - 1);
                if (ent == "amp") { out.push_back('&'); i = semi; continue; }
                if (ent == "lt") { out.push_back('<'); i = semi; continue; }
                if (ent == "gt") { out.push_back('>'); i = semi; continue; }
                if (ent == "quot") { out.push_back('"'); i = semi; continue; }
                if (ent == "apos") { out.push_back('\''); i = semi; continue; }
                if (ent.size() >= 2 && ent[0] == '#') {
                    std::string num_str(ent.substr(1));
                    char* end = nullptr;
                    errno = 0;
                    unsigned long code = 0;
                    if (num_str.size() >= 2 && (num_str[0] == 'x' || num_str[0] == 'X')) {
                        code = std::strtoul(num_str.c_str() + 1, &end, 16);
                    } else {
                        code = std::strtoul(num_str.c_str(), &end, 10);
                    }
                    if (errno == 0 && end && end == num_str.c_str() + num_str.size() &&
                        code > 0 && code <= 0x10FFFFUL) {
                        append_utf8_codepoint(out, static_cast<std::uint32_t>(code));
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

std::string extract_attr(std::string_view tag_body, std::string_view attr) {
    auto find_with_quote = [&](char quote) -> std::string {
        std::string pat(attr);
        pat.push_back('=');
        pat.push_back(quote);
        size_t pos = 0;
        while (pos < tag_body.size()) {
            size_t p = tag_body.find(pat, pos);
            if (p == std::string_view::npos) return {};
            if (p > 0) {
                unsigned char prev = static_cast<unsigned char>(tag_body[p - 1]);
                if (!std::isspace(prev)) {
                    pos = p + 1;
                    continue;
                }
            }
            p += pat.size();
            size_t e = tag_body.find(quote, p);
            if (e == std::string_view::npos) return {};
            return unescape_xml(tag_body.substr(p, e - p));
        }
        return {};
    };
    std::string val = find_with_quote('"');
    if (!val.empty()) return val;
    return find_with_quote('\'');
}

struct XmlOpenTag {
    size_t open_pos = std::string_view::npos;
    size_t gt_pos = std::string_view::npos;
    bool self_closing = false;
    std::string_view full_name;
};

struct XmlCloseTag {
    size_t open_pos = std::string_view::npos;
    size_t end_pos = std::string_view::npos;
};

size_t find_xml_tag_gt(std::string_view xml, size_t tag_start) {
    char quote = '\0';
    for (size_t i = tag_start + 1; i < xml.size(); ++i) {
        const char c = xml[i];
        if (quote != '\0') {
            if (c == quote) quote = '\0';
        } else {
            if (c == '"' || c == '\'') quote = c;
            else if (c == '>') return i;
        }
    }
    return std::string_view::npos;
}

std::string_view xml_local_name(std::string_view full_name) {
    const size_t colon = full_name.rfind(':');
    return (colon == std::string_view::npos) ? full_name : full_name.substr(colon + 1);
}

XmlOpenTag find_xml_open_tag(std::string_view xml, size_t start, std::string_view target_local) {
    size_t pos = start;
    const size_t n = xml.size();
    while (pos < n) {
        const size_t lt = xml.find('<', pos);
        if (lt == std::string_view::npos || lt + 1 >= n) break;
        if (lt + 4 <= n && xml.compare(lt, 4, "<!--") == 0) {
            const size_t end_c = xml.find("-->", lt + 4);
            if (end_c == std::string_view::npos) break;
            pos = end_c + 3;
            continue;
        }
        if (lt + 9 <= n && xml.compare(lt, 9, "<![CDATA[") == 0) {
            const size_t end_cd = xml.find("]]>", lt + 9);
            if (end_cd == std::string_view::npos) break;
            pos = end_cd + 3;
            continue;
        }
        const char c1 = xml[lt + 1];
        if (c1 == '/' || c1 == '?' || c1 == '!') {
            pos = lt + 2;
            continue;
        }
        size_t name_end = lt + 1;
        while (name_end < n) {
            const unsigned char ch = static_cast<unsigned char>(xml[name_end]);
            if (ch <= ' ' || ch == '>' || ch == '/') break;
            ++name_end;
        }
        const std::string_view full_name = xml.substr(lt + 1, name_end - (lt + 1));
        const size_t gt = find_xml_tag_gt(xml, lt);
        if (gt == std::string_view::npos) break;
        if (xml_local_name(full_name) == target_local) {
            const bool self_closing = (gt > lt && xml[gt - 1] == '/');
            return XmlOpenTag{lt, gt, self_closing, full_name};
        }
        pos = gt + 1;
    }
    return {};
}

XmlCloseTag find_xml_close_tag(std::string_view xml, size_t start, std::string_view target_full_name) {
    size_t pos = start;
    const size_t n = xml.size();
    while (pos < n) {
        const size_t lt = xml.find('<', pos);
        if (lt == std::string_view::npos || lt + 2 >= n) break;
        if (lt + 4 <= n && xml.compare(lt, 4, "<!--") == 0) {
            const size_t end_c = xml.find("-->", lt + 4);
            if (end_c == std::string_view::npos) break;
            pos = end_c + 3;
            continue;
        }
        if (lt + 9 <= n && xml.compare(lt, 9, "<![CDATA[") == 0) {
            const size_t end_cd = xml.find("]]>", lt + 9);
            if (end_cd == std::string_view::npos) break;
            pos = end_cd + 3;
            continue;
        }
        if (xml[lt + 1] == '/') {
            size_t name_end = lt + 2;
            while (name_end < n) {
                const unsigned char ch = static_cast<unsigned char>(xml[name_end]);
                if (ch <= ' ' || ch == '>') break;
                ++name_end;
            }
            const std::string_view cname = xml.substr(lt + 2, name_end - (lt + 2));
            const size_t gt = xml.find('>', name_end);
            if (gt == std::string_view::npos) break;
            if (cname == target_full_name) {
                return XmlCloseTag{lt, gt + 1};
            }
            pos = gt + 1;
            continue;
        }
        pos = lt + 1;
    }
    return {};
}

std::string decode_xml_text(std::string_view raw) {
    if (raw.find("<![CDATA[") == std::string_view::npos) {
        return unescape_xml(raw);
    }
    std::string out;
    out.reserve(raw.size());
    size_t pos = 0;
    while (pos < raw.size()) {
        const size_t cd = raw.find("<![CDATA[", pos);
        if (cd == std::string_view::npos) {
            out += unescape_xml(raw.substr(pos));
            break;
        }
        if (cd > pos) {
            out += unescape_xml(raw.substr(pos, cd - pos));
        }
        const size_t cd_end = raw.find("]]>", cd + 9);
        if (cd_end == std::string_view::npos) {
            out.append(raw.data() + cd + 9, raw.size() - (cd + 9));
            break;
        }
        out.append(raw.data() + cd + 9, cd_end - (cd + 9));
        pos = cd_end + 3;
    }
    return out;
}

int col_index_from_ref(std::string_view ref) {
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
        if (col > 16384) return -1;
    }
    return has ? (col - 1) : -1;
}

// 单趟线性扫描提取所有 <t> 文本，同时安全剔除所有拼音注音标签 <rPh ...>...</rPh>（兼容自闭合与命名空间前缀）
std::string collect_t_tags_skip_rph(std::string_view xml_slice) {
    std::string result;
    size_t pos = 0;
    const size_t n = xml_slice.size();
    while (pos < n) {
        const size_t lt = xml_slice.find('<', pos);
        if (lt == std::string_view::npos || lt + 1 >= n) break;
        if (lt + 4 <= n && xml_slice.compare(lt, 4, "<!--") == 0) {
            const size_t end_c = xml_slice.find("-->", lt + 4);
            if (end_c == std::string_view::npos) break;
            pos = end_c + 3;
            continue;
        }
        if (lt + 9 <= n && xml_slice.compare(lt, 9, "<![CDATA[") == 0) {
            const size_t end_cd = xml_slice.find("]]>", lt + 9);
            if (end_cd == std::string_view::npos) break;
            pos = end_cd + 3;
            continue;
        }
        const char c1 = xml_slice[lt + 1];
        if (c1 == '/' || c1 == '?' || c1 == '!') {
            pos = lt + 2;
            continue;
        }
        size_t name_end = lt + 1;
        while (name_end < n) {
            const unsigned char ch = static_cast<unsigned char>(xml_slice[name_end]);
            if (ch <= ' ' || ch == '>' || ch == '/') break;
            ++name_end;
        }
        const std::string_view full_name = xml_slice.substr(lt + 1, name_end - (lt + 1));
        const size_t gt = find_xml_tag_gt(xml_slice, lt);
        if (gt == std::string_view::npos) break;
        const bool self_closing = (gt > lt && xml_slice[gt - 1] == '/');
        const std::string_view local = xml_local_name(full_name);
        if (local == "rPh") {
            if (self_closing) {
                pos = gt + 1;
            } else {
                const auto cl = find_xml_close_tag(xml_slice, gt + 1, full_name);
                if (cl.open_pos == std::string_view::npos) break;
                pos = cl.end_pos;
            }
            continue;
        }
        if (local == "t") {
            if (self_closing) {
                pos = gt + 1;
            } else {
                const auto cl = find_xml_close_tag(xml_slice, gt + 1, full_name);
                if (cl.open_pos == std::string_view::npos) break;
                result += decode_xml_text(xml_slice.substr(gt + 1, cl.open_pos - (gt + 1)));
                pos = cl.end_pos;
            }
            continue;
        }
        pos = gt + 1;
    }
    return result;
}

std::vector<std::string> parse_shared_strings(std::string_view xml) {
    std::vector<std::string> list;
    size_t pos = 0;
    while (pos < xml.size()) {
        const auto si = find_xml_open_tag(xml, pos, "si");
        if (si.open_pos == std::string_view::npos) break;
        if (si.self_closing) {
            list.emplace_back();
            pos = si.gt_pos + 1;
            continue;
        }
        const auto cl = find_xml_close_tag(xml, si.gt_pos + 1, si.full_name);
        if (cl.open_pos == std::string_view::npos) break;
        const std::string_view inner = xml.substr(si.gt_pos + 1, cl.open_pos - (si.gt_pos + 1));
        list.push_back(collect_t_tags_skip_rph(inner));
        pos = cl.end_pos;
    }
    return list;
}

struct FormatErrorLog {
    std::vector<std::string> entries;
    size_t total_count = 0;

    void add(std::string msg) {
        ++total_count;
        if (entries.size() < kMaxRecordedFormatErrors) {
            entries.push_back(std::move(msg));
        }
    }

    void finalize_into(std::vector<std::string>& dst) {
        if (total_count > entries.size()) {
            entries.push_back("其余 " + std::to_string(total_count - entries.size()) +
                              " 条格式或坐标异常已省略（共 " + std::to_string(total_count) + " 条）");
        }
        dst.insert(dst.end(),
                   std::make_move_iterator(entries.begin()),
                   std::make_move_iterator(entries.end()));
        entries.clear();
    }
};

struct SheetParseResult {
    std::vector<std::vector<std::string>> rows;
    std::vector<size_t> row_numbers;
    FormatErrorLog errors;
};

SheetParseResult parse_sheet_rows(std::string_view xml, const std::vector<std::string>& sst) {
    constexpr int kMaxSheetCols = 512;
    constexpr size_t kMaxSheetCells = 20000000ULL;

    SheetParseResult res;
    size_t total_allocated_cells = 0;
    size_t pos = 0;
    size_t cur_row_no = 0;

    while (pos < xml.size()) {
        const auto rtag = find_xml_open_tag(xml, pos, "row");
        if (rtag.open_pos == std::string_view::npos) break;
        const std::string_view row_attrs = xml.substr(rtag.open_pos, rtag.gt_pos - rtag.open_pos);
        const std::string row_r = extract_attr(row_attrs, "r");
        int parsed_r = 0;
        if (!row_r.empty() && parse_int_strict(row_r, parsed_r) && parsed_r > 0) {
            cur_row_no = static_cast<size_t>(parsed_r);
        } else {
            ++cur_row_no;
        }
        if (rtag.self_closing) {
            pos = rtag.gt_pos + 1;
            continue;
        }
        const auto rcl = find_xml_close_tag(xml, rtag.gt_pos + 1, rtag.full_name);
        if (rcl.open_pos == std::string_view::npos) break;

        const std::string_view row_xml = xml.substr(rtag.gt_pos + 1, rcl.open_pos - (rtag.gt_pos + 1));
        std::vector<std::string> row;
        size_t cpos = 0;
        int sequential_col = 0;
        while (cpos < row_xml.size()) {
            const auto ctag = find_xml_open_tag(row_xml, cpos, "c");
            if (ctag.open_pos == std::string_view::npos) break;
            const std::string_view attrs = row_xml.substr(ctag.open_pos, ctag.gt_pos - ctag.open_pos);
            const std::string ref = extract_attr(attrs, "r");
            const std::string type = extract_attr(attrs, "t");
            int col = col_index_from_ref(ref);
            if (col < 0) col = sequential_col;
            sequential_col = col + 1;

            if (ctag.self_closing) {
                cpos = ctag.gt_pos + 1;
                continue;
            }
            const auto ccl = find_xml_close_tag(row_xml, ctag.gt_pos + 1, ctag.full_name);
            if (ccl.open_pos == std::string_view::npos) break;
            const std::string_view cell_xml = row_xml.substr(ctag.gt_pos + 1, ccl.open_pos - (ctag.gt_pos + 1));

            std::string val;
            if (type == "inlineStr") {
                val = collect_t_tags_skip_rph(cell_xml);
            } else {
                const auto vtag = find_xml_open_tag(cell_xml, 0, "v");
                if (vtag.open_pos != std::string_view::npos && !vtag.self_closing) {
                    const auto vcl = find_xml_close_tag(cell_xml, vtag.gt_pos + 1, vtag.full_name);
                    if (vcl.open_pos != std::string_view::npos) {
                        const std::string raw_v = decode_xml_text(
                            cell_xml.substr(vtag.gt_pos + 1, vcl.open_pos - (vtag.gt_pos + 1)));
                        if (type == "s") {
                            int idx = -1;
                            if (parse_int_strict(raw_v, idx) && idx >= 0 &&
                                static_cast<size_t>(idx) < sst.size()) {
                                val = sst[static_cast<size_t>(idx)];
                            } else {
                                res.errors.add("第" + std::to_string(cur_row_no) +
                                               "行: XLSX 共享字符串索引越界或无效(" + raw_v + ")");
                            }
                        } else {
                            val = raw_v;
                        }
                    }
                }
            }
            std::string trimmed_val = trim(val);
            if (!trimmed_val.empty()) {
                if (col < 0 || col >= kMaxSheetCols) {
                    res.errors.add("第" + std::to_string(cur_row_no) +
                                   "行: 单元格列索引超出解析上限(" + std::to_string(col + 1) + ")，已忽略");
                } else {
                    if (col >= static_cast<int>(row.size())) {
                        const size_t new_sz = static_cast<size_t>(col) + 1;
                        total_allocated_cells += (new_sz - row.size());
                        if (total_allocated_cells > kMaxSheetCells) {
                            throw std::runtime_error("XLSX 工作表单元格规模超出安全内存上限，拒绝解析");
                        }
                        row.resize(new_sz);
                    }
                    row[static_cast<size_t>(col)] = std::move(trimmed_val);
                }
            }
            cpos = ccl.end_pos;
        }
        bool any = false;
        for (const auto& cell : row) {
            if (!cell.empty()) { any = true; break; }
        }
        if (any) {
            res.rows.push_back(std::move(row));
            res.row_numbers.push_back(cur_row_no);
        }
        pos = rcl.end_pos;
    }
    return res;
}

struct ColumnMap {
    int id = -1;
    int x = -1;
    int y = -1;
    int z = -1;
    int design_z = -1;
    bool matched_named_xyz = false;
};

ColumnMap detect_columns(const std::vector<std::string>& header) {
    ColumnMap m;
    for (int i = 0; i < static_cast<int>(header.size()); ++i) {
        std::string h = to_lower_ascii(trim_sv(strip_utf8_bom_sv(header[static_cast<size_t>(i)])));
        if (m.id < 0 && (h == "点号" || h == "点名" || h == "id" || h == "pid" || h == "point" ||
                         h == "编号" || h == "name" || h == "point_id" || h == "桩号" || h == "序号" || h == "pt")) {
            m.id = i;
        } else if (m.x < 0 && (h == "x" || h == "x坐标" || h == "横坐标" || h == "东向" || h == "东坐标" ||
                               h == "easting" || h == "east" || h == "x(m)" || h == "x (m)" ||
                               h == "x(东坐标)" || h == "东坐标x(m)")) {
            m.x = i;
        } else if (m.y < 0 && (h == "y" || h == "y坐标" || h == "纵坐标" || h == "北向" || h == "北坐标" ||
                               h == "northing" || h == "north" || h == "y(m)" || h == "y (m)" ||
                               h == "y(北坐标)" || h == "北坐标y(m)")) {
            m.y = i;
        } else if (m.z < 0 && (h == "z" || h == "实测高程" || h == "实测高程(m)" || h == "原地面高程" ||
                               h == "高程" || h == "高程(m)" || h == "elevation" || h == "elev" ||
                               h == "height" || h == "h" || h == "z(m)" || h == "z (m)")) {
            m.z = i;
        } else if (m.design_z < 0 && (h == "设计高程" || h == "设计高程(m)" || h == "设计标高" ||
                                      h == "设计标高(m)" || h == "design_z" || h == "design_elev")) {
            m.design_z = i;
        }
    }
    m.matched_named_xyz = (m.x >= 0 || m.y >= 0 || m.z >= 0);
    std::vector<bool> used(header.size(), false);
    for (int idx : {m.id, m.x, m.y, m.z, m.design_z}) {
        if (idx >= 0 && idx < static_cast<int>(used.size())) used[static_cast<size_t>(idx)] = true;
    }
    std::vector<int> unused;
    for (int i = 0; i < static_cast<int>(header.size()); ++i) {
        if (!used[static_cast<size_t>(i)]) unused.push_back(i);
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

bool has_header_keyword(const std::vector<std::string>& fields) {
    std::string joined;
    for (const auto& f : fields) joined += to_lower_ascii(trim_sv(strip_utf8_bom_sv(f)));
    for (const char* kw : {
             "点号", "点名", "编号", "桩号", "实测", "高程", "标高", "坐标",
             "northing", "easting", "elevation", "design_z"}) {
        if (joined.find(kw) != std::string::npos) return true;
    }
    for (const auto& f : fields) {
        std::string h = to_lower_ascii(trim_sv(strip_utf8_bom_sv(f)));
        if (h == "id" || h == "pid" || h == "point" || h == "name" ||
            h == "x" || h == "y" || h == "z" || h == "h" ||
            h == "x(m)" || h == "y(m)" || h == "z(m)") {
            return true;
        }
    }
    return false;
}

bool looks_like_header(const std::vector<std::string>& fields) {
    if (fields.empty()) return false;
    double dummy = 0.0;
    // 优先判定数据行特征，避免 CASS 编码列含"高程点"/"编号"或 5 列尾列为备注文本时误判为表头
    if (fields.size() >= 5 && parse_double_strict(fields[2], dummy) &&
        parse_double_strict(fields[3], dummy) && parse_double_strict(fields[4], dummy)) {
        return false;
    }
    if (fields.size() >= 4 && parse_double_strict(fields[1], dummy) &&
        parse_double_strict(fields[2], dummy) && parse_double_strict(fields[3], dummy)) {
        return false;
    }
    if (fields.size() == 3 && parse_double_strict(fields[0], dummy) &&
        parse_double_strict(fields[1], dummy) && parse_double_strict(fields[2], dummy)) {
        return false;
    }
    if (has_header_keyword(fields)) return true;
    // 不含表头关键词但已有数值字段（如首行畸形数据 "P1,bad,200,50"）按数据行处理以准确上报跳行
    for (const auto& f : fields) {
        if (parse_double_strict(f, dummy)) return false;
    }
    return true;
}

bool looks_like_cass(const std::vector<std::string>& fields) {
    if (fields.size() < 5) return false;
    double d1 = 0.0, d2 = 0.0, d3 = 0.0, d4 = 0.0;
    if (!parse_double_strict(fields[2], d2) ||
        !parse_double_strict(fields[3], d3) ||
        !parse_double_strict(fields[4], d4)) {
        return false;
    }
    return !parse_double_strict(fields[1], d1);
}

ImportPointsResult parse_table_rows(
    const std::vector<std::vector<std::string>>& rows,
    const std::string& fmt,
    const std::vector<size_t>* source_lines = nullptr,
    FormatErrorLog* prior_errors = nullptr,
    bool prefer_cass_fallback = false) {
    if (rows.empty()) throw std::runtime_error("数据表为空");

    auto line_of = [&](size_t r) -> size_t {
        if (source_lines && r < source_lines->size() && (*source_lines)[r] > 0) {
            return (*source_lines)[r];
        }
        return r + 1;
    };

    auto count_non_empty = [](const std::vector<std::string>& r) -> size_t {
        size_t cnt = 0;
        for (const auto& cell : r) {
            if (!trim_sv(cell).empty()) ++cnt;
        }
        return cnt;
    };

    size_t header_row = 0;
    const size_t probe_lim = std::min<size_t>(rows.size(), 100);
    for (size_t r = 0; r < probe_lim; ++r) {
        if (count_non_empty(rows[r]) >= 3) {
            header_row = r;
            break;
        }
    }

    const auto& head = rows[header_row];
    const bool has_hdr = looks_like_header(head);
    const size_t start_r = header_row + (has_hdr ? 1 : 0);

    auto probe_sample_row = [&]() -> const std::vector<std::string>& {
        const size_t lim = std::min<size_t>(rows.size(), start_r + 16);
        double d0 = 0.0, d1 = 0.0, d2 = 0.0;
        for (size_t r = start_r; r < lim; ++r) {
            const auto& row = rows[r];
            if (looks_like_cass(row)) return row;
            if (row.size() >= 4 && parse_double_strict(row[1], d0) &&
                parse_double_strict(row[2], d1) && parse_double_strict(row[3], d2)) {
                return row;
            }
            if (row.size() == 3 && parse_double_strict(row[0], d0) &&
                parse_double_strict(row[1], d1) && parse_double_strict(row[2], d2)) {
                return row;
            }
        }
        return (start_r < rows.size()) ? rows[start_r] : head;
    };

    ColumnMap cmap;
    if (has_hdr) {
        cmap = detect_columns(head);
        if (!cmap.matched_named_xyz && start_r < rows.size()) {
            const auto& sample = probe_sample_row();
            if (prefer_cass_fallback || looks_like_cass(sample)) {
                if (sample.size() >= 5) {
                    cmap = ColumnMap{0, 2, 3, 4, -1, false};
                }
            }
        }
    } else {
        const auto& sample = probe_sample_row();
        if (looks_like_cass(sample)) {
            cmap = ColumnMap{0, 2, 3, 4, -1, false};
        } else if (sample.size() >= 4) {
            cmap = ColumnMap{0, 1, 2, 3, -1, false};
        } else if (sample.size() == 3) {
            cmap = ColumnMap{-1, 0, 1, 2, -1, false};
        }
    }
    if (cmap.x < 0 || cmap.y < 0 || cmap.z < 0) {
        throw std::runtime_error("文件列数不足，至少需要 X、Y、高程 3 列");
    }

    ImportPointsResult out;
    out.detected_format = fmt;
    FormatErrorLog err_log;
    if (prior_errors) {
        err_log = std::move(*prior_errors);
    }
    for (size_t r = 0; r < header_row; ++r) {
        err_log.add("第" + std::to_string(line_of(r)) + "行: 前置说明或列数不足，已跳过");
    }
    out.points.reserve(rows.size() > start_r ? (rows.size() - start_r) : 0);
    for (size_t r = start_r; r < rows.size(); ++r) {
        const auto& row = rows[r];
        const size_t src_line = line_of(r);
        auto get = [&](int col) -> std::string_view {
            if (col >= 0 && static_cast<size_t>(col) < row.size()) {
                return row[static_cast<size_t>(col)];
            }
            return {};
        };
        double x = 0.0, y = 0.0, z = 0.0;
        if (!parse_double_strict(get(cmap.x), x) ||
            !parse_double_strict(get(cmap.y), y) ||
            !parse_double_strict(get(cmap.z), z)) {
            err_log.add("第" + std::to_string(src_line) + "行: 坐标或高程为空或无法解析，已跳过");
            continue;
        }
        if (!is_safe_coord(x) || !is_safe_coord(y) || !is_safe_coord(z)) {
            err_log.add("第" + std::to_string(src_line) + "行: 坐标或高程超出工程安全量级(|v|>1e12)，已跳过");
            continue;
        }
        std::string pid(trim_sv(get(cmap.id)));
        if (pid.empty()) pid = "P" + std::to_string(src_line);

        double dz = 0.0;
        bool has_dz = false;
        const std::string_view dzs = trim_sv(get(cmap.design_z));
        if (!dzs.empty()) {
            if (parse_double_strict(dzs, dz) && is_safe_coord(dz)) {
                has_dz = true;
            } else {
                err_log.add("第" + std::to_string(src_line) + "行: 设计高程无法解析或超出范围，已忽略该点设计高程");
            }
        }
        out.points.push_back(SurveyPoint{std::move(pid), x, y, z, dz, has_dz ? (z - dz) : 0.0, has_dz});
    }
    if (out.points.empty()) {
        throw std::runtime_error("没有解析到有效测量点");
    }
    auto val = validate_points(out.points);
    err_log.finalize_into(val.format_errors);
    out.issues = std::move(val);
    return out;
}

ImportPointsResult import_xlsx_bytes(const std::vector<std::uint8_t>& bytes) {
    if (bytes.empty()) {
        throw std::runtime_error("无效的 .xlsx 压缩包结构");
    }
    MzZipReaderGuard zip;
    if (!zip.init_mem(bytes.data(), bytes.size())) {
        throw std::runtime_error("无效的 .xlsx 压缩包结构");
    }
    auto extract_entry_idx = [&](int fidx, const char* label) -> std::string {
        if (fidx < 0) return {};
        mz_zip_archive_file_stat st{};
        if (!mz_zip_reader_file_stat(zip.get(), static_cast<mz_uint>(fidx), &st)) {
            throw std::runtime_error(std::string("读取 XLSX 内部目录信息失败: ") + label);
        }
        constexpr mz_uint64 kMaxXmlBytes = 256ULL * 1024 * 1024;
        if (st.m_uncomp_size > kMaxXmlBytes) {
            throw std::runtime_error("XLSX 内部 XML 超出安全解压上限(256MB)");
        }
        size_t sz = 0;
        UniqueMzBuf ptr(mz_zip_reader_extract_to_heap(zip.get(), static_cast<mz_uint>(fidx), &sz, 0));
        if (!ptr) {
            throw std::runtime_error(std::string("XLSX 内部 XML 解压或 CRC 校验失败: ") + label);
        }
        if (static_cast<mz_uint64>(sz) > kMaxXmlBytes) {
            throw std::runtime_error("XLSX 内部 XML 超出安全解压上限(256MB)");
        }
        return std::string(static_cast<const char*>(ptr.get()), sz);
    };
    auto extract_str = [&](const char* name) -> std::string {
        int fidx = mz_zip_reader_locate_file(zip.get(), name, nullptr, 0);
        if (fidx < 0) return {};
        return extract_entry_idx(fidx, name);
    };

    const mz_uint nf = mz_zip_reader_get_num_files(zip.get());
    std::vector<std::string> sst;
    std::string sst_xml = extract_str("xl/sharedStrings.xml");
    if (sst_xml.empty()) {
        for (mz_uint i = 0; i < nf; ++i) {
            mz_zip_archive_file_stat st{};
            if (mz_zip_reader_file_stat(zip.get(), i, &st)) {
                if (to_lower_ascii(st.m_filename) == "xl/sharedstrings.xml") {
                    sst_xml = extract_entry_idx(static_cast<int>(i), st.m_filename);
                    break;
                }
            }
        }
    }
    if (!sst_xml.empty()) sst = parse_shared_strings(sst_xml);

    std::string sheet_xml = extract_str("xl/worksheets/sheet1.xml");
    if (sheet_xml.empty()) {
        for (mz_uint i = 0; i < nf; ++i) {
            mz_zip_archive_file_stat st{};
            if (mz_zip_reader_file_stat(zip.get(), i, &st)) {
                const std::string fl = to_lower_ascii(st.m_filename);
                if (fl.rfind("xl/worksheets/", 0) == 0 &&
                    fl.find("_rels") == std::string::npos &&
                    fl.size() > 4 && fl.substr(fl.size() - 4) == ".xml") {
                    sheet_xml = extract_entry_idx(static_cast<int>(i), st.m_filename);
                    break;
                }
            }
        }
    }

    if (sheet_xml.empty()) {
        throw std::runtime_error(".xlsx 中未找到工作表 XML");
    }
    auto parsed = parse_sheet_rows(sheet_xml, sst);
    return parse_table_rows(parsed.rows, "Excel (.xlsx)", &parsed.row_numbers, &parsed.errors);
}

struct DxfPolyline {
    std::string layer;
    bool closed = false;
    std::vector<SurveyPoint> pts;
};

template <typename Fn>
void for_each_line_sv(std::string_view text, Fn&& fn) {
    size_t pos = 0;
    size_t line_no = 0;
    const size_t n = text.size();
    while (pos < n) {
        ++line_no;
        size_t nl = text.find('\n', pos);
        if (nl == std::string_view::npos) {
            fn(line_no, text.substr(pos));
            break;
        }
        fn(line_no, text.substr(pos, nl - pos));
        pos = nl + 1;
    }
}

std::vector<DxfPolyline> parse_dxf_polylines(std::string_view text) {
    std::vector<std::pair<int, std::string>> pairs;
    pairs.reserve(std::min<size_t>(text.size() / 12 + 16, 4000000ULL));
    size_t pos = 0;
    const size_t n = text.size();
    auto next_line = [&](std::string_view& out_sv) -> bool {
        if (pos >= n) return false;
        const size_t nl = text.find('\n', pos);
        if (nl == std::string_view::npos) {
            out_sv = text.substr(pos);
            pos = n;
        } else {
            out_sv = text.substr(pos, nl - pos);
            pos = nl + 1;
        }
        return true;
    };

    std::string_view code_line, val_line;
    while (next_line(code_line)) {
        int code = 0;
        if (!parse_int_strict(code_line, code)) {
            continue; // 跳过空行或非法前缀行，避免吞掉下一行的组码导致整文件错位
        }
        if (!next_line(val_line)) break;
        pairs.emplace_back(code, trim(strip_utf8_bom_sv(val_line)));
    }

    auto ieq = [](const std::string& s, const char* lower_lit) {
        return to_lower_ascii(s) == lower_lit;
    };

    std::vector<DxfPolyline> out;
    size_t i = 0;
    bool in_blocks_section = false;
    while (i < pairs.size()) {
        if (pairs[i].first == 0 && ieq(pairs[i].second, "section")) {
            if (i + 1 < pairs.size() && pairs[i + 1].first == 2 && ieq(pairs[i + 1].second, "blocks")) {
                in_blocks_section = true;
                i += 2;
                continue;
            }
            ++i;
            continue;
        }
        if (pairs[i].first == 0 && ieq(pairs[i].second, "endsec")) {
            in_blocks_section = false;
            ++i;
            continue;
        }
        if (in_blocks_section) {
            ++i;
            continue;
        }
        if (pairs[i].first == 0 && ieq(pairs[i].second, "lwpolyline")) {
            DxfPolyline poly;
            double cur_x = 0.0, cur_y = 0.0, cur_elev = 0.0;
            bool has_x = false, has_y = false;
            ++i;
            while (i < pairs.size() && pairs[i].first != 0) {
                int c = pairs[i].first;
                const std::string& v = pairs[i].second;
                if (c == 8) poly.layer = v;
                else if (c == 70) {
                    int flags = 0;
                    if (parse_int_strict(v, flags)) poly.closed = (flags & 1) != 0;
                } else if (c == 38) {
                    double cand_e = 0.0;
                    if (parse_double_strict(v, cand_e) && is_safe_coord(cand_e)) {
                        cur_elev = cand_e;
                    }
                } else if (c == 10) {
                    if (has_x && has_y) {
                        poly.pts.push_back(SurveyPoint{"", cur_x, cur_y, cur_elev});
                    }
                    double cand_x = 0.0;
                    has_x = parse_double_strict(v, cand_x) && is_safe_coord(cand_x);
                    if (has_x) cur_x = cand_x;
                    has_y = false;
                } else if (c == 20) {
                    double cand_y = 0.0;
                    has_y = parse_double_strict(v, cand_y) && is_safe_coord(cand_y);
                    if (has_y) cur_y = cand_y;
                }
                ++i;
            }
            if (has_x && has_y) {
                poly.pts.push_back(SurveyPoint{"", cur_x, cur_y, cur_elev});
            }
            // LWPOLYLINE 组码 38 适用于整条多段线所有顶点
            for (auto& pt : poly.pts) pt.z = cur_elev;
            if (poly.pts.size() >= 2) out.push_back(std::move(poly));
            continue;
        }
        if (pairs[i].first == 0 && ieq(pairs[i].second, "polyline")) {
            DxfPolyline poly;
            double poly_elev = 0.0;
            ++i;
            while (i < pairs.size() && pairs[i].first != 0) {
                if (pairs[i].first == 8) poly.layer = pairs[i].second;
                else if (pairs[i].first == 30) {
                    double cand_e = 0.0;
                    if (parse_double_strict(pairs[i].second, cand_e) && is_safe_coord(cand_e)) {
                        poly_elev = cand_e;
                    }
                } else if (pairs[i].first == 70) {
                    int flags = 0;
                    if (parse_int_strict(pairs[i].second, flags)) poly.closed = (flags & 1) != 0;
                }
                ++i;
            }
            while (i < pairs.size()) {
                if (pairs[i].first == 0 && ieq(pairs[i].second, "seqend")) {
                    ++i;
                    break;
                }
                if (pairs[i].first == 0 && ieq(pairs[i].second, "vertex")) {
                    double vx = 0.0, vy = 0.0, vz = poly_elev;
                    bool hx = false, hy = false;
                    int vflags = 0;
                    ++i;
                    while (i < pairs.size() && pairs[i].first != 0) {
                        int c = pairs[i].first;
                        if (c == 10) {
                            double cand = 0.0;
                            hx = parse_double_strict(pairs[i].second, cand) && is_safe_coord(cand);
                            if (hx) vx = cand;
                        } else if (c == 20) {
                            double cand = 0.0;
                            hy = parse_double_strict(pairs[i].second, cand) && is_safe_coord(cand);
                            if (hy) vy = cand;
                        } else if (c == 30) {
                            double cand = 0.0;
                            if (parse_double_strict(pairs[i].second, cand) && is_safe_coord(cand)) {
                                vz = cand;
                            }
                        } else if (c == 70) {
                            parse_int_strict(pairs[i].second, vflags);
                        }
                        ++i;
                    }
                    // 忽略 Polyface Mesh 面索引记录（flag bit 128 置位且 bit 64 未置位），避免注入 (0,0,0) 假顶点
                    const bool is_polyface_face_record = ((vflags & 128) != 0 && (vflags & 64) == 0);
                    if (!is_polyface_face_record && hx && hy) {
                        poly.pts.push_back(SurveyPoint{"", vx, vy, vz});
                    }
                    continue;
                }
                if (pairs[i].first == 0) {
                    // 缺失 SEQEND 时遇到新图元立刻终止，避免吞并后续实体
                    break;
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

std::string fmt_fixed_safe(double v, int prec) {
    prec = std::clamp(prec, 0, 12);
    if (!std::isfinite(v) || v == 0.0) v = 0.0;
    auto normalize = [](std::string s) -> std::string {
        for (char& ch : s) {
            if (ch == ',') ch = '.';
        }
        if (s.size() >= 2 && s[0] == '-') {
            bool all_zero = true;
            for (size_t i = 1; i < s.size(); ++i) {
                if (s[i] != '0' && s[i] != '.') {
                    all_zero = false;
                    break;
                }
            }
            if (all_zero) s.erase(0, 1);
        }
        return s;
    };
    char buf[128];
    int n = std::snprintf(buf, sizeof(buf), "%.*f", prec, v);
    if (n > 0 && static_cast<size_t>(n) < sizeof(buf)) {
        return normalize(std::string(buf, static_cast<size_t>(n)));
    }
    if (n > 0) {
        std::string dyn(static_cast<size_t>(n) + 1, '\0');
        int n2 = std::snprintf(dyn.data(), dyn.size(), "%.*f", prec, v);
        if (n2 > 0) {
            dyn.resize(static_cast<size_t>(std::min<int>(n2, n)));
            return normalize(std::move(dyn));
        }
    }
    std::ostringstream os;
    os << std::fixed << std::setprecision(prec) << v;
    return normalize(os.str());
}

std::string fmt1(double v) { return fmt_fixed_safe(v, 1); }
std::string fmt2(double v) { return fmt_fixed_safe(v, 2); }
std::string fmt3(double v) { return fmt_fixed_safe(v, 3); }

bool make_shifted_coord_key(double x, double y, double ox, double oy, double scale, CoordKey& out) {
    if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(ox) || !std::isfinite(oy)) {
        return false;
    }
    const double dx = (x - ox) * scale;
    const double dy = (y - oy) * scale;
    if (!std::isfinite(dx) || !std::isfinite(dy) || std::abs(dx) > 4e18 || std::abs(dy) > 4e18) {
        return false;
    }
    out = CoordKey{
        static_cast<long long>(std::llround(dx)),
        static_cast<long long>(std::llround(dy))
    };
    return true;
}

double shifted_abs_area(const std::vector<XY>& ring) {
    if (ring.size() < 3) return 0.0;
    const double ox = ring[0].x;
    const double oy = ring[0].y;
    double area2 = 0.0;
    for (size_t i = 0; i < ring.size(); ++i) {
        const auto& a = ring[i];
        const auto& b = ring[(i + 1) % ring.size()];
        area2 += (a.x - ox) * (b.y - oy) - (b.x - ox) * (a.y - oy);
    }
    return 0.5 * std::abs(area2);
}

template <typename U>
void append_thin_layer_html_cards(std::ostringstream& os, const U& u) {
    if constexpr (requires(const U& r) {
        r.analytical_false_fill_m3;
        r.analytical_expected_fill_m3;
        r.thin_layer_mean_depth_m;
        r.thin_layer_local_sigma_ratio;
        r.thin_layer_eta;
        r.thin_layer_safe;
    }) {
        const double h_bar = safe_num(u.thin_layer_mean_depth_m);
        const double false_fill = std::max(0.0, safe_num(u.analytical_false_fill_m3));
        const double exp_fill = std::max(0.0, safe_num(u.analytical_expected_fill_m3));
        const double eta = safe_num(u.thin_layer_eta);
        const double loc_ratio = safe_num(u.thin_layer_local_sigma_ratio);
        if (h_bar <= 0.0 && false_fill <= 0.0 && eta <= 0.0 && loc_ratio <= 0.0) {
            return;
        }
        const bool safe = u.thin_layer_safe;
        os << "<div class=\"grid\" style=\"margin-top:10px\">"
           << "<div class=\"card " << (safe ? "k-ok" : "k-warn") << "\"><div class=\"k\">薄层零线整流判别</div><div class=\"v\" style=\"font-size:16px;color:"
           << (safe ? "var(--ok)" : "var(--cut)") << "\">"
           << (safe ? "安全（线性传播有效）" : "预警（存在零线整流偏差）") << "</div></div>"
           << "<div class=\"card\"><div class=\"k\">平均高差厚度 h̄ / 信噪比 η</div><div class=\"v\" style=\"font-size:16px\">";
        if (h_bar >= 0.0005) {
            os << fmt3(h_bar) << " m";
        } else {
            os << "&lt; 0.001 m";
        }
        os << " / ";
        if (eta > 1e-6) {
            os << fmt2(eta);
        } else {
            os << "无噪声";
        }
        os << "</div></div>"
           << "<div class=\"card\"><div class=\"k\">局部面内噪声比 σ_loc/σ_eff</div><div class=\"v\" style=\"font-size:16px\">"
           << (loc_ratio > 1e-6 ? fmt3(loc_ratio) : std::string("—")) << "</div></div>"
           << "<div class=\"card " << (safe ? "" : "k-warn") << "\"><div class=\"k\">期望虚假填方 ΔV_rect / E[V_fill]</div><div class=\"v\" style=\"font-size:16px;color:"
           << (safe ? "var(--text)" : "var(--cut)") << "\">";
        if (false_fill >= 0.005) {
            os << "+" << fmt2(false_fill) << " m³";
        } else {
            os << "&lt; 0.01 m³";
        }
        os << " / ";
        if (exp_fill >= 0.005) {
            os << fmt2(exp_fill) << " m³";
        } else {
            os << "&lt; 0.01 m³";
        }
        os << "</div></div>"
           << "</div>";
    } else {
        (void)os;
        (void)u;
    }
}

} // namespace

ValidationIssues validate_points(const std::vector<SurveyPoint>& points) {
    ValidationIssues issues;
    if (points.empty()) {
        issues.format_errors.push_back("没有数据");
        return issues;
    }

    std::unordered_map<CoordKey, int, CoordKeyHash> coords_seen;
    std::unordered_map<std::string, int> ids_seen;
    coords_seen.reserve(points.size());
    ids_seen.reserve(points.size());

    double sx = 0.0, sy = 0.0, sz = 0.0;
    double ref_x = 0.0, ref_y = 0.0, ref_z = 0.0;
    bool has_ref = false;
    int valid_count = 0;
    auto coord_sane = [](const SurveyPoint& p) {
        return std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(p.z) &&
               std::abs(p.x) < 1e150 && std::abs(p.y) < 1e150 && std::abs(p.z) < 1e150;
    };
    for (const auto& p : points) {
        if (coord_sane(p)) {
            if (!has_ref) {
                ref_x = p.x;
                ref_y = p.y;
                ref_z = p.z;
                has_ref = true;
            }
            sx += (p.x - ref_x);
            sy += (p.y - ref_y);
            sz += (p.z - ref_z);
            ++valid_count;
        }
    }
    double mx = valid_count ? (ref_x + sx / valid_count) : 0.0;
    double my = valid_count ? (ref_y + sy / valid_count) : 0.0;
    double mz = valid_count ? (ref_z + sz / valid_count) : 0.0;
    double max_dx = 0.0, max_dy = 0.0, max_dz = 0.0;
    for (const auto& p : points) {
        if (coord_sane(p)) {
            max_dx = std::max(max_dx, std::abs(p.x - mx));
            max_dy = std::max(max_dy, std::abs(p.y - my));
            max_dz = std::max(max_dz, std::abs(p.z - mz));
        }
    }
    double vx = 0.0, vy = 0.0, vz = 0.0;
    for (const auto& p : points) {
        if (coord_sane(p)) {
            if (max_dx > 0.0) {
                const double r = (p.x - mx) / max_dx;
                vx += r * r;
            }
            if (max_dy > 0.0) {
                const double r = (p.y - my) / max_dy;
                vy += r * r;
            }
            if (max_dz > 0.0) {
                const double r = (p.z - mz) / max_dz;
                vz += r * r;
            }
        }
    }
    double stdx = (valid_count && max_dx > 0.0 && std::isfinite(vx)) ? (max_dx * std::sqrt(vx / valid_count)) : 0.0;
    double stdy = (valid_count && max_dy > 0.0 && std::isfinite(vy)) ? (max_dy * std::sqrt(vy / valid_count)) : 0.0;
    double stdz = (valid_count && max_dz > 0.0 && std::isfinite(vz)) ? (max_dz * std::sqrt(vz / valid_count)) : 0.0;

    for (size_t i = 0; i < points.size(); ++i) {
        const auto& pt = points[i];
        if (!coord_sane(pt)) {
            issues.missing_values.push_back("第" + std::to_string(i + 1) + "行: 坐标或高程缺失");
            continue;
        }
        if (std::abs(pt.x) > kMaxSafeCoord || std::abs(pt.y) > kMaxSafeCoord) {
            issues.coord_outliers.push_back("第" + std::to_string(i + 1) + "行 平面坐标超出工程安全上限(|coord|>1e12)");
        }
        if (std::abs(pt.z) > kMaxSafeCoord) {
            issues.elevation_outliers.push_back("第" + std::to_string(i + 1) + "行 高程超出工程安全上限(|z|>1e12)");
        }
        CoordKey key{0, 0};
        if (make_shifted_coord_key(pt.x, pt.y, ref_x, ref_y, 1000.0, key)) {
            auto [cit, inserted] = coords_seen.emplace(key, static_cast<int>(i));
            if (!inserted) {
                issues.duplicate_coords.push_back(
                    "第" + std::to_string(i + 1) + "行与第" + std::to_string(cit->second + 1) + "行坐标重复");
            }
        }
        auto [iit, id_inserted] = ids_seen.emplace(pt.id, static_cast<int>(i));
        if (!id_inserted) {
            issues.duplicate_ids.push_back("第" + std::to_string(i + 1) + "行点号重复: " + pt.id);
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
    if ((bytes[104] & 0xC0U) != 0) {
        throw std::runtime_error("检测到 LAZ 压缩点云格式，当前仅支持未压缩 LAS 1.0~1.4，请先解压为 .las 后导入");
    }
    const std::uint8_t pt_fmt = static_cast<std::uint8_t>(bytes[104] & 0x3FU);
    if (pt_fmt > 10) {
        throw std::runtime_error("不支持的 LAS 点记录格式编号: F" + std::to_string(pt_fmt));
    }
    const std::uint16_t rec_len = u16(105);
    std::uint64_t pt_count = u32(107);
    if ((ver_major > 1 || (ver_major == 1 && ver_minor >= 4)) &&
        header_sz >= 375 && bytes.size() >= 255) {
        const std::uint64_t ext_count = u64(247);
        if (ext_count > 0 || pt_count == 0) {
            pt_count = ext_count;
        }
    }

    const std::uint16_t min_rec_len = (pt_fmt >= 6) ? 17 : 16;
    if (header_sz < 227 || static_cast<size_t>(header_sz) > bytes.size() ||
        pt_offset < header_sz || static_cast<size_t>(pt_offset) >= bytes.size() ||
        rec_len < min_rec_len || pt_count == 0) {
        throw std::runtime_error("LAS 点云记录为空或偏移异常");
    }

    const double sx = f64(131), sy = f64(139), sz = f64(147);
    const double ox = f64(155), oy = f64(163), oz = f64(171);
    if (!std::isfinite(sx) || !std::isfinite(sy) || !std::isfinite(sz) ||
        !std::isfinite(ox) || !std::isfinite(oy) || !std::isfinite(oz) ||
        sx <= 0.0 || sy <= 0.0 || sz <= 0.0) {
        throw std::runtime_error("LAS 文件坐标比例或偏移参数异常");
    }

    const std::uint64_t avail = static_cast<std::uint64_t>(bytes.size() - pt_offset) / rec_len;
    const std::uint64_t total = std::min(pt_count, avail);
    if (total == 0) {
        throw std::runtime_error("LAS 文件字节长度不足");
    }

    FormatErrorLog las_errors;
    if (pt_count > avail) {
        las_errors.add("LAS 文件疑似截断：头部声明 " + std::to_string(pt_count) +
                       " 点，实际完整记录仅 " + std::to_string(avail) + " 点");
    }

    auto read_cls = [&](size_t pos) -> std::uint8_t {
        if (pt_fmt <= 5) {
            return static_cast<std::uint8_t>(bytes[pos + 15] & 0x1FU);
        }
        return bytes[pos + 16];
    };

    const std::uint64_t cap = (max_points > 0) ? static_cast<std::uint64_t>(max_points) : total;
    std::uint64_t stride = 1;
    std::uint64_t reserve_n = std::min(total, cap);
    if (ground_only && total > cap) {
        // 先快速扫描地面点总数，按地面点序号均匀抽稀，避免固定步长因相位错位漏采地面点
        std::uint64_t ground_total = 0;
        for (std::uint64_t i = 0; i < total; ++i) {
            const size_t pos = static_cast<size_t>(static_cast<std::uint64_t>(pt_offset) +
                                                   i * static_cast<std::uint64_t>(rec_len));
            if (read_cls(pos) == 2) ++ground_total;
        }
        if (ground_total == 0) {
            throw std::runtime_error("LAS 中未找到分类=2 的地面点");
        }
        stride = std::max<std::uint64_t>(1, (ground_total + cap - 1) / cap);
        reserve_n = std::min(ground_total, cap);
    } else if (!ground_only) {
        stride = std::max<std::uint64_t>(1, (total + cap - 1) / cap);
    }

    ImportPointsResult out;
    out.detected_format = "LAS " + std::to_string(ver_major) + "." + std::to_string(ver_minor) +
                          " (F" + std::to_string(pt_fmt) + (ground_only ? " 地面点" : "") + ")";
    out.points.reserve(static_cast<size_t>(reserve_n));

    std::uint64_t skipped_invalid = 0;
    std::uint64_t ground_seen = 0;
    const std::uint64_t loop_step = ground_only ? 1ULL : stride;
    for (std::uint64_t i = 0; i < total; i += loop_step) {
        const std::uint64_t pos64 = static_cast<std::uint64_t>(pt_offset) + i * static_cast<std::uint64_t>(rec_len);
        if (pos64 + static_cast<std::uint64_t>(rec_len) > static_cast<std::uint64_t>(bytes.size())) break;
        const size_t pos = static_cast<size_t>(pos64);
        if (ground_only) {
            if (read_cls(pos) != 2) continue;
            const std::uint64_t g_idx = ground_seen++;
            if ((g_idx % stride) != 0) continue;
        }

        double x = static_cast<double>(i32(pos)) * sx + ox;
        double y = static_cast<double>(i32(pos + 4)) * sy + oy;
        double z = static_cast<double>(i32(pos + 8)) * sz + oz;
        if (!is_safe_coord(x) || !is_safe_coord(y) || !is_safe_coord(z)) {
            ++skipped_invalid;
            continue;
        }

        SurveyPoint sp;
        sp.id = "L" + std::to_string(out.points.size() + 1);
        sp.x = x;
        sp.y = y;
        sp.z = z;
        out.points.push_back(std::move(sp));
    }

    if (skipped_invalid > 0) {
        las_errors.add("LAS 跳过 " + std::to_string(skipped_invalid) + " 条非有限或超大坐标点记录");
    }
    if (out.points.empty()) {
        throw std::runtime_error(ground_only ? "LAS 中未找到分类=2 的地面点" : "LAS 未解析出有效测点");
    }
    out.issues = validate_points(out.points);
    las_errors.finalize_into(out.issues.format_errors);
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
    struct SourceLine {
        size_t line_no = 0;
        std::string_view view;
    };
    std::vector<SourceLine> lines;
    lines.reserve(text.size() / 32 + 16);
    for_each_line_sv(text, [&](size_t line_no, std::string_view raw) {
        std::string_view line = trim_sv(strip_utf8_bom_sv(trim_sv(raw)));
        if (line.empty()) return;
        if (line[0] == '#' || line[0] == '*' || line.rfind("//", 0) == 0) return;
        if (line.size() == 5 || line.size() == 3) {
            std::string up = to_lower_ascii(line);
            if (up == "begin" || up == "end") return;
        }
        lines.push_back(SourceLine{line_no, line});
    });
    if (lines.empty()) throw std::runtime_error("文件为空");

    size_t first_idx = 0;
    const size_t probe_lim = std::min<size_t>(lines.size(), 100);
    for (size_t i = 0; i < probe_lim; ++i) {
        auto f = split_line_fields(lines[i].view);
        size_t non_empty = 0;
        for (const auto& cell : f) {
            if (!trim_sv(cell).empty()) ++non_empty;
        }
        if (non_empty >= 3) {
            first_idx = i;
            break;
        }
    }

    auto first = split_line_fields(lines[first_idx].view);
    const bool has_header = looks_like_header(first);
    const size_t start_row = first_idx + (has_header ? 1 : 0);
    if (start_row >= lines.size()) throw std::runtime_error("文件没有有效数据行");

    if (has_header) {
        std::vector<std::vector<std::string>> rows;
        std::vector<size_t> row_lines;
        rows.reserve(lines.size() - first_idx);
        row_lines.reserve(lines.size() - first_idx);
        rows.push_back(std::move(first));
        row_lines.push_back(lines[first_idx].line_no);
        for (size_t i = start_row; i < lines.size(); ++i) {
            rows.push_back(split_line_fields(lines[i].view));
            row_lines.push_back(lines[i].line_no);
        }
        FormatErrorLog lead_errors;
        for (size_t i = 0; i < first_idx; ++i) {
            lead_errors.add("第" + std::to_string(lines[i].line_no) + "行: 前置说明或列数不足，已跳过");
        }
        const std::string fmt_name = (ext == ".dat")
            ? "南方CASS (.dat)"
            : (ext == ".csv" ? "CSV 表格" : "文本表格");
        return parse_table_rows(rows, fmt_name, &row_lines, &lead_errors, ext == ".dat");
    }

    // 无表头分支：向前探测前 16 行确定是否为 CASS 格式（防止首行畸形干扰格式判定）
    bool detected_cass = (ext == ".dat");
    if (!detected_cass) {
        const size_t cass_probe = std::min<size_t>(lines.size(), start_row + 16);
        for (size_t i = start_row; i < cass_probe; ++i) {
            auto sf = split_line_fields(lines[i].view);
            while (!sf.empty() && sf.back().empty()) sf.pop_back();
            if (looks_like_cass(sf)) {
                detected_cass = true;
                break;
            }
            double d0 = 0.0, d1 = 0.0, d2 = 0.0;
            if ((sf.size() >= 4 && parse_double_strict(sf[1], d0) &&
                 parse_double_strict(sf[2], d1) && parse_double_strict(sf[3], d2)) ||
                (sf.size() == 3 && parse_double_strict(sf[0], d0) &&
                 parse_double_strict(sf[1], d1) && parse_double_strict(sf[2], d2))) {
                break;
            }
        }
    }

    ImportPointsResult out;
    out.detected_format = detected_cass ? "南方CASS (.dat)" : "纯文本坐标";
    out.points.reserve(lines.size() - start_row);
    FormatErrorLog err_log;
    for (size_t i = 0; i < first_idx; ++i) {
        err_log.add("第" + std::to_string(lines[i].line_no) + "行: 前置说明或列数不足，已跳过");
    }
    for (size_t i = start_row; i < lines.size(); ++i) {
        const size_t src_line = lines[i].line_no;
        auto f = split_line_fields(lines[i].view);
        while (!f.empty() && f.back().empty()) f.pop_back();
        double x = 0.0, y = 0.0, z = 0.0;
        std::string pid;
        bool ok = false;
        if (detected_cass) {
            if (f.size() >= 5 && parse_double_strict(f[2], x) &&
                parse_double_strict(f[3], y) && parse_double_strict(f[4], z)) {
                pid = f[0].empty() ? ("P" + std::to_string(src_line)) : f[0];
                ok = true;
            } else if (f.size() == 4 && parse_double_strict(f[1], x) &&
                       parse_double_strict(f[2], y) && parse_double_strict(f[3], z)) {
                pid = f[0].empty() ? ("P" + std::to_string(src_line)) : f[0];
                ok = true;
            } else if (f.size() == 3 && parse_double_strict(f[0], x) &&
                       parse_double_strict(f[1], y) && parse_double_strict(f[2], z)) {
                pid = "P" + std::to_string(src_line);
                ok = true;
            }
        } else {
            if (f.size() >= 4 && parse_double_strict(f[1], x) &&
                parse_double_strict(f[2], y) && parse_double_strict(f[3], z)) {
                pid = f[0].empty() ? ("P" + std::to_string(src_line)) : f[0];
                ok = true;
            } else if (f.size() == 3 && parse_double_strict(f[0], x) &&
                       parse_double_strict(f[1], y) && parse_double_strict(f[2], z)) {
                pid = "P" + std::to_string(src_line);
                ok = true;
            }
        }
        if (!ok) {
            err_log.add("第" + std::to_string(src_line) + "行: 无法解析坐标或高程，已跳过");
            continue;
        }
        if (!is_safe_coord(x) || !is_safe_coord(y) || !is_safe_coord(z)) {
            err_log.add("第" + std::to_string(src_line) + "行: 坐标或高程超出工程安全量级(|v|>1e12)，已跳过");
            continue;
        }
        out.points.push_back(SurveyPoint{std::move(pid), x, y, z});
    }
    if (out.points.empty()) throw std::runtime_error("没有可解析的测量点");
    auto val = validate_points(out.points);
    err_log.finalize_into(val.format_errors);
    out.issues = std::move(val);
    return out;
}

std::vector<XY> import_boundary_file(const std::string& utf8_path) {
    std::string ext = file_extension_lower(utf8_path);
    std::string text = decode_text_auto(read_file_bytes(utf8_path));
    auto clean_ring = [](const std::vector<XY>& raw_ring) {
        std::vector<XY> out;
        out.reserve(raw_ring.size());
        for (const auto& p : raw_ring) {
            if (!is_safe_coord(p.x) || !is_safe_coord(p.y)) continue;
            if (!out.empty() && std::hypot(out.back().x - p.x, out.back().y - p.y) <= 1e-9) {
                continue;
            }
            out.push_back(p);
        }
        while (out.size() >= 2 &&
               std::hypot(out.front().x - out.back().x, out.front().y - out.back().y) <= 1e-9) {
            out.pop_back();
        }
        return out;
    };

    if (ext == ".dxf") {
        auto polys = parse_dxf_polylines(text);
        if (polys.empty()) throw std::runtime_error("DXF 中未找到多段线 (LWPOLYLINE / POLYLINE)");
        std::vector<XY> best_ring;
        bool best_is_boundary = false;
        double best_area = -1.0;
        for (const auto& poly : polys) {
            std::vector<XY> raw_ring;
            raw_ring.reserve(poly.pts.size());
            for (const auto& p : poly.pts) raw_ring.push_back({p.x, p.y});
            std::vector<XY> ring = clean_ring(raw_ring);
            if (ring.size() < 3) continue;
            double area = shifted_abs_area(ring);
            if (!std::isfinite(area) || area <= 1e-12) continue;
            std::string llow = to_lower_ascii(poly.layer);
            bool is_boundary_layer = (llow.find("boundary") != std::string::npos ||
                                      poly.layer.find("边界") != std::string::npos ||
                                      poly.layer.find("红线") != std::string::npos ||
                                      llow.find("jzx") != std::string::npos);
            if (best_ring.empty() ||
                (is_boundary_layer && !best_is_boundary) ||
                (is_boundary_layer == best_is_boundary && area > best_area)) {
                best_is_boundary = is_boundary_layer;
                best_area = area;
                best_ring = std::move(ring);
            }
        }
        if (best_ring.size() < 3) throw std::runtime_error("选中的 DXF 多段线顶点数不足 3 个或面积退化");
        return best_ring;
    }

    std::vector<std::string_view> data_lines;
    for_each_line_sv(text, [&](size_t, std::string_view raw) {
        std::string_view line = trim_sv(strip_utf8_bom_sv(trim_sv(raw)));
        if (line.empty()) return;
        if (line[0] == '#' || line[0] == '*' || line.rfind("//", 0) == 0) return;
        data_lines.push_back(line);
    });

    int col_x = -1, col_y = -1;
    size_t start_i = 0;
    if (!data_lines.empty()) {
        auto first = split_line_fields(data_lines[0]);
        if (has_header_keyword(first)) {
            auto cmap = detect_columns(first);
            if (cmap.x >= 0 && cmap.y >= 0) {
                col_x = cmap.x;
                col_y = cmap.y;
                start_i = 1;
            }
        }
    }

    std::vector<XY> raw_boundary;
    raw_boundary.reserve(data_lines.size());
    for (size_t i = start_i; i < data_lines.size(); ++i) {
        auto f = split_line_fields(data_lines[i]);
        double x = 0.0, y = 0.0;
        if (col_x >= 0 && col_y >= 0) {
            if (static_cast<size_t>(col_x) < f.size() && static_cast<size_t>(col_y) < f.size() &&
                parse_double_strict(f[static_cast<size_t>(col_x)], x) &&
                parse_double_strict(f[static_cast<size_t>(col_y)], y) &&
                is_safe_coord(x) && is_safe_coord(y)) {
                raw_boundary.push_back({x, y});
            }
            continue;
        }
        if (f.size() >= 2 && parse_double_strict(f[0], x) && parse_double_strict(f[1], y) &&
            is_safe_coord(x) && is_safe_coord(y)) {
            raw_boundary.push_back({x, y});
        } else if (f.size() >= 3 && parse_double_strict(f[1], x) && parse_double_strict(f[2], y) &&
                   is_safe_coord(x) && is_safe_coord(y)) {
            raw_boundary.push_back({x, y});
        } else if (f.size() >= 4 && parse_double_strict(f[2], x) && parse_double_strict(f[3], y) &&
                   is_safe_coord(x) && is_safe_coord(y)) {
            raw_boundary.push_back({x, y});
        }
    }
    std::vector<XY> boundary = clean_ring(raw_boundary);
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

double json_double(const json& obj, const char* key, double def = 0.0) {
    auto it = obj.find(key);
    if (it == obj.end() || !it->is_number()) return def;
    double v = it->get<double>();
    return std::isfinite(v) ? v : def;
}

std::string json_string(const json& obj, const char* key, const std::string& def = "") {
    auto it = obj.find(key);
    if (it == obj.end() || !it->is_string()) return def;
    return it->get<std::string>();
}

bool json_bool(const json& obj, const char* key, bool def = false) {
    auto it = obj.find(key);
    if (it == obj.end() || !it->is_boolean()) return def;
    return it->get<bool>();
}

std::vector<SurveyPoint> points_from_json(const json& arr) {
    std::vector<SurveyPoint> pts;
    if (!arr.is_array()) return pts;
    pts.reserve(arr.size());
    for (const auto& row : arr) {
        if (!row.is_object()) continue;
        auto ix = row.find("x");
        auto iy = row.find("y");
        auto iz = row.find("z");
        if (ix == row.end() || iy == row.end() || iz == row.end() ||
            !ix->is_number() || !iy->is_number() || !iz->is_number()) {
            continue;
        }
        const double x = ix->get<double>();
        const double y = iy->get<double>();
        const double z = iz->get<double>();
        if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) {
            continue;
        }
        auto dz_it = row.find("design_z");
        bool has_dz_val = (dz_it != row.end() && dz_it->is_number() && std::isfinite(dz_it->get<double>()));
        double dz = has_dz_val ? dz_it->get<double>() : 0.0;
        bool has_dz = json_bool(row, "has_design_z", has_dz_val) && has_dz_val;
        pts.push_back(SurveyPoint{
            json_string(row, "id", "P"),
            x,
            y,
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
    if (trim(text).empty()) {
        throw std::runtime_error("工程文件为空: " + utf8_path);
    }
    json j = json::parse(text);
    if (!j.is_object()) {
        throw std::runtime_error("不是有效的 TIN 土方工程文件（根节点必须为 JSON 对象）");
    }
    if (j.contains("format") && !j["format"].is_null() &&
        (!j["format"].is_string() || j["format"].get<std::string>() != "tin-earthwork-project")) {
        throw std::runtime_error("不是有效的 TIN 土方工程文件");
    }
    ProjectData p;
    p.project_name = json_string(j, "project_name", "TIN土方计算项目");
    if (j.contains("points")) p.points = points_from_json(j["points"]);
    if (j.contains("compare_points")) p.compare_points = points_from_json(j["compare_points"]);
    p.compare_source = json_string(j, "compare_source", "");

    if (j.contains("boundary") && j["boundary"].is_array()) {
        for (const auto& pt : j["boundary"]) {
            if (pt.is_array() && pt.size() >= 2 && pt[0].is_number() && pt[1].is_number()) {
                double bx = pt[0].get<double>(), by = pt[1].get<double>();
                if (std::isfinite(bx) && std::isfinite(by)) {
                    p.boundary.push_back({bx, by});
                }
            }
        }
    }
    if (j.contains("holes") && j["holes"].is_array()) {
        for (const auto& ring : j["holes"]) {
            if (!ring.is_array()) continue;
            std::vector<XY> poly;
            for (const auto& pt : ring) {
                if (pt.is_array() && pt.size() >= 2 && pt[0].is_number() && pt[1].is_number()) {
                    double hx = pt[0].get<double>(), hy = pt[1].get<double>();
                    if (std::isfinite(hx) && std::isfinite(hy)) {
                        poly.push_back({hx, hy});
                    }
                }
            }
            if (poly.size() >= 3) p.holes.push_back(std::move(poly));
        }
    }
    if (j.contains("breaklines") && j["breaklines"].is_array()) {
        for (const auto& blj : j["breaklines"]) {
            if (!blj.is_object()) continue;
            Breakline bl;
            bl.name = json_string(blj, "name", "特征线");
            bl.closed = json_bool(blj, "closed", false);
            if (blj.contains("points") && blj["points"].is_array()) {
                for (const auto& pt : blj["points"]) {
                    if (pt.is_array() && pt.size() >= 3 &&
                        pt[0].is_number() && pt[1].is_number() && pt[2].is_number()) {
                        double px = pt[0].get<double>(), py = pt[1].get<double>(), pz = pt[2].get<double>();
                        if (std::isfinite(px) && std::isfinite(py) && std::isfinite(pz)) {
                            bl.points.push_back(SurveyPoint{"", px, py, pz});
                        }
                    }
                }
            }
            if (bl.points.size() >= 2) p.breaklines.push_back(std::move(bl));
        }
    }

    std::string mode = json_string(j, "design_mode", "flat");
    if (mode == "plane") p.settings.design_mode = DesignMode::Plane;
    else if (mode == "compare") p.settings.design_mode = DesignMode::Compare;
    else p.settings.design_mode = DesignMode::Flat;

    p.settings.design_elevation = json_double(j, "design_elevation", 0.0);
    if (j.contains("design_plane") && j["design_plane"].is_object()) {
        const auto& dp = j["design_plane"];
        p.settings.design_plane = PlaneDesign{
            json_double(dp, "x0", 0.0), json_double(dp, "y0", 0.0), json_double(dp, "h0", 0.0),
            json_double(dp, "slope_x", 0.0), json_double(dp, "slope_y", 0.0)
        };
    }
    p.settings.use_partition = json_bool(j, "use_partition", false);
    if (j.contains("partition") && j["partition"].is_object()) {
        for (auto it = j["partition"].begin(); it != j["partition"].end(); ++it) {
            if (it.value().is_number()) {
                double pv = it.value().get<double>();
                if (std::isfinite(pv)) {
                    p.settings.partition[it.key()] = pv;
                }
            }
        }
    }
    if (j.contains("grid_check") && j["grid_check"].is_object()) {
        const auto& gc = j["grid_check"];
        p.settings.grid_enabled = json_bool(gc, "enabled", false);
        double sp = json_double(gc, "spacing", p.settings.grid_spacing);
        if (sp > 0.0) p.settings.grid_spacing = sp;
    }
    if (j.contains("contours") && j["contours"].is_object()) {
        const auto& ct = j["contours"];
        p.settings.contours_enabled = json_bool(ct, "enabled", true);
        if (ct.contains("interval") && ct["interval"].is_number()) {
            double iv = ct["interval"].get<double>();
            if (std::isfinite(iv)) p.settings.contour_interval = iv;
        }
    }
    if (j.contains("max_edge_length") && j["max_edge_length"].is_number()) {
        double mel = j["max_edge_length"].get<double>();
        if (std::isfinite(mel)) p.settings.max_edge_length = mel;
    }
    if (j.contains("soil_factors") && j["soil_factors"].is_object()) {
        const auto& sf = j["soil_factors"];
        double loose = json_double(sf, "loose", 1.0);
        double compact = json_double(sf, "compact", 1.0);
        p.settings.soil_factors.loose = (loose > 0.0) ? loose : 1.0;
        p.settings.soil_factors.compact = (compact > 0.0) ? compact : 1.0;
    }
    return p;
}

void save_project_json(const std::string& utf8_path, const ProjectData& project) {
    std::string mode_str = "flat";
    if (project.settings.design_mode == DesignMode::Plane) mode_str = "plane";
    else if (project.settings.design_mode == DesignMode::Compare) mode_str = "compare";

    // 全流式写盘，避免 50 万点工程构造百万级 nlohmann::json DOM 节点造成内存峰值飙升
    BufferedFileWriter w(utf8_path, false);
    auto write_points_arr = [&](const std::vector<SurveyPoint>& pts) {
        if (pts.empty()) {
            w.write("[]");
            return;
        }
        w.write("[\n");
        for (size_t i = 0; i < pts.size(); ++i) {
            const auto& p = pts[i];
            if (i > 0) w.write(",\n");
            w.write("    {\"id\": ");
            w.append_json_string(p.id);
            w.write(", \"x\": ");
            w.append_json_double(p.x);
            w.write(", \"y\": ");
            w.append_json_double(p.y);
            w.write(", \"z\": ");
            w.append_json_double(p.z);
            w.write(", \"design_z\": ");
            w.append_json_double(p.design_z);
            w.write(", \"has_design_z\": ");
            w.write(p.has_design_z ? "true" : "false");
            w.put('}');
        }
        w.write("\n  ]");
    };

    w.write("{\n"
            "  \"format\": \"tin-earthwork-project\",\n"
            "  \"format_version\": 3,\n"
            "  \"app_version\": ");
    w.append_json_string(TIN_CASS_APP_VERSION_STR);
    w.write(",\n  \"project_name\": ");
    w.append_json_string(project.project_name);
    w.write(",\n  \"design_mode\": ");
    w.append_json_string(mode_str);
    w.write(",\n  \"design_elevation\": ");
    w.append_json_double(project.settings.design_elevation);
    w.write(",\n  \"design_plane\": {\n"
            "    \"x0\": "); w.append_json_double(project.settings.design_plane.x0);
    w.write(",\n    \"y0\": "); w.append_json_double(project.settings.design_plane.y0);
    w.write(",\n    \"h0\": "); w.append_json_double(project.settings.design_plane.h0);
    w.write(",\n    \"slope_x\": "); w.append_json_double(project.settings.design_plane.slope_x);
    w.write(",\n    \"slope_y\": "); w.append_json_double(project.settings.design_plane.slope_y);
    w.write("\n  },\n  \"use_partition\": ");
    w.write(project.settings.use_partition ? "true" : "false");
    w.write(",\n  \"partition\": {");
    if (!project.settings.partition.empty()) {
        w.put('\n');
        bool first_kv = true;
        for (const auto& kv : project.settings.partition) {
            if (!first_kv) w.write(",\n");
            first_kv = false;
            w.write("    ");
            w.append_json_string(kv.first);
            w.write(": ");
            w.append_json_double(kv.second);
        }
        w.write("\n  }");
    } else {
        w.put('}');
    }
    w.write(",\n  \"grid_check\": {\"enabled\": ");
    w.write(project.settings.grid_enabled ? "true" : "false");
    w.write(", \"spacing\": ");
    w.append_json_double(project.settings.grid_spacing);
    w.write("},\n  \"contours\": {\"enabled\": ");
    w.write(project.settings.contours_enabled ? "true" : "false");
    w.write(", \"interval\": ");
    if (std::isfinite(project.settings.contour_interval) && project.settings.contour_interval > 0.0) {
        w.append_json_double(project.settings.contour_interval);
    } else {
        w.write("null");
    }
    w.write("},\n  \"max_edge_length\": ");
    if (std::isfinite(project.settings.max_edge_length) && project.settings.max_edge_length > 0.0) {
        w.append_json_double(project.settings.max_edge_length);
    } else {
        w.write("null");
    }
    w.write(",\n  \"soil_factors\": {\"loose\": ");
    w.append_json_double(project.settings.soil_factors.loose);
    w.write(", \"compact\": ");
    w.append_json_double(project.settings.soil_factors.compact);
    w.write("},\n  \"compare_source\": ");
    w.append_json_string(project.compare_source);

    w.write(",\n  \"boundary\": [");
    for (size_t i = 0; i < project.boundary.size(); ++i) {
        if (i > 0) w.write(", ");
        w.put('[');
        w.append_json_double(project.boundary[i].x);
        w.write(", ");
        w.append_json_double(project.boundary[i].y);
        w.put(']');
    }
    w.write("],\n  \"holes\": [");
    for (size_t hi = 0; hi < project.holes.size(); ++hi) {
        if (hi > 0) w.write(", ");
        w.put('[');
        const auto& h = project.holes[hi];
        for (size_t k = 0; k < h.size(); ++k) {
            if (k > 0) w.write(", ");
            w.put('[');
            w.append_json_double(h[k].x);
            w.write(", ");
            w.append_json_double(h[k].y);
            w.put(']');
        }
        w.put(']');
    }
    w.write("],\n  \"breaklines\": [");
    for (size_t bi = 0; bi < project.breaklines.size(); ++bi) {
        const auto& bl = project.breaklines[bi];
        if (bi > 0) w.write(", ");
        w.write("{\"name\": ");
        w.append_json_string(bl.name);
        w.write(", \"closed\": ");
        w.write(bl.closed ? "true" : "false");
        w.write(", \"points\": [");
        for (size_t k = 0; k < bl.points.size(); ++k) {
            if (k > 0) w.write(", ");
            w.put('[');
            w.append_json_double(bl.points[k].x);
            w.write(", ");
            w.append_json_double(bl.points[k].y);
            w.write(", ");
            w.append_json_double(bl.points[k].z);
            w.put(']');
        }
        w.write("]}");
    }
    w.write("],\n  \"points\": ");
    write_points_arr(project.points);
    w.write(",\n  \"compare_points\": ");
    write_points_arr(project.compare_points);
    w.write("\n}\n");
    w.close();
}

void export_summary_csv(const CalculationResult& result, const std::string& utf8_path) {
    BufferedFileWriter w(utf8_path, true);
    w.write("项目,数值,单位,说明\n");
    w.write("编制单位,"); w.write(TIN_CASS_COMPANY_STR); w.write(",,"); w.write(TIN_CASS_EDITION_STR); w.put('\n');
    w.write("总挖方量,"); w.append_fixed(result.total_cut, 3); w.write(",m³,高于比较面部分\n");
    w.write("总填方量,"); w.append_fixed(result.total_fill, 3); w.write(",m³,低于比较面部分\n");
    w.write("挖填净值,"); w.append_fixed(result.net_volume, 3); w.write(",m³,正为净挖、负为净填\n");
    w.write("有效计算面积,"); w.append_fixed(result.computed_area, 3); w.write(",m²,参与计算的水平面积\n");
    if (std::isfinite(result.boundary_area) && result.boundary_area > 0.0) {
        w.write("计算边界面积,"); w.append_fixed(result.boundary_area, 3); w.write(",m²,已扣除挖空区\n");
    }
    if (std::isfinite(result.hole_area) && result.hole_area > 0.0) {
        w.write("挖空扣除面积,"); w.append_fixed(result.hole_area, 3);
        w.write(",m²,共 "); w.append_uint(static_cast<std::uint64_t>(result.holes.size())); w.write(" 处挖空岛屿\n");
    }
    if (!result.breakline_polylines.empty()) {
        w.write("约束特征线,"); w.append_uint(static_cast<std::uint64_t>(result.breakline_polylines.size()));
        w.write(",条,CDT 断坎/特征边严格保形\n");
    }
    w.write("三角形总数,"); w.append_int(result.triangle_count); w.write(",个,参与计算的 TIN 单元\n");
    w.write("混合挖填三角形,"); w.append_int(result.mixed_triangle_count); w.write(",个,按零填挖线精确分割\n");
    w.write("边界裁剪三角形,"); w.append_int(result.clipped_triangle_count); w.write(",个,按凹边界/挖空区精确裁剪\n");
    w.write("比较面,"); w.write(csv_escape_field(result.design_description, true)); w.write(",,\n");
    if (!result.soil_balance.factors.is_default()) {
        w.write("挖方松方量,"); w.append_fixed(result.soil_balance.cut_loose(), 3);
        w.write(",m³,Ks="); w.append_fixed(result.soil_balance.factors.loose, 3); w.put('\n');
        w.write("填方所需自然方,"); w.append_fixed(result.soil_balance.fill_natural(), 3);
        w.write(",m³,Ks'="); w.append_fixed(result.soil_balance.factors.compact, 3); w.put('\n');
    }
    if (result.grid_check.has_value()) {
        const auto& g = *result.grid_check;
        const std::string gsp = fmt2(g.spacing);
        w.write("方格网法挖方,"); w.append_fixed(g.total_cut, 3); w.write(",m³,边长 "); w.write(gsp); w.write(" m\n");
        w.write("方格网法填方,"); w.append_fixed(g.total_fill, 3); w.write(",m³,边长 "); w.write(gsp); w.write(" m\n");
        w.write("方格网法净方量,"); w.append_fixed(g.net_volume(), 3);
        w.write(",m³,与TIN法差 "); w.append_fixed(safe_num(g.net_volume()) - safe_num(result.net_volume), 3); w.write(" m³\n");
    }
    if (result.sections.has_value() && !result.sections->stations.empty()) {
        const auto& sec = *result.sections;
        const std::string_view method = sec.used_prismoidal ? "辛普森棱柱体法" : "平均断面法";
        w.write("横断面法挖方,"); w.append_fixed(sec.total_cut, 3);
        w.write(",m³,"); w.write(method); w.write(" 间距 "); w.append_fixed(sec.spacing, 2);
        w.write(" m ("); w.append_uint(static_cast<std::uint64_t>(sec.stations.size())); w.write("断面)\n");
        w.write("横断面法填方,"); w.append_fixed(sec.total_fill, 3); w.write(",m³,"); w.write(method); w.put('\n');
        w.write("横断面法净方量,"); w.append_fixed(sec.net_volume(), 3);
        w.write(",m³,与TIN法差 "); w.append_fixed(safe_num(sec.net_volume()) - safe_num(result.net_volume), 3); w.write(" m³\n");
    }
    w.close();
}

void export_detail_csv(const CalculationResult& result, const std::string& utf8_path) {
    BufferedFileWriter w(utf8_path, true);
    w.write("三角形编号,顶点1,顶点2,顶点3,边界内面积(m²),平均高差(m),挖方量(m³),填方量(m³),净体积(m³),类型\n");
    for (const auto& tri : result.triangles) {
        if (tri.is_boundary) continue;
        std::string kind = tri.is_mixed ? "混合" : (tri.volume >= 0.0 ? "挖方" : "填方");
        if (tri.is_clipped) kind += "(裁剪)";
        w.append_int(tri.id);
        w.put(',');
        w.write(csv_escape_field(tri.p0.id));
        w.put(',');
        w.write(csv_escape_field(tri.p1.id));
        w.put(',');
        w.write(csv_escape_field(tri.p2.id));
        w.put(',');
        w.append_fixed(tri.area, 3);
        w.put(',');
        w.append_fixed(tri.avg_delta_z, 3);
        w.put(',');
        w.append_fixed(tri.cut_volume, 3);
        w.put(',');
        w.append_fixed(tri.fill_volume, 3);
        w.put(',');
        w.append_fixed(tri.volume, 3);
        w.put(',');
        w.write(kind);
        w.put('\n');
    }
    w.close();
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
    os << "编制单位: " << TIN_CASS_COMPANY_STR << "\n";
    os << "计算引擎: " << TIN_CASS_EDITION_STR << "\n";
    os << "计算时间: " << tbuf << "\n";
    os << "测点总数: " << point_count << "\n";
    os << "参与计算三角形数: " << result.triangle_count
       << "（其中混合挖填 " << result.mixed_triangle_count
       << " 个，边界裁剪 " << result.clipped_triangle_count << " 个）\n";
    if (!result.breakline_polylines.empty() || !result.holes.empty()) {
        os << "约束要素: 特征线 " << result.breakline_polylines.size()
           << " 条，挖空岛屿 " << result.holes.size() << " 处\n";
    }
    os << "比较面说明: " << result.design_description << "\n";
    os << "有效计算面积: " << fmt3(result.computed_area) << " m²\n";
    if (std::isfinite(result.boundary_area) && result.boundary_area > 0.0) {
        os << "计算边界面积: " << fmt3(result.boundary_area) << " m²\n";
    }
    os << "\n【挖填方量汇总】\n";
    os << "总挖方量: " << fmt3(result.total_cut) << " m³\n";
    os << "总填方量: " << fmt3(result.total_fill) << " m³\n";
    os << "挖填净值: " << fmt3(result.net_volume) << " m³（"
       << (safe_num(result.net_volume) >= 0.0 ? "需外运土方" : "需外借土方") << "）\n";
    if (!result.soil_balance.factors.is_default()) {
        os << "挖方松方量: " << fmt3(result.soil_balance.cut_loose()) << " m³\n";
        os << "填方所需自然方: " << fmt3(result.soil_balance.fill_natural()) << " m³\n";
    }
    if (result.grid_check.has_value()) {
        const auto& g = *result.grid_check;
        os << "\n【方格网法校核】\n";
        os << "方格边长: " << fmt2(g.spacing) << " m（有效方格 " << g.cells.size() << " 个）\n";
        os << "方格网挖方: " << fmt3(g.total_cut) << " m³（差值 " << fmt3(safe_num(g.total_cut) - safe_num(result.total_cut)) << " m³）\n";
        os << "方格网填方: " << fmt3(g.total_fill) << " m³（差值 " << fmt3(safe_num(g.total_fill) - safe_num(result.total_fill)) << " m³）\n";
    }
    if (result.sections.has_value() && !result.sections->stations.empty()) {
        const auto& sec = *result.sections;
        os << "\n【平行横断面法复核】\n";
        os << "计算方法: " << (sec.used_prismoidal ? "辛普森棱柱体公式" : "平均断面公式")
           << "（间距 " << fmt2(sec.spacing) << " m，方位角 " << fmt1(sec.azimuth_deg)
           << "°，共 " << sec.stations.size() << " 条断面，总长 " << fmt3(sec.total_length) << " m）\n";
        os << "断面法挖方: " << fmt3(sec.total_cut) << " m³（差值 " << fmt3(safe_num(sec.total_cut) - safe_num(result.total_cut)) << " m³）\n";
        os << "断面法填方: " << fmt3(sec.total_fill) << " m³（差值 " << fmt3(safe_num(sec.total_fill) - safe_num(result.total_fill)) << " m³）\n";
        os << "断面法净方: " << fmt3(sec.net_volume()) << " m³（差值 " << fmt3(safe_num(sec.net_volume()) - safe_num(result.net_volume)) << " m³）\n";
    }
    if (!result.warnings.empty()) {
        os << "\n【工程提示】\n";
        for (const auto& w : result.warnings) os << "- " << w << "\n";
    }
    os << "\n============================================================\n";
    os << "落款单位: " << TIN_CASS_COMPANY_STR << "\n";
    write_utf8_text(utf8_path, os.str(), false);
}

void export_dxf_r12(const CalculationResult& result, const std::string& utf8_path) {
    BufferedFileWriter w(utf8_path, false);

    // 预统计工程三维范围与唯一高程点（用于 HEADER $EXTMIN/$EXTMAX、文字高度自适应及去重边）
    double xmin = std::numeric_limits<double>::infinity();
    double ymin = std::numeric_limits<double>::infinity();
    double zmin = std::numeric_limits<double>::infinity();
    double xmax = -std::numeric_limits<double>::infinity();
    double ymax = -std::numeric_limits<double>::infinity();
    double zmax = -std::numeric_limits<double>::infinity();
    auto grow3 = [&](double x, double y, double z) {
        if (!std::isfinite(x) || !std::isfinite(y)) return;
        xmin = std::min(xmin, x); xmax = std::max(xmax, x);
        ymin = std::min(ymin, y); ymax = std::max(ymax, y);
        if (std::isfinite(z)) {
            zmin = std::min(zmin, z); zmax = std::max(zmax, z);
        }
    };
    for (const auto& p : result.boundary_points) grow3(p.x, p.y, 0.0);
    for (const auto& h : result.holes) {
        for (const auto& p : h) grow3(p.x, p.y, 0.0);
    }
    for (const auto& bl : result.breakline_polylines) {
        for (const auto& p : bl) grow3(p.x, p.y, 0.0);
    }

    struct UniquePt {
        std::string id;
        double x = 0.0;
        double y = 0.0;
        double z = 0.0;
    };
    std::vector<UniquePt> unique_pts;
    std::unordered_map<CoordKey, int, CoordKeyHash> pt_index;
    pt_index.reserve(result.triangles.size() + 64);

    double origin_x = 0.0, origin_y = 0.0;
    bool has_origin = false;
    auto register_pt = [&](const SurveyPoint& sp) -> int {
        if (!std::isfinite(sp.x) || !std::isfinite(sp.y)) return -1;
        double sz = std::isfinite(sp.z) ? sp.z : 0.0;
        grow3(sp.x, sp.y, sz);
        if (!has_origin) {
            origin_x = sp.x;
            origin_y = sp.y;
            has_origin = true;
        }
        CoordKey k{0, 0};
        if (!make_shifted_coord_key(sp.x, sp.y, origin_x, origin_y, 1e4, k)) {
            int idx = static_cast<int>(unique_pts.size());
            unique_pts.push_back(UniquePt{sp.id, sp.x, sp.y, sz});
            return idx;
        }
        auto [it, inserted] = pt_index.emplace(k, static_cast<int>(unique_pts.size()));
        if (inserted) {
            unique_pts.push_back(UniquePt{sp.id, sp.x, sp.y, sz});
        }
        return it->second;
    };

    std::vector<std::array<int, 3>> tri_vidx;
    tri_vidx.reserve(result.triangles.size());
    for (const auto& tri : result.triangles) {
        if (tri.is_boundary) continue;
        int i0 = register_pt(tri.p0);
        int i1 = register_pt(tri.p1);
        int i2 = register_pt(tri.p2);
        tri_vidx.push_back({i0, i1, i2});
    }
    if (!std::isfinite(xmin) || !std::isfinite(xmax)) {
        xmin = ymin = zmin = 0.0;
        xmax = ymax = 100.0;
        zmax = 0.0;
    }
    if (!std::isfinite(zmin) || !std::isfinite(zmax)) {
        zmin = zmax = 0.0;
    }

    const double span_x_raw = xmax - xmin;
    const double span_y_raw = ymax - ymin;
    const double span = std::max({std::isfinite(span_x_raw) ? span_x_raw : 1.0,
                                  std::isfinite(span_y_raw) ? span_y_raw : 1.0,
                                  1.0});
    const double text_h = std::clamp(span * 0.012, 0.25, 6.0);
    const double anno_x = xmax + std::max(span * 0.06, 4.0);
    const double ext_xmax = anno_x + text_h * 34.0;

    auto write_polyline = [&](const std::vector<XY>& pts, std::string_view layer, int color, bool closed, double elev = 0.0) {
        size_t finite_cnt = 0;
        for (const auto& p : pts) {
            if (std::isfinite(p.x) && std::isfinite(p.y)) ++finite_cnt;
        }
        if (finite_cnt < 2) return;
        const double zval = std::isfinite(elev) ? elev : 0.0;
        w.write("0\nPOLYLINE\n8\n");
        w.write(layer);
        w.write("\n62\n");
        w.append_int(color);
        w.write("\n66\n1\n10\n0.0\n20\n0.0\n30\n");
        w.append_fixed(zval, 4);
        w.write("\n70\n");
        w.append_int(closed ? 1 : 0);
        w.put('\n');
        for (const auto& p : pts) {
            if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
            w.write("0\nVERTEX\n8\n");
            w.write(layer);
            w.write("\n10\n"); w.append_fixed(p.x, 4);
            w.write("\n20\n"); w.append_fixed(p.y, 4);
            w.write("\n30\n"); w.append_fixed(zval, 4);
            w.put('\n');
        }
        w.write("0\nSEQEND\n");
    };
    auto write_line3d = [&](double x0, double y0, double z0,
                            double x1, double y1, double z1,
                            std::string_view layer, int color) {
        if (!std::isfinite(x0) || !std::isfinite(y0) || !std::isfinite(z0) ||
            !std::isfinite(x1) || !std::isfinite(y1) || !std::isfinite(z1)) return;
        w.write("0\nLINE\n8\n");
        w.write(layer);
        w.write("\n62\n");
        w.append_int(color);
        w.write("\n10\n"); w.append_fixed(x0, 4);
        w.write("\n20\n"); w.append_fixed(y0, 4);
        w.write("\n30\n"); w.append_fixed(z0, 4);
        w.write("\n11\n"); w.append_fixed(x1, 4);
        w.write("\n21\n"); w.append_fixed(y1, 4);
        w.write("\n31\n"); w.append_fixed(z1, 4);
        w.put('\n');
    };
    auto write_point3d = [&](double x, double y, double z, std::string_view layer, int color) {
        if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) return;
        w.write("0\nPOINT\n8\n");
        w.write(layer);
        w.write("\n62\n");
        w.append_int(color);
        w.write("\n10\n"); w.append_fixed(x, 4);
        w.write("\n20\n"); w.append_fixed(y, 4);
        w.write("\n30\n"); w.append_fixed(z, 4);
        w.put('\n');
    };
    auto write_text = [&](double x, double y, double z, double h,
                          const std::string& txt, std::string_view layer, int color) {
        if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z) || txt.empty()) return;
        w.write("0\nTEXT\n8\n");
        w.write(layer);
        w.write("\n62\n");
        w.append_int(color);
        w.write("\n10\n"); w.append_fixed(x, 4);
        w.write("\n20\n"); w.append_fixed(y, 4);
        w.write("\n30\n"); w.append_fixed(z, 4);
        w.write("\n40\n"); w.append_fixed(h, 4);
        w.write("\n1\n"); w.write(dxf_sanitize_text(txt));
        w.put('\n');
    };

    // 1. HEADER（AutoCAD R12 AC1009 + 工程范围 + 单位米）
    w.write("0\nSECTION\n2\nHEADER\n"
            "9\n$ACADVER\n1\nAC1009\n"
            "9\n$INSUNITS\n70\n6\n"
            "9\n$EXTMIN\n10\n"); w.append_fixed(xmin, 4);
    w.write("\n20\n"); w.append_fixed(ymin, 4);
    w.write("\n30\n"); w.append_fixed(zmin, 4);
    w.write("\n9\n$EXTMAX\n10\n"); w.append_fixed(ext_xmax, 4);
    w.write("\n20\n"); w.append_fixed(ymax, 4);
    w.write("\n30\n"); w.append_fixed(zmax, 4);
    w.write("\n9\n$LIMMIN\n10\n"); w.append_fixed(xmin, 4);
    w.write("\n20\n"); w.append_fixed(ymin, 4);
    w.write("\n9\n$LIMMAX\n10\n"); w.append_fixed(ext_xmax, 4);
    w.write("\n20\n"); w.append_fixed(ymax, 4);
    w.write("\n0\nENDSEC\n");

    // 2. TABLES（标准线型与 13 层铁路/CASS 专业图层定义）
    struct LayerDef { const char* name; int color; const char* ltype; };
    static constexpr LayerDef kLayers[] = {
        {"BOUNDARY",       4,  "CONTINUOUS"},
        {"HOLE",           1,  "DASHED"},
        {"BREAKLINE",      5,  "CONTINUOUS"},
        {"TIN",            8,  "CONTINUOUS"},
        {"ZERO_CONTOUR",   2,  "DASHED"},
        {"CONTOUR_MAJOR",  30, "CONTINUOUS"},
        {"CONTOUR_MINOR",  34, "CONTINUOUS"},
        {"CONTOUR_LABEL",  30, "CONTINUOUS"},
        {"SURVEY_PT",      7,  "CONTINUOUS"},
        {"ELEV_TEXT",      3,  "CONTINUOUS"},
        {"GRID",           4,  "CONTINUOUS"},
        {"SECTIONS",       6,  "DASHED"},
        {"EARTHWORK_ANNO", 7,  "CONTINUOUS"}
    };
    w.write("0\nSECTION\n2\nTABLES\n"
            "0\nTABLE\n2\nLTYPE\n70\n2\n"
            "0\nLTYPE\n2\nCONTINUOUS\n70\n0\n3\nSolid line\n72\n65\n73\n0\n40\n0.0\n"
            "0\nLTYPE\n2\nDASHED\n70\n0\n3\nDashed __ __ __\n72\n65\n73\n2\n40\n1.5\n49\n1.0\n49\n-0.5\n"
            "0\nENDTAB\n"
            "0\nTABLE\n2\nLAYER\n70\n");
    w.append_int(static_cast<long long>(sizeof(kLayers) / sizeof(kLayers[0])));
    w.put('\n');
    for (const auto& ly : kLayers) {
        w.write("0\nLAYER\n2\n"); w.write(ly.name);
        w.write("\n70\n0\n62\n"); w.append_int(ly.color);
        w.write("\n6\n"); w.write(ly.ltype);
        w.put('\n');
    }
    w.write("0\nENDTAB\n0\nENDSEC\n");

    // 3. ENTITIES
    w.write("0\nSECTION\n2\nENTITIES\n");

    if (result.boundary_points.size() >= 3) {
        write_polyline(result.boundary_points, "BOUNDARY", 4, true, 0.0);
    }
    for (const auto& hole : result.holes) {
        write_polyline(hole, "HOLE", 1, true, 0.0);
    }
    for (const auto& bl : result.breakline_polylines) {
        write_polyline(bl, "BREAKLINE", 5, false, 0.0);
    }

    // 去重输出三维 TIN 边（复用首趟顶点索引，避免重复哈希与非偏移键二次追加）+ 零填挖线
    std::unordered_set<std::uint64_t> emitted_edges;
    emitted_edges.reserve(tri_vidx.size() * 2 + 64);
    auto emit_tin_edge = [&](int u, int v) {
        if (u < 0 || v < 0 || u == v) return;
        if (u > v) std::swap(u, v);
        std::uint64_t key = (static_cast<std::uint64_t>(static_cast<std::uint32_t>(u)) << 32) |
                            static_cast<std::uint32_t>(v);
        if (!emitted_edges.insert(key).second) return;
        const auto& pu = unique_pts[static_cast<size_t>(u)];
        const auto& pv = unique_pts[static_cast<size_t>(v)];
        write_line3d(pu.x, pu.y, pu.z, pv.x, pv.y, pv.z, "TIN", 8);
    };

    size_t vtri_i = 0;
    for (const auto& tri : result.triangles) {
        if (tri.is_boundary) continue;
        const auto& idx3 = tri_vidx[vtri_i++];
        emit_tin_edge(idx3[0], idx3[1]);
        emit_tin_edge(idx3[1], idx3[2]);
        emit_tin_edge(idx3[2], idx3[0]);
        for (const auto& zs : tri.zero_segments) {
            write_line3d(zs.first.x, zs.first.y, 0.0, zs.second.x, zs.second.y, 0.0, "ZERO_CONTOUR", 2);
        }
    }

    // 测点三维点位 + 抽稀高程注记（保证万点级图纸 CAD 流畅不遮挡）
    const size_t n_pts = unique_pts.size();
    const size_t label_stride = (n_pts > 1200) ? ((n_pts + 1199) / 1200) : 1;
    const double elev_h = std::clamp(text_h * 0.45, 0.15, 2.2);
    for (size_t i = 0; i < n_pts; ++i) {
        const auto& pt = unique_pts[i];
        write_point3d(pt.x, pt.y, pt.z, "SURVEY_PT", 7);
        if ((i % label_stride) == 0) {
            write_text(pt.x + elev_h * 0.4, pt.y + elev_h * 0.25, pt.z, elev_h,
                       fmt2(pt.z), "ELEV_TEXT", 3);
        }
    }

    // 等高线（带真实高程 Z）+ 计曲线高程标注
    if (result.contours.has_value()) {
        const double clbl_h = std::clamp(text_h * 0.55, 0.2, 2.5);
        for (const auto& line : result.contours->lines) {
            write_polyline(line.polyline,
                           line.major ? "CONTOUR_MAJOR" : "CONTOUR_MINOR",
                           line.major ? 30 : 34, false, line.level);
            if (line.major && line.polyline.size() >= 3) {
                const XY& mid = line.polyline[line.polyline.size() / 2];
                write_text(mid.x, mid.y, line.level, clbl_h, fmt1(line.level), "CONTOUR_LABEL", 30);
            }
        }
    }

    if (result.grid_check.has_value()) {
        for (const auto& cell : result.grid_check->cells) {
            write_polyline(
                {{cell.x0, cell.y0}, {cell.x1, cell.y0}, {cell.x1, cell.y1}, {cell.x0, cell.y1}},
                "GRID", 4, true, 0.0);
        }
    }

    // 平行横断面基线与桩号标注
    if (result.sections.has_value() && !result.sections->stations.empty()) {
        const double sec_h = std::clamp(text_h * 0.65, 0.25, 3.0);
        for (const auto& st : result.sections->stations) {
            write_line3d(st.start.x, st.start.y, 0.0, st.end.x, st.end.y, 0.0, "SECTIONS", 6);
            write_text(st.start.x, st.start.y + sec_h * 0.3, 0.0, sec_h, st.name, "SECTIONS", 6);
        }
    }

    // 土方计量成果签注表（右侧空白区，无占位数据，统一单位落款）
    {
        double ay = ymax;
        const double dy = text_h * 1.65;
        std::vector<std::string> lines;
        lines.push_back("TIN 土方工程量计量汇总表");
        lines.push_back(std::string("编制单位: ") + TIN_CASS_COMPANY_STR);
        lines.push_back(std::string("引擎版本: ") + TIN_CASS_EDITION_STR);
        lines.push_back("总挖方量 (Cut): " + fmt3(result.total_cut) + " m3");
        lines.push_back("总填方量 (Fill): " + fmt3(result.total_fill) + " m3");
        lines.push_back("挖填净方 (Net): " + fmt3(result.net_volume) + " m3");
        lines.push_back("有效面积 (Area): " + fmt3(result.computed_area) + " m2");
        lines.push_back("TIN 单元数: " + std::to_string(result.triangle_count) +
                        " (混合 " + std::to_string(result.mixed_triangle_count) + ")");
        if (!result.design_description.empty()) {
            lines.push_back("比较面: " + result.design_description);
        }
        if (result.sections.has_value() && !result.sections->stations.empty()) {
            const auto& sec = *result.sections;
            lines.push_back(std::string("断面复核(") + (sec.used_prismoidal ? "棱柱体" : "平均断面") +
                            "): 挖 " + fmt3(sec.total_cut) + " / 填 " + fmt3(sec.total_fill) + " m3");
        }
        for (const auto& ln : lines) {
            write_text(anno_x, ay, 0.0, text_h, ln, "EARTHWORK_ANNO", 7);
            ay -= dy;
        }
    }

    w.write("0\nENDSEC\n0\nEOF\n");
    w.close();
}

void export_cass_dat(const std::vector<SurveyPoint>& points, const std::string& utf8_path, const std::string& code) {
    if (points.empty()) throw std::runtime_error("没有可导出的测量点");
    BufferedFileWriter w(utf8_path, false);
    const std::string safe_code = csv_escape_field(sanitize_single_line_token(code));
    for (const auto& pt : points) {
        w.write(csv_escape_field(sanitize_single_line_token(pt.id)));
        w.put(',');
        w.write(safe_code);
        w.put(',');
        w.append_fixed(pt.x, 3);
        w.put(',');
        w.append_fixed(pt.y, 3);
        w.put(',');
        w.append_fixed(pt.z, 3);
        w.put('\n');
    }
    w.close();
}

void export_sections_csv(const SectionMethodResult& sections, const std::string& utf8_path) {
    if (sections.stations.empty()) throw std::runtime_error("没有可导出的平行断面数据");
    BufferedFileWriter w(utf8_path, true);
    w.write("桩号,里程(m),有效宽度(m),挖方面积(m²),填方面积(m²),最大挖深(m),最大填高(m),段间挖方(m³),段间填方(m³)\n");
    for (const auto& st : sections.stations) {
        w.write(csv_escape_field(st.name)); w.put(',');
        w.append_fixed(st.offset, 3); w.put(',');
        w.append_fixed(st.valid_width, 3); w.put(',');
        w.append_fixed(st.cut_area, 3); w.put(',');
        w.append_fixed(st.fill_area, 3); w.put(',');
        w.append_fixed(st.max_cut, 3); w.put(',');
        w.append_fixed(st.max_fill, 3); w.put(',');
        w.append_fixed(st.seg_cut_vol, 3); w.put(',');
        w.append_fixed(st.seg_fill_vol, 3); w.put('\n');
    }
    w.write("合计,");
    w.append_fixed(sections.total_length, 3);
    w.write(",,,,,,");
    w.append_fixed(sections.total_cut, 3);
    w.put(',');
    w.append_fixed(sections.total_fill, 3);
    w.put('\n');
    w.close();
}

void export_corridor_csv(const CorridorResult& corridor, const std::string& utf8_path) {
    if (corridor.stations.empty()) throw std::runtime_error("没有可导出的廊道断面数据");
    BufferedFileWriter w(utf8_path, true);
    w.write("桩号,里程(m),原地面高程(m),设计标高(m),挖方面积(m²),填方面积(m²),段间挖方(m³),段间填方(m³),Bruckner累积土方(m³)\n");
    for (const auto& st : corridor.stations) {
        w.write(csv_escape_field(st.name)); w.put(',');
        w.append_fixed(st.chainage, 3); w.put(',');
        w.append_fixed(st.ground_z, 3); w.put(',');
        w.append_fixed(st.design_z, 3); w.put(',');
        w.append_fixed(st.cut_area, 3); w.put(',');
        w.append_fixed(st.fill_area, 3); w.put(',');
        w.append_fixed(st.seg_cut_vol, 3); w.put(',');
        w.append_fixed(st.seg_fill_vol, 3); w.put(',');
        w.append_fixed(st.cum_mass, 3); w.put('\n');
    }
    w.close();
}

void export_survey_recommendations_csv(const UncertaintyReport& uncertainty, const std::string& utf8_path) {
    if (uncertainty.recommendations.empty()) {
        throw std::runtime_error("没有可导出的补测点推荐数据");
    }
    BufferedFileWriter w(utf8_path, true);
    w.write("序号,X(东坐标),Y(北坐标),预估高程Z(m),局部误差尺度(m3),预计降误差(m3),推荐原因\n");
    for (const auto& r : uncertainty.recommendations) {
        w.append_int(r.rank); w.put(',');
        w.append_fixed(r.x, 3); w.put(',');
        w.append_fixed(r.y, 3); w.put(',');
        w.append_fixed(r.estimated_z, 3); w.put(',');
        w.append_fixed(r.error_scale, 3); w.put(',');
        w.append_fixed(r.expected_error_drop, 3); w.put(',');
        w.write(csv_escape_field(r.reason, true)); w.put('\n');
    }
    w.close();
}

void export_sensitivity_csv(const SensitivityCurveResult& curve, const std::string& utf8_path) {
    if (curve.points.empty()) {
        throw std::runtime_error("没有可导出的标高敏感性曲线数据");
    }
    BufferedFileWriter w(utf8_path, true);
    w.write("设计标高(m),挖方量(m³),填方量(m³),净方量(m³),估算综合费用(元)\n");
    for (const auto& p : curve.points) {
        w.append_fixed(p.elevation, 3); w.put(',');
        w.append_fixed(p.cut_volume, 3); w.put(',');
        w.append_fixed(p.fill_volume, 3); w.put(',');
        w.append_fixed(p.net_volume, 3); w.put(',');
        w.append_fixed(p.total_cost, 3); w.put('\n');
    }
    w.close();
}

void export_ai_overlays_dxf(
    const CalculationResult* result,
    const SiteHealthReport* health,
    const UncertaintyReport* uncertainty,
    const HaulPlanResult* haul,
    const SlopeGradingResult* slope,
    const std::string& utf8_path) {
    BufferedFileWriter w(utf8_path, false);
    w.write("0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n");

    auto write_line3d = [&](double x0, double y0, double z0, double x1, double y1, double z1,
                            std::string_view layer, int color) {
        if (!std::isfinite(x0) || !std::isfinite(y0) || !std::isfinite(z0) ||
            !std::isfinite(x1) || !std::isfinite(y1) || !std::isfinite(z1)) {
            return;
        }
        w.write("0\nLINE\n8\n");
        w.write(layer);
        w.write("\n62\n");
        w.append_int(color);
        w.write("\n10\n"); w.append_fixed(x0, 4);
        w.write("\n20\n"); w.append_fixed(y0, 4);
        w.write("\n30\n"); w.append_fixed(z0, 4);
        w.write("\n11\n"); w.append_fixed(x1, 4);
        w.write("\n21\n"); w.append_fixed(y1, 4);
        w.write("\n31\n"); w.append_fixed(z1, 4);
        w.put('\n');
    };

    auto emit_point_cross = [&](double x, double y, double z, std::string_view layer, int color,
                                double r, const std::string& label) {
        if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) return;
        write_line3d(x - r, y - r, z, x + r, y + r, z, layer, color);
        write_line3d(x - r, y + r, z, x + r, y - r, z, layer, color);
        w.write("0\nCIRCLE\n8\n");
        w.write(layer);
        w.write("\n62\n");
        w.append_int(color);
        w.write("\n10\n"); w.append_fixed(x, 4);
        w.write("\n20\n"); w.append_fixed(y, 4);
        w.write("\n30\n"); w.append_fixed(z, 4);
        w.write("\n40\n"); w.append_fixed(r, 4);
        w.put('\n');
        if (!label.empty()) {
            w.write("0\nTEXT\n8\n");
            w.write(layer);
            w.write("\n62\n");
            w.append_int(color);
            w.write("\n10\n"); w.append_fixed(x + r * 1.2, 4);
            w.write("\n20\n"); w.append_fixed(y, 4);
            w.write("\n30\n"); w.append_fixed(z, 4);
            w.write("\n40\n"); w.append_fixed(std::max(0.8, r * 0.8), 4);
            w.write("\n1\n"); w.write(dxf_sanitize_text(label));
            w.put('\n');
        }
    };

    if (result) {
        for (const auto& t : result->triangles) {
            if (t.is_boundary) continue;
            for (const auto& seg : t.zero_segments) {
                write_line3d(seg.first.x, seg.first.y, 0.0, seg.second.x, seg.second.y, 0.0, "ZERO_LINE", 2);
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
            write_line3d(fl.from_xy.x, fl.from_xy.y, 0.0, fl.to_xy.x, fl.to_xy.y, 0.0, "AI_HAUL_FLOW", 3);
        }
    }
    if (slope && slope->daylight_ring.size() >= 3) {
        size_t finite_ring_pts = 0;
        for (const auto& p : slope->daylight_ring) {
            if (std::isfinite(p.x) && std::isfinite(p.y)) ++finite_ring_pts;
        }
        if (finite_ring_pts >= 3) {
            w.write("0\nPOLYLINE\n8\nAI_SLOPE_DAYLIGHT\n62\n4\n66\n1\n70\n1\n");
            for (const auto& p : slope->daylight_ring) {
                if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
                w.write("0\nVERTEX\n8\nAI_SLOPE_DAYLIGHT\n10\n");
                w.append_fixed(p.x, 4);
                w.write("\n20\n");
                w.append_fixed(p.y, 4);
                w.write("\n30\n0.0\n");
            }
            w.write("0\nSEQEND\n");
        }
        for (const auto& tk : slope->slope_ticks) {
            write_line3d(tk.first.x, tk.first.y, 0.0, tk.second.x, tk.second.y, 0.0, "AI_SLOPE_DAYLIGHT", 4);
        }
    }

    w.write("0\nENDSEC\n0\nEOF\n");
    w.close();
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
        return xml_escape(s);
    };

    std::ostringstream os;
    os << std::fixed << std::setprecision(2);
    os << "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"UTF-8\">"
       << "<title>" << esc(project.project_name) << " — 土方计量与决策报告</title>"
       << "<style>"
       << ":root{--bg:#f3f6fa;--canvas-bg:#0f141b;--surface:#ffffff;--surface-el:#e8eef6;--control:#f8fafc;--border:#cbd5e1;"
       << "--text:#0f172a;--muted:#475569;--accent:#1d4ed8;--accent-h:#2563eb;"
       << "--cut:#dc2626;--fill:#0284c7;--ok:#15803d;--warn:#d97706;"
       << "--hud-bg:rgba(255,255,255,0.92);--hud-bd:#cbd5e1;--shadow:0 2px 10px rgba(15,23,42,0.06);}"
       << "body.dark-theme{--bg:#141a23;--canvas-bg:#0f141b;--surface:#1b2330;--surface-el:#212b3a;--control:#121821;--border:#2c3a4e;"
       << "--text:#f1f5f9;--muted:#94a3b8;--accent:#3b82f6;--accent-h:#60a5fa;"
       << "--cut:#ef5350;--fill:#29b6f6;--ok:#22c55e;--warn:#f59e0b;"
       << "--hud-bg:rgba(17,24,34,0.88);--hud-bd:#2c3a4e;--shadow:0 4px 16px rgba(0,0,0,0.32);}"
       << "body{font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;background:var(--bg);color:var(--text);"
       << "margin:28px auto;max-width:1020px;padding:0 16px;line-height:1.58;transition:background .18s,color .18s;}"
       << ".topbar{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;border-bottom:2px solid var(--accent);padding-bottom:10px;}"
       << "h1{margin:0;font-size:23px;letter-spacing:.2px;}"
       << "h2{margin-top:26px;font-size:16.5px;border-left:4px solid var(--accent);padding:3px 0 3px 10px;background:var(--surface-el);border-radius:0 6px 6px 0;}"
       << ".theme-btn{background:var(--surface);color:var(--text);border:1px solid var(--border);border-radius:999px;padding:5px 13px;font-size:12.5px;font-weight:600;cursor:pointer;box-shadow:var(--shadow);}"
       << ".theme-btn:hover{border-color:var(--accent);color:var(--accent);}"
       << ".meta{color:var(--muted);font-size:13px;margin:10px 0 14px;}"
       << ".meta b{color:var(--text);}"
       << ".grid{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:14px 0;}"
       << "@media(max-width:760px){.grid{grid-template-columns:repeat(2,1fr);}}"
       << ".card{background:var(--surface);border:1px solid var(--border);border-top:3px solid var(--accent);border-radius:8px;padding:12px 14px;box-shadow:var(--shadow);}"
       << ".card.k-cut{border-top-color:var(--cut);}.card.k-fill{border-top-color:var(--fill);}"
       << ".card.k-net{border-top-color:var(--warn);}.card.k-area{border-top-color:var(--accent);}"
       << ".card.k-ok{border-top-color:var(--ok);}.card.k-warn{border-top-color:var(--cut);}"
       << ".card .k{font-size:12px;color:var(--muted);}.card .v{font-size:20px;font-weight:700;margin-top:4px;font-variant-numeric:tabular-nums;}"
       << ".vp-shell{background:var(--canvas-bg);border:1px solid var(--border);border-radius:10px;overflow:hidden;margin:12px 0 18px;box-shadow:var(--shadow);}"
       << ".vp-bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;padding:8px 12px;"
       << "background:rgba(17,24,34,0.92);backdrop-filter:blur(8px);color:#f1f5f9;font-size:12px;border-bottom:1px solid #2c3a4e;}"
       << ".vp-leg{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;padding:8px 12px;"
       << "background:rgba(17,24,34,0.92);backdrop-filter:blur(8px);color:#cbd5e1;font-size:12px;border-top:1px solid #2c3a4e;}"
       << "table{width:100%;border-collapse:collapse;background:var(--surface);margin-top:8px;font-size:13px;border-radius:8px;overflow:hidden;box-shadow:var(--shadow);}"
       << "th,td{border:1px solid var(--border);padding:7px 10px;text-align:left;font-variant-numeric:tabular-nums;}"
       << "th{background:var(--surface-el);color:var(--text);}"
       << ".badge{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:600;background:rgba(59,130,246,0.16);color:var(--accent);border:1px solid rgba(59,130,246,0.35);}"
       << ".rpt-foot{margin-top:32px;padding-top:12px;border-top:1px solid var(--border);font-size:12px;color:var(--muted);display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;}"
       << "@media print{body{margin:12px;background:#fff!important;color:#0f172a!important;}#tin-theme-toggle{display:none;}}"
       << "</style></head><body>";

    os << "<div class=\"topbar\"><h1>" << esc(project.project_name) << " — 土方工程计量与智能决策报告</h1>"
       << "<button id=\"tin-theme-toggle\" class=\"theme-btn\" type=\"button\">🌗 深海暗色</button></div>";
    os << "<p class=\"meta\">编制: <b>" << esc(TIN_CASS_COMPANY_STR) << " " << esc(TIN_CASS_AUTHOR_STR) << "</b>"
       << " &nbsp;|&nbsp; 计算引擎: " << esc(TIN_CASS_EDITION_STR)
       << " &nbsp;|&nbsp; 测点总数: <b>" << project.points.size() << "</b>";
    if (health) os << " &nbsp;|&nbsp; 数据健康分: <span class=\"badge\">" << health->health_score << " / 100</span>";
    os << "</p>";
    os << "<script>(function(){const b=document.getElementById('tin-theme-toggle');if(!b)return;"
       << "b.addEventListener('click',()=>{const d=document.body.classList.toggle('dark-theme');"
       << "b.textContent=d?'☀ 日光亮色':'🌗 深海暗色';if(typeof window.__tinRedraw==='function')window.__tinRedraw();});})();</script>";

    if (result) {
        os << "<div class=\"grid\">"
           << "<div class=\"card k-cut\"><div class=\"k\">总挖方 (Cut)</div><div class=\"v\" style=\"color:var(--cut)\">" << fmt2(result->total_cut) << " m³</div></div>"
           << "<div class=\"card k-fill\"><div class=\"k\">总填方 (Fill)</div><div class=\"v\" style=\"color:var(--fill)\">" << fmt2(result->total_fill) << " m³</div></div>"
           << "<div class=\"card k-net\"><div class=\"k\">挖填净方 (Net)</div><div class=\"v\" style=\"color:var(--warn)\">" << fmt2(result->net_volume) << " m³</div></div>"
           << "<div class=\"card k-area\"><div class=\"k\">计算面积 (Area)</div><div class=\"v\">" << fmt2(result->computed_area) << " m²</div></div>"
           << "</div>";

        // 零外链离线三维交互 TIN 数字孪生视口（直接内嵌计算三角网，无需联网）
        std::vector<const Triangle*> valid_tris;
        valid_tris.reserve(result->triangles.size());
        for (const auto& t : result->triangles) {
            if (!t.is_boundary && t.area > 1e-12 &&
                std::isfinite(t.p0.x) && std::isfinite(t.p0.y) && std::isfinite(t.p0.z) &&
                std::isfinite(t.p1.x) && std::isfinite(t.p1.y) && std::isfinite(t.p1.z) &&
                std::isfinite(t.p2.x) && std::isfinite(t.p2.y) && std::isfinite(t.p2.z)) {
                valid_tris.push_back(&t);
            }
        }
        if (!valid_tris.empty()) {
            double xmin = valid_tris[0]->p0.x, xmax = xmin;
            double ymin = valid_tris[0]->p0.y, ymax = ymin;
            double zmin = valid_tris[0]->p0.z, zmax = zmin;
            double dmin = std::numeric_limits<double>::infinity();
            double dmax = -std::numeric_limits<double>::infinity();
            double dh_abs_max = 0.05;
            for (const Triangle* tp : valid_tris) {
                const SurveyPoint pts3[3] = {tp->p0, tp->p1, tp->p2};
                for (int k = 0; k < 3; ++k) {
                    xmin = std::min(xmin, pts3[k].x); xmax = std::max(xmax, pts3[k].x);
                    ymin = std::min(ymin, pts3[k].y); ymax = std::max(ymax, pts3[k].y);
                    zmin = std::min(zmin, pts3[k].z); zmax = std::max(zmax, pts3[k].z);
                    if (std::isfinite(pts3[k].design_z)) {
                        dmin = std::min(dmin, pts3[k].design_z);
                        dmax = std::max(dmax, pts3[k].design_z);
                    }
                }
                if (std::isfinite(tp->avg_delta_z)) {
                    dh_abs_max = std::max(dh_abs_max, std::abs(tp->avg_delta_z));
                }
            }
            if (!std::isfinite(dmin) || !std::isfinite(dmax)) {
                if (std::isfinite(result->design_min) && std::isfinite(result->design_max)) {
                    dmin = result->design_min;
                    dmax = result->design_max;
                } else {
                    dmin = dmax = safe_num(project.settings.design_elevation);
                }
            }

            const double cx = safe_num(0.5 * xmin + 0.5 * xmax);
            const double cy = safe_num(0.5 * ymin + 0.5 * ymax);
            const double cz = safe_num(0.5 * zmin + 0.5 * zmax);
            const double raw_sx = xmax - xmin;
            const double raw_sy = ymax - ymin;
            const double raw_sz = zmax - zmin;
            const double span_x = std::isfinite(raw_sx) ? std::max(raw_sx, 1.0) : 1.0;
            const double span_y = std::isfinite(raw_sy) ? std::max(raw_sy, 1.0) : 1.0;
            const double span_z = std::isfinite(raw_sz) ? std::max(raw_sz, 0.05) : 0.05;
            const size_t max_embed = 2400;
            const size_t stride = std::max<size_t>(1, (valid_tris.size() + max_embed - 1) / max_embed);

            // 计算设计基准面四角高程（均匀标高直接取精确值；倾斜/多面采用二元均值法方程求解并钳位至实测设计标高区间）
            double dp_z00 = 0.5 * (dmin + dmax);
            double dp_z10 = dp_z00, dp_z11 = dp_z00, dp_z01 = dp_z00;
            if (dmax - dmin > 1e-4) {
                double mx_d = 0.0, my_d = 0.0, mz_d = 0.0;
                size_t cnt_d = 0;
                for (size_t i = 0; i < valid_tris.size(); i += stride) {
                    const SurveyPoint pts3[3] = {valid_tris[i]->p0, valid_tris[i]->p1, valid_tris[i]->p2};
                    for (int k = 0; k < 3; ++k) {
                        if (std::isfinite(pts3[k].design_z)) {
                            mx_d += (pts3[k].x - cx);
                            my_d += (pts3[k].y - cy);
                            mz_d += pts3[k].design_z;
                            ++cnt_d;
                        }
                    }
                }
                if (cnt_d >= 3) {
                    mx_d /= static_cast<double>(cnt_d);
                    my_d /= static_cast<double>(cnt_d);
                    mz_d /= static_cast<double>(cnt_d);
                    double sxx = 0.0, sxy = 0.0, syy = 0.0, sxz = 0.0, syz = 0.0;
                    for (size_t i = 0; i < valid_tris.size(); i += stride) {
                        const SurveyPoint pts3[3] = {valid_tris[i]->p0, valid_tris[i]->p1, valid_tris[i]->p2};
                        for (int k = 0; k < 3; ++k) {
                            if (std::isfinite(pts3[k].design_z)) {
                                const double dx = (pts3[k].x - cx) - mx_d;
                                const double dy = (pts3[k].y - cy) - my_d;
                                const double dz = pts3[k].design_z - mz_d;
                                sxx += dx * dx;
                                sxy += dx * dy;
                                syy += dy * dy;
                                sxz += dx * dz;
                                syz += dy * dz;
                            }
                        }
                    }
                    const double det = sxx * syy - sxy * sxy;
                    double bx = 0.0, by = 0.0;
                    if (det > 1e-12 && det > 1e-12 * sxx * syy) {
                        bx = (syy * sxz - sxy * syz) / det;
                        by = (sxx * syz - sxy * sxz) / det;
                    }
                    auto eval_dp = [&](double lx, double ly) {
                        double v = mz_d + bx * (lx - mx_d) + by * (ly - my_d);
                        return std::clamp(safe_num(v), dmin, dmax);
                    };
                    const double hx_w = 0.5 * span_x;
                    const double hy_w = 0.5 * span_y;
                    dp_z00 = eval_dp(-hx_w, -hy_w);
                    dp_z10 = eval_dp(hx_w, -hy_w);
                    dp_z11 = eval_dp(hx_w, hy_w);
                    dp_z01 = eval_dp(-hx_w, hy_w);
                }
            }

            const std::string dp_label = (dmax - dmin <= 1e-3)
                ? ("H=" + fmt2(0.5 * (dmin + dmax)) + " m")
                : (fmt2(dmin) + "~" + fmt2(dmax) + " m");

            // 采用 nlohmann::json + RFC 8259 Unicode 硬化序列化内嵌三维场景数据，彻底杜绝 XSS 与非有限值
            auto r3 = [](double v) -> double {
                double s = safe_num(v);
                if (std::abs(s) < 1e12) {
                    s = std::round(s * 1000.0) / 1000.0;
                }
                return (s == 0.0) ? 0.0 : s;
            };
            json tri_arr = json::array();
            for (size_t i = 0; i < valid_tris.size(); i += stride) {
                const Triangle* tp = valid_tris[i];
                const double dz0 = std::isfinite(tp->p0.design_z) ? (tp->p0.z - tp->p0.design_z) : safe_num(tp->avg_delta_z);
                const double dz1 = std::isfinite(tp->p1.design_z) ? (tp->p1.z - tp->p1.design_z) : safe_num(tp->avg_delta_z);
                const double dz2 = std::isfinite(tp->p2.design_z) ? (tp->p2.z - tp->p2.design_z) : safe_num(tp->avg_delta_z);
                tri_arr.push_back(json::array({
                    r3(tp->p0.x - cx), r3(tp->p0.y - cy), r3(tp->p0.z - cz),
                    r3(tp->p1.x - cx), r3(tp->p1.y - cy), r3(tp->p1.z - cz),
                    r3(tp->p2.x - cx), r3(tp->p2.y - cy), r3(tp->p2.z - cz),
                    r3(tp->avg_delta_z), r3(dz0), r3(dz1), r3(dz2)
                }));
            }
            json scene_json = {
                {"title", project.project_name},
                {"cx", r3(cx)}, {"cy", r3(cy)}, {"cz", r3(cz)},
                {"sx", r3(span_x)}, {"sy", r3(span_y)}, {"sz", r3(span_z)},
                {"zmin", r3(zmin)}, {"zmax", r3(zmax)}, {"dh", r3(dh_abs_max)},
                {"dp", json::array({r3(dp_z00 - cz), r3(dp_z10 - cz), r3(dp_z11 - cz), r3(dp_z01 - cz)})},
                {"dpLabel", dp_label},
                {"t", std::move(tri_arr)}
            };
            const std::string safe_scene_json = sanitize_json_for_script_tag(
                scene_json.dump(-1, ' ', false, json::error_handler_t::replace));

            os << "<h2>0. 离线三维交互 TIN 地形视口（3D 鸟瞰 / 2D 俯视 / 长轴纵览 · 悬停毫米级拾取）</h2>"
               << "<div class=\"vp-shell\">"
               << "<div class=\"vp-bar\">"
               << "<span>有效三角面: <b>" << valid_tris.size() << "</b> (显示 " << ((valid_tris.size() + stride - 1) / stride) << " 面)</span>"
               << "<span style=\"display:flex;flex-wrap:wrap;gap:7px;align-items:center\">"
               << "<span style=\"display:inline-flex;border:1px solid #2c3a4e;border-radius:6px;overflow:hidden\">"
               << "<button id=\"tin-mode-3d\" type=\"button\" title=\"快捷键 1\" style=\"background:#3b82f6;color:#fff;border:none;padding:3px 9px;cursor:pointer;font-size:12px\">1 鸟瞰</button>"
               << "<button id=\"tin-mode-2d\" type=\"button\" title=\"快捷键 2\" style=\"background:#1b2330;color:#cbd5e1;border:none;border-left:1px solid #2c3a4e;padding:3px 9px;cursor:pointer;font-size:12px\">2 俯视</button>"
               << "<button id=\"tin-mode-long\" type=\"button\" title=\"快捷键 3\" style=\"background:#1b2330;color:#cbd5e1;border:none;border-left:1px solid #2c3a4e;padding:3px 9px;cursor:pointer;font-size:12px\">3 长轴</button>"
               << "</span>"
               << "<span style=\"display:inline-flex;border:1px solid #2c3a4e;border-radius:6px;overflow:hidden\">"
               << "<button id=\"tin-col-dh\" type=\"button\" title=\"快捷键 C\" style=\"background:#0284c7;color:#fff;border:none;padding:3px 9px;cursor:pointer;font-size:12px\">挖填着色</button>"
               << "<button id=\"tin-col-elev\" type=\"button\" title=\"快捷键 C\" style=\"background:#1b2330;color:#cbd5e1;border:none;border-left:1px solid #2c3a4e;padding:3px 9px;cursor:pointer;font-size:12px\">高程着色</button>"
               << "</span>"
               << "<label title=\"快捷键 P\" style=\"cursor:pointer\"><input id=\"tin-plane\" type=\"checkbox\" checked> 设计基准面</label>"
               << "<label title=\"快捷键 W\" style=\"cursor:pointer\"><input id=\"tin-wire\" type=\"checkbox\" checked> 网格线</label>"
               << "<label>竖向放大 <input id=\"tin-zex\" type=\"range\" min=\"1\" max=\"40\" value=\"6\" style=\"width:76px;vertical-align:middle\"> <span id=\"tin-zex-val\">6×</span></label>"
               << "<button id=\"tin-reset\" type=\"button\" title=\"快捷键 R\" style=\"background:#1b2330;color:#f1f5f9;border:1px solid #2c3a4e;border-radius:6px;padding:3px 9px;cursor:pointer;font-size:12px\">重置(R)</button>"
               << "</span></div>"
               << "<canvas id=\"tin-3d-canvas\" width=\"940\" height=\"380\" style=\"width:100%;height:360px;display:block;cursor:grab\"></canvas>"
               << "<div id=\"tin-legend\" class=\"vp-leg\">"
               << "<span style=\"display:inline-flex;align-items:center;gap:8px\">"
               << "<span id=\"tin-leg-title\" style=\"font-weight:600;color:#f1f5f9\">挖填高差图例</span>"
               << "<span id=\"tin-leg-lo\" style=\"color:#29b6f6\">填 -" << fmt2(dh_abs_max) << " m</span>"
               << "<span id=\"tin-leg-bar\" style=\"display:inline-block;width:168px;height:10px;border-radius:999px;border:1px solid #2c3a4e;background:linear-gradient(90deg,#29b6f6 0%,#93c5fd 38%,#e2e8f0 50%,#fca5a5 62%,#ef5350 100%)\"></span>"
               << "<span id=\"tin-leg-mid\" style=\"color:#94a3b8\">零界</span>"
               << "<span id=\"tin-leg-hi\" style=\"color:#ef5350\">挖 +" << fmt2(dh_abs_max) << " m</span>"
               << "</span>"
               << "<span style=\"display:inline-flex;flex-wrap:wrap;align-items:center;gap:10px\">"
               << "<span id=\"tin-leg-plane\" style=\"display:inline-flex;align-items:center;gap:6px\">"
               << "<span style=\"display:inline-block;width:14px;height:10px;border-radius:2px;background:rgba(41,182,246,0.35);border:1px solid #29b6f6\"></span>"
               << "<span>设计基准面 (" << esc(dp_label) << ")</span>"
               << "</span>"
               << "<span style=\"padding:1px 8px;border-radius:999px;background:#1b2330;border:1px solid #2c3a4e;color:#94a3b8;font-size:11px\">快捷键: 1鸟瞰 2俯视 3长轴 R重置 P基准面 C着色 W网格</span>"
               << "</span>"
               << "</div>"
               << "</div>"
               << "<script>(function(){"
               << "const M=" << safe_scene_json << ";"
               << "const cv=document.getElementById('tin-3d-canvas');if(!cv)return;const ctx=cv.getContext('2d');"
               << "const longYaw=(M.sy>M.sx*1.15)?1.28:-0.22;"
               << "const defYaw=(M.sy>M.sx*1.6)?1.28:((M.sx>M.sy*1.6)?-0.26:-0.62);"
               << "let viewMode='3d',activePreset='3d',colorMode='dh',showPlane=true,wire=true;"
               << "let yaw=defYaw,pitch=0.62,zoom=1.05,zex=6,panX=0,panY=0,drag=false,lx=0,ly=0;"
               << "let animId=0,screenTris=[],hoverPick=null;"
               << "const ns=1.9/Math.max(1e-3,Math.max(M.sx,M.sy));"
               << "function cancelAnim(){if(animId){cancelAnimationFrame(animId);animId=0;}}"
               << "function shortestAngle(a,b){let d=(b-a)%(Math.PI*2);if(d>Math.PI)d-=Math.PI*2;if(d<-Math.PI)d+=Math.PI*2;return d;}"
               << "function animateCam(tgt,durMs,onDone){"
               << "cancelAnim();hoverPick=null;"
               << "if(typeof requestAnimationFrame!=='function'||durMs<=0){"
               << "if(tgt.yaw!==undefined)yaw=tgt.yaw;if(tgt.pitch!==undefined)pitch=tgt.pitch;"
               << "if(tgt.zoom!==undefined)zoom=tgt.zoom;if(tgt.zex!==undefined)zex=tgt.zex;"
               << "if(tgt.panX!==undefined)panX=tgt.panX;if(tgt.panY!==undefined)panY=tgt.panY;"
               << "if(onDone)onDone();syncUI();draw();return;}"
               << "const s0={yaw,pitch,zoom,zex,panX,panY};"
               << "const dyaw=(tgt.yaw!==undefined)?shortestAngle(s0.yaw,tgt.yaw):0;"
               << "const dpitch=(tgt.pitch!==undefined)?(tgt.pitch-s0.pitch):0;"
               << "const dzoom=(tgt.zoom!==undefined)?(tgt.zoom-s0.zoom):0;"
               << "const dzex=(tgt.zex!==undefined)?(tgt.zex-s0.zex):0;"
               << "const dpx=(tgt.panX!==undefined)?(tgt.panX-s0.panX):0;"
               << "const dpy=(tgt.panY!==undefined)?(tgt.panY-s0.panY):0;"
               << "const t0=performance.now();"
               << "function step(now){const raw=Math.min(1,(now-t0)/durMs);const k=1-Math.pow(1-raw,3);"
               << "yaw=s0.yaw+dyaw*k;pitch=s0.pitch+dpitch*k;zoom=s0.zoom+dzoom*k;"
               << "zex=s0.zex+dzex*k;panX=s0.panX+dpx*k;panY=s0.panY+dpy*k;"
               << "document.getElementById('tin-zex').value=String(Math.round(zex));"
               << "document.getElementById('tin-zex-val').textContent=Math.round(zex)+'×';"
               << "draw();"
               << "if(raw<1){animId=requestAnimationFrame(step);}else{animId=0;if(onDone)onDone();syncUI();draw();}}"
               << "animId=requestAnimationFrame(step);}"
               << "function calc3dScale(){"
               << "const cy=Math.cos(yaw),sy=Math.sin(yaw),cp=Math.cos(pitch),sp=Math.sin(pitch);"
               << "const ax=0.5*M.sx*ns,ay=0.5*M.sy*ns,az=0.5*M.sz*ns*zex;"
               << "const rx=Math.abs(ax*cy)+Math.abs(ay*sy);"
               << "const rz=Math.abs(ax*sy*sp)+Math.abs(ay*cy*sp)+Math.abs(az*cp);"
               << "const bx=(cv.width*0.44)/Math.max(0.18,rx),by=(cv.height*0.42)/Math.max(0.18,rz);"
               << "const mn=Math.min(cv.width,cv.height),mx=Math.max(cv.width,cv.height);"
               << "return Math.max(mn*0.36,Math.min(mx*0.80,Math.min(bx,by)));}"
               << "function proj3d(x,y,z,scBase){const nx=x*ns,ny=y*ns,nz=z*ns*zex;"
               << "const cy=Math.cos(yaw),sy=Math.sin(yaw),cp=Math.cos(pitch),sp=Math.sin(pitch);"
               << "const rx=nx*cy-ny*sy,ry=nx*sy+ny*cy,py=ry*cp-nz*sp,pz=ry*sp+nz*cp;"
               << "const ps=3.6/Math.max(1.2,3.6-py*0.45),sc=scBase*zoom*ps;"
               << "return{x:cv.width*0.5+rx*sc,y:cv.height*0.53-pz*sc,d:py};}"
               << "function proj2d(x,y,sc2d){return{x:cv.width*0.5+panX+x*sc2d,y:cv.height*0.5+panY-y*sc2d,d:0};}"
               << "function clamp255(v){return Math.max(0,Math.min(255,Math.round(v)));}"
               << "function colDh(dh,sh){const t=Math.min(1,Math.abs(dh)/Math.max(0.05,M.dh));"
               << "let r,g,b;if(dh>=0){if(t<0.25){const k=t/0.25;r=226+(252-226)*k;g=232+(165-232)*k;b=240+(165-240)*k;}"
               << "else{const k=(t-0.25)/0.75;r=252+(239-252)*k;g=165+(83-165)*k;b=165+(80-165)*k;}}"
               << "else{if(t<0.25){const k=t/0.25;r=226+(147-226)*k;g=232+(197-232)*k;b=240+(253-240)*k;}"
               << "else{const k=(t-0.25)/0.75;r=147+(41-147)*k;g=197+(182-197)*k;b=253+(246-253)*k;}}"
               << "return `rgb(${clamp255(r*sh)},${clamp255(g*sh)},${clamp255(b*sh)})`;}"
               << "function colElev(zAbs,sh){const t=Math.max(0,Math.min(1,(zAbs-M.zmin)/Math.max(0.05,M.zmax-M.zmin)));"
               << "let r,g,b;if(t<0.33){const k=t/0.33;r=29+(16-29)*k;g=78+(185-78)*k;b=216+(129-216)*k;}"
               << "else if(t<0.67){const k=(t-0.33)/0.34;r=16+(245-16)*k;g=185+(158-185)*k;b=129+(11-129)*k;}"
               << "else{const k=(t-0.67)/0.33;r=245+(220-245)*k;g=158+(38-158)*k;b=11+(38-11)*k;}"
               << "return `rgb(${clamp255(r*sh)},${clamp255(g*sh)},${clamp255(b*sh)})`;}"
               << "function triShade(v){const ux=v[3]-v[0],uy=v[4]-v[1],uz=(v[5]-v[2])*zex;"
               << "const wx=v[6]-v[0],wy=v[7]-v[1],wz=(v[8]-v[2])*zex;"
               << "const nx=uy*wz-uz*wy,ny=uz*wx-ux*wz,nz=ux*wy-uy*wx;"
               << "const nl=Math.hypot(nx,ny,nz)||1;const nd=Math.abs((nx*0.42-ny*0.52+nz*0.744)/nl);"
               << "return 0.72+0.30*nd;}"
               << "function pickAt(mx,my){"
               << "for(let i=screenTris.length-1;i>=0;i--){const st=screenTris[i];"
               << "const ax=st.a.x,ay=st.a.y,bx=st.b.x,by=st.b.y,cx=st.c.x,cy=st.c.y;"
               << "if(mx<Math.min(ax,bx,cx)||mx>Math.max(ax,bx,cx)||my<Math.min(ay,by,cy)||my>Math.max(ay,by,cy))continue;"
               << "const den=(by-cy)*(ax-cx)+(cx-bx)*(ay-cy);if(Math.abs(den)<1e-4)continue;"
               << "let w0=((by-cy)*(mx-cx)+(cx-bx)*(my-cy))/den;"
               << "let w1=((cy-ay)*(mx-cx)+(ax-cx)*(my-cy))/den;let w2=1-w0-w1;"
               << "if(w0>=-1e-4&&w1>=-1e-4&&w2>=-1e-4){"
               << "w0=Math.max(0,w0);w1=Math.max(0,w1);w2=Math.max(0,w2);const ws=w0+w1+w2||1;w0/=ws;w1/=ws;w2/=ws;"
               << "const v=st.v;"
               << "const wx=M.cx+w0*v[0]+w1*v[3]+w2*v[6],wy=M.cy+w0*v[1]+w1*v[4]+w2*v[7],wz=M.cz+w0*v[2]+w1*v[5]+w2*v[8];"
               << "const dz=w0*v[10]+w1*v[11]+w2*v[12];"
               << "return{a:st.a,b:st.b,c:st.c,mx,my,wx,wy,wz,desZ:wz-dz,dz};}}return null;}"
               << "function drawHoverOverlay(){"
               << "if(!hoverPick)return;const h=hoverPick;"
               << "ctx.beginPath();ctx.moveTo(h.a.x,h.a.y);ctx.lineTo(h.b.x,h.b.y);ctx.lineTo(h.c.x,h.c.y);ctx.closePath();"
               << "ctx.fillStyle='rgba(250,204,21,0.18)';ctx.fill();ctx.strokeStyle='#facc15';ctx.lineWidth=1.8;ctx.stroke();"
               << "ctx.beginPath();ctx.arc(h.mx,h.my,3.5,0,Math.PI*2);ctx.fillStyle='#facc15';ctx.fill();"
               << "ctx.strokeStyle='#0f172a';ctx.lineWidth=1.2;ctx.stroke();"
               << "const l1=`X: ${h.wx.toFixed(3)} m  |  Y: ${h.wy.toFixed(3)} m`;"
               << "const dTag=Math.abs(h.dz)<0.0005?'零界':((h.dz>0?'挖 +':'填 ')+h.dz.toFixed(3)+' m');"
               << "const l2=`实测 Z: ${h.wz.toFixed(3)} m  ·  设计 H: ${h.desZ.toFixed(3)} m  ·  ${dTag}`;"
               << "ctx.font='11.5px ui-monospace,SFMono-Regular,Menlo,Consolas,sans-serif';"
               << "const bw=Math.min(cv.width-20,Math.max(ctx.measureText(l1).width,ctx.measureText(l2).width)+20);"
               << "const bh=40,bx=Math.max(10,cv.width-bw-10),by=Math.max(38,cv.height-bh-10);"
               << "ctx.fillStyle='rgba(15,20,27,0.90)';ctx.fillRect(bx,by,bw,bh);"
               << "ctx.strokeStyle=h.dz>=0?'rgba(239,83,80,0.88)':'rgba(41,182,246,0.88)';ctx.lineWidth=1.2;ctx.strokeRect(bx,by,bw,bh);"
               << "ctx.fillStyle='#cbd5e1';ctx.fillText(l1,bx+10,by+16);"
               << "ctx.fillStyle='#f8fafc';ctx.fillText(l2,bx+10,by+32);}"
               << "function draw(){"
               << "const bg=ctx.createLinearGradient(0,0,0,cv.height);bg.addColorStop(0,'#172231');bg.addColorStop(1,'#0f141b');"
               << "ctx.fillStyle=bg;ctx.fillRect(0,0,cv.width,cv.height);screenTris=[];"
               << "if(viewMode==='2d'){"
               << "const sc2d=Math.min((cv.width-48)/Math.max(1e-3,M.sx),(cv.height-40)/Math.max(1e-3,M.sy))*zoom;"
               << "for(const v of M.t){const a=proj2d(v[0],v[1],sc2d),b=proj2d(v[3],v[4],sc2d),c=proj2d(v[6],v[7],sc2d);"
               << "const zAbs=M.cz+(v[2]+v[5]+v[8])/3;"
               << "ctx.beginPath();ctx.moveTo(a.x,a.y);ctx.lineTo(b.x,b.y);ctx.lineTo(c.x,c.y);ctx.closePath();"
               << "ctx.fillStyle=(colorMode==='dh')?colDh(v[9],1.0):colElev(zAbs,1.0);ctx.fill();"
               << "if(wire){ctx.strokeStyle='rgba(15,23,42,0.34)';ctx.lineWidth=0.6;ctx.stroke();}"
               << "screenTris.push({a,b,c,v});}"
               << "if(showPlane){const p0=proj2d(-0.5*M.sx,-0.5*M.sy,sc2d),p1=proj2d(0.5*M.sx,0.5*M.sy,sc2d);"
               << "ctx.save();ctx.setLineDash([6,4]);ctx.strokeStyle='rgba(56,189,248,0.85)';ctx.lineWidth=1.4;"
               << "ctx.strokeRect(Math.min(p0.x,p1.x),Math.min(p0.y,p1.y),Math.abs(p1.x-p0.x),Math.abs(p1.y-p0.y));ctx.restore();}"
               << "const b2t='2D 正射俯视 · 拖拽平移 · 悬停拾取 · N ↑';ctx.font='11px sans-serif';"
               << "const b2w=Math.min(cv.width-24,ctx.measureText(b2t).width+16);"
               << "ctx.fillStyle='rgba(15,23,42,0.78)';ctx.fillRect(12,10,b2w,22);ctx.strokeStyle='#334155';ctx.strokeRect(12,10,b2w,22);"
               << "ctx.fillStyle='#e2e8f0';ctx.fillText(b2t,20,25);"
               << "drawHoverOverlay();return;}"
               << "const scBase=calc3dScale();"
               << "const arr=[];"
               << "for(const v of M.t){const a=proj3d(v[0],v[1],v[2],scBase),b=proj3d(v[3],v[4],v[5],scBase),c=proj3d(v[6],v[7],v[8],scBase);"
               << "const zAbs=M.cz+(v[2]+v[5]+v[8])/3,sh=triShade(v);"
               << "arr.push({p:0,a,b,c,v,d:(a.d+b.d+c.d)/3,col:(colorMode==='dh')?colDh(v[9],sh):colElev(zAbs,sh)});}"
               << "if(showPlane){const N=8,grid=[];"
               << "for(let j=0;j<=N;j++){const row=[],vv=j/N,yy=(vv-0.5)*M.sy;"
               << "for(let i=0;i<=N;i++){const uu=i/N,xx=(uu-0.5)*M.sx;"
               << "const zz=(1-uu)*(1-vv)*M.dp[0]+uu*(1-vv)*M.dp[1]+uu*vv*M.dp[2]+(1-uu)*vv*M.dp[3];"
               << "row.push(proj3d(xx,yy,zz,scBase));}grid.push(row);}"
               << "for(let j=0;j<N;j++){for(let i=0;i<N;i++){const q0=grid[j][i],q1=grid[j][i+1],q2=grid[j+1][i+1],q3=grid[j+1][i];"
               << "arr.push({p:1,q0,q1,q2,q3,d:(q0.d+q1.d+q2.d+q3.d)*0.25});}}}"
               << "arr.sort((u,v)=>u.d-v.d);"
               << "for(const it of arr){if(it.p===0){ctx.beginPath();ctx.moveTo(it.a.x,it.a.y);ctx.lineTo(it.b.x,it.b.y);ctx.lineTo(it.c.x,it.c.y);ctx.closePath();"
               << "ctx.fillStyle=it.col;ctx.fill();if(wire){ctx.strokeStyle='rgba(15,23,42,0.32)';ctx.lineWidth=0.6;ctx.stroke();}"
               << "screenTris.push({a:it.a,b:it.b,c:it.c,v:it.v});}"
               << "else{ctx.beginPath();ctx.moveTo(it.q0.x,it.q0.y);ctx.lineTo(it.q1.x,it.q1.y);ctx.lineTo(it.q2.x,it.q2.y);ctx.lineTo(it.q3.x,it.q3.y);ctx.closePath();"
               << "ctx.fillStyle='rgba(56,189,248,0.23)';ctx.fill();ctx.strokeStyle='rgba(125,211,252,0.48)';ctx.lineWidth=0.7;ctx.stroke();}}"
               << "const b3t=activePreset==='long'?'3D 长轴纵览 · 拖拽旋转 · 悬停拾取':'3D 鸟瞰透视 · 拖拽旋转 · 悬停拾取';ctx.font='11px sans-serif';"
               << "const b3w=Math.min(cv.width-24,ctx.measureText(b3t).width+16);"
               << "ctx.fillStyle='rgba(15,23,42,0.78)';ctx.fillRect(12,10,b3w,22);ctx.strokeStyle='#334155';ctx.strokeRect(12,10,b3w,22);"
               << "ctx.fillStyle='#e2e8f0';ctx.fillText(b3t,20,25);"
               << "drawHoverOverlay();}"
               << "function syncUI(){"
               << "const b3=document.getElementById('tin-mode-3d'),b2=document.getElementById('tin-mode-2d'),bl=document.getElementById('tin-mode-long');"
               << "b3.style.background=activePreset==='3d'?'#3b82f6':'#1b2330';b3.style.color=activePreset==='3d'?'#fff':'#cbd5e1';"
               << "b2.style.background=activePreset==='2d'?'#3b82f6':'#1b2330';b2.style.color=activePreset==='2d'?'#fff':'#cbd5e1';"
               << "bl.style.background=activePreset==='long'?'#3b82f6':'#1b2330';bl.style.color=activePreset==='long'?'#fff':'#cbd5e1';"
               << "const cd=document.getElementById('tin-col-dh'),ce=document.getElementById('tin-col-elev');"
               << "cd.style.background=colorMode==='dh'?'#0284c7':'#1b2330';cd.style.color=colorMode==='dh'?'#fff':'#cbd5e1';"
               << "ce.style.background=colorMode==='elev'?'#0284c7':'#1b2330';ce.style.color=colorMode==='elev'?'#fff':'#cbd5e1';"
               << "document.getElementById('tin-plane').checked=showPlane;"
               << "document.getElementById('tin-wire').checked=wire;"
               << "const lt=document.getElementById('tin-leg-title'),ll=document.getElementById('tin-leg-lo'),lm=document.getElementById('tin-leg-mid'),lh=document.getElementById('tin-leg-hi'),lb=document.getElementById('tin-leg-bar');"
               << "if(colorMode==='dh'){lt.textContent='挖填高差图例';ll.textContent='填 -'+M.dh.toFixed(2)+' m';ll.style.color='#29b6f6';"
               << "lm.textContent='零界';lh.textContent='挖 +'+M.dh.toFixed(2)+' m';lh.style.color='#ef5350';"
               << "lb.style.background='linear-gradient(90deg,#29b6f6 0%,#93c5fd 38%,#e2e8f0 50%,#fca5a5 62%,#ef5350 100%)';}"
               << "else{lt.textContent='实测高程图例';ll.textContent=M.zmin.toFixed(2)+' m';ll.style.color='#60a5fa';"
               << "lm.textContent=((M.zmin+M.zmax)*0.5).toFixed(2)+' m';lh.textContent=M.zmax.toFixed(2)+' m';lh.style.color='#f87171';"
               << "lb.style.background='linear-gradient(90deg,#1d4ed8 0%,#10b981 35%,#f59e0b 70%,#dc2626 100%)';}"
               << "document.getElementById('tin-leg-plane').style.opacity=showPlane?'1':'0.42';"
               << "document.getElementById('tin-zex-val').textContent=Math.round(zex)+'×';}"
               << "function goPreset(p){"
               << "if(p==='2d'){activePreset='2d';syncUI();"
               << "if(viewMode==='3d'){animateCam({pitch:1.50,zoom:1.05},220,()=>{viewMode='2d';panX=0;panY=0;zoom=1.0;});}"
               << "else{animateCam({panX:0,panY:0,zoom:1.0},220);}}"
               << "else if(p==='long'){const from2d=(viewMode==='2d');viewMode='3d';activePreset='long';if(from2d){pitch=1.42;}syncUI();"
               << "animateCam({yaw:longYaw,pitch:0.44,zoom:1.12,panX:0,panY:0},320);}"
               << "else if(p==='reset'){const from2d=(viewMode==='2d');viewMode='3d';activePreset='3d';if(from2d){pitch=1.42;}syncUI();"
               << "animateCam({yaw:defYaw,pitch:0.62,zoom:1.05,zex:6,panX:0,panY:0},340);}"
               << "else{const from2d=(viewMode==='2d');viewMode='3d';activePreset='3d';if(from2d){pitch=1.42;}syncUI();"
               << "animateCam({yaw:-0.62,pitch:0.62,zoom:1.05,panX:0,panY:0},320);}}"
               << "cv.addEventListener('pointerdown',e=>{cancelAnim();drag=true;hoverPick=null;lx=e.clientX;ly=e.clientY;cv.style.cursor='grabbing';cv.setPointerCapture(e.pointerId);draw();});"
               << "cv.addEventListener('pointermove',e=>{"
               << "if(drag){const dx=e.clientX-lx,dy=e.clientY-ly;lx=e.clientX;ly=e.clientY;"
               << "if(viewMode==='2d'){const s=cv.width/Math.max(1,cv.clientWidth);panX+=dx*s;panY+=dy*s;}"
               << "else{yaw+=dx*0.008;pitch=Math.max(0.08,Math.min(1.52,pitch+dy*0.008));}draw();return;}"
               << "if(animId)return;const rc=cv.getBoundingClientRect();"
               << "const mx=(e.clientX-rc.left)*cv.width/Math.max(1,rc.width);"
               << "const my=(e.clientY-rc.top)*cv.height/Math.max(1,rc.height);"
               << "hoverPick=pickAt(mx,my);draw();});"
               << "cv.addEventListener('pointerup',()=>{drag=false;cv.style.cursor='grab';});"
               << "cv.addEventListener('pointerleave',()=>{if(hoverPick){hoverPick=null;draw();}});"
               << "cv.addEventListener('wheel',e=>{e.preventDefault();cancelAnim();hoverPick=null;zoom=Math.max(0.45,Math.min(4.5,zoom*(e.deltaY>0?0.92:1.09)));draw();},{passive:false});"
               << "document.getElementById('tin-mode-3d').addEventListener('click',()=>goPreset('3d'));"
               << "document.getElementById('tin-mode-2d').addEventListener('click',()=>goPreset('2d'));"
               << "document.getElementById('tin-mode-long').addEventListener('click',()=>goPreset('long'));"
               << "document.getElementById('tin-col-dh').addEventListener('click',()=>{colorMode='dh';syncUI();draw();});"
               << "document.getElementById('tin-col-elev').addEventListener('click',()=>{colorMode='elev';syncUI();draw();});"
               << "document.getElementById('tin-plane').addEventListener('change',e=>{showPlane=e.target.checked;syncUI();draw();});"
               << "document.getElementById('tin-wire').addEventListener('change',e=>{wire=e.target.checked;syncUI();draw();});"
               << "document.getElementById('tin-zex').addEventListener('input',e=>{cancelAnim();zex=Number(e.target.value);syncUI();draw();});"
               << "document.getElementById('tin-reset').addEventListener('click',()=>goPreset('reset'));"
               << "window.addEventListener('keydown',e=>{"
               << "if(e.ctrlKey||e.metaKey||e.altKey)return;"
               << "const el=e.target,tag=(el&&el.tagName)?el.tagName.toUpperCase():'';"
               << "const tp=(el&&el.type)?String(el.type).toLowerCase():'';"
               << "if(tag==='TEXTAREA'||tag==='SELECT'||(el&&el.isContentEditable)||(tag==='INPUT'&&tp!=='checkbox'&&tp!=='button'&&tp!=='range'))return;"
               << "const k=String(e.key||'').toLowerCase();"
               << "if(k==='1'){goPreset('3d');}"
               << "else if(k==='2'){goPreset('2d');}"
               << "else if(k==='3'){goPreset('long');}"
               << "else if(k==='r'){goPreset('reset');}"
               << "else if(k==='p'){showPlane=!showPlane;syncUI();draw();}"
               << "else if(k==='c'){colorMode=(colorMode==='dh')?'elev':'dh';syncUI();draw();}"
               << "else if(k==='w'){wire=!wire;syncUI();draw();}});"
               << "window.__tinRedraw=draw;syncUI();draw();})();</script>";
        }
    }

    if (grade_opt) {
        double max_c = std::max({safe_num(grade_opt->flat_balance.total_cost),
                                 safe_num(grade_opt->best_fit.total_cost),
                                 safe_num(grade_opt->optimized.total_cost),
                                 1.0});
        auto bar_w = [&](double c) { return 420.0 * std::clamp(safe_num(c) / max_c, 0.0, 1.0); };
        const double bw_flat = bar_w(grade_opt->flat_balance.total_cost);
        const double bw_best = bar_w(grade_opt->best_fit.total_cost);
        const double bw_opt = bar_w(grade_opt->optimized.total_cost);
        os << "<h2>1. 设计面-土方调配联合费用优化对照</h2>"
           << "<svg width=\"660\" height=\"126\" viewBox=\"0 0 660 126\" role=\"img\" aria-label=\"费用优化对照\" style=\"background:#fff;border:1px solid #cbd5e1;border-radius:8px;padding:6px\">"
           << "<text x=\"10\" y=\"28\" font-size=\"12\" fill=\"#334155\">平场平衡</text>"
           << "<rect x=\"120\" y=\"14\" width=\"" << fmt2(bw_flat) << "\" height=\"20\" fill=\"#94a3b8\" rx=\"3\"/>"
           << "<text x=\"" << fmt2(128.0 + bw_flat) << "\" y=\"28\" font-size=\"12\">¥" << fmt2(grade_opt->flat_balance.total_cost) << "</text>"
           << "<text x=\"10\" y=\"66\" font-size=\"12\" fill=\"#334155\">最小二乘</text>"
           << "<rect x=\"120\" y=\"52\" width=\"" << fmt2(bw_best) << "\" height=\"20\" fill=\"#3b82f6\" rx=\"3\"/>"
           << "<text x=\"" << fmt2(128.0 + bw_best) << "\" y=\"66\" font-size=\"12\">¥" << fmt2(grade_opt->best_fit.total_cost) << "</text>"
           << "<text x=\"10\" y=\"104\" font-size=\"12\" font-weight=\"700\" fill=\"#15803d\">AI 联合最优</text>"
           << "<rect x=\"120\" y=\"90\" width=\"" << fmt2(bw_opt) << "\" height=\"20\" fill=\"#16a34a\" rx=\"3\"/>"
           << "<text x=\"" << fmt2(128.0 + bw_opt) << "\" y=\"104\" font-size=\"12\" font-weight=\"700\">¥" << fmt2(grade_opt->optimized.total_cost) << " (省 " << fmt2(grade_opt->savings_pct_vs_flat) << "%)</text>"
           << "</svg>";

        os << "<table><tr><th>方案</th><th>H0 (m)</th><th>ix / iy (%)</th><th>挖方 (m³)</th><th>填方 (m³)</th><th>总费用 (元)</th></tr>";
        auto trow = [&](const GradePlanSummary& s) {
            os << "<tr><td>" << esc(s.label) << "</td><td>" << fmt2(s.plane.h0) << "</td><td>"
               << fmt2(s.plane.slope_x) << " / " << fmt2(s.plane.slope_y) << "</td><td>"
               << fmt2(s.cut_volume) << "</td><td>" << fmt2(s.fill_volume) << "</td><td><b>" << fmt2(s.total_cost) << "</b></td></tr>";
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
            constexpr size_t kMaxHtmlAnomalies = 5000;
            const size_t show_n = std::min(health->anomalies.size(), kMaxHtmlAnomalies);
            for (size_t i = 0; i < show_n; ++i) {
                const auto& a = health->anomalies[i];
                os << "<tr><td>" << esc(a.point_id) << "</td><td>" << fmt2(a.x) << "</td><td>" << fmt2(a.y)
                   << "</td><td>" << fmt2(a.z) << "</td><td>" << fmt2(a.expected_z) << "</td><td>" << fmt2(a.residual)
                   << "</td><td>" << esc(a.reason) << "</td></tr>";
            }
            if (health->anomalies.size() > show_n) {
                os << "<tr><td colspan=\"7\">仅展示前 " << show_n << " 条异常记录（共 "
                   << health->anomalies.size() << " 条）</td></tr>";
            }
            os << "</table>";
        }
    }

    if (uncertainty) {
        os << "<h2>3. 不确定度评定、解析雅可比敏感度与补测推荐</h2><p>" << esc(uncertainty->summary) << "</p>";
        if (std::isfinite(uncertainty->jacobian_alpha_norm_m2) && uncertainty->jacobian_alpha_norm_m2 > 0.0) {
            const double corr_l = safe_num(uncertainty->jacobian_corr_length_m);
            os << "<div class=\"grid\">"
               << "<div class=\"card\"><div class=\"k\">解析雅可比净方 95% CI</div><div class=\"v\">±"
               << fmt2(uncertainty->jacobian_net_ci95_m3) << " m³</div></div>"
               << "<div class=\"card\"><div class=\"k\">体敏度耦合范数 ‖α‖₂</div><div class=\"v\">"
               << fmt2(uncertainty->jacobian_alpha_norm_m2) << " m²</div></div>"
               << "<div class=\"card\"><div class=\"k\">IDW 边口放大系数</div><div class=\"v\">"
               << fmt2(uncertainty->jacobian_idw_amplification) << "×</div></div>"
               << "<div class=\"card\"><div class=\"k\">高程精度 / 空间相关长</div><div class=\"v\" style=\"font-size:16px\">σz="
               << fmt2(uncertainty->measure_sigma) << " m / ";
            if (corr_l > 1e-6) {
                os << "L=" << fmt2(corr_l) << " m";
            } else {
                os << "i.i.d.";
            }
            os << "</div></div>"
               << "</div>";
            append_thin_layer_html_cards(os, *uncertainty);
            if (!uncertainty->top_sensitive_points.empty()) {
                os << "<table><tr><th>排名</th><th>高敏测点</th><th>X (m)</th><th>Y (m)</th><th>∂V_net/∂z (m²)</th><th>∂V_cut/∂z (m²)</th><th>方差贡献占比 (%)</th></tr>";
                for (size_t si = 0; si < uncertainty->top_sensitive_points.size(); ++si) {
                    const auto& sp = uncertainty->top_sensitive_points[si];
                    os << "<tr><td>#" << (si + 1) << "</td><td><b>" << esc(sp.point_id) << "</b></td><td>"
                       << fmt2(sp.x) << "</td><td>" << fmt2(sp.y) << "</td><td>" << fmt2(sp.d_net_dz) << "</td><td>"
                       << fmt2(sp.d_cut_dz) << "</td><td>" << fmt2(sp.variance_share_pct) << "%</td></tr>";
                }
                os << "</table>";
            }
        } else {
            append_thin_layer_html_cards(os, *uncertainty);
        }
        if (!uncertainty->recommendations.empty()) {
            os << "<table><tr><th>序号</th><th>X</th><th>Y</th><th>预估 Z</th><th>预计降误差</th><th>推荐理由</th></tr>";
            for (const auto& r : uncertainty->recommendations) {
                os << "<tr><td>#" << r.rank << "</td><td>" << fmt2(r.x) << "</td><td>" << fmt2(r.y)
                   << "</td><td>" << fmt2(r.estimated_z) << "</td><td>" << fmt2(r.expected_error_drop)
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
           << "<tr><td>设计标高 (m)</td><td>" << fmt2(stepped->single_pad_elevation)
           << "</td><td>H1=" << fmt2(stepped->bench1_elevation) << " / H2=" << fmt2(stepped->bench2_elevation) << "</td></tr>"
           << "<tr><td>土方及挡墙造价 (元)</td><td>" << fmt2(stepped->single_pad_cost)
           << "</td><td><b>" << fmt2(stepped->total_cost) << "</b> (省 " << fmt2(stepped->savings_pct) << "%)</td></tr></table>";
    }

    if (fleet) {
        os << "<h2>7. 施工机械排班与工期台班</h2>"
           << "<p>" << esc(fleet->summary) << "</p>"
           << "<table><tr><th>挖机 (台)</th><th>自卸车 (辆)</th><th>压实机组 (套)</th><th>平均运距 (m)</th><th>预计工期 (天)</th><th>机械台班费 (元)</th></tr>"
           << "<tr><td>" << fleet->excavators_needed << "</td><td>" << fleet->trucks_needed
           << "</td><td>" << fleet->compaction_sets << "</td><td>" << fmt2(fleet->avg_haul_dist_m)
           << "</td><td>" << fmt2(fleet->estimated_days) << "</td><td><b>" << fmt2(fleet->total_machine_cost)
           << "</b></td></tr></table>";
    }

    if (pareto && !pareto->plans.empty()) {
        os << "<h2>8. 多目标 Pareto 设计面比选方案集</h2>"
           << "<p>" << esc(pareto->summary) << "</p>"
           << "<table><tr><th>策略标签</th><th>H0(m)</th><th>坡度(%)</th><th>挖+填总方量(m³)</th><th>最大挖/填深(m)</th><th>综合成本(元)</th></tr>";
        for (const auto& p : pareto->plans) {
            os << "<tr><td>" << esc(p.tag) << "</td><td>" << fmt2(p.summary.plane.h0)
               << "</td><td>" << fmt2(p.slope_pct) << "</td><td>" << fmt2(p.total_moved_volume)
               << "</td><td>" << fmt2(p.max_cut_depth) << " / " << fmt2(p.max_fill_depth)
               << "</td><td><b>" << fmt2(p.summary.total_cost) << "</b></td></tr>";
        }
        os << "</table>";
    }

    if (multi_bench && multi_bench->bench_count >= 2) {
        os << "<h2>9. 主坡向自适应多级台阶 DP 优化</h2>"
           << "<p>" << esc(multi_bench->summary) << "</p>"
           << "<table><tr><th>台号</th><th>设计标高(m)</th><th>面积(m²)</th><th>挖方(m³)</th><th>填方(m³)</th></tr>";
        for (const auto& bz : multi_bench->benches) {
            os << "<tr><td>第" << bz.index << "级</td><td>" << fmt2(bz.elevation)
               << "</td><td>" << fmt2(bz.area) << "</td><td>" << fmt2(bz.cut_volume)
               << "</td><td>" << fmt2(bz.fill_volume) << "</td></tr>";
        }
        os << "</table>";
    }

    if (geo_strata && !geo_strata->strata.empty()) {
        os << "<h2>10. 三维岩土分层算量与开挖造价</h2>"
           << "<p>" << esc(geo_strata->summary) << "</p>"
           << "<table><tr><th>岩土层</th><th>深度区间(m)</th><th>自然方(m³)</th><th>松散方(m³)</th><th>单价(元/m³)</th><th>造价(元)</th></tr>";
        for (const auto& s : geo_strata->strata) {
            os << "<tr><td>" << esc(s.name) << "</td><td>" << fmt2(s.depth_from_m) << "~" << fmt2(s.depth_to_m)
               << "</td><td>" << fmt2(s.natural_volume_m3) << "</td><td>" << fmt2(s.loose_volume_m3)
               << "</td><td>" << fmt2(s.unit_cost_per_m3) << "</td><td><b>" << fmt2(s.subtotal_cost) << "</b></td></tr>";
        }
        os << "</table>";
    }

    if (bishop && std::isfinite(bishop->fs_min) && bishop->fs_min > 0.0) {
        os << "<h2>11. 边坡圆弧稳定分析 (Bishop 简化法)</h2>"
           << "<p>" << esc(bishop->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">最小安全系数 Fs</div><div class=\"v\">" << fmt2(bishop->fs_min) << "</div></div>"
           << "<div class=\"card\"><div class=\"k\">滑弧半径 R</div><div class=\"v\">" << fmt2(bishop->crit_radius) << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">入坡/出坡 X</div><div class=\"v\">" << fmt2(bishop->entry_x) << " ~ " << fmt2(bishop->exit_x) << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">稳定等级</div><div class=\"v\" style=\"font-size:14px\">" << esc(bishop->grade) << "</div></div>"
           << "</div>";
    }

    if (stormwater && std::isfinite(stormwater->peak_discharge_m3s) && stormwater->peak_discharge_m3s > 0.0) {
        os << "<h2>12. 流域排洪与涵洞水力设计 (Rational + Manning)</h2>"
           << "<p>" << esc(stormwater->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">设计洪峰流量 Qp</div><div class=\"v\">" << fmt2(stormwater->peak_discharge_m3s) << " m³/s</div></div>"
           << "<div class=\"card\"><div class=\"k\">推荐圆管涵</div><div class=\"v\">DN" << stormwater->culvert_dn_mm << "</div></div>"
           << "<div class=\"card\"><div class=\"k\">梯形边沟 b×H</div><div class=\"v\">" << fmt2(stormwater->ditch_bottom_width_m) << "×" << fmt2(stormwater->ditch_depth_m) << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">汇流历时 / 盆地</div><div class=\"v\">" << fmt2(stormwater->tc_min) << " min / " << stormwater->basin_count << " 处</div></div>"
           << "</div>";
    }

    if (carbon) {
        os << "<h2>13. 绿色施工碳排放与借弃土平衡 (ESG)</h2>"
           << "<p>" << esc(carbon->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">场内回用 (压实)</div><div class=\"v\">" << fmt2(carbon->internal_reuse_m3) << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">外部借土 / 弃土</div><div class=\"v\" style=\"font-size:16px\">借 " << fmt2(carbon->external_borrow_m3) << " / 弃 " << fmt2(carbon->external_spoil_m3) << "</div></div>"
           << "<div class=\"card\"><div class=\"k\">全周期总油耗</div><div class=\"v\">" << fmt2(carbon->total_diesel_l) << " L</div></div>"
           << "<div class=\"card\"><div class=\"k\">碳排放当量</div><div class=\"v\" style=\"color:#0f766e\">" << fmt2(carbon->total_co2e_ton) << " tCO2e</div></div>"
           << "</div>";
    }

    if (storage && !storage->points.empty()) {
        os << "<h2>14. 调蓄池/库容-面积-水位曲线</h2>"
           << "<p>" << esc(storage->summary) << "</p>"
           << "<table><tr><th>水位高程(m)</th><th>淹没面积(m²)</th><th>累计库容(m³)</th></tr>";
        size_t step = std::max<size_t>(1, storage->points.size() / 6);
        for (size_t i = 0; i < storage->points.size(); i += step) {
            const auto& sp = storage->points[i];
            os << "<tr><td>" << fmt2(sp.elevation) << "</td><td>" << fmt2(sp.flooded_area_m2)
               << "</td><td><b>" << fmt2(sp.storage_volume_m3) << "</b></td></tr>";
        }
        os << "</table>";
    }

    if (pad && std::isfinite(pad->pad_area_m2) && pad->pad_area_m2 > 0.0) {
        os << "<h2>15. 建筑场坪放坡与正负零优化 (Building Pad)</h2>"
           << "<p>" << esc(pad->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">优化正负零 FFE</div><div class=\"v\">" << fmt2(pad->ffe_elevation) << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">场坪 / 扰动面积</div><div class=\"v\" style=\"font-size:16px\">" << fmt2(pad->pad_area_m2) << " / " << fmt2(pad->disturbed_area_m2) << " m²</div></div>"
           << "<div class=\"card\"><div class=\"k\">总挖方 (含坡)</div><div class=\"v\" style=\"color:#dc2626\">" << fmt2(pad->total_cut_m3) << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">总填方 (含坡)</div><div class=\"v\" style=\"color:#0284c7\">" << fmt2(pad->total_fill_m3) << " m³</div></div>"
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
           << fmt2(trench->total_length_m) << " m / " << fmt2(trench->avg_depth_m) << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">开挖 / 回填方量</div><div class=\"v\" style=\"font-size:16px\">"
           << fmt2(trench->excavation_m3) << " / " << fmt2(trench->backfill_m3) << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">多余弃土 / 垫层</div><div class=\"v\" style=\"font-size:16px\">"
           << fmt2(trench->spoil_m3) << " / " << fmt2(trench->bedding_m3) << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">双侧支护面积</div><div class=\"v\">" << fmt2(trench->shoring_area_m2) << " m²</div></div>"
           << "</div>";
    }

    if (progress && std::isfinite(progress->evaluated_area_m2) && progress->evaluated_area_m2 > 0.0) {
        os << "<h2>18. 两期实测地形动态进度结算与超挖审计</h2>"
           << "<p>" << esc(progress->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">总体完工率</div><div class=\"v\">" << fmt2(progress->overall_completion_pct) << "%</div></div>"
           << "<div class=\"card\"><div class=\"k\">应结算挖方 / 填方</div><div class=\"v\" style=\"font-size:16px\">"
           << fmt2(progress->payable_cut_m3) << " / " << fmt2(progress->payable_fill_m3) << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">核减超挖 / 超填</div><div class=\"v\" style=\"color:#dc2626;font-size:16px\">"
           << fmt2(progress->over_cut_m3) << " / " << fmt2(progress->over_fill_m3) << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">阶段应付工程款</div><div class=\"v\">¥" << fmt2(progress->stage_payable_cost) << "</div></div>"
           << "</div>";
    }

    if (stockpile && std::isfinite(stockpile->footprint_area_m2) && stockpile->footprint_area_m2 > 0.0) {
        os << "<h2>19. 料堆/渣土堆体体积与价值测算</h2>"
           << "<p>" << esc(stockpile->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">净堆体积</div><div class=\"v\">" << fmt2(stockpile->volume_above_m3) << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">坡脚面积 / 最大堆高</div><div class=\"v\" style=\"font-size:16px\">"
           << fmt2(stockpile->footprint_area_m2) << " m² / " << fmt2(stockpile->max_height_m) << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">估算质量</div><div class=\"v\">" << fmt2(stockpile->mass_ton) << " t</div></div>"
           << "<div class=\"card\"><div class=\"k\">估算货值</div><div class=\"v\">¥" << fmt2(stockpile->estimated_value) << "</div></div>"
           << "</div>";
    }

    const bool has_solar = (solar && std::isfinite(solar->total_area_m2) && solar->total_area_m2 > 0.0);
    if ((viewshed && !viewshed->rays.empty()) || has_solar) {
        os << "<h2>20. 三维通视视域与光伏场区坡向适建性</h2><div class=\"grid\">";
        if (viewshed && !viewshed->rays.empty()) {
            os << "<div class=\"card\"><div class=\"k\">360° 视域可视率</div><div class=\"v\">"
               << fmt2(viewshed->visible_ratio_pct) << "%</div></div>"
               << "<div class=\"card\"><div class=\"k\">可视面积</div><div class=\"v\">"
               << fmt2(viewshed->visible_area_m2) << " m²</div></div>";
        }
        if (has_solar) {
            os << "<div class=\"card\"><div class=\"k\">A+B 优等适建占比 (" << esc(solar->dominant_aspect)
               << ")</div><div class=\"v\">" << fmt2(solar->optimal_area_pct) << "%</div></div>"
               << "<div class=\"card\"><div class=\"k\">光伏装机 / 年发电</div><div class=\"v\" style=\"font-size:16px\">"
               << fmt2(solar->installable_mwp) << " MWp / " << fmt2(solar->annual_mwh) << " MWh</div></div>";
        }
        os << "</div>";
    }

    if (flood && std::isfinite(flood->total_area_m2) && flood->total_area_m2 > 0.0) {
        os << "<h2>21. 洪水淹没演进与水深风险分级</h2>"
           << "<p>" << esc(flood->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">设定蓄洪水位</div><div class=\"v\">" << fmt2(flood->water_level_m) << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">淹没面积 / 占比</div><div class=\"v\" style=\"font-size:16px\">"
           << fmt2(flood->flooded_area_m2) << " m² (" << fmt2(flood->flooded_ratio_pct) << "%)</div></div>"
           << "<div class=\"card\"><div class=\"k\">总蓄洪量</div><div class=\"v\" style=\"color:#0284c7\">" << fmt2(flood->flood_volume_m3) << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">最大 / 均淹没深</div><div class=\"v\" style=\"font-size:16px\">"
           << fmt2(flood->max_depth_m) << " / " << fmt2(flood->mean_depth_m) << " m</div></div>"
           << "</div>";
    }

    if (phasing && !phasing->phases.empty()) {
        os << "<h2>22. 分期分区施工计划与累计 S 曲线</h2>"
           << "<p>" << esc(phasing->summary) << "</p>"
           << "<table><tr><th>期数</th><th>挖方(m³)</th><th>填方(m³)</th><th>工期(天)</th><th>累计进度</th><th>累计直接费</th></tr>";
        for (const auto& ph : phasing->phases) {
            os << "<tr><td>" << esc(ph.name) << "</td><td>" << fmt2(ph.cut_m3) << "</td><td>" << fmt2(ph.fill_m3)
               << "</td><td>" << fmt2(ph.duration_days) << "</td><td><b>" << fmt2(ph.cum_volume_pct)
               << "%</b></td><td>¥" << fmt2(ph.cum_cost) << "</td></tr>";
        }
        os << "</table>";
    }

    if (borehole && borehole->borehole_count > 0) {
        os << "<h2>23. 地质钻孔 IDW 三维基岩面与石方爆破算量</h2>"
           << "<p>" << esc(borehole->summary) << "</p>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">一般土方开挖</div><div class=\"v\">" << fmt2(borehole->soil_cut_m3) << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">风化岩开挖</div><div class=\"v\">" << fmt2(borehole->weathered_rock_cut_m3) << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">坚硬岩爆破 (" << fmt2(borehole->hard_rock_ratio_pct) << "%)</div><div class=\"v\" style=\"color:#dc2626\">"
           << fmt2(borehole->hard_rock_cut_m3) << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">炮孔进尺 / 总造价</div><div class=\"v\" style=\"font-size:16px\">"
           << fmt2(borehole->blast_drill_meters) << " m / ¥" << fmt2(borehole->total_excavation_cost) << "</div></div>"
           << "</div>";
    }

    if (result && result->sections && !result->sections->stations.empty()) {
        const auto& sec = *result->sections;
        const double tin_net = safe_num(result->net_volume);
        const double sec_net = safe_num(sec.net_volume());
        const double dev_pct = (std::abs(tin_net) > 1e-6)
            ? safe_num((sec_net - tin_net) / std::abs(tin_net) * 100.0) : 0.0;
        os << "<h2>24. 平行横断面施工计量复核表 ("
           << (sec.used_prismoidal ? "辛普森棱柱体公式" : "平均断面公式") << ")</h2>"
           << "<div class=\"grid\">"
           << "<div class=\"card\"><div class=\"k\">断面数 / 间距</div><div class=\"v\" style=\"font-size:16px\">"
           << sec.stations.size() << " 条 / " << fmt2(sec.spacing) << " m</div></div>"
           << "<div class=\"card\"><div class=\"k\">断面法挖方</div><div class=\"v\" style=\"color:#dc2626\">"
           << fmt2(sec.total_cut) << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">断面法填方</div><div class=\"v\" style=\"color:#0284c7\">"
           << fmt2(sec.total_fill) << " m³</div></div>"
           << "<div class=\"card\"><div class=\"k\">与 TIN 净方偏差</div><div class=\"v\">"
           << (dev_pct >= 0.0 ? "+" : "") << fmt2(dev_pct) << "%</div></div>"
           << "</div>"
           << "<table><tr><th>桩号</th><th>里程(m)</th><th>有效宽(m)</th><th>挖面积(m²)</th><th>填面积(m²)</th><th>段挖方(m³)</th><th>段填方(m³)</th></tr>";
        const size_t max_rows = 60;
        const size_t step = (sec.stations.size() > max_rows) ? ((sec.stations.size() + max_rows - 1) / max_rows) : 1;
        for (size_t i = 0; i < sec.stations.size(); i += step) {
            const auto& st = sec.stations[i];
            os << "<tr><td><b>" << esc(st.name) << "</b></td><td>" << fmt2(st.offset) << "</td><td>"
               << fmt2(st.valid_width) << "</td><td>" << fmt2(st.cut_area) << "</td><td>" << fmt2(st.fill_area)
               << "</td><td>" << fmt2(st.seg_cut_vol) << "</td><td>" << fmt2(st.seg_fill_vol) << "</td></tr>";
        }
        os << "<tr><td><b>合计</b></td><td>" << fmt2(sec.total_length) << "</td><td>—</td><td>—</td><td>—</td><td><b>"
           << fmt2(sec.total_cut) << "</b></td><td><b>" << fmt2(sec.total_fill) << "</b></td></tr></table>";
    }

    os << "<footer class=\"rpt-foot\">"
       << "<span>编制：" << esc(TIN_CASS_COMPANY_STR) << " " << esc(TIN_CASS_AUTHOR_STR) << "</span>"
       << "<span>计算引擎：" << esc(TIN_CASS_EDITION_STR) << "</span>"
       << "</footer>";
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
    BufferedFileWriter w(utf8_path, true);
    w.write("项号,分部分项工程及费用名称,单位,工程量,综合单价(元),合价(元),工程备注\n");

    int idx = 1;
    double grand_total = 0.0;
    auto emit = [&](const std::string& name, const std::string& unit, double qty,
                    double price, double amt, const std::string& note, bool add_total = true) {
        w.append_int(idx++); w.put(',');
        w.write(csv_escape_field(name, true)); w.put(',');
        w.write(csv_escape_field(unit)); w.put(',');
        w.append_fixed(qty, 2); w.put(',');
        w.append_fixed(price, 2); w.put(',');
        w.append_fixed(amt, 2); w.put(',');
        w.write(csv_escape_field(note, true)); w.put('\n');
        if (add_total) {
            const double next_total = grand_total + safe_num(amt);
            if (std::isfinite(next_total)) grand_total = next_total;
        }
    };

    const double cut_vol = safe_num(result.total_cut);
    const double fill_vol = safe_num(result.total_fill);
    const double cut_rate = safe_num(costs.cut_unit_cost);
    const double fill_rate = safe_num(costs.fill_unit_cost);
    const double cut_amt = safe_num(cut_vol * cut_rate);
    const double fill_amt = safe_num(fill_vol * fill_rate);
    emit("场地平整一般土方开挖", "m3", cut_vol, cut_rate, cut_amt,
         "工程: " + project.project_name + " (TIN法计算面积 " + fmt2(result.computed_area) + " m2)");
    emit("场地土方回填分层碾压", "m3", fill_vol, fill_rate, fill_amt,
         "压实系数参考 " + fmt3(result.soil_balance.factors.compact));

    if (haul) {
        const double cross_haul = safe_num(haul->cross_zone_hauled);
        if (cross_haul > 1e-3) {
            const double avg_dist = safe_num(haul->avg_haul_distance);
            const double haul_rate = safe_num((avg_dist / 100.0) * safe_num(costs.haul_per_m3_100m));
            const double haul_amt = safe_num(cross_haul * haul_rate);
            emit("场内跨区平衡土方转运", "m3", cross_haul, haul_rate, haul_amt,
                 "加权平均运距 " + fmt1(avg_dist) + " m");
        }
        const double exp_surplus = safe_num(haul->export_surplus);
        if (exp_surplus > 1e-3) {
            const double exp_rate = safe_num(costs.export_unit_cost);
            emit("余土弃土外运消纳", "m3", exp_surplus, exp_rate, safe_num(exp_surplus * exp_rate),
                 "场内富余土方外运");
        }
        const double bor_deficit = safe_num(haul->borrow_deficit);
        if (bor_deficit > 1e-3) {
            const double bor_rate = safe_num(costs.borrow_unit_cost);
            emit("场外合格土源借土填筑", "m3", bor_deficit, bor_rate, safe_num(bor_deficit * bor_rate),
                 "场内亏缺土方外购/外借");
        }
    }

    if (slope && (safe_num(slope->slope_cut_volume) > 1e-3 || safe_num(slope->slope_fill_volume) > 1e-3)) {
        const double sc_vol = safe_num(slope->slope_cut_volume);
        const double sf_vol = safe_num(slope->slope_fill_volume);
        emit("周边边坡挖方修坡", "m3", sc_vol, cut_rate, safe_num(sc_vol * cut_rate),
             "边坡比 1:" + fmt2(slope->cut_ratio));
        emit("周边边坡填方刷坡压实", "m3", sf_vol, fill_rate, safe_num(sf_vol * fill_rate),
             "边坡比 1:" + fmt2(slope->fill_ratio));
    }

    if (stepped && safe_num(stepped->step_wall_cost) > 1e-3) {
        const double wall_area = safe_num(safe_num(stepped->split_length) * safe_num(stepped->step_height));
        emit("【比选参考】双级台阶挡墙/护坡支护", "m2", wall_area, safe_num(stepped->wall_cost_per_m2),
             safe_num(stepped->step_wall_cost), stepped->summary, false);
    }

    if (fleet && safe_num(fleet->total_machine_cost) > 1e-3) {
        const double est_days = safe_num(fleet->estimated_days);
        const double day_cost = safe_num(safe_num(fleet->total_machine_cost) / std::max(0.5, est_days));
        emit("【施工参考】土方机械集群台班租赁", "天", est_days, day_cost,
             safe_num(fleet->total_machine_cost), fleet->summary, false);
    }

    w.write("合计,\"直接工程费用汇总\",元,,,,");
    w.append_fixed(grand_total, 2);
    w.put('\n');
    w.write("落款,\"编制单位\",,,");
    w.write(TIN_CASS_COMPANY_STR);
    w.write(",,");
    w.write(TIN_CASS_EDITION_STR);
    w.put('\n');
    w.close();
}

void export_pareto_csv(const GradeParetoResult& pareto, const std::string& utf8_path) {
    if (pareto.plans.empty()) {
        throw std::runtime_error("没有可导出的 Pareto 多目标方案");
    }
    BufferedFileWriter w(utf8_path, true);
    w.write("方案标签,H0(m),X坡度(%),Y坡度(%),合成坡度(%),挖方(m³),填方(m³),总土方量(m³),最大挖深(m),最大填高(m),外运余土(m³),借土缺方(m³),综合成本(元)\n");
    for (const auto& p : pareto.plans) {
        w.write(csv_escape_field(p.tag, true)); w.put(',');
        w.append_fixed(p.summary.plane.h0, 3); w.put(',');
        w.append_fixed(p.summary.plane.slope_x, 3); w.put(',');
        w.append_fixed(p.summary.plane.slope_y, 3); w.put(',');
        w.append_fixed(p.slope_pct, 3); w.put(',');
        w.append_fixed(p.summary.cut_volume, 3); w.put(',');
        w.append_fixed(p.summary.fill_volume, 3); w.put(',');
        w.append_fixed(p.total_moved_volume, 3); w.put(',');
        w.append_fixed(p.max_cut_depth, 3); w.put(',');
        w.append_fixed(p.max_fill_depth, 3); w.put(',');
        w.append_fixed(p.summary.export_surplus, 3); w.put(',');
        w.append_fixed(p.summary.borrow_deficit, 3); w.put(',');
        w.append_fixed(p.summary.total_cost, 3); w.put('\n');
    }
    w.close();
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

    auto build_linear_ring = [](const std::vector<XY>& ring) -> json {
        std::vector<XY> valid;
        valid.reserve(ring.size());
        for (const auto& p : ring) {
            if (std::isfinite(p.x) && std::isfinite(p.y)) {
                valid.push_back(p);
            }
        }
        if (valid.size() < 3) return json::array();
        json coords = json::array();
        for (const auto& p : valid) {
            coords.push_back({safe_num(p.x), safe_num(p.y)});
        }
        if (valid.front().x != valid.back().x || valid.front().y != valid.back().y) {
            coords.push_back({safe_num(valid.front().x), safe_num(valid.front().y)});
        }
        return coords;
    };

    auto polygon_coords_from_ring = [&](const std::vector<XY>& ring,
                                        const std::vector<std::vector<XY>>* holes_ptr = nullptr) -> json {
        json ext_ring = build_linear_ring(ring);
        if (ext_ring.size() < 4) return json::array();
        json poly = json::array({std::move(ext_ring)});
        if (holes_ptr) {
            for (const auto& h : *holes_ptr) {
                json hr = build_linear_ring(h);
                if (hr.size() >= 4) {
                    poly.push_back(std::move(hr));
                }
            }
        }
        return poly;
    };

    json bnd_poly = polygon_coords_from_ring(project.boundary, &project.holes);
    if (!bnd_poly.empty()) {
        json props = {{"layer", "boundary"}, {"project", project.project_name}};
        if (result) {
            props["total_cut"] = safe_num(result->total_cut);
            props["total_fill"] = safe_num(result->total_fill);
            props["net_volume"] = safe_num(result->net_volume);
            props["computed_area"] = safe_num(result->computed_area);
        }
        features.push_back({
            {"type", "Feature"},
            {"geometry", {{"type", "Polygon"}, {"coordinates", std::move(bnd_poly)}}},
            {"properties", std::move(props)}
        });
    } else if (result) {
        features.push_back({
            {"type", "Feature"},
            {"geometry", nullptr},
            {"properties", {
                {"layer", "project_summary"},
                {"project", project.project_name},
                {"total_cut", safe_num(result->total_cut)},
                {"total_fill", safe_num(result->total_fill)},
                {"net_volume", safe_num(result->net_volume)},
                {"computed_area", safe_num(result->computed_area)}
            }}
        });
    }

    if (health) {
        for (const auto& a : health->anomalies) {
            if (!std::isfinite(a.x) || !std::isfinite(a.y)) continue;
            features.push_back({
                {"type", "Feature"},
                {"geometry", {{"type", "Point"}, {"coordinates", {safe_num(a.x), safe_num(a.y), safe_num(a.z)}}}},
                {"properties", {
                    {"layer", "anomaly"},
                    {"point_id", a.point_id},
                    {"expected_z", safe_num(a.expected_z)},
                    {"residual", safe_num(a.residual)},
                    {"reason", a.reason}
                }}
            });
        }
    }

    if (uncertainty) {
        for (const auto& r : uncertainty->recommendations) {
            if (!std::isfinite(r.x) || !std::isfinite(r.y)) continue;
            features.push_back({
                {"type", "Feature"},
                {"geometry", {{"type", "Point"}, {"coordinates", {safe_num(r.x), safe_num(r.y), safe_num(r.estimated_z)}}}},
                {"properties", {
                    {"layer", "survey_recommendation"},
                    {"rank", r.rank},
                    {"expected_error_drop", safe_num(r.expected_error_drop)},
                    {"reason", r.reason}
                }}
            });
        }
    }

    if (multi_bench && multi_bench->bench_count >= 2) {
        for (size_t i = 0; i < multi_bench->dividers.size(); ++i) {
            const auto& dv = multi_bench->dividers[i];
            if (!std::isfinite(dv.start.x) || !std::isfinite(dv.start.y) ||
                !std::isfinite(dv.end.x) || !std::isfinite(dv.end.y)) {
                continue;
            }
            features.push_back({
                {"type", "Feature"},
                {"geometry", {{"type", "LineString"},
                              {"coordinates", {{safe_num(dv.start.x), safe_num(dv.start.y)},
                                               {safe_num(dv.end.x), safe_num(dv.end.y)}}}}},
                {"properties", {
                    {"layer", "multi_bench_divider"},
                    {"step_height", safe_num(dv.step_height)},
                    {"wall_cost", safe_num(dv.wall_cost)}
                }}
            });
        }
    }

    if (corridor && corridor->stations.size() >= 2) {
        json line_coords = json::array();
        for (const auto& st : corridor->stations) {
            if (!std::isfinite(st.center.x) || !std::isfinite(st.center.y)) continue;
            line_coords.push_back({safe_num(st.center.x), safe_num(st.center.y), safe_num(st.design_z)});
        }
        if (line_coords.size() >= 2) {
            features.push_back({
                {"type", "Feature"},
                {"geometry", {{"type", "LineString"}, {"coordinates", std::move(line_coords)}}},
                {"properties", {
                    {"layer", "corridor_alignment"},
                    {"total_length", safe_num(corridor->total_length)},
                    {"grade_pct", safe_num(corridor->grade_pct)},
                    {"total_cut", safe_num(corridor->total_cut)},
                    {"total_fill", safe_num(corridor->total_fill)}
                }}
            });
        }
    }

    if (pit) {
        json pit_bot = polygon_coords_from_ring(pit->bottom_ring);
        if (!pit_bot.empty()) {
            features.push_back({
                {"type", "Feature"},
                {"geometry", {{"type", "Polygon"}, {"coordinates", std::move(pit_bot)}}},
                {"properties", {
                    {"layer", "pit_bottom"},
                    {"stage_count", pit->stage_count},
                    {"excavation_volume", safe_num(pit->excavation_volume)}
                }}
            });
            json pit_top = polygon_coords_from_ring(pit->top_ring);
            if (!pit_top.empty()) {
                features.push_back({
                    {"type", "Feature"},
                    {"geometry", {{"type", "Polygon"}, {"coordinates", std::move(pit_top)}}},
                    {"properties", {{"layer", "pit_top"}, {"top_area", safe_num(pit->top_area)}}}
                });
            }
        }
    }

    fc["features"] = std::move(features);
    write_utf8_text(utf8_path, fc.dump(2, ' ', false, json::error_handler_t::replace), false);
}

void save_rgba_png(const std::uint8_t* rgba, int width, int height, const std::string& utf8_path) {
    if (!rgba || width <= 0 || height <= 0) {
        throw std::runtime_error("无效的 PNG 图像尺寸或空像素缓冲");
    }
    if (width > 32768 || height > 32768 ||
        static_cast<std::uint64_t>(width) * static_cast<std::uint64_t>(height) > 100000000ULL) {
        throw std::runtime_error("PNG 图像尺寸超出安全编码上限");
    }
    size_t png_len = 0;
    UniqueMzBuf png_buf(tdefl_write_image_to_png_file_in_memory_ex(
        rgba, width, height, 4, &png_len, MZ_DEFAULT_LEVEL, MZ_FALSE));
    if (!png_buf || png_len == 0) {
        throw std::runtime_error("PNG 图像编码失败");
    }
    write_file_bytes(utf8_path, png_buf.get(), png_len);
}

void export_landxml_12(const ProjectData& project, const CalculationResult& result, const std::string& utf8_path) {
    struct Vtx { double x, y, z; };
    std::vector<Vtx> verts;
    std::vector<std::array<int, 3>> faces;
    std::unordered_map<CoordKey, int, CoordKeyHash> vmap;
    verts.reserve(result.triangles.size() / 2 + 16);
    faces.reserve(result.triangles.size());
    vmap.reserve(result.triangles.size() / 2 + 16);

    double origin_x = 0.0, origin_y = 0.0;
    bool has_origin = false;
    auto get_idx = [&](const SurveyPoint& p) -> int {
        double px = safe_num(p.x), py = safe_num(p.y), pz = safe_num(p.z);
        if (!has_origin) {
            origin_x = px;
            origin_y = py;
            has_origin = true;
        }
        CoordKey key{0, 0};
        if (!make_shifted_coord_key(px, py, origin_x, origin_y, 1000.0, key)) {
            verts.push_back(Vtx{px, py, pz});
            return static_cast<int>(verts.size());
        }
        auto [it, inserted] = vmap.emplace(key, static_cast<int>(verts.size()) + 1);
        if (!inserted) return it->second;
        verts.push_back(Vtx{px, py, pz});
        return it->second;
    };

    for (const auto& t : result.triangles) {
        if (t.is_boundary || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) || !std::isfinite(t.p0.z) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) || !std::isfinite(t.p1.z) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y) || !std::isfinite(t.p2.z)) {
            continue;
        }
        int i0 = get_idx(t.p0);
        int i1 = get_idx(t.p1);
        int i2 = get_idx(t.p2);
        if (i0 == i1 || i1 == i2 || i0 == i2) continue;
        faces.push_back({i0, i1, i2});
    }

    BufferedFileWriter w(utf8_path, false);
    const std::string proj_name = xml_escape(project.project_name.empty() ? "TIN_Earthwork" : project.project_name);
    w.write("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
            "<LandXML xmlns=\"http://www.landxml.org/schema/LandXML-1.2\" version=\"1.2\">\n"
            "  <Project name=\"");
    w.write(proj_name);
    w.write("\"/>\n"
            "  <Units>\n"
            "    <Metric areaUnit=\"squareMeter\" linearUnit=\"meter\" volumeUnit=\"cubicMeter\" temperatureUnit=\"celsius\" pressureUnit=\"milliBars\"/>\n"
            "  </Units>\n"
            "  <Surfaces>\n"
            "    <Surface name=\"NaturalGround\">\n"
            "      <Definition surfType=\"TIN\">\n"
            "        <Pnts>\n");
    for (size_t i = 0; i < verts.size(); ++i) {
        const auto& v = verts[i];
        w.write("          <P id=\"");
        w.append_uint(static_cast<std::uint64_t>(i + 1));
        w.write("\">");
        w.append_fixed(v.y, 4);
        w.put(' ');
        w.append_fixed(v.x, 4);
        w.put(' ');
        w.append_fixed(v.z, 4);
        w.write("</P>\n");
    }
    w.write("        </Pnts>\n"
            "        <Faces>\n");
    for (const auto& f : faces) {
        w.write("          <F>");
        w.append_int(f[0]);
        w.put(' ');
        w.append_int(f[1]);
        w.put(' ');
        w.append_int(f[2]);
        w.write("</F>\n");
    }
    w.write("        </Faces>\n"
            "      </Definition>\n"
            "    </Surface>\n"
            "  </Surfaces>\n"
            "</LandXML>\n");
    w.close();
}

void export_obj_mesh(const CalculationResult& result, const std::string& utf8_path, double z_scale) {
    if (!std::isfinite(z_scale)) z_scale = 1.0;
    struct Vtx { double x, y, z; };
    std::vector<Vtx> verts;
    std::vector<std::array<int, 3>> faces;
    std::unordered_map<CoordKey, int, CoordKeyHash> vmap;
    verts.reserve(result.triangles.size() / 2 + 16);
    faces.reserve(result.triangles.size());
    vmap.reserve(result.triangles.size() / 2 + 16);

    double origin_x = 0.0, origin_y = 0.0;
    bool has_origin = false;
    auto get_idx = [&](const SurveyPoint& p) -> int {
        double px = safe_num(p.x), py = safe_num(p.y), pz = safe_num(p.z);
        if (!has_origin) {
            origin_x = px;
            origin_y = py;
            has_origin = true;
        }
        CoordKey key{0, 0};
        if (!make_shifted_coord_key(px, py, origin_x, origin_y, 1000.0, key)) {
            verts.push_back(Vtx{px, py, pz * z_scale});
            return static_cast<int>(verts.size());
        }
        auto [it, inserted] = vmap.emplace(key, static_cast<int>(verts.size()) + 1);
        if (!inserted) return it->second;
        verts.push_back(Vtx{px, py, pz * z_scale});
        return it->second;
    };

    for (const auto& t : result.triangles) {
        if (t.is_boundary || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) || !std::isfinite(t.p0.z) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) || !std::isfinite(t.p1.z) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y) || !std::isfinite(t.p2.z)) {
            continue;
        }
        int i0 = get_idx(t.p0);
        int i1 = get_idx(t.p1);
        int i2 = get_idx(t.p2);
        if (i0 == i1 || i1 == i2 || i0 == i2) continue;
        faces.push_back({i0, i1, i2});
    }

    BufferedFileWriter w(utf8_path, false);
    w.write("# ");
    w.write(TIN_CASS_EDITION_STR);
    w.write(" Wavefront OBJ Terrain Mesh\no TerrainSurface\n");
    for (const auto& v : verts) {
        w.write("v ");
        w.append_fixed(v.x, 4);
        w.put(' ');
        w.append_fixed(v.y, 4);
        w.put(' ');
        w.append_fixed(v.z, 4);
        w.put('\n');
    }
    for (const auto& f : faces) {
        w.write("f ");
        w.append_int(f[0]);
        w.put(' ');
        w.append_int(f[1]);
        w.put(' ');
        w.append_int(f[2]);
        w.put('\n');
    }
    w.close();
}

void export_stl_binary(const CalculationResult& result, const std::string& utf8_path,
                       double z_scale, double base_thickness_m) {
    if (!std::isfinite(z_scale)) z_scale = 1.0;
    if (!std::isfinite(base_thickness_m)) base_thickness_m = 0.0;

    std::vector<const Triangle*> tris;
    tris.reserve(result.triangles.size());
    double zmin = std::numeric_limits<double>::infinity();
    for (const auto& t : result.triangles) {
        if (t.is_boundary || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) || !std::isfinite(t.p0.z) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) || !std::isfinite(t.p1.z) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y) || !std::isfinite(t.p2.z)) {
            continue;
        }
        const double z0 = t.p0.z * z_scale;
        const double z1 = t.p1.z * z_scale;
        const double z2 = t.p2.z * z_scale;
        if (!std::isfinite(z0) || !std::isfinite(z1) || !std::isfinite(z2)) {
            continue;
        }
        tris.push_back(&t);
        zmin = std::min({zmin, z0, z1, z2});
    }
    if (tris.empty() || !std::isfinite(zmin)) zmin = 0.0;
    double z_base = safe_num(zmin - std::max(0.1, base_thickness_m));
    bool add_base = (base_thickness_m > 1e-6);
    const std::uint64_t facet_count64 = static_cast<std::uint64_t>(tris.size()) * (add_base ? 2ULL : 1ULL);
    if (facet_count64 > std::numeric_limits<std::uint32_t>::max()) {
        throw std::runtime_error("Binary STL 三角面数量超出 32 位上限");
    }
    const std::uint32_t facet_count = static_cast<std::uint32_t>(facet_count64);

    BufferedFileWriter w(utf8_path, false);
    std::uint8_t hdr_buf[84]{};
    const std::string hdr = std::string(TIN_CASS_EDITION_STR) + " Binary STL Solid Terrain";
    std::memcpy(hdr_buf, hdr.data(), std::min<size_t>(hdr.size(), 79));
    std::memcpy(hdr_buf + 80, &facet_count, sizeof(facet_count));
    w.write(hdr_buf, sizeof(hdr_buf));

    auto to_safe_f32 = [](double v) -> float {
        if (!std::isfinite(v)) return 0.0f;
        const double c = std::clamp(v, -1e30, 1e30);
        return static_cast<float>(c);
    };

    auto write_facet = [&](double ax, double ay, double az,
                           double bx, double by, double bz,
                           double cx, double cy, double cz,
                           float default_nz) {
        // 双精度计算法向，避免 CGCS2000 7 位大坐标在 float 下法向失真
        double ux = bx - ax, uy = by - ay, uz = bz - az;
        double vx = cx - ax, vy = cy - ay, vz = cz - az;
        double nx = uy * vz - uz * vy;
        double ny = uz * vx - ux * vz;
        double nz = ux * vy - uy * vx;
        double nlen = std::sqrt(nx * nx + ny * ny + nz * nz);
        float fnx = 0.0f, fny = 0.0f, fnz = default_nz;
        if (std::isfinite(nlen) && nlen > 1e-12) {
            fnx = static_cast<float>(nx / nlen);
            fny = static_cast<float>(ny / nlen);
            fnz = static_cast<float>(nz / nlen);
        }
        std::uint8_t rec[50]{};
        float vals[12] = {
            fnx, fny, fnz,
            to_safe_f32(ax), to_safe_f32(ay), to_safe_f32(az),
            to_safe_f32(bx), to_safe_f32(by), to_safe_f32(bz),
            to_safe_f32(cx), to_safe_f32(cy), to_safe_f32(cz)
        };
        std::memcpy(rec, vals, sizeof(vals));
        w.write(rec, sizeof(rec));
    };

    for (const Triangle* t : tris) {
        write_facet(t->p0.x, t->p0.y, t->p0.z * z_scale,
                    t->p1.x, t->p1.y, t->p1.z * z_scale,
                    t->p2.x, t->p2.y, t->p2.z * z_scale,
                    1.0f);
        if (add_base) {
            write_facet(t->p0.x, t->p0.y, z_base,
                        t->p2.x, t->p2.y, z_base,
                        t->p1.x, t->p1.y, z_base,
                        -1.0f);
        }
    }

    w.close();
}

LandXmlSurfaceImport import_landxml_12(const std::string& utf8_path) {
    std::string text = decode_text_auto(read_file_bytes(utf8_path));
    const std::string_view xml(text);
    LandXmlSurfaceImport out;

    const auto stag = find_xml_open_tag(xml, 0, "Surface");
    if (stag.open_pos != std::string_view::npos) {
        out.surface_name = extract_attr(xml.substr(stag.open_pos, stag.gt_pos - stag.open_pos + 1), "name");
    }

    auto next_ws_token = [](std::string_view sv, size_t& cursor, std::string_view& tok) -> bool {
        const size_t n = sv.size();
        while (cursor < n && static_cast<unsigned char>(sv[cursor]) <= ' ') ++cursor;
        if (cursor >= n) return false;
        const size_t start = cursor;
        while (cursor < n && static_cast<unsigned char>(sv[cursor]) > ' ') ++cursor;
        tok = sv.substr(start, cursor - start);
        return true;
    };

    std::unordered_map<std::string, int> id_to_idx;
    size_t pos = 0;
    while (pos < xml.size()) {
        const auto ptag = find_xml_open_tag(xml, pos, "P");
        if (ptag.open_pos == std::string_view::npos) break;
        if (ptag.self_closing) {
            pos = ptag.gt_pos + 1;
            continue;
        }
        const auto pcl = find_xml_close_tag(xml, ptag.gt_pos + 1, ptag.full_name);
        if (pcl.open_pos == std::string_view::npos) break;
        std::string pid = extract_attr(xml.substr(ptag.open_pos, ptag.gt_pos - ptag.open_pos + 1), "id");
        if (pid.empty()) pid = std::to_string(out.points.size() + 1);
        const std::string_view inner = xml.substr(ptag.gt_pos + 1, pcl.open_pos - (ptag.gt_pos + 1));
        size_t cur = 0;
        std::string_view t0, t1, t2;
        double n_val = 0.0, e_val = 0.0, z_val = 0.0;
        if (next_ws_token(inner, cur, t0) &&
            next_ws_token(inner, cur, t1) &&
            next_ws_token(inner, cur, t2) &&
            parse_double_strict(t0, n_val) &&
            parse_double_strict(t1, e_val) &&
            parse_double_strict(t2, z_val) &&
            is_safe_coord(n_val) && is_safe_coord(e_val) && is_safe_coord(z_val)) {
            int idx = static_cast<int>(out.points.size());
            out.points.push_back(SurveyPoint{pid, e_val, n_val, z_val, z_val, 0.0, false});
            id_to_idx[std::move(pid)] = idx;
        }
        pos = pcl.end_pos;
    }

    pos = 0;
    while (pos < xml.size()) {
        const auto ftag = find_xml_open_tag(xml, pos, "F");
        if (ftag.open_pos == std::string_view::npos) break;
        if (ftag.self_closing) {
            pos = ftag.gt_pos + 1;
            continue;
        }
        const auto fcl = find_xml_close_tag(xml, ftag.gt_pos + 1, ftag.full_name);
        if (fcl.open_pos == std::string_view::npos) break;
        const std::string_view inner = xml.substr(ftag.gt_pos + 1, fcl.open_pos - (ftag.gt_pos + 1));
        size_t cur = 0;
        std::string_view s0, s1, s2;
        if (next_ws_token(inner, cur, s0) &&
            next_ws_token(inner, cur, s1) &&
            next_ws_token(inner, cur, s2)) {
            auto i0 = id_to_idx.find(std::string(s0));
            auto i1 = id_to_idx.find(std::string(s1));
            auto i2 = id_to_idx.find(std::string(s2));
            if (i0 != id_to_idx.end() && i1 != id_to_idx.end() && i2 != id_to_idx.end() &&
                i0->second != i1->second && i1->second != i2->second && i0->second != i2->second) {
                out.faces.push_back({i0->second, i1->second, i2->second});
            }
        }
        pos = fcl.end_pos;
    }

    if (out.points.size() < 3) {
        throw std::runtime_error("LandXML 1.2 文件中未解析到足够的三维地形点 (<P>)");
    }
    return out;
}

void export_dem_asc(const CalculationResult& result, const std::string& utf8_path,
                    double cell_size, bool delta_mode) {
    double xmin = std::numeric_limits<double>::infinity();
    double ymin = std::numeric_limits<double>::infinity();
    double xmax = -std::numeric_limits<double>::infinity();
    double ymax = -std::numeric_limits<double>::infinity();
    size_t valid_cnt = 0;
    for (const auto& t : result.triangles) {
        if (t.is_boundary || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y)) {
            continue;
        }
        ++valid_cnt;
        xmin = std::min({xmin, t.p0.x, t.p1.x, t.p2.x});
        xmax = std::max({xmax, t.p0.x, t.p1.x, t.p2.x});
        ymin = std::min({ymin, t.p0.y, t.p1.y, t.p2.y});
        ymax = std::max({ymax, t.p0.y, t.p1.y, t.p2.y});
    }
    if (valid_cnt == 0 || !std::isfinite(xmin) || !std::isfinite(xmax) ||
        !std::isfinite(ymin) || !std::isfinite(ymax) || xmax <= xmin || ymax <= ymin) {
        throw std::runtime_error("无有效构网三角面，无法导出 Esri ASCII DEM");
    }

    const double span_x = xmax - xmin;
    const double span_y = ymax - ymin;
    if (!std::isfinite(span_x) || !std::isfinite(span_y)) {
        throw std::runtime_error("地形坐标跨度溢出，无法导出 Esri ASCII DEM");
    }
    double span = std::max(span_x, span_y);
    double cs = (std::isfinite(cell_size) && cell_size > 1e-6) ? cell_size : std::max(span / 80.0, 0.5);
    // 若像元过密导致行列超过 2048，则同步放大像元尺寸以保证导出覆盖完整测区范围
    if (span_x / cs > 2048.0 || span_y / cs > 2048.0) {
        cs = std::max(cs, span / 2048.0);
    }
    int ncols = static_cast<int>(std::clamp(std::ceil(span_x / cs), 1.0, 2048.0));
    int nrows = static_cast<int>(std::clamp(std::ceil(span_y / cs), 1.0, 2048.0));

    TriangleSpatialIndex idx;
    idx.build(result);

    BufferedFileWriter w(utf8_path, false);
    w.write("ncols         "); w.append_int(ncols); w.put('\n');
    w.write("nrows         "); w.append_int(nrows); w.put('\n');
    w.write("xllcorner     "); w.append_fixed(xmin, 4); w.put('\n');
    w.write("yllcorner     "); w.append_fixed(ymin, 4); w.put('\n');
    w.write("cellsize      "); w.append_fixed(cs, 4); w.put('\n');
    w.write("NODATA_value  -9999\n");

    for (int r = 0; r < nrows; ++r) {
        double y = ymin + (static_cast<double>(nrows - r) - 0.5) * cs;
        for (int c = 0; c < ncols; ++c) {
            double x = xmin + (static_cast<double>(c) + 0.5) * cs;
            auto hit = idx.locate(x, y);
            if (c > 0) w.put(' ');
            if (hit.has_value()) {
                double val = delta_mode ? (hit->nat_z - hit->des_z) : hit->nat_z;
                if (std::isfinite(val)) {
                    w.append_fixed(val, 4);
                } else {
                    w.write("-9999");
                }
            } else {
                w.write("-9999");
            }
        }
        w.put('\n');
    }
    w.close();
}

ImportPointsResult import_dem_asc(const std::string& utf8_path, int stride) {
    std::string text = decode_text_auto(read_file_bytes(utf8_path));
    const std::string_view sv(text);
    size_t cursor = 0;
    const size_t n = sv.size();
    auto next_tok = [&](std::string_view& out_tok) -> bool {
        while (cursor < n && static_cast<unsigned char>(sv[cursor]) <= ' ') ++cursor;
        if (cursor >= n) return false;
        const size_t start = cursor;
        while (cursor < n && static_cast<unsigned char>(sv[cursor]) > ' ') ++cursor;
        out_tok = sv.substr(start, cursor - start);
        return true;
    };

    int ncols = 0, nrows = 0;
    double xll = 0.0, yll = 0.0, cs = 0.0, nodata = -9999.0;
    bool x_center = false, y_center = false;
    bool got_cols = false, got_rows = false, got_cs = false;

    std::string_view tok, val_tok;
    while (true) {
        const size_t saved = cursor;
        if (!next_tok(tok)) break;
        std::string lo = to_lower_ascii(strip_utf8_bom_sv(tok));
        if (lo == "ncols") {
            if (!next_tok(val_tok) || !parse_int_strict(val_tok, ncols)) {
                throw std::runtime_error("Esri ASCII DEM ncols 数值无效");
            }
            got_cols = true;
        } else if (lo == "nrows") {
            if (!next_tok(val_tok) || !parse_int_strict(val_tok, nrows)) {
                throw std::runtime_error("Esri ASCII DEM nrows 数值无效");
            }
            got_rows = true;
        } else if (lo == "xllcorner") {
            if (!next_tok(val_tok) || !parse_double_strict(val_tok, xll)) {
                throw std::runtime_error("Esri ASCII DEM xllcorner 数值无效");
            }
            x_center = false;
        } else if (lo == "xllcenter") {
            if (!next_tok(val_tok) || !parse_double_strict(val_tok, xll)) {
                throw std::runtime_error("Esri ASCII DEM xllcenter 数值无效");
            }
            x_center = true;
        } else if (lo == "yllcorner") {
            if (!next_tok(val_tok) || !parse_double_strict(val_tok, yll)) {
                throw std::runtime_error("Esri ASCII DEM yllcorner 数值无效");
            }
            y_center = false;
        } else if (lo == "yllcenter") {
            if (!next_tok(val_tok) || !parse_double_strict(val_tok, yll)) {
                throw std::runtime_error("Esri ASCII DEM yllcenter 数值无效");
            }
            y_center = true;
        } else if (lo == "cellsize") {
            if (!next_tok(val_tok) || !parse_double_strict(val_tok, cs)) {
                throw std::runtime_error("Esri ASCII DEM cellsize 数值无效");
            }
            got_cs = true;
        } else if (lo == "nodata_value") {
            if (!next_tok(val_tok) || !parse_double_strict(val_tok, nodata)) {
                throw std::runtime_error("Esri ASCII DEM NODATA_value 数值无效");
            }
        } else {
            // 回退该首个数据值，进入栅格读取
            cursor = saved;
            break;
        }
    }

    if (!got_cols || !got_rows || !got_cs || ncols <= 0 || nrows <= 0 ||
        !std::isfinite(cs) || cs <= 0.0 || !is_safe_coord(xll) || !is_safe_coord(yll) || !std::isfinite(nodata)) {
        throw std::runtime_error("Esri ASCII DEM 头部格式无效（缺少 ncols/nrows/cellsize 或数值越界）");
    }

    int step = std::max(1, stride);
    ImportPointsResult res;
    res.detected_format = "Esri ASCII DEM (.asc)";
    const size_t rows_est = static_cast<size_t>(nrows / step) + 1;
    const size_t cols_est = static_cast<size_t>(ncols / step) + 1;
    const size_t max_possible = text.size() / 2 + 1;
    const size_t reserve_n = (rows_est > max_possible / std::max<size_t>(1, cols_est))
        ? max_possible
        : std::min(rows_est * cols_est, max_possible);
    res.points.reserve(reserve_n);

    std::string_view cell_tok;
    bool eof_hit = false;
    std::uint64_t read_cells = 0;
    std::uint64_t bad_cells = 0;
    for (int r = 0; r < nrows && !eof_hit; ++r) {
        double y = y_center
            ? (yll + static_cast<double>(nrows - 1 - r) * cs)
            : (yll + (static_cast<double>(nrows - r) - 0.5) * cs);
        for (int c = 0; c < ncols; ++c) {
            if (!next_tok(cell_tok)) {
                eof_hit = true;
                break;
            }
            ++read_cells;
            if ((r % step) != 0 || (c % step) != 0) continue;
            double val = nodata;
            if (!parse_double_strict(cell_tok, val)) {
                ++bad_cells;
                continue;
            }
            if (std::abs(val - nodata) <= 1e-6) continue;
            double x = x_center
                ? (xll + static_cast<double>(c) * cs)
                : (xll + (static_cast<double>(c) + 0.5) * cs);
            if (!is_safe_coord(x) || !is_safe_coord(y) || !is_safe_coord(val)) {
                ++bad_cells;
                continue;
            }
            std::string pid = "DEM_" + std::to_string(r) + "_" + std::to_string(c);
            res.points.push_back(SurveyPoint{std::move(pid), x, y, val, val, 0.0, false});
        }
    }

    if (res.points.size() < 3) {
        throw std::runtime_error("DEM 栅格有效高程像元不足 3 个");
    }
    FormatErrorLog dem_errors;
    if (eof_hit) {
        const std::uint64_t expected_cells = static_cast<std::uint64_t>(nrows) * static_cast<std::uint64_t>(ncols);
        dem_errors.add("DEM 栅格数据提前结束：头部声明 " + std::to_string(nrows) + "×" +
                       std::to_string(ncols) + " (" + std::to_string(expected_cells) +
                       " 像元)，实际读取 " + std::to_string(read_cells) + " 像元");
    }
    if (bad_cells > 0) {
        dem_errors.add("DEM 栅格跳过 " + std::to_string(bad_cells) + " 个无法解析或超出安全范围的像元");
    }
    res.issues = validate_points(res.points);
    dem_errors.finalize_into(res.issues.format_errors);
    return res;
}

void export_glb_mesh(const CalculationResult& result, const std::string& utf8_path,
                     double z_scale, bool color_by_cut_fill) {
    if (!std::isfinite(z_scale)) z_scale = 1.0;

    std::vector<const Triangle*> tris;
    tris.reserve(result.triangles.size());
    double xmin = std::numeric_limits<double>::infinity();
    double ymin = std::numeric_limits<double>::infinity();
    double zmin = std::numeric_limits<double>::infinity();
    double xmax = -std::numeric_limits<double>::infinity();
    double ymax = -std::numeric_limits<double>::infinity();
    double zmax = -std::numeric_limits<double>::infinity();

    for (const auto& t : result.triangles) {
        if (t.is_boundary || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) || !std::isfinite(t.p0.z) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) || !std::isfinite(t.p1.z) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y) || !std::isfinite(t.p2.z)) {
            continue;
        }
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

    const double cx = safe_num(0.5 * xmin + 0.5 * xmax);
    const double cy = safe_num(0.5 * ymin + 0.5 * ymax);
    const double raw_zspan = zmax - zmin;
    const double z_span = std::isfinite(raw_zspan) ? std::max(raw_zspan, 1e-6) : 1.0;
    const size_t nv = tris.size() * 3;
    const std::uint64_t part_bytes64 = static_cast<std::uint64_t>(nv) * 3ULL * sizeof(float);
    const std::uint64_t bin_len64 = part_bytes64 * 3ULL;
    if (bin_len64 > std::numeric_limits<std::uint32_t>::max() - 1024ULL * 1024ULL) {
        throw std::runtime_error("Binary glTF 2.0 (.glb) 网格字节长度超出 32 位容器上限");
    }

    std::vector<float> pos_data;
    std::vector<float> norm_data;
    std::vector<float> col_data;
    pos_data.reserve(nv * 3);
    norm_data.reserve(nv * 3);
    col_data.reserve(nv * 3);

    float pmin[3] = {std::numeric_limits<float>::max(), std::numeric_limits<float>::max(), std::numeric_limits<float>::max()};
    float pmax[3] = {std::numeric_limits<float>::lowest(), std::numeric_limits<float>::lowest(), std::numeric_limits<float>::lowest()};

    auto to_safe_f32 = [](double v) -> float {
        if (!std::isfinite(v)) return 0.0f;
        return static_cast<float>(std::clamp(v, -1e30, 1e30));
    };

    auto push_v = [&](const SurveyPoint& p, float nx, float ny, float nz, float r, float g, float b) {
        float px = to_safe_f32(p.x - cx);
        float py = to_safe_f32((p.z - zmin) * z_scale);
        float pz = to_safe_f32(-(p.y - cy));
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
            double mean_dz = (safe_num(t->p0.delta_z) + safe_num(t->p1.delta_z) + safe_num(t->p2.delta_z)) / 3.0;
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

    const std::uint32_t part_bytes = static_cast<std::uint32_t>(part_bytes64);
    const std::uint32_t bin_len = static_cast<std::uint32_t>(bin_len64);

    json gltf = {
        {"asset", {{"version", "2.0"}, {"generator", TIN_CASS_EDITION_STR}}},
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

    std::string json_str = gltf.dump(-1, ' ', false, json::error_handler_t::replace);
    while ((json_str.size() % 4) != 0) json_str.push_back(' ');

    const std::uint64_t json_len64 = static_cast<std::uint64_t>(json_str.size());
    const std::uint64_t total_len64 = 12ULL + 8ULL + json_len64 + 8ULL + bin_len64;
    if (total_len64 > std::numeric_limits<std::uint32_t>::max()) {
        throw std::runtime_error("Binary glTF 2.0 (.glb) 文件总长度超出 32 位上限");
    }
    const std::uint32_t json_len = static_cast<std::uint32_t>(json_len64);
    const std::uint32_t total_len = static_cast<std::uint32_t>(total_len64);

    // 直接分块流式写盘，避免为整个大网格分配二次拼接缓冲
    BufferedFileWriter w(utf8_path, false);
    std::uint32_t glb_hdr[5] = {
        0x46546C67U, // "glTF"
        2U,          // version 2
        total_len,
        json_len,
        0x4E4F534AU  // "JSON"
    };
    w.write(glb_hdr, sizeof(glb_hdr));
    w.write(json_str.data(), json_len);

    std::uint32_t bin_hdr[2] = {
        bin_len,
        0x004E4942U  // "BIN\0"
    };
    w.write(bin_hdr, sizeof(bin_hdr));
    w.write(pos_data.data(), part_bytes);
    w.write(norm_data.data(), part_bytes);
    w.write(col_data.data(), part_bytes);
    w.close();
}

void export_stakeout_csv(const StakeoutTableResult& stakeout, const std::string& utf8_path) {
    BufferedFileWriter w(utf8_path, true);
    w.write("桩号,类别,东坐标X(m),北坐标Y(m),原地坪Z(m),设计标高H(m),挖填高差(m),现场放样指令\n");
    for (const auto& sp : stakeout.points) {
        w.write(csv_escape_field(sp.id)); w.put(',');
        w.write(csv_escape_field(sp.category)); w.put(',');
        w.append_fixed(sp.x, 4); w.put(',');
        w.append_fixed(sp.y, 4); w.put(',');
        w.append_fixed(sp.natural_z, 4); w.put(',');
        w.append_fixed(sp.design_z, 4); w.put(',');
        w.append_fixed(sp.delta_z, 4); w.put(',');
        w.write(csv_escape_field(sp.instruction)); w.put('\n');
    }
    w.close();
}

void export_trench_csv(const PipeTrenchResult& trench, const std::string& utf8_path) {
    BufferedFileWriter w(utf8_path, true);
    w.write("桩号(m),东坐标X(m),北坐标Y(m),原地面Z(m),管内底Z(m),沟槽底Z(m),开挖深度(m),管顶覆土(m),槽底宽(m),槽顶宽(m),断面开挖(m2),断面回填(m2),支护\n");
    for (const auto& st : trench.stations) {
        w.append_fixed(st.chainage, 4); w.put(',');
        w.append_fixed(st.x, 4); w.put(',');
        w.append_fixed(st.y, 4); w.put(',');
        w.append_fixed(st.natural_z, 4); w.put(',');
        w.append_fixed(st.invert_z, 4); w.put(',');
        w.append_fixed(st.trench_bottom_z, 4); w.put(',');
        w.append_fixed(st.depth_m, 4); w.put(',');
        w.append_fixed(st.cover_m, 4); w.put(',');
        w.append_fixed(st.bottom_width_m, 4); w.put(',');
        w.append_fixed(st.top_width_m, 4); w.put(',');
        w.append_fixed(st.excavation_area_m2, 4); w.put(',');
        w.append_fixed(st.backfill_area_m2, 4); w.put(',');
        w.write(st.shored ? "是\n" : "否\n");
    }
    w.close();
}

void export_phasing_csv(const PhasingPlanResult& phasing, const std::string& utf8_path) {
    BufferedFileWriter w(utf8_path, true);
    w.write("期数,分区名称,面积(m2),挖方(m3),填方(m3),场内回用(m3),净余缺(m3),工期(天),阶段费用(元),累计方量进度(%),累计费用(元)\n");
    for (const auto& ph : phasing.phases) {
        w.append_int(ph.phase_index); w.put(',');
        w.write(csv_escape_field(ph.name)); w.put(',');
        w.append_fixed(ph.area_m2, 3); w.put(',');
        w.append_fixed(ph.cut_m3, 3); w.put(',');
        w.append_fixed(ph.fill_m3, 3); w.put(',');
        w.append_fixed(ph.internal_reuse_m3, 3); w.put(',');
        w.append_fixed(ph.net_m3, 3); w.put(',');
        w.append_fixed(ph.duration_days, 3); w.put(',');
        w.append_fixed(ph.phase_cost, 3); w.put(',');
        w.append_fixed(ph.cum_volume_pct, 3); w.put(',');
        w.append_fixed(ph.cum_cost, 3); w.put('\n');
    }
    w.close();
}

namespace {

double nice_scale_length(double target_meters) {
    if (!std::isfinite(target_meters) || target_meters <= 0.0) return 1.0;
    double p = std::pow(10.0, std::floor(std::log10(target_meters)));
    double r = target_meters / p;
    if (r >= 5.0) return 5.0 * p;
    if (r >= 2.0) return 2.0 * p;
    return p;
}

std::string lerp_hex_rgb(int r0, int g0, int b0, int r1, int g1, int b1, double t) {
    if (!std::isfinite(t)) t = 0.0;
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

    double xmin = std::numeric_limits<double>::infinity();
    double ymin = std::numeric_limits<double>::infinity();
    double xmax = -std::numeric_limits<double>::infinity();
    double ymax = -std::numeric_limits<double>::infinity();
    double max_abs_dz = 0.25;
    auto grow = [&](const XY& p) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) return;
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
        if (std::isfinite(t.p0.delta_z)) max_abs_dz = std::max(max_abs_dz, std::abs(t.p0.delta_z));
        if (std::isfinite(t.p1.delta_z)) max_abs_dz = std::max(max_abs_dz, std::abs(t.p1.delta_z));
        if (std::isfinite(t.p2.delta_z)) max_abs_dz = std::max(max_abs_dz, std::abs(t.p2.delta_z));
    }
    for (const auto& p : result.boundary_points) grow(p);
    if (!std::isfinite(xmin) || xmin > xmax) {
        for (const auto& p : project.points) grow({p.x, p.y});
    }
    if (!std::isfinite(xmin) || xmin > xmax || !std::isfinite(xmax - xmin) || !std::isfinite(ymax - ymin)) {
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

    BufferedFileWriter w(utf8_path, false);
    auto emit_line = [&](double x1, double y1, double x2, double y2, std::string_view attrs) {
        if (!std::isfinite(x1) || !std::isfinite(y1) || !std::isfinite(x2) || !std::isfinite(y2)) return;
        w.write("<line x1=\""); w.append_fixed(x1, 2);
        w.write("\" y1=\""); w.append_fixed(y1, 2);
        w.write("\" x2=\""); w.append_fixed(x2, 2);
        w.write("\" y2=\""); w.append_fixed(y2, 2);
        w.write("\" "); w.write(attrs); w.write("/>\n");
    };

    w.write("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
            "<svg xmlns=\"http://www.w3.org/2000/svg\" version=\"1.1\" "
            "viewBox=\"0 0 1200 880\" width=\"1200\" height=\"880\">\n");

    w.write("<defs>\n  <clipPath id=\"mapClip\"><rect x=\"");
    w.append_fixed(map_x, 2); w.write("\" y=\""); w.append_fixed(map_y, 2);
    w.write("\" width=\""); w.append_fixed(map_w, 2); w.write("\" height=\""); w.append_fixed(map_h, 2);
    w.write("\"/></clipPath>\n"
            "  <linearGradient id=\"cutFillGrad\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\">\n"
            "    <stop offset=\"0%\" stop-color=\"#B91C1C\"/>\n"
            "    <stop offset=\"35%\" stop-color=\"#F87171\"/>\n"
            "    <stop offset=\"50%\" stop-color=\"#F8FAFC\"/>\n"
            "    <stop offset=\"65%\" stop-color=\"#60A5FA\"/>\n"
            "    <stop offset=\"100%\" stop-color=\"#1D4ED8\"/>\n"
            "  </linearGradient>\n"
            "  <marker id=\"haulArrow\" markerWidth=\"8\" markerHeight=\"8\" refX=\"6.5\" refY=\"3\" orient=\"auto\">\n"
            "    <path d=\"M0,0 L7,3 L0,6 Z\" fill=\"#B45309\"/>\n"
            "  </marker>\n"
            "</defs>\n");

    w.write("<style>\n"
            "  text { font-family: 'PingFang SC','Microsoft YaHei','Noto Sans CJK SC','Helvetica Neue',Arial,sans-serif; }\n"
            "  .title { font-size: 19px; font-weight: 700; fill: #0F172A; }\n"
            "  .sub { font-size: 11.5px; fill: #475569; }\n"
            "  .tick { font-size: 10px; fill: #475569; }\n"
            "  .legend { font-size: 11px; fill: #1E293B; }\n"
            "  .kpi-lbl { font-size: 10.5px; fill: #64748B; }\n"
            "  .kpi-val { font-size: 14px; font-weight: 700; fill: #0F172A; }\n"
            "</style>\n");

    w.write("<rect x=\"0\" y=\"0\" width=\"1200\" height=\"880\" fill=\"#FFFFFF\"/>\n");

    std::string proj_name = project.project_name.empty() ? "TIN 土方算量示范工程" : project.project_name;
    w.write("<text x=\"84\" y=\"32\" class=\"title\">");
    w.write(xml_escape(proj_name));
    w.write(" — TIN 土方挖填平衡与工程总图</text>\n");
    w.write("<text x=\"84\" y=\"52\" class=\"sub\">");
    w.write(xml_escape(TIN_CASS_EDITION_STR));
    w.write(" | 测点 ");
    w.append_uint(static_cast<std::uint64_t>(project.points.size()));
    w.write(" | 有效三角面 ");
    w.append_int(result.triangle_count);
    w.write(" | 设计说明: ");
    w.write(xml_escape(result.design_description));
    w.write("</text>\n");

    // 底图框与 5x5 坐标网格（保持 SVG 像素坐标 %.2f 与坐标刻度 %.1f 互不污染）
    w.write("<rect x=\""); w.append_fixed(map_x, 2);
    w.write("\" y=\""); w.append_fixed(map_y, 2);
    w.write("\" width=\""); w.append_fixed(map_w, 2);
    w.write("\" height=\""); w.append_fixed(map_h, 2);
    w.write("\" fill=\"#F8FAFC\" stroke=\"#0F172A\" stroke-width=\"1.4\"/>\n");
    for (int i = 1; i < 5; ++i) {
        double wx = xmin + dx * (static_cast<double>(i) / 5.0);
        double wy = ymin + dy * (static_cast<double>(i) / 5.0);
        double gx = sx(wx), gy = sy(wy);
        if (gx > map_x + 12.0 && gx < map_x + map_w - 12.0) {
            emit_line(gx, map_y, gx, map_y + map_h, "stroke=\"#CBD5E1\" stroke-width=\"0.7\" stroke-dasharray=\"3,3\"");
            w.write("<text x=\""); w.append_fixed(gx, 2);
            w.write("\" y=\""); w.append_fixed(map_y + map_h + 15.0, 2);
            w.write("\" text-anchor=\"middle\" class=\"tick\">E ");
            w.append_fixed(wx, 1);
            w.write("</text>\n");
        }
        if (gy > map_y + 12.0 && gy < map_y + map_h - 12.0) {
            emit_line(map_x, gy, map_x + map_w, gy, "stroke=\"#CBD5E1\" stroke-width=\"0.7\" stroke-dasharray=\"3,3\"");
            w.write("<text x=\""); w.append_fixed(map_x - 6.0, 2);
            w.write("\" y=\""); w.append_fixed(gy + 3.5, 2);
            w.write("\" text-anchor=\"end\" class=\"tick\">N ");
            w.append_fixed(wy, 1);
            w.write("</text>\n");
        }
    }

    w.write("<g id=\"mapLayers\" clip-path=\"url(#mapClip)\">\n");

    // 1. TIN 挖填分色面片
    const size_t ntris = result.triangles.size();
    const size_t tri_stride = (ntris > 18000) ? std::max<size_t>(1, ntris / 14000) : 1;
    auto emit_poly = [&](const std::vector<XY>& poly, const std::string& fill, const char* stroke, double sw) {
        size_t finite_cnt = 0;
        for (const auto& pt : poly) {
            if (std::isfinite(pt.x) && std::isfinite(pt.y)) ++finite_cnt;
        }
        if (finite_cnt < 3) return;
        w.write("<polygon points=\"");
        bool first_pt = true;
        for (const auto& pt : poly) {
            if (!std::isfinite(pt.x) || !std::isfinite(pt.y)) continue;
            if (!first_pt) w.put(' ');
            first_pt = false;
            w.append_fixed(sx(pt.x), 2);
            w.put(',');
            w.append_fixed(sy(pt.y), 2);
        }
        w.write("\" fill=\""); w.write(fill);
        w.write("\" stroke=\""); w.write(stroke);
        w.write("\" stroke-width=\""); w.append_fixed(sw, 2);
        w.write("\"/>\n");
    };
    for (size_t ti = 0; ti < ntris; ti += tri_stride) {
        const auto& t = result.triangles[ti];
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-10) continue;
        if (!t.cut_polygon.empty() || !t.fill_polygon.empty()) {
            if (!t.cut_polygon.empty()) {
                double ratio = std::min(1.0, std::abs(safe_num(t.cut_volume) / std::max(safe_num(t.cut_area), 1e-6)) / max_abs_dz);
                std::string col = lerp_hex_rgb(254, 215, 215, 185, 28, 28, std::sqrt(ratio));
                emit_poly(t.cut_polygon, col, "#CBD5E1", 0.30);
            }
            if (!t.fill_polygon.empty()) {
                double ratio = std::min(1.0, std::abs(safe_num(t.fill_volume) / std::max(safe_num(t.fill_area), 1e-6)) / max_abs_dz);
                std::string col = lerp_hex_rgb(219, 234, 254, 29, 78, 216, std::sqrt(ratio));
                emit_poly(t.fill_polygon, col, "#CBD5E1", 0.30);
            }
        } else {
            double dz = safe_num(t.avg_delta_z);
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
            emit_line(sx(s.first.x), sy(s.first.y), sx(s.second.x), sy(s.second.y),
                      "stroke=\"#64748B\" stroke-width=\"0.55\" stroke-opacity=\"0.65\"");
        }
        for (const auto& s : result.contours->major_segments) {
            emit_line(sx(s.first.x), sy(s.first.y), sx(s.second.x), sy(s.second.y),
                      "stroke=\"#334155\" stroke-width=\"1.0\" stroke-opacity=\"0.85\"");
        }
    }

    // 2b. 计曲线高程注记（适量标注，防止密集重叠）
    if (result.contours.has_value() && !result.contours->lines.empty()) {
        size_t major_emitted = 0;
        for (const auto& line : result.contours->lines) {
            if (!line.major || line.polyline.size() < 4) continue;
            if (major_emitted >= 36) break;
            const XY& mid = line.polyline[line.polyline.size() / 2];
            double mx = sx(mid.x), my = sy(mid.y);
            if (mx > map_x + 18.0 && mx < map_x + map_w - 18.0 &&
                my > map_y + 12.0 && my < map_y + map_h - 12.0) {
                w.write("<text x=\""); w.append_fixed(mx, 2);
                w.write("\" y=\""); w.append_fixed(my - 2.0, 2);
                w.write("\" text-anchor=\"middle\" font-size=\"8.5\" fill=\"#1E293B\" stroke=\"#FFFFFF\" stroke-width=\"2.2\" paint-order=\"stroke\">");
                w.write(fmt1(line.level));
                w.write("</text>\n");
                ++major_emitted;
            }
        }
    }

    // 3. 零填挖分界线（加粗虚线）
    for (size_t ti = 0; ti < ntris; ti += tri_stride) {
        for (const auto& zs : result.triangles[ti].zero_segments) {
            emit_line(sx(zs.first.x), sy(zs.first.y), sx(zs.second.x), sy(zs.second.y),
                      "stroke=\"#111827\" stroke-width=\"1.5\" stroke-dasharray=\"5,3\"");
        }
    }

    // 3b. 特征线/断坎边约束（紫色实线）
    auto emit_polyline_svg = [&](const std::vector<XY>& pts, std::string_view attrs) {
        size_t finite_cnt = 0;
        for (const auto& pt : pts) {
            if (std::isfinite(pt.x) && std::isfinite(pt.y)) ++finite_cnt;
        }
        if (finite_cnt < 2) return;
        w.write("<polyline points=\"");
        bool first_pt = true;
        for (const auto& pt : pts) {
            if (!std::isfinite(pt.x) || !std::isfinite(pt.y)) continue;
            if (!first_pt) w.put(' ');
            first_pt = false;
            w.append_fixed(sx(pt.x), 2);
            w.put(',');
            w.append_fixed(sy(pt.y), 2);
        }
        w.write("\" "); w.write(attrs); w.write("/>\n");
    };
    for (const auto& bl : result.breakline_polylines) {
        emit_polyline_svg(bl, "fill=\"none\" stroke=\"#4338CA\" stroke-width=\"1.6\"");
    }

    // 3c. 平行横断面基线与桩号标注（可选）
    if (result.sections.has_value() && !result.sections->stations.empty()) {
        const auto& sts = result.sections->stations;
        const size_t st_lbl_step = (sts.size() > 16) ? ((sts.size() + 15) / 16) : 1;
        for (size_t i = 0; i < sts.size(); ++i) {
            const auto& st = sts[i];
            if (!std::isfinite(st.start.x) || !std::isfinite(st.start.y) ||
                !std::isfinite(st.end.x) || !std::isfinite(st.end.y)) {
                continue;
            }
            double x0 = sx(st.start.x), y0 = sy(st.start.y);
            double x1 = sx(st.end.x), y1 = sy(st.end.y);
            emit_line(x0, y0, x1, y1, "stroke=\"#0F766E\" stroke-width=\"1.0\" stroke-dasharray=\"4,2\" stroke-opacity=\"0.85\"");
            if ((i % st_lbl_step) == 0 || i + 1 == sts.size()) {
                w.write("<text x=\""); w.append_fixed(x0 + 3.0, 2);
                w.write("\" y=\""); w.append_fixed(y0 - 3.0, 2);
                w.write("\" font-size=\"8.5\" font-weight=\"600\" fill=\"#0F766E\" stroke=\"#FFFFFF\" stroke-width=\"2.0\" paint-order=\"stroke\">");
                w.write(xml_escape(st.name));
                w.write("</text>\n");
            }
        }
    }

    // 4. 洪水岸线叠层（可选）
    if (flood != nullptr) {
        for (const auto& seg : flood->shoreline_segments) {
            emit_line(sx(seg.first.x), sy(seg.first.y), sx(seg.second.x), sy(seg.second.y),
                      "stroke=\"#0284C7\" stroke-width=\"1.8\"");
        }
    }

    // 5. 多级台阶分界线（可选）
    if (multi_bench != nullptr) {
        for (const auto& dv : multi_bench->dividers) {
            emit_line(sx(dv.start.x), sy(dv.start.y), sx(dv.end.x), sy(dv.end.y),
                      "stroke=\"#7C3AED\" stroke-width=\"2.0\" stroke-dasharray=\"7,4\"");
        }
    }

    // 6. 土方调配流向矢量箭头（可选）
    if (haul != nullptr) {
        for (const auto& fl : haul->flows) {
            if (!std::isfinite(fl.volume) || fl.volume < 1e-3) continue;
            if (fl.path.size() >= 2) {
                emit_polyline_svg(fl.path, "fill=\"none\" stroke=\"#B45309\" stroke-width=\"1.8\" marker-end=\"url(#haulArrow)\"");
            } else {
                emit_line(sx(fl.from_xy.x), sy(fl.from_xy.y), sx(fl.to_xy.x), sy(fl.to_xy.y),
                          "stroke=\"#B45309\" stroke-width=\"1.8\" marker-end=\"url(#haulArrow)\"");
            }
        }
    }

    // 7. 计算边界与挖空岛屿
    auto emit_ring_svg = [&](const std::vector<XY>& ring, std::string_view attrs) {
        size_t finite_cnt = 0;
        for (const auto& pt : ring) {
            if (std::isfinite(pt.x) && std::isfinite(pt.y)) ++finite_cnt;
        }
        if (finite_cnt < 3) return;
        w.write("<polygon points=\"");
        bool first_pt = true;
        for (const auto& pt : ring) {
            if (!std::isfinite(pt.x) || !std::isfinite(pt.y)) continue;
            if (!first_pt) w.put(' ');
            first_pt = false;
            w.append_fixed(sx(pt.x), 2);
            w.put(',');
            w.append_fixed(sy(pt.y), 2);
        }
        w.write("\" "); w.write(attrs); w.write("/>\n");
    };
    emit_ring_svg(result.boundary_points, "fill=\"none\" stroke=\"#0F172A\" stroke-width=\"1.9\"");
    for (const auto& h : result.holes) {
        emit_ring_svg(h, "fill=\"#FFFFFF\" fill-opacity=\"0.85\" stroke=\"#475569\" stroke-width=\"1.4\" stroke-dasharray=\"4,2\"");
    }

    w.write("</g>\n"); // mapClip

    // 右侧图例栏：指北针 + 连续色带 + 图元图例 + 比例尺
    const double rx = 954.0;
    w.write("<rect x=\""); w.append_fixed(rx, 2);
    w.write("\" y=\""); w.append_fixed(map_y, 2);
    w.write("\" width=\"220\" height=\""); w.append_fixed(map_h, 2);
    w.write("\" rx=\"6\" fill=\"#F8FAFC\" stroke=\"#CBD5E1\" stroke-width=\"1.1\"/>\n");

    // 指北针 (N)
    const double ncx = rx + 110.0, ncy = map_y + 42.0;
    w.write("<polygon points=\"");
    w.append_fixed(ncx, 2); w.put(','); w.append_fixed(ncy - 22.0, 2); w.put(' ');
    w.append_fixed(ncx - 8.0, 2); w.put(','); w.append_fixed(ncy + 8.0, 2); w.put(' ');
    w.append_fixed(ncx, 2); w.put(','); w.append_fixed(ncy + 2.0, 2);
    w.write("\" fill=\"#0F172A\"/>\n");
    w.write("<polygon points=\"");
    w.append_fixed(ncx, 2); w.put(','); w.append_fixed(ncy - 22.0, 2); w.put(' ');
    w.append_fixed(ncx + 8.0, 2); w.put(','); w.append_fixed(ncy + 8.0, 2); w.put(' ');
    w.append_fixed(ncx, 2); w.put(','); w.append_fixed(ncy + 2.0, 2);
    w.write("\" fill=\"#FFFFFF\" stroke=\"#0F172A\" stroke-width=\"1.1\"/>\n");
    w.write("<text x=\""); w.append_fixed(ncx, 2);
    w.write("\" y=\""); w.append_fixed(ncy + 24.0, 2);
    w.write("\" text-anchor=\"middle\" font-size=\"12\" font-weight=\"700\" fill=\"#0F172A\">N</text>\n");

    // 高差连续色带
    w.write("<text x=\""); w.append_fixed(rx + 18.0, 2);
    w.write("\" y=\""); w.append_fixed(map_y + 92.0, 2);
    w.write("\" font-size=\"12\" font-weight=\"700\" fill=\"#0F172A\">挖填高差色标 (m)</text>\n");
    w.write("<rect x=\""); w.append_fixed(rx + 20.0, 2);
    w.write("\" y=\""); w.append_fixed(map_y + 104.0, 2);
    w.write("\" width=\"22\" height=\"160\" fill=\"url(#cutFillGrad)\" stroke=\"#64748B\" stroke-width=\"0.9\"/>\n");
    w.write("<text x=\""); w.append_fixed(rx + 50.0, 2);
    w.write("\" y=\""); w.append_fixed(map_y + 114.0, 2);
    w.write("\" class=\"tick\">+"); w.append_fixed(max_abs_dz, 2); w.write(" (深挖)</text>\n");
    w.write("<text x=\""); w.append_fixed(rx + 50.0, 2);
    w.write("\" y=\""); w.append_fixed(map_y + 188.0, 2);
    w.write("\" class=\"tick\"> 0.00 (零填挖)</text>\n");
    w.write("<text x=\""); w.append_fixed(rx + 50.0, 2);
    w.write("\" y=\""); w.append_fixed(map_y + 262.0, 2);
    w.write("\" class=\"tick\">-"); w.append_fixed(max_abs_dz, 2); w.write(" (深填)</text>\n");

    // 图例条目
    double ly = map_y + 300.0;
    w.write("<text x=\""); w.append_fixed(rx + 18.0, 2);
    w.write("\" y=\""); w.append_fixed(ly, 2);
    w.write("\" font-size=\"12\" font-weight=\"700\" fill=\"#0F172A\">图件要素图例</text>\n");
    auto emit_legend_rect = [&](double y, std::string_view style_attrs, std::string_view text_xml) {
        w.write("<rect x=\""); w.append_fixed(rx + 20.0, 2);
        w.write("\" y=\""); w.append_fixed(y - 9.0, 2);
        w.write("\" width=\"22\" height=\"11\" "); w.write(style_attrs); w.write("/>\n");
        w.write("<text x=\""); w.append_fixed(rx + 50.0, 2);
        w.write("\" y=\""); w.append_fixed(y, 2);
        w.write("\" class=\"legend\">"); w.write(text_xml); w.write("</text>\n");
    };
    auto emit_legend_line = [&](double y, std::string_view style_attrs, std::string_view text_xml) {
        emit_line(rx + 20.0, y - 3.0, rx + 42.0, y - 3.0, style_attrs);
        w.write("<text x=\""); w.append_fixed(rx + 50.0, 2);
        w.write("\" y=\""); w.append_fixed(y, 2);
        w.write("\" class=\"legend\">"); w.write(text_xml); w.write("</text>\n");
    };
    ly += 20.0;
    emit_legend_rect(ly, "fill=\"#F87171\" stroke=\"#B91C1C\" stroke-width=\"0.6\"", "挖方区 (Cut &gt; 0)");
    ly += 22.0;
    emit_legend_rect(ly, "fill=\"#60A5FA\" stroke=\"#1D4ED8\" stroke-width=\"0.6\"", "填方区 (Fill &gt; 0)");
    ly += 22.0;
    emit_legend_line(ly, "stroke=\"#111827\" stroke-width=\"1.6\" stroke-dasharray=\"5,3\"", "零填挖分界线");
    ly += 22.0;
    emit_legend_line(ly, "stroke=\"#334155\" stroke-width=\"1.1\"", "原地面等高线");
    ly += 22.0;
    emit_legend_rect(ly, "fill=\"none\" stroke=\"#0F172A\" stroke-width=\"1.8\"", "计算边界线");
    if (!result.breakline_polylines.empty()) {
        ly += 22.0;
        emit_legend_line(ly, "stroke=\"#4338CA\" stroke-width=\"1.7\"", "约束特征线/断坎边");
    }
    if (result.sections.has_value() && !result.sections->stations.empty()) {
        ly += 22.0;
        emit_legend_line(ly, "stroke=\"#0F766E\" stroke-width=\"1.3\" stroke-dasharray=\"4,2\"", "平行横断面基线");
    }
    if (flood != nullptr) {
        ly += 22.0;
        emit_legend_line(ly, "stroke=\"#0284C7\" stroke-width=\"1.8\"", "洪水淹没岸线");
    }
    if (multi_bench != nullptr) {
        ly += 22.0;
        emit_legend_line(ly, "stroke=\"#7C3AED\" stroke-width=\"1.8\" stroke-dasharray=\"6,3\"", "多级台阶挡墙线");
    }
    if (haul != nullptr && !haul->flows.empty()) {
        ly += 22.0;
        emit_legend_line(ly, "stroke=\"#B45309\" stroke-width=\"1.8\" marker-end=\"url(#haulArrow)\"", "最优土方调配流向");
    }

    // 比例尺 (Scale Bar)
    const double bar_m = nice_scale_length(150.0 / std::max(scale, 1e-9));
    const double bar_px = std::clamp(bar_m * scale, 40.0, 170.0);
    const double sbx = rx + 25.0, sby = map_y + map_h - 46.0;
    w.write("<text x=\""); w.append_fixed(sbx, 2);
    w.write("\" y=\""); w.append_fixed(sby - 10.0, 2);
    w.write("\" font-size=\"11\" font-weight=\"700\" fill=\"#0F172A\">比例尺 (Scale Bar)</text>\n");
    w.write("<rect x=\""); w.append_fixed(sbx, 2);
    w.write("\" y=\""); w.append_fixed(sby, 2);
    w.write("\" width=\""); w.append_fixed(bar_px * 0.5, 2);
    w.write("\" height=\"7\" fill=\"#0F172A\" stroke=\"#0F172A\" stroke-width=\"0.8\"/>\n");
    w.write("<rect x=\""); w.append_fixed(sbx + bar_px * 0.5, 2);
    w.write("\" y=\""); w.append_fixed(sby, 2);
    w.write("\" width=\""); w.append_fixed(bar_px * 0.5, 2);
    w.write("\" height=\"7\" fill=\"#FFFFFF\" stroke=\"#0F172A\" stroke-width=\"0.8\"/>\n");
    w.write("<text x=\""); w.append_fixed(sbx, 2);
    w.write("\" y=\""); w.append_fixed(sby + 20.0, 2);
    w.write("\" class=\"tick\">0</text>\n");
    w.write("<text x=\""); w.append_fixed(sbx + bar_px, 2);
    w.write("\" y=\""); w.append_fixed(sby + 20.0, 2);
    w.write("\" text-anchor=\"end\" class=\"tick\">");
    w.append_fixed(bar_m, (bar_m < 1.0) ? 2 : 0);
    w.write(" m</text>\n");

    // 底部 5 项 KPI 汇总条 + 统一单位落款
    const double ky = 796.0, kw = 208.0, kh = 52.0, gap = 12.0;
    struct KpiCard { std::string lbl; std::string val; std::string accent; };
    std::vector<KpiCard> cards = {
        {"总挖方量 (Cut)", fmt2(result.total_cut) + " m³", "#B91C1C"},
        {"总填方量 (Fill)", fmt2(result.total_fill) + " m³", "#1D4ED8"},
        {"净余缺 (Cut - Fill)", fmt2(result.net_volume) + " m³", "#0F766E"},
        {"计算平面面积 (Area)", fmt2(result.computed_area) + " m²", "#334155"},
        {"构网面片 / 有效单元", std::to_string(result.triangle_count) + " tris", "#475569"}
    };
    for (size_t i = 0; i < cards.size(); ++i) {
        double cx = 84.0 + static_cast<double>(i) * (kw + gap);
        w.write("<rect x=\""); w.append_fixed(cx, 2);
        w.write("\" y=\""); w.append_fixed(ky, 2);
        w.write("\" width=\""); w.append_fixed(kw, 2);
        w.write("\" height=\""); w.append_fixed(kh, 2);
        w.write("\" rx=\"5\" fill=\"#F8FAFC\" stroke=\"#CBD5E1\" stroke-width=\"1.0\"/>\n");
        w.write("<rect x=\""); w.append_fixed(cx, 2);
        w.write("\" y=\""); w.append_fixed(ky, 2);
        w.write("\" width=\"4\" height=\""); w.append_fixed(kh, 2);
        w.write("\" rx=\"2\" fill=\""); w.write(cards[i].accent); w.write("\"/>\n");
        w.write("<text x=\""); w.append_fixed(cx + 12.0, 2);
        w.write("\" y=\""); w.append_fixed(ky + 18.0, 2);
        w.write("\" class=\"kpi-lbl\">"); w.write(xml_escape(cards[i].lbl)); w.write("</text>\n");
        w.write("<text x=\""); w.append_fixed(cx + 12.0, 2);
        w.write("\" y=\""); w.append_fixed(ky + 39.0, 2);
        w.write("\" class=\"kpi-val\">"); w.write(xml_escape(cards[i].val)); w.write("</text>\n");
    }

    w.write("<text x=\"84\" y=\"870\" class=\"tick\">编制单位：");
    w.write(xml_escape(TIN_CASS_COMPANY_STR));
    w.write(" | 计算引擎：");
    w.write(xml_escape(TIN_CASS_EDITION_STR));
    w.write("</text>\n");
    w.write("<text x=\"1174\" y=\"870\" text-anchor=\"end\" class=\"tick\">");
    w.write(xml_escape(proj_name));
    w.write(" · 矢量工程总图 (SVG 1.1)</text>\n");

    w.write("</svg>\n");
    w.close();
}

void export_sections_svg(
    const ProjectData& project,
    const SectionMethodResult& sections,
    const std::string& utf8_path,
    const CalculationResult* tin_result,
    int max_panels) {

    if (sections.stations.empty()) {
        throw std::runtime_error("没有可导出的横断面数据，请先执行平行横断面法算量");
    }

    const size_t total_st = sections.stations.size();
    const size_t cap = static_cast<size_t>(std::clamp(max_panels, 1, 60));
    std::vector<size_t> picked;
    if (total_st <= cap) {
        picked.resize(total_st);
        for (size_t i = 0; i < total_st; ++i) picked[i] = i;
    } else if (cap == 1) {
        picked.push_back(0);
    } else {
        picked.reserve(cap);
        for (size_t k = 0; k < cap; ++k) {
            size_t idx = static_cast<size_t>(
                std::llround(static_cast<double>(k) * static_cast<double>(total_st - 1) / static_cast<double>(cap - 1)));
            if (picked.empty() || picked.back() != idx) picked.push_back(idx);
        }
    }

    const int cols = (picked.size() == 1) ? 1 : 2;
    const int rows = static_cast<int>((picked.size() + static_cast<size_t>(cols) - 1) / static_cast<size_t>(cols));
    const double svg_w = 1200.0;
    const double header_h = 128.0;
    const double footer_h = 44.0;
    const double margin_x = 36.0;
    const double gap_x = 24.0;
    const double gap_y = 20.0;
    const double panel_w = (svg_w - 2.0 * margin_x - (cols - 1) * gap_x) / static_cast<double>(cols);
    const double panel_h = 216.0;
    const double svg_h = header_h + rows * panel_h + std::max(0, rows - 1) * gap_y + footer_h + 16.0;

    BufferedFileWriter w(utf8_path, false);
    std::string proj_name = project.project_name.empty() ? "TIN 土方横断面计量工程" : project.project_name;
    const std::string method_str = sections.used_prismoidal ? "辛普森棱柱体公式" : "平均断面公式";

    w.write("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n");
    w.write("<svg xmlns=\"http://www.w3.org/2000/svg\" version=\"1.1\" viewBox=\"0 0 ");
    w.append_fixed(svg_w, 0); w.put(' '); w.append_fixed(svg_h, 0);
    w.write("\" width=\""); w.append_fixed(svg_w, 0);
    w.write("\" height=\""); w.append_fixed(svg_h, 0);
    w.write("\">\n<style>\n"
            "  text { font-family: 'PingFang SC','Microsoft YaHei','Noto Sans CJK SC','Helvetica Neue',Arial,sans-serif; }\n"
            "  .hdr-title { font-size: 19px; font-weight: 700; fill: #0F172A; }\n"
            "  .hdr-sub { font-size: 11.5px; fill: #475569; }\n"
            "  .kpi-k { font-size: 10.5px; fill: #64748B; }\n"
            "  .kpi-v { font-size: 14px; font-weight: 700; fill: #0F172A; }\n"
            "  .p-title { font-size: 11.5px; font-weight: 700; fill: #0F172A; }\n"
            "  .p-sub { font-size: 10px; fill: #475569; }\n"
            "  .ax { font-size: 9px; fill: #64748B; }\n"
            "</style>\n");
    w.write("<rect x=\"0\" y=\"0\" width=\""); w.append_fixed(svg_w, 0);
    w.write("\" height=\""); w.append_fixed(svg_h, 0);
    w.write("\" fill=\"#FFFFFF\"/>\n");

    // 顶部标题与计量 KPI 条
    w.write("<text x=\"36\" y=\"32\" class=\"hdr-title\">");
    w.write(xml_escape(proj_name));
    w.write(" — 平行横断面土方计量图集</text>\n");
    w.write("<text x=\"36\" y=\"52\" class=\"hdr-sub\">方法: ");
    w.write(method_str);
    w.write(" | 间距 "); w.append_fixed(sections.spacing, 2);
    w.write(" m | 推进方位角 "); w.append_fixed(sections.azimuth_deg, 1);
    w.write("° | 断面 "); w.append_uint(total_st);
    w.write(" 条（展示 "); w.append_uint(picked.size());
    w.write(" 条）| 总长 "); w.append_fixed(sections.total_length, 2);
    w.write(" m | 编制单位: "); w.write(xml_escape(TIN_CASS_COMPANY_STR));
    w.write("</text>\n");

    // 图例徽标（右上）
    w.write("<line x1=\"842\" y1=\"28\" x2=\"866\" y2=\"28\" stroke=\"#0F766E\" stroke-width=\"2.0\"/>"
            "<text x=\"872\" y=\"32\" class=\"hdr-sub\">原地面线</text>"
            "<line x1=\"934\" y1=\"28\" x2=\"958\" y2=\"28\" stroke=\"#2563EB\" stroke-width=\"1.6\" stroke-dasharray=\"5,3\"/>"
            "<text x=\"964\" y=\"32\" class=\"hdr-sub\">设计/比较面</text>"
            "<rect x=\"1040\" y=\"21\" width=\"14\" height=\"11\" fill=\"#EF4444\" fill-opacity=\"0.32\" stroke=\"#DC2626\" stroke-width=\"0.7\"/>"
            "<text x=\"1059\" y=\"32\" class=\"hdr-sub\">挖方</text>"
            "<rect x=\"1096\" y=\"21\" width=\"14\" height=\"11\" fill=\"#3B82F6\" fill-opacity=\"0.32\" stroke=\"#1D4ED8\" stroke-width=\"0.7\"/>"
            "<text x=\"1115\" y=\"32\" class=\"hdr-sub\">填方</text>\n");

    struct SecKpi { std::string k; std::string v; std::string accent; };
    std::vector<SecKpi> kpis = {
        {"断面法总挖方 (Cut)", fmt2(sections.total_cut) + " m³", "#B91C1C"},
        {"断面法总填方 (Fill)", fmt2(sections.total_fill) + " m³", "#1D4ED8"},
        {"断面法净方 (Net)", fmt2(sections.net_volume()) + " m³", "#0F766E"},
        {"纵轴总长 / 桩数", fmt2(sections.total_length) + " m / " + std::to_string(total_st) + " 断面", "#334155"}
    };
    if (tin_result != nullptr) {
        const double sec_net = safe_num(sections.net_volume());
        const double tin_net = safe_num(tin_result->net_volume);
        const double diff_net = safe_num(sec_net - tin_net);
        const double denom = std::max(std::abs(tin_net), std::max(safe_num(tin_result->total_cut), safe_num(tin_result->total_fill)));
        const double rel_pct = (denom > 1e-6) ? safe_num(diff_net / denom * 100.0) : 0.0;
        std::string diff_str = (diff_net >= 0.0 ? "+" : "") + fmt2(diff_net) +
                               " m³ (" + (rel_pct >= 0.0 ? "+" : "") + fmt2(rel_pct) + "%)";
        kpis.push_back({"与 TIN 精确法偏差", std::move(diff_str), "#7C3AED"});
    }
    const double kpi_gap = 12.0;
    const double kpi_w = (svg_w - 2.0 * margin_x - (kpis.size() - 1) * kpi_gap) / static_cast<double>(kpis.size());
    for (size_t i = 0; i < kpis.size(); ++i) {
        double x = margin_x + static_cast<double>(i) * (kpi_w + kpi_gap);
        double y = 66.0;
        w.write("<rect x=\""); w.append_fixed(x, 2);
        w.write("\" y=\""); w.append_fixed(y, 2);
        w.write("\" width=\""); w.append_fixed(kpi_w, 2);
        w.write("\" height=\"46\" rx=\"5\" fill=\"#F8FAFC\" stroke=\"#CBD5E1\" stroke-width=\"1.0\"/>\n");
        w.write("<rect x=\""); w.append_fixed(x, 2);
        w.write("\" y=\""); w.append_fixed(y, 2);
        w.write("\" width=\"4\" height=\"46\" rx=\"2\" fill=\""); w.write(kpis[i].accent); w.write("\"/>\n");
        w.write("<text x=\""); w.append_fixed(x + 11.0, 2);
        w.write("\" y=\""); w.append_fixed(y + 17.0, 2);
        w.write("\" class=\"kpi-k\">"); w.write(xml_escape(kpis[i].k)); w.write("</text>\n");
        w.write("<text x=\""); w.append_fixed(x + 11.0, 2);
        w.write("\" y=\""); w.append_fixed(y + 37.0, 2);
        w.write("\" class=\"kpi-v\">"); w.write(xml_escape(kpis[i].v)); w.write("</text>\n");
    }

    // 逐桩号渲染横断面卡片（精确处理凹边界/挖空 NaN 缺口与挖填零点交点）
    for (size_t p_idx = 0; p_idx < picked.size(); ++p_idx) {
        const auto& st = sections.stations[picked[p_idx]];
        const int r = static_cast<int>(p_idx) / cols;
        const int c = static_cast<int>(p_idx) % cols;
        const double px = margin_x + static_cast<double>(c) * (panel_w + gap_x);
        const double py = header_h + static_cast<double>(r) * (panel_h + gap_y);

        w.write("<rect x=\""); w.append_fixed(px, 2);
        w.write("\" y=\""); w.append_fixed(py, 2);
        w.write("\" width=\""); w.append_fixed(panel_w, 2);
        w.write("\" height=\""); w.append_fixed(panel_h, 2);
        w.write("\" rx=\"6\" fill=\"#F8FAFC\" stroke=\"#CBD5E1\" stroke-width=\"1.0\"/>\n");

        w.write("<text x=\""); w.append_fixed(px + 12.0, 2);
        w.write("\" y=\""); w.append_fixed(py + 19.0, 2);
        w.write("\" class=\"p-title\">"); w.write(xml_escape(st.name));
        w.write("</text>\n");

        w.write("<text x=\""); w.append_fixed(px + panel_w - 12.0, 2);
        w.write("\" y=\""); w.append_fixed(py + 19.0, 2);
        w.write("\" text-anchor=\"end\" class=\"p-sub\">宽 ");
        w.append_fixed(st.valid_width, 1);
        w.write("m | 挖面 "); w.append_fixed(st.cut_area, 2);
        w.write("m² | 填面 "); w.append_fixed(st.fill_area, 2);
        w.write("m² | 段挖 "); w.append_fixed(st.seg_cut_vol, 1);
        w.write(" / 段填 "); w.append_fixed(st.seg_fill_vol, 1);
        w.write(" m³</text>\n");

        const double ax_x = px + 46.0;
        const double ax_y = py + 30.0;
        const double ax_w = panel_w - 60.0;
        const double ax_h = panel_h - 56.0;

        w.write("<rect x=\""); w.append_fixed(ax_x, 2);
        w.write("\" y=\""); w.append_fixed(ax_y, 2);
        w.write("\" width=\""); w.append_fixed(ax_w, 2);
        w.write("\" height=\""); w.append_fixed(ax_h, 2);
        w.write("\" fill=\"#FFFFFF\" stroke=\"#94A3B8\" stroke-width=\"0.9\"/>\n");

        const auto& prof = st.profile;
        const size_t ns = std::min({prof.distances.size(), prof.natural_z.size(), prof.design_z.size()});
        double dmin = std::numeric_limits<double>::infinity();
        double dmax = -std::numeric_limits<double>::infinity();
        double zmin = std::numeric_limits<double>::infinity();
        double zmax = -std::numeric_limits<double>::infinity();
        for (size_t i = 0; i < ns; ++i) {
            if (!std::isfinite(prof.distances[i]) || !std::isfinite(prof.natural_z[i]) || !std::isfinite(prof.design_z[i])) {
                continue;
            }
            dmin = std::min(dmin, prof.distances[i]);
            dmax = std::max(dmax, prof.distances[i]);
            zmin = std::min({zmin, prof.natural_z[i], prof.design_z[i]});
            zmax = std::max({zmax, prof.natural_z[i], prof.design_z[i]});
        }
        if (!std::isfinite(dmin) || !std::isfinite(dmax) ||
            !std::isfinite(zmin) || !std::isfinite(zmax) ||
            dmax <= dmin || !std::isfinite(dmax - dmin) || !std::isfinite(zmax - zmin)) {
            w.write("<text x=\""); w.append_fixed(ax_x + ax_w * 0.5, 2);
            w.write("\" y=\""); w.append_fixed(ax_y + ax_h * 0.5, 2);
            w.write("\" text-anchor=\"middle\" class=\"p-sub\">该桩号无有效测区覆盖</text>\n");
            continue;
        }
        double zspan = std::max(zmax - zmin, 0.2);
        zmin -= zspan * 0.14;
        zmax += zspan * 0.14;
        zspan = zmax - zmin;
        const double dspan = std::max(dmax - dmin, 1e-6);

        auto mx = [&](double d) -> double { return ax_x + (d - dmin) / dspan * ax_w; };
        auto my = [&](double z) -> double { return ax_y + (zmax - z) / zspan * ax_h; };

        // 纵横网格与刻度
        for (int g = 0; g <= 3; ++g) {
            double frac = static_cast<double>(g) / 3.0;
            double zv = zmin + frac * zspan;
            double gy = my(zv);
            if (g > 0 && g < 3) {
                w.write("<line x1=\""); w.append_fixed(ax_x, 2);
                w.write("\" y1=\""); w.append_fixed(gy, 2);
                w.write("\" x2=\""); w.append_fixed(ax_x + ax_w, 2);
                w.write("\" y2=\""); w.append_fixed(gy, 2);
                w.write("\" stroke=\"#E2E8F0\" stroke-width=\"0.7\" stroke-dasharray=\"3,3\"/>\n");
            }
            w.write("<text x=\""); w.append_fixed(ax_x - 4.0, 2);
            w.write("\" y=\""); w.append_fixed(gy + 3.0, 2);
            w.write("\" text-anchor=\"end\" class=\"ax\">");
            w.append_fixed(zv, 2);
            w.write("</text>\n");
        }
        for (int g = 0; g <= 4; ++g) {
            double frac = static_cast<double>(g) / 4.0;
            double dv = dmin + frac * dspan;
            double gx = mx(dv);
            if (g > 0 && g < 4) {
                w.write("<line x1=\""); w.append_fixed(gx, 2);
                w.write("\" y1=\""); w.append_fixed(ax_y, 2);
                w.write("\" x2=\""); w.append_fixed(gx, 2);
                w.write("\" y2=\""); w.append_fixed(ax_y + ax_h, 2);
                w.write("\" stroke=\"#F1F5F9\" stroke-width=\"0.7\"/>\n");
            }
            w.write("<text x=\""); w.append_fixed(gx, 2);
            w.write("\" y=\""); w.append_fixed(ax_y + ax_h + 13.0, 2);
            w.write("\" text-anchor=\"middle\" class=\"ax\">");
            w.append_fixed(dv, 1);
            w.write("m</text>\n");
        }

        // 按连续有效区间绘制挖/填封闭多边形与原地面/设计面折线
        auto emit_quad = [&](double x0, double yn0, double yd0,
                             double x1, double yn1, double yd1,
                             const char* fill_hex) {
            w.write("<polygon points=\"");
            w.append_fixed(x0, 2); w.put(','); w.append_fixed(yn0, 2); w.put(' ');
            w.append_fixed(x1, 2); w.put(','); w.append_fixed(yn1, 2); w.put(' ');
            w.append_fixed(x1, 2); w.put(','); w.append_fixed(yd1, 2); w.put(' ');
            w.append_fixed(x0, 2); w.put(','); w.append_fixed(yd0, 2);
            w.write("\" fill=\""); w.write(fill_hex); w.write("\" fill-opacity=\"0.30\" stroke=\"none\"/>\n");
        };

        auto is_valid_sample = [&](size_t i) {
            return std::isfinite(prof.distances[i]) &&
                   std::isfinite(prof.natural_z[i]) &&
                   std::isfinite(prof.design_z[i]);
        };

        size_t seg_i = 0;
        while (seg_i < ns) {
            while (seg_i < ns && !is_valid_sample(seg_i)) ++seg_i;
            if (seg_i >= ns) break;
            size_t seg_end = seg_i;
            while (seg_end < ns && is_valid_sample(seg_end)) ++seg_end;

            if (seg_end - seg_i >= 2) {
                for (size_t i = seg_i; i + 1 < seg_end; ++i) {
                    const double d0 = prof.distances[i], d1 = prof.distances[i + 1];
                    const double n0 = prof.natural_z[i], n1 = prof.natural_z[i + 1];
                    const double e0 = prof.design_z[i],  e1 = prof.design_z[i + 1];
                    const double dz0 = n0 - e0, dz1 = n1 - e1;
                    if (dz0 >= 0.0 && dz1 >= 0.0) {
                        if (dz0 > 1e-9 || dz1 > 1e-9) {
                            emit_quad(mx(d0), my(n0), my(e0), mx(d1), my(n1), my(e1), "#EF4444");
                        }
                    } else if (dz0 <= 0.0 && dz1 <= 0.0) {
                        if (dz0 < -1e-9 || dz1 < -1e-9) {
                            emit_quad(mx(d0), my(n0), my(e0), mx(d1), my(n1), my(e1), "#3B82F6");
                        }
                    } else {
                        const double a0 = std::abs(dz0), a1 = std::abs(dz1);
                        const double sum_a = a0 + a1;
                        const double t = (std::isfinite(sum_a) && sum_a > 0.0)
                            ? std::clamp(a0 / sum_a, 0.0, 1.0)
                            : 0.5;
                        double dm = d0 + t * (d1 - d0);
                        double zm = n0 + t * (n1 - n0);
                        emit_quad(mx(d0), my(n0), my(e0), mx(dm), my(zm), my(zm), (dz0 > 0.0) ? "#EF4444" : "#3B82F6");
                        emit_quad(mx(dm), my(zm), my(zm), mx(d1), my(n1), my(e1), (dz1 > 0.0) ? "#EF4444" : "#3B82F6");
                    }
                }

                // 原地面线（实线）
                w.write("<polyline points=\"");
                for (size_t i = seg_i; i < seg_end; ++i) {
                    if (i > seg_i) w.put(' ');
                    w.append_fixed(mx(prof.distances[i]), 2); w.put(',');
                    w.append_fixed(my(prof.natural_z[i]), 2);
                }
                w.write("\" fill=\"none\" stroke=\"#0F766E\" stroke-width=\"1.7\"/>\n");

                // 设计/比较面线（虚线）
                w.write("<polyline points=\"");
                for (size_t i = seg_i; i < seg_end; ++i) {
                    if (i > seg_i) w.put(' ');
                    w.append_fixed(mx(prof.distances[i]), 2); w.put(',');
                    w.append_fixed(my(prof.design_z[i]), 2);
                }
                w.write("\" fill=\"none\" stroke=\"#2563EB\" stroke-width=\"1.4\" stroke-dasharray=\"5,3\"/>\n");
            }
            seg_i = seg_end;
        }
    }

    // 底部统一落款
    w.write("<text x=\"36\" y=\""); w.append_fixed(svg_h - 14.0, 2);
    w.write("\" class=\"hdr-sub\">编制单位："); w.write(xml_escape(TIN_CASS_COMPANY_STR));
    w.write(" | 计算引擎："); w.write(xml_escape(TIN_CASS_EDITION_STR));
    w.write("</text>\n");
    w.write("<text x=\""); w.append_fixed(svg_w - 36.0, 2);
    w.write("\" y=\""); w.append_fixed(svg_h - 14.0, 2);
    w.write("\" text-anchor=\"end\" class=\"hdr-sub\">");
    w.write(xml_escape(proj_name));
    w.write(" · 横断面工程计量图集 (SVG 1.1)</text>\n");

    w.write("</svg>\n");
    w.close();
}

} // namespace tin
