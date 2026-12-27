"""What to try when a first test fails.

No step was tried on a real board. These tests hold four things to each other: the table of
steps, the two checks that name a kind for each problem, the answers that print the steps,
and `docs/FIRST_TEST.md`.
"""

import ast
import json
import re
from pathlib import Path

import pytest
from click.testing import CliRunner

from accelerapp.cli import main
from accelerapp.firmware import first_test
from accelerapp.firmware.first_test import (
    ONLY_IF,
    SOURCES,
    STEPS,
    UPLOAD_FAILURES,
    Findings,
    if_it_fails,
    next_steps,
)
from accelerapp.firmware.mcp_server import TOOLS
from accelerapp.firmware.readings import check_readings

from .test_firmware_bus_scan import DISPLAY, FIXTURES, SENSOR, check, scan
from .test_firmware_readings import ELF, OTHER_ELF, capture, line, minute

DOCUMENT = Path(__file__).parents[1] / "docs" / "FIRST_TEST.md"

UNPLUGGED = "nplug the board from USB, and from its battery if it has one"
#: What a hand does to the wiring.
AT_THE_WIRING = ("press it fully in", "Put another lead", "connect SDA", "move the lead")


class TestTable:
    @pytest.mark.parametrize("kind", STEPS)
    def test_every_step_is_a_sentence_with_its_pages(self, kind):
        assert STEPS[kind]
        for step in STEPS[kind]:
            assert step.text.endswith(".") and step.text == " ".join(step.text.split())
            assert step.sources and len(set(step.sources)) == len(step.sources)
        assert len({step.text for step in STEPS[kind]}) == len(STEPS[kind])

    def test_the_pages_are_the_ones_listed(self):
        used = {source for steps in STEPS.values() for step in steps for source in step.sources}
        assert used == set(SOURCES) and len(set(SOURCES)) == len(SOURCES)
        assert all(source.startswith("https://") and " " not in source for source in SOURCES)

    def test_a_multimeter_comes_last_and_only_if_there_is_one(self):
        """Benji's choice, 2026-12-25."""
        measured = set()
        for kind, steps in STEPS.items():
            for step in steps:
                if "meter" in step.text or "probe" in step.text or "voltage" in step.text:
                    assert step is steps[-1] and step.text.startswith("If you have a multimeter, ")
                    measured.add(kind)
        assert measured == {"nothing-printed", "part-silent", "optional-part-silent"}

    @pytest.mark.parametrize("kind", ["part-silent", "optional-part-silent"])
    def test_the_modules_power_pin_has_the_name_of_either_module(self, kind):
        """The listed BME280 breakout prints VIN, its alternate prints 3V3."""
        step = STEPS[kind][-1]
        assert "the module's power pin (VIN or 3V3, as printed on the module)" in step.text
        assert "breakout" not in step.text

    def test_a_hand_at_the_wiring_has_unplugged_the_board_first(self):
        at_the_wiring = 0
        for step in {step for steps in STEPS.values() for step in steps}:
            for words in AT_THE_WIRING:
                if words in step.text:
                    before, after = step.text.split(words)
                    assert UNPLUGGED in before and "plug the board in" in after, step.text
                    at_the_wiring += 1
        assert at_the_wiring == len(AT_THE_WIRING)

    def test_a_silent_optional_part_has_the_steps_of_a_silent_part(self):
        assert STEPS["optional-part-silent"] == STEPS["part-silent"]
        assert ONLY_IF == {"optional-part-silent": "the part is fitted"}

    def test_the_module_opens_and_starts_nothing(self):
        tree = ast.parse(Path(first_test.__file__).read_text(encoding="utf-8"))
        imported, called = set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                called.add(node.func.id)
        assert imported == {"__future__", "dataclasses", "typing"}
        assert not called & {"open", "exec", "eval", "compile", "__import__", "input"}


class TestFindings:
    def test_a_problem_without_steps_is_an_error(self):
        findings = Findings()
        with pytest.raises(KeyError, match="'no-such-kind'"):
            findings.problem("no-such-kind", "It broke.")
        with pytest.raises(KeyError, match="'no-such-kind'"):
            findings.note("It broke.", kind="no-such-kind")
        assert findings.outcome() == ((), (), ())

    def test_they_are_kept_in_order(self):
        findings = Findings()
        findings.note("A plain note.")
        findings.problem("part-silent", "U2 is silent.")
        findings.note("U3 is silent.", kind="optional-part-silent")
        findings.problem("bus-errors", "An error.")
        assert findings.outcome() == (
            ("U2 is silent.", "An error."),
            ("A plain note.", "U3 is silent."),
            (
                ("part-silent", "U2 is silent."),
                ("optional-part-silent", "U3 is silent."),
                ("bus-errors", "An error."),
            ),
        )


def listed(kind):
    return [{"try": step.text, "sources": list(step.sources)} for step in STEPS[kind]]


class TestNextSteps:
    def test_problems_of_one_kind_share_one_list(self):
        silent, optional, errors = "part-silent", "optional-part-silent", "bus-errors"
        found = [(silent, "U4"), (optional, "U3"), (errors, "0x10"), (silent, "U2")]
        steps = next_steps(found)
        assert steps == [
            {"for": ["U4", "U2"], "steps": listed(silent)},
            {"for": ["U3"], "only_if": "the part is fitted", "steps": listed(optional)},
            {"for": ["0x10"], "steps": listed(errors)},
        ]
        assert [list(entry) for entry in steps[:2]] == [
            ["for", "steps"],
            ["for", "only_if", "steps"],
        ]

    def test_nothing_to_try(self):
        assert next_steps(()) == []

    def test_an_upload_that_fails(self):
        kinds = ["no-port", "upload-stops", "nothing-printed"]
        assert [kind for kind, _ in UPLOAD_FAILURES] == kinds
        assert if_it_fails() == [
            {"seen": seen, "steps": listed(kind)} for kind, seen in UPLOAD_FAILURES
        ]


def failed(*codes):
    """A line of the project's sketch that gives no reading, with the code of each address."""
    tried = zip(("0x77", "0x76"), codes)
    return line(outcome="failed " + " ".join(f"at_{address}={code}" for address, code in tried))


SCANS = [
    ("", ["no-scan"]),
    (scan(start_failed=True), ["bus-not-started"]),
    (scan(SENSOR, DISPLAY, errors=[(0x10, 5)]), ["bus-errors"]),
    (scan(DISPLAY), ["part-silent"]),
    (scan(SENSOR), ["optional-part-silent"]),
    (scan(), ["part-silent", "optional-part-silent"]),
    (scan(SENSOR, DISPLAY), []),
]
READINGS = [
    ("", {}, ["no-line"]),
    (capture(line(elf=OTHER_ELF)), {"elf_sha256": ELF}, ["another-build"]),
    (capture(line(outcome="failed bus=off")), {}, ["bus-not-started"]),
    (capture(failed(-4, -2)), {}, ["look-alike"]),
    (capture(failed(-6, -2)), {}, ["sensor-not-ready"]),
    (capture(failed(-100, -2)), {}, ["sensor-not-ready"]),
    (capture(failed(-2, -2)), {}, ["part-silent"]),
    # The kind is the last try's, as the problem's words are.
    (capture(failed(-4, -2), line(2, outcome="failed bus=off")), {}, ["bus-not-started"]),
    (capture(line(t="85.00")), {}, ["at-an-end"]),
    (capture(line()), {"expected": {"temperature": (30, 40)}}, ["outside-range"]),
    (capture(line()), {"hours": 1}, ["no-count"]),
    (capture(*minute(1)), {"hours": 1}, ["too-short"]),
    (capture(*minute(pause=61)), {"hours": 24}, ["stood-still"]),
    (capture(line()), {}, []),
    (capture(*minute()), {"hours": 24}, []),
]


def names(cases):
    """Short names for the tests: each case has a whole log in it."""
    return [" and ".join(kinds) or "nothing wrong" for *_, kinds in cases]


class TestKinds:
    @pytest.mark.parametrize("text, kinds", SCANS, ids=names(SCANS))
    def test_of_a_scan(self, text, kinds):
        self.agree(check(text), kinds)

    @pytest.mark.parametrize("text, given, kinds", READINGS, ids=names(READINGS))
    def test_of_readings(self, text, given, kinds):
        self.agree(check_readings(text, **given), kinds)

    @staticmethod
    def agree(result, kinds):
        assert [kind for kind, _ in result.to_try] == kinds
        # Each problem has its steps, and what is not a problem fails nothing.
        problems = [text for kind, text in result.to_try if kind not in ONLY_IF]
        assert problems == list(result.problems) and result.passed is (problems == [])
        noted = [text for kind, text in result.to_try if kind in ONLY_IF]
        assert set(noted) <= set(result.notes)
        # The file that is kept has only what the check found.
        assert not {"to_try", "next_steps"} & set(result.as_dict())

    def test_every_kind_comes_up_somewhere(self):
        reached = {kind for _, kinds in SCANS for kind in kinds}
        reached |= {kind for *_, kinds in READINGS for kind in kinds}
        assert reached | {kind for kind, _ in UPLOAD_FAILURES} == set(STEPS)


def run(tmp_path, command, text, *options):
    path = tmp_path / "capture.txt"
    path.write_text(text, encoding="utf-8")
    if command == "bus-scan-check":
        options += ("--manifest", FIXTURES / "manifest.json")
        options += ("--preview", FIXTURES / "preview.json")
    return CliRunner().invoke(main, [str(word) for word in (command, path, *options)])


def block(kind, *leads):
    """The lines that a check prints for the problems of one kind."""
    lines = list(leads)
    for number, step in enumerate(STEPS[kind], 1):
        lines += [f"  {number}. {step.text}", *(f"     {source}" for source in step.sources)]
    return lines


class TestPrinted:
    def test_after_the_notes_of_a_bus_scan(self, tmp_path):
        result = check(scan())
        (problem,), (note,) = result.problems, [n for n in result.notes if n.startswith("U3")]
        expected = block("part-silent", f"what to try, for: {problem}")
        lead = f"what to try, only if the part is fitted, for: {note}"
        expected += block("optional-part-silent", lead)
        given = run(tmp_path, "bus-scan-check", scan(), "--save", tmp_path / "kept.json")
        lines = given.output.splitlines()
        start, end = lines.index(expected[0]), len(lines) - 2
        assert given.exit_code == 1 and lines[start:end] == expected
        assert lines[start - 1].startswith("note: ")
        assert lines[end].startswith("saved, ") and lines[-1] == "failed"

    def test_for_an_optional_part_alone(self, tmp_path):
        given = run(tmp_path, "bus-scan-check", scan(SENSOR))
        assert given.exit_code == 0 and given.output.splitlines()[-1] == "passed"
        assert "what to try, for: " not in given.output
        assert given.output.count("what to try, only if the part is fitted, for: U3 ") == 1

    def test_after_the_notes_of_the_readings(self, tmp_path):
        limits = {"temperature": (30, 40), "humidity": (80, 90)}
        options = [word for name, ends in limits.items() for word in (f"--{name}", *ends)]
        problems = check_readings(capture(line()), limits).problems
        given = run(tmp_path, "readings-check", capture(line()), *options)
        expected = block("outside-range", *(f"what to try, for: {text}" for text in problems))
        assert len(problems) == 2
        lines = given.output.splitlines()
        assert given.exit_code == 1 and lines[lines.index(expected[0]) :] == [*expected, "failed"]
        assert lines[lines.index(expected[0]) - 1].startswith("note: ")

    @pytest.mark.parametrize(
        "command, text",
        [("bus-scan-check", scan(SENSOR, DISPLAY)), ("readings-check", capture(line()))],
        ids=["bus-scan-check", "readings-check"],
    )
    def test_nothing_where_nothing_is_wrong(self, tmp_path, command, text):
        given = run(tmp_path, command, text)
        assert given.exit_code == 0 and "what to try" not in given.output

    def test_last_in_the_json(self, tmp_path):
        saved = tmp_path / "kept.json"
        given = run(tmp_path, "bus-scan-check", scan(), "--json", "--save", saved)
        printed = json.loads(given.output)
        assert list(printed)[-2:] == ["reference", "next_steps"]
        assert printed["next_steps"] == next_steps(check(scan()).to_try)
        kept = saved.read_text(encoding="utf-8")
        assert not [word for word in ("next_steps", "to_try", "https://") if word in kept]

    def test_the_descriptions_name_them(self):
        """A model learns from a tool's description that its answer has them."""
        named = {
            key: {tool.name for tool in TOOLS if key in tool.description}
            for key in ("next_steps", "if_it_fails")
        }
        assert named == {
            "next_steps": {"bus_scan_check", "readings_check"},
            "if_it_fails": {"bus_scan_flash_command", "project_flash_command"},
        }


#: The document's headings and the kind whose steps stand under each. The steps for a
#: silent optional part are those for a silent part, so they have no heading of their own.
HEADINGS = {
    "The board's port is not in the list": "no-port",
    "The upload stops with an error": "upload-stops",
    "The upload ends, and the board prints nothing": "nothing-printed",
    "No whole scan": "no-scan",
    "The bus did not start": "bus-not-started",
    "Errors on the bus": "bus-errors",
    "A part did not answer": "part-silent",
    "No whole line": "no-line",
    "Another build printed the lines": "another-build",
    "Another sensor answered": "look-alike",
    "The sensor did not get ready": "sensor-not-ready",
    "A reading at an end of what the sensor can report": "at-an-end",
    "A reading outside the range given": "outside-range",
    "No count since the start": "no-count",
    "The board did not run long enough": "too-short",
    "Too long between two tries": "stood-still",
}


def items(text):
    """The numbered items in a part of the document, each on one line."""
    found = re.findall(r"^(\d+)\. (.+?)(?=\n\d+\. |\n\n|\Z)", text.strip(), flags=re.M | re.S)
    assert [int(number) for number, _ in found] == list(range(1, len(found) + 1))
    return [" ".join(words.split()) for _, words in found]


class TestDocument:
    TEXT = DOCUMENT.read_text(encoding="utf-8")

    def test_it_has_the_steps_of_the_table(self):
        parts = re.split(r"^### (.+)\n", self.TEXT, flags=re.M)[1:]
        assert parts[::2] == list(HEADINGS)
        assert set(HEADINGS.values()) | {"optional-part-silent"} == set(STEPS)
        for heading, part in zip(parts[::2], parts[1::2]):
            assert items(part.split("\n## ")[0]) == [
                f"{step.text} ({', '.join(str(SOURCES.index(s) + 1) for s in step.sources)})"
                for step in STEPS[HEADINGS[heading]]
            ], heading

    def test_its_sources_are_the_tables(self):
        _, sources = self.TEXT.split("\n## Sources\n")
        assert items(sources) == [f"<{source}>" for source in SOURCES]

    def test_it_says_that_no_step_was_tried(self):
        assert "**No step was tried on a real board yet.**" in " ".join(self.TEXT.split())
