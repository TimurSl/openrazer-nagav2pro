#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage:
  test-hyperscroll-custom-curve.sh
  test-hyperscroll-custom-curve.sh CURVE_FILE

Without CURVE_FILE, re-upload the one connected Naga V2 Pro's current custom
curve and verify that it reads back unchanged. With CURVE_FILE, upload the
file's 560-byte curve (1120 hexadecimal characters) and verify readback.

The script runs only when exactly one curve-capable device is connected, so it
cannot overwrite a different device's curve accidentally. If an upload or
readback check fails, it attempts to restore the curve that was read first.
EOF
}

if [[ $# -gt 1 ]]; then
    usage >&2
    exit 2
fi

if [[ ${1-} == "--help" || ${1-} == "-h" ]]; then
    usage
    exit 0
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
razer_mode="$script_dir/razer-mode.sh"
device_name=""
current_curve=""

read_curve() {
    local output line
    local -a names=() curves=()

    output=$("$razer_mode" custom-get)
    while IFS= read -r line; do
        if [[ $line =~ ^(.*):\ custom=([[:xdigit:]]{1120})$ ]]; then
            names+=("${BASH_REMATCH[1]}")
            curves+=("${BASH_REMATCH[2],,}")
        fi
    done <<< "$output"

    if [[ ${#curves[@]} -ne 1 ]]; then
        printf 'Expected exactly one curve-capable device; found %d.\n' "${#curves[@]}" >&2
        printf '%s\n' "$output" >&2
        exit 1
    fi

    device_name=${names[0]}
    current_curve=${curves[0]}
}

read_curve
original_curve=$current_curve
expected_curve=$original_curve
curve_label=existing

if [[ $# -eq 1 ]]; then
    [[ -r $1 ]] || { printf 'Cannot read curve file: %s\n' "$1" >&2; exit 2; }
    expected_curve=$(tr -d '[:space:]' < "$1" | tr '[:upper:]' '[:lower:]')
    if [[ ! $expected_curve =~ ^[[:xdigit:]]{1120}$ ]]; then
        printf 'Curve file must contain exactly 1120 hexadecimal characters.\n' >&2
        exit 2
    fi
    curve_label=uploaded
    printf 'Uploading curve from %s to %s.\n' "$1" "$device_name"
else
    printf 'Re-uploading the current curve for %s to test the write path.\n' "$device_name"
fi

restore_original() {
    printf 'Restoring the curve read before this check.\n' >&2
    "$razer_mode" custom-set "$original_curve" || printf 'WARNING: Curve restoration failed.\n' >&2
}

if ! "$razer_mode" custom-set "$expected_curve"; then
    restore_original
    exit 1
fi

read_curve
if [[ $current_curve != "$expected_curve" ]]; then
    printf 'Curve readback does not match the uploaded curve.\n' >&2
    restore_original
    exit 1
fi

printf 'PASS: %s accepted and returned the %s curve.\n' "$device_name" "$curve_label"
