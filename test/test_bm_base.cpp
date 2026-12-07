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

#include <gtest/gtest.h>
#include <unistd.h>

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <lsmio/lsmio.hpp>
#include <ostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

#include "KeyPermutation.hpp"
#include "PhaseTimeline.hpp"
#include "bm_base.hpp"

namespace {

enum class MpiEventKind {
    WritePrepare,
    WriteCleanup,
    ReadPrepare,
    ReadCleanup,
    Barrier,
    Allreduce,
};

enum class MpiTypeKind {
    None,
    Int,
    Int64,
};

enum class MpiOpKind {
    None,
    Lor,
    Max,
    Other,
};

struct MpiEvent {
    MpiEventKind kind;
    int count = 0;
    MpiTypeKind type = MpiTypeKind::None;
    MpiOpKind op = MpiOpKind::None;

    bool operator==(const MpiEvent &f_other) const {
        return kind == f_other.kind && count == f_other.count && type == f_other.type &&
               op == f_other.op;
    }

    bool operator!=(const MpiEvent &f_other) const {
        return !(*this == f_other);
    }
};

std::ostream &operator<<(std::ostream &f_os, MpiTypeKind f_type) {
    switch (f_type) {
        case MpiTypeKind::None:
            return f_os << "None";
        case MpiTypeKind::Int:
            return f_os << "Int";
        case MpiTypeKind::Int64:
            return f_os << "Int64";
    }
    return f_os;
}

std::ostream &operator<<(std::ostream &f_os, MpiOpKind f_op) {
    switch (f_op) {
        case MpiOpKind::None:
            return f_os << "None";
        case MpiOpKind::Lor:
            return f_os << "Lor";
        case MpiOpKind::Max:
            return f_os << "Max";
        case MpiOpKind::Other:
            return f_os << "Other";
    }
    return f_os;
}

std::ostream &operator<<(std::ostream &f_os, const MpiEvent &f_event) {
    switch (f_event.kind) {
        case MpiEventKind::WritePrepare:
            return f_os << "WritePrepare";
        case MpiEventKind::WriteCleanup:
            return f_os << "WriteCleanup";
        case MpiEventKind::ReadPrepare:
            return f_os << "ReadPrepare";
        case MpiEventKind::ReadCleanup:
            return f_os << "ReadCleanup";
        case MpiEventKind::Barrier:
            return f_os << "Barrier";
        case MpiEventKind::Allreduce:
            return f_os << "Allreduce(" << f_event.count << "," << f_event.type << "," << f_event.op
                        << ")";
    }
    return f_os;
}

MpiEvent allreduceEvent(int f_count, MpiTypeKind f_type, MpiOpKind f_op) {
    return MpiEvent{MpiEventKind::Allreduce, f_count, f_type, f_op};
}

// While gMpiRecording is set, the MPI_Barrier and MPI_Allreduce defined below log an event and act
// as a one-rank run without MPI; the prepare and cleanup hooks of MockBM log theirs too.
bool gMpiRecording = false;
std::vector<MpiEvent> gMpiEvents;

void recordEvent(MpiEventKind f_kind) {
    if (gMpiRecording) {
        gMpiEvents.push_back(MpiEvent{f_kind});
    }
}

}  // namespace

extern "C" int MPI_Barrier(MPI_Comm f_comm) {
    if (!gMpiRecording) {
        return PMPI_Barrier(f_comm);
    }
    recordEvent(MpiEventKind::Barrier);
    return MPI_SUCCESS;
}

extern "C" int MPI_Allreduce(const void *f_send, void *f_recv, int f_count, MPI_Datatype f_type,
                             MPI_Op f_op, MPI_Comm f_comm) {
    if (!gMpiRecording) {
        return PMPI_Allreduce(f_send, f_recv, f_count, f_type, f_op, f_comm);
    }
    size_t width = 0;
    MpiTypeKind type_kind = MpiTypeKind::None;
    if (f_type == MPI_INT) {
        width = sizeof(int);
        type_kind = MpiTypeKind::Int;
    } else if (f_type == MPI_INT64_T) {
        width = sizeof(int64_t);
        type_kind = MpiTypeKind::Int64;
    } else {
        ADD_FAILURE() << "MPI_Allreduce of an unsupported datatype";
        return MPI_ERR_TYPE;
    }
    const MpiOpKind op_kind = (f_op == MPI_LOR)   ? MpiOpKind::Lor
                              : (f_op == MPI_MAX) ? MpiOpKind::Max
                                                  : MpiOpKind::Other;
    gMpiEvents.push_back(allreduceEvent(f_count, type_kind, op_kind));
    if (f_send != MPI_IN_PLACE) {
        std::memcpy(f_recv, f_send, width * static_cast<size_t>(f_count));
    }
    return MPI_SUCCESS;
}

class MockBM : public BMBase {
  public:
    bool failWrite = false;
    bool failRead = false;
    int writeFailureCount = 0;
    int readFailureCount = 0;
    int writePrepareCalls = 0;
    int readPrepareCalls = 0;
    int writeCleanupCalls = 0;
    int readCleanupCalls = 0;
    std::string fillerAtWritePrepare;
    std::string fillerAtReadPrepare;
    std::unordered_map<std::string, std::string> kvStore;
    // Sleep in each write and read, so that a timed phase lasts at least a microsecond and
    // is not skipped by Benchmark::summaryIteration (which ignores zero durations)
    std::chrono::microseconds opDelay{0};

    using BMBase::doWrite;

    bool doWrite(const std::string &key, const std::string &value) override {
        if (opDelay.count() > 0) {
            std::this_thread::sleep_for(opDelay);
        }
        if (failWrite) {
            writeFailureCount++;
            return false;
        }
        kvStore[key] = value;
        return true;
    }

    virtual bool doRead(const std::string key, std::string *value) override {
        if (opDelay.count() > 0) {
            std::this_thread::sleep_for(opDelay);
        }
        if (failRead) {
            readFailureCount++;
            return false;
        }
        auto it = kvStore.find(key);
        if (it != kvStore.end()) {
            *value = it->second;
            return true;
        }
        return false;
    }

    virtual int writePrepare(bool opt = false) override {
        recordEvent(MpiEventKind::WritePrepare);
        writePrepareCalls++;
        fillerAtWritePrepare = _filler;
        return 0;
    }

    virtual int writeCleanup() override {
        recordEvent(MpiEventKind::WriteCleanup);
        writeCleanupCalls++;
        return 0;
    }

    virtual int readPrepare(bool opt = false) override {
        recordEvent(MpiEventKind::ReadPrepare);
        readPrepareCalls++;
        fillerAtReadPrepare = _filler;
        return 0;
    }

    virtual int readCleanup() override {
        recordEvent(MpiEventKind::ReadCleanup);
        readCleanupCalls++;
        return 0;
    }

    // Public inspectors for internal BMBase protected state
    const std::string &getBenchResultsWrite() const {
        return _benchResultsWrite;
    }
    const std::string &getBenchResultsRead() const {
        return _benchResultsRead;
    }
    const lsmio::Benchmark &getBenchmark() const {
        return _bm;
    }
    lsmio::Benchmark &getBenchmark() {
        return _bm;
    }
    int *getRandomKeyIndex() const {
        return pRandomKeyIndex;
    }
    using BMBase::benchIteration;
    using BMBase::makeFiller;
    using BMBase::makeKey;
    using BMBase::makeValue;
    const std::string &getBMPath() const {
        return _lsmioBMPath;
    }
    std::string path(bool f_opt1, bool f_opt2) {
        return genDBPath(f_opt1, f_opt2);
    }
    static void setWorldRank(int f_rank) {
        mpiWorldRank = f_rank;
    }
    static void setUseMpi(bool f_use) {
        useMPI = f_use;
    }
    static void setMpiSizes(int f_world_size, int f_size) {
        mpiWorldSize = f_world_size;
        mpiSize = f_size;
    }
    const std::string &getPhaseText() const {
        return m_bench_results_phases;
    }

    std::string headerLines;  // returned by the engineHeaderLines hook
    std::string engineHeaderLines() const override {
        return headerLines;
    }
};

class BMBaseTest : public ::testing::Test {
  protected:
    void SetUp() override {
        gConfigBM.keyCount = 16;
        gConfigBM.recordSize = 64;
        gConfigBM.iterations = 1;
        gConfigBM.useMPIBarrier = false;
        gConfigBM.fileName = "mock_test_db";
        gConfigBM.dirName = "";
    }

    void TearDown() override {
        gConfigBM = BMConfig();
        MockBM::setWorldRank(0);
    }
};

TEST_F(BMBaseTest, PerRankPathSuffix) {
    MockBM::setWorldRank(5);
    gConfigBM.perRankPath = true;
    {
        MockBM bm;
        EXPECT_EQ(bm.getBMPath(), "mock_test_db.mpirank5");
        EXPECT_EQ(bm.path(false, true), "mock_test_db.mpirank5:0:1");
    }
    gConfigBM.dirName = "some_dir";
    {
        MockBM bm;
        EXPECT_EQ(bm.getBMPath(), "some_dir/mock_test_db.mpirank5");
        EXPECT_EQ(bm.path(true, false), "some_dir/mock_test_db.mpirank5:1:0");
    }
    gConfigBM.perRankPath = false;
    {
        MockBM bm;
        EXPECT_EQ(bm.getBMPath(), "some_dir/mock_test_db");
    }
}

TEST_F(BMBaseTest, HappyPathSuccess) {
    MockBM bm;
    int status = bm.benchSuite("MockSuccess");
    EXPECT_EQ(status, lsmio::BM_SUCCESS);
    EXPECT_EQ(bm.writePrepareCalls, 1);
    EXPECT_EQ(bm.readPrepareCalls, 1);
    EXPECT_EQ(bm.writeCleanupCalls, 1);
    EXPECT_EQ(bm.readCleanupCalls, 1);
    EXPECT_EQ(bm.getRandomKeyIndex(), nullptr);
    EXPECT_EQ(bm.getBenchResultsWrite().find("write, FAILED"), std::string::npos);
}

TEST_F(BMBaseTest, WriteFailureHaltsImmediatelyWithoutRetry) {
    MockBM bm;
    bm.failWrite = true;
    gConfigBM.iterations = 5;  // Multi-iteration suite

    int status = bm.benchSuite("MockWriteFail");
    // Assert exit code indicates write failure
    EXPECT_EQ(status, lsmio::BM_ERR_WRITE);
    // Assert INV-ERR-7: Halted immediately after iteration 0, ZERO RETRIES!
    EXPECT_EQ(bm.writePrepareCalls, 1);
    // Assert read phase was skipped entirely
    EXPECT_EQ(bm.readPrepareCalls, 0);
    EXPECT_EQ(bm.readCleanupCalls, 0);
    EXPECT_EQ(bm.writeCleanupCalls, 1);
    // Assert summary row emitted FAILED
    EXPECT_NE(bm.getBenchResultsWrite().find("write, FAILED"), std::string::npos);
    EXPECT_EQ(bm.getRandomKeyIndex(), nullptr);
}

TEST_F(BMBaseTest, ReadFailurePropagates) {
    MockBM bm;
    bm.failRead = true;
    gConfigBM.iterations = 3;

    int status = bm.benchSuite("MockReadFail");
    EXPECT_EQ(status, lsmio::BM_ERR_READ);
    EXPECT_EQ(bm.writePrepareCalls, 1);
    EXPECT_EQ(bm.readPrepareCalls, 1);
    EXPECT_EQ(bm.writeCleanupCalls, 1);
    EXPECT_EQ(bm.readCleanupCalls, 1);
    // Assert read summary row emitted FAILED
    EXPECT_NE(bm.getBenchResultsRead().find("read, FAILED"), std::string::npos);
    EXPECT_EQ(bm.getRandomKeyIndex(), nullptr);
}

TEST_F(BMBaseTest, FailedSummaryRowEmitted) {
    MockBM bm;
    bm.failWrite = true;
    bm.benchSuite("MockWriteFail");
    EXPECT_NE(bm.getBenchResultsWrite().find("write, FAILED"), std::string::npos);
    EXPECT_NE(bm.getBenchResultsRead().find("read, FAILED"), std::string::npos);
}

TEST_F(BMBaseTest, MemorySafetyNoLeak) {
    MockBM bm;
    gConfigBM.iterations = 10;
    int status = bm.benchSuite("MockLeakTest");
    EXPECT_EQ(status, lsmio::BM_SUCCESS);
    EXPECT_EQ(bm.writePrepareCalls, 10);
    EXPECT_EQ(bm.readPrepareCalls, 10);
    EXPECT_EQ(bm.getRandomKeyIndex(), nullptr);
}

TEST_F(BMBaseTest, VirtualFallbackRvalueForwarding) {
    MockBM bm;
    bm.doWrite("test_key", std::string("test_val"));
    EXPECT_EQ(bm.kvStore["test_key"], "test_val");
}

TEST_F(BMBaseTest, EveryRecordIsExactlyRecordSize) {
    MockBM bm;
    // 16 keys: the value header is "0::" to "9::" (3 bytes) or "10::" to "15::" (4 bytes)
    int status = bm.benchSuite("MockRecordSize");
    EXPECT_EQ(status, lsmio::BM_SUCCESS);
    ASSERT_EQ(bm.kvStore.size(), 16u);
    for (const auto &[key, value] : bm.kvStore) {
        EXPECT_EQ(key.size(), 16u) << key;
        EXPECT_EQ(key.size() + value.size(), 64u) << key;
    }
}

TEST_F(BMBaseTest, ReportedBytesAreKeyCountTimesRecordSize) {
    MockBM bm;
    bm.opDelay = std::chrono::microseconds(10);
    // Bandwidth is computed on whole records (key and value), 16 x 64 bytes, not on values
    ASSERT_EQ(bm.benchIteration(0), lsmio::BM_SUCCESS);

    for (const std::string name : {"iwrite", "iread"}) {
        double min = 0, mean = 0, max = 0, totalBytes = 0, totalOps = 0;
        int iterations = 0;
        bm.getBenchmark().summaryIteration(name, min, mean, max, iterations, totalBytes, totalOps);
        EXPECT_EQ(iterations, 1) << name;
        EXPECT_DOUBLE_EQ(totalBytes, 16.0 * 64.0) << name;
        EXPECT_DOUBLE_EQ(totalOps, 16.0) << name;
    }
}

TEST_F(BMBaseTest, KeyAndValueLayout) {
    EXPECT_EQ(MockBM::makeKey(7), "benchmark:000007");
    EXPECT_EQ(MockBM::makeKey(1234567), "benchmark:1234567");

    gConfigBM.recordSize = 24;
    const std::string filler = MockBM::makeFiller();
    EXPECT_EQ(MockBM::makeValue(3, 16, filler), "3::aaaaa");
    EXPECT_EQ(MockBM::makeValue(12, 16, filler), "12::aaaa");
    // A key one byte longer takes that byte from the value
    EXPECT_EQ(MockBM::makeValue(3, 17, filler), "3::aaaa");
    // The record size comes from the filler, not from gConfigBM
    gConfigBM.recordSize = 64;
    EXPECT_EQ(MockBM::makeValue(3, 16, filler), "3::aaaaa");
}

TEST_F(BMBaseTest, FillerIsRecordSizeBytes) {
    gConfigBM.recordSize = 24;
    EXPECT_EQ(MockBM::makeFiller(), std::string(24, 'a'));
    gConfigBM.recordSize = 0;
    EXPECT_EQ(MockBM::makeFiller(), "");
    gConfigBM.recordSize = -5;
    EXPECT_EQ(MockBM::makeFiller(), "");
}

TEST_F(BMBaseTest, FillerIsBuiltBeforeWritePhase) {
    MockBM bm;
    EXPECT_EQ(bm.benchSuite("MockFiller"), lsmio::BM_SUCCESS);
    EXPECT_EQ(bm.fillerAtWritePrepare, std::string(64, 'a'));
    EXPECT_EQ(bm.fillerAtReadPrepare, std::string(64, 'a'));
}

TEST_F(BMBaseTest, ValueIsHeaderAloneBelowMinRecordSize) {
    gConfigBM.recordSize = 18;
    EXPECT_EQ(MockBM::makeValue(12, 16, MockBM::makeFiller()), "12::");
    gConfigBM.recordSize = 0;
    EXPECT_EQ(MockBM::makeValue(12, 16, MockBM::makeFiller()), "12::");
    gConfigBM.recordSize = -5;
    EXPECT_EQ(MockBM::makeValue(12, 16, MockBM::makeFiller()), "12::");
}

TEST(BMBaseRecordSizeTest, MinRecordSizeHoldsLongestKeyAndHeader) {
    // key "benchmark:" + 6 digits, header "<count>::"
    EXPECT_EQ(BMBase::minRecordSize(1), 16 + 3);
    EXPECT_EQ(BMBase::minRecordSize(10), 16 + 3);
    EXPECT_EQ(BMBase::minRecordSize(11), 16 + 4);
    EXPECT_EQ(BMBase::minRecordSize(32768), 16 + 7);
    EXPECT_EQ(BMBase::minRecordSize(1000000), 16 + 8);
    // From 7 index digits on the key grows too
    EXPECT_EQ(BMBase::minRecordSize(1000001), 17 + 9);
    EXPECT_EQ(BMBase::minRecordSize(0), 16 + 3);
}

TEST(BMBaseRecordSizeTest, RecordSizeBelowMinimumIsRejected) {
    char *argv[] = {(char *)"test_bm_base", (char *)"-o", (char *)"mock_test_db",
                    (char *)"--key-count",  (char *)"16", (char *)"--record-size",
                    (char *)"19",           nullptr};
    int argc = 7;

    ASSERT_EXIT(BMBase::beginMain(argc, argv), ::testing::ExitedWithCode(1),
                "Record-size has to be >= 20 for this key-count");
}

TEST(BMBaseRecordSizeTest, RecordSizeAtMinimumIsAccepted) {
    // 20 is the minimum for 16 keys. A later check (transfer size below block size) fails on
    // purpose, so beginMain exits before it sets up logging, and its message shows that the
    // record-size check passed.
    char *argv[] = {(char *)"test_bm_base", (char *)"-o",         (char *)"mock_test_db",
                    (char *)"--key-count",  (char *)"16",         (char *)"--record-size",
                    (char *)"20",           (char *)"--lsmio-bs", (char *)"2048",
                    (char *)"--lsmio-ts",   (char *)"1024",       nullptr};
    int argc = 11;

    ASSERT_EXIT(BMBase::beginMain(argc, argv), ::testing::ExitedWithCode(1),
                "Transfer-size has to be >= block-size");

    // At the minimum, the value of the longest header is that header alone
    gConfigBM.recordSize = 20;
    const std::string filler = MockBM::makeFiller();
    EXPECT_EQ(MockBM::makeValue(15, 16, filler), "15::");
    EXPECT_EQ(MockBM::makeValue(9, 16, filler), "9::a");
}

TEST(BMBaseRecordSizeTest, KeyCountBelowOneIsRejected) {
    char *argv[] = {(char *)"test_bm_base", (char *)"-o", (char *)"mock_test_db",
                    (char *)"--key-count",  (char *)"0",  nullptr};
    int argc = 5;

    ASSERT_EXIT(BMBase::beginMain(argc, argv), ::testing::ExitedWithCode(1),
                "Key-count has to be >= 1");
}

TEST(BMBaseRecordSizeTest, ValueSizeOptionIsGone) {
    char *argv[] = {(char *)"test_bm_base", (char *)"-o", (char *)"mock_test_db",
                    (char *)"--value-size", (char *)"64", nullptr};
    int argc = 5;

    ASSERT_EXIT(
        BMBase::beginMain(argc, argv),
        [](int status) { return WIFEXITED(status) && WEXITSTATUS(status) != 0; }, "");
}

TEST(BMBaseRecordSizeTest, ParameterHeaderPrintsRecordSize) {
    gConfigBM.recordSize = 8388608;
    std::string optStr = genOptionsToString();
    EXPECT_NE(optStr.find("\n recordSize: 8388608"), std::string::npos);
    EXPECT_EQ(optStr.find("valueSize"), std::string::npos);
}

namespace {

// The "phase," rows of a phase text as comma-split fields:
// phase,<side>,<iteration>,<bytes>, then a max and a min for each of the 7 points, then 4 spans
std::vector<std::vector<std::string>> phaseRows(const std::string &f_text) {
    std::vector<std::vector<std::string>> rows;
    std::istringstream lines(f_text);
    std::string line;
    while (std::getline(lines, line)) {
        if (line.rfind("phase,", 0) != 0) continue;
        std::vector<std::string> fields;
        std::istringstream cells(line);
        std::string cell;
        while (std::getline(cells, cell, ',')) fields.push_back(cell);
        rows.push_back(fields);
    }
    return rows;
}

}  // namespace

TEST_F(BMBaseTest, PhaseRowsOnSuccess) {
    gConfigBM.iterations = 3;
    MockBM bm;
    ASSERT_EQ(bm.benchSuite("MockSuccess"), lsmio::BM_SUCCESS);

    const std::string &text = bm.getPhaseText();
    EXPECT_NE(text.find("Phases: MockSuccess\n"), std::string::npos);
    std::vector<std::vector<std::string>> rows = phaseRows(text);
    ASSERT_EQ(rows.size(), 6u);  // per iteration, write then read
    for (int iter = 0; iter < 3; iter++) {
        const std::vector<std::string> &w = rows[2 * iter];
        const std::vector<std::string> &r = rows[2 * iter + 1];
        ASSERT_EQ(w.size(), 22u);
        ASSERT_EQ(r.size(), 22u);
        EXPECT_EQ(w[1], "write");
        EXPECT_EQ(r[1], "read");
        EXPECT_EQ(w[2], std::to_string(iter));
        EXPECT_EQ(r[2], std::to_string(iter));
        EXPECT_EQ(w[3], std::to_string(16 * 64));  // keyCount * recordSize, no MPI
        EXPECT_EQ(r[3], std::to_string(16 * 64));
        // Points: the max at 4 + 2b and the min at 5 + 2b; spans at 18..21.
        long long wo[7], ro[7], ws[4], rs[4];
        for (int b = 0; b < 7; b++) {
            wo[b] = std::stoll(w[4 + 2 * b]);
            ro[b] = std::stoll(r[4 + 2 * b]);
            // One rank without MPI: max and min are the same local value.
            EXPECT_EQ(w[4 + 2 * b], w[5 + 2 * b]) << "write point " << b;
            EXPECT_EQ(r[4 + 2 * b], r[5 + 2 * b]) << "read point " << b;
        }
        for (int s = 0; s < 4; s++) {
            ws[s] = std::stoll(w[18 + s]);
            rs[s] = std::stoll(r[18 + s]);
            EXPECT_GE(ws[s], 0);
            EXPECT_GE(rs[s], 0);
        }
        EXPECT_EQ(wo[2], 0);  // the origin is the write afterOpen
        EXPECT_LE(wo[0], wo[1]);
        EXPECT_LE(wo[1], 0);
        for (int b = 1; b < 7; b++) {
            EXPECT_LE(wo[b - 1], wo[b]);
            EXPECT_LE(ro[b - 1], ro[b]);
        }
        EXPECT_GE(ro[0], wo[6]);
        // One rank: a span is the difference of its two points, up to truncation to microseconds.
        const long long *offsets[2] = {wo, ro};
        const long long *spans[2] = {ws, rs};
        for (int side = 0; side < 2; side++) {
            const long long *o = offsets[side];
            const long long *s = spans[side];
            EXPECT_LE(s[0], s[2]);  // open <= run
            EXPECT_LE(s[2], s[3]);  // run <= full
            EXPECT_LE(s[1], s[2]);  // close <= run
            EXPECT_LE(std::llabs(s[0] - (o[1] - o[0])), 1);
            EXPECT_LE(std::llabs(s[1] - (o[4] - o[3])), 1);
            EXPECT_LE(std::llabs(s[2] - (o[4] - o[0])), 1);
            EXPECT_LE(std::llabs(s[3] - (o[6] - o[0])), 1);
        }
    }
}

TEST_F(BMBaseTest, WriteFailureSuppressesBothPhaseRows) {
    gConfigBM.iterations = 3;
    MockBM bm;
    bm.failWrite = true;
    EXPECT_EQ(bm.benchSuite("MockWriteFail"), lsmio::BM_ERR_WRITE);

    EXPECT_NE(bm.getPhaseText().find("Phases: MockWriteFail\n"), std::string::npos);
    EXPECT_EQ(bm.getPhaseText().find("phase,write"), std::string::npos);
    EXPECT_EQ(bm.getPhaseText().find("phase,read"), std::string::npos);
    EXPECT_TRUE(phaseRows(bm.getPhaseText()).empty());
    // The legacy write row is suppressed in the same way.
    EXPECT_EQ(bm.getBenchResultsWrite().find("iwrite,"), std::string::npos);
    EXPECT_EQ(bm.getRandomKeyIndex(), nullptr);
}

TEST_F(BMBaseTest, ReadFailureSuppressesReadPhaseRow) {
    gConfigBM.iterations = 3;
    MockBM bm;
    bm.failRead = true;
    EXPECT_EQ(bm.benchSuite("MockReadFail"), lsmio::BM_ERR_READ);

    // The suite halts at the first failed iteration: one write row, no read row.
    std::vector<std::vector<std::string>> rows = phaseRows(bm.getPhaseText());
    ASSERT_EQ(rows.size(), 1u);
    EXPECT_EQ(rows[0][1], "write");
    EXPECT_EQ(rows[0][2], "0");
    EXPECT_EQ(bm.getPhaseText().find("phase,read"), std::string::npos);
    // The legacy rows agree: the iwrite row exists, the iread row does not.
    EXPECT_NE(bm.getBenchResultsWrite().find("iwrite"), std::string::npos);
    EXPECT_EQ(bm.getBenchResultsRead().find("iread"), std::string::npos);
    EXPECT_EQ(bm.getRandomKeyIndex(), nullptr);
}

TEST_F(BMBaseTest, TwoSuitesTwoPhaseBlocks) {
    MockBM bm;
    ASSERT_EQ(bm.benchSuite("First Suite"), lsmio::BM_SUCCESS);
    ASSERT_EQ(bm.benchSuite("Second Suite"), lsmio::BM_SUCCESS);

    const std::string &text = bm.getPhaseText();
    size_t first = text.find("Phases: First Suite\n");
    size_t second = text.find("Phases: Second Suite\n");
    ASSERT_NE(first, std::string::npos);
    ASSERT_NE(second, std::string::npos);
    EXPECT_LT(first, second);
    EXPECT_EQ(text.find("Phases: First Suite\n", first + 1), std::string::npos);
    // Each block holds its own suite's rows only (1 iteration: a write and a read row each).
    EXPECT_EQ(phaseRows(text.substr(first, second - first)).size(), 2u);
    EXPECT_EQ(phaseRows(text.substr(second)).size(), 2u);
}

TEST_F(BMBaseTest, ReadsOwnPermutation) {
    // The reader's source is itself, so every iteration reads back the values its own permutation
    // wrote.
    gConfigBM.iterations = 3;
    MockBM bm;
    EXPECT_EQ(bm.benchSuite("MockOwn"), lsmio::BM_SUCCESS);
    EXPECT_EQ(bm.readFailureCount, 0);
    EXPECT_EQ(phaseRows(bm.getPhaseText()).size(), 6u);
    EXPECT_EQ(bm.getBenchResultsRead().find("read, FAILED"), std::string::npos);
}

TEST_F(BMBaseTest, NonPositiveIterationsBehaveAsMain) {
    for (int iterations : {0, -1}) {
        gConfigBM.iterations = iterations;
        MockBM bm;
        int status = lsmio::BM_ERR_WRITE;
        EXPECT_NO_THROW(status = bm.benchSuite("MockNone")) << iterations;
        EXPECT_EQ(status, lsmio::BM_SUCCESS) << iterations;
        EXPECT_NE(bm.getPhaseText().find("Phases: MockNone\n"), std::string::npos) << iterations;
        EXPECT_TRUE(phaseRows(bm.getPhaseText()).empty()) << iterations;
        const std::string &write = bm.getBenchResultsWrite();
        const std::string &read = bm.getBenchResultsRead();
        EXPECT_NE(write.find("Iteration-WRITE: MockNone\n"), std::string::npos) << iterations;
        EXPECT_NE(write.find("write, FAILED"), std::string::npos) << iterations;
        EXPECT_EQ(write.find("iwrite,"), std::string::npos) << iterations;
        EXPECT_NE(read.find("Iteration-READ: MockNone\n"), std::string::npos) << iterations;
        EXPECT_NE(read.find("read, FAILED"), std::string::npos) << iterations;
        EXPECT_EQ(read.find("iread,"), std::string::npos) << iterations;
        EXPECT_EQ(bm.writePrepareCalls, 0) << iterations;
        EXPECT_EQ(bm.readPrepareCalls, 0) << iterations;
    }
}

// The collectives of an iteration, in order, as logged by the MPI_Barrier and MPI_Allreduce above.
class BMBaseMpiCallTest : public BMBaseTest {
  protected:
    void SetUp() override {
        BMBaseTest::SetUp();
        MockBM::setUseMpi(true);
        MockBM::setMpiSizes(1, 1);
        gMpiEvents.clear();
        gMpiRecording = true;
    }

    void TearDown() override {
        gMpiRecording = false;
        gMpiEvents.clear();
        MockBM::setUseMpi(false);
        MockBM::setMpiSizes(0, 0);
        BMBaseTest::TearDown();
    }

    static constexpr MpiEvent kWP{MpiEventKind::WritePrepare};
    static constexpr MpiEvent kWC{MpiEventKind::WriteCleanup};
    static constexpr MpiEvent kRP{MpiEventKind::ReadPrepare};
    static constexpr MpiEvent kRC{MpiEventKind::ReadCleanup};
    static constexpr MpiEvent kB{MpiEventKind::Barrier};
    static constexpr MpiEvent kWriteFail{MpiEventKind::Allreduce, 1, MpiTypeKind::Int,
                                         MpiOpKind::Lor};
    static constexpr MpiEvent kReadFold{MpiEventKind::Allreduce, kPhaseFoldLength,
                                        MpiTypeKind::Int64, MpiOpKind::Max};

    // The events of `f_count` copies of f_iteration, then f_tail.
    static std::vector<MpiEvent> repeated(int f_count, const std::vector<MpiEvent> &f_iteration,
                                          const std::vector<MpiEvent> &f_tail) {
        std::vector<MpiEvent> events;
        for (int i = 0; i < f_count; i++) {
            events.insert(events.end(), f_iteration.begin(), f_iteration.end());
        }
        events.insert(events.end(), f_tail.begin(), f_tail.end());
        return events;
    }
};

TEST_F(BMBaseMpiCallTest, MpiBarrierSuiteHasMainCollectives) {
    gConfigBM.useMPIBarrier = true;
    gConfigBM.iterations = 3;
    MockBM bm;
    ASSERT_EQ(bm.benchSuite("MockMpi"), lsmio::BM_SUCCESS);
    EXPECT_EQ(gMpiEvents, repeated(3, {kWP, kB, kB, kWriteFail, kWC, kRP, kB, kB, kReadFold, kRC},
                                   {allreduceEvent(9, MpiTypeKind::Int64, MpiOpKind::Max)}));
    EXPECT_EQ(phaseRows(bm.getPhaseText()).size(), 6u);
}

TEST_F(BMBaseMpiCallTest, CollectiveIoWithoutBarrierHasOnlyReductions) {
    gConfigBM.useMPIBarrier = false;
    gConfigBM.iterations = 2;
    MockBM bm;
    ASSERT_EQ(bm.benchSuite("MockMpi"), lsmio::BM_SUCCESS);
    EXPECT_EQ(gMpiEvents, repeated(2, {kWP, kWriteFail, kWC, kRP, kReadFold, kRC},
                                   {allreduceEvent(6, MpiTypeKind::Int64, MpiOpKind::Max)}));
}

TEST_F(BMBaseMpiCallTest, WriteFailureReducesNothingExtra) {
    gConfigBM.useMPIBarrier = true;
    gConfigBM.iterations = 3;
    MockBM bm;
    bm.failWrite = true;
    EXPECT_EQ(bm.benchSuite("MockMpi"), lsmio::BM_ERR_WRITE);
    EXPECT_EQ(gMpiEvents, (std::vector<MpiEvent>{kWP, kB, kB, kWriteFail, kWC}));
    EXPECT_NE(bm.getPhaseText().find("Phases: MockMpi\n"), std::string::npos);
    EXPECT_TRUE(phaseRows(bm.getPhaseText()).empty());
}

TEST_F(BMBaseMpiCallTest, ReadFailureKeepsMainOrder) {
    gConfigBM.useMPIBarrier = true;
    gConfigBM.iterations = 3;
    MockBM bm;
    bm.failRead = true;
    EXPECT_EQ(bm.benchSuite("MockMpi"), lsmio::BM_ERR_READ);
    EXPECT_EQ(gMpiEvents,
              (std::vector<MpiEvent>{kWP, kB, kB, kWriteFail, kWC, kRP, kB, kB, kReadFold, kRC,
                                     allreduceEvent(3, MpiTypeKind::Int64, MpiOpKind::Max)}));
    std::vector<std::vector<std::string>> rows = phaseRows(bm.getPhaseText());
    ASSERT_EQ(rows.size(), 1u);
    EXPECT_EQ(rows[0][1], "write");
}

TEST_F(BMBaseMpiCallTest, NoMpiMakesNoMpiCall) {
    MockBM::setUseMpi(false);
    gConfigBM.useMPIBarrier = false;
    gConfigBM.iterations = 2;
    MockBM bm;
    ASSERT_EQ(bm.benchSuite("MockMpi"), lsmio::BM_SUCCESS);
    EXPECT_EQ(gMpiEvents, repeated(2, {kWP, kWC, kRP, kRC}, {}));
}

TEST_F(BMBaseMpiCallTest, NonPositiveIterationsMakeNoCall) {
    gConfigBM.useMPIBarrier = true;
    gConfigBM.iterations = -1;
    MockBM bm;
    EXPECT_NO_THROW(bm.benchSuite("MockMpi"));
    EXPECT_TRUE(gMpiEvents.empty());
    EXPECT_NE(bm.getPhaseText().find("Phases: MockMpi\n"), std::string::npos);
    EXPECT_TRUE(phaseRows(bm.getPhaseText()).empty());
}

TEST_F(BMBaseTest, ResultsPrintEngineHeaderLinesAndPhaseBlocks) {
    MockBM bm;
    bm.headerLines = " mockEngine: 7\n";
    ASSERT_EQ(bm.benchSuite("MockPrint"), lsmio::BM_SUCCESS);

    testing::internal::CaptureStdout();
    bm.writeBenchmarkResults();
    std::string out = testing::internal::GetCapturedStdout();

    size_t header = out.find(" mockEngine: 7\n");
    size_t results = out.find("BENCHMARK RESULTS: \n");
    size_t readBlock = out.find("Iteration-READ: MockPrint");
    size_t phases = out.find("Phases: MockPrint\n");
    ASSERT_NE(header, std::string::npos);
    ASSERT_NE(results, std::string::npos);
    ASSERT_NE(readBlock, std::string::npos);
    ASSERT_NE(phases, std::string::npos);
    EXPECT_LT(header, results);    // before the results
    EXPECT_LT(readBlock, phases);  // phases after every READ block
}

TEST(BMBaseVersionTest, CleanExitOnVersionFlag) {
    char *argv[] = {(char *)"test_bm_base", (char *)"--version", nullptr};
    int argc = 2;

    ASSERT_EXIT(
        {
            dup2(STDERR_FILENO, STDOUT_FILENO);
            BMBase::beginMain(argc, argv);
        },
        ::testing::ExitedWithCode(0), ".*version.*branch:.*commit:.*");
}

TEST(BMBaseVersionTest, CleanExitOnShortVersionFlag) {
    char *argv[] = {(char *)"test_bm_base", (char *)"-V", nullptr};
    int argc = 2;

    ASSERT_EXIT(
        {
            dup2(STDERR_FILENO, STDOUT_FILENO);
            BMBase::beginMain(argc, argv);
        },
        ::testing::ExitedWithCode(0), ".*version.*branch:.*commit:.*");
}

TEST(BMBaseVersionTest, ParameterHeaderContainsGitProvenance) {
    std::string optStr = genOptionsToString();
    EXPECT_NE(optStr.find("version: "), std::string::npos);
    EXPECT_NE(optStr.find("gitBranch: "), std::string::npos);
    EXPECT_NE(optStr.find("gitCommit: "), std::string::npos);
    EXPECT_NE(optStr.find("readOnly: true"), std::string::npos);
    EXPECT_NE(optStr.find(" perRankPath: 0"), std::string::npos);
}

namespace {

// Runs beginMain on the given arguments in a death-test child and returns only if it did
// not exit; the refusals and CLI11 errors exit the child.
void runBeginMain(std::vector<std::string> f_args) {
    std::vector<char *> argv;
    for (std::string &arg : f_args) {
        argv.push_back(arg.data());
    }
    argv.push_back(nullptr);
    dup2(STDERR_FILENO, STDOUT_FILENO);
    BMBase::beginMain(static_cast<int>(f_args.size()), argv.data());
}

}  // namespace

TEST(BMBaseCliTest, PerRankPathWithoutMpiBarrierIsRefused) {
    ASSERT_EXIT(runBeginMain({"test_bm_base", "-o", "x", "--per-rank-path"}),
                ::testing::ExitedWithCode(1), "--per-rank-path requires -m/--mpi-barrier");
}

TEST(BMBaseCliTest, PerRankPathWithCollectiveIoIsRefused) {
    ASSERT_EXIT(runBeginMain({"test_bm_base", "-o", "x", "-m", "-c", "--per-rank-path"}),
                ::testing::ExitedWithCode(1),
                "--per-rank-path cannot be combined with -c/--collective-io");
}

namespace {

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

TEST(BMBasePhaseTest, BothSidesRecordedGiveTwoExactLines) {
    IterationPhases phases{};
    phases.iteration = 3;
    phases.bytes = 1048576.0;
    phases.side_recorded[kW] = true;
    phases.side_recorded[kR] = true;
    fillSide(phases, kW, {10, 30, 50, 70, 90, 110, 130}, {-1, -2, -3, -4, -5, -6, -7},
             {201, 202, 203, 204});
    fillSide(phases, kR, {1000, 1100, 1200, 1300, 1400, 1500, 1600},
             {901, 902, 903, 904, 905, 906, 907}, {301, 302, 303, 304});
    EXPECT_EQ(formatPhaseRows(phases),
              "phase,write,3,1048576,10,-1,30,-2,50,-3,70,-4,90,-5,110,-6,130,-7,201,202,203,204\n"
              "phase,read,3,1048576,1000,901,1100,902,1200,903,1300,904,1400,905,1500,906,1600,907,"
              "301,302,303,304\n");
}

TEST(BMBasePhaseTest, OnlyWriteRecordedGivesOneWriteLine) {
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
    EXPECT_EQ(formatPhaseRows(phases), "phase,write,0,4096" + zeroFields(12) + ",7,3,0,0,0,9\n");
}

TEST(BMBasePhaseTest, OnlyReadRecordedGivesOneReadLine) {
    IterationPhases phases{};
    phases.iteration = 1;
    phases.bytes = 8.0;
    phases.side_recorded[kR] = true;
    phases.max_us[kR][static_cast<int>(PhaseBoundary::BeforeOpen)] = 5;
    phases.min_us[kR][static_cast<int>(PhaseBoundary::BeforeOpen)] = 4;
    phases.span_max_us[kR][static_cast<int>(PhaseSpan::Open)] = 6;
    EXPECT_EQ(formatPhaseRows(phases), "phase,read,1,8,5,4" + zeroFields(12) + ",6,0,0,0\n");
}

TEST(BMBasePhaseTest, NeitherSideRecordedGivesEmptyString) {
    IterationPhases phases{};
    phases.iteration = 2;
    phases.bytes = 100.0;
    phases.max_us[0][0] = 5;
    phases.span_max_us[1][3] = 6;
    EXPECT_EQ(formatPhaseRows(phases), "");
}

TEST(BMBasePhaseTest, BytesPrintAsIntegerWithoutDecimalPoint) {
    IterationPhases phases{};
    phases.bytes = 2147352576.0;
    phases.side_recorded[kW] = true;
    EXPECT_EQ(formatPhaseRows(phases), "phase,write,0,2147352576" + zeroFields(18) + "\n");
    // Above the 32-bit range the value still prints in full.
    phases.bytes = 4294967296.0 * 4.0;
    EXPECT_EQ(formatPhaseRows(phases), "phase,write,0,17179869184" + zeroFields(18) + "\n");
}

TEST(BMBasePhaseTest, LargeAndNegativeValuesPrintAsIntegers) {
    IterationPhases phases{};
    phases.iteration = 4;
    phases.bytes = 1.0;
    phases.side_recorded[kR] = true;
    fillSide(phases, kR, {0, 1, 3000000000LL, 9007199254740993LL, -1, -9007199254740993LL, 42},
             {-5, 0, 2999999999LL, -3000000000LL, -2, -9007199254740994LL, 40},
             {5, 9007199254740993LL, 0, 7});
    EXPECT_EQ(formatPhaseRows(phases),
              "phase,read,4,1,0,-5,1,0,3000000000,2999999999,9007199254740993,-3000000000,-1,-2,"
              "-9007199254740993,-9007199254740994,42,40,5,9007199254740993,0,7\n");
}

TEST(BMBasePhaseTest, PackPhaseFoldLayout) {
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
    int64_t fold[kPhaseFoldLength];
    packPhaseFold(phases, 1, fold);
    const std::vector<int64_t> expected = {
        1,   10,  11,  12,  13,  14,  15,  16,  20,  21,  22,  23,  24,  25,  -10, -11, -12,
        -13, -14, -15, -16, -20, -21, -22, -23, -24, -25, 101, 102, 103, 104, 201, 202, 203};
    ASSERT_EQ(expected.size(), static_cast<size_t>(kPhaseFoldLength));
    EXPECT_EQ(std::vector<int64_t>(fold, fold + kPhaseFoldLength), expected);
}

TEST(BMBasePhaseTest, UnpackOfLocalFoldIsIdentity) {
    IterationPhases local{};
    for (int b = 0; b < 7; b++) {
        local.max_us[kW][b] = 100 * (b + 1) - 300;
        local.max_us[kR][b] = 1000 + 7 * b;
    }
    fillSide(local, kW, {-200, -100, 0, 100, 200, 300, 400}, {0, 0, 0, 0, 0, 0, 0},
             {11, 12, 13, 14});
    fillSide(local, kR, {1000, 1007, 1014, 1021, 1028, 1035, 1042}, {0, 0, 0, 0, 0, 0, 0},
             {21, 22, 23, 24});
    int64_t fold[kPhaseFoldLength];
    packPhaseFold(local, 0, fold);

    IterationPhases out{};
    out.iteration = 8;
    out.bytes = 4096.0;
    out.side_recorded[kW] = true;
    out.max_us[kR][6] = 77;  // read afterDelete: not in the fold, so unchanged
    out.min_us[kR][6] = 66;
    out.span_max_us[kR][3] = 88;  // read full span: not in the fold, so unchanged
    EXPECT_EQ(unpackPhaseFold(fold, out), 0);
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

TEST(BMBasePhaseTest, FoldOverTwoRanksGivesMaxAndMin) {
    IterationPhases a{};
    IterationPhases b{};
    for (int i = 0; i < 7; i++) {
        // Alternate which rank is larger, with negative values among them.
        a.max_us[kW][i] = (i % 2 == 0) ? 50 + i : -50 - i;
        b.max_us[kW][i] = (i % 2 == 0) ? -20 - i : 70 + i;
        a.max_us[kR][i] = (i % 3 == 0) ? 500 + i : 100 + i;
        b.max_us[kR][i] = (i % 3 == 0) ? 400 + i : 300 + i;
    }
    fillSide(a, kW, {50, -51, 52, -53, 54, -55, 56}, {0, 0, 0, 0, 0, 0, 0}, {5, 40, 7, 30});
    fillSide(b, kW, {-20, 71, -22, 73, -24, 75, -26}, {0, 0, 0, 0, 0, 0, 0}, {9, 10, 11, 12});
    fillSide(a, kR, {500, 101, 102, 503, 104, 105, 506}, {0, 0, 0, 0, 0, 0, 0}, {1, 22, 3, 0});
    fillSide(b, kR, {400, 301, 302, 403, 304, 305, 406}, {0, 0, 0, 0, 0, 0, 0}, {8, 2, 9, 0});

    int64_t fa[kPhaseFoldLength];
    int64_t fb[kPhaseFoldLength];
    packPhaseFold(a, 0, fa);
    packPhaseFold(b, 1, fb);
    int64_t reduced[kPhaseFoldLength];
    for (int i = 0; i < kPhaseFoldLength; i++) reduced[i] = std::max(fa[i], fb[i]);

    IterationPhases out{};
    EXPECT_EQ(unpackPhaseFold(reduced, out), 1);  // 0 OR 1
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
    packPhaseFold(a, 0, fa);
    packPhaseFold(b, 0, fb);
    for (int i = 0; i < kPhaseFoldLength; i++) reduced[i] = std::max(fa[i], fb[i]);
    EXPECT_EQ(unpackPhaseFold(reduced, out), 0);
}

TEST(BMBasePhaseTest, ReadAfterDeleteFold) {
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
    const std::vector<int64_t> fa = packReadAfterDeleteFold(rankA);
    const std::vector<int64_t> fb = packReadAfterDeleteFold(rankB);
    ASSERT_EQ(fa.size(), 6u);
    EXPECT_EQ(fa, (std::vector<int64_t>{100, 200, -100, -200, 10, 20}));
    std::vector<int64_t> reduced(6);
    for (size_t i = 0; i < 6; i++) reduced[i] = std::max(fa[i], fb[i]);

    std::vector<IterationPhases> out(2);
    out[0].iteration = 0;
    out[1].iteration = 1;
    out[0].max_us[kW][2] = 7;  // untouched by the unpack
    out[1].max_us[kR][5] = 9;
    unpackReadAfterDeleteFold(reduced, out);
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

TEST(BMBasePhaseTest, ReadAfterDeleteFoldOfNoRecordsIsEmpty) {
    std::vector<IterationPhases> none;
    EXPECT_TRUE(packReadAfterDeleteFold(none).empty());
    unpackReadAfterDeleteFold({}, none);
    EXPECT_TRUE(none.empty());
}

TEST(BMBasePhaseTest, ReadAfterDeleteFoldOfWrongSizeThrows) {
    std::vector<IterationPhases> records(2);
    EXPECT_THROW(unpackReadAfterDeleteFold(std::vector<int64_t>(5), records),
                 std::invalid_argument);
}

TEST(BMBaseKeyPermutationTest, ResultIsAPermutationOfZeroToCountMinusOne) {
    const int ranks[] = {0, 1, 7, 63};
    const int iterations[] = {0, 1, 9};
    const int counts[] = {1, 2, 16, 1000};
    for (int rank : ranks) {
        for (int iteration : iterations) {
            for (int count : counts) {
                std::vector<int> keys = keyPermutation(rank, iteration, count);
                ASSERT_EQ(keys.size(), static_cast<size_t>(count));
                std::vector<int> sorted = keys;
                std::sort(sorted.begin(), sorted.end());
                for (int i = 0; i < count; i++) {
                    ASSERT_EQ(sorted[i], i)
                        << "rank " << rank << " iteration " << iteration << " count " << count;
                }
            }
        }
    }
}

TEST(BMBaseKeyPermutationTest, SameArgumentsGiveEqualResults) {
    EXPECT_EQ(keyPermutation(3, 2, 64), keyPermutation(3, 2, 64));
    EXPECT_EQ(keyPermutation(0, 0, 1000), keyPermutation(0, 0, 1000));
}

TEST(BMBaseKeyPermutationTest, DifferentRanksOrIterationsGiveDifferentResults) {
    EXPECT_NE(keyPermutation(0, 0, 16), keyPermutation(1, 0, 16));
    EXPECT_NE(keyPermutation(0, 0, 16), keyPermutation(0, 1, 16));
}

TEST(BMBaseKeyPermutationTest, ZeroCountGivesEmptyVector) {
    EXPECT_TRUE(keyPermutation(2, 5, 0).empty());
}

TEST(BMBaseKeyPermutationTest, NegativeCountThrowsInvalidArgument) {
    EXPECT_THROW(keyPermutation(0, 0, -1), std::invalid_argument);
}

int main(int argc, char **argv) {
    lsmio::initLSMIODebug(argv[0]);
    ::testing::InitGoogleTest(&argc, argv);
    return RUN_ALL_TESTS();
}
