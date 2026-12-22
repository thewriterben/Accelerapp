"""
Board id lookup: which Arduino board id a project's board has.

A project manifest names its board by a line of its bill of materials (``U1``),
and that line names a part (``boards/...``). OpenPartsCore's record of the part
may list the ids an Arduino core gives that board (its ADR-0011).

* :func:`board_of` follows the first two steps, inside the manifest.
* :func:`look_up_board_id` takes that part's record and says which id to build
  for, or refuses.

This module is data in, data out, like :mod:`.build_plan`: it opens no file. The
command that reads the record is ``accelerapp firmware-plan``.
``docs/FIRMWARE_BUILD_PLAN.md``, decision 3, records the choices made here.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .build_plan import (
    _VERSION,
    BuildPlanRefused,
    _check_board_id,
    _check_core,
    _firmware_block,
    _refuse_device_name,
    _shown,
    _text,
)

#: ``$defs/ref`` and the ``boards/`` half of ``$defs/part_id`` in OpenBuildCore's
#: ``schema/project.v1.schema.json``, read at its main on 2026-12-21.
_REF = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,15}")
_BOARD_PART = re.compile(r"boards/([a-z0-9][a-z0-9._-]{0,63})")
#: The longest name, and the longest text telling two ids apart, that
#: OpenPartsCore's ``schema/part.schema.json`` allows.
_RECORD_TEXT_MAX = 200


@dataclass(frozen=True)
class ProjectBoard:
    """The board a manifest's firmware is for."""

    #: The line of the bill of materials, for example ``U1``.
    ref: str
    #: The part on that line, for example ``boards/example-board``.
    part_id: str
    #: The part id without ``boards/``: what OpenPartsCore names the record's file.
    slug: str


@dataclass(frozen=True)
class ListedBoard:
    """One id a board's record lists."""

    board_id: str
    name: str
    #: What sets this one apart from the others. ``None`` when it is the only one.
    told_apart_by: Optional[str]


@dataclass(frozen=True)
class BoardLookup:
    """The id to build for, and where it came from."""

    board_id: str
    ref: str
    part_id: str
    #: ``record`` when the record's only id was taken, ``caller`` when one was given.
    chosen_by: str
    #: The three below are ``None`` when the record lists no id.
    name: Optional[str]
    told_apart_by: Optional[str]
    #: The core version whose board list the record was made from.
    core_version: Optional[str]
    #: What a person should know before relying on the id.
    notes: Tuple[str, ...]

    def as_dict(self) -> Dict[str, Any]:
        """The lookup as plain data, ready for JSON."""
        return {**asdict(self), "notes": list(self.notes)}


def board_of(manifest: Mapping[str, Any]) -> ProjectBoard:
    """The board ``firmware.board`` names, found in the bill of materials.

    Raises:
        BuildPlanRefused: when there is no firmware block, or its board is not
            one line of the bill of materials whose part is a board.
    """
    field = "firmware.board"
    ref = _text(field, _firmware_block(manifest.get("firmware")).get("board"))
    if _REF.fullmatch(ref) is None:
        raise BuildPlanRefused(field, f"{_shown(ref)} is not a line of a bill of materials")
    bom = manifest.get("bom")
    if not isinstance(bom, list):
        raise BuildPlanRefused("bom", "the manifest has no bill of materials to find the board in")
    lines = [line for line in bom if isinstance(line, Mapping) and line.get("ref") == ref]
    if len(lines) != 1:
        raise BuildPlanRefused(
            field,
            f"{ref} is on {len(lines) or 'no'} line{'s' if lines else ''} "
            "of the bill of materials, and must be on one",
        )
    part_id = lines[0].get("part_id")
    match = _BOARD_PART.fullmatch(part_id) if isinstance(part_id, str) else None
    if match is None:
        raise BuildPlanRefused(field, f"{ref} is {_shown(part_id)}, which is not a board")
    _refuse_device_name(field, match.group(1))
    return ProjectBoard(ref=ref, part_id=match.group(0), slug=match.group(1))


def _record_text(entry: Mapping[str, Any], key: str) -> str:
    """Text from the record that may be printed: one line, nothing invisible.

    This is stricter than OpenPartsCore's schema, which refuses control
    characters only below U+0080 and allows, for example, a character that
    reverses the direction of the text after it.
    """
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > _RECORD_TEXT_MAX:
        raise BuildPlanRefused(
            "record", f"{key} of an Arduino board is not 1 to {_RECORD_TEXT_MAX} characters of text"
        )
    if not value.isprintable():
        raise BuildPlanRefused(
            "record", f"{key} of an Arduino board holds a character that is not printable"
        )
    return value


def _listed_boards(record: Mapping[str, Any]) -> Tuple[List[ListedBoard], Optional[str]]:
    """The ids a record lists and the core version they were read from.

    No ``arduino`` block means no id is known. A block that is there and cannot
    be read is refused, so that a damaged record is not taken for an empty one.
    """
    if "arduino" not in record:
        return [], None
    block = record["arduino"]
    entries = block.get("boards") if isinstance(block, Mapping) else None
    if not isinstance(entries, list) or not entries:
        raise BuildPlanRefused("record", "its arduino block lists no boards")
    version = block.get("core_version")
    if not isinstance(version, str) or _VERSION.fullmatch(version) is None:
        raise BuildPlanRefused("record", "its arduino block does not say which core version it is")
    boards: List[ListedBoard] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise BuildPlanRefused("record", "an Arduino board in it is not an object")
        boards.append(
            ListedBoard(
                board_id=_check_board_id(entry.get("id"), "record"),
                name=_record_text(entry, "name"),
                told_apart_by=_record_text(entry, "told_apart_by") if len(entries) > 1 else None,
            )
        )
    if len({board.board_id for board in boards}) != len(boards):
        raise BuildPlanRefused("record", "lists an Arduino board id twice")
    return boards, version


def _described(boards: List[ListedBoard]) -> str:
    return "; ".join(
        f"{board.board_id} ({board.name}"
        + (f": {board.told_apart_by})" if board.told_apart_by else ")")
        for board in boards
    )


def look_up_board_id(manifest: Mapping[str, Any], record: Any, board_id: Any = None) -> BoardLookup:
    """The Arduino board id to build this project for.

    Args:
        manifest: the project manifest, as it is in the file.
        record: OpenPartsCore's record of the part :func:`board_of` names.
        board_id: the id the caller gave, or ``None`` to take the record's.

    A record with several ids has no default: which board is on the bench is not
    something a record can say, so without ``board_id`` the call is refused and
    every id is named (Benji, 2026-12-21). A ``board_id`` the record does not
    list is refused too, unless the record lists none.

    Raises:
        BuildPlanRefused: for the reasons above, or an input that fails its check.
    """
    board = board_of(manifest)
    core = _check_core(_firmware_block(manifest.get("firmware")).get("core"))
    given = None if board_id is None else _check_board_id(board_id)
    if not isinstance(record, Mapping) or record.get("id") != board.part_id:
        raise BuildPlanRefused("record", f"is not the record of {board.part_id}")
    listed, version = _listed_boards(record)
    if listed and not any(entry.board_id.startswith(core.name + ":") for entry in listed):
        raise BuildPlanRefused(
            "board_id",
            f"the record of {board.part_id} lists no id of the manifest's core, {core.name}: "
            + _described(listed),
        )

    if given is None:
        if not listed:
            raise BuildPlanRefused(
                "board_id",
                f"the record of {board.part_id} lists no Arduino board id, so none is known; "
                "give one",
            )
        if len(listed) > 1:
            raise BuildPlanRefused(
                "board_id",
                f"the record of {board.part_id} lists {len(listed)} ids, and which one is right "
                f"depends on the board you have; give one of: {_described(listed)}",
            )
        chosen: Optional[ListedBoard] = listed[0]
        answer = listed[0].board_id
    else:
        answer = given
        chosen = next((entry for entry in listed if entry.board_id == given), None)
        if listed and chosen is None:
            raise BuildPlanRefused(
                "board_id",
                f"{given} is not an id the record of {board.part_id} lists: {_described(listed)}",
            )

    notes = []
    if chosen is None:
        notes.append(
            f"The record of {board.part_id} lists no Arduino board id, "
            "so the id given was not checked against it."
        )
    elif version != core.version:
        notes.append(
            f"The record's ids were read from core version {version} and the manifest pins "
            f"{core.version}. That version may not have this id."
        )
    return BoardLookup(
        board_id=answer,
        ref=board.ref,
        part_id=board.part_id,
        chosen_by="record" if given is None else "caller",
        name=chosen.name if chosen else None,
        told_apart_by=chosen.told_apart_by if chosen else None,
        core_version=version,
        notes=tuple(notes),
    )
