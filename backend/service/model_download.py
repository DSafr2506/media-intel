"""Download a reviewed GGUF revision and verify every byte before activation."""

import hashlib
import json
import os
from pathlib import Path
import httpx

MODEL = {
    "repo": "unsloth/Qwen3-4B-Instruct-2507-GGUF",
    "base": "Qwen/Qwen3-4B-Instruct-2507",
    "revision": "a06e946bb6b655725eafa393f4a9745d460374c9",
    "file": "Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
    "sha256": "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597",
    "size": 2497281120,
    "license": "Apache-2.0",
}


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(destination=Path("models")):
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / "extraction.gguf"
    if target.exists():
        if file_digest(target) != MODEL["sha256"]:
            raise ValueError(
                "Existing model has a different checksum; no file was overwritten"
            )
        return target
    partial = destination / "extraction.gguf.part"
    url = f"https://huggingface.co/{MODEL['repo']}/resolve/{MODEL['revision']}/{MODEL['file']}"
    digest = hashlib.sha256()
    size = 0
    try:
        with (
            partial.open("xb") as stream,
            httpx.Client(
                timeout=httpx.Timeout(120, connect=15), follow_redirects=True
            ) as client,
        ):
            with client.stream("GET", url) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes(1024 * 1024):
                    size += len(chunk)
                    if size > MODEL["size"]:
                        raise ValueError("Unexpected model size")
                    digest.update(chunk)
                    stream.write(chunk)
            stream.flush()
            os.fsync(stream.fileno())
        if size != MODEL["size"] or digest.hexdigest() != MODEL["sha256"]:
            raise ValueError("Model checksum or size mismatch")
        partial.rename(target)
        (destination / "manifest.json").write_text(json.dumps(MODEL, indent=2) + "\n")
        return target
    except FileExistsError:
        raise ValueError(
            "A partial download already exists; inspect it before retrying"
        )
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    print("Model verified:", download())
