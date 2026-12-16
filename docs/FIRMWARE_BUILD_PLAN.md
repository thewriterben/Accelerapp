# Firmware build plan

`accelerapp.firmware.build_plan` plans an `arduino-cli` build and never runs one.
It is the first slice of the studio's firmware build tool (OBC Master,
`docs/electronics-design-studio/PLAN.md`, section 13 and row A7).

It opens no file, starts no program and uses no network. Text goes in, data
comes out. `arduino-cli` has not been run to write or to check any of this:
what is said about it below comes from its 1.4 manual (see "Sources"), and
nothing here has been measured against the program.

## What it gives

| Call | Returns |
|---|---|
| `plan_build(firmware, board_id, work_folder, project_id)` | A `BuildPlan`: the text of an `arduino-cli` configuration file and where to write it, the compile call as a list of arguments, the folder the compile call names for its binaries, and the core and each library the build needs, by version |
| `flash_command(board_id, port, binary_path, work_folder, project_id)` | The upload call as a list of arguments, for display. Nothing executes it |
| `display_lines(arguments)` | The same list, one argument per line, each in single quotes |

The two commands print the same things:

```
accelerapp firmware-plan MANIFEST --board-id ID --work-folder FOLDER
accelerapp flash-command --board-id ID --port COMn --binary-path FOLDER --work-folder FOLDER --project-id ID
```

`firmware-plan` reads the manifest's `firmware` block and its `id`, and nothing
else. The manifest's `name` is display text and is not read.

`firmware` is `null` in every project manifest in OpenBuildCore as read on
2026-12-16 (eleven files, `data/projects/env-monitor-modules.json` among them).
For those the answer is a refusal: "the manifest has no firmware block".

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
| `<work>\projects\<id>\source\<sketch>` | Where the pinned source is to be put. This module does not put it there |

## What is refused

Each refusal is a `BuildPlanRefused` whose `field` names the input.

| Input | Accepted | The rule is from |
|---|---|---|
| Work folder | A drive letter, a colon, and one to twelve folder names separated by single backslashes; each name up to 64 of letters, digits, space, dot, underscore and hyphen, starting with a letter or digit and not ending in a dot or space; 120 characters in all; no Windows device name; and the drive rule below | This module |
| Port | `COM1` to `COM999`, ASCII digits, no leading zero | The studio plan's `^COM\d+$`, made stricter (decision 7) |
| Board id | `vendor:architecture:board`, the first two parts as `$defs/core`, the third up to 64 of letters, digits, underscore, hyphen and dot. A fourth part (board options) is refused. In `plan_build` its first two parts must be the manifest's core | `$defs/core` for two parts; this module for the third |
| Project id | 1 to 64 lower-case letters, digits and hyphens | `$defs/id` |
| Sketch | A relative path of up to eight names, ending in a folder name or a `.ino` file, 255 characters | `$defs/path` and `firmware.sketch` |
| Core | `name` as `vendor:architecture`, `version` two to four numbers | `$defs/core`, `$defs/version` |
| Library | `name` 1 to 64 of letters, digits, space, dot, underscore and hyphen; `version` two to four numbers; no name twice | `$defs/library_name`, `$defs/version` |
| Binary path | Exactly the plan's output folder for that work folder and project | This module (decision 6) |
| Firmware block | An object with only the nine keys `$defs/firmware` allows, `framework` `arduino` | `$defs/firmware` |

A version that is missing, `null`, `latest`, a range or one number is "not pinned".

After those checks every finished command passes one more: each argument holds
only letters, digits, space, colon, backslash, dot, underscore and hyphen, and an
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

Each is cheap to change while nothing has been built on it. None has been
tested against `arduino-cli`.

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

3. **The board id is a required input.** The studio plan says "a board id from
   the registry". No registry read holds one: Accelerapp's
   `hardware/registry.json` (75 boards) has no such field, and neither does
   OpenPartsCore. The manifest's `firmware.board` is a line of the bill of
   materials (`U1`), not an Arduino board id. `TODO(source)`: a cited table
   from a registry board to its Arduino board id. Until it exists the caller
   supplies the id, and this module checks its shape and that it belongs to the
   manifest's core.

4. **No package index address anywhere.** `board_manager.additional_urls` is an
   empty list and no command carries `--additional-urls`. A core that is not in
   `arduino-cli`'s default index cannot be installed from this configuration.
   `TODO(source)`: which index carries each core a manifest may name, from a
   cited source, as a fixed table in code. It is not taken from a manifest.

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
   folder, it can accept one file in it and pass `--input-file`.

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
   created in the default temporary path of your OS". Both are on drive C.
   `directories.builtin.libraries` is not set: the manual read gives no default
   for it, and its effect is not known.

10. **Two commands, not a server.** The studio plan recommends an MCP server in
    Accelerapp (OD-17, undecided). Accelerapp has no MCP server and no MCP
    dependency; it has this `click` command line and an HTTP module. The
    functions are the tool; the commands make them reachable today. A server
    tool is one small wrapper around the same two functions once OD-17 is
    decided and its dependency is allowed.

## What a real build still needs

Nothing below was done, downloaded or installed.

1. **A manifest with a firmware block.** None has one, so no core, library or
   version is named anywhere, and no file to download can be listed yet.
2. **`arduino-cli` itself** (decision 5). Version 1.4.1 is on this PC only
   inside Arduino IDE 2.3.8, on drive C. A pinned copy on drive A would be a
   download: `arduino-cli_1.4.1_Windows_64bit.zip`, 18,205,042 bytes, from
   `https://github.com/arduino/arduino-cli/releases/tag/v1.4.1`, SHA-256
   `44f506a29d134cb294898d5f729aea85e5498f5d81ff5fc63c549087c45a20a3` (as
   GitHub's release listing gave them on 2026-12-16; the file was not fetched).
3. **The package index, the core's archive, its tools and each library's
   archive.** Their names, sources and sizes follow from the manifest's pins
   and the index, and none can be stated before item 1.
4. **The board id and the index address** (decisions 3 and 4).
5. **The pinned source**, fetched and checked against `firmware.source.sha256`,
   put under `source`.

## For the slice that runs the build

- Remove every `ARDUINO_*` variable from the environment it gives
  `arduino-cli`. The manual lists `ARDUINO_CONFIG_FILE` and
  `ARDUINO_DIRECTORIES_DATA` among the ways the configuration is found; one of
  them set on the machine could move a folder back to drive C.
- Set `TEMP` and `TMP` under the work folder. The compiler's own temporary
  files are not covered by any `arduino-cli` setting read here.
- Resolve the work folder's real path and apply the drive rule again.
- After installing, compare what is installed with `BuildPlan.pins` and refuse
  to compile on any difference. Installing a library can bring in other
  libraries it depends on; those are not in the manifest and are not pinned.
- Record the hash of every archive in `downloads`, and of every file in `out`.
- Check that no file under drive C changed during the build (row A7).
- A long work folder, project id and sketch together can pass the 260
  characters some Windows programs accept. The lengths here do not prevent it.

## Sources

- `arduino-cli` 1.4 manual, read on 2026-12-16: the configuration keys and
  their defaults, and the `compile` and `upload` commands, under
  `https://arduino.github.io/arduino-cli/1.4/`.
- OpenBuildCore `schema/project.v1.schema.json` and `data/projects/*.json`, at
  its main on 2026-12-16.
- OBC Master `docs/electronics-design-studio/PLAN.md`, section 13, row A7,
  OD-10 and OD-17, at `a6fcb03`.
