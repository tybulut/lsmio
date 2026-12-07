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

"""Tests of lsmiotool.lib.phasereport over logs in the real benchmark output format."""

import csv
import os
import tempfile
import unittest
from typing import Dict, List, Sequence, Tuple
from unittest.mock import MagicMock, patch

from lsmiotool.lib import phasereport
from lsmiotool.lib.phasereport import (
    EPOCPP_PHASE_REPORT_COLUMNS,
    LSM_PHASE_REPORT_FILE,
    PHASE_REPORT_COLUMNS,
    LegacyRow,
    epocppPhaseRows,
    parseRankLog,
    phaseRowsForSet,
    writePhaseReport,
)

PREFIX = "RocksDB Flush: false BLF: false"
BM_HEADER = [
    "access,max(MiB)/s,min(MiB/s),mean(MiB/s),total(MiB),total(Ops),iteration",
    "------,----------,----------,-----------,-----------,----------,----------",
]
BARRIER_HEADER = [" mpi-barrier: 1"]
ONE_MIB = 1024 * 1024
# A timeline is (7 MAX points, 7 MIN points, 4 spans) in the row order of lib/PhaseTimeline.cpp
Timeline = Tuple[List[int], List[int], List[int]]


def timeline(
    f_start: int,
    f_open: int = 2000,
    f_data: int = 1000000,
    f_close: int = 500000,
    f_delete: int = 50000,
) -> Timeline:
    """Return the timeline of one consistent rank (MIN == MAX) of a side that starts at f_start.

    openDone and closeDone each sit 100 us before the barrier exits that follow them.
    """
    f_after_open = f_start + f_open
    f_open_done = f_after_open - 100
    f_before_close = f_after_open + f_data
    f_after_close = f_before_close + f_close
    f_close_done = f_after_close - 100
    f_points = [
        f_start,
        f_open_done,
        f_after_open,
        f_before_close,
        f_close_done,
        f_after_close,
        f_after_close + f_delete,
    ]
    f_spans = [
        f_open_done - f_start,
        f_close_done - f_before_close,
        f_close_done - f_start,
        f_points[6] - f_start,
    ]
    return (f_points, list(f_points), f_spans)


def phaseRow(
    f_side: str, f_iteration: int, f_bytes: object, f_timeline: Timeline
) -> str:
    """Render a 'phase,' row as lib/PhaseTimeline.cpp formatPhaseRows prints it."""
    f_max, f_min, f_spans = f_timeline
    f_offsets = [f_o for f_pair in zip(f_max, f_min) for f_o in f_pair]
    return ",".join(
        ["phase", f_side, str(f_iteration), str(f_bytes)]
        + [str(f_o) for f_o in f_offsets + f_spans]
    )


def windowRow(f_us: int) -> Timeline:
    """Return a timeline whose legacy window (afterClose.max - afterOpen.max) is f_us."""
    return (
        [0, 0, 0, 0, f_us, f_us, f_us],
        [0, 0, 0, 0, f_us, f_us, f_us],
        [0, 0, 0, 0],
    )


def legacyRow(f_name: str, f_bytes: int, f_us: float) -> str:
    """Render an 'iwrite,'/'iread,' row for a duration, as lib/benchmark.cpp prints it."""
    f_bw = f_bytes / f_us / 1.024 / 1.024
    f_mib = f_bytes / ONE_MIB
    return f"{f_name},{f_bw:.2f},{f_bw:.2f},{f_bw:.2f},{f_mib:.2f},4096,1"


def legacyBlock(f_kind: str, f_prefix: str, f_rows: Sequence[str]) -> List[str]:
    """Render the Iteration-<kind> block and the Bench-<kind> block that follows it."""
    return (
        ["", f"Iteration-{f_kind}: {f_prefix}"]
        + BM_HEADER
        + list(f_rows)
        + ["", f"Bench-{f_kind}: {f_prefix}"]
        + BM_HEADER
        + [f"{f_kind.lower()},1.00,1.00,1.00,1.00,1,1"]
    )


def rankLogLines(
    f_suites: Sequence[Tuple[str, Sequence[str], Sequence[str], Sequence[str]]],
    f_header: Sequence[str] = BARRIER_HEADER,
) -> List[str]:
    """Render a log: header, legacy blocks per suite, then the Phases: blocks.

    Each suite is (prefix, iwrite rows, iread rows, phase rows).
    """
    f_lines = list(f_header) + ["", "BENCHMARK RESULTS: "]
    for f_prefix, f_writes, f_reads, _ in f_suites:
        f_lines += legacyBlock("WRITE", f_prefix, f_writes)
        f_lines += legacyBlock("READ", f_prefix, f_reads)
    for f_prefix, _, _, f_phases in f_suites:
        f_lines += ["", f"Phases: {f_prefix}"] + list(f_phases)
    return f_lines


def sampleSuite(
    f_prefix: str = PREFIX,
    f_iterations: int = 2,
    f_bytes: int = 100 * ONE_MIB,
    f_skew_us: int = 300,
) -> Tuple[str, List[str], List[str], List[str]]:
    """Return a suite whose legacy rows agree with its phase windows up to f_skew_us."""
    f_writes, f_reads, f_phases = [], [], []
    for f_iteration in range(f_iterations):
        f_write = timeline(10000 + f_iteration * 4000000)
        f_read = timeline(f_write[0][6] + 100000)
        f_phases += [
            phaseRow("write", f_iteration, f_bytes, f_write),
            phaseRow("read", f_iteration, f_bytes, f_read),
        ]
        f_writes.append(
            legacyRow("iwrite", f_bytes, f_write[0][5] - f_write[0][2] - f_skew_us)
        )
        f_reads.append(
            legacyRow("iread", f_bytes, f_read[0][5] - f_read[0][2] - f_skew_us)
        )
    return (f_prefix, f_writes, f_reads, f_phases)


def exactInterval(f_bw_text: str, f_mib_text: str) -> Tuple[float, float]:
    """Return the durations that print as these two-decimal bw and MiB (NB18)."""
    f_bw, f_mib = float(f_bw_text), float(f_mib_text)
    return (
        (f_mib - 0.005) / (f_bw + 0.005) * 10**6,
        (f_mib + 0.005) / (f_bw - 0.005) * 10**6,
    )


class PhaseReportTest(unittest.TestCase):
    """Parsing, windows, legacy cross-check, set rules and the CSV writer."""

    m_temp_dir: tempfile.TemporaryDirectory

    def setUp(self) -> None:
        self.m_temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.m_temp_dir.cleanup)

    def writeLog(self, f_name: str, f_lines: Sequence[str]) -> str:
        """Write a rank log under the temp dir and return its path."""
        f_path = os.path.join(self.m_temp_dir.name, f_name)
        os.makedirs(os.path.dirname(f_path), exist_ok=True)
        with open(f_path, "w", encoding="utf-8") as f_f:
            f_f.write("\n".join(f_lines) + "\n")
        return f_path

    def setRows(
        self, f_lines: Sequence[str], f_nodes: str = "4"
    ) -> Tuple[List[Dict[str, str]], MagicMock]:
        """Return the rows of a one-log set and the mocked Console.warning."""
        f_path = self.writeLog("rank_0.log", f_lines)
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_rows = phaseRowsForSet(f_nodes, "4", "1M", [f_path], self.m_temp_dir.name)
        return f_rows, f_warn

    # ---- parsing ----

    def testHeaderValuesAndMpiDisabled(self) -> None:
        # leveldbCloseFlush is ignored; durability, rankShift* and globalFlush are read (first occurrence wins)
        f_parsed = parseRankLog(
            [
                " MPI: Enabled",
                " mpi-barrier: 1",
                " durability: page-cache",
                " rankShift: 1",
                " rankShiftNodes: simulated:3",
                " rankShiftSource: 1",
                " rankShiftSelfRanks: 0",
                " rankShiftSameHostRanks: 1",
                " rankShiftDelay: 10",
                " globalFlush: 1",
                " perRankPath: 1",
                " rocksdbVersion: 9.11.2",
                " leveldbVersion: 1.23",
                " leveldbCloseFlush: 0",
                " durability: engine",
            ]
        )
        self.assertEqual(
            f_parsed.m_headers,
            {
                "mpi-barrier": "1",
                "durability": "page-cache",
                "rankShift": "1",
                "rankShiftNodes": "simulated:3",
                "rankShiftSelfRanks": "0",
                "rankShiftSameHostRanks": "1",
                "rankShiftDelay": "10",
                "globalFlush": "1",
                "perRankPath": "1",
                "rocksdbVersion": "9.11.2",
                "leveldbVersion": "1.23",
            },
        )
        self.assertFalse(f_parsed.m_mpi_disabled)
        self.assertFalse(f_parsed.hasRecords())
        self.assertTrue(parseRankLog(["MPI: Disabled"]).m_mpi_disabled)

    def testBlocksAndPrefixWhitespace(self) -> None:
        f_bytes = 100 * ONE_MIB
        f_parsed = parseRankLog(
            [
                "Phases: RocksDB Flush: false BLF: false ",
                phaseRow("write", 0, f_bytes, timeline(0)),
                "",
                "Phases:   Native Flush: true BLF: false",
                phaseRow("read", 3, f_bytes, timeline(5)),
            ]
        )
        self.assertEqual(f_parsed.m_blocks, [PREFIX, "Native Flush: true BLF: false"])
        self.assertEqual(list(f_parsed.m_records[PREFIX]), [(0, "write")])
        f_record = f_parsed.m_records["Native Flush: true BLF: false"][(3, "read")]
        self.assertEqual(f_record.bytes_text, str(f_bytes))
        self.assertEqual(
            (f_record.max_us[0], f_record.max_us[6]),
            (5, 5 + 2000 + 1000000 + 500000 + 50000),
        )
        self.assertEqual(f_record.min_us, f_record.max_us)
        self.assertEqual(f_record.span_us, (1900, 499900, 1501900, 1552000))
        self.assertEqual(
            set(f_parsed.recordSet()),
            {(PREFIX, 0, "write"), ("Native Flush: true BLF: false", 3, "read")},
        )

    def testMalformedRowsAreSkippedWithWarning(self) -> None:
        f_good = phaseRow("write", 0, 1024, timeline(0))
        f_fields = f_good.split(",")
        self.assertEqual(len(f_fields), 22)

        def variant(f_index: int, f_value: str) -> str:
            return ",".join(f_fields[:f_index] + [f_value] + f_fields[f_index + 1 :])

        f_bad_rows = [
            "phase,write,0,1024,1,2,3,4,5",  # the 9-field row of older binaries
            ",".join(f_fields[:21]),  # 21 fields
            ",".join(f_fields + ["7"]),  # 23 fields
            variant(1, "erase"),  # unknown side
            variant(2, "x"),  # iteration not an integer
            variant(3, "12k"),  # bytes not a number
            variant(10, "three"),  # offset not an integer
            variant(19, "4.5"),  # span not an integer
            variant(4, "-9999999"),  # MAX below MIN at beforeOpen
            variant(18, "-1"),  # negative span
        ]
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_parsed = parseRankLog(["Phases: p"] + f_bad_rows + [f_good], "rank_0.log")
        self.assertEqual(f_warn.call_count, len(f_bad_rows))
        for f_call, f_row in zip(f_warn.call_args_list, f_bad_rows):
            self.assertIn("malformed phase row skipped", f_call.args[0])
            self.assertIn(f_row, f_call.args[0])
            self.assertIn("rank_0.log", f_call.args[0])
        self.assertEqual(list(f_parsed.m_records["p"]), [(0, "write")])

    def testNegativeOffsetsAndFractionalBytesParse(self) -> None:
        f_parsed = parseRankLog(
            ["Phases: p", "phase,read,0,1024.5,-5,-9,0,0,0,0,0,0,0,0,0,0,7,-3,1,2,3,4"]
        )
        f_record = f_parsed.m_records["p"][(0, "read")]
        self.assertEqual(f_record.bytes_text, "1024.5")
        self.assertEqual((f_record.max_us[0], f_record.min_us[0]), (-5, -9))
        self.assertEqual((f_record.max_us[6], f_record.min_us[6]), (7, -3))
        self.assertEqual(f_record.span_us, (1, 2, 3, 4))

    def testRowBeforeAnyBlockIsIgnoredWithWarning(self) -> None:
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_parsed = parseRankLog([phaseRow("write", 0, 1024, timeline(0))])
        self.assertEqual(f_warn.call_count, 1)
        self.assertIn("before any 'Phases:' block", f_warn.call_args.args[0])
        self.assertFalse(f_parsed.hasRecords())
        self.assertEqual(f_parsed.m_blocks, [])

    def testRepeatedBlockAndRepeatedRecordKeepTheFirst(self) -> None:
        f_first = phaseRow("write", 0, 1024, timeline(0))
        f_other = phaseRow("write", 0, 2048, timeline(50))
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_parsed = parseRankLog(
                [
                    "Phases: p",
                    f_first,
                    f_other,  # same (iteration, side): skipped, one warning
                    "Phases: q",
                    phaseRow("read", 1, 1024, timeline(0)),
                    "Phases: p ",  # same prefix again: whole block skipped, one warning
                    phaseRow("write", 7, 1024, timeline(0)),
                    "Phases: p",
                ]
            )
        self.assertEqual(f_warn.call_count, 3)
        self.assertIn("repeated phase row skipped", f_warn.call_args_list[0].args[0])
        self.assertIn(
            "repeated 'Phases: p' block ignored", f_warn.call_args_list[1].args[0]
        )
        self.assertEqual(f_parsed.m_blocks, ["p", "q"])
        self.assertEqual(f_parsed.m_records["p"][(0, "write")].bytes_text, "1024")
        self.assertEqual(list(f_parsed.m_records["p"]), [(0, "write")])

    def testLegacyBlockStaysOpenAcrossHeaderLines(self) -> None:
        f_parsed = parseRankLog(
            legacyBlock(
                "WRITE",
                PREFIX + " ",
                [
                    "iwrite,66.67,66.67,66.67,100.00,4096,1",
                    "iwrite,50.00,50.00,50.00,100.00,4096,1",
                ],
            )
            + legacyBlock("READ", PREFIX, ["iread,10.00,10.00,10.00,20.00,4096,1"])
            + ["iwrite,1.00,1.00,1.00,1.00,1,1"]  # after Bench-READ: no block is open
        )
        self.assertEqual(
            f_parsed.m_legacy[("write", PREFIX)],
            [LegacyRow(66.67, 100.0), LegacyRow(50.0, 100.0)],
        )
        self.assertEqual(f_parsed.m_legacy[("read", PREFIX)], [LegacyRow(10.0, 20.0)])

    def testLegacyBlockClosesAtNextBlockHeaderAndKeepsItsOwnSide(self) -> None:
        f_parsed = parseRankLog(
            [
                "Iteration-WRITE: a",
                "iwrite,1.00,1.00,1.00,2.00,1,1",
                "iread,9.00,9.00,9.00,9.00,1,1",  # a read row inside a WRITE block
                "Phases: b",  # the next block header closes the legacy block
                "iwrite,3.00,3.00,3.00,3.00,1,1",
            ]
        )
        self.assertEqual(f_parsed.m_legacy, {("write", "a"): [LegacyRow(1.0, 2.0)]})

    def testUnreadableLegacyRowsKeepTheirPlace(self) -> None:
        f_parsed = parseRankLog(
            [
                "Iteration-READ: a",
                "iread,short",
                "iread,x,x,x,2.00,1,1",
                "iread,2.00,2.00,2.00,y,1,1",
            ]
        )
        self.assertEqual(
            f_parsed.m_legacy[("read", "a")],
            [LegacyRow(None, None), LegacyRow(None, 2.0), LegacyRow(2.0, None)],
        )

    def testRepeatedLegacyBlockKeepsTheFirst(self) -> None:
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_parsed = parseRankLog(
                [
                    "Iteration-WRITE: a",
                    "iwrite,1.00,1.00,1.00,2.00,1,1",
                    "Iteration-WRITE: a",
                    "iwrite,5.00,5.00,5.00,5.00,1,1",
                ]
            )
        self.assertEqual(f_warn.call_count, 1)
        self.assertIn(
            "repeated 'Iteration-WRITE: a' block ignored", f_warn.call_args.args[0]
        )
        self.assertEqual(f_parsed.m_legacy[("write", "a")], [LegacyRow(1.0, 2.0)])

    # ---- windows ----

    def testWindowsAndMibPerSecondOnAHandComputedRecord(self) -> None:
        # 100 MiB; open 2000 us, data 1 s, close 0.5 s, delete 50 ms
        f_rows, f_warn = self.setRows(
            rankLogLines(
                [
                    (
                        PREFIX,
                        [legacyRow("iwrite", 100 * ONE_MIB, 1500000)],
                        [legacyRow("iread", 100 * ONE_MIB, 1500000)],
                        [
                            phaseRow("write", 0, 100 * ONE_MIB, timeline(1000)),
                            phaseRow("read", 0, 100 * ONE_MIB, timeline(1558000)),
                        ],
                    )
                ]
            )
        )
        f_warn.assert_not_called()
        self.assertEqual(len(f_rows), 2)
        f_write, f_read = f_rows
        self.assertEqual(
            {f_k: f_write[f_k] for f_k in PHASE_REPORT_COLUMNS[:7]},
            {
                "nodes": "4",
                "stripe": "4",
                "block": "1M",
                "prefix": PREFIX,
                "iteration": "0",
                "side": "write",
                "bytes": "104857600",
            },
        )
        # points: start 1000, openDone and closeDone 100 us before their barrier exits
        self.assertEqual(
            [f_write[f_c] for f_c in PHASE_REPORT_COLUMNS[7:21]],
            [str(f_v) for f_v in (1000, 1000, 2900, 2900, 3000, 3000, 1003000, 1003000)]
            + [
                str(f_v)
                for f_v in (1502900, 1502900, 1503000, 1503000, 1553000, 1553000)
            ],
        )
        f_windows = [
            ("full", "1552000", "64.43"),
            ("open", "2000", "50000.00"),
            ("open_done", "1900", "52631.58"),
            ("data", "1000000", "100.00"),
            ("close", "500000", "200.00"),
            ("close_done", "499900", "200.04"),
            ("delete", "50000", "2000.00"),
            ("legacy", "1500000", "66.67"),
            ("run", "1502000", "66.58"),
            ("run_done", "1501900", "66.58"),
        ]
        self.assertEqual(
            [
                (f_n, f_write[f"{f_n}_us"], f_write[f"{f_n}_mibs"])
                for f_n, _, _ in f_windows
            ],
            f_windows,
        )
        self.assertEqual(f_read["side"], "read")
        self.assertEqual(f_write["legacy_check"], "ok")
        self.assertEqual(f_write["source_log"], "rank_0.log")

    def testZeroAndNegativeWindowsHaveNoMibPerSecond(self) -> None:
        f_rows, _ = self.setRows(
            [
                "Phases: p",
                # open 0 us, data -4 us, close 10 us, delete 0 us; spans 0, 10, 6, 6
                "phase,write,0,1048576,100,100,100,100,100,100,96,96,106,106,106,106,106,106,0,10,6,6",
            ]
        )
        f_row = f_rows[0]
        self.assertEqual((f_row["open_us"], f_row["open_mibs"]), ("0", ""))
        self.assertEqual((f_row["full_us"], f_row["full_mibs"]), ("6", "166666.67"))
        self.assertEqual((f_row["open_done_us"], f_row["open_done_mibs"]), ("0", ""))
        self.assertEqual((f_row["data_us"], f_row["data_mibs"]), ("-4", ""))
        self.assertEqual((f_row["delete_us"], f_row["delete_mibs"]), ("0", ""))
        self.assertEqual((f_row["close_us"], f_row["close_mibs"]), ("10", "100000.00"))
        self.assertEqual((f_row["legacy_us"], f_row["legacy_mibs"]), ("6", "166666.67"))

    def testReadRowWindowsDoNotDependOnTheWriteRow(self) -> None:
        f_read = phaseRow("read", 0, 1024, timeline(5000))
        f_with, _ = self.setRows(
            ["Phases: p", phaseRow("write", 0, 1024, timeline(0)), f_read]
        )
        f_alone, _ = self.setRows(["Phases: p", f_read])
        self.assertEqual([f_r["side"] for f_r in f_with], ["write", "read"])
        self.assertEqual(len(f_alone), 1)
        self.assertEqual(f_with[1], f_alone[0])
        for f_window in (
            "full",
            "open",
            "open_done",
            "data",
            "close",
            "close_done",
            "delete",
            "legacy",
            "run",
            "run_done",
        ):
            self.assertNotEqual(f_alone[0][f"{f_window}_us"], "")

    def testAllPointsAndWindowsOnARecordWithMinBelowMax(self) -> None:
        # real origin: write afterOpen is 0 and the earlier points are negative; every point has
        # MIN < MAX and no span equals a difference of two of its points
        f_max = [-480, -210, 0, 1000, 2100, 2400, 2700]
        f_min = [-520, -260, 0, 900, 2000, 2380, 2600]
        f_row = ",".join(
            ["phase", "write", "0", "1048576"]
            + [str(f_v) for f_pair in zip(f_max, f_min) for f_v in f_pair]
            + ["230", "1150", "2570", "3190"]
        )
        f_rows, f_warn = self.setRows(["Phases: p", f_row])
        f_warn.assert_not_called()
        f_out = f_rows[0]
        self.assertEqual(
            [f_out[f_c] for f_c in PHASE_REPORT_COLUMNS[7:21]],
            [
                "-480",
                "-520",
                "-210",
                "-260",
                "0",
                "0",
                "1000",
                "900",
                "2100",
                "2000",
                "2400",
                "2380",
                "2700",
                "2600",
            ],
        )
        f_expect = {
            "full": 3190,  # fullSpan
            "open": 520,  # afterOpen.max - beforeOpen.min = 0 + 520
            "open_done": 230,  # openSpan
            "data": 1000,  # beforeClose.max - afterOpen.min
            "close": 1500,  # afterClose.max - beforeClose.min = 2400 - 900
            "close_done": 1150,  # closeSpan
            "delete": 320,  # afterDelete.max - afterClose.min = 2700 - 2380
            "legacy": 2400,  # afterClose.max - afterOpen.max
            "run": 2920,  # afterClose.max - beforeOpen.min = 2400 + 520
            "run_done": 2570,  # runSpan
        }
        self.assertEqual(
            {f_k: f_out[f"{f_k}_us"] for f_k in f_expect},
            {f_k: str(f_v) for f_k, f_v in f_expect.items()},
        )
        self.assertEqual(f_expect["run"], f_expect["open"] + f_expect["legacy"])
        self.assertEqual(f_out["open_done_mibs"], f"{1048576 / 230 / 1.048576:.2f}")

    def testPhaseReportColumnsOrder(self) -> None:
        f_columns = PHASE_REPORT_COLUMNS
        self.assertEqual(len(f_columns), 54)
        self.assertEqual(len(set(f_columns)), 54)
        self.assertEqual(
            f_columns[:7],
            ("nodes", "stripe", "block", "prefix", "iteration", "side", "bytes"),
        )
        self.assertEqual(
            f_columns[7:21],
            (
                "before_open_max_us",
                "before_open_min_us",
                "open_done_max_us",
                "open_done_min_us",
                "after_open_max_us",
                "after_open_min_us",
                "before_close_max_us",
                "before_close_min_us",
                "close_done_max_us",
                "close_done_min_us",
                "after_close_max_us",
                "after_close_min_us",
                "after_delete_max_us",
                "after_delete_min_us",
            ),
        )
        f_windows = (
            "full",
            "open",
            "open_done",
            "data",
            "close",
            "close_done",
            "delete",
            "legacy",
            "run",
            "run_done",
        )
        self.assertEqual(f_columns[21:31], tuple(f"{f_w}_us" for f_w in f_windows))
        self.assertEqual(f_columns[31:41], tuple(f"{f_w}_mibs" for f_w in f_windows))
        self.assertEqual(
            f_columns[41:],
            (
                "legacy_row_us",
                "legacy_check",
                "durability",
                "rank_shift",
                "rank_shift_nodes",
                "rank_shift_self_ranks",
                "rank_shift_same_host_ranks",
                "per_rank_path",
                "rocksdb_version",
                "leveldb_version",
                "rank_shift_delay_s",
                "global_flush",
                "source_log",
            ),
        )
        for f_removed in ("gap_us", "leveldb_close_flush"):
            self.assertNotIn(f_removed, f_columns)

    # ---- legacy cross-check ----

    def checkResults(
        self, f_lines: Sequence[str]
    ) -> Tuple[List[Tuple[str, str]], MagicMock]:
        """Return (legacy_row_us, legacy_check) per row and the mocked Console.warning."""
        f_rows, f_warn = self.setRows(f_lines)
        return [(f_r["legacy_row_us"], f_r["legacy_check"]) for f_r in f_rows], f_warn

    def testCrossCheckOkWithinToleranceAndMismatchOutside(self) -> None:
        f_bytes = 100 * ONE_MIB
        f_window_us = 1500000
        f_suite = sampleSuite(f_iterations=1, f_bytes=f_bytes)
        # the fixture's row decodes to ~1499700 us: well inside the exact interval plus 1 ms
        f_fields = f_suite[1][0].split(",")
        f_low, f_high = exactInterval(f_fields[1], f_fields[4])
        self.assertLess(f_low - 1000 + 100, f_window_us)
        self.assertGreater(f_high + 1000 - 100, f_window_us)
        f_results, f_warn = self.checkResults(rankLogLines([f_suite]))
        self.assertEqual([f_r[1] for f_r in f_results], ["ok", "ok"])
        self.assertEqual(f_results[0][0], str(round(100 * 10**6 / float(f_fields[1]))))
        f_warn.assert_not_called()

        # 50 ms apart: far outside the interval plus 1 ms; one warning for the set
        f_bad = (
            PREFIX,
            [legacyRow("iwrite", f_bytes, f_window_us - 50000)],
            [f_suite[2][0]],
            f_suite[3][:2],
        )
        f_bad_fields = f_bad[1][0].split(",")
        _, f_bad_high = exactInterval(f_bad_fields[1], f_bad_fields[4])
        self.assertGreater(f_window_us, f_bad_high + 1000 + 1000)
        f_results, f_warn = self.checkResults(rankLogLines([f_bad]))
        self.assertEqual([f_r[1] for f_r in f_results], ["mismatch", "ok"])
        self.assertEqual(f_warn.call_count, 1)
        self.assertIn("disagrees with its iwrite/iread rows", f_warn.call_args.args[0])

    def testCrossCheckAtLowBandwidthUsesTheRoundingInterval(self) -> None:
        # 1 MiB in about 1 s prints bw 1.00 and MiB 1.00: each rounds by up to 0.005
        f_row = legacyRow("iwrite", ONE_MIB, 1000000)
        f_fields = f_row.split(",")
        self.assertEqual((f_fields[1], f_fields[4]), ("1.00", "1.00"))
        f_low, f_high = exactInterval("1.00", "1.00")
        self.assertAlmostEqual(f_high - 10**6, 10050.1, delta=1)

        def results(f_legacy_us: int) -> str:
            f_lines = [
                " mpi-barrier: 1",
                "Iteration-WRITE: p",
                f_row,
                "Phases: p",
                phaseRow("write", 0, ONE_MIB, windowRow(f_legacy_us)),
            ]
            return self.checkResults(f_lines)[0][0][1]

        self.assertTrue(f_low < 1005000 < f_high)
        self.assertEqual(results(1005000), "ok")  # inside the interval
        self.assertTrue(f_high < 1010500 < f_high + 1000 - 400)
        self.assertEqual(
            results(1010500), "ok"
        )  # above the interval, inside the 1 ms slack
        self.assertLess(f_high + 1000 + 3000, 1030000)
        self.assertEqual(results(1030000), "mismatch")

    def legacyCheckFor(self, f_row: str, f_legacy_us: int) -> str:
        """Return the legacy_check of one write record with that window against one legacy row."""
        f_lines = [
            " mpi-barrier: 1",
            "Iteration-WRITE: p",
            f_row,
            "Phases: p",
            phaseRow("write", 0, ONE_MIB, windowRow(f_legacy_us)),
        ]
        return self.checkResults(f_lines)[0][0][1]

    def testCrossCheckBoundariesOfTheRoundingIntervalPlusSlack(self) -> None:
        f_row = "iwrite,1.00,1.00,1.00,1.00,1,1"
        f_low, f_high = exactInterval("1.00", "1.00")
        # lo = 0.995e6/1.005 = 990049.75 us and hi = 1.005e6/0.995 = 1010050.25 us
        self.assertAlmostEqual(f_low, 990049.75, delta=0.01)
        self.assertAlmostEqual(f_high, 1010050.25, delta=0.01)
        # the window is an integer: the accepted range is [989049.75, 1011050.25]
        self.assertEqual(
            self.legacyCheckFor(f_row, 1011050), "ok"
        )  # just inside, above
        self.assertEqual(
            self.legacyCheckFor(f_row, 1011051), "mismatch"
        )  # just outside, above
        self.assertEqual(self.legacyCheckFor(f_row, 989050), "ok")  # just inside, below
        self.assertEqual(
            self.legacyCheckFor(f_row, 989049), "mismatch"
        )  # just outside, below

    def testCrossCheckSlowLongSideIsOkWhereTheOldFormulaMismatched(self) -> None:
        # bw 0.10 MiB/s over 1.00 MiB: the old tolerance was 1e7 x (0.005/0.1 + 0.005/1) + 1000
        # = 551000 us, but the figures allow durations up to 1.005e6/0.095 = 10578947 us
        f_row = "iwrite,0.10,0.10,0.10,1.00,1,1"
        f_low, f_high = exactInterval("0.10", "1.00")
        self.assertAlmostEqual(f_high, 10578947.37, delta=0.01)
        f_window_us = 10570000
        self.assertGreater(f_window_us - 10**7, 551000)  # the old formula said mismatch
        self.assertLess(f_window_us, f_high)
        self.assertEqual(self.legacyCheckFor(f_row, f_window_us), "ok")
        self.assertEqual(
            self.legacyCheckFor(f_row, 10579947), "ok"
        )  # hi + 1000, inside
        self.assertEqual(
            self.legacyCheckFor(f_row, 10579948), "mismatch"
        )  # just outside
        self.assertAlmostEqual(f_low, 9476190.48, delta=0.01)
        self.assertEqual(self.legacyCheckFor(f_row, 9475191), "ok")  # lo - 1000, inside
        self.assertEqual(
            self.legacyCheckFor(f_row, 9475190), "mismatch"
        )  # just outside

    def testCrossCheckUnboundedAboveWhenBandwidthCanRoundFromZero(self) -> None:
        # a figure within half a step of 0 allows any long duration; MiB below half a step
        # allows a zero duration (the Python parser reads any number, the binaries print 2 decimals)
        f_row = "iwrite,0.004,0.004,0.004,0.004,1,1"
        self.assertEqual(self.legacyCheckFor(f_row, 900000000), "ok")
        self.assertEqual(self.legacyCheckFor(f_row, 0), "ok")
        self.assertEqual(
            self.checkResults(
                [
                    " mpi-barrier: 1",
                    "Iteration-WRITE: p",
                    "iwrite,0.00,0.00,0.00,1.00,1,1",
                    "Phases: p",
                    phaseRow("write", 0, ONE_MIB, windowRow(5)),
                ]
            )[0][0],
            ("", "n/a"),
        )

    def testCrossCheckUnpairedOnCountMismatch(self) -> None:
        f_suite = sampleSuite(f_iterations=2)
        f_short = (f_suite[0], f_suite[1][:1], f_suite[2], f_suite[3])
        f_results, f_warn = self.checkResults(rankLogLines([f_short]))
        # records in order: write 0, read 0, write 1, read 1; only the write side is short
        self.assertEqual(
            f_results,
            [
                ("", "unpaired"),
                (f_results[1][0], "ok"),
                ("", "unpaired"),
                (f_results[3][0], "ok"),
            ],
        )
        self.assertNotEqual(f_results[1][0], "")
        f_warn.assert_not_called()

    def testCrossCheckNotApplicableWithoutBarriers(self) -> None:
        f_suite = sampleSuite(f_iterations=1)
        for f_header in (
            [],
            [" mpi-barrier: 0"],
            [" mpi-barrier: 0", " perRankPath: 0"],
        ):
            f_results, _ = self.checkResults(rankLogLines([f_suite], f_header))
            self.assertEqual(f_results, [("", "n/a"), ("", "n/a")])

    def testSynchronisationLineDoesNotChangeTheLsmioCheck(self) -> None:
        # an lsmio log keeps the 'legacy' window and its barrier rule whatever
        # an EPOC++ 'Synchronisation:' line says
        f_suite = sampleSuite(f_iterations=1)
        f_lines = rankLogLines([f_suite])
        f_lines.insert(
            1, "Synchronisation: none (no -m): the ranks were not synchronised"
        )
        f_results, f_warn = self.checkResults(f_lines)
        self.assertEqual([f_r[1] for f_r in f_results], ["ok", "ok"])
        f_warn.assert_not_called()
        f_off = rankLogLines([f_suite], [" mpi-barrier: 0"])
        f_off.insert(1, "Synchronisation: -m: every timed dump runs MPI_Barrier")
        f_results, _ = self.checkResults(f_off)
        self.assertEqual(f_results, [("", "n/a"), ("", "n/a")])

    def testCrossCheckRunsWithMpiDisabled(self) -> None:
        f_results, _ = self.checkResults(
            rankLogLines(
                [sampleSuite(f_iterations=1)], ["MPI: Disabled", " mpi-barrier: 0"]
            )
        )
        self.assertEqual([f_r[1] for f_r in f_results], ["ok", "ok"])

    def testCrossCheckNotApplicableForZeroOrUnreadableRows(self) -> None:
        f_suite = sampleSuite(f_iterations=1)
        f_zero = (
            f_suite[0],
            ["iwrite,0.00,0.00,0.00,100.00,4096,1"],
            ["iread,10.00,10.00,10.00,0.00,4096,1"],
            f_suite[3],
        )
        f_results, f_warn = self.checkResults(rankLogLines([f_zero]))
        self.assertEqual(f_results, [("", "n/a"), ("", "n/a")])
        f_broken = (f_suite[0], ["iwrite,short"], ["iread,x,x,x,x,1,1"], f_suite[3])
        f_results, f_warn = self.checkResults(rankLogLines([f_broken]))
        self.assertEqual(f_results, [("", "n/a"), ("", "n/a")])
        f_warn.assert_not_called()

    def testBlocksPairWithTheirOwnPrefix(self) -> None:
        f_a = sampleSuite("Native Flush: false BLF: false", 1)
        f_b = sampleSuite("RocksDB Flush: true BLF: false", 2)
        f_rows, f_warn = self.setRows(rankLogLines([f_a, f_b]))
        f_warn.assert_not_called()
        self.assertEqual(
            [
                (f_r["prefix"], f_r["iteration"], f_r["side"], f_r["legacy_check"])
                for f_r in f_rows
            ],
            [(f_a[0], "0", "write", "ok"), (f_a[0], "0", "read", "ok")]
            + [
                (f_b[0], str(f_i), f_s, "ok")
                for f_i in (0, 1)
                for f_s in ("write", "read")
            ],
        )

    # ---- header columns ----

    def testHeaderColumns(self) -> None:
        f_header = BARRIER_HEADER + [
            " perRankPath: 1",
            " rocksdbVersion: 9.11.2",
            " leveldbVersion: 1.23",
            " durability: engine",
            " rankShift: 1",
            " rankShiftNodes: simulated:3",
            " rankShiftSelfRanks: 0",
            " rankShiftSameHostRanks: 2",
            " rankShiftDelay: 10",
            " globalFlush: 1",
        ]
        f_rows, f_warn = self.setRows(
            rankLogLines([sampleSuite(f_iterations=1)], f_header)
        )
        f_warn.assert_not_called()
        f_row = f_rows[0]
        self.assertEqual(
            [f_row[f_c] for f_c in PHASE_REPORT_COLUMNS[43:]],
            [
                "engine",
                "1",
                "simulated:3",
                "0",
                "2",
                "1",
                "9.11.2",
                "1.23",
                "10",
                "1",
                "rank_0.log",
            ],
        )
        self.assertEqual(len(PHASE_REPORT_COLUMNS), 54)

        # Without rankShift (0 or absent), shift detail columns stay empty
        f_unshifted, _ = self.setRows(
            rankLogLines(
                [sampleSuite(f_iterations=1)],
                BARRIER_HEADER
                + [" rankShift: 0", " rankShiftNodes: shared", " rankShiftDelay: 60"],
            )
        )
        self.assertEqual(f_unshifted[0]["rank_shift"], "0")
        for f_col in (
            "rank_shift_nodes",
            "rank_shift_self_ranks",
            "rank_shift_same_host_ranks",
            "rank_shift_delay_s",
        ):
            self.assertEqual(f_unshifted[0][f_col], "")

    def testHeaderColumnsEmptyWithoutTheLines(self) -> None:
        f_rows, _ = self.setRows(
            rankLogLines([sampleSuite(f_iterations=1)], BARRIER_HEADER)
        )
        for f_column in (
            "durability",
            "rank_shift",
            "rank_shift_nodes",
            "rank_shift_self_ranks",
            "rank_shift_same_host_ranks",
            "per_rank_path",
            "rocksdb_version",
            "leveldb_version",
            "rank_shift_delay_s",
            "global_flush",
        ):
            self.assertEqual(f_rows[0][f_column], "")

    # ---- set rules ----

    def testSourceLogIsTheFirstLogWithRows(self) -> None:
        f_suite = sampleSuite(f_iterations=1)
        f_empty = self.writeLog(
            "a/rank_0.log", [" mpi-barrier: 1", "BENCHMARK RESULTS: "]
        )
        f_first = self.writeLog("b/rank_1.log", rankLogLines([f_suite]))
        f_second = self.writeLog("c/rank_2.log", rankLogLines([f_suite]))
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_rows = phaseRowsForSet(
                "4", "4", "1M", [f_empty, f_first, f_second], self.m_temp_dir.name
            )
        f_warn.assert_not_called()
        self.assertEqual({f_r["source_log"] for f_r in f_rows}, {"b/rank_1.log"})
        self.assertEqual(len(f_rows), 2)
        with patch.object(phasereport.Console, "warning") as f_warn:
            self.assertEqual(
                phaseRowsForSet("4", "4", "1M", [f_empty], self.m_temp_dir.name), []
            )
            self.assertEqual(
                phaseRowsForSet("4", "4", "1M", [], self.m_temp_dir.name), []
            )
        f_warn.assert_not_called()

    def testDisagreeingPrinterGivesOneWarningAndKeepsTheSourceValues(self) -> None:
        f_suite = sampleSuite(f_iterations=1)
        f_other = (
            f_suite[0],
            f_suite[1],
            f_suite[2],
            [phaseRow("write", 0, 100 * ONE_MIB, timeline(99999))] + f_suite[3][1:],
        )
        f_source = self.writeLog("n/rank_0.log", rankLogLines([f_suite]))
        f_agree = self.writeLog("n/rank_1.log", rankLogLines([f_suite]))
        f_differ_1 = self.writeLog("n/rank_2.log", rankLogLines([f_other]))
        f_differ_2 = self.writeLog("n/rank_3.log", rankLogLines([f_other]))
        f_fewer = self.writeLog(
            "n/rank_4.log",
            rankLogLines([(f_suite[0], f_suite[1], f_suite[2], f_suite[3][:1])]),
        )
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_agreed_rows = phaseRowsForSet(
                "4", "4", "1M", [f_source, f_agree], self.m_temp_dir.name
            )
            f_warn.assert_not_called()
            f_rows = phaseRowsForSet(
                "4",
                "4",
                "1M",
                [f_source, f_agree, f_differ_1, f_differ_2, f_fewer],
                self.m_temp_dir.name,
            )
        self.assertEqual(f_warn.call_count, 1)
        self.assertIn("n/rank_2.log", f_warn.call_args.args[0])
        self.assertIn("n/rank_0.log", f_warn.call_args.args[0])
        self.assertEqual(f_rows, f_agreed_rows)
        # a set of records that differs only by a missing record also counts as a difference
        with patch.object(phasereport.Console, "warning") as f_warn:
            phaseRowsForSet("4", "4", "1M", [f_source, f_fewer], self.m_temp_dir.name)
        self.assertEqual(f_warn.call_count, 1)

    def testMissingOrUnreadablePathIsSkippedWithWarning(self) -> None:
        f_good = self.writeLog(
            "n/rank_0.log", rankLogLines([sampleSuite(f_iterations=1)])
        )
        f_missing = os.path.join(self.m_temp_dir.name, "n", "gone.log")
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_rows = phaseRowsForSet(
                "4", "4", "1M", [f_missing, f_good], self.m_temp_dir.name
            )
        self.assertEqual(f_warn.call_count, 1)
        self.assertIn("n/gone.log", f_warn.call_args.args[0])
        self.assertEqual(len(f_rows), 2)

    # ---- writer ----

    def readReport(self, f_dir: str) -> List[List[str]]:
        """Return the rows of lsm-phase-report.csv in f_dir, header included."""
        with open(
            os.path.join(f_dir, LSM_PHASE_REPORT_FILE), newline="", encoding="utf-8"
        ) as f_f:
            return list(csv.reader(f_f))

    def testWriterOrdersRowsAndHasTheContractColumns(self) -> None:
        f_log = self.writeLog(
            "log.log",
            rankLogLines(
                [
                    sampleSuite(f_iterations=2),
                    sampleSuite("Native Flush: false BLF: false", 1),
                ]
            ),
        )
        f_sets = [
            ("16", "16", "8M", [f_log]),
            ("4", "16", "1M", [f_log]),
            ("16", "4", "64K", [f_log]),
            ("4", "4", "8M", [f_log]),
            ("4", "4", "64K", [f_log]),
            ("4", "4", "1M", [f_log]),
            ("16", "4", "1G", [f_log]),
            ("4", "16", "64k", [f_log]),
        ]
        f_out = os.path.join(self.m_temp_dir.name, "out")
        os.makedirs(f_out)
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_path = writePhaseReport(f_out, f_sets, self.m_temp_dir.name)
        f_warn.assert_not_called()
        self.assertEqual(f_path, os.path.join(f_out, "lsm-phase-report.csv"))
        with open(f_path, "rb") as f_f:
            f_raw = f_f.read().decode("utf-8")
        self.assertTrue(f_raw.startswith(",".join(PHASE_REPORT_COLUMNS) + "\n"))
        self.assertNotIn("\r", f_raw)
        f_table = self.readReport(f_out)
        self.assertEqual(len(f_table[0]), 54)
        self.assertEqual(tuple(f_table[0]), PHASE_REPORT_COLUMNS)
        self.assertTrue(all(len(f_r) == 54 for f_r in f_table))
        f_rows = [dict(zip(f_table[0], f_r)) for f_r in f_table[1:]]
        self.assertEqual(len(f_rows), len(f_sets) * 6)
        f_set_order = []
        for f_r in f_rows:
            f_set = (f_r["nodes"], f_r["stripe"], f_r["block"])
            if not f_set_order or f_set_order[-1] != f_set:
                f_set_order.append(f_set)
        self.assertEqual(
            f_set_order,
            [
                ("4", "4", "64K"),
                ("4", "4", "1M"),
                ("4", "4", "8M"),
                ("4", "16", "64k"),
                ("4", "16", "1M"),
                ("16", "4", "64K"),
                ("16", "4", "1G"),
                ("16", "16", "8M"),
            ],
        )
        # within a set: blocks in log order, iteration ascending, write before read
        f_first = [(f_r["prefix"], f_r["iteration"], f_r["side"]) for f_r in f_rows[:6]]
        self.assertEqual(
            f_first,
            [
                (PREFIX, "0", "write"),
                (PREFIX, "0", "read"),
                (PREFIX, "1", "write"),
                (PREFIX, "1", "read"),
                ("Native Flush: false BLF: false", "0", "write"),
                ("Native Flush: false BLF: false", "0", "read"),
            ],
        )
        f_keys = [
            tuple(
                f_r[f_c]
                for f_c in ("nodes", "stripe", "block", "prefix", "iteration", "side")
            )
            for f_r in f_rows
        ]
        self.assertEqual(len(f_keys), len(set(f_keys)))

    def testWriterRowKeyIsUniqueAcrossTwoStripes(self) -> None:
        f_log_4 = self.writeLog(
            "s4/rank_0.log", rankLogLines([sampleSuite(f_iterations=2)])
        )
        f_log_16 = self.writeLog(
            "s16/rank_0.log", rankLogLines([sampleSuite(f_iterations=2)])
        )
        f_out = os.path.join(self.m_temp_dir.name, "out")
        os.makedirs(f_out)
        writePhaseReport(
            f_out,
            [("8", "4", "1M", [f_log_4]), ("8", "16", "1M", [f_log_16])],
            self.m_temp_dir.name,
        )
        f_table = self.readReport(f_out)
        f_keys = [tuple(f_r[:6]) for f_r in f_table[1:]]
        self.assertEqual(len(f_keys), 8)
        self.assertEqual(len(set(f_keys)), 8)
        self.assertEqual(
            {f_r[53] for f_r in f_table[1:]}, {"s4/rank_0.log", "s16/rank_0.log"}
        )

    def testWriterWritesNothingWithoutRowsAndKeepsAnExistingFile(self) -> None:
        f_old = self.writeLog(
            "old/rank_0.log", [" mpi-barrier: 1", "BENCHMARK RESULTS: "]
        )
        f_out = os.path.join(self.m_temp_dir.name, "out")
        os.makedirs(f_out)
        self.assertIsNone(
            writePhaseReport(f_out, [("4", "4", "1M", [f_old])], self.m_temp_dir.name)
        )
        self.assertIsNone(writePhaseReport(f_out, [], self.m_temp_dir.name))
        self.assertFalse(os.path.exists(os.path.join(f_out, LSM_PHASE_REPORT_FILE)))
        f_existing = os.path.join(f_out, LSM_PHASE_REPORT_FILE)
        with open(f_existing, "w", encoding="utf-8") as f_f:
            f_f.write("earlier run\n")
        self.assertIsNone(
            writePhaseReport(f_out, [("4", "4", "1M", [f_old])], self.m_temp_dir.name)
        )
        with open(f_existing, encoding="utf-8") as f_f:
            self.assertEqual(f_f.read(), "earlier run\n")

    def testWriterOrdersNonNumericSetsAfterNumbersAndNeverTouchesOtherReports(
        self,
    ) -> None:
        f_log = self.writeLog("log.log", rankLogLines([sampleSuite(f_iterations=1)]))
        f_out = os.path.join(self.m_temp_dir.name, "out")
        os.makedirs(f_out)
        f_other_files = {}
        for f_name in ("agg-4-1M-report.csv", "lsm-report.csv", "lsm-report.json"):
            f_other_files[f_name] = self.writeLog(os.path.join("out", f_name), [f_name])
        f_sets = [
            ("x", "4", "1M", [f_log]),
            ("4", "y", "1M", [f_log]),
            ("4", "4", "weird", [f_log]),
            ("4", "4", "1M", [f_log]),
        ]
        writePhaseReport(f_out, f_sets, self.m_temp_dir.name)
        f_rows = self.readReport(f_out)[1:]
        self.assertEqual(
            [(f_r[0], f_r[1], f_r[2]) for f_r in f_rows[::2]],
            [("4", "4", "1M"), ("4", "4", "weird"), ("4", "y", "1M"), ("x", "4", "1M")],
        )
        for f_name, f_path in f_other_files.items():
            with open(f_path, encoding="utf-8") as f_f:
                self.assertEqual(f_f.read(), f_name + "\n")
        self.assertEqual(
            sorted(os.listdir(f_out)),
            sorted(list(f_other_files) + [LSM_PHASE_REPORT_FILE]),
        )


# The lines EPOC++ prints first in its results, verbatim from a real run
EPOCPP_VERSION_LINES = [
    "EPOC++ version: v1.0.0-958-gad1cdaf-dirty",
    "LSMIO version: 0.4.4 (branch: tybulut/config-deps, commit: 1da6b5c)",
]
SYNC_M_LINE = (
    "Synchronisation: -m: every timed dump and read-back runs MPI_Barrier after the open and "
    "after the close, so the windows are barrier-bracketed: from the exit of the after-open "
    "barrier to the exit of the after-close barrier, the open outside them, as in LSMIO's "
    "benchmarks; each iteration's duration is the slowest rank's window"
)
SYNC_NONE_LINE = (
    "Synchronisation: none (no -m): the ranks were not synchronised; each iteration's "
    "bandwidth uses the slowest rank's own duration, an upper bound on the aggregate "
    "bandwidth. Spread-WRITE and Spread-READ list the ranks' min, median and max duration "
    "per dump"
)
# The older EPOC++ blocks, verbatim from a real run: their rows also start with 'phase,'
EPOCPP_PHASES_WRITE = [
    "Phases-WRITE: POSIX:data",
    (
        "phase,dump,step,window_s,slow_rank,open_s,body_s,close_s,flush_s,endstep_s,"
        "engclose_s,max_open_s,max_body_s,max_close_s"
    ),
    (
        "phase,1,0,0.023906,0,0.000046,0.023844,0.000009,0.000000,0.000000,0.000000,"
        "0.000068,0.023844,0.000009"
    ),
    (
        "phase,2,1,0.021593,0,0.000090,0.021493,0.000007,0.000000,0.000000,0.000000,"
        "0.000103,0.021493,0.000010"
    ),
]
EPOCPP_PHASES_READ = [
    "Phases-READ: POSIX:data (raw: no boundary setup, boundary_s is 0)",
    "readphase,dump,step,window_s,slow_rank,boundary_s,max_boundary_s",
    "readphase,1,0,0.005951,0,0.000000,0.000000",
]
EPOCPP_COLUMNS = {"nodes": "1", "stripe": "2", "block": "1M", "repeat": "1"}


def epocppSuite(
    f_prefix: str,
    f_iterations: int = 2,
    f_bytes: int = 100 * ONE_MIB,
    f_with_open: bool = False,
) -> tuple[str, list[str], list[str], list[str]]:
    """Return a suite whose 'iwrite,'/'iread,' rows time the window EPOC++ times.

    That is the legacy window (after_close max - after_open max), as in lsmio's benchmarks.
    With f_with_open the rows also time the open, 2 ms (run: after_close max - before_open
    min), as EPOC++ did before its window began after the open.
    """
    f_writes, f_reads, f_phases = [], [], []
    for f_iteration in range(f_iterations):
        f_write = timeline(10000 + f_iteration * 4000000)
        f_read = timeline(f_write[0][6] + 100000)
        for f_timeline, f_rows, f_name, f_side in (
            (f_write, f_writes, "iwrite", "write"),
            (f_read, f_reads, "iread", "read"),
        ):
            f_from = f_timeline[1][0] if f_with_open else f_timeline[0][2]
            f_us = f_timeline[0][5] - f_from
            f_rows.append(legacyRow(f_name, f_bytes, f_us))
            f_phases.append(phaseRow(f_side, f_iteration, f_bytes, f_timeline))
    return (f_prefix, f_writes, f_reads, f_phases)


def epocppLog(
    f_sync: Sequence[str],
    f_suites: Sequence[tuple[str, Sequence[str], Sequence[str], Sequence[str]]],
) -> list[str]:
    """Render an EPOC++ log as IOContainer::benchmarkResults prints it.

    The version lines, the 'Synchronisation:' line, per suite the Iteration/Phases/Spread/Bench
    blocks of both sides, and after all of them the 'Phases:' blocks.
    """
    f_lines = EPOCPP_VERSION_LINES + list(f_sync)
    for f_prefix, f_writes, f_reads, _ in f_suites:
        f_lines += ["", f"Iteration-WRITE: {f_prefix}"] + BM_HEADER + list(f_writes)
        f_lines += [""] + EPOCPP_PHASES_WRITE
        f_lines += [
            "",
            f"Spread-WRITE: {f_prefix}",
            "spread,dump,step,min_s,median_s,max_s",
        ]
        f_lines += ["spread,1,0,0.023906,0.023906,0.023906"]
        f_lines += ["", f"Bench-WRITE: {f_prefix}"] + BM_HEADER + ["write,1,1,1,1,1,1"]
        f_lines += ["", f"Iteration-READ: {f_prefix}"] + BM_HEADER + list(f_reads)
        f_lines += [""] + EPOCPP_PHASES_READ
        f_lines += [
            "",
            f"Spread-READ: {f_prefix}",
            "spread,dump,step,min_s,median_s,max_s",
        ]
        f_lines += ["", f"Bench-READ: {f_prefix}"] + BM_HEADER + ["read,1,1,1,1,1,1"]
    for f_prefix, _, _, f_phases in f_suites:
        f_lines += ["", f"Phases: {f_prefix}"] + list(f_phases)
    return f_lines


class EpocppPhaseRowsTest(unittest.TestCase):
    """The foreign blocks, the Synchronisation line and the rows of an EPOC++ log."""

    def rows(self, f_lines: Sequence[str]) -> tuple[list[dict[str, str]], MagicMock]:
        """Return the rows of a log and the mocked Console.warning."""
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_rows = epocppPhaseRows(
                f_lines, EPOCPP_COLUMNS, "4/2026-12-08/out-r01.txt"
            )
        return f_rows, f_warn

    def testColumnsOrder(self) -> None:
        f_columns = EPOCPP_PHASE_REPORT_COLUMNS
        self.assertEqual(len(f_columns), 46)
        self.assertEqual(len(set(f_columns)), 46)
        self.assertEqual(
            f_columns[:8],
            (
                "nodes",
                "stripe",
                "block",
                "repeat",
                "prefix",
                "iteration",
                "side",
                "bytes",
            ),
        )
        self.assertEqual(f_columns[8:42], PHASE_REPORT_COLUMNS[7:41])
        self.assertEqual(
            f_columns[42:],
            ("legacy_row_us", "legacy_window", "legacy_check", "source_log"),
        )

    # ---- parsing ----

    def testForeignBlocksAreIgnoredSilently(self) -> None:
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_parsed = parseRankLog(
                [SYNC_M_LINE, ""] + EPOCPP_PHASES_WRITE + [""] + EPOCPP_PHASES_READ
            )
        f_warn.assert_not_called()
        self.assertFalse(f_parsed.hasRecords())
        self.assertEqual(f_parsed.m_blocks, [])

    def testForeignBlockDoesNotJoinAnEarlierBlockAndTheNextBlockOpens(self) -> None:
        f_row = phaseRow("write", 0, 1024, timeline(0))
        f_next = phaseRow("read", 1, 1024, timeline(0))
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_parsed = parseRankLog(
                ["Phases: p", f_row]
                + EPOCPP_PHASES_WRITE
                + EPOCPP_PHASES_READ
                + ["Phases: q", f_next]
            )
        f_warn.assert_not_called()
        self.assertEqual(f_parsed.m_blocks, ["p", "q"])
        self.assertEqual(list(f_parsed.m_records["p"]), [(0, "write")])
        self.assertEqual(list(f_parsed.m_records["q"]), [(1, "read")])

    def testForeignBlockKeepsTheLegacyBlockPaired(self) -> None:
        f_parsed = parseRankLog(
            ["Iteration-WRITE: p"]
            + BM_HEADER
            + ["iwrite,1.00,1.00,1.00,1.00,1,1"]
            + EPOCPP_PHASES_WRITE
            + ["iwrite,2.00,2.00,2.00,2.00,1,1"]
        )
        self.assertEqual(len(f_parsed.m_legacy[("write", "p")]), 2)

    def testSynchronisationLine(self) -> None:
        self.assertIs(parseRankLog([SYNC_M_LINE]).m_synchronised, True)
        self.assertIs(parseRankLog([SYNC_NONE_LINE]).m_synchronised, False)
        self.assertIsNone(parseRankLog(["Synchronisation: other"]).m_synchronised)
        self.assertIsNone(parseRankLog(["Runtime = 1.39"]).m_synchronised)
        # only the first line counts, even when it says nothing
        f_first = parseRankLog([SYNC_M_LINE, SYNC_NONE_LINE])
        self.assertIs(f_first.m_synchronised, True)
        f_other = parseRankLog(["Synchronisation: other", SYNC_M_LINE])
        self.assertIsNone(f_other.m_synchronised)

    # ---- rows ----

    def testRealLogWithMinusMPinsTheValues(self) -> None:
        # The first two dumps of a 2-rank POSIX run with '-m', verbatim
        f_write0 = (
            "phase,write,0,102043536,-42,-42,-8,-17,0,0,25709,25622,25717,25629,"
            "25725,25723,25727,25725,34,7,25760,25770"
        )
        f_read0 = (
            "phase,read,0,102043536,1378123,1378123,1378139,1378139,1378140,1378140,"
            "1385939,1385932,1385942,1385935,1385945,1385945,1385959,1385958,15,2,7818,7836"
        )
        f_write1 = (
            "phase,write,1,102043488,-80,-80,-3,-12,0,0,23496,23356,23501,23362,"
            "23505,23505,23506,23506,77,5,23582,23587"
        )
        f_read1 = (
            "phase,read,1,102043488,1247920,1247919,1247931,1247931,1247933,1247932,"
            "1255725,1255668,1255726,1255669,1255729,1255728,1255741,1255740,11,1,7806,7821"
        )
        f_suite = (
            "POSIX:data",
            [
                "iwrite,3782.80,3782.80,3782.80,97.32,42,1",
                "iwrite,4140.24,4140.24,4140.24,97.32,42,1",
            ],
            [
                "iread,12470.05,12470.05,12470.05,97.32,42,1",
                "iread,12482.84,12482.84,12482.84,97.32,42,1",
            ],
            [f_write0, f_read0, f_write1, f_read1],
        )
        f_rows, f_warn = self.rows(epocppLog([SYNC_M_LINE], [f_suite]))
        f_warn.assert_not_called()
        self.assertEqual(
            [(f_r["side"], f_r["iteration"]) for f_r in f_rows],
            [("write", "0"), ("read", "0"), ("write", "1"), ("read", "1")],
        )
        for f_row in f_rows:
            self.assertEqual(set(f_row), set(EPOCPP_PHASE_REPORT_COLUMNS))
            self.assertEqual(f_row["source_log"], "4/2026-12-08/out-r01.txt")
            self.assertEqual(f_row["prefix"], "POSIX:data")
            self.assertEqual(f_row["legacy_window"], "legacy")
            self.assertEqual(f_row["legacy_check"], "ok")
            self.assertEqual(
                (f_row["nodes"], f_row["stripe"], f_row["block"], f_row["repeat"]),
                ("1", "2", "1M", "1"),
            )
        f_w0, f_r0, f_w1, _ = f_rows
        self.assertEqual(f_w0["bytes"], "102043536")
        # The row times the legacy window: the open (42 us here) is outside it
        self.assertEqual(
            (
                f_w0["legacy_us"],
                f_w0["legacy_row_us"],
                f_w0["run_us"],
                f_w0["open_us"],
                f_w0["run_done_us"],
                f_w0["full_us"],
            ),
            ("25725", "25727", "25767", "42", "25760", "25770"),
        )
        self.assertEqual((f_w1["legacy_us"], f_w1["legacy_row_us"]), ("23505", "23506"))
        self.assertEqual((f_r0["legacy_us"], f_r0["legacy_row_us"]), ("7805", "7804"))

    def testRealLogWithoutMinusMHasNoCheck(self) -> None:
        # The first dump of a 2-rank POSIX run without '-m', verbatim
        f_suite = (
            "POSIX:data",
            ["iwrite,4003.80,4003.80,4003.80,97.32,42,1"],
            ["iread,14410.82,14410.82,14410.82,97.32,42,1"],
            [
                (
                    "phase,write,0,102043536,-34,-40,-5,-8,0,0,24301,24232,24306,24239,"
                    "24306,24239,24307,24241,35,7,24346,24347"
                ),
                (
                    "phase,read,0,102043536,1380090,1380085,1380106,1380100,1380107,"
                    "1380100,1386855,1386852,1386858,1386854,1386858,1386854,1386877,"
                    "1386870,16,2,6768,6787"
                ),
            ],
        )
        f_rows, f_warn = self.rows(epocppLog([SYNC_NONE_LINE], [f_suite]))
        f_warn.assert_not_called()
        self.assertEqual(
            [
                (
                    f_r["side"],
                    f_r["legacy_window"],
                    f_r["legacy_check"],
                    f_r["legacy_row_us"],
                    f_r["legacy_us"],
                )
                for f_r in f_rows
            ],
            [
                ("write", "", "n/a", "", "24306"),
                ("read", "", "n/a", "", "6751"),
            ],
        )

    def testMismatchGivesOneWarningNamingTheLog(self) -> None:
        f_bytes = 100 * ONE_MIB
        f_suite = (
            "p",
            [legacyRow("iwrite", f_bytes, 1500000 + 1500)] * 2,
            [],
            [
                phaseRow("write", 0, f_bytes, windowRow(1500000)),
                phaseRow("write", 1, f_bytes, windowRow(1500000)),
            ],
        )
        f_rows, f_warn = self.rows(epocppLog([SYNC_M_LINE], [f_suite]))
        self.assertEqual([f_r["legacy_check"] for f_r in f_rows], ["mismatch"] * 2)
        self.assertEqual(f_warn.call_count, 1)
        self.assertIn("4/2026-12-08/out-r01.txt", f_warn.call_args.args[0])
        self.assertIn("disagrees", f_warn.call_args.args[0])

    def testSyntheticSuiteIsCheckedOnlyUnderMinusM(self) -> None:
        f_rows, f_warn = self.rows(epocppLog([SYNC_M_LINE], [epocppSuite("p")]))
        f_warn.assert_not_called()
        self.assertEqual(len(f_rows), 4)
        self.assertEqual({f_r["legacy_check"] for f_r in f_rows}, {"ok"})
        self.assertEqual({f_r["legacy_window"] for f_r in f_rows}, {"legacy"})
        f_rows, f_warn = self.rows(epocppLog([SYNC_NONE_LINE], [epocppSuite("p")]))
        f_warn.assert_not_called()
        self.assertEqual(len(f_rows), 4)
        for f_row in f_rows:
            self.assertEqual(
                (f_row["legacy_window"], f_row["legacy_row_us"], f_row["legacy_check"]),
                ("", "", "n/a"),
            )

    def testRowsThatTimeTheOpenMismatchUnderMinusM(self) -> None:
        # The 2 ms open is beyond the 1 ms slack: the check compares legacy, not run
        f_suite = epocppSuite("p", f_with_open=True)
        f_rows, f_warn = self.rows(epocppLog([SYNC_M_LINE], [f_suite]))
        self.assertEqual({f_r["legacy_check"] for f_r in f_rows}, {"mismatch"})
        self.assertEqual(f_warn.call_count, 1)
        f_rows, f_warn = self.rows(epocppLog([SYNC_NONE_LINE], [f_suite]))
        self.assertEqual({f_r["legacy_check"] for f_r in f_rows}, {"n/a"})
        f_warn.assert_not_called()

    def testUnpairedWhenTheIwriteCountDiffers(self) -> None:
        f_suite = epocppSuite("p")
        f_short = (f_suite[0], f_suite[1][:1], f_suite[2], f_suite[3])
        f_rows, _ = self.rows(epocppLog([SYNC_M_LINE], [f_short]))
        f_checks = [(f_r["side"], f_r["legacy_check"]) for f_r in f_rows]
        self.assertEqual(
            f_checks,
            [
                ("write", "unpaired"),
                ("read", "ok"),
                ("write", "unpaired"),
                ("read", "ok"),
            ],
        )

    def testNotApplicableWithoutSynchronisationLine(self) -> None:
        f_rows, f_warn = self.rows(epocppLog([], [epocppSuite("p")]))
        f_warn.assert_not_called()
        self.assertEqual(len(f_rows), 4)
        for f_row in f_rows:
            self.assertEqual(
                (f_row["legacy_window"], f_row["legacy_row_us"], f_row["legacy_check"]),
                ("", "", "n/a"),
            )

    def testNotApplicableForAnUnreadableBandwidth(self) -> None:
        f_suite = epocppSuite("p", f_iterations=1)
        f_bad = (f_suite[0], ["iwrite,n/a,x,x,x,1,1"], f_suite[2], f_suite[3])
        f_rows, _ = self.rows(epocppLog([SYNC_M_LINE], [f_bad]))
        self.assertEqual(
            [(f_r["side"], f_r["legacy_check"]) for f_r in f_rows],
            [("write", "n/a"), ("read", "ok")],
        )
        self.assertEqual(f_rows[0]["legacy_row_us"], "")

    def testTwoOutputBlocksPairWithTheirOwnRowsInLogOrder(self) -> None:
        f_first = epocppSuite("POSIX:data", f_iterations=1)
        f_second = epocppSuite("Native:data", f_iterations=1, f_bytes=50 * ONE_MIB)
        f_rows, f_warn = self.rows(epocppLog([SYNC_M_LINE], [f_first, f_second]))
        f_warn.assert_not_called()
        self.assertEqual(
            [(f_r["prefix"], f_r["side"], f_r["legacy_check"]) for f_r in f_rows],
            [
                ("POSIX:data", "write", "ok"),
                ("POSIX:data", "read", "ok"),
                ("Native:data", "write", "ok"),
                ("Native:data", "read", "ok"),
            ],
        )
        self.assertEqual(
            [f_r["bytes"] for f_r in f_rows],
            [str(100 * ONE_MIB)] * 2 + [str(50 * ONE_MIB)] * 2,
        )

    def testNoRecordsGiveNoRows(self) -> None:
        # EPOC++ always prints the block header, also for a block without rows
        f_suite = ("p", [], [], [])
        f_rows, f_warn = self.rows(epocppLog([SYNC_M_LINE], [f_suite]))
        self.assertEqual(f_rows, [])
        f_warn.assert_not_called()
        f_rows, f_warn = self.rows([SYNC_M_LINE, ""] + EPOCPP_PHASES_WRITE)
        self.assertEqual(f_rows, [])
        f_warn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
