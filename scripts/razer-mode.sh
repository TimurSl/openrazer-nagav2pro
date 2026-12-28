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
  razer-mode.sh custom STEPS TENSION
  razer-mode.sh bind-get BUTTON normal|hypershift
  razer-mode.sh bind BUTTON normal|hypershift FUNCTION

Naga V2 Pro controls:
  profile  Select the active hyperscroll profile (1-6)
  enabled  Set enabled profile stages as a bitmask (1-63)
  custom-get  Read the saved 560-byte custom curve as 1120 hexadecimal characters
  custom-set  Write and save a 1120-character hexadecimal custom curve
  custom-extreme  Update and activate Custom with maximum or zero tension
  custom  Build and activate a Custom profile: 8-96 steps, tension 0-100
  bind-get  Read the function of a button: hexadecimal ID (0x40) or name, as
        side12-1 to side12-12, side6-1 to side6-6, wheel-click, tilt-left,
        tilt-right, scroll-mode, dpi, profile
  bind  Set it: off, mouse:1, key:0x04, key:0x04+0x02 (HID key + modifiers)
        or hypershift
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
    custom)
        [[ $# -eq 2 && "$1" =~ ^[0-9]{1,2}$ && "$2" =~ ^[0-9]{1,3}$ ]] || { usage >&2; exit 2; }
        custom="$1 $2"
        ;;
    bind-get)
        [[ $# -eq 2 && "$1" =~ ^(0x[[:xdigit:]]{1,2}|[a-z][a-z0-9-]*)$ && ( $2 == normal || $2 == hypershift ) ]] || { usage >&2; exit 2; }
        custom="$1 $2"
        ;;
    bind)
        [[ $# -eq 3 && "$1" =~ ^(0x[[:xdigit:]]{1,2}|[a-z][a-z0-9-]*)$ && ( $2 == normal || $2 == hypershift ) ]] || { usage >&2; exit 2; }
        [[ $3 =~ ^(off|hypershift|mouse:[1-9]|key:0x[[:xdigit:]]{1,2}(\+0x[[:xdigit:]]{1,2})?)$ ]] || { usage >&2; exit 2; }
        custom="$1 $2 $3"
        ;;
    *)
        printf 'Unknown mode: %s\n' "$mode" >&2
        usage >&2
        exit 2
        ;;
esac

value=${profile-${enabled-${custom_profile-${extreme-${custom-}}}}}
PYTHONPATH="$pythonpath" python3 - "$mode" "$value" <<'PY'
from contextlib import contextmanager
import os
import sys
import threading

try:
    import openrazer.client
    from openrazer import naga_v2_pro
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
button_id = None
if mode in ("bind", "bind-get"):
    try:
        button_id = naga_v2_pro.button_id(value.split()[0])
    except ValueError as error:
        raise SystemExit(f"[razer-mode] {error}")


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


def parse_function(text):
    if text == "off":
        return naga_v2_pro.ButtonFunction(naga_v2_pro.FUNCTION_DISABLED, b"")
    if text == "hypershift":
        return naga_v2_pro.hypershift_function()
    kind, argument = text.split(":")
    if kind == "mouse":
        return naga_v2_pro.mouse_function(int(argument))
    key, _, modifiers = argument.partition("+")
    return naga_v2_pro.key_function(int(key, 16), int(modifiers or "0", 16))


def activate_custom(device):
    enabled_mask = device.hyperscroll_profile_enabled
    if not enabled_mask & 32:
        device.hyperscroll_profile_enabled = enabled_mask | 32
    device.hyperscroll_profile = naga_v2_pro.CUSTOM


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
                profile_image = bytes.fromhex(device.hyperscroll_custom_profile)
            profile_image = naga_v2_pro.with_tension(profile_image, 100 if extreme == "firmest" else 0)
            with waiting(
                f"writing and saving the {extreme} custom hyperscroll profile on {device.name}",
                f"Writing and saving the {extreme} custom hyperscroll profile on {device.name}...",
            ):
                device.hyperscroll_custom_profile = profile_image.hex()
                device.save_hyperscroll_custom_profile()
                activate_custom(device)
            print(f"{device.name}: custom-{extreme}")
            changed += 1
            continue

        if mode == "custom":
            steps, tension = map(int, value.split())
            with waiting(
                f"writing and saving the custom hyperscroll profile on {device.name}",
                f"Writing a custom profile with {steps} steps and tension {tension} to {device.name}...",
            ):
                device.set_hyperscroll_custom(steps, tension)
                activate_custom(device)
            print(f"{device.name}: steps={steps}, tension={tension}")
            changed += 1
            continue

        if mode in ("bind", "bind-get"):
            if not device.has("button_mapping"):
                status(f"Skipping {device.name}: button mappings are unsupported.")
                continue
            button, layer, *function = value.split()
            hypershift = layer == "hypershift"
            if function:
                with waiting(
                    f"setting button {button} on {device.name}",
                    f"Setting button {button} ({layer} layer) on {device.name}...",
                ):
                    device.set_button_mapping(button_id, parse_function(function[0]), hypershift)
                changed += 1
            with waiting(
                f"reading button {button} from {device.name}",
                f"Reading button {button} ({layer} layer) from {device.name}...",
            ):
                current = device.get_button_mapping(button_id, hypershift)
            print(f"{device.name}: button={button}, layer={layer}, function=0x{current.function:02x}, data={current.data.hex()}")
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

    if mode not in ("list", "get", "custom-get", "bind-get") and changed == 0:
        raise SystemExit("No connected device supports this hyperscroll control")
except Exception as error:
    if is_dbus_error(error):
        fail_dbus(error)
    raise
PY
