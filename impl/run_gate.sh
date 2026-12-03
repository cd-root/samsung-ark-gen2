#!/usr/bin/env bash
# Run ONE reviewed session artifact on the monitor and gate-check its report.
#   impl/run_gate.sh <impl/s-*.txt> <fresh-session-name>
# Markers are DERIVED from the artifact (table below), never supplied by the
# operator - a typo'd marker cannot dispatch first and fail afterward.
# Pre-dispatch enforcement: flat impl/s-*.txt allowlist, full pinned-manifest
# verification, fresh unused session name (no .txt/.pull/.out/symlinks), and
# the copied sessions file re-hashed against the pin. Runs with payload retry
# disabled and raised timeouts, then check_report.py bound to this invocation.
# Nonzero exit = STOP: read the report, run no further sessions.
set -eu
S=/mnt/d/projects/research/samsung-ark-gen2
impl=${1:?usage: run_gate.sh <impl/s-*.txt> <fresh-name>}
name=${2:?fresh session name}
[ $# -eq 2 ] || { echo "run_gate: takes exactly impl file + session name (markers are derived)" >&2; exit 2; }
cd "$S"
case "$impl" in
  impl/s-*/*.txt) echo "run_gate: impl must be a flat impl/s-*.txt (got $impl)" >&2; exit 2 ;;
  impl/s-*.txt) ;;
  *) echo "run_gate: impl must be impl/s-*.txt (got $impl)" >&2; exit 2 ;;
esac
case "$name" in
  ''|[!A-Za-z0-9]*|*[!A-Za-z0-9._-]*) echo "run_gate: bad session name: $name" >&2; exit 2 ;;
esac
[ -f "$impl" ] || { echo "run_gate: $impl missing" >&2; exit 2; }
case "$impl" in
  impl/s-stage-identical.txt|impl/s-stage-whitespace.txt|impl/s-stage-stacked.txt) markers=(0:MOUNT_OK 1:APP_OBSERVATION_OK) ;;
  impl/s-stop.txt) markers=(1:STOPPED_OK 2:FINAL_STOPPED_CONFIRMED) ;;
  impl/s-start.txt) markers=(0:START_OK) ;;
  impl/s-unmount.txt) markers=(0:UNMOUNT_OK) ;;
  impl/s-stage-msview-noop.txt|impl/s-stage-msview-ratio.txt) markers=(0:MOUNT_OK 1:APP_OBSERVATION_OK) ;;
  impl/s-unmount-msview.txt) markers=(0:UNMOUNT_OK) ;;
  impl/s-harvest.txt) markers=(1:IDENTITY_OK 2:PID1_VIEW_OK 6:MSVIEW_VIEW_OK) ;;
  impl/s-recon-ratio.txt) markers=(1:IDENTITY_OK 8:RECON_RATIO_OK) ;;
  impl/s-diag-scaler.txt) markers=(1:IDENTITY_OK 10:DIAG_SCALER_OK) ;;
  impl/s-diag-window.txt) markers=(1:IDENTITY_OK 11:DIAG_WINDOW_OK) ;;
  impl/s-flip-gamemode.txt) markers=(1:FLIP_OK) ;;
  impl/s-unflip-gamemode.txt) markers=(1:UNFLIP_OK) ;;
  impl/s-probe-get.txt) markers=(0:PROBE_GET_OK) ;;
  impl/s-probe2-get.txt) markers=(0:PROBE_GET2_OK) ;;
  impl/s-probe2-crop-wide.txt) markers=(0:PROBE_CROP_OK) ;;
  impl/s-probe2-crop-half.txt) markers=(0:PROBE_CROP_OK) ;;
  impl/s-probe2-revert.txt) markers=(0:PROBE_REVERT_OK) ;;
  impl/s-diag-window2.txt) markers=(1:IDENTITY_OK 17:DIAG_WINDOW2_OK) ;;
  impl/s-timing-poll.txt) markers=(0:PROBE_POLL_OK) ;;
  impl/s-timing-listen.txt) markers=(0:TIMING_LISTEN_OK) ;;
  impl/s-diag-window3.txt) markers=(1:IDENTITY_OK 14:DIAG_WINDOW3_OK) ;;
  impl/s-diag-wininfo.txt) markers=(1:IDENTITY_OK 2:WININFO_PRE_OK 6:DIAG_WININFO_OK) ;;
  impl/s-transform-sub1-on.txt) markers=(0:CONTEXT_DONE 3:TRANSFORM_ON_DONE) ;;
  impl/s-transform-sub1-off.txt) markers=(0:CONTEXT_DONE 3:TRANSFORM_OFF_DONE) ;;
  impl/s-transform-parent-on.txt) markers=(0:CONTEXT_DONE 3:TRANSFORM_PARENT_ON_DONE) ;;
  impl/s-transform-parent-off.txt) markers=(0:CONTEXT_DONE 3:TRANSFORM_PARENT_OFF_DONE) ;;
  impl/s-transform-root-on.txt) markers=(0:CONTEXT_DONE 3:TRANSFORM_ROOT_ON_DONE) ;;
  impl/s-transform-root-off.txt) markers=(0:CONTEXT_DONE 3:TRANSFORM_ROOT_OFF_DONE) ;;
  impl/s-transform-root-on2.txt) markers=(0:CONTEXT_DONE 3:TRANSFORM_ROOT_ON2_DONE) ;;
  impl/s-transform-root-off2.txt) markers=(0:CONTEXT_DONE 3:TRANSFORM_ROOT_OFF2_DONE) ;;
  impl/s-transform-sub2root-on.txt) markers=(0:CONTEXT_DONE 3:TRANSFORM_SUB2ROOT_ON_DONE) ;;
  impl/s-transform-sub2root-off.txt) markers=(0:CONTEXT_DONE 3:TRANSFORM_SUB2ROOT_OFF_DONE) ;;
  *) echo "run_gate: no marker binding for $impl" >&2; exit 2 ;;
esac
echo "verifying pinned artifact set:"
sha256sum --check impl/ARTIFACT_SHA256SUMS
expected=$(awk -v f="$impl" '$2 == f {print $1}' impl/ARTIFACT_SHA256SUMS)
[ -n "$expected" ] || { echo "run_gate: $impl not pinned in ARTIFACT_SHA256SUMS" >&2; exit 1; }
for f in "sessions/$name.txt" "sessions/$name.pull" "sessions/$name.out"; do
  if [ -e "$f" ] || [ -L "$f" ]; then echo "run_gate: $f already exists - use a fresh session name" >&2; exit 1; fi
done
mkdir "sessions/$name.out" || { echo "run_gate: could not reserve sessions/$name.out" >&2; exit 1; }
cp "$impl" "sessions/$name.txt"
copied=$(sha256sum "sessions/$name.txt" | awk '{print $1}')
[ "$copied" = "$expected" ] || { echo "run_gate: copied file hash $copied != pinned $expected" >&2; exit 1; }
echo "dispatching $impl as session '$name' (pinned $expected, markers: ${markers[*]})"
since=$(date +%s)
WIN_SH_NO_RETRY=1 bash scripts/arkroot.sh "$name" --accept-timeout 180 --command-timeout 150
marker_args=()
for m in "${markers[@]}"; do marker_args+=(--marker "$m"); done
python3 impl/check_report.py --name "$name" --impl-file "$impl" --since "$since" "${marker_args[@]}"
