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

"""Unit tests for ARCHER2 relocation of the worker tree off /home."""

import os
import shutil
import stat
import tempfile
import unittest
from types import SimpleNamespace
from typing import Any, List

from lsmiotool.lib.relocate import (
    RelocationError,
    buildRsyncArgv,
    homePrefixes,
    isUnderHomePrefix,
    planRelocation,
    relocateForSite,
)
from lsmiotool.lib.resources import ResourceLocator
from lsmiotool.lib.site import EnvironmentResolver


_INSTALLED_WORKER = """#!/usr/bin/env python3
REL_LIBEXEC_TO_PYTHON = "../../share/lsmio/python"
REL_LIBEXEC_TO_PROFILE = "../../share/lsmio/etc/environments.json"
REL_LIBEXEC_TO_ETC = "../../share/lsmio/etc/environments.json"
REL_LIBEXEC_TO_ASSETS = "../../share/lsmio/lmp-reaxff"
REL_LIBEXEC_TO_WORKER = "lsmiotool-worker"
REL_LIBEXEC_TO_VERSION = "../../share/lsmio/python/lsmiotool/VERSION"
"""


class _RecordingRunner:
    """Records rsync argv and mirrors the trees with shutil (no rsync dependency)."""

    def __init__(self, f_returncode: int = 0) -> None:
        self.m_calls: List[List[str]] = []
        self.m_returncode = f_returncode

    def __call__(self, f_argv: List[str]) -> Any:
        self.m_calls.append(list(f_argv))
        if self.m_returncode == 0:
            shutil.copytree(f_argv[-2], f_argv[-1], symlinks=True, dirs_exist_ok=True)
        return self.m_returncode


def _writeExecutable(f_path: str, f_text: str) -> None:
    os.makedirs(os.path.dirname(f_path), exist_ok=True)
    with open(f_path, "w", encoding="utf-8") as f_f:
        f_f.write(f_text)
    os.chmod(f_path, stat.S_IRWXU)


def _writeFile(f_path: str, f_text: str = "x\n") -> None:
    os.makedirs(os.path.dirname(f_path), exist_ok=True)
    with open(f_path, "w", encoding="utf-8") as f_f:
        f_f.write(f_text)


class RelocateTest(unittest.TestCase):
    """Tests relocateForSite source/installed layouts, gating, and failure handling."""

    def setUp(self) -> None:
        self.m_temp = os.path.realpath(tempfile.mkdtemp(prefix="lsmiotool-reloc-"))
        self.m_home = os.path.join(self.m_temp, "home", "alice")
        self.m_work = os.path.join(self.m_temp, "work", "alice")
        os.makedirs(self.m_work)
        self.m_env = {
            "USER": "alice",
            "ARCHER2_WORK_ROOT": self.m_work,
            "BM_HOME_PREFIXES": os.path.join(self.m_temp, "home"),
        }
        self.m_archer2 = EnvironmentResolver.resolveProfile(
            "ARCHER2", f_user="alice", f_home=self.m_home
        )
        self.m_viking2 = EnvironmentResolver.resolveProfile(
            "VIKING2", f_user="alice", f_home=self.m_home
        )

        # Source checkout below the fake home
        self.m_repo = os.path.join(self.m_home, "src", "lsmio")
        self.m_pkg = os.path.join(self.m_repo, "tools", "lsmiotool")
        self.m_src_worker = os.path.join(self.m_pkg, "lsmiotool-worker")
        _writeExecutable(self.m_src_worker, "#!/usr/bin/env python3\n")
        _writeFile(os.path.join(self.m_pkg, "__init__.py"))
        _writeFile(os.path.join(self.m_pkg, "lib", "__init__.py"))
        _writeFile(os.path.join(self.m_pkg, "VERSION"), "0.3.0\n")
        _writeFile(os.path.join(self.m_pkg, "run.log"))
        self.m_assets = os.path.join(self.m_pkg, "share", "lmp-reaxff")
        _writeFile(os.path.join(self.m_assets, "in.reaxc"))

    def tearDown(self) -> None:
        shutil.rmtree(self.m_temp, ignore_errors=True)

    def testHomePrefixesAndRsyncArgv(self) -> None:
        """/home is always a prefix (string match like bmtool's /home*); BM_HOME_PREFIXES adds more."""
        self.assertEqual(homePrefixes({}), ("/home",))
        self.assertEqual(
            homePrefixes({"BM_HOME_PREFIXES": "/a::/b"}), ("/home", "/a", "/b")
        )
        self.assertTrue(isUnderHomePrefix("/home2/u/x", {}))
        self.assertTrue(isUnderHomePrefix("/a/x", {"BM_HOME_PREFIXES": "/a"}))
        self.assertFalse(isUnderHomePrefix("/work/e281/x", {}))
        self.assertEqual(
            buildRsyncArgv("/home/u/tools/lsmiotool", "/work/u/tools/lsmiotool/"),
            [
                "rsync",
                "-a",
                "--delete",
                "--exclude=*.log",
                "--exclude=*.err",
                "/home/u/tools/lsmiotool/",
                "/work/u/tools/lsmiotool/",
            ],
        )
        with self.assertRaises(RelocationError):
            buildRsyncArgv("relative", "/work")

    def testNonArcher2OrNonHomeWorkerIsUnchanged(self) -> None:
        """Only ARCHER2 workers under a home prefix relocate; nothing runs otherwise."""
        f_runner = _RecordingRunner()
        self.assertEqual(
            relocateForSite(self.m_viking2, self.m_src_worker, self.m_env, f_runner),
            self.m_src_worker,
        )
        f_work_worker = os.path.join(
            self.m_work, "tools", "lsmiotool", "lsmiotool-worker"
        )
        self.assertEqual(
            relocateForSite(self.m_archer2, f_work_worker, self.m_env, f_runner),
            f_work_worker,
        )
        f_no_prefix_env = {"USER": "alice", "ARCHER2_WORK_ROOT": self.m_work}
        self.assertEqual(
            relocateForSite(
                self.m_archer2, self.m_src_worker, f_no_prefix_env, f_runner
            ),
            self.m_src_worker,
        )
        self.assertEqual(f_runner.m_calls, [])

    def testSourceLayoutRelocatesPackageAndAssets(self) -> None:
        """Source worker mirrors tools/lsmiotool, its share/lmp-reaxff assets included, under <work>/tools."""
        f_runner = _RecordingRunner()
        f_new = relocateForSite(self.m_archer2, self.m_src_worker, self.m_env, f_runner)

        f_tools = os.path.join(self.m_work, "tools")
        self.assertEqual(f_new, os.path.join(f_tools, "lsmiotool", "lsmiotool-worker"))
        self.assertEqual(
            f_runner.m_calls,
            [
                buildRsyncArgv(self.m_pkg, os.path.join(f_tools, "lsmiotool")),
            ],
        )
        self.assertTrue(os.access(f_new, os.X_OK))
        # The relocated worker resolves the same relative layout via ResourceLocator
        f_layout = ResourceLocator.forSource(f_new)
        self.assertTrue(os.path.isfile(os.path.join(f_layout.asset_root, "in.reaxc")))
        self.assertTrue(os.path.isfile(os.path.join(f_layout.package_root, "VERSION")))

        # Site name strings are accepted as well
        self.assertEqual(
            relocateForSite(
                "archer2", self.m_src_worker, self.m_env, _RecordingRunner()
            ),
            f_new,
        )

    def testCirrusRelocatesToItsOwnWorkRoot(self) -> None:
        """CIRRUS relocates under CIRRUS_WORK_ROOT/tools; ARCHER2_WORK_ROOT is not used."""
        f_cirrus_work = os.path.join(self.m_temp, "epccfs", "alice")
        os.makedirs(f_cirrus_work)
        f_env = dict(self.m_env, CIRRUS_WORK_ROOT=f_cirrus_work)
        f_cirrus = EnvironmentResolver.resolveProfile(
            "CIRRUS", f_user="alice", f_home=self.m_home
        )
        f_runner = _RecordingRunner()
        f_new = relocateForSite(f_cirrus, self.m_src_worker, f_env, f_runner)
        f_tools = os.path.join(f_cirrus_work, "tools")
        self.assertEqual(f_new, os.path.join(f_tools, "lsmiotool", "lsmiotool-worker"))
        self.assertEqual(
            f_runner.m_calls,
            [buildRsyncArgv(self.m_pkg, os.path.join(f_tools, "lsmiotool"))],
        )
        self.assertTrue(os.access(f_new, os.X_OK))

        # A work root under a home prefix names the CIRRUS variable
        f_bad_env = dict(f_env, CIRRUS_WORK_ROOT=os.path.join(self.m_temp, "home", "w"))
        with self.assertRaises(RelocationError) as f_ctx:
            relocateForSite("cirrus", self.m_src_worker, f_bad_env, _RecordingRunner())
        self.assertIn("set CIRRUS_WORK_ROOT", str(f_ctx.exception))
        self.assertIn("/epccfs/e281/e281", str(f_ctx.exception))

    def _makeSymlinkedHome(self) -> str:
        """Cirrus layout: <tmp>/symhome -> <tmp>/site-home/home; return the resolved home."""
        f_real_home = os.path.join(self.m_temp, "site-home", "home")
        os.makedirs(f_real_home)
        os.symlink(f_real_home, os.path.join(self.m_temp, "symhome"))
        return f_real_home

    def testHomePrefixMatchesThroughItsRealPath(self) -> None:
        """A symlinked home prefix matches literally and through its resolved real path."""
        f_real_home = self._makeSymlinkedHome()
        f_sym = os.path.join(self.m_temp, "symhome")
        f_env = {"BM_HOME_PREFIXES": f_sym}
        self.assertTrue(isUnderHomePrefix(os.path.join(f_real_home, "u", "x"), f_env))
        self.assertTrue(isUnderHomePrefix(os.path.join(f_sym, "u", "x"), f_env))
        self.assertFalse(
            isUnderHomePrefix(
                os.path.join(self.m_temp, "site-home", "other", "x"), f_env
            )
        )

        # A missing prefix resolves to itself and matches as before
        f_nope = os.path.join(self.m_temp, "nope")
        f_nope_env = {"BM_HOME_PREFIXES": f_nope}
        self.assertTrue(isUnderHomePrefix(os.path.join(f_nope, "x"), f_nope_env))
        self.assertFalse(isUnderHomePrefix("/work/x", f_nope_env))

        # A trailing slash is preserved on the resolved real path so siblings do not match
        f_slash_env = {"BM_HOME_PREFIXES": f_sym + "/"}
        self.assertTrue(isUnderHomePrefix(os.path.join(f_sym, "u", "x"), f_slash_env))
        self.assertTrue(
            isUnderHomePrefix(os.path.join(f_real_home, "u", "x"), f_slash_env)
        )
        self.assertFalse(isUnderHomePrefix(f_sym + "_work/x", f_slash_env))
        self.assertFalse(isUnderHomePrefix(f_real_home + "_work/x", f_slash_env))
        f_real_slash_env = {"BM_HOME_PREFIXES": f_real_home + "/"}
        self.assertFalse(isUnderHomePrefix(f_real_home + "_work/x", f_real_slash_env))

    def testCirrusSymlinkedHomeRelocates(self) -> None:
        """A worker under the resolved path of a symlinked home prefix relocates (Cirrus /home)."""
        f_real_home = self._makeSymlinkedHome()
        f_pkg = os.path.join(f_real_home, "alice", "src", "lsmio", "tools", "lsmiotool")
        f_worker = os.path.join(f_pkg, "lsmiotool-worker")
        _writeExecutable(f_worker, "#!/usr/bin/env python3\n")
        _writeFile(os.path.join(f_pkg, "__init__.py"))
        _writeFile(os.path.join(f_pkg, "lib", "__init__.py"))
        _writeFile(os.path.join(f_pkg, "VERSION"), "0.3.0\n")
        _writeFile(os.path.join(f_pkg, "share", "lmp-reaxff", "in.reaxc"))

        f_cirrus_work = os.path.join(self.m_temp, "epccfs", "alice")
        os.makedirs(f_cirrus_work)
        f_env = {
            "USER": "alice",
            "CIRRUS_WORK_ROOT": f_cirrus_work,
            "BM_HOME_PREFIXES": os.path.join(self.m_temp, "symhome"),
        }
        f_cirrus = EnvironmentResolver.resolveProfile(
            "CIRRUS", f_user="alice", f_home=os.path.join(f_real_home, "alice")
        )
        f_runner = _RecordingRunner()
        f_new = relocateForSite(f_cirrus, f_worker, f_env, f_runner)

        f_dest = os.path.join(f_cirrus_work, "tools", "lsmiotool")
        self.assertEqual(f_new, os.path.join(f_dest, "lsmiotool-worker"))
        self.assertEqual(f_runner.m_calls, [buildRsyncArgv(f_pkg, f_dest)])
        self.assertTrue(os.access(f_new, os.X_OK))

        # A work root under the resolved home is refused through the symlinked prefix
        f_bad_env = dict(f_env, CIRRUS_WORK_ROOT=os.path.join(f_real_home, "w"))
        with self.assertRaises(RelocationError) as f_ctx:
            relocateForSite(f_cirrus, f_worker, f_bad_env, _RecordingRunner())
        self.assertIn("set CIRRUS_WORK_ROOT", str(f_ctx.exception))

    @unittest.skipIf(shutil.which("rsync") is None, "rsync not available")
    def testSourceLayoutWithRealRsyncDeletesStaleAndExcludesLogs(self) -> None:
        """Default runner: rsync --delete removes stale files and skips *.log/*.err like bmtool."""
        f_stale = os.path.join(self.m_work, "tools", "lsmiotool", "stale.txt")
        _writeFile(f_stale)
        f_new = relocateForSite(self.m_archer2, self.m_src_worker, self.m_env)
        f_dest = os.path.dirname(f_new)
        self.assertTrue(os.access(f_new, os.X_OK))
        self.assertFalse(os.path.exists(f_stale))
        self.assertFalse(os.path.exists(os.path.join(f_dest, "run.log")))
        self.assertTrue(os.path.isfile(os.path.join(f_dest, "lib", "__init__.py")))

    def testInstalledLayoutPreservesRelativeLinks(self) -> None:
        """Installed worker mirrors libexec/lsmio and share/lsmio/* below <work>/tools/lsmiotool."""
        f_prefix = os.path.join(self.m_home, "usr")
        f_worker = os.path.join(f_prefix, "libexec", "lsmio", "lsmiotool-worker")
        _writeExecutable(f_worker, _INSTALLED_WORKER)
        f_share = os.path.join(f_prefix, "share", "lsmio")
        _writeFile(os.path.join(f_share, "python", "lsmiotool", "VERSION"), "0.3.0\n")
        _writeFile(os.path.join(f_share, "etc", "environments.json"), "{}\n")
        _writeFile(os.path.join(f_share, "lmp-reaxff", "in.reaxc"))
        _writeFile(os.path.join(f_share, "epocpp", "two_stream.deck.in"))

        f_runner = _RecordingRunner()
        f_new = relocateForSite(self.m_archer2, f_worker, self.m_env, f_runner)

        f_dest = os.path.join(self.m_work, "tools", "lsmiotool")
        self.assertEqual(
            f_new, os.path.join(f_dest, "libexec", "lsmio", "lsmiotool-worker")
        )
        f_sources = sorted(f_call[-2] for f_call in f_runner.m_calls)
        self.assertEqual(
            f_sources,
            sorted(
                [
                    os.path.join(f_prefix, "libexec", "lsmio") + "/",
                    os.path.join(f_share, "python") + "/",
                    os.path.join(f_share, "etc") + "/",
                    os.path.join(f_share, "lmp-reaxff") + "/",
                    os.path.join(f_share, "epocpp") + "/",
                ]
            ),
        )
        f_anchor = os.path.dirname(f_new)
        for f_rel in (
            "../../share/lsmio/python/lsmiotool/VERSION",
            "../../share/lsmio/etc/environments.json",
            "../../share/lsmio/lmp-reaxff/in.reaxc",
            "../../share/lsmio/epocpp/two_stream.deck.in",
        ):
            self.assertTrue(
                os.path.isfile(os.path.normpath(os.path.join(f_anchor, f_rel)))
            )

    def testPlanSkipsMissingAssets(self) -> None:
        """Without its assets the source package is still the only mirrored directory."""
        shutil.rmtree(self.m_assets)
        f_pairs, f_new = planRelocation(
            self.m_src_worker, os.path.join(self.m_work, "tools")
        )
        self.assertEqual(
            f_pairs, [(self.m_pkg, os.path.join(self.m_work, "tools", "lsmiotool"))]
        )
        self.assertEqual(
            f_new,
            os.path.join(self.m_work, "tools", "lsmiotool", "lsmiotool-worker"),
        )

    def testFailuresRaiseRelocationError(self) -> None:
        """A failing rsync, a missing relocated worker, or a work root under /home fail closed."""
        with self.assertRaises(RelocationError):
            relocateForSite(
                self.m_archer2, self.m_src_worker, self.m_env, _RecordingRunner(23)
            )
        with self.assertRaises(RelocationError):
            relocateForSite(
                self.m_archer2, self.m_src_worker, self.m_env, lambda f_argv: 0
            )
        f_env = dict(self.m_env)
        f_env["ARCHER2_WORK_ROOT"] = os.path.join(self.m_temp, "home", "alice", "w")
        f_runner = _RecordingRunner()
        with self.assertRaises(RelocationError):
            relocateForSite(self.m_archer2, self.m_src_worker, f_env, f_runner)
        self.assertEqual(f_runner.m_calls, [])
        with self.assertRaises(RelocationError):
            relocateForSite(self.m_archer2, "relative/worker", self.m_env, f_runner)

    def testPathTokenAndSiteNameValidation(self) -> None:
        """Empty or control-character paths are refused; enum-like and unnamed profiles resolve."""
        with self.assertRaises(RelocationError) as f_ctx:
            buildRsyncArgv("  ", "/work")
        self.assertIn("must be a non-empty string", str(f_ctx.exception))
        with self.assertRaises(RelocationError) as f_ctx:
            buildRsyncArgv("/home/u\nx", "/work")
        self.assertIn("contains control characters", str(f_ctx.exception))

        # A profile whose name is an enum-like object with a `value` is matched by that value
        f_runner = _RecordingRunner()
        f_enum_profile = SimpleNamespace(name=SimpleNamespace(value=" archer2 "))
        self.assertEqual(
            relocateForSite(f_enum_profile, self.m_src_worker, self.m_env, f_runner),
            os.path.join(self.m_work, "tools", "lsmiotool", "lsmiotool-worker"),
        )
        self.assertEqual(len(f_runner.m_calls), 1)
        # A profile without a usable name is no relocation site
        self.assertEqual(
            relocateForSite(
                SimpleNamespace(name=None), self.m_src_worker, self.m_env, f_runner
            ),
            self.m_src_worker,
        )
        self.assertEqual(len(f_runner.m_calls), 1)

    def testPlanRelocationLayoutErrors(self) -> None:
        """Unreadable, misplaced, misnamed or rootless worker layouts raise RelocationError."""
        f_tools = os.path.join(self.m_work, "tools")
        f_cases = []

        # Worker file that cannot be read
        f_cases.append(
            (
                os.path.join(self.m_pkg, "missing-worker"),
                "Cannot read worker executable",
            )
        )
        # Source worker below its package root (tools/lsmiotool/lib/)
        f_nested = os.path.join(self.m_pkg, "lib", "lsmiotool-worker")
        _writeExecutable(f_nested, "#!/usr/bin/env python3\n")
        f_cases.append((f_nested, "is not at its package root"))
        # Source package directory not named lsmiotool
        f_misnamed = os.path.join(self.m_home, "pkg", "lsmiotool-worker")
        _writeExecutable(f_misnamed, "#!/usr/bin/env python3\n")
        f_cases.append((f_misnamed, "must be named 'lsmiotool'"))
        # Installed worker with an empty configured constant
        f_empty = os.path.join(
            self.m_home, "usr1", "libexec", "lsmio", "lsmiotool-worker"
        )
        _writeExecutable(f_empty, 'REL_LIBEXEC_TO_PYTHON = ""\n')
        f_cases.append((f_empty, "Cannot derive the worker layout"))
        # Installed worker whose python package shares no root but "/" with libexec
        f_rootless = os.path.join(
            self.m_home, "usr2", "libexec", "lsmio", "lsmiotool-worker"
        )
        f_depth = len([f_p for f_p in os.path.dirname(f_rootless).split(os.sep) if f_p])
        _writeExecutable(
            f_rootless,
            f'REL_LIBEXEC_TO_PYTHON = "{"../" * f_depth}lsmiotool-reloc-elsewhere"\n',
        )
        f_cases.append((f_rootless, "has no common install root"))

        for f_worker, f_message in f_cases:
            with self.subTest(f_worker=f_worker):
                with self.assertRaises(RelocationError) as f_ctx:
                    planRelocation(f_worker, f_tools)
                self.assertIn(f_message, str(f_ctx.exception))

    def testInstalledAssetsInsidePackageAreNotMirroredTwice(self) -> None:
        """An asset directory below the mirrored python package adds no rsync pair of its own."""
        f_prefix = os.path.join(self.m_home, "usr")
        f_worker = os.path.join(f_prefix, "libexec", "lsmio", "lsmiotool-worker")
        _writeExecutable(
            f_worker,
            'REL_LIBEXEC_TO_PYTHON = "../../share/lsmio/python"\n'
            'REL_LIBEXEC_TO_ASSETS = "../../share/lsmio/python/assets"\n',
        )
        f_python = os.path.join(f_prefix, "share", "lsmio", "python")
        _writeFile(os.path.join(f_python, "assets", "in.reaxc"))

        f_dest = os.path.join(self.m_work, "tools", "lsmiotool")
        f_pairs, f_new = planRelocation(f_worker, os.path.join(self.m_work, "tools"))
        self.assertEqual(
            f_pairs,
            [
                (
                    os.path.join(f_prefix, "libexec", "lsmio"),
                    os.path.join(f_dest, "libexec", "lsmio"),
                ),
                (f_python, os.path.join(f_dest, "share", "lsmio", "python")),
            ],
        )
        self.assertEqual(
            f_new, os.path.join(f_dest, "libexec", "lsmio", "lsmiotool-worker")
        )

    def testWorkRootAndSyncFailuresRaiseRelocationError(self) -> None:
        """An invalid work root, an uncreatable target or a runner OSError fail closed."""
        f_bad_root_env = dict(self.m_env, ARCHER2_WORK_ROOT="relative/work")
        with self.assertRaises(RelocationError) as f_ctx:
            relocateForSite(
                self.m_archer2, self.m_src_worker, f_bad_root_env, _RecordingRunner()
            )
        self.assertIn("must be an absolute path", str(f_ctx.exception))

        f_file_root = os.path.join(self.m_temp, "work-file")
        _writeFile(f_file_root)
        f_file_env = dict(self.m_env, ARCHER2_WORK_ROOT=f_file_root)
        f_runner = _RecordingRunner()
        with self.assertRaises(RelocationError) as f_ctx:
            relocateForSite(self.m_archer2, self.m_src_worker, f_file_env, f_runner)
        self.assertIn("Cannot create relocation directory", str(f_ctx.exception))
        self.assertEqual(f_runner.m_calls, [])

        def _failingRunner(f_argv: List[str]) -> Any:
            raise OSError("rsync: not found")

        with self.assertRaises(RelocationError) as f_ctx:
            relocateForSite(
                self.m_archer2, self.m_src_worker, self.m_env, _failingRunner
            )
        self.assertIn("Cannot run 'rsync", str(f_ctx.exception))
        self.assertIn("rsync: not found", str(f_ctx.exception))


if __name__ == "__main__":
    unittest.main()
