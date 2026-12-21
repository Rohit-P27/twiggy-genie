"""Automated safety, integrity, and idempotency tests for dataset extraction."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import stat
import sys
import warnings
import zipfile
import zlib
from pathlib import Path
from types import ModuleType

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPT_PATH = _REPO_ROOT / "scripts" / "extract_dataset.py"


def _load_extractor() -> ModuleType:
    """Load scripts/extract_dataset.py directly without requiring package scaffolding."""
    spec = importlib.util.spec_from_file_location("extract_dataset", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


EXTRACTOR = _load_extractor()

SYNTHETIC_FILES: dict[str, bytes] = {
    "twiggy_genie_v1/README.md": b"# Synthetic Dataset\n",
    "twiggy_genie_v1/restaurants.json": b'[{"id": "R001"}]\n',
    "twiggy_genie_v1/restaurants.csv": b"id\nR001\n",
    "twiggy_genie_v1/dishes.json": b'[{"id": "D0001"}]\n',
    "twiggy_genie_v1/dishes.csv": b"id\nD0001\n",
    "twiggy_genie_v1/intents.json": b'[{"id": 1}]\n',
}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def _write_zip(
    zip_path: Path,
    entries: list[tuple[str | zipfile.ZipInfo, bytes]],
) -> str:
    """Create a synthetic ZIP archive and return its uppercase SHA-256 digest."""
    with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for entry, data in entries:
            zf.writestr(entry, data)
    return _sha256(zip_path.read_bytes())


def _write_valid_zip(zip_path: Path) -> str:
    return _write_zip(zip_path, list(SYNTHETIC_FILES.items()))


def test_valid_archive_extracts_all_files_and_matches_hashes(tmp_path: Path) -> None:
    archive = tmp_path / "twiggy_genie_v1.zip"
    dest = tmp_path / "extracted" / "twiggy_genie_v1"
    manifest = tmp_path / "reports" / "manifest.json"
    archive_hash = _write_valid_zip(archive)

    result = EXTRACTOR.extract_dataset(
        archive,
        dest,
        expected_sha256=archive_hash,
        manifest_path=manifest,
        repo_root=tmp_path,
    )

    assert result.overall_status == "passed"
    assert result.extraction_status == "extracted_and_verified"
    assert result.actual_member_count == 6
    assert len(result.files) == 6
    assert manifest.is_file()

    manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
    assert manifest_data["archive_sha256"] == archive_hash
    assert manifest_data["overall_status"] == "passed"
    assert manifest_data["extraction_destination"] == "extracted/twiggy_genie_v1"

    for archive_name, content in SYNTHETIC_FILES.items():
        rel_name = archive_name.removeprefix("twiggy_genie_v1/")
        extracted = dest / rel_name
        assert extracted.is_file()
        assert extracted.read_bytes() == content
        assert _sha256(extracted.read_bytes()) == _sha256(content)

    # Confirm source archive remained byte-for-byte unchanged.
    assert _sha256(archive.read_bytes()) == archive_hash


def test_repeated_extraction_is_idempotent_without_rewriting(tmp_path: Path) -> None:
    archive = tmp_path / "twiggy_genie_v1.zip"
    dest = tmp_path / "extracted"
    archive_hash = _write_valid_zip(archive)

    first = EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)
    assert first.extraction_status == "extracted_and_verified"

    readme_path = dest / "README.md"
    before_stat = readme_path.stat()

    second = EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)
    assert second.extraction_status == "already_extracted_verified"
    after_stat = readme_path.stat()
    assert after_stat.st_mtime_ns == before_stat.st_mtime_ns
    assert after_stat.st_ino == before_stat.st_ino


def test_verify_only_does_not_create_destination_or_manifest(tmp_path: Path) -> None:
    archive = tmp_path / "twiggy_genie_v1.zip"
    dest = tmp_path / "extracted"
    manifest = tmp_path / "reports" / "manifest.json"
    archive_hash = _write_valid_zip(archive)

    result = EXTRACTOR.extract_dataset(
        archive,
        dest,
        expected_sha256=archive_hash,
        verify_only=True,
        manifest_path=manifest,
    )

    assert result.mode == "verify-only"
    assert result.extraction_status == "not_extracted"
    assert not dest.exists()
    assert not manifest.exists()


def test_wrong_archive_sha256_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "twiggy_genie_v1.zip"
    dest = tmp_path / "extracted"
    _write_valid_zip(archive)

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="Archive SHA-256 mismatch"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256="0" * 64)

    assert not dest.exists()


def test_corrupted_zip_archive_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "corrupt.zip"
    dest = tmp_path / "extracted"
    payload = b"not a valid zip file"
    archive.write_bytes(payload)

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="Corrupted or invalid ZIP"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=_sha256(payload))


def test_corrupted_member_crc_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "bad_crc.zip"
    dest = tmp_path / "extracted"
    _write_valid_zip(archive)

    # Flip a byte inside the compressed payload of the first file to corrupt its CRC.
    raw = bytearray(archive.read_bytes())
    raw[60] ^= 0xFF
    archive.write_bytes(raw)
    new_hash = _sha256(bytes(raw))

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="CRC|Corrupted"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=new_hash)


@pytest.mark.parametrize(
    "exc_to_raise",
    [
        zlib.error("Error -3 while decompressing data"),
        zipfile.BadZipFile("Truncated deflate stream"),
    ],
)
def test_crc_verification_exception_is_wrapped(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exc_to_raise: Exception,
) -> None:
    archive = tmp_path / "twiggy_genie_v1.zip"
    dest = tmp_path / "extracted"
    archive_hash = _write_valid_zip(archive)

    def _raise_in_testzip(self: zipfile.ZipFile) -> str | None:
        raise exc_to_raise

    monkeypatch.setattr(zipfile.ZipFile, "testzip", _raise_in_testzip)

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="ZIP CRC verification failed"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)

    assert not dest.exists()


def test_crc_verification_does_not_swallow_unexpected_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "twiggy_genie_v1.zip"
    dest = tmp_path / "extracted"
    archive_hash = _write_valid_zip(archive)

    def _raise_unexpected(self: zipfile.ZipFile) -> str | None:
        raise ValueError("unexpected bug")

    monkeypatch.setattr(zipfile.ZipFile, "testzip", _raise_unexpected)

    with pytest.raises(ValueError, match="unexpected bug"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)


def test_missing_expected_member_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "missing.zip"
    dest = tmp_path / "extracted"
    entries = [(k, v) for k, v in SYNTHETIC_FILES.items() if not k.endswith("intents.json")]
    archive_hash = _write_zip(archive, entries)

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="Missing expected archive member"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)


def test_unexpected_member_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "extra.zip"
    dest = tmp_path / "extracted"
    entries = [*SYNTHETIC_FILES.items(), ("twiggy_genie_v1/extra.txt", b"surprise")]
    archive_hash = _write_zip(archive, entries)

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="Unexpected archive member"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)


def test_duplicate_member_path_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "dup.zip"
    dest = tmp_path / "extracted"
    entries = [*SYNTHETIC_FILES.items(), ("twiggy_genie_v1/README.md", b"duplicate")]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        archive_hash = _write_zip(archive, entries)

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="Duplicate archive member path"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)


def test_case_insensitive_duplicate_member_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "case_dup.zip"
    dest = tmp_path / "extracted"
    entries = [*SYNTHETIC_FILES.items(), ("twiggy_genie_v1/readme.md", b"duplicate")]
    archive_hash = _write_zip(archive, entries)

    with pytest.raises(
        EXTRACTOR.DatasetIntegrityError,
        match="Duplicate normalized destination path",
    ):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)


def test_encrypted_member_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "encrypted.zip"
    dest = tmp_path / "extracted"
    _write_valid_zip(archive)

    # ZipFile.writestr() clears flag_bits, so set bit 0 (encrypted) directly in
    # the ZIP local file header (PK\x03\x04) and central directory header (PK\x01\x02).
    raw = bytearray(archive.read_bytes())
    local_idx = raw.index(b"PK\x03\x04")
    raw[local_idx + 6] |= 0x01
    cd_idx = raw.index(b"PK\x01\x02")
    raw[cd_idx + 8] |= 0x01
    archive.write_bytes(raw)
    archive_hash = _sha256(bytes(raw))

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="Encrypted archive member"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)


def test_backslash_archive_member_path_is_rejected(tmp_path: Path) -> None:
    dest = tmp_path / "extracted"
    # Direct check verifies the explicit backslash guard (needed on POSIX where
    # stdlib zipfile does not normalize '\\' to '/' while reading).
    info = zipfile.ZipInfo("twiggy_genie_v1/evil.txt")
    info.filename = "twiggy_genie_v1\\evil.txt"
    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="Backslash path"):
        EXTRACTOR._validate_member_path(info, dest)

    # End-to-end check confirms a patched backslash entry is rejected regardless
    # of platform-specific zipfile path normalization.
    archive = tmp_path / "backslash.zip"
    entries = [*SYNTHETIC_FILES.items(), ("twiggy_genie_v1/evil.txt", b"payload")]
    _write_zip(archive, entries)
    raw = archive.read_bytes().replace(b"twiggy_genie_v1/evil.txt", b"twiggy_genie_v1\\evil.txt")
    archive.write_bytes(raw)
    archive_hash = _sha256(raw)

    with pytest.raises(EXTRACTOR.DatasetIntegrityError):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)

    assert not dest.exists()


def test_invalid_utf8_member_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "bad_utf8.zip"
    dest = tmp_path / "extracted"
    entries = [
        (k, b"\xff\xfe\x80invalid" if k.endswith("README.md") else v)
        for k, v in SYNTHETIC_FILES.items()
    ]
    archive_hash = _write_zip(archive, entries)

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="not valid UTF-8"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)

    assert not dest.exists()


def test_existing_missing_file_is_detected(tmp_path: Path) -> None:
    archive = tmp_path / "twiggy_genie_v1.zip"
    dest = tmp_path / "extracted"
    archive_hash = _write_valid_zip(archive)

    EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)
    (dest / "intents.json").unlink()

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="Missing extracted file"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)


@pytest.mark.parametrize(
    ("bad_path", "error_pattern"),
    [
        ("../evil.txt", "Path traversal"),
        ("twiggy_genie_v1/../../evil.txt", "Path traversal"),
        ("/etc/passwd", "Absolute path"),
        ("C:/Windows/evil.txt", "Windows drive-prefixed"),
        ("C:evil.txt", "Windows drive-prefixed"),
    ],
)
def test_unsafe_archive_member_paths_are_rejected(
    tmp_path: Path,
    bad_path: str,
    error_pattern: str,
) -> None:
    archive = tmp_path / "unsafe.zip"
    dest = tmp_path / "extracted"
    entries = [*SYNTHETIC_FILES.items(), (bad_path, b"payload")]
    archive_hash = _write_zip(archive, entries)

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match=error_pattern):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)

    assert not dest.exists()


def test_symlink_archive_entry_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "symlink.zip"
    dest = tmp_path / "extracted"
    link_info = zipfile.ZipInfo("twiggy_genie_v1/link")
    link_info.create_system = 3  # Unix
    link_info.external_attr = (stat.S_IFLNK | 0o777) << 16
    entries = [*SYNTHETIC_FILES.items(), (link_info, b"/etc/passwd")]
    archive_hash = _write_zip(archive, entries)

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="Symlink archive member"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)


def test_destination_escape_helper_rejects_outside_path(tmp_path: Path) -> None:
    dest = tmp_path / "extracted"
    outside = tmp_path / "outside.txt"

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="escapes extraction destination"):
        EXTRACTOR._ensure_within_directory(outside, dest, "twiggy_genie_v1/README.md")


def test_symlink_destination_escape_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "twiggy_genie_v1.zip"
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    dest = tmp_path / "extracted_link"
    archive_hash = _write_valid_zip(archive)

    try:
        os.symlink(outside_dir, dest, target_is_directory=True)
    except OSError:
        pytest.skip("OS policy does not permit creating symlinks in this environment.")

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="is a symlink"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)


def test_symlinked_parent_directory_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "twiggy_genie_v1.zip"
    archive_hash = _write_valid_zip(archive)

    parent_dir = tmp_path / "parent"
    parent_dir.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    sentinel = outside_dir / "keep.txt"
    sentinel.write_bytes(b"original")

    symlinked_parent = parent_dir / "linked"
    try:
        os.symlink(outside_dir, symlinked_parent, target_is_directory=True)
    except OSError:
        pytest.skip("OS policy does not permit creating symlinks in this environment.")

    dest = symlinked_parent / "twiggy_genie_v1"

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="is a symlink"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)

    assert sorted(p.name for p in outside_dir.iterdir()) == ["keep.txt"]
    assert sentinel.read_bytes() == b"original"


def test_existing_modified_file_is_detected_and_not_overwritten(tmp_path: Path) -> None:
    archive = tmp_path / "twiggy_genie_v1.zip"
    dest = tmp_path / "extracted"
    archive_hash = _write_valid_zip(archive)

    EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)
    readme_path = dest / "README.md"
    tampered = b"TAMPERED CONTENT\n"
    readme_path.write_bytes(tampered)

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="Extracted file mismatch"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)

    # Confirm the extractor did NOT silently overwrite the modified file.
    assert readme_path.read_bytes() == tampered


def test_existing_extra_file_in_destination_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "twiggy_genie_v1.zip"
    dest = tmp_path / "extracted"
    archive_hash = _write_valid_zip(archive)

    EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)
    (dest / "stray.txt").write_bytes(b"extra")

    with pytest.raises(EXTRACTOR.DatasetIntegrityError, match="Unexpected extra file"):
        EXTRACTOR.extract_dataset(archive, dest, expected_sha256=archive_hash)


def test_cli_returns_nonzero_on_failure(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.zip"
    exit_code = EXTRACTOR.main(["--archive", str(missing), "--verify-only"])
    assert exit_code == 1
