/*
 * Copyright 2026 Serdar Bulut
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

#include <gtest/gtest.h>

#include <algorithm>
#include <chrono>
#include <initializer_list>
#include <lsmio/PhaseTimeline.hpp>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace {

using lsmio::IterationPhases;
using lsmio::PhaseBoundary;
using lsmio::PhaseCapture;
using lsmio::PhaseSide;
using lsmio::PhaseSpan;

constexpr int kW = static_cast<int>(PhaseSide::Write);
constexpr int kR = static_cast<int>(PhaseSide::Read);

// Sets one side's 7 maxima, 7 minima and 4 spans.
void fillSide(IterationPhases &f_phases, int f_side, std::initializer_list<int64_t> f_max,
              std::initializer_list<int64_t> f_min, std::initializer_list<int64_t> f_spans) {
    std::copy(f_max.begin(), f_max.end(), f_phases.max_us[f_side]);
    std::copy(f_min.begin(), f_min.end(), f_phases.min_us[f_side]);
    std::copy(f_spans.begin(), f_spans.end(), f_phases.span_max_us[f_side]);
}

// n zero fields, each with its leading comma.
std::string zeroFields(int f_n) {
    std::string out;
    for (int i = 0; i < f_n; i++) out += ",0";
    return out;
}

}  // namespace

TEST(PhaseTimelineTest, BothSidesRecordedGiveTwoExactLines) {
    IterationPhases phases{};
    phases.iteration = 3;
    phases.bytes = 1048576.0;
    phases.side_recorded[kW] = true;
    phases.side_recorded[kR] = true;
    fillSide(phases, kW, {10, 30, 50, 70, 90, 110, 130}, {-1, -2, -3, -4, -5, -6, -7},
             {201, 202, 203, 204});
    fillSide(phases, kR, {1000, 1100, 1200, 1300, 1400, 1500, 1600},
             {901, 902, 903, 904, 905, 906, 907}, {301, 302, 303, 304});
    EXPECT_EQ(lsmio::formatPhaseRows(phases),
              "phase,write,3,1048576,10,-1,30,-2,50,-3,70,-4,90,-5,110,-6,130,-7,201,202,203,204\n"
              "phase,read,3,1048576,1000,901,1100,902,1200,903,1300,904,1400,905,1500,906,1600,907,"
              "301,302,303,304\n");
}

TEST(PhaseTimelineTest, OnlyWriteRecordedGivesOneWriteLine) {
    IterationPhases phases{};
    phases.iteration = 0;
    phases.bytes = 4096.0;
    phases.side_recorded[kW] = true;
    phases.max_us[kW][static_cast<int>(PhaseBoundary::AfterDelete)] = 7;
    phases.min_us[kW][static_cast<int>(PhaseBoundary::AfterDelete)] = 3;
    phases.span_max_us[kW][static_cast<int>(PhaseSpan::Full)] = 9;
    // The read side is set but not recorded: no read row.
    phases.max_us[kR][static_cast<int>(PhaseBoundary::AfterOpen)] = 99;
    phases.span_max_us[kR][static_cast<int>(PhaseSpan::Run)] = 98;
    EXPECT_EQ(lsmio::formatPhaseRows(phases),
              "phase,write,0,4096" + zeroFields(12) + ",7,3,0,0,0,9\n");
}

TEST(PhaseTimelineTest, OnlyReadRecordedGivesOneReadLine) {
    IterationPhases phases{};
    phases.iteration = 1;
    phases.bytes = 8.0;
    phases.side_recorded[kR] = true;
    phases.max_us[kR][static_cast<int>(PhaseBoundary::BeforeOpen)] = 5;
    phases.min_us[kR][static_cast<int>(PhaseBoundary::BeforeOpen)] = 4;
    phases.span_max_us[kR][static_cast<int>(PhaseSpan::Open)] = 6;
    EXPECT_EQ(lsmio::formatPhaseRows(phases), "phase,read,1,8,5,4" + zeroFields(12) + ",6,0,0,0\n");
}

TEST(PhaseTimelineTest, NeitherSideRecordedGivesEmptyString) {
    IterationPhases phases{};
    phases.iteration = 2;
    phases.bytes = 100.0;
    phases.max_us[0][0] = 5;
    phases.span_max_us[1][3] = 6;
    EXPECT_EQ(lsmio::formatPhaseRows(phases), "");
}

TEST(PhaseTimelineTest, BytesPrintAsIntegerWithoutDecimalPoint) {
    IterationPhases phases{};
    phases.bytes = 2147352576.0;
    phases.side_recorded[kW] = true;
    EXPECT_EQ(lsmio::formatPhaseRows(phases), "phase,write,0,2147352576" + zeroFields(18) + "\n");
    // Above the 32-bit range the value still prints in full.
    phases.bytes = 4294967296.0 * 4.0;
    EXPECT_EQ(lsmio::formatPhaseRows(phases), "phase,write,0,17179869184" + zeroFields(18) + "\n");
}

TEST(PhaseTimelineTest, LargeAndNegativeValuesPrintAsIntegers) {
    IterationPhases phases{};
    phases.iteration = 4;
    phases.bytes = 1.0;
    phases.side_recorded[kR] = true;
    fillSide(phases, kR, {0, 1, 3000000000LL, 9007199254740993LL, -1, -9007199254740993LL, 42},
             {-5, 0, 2999999999LL, -3000000000LL, -2, -9007199254740994LL, 40},
             {5, 9007199254740993LL, 0, 7});
    EXPECT_EQ(lsmio::formatPhaseRows(phases),
              "phase,read,4,1,0,-5,1,0,3000000000,2999999999,9007199254740993,-3000000000,-1,-2,"
              "-9007199254740993,-9007199254740994,42,40,5,9007199254740993,0,7\n");
}

TEST(PhaseTimelineTest, FormatPhaseBlockEmptyAndMultipleRecords) {
    std::vector<IterationPhases> empty;
    EXPECT_EQ(lsmio::formatPhaseBlock("Native:test", empty), "Phases: Native:test\n");

    IterationPhases first{};
    first.iteration = 0;
    first.bytes = 1024.0;
    first.side_recorded[kW] = true;

    IterationPhases second{};
    second.iteration = 1;
    second.bytes = 2048.0;
    second.side_recorded[kR] = true;

    EXPECT_EQ(lsmio::formatPhaseBlock("Native:test", {first, second}),
              "Phases: Native:test\n"
              "phase,write,0,1024" +
                  zeroFields(18) +
                  "\n"
                  "phase,read,1,2048" +
                  zeroFields(18) + "\n");
}

TEST(PhaseTimelineTest, PackPhaseFoldLayout) {
    IterationPhases phases{};
    for (int b = 0; b < 7; b++) {
        phases.max_us[kW][b] = 10 + b;
        phases.max_us[kR][b] = 20 + b;  // the read afterDelete (26) is not in the fold
        phases.min_us[kW][b] = -999;    // the minima are not read
        phases.min_us[kR][b] = -999;
    }
    fillSide(phases, kW, {10, 11, 12, 13, 14, 15, 16}, {-999, -999, -999, -999, -999, -999, -999},
             {101, 102, 103, 104});
    fillSide(phases, kR, {20, 21, 22, 23, 24, 25, 26}, {-999, -999, -999, -999, -999, -999, -999},
             {201, 202, 203, 204});  // the read full span (204) is not in the fold
    int64_t fold[lsmio::kPhaseFoldLength];
    lsmio::packPhaseFold(phases, 1, fold);
    const std::vector<int64_t> expected = {
        1,   10,  11,  12,  13,  14,  15,  16,  20,  21,  22,  23,  24,  25,  -10, -11, -12,
        -13, -14, -15, -16, -20, -21, -22, -23, -24, -25, 101, 102, 103, 104, 201, 202, 203};
    ASSERT_EQ(expected.size(), static_cast<size_t>(lsmio::kPhaseFoldLength));
    EXPECT_EQ(std::vector<int64_t>(fold, fold + lsmio::kPhaseFoldLength), expected);
}

TEST(PhaseTimelineTest, UnpackOfLocalFoldIsIdentity) {
    IterationPhases local{};
    for (int b = 0; b < 7; b++) {
        local.max_us[kW][b] = 100 * (b + 1) - 300;
        local.max_us[kR][b] = 1000 + 7 * b;
    }
    fillSide(local, kW, {-200, -100, 0, 100, 200, 300, 400}, {0, 0, 0, 0, 0, 0, 0},
             {11, 12, 13, 14});
    fillSide(local, kR, {1000, 1007, 1014, 1021, 1028, 1035, 1042}, {0, 0, 0, 0, 0, 0, 0},
             {21, 22, 23, 24});
    int64_t fold[lsmio::kPhaseFoldLength];
    lsmio::packPhaseFold(local, 0, fold);

    IterationPhases out{};
    out.iteration = 8;
    out.bytes = 4096.0;
    out.side_recorded[kW] = true;
    out.max_us[kR][6] = 77;  // read afterDelete: not in the fold, so unchanged
    out.min_us[kR][6] = 66;
    out.span_max_us[kR][3] = 88;  // read full span: not in the fold, so unchanged
    EXPECT_EQ(lsmio::unpackPhaseFold(fold, out), 0);
    for (int b = 0; b < 7; b++) {
        EXPECT_EQ(out.max_us[kW][b], local.max_us[kW][b]) << b;
        EXPECT_EQ(out.min_us[kW][b], local.max_us[kW][b]) << b;
    }
    for (int b = 0; b < 6; b++) {
        EXPECT_EQ(out.max_us[kR][b], local.max_us[kR][b]) << b;
        EXPECT_EQ(out.min_us[kR][b], local.max_us[kR][b]) << b;
    }
    for (int s = 0; s < 4; s++) EXPECT_EQ(out.span_max_us[kW][s], local.span_max_us[kW][s]) << s;
    for (int s = 0; s < 3; s++) EXPECT_EQ(out.span_max_us[kR][s], local.span_max_us[kR][s]) << s;
    EXPECT_EQ(out.max_us[kR][6], 77);
    EXPECT_EQ(out.min_us[kR][6], 66);
    EXPECT_EQ(out.span_max_us[kR][3], 88);
    EXPECT_EQ(out.iteration, 8);
    EXPECT_EQ(out.bytes, 4096.0);
    EXPECT_TRUE(out.side_recorded[kW]);
    EXPECT_FALSE(out.side_recorded[kR]);
}

TEST(PhaseTimelineTest, FoldOverTwoRanksGivesMaxAndMin) {
    IterationPhases a{};
    IterationPhases b{};
    for (int i = 0; i < 7; i++) {
        a.max_us[kW][i] = (i % 2 == 0) ? 50 + i : -50 - i;
        b.max_us[kW][i] = (i % 2 == 0) ? -20 - i : 70 + i;
        a.max_us[kR][i] = (i % 3 == 0) ? 500 + i : 100 + i;
        b.max_us[kR][i] = (i % 3 == 0) ? 400 + i : 300 + i;
    }
    fillSide(a, kW, {50, -51, 52, -53, 54, -55, 56}, {0, 0, 0, 0, 0, 0, 0}, {5, 40, 7, 30});
    fillSide(b, kW, {-20, 71, -22, 73, -24, 75, -26}, {0, 0, 0, 0, 0, 0, 0}, {9, 10, 11, 12});
    fillSide(a, kR, {500, 101, 102, 503, 104, 105, 506}, {0, 0, 0, 0, 0, 0, 0}, {1, 22, 3, 0});
    fillSide(b, kR, {400, 301, 302, 403, 304, 305, 406}, {0, 0, 0, 0, 0, 0, 0}, {8, 2, 9, 0});

    int64_t fa[lsmio::kPhaseFoldLength];
    int64_t fb[lsmio::kPhaseFoldLength];
    lsmio::packPhaseFold(a, 0, fa);
    lsmio::packPhaseFold(b, 1, fb);
    int64_t reduced[lsmio::kPhaseFoldLength];
    for (int i = 0; i < lsmio::kPhaseFoldLength; i++) reduced[i] = std::max(fa[i], fb[i]);

    IterationPhases out{};
    EXPECT_EQ(lsmio::unpackPhaseFold(reduced, out), 1);  // 0 OR 1
    for (int side = 0; side < 2; side++) {
        const IterationPhases &x = a;
        const IterationPhases &y = b;
        const int points = (side == kW) ? 7 : 6;
        for (int i = 0; i < points; i++) {
            EXPECT_EQ(out.max_us[side][i], std::max(x.max_us[side][i], y.max_us[side][i]))
                << side << "/" << i;
            EXPECT_EQ(out.min_us[side][i], std::min(x.max_us[side][i], y.max_us[side][i]))
                << side << "/" << i;
            EXPECT_GE(out.max_us[side][i], out.min_us[side][i]);
        }
        const int spans = (side == kW) ? 4 : 3;
        for (int s = 0; s < spans; s++) {
            EXPECT_EQ(out.span_max_us[side][s],
                      std::max(x.span_max_us[side][s], y.span_max_us[side][s]))
                << side << "/" << s;
        }
    }
    // A flag of 0 on both ranks stays 0.
    lsmio::packPhaseFold(a, 0, fa);
    lsmio::packPhaseFold(b, 0, fb);
    for (int i = 0; i < lsmio::kPhaseFoldLength; i++) reduced[i] = std::max(fa[i], fb[i]);
    EXPECT_EQ(lsmio::unpackPhaseFold(reduced, out), 0);
}

TEST(PhaseTimelineTest, ReadAfterDeleteFold) {
    std::vector<IterationPhases> rankA(2);
    std::vector<IterationPhases> rankB(2);
    const int64_t deleteA[2] = {100, 200};
    const int64_t deleteB[2] = {150, 150};
    const int64_t fullA[2] = {10, 20};
    const int64_t fullB[2] = {5, 30};
    for (int k = 0; k < 2; k++) {
        rankA[k].max_us[kR][6] = deleteA[k];
        rankA[k].span_max_us[kR][3] = fullA[k];
        rankB[k].max_us[kR][6] = deleteB[k];
        rankB[k].span_max_us[kR][3] = fullB[k];
    }
    const std::vector<int64_t> fa = lsmio::packReadAfterDeleteFold(rankA);
    const std::vector<int64_t> fb = lsmio::packReadAfterDeleteFold(rankB);
    ASSERT_EQ(fa.size(), 6u);
    EXPECT_EQ(fa, (std::vector<int64_t>{100, 200, -100, -200, 10, 20}));
    std::vector<int64_t> reduced(6);
    for (size_t i = 0; i < 6; i++) reduced[i] = std::max(fa[i], fb[i]);

    std::vector<IterationPhases> out(2);
    out[0].iteration = 0;
    out[1].iteration = 1;
    out[0].max_us[kW][2] = 7;  // untouched by the unpack
    out[1].max_us[kR][5] = 9;
    lsmio::unpackReadAfterDeleteFold(reduced, out);
    EXPECT_EQ(out[0].max_us[kR][6], 150);
    EXPECT_EQ(out[1].max_us[kR][6], 200);
    EXPECT_EQ(out[0].min_us[kR][6], 100);
    EXPECT_EQ(out[1].min_us[kR][6], 150);
    EXPECT_EQ(out[0].span_max_us[kR][3], 10);
    EXPECT_EQ(out[1].span_max_us[kR][3], 30);
    EXPECT_EQ(out[0].max_us[kW][2], 7);
    EXPECT_EQ(out[1].max_us[kR][5], 9);
    EXPECT_EQ(out[1].iteration, 1);
}

TEST(PhaseTimelineTest, ReadAfterDeleteFoldOfNoRecordsIsEmpty) {
    std::vector<IterationPhases> none;
    EXPECT_TRUE(lsmio::packReadAfterDeleteFold(none).empty());
    lsmio::unpackReadAfterDeleteFold({}, none);
    EXPECT_TRUE(none.empty());
}

TEST(PhaseTimelineTest, ReadAfterDeleteFoldOfWrongSizeThrows) {
    std::vector<IterationPhases> records(2);
    EXPECT_THROW(lsmio::unpackReadAfterDeleteFold(std::vector<int64_t>(5), records),
                 std::invalid_argument);
}

TEST(PhaseTimelineTest, PhaseCaptureSetPointOffsetsSpansAndReset) {
    using namespace std::chrono;
    const PhaseCapture::TimePoint base(microseconds(1000000));

    PhaseCapture cap;
    cap.setPoint(PhaseSide::Write, PhaseBoundary::BeforeOpen, base - microseconds(150));
    cap.setPoint(PhaseSide::Write, PhaseBoundary::OpenDone, base - microseconds(25));
    cap.setPoint(PhaseSide::Write, PhaseBoundary::AfterOpen, base);
    cap.setPoint(PhaseSide::Write, PhaseBoundary::BeforeClose, base + microseconds(300));
    cap.setPoint(PhaseSide::Write, PhaseBoundary::CloseDone, base + microseconds(340));
    cap.setPoint(PhaseSide::Write, PhaseBoundary::AfterClose, base + microseconds(360));
    cap.setPoint(PhaseSide::Write, PhaseBoundary::AfterDelete, base + microseconds(400));

    cap.setPoint(PhaseSide::Read, PhaseBoundary::BeforeOpen, base + microseconds(1000));
    cap.setPoint(PhaseSide::Read, PhaseBoundary::OpenDone, base + microseconds(1050));
    cap.setPoint(PhaseSide::Read, PhaseBoundary::AfterOpen, base + microseconds(1080));
    cap.setPoint(PhaseSide::Read, PhaseBoundary::BeforeClose, base + microseconds(1500));
    cap.setPoint(PhaseSide::Read, PhaseBoundary::CloseDone, base + microseconds(1560));
    cap.setPoint(PhaseSide::Read, PhaseBoundary::AfterClose, base + microseconds(1580));
    cap.setPoint(PhaseSide::Read, PhaseBoundary::AfterDelete, base + microseconds(1620));

    EXPECT_EQ(cap.offsetUs(PhaseSide::Write, PhaseBoundary::BeforeOpen), -150);
    EXPECT_EQ(cap.offsetUs(PhaseSide::Write, PhaseBoundary::OpenDone), -25);
    EXPECT_EQ(cap.offsetUs(PhaseSide::Write, PhaseBoundary::AfterOpen), 0);
    EXPECT_EQ(cap.offsetUs(PhaseSide::Write, PhaseBoundary::AfterDelete), 400);
    EXPECT_EQ(cap.offsetUs(PhaseSide::Read, PhaseBoundary::BeforeOpen), 1000);
    EXPECT_EQ(cap.offsetUs(PhaseSide::Read, PhaseBoundary::AfterDelete), 1620);

    EXPECT_EQ(cap.spanUs(PhaseSide::Write, PhaseBoundary::BeforeOpen, PhaseBoundary::OpenDone),
              125);
    EXPECT_EQ(cap.spanUs(PhaseSide::Write, PhaseBoundary::BeforeClose, PhaseBoundary::CloseDone),
              40);
    EXPECT_EQ(cap.spanUs(PhaseSide::Write, PhaseBoundary::BeforeOpen, PhaseBoundary::CloseDone),
              490);
    EXPECT_EQ(cap.spanUs(PhaseSide::Write, PhaseBoundary::BeforeOpen, PhaseBoundary::AfterDelete),
              550);
    EXPECT_EQ(cap.spanUs(PhaseSide::Read, PhaseBoundary::BeforeOpen, PhaseBoundary::AfterDelete),
              620);

    // resetSide(Read) zeroes Read only and preserves Write::AfterOpen origin.
    cap.resetSide(PhaseSide::Read);
    EXPECT_EQ(cap.offsetUs(PhaseSide::Write, PhaseBoundary::BeforeOpen), -150);
    EXPECT_EQ(cap.offsetUs(PhaseSide::Write, PhaseBoundary::AfterDelete), 400);
    EXPECT_EQ(cap.spanUs(PhaseSide::Read, PhaseBoundary::BeforeOpen, PhaseBoundary::AfterDelete),
              0);

    // resetSide(Write) zeroes Write only and preserves Read points.
    cap.setPoint(PhaseSide::Read, PhaseBoundary::BeforeOpen, base + microseconds(500));
    cap.setPoint(PhaseSide::Read, PhaseBoundary::AfterDelete, base + microseconds(700));
    cap.resetSide(PhaseSide::Write);
    EXPECT_EQ(cap.spanUs(PhaseSide::Write, PhaseBoundary::BeforeOpen, PhaseBoundary::AfterDelete),
              0);
    EXPECT_EQ(cap.spanUs(PhaseSide::Read, PhaseBoundary::BeforeOpen, PhaseBoundary::AfterDelete),
              200);

    // reset() zeroes both sides.
    cap.reset();
    EXPECT_EQ(cap.offsetUs(PhaseSide::Read, PhaseBoundary::AfterDelete), 0);
    EXPECT_EQ(cap.spanUs(PhaseSide::Read, PhaseBoundary::BeforeOpen, PhaseBoundary::AfterDelete),
              0);
}

TEST(PhaseTimelineTest, PhaseCaptureLiveClockIsMonotonic) {
    PhaseCapture cap;
    cap.capture(PhaseSide::Write, PhaseBoundary::BeforeOpen);
    std::this_thread::sleep_for(std::chrono::microseconds(50));
    cap.capture(PhaseSide::Write, PhaseBoundary::AfterOpen);
    std::this_thread::sleep_for(std::chrono::microseconds(50));
    cap.capture(PhaseSide::Write, PhaseBoundary::AfterDelete);

    EXPECT_LE(cap.offsetUs(PhaseSide::Write, PhaseBoundary::BeforeOpen), 0);
    EXPECT_EQ(cap.offsetUs(PhaseSide::Write, PhaseBoundary::AfterOpen), 0);
    EXPECT_GE(cap.offsetUs(PhaseSide::Write, PhaseBoundary::AfterDelete), 0);
    EXPECT_GE(cap.spanUs(PhaseSide::Write, PhaseBoundary::BeforeOpen, PhaseBoundary::AfterDelete),
              0);
}

TEST(PhaseTimelineTest, PopulateSideAndPopulateAfterDelete) {
    using namespace std::chrono;
    const PhaseCapture::TimePoint base(microseconds(5000000));

    PhaseCapture cap;
    cap.setPoint(PhaseSide::Write, PhaseBoundary::BeforeOpen, base - microseconds(100));
    cap.setPoint(PhaseSide::Write, PhaseBoundary::OpenDone, base - microseconds(20));
    cap.setPoint(PhaseSide::Write, PhaseBoundary::AfterOpen, base);
    cap.setPoint(PhaseSide::Write, PhaseBoundary::BeforeClose, base + microseconds(100));
    cap.setPoint(PhaseSide::Write, PhaseBoundary::CloseDone, base + microseconds(130));
    cap.setPoint(PhaseSide::Write, PhaseBoundary::AfterClose, base + microseconds(150));
    cap.setPoint(PhaseSide::Write, PhaseBoundary::AfterDelete, base + microseconds(200));

    cap.setPoint(PhaseSide::Read, PhaseBoundary::BeforeOpen, base + microseconds(500));
    cap.setPoint(PhaseSide::Read, PhaseBoundary::OpenDone, base + microseconds(510));
    cap.setPoint(PhaseSide::Read, PhaseBoundary::AfterOpen, base + microseconds(520));
    cap.setPoint(PhaseSide::Read, PhaseBoundary::BeforeClose, base + microseconds(600));
    cap.setPoint(PhaseSide::Read, PhaseBoundary::CloseDone, base + microseconds(640));
    cap.setPoint(PhaseSide::Read, PhaseBoundary::AfterClose, base + microseconds(650));
    cap.setPoint(PhaseSide::Read, PhaseBoundary::AfterDelete, base + microseconds(700));

    IterationPhases phases{};
    phases.iteration = 9;
    phases.bytes = 12345.0;
    phases.side_recorded[kW] = true;
    phases.max_us[kR][6] = 888;
    phases.min_us[kR][6] = 777;
    phases.span_max_us[kR][3] = 999;

    // Populate Write with AfterDelete included.
    cap.populateSide(PhaseSide::Write, phases, true);
    EXPECT_EQ(phases.iteration, 9);
    EXPECT_EQ(phases.bytes, 12345.0);
    EXPECT_TRUE(phases.side_recorded[kW]);
    EXPECT_FALSE(phases.side_recorded[kR]);
    EXPECT_EQ(phases.max_us[kW][0], -100);
    EXPECT_EQ(phases.min_us[kW][0], -100);
    EXPECT_EQ(phases.max_us[kW][2], 0);
    EXPECT_EQ(phases.max_us[kW][6], 200);
    EXPECT_EQ(phases.min_us[kW][6], 200);
    EXPECT_EQ(phases.span_max_us[kW][static_cast<int>(PhaseSpan::Open)], 80);
    EXPECT_EQ(phases.span_max_us[kW][static_cast<int>(PhaseSpan::Close)], 30);
    EXPECT_EQ(phases.span_max_us[kW][static_cast<int>(PhaseSpan::Run)], 230);
    EXPECT_EQ(phases.span_max_us[kW][static_cast<int>(PhaseSpan::Full)], 300);
    // Read untouched.
    EXPECT_EQ(phases.max_us[kR][6], 888);
    EXPECT_EQ(phases.min_us[kR][6], 777);
    EXPECT_EQ(phases.span_max_us[kR][3], 999);

    // Populate Read with AfterDelete excluded.
    cap.populateSide(PhaseSide::Read, phases, false);
    EXPECT_EQ(phases.max_us[kR][0], 500);
    EXPECT_EQ(phases.min_us[kR][0], 500);
    EXPECT_EQ(phases.max_us[kR][5], 650);
    EXPECT_EQ(phases.span_max_us[kR][static_cast<int>(PhaseSpan::Open)], 10);
    EXPECT_EQ(phases.span_max_us[kR][static_cast<int>(PhaseSpan::Close)], 40);
    EXPECT_EQ(phases.span_max_us[kR][static_cast<int>(PhaseSpan::Run)], 140);
    // AfterDelete and Full remain untouched.
    EXPECT_EQ(phases.max_us[kR][6], 888);
    EXPECT_EQ(phases.min_us[kR][6], 777);
    EXPECT_EQ(phases.span_max_us[kR][3], 999);

    // Populate Read AfterDelete separately.
    cap.populateAfterDelete(PhaseSide::Read, phases);
    EXPECT_EQ(phases.max_us[kR][6], 700);
    EXPECT_EQ(phases.min_us[kR][6], 700);
    EXPECT_EQ(phases.span_max_us[kR][3], 200);

    // Populate Write AfterDelete separately as well.
    cap.setPoint(PhaseSide::Write, PhaseBoundary::AfterDelete, base + microseconds(250));
    cap.populateAfterDelete(PhaseSide::Write, phases);
    EXPECT_EQ(phases.max_us[kW][6], 250);
    EXPECT_EQ(phases.min_us[kW][6], 250);
    EXPECT_EQ(phases.span_max_us[kW][3], 350);
}

TEST(PhaseTimelineTest, ClearPhaseSideClearsTargetSideOnly) {
    IterationPhases phases{};
    phases.iteration = 5;
    phases.bytes = 65536.0;
    phases.side_recorded[kW] = true;
    phases.side_recorded[kR] = true;
    fillSide(phases, kW, {1, 2, 3, 4, 5, 6, 7}, {-1, -2, -3, -4, -5, -6, -7}, {10, 20, 30, 40});
    fillSide(phases, kR, {11, 12, 13, 14, 15, 16, 17}, {1, 2, 3, 4, 5, 6, 7}, {110, 120, 130, 140});

    lsmio::clearPhaseSide(PhaseSide::Read, phases);
    EXPECT_EQ(phases.iteration, 5);
    EXPECT_EQ(phases.bytes, 65536.0);
    EXPECT_TRUE(phases.side_recorded[kW]);
    EXPECT_FALSE(phases.side_recorded[kR]);
    for (int b = 0; b < 7; b++) {
        EXPECT_EQ(phases.max_us[kR][b], 0);
        EXPECT_EQ(phases.min_us[kR][b], 0);
        EXPECT_EQ(phases.max_us[kW][b], b + 1);
        EXPECT_EQ(phases.min_us[kW][b], -(b + 1));
    }
    for (int s = 0; s < 4; s++) {
        EXPECT_EQ(phases.span_max_us[kR][s], 0);
        EXPECT_EQ(phases.span_max_us[kW][s], (s + 1) * 10);
    }

    lsmio::clearPhaseSide(PhaseSide::Write, phases);
    EXPECT_FALSE(phases.side_recorded[kW]);
    for (int b = 0; b < 7; b++) {
        EXPECT_EQ(phases.max_us[kW][b], 0);
        EXPECT_EQ(phases.min_us[kW][b], 0);
    }
    for (int s = 0; s < 4; s++) {
        EXPECT_EQ(phases.span_max_us[kW][s], 0);
    }
}

TEST(PhaseTimelineTest, SidePhaseFoldLayoutIdentityMultiRankEmptyAndThrow) {
    std::vector<IterationPhases> none;
    EXPECT_TRUE(lsmio::packSidePhaseFold(PhaseSide::Write, none).empty());
    lsmio::unpackSidePhaseFold(PhaseSide::Write, {}, none);
    EXPECT_TRUE(none.empty());

    std::vector<IterationPhases> bad(2);
    EXPECT_THROW(lsmio::unpackSidePhaseFold(PhaseSide::Read, std::vector<int64_t>(17), bad),
                 std::invalid_argument);

    // Layout & single-rank identity on Write side.
    IterationPhases wRec{};
    fillSide(wRec, kW, {-100, -50, 0, 10, 20, 30, 40}, {0, 0, 0, 0, 0, 0, 0}, {50, 10, 130, 140});
    const std::vector<int64_t> wFold = lsmio::packSidePhaseFold(PhaseSide::Write, {wRec});
    const std::vector<int64_t> expectedWFold = {-100, -50, 0,   10,  20,  30, 40, 100, 50,
                                                0,    -10, -20, -30, -40, 50, 10, 130, 140};
    ASSERT_EQ(wFold.size(), static_cast<size_t>(lsmio::kPhaseSideFoldLength));
    EXPECT_EQ(wFold, expectedWFold);

    std::vector<IterationPhases> wOut(1);
    wOut[0].iteration = 7;
    wOut[0].bytes = 8192.0;
    wOut[0].side_recorded[kW] = false;
    wOut[0].side_recorded[kR] = true;
    wOut[0].max_us[kR][0] = 999;
    lsmio::unpackSidePhaseFold(PhaseSide::Write, wFold, wOut);
    EXPECT_EQ(wOut[0].iteration, 7);
    EXPECT_EQ(wOut[0].bytes, 8192.0);
    EXPECT_FALSE(wOut[0].side_recorded[kW]);
    EXPECT_TRUE(wOut[0].side_recorded[kR]);
    EXPECT_EQ(wOut[0].max_us[kR][0], 999);
    for (int b = 0; b < 7; b++) {
        EXPECT_EQ(wOut[0].max_us[kW][b], wRec.max_us[kW][b]);
        EXPECT_EQ(wOut[0].min_us[kW][b], wRec.max_us[kW][b]);
    }
    for (int s = 0; s < 4; s++) {
        EXPECT_EQ(wOut[0].span_max_us[kW][s], wRec.span_max_us[kW][s]);
    }

    // Multi-rank max/min over 2 records on Read side (preserving Write side).
    std::vector<IterationPhases> rankA(2);
    std::vector<IterationPhases> rankB(2);
    fillSide(rankA[0], kR, {100, -20, 300, 400, 500, 600, 700}, {0, 0, 0, 0, 0, 0, 0},
             {10, 20, 30, 40});
    fillSide(rankB[0], kR, {50, -50, 350, 200, 550, 500, 800}, {0, 0, 0, 0, 0, 0, 0},
             {15, 10, 35, 30});
    fillSide(rankA[1], kR, {1000, 1100, 1200, 1300, 1400, 1500, 1600}, {0, 0, 0, 0, 0, 0, 0},
             {5, 6, 7, 8});
    fillSide(rankB[1], kR, {1200, 900, 1250, 1100, 1450, 1300, 1700}, {0, 0, 0, 0, 0, 0, 0},
             {9, 4, 11, 6});

    const std::vector<int64_t> fa = lsmio::packSidePhaseFold(PhaseSide::Read, rankA);
    const std::vector<int64_t> fb = lsmio::packSidePhaseFold(PhaseSide::Read, rankB);
    ASSERT_EQ(fa.size(), static_cast<size_t>(2 * lsmio::kPhaseSideFoldLength));
    std::vector<int64_t> reduced(fa.size());
    for (size_t i = 0; i < fa.size(); i++) {
        reduced[i] = std::max(fa[i], fb[i]);
    }

    std::vector<IterationPhases> out(2);
    out[0].iteration = 0;
    out[1].iteration = 1;
    out[0].max_us[kW][2] = 42;
    out[1].span_max_us[kW][1] = 84;
    lsmio::unpackSidePhaseFold(PhaseSide::Read, reduced, out);
    for (size_t k = 0; k < 2; k++) {
        for (int b = 0; b < 7; b++) {
            EXPECT_EQ(out[k].max_us[kR][b],
                      std::max(rankA[k].max_us[kR][b], rankB[k].max_us[kR][b]));
            EXPECT_EQ(out[k].min_us[kR][b],
                      std::min(rankA[k].max_us[kR][b], rankB[k].max_us[kR][b]));
        }
        for (int s = 0; s < 4; s++) {
            EXPECT_EQ(out[k].span_max_us[kR][s],
                      std::max(rankA[k].span_max_us[kR][s], rankB[k].span_max_us[kR][s]));
        }
    }
    EXPECT_EQ(out[0].max_us[kW][2], 42);
    EXPECT_EQ(out[1].span_max_us[kW][1], 84);
}
