# README — PSD Timelapse

## Project Overview

PSD Timelapse converts Adobe Photoshop `.psd` layer trees into `.mp4` video renders. The pipeline runs PSD → Scripting → Animator → Compositor → Renderer → MP4, orchestrated by the System Controller. Output is H.264, 1080x1920, 30fps, CRF 18.

## Run with Podman

Install Podman on the host, then build the application image from this checkout:

```bash
./scripts/install.sh
```

Run the CLI from the directory containing your PSD file. The current directory is
mounted as `/workspace` inside the container; use relative paths for input and
output, for example:

```bash
/path/to/psd-timelapse/scripts/podman.sh --help
/path/to/psd-timelapse/scripts/podman.sh render -i artwork.psd -o timelapse.mp4 --cpu --wait
```

Replace the example path with the path to this checkout. Files outside the current
directory are not mounted. The container's home, including default application
state and output, is stored in `.psd-timelapse-container` in that directory.
Use `--wait` so the container stays running until the render completes.
The scripts keep the image in a separate Podman storage directory under
`$XDG_DATA_HOME/psd-timelapse` (or `~/.local/share/psd-timelapse`).
Rebuild with `./scripts/install.sh` after source changes. The image is a snapshot;
Python, uv, FFmpeg, and the application dependencies stay inside it. Set
`PSD_TIMELAPSE_IMAGE` when building and running to use a different image name.

For the original host installation, use `./scripts/install.sh --local --help`.

## Prerequisites

- Python >= 3.14 (`python --version`)
- uv
- Node 24+ and npm

## Quick Start

| Step | Action                  | Command                                                                                          |
|------|-------------------------|--------------------------------------------------------------------------------------------------|
| 1    | Install dependencies    | `export UV_PROJECT_ENVIRONMENT="$HOME/.local/share/psd-timelapse/venv" && uv sync`                |
| 2    | Run tests               | `uv run pytest modules/` (Python) and `npm test -- --run` (Web UI)                                |
| 3    | Lint                    | `uv run ruff check modules/` and `lint-arwaky-cli scan packages/ modules/`                        |

To set a custom background color, pass a six-digit hex value in quotes:

```bash
psd render -i artwork.psd --background '#800020' --wait
```

The `--black`, `--white`, and `--gray` presets remain available.

## Reference

| Artifact        | Purpose                                  | Link                            |
|-----------------|------------------------------------------|---------------------------------|
| PRD.md          | Product scope and source of truth        | [PRD.md](PRD.md)                |
| ROADMAP.md      | How the priority progresses              | [ROADMAP.md](ROADMAP.md)        |
| ARCHITECTURE.md | Layer boundaries and allowed dependencies| [ARCHITECTURE.md](ARCHITECTURE.md) |
| TEST.md         | Test suite guidelines and verification   | [TEST.md](TEST.md)              |

PRD.md wins on ambiguity.
