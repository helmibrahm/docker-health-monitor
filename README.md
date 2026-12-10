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
    A --> G[Read synthetic JSON Lines fixture]
    B --> C[Inspect allowlisted fields in batches]
    C --> D[Classify health and check completeness]
    G --> D
    D --> E[Text or JSON and exit code]
    B --> F[Safe diagnostic on failure]
    C --> F
    G --> F
```

## Installation and usage

Download or check out this repository and run `monitor.py` from its root with Python 3.12+. No pip install is needed. For live inventory, put the Docker CLI on `PATH` and use an account that already has access to the local engine. The monitor uses the default Windows named pipe (`docker_engine`) or Unix socket (`/var/run/docker.sock`), ignores Docker environment overrides, and uses an empty temporary CLI configuration. Docker access itself can be privileged; do not grant access solely for this tool.

```sh
python monitor.py
python monitor.py --format json --timeout 3
```

`--timeout` applies per Docker command (default: 5 seconds; allowed: 1–60).

### Try it without Docker

```sh
python monitor.py --fixture examples/inspect.jsonl
python monitor.py --fixture examples/inspect.jsonl --format json
python -B -m unittest discover -s tests -v
```

Both replay commands exit `1` because the [synthetic fixture](examples/inspect.jsonl) includes one running unhealthy container. It also includes a stopped container with stale health, a disabled probe, and a starting probe. A fixture is UTF-8 JSON Lines in the linked sample's projected format, not raw `docker inspect` output. Replay does not start the Docker CLI, and the tests mock the Docker subprocess for the live path.

Both tools read fixtures one line at a time. The limits are **8 KiB per line** and **4 MiB per fixture**, inclusive and counted in bytes, including LF or CRLF endings. Empty files and a final line without a newline are allowed. The total byte budget bounds how many records can be held for sorting. Oversized or malformed fixtures, including duplicate container IDs, exit `2` with a generic diagnostic and no partial output.

### Export an offline dashboard snapshot

```sh
python dashboard_snapshot.py --fixture examples/inspect.jsonl > snapshot.json
```

The exporter reuses the monitor’s health classification and writes a separate versioned JSON document with `source: "synthetic_fixture"`, the total container count, counts for all six health categories (including zeros), and rows sorted by name. Rows include names, states, health and restart counts, but omit container IDs. Use synthetic fixtures only; names still appear in the output. No Docker daemon, HTTP server, or additional dependencies are required.

The exporter exits `0` for a valid snapshot even if the fixture contains unhealthy or unknown results; check `health_counts` for those states. Input errors exit `2` without emitting a snapshot. The `monitor.py` command and its exit codes are unchanged.

## Exit codes and output

| Exit | Meaning |
| --- | --- |
| `0` | Inventory complete; no running `unhealthy` result. Empty, `starting`, `inactive`, and `not_configured` are not errors. |
| `1` | Inventory complete; at least one running container is `unhealthy`. |
| `2` | Input, Docker, permissions, timeout, or data error. Unknown health on a configured running container emits a report and a diagnostic; command/data failures emit no report. |

JSON contains `schema_version`, `unhealthy_count`, and `containers`, with full IDs. Text uses shortened IDs. Treat names and IDs as operational metadata before sharing output.

## Known limitations

- Only the default local endpoint is supported. Remote contexts, rootless or custom sockets, and Docker Desktop setups without the default endpoint are out of scope.
- The inventory is not atomic. Containers created after listing can be missed; removal between listing and inspection can require a retry.
- Restart counts are Docker's per-container counters, not incident history. There is no polling, alerting, or remediation.

GitHub Actions is configured to run the daemon-free suite and a fixture CLI smoke test. Python's standard library is the only runtime dependency; the checkout action is MIT-licensed and pinned by full commit. The Docker CLI is neither bundled nor installed by the project. [MIT license](LICENSE).
