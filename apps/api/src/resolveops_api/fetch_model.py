"""Download the pinned embedding model once, and check it. Nothing is downloaded at run time.

    uv run python -m resolveops_api.fetch_model .models

The image build runs this file on its own, so it uses only the standard library.
"""

import hashlib
import json
import sys
import urllib.request
from pathlib import Path


def matches(path: Path, expected: dict[str, object]) -> bool:
    if not path.is_file() or path.stat().st_size != expected["bytes"]:
        return False
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == expected["sha256"]


def fetch(target: Path) -> None:
    manifest = json.loads(Path(__file__).with_name("embedding_model.json").read_text())
    base = f"https://huggingface.co/{manifest['repository']}/resolve/{manifest['revision']}"
    target.mkdir(parents=True, exist_ok=True)
    for name, expected in manifest["files"].items():
        path = target / name
        if matches(path, expected):
            print(f"{name}: already here and correct")
            continue
        partial = path.with_suffix(".partial")
        # The address is fixed above and always uses https.
        urllib.request.urlretrieve(f"{base}/{expected['source']}", partial)  # noqa: S310
        if not matches(partial, expected):
            partial.unlink()
            raise SystemExit(f"{name}: the download does not match its recorded hash")
        partial.replace(path)
        print(f"{name}: downloaded and verified")


if __name__ == "__main__":
    fetch(Path(sys.argv[1]))
