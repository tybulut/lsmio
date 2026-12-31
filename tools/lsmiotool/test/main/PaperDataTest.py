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

import json
import os
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Optional
from unittest.mock import patch

from lsmiotool.lib import paperdata
from lsmiotool.lib.paperdata import (
    DatasetSpec,
    PaperDataError,
    PlaceholderRule,
    Selection,
    StitchRule,
)

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), *[".."] * 5))

# Only 'latex' needs PyYAML; the tests that read a sources.yaml skip without it
try:
    import yaml  # noqa: F401

    _HAVE_YAML = True
except ImportError:
    _HAVE_YAML = False
_NO_YAML = "PyYAML is not installed (only 'lsmiotool latex' needs it)"


def iorRow(
    f_node: str,
    f_stripes: int,
    f_block_size: str,
    f_op: str,
    f_max: str = "100.00",
    f_mean_s: str = "0.17078",
    f_aggs: str = "128.0",
    f_tasks: Optional[str] = None,
) -> List[str]:
    """A 30-column IOR report row."""
    return [
        f_node,
        str(f_stripes),
        f_block_size,
        f_op,
        f_max,
        "50.00",
        "75.00",
        "1.50",
        f_max,
        "50.00",
        "75.00",
        "1.50",
        f_mean_s,
        "NA",
        "NA",
        "0",
        f_tasks if f_tasks is not None else str(int(f_node)),
        "1",
        "10",
        "0",
        "1",
        "1",
        "0",
        "0",
        "128",
        "1048576",
        "1048576",
        f_aggs,
        "POSIX",
        "0",
    ]


def lsmRow(
    f_node: str,
    f_stripes: int,
    f_block_size: str,
    f_op: str,
    f_max: str = "100",
    f_min: str = "50",
    f_mean: str = "75",
    f_iterations: str = "10",
) -> List[str]:
    """A 10-column LSMIO report row."""
    return [
        f_node,
        str(f_stripes),
        f_block_size,
        f_op,
        f_max,
        f_min,
        f_mean,
        "2559.96",
        "40960",
        f_iterations,
    ]


def writeReport(
    f_data_dir: str, f_source: str, f_name: str, f_rows: List[List[str]]
) -> None:
    """Write f_rows as the report f_name of the source directory f_source."""
    f_dir = os.path.join(f_data_dir, f_source)
    os.makedirs(f_dir, exist_ok=True)
    with open(os.path.join(f_dir, f_name), "w") as f_file:
        for f_row in f_rows:
            f_file.write(",".join(f_row) + "\n")


def iterationLine(f_op: str, f_bw: str, f_iter: int) -> str:
    """One IOR iteration line (access, bw, IOPS, latency, block, xfer, open, wr/rd, close,
    total, iter), with the trailing space IOR prints."""
    return (
        f"{f_op:<10}{f_bw:<11}2533.26    77.61       64.00      64.00      1.15       "
        f"77.61      0.037574   78.77      {f_iter:<4}"
    )


def writeCutShortRun(
    f_data_dir: str,
    f_source: str,
    f_bandwidths: List[str],
    f_name: str = "out-collective-4-64K-2023-10-29-node065-0.txt.2",
    f_repetitions: Optional[int] = 10,
) -> List[str]:
    """Write a 2-node IOR output under f_source that stopped after its write iterations of
    f_bandwidths, before the summary; return the report row ior-parse.sh makes of it."""
    f_dir = os.path.join(f_data_dir, f_source, "2", "2023-10-29")
    os.makedirs(f_dir, exist_ok=True)
    f_lines = [
        "IOR-3.3.0: MPI Coordinated Test of Parallel I/O",
        "api                 : MPIIO",
    ]
    if f_repetitions is not None:
        f_lines.append(f"repetitions         : {f_repetitions}")
    f_lines.append(
        "access    bw(MiB/s)  IOPS       Latency(s)  block(KiB) xfer(KiB)  iter"
    )
    for f_pos, f_bw in enumerate(f_bandwidths):
        f_lines.append(iterationLine("write", f_bw, f_pos))
        f_lines.append(iterationLine("read", "900.00", f_pos))
    f_lines.append("ERROR: cannot open file to get file size, MPI MPI_ERR_NO_SUCH_FILE")
    with open(os.path.join(f_dir, f_name), "w") as f_file:
        f_file.write("\n".join(f_lines) + "\n")
    return (
        ["2", "4", "64K"]
        + iterationLine("write", f_bandwidths[-1], len(f_bandwidths) - 1).split()
        + [""]
    )


class PaperDataFormatTest(unittest.TestCase):
    """formatRow: the rules that turn a report row into a TSV row."""

    def testIorRowDropsPaddingAndRoundsMeanSecondsHalfUp(self) -> None:
        """Node counts lose their zero padding; 1.115 becomes 1.12 (half up, not half even)."""
        f_row = paperdata.formatRow(
            "ior", iorRow("01", 16, "1M", "write", f_mean_s="1.115")
        )
        self.assertEqual(f_row[0], "1")
        self.assertEqual(f_row[1], "16")
        self.assertEqual(f_row[12], "1.12")
        f_row = paperdata.formatRow(
            "ior", iorRow("2", 4, "64K", "read", f_mean_s="0.125")
        )
        self.assertEqual(f_row[12], "0.13")

    def testIorRowKeepsMeasurementsAndWritesAggsAsInteger(self) -> None:
        """Two-decimal measurements stay as they are; aggs(MiB) 1024.0 becomes 1024."""
        f_row = paperdata.formatRow(
            "ior", iorRow("8", 4, "8M", "write", f_aggs="1024.0")
        )
        self.assertEqual(f_row[4:12], ["100.00", "50.00", "75.00", "1.50"] * 2)
        self.assertEqual(f_row[13:15], ["NA", "NA"])
        self.assertEqual(f_row[27], "1024")
        self.assertEqual(f_row[28:], ["POSIX", "0"])
        self.assertEqual(len(f_row), 30)

    def testIorRowRoundsLongLatencyInTruncatedRuns(self) -> None:
        """A run cut short has a long decimal where Min(OPs) goes; it is rounded too."""
        f_src = iorRow("24", 4, "64K", "write")
        f_src[9] = "0.343171"
        self.assertEqual(paperdata.formatRow("ior", f_src)[9], "0.34")

    def testIorRowShorterThanTheHeaderIsPadded(self) -> None:
        """A cut-short run's 14-column row is padded with empty cells to 30 columns."""
        f_row = paperdata.formatRow("ior", iorRow("24", 4, "64K", "write")[:14])
        self.assertEqual(len(f_row), 30)
        self.assertEqual(f_row[14:], [""] * 16)

    def testLsmioRowWritesMeasurementsWithTwoDecimals(self) -> None:
        """Every measurement and count column of an LSMIO row has two decimals."""
        f_row = paperdata.formatRow(
            "lsmio", lsmRow("24", 4, "1M", "write", "1158", "859.94", "1035.36")
        )
        self.assertEqual(
            f_row,
            [
                "24",
                "4",
                "1M",
                "write",
                "1158.00",
                "859.94",
                "1035.36",
                "2559.96",
                "40960.00",
                "10.00",
            ],
        )

    def testLsmioEmptyMeasurementsBecomeZero(self) -> None:
        """A run with no data (empty fields, 0 iterations) is written as zeros."""
        f_row = paperdata.formatRow(
            "lsmio", lsmRow("24", 4, "1M", "read", "", "", "", "0")
        )
        self.assertEqual(f_row[4:7], ["0.00", "0.00", "0.00"])
        self.assertEqual(f_row[9], "0.00")

    def testIorMeasurementMustBeAFiniteNumber(self) -> None:
        """An IOR measurement that is not a finite number is an error; any other number,
        an integer or an exponent too, gets two decimals."""
        for f_cell in ("nan", "abc", "inf"):
            with self.subTest(f_cell=f_cell):
                with self.assertRaises(PaperDataError) as f_ctx:
                    paperdata.formatRow(
                        "ior", iorRow("2", 4, "1M", "write", f_max=f_cell)
                    )
                self.assertIn("column 'Max(MiB)'", str(f_ctx.exception))
                self.assertIn(
                    "nodes=2 stripes=4 block size=1M write", str(f_ctx.exception)
                )
        f_row = paperdata.formatRow("ior", iorRow("2", 4, "1M", "write", f_max="250"))
        self.assertEqual(f_row[4], "250.00")
        f_row = paperdata.formatRow("ior", iorRow("2", 4, "1M", "write", f_max="1e3"))
        self.assertEqual(f_row[4], "1000.00")

    def testNumbersPythonAcceptsButAReportShouldNotHaveAreErrors(self) -> None:
        """'1_000', non-ASCII digits and numbers too large for two decimals are errors, not
        tracebacks or silently rewritten values."""
        for f_cell, f_text in [
            ("1_000", "is not a number"),
            ("١٢", "is not a number"),
            ("1e30", "too large to write with two decimals"),
        ]:
            with self.subTest(f_cell=f_cell):
                with self.assertRaises(PaperDataError) as f_ctx:
                    paperdata.formatRow("lsmio", lsmRow("1", 4, "1M", "write", f_cell))
                self.assertIn(f_text, str(f_ctx.exception))

    def testHugeAggsIsWrittenExactly(self) -> None:
        """aggs(MiB) goes through Decimal, not float: no overflow, no lost digits."""
        f_big = "9" * 400
        f_row = paperdata.formatRow(
            "ior", iorRow("2", 4, "1M", "write", f_aggs=f_big + ".0")
        )
        self.assertEqual(f_row[27], f_big)

    def testIorStonewallColumnsTakeNaIntegersAndDecimals(self) -> None:
        """Stonewall cells may be NA, empty or an integer (kept) or a decimal (two decimals)."""
        for f_cell, f_written in [
            ("NA", "NA"),
            ("", ""),
            ("12", "12"),
            ("1.5", "1.50"),
        ]:
            with self.subTest(f_cell=f_cell):
                f_src = iorRow("2", 4, "1M", "write")
                f_src[13] = f_cell
                self.assertEqual(paperdata.formatRow("ior", f_src)[13], f_written)
        f_src = iorRow("2", 4, "1M", "write")
        f_src[14] = "fast"
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.formatRow("ior", f_src)
        self.assertIn("is not NA, an integer or a decimal", str(f_ctx.exception))
        self.assertIn("column 'Stonewall(MiB)'", str(f_ctx.exception))

    def testEpocppRowsFormatBandwidthsRuntimesAndCosts(self) -> None:
        """epocpp-bw uses two decimals; epocpp-runtime and epocpp-cost use six; optional
        integer and trailing columns validate cleanly."""
        f_bw = [
            "02",
            "4",
            "1M",
            "write",
            "1026",
            "969.445",
            "777.08",
            "010",
            "",
            "NA",
            "ok",
            "968.245",
            "",
            "950.125",
            "810.5",
        ]
        self.assertEqual(
            paperdata.formatRow("epocpp-bw", f_bw),
            [
                "2",
                "4",
                "1M",
                "write",
                "1026.00",
                "969.45",
                "777.08",
                "10",
                "",
                "NA",
                "ok",
                "968.25",
                "",
                "950.13",
                "810.50",
            ],
        )
        # 11-column pre-Effective report pads trailing four empty cells
        self.assertEqual(
            paperdata.formatRow("epocpp-bw", f_bw[:11])[11:], ["", "", "", ""]
        )
        f_rt = [
            "1",
            "4",
            "1M",
            "runtime",
            "7.0441615",
            "",
            "7.5",
            "10",
            "1107296256",
            "0",
            "ok",
            "",
            "",
        ]
        self.assertEqual(
            paperdata.formatRow("epocpp-runtime", f_rt)[:7],
            ["1", "4", "1M", "runtime", "7.044162", "0.000000", "7.500000"],
        )
        f_cost = ["2", "4", "1M", "native", "2.356774", "1.220275", "1.1364995"]
        self.assertEqual(
            paperdata.formatRow("epocpp-cost", f_cost),
            ["2", "4", "1M", "native", "2.356774", "1.220275", "1.136500"],
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.formatRow(
                "epocpp-runtime",
                ["1", "4", "1M", "runtime", "1e30", "1", "1", "10", "0", "0", "ok"],
            )
        self.assertIn("too large to write with 6 decimals", str(f_ctx.exception))
        for f_bad_runs in ("1.5", "ten"):
            with self.subTest(f_bad_runs=f_bad_runs):
                f_bad = list(f_bw)
                f_bad[7] = f_bad_runs
                with self.assertRaises(PaperDataError) as f_ctx:
                    paperdata.formatRow("epocpp-bw", f_bad)
                self.assertIn("is not NA, empty or an integer", str(f_ctx.exception))
                self.assertIn("column 'Runs'", str(f_ctx.exception))


class PaperDataBuildTest(unittest.TestCase):
    """buildDataset: sorting, stitching and placeholders."""

    def setUp(self) -> None:
        self.m_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.m_tmp.cleanup)
        self.m_dir: str = self.m_tmp.name

    def lsmio(self, f_source: str, f_rows: List[List[str]]) -> None:
        writeReport(self.m_dir, f_source, "lsm-report.csv", f_rows)

    def ior(self, f_source: str, f_rows: List[List[str]]) -> None:
        writeReport(self.m_dir, f_source, "ior-report.csv", f_rows)

    def testSortsByStripesBlockSizeOperationThenNodeCount(self) -> None:
        """Rows are ordered by stripe count, block size, operation (as text), node count (as a number)."""
        f_rows = [
            lsmRow("10", 16, "1M", "write"),
            lsmRow("2", 4, "64K", "write"),
            lsmRow("10", 4, "1M", "write"),
            lsmRow("2", 4, "1M", "write"),
            lsmRow("10", 4, "1M", "read"),
            lsmRow("2", 16, "1M", "write"),
            lsmRow("2", 4, "1M", "read"),
            lsmRow("10", 4, "64K", "write"),
        ]
        self.lsmio("src", f_rows)
        f_result = paperdata.buildDataset(
            DatasetSpec("o.tsv", "lsmio", "src"), self.m_dir
        )
        self.assertEqual(f_result.lines[0], "\t".join(paperdata.LSMIO_HEADER))
        f_keys = [tuple(f_line.split("\t")[:4]) for f_line in f_result.lines[1:]]
        self.assertEqual(
            f_keys,
            [
                ("2", "4", "1M", "read"),
                ("10", "4", "1M", "read"),
                ("2", "4", "1M", "write"),
                ("10", "4", "1M", "write"),
                ("2", "4", "64K", "write"),
                ("10", "4", "64K", "write"),
                ("2", "16", "1M", "write"),
                ("10", "16", "1M", "write"),
            ],
        )
        self.assertEqual(f_result.placeholders, [])

    def testIgnoresReportLinesThatAreNotDataRows(self) -> None:
        """A header or blank line in a report is not a data row."""
        writeReport(
            self.m_dir,
            "src",
            "lsm-report.csv",
            [["access", "max"], [], lsmRow("1", 4, "1M", "write")],
        )
        f_result = paperdata.buildDataset(
            DatasetSpec("o.tsv", "lsmio", "src"), self.m_dir
        )
        self.assertEqual(len(f_result.lines), 2)

    def testStitchReplacesOnlyTheSelectedRows(self) -> None:
        """A stitch rule takes its selection from the other report and leaves the rest."""
        self.lsmio(
            "a",
            [
                lsmRow("1", 4, "1M", "write", "10"),
                lsmRow("2", 4, "1M", "write", "20"),
                lsmRow("1", 4, "64K", "write", "29"),
                lsmRow("2", 4, "64K", "write", "30"),
            ],
        )
        self.lsmio(
            "b",
            [
                lsmRow("1", 4, "1M", "write", "11"),
                lsmRow("2", 4, "1M", "write", "21"),
                lsmRow("1", 4, "64K", "write", "28"),
                lsmRow("2", 4, "64K", "write", "31"),
            ],
        )
        f_rule = StitchRule("b", Selection([2], [4], ["1M"]))
        f_result = paperdata.buildDataset(
            DatasetSpec("o.tsv", "lsmio", "a", [f_rule]), self.m_dir
        )
        f_max = {
            tuple(f_l.split("\t")[:3]): f_l.split("\t")[4] for f_l in f_result.lines[1:]
        }
        self.assertEqual(f_max[("1", "4", "1M")], "10.00")
        self.assertEqual(f_max[("2", "4", "1M")], "21.00")
        self.assertEqual(f_max[("1", "4", "64K")], "29.00")
        self.assertEqual(f_max[("2", "4", "64K")], "30.00")
        self.assertEqual(sorted(f_result.provenance), ["a: 3 rows", "b: 1 rows"])

    def testStitchFillsARowThatHasNoData(self) -> None:
        """A run with empty fields in the base report is replaced by the other report's run."""
        self.lsmio("a", [lsmRow("24", 4, "1M", "write", "", "", "", "0")])
        self.lsmio("b", [lsmRow("24", 4, "1M", "write", "1158", "859.94", "1035.36")])
        f_rule = StitchRule("b", Selection([24], [4], ["1M"], ["write"]))
        f_result = paperdata.buildDataset(
            DatasetSpec("o.tsv", "lsmio", "a", [f_rule]), self.m_dir
        )
        self.assertEqual(
            f_result.lines[1].split("\t")[4:7], ["1158.00", "859.94", "1035.36"]
        )
        self.assertEqual(f_result.lines[1].split("\t")[9], "10.00")

    def testStitchThatSelectsNothingIsAnError(self) -> None:
        """A stitch rule that matches no row of its report is a mistake, not a no-op."""
        self.lsmio("a", [lsmRow("1", 4, "1M", "write")])
        self.lsmio("b", [lsmRow("1", 4, "1M", "write")])
        f_rule = StitchRule("b", Selection([48]))
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec("o.tsv", "lsmio", "a", [f_rule]), self.m_dir
            )
        self.assertIn("selects no row", str(f_ctx.exception))

    def testStitchValueThatSelectsNothingIsAnError(self) -> None:
        """A stitch rule whose listed value takes no row is partly stale, not a no-op."""
        self.lsmio("a", [lsmRow("1", 4, "1M", "write"), lsmRow("2", 4, "1M", "write")])
        self.lsmio("b", [lsmRow("2", 4, "1M", "write", "21")])
        f_rule = StitchRule("b", Selection([2, 99], [4], ["1M", "8M"]))
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec("o.tsv", "lsmio", "a", [f_rule]), self.m_dir
            )
        self.assertIn("stitch from b selects no row for nodes 99", str(f_ctx.exception))
        f_rule = StitchRule("b", Selection([2], [4], ["1M", "8M"]))
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec("o.tsv", "lsmio", "a", [f_rule]), self.m_dir
            )
        self.assertIn("selects no row for block_sizes 8M", str(f_ctx.exception))

    def iorWithAGap(self) -> None:
        """Nodes 1, 2, 4 for 1M/write; only 1, 2 for 1M/read, so (4, 1M, read) is missing."""
        self.ior(
            "src",
            [iorRow(f_n, 4, "1M", "write") for f_n in ("1", "2", "4")]
            + [iorRow(f_n, 4, "1M", "read") for f_n in ("1", "2")],
        )

    def testPlaceholderIsNanWithNaSettingsByDefault(self) -> None:
        """By default a missing IOR run has nan measurements (a gap) and NA settings."""
        self.iorWithAGap()
        f_result = paperdata.buildDataset(
            DatasetSpec("o.tsv", "ior", "src"), self.m_dir
        )
        self.assertEqual(f_result.placeholders, [(4, 4, "1M", "read")])
        f_rows = [
            f_l.split("\t")
            for f_l in f_result.lines[1:]
            if f_l.startswith("4\t4\t1M\tread")
        ]
        f_row = f_rows[0]
        self.assertEqual(f_row[4:13], ["nan"] * 9)
        self.assertEqual(f_row[13:], ["NA"] * 17)
        self.assertEqual(len(f_row), 30)

    def testLsmioPlaceholderIsNanByDefault(self) -> None:
        """By default a missing LSMIO run is a row of nan under its own key."""
        self.lsmio(
            "src",
            [
                lsmRow("1", 4, "1M", "write"),
                lsmRow("2", 4, "1M", "write"),
                lsmRow("1", 4, "1M", "read"),
            ],
        )
        f_result = paperdata.buildDataset(
            DatasetSpec("o.tsv", "lsmio", "src"), self.m_dir
        )
        f_row = [f_l for f_l in f_result.lines[1:] if f_l.startswith("2\t4\t1M\tread")][
            0
        ]
        # Iterations is a setting, not a measurement: NA like an IOR placeholder's settings
        self.assertEqual(f_row, "2\t4\t1M\tread" + "\tnan" * 5 + "\tNA")

    def testNanPlaceholderNeedsNoEarlierNodeCount(self) -> None:
        """A nan placeholder copies nothing, so the first node count may be missing too."""
        self.ior(
            "src",
            [
                iorRow("1", 4, "1M", "write"),
                iorRow("2", 4, "1M", "write"),
                iorRow("2", 4, "1M", "read"),
            ],
        )
        f_result = paperdata.buildDataset(
            DatasetSpec("o.tsv", "ior", "src"), self.m_dir
        )
        self.assertEqual(f_result.placeholders, [(1, 4, "1M", "read")])

    def testPlaceholderCopiesThePrecedingNodeCountWithZeroedMeasurements(self) -> None:
        """With fill zero a missing IOR run is written with zeros and the settings of the
        preceding node count."""
        self.iorWithAGap()
        f_result = paperdata.buildDataset(
            DatasetSpec("o.tsv", "ior", "src", f_fill=paperdata.FILL_ZERO), self.m_dir
        )
        self.assertEqual(f_result.placeholders, [(4, 4, "1M", "read")])
        f_rows = [
            f_l.split("\t")
            for f_l in f_result.lines[1:]
            if f_l.startswith("4\t4\t1M\tread")
        ]
        f_row = f_rows[0]
        self.assertEqual(f_row[4:13], ["0.00"] * 9)
        self.assertEqual(f_row[16], "2")
        self.assertEqual(f_row[27], "128")
        self.assertIn("placeholder: 1 rows", f_result.provenance)

    def testPlaceholderRuleNamesTheNodeCountToCopyFrom(self) -> None:
        """A placeholder rule picks the node count whose settings are copied."""
        self.iorWithAGap()
        f_rule = PlaceholderRule(Selection([4], [4], ["1M"], ["read"]), 1)
        f_result = paperdata.buildDataset(
            DatasetSpec(
                "o.tsv",
                "ior",
                "src",
                f_placeholders=[f_rule],
                f_fill=paperdata.FILL_ZERO,
            ),
            self.m_dir,
        )
        f_rows = [
            f_l.split("\t")
            for f_l in f_result.lines[1:]
            if f_l.startswith("4\t4\t1M\tread")
        ]
        f_row = f_rows[0]
        self.assertEqual(f_row[16], "1")
        self.assertEqual(f_row[4:13], ["0.00"] * 9)

    def testPlaceholderRuleCopyingFromAMissingRunIsAnError(self) -> None:
        """A placeholder rule that names a node count with no run in the report fails."""
        self.iorWithAGap()
        f_rule = PlaceholderRule(Selection([4]), 48)
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec(
                    "o.tsv",
                    "ior",
                    "src",
                    f_placeholders=[f_rule],
                    f_fill=paperdata.FILL_ZERO,
                ),
                self.m_dir,
            )
        self.assertIn(
            "o.tsv: no run for nodes=48 stripes=4 block size=1M read",
            str(f_ctx.exception),
        )

    def testPlaceholderForTheFirstNodeCountHasNothingToCopy(self) -> None:
        """With fill zero an IOR placeholder needs an earlier node count to copy from."""
        self.ior(
            "src",
            [
                iorRow("1", 4, "1M", "write"),
                iorRow("2", 4, "1M", "write"),
                iorRow("2", 4, "1M", "read"),
            ],
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec("o.tsv", "ior", "src", f_fill=paperdata.FILL_ZERO),
                self.m_dir,
            )
        self.assertIn("o.tsv: no earlier node count", str(f_ctx.exception))
        self.assertIn("nodes=1 stripes=4 block size=1M read", str(f_ctx.exception))

    def testLsmioPlaceholderIsAllZeros(self) -> None:
        """With fill zero a missing LSMIO run is a row of zeros under its own key."""
        self.lsmio(
            "src",
            [
                lsmRow("1", 4, "1M", "write"),
                lsmRow("2", 4, "1M", "write"),
                lsmRow("1", 4, "1M", "read"),
            ],
        )
        f_result = paperdata.buildDataset(
            DatasetSpec("o.tsv", "lsmio", "src", f_fill=paperdata.FILL_ZERO), self.m_dir
        )
        self.assertEqual(f_result.placeholders, [(2, 4, "1M", "read")])
        f_row = [f_l for f_l in f_result.lines[1:] if f_l.startswith("2\t4\t1M\tread")][
            0
        ]
        self.assertEqual(f_row, "2\t4\t1M\tread" + "\t0.00" * 6)

    def testMissingRunIsAnErrorWhenTheSpecSaysSo(self) -> None:
        """With missing=error a gap in the grid stops the build."""
        self.iorWithAGap()
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec("o.tsv", "ior", "src", f_missing=paperdata.MISSING_ERROR),
                self.m_dir,
            )
        self.assertIn("no run for", str(f_ctx.exception))

    def testMissingReportIsAnError(self) -> None:
        """A source directory without its report cannot be built."""
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(DatasetSpec("o.tsv", "ior", "nowhere"), self.m_dir)
        self.assertIn("cannot read report", str(f_ctx.exception))

    def testMalformedRowIsAnError(self) -> None:
        """A row whose stripe count is not a number is reported, not skipped."""
        writeReport(
            self.m_dir, "src", "lsm-report.csv", [lsmRow("1", 4, "1M", "write")]
        )
        f_bad = lsmRow("2", 4, "1M", "write")
        f_bad[1] = "x"
        writeReport(self.m_dir, "bad", "lsm-report.csv", [f_bad])
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(DatasetSpec("o.tsv", "lsmio", "bad"), self.m_dir)
        self.assertIn("malformed row", str(f_ctx.exception))

    def testReportWithoutDataRowsIsAnError(self) -> None:
        """A report with no data row would write a header-only TSV; it is an error instead."""
        writeReport(self.m_dir, "src", "lsm-report.csv", [["access", "max"], []])
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(DatasetSpec("o.tsv", "lsmio", "src"), self.m_dir)
        self.assertIn("has no data rows", str(f_ctx.exception))

    def testRunListedTwiceIsAnError(self) -> None:
        """Two rows for one run are not resolved silently; a stitch rule has to choose."""
        self.lsmio(
            "src",
            [lsmRow("1", 4, "1M", "write", "10"), lsmRow("01", 4, "1M", "write", "11")],
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(DatasetSpec("o.tsv", "lsmio", "src"), self.m_dir)
        self.assertIn("twice", str(f_ctx.exception))

    def testMeasurementThatIsNotAFiniteNumberIsAnError(self) -> None:
        """A non-number or non-finite measurement is reported with its column and run."""
        for f_cell, f_text in [
            ("N/A", "is not a number"),
            ("inf", "is not a finite number"),
            ("nan", "is not a finite number"),
        ]:
            with self.subTest(f_cell=f_cell):
                self.lsmio("src", [lsmRow("1", 4, "1M", "write", f_cell)])
                with self.assertRaises(PaperDataError) as f_ctx:
                    paperdata.buildDataset(
                        DatasetSpec("o.tsv", "lsmio", "src"), self.m_dir
                    )
                self.assertIn(f_text, str(f_ctx.exception))
                self.assertIn("column 'Max (MiBs)'", str(f_ctx.exception))
                self.assertIn(
                    "nodes=1 stripes=4 block size=1M write", str(f_ctx.exception)
                )
                self.assertIn("o.tsv", str(f_ctx.exception))

    def testRowShorterThanTheHeaderIsReportedAsPadded(self) -> None:
        """A run cut short is listed in the result so generate can warn about it."""
        self.ior(
            "src", [iorRow("1", 4, "1M", "write")[:14], iorRow("2", 4, "1M", "write")]
        )
        f_result = paperdata.buildDataset(
            DatasetSpec("o.tsv", "ior", "src"), self.m_dir
        )
        self.assertEqual(f_result.padded, [(1, 4, "1M", "write")])
        self.assertEqual(f_result.placeholders, [])

    def testEpocppElevenColumnReportIsNotPaddedAndPlaceholdersRespectPrecision(
        self,
    ) -> None:
        """An 11-column epocpp report (without Effective/StallFactor) is complete; a shorter
        one is flagged as padded, and epocpp placeholders write NA settings."""
        writeReport(
            self.m_dir,
            "epbw",
            "epocpp-report.csv",
            [
                [
                    "2",
                    "4",
                    "1M",
                    "write",
                    "1026.00",
                    "969.44",
                    "777.08",
                    "10",
                    "100",
                    "200",
                    "ok",
                ]
            ],
        )
        f_res = paperdata.buildDataset(
            DatasetSpec(
                "bw.tsv",
                "epocpp-bw",
                "epbw",
                f_grid=Selection([1, 2], [4], ["1M"], ["write"]),
                f_fill=paperdata.FILL_ZERO,
            ),
            self.m_dir,
        )
        self.assertEqual(f_res.padded, [])
        self.assertEqual(
            f_res.lines[1],
            "1\t4\t1M\twrite\t0.00\t0.00\t0.00" + "\tNA" * 8,
        )
        # With fill nan, epocpp-bw placeholder & failed rows write nan in Effective..EffectiveWorst
        writeReport(
            self.m_dir,
            "epbw_nan",
            "epocpp-report.csv",
            [
                ["2", "4", "1M", "write", "", "", "", "0", "", "", "unknown"],
                [
                    "4",
                    "4",
                    "1M",
                    "write",
                    "100.00",
                    "90.00",
                    "80.00",
                    "1",
                    "10",
                    "10",
                    "ok",
                ],
            ],
        )
        f_nan_res = paperdata.buildDataset(
            DatasetSpec(
                "bw_nan.tsv",
                "epocpp-bw",
                "epbw_nan",
                f_grid=Selection([1, 2, 4], [4], ["1M"], ["write"]),
            ),
            self.m_dir,
        )
        self.assertEqual(
            f_nan_res.lines[1],
            "1\t4\t1M\twrite\tnan\tnan\tnan\tNA\tNA\tNA\tNA\tnan\tnan\tnan\tnan",
        )
        self.assertEqual(
            f_nan_res.lines[2],
            "2\t4\t1M\twrite\tnan\tnan\tnan\t0\t\t\tunknown\tnan\tnan\tnan\tnan",
        )
        # When raw logs exist under a legacy 13-col epocpp-bw source, cols 11..14 backfill
        f_raw_arm = os.path.join(self.m_dir, "outputs-epocpp-native-bw")
        f_log_dir = os.path.join(f_raw_arm, "2", "2026-11-15")
        os.makedirs(f_log_dir, exist_ok=True)
        with open(
            os.path.join(f_log_dir, "out-epocpp-native-bw-4-1M-2026-11-15-h0-r01.txt"),
            "w",
            encoding="utf-8",
        ) as f_log:
            f_log.write(
                "iwrite,100.00,100.00,100.00,1.00,10,1\n"
                "iwrite,50.00,50.00,50.00,1.00,10,1\n"
                "write,100.00,50.00,75.00,2.00,20,2\n"
                "lsmiotool: data bytes = 2097152 allocated = 2097152 files = 4\n"
            )
        writeReport(
            self.m_dir,
            "outputs-epocpp-native-bw",
            "epocpp-report.csv",
            [
                [
                    "2",
                    "4",
                    "1M",
                    "write",
                    "100.00",
                    "75.00",
                    "50.00",
                    "1",
                    "2097152",
                    "2097152",
                    "ok",
                    "66.67",
                    "1.50",
                ]
            ],
        )
        f_backfilled = paperdata.buildDataset(
            DatasetSpec("bf.tsv", "epocpp-bw", "outputs-epocpp-native-bw"),
            self.m_dir,
        )
        self.assertTrue(f_backfilled.lines[1].endswith("\t66.67\t1.50\t66.67\t66.67"))
        # 11-column legacy report also backfills cols 11..14 when all 11 prefix cols match
        writeReport(
            self.m_dir,
            "outputs-epocpp-native-bw",
            "epocpp-report.csv",
            [
                [
                    "2",
                    "4",
                    "1M",
                    "write",
                    "100.00",
                    "75.00",
                    "50.00",
                    "1",
                    "2097152",
                    "2097152",
                    "ok",
                ]
            ],
        )
        f_backfilled_11 = paperdata.buildDataset(
            DatasetSpec("bf11.tsv", "epocpp-bw", "outputs-epocpp-native-bw"),
            self.m_dir,
        )
        self.assertTrue(
            f_backfilled_11.lines[1].endswith("\t66.67\t1.50\t66.67\t66.67")
        )
        # Drift in Best/Runs, drift in 13-col Effective, or missing raw-log node raises PaperDataError
        for f_bad_rows, f_msg in (
            (
                [
                    [
                        "2",
                        "4",
                        "1M",
                        "write",
                        "120.00",
                        "75.00",
                        "50.00",
                        "1",
                        "2097152",
                        "2097152",
                        "ok",
                    ]
                ],
                "disagree with report for nodes=2 stripes=4 block size=1M write in column 'Best'",
            ),
            (
                [
                    [
                        "2",
                        "4",
                        "1M",
                        "write",
                        "100.00",
                        "75.00",
                        "50.00",
                        "1",
                        "2097152",
                        "2097152",
                        "ok",
                        "80.00",
                        "1.25",
                    ]
                ],
                "in column 'Effective'",
            ),
            (
                [
                    [
                        "4",
                        "4",
                        "1M",
                        "write",
                        "100.00",
                        "75.00",
                        "50.00",
                        "1",
                        "2097152",
                        "2097152",
                        "ok",
                    ]
                ],
                "have no run for nodes=4 stripes=4 block size=1M write",
            ),
            (
                [
                    [
                        "2",
                        "4",
                        "1M",
                        "write",
                        "bad",
                        "75.00",
                        "50.00",
                        "1",
                        "2097152",
                        "2097152",
                        "ok",
                    ]
                ],
                "is not a number in column 'Best'",
            ),
        ):
            writeReport(
                self.m_dir,
                "outputs-epocpp-native-bw",
                "epocpp-report.csv",
                f_bad_rows,
            )
            with self.assertRaises(PaperDataError) as f_ctx:
                paperdata.buildDataset(
                    DatasetSpec("bf_bad.tsv", "epocpp-bw", "outputs-epocpp-native-bw"),
                    self.m_dir,
                )
            self.assertIn(f_msg, str(f_ctx.exception))
        f_short_log_dir = os.path.join(self.m_dir, "epshort", "2", "2026-11-15")
        os.makedirs(f_short_log_dir, exist_ok=True)
        with open(
            os.path.join(
                f_short_log_dir, "out-epocpp-native-bw-4-1M-2026-11-15-h0-r01.txt"
            ),
            "w",
            encoding="utf-8",
        ) as f_log:
            f_log.write("write,100.00,50.00,75.00,2.00,20,2\n")
        writeReport(
            self.m_dir,
            "epshort",
            "epocpp-report.csv",
            [["2", "4", "1M", "write", "1026.00", "969.44", "777.08", "10"]],
        )
        f_short = paperdata.buildDataset(
            DatasetSpec("s.tsv", "epocpp-bw", "epshort"), self.m_dir
        )
        self.assertEqual(f_short.padded, [(2, 4, "1M", "write")])
        writeReport(
            self.m_dir,
            "epcost",
            "epocpp-cost.csv",
            [["2", "4", "1M", "native", "2.35", "1.22", "1.13"]],
        )
        f_cost = paperdata.buildDataset(
            DatasetSpec(
                "c.tsv",
                "epocpp-cost",
                "epcost",
                f_grid=Selection([1, 2], [4], ["1M"], ["native"]),
                f_fill=paperdata.FILL_ZERO,
            ),
            self.m_dir,
        )
        self.assertEqual(
            f_cost.lines[1], "1\t4\t1M\tnative\t0.000000\t0.000000\t0.000000"
        )

    def rebuild(self) -> DatasetSpec:
        return DatasetSpec(
            "o.tsv", "ior", "src", f_cut_short=paperdata.CUT_SHORT_REBUILD
        )

    def testCutShortRunIsRebuiltFromTheIterationsItFinished(self) -> None:
        """With cut_short rebuild, a run without IOR's summary gets Max, Min and Mean over
        the iterations it finished, their number under reps and NA elsewhere."""
        f_row = writeCutShortRun(self.m_dir, "src", ["100.50", "200.25", "150.00"])
        self.ior("src", [iorRow("1", 4, "64K", "write"), f_row])
        f_result = paperdata.buildDataset(self.rebuild(), self.m_dir)
        f_line = f_result.lines[2].split("\t")
        self.assertEqual(
            f_line[:7], ["2", "4", "64K", "write", "200.25", "100.50", "150.25"]
        )
        f_reps = paperdata.IOR_HEADER.index("reps")
        self.assertEqual(f_line[f_reps], "3")
        self.assertEqual(
            [f_cell for f_col, f_cell in enumerate(f_line[7:], 7) if f_col != f_reps],
            ["NA"] * 22,
        )
        self.assertEqual(f_result.padded, [])
        self.assertEqual(len(f_result.rebuilt), 1)
        f_run = f_result.rebuilt[0]
        self.assertEqual(
            (f_run.key, f_run.done, f_run.repetitions), ((2, 4, "64K", "write"), 3, 10)
        )
        self.assertTrue(f_run.output_file.endswith("node065-0.txt.2"))
        self.assertFalse(f_run.whole_numbers)
        # the complete run is written as before
        self.assertEqual(
            f_result.lines[1].split("\t")[4:7], ["100.00", "50.00", "75.00"]
        )

    def testRebuildMeanIsRoundedHalfUp(self) -> None:
        """The mean of 1.00 and 1.25 is 1.125, written 1.13."""
        f_row = writeCutShortRun(self.m_dir, "src", ["1.00", "1.25"])
        self.ior("src", [f_row])
        f_line = paperdata.buildDataset(self.rebuild(), self.m_dir).lines[1].split("\t")
        self.assertEqual(f_line[4:7], ["1.25", "1.00", "1.13"])

    def assertRebuildFails(self, f_text: str) -> None:
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(self.rebuild(), self.m_dir)
        self.assertIn(f_text, str(f_ctx.exception))
        self.assertIn("o.tsv", str(f_ctx.exception))

    def testRebuildNeedsExactlyOneOutputFileWithTheIterations(self) -> None:
        """No raw output, or two that both hold iterations, is an error."""
        f_row = writeCutShortRun(self.m_dir, "src", ["100.00"])
        os.remove(
            os.path.join(
                self.m_dir,
                "src",
                "2",
                "2023-10-29",
                os.listdir(os.path.join(self.m_dir, "src", "2", "2023-10-29"))[0],
            )
        )
        self.ior("src", [f_row])
        self.assertRebuildFails("0 IOR output files")
        writeCutShortRun(self.m_dir, "src", ["100.00"])
        writeCutShortRun(
            self.m_dir,
            "src",
            ["100.00"],
            "out-collective-4-64K-2023-10-29-node066-0.txt.2",
        )
        self.assertRebuildFails("2 IOR output files")

    def testRebuildIgnoresOutputsOfOtherCombinations(self) -> None:
        """Only out-<setup>-<stripes>-<block size>-... files of the run's combination count."""
        f_row = writeCutShortRun(self.m_dir, "src", ["100.00", "300.00"])
        writeCutShortRun(
            self.m_dir,
            "src",
            ["5.00"],
            "out-collective-16-64K-2023-10-29-node065-0.txt.2",
        )
        writeCutShortRun(
            self.m_dir,
            "src",
            ["5.00"],
            "out-collective-4-1M-2023-10-29-node065-0.txt.2",
        )
        self.ior("src", [f_row])
        f_line = paperdata.buildDataset(self.rebuild(), self.m_dir).lines[1].split("\t")
        self.assertEqual(f_line[4:7], ["300.00", "100.00", "200.00"])

    def testRebuildChecksTheReportRowIsTheLastIteration(self) -> None:
        """A report row that is not the output's last iteration line is not rebuilt from it."""
        f_row = writeCutShortRun(self.m_dir, "src", ["100.00", "300.00"])
        f_row[4] = "299.99"
        self.ior("src", [f_row])
        self.assertRebuildFails("is not its report row")

    def testRebuildSkipsEmptyAndErrorOnlyFilesNextToTheRun(self) -> None:
        """Other nodes' empty outputs and a file whose only 'write' line is an error, as an
        aborted job leaves them, are not the run's output."""
        f_row = writeCutShortRun(self.m_dir, "src", ["100.00", "300.00"])
        f_dir = os.path.join(self.m_dir, "src", "2", "2023-10-29")
        open(
            os.path.join(f_dir, "out-collective-4-64K-2023-10-29-node066-0.txt.2"), "w"
        ).close()
        with open(
            os.path.join(f_dir, "out-collective-4-64K-2023-10-29-node067-0.txt.2"), "w"
        ) as f_file:
            f_file.write("write(): cannot open file\nreadahead failed\n")
        self.ior("src", [f_row])
        f_line = paperdata.buildDataset(self.rebuild(), self.m_dir).lines[1].split("\t")
        self.assertEqual(f_line[4:7], ["300.00", "100.00", "200.00"])

    def testRebuildReadsEveryIorOutputNaming(self) -> None:
        """out-<setup>-c-<stripes>-<bs>-<date>-... and the first Viking runs'
        out-<date>-<host>-0-<stripes>-<bs>.txt.2 are found too."""
        for f_name in (
            "out-hdf5-c-4-64K-2023-10-29-node065-0.txt",
            "out-2023-03-31-node049-0-4-64K.txt.2",
        ):
            with self.subTest(f_name=f_name):
                f_source = f_name[:12]
                f_row = writeCutShortRun(
                    self.m_dir, f_source, ["10.00", "30.00"], f_name
                )
                self.ior(f_source, [f_row])
                f_spec = DatasetSpec(
                    "o.tsv", "ior", f_source, f_cut_short=paperdata.CUT_SHORT_REBUILD
                )
                f_result = paperdata.buildDataset(f_spec, self.m_dir)
                self.assertEqual(
                    f_result.lines[1].split("\t")[4:7], ["30.00", "10.00", "20.00"]
                )
                self.assertTrue(f_result.rebuilt[0].output_file.endswith(f_name))

    def testRebuildReadsAStitchedRunFromTheStitchSource(self) -> None:
        """A run taken from another report is rebuilt from that report's outputs."""
        self.ior("src", [iorRow("1", 4, "64K", "write")])
        f_row = writeCutShortRun(self.m_dir, "rerun", ["40.00", "60.00"])
        self.ior("rerun", [f_row])
        f_spec = DatasetSpec(
            "o.tsv",
            "ior",
            "src",
            [StitchRule("rerun", Selection([2]))],
            f_cut_short=paperdata.CUT_SHORT_REBUILD,
        )
        f_result = paperdata.buildDataset(f_spec, self.m_dir)
        self.assertEqual(
            f_result.lines[2].split("\t")[4:7], ["60.00", "40.00", "50.00"]
        )
        self.assertIn(os.path.join("rerun", "2"), f_result.rebuilt[0].output_file)

    def testRebuildIterationWithoutABandwidthIsAnError(self) -> None:
        """An iteration line whose bandwidth is not a number stops the build."""
        f_row = writeCutShortRun(self.m_dir, "src", ["n/a", "100.00"])
        self.ior("src", [f_row])
        self.assertRebuildFails("has no bandwidth")

    def testRebuildLeavesAShortRowWithoutMeasurementsAFailedRun(self) -> None:
        """A short row with every measurement empty is a failed run (nan), not rebuilt."""
        self.ior(
            "src", [["2", "4", "64K", "write", "", ""], iorRow("1", 4, "64K", "write")]
        )
        f_result = paperdata.buildDataset(self.rebuild(), self.m_dir)
        self.assertEqual(f_result.empty, [(2, 4, "64K", "write")])
        self.assertEqual(f_result.rebuilt, [])
        self.assertEqual(f_result.lines[2].split("\t")[4:7], ["nan"] * 3)

    def testRebuildFlagsBandwidthsPrintedAsWholeNumbers(self) -> None:
        """IOR prints large bandwidths without decimals; such a rebuild is flagged."""
        f_row = writeCutShortRun(self.m_dir, "src", ["3601", "4000.50"])
        self.ior("src", [f_row])
        f_result = paperdata.buildDataset(self.rebuild(), self.m_dir)
        self.assertTrue(f_result.rebuilt[0].whole_numbers)
        self.assertEqual(
            f_result.lines[1].split("\t")[4:7], ["4000.50", "3601.00", "3800.75"]
        )

    def testRebuildNeedsTheRepetitions(self) -> None:
        """Without IOR's 'repetitions' line the 'k of n' cannot be told."""
        f_row = writeCutShortRun(self.m_dir, "src", ["100.00"], f_repetitions=None)
        self.ior("src", [f_row])
        self.assertRebuildFails("does not give its repetitions")

    def testPlaceholderRuleThatMatchesNoMissingRunIsAnError(self) -> None:
        """A placeholder rule for a run that exists is stale and stops the build."""
        self.iorWithAGap()
        f_rule = PlaceholderRule(Selection([2], [4], ["1M"], ["read"]), 1)
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec(
                    "o.tsv",
                    "ior",
                    "src",
                    f_placeholders=[f_rule],
                    f_fill=paperdata.FILL_ZERO,
                ),
                self.m_dir,
            )
        self.assertIn("applies to no missing run", str(f_ctx.exception))

    def testPlaceholderRuleValueThatMatchesNoMissingRunIsAnError(self) -> None:
        """A placeholder rule listing a run that exists next to one that is missing is
        partly stale."""
        self.iorWithAGap()
        f_rule = PlaceholderRule(Selection([4, 2], [4], ["1M"], ["read"]), 1)
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec(
                    "o.tsv",
                    "ior",
                    "src",
                    f_placeholders=[f_rule],
                    f_fill=paperdata.FILL_ZERO,
                ),
                self.m_dir,
            )
        self.assertIn(
            "placeholder rule 0 matches no missing run for nodes 2",
            str(f_ctx.exception),
        )

    def lsmioWithAFailedRun(self) -> None:
        """Nodes 1 and 2 for 4/1M write; the 2-node run has every measurement empty."""
        self.lsmio(
            "src",
            [
                lsmRow("1", 4, "1M", "write"),
                ["2", "4", "1M", "write", "", "", "", "", "", "0"],
            ],
        )

    def testRunWithoutDataIsWrittenAsNanAndReported(self) -> None:
        """A failed run (every measurement empty) gets nan measurements by default and is
        listed in the result; its reported settings, LSMIO's Iterations too, stay."""
        self.lsmioWithAFailedRun()
        f_result = paperdata.buildDataset(
            DatasetSpec("o.tsv", "lsmio", "src"), self.m_dir
        )
        self.assertEqual(f_result.empty, [(2, 4, "1M", "write")])
        self.assertEqual(f_result.lines[2], "2\t4\t1M\twrite" + "\tnan" * 5 + "\t0.00")
        self.lsmio(
            "isrc10",
            [
                lsmRow("1", 4, "1M", "write"),
                ["2", "4", "1M", "write", "", "", "", "", "", "10"],
            ],
        )
        f_result = paperdata.buildDataset(
            DatasetSpec("o.tsv", "lsmio", "isrc10"), self.m_dir
        )
        self.assertEqual(f_result.lines[2], "2\t4\t1M\twrite" + "\tnan" * 5 + "\t10.00")
        f_failed = iorRow("2", 4, "1M", "write")
        f_failed[4:13] = [""] * 9
        self.ior("isrc", [iorRow("1", 4, "1M", "write"), f_failed])
        f_row = (
            paperdata.buildDataset(DatasetSpec("o.tsv", "ior", "isrc"), self.m_dir)
            .lines[2]
            .split("\t")
        )
        self.assertEqual(f_row[4:13], ["nan"] * 9)
        self.assertEqual(f_row[16], "2")

    def testRunWithoutDataIsWrittenAsZerosWithFillZero(self) -> None:
        """With fill zero a failed run is written as zeros."""
        self.lsmioWithAFailedRun()
        f_result = paperdata.buildDataset(
            DatasetSpec("o.tsv", "lsmio", "src", f_fill=paperdata.FILL_ZERO), self.m_dir
        )
        self.assertEqual(f_result.lines[2], "2\t4\t1M\twrite" + "\t0.00" * 6)

    def testOverlappingStitchRulesAreAnError(self) -> None:
        """Two stitch rules that select one run would let the last one win silently."""
        self.lsmio("a", [lsmRow("1", 4, "1M", "write")])
        self.lsmio("b", [lsmRow("1", 4, "1M", "write", "11")])
        self.lsmio("c", [lsmRow("1", 4, "1M", "write", "12")])
        f_spec = DatasetSpec(
            "o.tsv",
            "lsmio",
            "a",
            [StitchRule("b", Selection()), StitchRule("c", Selection())],
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(f_spec, self.m_dir)
        self.assertIn(
            "stitch rules from b and c both select the run for nodes=1",
            str(f_ctx.exception),
        )

    def testRowWiderThanTheHeaderIsAnError(self) -> None:
        """Extra cells would be written past the header without a word."""
        self.lsmio("src", [lsmRow("1", 4, "1M", "write") + ["x", "y"]])
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(DatasetSpec("o.tsv", "lsmio", "src"), self.m_dir)
        self.assertIn("has 12 columns, more than the header's 10", str(f_ctx.exception))

    def testRunWithoutDataIsAnErrorWhenMissingIsError(self) -> None:
        """With missing=error a failed run stops the build like a missing one."""
        self.lsmioWithAFailedRun()
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec("o.tsv", "lsmio", "src", f_missing=paperdata.MISSING_ERROR),
                self.m_dir,
            )
        self.assertIn(
            "nodes=2 stripes=4 block size=1M write has no data", str(f_ctx.exception)
        )

    def testRunWithSomeMeasurementsEmptyIsAnError(self) -> None:
        """A run with only some measurements empty is not a failed run; it is an error."""
        self.lsmio("src", [lsmRow("1", 4, "1M", "write", "100", "", "75")])
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(DatasetSpec("o.tsv", "lsmio", "src"), self.m_dir)
        self.assertIn("has only some of its measurements", str(f_ctx.exception))

    def testGridAddsPlaceholdersForANodeCountNoRunHas(self) -> None:
        """A node count of the grid missing from the whole report becomes placeholders."""
        self.lsmio(
            "src", [lsmRow("1", 4, "1M", "write"), lsmRow("2", 4, "1M", "write")]
        )
        f_spec = DatasetSpec("o.tsv", "lsmio", "src", f_grid=Selection([1, 2, 4]))
        f_result = paperdata.buildDataset(f_spec, self.m_dir)
        self.assertEqual(f_result.placeholders, [(4, 4, "1M", "write")])
        self.assertEqual(len(f_result.lines), 4)

    def testGridAddsPlaceholdersForACombinationNoRunHas(self) -> None:
        """Every stripe count, block size and operation of the grid is expected."""
        self.lsmio("src", [lsmRow("1", 4, "1M", "write")])
        f_spec = DatasetSpec(
            "o.tsv",
            "lsmio",
            "src",
            f_grid=Selection(None, None, None, ["read", "write"]),
        )
        f_result = paperdata.buildDataset(f_spec, self.m_dir)
        self.assertEqual(f_result.placeholders, [(1, 4, "1M", "read")])

    def testRunOutsideTheGridIsAnError(self) -> None:
        """A report row the grid does not list is an error, not an extra chart row."""
        self.lsmio(
            "src", [lsmRow("1", 4, "1M", "write"), lsmRow("2", 4, "1M", "write")]
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec("o.tsv", "lsmio", "src", f_grid=Selection([1])), self.m_dir
            )
        self.assertIn("1 run(s) outside the grid", str(f_ctx.exception))
        self.assertIn("nodes=2 stripes=4 block size=1M write", str(f_ctx.exception))

    def testCorruptCsvIsAnError(self) -> None:
        """A field over the csv module's limit (an unbalanced quote) is reported, not a traceback."""
        f_dir = os.path.join(self.m_dir, "src")
        os.makedirs(f_dir)
        with open(os.path.join(f_dir, "lsm-report.csv"), "w") as f_file:
            f_file.write('1,4,"' + "x" * 200000 + "\n")
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(DatasetSpec("o.tsv", "lsmio", "src"), self.m_dir)
        self.assertIn("malformed row", str(f_ctx.exception))


class PaperDataGenerateTest(unittest.TestCase):
    """generate: writing the TSVs."""

    def setUp(self) -> None:
        self.m_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.m_tmp.cleanup)
        self.m_data: str = os.path.join(self.m_tmp.name, "data")
        self.m_out: str = os.path.join(self.m_tmp.name, "out")
        writeReport(
            self.m_data,
            "a",
            "lsm-report.csv",
            [lsmRow("1", 4, "1M", "write"), lsmRow("2", 4, "1M", "write")],
        )

    def testWritesEveryTsvWithCrlfLineEnds(self) -> None:
        """Files land under the output dir, each line ends in CRLF, the last one too."""
        f_sources = paperdata.PaperSources(
            [
                DatasetSpec("hdd/bm/a.tsv", "lsmio", "a"),
                DatasetSpec("b.tsv", "lsmio", "a"),
            ],
            [],
        )
        f_results = paperdata.generate(f_sources, self.m_data, self.m_out)
        self.assertEqual(len(f_results), 2)
        with open(os.path.join(self.m_out, "hdd", "bm", "a.tsv"), "rb") as f_file:
            f_bytes = f_file.read()
        self.assertTrue(f_bytes.endswith(b"\r\n"))
        self.assertEqual(f_bytes.count(b"\n"), f_bytes.count(b"\r\n"))
        self.assertEqual(f_bytes.count(b"\r\n"), 3)
        self.assertTrue(os.path.isfile(os.path.join(self.m_out, "b.tsv")))
        self.assertEqual(sorted(os.listdir(self.m_out)), ["b.tsv", "hdd"])
        self.assertEqual(os.listdir(os.path.join(self.m_out, "hdd", "bm")), ["a.tsv"])

    def testLeavesTheExistingTsvsWhenAFileCannotBeWritten(self) -> None:
        """A write failure is a PaperDataError; the old TSVs stay and no temporary file is left."""
        os.makedirs(os.path.join(self.m_out, "b.tsv.tmp"))
        with open(os.path.join(self.m_out, "a.tsv"), "wb") as f_file:
            f_file.write(b"old")
        f_sources = paperdata.PaperSources(
            [DatasetSpec("a.tsv", "lsmio", "a"), DatasetSpec("b.tsv", "lsmio", "a")], []
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.generate(f_sources, self.m_data, self.m_out)
        self.assertIn("cannot write the output", str(f_ctx.exception))
        with open(os.path.join(self.m_out, "a.tsv"), "rb") as f_file:
            self.assertEqual(f_file.read(), b"old")
        self.assertFalse(os.path.exists(os.path.join(self.m_out, "a.tsv.tmp")))
        self.assertFalse(os.path.exists(os.path.join(self.m_out, "b.tsv")))

    def testWarnsForEveryPaddedRow(self) -> None:
        """Each run cut short is reported as a warning naming the run."""
        writeReport(
            self.m_data,
            "short",
            "ior-report.csv",
            [iorRow("1", 4, "1M", "write")[:14], iorRow("2", 4, "1M", "write")],
        )
        f_sources = paperdata.PaperSources(
            [DatasetSpec("short.tsv", "ior", "short")], []
        )
        with patch.object(paperdata.Console, "warning") as f_warning:
            paperdata.generate(f_sources, self.m_data, self.m_out)
        f_warning.assert_called_once()
        self.assertIn(
            "nodes=1 stripes=4 block size=1M write", f_warning.call_args[0][0]
        )
        self.assertIn("fewer columns than the header", f_warning.call_args[0][0])

    def testWarnsForEveryRebuiltRun(self) -> None:
        """A rebuilt run is reported with how many of its iterations it finished."""
        f_row = writeCutShortRun(self.m_data, "short", ["100.00", "200.00", "300.00"])
        writeReport(self.m_data, "short", "ior-report.csv", [f_row])
        f_sources = paperdata.PaperSources(
            [
                DatasetSpec(
                    "short.tsv", "ior", "short", f_cut_short=paperdata.CUT_SHORT_REBUILD
                )
            ],
            [],
        )
        with patch.object(paperdata.Console, "warning") as f_warning:
            paperdata.generate(f_sources, self.m_data, self.m_out)
        f_warning.assert_called_once()
        f_text = f_warning.call_args[0][0]
        self.assertIn(
            "nodes=2 stripes=4 block size=64K write has no IOR summary", f_text
        )
        self.assertIn("rebuilt from the 3 of 10 iterations it finished", f_text)

    def testWarnsWhenARebuiltRunHasWholeNumberBandwidths(self) -> None:
        """A rebuild from bandwidths printed without decimals gets a second warning."""
        f_row = writeCutShortRun(self.m_data, "short", ["3601", "4000"])
        writeReport(self.m_data, "short", "ior-report.csv", [f_row])
        f_sources = paperdata.PaperSources(
            [
                DatasetSpec(
                    "short.tsv", "ior", "short", f_cut_short=paperdata.CUT_SHORT_REBUILD
                )
            ],
            [],
        )
        with patch.object(paperdata.Console, "warning") as f_warning:
            paperdata.generate(f_sources, self.m_data, self.m_out)
        self.assertEqual(f_warning.call_count, 2)
        self.assertIn("as whole numbers", f_warning.call_args_list[1][0][0])
        self.assertIn("good to 0.5 MiB/s", f_warning.call_args_list[1][0][0])

    def testWarnsForEveryRunWithoutData(self) -> None:
        """Each failed run is reported as a warning naming the run and how it was written."""
        writeReport(
            self.m_data,
            "failed",
            "lsm-report.csv",
            [
                lsmRow("1", 4, "1M", "write"),
                ["2", "4", "1M", "write", "", "", "", "", "", "0"],
            ],
        )
        for f_fill, f_written in [
            (paperdata.FILL_NAN, "written as nan (a gap)"),
            (paperdata.FILL_ZERO, "written as zeros"),
        ]:
            with self.subTest(f_fill=f_fill):
                f_spec = DatasetSpec("failed.tsv", "lsmio", "failed", f_fill=f_fill)
                with patch.object(paperdata.Console, "warning") as f_warning:
                    paperdata.generate(
                        paperdata.PaperSources([f_spec], []), self.m_data, self.m_out
                    )
                f_warning.assert_called_once()
                self.assertIn(
                    "nodes=2 stripes=4 block size=1M write has no data",
                    f_warning.call_args[0][0],
                )
                self.assertIn(f_written, f_warning.call_args[0][0])

    def testTargetThatIsADirectoryChangesNothing(self) -> None:
        """An output path that is a directory is found before any TSV is replaced."""
        os.makedirs(os.path.join(self.m_out, "b.tsv"))
        with open(os.path.join(self.m_out, "a.tsv"), "wb") as f_file:
            f_file.write(b"old")
        f_sources = paperdata.PaperSources(
            [DatasetSpec("a.tsv", "lsmio", "a"), DatasetSpec("b.tsv", "lsmio", "a")], []
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.generate(f_sources, self.m_data, self.m_out)
        self.assertIn("is a directory", str(f_ctx.exception))
        with open(os.path.join(self.m_out, "a.tsv"), "rb") as f_file:
            self.assertEqual(f_file.read(), b"old")
        self.assertFalse(os.path.exists(os.path.join(self.m_out, "a.tsv.tmp")))

    def testWritesNothingWhenADatasetFailsToBuild(self) -> None:
        """A failing dataset stops the run before any TSV is written."""
        f_sources = paperdata.PaperSources(
            [
                DatasetSpec("a.tsv", "lsmio", "a"),
                DatasetSpec("b.tsv", "lsmio", "nowhere"),
            ],
            [],
        )
        with self.assertRaises(PaperDataError):
            paperdata.generate(f_sources, self.m_data, self.m_out)
        self.assertFalse(os.path.exists(os.path.join(self.m_out, "a.tsv")))

    def testWarnsForEveryPlaceholder(self) -> None:
        """Each placeholder row is reported as a warning naming the run."""
        writeReport(
            self.m_data,
            "gap",
            "lsm-report.csv",
            [
                lsmRow("1", 4, "1M", "write"),
                lsmRow("2", 4, "1M", "write"),
                lsmRow("1", 4, "1M", "read"),
            ],
        )
        f_sources = paperdata.PaperSources([DatasetSpec("gap.tsv", "lsmio", "gap")], [])
        with patch.object(paperdata.Console, "warning") as f_warning:
            paperdata.generate(f_sources, self.m_data, self.m_out)
        f_warning.assert_called_once()
        self.assertIn("nodes=2 stripes=4 block size=1M read", f_warning.call_args[0][0])
        self.assertIn("placeholder of nan (a gap)", f_warning.call_args[0][0])


def sourcesDoc() -> Dict[str, Any]:
    """A valid sources.yaml document with one ior dataset and one figure."""
    return {
        "schema": 1,
        "datasets": [
            {
                "output": "hdd/a.tsv",
                "kind": "ior",
                "source": "viking/a",
                "stitch": [
                    {"source": "viking/b", "nodes": [24], "block_sizes": ["1M"]}
                ],
                "fill": "zero",
                "placeholders": [{"nodes": [24], "copy_from_node": 16}],
            }
        ],
        "figures": [
            {
                "file": "f.pdf",
                "title": "T",
                "y_label": "Y",
                "y_divisor": 1024,
                "series": [
                    {
                        "label": "L",
                        "dataset": "hdd/a.tsv",
                        "stripes": 4,
                        "block_size": "64K",
                        "op": "write",
                    }
                ],
            }
        ],
    }


class PaperSourcesWithoutYamlTest(unittest.TestCase):
    """loadSources on a host without PyYAML."""

    def testMissingPyYamlIsReported(self) -> None:
        """Without PyYAML the error says what to install instead of a traceback."""
        with tempfile.TemporaryDirectory() as f_dir:
            f_path = os.path.join(f_dir, "sources.yaml")
            with open(f_path, "w") as f_file:
                f_file.write(json.dumps(sourcesDoc()))
            with patch.dict(sys.modules, {"yaml": None}):
                with self.assertRaises(PaperDataError) as f_ctx:
                    paperdata.loadSources(f_path)
        self.assertIn("needs PyYAML", str(f_ctx.exception))


@unittest.skipUnless(_HAVE_YAML, _NO_YAML)
class PaperSourcesTest(unittest.TestCase):
    """loadSources: validation of sources.yaml."""

    def setUp(self) -> None:
        self.m_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.m_tmp.cleanup)
        self.m_path: str = os.path.join(self.m_tmp.name, "sources.yaml")

    def doc(self) -> Dict[str, Any]:
        return sourcesDoc()

    def load(self, f_doc: Any) -> paperdata.PaperSources:
        with open(self.m_path, "w") as f_file:
            # JSON is YAML; the YAML-only behaviour is tested with YAML text below
            f_file.write(f_doc if isinstance(f_doc, str) else json.dumps(f_doc))
        return paperdata.loadSources(self.m_path)

    def testLoadsAValidDocument(self) -> None:
        """A valid sources.yaml yields its datasets, stitch rules, placeholder rules and figures."""
        f_sources = self.load(self.doc())
        f_spec = f_sources.datasets[0]
        self.assertEqual(
            (f_spec.output, f_spec.kind, f_spec.source),
            ("hdd/a.tsv", "ior", "viking/a"),
        )
        self.assertEqual(f_spec.missing, paperdata.MISSING_PLACEHOLDER)
        self.assertEqual(f_spec.stitch[0].source, "viking/b")
        self.assertTrue(f_spec.stitch[0].selection.selects((24, 4, "1M", "write")))
        self.assertFalse(f_spec.stitch[0].selection.selects((16, 4, "1M", "write")))
        self.assertFalse(f_spec.stitch[0].selection.selects((24, 4, "64K", "write")))
        self.assertEqual(f_spec.placeholders[0].copy_from_node, 16)
        f_figure = f_sources.figures[0]
        self.assertEqual((f_figure.file, f_figure.y_divisor), ("f.pdf", 1024.0))
        self.assertEqual(f_figure.series[0].label, "L")

    def testFiguresAreOptionalAndDivisorDefaultsToOne(self) -> None:
        """Without figures a sources.yaml is valid for 'latex data'; y_divisor defaults to 1."""
        f_doc = self.doc()
        del f_doc["figures"]
        self.assertEqual(self.load(f_doc).figures, [])
        f_doc = self.doc()
        del f_doc["figures"][0]["y_divisor"]
        self.assertEqual(self.load(f_doc).figures[0].y_divisor, 1.0)

    def assertRejected(self, f_doc: Any, f_text: str) -> None:
        with self.assertRaises(PaperDataError) as f_ctx:
            self.load(f_doc)
        self.assertIn(f_text, str(f_ctx.exception))

    def testRejectsADocumentThatIsNotUsable(self) -> None:
        """Unreadable, non-YAML, wrongly shaped or wrong-schema documents are rejected."""
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.loadSources(os.path.join(self.m_tmp.name, "missing.yaml"))
        self.assertIn("cannot read", str(f_ctx.exception))
        self.assertRejected("{not yaml", "not valid YAML")
        self.assertRejected("", "top level must be an object")
        self.assertRejected([], "top level must be an object")
        f_doc = self.doc()
        f_doc["schema"] = 2
        self.assertRejected(f_doc, "schema must be 1")
        f_doc = self.doc()
        f_doc["datasets"] = []
        self.assertRejected(f_doc, "datasets must be a non-empty list")

    def testRejectsBadDatasets(self) -> None:
        """Each field of a dataset is checked."""
        for f_change, f_text in [
            ({"output": "/abs/a.tsv"}, "relative path"),
            ({"output": "../a.tsv"}, "relative path"),
            ({"source": "../x"}, "relative path"),
            ({"kind": "lmp"}, "kind 'lmp'"),
            ({"output": ""}, "'output' must be a non-empty string"),
            ({"missing": "zero"}, "missing 'zero'"),
            ({"stitch": {}}, "stitch must be a list"),
            ({"stitch": [{"source": "viking/b", "colour": 1}]}, "unknown field"),
            ({"stitch": [{"source": "viking/b", "nodes": ["24"]}]}, "list of integers"),
            ({"stitch": [{"source": "viking/b", "ops": [1]}]}, "list of strings"),
            ({"stitch": ["x"]}, "must be an object"),
            ({"placeholders": {}}, "placeholders must be a list"),
            ({"placeholders": [{"nodes": [1]}]}, "copy_from_node must be an integer"),
            ({"placeholders": ["x"]}, "must be an object"),
            ({"kind": "lsmio"}, "placeholders apply to ior datasets only"),
            ({"stiches": []}, "unknown field(s) stiches"),
            ({"stitch": [{"source": "./viking/a"}]}, "is the dataset's own source"),
            ({"grid": []}, "grid must be an object"),
            ({"grid": {"nodes": []}}, "grid.nodes must not be empty"),
            ({"grid": {"node": [1]}}, "unknown field(s) node"),
        ]:
            with self.subTest(f_change=f_change):
                f_doc = self.doc()
                f_doc["datasets"][0].update(f_change)
                self.assertRejected(f_doc, f_text)
        f_doc = self.doc()
        f_doc["datasets"] = ["x"]
        self.assertRejected(f_doc, "must be an object")

    def testRejectsTwoDatasetsWithTheSameOutput(self) -> None:
        """Two datasets may not write one file."""
        f_doc = self.doc()
        f_doc["datasets"].append(dict(f_doc["datasets"][0]))
        self.assertRejected(f_doc, "write the same output")
        f_doc = self.doc()
        f_doc["datasets"].append(dict(f_doc["datasets"][0], output="./hdd/a.tsv"))
        self.assertRejected(f_doc, "write the same output")
        # one file on a file system that ignores case (macOS by default)
        f_doc = self.doc()
        f_doc["datasets"].append(dict(f_doc["datasets"][0], output="HDD/A.tsv"))
        self.assertRejected(f_doc, "write the same output")

    def testRejectsTwoFiguresWithTheSameFile(self) -> None:
        """The second figure would overwrite the first PDF; case is ignored, as for outputs."""
        f_doc = self.doc()
        f_doc["figures"].append(dict(f_doc["figures"][0], file="./F.pdf"))
        self.assertRejected(f_doc, "two figures write the same file")
        f_doc = self.doc()
        f_doc["datasets"].append(dict(f_doc["datasets"][0], output="hdd/a.tsv.tmp"))
        self.assertRejected(f_doc, "is the temporary file of output hdd/a.tsv")

    def testRejectsUnknownFieldsEverywhere(self) -> None:
        """A misspelt field at the top level, in a figure or in a series is an error."""
        f_doc = self.doc()
        f_doc["figure"] = []
        self.assertRejected(f_doc, "unknown field(s) figure")
        f_doc = self.doc()
        f_doc["figures"][0]["ylabel"] = "Y"
        self.assertRejected(f_doc, "figures[0]: unknown field(s) ylabel")
        f_doc = self.doc()
        f_doc["figures"][0]["series"][0]["stripe"] = 4
        self.assertRejected(f_doc, "figures[0].series[0]: unknown field(s) stripe")

    def testSchemaMustBeTheInteger1(self) -> None:
        """YAML's true equals 1 in Python; it is not schema 1."""
        f_doc = self.doc()
        f_doc["schema"] = True
        self.assertRejected(f_doc, "schema must be 1, found True")

    def testGridAtTheTopIsTheDefaultAndADatasetGridReplacesIt(self) -> None:
        """The top-level grid applies to every dataset without a grid of its own."""
        f_doc = self.doc()
        f_doc["grid"] = {"nodes": [1, 2], "ops": ["read", "write"]}
        f_doc["datasets"].append(
            {
                "output": "b.tsv",
                "kind": "lsmio",
                "source": "viking/c",
                "grid": {"stripes": [4]},
            }
        )
        f_first, f_second = self.load(f_doc).datasets
        self.assertEqual(
            (f_first.grid.nodes, f_first.grid.ops), ([1, 2], ["read", "write"])
        )
        self.assertEqual((f_second.grid.nodes, f_second.grid.stripes), (None, [4]))

    def testSeriesMayNameItsDatasetWithAnEquivalentPath(self) -> None:
        """'./hdd/a.tsv' names the dataset whose output is 'hdd/a.tsv'."""
        f_doc = self.doc()
        f_doc["figures"][0]["series"][0]["dataset"] = "./hdd/a.tsv"
        self.assertEqual(self.load(f_doc).figures[0].series[0].dataset, "./hdd/a.tsv")

    def testRejectsAKeyGivenTwice(self) -> None:
        """A repeated key is an error, not PyYAML's silent last-one-wins."""
        self.assertRejected(
            "schema: 1\n"
            "datasets:\n"
            "  - output: hdd/a.tsv\n"
            "    kind: ior\n"
            "    kind: lsmio\n"
            "    source: viking/a\n",
            "found the key 'kind' twice",
        )

    def testMergedKeysMayBeOverridden(self) -> None:
        """A key that overrides one merged in with '<<' is not a repeat."""
        f_sources = self.load(
            "schema: 1\n"
            "datasets:\n"
            "  - {output: hdd/a.tsv, kind: ior, source: viking/a}\n"
            "figures:\n"
            "  - file: f.pdf\n"
            "    title: T\n"
            "    y_label: Y\n"
            "    series:\n"
            "      - &write {label: W, dataset: hdd/a.tsv, stripes: 4, block_size: 64K, op: write}\n"
            "      - {<<: *write, label: R, op: read}\n"
        )
        f_read = f_sources.figures[0].series[1]
        self.assertEqual(
            (f_read.label, f_read.op, f_read.block_size), ("R", "read", "64K")
        )

    def testUnquotedYesOrNoIsRejected(self) -> None:
        """YAML reads an unquoted no as a boolean; the schema check catches it."""
        self.assertRejected(
            "schema: 1\n"
            "datasets:\n"
            "  - output: hdd/a.tsv\n"
            "    kind: ior\n"
            "    source: viking/a\n"
            "    stitch:\n"
            "      - {source: viking/b, ops: [no]}\n",
            "list of strings",
        )

    def testYamlNanOrInfinityIsNotADivisor(self) -> None:
        """YAML's .nan and .inf are floats; neither is a usable y_divisor."""
        for f_value in (".nan", ".inf"):
            with self.subTest(f_value=f_value):
                self.assertRejected(
                    "schema: 1\n"
                    "datasets: [{output: a.tsv, kind: lsmio, source: s}]\n"
                    "figures:\n"
                    f"  - {{file: f.pdf, title: T, y_label: Y, y_divisor: {f_value},\n"
                    "     series: [{label: L, dataset: a.tsv, stripes: 4, block_size: 1M, op: read}]}\n",
                    "y_divisor must be a positive finite number",
                )

    def testSchemaMustNotBeAFloat(self) -> None:
        """schema 1.0 equals 1 in Python; it is not the integer schema 1."""
        f_doc = self.doc()
        f_doc["schema"] = 1.0
        self.assertRejected(f_doc, "schema must be 1, found 1.0")

    def testRejectsFillAndPlaceholderRulesThatDoNotFit(self) -> None:
        """fill is nan or zero; placeholder rules copy settings, so they need fill zero."""
        f_doc = self.doc()
        f_doc["datasets"][0]["fill"] = "blank"
        self.assertRejected(f_doc, "fill 'blank' must be 'nan' or 'zero'")
        f_doc = self.doc()
        del f_doc["datasets"][0]["fill"]
        self.assertRejected(f_doc, "they need fill 'zero'")
        f_doc = self.doc()
        del f_doc["datasets"][0]["placeholders"]
        del f_doc["datasets"][0]["fill"]
        self.assertEqual(self.load(f_doc).datasets[0].fill, paperdata.FILL_NAN)

    def testCutShortIsKeepOrRebuildAndRebuildIsForIorOnly(self) -> None:
        """cut_short defaults to keep; rebuild reads IOR outputs, so an lsmio dataset
        cannot have it."""
        self.assertEqual(
            self.load(self.doc()).datasets[0].cut_short, paperdata.CUT_SHORT_KEEP
        )
        f_doc = self.doc()
        f_doc["datasets"][0]["cut_short"] = "rebuild"
        self.assertEqual(
            self.load(f_doc).datasets[0].cut_short, paperdata.CUT_SHORT_REBUILD
        )
        f_doc["datasets"][0]["cut_short"] = "drop"
        self.assertRejected(f_doc, "cut_short 'drop' must be 'keep' or 'rebuild'")
        f_doc = self.doc()
        f_doc["datasets"][0].update(kind="lsmio", cut_short="rebuild")
        del f_doc["datasets"][0]["placeholders"]
        self.assertRejected(f_doc, "cut_short 'rebuild' applies to ior datasets only")

    def testRejectsOutputsThatAreNotFilesOrNestInEachOther(self) -> None:
        """An output must name a file, and one output cannot be the directory of another."""
        for f_output in (".", "sub/"):
            with self.subTest(f_output=f_output):
                f_doc = self.doc()
                f_doc["datasets"][0]["output"] = f_output
                del f_doc["figures"]
                self.assertRejected(f_doc, "must name a file")
        f_doc = self.doc()
        f_doc["datasets"].append(
            {"output": "hdd", "kind": "lsmio", "source": "viking/c"}
        )
        self.assertRejected(f_doc, "output hdd is a directory of output hdd/a.tsv")

    def testRejectsBadFigures(self) -> None:
        """Each field of a figure and its series is checked, including the dataset reference."""
        for f_change, f_text in [
            ({"y_divisor": 0}, "y_divisor must be a positive finite number"),
            ({"y_divisor": "1"}, "y_divisor must be a positive finite number"),
            ({"file": "f.png"}, "must end in .pdf"),
            ({"y_divisor": 10**400}, "y_divisor must be a positive finite number"),
            ({"series": []}, "series must be a non-empty list"),
            ({"series": ["x"]}, "must be an object"),
            ({"title": ""}, "'title' must be a non-empty string"),
        ]:
            with self.subTest(f_change=f_change):
                f_doc = self.doc()
                f_doc["figures"][0].update(f_change)
                self.assertRejected(f_doc, f_text)
        for f_change, f_text in [
            ({"dataset": "hdd/other.tsv"}, "is not the output of any dataset"),
            ({"stripes": "4"}, "stripes must be an integer"),
            ({"op": "append"}, "must be 'read' or 'write'"),
            ({"label": ""}, "'label' must be a non-empty string"),
        ]:
            with self.subTest(f_change=f_change):
                f_doc = self.doc()
                f_doc["figures"][0]["series"][0].update(f_change)
                self.assertRejected(f_doc, f_text)
        f_doc = self.doc()
        f_doc["figures"] = {}
        self.assertRejected(f_doc, "figures must be a list")
        f_doc = self.doc()
        f_doc["figures"] = ["x"]
        self.assertRejected(f_doc, "must be an object")

    def testSeriesOpFollowsDatasetKind(self) -> None:
        """epocpp-runtime series take 'runtime'; epocpp-cost series take a backend name."""
        f_doc = {
            "schema": 1,
            "datasets": [
                {"output": "rt.tsv", "kind": "epocpp-runtime", "source": "s1"},
                {"output": "cost.tsv", "kind": "epocpp-cost", "source": "s2"},
            ],
            "figures": [
                {
                    "file": "f.pdf",
                    "title": "T",
                    "y_label": "Y",
                    "series": [
                        {
                            "label": "RT",
                            "dataset": "rt.tsv",
                            "stripes": 4,
                            "block_size": "1M",
                            "op": "runtime",
                        },
                        {
                            "label": "C",
                            "dataset": "cost.tsv",
                            "stripes": 4,
                            "block_size": "1M",
                            "op": "native",
                        },
                    ],
                }
            ],
        }
        f_loaded = self.load(f_doc)
        self.assertEqual(len(f_loaded.figures[0].series), 2)
        f_bad_rt = json.loads(json.dumps(f_doc))
        f_bad_rt["figures"][0]["series"][0]["op"] = "write"
        self.assertRejected(f_bad_rt, "must be 'runtime'")
        f_bad_cost = json.loads(json.dumps(f_doc))
        f_bad_cost["figures"][0]["series"][1]["op"] = "write"
        self.assertRejected(
            f_bad_cost, "must be 'adios2', 'native', 'plugin' or 'posix'"
        )


class PaperDataReadSeriesTest(unittest.TestCase):
    """readSeries: the points of one series of a TSV."""

    def testReturnsTheSeriesSortedByNodeCount(self) -> None:
        """Only the rows of the series' stripe count, block size and operation, by node count."""
        with tempfile.TemporaryDirectory() as f_dir:
            f_path = os.path.join(f_dir, "x.tsv")
            with open(f_path, "w", newline="") as f_file:
                f_file.write("Concurrency\tReplication\tBlock size\tAccess\tMax\r\n")
                for f_row in [
                    "10\t4\t64K\twrite\t300.00",
                    "2\t4\t64K\twrite\t200.00",
                    "2\t4\t64K\tread\t999.00",
                    "2\t16\t64K\twrite\t998.00",
                    "2\t4\t1M\twrite\t997.00",
                ]:
                    f_file.write(f_row + "\r\n")
            f_series = paperdata.SeriesSpec("L", "x.tsv", 4, "64K", "write")
            self.assertEqual(
                paperdata.readSeries(f_path, f_series), ([2, 10], [200.0, 300.0])
            )
            f_none = paperdata.SeriesSpec("L", "x.tsv", 4, "8M", "write")
            self.assertEqual(paperdata.readSeries(f_path, f_none), ([], []))
        with tempfile.TemporaryDirectory() as f_dir:
            f_cost_path = os.path.join(f_dir, "cost.tsv")
            with open(f_cost_path, "w", newline="") as f_file:
                f_file.write(
                    "N\tStripes\tBlockSize\tBackend\tBestRuntime\tBaseline\tIOCost\r\n"
                )
                f_file.write("2\t4\t1M\tnative\t2.35\t1.22\t1.13\r\n")
                f_file.write("4\t4\t1M\tnative\t1.90\r\n")
            f_cost_series = paperdata.SeriesSpec("N", "cost.tsv", 4, "1M", "native", 6)
            self.assertEqual(
                paperdata.readSeries(f_cost_path, f_cost_series), ([2], [1.13])
            )
            f_epbw_path = os.path.join(f_dir, "epbw.tsv")
            with open(f_epbw_path, "w", newline="") as f_file:
                f_file.write("\r\n")
                f_file.write("1\t4\t1M\r\n")
                f_file.write("1\t4\t1M\twrite\t0.00\t0.00\t0.00" + "\tNA" * 8 + "\r\n")
                f_file.write(
                    "2\t4\t1M\twrite\t100.00\t80.00\t50.00\t10\t100\t100\tok\t66.67\t1.50\r\n"
                )
            f_epbw_series = paperdata.SeriesSpec("E", "epbw.tsv", 4, "1M", "write", 11)
            self.assertEqual(
                paperdata.readSeries(f_epbw_path, f_epbw_series),
                ([1, 2], [0.0, 66.67]),
            )
            # A measured epocpp-bw row lacking Effective raises PaperDataError rather than mixing Best
            with open(f_epbw_path, "a", newline="") as f_file:
                f_file.write(
                    "4\t4\t1M\twrite\t200.00\t180.00\t150.00\t10\t100\t100\tok\t\t\r\n"
                )
            with self.assertRaises(PaperDataError) as f_ctx:
                paperdata.readSeries(f_epbw_path, f_epbw_series)
            self.assertIn("lacks Effective bandwidth", str(f_ctx.exception))

            # A non-zero row with Runs=NA and Effective=NA is still rejected (never falls back to Best)
            f_na_bad_path = os.path.join(f_dir, "epbw-na-bad.tsv")
            with open(f_na_bad_path, "w", newline="") as f_file:
                f_file.write(
                    "2\t4\t1M\twrite\t250.00\t200.00\t150.00\tNA\t100\t100\tok\tNA\tNA\tNA\tNA\r\n"
                )
            with self.assertRaises(PaperDataError) as f_ctx:
                paperdata.readSeries(f_na_bad_path, f_epbw_series)
            self.assertIn("lacks Effective bandwidth", str(f_ctx.exception))

            # Round-trip buildDataset(fill=zero) with both a missing-node placeholder (N=1)
            # and a failed run (N=2, Runs=0, Effective='') alongside a measured run (N=4)
            f_arm_dir = os.path.join(f_dir, "epoc", "outputs-epocpp-native-bw")
            os.makedirs(f_arm_dir, exist_ok=True)
            with open(
                os.path.join(f_arm_dir, "epocpp-report.csv"), "w", newline=""
            ) as f_file:
                f_file.write(",".join(paperdata.EPOCPP_HEADER) + "\n")
                f_file.write("2,4,1M,write,,,,0,,,unknown,,,,\n")
                f_file.write(
                    "4,4,1M,write,100.00,80.00,50.00,10,100,100,ok,66.67,1.50,60.00,40.00\n"
                )
            f_rt_spec = paperdata.DatasetSpec(
                f_output="rt-epbw.tsv",
                f_kind="epocpp-bw",
                f_source="epoc/outputs-epocpp-native-bw",
                f_missing=paperdata.MISSING_PLACEHOLDER,
                f_grid=paperdata.Selection((1, 2, 4), (4,), ("1M",), ("write",)),
                f_fill=paperdata.FILL_ZERO,
            )
            f_rt_res = paperdata.buildDataset(f_rt_spec, f_dir)
            f_rt_tsv = os.path.join(f_dir, "rt-epbw.tsv")
            paperdata.writeLines(f_rt_tsv, f_rt_res.lines)
            self.assertEqual(
                paperdata.readSeries(f_rt_tsv, f_epbw_series),
                ([1, 2, 4], [0.0, 0.0, 66.67]),
            )

    def testMissingTsvIsAnError(self) -> None:
        """A TSV that 'latex data' has not written is reported."""
        f_series = paperdata.SeriesSpec("L", "x.tsv", 4, "64K", "write")
        with self.assertRaises(PaperDataError):
            paperdata.readSeries("/nonexistent/x.tsv", f_series)

    def testMalformedRowIsAnError(self) -> None:
        """A TSV row whose bandwidth is not a number is reported, not a traceback."""
        with tempfile.TemporaryDirectory() as f_dir:
            f_path = os.path.join(f_dir, "x.tsv")
            with open(f_path, "w", newline="") as f_file:
                f_file.write("2\t4\t64K\twrite\tfast\r\n")
            f_series = paperdata.SeriesSpec("L", "x.tsv", 4, "64K", "write")
            with self.assertRaises(PaperDataError) as f_ctx:
                paperdata.readSeries(f_path, f_series)
            self.assertIn("malformed row", str(f_ctx.exception))
            with open(f_path, "w", newline="") as f_file:
                f_file.write('2\t4\t"' + "x" * 200000 + "\r\n")
            with self.assertRaises(PaperDataError) as f_ctx:
                paperdata.readSeries(f_path, f_series)
            self.assertIn("malformed row", str(f_ctx.exception))


class PaperDataVariantsTest(unittest.TestCase):
    """variants-raw and variants-summary: discovery, rounding, ordering, and validation."""

    def setUp(self) -> None:
        self.m_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.m_tmp.cleanup)
        self.m_dir: str = self.m_tmp.name

    def _writePair(
        self,
        f_archive: str,
        f_variant: str,
        f_base_rows: List[List[str]],
        f_run_rows: List[List[str]],
    ) -> None:
        writeReport(
            self.m_dir,
            os.path.join(f_archive, f"outputs-native-{f_variant}:base"),
            "lsm-report.csv",
            f_base_rows,
        )
        writeReport(
            self.m_dir,
            os.path.join(f_archive, f"outputs-native-{f_variant}:run"),
            "lsm-report.csv",
            f_run_rows,
        )

    def _writeSampleArchive(self) -> None:
        f_base = [
            lsmRow("8", 4, "64K", "write", "1024.00", "512.00", "768.00"),
            lsmRow("8", 4, "64K", "read", "2048.00", "1024.00", "1536.00"),
            lsmRow("32", 4, "64K", "write", "4096.00", "2048.00", "3072.00"),
            lsmRow("32", 4, "64K", "read", "8192.00", "4096.00", "6144.00"),
            lsmRow("8", 4, "1M", "write", "2048.00", "1000.00", "1500.00"),
            lsmRow("8", 4, "1M", "read", "4096.00", "2000.00", "3000.00"),
            lsmRow("8", 16, "8M", "write", "5000.00", "2500.00", "3500.00"),
        ]
        f_vsort = [
            lsmRow("8", 4, "64K", "write", "1126.40", "600.00", "900.00"),
            lsmRow("8", 4, "64K", "read", "2048.00", "1000.00", "1500.00"),
            lsmRow("32", 4, "64K", "write", "3891.20", "1800.00", "2800.00"),
            lsmRow("32", 4, "64K", "read", "6144.00", "3000.00", "4500.00"),
            lsmRow("8", 4, "1M", "write", "2252.80", "1200.00", "1800.00"),
            lsmRow("8", 4, "1M", "read", "4096.00", "2000.00", "3000.00"),
            lsmRow("8", 16, "8M", "write", "5500.00", "2700.00", "3800.00"),
        ]
        f_btree = [
            lsmRow("8", 4, "64K", "write", "921.60", "400.00", "700.00"),
            lsmRow("8", 4, "64K", "read", "1843.20", "900.00", "1400.00"),
            lsmRow("32", 4, "64K", "write", "4300.80", "2100.00", "3200.00"),
            lsmRow("32", 4, "64K", "read", "4096.00", "2000.00", "3000.00"),
            lsmRow("8", 4, "1M", "write", "2048.00", "1000.00", "1500.00"),
            lsmRow("8", 4, "1M", "read", "4096.00", "2000.00", "3000.00"),
            lsmRow("8", 16, "8M", "write", "4500.00", "2200.00", "3100.00"),
        ]
        self._writePair("arch", "vsort", f_base, f_vsort)
        self._writePair("arch", "btree", f_base, f_btree)

    def testVariantsRawAndSummaryBuildExpectedRows(self) -> None:
        self._writeSampleArchive()
        f_raw = paperdata.buildDataset(
            DatasetSpec(
                "raw.tsv",
                "variants-raw",
                "arch",
                f_missing=paperdata.MISSING_ERROR,
                f_grid=Selection([8, 32], [4], ["64K"], ["write", "read"]),
                f_variants=[
                    paperdata.VariantSpec("vsort"),
                    paperdata.VariantSpec("btree"),
                ],
            ),
            self.m_dir,
        )
        self.assertEqual(f_raw.lines[0], "\t".join(paperdata.VARIANTS_RAW_HEADER))
        # default block (4 rows) + vsort (4 rows) + btree (4 rows)
        self.assertEqual(len(f_raw.lines), 1 + 12)
        self.assertEqual(
            f_raw.lines[1],
            "default\t8\t4\t64K\twrite\t1024.00\t512.00\t768.00\t1.00\t1024.00\t0.00",
        )
        self.assertEqual(
            f_raw.lines[5],
            "vsort\t8\t4\t64K\twrite\t1126.40\t600.00\t900.00\t1.10\t1024.00\t10.00",
        )
        self.assertEqual(
            f_raw.lines[9],
            "btree\t8\t4\t64K\twrite\t921.60\t400.00\t700.00\t0.90\t1024.00\t-10.00",
        )

        # Summary projects a subset of the same archive without erroring on extra keys
        f_sum = paperdata.buildDataset(
            DatasetSpec(
                "sum.tsv",
                "variants-summary",
                "arch",
                f_missing=paperdata.MISSING_ERROR,
                f_grid=Selection([8, 32], [4], ["64K"], ["write", "read"]),
                f_variants=[
                    paperdata.VariantSpec("vsort", 1),
                    paperdata.VariantSpec("btree", 2),
                ],
            ),
            self.m_dir,
        )
        self.assertEqual(
            f_sum.lines[0],
            "ypos\tvariant\tfamily\tw8_64k_pct\tr8_64k_pct\tw32_64k_pct\tr32_64k_pct"
            "\tw8_64k_gib\tr8_64k_gib\tw32_64k_gib\tr32_64k_gib",
        )
        self.assertEqual(
            f_sum.lines[1],
            "1\tvsort\t1\t10.00\t0.00\t-5.00\t-25.00\t1.10\t2.00\t3.80\t6.00",
        )
        self.assertEqual(
            f_sum.lines[2],
            "0\tbtree\t2\t-10.00\t-10.00\t5.00\t-50.00\t0.90\t1.80\t4.20\t4.00",
        )

    def testVariantsRawDefaultOrderAndNaturalBlockSort(self) -> None:
        self._writePair(
            "arch",
            "zeta",
            [
                lsmRow("8", 4, "8M", "write", "1024.00"),
                lsmRow("8", 4, "64K", "read", "1024.00"),
                lsmRow("8", 4, "64K", "write", "1024.00"),
                lsmRow("8", 4, "1M", "write", "1024.00"),
            ],
            [
                lsmRow("8", 4, "8M", "write", "1024.00"),
                lsmRow("8", 4, "64K", "read", "1024.00"),
                lsmRow("8", 4, "64K", "write", "1024.00"),
                lsmRow("8", 4, "1M", "write", "1024.00"),
            ],
        )
        f_raw = paperdata.buildDataset(
            DatasetSpec(
                "raw.tsv",
                "variants-raw",
                "arch",
                f_missing=paperdata.MISSING_PLACEHOLDER,
            ),
            self.m_dir,
        )
        # Natural block order: 64K < 1M < 8M, write before read
        f_first_four = [tuple(f_line.split("\t")[2:5]) for f_line in f_raw.lines[1:7]]
        self.assertEqual(
            f_first_four,
            [
                ("4", "64K", "write"),
                ("4", "64K", "read"),
                ("4", "1M", "write"),
                ("4", "1M", "read"),
                ("4", "8M", "write"),
                ("4", "8M", "read"),
            ],
        )
        self.assertIn("\tnan\tnan\tnan\tnan\tnan\tnan", f_raw.lines[4])

    def testVariantsDisagreeingBaseReportsAndMissingVariantFail(self) -> None:
        self._writePair(
            "arch",
            "vsort",
            [lsmRow("8", 4, "64K", "write", "1024.00", "500.00", "700.00")],
            [lsmRow("8", 4, "64K", "write", "1100.00", "500.00", "700.00")],
        )
        self._writePair(
            "arch",
            "btree",
            [lsmRow("8", 4, "64K", "write", "999.00", "500.00", "700.00")],
            [lsmRow("8", 4, "64K", "write", "1100.00", "500.00", "700.00")],
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec("raw.tsv", "variants-raw", "arch"), self.m_dir
            )
        self.assertIn("paired :base reports disagree", str(f_ctx.exception))

        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec(
                    "raw.tsv",
                    "variants-raw",
                    "arch",
                    f_variants=[paperdata.VariantSpec("missing-var")],
                ),
                self.m_dir,
            )
        self.assertIn("not found in paired archive", str(f_ctx.exception))

    def testVariantsSummaryPlaceholderAndNonPositiveBase(self) -> None:
        self._writePair(
            "arch",
            "vsort",
            [lsmRow("8", 4, "64K", "write", "1024.00")],
            [lsmRow("8", 4, "64K", "write", "1024.00")],
        )
        f_sum = paperdata.buildDataset(
            DatasetSpec(
                "sum.tsv",
                "variants-summary",
                "arch",
                f_missing=paperdata.MISSING_PLACEHOLDER,
                f_grid=Selection([8], [4], ["64K"], ["write", "read"]),
                f_variants=[paperdata.VariantSpec("vsort", 1)],
            ),
            self.m_dir,
        )
        self.assertEqual(f_sum.lines[1], "0\tvsort\t1\t0.00\tnan\t1.00\tnan")
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec(
                    "sum.tsv",
                    "variants-summary",
                    "arch",
                    f_missing=paperdata.MISSING_ERROR,
                    f_grid=Selection([8], [4], ["64K"], ["write", "read"]),
                    f_variants=[paperdata.VariantSpec("vsort", 1)],
                ),
                self.m_dir,
            )
        self.assertIn("no :run run for variant 'vsort'", str(f_ctx.exception))

        self._writePair(
            "zero",
            "vsort",
            [lsmRow("8", 4, "64K", "write", "0.00")],
            [lsmRow("8", 4, "64K", "write", "100.00")],
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec("raw.tsv", "variants-raw", "zero"), self.m_dir
            )
        self.assertIn("non-positive Max", str(f_ctx.exception))

    @unittest.skipUnless(_HAVE_YAML, _NO_YAML)
    def testVariantsSchemaValidation(self) -> None:
        def loadDoc(f_doc: Dict[str, Any]) -> paperdata.PaperSources:
            f_path = os.path.join(self.m_dir, "sources.yaml")
            with open(f_path, "w") as f_file:
                yaml.safe_dump(f_doc, f_file)
            return paperdata.loadSources(f_path)

        # Shared YAML anchor: variants-raw accepts {name, family} objects
        f_doc = {
            "schema": 1,
            "datasets": [
                {
                    "output": "raw.tsv",
                    "kind": "variants-raw",
                    "source": "arch",
                    "variants": [{"name": "vsort", "family": 1}, "btree"],
                },
                {
                    "output": "sum.tsv",
                    "kind": "variants-summary",
                    "source": "arch",
                    "grid": {
                        "nodes": [8],
                        "stripes": [4],
                        "block_sizes": ["64K"],
                        "ops": ["write"],
                    },
                    "variants": [{"name": "vsort", "family": 1}],
                },
            ],
        }
        f_sources = loadDoc(f_doc)
        self.assertEqual(len(f_sources.datasets), 2)

        f_cases = [
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "l.tsv",
                            "kind": "lsmio",
                            "source": "a",
                            "variants": ["vsort"],
                        }
                    ],
                },
                "variants-raw and variants-summary datasets only",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "s.tsv",
                            "kind": "variants-summary",
                            "source": "a",
                            "grid": {
                                "nodes": [8],
                                "stripes": [4],
                                "block_sizes": ["64K"],
                                "ops": ["write"],
                            },
                        }
                    ],
                },
                "variants is required",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "r.tsv",
                            "kind": "variants-raw",
                            "source": "a",
                            "variants": ["vsort", "vsort"],
                        }
                    ],
                },
                "duplicate variant",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "s.tsv",
                            "kind": "variants-summary",
                            "source": "a",
                            "grid": {
                                "nodes": [8],
                                "stripes": [4, 16],
                                "block_sizes": ["64K"],
                                "ops": ["write"],
                            },
                            "variants": [{"name": "vsort", "family": 1}],
                        }
                    ],
                },
                "exactly 1 stripe count",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "s.tsv",
                            "kind": "variants-summary",
                            "source": "a",
                            "grid": {
                                "nodes": [8],
                                "stripes": [4],
                                "block_sizes": ["64K"],
                                "ops": ["write"],
                            },
                            "variants": [{"name": "vsort", "family": True}],
                        }
                    ],
                },
                "'family' must be an integer",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "r.tsv",
                            "kind": "variants-raw",
                            "source": "a",
                            "stitch": [{"source": "b"}],
                        }
                    ],
                },
                "stitch is not supported",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "r.tsv",
                            "kind": "variants-raw",
                            "source": "a",
                            "placeholders": [{"copy_from_node": 1}],
                        }
                    ],
                },
                "placeholders are not supported",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "r.tsv",
                            "kind": "variants-raw",
                            "source": "a",
                            "cut_short": "rebuild",
                        }
                    ],
                },
                "cut_short 'rebuild' applies to ior datasets only",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {"output": "r.tsv", "kind": "variants-raw", "source": "a"}
                    ],
                    "figures": [
                        {
                            "file": "f.pdf",
                            "title": "T",
                            "y_label": "Y",
                            "series": [
                                {
                                    "label": "S",
                                    "dataset": "r.tsv",
                                    "stripes": 4,
                                    "block_size": "64K",
                                    "op": "write",
                                }
                            ],
                        }
                    ],
                },
                "cannot be referenced by figures",
            ),
        ]
        for f_bad, f_msg in f_cases:
            with self.subTest(msg=f_msg):
                with self.assertRaises(PaperDataError) as f_ctx:
                    loadDoc(f_bad)
                self.assertIn(f_msg, str(f_ctx.exception))

        # Extra schema checks: fill: zero, explicit variants: null, reserved 'default',
        # grid duplicates/empties/collisions, invalid variants entries, missing summary selectors
        f_extra_cases = [
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "r.tsv",
                            "kind": "variants-raw",
                            "source": "a",
                            "fill": "zero",
                        }
                    ],
                },
                "fill 'zero' is not supported for variants-raw",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "s.tsv",
                            "kind": "variants-summary",
                            "source": "a",
                            "fill": "zero",
                            "grid": {
                                "nodes": [8],
                                "stripes": [4],
                                "block_sizes": ["64K"],
                                "ops": ["write"],
                            },
                            "variants": [{"name": "vsort", "family": 1}],
                        }
                    ],
                },
                "fill 'zero' is not supported for variants-summary",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "l.tsv",
                            "kind": "lsmio",
                            "source": "a",
                            "variants": None,
                        }
                    ],
                },
                "variants-raw and variants-summary datasets only",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "r.tsv",
                            "kind": "variants-raw",
                            "source": "a",
                            "variants": ["default"],
                        }
                    ],
                },
                "variant name 'default' is reserved",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "r.tsv",
                            "kind": "variants-raw",
                            "source": "a",
                            "variants": [],
                        }
                    ],
                },
                "must be a non-empty list",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "r.tsv",
                            "kind": "variants-raw",
                            "source": "a",
                            "variants": [""],
                        }
                    ],
                },
                "must be a non-empty string",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "r.tsv",
                            "kind": "variants-raw",
                            "source": "a",
                            "variants": [{"name": "vsort", "family": "bad"}],
                        }
                    ],
                },
                "'family' must be an integer",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "r.tsv",
                            "kind": "variants-raw",
                            "source": "a",
                            "variants": [123],
                        }
                    ],
                },
                "a non-empty string or an object",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "s.tsv",
                            "kind": "variants-summary",
                            "source": "a",
                            "grid": {
                                "nodes": [8],
                                "stripes": [4],
                                "block_sizes": ["64K"],
                                "ops": ["write"],
                            },
                            "variants": ["vsort"],
                        }
                    ],
                },
                "must be an object",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "r.tsv",
                            "kind": "variants-raw",
                            "source": "a",
                            "grid": {"ops": [""]},
                        }
                    ],
                },
                "must be non-empty strings",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "r.tsv",
                            "kind": "variants-raw",
                            "source": "a",
                            "grid": {"nodes": [8, 8]},
                        }
                    ],
                },
                "contains duplicate entries",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "s.tsv",
                            "kind": "variants-summary",
                            "source": "a",
                            "grid": {
                                "nodes": [8],
                                "stripes": [4],
                                "block_sizes": ["64K"],
                                "ops": ["read", "read-shifted"],
                            },
                            "variants": [{"name": "vsort", "family": 1}],
                        }
                    ],
                },
                "column name collision",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "s.tsv",
                            "kind": "variants-summary",
                            "source": "a",
                            "grid": {
                                "nodes": [8],
                                "stripes": [4],
                                "block_sizes": ["64K", "64k"],
                                "ops": ["write"],
                            },
                            "variants": [{"name": "vsort", "family": 1}],
                        }
                    ],
                },
                "column name collision",
            ),
            (
                {
                    "schema": 1,
                    "datasets": [
                        {
                            "output": "s.tsv",
                            "kind": "variants-summary",
                            "source": "a",
                            "grid": {
                                "stripes": [4],
                                "block_sizes": ["64K"],
                                "ops": ["write"],
                            },
                            "variants": [{"name": "vsort", "family": 1}],
                        }
                    ],
                },
                "must specify non-empty 'nodes'",
            ),
        ]
        for f_bad, f_msg in f_extra_cases:
            with self.subTest(msg=f_msg):
                with self.assertRaises(PaperDataError) as f_ctx:
                    loadDoc(f_bad)
                self.assertIn(f_msg, str(f_ctx.exception))

    def testVariantsFailedRunsPartialEmptyAndNonNumericCells(self) -> None:
        # All-empty measurement row (Max, Min, Mean all "")
        self._writePair(
            "emp",
            "vsort",
            [lsmRow("8", 4, "64K", "write", "", "", "")],
            [lsmRow("8", 4, "64K", "write", "100.00", "50.00", "75.00")],
        )
        f_raw = paperdata.buildDataset(
            DatasetSpec(
                "raw.tsv",
                "variants-raw",
                "emp",
                f_missing=paperdata.MISSING_PLACEHOLDER,
            ),
            self.m_dir,
        )
        self.assertEqual(f_raw.empty, [(8, 4, "64K", "write")])
        self.assertEqual(
            f_raw.lines[1], "default\t8\t4\t64K\twrite\tnan\tnan\tnan\tnan\tnan\tnan"
        )
        self.assertEqual(
            f_raw.lines[2], "vsort\t8\t4\t64K\twrite\tnan\tnan\tnan\tnan\tnan\tnan"
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec(
                    "raw.tsv",
                    "variants-raw",
                    "emp",
                    f_missing=paperdata.MISSING_ERROR,
                ),
                self.m_dir,
            )
        self.assertIn("has no data", str(f_ctx.exception))

        f_sum = paperdata.buildDataset(
            DatasetSpec(
                "sum.tsv",
                "variants-summary",
                "emp",
                f_missing=paperdata.MISSING_PLACEHOLDER,
                f_grid=Selection([8], [4], ["64K"], ["write"]),
                f_variants=[paperdata.VariantSpec("vsort", 1)],
            ),
            self.m_dir,
        )
        self.assertEqual(f_sum.empty, [(8, 4, "64K", "write")])
        self.assertEqual(f_sum.lines[1], "0\tvsort\t1\tnan\tnan")
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec(
                    "sum.tsv",
                    "variants-summary",
                    "emp",
                    f_missing=paperdata.MISSING_ERROR,
                    f_grid=Selection([8], [4], ["64K"], ["write"]),
                    f_variants=[paperdata.VariantSpec("vsort", 1)],
                ),
                self.m_dir,
            )
        self.assertIn("has no data", str(f_ctx.exception))

        # :run empty with valid :base under missing: error
        self._writePair(
            "emp_run",
            "vsort",
            [lsmRow("8", 4, "64K", "write", "1024.00", "500.00", "700.00")],
            [lsmRow("8", 4, "64K", "write", "", "", "")],
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec(
                    "raw.tsv",
                    "variants-raw",
                    "emp_run",
                    f_missing=paperdata.MISSING_ERROR,
                ),
                self.m_dir,
            )
        self.assertIn(":run run for variant 'vsort'", str(f_ctx.exception))

        # Partial-empty row always errors
        self._writePair(
            "part",
            "vsort",
            [lsmRow("8", 4, "64K", "write", "100.00", "", "50.00")],
            [lsmRow("8", 4, "64K", "write", "100.00", "50.00", "75.00")],
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec("raw.tsv", "variants-raw", "part"), self.m_dir
            )
        self.assertIn("only some of its measurements", str(f_ctx.exception))

        # Non-numeric / non-finite cells always error
        for f_bad in ("abc", "nan", "inf"):
            self._writePair(
                f"bad_{f_bad}",
                "vsort",
                [lsmRow("8", 4, "64K", "write", f_bad, "1", "1")],
                [lsmRow("8", 4, "64K", "write", "1", "1", "1")],
            )
            with self.subTest(bad=f_bad), self.assertRaises(PaperDataError):
                paperdata.buildDataset(
                    DatasetSpec("raw.tsv", "variants-raw", f"bad_{f_bad}"),
                    self.m_dir,
                )

    def testVariantsHelpersDiscoveryAndDirectSpecErrors(self) -> None:
        # _blockSizeBytes: raw positive bytes, zero/negative, invalid
        self.assertEqual(paperdata._blockSizeBytes("4096"), 4096)
        self.assertEqual(paperdata._blockSizeBytes("64K"), 65536)
        for f_bad in ("0", "0K", "-64K", "abc"):
            with self.subTest(bs=f_bad), self.assertRaises(PaperDataError):
                paperdata._blockSizeBytes(f_bad)

        # _decimalValue and _quantizeTwo error paths
        with self.assertRaises(PaperDataError):
            paperdata._decimalValue("abc", "test")
        with self.assertRaises(PaperDataError):
            paperdata._decimalValue("", "test")
        with self.assertRaises(PaperDataError):
            paperdata._quantizeTwo(paperdata.Decimal("1e30"))

        # _variantMetrics short row
        with self.assertRaises(PaperDataError):
            paperdata._variantMetrics(["8", "4", "64K", "write", "1"], "short")

        # Missing source directory
        with self.assertRaises(PaperDataError):
            paperdata._discoverVariantPairs(
                os.path.join(self.m_dir, "missing_src"), "raw.tsv"
            )

        # Non-variant files/dirs, missing lsm-report.csv, and no paired dirs
        f_empty_arch = os.path.join(self.m_dir, "empty_arch")
        os.makedirs(os.path.join(f_empty_arch, "random-dir"))
        os.makedirs(os.path.join(f_empty_arch, "outputs-native-vsort:base"))
        with open(os.path.join(f_empty_arch, "note.txt"), "w") as f_f:
            f_f.write("ignore")
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata._discoverVariantPairs(f_empty_arch, "raw.tsv")
        self.assertIn("no paired variant directories", str(f_ctx.exception))

        # Reserved 'default' paired archive
        f_def_arch = os.path.join(self.m_dir, "def_arch")
        writeReport(
            self.m_dir,
            os.path.join("def_arch", "outputs-native:base"),
            "lsm-report.csv",
            [lsmRow("8", 4, "64K", "write", "100")],
        )
        writeReport(
            self.m_dir,
            os.path.join("def_arch", "outputs-native:run"),
            "lsm-report.csv",
            [lsmRow("8", 4, "64K", "write", "100")],
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata._discoverVariantPairs(f_def_arch, "raw.tsv")
        self.assertIn("reserved variant name 'default'", str(f_ctx.exception))

        # Duplicate paired archive for same variant (collision -1)
        self._writePair(
            "dup_arch",
            "vsort",
            [lsmRow("8", 4, "64K", "write", "100")],
            [lsmRow("8", 4, "64K", "write", "100")],
        )
        writeReport(
            self.m_dir,
            os.path.join("dup_arch", "outputs-native-vsort:base-1"),
            "lsm-report.csv",
            [lsmRow("8", 4, "64K", "write", "100")],
        )
        writeReport(
            self.m_dir,
            os.path.join("dup_arch", "outputs-native-vsort:run-1"),
            "lsm-report.csv",
            [lsmRow("8", 4, "64K", "write", "100")],
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata._discoverVariantPairs(
                os.path.join(self.m_dir, "dup_arch"), "raw.tsv"
            )
        self.assertIn("multiple paired archives", str(f_ctx.exception))

        # Direct DatasetSpec error paths: missing :base/:run under missing: error,
        # missing variants on variants-summary, non-positive :base Max in variants-summary
        self._writePair(
            "miss_raw",
            "vsort",
            [lsmRow("8", 4, "64K", "write", "100")],
            [lsmRow("8", 4, "64K", "write", "100")],
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec(
                    "raw.tsv",
                    "variants-raw",
                    "miss_raw",
                    f_missing=paperdata.MISSING_ERROR,
                    f_grid=Selection([8], [4], ["64K"], ["write", "read"]),
                ),
                self.m_dir,
            )
        self.assertIn("no :base run", str(f_ctx.exception))

        self._writePair(
            "miss_run_only",
            "vsort",
            [
                lsmRow("8", 4, "64K", "write", "100"),
                lsmRow("8", 4, "64K", "read", "100"),
            ],
            [lsmRow("8", 4, "64K", "write", "100")],
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec(
                    "raw.tsv",
                    "variants-raw",
                    "miss_run_only",
                    f_missing=paperdata.MISSING_ERROR,
                    f_grid=Selection([8], [4], ["64K"], ["write", "read"]),
                ),
                self.m_dir,
            )
        self.assertIn("no :run run", str(f_ctx.exception))

        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec("sum.tsv", "variants-summary", "miss_raw"), self.m_dir
            )
        self.assertIn("variants is required", str(f_ctx.exception))

        self._writePair(
            "zero_sum",
            "vsort",
            [lsmRow("8", 4, "64K", "write", "0.00")],
            [lsmRow("8", 4, "64K", "write", "100.00")],
        )
        with self.assertRaises(PaperDataError) as f_ctx:
            paperdata.buildDataset(
                DatasetSpec(
                    "sum.tsv",
                    "variants-summary",
                    "zero_sum",
                    f_grid=Selection([8], [4], ["64K"], ["write"]),
                    f_variants=[paperdata.VariantSpec("vsort", 1)],
                ),
                self.m_dir,
            )
        self.assertIn("non-positive Max", str(f_ctx.exception))


@unittest.skipUnless(_HAVE_YAML, _NO_YAML)
@unittest.skipUnless(
    os.path.isfile(os.path.join(_REPO_ROOT, "docs", "paper-journal", "sources.yaml"))
    and all(
        os.path.isdir(os.path.join(_REPO_ROOT, "lsmio-data", *f_parts))
        for f_parts in (
            ("synthetic", "viking"),
            ("synthetic", "viking2.v1"),
            ("synthetic", "viking2.baking"),
            ("synthetic", "viking2.v2"),
            ("synthetic", "archer2"),
            ("apps", "epocpp.archer2"),
            ("apps", "epocpp.viking2.v1"),
            ("apps", "epocpp.viking2.v2"),
            ("apps", "epocpp.cirrus"),
        )
    ),
    "the paper's sources.yaml or the lsmio-data archive is not checked out",
)
class PaperDataGoldenTest(unittest.TestCase):
    """The paper's own sources.yaml reproduces the paper's TSVs byte for byte."""

    def testGeneratedTsvsEqualThePapersTsvs(self) -> None:
        """Every dataset of docs/paper-journal/sources.yaml regenerates its checked-in TSV."""
        f_paper = os.path.join(_REPO_ROOT, "docs", "paper-journal")
        f_sources = paperdata.loadSources(os.path.join(f_paper, "sources.yaml"))
        with tempfile.TemporaryDirectory() as f_out:
            with patch.object(paperdata.Console, "warning"):
                f_results = paperdata.generate(
                    f_sources,
                    os.path.join(_REPO_ROOT, "lsmio-data"),
                    f_out,
                )
            # Verify every dataset in sources.yaml is generated (floor: 156 as of Viking2 v2 variants-hdd)
            self.assertEqual(len(f_results), len(f_sources.datasets))
            self.assertGreaterEqual(len(f_results), 156)
            for f_result in f_results:
                f_name = f_result.spec.output
                with open(os.path.join(f_out, f_name), "rb") as f_new:
                    with open(os.path.join(f_paper, "data", f_name), "rb") as f_old:
                        self.assertEqual(f_new.read(), f_old.read(), f_name)

    def testTheMissingRunsAreThePlaceholders(self) -> None:
        """The paper's HDF5 TSV has four placeholders, the runs that never completed; of
        the later runs, Viking2 - Baking's HDF5 collective has no 8-node run, Archer2's
        SSD LSMIO runs have no 24-node run, Viking2 - Metadata Struggles EPOC++ has no 1- or
        48-node run, and Viking2 v2 EPOC++ has no 1-node run."""
        f_paper = os.path.join(_REPO_ROOT, "docs", "paper-journal")
        f_sources = paperdata.loadSources(os.path.join(f_paper, "sources.yaml"))
        with tempfile.TemporaryDirectory() as f_out:
            with patch.object(paperdata.Console, "warning"):
                f_results = paperdata.generate(
                    f_sources,
                    os.path.join(_REPO_ROOT, "lsmio-data"),
                    f_out,
                )
        f_gaps = {
            f_r.spec.output: f_r.placeholders for f_r in f_results if f_r.placeholders
        }

        def wholeNode(f_node: int, f_ops: tuple = ("read", "write")) -> list:
            return [
                (f_node, f_stripes, f_size, f_op)
                for f_stripes in (4, 16)
                for f_size in ("1M", "64K", "8M")
                for f_op in f_ops
            ]

        f_expected = {
            "hdd/ior/ior-report-hdf5.tsv": [
                (16, 4, "8M", "read"),
                (16, 4, "8M", "write"),
                (24, 4, "64K", "read"),
                (24, 16, "64K", "read"),
            ],
            "viking2-baking/hdd/ior/ior-report-hdf5-c.tsv": wholeNode(8),
        }
        for f_name in ("base", "adios", "plugin", "native"):
            f_expected[f"archer2/ssd/bm/lsm-report-{f_name}.tsv"] = wholeNode(24)
        f_epoc_arms = ("posix", "adios2", "plugin", "native")
        for f_arm in f_epoc_arms:
            f_expected[f"epocpp/viking2-metadata/hdd/bw/epocpp-report-{f_arm}.tsv"] = (
                wholeNode(1) + wholeNode(48)
            )
            f_expected[f"epocpp/viking2-v2/hdd/bw/epocpp-report-{f_arm}.tsv"] = (
                wholeNode(1)
            )
        for f_arm in ("baseline",) + f_epoc_arms:
            f_expected[
                f"epocpp/viking2-metadata/hdd/runtime/epocpp-report-{f_arm}.tsv"
            ] = wholeNode(1, ("runtime",)) + wholeNode(48, ("runtime",))
            f_expected[f"epocpp/viking2-v2/hdd/runtime/epocpp-report-{f_arm}.tsv"] = (
                wholeNode(1, ("runtime",))
            )
        f_cost_ops = ("adios2", "native", "plugin", "posix")
        f_expected["epocpp/viking2-metadata/hdd/epocpp-cost.tsv"] = wholeNode(
            1, f_cost_ops
        ) + wholeNode(48, f_cost_ops)
        f_expected["epocpp/viking2-v2/hdd/epocpp-cost.tsv"] = wholeNode(1, f_cost_ops)
        self.assertEqual(
            {f_k: sorted(f_v) for f_k, f_v in f_gaps.items()},
            {f_k: sorted(f_v) for f_k, f_v in f_expected.items()},
        )


if __name__ == "__main__":
    unittest.main()
