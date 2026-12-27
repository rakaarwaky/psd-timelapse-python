#!/usr/bin/env bash
# Run the container with the current directory available for input and output.
set -euo pipefail
# Keep this application's images separate from any existing Podman storage.
storage_root="${XDG_DATA_HOME:-$HOME/.local/share}/psd-timelapse/podman-storage"
run_root="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/psd-timelapse-podman"
podman_storage=(--root "$storage_root" --runroot "$run_root" --storage-driver overlay)
if ! command -v podman >/dev/null 2>&1; then
  printf 'Podman is required. Install Podman and run scripts/install.sh first.\n' >&2
  exit 1
fi
args=(run --rm --userns=keep-id --security-opt=no-new-privileges
  --volume "$PWD:/workspace:Z" --workdir /workspace
  --env HOME=/workspace/.psd-timelapse-container)
for arg in "$@"; do
  if [[ "$arg" == --gpu ]]; then
    if [[ ! -d /dev/dri ]]; then
      printf 'GPU devices in /dev/dri are unavailable.\n' >&2
      exit 1
    fi
    args+=(--device /dev/dri --group-add keep-groups)
    break
  fi
done
if [[ -t 0 ]]; then args+=(-i); fi
if [[ -t 0 && -t 1 ]]; then args+=(-t); fi
exec podman "${podman_storage[@]}" "${args[@]}" "${PSD_TIMELAPSE_IMAGE:-localhost/psd-timelapse:latest}" "$@"
