"""
What is kept of a bus scan check, in a file that a build record can refer to.

:mod:`.kept_result` writes the file. ``docs/BUS_SCAN.md``, "Keeping the result", says
what it holds. :func:`check_passed` reads one again, for a project's upload call.

The file has no time of its own and names the three files without their folders, so
the same three files under the same names, judged by the same code, give the same
bytes. A name can have a time in it, as the name of a log kept by Oh-Ben-Claw's
``serial_monitor`` has. The file holds no text that a device printed: the check
returns none, and the capture is named by its file name and its SHA-256.
"""

from __future__ import annotations

import hashlib
import json
from typing import Tuple

from .build_plan import BuildPlanRefused, _shown
from .bus_scan import BusScanResult
from .kept_result import document_bytes, judged_file

#: Changes when a key is removed or given another meaning, or when one is added to every
#: result. `swap` is only in a result judged with an alternate part, and a reader that
#: does not know it loses nothing it read before (Benji's choice of 2026-12-26).
#: Oh-Ben-Claw's build record reads this name: for a checked step `bus-scan` it takes no
#: other.
FORMAT = "accelerapp-bus-scan-result/1"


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
    judged = {
        "capture": judged_file(*capture),
        "manifest": judged_file(*manifest),
        "preview": judged_file(*preview),
    }
    return document_bytes(FORMAT, version, judged, result.as_dict())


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
