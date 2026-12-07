/*
 * Copyright 2023 Serdar Bulut
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are met:
 *
 * 1. Redistributions of source code must retain the above copyright
 *    notice, this list of conditions and the following disclaimer.
 *
 * 2. Redistributions in binary form must reproduce the above copyright
 *    notice, this list of conditions and the following disclaimer in the
 *    documentation and/or other materials provided with the distribution.
 *
 * 3. Neither the name of the copyright holder nor the names of its
 *    contributors may be used to endorse or promote products derived from
 *    this software without specific prior written permission.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
 * AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
 * ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
 * LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
 * CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
 * SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
 * INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
 * CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
 * ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
 * POSSIBILITY OF SUCH DAMAGE.
 */

#include "PhaseTimeline.hpp"

#include <fmt/format.h>

#include <stdexcept>

namespace {

constexpr int kWriteSide = static_cast<int>(PhaseSide::Write);
constexpr int kReadSide = static_cast<int>(PhaseSide::Read);
constexpr int kReadAfterDelete = static_cast<int>(PhaseBoundary::AfterDelete);
constexpr int kFullSpan = static_cast<int>(PhaseSpan::Full);

// Side and index within the side of fold point f_i (0..12) and fold span f_j (0..6).
int pointSide(int f_i) {
    return f_i < kPhaseBoundaryCount ? kWriteSide : kReadSide;
}
int pointIndex(int f_i) {
    return f_i < kPhaseBoundaryCount ? f_i : f_i - kPhaseBoundaryCount;
}
int spanSide(int f_j) {
    return f_j < kPhaseSpanCount ? kWriteSide : kReadSide;
}
int spanIndex(int f_j) {
    return f_j < kPhaseSpanCount ? f_j : f_j - kPhaseSpanCount;
}

}  // namespace

std::string formatPhaseRows(const IterationPhases &f_phases) {
    static const char *const side_names[2] = {"write", "read"};
    std::string rows;
    for (int side = 0; side < 2; side++) {
        if (!f_phases.side_recorded[side]) {
            continue;
        }
        rows +=
            fmt::format("phase,{},{},{:.0f}", side_names[side], f_phases.iteration, f_phases.bytes);
        for (int boundary = 0; boundary < kPhaseBoundaryCount; boundary++) {
            rows += fmt::format(",{},{}", f_phases.max_us[side][boundary],
                                f_phases.min_us[side][boundary]);
        }
        for (int span = 0; span < kPhaseSpanCount; span++) {
            rows += fmt::format(",{}", f_phases.span_max_us[side][span]);
        }
        rows += "\n";
    }
    return rows;
}

void packPhaseFold(const IterationPhases &f_phases, int64_t f_read_fail,
                   int64_t f_out[kPhaseFoldLength]) {
    f_out[0] = f_read_fail;
    for (int i = 0; i < kPhaseFoldPoints; i++) {
        const int64_t value = f_phases.max_us[pointSide(i)][pointIndex(i)];
        f_out[1 + i] = value;
        f_out[1 + kPhaseFoldPoints + i] = -value;
    }
    for (int j = 0; j < kPhaseFoldSpans; j++) {
        f_out[1 + 2 * kPhaseFoldPoints + j] = f_phases.span_max_us[spanSide(j)][spanIndex(j)];
    }
}

int64_t unpackPhaseFold(const int64_t f_in[kPhaseFoldLength], IterationPhases &f_phases) {
    for (int i = 0; i < kPhaseFoldPoints; i++) {
        f_phases.max_us[pointSide(i)][pointIndex(i)] = f_in[1 + i];
        f_phases.min_us[pointSide(i)][pointIndex(i)] = -f_in[1 + kPhaseFoldPoints + i];
    }
    for (int j = 0; j < kPhaseFoldSpans; j++) {
        f_phases.span_max_us[spanSide(j)][spanIndex(j)] = f_in[1 + 2 * kPhaseFoldPoints + j];
    }
    return f_in[0];
}

std::vector<int64_t> packReadAfterDeleteFold(const std::vector<IterationPhases> &f_records) {
    const size_t n = f_records.size();
    std::vector<int64_t> fold(3 * n);
    for (size_t k = 0; k < n; k++) {
        const int64_t value = f_records[k].max_us[kReadSide][kReadAfterDelete];
        fold[k] = value;
        fold[n + k] = -value;
        fold[2 * n + k] = f_records[k].span_max_us[kReadSide][kFullSpan];
    }
    return fold;
}

void unpackReadAfterDeleteFold(const std::vector<int64_t> &f_in,
                               std::vector<IterationPhases> &f_records) {
    const size_t n = f_records.size();
    if (f_in.size() != 3 * n) {
        throw std::invalid_argument(
            "unpackReadAfterDeleteFold: the fold must hold 3 values per record");
    }
    for (size_t k = 0; k < n; k++) {
        f_records[k].max_us[kReadSide][kReadAfterDelete] = f_in[k];
        f_records[k].min_us[kReadSide][kReadAfterDelete] = -f_in[n + k];
        f_records[k].span_max_us[kReadSide][kFullSpan] = f_in[2 * n + k];
    }
}
