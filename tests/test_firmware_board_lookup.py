"""
Tests for the board id lookup (``accelerapp.firmware.board_lookup``).

The core, the boards, their ids and their names are made up for the tests.

The refusal tests assert on ``BuildPlanRefused.field``, not only on the refusal.
"""

import ast
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from accelerapp.cli import main
from accelerapp.firmware import board_lookup
from accelerapp.firmware.board_lookup import board_of, look_up_board_id
from accelerapp.firmware.build_plan import BuildPlanRefused, plan_build

WORK = "A:\\studio-work\\firmware"
CORE = "examplevendor:examplearch"
SMALL = CORE + ":small"
LARGE = CORE + ":large"
PART = "boards/example-board"


def manifest(**changes):
    document = {
        "schema_version": 1,
        "id": "example-project",
        "bom": [
            {"ref": "U1", "part_id": PART},
            {"ref": "U2", "part_id": "electronic/example-sensor"},
        ],
        "firmware": {
            "framework": "arduino",
            "board": "U1",
            "sketch": "example-sketch",
            "core": {"name": CORE, "version": "1.2.3"},
            "libraries": None,
        },
    }
    document.update(changes)
    return document


def with_firmware(**changes):
    return manifest(firmware={**manifest()["firmware"], **changes})


def entry(board_id, told_apart_by=None, name="Example Board"):
    listed = {"id": board_id, "name": name}
    if told_apart_by is not None:
        listed["told_apart_by"] = told_apart_by
    return listed


ONE = [entry(SMALL)]
TWO = [entry(SMALL, "4 MB flash"), entry(LARGE, "8 MB flash")]


def record(boards=None, version="1.2.3", **changes):
    """OpenPartsCore's record of the board; with no ``boards``, one with no ids."""
    document = {"id": PART}
    if boards is not None:
        document["arduino"] = {"source": {}, "core_version": version, "boards": boards}
    document.update(changes)
    return document


def refused(field, call, *arguments):
    with pytest.raises(BuildPlanRefused) as caught:
        call(*arguments)
    assert caught.value.field == field, str(caught.value)
    return caught.value.reason


class TestBoardOf:
    def test_it_follows_the_ref_to_the_part(self):
        board = board_of(manifest())
        assert (board.ref, board.part_id, board.slug) == ("U1", PART, "example-board")

    @pytest.mark.parametrize("firmware", [None, [], "U1"])
    def test_no_firmware_block(self, firmware):
        assert "no firmware block" in refused("firmware", board_of, manifest(firmware=firmware))

    def test_a_manifest_that_leaves_the_firmware_key_out(self):
        document = manifest()
        del document["firmware"]
        refused("firmware", board_of, document)

    @pytest.mark.parametrize("ref", [None, 1, "", "U1\n", "U 1", "1U", "U" * 17])
    def test_a_ref_out_of_form(self, ref):
        refused("firmware.board", board_of, with_firmware(board=ref))

    def test_a_ref_that_is_on_no_line(self):
        assert "on no line " in refused("firmware.board", board_of, with_firmware(board="U9"))

    def test_a_ref_that_is_on_two_lines(self):
        bom = [{"ref": "U1", "part_id": PART}, {"ref": "U1", "part_id": "boards/other"}]
        assert "on 2 lines " in refused("firmware.board", board_of, manifest(bom=bom))

    def test_a_part_that_is_not_a_board(self):
        reason = refused("firmware.board", board_of, with_firmware(board="U2"))
        assert "electronic/example-sensor" in reason

    @pytest.mark.parametrize(
        "part_id",
        [None, "boards/", "boards/../secret", "boards/a/b", "boards/a\\b", "boards/a\n", "boards/A"]
        + ["boards/" + "a" * 65, "boards/.a"]
        + ["boards/con", "boards/com3", "boards/nul.x"],
    )
    def test_a_part_id_that_must_not_become_a_file_name(self, part_id):
        refused("firmware.board", board_of, manifest(bom=[{"ref": "U1", "part_id": part_id}]))

    @pytest.mark.parametrize("bom", [None, {}, "U1"])
    def test_no_bill_of_materials(self, bom):
        refused("bom", board_of, manifest(bom=bom))


class TestLookUp:
    def test_the_only_id_is_taken(self):
        found = look_up_board_id(manifest(), record(ONE))
        assert found.as_dict() == {
            "board_id": SMALL,
            "ref": "U1",
            "part_id": PART,
            "chosen_by": "record",
            "name": "Example Board",
            "told_apart_by": None,
            "core_version": "1.2.3",
            "notes": [],
        }

    def test_several_ids_are_all_named_and_none_is_taken(self):
        reason = refused("board_id", look_up_board_id, manifest(), record(TWO))
        for text in (SMALL, "4 MB flash", LARGE, "8 MB flash"):
            assert text in reason

    @pytest.mark.parametrize("wanted, apart", [(SMALL, "4 MB flash"), (LARGE, "8 MB flash")])
    def test_a_given_id_that_is_listed(self, wanted, apart):
        found = look_up_board_id(manifest(), record(TWO), wanted)
        assert (found.board_id, found.chosen_by) == (wanted, "caller")
        assert (found.told_apart_by, found.notes) == (apart, ())

    @pytest.mark.parametrize("boards", [ONE, TWO])
    def test_a_given_id_that_is_not_listed_is_refused(self, boards):
        reason = refused("board_id", look_up_board_id, manifest(), record(boards), CORE + ":other")
        assert CORE + ":other" in reason
        assert all(listed["id"] in reason for listed in boards)

    def test_no_id_known_and_none_given(self):
        assert "none is known" in refused("board_id", look_up_board_id, manifest(), record())

    def test_no_id_known_and_one_given_says_it_was_not_checked(self):
        found = look_up_board_id(manifest(), record(), LARGE)
        assert (found.board_id, found.chosen_by) == (LARGE, "caller")
        assert (found.name, found.core_version) == (None, None)
        assert len(found.notes) == 1 and "not checked" in found.notes[0]

    @pytest.mark.parametrize("given", [None, SMALL])
    def test_another_core_version_is_used_and_said(self, given):
        found = look_up_board_id(manifest(), record(ONE, version="2.0.0"), given)
        assert found.board_id == SMALL
        assert len(found.notes) == 1
        assert "2.0.0" in found.notes[0] and "1.2.3" in found.notes[0]

    @pytest.mark.parametrize("boards", [ONE, TWO])
    def test_ids_of_another_core_only(self, boards):
        document = with_firmware(core={"name": "othervendor:otherarch", "version": "1.2.3"})
        reason = refused("board_id", look_up_board_id, document, record(boards))
        assert "othervendor:otherarch" in reason and "give one" not in reason

    @pytest.mark.parametrize("given", [None, SMALL])
    def test_a_core_whose_name_only_begins_like_the_listed_one(self, given):
        document = with_firmware(core={"name": CORE[:-1], "version": "1.2.3"})
        reason = refused("board_id", look_up_board_id, document, record(ONE), given)
        assert "lists no id of the manifest's core" in reason

    def test_a_given_id_out_of_form(self):
        refused("board_id", look_up_board_id, manifest(), record(ONE), SMALL + "; calc")

    def test_a_core_that_is_not_pinned(self):
        document = with_firmware(core={"name": CORE, "version": "latest"})
        refused("firmware.core.version", look_up_board_id, document, record(ONE))


class TestRefusesRecord:
    @pytest.mark.parametrize("other", [None, [], {}, {"id": "boards/other"}])
    def test_not_the_record_of_the_board(self, other):
        refused("record", look_up_board_id, manifest(), other, SMALL)

    @pytest.mark.parametrize(
        "block",
        [
            None,
            {},
            {"core_version": "1.2.3", "boards": []},
            {"core_version": "1.2.3", "boards": {"id": SMALL}},
            {"core_version": "1.2.3", "boards": [SMALL]},
            {"core_version": "latest", "boards": ONE},
            {"boards": ONE},
        ],
    )
    def test_a_damaged_block_is_not_taken_for_none(self, block):
        # A given id would pass if the block were taken for a missing one.
        refused("record", look_up_board_id, manifest(), record(arduino=block), SMALL)

    @pytest.mark.parametrize("board_id", [None, SMALL + ":option=1", SMALL + "\n", "-x"])
    def test_a_listed_id_out_of_form(self, board_id):
        refused("record", look_up_board_id, manifest(), record([entry(board_id)]))

    def test_an_id_listed_twice(self):
        boards = [entry(SMALL, "4 MB flash"), entry(SMALL, "8 MB flash")]
        refused("record", look_up_board_id, manifest(), record(boards), SMALL)

    def test_several_ids_that_are_not_told_apart(self):
        boards = [entry(SMALL, "4 MB flash"), entry(LARGE)]
        refused("record", look_up_board_id, manifest(), record(boards), SMALL)

    @pytest.mark.parametrize(
        "text", ["", " ", "x" * 201, 5, "a\nb", "\x1b[31mred", "\x9b31mred", "a\u202eb"]
    )
    def test_text_that_must_not_be_printed(self, text):
        refused("record", look_up_board_id, manifest(), record([entry(SMALL, name=text)]))
        boards = [entry(SMALL, text), entry(LARGE, "8 MB flash")]
        refused("record", look_up_board_id, manifest(), record(boards))


def test_the_module_opens_nothing():
    tree = ast.parse(Path(board_lookup.__file__).read_text(encoding="utf-8"))
    imported = set()
    called = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            called.add(node.func.id)
    assert imported == {"__future__", "re", "dataclasses", "typing", "build_plan"}
    assert not called & {"open", "exec", "eval", "compile", "__import__", "input"}


class TestCommand:
    def run(self, folder, parts_record, *options, document=None):
        boards = folder / "parts" / "data" / "boards"
        boards.mkdir(parents=True)
        if parts_record is not None:
            text = parts_record if isinstance(parts_record, str) else json.dumps(parts_record)
            (boards / "example-board.json").write_text(text, encoding="utf-8")
        path = folder / "example-project.json"
        path.write_text(json.dumps(document or manifest()), encoding="utf-8")
        return CliRunner().invoke(
            main, ["firmware-plan", str(path), "--work-folder", WORK, *options]
        )

    def parts(self, folder):
        return ["--parts", str(folder / "parts")]

    def test_the_only_id_is_planned_for(self, tmp_path):
        result = self.run(tmp_path, record(ONE), *self.parts(tmp_path))
        assert result.exit_code == 0, result.output
        output = json.loads(result.output)
        lookup = output.pop("board_lookup")
        assert (
            output == plan_build(manifest()["firmware"], SMALL, WORK, "example-project").as_dict()
        )
        assert (lookup["board_id"], lookup["chosen_by"]) == (SMALL, "record")

    def test_several_ids_are_listed_and_nothing_is_planned(self, tmp_path):
        result = self.run(tmp_path, record(TWO), *self.parts(tmp_path))
        assert result.exit_code == 1
        assert "refused: board_id" in result.output
        assert SMALL in result.output and LARGE in result.output
        assert "compile_arguments" not in result.output

    def test_one_of_several_is_given(self, tmp_path):
        result = self.run(tmp_path, record(TWO), *self.parts(tmp_path), "--board-id", LARGE)
        assert result.exit_code == 0, result.output
        output = json.loads(result.output)
        assert output["board_id"] == LARGE
        assert output["board_lookup"]["told_apart_by"] == "8 MB flash"

    def test_an_unlisted_id_is_refused_with_parts_and_used_without(self, tmp_path):
        other = CORE + ":other"
        result = self.run(tmp_path, record(ONE), *self.parts(tmp_path), "--board-id", other)
        assert result.exit_code == 1 and "refused: board_id" in result.output
        path = str(tmp_path / "example-project.json")
        result = CliRunner().invoke(
            main, ["firmware-plan", path, "--work-folder", WORK, "--board-id", other]
        )
        assert result.exit_code == 0, result.output
        assert "board_lookup" not in json.loads(result.output)

    def test_neither_option(self, tmp_path):
        result = self.run(tmp_path, record(ONE))
        assert result.exit_code == 2
        assert "--board-id" in result.output and "--parts" in result.output

    def test_no_record_of_the_board(self, tmp_path):
        result = self.run(tmp_path, None, *self.parts(tmp_path), "--board-id", SMALL)
        assert result.exit_code == 1
        assert f"no record of {PART}" in result.output

    def test_a_folder_that_is_not_openpartscore(self, tmp_path):
        result = self.run(tmp_path, record(ONE), "--parts", str(tmp_path))
        assert result.exit_code == 1
        assert "not an OpenPartsCore folder" in result.output

    @pytest.mark.parametrize("text", ["{", "[" * 100_000], ids=["cut-short", "too-deep"])
    def test_a_record_that_is_not_json(self, tmp_path, text):
        result = self.run(tmp_path, text, *self.parts(tmp_path))
        assert result.exit_code == 1
        assert "is not JSON" in result.output

    def test_no_firmware_block(self, tmp_path):
        document = manifest(firmware=None)
        result = self.run(tmp_path, record(ONE), *self.parts(tmp_path), document=document)
        assert result.exit_code == 1
        assert "no firmware block" in result.output
