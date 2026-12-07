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

#include <glog/logging.h>
#include <gtest/gtest.h>
#include <sys/wait.h>
#include <unistd.h>

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <lsmio/PhaseTimeline.hpp>
#include <lsmio/lsmio.hpp>
#include <map>
#include <ostream>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

#include "KeyPermutation.hpp"
#include "ReadShift.hpp"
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
    std::string readPath(bool f_opt1, bool f_opt2) {
        return readDBPath(f_opt1, f_opt2);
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
    const ReadSource &readSource() const {
        return m_read_source;
    }
    std::string shiftLines() const {
        return readShiftHeaderLines();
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
        EXPECT_EQ(bm.readPath(false, true), "mock_test_db.mpirank5:0:1");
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
        EXPECT_EQ(bm.readPath(true, true), "some_dir/mock_test_db:1:1");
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
    static constexpr MpiEvent kReadFold{MpiEventKind::Allreduce, lsmio::kPhaseFoldLength,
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
    EXPECT_LT(out.find(" rankShift: 0"), header);  // after the generated header
    EXPECT_LT(header, results);                    // before the results
    EXPECT_LT(readBlock, phases);                  // phases after every READ block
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
    EXPECT_NE(optStr.find(" durability: engine"), std::string::npos);
    EXPECT_NE(optStr.find(" rankShift: 0"), std::string::npos);
    EXPECT_NE(optStr.find(" globalFlush: 0\n"), std::string::npos);
    EXPECT_LT(optStr.find(" durability: engine"), optStr.find(" globalFlush: 0\n"));
    gConfigBM.globalFlush = true;
    EXPECT_NE(genOptionsToString().find(" globalFlush: 1\n"), std::string::npos);
}

TEST_F(BMBaseTest, GlobalFlushWithoutMpiSyncsInProcessAndRecordsTheFlag) {
    // Without MPI the process calls sync() itself (it leads its own node).
    gConfigBM.iterations = 2;
    gConfigBM.globalFlush = true;
    MockBM bm;
    ASSERT_EQ(bm.benchSuite("MockFlush"), lsmio::BM_SUCCESS);
    ASSERT_EQ(bm.benchSuite("MockFlushAgain"), lsmio::BM_SUCCESS);  // leader decided once
    EXPECT_EQ(bm.readFailureCount, 0);
    EXPECT_EQ(phaseRows(bm.getPhaseText()).size(), 8u);

    testing::internal::CaptureStdout();
    bm.writeBenchmarkResults();
    const std::string out = testing::internal::GetCapturedStdout();
    EXPECT_NE(out.find(" globalFlush: 1\n"), std::string::npos);
}

TEST_F(BMBaseTest, NoShiftSetupKeepsSelfSourceAndPrintsNoShiftLines) {
    gConfigBM.iterations = 2;
    MockBM bm;
    ASSERT_EQ(bm.benchSuite("MockNoShift"), lsmio::BM_SUCCESS);
    ASSERT_EQ(bm.benchSuite("MockNoShiftAgain"), lsmio::BM_SUCCESS);  // setup runs once per object

    EXPECT_EQ(bm.readSource().source_world_rank, 0);
    EXPECT_EQ(bm.readSource().source_base_path, "mock_test_db");
    EXPECT_TRUE(bm.readSource().is_self);
    EXPECT_EQ(bm.shiftLines(), "");

    testing::internal::CaptureStdout();
    bm.writeBenchmarkResults();
    std::string out = testing::internal::GetCapturedStdout();
    EXPECT_EQ(out.find("rankShiftNodes"), std::string::npos);
    EXPECT_EQ(out.find("rankShiftSource"), std::string::npos);
}

TEST_F(BMBaseTest, ShiftHeaderLinesSharedAndSimulated) {
    gConfigBM.readShift = true;
    {
        MockBM bm;  // the constructor's self source
        EXPECT_EQ(bm.shiftLines(),
                  " rankShiftNodes: shared\n rankShiftDelay: 0\n rankShiftSource: 0\n"
                  " rankShiftSelfRanks: 0\n rankShiftSameHostRanks: 0\n");
    }
    gConfigBM.readShiftDelay = 10.0;
    {
        MockBM bm;
        EXPECT_NE(bm.shiftLines().find("\n rankShiftDelay: 10\n"), std::string::npos);
    }
    gConfigBM.readShiftDelay = 0.2;
    {
        MockBM bm;
        EXPECT_NE(bm.shiftLines().find("\n rankShiftDelay: 0.2\n"), std::string::npos);
    }
    gConfigBM.readShiftDelay = 0.0;
    gConfigBM.readShiftNodes = 3;
    {
        MockBM bm;
        EXPECT_EQ(bm.shiftLines().rfind(" rankShiftNodes: simulated:3\n", 0), 0u);
    }
}

TEST(BMBaseReadSourceTest, RefusalNeedsSupportAndEnoughRanks) {
    EXPECT_EQ(readShiftRefusal(true, 0, 4), "");
    EXPECT_EQ(readShiftRefusal(true, 4, 4), "");
    EXPECT_EQ(readShiftRefusal(true, 1, 4), "");
    EXPECT_NE(readShiftRefusal(false, 0, 4).find("not supported"), std::string::npos);
    std::string too_many = readShiftRefusal(true, 5, 4);
    EXPECT_NE(too_many.find("--read-shift-nodes 5"), std::string::npos);
    EXPECT_NE(too_many.find("world size 4"), std::string::npos);
    // Support is checked before the node count.
    EXPECT_NE(readShiftRefusal(false, 9, 4).find("not supported"), std::string::npos);
}

TEST(BMBaseReadSourceTest, DuplicatePathsAreRefusedWithAdvice) {
    EXPECT_EQ(duplicateStorePathRefusal({}), "");
    EXPECT_EQ(duplicateStorePathRefusal({"a.mpirank0", "a.mpirank1", "a.mpirank2"}), "");
    std::string message = duplicateStorePathRefusal({"db", "other", "db"});
    EXPECT_NE(message.find("ranks 0 and 2"), std::string::npos);
    EXPECT_NE(message.find("'db'"), std::string::npos);
    EXPECT_NE(message.find("--per-rank-path"), std::string::npos);
}

TEST(BMBaseReadSourceTest, MakeReadSourceTwoNodesTwoRanksEach) {
    // Ranks 0,1 on node 0 and ranks 2,3 on node 1: every rank reads the same local index on the
    // other node.
    const std::vector<int> nodes = {0, 0, 2, 2};
    const std::vector<std::string> paths = {"p0", "p1", "p2", "p3"};
    const std::vector<std::string> names = {"hostA", "hostA", "hostB", "hostB"};
    ReadSource r0 = makeReadSource(0, nodes, paths, names);
    EXPECT_EQ(r0.source_world_rank, 2);
    EXPECT_EQ(r0.source_base_path, "p2");
    EXPECT_FALSE(r0.is_self);
    EXPECT_FALSE(r0.same_host);
    EXPECT_EQ(r0.self_ranks_world, 0);
    EXPECT_EQ(r0.same_host_ranks_world, 0);
    ReadSource r3 = makeReadSource(3, nodes, paths, names);
    EXPECT_EQ(r3.source_world_rank, 1);
    EXPECT_EQ(r3.source_base_path, "p1");
}

TEST(BMBaseReadSourceTest, MakeReadSourceCountsSelfAndSameHostRanks) {
    // One node only: every rank is its own source on the same host.
    ReadSource one = makeReadSource(1, {5, 5}, {"p0", "p1"}, {"h", "h"});
    EXPECT_EQ(one.source_world_rank, 1);
    EXPECT_EQ(one.source_base_path, "p1");
    EXPECT_TRUE(one.is_self);
    EXPECT_TRUE(one.same_host);
    EXPECT_EQ(one.self_ranks_world, 2);
    EXPECT_EQ(one.same_host_ranks_world, 2);

    // Two nodes that share one processor name (simulated nodes on one host): not self, same host.
    ReadSource sim = makeReadSource(0, {0, 1}, {"p0", "p1"}, {"h", "h"});
    EXPECT_EQ(sim.source_world_rank, 1);
    EXPECT_FALSE(sim.is_self);
    EXPECT_TRUE(sim.same_host);
    EXPECT_EQ(sim.self_ranks_world, 0);
    EXPECT_EQ(sim.same_host_ranks_world, 2);

    // Three ranks, node 0 holds two and node 1 one: local index 1 has one node, so rank 1 reads
    // itself while ranks 0 and 2 swap.
    ReadSource mixed = makeReadSource(1, {0, 0, 1}, {"p0", "p1", "p2"}, {"a", "a", "b"});
    EXPECT_TRUE(mixed.is_self);
    EXPECT_EQ(mixed.self_ranks_world, 1);
    EXPECT_EQ(mixed.same_host_ranks_world, 1);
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

bool exitedNonZero(int f_status) {
    return WIFEXITED(f_status) && WEXITSTATUS(f_status) != 0;
}

}  // namespace

TEST(BMBaseCliTest, DurabilityPageCacheWithSyncIsRefused) {
    ASSERT_EXIT(runBeginMain({"test_bm_base", "-o", "x", "--lsmio-durability", "page-cache", "-e"}),
                ::testing::ExitedWithCode(1),
                "--lsmio-durability page-cache cannot be combined with -e/--sync");
}

TEST(BMBaseCliTest, PerRankPathWithoutMpiBarrierIsRefused) {
    ASSERT_EXIT(runBeginMain({"test_bm_base", "-o", "x", "--per-rank-path"}),
                ::testing::ExitedWithCode(1), "--per-rank-path requires -m/--mpi-barrier");
}

TEST(BMBaseCliTest, PerRankPathWithCollectiveIoIsRefused) {
    ASSERT_EXIT(runBeginMain({"test_bm_base", "-o", "x", "-m", "-c", "--per-rank-path"}),
                ::testing::ExitedWithCode(1),
                "--per-rank-path cannot be combined with -c/--collective-io");
}

TEST(BMBaseCliTest, ReadShiftWithoutMpiBarrierIsRefused) {
    ASSERT_EXIT(runBeginMain({"test_bm_base", "-o", "x", "--read-shift"}),
                ::testing::ExitedWithCode(1), "--read-shift requires -m/--mpi-barrier");
}

TEST(BMBaseCliTest, ReadShiftWithCollectiveIoIsRefused) {
    ASSERT_EXIT(runBeginMain({"test_bm_base", "-o", "x", "-m", "-c", "--read-shift"}),
                ::testing::ExitedWithCode(1),
                "--read-shift cannot be combined with -c/--collective-io");
}

TEST(BMBaseCliTest, ReadShiftNodesWithoutReadShiftIsRefused) {
    ASSERT_EXIT(runBeginMain({"test_bm_base", "-o", "x", "--read-shift-nodes", "2"}),
                ::testing::ExitedWithCode(1), "--read-shift-nodes requires --read-shift");
}

TEST(BMBaseCliTest, ReadShiftNodesBelowOneIsRefused) {
    ASSERT_EXIT(
        runBeginMain({"test_bm_base", "-o", "x", "-m", "--read-shift", "--read-shift-nodes", "0"}),
        ::testing::ExitedWithCode(1), "--read-shift-nodes must be >= 1");
}

TEST(BMBaseCliTest, ReadShiftDelayWithoutReadShiftIsRefused) {
    ASSERT_EXIT(runBeginMain({"test_bm_base", "-o", "x", "--read-shift-delay", "1"}),
                ::testing::ExitedWithCode(1), "--read-shift-delay requires --read-shift");
}

TEST(BMBaseCliTest, ReadShiftDelayZeroWithoutReadShiftIsRefused) {
    ASSERT_EXIT(runBeginMain({"test_bm_base", "-o", "x", "--read-shift-delay", "0"}),
                ::testing::ExitedWithCode(1), "--read-shift-delay requires --read-shift");
}

TEST(BMBaseCliTest, NegativeReadShiftDelayIsRefused) {
    ASSERT_EXIT(
        runBeginMain({"test_bm_base", "-o", "x", "-m", "--read-shift", "--read-shift-delay", "-1"}),
        ::testing::ExitedWithCode(1), "--read-shift-delay must be >= 0");
}

TEST(BMBaseCliTest, NonFiniteReadShiftDelayIsRefused) {
    for (const char *bad : {"nan", "inf", "-inf"}) {
        ASSERT_EXIT(runBeginMain({"test_bm_base", "-o", "x", "-m", "--read-shift",
                                  "--read-shift-delay", bad}),
                    ::testing::ExitedWithCode(1), "--read-shift-delay must be finite");
    }
}

TEST(BMBaseCliTest, UnknownDurabilityModeExitsNonZero) {
    ASSERT_EXIT(runBeginMain({"test_bm_base", "-o", "x", "--lsmio-durability", "fsync"}),
                exitedNonZero, "fsync");
}

namespace {

// The child ran the whole beginMain, which calls InitGoogleLogging a second time (the test
// main already ran initLSMIODebug), so it shuts glog down first.
void runAcceptedDurability(const std::string &f_value, lsmio::Durability f_expected) {
    google::ShutdownGoogleLogging();
    runBeginMain({"test_bm_base", "-o", "x", "--lsmio-durability", f_value});
    exit(lsmio::gConfigLSMIO.durability == f_expected ? 0 : 3);
}

}  // namespace

namespace {

// Exits 0 when beginMain accepted --global-flush without --read-shift and left the delay at 0.
// (An accepted --read-shift run needs -m and so MPI_Init, which a death-test child cannot do
// outside mpirun; the delay default is tested through effectiveReadShiftDelay.)
void runAcceptedGlobalFlush() {
    google::ShutdownGoogleLogging();
    runBeginMain({"test_bm_base", "-o", "x", "--global-flush"});
    exit(gConfigBM.readShiftDelay == 0.0 && gConfigBM.globalFlush ? 0 : 3);
}

}  // namespace

TEST(BMBaseCliTest, GlobalFlushIsIndependentOfReadShift) {
    ASSERT_EXIT(runAcceptedGlobalFlush(), ::testing::ExitedWithCode(0), "");
}

TEST(BMBaseCliTest, ReadShiftDelayDefaultsToSixtySecondsOnlyWithReadShiftAndNoOption) {
    EXPECT_EQ(kDefaultReadShiftDelay, 60.0);
    EXPECT_EQ(effectiveReadShiftDelay(true, false, 0.0), 60.0);  // --read-shift alone
    EXPECT_EQ(effectiveReadShiftDelay(true, true, 0.2), 0.2);    // a fraction
    EXPECT_EQ(effectiveReadShiftDelay(true, true, 0.0), 0.0);    // 0 disables it
    EXPECT_EQ(effectiveReadShiftDelay(false, false, 0.0), 0.0);  // no read shift: no delay
}

TEST(BMBaseCliTest, DurabilityPageCacheIsAccepted) {
    ASSERT_EXIT(runAcceptedDurability("page-cache", lsmio::Durability::PageCache),
                ::testing::ExitedWithCode(0), "");
}

TEST(BMBaseCliTest, DurabilityValueIsCaseInsensitive) {
    ASSERT_EXIT(runAcceptedDurability("PAGE-CACHE", lsmio::Durability::PageCache),
                ::testing::ExitedWithCode(0), "");
}

TEST(BMBaseCliTest, DurabilityEngineIsAccepted) {
    ASSERT_EXIT(runAcceptedDurability("engine", lsmio::Durability::Engine),
                ::testing::ExitedWithCode(0), "");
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

namespace {

// The T2 properties that hold for every placement: the sources are a bijection on the world ranks,
// the sink is the inverse of the source, and the source is on another node exactly when the
// reader's local index exists on two or more nodes (self otherwise). With f_equal_nodes (every node
// holds the same ranks per node, as under cyclic and block placement) the source's node is also the
// next node id, wrapping.
void expectReadShiftProperties(const std::vector<int> &f_node_ids, bool f_equal_nodes) {
    const std::vector<ReadShiftPeers> peers = mapReadShift(f_node_ids);
    const size_t size = f_node_ids.size();
    ASSERT_EQ(peers.size(), size);

    std::vector<int> local_index(size);
    std::map<int, int> seen_on_node;
    std::map<int, std::set<int>> nodes_of_local_index;
    for (size_t r = 0; r < size; r++) {
        local_index[r] = seen_on_node[f_node_ids[r]]++;
        nodes_of_local_index[local_index[r]].insert(f_node_ids[r]);
    }
    std::set<int> distinct_nodes(f_node_ids.begin(), f_node_ids.end());
    std::vector<int> node_order(distinct_nodes.begin(), distinct_nodes.end());

    std::set<int> sources;
    for (size_t r = 0; r < size; r++) {
        const int source = peers[r].source_world_rank;
        ASSERT_GE(source, 0);
        ASSERT_LT(source, static_cast<int>(size));
        sources.insert(source);
        EXPECT_EQ(peers[static_cast<size_t>(source)].sink_world_rank, static_cast<int>(r))
            << "rank " << r;
        EXPECT_EQ(peers[static_cast<size_t>(peers[r].sink_world_rank)].source_world_rank,
                  static_cast<int>(r))
            << "rank " << r;
        EXPECT_EQ(local_index[static_cast<size_t>(source)], local_index[r]) << "rank " << r;
        if (nodes_of_local_index[local_index[r]].size() >= 2) {
            EXPECT_NE(f_node_ids[static_cast<size_t>(source)], f_node_ids[r]) << "rank " << r;
        } else {
            EXPECT_EQ(source, static_cast<int>(r));
            EXPECT_EQ(peers[r].sink_world_rank, static_cast<int>(r));
        }
        if (f_equal_nodes) {
            const size_t at =
                static_cast<size_t>(std::find(node_order.begin(), node_order.end(), f_node_ids[r]) -
                                    node_order.begin());
            EXPECT_EQ(f_node_ids[static_cast<size_t>(source)],
                      node_order[(at + 1) % node_order.size()])
                << "rank " << r;
        }
    }
    EXPECT_EQ(sources.size(), size);
}

std::vector<int> sourcesOf(const std::vector<int> &f_node_ids) {
    std::vector<int> sources;
    for (const ReadShiftPeers &peer : mapReadShift(f_node_ids)) {
        sources.push_back(peer.source_world_rank);
    }
    return sources;
}

}  // namespace

TEST(BMBaseReadShiftMapTest, CyclicPlacementThreeNodesTwoRanks) {
    const std::vector<int> nodes = {0, 1, 2, 0, 1, 2};
    EXPECT_EQ(sourcesOf(nodes), (std::vector<int>{1, 2, 0, 4, 5, 3}));
    expectReadShiftProperties(nodes, true);
}

TEST(BMBaseReadShiftMapTest, BlockPlacementThreeNodesTwoRanksWithLeaderNodeIds) {
    const std::vector<int> nodes = {0, 0, 2, 2, 4, 4};
    EXPECT_EQ(sourcesOf(nodes), (std::vector<int>{2, 3, 4, 5, 0, 1}));
    expectReadShiftProperties(nodes, true);
}

TEST(BMBaseReadShiftMapTest, OneNodeEveryRankReadsItself) {
    const std::vector<int> nodes = {0, 0, 0};
    EXPECT_EQ(sourcesOf(nodes), (std::vector<int>{0, 1, 2}));
    expectReadShiftProperties(nodes, true);
}

TEST(BMBaseReadShiftMapTest, OneRankPerNodeFourNodes) {
    const std::vector<int> nodes = {0, 1, 2, 3};
    EXPECT_EQ(sourcesOf(nodes), (std::vector<int>{1, 2, 3, 0}));
    expectReadShiftProperties(nodes, true);
}

TEST(BMBaseReadShiftMapTest, UnequalRanksPerNode) {
    const std::vector<int> nodes = {0, 0, 0, 3, 3, 5};
    // local index 0 cycles over nodes 0, 3, 5; index 1 over nodes 0, 3; index 2 is on node 0 only
    EXPECT_EQ(sourcesOf(nodes), (std::vector<int>{3, 4, 2, 5, 1, 0}));
    expectReadShiftProperties(nodes, false);
}

TEST(BMBaseReadShiftMapTest, SimulatedNodesRankModThree) {
    const std::vector<int> nodes = {0, 1, 2};
    EXPECT_EQ(sourcesOf(nodes), (std::vector<int>{1, 2, 0}));
    expectReadShiftProperties(nodes, true);
}

TEST(BMBaseReadShiftMapTest, NodeIdsAreNotWorldRanksAndNeedNotBeSorted) {
    // node ids 7 and -2: ordered by node id, -2 comes first, so 7 wraps to -2
    const std::vector<int> nodes = {7, -2, 7, -2};
    EXPECT_EQ(sourcesOf(nodes), (std::vector<int>{1, 0, 3, 2}));
    expectReadShiftProperties(nodes, true);
}

TEST(BMBaseReadShiftMapTest, EmptyInputGivesEmptyResult) {
    EXPECT_TRUE(mapReadShift({}).empty());
}

int main(int argc, char **argv) {
    lsmio::initLSMIODebug(argv[0]);
    ::testing::InitGoogleTest(&argc, argv);
    return RUN_ALL_TESTS();
}
