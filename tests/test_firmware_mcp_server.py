"""
Tests for the firmware commands as an assistant's tools (docs/FIRMWARE_MCP_SERVER.md).

A stand-in takes the place of OpenBuildCore's script, and another the place of
``arduino-cli``. The last class starts the real server as a process of its own.
"""

import io
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from accelerapp import __version__
from accelerapp.cli import main as cli
from accelerapp.firmware import build_run, mcp_server
from accelerapp.firmware.build_plan import BUS_SCAN_BOARD_IDS, display_lines, plan_build
from accelerapp.firmware.first_test import if_it_fails
from accelerapp.firmware.inputs import InputRefused
from accelerapp.firmware.mcp_protocol import Server, Tool, ToolRefused
from accelerapp.firmware.mcp_server import (
    ARDUINO_CLI,
    BUILD_RECORDS,
    OPENBUILDCORE,
    OPENPARTSCORE,
    REFUSAL_SPEC,
    TOOLS,
    WORK_FOLDER,
)
from accelerapp.firmware.readings import MAX_CAPTURE, MAX_HOURS

from .test_firmware_board_lookup import entry, record
from .test_firmware_build_run import bench  # noqa: F401 (a fixture)
from .test_firmware_build_run import (
    BOARD,
    PROJECT,
    PROJECT_BOARDS,
    PROJECT_FOLDER,
    PROJECT_ID,
    PROJECT_SKETCH,
    SKETCHES,
    build_for_upload,
    everything,
    firmware,
    plan_moved,
)
from .test_firmware_bus_scan import (
    ADAFRUIT,
    DISPLAY,
    MANIFEST,
    PREVIEW,
    SENSOR,
    SPARKFUN,
    scan,
    swapped,
)
from .test_firmware_bus_scan_result import RECORD_ID, RECORD_SHA256, sha256
from .test_firmware_readings import capture, line, minute
from .test_firmware_readings_result import make_build

#: The real one, which the ``bench`` fixture puts a stand-in for.
RUN = subprocess.run

WORK = "A:\\w"
LOG = "serial-1766450000000-qtpy.log"
SAVED = {"log": f"serial-logs/{LOG}", "log_saved": "2025-12-23T00:33:20+00:00"}
#: The day in that, which the preview is made for.
DAY = date(2025, 12, 23)

#: The two tools that keep their result in a file.
CHECKS = ("bus_scan_check", "readings_check")

#: Stands in for OpenBuildCore's script. It prints the preview beside it, and in that
#: how it was called, which the check of a scan does not read.
SCRIPT = """
import json, os, sys
from pathlib import Path

preview = json.loads(Path(__file__).with_name("preview.json").read_text(encoding="utf-8"))
preview["called"] = {
    "arguments": sys.argv[1:],
    "environment": sorted(os.environ),
    "isolated": sys.flags.isolated,
}
print("a note", file=sys.stderr)
print(json.dumps(preview))
"""


#: What the script prints when it declines, cut to what is read of it.
DECLINED = json.dumps({"declined": [{"reason": "no list"}, {"reason": "no part"}]})


class TestMessages:
    """The protocol, with a tool of these tests' own."""

    @pytest.fixture
    def ran(self):
        """What the tool was run with."""
        return []

    @pytest.fixture
    def server(self, ran):
        def repeat(count, word="hi"):
            ran.append((count, word))
            if count == 0:
                raise ToolRefused("count is zero")
            return {"said": [word] * (10 // count)}

        properties = {"count": {"type": "integer"}, "word": {"type": "string"}}
        return Server("test", "1.2", [Tool("repeat", "Repeats", properties, ("count",), repeat)])

    def ask(self, server, method, params=None, **changes):
        message = {"jsonrpc": "2.0", "id": 7, "method": method, "params": params, **changes}
        reply = server.answer(json.dumps(message).encode())
        if reply is not None:
            assert (reply.pop("jsonrpc"), reply.pop("id")) == ("2.0", changes.get("id", 7))
        return reply

    def call(self, server, arguments, name="repeat"):
        return self.ask(server, "tools/call", {"name": name, "arguments": arguments})

    @pytest.mark.parametrize("version", ["2024-11-05", "2025-06-18", "2025-11-25"])
    def test_a_version_it_speaks_is_the_one_used(self, server, version):
        reply = self.ask(server, "initialize", {"protocolVersion": version})
        assert reply == {
            "result": {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "test", "version": "1.2"},
            }
        }

    @pytest.mark.parametrize("version", ["2025-03-26", "2026-07-28", "", None, 3, [], {}])
    def test_for_any_other_version_it_names_its_latest(self, server, version):
        reply = self.ask(server, "initialize", {"protocolVersion": version})
        assert reply["result"]["protocolVersion"] == "2025-11-25"

    def test_ping(self, server):
        assert self.ask(server, "ping") == {"result": {}}

    def test_the_tools_are_listed(self, server):
        (tool,) = self.ask(server, "tools/list")["result"]["tools"]
        assert tool == {
            "name": "repeat",
            "description": "Repeats",
            "inputSchema": {
                "type": "object",
                "properties": {"count": {"type": "integer"}, "word": {"type": "string"}},
                "required": ["count"],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
        }

    def test_a_tools_result_is_json_text(self, server):
        result = self.call(server, {"count": 5, "word": "çok"})["result"]
        assert result == {
            "content": [{"type": "text", "text": '{"said": ["çok", "çok"]}'}],
            "isError": False,
        }

    def test_null_counts_as_left_out(self, server, ran):
        assert not self.call(server, {"count": 5, "word": None})["result"]["isError"]
        assert ran == [(5, "hi")]

    @pytest.mark.parametrize(
        "arguments, says",
        [
            ({"count": 0}, "count is zero"),
            ({}, "repeat needs count"),
            (None, "repeat needs count"),
            ({"count": None}, "repeat needs count"),
            ({"count": 1, "path": "C:/x"}, "repeat has no argument 'path'. It takes: count, word"),
            ({"count": 1, "path": None}, "repeat has no argument 'path'. It takes: count, word"),
            ({"count": 1, "word": 5}, "word must be text, got int"),
            ({"count": 1, "word": ["a"]}, "word must be text, got list"),
        ],
    )
    def test_what_the_client_can_put_right_is_an_answer(self, server, ran, arguments, says):
        result = self.call(server, arguments)["result"]
        assert result == {"content": [{"type": "text", "text": says}], "isError": True}
        assert ran == ([(0, "hi")] if arguments == {"count": 0} else [])

    @pytest.mark.parametrize(
        "method, params, code",
        [
            ("server/discover", None, -32601),
            ("resources/list", {}, -32601),
            ("tools/list", [], -32602),
            ("ping", "text", -32602),
            ("tools/call", {"name": "other"}, -32602),
            ("tools/call", {"name": ["repeat"]}, -32602),
            ("tools/call", {}, -32602),
            ("tools/call", {"name": "repeat", "arguments": [5]}, -32602),
            ("tools/call", {"name": "repeat", "arguments": []}, -32602),
        ],
    )
    def test_a_request_it_cannot_answer(self, server, ran, method, params, code):
        assert self.ask(server, method, params)["error"]["code"] == code
        assert ran == []

    def test_a_bug_is_not_told_as_a_refusal(self, server, capsys):
        error = self.call(server, {"count": 1.5, "word": "a"})["error"]
        assert error["code"] == -32603
        printed = capsys.readouterr()
        assert "TypeError" in printed.err and printed.out == ""

    @pytest.mark.parametrize(
        "text, ident, code",
        [
            (b"not json", None, -32700),
            ('{"jsonrpc": "2.0", "id": 1, "method": "ping"}'.encode("utf-16"), None, -32700),
            pytest.param(b"[" * 200_000, None, -32700, id="nested"),
            (b'[{"jsonrpc": "2.0", "id": 1, "method": "ping"}]', None, -32600),
            (b"5", None, -32600),
            (b'{"id": 1, "method": "ping"}', 1, -32600),
            (b'{"jsonrpc": "1.0", "id": "a", "method": "ping"}', "a", -32600),
            (b'{"jsonrpc": "2.0", "id": 0}', 0, -32600),
            (b'{"jsonrpc": "2.0", "id": 1, "method": 5}', 1, -32600),
            (b'{"jsonrpc": "2.0", "method": 5}', None, -32600),
            (b'{"jsonrpc": "2.0", "id": null, "method": "ping"}', None, -32600),
            (b'{"jsonrpc": "2.0", "id": true, "method": "ping"}', None, -32600),
            (b'{"jsonrpc": "2.0", "id": 1.5, "method": "ping"}', None, -32600),
            (b'{"jsonrpc": "2.0", "id": [1], "method": "ping"}', None, -32600),
        ],
    )
    def test_what_is_not_a_request(self, server, text, ident, code):
        reply = server.answer(text)
        assert (reply["id"], reply["error"]["code"]) == (ident, code)

    @pytest.mark.parametrize(
        "message",
        [
            {"method": "notifications/initialized"},
            {"method": "tools/call", "params": {"name": "repeat", "arguments": {"count": 1}}},
            {"method": "no/such/method"},
            {"id": 3, "result": {}},
            {"id": 3, "error": {"code": 1, "message": "no"}},
        ],
    )
    def test_what_gets_no_reply(self, server, ran, message):
        assert server.answer(json.dumps({"jsonrpc": "2.0", **message}).encode()) is None
        assert ran == []

    def test_one_line_for_each_reply(self, server):
        half_a_pair = "\ud83d"
        calls = [{"count": 10, "word": "two\nlines"}, {"count": 10, "word": half_a_pair}]
        lines = [b"", b"  ", b"not json"]
        for number, arguments in enumerate(calls):
            params = {"name": "repeat", "arguments": arguments}
            request = {"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": params}
            lines.append(json.dumps(request).encode())
        out = io.BytesIO()
        server.serve(io.BytesIO(b"\n".join(lines)), out)
        assert out.getvalue().endswith(b"\n")
        replies = [json.loads(one.decode("utf-8")) for one in out.getvalue().splitlines()]
        assert [reply["id"] for reply in replies] == [None, 0, 1]
        said = [json.loads(reply["result"]["content"][0]["text"]) for reply in replies[1:]]
        assert said == [{"said": ["two\nlines"]}, {"said": ["?"]}]

    def test_a_reply_is_sent_before_the_next_message_is_waited_for(self, server):
        class Pipe(io.BytesIO):
            sent = b""

            def flush(self):
                self.sent = self.getvalue()

        def messages():
            for number in (1, 2):
                yield json.dumps({"jsonrpc": "2.0", "id": number, "method": "ping"}).encode()
                assert out.sent.count(b"\n") == number

        out = Pipe()
        server.serve(messages(), out)
        assert out.sent.count(b"\n") == 2


class Place:
    """The folders the server looks in, holding what they should."""

    def __init__(self, base):
        self.base = base
        self.checkout = base / "OpenBuildCore"
        self.manifest = self.checkout / "data" / "projects" / f"{PROJECT_ID}.json"
        self.script = self.checkout / "scripts" / "plan_build.py"
        self.preview = self.script.with_name("preview.json")
        self.parts = base / "OpenPartsCore"
        self.board = self.parts / "data" / "boards" / "adafruit-qtpy-esp32s3.json"
        self.records = base / "records"
        self.logs = self.records / "serial-logs"
        self.kept = self.records / "check-results"
        self.spec = base / "REFUSAL-CATEGORIES.md"
        boards = [entry(board, f"board {n}") for n, board in enumerate(BUS_SCAN_BOARD_IDS)]
        listed = record(boards, "4.0.0", id="boards/adafruit-qtpy-esp32s3")
        for path, text in {
            self.manifest: json.dumps({**MANIFEST, "firmware": firmware()}),
            self.script: SCRIPT,
            self.preview: json.dumps(PREVIEW),
            self.board: json.dumps(listed),
            self.spec: "",
        }.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.logs.mkdir(parents=True)
        #: The programs the last call started.
        self.started = []

    def log(self, text, name=LOG, encoding="utf-8"):
        """Save a log, and give its name as ``serial_monitor`` does."""
        (self.logs / name).write_bytes(text.encode(encoding))
        return f"serial-logs/{name}"

    def ask(self, tool, **arguments):
        """Whether the answer is an error, and its text."""
        params = {"name": tool, "arguments": arguments}
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
        result = Server("test", "0", TOOLS).answer(json.dumps(request).encode())["result"]
        (content,) = result["content"]
        return result["isError"], content["text"]

    def call(self, tool, **arguments):
        """What :meth:`ask` gives, for a call that has to leave every file as it is.

        A check that answers may add one file, the one its answer refers to. No call may
        start a program other than the preview's.
        """
        self.started.clear()
        before = everything(self.base.parent)
        error, text = self.ask(tool, **arguments)
        after = everything(self.base.parent)
        if tool in CHECKS and not error:
            kept = self.records / json.loads(text)["build_record_reference"]["id"]
            for new in (self.kept, kept):
                before.setdefault(new, after[new])
        assert after == before
        assert [program.command[5] for program in self.started] in ([], [str(self.script)])
        return error, text

    def answered(self, tool, **arguments):
        error, text = self.call(tool, **arguments)
        assert not error, text
        return json.loads(text)

    def declined(self, tool, **arguments):
        error, text = self.call(tool, **arguments)
        assert error, text
        return text


@pytest.fixture
def place(tmp_path, monkeypatch):
    place = Place(tmp_path.resolve() / "given")
    popen = subprocess.Popen

    def start(command, *rest, **options):
        place.started.append(SimpleNamespace(command=command, stdin=options.get("stdin")))
        return popen(command, *rest, **options)

    monkeypatch.setattr(subprocess, "Popen", start)
    for name, value in {
        OPENBUILDCORE: place.checkout,
        OPENPARTSCORE: place.parts,
        REFUSAL_SPEC: place.spec,
        WORK_FOLDER: WORK,
        BUILD_RECORDS: place.logs.parent,
        # Where the ``bench`` fixture puts its stand-in.
        ARDUINO_CLI: tmp_path.resolve() / "arduino-cli.exe",
    }.items():
        monkeypatch.setenv(name, str(value))
    return place


def command(*arguments):
    """What one of the package's commands prints."""
    result = CliRunner().invoke(cli, [str(argument) for argument in arguments])
    assert result.exit_code == 0, result.output
    return result.output


def kept_by(place, answer):
    """The file a check's answer refers to. The reference is taken out of the answer."""
    reference = answer.pop("build_record_reference")
    kept = (place.records / reference["id"]).read_bytes()
    assert reference == {"kind": "test_result", "id": reference["id"], "sha256": sha256(kept)}
    return kept


def test_what_each_tool_says_it_changes_and_that_none_takes_a_path():
    tools = {tool.name: tool.as_dict() for tool in TOOLS}
    assert len(tools) == len(TOOLS)
    assert {name: sorted(tool["inputSchema"]["properties"]) for name, tool in tools.items()} == {
        "firmware_plan": ["board_id", "project_id"],
        "bus_scan_plan": ["board_id"],
        "firmware_build": ["board_id", "project_id"],
        "bus_scan_build": ["board_id"],
        "bus_scan_check": ["log", "project_id", "swap"],
        "readings_check": [
            *("board_id", "hours", "humidity", "log", "pressure", "project_id"),
            "temperature",
        ],
        "bus_scan_flash_command": ["board_id", "port"],
        "project_flash_command": ["board_id", "bus_scan_log", "port", "project_id", "swap"],
    }
    optional = {"board_id", "hours", "temperature", "humidity", "pressure", "swap"}
    for name, tool in tools.items():
        schema = tool["inputSchema"]
        left_out = set(schema["properties"]) - set(schema["required"])
        may = {"swap"} if "bus_scan" in name else optional
        assert left_out == may & set(schema["properties"])
        hints = {"readOnlyHint": True, "openWorldHint": False}
        if name in BUILDS or name in CHECKS:
            hints.update({"readOnlyHint": False, "destructiveHint": name in BUILDS})
        assert tool["annotations"] == hints, name
        assert ("is kept in a file" in tool["description"]) == (name in CHECKS), name
        assert tool["description"] and all(
            argument["description"] for argument in schema["properties"].values()
        )
    json.dumps(tools)


def test_the_ranges_and_the_hours_are_numbers_and_every_other_argument_is_text():
    two = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}
    numbers = {name: two for name in ("temperature", "humidity", "pressure")}
    numbers["hours"] = {"type": "integer", "minimum": 1, "maximum": MAX_HOURS}
    for tool in TOOLS:
        for name, argument in tool.properties.items():
            told = {key: value for key, value in argument.items() if key != "description"}
            assert told == numbers.get(name, {"type": "string"}), name


class TestPlans:
    @pytest.mark.parametrize("board", BUS_SCAN_BOARD_IDS)
    def test_a_projects_plan_is_the_one_the_command_prints(self, place, board):
        plan = place.answered("firmware_plan", project_id=PROJECT_ID, board_id=board)
        printed = command(
            *("firmware-plan", place.manifest, "--work-folder", WORK),
            *("--board-id", board, "--parts", place.parts),
        )
        assert plan == json.loads(printed)
        assert plan["board_lookup"]["ref"] == "U1"

    def test_two_ids_and_none_given_names_both(self, place):
        said = place.declined("firmware_plan", project_id=PROJECT_ID)
        assert said.startswith("refused: board_id: ")
        assert all(board in said for board in BUS_SCAN_BOARD_IDS)

    def test_a_board_the_record_does_not_list(self, place):
        said = place.declined("firmware_plan", project_id=PROJECT_ID, board_id="esp32:esp32:other")
        assert said.startswith("refused: board_id: ")

    @pytest.mark.parametrize("board", BUS_SCAN_BOARD_IDS)
    def test_the_bus_scans_plan_is_the_one_the_command_prints(self, place, board):
        plan = place.answered("bus_scan_plan", board_id=board)
        printed = command("bus-scan-plan", "--work-folder", WORK, "--board-id", board)
        assert plan == json.loads(printed)

    def test_a_board_without_a_bus_scan(self, place):
        assert place.declined("bus_scan_plan", board_id="a:b:c").startswith("refused: board_id: ")

    @pytest.mark.parametrize("project", ["", "../x", "a/b", "a\\b", "C:x", "con", "A", "x.json"])
    def test_an_id_that_is_no_id(self, place, project):
        said = place.declined("firmware_plan", project_id=project, board_id=BOARD)
        assert said.startswith("refused: project_id: ")

    def test_an_unknown_project(self, place):
        said = place.declined("firmware_plan", project_id="other", board_id=BOARD)
        assert said.startswith("refused: OpenBuildCore has no project other: ")
        assert "other.json" in said

    def test_a_manifest_that_cannot_be_read(self, place):
        place.manifest.with_name("folder.json").mkdir()
        said = place.declined("firmware_plan", project_id="folder", board_id=BOARD)
        assert said.startswith("refused: a file could not be read: ")

    @pytest.mark.parametrize(
        "text, says",
        [
            ("{", "is not JSON"),
            pytest.param("[" * 200_000, "is not JSON", id="nested"),
            ("[]", f"is not the manifest of {PROJECT_ID}"),
            ('{"id": "other"}', f"is not the manifest of {PROJECT_ID}"),
            ("{}", f"is not the manifest of {PROJECT_ID}"),
        ],
    )
    def test_a_file_that_is_not_the_projects_manifest(self, place, text, says):
        place.manifest.write_text(text, encoding="utf-8")
        said = place.declined("firmware_plan", project_id=PROJECT_ID, board_id=BOARD)
        assert said.startswith("refused: ") and says in said


class TestBusScan:
    def check(self, place, text):
        return place.call("bus_scan_check", project_id=PROJECT_ID, log=place.log(text))

    @pytest.mark.parametrize("found, passed", [((SENSOR, DISPLAY), True), ((DISPLAY,), False)])
    def test_the_command_prints_and_keeps_the_same(self, place, found, passed):
        error, text = self.check(place, scan(*found))
        result = json.loads(text)
        assert (error, result["passed"], result["problems"] == []) == (False, passed, passed)
        # What to try comes last: an answer that a client cuts short loses that first.
        assert list(result)[-2:] == ["build_record_reference", "next_steps"]
        assert (result["next_steps"] == []) is passed
        # What the server had OpenBuildCore's script print, for the day of the log.
        preview, saved = place.base / "preview.json", place.base / "kept.json"
        preview.write_bytes(mcp_server._preview(mcp_server._project(PROJECT_ID), DAY)[0])
        printed = CliRunner().invoke(
            cli,
            [
                *("bus-scan-check", str(place.logs / LOG), "--json", "--save", str(saved)),
                *("--manifest", str(place.manifest), "--preview", str(preview)),
            ],
        )
        kept, expected = kept_by(place, result), json.loads(printed.output)
        assert kept == saved.read_bytes() and sha256(kept) == expected.pop("reference")["sha256"]
        assert result == {**expected, **SAVED}

    def test_the_log_by_its_name_alone(self, place):
        place.log(scan(SENSOR, DISPLAY))
        assert place.answered("bus_scan_check", project_id=PROJECT_ID, log=LOG)["passed"]

    def test_a_log_with_no_whole_scan_does_not_pass(self, place):
        error, text = self.check(place, scan(SENSOR, DISPLAY).splitlines()[0])
        assert not error and json.loads(text)["passed"] is False

    def test_a_project_with_no_bus_is_neither_passed_nor_failed(self, place):
        place.preview.write_text(json.dumps({**PREVIEW, "i2c": []}), encoding="utf-8")
        error, text = self.check(place, scan(SENSOR, DISPLAY))
        assert error and text.startswith("cannot be judged: preview: ")

    def test_a_log_that_is_not_there(self, place):
        said = place.declined("bus_scan_check", project_id=PROJECT_ID, log=LOG)
        assert said.startswith("cannot be judged: ") and "cannot be read" in said

    def test_a_log_that_is_too_long(self, place):
        log = place.log("\n" * 1_000_001)
        said = place.declined("bus_scan_check", project_id=PROJECT_ID, log=log)
        assert said == "cannot be judged: capture: is longer than 1000000 characters"

    @pytest.mark.parametrize(
        "name",
        [
            "",
            "serial-logs/",
            "build-record.json",
            "../serial-1-a.log",
            "serial-logs/../serial-1-a.log",
            "serial-logs/serial-logs/serial-1-a.log",
            "serial-logs\\serial-1-a.log",
            "/serial-1-a.log",
            "C:/logs/serial-1-a.log",
            "serial-1-a/../b.log",
            "serial-1-a.log\n",
            "serial-1-a.log:b",
            "serial-1-a.txt",
            "serial-1-A.log",
            "serial-1-.log",
            "serial--a.log",
            "serial-\u0661-a.log",
            "serial-12345678901234-a.log",
            f"serial-1-{'a' * 33}.log",
        ],
    )
    def test_what_is_not_the_name_of_a_log(self, place, name):
        said = place.declined("bus_scan_check", project_id=PROJECT_ID, log=name)
        assert said.startswith("cannot be judged: ") and "is not a log's name" in said

    @pytest.mark.parametrize("name", ["serial-0-a.log", f"serial-9999999999999-{'z_-9' * 8}.log"])
    def test_the_shortest_and_the_longest_name(self, place, name):
        log = place.log(scan(SENSOR, DISPLAY), name)
        assert place.answered("bus_scan_check", project_id=PROJECT_ID, log=log)["log"] == log


class TestPreview:
    def preview(self, place):
        return mcp_server._preview(mcp_server._project(PROJECT_ID), DAY)

    def test_how_it_is_called(self, place, monkeypatch):
        monkeypatch.setenv("SOME_KEY", "secret")
        monkeypatch.setenv("OBC_STORE", "somewhere")
        data, preview = self.preview(place)
        assert json.loads(data) == preview
        called = preview["called"]
        assert called["arguments"] == [
            *(PROJECT_ID, "--json", "--as-of", "2025-12-23", "--max-age-days", "30"),
            *("--parts", str(place.parts), "--spec", str(place.spec)),
        ]
        assert not {"SOME_KEY", "OBC_STORE", "PATH", OPENBUILDCORE} & set(called["environment"])
        assert called["isolated"] == 1
        # Without this it would have the server's own input: the client's messages.
        assert [program.stdin for program in place.started] == [subprocess.DEVNULL]

    @pytest.mark.parametrize(
        "script, says",
        [
            (f"print('{DECLINED}'); raise SystemExit(1)", "(exit code 1): no list; no part"),
            ("raise SystemExit(1)", "(exit code 1): it does not say why"),
            ("import sys; print('no such id', file=sys.stderr); sys.exit(2)", "2): no such id"),
            ("raise SystemExit('a notice\\nthe reason\\n')", "(exit code 1): the reason"),
            ("import os; os.write(2, b'caf\\xe9'); raise SystemExit(2)", "2): caf"),
            ("print('{}'); raise SystemExit('an error')", "(exit code 1): an error"),
            ("print('[]'); raise SystemExit('an error')", "(exit code 1): an error"),
            ("print('[' * 200000); raise SystemExit('an error')", "1): an error"),
            ("print('text')", "preview is not JSON"),
            ("print('[' * 200000)", "preview is not JSON"),
        ],
    )
    def test_when_there_is_none(self, place, script, says):
        place.script.write_text(script, encoding="utf-8")
        said = place.declined("bus_scan_check", project_id=PROJECT_ID, log=place.log(scan(SENSOR)))
        assert said.startswith("cannot be judged: OpenBuildCore") and says in said

    def test_a_crash_is_told_in_one_line(self, place, capsys):
        script = "def plan():\n    raise LookupError('no such part')\n\nplan()\n"
        place.script.write_text(script, encoding="utf-8")
        with pytest.raises(InputRefused) as caught:
            self.preview(place)
        assert str(caught.value) == (
            f"OpenBuildCore gives no preview of {PROJECT_ID} (exit code 1): "
            "LookupError: no such part"
        )
        # Where it crashed is for a person, who can read the server's error output.
        printed = capsys.readouterr()
        assert printed.out == "" and "Traceback" in printed.err and "in plan" in printed.err

    def test_a_long_error_is_cut(self, place):
        script = "import sys; sys.exit('the reason ' + 'a' * 5000)"
        place.script.write_text(script, encoding="utf-8")
        with pytest.raises(InputRefused) as caught:
            self.preview(place)
        assert "(exit code 1): the reason aa" in str(caught.value) and len(str(caught.value)) < 1200

    def test_one_that_does_not_end(self, place, monkeypatch):
        monkeypatch.setattr(mcp_server, "_PREVIEW_SECONDS", 1)
        place.script.write_text("import time; time.sleep(60)", encoding="utf-8")
        with pytest.raises(InputRefused, match="took more than 1 seconds"):
            self.preview(place)

    def test_a_manifest_that_changes_meanwhile(self, place):
        change = f"open({str(place.manifest)!r}, 'a').write(' '); print('{{}}')"
        place.script.write_text(change, encoding="utf-8")
        with pytest.raises(InputRefused, match="changed while it was read"):
            self.preview(place)


@pytest.fixture
def elf(place, monkeypatch):
    """The ELF file of the project's build, in a work folder that exists here.

    The program made from it is beside it.
    """

    def plan(*given):
        return plan_moved(plan_build(*given), str(place.base / "w"))

    monkeypatch.setattr(mcp_server, "plan_build", plan)
    out = place.base / "w" / "projects" / PROJECT_ID / "out"
    out.mkdir(parents=True)
    make_build(out / f"{PROJECT_SKETCH}.ino.elf")
    return out / f"{PROJECT_SKETCH}.ino.elf"


def readings_of(elf):
    """What a log holds after two readings of the build with this ELF file."""
    build = sha256(elf.read_bytes())
    return capture(line(1, elf=build), line(2, elf=build))


class TestReadings:
    def log(self, place, elf):
        return place.log(readings_of(elf))

    def ask(self, place, log, **ranges):
        given = {"project_id": PROJECT_ID, "board_id": BOARD, "log": log, **ranges}
        return place.call("readings_check", **given)

    @pytest.mark.parametrize(
        "ranges, passed",
        [
            ({}, True),
            ({"temperature": [20, 22.5], "humidity": None}, True),
            ({"pressure": [300, 400]}, False),
        ],
    )
    def test_the_command_prints_and_keeps_the_same(self, place, elf, ranges, passed):
        error, text = self.ask(place, self.log(place, elf), **ranges)
        assert not error, text
        given = [
            str(word)
            for name, limits in ranges.items()
            if limits
            for word in (f"--{name}", *limits)
        ]
        saved = place.base / "kept.json"
        given += ["--elf", str(elf), "--save", str(saved), "--json"]
        printed = CliRunner().invoke(cli, ["readings-check", str(place.logs / LOG), *given])
        result, expected = json.loads(text), {**json.loads(printed.output), **SAVED}
        assert list(result)[-2:] == ["build_record_reference", "next_steps"]
        kept = kept_by(place, result)
        assert kept == saved.read_bytes() and sha256(kept) == expected.pop("reference")["sha256"]
        assert result["passed"] is passed
        # The board's name in the log, which is not what the tools call a board_id.
        expected["board"] = expected.pop("board_id")
        assert expected["board"] == "adafruit-qtpy-esp32s3"
        assert result == expected
        assert (result["next_steps"] == []) is passed

    def test_readings_of_another_build_do_not_pass(self, place, elf):
        log = self.log(place, elf)
        make_build(elf, b" of a later build")
        error, text = self.ask(place, log)
        assert not error and json.loads(text)["passed"] is False

    @pytest.mark.parametrize("missing", [".elf", ".bin"])
    def test_no_build_is_neither_passed_nor_failed(self, place, elf, missing):
        log, path = self.log(place, elf), elf.with_suffix(missing)
        path.unlink()
        error, text = self.ask(place, log)
        assert error and text == f"cannot be judged: {path} cannot be read"

    def test_a_program_that_was_not_made_from_the_elf_file(self, place, elf):
        log = self.log(place, elf)
        elf.with_suffix(".bin").write_bytes(bytes(0xB0 + 64))
        error, text = self.ask(place, log)
        assert error and text.startswith("cannot be judged: ")
        assert f"does not hold the SHA-256 of {elf.name}" in text

    def test_a_log_that_is_too_long(self, place, elf):
        error, text = self.ask(place, place.log("\n" * (MAX_CAPTURE + 1)))
        assert error
        assert text == "cannot be judged: capture: is longer than 10000000 characters"

    def test_a_day_is_judged_and_kept_under_a_name_of_its_own(self, place, elf):
        log = place.log(capture(*minute(elf=sha256(elf.read_bytes()))))
        error, text = self.ask(place, log, hours=24)
        result = json.loads(text)
        assert not error and result["passed"] is True and result["next_steps"] == []
        assert result["hours"] == 24 and result["since_start"]["tries"] == 8646
        assert result["build_record_reference"]["id"].startswith("check-results/soak-")
        saved = ["--save", str(place.base / "kept.json")]
        given = ["--elf", str(elf), "--hours", "24", *saved]
        CliRunner().invoke(cli, ["readings-check", str(place.logs / LOG), *given])
        kept = kept_by(place, result)
        assert kept == (place.base / "kept.json").read_bytes()
        assert json.loads(kept)["format"] == "accelerapp-soak-result/1"
        # The same log without the hours is an ordinary check, in a file of its own.
        ordinary = json.loads(self.ask(place, log)[1])
        assert ordinary["passed"] is True and "since_start" not in ordinary
        assert ordinary["build_record_reference"]["id"].startswith("check-results/readings-")

    def test_hours_that_are_not_over(self, place, elf):
        log = place.log(capture(*minute(elf=sha256(elf.read_bytes()))))
        error, text = self.ask(place, log, hours=25)
        result = json.loads(text)
        assert not error and result["passed"] is False
        assert "24 h 0 min since its start, and 25 hour(s)" in result["problems"][0]
        (steps,) = [one["steps"] for one in result["next_steps"]]
        assert steps[0]["try"].startswith("Leave the board running")

    @pytest.mark.parametrize("hours", [0, MAX_HOURS + 1, 24.5, "24", True, [24]])
    def test_hours_that_cannot_be_asked_for(self, place, elf, hours):
        error, text = self.ask(place, self.log(place, elf), hours=hours)
        assert error and "hours" in text

    def test_a_long_log_is_read_to_its_end(self, place, elf):
        printed = "\n" * 2_000_000 + readings_of(elf)
        error, text = self.ask(place, place.log(printed, encoding="utf-16"))
        assert not error and json.loads(text)["passed"] is True

    @pytest.mark.parametrize("limits", [[5], [5, 1], ["1", "5"], {"low": 1}, 5, [True, 5], "15"])
    def test_a_range_that_is_none(self, place, elf, limits):
        error, text = self.ask(place, self.log(place, elf), temperature=limits)
        assert error and text.startswith("cannot be judged: ") and "temperature" in text

    def test_a_board_is_asked_for(self, place, elf):
        log = self.log(place, elf)
        said = place.declined("readings_check", project_id=PROJECT_ID, log=log)
        assert said.startswith("cannot be judged: board_id: ")

    def test_a_board_the_sketch_is_not_for(self, place, elf):
        asked = {"project_id": PROJECT_ID, "log": self.log(place, elf)}
        said = place.declined("readings_check", board_id="esp32:esp32:XIAO_ESP32S3_Plus", **asked)
        assert said.startswith("cannot be judged: board_id: env_monitor_modules is for ")
        assert said.endswith(", not for esp32:esp32:XIAO_ESP32S3_Plus")


class TestKeptResults:
    """The file a check keeps its result in. :meth:`Place.call` finds any other."""

    @pytest.fixture(params=CHECKS)
    def check(self, request, place, elf):
        """One of the two checks and what it is asked, for a log that it can judge."""
        if request.param == "readings_check":
            text, given = readings_of(elf), {"project_id": PROJECT_ID, "board_id": BOARD}
        else:
            text, given = scan(SENSOR, DISPLAY), {"project_id": PROJECT_ID}
        return request.param, {**given, "log": place.log(text)}

    def reference(self, place, check, **changes):
        tool, given = check
        return place.answered(tool, **{**given, **changes})["build_record_reference"]

    def test_its_name_and_the_reference_to_it(self, place, check):
        reference = self.reference(place, check)
        (path,) = place.kept.iterdir()
        found = sha256(path.read_bytes())
        name = check[0].replace("_check", "").replace("_", "-")
        assert path.name == f"{name}-1766450000000-{found[:12]}.json"
        assert reference == {
            "kind": "test_result",
            "id": f"check-results/{path.name}",
            "sha256": found,
        }
        assert RECORD_ID.fullmatch(reference["id"]) and RECORD_SHA256.fullmatch(found)

    def test_the_same_log_again_adds_nothing(self, place, check):
        first = self.reference(place, check)
        before = everything(place.records)
        # Without the folder in front it is the same log.
        assert self.reference(place, check, log=LOG) == first
        assert everything(place.records) == before

    def test_another_result_is_another_file(self, place, check):
        first, changes = self.reference(place, check), {}
        if check[0] == "readings_check":
            changes = {"temperature": [20, 22.5]}
        else:
            place.manifest.write_bytes(place.manifest.read_bytes() + b"\n")
        second = self.reference(place, check, **changes)
        assert first["id"] != second["id"]
        kept = {f"check-results/{path.name}" for path in place.kept.iterdir()}
        assert kept == {first["id"], second["id"]}

    def test_a_file_that_holds_something_else_is_refused_and_stays(self, place, check):
        self.reference(place, check)
        (path,) = place.kept.iterdir()
        # Changed by hand since.
        path.write_bytes(path.read_bytes()[:-9])
        assert place.declined(check[0], **check[1]) == (
            f"cannot be judged: the result was not kept: {path.name} is already there and "
            "holds something else; a kept result is never replaced"
        )

    def test_a_folder_that_cannot_be_made(self, place, check):
        place.kept.write_bytes(b"a file")
        assert place.declined(check[0], **check[1]).startswith(
            f"cannot be judged: the result was not kept: the folder {place.kept} cannot be made: "
        )

    def test_a_disk_that_is_full(self, place, check, monkeypatch):
        def full(handle):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(os, "fsync", full)
        error, text = place.ask(check[0], **check[1])
        assert error and text.startswith("cannot be judged: the result was not kept: ")
        assert text.endswith(".json cannot be written: No space left on device")
        assert list(place.kept.iterdir()) == []

    def test_a_ports_name_is_not_in_the_reference(self, place, check):
        # A build record refuses an id with the words "api" and "key" next to each other.
        text = (place.logs / LOG).read_bytes().decode()
        log = place.log(text, "serial-1766450000000-api_key.log")
        assert "key" not in self.reference(place, check, log=log)["id"]


class TestUploadCalls:
    @pytest.fixture
    def built(self, place, bench, monkeypatch):  # noqa: F811
        """The work folder, with a build of the bus scan and one of the project in it."""
        bench.build()
        build_for_upload(bench)
        monkeypatch.setattr(subprocess, "run", RUN)
        return bench

    def ask(self, place, text, **changes):
        given = {"project_id": PROJECT_ID, "board_id": BOARD, "port": "COM3"}
        return place.call(
            "project_flash_command", **{**given, "bus_scan_log": place.log(text), **changes}
        )

    def test_a_swap_is_judged_as_bus_scan_check_judged_it(self, place, built, swaps):
        place.preview.write_text(json.dumps(swapped()), encoding="utf-8")
        error, text = self.ask(place, scan(SENSOR, DISPLAY), swap="U2 --json")
        assert error and "swap: is not REF=ALTERNATE" in text
        assert swaps == []
        error, text = self.ask(place, scan(SENSOR, DISPLAY))
        assert (error, text) == (True, f"refused: {NOT_THE_SWAP}")
        assert swaps == [None]
        error, text = self.ask(place, scan(SENSOR, DISPLAY), swap=SWAP)
        assert not error, text
        assert swaps == [None, ("U2", SPARKFUN)]
        assert json.loads(text) == json.loads(self.plain(place, built))

    def plain(self, place, built):
        """What the call answers for the same build with the listed parts."""
        place.preview.write_text(json.dumps(PREVIEW), encoding="utf-8")
        error, text = self.ask(place, scan(SENSOR, DISPLAY))
        assert not error, text
        return text

    def test_the_bus_scans(self, place, built):
        arguments, reference = built.flash()
        answer = place.answered("bus_scan_flash_command", board_id=BOARD, port="COM3")
        assert answer == {
            "command": display_lines(arguments),
            "build_record_reference": reference,
            "if_it_fails": if_it_fails(),
        }
        assert list(answer)[-1] == "if_it_fails"

    def test_a_projects_is_the_one_the_two_commands_print(self, place, built, tmp_path):
        error, text = self.ask(place, scan(SENSOR, DISPLAY))
        assert not error, text
        answer = json.loads(text)
        kept = tmp_path / "scan.json"
        command(
            *("bus-scan-check", place.logs / LOG, "--manifest", place.manifest),
            *("--preview", place.preview, "--save", kept),
        )
        printed = command(
            *("flash-command", "--board-id", BOARD, "--port", "COM3", "--work-folder", WORK),
            *("--binary-path", f"{WORK}\\projects\\{PROJECT_ID}\\out"),
            *("--manifest", place.manifest, "--bus-scan", kept),
        )
        # The command prints no steps: nothing has failed yet, and its last line is the reference.
        assert list(answer)[-1] == "if_it_fails" and answer.pop("if_it_fails") == if_it_fails()
        reference = answer.pop("build_record_reference")
        lines = answer.pop("command") + [f"build record reference: {json.dumps(reference)}"]
        assert printed.splitlines() == lines
        assert answer == SAVED

    @pytest.mark.parametrize("log, says", [(scan(DISPLAY), "U2"), ("", "no whole scan")])
    def test_a_scan_that_did_not_pass(self, place, built, log, says):
        error, text = self.ask(place, log)
        assert error and text.startswith("refused: the bus scan did not pass: ")
        assert says in text and "upload" not in text

    def test_a_scan_that_cannot_be_judged(self, place, built):
        place.preview.write_text(json.dumps({**PREVIEW, "i2c": []}), encoding="utf-8")
        error, text = self.ask(place, scan(SENSOR, DISPLAY))
        assert error and text.startswith("refused: preview: ")

    @pytest.mark.parametrize("port", ["/dev/ttyUSB0", "COM0", "COM3 & calc", ""])
    def test_a_port_that_is_none(self, place, built, port):
        for error, text in (
            self.ask(place, scan(SENSOR, DISPLAY), port=port),
            place.call("bus_scan_flash_command", board_id=BOARD, port=port),
        ):
            assert error and text.startswith("refused: port: ")

    @pytest.mark.parametrize("project", ["bus-scan", PROJECT_ID])
    def test_a_build_that_has_changed(self, place, built, project):
        for path in (built.base / "projects" / project / "out").glob("*.ino.bin"):
            path.write_bytes(path.read_bytes() + b"x")
        if project == "bus-scan":
            error, text = place.call("bus_scan_flash_command", board_id=BOARD, port="COM3")
        else:
            error, text = self.ask(place, scan(SENSOR, DISPLAY))
        assert error and text.startswith("refused: ")

    def test_no_build(self, place, bench, monkeypatch):  # noqa: F811
        monkeypatch.setattr(subprocess, "run", RUN)
        error, text = self.ask(place, scan(SENSOR, DISPLAY))
        assert error and text.startswith("refused: ")
        said = place.declined("bus_scan_flash_command", board_id=BOARD, port="COM3")
        assert said.startswith("refused: ")


#: What each tool that builds is called with, the variables it reads, and its folder.
BUILDS = {
    "firmware_build": (
        {"project_id": PROJECT_ID, "board_id": BOARD},
        [OPENBUILDCORE, OPENPARTSCORE, WORK_FOLDER, ARDUINO_CLI],
        PROJECT_FOLDER,
    ),
    "bus_scan_build": ({"board_id": BOARD}, [WORK_FOLDER, ARDUINO_CLI], PROJECT),
}


class TestBuilds:
    def ask(self, place, bench, tool, **changes):  # noqa: F811
        """What a call answers, when ``arduino-cli`` makes the program it should."""
        arguments = {**BUILDS[tool][0], **changes}
        board = arguments["board_id"]
        sketch = PROJECT_SKETCH if tool == "firmware_build" else SKETCHES[board]
        bench.cli.outputs = {f"{sketch}.ino.bin": board.encode()}
        return place.ask(tool, **arguments)

    def built(self, place, bench, tool, **changes):  # noqa: F811
        """The record a build answers with, and the one it saved."""
        error, text = self.ask(place, bench, tool, **changes)
        assert not error, text
        folder = bench.base / BUILDS[tool][2]
        assert not (folder / "building").exists()
        return json.loads(text), json.loads((folder / "build-record.json").read_text("utf-8"))

    @pytest.mark.parametrize("board", PROJECT_BOARDS)
    def test_a_projects_is_the_one_the_command_makes(self, place, bench, board):  # noqa: F811
        answer, saved = self.built(place, bench, "firmware_build", board_id=board)
        printed = command(
            *("firmware-build", place.manifest, "--board-id", board, "--parts", place.parts),
            *("--work-folder", WORK, "--arduino-cli", bench.program),
        )
        assert answer == json.loads(printed)
        assert answer.pop("board_lookup")["ref"] == "U1"
        assert answer == saved

    @pytest.mark.parametrize("board", SKETCHES)
    def test_a_bus_scans_is_the_one_the_command_makes(self, place, bench, board):  # noqa: F811
        answer, saved = self.built(place, bench, "bus_scan_build", board_id=board)
        printed = command(
            *("bus-scan-build", "--board-id", board),
            *("--work-folder", WORK, "--arduino-cli", bench.program),
        )
        assert answer == saved == json.loads(printed)

    def test_what_was_built_can_be_uploaded(self, place, bench, monkeypatch):  # noqa: F811
        answer, _ = self.built(place, bench, "firmware_build")
        monkeypatch.setattr(subprocess, "run", RUN)
        target = {**BUILDS["firmware_build"][0], "port": "COM3"}
        log = place.log(scan(SENSOR, DISPLAY))
        upload = place.answered("project_flash_command", bus_scan_log=log, **target)
        (program,) = answer["output_files"]
        assert upload["build_record_reference"]["sha256"] == program["sha256"]

    def test_two_ids_and_none_given_names_both(self, place, bench):  # noqa: F811
        said = place.declined("firmware_build", project_id=PROJECT_ID)
        assert said.startswith("refused: board_id: ")
        assert all(board in said for board in PROJECT_BOARDS)
        assert bench.cli.calls == []

    def test_the_only_id_is_taken_when_none_is_given(self, place, bench):  # noqa: F811
        only = PROJECT_BOARDS[1]
        listed = record([entry(only, "the only one")], "4.0.0", id="boards/adafruit-qtpy-esp32s3")
        place.board.write_text(json.dumps(listed), encoding="utf-8")
        bench.cli.outputs = {f"{PROJECT_SKETCH}.ino.bin": b"program"}
        error, text = place.ask("firmware_build", project_id=PROJECT_ID)
        assert not error, text
        assert json.loads(text)["board_id"] == only

    @pytest.mark.parametrize("tool", BUILDS)
    @pytest.mark.parametrize(
        "change, why",
        [
            (lambda bench, folder: (folder / "building").mkdir(), "work_folder: "),
            (lambda bench, folder: setattr(bench.cli, "platforms", []), "installed: "),
            (lambda bench, folder: bench.program.unlink(), "arduino_cli: "),
        ],
        ids=["another build is running", "the core is not installed", "no arduino-cli"],
    )
    def test_a_refusal_deletes_nothing(self, place, bench, tool, change, why):  # noqa: F811
        self.built(place, bench, tool)
        change(bench, bench.base / BUILDS[tool][2])
        before = len(bench.cli.calls)
        # This fails when a file is gone, or is not what it was.
        said = place.declined(tool, **BUILDS[tool][0])
        assert said.startswith(f"refused: {why}")
        # The stand-in makes the same files every time, so they cannot show a compile.
        assert "compile" not in bench.cli.words()[before:]

    @pytest.mark.parametrize("tool", BUILDS)
    def test_a_compile_that_fails_says_how_it_ended(self, place, bench, tool):  # noqa: F811
        self.built(place, bench, tool)
        bench.cli.compile_code, bench.cli.printed = 1, b"no space left on device\n"
        folder = bench.base / BUILDS[tool][2]
        assert self.ask(place, bench, tool) == (
            True,
            "the build failed: the compile ended with 1. Its output is in "
            f"{folder / 'compile.log'}:\nno space left on device",
        )
        assert not (folder / "build-record.json").exists()
        assert not (folder / "building").exists()

    @pytest.mark.parametrize("tool", BUILDS)
    def test_a_file_error_is_a_failed_build(self, place, bench, tool, monkeypatch):  # noqa: F811
        def full(*_):
            raise OSError("no space left")

        monkeypatch.setattr(build_run.os, "replace", full)
        assert self.ask(place, bench, tool) == (
            True,
            "the build failed: a file could not be read, written or deleted: no space left",
        )
        assert not (bench.base / BUILDS[tool][2] / "building").exists()

    @pytest.mark.parametrize("tool", BUILDS)
    def test_a_program_that_fails_before_the_compile(self, place, bench, tool):  # noqa: F811
        self.built(place, bench, tool)
        bench.cli.question_code = 7
        before = len(bench.cli.calls)
        said = place.declined(tool, **BUILDS[tool][0])
        assert said.startswith("the build failed: arduino-cli version ")
        assert said.endswith(" ended with 7: went wrong")
        assert "compile" not in bench.cli.words()[before:]
        assert not (bench.base / BUILDS[tool][2] / "building").exists()

    @pytest.mark.parametrize("tool", BUILDS)
    def test_it_asks_for_what_it_needs_and_no_more(
        self, place, bench, tool, monkeypatch  # noqa: F811
    ):
        arguments, needs, _ = BUILDS[tool]
        for name in VARIABLES - set(needs):
            monkeypatch.delenv(name)
        self.built(place, bench, tool)
        for name in needs:
            with monkeypatch.context() as patch:
                patch.delenv(name)
                said = place.declined(tool, **arguments)
            assert said == f"refused: {name} is not set in this server's configuration"
        monkeypatch.setenv(ARDUINO_CLI, "arduino-cli.exe")
        said = place.declined(tool, **arguments)
        assert said == f"refused: {ARDUINO_CLI} is not a full path: arduino-cli.exe"


#: What each tool that needs no build is called with, and the variables it reads.
NEEDS = {
    "firmware_plan": (
        {"project_id": PROJECT_ID, "board_id": BOARD},
        [OPENBUILDCORE, OPENPARTSCORE, WORK_FOLDER],
    ),
    "bus_scan_plan": ({"board_id": BOARD}, [WORK_FOLDER]),
    "bus_scan_check": (
        {"project_id": PROJECT_ID, "log": LOG},
        [OPENBUILDCORE, OPENPARTSCORE, REFUSAL_SPEC, BUILD_RECORDS],
    ),
}
FOLDERS = {OPENBUILDCORE, OPENPARTSCORE, REFUSAL_SPEC, BUILD_RECORDS}
VARIABLES = {*FOLDERS, WORK_FOLDER, ARDUINO_CLI}


class TestSettings:
    @pytest.mark.parametrize("tool", NEEDS)
    def test_a_tool_asks_for_what_it_needs_and_no_more(self, place, monkeypatch, tool):
        place.log(scan(SENSOR, DISPLAY))
        arguments, needs = NEEDS[tool]
        for name in VARIABLES - set(needs):
            monkeypatch.delenv(name)
        place.answered(tool, **arguments)
        assert bool(place.started) == (REFUSAL_SPEC in needs)
        for name in needs:
            for value in ("", " ", None):
                with monkeypatch.context() as patch:
                    patch.setenv(name, value or "")
                    if value is None:
                        patch.delenv(name)
                    said = place.declined(tool, **arguments)
                assert f"{name} is not set in this server's configuration" in said

    @pytest.mark.parametrize("name", sorted(FOLDERS))
    def test_a_folder_that_is_not_a_full_path(self, place, monkeypatch, name):
        place.log(scan(SENSOR, DISPLAY))
        monkeypatch.setenv(name, "somewhere")
        said = place.declined("bus_scan_check", project_id=PROJECT_ID, log=LOG)
        assert f"{name} is not a full path: somewhere" in said

    def test_the_planner_checks_the_work_folder(self, place, monkeypatch):
        monkeypatch.setenv(WORK_FOLDER, "C:\\w")
        said = place.declined("bus_scan_plan", board_id=BOARD)
        assert said.startswith("refused: work_folder: ")


class TestProcess:
    def test_only_the_protocol_reaches_the_client(self, monkeypatch):
        def loud():
            print("a stray line, caf\u00e9 \udc80")
            return {}

        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "loud"}}
        given, out, errors = io.BytesIO(json.dumps(request).encode()), io.BytesIO(), io.BytesIO()
        monkeypatch.setattr(mcp_server, "TOOLS", [Tool("loud", "", {}, (), loud)])
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=given))
        monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=out))
        monkeypatch.setattr(sys, "stderr", io.TextIOWrapper(errors, encoding="cp1252"))
        mcp_server.main()
        assert json.loads(out.getvalue())["result"]["isError"] is False
        assert errors.getvalue().decode("utf-8").rstrip() == "a stray line, caf\u00e9 \\udc80"

    def test_the_server_itself(self, place):
        place.log(scan(SENSOR, DISPLAY))
        requests = [
            ("initialize", {"protocolVersion": "2024-11-05"}),
            ("tools/list", {}),
            *(
                ("tools/call", {"name": tool, "arguments": arguments})
                for tool, (arguments, _) in NEEDS.items()
            ),
        ]
        lines = [json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})]
        for number, (method, params) in enumerate(requests):
            message = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
            lines.append(json.dumps(message))
        run = subprocess.run(
            [sys.executable, "-m", "accelerapp.firmware.mcp_server"],
            input="\n".join(lines).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "PYTHONPATH": str(Path(mcp_server.__file__).parents[2])},
            timeout=120,
        )
        assert (run.returncode, run.stderr) == (0, b"")
        first, second, *called = [json.loads(one)["result"] for one in run.stdout.splitlines()]
        assert first["serverInfo"] == {"name": "accelerapp-firmware", "version": __version__}
        assert [tool["name"] for tool in second["tools"]] == [tool.name for tool in TOOLS]
        for (tool, (arguments, _)), result in zip(NEEDS.items(), called):
            assert result["isError"] is False
            assert json.loads(result["content"][0]["text"]) == place.answered(tool, **arguments)
        assert len(called) == len(NEEDS)


SWAP = f"U2={SPARKFUN}"
NOT_THE_SWAP = "OpenBuildCore's preview is not of the swap that was asked for"


@pytest.fixture
def swaps(monkeypatch):
    """The swap each call for OpenBuildCore's preview had, in the order of the calls."""
    seen, real = [], mcp_server._preview

    def preview(project, day, swap=None):
        seen.append(swap)
        return real(project, day, swap)

    monkeypatch.setattr(mcp_server, "_preview", preview)
    return seen


class TestSwap:
    """The tools that judge a scan against the parts take the build's swap."""

    @pytest.fixture
    def fitted(self, place):
        """A log of a passing scan, and OpenBuildCore gives the swapped project's preview."""
        place.preview.write_text(json.dumps(swapped()), encoding="utf-8")
        return place.log(scan(SENSOR, DISPLAY))

    def test_openbuildcore_is_asked_in_one_word(self, place):
        project = mcp_server._project(PROJECT_ID)
        _, plain = mcp_server._preview(project, DAY)
        _, preview = mcp_server._preview(project, DAY, ("U2", SPARKFUN))
        assert preview["called"]["arguments"] == [*plain["called"]["arguments"], f"--swap={SWAP}"]

    def test_the_answer_and_the_kept_result_name_the_swap(self, place, fitted, swaps):
        answer = place.answered("bus_scan_check", project_id=PROJECT_ID, log=fitted, swap=SWAP)
        block = {"ref": "U2", "from": ADAFRUIT, "to": SPARKFUN}
        assert answer["passed"] and answer["swap"] == block
        assert swaps == [("U2", SPARKFUN)]
        kept = json.loads((place.records / answer["build_record_reference"]["id"]).read_bytes())
        assert kept["format"] == "accelerapp-bus-scan-result/1"
        assert kept["result"]["swap"] == block
        assert [part["part_id"] for part in kept["result"]["parts"]][0] == SPARKFUN
        assert kept["result"]["notes"][0].startswith(f"Judged with {SPARKFUN} as U2, ")

    @pytest.mark.parametrize("given", [{}, {"swap": None}])
    def test_without_a_swap_neither_has_the_word(self, place, swaps, given):
        log = place.log(scan(SENSOR, DISPLAY))
        answer = place.answered("bus_scan_check", project_id=PROJECT_ID, log=log, **given)
        kept = (place.records / answer["build_record_reference"]["id"]).read_bytes()
        assert "swap" not in answer and b"swap" not in kept
        assert swaps == [None]

    @pytest.mark.parametrize("asked", [None, f"U3={SPARKFUN}", "U2=electronic/another-part"])
    def test_a_preview_of_another_build_is_refused(self, place, fitted, asked):
        given = {} if asked is None else {"swap": asked}
        text = place.declined("bus_scan_check", project_id=PROJECT_ID, log=fitted, **given)
        assert text == f"cannot be judged: {NOT_THE_SWAP}"

    def test_a_preview_without_the_swap_is_refused(self, place):
        log = place.log(scan(SENSOR, DISPLAY))
        text = place.declined("bus_scan_check", project_id=PROJECT_ID, log=log, swap=SWAP)
        assert text == f"cannot be judged: {NOT_THE_SWAP}"

    @pytest.mark.parametrize("swap", ["U2", "--json", f"U2={SPARKFUN} --manifest=x", "$(calc)"])
    def test_a_swap_written_another_way_starts_nothing(self, place, fitted, swap):
        text = place.declined("bus_scan_check", project_id=PROJECT_ID, log=fitted, swap=swap)
        assert text.startswith("cannot be judged: swap: is not REF=ALTERNATE")
        assert place.started == []
