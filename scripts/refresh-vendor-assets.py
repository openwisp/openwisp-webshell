"""Prepare a vendor-only update from a Dependabot npm pull request."""

import argparse
import base64
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

VENDOR = Path("openwisp_webshell/static/webshell/vendor")


def git_blob(head, path):
    return subprocess.check_output(["git", "show", f"{head}:{path}"])


def dependency_update(manifest, proposed, lockfile):
    """Accept only exact version bumps with integrity-pinned registry tarballs."""
    dependencies = proposed["dependencies"]
    if (
        proposed != {**manifest, "dependencies": dependencies}
        or dependencies.keys() != manifest["dependencies"].keys()
        or dependencies == manifest["dependencies"]
    ):
        raise SystemExit("Expected only version changes to the terminal dependencies.")

    # These packages have no transitive dependencies. Reject other lock entries
    # rather than letting an unreviewed update fetch from a different source.
    contents = "\n".join(
        line for line in lockfile.splitlines() if not line.startswith("#")
    )
    entries = re.split(r"\n(?:[ \t]*\n)+", contents.strip())
    if len(entries) != len(dependencies):
        raise SystemExit("Expected one Yarn lock entry per terminal dependency.")
    for name, version in dependencies.items():
        if not re.fullmatch(r"\d+\.\d+\.\d+", version):
            raise SystemExit(f"Expected an exact release version for {name}.")
        selector = re.escape(f"{name}@{version}")
        version = re.escape(version)
        url_path = re.escape(f"{name}/-/{name.rsplit('/', 1)[-1]}")
        entry_pattern = (
            rf'"{selector}":\n  version "{version}"\n'
            rf'  resolved "https://registry\.(?:npmjs\.org|yarnpkg\.com)/'
            rf'{url_path}-{version}\.tgz(?:#[0-9a-f]{{40}})?"\n'
            r"  integrity sha512-[A-Za-z0-9+/]{86}=="
        )
        if not any(re.fullmatch(entry_pattern, entry) for entry in entries):
            raise SystemExit(f"Unexpected registry or lock entry for {name}.")
    return dependencies


def generate(head, output):
    manifest = json.loads(Path("package.json").read_bytes())
    proposed = json.loads(git_blob(head, "package.json"))
    lockfile = git_blob(head, "yarn.lock").decode()
    manifest["dependencies"] = dependency_update(manifest, proposed, lockfile)

    # Yarn only sees the two validated inputs and the trusted copy script, not
    # config files or scripts from the PR checkout.
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "scripts").mkdir()
        shutil.copyfile(
            "scripts/prepare-assets.cjs", root / "scripts/prepare-assets.cjs"
        )
        (root / "package.json").write_text(json.dumps(manifest))
        (root / "yarn.lock").write_text(lockfile)
        subprocess.run(
            [
                "yarn",
                "install",
                "--frozen-lockfile",
                "--ignore-scripts",
                "--non-interactive",
            ],
            cwd=root,
            check=True,
        )
        subprocess.run(["node", "scripts/prepare-assets.cjs"], cwd=root, check=True)

        for asset in manifest["staticAssets"]:
            path = VENDOR / asset
            generated = (root / path).read_bytes()
            if generated != git_blob(head, path):
                destination = output / path
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(generated)


def commit_request(directory, repository, branch, head):
    assets = json.loads(Path("package.json").read_bytes())["staticAssets"]
    expected = {VENDOR / asset for asset in assets}
    additions = []
    for entry in sorted(directory.rglob("*")):
        path = entry.relative_to(directory)
        if entry.is_symlink():
            raise SystemExit(f"Unexpected artifact entry: {path}")
        if entry.is_dir():
            continue
        if not entry.is_file() or path not in expected:
            raise SystemExit(f"Unexpected artifact entry: {path}")
        additions.append(
            {
                "path": path.as_posix(),
                "contents": base64.b64encode(entry.read_bytes()).decode(),
            }
        )
    if not additions:
        raise SystemExit("No terminal assets to commit.")
    return {
        "query": (
            "mutation($input: CreateCommitOnBranchInput!) { "
            "createCommitOnBranch(input: $input) { commit { oid } } }"
        ),
        "variables": {
            "input": {
                "branch": {"repositoryNameWithOwner": repository, "branchName": branch},
                # GitHub rejects the write if Dependabot has moved the branch.
                "expectedHeadOid": head,
                "message": {
                    "headline": "[deps] Refreshed terminal assets [dependabot skip]"
                },
                "fileChanges": {"additions": additions},
            }
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("generate")
    prepare.add_argument("head")
    prepare.add_argument("output", type=Path)
    commit = commands.add_parser("commit-request")
    commit.add_argument("directory", type=Path)
    commit.add_argument("repository")
    commit.add_argument("branch")
    commit.add_argument("head")
    args = parser.parse_args()
    if args.command == "generate":
        generate(args.head, args.output)
    else:
        print(
            json.dumps(
                commit_request(args.directory, args.repository, args.branch, args.head)
            )
        )
