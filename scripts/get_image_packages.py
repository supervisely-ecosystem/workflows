import argparse
import json
import re
from pathlib import Path


PACKAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
PACKAGE_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+!-]*")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extract Python packages from a Syft JSON report into requirements.txt format"
    )
    parser.add_argument(
        "--syft-json",
        required=True,
        help="Path to Syft JSON output file",
    )
    parser.add_argument(
        "--output-requirements",
        required=True,
        help="Path to write requirements-style package list",
    )
    args = parser.parse_args()

    syft_path = Path(args.syft_json)
    output_path = Path(args.output_requirements)

    data = json.loads(syft_path.read_text())
    artifacts = data.get("artifacts", [])

    packages = {}
    for artifact in artifacts:
        purl = artifact.get("purl", "")
        name = artifact.get("name")
        version = artifact.get("version")
        if not name or not version:
            continue
        if not purl.startswith("pkg:pypi/"):
            continue
        # each becomes a line of a requirements file, where another start is an option
        if not PACKAGE_NAME.fullmatch(name) or not PACKAGE_VERSION.fullmatch(version):
            print(f"Skipped a package that is not one: {name!r} {version!r}")
            continue
        packages[name.lower()] = version

    lines = [f"{name}=={packages[name]}" for name in sorted(packages)]
    output_path.write_text("\n".join(lines) + ("\n" if lines else ""))

    print(f"Discovered {len(packages)} Python packages in image")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())