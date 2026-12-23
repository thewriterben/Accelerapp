"""
Keep the result of a bus scan check in a file that a build record can refer to.

A build record holds no test result, only a reference to one: a kind, an id and a
SHA-256 (Oh-Ben-Claw, ``crates/obc-build-record``, ``schema.rs``: ``Ref``). This
module writes the file and gives the reference to it: the kind ``test_result``,
the file's name, and the SHA-256 of its bytes. ``docs/BUS_SCAN.md``, "Keeping the
result", says what the file holds. :func:`check_passed` reads one again, for a
project's upload call.

``bus-scan-check --save`` puts no time in the file and names the three files
without their folders, so the same three files under the same names, judged by
the same code, give the same bytes. A name can have a time in it, as the name of
a log kept by Oh-Ben-Claw's ``serial_monitor`` has. The file holds no text that a
device printed: the check returns none, and the capture is named by its file name
and its SHA-256.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any, Dict, Tuple

from .build_plan import _DEVICE_NAMES, BuildPlanRefused, _shown
from .bus_scan import BusScanResult

#: Changes when a key is added, removed or given another meaning.
FORMAT = "accelerapp-bus-scan-result/1"

# The file's name is the reference's id. This is narrower than the form the build
# record asks of an id: no "/" or ":", so the name is one plain file (on an NTFS
# drive "scan:x.json" is a hidden stream of the file "scan"), and ".json" at the
# end, which leaves no trailing dot for Windows to drop.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+-]{0,122}\.json")


class ResultNotSaved(ValueError):
    """The result was not kept. The message says why."""


def check_new_file(path: str) -> str:
    """The file's name, after the checks that can be made before a scan is judged.

    Raises:
        ResultNotSaved: when the name does not have the form this module asks for
            or begins with a Windows device name and a dot, when the folder is not
            there, or when something is already at ``path``. A link to a missing
            file counts as something: on Windows, making a new file under its name
            would make the file it points to.
    """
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
    if os.path.lexists(path):
        raise ResultNotSaved(f"{name} is already there; a kept result is never replaced")
    return name


def _judged(name: str, data: bytes) -> Dict[str, Any]:
    return {"name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def result_bytes(
    result: BusScanResult,
    capture: Tuple[str, bytes],
    manifest: Tuple[str, bytes],
    preview: Tuple[str, bytes],
    version: str,
) -> bytes:
    """What the file holds: the result, and the name and hash of what was judged.

    Each input is its file name and the bytes that were judged.
    """
    document = {
        "format": FORMAT,
        "accelerapp_version": version,
        "judged": {
            "capture": _judged(*capture),
            "manifest": _judged(*manifest),
            "preview": _judged(*preview),
        },
        "result": result.as_dict(),
    }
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
    return {"kind": "test_result", "id": name, "sha256": hashlib.sha256(data).hexdigest()}


def check_passed(data: bytes, project_id: str, manifest: bytes) -> None:
    """Refuse a kept result unless it says that this project's bus scan passed.

    Args:
        data: the bytes of the file.
        project_id: the manifest's ``id``.
        manifest: the bytes of the project's manifest as it is now.

    Raises:
        BuildPlanRefused: when ``data`` is not a result in :data:`FORMAT`, is about
            another project, was judged with other bytes of the manifest, or says
            that the scan did not pass.
    """
    try:
        document = json.loads(data)
        kept, result = document["format"], document["result"]
        about, passed = result["project_id"], result["passed"]
        judged = document["judged"]["manifest"]["sha256"]
    except (ValueError, RecursionError, KeyError, TypeError):
        kept = about = passed = judged = None
    if kept != FORMAT:
        reason = "is not a bus scan result this version can read"
    elif about != project_id:
        reason = f"is about another project: {_shown(about)}"
    elif judged != hashlib.sha256(manifest).hexdigest():
        reason = (
            "was judged with another version of the manifest. Judge the capture again, or "
            "scan again if the wiring has changed"
        )
    elif passed is not True:
        reason = "says that the scan did not pass"
    else:
        return
    raise BuildPlanRefused("bus_scan", reason)


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass
