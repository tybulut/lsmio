#
# Copyright 2026 Serdar Bulut
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright
#    notice, this list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright
#    notice, this list of conditions and the following disclaimer in the
#    documentation and/or other materials provided with the distribution.
#
# 3. Neither the name of the copyright holder nor the names of its
#    contributors may be used to endorse or promote products derived from
#    this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
# LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
# CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
# POSSIBILITY OF SUCH DAMAGE.
#

import csv
import glob
import os
import shutil
import tempfile
import unittest
from typing import Dict, List, Sequence
from unittest.mock import patch

from lsmiotool.lib import data, debuggable, log, output
from lsmiotool.lib.phasereport import LSM_PHASE_REPORT_FILE, PHASE_REPORT_COLUMNS
from lsmiotool.test.fixtures.ArchiveLayoutFixtures import readTree, writeBmtoolLayout
from lsmiotool.test.fixtures.MockLogGenerator import MockLogGenerator
from lsmiotool.test.parse.PhaseReportTest import BM_HEADER, ONE_MIB, sampleSuite

LAYOUT_DATE = "2026-10-07"
PHASE_HEADER = [
    " mpi-barrier: 1",
    " durability: engine",
    " rankShift: 1",
    " rankShiftNodes: shared",
    " rankShiftSelfRanks: 8",
    " rankShiftSameHostRanks: 8",
    " rankShiftDelay: 10",
    " globalFlush: 1",
    " perRankPath: 1",
]
FOUR_PREFIXES = [
    "Native Flush: true BLF: false",
    "Native Flush: false BLF: true",
    "Native Flush: true BLF: true",
    "Native Sync: true",
]


def rankLogPath(f_root: str, f_stripe: str, f_block: str, f_rank: int) -> str:
    """Path of one rank log that writeBmtoolLayout creates for node count 8."""
    return os.path.join(
        f_root,
        "8",
        LAYOUT_DATE,
        f"out-native-{f_stripe}-{f_block}-{LAYOUT_DATE}-node{100 + f_rank:03d}-0.txt",
    )


def phasedLog(
    f_plain: str, f_bytes: int, f_header: Sequence[str] = PHASE_HEADER
) -> str:
    """Wrap a plain rank log: header block first, four suites' iteration rows and Phases: blocks after.

    The appended legacy rows are iwrite/iread rows only (no write/read summary lines), so the
    bmtool aggregate of the log is that of the plain log.
    """
    f_suites = [
        sampleSuite(f_prefix, f_bytes=f_bytes + f_idx * ONE_MIB)
        for f_idx, f_prefix in enumerate(FOUR_PREFIXES)
    ]
    f_lines = list(f_header) + [f_plain.rstrip("\n")]
    for f_prefix, f_writes, f_reads, _ in f_suites:
        f_lines += ["", f"Iteration-WRITE: {f_prefix}"] + BM_HEADER + f_writes
        f_lines += ["", f"Iteration-READ: {f_prefix}"] + BM_HEADER + f_reads
    for f_prefix, _, _, f_phases in f_suites:
        f_lines += ["", f"Phases: {f_prefix}"] + f_phases
    return "\n".join(f_lines) + "\n"


class LsmioAggOutputTest(unittest.TestCase):
    """Unit tests for LsmioAggOutput baseline node scoping and log aggregation."""

    STANDARD_NODE_COUNTS: List[str] = [
        "1",
        "2",
        "4",
        "8",
        "16",
        "24",
        "32",
        "40",
        "48",
    ]

    m_temp_dir: tempfile.TemporaryDirectory
    m_mock_gen: MockLogGenerator

    def setUp(self) -> None:
        self.m_temp_dir = tempfile.TemporaryDirectory()
        self.m_mock_gen = MockLogGenerator(self.m_temp_dir.name)

    def tearDown(self) -> None:
        self.m_temp_dir.cleanup()

    def testStandardNodeCountsWhenScaleNotBaseline(self) -> None:
        """Asserts that _node_counts contains standard 9 node counts when scale is not baseline."""
        # When f_scale is omitted or None (standard legacy scales)
        # We test the node configuration without calling super().__init__ by inspecting class attribute
        self.assertEqual(output.LsmioAggOutput._node_counts, self.STANDARD_NODE_COUNTS)

        # Generate standard mock directory tree with all 9 nodes
        self.m_mock_gen.generateMockDirectoryTree(
            self.m_temp_dir.name,
            f_bench_type="lsmio",
            f_nodes=self.STANDARD_NODE_COUNTS,
            f_stripes=["4", "16"],
            f_sizes=["64K", "1M", "8M"],
        )

        agg_default = output.LsmioAggOutput(self.m_temp_dir.name)
        self.assertEqual(agg_default._node_counts, self.STANDARD_NODE_COUNTS)

        agg_local = output.LsmioAggOutput(self.m_temp_dir.name, f_scale="local")
        self.assertEqual(agg_local._node_counts, self.STANDARD_NODE_COUNTS)

    def testBaselineNodeCountsScopedToEight(self) -> None:
        """Asserts that _node_counts is scoped strictly to ['8'] when scale is baseline."""
        # Generate mock directory tree containing only node '8'
        self.m_mock_gen.generateMockDirectoryTree(
            self.m_temp_dir.name,
            f_bench_type="lsmio",
            f_nodes=["8"],
            f_stripes=["4", "16"],
            f_sizes=["64K", "1M", "8M"],
        )

        # Lowercase baseline
        agg_baseline = output.LsmioAggOutput(self.m_temp_dir.name, f_scale="baseline")
        self.assertEqual(agg_baseline._node_counts, ["8"])

        # Uppercase BASELINE (case insensitivity)
        agg_baseline_upper = output.LsmioAggOutput(
            self.m_temp_dir.name, f_scale="BASELINE"
        )
        self.assertEqual(agg_baseline_upper._node_counts, ["8"])

    def testBaselineOutputProcessingWithoutMissingDataError(self) -> None:
        """Asserts that baseline scale processes successfully without MissingDataError for absent nodes."""
        # Generate mock directory tree containing only node '8'
        self.m_mock_gen.generateMockDirectoryTree(
            self.m_temp_dir.name,
            f_bench_type="lsmio",
            f_nodes=["8"],
            f_stripes=["4", "16"],
            f_sizes=["64K", "1M", "8M"],
        )

        # Processing with f_scale='baseline' must succeed cleanly without MissingDataError
        agg = output.LsmioAggOutput(self.m_temp_dir.name, f_scale="baseline")
        agg_map = agg.getMap()

        self.assertIn("8", agg_map)
        self.assertNotIn("1", agg_map)
        self.assertNotIn("2", agg_map)
        self.assertNotIn("16", agg_map)

        # Verify metrics aggregated for node 8
        self.assertIn("4", agg_map["8"])
        self.assertIn("16", agg_map["8"])
        self.assertIn("64K", agg_map["8"]["4"])
        self.assertIn("write", agg_map["8"]["4"]["64K"])
        self.assertIn("read", agg_map["8"]["4"]["64K"])

    def testMissingDataErrorOnIncompleteNodeEightFiles(self) -> None:
        """Asserts that MissingDataError is raised when expected file count for node 8 mismatches actual files."""
        base = self.m_temp_dir.name
        n_dir = os.path.join(base, "8", "2026-09-09")
        os.makedirs(n_dir, exist_ok=True)
        # Create only 1 file when 8 are expected for node 8
        f1 = os.path.join(n_dir, "out-lsmio-4-64K-2026-09-09-node000-0.txt.8")
        self.m_mock_gen.generateLsmioFile(f1, 8, 4, "64K")

        # Construction stays lazy so report generation never raises; the strict
        # per-node map does
        agg = output.LsmioAggOutput(base, f_scale="baseline")
        with self.assertRaises(output.MissingDataError):
            agg.getMap()

    def _writePhasedTree(self, f_root: str) -> None:
        """Layout of node count 8 with phase rows in the stripe 4 and 16, block 1M logs.

        Stripe 4: rank 0 prints (source), rank 1 prints the same records, rank 2 prints
        other records, rank 3 has the header lines but no phase row, ranks 4-7 are old-format
        logs. Stripe 16: rank 0 prints 200 MiB records; the others are old-format logs.
        The old-format logs of both sets get ' rankShift: 1' too, so each set is shifted
        throughout (a set whose logs disagree is refused).
        """
        writeBmtoolLayout(f_root, ["8"], f_date=LAYOUT_DATE)
        for f_stripe, f_ranks in (("4", range(4)), ("16", range(1))):
            for f_rank in f_ranks:
                f_path = rankLogPath(f_root, f_stripe, "1M", f_rank)
                with open(f_path, "r", encoding="utf-8") as f_f:
                    f_plain = f_f.read()
                if f_stripe == "4" and f_rank == 3:
                    f_text = "\n".join(PHASE_HEADER) + "\n" + f_plain
                else:
                    f_bytes = 200 if f_stripe == "16" else 100 + (f_rank == 2)
                    f_text = phasedLog(f_plain, f_bytes * ONE_MIB)
                with open(f_path, "w", encoding="utf-8") as f_f:
                    f_f.write(f_text)
        self._prependToLogs(f_root, range(4, 8), " rankShift: 1")
        self._prependToLogs(f_root, range(1, 8), " rankShift: 1", "16")

    def _generate(self, f_root: str, f_out_dir: str = "") -> List[str]:
        """Run generateReports with baseline scale; return the phase report's warnings."""
        f_agg = output.LsmioAggOutput(f_root, f_scale="baseline")
        with patch.object(output.Console, "warning") as f_warn:
            f_agg.generateReports(f_out_dir or None)
        return [str(f_call.args[0]) for f_call in f_warn.call_args_list]

    def testPhaseReportFromBmtoolLayout(self) -> None:
        """Phase rows in rank logs give lsm-phase-report.csv; every other report is unchanged (INV-22)."""
        f_phased = os.path.join(self.m_temp_dir.name, "phased")
        f_plain = os.path.join(self.m_temp_dir.name, "plain")
        self._writePhasedTree(f_phased)
        writeBmtoolLayout(f_plain, ["8"], f_date=LAYOUT_DATE)

        f_warnings = self._generate(f_phased)
        self.assertEqual(self._generate(f_plain), [])

        # Only the disagreeing printer warns, once, naming both logs
        self.assertEqual(len(f_warnings), 1, f_warnings)
        self.assertIn(
            os.path.basename(rankLogPath(f_phased, "4", "1M", 2)), f_warnings[0]
        )
        self.assertIn(
            os.path.basename(rankLogPath(f_phased, "4", "1M", 0)), f_warnings[0]
        )

        f_phase_path = os.path.join(f_phased, LSM_PHASE_REPORT_FILE)
        with open(f_phase_path, "r", encoding="utf-8") as f_f:
            self.assertEqual(
                f_f.readline().rstrip("\n"), ",".join(PHASE_REPORT_COLUMNS)
            )
            f_f.seek(0)
            f_rows = list(csv.DictReader(f_f))
        # 2 stripes x 4 prefixes x 2 iterations x 2 sides; stripe 4 before stripe 16
        self.assertEqual(len(f_rows), 32)
        self.assertEqual([f_r["stripe"] for f_r in f_rows], ["4"] * 16 + ["16"] * 16)
        for f_stripe, f_first in (("4", 0), ("16", 16)):
            f_set = f_rows[f_first : f_first + 16]
            f_source = os.path.join(
                "8",
                LAYOUT_DATE,
                os.path.basename(rankLogPath(f_phased, f_stripe, "1M", 0)),
            )
            self.assertEqual(
                [f_r["prefix"] for f_r in f_set],
                [f_p for f_p in FOUR_PREFIXES for _ in range(4)],
            )
            self.assertEqual(
                [(f_r["iteration"], f_r["side"]) for f_r in f_set],
                [("0", "write"), ("0", "read"), ("1", "write"), ("1", "read")] * 4,
            )
            f_bytes = 200 if f_stripe == "16" else 100
            for f_idx, f_row in enumerate(f_set):
                self.assertEqual(f_row["nodes"], "8")
                self.assertEqual(f_row["block"], "1M")
                self.assertEqual(f_row["bytes"], str((f_bytes + f_idx // 4) * ONE_MIB))
                self.assertEqual(f_row["source_log"], f_source.replace(os.sep, "/"))
                self.assertEqual(f_row["legacy_check"], "ok")
                if f_idx == 0:
                    for f_removed in (
                        "leveldb_close_flush",
                        "gap_us",
                    ):
                        self.assertNotIn(f_removed, f_row)
                self.assertEqual(f_row["durability"], "engine")
                self.assertEqual(f_row["rank_shift"], "1")
                self.assertEqual(f_row["rank_shift_nodes"], "shared")
                self.assertEqual(f_row["rank_shift_self_ranks"], "8")
                self.assertEqual(f_row["rank_shift_same_host_ranks"], "8")
                self.assertEqual(f_row["rank_shift_delay_s"], "10")
                self.assertEqual(f_row["global_flush"], "1")
                self.assertEqual(f_row["per_rank_path"], "1")
                self.assertEqual(f_row["full_us"], "1552000")
            # 100 MiB / 1.552 s and 200 MiB / 1.552 s (hand-computed, see PhaseReportTest)
            self.assertEqual(
                f_set[0]["full_mibs"], "128.87" if f_stripe == "16" else "64.43"
            )

        # INV-22: the agg and master reports equal those of the tree without phase rows,
        # but for the shifted sets' read access (their logs say rankShift: 1)
        f_phased_tree = readTree(f_phased)
        f_expected = readTree(f_plain)
        for f_stripe in ("4", "16"):
            f_agg = os.path.join("8", f"agg-{f_stripe}-1M-report.csv")
            self.assertIn(f_agg, f_phased_tree)
            self.assertEqual(f_expected[f_agg].count(b"\nread,"), 1)
            f_expected[f_agg] = f_expected[f_agg].replace(
                b"\nread,", b"\nread-shifted,"
            )
            f_row = f"\n8,{f_stripe},1M,read,".encode()
            self.assertEqual(f_expected["lsm-report.csv"].count(f_row), 1)
            f_expected["lsm-report.csv"] = f_expected["lsm-report.csv"].replace(
                f_row, f_row.replace(b",read,", b",read-shifted,")
            )
        self.assertEqual(f_phased_tree, f_expected)
        self.assertIn("lsm-report.csv", f_phased_tree)
        self.assertFalse(os.path.exists(os.path.join(f_plain, LSM_PHASE_REPORT_FILE)))

    def _prependToLogs(
        self, f_root: str, f_ranks: Sequence[int], f_line: str, f_stripe: str = "4"
    ) -> None:
        """Prepend f_line to the f_stripe, block 1M rank logs of f_ranks."""
        for f_rank in f_ranks:
            f_path = rankLogPath(f_root, f_stripe, "1M", f_rank)
            with open(f_path, "r", encoding="utf-8") as f_f:
                f_text = f_f.read()
            with open(f_path, "w", encoding="utf-8") as f_f:
                f_f.write(f_line + "\n" + f_text)

    def testShiftedRankLogsGiveReadShiftedRows(self) -> None:
        """All logs of a set shifted: its read row is read-shifted; the folder name plays no part."""
        f_shifted = os.path.join(self.m_temp_dir.name, "outputs-native")
        f_plain = os.path.join(self.m_temp_dir.name, "outputs-native-shift")
        writeBmtoolLayout(f_shifted, ["8"], f_date=LAYOUT_DATE)
        writeBmtoolLayout(f_plain, ["8"], f_date=LAYOUT_DATE)
        self._prependToLogs(f_shifted, range(8), " rankShift: 1")
        # rankShift 0 and an empty value are unshifted
        self._prependToLogs(f_plain, range(4), " rankShift: 0")
        self._prependToLogs(f_plain, range(4, 6), " rankShift:")
        self._generate(f_shifted)
        self._generate(f_plain)

        f_agg = os.path.join("8", "agg-4-1M-report.csv")
        f_shifted_tree = {f_k: f_v.decode() for f_k, f_v in readTree(f_shifted).items()}
        f_plain_tree = {f_k: f_v.decode() for f_k, f_v in readTree(f_plain).items()}
        # the shifted set differs only in the read row's access
        self.assertIn("\nread-shifted,", f_shifted_tree[f_agg])
        self.assertEqual(
            f_shifted_tree[f_agg],
            f_plain_tree[f_agg].replace("\nread,", "\nread-shifted,"),
        )
        f_rows = [
            f_l.split(",") for f_l in f_shifted_tree["lsm-report.csv"].splitlines()
        ]
        f_four = [f_r[3] for f_r in f_rows if f_r[:3] == ["8", "4", "1M"]]
        self.assertEqual(f_four, ["write", "read-shifted"])
        # the other combinations' logs carry no rankShift line, so they stay unshifted
        f_other = {f_r[3] for f_r in f_rows if f_r[:3] != ["8", "4", "1M"]}
        self.assertEqual(f_other, {"write", "read"})
        self.assertNotIn("read-shifted", f_plain_tree["lsm-report.csv"])

        # an unreadable log (no lines) neither shifts nor unshifts the set
        f_agg_obj = data.LsmioBmtoolAggregate()
        f_agg_obj.addLines([" rankShift: 1", "read,1,1,1,1,1,1"], "a")
        f_agg_obj.addLines([])
        self.assertTrue(f_agg_obj.shifted)
        self.assertEqual(f_agg_obj.row("read"), "read-shifted,1,1,1,1,1,1")
        self.assertEqual(f_agg_obj.fileCount, 2)

        # 'true'/'false' are read as bm_base's bool; any other value is refused
        for f_value, f_shifted in (("true", True), ("false", False)):
            with self.subTest(value=f_value):
                f_one = data.LsmioBmtoolAggregate()
                f_one.addLines([f" rankShift: {f_value}"], "a")
                self.assertEqual(f_one.shifted, f_shifted)
        for f_value in ("2", "yes", "-1"):
            with self.subTest(value=f_value):
                with self.assertRaises(data.ReadShiftError) as f_ctx:
                    data.LsmioBmtoolAggregate().addLines(
                        [f" rankShift: {f_value}"], "a"
                    )
                self.assertNotIsInstance(f_ctx.exception, data.MixedReadShiftError)
                self.assertEqual(
                    str(f_ctx.exception), f"a: unrecognised rankShift value '{f_value}'"
                )

    def testMixedShiftRankLogsAreRefused(self) -> None:
        """Logs of one set that disagree on rankShift raise, naming the agg file and the logs."""
        f_root = os.path.join(self.m_temp_dir.name, "mixed")
        writeBmtoolLayout(f_root, ["8"], f_date=LAYOUT_DATE)
        self._prependToLogs(f_root, [0], " rankShift: 1")
        with self.assertRaises(data.MixedReadShiftError) as f_ctx:
            output.LsmioAggOutput(f_root, f_scale="baseline").generateReports()
        f_msg = str(f_ctx.exception)
        self.assertTrue(f_msg.startswith(os.path.join("8", "agg-4-1M-report.csv")))
        self.assertIn(os.path.basename(rankLogPath(f_root, "4", "1M", 0)), f_msg)
        self.assertIn(os.path.basename(rankLogPath(f_root, "4", "1M", 1)), f_msg)
        # nothing is written, not even the agg files of the sets aggregated before it
        self.assertEqual(readTree(f_root), {})
        # ensureLsmioReports refuses it too, instead of logging and returning False
        with self.assertRaises(data.MixedReadShiftError):
            output.ensureLsmioReports(f_root, f_scale="baseline")

    def testNoPhaseReportWithoutPhaseRows(self) -> None:
        """Old logs only give no lsm-phase-report.csv (INV-23); an earlier file stays (NB23)."""
        f_root = self.m_temp_dir.name
        writeBmtoolLayout(f_root, ["8"], f_date=LAYOUT_DATE)
        self.assertEqual(self._generate(f_root), [])
        f_path = os.path.join(f_root, LSM_PHASE_REPORT_FILE)
        self.assertFalse(os.path.exists(f_path))
        self.assertIn("lsm-report.csv", readTree(f_root))

        with open(f_path, "w", encoding="utf-8") as f_f:
            f_f.write("earlier report\n")
        self.assertEqual(self._generate(f_root), [])
        with open(f_path, "r", encoding="utf-8") as f_f:
            self.assertEqual(f_f.read(), "earlier report\n")

    def testPhaseReportGoesToTargetDirectory(self) -> None:
        """With f_out_dir, rank logs are read from the source and the phase report is written to the target."""
        f_root = os.path.join(self.m_temp_dir.name, "source")
        f_target = os.path.join(self.m_temp_dir.name, "target")
        self._writePhasedTree(f_root)
        self._generate(f_root, f_target)

        self.assertFalse(os.path.exists(os.path.join(f_root, LSM_PHASE_REPORT_FILE)))
        with open(
            os.path.join(f_target, LSM_PHASE_REPORT_FILE), "r", encoding="utf-8"
        ) as f_f:
            f_rows: List[Dict[str, str]] = list(csv.DictReader(f_f))
        self.assertEqual(len(f_rows), 32)
        # source_log is relative to the directory the rank logs were read from
        self.assertEqual(
            f_rows[0]["source_log"],
            f"8/{LAYOUT_DATE}/{os.path.basename(rankLogPath(f_root, '4', '1M', 0))}",
        )
        self.assertIn("lsm-report.csv", readTree(f_target))

    def testGolden2023LogsParseCleanlyWithoutPhaseReport(self) -> None:
        """The 2023 example logs (no phase block, no new header lines) parse with no warning or error."""
        f_example = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "example", "lsmio-outputs"
        )
        f_before = sorted(
            os.path.relpath(os.path.join(f_dir, f_name), f_example)
            for f_dir, _f_subdirs, f_names in os.walk(f_example)
            for f_name in f_names
        )
        f_copy = os.path.join(self.m_temp_dir.name, "lsmio-outputs")
        shutil.copytree(f_example, f_copy)

        with (
            patch.object(log.Log, "warning") as f_warning,
            patch.object(log.Log, "error") as f_error,
            patch.object(debuggable.DebuggableObject, "_log_warning") as f_log_warning,
            patch.object(debuggable.DebuggableObject, "_log_error") as f_log_error,
        ):
            f_ok = output.ensureLsmioReports(f_copy)

        self.assertTrue(f_ok)
        self.assertEqual(f_warning.call_count, 0)
        self.assertEqual(f_error.call_count, 0)
        self.assertEqual(f_log_warning.call_count, 0)
        self.assertEqual(f_log_error.call_count, 0)
        # INV-23: logs without phase rows give no phase report
        self.assertFalse(os.path.exists(os.path.join(f_copy, LSM_PHASE_REPORT_FILE)))

        with open(os.path.join(f_copy, "lsm-report.csv"), "r", encoding="utf-8") as f_f:
            f_rows = list(csv.reader(f_f))
        self.assertEqual(len(f_rows), 24)
        f_lines = [",".join(f_row) for f_row in f_rows]
        for f_want in (
            "1,16,8M,write,160.9,118.22,140.92,2559.96,40960,10",
            "4,16,1M,write,731.39,457.88,623.48,10239.8,163840,10",
            "4,16,1M,read,1231.2,1098.12,1165.55,10239.8,163840,10",
        ):
            with self.subTest(row=f_want):
                self.assertIn(f_want, f_lines)

        f_agg = glob.glob(os.path.join(f_copy, "*", "agg-*-report.csv"))
        self.assertEqual(len(f_agg), 12)
        self.assertEqual(
            sorted({os.path.basename(os.path.dirname(f_p)) for f_p in f_agg}),
            ["1", "4"],
        )

        # The source tree is untouched: same files, no report written into it
        f_after = sorted(
            os.path.relpath(os.path.join(f_dir, f_name), f_example)
            for f_dir, _f_subdirs, f_names in os.walk(f_example)
            for f_name in f_names
        )
        self.assertEqual(f_after, f_before)
        self.assertEqual(len(f_before), 30)
        self.assertFalse(os.path.exists(os.path.join(f_example, "lsm-report.csv")))


def touch(f_path: str, f_text: str = "") -> str:
    """Create f_path (and its parent directories) with f_text and return it."""
    os.makedirs(os.path.dirname(f_path), exist_ok=True)
    with open(f_path, "w", encoding="utf-8") as f_f:
        f_f.write(f_text)
    return f_path


def loggedMessages(f_mock) -> List[str]:
    """The message text of every call of a mocked IorAggOutput._log_error."""
    return [str(list(f_call.args[0].values())[0]) for f_call in f_mock.call_args_list]


class OutputDirectoryTraversalTest(unittest.TestCase):
    """TraverseDir and IorOutputDir: what they map and what they skip."""

    def setUp(self) -> None:
        self.m_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.m_tmp.cleanup)
        self.m_root = self.m_tmp.name

    def testTraverseDirExposesRootAndRecursiveMap(self) -> None:
        touch(os.path.join(self.m_root, "a.txt"), "12345")
        touch(os.path.join(self.m_root, "d", "b.txt"))

        traverse = output.TraverseDir(self.m_root)

        self.assertEqual(traverse.root_dir, self.m_root)
        self.assertEqual(traverse.dir_recursive, {"a.txt": 5, "d": {"b.txt": 0}})
        self.assertIs(traverse.getMap(), traverse.dir_recursive)

    def testMissingDirectoryMapsToNothing(self) -> None:
        traverse = output.TraverseDir(os.path.join(self.m_root, "absent"))

        self.assertEqual(traverse.dir_recursive, {})

    def testUnreadableFileSizeCountsAsZero(self) -> None:
        touch(os.path.join(self.m_root, "a.txt"), "12345")

        with patch("os.path.getsize", side_effect=OSError("denied")):
            traverse = output.TraverseDir(self.m_root)

        self.assertEqual(traverse.dir_recursive, {"a.txt": 0})

    def testIorOutputDirSkipsNestedDirectoriesAndForeignNames(self) -> None:
        touch(os.path.join(self.m_root, "stray.txt"), "x")
        touch(os.path.join(self.m_root, "1", "loose.txt"), "x")
        date_dir = os.path.join(self.m_root, "1", "2023-07-21")
        valid = touch(os.path.join(date_dir, "out-ior-4-64K-x.txt"), "abc")
        touch(os.path.join(date_dir, "nested", "out-ior-8-1M-y.txt"), "abc")
        touch(os.path.join(date_dir, "notes.txt"), "abc")

        mapping = output.IorOutputDir(self.m_root).getMap()

        self.assertEqual(
            mapping,
            {"1": {"4": {"64K": {"out-ior-4-64K-x.txt": {"size": 3, "path": valid}}}}},
        )


class IorAggOutputGapTest(unittest.TestCase):
    """IorAggOutput on partial directories, its accessors and its CSV export."""

    def setUp(self) -> None:
        self.m_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.m_tmp.cleanup)
        self.m_root = self.m_tmp.name

    def testPartialLayoutLogsEachMissingPartAndKeepsEmptyEntries(self) -> None:
        date_dir = os.path.join(self.m_root, "1", "2023-07-21")
        touch(os.path.join(date_dir, "out-ior-4-64K-a.txt"))
        touch(os.path.join(date_dir, "out-ior-4-64K-b.txt"))

        agg = output.IorAggOutput(self.m_root)
        with patch.object(output.IorAggOutput, "_log_error") as log_error:
            agg_data = agg.getMap()

        messages = loggedMessages(log_error)
        for expected in (
            "node count not found in output directory",
            "stripe count not found in output directory",
            "stripe size not found in output directory",
            "number of files does not match node count",
            "number of simulation data does not match node count",
        ):
            self.assertIn(expected, messages)
        # Both rank logs are empty, so they carry no data
        self.assertEqual(agg_data["1"]["4"]["64K"], {})
        self.assertEqual(agg_data["1"]["4"]["1M"], [])
        self.assertEqual(agg_data["1"]["16"]["64K"], [])
        self.assertEqual(agg_data["2"]["4"]["64K"], [])
        self.assertEqual(agg.out_dir, self.m_root)
        self.assertIs(agg.agg_data, agg_data)

    def testExportCsvWritesRowsLinesAndText(self) -> None:
        agg = output.IorAggOutput(self.m_root)
        cases = (
            ("rows", [("a", "b"), ["1", "2"], "text  ", 5], "a,b\r\n1,2\r\ntext\n"),
            ("text", "x,y\n", "x,y\n"),
            ("other", None, ""),
        )
        for name, rows, expected in cases:
            with self.subTest(name):
                out_file = os.path.join(self.m_root, "new-dir", f"{name}.csv")
                agg.exportCsv(rows, out_file)
                with open(out_file, "r", encoding="utf-8", newline="") as f_f:
                    self.assertEqual(f_f.read(), expected)


class LsmioAggOutputGapTest(unittest.TestCase):
    """LsmioAggOutput accessors, partial metric records and the report-generation guards."""

    def setUp(self) -> None:
        self.m_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.m_tmp.cleanup)
        self.m_root = self.m_tmp.name

    @staticmethod
    def metrics(f_scale: float) -> Dict[str, object]:
        return {
            "max(MiB)/s": f_scale * 4.0,
            "min(MiB/s)": f_scale * 1.0,
            "mean(MiB/s)": f_scale * 2.0,
            "total(MiB)": f_scale * 10.0,
            "total(Ops)": f_scale * 20.0,
            "iteration": 3,
        }

    def aggregate(self, f_sim: Dict[str, object]) -> Dict[str, Dict[str, object]]:
        """Run _processAggFiles on one rank file whose parsed record is f_sim."""
        agg = output.LsmioAggOutput(self.m_root)
        files = {"rank-0": {"size": 1, "path": "unused"}}
        with patch("lsmiotool.lib.output.data.LsmioSingleRunData") as single:
            single.return_value.getMap.return_value = f_sim
            return agg._processAggFiles(files, "1")

    def testScaleAndAggDataAccessors(self) -> None:
        agg = output.LsmioAggOutput(self.m_root, f_scale=" Variants ")

        self.assertEqual(agg.scale, "variants")
        self.assertEqual(list(agg.getMap()), ["8"])
        self.assertIs(agg.agg_data, agg.getMap())
        self.assertIsNone(output.LsmioAggOutput(self.m_root).scale)

    def testRecordWithoutReadSideAggregatesOnlyWrites(self) -> None:
        result = self.aggregate({"write": self.metrics(1.0)})

        self.assertEqual(result["read"]["total(MiB)"], 0.0)
        self.assertEqual(result["read"]["iteration"], 0)
        self.assertEqual(result["write"]["total(MiB)"], 10.0)
        self.assertEqual(result["write"]["max(MiB)/s"], 4.0)
        self.assertEqual(result["write"]["iteration"], 3)

    def testRecordWithEmptyWriteSideAggregatesOnlyReads(self) -> None:
        result = self.aggregate({"read": self.metrics(2.0), "write": {}})

        self.assertEqual(result["read"]["total(Ops)"], 40.0)
        self.assertEqual(result["read"]["iteration"], 3)
        self.assertEqual(result["write"]["total(Ops)"], 0.0)
        self.assertEqual(result["write"]["iteration"], 0)

    def testUnlistableOutputDirectoryHasNoNodes(self) -> None:
        agg = output.LsmioAggOutput(os.path.join(self.m_root, "absent"))

        with patch.object(output.Console, "warning") as warning:
            self.assertEqual(agg._reportNodeCounts(), [])

        warning.assert_called_once()
        self.assertIn("Cannot list output directory", warning.call_args.args[0])

    def testIsBmtoolOutputDirNeedsNumericNodeDirectoryAndRegularFile(self) -> None:
        touch(os.path.join(self.m_root, "abc", "2026-10-07", "out-1.txt"))
        os.makedirs(os.path.join(self.m_root, "2", "2026-10-07", "out-2.txt"))
        self.assertFalse(output.isBmtoolOutputDir(self.m_root))

        touch(os.path.join(self.m_root, "4", "agg-4-1M-report.csv"))
        self.assertTrue(output.isBmtoolOutputDir(self.m_root))

    def testEnsureReportsWithoutLogsOrManifestGeneratesNothing(self) -> None:
        with patch.object(output, "regenerateLsmioReports") as regenerate:
            self.assertFalse(output.ensureLsmioReports(self.m_root))

        regenerate.assert_not_called()
        self.assertEqual(os.listdir(self.m_root), [])

    def testEnsureReportsLogsAFailedRegenerationAndReturnsFalse(self) -> None:
        touch(os.path.join(self.m_root, "1", "2026-10-07", "out-x.txt"))

        with (
            patch.object(
                output, "regenerateLsmioReports", side_effect=RuntimeError("boom")
            ),
            patch.object(output.Console, "warning") as warning,
        ):
            self.assertFalse(output.ensureLsmioReports(self.m_root))

        warning.assert_called_once()
        self.assertIn("Failed to generate report", warning.call_args.args[0])
        self.assertIn("boom", warning.call_args.args[0])

    def testStripeCountsLimitsAggregationAndSuppressesMissingStripeWarnings(
        self,
    ) -> None:
        """Off-Lustre runs pass f_stripe_counts=('1',) so missing stripe-4/16 logs do not warn."""
        from lsmiotool.lib.export import generateReports

        f_body = (
            "access,max(MiB)/s,min(MiB/s),mean(MiB/s),total(MiB),total(Ops),iter\n"
            "write,100.0,100.0,100.0,1024,1024,10\n"
            "read,200.0,200.0,200.0,1024,1024,10\n"
        )
        for f_block in ("1M", "64K", "8M"):
            f_path = os.path.join(
                self.m_root,
                "4",
                LAYOUT_DATE,
                f"out-native-1-{f_block}-{LAYOUT_DATE}-node000-0.txt",
            )
            os.makedirs(os.path.dirname(f_path), exist_ok=True)
            with open(f_path, "w", encoding="utf-8") as f_f:
                f_f.write(f_body)

        with patch.object(output.Console, "warning") as f_warning:
            self.assertTrue(generateReports(self.m_root, f_stripe_counts=("1",)))

        f_warning.assert_not_called()
        for f_block in ("1M", "64K", "8M"):
            self.assertTrue(
                os.path.isfile(
                    os.path.join(self.m_root, "4", f"agg-1-{f_block}-report.csv")
                )
            )
            for f_other in ("4", "16"):
                self.assertFalse(
                    os.path.isfile(
                        os.path.join(
                            self.m_root, "4", f"agg-{f_other}-{f_block}-report.csv"
                        )
                    )
                )
        f_report = os.path.join(self.m_root, "lsm-report.csv")
        self.assertTrue(os.path.isfile(f_report))
        with open(f_report, "r", encoding="utf-8") as f_f:
            f_rows = [f_line.strip() for f_line in f_f if f_line.strip()]
        self.assertTrue(any(f_row.startswith("4,1,1M,") for f_row in f_rows))

    def testAutoDetectsStripeOneMixedAndPartialLustreArchives(self) -> None:
        """f_stripe_counts=None auto-detects ('1',) for Cirrus-only, ('1','4','16') for mixed,
        and ('4','16') for partial Lustre archives."""
        f_body = (
            "access,max(MiB)/s,min(MiB/s),mean(MiB/s),total(MiB),total(Ops),iter\n"
            "write,100.0,100.0,100.0,1024,1024,10\n"
            "read,200.0,200.0,200.0,1024,1024,10\n"
        )

        # 1. Cirrus-only ('1') archive: aggregates agg-1-* with zero warnings
        f_cirrus_dir = os.path.join(self.m_root, "cirrus-only")
        for f_block in ("1M", "64K", "8M"):
            f_path = os.path.join(
                f_cirrus_dir,
                "4",
                LAYOUT_DATE,
                f"out-native-1-{f_block}-{LAYOUT_DATE}-node000-0.txt",
            )
            os.makedirs(os.path.dirname(f_path), exist_ok=True)
            with open(f_path, "w", encoding="utf-8") as f_f:
                f_f.write(f_body)
        with patch.object(output.Console, "warning") as f_warning:
            output.LsmioAggOutput(f_cirrus_dir).generateReports()
        f_warning.assert_not_called()
        for f_block in ("1M", "64K", "8M"):
            self.assertTrue(
                os.path.isfile(
                    os.path.join(f_cirrus_dir, "4", f"agg-1-{f_block}-report.csv")
                )
            )

        # 2. Mixed ('1' + '4') archive: detects ('1', '4', '16')
        f_mixed_dir = os.path.join(self.m_root, "mixed")
        for f_stripe in ("1", "4"):
            for f_block in ("1M", "64K", "8M"):
                f_path = os.path.join(
                    f_mixed_dir,
                    "4",
                    LAYOUT_DATE,
                    f"out-native-{f_stripe}-{f_block}-{LAYOUT_DATE}-node000-0.txt",
                )
                os.makedirs(os.path.dirname(f_path), exist_ok=True)
                with open(f_path, "w", encoding="utf-8") as f_f:
                    f_f.write(f_body)
        # Include a non-rank file and a non-existent node dir (via scale='small')
        with open(
            os.path.join(f_mixed_dir, "4", LAYOUT_DATE, "out-unrelated.txt"),
            "w",
            encoding="utf-8",
        ) as f_f:
            f_f.write("ignored\n")
        f_mixed_out = output.LsmioAggOutput(f_mixed_dir, f_scale="small")
        self.assertEqual(f_mixed_out._reportStripeCounts(["4", "999"]), ("1", "4", "16"))
        with patch.object(output.Console, "warning") as f_warning:
            output.LsmioAggOutput(f_mixed_dir).generateReports()
        self.assertEqual(
            [f_c.args[0] for f_c in f_warning.call_args_list if "16-" in f_c.args[0]],
            [
                f"No rank logs for 16-{f_b} in '{os.path.join(f_mixed_dir, '4')}'; "
                f"skipping agg-16-{f_b}-report.csv"
                for f_b in ("64K", "1M", "8M")
            ],
        )

        # 3. Partial Lustre ('4' only) archive: still warns on missing 16-*
        f_lustre_dir = os.path.join(self.m_root, "partial-lustre")
        for f_block in ("1M", "64K", "8M"):
            f_path = os.path.join(
                f_lustre_dir,
                "4",
                LAYOUT_DATE,
                f"out-native-4-{f_block}-{LAYOUT_DATE}-node000-0.txt",
            )
            os.makedirs(os.path.dirname(f_path), exist_ok=True)
            with open(f_path, "w", encoding="utf-8") as f_f:
                f_f.write(f_body)
        with patch.object(output.Console, "warning") as f_warning:
            output.LsmioAggOutput(f_lustre_dir).generateReports()
        f_warned = "\n".join(f_c.args[0] for f_c in f_warning.call_args_list)
        self.assertIn("No rank logs for 16-64K", f_warned)
        self.assertNotIn("No rank logs for 1-", f_warned)


if __name__ == "__main__":
    unittest.main()
