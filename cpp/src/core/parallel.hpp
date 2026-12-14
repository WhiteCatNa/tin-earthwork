#pragma once

#include <algorithm>
#include <cstddef>
#include <exception>
#include <system_error>
#include <thread>
#include <vector>

namespace tin::detail {

inline unsigned resolve_thread_count(
    unsigned requested,
    size_t total_items,
    size_t min_items_per_thread = 1) noexcept {
    unsigned hw = std::thread::hardware_concurrency();
    if (hw == 0u) hw = 1u;
    unsigned target = (requested > 0u) ? std::min(requested, 16u) : std::clamp(hw, 1u, 4u);
    if (target <= 1u || total_items <= min_items_per_thread) {
        return 1u;
    }
    const size_t min_chunk = std::max<size_t>(1, min_items_per_thread);
    const size_t max_useful = std::max<size_t>(1, total_items / min_chunk);
    return static_cast<unsigned>(std::min<size_t>(target, max_useful));
}

template <typename Fn>
inline void parallel_for_workers(unsigned nthreads, Fn&& fn) {
    if (nthreads <= 1u) {
        fn(0u, 1u);
        return;
    }
    std::vector<std::thread> workers;
    workers.reserve(static_cast<size_t>(nthreads - 1u));
    std::vector<std::exception_ptr> errors(nthreads, nullptr);

    struct WorkersJoinGuard {
        std::vector<std::thread>& list;
        ~WorkersJoinGuard() {
            for (auto& w : list) {
                if (w.joinable()) w.join();
            }
        }
    } join_guard{workers};
    (void)join_guard;

    auto run_one = [&](unsigned tid) {
        try {
            fn(tid, nthreads);
        } catch (...) {
            errors[tid] = std::current_exception();
        }
    };

    unsigned spawned_end = 1u;
    for (unsigned tid = 1u; tid < nthreads; ++tid) {
        try {
            workers.emplace_back(run_one, tid);
            spawned_end = tid + 1u;
        } catch (const std::system_error&) {
            // OS 线程配额不足（如 EAGAIN）时，由主线程顺序兜底执行未派生分片，保证完整确定性输出
            break;
        }
    }
    run_one(0u);
    for (unsigned tid = spawned_end; tid < nthreads; ++tid) {
        run_one(tid);
    }
    for (auto& w : workers) {
        if (w.joinable()) w.join();
    }
    for (const auto& ep : errors) {
        if (ep) std::rethrow_exception(ep);
    }
}

template <typename Fn>
inline void parallel_for_chunks(size_t total_items, unsigned nthreads, Fn&& fn) {
    if (total_items == 0) return;
    if (nthreads <= 1u) {
        fn(0u, size_t{0}, total_items);
        return;
    }
    const unsigned active = static_cast<unsigned>(std::min<size_t>(nthreads, total_items));
    const size_t base = total_items / active;
    const size_t rem = total_items % active;

    parallel_for_workers(active, [&](unsigned tid, unsigned /*nt*/) {
        const size_t begin = static_cast<size_t>(tid) * base + std::min<size_t>(tid, rem);
        const size_t end = begin + base + (tid < rem ? 1u : 0u);
        if (begin < end) {
            fn(tid, begin, end);
        }
    });
}

} // namespace tin::detail
