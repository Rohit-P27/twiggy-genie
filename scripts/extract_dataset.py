"""Safe, deterministic, and idempotent dataset extractor and integrity verifier.

Validates the official Twiggy Genie ZIP archive before writing any file,
rejects unsafe archive members, avoids ZipFile.extractall(), verifies SHA-256
digests after extraction, and optionally emits a JSON integrity manifest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import zipfile
import zlib
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

MANIFEST_SCHEMA_VERSION = "1.0.0"
DATASET_NAME = "twiggy_genie_v1"
DATASET_VERSION = "v1"
ARCHIVE_PREFIX = f"{DATASET_NAME}/"
EXPECTED_ARCHIVE_SHA256 = "C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F"

EXPECTED_MEMBERS: frozenset[str] = frozenset(
    {
        f"{ARCHIVE_PREFIX}README.md",
        f"{ARCHIVE_PREFIX}restaurants.json",
        f"{ARCHIVE_PREFIX}restaurants.csv",
        f"{ARCHIVE_PREFIX}dishes.json",
        f"{ARCHIVE_PREFIX}dishes.csv",
        f"{ARCHIVE_PREFIX}intents.json",
    }
)

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_FILE_TYPES = {
    ".md": "markdown",
    ".json": "json",
    ".csv": "csv",
}
_READ_CHUNK_SIZE = 65536


class DatasetIntegrityError(Exception):
    """Raised when archive verification, safety checks, or extraction fail."""


@dataclass(frozen=True)
class MemberRecord:
    """Verified metadata and digest for a single archive member."""

    archive_path: str
    relative_path: str
    file_type: str
    uncompressed_size: int
    compressed_size: int
    crc32: str
    sha256: str
    utf8_valid: bool
    verification_status: str


@dataclass(frozen=True)
class ExtractionResult:
    """Structured summary returned by extraction or verification-only runs."""

    manifest_schema_version: str
    dataset_name: str
    dataset_version: str
    archive_filename: str
    archive_sha256: str
    archive_size_bytes: int
    verified_at_utc: str
    extraction_destination: str
    mode: str
    expected_member_count: int
    actual_member_count: int
    extraction_status: str
    overall_status: str
    files: list[MemberRecord]


def sha256_bytes(data: bytes) -> str:
    """Return the uppercase hexadecimal SHA-256 digest for raw bytes."""
    return hashlib.sha256(data).hexdigest().upper()


def sha256_file(path: Path) -> str:
    """Compute the uppercase hexadecimal SHA-256 digest of a file via streaming."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_READ_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _is_symlink_info(info: zipfile.ZipInfo) -> bool:
    """Return True if a ZIP member carries Unix symlink mode bits."""
    # Upper 16 bits of external_attr store Unix st_mode when created on POSIX.
    return stat.S_ISLNK(info.external_attr >> 16)


def _is_encrypted_info(info: zipfile.ZipInfo) -> bool:
    """Return True if the ZIP general-purpose bit flag marks entry encrypted."""
    return bool(info.flag_bits & 0x1)


def _ensure_within_directory(target: Path, root: Path, raw_name: str) -> None:
    """Ensure a resolved destination path stays strictly inside `root`."""
    resolved_root = root.resolve()
    resolved_target = target.resolve()
    try:
        resolved_target.relative_to(resolved_root)
    except ValueError as exc:
        raise DatasetIntegrityError(
            f"Archive member '{raw_name}' escapes extraction destination '{resolved_root}'."
        ) from exc

    if resolved_target == resolved_root:
        raise DatasetIntegrityError(
            f"Archive member '{raw_name}' resolves to extraction root directory."
        )


def _is_symlink_or_junction(path: Path) -> bool:
    """Return True if a path is a symlink or Windows directory junction."""
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


def _check_no_symlink_ancestors(dest_root: Path) -> None:
    """Reject symlinked or junctioned directories at or above `dest_root`."""
    # os.path.abspath normalizes syntactically without dereferencing symlinks,
    # unlike Path.resolve(), so symlinked parent directories remain detectable.
    current = Path(os.path.abspath(dest_root))
    while True:
        if _is_symlink_or_junction(current):
            raise DatasetIntegrityError(
                f"Extraction destination path component '{current}' is a symlink; refusing access."
            )
        parent = current.parent
        if parent == current:
            break
        current = parent


def _check_no_symlink_components(target: Path, root: Path) -> None:
    """Reject symlinks along the destination path to prevent symlink-swap writes."""
    _check_no_symlink_ancestors(root)

    relative = target.relative_to(root)
    current = root
    for part in relative.parts:
        current = current / part
        if _is_symlink_or_junction(current):
            raise DatasetIntegrityError(
                f"Existing destination path component '{current}' is a symlink; refusing access."
            )


def _validate_member_path(info: zipfile.ZipInfo, dest_root: Path) -> tuple[str, Path]:
    """Validate a ZIP member's flags and path, returning `(relative_path, target_path)`."""
    raw_name = info.filename

    if _is_encrypted_info(info):
        raise DatasetIntegrityError(f"Encrypted archive member rejected: '{raw_name}'.")
    if _is_symlink_info(info):
        raise DatasetIntegrityError(f"Symlink archive member rejected: '{raw_name}'.")
    if "\x00" in raw_name:
        raise DatasetIntegrityError(f"Archive member contains NUL byte: {raw_name!r}.")
    if "\\" in raw_name:
        raise DatasetIntegrityError(f"Backslash path rejected in archive member: '{raw_name}'.")
    if raw_name.startswith("/"):
        raise DatasetIntegrityError(f"Absolute path rejected in archive member: '{raw_name}'.")
    if _WINDOWS_DRIVE_RE.match(raw_name):
        raise DatasetIntegrityError(
            f"Windows drive-prefixed path rejected in archive member: '{raw_name}'."
        )
    if info.is_dir() or raw_name.endswith("/"):
        raise DatasetIntegrityError(f"Unexpected directory entry in archive: '{raw_name}'.")

    posix_path = PurePosixPath(raw_name)
    if posix_path.is_absolute():
        raise DatasetIntegrityError(f"Absolute path rejected in archive member: '{raw_name}'.")

    parts = posix_path.parts
    if not parts or any(part in {"..", "."} for part in parts):
        raise DatasetIntegrityError(
            f"Path traversal or relative segment rejected in archive member: '{raw_name}'."
        )

    if not raw_name.startswith(ARCHIVE_PREFIX):
        raise DatasetIntegrityError(
            f"Unexpected archive member outside '{ARCHIVE_PREFIX}': '{raw_name}'."
        )

    rel_parts = parts[1:]
    if not rel_parts:
        raise DatasetIntegrityError(f"Archive member has no filename: '{raw_name}'.")

    relative_path = "/".join(rel_parts)
    unverified_target = dest_root.joinpath(*rel_parts)
    _check_no_symlink_components(unverified_target, dest_root)
    _ensure_within_directory(unverified_target, dest_root, raw_name)
    return relative_path, unverified_target


def _validate_archive_and_read_members(
    archive_path: Path,
    dest_root: Path,
    expected_sha256: str,
) -> tuple[int, str, int, list[tuple[MemberRecord, bytes]]]:
    """Validate archive hash, CRC, and all members; return metadata and verified bytes."""
    if not archive_path.is_file():
        raise DatasetIntegrityError(f"Archive not found: '{archive_path}'.")

    archive_size = archive_path.stat().st_size
    actual_archive_sha256 = sha256_file(archive_path)
    normalized_expected = expected_sha256.strip().upper()
    if actual_archive_sha256 != normalized_expected:
        raise DatasetIntegrityError(
            "Archive SHA-256 mismatch: "
            f"expected {normalized_expected}, got {actual_archive_sha256}."
        )

    try:
        zf_ctx = zipfile.ZipFile(archive_path, mode="r")
    except zipfile.BadZipFile as exc:
        raise DatasetIntegrityError(f"Corrupted or invalid ZIP archive: '{archive_path}'.") from exc

    with zf_ctx as zf:
        infos = zf.infolist()
        actual_member_count = len(infos)

        # Validate every member before checking set equality so security threats
        # and duplicates produce explicit, targeted errors.
        seen_raw: set[str] = set()
        seen_norm_lower: set[str] = set()
        validated: list[tuple[zipfile.ZipInfo, str]] = []

        for info in infos:
            if info.filename in seen_raw:
                raise DatasetIntegrityError(f"Duplicate archive member path: '{info.filename}'.")
            seen_raw.add(info.filename)

            relative_path, _ = _validate_member_path(info, dest_root)

            # Case-insensitive check prevents silent collisions on Windows/macOS.
            norm_key = relative_path.lower()
            if norm_key in seen_norm_lower:
                raise DatasetIntegrityError(
                    f"Duplicate normalized destination path: '{relative_path}'."
                )
            seen_norm_lower.add(norm_key)
            validated.append((info, relative_path))

        actual_names = set(seen_raw)
        unexpected = sorted(actual_names - EXPECTED_MEMBERS)
        if unexpected:
            raise DatasetIntegrityError(f"Unexpected archive member(s): {unexpected}.")

        missing = sorted(EXPECTED_MEMBERS - actual_names)
        if missing:
            raise DatasetIntegrityError(f"Missing expected archive member(s): {missing}.")

        try:
            bad_member = zf.testzip()
        except (zipfile.BadZipFile, zlib.error) as exc:
            raise DatasetIntegrityError(f"ZIP CRC verification failed: {exc}") from exc
        if bad_member is not None:
            raise DatasetIntegrityError(f"ZIP CRC check failed for member: '{bad_member}'.")

        records_with_bytes: list[tuple[MemberRecord, bytes]] = []
        for info, relative_path in sorted(validated, key=lambda item: item[1]):
            try:
                content = zf.read(info)
            except (zipfile.BadZipFile, RuntimeError, zlib.error) as exc:
                raise DatasetIntegrityError(
                    f"Failed to read archive member '{info.filename}': {exc}"
                ) from exc

            if len(content) != info.file_size:
                raise DatasetIntegrityError(
                    f"Size mismatch for '{info.filename}': "
                    f"header={info.file_size}, actual={len(content)}."
                )

            try:
                content.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise DatasetIntegrityError(
                    f"Archive member '{info.filename}' is not valid UTF-8."
                ) from exc

            suffix = Path(relative_path).suffix.lower()
            record = MemberRecord(
                archive_path=info.filename,
                relative_path=relative_path,
                file_type=_FILE_TYPES.get(suffix, "unknown"),
                uncompressed_size=info.file_size,
                compressed_size=info.compress_size,
                crc32=f"0x{info.CRC:08x}",
                sha256=sha256_bytes(content),
                utf8_valid=True,
                verification_status="archive_verified",
            )
            records_with_bytes.append((record, content))

    return archive_size, actual_archive_sha256, actual_member_count, records_with_bytes


def _verify_existing_destination(
    dest_root: Path,
    expected_records: list[MemberRecord],
) -> list[MemberRecord]:
    """Verify an existing extraction directory without modifying any file."""
    _check_no_symlink_ancestors(dest_root)
    if not dest_root.is_dir():
        raise DatasetIntegrityError(
            f"Extraction destination exists and is not a directory: '{dest_root}'."
        )

    expected_by_rel = {record.relative_path: record for record in expected_records}
    found_rel_paths: set[str] = set()

    for entry in sorted(dest_root.rglob("*")):
        rel = entry.relative_to(dest_root).as_posix()
        if _is_symlink_or_junction(entry):
            raise DatasetIntegrityError(
                f"Unexpected symlink or junction inside extraction destination: '{rel}'."
            )
        if entry.is_dir():
            raise DatasetIntegrityError(
                f"Unexpected subdirectory inside extraction destination: '{rel}'."
            )
        if not entry.is_file():
            raise DatasetIntegrityError(
                f"Unexpected non-regular file inside extraction destination: '{rel}'."
            )
        found_rel_paths.add(rel)

    extra_files = sorted(found_rel_paths - set(expected_by_rel.keys()))
    if extra_files:
        raise DatasetIntegrityError(
            f"Unexpected extra file(s) in extraction destination: {extra_files}."
        )

    missing_files = sorted(set(expected_by_rel.keys()) - found_rel_paths)
    if missing_files:
        raise DatasetIntegrityError(
            f"Missing extracted file(s) in existing destination: {missing_files}."
        )

    verified_records: list[MemberRecord] = []
    for record in expected_records:
        file_path = dest_root.joinpath(*record.relative_path.split("/"))
        _ensure_within_directory(file_path, dest_root, record.archive_path)
        actual_sha = sha256_file(file_path)
        if actual_sha != record.sha256:
            raise DatasetIntegrityError(
                f"Extracted file mismatch for '{record.relative_path}': "
                f"expected {record.sha256}, got {actual_sha}."
            )
        verified_records.append(
            MemberRecord(
                archive_path=record.archive_path,
                relative_path=record.relative_path,
                file_type=record.file_type,
                uncompressed_size=record.uncompressed_size,
                compressed_size=record.compressed_size,
                crc32=record.crc32,
                sha256=actual_sha,
                utf8_valid=record.utf8_valid,
                verification_status="extracted_verified",
            )
        )

    return verified_records


def _write_verified_files(
    dest_root: Path,
    records_with_bytes: list[tuple[MemberRecord, bytes]],
) -> list[MemberRecord]:
    """Write validated member bytes without calling extractall() and re-verify hashes."""
    dest_root.mkdir(parents=True, exist_ok=True)
    for record, content in records_with_bytes:
        target = dest_root.joinpath(*record.relative_path.split("/"))
        _check_no_symlink_components(target, dest_root)
        _ensure_within_directory(target, dest_root, record.archive_path)
        target.write_bytes(content)

    # Re-read every extracted file from disk to confirm persisted bytes match.
    return _verify_existing_destination(
        dest_root,
        [record for record, _ in records_with_bytes],
    )


def _display_destination(dest_root: Path, repo_root: Path) -> str:
    """Format destination path relative to repo root when possible for portability."""
    try:
        return dest_root.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return dest_root.as_posix()


def extract_dataset(
    archive_path: Path,
    dest_root: Path,
    *,
    expected_sha256: str = EXPECTED_ARCHIVE_SHA256,
    verify_only: bool = False,
    manifest_path: Path | None = None,
    repo_root: Path | None = None,
) -> ExtractionResult:
    """Verify and optionally extract the dataset archive safely and idempotently."""
    resolved_repo = repo_root or Path(__file__).resolve().parents[1]
    _check_no_symlink_ancestors(dest_root)
    archive_size, actual_archive_sha256, actual_member_count, records_with_bytes = (
        _validate_archive_and_read_members(archive_path, dest_root, expected_sha256)
    )
    archive_records = [record for record, _ in records_with_bytes]

    dest_exists = dest_root.exists() or dest_root.is_symlink()
    dest_has_entries = dest_exists and (not dest_root.is_dir() or any(dest_root.iterdir()))

    if verify_only:
        if dest_has_entries or (dest_exists and dest_root.is_symlink()):
            final_records = _verify_existing_destination(dest_root, archive_records)
            extraction_status = "existing_extraction_verified"
        else:
            final_records = archive_records
            extraction_status = "not_extracted"
        mode = "verify-only"
    elif dest_has_entries or (dest_exists and dest_root.is_symlink()):
        final_records = _verify_existing_destination(dest_root, archive_records)
        extraction_status = "already_extracted_verified"
        mode = "extract"
    else:
        final_records = _write_verified_files(dest_root, records_with_bytes)
        extraction_status = "extracted_and_verified"
        mode = "extract"

    result = ExtractionResult(
        manifest_schema_version=MANIFEST_SCHEMA_VERSION,
        dataset_name=DATASET_NAME,
        dataset_version=DATASET_VERSION,
        archive_filename=archive_path.name,
        archive_sha256=actual_archive_sha256,
        archive_size_bytes=archive_size,
        verified_at_utc=datetime.now(UTC).isoformat(),
        extraction_destination=_display_destination(dest_root, resolved_repo),
        mode=mode,
        expected_member_count=len(EXPECTED_MEMBERS),
        actual_member_count=actual_member_count,
        extraction_status=extraction_status,
        overall_status="passed",
        files=final_records,
    )

    if manifest_path is not None and not verify_only:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps(asdict(result), indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
        )

    return result


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for dataset extraction and verification."""
    repo_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description=(
            "Safely verify and extract the official Twiggy Genie dataset ZIP archive "
            "without modifying the source archive."
        )
    )
    parser.add_argument(
        "--archive",
        type=Path,
        default=repo_root / "data" / "raw" / "twiggy_genie_v1.zip",
        help="Path to the source ZIP archive.",
    )
    parser.add_argument(
        "--dest",
        type=Path,
        default=repo_root / "data" / "extracted" / "twiggy_genie_v1",
        help="Destination directory for extracted dataset files.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=repo_root / "data" / "reports" / "dataset_integrity_manifest.json",
        help="Path to write the JSON integrity manifest (skipped in --verify-only mode).",
    )
    parser.add_argument(
        "--expected-sha256",
        type=str,
        default=EXPECTED_ARCHIVE_SHA256,
        help="Expected uppercase/lowercase SHA-256 hex digest of the source archive.",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify the archive and any existing extraction without writing any files.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint returning 0 on success and 1 on verification failure."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        result = extract_dataset(
            archive_path=args.archive,
            dest_root=args.dest,
            expected_sha256=args.expected_sha256,
            verify_only=args.verify_only,
            manifest_path=args.manifest,
        )
    except DatasetIntegrityError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(
        f"OK: {result.dataset_name} | mode={result.mode} | "
        f"status={result.extraction_status} | "
        f"files={len(result.files)}/{result.expected_member_count} | "
        f"archive_sha256={result.archive_sha256}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
