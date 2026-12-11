"""Verify distributions contain the assets prepared for the current release."""

import io
import json
import os
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import unittest
from pathlib import Path
from zipfile import ZipFile


class PackageAssetsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.package = self.root / "openwisp_webshell"
        self.package.mkdir()
        for name in (
            "setup.py",
            "MANIFEST.in",
            "README.rst",
            "LICENSE",
            "CHANGES.rst",
            "package.json",
            "yarn.lock",
            "scripts/prepare-assets.cjs",
            "openwisp_webshell/__init__.py",
        ):
            destination = self.root / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(name, destination)

    def _prepare_fixture_assets(self, assets, *, overrides=None):
        overrides = overrides or {}
        for source in assets.values():
            installed = self.root / "node_modules" / source
            installed.parent.mkdir(parents=True, exist_ok=True)
            installed.write_text(
                overrides.get(source, f"installed dependency: {source}")
            )
        result = subprocess.run(
            ["node", "scripts/prepare-assets.cjs"],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @staticmethod
    def _build_checker_archives(root, *, source_overrides=None, wheel_overrides=None):
        vendor = Path("openwisp_webshell/static/webshell/vendor")
        assets = json.loads((root / "package.json").read_text())["staticAssets"]
        current = {name: f"current {name}".encode() for name in assets}
        for name, content in current.items():
            destination = root / vendor / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)

        dist = root / "dist"
        dist.mkdir()
        with tarfile.open(dist / "package.tar.gz", "w:gz") as source:
            for name, content in (current | (source_overrides or {})).items():
                info = tarfile.TarInfo(f"package-1.0/{vendor / name}")
                info.size = len(content)
                source.addfile(info, io.BytesIO(content))
        with ZipFile(dist / "package.whl", "w") as wheel:
            for name, content in (current | (wheel_overrides or {})).items():
                wheel.writestr(str(vendor / name), content)

    @staticmethod
    def _run_checker(root):
        check = (
            Path(__file__).resolve().parents[2]
            / "tests/package/check_package_assets.py"
        )
        previous = Path.cwd()
        try:
            os.chdir(root)
            runpy.run_path(str(check))
        finally:
            os.chdir(previous)

    def test_rejects_wheel_with_stale_terminal_library(self):
        self._build_checker_archives(
            self.root, wheel_overrides={"xterm/lib/xterm.js": b"stale"}
        )
        with self.assertRaisesRegex(SystemExit, "xterm.js"):
            self._run_checker(self.root)

    def test_checker_rejects_obsolete_vendor_files(self):
        obsolete = {"xterm/obsolete.js": b"obsolete"}

        def assert_rejected(**overrides):
            with tempfile.TemporaryDirectory(dir=self.root) as directory:
                root = Path(directory)
                shutil.copyfile(self.root / "package.json", root / "package.json")
                self._build_checker_archives(root, **overrides)
                with self.assertRaisesRegex(SystemExit, "vendor files differ"):
                    self._run_checker(root)

        with self.subTest("obsolete vendor file in source distribution"):
            assert_rejected(source_overrides=obsolete)
        with self.subTest("obsolete vendor file in wheel"):
            assert_rejected(wheel_overrides=obsolete)

    def test_checker_rejects_missing_or_duplicate_distributions(self):
        def run_checker(distribution_names):
            # Placeholder files are enough: the count check runs before
            # either archive is opened.
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                dist = root / "dist"
                dist.mkdir()
                for name in distribution_names:
                    (dist / name).touch()
                shutil.copyfile(self.root / "package.json", root / "package.json")
                with self.assertRaisesRegex(SystemExit, "exactly one"):
                    self._run_checker(root)

        with self.subTest("no source distribution"):
            run_checker(["package.whl"])
        with self.subTest("two source distributions"):
            run_checker(["one.tar.gz", "two.tar.gz", "package.whl"])
        with self.subTest("no wheel"):
            run_checker(["package.tar.gz"])
        with self.subTest("two wheels"):
            run_checker(["package.tar.gz", "one.whl", "two.whl"])

    def test_clean_checkout_refuses_distributions_without_assets(self):
        with self.subTest("source distribution reports missing dependencies"):
            result = subprocess.run(
                [sys.executable, "-m", "build", "--no-isolation", "--sdist"],
                cwd=self.root,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("yarn prepare-assets", result.stdout + result.stderr)

        with self.subTest("direct wheel reports missing dependencies"):
            result = subprocess.run(
                [sys.executable, "-m", "build", "--no-isolation", "--wheel"],
                cwd=self.root,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("yarn prepare-assets", result.stdout + result.stderr)

    def test_prepared_sdist_builds_discoverable_wheel_without_node_modules(self):
        # A partial package can import missing modules from an editable checkout.
        shutil.copytree(
            "openwisp_webshell",
            self.package,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(
                "tests", "vendor", "__pycache__", "*.pyc", "*.key", "*.pem", "*.crt"
            ),
        )
        # Distinct fixture bytes prove preparation and both builds use Yarn's files.
        assets = json.loads((self.root / "package.json").read_text())["staticAssets"]
        terminal_script = "// xterm fixture\n//# sourceMappingURL=xterm.js.map\n"
        self._prepare_fixture_assets(
            assets, overrides={"@xterm/xterm/lib/xterm.js": terminal_script}
        )
        # Earlier builds may have cached the development files in SOURCES.txt.
        previous_sources = self.root / "openwisp_webshell.egg-info/SOURCES.txt"
        previous_sources.parent.mkdir()
        previous_sources.write_text("scripts/prepare-assets.cjs\nyarn.lock\n")
        build = subprocess.run(
            [sys.executable, "-m", "build", "--no-isolation"],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
        check = (
            Path(__file__).resolve().parents[2]
            / "tests/package/check_package_assets.py"
        )
        inspection = subprocess.run(
            [sys.executable, str(check)],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            inspection.returncode, 0, inspection.stdout + inspection.stderr
        )
        wheel = next((self.root / "dist").glob("*.whl"))
        # Installing only the wheel catches accidental discovery from the checkout.
        installation = self.root / "installed"
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--no-deps",
                "--no-index",
                "--target",
                str(installation),
                str(wheel),
            ],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        discovery = subprocess.run(
            [
                sys.executable,
                "-c",
                textwrap.dedent("""
                    import os
                    import sys
                    from pathlib import Path

                    sys.path.insert(0, sys.argv[1])
                    sys.path.insert(1, sys.argv[2])
                    os.environ['TESTING'] = '1'
                    os.environ['DJANGO_SETTINGS_MODULE'] = 'openwisp2.settings'
                    import django
                    django.setup()
                    from django.contrib.staticfiles.finders import AppDirectoriesFinder
                    from django.core.management import call_command
                    from django.test import override_settings
                    import openwisp_webshell
                    import openwisp_webshell.admin
                    import openwisp_webshell.apps
                    import openwisp_webshell.permissions

                    installed = Path(sys.argv[1]).resolve()
                    assert Path(openwisp_webshell.__file__).is_relative_to(installed), (
                        'Package imported from checkout'
                    )
                    assert Path(openwisp_webshell.apps.__file__).is_relative_to(installed), (
                        'App config imported from checkout'
                    )
                    assert Path(openwisp_webshell.admin.__file__).is_relative_to(installed), (
                        'Admin imported from checkout'
                    )
                    assert Path(openwisp_webshell.permissions.__file__).is_relative_to(installed), (
                        'Permissions imported from checkout'
                    )

                    asset = AppDirectoriesFinder().find(
                        'webshell/vendor/xterm/lib/xterm.js'
                    )
                    assert asset, 'Installed wheel is missing the terminal library'
                    assert Path(asset).is_relative_to(installed), 'Asset found outside the installed wheel'
                    assert Path(asset).read_text() == sys.argv[3], (
                        'Installed wheel contains stale terminal bytes'
                    )

                    # Check only vendor files; app CSS also references OpenWISP admin assets.
                    with override_settings(
                        STATICFILES_DIRS=[(
                            'webshell/vendor', installed / 'openwisp_webshell/static/webshell/vendor'
                        )],
                        STATICFILES_FINDERS=['django.contrib.staticfiles.finders.FileSystemFinder'],
                        STATIC_ROOT=Path.cwd() / 'collected',
                        STORAGES={
                            'staticfiles': {
                                'BACKEND': 'openwisp_utils.storage.CompressStaticFilesStorage',
                            },
                        },
                    ):
                        call_command('collectstatic', interactive=False, verbosity=0)
                    """),
                str(installation),
                str(Path(__file__).resolve().parents[2] / "tests"),
                terminal_script,
            ],
            cwd=self.root / "dist",
            capture_output=True,
            text=True,
        )
        self.assertEqual(discovery.returncode, 0, discovery.stdout + discovery.stderr)
        expected_webshell_assets = {
            "openwisp_webshell/static/webshell/css/changelist.css",
            "openwisp_webshell/static/webshell/css/terminal.css",
            "openwisp_webshell/static/webshell/js/changelist.js",
            "openwisp_webshell/static/webshell/js/terminal.js",
            "openwisp_webshell/static/webshell/images/icons/icon-terminal.svg",
            "openwisp_webshell/static/webshell/images/icons/search.svg",
            "openwisp_webshell/static/webshell/images/icons/settings.svg",
            "openwisp_webshell/static/webshell/images/icons/fullscreen.svg",
            "openwisp_webshell/static/webshell/images/icons/chevron-up.svg",
            "openwisp_webshell/static/webshell/images/icons/chevron-down.svg",
            "openwisp_webshell/static/webshell/images/icons/close.svg",
            "openwisp_webshell/static/webshell/images/icons/terminal-placeholder.svg",
        }
        with tarfile.open(next((self.root / "dist").glob("*.tar.gz"))) as archive:
            source_files = {
                name.split("/", 1)[1] for name in archive.getnames() if "/" in name
            }
            self.assertEqual(
                any(name.startswith("node_modules/") for name in source_files), False
            )
            self.assertNotIn("scripts/prepare-assets.cjs", source_files)
            self.assertNotIn("yarn.lock", source_files)
            self.assertIn("package.json", source_files)
            self.assertEqual(expected_webshell_assets - source_files, set())
        with ZipFile(wheel) as archive:
            wheel_files = archive.namelist()
            self.assertEqual(expected_webshell_assets - set(wheel_files), set())
            self.assertNotIn("scripts/prepare-assets.cjs", wheel_files)
            self.assertNotIn("yarn.lock", wheel_files)

    def test_editable_install_does_not_require_staged_assets(self):
        installation = self.root / "editable"
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--no-deps",
                "--no-index",
                "--no-build-isolation",
                "--target",
                str(installation),
                "--editable",
                str(self.root),
            ],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.package / "static/webshell/vendor").exists(), False)

    def test_build_rejects_assets_from_before_dependency_update(self):
        # Every asset exists, but the installed terminal now has different bytes.
        assets = json.loads((self.root / "package.json").read_text())["staticAssets"]
        for destination, source in assets.items():
            prepared = self.package / "static/webshell/vendor" / destination
            prepared.parent.mkdir(parents=True, exist_ok=True)
            prepared.write_text("previous release")
            installed = self.root / "node_modules" / source
            installed.parent.mkdir(parents=True, exist_ok=True)
            installed.write_text("updated dependency")
        result = subprocess.run(
            [sys.executable, "-m", "build", "--no-isolation", "--wheel"],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("yarn prepare-assets", result.stdout + result.stderr)

    def test_asset_preparation_copies_each_library_and_license(self):
        assets = json.loads((self.root / "package.json").read_text())["staticAssets"]
        self._prepare_fixture_assets(assets)
        for destination, source in assets.items():
            prepared = self.package / "static/webshell/vendor" / destination
            self.assertEqual(
                prepared.read_bytes(),
                (self.root / "node_modules" / source).read_bytes(),
            )
