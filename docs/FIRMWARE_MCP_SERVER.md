# Firmware tools for an assistant

`accelerapp.firmware.mcp_server` gives an AI assistant the studio's firmware commands
that only read: the plans, the two checks of a serial log, and the upload calls as
text. It speaks the Model Context Protocol (MCP) on its standard input and output. It
belongs to the studio's firmware build tool (OBC Master,
`docs/electronics-design-studio/PLAN.md`, row A7 and decision OD-17).

No tool compiles or uploads anything, opens a port or writes a file. The server starts
one program, OpenBuildCore's `plan_build.py`, which only reads too (decision 2).

**No assistant uses it yet.** Oh-Ben-Claw starts a server only when its configuration
lists it, and its example configuration does not list this one.

## Starting it

```
python -m accelerapp.firmware.mcp_server
```

The client starts it, writes to its input, and ends it by closing that. Its folders
come from its environment:

| Variable | Names |
|---|---|
| `ACCELERAPP_OPENBUILDCORE` | An OpenBuildCore folder. The projects are in its `data/projects` |
| `ACCELERAPP_OPENPARTSCORE` | An OpenPartsCore folder |
| `ACCELERAPP_REFUSAL_SPEC` | ProjectBINGO's `REFUSAL-CATEGORIES.md`. OpenBuildCore previews no project without it |
| `ACCELERAPP_WORK_FOLDER` | The work folder of the builds, on drive A (`FIRMWARE_BUILD_PLAN.md`, "The drive rule") |
| `ACCELERAPP_BUILD_RECORDS` | The folder of Oh-Ben-Claw's build record, which its `[build_record] dir` names. Its `serial_monitor` keeps its logs there, in `serial-logs` |

Each has to be a full path. They are read at every call, so a tool that does not need
one works without it. A tool that needs one that is not set says which.

## The tools

| Tool | Arguments | Gives |
|---|---|---|
| `firmware_plan` | `project_id`, `board_id` | What `accelerapp firmware-plan --parts` prints |
| `bus_scan_plan` | `board_id` | What `accelerapp bus-scan-plan` prints |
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

## What an answer can be

| Answer | Means |
|---|---|
| A result with `passed` true | The check passed |
| A result with `passed` false | The check failed. `problems` says why. This is not an error of the tool |
| An error that starts with `cannot be judged: ` | One of the two checks could not be made. It has neither passed nor failed |
| An error that starts with `refused: ` | There is no plan or upload call, and why |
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
   writes no file, so its tool takes the log and judges it against the project as it
   is at the call. A scan that failed or cannot be judged gives no upload call.

4. **Ids and names, not paths.** An assistant names a project and a log, and the
   configuration says where they are. So a caller cannot point a tool at another file,
   and cannot bring its own manifest, preview or refusal list.

5. **A project's board id is always looked up.** `firmware-plan` without `--parts`
   takes any id that is well formed, and `flash-command` compares it only with the last
   build's. The server takes only an id that the board's OpenPartsCore record lists.

6. **No tool builds yet.** A build starts a compiler and writes files. Whether an
   assistant may start one, and with whose approval, is a decision of its own.

## What has been tried

On 2026-12-22, on Windows 11 with Python 3.14, with OpenBuildCore at `81cbde47` and
OpenPartsCore at `e8ba49e6`:

- The server was asked for each of the six tools, with made-up logs and a real build
  of `env-monitor-modules`. A scan with both parts passed and gave the project's
  upload call. A scan without the sensor failed and gave none. The bus scan's own
  upload call was refused, because the last bus scan built in that work folder was for
  another board; the tests ask for it with a made-up build.
- The client of the public `mcp` package, version 2.0.0, started the server, read the
  list of tools, and got one result, two errors of a tool and one error of the
  protocol, each where it should.

No log of a real board has been judged, because no board has run either sketch.
