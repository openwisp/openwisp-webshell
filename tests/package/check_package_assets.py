"""Check that Python distributions contain the terminal assets and licenses."""

import json
from pathlib import Path
from tarfile import open as open_tar
from zipfile import ZipFile

assets = json.loads(Path("package.json").read_text())["staticAssets"]
distributions = Path("dist")


def single_distribution(pattern):
    matches = sorted(distributions.glob(pattern))
    if len(matches) != 1:
        raise SystemExit(
            f"Expected exactly one {pattern} in dist/, found {len(matches)}. "
            "Remove old distributions before checking a new build."
        )
    return matches[0]


sdist = single_distribution("*.tar.gz")
wheel = single_distribution("*.whl")
vendor_prefix = "openwisp_webshell/static/webshell/vendor/"
expected_vendor_files = {f"{vendor_prefix}{asset}" for asset in assets}


def vendor_files(names):
    # Archive names may carry a top-level directory (or "./") prefix.
    files = set()
    for name in names:
        index = name.find(vendor_prefix)
        if index >= 0 and not name.endswith("/"):
            files.add(name[index:])
    return files


with open_tar(sdist) as archive:
    with ZipFile(wheel) as wheel_archive:
        source_files = set(archive.getnames())
        wheel_files = set(wheel_archive.namelist())
        # Preparation copies files but never removes them, so a manifest
        # entry removed after an earlier build would leave an obsolete
        # vendor file in the next distribution. Reject extras too.
        # Tar entries for directories have no trailing slash, so filter
        # to regular files when comparing the vendor file sets.
        source_vendor = vendor_files(
            member.name for member in archive.getmembers() if member.isfile()
        )
        wheel_vendor = vendor_files(
            info.filename for info in wheel_archive.infolist() if not info.is_dir()
        )
        if source_vendor != expected_vendor_files:
            raise SystemExit(f"{sdist} vendor files differ from package.json")
        if wheel_vendor != expected_vendor_files:
            raise SystemExit(f"{wheel} vendor files differ from package.json")
        for asset in assets:
            relative_path = f"openwisp_webshell/static/webshell/vendor/{asset}"
            source_path = next(
                (name for name in source_files if name.endswith(f"/{relative_path}")),
                None,
            )
            if source_path is None:
                raise SystemExit(f"{sdist} is missing {relative_path}")
            if relative_path not in wheel_files:
                raise SystemExit(f"{wheel} is missing {relative_path}")
            expected = Path(relative_path).read_bytes()
            with archive.extractfile(source_path) as source_file:
                if source_file.read() != expected:
                    raise SystemExit(f"{sdist} has stale {relative_path}")
            if wheel_archive.read(relative_path) != expected:
                raise SystemExit(f"{wheel} has stale {relative_path}")
