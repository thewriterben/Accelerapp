"""The read-out tool, broken on purpose: each breakage has to be caught by a named test.

A test that passes proves little until the same test has been seen to fail. So this file
takes the two modules as text, changes one line at a time, loads the changed text as a
module of its own and runs one named test of ``test_firmware_esptool_read.py`` or
``test_firmware_flash_copy.py`` against it. A breakage counts as caught only when that
test fails.

Three things keep the run itself honest. The unchanged text is loaded and run in the same
way first, and when a test fails there, nothing below counts. A change counts only when
the text it replaces occurs exactly once. And two changes that do no harm have to pass
every named test: a run that calls everything broken is caught by them.

Nothing here talks to a board, starts esptool or opens a port.
"""

from __future__ import annotations

import itertools
import os
import sys
import types
from typing import NamedTuple

import pytest

from accelerapp.firmware import esptool_read, flash_copy

from . import flash_copy_bench
from . import test_firmware_esptool_read as tool_tests
from . import test_firmware_flash_copy as copy_tests


class Breakage(NamedTuple):
    name: str
    part: str  # "tool" is esptool_read.py, "copy" is flash_copy.py
    old: str
    new: str
    test: str  # the test that has to fail; empty for a change that does no harm


BREAKAGES = (
    Breakage(
        "a piece of any size counts as read",
        "copy",
        "        return os.path.isfile(path) and os.path.getsize(path) == PIECE",
        "        return os.path.isfile(path)",
        "test_a_piece_that_is_too_short_is_read_again",
    ),
    Breakage(
        "the limit on stopped reads is not enforced",
        "copy",
        "                if self.stops > self.max_stops:",
        "                if False:",
        "test_the_limit_on_stopped_reads_holds",
    ),
    Breakage(
        "the time limit is not enforced",
        "copy",
        "            if time.monotonic() - self._begun > self.max_seconds:",
        "            if False:",
        "test_the_time_limit_holds",
    ),
    Breakage(
        "a piece of the wrong length is written",
        "copy",
        "            if len(data) != PIECE:",
        "            if False:",
        "test_a_piece_of_the_wrong_length_is_not_written",
    ),
    Breakage(
        "no whole read of a block after the three cuts",
        "copy",
        "        if whole is not None:",
        "        if False:",
        "test_a_one_off_stop_ends_in_a_whole_read_of_the_block",
    ),
    Breakage(
        "the lock does not lock",
        "copy",
        "            os.mkdir(self.lock)",
        "            os.makedirs(self.lock, exist_ok=True)",
        "test_a_lock_keeps_copy_and_finish_out",
    ),
    Breakage(
        "copy goes on although a checked copy is there",
        "copy",
        "        if os.path.lexists(self.image):",
        "        if False:",
        "test_a_checked_copy_is_not_read_or_finished_again",
    ),
    Breakage(
        "half a line in the log is not ended",
        "copy",
        "        self.mend_log()",
        "        pass",
        "test_half_a_line_in_the_log_spoils_nothing_after_it",
    ),
    Breakage(
        "a log line that cannot be read is not skipped",
        "copy",
        "                except ValueError:\n                    self.unreadable += 1",
        "                except KeyError:\n                    self.unreadable += 1",
        "test_half_a_line_in_the_log_spoils_nothing_after_it",
    ),
    Breakage(
        "a failed whole check does not look at the pieces",
        "copy",
        "        differ, unsure = self.pieces_that_differ()",
        "        differ, unsure = [], []",
        "test_a_changed_piece_is_named_removed_and_read_again",
    ),
    Breakage(
        "a piece that differs is not removed",
        "copy",
        "            steady(os.remove, self.piece(address))",
        "            pass",
        "test_a_changed_piece_is_named_removed_and_read_again",
    ),
    Breakage(
        "a whole check that did not run counts as a mismatch",
        "copy",
        '        if check.result != "differs":',
        "        if False:",
        "test_a_whole_check_that_did_not_run_removes_nothing",
    ),
    Breakage(
        "after a cut-short finish the file is passed unchecked",
        "copy",
        '        if check.result != "matched":',
        '        if check.result != "matched" and not resumed:',
        "test_a_cut_short_finish_is_checked_again",
    ),
    Breakage(
        "the result of the whole check is ignored",
        "copy",
        "            self.not_matched(check, resumed)",
        "            pass",
        "test_a_changed_piece_is_named_removed_and_read_again",
    ),
    Breakage(
        "the final name is given before the whole check",
        "copy",
        "        if not resumed:\n            self.join()",
        "        if not resumed:\n            self.join()\n"
        "            os.replace(self.unchecked, self.image)\n"
        "            target = self.unchecked = self.image",
        "test_a_changed_piece_is_named_removed_and_read_again",
    ),
    Breakage(
        "tidying removes every file that starts with piece_",
        "copy",
        "            if _OWN_FILE.fullmatch(name) or name == LOG:\n",
        '            if name.startswith("piece_") or _OWN_FILE.fullmatch(name) or name == LOG:\n',
        "test_finish_names_the_file_and_reports",
    ),
    Breakage(
        "finish writes over an earlier log",
        "copy",
        "        if not resumed:\n            self.refuse_earlier_results()",
        "        if not resumed:\n            pass",
        "test_finish_refuses_while_an_earlier_log_is_in_the_way",
    ),
    Breakage(
        "copy reads although an earlier log is there",
        "copy",
        'so nothing is read: " + self.image)\n        self.refuse_earlier_results()',
        'so nothing is read: " + self.image)\n        pass',
        "test_copy_refuses_an_earlier_log_before_reading",
    ),
    Breakage(
        "the pieces are joined in the wrong order",
        "copy",
        "            for address in self.addresses():\n                handle.write(",
        "            for address in reversed(self.addresses()):\n                handle.write(",
        "test_finish_names_the_file_and_reports",
    ),
    Breakage(
        "the two parts of a block are joined the wrong way round",
        "copy",
        "            return one + two",
        "            return two + one",
        "test_first_run_reads_every_piece",
    ),
    Breakage(
        "the second part of a block is read from the wrong place",
        "copy",
        "            two = self.attempt(address + first, second)",
        "            two = self.attempt(address, second)",
        "test_first_run_reads_every_piece",
    ),
    Breakage(
        "the report lists reads whose piece was thrown away",
        "copy",
        "        kept = [record for address in self.addresses() "
        "for record in made.get(address, [])]",
        "        kept = list(records)",
        "test_the_report_counts_only_reads_that_made_a_piece",
    ),
    Breakage(
        "any parts folder makes finish check a named file again",
        "copy",
        "        resumed = os.path.lexists(self.image) and bool(own)",
        "        resumed = os.path.lexists(self.image) and os.path.isdir(self.parts)",
        "test_a_foreign_file_does_not_make_finish_check_again",
    ),
    Breakage(
        "one more pause after the last try",
        "copy",
        "                if turn + 1 < self.max_link:",
        "                if True:",
        "test_a_port_that_never_answers_ends_the_run",
    ),
    Breakage(
        "the flash size is not compared with the chip's",
        "copy",
        "        if answer.size != self.flash_size:",
        "        if False:",
        "test_another_flash_size_than_the_chips_is_refused",
    ),
    Breakage(
        "a port that does not answer is not tried again",
        "copy",
        '            if read.result == "no-link":',
        "            if False:",
        "test_a_port_that_does_not_answer_is_tried_again",
    ),
    Breakage(
        "the lock is removed although a program was left running",
        "copy",
        "        self.keep_lock = True",
        "        self.keep_lock = False",
        "test_a_leftover_program_keeps_the_lock",
    ),
    Breakage(
        "the report is not written to a file",
        "copy",
        r'        put(self.report_file, (json.dumps(report, indent=2) + "\n")' r'.encode("utf-8"))',
        "        pass",
        "test_finish_names_the_file_and_reports",
    ),
    Breakage(
        "the log is not kept",
        "copy",
        "            put(self.kept_log, read_whole(self.log))",
        "            pass",
        "test_finish_names_the_file_and_reports",
    ),
    Breakage(
        "the list of commands that may start is gone",
        "tool",
        "        if command not in READ_ONLY:",
        "        if False:",
        "test_a_write_command_is_refused_and_nothing_starts",
    ),
    Breakage(
        "the guard is gone",
        "tool",
        "        if os.environ.get(GUARD) != self.port:",
        "        if False:",
        "test_nothing_starts_unless_the_guard_names_the_port",
    ),
    Breakage(
        "a good exit with a file of the wrong size counts as ok",
        "tool",
        "            if len(data) != size:",
        "            if False:",
        "test_a_good_exit_with_a_short_file_is_not_ok",
    ),
    Breakage(
        "the time limit ends only the starter, not what it started",
        "tool",
        "            self._end_family(process.pid)",
        "            pass",
        "test_a_run_at_its_time_limit_ends_the_family_then_the_program",
    ),
    Breakage(
        "a family that cannot be ended leaves the program running",
        "tool",
        "        except (OSError, subprocess.SubprocessError):\n"
        "            pass  # the program itself is still ended, below",
        "        except ZeroDivisionError:\n"
        "            pass  # the program itself is still ended, below",
        "test_a_family_that_cannot_be_ended_still_ends_the_program",
    ),
    Breakage(
        "two verdicts in one answer count as a match",
        "tool",
        "        if run.code == 0 and matched and not differs:",
        "        if run.code == 0 and matched:",
        "test_verify_says_matched_differs_or_unsure",
    ),
    Breakage(
        "a stopped read is not told from a port that does not answer",
        "tool",
        '        if stop and "stub flasher running" in low:',
        "        if False:",
        "test_a_read_stops_at_a_block_that_fills_whole_packets",
    ),
    Breakage(
        "the scratch file stays",
        "tool",
        "        finally:\n            _forget(scratch)",
        "        finally:\n            pass",
        "test_a_read_gives_the_bytes_and_removes_its_file",
    ),
    Breakage(
        "the hardware address is passed on",
        "tool",
        '        raw = _HARDWARE_ADDRESS.sub(b"(left out)", raw or b"")',
        '        raw = raw or b""',
        "test_the_hardware_address_is_left_out",
    ),
)

HARMLESS = (
    Breakage(
        "one more name in flash_copy.py", "copy", "PACKET = 64", "PACKET = 64\nHARMLESS = 1", ""
    ),
    Breakage(
        "one more name in esptool_read.py", "tool", "GRACE = 10.0", "GRACE = 10.0\nHARMLESS = 1", ""
    ),
)

SOURCES = {"tool": esptool_read, "copy": flash_copy}
TESTS = {"tool": tool_tests, "copy": copy_tests}
_NUMBER = itertools.count()


def _source(part):
    """The text of a module. Text mode, so that a checkout with CRLF reads the same."""
    with open(SOURCES[part].__file__, encoding="utf-8") as handle:
        return handle.read()


def _load(part, source, label):
    """The text as a module of its own. An error while it loads is an error, not a catch."""
    name = "accelerapp_changed_%s_%d" % (part, next(_NUMBER))
    module = types.ModuleType(name)
    module.__file__ = SOURCES[part].__file__
    module.__package__ = SOURCES[part].__package__
    file_name = "<%s %s: %s>" % (label, os.path.basename(SOURCES[part].__file__), name)
    sys.modules[name] = module  # a dataclass looks its module up while it is made
    try:
        exec(compile(source, file_name, "exec"), module.__dict__)
    finally:
        del sys.modules[name]
    return module


def _run(part, module, test, folder):
    """One named test, with the module in the place of its part. The other part is the real one."""
    tool = module if part == "tool" else esptool_read
    copy = module if part == "copy" else flash_copy
    try:
        with flash_copy_bench.bench(folder, tool, copy) as bench:
            getattr(TESTS[part], test)(bench)
    except pytest.skip.Exception as skipped:
        return "skipped", str(skipped)
    except (Exception, pytest.fail.Exception, copy_tests.CutOff) as failed:
        return "failed", "%s: %s" % (type(failed).__name__, failed)
    return "passed", ""


def _named(part):
    """The tests the breakages of one part name, each once, in the order of the list."""
    names = []
    for breakage in BREAKAGES:
        if breakage.part == part and breakage.test not in names:
            names.append(breakage.test)
    return names


def _not_passed(results):
    return {key: result for key, result in results.items() if result[0] != "passed"}


@pytest.fixture(scope="module")
def baseline(tmp_path_factory):
    """Every named test against the unchanged text, loaded the way a changed one is."""
    results = {}
    for part in sorted(SOURCES):
        module = _load(part, _source(part), "unchanged")
        for test in _named(part):
            folder = tmp_path_factory.mktemp("unchanged")
            results[part, test] = _run(part, module, test, folder)
    return results


def test_the_list_is_whole():
    everything = BREAKAGES + HARMLESS
    names = [breakage.name for breakage in everything]
    assert len(BREAKAGES) == 38
    assert len(set(names)) == len(names)
    for breakage in everything:
        assert breakage.part in SOURCES, breakage.name
        assert breakage.old != breakage.new, breakage.name
    for breakage in BREAKAGES:
        assert callable(getattr(TESTS[breakage.part], breakage.test, None)), breakage.name
    assert {breakage.part for breakage in HARMLESS} == set(SOURCES)


def test_the_unbroken_sources_pass_every_named_test(baseline):
    assert _not_passed(baseline) == {}


@pytest.mark.parametrize("breakage", BREAKAGES, ids=[breakage.name for breakage in BREAKAGES])
def test_a_breakage_is_caught(breakage, baseline, tmp_path):
    before = baseline[breakage.part, breakage.test]
    assert before == ("passed", ""), "the unbroken copy failed: nothing below counts"
    source = _source(breakage.part)
    assert source.count(breakage.old) == 1, "not applied: the text to change is not there once"
    module = _load(breakage.part, source.replace(breakage.old, breakage.new), "broken")
    outcome, why = _run(breakage.part, module, breakage.test, tmp_path)
    assert outcome == "failed", "%s did not catch it: %s %s" % (breakage.test, outcome, why)


@pytest.mark.parametrize("change", HARMLESS, ids=[change.name for change in HARMLESS])
def test_a_harmless_change_is_not_caught(change, tmp_path_factory):
    source = _source(change.part)
    assert source.count(change.old) == 1, "not applied: the text to change is not there once"
    module = _load(change.part, source.replace(change.old, change.new), "harmless")
    assert module.HARMLESS == 1
    results = {}
    for test in _named(change.part):
        folder = tmp_path_factory.mktemp("harmless")
        results[test] = _run(change.part, module, test, folder)
    assert _not_passed(results) == {}
