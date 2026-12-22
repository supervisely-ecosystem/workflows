import argparse
import json
import sys
from pathlib import Path


def split_vulns(report):
    """Return (fixable, unfixed) lists of (package, version, vuln) from a pip-audit JSON report."""
    fixable, unfixed = [], []
    for dep in report.get("dependencies", []):
        for vuln in dep.get("vulns") or []:
            entry = (dep.get("name"), dep.get("version"), vuln)
            (fixable if vuln.get("fix_versions") else unfixed).append(entry)
    return fixable, unfixed


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fail on pip-audit findings that have a fixed release; warn on the rest"
    )
    parser.add_argument("--report", required=True, help="Path to pip-audit JSON output")
    args = parser.parse_args()

    try:
        report = json.loads(Path(args.report).read_text())
    except (OSError, ValueError) as exc:
        print(f"pip-audit did not produce a readable JSON report: {exc}")
        return 1
    if not isinstance(report, dict):
        # get_image_packages found no Python packages and the step wrote "[]"
        return 0

    fixable, unfixed = split_vulns(report)
    for name, version, vuln in unfixed:
        print(f"::warning::{name} {version}: {vuln.get('id')} has no fixed release (not blocking)")
    if unfixed:
        print(f"pip-audit: {len(unfixed)} vulnerability(ies) with no fixed release (ignored).")
    if fixable:
        print(f"pip-audit: {len(fixable)} vulnerability(ies) with a fixed release:")
        for name, version, vuln in fixable:
            print(f"  {name} {version}: {vuln.get('id')}, fixed in {', '.join(vuln['fix_versions'])}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
