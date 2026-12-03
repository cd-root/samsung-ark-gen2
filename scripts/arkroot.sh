#!/usr/bin/env bash
# Run one root session on the Odyssey Ark Gen 2 through scripts/arkroot.py.
#
#   arkroot.sh <session-name> [extra arkroot.py options]
#
# Optional inputs, both plain UTF-8 text, one entry per line ('#' = comment):
#   sessions/<name>.txt   shell commands to run as root, in order
#   sessions/<name>.pull  "<local-name> <remote-path>..." lines to pull
# Outputs go to sessions/<name>.out/ (report JSON and pulled archives).
set -eu

S=/mnt/d/projects/research/samsung-ark-gen2
W='D:\projects\research\samsung-ark-gen2'
name=${1:?usage: arkroot.sh <session-name> [extra options]}
shift

python_win=$(ls /mnt/c/Users/*/AppData/Local/Programs/Python/Python313/python.exe 2>/dev/null | head -1)
[ -n "$python_win" ] || { echo "arkroot.sh: Windows Python 3.13 not found" >&2; exit 3; }

args=(--lib "$W\\host-kit\\windows\\lib"
      --sdb "$W\\host-kit\\windows\\sdb\\data\\tools\\sdb.exe"
      --payloads "$W\\host-kit\\windows\\tool\\samsung-tv-root-0.0.13-windows-x86_64\\_internal\\payloads\\common"
      --out "$W\\sessions\\$name.out")
[ -f "$S/sessions/$name.txt" ] && args+=(--commands "$W\\sessions\\$name.txt")
[ -f "$S/sessions/$name.pull" ] && args+=(--pull "$W\\sessions\\$name.pull")
args+=("$@")

exec "$S/scripts/win.sh" --timeout 3000 -- "$python_win" "$W\\scripts\\arkroot.py" "${args[@]}"
