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

"""The epocpp reports (lib/epocppreport.py): run logs, the deck payload, each arm's
epocpp-report.csv (Min() of Runtime, Max() of bandwidth), the scale's epocpp-cost.csv,
'parse epocpp backends', 'archive epocpp' and 'compare nodes' on an epocpp archive."""

import csv
import io
import os
import shutil
import tempfile
from typing import Dict, List, Optional, Sequence, Tuple
import unittest
from unittest.mock import MagicMock, patch

from lsmiotool.lib import epocppreport, main
from lsmiotool.lib.benchmarks import EpocppAdapter
from lsmiotool.lib.cli import (
    ArchiveCliParseError,
    CompareCliParseError,
    CompareRequest,
    ParseCliParseError,
    parseArchiveArguments,
    parseCompareArguments,
    parseParseArguments,
)
from lsmiotool.test.parse.PhaseReportTest import (
    SYNC_M_LINE,
    SYNC_NONE_LINE,
    epocppLog,
    epocppSuite,
)

_SHARE_ROOT = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..", "share")
)


def _log(
    f_runtime: Optional[float],
    f_bytes: Optional[int] = None,
    f_write: Optional[Sequence[float]] = None,
    f_read: Optional[Sequence[float]] = None,
    f_dumps: Optional[Dict[str, Sequence[Tuple[float, float]]]] = None,
) -> str:
    """An EPOCpp run's log as the worker leaves it; f_write/f_read are (max, min, mean,
    MiB) of an lsmio::Benchmark summary, f_dumps the (MiB/s, MiB) of each dump's
    iwrite/iread row (a summary then counts its rows, else 11 iterations)."""
    f_lines = ["EPOC++ version v1.0.0", "MPI processor split: 2, 2"]
    if f_write is not None or f_read is not None:
        f_lines += ["BENCHMARK RESULTS: ", "Iteration-WRITE: POSIX:data"]
        for f_op, f_rows in (f_dumps or {}).items():
            for f_bw, f_mib in f_rows:
                f_lines.append(
                    f"{f_op},{f_bw:.2f},{f_bw:.2f},{f_bw:.2f},{f_mib:.2f},33,1"
                )
        for f_op, f_vals in (("write", f_write), ("read", f_read)):
            if f_vals is not None:
                f_iters = len((f_dumps or {}).get("i" + f_op, ())) or 11
                f_lines.append(
                    f"{f_op},{f_vals[0]:.2f},{f_vals[1]:.2f},{f_vals[2]:.2f},{f_vals[3]:.2f},33,{f_iters}"
                )
    if f_runtime is not None:
        f_lines.append(f"Runtime = {f_runtime:f}")
    f_text = "\n".join(f_lines) + "\n"
    if f_bytes is not None:
        f_text += EpocppAdapter.dataBytesLine(f_bytes, f_bytes + 4096, 22)
    return f_text


class EpocppRunLogTest(unittest.TestCase):
    def testParseRunLog(self) -> None:
        f_r = epocppreport.parseRunLog(
            _log(2.5, 1000, (100.0, 50.0, 75.0, 3.0), (200.0, 150.0, 175.0, 3.0))
        )
        self.assertEqual(f_r.runtime, 2.5)
        self.assertEqual(f_r.data_bytes, 1000)
        self.assertEqual(
            f_r.write, epocppreport.Summary(100.0, 50.0, 75.0, 3.0, 33, 11)
        )
        self.assertEqual(f_r.read.max, 200.0)
        f_r = epocppreport.parseRunLog("write, FAILED\nRuntime = 1.0\n")
        self.assertIsNone(f_r.write)
        self.assertIsNone(f_r.data_bytes)

    def testDeckPayload(self) -> None:
        f_adapter = EpocppAdapter()
        f_template = f_adapter.readTemplate(EpocppAdapter.templatePath(_SHARE_ROOT))
        # 2 species, 128^2 cells, 64 per cell, 6 x 8 bytes per particle, 11 dumps
        self.assertEqual(
            epocppreport.deckPayloadBytes(
                f_adapter.renderDeck(f_template, "POSIX", "small")
            ),
            2 * 128 * 128 * 64 * 48 * 11,
        )
        self.assertEqual(
            epocppreport.deckPayloadBytes(
                f_adapter.renderDeck(f_template, "NATIVE-BW", "large")
            ),
            2 * 1024 * 1024 * 128 * 48 * 11,
        )
        self.assertEqual(
            epocppreport.deckPayloadBytes(f_adapter.renderDeck(f_template, "NONE")), 0
        )
        self.assertIsNone(epocppreport.deckPayloadBytes("begin:control\nend:control\n"))
        for f_ranks in (1, 2, 4, 8, 16, 24, 32, 40, 48, 64, 128, 192, 256):
            with self.subTest(f_ranks=f_ranks):
                f_payload = epocppreport.deckPayloadBytes(
                    f_adapter.renderDeck(
                        f_template, "NATIVE", f_scaling="weak", f_ranks=f_ranks
                    )
                )
                self.assertEqual(f_payload, f_ranks * 2_013_265_920)
                self.assertEqual(f_payload // f_ranks, 2_013_265_920)
                self.assertEqual(
                    epocppreport.deckPayloadBytes(
                        f_adapter.renderDeck(
                            f_template, "NONE", f_scaling="weak", f_ranks=f_ranks
                        )
                    ),
                    0,
                )


class EpocppArchiveFixture(unittest.TestCase):
    """A synthetic epocpp archive: <root>/lsmio-archive/epocpp/small/outputs-*."""

    def setUp(self) -> None:
        self.m_dir = tempfile.mkdtemp(prefix="lsmiotool-epocpp-report-")
        self.m_scale = os.path.join(self.m_dir, "lsmio-archive", "epocpp", "small")
        f_template = EpocppAdapter().readTemplate(
            EpocppAdapter.templatePath(_SHARE_ROOT)
        )
        self.m_decks = {
            f_setup: EpocppAdapter().renderDeck(f_template, f_setup, "small")
            for f_setup in ("NONE", "POSIX", "POSIX-BW")
        }
        self.m_payload = epocppreport.deckPayloadBytes(self.m_decks["POSIX"])

    def tearDown(self) -> None:
        shutil.rmtree(self.m_dir, ignore_errors=True)

    def _arm(self, f_arm: str, f_setup: str, f_runs: Dict[tuple, List[str]]) -> str:
        """outputs-<f_arm> with f_runs[(nodes, rf, bs)] = the runs' logs."""
        f_arm_dir = os.path.join(self.m_scale, f"outputs-{f_arm}")
        for (f_n, f_rf, f_bs), f_logs in f_runs.items():
            f_date_dir = os.path.join(f_arm_dir, str(f_n), "2026-10-19")
            os.makedirs(f_date_dir, exist_ok=True)
            with open(os.path.join(f_arm_dir, str(f_n), "input.deck"), "w") as f_f:
                f_f.write(self.m_decks[f_setup])
            for f_rep, f_text in enumerate(f_logs, start=1):
                with open(
                    os.path.join(
                        f_date_dir,
                        f"out-{f_arm}-{f_rf}-{f_bs}-2026-10-19-node042-r{f_rep:02d}.txt",
                    ),
                    "w",
                ) as f_f:
                    f_f.write(f_text)
        return f_arm_dir

    def _standardArchive(self) -> None:
        self._arm(
            "epocpp-baseline",
            "NONE",
            {
                (2, 4, "1M"): [_log(10.0, 0), _log(9.0, 0), _log(11.0, 0)],
                (4, 4, "1M"): [_log(5.0, 0), _log(6.0, 0)],
            },
        )
        self._arm(
            "epocpp-posix",
            "POSIX",
            {
                (2, 4, "1M"): [
                    _log(15.0, self.m_payload + 9),
                    _log(13.5, self.m_payload),
                ],
                (4, 4, "1M"): [
                    _log(8.0, self.m_payload - 1),
                    _log(7.0, self.m_payload),
                ],
                (2, 16, "8M"): [_log(20.0)],
            },
        )
        self._arm(
            "epocpp-posix-bw",
            "POSIX-BW",
            {
                (2, 4, "1M"): [
                    _log(
                        30.0,
                        4 * 1024 * 1024,
                        (100.0, 40.0, 70.0, 3.0),
                        (300.0, 90.0, 200.0, 3.0),
                    ),
                    _log(
                        31.0,
                        4 * 1024 * 1024,
                        (120.0, 30.0, 80.0, 3.0),
                        (250.0, 95.0, 210.0, 3.0),
                    ),
                ],
            },
        )


def _rows(f_path: str) -> List[Dict[str, str]]:
    with open(f_path, newline="") as f_f:
        return list(csv.DictReader(f_f))


class EpocppReportTest(EpocppArchiveFixture):
    def testArmReports(self) -> None:
        self._standardArchive()
        f_path = epocppreport.writeArmReport(
            os.path.join(self.m_scale, "outputs-epocpp-posix")
        )
        with open(f_path) as f_f:
            self.assertEqual(
                f_f.readline().strip(), ",".join(epocppreport.REPORT_HEADER)
            )
        f_rows = _rows(f_path)
        # Rows by node count, then combination in run order (4/1M before 16/8M)
        self.assertEqual(
            [(f_r["N"], f_r["Stripes"], f_r["BlockSize"]) for f_r in f_rows],
            [("2", "4", "1M"), ("2", "16", "8M"), ("4", "4", "1M")],
        )
        self.assertEqual(f_rows[0]["Metric"], "runtime")
        # Min() of Runtime, the mean and the Max()
        self.assertEqual(
            (
                f_rows[0]["Best"],
                f_rows[0]["Mean"],
                f_rows[0]["Worst"],
                f_rows[0]["Runs"],
            ),
            ("13.500000", "14.250000", "15.000000", "2"),
        )
        self.assertEqual(f_rows[0]["PayloadBytes"], str(self.m_payload))
        # The fewest bytes a run left: every run must cover the payload
        self.assertEqual(f_rows[0]["DataBytes"], str(self.m_payload))
        self.assertEqual(f_rows[0]["DataCheck"], "ok")
        # One short run among them is 'short'; no byte count is 'unknown'
        self.assertEqual(f_rows[2]["DataBytes"], str(self.m_payload - 1))
        self.assertEqual(f_rows[2]["DataCheck"], "short")
        self.assertEqual(f_rows[1]["DataCheck"], "unknown")

        f_rows = _rows(
            epocppreport.writeArmReport(
                os.path.join(self.m_scale, "outputs-epocpp-posix-bw")
            )
        )
        self.assertEqual([f_r["Metric"] for f_r in f_rows], ["write", "read"])
        # Max() of the runs' max and mean, Min() of their min
        self.assertEqual(
            (f_rows[0]["Best"], f_rows[0]["Mean"], f_rows[0]["Worst"]),
            ("120.00", "80.00", "30.00"),
        )
        self.assertEqual((f_rows[1]["Best"], f_rows[1]["Mean"]), ("300.00", "210.00"))
        self.assertEqual(f_rows[0]["PayloadBytes"], str(3 * 1024 * 1024))
        self.assertEqual(f_rows[0]["DataCheck"], "ok")
        self.assertEqual(f_rows[1]["DataCheck"], "")
        # Without per-dump rows there is no whole-run rate
        self.assertEqual(
            (
                f_rows[0]["Effective"],
                f_rows[0]["StallFactor"],
                f_rows[0]["EffectiveMean"],
                f_rows[0]["EffectiveWorst"],
            ),
            ("", "", "", ""),
        )

        f_rows = _rows(
            epocppreport.writeArmReport(
                os.path.join(self.m_scale, "outputs-epocpp-baseline")
            )
        )
        self.assertEqual(f_rows[0]["Best"], "9.000000")
        self.assertEqual(f_rows[0]["PayloadBytes"], "0")
        self.assertEqual(f_rows[0]["DataCheck"], "ok")

    def testDataChecks(self) -> None:
        self._arm(
            "epocpp-posix", "POSIX", {(2, 4, "1M"): [_log(1.0, self.m_payload - 1)]}
        )
        self._arm("epocpp-baseline", "NONE", {(2, 4, "1M"): [_log(1.0, 5)]})
        self._arm(
            "epocpp-native-bw",
            "POSIX-BW",
            {
                (2, 4, "1M"): [
                    _log(1.0, 1024, (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 1.0))
                ]
            },
        )
        for f_arm, f_check in (
            ("epocpp-posix", "short"),
            ("epocpp-baseline", "unexpected"),
            ("epocpp-native-bw", "short"),
        ):
            f_rows = _rows(
                epocppreport.writeArmReport(
                    os.path.join(self.m_scale, f"outputs-{f_arm}")
                )
            )
            self.assertEqual(f_rows[0]["DataCheck"], f_check, f_arm)

    def testStripeOneCombinationsOrderedBeforeLustre(self) -> None:
        self._arm(
            "epocpp-posix",
            "POSIX",
            {
                (2, 1, "8M"): [_log(10.0, self.m_payload)],
                (2, 1, "64K"): [_log(11.0, self.m_payload)],
                (2, 1, "1M"): [_log(12.0, self.m_payload)],
                (2, 4, "1M"): [_log(13.0, self.m_payload)],
            },
        )
        f_rows = _rows(
            epocppreport.writeArmReport(
                os.path.join(self.m_scale, "outputs-epocpp-posix")
            )
        )
        self.assertEqual(
            [(f_r["N"], f_r["Stripes"], f_r["BlockSize"]) for f_r in f_rows],
            [
                ("2", "1", "1M"),
                ("2", "1", "64K"),
                ("2", "1", "8M"),
                ("2", "4", "1M"),
            ],
        )

    def testCostReportOrdersBackendsAsTheyRun(self) -> None:
        self._standardArchive()
        self._arm(
            "epocpp-adios2",
            "POSIX",
            {(2, 4, "1M"): [_log(12.0)], (4, 4, "1M"): [_log(6.5)]},
        )
        self._arm("epocpp-native", "POSIX", {(2, 4, "1M"): [_log(11.0)]})
        for f_e in os.listdir(self.m_scale):
            epocppreport.writeArmReport(os.path.join(self.m_scale, f_e))
        f_rows = _rows(epocppreport.writeCostReport(self.m_scale))
        self.assertEqual(
            [(f_r["N"], f_r["Backend"]) for f_r in f_rows],
            [
                ("2", "posix"),
                ("2", "adios2"),
                ("2", "native"),
                ("4", "posix"),
                ("4", "adios2"),
            ],
        )

    def testCostReport(self) -> None:
        self._standardArchive()
        for f_arm in ("epocpp-baseline", "epocpp-posix", "epocpp-posix-bw"):
            epocppreport.writeArmReport(os.path.join(self.m_scale, f"outputs-{f_arm}"))
        f_rows = _rows(epocppreport.writeCostReport(self.m_scale))
        # Only node counts and combinations the baseline has; bandwidth arms not at all
        self.assertEqual(
            [(f_r["N"], f_r["Backend"], f_r["IOCost"]) for f_r in f_rows],
            [("2", "posix", "4.500000"), ("4", "posix", "2.000000")],
        )
        self.assertEqual(f_rows[0]["BestRuntime"], "13.500000")
        self.assertEqual(f_rows[0]["BaselineBestRuntime"], "9.000000")

    def testEffectiveBandwidthAndStallFactor(self) -> None:
        # Run 1 has a fast dump and a stalled one; run 2's dumps take alike. Best is
        # the fastest dump of any run, Effective the best run's MiB over its dumps' time
        f_arm = self._arm(
            "epocpp-posix-bw",
            "POSIX-BW",
            {
                (2, 4, "1M"): [
                    _log(
                        5.0,
                        3 * 1024 * 1024,
                        (100.0, 1.0, 67.0, 3.0),
                        (90.0, 30.0, 60.0, 3.0),
                        {
                            "iwrite": [(100.0, 1.0), (100.0, 1.0), (1.0, 1.0)],
                            "iread": [(90.0, 1.0), (30.0, 1.0), (60.0, 1.0)],
                        },
                    ),
                    _log(
                        5.0,
                        3 * 1024 * 1024,
                        (50.0, 50.0, 50.0, 3.0),
                        (40.0, 40.0, 40.0, 3.0),
                        {"iwrite": [(50.0, 1.0)] * 3, "iread": [(40.0, 1.0)] * 3},
                    ),
                ],
            },
        )
        f_write, f_read = _rows(epocppreport.writeArmReport(f_arm))
        self.assertEqual(f_write["Best"], "100.00")
        # Run 1 writes 3 MiB in 1/100 + 1/100 + 1/1 = 1.02 s -> 2.941176 MiB/s;
        # Run 2 writes 3 MiB in 3/50 = 0.06 s -> 50.00 MiB/s; mean = 26.47, worst = 2.94
        self.assertEqual(
            (
                f_write["Effective"],
                f_write["StallFactor"],
                f_write["EffectiveMean"],
                f_write["EffectiveWorst"],
            ),
            ("50.00", "2.00", "26.47", "2.94"),
        )
        # Run 1 reads 3 MiB in 1/90 + 1/30 + 1/60 s: 49.09 MiB/s, more than run 2's 40
        self.assertEqual(f_read["Best"], "90.00")
        self.assertEqual(
            (
                f_read["Effective"],
                f_read["StallFactor"],
                f_read["EffectiveMean"],
                f_read["EffectiveWorst"],
            ),
            ("49.09", "1.83", "44.55", "40.00"),
        )
        # timeSeries uses Effective when every point of the series has per-dump rates,
        # and falls back to Best across the whole series if any point lacks Effective
        self.assertEqual(
            epocppreport.timeSeries(f_arm, "write", 4, "1M"), ([2], [50.0])
        )
        self.assertEqual(
            epocppreport.timeSeries(f_arm, "read", 4, "1M"), ([2], [49.09])
        )
        f_mixed_arm = self._arm(
            "epocpp-plugin-bw",
            "POSIX",
            {
                (2, 4, "1M"): [
                    _log(
                        2.0,
                        3 * 1024 * 1024,
                        (100.0, 1.0, 67.0, 3.0),
                        None,
                        {"iwrite": [(100.0, 1.0), (100.0, 1.0), (1.0, 1.0)]},
                    )
                ],
                (4, 4, "1M"): [
                    _log(2.0, 3 * 1024 * 1024, (200.0, 150.0, 175.0, 3.0), None)
                ],
            },
        )
        epocppreport.writeArmReport(f_mixed_arm)
        self.assertEqual(
            epocppreport.timeSeries(f_mixed_arm, "write", 4, "1M"),
            ([2, 4], [100.0, 200.0]),
        )
        f_run = epocppreport.parseRunLog(
            _log(
                1.0,
                None,
                (100.0, 1.0, 67.0, 3.0),
                None,
                {"iwrite": [(100.0, 1.0), (1.0, 1.0)]},
            )
        )
        self.assertAlmostEqual(f_run.write_effective or 0, 2 / 1.01)
        self.assertIsNone(f_run.read_effective)
        # A summary counting a dump with no row (a mangled line) leaves the rate open
        f_text = _log(
            1.0, None, (100.0, 1.0, 67.0, 3.0), None, {"iwrite": [(100.0, 1.0)] * 3}
        )
        self.assertIsNone(
            epocppreport.parseRunLog(
                f_text.replace("iwrite,100.00,100.00,100.00,1.00,33,1\n", "", 1)
            ).write_effective
        )
        # A dump without a rate leaves the run's rate open
        self.assertIsNone(
            epocppreport.parseRunLog(
                _log(
                    1.0,
                    None,
                    (1.0, 0.0, 1.0, 2.0),
                    None,
                    {"iwrite": [(1.0, 1.0), (0.0, 1.0)]},
                )
            ).write_effective
        )

    def testRunsWithoutARateAreWarned(self) -> None:
        # Run 2's write has no per-dump rows: Effective* use 1 of 2 runs, Runs counts 2
        f_rated = _log(
            5.0,
            3 * 1024 * 1024,
            (50.0, 50.0, 50.0, 3.0),
            (40.0, 40.0, 40.0, 3.0),
            {"iwrite": [(50.0, 1.0)] * 3, "iread": [(40.0, 1.0)] * 3},
        )
        f_unrated_write = _log(
            5.0,
            3 * 1024 * 1024,
            (20.0, 20.0, 20.0, 3.0),
            (30.0, 30.0, 30.0, 3.0),
            {"iread": [(30.0, 1.0)] * 3},
        )
        f_arm = self._arm(
            "epocpp-posix-bw",
            "POSIX-BW",
            {(2, 4, "1M"): [f_rated, f_unrated_write]},
        )
        with patch("lsmiotool.lib.log.Console.warning") as f_warn:
            f_write, f_read = _rows(epocppreport.writeArmReport(f_arm))
        self.assertEqual(f_write["Runs"], "2")
        self.assertEqual(
            (f_write["Effective"], f_write["EffectiveMean"], f_write["EffectiveWorst"]),
            ("50.00", "50.00", "50.00"),
        )
        self.assertEqual(f_read["EffectiveMean"], "35.00")
        f_warn.assert_called_once_with(
            "epocpp report epocpp-posix-bw N=2 stripes/rf=4 block size=1M write: "
            "Effective, EffectiveMean and EffectiveWorst use 1 of 2 runs "
            "(per-dump rows missing or mismatched in the others)"
        )

        # Every run with a rate: no warning
        f_arm = self._arm(
            "epocpp-native-bw",
            "POSIX-BW",
            {(2, 4, "1M"): [f_rated, f_rated]},
        )
        with patch("lsmiotool.lib.log.Console.warning") as f_warn:
            _rows(epocppreport.writeArmReport(f_arm))
        f_warn.assert_not_called()

        # No run with a rate: the rate columns are empty, no warning
        f_unrated = _log(
            5.0, 3 * 1024 * 1024, (20.0, 20.0, 20.0, 3.0), (30.0, 30.0, 30.0, 3.0)
        )
        f_arm = self._arm(
            "epocpp-plugin-bw",
            "POSIX-BW",
            {(2, 4, "1M"): [f_unrated, f_unrated]},
        )
        with patch("lsmiotool.lib.log.Console.warning") as f_warn:
            f_write, _ = _rows(epocppreport.writeArmReport(f_arm))
        self.assertEqual((f_write["Runs"], f_write["Effective"]), ("2", ""))
        f_warn.assert_not_called()

    def testWallTimeRowsHaveNoRate(self) -> None:
        f_arm = self._arm("epocpp-posix", "POSIX", {(2, 4, "1M"): [_log(1.0)]})
        f_row = _rows(epocppreport.writeArmReport(f_arm))[0]
        self.assertEqual(
            (
                f_row["Effective"],
                f_row["StallFactor"],
                f_row["EffectiveMean"],
                f_row["EffectiveWorst"],
            ),
            ("", "", "", ""),
        )

    def testReportsFromBeforeTheRateColumnsAreStillRead(self) -> None:
        # Reports written with 11-col or 13-col legacy headers are still read
        f_arm = self._arm("epocpp-baseline", "NONE", {(2, 4, "1M"): [_log(1.0, 0)]})
        f_path = os.path.join(f_arm, epocppreport.ARM_REPORT_FILE)
        for f_hdr, f_extra in (
            (epocppreport.REPORT_HEADER[:-4], ""),
            (epocppreport.REPORT_HEADER[:-2], ",,"),
        ):
            with open(f_path, "w", encoding="utf-8") as f_f:
                f_f.write(",".join(f_hdr) + "\n")
                f_f.write(
                    f"2,4,1M,runtime,1.000000,1.000000,1.000000,1,0,0,ok{f_extra}\n"
                )
            self.assertEqual(epocppreport.readReport(f_path)[0]["Best"], "1.000000")

    def testStaleArmReportAndUncountedRuns(self) -> None:
        # A run without its byte count leaves the data check open
        f_arm = self._arm(
            "epocpp-posix",
            "POSIX",
            {(2, 4, "1M"): [_log(1.0), _log(2.0, self.m_payload)]},
        )
        f_report = os.path.join(f_arm, epocppreport.ARM_REPORT_FILE)
        self.assertEqual(
            _rows(epocppreport.writeArmReport(f_arm))[0]["DataCheck"], "unknown"
        )
        # Without runs any more, the old report goes
        shutil.rmtree(os.path.join(f_arm, "2"))
        self.assertIsNone(epocppreport.writeArmReport(f_arm))
        self.assertFalse(os.path.exists(f_report))

    def testNoBaselineNoCost(self) -> None:
        self._arm("epocpp-posix", "POSIX", {(2, 4, "1M"): [_log(1.0)]})
        epocppreport.writeArmReport(os.path.join(self.m_scale, "outputs-epocpp-posix"))
        # A cost report left from before goes too
        f_stale = os.path.join(self.m_scale, epocppreport.COST_REPORT_FILE)
        with open(f_stale, "w") as f_f:
            f_f.write("stale\n")
        self.assertIsNone(epocppreport.writeCostReport(self.m_scale))
        self.assertFalse(os.path.exists(f_stale))
        self.assertIsNone(
            epocppreport.writeArmReport(self._arm("epocpp-plugin", "POSIX", {}))
        )

    def testTimeSeries(self) -> None:
        self._standardArchive()
        from lsmiotool.lib.export import generateEpocppReports

        for f_arm in ("epocpp-baseline", "epocpp-posix", "epocpp-posix-bw"):
            self.assertTrue(
                generateEpocppReports(os.path.join(self.m_scale, f"outputs-{f_arm}"))
            )
        self.assertTrue(
            os.path.isfile(os.path.join(self.m_scale, epocppreport.COST_REPORT_FILE))
        )
        f_posix = os.path.join(self.m_scale, "outputs-epocpp-posix")
        f_bw = os.path.join(self.m_scale, "outputs-epocpp-posix-bw")
        self.assertEqual(
            epocppreport.timeSeries(f_posix, "runtime", 4, "1M"), ([2, 4], [13.5, 7.0])
        )
        self.assertEqual(
            epocppreport.timeSeries(f_posix, "cost", 4, "1M"), ([2, 4], [4.5, 2.0])
        )
        self.assertEqual(epocppreport.timeSeries(f_posix, "write", 4, "1M"), ([], []))
        self.assertEqual(
            epocppreport.timeSeries(f_bw, "write", 4, "1M"), ([2], [120.0])
        )
        self.assertEqual(epocppreport.timeSeries(f_bw, "read", 4, "1M"), ([2], [300.0]))
        self.assertEqual(epocppreport.timeSeries(f_bw, "runtime", 4, "1M"), ([], []))

    def testCompareChartsEpocppArms(self) -> None:
        self._standardArchive()
        f_out = os.path.join(self.m_dir, "png")
        f_req = CompareRequest(
            "epocpp",
            (self.m_scale,),
            f_metrics=("runtime", "cost", "write"),
            f_output_dir=f_out,
        )
        with patch("lsmiotool.lib.plot.ComparePanelPlot") as f_plot:
            f_plot.return_value = MagicMock()
            self.assertEqual(main.CompareMain(f_request=f_req).run(), 0)
            f_fig = f_plot.call_args[0][0]
            f_png_path = f_plot.return_value.plot.call_args[0][0]

            self.assertEqual(
                os.path.basename(f_png_path), "compare-small-epocpp-by-nodes.png"
            )

            p_runtime = f_fig.grid[0][0]
            p_cost = f_fig.grid[0][1]
            p_write = f_fig.grid[0][2]

            self.assertEqual(
                [f_fig.series[s_idx].label for s_idx, _ in p_runtime.values],
                ["epocpp-baseline", "epocpp-posix"],
            )
            self.assertEqual(
                [f_fig.series[s_idx].label for s_idx, _ in p_cost.values],
                ["epocpp-posix"],
            )
            self.assertEqual(
                [f_fig.series[s_idx].label for s_idx, _ in p_write.values],
                ["epocpp-posix-bw"],
            )

            self.assertEqual(p_runtime.y_label, "Min runtime (s)")
            self.assertEqual(
                p_cost.y_label,
                "I/O cost (s): Min runtime minus the baseline's",
            )
            self.assertEqual(p_write.y_label, "Max MiB/s")

        self.assertTrue(
            os.path.isfile(
                os.path.join(
                    self.m_scale,
                    "outputs-epocpp-posix",
                    epocppreport.ARM_REPORT_FILE,
                )
            )
        )
        self.assertTrue(
            os.path.isfile(os.path.join(self.m_scale, epocppreport.COST_REPORT_FILE))
        )

    def testCostChartWithoutReportsHasEveryBackend(self) -> None:
        # No reports yet: adios2 sorts before the baseline, but is charted all the same
        self._standardArchive()
        self._arm("epocpp-adios2", "POSIX", {(2, 4, "1M"): [_log(12.0)]})
        f_req = CompareRequest(
            "epocpp",
            (self.m_scale,),
            f_metrics=("cost",),
            f_output_dir=os.path.join(self.m_dir, "png"),
        )
        with patch("lsmiotool.lib.plot.ComparePanelPlot") as f_plot:
            f_plot.return_value = MagicMock()
            self.assertEqual(main.CompareMain(f_request=f_req).run(), 0)
            f_fig = f_plot.call_args[0][0]
            cost_labels = [
                f_fig.series[s_idx].label for s_idx, _ in f_fig.grid[0][0].values
            ]
            self.assertEqual(cost_labels, ["epocpp-posix", "epocpp-adios2"])

        # An LSMIO arm in the folder (mixed folders are refused with kind error naming outputs-native)
        shutil.copytree(
            os.path.join(
                os.path.dirname(__file__),
                "..",
                "parse",
                "example",
                "lsmio-outputs",
            ),
            os.path.join(self.m_scale, "outputs-native"),
        )
        with patch("lsmiotool.lib.log.Console.error") as mock_err:
            ret = main.CompareMain(f_request=f_req).run()
            self.assertEqual(ret, 1)
            mock_err.assert_called_once()
            self.assertIn("outputs-native", mock_err.call_args[0][0])

    def testAnUnusableArmLosesOnlyItself(self) -> None:
        self._standardArchive()
        # Sorts before every other arm; its summary cannot be read
        f_bad = self._arm("epocpp-adios2-bw", "POSIX-BW", {(2, 4, "1M"): [_log(1.0)]})
        for f_root, _, f_files in os.walk(f_bad):
            for f_name in f_files:
                if f_name.startswith("out-"):
                    with open(
                        os.path.join(f_root, f_name), "a", encoding="utf-8"
                    ) as f_f:
                        f_f.write("write,1.2.3,1,1,1,3,3\n")
        f_req = CompareRequest(
            "epocpp",
            (self.m_scale,),
            f_metrics=("cost",),
            f_output_dir=os.path.join(self.m_dir, "png"),
        )
        with patch("lsmiotool.lib.plot.ComparePanelPlot") as f_plot:
            f_plot.return_value = MagicMock()
            self.assertEqual(main.CompareMain(f_request=f_req).run(), 0)
            f_fig = f_plot.call_args[0][0]
            cost_labels = [
                f_fig.series[s_idx].label for s_idx, _ in f_fig.grid[0][0].values
            ]
            self.assertEqual(cost_labels, ["epocpp-posix"])

    def testParseOfTheArchiveDirNeverAggregatesEpocppLogs(self) -> None:
        # 'parse <dir>' of an epocpp archive, or of one arm: never LSMIO's reports
        self._standardArchive()
        for f_target in (
            self.m_scale,
            os.path.join(self.m_scale, "outputs-epocpp-posix-bw"),
        ):
            with self.subTest(f_target=f_target):
                f_req = parseParseArguments(["parse", f_target])
                with (
                    patch("sys.stdout", io.StringIO()),
                    patch("sys.stderr", io.StringIO()),
                ):
                    self.assertEqual(main.ParseMain(f_request=f_req).run(), 0)
                for f_root, _, f_files in os.walk(self.m_scale):
                    self.assertNotIn("lsm-report.csv", f_files, f_root)
                    self.assertFalse(
                        any(f_n.startswith("agg-") for f_n in f_files), f_root
                    )
        f_rows = _rows(
            os.path.join(
                self.m_scale, "outputs-epocpp-posix-bw", epocppreport.ARM_REPORT_FILE
            )
        )
        self.assertEqual(f_rows[0]["Best"], "120.00")
        for f_argv in (
            ["parse", self.m_scale, "--format", "json"],
            [
                "parse",
                os.path.join(self.m_scale, "outputs-epocpp-posix"),
                "--output-dir",
                self.m_dir,
            ],
        ):
            with (
                self.subTest(f_argv=f_argv),
                patch("sys.stdout", io.StringIO()),
                patch("sys.stderr", io.StringIO()),
            ):
                self.assertEqual(
                    main.ParseMain(f_request=parseParseArguments(f_argv)).run(), 2
                )

    def testParseEpocppBackendsRegeneratesReports(self) -> None:
        self._standardArchive()
        f_req = parseParseArguments(
            ["parse", "epocpp", "backends", "small", "--output-dir", self.m_scale]
        )
        self.assertEqual(
            (f_req.target, f_req.mode, f_req.scale), ("epocpp", "backends", "small")
        )
        # An LSMIO arm next to them is not an epocpp arm
        os.makedirs(os.path.join(self.m_scale, "outputs-native"))
        f_out = io.StringIO()
        with patch("sys.stdout", f_out), patch("sys.stderr", io.StringIO()):
            self.assertEqual(main.ParseMain(f_request=f_req).run(), 0)
        for f_arm in ("epocpp-baseline", "epocpp-posix", "epocpp-posix-bw"):
            self.assertTrue(
                os.path.isfile(
                    os.path.join(
                        self.m_scale, f"outputs-{f_arm}", epocppreport.ARM_REPORT_FILE
                    )
                )
            )
        self.assertFalse(
            os.path.exists(
                os.path.join(self.m_scale, "outputs-native", "epocpp-report.csv")
            )
        )
        self.assertIn(epocppreport.COST_REPORT_FILE, f_out.getvalue())

    def testParseEpocppBackendsWeakScalingRegeneratesWeakArchive(self) -> None:
        from lsmiotool.lib.cli import ParseRequest

        with self.assertRaises(ValueError):
            ParseRequest("epocpp", f_mode="backends", f_scale="small", f_scaling="bad")
        with self.assertRaises(ValueError):
            ParseRequest(
                "epocpp", f_mode="backends", f_scale="small", f_scaling=123  # type: ignore[arg-type]
            )
        f_default = parseParseArguments(["parse", "epocpp", "backends", "small"])
        self.assertEqual(f_default.scaling, "strong")
        self.assertNotIn("scaling", f_default.toDict())
        f_weak = parseParseArguments(
            ["parse", "epocpp", "backends", "small", "--scaling", "WEAK"]
        )
        self.assertEqual(f_weak.scaling, "weak")
        self.assertEqual(f_weak.toDict()["scaling"], "weak")
        self.assertNotEqual(f_weak, f_default)
        self.assertIn("scaling='weak'", repr(f_weak))

        for f_argv in (
            ["parse", "epocpp", "backends", "small", "--scaling=weak"],
            ["parse", "epocpp", "backends", "small", "--scaling"],
            ["parse", "epocpp", "backends", "small", "--scaling", "--format"],
            ["parse", "epocpp", "backends", "small", "--scaling", "medium"],
            [
                "parse",
                "epocpp",
                "backends",
                "small",
                "--scaling",
                "strong",
                "--scaling",
                "weak",
            ],
            ["parse", "lsmio", "backends", "small", "--scaling", "weak"],
            ["parse", "ior", "small", "--scaling", "weak"],
        ):
            with self.subTest(f_argv=f_argv), self.assertRaises(ParseCliParseError):
                parseParseArguments(f_argv)

        # Regenerate reports in <root>/lsmio-archive/epocpp/small-weak via ParseMain
        self._standardArchive()
        f_weak_scale = os.path.join(self.m_dir, "lsmio-archive", "epocpp", "small-weak")
        os.rename(self.m_scale, f_weak_scale)
        f_out = io.StringIO()
        with (
            patch.object(main.ParseMain, "_benchmarkRoots", return_value=[self.m_dir]),
            patch("sys.stdout", f_out),
            patch("sys.stderr", io.StringIO()),
        ):
            self.assertEqual(main.ParseMain(f_request=f_weak).run(), 0)
        for f_arm in ("epocpp-baseline", "epocpp-posix", "epocpp-posix-bw"):
            self.assertTrue(
                os.path.isfile(
                    os.path.join(
                        f_weak_scale, f"outputs-{f_arm}", epocppreport.ARM_REPORT_FILE
                    )
                )
            )
        self.assertIn(epocppreport.COST_REPORT_FILE, f_out.getvalue())


def _phaseLog(f_synchronised: bool = True, f_phases: bool = True) -> str:
    """An EPOC++ --io-benchmark log in the real layout; f_phases False drops the 'Phases:'
    blocks (the 'Phases-WRITE:' blocks stay), as in logs of the earlier EPOC++."""
    f_sync = [SYNC_M_LINE if f_synchronised else SYNC_NONE_LINE]
    f_lines = epocppLog(f_sync, [epocppSuite("POSIX:data")])
    if not f_phases:
        f_lines = f_lines[: f_lines.index("Phases: POSIX:data") - 1]
    return "\n".join(f_lines) + "\nRuntime = 30.000000\n"


class EpocppPhaseReportTest(EpocppArchiveFixture):
    """epocpp-phase-report.csv: the archive walk, the order, the writer and its hook."""

    ROWS_PER_LOG = 4  # 2 iterations x 2 sides, one output block

    def _put(
        self,
        f_arm_dir: str,
        f_node: str,
        f_date: str,
        f_rf: int,
        f_bs: str,
        f_rep: int,
        f_text: str,
    ) -> str:
        f_dir = os.path.join(f_arm_dir, f_node, f_date)
        os.makedirs(f_dir, exist_ok=True)
        f_path = os.path.join(
            f_dir,
            f"out-epocpp-posix-bw-{f_rf}-{f_bs}-{f_date}-node042-r{f_rep:02d}.txt",
        )
        with open(f_path, "w", encoding="utf-8") as f_f:
            f_f.write(f_text)
        return f_path

    def _armDir(self) -> str:
        f_dir = os.path.join(self.m_scale, "outputs-epocpp-posix-bw")
        os.makedirs(f_dir)
        return f_dir

    def _warnings(self) -> MagicMock:
        f_patch = patch.object(epocppreport.log.Console, "warning")
        f_warn = f_patch.start()
        self.addCleanup(f_patch.stop)
        return f_warn

    def testRowsFollowTheReportOrderAndCarryTheirKeys(self) -> None:
        f_arm = self._armDir()
        f_log = _phaseLog()
        # Written out of order; the date dir sorts after the file name of an earlier one
        self._put(f_arm, "4", "2026-10-19", 16, "8M", 1, f_log)
        self._put(f_arm, "2", "2026-10-19", 16, "1M", 2, f_log)
        self._put(f_arm, "2", "2026-10-19", 4, "1M", 1, f_log)
        self._put(f_arm, "2", "2026-10-19", 4, "64K", 1, f_log)
        self._put(f_arm, "2", "2026-10-19", 4, "1M", 2, f_log)
        self._put(f_arm, "10", "2026-10-19", 4, "1M", 1, f_log)
        f_warn = self._warnings()
        f_rows = epocppreport.armPhaseRows(f_arm)
        f_warn.assert_not_called()
        self.assertEqual(len(f_rows), 6 * self.ROWS_PER_LOG)
        f_keys: list[tuple[str, str, str, str]] = []
        for f_row in f_rows:
            f_key = (f_row["nodes"], f_row["stripe"], f_row["block"], f_row["repeat"])
            if not f_keys or f_keys[-1] != f_key:
                f_keys.append(f_key)
        self.assertEqual(
            f_keys,
            [
                ("2", "4", "1M", "1"),
                ("2", "4", "1M", "2"),
                ("2", "4", "64K", "1"),
                ("2", "16", "1M", "2"),
                ("4", "16", "8M", "1"),
                ("10", "4", "1M", "1"),
            ],
        )
        f_first = f_rows[0]
        self.assertEqual(
            f_first["source_log"],
            "2/2026-10-19/out-epocpp-posix-bw-4-1M-2026-10-19-node042-r01.txt",
        )
        self.assertEqual(
            [(f_r["iteration"], f_r["side"]) for f_r in f_rows[:4]],
            [("0", "write"), ("0", "read"), ("1", "write"), ("1", "read")],
        )
        self.assertEqual(
            {f_r["legacy_window"] for f_r in f_rows[: 2 * self.ROWS_PER_LOG]},
            {"legacy"},
        )

    def testSameRepeatInTwoDateDirsGivesBothLogsInDateOrder(self) -> None:
        f_arm = self._armDir()
        f_log = _phaseLog()
        self._put(f_arm, "2", "2026-10-21", 4, "1M", 1, f_log)
        self._put(f_arm, "2", "2026-10-19", 4, "1M", 1, f_log)
        f_rows = epocppreport.armPhaseRows(f_arm)
        self.assertEqual(len(f_rows), 2 * self.ROWS_PER_LOG)
        f_logs = []
        for f_row in f_rows:
            if not f_logs or f_logs[-1] != f_row["source_log"]:
                f_logs.append(f_row["source_log"])
        self.assertEqual(
            f_logs,
            [
                "2/2026-10-19/out-epocpp-posix-bw-4-1M-2026-10-19-node042-r01.txt",
                "2/2026-10-21/out-epocpp-posix-bw-4-1M-2026-10-21-node042-r01.txt",
            ],
        )
        self.assertEqual({f_r["repeat"] for f_r in f_rows}, {"1"})

    def testLogsWithoutPhasesGiveNoRowAndNoWarning(self) -> None:
        f_arm = self._armDir()
        self._put(f_arm, "2", "2026-10-19", 4, "1M", 1, _phaseLog(f_phases=False))
        self._put(f_arm, "2", "2026-10-19", 4, "1M", 2, _phaseLog(False))
        self._put(f_arm, "2", "2026-10-19", 4, "1M", 3, _phaseLog(f_phases=False))
        f_warn = self._warnings()
        f_rows = epocppreport.armPhaseRows(f_arm)
        f_warn.assert_not_called()
        # Only the log with a 'Phases:' block gives rows
        self.assertEqual(len(f_rows), self.ROWS_PER_LOG)
        self.assertEqual({f_r["repeat"] for f_r in f_rows}, {"2"})
        # Without '-m' (repeat 2) there is no legacy cross-check
        self.assertEqual({f_r["legacy_window"] for f_r in f_rows}, {""})
        self.assertEqual({f_r["legacy_check"] for f_r in f_rows}, {"n/a"})

    def testArmsWithoutRowsWriteNothing(self) -> None:
        f_wall = self._arm(
            "epocpp-posix", "POSIX", {(2, 4, "1M"): [_log(15.0, self.m_payload)]}
        )
        f_empty = os.path.join(self.m_scale, "outputs-epocpp-empty")
        os.makedirs(f_empty)
        f_missing = os.path.join(self.m_scale, "outputs-epocpp-missing")
        f_bw = self._armDir()
        self._put(f_bw, "2", "2026-10-19", 4, "1M", 1, _phaseLog(f_phases=False))
        for f_dir in (f_wall, f_empty, f_missing, f_bw):
            with self.subTest(f_dir=os.path.basename(f_dir)):
                self.assertEqual(epocppreport.armPhaseRows(f_dir), [])
                self.assertIsNone(epocppreport.writeArmPhaseReport(f_dir))
                self.assertFalse(
                    os.path.exists(os.path.join(f_dir, epocppreport.PHASE_REPORT_FILE))
                )

    def testStaleReportIsRemovedOrOverwritten(self) -> None:
        f_arm = self._armDir()
        f_path = os.path.join(f_arm, epocppreport.PHASE_REPORT_FILE)
        with open(f_path, "w", encoding="utf-8") as f_f:
            f_f.write("stale\n")
        self.assertIsNone(epocppreport.writeArmPhaseReport(f_arm))
        self.assertFalse(os.path.exists(f_path))

        self._put(f_arm, "2", "2026-10-19", 4, "1M", 1, _phaseLog())
        with open(f_path, "w", encoding="utf-8") as f_f:
            f_f.write("stale\n")
        self.assertEqual(epocppreport.writeArmPhaseReport(f_arm), f_path)
        f_rows = _rows(f_path)
        self.assertEqual(len(f_rows), self.ROWS_PER_LOG)
        with open(f_path, encoding="utf-8") as f_f:
            self.assertEqual(
                f_f.readline().rstrip("\n").split(","),
                list(epocppreport.EPOCPP_PHASE_REPORT_COLUMNS),
            )
        self.assertEqual(len(epocppreport.EPOCPP_PHASE_REPORT_COLUMNS), 46)
        self.assertFalse(os.path.exists(f_path + ".partial"))

    def testFilesTheArchiveWalkSkipsAreSkipped(self) -> None:
        f_arm = self._armDir()
        f_log = _phaseLog()
        f_real = self._put(f_arm, "2", "2026-10-19", 4, "1M", 1, f_log)
        f_elsewhere = os.path.join(self.m_dir, "elsewhere")
        os.makedirs(os.path.join(f_elsewhere, "2026-10-20"))
        with open(os.path.join(f_elsewhere, "2026-10-20", "x"), "w") as f_f:
            f_f.write("x")
        f_date_dir = os.path.dirname(f_real)
        # A symlinked log, a name that is no run log, the deck, a file where a dir goes
        os.symlink(
            f_real,
            os.path.join(
                f_date_dir, "out-epocpp-posix-bw-4-1M-2026-10-19-node043-r02.txt"
            ),
        )
        for f_name in ("notes.txt", "out-epocpp-posix-bw-4-1M-r03.txt"):
            with open(os.path.join(f_date_dir, f_name), "w") as f_f:
                f_f.write(f_log)
        with open(os.path.join(f_arm, "2", "input.deck"), "w") as f_f:
            f_f.write(f_log)
        # A symlinked date dir and a non-digit node dir, both holding a valid log
        os.symlink(f_date_dir, os.path.join(f_arm, "2", "2026-10-22"))
        self._put(f_arm, "node", "2026-10-19", 4, "1M", 4, f_log)
        f_warn = self._warnings()
        f_rows = epocppreport.armPhaseRows(f_arm)
        f_warn.assert_not_called()
        self.assertEqual(len(f_rows), self.ROWS_PER_LOG)
        self.assertEqual({f_r["repeat"] for f_r in f_rows}, {"1"})

    def testUnreadableLogIsSkippedWithAWarning(self) -> None:
        f_arm = self._armDir()
        f_log = _phaseLog()
        f_bad = self._put(f_arm, "2", "2026-10-19", 4, "1M", 1, f_log)
        self._put(f_arm, "2", "2026-10-19", 4, "1M", 2, f_log)
        f_read = epocppreport.readBmtoolLines

        def _fail(f_path: str) -> list[str]:
            if f_path == f_bad:
                raise OSError("no access")
            return f_read(f_path)

        f_warn = self._warnings()
        with patch.object(epocppreport, "readBmtoolLines", side_effect=_fail):
            f_rows = epocppreport.armPhaseRows(f_arm)
        self.assertEqual({f_r["repeat"] for f_r in f_rows}, {"2"})
        self.assertEqual(len(f_rows), self.ROWS_PER_LOG)
        f_warn.assert_called_once_with(
            "2/2026-10-19/out-epocpp-posix-bw-4-1M-2026-10-19-node042-r01.txt: "
            "rank log skipped, not readable: no access"
        )

    def testWriteArmReportWritesBothFiles(self) -> None:
        f_arm = self._arm(
            "epocpp-posix-bw",
            "POSIX-BW",
            {(2, 4, "1M"): [_phaseLog(), _phaseLog(False)]},
        )
        f_path = epocppreport.writeArmReport(f_arm)
        self.assertEqual(f_path, os.path.join(f_arm, epocppreport.ARM_REPORT_FILE))
        f_phase = os.path.join(f_arm, epocppreport.PHASE_REPORT_FILE)
        f_rows = _rows(f_phase)
        self.assertEqual(len(f_rows), 2 * self.ROWS_PER_LOG)
        # The log with '-m' is cross-checked, the one without is not
        self.assertEqual(
            {f_r["legacy_check"] for f_r in f_rows[: self.ROWS_PER_LOG]}, {"ok"}
        )
        self.assertEqual(
            {f_r["legacy_check"] for f_r in f_rows[self.ROWS_PER_LOG :]}, {"n/a"}
        )

    def testWriteArmReportWithoutReportRowsStillRunsThePhaseStep(self) -> None:
        f_arm = self._armDir()
        self._put(f_arm, "2", "2026-10-19", 4, "1M", 1, _phaseLog())
        f_report = os.path.join(f_arm, epocppreport.ARM_REPORT_FILE)
        with open(f_report, "w", encoding="utf-8") as f_f:
            f_f.write("stale\n")
        with patch.object(epocppreport, "armReportRows", return_value=[]):
            self.assertIsNone(epocppreport.writeArmReport(f_arm))
        self.assertFalse(os.path.exists(f_report))
        self.assertEqual(
            len(_rows(os.path.join(f_arm, epocppreport.PHASE_REPORT_FILE))),
            self.ROWS_PER_LOG,
        )

    def testArmReportIsTheSameWithAndWithoutPhaseBlocks(self) -> None:
        f_with = self._arm(
            "epocpp-posix-bw",
            "POSIX-BW",
            {(2, 4, "1M"): [_phaseLog(), _phaseLog(False)]},
        )
        f_without_scale = os.path.join(self.m_dir, "stripped")
        f_without = os.path.join(f_without_scale, "outputs-epocpp-posix-bw")
        shutil.copytree(f_with, f_without)
        for f_dir, _, f_names in os.walk(f_without):
            for f_name in f_names:
                if f_name.startswith("out-"):
                    f_path = os.path.join(f_dir, f_name)
                    with open(f_path, encoding="utf-8") as f_f:
                        f_text = f_f.read()
                    with open(f_path, "w", encoding="utf-8") as f_f:
                        f_f.write(f_text[: f_text.index("\nPhases: ")] + "\n")
        for f_arm in (f_with, f_without):
            epocppreport.writeArmReport(f_arm)
        self.assertEqual(
            len(_rows(os.path.join(f_with, epocppreport.PHASE_REPORT_FILE))),
            2 * self.ROWS_PER_LOG,
        )
        self.assertFalse(
            os.path.exists(os.path.join(f_without, epocppreport.PHASE_REPORT_FILE))
        )
        with (
            open(os.path.join(f_with, epocppreport.ARM_REPORT_FILE), "rb") as f_a,
            open(os.path.join(f_without, epocppreport.ARM_REPORT_FILE), "rb") as f_b,
        ):
            self.assertEqual(f_a.read(), f_b.read())

    def testParseEpocppBackendsWritesThePhaseReport(self) -> None:
        f_arm = self._arm(
            "epocpp-posix-bw",
            "POSIX-BW",
            {(2, 4, "1M"): [_phaseLog(), _phaseLog(False)]},
        )
        f_req = parseParseArguments(
            ["parse", "epocpp", "backends", "small", "--output-dir", self.m_scale]
        )
        with patch("sys.stdout", io.StringIO()), patch("sys.stderr", io.StringIO()):
            self.assertEqual(main.ParseMain(f_request=f_req).run(), 0)
        self.assertEqual(
            len(_rows(os.path.join(f_arm, epocppreport.PHASE_REPORT_FILE))),
            2 * self.ROWS_PER_LOG,
        )
        self.assertTrue(
            os.path.isfile(os.path.join(f_arm, epocppreport.ARM_REPORT_FILE))
        )


class EpocppCommandLineTest(unittest.TestCase):
    def testParseArchiveAndCompareGrammar(self) -> None:
        for f_argv in (
            ["parse", "epocpp"],
            ["parse", "epocpp", "small"],
            ["parse", "epocpp", "backends", "variants"],
            ["parse", "epocpp", "backends", "small", "--format", "json"],
        ):
            with self.subTest(f_argv=f_argv), self.assertRaises(ParseCliParseError):
                parseParseArguments(f_argv)
        f_req = parseArchiveArguments(["archive", "epocpp", "large", "--source", "/r"])
        self.assertEqual((f_req.target, f_req.scale), ("epocpp", "large"))
        with self.assertRaises(ArchiveCliParseError):
            parseArchiveArguments(["archive", "epocpp", "variants"])
        cmp_req = parseCompareArguments(
            [
                "compare",
                "epocpp",
                "/a/b",
                "--metrics",
                "runtime,cost",
                "--stripes",
                "16",
                "--block",
                "8M",
            ]
        )
        self.assertEqual(cmp_req.metrics, ("runtime", "cost"))
        with self.assertRaises(CompareCliParseError):
            parseCompareArguments(["compare", "nodes", "/a/b", "runtime"])
        with self.assertRaises(CompareCliParseError):
            parseCompareArguments(["compare", "epocpp", "/a/b", "--metrics", "speed"])

    def testArchiveEpocppNeedsAnArmRunRoot(self) -> None:
        f_req = parseArchiveArguments(["archive", "epocpp", "small"])
        f_err = io.StringIO()
        with patch("sys.stderr", f_err), patch("sys.stdout", io.StringIO()):
            self.assertEqual(main.ArchiveMain(f_request=f_req).run(), 1)
        self.assertIn("--source", f_err.getvalue())

        with tempfile.TemporaryDirectory() as f_tmp:
            f_bad = os.path.join(f_tmp, "bad.csv")
            with open(f_bad, "w", encoding="utf-8") as f_f:
                f_f.write("A,B,C\n1,2,3\n")
            with self.assertRaises(ValueError):
                epocppreport.readReport(f_bad)

            f_arm_dir = os.path.join(f_tmp, "outputs-epocpp-native")
            os.makedirs(f_arm_dir)
            self.assertEqual(
                epocppreport.timeSeries(f_arm_dir, "cost", 4, "1M"), ([], [])
            )
            self.assertEqual(
                epocppreport.timeSeries(f_arm_dir, "write", 4, "1M"), ([], [])
            )

            f_cost = os.path.join(f_tmp, epocppreport.COST_REPORT_FILE)
            with open(f_cost, "w", encoding="utf-8") as f_f:
                f_f.write(",".join(epocppreport.COST_HEADER) + "\n")
                f_f.write("2,4,1M,posix,1.5,1.0,0.5\n")
                f_f.write("4,4,1M,native,1.3,1.0,0.3\n")
            self.assertEqual(
                epocppreport.timeSeries(f_arm_dir, "cost", 4, "1M"), ([4], [0.3])
            )

        f_rect_deck = (
            "nx = 128\nny = 64\nnppc = 64\nnsteps = 10\n"
            "nstep_snapshot = 1\ndump_first = T\ndump_last = F\nbegin:species\n"
        )
        self.assertEqual(
            epocppreport.deckPayloadBytes(f_rect_deck), 1 * 128 * 64 * 64 * 48 * 11
        )
        for f_bad_deck in (
            f_rect_deck.replace("ny = 64", "ny = bad"),
            f_rect_deck.replace("ny = 64", "ny = 0"),
            f_rect_deck.replace("nx = 128", "nx = 0"),
            f_rect_deck.replace("ny = 64\n", ""),
        ):
            self.assertIsNone(epocppreport.deckPayloadBytes(f_bad_deck))
        self.assertEqual(epocppreport._dataCheck(None, 1024, False), "unknown")


if __name__ == "__main__":
    unittest.main()
