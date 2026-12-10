"""
The postgres image declares a volume at /var/lib/postgresql. A service that runs the image and
mounts nothing there gets a new anonymous volume, which `docker compose down` leaves behind.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = "/var/lib/postgresql"


def postgres_services() -> dict[str, str]:
    """Each service of compose.yaml that runs the postgres image, with the text of its block."""
    text = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    services = text.split("\nservices:\n", 1)[1]
    services = re.split(r"\n(?=\S)", services, maxsplit=1)[0]
    blocks = re.split(r"\n(?=  [a-z][a-z0-9-]*:\n)", "\n" + services)
    return {
        block.split(":", 1)[0].strip(): block
        for block in blocks
        if re.search(r"^    image:\s*postgres:", block, re.MULTILINE)
    }


def test_no_postgres_container_gets_an_anonymous_volume():
    services = postgres_services()
    assert {"db", "post-migrate"} <= set(services), "compose.yaml changed; update this test"
    unmounted = [
        name
        for name, block in services.items()
        if not re.search(rf"^      - [a-z]+:{DATA_DIR}$", block, re.MULTILINE)
        and not re.search(rf"^    tmpfs: \[{DATA_DIR}\]$", block, re.MULTILINE)
    ]
    assert unmounted == []
