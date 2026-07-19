#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage:
  test-hyperscroll-custom-curve.sh

Read one Naga V2 Pro custom profile, upload it again, and verify that its
1120-character custom image reads back unchanged.
EOF
}

if [[ ${1-} == "--help" || ${1-} == "-h" ]]; then
    usage
    exit 0
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
razer_mode="$script_dir/razer-mode.sh"

read_curve() {
    local output line
    local -a curves=()

    output=$("$razer_mode" custom-get)
    while IFS= read -r line; do
        if [[ $line =~ ^.*:\ custom=([[:xdigit:]]{1120})$ ]]; then
            curves+=("${BASH_REMATCH[1],,}")
        fi
    done <<< "$output"

    if [[ ${#curves[@]} -ne 1 ]]; then
        printf 'Expected exactly one curve-capable device; found %d.\n' "${#curves[@]}" >&2
        exit 1
    fi
    printf '%s\n' "${curves[0]}"
}

original_curve=$(read_curve)
printf 'Re-uploading the current custom curve to test the write path.\n'
"$razer_mode" custom-set "$original_curve"

if [[ $(read_curve) != "$original_curve" ]]; then
    printf 'Custom curve readback does not match the uploaded curve.\n' >&2
    exit 1
fi

printf 'PASS: the custom curve was accepted and returned unchanged.\n'
