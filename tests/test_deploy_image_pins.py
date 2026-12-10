"""
The local deployment runs only images that were verified, so every external image is named
by tag and digest. The tag says what the image is; the digest decides what is pulled.
Updating a pin is a manual step: docs/deployment/image-updates.md.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    "compose.yaml",
    "compose.observability.yaml",
    "deploy/api.Dockerfile",
    "deploy/web.Dockerfile",
)
PINNED = re.compile(r"^[a-z0-9./-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}$")


def external_images(path: str) -> list[str]:
    """Image references that come from a registry: not locally built, not an earlier stage."""
    text = (ROOT / path).read_text(encoding="utf-8")
    if path.endswith(".Dockerfile"):
        found = re.findall(r"^FROM\s+(\S+)(?:\s+AS\s+(\S+))?", text, re.MULTILINE)
        stages = {stage for _, stage in found if stage}
        return [image for image, _ in found if image not in stages]
    return [
        image
        for image in re.findall(r"^\s+image:\s*(\S+)", text, re.MULTILINE)
        if not image.startswith("medibridge-")
    ]


@pytest.mark.parametrize("path", SOURCES)
def test_every_external_image_is_pinned_to_a_digest(path):
    images = external_images(path)
    assert images, f"{path} no longer names an external image; update SOURCES"
    assert [image for image in images if not PINNED.match(image)] == []


def test_one_tag_never_means_two_digests():
    digests: dict[str, set[str]] = {}
    for path in SOURCES:
        for image in external_images(path):
            tag, _, digest = image.partition("@")
            digests.setdefault(tag, set()).add(digest)
    assert {tag: found for tag, found in digests.items() if len(found) > 1} == {}
