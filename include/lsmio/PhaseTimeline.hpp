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

#ifndef _LSMIO_PHASE_TIMELINE_HPP_
#define _LSMIO_PHASE_TIMELINE_HPP_

// Per-iteration phase timeline. MPI-free, glog-free, and fmt-free.

#include <chrono>
#include <cstdint>
#include <string>
#include <vector>

namespace lsmio {

enum class PhaseSide {
    Write,
    Read
};

enum class PhaseBoundary {
    BeforeOpen,
    OpenDone,
    AfterOpen,
    BeforeClose,
    CloseDone,
    AfterClose,
    AfterDelete
};

enum class PhaseSpan {
    Open,
    Close,
    Run,
    Full
};

constexpr int kPhaseBoundaryCount = 7;
constexpr int kPhaseSpanCount = 4;
constexpr int kPhaseFoldPoints = 13;  // 7 Write points + 6 Read points (BeforeOpen..AfterClose)
constexpr int kPhaseFoldSpans = 7;    // 4 Write spans + 3 Read spans (Open, Close, Run)
constexpr int kPhaseFoldLength = 1 + 2 * kPhaseFoldPoints + kPhaseFoldSpans;     // 34
constexpr int kPhaseSideFoldLength = 2 * kPhaseBoundaryCount + kPhaseSpanCount;  // 18

// Offsets are microseconds since the write side's AfterOpen. max_us and min_us are the maximum and
// minimum over ranks of a point; span_max_us is the maximum over ranks of a span taken on one rank.
// A side that did not run keeps zeros and side_recorded[side] == false.
struct IterationPhases {
    int iteration = 0;                             // 0-based iteration / dump index
    double bytes = 0;                              // world-total bytes of one side
    int64_t max_us[2][kPhaseBoundaryCount] = {};   // [PhaseSide][PhaseBoundary]
    int64_t min_us[2][kPhaseBoundaryCount] = {};   // [PhaseSide][PhaseBoundary]
    int64_t span_max_us[2][kPhaseSpanCount] = {};  // [PhaseSide][PhaseSpan]
    bool side_recorded[2] = {};
};

class PhaseCapture {
  public:
    using TimePoint = std::chrono::steady_clock::time_point;

    /// Zeroes all captured points on both sides.
    void reset();
    /// Zeroes all captured points on f_side only (preserves the other side's points/origin).
    void resetSide(PhaseSide f_side);

    /// Records steady_clock::now() at (f_side, f_boundary).
    void capture(PhaseSide f_side, PhaseBoundary f_boundary);
    /// Sets an explicit timestamp at (f_side, f_boundary) (deterministic unit testing).
    void setPoint(PhaseSide f_side, PhaseBoundary f_boundary, TimePoint f_time);

    /// Microseconds from (Write, AfterOpen) to (f_side, f_boundary).
    int64_t offsetUs(PhaseSide f_side, PhaseBoundary f_boundary) const;
    /// Microseconds from (f_side, f_from) to (f_side, f_to).
    int64_t spanUs(PhaseSide f_side, PhaseBoundary f_from, PhaseBoundary f_to) const;

    /// Populates local max_us, min_us (equal to offsetUs) and span_max_us for f_side.
    /// When f_include_after_delete is false, populates BeforeOpen..AfterClose and
    /// Open/Close/Run spans only, leaving AfterDelete and Full untouched.
    void populateSide(PhaseSide f_side, IterationPhases &f_phases,
                      bool f_include_after_delete = true) const;

    /// Populates local max_us, min_us for AfterDelete and span_max_us for Full on f_side.
    void populateAfterDelete(PhaseSide f_side, IterationPhases &f_phases) const;

  private:
    TimePoint m_raw[2][kPhaseBoundaryCount] = {};
};

/// Zeroes max_us, min_us, span_max_us and clears side_recorded for f_side only.
void clearPhaseSide(PhaseSide f_side, IterationPhases &f_phases);

/// One line per recorded side, write first, then read (22 fields):
///   phase,<write|read>,<iteration>,<bytes>,<beforeOpenMax>,<beforeOpenMin>,<openDoneMax>,
///   <openDoneMin>,<afterOpenMax>,<afterOpenMin>,<beforeCloseMax>,<beforeCloseMin>,
///   <closeDoneMax>,<closeDoneMin>,<afterCloseMax>,<afterCloseMin>,<afterDeleteMax>,
///   <afterDeleteMin>,<openSpanMax>,<closeSpanMax>,<runSpanMax>,<fullSpanMax>\n
/// <bytes> is printed as an integer with no decimal point. A side that is not recorded has no line,
/// so the result is empty when neither side is recorded.
std::string formatPhaseRows(const IterationPhases &f_phases);

/// Formats "Phases: <f_prefix>\n" followed by formatPhaseRows for every record.
std::string formatPhaseBlock(const std::string &f_prefix,
                             const std::vector<IterationPhases> &f_records);

/// BMBase interleaved per-iteration fold: f_read_fail + 13 points (+/-) + 7 spans.
void packPhaseFold(const IterationPhases &f_phases, int64_t f_read_fail,
                   int64_t f_out[kPhaseFoldLength]);
int64_t unpackPhaseFold(const int64_t f_in[kPhaseFoldLength], IterationPhases &f_phases);

/// BMBase suite-end fold of Read AfterDelete (+/-) and Read Full span: 3 * n ints.
std::vector<int64_t> packReadAfterDeleteFold(const std::vector<IterationPhases> &f_records);
void unpackReadAfterDeleteFold(const std::vector<int64_t> &f_in,
                               std::vector<IterationPhases> &f_records);

/// Side-batched fold of all 7 points (+/-) and all 4 spans for f_side across n records:
/// kPhaseSideFoldLength * n (18 * n) int64_t values for one MPI_MAX reduction.
std::vector<int64_t> packSidePhaseFold(PhaseSide f_side,
                                       const std::vector<IterationPhases> &f_records);
void unpackSidePhaseFold(PhaseSide f_side, const std::vector<int64_t> &f_in,
                         std::vector<IterationPhases> &f_records);

}  // namespace lsmio

#endif  // _LSMIO_PHASE_TIMELINE_HPP_
