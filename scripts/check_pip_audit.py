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
    # pip-audit --format json always writes {"dependencies": [...]}, also when the list is empty.
    # The step writes "[]" without calling this script when the image has no Python packages,
    # so any other shape is a broken report, not a clean one.
    deps = report.get("dependencies") if isinstance(report, dict) else None
    if not isinstance(deps, list) or not all(isinstance(dep, dict) for dep in deps):
        print("pip-audit report has an unexpected shape: expected a list of dependencies.")
        return 1
    if any("vulns" in dep and not isinstance(dep["vulns"], list) for dep in deps):
        print("pip-audit report has an unexpected shape: vulns must be a list.")
        return 1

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
