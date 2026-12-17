"""Fetch the Texas MUTCD and check that it is exactly the pinned edition.

The manual is not stored in this repository. This tool downloads it from TxDOT (or copies a copy
you downloaded yourself) to data/manual/, and accepts it only if its SHA-256 matches the pin below.
The pin is also what every citation refers to: a different file is a different edition.

    uv run tools/fetch_manual.py                  # download from TxDOT
    uv run tools/fetch_manual.py --from PATH.pdf  # copy and check a local copy

`make fetch-manual` (or `make fetch-manual FROM=path.pdf`) runs the same.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import tempfile
from pathlib import Path

import httpx

MANUAL_EDITION = "TMUTCD Revision 1 (2026-10-12)"
MANUAL_URL = (
    "https://www.txdot.gov/content/dam/docs/division/trf/tmutcd/tmutcd-revision-1-2026-10-12.pdf"
)
MANUAL_SHA256 = "c76da49ca4f9299dbd1e81ab9dea59af09d6d070062244b0a8c2c56d607c2fd6"
MANUAL_SIZE = 49_778_250

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEST = REPO_ROOT / "data" / "manual" / "tmutcd-revision-1-2026-10-12.pdf"

_CHUNK = 1 << 20
_BY_HAND = "Download the PDF in a browser, then run: make fetch-manual FROM=<path to the PDF>"


class ManualError(RuntimeError):
    """The manual could not be fetched, or the file is not the pinned edition."""


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def is_pinned(path: Path) -> bool:
    return (
        path.is_file() and path.stat().st_size == MANUAL_SIZE and sha256_of(path) == MANUAL_SHA256
    )


def fetch_manual(
    dest: Path = DEFAULT_DEST,
    source: Path | None = None,
    client: httpx.Client | None = None,
) -> Path:
    """Put the pinned manual at `dest` and return it.

    Does nothing if `dest` already holds the pinned file. Copies `source` if given, else downloads
    from MANUAL_URL. Writes to a temporary file beside `dest` and renames it only after the hash
    matches, so a wrong or partial file never sits at `dest`.
    """
    if is_pinned(dest):
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=".manual-", suffix=".part")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out:
            if source is not None:
                with source.open("rb") as src:
                    shutil.copyfileobj(src, out, _CHUNK)
            else:
                _download(out, client)
        if not is_pinned(tmp):
            raise ManualError(
                f"The file is not {MANUAL_EDITION}: its SHA-256 is {sha256_of(tmp)}, "
                f"expected {MANUAL_SHA256}."
            )
        tmp.replace(dest)
        return dest
    finally:
        tmp.unlink(missing_ok=True)


def _download(out, client: httpx.Client | None) -> None:
    owned = client is None
    client = client or httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30.0, read=120.0))
    try:
        with client.stream("GET", MANUAL_URL) as response:
            if response.status_code != 200:
                raise ManualError(
                    f"TxDOT answered HTTP {response.status_code} for {MANUAL_URL}. {_BY_HAND}"
                )
            for chunk in response.iter_bytes(_CHUNK):
                out.write(chunk)
    except httpx.HTTPError as exc:
        raise ManualError(f"Could not download {MANUAL_URL} ({exc}). {_BY_HAND}") from exc
    finally:
        if owned:
            client.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="source", type=Path, help="copy this local PDF instead")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST, help="where to put the manual")
    args = parser.parse_args(argv)
    try:
        path = fetch_manual(args.dest, source=args.source)
    except (ManualError, OSError) as exc:
        print(f"fetch-manual: {exc}", file=sys.stderr)
        return 1
    shown = path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path
    print(f"{MANUAL_EDITION}: {shown}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
