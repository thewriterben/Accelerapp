"""
Command-line interface for Accelerapp.
"""

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path

import click

from . import __version__
from .core import AccelerappCore
from .firmware.board_lookup import board_of, look_up_board_id
from .firmware.build_plan import (
    BuildPlanRefused,
    display_lines,
    plan_build,
    plan_bus_scan,
)
from .firmware.build_run import (
    BuildFailed,
    build_bus_scan,
    build_project,
    checked_flash_command,
    checked_project_flash_command,
)
from .firmware.bus_scan import MAX_CAPTURE, BusScanRefused, check_bus_scan
from .firmware.bus_scan_result import ResultNotSaved, check_new_file, result_bytes, save_result
from .firmware.readings import MAX_CAPTURE as MAX_READINGS_CAPTURE
from .firmware.readings import ReadingsRefused, check_readings


@click.group()
@click.version_option(version=__version__)
def main():
    """
    Accelerapp - Next Generation Hardware Control Platform

    Generate firmware, software, and UI from hardware specifications.
    """
    pass


@main.command()
@click.argument("config_file", type=click.Path(exists=True))
@click.option(
    "--output", "-o", default="./generated_output", help="Output directory for generated code"
)
@click.option("--firmware-only", is_flag=True, help="Generate only firmware")
@click.option("--software-only", is_flag=True, help="Generate only software")
@click.option("--ui-only", is_flag=True, help="Generate only UI")
def generate(config_file, output, firmware_only, software_only, ui_only):
    """
    Generate code from a hardware specification file.

    CONFIG_FILE: Path to YAML configuration file with hardware specs
    """
    click.echo(f"Loading configuration from: {config_file}")

    # Initialize core
    core = AccelerappCore(Path(config_file))
    output_dir = Path(output)

    # Determine what to generate
    if not (firmware_only or software_only or ui_only):
        # Generate everything
        click.echo("Generating complete stack: firmware, software, and UI...")
        results = core.generate_all(output_dir)

        click.echo("\n✓ Generation complete!")
        for component, result in results.items():
            if result["status"] == "success":
                click.echo(f"  {component}: {result['output_dir']}")
            else:
                click.echo(f"  {component}: ERROR - {result.get('error', 'Unknown error')}")
    else:
        # Generate specific components
        if firmware_only:
            click.echo("Generating firmware...")
            result = core.generate_firmware(output_dir / "firmware")
            if result["status"] == "success":
                click.echo(f"✓ Firmware generated: {result['output_dir']}")
            else:
                click.echo(f"✗ Error: {result.get('error')}")

        if software_only:
            click.echo("Generating software...")
            result = core.generate_software(output_dir / "software")
            if result["status"] == "success":
                click.echo(f"✓ Software generated: {result['output_dir']}")
            else:
                click.echo(f"✗ Error: {result.get('error')}")

        if ui_only:
            click.echo("Generating UI...")
            result = core.generate_ui(output_dir / "ui")
            if result["status"] == "success":
                click.echo(f"✓ UI generated: {result['output_dir']}")
            else:
                click.echo(f"✗ Error: {result.get('error')}")


@main.command()
@click.argument("output_file", type=click.Path())
def init(output_file):
    """
    Create a sample configuration file.

    OUTPUT_FILE: Path where the sample config will be created
    """
    sample_config = """# Accelerapp Hardware Configuration
device_name: "My Custom Device"
platform: "arduino"  # Options: arduino, stm32, esp32
software_language: "python"  # Options: python, cpp, javascript
ui_framework: "react"  # Options: react, vue, html

# Hardware specifications
hardware:
  mcu: "ATmega328P"
  clock_speed: "16MHz"
  memory: "32KB"

# Pin definitions
pins:
  LED_PIN: 13
  SENSOR_PIN: A0
  BUTTON_PIN: 2

# Timing configurations
timing:
  BAUD_RATE: 9600
  SAMPLE_RATE: 100

# Peripheral definitions
peripherals:
  - type: "led"
    pin: 13
    description: "Status LED"

  - type: "sensor"
    pin: "A0"
    description: "Analog sensor input"

  - type: "button"
    pin: 2
    description: "User input button"

# Communication settings
communication:
  protocol: "serial"
  baudrate: 9600
  data_format: "json"
"""

    output_path = Path(output_file)
    output_path.write_text(sample_config)
    click.echo(f"✓ Sample configuration created: {output_file}")
    click.echo("\nEdit this file with your hardware specifications, then run:")
    click.echo(f"  accelerapp generate {output_file}")


@main.command()
def info():
    """Display information about Accelerapp."""
    click.echo("Accelerapp v0.1.0")
    click.echo("\nNext Generation Hardware Control Platform")
    click.echo("\nFeatures:")
    click.echo("  • Firmware generation for multiple platforms")
    click.echo("  • Software SDK generation (Python, C++, JavaScript)")
    click.echo("  • UI generation (React, Vue, HTML)")
    click.echo("  • Agentic coding swarm architecture")
    click.echo("\nSupported Platforms:")
    click.echo("  • Arduino")
    click.echo("  • STM32")
    click.echo("  • ESP32")
    click.echo("\nFor more information, visit:")
    click.echo("  https://github.com/thewriterben/Accelerapp")


def _read_json(path):
    try:
        # Bytes, so that json finds the encoding.
        return json.loads(Path(path).read_bytes())
    except (ValueError, RecursionError) as error:
        raise click.ClickException(f"{path} is not JSON: {error}")
    except OSError as error:
        raise click.ClickException(f"{path} cannot be read: {error.strerror}")


def _look_up_board(document, parts, board_id):
    """The board id for a manifest, from OpenPartsCore's record of its board."""
    board = board_of(document)
    folder = Path(parts) / "data" / "boards"
    if not folder.is_dir():
        raise click.ClickException(f"{parts} is not an OpenPartsCore folder: no data/boards in it")
    path = folder / f"{board.slug}.json"
    if not path.is_file():
        raise click.ClickException(f"{parts} has no record of {board.part_id}")
    return look_up_board_id(document, _read_json(path), board_id)


def _project_options(command):
    """A project manifest, and the two ways to say which board id it is for."""
    for option in (
        click.option(
            "--parts",
            type=click.Path(exists=True, file_okay=False),
            help="OpenPartsCore folder to look the board id up in. A --board-id its record "
            "does not list is refused; leave --parts out to use one anyway",
        ),
        click.option(
            "--board-id",
            help="Arduino board id: vendor:architecture:board. Needed without --parts, and "
            "with it when the board's record does not list exactly one",
        ),
        click.argument("manifest", type=click.Path(exists=True, dir_okay=False)),
    ):
        command = option(command)
    return command


def _project(manifest, board_id, parts):
    """The manifest, the board id to build for, and its lookup when there was one."""
    if board_id is None and parts is None:
        raise click.UsageError("Give --board-id, --parts, or both.")
    document = _read_json(manifest)
    if not isinstance(document, dict):
        raise click.ClickException(f"{manifest} is not a project manifest")
    if parts is None:
        return document, board_id, None
    lookup = _look_up_board(document, parts, board_id)
    return document, lookup.board_id, lookup


def _echo_project(output, lookup):
    """Print a plan or a record as JSON, with the board id's lookup when there was one."""
    if lookup is not None:
        output["board_lookup"] = lookup.as_dict()
    click.echo(json.dumps(output, indent=2))


@main.command("firmware-plan")
@_project_options
@click.option("--work-folder", required=True, help="Folder every path in the plan is under")
def firmware_plan(manifest, board_id, parts, work_folder):
    """
    Print the build plan for a project manifest, as JSON. Runs nothing.

    MANIFEST: Path to a project manifest (OpenBuildCore schema version 1)

    With --parts the output also has "board_lookup": where the board id came
    from, and what to know before relying on it.
    """
    try:
        document, board_id, lookup = _project(manifest, board_id, parts)
        plan = plan_build(document.get("firmware"), board_id, work_folder, document.get("id"))
    except BuildPlanRefused as refused:
        raise click.ClickException(f"refused: {refused}")
    _echo_project(plan.as_dict(), lookup)


@main.command("bus-scan-plan")
@click.option("--board-id", required=True, help="Arduino board id: vendor:architecture:board")
@click.option("--work-folder", required=True, help="Folder every path in the plan is under")
def bus_scan_plan(board_id, work_folder):
    """
    Print the build plan for a board's bus scan test sketch, as JSON. Runs nothing.
    """
    try:
        plan = plan_bus_scan(board_id, work_folder)
    except BuildPlanRefused as refused:
        raise click.ClickException(f"refused: {refused}")
    click.echo(json.dumps(plan.as_dict(), indent=2))


@contextmanager
def _build_errors():
    """End the command with what was refused or what failed."""
    try:
        yield
    except BuildPlanRefused as refused:
        raise click.ClickException(f"refused: {refused}")
    except BuildFailed as failed:
        raise click.ClickException(str(failed))
    except OSError as error:
        raise click.ClickException(f"a file could not be read, written or deleted: {error}")


@main.command("firmware-build")
@_project_options
@click.option("--work-folder", required=True, help="Folder every path in the plan is under")
@click.option("--arduino-cli", required=True, help="Full path of arduino-cli.exe")
def firmware_build(manifest, board_id, parts, work_folder, arduino_cli):
    """
    Compile a project's sketch, and print a record of the build as JSON.

    MANIFEST: Path to a project manifest (OpenBuildCore schema version 1)

    Builds only a sketch this package carries: the manifest's firmware.sketch
    is its name, and firmware.source is null. Runs arduino-cli with its
    downloads blocked. The core must already be installed in the plan's data
    folder. Replaces this project's last build in the work folder. Flashes
    nothing.

    With --parts the output also has "board_lookup", as firmware-plan's has.
    The saved record does not.
    """
    with _build_errors():
        document, board_id, lookup = _project(manifest, board_id, parts)
        record = build_project(
            document.get("firmware"), board_id, work_folder, document.get("id"), arduino_cli
        )
    _echo_project(record.as_dict(), lookup)


@main.command("bus-scan-build")
@click.option("--board-id", required=True, help="Arduino board id: vendor:architecture:board")
@click.option("--work-folder", required=True, help="Folder every path in the plan is under")
@click.option("--arduino-cli", required=True, help="Full path of arduino-cli.exe")
def bus_scan_build(board_id, work_folder, arduino_cli):
    """
    Compile a board's bus scan test sketch, and print a record of the build as JSON.

    Runs arduino-cli with its downloads blocked. The core must already be
    installed in the plan's data folder. Replaces the last bus scan build in the
    work folder, whichever board that was for. Flashes nothing.
    """
    with _build_errors():
        record = build_bus_scan(board_id, work_folder, arduino_cli)
    click.echo(json.dumps(record.as_dict(), indent=2))


@main.command("flash-command")
@click.option("--board-id", required=True, help="Arduino board id: vendor:architecture:board")
@click.option("--port", required=True, help="Serial port, COM followed by a number")
@click.option("--binary-path", required=True, help="The plan's output_folder")
@click.option("--work-folder", required=True, help="The work folder the plan was made for")
@click.option("--project-id", help="bus-scan: the call for the bus scan test sketch")
@click.option(
    "--manifest",
    type=click.Path(exists=True, dir_okay=False),
    help="The call for a project's sketch: the project's manifest (OpenBuildCore schema "
    "version 1). Needs --bus-scan",
)
@click.option(
    "--bus-scan",
    type=click.Path(exists=True, dir_okay=False),
    help="The file bus-scan-check --save made when the project's bus scan passed",
)
def flash_command_lines(board_id, port, binary_path, work_folder, project_id, manifest, bus_scan):
    """
    Print the upload command for the last build, one quoted argument per line.

    Give --project-id bus-scan, or --manifest and --bus-scan. The project's
    scan must have passed, judged with the manifest as it is now.

    The last line is a build record's reference to the program. Prints neither
    when a file is missing, was changed or was added since the build, when this
    package's sketch was changed since, or when there is no build. Runs nothing.
    """
    if (project_id is None) == (manifest is None) or (manifest is None) != (bus_scan is None):
        raise click.UsageError(
            "Give --project-id bus-scan, or both --manifest and --bus-scan. "
            "bus-scan-check --save makes the file for --bus-scan."
        )
    target = (board_id, port, binary_path, work_folder)
    try:
        if manifest is None:
            arguments, reference = checked_flash_command(*target, project_id)
        else:
            files = [Path(path).read_bytes() for path in (manifest, bus_scan)]
            arguments, reference = checked_project_flash_command(*files, *target)
        lines = display_lines(arguments)
    except BuildPlanRefused as refused:
        raise click.ClickException(f"refused: {refused}")
    except OSError as error:
        raise click.ClickException(f"a file could not be read: {error}")
    for line in lines:
        click.echo(line)
    click.echo(f"build record reference: {json.dumps(reference)}")


class _Judgement(click.Command):
    """A command that ends with 1 to say "failed".

    click ends an interrupted command with 1 as well, which would read as that.
    """

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except KeyboardInterrupt:
            raise click.UsageError("interrupted")


def _read_capture(path, longest):
    """Read what a serial monitor captured, as bytes and as text."""
    # A character is at most four bytes in UTF-8 and UTF-16, so a file cut here is
    # still over the limit once decoded, and the check refuses it.
    try:
        with open(path, "rb") as stream:
            data = stream.read(4 * longest + 4)
    except OSError:
        raise click.UsageError(f"{path} cannot be read")
    encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    return data, data.decode(encoding, errors="replace")


@main.command("bus-scan-check", cls=_Judgement)
@click.argument("capture", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--manifest",
    required=True,
    type=click.Path(exists=True, dir_okay=False),
    help="The project's manifest (OpenBuildCore schema version 1)",
)
@click.option(
    "--preview",
    required=True,
    type=click.Path(exists=True, dir_okay=False),
    help="What OpenBuildCore's plan_build.py --json printed for that project",
)
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON")
@click.option(
    "--save",
    type=click.Path(),
    help="Keep the result, passed or failed, in this new .json file, for a build record",
)
def bus_scan_check(capture, manifest, preview, as_json, save):
    """
    Check a bus scan's serial output against the parts a project expects.

    CAPTURE: Path to the text the bus scan test sketch printed

    Ends with 0 when the check passes and 1 when it fails. Ends with 2 when it
    cannot be judged, when a file cannot be read, when the result cannot be
    saved, passed or failed, and when it is interrupted.
    """
    if save is not None:
        # Before the files are read and judged. save_result() checks again.
        try:
            check_new_file(save)
        except ResultNotSaved as refused:
            raise click.UsageError(f"--save: {refused}")
    contents, documents = [], []
    for path in (manifest, preview):
        try:
            # Bytes, so that json finds the encoding: Windows PowerShell's ">"
            # writes UTF-16.
            contents.append(Path(path).read_bytes())
            documents.append(json.loads(contents[-1]))
        except (ValueError, RecursionError):
            raise click.UsageError(f"{path} is not JSON")
        except OSError:
            raise click.UsageError(f"{path} cannot be read")
    data, text = _read_capture(capture, MAX_CAPTURE)
    try:
        result = check_bus_scan(text, *documents)
    except BusScanRefused as refused:
        raise click.UsageError(f"cannot be judged: {refused}")
    output, reference = result.as_dict(), None
    if save is not None:
        names = [Path(path).name for path in (capture, manifest, preview)]
        kept = result_bytes(result, *zip(names, [data, *contents]), version=__version__)
        try:
            reference = save_result(save, kept)
        except ResultNotSaved as refused:
            raise click.UsageError(f"--save: {refused}")
        output["reference"] = reference
    if as_json:
        click.echo(json.dumps(output, indent=2))
    else:
        for part in result.parts:
            where = "no answer" if part.answered is None else f"answered on 0x{part.answered:02X}"
            click.echo(f"{part.ref} {part.part_id}: {where}")
        for problem in result.problems:
            click.echo(f"problem: {problem}")
        for note in result.notes:
            click.echo(f"note: {note}")
        if reference is not None:
            click.echo(f"saved, build record reference: {json.dumps(reference)}")
        click.echo("passed" if result.passed else "failed")
    if not result.passed:
        raise SystemExit(1)


def _elf_sha256(path):
    """The SHA-256 of a build's ELF file, which is the name the program prints."""
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as stream:
            block = stream.read(1 << 20)
            if not block.startswith(b"\x7fELF"):
                raise click.UsageError(f"--elf: {path} is not an ELF file")
            while block:
                digest.update(block)
                block = stream.read(1 << 20)
    except OSError:
        raise click.UsageError(f"--elf: {path} cannot be read")
    return digest.hexdigest()


@main.command("readings-check", cls=_Judgement)
@click.argument("capture", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--elf",
    type=click.Path(exists=True, dir_okay=False),
    help="The ELF file of the build that should have printed the capture",
)
@click.option("--temperature", type=(float, float), metavar="LOW HIGH", help="Expected, in C")
@click.option("--humidity", type=(float, float), metavar="LOW HIGH", help="Expected, in %")
@click.option("--pressure", type=(float, float), metavar="LOW HIGH", help="Expected, in hPa")
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON")
def readings_check(capture, elf, temperature, humidity, pressure, as_json):
    """
    Check the readings a sensor sketch printed.

    CAPTURE: Path to the text the env-monitor-modules sketch printed

    Judges the last run in the capture: the lines of the last start that printed
    any. A reading at an end of what the sensor can report fails, whatever range you
    give. A range you give is checked as well, and both its ends are inside it.

    Ends with 0 when the check passes and 1 when it fails. Ends with 2 when it
    cannot be judged, when a file cannot be read, when the command is given wrongly,
    and when it is interrupted.
    """
    given = {"temperature": temperature, "humidity": humidity, "pressure": pressure}
    expected = {name: limits for name, limits in given.items() if limits is not None}
    build = None if elf is None else _elf_sha256(elf)
    _, text = _read_capture(capture, MAX_READINGS_CAPTURE)
    try:
        result = check_readings(text, expected, build)
    except ReadingsRefused as refused:
        raise click.UsageError(f"cannot be judged: {refused}")
    if as_json:
        click.echo(json.dumps(result.as_dict(), indent=2))
    else:
        if result.elf_sha256 is not None:
            click.echo(f"build: ELF SHA-256 {result.elf_sha256}")
            click.echo(
                f"{result.readings} readings over {result.seconds} seconds, "
                f"{result.failed} failed, {result.missing} missing"
            )
        for quantity in result.quantities:
            if quantity.lowest is not None:
                click.echo(
                    f"{quantity.name}: {quantity.lowest:.2f} to {quantity.highest:.2f} "
                    f"{quantity.unit}"
                )
        for problem in result.problems:
            click.echo(f"problem: {problem}")
        for note in result.notes:
            click.echo(f"note: {note}")
        click.echo("passed" if result.passed else "failed")
    if not result.passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
