"""Reviewed corpus identities shared by release, index, and evaluation gates."""
from __future__ import annotations

import hashlib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

LEGACY_VERSION = "b2-v1"


def validate_path(path: str) -> None:
    parts = path.split("/")
    if (any(part in {"", ".", ".."} for part in parts)
            or any(char in path for char in "\\:\r\n\x00")
            or PurePosixPath(path).is_absolute()):
        raise ValueError(f"invalid corpus path: {path!r}")


def digest(records: list[tuple[str, str]]) -> str:
    """Preserve the historical B2 path/hash serialization."""
    paths = set()
    for path, sha in records:
        validate_path(path)
        if path in paths or not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise ValueError(f"duplicate corpus path or invalid digest: {path}")
        paths.add(path)
    return hashlib.sha256("\n".join(f"{p} {h}" for p, h in sorted(records)).encode()).hexdigest()


@dataclass(frozen=True)
class CorpusPin:
    version: str
    count: int
    sha256: str

    def validate(self, records: list[tuple[str, str]]) -> str:
        actual = digest(records)
        if len(records) != self.count or actual != self.sha256:
            raise ValueError(f"{self.version} corpus differs from reviewed pin: "
                             f"{len(records)} files, {actual}")
        return actual

    def validate_index(self, meta: dict, revision: str) -> None:
        version = meta.get("corpus_version", LEGACY_VERSION)
        if (version != self.version
                or meta.get("corpus_manifest_sha256") != self.sha256
                or not re.fullmatch(r"[0-9a-f]{40}", revision)
                or meta.get("source_revision") != revision
                or meta.get("source_worktree_dirty") != "0"):
            raise ValueError("index does not match the pinned corpus and clean source revision")


# Admit additional versions by independent review of their path/byte manifest.
# Releases and benchmark outputs never supply their own trusted expected digest.
PINS = {
    LEGACY_VERSION: CorpusPin(LEGACY_VERSION, 130,
        "6319a0a6bb8a73068c811074a972de7d37cb3182b7b4fa70a1b715b5aeb41e99"),
}


def select(version: str) -> CorpusPin:
    try:
        return PINS[version]
    except KeyError as exc:
        raise ValueError(f"unknown corpus version: {version}") from exc


def clean_revision(root: Path) -> str:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", "-C", str(root), *args],
                                       encoding="utf-8").strip()

    revision = git("rev-parse", "HEAD")
    if git("status", "--porcelain"):
        raise ValueError("corpus provenance requires a clean checkout")
    return revision
