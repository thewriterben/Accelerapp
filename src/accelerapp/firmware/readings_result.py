"""
What is kept of a readings check, in a file that a build record can refer to.

:mod:`.kept_result` writes the file. ``docs/READINGS_CHECK.md``, "Keeping the
result", says what it holds.

A sketch names its build by the SHA-256 of the ELF file, and a build record names it
by the program file, which is the one that is flashed. So a kept result names both.
"""

from __future__ import annotations

from typing import Any, Dict, Tuple

from .kept_result import document_bytes, judged_file
from .readings import ReadingsResult

#: Changes when a key is added, removed or given another meaning. Oh-Ben-Claw's build
#: record reads this name: for a checked step `readings` it takes no other.
FORMAT = "accelerapp-readings-result/1"

#: The same for a check of many hours by the board's own count, whose result also has
#: `hours` and `since_start`. It has a name of its own, so that nothing takes one for the
#: other. For a checked step `soak` the build record takes only this one.
SOAK_FORMAT = "accelerapp-soak-result/1"


def result_bytes(
    result: ReadingsResult,
    capture: Tuple[str, bytes],
    elf: Dict[str, Any],
    program: Dict[str, Any],
    version: str,
) -> bytes:
    """What the file holds: the result, the capture that was judged, and the build.

    Args:
        result: what the check found. It has the range given for each quantity.
        capture: the capture's file name and its bytes.
        elf: the build's ELF file, as :func:`.inputs.read_elf` gives it.
        program: the program made from it, as :func:`.inputs.read_program` gives it.
        version: this package's version.
    """
    judged = {"capture": judged_file(*capture), "elf": elf, "program": program}
    name = FORMAT if result.hours is None else SOAK_FORMAT
    return document_bytes(name, version, judged, result.as_dict())
