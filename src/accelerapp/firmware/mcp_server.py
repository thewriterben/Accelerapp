"""
The firmware commands as tools for an assistant: plans, builds, checks and upload calls.

``python -m accelerapp.firmware.mcp_server`` speaks the Model Context Protocol on its
standard input and output. docs/FIRMWARE_MCP_SERVER.md has the tools and the variables
its environment has to set.

A tool takes ids and names, never a path. The files are looked for in the folders the
environment names, so the assistant says which project, and not which file.

No tool uploads anything. The two that build delete the last build and start
``arduino-cli``. The others write no file, and two of them start OpenBuildCore's
preview of a project, which says at which addresses each part can answer.
"""

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .. import __version__
from .board_lookup import BoardLookup
from .build_plan import (
    BUS_SCAN_PROJECT_ID,
    BuildPlan,
    BuildPlanRefused,
    _check_project_id,
    _shown,
    display_lines,
    plan_build,
    plan_bus_scan,
)
from .build_run import (
    BuildFailed,
    BuildRecord,
    _project_sketch,
    build_bus_scan,
    build_project,
    checked_flash_command,
    checked_project_flash_command,
)
from .bus_scan import MAX_CAPTURE, BusScanRefused, BusScanResult, check_bus_scan
from .bus_scan_result import result_bytes
from .inputs import InputRefused, elf_sha256, look_up_board, read_capture
from .mcp_protocol import Server, Tool, ToolRefused
from .readings import MAX_CAPTURE as MAX_READINGS_CAPTURE
from .readings import ReadingsRefused, check_readings

#: The variables that name a folder or, for the third and the last, a file. Each is asked
#: for when a tool needs it, so without one the other tools still work.
OPENBUILDCORE = "ACCELERAPP_OPENBUILDCORE"
OPENPARTSCORE = "ACCELERAPP_OPENPARTSCORE"
REFUSAL_SPEC = "ACCELERAPP_REFUSAL_SPEC"
WORK_FOLDER = "ACCELERAPP_WORK_FOLDER"
BUILD_RECORDS = "ACCELERAPP_BUILD_RECORDS"
ARDUINO_CLI = "ACCELERAPP_ARDUINO_CLI"

#: A log of Oh-Ben-Claw's ``serial_monitor``, as the tool's answer names it: when it
#: was saved, in milliseconds since 1970, and the name of the port. Oh-Ben-Claw's
#: configuration allows no other port names.
_LOG_FOLDER = "serial-logs"
_LOG = re.compile(rf"(?:{_LOG_FOLDER}/)?(serial-([0-9]{{1,13}})-[a-z0-9_-]{{1,32}}\.log)")

#: A preview takes a quarter of a second. This ends one that would never finish.
_PREVIEW_SECONDS = 60
#: What a Python needs of its parent's environment: the first on Windows, the second
#: for some builds on Linux. The rest is left out, since it can hold the assistant's keys.
_PREVIEW_ENVIRONMENT = ("SystemRoot", "LD_LIBRARY_PATH")


def _setting(name: str) -> str:
    value = os.environ.get(name, "")
    if not value.strip():
        raise InputRefused(f"{name} is not set in this server's configuration")
    return value


def _path(name: str) -> Path:
    """The file or folder a variable names."""
    path = Path(_setting(name))
    if not path.is_absolute():
        raise InputRefused(f"{name} is not a full path: {path}")
    return path


@dataclass(frozen=True)
class _Project:
    """A project's manifest: its file, the bytes in it, and what they say."""

    path: Path
    data: bytes
    document: Dict[str, Any]

    @property
    def id(self) -> str:
        return self.document["id"]


def _project(project_id: str) -> _Project:
    name = f"{_check_project_id(project_id)}.json"
    path = _path(OPENBUILDCORE) / "data" / "projects" / name
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        raise InputRefused(f"OpenBuildCore has no project {project_id}: there is no {path}")
    try:
        document = json.loads(data)
    except (ValueError, RecursionError) as error:
        raise InputRefused(f"{path} is not JSON: {error}")
    if not isinstance(document, dict) or document.get("id") != project_id:
        raise InputRefused(f"{path} is not the manifest of {project_id}")
    return _Project(path, data, document)


def _plan(project: _Project, board_id: Optional[str]) -> Tuple[BuildPlan, BoardLookup]:
    lookup = look_up_board(project.document, _path(OPENPARTSCORE), board_id)
    firmware = project.document.get("firmware")
    plan = plan_build(firmware, lookup.board_id, _setting(WORK_FOLDER), project.id)
    return plan, lookup


@dataclass(frozen=True)
class _Log:
    """A log ``serial_monitor`` saved."""

    path: Path
    saved: datetime

    def as_dict(self) -> Dict[str, Any]:
        return {
            "log": f"{_LOG_FOLDER}/{self.path.name}",
            "log_saved": self.saved.isoformat(timespec="seconds"),
        }


def _log(name: str) -> _Log:
    match = _LOG.fullmatch(name)
    if match is None:
        raise InputRefused(
            f"{_shown(name)} is not a log's name. Give the one serial_monitor answered "
            f"with, such as {_LOG_FOLDER}/serial-1766450000000-qtpy.log"
        )
    path = _path(BUILD_RECORDS) / _LOG_FOLDER / match.group(1)
    return _Log(path, datetime.fromtimestamp(int(match.group(2)) / 1000, timezone.utc))


def _why_no_preview(run: "subprocess.CompletedProcess[bytes]") -> str:
    """The reasons OpenBuildCore declines for, or else the last line of its error output."""
    try:
        return "; ".join(each["reason"] for each in json.loads(run.stdout)["declined"])
    except (ValueError, RecursionError, LookupError, TypeError):
        written = run.stderr.decode("utf-8", "replace").strip()
    # After a crash the last line names the error, and the ones before say where it was.
    # Those are for a person, so all of them go to this server's own error output.
    print(written, file=sys.stderr)
    return (written.splitlines() or ["it does not say why"])[-1][:1000]


def _preview(project: _Project) -> Tuple[bytes, Any]:
    """OpenBuildCore's preview of a project, as bytes and as what they say."""
    checkout = _path(OPENBUILDCORE)
    options = {
        # The two dates are about prices and shops, which nothing here reads.
        "--as-of": date.today().isoformat(),
        "--max-age-days": "30",
        "--parts": str(_path(OPENPARTSCORE)),
        "--spec": str(_path(REFUSAL_SPEC)),
    }
    command = [sys.executable, "-I", "-B", "-X", "utf8"]
    command += [str(checkout / "scripts" / "plan_build.py"), project.id, "--json"]
    for option in options.items():
        command += option
    try:
        run = subprocess.run(
            command,
            # Not this server's own input, which is the client's.
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={name: os.environ[name] for name in _PREVIEW_ENVIRONMENT if name in os.environ},
            timeout=_PREVIEW_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise InputRefused(f"OpenBuildCore's preview took more than {_PREVIEW_SECONDS} seconds")
    if run.returncode != 0:
        raise InputRefused(
            f"OpenBuildCore gives no preview of {project.id} (exit code {run.returncode}): "
            f"{_why_no_preview(run)}"
        )
    if project.path.read_bytes() != project.data:
        raise InputRefused(f"{project.path} changed while it was read. Ask again")
    try:
        return run.stdout, json.loads(run.stdout)
    except (ValueError, RecursionError) as error:
        raise InputRefused(f"OpenBuildCore's preview is not JSON: {error}")


def _judge_scan(project: _Project, log: _Log) -> Tuple[BusScanResult, List[Tuple[str, bytes]]]:
    """The result, and what was judged: the name and the bytes of each input."""
    data, text = read_capture(log.path, MAX_CAPTURE)
    output, preview = _preview(project)
    result = check_bus_scan(text, project.document, preview)
    judged = [(log.path.name, data), (project.path.name, project.data), ("preview.json", output)]
    return result, judged


def _upload(arguments: List[str], reference: Dict[str, str]) -> Dict[str, Any]:
    return {"command": display_lines(arguments), "build_record_reference": reference}


def firmware_plan(project_id: str, board_id: Optional[str] = None) -> Dict[str, Any]:
    plan, lookup = _plan(_project(project_id), board_id)
    return {**plan.as_dict(), "board_lookup": lookup.as_dict()}


def bus_scan_plan(board_id: str) -> Dict[str, Any]:
    return plan_bus_scan(board_id, _setting(WORK_FOLDER)).as_dict()


def _built(build: Callable[..., BuildRecord], *inputs: Any) -> Dict[str, Any]:
    """The record of a build. The last one is gone once the compile has started."""
    try:
        return build(*inputs, _path(ARDUINO_CLI)).as_dict()
    except BuildFailed as failed:
        raise ToolRefused(f"the build failed: {failed}")
    except OSError as error:
        raise ToolRefused(
            f"the build failed: a file could not be read, written or deleted: {error}"
        )


def firmware_build(project_id: str, board_id: Optional[str] = None) -> Dict[str, Any]:
    project = _project(project_id)
    lookup = look_up_board(project.document, _path(OPENPARTSCORE), board_id)
    target = (lookup.board_id, _setting(WORK_FOLDER), project.id)
    record = _built(build_project, project.document.get("firmware"), *target)
    return {**record, "board_lookup": lookup.as_dict()}


def bus_scan_build(board_id: str) -> Dict[str, Any]:
    return _built(build_bus_scan, board_id, _setting(WORK_FOLDER))


def bus_scan_check(project_id: str, log: str) -> Dict[str, Any]:
    scan = _log(log)
    result, _ = _judge_scan(_project(project_id), scan)
    return {**result.as_dict(), **scan.as_dict()}


def readings_check(
    project_id: str, log: str, board_id: Optional[str] = None, **ranges: Any
) -> Dict[str, Any]:
    project, printed = _project(project_id), _log(log)
    plan, _ = _plan(project, board_id)
    sketch = _project_sketch(project.document["firmware"], plan.board_id)
    build = elf_sha256(Path(plan.output_folder) / f"{sketch.name}.ino.elf")
    _, text = read_capture(printed.path, MAX_READINGS_CAPTURE)
    answer = check_readings(text, ranges, build).as_dict()
    # This is the board's name in the log. In the other answers board_id is Arduino's id.
    answer["board"] = answer.pop("board_id")
    return {**answer, **printed.as_dict()}


def bus_scan_flash_command(board_id: str, port: str) -> Dict[str, Any]:
    plan = plan_bus_scan(board_id, _setting(WORK_FOLDER))
    target = (board_id, port, plan.output_folder, plan.work_folder)
    return _upload(*checked_flash_command(*target, BUS_SCAN_PROJECT_ID))


def project_flash_command(
    project_id: str, port: str, bus_scan_log: str, board_id: Optional[str] = None
) -> Dict[str, Any]:
    project, scan = _project(project_id), _log(bus_scan_log)
    plan, lookup = _plan(project, board_id)
    result, judged = _judge_scan(project, scan)
    if not result.passed:
        raise InputRefused("the bus scan did not pass: " + "; ".join(result.problems))
    kept = result_bytes(result, *judged, version=__version__)
    target = (lookup.board_id, port, plan.output_folder, plan.work_folder)
    upload = _upload(*checked_project_flash_command(project.data, kept, *target))
    return {**upload, **scan.as_dict()}


_ARGUMENTS: Dict[str, Dict[str, Any]] = {
    "project_id": {
        "type": "string",
        "description": "The project's id in OpenBuildCore, such as env-monitor-modules",
    },
    "board_id": {
        "type": "string",
        "description": "An Arduino board id, such as esp32:esp32:adafruit_qtpy_esp32s3_n4r2",
    },
    "port": {"type": "string", "description": "The board's serial port on this PC, such as COM5"},
    "log": {
        "type": "string",
        "description": "What serial_monitor gave as `log`: serial-logs/serial-<time>-<port>.log",
    },
}
_ARGUMENTS["bus_scan_log"] = _ARGUMENTS["log"]
for _quantity, _unit in (("temperature", "C"), ("humidity", "%"), ("pressure", "hPa")):
    _ARGUMENTS[_quantity] = {
        "type": "array",
        "items": {"type": "number"},
        "minItems": 2,
        "maxItems": 2,
        "description": f"The lowest and the highest {_quantity} to expect, in {_unit}",
    }

_WHICH_BOARD = (
    " Leave board_id out at first. If the project's board can have several ids, the refusal "
    "names them, and a person has to say which one it is."
)
_BUILDS = (
    " It takes about half a minute. It uploads nothing, and arduino-cli's own downloads are "
    "blocked. An answer that starts with 'refused' has deleted nothing. After one that starts "
    "with 'the build failed' the last build may be gone."
)
_THREE_ANSWERS = (
    " `passed` is true or false, and `problems` says why it is false. An answer that starts "
    "with 'cannot be judged' is neither."
)


def _tool(
    run: Callable[..., Dict[str, Any]],
    word: str,
    description: str,
    required: Sequence[str],
    optional: Sequence[str] = (),
    deletes: bool = False,
) -> Tool:
    """A tool named after ``run``. What it refuses is told to the client after ``word``."""

    def told(**arguments: Any) -> Dict[str, Any]:
        try:
            return run(**arguments)
        except (InputRefused, BuildPlanRefused, BusScanRefused, ReadingsRefused) as refused:
            raise ToolRefused(f"{word}: {refused}")
        except OSError as error:
            raise ToolRefused(f"{word}: a file could not be read: {error}")

    properties = {name: _ARGUMENTS[name] for name in (*required, *optional)}
    return Tool(run.__name__, description, properties, tuple(required), told, deletes)


TOOLS = (
    _tool(
        firmware_plan,
        "refused",
        "How a project's firmware is built: the core and the libraries with their versions, "
        "the folders, and the compile call. Builds nothing." + _WHICH_BOARD,
        ["project_id"],
        ["board_id"],
    ),
    _tool(
        bus_scan_plan,
        "refused",
        "How the bus scan sketch is built for a board. That sketch prints which I2C addresses "
        "answer. Builds nothing. A refused board_id is answered with the ones there are.",
        ["board_id"],
    ),
    _tool(
        firmware_build,
        "refused",
        "Compiles a project's firmware and gives the record of the build: the calls, the "
        "versions, and the SHA-256 of each file. It deletes the project's last build first, "
        "whichever board_id that was for." + _BUILDS + _WHICH_BOARD,
        ["project_id"],
        ["board_id"],
        deletes=True,
    ),
    _tool(
        bus_scan_build,
        "refused",
        "Compiles the bus scan sketch for a board and gives the record of the build: the calls, "
        "the versions, and the SHA-256 of each file. It deletes the last build of a bus scan "
        "first, whichever board that was for." + _BUILDS,
        ["board_id"],
        deletes=True,
    ),
    _tool(
        bus_scan_check,
        "cannot be judged",
        "Whether every part a project needs answered in a log of the bus scan sketch. The "
        "project is taken as it is now. The wiring is not: it may have changed since "
        "`log_saved`." + _THREE_ANSWERS,
        ["project_id", "log"],
    ),
    _tool(
        readings_check,
        "cannot be judged",
        "Whether the readings in a log of a project's sketch are ones its sensor can report, "
        "are in the ranges given, and come from the project's last build." + _THREE_ANSWERS
        # The board matters here only for where the build is.
        + _WHICH_BOARD,
        ["project_id", "log"],
        ["board_id", "temperature", "humidity", "pressure"],
    ),
    _tool(
        bus_scan_flash_command,
        "refused",
        "The command that uploads the last build of the bus scan sketch, for a person to run. "
        "It has one quoted argument per line. Uploads nothing. Refused when there is no build, "
        "or when a file of it has changed since.",
        ["board_id", "port"],
    ),
    _tool(
        project_flash_command,
        "refused",
        "The command that uploads the last build of a project, for a person to run. It has one "
        "quoted argument per line. Uploads nothing. Refused when bus_scan_log does not pass "
        "bus_scan_check, when there is no build, or when a file of it has changed since. If the "
        "wiring has changed since `log_saved`, ask for a new scan first: this cannot see that."
        + _WHICH_BOARD,
        ["project_id", "port", "bus_scan_log"],
        ["board_id"],
    ),
)


def main() -> None:
    """Answer the client on standard input and output until it closes the input."""
    # The client can log the error output, so it is UTF-8, as the protocol has it, and each
    # line goes out when it is written. Windows and Python 3.8 would do otherwise.
    sys.stderr.reconfigure(  # type: ignore
        encoding="utf-8", errors="backslashreplace", line_buffering=True
    )
    # Only the protocol may reach the client, so a stray print() goes to the error output.
    out, sys.stdout = sys.stdout.buffer, sys.stderr
    Server("accelerapp-firmware", __version__, TOOLS).serve(sys.stdin.buffer, out)


if __name__ == "__main__":
    main()
