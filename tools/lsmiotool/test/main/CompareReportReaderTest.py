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

import ast
import csv
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import lsmiotool
from lsmiotool.lib import epocppreport
from lsmiotool.lib.compare import (
    CompareDataset,
    CompareError,
    CompareFigure,
    CompareFolderError,
    CompareKindError,
    CompareNoDataError,
    ComparePanel,
    ComparePng,
    ComparePoints,
    CompareReportError,
    CompareReportReader,
    CompareSelectionError,
    CompareSeries,
    warningLine,
)


class CompareReportReaderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.m_tmp_dir = tempfile.mkdtemp()

    def tearDown(self) -> None:
        shutil.rmtree(self.m_tmp_dir, ignore_errors=True)

    def testLsmReportFiniteValues(self) -> None:
        f_path = os.path.join(self.m_tmp_dir, "lsm_finite.csv")
        with open(f_path, "w", encoding="utf-8") as f_f:
            f_f.write("N,Stripes,BlockSize,Operation,Max(MiB)\n")
            f_f.write("01,4,64K,write,100.5\n")
            f_f.write("1,4,64K,read,200.5\n")
            f_f.write("2,16,1M,write,300.5\n")
            f_f.write("2,16,1M,read,400.5\n")
            f_f.write("1,4,64K,write,150.5\n")
            f_f.write("1,4,64K\n")
            f_f.write("\n")
            f_f.write("1,8,1M,write,500.0\n")
            f_f.write("1,4,2M,write,600.0\n")

        f_pts = CompareReportReader.readLsmReport(f_path)
        self.assertEqual(f_pts.unreadable_rows, 0)
        self.assertIsNone(warningLine(f_pts))
        f_expected = {
            ("", "write", 1, 4, "64K"): 150.5,
            ("", "read", 1, 4, "64K"): 200.5,
            ("", "write", 2, 16, "1M"): 300.5,
            ("", "read", 2, 16, "1M"): 400.5,
        }
        self.assertEqual(f_pts.values, f_expected)

    def testLsmReportBrokenValues(self) -> None:
        f_cases = (
            "",
            "abc",
            "NA",
            "nan",
            "N/A",
            "NULL",
            "none",
            "inf",
            "-inf",
            None,
        )
        for f_idx, f_cell in enumerate(f_cases):
            with self.subTest(cell=f_cell):
                f_path = os.path.join(self.m_tmp_dir, f"broken_{f_idx}.csv")
                with open(f_path, "w", encoding="utf-8") as f_f:
                    f_f.write("2,4,64K,read,123.45\n")
                    if f_cell is None:
                        f_f.write("2,4,1M,write\n")
                    else:
                        f_f.write(f"2,4,1M,write,{f_cell}\n")
                f_pts = CompareReportReader.readLsmReport(f_path)
                self.assertTrue(math.isnan(f_pts.values[("", "write", 2, 4, "1M")]))
                self.assertEqual(f_pts.values[("", "read", 2, 4, "64K")], 123.45)
                f_warn = warningLine(f_pts)
                self.assertIsNotNone(f_warn)
                self.assertIn(f_path, f_warn)
                self.assertIn("1 broken value(s)", f_warn)
                self.assertIn("write 4/1M N=2", f_warn)

    def testLsmReportUnreadableRows(self) -> None:
        f_path = os.path.join(self.m_tmp_dir, "unreadable_rows.csv")
        with open(f_path, "w", encoding="utf-8") as f_f:
            f_f.write("x,4,64K,write,100\n")
            f_f.write("0,4,64K,write,100\n")
            f_f.write("1.5,4,64K,write,100\n")
            f_f.write("1e1,4,64K,write,100\n")
            f_f.write("-1,4,64K,write,100\n")
            f_f.write(",4,64K,write,100\n")
            f_f.write("2,four,64K,write,100\n")
            f_f.write("2,4,,write,100\n")
            f_f.write("x,4,64K,speed,100\n")
        f_pts = CompareReportReader.readLsmReport(f_path)
        self.assertEqual(f_pts.unreadable_rows, 8)
        self.assertEqual(len(f_pts.values), 0)
        f_warn = warningLine(f_pts)
        self.assertIsNotNone(f_warn)
        self.assertIn("8 unreadable row(s) left out", f_warn)
        self.assertNotIn("broken", f_warn)

    def testZeroAndNegativeValuesAreFinite(self) -> None:
        self.assertEqual(CompareReportReader.valueOf("0.0"), 0.0)
        self.assertEqual(CompareReportReader.valueOf("0"), 0.0)
        self.assertEqual(CompareReportReader.valueOf("-5.0"), -5.0)
        self.assertFalse(math.isnan(CompareReportReader.valueOf("0.0")))
        self.assertFalse(math.isnan(CompareReportReader.valueOf("-5.0")))

    def testUnreadableReports(self) -> None:
        f_missing = os.path.join(self.m_tmp_dir, "missing.csv")
        f_dir = os.path.join(self.m_tmp_dir, "is_a_dir")
        os.makedirs(f_dir, exist_ok=True)

        f_bad_bytes = os.path.join(self.m_tmp_dir, "bad_bytes.csv")
        with open(f_bad_bytes, "wb") as f_f:
            f_f.write(b"\xff\xfe\x00bad")

        f_large_field = os.path.join(self.m_tmp_dir, "large_field.csv")
        with open(f_large_field, "w", encoding="utf-8") as f_f:
            f_f.write("a" * 131073 + "\n")

        f_unknown_arm = os.path.join(self.m_tmp_dir, "unknown_arm.csv")
        with open(f_unknown_arm, "w", encoding="utf-8") as f_f:
            f_f.write("Col1,Col2,Col3\n1,2,3\n")

        f_cost_with_arm_header = os.path.join(self.m_tmp_dir, "cost_arm_hdr.csv")
        with open(f_cost_with_arm_header, "w", encoding="utf-8") as f_f:
            f_f.write(",".join(epocppreport.REPORT_HEADER) + "\n")

        f_cases = (
            (CompareReportReader.readLsmReport, f_missing, FileNotFoundError),
            (CompareReportReader.readLsmReport, f_dir, IsADirectoryError),
            (CompareReportReader.readLsmReport, f_bad_bytes, UnicodeDecodeError),
            (CompareReportReader.readLsmReport, f_large_field, csv.Error),
            (
                CompareReportReader.readEpocppArmReport,
                f_unknown_arm,
                ValueError,
            ),
            (
                CompareReportReader.readEpocppCostReport,
                f_cost_with_arm_header,
                ValueError,
            ),
        )
        for f_reader, f_path, f_expected_cause in f_cases:
            with self.subTest(reader=f_reader.__name__, path=f_path):
                with self.assertRaises(CompareReportError) as f_cm:
                    f_reader(f_path)
                self.assertEqual(f_cm.exception.path, f_path)
                self.assertIsInstance(f_cm.exception.cause, f_expected_cause)

    def testEpocppArmReportValues(self) -> None:
        f_path_eff = os.path.join(self.m_tmp_dir, "arm_eff.csv")
        f_path_mixed = os.path.join(self.m_tmp_dir, "arm_mixed.csv")
        f_path_legacy = os.path.join(self.m_tmp_dir, "arm_legacy.csv")
        f_data_rows = [
            ("1", "4", "64K", "runtime", "12.5"),
            ("1", "4", "64K", "write", "350.0"),
            ("1", "4", "64K", "read", "450.0"),
        ]
        with open(f_path_eff, "w", encoding="utf-8") as f_f:
            f_f.write(",".join(epocppreport.REPORT_HEADER) + "\n")
            f_f.write(
                "1,4,64K,runtime,12.5,"
                + ",".join([""] * (len(epocppreport.REPORT_HEADER) - 5))
                + "\n"
            )
            f_f.write(
                "1,4,64K,write,350.0,300.0,250.0,10,100,100,ok,310.0,1.13,290.0,240.0\n"
            )
            f_f.write(
                "1,4,64K,read,450.0,400.0,350.0,10,,100,,410.0,1.10,390.0,340.0\n"
            )
            f_f.write(
                "2,4,64K,write,5432.18,4671.70,2.05,10,100,100,ok,1314.78,4.13,900.00,31.40\n"
            )

        with open(f_path_mixed, "w", encoding="utf-8") as f_f:
            f_f.write(",".join(epocppreport.REPORT_HEADER) + "\n")
            for f_row in f_data_rows:
                f_full_row = list(f_row) + [""] * (
                    len(epocppreport.REPORT_HEADER) - len(f_row)
                )
                f_f.write(",".join(f_full_row) + "\n")
            # N=2 has Effective while N=1 lacks it: reader never mixes Best and Effective
            f_f.write(
                "2,4,64K,write,5432.18,4671.70,2.05,10,100,100,ok,1314.78,4.13,900.00,31.40\n"
            )

        with open(f_path_legacy, "w", encoding="utf-8") as f_f:
            f_f.write(",".join(epocppreport._LEGACY_REPORT_HEADER) + "\n")
            for f_row in f_data_rows:
                f_leg_row = list(f_row) + [""] * 6
                f_f.write(",".join(f_leg_row) + "\n")

        f_pts_eff = CompareReportReader.readEpocppArmReport(f_path_eff)
        f_pts_eff_as_best = CompareReportReader.readEpocppArmReport(
            f_path_eff, f_bw_column="Best"
        )
        f_pts_mixed = CompareReportReader.readEpocppArmReport(f_path_mixed)
        f_pts_legacy = CompareReportReader.readEpocppArmReport(f_path_legacy)
        self.assertEqual(f_pts_eff.bw_metric, "Effective")
        self.assertFalse(f_pts_eff.mixed_bw)
        self.assertEqual(f_pts_eff.values[("", "runtime", 1, 4, "64K")], 12.5)
        self.assertEqual(f_pts_eff.values[("", "write", 1, 4, "64K")], 310.0)
        self.assertEqual(f_pts_eff.values[("", "read", 1, 4, "64K")], 410.0)
        self.assertEqual(f_pts_eff.values[("", "write", 2, 4, "64K")], 1314.78)
        self.assertEqual(f_pts_eff_as_best.bw_metric, "Best")
        self.assertEqual(f_pts_eff_as_best.values[("", "write", 2, 4, "64K")], 5432.18)

        self.assertEqual(f_pts_mixed.bw_metric, "Best")
        self.assertTrue(f_pts_mixed.mixed_bw)
        for f_k, f_v in f_pts_legacy.values.items():
            self.assertEqual(f_pts_mixed.values[f_k], f_v)
        self.assertEqual(f_pts_mixed.values[("", "write", 2, 4, "64K")], 5432.18)
        self.assertEqual(f_pts_legacy.bw_metric, "Best")
        self.assertEqual(f_pts_eff.unreadable_rows, 0)
        self.assertEqual(f_pts_legacy.unreadable_rows, 0)

        with self.assertRaises(ValueError):
            CompareReportReader.readEpocppArmReport(f_path_eff, f_bw_column="Mean")

        # Verified in-memory backfill on an 11-column report when raw logs match
        f_bf_arm = os.path.join(self.m_tmp_dir, "outputs-epocpp-native-bw")
        f_bf_logs = os.path.join(f_bf_arm, "2", "2026-11-15")
        os.makedirs(f_bf_logs, exist_ok=True)
        with open(
            os.path.join(f_bf_logs, "out-epocpp-native-bw-4-1M-2026-11-15-h0-r01.txt"),
            "w",
            encoding="utf-8",
        ) as f_f:
            f_f.write(
                "iwrite,100.00,100.00,100.00,1.00,10,1\n"
                "iwrite,50.00,50.00,50.00,1.00,10,1\n"
                "write,100.00,50.00,75.00,2.00,20,2\n"
                "lsmiotool: data bytes = 2097152 allocated = 2097152 files = 4\n"
            )
        f_bf_csv = os.path.join(f_bf_arm, "epocpp-report.csv")
        with open(f_bf_csv, "w", encoding="utf-8") as f_f:
            f_f.write(",".join(epocppreport._LEGACY_REPORT_HEADER) + "\n")
            f_f.write("2,4,1M,write,100.00,75.00,50.00,1,2097152,2097152,ok\n")
            f_f.write("2,4,1M,other,99.0,0,0,0,0,0,ok\n")
            f_f.write("x,4,1M,write,99.0,0,0,0,0,0,ok\n")
        f_pts_bf = CompareReportReader.readEpocppArmReport(f_bf_csv)
        self.assertEqual(f_pts_bf.bw_metric, "Effective")
        self.assertEqual(f_pts_bf.values[("", "write", 2, 4, "1M")], 66.67)
        # Relative path without directory prefix still locates raw logs via abspath
        f_prev_cwd = os.getcwd()
        try:
            os.chdir(f_bf_arm)
            f_pts_rel = CompareReportReader.readEpocppArmReport("epocpp-report.csv")
        finally:
            os.chdir(f_prev_cwd)
        self.assertEqual(f_pts_rel.bw_metric, "Effective")
        self.assertEqual(f_pts_rel.values[("", "write", 2, 4, "1M")], 66.67)
        # OSError while inspecting raw logs gracefully declines backfill and uses Best
        from unittest.mock import patch as _mock_patch

        with _mock_patch(
            "lsmiotool.lib.epocppreport.armReportRows", side_effect=OSError("perm")
        ):
            f_pts_oserr = CompareReportReader.readEpocppArmReport(f_bf_csv)
        self.assertEqual(f_pts_oserr.bw_metric, "Best")
        self.assertEqual(f_pts_oserr.values[("", "write", 2, 4, "1M")], 100.0)
        # Mismatched raw logs or missing raw-log node count refuses backfill and stays on Best
        with open(f_bf_csv, "w", encoding="utf-8") as f_f:
            f_f.write(",".join(epocppreport._LEGACY_REPORT_HEADER) + "\n")
            f_f.write("2,4,1M,write,999.00,75.00,50.00,1,2097152,2097152,ok\n")
        f_pts_mismatch = CompareReportReader.readEpocppArmReport(f_bf_csv)
        self.assertEqual(f_pts_mismatch.bw_metric, "Best")
        self.assertEqual(f_pts_mismatch.values[("", "write", 2, 4, "1M")], 999.0)
        with open(f_bf_csv, "w", encoding="utf-8") as f_f:
            f_f.write(",".join(epocppreport._LEGACY_REPORT_HEADER) + "\n")
            f_f.write("4,4,1M,write,100.00,75.00,50.00,1,2097152,2097152,ok\n")
        f_pts_missing_key = CompareReportReader.readEpocppArmReport(f_bf_csv)
        self.assertEqual(f_pts_missing_key.bw_metric, "Best")
        self.assertEqual(f_pts_missing_key.values[("", "write", 4, 4, "1M")], 100.0)

        # Corrupt non-empty Effective tokens stay on Effective (surfacing NaN via warningLine)
        f_corrupt_eff = os.path.join(self.m_tmp_dir, "arm_corrupt_eff.csv")
        with open(f_corrupt_eff, "w", encoding="utf-8") as f_f:
            f_f.write(",".join(epocppreport.REPORT_HEADER) + "\n")
            f_f.write(
                "2,4,1M,write,1000.0,900.0,800.0,10,100,100,ok,abc,1.0,500.0,400.0\n"
            )
            f_f.write(
                "4,4,1M,write,1200.0,1100.0,1000.0,10,100,100,ok,NA,1.0,600.0,500.0\n"
            )
        f_pts_corrupt = CompareReportReader.readEpocppArmReport(f_corrupt_eff)
        self.assertEqual(f_pts_corrupt.bw_metric, "Effective")
        self.assertFalse(f_pts_corrupt.mixed_bw)
        self.assertTrue(math.isnan(f_pts_corrupt.values[("", "write", 2, 4, "1M")]))
        self.assertTrue(math.isnan(f_pts_corrupt.values[("", "write", 4, 4, "1M")]))
        f_corrupt_warn = warningLine(f_pts_corrupt)
        self.assertIsNotNone(f_corrupt_warn)
        self.assertIn("2 broken value(s) drawn as gaps", f_corrupt_warn)

        # All-empty failed bandwidth rows produce bw_metric=None and broken-value NaN gaps
        f_failed_bw = os.path.join(self.m_tmp_dir, "arm_failed_bw.csv")
        with open(f_failed_bw, "w", encoding="utf-8") as f_f:
            f_f.write(",".join(epocppreport.REPORT_HEADER) + "\n")
            f_f.write("2,4,1M,write,,,,0,,,unknown,,,,\n")
        f_pts_failed = CompareReportReader.readEpocppArmReport(f_failed_bw)
        self.assertIsNone(f_pts_failed.bw_metric)
        self.assertFalse(f_pts_failed.mixed_bw)
        self.assertTrue(math.isnan(f_pts_failed.values[("", "write", 2, 4, "1M")]))
        self.assertIn(
            "1 broken value(s) drawn as gaps", warningLine(f_pts_failed) or ""
        )

        f_path_edge = os.path.join(self.m_tmp_dir, "arm_edge.csv")
        with open(f_path_edge, "w", encoding="utf-8") as f_f:
            f_f.write(",".join(epocppreport.REPORT_HEADER) + "\n")
            f_f.write("1,4,64K,other,99.9\n")
            f_f.write("2,4,64K,runtime,\n")
            f_f.write("2,4,1M,runtime,abc\n")
            f_f.write("2,4,8M,runtime,inf\n")
            f_f.write("1,16,64K,runtime\n")
            f_f.write("x,4,64K,runtime,10.0\n")
            f_f.write("x,4,64K,other,10.0\n")

        f_pts_edge = CompareReportReader.readEpocppArmReport(f_path_edge)
        self.assertNotIn(("", "other", 1, 4, "64K"), f_pts_edge.values)
        self.assertTrue(math.isnan(f_pts_edge.values[("", "runtime", 2, 4, "64K")]))
        self.assertTrue(math.isnan(f_pts_edge.values[("", "runtime", 2, 4, "1M")]))
        self.assertTrue(math.isnan(f_pts_edge.values[("", "runtime", 2, 4, "8M")]))
        self.assertTrue(math.isnan(f_pts_edge.values[("", "runtime", 1, 16, "64K")]))
        self.assertEqual(f_pts_edge.unreadable_rows, 1)

    def testEpocppCostReportValues(self) -> None:
        f_path = os.path.join(self.m_tmp_dir, "cost.csv")
        with open(f_path, "w", encoding="utf-8") as f_f:
            f_f.write(",".join(epocppreport.COST_HEADER) + "\n")
            f_f.write("1,4,64K,posix,10.0,12.0,-2.0\n")
            f_f.write("2,4,1M,adios2,15.0,10.0,abc\n")
            f_f.write("x,4,8M,plugin,20.0,10.0,10.0\n")
            f_f.write("1,16,64K,,10.0,10.0,0.0\n")

        f_pts = CompareReportReader.readEpocppCostReport(f_path)
        self.assertIn(("posix", "cost", 1, 4, "64K"), f_pts.values)
        self.assertEqual(f_pts.values[("posix", "cost", 1, 4, "64K")], -2.0)
        self.assertTrue(math.isnan(f_pts.values[("adios2", "cost", 2, 4, "1M")]))
        self.assertEqual(f_pts.unreadable_rows, 1)
        self.assertNotIn(("", "cost", 1, 16, "64K"), f_pts.values)
        f_warn = warningLine(f_pts)
        self.assertIsNotNone(f_warn)
        self.assertIn("adios2 cost 4/1M N=2", f_warn)

    def testWarningLineTruncatesLongKeyLists(self) -> None:
        f_values = {}
        for f_n in range(1, 16):
            f_values[("", "write", f_n, 4, "64K")] = math.nan
        f_pts = ComparePoints(
            path="/tmp/fake.csv",
            values=f_values,
            unreadable_rows=0,
        )
        f_warn = warningLine(f_pts)
        self.assertIsNotNone(f_warn)
        self.assertNotIn("\n", f_warn)
        self.assertIn("15 broken value(s) drawn as gaps", f_warn)
        self.assertIn("(+5 more)", f_warn)

    def testFigureSpecAndErrorTypes(self) -> None:
        self.assertEqual(CompareSeries._fields, ("label", "colour"))
        self.assertEqual(
            ComparePanel._fields,
            (
                "title",
                "y_label",
                "values",
                "no_data",
                "zero_line",
                "value_labels",
            ),
        )
        self.assertEqual(
            CompareFigure._fields,
            (
                "title",
                "x_label",
                "x_categories",
                "grid",
                "series",
                "legend",
            ),
        )
        self.assertEqual(ComparePng._fields, ("path", "figure"))
        self.assertEqual(CompareDataset._fields, ("output_dir", "pngs"))

        self.assertTrue(issubclass(CompareFolderError, CompareError))
        self.assertTrue(issubclass(CompareKindError, CompareError))
        self.assertTrue(issubclass(CompareSelectionError, CompareError))
        self.assertTrue(issubclass(CompareNoDataError, CompareError))

        f_err = CompareReportError("/path/to/file.csv", ValueError("corrupt"))
        self.assertIn("/path/to/file.csv", str(f_err))
        self.assertIn("ValueError", str(f_err))
        self.assertIn("corrupt", str(f_err))
        self.assertEqual(f_err.path, "/path/to/file.csv")
        self.assertIsInstance(f_err.cause, ValueError)

    def testCompareModuleImportsNoMatplotlib(self) -> None:
        import lsmiotool.lib.compare as comp_mod

        f_compare_file = comp_mod.__file__
        with open(f_compare_file, "r", encoding="utf-8") as f_f:
            f_tree = ast.parse(f_f.read(), filename=f_compare_file)

        for f_node in ast.walk(f_tree):
            if isinstance(f_node, ast.Import):
                for f_alias in f_node.names:
                    self.assertNotIn("matplotlib", f_alias.name)
                    self.assertNotIn("lsmiotool.lib.plot", f_alias.name)
            elif isinstance(f_node, ast.ImportFrom) and f_node.module:
                self.assertNotIn("matplotlib", f_node.module)
                self.assertNotIn("lsmiotool.lib.plot", f_node.module)

        f_tools_dir = os.path.dirname(
            os.path.dirname(os.path.abspath(lsmiotool.__file__))
        )
        f_env = dict(os.environ)
        f_env["MPLBACKEND"] = "Agg"
        f_proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys; import lsmiotool.lib.compare; "
                    "print('matplotlib' in sys.modules, 'lsmiotool.lib.plot' in sys.modules)"
                ),
            ],
            cwd=f_tools_dir,
            env=f_env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(f_proc.stdout.strip(), "False False")

        from unittest.mock import patch
        from lsmiotool.lib import cli
        from lsmiotool.lib.compare import (
            CompareDatasetBuilder,
            lsmioBaseLabel,
            uniqueTails,
        )

        self.assertIsNone(CompareReportReader.nodesOf(None))
        self.assertIsNone(CompareReportReader.stripesOf(None))
        self.assertIsNone(CompareReportReader.blockOf(None))
        self.assertEqual(lsmioBaseLabel("outputs-native-sync-1"), "native-sync")
        self.assertEqual(uniqueTails([], 2), [])

        with self.assertRaises(TypeError):
            CompareDatasetBuilder("invalid")  # type: ignore[arg-type]

        f_missing = os.path.join(self.m_tmp_dir, "no_such_epocpp.csv")
        with self.assertRaises(CompareReportError):
            CompareReportReader.readEpocppArmReport(f_missing)
        with self.assertRaises(CompareReportError):
            CompareReportReader.readEpocppCostReport(f_missing)

        f_arm_unmapped = os.path.join(self.m_tmp_dir, "arm_unmapped.csv")
        with open(f_arm_unmapped, "w", encoding="utf-8") as f_f:
            f_f.write(",".join(epocppreport.REPORT_HEADER) + "\n")
            f_f.write("2,8,64K,write,100.0\n")
        self.assertEqual(
            CompareReportReader.readEpocppArmReport(f_arm_unmapped).values, {}
        )

        f_cost_unmapped = os.path.join(self.m_tmp_dir, "cost_unmapped.csv")
        with open(f_cost_unmapped, "w", encoding="utf-8") as f_f:
            f_f.write(",".join(epocppreport.COST_HEADER) + "\n")
            f_f.write("2,8,64K,native,2.0,1.0,1.0\n")
        self.assertEqual(
            CompareReportReader.readEpocppCostReport(f_cost_unmapped).values, {}
        )

        with patch("csv.DictReader") as f_mock_dr:
            f_mock_dr.return_value.fieldnames = list(epocppreport.REPORT_HEADER)
            f_mock_dr.return_value.__iter__.return_value = iter(
                [
                    {},
                    {"N": "1"},
                    {
                        "Metric": "write",
                        "N": "1",
                        "Stripes": "4",
                        "BlockSize": "1M",
                        "Best": "50.0",
                    },
                ]
            )
            f_pts = CompareReportReader.readEpocppArmReport(f_arm_unmapped)
            self.assertEqual(f_pts.values[("", "write", 1, 4, "1M")], 50.0)

        with patch("csv.DictReader") as f_mock_dr:
            f_mock_dr.return_value.fieldnames = list(epocppreport.COST_HEADER)
            f_mock_dr.return_value.__iter__.return_value = iter(
                [
                    {},
                    {"N": "1"},
                    {
                        "Backend": "native",
                        "N": "1",
                        "Stripes": "4",
                        "BlockSize": "1M",
                        "IOCost": "0.5",
                    },
                ]
            )
            f_cpts = CompareReportReader.readEpocppCostReport(f_cost_unmapped)
            self.assertEqual(f_cpts.values[("native", "cost", 1, 4, "1M")], 0.5)

        f_backends_dir = os.path.join(self.m_tmp_dir, "backends", "small")
        os.makedirs(os.path.join(f_backends_dir, "outputs-native"))
        os.makedirs(os.path.join(f_backends_dir, "outputs-ior"))
        with open(
            os.path.join(f_backends_dir, "stray.txt"), "w", encoding="utf-8"
        ) as f_f:
            f_f.write("ignore\n")
        f_lsm_header = (
            "Nodes,Stripe count,Stripe size,Operation,Max (MiBs),Min (MiBs),"
            "Mean (MiBs),StdDev,Elapsed (s)\n"
        )
        with open(
            os.path.join(f_backends_dir, "outputs-ior", "ior-report.csv"), "wb"
        ) as f_fb:
            f_fb.write(f_lsm_header.encode("utf-8") + b"4,4,1M,write,\xff\xfe\n")
        with open(
            os.path.join(f_backends_dir, "outputs-native", "lsm-report.csv"),
            "w",
            encoding="utf-8",
        ) as f_f:
            f_f.write(f_lsm_header)
            f_f.write("4,4,1M,write,1000.0,900.0,950.0,10.0,1.0\n")
            f_f.write("4,4,1M,read,2000.0,1800.0,1900.0,10.0,0.5\n")

        f_req_bk = cli.parseCompareArguments(
            ["compare", "lsmio", f_backends_dir, "--metrics", "write"]
        )
        f_loader_bk = CompareDatasetBuilder(f_req_bk)
        with self.assertRaises(ValueError):
            f_loader_bk._readReport(f_arm_unmapped, "unknown")
        f_loaded_bk = f_loader_bk.load()
        self.assertEqual(len(f_loaded_bk.arms), 1)
        self.assertEqual({f_k[1] for f_k in f_loaded_bk.points}, {"write", "read"})
        with self.assertRaises(CompareSelectionError):
            CompareDatasetBuilder(
                cli.parseCompareArguments(
                    ["compare", "lsmio", f_backends_dir, "--stripes", "16"]
                )
            ).build()

        f_empty_bk = os.path.join(self.m_tmp_dir, "empty_bk")
        os.makedirs(os.path.join(f_empty_bk, "outputs-native"))
        with open(
            os.path.join(f_empty_bk, "outputs-native", "lsm-report.csv"),
            "w",
            encoding="utf-8",
        ) as f_f:
            f_f.write(f_lsm_header)
        with self.assertRaises(CompareNoDataError):
            CompareDatasetBuilder(
                cli.parseCompareArguments(["compare", "lsmio", f_empty_bk])
            ).build()

        f_var_dir = os.path.join(self.m_tmp_dir, "variants")
        for f_sub, f_ok in (
            ("outputs-v1:run", True),
            ("outputs-v1:base", True),
            ("outputs-v2:run", True),
            ("outputs-v2:base", False),
        ):
            f_d = os.path.join(f_var_dir, f_sub)
            os.makedirs(f_d)
            if f_ok:
                with open(
                    os.path.join(f_d, "lsm-report.csv"), "w", encoding="utf-8"
                ) as f_f:
                    f_f.write(f_lsm_header)
                    f_f.write("4,4,1M,write,1100.0,900.0,1000.0,10.0,1.0\n")
                    f_f.write("4,4,1M,read,2200.0,1800.0,2000.0,10.0,0.5\n")
            else:
                with open(os.path.join(f_d, "lsm-report.csv"), "wb") as f_fb:
                    f_fb.write(
                        f_lsm_header.encode("utf-8") + b"4,4,1M,write,\xff\xfe\n"
                    )
        f_loaded_var = CompareDatasetBuilder(
            cli.parseCompareArguments(
                ["compare", "variants", f_var_dir, "--metrics", "write"]
            )
        ).load()
        self.assertEqual(len(f_loaded_var.arms), 1)
        self.assertEqual({f_k[1] for f_k in f_loaded_var.points}, {"write", "read"})

    def testStripeOneRowsPreservedAndSortedBeforeFourAndSixteen(self) -> None:
        f_lsm_path = os.path.join(self.m_tmp_dir, "lsm-report.csv")
        with open(f_lsm_path, "w", encoding="utf-8") as f_f:
            f_f.write("N,Stripes,BlockSize,Operation,Max(MiB)\n")
            f_f.write("2,16,1M,write,300.0\n")
            f_f.write("2,1,1M,write,100.0\n")
            f_f.write("2,4,1M,write,200.0\n")
        f_lsm_pts = CompareReportReader.readLsmReport(f_lsm_path)
        self.assertEqual(f_lsm_pts.unreadable_rows, 0)
        self.assertEqual(
            f_lsm_pts.values,
            {
                ("", "write", 2, 1, "1M"): 100.0,
                ("", "write", 2, 4, "1M"): 200.0,
                ("", "write", 2, 16, "1M"): 300.0,
            },
        )
        self.assertEqual(
            sorted({f_k[3] for f_k in f_lsm_pts.values}),
            [1, 4, 16],
        )

        f_epocpp_path = os.path.join(self.m_tmp_dir, epocppreport.ARM_REPORT_FILE)
        with open(f_epocpp_path, "w", encoding="utf-8", newline="") as f_f:
            f_w = csv.writer(f_f)
            f_w.writerow(list(epocppreport.REPORT_HEADER))
            f_w.writerow(["2", "1", "1M", "runtime", "12.5"] + [""] * 10)
            f_w.writerow(
                [
                    "2",
                    "1",
                    "1M",
                    "write",
                    "150.0",
                    "145.0",
                    "140.0",
                    "2.0",
                    "100",
                    "100",
                    "ok",
                    "120.0",
                    "1.25",
                    "115.0",
                    "110.0",
                ]
            )
        f_ep_pts = CompareReportReader.readEpocppArmReport(f_epocpp_path)
        self.assertEqual(f_ep_pts.bw_metric, "Effective")
        self.assertEqual(
            f_ep_pts.values,
            {
                ("", "runtime", 2, 1, "1M"): 12.5,
                ("", "write", 2, 1, "1M"): 120.0,
            },
        )

        f_cost_path = os.path.join(self.m_tmp_dir, epocppreport.COST_REPORT_FILE)
        with open(f_cost_path, "w", encoding="utf-8", newline="") as f_f:
            f_w = csv.writer(f_f)
            f_w.writerow(list(epocppreport.COST_HEADER))
            f_w.writerow(["2", "1", "1M", "epocpp-native", "10.0", "12.5", "2.5"])
        f_cost_pts = CompareReportReader.readEpocppCostReport(f_cost_path)
        self.assertEqual(f_cost_pts.unreadable_rows, 0)
        self.assertEqual(
            f_cost_pts.values,
            {("epocpp-native", "cost", 2, 1, "1M"): 2.5},
        )


if __name__ == "__main__":
    unittest.main()
