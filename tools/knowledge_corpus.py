"""Reviewed corpus identities shared by release, index, and evaluation gates."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

LEGACY_VERSION = "b2-v1"
SOURCE_MARKER = Path("knowledge/CORPUS-VERSION")


class CorpusIntegrityError(RuntimeError):
    """Source or index provenance failed verification."""


def source_version(root: Path) -> str | None:
    marker = root / SOURCE_MARKER
    metadata = root / "RELEASE-METADATA.json"
    declared = marker.read_text(encoding="utf-8").strip() if marker.exists() else None
    packaged = (json.loads(metadata.read_text(encoding="utf-8"))
                .get("knowledge_corpus_version") if metadata.exists() else None)
    if declared is not None and packaged is not None and declared != packaged:
        raise ValueError("source and release corpus versions disagree")
    version = declared if declared is not None else packaged
    if version is not None:
        select(version)
    return version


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
        key = unicodedata.normalize("NFC", path).casefold()
        if key in paths or not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise ValueError(f"duplicate corpus path or invalid digest: {path}")
        paths.add(key)
    return hashlib.sha256("\n".join(f"{p} {h}" for p, h in sorted(records)).encode()).hexdigest()


@dataclass(frozen=True)
class CorpusPin:
    version: str
    count: int
    sha256: str
    retrieval_sha256: str | None = None
    index_settings: tuple[tuple[str, str], ...] = ()

    def validate(self, records: list[tuple[str, str]]) -> str:
        actual = digest(records)
        if len(records) != self.count or actual != self.sha256:
            raise ValueError(f"{self.version} corpus differs from reviewed pin: "
                             f"{len(records)} files, {actual}")
        return actual

    def validate_retrieval_inputs(self, root: Path) -> None:
        if self.version == LEGACY_VERSION:
            return
        if source_version(root) != self.version or not self.retrieval_sha256:
            raise ValueError("nonlegacy corpus requires a reviewed retrieval-input pin and source marker")
        files = [SOURCE_MARKER, Path("knowledge/index.json")]
        game = root / "data/game"
        files.extend(path.relative_to(root) for path in game.rglob("*") if path.is_file())
        records = []
        for rel in files:
            path = root / rel
            if path.resolve() != root.resolve() / rel:
                raise ValueError(f"retrieval input is a filesystem alias: {rel}")
            records.append((rel.as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()))
        if digest(records) != self.retrieval_sha256:
            raise ValueError("retrieval inputs differ from the reviewed pin")

    def validate_index(self, meta: dict, revision: str) -> None:
        if self.version != LEGACY_VERSION and not self.index_settings:
            raise ValueError("nonlegacy corpus has no reviewed index settings")
        if any(meta.get(key) != value for key, value in self.index_settings):
            raise ValueError("index settings differ from the reviewed corpus pin")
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
    "canonical-en-v1": CorpusPin(
        "canonical-en-v1", 130,
        "8aa27936607e31554a28fe8f02038eb817e14c560d2a9126ba3e2a88796c42a2",
        "2a9f2e4b7a925baa2abff2550fa212860b55a18f54c81d880ab33a153b61eef5",
        (("schema_version", "2"),
         ("chunker_version", "kb-chunker-v3"),
         ("embedding_model", "BAAI/bge-small-zh-v1.5"),
         ("embedding_dimensions", "512"),
         ("data_record_text_version", "record-content-v2"))),
    "canonical-en-v2": CorpusPin(
        "canonical-en-v2", 130,
        "4adc48d2407a54ece95c2d2de1df0c44915d4ea6ee91791ec6618ee79c1aced3",
        "8cb82d7af2dbf840fae1317f80f37e63b50c375489f74c6372e1c135aeb9205c",
        (("schema_version", "2"),
         ("chunker_version", "kb-chunker-v3"),
         ("embedding_model", "BAAI/bge-small-zh-v1.5"),
         ("embedding_dimensions", "512"),
         ("data_record_text_version", "record-content-v2"))),
    "canonical-en-v3": CorpusPin(
        "canonical-en-v3", 130,
        "9d4977ff838ca65edec8d6c4567f9fbbdfb79c88e7f56a35c302f97fcd776e67",
        "3e0d4134f3db34bb5f7983b6d6ce70d16c7cf254fb8a14568e54f7350e27c3ab",
        (("schema_version", "2"),
         ("chunker_version", "kb-chunker-v3"),
         ("embedding_model", "BAAI/bge-small-zh-v1.5"),
         ("embedding_dimensions", "512"),
         ("data_record_text_version", "record-content-v2"))),
    "canonical-en-v4": CorpusPin(
        "canonical-en-v4", 130,
        "cdcaa759f4c5b49a7b4f399b4b6761e12b4be0152784500f11aaf90396fc7c9f",
        "a1b46271f12d2139ba22e1fb2a8611a042e435e74f2bc4bae38c718163ab182d",
        (("schema_version", "2"),
         ("chunker_version", "kb-chunker-v3"),
         ("embedding_model", "BAAI/bge-small-zh-v1.5"),
         ("embedding_dimensions", "512"),
         ("data_record_text_version", "record-content-v2"))),
    "canonical-en-v5": CorpusPin(
        "canonical-en-v5", 130,
        "2525cec02033887f068076b1fdc7a3b28bad3332377dff40cfc9ae7e401c07fa",
        "599b9ba6c18e32d5055f0cd5ab02c2a50b27b725d3b3fdf9b41833c95303c53a",
        (("schema_version", "2"),
         ("chunker_version", "kb-chunker-v3"),
         ("embedding_model", "BAAI/bge-small-zh-v1.5"),
         ("embedding_dimensions", "512"),
         ("data_record_text_version", "record-content-v2"))),
    "canonical-en-v6": CorpusPin(
        "canonical-en-v6", 130,
        "152d3f990c1a44fdf740398f044bccf38a2b574153ddfe87042b2f2125a933aa",
        "98b8a63067bf3dccd55d79b3cd55a16ce56ad15d59e87082dcb9099f82f62153",
        (("schema_version", "2"),
         ("chunker_version", "kb-chunker-v4"),
         ("embedding_model", "BAAI/bge-small-zh-v1.5"),
         ("embedding_dimensions", "512"),
         ("data_record_text_version", "record-content-v2"))),
}


def legacy_only() -> bool:
    """Allow unversioned development compatibility before any second version is admitted."""
    return set(PINS) == {LEGACY_VERSION}


def select(version: str) -> CorpusPin:
    try:
        return PINS[version]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"unknown corpus version: {version}") from exc


def clean_revision(root: Path) -> str:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", "-C", str(root), *args],
                                       encoding="utf-8").strip()

    try:
        revision = git("rev-parse", "HEAD")
        if git("status", "--porcelain"):
            raise ValueError("corpus provenance requires a clean checkout")
    except subprocess.CalledProcessError as exc:
        raise ValueError("corpus provenance requires a readable Git checkout") from exc
    return revision
