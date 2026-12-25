# Firmware build plan

`accelerapp.firmware.build_plan` plans an `arduino-cli` build and never runs one.
`accelerapp.firmware.build_run` runs such a plan for a sketch this package
carries: a board's bus scan test sketch, or the one a project's manifest names (see
"Running a build"). They are the first slices of the studio's firmware build
tool (OBC Master, `docs/electronics-design-studio/PLAN.md`, section 13 and row
A7).

`build_plan` opens no file, starts no program and uses no network. Text goes in, data
comes out. `accelerapp.firmware.board_lookup`, which finds a project's Arduino
board id, is the same. The `firmware-plan` command reads the files for both.

Three sketches have been compiled, with `arduino-cli` 1.4.1 and the ESP32 core 4.0.0
(see "What has been tried"): two for both board ids of the Adafruit QT Py ESP32-S3,
and one for the XIAO Robot Board's. No other core, no installed library and no upload
has been tried. What this document says about `arduino-cli` and does not mark as tried
comes from the 1.4 manual or the 1.4.1 source (see "Sources").

## What it gives

| Call | Returns |
|---|---|
| `plan_build(firmware, board_id, work_folder, project_id)` | A `BuildPlan`: the text of an `arduino-cli` configuration file and where to write it, the compile call as a list of arguments, the environment to run it in, the folders for the source, for its copy and for the binaries, the package index address if one is known, and the core and each library the build needs, by version |
| `plan_bus_scan(board_id, work_folder)` | The same, for the bus scan test sketch this package carries for that board id (`BUS_SCAN.md`) |
| `flash_command(board_id, port, binary_path, work_folder, project_id)` | The upload call as a list of arguments, for display. It checks the text and reads no file. Nothing executes it |
| `board_of(manifest)` | The board the manifest's firmware is for: its line of the bill of materials and that line's part. In `board_lookup` |
| `look_up_board_id(manifest, record, board_id)` | A `BoardLookup`: the board id to build for, whether the record or the caller chose it, the name and core version the record gives, and notes to read before relying on it (decision 3). In `board_lookup` |
| `display_lines(arguments)` | The same list, one argument per line, each in single quotes |
| `build_bus_scan(board_id, work_folder, program)` | A `BuildRecord`: what was run, with what, and the size and SHA-256 of every file it made. In `build_run` |
| `build_project(firmware, board_id, work_folder, project_id, program)` | The same, for a project whose manifest names a sketch this package carries (decision 15). In `build_run`. This and `build_bus_scan` are the only calls here that start a program |
| `checked_flash_command(board_id, port, binary_path, work_folder, project_id)` | For the bus scan test sketch: what `flash_command` returns, and a reference to the program for Oh-Ben-Claw's build record. It refuses when the files are not the ones `build_bus_scan` recorded (see "The upload call"). In `build_run` |
| `checked_project_flash_command(manifest, bus_scan, board_id, port, binary_path, work_folder)` | The same for the sketch `build_project` built, from the bytes of the project's manifest and of the file that `bus-scan-check --save` wrote. It also refuses without a passed bus scan (decision 20). In `build_run` |

`firmware-plan` and `bus-scan-plan` print a plan as JSON. `firmware-build` and
`bus-scan-build` run a build and print its record as JSON. `flash-command` compares
the files with the record of the last build and prints the upload call:

```
accelerapp firmware-plan MANIFEST --parts FOLDER --work-folder FOLDER
accelerapp firmware-plan MANIFEST --parts FOLDER --board-id ID --work-folder FOLDER
accelerapp firmware-plan MANIFEST --board-id ID --work-folder FOLDER
accelerapp firmware-build MANIFEST --parts FOLDER --board-id ID --work-folder FOLDER --arduino-cli PATH
accelerapp bus-scan-plan --board-id ID --work-folder FOLDER
accelerapp bus-scan-build --board-id ID --work-folder FOLDER --arduino-cli PATH
accelerapp flash-command --board-id ID --port COMn --binary-path FOLDER --work-folder FOLDER --project-id bus-scan
accelerapp flash-command --board-id ID --port COMn --binary-path FOLDER --work-folder FOLDER --manifest MANIFEST --bus-scan FILE
```

`--parts` is an OpenPartsCore folder. With it, the command looks the board id up
in the board's record, `data/boards/<board>.json`, and the output has one more
key, `board_lookup`. Without it, `--board-id` is needed and no record is read.
`firmware-build` takes the two in the same three ways as `firmware-plan`; the
record it saves does not have `board_lookup`.

Both use the manifest's `firmware` block and its `id`, and with
`--parts` its bill of materials (`bom`) too. The manifest's `name` is display
text and is not used.

Of the eleven project manifests in OpenBuildCore, as read on 2026-12-22, one has a
firmware block: `data/projects/env-monitor-modules.json`. In two `firmware` is
`null`, and the other eight leave it out. For those ten the answer is a refusal:
"the manifest has no firmware block".

An assistant can use all five commands through `accelerapp.firmware.mcp_server`
(`FIRMWARE_MCP_SERVER.md`), whose tools take ids and names instead of paths.

## Where things go

Every path in a plan is under the work folder.

| Path | What it is |
|---|---|
| `<work>\downloads` | `directories.downloads`: the archives `arduino-cli` fetches. One folder for every project, so a later build can find them with the network off |
| `<work>\core\<core>-<version>` | `directories.data`: one version of one core, with its tools. One folder for every project that pins it (decision 19). For `esp32:esp32` 4.0.0 it is `core\esp32-esp32-4.0.0` |
| `<work>\projects\<id>\arduino-cli.yaml` | The configuration file. Every call passes it with `--config-file` |
| `<work>\projects\<id>\user` | `directories.user`: installed libraries, for this project only |
| `<work>\projects\<id>\cache` | `build_cache.path` |
| `<work>\projects\<id>\build` | `--build-path` |
| `<work>\projects\<id>\out` | `--output-dir`, and the upload call's `--input-dir` |
| `<work>\projects\<id>\source\<sketch>` | Where the pinned source is to be put. The planner does not put it there, and no call names it (decision 11) |
| `<work>\projects\<id>\copy\<sketch>` | A fresh copy of `source`, made before each compile. This is what the compile call names |
| `<work>\projects\<id>\home` | `USERPROFILE` and `HOME`, with `LOCALAPPDATA` and `APPDATA` inside it (decision 12) |
| `<work>\projects\<id>\tmp` | `TEMP`, `TMP` and `TMPDIR` |
| `<work>\projects\<id>\build-record.json` | The last build's record, if that build finished. Written by `build_run`, as are the next two |
| `<work>\projects\<id>\compile.log` | What the last compile printed |
| `<work>\projects\<id>\building` | An empty folder that is there while a build runs |

`bus-scan` is the id the bus scan sketches' folders use. A project of that id is
refused.

## What is refused

Each refusal is a `BuildPlanRefused` whose `field` names the input.

| Input | Accepted | The rule is from |
|---|---|---|
| Work folder | A drive letter, a colon, and one to twelve folder names separated by single backslashes; each name up to 64 of letters, digits, dot, underscore and hyphen, starting with a letter or digit and not ending in a dot; no space (decision 14); 120 characters in all; no name that is a Windows device name, or begins with one and a dot; and the drive rule below | This module |
| Port | `COM1` to `COM999`, ASCII digits, no leading zero | The studio plan's `^COM\d+$`, made stricter (decision 7) |
| Board id | `vendor:architecture:board`, the first two parts as `$defs/core`, the third up to 64 of letters, digits, underscore, hyphen and dot. A fourth part (board options) is refused. In `plan_build` its first two parts must be the manifest's core | `$defs/core` for two parts; this module for the third |
| Board, for the lookup | `firmware.board` is on exactly one line of the bill of materials, and that line's part is `boards/` and a name of 1 to 64 lower-case letters, digits, dot, underscore and hyphen that starts with a letter or digit and neither is a Windows device name nor begins with one and a dot | `$defs/ref`, `$defs/part_id`; this module for the device names |
| Board record, for the lookup | The record of that part. If it has an `arduino` block: a core version, and at least one board id, each in the form above and listed once, with a printable name of up to 200 characters and, when there are several ids, a printable text that tells it apart. At least one id is of the manifest's core | OpenPartsCore's `schema/part.schema.json`; this module for "printable" and the last sentence |
| Board id, for the lookup | One the record lists, or any when it lists none. It may be left out when the record lists exactly one | Decision 3 |
| Project id | 1 to 64 lower-case letters, digits and hyphens; not `bus-scan` in `plan_build`, and only `bus-scan` in `checked_flash_command` | `$defs/id`; this module for `bus-scan` |
| Sketch | A relative path of up to eight names, ending in a folder name or a `.ino` file, 255 characters | `$defs/path` and `firmware.sketch` |
| Core | `name` as `vendor:architecture`, `version` two to four numbers | `$defs/core`, `$defs/version` |
| Library | `name` 1 to 64 of letters, digits, space, dot, underscore and hyphen; `version` two to four numbers; no name twice | `$defs/library_name`, `$defs/version` |
| Binary path | Exactly the plan's output folder for that work folder and project | This module (decision 6) |
| Firmware block | An object with only the nine keys `$defs/firmware` allows, `framework` `arduino` | `$defs/firmware` |

A version that is missing, `null`, `latest`, a range or one number is "not pinned".

These are the plan's rules. `build_project` refuses more (decision 15), and so does
`flash-command` (see "The upload call").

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
drive C, or a `subst` drive, passes this rule. `build_run` refuses both: see
"Running a build".

## Decisions

Decisions 1 to 14 and 19 are the planner's. 15 to 18 are `build_run`'s.

1. **A plan is data, and `build_plan` runs nothing.** The task for that slice.
   A test reads the module's imports and fails if it gains one that could start
   a program or open a file.

2. **Compile by board id with a configuration file per project, not by a build
   profile in the sketch.** The manual says a profile's core and libraries are
   "automatically downloaded and installed on the fly in an isolated directory
   inside the data folder". That would put a download inside the compile call
   and a generated file inside the pinned source. Here the compile call
   downloads nothing by design, and installing is a separate, later step that
   can record each archive's hash. The cost: the compile call does not itself
   hold the versions, so `build_run` checks that what is installed is what the
   plan pins before it compiles. To reverse: generate a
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

   The XIAO Robot Board's record lists none, because the core has no entry for that
   board. It names the module the board carries in `controller`, and the module's
   record has the id. The lookup does not read `controller`, so for that board it is
   as the paragraph above says.

4. **A package index address only from a fixed table in code.** The table has
   one entry, the address Espressif's documentation gives for `esp32:esp32`. It
   goes in `board_manager.additional_urls`, and no command carries
   `--additional-urls`. For any other core that list is empty and the plan's
   `index_address` is `None`, so a core that is not in `arduino-cli`'s default
   index cannot be installed from this configuration. `TODO(source)`: the index
   of each other core a manifest may name. It is not taken from a manifest.

5. **The program is the name `arduino-cli`, not a path.** Which file that is on
   a machine is for the caller of `build_run` to say. OD-10's half about that is
   still open: the copy inside Arduino IDE on drive C by full path, or a pinned
   copy on drive A. Either can be given.

6. **The flash command names the output folder, not a file.** The studio plan
   says "a file path the build tool itself wrote". The names of the files
   `arduino-cli` leaves in `--output-dir` are chosen by it and by the core, and
   the manual read does not state them. The planner writes nothing, so the only
   path it can truthfully call its own is the folder it named. `binary_path`
   must equal that folder, character for character, and the upload call passes
   it as `--input-dir`. `arduino-cli` then finds the program by the names in
   that folder, so `checked_flash_command` refuses it when anything in it is not
   from the build. `--input-file` could name the program alone, but an upload
   with the ESP32 core sends three files of that folder. One name is relied on,
   `<sketch>.ino.bin`: a compile that does not leave it is a failure. The builds
   so far left six files there; that is three sketches and one core, not a rule.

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

10. **Functions first, then commands, then a server.** The functions are the tool.
    The `click` commands made them reachable before it was decided whether
    Accelerapp gets an MCP server (OD-17 in the studio plan; Benji chose one on
    2026-12-22). Each of the server's tools is a small wrapper around the same
    functions (`FIRMWARE_MCP_SERVER.md`). The two that build came last, after Benji
    chose on 2026-12-23 that a person is asked before every build.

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

15. **Only a sketch this package carries can be built** (Benji's choice,
    2026-12-22). `firmware.sketch` is the name of a folder in
    `src/accelerapp/firmware/project_sketches`, and `firmware.source` is `null`.
    One is there: `env_monitor_modules`. The manifest does not say which files the
    sketch has. This repository's commit does, and the build record has the SHA-256
    of each file. `build_project` refuses what nothing here handles:

    - a `source`: nothing here fetches one;
    - a secret: nothing here gives a build one;
    - a library: nothing here installs one;
    - any core but `esp32:esp32` 4.0.0: which files an upload sends was read only for
      that one, and only for the three board ids in `BUS_SCAN.md`;
    - any board id the sketch is not for. A table in `build_run` has them, and
      `env_monitor_modules` is for the QT Py's two.

    The sketch's own `#error` also stops a compile for another board, but only after
    the last build has been deleted.

16. **The program gets a short list of variables, not the caller's.** They are the
    plan's, and `SystemRoot`, `ComSpec` and a `PATH` of three Windows folders.
    Taking out `ARDUINO_*`, as `remove_prefix` asks, would leave variables that
    compilers read, such as `CPATH`, and any password or key the caller has set
    would be readable by every program the core starts. The QT Py's two board ids
    compile with this list, and to the same files as with the caller's whole
    environment. The XIAO Robot Board's compiles with it; its files were not compared.

17. **The compile runs in the project folder, and the record says so.** The
    compiler writes the folder it was started in into the program. The same call
    from the work folder gave a different `.bin`, `.elf`, `.map` and
    `.merged.bin`.

18. **Any link is refused, on drive A or not.** `build_run` empties folders. A
    path that is its own real path needs no second drive rule, and nothing
    outside the project folder can be emptied through one. A link further down
    is refused as well: with the core folder's `packages` a junction to drive C, the
    core folder is still its own real path, and the compile could read and write
    there.

19. **One installed core for every project that pins its version** (Benji's choice,
    2026-12-22). The core with its tools takes 7.7 GB, and a build only reads it
    (see "What has been tried"). The folder is named by the core and its version, so
    it holds one core. Two core names can give one folder name (`a-b:c` and
    `a:b-c`); a build then refuses, because the installed core is not the plan's. A
    core in `projects\bus-scan\data`, where the first version of this tool wanted
    it, needs no new install: move that folder. The program has the full paths of
    some of the core's files in it, so a build after the move is another program.

20. **A project's upload call needs a passed bus scan** (Benji's choice,
    2026-12-22). Row A7 of the studio plan asks for a bus scan that finds the
    expected address before the project's firmware is flashed. The kept result has
    the SHA-256 of the manifest it was judged with, and it counts only for that
    manifest, byte for byte. A change since then may be one of the wiring, and the
    command does not look at what changed. The MCP server's tool takes no kept result:
    it judges the log again at the call (`FIRMWARE_MCP_SERVER.md`, decision 3).

21. **After a change to the sketch, the last build gets no upload call** (Benji's
    choice for a project's sketch, 2026-12-22; the bus scan's is checked in the same
    way). The build record has the SHA-256 of each source file, and those must be
    the files this package's sketch has now. Otherwise the call could put a program
    on the board that this repository's commit does not describe.

## What has been tried

On 2026-12-21, on this project's Windows PC, for the QT Py's bus scan sketch and its
two board ids in `BUS_SCAN.md`. Each project then had its own core folder,
`projects\<id>\data`, and `data` below is that one:

- The core and its tools came to 25 archives, 2,414,008,439 bytes. Each matched
  the SHA-256 in its package index. One installed core is 70,587 files with
  8,107,680,494 bytes; Windows shows 7.7 GB on disk.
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

After that, on the same day and with the same core folder, `bus-scan-build` ran
each board at least three times:

- Every run of one board gave the same six files, with a build of the other board
  in between.
- It refused, with nothing compiled: a data folder with no core, a `user` folder
  with something in it, an `out` that was a junction, a work folder that was a
  junction to drive C, and a bare program name.
- The same comparison of drive C around two builds found 32 differences, none
  named for Arduino or the core. Four of them were `.json` and `.err` files the
  test's own script wrote.

`flash-command` was then run against a new build for each board. No upload was run
and no serial port was opened:

- It printed the call after each build, in under two seconds, and did so too with
  the work folder typed in the opposite case.
- For each board it refused: the other board's id; one changed bit in the program,
  in the configuration file, in either file that comes from the core and in two
  `_flashed` copies; the record, the configuration file or either file of the core
  moved away; a file and an empty folder added to `out`; and a `building` folder.
- For each board, it and `bus-scan-build` refused each of these: a `4.0.1` folder, a
  `3.9.9` folder, and a loose `boards.txt` with a `platform.txt`, all beside the
  core's folder; a `platform.txt` in `data\packages`; and a folder in
  `user\libraries`. The files were copies of the core's own.
- It accepted the five copies an upload leaves in `out`, for each board. Which
  files are sent was asked of `arduino-cli board details` and read with the
  core's own `tools/flasher.py`, whose copying function then made the copies. The
  next build deleted them.

What may be used in place of the core was asked of `arduino-cli` itself, with
`board details` and `core list`:

- Copies of the core's `boards.txt` and `platform.txt` in a `4.0.1` folder beside the
  core's: used, and the list of cores gave 4.0.1. In a `3.9.9` folder: not used.
- The same two files loose beside the core's folder: used, and the list still gave
  4.0.0.
- A `platform.txt` in `data\packages` with another upload recipe: that recipe was
  used, and the list still gave 4.0.0.

It was not asked about `user`. The source of 1.4.1 says that it also looks for cores
in `user\hardware` and for libraries in `user\libraries`, and that a library there
can win over the core's own.

On 2026-12-22, on the same PC and for the same two board ids. The installed core had
been moved to `core\esp32-esp32-4.0.0` by a rename, with nothing downloaded:

- `firmware-build` built `env_monitor_modules` from a copy of its manifest with the
  firmware block in `READINGS_CHECK.md`, and `bus-scan-build` built the bus scan
  sketch, each twice for both boards. A build took 23 to 27 seconds. The second gave
  the same record as the first, with the same hash for each of the six files in
  `out`.
- Those eight builds changed none of the 89,451 files and folders in the core's
  folder and `downloads`, compared by path, size and time. Later that day the
  70,612 files among them were compared by SHA-256, before and after one more build
  of each sketch: none had changed, and none was new or gone.
- The two sketches, built at the same time for one board, gave the same records as
  alone.
- Each of these was refused: the manifest as it is, without a firmware block; a
  `source`; a secret; a library; another sketch name, or the same one in capitals;
  another core version; the id `bus-scan`; another board id; a work folder on drive
  C; one that does not exist; one without the core's folder; and a `building` folder
  left by another build.
- `flash-command` printed the call for the bus scan. It refused
  `env-monitor-modules`, and a record from before the move.

Later that day, with the manifest OpenBuildCore then had. No board has run the bus
scan, so its results were judged from captures written by hand. No upload was run and
no serial port was opened. For each of the two board ids:

- `flash-command` printed the call after a build of each sketch.
- It gave no call for the project without `--bus-scan`, nor with any of these: the
  result of a failed scan; the manifest with a byte added after the scan was judged;
  the manifest with another id; and the preview in place of the result. It printed
  the call once the same capture was judged again with the longer manifest.
- It refused both calls for the other board id, and from a copy of this package with
  one more line in each sketch.
- None of these calls changed a file or folder in the two project folders, compared by
  path, size and time.
- The next build from that copy of the package was refused too.

For one board, the folder that the reason names was then moved away. The changed copy
of the package built its own sketch and got the call for it, and this package was
refused.

Later still, for the XIAO Robot Board's bus scan sketch and its board id. No upload was
run and no serial port was opened:

- `bus-scan-build` compiled it in 34 seconds and left six files in `out`.
- An upload sends four files for this id: the bootloader at `0x0`, the partition table
  at `0x8000`, `boot_app0.bin` at `0xe000` and the program at `0x10000`. The list the
  core wrote, `build\flash_args`, and `arduino-cli board details` agree on them. The
  record has `boot_app0.bin` and no `tinyuf2.bin`.
- `flash-command` printed the call for this id. For the QT Py's `n4r2` id, whose build
  this one had replaced, it refused and said to build again.
- `env_monitor_modules` was not built for this id. Its own file, given to the compiler
  alone with this id's settings, stopped at its `#error`.

## What a real build still needs

This is for a project's own firmware. A bus scan sketch needs only
`arduino-cli` (item 2) and, from item 3, the core with its index and tools: it
has no manifest and no library, its board ids are in `BUS_SCAN.md`, and its
source is in this repository. `env-monitor-modules` needs the same, its manifest
(item 1) and one of its board's two ids (item 4). Nothing here installs a core yet:
see "For the slice that installs".

1. **A manifest with a firmware block.** Of the eleven in OpenBuildCore, only
   `env-monitor-modules` has one.
2. **`arduino-cli` itself** (decision 5). Version 1.4.1 is on this PC only
   inside Arduino IDE 2.3.8, on drive C, and that copy is what the trial ran. A
   pinned copy on drive A would be a
   download: `arduino-cli_1.4.1_Windows_64bit.zip`, 18,205,042 bytes, from
   `https://github.com/arduino/arduino-cli/releases/tag/v1.4.1`, SHA-256
   `44f506a29d134cb294898d5f729aea85e5498f5d81ff5fc63c549087c45a20a3` (as
   GitHub's release listing gave them on 2026-12-16; the file was not fetched).
3. **The package index, the core's archive, its tools and each library's
   archive.** Their names, sources and sizes follow from the manifest's pins
   and the index, so for another core, and for any library, none can be stated
   before item 1.
4. **The board id**, when the board's record lists none or several, and the index
   address if the core is not `esp32:esp32` (decisions 3 and 4). Of the eleven
   projects, only `env-monitor-modules` has a board whose record lists ids, and
   it lists two.
5. **The pinned source**, fetched and checked against `firmware.source.sha256`,
   put under `source`. Only for a sketch this package does not carry: a build puts
   the package's own there.

## Running a build

`bus-scan-build` and `firmware-build` do this, in this order. A refusal is a
`BuildPlanRefused`; when a program was started and failed, it is a `BuildFailed`.

1. Makes the plan, with all its checks. Then `firmware-build` refuses what
   decision 15 lists. Nothing is written and no program is started before that.
2. Checks the program: the full path of a file named `arduino-cli.exe`. Another
   name is refused, because Windows starts a `.cmd` or `.bat` file through its
   command interpreter, which reads the arguments again.
3. Refuses a work folder that does not exist, and any path it uses that leads
   somewhere other than where it says: a junction, a symbolic link or a `subst`
   drive. A junction or symbolic link anywhere inside the project folder,
   `downloads` or the core's folder is refused too. That search took under a second
   with the core installed (89,425 files and folders). A work folder without the
   core's folder is refused here too: `arduino-cli` makes it when it is missing. For
   a core in the place where an earlier version of this tool wanted it, see decision
   19.
4. Makes the `building` folder. If it is there already, another build is running
   or one was cut off, and this one is refused. After a cut-off build, delete it
   by hand.
5. Makes the folders the environment names, and writes the configuration file: the
   plan's, with `network.proxy` set to an address nothing listens on. That makes
   `arduino-cli`'s own downloads fail. Version 1.4.1 ignored the `HTTP_PROXY` and
   `HTTPS_PROXY` variables.
6. Asks `arduino-cli` for its version and for the installed cores. The one core
   the plan pins must be installed, at its version, and no other. Then it refuses
   anything in `user`; anything beside the folder of the core's version (`4.0.0` in
   `packages\esp32\hardware\esp32`, in the core's folder); and a `platform.txt` in
   that `packages`, whose settings override those of every core. `arduino-cli`
   1.4.1 can take files from those places instead of that core's own, and its list
   of cores does not always show it.
7. Puts the package's sketch in `source` if that is missing. A `source` that
   differs from the package's sketch is refused and left as it is. That is so after
   a change made there, and after an update of this package that changes the sketch.
   Move the folder away, and the next build puts the package's own there.
8. Notes the size and SHA-256 of the files outside `out` that an upload uses: the
   configuration file and, in the core, `boot_app0.bin` and, for the QT Py's board
   ids, the board's `tinyuf2.bin`. In the record they are `upload_files`, each by its
   path under the work folder.
9. **Deletes the last build**: its record, `build`, `out` and `copy`. Then copies
   `source` to `copy`. All board ids of one project share these folders, so building
   for one deletes what was built for another.
10. Compiles, with the output in `compile.log`. When it fails, the message has that
    output without colour codes, or the start and the end of one that is longer than
    4,000 characters. A compile that leaves no program in `out` is a failure too.
11. Writes and prints the record. It has no time in it, so two records of the same
    build are equal. A failed compile leaves no record.

What it does not do, also stated in the record's `notes`:

- It does not stop the programs the core starts from using the network. The ESP32
  core starts `cmd` and PowerShell during a build. A list of arguments protects
  the `arduino-cli` call, not what the core does with the paths in it.
- It does not check the core's files. It takes the version from `arduino-cli`, and
  notes what one or two of the files are (step 8), not what they should be.
- It does not look for changes on drive C (row A7). That was done by hand: see
  "What has been tried".

Any version of `arduino-cli` is used. The record has its version and SHA-256, and
a note when it is not 1.4.1, the only one tried.

A long work folder can bring paths past the 259 characters some Windows programs
accept. The lengths here do not prevent it: under a work folder of 21 characters,
the longest path in the ESP32 core 4.0.0 has exactly 259.

## The upload call

`flash-command` prints the upload call for a finished build, one quoted argument per
line. With `--project-id bus-scan` that is the last `bus-scan-build`. With
`--manifest` and `--bus-scan` it is the project's last `firmware-build`. None of the
three, only one of the last two, or `--project-id` with either of them is a usage
error. The command starts no program and writes nothing. It refuses, in this order:

1. An input that fails its check (see "What is refused"), and any `--project-id` but
   `bus-scan`. With `--manifest`, also what decision 15 lists, and then a bus scan
   that does not count (below).
2. A link, as a build does (step 3 above), and a `building` folder.
3. No record; one in a format it does not know, which includes any made before
   projects shared the core's folder (decision 19); one with a list of files that is
   empty or that it cannot read; one about another board, project, core version or
   output folder; and one with other source files than this package's sketch has now
   (decision 21). The folder may be typed in other upper and lower case than at the
   build. All board ids of one project share `out`, and the programs for the QT Py's
   two have the same name.
4. A configuration file that is missing or is not the one the build wrote.
   `arduino-cli` 1.4.1 reads a missing one as an empty one, and then uses its own
   folders, which are on drive C.
5. A `boot_app0.bin` in the core that is missing or is not the one the build noted,
   and for the QT Py the same of its `tinyuf2.bin`. For the QT Py's two board ids the
   ESP32 core 4.0.0 sends five files: the program, the bootloader and the partition
   table from `out`, and these two from its own folder. `tinyuf2.bin` is there because
   of the partition option that `arduino-cli` takes for each board id when none is
   given: `tinyuf2` for the `nopsram` one, `tinyuf2_noota` for the `n4r2` one. For
   `XIAO_ESP32S3_Plus` that option is `fatflash`, and the core sends four files: the
   same without a `tinyuf2.bin`. Other boards of the core send other files. Then what
   a build refuses at the end of step 6 above: anything
   in `user` or beside the folder of the core's version, and a `platform.txt` in
   `packages`.
6. A file in `out` that is missing or has changed since the build, and anything
   there that is not from the build, an empty folder included. `arduino-cli` reads
   the names of folders too when it looks for the program.

Items 3, 4 and 6 have the field `build_record` and say to build again. When the
sketch has changed, the reason also names the folder in `source` to move away first:
the next build is refused while the older copy is there (step 7 above). Item 5 has
the field `installed`. For a file that is missing or changed it says to install the
core again, because a new build would note the changed file as the right one. For
something that should not be there it says to move it away. Nothing here installs a
core; "What has been tried" says how it was done.

**A project's call needs its bus scan** (decision 20). `--bus-scan` takes the file
that `bus-scan-check --save` wrote (`BUS_SCAN.md`, "Keeping the result"). It is
refused, with the field `bus_scan`, when it is not a result this version can read,
when it is about another project, when it was judged with another manifest than the
one given, and when the scan did not pass. After a change to the manifest that leaves
the wiring as it was, the same capture can be judged again, without a new scan. After
a change to the wiring, scan again: the command cannot tell that a capture is older
than the change.

**What an upload leaves in `out` is accepted.** After an upload that worked, the
core's `tools\flasher.py` copies each file it sent there, as `<name>_flashed.bin`.
The next upload compares the new files with the copies and sends only what changed,
except `boot_app0.bin`, which it always sends whole. A copy passes when it equals
the file it is a copy of. `esptool` 5.3.1's manual says that it then compares the
result with the new file and sends all of it if they differ, so a second board
should not keep parts of its old program. No upload was tried, and on Windows the
core runs `tools\flasher.exe`, which was not read.

The last line is a reference to the program:

```
build record reference: {"kind": "firmware", "id": "bus_scan_qtpy_esp32s3.ino.bin", "sha256": "..."}
```

Its keys and their form are those of a reference in Oh-Ben-Claw's build record
(`docs/BUILD-RECORD.md` there). The name is the sketch's, so it is the same for the
QT Py's two board ids; the hash is not.

What to know before running the call:

- **The check is of that moment.** Nothing keeps the files as they are until the
  upload. The record is not signed: the check finds a mistake, not a person who
  changed the record as well.
- **A passed scan does not say which board was scanned.** The kept result has no
  serial number of a board, and not the board id its program was built for. It is
  not signed either, and the hashes it has of the capture and the preview are
  compared with nothing.
- **A project whose bus scan cannot pass gets no call**: one where every part on the
  bus is optional, for example (`BUS_SCAN.md`, "Outcomes"). `env-monitor-modules`
  has a part that must answer.
- **The rest of the core is not checked**, nor are the tools installed with it. Its
  `platform.txt` and `boards.txt` say what is sent and which program sends it.
- **Set the plan's environment first** (decision 12), and use the `arduino-cli` that
  built the program; the record has its path. The call has neither.
- **Run it in a folder with no `sketch.yaml`.** `arduino-cli` 1.4.1 looks for a
  sketch in the folder it is run in, and that file can choose the cores.
- **The program holds another hash.** The core puts the SHA-256 of the `.ino.elf`
  file in it, at byte 176 in the builds for these three board ids. The reference has
  the SHA-256 of the whole `.ino.bin` file, so do not expect a board that reports
  the hash in its program to report this one.
- **When the upload fails**, or the board prints nothing after it, `FIRST_TEST.md` has
  what to try, in order. The command does not print it.

## For the slice that installs

- Give the install the same environment as the build (decision 16).
- The core's folder is shared (decision 19), so an install into it changes it for
  every project that uses it.
- Record the hash of every archive in `downloads`.
- Installing a library can bring in other libraries it depends on; those are not
  in the manifest and are not pinned. `build_run` refuses any library until this
  is settled.

## Sources

- `espressif/arduino-esp32` at tag `4.0.0`, read on 2026-12-21:
  `docs/en/installing.rst` (the index address) and, as installed, `platform.txt`,
  `boards.txt`, `tools/flasher.py` and `cores/esp32/chip-debug-report.cpp`. For
  `XIAO_ESP32S3_Plus`, read on 2026-12-22 as installed: its entry in `boards.txt`,
  `variants/XIAO_ESP32S3_Plus/pins_arduino.h`, `tools/partitions/ffat.csv`, and what
  `arduino-cli board details` printed.
- `arduino-cli` 1.4 manual, read on 2026-12-16: the configuration keys and
  their defaults, and the `compile` and `upload` commands, under
  `https://arduino.github.io/arduino-cli/1.4/`.
- `arduino/arduino-cli` at tag `v1.4.1`, read on 2026-12-21: `main.go` (a missing
  configuration file), `commands/service_upload.go` (how the program is found),
  `internal/cli/upload/upload.go` (the folder it is run in), for where it looks
  for cores and libraries, `loader.go` and `package_manager.go` in
  `internal/arduino/cores/packagemanager` and
  `internal/cli/configuration/directories.go`, and, for which library it takes,
  `internal/arduino/libraries/librariesresolver/cpp.go`.
- `espressif/esptool` at tag `v5.3.1`, read on 2026-12-21:
  `docs/en/esptool/basic-commands.rst` ("Fast Reflashing").
- Oh-Ben-Claw `docs/BUILD-RECORD.md`, at `12b5c30d`.
- OpenBuildCore `schema/project.v1.schema.json` and `data/projects/*.json`, at
  its main on 2026-12-16, and again on 2026-12-21 (`ddf32fb3`). At the same
  commit, `scripts/validate.py`, read on 2026-12-22. The manifests once more on
  2026-12-22 (`902f83d3`).
- OpenPartsCore `schema/part.schema.json`, `data/boards/*.json` and ADR-0011 in
  its `DECISIONS.md`, at its main on 2026-12-21 (`46ad237e`). The XIAO Robot Board's
  record and its module's, on 2026-12-22 (`e8ba49e6`).
- OBC Master `docs/electronics-design-studio/PLAN.md`, section 13, row A7,
  OD-10 and OD-17, at `a6fcb03`.
