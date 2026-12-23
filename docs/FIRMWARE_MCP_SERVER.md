# Firmware tools for an assistant

`accelerapp.firmware.mcp_server` gives an AI assistant the studio's firmware
commands: the plans, the builds, the two checks of a serial log, and the upload calls
as text. It speaks the Model Context Protocol (MCP) on its standard input and output.
It belongs to the studio's firmware build tool (OBC Master,
`docs/electronics-design-studio/PLAN.md`, row A7 and decision OD-17).

No tool uploads anything or opens a port. Two tools build: they delete the last build,
start `arduino-cli` and write the new one ("Builds" below). The other six write no
file. Two of those start OpenBuildCore's `plan_build.py`, which only reads too
(decision 2).

Oh-Ben-Claw starts a server only when its configuration lists it. On 2026-12-23 its
example configuration lists the six tools that do not build.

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
| `ACCELERAPP_BUILD_RECORDS` | The folder of Oh-Ben-Claw's build record, which its `[build_record] dir` names. Its `serial_monitor` keeps its logs there, in `serial-logs` |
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
| `bus_scan_check` | `project_id`, `log` | What `accelerapp bus-scan-check --json` prints, for a preview made at the call |
| `readings_check` | `project_id`, `log`, `board_id`, `temperature`, `humidity`, `pressure` | What `accelerapp readings-check --json` prints, with `--elf` for the project's last build. The board's name in the log is under `board`, which the command calls `board_id` |
| `bus_scan_flash_command` | `board_id`, `port` | The upload call of the last `bus-scan-build` |
| `project_flash_command` | `project_id`, `port`, `bus_scan_log`, `board_id` | The upload call of the project's last `firmware-build` |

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
  `flash-command` prints them. The reference for Oh-Ben-Claw's build record is under
  `build_record_reference`.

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

## What an answer can be

| Answer | Means |
|---|---|
| A result with `passed` true | The check passed |
| A result with `passed` false | The check failed. `problems` says why. This is not an error of the tool |
| An error that starts with `cannot be judged: ` | One of the two checks could not be made. It has neither passed nor failed |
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
   the tool asks to be called again.

3. **The log is judged again for an upload call** (Benji's choice, 2026-12-22).
   `flash-command` takes the result that `bus-scan-check --save` kept. The server
   keeps no such result, so its tool takes the log and judges it against the project
   as it is at the call. A scan that failed or cannot be judged gives no upload call.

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
   call. It has no class for a build.

7. **A build has no time limit.** A server that ended `arduino-cli` by itself would
   unlock the project's folder while the compilers it had started still write there:
   in a try they were still running half a second later, and gone after four seconds.
   So a person ends a build that hangs, and can see what is still running.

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

No log of a real board has been judged, because no board has run any of the sketches.
