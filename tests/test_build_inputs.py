"""Image builds: inputs that would change buildctl's options or the job's environment, and files outside the checkout."""

import json
import subprocess
import sys

import pytest

from workflow_runner import ROOT, fake_bin, load_workflow, run_step

IMAGE = "build_image.yml"
TEMPLATE = "build_image_from_template.yml"
JOB = "build-and-push"
GOOD = {
    IMAGE: {"tag_version": "6.74.34-1", "image_name": "embeddings_app", "dockerfile_path": "docker/Dockerfile"},
    TEMPLATE: {
        "tag_version": "", "tag_ref_name": "6.74.34", "image_name": "supervisely/My-App",
        "docker_target": "runtime", "runtime_base_image": "docker.io/supervisely/base:1@sha256:ab",
        "dockerfile_template_path": "docker/hardened/Dockerfile.tmpl",
        "requirements_file": "./train/dev_requirements.txt", "config_file": "config.json",
    },
}


@pytest.mark.parametrize("workflow", [IMAGE, TEMPLATE])
def test_usual_inputs_pass(tmp_path, workflow):
    proc, _ = run_step(workflow, JOB, "Check inputs", tmp_path, inputs=GOOD[workflow])
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("value", ["1.0,name=docker.io/supervisely/other:1", "1.0\nBASH_ENV=x", "1.0 --output=x"])
@pytest.mark.parametrize(
    "workflow, name", [(w, n) for w in (IMAGE, TEMPLATE) for n in GOOD[w]]
)
def test_inputs_that_add_an_option_or_a_line_are_refused(tmp_path, workflow, name, value):
    proc, _ = run_step(workflow, JOB, "Check inputs", tmp_path, inputs={**GOOD[workflow], name: value})
    assert proc.returncode == 1
    assert name in proc.stderr


@pytest.mark.parametrize("workflow", [IMAGE, TEMPLATE])
def test_inputs_are_checked_before_they_are_used(workflow):
    names = [step.get("name") for step in load_workflow(workflow)["jobs"][JOB]["steps"]]
    assert all(name is None for name in names[: names.index("Check inputs")])


@pytest.mark.parametrize("path", ["linked/Dockerfile", "Dockerfile.link", "../outside/Dockerfile"])
@pytest.mark.parametrize("workflow", [IMAGE, TEMPLATE])
def test_a_dockerfile_outside_the_checkout_is_refused(tmp_path, workflow, path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Dockerfile").write_text("LABEL python_sdk_version=6.73.1\n")
    work = tmp_path / "work"
    work.mkdir()
    (work / "linked").symlink_to(outside)
    (work / "Dockerfile.link").symlink_to(outside / "Dockerfile")
    step = "Get SDK version" if workflow == IMAGE else "Prepare Dockerfile path"
    inputs = {"dockerfile_path": path, "dockerfile_template_path": path, "sdk_version": "6.74.34"}
    proc, exported = run_step(workflow, JOB, step, work, inputs=inputs)
    assert proc.returncode == 1
    assert "not a file of this repository" in proc.stderr
    assert not exported and (work / "Dockerfile.link").is_symlink()


def test_scans_neither_read_nor_write_the_checkout(tmp_path):
    outside = tmp_path / "outside.json"
    work = tmp_path / "work"
    (work / "audit_logs").mkdir(parents=True)
    (work / "audit_logs" / "pip_audit.json").symlink_to(outside)
    (work / ".venv_hardened" / "bin").mkdir(parents=True)
    (work / ".venv_hardened" / "bin" / "activate").write_text("")
    (work / "workflow" / "scripts").mkdir(parents=True)
    (work / "workflow" / "scripts" / "get_image_packages.py").write_text(
        "import sys; open(sys.argv[-1], 'w').write('six==1.16.0')"
    )
    # the real gate: it reads only the report it is given
    (work / "workflow" / "scripts" / "check_pip_audit.py").write_text((ROOT / "scripts" / "check_pip_audit.py").read_text())
    log = tmp_path / "folders"
    for tool in ("buildctl", "syft", "pip-audit", "dockle"):
        # pip-audit's JSON always has a dependencies list; the other tools only need some output
        out = '{"dependencies": []}' if tool == "pip-audit" else "[]"
        fake_bin(tmp_path / "bin", tool, f"echo \"{tool} $PWD\" >> {log}; echo '{out}'\n")
    env = {"IMAGE_NAME": "supervisely/my-app", "IMAGE_NAME_SAFE": "my-app", "TAG_VERSION": "1"}
    for step in ("Build image archive for checks", "pip-audit scan", "Dockle scan on archive", "Generate SBOM (SPDX JSON)"):
        proc, _ = run_step(TEMPLATE, JOB, step, work, env=env, fake_bin_dir=tmp_path / "bin")
        assert proc.returncode == 0, proc.stderr
    checks = work / "_runner_temp" / "image-checks"
    assert json.loads((checks / "pip_audit.json").read_text()) == {"dependencies": []}
    assert not outside.exists()
    folders = dict(line.split(" ", 1) for line in log.read_text().splitlines())
    assert {folders[tool] for tool in ("syft", "pip-audit", "dockle")} == {str(checks)}
    uploads = [s["with"]["path"] for s in load_workflow(TEMPLATE)["jobs"][JOB]["steps"] if "upload-artifact" in s.get("uses", "")]
    assert len(uploads) == 3 and all(path.startswith("${{ runner.temp }}/image-checks/") for path in uploads)


def test_package_names_of_an_image_stay_package_names(tmp_path):
    packages = [("Pillow", "13.0.0"), ("local", "1.0+cu121"), ("-r /proc/self/environ #", "1"), ("six", "1\n-r x")]
    report = {"artifacts": [{"purl": "pkg:pypi/x", "name": n, "version": v} for n, v in packages]}
    (tmp_path / "syft.json").write_text(json.dumps(report))
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "get_image_packages.py"),
         "--syft-json", "syft.json", "--output-requirements", "out.txt"], cwd=tmp_path, check=True,
    )
    assert (tmp_path / "out.txt").read_text() == "local==1.0+cu121\npillow==13.0.0\n"


def test_the_empty_requirements_file_is_a_file_of_its_own(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "sly_empty_requirements.txt").symlink_to(tmp_path / "outside")
    proc, _ = run_step(TEMPLATE, JOB, "Resolve requirements file", work, inputs={"requirements_file": "dev_requirements.txt"})
    assert proc.returncode == 0, proc.stderr
    assert not (tmp_path / "outside").exists()
    assert (work / "sly_empty_requirements.txt").read_text() == ""
