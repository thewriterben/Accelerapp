"""Tests for the env-monitor-modules sketch and the check that reads what it prints.

No board and no serial port is involved. The lines are made up here, except in
``TestSketchOnASimulatedSensor``, which compiles the sketch for this computer and
runs it against the simulated sensor in ``firmware_host``.
"""

import ast
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from accelerapp.cli import main
from accelerapp.firmware import readings
from accelerapp.firmware.readings import (
    BOARD_ID,
    MAX_CAPTURE,
    PROJECT_ID,
    SENSOR_RANGE,
    ReadingsRefused,
    check_readings,
)

MODULE = Path(readings.__file__)
SKETCH = MODULE.parent / "project_sketches" / "env_monitor_modules" / "env_monitor_modules.ino"
DRIVER = SKETCH.parent / "src" / "bme280"
HOST = Path(__file__).parent / "firmware_host"

ELF = "5a" * 32
OTHER_ELF = "a5" * 32


def line(
    n=1, outcome=None, *, elf=ELF, boot="0a1b2c3d", up_s=None, t="21.50", h="45.20", p="990.00"
):
    """One line of the sketch, by default the reading of try ``n``."""
    up_s = 10 * (n - 1) if up_s is None else up_s
    outcome = outcome or f"sensor=0x77 temperature_c={t} humidity_pct={h} pressure_hpa={p}"
    return (
        f"OBC-READING v1 project={PROJECT_ID} board={BOARD_ID} elf={elf} boot={boot} "
        f"n={n} up_s={up_s} {outcome}"
    )


def capture(*lines):
    return "".join(f"{one}\r\n" for one in lines)


def refusal(*arguments, **named):
    with pytest.raises(ReadingsRefused) as caught:
        check_readings(*arguments, **named)
    return caught.value


class TestReadings:
    def test_good_readings_pass(self):
        lines = [line(4, t="21.50"), line(5, t="-3.25", h="0.01"), line(6, t="22.00", h="99.99")]
        result = check_readings(capture(*lines))
        assert result.passed and result.problems == ()
        assert (result.project_id, result.board_id) == (PROJECT_ID, BOARD_ID)
        assert result.elf_sha256 == ELF
        assert (result.readings, result.failed, result.missing, result.seconds) == (3, 0, 0, 20)
        assert [(q.name, q.unit, q.lowest, q.highest, q.expected) for q in result.quantities] == [
            ("temperature", "C", -3.25, 22.0, None),
            ("humidity", "%", 0.01, 99.99, None),
            ("pressure", "hPa", 990.0, 990.0, None),
        ]

    @pytest.mark.parametrize(
        "value", [{"t": "-39.99"}, {"t": "84.99"}, {"h": "0.01"}, {"p": "300.01"}, {"p": "1099.99"}]
    )
    def test_reading_just_inside_the_sensor_range_passes(self, value):
        assert check_readings(line(**value)).passed

    @pytest.mark.parametrize(
        "name, value",
        [
            ("temperature", {"t": "-40.00"}),
            ("temperature", {"t": "85.00"}),
            ("temperature", {"t": "-41.00"}),
            ("temperature", {"t": "900.00"}),
            ("humidity", {"h": "0.00"}),
            ("humidity", {"h": "-0.00"}),
            ("humidity", {"h": "100.00"}),
            ("pressure", {"p": "300.00"}),
            ("pressure", {"p": "1100.00"}),
            ("pressure", {"p": "0.00"}),
        ],
    )
    def test_reading_at_or_beyond_an_end_of_the_sensor_range_fails(self, name, value):
        result = check_readings(capture(line(1), line(2, **value), line(3)))
        assert len(result.problems) == 1
        assert result.problems[0].startswith(f"1 of 3 {name} readings are not inside")
        assert result.readings == 3

    def test_given_range_includes_its_ends(self):
        expected = {"temperature": (15, 30), "humidity": (20.5, 80), "pressure": (300, 1100)}
        lines = [line(1, t="15.00", h="20.50"), line(2, t="30.00", h="80.00")]
        result = check_readings(capture(*lines), expected)
        assert result.passed
        assert [q.expected for q in result.quantities] == [(15, 30), (20.5, 80), (300, 1100)]
        assert not any("No range was given" in note for note in result.notes)

    @pytest.mark.parametrize("outside", ["14.99", "30.01"])
    def test_reading_outside_a_given_range_fails(self, outside):
        lines = [line(1), line(2, t=outside), line(3)]
        result = check_readings(capture(*lines), {"temperature": (15, 30)})
        assert result.problems == (
            "1 of 3 temperature readings are outside the range given, 15 to 30 C.",
        )
        assert "No range was given for humidity, pressure" in result.notes[-1]

    def test_no_reading_leaves_the_quantities_empty(self):
        result = check_readings(line(1, "failed bus=off"), {"temperature": (15, 30)})
        assert [(q.lowest, q.highest) for q in result.quantities] == [(None, None)] * 3
        assert len(result.problems) == 1


class TestFailedTries:
    @pytest.mark.parametrize(
        "outcome, why",
        [
            ("bus=off", "The last one: the board could not start the I2C bus."),
            (
                "at_0x77=-2 at_0x76=-4",
                "0x77, no answer, or the exchange broke off; on 0x76, someth",
            ),
            (
                "at_0x77=-4 at_0x76=-2",
                "something answered that does not say it is a BME280; on 0x76",
            ),
            ("at_0x77=-6 at_0x76=-2", "on 0x77, the sensor did not finish its reset"),
            ("at_0x77=-100 at_0x76=-2", "on 0x77, the sensor made no new measurement"),
            ("at_0x77=1 at_0x76=-5", "on 0x77, code 1; on 0x76, code -5."),
        ],
    )
    def test_one_failed_try_fails_the_check_and_says_why(self, outcome, why):
        result = check_readings(capture(line(1), line(2, f"failed {outcome}"), line(3)))
        assert (result.readings, result.failed, result.missing) == (2, 1, 0)
        assert len(result.problems) == 1
        assert result.problems[0].startswith("1 of 3 tries gave no reading.")
        assert why in result.problems[0]

    def test_the_last_failure_is_the_one_explained(self):
        lines = [line(1, "failed bus=off"), line(2, "failed at_0x77=-100 at_0x76=-2")]
        problem = check_readings(capture(*lines)).problems[0]
        assert "made no new measurement" in problem and "could not start" not in problem

    def test_line_cut_inside_its_last_code_is_still_a_failed_try(self):
        whole = line(2, "failed at_0x77=-2 at_0x76=-100")
        for lost, left in ((1, "-10"), (2, "-1")):
            result = check_readings(capture(line(1)) + whole[:-lost])
            assert (result.readings, result.failed) == (1, 1)
            assert f"on 0x76, code {left}." in result.problems[0]
        assert check_readings(capture(line(1)) + whole[:-3]).failed == 0


class TestRuns:
    def test_only_the_lines_since_the_last_start_are_checked(self):
        lines = [line(7, "failed bus=off"), line(8, t="85.00"), line(1, boot="ffffffff")]
        result = check_readings(capture(*lines))
        assert result.passed and result.readings == 1
        assert "holds 1 earlier run(s)" in result.notes[0]

    def test_another_build_is_another_run(self):
        result = check_readings(capture(line(1), line(2, elf=OTHER_ELF)))
        assert (result.elf_sha256, result.readings) == (OTHER_ELF, 1)

    def test_the_run_that_is_last_in_the_file_is_the_one_judged(self):
        older, newer = line(1, "failed bus=off", boot="00000001"), line(1, boot="00000002")
        assert check_readings(capture(older, newer)).passed
        assert not check_readings(capture(newer, older)).passed

    def test_missing_tries_are_counted(self):
        result = check_readings(capture(line(3), line(4), line(9)))
        assert result.passed and result.missing == 4
        assert any("no line of 4 of the tries" in note for note in result.notes)

    def test_joined_captures_of_one_run_are_one_run(self):
        first, second = capture(line(1), line(2)), capture(line(5), line(6))
        result = check_readings(first + second)
        assert (result.readings, result.missing, result.seconds) == (4, 2, 50)

    @pytest.mark.parametrize(
        "lines",
        [
            [line(1), line(1)],
            [line(2), line(1, up_s=20)],
            [line(1, up_s=30), line(2, up_s=20)],
            [line(1), line(1, boot="ffffffff"), line(2)],
            [line(1), line(1, elf=OTHER_ELF), line(2)],
            [line(2), line(1), line(1, boot="ffffffff")],
        ],
        ids=[
            "repeated",
            "count-back",
            "clock-back",
            "earlier-start-again",
            "earlier-build-again",
            "count-back-in-an-earlier-run",
        ],
    )
    def test_lines_out_of_order_are_refused(self, lines):
        refused = refusal(capture(*lines))
        assert refused.field == "capture" and "not in order" in refused.reason

    def test_earlier_run_of_another_build_does_not_fail(self):
        text = capture(line(1, elf=OTHER_ELF), line(1))
        assert check_readings(text, elf_sha256=ELF).passed
        assert not check_readings(text, elf_sha256=OTHER_ELF).passed

    def test_two_tries_in_the_same_second_are_in_order(self):
        assert check_readings(capture(line(1, up_s=5), line(2, up_s=5))).passed

    def test_build(self):
        assert check_readings(line()).notes[0].startswith("No build was given")
        given = check_readings(line(), elf_sha256=ELF)
        assert given.passed and not any("build" in note for note in given.notes)
        other = check_readings(line(), elf_sha256=OTHER_ELF)
        assert len(other.problems) == 1 and "Another build" in other.problems[0]


class TestWhatTheDevicePrints:
    @pytest.mark.parametrize("text", ["", "\r\n\r\n", "hello\n", line()[:-1], "12:00:01 " + line()])
    def test_no_whole_line_of_the_sketch_fails(self, text):
        result = check_readings(text)
        assert not result.passed and len(result.problems) == 1
        assert "no whole line of the sketch" in result.problems[0]
        assert (result.elf_sha256, result.readings, result.quantities) == (None, 0, ())

    @pytest.mark.parametrize(
        "other",
        [
            line(2) + " ",
            line(2) + "; calc",
            " " + line(2),
            line(2, t="21.5"),
            line(2, t="nan"),
            line(2, t="+21.50"),
            line(2, t="2\u0661.50"),
            line(2, up_s="010"),
            line(0, up_s=5),
            line(2, elf=ELF.upper()),
            line(2, elf=ELF[:-1]),
            line(2, boot="0a1b2c3"),
            line(2).replace("0x77", "0x78"),
            line(2).replace(PROJECT_ID, "env-monitor"),
            line(2).replace(BOARD_ID, "another-board"),
            line(2).replace("v1", "v2"),
            line(2)[:200] + line(3)[-60:],
            line(2, "failed at_0x77=-2"),
            line(2, "failed bus=off at_0x77=-2 at_0x76=-2"),
            line(2).replace(" up_s", "\fup_s"),
        ],
    )
    def test_line_outside_the_grammar_is_counted_and_never_repeated(self, other):
        marked = check_readings(capture(line(1), other, "<script>MARK</script>", line(3)))
        assert marked.passed and marked.readings == 2
        assert marked.notes[0].startswith("2 line(s) in the capture are not whole lines")
        said = json.dumps(marked.as_dict())
        assert "MARK" not in said and "calc" not in said and "another-board" not in said

    @pytest.mark.parametrize("end", ["\n", "\r\n", "\r", "\r\r\n"])
    def test_line_ends(self, end):
        result = check_readings(end.join([line(1), line(2), ""]))
        assert result.passed and result.readings == 2
        assert not any("whole lines" in note for note in result.notes)

    def test_longest_capture(self):
        whole = line() + "\n"
        filled = whole + "x" * (MAX_CAPTURE - len(whole))
        assert check_readings(filled).readings == 1
        assert "longer than" in refusal(filled + "x").reason

    def test_a_day_of_lines_fits(self):
        longest = line(9999, up_s=99999, t="-21.50", h="100.00", p="1013.25") + "\r\n"
        assert len(longest) * 24 * 60 * 6 < MAX_CAPTURE

    def test_many_runs_are_read_quickly(self):
        lines = [line(1, boot=f"{number:08x}") for number in range(MAX_CAPTURE // 240)]
        assert f"holds {len(lines) - 1} earlier" in check_readings(capture(*lines)).notes[0]


class TestRefusals:
    @pytest.mark.parametrize("given", [None, b"text", 5])
    def test_capture_must_be_text(self, given):
        assert refusal(given).field == "capture"

    @pytest.mark.parametrize("given", ["", ELF[:-1], ELF.upper(), ELF + "\n", 5, b"5a" * 32])
    def test_build_must_be_a_sha256(self, given):
        assert refusal(line(), elf_sha256=given).field == "elf_sha256"

    @pytest.mark.parametrize("given", [[], "temperature", {"Temperature": (1, 2)}, {5: (1, 2)}])
    def test_ranges_must_be_by_name(self, given):
        assert refusal(line(), given).field == "expected"

    @pytest.mark.parametrize(
        "given", [None, 5, "15", ("15", "30"), (1,), (1, 2, 3), (True, 30), (None, 3), {1: 2, 3: 4}]
    )
    def test_range_must_be_two_numbers(self, given):
        refused = refusal(line(), {"temperature": given})
        assert (refused.field, refused.reason) == ("temperature", "the range must be two numbers")

    @pytest.mark.parametrize(
        "given",
        [
            (30, 15),
            (20, 20),
            (float("nan"), 30),
            (15, float("nan")),
            (-40.01, 30),
            (15, 85.01),
            (float("-inf"), float("inf")),
            (15, 10**400),
        ],
    )
    def test_range_must_be_in_order_and_within_the_sensor_range(self, given):
        refused = refusal(line(), {"temperature": given})
        assert refused.field == "temperature" and "-40 to 85 C" in refused.reason

    def test_whole_sensor_range_may_be_given(self):
        whole = {name: (least, most) for name, (_, least, most) in SENSOR_RANGE.items()}
        assert check_readings(line(), whole).passed


class TestSketch:
    #: The ids git gives these files in Bosch's repository
    #: boschsensortec/BME280_SensorAPI at the tag bme280_v3.5.1.
    DRIVER_FILES = {
        "LICENSE": "315dfa23097dbf96367cd4033ac557698844b1f0",
        "bme280.c": "515d17473de4072f823a0a8d394acf6747f91fe1",
        "bme280.h": "d0b06f0a1c1085d508e4602f51d8c410baba3438",
        "bme280_defs.h": "43d86d1f0a057262801f2f581060be4d02a6a7f2",
    }

    def test_driver_is_unchanged(self):
        found = {}
        for path in DRIVER.iterdir():
            data = path.read_bytes()
            found[path.name] = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
        assert found == self.DRIVER_FILES

    def test_sensor_range_is_the_driver_s(self):
        source = (DRIVER / "bme280.c").read_text(encoding="utf-8")
        ends = {}
        for name, end, value in re.findall(r"double (\w+)_(min|max) = (-?[0-9.]+);", source):
            ends.setdefault((name, end), set()).add(float(value))
        ours = {}
        for name, (_, least, most) in SENSOR_RANGE.items():
            pascals = 100 if name == "pressure" else 1
            ours[name, "min"], ours[name, "max"] = {least * pascals}, {most * pascals}
        assert ends == ours

    def test_what_it_prints_is_what_the_check_reads(self):
        source = SKETCH.read_text(encoding="ascii")
        quoted = re.findall(r'(?:sizeof\(outcome\)|Serial\.printf\(),? ?"([^"]*)"', source)
        *outcomes, whole = [one.replace("\\n", "\n") for one in quoted]
        assert len(outcomes) == 3 and whole.count("%s") == 2
        off, failed, reading = outcomes
        read = [
            check_readings(whole % (ELF, 7, 1, 0, outcome), elf_sha256=ELF)
            for outcome in (off, failed % (-2, -100), reading % (0x77, 21.5, 45.2, 990))
        ]
        assert [(one.readings, one.failed) for one in read] == [(0, 1), (0, 1), (1, 0)]
        assert [q.lowest for q in read[2].quantities] == [21.5, 45.2, 990]
        assert not any("whole lines" in note for one in read for note in one.notes)

    def test_folder_name_and_warning(self):
        assert SKETCH.stem == SKETCH.parent.name
        assert "NOT YET RUN" in SKETCH.read_text(encoding="ascii")


@pytest.fixture(scope="module")
def run_sketch(tmp_path_factory):
    """Compiles the sketch and the driver for this computer. Gives a function to run them."""
    compiler = shutil.which("g++") or shutil.which("clang++")
    if compiler is None:
        pytest.skip("there is no C++ compiler on the path")
    folder = tmp_path_factory.mktemp("host")
    for name in ("Arduino.h", "Wire.h", "esp_app_desc.h", "esp_random.h", "esp_timer.h"):
        (folder / name).write_text('#include "host.h"\n')
    program = folder / "host.exe"
    command = [compiler, "-o", program, "-I", folder, "-I", HOST, "-I", SKETCH.parent]
    command += [HOST / "main.cpp", "-x", "c", DRIVER / "bme280.c"]
    subprocess.run([str(word) for word in command], check=True, timeout=300)

    def run(*tries, boot="0a1b2c3d"):
        return subprocess.run(
            [str(program), boot, *tries],
            check=True,
            timeout=60,
            stdout=subprocess.PIPE,
            universal_newlines=True,
        ).stdout

    return run


class TestSketchOnASimulatedSensor:
    #: What firmware_host gives as the hash of the ELF file.
    HOST_ELF = bytes(range(32)).hex()

    def test_reads_the_sensor_at_either_address(self, run_sketch):
        printed = run_sketch("works", "at-0x76")
        assert "sensor=0x77 " in printed and "sensor=0x76 " in printed
        result = check_readings(printed, elf_sha256=self.HOST_ELF)
        assert result.passed and (result.readings, result.seconds) == (2, 10)
        values = [(q.lowest, q.highest) for q in result.quantities]
        assert values == [(25.08, 25.08), (45.0, 45.0), (1006.53, 1006.53)]

    @pytest.mark.parametrize(
        "sensor, outcome",
        [
            ("absent", "at_0x77=-2 at_0x76=-2"),
            ("other-part", "at_0x77=-4 at_0x76=-2"),
            ("breaks-off", "at_0x77=-2 at_0x76=-2"),
            ("no-start", "at_0x77=-100 at_0x76=-2"),
            ("too-slow", "at_0x77=-100 at_0x76=-2"),
            ("bus-off", "bus=off"),
        ],
    )
    def test_says_why_there_is_no_reading(self, run_sketch, sensor, outcome):
        printed = run_sketch(sensor)
        assert printed.endswith(f" failed {outcome}\n")
        assert check_readings(printed).failed == 1

    def test_true_value_equal_to_the_one_after_a_reset_is_a_reading(self, run_sketch):
        assert check_readings(run_sketch("at-0x80000")).passed

    def test_result_cut_to_the_end_of_the_range_fails(self, run_sketch):
        result = check_readings(run_sketch("works", "too-hot"))
        assert result.quantities[0].highest == 85.0
        assert result.problems[0].startswith("1 of 2 temperature readings are not inside")

    def test_reads_again_when_the_sensor_is_back(self, run_sketch):
        result = check_readings(run_sketch("works", "absent", "works", "bus-off", "works"))
        assert (result.readings, result.failed, result.missing, result.seconds) == (3, 2, 0, 40)

    def test_restart_is_a_new_run(self, run_sketch):
        first, second = run_sketch("bus-off"), run_sketch("works", boot="1")
        assert "boot=00000001 n=1 up_s=0 " in second
        result = check_readings(first + second)
        assert result.passed and "1 earlier run" in result.notes[0]


class TestCommand:
    def run(self, tmp_path, text, *options):
        path = tmp_path / "capture.log"
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return CliRunner().invoke(main, ["readings-check", str(path), *options])

    def test_pass(self, tmp_path):
        outcome = self.run(tmp_path, capture(line(1), line(2, t="22.00")))
        assert outcome.exit_code == 0
        said = outcome.output.splitlines()
        assert said[:3] == [
            f"build: ELF SHA-256 {ELF}",
            "2 readings over 10 seconds, 0 failed, 0 missing",
            "temperature: 21.50 to 22.00 C",
        ]
        assert said[-1] == "passed"

    def test_fail(self, tmp_path):
        outcome = self.run(tmp_path, line(1, "failed bus=off"))
        assert outcome.exit_code == 1
        assert "problem: 1 of 1 tries gave no reading." in outcome.output
        assert "temperature:" not in outcome.output
        assert outcome.output.splitlines()[-1] == "failed"

    def test_nothing_of_the_sketch(self, tmp_path):
        outcome = self.run(tmp_path, "hello\n")
        assert outcome.exit_code == 1 and "build:" not in outcome.output

    def test_ranges(self, tmp_path):
        text = line(t="-5.00", h="50.00", p="1000.00")
        inside = [
            "--temperature",
            "-10",
            "0",
            "--humidity",
            "40",
            "60",
            "--pressure",
            "950",
            "1050",
        ]
        assert self.run(tmp_path, text, *inside).exit_code == 0
        for option in (
            ["--temperature", "-4", "0"],
            ["--humidity", "1", "2"],
            ["--pressure", "301", "302"],
        ):
            outcome = self.run(tmp_path, text, *option)
            assert outcome.exit_code == 1 and f"1 of 1 {option[0][2:]} readings" in outcome.output

    @pytest.mark.parametrize(
        "options",
        [["--temperature", "30", "15"], ["--temperature", "nan", "30"], ["--humidity", "1"]],
    )
    def test_unusable_range(self, tmp_path, options):
        assert self.run(tmp_path, line(), *options).exit_code == 2

    def test_cannot_be_judged(self, tmp_path):
        outcome = self.run(tmp_path, capture(line(1), line(1)))
        assert outcome.exit_code == 2 and "cannot be judged: capture:" in outcome.output

    def test_too_long(self, tmp_path):
        outcome = self.run(tmp_path, b"x" * (MAX_CAPTURE + 1))
        assert outcome.exit_code == 2 and "longer than" in outcome.output

    def test_missing_file(self, tmp_path):
        outcome = CliRunner().invoke(main, ["readings-check", str(tmp_path / "none.log")])
        assert outcome.exit_code == 2

    @pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16"])
    def test_file_with_a_byte_order_mark(self, tmp_path, encoding):
        assert self.run(tmp_path, line().encode(encoding)).exit_code == 0

    def test_bytes_that_are_not_text_cost_only_their_line(self, tmp_path):
        text = capture(line(1), line(2), line(3)).encode("utf-8")
        broken = text.replace(b"n=2 ", b"n=\xff ")
        assert broken != text
        outcome = self.run(tmp_path, broken)
        assert outcome.exit_code == 0
        assert "2 readings over 20 seconds, 0 failed, 1 missing" in outcome.output
        assert "note: 1 line(s) in the capture are not whole lines" in outcome.output

    def test_lost_byte_in_utf_16_costs_all_that_follows(self, tmp_path):
        text = b"\xff\xfe" + capture(line(1), line(2), line(3)).encode("utf-16-le")
        at = text.index("n=2 ".encode("utf-16-le"))
        outcome = self.run(tmp_path, text[:at] + text[at + 1 :])
        assert "1 readings over 0 seconds, 0 failed, 0 missing" in outcome.output
        assert "note: 1 line(s) in the capture are not whole lines" in outcome.output

    def test_utf_16_without_its_mark_has_no_line(self, tmp_path):
        outcome = self.run(tmp_path, capture(line(1)).encode("utf-16-le"))
        assert outcome.exit_code == 1 and "no whole line" in outcome.output

    @pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16"])
    def test_mark_inside_a_joined_capture_costs_the_line_after_it(self, tmp_path, encoding):
        first, second = capture(line(1), line(2)), capture(line(3), line(4))
        outcome = self.run(tmp_path, first.encode(encoding) + second.encode(encoding))
        assert "3 readings over 30 seconds, 0 failed, 1 missing" in outcome.output

    def test_build_is_named_by_its_elf_file(self, tmp_path):
        elf = tmp_path / "program.elf"
        elf.write_bytes(b"\x7fELF" + bytes(3_000_000))
        name = hashlib.sha256(elf.read_bytes()).hexdigest()
        same = self.run(tmp_path, line(elf=name), "--elf", str(elf))
        assert same.exit_code == 0 and "No build was given" not in same.output
        other = self.run(tmp_path, line(), "--elf", str(elf))
        assert other.exit_code == 1 and "Another build" in other.output

    def test_another_kind_of_file_is_not_a_build(self, tmp_path):
        image = tmp_path / "program.bin"
        image.write_bytes(b"\xe9" + bytes(100))
        outcome = self.run(tmp_path, line(), "--elf", str(image))
        assert outcome.exit_code == 2 and "not an ELF file" in outcome.output

    def test_json(self, tmp_path):
        outcome = self.run(tmp_path, line(), "--json", "--humidity", "40", "50")
        said = json.loads(outcome.output)
        assert said["passed"] is True and said["elf_sha256"] == ELF
        assert said["quantities"][1] == {
            "name": "humidity",
            "unit": "%",
            "lowest": 45.2,
            "highest": 45.2,
            "expected": [40.0, 50.0],
        }


def test_module_opens_and_starts_nothing():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
    assert imported == {"__future__", "re", "dataclasses", "typing", "first_test"}
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert not called & {"open", "exec", "eval", "compile", "__import__", "input"}
