# Docker Health Monitor

A one-shot, read-only inventory for operators who need to distinguish an unhealthy container from a stopped container or one without a health probe. It never restarts, creates, stops, removes, or changes a container.

## Requirements

| ID | Requirement and acceptance criterion |
| --- | --- |
| FR-01 | List both running and stopped containers; include lifecycle state and exact restart count. |
| FR-02 | Identify `healthy`, `unhealthy`, and `starting` for running containers; report `not_configured` for absent/disabled probes, and `inactive` for configured but non-running containers. |
| FR-03 | Produce a readable table or versioned JSON. Exit 1 when a running container is unhealthy, or 2 for errors/incomplete health data. |
| FR-04 | Use the local engine only. Daemon, permission, timeout, and inconsistent-inventory errors have bounded diagnostics and do not dump Docker output. |

```mermaid
flowchart LR
    A[CLI options] --> B[List all IDs on local engine]
    B --> C[Inspect allowlisted fields in batches]
    C --> D[Classify health and check completeness]
    D --> E[Text or JSON and exit code]
    B --> F[Safe diagnostic on failure]
    C --> F
```

## Installation and usage

Use Python 3.12+ and the Docker CLI on `PATH`. No pip packages are needed. Run from the checkout with an account already authorized for the local daemon. On Windows, use the Docker Engine named pipe; on Linux/macOS the tool expects `/var/run/docker.sock`. It discards Docker environment overrides, uses an empty temporary CLI configuration, and never resolves a Docker context. Rootless or custom sockets and remote engines are not supported. Do not grant access to a Docker socket just to run this tool; Docker access itself can be privileged.

```sh
python monitor.py
python monitor.py --format json --timeout 3
python -B -m unittest discover -s tests -v
```

The second command is a configuration example for JSON with a three-second timeout per Docker command (default five, allowed 1–60). The [synthetic inspection fixture](examples/inspect.jsonl) shows a running unhealthy container, a stopped container with stale health, a disabled probe, and a starting probe. Tests substitute the Docker CLI boundary and do not contact a daemon.

| Exit | Meaning |
| --- | --- |
| `0` | Inventory complete; no running `unhealthy` result. Empty, `starting`, `inactive`, and `not_configured` are not errors. |
| `1` | Inventory complete; at least one running container is `unhealthy`. |
| `2` | Input, Docker, permissions, timeout, or data error. Unknown health on a configured running container emits a report and a diagnostic; command/data failures emit no report. |

JSON contains `schema_version`, `unhealthy_count`, and `containers`, with full IDs. Text uses shortened IDs. Restart count is Docker's per-container counter, not a historical incident count. Treat names and IDs as operational metadata before sharing output. Inventory is a point-in-time observation; a container removed between list and inspect requires a retry. Future work could add machine-readable diagnostics or a separate warning policy for restart counts.

GitHub Actions runs the daemon-free suite. Python's standard library is the only runtime dependency; the checkout action is MIT-licensed and pinned by full commit. The Docker CLI is an external prerequisite and is neither bundled nor installed by the project. [MIT license](LICENSE).
