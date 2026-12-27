# Firmware tools for an assistant

`accelerapp.firmware.mcp_server` gives an AI assistant the studio's firmware
commands: the plans, the builds, the two checks of a serial log, and the upload calls
as text. It speaks the Model Context Protocol (MCP) on its standard input and output.
It belongs to the studio's firmware build tool (OBC Master,
`docs/electronics-design-studio/PLAN.md`, row A7 and decision OD-17).

No tool uploads anything or opens a port. Two tools build: they delete the last build,
start `arduino-cli` and write the new one ("Builds" below). The two checks of a log
keep each result in a file ("Kept results" below). The other four write no file.
`bus_scan_check` and `project_flash_command` also start OpenBuildCore's
`plan_build.py`, which only reads (decision 2).

Oh-Ben-Claw starts a server only when its configuration lists it. On 2026-12-23 its
example configuration lists all eight tools.

## Starting it

```
python -m accelerapp.firmware.mcp_server
```

The client starts it, writes to its input, and ends it by closing that. Its folders,
and the program that compiles, come from its environment:

| Variable | Names |
|---|---|
| `ACCELERAPP_OPENBUILDCORE` | An OpenBuildCore folder. The projects are in its `data/projects` |
| `ACCELERAPP_OPENPARTSCORE` | An OpenPartsCore folder |
| `ACCELERAPP_REFUSAL_SPEC` | ProjectBINGO's `REFUSAL-CATEGORIES.md`. OpenBuildCore previews no project without it |
| `ACCELERAPP_WORK_FOLDER` | The work folder of the builds, on drive A (`FIRMWARE_BUILD_PLAN.md`, "The drive rule") |
| `ACCELERAPP_BUILD_RECORDS` | The folder of Oh-Ben-Claw's build record, which its `[build_record] dir` names. Its `serial_monitor` keeps its logs there, in `serial-logs`. This server keeps the results of its two checks there, in `check-results` |
| `ACCELERAPP_ARDUINO_CLI` | `arduino-cli.exe`. Only the two tools that build need it |

Each has to be a full path. They are read at every call, so a tool that does not need
one works without it. A tool that needs one that is not set says which.

## The tools

| Tool | Arguments | Gives |
|---|---|---|
| `firmware_plan` | `project_id`, `board_id` | What `accelerapp firmware-plan --parts` prints |
| `bus_scan_plan` | `board_id` | What `accelerapp bus-scan-plan` prints |
| `firmware_build` | `project_id`, `board_id` | What `accelerapp firmware-build --parts` prints, after it has built |
| `bus_scan_build` | `board_id` | What `accelerapp bus-scan-build` prints, after it has built |
| `bus_scan_check` | `project_id`, `log`, `swap` | What `accelerapp bus-scan-check --json` prints, for a preview made at the call, and a reference to the kept result |
| `readings_check` | `project_id`, `log`, `board_id`, `hours`, `temperature`, `humidity`, `pressure` | What `accelerapp readings-check --json` prints, with `--elf` for the project's last build, and a reference to the kept result. With `hours`, the board's own count since its start is judged too (`READINGS_CHECK.md`, "A whole day"). The board's name in the log is under `board`, which the command calls `board_id` |
| `bus_scan_flash_command` | `board_id`, `port` | The upload call of the last `bus-scan-build` |
| `project_flash_command` | `project_id`, `port`, `bus_scan_log`, `board_id`, `swap` | The upload call of the project's last `firmware-build` |

- `project_id` is the project's id in OpenBuildCore, such as `env-monitor-modules`.
- `log` and `bus_scan_log` are what `serial_monitor` gave as `log`, such as
  `serial-logs/serial-1766450000000-qtpy.log`. The folder in front may be left out.
  The answer also has `log`, the log's name, and `log_saved`, when it was saved, in
  UTC.
- `board_id` may be left out where there is a `project_id`, if the board's
  OpenPartsCore record lists one id. When it lists several, the refusal names them.
- `temperature`, `humidity` and `pressure` may be left out. Each is a list of the
  lowest and the highest value to expect, such as `[15, 30]`.
- An upload call is a list of quoted arguments under `command`, in the order
  `flash-command` prints them.
- The two checks and the two upload calls give a reference for Oh-Ben-Claw's build
  record, under `build_record_reference`. A check's names the kept result, and an
  upload call's names the program.
- The two checks give `next_steps`: for each kind of problem they found, what to try,
  in order, with the sources (`FIRST_TEST.md`). The two upload calls give
  `if_it_fails`: the same for an upload that stops, and for a board that is not found
  or prints nothing. Each is the last key of its answer, so a client that cuts a long
  answer short loses steps, and not the reference.

## Builds

The two tools that build do what the commands do (`FIRMWARE_BUILD_PLAN.md`, "Running a
build"). They need the ESP32 core in the work folder. They do not fetch it, and
`arduino-cli`'s own downloads are blocked.

- **The last build is deleted first.** A project has one build, and so has the bus
  scan. The new one takes its place, also when it is for another `board_id`.
- **A build takes about half a minute.** The server answers nothing else until it has
  ended, and a client cannot cancel it.
- **There is no time limit** (decision 7). If a build never ends, end
  `arduino-cli.exe`. The answer is then that the build failed. Wait a few seconds
  before the next build, because compilers that it started can still be writing.
- **If the server is ended during a build,** the compile runs on by itself and there
  is no record of it. The next build of that project, or of the bus scan, is refused,
  and the refusal names a folder called `building`. Delete that folder when no
  `arduino-cli.exe` is running.

## Kept results

`bus_scan_check` and `readings_check` keep each result, passed or failed, in a file of
its own. The files are in `check-results`, beside the `serial-logs` of the build
record's folder (decision 8). The answer has a reference to the file, in the form that
the `refs` of Oh-Ben-Claw's `build_record_append` take:

```
{"kind": "test_result", "id": "check-results/bus-scan-1766450000000-b833b6471c90.json", "sha256": "b833b6471c90..."}
```

- **What a file holds** is what the command's `--save` keeps for the same files
  (`BUS_SCAN.md` and `READINGS_CHECK.md`, "Keeping the result"). It names the log and
  does not hold it, so keep the log too.
- **A readings result also names the build's program.** So `readings_check` needs the
  `.bin` file beside the build's ELF file, as the command's `--save` does. It judges no
  log when that file is missing or was not made from the ELF file.
- **Its name** has the check, the number in the log's name, and the first 12 characters
  of the file's own SHA-256. A check of readings with `hours` is called `soak` there.
  The name of the port is left out: a port may be called `token`, and the build record
  refuses an id with that word in it.
- **The same log again** gives the same file, on any day, while everything else that
  goes into the result is as it was: the project's file, OpenBuildCore's preview, the
  build, the ranges, the hours and this package's version. The file is then left as it
  is. Any other result gets a file of its own.
- **The server never changes or deletes a kept file.** If a file of that name holds
  something else, such as one that was changed by hand, the answer is an error with the
  file's name. Move that file away and ask again.
- **A file gets its name once it is whole.** Until then, its name ends in `.part`. A
  server that is ended while it keeps a result can leave such a file. No tool reads it,
  and it can be deleted.
- **A result that cannot be kept is not given.** The answer is then an error that starts
  with `cannot be judged: the result was not kept: `.
- **What leaves no file:** a log that cannot be judged, and `project_flash_command`,
  which judges its log again for itself.

## What an answer can be

| Answer | Means |
|---|---|
| A result with `passed` true | The check passed |
| A result with `passed` false | The check failed. `problems` says why. This is not an error of the tool |
| An error that starts with `cannot be judged: ` | One of the two checks could not be made, or its result could not be kept. Take it as neither passed nor failed |
| An error that starts with `refused: ` | There is no plan, build or upload call, and why. Nothing has been deleted |
| An error that starts with `the build failed: ` | A build did not end well, and why. The last build may be gone. When the compile failed, the answer has its output, or the start and the end of one that is longer than 4,000 characters |
| Another error of a tool | An argument is missing, has the wrong type, or is not one the tool has |
| An error of the protocol | The server cannot read the request or does not know it, no tool has the name, or the server failed (code -32603). A failure is written to the error output too |

Which checks pass, fail or cannot be judged is in `BUS_SCAN.md` and
`READINGS_CHECK.md`, under "Outcomes".

When OpenBuildCore declines to preview a project, the answer has its reasons. When its
preview stops with an error, the answer has the last line of its error output, and the
server's own error output has all of it.

`project_flash_command` cannot know whether the board has been wired differently
since the log was saved. `log_saved` is in its answer for that reason.

### A build with an alternate part

`bus_scan_check` and `project_flash_command` take `swap`, written `REF=ALTERNATE` as
OpenBuildCore's tools take it. It is left out when every part is the listed one.

- The server checks its form, a ref and a part id in the manifest schema's form and
  nothing else, and passes it to `plan_build.py` as one word, `--swap=REF=ALTERNATE`.
  OpenBuildCore decides whether the project allows the swap. When it does not, the
  refusal has its one-line reason, not the list under it.
- The preview that comes back has to be of that swap. A preview of another swap or of
  none is refused, and so is a preview with a swap when none was asked for.
- The answer of `bus_scan_check` and its kept result name the swap (`BUS_SCAN.md`, "A
  build with an alternate part"). A swapped board is refused by the check.
- `project_flash_command` judges the log again, so give it the `swap` that the check
  had. Without it the log is judged against the listed parts. Its answer is the upload
  call, the same with a swap as without one.
- `readings_check` takes none: it reads no preview, and of the part records only the
  board's, which a swap does not change.

The server does not read Oh-Ben-Claw's build record, which keeps the swap a build was
opened with: the caller gives the same words to each tool.

## Decisions

1. **The protocol is written here, without a dependency** (Benji's choice,
   2026-12-22). The `mcp` package needs Python 3.10, and Accelerapp supports 3.8. The
   server needs a small part of the protocol: `initialize`, `ping`, `tools/list` and
   `tools/call`, one message to a line. It speaks the versions 2024-11-05, 2025-06-18
   and 2025-11-25. It leaves out 2025-03-26, the only one in which a line can hold
   several messages, and 2026-07-28, which has no `initialize`.

2. **OpenBuildCore's preview is made at each check of a bus scan** (Benji's choice,
   2026-12-22). `bus-scan-check` takes a file with the preview, and a file can be out
   of date. The server runs `plan_build.py` for the project instead, which takes about
   a quarter of a second. It does not get the assistant's environment, which can hold
   keys and can change what Python imports. If the manifest changes in the meantime,
   the tool asks to be called again. The preview is made as of the day the log was
   saved, in UTC. It has that day in it, and the kept result has its SHA-256, so a
   preview as of today would give another file every day.

3. **The log is judged again for an upload call** (Benji's choice, 2026-12-22).
   `flash-command` takes the result that `bus-scan-check --save` kept. The server's
   tool takes the log instead and judges it against the project as it is at the call,
   also when `bus_scan_check` has kept a result for it. A scan that failed or cannot be
   judged gives no upload call.

4. **Ids and names, not paths.** An assistant names a project and a log, and the
   configuration says where they are. So a caller cannot point a tool at another file,
   and cannot bring its own manifest, preview or refusal list.

5. **A project's board id is always looked up.** `firmware-plan` without `--parts`
   takes any id that is well formed, and `flash-command` compares it only with the last
   build's. The server takes only an id that the board's OpenPartsCore record lists.

6. **A person is asked before every build** (Benji's choice, 2026-12-23). A build
   keeps the PC busy and deletes the last one. The client has to do the asking: the
   server only says, in each tool's hints, whether it deletes files
   (`destructiveHint`) or only reads (`readOnlyHint`). Oh-Ben-Claw gives a tool that
   deletes at least its class `inventory_write`, which needs an approval at every
   call. It has no class for a build. The two checks do neither: they add a file, and
   their hints say so. Oh-Ben-Claw gives such a tool at least its class `propose`,
   which does not need an approval at every call.

7. **A build has no time limit.** A server that ended `arduino-cli` by itself would
   unlock the project's folder while the compilers it had started still write there:
   in a try they were still running half a second later, and gone after four seconds.
   So a person ends a build that hangs, and can see what is still running.

8. **Every result is kept, beside the logs** (Benji's choice, 2026-12-23). A reference
   in the build record has the SHA-256 of the bytes it refers to, so the result has to
   be in a file. Both checks keep theirs by themselves, a failed one too. The caller
   chooses neither the folder nor the file's name.

## What has been tried

On 2026-12-22, on Windows 11 with Python 3.14, with OpenBuildCore at `81cbde47` and
OpenPartsCore at `e8ba49e6`, before the server had tools that build:

- The server was asked for each of the six tools, with made-up logs and a real build
  of `env-monitor-modules`. A scan with both parts passed and gave the project's
  upload call. A scan without the sensor failed and gave none. The bus scan's own
  upload call was refused, because the last bus scan built in that work folder was for
  another board; the tests ask for it with a made-up build.
- The client of the public `mcp` package, version 2.0.0, started the server, read the
  list of tools, and got one result, two errors of a tool and one error of the
  protocol, each where it should.

On 2026-12-23, on the same PC and with the same versions, through a server started as
above, with `arduino-cli` 1.4.1 and the ESP32 core 4.0.0:

- `firmware_build` built `env-monitor-modules` for both ids of the QT Py board, and
  `bus_scan_build` built the bus scan for one of them and for the XIAO ESP32-S3 Plus.
  Two of the four could be compared with a build made before: each of the six files
  in `out` had the same hash. A build took 25 to 39 seconds.
- Four copies of the project's sketch with a mistake each failed after 7 to 15 seconds:
  a function that does not exist, a header that does not exist, an `#include` left out
  and a variable left out. The answer had the compiler's message and the line it is
  about. The `#include` left out gave 11,351 bytes of output, and the answer had the
  first error of them.
- `arduino-cli.exe` was ended during a build. The answer was that the build failed,
  and the next build passed.
- The server was ended during a build. The compile ran on for 20 seconds and left no
  record. The next build was refused, and passed once `building` was deleted.

Also on 2026-12-23, with the same versions, once the two checks kept their results,
with a build of `env-monitor-modules` made that day and made-up logs:

- A scan with both parts passed, one without the sensor failed, readings of the build
  passed and readings of another build failed. Each result was kept. The same log a
  second time gave the same answer and left every file as it was.
- By their names, the logs were saved from 02:00 to 02:05 UTC on 2026-12-21, when it was
  still 2026-12-20 on that PC. The preview named in both kept scans had the same SHA-256
  as one made by hand for 2026-12-21. One made for 2026-12-20 and one made for the day of
  the call had another.
- The kept result of the build's readings and the project's upload call named the same
  program. `accelerapp readings-check --save` kept the same bytes for that log.

The code that keeps a file was also tried on its own that day. 60 processes that kept
one made-up file of 400,000 bytes after another were each ended at a random moment. 43
of them left a `.part` file, and none left a file that stopped its result from being
kept afterwards. Six processes kept the same result at the same moment, 3,000 times,
while six others did the same in another folder. Each of the 36,000 calls gave the
reference, and 6,000 files were there at the end. In 98 of the calls, the file was there
and could not be read at first. Windows, for example, does not open a file while another
process renames it. Those calls tried again, and none of them took longer than 143 ms.

No log of a real board has been judged, because no board has run any of the sketches.
