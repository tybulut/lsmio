# LSMIO Benchmark Subsystem Guide

The LSMIO benchmark subsystem provides high-precision synthetic benchmarking harnesses, micro-benchmarking drivers, and workload scaling tools designed to evaluate I/O performance on local storage and distributed parallel filesystems (e.g., Lustre).

For top-level architecture and subsystem navigation, refer to the [LSMIO Architecture Guide](../README.md).  
For test verification, see the [Testing Guide](../test/README.md).  
For cluster-wide orchestration and batch scheduler integration, see the [Tools & Orchestration Guide](../tools/README.md).

---

## 1. Benchmark Executables

All benchmark binaries are compiled into `build/benchmark/` (and installed to `${CMAKE_INSTALL_PREFIX}/bin` or `~/src/usr/bin/` by default).

| Executable | Storage Engine / Target | Key Architectural Role |
| :--- | :--- | :--- |
| `bm_native` | `LSMIOStoreNative` | Evaluates LSMIO's native LSM-tree storage engine, including memtable variants, dense index footers, file pooling, and the high-performance read path (`mmap` / `pread`). |
| `bm_adios` | ADIOS2 / LSMIO Plugin | Evaluates ADIOS2 BP file engine, and optionally the LSMIO ADIOS plugin (`--lsmio-plugin`) where LSMIO acts as the storage backend beneath ADIOS2. |
| `bm_rocksdb` | `LSMIOStoreRocksDB` | Benchmarks Facebook's RocksDB embedded key-value engine under identical synthetic workloads for direct comparative baseline analysis. |
| `bm_leveldb` | `LSMIOStoreLevelDB` | Benchmarks Google's LevelDB embedded key-value engine under identical synthetic workloads for baseline comparison. |
| `bm_manager` | `LSMIOManager` | Benchmarks the high-level LSMIO manager abstraction layer interfacing multiple storage ranks and directory partitions. |

---

## 2. Command-Line Flags Reference

Benchmark executables share a common CLI foundation based on `CLI11` via `BMBase`.

### 2.1 General Benchmark Execution Flags

| Flag | Argument | Default | Description |
| :--- | :--- | :--- | :--- |
| `-o, --output-file` | `<path>` | *Required* | Output file path for database storage and benchmark files. |
| `-d, --output-dir` | `<path>` | `""` | Base directory for storing benchmark artifacts and SSTables. |
| `-i, --iterations` | `<int>` | `1` | Number of write and read iterations to execute. |
| `-k, --key-count` | `<int>` | `4096` | Total number of keys per benchmark iteration. |
| `-z, --record-size` | `<int>` | `65536` | Size in bytes of one record: a key and its value. Each value gets the bytes its key leaves, so every record is exactly this size, and the reported bandwidth is this size times the key count. The minimum is the longest key plus the longest value header (20 bytes for 16 keys). `lsmiotool run lsmio` sets it to the block size. |
| `-s, --segment-count` | `<int>` | `1024` | Segment count for key partitioning. |
| `-v, --verbose` | None | `false` | Enable verbose informational logging to standard output. |
| `-g, --debug` | None | `false` | Enable verbose debugging diagnostics. |
| `-e, --sync` | None | `false` | Enforce synchronous I/O operations (`O_SYNC` / `fsync`) after writes. |
| `-l, --loop-all` | None | `false` | Iterate across all built-in configuration option variations. |
| `-m, --mpi-barrier` | None | `false` | Synchronize ranks via `MPI_Barrier` after the open and after the close of each side, write and read (see [Section 5.1](#51-phase-timeline)). |
| `-c, --collective-io` | None | `false` | Enable MPI collective I/O operations across ranks. |
| `-w, --mpi-io-world` | None | `false` | Use global `MPI_COMM_WORLD` for collective I/O rather than host-level rank groupings. |
| `--per-rank-path` | None | `false` | Gives every MPI world rank its own store path: the `-o`/`-d` path with the suffix `.mpirank<w>` (`<w>` is the world rank). Refused without `-m`, and refused with `-c`. |

### 2.2 Storage Backend Selection Flags

| Flag | Target Backend | Description |
| :--- | :--- | :--- |
| *(default)* | NativeDB | Uses `LSMIOStoreNative`, LSMIO's native high-performance LSM-tree engine. |
| `--lsmio-use-rocksdb` | RocksDB | Switches the storage backend to embedded RocksDB (`lsmio::StorageType::RocksDB`). |
| `--lsmio-use-leveldb` | LevelDB | Switches the storage backend to embedded LevelDB (`lsmio::StorageType::LevelDB`). |
| `--lsmio-plugin` | ADIOS2 Plugin | Used with `bm_adios` to direct ADIOS2 I/O operations through the LSMIO storage engine plugin. |

### 2.3 High-Performance Read Path Flags

| Flag | Read Mechanism | Description | System Overhead |
| :--- | :--- | :--- | :--- |
| *(default)* | Stream Fallback | Reads SSTable entries using POSIX stream I/O (`std::ifstream`), reopening descriptors and seeking. | 7 syscalls, 2 MDS RPCs per read |
| `--lsmio-mmap` | Memory-Mapped I/O | Memory-maps SSTable files upon ingestion (`mmap` with `PROT_READ \| MAP_SHARED`) and triggers Lustre bulk OST read-ahead with `posix_madvise(WILLNEED)`. Lookups extract key-value records zero-copy directly from page cache. | **0 syscalls, 0 MDS RPCs** |
| `--lsmio-pread` | Persistent `pread()` | Retains open read file descriptors (`read_fd`) in `IndexNode` and issues speculative `pread()` into a 64 KiB stack buffer. Payloads $\le 64\text{ KiB}$ complete in a single atomic syscall; larger payloads require a second atomic tail read. | **1 syscall (or 2 if >64KB), 0 MDS RPCs** |

> [!TIP]
> Combining `--lsmio-footer-index` with either `--lsmio-mmap` or `--lsmio-pread` provides maximum read throughput on Lustre filesystems by bypassing file open/close metadata operations and stream positioning entirely.

### 2.4 NativeStore Engine Tuning Parameters

| Flag | Argument | Default | Description |
| :--- | :--- | :--- | :--- |
| `--lsmio-footer-index` | None | `false` | Appends a Dense Index Footer to SSTables during memtable flush, enabling $O(\log N)$ binary search key lookups. |
| `--lsmio-manual-offset` | None | `false` | Manually tracks SSTable write offsets, bypassing redundant `tellp()` system calls. |
| `--lsmio-memtable` | `<type>` | `vector-no-sort` | Selects memtable in-memory write buffer data structure: `vector-no-sort`, `vector-sort`, `map`, or `btree`. |
| `--lsmio-wbuffer` | `<bytes>` | `128M` (134217728) | Memtable write buffer threshold before triggering asynchronous flush to SSTable. |
| `--lsmio-wbuffer-num` | `<int>` | `4` | Number of concurrent write buffers maintained by the store. |
| `--lsmio-fsize` | `<bytes>` | `8x wbuffer` | Target SSTable file size on disk before rotating files. |
| `--lsmio-prealloc` | None | `false` | Pre-allocates SSTable files on disk using `posix_fallocate()` to avoid fragmentation and metadata lock contention. |
| `--lsmio-pool` | `<int>` | `4` | Number of pre-allocated file descriptors maintained in the background `FilePool`. |
| `--lsmio-always-flush` | None | `false` | Disables write batching and flushes data immediately so records are accessible immediately. |
| `--lsmio-batch-size` | `<int>` | `512` | Batch threshold for asynchronous batched write operations. |
| `--lsmio-batch-bytes` | `<bytes>` | `32M` (33554432) | Maximum deferred batch byte capacity. |
| `--lsmio-cache` | `<bytes>` | `0` | Capacity of LRU block/record cache in bytes (`0` disables cache). |
| `--lsmio-bs` | `<bytes>` | `64K` (65536) | Block size for storage operations. |
| `--lsmio-ts` | `<bytes>` | `64K` (65536) | Transfer chunk size for write/read routines. |
| `--lsmio-bfilter` | None | `false` | Enables Bloom filter generation to filter out SSTables that do not contain a queried key. |
| `--lsmio-wal` | None | `false` | Enables Write-Ahead Logging (WAL) for durability against process crash. |
| `--lsmio-compress` | None | `false` | Enables data compression for stored records. |
| `--lsmio-autotune` | None | `false` | Enables automatic parameter tuning based on filesystem block and stripe sizes. |
| `--lsmio-disable-agg-dir-structure` | None | `false` | Disables per-rank aggregation directory structure, placing SSTables in a shared directory. |
| `--lsmio-max-key` | `<bytes>` | `256K` (262144) | Maximum allowable key length in bytes. |

---

## 3. Workload Scaling Models

### 3.1 Weak Scaling vs. Strong Scaling

- **Weak Scaling**:
  - The workload per process/rank remains constant (e.g., $N$ keys per process), while total ranks scale from 1 to 256.
  - Total data size increases linearly with the rank count:
    $$\text{Data}_{\text{total}} = N_{\text{ranks}} \times N_{\text{keys}} \times \text{Size}_{\text{record}}$$
  - Weak scaling evaluates how effectively the parallel filesystem (e.g., Lustre Object Storage Targets / OSTs) and LSMIO's per-rank aggregation directory structures accommodate aggregate I/O bandwidth without metadata bottlenecks.
- **Strong Scaling**:
  - The total dataset size is fixed (e.g., 100 GiB total across all ranks), and the rank count increases.
  - The per-rank workload shrinks proportionally:
    $$\text{Keys}_{\text{rank}} = \frac{N_{\text{total\_keys}}}{N_{\text{ranks}}}$$
  - Strong scaling evaluates parallel coordination efficiency, MPI barrier latency, and lock contention under decreasing granularities.

### 3.2 Lustre File Striping Interactions

LSMIO workloads are tuned for Lustre parallel filesystems:
- **Stripe Count (`-c`)**: Defines how many OSTs an SSTable or directory is striped across (e.g., 4 or 16 stripes).
- **Stripe Size (`-S`)**: Defines the contiguous chunk size written to an OST before advancing to the next stripe (e.g., 64 KiB, 1 MiB, or 8 MiB).
- **Isolated Directory Layout**: Directing each rank to an isolated combination path (`data/c<stripe>/b<block>/`) eliminates shared-file lock conflicts across Lustre OSTs.

---

## 4. Micro-benchmarking Automation (`micro.sh`)

The `micro.sh` shell script automates compilation, installation, and sequential execution of local micro-benchmarks across selected storage engines.

### 4.1 Usage Syntax

```bash
./micro.sh [adios] [plugin] [rocksdb] [leveldb] [native] [-i iterations]
```

### 4.2 Target Selectors & Options

- `adios`: Runs `bm_adios` using ADIOS2's default BP engine.
- `plugin`: Runs `bm_adios` with `--lsmio-plugin` enabled.
- `rocksdb`: Runs `bm_rocksdb`.
- `leveldb`: Runs `bm_leveldb`.
- `native`: Runs `bm_native` using LSMIO's native storage engine.
- `-i, --iterations <n>`: Specifies iteration count (defaults to `5`).

### 4.3 Environment Variables

- `BM_DIR`: Base directory where benchmark databases and output files are created (default: `$HOME/benchmark`).
- `ITER`: Default iteration count if `-i` is omitted (default: `5`).

### 4.4 Execution Workflow

1. Validates that at least one benchmark target is selected.
2. Creates destination directory `${BM_DIR}`.
3. Enters `${BUILD_DIR}` and executes `make -j8 install` to ensure binaries in `~/src/usr/bin/` are current.
4. Executes each selected target with standardized parameters:
   - Block size: `1024 KiB` (`--lsmio-bs 1024`)
   - Transfer size: `1024 KiB` (`--lsmio-ts 1024`)
   - Key count: `2048` (`--key-count 2048`)
   - Verbose and debug flags enabled (`-v -g`)
   - Outputs saved to `${BM_DIR}/lsmio-<target>.db`

---

## 5. Metrics & Output Interpretation

At completion, benchmark executables print structured performance metrics to stdout:

```text
BENCHMARK PARAMETERS:
  fileName: /tmp/lsmio-native.db
  iterations: 5
  keyCount: 2048
  recordSize: 65536
  enableMMAP: true
  enablePread: false
  footerIndex: true

BENCHMARK RESULTS:
Bench-WRITE: native
  Duration: 0.1082 s
  Throughput: 1210.72 MB/s
  IOPS: 18927.91 ops/s

Bench-READ: native
  Duration: 0.0415 s
  Throughput: 3156.62 MB/s
  IOPS: 49349.39 ops/s
```

### Calculation Formulas
- **Data Transferred (Bytes)**:
  $$\text{Bytes} = N_{\text{keys}} \times \text{Size}_{\text{record}} \times (\text{MPI Size if enabled})$$
  where $\text{Size}_{\text{record}}$ is `--record-size`, the bytes of one key and its value.
- **Throughput (MB/s)**:
  $$\text{Throughput} = \frac{\text{Bytes}}{\text{Duration (seconds)} \times 10^6}$$
- **IOPS (Operations/sec)**:
  $$\text{IOPS} = \frac{N_{\text{keys}}}{\text{Duration (seconds)}}$$
- **Statistical Summaries**:
  When running multiple iterations (`-i > 1`), `BMBase` outputs minimum, maximum, and mean throughput across all iterations for write and read phases.

The `Duration`, `Throughput` and `IOPS` rows above (and the `iwrite,` / `iread,` rows of each iteration) are the *legacy window*: from the moment the store is open (after the barrier that follows the open) until the exit of the barrier that follows the close. They are unchanged by the phase timeline below, so older archives stay comparable.

### 5.1 Phase timeline

The timeline adds no barrier and no collective to an iteration: every iteration runs exactly the collectives of the benchmark without a timeline (with `-m`, a barrier after the open and one after the close of each side; with `-m` or `-c`, one failure reduction per side), and a capture only reads the clock. Every iteration has a write side and a read side, and each side records seven points, in this order:

| Point | Captured | Next to a barrier (with `-m`) |
| :--- | :--- | :--- |
| `beforeOpen` | before the engine's prepare hook (`writePrepare` / `readPrepare`) opens the store | no |
| `openDone` | this rank has opened the store | right before the after-open barrier |
| `afterOpen` | all ranks have opened (the legacy timer starts here) | right after the after-open barrier |
| `beforeClose` | after the last put or get, before the engine's finalize step (`doWriteFinalize` / `doReadFinalize`; for RocksDB the flush and the close) | no |
| `closeDone` | this rank has finished the finalize step | right before the after-close barrier |
| `afterClose` | all ranks have closed (the legacy timer stops here) | right after the after-close barrier |
| `afterDelete` | after the engine's cleanup hook (`writeCleanup` / `readCleanup`) and after the failure reduction and result bookkeeping that precede it | no |

Each point is stored as an offset in microseconds on a monotonic clock. The origin is the write side's `afterOpen`, the exit of the after-open barrier, so it is `0` and the earlier points are negative; all ranks leave that barrier within its exit skew, so offsets of different ranks and nodes share an origin. Under MPI each point is shared as its `MAX` and its `MIN` over ranks.

Four spans join two points that no barrier aligns, so each is measured on one rank from its own two clock readings and only the `MAX` over ranks is kept (a span cannot be rebuilt from the point maxima and minima without pairing two ranks): `openSpan` = `openDone` - `beforeOpen`, `closeSpan` = `closeDone` - `beforeClose`, `runSpan` = `closeDone` - `beforeOpen`, `fullSpan` = `afterDelete` - `beforeOpen`.

The values are shared without extra collectives. The offsets of the 13 points from `beforeOpen` to the read `afterClose` and the seven spans known by then ride in the read-failure reduction of the iteration (`MAX` of the offsets and of their negatives gives the `MIN`). The read `afterDelete` and the read `fullSpan` are taken after that reduction, so they are reduced once per suite after its last iteration, one reduction for all iterations of the suite. Every rank that prints results prints the same values. Each iteration's values stand alone; nothing is aggregated over iterations.

Without `-m` no barrier runs, so each rank's origin is its own unsynchronized `afterOpen`: only the spans (and the legacy numbers) compare across ranks then. Without MPI (as in `micro.sh`) nothing is reduced and `MAX` equals `MIN`. LSM engines delete the previous iteration's store when the writer opens, so the open of a write side includes that delete; ADIOS2 truncates instead (inferred, not read from the ADIOS2 sources).

The results carry one `Phases:` block per benchmark suite (one per `-l` variation, named with the same prefix as its `Bench-WRITE:` and `Bench-READ:` blocks). The blocks come after all `Bench-READ:` blocks, are printed by the same ranks as the legacy results, and look like this (illustrative values):

```text
Phases: native
phase,write,0,134217728,-2300,-2350,-150,-200,0,0,79200,79000,93000,92800,93110,93105,94800,94600,2150,13900,95350,97150
phase,read,0,134217728,95000,94900,95800,95700,95810,95808,128000,127900,130500,130300,130510,130508,131000,130900,900,2600,35600,36100
```

The 22 columns are `phase,<write|read>,<iteration>,<bytes>`, then a max and a min for each of the seven points in the order of the table (`<beforeOpenMax>,<beforeOpenMin>,<openDoneMax>,<openDoneMin>,<afterOpenMax>,<afterOpenMin>,<beforeCloseMax>,<beforeCloseMin>,<closeDoneMax>,<closeDoneMin>,<afterCloseMax>,<afterCloseMin>,<afterDeleteMax>,<afterDeleteMin>`), then `<openSpanMax>,<closeSpanMax>,<runSpanMax>,<fullSpanMax>`. In the example the write `afterOpen` is `0,0` by construction and each span is the difference of the points of some rank (the write `openSpanMax` 2150 is `-200 - -2350`). `<bytes>` is the world-total payload of one side (`keyCount x recordSize x` MPI world size) as an integer. A side that failed on any rank has no row, as it has no `iwrite,` or `iread,` row; a failed write skips the read side of that iteration, and the suite stops at its first failed iteration. A suite always prints its `Phases:` line, even with no rows.

`lsmiotool` turns these rows into `lsm-phase-report.csv`; see the [Tools & Orchestration Guide](../tools/README.md#lsm-phase-reportcsv). It does the same for the `Phases:` blocks of EPOC++ `--io-benchmark` logs, which it writes as `epocpp-phase-report.csv`; see the [EPOCpp Reports](../tools/README.md#epocpp-reports-lsmiotoollibepocppreport) section.

### 5.2 Header lines

The `BENCHMARK PARAMETERS:` block gained these lines:

| Line | Printed | Meaning |
| :--- | :--- | :--- |
| `perRankPath` | always | `1` with `--per-rank-path`, else `0`. |
| `rocksdbVersion` | `bm_rocksdb` | RocksDB `major.minor.patch` the benchmark was compiled against. |
| `leveldbVersion` | `bm_leveldb` | LevelDB `major.minor` (its header has no patch level). |

---

## 8. Reading arm names

- A `-sync` arm of `lsmiotool run lsmio backends` (`rocksdb-sync`, `leveldb-sync`, `native-sync`, `adios-sync`, `plugin-sync`) runs its benchmark with `--lsmio-always-flush`. It is not `-e/--sync`, and it has nothing to do with `fsync`: it disables write batching so each record is accessible at once.
