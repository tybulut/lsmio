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
import json
import math
import os
import shutil
import tempfile
from types import SimpleNamespace
from typing import Any, Dict, List, Mapping, Optional, Tuple
import unittest
from unittest.mock import patch

from lsmiotool.lib.artifacts import ArtifactLayout, ArtifactStore, ContainmentError
from lsmiotool.lib.evidence import (
    EvidenceKind,
    EvidenceRecord,
    EvidenceStore,
    JobHandle,
)
from lsmiotool.lib import data, phasereport, runparse
from lsmiotool.lib.phasereport import PHASE_REPORT_COLUMNS
from lsmiotool.lib.profile import ProfileLoader
from lsmiotool.lib.run import (
    Combination,
    ManifestDocument,
    ManifestSerializer,
    RunPlan,
    RunPlanner,
    RunRequest,
    ScalePoint,
)
from lsmiotool.lib.runparse import (
    ArchivedArtifactLayout,
    ConsoleSummaryFormatter,
    ExtractionError,
    IOR_SUMMARY_COLUMNS,
    IorLogExtractor,
    IorReportGenerator,
    LmpLogExtractor,
    LmpReportGenerator,
    LsmioLogExtractor,
    LsmioReportGenerator,
    ReportGenerator,
    ResolvedPoint,
    ResolvedRun,
    RunParseError,
    RunRootResolutionError,
    RunRootResolver,
    extractRun,
    generateReports,
    parseFloat,
    parseInt,
)
from lsmiotool.lib.site import EnvironmentResolver
from lsmiotool.lib.state import OverallRunState, PointRunState
from lsmiotool.test.parse.PhaseReportTest import (
    ONE_MIB,
    PREFIX,
    phaseRow,
    rankLogLines,
    sampleSuite,
    timeline,
)


class RunParseTest(unittest.TestCase):
    """Unit tests covering explicit manifest-aware run root parse boundary."""

    def setUp(self) -> None:
        self.m_temp_dir = tempfile.mkdtemp(prefix="lsmiotool-runparse-test-")
        self.m_default_profile_path = os.path.normpath(
            os.path.join(
                os.path.dirname(__file__), "..", "..", "etc", "environments.json"
            )
        )
        self.m_profile_doc = ProfileLoader.load(self.m_default_profile_path)
        self.m_test_user = "alice"
        self.m_test_home = "/home/alice"
        self.m_registry = EnvironmentResolver.resolveRegistry(
            self.m_profile_doc, f_user=self.m_test_user, f_home=self.m_test_home
        )
        self.m_viking_profile = self.m_registry.getProfile("VIKING")

    def tearDown(self) -> None:
        shutil.rmtree(self.m_temp_dir, ignore_errors=True)

    def _createPlan(
        self,
        f_run_id: str,
        f_target: str = "lsmio",
        f_scale: str = "local",
        f_setup: str = "NATIVE",
        f_ssd: bool = False,
        f_variant: Optional[str] = None,
    ) -> RunPlan:
        f_req = RunRequest(
            f_target=f_target,
            f_scale=f_scale,
            f_ssd=f_ssd,
            f_setup=f_setup,
            f_variant=f_variant,
        )
        f_tokens = [f"lm-{f_i:024d}" for f_i in range(1, 20)]
        f_tok_idx = 0

        def token_gen() -> str:
            nonlocal f_tok_idx
            f_tok = f_tokens[f_tok_idx]
            f_tok_idx += 1
            return f_tok

        return RunPlanner.createPlan(
            f_request=f_req,
            f_profile=self.m_viking_profile,
            f_run_id_source=lambda: f_run_id,
            f_clock=lambda: "2026-08-21T12:00:00Z",
            f_token_source=token_gen,
        )

    def _setupSucceededRun(
        self,
        f_run_id: str,
        f_target: str = "lsmio",
        f_scale: str = "local",
        f_setup: str = "NATIVE",
        f_ssd: bool = False,
        f_variant: Optional[str] = None,
    ) -> Tuple[str, RunPlan, EvidenceStore]:
        f_plan = self._createPlan(
            f_run_id,
            f_target=f_target,
            f_scale=f_scale,
            f_setup=f_setup,
            f_ssd=f_ssd,
            f_variant=f_variant,
        )
        f_art_store = ArtifactStore(self.m_temp_dir, f_run_id)
        f_art_store.allocateRun(f_plan)
        f_evidence_store = EvidenceStore(f_art_store.layout, f_plan=f_plan)

        f_is_lsmio = f_target.lower() == "lsmio"

        for f_idx, f_sp in enumerate(f_plan.scale_points):
            f_art_store.preparePoint(f_sp, f_ordinal=f_idx)
            f_handle = JobHandle("slurm", f"100{f_idx + 1}")

            f_evidence_store.recordSubmissionRequested(f_sp, "client", f_ordinal=f_idx)
            f_evidence_store.recordSubmissionDispatched(f_sp, "client", f_ordinal=f_idx)
            f_evidence_store.recordSubmissionRecorded(
                f_sp, "client", f_handle=f_handle, f_ordinal=f_idx
            )
            f_evidence_store.recordWorkerEvent(
                f_sp, 1, EvidenceKind.CONTROLLER_STARTED, f_ordinal=f_idx
            )

            for f_combo in f_plan.combinations:
                f_evidence_store.recordControllerResult(
                    f_sp,
                    f_combo,
                    f_payload={"exit_code": 0, "status": "success"},
                    f_ordinal=f_idx,
                )
                if f_is_lsmio:
                    for f_rank in range(f_sp.tasks):
                        f_evidence_store.recordRankResult(
                            f_sp,
                            f_global_rank=f_rank,
                            f_combination=f_combo,
                            f_payload={"exit_code": 0, "status": "success"},
                            f_ordinal=f_idx,
                        )

            f_evidence_store.recordSchedulerObservation(
                f_sp,
                "reconciler",
                1,
                f_payload={"state": "succeeded", "handle": f_handle.toDict()},
                f_ordinal=f_idx,
            )

        f_evidence_store.recordWholeRunSucceeded(
            "client", 1, f_payload={"summary": "all passed"}
        )
        return f_art_store.layout.runRoot, f_plan, f_evidence_store

    def testExplicitSucceededPaths(self) -> None:
        """Validates RunRootResolver.resolve() and select() on mock valid succeeded run roots."""
        # 1. Test LSMIO succeeded run
        f_run_root_lsmio, f_plan_lsmio, _ = self._setupSucceededRun(
            "run-lsmio-success-001", "lsmio", "local"
        )
        f_resolved = RunRootResolver.resolve(f_run_root_lsmio)

        self.assertIsInstance(f_resolved, ResolvedRun)
        self.assertEqual(f_resolved.run_root, f_run_root_lsmio)
        self.assertEqual(f_resolved.runRoot, f_run_root_lsmio)
        self.assertEqual(f_resolved.run_id, "run-lsmio-success-001")
        self.assertEqual(f_resolved.runId, "run-lsmio-success-001")
        self.assertEqual(f_resolved.target, "lsmio")
        self.assertEqual(f_resolved.scale, "local")
        self.assertEqual(f_resolved.setup, "NATIVE")
        self.assertFalse(f_resolved.is_ssd)
        self.assertFalse(f_resolved.isSsd)
        self.assertTrue(f_resolved.is_success)
        self.assertTrue(f_resolved.isSuccess)
        self.assertEqual(f_resolved.run_state.state, OverallRunState.SUCCEEDED)
        self.assertEqual(len(f_resolved.points), 1)

        f_pt = f_resolved.points[0]
        self.assertIsInstance(f_pt, ResolvedPoint)
        self.assertEqual(f_pt.ordinal, 0)
        self.assertEqual(f_pt.scale_point.tasks, 1)
        self.assertTrue(f_pt.is_success)
        self.assertTrue(f_pt.isSuccess)
        self.assertTrue(f_pt.is_terminal)
        self.assertEqual(f_pt.state, PointRunState.SUCCEEDED)
        self.assertEqual(len(f_pt.controller_results), 6)
        self.assertEqual(len(f_pt.rank_results), 6)

        # Test select() alias
        f_selected = RunRootResolver.select(f_run_root_lsmio)
        self.assertEqual(f_selected, f_resolved)

        # Test getPoint lookups
        self.assertEqual(f_resolved.getPoint(0), f_pt)
        self.assertEqual(f_resolved.getPoint(1), f_pt)
        self.assertEqual(f_resolved.getPoint("00-tasks-1"), f_pt)
        self.assertEqual(f_resolved.getPoint(f_plan_lsmio.scale_points[0]), f_pt)

        # Test getControllerResult and getRankResult
        f_first_combo = f_plan_lsmio.combinations[0]
        self.assertIsNotNone(f_pt.getControllerResult(f_first_combo))
        self.assertIsNotNone(f_pt.getControllerResult(f_first_combo.name))
        self.assertIsNotNone(f_pt.getRankResult(0, f_first_combo))
        self.assertIsNotNone(f_pt.getRankResult(0, f_first_combo.name))

        # 2. Test IOR succeeded run with bake (multiple points)
        f_run_root_ior, f_plan_ior, _ = self._setupSucceededRun(
            "run-ior-success-002", "ior", "bake", "BASE"
        )
        f_resolved_ior = RunRootResolver.resolve(f_run_root_ior)
        self.assertEqual(f_resolved_ior.target, "ior")
        self.assertEqual(f_resolved_ior.scale, "bake")
        self.assertEqual(len(f_resolved_ior.points), 4)
        for f_i, f_p in enumerate(f_resolved_ior.points):
            self.assertEqual(f_p.ordinal, f_i)
            self.assertTrue(f_p.is_success)
            self.assertEqual(len(f_p.controller_results), 6)
            self.assertEqual(len(f_p.rank_results), 0)  # IOR has no rank results

        # Test toDict representations
        f_dict = f_resolved_ior.toDict()
        self.assertEqual(f_dict["run_id"], "run-ior-success-002")
        self.assertEqual(f_dict["target"], "ior")
        self.assertTrue(f_dict["is_success"])
        self.assertEqual(len(f_dict["points"]), 4)

    def testNeverDiscovers(self) -> None:
        """Asserts RunRootResolver has no auto-discovery, scanning, or pattern searching logic."""
        # 1. Assert no auto-discovery methods exist on RunRootResolver
        f_forbidden_methods = [
            "findLatest",
            "find_latest",
            "discover",
            "discoverRuns",
            "scan",
            "scanDirectory",
            "search",
            "searchRuns",
            "autoDiscover",
        ]
        for f_method in f_forbidden_methods:
            self.assertFalse(
                hasattr(RunRootResolver, f_method),
                f"RunRootResolver must not expose discovery method '{f_method}'",
            )

        # 2. Assert resolver rejects empty, None, and non-explicit paths without searching
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve("")
        self.assertIn("explicit_root must be a non-empty string", str(f_ctx.exception))

        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(None)  # type: ignore
        self.assertIn("explicit_root must be a non-empty string", str(f_ctx.exception))

        # 3. Assert non-existent path fails immediately without searching cwd or filesystem
        f_non_existent = os.path.join(self.m_temp_dir, "runs", "non-existent-run-999")
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_non_existent)
        self.assertIn("does not exist", str(f_ctx.exception))

    def testNonSuccessRejected(self) -> None:
        """Asserts failed, incomplete, unstarted, and missing-marker runs raise RunRootResolutionError."""
        # 1. Unstarted run (only allocated)
        f_plan_unstarted = self._createPlan("run-unstarted-001", "lsmio", "local")
        f_store_unstarted = ArtifactStore(self.m_temp_dir, "run-unstarted-001")
        f_store_unstarted.allocateRun(f_plan_unstarted)
        f_unstarted_root = f_store_unstarted.layout.runRoot

        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_unstarted_root)
        self.assertIn("did not succeed", str(f_ctx.exception))

        # 2. Incomplete run (missing controller results)
        f_plan_inc = self._createPlan("run-inc-002", "lsmio", "local")
        f_store_inc = ArtifactStore(self.m_temp_dir, "run-inc-002")
        f_store_inc.allocateRun(f_plan_inc)
        f_sp_inc = f_plan_inc.scale_points[0]
        f_store_inc.preparePoint(f_sp_inc, f_ordinal=0)
        f_ev_inc = EvidenceStore(f_store_inc.layout, f_plan=f_plan_inc)
        f_handle_inc = JobHandle("slurm", "2001")
        f_ev_inc.recordSubmissionRequested(f_sp_inc, "client", f_ordinal=0)
        f_ev_inc.recordSubmissionDispatched(f_sp_inc, "client", f_ordinal=0)
        f_ev_inc.recordSubmissionRecorded(
            f_sp_inc, "client", f_handle=f_handle_inc, f_ordinal=0
        )
        f_ev_inc.recordWorkerEvent(
            f_sp_inc, 1, EvidenceKind.CONTROLLER_STARTED, f_ordinal=0
        )
        # Record only 3 out of 6 combinations
        for f_c in f_plan_inc.combinations[:3]:
            f_ev_inc.recordControllerResult(
                f_sp_inc, f_c, f_payload={"exit_code": 0}, f_ordinal=0
            )
            f_ev_inc.recordRankResult(
                f_sp_inc, 0, f_c, f_payload={"exit_code": 0}, f_ordinal=0
            )

        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_store_inc.layout.runRoot)
        self.assertIn("did not succeed", str(f_ctx.exception))

        # 3. Failed run (combination failed)
        f_plan_fail = self._createPlan("run-fail-003", "lsmio", "local")
        f_store_fail = ArtifactStore(self.m_temp_dir, "run-fail-003")
        f_store_fail.allocateRun(f_plan_fail)
        f_sp_fail = f_plan_fail.scale_points[0]
        f_store_fail.preparePoint(f_sp_fail, f_ordinal=0)
        f_ev_fail = EvidenceStore(f_store_fail.layout, f_plan=f_plan_fail)
        f_handle_fail = JobHandle("slurm", "2002")
        f_ev_fail.recordSubmissionRequested(f_sp_fail, "client", f_ordinal=0)
        f_ev_fail.recordSubmissionDispatched(f_sp_fail, "client", f_ordinal=0)
        f_ev_fail.recordSubmissionRecorded(
            f_sp_fail, "client", f_handle=f_handle_fail, f_ordinal=0
        )
        f_ev_fail.recordWorkerEvent(
            f_sp_fail, 1, EvidenceKind.CONTROLLER_STARTED, f_ordinal=0
        )
        for f_idx, f_c in enumerate(f_plan_fail.combinations):
            f_exit = 1 if f_idx == 0 else 0
            f_ev_fail.recordControllerResult(
                f_sp_fail, f_c, f_payload={"exit_code": f_exit}, f_ordinal=0
            )
            f_ev_fail.recordRankResult(
                f_sp_fail, 0, f_c, f_payload={"exit_code": f_exit}, f_ordinal=0
            )
        f_ev_fail.recordSchedulerObservation(
            f_sp_fail,
            "reconciler",
            1,
            f_payload={"state": "failed", "handle": f_handle_fail.toDict()},
            f_ordinal=0,
        )

        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_store_fail.layout.runRoot)
        self.assertIn("did not succeed", str(f_ctx.exception))

        # 4. Missing whole_run_succeeded marker (point succeeded, but whole run not marked)
        f_plan_nomark = self._createPlan("run-nomark-004", "lsmio", "local")
        f_store_nomark = ArtifactStore(self.m_temp_dir, "run-nomark-004")
        f_store_nomark.allocateRun(f_plan_nomark)
        f_sp_nm = f_plan_nomark.scale_points[0]
        f_store_nomark.preparePoint(f_sp_nm, f_ordinal=0)
        f_ev_nm = EvidenceStore(f_store_nomark.layout, f_plan=f_plan_nomark)
        f_handle_nm = JobHandle("slurm", "2003")
        f_ev_nm.recordSubmissionRequested(f_sp_nm, "client", f_ordinal=0)
        f_ev_nm.recordSubmissionDispatched(f_sp_nm, "client", f_ordinal=0)
        f_ev_nm.recordSubmissionRecorded(
            f_sp_nm, "client", f_handle=f_handle_nm, f_ordinal=0
        )
        f_ev_nm.recordWorkerEvent(
            f_sp_nm, 1, EvidenceKind.CONTROLLER_STARTED, f_ordinal=0
        )
        for f_c in f_plan_nomark.combinations:
            f_ev_nm.recordControllerResult(
                f_sp_nm, f_c, f_payload={"exit_code": 0}, f_ordinal=0
            )
            f_ev_nm.recordRankResult(
                f_sp_nm, 0, f_c, f_payload={"exit_code": 0}, f_ordinal=0
            )
        f_ev_nm.recordSchedulerObservation(
            f_sp_nm,
            "reconciler",
            1,
            f_payload={"state": "succeeded", "handle": f_handle_nm.toDict()},
            f_ordinal=0,
        )

        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_store_nomark.layout.runRoot)
        self.assertIn("did not succeed", str(f_ctx.exception))

    def testInterruptedPointInspectableNotWholeSuccess(self) -> None:
        """Asserts interrupted run root is rejected for whole run, but individual completed point evidence can be queried."""
        f_run_id = "run-interrupted-001"
        f_plan = self._createPlan(f_run_id, "lsmio", "bake")
        f_art_store = ArtifactStore(self.m_temp_dir, f_run_id)
        f_art_store.allocateRun(f_plan)
        f_evidence_store = EvidenceStore(f_art_store.layout, f_plan=f_plan)

        # Complete Point 0 (tasks=1)
        f_sp0 = f_plan.scale_points[0]
        f_art_store.preparePoint(f_sp0, f_ordinal=0)
        f_handle0 = JobHandle("slurm", "3001")
        f_evidence_store.recordSubmissionRequested(f_sp0, "client", f_ordinal=0)
        f_evidence_store.recordSubmissionDispatched(f_sp0, "client", f_ordinal=0)
        f_evidence_store.recordSubmissionRecorded(
            f_sp0, "client", f_handle=f_handle0, f_ordinal=0
        )
        f_evidence_store.recordWorkerEvent(
            f_sp0, 1, EvidenceKind.CONTROLLER_STARTED, f_ordinal=0
        )
        for f_combo in f_plan.combinations:
            f_evidence_store.recordControllerResult(
                f_sp0,
                f_combo,
                f_payload={"exit_code": 0, "status": "success"},
                f_ordinal=0,
            )
            f_evidence_store.recordRankResult(
                f_sp0,
                0,
                f_combo,
                f_payload={"exit_code": 0, "status": "success"},
                f_ordinal=0,
            )
        f_evidence_store.recordSchedulerObservation(
            f_sp0,
            "reconciler",
            1,
            f_payload={"state": "succeeded", "handle": f_handle0.toDict()},
            f_ordinal=0,
        )

        # Point 1 (tasks=2) is prepared but interrupted
        f_sp1 = f_plan.scale_points[1]
        f_art_store.preparePoint(f_sp1, f_ordinal=1)
        f_handle1 = JobHandle("slurm", "3002")
        f_evidence_store.recordSubmissionRequested(f_sp1, "client", f_ordinal=1)
        f_evidence_store.recordSubmissionDispatched(f_sp1, "client", f_ordinal=1)
        f_evidence_store.recordSubmissionRecorded(
            f_sp1, "client", f_handle=f_handle1, f_ordinal=1
        )

        # Record interruption event in control stream
        f_evidence_store.recordInterruption(
            "client", 1, f_payload={"reason": "SIGINT received"}
        )

        f_run_root = f_art_store.layout.runRoot

        # 1. Whole-run resolve MUST fail with RunRootResolutionError
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_run_root)
        self.assertIn("did not succeed", str(f_ctx.exception))

        # 2. Point 0 was completed and can be inspected via resolvePoint()
        f_pt0 = RunRootResolver.resolvePoint(f_run_root, 0)
        self.assertIsInstance(f_pt0, ResolvedPoint)
        self.assertEqual(f_pt0.ordinal, 0)
        self.assertEqual(f_pt0.scale_point.tasks, 1)
        self.assertTrue(f_pt0.is_success)
        self.assertEqual(f_pt0.state, PointRunState.SUCCEEDED)
        self.assertEqual(len(f_pt0.controller_results), 6)
        self.assertEqual(len(f_pt0.rank_results), 6)

        # Also inspectable via point identifier string
        f_pt0_by_str = RunRootResolver.resolvePoint(f_run_root, "00-tasks-1")
        self.assertEqual(f_pt0_by_str, f_pt0)

        # 3. Point 1 was interrupted / incomplete
        f_pt1 = RunRootResolver.resolvePoint(f_run_root, 1)
        self.assertIsInstance(f_pt1, ResolvedPoint)
        self.assertEqual(f_pt1.ordinal, 1)
        self.assertEqual(f_pt1.scale_point.tasks, 2)
        self.assertFalse(f_pt1.is_success)
        self.assertNotEqual(f_pt1.state, PointRunState.SUCCEEDED)

    def testMalformedForeignSymlink(self) -> None:
        """Asserts symlinked root, missing manifest, malformed JSON, and foreign schema raise RunRootResolutionError."""
        # 1. Setup valid run first
        f_real_root, f_plan, _ = self._setupSucceededRun(
            "run-real-001", "lsmio", "local"
        )

        # Symlink to run root directory
        f_symlink_root = os.path.join(self.m_temp_dir, "runs", "symlink-run-001")
        os.symlink(f_real_root, f_symlink_root)
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_symlink_root)
        self.assertIn("must not be a symlink", str(f_ctx.exception))

        # Symlink point resolution also rejected
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolvePoint(f_symlink_root, 0)
        self.assertIn("must not be a symlink", str(f_ctx.exception))

        # 2. Root is a regular file, not a directory
        f_file_root = os.path.join(self.m_temp_dir, "runs", "file-root-001")
        with open(f_file_root, "w") as f_f:
            f_f.write("not a directory")
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_file_root)
        self.assertIn("must be a directory", str(f_ctx.exception))

        # 3. Missing manifest.json
        f_no_manifest_root = os.path.join(self.m_temp_dir, "runs", "no-manifest-001")
        os.makedirs(f_no_manifest_root, exist_ok=True)
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_no_manifest_root)
        self.assertIn("Missing manifest.json", str(f_ctx.exception))

        # 4. Symlinked manifest.json
        f_sym_man_root = os.path.join(self.m_temp_dir, "runs", "sym-man-001")
        os.makedirs(f_sym_man_root, exist_ok=True)
        f_real_man = os.path.join(f_real_root, "manifest.json")
        os.symlink(f_real_man, os.path.join(f_sym_man_root, "manifest.json"))
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_sym_man_root)
        self.assertIn("manifest.json must not be a symlink", str(f_ctx.exception))

        # 5. manifest.json is a directory
        f_dir_man_root = os.path.join(self.m_temp_dir, "runs", "dir-man-001")
        os.makedirs(os.path.join(f_dir_man_root, "manifest.json"), exist_ok=True)
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_dir_man_root)
        self.assertIn("manifest.json must be a regular file", str(f_ctx.exception))

        # 6. Malformed JSON syntax in manifest.json
        f_corrupt_man_root = os.path.join(self.m_temp_dir, "runs", "corrupt-man-001")
        os.makedirs(f_corrupt_man_root, exist_ok=True)
        with open(os.path.join(f_corrupt_man_root, "manifest.json"), "w") as f_f:
            f_f.write("{this is not valid json")
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_corrupt_man_root)
        self.assertIn("Failed to deserialize manifest.json", str(f_ctx.exception))

        # 7. Foreign schema version (schema_version: 999)
        f_foreign_root = os.path.join(self.m_temp_dir, "runs", "foreign-schema-001")
        os.makedirs(f_foreign_root, exist_ok=True)
        with open(os.path.join(f_real_root, "manifest.json"), "r") as f_f:
            f_valid_dict = json.load(f_f)
        f_valid_dict["schema_version"] = 999
        f_valid_dict["run_id"] = "foreign-schema-001"
        with open(os.path.join(f_foreign_root, "manifest.json"), "w") as f_f:
            json.dump(f_valid_dict, f_f)
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_foreign_root)
        self.assertIn("schema_version must be integer 1", str(f_ctx.exception))

        # 8. Mismatched run_id in manifest vs folder name
        f_mismatched_root = os.path.join(
            self.m_temp_dir, "runs", "folder-name-different-001"
        )
        os.makedirs(f_mismatched_root, exist_ok=True)
        with open(os.path.join(f_real_root, "manifest.json"), "r") as f_f:
            f_man_dict = json.load(f_f)
        # manifest has run-real-001, but folder is folder-name-different-001
        with open(os.path.join(f_mismatched_root, "manifest.json"), "w") as f_f:
            json.dump(f_man_dict, f_f)
        # An archived (moved/renamed) root is accepted; this copy holds only the
        # manifest, so it fails on run state instead of on its location
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_mismatched_root)
        self.assertNotIn("does not match manifest run_id", str(f_ctx.exception))
        self.assertIn("did not succeed", str(f_ctx.exception))

        # 9. Run root not under a 'runs' directory
        f_non_runs_root = os.path.join(self.m_temp_dir, "custom_folder", "run-real-001")
        os.makedirs(f_non_runs_root, exist_ok=True)
        with open(os.path.join(f_non_runs_root, "manifest.json"), "w") as f_f:
            json.dump(f_man_dict, f_f)
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve(f_non_runs_root)
        self.assertNotIn("not located in a 'runs' directory", str(f_ctx.exception))
        self.assertIn("did not succeed", str(f_ctx.exception))

        # 10. Path containing NUL byte
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolve("/path/with/\0/null")
        self.assertIn("contains NUL byte", str(f_ctx.exception))

    def testResolvedRunAndPointImmutability(self) -> None:
        """Asserts ResolvedRun and ResolvedPoint instances are strictly immutable."""
        f_run_root, f_plan, _ = self._setupSucceededRun(
            "run-immut-001", "lsmio", "local"
        )
        f_resolved = RunRootResolver.resolve(f_run_root)
        f_pt = f_resolved.points[0]

        with self.assertRaises(AttributeError):
            f_resolved.m_run_root = "new_root"  # type: ignore

        with self.assertRaises(AttributeError):
            f_resolved.target = "ior"  # type: ignore

        with self.assertRaises(AttributeError):
            del f_resolved.m_manifest  # type: ignore

        with self.assertRaises(AttributeError):
            f_resolved.variant = "footer"  # type: ignore

        with self.assertRaises(AttributeError):
            del f_resolved.m_variant  # type: ignore

        with self.assertRaises(AttributeError):
            f_pt.m_ordinal = 99  # type: ignore

        with self.assertRaises(AttributeError):
            f_pt.state = PointRunState.FAILED  # type: ignore

        with self.assertRaises(AttributeError):
            del f_pt.m_point_id  # type: ignore

    def testResolvedRunVariantAttribution(self) -> None:
        """Asserts ResolvedRun captures variant from manifest and supports equality and serialization."""
        # 1. Base run without variant
        f_run_root_base, _, _ = self._setupSucceededRun(
            "run-var-base-001", "lsmio", "local", f_variant=None
        )
        f_resolved_base = RunRootResolver.resolve(f_run_root_base)
        self.assertIsNone(f_resolved_base.variant)
        self.assertIsNone(f_resolved_base.toDict().get("variant"))
        self.assertIn("variant=None", repr(f_resolved_base))

        # 2. Baseline run with variant
        f_run_root_var, _, _ = self._setupSucceededRun(
            "run-var-footer-001", "lsmio", "baseline", f_variant="footer-btree"
        )
        f_resolved_var = RunRootResolver.resolve(f_run_root_var)
        self.assertEqual(f_resolved_var.variant, "footer-btree")
        self.assertEqual(f_resolved_var.toDict().get("variant"), "footer-btree")
        self.assertIn("variant='footer-btree'", repr(f_resolved_var))

        # 3. Equality with variant
        f_resolved_var_dup = RunRootResolver.resolve(f_run_root_var)
        self.assertEqual(f_resolved_var, f_resolved_var_dup)
        self.assertNotEqual(f_resolved_base, f_resolved_var)

    def testPointIdentifierLookups(self) -> None:
        """Asserts point lookup helper methods handle various identifier representations and fail on invalid ones."""
        f_run_root, f_plan, _ = self._setupSucceededRun(
            "run-lookup-001", "lsmio", "bake"
        )
        f_resolved = RunRootResolver.resolve(f_run_root)

        # Lookup by ordinal int
        self.assertEqual(f_resolved.getPoint(0).scale_point.tasks, 1)
        self.assertEqual(f_resolved.getPoint(1).scale_point.tasks, 2)
        self.assertEqual(f_resolved.getPoint(2).scale_point.tasks, 4)
        self.assertEqual(f_resolved.getPoint(3).scale_point.tasks, 8)

        # Lookup by task count int
        self.assertEqual(f_resolved.getPoint(8).ordinal, 3)

        # Lookup by string directory name
        self.assertEqual(f_resolved.getPoint("00-tasks-1").ordinal, 0)
        self.assertEqual(f_resolved.getPoint("03-tasks-8").ordinal, 3)

        # Lookup by string task count
        self.assertEqual(f_resolved.getPoint("8").ordinal, 3)

        # Lookup by ScalePoint instance
        self.assertEqual(f_resolved.getPoint(f_plan.scale_points[2]).ordinal, 2)

        # Invalid identifier raises RunParseError
        with self.assertRaises(RunParseError) as f_ctx:
            f_resolved.getPoint(999)
        self.assertIn("not found in resolved run", str(f_ctx.exception))

        with self.assertRaises(RunParseError) as f_ctx:
            f_resolved.getPoint("non-existent-point")
        self.assertIn("not found in resolved run", str(f_ctx.exception))

        # resolvePoint with invalid identifier raises RunRootResolutionError
        with self.assertRaises(RunRootResolutionError) as f_ctx:
            RunRootResolver.resolvePoint(f_run_root, 999)
        self.assertIn("not found in manifest scale points", str(f_ctx.exception))

    def testParseFloatAndParseIntFallbacks(self) -> None:
        """Asserts parseFloat and parseInt return the fallback for blank or non-numeric input and parse numbers."""
        f_float_rows: List[Tuple[Any, ...]] = [
            (None,),
            ("",),
            ("   ",),
            ("NA",),
            ("nan",),
            (" n/a ",),
            ("Null",),
            ("none",),
            ("abc",),
            ([1],),
        ]
        for f_row in f_float_rows:
            with self.subTest(f_function="parseFloat", f_row=f_row):
                f_got = parseFloat(*f_row)
                self.assertEqual(f_got, 0.0)
                self.assertIsInstance(f_got, float)
        for f_row, f_want in [
            ((None, -1.0), -1.0),
            (("x", 7.5), 7.5),
            ((" 2.5 ",), 2.5),
            ((3,), 3.0),
            (("1e3",), 1000.0),
        ]:
            with self.subTest(f_function="parseFloat", f_row=f_row):
                f_got = parseFloat(*f_row)
                self.assertEqual(f_got, f_want)
                self.assertIsInstance(f_got, float)

        for f_row in [(None,), ("",), ("NA",), ("abc",), ({},)]:
            with self.subTest(f_function="parseInt", f_row=f_row):
                f_got = parseInt(*f_row)
                self.assertEqual(f_got, 0)
                self.assertIsInstance(f_got, int)
        for f_row, f_want in [
            ((None, -1), -1),
            (("x", 9), 9),
            (("3.7",), 3),
            (("-3.7",), -3),
            ((" 42 ",), 42),
            (("1e3",), 1000),
        ]:
            with self.subTest(f_function="parseInt", f_row=f_row):
                f_got = parseInt(*f_row)
                self.assertEqual(f_got, f_want)
                self.assertIsInstance(f_got, int)

    def testParseIntInfinityOverflows(self) -> None:
        """Asserts parseInt returns the fallback for infinite values instead of raising OverflowError."""
        for f_val in ["inf", "-inf", "1e400"]:
            with self.subTest(f_val=f_val):
                self.assertEqual(parseInt(f_val), 0)
                self.assertEqual(parseInt(f_val, 5), 5)
        # Contrast: parseFloat keeps infinity, and NaN falls back in parseInt.
        self.assertEqual(parseFloat("inf"), math.inf)
        self.assertEqual(parseInt("nan"), 0)

    def _pointKwargs(self, f_pt: ResolvedPoint) -> Dict[str, Any]:
        return dict(
            f_point_id=f_pt.point_id,
            f_scale_point=f_pt.scale_point,
            f_ordinal=f_pt.ordinal,
            f_point_dir=f_pt.point_dir,
            f_state_view=f_pt.state_view,
            f_controller_results={},
            f_rank_results={},
        )

    def testResolvedPointConstructorRejectsInvalidArguments(self) -> None:
        """Asserts ResolvedPoint rejects each invalid constructor argument with its exact message."""
        f_root, _, _ = self._setupSucceededRun("run-c10-001", "lsmio", "bake")
        f_run = RunRootResolver.resolve(f_root)
        f_pt = f_run.points[0]
        f_rows: List[Tuple[str, Any, str]] = []
        for f_val in ["", "  ", None, 5]:
            f_rows.append(("f_point_id", f_val, "point_id must be a non-empty string"))
        for f_val in [None, "x"]:
            f_rows.append(("f_scale_point", f_val, "scale_point must be a ScalePoint"))
        for f_val in [-1, "0", 1.0]:
            f_rows.append(("f_ordinal", f_val, "ordinal must be non-negative integer"))
        for f_val in ["", "  ", None]:
            f_rows.append(
                ("f_point_dir", f_val, "point_dir must be a non-empty string")
            )
        for f_val in [None, "x"]:
            f_rows.append(
                ("f_state_view", f_val, "state_view must be a PointStateView")
            )
        for f_key, f_val, f_prefix in f_rows:
            with self.subTest(f_key=f_key, f_val=f_val):
                f_kwargs = self._pointKwargs(f_pt)
                f_kwargs[f_key] = f_val
                with self.assertRaises(RunParseError) as f_cm:
                    ResolvedPoint(**f_kwargs)
                self.assertEqual(str(f_cm.exception), f"{f_prefix}, got: {f_val!r}")
        self.assertEqual(RunRootResolver.resolve(f_root), f_run)

    def testResolvedPointConstructorNormalisesAndCopies(self) -> None:
        """Asserts ResolvedPoint strips the point id, keeps the directory and copies the result mappings."""
        f_root, _, _ = self._setupSucceededRun("run-c10-002", "lsmio", "bake")
        f_run = RunRootResolver.resolve(f_root)
        f_pt = f_run.points[0]
        f_ctrl: Dict[str, Any] = {"c": None}
        f_rank: Dict[Any, Any] = {(0, "c"): None}
        f_kwargs = self._pointKwargs(f_pt)
        f_kwargs.update(
            f_point_id="  p-x  ",
            f_point_dir=" d ",
            f_controller_results=f_ctrl,
            f_rank_results=f_rank,
        )
        f_new = ResolvedPoint(**f_kwargs)
        f_ctrl["z"] = None
        f_rank[(1, "z")] = None
        self.assertEqual(f_new.point_id, "p-x")
        self.assertEqual(f_new.point_dir, " d ")
        self.assertEqual(f_new.controller_results, {"c": None})
        self.assertEqual(f_new.rank_results, {(0, "c"): None})

        # Observation O2: a bool is an int, so ordinal=True is accepted.
        f_kwargs = self._pointKwargs(f_pt)
        f_kwargs["f_ordinal"] = True
        self.assertEqual(
            repr(ResolvedPoint(**f_kwargs)),
            "ResolvedPoint(point_id='00-tasks-1', ordinal=True, tasks=1, state='succeeded')",
        )
        self.assertEqual(RunRootResolver.resolve(f_root), f_run)

    def testUnfrozenResolvedObjectsSetAndDelete(self) -> None:
        """Asserts an object not yet frozen allows slot assignment and deletion, and unknown attributes fail."""
        for f_cls, f_slot, f_value in [
            (ResolvedPoint, "m_ordinal", 5),
            (ResolvedRun, "m_variant", "v"),
        ]:
            with self.subTest(f_cls=f_cls.__name__):
                f_raw = f_cls.__new__(f_cls)
                setattr(f_raw, f_slot, f_value)
                self.assertTrue(hasattr(f_raw, f_slot))
                self.assertEqual(getattr(f_raw, f_slot), f_value)
                delattr(f_raw, f_slot)
                self.assertFalse(hasattr(f_raw, f_slot))
                with self.assertRaises(AttributeError):
                    getattr(f_raw, f_slot)
                with self.assertRaises(AttributeError):
                    f_raw.m_bogus = 1

    def testComboKeyDescriptors(self) -> None:
        """Asserts combination descriptors map to keys and invalid descriptors are rejected."""
        f_root, f_plan, _ = self._setupSucceededRun("run-c10-003", "lsmio", "bake")
        f_run = RunRootResolver.resolve(f_root)
        f_pt = f_run.points[0]
        for f_val, f_want in [
            (" c16_b8M ", "c16_b8M"),
            ((16, "8M"), "c16_b8M"),
            ([4, "64K"], "c4_b64K"),
            ("", ""),
        ]:
            with self.subTest(f_val=f_val):
                self.assertEqual(ResolvedPoint._comboKey(f_val), f_want)
        for f_val in [(1, 2, 3), 5, None, (1,)]:
            with self.subTest(f_val=f_val):
                with self.assertRaises(RunParseError) as f_cm:
                    ResolvedPoint._comboKey(f_val)
                self.assertEqual(
                    str(f_cm.exception), f"Invalid combination descriptor: {f_val!r}"
                )
        f_c = f_plan.combinations[0]
        f_by_tuple = f_pt.getControllerResult((f_c.stripe_count, f_c.block_size))
        self.assertIsNotNone(f_by_tuple)
        self.assertIs(f_by_tuple, f_pt.getControllerResult(f_c.name))
        self.assertIs(
            f_pt.getRankResult(0, [f_c.stripe_count, f_c.block_size]),
            f_pt.getRankResult(0, f_c),
        )

    def testResolvedPointAliasesReprAndEquality(self) -> None:
        """Asserts ResolvedPoint aliases, repr and equality, and that result views are copies."""
        f_root, _, _ = self._setupSucceededRun("run-c10-004", "lsmio", "bake")
        f_run = RunRootResolver.resolve(f_root)
        f_pt = f_run.points[0]
        self.assertEqual(f_pt.point_dir, f_pt.pointDir)
        self.assertIs(f_pt.stateView, f_pt.state_view)
        self.assertIs(f_pt.isTerminal, True)
        self.assertEqual(f_pt.isTerminal, f_pt.is_terminal)
        self.assertEqual(f_pt.controllerResults, f_pt.controller_results)
        self.assertEqual(len(f_pt.controllerResults), 6)
        self.assertEqual(f_pt.rankResults, f_pt.rank_results)
        self.assertEqual(len(f_pt.rankResults), 6)
        self.assertEqual(
            repr(f_pt),
            "ResolvedPoint(point_id='00-tasks-1', ordinal=0, tasks=1, state='succeeded')",
        )
        self.assertEqual(
            repr(f_run.points[3]),
            "ResolvedPoint(point_id='03-tasks-8', ordinal=3, tasks=8, state='succeeded')",
        )
        self.assertFalse(f_pt == "x")
        self.assertFalse(f_pt.__eq__(5))
        self.assertTrue(f_pt != None)  # noqa: E711
        self.assertFalse(f_pt == f_run.points[1])
        f_view = f_pt.controllerResults
        self.assertIsNot(f_view, f_pt.controllerResults)
        f_view.clear()
        self.assertEqual(len(f_pt.controller_results), 6)

    def testResolvedRunConstructorRejectsInvalidArguments(self) -> None:
        """Asserts ResolvedRun rejects each invalid constructor argument and copies the points."""
        f_root, _, _ = self._setupSucceededRun("run-c10-005", "lsmio", "bake")
        f_run = RunRootResolver.resolve(f_root)

        def kwargs() -> Dict[str, Any]:
            return dict(
                f_run_root=f_run.run_root,
                f_manifest=f_run.manifest,
                f_plan=f_run.plan,
                f_run_state=f_run.run_state,
                f_points=list(f_run.points),
                f_evidence_store=f_run.evidence_store,
            )

        f_rows: List[Tuple[str, Any, str]] = []
        for f_val in ["", "  ", None]:
            f_rows.append(("f_run_root", f_val, "run_root must be a non-empty string"))
        for f_val in [None, {}]:
            f_rows.append(("f_manifest", f_val, "manifest must be a ManifestDocument"))
        f_rows.append(("f_plan", None, "plan must be a RunPlan"))
        for f_val in [None, "x"]:
            f_rows.append(("f_run_state", f_val, "run_state must be a RunStateView"))
        f_rows.append(
            ("f_evidence_store", None, "evidence_store must be an EvidenceStore")
        )
        for f_key, f_val, f_prefix in f_rows:
            with self.subTest(f_key=f_key, f_val=f_val):
                f_kwargs = kwargs()
                f_kwargs[f_key] = f_val
                with self.assertRaises(RunParseError) as f_cm:
                    ResolvedRun(**f_kwargs)
                self.assertEqual(str(f_cm.exception), f"{f_prefix}, got: {f_val!r}")

        f_kwargs = kwargs()
        f_list = f_kwargs["f_points"]
        f_copy = ResolvedRun(**f_kwargs)
        f_list.pop()
        self.assertIs(type(f_copy.points), tuple)
        self.assertEqual(len(f_copy.points), 4)
        self.assertEqual(f_copy, f_run)

    def testResolvedRunAliasesAndEquality(self) -> None:
        """Asserts ResolvedRun aliases and that it never equals a foreign type."""
        f_root, _, _ = self._setupSucceededRun("run-c10-006", "lsmio", "bake")
        f_run = RunRootResolver.resolve(f_root)
        self.assertIs(f_run.manifest, f_run.m_manifest)
        self.assertEqual(f_run.pointStates, f_run.run_state.point_states)
        self.assertEqual(len(f_run.pointStates), 4)
        self.assertIs(f_run.evidence_store, f_run.evidenceStore)
        self.assertFalse(f_run == "x")
        self.assertFalse(f_run.__eq__(None))

    def testResolvedRunGetPointFallbacksAndMisses(self) -> None:
        """Asserts ResolvedRun.getPoint resolves digit strings and reports unknown identifiers."""
        f_root, _, _ = self._setupSucceededRun("run-c10-007", "lsmio", "bake")
        f_run = RunRootResolver.resolve(f_root)
        for f_val, f_want in [("2", 2), (" 1 ", 1), ("4", 2)]:
            with self.subTest(f_val=f_val):
                self.assertEqual(f_run.getPoint(f_val).ordinal, f_want)
        for f_val, f_text in [
            ("999", "999"),
            (None, "None"),
            (3.5, "3.5"),
            (ScalePoint(16, 1, 16), "ScalePoint(tasks=16, ppn=1, nodes=16)"),
            (ScalePoint(4, 4, 1), "ScalePoint(tasks=4, ppn=4, nodes=1)"),
        ]:
            with self.subTest(f_val=f_val):
                with self.assertRaises(RunParseError) as f_cm:
                    f_run.getPoint(f_val)
                self.assertEqual(
                    str(f_cm.exception),
                    f"Scale point '{f_text}' not found in resolved run 'run-c10-007'",
                )

    @staticmethod
    def _failingFor(
        f_real: Any, f_match: Any, f_error: Optional[Exception] = None
    ) -> Any:
        """Return a side_effect raising PermissionError for matching paths and delegating otherwise."""

        def f_side_effect(f_path: Any, *f_args: Any, **f_kwargs: Any) -> Any:
            if f_match(str(f_path)):
                raise f_error or PermissionError(13, "Permission denied")
            return f_real(f_path, *f_args, **f_kwargs)

        return f_side_effect

    @staticmethod
    def _writeText(f_path: str, f_text: str) -> None:
        os.makedirs(os.path.dirname(f_path), exist_ok=True)
        with open(f_path, "w", encoding="utf-8") as f_f:
            f_f.write(f_text)

    def _buildInferTree(self) -> str:
        """Create the inferLatestRun candidate tree under the temp dir and return its benchmark root."""
        f_bm = os.path.join(self.m_temp_dir, "bm")
        f_runs = os.path.join(f_bm, "runs")
        self._writeText(
            os.path.join(f_runs, "run-a", "manifest.json"),
            json.dumps({"request": {"target": "lsmio", "scale": "local"}}),
        )
        self._writeText(
            os.path.join(f_runs, "run-b", "manifest.json"),
            json.dumps({"request": {"target": "lammps", "scale": "baseline"}}),
        )
        self._writeText(
            os.path.join(f_runs, "run-c", "manifest.json"),
            json.dumps({"plan": {"target": "ior", "scale": "bake"}}),
        )
        self._writeText(os.path.join(f_runs, "run-d", "manifest.json"), "{not json")
        self._writeText(os.path.join(f_runs, "run-e", "manifest.json"), "[1, 2]")
        os.makedirs(os.path.join(f_runs, "run-f"))
        self._writeText(os.path.join(f_runs, "run-g"), "plain file")
        os.symlink(os.path.join(f_runs, "run-a"), os.path.join(f_runs, "run-h"))
        os.makedirs(os.path.join(f_runs, "run-i", "manifest.json"))
        os.makedirs(os.path.join(f_runs, "run-j"))
        os.symlink(
            os.path.join(f_runs, "run-a", "manifest.json"),
            os.path.join(f_runs, "run-j", "manifest.json"),
        )
        return f_bm

    def testArchivedRootResolvesInPlace(self) -> None:
        """Asserts a run root copied to an archive location resolves in place with an archived layout."""
        f_root, _, _ = self._setupSucceededRun("run-c11-001", "lsmio", "bake")
        f_arch = os.path.join(self.m_temp_dir, "lsmio-archive", "outputs-native:run")
        os.makedirs(os.path.dirname(f_arch))
        shutil.copytree(f_root, f_arch, symlinks=True)
        f_run = RunRootResolver.resolve(f_arch)
        self.assertEqual(f_run.run_root, f_arch)
        self.assertTrue(f_run.is_success)
        self.assertEqual(len(f_run.points), 4)
        f_lay = ArchivedArtifactLayout(f_arch, "run-c11-001")
        self.assertEqual(f_lay.run_root, f_arch)
        self.assertEqual(f_lay.runRoot, f_arch)
        self.assertEqual(f_lay.runsDir, os.path.join(self.m_temp_dir, "lsmio-archive"))
        self.assertEqual(f_lay.runs_dir, f_lay.runsDir)
        self.assertTrue(RunRootResolver.resolve(f_root).is_success)

    def testRootAndManifestAccessErrorsAreWrapped(self) -> None:
        """Asserts OS and containment failures while loading a run root are wrapped with their cause."""
        f_root, _, _ = self._setupSucceededRun("run-c11-001", "lsmio", "bake")
        f_man = os.path.join(f_root, "manifest.json")
        f_denied = PermissionError(13, "Permission denied")
        f_contain = ContainmentError("escapes")
        f_rows: List[Tuple[str, Any, str, Any]] = [
            (
                "root",
                patch(
                    "os.lstat",
                    side_effect=self._failingFor(
                        os.lstat, lambda f_p: f_p == f_root, f_denied
                    ),
                ),
                f"Failed to access run root directory '{f_root}': [Errno 13] Permission denied",
                f_denied,
            ),
            (
                "manifest-lstat",
                patch(
                    "os.lstat",
                    side_effect=self._failingFor(
                        os.lstat, lambda f_p: f_p.endswith("manifest.json"), f_denied
                    ),
                ),
                f"Failed to access manifest.json '{f_man}': [Errno 13] Permission denied",
                f_denied,
            ),
            (
                "manifest-open",
                patch(
                    "builtins.open",
                    side_effect=self._failingFor(
                        open, lambda f_p: f_p.endswith("manifest.json"), f_denied
                    ),
                ),
                f"Failed to read manifest.json '{f_man}': [Errno 13] Permission denied",
                f_denied,
            ),
            (
                "containment",
                patch(
                    "lsmiotool.lib.runparse.validatePathContainment",
                    side_effect=f_contain,
                ),
                f"Layout containment validation failed for '{f_root}': escapes",
                f_contain,
            ),
        ]
        for f_name, f_patch, f_message, f_cause in f_rows:
            with self.subTest(f_name=f_name):
                with f_patch:
                    with self.assertRaises(RunRootResolutionError) as f_cm:
                        RunRootResolver.resolve(f_root)
                self.assertEqual(str(f_cm.exception), f_message)
                self.assertIs(f_cm.exception.__cause__, f_cause)
                self.assertTrue(RunRootResolver.resolve(f_root).is_success)

    def testReconcileFailureIsWrapped(self) -> None:
        """Asserts a reconciler failure is wrapped by resolve and resolvePoint."""
        f_root, _, _ = self._setupSucceededRun("run-c11-001", "lsmio", "bake")
        f_boom = RuntimeError("boom")
        for f_name, f_call in [
            ("resolve", lambda: RunRootResolver.resolve(f_root)),
            ("resolvePoint", lambda: RunRootResolver.resolvePoint(f_root, 0)),
        ]:
            with self.subTest(f_name=f_name):
                with patch(
                    "lsmiotool.lib.runparse.StateReconciler.reconcile",
                    side_effect=f_boom,
                ):
                    with self.assertRaises(RunRootResolutionError) as f_cm:
                        f_call()
                self.assertEqual(
                    str(f_cm.exception),
                    "State reconciliation failed for run 'run-c11-001': boom",
                )
                self.assertIs(f_cm.exception.__cause__, f_boom)
        self.assertTrue(RunRootResolver.resolve(f_root).is_success)

    def testResolvePointIdentifierForms(self) -> None:
        """Asserts resolvePoint accepts every identifier form and reports unknown ones with the available points."""
        f_root, _, _ = self._setupSucceededRun("run-c11-001", "lsmio", "bake")
        for f_val, f_want in [
            (8, 3),
            ("tasks-8", 3),
            ("point-03", 3),
            ("03-tasks-8", 3),
            (" 2 ", 2),
            ("8", 3),
            (ScalePoint(4, 1, 4), 2),
        ]:
            with self.subTest(f_val=f_val):
                self.assertEqual(
                    RunRootResolver.resolvePoint(f_root, f_val).ordinal, f_want
                )
        f_sel = RunRootResolver.selectPoint(f_root, 1)
        self.assertEqual(f_sel.ordinal, 1)
        self.assertEqual(f_sel, RunRootResolver.resolvePoint(f_root, 1))
        f_avail = "['00-tasks-1', '01-tasks-2', '02-tasks-4', '03-tasks-8']"
        for f_val, f_text in [
            ("999", "999"),
            ("nope", "nope"),
            (ScalePoint(16, 1, 16), "ScalePoint(tasks=16, ppn=1, nodes=16)"),
            (None, "None"),
            (2.0, "2.0"),
        ]:
            with self.subTest(f_val=f_val):
                with self.assertRaises(RunRootResolutionError) as f_cm:
                    RunRootResolver.resolvePoint(f_root, f_val)
                self.assertEqual(
                    str(f_cm.exception),
                    f"Point identifier '{f_text}' not found in manifest scale points: {f_avail}",
                )
        self.assertTrue(RunRootResolver.resolve(f_root).is_success)

    def testResolvePointOfNonLsmioRunHasNoRankResults(self) -> None:
        """Asserts resolvePoint of a non-lsmio run returns controller results and no rank results."""
        f_ior, _, _ = self._setupSucceededRun("run-c11-ior", "ior", "local", "BASE")
        f_pt = RunRootResolver.resolvePoint(f_ior, 0)
        self.assertEqual(len(f_pt.controller_results), 6)
        self.assertEqual(f_pt.rank_results, {})
        self.assertTrue(f_pt.is_success)

    def testManifestMatchesFilters(self) -> None:
        """Asserts manifest filtering by target and scale normalises aliases and skips unreadable manifests."""
        f_bm = self._buildInferTree()
        f_runs = os.path.join(f_bm, "runs")

        def man(f_name: str) -> str:
            return os.path.join(f_runs, f_name, "manifest.json")

        self.assertTrue(RunRootResolver._manifestMatches(man("run-d"), None, None))
        self.assertFalse(RunRootResolver._manifestMatches(man("run-d"), "lsmio", None))
        self.assertFalse(RunRootResolver._manifestMatches(man("run-e"), "lsmio", None))
        self.assertFalse(RunRootResolver._manifestMatches(man("nope"), "lsmio", None))
        for f_args, f_want in [
            ((f_bm, "lmp"), "run-b"),
            ((f_bm, "lammps"), "run-b"),
            ((f_bm, None, "variants"), "run-b"),
            ((f_bm, None, "baseline"), "run-b"),
            ((f_bm, "ior", "bake"), "run-c"),
            ((f_bm, None, "local"), "run-a"),
            ((f_bm, "lsmio"), "run-a"),
        ]:
            with self.subTest(f_args=f_args):
                self.assertEqual(
                    RunRootResolver.inferLatestRun(*f_args),
                    os.path.join(f_runs, f_want),
                )

    def testInferLatestRunArgumentAndEntryChecks(self) -> None:
        """Asserts inferLatestRun validates its argument, skips invalid entries and reports OS errors as not found."""
        f_bm = self._buildInferTree()
        f_runs = os.path.join(f_bm, "runs")
        f_before = sorted(os.listdir(f_runs))
        for f_val in ["", "  ", None]:
            with self.subTest(f_val=f_val):
                with self.assertRaises(RunRootResolutionError) as f_cm:
                    RunRootResolver.inferLatestRun(f_val)  # type: ignore[arg-type]
                self.assertEqual(
                    str(f_cm.exception),
                    f"benchmark_name_or_dir must be a non-empty string, got: {f_val!r}",
                )
        with self.assertRaises(RunRootResolutionError) as f_cm:
            RunRootResolver.inferLatestRun("a\0b")
        self.assertEqual(
            str(f_cm.exception), "benchmark_name_or_dir contains NUL byte: 'a\\x00b'"
        )
        # Observation O4: without a filter the newest directory with a regular manifest wins.
        self.assertEqual(
            RunRootResolver.inferLatestRun(f_bm), os.path.join(f_runs, "run-e")
        )
        self.assertEqual(
            RunRootResolver.inferLatestRun(f_runs), os.path.join(f_runs, "run-e")
        )
        f_run_a = os.path.join(f_runs, "run-a")
        self.assertEqual(RunRootResolver.inferLatestRun(f_run_a), f_run_a)
        f_cant = "no valid run directories containing manifest.json found in"
        f_error_rows: List[Tuple[Tuple[Any, ...], str]] = [
            (
                (f_run_a, "ior"),
                f"Cannot infer latest run for '{f_run_a}' (target='ior', scale=None): {f_cant} ['{f_run_a}']",
            ),
            (
                (os.path.join(f_runs, "run-h"),),
                f"Cannot infer latest run for '{f_runs}/run-h': {f_cant} ['{f_runs}/run-h']",
            ),
            (
                (f_bm, "ior", "local"),
                f"Cannot infer latest run for '{f_bm}' (target='ior', scale='local'): {f_cant} ['{f_bm}']",
            ),
        ]
        for f_args, f_message in f_error_rows:
            with self.subTest(f_args=f_args):
                with self.assertRaises(RunRootResolutionError) as f_cm:
                    RunRootResolver.inferLatestRun(*f_args)
                self.assertEqual(str(f_cm.exception), f_message)

        f_denied = PermissionError(13, "Permission denied")
        with patch(
            "os.listdir",
            side_effect=self._failingFor(
                os.listdir, lambda f_p: f_p == f_runs, f_denied
            ),
        ):
            with self.assertRaises(RunRootResolutionError) as f_cm:
                RunRootResolver.inferLatestRun(f_bm)
        self.assertEqual(
            str(f_cm.exception),
            f"Cannot infer latest run for '{f_bm}': {f_cant} ['{f_bm}']",
        )
        with patch(
            "os.lstat",
            side_effect=self._failingFor(
                os.lstat, lambda f_p: os.path.basename(f_p) == "run-b", f_denied
            ),
        ):
            with self.assertRaises(RunRootResolutionError) as f_cm:
                RunRootResolver.inferLatestRun(f_bm, "lmp")
        self.assertEqual(
            str(f_cm.exception),
            f"Cannot infer latest run for '{f_bm}' (target='lmp', scale=None): {f_cant} ['{f_bm}']",
        )
        with patch(
            "os.lstat",
            side_effect=self._failingFor(
                os.lstat, lambda f_p: os.path.basename(f_p) == "run-a", f_denied
            ),
        ):
            with self.assertRaises(RunRootResolutionError) as f_cm:
                RunRootResolver.inferLatestRun(f_run_a)
        self.assertEqual(
            str(f_cm.exception),
            f"Cannot infer latest run for '{f_run_a}': {f_cant} ['{f_run_a}']",
        )
        self.assertEqual(sorted(os.listdir(f_runs)), f_before)

    def testInferLatestRunByBenchmarkName(self) -> None:
        """Asserts a benchmark name implies its target, an explicit target wins and unknown trees are reported."""
        f_home = os.path.join(self.m_temp_dir, "home")
        f_hr = os.path.join(f_home, "scratch", "benchmark", "lsmio", "runs")
        self._writeText(
            os.path.join(f_hr, "run-1", "manifest.json"),
            json.dumps({"request": {"target": "lsmio", "scale": "bake"}}),
        )
        self._writeText(
            os.path.join(f_hr, "run-2", "manifest.json"),
            json.dumps({"request": {"target": "ior", "scale": "bake"}}),
        )
        f_cwd = os.getcwd()
        self.addCleanup(os.chdir, f_cwd)
        os.chdir(f_home)
        with patch.dict(os.environ, {"HOME": f_home}):
            self.assertEqual(
                RunRootResolver.inferLatestRun("lsmio"), os.path.join(f_hr, "run-1")
            )
            self.assertEqual(
                RunRootResolver.inferLatestRun(" LSMIO "), os.path.join(f_hr, "run-1")
            )
            self.assertEqual(
                RunRootResolver.inferLatestRun("lsmio", f_target="ior"),
                os.path.join(f_hr, "run-2"),
            )
            with self.assertRaises(RunRootResolutionError) as f_cm:
                RunRootResolver.inferLatestRun("lammps")
        f_text = str(f_cm.exception)
        self.assertTrue(
            f_text.startswith(
                "Cannot infer latest run for 'lammps' (target='lammps', scale=None): "
                "no valid run directories containing manifest.json found in ["
            )
        )
        self.assertIn(
            "[" + repr(os.path.join(f_home, "scratch", "benchmark", "lammps")), f_text
        )

    def testResolveTargetArgumentChecksAndFallbacks(self) -> None:
        """Asserts resolveTarget validates its argument and falls back to the benchmark root."""
        f_root, _, _ = self._setupSucceededRun("run-c11-001", "lsmio", "bake")
        shutil.copytree(
            f_root,
            os.path.join(self.m_temp_dir, "lsmio", "runs", "run-c11-001"),
            symlinks=True,
        )
        for f_val in ["", "  ", None]:
            with self.subTest(f_val=f_val):
                with self.assertRaises(RunRootResolutionError) as f_cm:
                    RunRootResolver.resolveTarget(f_val)  # type: ignore[arg-type]
                self.assertEqual(
                    str(f_cm.exception),
                    f"Target must be a non-empty string, got: {f_val!r}",
                )
        with self.assertRaises(RunRootResolutionError) as f_cm:
            RunRootResolver.resolveTarget("x\0y")
        self.assertEqual(str(f_cm.exception), "Target contains NUL byte: 'x\\x00y'")
        f_run = RunRootResolver.resolveTarget("lsmio", f_benchmark_root=self.m_temp_dir)
        self.assertEqual(
            f_run.run_root,
            os.path.join(self.m_temp_dir, "lsmio", "runs", "run-c11-001"),
        )
        f_run = RunRootResolver.resolveTarget(
            "no-such-target", f_benchmark_root=" " + self.m_temp_dir + " "
        )
        self.assertEqual(f_run.run_id, "run-c11-001")
        self.assertEqual(f_run.run_root, f_root)

    def testIorLogExtractor(self) -> None:
        """Tests extraction of 26 summary metrics for write and read operations from IOR output logs."""
        f_run_root, f_plan, _ = self._setupSucceededRun(
            "run-ior-extract-001", "ior", "local", "BASE"
        )
        f_resolved = RunRootResolver.resolve(f_run_root)
        f_pt = f_resolved.points[0]
        f_combo = f_plan.combinations[0]

        # 1. Write synthetic valid IOR stdout log
        f_logs_dir = os.path.join(f_pt.pointDir, "logs")
        os.makedirs(f_logs_dir, exist_ok=True)
        f_log_path = os.path.join(f_logs_dir, f"ior_{f_combo.name}.stdout")

        f_ior_log_content = (
            "IOR-3.3.0: MPI Coordinated Test of Parallel I/O\n"
            "Began               : Mon Aug 24 10:00:00 2026\n"
            "Command line        : ior -a POSIX -w -r -b 1m -t 1m\n"
            "Machine             : Linux\n"
            "Test 0 started      : Mon Aug 24 10:00:01 2026\n"
            "Summary of all tests:\n"
            "Operation   Max(MiB)   Min(MiB)  Mean(MiB)     StdDev   Max(OPs)   Min(OPs)  Mean(OPs)     StdDev    Mean(s) Stonewl(s) Stonewl(MiB) Test# #Tasks tPN reps fPP reord reordoff reordrand seed segcnt blksiz    xsize aggs(MiB)   API RefNum\n"
            "write        1234.50    1000.00    1100.25      50.12    1234.50    1000.00    1100.25      50.12     1.500         NA           NA     0      1   1    1   0     0        1         0    0      1 1048576  1048576       1.0 POSIX      0\n"
            "read         2345.60    2000.00    2200.50      60.25    2345.60    2000.00    2200.50      60.25     0.750         NA           NA     0      1   1    1   0     0        1         0    0      1 1048576  1048576       1.0 POSIX      0\n"
            "Finished            : Mon Aug 24 10:00:05 2026\n"
        )
        with open(f_log_path, "w") as f_f:
            f_f.write(f_ior_log_content)

        # 2. Extract metrics
        f_extracted = IorLogExtractor.extractPointCombo(f_pt, f_combo)
        self.assertIn("write", f_extracted)
        self.assertIn("read", f_extracted)

        # Verify write metrics (26 summary metrics)
        f_w = f_extracted["write"]
        self.assertEqual(f_w["Max(MiB)"], 1234.50)
        self.assertEqual(f_w["Min(MiB)"], 1000.00)
        self.assertEqual(f_w["Mean(MiB)"], 1100.25)
        self.assertEqual(f_w["StdDev"], 50.12)
        self.assertEqual(f_w["Max(OPs)"], 1234.50)
        self.assertEqual(f_w["Min(OPs)"], 1000.00)
        self.assertEqual(f_w["Mean(OPs)"], 1100.25)
        self.assertEqual(f_w["Mean(s)"], 1.500)
        self.assertEqual(f_w["Stonewall(s)"], "NA")
        self.assertEqual(f_w["Stonewall(MiB)"], "NA")
        self.assertEqual(f_w["Test#"], 0)
        self.assertEqual(f_w["#Tasks"], 1)
        self.assertEqual(f_w["tPN"], 1)
        self.assertEqual(f_w["reps"], 1)
        self.assertEqual(f_w["fPP"], 0)
        self.assertEqual(f_w["reord"], 0)
        self.assertEqual(f_w["reordoff"], 1)
        self.assertEqual(f_w["reordrand"], 0)
        self.assertEqual(f_w["seed"], 0)
        self.assertEqual(f_w["segcnt"], 1)
        self.assertEqual(f_w["blksiz"], 1048576)
        self.assertEqual(f_w["xsize"], 1048576)
        self.assertEqual(f_w["aggs(MiB)"], 1.0)
        self.assertEqual(f_w["API"], "POSIX")
        self.assertEqual(f_w["RefNum"], 0)
        self.assertEqual(len(f_w["_raw_values"]), 26)

        # Verify read metrics
        f_r = f_extracted["read"]
        self.assertEqual(f_r["Max(MiB)"], 2345.60)
        self.assertEqual(f_r["Min(MiB)"], 2000.00)
        self.assertEqual(f_r["Mean(MiB)"], 2200.50)
        self.assertEqual(f_r["Mean(s)"], 0.750)
        self.assertEqual(f_r["API"], "POSIX")

        # 3. Missing log file error
        f_other_combo = f_plan.combinations[1]
        with self.assertRaises(ExtractionError) as f_ctx:
            IorLogExtractor.extractPointCombo(f_pt, f_other_combo)
        self.assertIn("Log file does not exist", str(f_ctx.exception))

        # 4. Malformed log file (missing summary)
        f_bad_log_path = os.path.join(f_logs_dir, f"ior_{f_other_combo.name}.stdout")
        with open(f_bad_log_path, "w") as f_f:
            f_f.write("Some invalid log output without summary section\n")
        with self.assertRaises(ExtractionError) as f_ctx:
            IorLogExtractor.extractPointCombo(f_pt, f_other_combo)
        self.assertIn("missing 'Summary of all tests'", str(f_ctx.exception))

        # 5. Symlink log file rejected
        f_sym_log_path = os.path.join(
            f_logs_dir, f"ior_{f_plan.combinations[2].name}.stdout"
        )
        os.symlink(f_log_path, f_sym_log_path)
        with self.assertRaises(ExtractionError) as f_ctx:
            IorLogExtractor.extractPointCombo(f_pt, f_plan.combinations[2])
        self.assertIn("must not be a symlink", str(f_ctx.exception))

    def testLsmioLogExtractorWithFsumStability(self) -> None:
        """Tests iteration and summary metric extraction across multi-rank logs with math.fsum stability."""
        f_run_root, f_plan, _ = self._setupSucceededRun(
            "run-lsmio-fsum-001", "lsmio", "bake", "NATIVE"
        )
        f_resolved = RunRootResolver.resolve(f_run_root)
        # Point 2 has 4 tasks
        f_pt = f_resolved.getPoint(2)
        self.assertEqual(f_pt.scalePoint.tasks, 4)
        f_combo = f_plan.combinations[0]

        f_combo_logs_dir = os.path.join(f_pt.pointDir, "logs", f_combo.name)
        os.makedirs(f_combo_logs_dir, exist_ok=True)

        f_all_w_iters: List[float] = []
        f_all_r_iters: List[float] = []

        # Create rank logs for ranks 0..3
        for f_rank in range(4):
            f_w_iters = [
                100.1 + f_rank * 10.0,
                100.2 + f_rank * 10.0,
                100.3 + f_rank * 10.0,
                100.4 + f_rank * 10.0,
                100.5 + f_rank * 10.0,
            ]
            f_r_iters = [
                200.1 + f_rank * 10.0,
                200.2 + f_rank * 10.0,
                200.3 + f_rank * 10.0,
                200.4 + f_rank * 10.0,
                200.5 + f_rank * 10.0,
            ]
            f_all_w_iters.extend(f_w_iters)
            f_all_r_iters.extend(f_r_iters)

            f_rank_log_lines = [
                "LSMIO benchmark initialization...",
                "Bench-WRITE:",
                "write,1500.50,0.75,1024,1024,5",
            ]
            for f_val in f_w_iters:
                f_rank_log_lines.append(f"iwrite,{f_val}")
            f_rank_log_lines.extend(
                [
                    "Bench-READ:",
                    "read,3000.50,0.35,1024,1024,5",
                ]
            )
            for f_val in f_r_iters:
                f_rank_log_lines.append(f"iread,{f_val}")

            f_rank_file = os.path.join(f_combo_logs_dir, f"rank_{f_rank}.log")
            with open(f_rank_file, "w") as f_f:
                f_f.write("\n".join(f_rank_log_lines) + "\n")

        # Extract metrics
        f_extracted = LsmioLogExtractor.extractPointCombo(f_pt, f_combo)
        self.assertIn("write", f_extracted)
        self.assertIn("read", f_extracted)

        # Validate write statistics and exact math.fsum stability
        f_w = f_extracted["write"]
        self.assertEqual(len(f_w["iterations"]), 20)
        self.assertEqual(f_w["max"], max(f_all_w_iters))
        self.assertEqual(f_w["min"], min(f_all_w_iters))
        f_expected_w_mean = math.fsum(f_all_w_iters) / len(f_all_w_iters)
        self.assertEqual(f_w["mean"], f_expected_w_mean)
        self.assertEqual(f_w["bw"], 1500.50)
        self.assertEqual(f_w["latency"], 0.75)
        self.assertEqual(f_w["block_kib"], 1024)
        self.assertEqual(f_w["xfer_kib"], 1024)
        self.assertEqual(f_w["iter"], 5)

        # Validate read statistics and exact math.fsum stability
        f_r = f_extracted["read"]
        self.assertEqual(len(f_r["iterations"]), 20)
        self.assertEqual(f_r["max"], max(f_all_r_iters))
        self.assertEqual(f_r["min"], min(f_all_r_iters))
        f_expected_r_mean = math.fsum(f_all_r_iters) / len(f_all_r_iters)
        self.assertEqual(f_r["mean"], f_expected_r_mean)
        self.assertEqual(f_r["bw"], 3000.50)
        self.assertEqual(f_r["latency"], 0.35)

        # Missing rank log raises ExtractionError
        f_other_combo = f_plan.combinations[1]
        with self.assertRaises(ExtractionError) as f_ctx:
            LsmioLogExtractor.extractPointCombo(f_pt, f_other_combo)
        self.assertIn("Rank log file does not exist", str(f_ctx.exception))

        # Symlink rank log rejected
        f_sym_combo_dir = os.path.join(
            f_pt.pointDir, "logs", f_plan.combinations[2].name
        )
        os.makedirs(f_sym_combo_dir, exist_ok=True)
        for f_r_idx in range(4):
            os.symlink(
                os.path.join(f_combo_logs_dir, f"rank_{f_r_idx}.log"),
                os.path.join(f_sym_combo_dir, f"rank_{f_r_idx}.log"),
            )
        with self.assertRaises(ExtractionError) as f_ctx:
            LsmioLogExtractor.extractPointCombo(f_pt, f_plan.combinations[2])
        self.assertIn("must not be a symlink", str(f_ctx.exception))

    def testLmpLogExtractor(self) -> None:
        """Tests throughput metric extraction from LAMMPS stdout logs."""
        f_run_root, f_plan, _ = self._setupSucceededRun(
            "run-lmp-extract-001", "lmp", "local", "FS"
        )
        f_resolved = RunRootResolver.resolve(f_run_root)
        f_pt = f_resolved.points[0]
        f_combo0 = f_plan.combinations[0]
        f_combo1 = f_plan.combinations[1]

        f_logs_dir = os.path.join(f_pt.pointDir, "logs")
        os.makedirs(f_logs_dir, exist_ok=True)

        # 1. Format 1: "write, 1MB, 789.25"
        f_log_path0 = os.path.join(f_logs_dir, f"lmp_{f_combo0.name}.stdout")
        with open(f_log_path0, "w") as f_f:
            f_f.write(
                "LAMMPS (2 Aug 2023)\n"
                "Setting up run ...\n"
                "Memory usage per processor = 12.0 Mbytes\n"
                "write, 1MB, 789.25\n"
                "Total wall time: 0:00:10\n"
            )

        f_extracted0 = LmpLogExtractor.extractPointCombo(f_pt, f_combo0)
        self.assertEqual(f_extracted0["write"]["throughput"], 789.25)
        self.assertEqual(f_extracted0["write"]["bw(MiB/s)"], 789.25)

        # 2. Format 2: ".write, bw: 654.32"
        f_log_path1 = os.path.join(f_logs_dir, f"lmp_{f_combo1.name}.stdout")
        with open(f_log_path1, "w") as f_f:
            f_f.write(
                "LAMMPS (2 Aug 2023)\n"
                "Setting up run ...\n"
                ".write, bw: 654.32\n"
                "Total wall time: 0:00:15\n"
            )

        f_extracted1 = LmpLogExtractor.extractPointCombo(f_pt, f_combo1)
        self.assertEqual(f_extracted1["write"]["throughput"], 654.32)

        # 3. Missing log file raises ExtractionError
        f_combo2 = f_plan.combinations[2]
        with self.assertRaises(ExtractionError) as f_ctx:
            LmpLogExtractor.extractPointCombo(f_pt, f_combo2)
        self.assertIn("Log file does not exist", str(f_ctx.exception))

        # 4. Malformed log file (missing throughput line)
        f_bad_path = os.path.join(f_logs_dir, f"lmp_{f_combo2.name}.stdout")
        with open(f_bad_path, "w") as f_f:
            f_f.write("LAMMPS output without write throughput\n")
        with self.assertRaises(ExtractionError) as f_ctx:
            LmpLogExtractor.extractPointCombo(f_pt, f_combo2)
        self.assertIn("could not extract write throughput metric", str(f_ctx.exception))

        # 5. Symlink log file rejected
        f_sym_path = os.path.join(
            f_logs_dir, f"lmp_{f_plan.combinations[3].name}.stdout"
        )
        os.symlink(f_log_path0, f_sym_path)
        with self.assertRaises(ExtractionError) as f_ctx:
            LmpLogExtractor.extractPointCombo(f_pt, f_plan.combinations[3])
        self.assertIn("must not be a symlink", str(f_ctx.exception))

    def testReportGeneratorsCsvSchemas(self) -> None:
        """Tests exact column schemas for Stage 1 intermediate and Stage 2 master CSV reports across all benchmarks."""
        f_out_dir = os.path.join(self.m_temp_dir, "csv_reports_test")
        os.makedirs(f_out_dir, exist_ok=True)

        # 1. IOR Master Report CSV (30 columns)
        f_run_root_ior, f_plan_ior, _ = self._setupSucceededRun(
            "run-ior-report-001", "ior", "local", "BASE"
        )
        f_resolved_ior = RunRootResolver.resolve(f_run_root_ior)
        f_extracted_ior = {
            f_resolved_ior.points[0].pointId: {
                f_c.name: {
                    "write": {
                        "_raw_values": [
                            "100.0",
                            "90.0",
                            "95.0",
                            "2.0",
                            "100.0",
                            "90.0",
                            "95.0",
                            "2.0",
                            "1.0",
                            "NA",
                            "NA",
                            "0",
                            "1",
                            "1",
                            "1",
                            "0",
                            "0",
                            "1",
                            "0",
                            "0",
                            "1",
                            "1048576",
                            "1048576",
                            "1.0",
                            "POSIX",
                            "0",
                        ]
                    },
                    "read": {
                        "_raw_values": [
                            "200.0",
                            "180.0",
                            "190.0",
                            "3.0",
                            "200.0",
                            "180.0",
                            "190.0",
                            "3.0",
                            "0.5",
                            "NA",
                            "NA",
                            "0",
                            "1",
                            "1",
                            "1",
                            "0",
                            "0",
                            "1",
                            "0",
                            "0",
                            "1",
                            "1048576",
                            "1048576",
                            "1.0",
                            "POSIX",
                            "0",
                        ]
                    },
                }
                for f_c in f_plan_ior.combinations
            }
        }
        f_ior_files = IorReportGenerator.generate(
            f_resolved_ior, f_extracted_ior, f_out_dir, f_format="csv"
        )
        self.assertIn("ior-report.csv", f_ior_files)
        f_ior_csv_path = f_ior_files["ior-report.csv"]
        self.assertTrue(os.path.isfile(f_ior_csv_path))

        with open(f_ior_csv_path, "r") as f_f:
            f_ior_rows = [line.strip() for line in f_f if line.strip()]
        # 6 combos * 2 operations (write, read) = 12 rows
        self.assertEqual(len(f_ior_rows), 12)
        for f_row in f_ior_rows:
            f_cols = f_row.split(",")
            self.assertEqual(
                len(f_cols), 30, f"Expected 30 columns in IOR row: {f_row}"
            )

        # 2. LSMIO Stage 1 (bmtool 7-column agg files) & Stage 2 Master (10 columns)
        f_run_root_lsm, f_plan_lsm, _ = self._setupSucceededRun(
            "run-lsm-report-001", "lsmio", "local", "NATIVE"
        )
        f_resolved_lsm = RunRootResolver.resolve(f_run_root_lsm)
        f_stage1_header = (
            "access,max(MiB)/s,min(MiB/s),mean(MiB/s),total(MiB),total(Ops),iteration"
        )
        f_extracted_lsm = {
            f_resolved_lsm.points[0].pointId: {
                f_c.name: {
                    "bmtool_agg": {
                        "lines": [
                            f_stage1_header,
                            "write,1300,1100,1200,2559.96,40960,10",
                            "read,2500,2300,2400,2559.96,40960,10",
                        ],
                        "ranks": 1,
                    },
                }
                for f_c in f_plan_lsm.combinations
            }
        }
        f_lsm_files = LsmioReportGenerator.generate(
            f_resolved_lsm, f_extracted_lsm, f_out_dir, f_format="csv"
        )
        self.assertIn("lsm-report.csv", f_lsm_files)
        # No rank logs on disk (NB-R2-1): the phase hook skips them, writes no file
        self.assertNotIn("lsm-phase-report.csv", f_lsm_files)
        self.assertFalse(
            os.path.exists(os.path.join(f_out_dir, "lsm-phase-report.csv"))
        )

        # Verify Stage 1 files (agg-<stripe_count>-<stripe_size>-report.csv)
        for f_c in f_plan_lsm.combinations:
            f_stage1_path = os.path.join(
                f_out_dir, "1", f"agg-{f_c.stripe_count}-{f_c.block_size}-report.csv"
            )
            self.assertTrue(
                os.path.isfile(f_stage1_path), f"Missing Stage 1 file: {f_stage1_path}"
            )
            with open(f_stage1_path, "r") as f_f:
                f_lines = [l.strip() for l in f_f if l.strip()]
            self.assertEqual(len(f_lines), 3)
            self.assertEqual(f_lines[0], f_stage1_header)
            self.assertEqual(len(f_lines[1].split(",")), 7)
            self.assertEqual(len(f_lines[2].split(",")), 7)

        # Verify Stage 2 master file (lsm-report.csv): no header, bmtool row format
        f_lsm_csv_path = f_lsm_files["lsm-report.csv"]
        with open(f_lsm_csv_path, "r") as f_f:
            f_lsm_rows = [line.strip() for line in f_f if line.strip()]
        self.assertEqual(len(f_lsm_rows), 12)
        for f_row in f_lsm_rows:
            f_cols = f_row.split(",")
            self.assertEqual(
                len(f_cols), 10, f"Expected 10 columns in LSMIO row: {f_row}"
            )
        self.assertIn("1,16,1M,write,1300,1100,1200,2559.96,40960,10", f_lsm_rows)

        # 3. LAMMPS Master Report CSV (4 columns)
        f_run_root_lmp, f_plan_lmp, _ = self._setupSucceededRun(
            "run-lmp-report-001", "lmp", "local", "FS"
        )
        f_resolved_lmp = RunRootResolver.resolve(f_run_root_lmp)
        f_extracted_lmp = {
            f_resolved_lmp.points[0].pointId: {
                f_c.name: {"write": {"throughput": 456.78}}
                for f_c in f_plan_lmp.combinations
            }
        }
        f_lmp_files = LmpReportGenerator.generate(
            f_resolved_lmp, f_extracted_lmp, f_out_dir, f_format="csv"
        )
        self.assertIn("lmp-report.csv", f_lmp_files)
        f_lmp_csv_path = f_lmp_files["lmp-report.csv"]

        with open(f_lmp_csv_path, "r") as f_f:
            f_lmp_rows = [line.strip() for line in f_f if line.strip()]
        self.assertEqual(len(f_lmp_rows), 6)
        for f_row in f_lmp_rows:
            f_cols = f_row.split(",")
            self.assertEqual(len(f_cols), 4, f"Expected 4 columns in LMP row: {f_row}")

    @staticmethod
    def _syntheticLsmioExtracted(
        f_resolved: ResolvedRun, f_plan: RunPlan
    ) -> Dict[str, Dict[str, Any]]:
        """Extracted data with a bmtool aggregate for every point and combination."""
        return {
            f_pt.pointId: {
                f_c.name: {
                    "bmtool_agg": {
                        "lines": [
                            "access,max(MiB)/s,min(MiB/s),mean(MiB/s),total(MiB),total(Ops),iteration",
                            "write,1300,1100,1200,2559.96,40960,10",
                            "read,2500,2300,2400,2559.96,40960,10",
                        ],
                        "ranks": 1,
                    },
                }
                for f_c in f_plan.combinations
            }
            for f_pt in f_resolved.points
        }

    @staticmethod
    def _writePhaseLog(f_path: str, f_lines: List[str]) -> None:
        os.makedirs(os.path.dirname(f_path), exist_ok=True)
        with open(f_path, "w", encoding="utf-8") as f_f:
            f_f.write("\n".join(f_lines) + "\n")

    @staticmethod
    def _readCsvRows(f_path: str) -> List[Dict[str, str]]:
        with open(f_path, "r", newline="", encoding="utf-8") as f_f:
            return list(csv.DictReader(f_f))

    @staticmethod
    def _readBytes(f_path: str) -> bytes:
        with open(f_path, "rb") as f_f:
            return f_f.read()

    def testLsmioReportGeneratorWritesPhaseReportFromRankLogs(self) -> None:
        """Real rank logs with phase rows give lsm-phase-report.csv and change no other report (INV-22)."""
        f_run_root, f_plan, _ = self._setupSucceededRun(
            "run-lsm-phase-001", "lsmio", "local", "NATIVE"
        )
        f_resolved = RunRootResolver.resolve(f_run_root)
        f_pt = f_resolved.points[0]
        f_combos = list(f_plan.combinations)
        for f_idx, f_combo in enumerate(f_combos):
            self._writePhaseLog(
                os.path.join(f_pt.pointDir, "logs", f_combo.name, "rank_0.log"),
                rankLogLines(
                    [sampleSuite(f_bytes=(100 + f_idx) * ONE_MIB)],
                    f_header=[" mpi-barrier: 1", " durability: engine"],
                ),
            )
        f_extracted = extractRun(f_resolved)

        f_out_dir = os.path.join(self.m_temp_dir, "phase_reports")
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_files = LsmioReportGenerator.generate(
                f_resolved, f_extracted, f_out_dir, f_format="json"
            )
        f_warn.assert_not_called()

        f_phase_path = os.path.join(f_out_dir, "lsm-phase-report.csv")
        self.assertEqual(f_files["lsm-phase-report.csv"], f_phase_path)
        with open(f_phase_path, "r", encoding="utf-8") as f_f:
            self.assertEqual(
                f_f.readline().rstrip("\n"), ",".join(PHASE_REPORT_COLUMNS)
            )
        f_rows = self._readCsvRows(f_phase_path)
        self.assertEqual(len(f_rows), 4 * len(f_combos))

        f_block_size = {"64K": 64, "1M": 1024, "8M": 8192}
        f_ordered = sorted(
            enumerate(f_combos),
            key=lambda f_item: (
                int(f_item[1].stripe_count),
                f_block_size[str(f_item[1].block_size)],
            ),
        )
        for f_group, (f_idx, f_combo) in enumerate(f_ordered):
            f_chunk = f_rows[4 * f_group : 4 * f_group + 4]
            self.assertEqual(
                [(f_r["iteration"], f_r["side"]) for f_r in f_chunk],
                [("0", "write"), ("0", "read"), ("1", "write"), ("1", "read")],
            )
            for f_row in f_chunk:
                self.assertEqual(f_row["nodes"], str(f_pt.scalePoint.nodes))
                self.assertEqual(f_row["stripe"], str(f_combo.stripe_count))
                self.assertEqual(f_row["block"], str(f_combo.block_size))
                self.assertEqual(f_row["prefix"], PREFIX)
                self.assertEqual(f_row["bytes"], str((100 + f_idx) * ONE_MIB))
                self.assertEqual(f_row["legacy_check"], "ok")
                self.assertEqual(f_row["durability"], "engine")
                self.assertEqual(
                    f_row["source_log"],
                    os.path.relpath(
                        os.path.join(f_pt.pointDir, "logs", f_combo.name, "rank_0.log"),
                        f_run_root,
                    ),
                )
            f_first_write, f_first_read = f_chunk[0], f_chunk[1]
            self.assertEqual(f_first_write["full_us"], "1552000")
            self.assertEqual(f_first_write["open_us"], "2000")
            self.assertEqual(f_first_write["data_us"], "1000000")
            self.assertEqual(f_first_write["close_us"], "500000")
            self.assertEqual(f_first_write["delete_us"], "50000")
            self.assertEqual(f_first_write["legacy_us"], "1500000")
            self.assertNotIn("gap_us", f_first_write)
            self.assertNotIn("gap_us", f_first_read)
        # The first combination moved 100 MiB: 100 MiB / 1.552 s
        f_base_row = next(f_r for f_r in f_rows if f_r["bytes"] == str(100 * ONE_MIB))
        self.assertEqual(f_base_row["full_mibs"], "64.43")

        # Same extracted data, no rank logs left: no phase report, other reports unchanged
        shutil.rmtree(os.path.join(f_pt.pointDir, "logs"))
        f_out_plain = os.path.join(self.m_temp_dir, "phase_reports_plain")
        f_files_plain = LsmioReportGenerator.generate(
            f_resolved, f_extracted, f_out_plain, f_format="json"
        )
        self.assertNotIn("lsm-phase-report.csv", f_files_plain)
        self.assertFalse(
            os.path.exists(os.path.join(f_out_plain, "lsm-phase-report.csv"))
        )
        f_compared = ["lsm-report.csv", "lsm-report.json"] + sorted(
            os.path.relpath(f_path, f_out_dir)
            for f_path in f_files.values()
            if os.path.basename(f_path).startswith("agg-")
        )
        self.assertEqual(len(f_compared), 2 + len(f_combos))
        for f_name in f_compared:
            self.assertEqual(
                self._readBytes(os.path.join(f_out_dir, f_name)),
                self._readBytes(os.path.join(f_out_plain, f_name)),
                f_name,
            )
        self.assertEqual(
            sorted(os.listdir(f_out_plain)),
            sorted(set(os.listdir(f_out_dir)) - {"lsm-phase-report.csv"}),
        )

    def testLsmioReportGeneratorSkipsMissingRankLogs(self) -> None:
        """A point whose rank logs are partly missing gives rows from the existing ones, never an error."""
        f_run_root, f_plan, _ = self._setupSucceededRun(
            "run-lsm-phase-002", "lsmio", "bake", "NATIVE"
        )
        f_resolved = RunRootResolver.resolve(f_run_root)
        f_pt = f_resolved.getPoint(2)
        self.assertEqual(f_pt.scalePoint.tasks, 4)
        f_combo = f_plan.combinations[0]
        f_logs = []
        for f_rank in (1, 3):
            f_log = os.path.join(
                f_pt.pointDir, "logs", f_combo.name, f"rank_{f_rank}.log"
            )
            self._writePhaseLog(f_log, rankLogLines([sampleSuite()]))
            f_logs.append(f_log)
        f_extracted = self._syntheticLsmioExtracted(f_resolved, f_plan)

        f_out_dir = os.path.join(self.m_temp_dir, "phase_reports_partial")
        with patch.object(phasereport.Console, "warning") as f_warn:
            f_files = LsmioReportGenerator.generate(
                f_resolved, f_extracted, f_out_dir, f_format="csv"
            )
        f_warn.assert_not_called()

        f_rows = self._readCsvRows(f_files["lsm-phase-report.csv"])
        self.assertEqual(len(f_rows), 4)
        for f_row in f_rows:
            self.assertEqual(f_row["nodes"], str(f_pt.scalePoint.nodes))
            self.assertEqual(f_row["stripe"], str(f_combo.stripe_count))
            self.assertEqual(f_row["block"], str(f_combo.block_size))
            self.assertEqual(
                f_row["source_log"], os.path.relpath(f_logs[0], f_run_root)
            )
        self.assertIn("lsm-report.csv", f_files)

    def testFindRankLogSearchOrder(self) -> None:
        """findRankLog prefers the recorded log_path, then stdout_path, then the default layout; else None."""
        f_dir = os.path.join(self.m_temp_dir, "find-rank-log")
        f_payload: Dict[str, Any] = {}
        f_point = SimpleNamespace(
            pointDir=f_dir,
            pointId="p0",
            getRankResult=lambda f_rank, f_combo: SimpleNamespace(payload=f_payload),
        )
        f_combo = SimpleNamespace(name="combo")
        f_default = os.path.join(f_dir, "logs", "combo", "rank_0.log")
        f_stdout = os.path.join(f_dir, "recorded.stdout")
        f_log = os.path.join(f_dir, "recorded.log")

        self.assertIsNone(LsmioLogExtractor.findRankLog(f_point, f_combo, 0))
        f_payload.update({"stdout_path": f_stdout, "log_path": f_log})
        self.assertIsNone(LsmioLogExtractor.findRankLog(f_point, f_combo, 0))

        self._writePhaseLog(f_default, ["default"])
        self.assertEqual(LsmioLogExtractor.findRankLog(f_point, f_combo, 0), f_default)
        self._writePhaseLog(f_stdout, ["stdout"])
        self.assertEqual(LsmioLogExtractor.findRankLog(f_point, f_combo, 0), f_stdout)
        self._writePhaseLog(f_log, ["log"])
        self.assertEqual(LsmioLogExtractor.findRankLog(f_point, f_combo, 0), f_log)
        # A rank the point has no rank record for falls back to the default layout
        f_point.getRankResult = lambda f_rank, f_combo: None
        self.assertEqual(LsmioLogExtractor.findRankLog(f_point, f_combo, 0), f_default)

    def testReportGeneratorsJsonFormat(self) -> None:
        """Tests structured JSON report generation across all benchmarks."""
        f_out_dir = os.path.join(self.m_temp_dir, "json_reports_test")
        os.makedirs(f_out_dir, exist_ok=True)

        # 1. IOR JSON
        f_run_root_ior, f_plan_ior, _ = self._setupSucceededRun(
            "run-ior-json-001", "ior", "local", "BASE"
        )
        f_resolved_ior = RunRootResolver.resolve(f_run_root_ior)
        f_extracted_ior = {
            f_resolved_ior.points[0].pointId: {
                f_c.name: {"write": {"Max(MiB)": 1000.0}, "read": {"Max(MiB)": 2000.0}}
                for f_c in f_plan_ior.combinations
            }
        }
        f_ior_files = IorReportGenerator.generate(
            f_resolved_ior, f_extracted_ior, f_out_dir, f_format="json"
        )
        self.assertIn("ior-report.json", f_ior_files)
        with open(f_ior_files["ior-report.json"], "r") as f_f:
            f_json_ior = json.load(f_f)
        self.assertEqual(f_json_ior["target"], "ior")
        self.assertEqual(f_json_ior["run_id"], "run-ior-json-001")
        self.assertEqual(len(f_json_ior["points"]), 1)

        # 2. LSMIO JSON
        f_run_root_lsm, f_plan_lsm, _ = self._setupSucceededRun(
            "run-lsm-json-001", "lsmio", "local", "NATIVE"
        )
        f_resolved_lsm = RunRootResolver.resolve(f_run_root_lsm)
        f_extracted_lsm = {
            f_resolved_lsm.points[0].pointId: {
                f_c.name: {"write": {"mean": 1200.0}, "read": {"mean": 2400.0}}
                for f_c in f_plan_lsm.combinations
            }
        }
        f_lsm_files = LsmioReportGenerator.generate(
            f_resolved_lsm, f_extracted_lsm, f_out_dir, f_format="json"
        )
        self.assertIn("lsm-report.json", f_lsm_files)
        with open(f_lsm_files["lsm-report.json"], "r") as f_f:
            f_json_lsm = json.load(f_f)
        self.assertEqual(f_json_lsm["target"], "lsmio")
        self.assertEqual(f_json_lsm["run_id"], "run-lsm-json-001")

        # 3. LAMMPS JSON
        f_run_root_lmp, f_plan_lmp, _ = self._setupSucceededRun(
            "run-lmp-json-001", "lmp", "local", "FS"
        )
        f_resolved_lmp = RunRootResolver.resolve(f_run_root_lmp)
        f_extracted_lmp = {
            f_resolved_lmp.points[0].pointId: {
                f_c.name: {"write": {"throughput": 456.78}}
                for f_c in f_plan_lmp.combinations
            }
        }
        f_lmp_files = LmpReportGenerator.generate(
            f_resolved_lmp, f_extracted_lmp, f_out_dir, f_format="json"
        )
        self.assertIn("lmp-report.json", f_lmp_files)
        with open(f_lmp_files["lmp-report.json"], "r") as f_f:
            f_json_lmp = json.load(f_f)
        self.assertEqual(f_json_lmp["target"], "lmp")
        self.assertEqual(f_json_lmp["run_id"], "run-lmp-json-001")

    def testConsoleSummaryFormatterTableOutput(self) -> None:
        """Tests formatted ASCII summary table generation for IOR, LSMIO, and LAMMPS."""
        # 1. IOR Table
        f_run_root_ior, f_plan_ior, _ = self._setupSucceededRun(
            "run-ior-table-001", "ior", "local", "BASE"
        )
        f_resolved_ior = RunRootResolver.resolve(f_run_root_ior)
        f_extracted_ior = {
            f_resolved_ior.points[0].pointId: {
                f_c.name: {
                    "write": {
                        "Mean(MiB)": 1100.25,
                        "Mean(OPs)": 1100.25,
                        "Mean(s)": 1.50,
                    },
                    "read": {
                        "Mean(MiB)": 2200.50,
                        "Mean(OPs)": 2200.50,
                        "Mean(s)": 0.75,
                    },
                }
                for f_c in f_plan_ior.combinations
            }
        }
        f_tbl_ior = ConsoleSummaryFormatter.formatSummaryTable(
            f_resolved_ior, f_extracted_ior
        )
        self.assertIn("Benchmark", f_tbl_ior)
        self.assertIn("Variant", f_tbl_ior)
        self.assertIn("Point ID", f_tbl_ior)
        self.assertIn("Tasks/Cores", f_tbl_ior)
        self.assertIn("Combination", f_tbl_ior)
        self.assertIn("Operation", f_tbl_ior)
        self.assertIn("Throughput MB/s", f_tbl_ior)
        self.assertIn("IOPS", f_tbl_ior)
        self.assertIn("Duration", f_tbl_ior)
        self.assertIn("IOR", f_tbl_ior)
        self.assertIn("1100.25", f_tbl_ior)
        self.assertIn("2200.50", f_tbl_ior)

        # Verify 9-column headers and index 1 Variant
        f_ior_lines = [
            l.strip() for l in f_tbl_ior.splitlines() if l.strip().startswith("|")
        ]
        f_ior_header_cols = [c.strip() for c in f_ior_lines[0].split("|")[1:-1]]
        self.assertEqual(len(f_ior_header_cols), 9)
        self.assertEqual(f_ior_header_cols[0], "Benchmark")
        self.assertEqual(f_ior_header_cols[1], "Variant")
        self.assertEqual(f_ior_header_cols[2], "Point ID")
        self.assertEqual(f_ior_header_cols[3], "Tasks/Cores")
        self.assertEqual(f_ior_header_cols[4], "Combination")
        self.assertEqual(f_ior_header_cols[5], "Operation")
        self.assertEqual(f_ior_header_cols[6], "Throughput MB/s")
        self.assertEqual(f_ior_header_cols[7], "IOPS")
        self.assertEqual(f_ior_header_cols[8], "Duration")

        # Verify default '-' variant in data row
        f_ior_row_cols = [c.strip() for c in f_ior_lines[1].split("|")[1:-1]]
        self.assertEqual(f_ior_row_cols[1], "-")

        # 2. LSMIO Table
        f_run_root_lsm, f_plan_lsm, _ = self._setupSucceededRun(
            "run-lsm-table-001", "lsmio", "local", "NATIVE"
        )
        f_resolved_lsm = RunRootResolver.resolve(f_run_root_lsm)
        f_extracted_lsm = {
            f_resolved_lsm.points[0].pointId: {
                f_c.name: {
                    "write": {"mean": 1250.75, "latency": 0.85},
                    "read": {"mean": 2450.25, "latency": 0.42},
                }
                for f_c in f_plan_lsm.combinations
            }
        }
        f_tbl_lsm = ConsoleSummaryFormatter.formatSummaryTable(
            f_resolved_lsm, f_extracted_lsm
        )
        self.assertIn("LSMIO", f_tbl_lsm)
        self.assertIn("1250.75", f_tbl_lsm)
        self.assertIn("2450.25", f_tbl_lsm)
        self.assertIn("0.850ms", f_tbl_lsm)

        # 3. LAMMPS Table
        f_run_root_lmp, f_plan_lmp, _ = self._setupSucceededRun(
            "run-lmp-table-001", "lmp", "local", "FS"
        )
        f_resolved_lmp = RunRootResolver.resolve(f_run_root_lmp)
        f_extracted_lmp = {
            f_resolved_lmp.points[0].pointId: {
                f_c.name: {"write": {"throughput": 876.54}}
                for f_c in f_plan_lmp.combinations
            }
        }
        f_tbl_lmp = ConsoleSummaryFormatter.formatSummaryTable(
            f_resolved_lmp, f_extracted_lmp
        )
        self.assertIn("LMP", f_tbl_lmp)
        self.assertIn("876.54", f_tbl_lmp)

        # 4. LSMIO Table with explicit Variant
        f_run_root_var, f_plan_var, _ = self._setupSucceededRun(
            "run-lsm-table-var-001",
            "lsmio",
            "baseline",
            "NATIVE",
            f_variant="footer-btree",
        )
        f_resolved_var = RunRootResolver.resolve(f_run_root_var)
        f_extracted_var = {
            f_resolved_var.points[0].pointId: {
                f_c.name: {
                    "write": {"mean": 1350.50, "latency": 0.72},
                    "read": {"mean": 2550.75, "latency": 0.38},
                }
                for f_c in f_plan_var.combinations
            }
        }
        f_tbl_var = ConsoleSummaryFormatter.formatSummaryTable(
            f_resolved_var, f_extracted_var
        )
        self.assertIn("LSMIO", f_tbl_var)
        self.assertIn("Variant", f_tbl_var)
        self.assertIn("footer-btree", f_tbl_var)
        f_var_lines = [
            l.strip() for l in f_tbl_var.splitlines() if l.strip().startswith("|")
        ]
        f_var_row_cols = [c.strip() for c in f_var_lines[1].split("|")[1:-1]]
        self.assertEqual(f_var_row_cols[1], "footer-btree")

    def testBmtoolComboOrderAndGenerateReportsForStripeOne(self) -> None:
        """_bmtoolComboOrder orders stripe 1 before 4 before 16, and generateReports handles c1_b*."""
        f_combos = [
            Combination(16, "8M", 16, 8388608, 256, 128),
            Combination(4, "64K", 4, 65536, 32768, 16384),
            Combination(1, "8M", 1, 8388608, 256, 128),
            Combination(1, "64K", 1, 65536, 32768, 16384),
            Combination(1, "1M", 1, 1048576, 2048, 1024),
        ]
        f_sorted = sorted(f_combos, key=runparse._bmtoolComboOrder)
        self.assertEqual(
            [(f_c.stripe_count, f_c.block_size) for f_c in f_sorted],
            [(1, "64K"), (1, "1M"), (1, "8M"), (4, "64K"), (16, "8M")],
        )

        f_cirrus = self.m_registry.getProfile("CIRRUS")
        f_run_id = "run-c1-report-001"
        f_plan = RunPlanner.createPlan(
            f_request=RunRequest("lsmio", "local"),
            f_profile=f_cirrus,
            f_run_id_source=lambda: f_run_id,
        )
        f_store = ArtifactStore(self.m_temp_dir, f_run_id)
        f_store.allocateRun(f_plan)
        f_sp = f_plan.scale_points[0]
        f_store.preparePoint(f_sp, f_ordinal=0)
        f_ev = EvidenceStore(f_store.layout, f_plan=f_plan)
        f_handle = JobHandle("slurm", "5001")
        f_ev.recordSubmissionRequested(f_sp, "client", f_ordinal=0)
        f_ev.recordSubmissionDispatched(f_sp, "client", f_ordinal=0)
        f_ev.recordSubmissionRecorded(
            f_sp, "client", f_handle=f_handle, f_ordinal=0
        )
        f_ev.recordWorkerEvent(
            f_sp, 1, EvidenceKind.CONTROLLER_STARTED, f_ordinal=0
        )
        for f_c in f_plan.combinations:
            f_ev.recordControllerResult(
                f_sp, f_c, f_payload={"exit_code": 0, "status": "success"}, f_ordinal=0
            )
            f_ev.recordRankResult(
                f_sp, 0, f_c, f_payload={"exit_code": 0, "status": "success"}, f_ordinal=0
            )
        f_ev.recordSchedulerObservation(
            f_sp,
            "reconciler",
            1,
            f_payload={"state": "succeeded", "handle": f_handle.toDict()},
            f_ordinal=0,
        )
        f_ev.recordWholeRunSucceeded("client", 1, f_payload={"summary": "all passed"})

        f_resolved = RunRootResolver.resolve(f_store.layout.runRoot)
        f_stage1_header = (
            "access,max(MiB)/s,min(MiB/s),mean(MiB/s),total(MiB),total(Ops),iteration"
        )
        f_extracted = {
            f_resolved.points[0].pointId: {
                f_c.name: {
                    "bmtool_agg": {
                        "lines": [
                            f_stage1_header,
                            "write,1300,1100,1200,2559.96,40960,10",
                            "read,2500,2300,2400,2559.96,40960,10",
                        ],
                        "ranks": 1,
                    },
                }
                for f_c in f_plan.combinations
            }
        }
        f_out_dir = os.path.join(self.m_temp_dir, "out-c1")
        f_files = generateReports(f_resolved, f_extracted, f_out_dir, f_format="csv")
        self.assertIn("lsm-report.csv", f_files)
        for f_block in ("1M", "64K", "8M"):
            self.assertTrue(
                os.path.isfile(
                    os.path.join(f_out_dir, "1", f"agg-1-{f_block}-report.csv")
                )
            )
        with open(f_files["lsm-report.csv"], "r", encoding="utf-8") as f_f:
            f_rows = [f_line.strip() for f_line in f_f if f_line.strip()]
        self.assertEqual(len(f_rows), 6)
        self.assertTrue(all(f_row.startswith("1,1,") for f_row in f_rows))


IOR_SUMMARY_HEAD = (
    "Operation   Max(MiB)   Min(MiB)  Mean(MiB)     StdDev   Max(OPs)   Min(OPs)  Mean(OPs)"
    "     StdDev    Mean(s) Stonewl(s) Stonewl(MiB) Test# #Tasks tPN reps fPP reord reordoff"
    " reordrand seed segcnt blksiz    xsize aggs(MiB)   API RefNum"
)
IOR_SUMMARY_WRITE = (
    "write        1234.50    1000.00    1100.25      50.12    1234.50    1000.00    1100.25"
    "      50.12     1.500         NA           NA     0      1   1    1   0     0        1"
    "         0    0      1 1048576  1048576       1.0 POSIX      0"
)
IOR_SUMMARY_READ = IOR_SUMMARY_WRITE.replace("write ", "read  ", 1)


def _stubPoint(
    f_dir: str,
    f_ctrl_payload: Optional[Dict[str, Any]] = None,
    f_tasks: int = 1,
    f_state: PointRunState = PointRunState.SUCCEEDED,
) -> SimpleNamespace:
    """A resolved-point stand-in with the attributes the extractors read."""
    f_ctrl = (
        SimpleNamespace(payload=f_ctrl_payload) if f_ctrl_payload is not None else None
    )
    return SimpleNamespace(
        pointDir=f_dir,
        pointId="p0",
        state=f_state,
        scalePoint=SimpleNamespace(tasks=f_tasks, nodes=1, ppn=1),
        getControllerResult=lambda f_combo: f_ctrl,
        getRankResult=lambda f_rank, f_combo: None,
    )


def _stubRun(f_target: str, f_point: SimpleNamespace) -> SimpleNamespace:
    """A resolved-run stand-in with one point and one combination."""
    return SimpleNamespace(
        target=f_target,
        variant=None,
        runId="run0",
        points=[f_point],
        plan=SimpleNamespace(
            combinations=[SimpleNamespace(name="c", stripe_count=4, block_size="64K")]
        ),
    )


class LsmioExtractorPhaseBlockTest(unittest.TestCase):
    """The legacy extractor reads the same numbers whether or not a log has a phase block."""

    EXAMPLE_POINT = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "example",
        "lsmio-outputs",
        "4",
        "2023-07-02",
    )
    RANK_LOGS = [
        f"out-rocksdb-16-1M-2023-07-02-node{f_node}-0.txt.2"
        for f_node in (103, 105, 108, 113)
    ]

    def setUp(self) -> None:
        self.m_tmp = tempfile.TemporaryDirectory(prefix="lsmiotool-phase-block-")
        self.addCleanup(self.m_tmp.cleanup)
        self.m_combo = SimpleNamespace(name="c", stripe_count=16, block_size="1M")

    def _phaseBlock(self) -> str:
        """The block bm_base.cpp prints after the results: 10 write and 10 read phase rows."""
        f_lines = ["", f"Phases: {PREFIX}"]
        for f_side in ("write", "read"):
            for f_iteration in range(10):
                f_lines.append(
                    phaseRow(
                        f_side, f_iteration, ONE_MIB, timeline(f_iteration * 3000000)
                    )
                )
        return "\n".join(f_lines) + "\n"

    def _point(self, f_name: str, f_phased: bool) -> SimpleNamespace:
        """A 4-task point whose rank logs are the example logs, with or without the block."""
        f_dir = os.path.join(self.m_tmp.name, f_name)
        for f_rank, f_log in enumerate(self.RANK_LOGS):
            with open(
                os.path.join(self.EXAMPLE_POINT, f_log), "r", encoding="utf-8"
            ) as f_f:
                f_text = f_f.read()
            if f_phased:
                f_text = f_text.rstrip("\n") + "\n" + self._phaseBlock()
            f_path = os.path.join(f_dir, "logs", "c", f"rank_{f_rank}.log")
            os.makedirs(os.path.dirname(f_path), exist_ok=True)
            with open(f_path, "w", encoding="utf-8") as f_f:
                f_f.write(f_text)
        return _stubPoint(f_dir, f_tasks=4)

    def testPhaseBlockDoesNotChangeTheExtractedMetrics(self) -> None:
        f_plain = self._point("plain", False)
        f_phased = self._point("phased", True)

        # Non-vacuity: the phased logs do hold the phase block, the plain ones do not
        f_plain_log = os.path.join(f_plain.pointDir, "logs", "c", "rank_0.log")
        f_phased_log = os.path.join(f_phased.pointDir, "logs", "c", "rank_0.log")
        f_parsed = phasereport.parseRankLog(
            data.readBmtoolLines(f_phased_log), "rank_0"
        )
        self.assertTrue(f_parsed.hasRecords())
        self.assertEqual(
            {f_p: len(f_r) for f_p, f_r in f_parsed.m_records.items()}, {PREFIX: 20}
        )
        self.assertFalse(
            phasereport.parseRankLog(
                data.readBmtoolLines(f_plain_log), "rank_0"
            ).hasRecords()
        )

        f_expected = LsmioLogExtractor.extractPointCombo(f_plain, self.m_combo)
        f_actual = LsmioLogExtractor.extractPointCombo(f_phased, self.m_combo)
        self.assertEqual(f_actual, f_expected)

        self.assertEqual(
            f_expected["write"]["bmtool_row"],
            "write,731.39,457.88,623.48,10239.8,163840,10",
        )
        self.assertEqual(
            f_expected["read"]["bmtool_row"],
            "read,1231.2,1098.12,1165.55,10239.8,163840,10",
        )
        self.assertEqual(f_expected["bmtool_agg"]["ranks"], 4)
        self.assertEqual(len(f_expected["write"]["iterations"]), 40)


class RunParseExtractorGapTest(unittest.TestCase):
    """Log extractors, report generators and extraction helpers on unusual inputs."""

    def setUp(self) -> None:
        self.m_tmp = tempfile.TemporaryDirectory(prefix="lsmiotool-runparse-gap-")
        self.addCleanup(self.m_tmp.cleanup)
        self.m_dir = self.m_tmp.name
        self.m_combo = SimpleNamespace(name="c", stripe_count=4, block_size="64K")

    def _write(self, f_path: str, f_text: str) -> str:
        os.makedirs(os.path.dirname(f_path), exist_ok=True)
        with open(f_path, "w", encoding="utf-8") as f_f:
            f_f.write(f_text)
        return f_path

    def _iorLog(self, f_extra_line: str = "") -> str:
        return self._write(
            os.path.join(self.m_dir, "logs", "ior_c.stdout"),
            "Summary of all tests:\n"
            + f_extra_line
            + IOR_SUMMARY_HEAD
            + "\n"
            + IOR_SUMMARY_WRITE
            + "\n"
            + IOR_SUMMARY_READ
            + "\n"
            + "Finished: now\n",
        )

    def testFindLogPathPrefersTheRecordedOutputThenStdoutPath(self) -> None:
        for f_extractor in (IorLogExtractor, LmpLogExtractor):
            with self.subTest(f_extractor.__name__):
                f_stdout = self._write(
                    os.path.join(self.m_dir, f_extractor.__name__, "rec.stdout"), "x\n"
                )
                f_output = self._write(
                    os.path.join(self.m_dir, f_extractor.__name__, "rec.out"), "x\n"
                )
                f_dir = os.path.join(self.m_dir, f_extractor.__name__)

                f_only_stdout = _stubPoint(f_dir, {"stdout_path": f_stdout})
                self.assertEqual(
                    f_extractor.findLogPath(f_only_stdout, self.m_combo), f_stdout
                )
                f_both = _stubPoint(
                    f_dir, {"stdout_path": f_stdout, "output_path": f_output}
                )
                self.assertEqual(
                    f_extractor.findLogPath(f_both, self.m_combo), f_output
                )

    def testFindLogPathRejectsUnstatableAndNonRegularFiles(self) -> None:
        for f_extractor in (IorLogExtractor, LmpLogExtractor):
            f_dir = os.path.join(self.m_dir, f_extractor.__name__)
            f_point = _stubPoint(f_dir)
            with self.subTest(f"{f_extractor.__name__} non-regular"):
                os.makedirs(os.path.join(f_dir, "output.log"))
                with self.assertRaises(ExtractionError) as f_ctx:
                    f_extractor.findLogPath(f_point, self.m_combo)
                self.assertIn("must be a regular file", str(f_ctx.exception))
            with self.subTest(f"{f_extractor.__name__} lstat failure"):
                with patch("os.lstat", side_effect=OSError("denied")):
                    with self.assertRaises(ExtractionError) as f_ctx:
                        f_extractor.findLogPath(f_point, self.m_combo)
                self.assertIn("Failed to access log file", str(f_ctx.exception))

    def testIorExtractionSkipsNoiseLinesInsideTheSummary(self) -> None:
        self._iorLog(f_extra_line="noise between the heading and the rows\n")
        f_point = _stubPoint(self.m_dir)

        f_res = IorLogExtractor.extractPointCombo(f_point, self.m_combo)

        self.assertEqual(f_res["write"]["Max(MiB)"], 1234.50)
        self.assertEqual(f_res["read"]["API"], "POSIX")

    def testIorExtractionRejectsUnusableLogs(self) -> None:
        f_point = _stubPoint(self.m_dir)
        f_log = os.path.join(self.m_dir, "logs", "ior_c.stdout")

        self._write(f_log, "")
        with self.assertRaises(ExtractionError) as f_ctx:
            IorLogExtractor.extractPointCombo(f_point, self.m_combo)
        self.assertIn("Log file is empty", str(f_ctx.exception))

        self._write(
            f_log,
            "Summary of all tests:\nOperation Max(MiB) Min(MiB)\nwrite 1 2\nread 3 4\n",
        )
        with self.assertRaises(ExtractionError) as f_ctx:
            IorLogExtractor.extractPointCombo(f_point, self.m_combo)
        self.assertIn("expected >= 20 columns", str(f_ctx.exception))

        self._iorLog()
        with patch(
            "lsmiotool.lib.runparse.open", side_effect=OSError("denied"), create=True
        ):
            with self.assertRaises(ExtractionError) as f_ctx:
                IorLogExtractor.extractPointCombo(f_point, self.m_combo)
        self.assertIn("Failed to read log file", str(f_ctx.exception))

        with patch.object(data, "readBmtoolLines", side_effect=OSError("denied")):
            with self.assertRaises(ExtractionError) as f_ctx:
                IorLogExtractor.extractPointCombo(f_point, self.m_combo)
        self.assertIn("Failed to read log file", str(f_ctx.exception))

    def testLsmioExtractionRejectsUnusableRankLogs(self) -> None:
        f_log = os.path.join(self.m_dir, "logs", "c", "rank_0.log")
        f_point = _stubPoint(self.m_dir)

        def expect(f_message: str) -> None:
            with self.assertRaises(ExtractionError) as f_ctx:
                LsmioLogExtractor.extractPointCombo(f_point, self.m_combo)
            self.assertIn(f_message, str(f_ctx.exception))

        os.makedirs(f_log)
        expect("Rank log must be a regular file")
        os.rmdir(f_log)

        self._write(f_log, "")
        expect("Rank log is empty")

        self._write(f_log, "write,1,2,3,4,5\n")
        with patch("os.lstat", side_effect=OSError("denied")):
            expect("Failed to access rank log")
        with patch(
            "lsmiotool.lib.runparse.open", side_effect=OSError("denied"), create=True
        ):
            expect("Failed to read rank log")
        with patch.object(data, "readBmtoolLines", side_effect=OSError("denied")):
            expect("Failed to read rank log")

    def testLsmioExtractionTakesUnmarkedWriteAndReadLines(self) -> None:
        self._write(
            os.path.join(self.m_dir, "logs", "c", "rank_0.log"),
            "write,12.5,3.0,1,2,3\nread,7.5,2.0,4,5,6\n",
        )

        f_res = LsmioLogExtractor.extractPointCombo(
            _stubPoint(self.m_dir), self.m_combo
        )

        self.assertEqual(f_res["write"]["first_line"], "write,12.5,3.0,1,2,3")
        self.assertEqual(f_res["write"]["bw"], 12.5)
        self.assertEqual(f_res["write"]["iter"], 3)
        self.assertEqual(f_res["read"]["first_line"], "read,7.5,2.0,4,5,6")
        self.assertEqual(f_res["read"]["xfer_kib"], 5)

    def testLsmioExtractionWithoutSummaryLinesUsesZeroLines(self) -> None:
        self._write(
            os.path.join(self.m_dir, "logs", "c", "rank_0.log"), "nothing useful\n"
        )

        f_res = LsmioLogExtractor.extractPointCombo(
            _stubPoint(self.m_dir), self.m_combo
        )

        self.assertEqual(f_res["write"]["first_line"], "write,0.0,0.0,0,0,0")
        self.assertEqual(f_res["read"]["first_line"], "read,0.0,0.0,0,0,0")
        self.assertEqual(f_res["write"]["bw"], 0.0)
        self.assertEqual(f_res["write"]["iter"], 0)
        self.assertEqual(f_res["read"]["iterations"], [])

    def testLmpExtractionRejectsUnreadableAndEmptyLogs(self) -> None:
        f_log = os.path.join(self.m_dir, "logs", "lmp_c.stdout")
        f_point = _stubPoint(self.m_dir)

        self._write(f_log, "")
        with self.assertRaises(ExtractionError) as f_ctx:
            LmpLogExtractor.extractPointCombo(f_point, self.m_combo)
        self.assertIn("Log file is empty", str(f_ctx.exception))

        self._write(f_log, "write: 1.0\n")
        with patch.object(data, "readBmtoolLines", side_effect=OSError("denied")):
            with self.assertRaises(ExtractionError) as f_ctx:
                LmpLogExtractor.extractPointCombo(f_point, self.m_combo)
        self.assertIn("Failed to read log file", str(f_ctx.exception))

    def testLmpFallbackLinesKeepTheLastPositiveThroughput(self) -> None:
        f_point = _stubPoint(self.m_dir)
        f_log = os.path.join(self.m_dir, "logs", "lmp_c.stdout")

        # Colon form with three fields reads the third; a later zero does not replace it
        self._write(f_log, "write: 1.0: 2.5\nwrite:0\n")
        f_res = LmpLogExtractor.extractPointCombo(f_point, self.m_combo)
        self.assertEqual(f_res["write"]["throughput"], 2.5)
        self.assertEqual(f_res["bmtool_field"], "write")

        # Colon form with two fields reads the second
        self._write(f_log, "write:3.5\n")
        f_res = LmpLogExtractor.extractPointCombo(f_point, self.m_combo)
        self.assertEqual(f_res["write"]["throughput"], 3.5)
        self.assertEqual(f_res["write"]["bw(MiB/s)"], 3.5)

    def testReportGeneratorExportCsvWritesStringsAndRowsOnly(self) -> None:
        f_out = os.path.join(self.m_dir, "new-dir", "rows.csv")

        ReportGenerator.exportCsv(["a,b  ", ("c", 2), ["d", None], 7], f_out)

        with open(f_out, "r", encoding="utf-8", newline="") as f_f:
            self.assertEqual(f_f.read(), "a,b\nc,2\r\nd,None\r\n")

    def testBaseReportGeneratorHasNoGenerate(self) -> None:
        with self.assertRaises(NotImplementedError):
            ReportGenerator.generate(None, {}, self.m_dir)  # type: ignore[arg-type]

    def testReportGeneratorsWithoutRowsWriteNothingAndWarn(self) -> None:
        f_point = _stubPoint(self.m_dir)
        for f_generator, f_target, f_name in (
            (IorReportGenerator, "ior", "ior-report.csv"),
            (LmpReportGenerator, "lmp", "lmp-report.csv"),
        ):
            with self.subTest(f_target):
                with patch("lsmiotool.lib.runparse.Console.warning") as f_warning:
                    f_res = f_generator.generate(
                        _stubRun(f_target, f_point), {}, self.m_dir
                    )
                self.assertEqual(f_res, {})
                self.assertFalse(os.path.exists(os.path.join(self.m_dir, f_name)))
                f_warning.assert_called_once()
                self.assertIn("run 'run0'", f_warning.call_args.args[0])

    def testSummaryTableOfUnknownTargetHasNoRows(self) -> None:
        f_run = _stubRun("other", _stubPoint(self.m_dir))

        f_table = ConsoleSummaryFormatter.formatSummaryTable(f_run, {"p0": {"c": {}}})

        f_lines = f_table.splitlines()
        self.assertEqual(len(f_lines), 4)
        self.assertIn("Throughput MB/s", f_lines[1])

    def testUnsupportedTargetsAreRejected(self) -> None:
        f_run = _stubRun("fortran", _stubPoint(self.m_dir))

        with self.assertRaises(ExtractionError) as f_ctx:
            extractRun(f_run)
        self.assertIn("Unsupported benchmark target 'fortran'", str(f_ctx.exception))
        with self.assertRaises(RunParseError) as f_ctx:
            generateReports(f_run, {}, self.m_dir)
        self.assertIn("Unsupported benchmark target 'fortran'", str(f_ctx.exception))

    def testExtractRunRaisesWithoutSkipAndWarnsWithSkip(self) -> None:
        f_run = _stubRun("ior", _stubPoint(self.m_dir))  # no log on disk

        with self.assertRaises(ExtractionError) as f_ctx:
            extractRun(f_run)
        self.assertIn("Log file does not exist", str(f_ctx.exception))

        f_warnings: List[str] = []
        f_data = extractRun(f_run, f_skip_incomplete=True, f_warnings=f_warnings)
        self.assertEqual(f_data, {"p0": {}})
        self.assertEqual(len(f_warnings), 1)
        self.assertIn("Skipping point 'p0' combination 'c'", f_warnings[0])

    def testRecordSucceededReadsExitCodesThenStatus(self) -> None:
        f_cases = (
            (None, False),
            (SimpleNamespace(payload=None), False),
            (SimpleNamespace(payload={"exit_code": 0}), True),
            (SimpleNamespace(payload={"exit_status": "3"}), False),
            (SimpleNamespace(payload={"exit_code": "not-a-number"}), False),
            (SimpleNamespace(payload={"status": " OK "}), True),
            (SimpleNamespace(payload={"status": "failed"}), False),
        )
        for f_rec, f_expected in f_cases:
            with self.subTest(payload=getattr(f_rec, "payload", None)):
                self.assertIs(runparse._recordSucceeded(f_rec), f_expected)

    def testIncompleteReasonOfNonLsmioPointNeedsControllerSuccess(self) -> None:
        f_failed = PointRunState.FAILED
        f_ok = _stubPoint(self.m_dir, {"exit_code": 0}, f_state=f_failed)
        f_bad = _stubPoint(self.m_dir, {"exit_code": 2}, f_state=f_failed)
        f_done = _stubPoint(self.m_dir, {"exit_code": 2})

        self.assertIsNone(runparse.incompleteReason("ior", f_ok, self.m_combo))
        self.assertEqual(
            runparse.incompleteReason("lmp", f_bad, self.m_combo),
            "no successful controller result",
        )
        self.assertIsNone(runparse.incompleteReason("ior", f_done, self.m_combo))


class RunParseNewHeaderLinesTest(unittest.TestCase):
    """New BENCHMARK PARAMETERS lines must not change what the legacy parsers read.

    The one intended change: ' rankShift: 1' makes the aggregate's read row 'read-shifted'.
    """

    # In the order the benchmark prints them (rocksdb build): common parameters,
    # then the read-shift lines, then the engine version.
    # ` durability:` belongs to a later change; the parsers ignore unknown keys
    # generically, and the aggregate-output test fixture already carries it.
    NEW_LINES = (
        " perRankPath: 1",
        " durability: page-cache",
        " globalFlush: 1",
        " rankShift: 1",
        " rankShiftNodes: simulated:4",
        " rankShiftDelay: 60",
        " rankShiftSource: 1",
        " rankShiftSelfRanks: 0",
        " rankShiftSameHostRanks: 4",
        " rocksdbVersion: 9.11.2",
    )
    LAST_PARAMETER = " writeFileSize: 33554432\n"
    NODES = ("103", "105", "108", "113")
    TASKS = 4

    def setUp(self) -> None:
        self.m_tmp = tempfile.TemporaryDirectory(prefix="lsmiotool-newheader-")
        self.addCleanup(self.m_tmp.cleanup)
        self.m_dir = self.m_tmp.name
        self.m_combo = SimpleNamespace(name="c", stripe_count=16, block_size="1M")
        f_example = os.path.join(
            os.path.dirname(__file__), "example", "lsmio-outputs", "4", "2023-07-02"
        )
        self.m_sources = [
            os.path.join(
                f_example, f"out-rocksdb-16-1M-2023-07-02-node{f_node}-0.txt.2"
            )
            for f_node in self.NODES
        ]

    def _copyLogs(
        self, f_name: str, f_augment: bool
    ) -> Tuple[SimpleNamespace, List[str]]:
        """Copy the four rank logs under a stub point; optionally add the new lines."""
        f_point_dir = os.path.join(self.m_dir, f_name)
        f_logs = os.path.join(f_point_dir, "logs", self.m_combo.name)
        os.makedirs(f_logs)
        f_paths: List[str] = []
        for f_rank, f_src in enumerate(self.m_sources):
            with open(f_src, "r", encoding="utf-8") as f_f:
                f_text = f_f.read()
            if f_augment:
                self.assertEqual(f_text.count(self.LAST_PARAMETER), 1)
                f_added = "".join(f_line + "\n" for f_line in self.NEW_LINES)
                f_text = f_text.replace(
                    self.LAST_PARAMETER, self.LAST_PARAMETER + f_added
                )
            f_path = os.path.join(f_logs, f"rank_{f_rank}.log")
            with open(f_path, "w", encoding="utf-8") as f_f:
                f_f.write(f_text)
            f_paths.append(f_path)
        return _stubPoint(f_point_dir, f_tasks=self.TASKS), f_paths

    def testNewHeaderLinesDoNotChangeLegacyParsing(self) -> None:
        f_plain_pt, f_plain = self._copyLogs("plain", False)
        f_aug_pt, f_aug = self._copyLogs("augmented", True)

        # Non-vacuity: every new line is in each augmented log, none in the plain one.
        for f_plain_path, f_aug_path in zip(f_plain, f_aug):
            with open(f_plain_path, "r", encoding="utf-8") as f_f:
                f_plain_text = f_f.read()
            with open(f_aug_path, "r", encoding="utf-8") as f_f:
                f_aug_text = f_f.read()
            self.assertNotEqual(f_plain_text, f_aug_text)
            for f_line in self.NEW_LINES:
                self.assertIn(f_line + "\n", f_aug_text)
                self.assertNotIn(f_line, f_plain_text)

        # LsmioSingleRunData, per rank.
        for f_rank, (f_plain_path, f_aug_path) in enumerate(zip(f_plain, f_aug)):
            with self.subTest(parser="LsmioSingleRunData", rank=f_rank):
                f_p = data.LsmioSingleRunData(f_plain_path)
                f_a = data.LsmioSingleRunData(f_aug_path)
                self.assertEqual(f_a.run_data, f_p.run_data)
                self.assertEqual(f_a.iter_data, f_p.iter_data)
                if f_rank == 0:
                    self.assertEqual(len(f_p.iter_data["write"]), 10)
                    self.assertEqual(f_p.run_data["write"]["mean(MiB/s)"], 155.95)

        # LsmioBmtoolAggregate over readBmtoolLines.
        f_agg_plain = data.LsmioBmtoolAggregate()
        f_agg_aug = data.LsmioBmtoolAggregate()
        for f_plain_path, f_aug_path in zip(f_plain, f_aug):
            f_agg_plain.addLines(data.readBmtoolLines(f_plain_path))
            f_agg_aug.addLines(data.readBmtoolLines(f_aug_path))
        f_shifted_read = "read-shifted,1231.2,1098.12,1165.55,10239.8,163840,10"
        f_plain_lines = f_agg_plain.aggLines()
        self.assertEqual(
            f_plain_lines[2], "read,1231.2,1098.12,1165.55,10239.8,163840,10"
        )
        self.assertEqual(f_agg_aug.aggLines(), f_plain_lines[:2] + [f_shifted_read])

        # LsmioLogExtractor.extractPointCombo: the whole dict, but the read row's access.
        f_res_plain = LsmioLogExtractor.extractPointCombo(f_plain_pt, self.m_combo)
        f_res_aug = LsmioLogExtractor.extractPointCombo(f_aug_pt, self.m_combo)
        self.assertEqual(f_res_aug["read"]["bmtool_row"], f_shifted_read)
        self.assertEqual(f_res_aug["bmtool_agg"]["lines"][2], f_shifted_read)
        f_res_aug["read"]["bmtool_row"] = f_res_plain["read"]["bmtool_row"]
        f_res_aug["bmtool_agg"]["lines"][2] = f_res_plain["bmtool_agg"]["lines"][2]
        self.assertEqual(f_res_aug, f_res_plain)
        self.assertEqual(
            f_res_plain["write"]["bmtool_row"],
            "write,731.39,457.88,623.48,10239.8,163840,10",
        )

    def testMixedShiftRankLogsAreRefusedEvenWhenSkippingIncomplete(self) -> None:
        f_point, f_paths = self._copyLogs("mixed", False)
        with open(f_paths[0], "r", encoding="utf-8") as f_f:
            f_text = f_f.read()
        with open(f_paths[0], "w", encoding="utf-8") as f_f:
            f_f.write(
                f_text.replace(
                    self.LAST_PARAMETER, self.LAST_PARAMETER + " rankShift: 1\n"
                )
            )
        f_run = _stubRun("lsmio", f_point)
        f_run.plan.combinations = [self.m_combo]
        f_warnings: List[str] = []
        # not an ExtractionError: skipping incomplete points must not swallow it
        with self.assertRaises(data.MixedReadShiftError) as f_ctx:
            extractRun(f_run, f_skip_incomplete=True, f_warnings=f_warnings)
        self.assertNotIsInstance(f_ctx.exception, runparse.ExtractionError)
        self.assertEqual(f_warnings, [])
        f_msg = str(f_ctx.exception)
        self.assertTrue(f_msg.startswith("point 'p0' combination 'c': "), f_msg)
        self.assertIn("rank logs disagree on rankShift", f_msg)
        self.assertIn(f"shifted {f_paths[0]};", f_msg)
        self.assertIn(f_paths[1], f_msg)


if __name__ == "__main__":
    unittest.main()
