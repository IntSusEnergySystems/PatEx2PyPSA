#!/usr/bin/env bash
# Every job check in ONE cluster call: queue, accounting of the last days, end of the logs of
# the given jobs.
#
#   scripts/cluster/cluster_status.sh <host> [days=2] [jobid ...]
#
# Log tails: the job scripts write $GLOBALSCRATCH/CAN-CLIMACT/jobs/<name>-<jobid>.out. Goes
# through cluster_ssh.sh (shared master, back-off after a failed login).
set -u
host=${1:?host}; days=${2:-2}; shift $(( $# > 1 ? 2 : 1 ))
here=$(dirname "$0")
cmd="squeue -u \$USER -o '%.10i %.30j %.8T %.10M %.10l %.4C %.8m %.20R'
echo ---
sacct -u \$USER -S now-${days}days -X -o JobID,JobName%30,State,Start,Elapsed,ReqCPUS,MaxRSS,ExitCode
for j in $*; do
  f=\$(ls \$GLOBALSCRATCH/CAN-CLIMACT/jobs/*-\$j.out 2>/dev/null | head -1)
  echo \"=== \$j \${f:-no log}\"; [ -n \"\$f\" ] && tail -n 15 \"\$f\"
done"
exec "$here/cluster_ssh.sh" "$host" "$cmd"
