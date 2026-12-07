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

#ifndef _PHASE_TIMELINE_HPP_
#define _PHASE_TIMELINE_HPP_

// C1: one iteration's phase timeline. MPI-free and glog-free, so that the benchmark test binary can
// compile it without the MPI machinery.

#include <cstdint>
#include <string>
#include <vector>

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
constexpr int kPhaseFoldPoints =
    13;                             // the 7 write points and the read points BeforeOpen..AfterClose
constexpr int kPhaseFoldSpans = 7;  // the 4 write spans and the read spans Open, Close, Run
constexpr int kPhaseFoldLength = 1 + 2 * kPhaseFoldPoints + kPhaseFoldSpans;

// Offsets are microseconds since the write side's AfterOpen. max_us and min_us are the maximum and
// minimum over ranks of a point; span_max_us is the maximum over ranks of a span taken on one rank.
// A side that did not run keeps zeros and side_recorded[side] == false.
struct IterationPhases {
    int iteration = 0;                            // benchSuite's iter (0-based)
    double bytes = 0;                             // world-total bytes of one side
    int64_t max_us[2][kPhaseBoundaryCount] = {};  // [PhaseSide][PhaseBoundary]
    int64_t min_us[2][kPhaseBoundaryCount] = {};
    int64_t span_max_us[2][kPhaseSpanCount] = {};  // [PhaseSide][PhaseSpan]
    bool side_recorded[2] = {};
};

// One line per recorded side, write first, then read (22 fields):
//   phase,<write|read>,<iteration>,<bytes>,<beforeOpenMax>,<beforeOpenMin>,<openDoneMax>,<openDoneMin>,
//   <afterOpenMax>,<afterOpenMin>,<beforeCloseMax>,<beforeCloseMin>,<closeDoneMax>,<closeDoneMin>,
//   <afterCloseMax>,<afterCloseMin>,<afterDeleteMax>,<afterDeleteMin>,<openSpanMax>,<closeSpanMax>,
//   <runSpanMax>,<fullSpanMax>\n
// <bytes> is printed as an integer with no decimal point. A side that is not recorded has no line,
// so the result is empty when neither side is recorded.
std::string formatPhaseRows(const IterationPhases &f_phases);

// A2 fold: f_out[0] = f_read_fail (0 or 1); f_out[1 + i] = max_us of point i;
// f_out[1 + kPhaseFoldPoints + i] = -max_us of point i; f_out[1 + 2 * kPhaseFoldPoints + j] =
// span_max_us of span j. Point i: i < 7 -> (Write, boundary i); 7 <= i < 13 -> (Read, boundary i -
// 7). Span j: j < 4 -> (Write, span j); 4 <= j < 7 -> (Read, span j - 4).
void packPhaseFold(const IterationPhases &f_phases, int64_t f_read_fail,
                   int64_t f_out[kPhaseFoldLength]);
// Writes max_us = f_in[1 + i], min_us = -f_in[1 + kPhaseFoldPoints + i] for the 13 points and
// span_max_us = f_in[1 + 2 * kPhaseFoldPoints + j] for the 7 spans; leaves Read AfterDelete, the
// Read Full span and every other field alone; returns f_in[0].
int64_t unpackPhaseFold(const int64_t f_in[kPhaseFoldLength], IterationPhases &f_phases);

// Suite-end fold of n records: [v_0 .. v_{n-1}, -v_0 .. -v_{n-1}, s_0 .. s_{n-1}],
// v_k = records[k].max_us[Read][AfterDelete], s_k = records[k].span_max_us[Read][Full].
std::vector<int64_t> packReadAfterDeleteFold(const std::vector<IterationPhases> &f_records);
// Writes max_us[Read][AfterDelete] = f_in[k], min_us[Read][AfterDelete] = -f_in[n + k] and
// span_max_us[Read][Full] = f_in[2n + k]; f_in.size() must be 3 * f_records.size().
void unpackReadAfterDeleteFold(const std::vector<int64_t> &f_in,
                               std::vector<IterationPhases> &f_records);

#endif  // _PHASE_TIMELINE_HPP_
