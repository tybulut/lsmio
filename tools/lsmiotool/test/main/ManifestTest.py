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

import copy
import json
import os
import unittest

from lsmiotool.lib.profile import ProfileLoader
from lsmiotool.lib.run import (
    Combination,
    ManifestDocument,
    ManifestSerializer,
    ManifestValidationError,
    PlanValidationError,
    RunOrchestrator,
    RunPlan,
    RunPlanner,
    RunRequest,
    ScalePoint,
    ScheduledPointResources,
)
from lsmiotool.lib.site import EnvironmentResolver


class ManifestTest(unittest.TestCase):
    """Unit tests for ManifestDocument, canonical JSON formatting, and ManifestSerializer."""

    def setUp(self) -> None:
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
        self.m_dev_profile = self.m_registry.getProfile("DEV")
        self.m_viking_profile = self.m_registry.getProfile("VIKING")
        self.m_viking2_profile = self.m_registry.getProfile("VIKING2")
        self.m_isambard_profile = self.m_registry.getProfile("ISAMBARD")
        self.m_archer2_profile = self.m_registry.getProfile("ARCHER2")

    def testCanonicalJsonFormattingAndRoundTrip(self) -> None:
        """Assert 2-space indentation, sorted keys, newline termination, and exact roundtrip."""
        # 1. Test across different targets, scales, storage classes, and profiles
        f_test_configs = [
            ("ior", "local", False, "BASE", self.m_viking_profile),
            ("lsmio", "bake", True, "NATIVE", self.m_viking2_profile),
            ("lmp", "small", False, "LSMIO", self.m_isambard_profile),
            ("ior", "large", True, "HDF5", self.m_archer2_profile),
            ("lsmio", "local", False, "ROCKSDB", self.m_dev_profile),
        ]

        for f_target, f_scale, f_ssd, f_setup, f_prof in f_test_configs:
            f_tokens = [
                f"lm-{f_i:024x}"
                for f_i in range(len(RunPlanner.SCALE_MATRICES[f_scale]))
            ]
            f_tok_idx = 0

            def token_gen() -> str:
                nonlocal f_tok_idx
                f_tok = f_tokens[f_tok_idx]
                f_tok_idx += 1
                return f_tok

            f_req = RunRequest(
                f_target=f_target, f_scale=f_scale, f_ssd=f_ssd, f_setup=f_setup
            )
            f_plan = RunPlanner.createPlan(
                f_request=f_req,
                f_profile=f_prof,
                f_run_id_source=lambda: f"run-test-{f_target}-{f_scale}",
                f_clock=lambda: "2026-08-20T12:00:00Z",
                f_token_source=token_gen,
            )

            # Serialization to canonical JSON
            f_json_str = ManifestSerializer.serialize(f_plan)

            # Assert string ends with trailing newline
            self.assertTrue(f_json_str.endswith("\n"))

            # Assert 2-space indentation
            self.assertTrue(f_json_str.startswith('{\n  "'))
            self.assertIn('\n  "combinations": [', f_json_str)
            self.assertIn('\n  "schema_version": 1,', f_json_str)

            # Assert top-level keys appear in sorted alphabetical order
            f_expected_top_order = [
                "combinations",
                "created_at_utc",
                "plan",
                "points",
                "request",
                "run_id",
                "scale_points",
                "schema_version",
                "site",
                "tokens",
            ]
            f_positions = [f_json_str.find(f'"{f_k}":') for f_k in f_expected_top_order]
            self.assertEqual(f_positions, sorted(f_positions))

            # Deserialization from JSON string
            f_doc = ManifestSerializer.deserialize(f_json_str)
            self.assertEqual(f_doc.schema_version, 1)
            self.assertEqual(f_doc.run_id, f_plan.run_id)
            self.assertEqual(f_doc.created_at_utc, f_plan.manifest_timestamp)
            self.assertEqual(f_doc.request, f_plan.request)
            self.assertEqual(f_doc.site.toDict(), f_plan.profile.toDict())
            self.assertEqual(f_doc.site.launcher, f_prof.launcher)
            self.assertEqual(
                json.loads(f_json_str)["site"].get("srun_mpi"), f_prof.launcher.srun_mpi
            )
            self.assertEqual(f_doc.scale_points, f_plan.scale_points)
            self.assertEqual(f_doc.combinations, f_plan.combinations)
            self.assertEqual(f_doc.points, f_plan.scheduled_points)
            self.assertEqual(f_doc.tokens, f_plan.tokens)

            # Assert plan dict matches resolved properties
            self.assertEqual(f_doc.plan["target"], f_plan.request.target)
            self.assertEqual(f_doc.plan["scale"], f_plan.request.scale)
            self.assertEqual(f_doc.plan["storage"], f_plan.request.storage.value)
            self.assertEqual(f_doc.plan["setup"], f_plan.request.setup)
            self.assertEqual(f_doc.plan["lmp_task_tuning"], f_plan.lmp_task_tuning)

            # Roundtrip to RunPlan
            f_reconstructed_plan = f_doc.toRunPlan()
            self.assertEqual(f_reconstructed_plan, f_plan)

            # Re-serialization exact byte/string equality
            self.assertEqual(ManifestSerializer.serialize(f_doc), f_json_str)
            self.assertEqual(
                ManifestSerializer.serialize(f_reconstructed_plan), f_json_str
            )
            self.assertEqual(f_doc.toJson(), f_json_str)

            # Deserialization from UTF-8 bytes
            f_doc_from_bytes = ManifestSerializer.deserialize(
                f_json_str.encode("utf-8")
            )
            self.assertEqual(f_doc_from_bytes, f_doc)

            # Deserialization from dictionary
            f_dict = json.loads(f_json_str)
            f_doc_from_dict = ManifestSerializer.deserialize(f_dict)
            self.assertEqual(f_doc_from_dict, f_doc)

    def testSiteSrunMpi(self) -> None:
        """srun_mpi round-trips in the manifest site, is optional, and is validated."""
        f_req = RunRequest(
            f_target="lsmio", f_scale="local", f_ssd=False, f_setup="NATIVE"
        )
        f_plan = RunPlanner.createPlan(
            f_request=f_req,
            f_profile=self.m_viking2_profile,
            f_run_id_source=lambda: "run-test-srun-mpi",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=iter(f"lm-{f_i:024x}" for f_i in range(100)).__next__,
        )
        f_dict = json.loads(ManifestSerializer.serialize(f_plan))
        self.assertEqual(f_dict["site"]["srun_mpi"], "pmix")
        self.assertEqual(
            ManifestSerializer.deserialize(f_dict).site.launcher.srun_mpi, "pmix"
        )

        # A manifest written before srun_mpi existed still loads, without --mpi
        f_old = copy.deepcopy(f_dict)
        del f_old["site"]["srun_mpi"]
        self.assertIsNone(ManifestSerializer.deserialize(f_old).site.launcher.srun_mpi)

        for f_key, f_val in (
            ("srun_mpi", "pmix --x"),
            ("srun_mpi", 5),
            ("launcher", "aprun"),
        ):
            f_bad = copy.deepcopy(f_dict)
            f_bad["site"][f_key] = f_val
            with self.assertRaises(ManifestValidationError):
                ManifestSerializer.deserialize(f_bad)

    def testSiteExclusive(self) -> None:
        """exclusive is written under site only when true, survives a reload (so
        --resume keeps it), reads false when absent (older manifests), and must be a
        boolean."""
        f_req = RunRequest(
            f_target="lsmio", f_scale="local", f_ssd=False, f_setup="NATIVE"
        )
        f_cirrus = self.m_registry.getProfile("CIRRUS")
        f_plan = RunPlanner.createPlan(
            f_request=f_req,
            f_profile=f_cirrus,
            f_run_id_source=lambda: "run-test-exclusive",
            f_clock=lambda: "2026-12-07T12:00:00Z",
            f_token_source=iter(f"lm-{f_i:024x}" for f_i in range(100)).__next__,
        )
        f_json = ManifestSerializer.serialize(f_plan)
        f_dict = json.loads(f_json)
        self.assertIs(f_dict["site"]["exclusive"], True)
        f_doc = ManifestSerializer.deserialize(f_dict)
        self.assertIs(f_doc.site.exclusive, True)
        self.assertEqual(f_doc.site.toDict(), f_cirrus.toDict())
        self.assertEqual(ManifestSerializer.serialize(f_doc), f_json)

        # An arm's profile copy (executable overrides) keeps the flag
        f_arm = RunOrchestrator._profileWithOverrides(
            f_cirrus, {"bm_native": "/opt/main/bin/bm_native"}
        )
        self.assertIsNot(f_arm, f_cirrus)
        self.assertIs(f_arm.exclusive, True)

        # A manifest written before exclusive existed still loads, as false
        f_old = copy.deepcopy(f_dict)
        del f_old["site"]["exclusive"]
        self.assertIs(ManifestSerializer.deserialize(f_old).site.exclusive, False)

        # A site without the flag writes no key
        f_viking_plan = RunPlanner.createPlan(
            f_request=f_req,
            f_profile=self.m_viking2_profile,
            f_run_id_source=lambda: "run-test-no-exclusive",
            f_clock=lambda: "2026-12-07T12:00:00Z",
            f_token_source=iter(f"lm-{f_i:024x}" for f_i in range(100)).__next__,
        )
        self.assertNotIn(
            "exclusive", json.loads(ManifestSerializer.serialize(f_viking_plan))["site"]
        )

        for f_val in ("true", 1, None):
            f_bad = copy.deepcopy(f_dict)
            f_bad["site"]["exclusive"] = f_val
            with self.subTest(f_val=repr(f_val)):
                with self.assertRaises(ManifestValidationError) as f_ctx:
                    ManifestSerializer.deserialize(f_bad)
                self.assertEqual(
                    str(f_ctx.exception),
                    f"site.exclusive must be a boolean, got: {f_val!r}",
                )

        # Non-Slurm manifests reject exclusive: true via SiteProfile validation
        for f_non_slurm in ("ISAMBARD", "DEV"):
            f_ns_profile = self.m_registry.getProfile(f_non_slurm)
            f_ns_plan = RunPlanner.createPlan(
                f_request=f_req,
                f_profile=f_ns_profile,
                f_run_id_source=lambda: f"run-test-exclusive-{f_non_slurm.lower()}",
                f_clock=lambda: "2026-12-07T12:00:00Z",
                f_token_source=iter(f"lm-{f_i:024x}" for f_i in range(100)).__next__,
            )
            f_ns_bad = json.loads(ManifestSerializer.serialize(f_ns_plan))
            f_ns_bad["site"]["exclusive"] = True
            with self.subTest(non_slurm=f_non_slurm):
                with self.assertRaises(ManifestValidationError) as f_ctx:
                    ManifestSerializer.deserialize(f_ns_bad)
                self.assertIn(
                    f"exclusive is only valid for Slurm sites, got scheduler: {f_ns_profile.scheduler.value!r}",
                    str(f_ctx.exception),
                )

    def testSchemaVersionValidation(self) -> None:
        """Assert fail-closed rejection of missing, non-1, non-integer, or float schema_version."""
        f_req = RunRequest("ior", "local")
        f_plan = RunPlanner.createPlan(
            f_request=f_req,
            f_profile=self.m_viking_profile,
            f_run_id_source=lambda: "run-version-test",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=lambda: "lm-000000000000000000000001",
        )
        f_base_dict = json.loads(ManifestSerializer.serialize(f_plan))

        # 1. Missing schema_version
        f_dict = copy.deepcopy(f_base_dict)
        del f_dict["schema_version"]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("schema_version", str(f_ctx.exception))

        # 2. Version != 1
        for f_bad_ver in [0, 2, -1, 99]:
            f_dict = copy.deepcopy(f_base_dict)
            f_dict["schema_version"] = f_bad_ver
            with self.assertRaises(ManifestValidationError) as f_ctx:
                ManifestSerializer.deserialize(f_dict)
            self.assertIn("schema_version", str(f_ctx.exception))

        # 3. String schema_version
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["schema_version"] = "1"
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("schema_version", str(f_ctx.exception))

        # 4. Float schema_version
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["schema_version"] = 1.0
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("schema_version", str(f_ctx.exception))

        # 5. Boolean schema_version (True is int in Python, but disallowed)
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["schema_version"] = True
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("schema_version", str(f_ctx.exception))

        # 6. Null schema_version
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["schema_version"] = None
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("schema_version", str(f_ctx.exception))

    def testPointTokenCardinalityAndUniqueness(self) -> None:
        """Assert strict 1:1 cardinality between points and tokens, no duplicate tokens, and regex validation."""
        f_req = RunRequest("ior", "bake")  # bake has 4 points
        f_tokens = [f"lm-{f_i:024x}" for f_i in range(4)]
        f_tok_idx = 0

        def token_gen() -> str:
            nonlocal f_tok_idx
            f_tok = f_tokens[f_tok_idx]
            f_tok_idx += 1
            return f_tok

        f_plan = RunPlanner.createPlan(
            f_request=f_req,
            f_profile=self.m_viking_profile,
            f_run_id_source=lambda: "run-tokens-test",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=token_gen,
        )
        f_base_dict = json.loads(ManifestSerializer.serialize(f_plan))

        # 1. Cardinality mismatch: fewer tokens than points (3 tokens for 4 points)
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["tokens"] = f_tokens[:3]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("tokens count", str(f_ctx.exception))

        # 2. Cardinality mismatch: more tokens than points (5 tokens for 4 points)
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["tokens"] = f_tokens + ["lm-000000000000000000000005"]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("tokens count", str(f_ctx.exception))

        # 3. Duplicate tokens
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["tokens"] = [f_tokens[0], f_tokens[0], f_tokens[2], f_tokens[3]]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("Duplicate", str(f_ctx.exception))

        # 4. Invalid token formats
        # Uppercase hex
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["tokens"] = ["lm-0123456789ABCDEF01234567"] + f_tokens[1:]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("invalid", str(f_ctx.exception))

        # Wrong prefix
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["tokens"] = ["xx-000000000000000000000000"] + f_tokens[1:]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("invalid", str(f_ctx.exception))

        # Too short / too long
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["tokens"] = ["lm-1234"] + f_tokens[1:]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("invalid", str(f_ctx.exception))

        f_dict = copy.deepcopy(f_base_dict)
        f_dict["tokens"] = ["lm-0000000000000000000000000000"] + f_tokens[1:]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("invalid", str(f_ctx.exception))

        # Non-hex characters
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["tokens"] = ["lm-00000000000000000000000g"] + f_tokens[1:]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("invalid", str(f_ctx.exception))

        # Non-string token
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["tokens"] = [12345] + f_tokens[1:]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("invalid", str(f_ctx.exception))

    def testRejectsExtraOrMissingFields(self) -> None:
        """Assert fail-closed validation on extra or missing keys at every level of the manifest."""
        f_req = RunRequest("ior", "local")
        f_plan = RunPlanner.createPlan(
            f_request=f_req,
            f_profile=self.m_viking_profile,
            f_run_id_source=lambda: "run-fields-test",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=lambda: "lm-000000000000000000000001",
        )
        f_base_dict = json.loads(ManifestSerializer.serialize(f_plan))

        # 1. Extra top-level keys (e.g. prohibited mutable state / job IDs)
        for f_extra_key in [
            "job_id",
            "job_ids",
            "status",
            "state",
            "results",
            "extra_field",
        ]:
            f_dict = copy.deepcopy(f_base_dict)
            f_dict[f_extra_key] = "prohibited_value"
            with self.assertRaises(ManifestValidationError) as f_ctx:
                ManifestSerializer.deserialize(f_dict)
            self.assertIn(f_extra_key, str(f_ctx.exception))

        # 2. Missing each top-level key one by one
        f_required_top = [
            "schema_version",
            "run_id",
            "created_at_utc",
            "request",
            "site",
            "plan",
            "scale_points",
            "combinations",
            "points",
            "tokens",
        ]
        for f_req_key in f_required_top:
            f_dict = copy.deepcopy(f_base_dict)
            del f_dict[f_req_key]
            with self.assertRaises(ManifestValidationError) as f_ctx:
                ManifestSerializer.deserialize(f_dict)
            self.assertIn(f_req_key, str(f_ctx.exception))

        # 3. Request sub-fields
        # Extra key in request
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["request"]["unexpected_key"] = "bad"
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("unexpected_key", str(f_ctx.exception))

        # Missing key in request
        for f_req_sub in ["target", "scale", "ssd", "setup"]:
            f_dict = copy.deepcopy(f_base_dict)
            del f_dict["request"][f_req_sub]
            with self.assertRaises(ManifestValidationError) as f_ctx:
                ManifestSerializer.deserialize(f_dict)
            self.assertIn(f_req_sub, str(f_ctx.exception))

        # 4. Plan sub-fields
        # Extra key in plan
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["plan"]["extra_plan_prop"] = 123
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("extra_plan_prop", str(f_ctx.exception))

        # Missing key in plan
        for f_plan_sub in ["target", "scale", "storage", "setup", "lmp_task_tuning"]:
            f_dict = copy.deepcopy(f_base_dict)
            del f_dict["plan"][f_plan_sub]
            with self.assertRaises(ManifestValidationError) as f_ctx:
                ManifestSerializer.deserialize(f_dict)
            self.assertIn(f_plan_sub, str(f_ctx.exception))

        # 5. Scale points sub-fields
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["scale_points"][0]["extra"] = 99
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("extra", str(f_ctx.exception))

        f_dict = copy.deepcopy(f_base_dict)
        del f_dict["scale_points"][0]["tasks"]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("tasks", str(f_ctx.exception))

        # 6. Combinations sub-fields
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["combinations"][0]["extra_combo"] = True
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("extra_combo", str(f_ctx.exception))

        f_dict = copy.deepcopy(f_base_dict)
        del f_dict["combinations"][0]["block_bytes"]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("block_bytes", str(f_ctx.exception))

        # 7. Points sub-fields
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["points"][0]["job_id"] = "12345"
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("job_id", str(f_ctx.exception))

        f_dict = copy.deepcopy(f_base_dict)
        del f_dict["points"][0]["walltime"]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("walltime", str(f_ctx.exception))

        # 8. Site sub-fields
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["site"]["extra_site_attr"] = "value"
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("extra_site_attr", str(f_ctx.exception))

        f_dict = copy.deepcopy(f_base_dict)
        del f_dict["site"]["scheduler"]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("scheduler", str(f_ctx.exception))

        # Site benchmark_roots missing or extra
        f_dict = copy.deepcopy(f_base_dict)
        del f_dict["site"]["benchmark_roots"]["hdd"]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("benchmark_roots", str(f_ctx.exception))

        f_dict = copy.deepcopy(f_base_dict)
        f_dict["site"]["benchmark_roots"]["nvme"] = "/mnt/nvme"
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("benchmark_roots", str(f_ctx.exception))

        # Site resources missing shape or shape extra key
        f_dict = copy.deepcopy(f_base_dict)
        del f_dict["site"]["resources"]["large"]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("resources", str(f_ctx.exception))

        f_dict = copy.deepcopy(f_base_dict)
        f_dict["site"]["resources"]["small"]["extra_res_field"] = "bad"
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("extra_res_field", str(f_ctx.exception))

        # Site rank_identity missing or extra
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["site"]["rank_identity"]["extra_rank"] = "bad"
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("rank_identity", str(f_ctx.exception))

        # Site cancellation missing or extra
        f_dict = copy.deepcopy(f_base_dict)
        f_dict["site"]["cancellation"]["extra_canc"] = 12
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_dict)
        self.assertIn("cancellation", str(f_ctx.exception))

    def testTimestampFormattingIsoUtc(self) -> None:
        """Assert strict ISO 8601 UTC timestamp format (%Y-%m-%dT%H:%M:%SZ) without float seconds."""
        f_req = RunRequest("ior", "local")
        f_plan = RunPlanner.createPlan(
            f_request=f_req,
            f_profile=self.m_viking_profile,
            f_run_id_source=lambda: "run-ts-test",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=lambda: "lm-000000000000000000000001",
        )
        f_base_dict = json.loads(ManifestSerializer.serialize(f_plan))

        # 1. Valid ISO 8601 UTC formats
        for f_valid_ts in [
            "2026-08-20T12:00:00Z",
            "2026-01-01T00:00:00Z",
            "2026-12-31T23:59:59Z",
            "2025-06-15T08:30:45Z",
        ]:
            f_dict = copy.deepcopy(f_base_dict)
            f_dict["created_at_utc"] = f_valid_ts
            f_doc = ManifestSerializer.deserialize(f_dict)
            self.assertEqual(f_doc.created_at_utc, f_valid_ts)

        # 2. Reject float / millisecond timestamps
        for f_float_ts in [
            "2026-08-20T12:00:00.000Z",
            "2026-08-20T12:00:00.123456Z",
            "2026-08-20T12:00:00.0Z",
        ]:
            f_dict = copy.deepcopy(f_base_dict)
            f_dict["created_at_utc"] = f_float_ts
            with self.assertRaises(ManifestValidationError) as f_ctx:
                ManifestSerializer.deserialize(f_dict)
            self.assertIn("created_at_utc", str(f_ctx.exception))

        # 3. Reject non-Z timezone offsets
        for f_tz_ts in [
            "2026-08-20T12:00:00+00:00",
            "2026-08-20T12:00:00-07:00",
            "2026-08-20T12:00:00+0100",
        ]:
            f_dict = copy.deepcopy(f_base_dict)
            f_dict["created_at_utc"] = f_tz_ts
            with self.assertRaises(ManifestValidationError) as f_ctx:
                ManifestSerializer.deserialize(f_dict)
            self.assertIn("created_at_utc", str(f_ctx.exception))

        # 4. Reject missing Z or space separator
        for f_bad_fmt in [
            "2026-08-20T12:00:00",
            "2026-08-20 12:00:00",
            "2026-08-20 12:00:00Z",
            "2026/08/20 12:00:00",
        ]:
            f_dict = copy.deepcopy(f_base_dict)
            f_dict["created_at_utc"] = f_bad_fmt
            with self.assertRaises(ManifestValidationError) as f_ctx:
                ManifestSerializer.deserialize(f_dict)
            self.assertIn("created_at_utc", str(f_ctx.exception))

        # 5. Reject invalid calendar date / time
        for f_invalid_date in [
            "2026-02-30T12:00:00Z",
            "2026-13-01T12:00:00Z",
            "2026-00-01T12:00:00Z",
            "2026-08-32T12:00:00Z",
            "2026-08-20T24:00:00Z",
            "2026-08-20T12:60:00Z",
        ]:
            f_dict = copy.deepcopy(f_base_dict)
            f_dict["created_at_utc"] = f_invalid_date
            with self.assertRaises(ManifestValidationError) as f_ctx:
                ManifestSerializer.deserialize(f_dict)
            self.assertIn("created_at_utc", str(f_ctx.exception))

        # 6. Reject non-string timestamps
        for f_non_str in [1724155200, 1724155200.5, None, True]:
            f_dict = copy.deepcopy(f_base_dict)
            f_dict["created_at_utc"] = f_non_str
            with self.assertRaises(ManifestValidationError) as f_ctx:
                ManifestSerializer.deserialize(f_dict)
            self.assertIn("created_at_utc", str(f_ctx.exception))

    def testImmutabilityAndSerializerEdgeCases(self) -> None:
        """Assert ManifestDocument immutability and serializer error boundaries."""
        f_req = RunRequest("ior", "local")
        f_plan = RunPlanner.createPlan(
            f_request=f_req,
            f_profile=self.m_viking_profile,
            f_run_id_source=lambda: "run-edge-test",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=lambda: "lm-000000000000000000000001",
        )
        f_json = ManifestSerializer.serialize(f_plan)
        f_doc = ManifestSerializer.deserialize(f_json)

        # Immutability
        with self.assertRaises(AttributeError):
            f_doc.run_id = "other-run-id"  # type: ignore
        with self.assertRaises(AttributeError):
            del f_doc.run_id  # type: ignore

        # Serializing invalid object raises ManifestValidationError
        with self.assertRaises(ManifestValidationError):
            ManifestSerializer.serialize("not-a-plan")  # type: ignore
        with self.assertRaises(ManifestValidationError):
            ManifestSerializer.serialize(None)  # type: ignore

        # Deserializing invalid source
        with self.assertRaises(ManifestValidationError):
            ManifestSerializer.deserialize("{invalid json")
        with self.assertRaises(ManifestValidationError):
            ManifestSerializer.deserialize("")
        with self.assertRaises(ManifestValidationError):
            ManifestSerializer.deserialize("   ")
        with self.assertRaises(ManifestValidationError):
            ManifestSerializer.deserialize("[1, 2, 3]")
        with self.assertRaises(ManifestValidationError):
            ManifestSerializer.deserialize(12345)  # type: ignore
        with self.assertRaises(ManifestValidationError):
            ManifestSerializer.deserialize(b"\xff\xfe\xfd")  # invalid UTF-8

        # Plan with invalid timestamp raises during serialize
        f_bad_plan = RunPlan(
            f_run_id="run-bad-ts",
            f_request=f_req,
            f_profile=self.m_viking_profile,
            f_scale_points=f_plan.scale_points,
            f_combinations=f_plan.combinations,
            f_scheduled_points=f_plan.scheduled_points,
            f_tokens=f_plan.tokens,
            f_manifest_timestamp="invalid-timestamp",
        )
        with self.assertRaises(ManifestValidationError):
            ManifestSerializer.serialize(f_bad_plan)

    def testLmpTuningCanonicalRoundTripAndByteStability(self) -> None:
        """Assert LMP task tuning round-trips through canonical JSON serialization with byte stability."""
        f_expected_local = {
            "1": {"replication": 4, "buffer_size_mb": 32},
        }
        f_expected_bake = {
            "1": {"replication": 4, "buffer_size_mb": 32},
            "2": {"replication": 5, "buffer_size_mb": 32},
            "4": {"replication": 6, "buffer_size_mb": 64},
            "8": {"replication": 8, "buffer_size_mb": 128},
        }
        f_expected_small = {
            "1": {"replication": 4, "buffer_size_mb": 32},
            "2": {"replication": 5, "buffer_size_mb": 32},
            "4": {"replication": 6, "buffer_size_mb": 64},
            "8": {"replication": 8, "buffer_size_mb": 128},
            "16": {"replication": 10, "buffer_size_mb": 256},
            "24": {"replication": 12, "buffer_size_mb": 512},
            "32": {"replication": 14, "buffer_size_mb": 1024},
            "40": {"replication": 15, "buffer_size_mb": 1024},
            "48": {"replication": 16, "buffer_size_mb": 1024},
        }

        f_cases = [
            ("local", self.m_viking_profile, f_expected_local),
            ("bake", self.m_viking2_profile, f_expected_bake),
            ("small", self.m_isambard_profile, f_expected_small),
        ]

        for f_scale, f_profile, f_expected in f_cases:
            f_tokens = [
                f"lm-{f_i:024x}"
                for f_i in range(len(RunPlanner.SCALE_MATRICES[f_scale]))
            ]
            f_tok_idx = 0

            def token_gen() -> str:
                nonlocal f_tok_idx
                f_tok = f_tokens[f_tok_idx]
                f_tok_idx += 1
                return f_tok

            f_req = RunRequest(
                f_target="lmp", f_scale=f_scale, f_ssd=False, f_setup="LSMIO"
            )
            f_plan = RunPlanner.createPlan(
                f_request=f_req,
                f_profile=f_profile,
                f_run_id_source=lambda: f"run-lmp-{f_scale}",
                f_clock=lambda: "2026-08-20T12:00:00Z",
                f_token_source=token_gen,
            )

            # Plan contains exact literal expected tuning
            self.assertEqual(f_plan.lmp_task_tuning, f_expected)

            # Serialize to canonical JSON
            f_json_str = ManifestSerializer.serialize(f_plan)

            # Verify presence in serialized manifest
            f_parsed_raw = json.loads(f_json_str)
            self.assertEqual(f_parsed_raw["plan"]["lmp_task_tuning"], f_expected)

            # Deserialize to ManifestDocument
            f_doc = ManifestSerializer.deserialize(f_json_str)
            self.assertEqual(f_doc.plan["lmp_task_tuning"], f_expected)

            # Reconstruct to RunPlan
            f_reconstructed_plan = f_doc.toRunPlan()
            self.assertEqual(f_reconstructed_plan.lmp_task_tuning, f_expected)
            self.assertEqual(f_reconstructed_plan, f_plan)

            # Byte stability
            self.assertEqual(ManifestSerializer.serialize(f_doc), f_json_str)
            self.assertEqual(
                ManifestSerializer.serialize(f_reconstructed_plan), f_json_str
            )
            self.assertEqual(f_doc.toJson(), f_json_str)

    def testNonLmpTuningIsExactlyEmpty(self) -> None:
        """Assert non-LMP manifests (IOR, LSMIO) always have lmp_task_tuning as exactly {}."""
        f_cases = [
            ("ior", "local", self.m_viking_profile, "BASE"),
            ("ior", "bake", self.m_viking2_profile, "HDF5"),
            ("ior", "small", self.m_isambard_profile, "COLLECTIVE"),
            ("ior", "large", self.m_archer2_profile, "REVERSE"),
            ("lsmio", "local", self.m_dev_profile, "NATIVE"),
            ("lsmio", "bake", self.m_viking_profile, "ROCKSDB"),
            ("lsmio", "small", self.m_viking2_profile, "ADIOS"),
            ("lsmio", "large", self.m_archer2_profile, "LEVELDB"),
        ]

        for f_target, f_scale, f_profile, f_setup in f_cases:
            f_tokens = [
                f"lm-{f_i:024x}"
                for f_i in range(len(RunPlanner.SCALE_MATRICES[f_scale]))
            ]
            f_tok_idx = 0

            def token_gen() -> str:
                nonlocal f_tok_idx
                f_tok = f_tokens[f_tok_idx]
                f_tok_idx += 1
                return f_tok

            f_req = RunRequest(
                f_target=f_target, f_scale=f_scale, f_ssd=False, f_setup=f_setup
            )
            f_plan = RunPlanner.createPlan(
                f_request=f_req,
                f_profile=f_profile,
                f_run_id_source=lambda: f"run-{f_target}-{f_scale}",
                f_clock=lambda: "2026-08-20T12:00:00Z",
                f_token_source=token_gen,
            )

            self.assertEqual(f_plan.lmp_task_tuning, {})
            f_json_str = ManifestSerializer.serialize(f_plan)
            f_parsed_raw = json.loads(f_json_str)
            self.assertEqual(f_parsed_raw["plan"]["lmp_task_tuning"], {})

            f_doc = ManifestSerializer.deserialize(f_json_str)
            self.assertEqual(f_doc.plan["lmp_task_tuning"], {})

            f_reconstructed_plan = f_doc.toRunPlan()
            self.assertEqual(f_reconstructed_plan.lmp_task_tuning, {})
            self.assertEqual(f_reconstructed_plan, f_plan)

            self.assertEqual(ManifestSerializer.serialize(f_doc), f_json_str)
            self.assertEqual(
                ManifestSerializer.serialize(f_reconstructed_plan), f_json_str
            )

    def testMissingExtraMalformedNodeKeyedOrMismatchedTuningRejected(self) -> None:
        """Assert fail-closed rejection of missing, extra, malformed, node-keyed, or mismatched LMP tuning."""
        # 1. Base valid LMP small manifest dictionary
        f_tokens = [f"lm-{f_i:024x}" for f_i in range(9)]
        f_tok_idx = 0

        def token_gen() -> str:
            nonlocal f_tok_idx
            f_tok = f_tokens[f_tok_idx]
            f_tok_idx += 1
            return f_tok

        f_lmp_req = RunRequest(f_target="lmp", f_scale="small")
        f_lmp_plan = RunPlanner.createPlan(
            f_request=f_lmp_req,
            f_profile=self.m_viking_profile,
            f_run_id_source=lambda: "run-lmp-valid",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=token_gen,
        )
        f_lmp_base_dict = json.loads(ManifestSerializer.serialize(f_lmp_plan))

        # Base valid IOR local manifest dictionary
        f_ior_req = RunRequest(f_target="ior", f_scale="local")
        f_ior_plan = RunPlanner.createPlan(
            f_request=f_ior_req,
            f_profile=self.m_viking_profile,
            f_run_id_source=lambda: "run-ior-valid",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=lambda: "lm-000000000000000000000001",
        )
        f_ior_base_dict = json.loads(ManifestSerializer.serialize(f_ior_plan))

        # A. Missing lmp_task_tuning key in plan
        f_d = copy.deepcopy(f_lmp_base_dict)
        del f_d["plan"]["lmp_task_tuning"]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("lmp_task_tuning", str(f_ctx.exception))

        # B. Non-dict lmp_task_tuning
        for f_bad_val in ["not-a-dict", [1, 2, 4], 123, True, None]:
            f_d = copy.deepcopy(f_lmp_base_dict)
            f_d["plan"]["lmp_task_tuning"] = f_bad_val
            with self.assertRaises(ManifestValidationError) as f_ctx:
                ManifestSerializer.deserialize(f_d)
            self.assertIn("lmp_task_tuning", str(f_ctx.exception))

        # C. Non-LMP target with non-empty lmp_task_tuning
        f_d = copy.deepcopy(f_ior_base_dict)
        f_d["plan"]["lmp_task_tuning"] = {"1": {"replication": 4, "buffer_size_mb": 32}}
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("empty", str(f_ctx.exception))

        # D. LMP missing a planned scale point's task count (missing task "48")
        f_d = copy.deepcopy(f_lmp_base_dict)
        del f_d["plan"]["lmp_task_tuning"]["48"]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("match", str(f_ctx.exception))

        # E. LMP with extra task count not in scale points (adding "64" to small)
        f_d = copy.deepcopy(f_lmp_base_dict)
        f_d["plan"]["lmp_task_tuning"]["64"] = {
            "replication": 20,
            "buffer_size_mb": 2048,
        }
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertTrue(
            "undefined" in str(f_ctx.exception) or "match" in str(f_ctx.exception)
        )

        # F. Node-keyed substitutions instead of decimal tasks
        f_d = copy.deepcopy(f_lmp_base_dict)
        f_d["plan"]["lmp_task_tuning"] = {
            "node_1": {"replication": 4, "buffer_size_mb": 32},
        }
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("invalid", str(f_ctx.exception))

        # G. Non-decimal or malformed keys (e.g. "01", "-1", "1.0", "one", "")
        for f_bad_key in ["01", "-1", "1.0", "one", "", " 1 ", "1_0"]:
            f_d = copy.deepcopy(f_lmp_base_dict)
            f_d["plan"]["lmp_task_tuning"][f_bad_key] = {
                "replication": 4,
                "buffer_size_mb": 32,
            }
            with self.assertRaises(ManifestValidationError) as f_ctx:
                ManifestSerializer.deserialize(f_d)
            self.assertIn("invalid", str(f_ctx.exception))

        # H. Inner dictionary malformed
        # Missing replication
        f_d = copy.deepcopy(f_lmp_base_dict)
        f_d["plan"]["lmp_task_tuning"]["1"] = {"buffer_size_mb": 32}
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("contain exactly", str(f_ctx.exception))

        # Missing buffer_size_mb
        f_d = copy.deepcopy(f_lmp_base_dict)
        f_d["plan"]["lmp_task_tuning"]["1"] = {"replication": 4}
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("contain exactly", str(f_ctx.exception))

        # Extra key in inner dict
        f_d = copy.deepcopy(f_lmp_base_dict)
        f_d["plan"]["lmp_task_tuning"]["1"] = {
            "replication": 4,
            "buffer_size_mb": 32,
            "extra_key": 99,
        }
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("contain exactly", str(f_ctx.exception))

        # Non-dict inner value
        f_d = copy.deepcopy(f_lmp_base_dict)
        f_d["plan"]["lmp_task_tuning"]["1"] = "replication=4"
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("dict", str(f_ctx.exception))

        # Boolean values in replication or buffer_size_mb
        f_d = copy.deepcopy(f_lmp_base_dict)
        f_d["plan"]["lmp_task_tuning"]["1"] = {
            "replication": True,
            "buffer_size_mb": 32,
        }
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("positive integer", str(f_ctx.exception))

        f_d = copy.deepcopy(f_lmp_base_dict)
        f_d["plan"]["lmp_task_tuning"]["1"] = {
            "replication": 4,
            "buffer_size_mb": False,
        }
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("positive integer", str(f_ctx.exception))

        # Zero or negative values
        f_d = copy.deepcopy(f_lmp_base_dict)
        f_d["plan"]["lmp_task_tuning"]["1"] = {"replication": 0, "buffer_size_mb": 32}
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("positive integer", str(f_ctx.exception))

        f_d = copy.deepcopy(f_lmp_base_dict)
        f_d["plan"]["lmp_task_tuning"]["1"] = {"replication": 4, "buffer_size_mb": -32}
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("positive integer", str(f_ctx.exception))

        # Float values
        f_d = copy.deepcopy(f_lmp_base_dict)
        f_d["plan"]["lmp_task_tuning"]["1"] = {"replication": 4.0, "buffer_size_mb": 32}
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("positive integer", str(f_ctx.exception))

        # Mismatched tuning values (does not match approved LMP tuning authority)
        f_d = copy.deepcopy(f_lmp_base_dict)
        f_d["plan"]["lmp_task_tuning"]["1"] = {"replication": 99, "buffer_size_mb": 32}
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestSerializer.deserialize(f_d)
        self.assertIn("match", str(f_ctx.exception))

    def testFastOptionManifestSerializationRoundTrip(self) -> None:
        """Asserts RunPlan with fast=True serializes fast in request and round-trips byte-stably."""
        f_req = RunRequest("lsmio", "local", f_fast=True)
        f_plan = RunPlanner.createPlan(
            f_request=f_req,
            f_profile=self.m_viking_profile,
            f_run_id_source=lambda: "run-fast-test",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=lambda: "lm-000000000000000000000001",
        )
        f_json_str = ManifestSerializer.serialize(f_plan)
        f_dict = json.loads(f_json_str)
        self.assertIn("fast", f_dict["request"])
        self.assertTrue(f_dict["request"]["fast"])

        f_doc = ManifestSerializer.deserialize(f_json_str)
        self.assertTrue(f_doc.request.fast)
        f_reconstructed = f_doc.toRunPlan()
        self.assertTrue(f_reconstructed.request.fast)
        self.assertEqual(f_reconstructed, f_plan)
        self.assertEqual(ManifestSerializer.serialize(f_reconstructed), f_json_str)

    def _baseManifestDict(self, f_profile, f_target: str = "ior") -> dict:
        """The serialized manifest of a small valid plan, for one-field mutations."""
        f_plan = RunPlanner.createPlan(
            f_request=RunRequest(f_target, "local"),
            f_profile=f_profile,
            f_run_id_source=lambda: "run-mutate",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=lambda: "lm-000000000000000000000001",
        )
        return json.loads(ManifestSerializer.serialize(f_plan))

    def testSerializeRejectsEmptyOrImpossibleTimestamp(self) -> None:
        """A RunPlan whose timestamp is empty, or matches the pattern without being a
        real date, cannot be serialized."""
        f_plan = RunPlanner.createPlan(
            f_request=RunRequest("ior", "local"),
            f_profile=self.m_viking_profile,
            f_run_id_source=lambda: "run-ts-ser",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=lambda: "lm-000000000000000000000001",
        )

        def withTimestamp(f_ts: object) -> RunPlan:
            return RunPlan(
                f_run_id="run-ts-ser",
                f_request=f_plan.request,
                f_profile=self.m_viking_profile,
                f_scale_points=f_plan.scale_points,
                f_combinations=f_plan.combinations,
                f_scheduled_points=f_plan.scheduled_points,
                f_tokens=f_plan.tokens,
                f_manifest_timestamp=f_ts,  # type: ignore[arg-type]
            )

        # RunPlan itself refuses an empty timestamp, so the serializer's own empty check
        # is unreachable with a real plan.
        for f_empty in ("", "   "):
            with self.subTest(empty=f_empty):
                with self.assertRaisesRegex(
                    PlanValidationError, "manifest_timestamp must be a non-empty string"
                ):
                    withTimestamp(f_empty)
        for f_ts, f_msg in (
            ("2026-02-30T00:00:00Z", "is not a valid UTC date/time"),
            ("2026-08-20T12:00:00", "must match exact ISO 8601 UTC format"),
        ):
            with self.subTest(timestamp=f_ts):
                with self.assertRaisesRegex(ManifestValidationError, f_msg):
                    ManifestSerializer.serialize(withTimestamp(f_ts))
        # The valid neighbour serializes
        self.assertIn(
            '"created_at_utc": "2026-08-20T12:00:00Z"',
            ManifestSerializer.serialize(withTimestamp("2026-08-20T12:00:00Z")),
        )

    def testDeserializeRejectsEachInvalidFieldShape(self) -> None:
        """One targeted mutation of a valid manifest per row; each row names the error
        that fail-closed validation gives for that field."""
        f_slurm = self._baseManifestDict(self.m_viking_profile)
        f_pbs = self._baseManifestDict(self.m_isambard_profile)
        f_fake = self._baseManifestDict(self.m_dev_profile)
        f_lmp = self._baseManifestDict(self.m_viking_profile, "lmp")
        self.assertEqual(f_lmp["plan"]["target"], "lmp")

        def setIn(*f_path_and_value):
            *f_path, f_value = f_path_and_value

            def apply(f_doc: dict) -> None:
                f_node = f_doc
                for f_key in f_path[:-1]:
                    f_node = f_node[f_key]
                f_node[f_path[-1]] = f_value

            return apply

        def dropFrom(*f_path):
            def apply(f_doc: dict) -> None:
                f_node = f_doc
                for f_key in f_path[:-1]:
                    f_node = f_node[f_key]
                del f_node[f_path[-1]]

            return apply

        def growPoints(f_doc: dict) -> None:
            f_doc["scale_points"].append(copy.deepcopy(f_doc["scale_points"][0]))

        def swapTokenFor(f_doc: dict) -> None:
            f_doc["tokens"] = []

        # (base, mutation, expected message regex)
        f_rows = [
            # request
            (f_slurm, setIn("run_id", ""), "run_id must be a non-empty string"),
            (f_slurm, setIn("run_id", "  "), "run_id must be a non-empty string"),
            (f_slurm, setIn("request", ["ior"]), "request must be a dict, got: list"),
            (
                f_slurm,
                setIn("request", "target", ""),
                "request.target must be a non-empty",
            ),
            (
                f_slurm,
                setIn("request", "target", 7),
                "request.target must be a non-empty",
            ),
            (
                f_slurm,
                setIn("request", "scale", "  "),
                "request.scale must be a non-empty",
            ),
            (f_slurm, setIn("request", "ssd", 1), "request.ssd must be a boolean"),
            (
                f_slurm,
                setIn("request", "setup", 5),
                "request.setup must be a string or null",
            ),
            (
                f_slurm,
                setIn("request", "variant", 5),
                "request.variant must be a string or null",
            ),
            (
                f_slurm,
                setIn("request", "fast", "yes"),
                "request.fast must be a boolean",
            ),
            (
                f_slurm,
                setIn("request", "wallhour", True),
                "request.wallhour must be an integer or null",
            ),
            (
                f_slurm,
                setIn("request", "wallhour", "3"),
                "request.wallhour must be an integer or null",
            ),
            (
                f_slurm,
                setIn("request", "walltime", 3),
                "request.walltime must be a string or null",
            ),
            (
                f_slurm,
                setIn("request", "repeats", True),
                "request.repeats must be an integer or null",
            ),
            (
                f_slurm,
                setIn("request", "nodes", [True]),
                "request.nodes must be a list of integers",
            ),
            (
                f_slurm,
                setIn("request", "nodes", [0]),
                "Invalid request record: nodes must be",
            ),
            (
                f_slurm,
                setIn("request", "nodes", [2, 2]),
                "Invalid request record: nodes must be",
            ),
            # plan
            (f_slurm, setIn("plan", None), "plan must be a dict, got: NoneType"),
            (
                f_slurm,
                setIn("plan", "target", ""),
                "plan.target must be a non-empty string",
            ),
            (
                f_slurm,
                setIn("plan", "scale", ""),
                "plan.scale must be a non-empty string",
            ),
            (
                f_slurm,
                setIn("plan", "storage", "nvme"),
                "plan.storage must be 'hdd' or 'ssd'",
            ),
            (
                f_slurm,
                setIn("plan", "storage", None),
                "plan.storage must be 'hdd' or 'ssd'",
            ),
            (
                f_slurm,
                setIn("plan", "setup", " "),
                "plan.setup must be a non-empty string",
            ),
            # scale points
            (
                f_slurm,
                setIn("scale_points", []),
                "scale_points must be a non-empty list",
            ),
            (
                f_slurm,
                setIn("scale_points", {"tasks": 1}),
                "scale_points must be a non-empty list",
            ),
            (
                f_slurm,
                setIn("scale_points", ["x"]),
                r"scale_points\[0\] must be a dict, got: str",
            ),
            (
                f_slurm,
                setIn("scale_points", 0, "ppn", True),
                "values must be integers, not booleans",
            ),
            (
                f_slurm,
                setIn("scale_points", 0, "tasks", 0),
                "Invalid scale point at index 0: tasks must be a positive integer",
            ),
            # combinations
            (
                f_slurm,
                setIn("combinations", []),
                "combinations must be a non-empty list",
            ),
            (
                f_slurm,
                setIn("combinations", [3]),
                r"combinations\[0\] must be a dict, got: int",
            ),
            (
                f_slurm,
                setIn("combinations", 0, "key_count", False),
                r"combinations\[0\].key_count must be integer, not boolean",
            ),
            (
                f_slurm,
                setIn("combinations", 0, "processes", 0),
                "Invalid combination at index 0: processes must be a positive",
            ),
            # points
            (f_slurm, setIn("points", []), "points must be a non-empty list"),
            (
                f_slurm,
                growPoints,
                r"points count \(1\) must match scale_points count \(2\)",
            ),
            (
                f_slurm,
                setIn("points", [None]),
                r"points\[0\] must be a dict, got: NoneType",
            ),
            (
                f_slurm,
                setIn("points", 0, "ncpus", True),
                r"points\[0\].ncpus must be int or null, not boolean",
            ),
            (
                f_slurm,
                setIn("points", 0, "walltime", ""),
                "Invalid scheduled point at index 0: walltime must be a non-empty",
            ),
            # tokens
            (f_slurm, swapTokenFor, "tokens must be a non-empty list"),
            # site
            (f_slurm, setIn("site", []), "site must be a dict, got: list"),
            (
                f_slurm,
                setIn("site", "name", ""),
                "site.name must be a non-empty string",
            ),
            (
                f_slurm,
                setIn("site", "scheduler", "lsf"),
                "Invalid site.scheduler: 'lsf'",
            ),
            (
                f_slurm,
                setIn("site", "launcher", " "),
                "site.launcher must be a non-empty string",
            ),
            (
                f_slurm,
                setIn("site", "certification", "trusted"),
                "Invalid site.certification: 'trusted'",
            ),
            (
                f_slurm,
                setIn("site", "test_only", "no"),
                "site.test_only must be a boolean",
            ),
            (
                f_slurm,
                setIn("site", "install_prefix", "usr"),
                "site.install_prefix must be an absolute path",
            ),
            (
                f_slurm,
                setIn("site", "benchmark_roots", []),
                "site.benchmark_roots must be a dict",
            ),
            (
                f_slurm,
                setIn("site", "benchmark_roots", "hdd", "rel/dir"),
                r"site.benchmark_roots.hdd must be an absolute path, got: 'rel/dir'",
            ),
            (
                f_slurm,
                setIn("site", "lustre_pools", None),
                "site.lustre_pools must be a dict",
            ),
            (
                f_slurm,
                dropFrom("site", "lustre_pools", "ssd"),
                "Missing keys in site.lustre_pools",
            ),
            (
                f_slurm,
                setIn("site", "lustre_pools", "nvme", None),
                "Unexpected extra keys in site.lustre_pools",
            ),
            (
                f_slurm,
                setIn("site", "lustre_pools", "hdd", 4),
                r"site.lustre_pools.hdd must be string or null, got: 4",
            ),
            (
                f_slurm,
                setIn("site", "executables", []),
                "site.executables must be a dict",
            ),
            (
                f_slurm,
                dropFrom("site", "executables", "ior"),
                "Missing keys in site.executables",
            ),
            (
                f_slurm,
                setIn("site", "executables", "ior", "bin/ior"),
                r"site.executables.ior must be an absolute path, got: 'bin/ior'",
            ),
            (
                f_slurm,
                setIn("site", "modules", "gcc"),
                "site.modules must be a list of strings",
            ),
            (
                f_slurm,
                setIn("site", "modules", ["gcc", 3]),
                r"site.modules\[1\] must be a string",
            ),
            # resources
            (f_slurm, setIn("site", "resources", []), "site.resources must be a dict"),
            (
                f_slurm,
                setIn("site", "resources", "huge", {}),
                "Unexpected extra keys in site.resources",
            ),
            (
                f_slurm,
                setIn("site", "resources", "small", "cpu"),
                "site.resources.small must be a dict",
            ),
            (
                f_slurm,
                dropFrom("site", "resources", "small", "qos"),
                "Missing keys in site.resources.small",
            ),
            (
                f_slurm,
                setIn("site", "resources", "small", "mail_mode", "SOMETIMES"),
                "Invalid Slurm mail_mode: 'SOMETIMES'",
            ),
            (
                f_pbs,
                setIn("site", "resources", "small", "mail_mode", "never"),
                "Invalid PBS mail_mode: 'never'",
            ),
            (
                f_fake,
                setIn("site", "resources", "small", "mail_mode", "abe"),
                "Fake scheduler cannot accept mail_mode: 'abe'",
            ),
            # rank identity
            (
                f_slurm,
                setIn("site", "rank_identity", None),
                "site.rank_identity must be a dict",
            ),
            (
                f_slurm,
                dropFrom("site", "rank_identity", "node"),
                "Missing keys in site.rank_identity",
            ),
            (
                f_slurm,
                setIn("site", "rank_identity", "global", ""),
                "Invalid site.rank_identity:",
            ),
            # cancellation
            (
                f_slurm,
                setIn("site", "cancellation", 8),
                "site.cancellation must be a dict",
            ),
            (
                f_slurm,
                dropFrom("site", "cancellation", "grace_seconds"),
                "Missing keys in site.cancellation",
            ),
            (
                f_slurm,
                setIn("site", "cancellation", "grace_seconds", True),
                "site.cancellation values must be integers, not booleans",
            ),
            (
                f_slurm,
                setIn("site", "cancellation", "poll_interval_seconds", 0),
                "Invalid site.cancellation:",
            ),
        ]
        for f_base, f_mutate, f_pattern in f_rows:
            f_doc = copy.deepcopy(f_base)
            f_mutate(f_doc)
            with self.subTest(pattern=f_pattern):
                with self.assertRaisesRegex(ManifestValidationError, f_pattern):
                    ManifestSerializer.deserialize(f_doc)
        # Every unmutated base still deserializes: the rows above fail on their own mutation
        for f_base in (f_slurm, f_pbs, f_fake, f_lmp):
            self.assertEqual(
                ManifestSerializer.deserialize(copy.deepcopy(f_base)).run_id,
                "run-mutate",
            )

    def testShiftOptionManifestSerializationRoundTrip(self) -> None:
        """A request with shift=True records it in the manifest and reads it back; a
        non-boolean shift is refused."""
        f_req = RunRequest("lsmio", "local", f_shift=True)
        f_plan = RunPlanner.createPlan(
            f_request=f_req,
            f_profile=self.m_viking_profile,
            f_run_id_source=lambda: "run-shift-test",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=lambda: "lm-000000000000000000000001",
        )
        f_json_str = ManifestSerializer.serialize(f_plan)
        f_dict = json.loads(f_json_str)
        self.assertIs(f_dict["request"]["shift"], True)

        f_reconstructed = ManifestSerializer.deserialize(f_json_str).toRunPlan()
        self.assertTrue(f_reconstructed.request.shift)
        self.assertEqual(f_reconstructed, f_plan)
        self.assertEqual(ManifestSerializer.serialize(f_reconstructed), f_json_str)

        f_dict["request"]["shift"] = "yes"
        with self.assertRaisesRegex(
            ManifestValidationError, "request.shift must be a boolean"
        ):
            ManifestSerializer.deserialize(f_dict)

        f_unshifted = RunPlanner.createPlan(
            f_request=RunRequest("lsmio", "local"),
            f_profile=self.m_viking_profile,
            f_run_id_source=lambda: "run-shift-test",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=lambda: "lm-000000000000000000000001",
        )
        self.assertNotIn(
            "shift", json.loads(ManifestSerializer.serialize(f_unshifted))["request"]
        )
        self.assertNotEqual(f_unshifted, f_plan)


class ManifestDocumentContractTest(unittest.TestCase):
    """Exhaustive contract tests for ManifestDocument validation guards, immutability, repr, and equality."""

    def setUp(self) -> None:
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
        self.m_req = RunRequest("ior", "local")
        self.m_plan = RunPlanner.createPlan(
            f_request=self.m_req,
            f_profile=self.m_viking_profile,
            f_run_id_source=lambda: "run-contract-doc",
            f_clock=lambda: "2026-08-20T12:00:00Z",
            f_token_source=lambda: "lm-000000000000000000000001",
        )
        self.m_valid_doc = ManifestSerializer.deserialize(
            ManifestSerializer.serialize(self.m_plan)
        )

    def _makeArgs(self, **f_overrides):
        f_args = {
            "f_schema_version": self.m_valid_doc.schema_version,
            "f_run_id": self.m_valid_doc.run_id,
            "f_created_at_utc": self.m_valid_doc.created_at_utc,
            "f_request": self.m_valid_doc.request,
            "f_site": self.m_valid_doc.site,
            "f_plan": self.m_valid_doc.plan,
            "f_scale_points": self.m_valid_doc.scale_points,
            "f_combinations": self.m_valid_doc.combinations,
            "f_points": self.m_valid_doc.points,
            "f_tokens": self.m_valid_doc.tokens,
        }
        f_args.update(f_overrides)
        return f_args

    def testManifestDocumentSchemaVersionValidation(self) -> None:
        """Assert non-int, bool, or != 1 schema_version raises ManifestValidationError (line 2062; arc [2057, 2062])."""
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_schema_version=2))
        self.assertIn("schema_version must be integer 1, got: 2", str(f_ctx.exception))

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_schema_version=True))
        self.assertIn(
            "schema_version must be integer 1, got: True", str(f_ctx.exception)
        )

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_schema_version="1"))
        self.assertIn(
            "schema_version must be integer 1, got: '1'", str(f_ctx.exception)
        )

    def testManifestDocumentRunIdValidation(self) -> None:
        """Assert non-str, empty, or whitespace run_id raises ManifestValidationError (line 2066; arc [2065, 2066])."""
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_run_id=""))
        self.assertIn(
            "run_id must be a non-empty string, got: ''", str(f_ctx.exception)
        )

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_run_id="   "))
        self.assertIn(
            "run_id must be a non-empty string, got: '   '", str(f_ctx.exception)
        )

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_run_id=12345))
        self.assertIn(
            "run_id must be a non-empty string, got: 12345", str(f_ctx.exception)
        )

    def testManifestDocumentCreatedAtUtcValidation(self) -> None:
        """Assert invalid created_at_utc format or date raises ManifestValidationError (lines 2070, 2074, 2079, 2080)."""
        # Non-empty string check (line 2070; arc [2069, 2070])
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_created_at_utc=""))
        self.assertIn(
            "created_at_utc must be a non-empty string, got: ''", str(f_ctx.exception)
        )

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_created_at_utc="   "))
        self.assertIn(
            "created_at_utc must be a non-empty string, got: '   '",
            str(f_ctx.exception),
        )

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_created_at_utc=None))
        self.assertIn(
            "created_at_utc must be a non-empty string, got: None", str(f_ctx.exception)
        )

        # ISO UTC pattern check (line 2074; arc [2073, 2074])
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_created_at_utc="2026-08-20 12:00:00"))
        self.assertIn(
            "must match exact ISO 8601 UTC format YYYY-MM-DDTHH:MM:SSZ",
            str(f_ctx.exception),
        )

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(
                **self._makeArgs(f_created_at_utc="2026-08-20T12:00:00+00:00")
            )
        self.assertIn(
            "must match exact ISO 8601 UTC format YYYY-MM-DDTHH:MM:SSZ",
            str(f_ctx.exception),
        )

        # Valid calendar date/time check (lines 2079, 2080)
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_created_at_utc="2026-02-30T12:00:00Z"))
        self.assertIn("is not a valid UTC date/time", str(f_ctx.exception))

    def testManifestDocumentRequestValidation(self) -> None:
        """Assert non-RunRequest request raises ManifestValidationError (line 2085; arc [2084, 2085])."""
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_request="not-a-request"))
        self.assertIn(
            "request must be a RunRequest, got: 'not-a-request'", str(f_ctx.exception)
        )

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_request=None))
        self.assertIn("request must be a RunRequest, got: None", str(f_ctx.exception))

    def testManifestDocumentSiteValidation(self) -> None:
        """Assert non-SiteProfile site raises ManifestValidationError (line 2089; arc [2088, 2089])."""
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_site="not-a-site"))
        self.assertIn(
            "site must be a SiteProfile, got: 'not-a-site'", str(f_ctx.exception)
        )

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_site=None))
        self.assertIn("site must be a SiteProfile, got: None", str(f_ctx.exception))

    def testManifestDocumentPlanValidation(self) -> None:
        """Assert non-Mapping plan raises ManifestValidationError (line 2093; arc [2092, 2093])."""
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_plan="not-a-plan"))
        self.assertIn("plan must be a mapping, got: 'not-a-plan'", str(f_ctx.exception))

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_plan=[1, 2, 3]))
        self.assertIn("plan must be a mapping, got: [1, 2, 3]", str(f_ctx.exception))

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_plan=None))
        self.assertIn("plan must be a mapping, got: None", str(f_ctx.exception))

    def testManifestDocumentScalePointsAndCombinationsEmptyValidation(self) -> None:
        """Assert empty scale_points or combinations raises ManifestValidationError (lines 2095, 2097)."""
        # Scale points empty (line 2095; arc [2094, 2095])
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_scale_points=()))
        self.assertIn("scale_points must not be empty", str(f_ctx.exception))

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_scale_points=[]))
        self.assertIn("scale_points must not be empty", str(f_ctx.exception))

        # Combinations empty (line 2097; arc [2096, 2097])
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_combinations=()))
        self.assertIn("combinations must not be empty", str(f_ctx.exception))

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_combinations=[]))
        self.assertIn("combinations must not be empty", str(f_ctx.exception))

    def testManifestDocumentPointsAndTokensCountMismatchValidation(self) -> None:
        """Assert points count != scale_points count or tokens != points raises ManifestValidationError (lines 2099, 2103)."""
        # Points count mismatch (line 2099; arc [2098, 2099])
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_points=()))
        self.assertIn(
            "points count (0) must equal scale_points count (1)", str(f_ctx.exception)
        )

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(
                **self._makeArgs(f_points=list(self.m_valid_doc.points) * 2)
            )
        self.assertIn(
            "points count (2) must equal scale_points count (1)", str(f_ctx.exception)
        )

        # Tokens count mismatch (line 2103; arc [2102, 2103])
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_tokens=()))
        self.assertIn(
            "tokens count (0) must equal points count (1)", str(f_ctx.exception)
        )

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(
                **self._makeArgs(f_tokens=list(self.m_valid_doc.tokens) * 2)
            )
        self.assertIn(
            "tokens count (2) must equal points count (1)", str(f_ctx.exception)
        )

    def testManifestDocumentTokenFormatAndDuplicateValidation(self) -> None:
        """Assert invalid token format or duplicate token raises ManifestValidationError (lines 2110, 2114)."""
        # Token format invalid (line 2110; arc [2109, 2110])
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_tokens=["invalid-token"]))
        self.assertIn(
            "is invalid; must match '^lm-[0-9a-f]{24}$'", str(f_ctx.exception)
        )

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_tokens=[12345]))
        self.assertIn(
            "is invalid; must match '^lm-[0-9a-f]{24}$'", str(f_ctx.exception)
        )

        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(**self._makeArgs(f_tokens=["lm-ZZZZZZZZZZZZZZZZZZZZZZZZ"]))
        self.assertIn(
            "is invalid; must match '^lm-[0-9a-f]{24}$'", str(f_ctx.exception)
        )

        # Duplicate correlation tokens (line 2114; arc [2113, 2114])
        f_sp2 = list(self.m_valid_doc.scale_points) * 2
        f_pts2 = list(self.m_valid_doc.points) * 2
        f_tok_dup = [self.m_valid_doc.tokens[0], self.m_valid_doc.tokens[0]]
        with self.assertRaises(ManifestValidationError) as f_ctx:
            ManifestDocument(
                **self._makeArgs(
                    f_scale_points=f_sp2, f_points=f_pts2, f_tokens=f_tok_dup
                )
            )
        self.assertIn(
            f"Duplicate correlation token: '{self.m_valid_doc.tokens[0]}'",
            str(f_ctx.exception),
        )

    def testManifestDocumentUnfrozenMutationAndDeletion(self) -> None:
        """Assert unfrozen instance allows attribute mutation and deletion via super() (lines 2132, 2139)."""
        f_unfrozen = ManifestDocument.__new__(ManifestDocument)

        # Unfrozen mutation via __setattr__ (line 2132; arc [2130, 2132])
        f_unfrozen.m_run_id = "unfrozen-run-id"
        self.assertEqual(f_unfrozen.m_run_id, "unfrozen-run-id")

        # Unfrozen deletion via __delattr__ (line 2139; arc [2135, 2139])
        del f_unfrozen.m_run_id
        self.assertFalse(hasattr(f_unfrozen, "m_run_id"))

    def testManifestDocumentReprAndEquality(self) -> None:
        """Assert repr formatting and equality contract against non-manifest objects (lines 2212, 2239)."""
        # Repr (line 2212)
        f_repr = repr(self.m_valid_doc)
        self.assertTrue(
            f_repr.startswith(
                "ManifestDocument(schema_version=1, run_id='run-contract-doc'"
            )
        )
        self.assertIn("request=RunRequest(target='ior'", f_repr)
        self.assertIn("site=", f_repr)
        self.assertIn("tokens=('lm-000000000000000000000001',)", f_repr)

        # Equality against non-ManifestDocument (line 2239; arc [2226, 2239])
        self.assertFalse(self.m_valid_doc == "not-a-manifest")
        self.assertFalse(self.m_valid_doc == 42)
        self.assertFalse(self.m_valid_doc is None)
        self.assertFalse(self.m_valid_doc == {"run_id": "run-contract-doc"})

        # Equality against equal ManifestDocument
        f_doc_copy = ManifestDocument(**self._makeArgs())
        self.assertEqual(self.m_valid_doc, f_doc_copy)

    def testManifestDocumentValidDirectConstructionAndProperties(self) -> None:
        """Assert direct construction assigns attributes, properties, and serializations match."""
        f_doc = ManifestDocument(**self._makeArgs())
        self.assertEqual(f_doc.schema_version, 1)
        self.assertEqual(f_doc.run_id, "run-contract-doc")
        self.assertEqual(f_doc.created_at_utc, "2026-08-20T12:00:00Z")
        self.assertEqual(f_doc.request, self.m_valid_doc.request)
        self.assertEqual(f_doc.site, self.m_valid_doc.site)
        self.assertEqual(f_doc.site.toDict(), self.m_viking_profile.toDict())
        self.assertEqual(f_doc.plan, self.m_valid_doc.plan)
        self.assertEqual(f_doc.scale_points, self.m_valid_doc.scale_points)
        self.assertEqual(f_doc.combinations, self.m_valid_doc.combinations)
        self.assertEqual(f_doc.points, self.m_valid_doc.points)
        self.assertEqual(f_doc.tokens, self.m_valid_doc.tokens)

        self.assertEqual(f_doc.toDict(), self.m_valid_doc.toDict())
        self.assertEqual(f_doc.toJson(), self.m_valid_doc.toJson())
        self.assertEqual(f_doc.toRunPlan(), self.m_valid_doc.toRunPlan())
