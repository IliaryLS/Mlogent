"""Materialize the verified, content-equivalent source snapshot for frozen B2."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path, PurePosixPath
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[2]
CONTENT_EQUIVALENT_B2_REVISION = "28e85027b639d4ec5f689521d6389bce012ebbe3"


def materialize(destination: Path) -> Path:
    """Extract a safe, .git-free archive with B2's exact frozen input bytes."""
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    payload = subprocess.check_output([
        "git", "-C", str(ROOT), "archive", "--format=tar", CONTENT_EQUIVALENT_B2_REVISION,
    ])
    with tarfile.open(fileobj=BytesIO(payload), mode="r:") as archive:
        for member in archive.getmembers():
            relative = PurePosixPath(member.name)
            if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
                raise ValueError(f"unsafe path in frozen B2 archive: {member.name!r}")
            target = destination.joinpath(*relative.parts)
            if not target.resolve().is_relative_to(destination):
                raise ValueError(f"frozen B2 archive path escapes destination: {member.name!r}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                raise ValueError(f"unsupported entry in frozen B2 archive: {member.name!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise ValueError(f"archive file has no content: {member.name!r}")
            target.write_bytes(source.read())
    return destination
