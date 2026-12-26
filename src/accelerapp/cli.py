"""
Command-line interface for Accelerapp.
"""

import json
from contextlib import contextmanager
from pathlib import Path

import click

from . import __version__
from .core import AccelerappCore
from .firmware import bus_scan_result, readings_result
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
from .firmware.esptool_read import Esptool, ReadRefused
from .firmware.first_test import next_steps
from .firmware.flash_copy import CopyRefused, GiveUp, Job, flash_size_from
from .firmware.inputs import (
    InputRefused,
    look_up_board,
    read_capture,
    read_elf,
    read_json,
    read_program,
)
from .firmware.kept_result import ResultNotSaved, check_new_file, save_result
from .firmware.readings import MAX_CAPTURE as MAX_READINGS_CAPTURE
from .firmware.readings import MAX_HOURS, ReadingsRefused, check_readings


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
    try:
        document = read_json(manifest)
        if not isinstance(document, dict):
            raise InputRefused(f"{manifest} is not a project manifest")
        if parts is None:
            return document, board_id, None
        lookup = look_up_board(document, parts, board_id)
    except InputRefused as refused:
        raise click.ClickException(str(refused))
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

    docs/FIRST_TEST.md says what to try when the upload fails.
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


def _flash_copy_options(command):
    """The options that flash-copy and flash-copy-finish share."""
    options = (
        click.option(
            "--esptool",
            "program",
            required=True,
            help="Full path of the esptool program: a file named esptool or esptool.exe",
        ),
        click.option("--port", required=True, help="Serial port of the board"),
        click.option("--chip", required=True, help="Type of chip, for example esp32s3"),
        click.option(
            "--flash-size",
            required=True,
            help="Size of the flash: 16MB, a number of bytes, or 0x1000000",
        ),
        click.option(
            "--out",
            required=True,
            type=click.Path(exists=True, file_okay=False),
            help="Folder for the copy. It has to be there already",
        ),
    )
    for option in reversed(options):
        command = option(command)
    return command


def _to_stderr(line):
    click.echo(line, err=True)


@contextmanager
def _flash_copy_job(program, port, chip, flash_size, out):
    """The job of a flash-copy command. When it fails, its notes go to stderr first."""
    try:
        reader = Esptool(program, port, chip)
        job = Job(out, reader, flash_size_from(flash_size), say=_to_stderr)
        try:
            yield job
        except BaseException:
            for note in job.notes:
                click.echo(f"note: {note}", err=True)
            raise
    except (ReadRefused, CopyRefused) as refused:
        raise click.UsageError(f"refused: {refused}")
    except GiveUp as gave_up:
        raise click.ClickException(str(gave_up))
    except OSError as error:
        raise click.ClickException(f"a file could not be read, written or deleted: {error}")


@main.command("flash-copy")
@_flash_copy_options
def flash_copy_read(program, port, chip, flash_size, out):
    """
    Read the pieces of a board's flash that are still missing into --out.

    Starts esptool, with flash-id and read-flash only: nothing is written to
    the chip. Every run of esptool resets the board. esptool starts only when
    the environment variable XR_BOARD is set to the port.

    A read that stops is halved until one block is left, and that block is
    read in two parts. Run the command again to go on where a run ended;
    flash-copy-finish then checks the copy. See docs/FLASH_COPY.md.

    Ends with 0 when every piece is there, 1 when the run gave up or was
    interrupted, 2 when it was refused.
    """
    with _flash_copy_job(program, port, chip, flash_size, out) as job:
        read = job.copy()
        result = {"pieces_read": read, "pieces": len(job.addresses()), "notes": list(job.notes)}
    click.echo(json.dumps(result, indent=2))


@main.command("flash-copy-finish")
@_flash_copy_options
def flash_copy_finish(program, port, chip, flash_size, out):
    """
    Join the pieces, check the whole file against the chip, and name it.

    Starts esptool, with flash-id and verify-flash only: nothing is written to
    the chip. Every run of esptool resets the board. esptool starts only when
    the environment variable XR_BOARD is set to the port.

    The file gets its final name, flash-copy.bin, only when esptool says that
    the chip's own digest over the whole flash matches the file. A piece that
    differs is removed, so that flash-copy reads it again.

    Prints the report, which is also kept as flash-copy.report.json. Ends with
    0 when the copy is checked and named, 1 when the run gave up or was
    interrupted, 2 when it was refused.
    """
    with _flash_copy_job(program, port, chip, flash_size, out) as job:
        report = job.finish()
    click.echo(json.dumps(report, indent=2))


class _Judgement(click.Command):
    """A command that ends with 1 to say "failed".

    click ends an interrupted command with 1 as well, which would read as that.
    """

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except KeyboardInterrupt:
            raise click.UsageError("interrupted")


def _echo_quantities(quantities):
    for quantity in quantities:
        if quantity.lowest is not None:
            click.echo(
                f"{quantity.name}: {quantity.lowest:.2f} to {quantity.highest:.2f} "
                f"{quantity.unit}"
            )


def _echo_steps(to_try):
    """Print what to try for a check's problems, each step with the pages it rests on."""
    for entry in next_steps(to_try):
        only_if = f" only if {entry['only_if']}," if "only_if" in entry else ""
        for text in entry["for"]:
            click.echo(f"what to try,{only_if} for: {text}")
        for number, step in enumerate(entry["steps"], 1):
            click.echo(f"  {number}. {step['try']}")
            for source in step["sources"]:
                click.echo(f"     {source}")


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

    For a problem it also prints what to try, the first step first
    (docs/FIRST_TEST.md).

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
    try:
        data, text = read_capture(capture, MAX_CAPTURE)
    except InputRefused as refused:
        raise click.UsageError(str(refused))
    try:
        result = check_bus_scan(text, *documents)
    except BusScanRefused as refused:
        raise click.UsageError(f"cannot be judged: {refused}")
    output, reference = result.as_dict(), None
    if save is not None:
        names = [Path(path).name for path in (capture, manifest, preview)]
        judged = zip(names, [data, *contents])
        kept = bus_scan_result.result_bytes(result, *judged, version=__version__)
        try:
            reference = save_result(save, kept)
        except ResultNotSaved as refused:
            raise click.UsageError(f"--save: {refused}")
        output["reference"] = reference
    if as_json:
        output["next_steps"] = next_steps(result.to_try)
        click.echo(json.dumps(output, indent=2))
    else:
        for part in result.parts:
            where = "no answer" if part.answered is None else f"answered on 0x{part.answered:02X}"
            click.echo(f"{part.ref} {part.part_id}: {where}")
        for problem in result.problems:
            click.echo(f"problem: {problem}")
        for note in result.notes:
            click.echo(f"note: {note}")
        _echo_steps(result.to_try)
        if reference is not None:
            click.echo(f"saved, build record reference: {json.dumps(reference)}")
        click.echo("passed" if result.passed else "failed")
    if not result.passed:
        raise SystemExit(1)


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
@click.option(
    "--hours",
    type=click.IntRange(1, MAX_HOURS),
    help="Also judge the board's own count: it has to have run this long since its start, "
    "with every try giving a reading",
)
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON")
@click.option(
    "--save",
    type=click.Path(),
    help="Keep the result, passed or failed, in this new .json file, for a build record. "
    "Needs --elf, with the build's .bin file beside it",
)
def readings_check(capture, elf, temperature, humidity, pressure, hours, as_json, save):
    """
    Check the readings a sensor sketch printed.

    CAPTURE: Path to the text the env-monitor-modules sketch printed

    For a problem it also prints what to try, the first step first
    (docs/FIRST_TEST.md).

    Judges the last run in the capture: the lines of the last start that printed
    any. A reading at an end of what the sensor can report fails, whatever range you
    give. A range you give is checked as well, and both its ends are inside it.

    With --hours it also judges what the board counted since its start, so nobody has
    to watch it: let it run that long, then capture about a minute. One try without a
    reading since the start fails it.

    Ends with 0 when the check passes and 1 when it fails. Ends with 2 when it
    cannot be judged, when a file cannot be read, when the result cannot be saved,
    passed or failed, when the command is given wrongly, and when it is interrupted.
    """
    if save is not None:
        if elf is None:
            raise click.UsageError("--save: needs --elf: a kept result names the build")
        # Before the files are read and judged. save_result() checks again.
        try:
            check_new_file(save)
        except ResultNotSaved as refused:
            raise click.UsageError(f"--save: {refused}")
    given = {"temperature": temperature, "humidity": humidity, "pressure": pressure}
    expected = {name: limits for name, limits in given.items() if limits is not None}
    try:
        built = None if elf is None else read_elf(elf)
        program = None if save is None else read_program(elf, built["sha256"])
    except InputRefused as refused:
        raise click.UsageError(f"--elf: {refused}")
    try:
        data, text = read_capture(capture, MAX_READINGS_CAPTURE)
    except InputRefused as refused:
        raise click.UsageError(str(refused))
    try:
        result = check_readings(text, expected, built and built["sha256"], hours)
    except ReadingsRefused as refused:
        raise click.UsageError(f"cannot be judged: {refused}")
    output, reference = result.as_dict(), None
    if save is not None:
        judged = ((Path(capture).name, data), built, program)
        kept = readings_result.result_bytes(result, *judged, version=__version__)
        try:
            reference = save_result(save, kept)
        except ResultNotSaved as refused:
            raise click.UsageError(f"--save: {refused}")
        output["reference"] = reference
    if as_json:
        output["next_steps"] = next_steps(result.to_try)
        click.echo(json.dumps(output, indent=2))
    else:
        if result.elf_sha256 is not None:
            click.echo(f"build: ELF SHA-256 {result.elf_sha256}")
            click.echo(
                f"{result.readings} readings over {result.seconds} seconds, "
                f"{result.failed} failed, {result.missing} missing"
            )
        _echo_quantities(result.quantities)
        if result.since_start is not None:
            counted = result.since_start
            click.echo(
                f"since the board's start: {counted.tries} tries over {counted.seconds} seconds, "
                f"{counted.failed} failed, at most {counted.longest_pause} seconds between two"
            )
            _echo_quantities(counted.quantities)
        for problem in result.problems:
            click.echo(f"problem: {problem}")
        for note in result.notes:
            click.echo(f"note: {note}")
        _echo_steps(result.to_try)
        if reference is not None:
            click.echo(f"saved, build record reference: {json.dumps(reference)}")
        click.echo("passed" if result.passed else "failed")
    if not result.passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
