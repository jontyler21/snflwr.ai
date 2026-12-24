"""Backup files with readable chats and notes are encrypted, whole or not at all."""

import stat

import pytest

import storage.sealed_file as sealed
from storage.sealed_file import (
    SealedFileError,
    SealedReader,
    SealedWriter,
    check_sealed_file,
)

KEY = "k" * 43 + "="
CHUNK = 64


@pytest.fixture(autouse=True)
def small_chunks(monkeypatch):
    monkeypatch.setattr(sealed, "_CHUNK_SIZE", CHUNK)


def _seal(tmp_path, content, name="sealed", step=50):
    with SealedWriter(tmp_path / name, KEY) as out:
        for start in range(0, len(content), step):
            out.write(content[start : start + step])
    return tmp_path / name


def _open(path, key=KEY):
    with SealedReader(path, key) as sealed:
        return sealed.read()


@pytest.mark.parametrize("size", [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, 3 * CHUNK])
@pytest.mark.parametrize("step", [7, CHUNK, 1000])
def test_round_trip(tmp_path, size, step):
    content = bytes(i % 251 for i in range(size))
    path = _seal(tmp_path, content, step=step)
    assert _open(path) == content
    check_sealed_file(path, KEY)


def test_content_is_not_readable_and_the_file_is_private(tmp_path):
    path = _seal(tmp_path, b"my dog is called Biscuit" * 20)
    assert b"Biscuit" not in path.read_bytes()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_same_content_never_encrypts_the_same_way(tmp_path):
    first, second = (_seal(tmp_path, b"same", name).read_bytes() for name in "ab")
    assert first[HEADER:] != second[HEADER:]


def test_a_write_that_fails_halfway_leaves_a_file_that_does_not_open(tmp_path):
    with pytest.raises(OSError, match="disk full"):
        with SealedWriter(tmp_path / "sealed", KEY) as out:
            out.write(b"x" * 3 * CHUNK)
            raise OSError("disk full")
    with pytest.raises(SealedFileError):
        check_sealed_file(tmp_path / "sealed", KEY)


HEADER, SEALED_CHUNK = 32, CHUNK + 16


@pytest.mark.parametrize(
    "damage",
    [
        pytest.param(lambda b: b[:-1], id="last byte missing"),
        pytest.param(lambda b: b[: HEADER + SEALED_CHUNK], id="cut at a chunk boundary"),
        pytest.param(lambda b: b[:HEADER], id="only the header"),
        pytest.param(lambda b: b + b[-SEALED_CHUNK:], id="chunk appended"),
        pytest.param(
            lambda b: b[:HEADER]
            + b[HEADER + SEALED_CHUNK : HEADER + 2 * SEALED_CHUNK]
            + b[HEADER : HEADER + SEALED_CHUNK]
            + b[HEADER + 2 * SEALED_CHUNK :],
            id="chunks swapped",
        ),
        pytest.param(lambda b: b[:20] + bytes([b[20] ^ 1]) + b[21:], id="salt changed"),
        pytest.param(lambda b: b[:-20] + bytes([b[-20] ^ 1]) + b[-19:], id="bit flipped"),
        pytest.param(lambda b: b"PK" + b[2:], id="not a sealed file"),
        pytest.param(lambda b: b"", id="empty"),
    ],
)
def test_damage_is_refused(tmp_path, damage):
    path = _seal(tmp_path, bytes(range(200)) + b"x" * 40)
    path.write_bytes(damage(path.read_bytes()))
    with pytest.raises(SealedFileError):
        check_sealed_file(path, KEY)
    with pytest.raises(SealedFileError):
        _open(path)


def test_another_key_is_refused_and_the_way_out_is_named(tmp_path):
    with pytest.raises(SealedFileError, match="restore the snflwr_key_"):
        check_sealed_file(_seal(tmp_path, b"text"), "z" * 43 + "=")
