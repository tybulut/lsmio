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

#include <lsmio/PhaseTimeline.hpp>

#include <fmt/format.h>

#include <cstddef>
#include <stdexcept>

namespace lsmio {

namespace {

constexpr int kWriteSide = static_cast<int>(PhaseSide::Write);
constexpr int kReadSide = static_cast<int>(PhaseSide::Read);
constexpr int kAfterOpen = static_cast<int>(PhaseBoundary::AfterOpen);
constexpr int kAfterDelete = static_cast<int>(PhaseBoundary::AfterDelete);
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

void PhaseCapture::reset() {
    for (int side = 0; side < 2; side++) {
        for (int boundary = 0; boundary < kPhaseBoundaryCount; boundary++) {
            m_raw[side][boundary] = TimePoint{};
        }
    }
}

void PhaseCapture::resetSide(PhaseSide f_side) {
    const int side = static_cast<int>(f_side);
    for (int boundary = 0; boundary < kPhaseBoundaryCount; boundary++) {
        m_raw[side][boundary] = TimePoint{};
    }
}

void PhaseCapture::capture(PhaseSide f_side, PhaseBoundary f_boundary) {
    m_raw[static_cast<int>(f_side)][static_cast<int>(f_boundary)] =
        std::chrono::steady_clock::now();
}

void PhaseCapture::setPoint(PhaseSide f_side, PhaseBoundary f_boundary, TimePoint f_time) {
    m_raw[static_cast<int>(f_side)][static_cast<int>(f_boundary)] = f_time;
}

int64_t PhaseCapture::offsetUs(PhaseSide f_side, PhaseBoundary f_boundary) const {
    const TimePoint &origin = m_raw[kWriteSide][kAfterOpen];
    const TimePoint &point = m_raw[static_cast<int>(f_side)][static_cast<int>(f_boundary)];
    return std::chrono::duration_cast<std::chrono::microseconds>(point - origin).count();
}

int64_t PhaseCapture::spanUs(PhaseSide f_side, PhaseBoundary f_from, PhaseBoundary f_to) const {
    const int side = static_cast<int>(f_side);
    return std::chrono::duration_cast<std::chrono::microseconds>(
               m_raw[side][static_cast<int>(f_to)] - m_raw[side][static_cast<int>(f_from)])
        .count();
}

void PhaseCapture::populateSide(PhaseSide f_side, IterationPhases &f_phases,
                                bool f_include_after_delete) const {
    const int side = static_cast<int>(f_side);
    const int points = f_include_after_delete ? kPhaseBoundaryCount : (kPhaseBoundaryCount - 1);
    for (int boundary = 0; boundary < points; boundary++) {
        const int64_t off = offsetUs(f_side, static_cast<PhaseBoundary>(boundary));
        f_phases.max_us[side][boundary] = off;
        f_phases.min_us[side][boundary] = off;
    }
    f_phases.span_max_us[side][static_cast<int>(PhaseSpan::Open)] =
        spanUs(f_side, PhaseBoundary::BeforeOpen, PhaseBoundary::OpenDone);
    f_phases.span_max_us[side][static_cast<int>(PhaseSpan::Close)] =
        spanUs(f_side, PhaseBoundary::BeforeClose, PhaseBoundary::CloseDone);
    f_phases.span_max_us[side][static_cast<int>(PhaseSpan::Run)] =
        spanUs(f_side, PhaseBoundary::BeforeOpen, PhaseBoundary::CloseDone);
    if (f_include_after_delete) {
        f_phases.span_max_us[side][kFullSpan] =
            spanUs(f_side, PhaseBoundary::BeforeOpen, PhaseBoundary::AfterDelete);
    }
}

void PhaseCapture::populateAfterDelete(PhaseSide f_side, IterationPhases &f_phases) const {
    const int side = static_cast<int>(f_side);
    const int64_t off = offsetUs(f_side, PhaseBoundary::AfterDelete);
    f_phases.max_us[side][kAfterDelete] = off;
    f_phases.min_us[side][kAfterDelete] = off;
    f_phases.span_max_us[side][kFullSpan] =
        spanUs(f_side, PhaseBoundary::BeforeOpen, PhaseBoundary::AfterDelete);
}

void clearPhaseSide(PhaseSide f_side, IterationPhases &f_phases) {
    const int side = static_cast<int>(f_side);
    for (int boundary = 0; boundary < kPhaseBoundaryCount; boundary++) {
        f_phases.max_us[side][boundary] = 0;
        f_phases.min_us[side][boundary] = 0;
    }
    for (int span = 0; span < kPhaseSpanCount; span++) {
        f_phases.span_max_us[side][span] = 0;
    }
    f_phases.side_recorded[side] = false;
}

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

std::string formatPhaseBlock(const std::string &f_prefix,
                             const std::vector<IterationPhases> &f_records) {
    std::string out = "Phases: " + f_prefix + "\n";
    for (const IterationPhases &record : f_records) {
        out += formatPhaseRows(record);
    }
    return out;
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
        const int64_t value = f_records[k].max_us[kReadSide][kAfterDelete];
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
        f_records[k].max_us[kReadSide][kAfterDelete] = f_in[k];
        f_records[k].min_us[kReadSide][kAfterDelete] = -f_in[n + k];
        f_records[k].span_max_us[kReadSide][kFullSpan] = f_in[2 * n + k];
    }
}

std::vector<int64_t> packSidePhaseFold(PhaseSide f_side,
                                       const std::vector<IterationPhases> &f_records) {
    const int side = static_cast<int>(f_side);
    const size_t n = f_records.size();
    std::vector<int64_t> fold(static_cast<size_t>(kPhaseSideFoldLength) * n);
    for (size_t k = 0; k < n; k++) {
        const size_t base = k * static_cast<size_t>(kPhaseSideFoldLength);
        for (int boundary = 0; boundary < kPhaseBoundaryCount; boundary++) {
            const int64_t val = f_records[k].max_us[side][boundary];
            fold[base + static_cast<size_t>(boundary)] = val;
            fold[base + static_cast<size_t>(kPhaseBoundaryCount + boundary)] = -val;
        }
        for (int span = 0; span < kPhaseSpanCount; span++) {
            fold[base + static_cast<size_t>(2 * kPhaseBoundaryCount + span)] =
                f_records[k].span_max_us[side][span];
        }
    }
    return fold;
}

void unpackSidePhaseFold(PhaseSide f_side, const std::vector<int64_t> &f_in,
                         std::vector<IterationPhases> &f_records) {
    const int side = static_cast<int>(f_side);
    const size_t n = f_records.size();
    if (f_in.size() != static_cast<size_t>(kPhaseSideFoldLength) * n) {
        throw std::invalid_argument("unpackSidePhaseFold: the fold must hold 18 values per record");
    }
    for (size_t k = 0; k < n; k++) {
        const size_t base = k * static_cast<size_t>(kPhaseSideFoldLength);
        for (int boundary = 0; boundary < kPhaseBoundaryCount; boundary++) {
            f_records[k].max_us[side][boundary] = f_in[base + static_cast<size_t>(boundary)];
            f_records[k].min_us[side][boundary] =
                -f_in[base + static_cast<size_t>(kPhaseBoundaryCount + boundary)];
        }
        for (int span = 0; span < kPhaseSpanCount; span++) {
            f_records[k].span_max_us[side][span] =
                f_in[base + static_cast<size_t>(2 * kPhaseBoundaryCount + span)];
        }
    }
}

}  // namespace lsmio
