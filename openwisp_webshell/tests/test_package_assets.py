"""Check Node-free packaging and guard the automated terminal asset refresh."""

import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
VENDOR = Path("openwisp_webshell/static/webshell/vendor")
TERMINAL = VENDOR / "xterm/lib/xterm.js"


class PackageAssetsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def _run(self, *command, env=None):
        result = subprocess.run(
            command, cwd=self.root, env=env, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def _copy_source(self):
        for name in ("setup.py", "MANIFEST.in", "README.rst", "LICENSE", "CHANGES.rst"):
            shutil.copyfile(ROOT / name, self.root / name)
        shutil.copytree(
            ROOT / "openwisp_webshell",
            self.root / "openwisp_webshell",
            ignore=shutil.ignore_patterns(
                "tests", "__pycache__", "*.pyc", "*.key", "*.pem", "*.crt"
            ),
        )

    def _build(self, *options):
        self._run(
            sys.executable,
            "-m",
            "build",
            "--no-isolation",
            *options,
            env={**os.environ, "PATH": str(self.root / "no-node")},
        )
        return next((self.root / "dist").glob("*.whl"))

    def test_source_distribution_rebuilds_wheel_with_committed_assets(self):
        self._copy_source()
        wheel = self._build()
        # The checker needs the manifest, but the source distribution does not.
        shutil.copyfile(ROOT / "package.json", self.root / "package.json")
        self._run(sys.executable, str(ROOT / "tests/package/check_package_assets.py"))
        with ZipFile(wheel) as archive:
            self.assertNotIn("package.json", archive.namelist())

    def test_direct_wheel_uses_committed_assets_not_local_dependencies(self):
        self._copy_source()
        installed = self.root / "node_modules/@xterm/xterm/lib/xterm.js"
        installed.parent.mkdir(parents=True)
        installed.write_bytes(b"not the version committed by the project")
        with ZipFile(self._build("--wheel")) as wheel:
            self.assertEqual(
                wheel.read(TERMINAL.as_posix()), (ROOT / TERMINAL).read_bytes()
            )

    def test_asset_check_rejects_stale_missing_and_extra_files_without_writing(self):
        shutil.copyfile(ROOT / "package.json", self.root / "package.json")
        script = self.root / "scripts/prepare-assets.cjs"
        script.parent.mkdir()
        shutil.copyfile(ROOT / "scripts/prepare-assets.cjs", script)
        assets = json.loads((ROOT / "package.json").read_text())["staticAssets"]
        for destination, source in assets.items():
            dependency = self.root / "node_modules" / source
            dependency.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / VENDOR / destination, dependency)
        self._run("node", str(script))
        self._run("node", str(script), "--check")

        original_assets = {
            destination: (self.root / VENDOR / destination).read_bytes()
            for destination in assets
        }
        first_destination, first_source = next(iter(assets.items()))
        first_dependency = self.root / "node_modules" / first_source
        updated_bytes = b"updated terminal library"
        first_dependency.write_bytes(updated_bytes)
        last_dependency = self.root / "node_modules" / list(assets.values())[-1]
        dependency_bytes = last_dependency.read_bytes()
        last_dependency.unlink()
        result = subprocess.run(
            ["node", str(script)],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(last_dependency.name), result.stderr)
        for destination, original_bytes in original_assets.items():
            self.assertEqual(
                (self.root / VENDOR / destination).read_bytes(), original_bytes
            )
        self.assertEqual(list((self.root / VENDOR.parent).glob("vendor-*")), [])
        last_dependency.write_bytes(dependency_bytes)
        self._run("node", str(script))
        self.assertEqual(
            (self.root / VENDOR / first_destination).read_bytes(), updated_bytes
        )
        self._run("node", str(script), "--check")

        terminal = self.root / TERMINAL
        terminal.write_bytes(b"stale")
        missing = self.root / VENDOR / "xterm/css/xterm.css"
        missing.unlink()
        obsolete = terminal.with_name("obsolete.js")
        obsolete.write_bytes(b"obsolete")

        result = subprocess.run(
            ["node", str(script), "--check"],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(str(TERMINAL), result.stderr)
        self.assertIn("xterm/css/xterm.css", result.stderr)
        self.assertIn("obsolete.js", result.stderr)
        self.assertEqual(terminal.read_bytes(), b"stale")
        self.assertEqual(missing.exists(), False)
        self.assertEqual(obsolete.read_bytes(), b"obsolete")

        self._run("node", str(script))
        self.assertEqual(obsolete.exists(), False)
        self._run("node", str(script), "--check")

    def test_refresh_accepts_only_registry_version_updates(self):
        validate = runpy.run_path(str(ROOT / "scripts/refresh-vendor-assets.py"))[
            "dependency_update"
        ]
        proposed = json.loads((ROOT / "package.json").read_text())
        dependencies = {**proposed["dependencies"], "@xterm/xterm": "0.0.0"}
        manifest = {**proposed, "dependencies": dependencies}
        lockfile = (ROOT / "yarn.lock").read_text()
        self.assertEqual(
            validate(manifest, proposed, lockfile), proposed["dependencies"]
        )

        with self.subTest("dependency resolves to another host"):
            redirected = lockfile.replace("registry.npmjs.org", "example.org")
            with self.assertRaisesRegex(SystemExit, "Unexpected registry"):
                validate(manifest, proposed, redirected)

        with self.subTest("extra lock entry follows a comment"):
            extra_entry = '# Unexpected addition\n"other@1.0.0":\n  version "1.0.0"'
            with self.assertRaisesRegex(SystemExit, "one Yarn lock entry per"):
                validate(manifest, proposed, f"{lockfile}\n{extra_entry}\n")

        with self.subTest("update changes project scripts"):
            modified = {**proposed, "scripts": {"postinstall": "node other.cjs"}}
            with self.assertRaisesRegex(SystemExit, "only version changes"):
                validate(manifest, modified, lockfile)

    def test_refresh_commit_targets_only_listed_assets_and_verified_head(self):
        request = runpy.run_path(str(ROOT / "scripts/refresh-vendor-assets.py"))[
            "commit_request"
        ]
        terminal = self.root / TERMINAL
        terminal.parent.mkdir(parents=True)
        terminal.write_bytes(b"updated")
        head = "a" * 40
        target = ("openwisp/openwisp-webshell", "dependabot/npm", head)
        commit_input = request(self.root, *target)["variables"]["input"]
        self.assertEqual(commit_input["expectedHeadOid"], head)
        self.assertEqual(
            commit_input["fileChanges"]["additions"],
            [{"path": TERMINAL.as_posix(), "contents": "dXBkYXRlZA=="}],
        )
        terminal.with_name("obsolete.js").write_bytes(b"unexpected")
        with self.assertRaisesRegex(SystemExit, "Unexpected artifact entry"):
            request(self.root, *target)

    def test_archive_checker_rejects_stale_extra_and_invalid_distribution_counts(self):
        self._copy_source()
        wheel = self._build()
        original_wheel = wheel.read_bytes()
        shutil.copyfile(ROOT / "package.json", self.root / "package.json")

        def assert_rejected(message):
            result = subprocess.run(
                [sys.executable, str(ROOT / "tests/package/check_package_assets.py")],
                cwd=self.root,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)

        with self.subTest("stale wheel bytes"):
            stale_wheel = wheel.with_name("stale.whl")
            with ZipFile(wheel) as original, ZipFile(stale_wheel, "w") as replacement:
                for info in original.infolist():
                    contents = original.read(info)
                    if info.filename == TERMINAL.as_posix():
                        contents = b"stale"
                    replacement.writestr(info, contents)
            stale_wheel.replace(wheel)
            assert_rejected("has stale")

        with self.subTest("obsolete wheel file"):
            wheel.write_bytes(original_wheel)
            with ZipFile(wheel, "a") as archive:
                archive.writestr((VENDOR / "obsolete.js").as_posix(), b"obsolete")
            assert_rejected("vendor files differ from package.json")

        with self.subTest("duplicate wheels"):
            wheel.write_bytes(original_wheel)
            duplicate = wheel.with_name("duplicate.whl")
            duplicate.write_bytes(original_wheel)
            try:
                assert_rejected("Expected exactly one *.whl in dist/, found 2")
            finally:
                duplicate.unlink()

        with self.subTest("missing wheel"):
            wheel.unlink()
            assert_rejected("Expected exactly one *.whl in dist/, found 0")
