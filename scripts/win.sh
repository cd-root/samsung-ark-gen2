#!/usr/bin/env bash
# Run one command on the Windows host through WSL interop and relay its output.
#
# This WSL session reaches Windows through a per-session interop socket. When
# the session was entered through sudo/su the WSL_INTEROP variable is dropped,
# so the socket is recovered from the nearest ancestor process that still has
# it. The relay also tends to refuse its first request after an idle period
# ("UtilAcceptVsock ... accept4 failed 110"), so a trivial warm-up call is made
# first and the real command is retried once on that error.
#
# Usage: win.sh [--timeout SECONDS] -- <windows command and arguments...>
set -u

usage() { echo "usage: $0 [--timeout SECONDS] -- <command> [args...]" >&2; exit 2; }
timeout_seconds=180
while [ $# -gt 0 ]; do
    case "$1" in
        --timeout) timeout_seconds="$2"; shift 2 ;;
        --) shift; break ;;
        *) usage ;;
    esac
done
[ $# -gt 0 ] || usage

if [ -z "${WSL_INTEROP:-}" ]; then
    pid=$$
    while [ "${pid:-0}" -gt 1 ] 2>/dev/null; do
        found=$(tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null | sed -n 's/^WSL_INTEROP=//p')
        if [ -n "$found" ] && [ -S "$found" ]; then WSL_INTEROP="$found"; break; fi
        pid=$(awk '{print $4}' "/proc/$pid/stat" 2>/dev/null)
    done
fi
export WSL_INTEROP
[ -n "${WSL_INTEROP:-}" ] || { echo "win.sh: no interop socket for this session" >&2; exit 3; }

interop_error='<3>WSL'
run() { timeout "$timeout_seconds" "$@" 2>&1; }

output=$(run /mnt/c/Windows/System32/cmd.exe /c ver)
if printf '%s' "$output" | grep -q "$interop_error"; then
    output=$(run /mnt/c/Windows/System32/cmd.exe /c ver)
fi
printf '%s' "$output" | grep -q "$interop_error" && { printf '%s\n' "$output"; exit 4; }

result=$(run "$@")
status=$?
# WIN_SH_NO_RETRY=1: never re-run the payload command. Mandatory for mutating
# monitor sessions (a retry would execute the whole session twice). The warm-up
# `ver` probe above may still retry - it is read-only.
if [ -z "${WIN_SH_NO_RETRY:-}" ] && printf '%s' "$result" | grep -q "$interop_error"; then
    result=$(run "$@")
    status=$?
fi
printf '%s\n' "$result"
exit "$status"
