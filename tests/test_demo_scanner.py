"""Tests for corrupt/incomplete demo handling and archive extraction."""

import gzip
from pathlib import Path

import pytest

from app.demo_scanner import DemoScanError, decompress_if_needed, parse_demo_file, scan_folder


def test_empty_file_raises_friendly_error(tmp_path: Path):
    empty = tmp_path / "empty.dem"
    empty.write_bytes(b"")
    with pytest.raises(DemoScanError, match="пуст"):
        parse_demo_file(empty, use_cache=False)


def test_corrupt_header_raises_friendly_error(tmp_path: Path):
    bad = tmp_path / "corrupt.dem"
    bad.write_bytes(b"NOT_A_VALID_CS2_DEMO_FILE")
    with pytest.raises(DemoScanError, match="заголовок|не похож"):
        parse_demo_file(bad, use_cache=False)


def test_corrupt_gzip_archive_raises_error(tmp_path: Path):
    bad_gz = tmp_path / "broken.dem.gz"
    bad_gz.write_bytes(b"\x1f\x8b\x08\x00corrupted")
    with pytest.raises(DemoScanError, match="архив"):
        decompress_if_needed(bad_gz, cache_dir=tmp_path / "cache")


def test_valid_gzip_extracts_to_cache(tmp_path: Path):
    payload = b"PBDEMS2\x00fake_body"
    gz_path = tmp_path / "sample.dem.gz"
    with gzip.open(gz_path, "wb") as f:
        f.write(payload)
    out = decompress_if_needed(gz_path, cache_dir=tmp_path / "cache")
    assert out.exists()
    assert out.read_bytes() == payload


def test_scan_folder_skips_corrupt_files(tmp_path: Path):
    (tmp_path / "bad.dem").write_bytes(b"garbage")
    (tmp_path / "empty.dem").write_bytes(b"")
    result = scan_folder(tmp_path)
    assert result["demos"] == []
    assert len(result["errors"]) == 2
