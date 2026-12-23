"""
The files the firmware commands and the MCP server read.

Both interfaces read the same files by the same rules, and each has its own way to
say no. So a function here raises :class:`InputRefused` with the message, and the
caller decides how it is shown.
"""

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Optional, Tuple, Union

from .board_lookup import BoardLookup, board_of, look_up_board_id


class InputRefused(ValueError):
    """A file is missing, cannot be read, or is not what it should be."""


def read_json(path: Union[str, Path]) -> Any:
    """What a JSON file holds."""
    try:
        # Bytes, so that json finds the encoding.
        return json.loads(Path(path).read_bytes())
    except (ValueError, RecursionError) as error:
        raise InputRefused(f"{path} is not JSON: {error}")
    except OSError as error:
        raise InputRefused(f"{path} cannot be read: {error.strerror}")


def look_up_board(
    document: Mapping[str, Any], parts: Union[str, Path], board_id: Optional[str]
) -> BoardLookup:
    """The board id for a manifest, from OpenPartsCore's record of its board.

    ``parts`` is an OpenPartsCore folder. Raises what
    :func:`.board_lookup.look_up_board_id` raises as well.
    """
    board = board_of(document)
    folder = Path(parts) / "data" / "boards"
    if not folder.is_dir():
        raise InputRefused(f"{parts} is not an OpenPartsCore folder: no data/boards in it")
    path = folder / f"{board.slug}.json"
    if not path.is_file():
        raise InputRefused(f"{parts} has no record of {board.part_id}")
    return look_up_board_id(document, read_json(path), board_id)


def read_capture(path: Union[str, Path], longest: int) -> Tuple[bytes, str]:
    """What a serial monitor captured, as bytes and as text.

    ``longest`` is the limit, in characters, of the check that gets the text.
    """
    # A character is at most four bytes in UTF-8 and UTF-16, so a file cut here is
    # still over the limit once decoded, and the check refuses it.
    try:
        with open(path, "rb") as stream:
            data = stream.read(4 * longest + 4)
    except OSError:
        raise InputRefused(f"{path} cannot be read")
    encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    return data, data.decode(encoding, errors="replace")


def elf_sha256(path: Union[str, Path]) -> str:
    """The SHA-256 of a build's ELF file, which is the name the program prints."""
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as stream:
            block = stream.read(1 << 20)
            if not block.startswith(b"\x7fELF"):
                raise InputRefused(f"{path} is not an ELF file")
            while block:
                digest.update(block)
                block = stream.read(1 << 20)
    except OSError:
        raise InputRefused(f"{path} cannot be read")
    return digest.hexdigest()
