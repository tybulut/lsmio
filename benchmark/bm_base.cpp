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

#include "bm_base.hpp"

#include <fmt/format.h>
#include <signal.h>

#include <CLI/CLI.hpp>
#include <algorithm>
#include <array>
#include <filesystem>
#include <iostream>
#include <lsmio/Version.hpp>
#include <lsmio/lsmio.hpp>
#include <stdexcept>
#include <vector>

#include "KeyPermutation.hpp"
#include "PhaseTimeline.hpp"

BMConfig gConfigBM;

bool BMBase::useMPI = false;
int BMBase::mpiWorldSize = 0;
int BMBase::mpiWorldRank = 0;
int BMBase::mpiSize = 0;
int BMBase::mpiRank = 0;

BMBase::BMBase() {
    if (gConfigBM.dirName.empty()) {
        _lsmioBMPath = gConfigBM.fileName;
    } else {
        _lsmioBMPath = gConfigBM.dirName + "/" + gConfigBM.fileName;
    }
    if (gConfigBM.perRankPath) {
        _lsmioBMPath += ".mpirank" + std::to_string(mpiWorldRank);
    }

    LOG(WARNING) << "BMBase _lsmioBMPath: " << _lsmioBMPath
                 << " gConfigBM.recordSize: " << gConfigBM.recordSize << std::endl;
}

std::string BMBase::makeFiller() {
    return std::string(gConfigBM.recordSize > 0 ? gConfigBM.recordSize : 0, 'a');
}

int BMBase::minRecordSize(int keyCount) {
    const int indexDigits = static_cast<int>(std::to_string(std::max(keyCount - 1, 0)).size());
    const int keyLen =
        static_cast<int>(_keyPrefix.size()) + std::max(KEY_INDEX_MIN_DIGITS, indexDigits);
    const int headerLen = indexDigits + 2;
    return keyLen + headerLen;
}

std::string BMBase::genDBPath(bool opt1, bool opt2) {
    return _lsmioBMPath + ":" + std::to_string(opt1) + ":" + std::to_string(opt2);
}

std::string BMBase::engineHeaderLines() const {
    return "";
}

void BMBase::capturePhase(PhaseSide f_side, PhaseBoundary f_boundary) {
    m_phase_raw[static_cast<int>(f_side)][static_cast<int>(f_boundary)] =
        std::chrono::steady_clock::now();
}

int64_t BMBase::phaseOffsetUs(PhaseSide f_side, PhaseBoundary f_boundary) const {
    const auto &origin =
        m_phase_raw[static_cast<int>(PhaseSide::Write)][static_cast<int>(PhaseBoundary::AfterOpen)];
    return std::chrono::duration_cast<std::chrono::microseconds>(
               m_phase_raw[static_cast<int>(f_side)][static_cast<int>(f_boundary)] - origin)
        .count();
}

int64_t BMBase::phaseSpanUs(PhaseSide f_side, PhaseBoundary f_from, PhaseBoundary f_to) const {
    return std::chrono::duration_cast<std::chrono::microseconds>(
               m_phase_raw[static_cast<int>(f_side)][static_cast<int>(f_to)] -
               m_phase_raw[static_cast<int>(f_side)][static_cast<int>(f_from)])
        .count();
}

bool BMBase::doReadFinalize() {
    return true;
}

bool BMBase::doWriteFinalize() {
    return true;
}

int BMBase::readCleanup() {
    return 0;
}

int BMBase::writeCleanup() {
    return 0;
}

int BMBase::benchWrite(long long *duration) {
    int count;

    capturePhase(PhaseSide::Write, PhaseBoundary::OpenDone);
    if (gConfigBM.useMPIBarrier) {
        MPI_Barrier(MPI_COMM_WORLD);
    }
    _bm.start();
    capturePhase(PhaseSide::Write, PhaseBoundary::AfterOpen);
    pRandomKeyIndex = m_put_keys.data();

    for (count = 0; count < gConfigBM.keyCount; count++) {
        bool success = true;
        std::string key(makeKey(pRandomKeyIndex[count]));
        std::string value(makeValue(count, key.size(), _filler));

        success &= doWrite(key, std::move(value));
        if (success == false) {
            break;
        }
    }
    capturePhase(PhaseSide::Write, PhaseBoundary::BeforeClose);
    doWriteFinalize();
    capturePhase(PhaseSide::Write, PhaseBoundary::CloseDone);

    if (gConfigBM.useMPIBarrier) {
        MPI_Barrier(MPI_COMM_WORLD);
    }
    capturePhase(PhaseSide::Write, PhaseBoundary::AfterClose);
    _bm.stop();

    *duration = _bm.duration();
    return (gConfigBM.keyCount - count);
}

int BMBase::benchRead(long long *duration) {
    int count;
    int exitCode = 0;

    capturePhase(PhaseSide::Read, PhaseBoundary::OpenDone);
    if (gConfigBM.useMPIBarrier) {
        MPI_Barrier(MPI_COMM_WORLD);
    }
    _bm.start();
    capturePhase(PhaseSide::Read, PhaseBoundary::AfterOpen);
    pRandomKeyIndex = m_get_keys.data();

    for (count = 0; count < gConfigBM.keyCount; count++) {
        bool success = true;
        std::string key(makeKey(pRandomKeyIndex[count]));
        std::string pValue(makeValue(count, key.size(), _filler));
        std::string value;

        success &= doRead(key, &value);
        if (success == false || pValue != value) {
            break;
        }
    }
    capturePhase(PhaseSide::Read, PhaseBoundary::BeforeClose);
    doReadFinalize();
    capturePhase(PhaseSide::Read, PhaseBoundary::CloseDone);

    if (gConfigBM.useMPIBarrier) {
        MPI_Barrier(MPI_COMM_WORLD);
    }
    capturePhase(PhaseSide::Read, PhaseBoundary::AfterClose);
    _bm.stop();

    *duration = _bm.duration();
    return (gConfigBM.keyCount - count);
}

int BMBase::benchIteration(int iteration, bool opt) {
    int exitCode = lsmio::BM_SUCCESS;
    long long duration = 0;

    constexpr int kWrite = static_cast<int>(PhaseSide::Write);
    constexpr int kRead = static_cast<int>(PhaseSide::Read);

    // Untimed setup before any window: the timeline record and both key orders, both the rank's
    // own.
    m_phases = IterationPhases();
    m_phases.iteration = iteration;
    // Promote to double before the product: keyCount * recordSize * ranks overflows int (NB-R-P3).
    m_phases.bytes = static_cast<double>(gConfigBM.keyCount) * gConfigBM.recordSize *
                     (useMPI ? static_cast<double>(mpiWorldSize) : 1.0);
    m_put_keys = keyPermutation(useMPI ? mpiWorldRank : 0, iteration, gConfigBM.keyCount);
    m_get_keys = keyPermutation(useMPI ? mpiWorldRank : 0, iteration, gConfigBM.keyCount);

    // The filler is built before the write phase.
    _filler = makeFiller();

    // The legacy rows keep their bytes (times mpiSize); a record is exactly recordSize bytes of
    // key and value.
    double bytes = (double)gConfigBM.keyCount * gConfigBM.recordSize;
    if (useMPI) bytes *= mpiSize;

    // --- WRITE PHASE ---
    capturePhase(PhaseSide::Write, PhaseBoundary::BeforeOpen);
    writePrepare(opt);
    int writeStatus = benchWrite(&duration);

    int localWriteFail = (writeStatus != 0) ? 1 : 0;
    int globalWriteFail = 0;

    if (useMPI) {
        MPI_Allreduce(&localWriteFail, &globalWriteFail, 1, MPI_INT, MPI_LOR, MPI_COMM_WORLD);
    } else {
        globalWriteFail = localWriteFail;
    }

    if (globalWriteFail != 0) {
        LOG(ERROR)
            << "BMBase::benchIteration: benchWrite failed on one or more ranks (localStatus: "
            << writeStatus << ")." << std::endl;
        exitCode |= lsmio::BM_ERR_WRITE;
        // Tier 1 suppression: DO NOT call _bm.addIteration("iwrite")!
    } else {
        _bm.addIteration("iwrite", duration, bytes, gConfigBM.keyCount);
        m_phases.side_recorded[kWrite] = true;
    }
    writeCleanup();
    capturePhase(PhaseSide::Write, PhaseBoundary::AfterDelete);

    // Fail-Fast Check: If write phase failed, skip read phase entirely and keep no record
    if (globalWriteFail != 0) {
        pRandomKeyIndex = nullptr;
        return exitCode;
    }

    // --- READ PHASE ---
    capturePhase(PhaseSide::Read, PhaseBoundary::BeforeOpen);
    readPrepare(opt);
    int readStatus = benchRead(&duration);

    // Offsets and spans of every point known before the read failure reduction; they ride in it.
    for (int side = kWrite; side <= kRead; side++) {
        const PhaseSide phaseSide = static_cast<PhaseSide>(side);
        const int points = (side == kWrite) ? kPhaseBoundaryCount : kPhaseBoundaryCount - 1;
        for (int boundary = 0; boundary < points; boundary++) {
            const int64_t offset = phaseOffsetUs(phaseSide, static_cast<PhaseBoundary>(boundary));
            m_phases.max_us[side][boundary] = offset;
            m_phases.min_us[side][boundary] = offset;
        }
        m_phases.span_max_us[side][static_cast<int>(PhaseSpan::Open)] =
            phaseSpanUs(phaseSide, PhaseBoundary::BeforeOpen, PhaseBoundary::OpenDone);
        m_phases.span_max_us[side][static_cast<int>(PhaseSpan::Close)] =
            phaseSpanUs(phaseSide, PhaseBoundary::BeforeClose, PhaseBoundary::CloseDone);
        m_phases.span_max_us[side][static_cast<int>(PhaseSpan::Run)] =
            phaseSpanUs(phaseSide, PhaseBoundary::BeforeOpen, PhaseBoundary::CloseDone);
    }
    m_phases.span_max_us[kWrite][static_cast<int>(PhaseSpan::Full)] =
        phaseSpanUs(PhaseSide::Write, PhaseBoundary::BeforeOpen, PhaseBoundary::AfterDelete);

    int localReadFail = (readStatus != 0) ? 1 : 0;
    int64_t fold[kPhaseFoldLength];
    packPhaseFold(m_phases, localReadFail, fold);
    if (useMPI) {
        MPI_Allreduce(MPI_IN_PLACE, fold, kPhaseFoldLength, MPI_INT64_T, MPI_MAX, MPI_COMM_WORLD);
    }
    const int globalReadFail = (unpackPhaseFold(fold, m_phases) != 0) ? 1 : 0;

    if (globalReadFail != 0) {
        LOG(ERROR) << "BMBase::benchIteration: benchRead failed on one or more ranks (localStatus: "
                   << readStatus << ")." << std::endl;
        exitCode |= lsmio::BM_ERR_READ;
        // Tier 1 suppression: DO NOT call _bm.addIteration("iread")!
    } else {
        _bm.addIteration("iread", duration, bytes, gConfigBM.keyCount);
        m_phases.side_recorded[kRead] = true;
    }
    readCleanup();
    capturePhase(PhaseSide::Read, PhaseBoundary::AfterDelete);

    // The read afterDelete and full span are local here; benchSuite reduces them once per suite.
    const int64_t readDelete = phaseOffsetUs(PhaseSide::Read, PhaseBoundary::AfterDelete);
    constexpr int kAfterDelete = static_cast<int>(PhaseBoundary::AfterDelete);
    m_phases.max_us[kRead][kAfterDelete] = readDelete;
    m_phases.min_us[kRead][kAfterDelete] = readDelete;
    m_phases.span_max_us[kRead][static_cast<int>(PhaseSpan::Full)] =
        phaseSpanUs(PhaseSide::Read, PhaseBoundary::BeforeOpen, PhaseBoundary::AfterDelete);
    m_suite_phases.push_back(m_phases);

    pRandomKeyIndex = nullptr;
    return exitCode;
}

int BMBase::benchSuite(std::string bmPrefix, bool opt) {
    int exitCode = lsmio::BM_SUCCESS;
    long long readTotal = 0, writeTotal = 0;

    // The clamp keeps a negative -i from reaching reserve; such a suite behaves as on main.
    m_suite_phases.reserve(static_cast<size_t>(std::max(gConfigBM.iterations, 0)));
    for (int iter = 0; iter < gConfigBM.iterations; iter++) {
        int iterStatus = benchIteration(iter, opt);
        if (iterStatus != lsmio::BM_SUCCESS) {
            exitCode |= iterStatus;
            LOG(ERROR) << "BMBase::benchSuite: Iteration " << iter << " failed with status "
                       << iterStatus << ". Halting suite execution immediately without retry."
                       << std::endl;
            break;  // Zero Retries / Fail-Fast
        }
    }

    // One reduction per suite, after its last iteration: n follows the reduced failure flags, so
    // every rank agrees on it and on skipping the call.
    if (useMPI && !m_suite_phases.empty()) {
        std::vector<int64_t> fold = packReadAfterDeleteFold(m_suite_phases);
        MPI_Allreduce(MPI_IN_PLACE, fold.data(), static_cast<int>(fold.size()), MPI_INT64_T,
                      MPI_MAX, MPI_COMM_WORLD);
        unpackReadAfterDeleteFold(fold, m_suite_phases);
    }

    _benchResultsWrite += "\nIteration-WRITE: " + bmPrefix + "\n";
    _benchResultsWrite += _bm.formatIterations("iwrite");
    _benchResultsWrite += "\nBench-WRITE: " + bmPrefix + "\n" + _bm.formatSummary("");
    _benchResultsWrite += _bm.formatSummary("iwrite", "write");

    _benchResultsRead += "\nIteration-READ: " + bmPrefix + "\n";
    _benchResultsRead += _bm.formatIterations("iread");
    _benchResultsRead += "\nBench-READ: " + bmPrefix + "\n" + _bm.formatSummary("");
    _benchResultsRead += _bm.formatSummary("iread", "read");

    // One phase block per suite, even without rows; it is printed after all READ blocks.
    m_bench_results_phases += "\nPhases: " + bmPrefix + "\n";
    for (const IterationPhases &record : m_suite_phases) {
        m_bench_results_phases += formatPhaseRows(record);
    }
    m_suite_phases.clear();

    _bm.clearIterations();

    return exitCode;
}

void BMBase::writeBenchmarkResults() {
    if (mpiRank != 0) {
        LOG(INFO) << "BMBase::writeBenchmarkResults: MPI is rank: " << mpiRank
                  << ". Skipping results." << std::endl;
        return;
    }

    std::cout << "BENCHMARK PARAMETERS: \n\n"
              << (useMPI ? " MPI: Enabled\n" : "MPI: Disabled\n") << (useMPI ? " MPI Rank: " : "")
              << (useMPI ? std::to_string(mpiRank) : "") << (useMPI ? "\n" : "")
              << genOptionsToString() << engineHeaderLines() << "\n"
              << "BENCHMARK RESULTS: \n"
              << _benchResultsWrite << "\n"
              << _benchResultsRead << "\n"
              << m_bench_results_phases << std::endl;
}

std::string genOptionsToString() {
    std::stringstream optStream;

    optStream << " version: " << lsmio::getVersion() << "\n"
              << " gitBranch: " << lsmio::getGitBranch() << "\n"
              << " gitCommit: " << lsmio::getGitCommitHash() << "\n"
              << " fileName: " << gConfigBM.fileName << "\n dirName: " << gConfigBM.dirName
              << "\n useLSMIOPlugin: " << gConfigBM.useLSMIOPlugin
              << "\n loopAll: " << gConfigBM.loopAll << "\n verbose: " << gConfigBM.verbose
              << "\n debug: " << gConfigBM.debug << "\n mpi-barrier: " << gConfigBM.useMPIBarrier
              << "\n collective-IO: " << gConfigBM.enableCollectiveIO << "\n mpi-io-world: "
              << (lsmio::gConfigLSMIO.mpiAggType != lsmio::MPIAggType::Shared ? "world"
                                                                              : "host-group")
              << "\n mpiAggType: " << lsmio::to_string(lsmio::gConfigLSMIO.mpiAggType)
              << "\n iterations: " << gConfigBM.iterations
              << "\n segmentCount: " << gConfigBM.segmentCount
              << "\n keyCount: " << gConfigBM.keyCount << "\n recordSize: " << gConfigBM.recordSize
              << "\n\n useBloomFilter: " << lsmio::gConfigLSMIO.useBloomFilter
              << "\n useSync: " << lsmio::gConfigLSMIO.useSync
              << "\n enableWAL: " << lsmio::gConfigLSMIO.enableWAL
              << "\n enableMMAP: " << lsmio::gConfigLSMIO.enableMMAP
              << "\n enablePread: " << lsmio::gConfigLSMIO.enablePread << "\n useLevelDB: "
              << (lsmio::gConfigLSMIO.storageType == lsmio::StorageType::LevelDB ? "yes" : "no")
              << "\n useRocksDB: "
              << (lsmio::gConfigLSMIO.storageType == lsmio::StorageType::RocksDB ? "yes" : "no")
              << "\n useNativeDB: "
              << (lsmio::gConfigLSMIO.storageType == lsmio::StorageType::NativeDB ? "yes" : "no")
              << "\n compression: " << lsmio::gConfigLSMIO.compression
              << "\n blockSize: " << lsmio::gConfigLSMIO.blockSize
              << "\n transferSize: " << lsmio::gConfigLSMIO.transferSize
              << "\n\n alwaysFlush: " << lsmio::gConfigLSMIO.alwaysFlush
              << "\n asyncBatchSize: " << lsmio::gConfigLSMIO.asyncBatchSize
              << "\n asyncBatchBytes: " << lsmio::gConfigLSMIO.asyncBatchBytes
              << "\n\n cacheSize: " << lsmio::gConfigLSMIO.cacheSize
              << "\n writeBufferSize: " << lsmio::gConfigLSMIO.writeBufferSize
              << "\n writeFileSize: " << lsmio::gConfigLSMIO.writeFileSize
              << "\n preAllocate: " << lsmio::gConfigLSMIO.preAllocate
              << "\n disableAggDirStructure: " << lsmio::gConfigLSMIO.disableAggDirStructure
              << "\n filePoolSize: " << lsmio::gConfigLSMIO.filePoolSize
              << "\n storageType: " << lsmio::to_string(lsmio::gConfigLSMIO.storageType)
              << "\n memtable: " << lsmio::to_string(lsmio::gConfigLSMIO.memtable)
              << "\n maxKeyLen: " << lsmio::gConfigLSMIO.maxKeyLen
              << "\n maxValueLen: " << lsmio::gConfigLSMIO.getMaxValueLen()
              << "\n manualOffset: " << (lsmio::gConfigLSMIO.manualOffset ? "true" : "false")
              << "\n footerIndex: " << (lsmio::gConfigLSMIO.footerIndex ? "true" : "false")
              << "\n writeBufferNumber: " << lsmio::gConfigLSMIO.writeBufferNumber
              << "\n autoTuneParameters: "
              << (lsmio::gConfigLSMIO.autoTuneParameters ? "true" : "false")
              << "\n readOnly: " << (lsmio::gConfigLSMIO.readOnly ? "true" : "false")
              << "\n perRankPath: " << gConfigBM.perRankPath << "\n";

    return optStream.str();
}

int BMBase::beginMain(int argc, char **argv) {
    CLI::App app{"LSMIO Benchmark"};
    try {
        std::string binaryName = std::filesystem::path(argv[0]).filename().string();
        std::string versionInfo = binaryName + " version " + lsmio::getVersion() +
                                  " (branch: " + lsmio::getGitBranch() +
                                  ", commit: " + lsmio::getGitCommitHash() + ")";
        app.set_version_flag("-V,--version", versionInfo, "Print version information and exit");

        app.add_option("-o,--output-file", gConfigBM.fileName, "output file")->required();
        app.add_option("-d,--output-dir", gConfigBM.dirName, "output directory");
        app.add_flag("-v,--verbose", gConfigBM.verbose, "verbose mode (default: not-verbose)");
        app.add_flag("-g,--debug", gConfigBM.debug, "debug mode (default: no)");
        app.add_flag("-m,--mpi-barrier", gConfigBM.useMPIBarrier,
                     "use mpi-barrier after the open and after the close of the write and read "
                     "sides");
        app.add_flag("-c,--collective-io", gConfigBM.enableCollectiveIO,
                     "use collective-io while benchmarking");
        bool flag_mpi_io_world = false;
        app.add_flag("-w,--mpi-io-world", flag_mpi_io_world,
                     "use MPI world in collective-io (default: host level grouping)");

        app.add_option("-i,--iterations", gConfigBM.iterations, "terations (default: 1)");
        app.add_flag("-l,--loop-all", gConfigBM.loopAll,
                     "loop all options (default: only specified run)");
        app.add_flag("-e,--sync", lsmio::gConfigLSMIO.useSync, "use sync API (default: false)");
        app.add_option("-k,--key-count", gConfigBM.keyCount, "number of keys (default: 4096)");
        app.add_option("-z,--record-size", gConfigBM.recordSize,
                       "bytes of one record, a key and its value: the value takes what the key "
                       "leaves (default: 64K)");
        app.add_option("-s,--segment-count", gConfigBM.segmentCount,
                       "segment count (default: 1024)");

        app.add_flag("--lsmio-plugin", gConfigBM.useLSMIOPlugin,
                     "use lsmio plugin for adios benchmark (default: no plugin)");
        app.add_flag("--lsmio-bfilter", lsmio::gConfigLSMIO.useBloomFilter,
                     "use bloom filter (default: no bloom filter)");
        app.add_flag("--lsmio-wal", lsmio::gConfigLSMIO.enableWAL,
                     "use write-ahead log (default: no WAL)");
        app.add_flag("--lsmio-mmap", lsmio::gConfigLSMIO.enableMMAP,
                     "use MMAP read/write (default: no MMAP)");
        app.add_flag("--lsmio-pread,!--lsmio-no-pread", lsmio::gConfigLSMIO.enablePread,
                     "use persistent descriptor pread() read (default: pread)");

        bool flag_use_leveldb = false;
        bool flag_use_rocksdb = false;
        app.add_flag("--lsmio-use-leveldb", flag_use_leveldb,
                     "use LevelDB instead (default: use NativeDB)");
        app.add_flag("--lsmio-use-rocksdb", flag_use_rocksdb,
                     "use RocksDB instead (default: use NativeDB)");
        app.add_flag("--lsmio-compress", lsmio::gConfigLSMIO.compression,
                     "enable compression (default: no)");
        app.add_option("--lsmio-bs", lsmio::gConfigLSMIO.blockSize, "block size (default: 64K)");
        app.add_option("--lsmio-ts", lsmio::gConfigLSMIO.transferSize,
                       "transfer size (default: 64K)");

        app.add_flag("--lsmio-always-flush,--lsmo-always-flush", lsmio::gConfigLSMIO.alwaysFlush,
                     "disable batching and makes read available immediately after "
                     "write (default: no)");
        app.add_option("--lsmio-batch-size", lsmio::gConfigLSMIO.asyncBatchSize,
                       "batch size (default: 512)");
        app.add_option("--lsmio-batch-bytes", lsmio::gConfigLSMIO.asyncBatchBytes,
                       "deferred batch size (default: 32M)");

        app.add_option("--lsmio-cache", lsmio::gConfigLSMIO.cacheSize,
                       "LRU cache size (default: 0)");
        app.add_option("--lsmio-wbuffer", lsmio::gConfigLSMIO.writeBufferSize,
                       "write buffer size (default: 128M)");
        app.add_option("--lsmio-fsize", lsmio::gConfigLSMIO.writeFileSize,
                       "first-level file size (default: 8x write buffer size)");
        app.add_flag("--lsmio-prealloc", lsmio::gConfigLSMIO.preAllocate,
                     "enable file pre-allocation (uses write buffer size)");
        app.add_flag("--lsmio-disable-agg-dir-structure",
                     lsmio::gConfigLSMIO.disableAggDirStructure,
                     "disable the per-rank aggregation directory structure");
        app.add_option("--lsmio-pool", lsmio::gConfigLSMIO.filePoolSize,
                       "number of pre-allocated files (default: 4)");

        std::map<std::string, lsmio::MemtableType> memtableMap{
            {"vector-no-sort", lsmio::MemtableType::VectorNoSort},
            {"vector-sort", lsmio::MemtableType::VectorSort},
            {"map", lsmio::MemtableType::Map},
            {"btree", lsmio::MemtableType::BTree}};

        app.add_option("--lsmio-memtable", lsmio::gConfigLSMIO.memtable,
                       "memtable implementation to use: vector-no-sort, vector-sort, map, btree "
                       "(default: map)")
            ->transform(CLI::CheckedTransformer(memtableMap, CLI::ignore_case));
        app.add_option("--lsmio-max-key", lsmio::gConfigLSMIO.maxKeyLen,
                       "maximum accepted key length in bytes (default: 256K)");
        app.add_flag("--lsmio-manual-offset,!--lsmio-no-manual-offset",
                     lsmio::gConfigLSMIO.manualOffset,
                     "bypass tellp() and manually track offsets (default: true)");
        app.add_flag("--lsmio-footer-index,!--lsmio-no-footer-index",
                     lsmio::gConfigLSMIO.footerIndex,
                     "append the Dense Index Footer to the SSTable (default: true)");
        app.add_option("--lsmio-wbuffer-num", lsmio::gConfigLSMIO.writeBufferNumber,
                       "number of write buffers (default: 4)");
        app.add_flag("--lsmio-autotune,!--lsmio-no-autotune",
                     lsmio::gConfigLSMIO.autoTuneParameters,
                     "enable filesystem auto-tuning (default: false)");
        app.add_flag(
            "--lsmio-read-only,--lsmio-readonly,--lsmio-ro,"
            "!--lsmio-no-read-only,!--lsmio-no-readonly,!--lsmio-no-ro",
            lsmio::gConfigLSMIO.readOnly,
            "open store in read-only mode during read operations (default: true)");

        app.add_flag("--per-rank-path", gConfigBM.perRankPath,
                     "give every MPI rank its own store path, suffix .mpirank<N> (needs -m, "
                     "refused with -c)");

        app.parse(argc, argv);

        lsmio::gConfigLSMIO.mpiAggType =
            flag_mpi_io_world ? lsmio::MPIAggType::Entire : lsmio::MPIAggType::Shared;

        lsmio::gConfigLSMIO.storageType = lsmio::StorageType::NativeDB;
        if (flag_use_leveldb) lsmio::gConfigLSMIO.storageType = lsmio::StorageType::LevelDB;
        if (flag_use_rocksdb) lsmio::gConfigLSMIO.storageType = lsmio::StorageType::RocksDB;

        if (gConfigBM.fileName.empty()) {
            throw std::runtime_error("ERROR: Output file is required.");
        }
        if (gConfigBM.keyCount < 1) {
            throw std::runtime_error("ERROR: Key-count has to be >= 1.");
        }
        if (gConfigBM.recordSize < minRecordSize(gConfigBM.keyCount)) {
            throw std::runtime_error("ERROR: Record-size has to be >= " +
                                     std::to_string(minRecordSize(gConfigBM.keyCount)) +
                                     " for this key-count.");
        }
        if (lsmio::gConfigLSMIO.transferSize < lsmio::gConfigLSMIO.blockSize) {
            throw std::runtime_error("ERROR: Transfer-size has to be >= block-size.");
        }
        if (lsmio::gConfigLSMIO.getMaxValueLen() == 0) {
            throw std::runtime_error(
                "ERROR: --lsmio-wbuffer is too small: it must exceed --lsmio-max-key plus 1M of "
                "record overhead.");
        }
        // Argv-only refusals: every rank refuses identically before MPI starts.
        if (gConfigBM.perRankPath && !gConfigBM.useMPIBarrier) {
            throw std::runtime_error("--per-rank-path requires -m/--mpi-barrier.");
        }
        if (gConfigBM.perRankPath && gConfigBM.enableCollectiveIO) {
            throw std::runtime_error("--per-rank-path cannot be combined with -c/--collective-io.");
        }
    } catch (const CLI::ParseError &e) {
        exit(app.exit(e));
    } catch (std::runtime_error &e) {
        std::cerr << "ERROR: " << e.what() << std::endl;
        std::cerr << app.help() << std::flush;
        exit(1);
    } catch (...) {
        std::cerr << "ERROR: Unknown" << std::endl;
        exit(2);
    }

    if (gConfigBM.verbose) {
        lsmio::initLSMIODebug(argv[0]);
    } else {
        lsmio::initLSMIORelease(argv[0]);
    }

    if (gConfigBM.debug) {
        signal(SIGSEGV, lsmio::handlerSIGSEGV);
    }

    if (gConfigBM.useMPIBarrier || gConfigBM.enableCollectiveIO) {
        useMPI = true;
    }

    if (useMPI) {
        int provided;
        MPI_Init_thread(nullptr, nullptr, MPI_THREAD_MULTIPLE, &provided);

        MPI_Comm_size(MPI_COMM_WORLD, &mpiWorldSize);
        MPI_Comm_rank(MPI_COMM_WORLD, &mpiWorldRank);

        int nameLen;
        char processName[MPI_MAX_PROCESSOR_NAME];
        MPI_Get_processor_name(processName, &nameLen);
        std::string pName(processName, nameLen);

        if (lsmio::gConfigLSMIO.mpiAggType == lsmio::MPIAggType::Shared) {
            MPI_Comm aggComm;
            MPI_Comm_split_type(MPI_COMM_WORLD, MPI_COMM_TYPE_SHARED, 0, MPI_INFO_NULL, &aggComm);
            MPI_Comm_size(aggComm, &mpiSize);
            MPI_Comm_rank(aggComm, &mpiRank);
        } else {
            mpiSize = mpiWorldSize;
            mpiRank = mpiWorldRank;
        }

        LOG(INFO) << "BMBase::beginMain: MPI Barrier enabled: "
                  << " mpiSize: " << mpiSize << " mpiRank: " << mpiRank << " pName: " << pName
                  << std::endl;
    }

    if (useMPI && mpiRank != 0) {
        LOG(INFO) << "BMBase::beginMain: MPI is rank: " << mpiRank << ". Skipping options print."
                  << std::endl;
    } else {
        LOG(INFO) << "BMBase::beginMain: \n" << genOptionsToString() << std::endl;
    }

    return 0;
}

int BMBase::endMain() {
    if (useMPI) {
        MPI_Finalize();
        LOG(INFO) << "BMBase::endMain: MPI finalize on program end." << std::endl;
    }

    return 0;
}
