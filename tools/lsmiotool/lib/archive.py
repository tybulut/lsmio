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

"""Atomic move-on-archive semantics and collision-guarded archive engine for LSMIO."""

import json
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union


class ArchiveError(Exception):
    """Base exception for archival errors and state hygiene failures."""

    pass


class ArchiveRequest:
    """Immutable parsed and validated archive request value object.

    setup: LSMIO setup naming the arm (bmtool BM_SETUP); None means BM_SETUP from
    the environment, else NATIVE (or, for an lsmiotool run root, the run's own).
    source: explicit source (an lsmiotool run root or a bmtool outputs directory);
    None means resolve it from the benchmark root.
    """

    __slots__ = (
        "m_target",
        "m_scale",
        "m_variant",
        "m_dest",
        "m_setup",
        "m_source",
        "_frozen",
    )

    def __init__(
        self,
        f_target: str,
        f_scale: str,
        f_variant: Optional[str] = None,
        f_dest: Optional[str] = None,
        f_setup: Optional[str] = None,
        f_source: Optional[str] = None,
    ) -> None:
        if not isinstance(f_target, str) or not f_target.strip():
            raise ArchiveError(f"target must be a non-empty string, got: {f_target!r}")
        if not isinstance(f_scale, str) or not f_scale.strip():
            raise ArchiveError(f"scale must be a non-empty string, got: {f_scale!r}")
        if f_variant is not None and (
            not isinstance(f_variant, str) or not f_variant.strip()
        ):
            raise ArchiveError(
                f"variant must be a non-empty string or None, got: {f_variant!r}"
            )
        if f_dest is not None and (not isinstance(f_dest, str) or not f_dest.strip()):
            raise ArchiveError(
                f"dest must be a non-empty string or None, got: {f_dest!r}"
            )
        if f_setup is not None and (
            not isinstance(f_setup, str) or not f_setup.strip()
        ):
            raise ArchiveError(
                f"setup must be a non-empty string or None, got: {f_setup!r}"
            )
        if f_source is not None and (
            not isinstance(f_source, str) or not f_source.strip()
        ):
            raise ArchiveError(
                f"source must be a non-empty string or None, got: {f_source!r}"
            )

        super().__setattr__("m_target", f_target.strip().lower())
        super().__setattr__("m_scale", f_scale.strip().lower())
        super().__setattr__(
            "m_variant", f_variant.strip().lower() if f_variant else None
        )
        super().__setattr__("m_dest", f_dest.strip() if f_dest else None)
        super().__setattr__("m_setup", f_setup.strip().upper() if f_setup else None)
        super().__setattr__("m_source", f_source.strip() if f_source else None)
        super().__setattr__("_frozen", True)

    def __setattr__(self, f_key: str, f_value: Any) -> None:
        if getattr(self, "_frozen", False):
            raise AttributeError(f"Cannot modify immutable {self.__class__.__name__}")
        super().__setattr__(f_key, f_value)

    def __delattr__(self, f_key: str) -> None:
        if getattr(self, "_frozen", False):
            raise AttributeError(
                f"Cannot delete attribute from immutable {self.__class__.__name__}"
            )
        super().__delattr__(f_key)

    @property
    def target(self) -> str:
        return self.m_target

    @property
    def scale(self) -> str:
        return self.m_scale

    @property
    def variant(self) -> Optional[str]:
        return self.m_variant

    @property
    def dest(self) -> Optional[str]:
        return self.m_dest

    @property
    def setup(self) -> Optional[str]:
        return self.m_setup

    @property
    def source(self) -> Optional[str]:
        return self.m_source

    def toDict(self) -> Dict[str, Any]:
        """Convert ArchiveRequest to dictionary representation."""
        f_dict: Dict[str, Any] = {
            "target": self.m_target,
            "scale": self.m_scale,
            "variant": self.m_variant,
            "dest": self.m_dest,
        }
        if self.m_setup is not None:
            f_dict["setup"] = self.m_setup
        if self.m_source is not None:
            f_dict["source"] = self.m_source
        return f_dict

    def __repr__(self) -> str:
        return (
            f"ArchiveRequest(target={self.m_target!r}, "
            f"scale={self.m_scale!r}, "
            f"variant={self.m_variant!r}, "
            f"dest={self.m_dest!r}, "
            f"setup={self.m_setup!r}, "
            f"source={self.m_source!r})"
        )

    def __eq__(self, f_other: Any) -> bool:
        if isinstance(f_other, ArchiveRequest):
            return (
                self.m_target == f_other.m_target
                and self.m_scale == f_other.m_scale
                and self.m_variant == f_other.m_variant
                and self.m_dest == f_other.m_dest
                and self.m_setup == f_other.m_setup
                and self.m_source == f_other.m_source
            )
        return False

    def __hash__(self) -> int:
        return hash(
            (
                self.m_target,
                self.m_scale,
                self.m_variant,
                self.m_dest,
                self.m_setup,
                self.m_source,
            )
        )


def resolveArchiveDest(
    f_benchmark_root: str,
    f_mode: Optional[str] = None,
    f_scale: Optional[str] = None,
    f_explicit: Optional[str] = None,
    f_versioned: bool = False,
    f_target: Optional[str] = None,
    f_scaling: str = "strong",
) -> str:
    """Resolve the archive destination root, mirroring bmtool/include/archive-dest.in.sh.

    Layout (destinations under <benchmark_root>/lsmio-archive):
        backends/<scale>   multi-backend intra-allocation runs (mode 'backends')
        epocpp/<scale>     epocpp runs, one arm per run kind (target 'epocpp';
                           epocpp/<scale>-weak when f_scaling == 'weak')
        ior/<scale>        ior scaling runs, one arm per IOR setup (target 'ior', mode
                           'backends'; lsmiotool only, bmtool never archived ior)
        variants           variant matrix runs (scale 'variants')
        variants-versioned --versioned variant runs; bmtool archives these to 'variants',
                           where 'compare variants' would chart them with the matrix runs
        baseline           plain scaling runs (local, bake, small, large)

    Args:
        f_benchmark_root: Benchmark root ($BM_PATH equivalent).
        f_mode: Launch mode ('backends' or 'standard'); None means standard.
        f_scale: Scale token ('variants' or a plain scale); 'baseline' is the
            deprecated spelling of 'variants'.
        f_explicit: Explicit destination from --dest / --out-dir or BM_ARCHIVE_DEST.
            Absolute paths are used as given, except a path starting with
            '/lsmio-archive' which is treated as benchmark-root relative;
            relative paths resolve against the benchmark root.
        f_versioned: A --versioned run (scale 'variants' only).
        f_target: Benchmark ('lsmio' when None); 'ior' archives apart from LSMIO, and
            'epocpp' to epocpp/<scale> (or epocpp/<scale>-weak for weak scaling).
        f_scaling: Scaling mode ('strong' or 'weak'; default 'strong').

    Returns:
        Absolute archive destination root.
    """
    f_root = os.path.join(f_benchmark_root, "lsmio-archive")

    f_val = str(f_explicit).strip() if f_explicit else ""
    if f_val:
        if f_val == "/lsmio-archive" or f_val.startswith("/lsmio-archive/"):
            return os.path.join(f_benchmark_root, f_val.lstrip("/"))
        if os.path.isabs(f_val):
            return f_val
        return os.path.join(f_benchmark_root, f_val)

    f_norm_mode = (f_mode or "standard").strip().lower()
    f_norm_scale = (f_scale or "").strip().lower()
    if f_norm_scale == "baseline":
        f_norm_scale = "variants"

    if (f_target or "").strip().lower() == "epocpp":
        # Next to the IOR setups (ior/<scale>), apart from LSMIO's backends
        f_epocpp_root = os.path.join(f_root, "epocpp")
        if not f_norm_scale:
            return f_epocpp_root
        f_scale_dir = (
            f"{f_norm_scale}-weak"
            if f_scaling.strip().lower() == "weak"
            else f_norm_scale
        )
        return os.path.join(f_epocpp_root, f_scale_dir)
    if f_norm_mode == "backends" and (f_target or "").strip().lower() == "ior":
        return (
            os.path.join(f_root, "ior", f_norm_scale)
            if f_norm_scale
            else os.path.join(f_root, "ior")
        )
    if f_norm_mode == "backends":
        return (
            os.path.join(f_root, "backends", f_norm_scale)
            if f_norm_scale
            else os.path.join(f_root, "backends")
        )
    if f_norm_scale == "variants":
        return os.path.join(f_root, "variants-versioned" if f_versioned else "variants")
    return os.path.join(f_root, "baseline")


class ArchiveEngine:
    """Core engine executing move-on-archive semantics with collision avoidance."""

    # Written into an archive exported from an lsmiotool run root (exportRunRoot), so
    # the same run is not archived twice; not part of bmtool's layout
    RUN_MARKER_FILE = ".lsmiotool-run.json"

    # Written next to a multi-arm run's manifest by 'lsmiotool run': the arm belongs to a
    # paired/versioned/backends group and is archived by the run itself
    ARM_MARKER_FILE = ".lsmiotool-arm.json"

    @classmethod
    def writeRunMarker(
        cls,
        f_target: Union[str, Path],
        f_run_id: str,
        f_run_root: Union[str, Path],
        f_points: List[str],
    ) -> None:
        """Record in an archive dir which run (and points) it was exported from, so the
        same run is not archived twice. Points of an existing marker for the same run are
        kept (a backends arm is archived one point at a time).

        The top level describes the run that wrote last. A folder that holds points of
        several runs (a later 'variants' run adds the node counts missing from a pair)
        keeps the other runs in 'other_runs', oldest first; the key is written only when
        there is one."""
        from lsmiotool.lib.log import Console

        f_path = os.path.join(str(f_target), cls.RUN_MARKER_FILE)
        f_all_points = list(f_points)
        f_others: List[Dict[str, Any]] = []
        try:
            with open(f_path, "r", encoding="utf-8") as f_f:
                f_old = json.load(f_f)
            f_seen: Set[str] = set()
            for f_entry in cls._markerEntries(f_old):
                f_old_id = f_entry["run_id"]
                if f_old_id in f_seen:
                    continue
                f_seen.add(f_old_id)
                if f_old_id == f_run_id:
                    f_all_points = sorted(
                        set(f_entry.get("points") or []) | set(f_points)
                    )
                else:
                    f_others.append(f_entry)
        except (OSError, ValueError):
            pass
        f_doc: Dict[str, Any] = {
            "run_id": f_run_id,
            "run_root": os.path.abspath(str(f_run_root)),
            "points": f_all_points,
        }
        if f_others:
            f_doc["other_runs"] = f_others
        try:
            with open(f_path, "w", encoding="utf-8") as f_f:
                json.dump(f_doc, f_f, indent=2)
        except OSError as f_err:
            Console.warning(
                f"Cannot write {cls.RUN_MARKER_FILE} in {f_target}: {f_err}"
            )

    @classmethod
    def _markerEntries(cls, f_doc: Any) -> List[Dict[str, Any]]:
        """The well-formed run entries of a run marker document, oldest first: every
        'other_runs' entry in its stored order, then the top level. Each is a dict with
        a string 'run_id', 'run_root' and a list of string 'points'. Malformed entries
        (and a malformed 'other_runs') are ignored."""
        if not isinstance(f_doc, dict):
            return []
        f_raw: List[Any] = []
        f_others = f_doc.get("other_runs")
        if isinstance(f_others, list):
            f_raw.extend(f_others)
        f_raw.append(f_doc)
        f_out: List[Dict[str, Any]] = []
        for f_entry in f_raw:
            if not isinstance(f_entry, dict) or not isinstance(
                f_entry.get("run_id"), str
            ):
                continue
            f_points = f_entry.get("points")
            f_out.append(
                {
                    "run_id": f_entry["run_id"],
                    "run_root": f_entry.get("run_root"),
                    "points": (
                        [str(f_p) for f_p in f_points]
                        if isinstance(f_points, list)
                        else []
                    ),
                }
            )
        return f_out

    @classmethod
    def readArmMarker(cls, f_run_root: Union[str, Path]) -> Optional[Dict[str, Any]]:
        """The arm marker of a run root written by a multi-arm 'lsmiotool run', or None."""
        try:
            with open(
                os.path.join(str(f_run_root), cls.ARM_MARKER_FILE),
                "r",
                encoding="utf-8",
            ) as f_f:
                f_doc = json.load(f_f)
        except (OSError, ValueError):
            return None
        return f_doc if isinstance(f_doc, dict) else None

    @classmethod
    def findArchivedRun(
        cls, f_dest_root: Union[str, Path], f_run_id: str
    ) -> Optional[str]:
        """The outputs-* dir under f_dest_root exported from run f_run_id, or None."""
        f_dest = str(f_dest_root)
        try:
            f_entries = sorted(os.listdir(f_dest))
        except OSError:
            return None
        for f_entry in f_entries:
            if not f_entry.startswith("outputs-"):
                continue
            f_marker = os.path.join(f_dest, f_entry, cls.RUN_MARKER_FILE)
            try:
                with open(f_marker, "r", encoding="utf-8") as f_f:
                    f_doc = json.load(f_f)
            except (OSError, ValueError):
                continue
            if any(f_e["run_id"] == f_run_id for f_e in cls._markerEntries(f_doc)):
                return os.path.join(f_dest, f_entry)
        return None

    @classmethod
    def archivedPoints(cls, f_dest_root: Union[str, Path], f_run_id: str) -> List[str]:
        """Points of run f_run_id recorded by the run markers of the outputs-* dirs under
        f_dest_root (several dirs for the :base twin of a paired baseline)."""
        f_dest = str(f_dest_root)
        try:
            f_entries = sorted(os.listdir(f_dest))
        except OSError:
            return []
        f_points: Set[str] = set()
        for f_entry in f_entries:
            if not f_entry.startswith("outputs-"):
                continue
            try:
                with open(
                    os.path.join(f_dest, f_entry, cls.RUN_MARKER_FILE),
                    "r",
                    encoding="utf-8",
                ) as f_f:
                    f_doc = json.load(f_f)
            except (OSError, ValueError):
                continue
            for f_e in cls._markerEntries(f_doc):
                if f_e["run_id"] == f_run_id:
                    f_points.update(f_e["points"])
        return sorted(f_points)

    @classmethod
    def exportRunRoot(
        cls,
        f_run_root: Union[str, Path],
        f_dest_root: Union[str, Path],
        f_arm_id: str,
        f_target_path: Optional[Union[str, Path]] = None,
    ) -> Tuple[str, List[str], List[str]]:
        """Archive an lsmiotool run root in bmtool's layout, as 'lsmiotool run' does.

        The rank logs of every succeeded scale point are copied (lib/export.py) to
        <target>/<nodes>/<date>/out-<arm>-<rf>-<bs>-...txt and the agg files and
        lsm-report.csv generated (an IOR arm: its outputs, named by the IOR setup, and
        ior-report.csv); the run root itself is left untouched (it is the run's
        evidence), so nothing is recreated in its place.

        Returns:
            (target directory, exported point ids, skipped point ids)

        Raises:
            ArchiveError: When the run root cannot be read or no point could be
                exported (nothing is left behind in the destination then).
        """
        from lsmiotool.lib.arms import isIorArmId
        from lsmiotool.lib.export import (
            exportIorPoint,
            exportPoint,
            generateIorReports,
            generateReports,
        )
        from lsmiotool.lib.log import Console
        from lsmiotool.lib.runparse import RunParseError, RunRootResolver
        from lsmiotool.lib.state import PointRunState

        try:
            f_resolved = RunRootResolver.resolve(str(f_run_root), f_allow_partial=True)
        except RunParseError as f_err:
            raise ArchiveError(f"Cannot read run root {f_run_root}: {f_err}") from f_err

        f_store = f_resolved.evidenceStore
        f_skipped = [
            f_pt.pointId
            for f_pt in f_resolved.points
            if f_pt.state != PointRunState.SUCCEEDED
        ]
        f_points = [
            f_pt for f_pt in f_resolved.points if f_pt.state == PointRunState.SUCCEEDED
        ]
        if not f_points:
            raise ArchiveError(
                f"Run '{f_resolved.runId}' ({f_run_root}) has no succeeded scale point "
                f"to archive"
            )

        f_target = (
            os.path.abspath(str(f_target_path))
            if f_target_path is not None
            else cls.resolveTargetDirectory(f_dest_root, f_arm_id)
        )
        f_created = not os.path.exists(f_target)
        f_ior = isIorArmId(f_arm_id)
        f_exported: List[str] = []
        for f_pt in f_points:
            try:
                (exportIorPoint if f_ior else exportPoint)(
                    f_layout=f_store.layout,
                    f_evidence_store=f_store,
                    f_scale_point=f_pt.scalePoint,
                    f_ordinal=f_pt.ordinal,
                    f_combinations=f_resolved.plan.combinations,
                    # bmtool's IOR outputs are named by the IOR setup (base, hdf5-c)
                    f_infix=(
                        str(f_resolved.plan.request.setup or "BASE").lower()
                        if f_ior
                        else f_arm_id
                    ),
                    f_node_dir=os.path.join(f_target, str(f_pt.scalePoint.nodes)),
                )
            except Exception as f_err:
                Console.warning(f"Not archiving point '{f_pt.pointId}': {f_err}")
                f_skipped.append(f_pt.pointId)
                continue
            f_exported.append(f_pt.pointId)

        if not f_exported:
            if f_created:
                shutil.rmtree(f_target, ignore_errors=True)
            raise ArchiveError(
                f"No point of run '{f_resolved.runId}' could be exported from {f_run_root}"
            )

        if f_ior:
            if not generateIorReports(f_target):
                Console.warning(f"No ior-report.csv rows for {f_target}")
        else:
            from lsmiotool.lib.run import RunPlanner

            f_combos = getattr(f_resolved.manifest, "combinations", None) or ()
            f_stripes = (
                None
                if getattr(f_resolved.manifest.site, "lustre", True)
                else (
                    tuple(dict.fromkeys(str(f_c.stripe_count) for f_c in f_combos))
                    or (str(RunPlanner.NON_LUSTRE_STRIPE_COUNT),)
                )
            )
            if not generateReports(f_target, f_stripe_counts=f_stripes):
                Console.warning(f"No lsm-report.csv rows for {f_target}")
        cls.writeRunMarker(f_target, f_resolved.runId, f_run_root, f_exported)
        return f_target, f_exported, f_skipped

    @classmethod
    def resolveArmId(
        cls,
        f_setup: str = "NATIVE",
        f_variant: Optional[str] = None,
    ) -> str:
        """Derives mechanical arm identifier string matching bmtool archive.in.sh.

        Arm ID = VariantCatalogue.getInfix(f_setup, f_variant)
        """
        from lsmiotool.lib.variants import VariantCatalogue

        if not isinstance(f_setup, str) or not f_setup.strip():
            f_setup = "NATIVE"
        return VariantCatalogue.getInfix(f_setup.strip(), f_variant)

    @classmethod
    def resolvePairTargetDirectories(
        cls,
        f_dest_dir: Union[str, Path],
        f_arm_id: str,
        f_nodes: Optional[int] = None,
    ) -> Tuple[str, str]:
        """Atomically resolves synchronized target paths for paired (:run, :base) archives.

        With f_nodes (a positive int), the slot is chosen for that node count: the first
        of unsuffixed, -1, -2, ... for which neither outputs-<arm>:run[-k]/<f_nodes> nor
        outputs-<arm>:base[-k]/<f_nodes> exists. Whether the twin folders exist does not
        matter, so a node count missing from an existing pair is added to it."""
        if not f_dest_dir or not str(f_dest_dir).strip():
            raise ArchiveError(
                f"dest_dir must be a non-empty path, got: {f_dest_dir!r}"
            )
        if not isinstance(f_arm_id, str) or not f_arm_id.strip():
            raise ArchiveError(f"arm_id must be a non-empty string, got: {f_arm_id!r}")
        if f_nodes is not None and (
            isinstance(f_nodes, bool) or not isinstance(f_nodes, int) or f_nodes < 1
        ):
            raise ArchiveError(f"nodes must be a positive integer, got: {f_nodes!r}")

        dest_root = Path(os.path.abspath(str(f_dest_dir)))
        run_base = dest_root / f"outputs-{f_arm_id}:run"
        base_base = dest_root / f"outputs-{f_arm_id}:base"

        if f_nodes is not None:
            f_slot = 0
            while True:
                f_tail = "" if f_slot == 0 else f"-{f_slot}"
                f_run = dest_root / f"outputs-{f_arm_id}:run{f_tail}"
                f_base = dest_root / f"outputs-{f_arm_id}:base{f_tail}"
                if not (f_run / str(f_nodes)).exists() and not (
                    f_base / str(f_nodes)
                ).exists():
                    return (str(f_run), str(f_base))
                f_slot += 1

        if not run_base.exists() and not base_base.exists():
            return (str(run_base), str(base_base))

        suffix = 1
        while (dest_root / f"outputs-{f_arm_id}:run-{suffix}").exists() or (
            dest_root / f"outputs-{f_arm_id}:base-{suffix}"
        ).exists():
            suffix += 1

        return (
            str(dest_root / f"outputs-{f_arm_id}:run-{suffix}"),
            str(dest_root / f"outputs-{f_arm_id}:base-{suffix}"),
        )

    @classmethod
    def resolveTargetDirectory(
        cls,
        f_dest_dir: Union[str, Path],
        f_arm_id: str,
        f_role: Optional[str] = None,
    ) -> str:
        """Calculates collision-free archive destination path, returning str (INV-PAIR-8)."""
        if not f_dest_dir or not str(f_dest_dir).strip():
            raise ArchiveError(
                f"dest_dir must be a non-empty path, got: {f_dest_dir!r}"
            )
        dest_root = Path(os.path.abspath(str(f_dest_dir)))
        if f_role:
            base_name = f"outputs-{f_arm_id}:{f_role}"
        else:
            base_name = f"outputs-{f_arm_id}" if f_arm_id else "outputs"
        base_path = dest_root / base_name
        if not base_path.exists():
            return str(base_path)
        suffix = 1
        while (dest_root / f"{base_name}-{suffix}").exists():
            suffix += 1
        return str(dest_root / f"{base_name}-{suffix}")
