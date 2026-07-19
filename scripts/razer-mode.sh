#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage:
  razer-mode.sh list
  razer-mode.sh get
  razer-mode.sh profile NUMBER
  razer-mode.sh enabled MASK
  razer-mode.sh custom-get
  razer-mode.sh custom-set HEX_PROFILE
  razer-mode.sh custom-extreme firmest|lightest

Naga V2 Pro controls:
  profile  Select the active hyperscroll profile (1-6)
  enabled  Set enabled profile stages as a bitmask (1-63)
  custom-get  Read the saved 560-byte custom curve as 1120 hexadecimal characters
  custom-set  Write and save a 1120-character hexadecimal custom curve
  custom-extreme  Update and activate Custom with maximum or zero tension
EOF
}

if [[ $# -lt 1 ]]; then
    usage >&2
    exit 2
fi

if [[ $1 == "--help" || $1 == "-h" ]]; then
    usage
    exit 0
fi

mode=$1
shift
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo_root=$(cd -- "$script_dir/.." && pwd)
pythonpath="$repo_root/pylib:$repo_root/daemon${PYTHONPATH:+:$PYTHONPATH}"

case "$mode" in
    list|get|custom-get)
        [[ $# -eq 0 ]] || { usage >&2; exit 2; }
        ;;
    profile)
        [[ $# -eq 1 && "$1" =~ ^[1-6]$ ]] || { usage >&2; exit 2; }
        profile=$1
        ;;
    enabled)
        [[ $# -eq 1 && "$1" =~ ^[1-9][0-9]*$ && "$1" -le 63 ]] || { usage >&2; exit 2; }
        enabled=$1
        ;;
    custom-set)
        [[ $# -eq 1 && "$1" =~ ^[[:xdigit:]]{1120}$ ]] || { usage >&2; exit 2; }
        custom_profile=${1,,}
        ;;
    custom-extreme)
        [[ $# -eq 1 && ( $1 == firmest || $1 == lightest ) ]] || { usage >&2; exit 2; }
        extreme=$1
        ;;
    *)
        printf 'Unknown mode: %s\n' "$mode" >&2
        usage >&2
        exit 2
        ;;
esac

value=${profile-${enabled-${custom_profile-${extreme-}}}}
PYTHONPATH="$pythonpath" python3 - "$mode" "$value" <<'PY'
from contextlib import contextmanager
import os
import sys
import threading

try:
    import openrazer.client
except ImportError as error:
    raise SystemExit(
        "OpenRazer Python bindings are unavailable "
        f"({error}). Install openrazer and python-dbus."
    )


mode, value = sys.argv[1:]
profile = value if mode == "profile" else None
enabled = value if mode == "enabled" else None
custom_profile = value if mode == "custom-set" else None
extreme = value if mode == "custom-extreme" else None
wait_seconds = float(os.environ.get("RAZER_MODE_WAIT_SECONDS", "5"))
current_operation = "starting"


def status(message):
    print(f"[razer-mode] {message}", file=sys.stderr, flush=True)


@contextmanager
def waiting(operation, message):
    global current_operation
    current_operation = operation
    status(message)
    finished = threading.Event()

    def report_slow_call():
        while not finished.wait(wait_seconds):
            status(f"Still waiting: {operation}. The OpenRazer daemon may be stuck.")

    reporter = None
    if wait_seconds > 0:
        reporter = threading.Thread(target=report_slow_call, daemon=True)
        reporter.start()
    try:
        yield
    finally:
        finished.set()
        if reporter is not None:
            reporter.join()


def is_dbus_error(error):
    return callable(getattr(error, "get_dbus_name", None))


def fail_dbus(error):
    name = error.get_dbus_name() or type(error).__name__
    status(f"OpenRazer D-Bus call failed while {current_operation}: {name}: {error}")
    if name == "org.freedesktop.DBus.Error.NoReply":
        status("The daemon owns org.razer but did not answer before the D-Bus timeout.")
    status("Check it with: systemctl --user status openrazer-daemon.service")
    status("View its logs with: journalctl --user -u openrazer-daemon.service -b")
    raise SystemExit(1)


try:
    with waiting(
        "connecting to the OpenRazer daemon",
        "Connecting to the OpenRazer daemon on the session D-Bus...",
    ):
        devices = openrazer.client.DeviceManager().devices
    status(f"Connected to OpenRazer; discovered {len(devices)} device(s).")
    changed = 0
    supported = 0

    for index, device in enumerate(devices, start=1):
        status(f"Checking device {index}/{len(devices)}: {device.name} ({device.serial})")
        if not device.has("hyperscroll_profile"):
            status(f"Skipping {device.name}: Naga V2 Pro hyperscroll profiles are unsupported.")
            continue

        supported += 1

        if mode == "list":
            print(f"{device.name} ({device.type}, {device.serial})")
            continue

        if mode == "get":
            with waiting(
                f"reading the active hyperscroll profile from {device.name}",
                f"Reading the active hyperscroll profile from {device.name}...",
            ):
                active_profile = device.hyperscroll_profile
            values = [f"profile={active_profile}"]
            if device.has("hyperscroll_profile_enabled"):
                with waiting(
                    f"reading the enabled profile mask from {device.name}",
                    f"Reading the enabled profile mask from {device.name}...",
                ):
                    enabled_mask = device.hyperscroll_profile_enabled
                values.append(f"enabled={enabled_mask}")
            print(f"{device.name}: {', '.join(values)}")
            continue

        if mode == "custom-get":
            if not device.has("hyperscroll_custom_profile"):
                status(f"Skipping {device.name}: custom hyperscroll profiles are unsupported.")
                continue
            with waiting(
                f"reading the custom hyperscroll profile from {device.name}",
                f"Reading the custom hyperscroll profile from {device.name}...",
            ):
                profile_image = device.hyperscroll_custom_profile
            print(f"{device.name}: custom={profile_image}")
            continue

        if mode == "custom-extreme":
            if (not device.has("hyperscroll_custom_profile")
                    or not device.has("hyperscroll_custom_profile_save")):
                status(f"Skipping {device.name}: saving custom hyperscroll profiles is unsupported.")
                continue
            with waiting(
                f"reading the custom hyperscroll profile from {device.name}",
                f"Reading the custom hyperscroll profile from {device.name}...",
            ):
                profile_image = bytearray.fromhex(device.hyperscroll_custom_profile)
            if len(profile_image) != 560:
                raise ValueError("custom profile has to be exactly 560 bytes")

            # Synapse's Custom payload stores the up/down tension scalars at
            # offsets 88 and 96. 0.0 is smooth; 3.91305 is the captured
            # maximum-tension endpoint used by Synapse.
            tension = bytes.fromhex("4e6f7a40") if extreme == "firmest" else bytes(4)
            profile_image[88:92] = tension
            profile_image[96:100] = tension
            with waiting(
                f"writing and saving the {extreme} custom hyperscroll profile on {device.name}",
                f"Writing and saving the {extreme} custom hyperscroll profile on {device.name}...",
            ):
                device.hyperscroll_custom_profile = profile_image.hex()
                device.save_hyperscroll_custom_profile()
                device.hyperscroll_profile = 6
            print(f"{device.name}: custom-{extreme}")
            changed += 1
            continue

        if mode == "profile":
            with waiting(
                f"setting the active hyperscroll profile on {device.name}",
                f"Setting {device.name} active hyperscroll profile to {profile}...",
            ):
                device.hyperscroll_profile = int(profile)
        elif mode == "custom-set":
            if (not device.has("hyperscroll_custom_profile")
                    or not device.has("hyperscroll_custom_profile_save")):
                status(f"Skipping {device.name}: saving custom hyperscroll profiles is unsupported.")
                continue
            with waiting(
                f"writing and saving the custom hyperscroll profile on {device.name}",
                f"Writing and saving the custom hyperscroll profile on {device.name}...",
            ):
                device.hyperscroll_custom_profile = custom_profile
                device.save_hyperscroll_custom_profile()
        elif not device.has("hyperscroll_profile_enabled"):
            status(f"Skipping {device.name}: enabled profile mask is unsupported.")
            continue
        else:
            with waiting(
                f"setting the enabled profile mask on {device.name}",
                f"Setting {device.name} enabled profile mask to {enabled}...",
            ):
                device.hyperscroll_profile_enabled = int(enabled)

        print(f"{device.name}: {mode}")
        changed += 1

    if supported == 0:
        status("No connected device supports the Naga V2 Pro hyperscroll controls.")

    if mode not in ("list", "get", "custom-get") and changed == 0:
        raise SystemExit("No connected device supports this hyperscroll control")
except Exception as error:
    if is_dbus_error(error):
        fail_dbus(error)
    raise
PY
