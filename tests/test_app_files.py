"""What a release takes from an app: files of its repository, and a GUI that is committed."""

import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_client_side_app_with_a_committed_gui_is_archived(release_module, make_repo):
    config = {"name": "Gui", "type": "client_side_app", "gui_folder_path": "app"}
    repo = make_repo({"config.json": config, "app/index.html": "<p>hi</p>"})
    archive = release_module.archive_application(repo, config, "org/gui")
    with tarfile.open(archive) as tar:
        assert "gui/app/index.html" in tar.getnames()


def test_client_side_app_without_its_gui_says_what_to_do(release_module, make_repo):
    config = {"name": "Gui", "type": "client_side_app", "gui_folder_path": "app"}
    repo = make_repo({"config.json": config, "sly_sdk/render.py": "open('ran', 'w')"})
    with pytest.raises(FileNotFoundError, match="commit it before the release"):
        release_module.archive_application(repo, config, "org/gui")
    assert not (release_module.Path.cwd() / "ran").exists()


@pytest.mark.parametrize("name", ["README.md", "config.json"])
def test_a_link_out_of_the_repository_is_refused(release_module, make_repo, tmp_path, name):
    make_repo({"config.json": {"name": "x"}, "README.md": "hi"})
    outside = tmp_path / "outside"
    outside.write_text('{"name": "outside"}')
    link = release_module.Path(name)
    link.unlink()
    link.symlink_to(outside)
    read = release_module.get_readme if name == "README.md" else release_module.get_config
    with pytest.raises(ValueError, match="outside the repository"):
        read(None)


def test_a_link_inside_the_repository_is_read(release_module, make_repo):
    make_repo({"config.json": {"name": "x"}, "docs/README.md": "hi"})
    release_module.Path("README.md").symlink_to("docs/README.md")
    assert release_module.get_readme(None) == "hi"
    assert release_module.get_readme("train") == ""


@pytest.mark.parametrize("path", ["/etc/hostname", "../outside", "a/../../outside"])
def test_paths_in_the_config_stay_in_the_repository(release_module, make_repo, monkeypatch, path):
    config = {"name": "x", "files": {"notes": path}}
    repo = make_repo({"config.json": config})
    uploads = []
    monkeypatch.setattr(release_module, "release", lambda **kwargs: uploads.append(kwargs))
    result = release_module.do_release(
        repo, "https://dev.example", "t", "org/x", None, "v1", "first", True, "https://github.com/org/x", None, False,
    )
    assert not result["Success"] and "outside the repository" in result["Message"] and not uploads
    with pytest.raises(ValueError, match="outside the repository"):
        release_module.get_modal_template({"modal_template": path})


@pytest.mark.parametrize(
    "framework, models, accepted",
    [
        ("YOLO", "models/models.json", True),
        ("YOLO\nEXTRA=1", "models/models.json", False),
        ("YOLO", "models.json\nEXTRA=1", False),
        ("YOLO", "../models.json", False),
    ],
)
def test_models_inputs_from_the_config(tmp_path, framework, models, accepted):
    repo = tmp_path / "app"
    (repo / "train").mkdir(parents=True)
    config = {"framework": {"name": framework}, "files": {"models": models}}
    (repo / "train" / "config.json").write_text(json.dumps(config))
    github_env = tmp_path / "github_env"
    github_env.touch()
    env = {k: v for k, v in os.environ.items() if k not in ("FRAMEWORK", "MODELS_PATH")}
    result = subprocess.run(
        [sys.executable, str(ROOT / "get_inputs.py")], cwd=repo, env={**env, "GITHUB_ENV": str(github_env)}
    )
    assert (result.returncode == 0) is accepted
    assert github_env.read_text() == (f"FRAMEWORK={framework}\nMODELS_PATH={models}\n" if accepted else "")
