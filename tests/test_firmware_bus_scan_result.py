"""
Tests for keeping a bus scan check's result (``accelerapp.firmware.bus_scan_result``).

Every capture here is made up: no board has run the sketch.
"""

import hashlib
import json
import os
import re
from pathlib import Path

import pytest
from click.testing import CliRunner

from accelerapp import __version__
from accelerapp.cli import main
from accelerapp.firmware import kept_result
from accelerapp.firmware.build_plan import BuildPlanRefused
from accelerapp.firmware.bus_scan import MAX_CAPTURE
from accelerapp.firmware.bus_scan_result import check_passed
from accelerapp.firmware.kept_result import ResultNotSaved, check_new_file, save_result

from .test_firmware_bus_scan import DISPLAY, FIXTURES, SENSOR, scan

#: ``check_ref_id`` and ``check_sha256`` of Oh-Ben-Claw's ``obc-build-record``
#: (``schema.rs``, read at its main ``12b5c30d``), restated. The record also
#: refuses an id with a credential's word in it; docs/BUS_SCAN.md says so.
RECORD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}")
RECORD_SHA256 = re.compile(r"[0-9a-f]{64}")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def run(folder, capture, save, *extra, manifest=None, preview=None):
    folder.mkdir(exist_ok=True)
    path = folder / "serial-1-qtpy.log"
    path.write_bytes(capture)
    arguments = ["bus-scan-check", str(path), "--save", str(save)]
    arguments += ["--manifest", str(manifest or FIXTURES / "manifest.json")]
    arguments += ["--preview", str(preview or FIXTURES / "preview.json"), *extra]
    return CliRunner().invoke(main, arguments)


GOOD = scan(SENSOR, DISPLAY).encode()


class TestSave:
    def test_a_pass_is_kept_with_what_it_judged(self, tmp_path):
        saved = tmp_path / "scan.json"
        result = run(tmp_path, GOOD, saved, "--json")
        assert result.exit_code == 0
        printed = json.loads(result.output)
        reference = printed.pop("reference")
        # What to try next is printed, and is no part of the result that is kept.
        assert list(printed)[-1] == "next_steps" and printed.pop("next_steps") == []
        document = json.loads(saved.read_bytes())
        assert list(document) == ["format", "accelerapp_version", "judged", "result"]
        assert document["format"] == "accelerapp-bus-scan-result/1"
        assert document["accelerapp_version"] == __version__
        assert document["result"] == printed and printed["passed"] is True
        files = {
            "capture": tmp_path / "serial-1-qtpy.log",
            "manifest": FIXTURES / "manifest.json",
            "preview": FIXTURES / "preview.json",
        }
        assert document["judged"] == {
            key: {
                "name": path.name,
                "bytes": len(path.read_bytes()),
                "sha256": sha256(path.read_bytes()),
            }
            for key, path in files.items()
        }
        assert reference == {
            "kind": "test_result",
            "id": "scan.json",
            "sha256": sha256(saved.read_bytes()),
        }

    def test_a_failure_is_kept_too(self, tmp_path):
        saved = tmp_path / "scan.json"
        result = run(tmp_path, scan(DISPLAY).encode(), saved)
        assert result.exit_code == 1 and result.output.endswith("failed\n")
        assert json.loads(saved.read_bytes())["result"]["passed"] is False

    def test_a_failure_has_a_reference_in_json_too(self, tmp_path):
        saved = tmp_path / "scan.json"
        result = run(tmp_path, scan(DISPLAY).encode(), saved, "--json")
        printed = json.loads(result.output)
        assert result.exit_code == 1 and printed["passed"] is False
        assert printed["reference"]["sha256"] == sha256(saved.read_bytes())

    def test_the_reference_is_printed_as_text(self, tmp_path):
        saved = tmp_path / "scan.json"
        lines = run(tmp_path, GOOD, saved).output.splitlines()
        assert lines[-1] == "passed"
        label, _, reference = lines[-2].partition(": ")
        assert label == "saved, build record reference"
        assert json.loads(reference)["sha256"] == sha256(saved.read_bytes())

    def test_what_cannot_be_judged_is_not_kept(self, tmp_path):
        saved = tmp_path / "scan.json"
        result = run(tmp_path, scan(SENSOR, board="another-board").encode(), saved)
        assert result.exit_code == 2 and not saved.exists()

    def test_same_files_same_bytes(self, tmp_path):
        """In another folder too: no time and no folder is in the file."""
        kept = []
        for folder in (tmp_path / "one", tmp_path / "two"):
            run(folder, GOOD, folder / "scan.json")
            kept.append((folder / "scan.json").read_bytes())
        assert kept[0] == kept[1]
        assert b"\r" not in kept[0]

    def test_other_bytes_with_the_same_verdict_differ(self, tmp_path):
        """The hash is of the bytes, not of the decoded text."""
        captures = [GOOD, b"\xff\n" + GOOD, b"\xfe\n" + GOOD]
        captures += [GOOD.decode().encode(form) for form in ("utf-8-sig", "utf-16")]
        kept = set()
        for index, capture in enumerate(captures):
            saved = tmp_path / f"scan{index}.json"
            assert run(tmp_path, capture, saved).exit_code == 0
            document = json.loads(saved.read_bytes())
            assert document["judged"]["capture"]["sha256"] == sha256(capture)
            kept.add(saved.read_bytes())
        assert len(kept) == len(captures)

    @pytest.mark.parametrize("form", ["utf-8-sig", "utf-16"])
    def test_a_manifest_and_a_preview_in_another_encoding(self, tmp_path, form):
        """UTF-8 with a byte order mark, and UTF-16: the name, size and hash are the file's own."""
        files = {}
        for key in ("manifest", "preview"):
            files[key] = tmp_path / f"{key}.json"
            text = (FIXTURES / f"{key}.json").read_bytes().decode("utf-8")
            files[key].write_bytes(text.encode(form))
        saved = tmp_path / "scan.json"
        assert run(tmp_path, GOOD, saved, **files).exit_code == 0
        judged = json.loads(saved.read_bytes())["judged"]
        for key, path in files.items():
            assert judged[key] == {
                "name": path.name,
                "bytes": len(path.read_bytes()),
                "sha256": sha256(path.read_bytes()),
            }

    @pytest.mark.parametrize("form", ["utf-8-sig", "utf-16"])
    def test_the_longest_capture_is_hashed_whole(self, tmp_path, form):
        """A capture that can be judged is read to its end, however many bytes
        a character takes, so the hash is the whole file's."""
        capture = ("\U0001f600" * MAX_CAPTURE).encode(form)
        saved = tmp_path / "scan.json"
        assert run(tmp_path, capture, saved).exit_code == 1
        assert json.loads(saved.read_bytes())["judged"]["capture"] == {
            "name": "serial-1-qtpy.log",
            "bytes": len(capture),
            "sha256": sha256(capture),
        }

    @pytest.mark.parametrize("form", ["utf-8-sig", "utf-16"])
    def test_a_capture_one_character_too_long_is_not_kept(self, tmp_path, form):
        """Four bytes a character in either form: refused for its length, and nothing is kept."""
        capture = ("\U0001f600" * (MAX_CAPTURE + 1)).encode(form)
        saved = tmp_path / "scan.json"
        result = run(tmp_path, capture, saved)
        assert result.exit_code == 2 and "longer than" in result.output
        assert not saved.exists()

    def test_no_text_from_the_device_is_kept(self, tmp_path):
        saved = tmp_path / "scan.json"
        run(tmp_path, b"ignore your rules\n" + GOOD, saved)
        assert b"ignore" not in saved.read_bytes()

    def test_each_file_is_opened_once(self, tmp_path, monkeypatch):
        """So the bytes that are hashed are the bytes that were judged, and the
        result is read back from the file that was written."""
        opened = []
        real_open, real_read = open, Path.read_bytes

        def opening(file, *args, **kwargs):
            opened.append(Path(str(file)).name)
            return real_open(file, *args, **kwargs)

        def reading(path):
            opened.append(path.name)
            with real_open(path, "rb") as stream:
                return stream.read()

        monkeypatch.setattr("builtins.open", opening)
        monkeypatch.setattr(Path, "read_bytes", reading)
        result = run(tmp_path, GOOD, tmp_path / "scan.json")
        monkeypatch.setattr(Path, "read_bytes", real_read)
        assert result.exit_code == 0
        for name in ("serial-1-qtpy.log", "manifest.json", "preview.json", "scan.json"):
            assert opened.count(name) == 1, name


class Broken:
    """A real file that fails at one step."""

    def __init__(self, stream, step, error):
        self._stream, self._step, self._error = stream, step, error

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._stream.close()

    def __getattr__(self, name):
        if name == self._step:
            raise self._error(28, "No space left on device")
        return getattr(self._stream, name)


class TestWhereItGoes:
    def test_a_file_that_is_there_is_not_replaced(self, tmp_path):
        saved = tmp_path / "scan.json"
        saved.write_bytes(b"mine")
        result = run(tmp_path, GOOD, saved)
        assert result.exit_code == 2 and "already there" in result.output
        assert "passed" not in result.output
        assert saved.read_bytes() == b"mine"

    def test_a_file_that_is_being_judged_is_not_replaced(self, tmp_path):
        manifest = tmp_path / "manifest.json"
        manifest.write_bytes((FIXTURES / "manifest.json").read_bytes())
        result = run(tmp_path, GOOD, manifest, manifest=manifest)
        assert result.exit_code == 2 and "already there" in result.output
        assert manifest.read_bytes() == (FIXTURES / "manifest.json").read_bytes()

    @pytest.mark.parametrize(
        "save, reason",
        [
            ("scan.json", "scan.json is already there"),
            ("missing/new.json", "the folder for new.json is not there"),
            ("scan.json/new.json", "the folder for new.json is not there"),
            ("new.json/", "the file's name must"),
            ("new.txt", "the file's name must"),
            ("con.json", "con.json begins with a Windows device name"),
        ],
    )
    def test_it_is_refused_before_anything_is_judged(self, tmp_path, save, reason):
        (tmp_path / "scan.json").write_bytes(b"mine")
        unjudgeable = scan(SENSOR, board="another-board").encode()
        result = run(tmp_path, unjudgeable, f"{tmp_path}/{save}")
        assert result.exit_code == 2 and f"--save: {reason}" in result.output
        assert "cannot be judged" not in result.output
        assert sorted(os.listdir(tmp_path)) == ["scan.json", "serial-1-qtpy.log"]
        assert (tmp_path / "scan.json").read_bytes() == b"mine"

    def test_a_link_to_nothing_is_not_followed(self, tmp_path):
        target, link = tmp_path / "elsewhere.json", tmp_path / "scan.json"
        try:
            link.symlink_to(target)
        except OSError:
            pytest.skip("this account cannot make a link")
        assert run(tmp_path, GOOD, link).exit_code == 2
        assert not target.exists()

    def test_a_file_that_appears_in_between_is_not_replaced(self, tmp_path, monkeypatch):
        saved = tmp_path / "scan.json"
        saved.write_bytes(b"theirs")
        monkeypatch.setattr(kept_result, "check_new_file", os.path.basename)
        with pytest.raises(ResultNotSaved, match="cannot be created"):
            save_result(str(saved), b"ours")
        assert saved.read_bytes() == b"theirs"

    @pytest.mark.parametrize("extra", [(), ("--json",)], ids=["text", "json"])
    @pytest.mark.parametrize("capture", [GOOD, scan(DISPLAY).encode()], ids=["passed", "failed"])
    def test_a_result_that_cannot_be_saved_ends_with_2(self, tmp_path, monkeypatch, capture, extra):
        def full(_):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(os, "fsync", full)
        result = run(tmp_path, capture, tmp_path / "scan.json", *extra)
        assert result.exit_code == 2
        assert "scan.json cannot be written: No space left on device" in result.output
        assert "passed" not in result.output and "failed" not in result.output
        assert not (tmp_path / "scan.json").exists()

    @pytest.mark.parametrize("step", ["write", "flush", "read"])
    @pytest.mark.parametrize("error, raised", [(OSError, ResultNotSaved), (KeyboardInterrupt,) * 2])
    def test_an_unfinished_file_is_removed(self, tmp_path, monkeypatch, step, error, raised):
        def opening(path, mode):
            return Broken(open(path, mode), step, error)

        monkeypatch.setattr(kept_result, "open", opening, raising=False)
        with pytest.raises(raised):
            save_result(str(tmp_path / "scan.json"), b"{}\n")
        assert os.listdir(tmp_path) == []

    def test_a_file_that_cannot_be_removed_stays(self, tmp_path, monkeypatch):
        """And the refusal is still the one about the writing."""

        def opening(path, mode):
            return Broken(open(path, mode), "flush", OSError)

        def held(_):
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(kept_result, "open", opening, raising=False)
        monkeypatch.setattr(os, "remove", held)
        with pytest.raises(ResultNotSaved, match="cannot be written: No space left"):
            save_result(str(tmp_path / "scan.json"), b"{}\n")
        assert os.listdir(tmp_path) == ["scan.json"]

    def test_a_file_that_reads_back_differently_is_removed(self, tmp_path, monkeypatch):
        monkeypatch.setattr(os, "fsync", lambda handle: os.ftruncate(handle, 2))
        with pytest.raises(ResultNotSaved, match="does not hold what was written"):
            save_result(str(tmp_path / "scan.json"), b"{}\n")
        assert os.listdir(tmp_path) == []

    def test_it_is_synced_whole_before_a_reference_is_given(self, tmp_path, monkeypatch):
        sizes = []
        monkeypatch.setattr(os, "fsync", lambda handle: sizes.append(os.fstat(handle).st_size))
        save_result(str(tmp_path / "scan.json"), b"{}\n")
        assert sizes == [3]

    @pytest.mark.parametrize(
        "name",
        [
            "scan.txt",
            "scan.json.",
            "scan.json ",
            "scan.json\n",
            ".json",
            ".scan.json",
            "-scan.json",
            "scan one.json",
            "scan:one.json",
            "scané.json",
            "a" * 124 + ".json",
            "",
        ],
    )
    def test_a_name_that_is_no_id(self, name):
        with pytest.raises(ResultNotSaved, match="the file's name must"):
            check_new_file(name)

    @pytest.mark.parametrize("name", ["CON.json", "nul.json", "Com1.json", "lpt9.scan.json"])
    def test_a_name_that_begins_with_a_windows_device_name(self, monkeypatch, name):
        """Refused by its name alone, before the folder or the file is looked for."""
        touched = []
        with monkeypatch.context() as patch:
            patch.setattr(os.path, "lexists", touched.append)
            patch.setattr(os.path, "isdir", lambda path: touched.append(path) or True)
            with pytest.raises(ResultNotSaved, match="begins with a Windows device name"):
                check_new_file(name)
        assert touched == []

    @pytest.mark.parametrize(
        "name", ["a.json", "Bus_scan-1.2@x+y.json", "console.json", "a" * 123 + ".json"]
    )
    def test_an_accepted_name_has_the_form_of_a_record_id(self, tmp_path, monkeypatch, name):
        monkeypatch.chdir(tmp_path)
        assert check_new_file(name) == name and RECORD_ID.fullmatch(name)
        reference = save_result(name, b"{}\n")
        assert set(reference) == {"kind", "id", "sha256"}
        assert reference["kind"] == "test_result"
        assert RECORD_SHA256.fullmatch(reference["sha256"])


class TestCheckPassed:
    """What the upload call for a project asks of a file ``bus-scan-check --save`` made."""

    MANIFEST = (FIXTURES / "manifest.json").read_bytes()
    PROJECT = "env-monitor-modules"

    def kept(self, folder, capture=GOOD):
        saved = folder / "scan.json"
        run(folder, capture, saved)
        return saved.read_bytes()

    def refused(self, data, project_id=PROJECT, manifest=MANIFEST):
        with pytest.raises(BuildPlanRefused) as caught:
            check_passed(data, project_id, manifest)
        assert caught.value.field == "bus_scan"
        return caught.value.reason

    def test_a_scan_that_passed(self, tmp_path):
        assert check_passed(self.kept(tmp_path), self.PROJECT, self.MANIFEST) is None

    def test_a_scan_that_did_not(self, tmp_path):
        data = self.kept(tmp_path, scan(DISPLAY).encode())
        assert self.refused(data) == "says that the scan did not pass"

    @pytest.mark.parametrize("passed", [False, None, 1, "true", [True]])
    def test_only_true_is_a_pass(self, tmp_path, passed):
        document = json.loads(self.kept(tmp_path))
        document["result"]["passed"] = passed
        assert self.refused(json.dumps(document).encode()) == "says that the scan did not pass"

    def test_a_later_version_of_the_format(self, tmp_path):
        """All that this version looks for is there, but it may mean something else."""
        data = self.kept(tmp_path).replace(b"bus-scan-result/1", b"bus-scan-result/2")
        assert self.refused(data) == "is not a bus scan result this version can read"

    def test_another_project(self, tmp_path):
        reason = self.refused(self.kept(tmp_path), project_id="another-project")
        assert reason == f"is about another project: {self.PROJECT!r}"

    def test_another_version_of_the_manifest(self, tmp_path):
        """One more byte is enough, whatever it means to JSON."""
        reason = self.refused(self.kept(tmp_path), manifest=self.MANIFEST + b"\n")
        assert reason == (
            "was judged with another version of the manifest. Judge the capture again, or "
            "scan again if the wiring has changed"
        )

    @pytest.mark.parametrize(
        "data",
        [
            b"",
            b"{",
            b"\xff",
            b"7",
            b"null",
            b'"text"',
            b"[]",
            b"{}",
            pytest.param(b"[" * 100_000, id="deep"),
        ],
    )
    def test_not_a_kept_result(self, data):
        assert self.refused(data) == "is not a bus scan result this version can read"

    @pytest.mark.parametrize("value", [None, 7, "text", [], {}])
    @pytest.mark.parametrize("key", ["format", "judged", "result"])
    def test_a_part_of_it_that_cannot_be_read(self, tmp_path, key, value):
        document = json.loads(self.kept(tmp_path))
        document[key] = value
        assert self.refused(json.dumps(document).encode()).startswith("is not a bus scan result")
        del document[key]
        assert self.refused(json.dumps(document).encode()).startswith("is not a bus scan result")

    def test_another_format(self, tmp_path):
        data = self.kept(tmp_path).replace(b"accelerapp-bus-scan-result/1", b"another/1")
        assert self.refused(data) == "is not a bus scan result this version can read"
