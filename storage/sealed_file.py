# storage/sealed_file.py
"""
Authenticated encryption for backup files that hold readable personal data.

snflwr.ai's own database encrypts names, emails and chats itself. Open WebUI's
database and the Study Vault do not, so a backup of them would be a readable copy of
children's chats and notes. Such files are sealed with a key derived from the master
key. Backups carry the master key locked with MASTER_KEY_PASSPHRASE
(storage/key_backup.py), so nothing else has to be kept to open them.

Format, all integers big-endian:

    magic (16) | salt (16) | then per chunk: AES-256-GCM(chunk of up to 1 MiB)

Each file has its own key: HKDF-SHA256(master key, salt). A chunk's nonce is its
number (11 bytes) and a last-chunk flag (1 byte), and the header is authenticated
with every chunk. Changed, reordered, missing or appended chunks therefore fail to
open, and so does a file cut off at a chunk boundary. Both directions are streams, so
nothing readable has to be written to disk on the way and large files need little memory.
"""

import io
import os
import secrets
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

SUFFIX = ".sealed"

_MAGIC = b"snflwr-sealed-1\n"
_SALT_SIZE = 16
_CHUNK_SIZE = 1024 * 1024
_TAG_SIZE = 16


class SealedFileError(Exception):
    """The file could not be opened. Safe to show an operator."""


def _cipher(master_key: str, salt: bytes) -> AESGCM:
    return AESGCM(
        HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            info=b"snflwr.ai sealed backup file v1",
        ).derive(master_key.encode("ascii"))
    )


def _nonce(number: int, last: bool) -> bytes:
    return number.to_bytes(11, "big") + (b"\x01" if last else b"\x00")


class SealedWriter(io.RawIOBase):
    """Encrypts what is written to it into a new file that only its owner can read.

    The file is complete only after a normal `close()`. Used as a context manager, an
    exception inside the block leaves the file without its end, so it never opens.
    """

    def __init__(self, path: Path, master_key: str):
        super().__init__()
        salt = secrets.token_bytes(_SALT_SIZE)
        self._header = _MAGIC + salt
        self._cipher = _cipher(master_key, salt)
        self._number = 0
        self._pending = bytearray()
        self._file = os.fdopen(
            os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
        )
        self._file.write(self._header)

    def writable(self) -> bool:
        return True

    def write(self, data) -> int:
        self._pending += data
        # A full chunk waits until more follows: only then is it known not to be last.
        while len(self._pending) > _CHUNK_SIZE:
            self._write_chunk(bytes(self._pending[:_CHUNK_SIZE]), last=False)
            del self._pending[:_CHUNK_SIZE]
        return len(data)

    def _write_chunk(self, chunk: bytes, last: bool) -> None:
        nonce = _nonce(self._number, last)
        self._file.write(self._cipher.encrypt(nonce, chunk, self._header))
        self._number += 1

    def close(self) -> None:
        if self.closed:
            return
        try:
            if not self._file.closed:
                self._write_chunk(bytes(self._pending), last=True)
                self._file.flush()
                os.fsync(self._file.fileno())
        finally:
            self._file.close()
            super().close()

    def __exit__(self, exc_type, exc, traceback) -> None:
        if exc_type is not None:
            self._file.close()
        self.close()


class SealedReader(io.RawIOBase):
    """Decrypts a sealed file. It only ever returns authenticated content.

    A damaged or cut-off file raises SealedFileError at the damage, so whoever does not
    read to the end must call `finish()` before trusting that nothing is missing.
    """

    def __init__(self, path: Path, master_key: str):
        super().__init__()
        self._name = path.name
        self._file = open(path, "rb")
        self._header = self._file.read(len(_MAGIC) + _SALT_SIZE)
        if (
            not self._header.startswith(_MAGIC)
            or len(self._header) != len(_MAGIC) + _SALT_SIZE
        ):
            self._file.close()
            raise SealedFileError(f"{path.name} is not a sealed backup file")
        self._cipher = _cipher(master_key, self._header[len(_MAGIC) :])
        self._number = 0
        self._sealed = self._file.read(_CHUNK_SIZE + _TAG_SIZE)
        self._opened = b""
        self._last_read = False

    def readable(self) -> bool:
        return True

    def _next_chunk(self) -> None:
        following = self._file.read(_CHUNK_SIZE + _TAG_SIZE)
        nonce = _nonce(self._number, not following)
        try:
            self._opened = self._cipher.decrypt(nonce, self._sealed, self._header)
        except InvalidTag as exc:
            raise SealedFileError(
                f"{self._name} does not open: it is damaged or incomplete, or it was "
                "made with a different encryption key. On a new server, restore the "
                "snflwr_key_*.locked file of the same backup first"
            ) from exc
        self._sealed = following
        self._number += 1
        self._last_read = not following

    def readinto(self, buffer) -> int:
        while not self._opened and not self._last_read:
            self._next_chunk()
        count = min(len(buffer), len(self._opened))
        buffer[:count] = self._opened[:count]
        self._opened = self._opened[count:]
        return count

    def finish(self) -> None:
        """Read whatever is left, which proves that the file is whole."""
        while not self._last_read:
            self._next_chunk()
        self._opened = b""

    def close(self) -> None:
        self._file.close()
        super().close()


def check_sealed_file(path: Path, master_key: str) -> None:
    """Raise SealedFileError unless the whole file opens with this key."""
    with SealedReader(path, master_key) as sealed:
        sealed.finish()
