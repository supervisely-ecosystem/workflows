"""Make sure a Docker Hub repository of the `supervisely` namespace exists and is private.

With `private_cache`, build_image_from_template.yml puts the build cache in
`supervisely/buildcache-<image>`, not in a tag of the image itself: docker.enterprise.supervisely.com
serves some app images to customers with every tag they
have, and a cache exported with mode=max holds the layers of every build stage. Docker Hub
creates a repository on its first push with the organization's default visibility, which is
public for `supervisely`, so the push must never be what creates it: a missing repository is
created private here, and one that is not private is an error.

usage: ensure_private_repo.py NAME

The Docker Hub login is DOCKERHUB_USERNAME/DOCKERHUB_TOKEN when both are set, else the
docker.io entry of the Docker config (DOCKER_CONFIG, else ~/.docker), as buildctl uses it.
Exit code 0 when the repository is private, 1 otherwise.
"""

import base64
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

HUB_API = "https://hub.docker.com"
NAMESPACE = "supervisely"
NAME = re.compile(r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")
DOCKER_IO_KEYS = ("https://index.docker.io/v1/", "index.docker.io", "docker.io", "registry-1.docker.io")
TIMEOUT = 30


def credentials():
    username, token = os.environ.get("DOCKERHUB_USERNAME"), os.environ.get("DOCKERHUB_TOKEN")
    if username and token:
        return username, token
    config_file = Path(os.environ.get("DOCKER_CONFIG") or Path.home() / ".docker") / "config.json"
    auths = json.loads(config_file.read_text()).get("auths", {})
    for key in DOCKER_IO_KEYS:
        entry = auths.get(key) or {}
        if entry.get("auth"):
            username, _, token = base64.b64decode(entry["auth"]).decode().partition(":")
            return username, token
        if entry.get("username") and entry.get("password"):
            return entry["username"], entry["password"]
    raise RuntimeError(f"no docker.io login in {config_file}")


def hub(method, path, token=None, body=None):
    request = urllib.request.Request(f"{HUB_API}{path}", method=method, headers={"Accept": "application/json"})
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    data = None
    if body is not None:
        request.add_header("Content-Type", "application/json")
        data = json.dumps(body).encode()
    try:
        with urllib.request.urlopen(request, data=data, timeout=TIMEOUT) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def ensure_private(name):
    if not NAME.match(name):
        raise RuntimeError(f"not a Docker Hub repository name: {name!r}")
    username, secret = credentials()
    status, text = hub("POST", "/v2/auth/token", body={"identifier": username, "secret": secret})
    if status != 200:
        raise RuntimeError(f"Docker Hub login as {username}: HTTP {status} {text[:300]}")
    token = json.loads(text)["access_token"]

    path = f"/v2/repositories/{NAMESPACE}/{name}/"
    status, text = hub("GET", path, token)
    if status == 404:
        created, created_text = hub(
            "POST", "/v2/repositories/", token, {"namespace": NAMESPACE, "name": name, "is_private": True},
        )
        # A concurrent build may have created it first: what counts is the state read back.
        status, text = hub("GET", path, token)
        if status == 404:
            raise RuntimeError(f"creating {NAMESPACE}/{name}: HTTP {created} {created_text[:300]}")
        print(f"Created docker.io/{NAMESPACE}/{name} private")
    if status != 200:
        raise RuntimeError(f"reading {NAMESPACE}/{name}: HTTP {status} {text[:300]}")
    if json.loads(text).get("is_private") is not True:
        raise RuntimeError(f"docker.io/{NAMESPACE}/{name} is not private")
    print(f"docker.io/{NAMESPACE}/{name} is private")


def main(argv):
    if len(argv) != 1:
        print("usage: ensure_private_repo.py NAME", file=sys.stderr)
        return 1
    try:
        ensure_private(argv[0])
    except (RuntimeError, OSError, ValueError, KeyError) as error:
        print(f"ensure_private_repo: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
