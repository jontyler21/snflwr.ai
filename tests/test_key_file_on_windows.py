"""The key file on Windows, where a file has an access list and no Unix mode.

Windows reports 0o666 for every file that can be written. The app took that for a
key that everybody can read and stopped, so it never started there.
"""

import subprocess
from types import SimpleNamespace

import pytest

from storage import app_data_backup, encryption
from utils import private_files

ME = "S-1-5-21-1-2-3-1001"


class Windows:
    """Answers whoami and icacls the way Windows does."""

    def __init__(self, access_list, icacls_works=True):
        self.access_list = access_list
        self.icacls_works = icacls_works
        self.granted = []

    def run(self, command, **_):
        program = command[0].replace("\\", "/").rsplit("/", 1)[-1]
        if program == "whoami.exe":
            return SimpleNamespace(returncode=0, stdout=f'"pc\\jo","{ME}"\n'.encode())
        assert program == "icacls.exe"
        if "/save" in command:
            target = command[command.index("/save") + 1]
            with open(target, "w", encoding="utf-16-le") as f:
                f.write(f"key\r\n{self.access_list}\r\n")
            return SimpleNamespace(returncode=0, stdout=b"")
        self.granted = command
        return SimpleNamespace(returncode=0 if self.icacls_works else 5, stdout=b"")


@pytest.fixture
def on_windows(monkeypatch):
    def pretend(access_list=f"D:PAI(A;;FA;;;SY)(A;;FA;;;{ME})", **more):
        windows = Windows(access_list, **more)
        monkeypatch.setattr(private_files, "ON_WINDOWS", True)
        monkeypatch.setattr(private_files.subprocess, "run", windows.run)
        # What os.stat says there, whatever os.chmod was asked for.
        monkeypatch.setattr(
            private_files.os, "chmod", lambda path, mode: path.touch(), raising=True
        )
        real_stat = private_files.os.stat
        monkeypatch.setattr(
            private_files, "_mode_of", lambda path: real_stat(path).st_mode | 0o666
        )
        return windows

    return pretend


def test_the_key_is_made_and_read_again(on_windows, tmp_path):
    windows = on_windows()
    first = encryption.EncryptionManager(key_dir=tmp_path)
    sealed = first.encrypt_string("hello")
    assert encryption.EncryptionManager(key_dir=tmp_path).decrypt_string(sealed) == (
        "hello"
    )
    assert "/inheritance:r" in windows.granted
    assert f"*{ME}:F" in windows.granted


@pytest.mark.parametrize(
    "access_list",
    [
        "D:AI(A;ID;FA;;;WD)",  # still inherits, and everyone may read it
        f"D:PAI(A;;FA;;;SY)(A;;FA;;;{ME})(A;;FR;;;BU)",  # so may all users
        "",  # FAT and exFAT: no access list at all
    ],
)
def test_no_key_is_left_that_others_can_read(on_windows, tmp_path, access_list):
    on_windows(access_list)
    with pytest.raises(RuntimeError, match="NTFS"):
        encryption.EncryptionManager(key_dir=tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_no_key_is_left_when_windows_refuses(on_windows, tmp_path):
    on_windows(icacls_works=False)
    with pytest.raises(RuntimeError, match="NTFS"):
        encryption.EncryptionManager(key_dir=tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "access_list",
    [
        f"D:PAI(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;{ME})",
        # Seen on GitHub's machine: LA is the account itself, OW whoever owns the file.
        "D:PAI(A;;FA;;;LA)(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;OW)",
    ],
)
def test_administrators_and_the_owner_may_be_listed(on_windows, tmp_path, access_list):
    """Administrators can take over any file anyway, as root can on Linux."""
    on_windows(access_list)
    encryption.EncryptionManager(key_dir=tmp_path)


def test_a_missing_program_is_a_refusal_too(on_windows, tmp_path, monkeypatch):
    on_windows()

    def missing(*_, **__):
        raise FileNotFoundError("whoami.exe")

    monkeypatch.setattr(private_files.subprocess, "run", missing)
    with pytest.raises(RuntimeError, match="NTFS"):
        encryption.EncryptionManager(key_dir=tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_a_restore_on_windows_has_no_owner_to_give_files_to(monkeypatch, tmp_path):
    monkeypatch.delattr(app_data_backup.os, "geteuid")
    app_data_backup._give_to([tmp_path], tmp_path.stat())


def test_nothing_changes_on_other_systems(tmp_path):
    assert private_files.subprocess is subprocess
    encryption.EncryptionManager(key_dir=tmp_path)
    assert (tmp_path / ".encryption_key").stat().st_mode & 0o777 == 0o600
