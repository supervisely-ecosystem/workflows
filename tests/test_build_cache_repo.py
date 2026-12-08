"""`private_cache` of build_image_from_template.yml: the registry build cache goes to a private
`supervisely/buildcache-<image>` repository instead of the image's :buildcache tag.

docker.enterprise.supervisely.com serves some app images to customers with every tag, so their
cache (all stages' layers) must not be a tag of the image, and Docker Hub must never create its
repository on a push (public by default for the organization).
"""

import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from workflow_runner import ROOT, fake_bin, run_step

WF = "build_image_from_template.yml"
STEP = "Prepare private build cache repository"
JOB = "build-and-push"
PRIVATE_REF = "docker.io/supervisely/buildcache-my-app:cache"
ENV = {
    "IMAGE_NAME": "supervisely/my-app", "IMAGE_NAME_SAFE": "my-app", "TAG_VERSION": "6.74.34",
    "TAG_REF_NAME": "6.74.34", "DOCKERFILE_DIR": "docker", "DOCKERFILE_NAME": "Dockerfile",
    "REQUIREMENTS_FILE": "dev_requirements.txt", "BUILD_SECRET_OPT": "",
}


def load_script():
    spec = importlib.util.spec_from_file_location("ensure_private_repo", ROOT / "scripts" / "ensure_private_repo.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeHub:
    """Docker Hub's login, repository read and repository create endpoints."""

    def __init__(self, repositories):
        self.repositories = repositories  # name -> is_private
        self.created = []
        self.logins = []
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def body(self):
                return json.loads(self.rfile.read(int(self.headers["Content-Length"])))

            def do_POST(self):
                if self.path == "/v2/auth/token":
                    login = self.body()
                    hub.logins.append(login)
                    if login != {"identifier": "u", "secret": "t0k"}:
                        return self.reply(401, {"detail": "bad login"})
                    return self.reply(200, {"access_token": "jwt"})
                if self.path == "/v2/repositories/" and self.headers["Authorization"] == "Bearer jwt":
                    repo = self.body()
                    hub.created.append(repo)
                    hub.repositories[repo["name"]] = repo["is_private"]
                    return self.reply(201, repo)
                self.reply(403, {})

            def do_GET(self):
                if self.headers.get("Authorization") != "Bearer jwt":
                    return self.reply(401, {})
                name = self.path.removeprefix("/v2/repositories/supervisely/").rstrip("/")
                if name not in hub.repositories:
                    return self.reply(404, {})
                self.reply(200, {"name": name, "is_private": hub.repositories[name]})

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def script(monkeypatch, tmp_path):
    module = load_script()
    monkeypatch.setenv("DOCKERHUB_USERNAME", "u")
    monkeypatch.setenv("DOCKERHUB_TOKEN", "t0k")
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path))
    return module


def run_against(script, monkeypatch, repositories, name="buildcache-my-app"):
    hub = FakeHub(repositories)
    monkeypatch.setattr(script, "HUB_API", hub.url)
    try:
        return script.main([name]), hub
    finally:
        hub.close()


def test_missing_repository_is_created_private(script, monkeypatch):
    rc, hub = run_against(script, monkeypatch, {})
    assert rc == 0
    assert hub.created == [{"namespace": "supervisely", "name": "buildcache-my-app", "is_private": True}]


def test_existing_private_repository_is_left_alone(script, monkeypatch):
    rc, hub = run_against(script, monkeypatch, {"buildcache-my-app": True})
    assert rc == 0
    assert hub.created == []


def test_public_repository_is_refused(script, monkeypatch):
    rc, hub = run_against(script, monkeypatch, {"buildcache-my-app": False})
    assert rc == 1
    assert hub.created == []


def test_login_from_docker_config(script, monkeypatch, tmp_path):
    monkeypatch.delenv("DOCKERHUB_USERNAME")
    monkeypatch.delenv("DOCKERHUB_TOKEN")
    (tmp_path / "config.json").write_text(json.dumps({"auths": {"https://index.docker.io/v1/": {"auth": "dTp0MGs="}}}))
    rc, hub = run_against(script, monkeypatch, {"buildcache-my-app": True})
    assert rc == 0
    assert hub.logins == [{"identifier": "u", "secret": "t0k"}]


def test_refused_login_fails(script, monkeypatch):
    monkeypatch.setenv("DOCKERHUB_TOKEN", "wrong")
    rc, hub = run_against(script, monkeypatch, {"buildcache-my-app": True})
    assert rc == 1


@pytest.mark.parametrize("name", ["", "Buildcache-x", "buildcache-x/../y", "a b"])
def test_bad_names_are_refused_before_any_request(script, monkeypatch, name):
    rc, hub = run_against(script, monkeypatch, {}, name)
    assert rc == 1
    assert hub.logins == []


@pytest.mark.parametrize("private", [True, False], ids=["private", "not-private"])
def test_step_exports_the_cache_only_for_a_private_repository(tmp_path, private):
    log = tmp_path / "_argv"
    bin_dir = tmp_path / "_bin"
    fake_bin(bin_dir, "python3", f'printf "%s\\n" "$@" > {log}\nexit {0 if private else 1}\n')
    proc, exported = run_step(WF, JOB, STEP, tmp_path, env=ENV, fake_bin_dir=bin_dir,
                              secrets={"DOCKERHUB_USERNAME": "u", "DOCKERHUB_TOKEN": "t0k"})
    assert log.read_text().split() == ["workflow/scripts/ensure_private_repo.py", "buildcache-my-app"]
    # no private repository: the build fails rather than push the cache anywhere else
    assert (proc.returncode, exported) == ((0, {"BUILD_CACHE_REF": PRIVATE_REF}) if private else (1, {}))


@pytest.mark.parametrize("cache_ref,expected", [(None, "docker.io/supervisely/my-app:buildcache"), (PRIVATE_REF, PRIVATE_REF)],
                         ids=["default", "private"])
def test_push_uses_the_private_cache_when_prepared(tmp_path, cache_ref, expected):
    log = tmp_path / "_argv"
    bin_dir = tmp_path / "_bin"
    fake_bin(bin_dir, "buildctl", f'printf "%s\\n" "$@" >> {log}\n')
    env = dict(ENV, **({"BUILD_CACHE_REF": cache_ref} if cache_ref else {}))
    proc, _ = run_step(WF, JOB, "Build and push Docker Image ${{ env.IMAGE_NAME }}:${{ env.TAG_VERSION }}", tmp_path,
                       inputs={"build_cache": True}, env=env, fake_bin_dir=bin_dir)
    assert proc.returncode == 0
    argv = log.read_text().split("\n")
    assert argv[argv.index("--export-cache") + 1] == f"type=registry,ref={expected},mode=max"
    assert argv[argv.index("--import-cache") + 1] == f"type=registry,ref={expected}"
