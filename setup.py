#!/usr/bin/env python
"""Package the Django app with the terminal assets prepared by Yarn."""

import json
from pathlib import Path

from setuptools import find_packages, setup
from setuptools.command.build_py import build_py
from setuptools.command.sdist import sdist
from setuptools.errors import SetupError

from openwisp_webshell import get_version


def check_assets():
    """Allow Node-free sdist builds, but never silently omit terminal assets."""
    assets = json.loads(Path("package.json").read_text())["staticAssets"]
    vendor = Path("openwisp_webshell/static/webshell/vendor")
    for destination, source in assets.items():
        prepared = vendor / destination
        installed = Path("node_modules") / source
        if not prepared.is_file() or (
            installed.is_file() and prepared.read_bytes() != installed.read_bytes()
        ):
            raise SetupError(
                f"Missing or stale terminal asset: {prepared}. "
                "Run yarn install --frozen-lockfile and yarn prepare-assets first."
            )


class BuildPy(build_py):
    def run(self):
        # Editable installs use staticfiles to read node_modules, not staged copies.
        if not self.editable_mode:
            check_assets()
        super().run()


class Sdist(sdist):
    def run(self):
        check_assets()
        super().run()


setup(
    name="openwisp-webshell",
    version=get_version(),
    license="GPL-3.0-only",
    author="OpenWISP",
    author_email="support@openwisp.io",
    description="Web shell module for OpenWISP",
    long_description=open("README.rst").read(),
    url="https://openwisp.org/",
    download_url="https://github.com/openwisp/openwisp-webshell/releases",
    project_urls={
        "Source": "https://github.com/openwisp/openwisp-webshell",
        "Issues": "https://github.com/openwisp/openwisp-webshell/issues",
    },
    platforms=["Platform Independent"],
    keywords=["django", "networking", "openwisp", "webshell"],
    packages=find_packages(exclude=["tests*", "docs*"]),
    include_package_data=True,
    cmdclass={"build_py": BuildPy, "sdist": Sdist},
    zip_safe=False,
    python_requires=">=3.11",
    install_requires=[
        "openwisp-controller @ https://github.com/openwisp/openwisp-controller/archive/refs/heads/1.4.tar.gz",
        "channels>=4,<5",
        "asyncssh>=2.22,<3",
    ],
    classifiers=[
        "Development Status :: 2 - Pre-Alpha",
        "Environment :: Web Environment",
        "Topic :: Internet :: WWW/HTTP",
        "Topic :: System :: Networking",
        "Intended Audience :: Developers",
        "License :: OSI Approved :: GNU General Public License v3 (GPLv3)",
        "Operating System :: OS Independent",
        "Framework :: Django",
        "Framework :: Django :: 5.2",
        "Framework :: Django :: 6.0",
        "Framework :: Django :: 6.1",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
    ],
)
