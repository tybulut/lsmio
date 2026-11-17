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

from pathlib import Path
import unittest

from lsmiotool.lib.cli import (
    CliParseError,
    RunCliParseError,
    RunCliParser,
    parseRunArguments,
)
from lsmiotool.lib.run import RunRequest
from lsmiotool.lib.site import StorageClass
from lsmiotool.lib.variants import UnknownVariantError, VariantCatalogue


class RunCliParserTest(unittest.TestCase):
    """Unit tests for pure approved run CLI parser and exceptions."""

    def testCanonicalAndGlobalSsdEqual(self) -> None:
        """Validates that global --ssd before run and trailing --ssd produce identical RunRequest objects."""
        # 1. Trailing --ssd without leading 'run'
        f_req1 = parseRunArguments(["ior", "local", "--ssd"])
        # 2. Trailing --ssd with leading 'run'
        f_req2 = parseRunArguments(["run", "ior", "local", "--ssd"])
        # 3. Global --ssd before 'run'
        f_req3 = parseRunArguments(["--ssd", "run", "ior", "local"])
        # 4. f_global_ssd=True flag
        f_req4 = parseRunArguments(["ior", "local"], f_global_ssd=True)
        # 5. Direct RunCliParser.parse call
        f_req5 = RunCliParser.parse(["ior", "local", "--ssd"])

        # An ior scaling run runs the default IOR setups like backends
        f_expected = RunRequest(
            f_target="ior",
            f_scale="local",
            f_mode="backends",
            f_ssd=True,
            f_setup=None,
        )

        self.assertEqual(f_req1, f_expected)
        self.assertEqual(f_req2, f_expected)
        self.assertEqual(f_req3, f_expected)
        self.assertEqual(f_req4, f_expected)
        self.assertEqual(f_req5, f_expected)

        # All requests must have SSD storage class
        self.assertTrue(f_req1.ssd)
        self.assertTrue(f_req1.is_ssd)
        self.assertEqual(f_req1.storage, StorageClass.SSD)

    def testHddDefaultsAndSetups(self) -> None:
        """Validates default HDD storage class and custom setup values across targets."""
        # IOR with default HDD and custom setup
        f_req_ior = parseRunArguments(["ior", "small", "--setup", "hdf5"])
        self.assertFalse(f_req_ior.ssd)
        self.assertFalse(f_req_ior.is_ssd)
        self.assertEqual(f_req_ior.storage, StorageClass.HDD)
        self.assertEqual(f_req_ior.target, "ior")
        self.assertEqual(f_req_ior.scale, "small")
        self.assertEqual(f_req_ior.setup, "HDF5")

        # LSMIO with default HDD and custom setup
        f_req_lsmio = parseRunArguments(["lsmio", "bake", "--setup", "native"])
        self.assertFalse(f_req_lsmio.ssd)
        self.assertEqual(f_req_lsmio.storage, StorageClass.HDD)
        self.assertEqual(f_req_lsmio.target, "lsmio")
        self.assertEqual(f_req_lsmio.scale, "bake")
        self.assertEqual(f_req_lsmio.setup, "NATIVE")

        # LMP with default HDD and custom setup
        f_req_lmp = parseRunArguments(["lmp", "local", "--setup", "fs"])
        self.assertFalse(f_req_lmp.ssd)
        self.assertEqual(f_req_lmp.storage, StorageClass.HDD)
        self.assertEqual(f_req_lmp.target, "lmp")
        self.assertEqual(f_req_lmp.scale, "local")
        self.assertEqual(f_req_lmp.setup, "FS")

        # Plain HDD invocation with no setup
        f_req_plain = parseRunArguments(["ior", "large"])
        self.assertFalse(f_req_plain.ssd)
        self.assertEqual(f_req_plain.storage, StorageClass.HDD)
        self.assertIsNone(f_req_plain.setup)

    def testTrailingOptionOrders(self) -> None:
        """Validates trailing options in both orders (--ssd --setup <name> and --setup <name> --ssd)."""
        # Order 1: --ssd then --setup <name>
        f_req_order1 = parseRunArguments(
            ["ior", "small", "--ssd", "--setup", "collective"]
        )
        # Order 2: --setup <name> then --ssd
        f_req_order2 = parseRunArguments(
            ["ior", "small", "--setup", "collective", "--ssd"]
        )
        # With leading 'run'
        f_req_order3 = parseRunArguments(
            ["run", "ior", "small", "--ssd", "--setup", "collective"]
        )
        f_req_order4 = parseRunArguments(
            ["run", "ior", "small", "--setup", "collective", "--ssd"]
        )

        # --setup runs that IOR setup alone
        f_expected = RunRequest(
            f_target="ior",
            f_scale="small",
            f_mode="backends",
            f_backends=("collective",),
            f_ssd=True,
            f_setup="COLLECTIVE",
        )

        self.assertEqual(f_req_order1, f_expected)
        self.assertEqual(f_req_order2, f_expected)
        self.assertEqual(f_req_order3, f_expected)
        self.assertEqual(f_req_order4, f_expected)

    def testSetupEqualsAlwaysRejected(self) -> None:
        """Asserts --setup=<val> syntax is rejected with RunCliParseError."""
        f_rejected_argvs = [
            ["ior", "local", "--setup=BASE"],
            ["ior", "local", "--setup="],
            ["run", "ior", "local", "--setup=BASE"],
            ["--setup=BASE", "run", "ior", "local"],
            ["run", "--setup=BASE", "ior", "local"],
            ["run", "ior", "--setup=BASE", "local"],
            ["ior", "--setup=BASE", "local"],
            ["ior", "local", "--ssd", "--setup=BASE"],
            ["ior", "local", "--setup=BASE", "--ssd"],
        ]

        for f_argv in f_rejected_argvs:
            with self.assertRaises(RunCliParseError, msg=f"Failed to reject: {f_argv}"):
                parseRunArguments(f_argv)
            with self.assertRaises(CliParseError):
                parseRunArguments(f_argv)

    def testSetupOutsideOrMisplacedRejected(self) -> None:
        """Asserts --setup between positionals or before run is rejected."""
        f_misplaced_argvs = [
            # Before 'run'
            ["--setup", "BASE", "run", "ior", "local"],
            # Between 'run' and benchmark
            ["run", "--setup", "BASE", "ior", "local"],
            # Between benchmark and scale
            ["run", "ior", "--setup", "BASE", "local"],
            ["ior", "--setup", "BASE", "local"],
            # Before benchmark without 'run'
            ["--setup", "BASE", "ior", "local"],
            # Misplaced --ssd between positionals
            ["run", "ior", "--ssd", "local"],
            ["ior", "--ssd", "local"],
            # Misplaced --ssd before positionals
            ["--ssd", "ior", "local"],
            ["run", "--ssd", "ior", "local"],
        ]

        for f_argv in f_misplaced_argvs:
            with self.assertRaises(
                RunCliParseError, msg=f"Failed to reject misplaced: {f_argv}"
            ):
                parseRunArguments(f_argv)

    def testDuplicatesMissingUnknownExtraArity(self) -> None:
        """Asserts rejection of duplicate flags, missing arguments, unknown options, and extra arity."""
        # 1. Duplicate --ssd
        f_dup_ssd = [
            ["ior", "local", "--ssd", "--ssd"],
            ["run", "ior", "local", "--ssd", "--ssd"],
            ["--ssd", "--ssd", "run", "ior", "local"],
        ]
        for f_argv in f_dup_ssd:
            with self.assertRaises(
                RunCliParseError, msg=f"Failed to reject duplicate ssd: {f_argv}"
            ):
                parseRunArguments(f_argv)

        # Global SSD + trailing SSD
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["ior", "local", "--ssd"], f_global_ssd=True)
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["--ssd", "run", "ior", "local", "--ssd"])

        # 2. Duplicate --setup
        f_dup_setup = [
            ["ior", "local", "--setup", "BASE", "--setup", "HDF5"],
            ["run", "ior", "local", "--setup", "BASE", "--setup", "BASE"],
        ]
        for f_argv in f_dup_setup:
            with self.assertRaises(
                RunCliParseError, msg=f"Failed to reject duplicate setup: {f_argv}"
            ):
                parseRunArguments(f_argv)

        # 3. Missing arguments
        f_missing_args = [
            [],
            ["run"],
            ["ior"],
            ["run", "ior"],
        ]
        for f_argv in f_missing_args:
            with self.assertRaises(
                RunCliParseError, msg=f"Failed to reject missing args: {f_argv}"
            ):
                parseRunArguments(f_argv)

        # 4. Missing value after --setup
        f_missing_setup_val = [
            ["ior", "local", "--setup"],
            ["run", "ior", "local", "--setup"],
            ["ior", "local", "--setup", "--ssd"],
            ["run", "ior", "local", "--setup", "--ssd"],
            ["ior", "local", "--setup", ""],
            ["ior", "local", "--setup", "   "],
        ]
        for f_argv in f_missing_setup_val:
            with self.assertRaises(
                RunCliParseError, msg=f"Failed to reject missing setup value: {f_argv}"
            ):
                parseRunArguments(f_argv)

        # 5. Unknown options and flags
        f_unknown_opts = [
            ["ior", "local", "--foo"],
            ["ior", "local", "-x"],
            ["--unknown", "run", "ior", "local"],
            ["run", "ior", "local", "--bar", "baz"],
        ]
        for f_argv in f_unknown_opts:
            with self.assertRaises(
                RunCliParseError, msg=f"Failed to reject unknown option: {f_argv}"
            ):
                parseRunArguments(f_argv)

        # 6. Extra trailing positional arguments
        f_extra_pos = [
            ["ior", "local", "extra"],
            ["run", "ior", "local", "extra"],
            ["ior", "local", "--ssd", "extra"],
            ["ior", "local", "--setup", "BASE", "extra"],
        ]
        for f_argv in f_extra_pos:
            with self.assertRaises(
                RunCliParseError, msg=f"Failed to reject extra positional: {f_argv}"
            ):
                parseRunArguments(f_argv)

        # 7. Invalid benchmark and scale names
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["invalid_bm", "local"])
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["ior", "invalid_scale"])

        # 8. Invalid argument types
        with self.assertRaises(RunCliParseError):
            parseRunArguments(None)  # type: ignore
        with self.assertRaises(RunCliParseError):
            parseRunArguments("ior local")  # type: ignore
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["ior", 123])  # type: ignore
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["ior", "local"], f_global_ssd="not_bool")  # type: ignore

    def testCaseCanonicalization(self) -> None:
        """Asserts case canonicalization for target, scale, and setup."""
        f_req = parseRunArguments(["IOR", "LOCAL", "--setup", "hdf5", "--ssd"])
        self.assertEqual(f_req.target, "ior")
        self.assertEqual(f_req.scale, "local")
        self.assertEqual(f_req.setup, "HDF5")
        self.assertTrue(f_req.ssd)

        f_req2 = parseRunArguments(["LsMiO", "SmAlL", "--setup", "native"])
        self.assertEqual(f_req2.target, "lsmio")
        self.assertEqual(f_req2.scale, "small")
        self.assertEqual(f_req2.setup, "NATIVE")

        f_req3 = parseRunArguments(["LMP", "BAKE", "--setup", "lsmio-mmap"])
        self.assertEqual(f_req3.target, "lmp")
        self.assertEqual(f_req3.scale, "bake")
        self.assertEqual(f_req3.setup, "LSMIO-MMAP")

    def testInputListNotMutated(self) -> None:
        """Asserts that the passed input list is not modified (pure function)."""
        f_input = ["ior", "local", "--ssd", "--setup", "BASE"]
        f_input_copy = list(f_input)
        f_req = parseRunArguments(f_input)
        self.assertEqual(f_input, f_input_copy)
        self.assertEqual(f_req.target, "ior")
        self.assertEqual(f_req.scale, "local")
        self.assertTrue(f_req.ssd)
        self.assertEqual(f_req.setup, "BASE")

    def testVariantsScaleTokenAndLegacyAlias(self) -> None:
        """Asserts 'variants' is the canonical scale token and 'baseline' still aliases to it."""
        f_req = parseRunArguments(["lsmio", "variants"])
        self.assertEqual(f_req.scale, "variants")

        f_req_variant = parseRunArguments(["lsmio", "variants", "no-footer"])
        self.assertEqual(f_req_variant.scale, "variants")
        self.assertEqual(f_req_variant.variant, "no-footer")

        f_req_legacy = parseRunArguments(["lsmio", "baseline"])
        self.assertEqual(f_req_legacy.scale, f_req.scale)

    def testBaselineScaleWithoutVariant(self) -> None:
        """Tasks 2.3.1: Asserts baseline scale parsing without variant key."""
        f_req = parseRunArguments(["lsmio", "baseline"])
        self.assertEqual(f_req.target, "lsmio")
        self.assertEqual(f_req.scale, "variants")
        self.assertIsNone(f_req.variant)
        self.assertFalse(f_req.ssd)
        self.assertIsNone(f_req.setup)

        f_req_cmd = parseRunArguments(["run", "lsmio", "baseline"])
        self.assertEqual(f_req_cmd.target, "lsmio")
        self.assertEqual(f_req_cmd.scale, "variants")
        self.assertIsNone(f_req_cmd.variant)

        f_req_ssd = parseRunArguments(["lsmio", "baseline", "--ssd"])
        self.assertEqual(f_req_ssd.target, "lsmio")
        self.assertEqual(f_req_ssd.scale, "variants")
        self.assertIsNone(f_req_ssd.variant)
        self.assertTrue(f_req_ssd.ssd)

        f_req_setup = parseRunArguments(["lsmio", "baseline", "--setup", "native"])
        self.assertEqual(f_req_setup.target, "lsmio")
        self.assertEqual(f_req_setup.scale, "variants")
        self.assertIsNone(f_req_setup.variant)
        self.assertEqual(f_req_setup.setup, "NATIVE")

    def testBaselineScaleWithVariant(self) -> None:
        """Tasks 2.3.2: Asserts baseline scale parsing with positional variant key."""
        f_req1 = parseRunArguments(["lsmio", "baseline", "mmap-btree"])
        self.assertEqual(f_req1.target, "lsmio")
        self.assertEqual(f_req1.scale, "variants")
        self.assertEqual(f_req1.variant, "mmap-btree")
        self.assertFalse(f_req1.ssd)

        f_req2 = parseRunArguments(["run", "lsmio", "baseline", "no-footer"])
        self.assertEqual(f_req2.target, "lsmio")
        self.assertEqual(f_req2.scale, "variants")
        self.assertEqual(f_req2.variant, "no-footer")

        f_req3 = parseRunArguments(["lsmio", "baseline", "wbuf-512m"])
        self.assertEqual(f_req3.target, "lsmio")
        self.assertEqual(f_req3.scale, "variants")
        self.assertEqual(f_req3.variant, "wbuf-512m")

    def testBaselineScaleWithVariantAndOptions(self) -> None:
        """Tasks 2.3.2: Asserts baseline scale with variant followed by options."""
        f_req = parseRunArguments(
            ["lsmio", "baseline", "wbuf-512m", "--ssd", "--setup", "NATIVE"]
        )
        self.assertEqual(f_req.target, "lsmio")
        self.assertEqual(f_req.scale, "variants")
        self.assertEqual(f_req.variant, "wbuf-512m")
        self.assertTrue(f_req.ssd)
        self.assertEqual(f_req.setup, "NATIVE")

        f_req2 = parseRunArguments(
            [
                "--ssd",
                "run",
                "lsmio",
                "baseline",
                "prealloc-vsort",
                "--setup",
                "ROCKSDB",
            ]
        )
        self.assertEqual(f_req2.target, "lsmio")
        self.assertEqual(f_req2.scale, "variants")
        self.assertEqual(f_req2.variant, "prealloc-vsort")
        self.assertTrue(f_req2.ssd)
        self.assertEqual(f_req2.setup, "ROCKSDB")

    def testBaselineDefaultAndBaseVariantsCanonicalized(self) -> None:
        """Tasks 2.3.2: Asserts default and base variant tokens canonicalize to None."""
        f_req_default = parseRunArguments(["lsmio", "baseline", "default"])
        self.assertIsNone(f_req_default.variant)

        f_req_base = parseRunArguments(["lsmio", "baseline", "base"])
        self.assertIsNone(f_req_base.variant)

        f_req_native_base = parseRunArguments(["lsmio", "baseline", "native-base"])
        self.assertIsNone(f_req_native_base.variant)

        # Two-segment '<backend>-m-' prefixes are gone with the -M setups
        with self.assertRaises(UnknownVariantError):
            parseRunArguments(["lsmio", "baseline", "native-m-base"])

    def testBaselineUnknownVariantFailFast(self) -> None:
        """Tasks 2.3.3: Asserts unrecognized variant keys fail fast raising UnknownVariantError."""
        with self.assertRaises(UnknownVariantError) as f_ctx:
            parseRunArguments(["lsmio", "baseline", "invalid_variant"])
        self.assertIsInstance(f_ctx.exception, CliParseError)
        self.assertEqual(f_ctx.exception.variant, "invalid_variant")

        with self.assertRaises(UnknownVariantError):
            parseRunArguments(["lsmio", "baseline", "footer-unknown"])

        # Retired variants only re-enabled engine defaults and can no longer be run
        for f_retired in ("footer", "manoff", "footer-btree", "manoff-pool-8"):
            with self.assertRaises(UnknownVariantError) as f_ctx_retired:
                parseRunArguments(["lsmio", "baseline", f_retired])
            self.assertEqual(f_ctx_retired.exception.variant, f_retired)

    def testNonBaselinePositionalVariantRejected(self) -> None:
        """Tasks 2.3.4 (INV-ARCH-2): Asserts positional variants for legacy scales are strictly rejected."""
        for f_scale in ("local", "bake", "small", "large"):
            with self.assertRaises(RunCliParseError) as f_ctx:
                parseRunArguments(["lsmio", f_scale, "no-footer"])
            self.assertIn("Unexpected extra positional argument", str(f_ctx.exception))

    def testNonLsmioBenchmarkVariantRejected(self) -> None:
        """Tasks 2.3.5 (INV-ARCH-3): Asserts positional variants on non-lsmio benchmarks are strictly rejected."""
        with self.assertRaises(RunCliParseError) as f_ctx_ior:
            parseRunArguments(["ior", "baseline", "no-footer"])
        self.assertIn(
            "variants are supported exclusively for 'lsmio'", str(f_ctx_ior.exception)
        )

        with self.assertRaises(RunCliParseError) as f_ctx_lmp:
            parseRunArguments(["lmp", "baseline", "no-footer"])
        self.assertIn(
            "variants are supported exclusively for 'lsmio'", str(f_ctx_lmp.exception)
        )

    def testBaselineIorAndLmpAllowedWithoutVariant(self) -> None:
        """Tasks 2.3.5: Asserts baseline scale is accepted for IOR and LMP when variant is omitted."""
        f_req_ior = parseRunArguments(["ior", "baseline", "--ssd"])
        self.assertEqual(f_req_ior.target, "ior")
        self.assertEqual(f_req_ior.scale, "variants")
        self.assertIsNone(f_req_ior.variant)
        self.assertTrue(f_req_ior.ssd)

        f_req_lmp = parseRunArguments(["lmp", "baseline", "--setup", "LSMIO"])
        self.assertEqual(f_req_lmp.target, "lmp")
        self.assertEqual(f_req_lmp.scale, "variants")
        self.assertIsNone(f_req_lmp.variant)
        self.assertEqual(f_req_lmp.setup, "LSMIO")

    def testBaselineScaleWithCommaSeparatedVariants(self) -> None:
        """Task 2.5.1: Asserts comma-separated variants are parsed into variants tuple and auto-archive is enabled."""
        f_req = parseRunArguments(["lsmio", "baseline", "no-footer,no-manoff,autotune"])
        self.assertEqual(f_req.variants, ("no-footer", "no-manoff", "autotune"))
        self.assertEqual(f_req.variant, "no-footer")
        self.assertIsNone(f_req.archive)
        self.assertTrue(f_req.effective_archive)
        self.assertFalse(f_req.resume)

    def testBaselineScaleWithMostKeyword(self) -> None:
        """Asserts 'most' keyword expands to all 28 canonical matrix variants with auto-archive enabled."""
        f_req = parseRunArguments(["lsmio", "baseline", "most"])
        self.assertEqual(len(f_req.variants), 28)
        self.assertIsNone(f_req.variants[0])  # default/base variant
        self.assertEqual(f_req.variants[1], "vsort")
        self.assertEqual(f_req.variants[-1], "autotune")
        self.assertIsNone(f_req.variant)
        self.assertTrue(f_req.effective_archive)

    def testVariantsScaleWithMostAndNewVariants(self) -> None:
        """Asserts 'run lsmio variants most' expands to 28 entries in canonical order with pool-0 and wbufnum-1, and the two new keys parse alone."""
        f_req = parseRunArguments(["lsmio", "variants", "most"])
        self.assertEqual(len(f_req.variants), 28)
        names = [f_v if f_v is not None else "default" for f_v in f_req.variants]
        self.assertEqual(tuple(names), VariantCatalogue.canonicalVariants())
        self.assertEqual(names[names.index("wbuf-32m") + 1], "wbufnum-1")
        self.assertEqual(names[names.index("pool-8") + 1], "pool-0")

        f_req_new = parseRunArguments(["lsmio", "variants", "pool-0,wbufnum-1"])
        self.assertEqual(f_req_new.scale, "variants")
        self.assertEqual(list(f_req_new.variants), ["pool-0", "wbufnum-1"])

    def testBaselineScaleWithAllKeyword(self) -> None:
        """Asserts 'all' keyword expands to all registered matrix variants with auto-archive enabled."""
        f_req = parseRunArguments(["lsmio", "baseline", "all"])
        all_vars = VariantCatalogue.allVariants()
        self.assertEqual(len(f_req.variants), len(all_vars))
        self.assertEqual(len(f_req.variants), 28)
        self.assertEqual(all_vars, VariantCatalogue.mostVariants())
        self.assertIsNone(f_req.variants[0])  # default/base variant
        self.assertEqual(f_req.variants[1], "vsort")
        self.assertEqual(f_req.variants[-1], "autotune")
        for key in ("shift", "page-cache", "page-cache-shift"):
            self.assertNotIn(key, f_req.variants)
        self.assertIsNone(f_req.variant)
        self.assertTrue(f_req.effective_archive)

    def testVariantsScaleWithMeasurementVariants(self) -> None:
        """Asserts the shift and page-cache arms are accepted by name on the variants scale (INV-24)."""
        f_req = parseRunArguments(
            ["lsmio", "variants", "shift,page-cache,page-cache-shift"]
        )
        self.assertEqual(f_req.scale, "variants")
        self.assertEqual(f_req.variants, ("shift", "page-cache", "page-cache-shift"))

    def testArchiveOptionFlags(self) -> None:
        """Task 2.5.3: Asserts --archive and --no-archive flags, conflict detection, and duplicate detection."""
        f_req_arch = parseRunArguments(["lsmio", "baseline", "no-footer", "--archive"])
        self.assertTrue(f_req_arch.archive)
        self.assertTrue(f_req_arch.effective_archive)

        f_req_no_arch = parseRunArguments(
            ["lsmio", "baseline", "no-footer,no-manoff", "--no-archive"]
        )
        self.assertFalse(f_req_no_arch.archive)
        self.assertFalse(f_req_no_arch.effective_archive)

        with self.assertRaises(RunCliParseError) as f_ctx_conflict:
            parseRunArguments(
                ["lsmio", "baseline", "no-footer", "--archive", "--no-archive"]
            )
        self.assertIn(
            "Cannot specify both '--archive' and '--no-archive'",
            str(f_ctx_conflict.exception),
        )

        # Repeating a flag is harmless, as in bmtool
        self.assertTrue(
            parseRunArguments(
                ["lsmio", "baseline", "no-footer", "--archive", "--archive"]
            ).archive
        )

    def testScalingRunsRejectArchiveOptions(self) -> None:
        """Plain scaling runs accept only --ssd/--fast (and --setup); archive,
        resume, destination and walltime options belong to variants and backends runs."""
        for f_opts in (
            ["--archive"],
            ["--no-archive"],
            ["--resume"],
            ["--dest", "/tmp/x"],
            ["--time", "5"],
        ):
            for f_target, f_scale in (
                ("lsmio", "small"),
                ("lmp", "bake"),
            ):
                with self.assertRaises(RunCliParseError) as f_ctx:
                    parseRunArguments([f_target, f_scale] + f_opts, f_environ={})
                self.assertIn("not supported", str(f_ctx.exception))
        self.assertTrue(
            parseRunArguments(["lsmio", "small", "--ssd", "--fast"], f_environ={}).fast
        )
        self.assertTrue(
            parseRunArguments(
                ["lsmio", "backends", "small", "--resume", "--time", "5"], f_environ={}
            ).resume
        )
        self.assertTrue(
            parseRunArguments(["ior", "variants", "--resume"], f_environ={}).resume
        )
        # ior scaling runs are archived like backends
        self.assertTrue(
            parseRunArguments(
                ["ior", "local", "--resume", "--time", "5", "--no-archive"],
                f_environ={},
            ).resume
        )

    def testIorScalingRunsAreBackendsOfSetups(self) -> None:
        """'run ior <scale> [<ior setups>]': one arm per IOR setup, as in backends mode."""
        f_req = parseRunArguments(["ior", "small"], f_environ={})
        self.assertEqual(f_req.mode, "backends")
        self.assertEqual(
            f_req.backends, ("base", "collective", "hdf5", "hdf5-collective")
        )
        self.assertIsNone(f_req.setup)

        f_req = parseRunArguments(["ior", "small", "HDF5,base", "--ssd"], f_environ={})
        self.assertEqual(f_req.backends, ("hdf5", "base"))
        self.assertTrue(f_req.ssd)

        f_req = parseRunArguments(["ior", "bake", "--setup", "hdf5-c"], f_environ={})
        self.assertEqual(f_req.backends, ("hdf5-collective",))
        self.assertEqual(f_req.setup, "HDF5-C")
        # --setup takes the setup list's tokens too
        for f_tok, f_arm, f_setup in (
            ("hdf5-collective", "hdf5-collective", "HDF5-C"),
            ("ior", "base", "BASE"),
        ):
            f_req = parseRunArguments(["ior", "bake", "--setup", f_tok], f_environ={})
            self.assertEqual((f_req.backends, f_req.setup), ((f_arm,), f_setup))

        # The variants scale stays a single, unarchived IOR run
        f_req = parseRunArguments(["ior", "variants"], f_environ={})
        self.assertEqual(f_req.mode, "standard")
        self.assertIsNone(f_req.backends)

        # BM_SETUP is bmtool's LSMIO setup: it never picks the IOR arms
        f_req = parseRunArguments(["ior", "small"], f_environ={"BM_SETUP": "ROCKSDB"})
        self.assertIsNone(f_req.setup)
        self.assertEqual(len(f_req.backends), 4)

        for f_argv, f_msg in (
            (["ior", "small", "posix"], "Invalid IOR setup"),
            (["ior", "small", ","], "cannot be empty"),
            (["ior", "small", "base", "--setup", "HDF5"], "both"),
            (["ior", "small", "base,ior"], "listed twice"),
            (["ior", "small", "hdf5-c,hdf5-collective"], "listed twice"),
            (["ior", "small", "--setup", "BOGUS"], "Unsupported IOR setup"),
            (["ior", "variants", "base"], "variant"),
        ):
            with self.subTest(argv=f_argv):
                with self.assertRaises(RunCliParseError) as f_ctx:
                    parseRunArguments(f_argv, f_environ={})
                self.assertIn(f_msg, str(f_ctx.exception))

    def testBmtoolEnvironmentDefaults(self) -> None:
        """BM_SETUP picks the setup and BM_WALLHOUR the walltime when the options are absent."""
        f_req = parseRunArguments(
            ["lsmio", "small"], f_environ={"BM_SETUP": "rocksdb", "BM_WALLHOUR": "7"}
        )
        self.assertEqual(f_req.setup, "ROCKSDB")
        self.assertEqual(f_req.wallhour, 7)
        self.assertEqual(
            parseRunArguments(
                ["lsmio", "small"], f_environ={"BM_WALLHOUR": "99"}
            ).wallhour,
            48,
        )
        # Explicit options win, as BM_WALLHOUR_OVERRIDE does in bmtool
        f_req = parseRunArguments(
            ["lsmio", "variants", "--setup", "ADIOS", "--time", "3"],
            f_environ={"BM_SETUP": "ROCKSDB", "BM_WALLHOUR": "7"},
        )
        self.assertEqual(f_req.setup, "ADIOS")
        self.assertEqual(f_req.wallhour, 3)
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["lsmio", "small"], f_environ={"BM_WALLHOUR": "abc"})
        # A removed '-M' setup is rejected from --setup or BM_SETUP
        for f_argv, f_env in (
            (["lsmio", "small", "--setup", "NATIVE-M"], {}),
            (["lsmio", "small", "--setup", "adios-m"], {}),
            (["lsmio", "small"], {"BM_SETUP": "rocksdb-m"}),
        ):
            with self.subTest(argv=f_argv, env=f_env):
                with self.assertRaises(RunCliParseError):
                    parseRunArguments(f_argv, f_environ=f_env)
        # BM_SETUP is lsmio's: the ior and lmp setups are fixed by the benchmark
        for f_target in ("ior", "lmp"):
            self.assertIsNone(
                parseRunArguments(
                    [f_target, "local"], f_environ={"BM_SETUP": "NATIVE"}
                ).setup
            )

    def testResumeOptionFlag(self) -> None:
        """Task 2.5.4: Asserts --resume flag sets resume=True; repeating it is harmless."""
        f_req = parseRunArguments(["lsmio", "baseline", "no-footer", "--resume"])
        self.assertTrue(f_req.resume)
        self.assertTrue(
            parseRunArguments(
                ["lsmio", "baseline", "no-footer", "--resume", "--resume"]
            ).resume
        )

    def testOutDirOptionFlags(self) -> None:
        """Task 2.5.5: Asserts --out-dir, --output-dir, and --dest aliases populate out_dir."""
        f_expected = str(Path("/tmp/my-lsmio-archive").resolve())
        for f_flag in ("--out-dir", "--output-dir", "--dest"):
            f_req = parseRunArguments(
                ["lsmio", "baseline", "no-footer", f_flag, "/tmp/my-lsmio-archive"]
            )
            self.assertEqual(f_req.out_dir, f_expected)

        with self.assertRaises(RunCliParseError) as f_ctx_missing:
            parseRunArguments(["lsmio", "baseline", "no-footer", "--out-dir"])
        self.assertIn(
            "Missing value after '--out-dir' option", str(f_ctx_missing.exception)
        )

    def testOutDirEqualsSyntaxRejected(self) -> None:
        """Task 2.5.6: Asserts syntax with '=' delimiter is rejected for all destination and archive flags."""
        with self.assertRaises(RunCliParseError) as f_ctx_out:
            parseRunArguments(["lsmio", "baseline", "no-footer", "--out-dir=/tmp/test"])
        self.assertIn("is not supported", str(f_ctx_out.exception))

        with self.assertRaises(RunCliParseError) as f_ctx_dest:
            parseRunArguments(["lsmio", "baseline", "no-footer", "--dest=/tmp/test"])
        self.assertIn("is not supported", str(f_ctx_dest.exception))

    def testRunHelpDisplaysMultiVariantAndOptions(self) -> None:
        """Task 2.5.7: Asserts --help text contains multi-variant and options documentation."""
        from lsmiotool.lib.cli import LSMIOTOOL_HELP, RUN_HELP_TEXT

        self.assertIn("--archive", RUN_HELP_TEXT)
        self.assertIn("--no-archive", RUN_HELP_TEXT)
        self.assertIn("--resume", RUN_HELP_TEXT)
        self.assertIn("--out-dir", RUN_HELP_TEXT)
        self.assertIn("--time", RUN_HELP_TEXT)
        self.assertIn("--fast", RUN_HELP_TEXT)
        self.assertIn(
            "lsmiotool run lsmio backends <scale> [<backends>] [--shift]",
            RUN_HELP_TEXT,
        )
        self.assertIn("outputs-<arm>-shift/<nodes>", RUN_HELP_TEXT)

    def testShiftOption(self) -> None:
        """--shift is a flag of 'run lsmio backends' only: accepted there (with or without
        a backend list, anywhere among the options), refused for every other run form, when
        repeated and with a value."""
        self.assertFalse(parseRunArguments(["lsmio", "backends", "bake"]).shift)
        req = parseRunArguments(["lsmio", "backends", "bake", "--shift"])
        self.assertTrue(req.shift)
        self.assertEqual(req.backends, ("adios2", "native", "plugin", "rocksdb"))
        self.assertTrue(req.toDict()["shift"])
        req = parseRunArguments(
            ["lsmio", "backends", "bake", "native,adios2-sync", "--shift", "--fast"]
        )
        self.assertEqual((req.shift, req.fast), (True, True))
        self.assertEqual(req.backends, ("native", "adios2-sync"))

        for f_argv in (
            ["lsmio", "small", "--shift"],
            ["lsmio", "variants", "btree", "--shift"],
            ["ior", "bake", "--shift"],
            ["epocpp", "backends", "bake", "--shift"],
            ["lmp", "local", "--shift"],
        ):
            with self.subTest(argv=f_argv):
                with self.assertRaisesRegex(
                    RunCliParseError, "--shift is supported only for 'lsmio backends'"
                ):
                    parseRunArguments(f_argv)
        with self.assertRaisesRegex(RunCliParseError, "Duplicate '--shift'"):
            parseRunArguments(["lsmio", "backends", "bake", "--shift", "--shift"])
        with self.assertRaisesRegex(RunCliParseError, "is not supported"):
            parseRunArguments(["lsmio", "backends", "bake", "--shift=true"])

    def testFastOptionParsing(self) -> None:
        """Asserts --fast option parses correctly, defaults to False, and sets fast / is_fast."""
        req_default = parseRunArguments(["lsmio", "small"])
        self.assertFalse(req_default.fast)
        self.assertFalse(req_default.is_fast)

        req_fast = parseRunArguments(["lsmio", "small", "--fast"])
        self.assertTrue(req_fast.fast)
        self.assertTrue(req_fast.is_fast)

        req_ior = parseRunArguments(["ior", "bake", "--fast"])
        self.assertTrue(req_ior.fast)

        req_lmp = parseRunArguments(["lmp", "local", "--fast"])
        self.assertTrue(req_lmp.fast)

        req_backends = parseRunArguments(["lsmio", "backends", "small", "--fast"])
        self.assertTrue(req_backends.fast)

        req_variants = parseRunArguments(["lsmio", "variants", "most", "--fast"])
        self.assertTrue(req_variants.fast)

    def testFastOptionDuplicateRejection(self) -> None:
        """Asserts duplicate --fast option raises RunCliParseError."""
        with self.assertRaises(RunCliParseError) as ctx:
            parseRunArguments(["lsmio", "small", "--fast", "--fast"])
        self.assertIn("Duplicate '--fast' option specified", str(ctx.exception))

        with self.assertRaises(RunCliParseError) as ctx_be:
            parseRunArguments(["lsmio", "backends", "small", "--fast", "--fast"])
        self.assertIn("Duplicate '--fast' option specified", str(ctx_be.exception))

    def testFastOptionSyntaxRejection(self) -> None:
        """Asserts equals-syntax like --fast=true raises RunCliParseError."""
        with self.assertRaises(RunCliParseError) as ctx:
            parseRunArguments(["lsmio", "small", "--fast=true"])
        self.assertIn("is not supported", str(ctx.exception))

        with self.assertRaises(RunCliParseError) as ctx_yes:
            parseRunArguments(["lsmio", "small", "--fast=yes"])
        self.assertIn("is not supported", str(ctx_yes.exception))

    def testTimeOptionFlags(self) -> None:
        """Asserts --time, --walltime, and --wallhour aliases parse integer and HH:MM:SS values."""
        for flag in ("--time", "--walltime", "--wallhour"):
            f_req = parseRunArguments(["lsmio", "baseline", "no-footer", flag, "8"])
            self.assertEqual(f_req.wallhour, 8)
            self.assertEqual(f_req.walltime, "08:00:00")

        f_req_hms = parseRunArguments(
            ["lsmio", "baseline", "no-footer", "--time", "06:30:00"]
        )
        self.assertEqual(f_req_hms.walltime, "06:30:00")

        # Duplicate detection
        with self.assertRaises(RunCliParseError) as f_ctx_dup:
            parseRunArguments(
                ["lsmio", "baseline", "no-footer", "--time", "4", "--wallhour", "8"]
            )
        self.assertIn("Duplicate walltime option specified", str(f_ctx_dup.exception))

        # Equals syntax rejection
        with self.assertRaises(RunCliParseError) as f_ctx_eq:
            parseRunArguments(["lsmio", "baseline", "no-footer", "--time=8"])
        self.assertIn("is not supported", str(f_ctx_eq.exception))

        # Invalid value rejection
        with self.assertRaises(RunCliParseError) as f_ctx_inv:
            parseRunArguments(["lsmio", "baseline", "no-footer", "--time", "invalid"])
        self.assertIn("Invalid --time/--wallhour value", str(f_ctx_inv.exception))

        with self.assertRaises(RunCliParseError) as f_ctx_zero:
            parseRunArguments(["lsmio", "baseline", "no-footer", "--time", "0"])
        self.assertIn("must be greater than 0", str(f_ctx_zero.exception))

        # Clamping to [1, 48]
        f_req_high = parseRunArguments(
            ["lsmio", "baseline", "no-footer", "--time", "60"]
        )
        self.assertEqual(f_req_high.wallhour, 48)
        self.assertEqual(f_req_high.walltime, "48:00:00")

    def testVersionedBaselineSuccess(self) -> None:
        """Validates that --versioned successfully parses under baseline and sets versioned=True."""
        req = parseRunArguments(["lsmio", "baseline", "--versioned"])
        self.assertTrue(req.versioned)
        self.assertTrue(req.is_versioned)
        self.assertEqual(req.target, "lsmio")
        self.assertEqual(req.scale, "variants")
        self.assertTrue(req.archive)

    def testVersionedAcceptsVariants(self) -> None:
        """Validates that combining --versioned with variants is supported (Variation B.1)."""
        req_single = parseRunArguments(["lsmio", "baseline", "legacy", "--versioned"])
        self.assertTrue(req_single.versioned)
        self.assertEqual(req_single.variant, "legacy")
        self.assertEqual(req_single.variants, ("legacy",))
        self.assertTrue(req_single.archive)

        req_multi = parseRunArguments(
            ["lsmio", "baseline", "no-footer,legacy", "--versioned"]
        )
        self.assertTrue(req_multi.versioned)
        self.assertEqual(req_multi.variant, "no-footer")
        self.assertEqual(req_multi.variants, ("no-footer", "legacy"))
        self.assertTrue(req_multi.archive)

    def testVersionedRejectsNonBaselineScale(self) -> None:
        """Validates that --versioned on non-baseline scale is rejected."""
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["lsmio", "small", "--versioned"])

    def testVersionedRejectsNonLsmioTarget(self) -> None:
        """Validates that --versioned on non-lsmio target is rejected."""
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["ior", "baseline", "--versioned"])

    def testVersionedRejectsDuplicateFlag(self) -> None:
        """Validates that duplicate --versioned is rejected."""
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["lsmio", "baseline", "--versioned", "--versioned"])

    def testVersionedRejectsNoArchive(self) -> None:
        """Validates that --no-archive with --versioned is rejected."""
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["lsmio", "baseline", "--versioned", "--no-archive"])

    def testBackendsModeDefaultBackends(self) -> None:
        """Validates that 'run lsmio backends <scale>' parses with default backends and mode='backends'."""
        req = parseRunArguments(["run", "lsmio", "backends", "small"])
        self.assertEqual(req.target, "lsmio")
        self.assertEqual(req.scale, "small")
        self.assertEqual(req.mode, "backends")
        self.assertEqual(req.backends, ("adios2", "native", "plugin", "rocksdb"))
        self.assertFalse(req.ssd)
        self.assertIsNone(req.setup)

        d = req.toDict()
        self.assertEqual(d["mode"], "backends")
        self.assertEqual(d["backends"], ["adios2", "native", "plugin", "rocksdb"])
        self.assertEqual(d["target"], "lsmio")
        self.assertEqual(d["scale"], "small")

    def testBackendsModeCustomBackends(self) -> None:
        """Validates that custom comma-separated backends are parsed and normalized."""
        req = parseRunArguments(["lsmio", "backends", "large", "native,rocksdb"])
        self.assertEqual(req.target, "lsmio")
        self.assertEqual(req.scale, "large")
        self.assertEqual(req.mode, "backends")
        self.assertEqual(req.backends, ("native", "rocksdb"))

        d = req.toDict()
        self.assertEqual(d["backends"], ["native", "rocksdb"])

    def testBackendsModeSyncBackends(self) -> None:
        """Each backend's -sync arm is listed like any backend; its setup is refused as a
        run's own setup (--setup or BM_SETUP)."""
        req = parseRunArguments(
            [
                "lsmio",
                "backends",
                "small",
                "adios2,adios2-sync,native-sync,plugin-sync,rocksdb-sync,leveldb-sync",
            ]
        )
        self.assertEqual(req.mode, "backends")
        self.assertEqual(
            req.backends,
            (
                "adios2",
                "adios2-sync",
                "native-sync",
                "plugin-sync",
                "rocksdb-sync",
                "leveldb-sync",
            ),
        )
        with self.assertRaisesRegex(RunCliParseError, "backends arm"):
            parseRunArguments(["lsmio", "variants", "btree", "--setup", "ADIOS-SYNC"])
        with self.assertRaisesRegex(RunCliParseError, "backends arm"):
            RunCliParser.parse(
                ["run", "lsmio", "small"], f_environ={"BM_SETUP": "native-sync"}
            )

    def testBackendsModeRocksdbPc(self) -> None:
        """rocksdb-pc is listed like any backend; its setup is refused as a run's own setup."""
        req = parseRunArguments(
            ["lsmio", "backends", "bake", "rocksdb,rocksdb-pc"]
        )
        self.assertEqual(req.mode, "backends")
        self.assertEqual(req.backends, ("rocksdb", "rocksdb-pc"))
        with self.assertRaisesRegex(RunCliParseError, "backends arm"):
            parseRunArguments(["lsmio", "variants", "btree", "--setup", "ROCKSDB-PC"])
        with self.assertRaisesRegex(RunCliParseError, "backends arm"):
            RunCliParser.parse(
                ["run", "lsmio", "small"], f_environ={"BM_SETUP": "rocksdb-pc"}
            )

    def testBackendsModeTrailingOptions(self) -> None:
        """Validates that trailing options like --ssd, --resume, --time, --out-dir are handled in backends mode."""
        req = parseRunArguments(
            [
                "lsmio",
                "backends",
                "bake",
                "adios2",
                "--ssd",
                "--resume",
                "--time",
                "12",
                "--out-dir",
                "/tmp/archive",
                "--no-archive",
            ]
        )
        self.assertEqual(req.target, "lsmio")
        self.assertEqual(req.scale, "bake")
        self.assertEqual(req.mode, "backends")
        self.assertEqual(req.backends, ("adios2",))
        self.assertTrue(req.ssd)
        self.assertTrue(req.resume)
        self.assertEqual(req.wallhour, 12)
        self.assertEqual(req.walltime, "12:00:00")
        self.assertEqual(req.out_dir, str(Path("/tmp/archive").resolve()))
        self.assertFalse(req.archive)

    def testBackendsModeDefaultBackendsWithTrailingOptions(self) -> None:
        """Validates default backends when options follow scale immediately."""
        req = parseRunArguments(["lsmio", "backends", "local", "--ssd", "--resume"])
        self.assertEqual(req.target, "lsmio")
        self.assertEqual(req.scale, "local")
        self.assertEqual(req.mode, "backends")
        self.assertEqual(req.backends, ("adios2", "native", "plugin", "rocksdb"))
        self.assertTrue(req.ssd)
        self.assertTrue(req.resume)

    def testBackendsModeInvalidScales(self) -> None:
        """Validates that invalid scales, missing scale, or baseline are rejected in backends mode."""
        # Baseline is not valid for backends mode
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["lsmio", "backends", "baseline"])

        # Unknown scale
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["lsmio", "backends", "huge"])

        # Missing scale
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["lsmio", "backends"])

        # Option before scale
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["lsmio", "backends", "--ssd"])

        # Empty backends specification
        with self.assertRaises(RunCliParseError):
            parseRunArguments(["lsmio", "backends", "small", ",,,"])


if __name__ == "__main__":
    unittest.main()
