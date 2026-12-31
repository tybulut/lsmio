# LSMIO Toolchain Subsystem Guide

The LSMIO toolchain subsystem provides enterprise-grade benchmark run orchestration, cluster scheduler integration (Slurm and PBS), evidence extraction and reporting, and automated comparative visualization.

For top-level architecture and subsystem navigation, refer to the [LSMIO Architecture Guide](../README.md).  
For standalone benchmark binary execution and CLI options, see the [Benchmark Guide](../benchmark/README.md).  
For C++ and Python test verification, see the [Testing Guide](../test/README.md).

---

## 1. Toolchain Architecture

The LSMIO toolchain subsystem has one orchestration engine, `lsmiotool` (`tools/lsmiotool`). It was built to replace the earlier POSIX shell toolchain `bmtool`, which was removed on 2026-11-06.

### 1.1 Python Orchestration (`tools/lsmiotool`)

`lsmiotool` (`tools/lsmiotool/lsmiotool` in source or `<prefix>/bin/lsmiotool` when installed) offers immutable execution planning, isolated private run roots, state tracking, and structured reporting. New benchmarks and features are added here only.

```mermaid
graph TD
    CLI["lsmiotool CLI"] --> RUN["run: HPC Batch Orchestration"]
    CLI --> PARSE["parse: Metric Extraction & Reports"]
    CLI --> COMPARE["compare: Node & Variant Analysis"]
    CLI --> ARCHIVE["archive: Run Bundling & Storage"]
    CLI --> TEST["test: Python Test Suite"]
    CLI --> ENV["load-modules"]
    CLI --> LATEX["latex: Paper Data & Figures"]

    RUN --> SCHED["Slurm / PBS Schedulers"]
    RUN --> MATRIX["6-Combination Matrix"]
    RUN --> RECOVERY["Correlation Token Recovery"]

    PARSE --> REPORTS["Stage 1/2 CSV & JSON Reports"]
    PARSE --> ASCII["Console ASCII Summary Table"]

    COMPARE --> PLOT_MULTI["compare <lsmio|ior|epocpp|variants> (multi-panel charts)"]
```

### CLI Subcommands Summary

| Subcommand | Description |
| :--- | :--- |
| `run` | Orchestrates multi-node benchmark runs across HPC schedulers with preflight validation and crash recovery. |
| `parse` | Parses immutable run root artifacts, formats ASCII console summaries, and produces Stage 1/2 CSV/JSON reports. |
| `compare` | Generates multi-panel comparison charts using Matplotlib. |
| `archive` | Bundles and archives benchmark run directories for long-term comparative analysis. |
| `cancel` | Stops a running `run` (detached or not) and cancels its job: `lsmiotool cancel <run root \| run id>`. |
| `test` | Executes the internal Python test suite across unit, functional, and integration fixtures. |
| `load-modules` | Dynamically configures HPC cluster environment modules defined in `environments.json`. |
| `latex` | Builds a paper's chart data (TSV files) from archived reports (`latex data`) and previews its figures (`latex plots`), driven by the paper's `sources.yaml`. See Section 7. |

---

## 2. Benchmark Orchestration (`lsmiotool run`)

`lsmiotool run` provides declarative, resilient benchmark orchestration across HPC clusters with native support for Slurm and PBS schedulers.

### 2.1 CLI Syntax and Usage

```bash
lsmiotool run <workload> <scale> [<variants>] [options]
lsmiotool run lsmio backends <scale> [<backends>] [options]
lsmiotool run ior <scale> [<ior setups>] [options]
lsmiotool run epocpp backends <scale> [<backends>] [options]
```

Full invocation signature:
```bash
# Standard / Variant Execution:
lsmiotool run <benchmark> <scale> [<variants>] [--ssd] [--setup <name>] [--archive|--no-archive] [--resume] [--out-dir <dir>] [--time <hours>] [--versioned] [--fast]

# Multi-Backend Intra-Allocation Scaling Execution:
lsmiotool run lsmio backends <scale> [<backends>] [--shift] [--ssd] [--setup <name>] [--archive|--no-archive] [--resume] [--out-dir <dir>] [--wallhour <hours>] [--nodes <list>] [--fast]

# IOR Scaling Execution (one arm per IOR setup in each job, archived to lsmio-archive/ior/<scale>):
lsmiotool run ior <local|bake|small|large> [<ior setups>] [--ssd] [--setup <IOR setup>] [--archive|--no-archive] [--resume] [--out-dir <dir>] [--wallhour <hours>] [--nodes <list>] [--fast]

# EPOCpp I/O backends (one arm per run kind in each job, archived to lsmio-archive/epocpp/<scale>[-weak]):
lsmiotool run epocpp backends <local|bake|small|large> [<backends>] [--scaling <strong|weak>] [--ssd] [--archive|--no-archive] [--resume] [--out-dir <dir>] [--wallhour <hours>] [--repeats <n>] [--nodes <list>] [--fast]
```

The global `--ssd` / `-s` before the command is also accepted, and applies to `run` only:
```bash
lsmiotool --ssd run <benchmark> <scale> [<variants>] [--setup <name>] [--archive|--no-archive] [--resume] [--out-dir <dir>] [--versioned]
```

#### Typical Workflows:
`run` waits for its jobs and archives each scale point with its reports as it finishes, so a run can be followed directly by `compare`; no `parse` step is needed. The archive paths below are the defaults under the benchmark root (`~/scratch/benchmark` on Viking2).

`run` is the process that submits each scale point and archives each finished one, so it lives until its last job ends. Started from a terminal, it detaches once its run roots exist (like running it under `nohup` and tailing the output): it goes on in its own session with its output in `<run root>/control/console.log` (the first arm's run root for a multi-arm run), and that log is followed on screen until the run ends. A dropped SSH session therefore does not stop it, and Ctrl-C only stops the following; the screen then shows how to follow (`tail -f <log>`) and how to stop the run (`lsmiotool cancel <run root>`, which cancels its job, as Ctrl-C does with `--foreground`). With `--foreground`, or when its output is not a terminal (a script, a pipe, `nohup`), `run` stays attached. If `run` dies anyway (a crash, `kill -9`), the job it was waiting for still finishes; `lsmiotool archive lsmio <scale> --source <one of its run roots>` then archives the points that finished, and a new `run ... --resume` picks up the variants or backend points that are still missing.

Repeated campaigns land in the same default folders. A later `variants` run adds the node counts (8, 32) that the existing `outputs-<arm>:run`/`:base` pair lacks to that pair, and archives a repeat at a node count already there next to it as `outputs-<arm>:run-1`/`:base-1`; `compare variants` charts every pair in the folder, each node count apart. Concurrent `run` processes archiving into the same destination are not supported (for example `--nodes 8` and `--nodes 32` started side by side): they can lose a run-marker entry or race on `lsm-report.csv`; start them one after the other. A second `backends` run replaces each `outputs-<backend>/<nodes>` it reruns. Give each campaign its own folder with `--out-dir` (e.g. `--out-dir lsmio-archive/variants-0.4.0`), or move the previous one aside first.
```bash
# Backend scaling: adios2, native, plugin and rocksdb on 1-48 nodes, one job per node count,
# then a multi-panel scaling chart (compare-small-lsmio-by-nodes.png: 6 combinations x 2 metrics)
./tools/lsmiotool/lsmiotool run lsmio backends small
./tools/lsmiotool/lsmiotool compare lsmio ~/scratch/benchmark/lsmio-archive/backends/small --output-dir ~/png/backends/small

# IOR (POSIX, MPIIO collective, HDF5, HDF5 collective) on 1-48 nodes, archived to lsmio-archive/ior/small
# as outputs-ior, outputs-ior-collective, outputs-ior-hdf5 and outputs-ior-hdf5-collective;
# 'parse ior small' regenerates their ior-report.csv, and 'compare lsmio' charts them next to
# the LSMIO backends when given both folders (compare-small-lsmio-backends+ior-by-nodes.png,
# beside the backends-only charts above)
./tools/lsmiotool/lsmiotool run ior small
./tools/lsmiotool/lsmiotool compare lsmio ~/scratch/benchmark/lsmio-archive/backends/small ~/scratch/benchmark/lsmio-archive/ior/small --output-dir ~/png/backends/small

# EPOCpp backends (baseline, wall-time backends, bandwidth arms) on 1-48 nodes, archived to
# lsmio-archive/epocpp/small; charts runtime, write and read metrics by combinations
# (one PNG per node count: compare-small-epocpp-by-combinations-<nodes>.png)
./tools/lsmiotool/lsmiotool run epocpp backends small
./tools/lsmiotool/lsmiotool compare epocpp ~/scratch/benchmark/lsmio-archive/epocpp/small --by combinations --output-dir ~/png/epocpp/small

# Weak-scaled EPOCpp backends (constant ~389 MiB/rank/dump across 5 dumps, ~1.9 GiB/rank),
# archived to lsmio-archive/epocpp/small-weak apart from strong-scaled runs
./tools/lsmiotool/lsmiotool run epocpp backends small --scaling weak
./tools/lsmiotool/lsmiotool compare epocpp ~/scratch/benchmark/lsmio-archive/epocpp/small-weak --by combinations --output-dir ~/png/epocpp/small-weak

# Every variant against the baseline on 8 and 32 nodes, one job per node count, then a multi-panel delta chart
# (compare-variants-variants-by-nodes.png: rows per combination and node count, variants on x)
./tools/lsmiotool/lsmiotool run lsmio variants all
./tools/lsmiotool/lsmiotool compare variants ~/scratch/benchmark/lsmio-archive/variants --output-dir ~/png/variants

# The working branch against the bm_native:main reference binary, for two variants;
# archived to lsmio-archive/variants-versioned, apart from the variant matrix
# (compare-variants-versioned-variants-by-nodes.png)
./tools/lsmiotool/lsmiotool run lsmio variants legacy,autotune --versioned
./tools/lsmiotool/lsmiotool compare variants ~/scratch/benchmark/lsmio-archive/variants-versioned --output-dir ~/png/variants-versioned
```

#### Arguments & Options:
- `<benchmark>` / `<workload>`: Benchmark suite to run. Supported values:
  - `ior`: IOR parallel I/O benchmark. On `local`, `bake`, `small` and `large` it runs several IOR setups per job (see `<ior setups>`); on `variants` one setup (default `BASE`) on 8 and 32 nodes, not archived.
  - `lsmio`: LSMIO storage engine benchmark (default setup: `NATIVE`).
  - `lmp`: LAMMPS ReaxFF molecular dynamics benchmark (default setup: `LSMIO`).
  - `epocpp`: the EPOCpp particle-in-cell code's checkpoint I/O on each backend, as `run epocpp backends` (see `<backends> (epocpp)`).
- `<scale>`: Execution scale. Supported values:
  - `local`: 1 task on 1 node (1 task/node).
  - `bake`: 1, 2, 4, 8 tasks on 1, 2, 4, 8 nodes (1 task/node).
  - `small`: 1, 2, 4, 8, 16, 24, 32, 40, 48 tasks on 1 task/node.
  - `large`: 4, 8, 16, 32, 64, 128, 192, 256 tasks on 4 tasks/node.
    *(Note: `lmp large` is unsupported and is rejected atomically before any mutation.)*
  - `variants`: Variant matrix evaluation on 8 and 32 nodes, 1 task per node, for every benchmark that runs it (supports multi-variant execution for `lsmio`). The former spelling `baseline` is still accepted as a deprecated alias.
- `backends`: Positional mode token for `lsmio` selecting Multi-Backend Intra-Allocation Scaling (`INV-BACKEND-1`).
  - Positional syntax: `lsmiotool run lsmio backends <scale> [<backends>] [options]`.
  - Supported `<scale>` values: `local`, `bake`, `small`, `large` (`variants` is rejected).
  - Optional `[<backends>]`: Comma-separated list of backends (defaults to `adios2,native,plugin,rocksdb`). Supported backend tokens: `adios2` (or `adios`), `native`, `plugin` (ADIOS2 with the LSMIO engine plugin), `rocksdb`, `leveldb`. Each backend has a `-sync` arm, run only when listed: `adios2-sync` (or `adios-sync`), `native-sync`, `plugin-sync`, `rocksdb-sync` and `leveldb-sync` (setups `ADIOS-SYNC`, `NATIVE-SYNC`, `PLUGIN-SYNC`, `ROCKSDB-SYNC`, `LEVELDB-SYNC`, archived as `outputs-<arm>`, e.g. `outputs-adios-sync`). A `-sync` arm runs the same benchmark with `--lsmio-always-flush`: LSMIO's stores get `flush=true` (the native store and RocksDB ignore it, as their puts are readable on return anyway; LevelDB puts straight away instead of batching, which it never does for the benchmark's values of at most 8 MiB), and `bm_adios` puts with `adios2::Mode::Sync` instead of `Deferred` (by value: ADIOS2 copies each value first, a known issue tracked separately; reads stay `Deferred`). For BP5 and the plugin, `Mode::Sync` only frees the caller's buffer on return; the plugin passes it on as `flush=true` (in aggregated mode the aggregator's own `--lsmio-always-flush` does), which its native store ignores. So with these benchmarks every `-sync` arm measures like its backend, apart from that extra copy in `adios2-sync` and `plugin-sync`. The `-SYNC` setups are for these arms only: `--setup`, `BM_SETUP` and `archive --setup` refuse them, so variant and standalone runs (archived as `outputs-<setup>-<variant>:run`/`:base` and `outputs-<setup>[-<variant>]`, where `outputs-adios-sync` is the `sync` (fsync) variant) are unchanged (e.g. `run lsmio backends small adios2,adios2-sync,plugin,plugin-sync`).
  - **`--shift`** (`run lsmio backends` only; any other run form refuses it, and `--shift=<value>` is not accepted): every arm of the run (the default four, or the listed ones, `-sync` arms included) runs the `shift` variant (`--lsmio-no-autotune --read-shift`: each rank reads the store of a rank on another node, after a delay of 60 s per iteration that the walltime does not budget), and is archived as `outputs-<arm>-shift/<nodes>` (e.g. `outputs-native-shift`, `outputs-adios-sync-shift`, `outputs-rocksdb-shift`), so a shifted run never overwrites an unshifted one in the same folder. E.g. `run lsmio backends bake --shift`. A shifted run's arm markers record the variant and arm ID, so `archive` of its run roots needs no flag; to `--resume` a shifted run, give `--shift` again (without it the run looks for the unshifted archives). A 1-node point reads its own store (`rank_shift_self_ranks` equals the world size in `lsm-phase-report.csv`), so it doubles as a check against the unshifted arm. The report generators mark a shifted run from its rank logs, never from the folder name: when every rank log of a set carries `rankShift: 1` (or `true`), the read row of its `agg-<rf>-<bs>-report.csv` and `lsm-report.csv` has the access `read-shifted` instead of `read` (the write row stays `write`). `0`, `false`, an empty value or no such line is unshifted. Rank logs that disagree, or a value other than these, are refused with an error naming the logs, and no report is written (`parse` of a run root refuses too, rather than skipping the point). `compare` charts `read-shifted` rows as the read metric, labels the series `<label>-shifted` (e.g. `adios2-sync-shifted`, `native-shifted`; one legend entry covers both panels, so the write bars carry it too), sorts each right after its unshifted series, and refuses a report that mixes `read` and `read-shifted` rows (exit 1). `--shift-delay` and `--global-flush` are not passed through.
  - **Single Cluster Allocation**: Submits a single job allocation for each scale point ($K$). Backends execute one after another within that allocation on identical physical nodes, ensuring fair cross-engine comparisons. The same holds for `variants` (baseline and each variant) and `--versioned` (reference baseline and each variant). Each backend or variant keeps its own run root under `<root>/runs/`.
  - **Per-point archiving**: Unless `--no-archive` is given, each backend's `<nodes>` directory is archived to `<dest>/outputs-<arm>/<nodes>` (`adios`, `native`, `plugin`, `rocksdb`, `leveldb` and their `-sync` arms, e.g. `adios-sync`; `adios2` is `adios`) as soon as its scale point finishes, with `agg-*-report.csv` and `lsm-report.csv` regenerated. A rerun replaces the `<nodes>` directories it archives again.
  - **Data cleanup**: Each combination's data directory is emptied before the next combination runs.
  - **`--nodes <list>`**: runs only these node counts of the scale (comma-separated, each one of the scale's), in the scale's order, each with its own walltime; also for `ior` scaling runs, `epocpp backends` and every `variants` run (8 and 32 nodes), not for plain scaling runs. Their points are archived and resumed like a full run's (without `--resume`, a rerun of a backends-style run replaces the `<nodes>` directories it archives again; an `lsmio variants` point replaces nothing: it is archived as described under `INV-PAIR-2`, and `ior`/`lmp` variants runs are not archived).
  - **Dynamic Walltime Calculation (`INV-BACKEND-2`)**: Automatically scales allocation walltime based on backend count and node count:
    $$\text{wallhour} = \text{clamp}_{[1, 48]}\left(2 + N_{\text{backends}} \times \max\left(1, \left\lfloor \frac{K}{3} \right\rfloor\right)\right)$$
    Off Lustre the product is scaled to the planned combinations (see Non-Lustre sites).
- `<ior setups>`: Optional comma-separated list of IOR setups for an `ior` scaling run (`local`, `bake`, `small`, `large`), defaulting to `base,collective,hdf5,hdf5-collective`. Tokens: `base` (or `ior`; POSIX), `collective` (`-c -a MPIIO`), `hdf5` (`-a HDF5`), `hdf5-collective` (or `hdf5-c`; `-c -a HDF5`), `fsync` (`-e`), `reverse` (`-C`). The setups run like backends:
  - **Single Cluster Allocation**: one job per scale point runs the setups one after another, each with its own run root under `<root>/runs/`.
  - **Per-point archiving**: unless `--no-archive` is given, each setup's `<nodes>` directory is archived apart from the LSMIO backends, to `<benchmark_root>/lsmio-archive/ior/<scale>/outputs-<arm>/<nodes>` with `<arm>` `ior`, `ior-collective`, `ior-hdf5`, `ior-hdf5-collective`, `ior-fsync` or `ior-reverse`, in the IOR archive layout (`<nodes>/<date>/out-<setup>-<rf>-<bs>-<date>-<host>-0.txt`), and `ior-report.csv` regenerated. `--resume`, `--out-dir` and the backends walltime formula apply as for `backends`.
  - `--setup <IOR setup>` (e.g. `--setup HDF5-C`) runs that setup alone; it cannot be combined with a setup list.
- `<backends> (epocpp)`: Optional comma-separated list of EPOCpp I/O backends for `run epocpp backends <scale>`, defaulting to `posix,adios2,plugin,native` (`adios2` is BP5, `plugin` ADIOS2 with the LSMIO engine plugin, `native` LSMIO). The design is in `EPOCpp/BENCHMARKS.md`.
  - **Arms**: every scale point is one job that runs, one after another, the no-output baseline `epocpp-baseline` (setup `NONE`), each backend's wall-time arm `epocpp-<backend>` (setup `POSIX`, `ADIOS2`, `PLUGIN`, `NATIVE`) and each backend's bandwidth arm `epocpp-<backend>-bw` (setup `<SETUP>-BW`: `epocpp --io-benchmark -m`). Each arm runs the 6 combinations, each with `--repeats` runs (default 10).
  - **Deck & `--scaling <strong|weak>`**: one template, `share/epocpp/two_stream.deck.in` (installed as `share/lsmio/epocpp/`): the 2D two-stream decks recommended for these benchmarks, filled in with the grid size, step count and the arm's output block (full restart dumps every step, a file per process; no output for the baseline). With `--scaling strong` (default), `local`, `bake` and `small` run the fixed small deck (128x128 cells, 64 particles per cell, `nsteps = 10` / 11 dumps) and `large` the fixed large deck (1024x1024, 128, 11 dumps). With `--scaling weak` (separated flag only; `--scaling=<value>` and non-`epocpp` targets are rejected), each point factors its MPI rank count `tasks = px * py` (`px >= py`, minimizing `px - py`) and scales `nx = 256 * px`, `ny = 256 * py`, `x_max = 5.0e5 * px`, `y_max = 5.0e5 * py`, `nppc = 64`, `nsteps = 4` (5 dumps), holding cell spacing (`5.0e5 / 256`) and per-rank output constant at `384 MiB` particle payload (`~389 MiB` total) per dump (`~1.9 GiB`/rank total). Weak runs archive to `lsmio-archive/epocpp/<scale>-weak`, isolated from strong runs and `--resume`.
  - **Scale points**: `local` and `bake` as above; `small` on 1, 2, 4, 8, 16, 24, 32, 40 and 48 nodes (1 task/node); `large` on 8, 16, 32, 48 and 64 nodes (4 tasks/node).
  - **Walltime**: in strong mode, 12 hours per small-deck point, and 22 hours for the `small` scale's 1-node point (the test scales `local` and `bake` keep 12 hours at 1 node, so their jobs do not queue longer): EPOCpp scales strongly, so 1 node runs about twice as long as 2 nodes and gets about twice the headroom, kept clear of the 24-hour limit of some queues (ARCHER2's `standard` QoS). For the strong large deck 12 hours at 8 and 16 nodes, 16 at 32, 20 at 48 and 36 at 64 (on ARCHER2 the 64-node point, over 24 hours, goes to the `long` QoS). In weak mode, 12 hours on `local`/`bake`/`small` and 22 hours on `large` (avoid `--fast` at 64 nodes on `large`). All defaults assume 10 repeats: `--repeats` does not scale them. `--time` overrides it; `--fast` halves it. A `--time` given by hand applies to every point, the slowest 1-node point too.
  - **`--nodes <list>`**: runs only these node counts of the scale (comma-separated, each one of the scale's; e.g. `run epocpp backends small adios2 --nodes 32` for the baseline and the ADIOS2 arms at 32 nodes), in the scale's order. Their points are archived and resumed like a full run's: `--resume` skips a point whose `<nodes>` archive exists, and without `--resume` a rerun replaces the `<nodes>` directories it archives again, for the arms it runs (the other arms' directories at that node count are kept, so the cost report can then compare an older arm with a newer baseline); use `--no-archive` or `--out-dir` to keep the existing ones. The manifest records the node counts in the scale's order.
  - **Executable**: `<install_prefix>/bin/epocpp`, an EPOCpp built with LSMIO; the plugin arms also need `liblsmio_adios` in `<install_prefix>/lib`.
- `<variants>`: Optional variant specification for `lsmio variants`. Supported formats:
  - **Omitted** or **`default`** / **`base`**: Executes the default baseline configuration (empty variant).
  - **Single variant key**: e.g., `btree`, `mmap`, `no-manoff`, `autotune`.
  - **Comma-separated list**: e.g., `btree,no-manoff,autotune`, executed sequentially in specified order.
  - **Keyword `most`**: Expands to the streamlined canonical sequence of 28 matrix variants (`default` followed by the 27 non-empty core variant keys).
  - **Keyword `all`**: The same 28 variants as `most`; the two keywords are synonyms.
  *(Note: Non-lsmio benchmarks or non-baseline scales reject variant specifications atomically before execution.)*
- `--versioned`: Enables versioned baseline comparison for `lsmio variants`. Benchmarks the active working branch against the golden reference binary (`$SB_BIN/bm_native:main`). Supports execution with or without specific variants (e.g. `lsmiotool run lsmio variants legacy --versioned`). Automatically activates paired delta archiving and dynamically scales walltime allocation based on the variant count.
- `--ssd`: Selects SSD storage class root. Default storage class is HDD. Refused at planning, before anything is submitted, on a site whose `ssd` benchmark root and Lustre pool are both its `hdd` ones (`cirrus`, `dev`), where an ssd run would only repeat the hdd run. `viking2` shares one root for both but stripes `ssd` runs onto its `scratch.flash` pool (`hdd` onto `scratch.disk`), so `--ssd` stays valid there.
- `--setup <name>`: Explicitly overrides the benchmark setup profile.
  - **Syntax rule**: `--setup <name>` must be specified as two separate arguments. Syntax `--setup=value` is strictly rejected.
- `--archive` / `--no-archive`: Archiving control. Each scale point is archived when its job ends:
  - **Defaults**: on for `backends` and `ior` scaling runs, for `variants` with one or more variants (including `most` / `all`), and for `--versioned`. A `variants` run of the baseline alone (no variants, `default` or `base`) is archived only with `--archive`.
  - `--no-archive`: Disables archiving; rejected with `--versioned`.
  - Plain `lsmio`/`lmp` scaling runs (`local`, `bake`, `small`, `large`) reject both options.
  - Specifying both `--archive` and `--no-archive` is rejected as an error.
- `--resume`: Idempotent pre-run resumption (`INV-MULTI-3`):
  - Before running, checks the archive destination for each arm: a variant's node count is skipped when its `outputs-<arm>:run/<nodes>` exists (a bare `:run` folder without that node directory skips nothing), a backend's scale point when its `outputs-<backend>/<nodes>` exists. The baseline only runs while some variant still needs it.
  - A skipped variant is reported as `[RESUME] Skipping variant '<variant>'` (a backend or IOR setup whose every point is archived: `[RESUME] Skipping arm '<arm>'`) before any run root is allocated or job submitted.
  - A `variants` run of the baseline alone and a `--versioned` run without variants are never skipped: they run again.
  - Without `--resume`, an existing variant pair is kept: a node count missing from it is added to it, and a repeat at a node count already there is archived with a numerical suffix (`:run-1`/`:base-1`, ..., `-N`; `INV-MULTI-6`); an existing backend `<nodes>` directory is replaced.
- `--out-dir <dir>` / `--output-dir <dir>` (alias: `--dest <dir>`): Configurable archive destination directory:
  - Specifies the destination root directory where variant outputs are archived. Default: the partitioned path for the run (`<benchmark_root>/lsmio-archive/{backends/<scale>|ior/<scale>|epocpp/<scale>[-weak]|variants|variants-versioned}`; `ior/<scale>` for `run ior`, `epocpp/<scale>` for strong and `epocpp/<scale>-weak` for weak `run epocpp backends`, `variants-versioned` for `--versioned` runs). Plain `lsmio`/`lmp` scaling runs (`local`, `bake`, `small`, `large`) are not archived by `run` and reject this option; `ior` scaling runs archive to `ior/<scale>`. An absolute path is used as given; a path starting with `/lsmio-archive` and any relative path resolve against the benchmark root (`lsmiotool.lib.archive.resolveArchiveDest`).
  - **Syntax rule**: Must be specified as two separate tokens (`--out-dir <path>`); equals syntax (`--out-dir=<path>`) is strictly rejected.
- `--wallhour <hours>` / `--walltime <hours>`: Explicit job walltime limit in hours (clamped to `[1, 48]`). Overrides dynamic walltime scaling calculations (for `ior` scaling runs, the backends formula with one arm per IOR setup). Ignored on PBS sites, whose job templates fix the walltime per arm.
- `--fast`: Fast simulation mode. Reduces computed allocation walltime by half (`// 2`) and caps maximum walltime at 23 hours (instead of 48 hours). Clamps minimum walltime to 1 hour (2 hours for variants). Ensures jobs on ARCHER2 stay within the 24-hour limit for `qos=standard` scheduling. Explicit walltime overrides are honored but capped at 23 hours.
- `-h`, `--help`: Early CLI help dispatch (`INV-MULTI-7`):
  - Intercepts help requests at CLI entry point, displaying comprehensive documentation and exiting with status 0 immediately without touching the filesystem or verifying credentials.

#### Paired Baseline & Variant Execution (`INV-PAIR-1`, `INV-PAIR-2`, `INV-PAIR-3`, `INV-PAIR-7`):
When one or more non-empty variants are specified:
- **Single allocation (`INV-PAIR-1`)**: the baseline and every variant run in one job, one after another, on the same compute nodes. This single-allocation binding removes node-topology variance, cross-allocation hardware drift and fluctuating Lustre contention.
- **Variants walltime** (off Lustre the `2 x R` part is scaled, see Non-Lustre sites): on the Slurm sites, a `variants` job with one or more non-default variants (or a `--versioned` run) asks for `2 + 2 x R` hours, where `R` is the number of runs in the job: the baseline plus each non-default variant, and a `--versioned` run without variants counts as 2 runs. The formula applies to the job of each node count (8 and 32), independent of the node count. The result is clamped to 4-48 hours; with `--fast` it is halved and clamped to 2-23 hours. `--time` overrides it. A baseline-only `variants` run uses the generic Slurm rule, `2 + nodes // 3` hours. PBS sites fix the walltime per arm (see Section 2.6).
- **Symmetrical paired archive naming (`INV-PAIR-2`)**: each variant is archived as twin directories, `outputs-native-<variant>:run` (the variant's output) and `outputs-native-<variant>:base` (the paired baseline output of the same job). Each node count has its own slot: `outputs-native-<variant>:run/<nodes>` and `:base/<nodes>` hold one run's 8- and 32-node results, and a node count missing from an existing pair is added to it. On a collision (the node count is already in the pair), a synchronized `-N` suffix is given to both twins at once (`:run-1` and `:base-1`), per node count.
- **Standalone baseline isolation (`INV-PAIR-3`)**: a run without variants, or with `default` / `base`, archives to the unadorned `outputs-native` (or `outputs-native-N` on a collision), without `:run` or `:base`.
- **Resume (`INV-PAIR-7`)**: `--resume` skips a variant's node count whose `outputs-<arm>:run/<nodes>` archive exists in the destination (see `--resume`).

#### Benchmark Setups:
- **IOR setups**: `BASE` (default), `HDF5`, `HDF5-C`, `COLLECTIVE`, `FSYNC`, `REVERSE`.
- **LSMIO setups**: `NATIVE` (default), `ADIOS`, `PLUGIN`, `ROCKSDB`, `LEVELDB`, `MANAGER`. The backends' `-sync` arms use `ADIOS-SYNC`, `NATIVE-SYNC`, `PLUGIN-SYNC`, `ROCKSDB-SYNC` and `LEVELDB-SYNC` (each adds `--lsmio-always-flush`), which `--setup` does not accept. The `-sync` in these names means `--lsmio-always-flush` (no write batching); it is not the benchmarks' `-e/--sync`, and it forces no `fsync`. Every setup runs its binary with `-m -g`: `-m` runs it under MPI with barriers after the open and after the close of each side (write and read; see the [benchmark guide](../benchmark/README.md#51-phase-timeline)), `-g` installs a SIGSEGV handler. The former `-M` names (`NATIVE-M`, …) and the non-MPI setups were removed; old names are rejected.
- **LMP setups**: `LSMIO` (default), `LSMIO-MMAP`, `FS`.

---

### 2.2 6-Combination Execution Matrix

Each submitted scheduler allocation executes exactly 6 stripe count and block size combinations in an immutable, fixed sequence:
1. `(4, 1M)` - 4 stripes, 1 MiB block size
2. `(4, 64K)` - 4 stripes, 64 KiB block size
3. `(4, 8M)` - 4 stripes, 8 MiB block size
4. `(16, 1M)` - 16 stripes, 1 MiB block size
5. `(16, 64K)` - 16 stripes, 64 KiB block size
6. `(16, 8M)` - 16 stripes, 8 MiB block size

The block size is also the size of one record, and the payload per rank and iteration is the same at every block size:

| Block size | `run lsmio`: record x key count | `run ior`: record x segments |
| :--- | :--- | :--- |
| `64K` | 64 KiB x 32768 = 2 GiB | 64 KiB x 16384 = 1 GiB |
| `1M` | 1 MiB x 2048 = 2 GiB | 1 MiB x 1024 = 1 GiB |
| `8M` | 8 MiB x 256 = 2 GiB | 8 MiB x 128 = 1 GiB |

`run lsmio` passes the block size as `--lsmio-bs`, `--lsmio-ts` and `--record-size`. An LSMIO record is a key and its value: the benchmark gives each value the bytes its key leaves of the record (a 16-byte key leaves 65520 bytes of a 64 KiB record), so every record is exactly one block, and the bandwidth it reports is `--record-size` x `--key-count`. A value of the full block size would make a record a few bytes over a block, and the native store, which flushes its write buffer before the record that would overflow it, would write one record fewer per table: with 8 MiB records, 3 instead of 4 per 32 MiB buffer (`wbuf-32m`) and 15 instead of 16 per 128 MiB buffer (the default). Before `--record-size` existed, `run lsmio` set no size and every block size ran with the benchmark's default 65535-byte values (2 GiB, 256 MiB and 64 MiB per rank with the key counts of that time), so LSMIO results from before then are not comparable with later ones at any block size.

On Lustre parallel filesystems, directories are explicitly configured using `lfs setstripe -c <stripes> -S <blocksize>` prior to executing each combination. Output and intermediate files are placed under isolated combination directories (`data/c<stripe>/b<block>/`).

---

### 2.3 Combination-Private Rank Claims, Logs, and Results

To guarantee isolation across ranks and execution combinations without state leakage:
- **Exclusive Rank Claims**: Each participating rank acquires an exclusive permanent claim lock file at `ranks/<global-rank>/<combination>/claim.lock` containing identity metadata (`run_id`, `point_id`, `rank`, `combination`). A collision on the same rank and combination has exactly one winner; claiming the same rank across different planned combinations is valid. Claims are permanent and never released.
- **Combination-Private Logs**: Rank execution logs are bound privately at `logs/<combination>/rank_<global-rank>.log`.
- **Combination-Private Results**: Terminal rank results are recorded at `ranks/<global-rank>/<combination>/result.json`, while combination controller results are stored at `combinations/<combination>/controller-result.json`.

---

### 2.4 Scale Points and Allocation Shapes

| Scale | Task Counts | Tasks Per Node (ppn) | Node Counts |
|:---|:---|:---|:---|
| `local` | `[1]` | 1 | 1 |
| `bake` | `[1, 2, 4, 8]` | 1 | 1, 2, 4, 8 |
| `small` | `[1, 2, 4, 8, 16, 24, 32, 40, 48]` | 1 | 1, 2, 4, 8, 16, 24, 32, 40, 48 |
| `large` | `[4, 8, 16, 32, 64, 128, 192, 256]` | 4 | 1, 2, 4, 8, 16, 32, 48, 64 |

---

### 2.5 LAMMPS (LMP) Upstream Assets, Task Tuning, Shared Argv & Large Scale Gate

LMP benchmark runs adhere strictly to upstream asset naming, tuning parameters, and argument structure:
- **Required Upstream Asset Files**:
  - `in.reaxc.hns` (input script)
  - `data.hns-equil` (initial molecular topology)
  - `ffield.reax.hns` (ReaxFF force field parameters)
  These assets are verified and staged from `share/lsmio/lmp-reaxff/` (installed) or `tools/lsmiotool/share/lmp-reaxff/` (source) without renamed aliases. SHA-256 hashes are verified during preflight and re-validated at combination staging.
- **Immutable Task Tuning**:
  Tuning parameters are derived exclusively from the immutable plan (`lmp_task_tuning`):

| Task Count | Replication Factor (`-v x/y/z`) | Buffer Size (`-lsmio-buf-size-mb`) |
|:---|:---|:---|
| 1 | 4 | 32 |
| 2 | 5 | 32 |
| 4 | 6 | 64 |
| 8 | 8 | 128 |
| 16 | 10 | 256 |
| 24 | 12 | 512 |
| 32 | 14 | 1024 |
| 40 | 15 | 1024 |
| 48 | 16 | 1024 |

- **Exact Shared Invocation Argv**:
  `lmp -in in.reaxc.hns -v x <REP> -v y <REP> -v z <REP>` followed by:
  - `LSMIO` setup: `-lsmio-buf-size-mb <BUF>`
  - `LSMIO-MMAP` setup: `-lsmio-mmap -lsmio-buf-size-mb <BUF>`
  - `FS` setup: `-lsmio-fallback`
  No Kokkos or dump flags are generated.
- **Atomic `lmp large` Gate**:
  `lmp large` is unsupported and is rejected atomically before run ID allocation, correlation token generation, capability probing, directory creation, filesystem mutation, or scheduler interaction.

---

### 2.6 Environment Profiles: Configured vs Certified

Environment configurations are loaded from `RUN_PROFILES` in `etc/environments.json`.
- **Supported profiles**:
  - `viking`: Slurm scheduler (`srun` launcher, `END,FAIL` mail, computed walltime)
  - `viking2`: Slurm scheduler (`srun --mpi=pmix` launcher, `END,FAIL` mail, pool configuration); the profile's optional `srun_mpi` key sets `--mpi` because its Open MPI 5 module sets `SLURM_MPI_TYPE=none`, which leaves ranks without PMIx
  - `archer2`: Slurm scheduler (`srun` launcher, `standard` partition/QoS)
  - `cirrus`: Slurm scheduler (`srun` launcher, `standard` partition/QoS, `"exclusive": true` because Cirrus rejects node-count jobs without `--exclusive`); benchmark roots and install prefix on `/epccfs/e281/e281/<user>` (VAST, not Lustre: the profile sets `"lustre": false`). Detected from the `cirrus` group word (e.g. `cirrus-ex-login`) or a `cirrus` hostname, or `LSMIO_ENV=CIRRUS`; a `cirrus` hostname wins over an `archer2` group (hostnames are checked before groups), and an `archer2` group wins over a `cirrus` group on a hostname that names neither
    - Which Cirrus results to use: only the sentinel stripe-1 combinations (`c1_b1M`, `c1_b64K`, `c1_b8M`) are run, and their results are the ones to use; a stripe count has no effect off Lustre. A Cirrus run tree has data directories for those three only (`data/c1/b1M`, `data/c1/b64K`, `data/c1/b8M`). `hdd` and `ssd` are the same directory on Cirrus (`/epccfs`, VAST over NFS, the only target writable from compute nodes; checked 2026-12-07 on login and compute nodes), so `--ssd` is refused there (see `--ssd`). No Lustre or stripe comparison comes from Cirrus; run those on ARCHER2.
  - `isambard`: PBS scheduler (`aprun` launcher, `abe` mail, fixed 6-hour walltime per run: a job running several arms, e.g. `backends`, `run ior` setups or a baseline with its variants, gets 6 hours per arm, capped at 48 hours. The job is sized for every arm of the request, also when `--resume` skips some)
  - `dev`: Fake scheduler & launcher (test-only profile)
- **Non-Lustre sites**: the optional profile key `lustre` (absent means `true`) set to `false` marks benchmark roots that are not Lustre. Runs then skip `lfs setstripe` and plan only the sentinel stripe-1 combinations (`c1_b1M`, `c1_b64K`, `c1_b8M`), since a stripe count has no effect. Every computed Slurm walltime (the formulas in this README) is sized for the 6 combinations, so off Lustre its per-run part is scaled to the 3 planned ones and rounded up: the `2 +` base hours stay, the rest is halved (the epocpp table hours are halved whole), before `--fast` and the clamps; `--time` is not scaled; the manifest's `site` records `"lustre": false` (the key is written only when false).
- **Certification status**: All production profiles are in `configured` state (pending opt-in live site certification). No external live certification is claimed.
- **Slurm Credentials**: Slurm profiles (`viking`, `viking2`, `archer2`, `cirrus`) require valid `SB_ACCOUNT` and `SB_EMAIL` in the environment (`os.environ`), validated prior to run mutation. PBS (`isambard`) and DEV (`dev`) do not require or render Slurm credentials. Credentials are not stored in the immutable `manifest.json`.

---

### 2.7 Executable, Worker, and Capability Preflight Checks

Before allocating a run root or interacting with the scheduler:
- Benchmark executable and private worker are verified as regular readable/executable non-symlink files.
- Capability checks:
  - `ior`: Capability probed and verified via exact output inspection.
  - `lsmio`: Executables remain `configured` (unverified) because bare `-v` is not supported.
  - `lmp`: Verified via `-h` help inspection for `-lsmio-buf-size-mb` and setup flags (`-lsmio-mmap`, `-lsmio-fallback`).
  - LMP assets: Verified for existence, non-symlink status, and SHA-256 integrity.
- Failed preflight immediately halts execution without mutating the filesystem or falling back to PATH/CWD searching.

---

### 2.8 Scheduler Resource Directives & Policies

#### PBS Directives (Isambard Profile):
- Fixed walltime directive: `#PBS -l walltime=06:00:00` per run (`12:00:00`, `18:00:00`, ... up to `48:00:00` for a job running several arms); `--time` is ignored
- Typed mail mode directive: `#PBS -m abe` (abort, begin, end)
- Queue directive: `#PBS -q arm`
- Small / Bake / Local scale chunk directive: `#PBS -l select=<nodes>:ncpus=1:mpiprocs=1:mem=32GB` plus memory limits `#PBS -l pmem=8G` and `#PBS -l pvmem=8G`
- Large scale chunk directive: `#PBS -l select=<nodes>:ncpus=4:mpiprocs=4:mem=32GB` (without `pmem`/`pvmem`)
- Directives use node count per select chunk.
- No Slurm `#SBATCH` directives, accounts, or email credentials are required or rendered for PBS jobs.

#### Slurm Directives (Viking, Viking2, Archer2, Cirrus Profiles):
- Computed walltime directive: `#SBATCH --time=...` (scaled with task count)
- Typed mail mode directive: `#SBATCH --mail-type=END,FAIL`
- Task distribution directive: `#SBATCH --distribution=cyclic:cyclic`
- Viking / Viking2 memory directive: `#SBATCH --mem=16gb`
- Archer2 partition & QoS directives: `#SBATCH -p standard`, dynamic `#SBATCH --qos=standard` (walltime $\le 24\text{h}$) or `#SBATCH --qos=long` (walltime $> 24\text{h}$, up to $96\text{h}$, $\le 64$ nodes, 16 queued job limit) (no memory directive).
- Archer2 `/work` filesystem & symlink rules: On ARCHER2, compute nodes cannot mount `/home`. Binaries install to `$ARCHER2_WORK_ROOT/usr` (via the `~/src/usr -> /work/...` symlink). When the worker the job script will exec lives under `/home` (or any `BM_HOME_PREFIXES` entry; a prefix also matches through its resolved real path, so a `/home` that is a symlink is covered), `lsmiotool run` mirrors the worker tree (the Python package, the profile file and the assets) to `$ARCHER2_WORK_ROOT/tools/lsmiotool` (using `rsync -a --delete`, `lib/relocate.py`) and the job script runs the relocated worker, to guarantee compute node accessibility.
- Cirrus partition, QoS & memory directives: `#SBATCH --partition=standard`, dynamic `#SBATCH --qos=standard` (walltime $\le 24\text{h}$) or `#SBATCH --qos=long` (walltime $> 24\text{h}$), and `#SBATCH --mem=0` (whole-node memory: Cirrus enforces `DefMemPerCPU=MaxMemPerCPU=2586` MB and rejects explicit `--mem=<size>`, which OOM-kills `adios2` under `small`'s `--cpus-per-task=1`). Because `#SBATCH --mem=0` causes Slurm to raise `SLURM_CPUS_PER_TASK` while `small`'s `#SBATCH --cpus-per-task=1` sets `SLURM_TRES_PER_TASK=cpu=1`, the launcher passes `--cpus-per-task=1` explicitly to `srun` for `ppn=1` when `memory` is `"0"`.
- Cirrus whole-node directive: `#SBATCH --exclusive`, right after `#SBATCH --nodes=<n>`. Cirrus rejects a job that gives `--nodes` without `--exclusive` ("Nodes specified but the --exclusive flag is not specifed"); exclusive nodes are also what benchmarking needs, since no other job shares them. It comes from the optional site-profile key `exclusive` (a boolean, default `false`; `true` is only valid for Slurm sites and is set only in the `cirrus` profile), which the manifest's `site` records only when true, so `--resume` keeps it and older manifests load as `false`. Before this key, Cirrus runs had to be started with `SBATCH_EXCLUSIVE=exclusive` in the environment (sbatch's environment form of `--exclusive`); that is no longer needed.
- Cirrus `/epccfs` rules: compute nodes cannot read `/home` either. Binaries install to `$CIRRUS_WORK_ROOT/usr` (default `/epccfs/e281/e281/$USER`), and the worker tree is relocated to `$CIRRUS_WORK_ROOT/tools/lsmiotool` as on ARCHER2. Cirrus's `/home` is a symlink (`/home -> /mnt/cephfs/ceph01/site-home/home`), so the worker path lsmiotool computes is the resolved one; the `/home` prefix also matches through its real path, so `BM_HOME_PREFIXES` is no longer needed for it. The modules start with `craype-network-ofi` because `PrgEnv-gnu` loads `cray-mpich`, which needs it after `module purge`.
- Standard directives for job name, ntasks, nodes, ntasks-per-node, output, error, account, and mail-user.

---

### 2.9 Decimal-Only Slurm Job IDs & Full Qualified PBS Handle Preservation

- **Slurm Handle Contract**: `sbatch --parsable` submit output is validated against regex `^[0-9]+$`. The single parsed decimal string is retained verbatim as `JobHandle.job_id`. Cluster-qualified output strings (e.g. `123;cluster`) are strictly rejected as unverified.
- **PBS Handle Contract**: PBS job IDs match regex `^[0-9]+(?:\.[A-Za-z0-9._-]+)?$`. The full qualified handle, including server suffix (e.g. `123456.isambard-pbs`), is preserved verbatim across queries, evidence, cancellation, and reporting.
- **Exact Query & Accounting Commands**:
  - Slurm active query: `squeue --noheader --jobs=<id> --format=%i|%T`
  - Slurm terminal accounting: `sacct --noheader --parsable2 --jobs=<id> --format=JobIDRaw,JobName,State,ExitCode`
  - Slurm cancel: `scancel <id>`
  - PBS active query: `qstat -F json <id>`
  - PBS terminal query: `qstat -F json -x <id>`
  - PBS cancel: `qdel <id>`

---

### 2.10 Finite Timeouts, Real Polling, and Fail-Closed Error Handling

- **Finite Command Timeouts**: Every scheduler interaction (submit, active query, accounting, cancel, recovery) uses a positive finite timeout derived from profile `grace_seconds` (default: 120s).
- **Monotonic Cancellation Deadline**: Cancellation and confirmation queries share a single monotonic deadline bounded by remaining grace time.
- **Real Foreground Polling**: Normal foreground execution polls the scheduler at 8-second intervals using real sleep (`time.sleep`).
- **Fail-Closed Error Handling**: Query failure, nonzero return code, unparseable payload, or command timeout immediately transitions execution to `INDETERMINATE` (fail closed; no 3-unknown retry loop, no fabricated terminal success, and no later points submitted).

---

### 2.11 Correlation Tokens, Pre-Spawn Dispatch Protocol & Handle Recovery

- **Correlation Token**: A 24-character fixed-width (`3-2-3-4-8`) identifier `<tgt>-<scale><mode>-<hdd|ssd>-n<NNN>-<8hex>` (target `ior`/`lmp`/`lsm`/`epo`, scale `o`/`b`/`s`/`l`/`v`/`c`, mode `s` standard/strong, `w` weak, `h` shift, `v` versioned, `c` custom `--nodes`, storage `hdd`/`ssd`, 3-digit zero-padded node count `n001`–`n999`, and 8 lowercase hex characters; e.g. `epo-sw-ssd-n048-a4a9e095`) generated per scale point plan and transported exclusively as the scheduler job name. Legacy 27-character tokens matching `^lm-[0-9a-f]{24}$` remain accepted for existing manifests.
- **4-Step Dispatch Protocol**:
  1. `submission_requested`: Written to point evidence before scheduler command argv preparation.
  2. `submission_dispatched`: Written immediately before spawning the scheduler process (contains exact planned argv, correlation token, and script/point correlation).
  3. `sbatch` / `qsub` process execution.
  4. `submission_recorded`: Persisted upon verifying the returned handle.
- **Accepted-Submit Handle Recovery**: If the running orchestrator is interrupted (SIGINT or SIGTERM) after `submission_dispatched` and before the job handle is persisted, that same process queries the scheduler using the correlation token:
  - Slurm recovery: `squeue --noheader --name=<token> --format=%i|%j|%T` and `sacct --noheader --parsable2 --name=<token> --starttime=<manifest_utc> --format=JobIDRaw,JobName,State,ExitCode`
  - PBS recovery: `qstat -u <user> -F json` filtered by exact `Job_Name`.
  - Exactly 1 candidate job: Recovered and adopted without resubmission.
  - 0 or >1 candidate jobs: Marked `INDETERMINATE` without blind resubmission.
- **No re-entry after a crash**: if the orchestrator process itself dies (a crash, `kill -9`), nothing re-enters the run. The job it submitted still finishes; `lsmiotool archive ... --source <run root>` then archives the points that finished, and a new `run ... --resume` (for `variants`, `backends` and `ior` runs, the ones that have `--resume`) picks up what is still missing.

---

### 2.12 Run Root Allocation, Collision Refusal & Control Lock

- **Run Root Directory**: `<benchmark-root>/runs/<run-id>`
- **Collision Refusal**: `ArtifactStore.allocateRun(plan)` unconditionally performs exclusive directory creation (`os.mkdir` / `O_EXCL`). If the run root directory already exists, execution fails immediately with a nonzero return code before point preparation, scripts, or scheduler calls. Normal runs never adopt existing run roots.
- **Control Lock**: `control/lock` is an exclusive advisory lock (`fcntl.flock`) preventing concurrent orchestrators on the same run root.
- **Isolated Directory Layout**:
  - `manifest.json`: Canonical, immutable write-once run plan.
  - `control/lock`: Exclusive advisory lock file.
  - `control/events/<writer>/<sequence>.json`: High-level lifecycle events.
  - `scheduler/submission*.json` & `scheduler/observations/<writer>/<sequence>.json`: Point-private scheduler submissions and observations.
  - `worker/events/<sequence>.json`: Controller allocation execution records.
  - `combinations/<combination>/controller-result.json`: Combination execution results.
  - `ranks/<global-rank>/<combination>/claim.lock`: Exclusive permanent rank claim lock.
  - `ranks/<global-rank>/<combination>/result.json`: LSMIO rank worker results.
  - `logs/<combination>/rank_<global-rank>.log`: Rank stdout and stderr logs.
  - `data/c<stripe>/b<block>/`: Stripe/block combination data directories.
- **Disjoint Writer Ownership**: CONTROL, CONTROLLER, and RANK writers create only their owned evidence. External schedulers never write to the filesystem directly.
- **Authoritative State Precedence**:
  1. Specific independent execution failure (`FAILED`) outranks generic success.
  2. Confirmed requested cancellation (`CANCELLED`).
  3. Whole run success requires complete evidence across all points and combinations AND a durable `WHOLE_RUN_SUCCEEDED` control event (`SUCCEEDED`).
  4. Interruption recorded before the success marker permanently holds overall state at `INTERRUPTED` even if the final point succeeded.
  5. Conflicting handles, corrupt/missing evidence, unconfirmed cancellation, or missing terminal accounting yields `INDETERMINATE`.
  6. Stale active observations cannot regress terminal facts.

---

### 2.13 Signal Coordination & Interruption-First Durability

- SIGINT latches and exits with status code `130`.
- SIGTERM latches and exits with status code `143`.
- **Interruption-First Durability**: Upon receiving a signal, new submissions are immediately blocked, an interruption event is durably appended to the control stream before any cancellation command, the active job is cancelled via `scancel` / `qdel`, and cancellation is confirmed via bounded polling (poll interval: 8s, grace period: 120s).

---

### 2.14 Printed Identifiers and Paths

At startup and completion, `lsmiotool run` prints standardized identity lines to stdout:
- `Run ID: <run-id>`: Unique run identifier (e.g. `Run ID: run-20260821-120000-abcdef123456`)
- `Run Root: <path>`: Absolute path to the isolated run root directory
- `Point <point-id> Correlation Token: <token>`: Point token (e.g. `Point 00-tasks-1 Correlation Token: lm-abcdef0123456789abcdef01`)
- `Point <point-id> Job ID: <exact-id>`: Exact scheduler job handle (e.g. `Point 00-tasks-1 Job ID: 12345` or `Point 00-tasks-1 Job ID: 123456.isambard-pbs`)
- `Final State: <STATE>`: Final reconciled state (`SUCCEEDED`, `FAILED`, `INTERRUPTED`, `CANCELLED`, `INDETERMINATE`)
- `Exit Code: <n>`: Exit code (`0`, `1`, `130`, `143`)

Pre-plan validation errors print concise diagnostic messages to stderr only, without emitting fake identity lines on stdout.

---

### 2.15 Installed Layout vs Source Layout

The runtime paths are explicitly constructed without cross-fallback or directory searching:
- **Installed Layout**:
  - Public CLI: `<prefix>/bin/lsmiotool`
  - Private Worker: `<prefix>/libexec/lsmio/lsmiotool-worker`
  - Python Package: `<prefix>/share/lsmio/python/`
  - Profiles: `<prefix>/share/lsmio/etc/environments.json`
  - Version: `<prefix>/share/lsmio/VERSION`
  - LAMMPS ReaxFF Assets: `<prefix>/share/lsmio/lmp-reaxff/`
- **Source Layout**:
  - Public CLI: `tools/lsmiotool/lsmiotool`
  - Private Worker: `tools/lsmiotool/lsmiotool-worker`
  - Python Package: `tools/lsmiotool/`
  - Profiles: `tools/lsmiotool/etc/environments.json`
  - Version: `VERSION`
  - Assets: `tools/lsmiotool/share/lmp-reaxff/`

---

## 3. Benchmark Run Parsing & Reporting (`lsmiotool parse`)

`lsmiotool parse` extracts performance metrics from modern benchmark run artifacts, formats an ASCII summary table for the console, and generates Stage 1 intermediate and Stage 2 master CSV or JSON reports.

### 3.1 CLI Syntax and Usage

```bash
lsmiotool parse <target> [--output-dir <dir>] [--format <csv|json>]
lsmiotool parse lsmio backends <scale> [--output-dir <dir>] [--format <csv|json>]
lsmiotool parse ior <local|bake|small|large> [--output-dir <dir>]
lsmiotool parse epocpp backends <local|bake|small|large> [--scaling <strong|weak>] [--output-dir <dir>]
```

#### Arguments & Target Resolution:
- `<target>`: The benchmark target to parse. Supported target types:
  - **Run root directory**: Explicit path to an isolated run root directory (e.g., `<benchmark_root>/runs/<run_id>`). `parse` reads run roots strictly read-only: the internal `RunRootResolver` requires an explicit path to a directory with a reconciled `manifest.json` and succeeded evidence (it guesses no date or benchmark from a path), state reconciliation is enforced, and metrics are summed with `math.fsum`.
  - **Manifest file**: Explicit path to a run manifest file (e.g., `<benchmark_root>/runs/<run_id>/manifest.json`).
  - **IOR or LSMIO outputs directory**: A directory of rank logs (`<nodes>/<date>/out-*`), or a parent holding `outputs-*` ones. An IOR outputs directory gets `ior-report.csv`; LMP outputs directories are not parsed (only LMP run roots are). It is recognised by name (`outputs-ior[-<setup>]`) or by the IOR banner (`IOR-... MPI Coordinated Test of Parallel I/O`) on the first line of any of its rank logs, whatever it is named. Every other directory gets the LSMIO reports. One benchmark per directory.
  - **Benchmark name**: Short name (`ior`, `lsmio`, `lmp`). Scans candidate benchmark directories (e.g., `~/scratch/benchmark/<name>/runs/`) and infers the latest succeeded run directory containing a valid `manifest.json`.
- `backends`: Positional mode token for `lsmio` selecting Multi-Backend Intra-Allocation Scaling report extraction (`lsmiotool parse lsmio backends <scale>`).
  - `<scale>`: Scaling target (`local`, `bake`, `small`, `large`).
  - Automatically parses all backend output directories under the Approach 2 partitioned directory `<archive>/backends/<scale>/outputs-<backend>/`, generating Stage 1 (`agg-*`) and Stage 2 (`lsm-report.csv` / `lsm-report.json`) reports for each backend. IOR outputs (`outputs-ior[-<setup>]`) are never parsed here, even when moved into that folder: `parse ior <scale>` regenerates the `ior-report.csv` of every IOR setup `run ior <scale>` archived to `<archive>/ior/<scale>/outputs-*` (or `--output-dir`).

- `epocpp backends <scale>`: the archive of `run epocpp backends <scale>`, `<benchmark_root>/lsmio-archive/epocpp/<scale>` (or `epocpp/<scale>-weak` with `--scaling weak`, or `--output-dir`). Every `outputs-epocpp-*` there gets its `epocpp-report.csv`, and the scale its `epocpp-cost.csv` (see "EPOCpp Reports" below); other `outputs-*` are not read. CSV only.
- `parse <run root>` of an epocpp arm (`runs/<run id>`): its succeeded points are exported as the archive holds them to `<output dir>/outputs-<arm>/<nodes>` (default: the current directory) and their reports written there, before or without archiving. Parsing every arm root of a run into one `--output-dir` also gives the cost report.

#### Options:
- `--output-dir <dir>`: Destination directory for generated report files. Defaults to current working directory (`os.getcwd()`).
- `--format <format>`: Output report format (`csv` or `json`). Defaults to `csv`.

#### EPOCpp Reports (`lsmiotool.lib.epocppreport`):
- **Archive layout**: `<benchmark_root>/lsmio-archive/epocpp/<scale>/outputs-<arm>/<nodes>/<date>/out-<arm>-<rf>-<bs>-<date>-<host>-r<NN>.txt`, one EPOCpp output per run (`--repeats` per combination), plus `<nodes>/input.deck`, the deck those runs read. Each output ends with the worker's `lsmiotool: data bytes = <n> allocated = <n> files = <n>` line, counted after the run exited.
- **`outputs-<arm>/epocpp-report.csv`**: `N,Stripes,BlockSize,Metric,Best,Mean,Worst,Runs,PayloadBytes,DataBytes,DataCheck,Effective,StallFactor,EffectiveMean,EffectiveWorst` (11-column reports before `Effective`/`StallFactor` and 13-column reports before `EffectiveMean`/`EffectiveWorst` are still read; `parse epocpp backends <scale>` rewrites them).
  - Wall-time arms (`epocpp-baseline`, `epocpp-<backend>`): a `runtime` row; `Best` is the `Min()` of EPOCpp's `Runtime` over the runs (seconds), `Mean` their mean, `Worst` their `Max()`.
  - Bandwidth arms (`epocpp-<backend>-bw`): `write` and `read` rows from lsmio::Benchmark's summaries; `Best` is the `Max()` of the runs' max MiB/s (the fastest single dump), `Mean` the `Max()` of their mean MiB/s, `Worst` the `Min()` of their min MiB/s. `Effective` is the `Max()` over the runs of a run's whole rate: its dumps' MiB over their total time, from the per-dump `iwrite`/`iread` rows; it is the rate a run's wall time reflects (exactly for an `epocpp` whose `Runtime` covers every dump, from 2026-10-20; before, `Runtime` left out the first dump). `EffectiveMean` is the arithmetic mean over the runs of those whole-run rates, `EffectiveWorst` is their `Min()`, and `StallFactor` is `Best / Effective`: near 1 when the dumps take alike, large when some dumps stall, which is when the wall-time arms and `Best` disagree; `Best` and `Effective` may come from different runs. All four columns are empty for a wall-time arm, and for a run whose per-dump rows don't match its summary's iteration count. `Effective`, `EffectiveMean`, `EffectiveWorst` (and so `StallFactor`) cover only the runs with a matching per-dump rate, while `Mean`, `Worst` and `Runs` cover every run; when some but not all runs have a rate, the report generation warns, naming the row, e.g. "Effective, EffectiveMean and EffectiveWorst use 1 of 2 runs (per-dump rows missing or mismatched in the others)".
  - `PayloadBytes`: what the runs must have written (a bandwidth arm's write summary; for a wall-time arm a lower bound from `input.deck`: every particle's positions, momenta and id in every dump). `DataBytes`: the fewest bytes a run left on disk (the most, for the baseline). `DataCheck`: `ok` when every run covers the payload (the baseline: no run left anything), `short` (the baseline: `unexpected`) when one did not, `unknown` when a run has no count.
- **`outputs-<arm>/epocpp-phase-report.csv`**: the phase report of an EPOC++ `--io-benchmark` run, from the `Phases: <name>` blocks of its logs.
  - **When it is written**: with every `epocpp-report.csv` write (the `run` archive step, every `parse` form, `compare`'s on-demand build), rebuilt whole from the arm's archive. It exists only when some log holds a `phase,<write|read>,...` row in a `Phases:` block, and an earlier file is removed when none does; in practice that means bandwidth arms from the EPOC++ build that prints the block (`ad1cdaf`) on. Wall-time arms and older logs give no file. `epocpp-report.csv` and `epocpp-cost.csv` are unchanged by it.
  - **46 columns**: `nodes`, `stripe`, `block`, `repeat` (the node count, the stripe count `rf`, the block size `bs` and the repeat number `r<NN>` as an integer), `prefix`, `iteration`, `side`, `bytes`; then the 14 point columns, the ten window columns `<window>_us` and their ten rates `<window>_mibs`, exactly those of [`lsm-phase-report.csv`](#lsm-phase-reportcsv) in the same order; then `legacy_row_us`, `legacy_window`, `legacy_check`, `source_log` (the log's path relative to the arm directory, `<nodes>/<date>/<file>`).
  - **Rows**: one per run log (EPOC++ prints from rank 0, so a log is one run: no aggregation over repeats), `Phases:` block, iteration and side. Order: node count, then combination (the run order), date directory, file name; inside a log, blocks in log order, iteration, write before read.
  - **Points and windows**: as in `lsm-phase-report.csv`, `legacy_us` included (after_close max - after_open max).
  - **Legacy cross-check**: as in `lsm-phase-report.csv`, `legacy_check` compares `legacy_us` with the duration implied by the log's `iwrite,` or `iread,` row (`legacy_row_us`), with the same tolerance: EPOC++ times that row as `bm_base` does, from the exit of the barrier after the open to the exit of the one after the close. The check runs under `-m` (the `Synchronisation:` line starts with `-m`), where `legacy_window` is `legacy`; without `-m`, or when the log has no `Synchronisation:` line, `legacy_window` is empty and `legacy_check` is `n/a`, since each rank then times its own window from its own open. One warning per log names a `mismatch`.
  - **`Phases-WRITE:` and `Phases-READ:`**: EPOC++'s older per-dump blocks also have rows that start with `phase,` (or `readphase,`); they are ignored without a warning, as is any log without a `Phases:` block.
  - **Without `-m`**: as in `lsm-phase-report.csv`, the ranks' time origins are not synchronised, so only the span windows (`open_done`, `close_done`, `run_done`, `full`) and `legacy` compare across ranks (`legacy` exactly on the write side, whose after-open is every rank's origin, approximately on the read side); the cross-check does not run.
- **`epocpp-cost.csv`** (the scale's archive directory): `N,Stripes,BlockSize,Backend,BestRuntime,BaselineBestRuntime,IOCost`; a backend's I/O cost is the `Min()` of its `Runtime` minus the `Min()` of the no-output baseline's.

---

### 3.2 Report Schemas

`lsmiotool parse` generates structured performance reports in these schemas:

#### Stage 1 Intermediate CSV Report (LSMIO Only):
- File pattern: `agg-<stripe_count>-<stripe_size>-report.csv` (e.g., `agg-16-8M-report.csv`, `agg-4-64K-report.csv`).
- Schema (9 columns):
  ```csv
  access,bw(MiB/s),Latency(ms),block(KiB),xfer(KiB),iter,max(MiB/s),min(MiB/s),mean(MiB/s)
  ```

#### Stage 2 Master Reports:
- **IOR Master Report** (`ior-report.csv` / `ior-report.json`):
  Schema (30 columns):
  ```csv
  NodeCount,StripeCount,BlockSize,Operation,Max(MiB),Min(MiB),Mean(MiB),StdDev,Max(OPs),Min(OPs),Mean(OPs),StdDev,Mean(s),Stonewall(s),Stonewall(MiB),Test#,#Tasks,tPN,reps,fPP,reord,reordoff,reordrand,seed,segcnt,blksiz,xsize,aggs(MiB),API,RefNum
  ```
- **LSMIO Master Report** (`lsm-report.csv` / `lsm-report.json`):
  Schema (12 columns):
  ```csv
  NodeCount,StripeCount,BlockSize,Operation,bw,latency,block_kib,xfer_kib,iter,max_iter_bw,min_iter_bw,mean_iter_bw
  ```
- **LAMMPS Master Report** (`lmp-report.csv` / `lmp-report.json`):
  Schema (4 columns):
  ```csv
  NodeCount,StripeCount,BlockSize,throughput
  ```

#### `lsm-phase-report.csv`
Next to every `lsm-report.csv` it writes, the LSMIO report generator also writes `lsm-phase-report.csv`: the derived windows of the benchmarks' phase timeline (see the [benchmark guide](../benchmark/README.md#51-phase-timeline)). Both LSMIO generators write it (the run-root parser, and the bmtool-layout aggregator that `run`'s archive step, `archive`, `parse <archive_dir>` and `parse lsmio backends` use), into the directory where `lsm-report.csv` goes. `agg-*-report.csv`, `lsm-report.csv` and `lsm-report.json` are unchanged by it.

- **When it is written**: only when some rank log of the run holds `phase,` rows. Only 22-field `phase,` rows are read; a row of any other shape (the 9-field rows of older binaries included) is skipped with a "malformed phase row skipped" warning, so a run or archive of old logs gets no `lsm-phase-report.csv`. A regeneration that finds no phase rows leaves an earlier `lsm-phase-report.csv` in place, as it does an earlier `lsm-report.csv` and the `lsm-report.csv` rows that come from older `agg-*` files.
- **Sets**: one set of rank logs per (nodes, stripe, block) for which an `agg-<stripe>-<block>-report.csv` is written. The rows of a set come from its *source log*, the first log of the set that holds `phase,` rows; logs without rows are ignored, and when another log of the set holds different rows, one warning names both files and the source log's values stay. A missing rank log is skipped. The report carries no arm column: like `lsm-report.csv`, it belongs to the directory that names the arm. In a bmtool directory that holds stale `agg-*` files (from an earlier run or another scale), `lsm-report.csv` can list (nodes, stripe, block) rows that the phase report lacks, because the phase report covers only the sets of this run.
- **Rank logs**: the campaign's rank logs, which carry no launcher prefix (inferred from how the existing parsers read them, not checked on a cluster). The `output.log` files of the `benchmarkMPI/*` ctest entries carry the `-tag-output` prefix on every line when the launcher is `mpirun`, so their phase rows would not be recognised if such a file were fed to the generators.
- **Row key and order**: one row per (`nodes`, `stripe`, `block`, `prefix`, `iteration`, `side`). Rows are ordered by nodes, stripe and block size (numbers by value), then by `Phases:` block in log order, iteration, write before read.
- **53 columns**: `nodes`, `stripe`, `block`, `prefix`, `iteration`, `side`, `bytes`; then the 14 point columns `<point>_max_us` and `<point>_min_us` for the seven points `before_open`, `open_done`, `after_open`, `before_close`, `close_done`, `after_close`, `after_delete` (offsets in microseconds from the write side's after-open barrier exit, so earlier points are negative; MAX and MIN over ranks, as the row prints them); then the ten windows in microseconds `full_us`, `open_us`, `open_done_us`, `data_us`, `close_us`, `close_done_us`, `delete_us`, `legacy_us`, `run_us`, `run_done_us`, their ten rates `full_mibs` to `run_done_mibs` (`bytes / us / 1.024 / 1.024`, two decimals, empty for a window of 0 or less); then `legacy_row_us`, `legacy_check`, the log's header values `rank_shift`, `rank_shift_nodes`, `rank_shift_self_ranks`, `rank_shift_same_host_ranks`, `per_rank_path`, `rocksdb_version`, `leveldb_version`, `rank_shift_delay_s`, `global_flush` (the shift detail columns are empty unless `rank_shift` is not `0`), and last `source_log` (the source log's path relative to the source root). There is no `gap_us`.
- **Windows**: each is the maximum over ranks of that window on one rank. The four span windows come from the row's span fields (each rank's own two time points, MAX over ranks) and end at the rank's own finish: `full` = the full span (open to own delete), `open_done` = the open span, `close_done` = the close span, `run_done` = the run span (open to own close). The others are differences of two all-ranks points (a MAX and a MIN, or two MAX values), so they are exact up to the barrier-exit skew: `open` = after_open max - before_open min, `data` = before_close max - after_open min, `close` = after_close max - before_close min, `delete` = after_delete max - after_close min (it includes the failure reduction and the legacy recording that run between), `legacy` = after_close max - after_open max (the legacy window, cross-checked below), `run` = after_close max - before_open min (the gold-standard open-to-close window). Each window is a separate per-rank maximum, so windows need not sum to `full`; `run` = `open` + `legacy` holds exactly. Without `-m` the origins of different ranks are not synchronized, so only the span windows and `legacy` compare across ranks (`legacy` exactly on the write side, whose after-open is every rank's origin, approximately on the read side).
- **Legacy cross-check** (`legacy_check`): the `legacy` window is compared with the duration implied by the same log's `iwrite,` or `iread,` row (`legacy_row_us` = MiB x 10^6 / bw, rounded). It is `ok` when the window lies in the tolerance interval, `mismatch` otherwise (one warning per set; the values are never changed), `unpaired` when the log has a different number of legacy rows than phase records for that block and side, and `n/a` when the run had no barriers (`mpi-barrier: 1` absent and MPI not disabled) or the legacy row is unreadable. The tolerance interval, as implemented in `phasereport.py`, is `[lo - 1000, hi + 1000]` microseconds, where `[lo, hi]` is the exact range of durations consistent with the rounding of the two printed figures (each is printed with two decimals, so `lo = (MiB - 0.005) x 10^6 / (bw + 0.005)` and `hi = (MiB + 0.005) x 10^6 / (bw - 0.005)`, with `hi` unbounded when `bw <= 0.005`), widened by 1 ms each side for barrier-exit skew.

---

### 3.3 Console Summary Output

Upon metric extraction, `lsmiotool parse` prints an aligned ASCII summary table to standard output displaying aggregated performance metrics across all scale points and combinations:

```text
+-----------+--------------------+-------------+-------------+-----------+-----------------+----------+----------+
| Benchmark | Point ID           | Tasks/Cores | Combination | Operation | Throughput MB/s | IOPS     | Duration |
+-----------+--------------------+-------------+-------------+-----------+-----------------+----------+----------+
| LSMIO     | 00-tasks-1-nodes-1 | 1           | 16-8M       | write     |         1245.50 |   155.69 |    10.20 |
| LSMIO     | 00-tasks-1-nodes-1 | 1           | 16-8M       | read      |         2130.10 |   266.26 |     5.80 |
| LSMIO     | 00-tasks-1-nodes-1 | 1           | 16-1M       | write     |          980.20 |   980.20 |    12.40 |
...
+-----------+--------------------+-------------+-------------+-----------+-----------------+----------+----------+
```

---

### 3.4 Exit Codes

`lsmiotool parse` returns strict, deterministic integer exit codes:

| Exit Code | Classification | Description |
|:---|:---|:---|
| `0` | Success | Run parsed successfully, reports generated, summary table printed. |
| `1` | General Error | General runtime error or unexpected configuration exception. |
| `2` | Invalid CLI Arguments | Invalid CLI syntax, missing target argument, unknown option flag, or invalid format value. |
| `3` | Missing Run Artifacts | Run root directory or `manifest.json` does not exist or is inaccessible. |
| `4` | Corrupted / Incomplete State | State reconciliation failed, missing required evidence, or run state is not `SUCCEEDED`. |
| `5` | Extraction Error | Log files missing, corrupted, malformed, or metric extraction failed. |

---

## 4. Comparative Analysis & Visualization (`lsmiotool compare`)

`lsmiotool compare` generates publication-quality multi-panel performance visualization charts using Matplotlib.

### 4.1 Grammar & Benchmarks

`lsmiotool compare` replaces legacy comparison modes with a unified grammar:

```bash
lsmiotool compare <lsmio|ior|epocpp|variants> <folder> [<folder> ...] [options]
```

The benchmark word determines how every folder is parsed and charted:
- `lsmio`: A backends scaling archive (`<archive>/backends/<scale>`), containing one `outputs-<backend>` directory per backend with `lsm-report.csv`. Metrics: `write`, `read` (a `read-shifted` row is charted as `read`, and its series is labelled `<label>-shifted`).
- `ior`: An IOR scaling archive (`<archive>/ior/<scale>`), containing one `outputs-ior[-<setup>]` directory per setup with `ior-report.csv`. Metrics: `write`, `read`.
- `epocpp`: An EPOCpp scaling archive (`<archive>/epocpp/<scale>`), containing `outputs-epocpp-<arm>` directories (`epocpp-report.csv`, `epocpp-cost.csv`). Metrics: `runtime` (minimum runtime of EPOCpp; the no-output baseline in grey, and each backend), `cost` (I/O cost: runtime minus baseline; backends only), `write`, `read`.
- `variants`: A variants sensitivity archive (`<archive>/variants`, `<archive>/variants-versioned`), containing one `outputs-<variant>` directory per variant (`lsm-report.csv`). Metrics: `write`, `read` (as for `lsmio`, a variant whose report has `read-shifted` rows is labelled `<variant>-shifted`; a `:run`/`:base` pair of which only one side is shifted is refused, exit 1). The variants form the x-axis categories (each named under its bar); node counts and combinations become panels. Folders of `:run`/`:base` pairs chart relative percentage change against base; folders without pairs chart absolute MiB/s.

`write` and `read` metrics represent throughput in MiB/s (`Max MiB/s` for `lsmio`, `ior`, and unpaired `variants`; `Effective MiB/s` for `epocpp`, falling back uniformly across all series to single-dump `Max MiB/s` with a warning when any selected `epocpp` bandwidth point lacks `Effective` and matching raw logs). Missing reports are automatically generated on demand when source logs exist.

#### Multi-Folder Admission & First-Folder Rule:
- **LSMIO & IOR Interoperability**: `lsmio` and `ior` folders can be charted together. The first folder decides which benchmark word fits:
  - If the first folder holds only IOR setups (`outputs-ior[-<setup>]`), use `compare ior`. Invoking `compare lsmio` with an IOR-only first folder is refused with an error pointing to `compare ior`.
  - If the first folder holds LSMIO backends (it is not IOR-only), use `compare lsmio`. Invoking `compare ior` with a backends first folder is refused with an error pointing to `compare lsmio`.
  - Subsequent folders may mix `lsmio` and `ior` archives under either benchmark word.
- **EPOCpp Isolation**: `epocpp` folders chart only with other `epocpp` folders. Mixing an `epocpp` archive with `lsmio`, `ior`, or `variants` is a kind error (exit 1).
- **Variants Kind Isolation**: `variants` folders chart only with `variants` folders of the *same kind* (`unpaired`, `paired`, or `versioned`). Mixing different kinds of variants folders (such as unpaired with paired) is a kind error (exit 1).
- Incompatible folder combinations or folders with invalid contents are rejected upfront before generating reports or creating directories.

---

### 4.2 Options & Defaults

By default, `lsmiotool compare` charts everything held across the specified folders: all metrics, node counts, stripe counts, and block sizes. Options only narrow the charted subset:

- `--by nodes|combinations`: Layout mode (default: `nodes`).
- `--style bars|lines`: Visual chart representation (default: `bars`).
- `--metrics <list>`: Comma-separated list of metrics in panel order.
  - Default for `lsmio`, `ior`, `variants`: `write,read`.
  - Default for `epocpp`: `runtime,write,read` (`cost` is included only when explicitly listed).
- `--nodes <list>`: Comma-separated list of node counts to include (e.g., `--nodes 16` or `--nodes 8,16`).
- `--stripes <list>`: Comma-separated list of stripe counts to include: `1`, `4`, `16`, e.g. `--stripes 4,16`.
- `--block <list>`: Comma-separated list of block sizes to include: `64K`, `1M`, `8M`, or e.g. `64K,8M`.
- `--output-dir <dir>`: Directory where output PNG charts are written (default: current working directory). The directory is created only after pre-flight validations pass and charts are ready to write.

#### Strict Selection Validation:
If an option explicitly specifies a value not held by *any* charted folder (e.g. `--nodes 61` or an unsupported metric), the command fails immediately with a selection error (exit 1) and lists the values actually held across the folders.

Options may appear anywhere after the benchmark word, interleaved with folder arguments.

---

### 4.3 Layouts

`lsmiotool compare` formats multi-panel charts in two primary layouts:

- **`--by nodes` (Default)**:
  - Generates a single PNG chart covering all charted node counts.
  - Grid: A row per stripe/block combination (in canonical stripes-major order: `1/64K`, `1/1M`, `1/8M`, `4/64K`, `4/1M`, `4/8M`, `16/64K`, `16/1M`, `16/8M`), and a column per metric.
  - Horizontal x-axis: Node count.
  - Series: Grouped bars or line series per arm.
- **`--by combinations`**:
  - Generates one PNG chart per charted node count (`compare-<scale>-<benchmark>...-by-combinations-<nodes>.png`).
  - Grid: A row per metric.
  - Horizontal x-axis: Stripe/block combinations in canonical order.
  - Series: Grouped bars or line series per arm.
- **Variants Layouts**:
  - Variants form the horizontal x-axis categories, with each variant name clearly positioned beneath its bar.
  - `--by nodes`: Generates one PNG with a row per (combination, node count) pair and a column per metric.
  - `--by combinations`: Generates one PNG per node count, with a row per combination and a column per metric.
  - Rows are preserved for all charted combinations and node counts; panels that contain no valid points are rendered with a prominent "no data" notation.

---

### 4.4 Styles & Colours

- **Visual Styles**:
  - `--style bars` (default): Clustered vertical bars per x-category.
  - `--style lines`: Line series with distinct markers at each charted point. A panel's y-axis starts at 0 (as bars do) unless its data is negative. With one node count on the node axis (`--by nodes`, not `variants`) each series has one point, so only markers are drawn; the command warns "One node count: --style lines draws markers only; --style bars is recommended" and still draws.
- **Figure title**: `compare <benchmark>: <scale>[, <folders>]`; the folder tails are left out when the one folder's name is the scale name.
- **Series Colours & Palette**:
  - Series receive colours from a standard high-contrast palette (`#2a78d6` blue, `#eb6834` orange, `#1baf7a` aqua, `#eda100` yellow, etc.).
  - Palette colours are assigned by index across non-baseline series, remaining stable across panels and PNGs.
  - Baseline series (`epocpp-baseline`) is drawn in a dedicated fixed grey (`#6f6e69`) and never consumes a palette colour. If multiple epocpp folders are charted together, each folder's baseline receives a distinct, distinguishable shade of grey.
  - In variants mode, each charted folder forms a series with its own distinct palette colour across the shared variant categories on the x-axis.
- **Paired Delta Charts**:
  - In paired or versioned variants mode, bars display relative percentage delta against baseline:
    $$\Delta_{\%} = \frac{\text{BW}_{\text{run}} - \text{BW}_{\text{base}}}{\text{BW}_{\text{base}}} \times 100\%$$
  - A prominent horizontal zero line (`y = 0`) is drawn across delta panels.
  - Each bar is annotated with its signed percentage label (`+X.X%` or `-X.X%`).
  - Series bars are coloured by folder; regressions and improvements are distinguished by their placement relative to the zero reference line and their signed labels.

---

### 4.5 Broken Values & Warnings

Data extraction and parsing enforce strict resilience rules:

- **Broken Value Points**: Finite numbers are plotted normally. If a value cell is blank, non-numeric, `NA`, `NAN`, `N/A`, `NULL`, `NONE`, or non-finite (`inf`/`-inf`), it is classified as a broken point and stored as `NaN`. Broken points are rendered as gaps in bar and line charts; they never abort the command.
- **Zero & Negative Values**: Finite non-positive values (such as zero throughput or negative I/O cost) are valid data points and charted as they are, accompanied by a zero reference line.
- **Unreadable Rows**: Rows missing mandatory key cells (N, Stripes, BlockSize) or containing malformed key values (e.g., non-numeric N) are classified as unreadable rows and excluded.
- **Unreadable Reports**: If a report file is missing or unreadable (due to I/O errors, decode failures, or malformed headers), a warning is emitted and only that arm is omitted from the chart.
- **Failed Cost Report Generation**: If `epocpp-cost.csv` cannot be computed (e.g. because runtime data is broken), a warning is emitted and the folder loses its `cost` points. If `--metrics cost` was explicitly requested and no other folder provides cost data, a selection error (exit 1) is raised.
- **Warning Reporting**: Warnings are printed to stderr once per report file or variant pair. Report warnings identify broken points (by metric, combination, and node count) and count unreadable rows. Paired delta warnings identify broken percentage change points.

---

### 4.6 Output Files

Comparison charts are saved to the target output directory following standard naming templates:

- **By Nodes**:
  $$\text{compare-}<\text{scale}>-<\text{benchmark}>[-<\text{names}>]-\text{by-nodes.png}$$
- **By Combinations**:
  $$\text{compare-}<\text{scale}>-<\text{benchmark}>[-<\text{names}>]-\text{by-combinations-}<\text{nodes}>.png$$

#### Scale and Name Resolution:
- `<scale>` is derived from the first folder path (e.g., `small`, `bake`, `variants`, or the directory basename).
- When multiple folders are charted together, `<names>` joins the distinguishing parent directory names using `+` (e.g. `compare-small-lsmio-backends+ior-by-nodes.png`). If the combined name exceeds 120 characters, it is cut to 111 characters followed by '-' and the first 8 hex digits of its SHA-1 hash (total 120 characters).
- Files generated in the target directory overwrite existing charts from previous runs of the same configuration.

---

### 4.7 Series Rules & Ordering

- **Canonical Legend Labels (`INV-BACKEND-5`)**:
  Raw directory names `outputs-<backend>` map to clean canonical labels: `adios2`, `native`, `plugin`, `rocksdb`, `leveldb`, and their `-sync` arms `adios2-sync`, `native-sync`, etc.
- **Canonical Ordering**:
  Series are sorted in strict precedence: `[adios2, adios2-sync, native, native-sync, plugin, plugin-sync, rocksdb, rocksdb-sync, leveldb, leveldb-sync]`, each `-shifted` series (an arm whose `lsm-report.csv` has `read-shifted` rows, e.g. `adios2-shifted`, `rocksdb-shifted`) directly after its unshifted series, followed by IOR setups (`ior`, `ior-collective`, `ior-hdf5`, `ior-hdf5-collective`), followed by EPOCpp arms (baseline first, then wall-time backends, then bandwidth arms).
- **Multi-Folder Disambiguation**:
  If an arm appears in multiple charted folders, its label is disambiguated by appending the folder's parent tail: `<label> (<parent>/<folder>)`.
- **Backends Archives vs. Variants Archives**:
  In backends archives, `outputs-<backend>-sync` represents a `-sync` arm (`flush=true` / synchronous write mode). In baseline or variants archives, a folder of that name represents the filesystem sync (`fsync`) variant; those are evaluated using `compare variants`.

---

### 4.8 Variant Sensitivity Comparison

`lsmiotool compare variants` evaluates storage engine parameter tuning and git commit regressions:

- **Unpaired Mode**:
  When an archive contains standalone `outputs-*` directories without `:run` or `:base` roles, each run is treated as an arm and plotted with absolute throughput (MiB/s).
- **Paired Mode**:
  Archives containing `:run` and `:base` directories (e.g. `outputs-*-<variant>:run` and `outputs-*-<variant>:base`) automatically pair runs with their corresponding baselines and calculate relative percentage delta. Orphaned runs lacking a baseline emit an orphan warning and are omitted.
- **Versioned Variant Labeling**:
  For archives created with `--versioned`, directory names are resolved to descriptive x-axis category labels via `VariantReverseResolver`:
  - With variant: `outputs-native-version-<branch>-<hash>-<variant>:run` $\rightarrow$ `<branch> (<hash>) [<variant>]` (e.g., `tybulut-bugfixes (437400d) [legacy]`).
  - Without variant: `outputs-native-version-<branch>-<hash>:run` $\rightarrow$ `<branch> (<hash>)` (e.g., `main (437400d)`).
  - With collision suffix: `outputs-native-version-<branch>-<hash>-<variant>:run-1` $\rightarrow$ `<branch> (<hash>) [<variant>]-1`.
  - Non-native backend: `outputs-rocksdb-version-<branch>-<hash>-<variant>:run` $\rightarrow$ `rocksdb-<branch> (<hash>) [<variant>]`.

---

### 4.9 Exit Status

`lsmiotool compare` returns strict, deterministic integer exit codes:

| Exit Code | Classification | Description |
|:---|:---|:---|
| `0` | Success | All comparison charts generated and saved successfully. |
| `1` | Data / Output Error | Nothing to chart (no data), incompatible folder kinds, explicit option value not held by folders, failed output directory creation, or failed PNG save. |
| `2` | CLI Parse Error | Invalid CLI syntax, missing benchmark word, unknown option, or malformed argument. |
| `3` | Missing Folder | One or more specified folder paths do not exist or are not directories. |

---

## 5. Benchmark Output Archiving (`lsmiotool archive`)

`lsmiotool archive` bundles, validates, and archives benchmark outputs for long-term preservation and cross-cluster comparative evaluations.

```bash
lsmiotool archive <benchmark> <scale> [<variant>] [--dest <path>] [--setup <name>] [--source <path>]
```

- `<benchmark>`: Benchmark suite (`lsmio`, `ior` or `epocpp`). An `epocpp` run archives itself; `archive epocpp <scale> --source <run root of any of its arms>` archives what it left (e.g. after `--no-archive`), to `<benchmark_root>/lsmio-archive/epocpp/<scale>`, as `run` would. Without `--source` it is refused.
- `<scale>`: Execution scale (`local`, `bake`, `small`, `large`, or `variants`; `baseline` is a deprecated alias of `variants`). `ior` takes `local`, `bake`, `small` or `large`: the latest standalone lsmiotool run of `ior <scale>` (one made before `run ior` ran its setups as arms; `--setup` picks the IOR setup), or `--source` with its run root, is archived to `<benchmark_root>/lsmio-archive/ior/<scale>/outputs-ior[-<setup>]` (a suffix `-1`, ... when that exists) with `ior-report.csv`. A `run ior` run archives itself; `--source` with the run root of any of its setups archives the points it left (e.g. after `--no-archive`), as `run` would. Only lsmiotool run roots are archived for `ior`.
- `[variant]`: Optional variant identifier for `variants` (resolved against `VariantCatalogue`); it names the arm, `outputs-<arm>`.
- `--dest <path>`: Destination archive directory (default `<benchmark_root>/lsmio-archive/{variants|baseline}`; `ior/<scale>` for `ior`, `epocpp/<scale>` or `epocpp/<scale>-weak` for `epocpp`).
- `--setup <name>`: LSMIO setup naming the arm (default `$BM_SETUP`, else `NATIVE`; for an lsmiotool run, its own setup). For `ior`: the IOR setup of the run to archive (`BASE`, `COLLECTIVE`, `HDF5`, `HDF5-C`, `FSYNC`, `REVERSE`).
- `--source <path>`: What to archive: an lsmiotool run root (a directory with `manifest.json`). Without it: the latest standalone lsmiotool run of `lsmio <scale>` (and `<variant>`) under `<benchmark_root>/runs`. When the only matching runs are arms of a multi-arm run, the error names them and asks for `--source <its run root>`.
  - An lsmiotool run root: its succeeded points are copied in the archive layout with reports; the run root stays.
  - The run root of any arm of a `variants`, `--versioned` or `backends` run: the whole run is archived as `run` would have, each finished point not yet archived (`:run`/`:base` pairs, filled per node count, or `outputs-<backend>/<nodes>`), in the run's own destination unless `--dest` is given; `<variant>` is not used. A point counts as finished when every combination and every rank succeeded (a run with a failed step stays out of the archive), whatever happened to the `run` process. Running it again archives nothing twice, and an existing backend `<nodes>` directory of another run is never replaced (only `run` replaces). A run whose `run` process is still alive (its `control/orchestrator.pid`) is refused: it archives itself.
  - Any other directory (a copy of rank logs, an old archive, a failed job's outputs) is refused with exit 1 and left untouched.

Under paired execution workflows, the archiving engine automatically coordinates symmetrical twin directory generation (`outputs-*-<variant>:run` and `outputs-*-<variant>:base`) with synchronized collision suffix locking (`INV-PAIR-2`), while standalone baseline runs maintain clean unadorned directory names (`outputs-native`, `INV-PAIR-3`).

#### Approach 2 Partitioned Directory Layout (`INV-BACKEND-3`):
To prevent cross-experiment collisions between baseline variant parameter sweeps and multi-node backend scaling benchmarks, the archive subsystem enforces domain partitioning:
The destinations are resolved by one helper (`lsmiotool.lib.archive.resolveArchiveDest`), so `run`, `parse` and `archive` agree:
- **Backend Scaling Runs** (`run lsmio backends <scale>`): `$BM_PATH/lsmio-archive/backends/<scale>/outputs-<backend>/` (with node subfolders `1/`, `2/`, ..., and master `lsm-report.csv`); with `--shift`, `outputs-<backend>-shift/`.
- **IOR Scaling Runs** (`run ior <scale>`): `$BM_PATH/lsmio-archive/ior/<scale>/outputs-ior[-<setup>]/` (node subfolders and master `ior-report.csv`).
- **EPOCpp Runs** (`run epocpp backends <scale>`): `$BM_PATH/lsmio-archive/epocpp/<scale>/outputs-epocpp-<arm>/` (or `epocpp/<scale>-weak/` with `--scaling weak`; node subfolders, each arm's `epocpp-report.csv`, and the scale's `epocpp-cost.csv`).
- **Variant Matrix Runs** (`run lsmio variants [<variants>]`): `$BM_PATH/lsmio-archive/variants/outputs-native-<variant>:run/<nodes>` and `:base/<nodes>` (`<nodes>` 8 and 32).
- **Versioned Runs** (`run lsmio variants [<variants>] --versioned`): `$BM_PATH/lsmio-archive/variants-versioned/outputs-native-version-<branch>-<hash>[-<variant>]:run/<nodes>` and `:base/<nodes>`. Versioned pairs archived to `variants/` earlier (by lsmiotool before this default) are not seen there by `--resume` and still appear in `variants/` charts: move their `outputs-*-version-*` directories to `variants-versioned/`, or pass `--out-dir lsmio-archive/variants`.
- **Plain Scaling Runs** (`local`, `bake`, `small`, `large`): `$BM_PATH/lsmio-archive/baseline/outputs-<arm>/`.
- **Explicit `--dest`**: absolute paths are used as given; a path starting with `/lsmio-archive` and any relative path are resolved against `$BM_PATH`.

> **Migration note**: Runs made before this partitioning wrote directly to `$BM_PATH/lsmio-archive/outputs-*`. Those directories are still readable by `lsmiotool compare` and `parse` when pointed at them explicitly, but they are no longer scanned for collision suffixes by new runs. To fold them into the new layout, move them once: `mkdir -p $BM_PATH/lsmio-archive/baseline && mv $BM_PATH/lsmio-archive/outputs-* $BM_PATH/lsmio-archive/baseline/`.

---

## 6. Canonical Variant Catalogue

The LSMIO toolchain maintains an authoritative catalog of variants configured against the modern engine defaults (`footerIndex=true`, `manualOffset=true`, `enablePread=true`, `memtable=map`).

### 6.1 Streamlined Canonical Matrix (`most` — 28 Variants)
The canonical sequence evaluated by `most` (`lsmiotool run lsmio variants most`) comprises `default` followed by 27 clean, non-redundant variants:

| # | Variant Identifier | Correlation Tokens | CLI Engine Flags | Key Feature / Architecture Evaluated |
|:---|:---|:---|:---|:---|
| 0 | `default` | `default` | `--lsmio-no-autotune` | Modern baseline (`footerIndex`, `manualOffset`, `pread`, `map` memtable). |
| 1 | `vsort` | `vsort` | `--lsmio-no-autotune --lsmio-memtable vector-sort` | Sorted contiguous vector memtable. |
| 2 | `btree` | `btree` | `--lsmio-no-autotune --lsmio-memtable btree` | Cache-conscious B-tree memtable. |
| 3 | `vnosort` | `vnosort` | `--lsmio-no-autotune --lsmio-memtable vector-no-sort` | Legacy unsorted vector memtable. |
| 4 | `mmap` | `mmap` | `--lsmio-no-autotune --lsmio-mmap --lsmio-no-pread` | Zero-copy memory-mapped read path (disables `pread`). |
| 5 | `no-pread` | `no-pread` | `--lsmio-no-autotune --lsmio-no-pread` | Standard buffered stream (`std::ifstream`) read path. |
| 6 | `no-footer` | `no-footer` | `--lsmio-no-autotune --lsmio-no-footer-index` | Sequential SSTable scanning (disables Dense Index Footer). |
| 7 | `no-manoff` | `no-manoff` | `--lsmio-no-autotune --lsmio-no-manual-offset` | Standard stream positioning (disables manual offset tracking). |
| 8 | `legacy` | `legacy` | `--lsmio-no-autotune --lsmio-no-footer-index --lsmio-no-manual-offset --lsmio-no-pread --lsmio-memtable vector-no-sort` | Full legacy un-optimized engine baseline. |
| 9 | `prealloc` | `prealloc` | `--lsmio-no-autotune --lsmio-prealloc` | Pre-allocates SSTable files via `posix_fallocate()`. |
| 10 | `wbuf-512m` | `wbuf-512m` | `--lsmio-no-autotune --lsmio-wbuffer 536870912` | Expands write buffer size to 512 MiB. |
| 11 | `wbuf-32m` | `wbuf-32m` | `--lsmio-no-autotune --lsmio-wbuffer 33554432` | Shrinks write buffer size to 32 MiB. |
| 12 | `wbufnum-1` | `wbufnum-1` | `--lsmio-no-autotune --lsmio-wbuffer-num 1` | Limits the native store to 1 write buffer queued for flush (default 4), at the default 128 MiB buffer size. |
| 13 | `pool-8` | `pool-8` | `--lsmio-no-autotune --lsmio-pool 8` | Expands pre-allocated SSTable file pool size to 8 files. |
| 14 | `pool-0` | `pool-0` | `--lsmio-no-autotune --lsmio-pool 0` | Disables the pre-allocated SSTable file pool (default 4 files). |
| 15 | `prealloc-vsort` | `prealloc-vsort` | `--lsmio-no-autotune --lsmio-memtable vector-sort --lsmio-prealloc` | Sorted vector memtable with disk pre-allocation. |
| 16 | `prealloc-btree` | `prealloc-btree` | `--lsmio-no-autotune --lsmio-memtable btree --lsmio-prealloc` | B-tree memtable with disk pre-allocation. |
| 17 | `prealloc-wbuf-512m` | `prealloc-wbuf-512m` | `--lsmio-no-autotune --lsmio-wbuffer 536870912 --lsmio-prealloc` | 512 MiB write buffer with disk pre-allocation. |
| 18 | `mmap-vsort` | `mmap-vsort` | `--lsmio-no-autotune --lsmio-memtable vector-sort --lsmio-mmap --lsmio-no-pread` | Sorted vector memtable with zero-copy `mmap` reads. |
| 19 | `mmap-btree` | `mmap-btree` | `--lsmio-no-autotune --lsmio-memtable btree --lsmio-mmap --lsmio-no-pread` | B-tree memtable with zero-copy `mmap` reads. |
| 20 | `pool-8-mmap` | `pool-8-mmap` | `--lsmio-no-autotune --lsmio-pool 8 --lsmio-mmap --lsmio-no-pread` | 8-file pool with zero-copy `mmap` reads. |
| 21 | `flush` | `flush` | `--lsmio-no-autotune --lsmio-always-flush` | Immediate flush mode (disables deferred write batching). |
| 22 | `batch-2048` | `batch-2048` | `--lsmio-no-autotune --lsmio-batch-size 2048` | Expands deferred write batch threshold to 2048 entries. |
| 23 | `bfilter` | `bfilter` | `--lsmio-no-autotune --lsmio-bfilter` | Enables Bloom filter generation. |
| 24 | `wal` | `wal` | `--lsmio-no-autotune --lsmio-wal` | Enables Write-Ahead Logging (WAL). |
| 25 | `compress` | `compress` | `--lsmio-no-autotune --lsmio-compress` | Enables record compression. |
| 26 | `sync` | `sync` | `--lsmio-no-autotune --sync` | Enforces synchronous write-through I/O. |
| 27 | `autotune` | `autotune` | `--lsmio-autotune` | Autotune introspection flag. |

### 6.2 `all` and Retired Variants
`all` expands to the same 28 variants as `most` (`VariantCatalogue.allVariants()`).

35 older composite keys were retired because each only re-enabled engine defaults (`footer`, `manoff`, `pread`, `map`) on top of another variant, so it ran the same configuration twice: for example `footer`, `map`, `manoff`, `pread` and `footer-map-manoff-pread` were the default; `footer-btree` was `btree`; `footer-pool-8-mmap` was `pool-8-mmap`. They can no longer be run (`run` and `archive` reject them). Archive directories named after them (`outputs-native-footer:run`, …) are still read by `parse` and `compare` (`VariantCatalogue.archivedVariantNames()`).

> [!NOTE]
> The baseline variant (`base` or `default`) uses standard engine defaults (128MB write buffer, `std::map` memtable, dense footer indexing, manual byte offsets, persistent `pread()`, and auto-tuning non-mutating).
> Together with `default`, these 27 variants form the canonical sequence of all 28 matrix variants (`VariantCatalogue.mostVariants()` / `VariantCatalogue.canonicalVariants()`), which is expanded automatically via the `most` keyword in `lsmiotool run lsmio variants most`. The `all` keyword is a synonym (`VariantCatalogue.allVariants()`).
>
> `default` and variants 1 through 26 explicitly pass `--lsmio-no-autotune` to ensure ablation study isolation without automatic parameter interference; `autotune` passes `--lsmio-autotune`.
>
> **Buffer Sizing Standard**: In accordance with experimental rigor, read-path variants (`no-pread`, `mmap`, `mmap-vsort`, `mmap-btree`, etc.) standardly use the 128MB write buffer size matching the ADIOS2 baseline. Variants combining 512MB write buffers with read optimizations are intentionally omitted to avoid confounding buffer capacity with read-path efficiency.

---

## 7. Paper Data & Figures (`lsmiotool latex`)

`lsmiotool latex` turns archived benchmark reports into the chart data of a paper and previews the paper's figures. It is driven by a `sources.yaml` that lives with the paper, so the figures can be traced to, and regenerated from, the raw archive.

### 7.1 CLI Syntax and Usage

```bash
# Rebuild every TSV the paper's charts read, from the archived reports
lsmiotool latex data <sources.yaml> --data-dir <dir> --output-dir <dir>

# Draw a preview PDF for every figure of the sources.yaml from those TSVs
lsmiotool latex plots <sources.yaml> --tsv-dir <dir> [--output-dir <dir>]
```

- `--data-dir <dir>`: the directory the `sources.yaml`'s report paths are relative to (for the journal paper, `lsmio-data`).
- `--output-dir <dir>`: where `data` writes its TSVs (required), and where `plots` writes its PDFs (default: the current working directory). The previews replace files of the same name: the journal paper's figure `file` names match its pdflatex-compiled `pdfs/`, so preview into another directory.
- `--tsv-dir <dir>`: the directory holding the TSVs `data` wrote (`plots` only).
- A bad argument exits with status 2. An unreadable or invalid `sources.yaml`, a missing or malformed report, or a series with no data (no rows, or only `nan` points) exits with status 1, as does an output file that cannot be written or a figure that cannot be drawn. `data` builds every dataset and checks that no output path is a directory before writing, then writes each TSV under a temporary name and renames them into place once all are written. A failure therefore leaves the existing TSVs as they were; only a rename failing midway, which is rare once every temporary file is written, can leave some of them replaced.
- `data` prints each TSV it wrote with the number of rows from each source (or placeholder) on stdout; `plots` prints each PDF. Warnings and errors go to stderr.

### 7.2 `sources.yaml` (schema 1)

```yaml
schema: 1

grid:
  nodes: [1, 2, 4, 8, 16, 24, 32, 40, 48]
  stripes: [4, 16]
  block_sizes: [1M, 64K, 8M]
  ops: [read, write]

datasets:
  - output: hdd/bm/lsm-report-adios.tsv
    kind: lsmio
    source: synthetic/viking/lsmio-hdd/small/output-adios
    stitch:
      - {source: synthetic/viking/lsmio-hdd/small/output-adios-2, nodes: [24], stripes: [4], block_sizes: [1M]}

  - output: hdd/ior/ior-report-hdf5.tsv
    kind: ior
    source: synthetic/viking/ior-hdd/small/output-ior-hdf5
    missing: placeholder
    fill: zero
    placeholders:
      - {nodes: [24], stripes: [16], block_sizes: [64K], ops: [read], copy_from_node: 32}

  - output: viking2-baking/hdd/ior/ior-report-collective.tsv
    kind: ior
    source: synthetic/viking2.baking/ior-small-hdd/ior-collective
    cut_short: rebuild

  - output: epocpp/archer2/hdd/bw/epocpp-report-native.tsv
    kind: epocpp-bw
    source: apps/epocpp.archer2/epocpp-hdd/small/outputs-epocpp-native-bw

  - output: epocpp/archer2/hdd/epocpp-cost.tsv
    kind: epocpp-cost
    source: apps/epocpp.archer2/epocpp-hdd/small
    grid:
      nodes: [1, 2, 4, 8, 16, 24, 32, 40, 48]
      stripes: [4, 16]
      block_sizes: [1M, 64K, 8M]
      ops: [adios2, native, plugin, posix]

  - output: viking2-v2/hdd/variants/variants-all-raw.tsv
    kind: variants-raw
    source: synthetic/viking2.v2/variants-hdd
    missing: error
    grid: {nodes: [8, 32], stripes: [4, 16], block_sizes: [64K, 1M, 8M], ops: [write, read]}
    variants: &vlist
      - {name: vsort, family: 1}
      - {name: btree, family: 1}

  - output: viking2-v2/hdd/variants/variants-c4-summary.tsv
    kind: variants-summary
    source: synthetic/viking2.v2/variants-hdd
    missing: error
    grid: {nodes: [8, 32], stripes: [4], block_sizes: [64K, 1M], ops: [write, read]}
    variants: *vlist

figures:
  - file: 42-comparison-write-lsmio.pdf
    title: HDF5 vs. ADIOS2 vs. LSMIO
    y_label: Max Write Bandwidth (GiB/s)
    y_divisor: 1024
    series:
      - {label: ADIOS2 4/64K, dataset: hdd/bm/lsm-report-adios.tsv, stripes: 4, block_size: 64K, op: write}
```

- The file is read with PyYAML's safe loader; `latex` is the only command that needs PyYAML, and its tests skip (saying why) when PyYAML is not installed. Comments, anchors and `<<` merges work. A key given twice in one mapping is an error. YAML reads an unquoted `no`, `yes`, `on` or `off` as a boolean, which the schema check rejects; quote such values. A field the schema does not know (a misspelt `stiches`, say) is an error at every level.
- **`output`** (relative to `--output-dir`), **`kind`** (`ior` reads `ior-report.csv`, `lsmio` reads `lsm-report.csv`, `epocpp-bw` and `epocpp-runtime` read `epocpp-report.csv` with two and six decimals respectively, `epocpp-cost` reads `epocpp-cost.csv` with six decimals, and `variants-raw`/`variants-summary` read paired `outputs-native-<variant>:{base,run}/lsm-report.csv` directories discovered via `VariantReverseResolver` and `compare.pairDirectories`) and **`source`** (a directory relative to `--data-dir`) are required. Absolute paths and `..` are rejected. Two outputs that name one file (`a.tsv` and `./a.tsv`, or `a.tsv` and `A.tsv`: paths are compared ignoring case, as macOS does by default), an output named like another's temporary file (`a.tsv.tmp`), an output that is the directory of another (`hdd` and `hdd/a.tsv`) and an output that names no file (`.`, `sub/`) are rejected.
- **`variants`** (allowed on `variants-raw` and `variants-summary` only): optional non-empty list of variant names (`"vsort"`) or `{name, family}` mappings for `variants-raw` (defaults to sorted discovered paired variants); required non-empty list of `{name, family}` mappings (integer `family`) for `variants-summary`. Duplicate names, reserved name `"default"`, and variants absent from the paired archive are errors. On `variants-raw` and `variants-summary`, `grid` selects the output keys in declared order (rather than rejecting extra keys in the full archive) with unique non-empty selector entries, and `variants-summary` requires `stripes` to contain exactly one stripe count plus non-empty `nodes`, `block_sizes` and `ops` with collision-free derived column names. `fill: zero`, `stitch`, `placeholders`, `cut_short: rebuild` and referencing these datasets from `figures[].series` are rejected.
- **`grid`** (optional, at the top level or per dataset; a dataset's grid replaces the top-level one) lists the rows every TSV must have: each of `nodes` times each (`stripes`, `block_sizes`, `ops`) combination. An omitted list takes its values from the report; without any grid the expected rows are every node count of the report times every combination the report has. A report row outside the grid is an error. Charts that pick rows by position need a full grid: without it, a node count missing from the whole report would just drop its rows and shift every later series.
- **`stitch`** rules overlay the rows of their selection (`nodes`, `stripes`, `block_sizes`, `ops`; an omitted selector matches all) with the rows of their own source: each selected row of the rule's report replaces the dataset's row for that run, or adds it. A rule that selects no row is an error, and so is a value a rule lists that takes no row (`nodes: [24, 99]` when the rerun has no 99-node run), as are two rules that select the same run and a rule whose source is the dataset's own.
- **`missing`** says what an expected run that no report has (a placeholder), or a run whose measurements are all empty (a failed run), becomes: `"placeholder"` (default; written as `fill` says, with a warning) or `"error"`.
- **`fill`** says how such a run is written. `"nan"` (default): its measurements are `nan`, which leaves a gap in a chart (pgfplots needs `unbounded coords=jump`; `plots` breaks the line by itself), and a placeholder's other columns are `NA`. `"zero"`: its measurements are `0.00` (`0.000000` for six-decimal `epocpp-runtime` and `epocpp-cost`), and an IOR placeholder keeps the settings of the preceding node count's run; a `placeholders` rule names another node count to copy from. A failed run keeps its reported settings either way. `placeholders` rules are allowed only on `ior` datasets with `fill: zero`, and a rule that matches no missing run, or lists a value that matches none, is an error (remove it, or the value, once the run exists). The journal paper's HDF5 dataset uses `fill: zero`, because its checked-in TSV holds zeros.
- A report with no data row, a report that lists one run (node count, stripe count, block size, operation) twice, a row wider than the header, a run with only some of its measurements empty, a measurement that is not a plain finite number (`nan`, `1_000` and numbers too large for the kind's decimal precision are rejected; `1e3` is written `1000.00`), an optional decimal/integer cell that does not match its allowed format, and a report the csv module cannot parse are errors.
- **`cut_short`** says what a row shorter than the kind's minimum width (the header width, or 11 columns for `epocpp-bw`/`epocpp-runtime` where older reports omit `Effective` and `StallFactor`) becomes. Such a row is a run cut short: IOR stopped (an MPI abort, say) before printing its summary, so `ior-parse.sh` took the last iteration's line instead, and the row holds that one iteration's bandwidth, IOPS, latency and so on under the summary's headers. `"keep"` (default): the row is kept, padded with empty cells and reported as a warning; the journal paper's HDF5 rows at 24 nodes are kept this way. `"rebuild"` (`ior` datasets only): the row is rewritten from the run's raw output: the one file under `<source>/<nodes>/*/` (the stitch source for a stitched run) named `out-<setup>[-c]-<stripes>-<block size>-<date>-...` or, as the first Viking runs are, `out-<date>-<host>-0-<stripes>-<block size>.txt[.2]`, that has iteration lines of the operation (empty files and error lines are skipped); its last such line must be the report row. `Max(MiB)`, `Min(MiB)` and `Mean(MiB)` are the maximum, minimum and mean bandwidth of the iterations the run finished, `reps` is how many finished, and the other columns are `NA` (IOR's `StdDev` cannot be reproduced from its printed values). Checked against every complete Viking and Viking2 run: where IOR prints the bandwidths with decimals, Max and Min equal its summary and Mean is within 0.01. IOR prints bandwidths from about 3600 MiB/s as whole numbers, which leaves the rebuilt values good to 0.5 MiB/s only; such a row gets a second warning. Each rebuilt row is reported as a warning naming the output file and "k of n iterations" (n from the output's `repetitions` line). A short row with every measurement empty is a failed run and is written as `fill` says, not rebuilt. No such file, more than one, a last line that is not the report row, an iteration without a bandwidth, or no `repetitions` line is an error.
- **`figures`** are only used by `plots`. Each `file` must end in `.pdf` and be unique (ignoring case), and `y_divisor` must be a positive finite number. Every series names the TSV (`dataset`, an `output` of a dataset), stripe count, block size and operation (`read` or `write` for `ior`, `lsmio` and `epocpp-bw`; `runtime` for `epocpp-runtime`; `adios2`, `native`, `plugin` or `posix` for `epocpp-cost`) it draws. `y` is the TSV's primary metric column (`Max` in column 4 for `ior`/`lsmio`, `Effective` in column 11 for `epocpp-bw`, `Best` in column 4 for `epocpp-runtime`, or `IOCost` in column 6 for `epocpp-cost`) divided by `y_divisor` (1024 turns MiB/s into GiB/s); a measured `epocpp-bw` row lacking `Effective` is an error rather than falling back to `Best`.

### 7.3 TSV Format

`data` reproduces the paper's TSVs exactly: a fixed header, rows sorted by stripe count, block size (as text, so `16M` sorts before `1M`), operation and node count, and CRLF line ends. IOR rows have their nine measurement columns (`Max(MiB)` to `Mean(s)`) written with two decimals (halves rounded up); the stonewall columns keep `NA`, empty cells and integers and write decimals with two decimals; `aggs(MiB)` is an integer; the rest is kept as is, and a run cut short is padded to the header's width or rebuilt (`cut_short`). LSMIO rows have their six number columns written with two decimals. EPOC++ bandwidth (`epocpp-bw`), runtime (`epocpp-runtime`), and I/O cost (`epocpp-cost`) rows write `Best`/`Mean`/`Worst` (or `BestRuntime`/`BaselineBestRuntime`/`IOCost`) with two, six, and six decimals respectively, normalize integer run/byte counts, backfill missing trailing `Effective`/`StallFactor`/`EffectiveMean`/`EffectiveWorst` cells on 11- or 13-column `epocpp-bw` rows from raw run logs after verifying every existing column of the row matches those logs (raising an error on any drift), and pad 11- or 13-column legacy reports without raw logs to 15 columns. A run without data is written as `fill` says (`nan`, or `0.00` / `0.000000`). `variants-raw` writes a leading `default` block (after verifying paired `:base` reports agree on `Max`, `Min` and `Mean`) followed by each variant in declared order, with `Max(MiB/s)`, `Min(MiB/s)`, `Mean(MiB/s)`, `Max(GiB/s)` (`Max / 1024`), `BaseMax(MiB/s)` and `MaxDeltaPct` rounded to two decimals (`ROUND_HALF_UP`). `variants-summary` writes one row per variant with `ypos` counting down to `0`, `variant`, `family`, the `%` delta columns (`<op[0]><node>_<bs>_pct`) and the `GiB/s` columns (`<op[0]><node>_<bs>_gib`) derived from `grid` (using `nan` for missing cells when `missing: placeholder`). The journal paper's `sources.yaml` and its provenance notes are in `docs/paper-journal/`; a golden test (`PaperDataTest`) checks that it regenerates the paper's checked-in TSVs byte for byte.
