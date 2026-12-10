"""
The images are not built in CI, so these tests check the one thing that stopped the
first real build: a Dockerfile copying a file that its own ignore file removes from
the build context. The matching is the part of the .dockerignore rules the project
uses: per path segment, a pattern matching a parent covers its contents, and the
last matching line wins.
"""

from fnmatch import fnmatchcase
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILES = sorted((ROOT / "deploy").glob("*.Dockerfile"))


def _excluded(path: str, ignore_file: Path) -> bool:
    parts = path.rstrip("/").split("/")
    excluded = False
    for line in ignore_file.read_text(encoding="utf-8").splitlines():
        pattern = line.strip()
        if not pattern or pattern.startswith("#"):
            continue
        negated = pattern.startswith("!")
        wanted = pattern.lstrip("!").rstrip("/").split("/")
        if len(wanted) <= len(parts) and all(
            map(fnmatchcase, parts[: len(wanted)], wanted, strict=True)
        ):
            excluded = not negated
    return excluded


def _context_sources(dockerfile: Path) -> list[str]:
    sources = []
    for line in dockerfile.read_text(encoding="utf-8").splitlines():
        words = line.split()
        if words[:1] == ["COPY"] and not words[1].startswith("--"):
            sources += [source for source in words[1:-1] if source != "."]
    return sources


@pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda path: path.name)
def test_every_copied_file_is_in_the_build_context(dockerfile):
    ignore_file = dockerfile.with_name(dockerfile.name + ".dockerignore")

    removed = [s for s in _context_sources(dockerfile) if _excluded(s, ignore_file)]

    assert removed == []


@pytest.mark.parametrize("name", ["frontend/.env", "frontend/.env.local", "secrets/jwt_secret_key"])
def test_local_settings_and_secrets_stay_out_of_the_web_image(name):
    assert _excluded(name, ROOT / "deploy" / "web.Dockerfile.dockerignore")


@pytest.mark.parametrize(
    "name",
    [
        "conftest.py",
        "requirements-dev.txt",
        "scripts/load_test.py",
        "compose.observability.yaml",
        ".gitignore",
        ".gitattributes",
        "secrets/jwt_secret_key",
    ],
)
def test_development_files_stay_out_of_the_api_image(name):
    assert _excluded(name, ROOT / "deploy" / "api.Dockerfile.dockerignore")
