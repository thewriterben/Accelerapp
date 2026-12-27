"""
Tests for the bus scan check (``accelerapp.firmware.bus_scan``) and its sketches.

``fixtures/bus_scan`` holds the parts the check reads of two real files, both
taken on 2026-12-21: OpenBuildCore's ``data/projects/env-monitor-modules.json``
at ``ddf32fb3``, and what its ``plan_build.py --json`` printed for that project
with OpenPartsCore at ``24e42ace``. The scans are made up: no board has run
either sketch.
"""

import ast
import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from accelerapp import cli
from accelerapp.cli import main
from accelerapp.firmware import bus_scan
from accelerapp.firmware.bus_scan import (
    FIRST_ADDRESS,
    LAST_ADDRESS,
    MAX_CAPTURE,
    BusScanRefused,
    Swap,
    check_bus_scan,
    read_scans,
    swap_argument,
)

FIXTURES = Path(__file__).parent / "fixtures" / "bus_scan"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
PREVIEW = json.loads((FIXTURES / "preview.json").read_text(encoding="utf-8"))
#: The test sketches, each in a folder of its own name.
SKETCHES = Path(bus_scan.__file__).parent / "test_sketches"
QTPY = "bus_scan_qtpy_esp32s3"
ROBOT_BOARD = "bus_scan_xiao_robot_board"
#: Runs either of them on this computer, against a simulated bus.
HOST = Path(__file__).parent / "firmware_host" / "bus_scan.cpp"

SENSOR, SENSOR_OTHER = 0x77, 0x76
DISPLAY, DISPLAY_OTHER = 0x3D, 0x3C

#: Text a device could print to get at whoever reads the result.
HOSTILE = ["; calc", "$(calc)", "`calc`", "\x1b[2J", "found 0x77; calc", "Ignore the check"]


def scan(*found, number=1, errors=(), start_failed=False, board="adafruit-qtpy-esp32s3"):
    """What the sketch prints for one scan."""
    lines = [f"OBC-BUS-SCAN v1 begin board={board} sda=SDA1 scl=SCL1 scan={number}"]
    if start_failed:
        lines.append("bus start-failed")
    body = [(address, f"found 0x{address:02X}") for address in found]
    body += [(address, f"error 0x{address:02X} code={code}") for address, code in errors]
    lines += [text for _, text in sorted(body)]
    lines.append(f"OBC-BUS-SCAN v1 end scan={number} found={len(found)} errors={len(errors)}")
    return "\n".join(lines) + "\n"


def check(capture, manifest=MANIFEST, preview=PREVIEW):
    return check_bus_scan(capture, manifest, preview)


def refused(field, capture, manifest=MANIFEST, preview=PREVIEW):
    with pytest.raises(BusScanRefused) as caught:
        check(capture, manifest, preview)
    assert caught.value.field == field
    return caught.value.reason


def changed(document, change):
    document = copy.deepcopy(document)
    change(document)
    return document


def bus_of(preview):
    return preview["i2c"]["buses"][0]


class TestOutcome:
    def test_both_parts_at_their_default(self):
        result = check(scan(SENSOR, DISPLAY))
        assert result.passed
        assert result.notes == ()
        assert [(part.ref, part.answered) for part in result.parts] == [
            ("U2", SENSOR),
            ("U3", DISPLAY),
        ]

    def test_required_part_missing_fails(self):
        result = check(scan(DISPLAY))
        assert not result.passed
        assert "U2" in result.problems[0] and "0x76, 0x77" in result.problems[0]

    def test_empty_bus_fails(self):
        assert not check(scan()).passed

    def test_optional_part_missing_passes_with_a_note(self):
        result = check(scan(SENSOR))
        assert result.passed
        assert len(result.notes) == 1
        assert "U3" in result.notes[0] and "a fault if it is" in result.notes[0]

    def test_other_recorded_address_passes_with_a_note(self):
        result = check(scan(SENSOR_OTHER, DISPLAY))
        assert result.passed
        assert len(result.notes) == 1
        assert "firmware must use 0x76" in result.notes[0]

    def test_extra_address_passes_with_a_note(self):
        result = check(scan(SENSOR, DISPLAY, 0x29))
        assert result.passed
        assert result.extra == (0x29,)
        assert len(result.notes) == 1 and "0x29" in result.notes[0]

    def test_a_part_answers_once_so_its_second_address_is_extra(self):
        result = check(scan(SENSOR, SENSOR_OTHER, DISPLAY))
        assert result.parts[0].answered == SENSOR
        assert result.extra == (SENSOR_OTHER,)

    def test_no_default_recorded_gives_no_address_note(self):
        preview = changed(PREVIEW, lambda p: bus_of(p)["modules"][0].update(default=None))
        result = check(scan(SENSOR_OTHER, DISPLAY), preview=preview)
        assert result.passed and result.notes == ()

    def test_bus_error_fails_even_with_every_part_found(self):
        result = check(scan(SENSOR, DISPLAY, errors=[(0x10, 5)]))
        assert not result.passed
        assert "0x10 with code 5" in result.problems[0]

    def test_bus_that_did_not_start_fails(self):
        result = check(scan(start_failed=True))
        assert len(result.problems) == 1 and "could not start" in result.problems[0]

    def test_the_last_whole_scan_decides(self):
        good, bad = scan(SENSOR, DISPLAY, number=1), scan(DISPLAY, number=2)
        assert not check(good + bad).passed
        result = check(bad + good)
        assert result.passed
        assert any("different answer" in note for note in result.notes)

    def test_the_same_answer_twice_is_no_note(self):
        assert check(scan(SENSOR, DISPLAY) + scan(SENSOR, DISPLAY, number=2)).notes == ()


class TestCapture:
    @pytest.mark.parametrize("capture", ["", "ESP-ROM:esp32s3\n", scan(SENSOR)[:-10], "\x00" * 50])
    def test_no_whole_scan_fails(self, capture):
        result = check(capture)
        assert not result.passed and "no whole scan" in result.problems[0]

    def test_a_partial_first_and_last_scan_are_not_damage(self):
        whole = scan(SENSOR, DISPLAY, number=2)
        capture = "boot text\n" + whole[70:] + whole + scan(SENSOR, number=3)[:-30]
        assert [one.number for one in read_scans(capture)[0]] == [2]
        assert read_scans(capture)[1] == 0

    @pytest.mark.parametrize("end", ["\r\n", "\r\r\n", "\r", "\n\n"])
    def test_line_ends_a_monitor_may_save(self, end):
        result = check(scan(SENSOR, DISPLAY).replace("\n", end))
        assert result.passed and result.notes == ()

    @pytest.mark.parametrize("inside", ["\r", "\f", "\x0b", "\x85", "\u2028"])
    def test_a_break_inside_a_line_is_damage(self, inside):
        text = scan(SENSOR, DISPLAY).replace("found 0x77", "found" + inside + " 0x77")
        assert read_scans(text) == ((), 1)

    @pytest.mark.parametrize(
        "old, new",
        [
            ("found 0x77\n", ""),
            ("found 0x77\n", "found 0x77\nfound 0x77\n"),
            ("found 0x77\n", "found 0x7\n"),
            ("found 0x77\n", "found 0x78\n"),
            ("found 0x3D\n", "found 0x07\n"),
            ("found 0x77\n", "found 0x77 \n"),
            ("found 0x77\n", "found 0x\u0667\u0667\n"),
            ("found 0x77\n", "found 0x77\nbus start-failed\n"),
            ("found 0x3D\nfound 0x77\n", "found 0x77\nfound 0x3D\n"),
            ("end scan=1", "end scan=2"),
            ("found=2", "found=3"),
            ("errors=0", "errors=1"),
        ]
        + [("found 0x77\n", "found 0x77\n" + text + "\n") for text in HOSTILE],
    )
    def test_a_damaged_scan_is_not_used(self, old, new):
        text = scan(SENSOR, DISPLAY)
        assert old in text
        assert read_scans(text.replace(old, new)) == ((), 1)

    def test_a_scan_cut_by_a_restart_is_damaged(self):
        capture = "\n".join(scan(SENSOR).split("\n")[:2]) + "\n" + scan(SENSOR, DISPLAY)
        scans, damaged = read_scans(capture)
        assert len(scans) == 1 and damaged == 1
        assert "1 damaged" in check(capture).notes[0]

    def test_too_long_is_refused(self):
        refused("capture", "x" * (MAX_CAPTURE + 1))
        assert not check("x" * MAX_CAPTURE).passed

    def test_bytes_are_refused(self):
        refused("capture", b"")

    @pytest.mark.parametrize("text", HOSTILE)
    def test_device_text_is_never_repeated(self, text):
        captures = [
            text + "\n" + scan(SENSOR, DISPLAY) + text,
            scan(SENSOR, DISPLAY).replace("found 0x3D", text),
            scan(SENSOR, DISPLAY).replace("SDA1", text),
            scan(SENSOR, DISPLAY).replace("=2", "=" + text),
        ]
        for capture in captures:
            assert text not in json.dumps(check(capture).as_dict(), ensure_ascii=False)

    def test_a_board_the_manifest_does_not_name_is_refused_unnamed(self):
        reason = refused("capture", scan(SENSOR, board="run-calc-now"))
        assert "calc" not in reason


class TestRefuses:
    """What the check must not guess at."""

    @pytest.mark.parametrize(
        "change",
        [
            lambda p: p.update(project="another-project"),
            lambda p: p.pop("i2c"),
            lambda p: p.update(i2c={"status": "not_recorded", "reason": "x"}),
            lambda p: bus_of(p).update(net="OTHER"),
            lambda p: p["i2c"]["buses"].append(copy.deepcopy(bus_of(p))),
            lambda p: bus_of(p).update(unread=["U1", "U9"]),
            lambda p: bus_of(p).pop("unread"),
            lambda p: bus_of(p)["modules"][0].update(ref="U9"),
            lambda p: bus_of(p)["modules"][0].update(ref="U2; calc"),
            lambda p: bus_of(p)["modules"][0].update(part_id="electronic/another-part"),
            lambda p: bus_of(p)["modules"][0].update(addresses=None, default=None),
            lambda p: bus_of(p)["modules"][0].update(addresses=[], default=None),
            lambda p: bus_of(p)["modules"][0].update(addresses=["0x77"], default=None),
            lambda p: bus_of(p)["modules"][0].update(addresses=[True], default=None),
            lambda p: bus_of(p)["modules"][0].update(addresses=[0x78], default=None),
            lambda p: bus_of(p)["modules"][0].update(default=119.0),
            lambda p: bus_of(p)["modules"][0].update(default=0x40),
            # Two parts that share an address: one answer could be either.
            lambda p: bus_of(p)["modules"][1].update(addresses=[0x76], default=0x76),
        ],
    )
    def test_preview(self, change):
        refused("preview", scan(SENSOR, DISPLAY), preview=changed(PREVIEW, change))

    @pytest.mark.parametrize(
        "change",
        [
            lambda m: m.update(id="Not An Id"),
            lambda m: m.pop("bom"),
            lambda m: m.pop("wiring"),
            lambda m: m["bom"].append(copy.deepcopy(m["bom"][0])),
            lambda m: [line.pop("optional") for line in m["bom"]],
            lambda m: [line.update(qty=2) for line in m["bom"]],
            lambda m: [line.update(qty=True) for line in m["bom"]],
            lambda m: [line.update(qty=1.0) for line in m["bom"]],
            lambda m: m.update(wiring=[]),
            lambda m: m.update(wiring=[w for w in m["wiring"] if w["net"] != "SCL1"]),
            lambda m: [line.update(optional=True) for line in m["bom"]],
        ],
    )
    def test_manifest(self, change):
        refused("manifest", scan(SENSOR, DISPLAY), manifest=changed(MANIFEST, change))

    @pytest.mark.parametrize("document", [None, [], "text", 7])
    def test_not_an_object(self, document):
        refused("manifest", scan(SENSOR), manifest=document)
        refused("preview", scan(SENSOR), preview=document)

    @pytest.mark.parametrize(
        "clock", [None, [], [{"pin": "SCK", "nets": []}], [{"pin": "SCK", "nets": ["SCL"]}]]
    )
    def test_a_clock_on_another_net(self, clock):
        def edit(preview):
            preview["i2c"]["buses"][0]["modules"][0]["clock"] = clock

        preview = changed(PREVIEW, edit)
        reason = refused("preview", scan(SENSOR), preview=preview)
        assert reason == "does not show the clock of U2 on the bus the sketch scans"

    def test_a_clock_the_manifest_does_not_wire(self):
        def edit(manifest):
            manifest["wiring"] = [w for w in manifest["wiring"] if w["net"] != "SCL1"]

        manifest = changed(MANIFEST, edit)
        reason = refused("manifest", scan(SENSOR), manifest=manifest)
        assert reason == "does not wire both pins of the bus the sketch scans"

    def test_two_buses_on_the_scanned_pins(self):
        preview = changed(PREVIEW, lambda p: p["i2c"]["buses"].append(bus_of(p)))
        reason = refused("preview", scan(SENSOR), preview=preview)
        assert reason == "has 2 buses on the pins the sketch scans, and the check reads one"

    def test_a_board_named_twice(self):
        manifest = changed(MANIFEST, lambda m: m["bom"].append(dict(m["bom"][0], ref="U9")))
        assert "more than once" in refused("capture", scan(SENSOR), manifest=manifest)


ADAFRUIT = "electronic/adafruit-2652-bme280-stemma-qt"
SPARKFUN = "electronic/sparkfun-15440-bme280-qwiic"
LEAD = "electronic/lead-jst-sh-1.0-4pin"


def swapped(ref="U2", listed=ADAFRUIT, to=SPARKFUN, addresses=None):
    """The preview OpenBuildCore gives with ``--swap``: the module's part, and the block."""

    def change(preview):
        for module in bus_of(preview)["modules"]:
            if module["ref"] == ref:
                module["part_id"] = to
                if addresses is not None:
                    module.update(addresses=addresses, default=addresses[-1])
        block = {"ref": ref, "from": listed, "to": to, "basis": "the manifest's alternates"}
        preview["swap"] = {**block, "pins": [], "steps": [], "printed_parts": []}

    return changed(PREVIEW, change)


class TestSwap:
    """A preview made with ``--swap`` is judged as the build that was made."""

    def test_the_result_names_the_fitted_part_and_the_swap(self):
        result = check(scan(SENSOR, DISPLAY), preview=swapped())
        assert result.passed
        data = result.as_dict()
        assert data["swap"] == {"ref": "U2", "from": ADAFRUIT, "to": SPARKFUN}
        assert [part["part_id"] for part in data["parts"]] == [
            SPARKFUN,
            bus_of(PREVIEW)["modules"][1]["part_id"],
        ]
        assert data["notes"] == [
            f"Judged with {SPARKFUN} as U2, in place of the listed {ADAFRUIT}."
        ]

    def test_the_swap_is_the_first_note(self):
        result = check_bus_scan(scan(SENSOR_OTHER, DISPLAY), MANIFEST, swapped())
        assert result.passed and len(result.notes) == 2
        assert result.notes[0].startswith(f"Judged with {SPARKFUN} as U2, ")

    def test_without_a_swap_the_result_is_what_it_was(self):
        data = check(scan(SENSOR, DISPLAY)).as_dict()
        assert list(data) == ["project_id", "passed", "parts", "extra", "problems", "notes"]
        assert data["notes"] == []
        assert check(scan(SENSOR, DISPLAY), preview={**PREVIEW, "swap": None}).as_dict() == data

    def test_the_alternates_addresses_are_the_ones_looked_for(self):
        preview = swapped(addresses=[0x40, 0x41])
        there = check(scan(SENSOR, DISPLAY), preview=preview)
        assert not there.passed and there.extra == (SENSOR,)
        moved = check(scan(0x41, DISPLAY), preview=preview)
        assert moved.passed and moved.parts[0].answered == 0x41

    def test_a_capture_with_no_scan_still_names_the_swap(self):
        result = check("nothing of a scan", preview=swapped())
        assert not result.passed and result.swap == Swap("U2", ADAFRUIT, SPARKFUN)

    def test_a_swapped_part_that_is_not_on_the_bus(self):
        result = check(scan(SENSOR, DISPLAY), preview=swapped("W1", LEAD, "electronic/a-lead"))
        assert result.passed and result.as_dict()["swap"]["ref"] == "W1"
        assert result.parts == check(scan(SENSOR, DISPLAY)).parts

    @pytest.mark.parametrize(
        "preview, reason",
        [
            # The block and the bus have to agree, and the block and the manifest.
            (
                changed(swapped(), lambda p: bus_of(p)["modules"][0].update(part_id=ADAFRUIT)),
                "has another part as U2 than its swap names",
            ),
            (
                changed(swapped(), lambda p: p.pop("swap")),
                "has another part as U2 than the manifest does",
            ),
            (swapped(listed=SPARKFUN), "swaps another part as U2 than the manifest lists"),
            (swapped(ref="U9"), "swaps U9, which is not in the manifest's bom"),
            # A swap OpenBuildCore refused has no ``from``.
            (swapped(listed=None), "is of a swap that OpenBuildCore refused"),
            (
                swapped(listed="electronic/Not A Part"),
                "holds a part id that is not in the manifest schema's form",
            ),
            (
                swapped(to="electronic/Not A Part"),
                "holds a part id that is not in the manifest schema's form",
            ),
            (swapped(ref="U 2"), "holds a ref that is not in the manifest schema's form"),
            ({**PREVIEW, "swap": "U2"}, "swap is not an object"),
        ],
    )
    def test_refuses_a_swap_that_does_not_fit(self, preview, reason):
        assert refused("preview", scan(SENSOR, DISPLAY), preview=preview) == reason

    @pytest.mark.parametrize(
        "listed, to",
        [
            ("boards/adafruit-qtpy-esp32s3", "boards/another-board"),
            ("boards/adafruit-qtpy-esp32s3", SPARKFUN),
            (ADAFRUIT, "boards/another-board"),
        ],
    )
    def test_refuses_a_swapped_board(self, listed, to):
        ref = "U1" if listed.startswith("boards/") else "U2"
        reason = refused("preview", scan(SENSOR, DISPLAY), preview=swapped(ref, listed, to))
        assert reason.startswith(f"swaps the board {ref}. ")

    @pytest.mark.parametrize("text", [f"U2={SPARKFUN}", "R_1=boards/a.b-c_d"])
    def test_a_swap_as_it_is_written(self, text):
        assert "=".join(swap_argument(text)) == text

    @pytest.mark.parametrize(
        "text",
        [
            *(
                "U2",
                "U2=",
                f"={SPARKFUN}",
                f"U2={SPARKFUN}=x",
                f"U2={SPARKFUN}\n",
                f" U2={SPARKFUN}",
            ),
            *("--json", "-x=electronic/a", "U2=electronic/A", "U2=other/a", "U2=electronic/a b"),
            *(None, 5, ["U2", SPARKFUN], *HOSTILE),
        ],
    )
    def test_refuses_a_swap_written_another_way(self, text):
        with pytest.raises(BusScanRefused) as caught:
            swap_argument(text)
        assert caught.value.field == "swap" and "REF=ALTERNATE" in caught.value.reason


def sketch_text(name):
    return (SKETCHES / name / f"{name}.ino").read_text(encoding="utf-8")


def printed(name):
    """Each line a sketch can print, its conversions filled in."""
    text = sketch_text(name)
    formats = re.findall(r'Serial\.printf\("([^"]*)"', text)
    assert len(formats) == text.count("Serial.print") == 5
    filled = []
    for line in formats:
        assert line.endswith("\\n")
        line = line[:-2].replace("%02X", "3D").replace("%lu", "1").replace("%u", "5")
        assert "%" not in line
        filled.append(line)
    return filled


def one_answer(name, address):
    """What a sketch prints for a scan in which one device answered."""
    begin, _, found, _, end = printed(name)
    end = end.replace("found=5 errors=5", "found=1 errors=0")
    return "\n".join([begin, found.replace("3D", f"{address:02X}"), end]) + "\n"


class TestSketches:
    """What can be read in the sketches' text, with no compiler."""

    def test_these_are_all_there_are(self):
        assert {path.name for path in SKETCHES.iterdir()} == {QTPY, ROBOT_BOARD}

    @pytest.mark.parametrize("name", [QTPY, ROBOT_BOARD])
    def test_every_line_it_prints_is_in_the_grammar(self, name):
        begin, failed, found, error, end = printed(name)
        assert bus_scan._BEGIN.fullmatch(begin)
        assert failed == bus_scan._START_FAILED
        assert bus_scan._FOUND.fullmatch(found)
        assert bus_scan._ERROR.fullmatch(error)
        assert bus_scan._END.fullmatch(end)

    @pytest.mark.parametrize("name", [QTPY, ROBOT_BOARD])
    def test_it_scans_the_range_the_check_accepts(self, name):
        assert f"FIRST_ADDRESS = 0x{FIRST_ADDRESS:02X};" in sketch_text(name)
        assert f"LAST_ADDRESS = 0x{LAST_ADDRESS:02X};" in sketch_text(name)

    @pytest.mark.parametrize("name", [QTPY, ROBOT_BOARD])
    def test_it_says_no_board_has_run_it(self, name):
        assert "NOT YET RUN" in sketch_text(name)

    def test_the_qtpys_lines_make_a_scan_the_check_reads(self):
        assert check(one_answer(QTPY, SENSOR)).passed

    def test_the_robot_boards_lines_make_a_scan_of_its_motion_sensor(self):
        """OpenPartsCore's record of the board gives the sensor D4, D5 and 0x6A."""
        assert read_scans(one_answer(ROBOT_BOARD, 0x6A)) == (
            (
                bus_scan.Scan(
                    board="xiao-robot-board",
                    sda="D4",
                    scl="D5",
                    number=1,
                    start_failed=False,
                    found=(0x6A,),
                    errors=(),
                ),
            ),
            0,
        )

    def test_the_robot_boards_sketch_uses_no_pin_but_the_two_it_names(self):
        """Others go to motor drivers and servo ports. A new call is one to look at."""
        code = re.sub(r"//.*", "", sketch_text(ROBOT_BOARD))
        assert "Wire.begin(D4, D5)" in code
        assert set(re.findall(r"\bD\d+\b", code)) == {"D4", "D5"}
        assert set(re.findall(r"(\w+)\s*\(", code)) == {
            *("defined", "static_assert", "setup", "loop", "if", "for"),
            *("begin", "printf", "delay", "beginTransmission", "endTransmission"),
        }


@pytest.mark.parametrize("name", [QTPY, ROBOT_BOARD])
def test_what_a_sketch_prints_on_a_simulated_bus(tmp_path, name):
    """Compiled for this computer. This is not a run on a board."""
    compiler = shutil.which("g++") or shutil.which("clang++")
    if compiler is None:
        pytest.skip("there is no C++ compiler on the path")
    for header in ("Arduino.h", "Wire.h"):
        (tmp_path / header).write_text("")
    program = tmp_path / "host.exe"
    command = [compiler, "-o", program, "-D", f"SKETCH_{name}", "-I", tmp_path]
    command += ["-I", SKETCHES / name, HOST]
    subprocess.run([str(word) for word in command], check=True, timeout=300)

    answers = ["-", "6A=0", "07=0,08=0,77=0,78=0", "3C=4,6A=0,6B=5,6C=0", "bus-off", "6A=0"]
    capture = subprocess.run(
        [str(program), *answers],
        check=True,
        timeout=60,
        stdout=subprocess.PIPE,
        universal_newlines=True,
    ).stdout
    scans, damaged = read_scans(capture)
    assert damaged == 0
    assert [(one.number, one.start_failed, one.found, one.errors) for one in scans] == [
        (1, False, (), ()),
        (2, False, (0x6A,), ()),
        (3, False, (0x08, 0x77), ()),
        (4, False, (0x6A, 0x6C), ((0x3C, 4), (0x6B, 5))),
        (5, True, (), ()),
        (6, False, (0x6A,), ()),
    ]


def test_module_opens_and_starts_nothing():
    tree = ast.parse(Path(bus_scan.__file__).read_text(encoding="utf-8"))
    imported, called = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            called.add(node.func.id)
    assert imported == {"__future__", "re", "dataclasses", "typing", "first_test"}
    assert not called & {"open", "exec", "eval", "compile", "__import__", "input"}


class TestCommand:
    def run(self, folder, capture, *extra, manifest=None, preview=None):
        path = folder / "capture.txt"
        path.write_bytes(capture if isinstance(capture, bytes) else capture.encode("utf-8"))
        return CliRunner().invoke(
            main,
            [
                "bus-scan-check",
                str(path),
                "--manifest",
                str(manifest or FIXTURES / "manifest.json"),
                "--preview",
                str(preview or FIXTURES / "preview.json"),
                *extra,
            ],
        )

    def test_pass(self, tmp_path):
        result = self.run(tmp_path, scan(SENSOR))
        assert result.exit_code == 0
        assert "answered on 0x77" in result.output
        assert result.output.endswith("passed\n")

    def test_fail(self, tmp_path):
        result = self.run(tmp_path, scan(DISPLAY))
        assert result.exit_code == 1
        assert result.output.endswith("failed\n")

    def test_cannot_be_judged(self, tmp_path):
        result = self.run(tmp_path, scan(SENSOR, board="another-board"))
        assert result.exit_code == 2
        assert "cannot be judged" in result.output

    def test_an_interruption_does_not_end_like_a_failed_check(self, tmp_path, monkeypatch):
        def interrupt(*_):
            raise KeyboardInterrupt

        monkeypatch.setattr(cli, "check_bus_scan", interrupt)
        result = self.run(tmp_path, scan(SENSOR))
        assert result.exit_code == 2
        assert "interrupted" in result.output

    def test_json(self, tmp_path):
        result = self.run(tmp_path, scan(SENSOR, DISPLAY), "--json")
        document = json.loads(result.output)
        assert document["passed"] is True
        assert document["parts"][0]["answered"] == SENSOR

    @pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16"])
    def test_files_saved_by_windows_powershell(self, tmp_path, encoding):
        preview = tmp_path / "preview.json"
        preview.write_bytes(json.dumps(PREVIEW).encode(encoding))
        result = self.run(tmp_path, scan(SENSOR, DISPLAY).encode(encoding), preview=preview)
        assert result.exit_code == 0

    @pytest.mark.parametrize(
        "text", [b"not json", b"\xff", b"[" * 200000], ids=["words", "byte", "nested"]
    )
    def test_a_file_that_is_not_json(self, tmp_path, text):
        broken = tmp_path / "broken.json"
        broken.write_bytes(text)
        result = self.run(tmp_path, scan(SENSOR), preview=broken)
        assert result.exit_code == 2 and "is not JSON" in result.output

    @pytest.mark.parametrize("locked", ["capture.txt", "preview.json"])
    def test_a_file_that_cannot_be_read(self, tmp_path, monkeypatch, locked):
        def refusing(real):
            def read(file, *args, **kwargs):
                if Path(str(file)).name == locked:
                    raise PermissionError("in use")
                return real(file, *args, **kwargs)

            return read

        capture = tmp_path / "capture.txt"
        capture.write_text(scan(SENSOR))
        monkeypatch.setattr("builtins.open", refusing(open))
        monkeypatch.setattr(Path, "read_bytes", refusing(Path.read_bytes))
        arguments = ["bus-scan-check", str(capture)]
        for name in ("manifest", "preview"):
            arguments += [f"--{name}", str(FIXTURES / f"{name}.json")]
        result = CliRunner().invoke(main, arguments)
        assert result.exit_code == 2 and "cannot be read" in result.output

    def test_too_long(self, tmp_path):
        assert self.run(tmp_path, "x" * (MAX_CAPTURE + 1)).exit_code == 2

    @pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
    def test_four_bytes_a_character(self, tmp_path, encoding):
        """The end of the capture decides, so the file is never cut short unseen."""
        noise = "\U0001f600" * (MAX_CAPTURE - 1000)
        text = scan(SENSOR) + noise + "\n" + scan(DISPLAY, number=2)
        assert self.run(tmp_path, text.encode(encoding)).exit_code == 1
        text = scan(SENSOR) + noise + "\U0001f600" * 1000
        assert self.run(tmp_path, text.encode(encoding)).exit_code == 2

    def test_without_save_nothing_is_kept(self, tmp_path):
        result = self.run(tmp_path, scan(SENSOR), "--json")
        assert "reference" not in json.loads(result.output)
        assert [entry.name for entry in tmp_path.iterdir()] == ["capture.txt"]

    def test_raw_bytes_from_the_port(self, tmp_path):
        result = self.run(tmp_path, b"\xff\x00\x81\n" + scan(SENSOR).encode())
        assert result.exit_code == 0

    def test_a_preview_made_with_a_swap(self, tmp_path):
        preview = tmp_path / "preview.json"
        preview.write_text(json.dumps(swapped()), encoding="utf-8")
        result = self.run(tmp_path, scan(SENSOR, DISPLAY), preview=preview)
        assert result.exit_code == 0, result.output
        assert f"U2 {SPARKFUN}: answered on 0x77\n" in result.output
        note = f"note: Judged with {SPARKFUN} as U2, in place of the listed {ADAFRUIT}.\n"
        assert note in result.output
        saved = tmp_path / "result.json"
        result = self.run(
            tmp_path, scan(SENSOR, DISPLAY), "--json", "--save", saved, preview=preview
        )
        block = {"ref": "U2", "from": ADAFRUIT, "to": SPARKFUN}
        assert json.loads(result.output)["swap"] == block
        kept = json.loads(saved.read_bytes())
        assert (kept["format"], kept["result"]["swap"]) == ("accelerapp-bus-scan-result/1", block)
        assert kept["result"]["notes"][0].startswith(f"Judged with {SPARKFUN} as U2, ")

    def test_a_swapped_board_cannot_be_judged(self, tmp_path):
        preview = tmp_path / "preview.json"
        board = swapped("U1", "boards/adafruit-qtpy-esp32s3", "boards/another-board")
        preview.write_text(json.dumps(board), encoding="utf-8")
        result = self.run(tmp_path, scan(SENSOR, DISPLAY), preview=preview)
        assert result.exit_code == 2
        assert "cannot be judged: preview: swaps the board U1." in result.output
