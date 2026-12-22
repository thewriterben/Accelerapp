# Firmware build plan

`accelerapp.firmware.build_plan` plans an `arduino-cli` build and never runs one.
It is the first slice of the studio's firmware build tool (OBC Master,
`docs/electronics-design-studio/PLAN.md`, section 13 and row A7).

It opens no file, starts no program and uses no network. Text goes in, data
comes out. `accelerapp.firmware.board_lookup`, which finds a project's Arduino
board id, is the same. The `firmware-plan` command reads the files for both. On
2026-12-21 a script outside this package followed `build_plan`'s plans for one
sketch and two boards, with `arduino-cli` 1.4.1 and the ESP32 core 4.0.0, and
both compiled (see "What has been tried"). No other core, no library and no
upload has been tried. What this document says about `arduino-cli` and does not
mark as tried comes from the 1.4 manual (see "Sources").

## What it gives

| Call | Returns |
|---|---|
| `plan_build(firmware, board_id, work_folder, project_id)` | A `BuildPlan`: the text of an `arduino-cli` configuration file and where to write it, the compile call as a list of arguments, the environment to run it in, the folders for the source, for its copy and for the binaries, the package index address if one is known, and the core and each library the build needs, by version |
| `plan_bus_scan(board_id, work_folder)` | The same, for the bus scan test sketch this package carries (`BUS_SCAN.md`) |
| `flash_command(board_id, port, binary_path, work_folder, project_id)` | The upload call as a list of arguments, for display. Nothing executes it |
| `board_of(manifest)` | The board the manifest's firmware is for: its line of the bill of materials and that line's part. In `board_lookup` |
| `look_up_board_id(manifest, record, board_id)` | A `BoardLookup`: the board id to build for, whether the record or the caller chose it, the name and core version the record gives, and notes to read before relying on it (decision 3). In `board_lookup` |
| `display_lines(arguments)` | The same list, one argument per line, each in single quotes |

`firmware-plan` and `bus-scan-plan` print a plan as JSON. `flash-command` prints
the upload call:

```
accelerapp firmware-plan MANIFEST --parts FOLDER --work-folder FOLDER
accelerapp firmware-plan MANIFEST --parts FOLDER --board-id ID --work-folder FOLDER
accelerapp firmware-plan MANIFEST --board-id ID --work-folder FOLDER
accelerapp bus-scan-plan --board-id ID --work-folder FOLDER
accelerapp flash-command --board-id ID --port COMn --binary-path FOLDER --work-folder FOLDER --project-id ID
```

`--parts` is an OpenPartsCore folder. With it, the command looks the board id up
in the board's record, `data/boards/<board>.json`, and the output has one more
key, `board_lookup`. Without it, `--board-id` is needed and no record is read.

`firmware-plan` uses the manifest's `firmware` block and its `id`, and with
`--parts` its bill of materials (`bom`) too. The manifest's `name` is display
text and is not used.

No project manifest in OpenBuildCore has a firmware block, as read on 2026-12-21
(eleven files): `firmware` is `null` in three, `data/projects/env-monitor-modules.json`
among them, and the other eight leave it out. For all of them the answer is a
refusal: "the manifest has no firmware block".

## Where things go

Every path in a plan is under the work folder.

| Path | What it is |
|---|---|
| `<work>\downloads` | `directories.downloads`: the archives `arduino-cli` fetches. One folder for every project, so a later build can find them with the network off |
| `<work>\projects\<id>\arduino-cli.yaml` | The configuration file. Every call passes it with `--config-file` |
| `<work>\projects\<id>\data` | `directories.data`: installed cores and tools, for this project only |
| `<work>\projects\<id>\user` | `directories.user`: installed libraries, for this project only |
| `<work>\projects\<id>\cache` | `build_cache.path` |
| `<work>\projects\<id>\build` | `--build-path` |
| `<work>\projects\<id>\out` | `--output-dir`, and the upload call's `--input-dir` |
| `<work>\projects\<id>\source\<sketch>` | Where the pinned source is to be put. This module does not put it there, and no call names it (decision 11) |
| `<work>\projects\<id>\copy\<sketch>` | A fresh copy of `source`, made before each compile. This is what the compile call names |
| `<work>\projects\<id>\home` | `USERPROFILE` and `HOME`, with `LOCALAPPDATA` and `APPDATA` inside it (decision 12) |
| `<work>\projects\<id>\tmp` | `TEMP`, `TMP` and `TMPDIR` |

`bus-scan` is the id the bus scan sketch's folders use. A project of that id is
refused.

## What is refused

Each refusal is a `BuildPlanRefused` whose `field` names the input.

| Input | Accepted | The rule is from |
|---|---|---|
| Work folder | A drive letter, a colon, and one to twelve folder names separated by single backslashes; each name up to 64 of letters, digits, dot, underscore and hyphen, starting with a letter or digit and not ending in a dot; no space (decision 14); 120 characters in all; no Windows device name; and the drive rule below | This module |
| Port | `COM1` to `COM999`, ASCII digits, no leading zero | The studio plan's `^COM\d+$`, made stricter (decision 7) |
| Board id | `vendor:architecture:board`, the first two parts as `$defs/core`, the third up to 64 of letters, digits, underscore, hyphen and dot. A fourth part (board options) is refused. In `plan_build` its first two parts must be the manifest's core | `$defs/core` for two parts; this module for the third |
| Board, for the lookup | `firmware.board` is on exactly one line of the bill of materials, and that line's part is `boards/` and a name of 1 to 64 lower-case letters, digits, dot, underscore and hyphen that starts with a letter or digit and is no Windows device name | `$defs/ref`, `$defs/part_id`; this module for the device names |
| Board record, for the lookup | The record of that part. If it has an `arduino` block: a core version, and at least one board id, each in the form above and listed once, with a printable name of up to 200 characters and, when there are several ids, a printable text that tells it apart. At least one id is of the manifest's core | OpenPartsCore's `schema/part.schema.json`; this module for "printable" and the last sentence |
| Board id, for the lookup | One the record lists, or any when it lists none. It may be left out when the record lists exactly one | Decision 3 |
| Project id | 1 to 64 lower-case letters, digits and hyphens; not `bus-scan` in `plan_build` | `$defs/id`; this module for `bus-scan` |
| Sketch | A relative path of up to eight names, ending in a folder name or a `.ino` file, 255 characters | `$defs/path` and `firmware.sketch` |
| Core | `name` as `vendor:architecture`, `version` two to four numbers | `$defs/core`, `$defs/version` |
| Library | `name` 1 to 64 of letters, digits, space, dot, underscore and hyphen; `version` two to four numbers; no name twice | `$defs/library_name`, `$defs/version` |
| Binary path | Exactly the plan's output folder for that work folder and project | This module (decision 6) |
| Firmware block | An object with only the nine keys `$defs/firmware` allows, `framework` `arduino` | `$defs/firmware` |

A version that is missing, `null`, `latest`, a range or one number is "not pinned".

After those checks every finished command passes one more: each argument holds
only letters, digits, colon, backslash, dot, underscore and hyphen, and an
argument that begins with a hyphen must be one of that command's four fixed
options. `--additional-urls` and `--build-property` are not among them, and
neither is any other option.

The `$defs` patterns are restated in the module, not read from OpenBuildCore.
They can drift from the schema; a change to those `$defs` needs the same change
here.

## The drive rule

The work folder's drive letter is checked by `_drive_refusal(letter)`.

**Only drive A is accepted** (Benji's choice, 2026-12-16). Upper and lower
case are the same letter.

Drive C is read-only for this project (OBC Master, D5), and the studio plan
puts the build's folders "on drive A". The other rule considered was to refuse
only drive C. It was not chosen because it accepts every letter nobody thought
of: a USB stick, a network share, or a letter that `subst` points back at
drive C. With an allow-list such a letter is refused until someone adds it. The
cost is that moving the work folder to another drive is a one-line change to
`_drive_refusal`, with its tests.

A check on text cannot see a link. A folder on drive A that is a junction to
drive C, or a `subst` drive, passes this rule. The slice that writes files must
resolve the real path of the work folder and check it again.

## Decisions

Each is cheap to change while no build tool depends on it.

1. **A plan is data, and this module runs nothing.** The task for this slice.
   A test reads the module's imports and fails if it gains one that could start
   a program or open a file.

2. **Compile by board id with a configuration file per project, not by a build
   profile in the sketch.** The manual says a profile's core and libraries are
   "automatically downloaded and installed on the fly in an isolated directory
   inside the data folder". That would put a download inside the compile call
   and a generated file inside the pinned source. Here the compile call
   downloads nothing by design, and installing is a separate, later step that
   can record each archive's hash. The cost: the compile call does not itself
   hold the versions. The slice that runs the build must check that what is
   installed is what the plan pins, before it compiles. To reverse: generate a
   `sketch.yaml` from `BuildPlan.pins` and pass `--profile`.

3. **The board id comes from OpenPartsCore's record of the board, or from the
   caller.** The studio plan says "a board id from the registry". The manifest's
   `firmware.board` is a line of the bill of materials (`U1`), not an Arduino
   board id. That line's part has a record in OpenPartsCore, and since its
   ADR-0011 a board's record may list the ids an Arduino core gives that board.
   Nineteen of its 71 board records do, all from the ESP32 core 4.0.0. A record
   that lists none means only that no id is known.

   Benji chose these on 2026-12-21:

   - **Several ids and none given: refused, and each is named with what tells it
     apart.** Two versions of one board can have different ids, and no record
     says which one is on the bench. There is no default.
   - **An id the record does not list: refused, and the listed ones are named.**
     To use one anyway, leave `--parts` out. The id is then checked only for its
     shape and for belonging to the manifest's core.
   - **The record's ids are from another core version than the manifest pins:
     used, and `board_lookup.notes` says so.** Nothing here checks that the
     pinned version has the id.

   When the record lists no id, the caller's is used and a note says that it was
   not checked against the record. `plan_build` itself still takes the id as an
   input and does not know where it came from.

4. **A package index address only from a fixed table in code.** The table has
   one entry, the address Espressif's documentation gives for `esp32:esp32`. It
   goes in `board_manager.additional_urls`, and no command carries
   `--additional-urls`. For any other core that list is empty and the plan's
   `index_address` is `None`, so a core that is not in `arduino-cli`'s default
   index cannot be installed from this configuration. `TODO(source)`: the index
   of each other core a manifest may name. It is not taken from a manifest.

5. **The program is the name `arduino-cli`, not a path.** Which file that is on
   a machine is for the slice that runs it (OD-10's open half: the copy inside
   Arduino IDE on drive C by full path, or a pinned copy on drive A).

6. **The flash command names the output folder, not a file.** The studio plan
   says "a file path the build tool itself wrote". The names of the files
   `arduino-cli` leaves in `--output-dir` are chosen by it and by the core, and
   the manual read does not state them. This slice wrote nothing, so the only
   path it can truthfully call its own is the folder it named. `binary_path`
   must equal that folder, character for character, and the upload call passes
   it as `--input-dir`. When a later slice has run a build and listed that
   folder, it can accept one file in it and pass `--input-file`. The trial's
   builds left six files there; that is one sketch and one core, not a rule.

7. **The port rule is stricter than `^COM\d+$`.** In Python, `re.match` with
   that pattern accepts `COM3` followed by a newline, and `\d` accepts digits
   that are not ASCII. The rule here is the whole string, `COM`, then 1 to 999
   with no leading zero.

8. **A last check on every finished command.** The checks on each input are
   the rule; the last check is there so that a mistake in one of them cannot
   put an option or a shell character into a command.

9. **The build cache and the build path are set, as well as the three
   folders.** The manual gives `build_cache.path` a default under the user's
   `AppData\Local`, and says of `--build-path`: "If omitted, a directory will be
   created in the default temporary path of your OS". Both are on drive C. In
   the trial, with `--build-path` given, `cache` was never created.
   `directories.builtin.libraries` is not set: the manual read gives no default
   for it, and its effect is not known.

10. **Commands, not a server.** The studio plan recommends an MCP server in
    Accelerapp (OD-17, undecided). Accelerapp has no MCP server and no MCP
    dependency; it has this `click` command line and an HTTP module. The
    functions are the tool; the commands make them reachable today. A server
    tool is one small wrapper around the same functions once OD-17 is
    decided and its dependency is allowed.

11. **A copy of the source is compiled, not the source.** The ESP32 core 4.0.0
    writes into the folder it compiles: its `platform.txt` copies the finished
    files to `<sketch>\build\<vendor.architecture.board>`
    (`recipe.hooks.savehex.postsavehex`). Compiled in place, the pinned source
    would no longer be only what was pinned.

12. **The plan states the environment.** `TEMP` and `TMP` are not enough. In the
    trial `arduino-cli` wrote `Arduino15\inventory.yaml` and the PowerShell the
    core starts wrote a profile file, both under `LOCALAPPDATA`. The plan's
    `environment` lists what to set, and `remove_prefix` says which variables to
    take out first, in upper or lower case: `arduino-cli` reads its settings from
    `ARDUINO_*`, and Windows does not tell the cases apart.

13. **Every build is dated 1 January 2020, 00:00 UTC** (Benji's choice,
    2026-12-21). `SOURCE_DATE_EPOCH` is always `1577836800`. The core compiles
    `__TIME__` into every program (`cores/esp32/chip-debug-report.cpp`), so
    without this repeat builds of the same source gave different program files.
    The date is not a real one.
    **A sketch that sets a clock from its build time, as with `__DATE__` and
    `__TIME__`, would set it to 2020.** Such a sketch must get the time another
    way.

14. **No space in the work folder.** With the ESP32 core 4.0.0 on Windows, one
    board's build failed at the link step under a folder named `plan check`: "is
    not recognized as an internal or external command". The same build in
    `plan-check` passed. The likely cause is how the core starts its
    `tools\configure_link_libs.cmd`; that was not proved. The rule holds for
    every core, because the work folder is a free choice and one rule is easier
    to keep than one for each core.

## What has been tried

On 2026-12-21, on this project's Windows PC, for the bus scan sketch and the two
board ids in `BUS_SCAN.md`:

- The core and its tools came to 25 archives, 2,414,008,439 bytes. Each matched
  the SHA-256 in its package index. One installed core takes 7.7 GB.
- `accelerapp bus-scan-plan` was followed as printed: its configuration file, its
  environment and its compile call. Both boards compiled. `arduino-cli`'s
  downloads were blocked by a proxy setting added to the configuration file, so
  the package index files were copied into `data` and the core was installed from
  archives already in `downloads`, both from an earlier trial.
- Each board was compiled twice from a fresh copy in the same folder. All six
  files in `out` were the same both times, and `source` did not change. An
  earlier trial in two different folders gave the same bootloader and partitions
  files and four different others, so compare builds only within one folder.
- Files on drive C were compared by path, size and time before and after two of
  these compiles. 52 had changed, none named for Arduino, the core or this build;
  other programs were running. The earlier trial's installs and compiles gave the
  same answer; it compiled `source` itself and used another build date. The
  comparison covered the user's folder (two private folders left out),
  `C:\Users\Public`, `C:\ProgramData` and `C:\Windows\Temp`; 4,795 entries
  there could not be read.

## What a real build still needs

This is for a project's own firmware. The bus scan sketch needs only
`arduino-cli` (item 2) and, from item 3, the core with its index and tools: it
has no manifest and no library, its two board ids are in `BUS_SCAN.md`, and its
source is in this repository.

1. **A manifest with a firmware block.** None has one, so no core, library or
   version is named anywhere, and no file to download can be listed yet.
2. **`arduino-cli` itself** (decision 5). Version 1.4.1 is on this PC only
   inside Arduino IDE 2.3.8, on drive C, and that copy is what the trial ran. A
   pinned copy on drive A would be a
   download: `arduino-cli_1.4.1_Windows_64bit.zip`, 18,205,042 bytes, from
   `https://github.com/arduino/arduino-cli/releases/tag/v1.4.1`, SHA-256
   `44f506a29d134cb294898d5f729aea85e5498f5d81ff5fc63c549087c45a20a3` (as
   GitHub's release listing gave them on 2026-12-16; the file was not fetched).
3. **The package index, the core's archive, its tools and each library's
   archive.** Their names, sources and sizes follow from the manifest's pins
   and the index, and none can be stated before item 1.
4. **The board id**, when the board's record lists none or several, and the index
   address if the core is not `esp32:esp32` (decisions 3 and 4). Of the eleven
   projects, only `env-monitor-modules` has a board whose record lists ids, and
   it lists two.
5. **The pinned source**, fetched and checked against `firmware.source.sha256`,
   put under `source`.

## For the slice that runs the build

- Apply `BuildPlan.environment` to every call, the install included, after
  removing every `ARDUINO_*` variable. The manual lists `ARDUINO_CONFIG_FILE` and
  `ARDUINO_DIRECTORIES_DATA` among the ways the configuration is found; one of
  them set on the machine could move a folder back to drive C. Create the folders
  the environment names first.
- Before each compile, empty `copy`, `build` and `out`, then copy `source` to
  `copy`. A project has one set of these folders, so two boards share them and
  must not be built at the same time.
- The ESP32 core starts `cmd` and PowerShell during a build. A list of arguments
  protects the `arduino-cli` call, not what the core does with the paths in it.
- To show that a build fetches nothing, set `network.proxy` in the configuration
  file. `arduino-cli` 1.4.1 ignored the `HTTP_PROXY` and `HTTPS_PROXY` variables.
  This blocks `arduino-cli` only, not the programs it starts.
- Resolve the work folder's real path and apply the drive rule again.
- After installing, compare what is installed with `BuildPlan.pins` and refuse
  to compile on any difference. Installing a library can bring in other
  libraries it depends on; those are not in the manifest and are not pinned.
- Record the hash of every archive in `downloads`, and of every file in `out`.
- Check that no file under drive C changed during the build (row A7).
- A long work folder, project id and sketch together can pass the 260
  characters some Windows programs accept. The lengths here do not prevent it.

## Sources

- `espressif/arduino-esp32` at tag `4.0.0`, read on 2026-12-21:
  `docs/en/installing.rst` (the index address) and, as installed,
  `platform.txt` and `cores/esp32/chip-debug-report.cpp`.
- `arduino-cli` 1.4 manual, read on 2026-12-16: the configuration keys and
  their defaults, and the `compile` and `upload` commands, under
  `https://arduino.github.io/arduino-cli/1.4/`.
- OpenBuildCore `schema/project.v1.schema.json` and `data/projects/*.json`, at
  its main on 2026-12-16, and again on 2026-12-21 (`ddf32fb3`).
- OpenPartsCore `schema/part.schema.json`, `data/boards/*.json` and ADR-0011 in
  its `DECISIONS.md`, at its main on 2026-12-21 (`46ad237e`).
- OBC Master `docs/electronics-design-studio/PLAN.md`, section 13, row A7,
  OD-10 and OD-17, at `a6fcb03`.
