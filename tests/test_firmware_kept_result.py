"""
Tests for keeping the same result once (``accelerapp.firmware.kept_result.save_once``).

``test_firmware_bus_scan_result.py`` has the tests of how a file is written, and of the
names it may have.
"""

import errno
import os
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from accelerapp.firmware import kept_result
from accelerapp.firmware.kept_result import ResultNotSaved, save_once

from .test_firmware_bus_scan_result import sha256

DATA = b'{"passed": true}\n'
REFERENCE = {"kind": "test_result", "id": "kept.json", "sha256": sha256(DATA)}


@pytest.fixture
def path(tmp_path):
    return tmp_path / "kept.json"


def files(path):
    return sorted(found.name for found in path.parent.iterdir())


def test_a_new_file_is_written(path):
    assert save_once(str(path), DATA) == REFERENCE
    assert path.read_bytes() == DATA
    assert files(path) == ["kept.json"]


def test_the_same_result_is_not_written_again(path):
    save_once(str(path), DATA)
    os.utime(path, (1, 1))
    assert save_once(str(path), DATA) == REFERENCE
    assert path.read_bytes() == DATA and path.stat().st_mtime == 1


@pytest.mark.parametrize("held", [b"", DATA[:-1], DATA + b"\n", DATA.replace(b"true", b"null")])
def test_another_content_is_refused_and_stays(path, held):
    path.write_bytes(held)
    with pytest.raises(ResultNotSaved, match="kept.json is already there and holds something else"):
        save_once(str(path), DATA)
    assert path.read_bytes() == held
    assert files(path) == ["kept.json"]


def test_what_cannot_be_read_is_refused(path):
    path.mkdir()
    with pytest.raises(ResultNotSaved, match="kept.json is already there and cannot be read"):
        save_once(str(path), DATA)
    assert path.is_dir()


@pytest.mark.parametrize("error", [PermissionError, FileNotFoundError])
def test_a_file_that_opens_only_later_is_tried_again(path, monkeypatch, error):
    """Another process is renaming it, or has done so just after it was looked for."""
    path.write_bytes(DATA)
    refusals = [error(errno.EACCES, "not now")] * 3

    def opened(*args):
        if refusals:
            raise refusals.pop()
        return open(*args)

    monkeypatch.setattr(kept_result, "open", opened, raising=False)
    assert save_once(str(path), DATA) == REFERENCE
    assert not refusals and files(path) == ["kept.json"]


def test_a_link_to_nothing_is_not_followed(path, tmp_path):
    target = tmp_path / "elsewhere.json"
    try:
        path.symlink_to(target)
    except OSError:
        pytest.skip("this account may not make links")
    with pytest.raises(ResultNotSaved, match="kept.json is already there and cannot be read"):
        save_once(str(path), DATA)
    assert path.is_symlink() and files(path) == ["kept.json"]


def test_a_folder_that_is_not_there_is_not_made(tmp_path):
    with pytest.raises(ResultNotSaved, match="the folder for kept.json is not there"):
        save_once(str(tmp_path / "missing" / "kept.json"), DATA)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("name", ["kept.txt", "nul.json", "a b.json"])
def test_the_name_is_checked(tmp_path, name):
    with pytest.raises(ResultNotSaved):
        save_once(str(tmp_path / name), DATA)
    assert list(tmp_path.iterdir()) == []


def test_a_call_that_was_ended_does_not_stop_the_next(path, monkeypatch):
    def ended(old, new):
        raise KeyboardInterrupt

    with monkeypatch.context() as during:
        during.setattr(os, "rename", ended)
        with pytest.raises(KeyboardInterrupt):
            save_once(str(path), DATA)
    (left,) = files(path)
    assert left.startswith("kept.json.") and left.endswith(".part")
    assert save_once(str(path), DATA) == REFERENCE
    assert path.read_bytes() == DATA
    assert files(path) == ["kept.json", left]


def rename_after(path, held):
    """``os.rename`` on Windows, when another process has made a file at ``path`` just before."""

    def rename(old, new):
        assert new == str(path)
        path.write_bytes(held)
        raise FileExistsError(errno.EEXIST, "File exists")

    return rename


def test_another_process_was_first_with_the_same(path, monkeypatch):
    monkeypatch.setattr(os, "rename", rename_after(path, DATA))
    assert save_once(str(path), DATA) == REFERENCE
    assert files(path) == ["kept.json"]


def test_another_process_was_first_with_something_else(path, monkeypatch):
    monkeypatch.setattr(os, "rename", rename_after(path, b"something else"))
    with pytest.raises(ResultNotSaved, match="kept.json is already there and holds something else"):
        save_once(str(path), DATA)
    assert path.read_bytes() == b"something else"
    assert files(path) == ["kept.json"]


def test_a_rename_that_fails(path, monkeypatch):
    def rename(old, new):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(ResultNotSaved, match="^kept.json cannot be created: Permission denied$"):
        save_once(str(path), DATA)
    assert files(path) == []


def test_several_at_the_same_moment(tmp_path):
    together = threading.Barrier(6)

    def keep(turn):
        together.wait()
        return save_once(str(tmp_path / f"kept-{turn}.json"), DATA)

    with ThreadPoolExecutor(6) as pool:
        for turn in range(20):
            given = list(pool.map(keep, [turn] * 6))
            assert given == [{**REFERENCE, "id": f"kept-{turn}.json"}] * 6
    assert len(list(tmp_path.iterdir())) == 20
