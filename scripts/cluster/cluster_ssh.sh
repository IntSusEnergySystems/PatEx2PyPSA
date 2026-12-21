#!/usr/bin/env bash
# One command on a CECI cluster, with a back-off shared by every session of this machine.
#
#   scripts/cluster/cluster_ssh.sh <host> '<remote command>'
#
# The CECI gateway throttles bursts of logins: after a failed login (time-out at the banner
# exchange, refused or closed connection), no new attempt to any cluster is made for
# CLUSTER_BACKOFF_MIN minutes (default 60), whatever the session. Every cluster goes
# through the same gateway, so the back-off is shared. Connections reuse the shared
# master of ~/.ssh/config (ControlMaster auto), so a healthy master costs no new login.
# The remote command runs in a login shell (Slurm needs it); stdin is closed, which skips
# the interactive welcome quiz of Lemaitre4.
set -u
host=${1:?host}; cmd=${2:?remote command}
stamp=${CLUSTER_BACKOFF_FILE:-$HOME/.ssh/cluster_backoff}
wait_min=${CLUSTER_BACKOFF_MIN:-60}

if [ -f "$stamp" ]; then
    age=$(( ($(date +%s) - $(stat -c %Y "$stamp")) / 60 ))
    if [ "$age" -lt "$wait_min" ]; then
        echo "cluster_ssh: back-off, last failed login $age min ago ($(cat "$stamp")); " \
             "no attempt before $((wait_min - age)) min" >&2
        exit 75
    fi
fi

err=$(mktemp)
ssh -o BatchMode=yes "$host" "bash -lc $(printf '%q' "$cmd")" </dev/null 2>"$err"
rc=$?
grep -v -e "^Pseudo-terminal" -e "selftest.py" -e "raw_input" -e "EOFError" \
     -e "^Traceback" -e "^  File " -e "^    " -e "^During handling" "$err" >&2
if [ "$rc" -eq 255 ] && grep -q -i -E "banner exchange|timed out|connection refused|connection closed|reset by peer" "$err"; then
    echo "$(date '+%F %T') $host: $(grep -i -m1 -E 'banner|timed out|refused|closed|reset' "$err")" >"$stamp"
    echo "cluster_ssh: login failed, back-off of $wait_min min started" >&2
fi
rm -f "$err"
exit "$rc"
