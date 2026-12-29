"""build_image_from_template.yml "pip-audit scan": block only on findings with a fixed release.

An advisory with no fixed release cannot be resolved by the app, so it is reported and
does not block the push, as in supervisely/supervisely's hardened base image gate.
"""

import json
import subprocess
import sys

import pytest

from workflow_runner import ROOT, fake_bin, run_step

STEP = ("build_image_from_template.yml", "build-and-push", "pip-audit scan")
SCRIPT = ROOT / "scripts" / "check_pip_audit.py"


def dep(name, version, *fix_versions_per_vuln):
    return {
        "name": name,
        "version": version,
        "vulns": [
            {"id": f"GHSA-{name}-{i}", "fix_versions": fixes, "aliases": []}
            for i, fixes in enumerate(fix_versions_per_vuln)
        ],
    }


UNFIXED_ONLY = {"dependencies": [dep("pillow", "13.0.0", []), dep("numpy", "1.26.4")]}
FIXABLE_AND_UNFIXED = {
    "dependencies": [dep("setuptools", "83.0.0", ["84.1.0"]), dep("pillow", "13.0.0", [])]
}
CLEAN = {"dependencies": [dep("numpy", "1.26.4")], "fixes": []}


def check(tmp_path, report):
    path = tmp_path / "pip_audit.json"
    path.write_text(report if isinstance(report, str) else json.dumps(report))
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--report", str(path)], capture_output=True, text=True
    )


def test_unfixed_finding_warns_and_passes(tmp_path):
    proc = check(tmp_path, UNFIXED_ONLY)
    assert proc.returncode == 0, proc.stdout
    assert "::warning::pillow 13.0.0: GHSA-pillow-0 has no fixed release" in proc.stdout


def test_fixable_finding_fails_and_names_the_fix(tmp_path):
    proc = check(tmp_path, FIXABLE_AND_UNFIXED)
    assert proc.returncode == 1
    assert "setuptools 83.0.0: GHSA-setuptools-0, fixed in 84.1.0" in proc.stdout
    assert "::warning::pillow 13.0.0" in proc.stdout


def test_one_fixable_vuln_among_unfixed_ones_of_the_same_package_fails(tmp_path):
    proc = check(tmp_path, {"dependencies": [dep("pillow", "13.0.0", [], ["13.0.1"])]})
    assert proc.returncode == 1


@pytest.mark.parametrize("fix_versions", [None, []])
def test_missing_or_empty_fix_versions_is_unfixed(tmp_path, fix_versions):
    report = {"dependencies": [{"name": "x", "version": "1", "vulns": [{"id": "A", "fix_versions": fix_versions}]}]}
    assert check(tmp_path, report).returncode == 0


@pytest.mark.parametrize("report", [CLEAN, {"dependencies": []}])
def test_clean_or_empty_report_passes(tmp_path, report):
    assert check(tmp_path, report).returncode == 0


def test_skipped_dependency_without_vulns_passes(tmp_path):
    report = {"dependencies": [{"name": "torch", "skip_reason": "not on PyPI"}]}
    assert check(tmp_path, report).returncode == 0


@pytest.mark.parametrize(
    "report",
    ["[]", {}, {"dependencies": None}, {"dependencies": {}}, {"dependencies": ["torch"]},
     {"dependencies": [{"name": "torch", "version": "2.0", "vulns": {}}]}, "null", "3"],
)
def test_report_of_unexpected_shape_fails(tmp_path, report):
    proc = check(tmp_path, report)
    assert proc.returncode == 1 and "unexpected shape" in proc.stdout


@pytest.mark.parametrize("report", ["", "not json", '{"dependencies": ['])
def test_unreadable_report_fails(tmp_path, report):
    proc = check(tmp_path, report)
    assert proc.returncode == 1 and "readable JSON" in proc.stdout


def test_missing_report_fails(tmp_path):
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--report", str(tmp_path / "absent.json")],
        capture_output=True, text=True,
    )
    assert proc.returncode == 1


# The whole step, with syft and pip-audit faked


def run_scan(tmp_path, audit_report, audit_exit):
    (tmp_path / "workflow").symlink_to(ROOT)
    venv = tmp_path / ".venv_hardened" / "bin"
    venv.mkdir(parents=True)
    (venv / "activate").write_text("")
    (tmp_path / "report.json").write_text(json.dumps(audit_report))
    bin_dir = tmp_path / "_bin"
    syft = {"artifacts": [{"name": "pillow", "version": "13.0.0", "purl": "pkg:pypi/pillow@13.0.0"}]}
    (tmp_path / "syft.json").write_text(json.dumps(syft))
    fake_bin(bin_dir, "syft", f'cat "{tmp_path}/syft.json"\n')
    fake_bin(bin_dir, "pip-audit", f'cat "{tmp_path}/report.json"; exit {audit_exit}\n')
    # the scan runs in the runner's temp folder, where the build step left image.tar
    (tmp_path / "_runner_temp" / "image-checks").mkdir(parents=True)
    return run_step(*STEP, tmp_path, inputs={"cve_checks": True}, fake_bin_dir=bin_dir)[0]


def test_step_passes_when_only_unfixed_findings(tmp_path):
    proc = run_scan(tmp_path, UNFIXED_ONLY, audit_exit=1)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "::warning::pillow 13.0.0" in proc.stdout
    assert json.loads((tmp_path / "_runner_temp" / "image-checks" / "pip_audit.json").read_text()) == UNFIXED_ONLY


def test_step_fails_on_a_fixable_finding(tmp_path):
    proc = run_scan(tmp_path, FIXABLE_AND_UNFIXED, audit_exit=1)
    assert proc.returncode == 1
    assert "fixed in 84.1.0" in proc.stdout


def test_step_passes_on_a_clean_scan(tmp_path):
    assert run_scan(tmp_path, CLEAN, audit_exit=0).returncode == 0


def test_step_fails_when_pip_audit_itself_errors(tmp_path):
    proc = run_scan(tmp_path, CLEAN, audit_exit=2)
    assert proc.returncode == 2
    assert "unexpected exit code 2" in proc.stdout
