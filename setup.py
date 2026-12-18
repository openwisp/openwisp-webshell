#!/usr/bin/env python
"""Package the Django app with its committed terminal assets."""

from setuptools import find_packages, setup

from openwisp_webshell import get_version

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
