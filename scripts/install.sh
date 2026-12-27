#!/usr/bin/env bash
# Build the isolated runtime image. Use --local only for the legacy host installer.
set -euo pipefail
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$script_dir/.." && pwd)"
case "${1:-}" in
  --local) shift; exec "$script_dir/install-local.sh" "$@" ;;
  -h|--help)
    printf 'Usage: %s [--local [local installer options]]\n\nBuild the PSD Timelapse Podman image. Run it with scripts/podman.sh.\nUse --local to run the original host installer.\n' "$0"
    exit 0 ;;
  '') ;;
  *) printf 'Unknown option: %s\nRun %s --help for usage.\n' "$1" "$0" >&2; exit 2 ;;
esac
if (( $# )); then
  printf 'Unexpected arguments. Run %s --help for usage.\n' "$0" >&2
  exit 2
fi
# Keep this application's images separate from any existing Podman storage.
storage_root="${XDG_DATA_HOME:-$HOME/.local/share}/psd-timelapse/podman-storage"
run_root="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/psd-timelapse-podman"
podman_storage=(--root "$storage_root" --runroot "$run_root" --storage-driver overlay)
if ! command -v podman >/dev/null 2>&1; then
  printf 'Podman is required. Install Podman first, then rerun this script.\n' >&2
  exit 1
fi
podman "${podman_storage[@]}" build -f "$root/Containerfile" -t "${PSD_TIMELAPSE_IMAGE:-localhost/psd-timelapse:latest}" "$root"
printf '\nImage built. Run: %s/podman.sh --help\n' "$script_dir"
