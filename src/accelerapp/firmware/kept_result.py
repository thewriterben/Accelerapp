"""
Keep a check's result in a file that a build record can refer to.

A build record holds no test result, only a reference to one: a kind, an id and a
SHA-256 (Oh-Ben-Claw, ``crates/obc-build-record``, ``schema.rs``: ``Ref``). This
module writes the file and gives the reference to it: the kind ``test_result``,
the file's name, and the SHA-256 of its bytes. :mod:`.bus_scan_result` and
:mod:`.readings_result` say what the file of each check holds.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from typing import Any, Dict

from .build_plan import _DEVICE_NAMES

# The file's name is the reference's id. This is narrower than the form the build
# record asks of an id: no "/" or ":", so the name is one plain file (on an NTFS
# drive "scan:x.json" is a hidden stream of the file "scan"), and ".json" at the
# end, which leaves no trailing dot for Windows to drop.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+-]{0,122}\.json")

# How long a kept file that is there and cannot be opened is tried again, in seconds.
_WAIT = 1.0


class ResultNotSaved(ValueError):
    """The result was not kept. The message says why."""


def check_new_file(path: str) -> str:
    """The file's name, after the checks that can be made before anything is judged.

    Raises:
        ResultNotSaved: when the name does not have the form this module asks for
            or begins with a Windows device name and a dot, when the folder is not
            there, or when something is already at ``path``. A link to a missing
            file counts as something: on Windows, making a new file under its name
            would make the file it points to.
    """
    name = _checked_name(path)
    if os.path.lexists(path):
        raise ResultNotSaved(f"{name} is already there; a kept result is never replaced")
    return name


def judged_file(name: str, data: bytes) -> Dict[str, Any]:
    """How a kept result names a file that was judged."""
    return {"name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def document_bytes(form: str, version: str, judged: Dict[str, Any], result: Any) -> bytes:
    """What the file holds: the result, and the name and hash of each file that was judged."""
    document = {"format": form, "accelerapp_version": version, "judged": judged, "result": result}
    return (json.dumps(document, indent=2) + "\n").encode("ascii")


def save_result(path: str, data: bytes) -> Dict[str, str]:
    """Write ``data`` to a new file and return a build record's reference to it.

    If this call made the file and could not write ``data`` and read it back,
    also when it is interrupted while doing so, what is at ``path`` is removed
    again. That is done by name: if another program has put a file there since,
    that file is the one removed. If it cannot be removed, it stays. An
    interruption in the instant after the file is made, or while it is being
    removed, can also leave it there, empty or unfinished.

    Raises:
        ResultNotSaved: when :func:`check_new_file` refuses ``path``, when the
            file cannot be created, and when ``data`` cannot be written and read
            back.
    """
    name = check_new_file(path)
    _write_new(path, name, data)
    return _reference(name, data)


def save_once(path: str, data: bytes) -> Dict[str, str]:
    """Keep ``data`` at ``path``, whose name the caller has made from ``data``.

    A file there that holds ``data`` is the one kept before: it is left as it is
    and gets the same reference. A new file is first written under a name of its
    own that ends in ``.part``, in the same folder, and renamed once it is whole.
    So a process that is ended before that leaves nothing at ``path`` for a later
    call to refuse, and another process never finds an unfinished file there. It
    can leave the ``.part`` file, which no call reads.

    Raises:
        ResultNotSaved: when the name or the folder is one that
            :func:`check_new_file` refuses, when what is at ``path`` holds
            something else or cannot be read, and when the file cannot be
            created, or cannot be written and read back.
    """
    name = _checked_name(path)
    if not _holds(path, name, data):
        part = f"{path}.{secrets.token_hex(4)}.part"
        _write_new(part, name, data)
        try:
            # If another process has kept the same result since, Windows refuses
            # this. Other systems replace its file, with one that holds the same.
            os.rename(part, path)
        except OSError as error:
            _remove(part)
            if not _holds(path, name, data):
                raise ResultNotSaved(f"{name} cannot be created: {error.strerror}")
    return _reference(name, data)


def _checked_name(path: str) -> str:
    """The file's name, once its form and its folder are checked."""
    name = os.path.basename(path)
    if not _NAME.fullmatch(name):
        raise ResultNotSaved(
            "the file's name must be at most 128 characters of ASCII letters, digits and "
            ". _ @ + -, start with a letter or digit, and end in .json"
        )
    # On every system. Windows 11 made a plain file of "NUL.json" when it was
    # tried, but ntpath.isreserved() in Python 3.14 counts such a name as
    # reserved, and its source says the rules vary across Windows versions.
    if name.split(".", 1)[0].upper() in _DEVICE_NAMES:
        raise ResultNotSaved(f"{name} begins with a Windows device name")
    if not os.path.isdir(os.path.dirname(path) or os.curdir):
        raise ResultNotSaved(f"the folder for {name} is not there")
    return name


def _write_new(path: str, name: str, data: bytes) -> None:
    """Make a file at ``path`` that holds ``data``. A refusal calls it ``name``."""
    try:
        stream = open(path, "x+b")
    except OSError as error:
        raise ResultNotSaved(f"{name} cannot be created: {error.strerror}")
    whole = False
    try:
        # Read back through the same handle: the path could lead to another file
        # by then.
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.seek(0)
            kept = stream.read()
        if kept != data:
            raise ResultNotSaved(f"{name} does not hold what was written to it")
        whole = True
    except OSError as error:
        raise ResultNotSaved(f"{name} cannot be written: {error.strerror}")
    finally:
        if not whole:
            _remove(path)


def _holds(path: str, name: str, data: bytes) -> bool:
    """Whether ``data`` is at ``path``. Nothing there: false. Something else: refused.

    Windows does not open a file at the moment when another process renames it. So a
    file that is there and cannot be read is tried again, for ``_WAIT`` seconds.
    """
    until = time.monotonic() + _WAIT
    while True:
        try:
            with open(path, "rb") as stream:
                kept = stream.read(len(data) + 1)
            break
        except OSError as error:
            # A link to a missing file is something, though it cannot be opened.
            if not os.path.lexists(path):
                return False
            if time.monotonic() >= until:
                raise ResultNotSaved(
                    f"{name} is already there and cannot be read: {error.strerror}"
                )
        time.sleep(0.01)
    if kept != data:
        raise ResultNotSaved(
            f"{name} is already there and holds something else; a kept result is never replaced"
        )
    return True


def _reference(name: str, data: bytes) -> Dict[str, str]:
    return {"kind": "test_result", "id": name, "sha256": hashlib.sha256(data).hexdigest()}


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass
