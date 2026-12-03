# Runs a Corgi build task (run_task.bash, unchanged) with the Corgi status monitor (task_status_check.sh)
# alongside it, in the same container, so the monitor does not need a Concourse task slot of its own.
#
# util.ts replaces the two '#<<...>>' marker lines below with the text of those scripts.

# look-up-book has the Corgi resource as INPUT_SOURCE_DIR; every later task gets the id through IO_BOOK
job_id_file=''
for candidate in "${INPUT_SOURCE_DIR:+$INPUT_SOURCE_DIR/id}" "${IO_BOOK:+$IO_BOOK/job_id}"; do
    if [[ -n $candidate && -f $candidate ]]; then
        job_id_file=$candidate
        break
    fi
done
[[ $job_id_file ]] || { echo "Could not find the Corgi job id (looked for \$INPUT_SOURCE_DIR/id and \$IO_BOOK/job_id)"; exit 1; }
export CORGI_JOB_ID="$(cat "$job_id_file")"

# Job control gives each background job below its own process group, so stopping a job can stop everything it
# started (build commands, sleeps, curl), not just its subshell. Otherwise those keep running, and keep the task's
# stdout/stderr open, after this wrapper exits.
set -m

build_pid=''
# Stop the build's whole process group: TERM, a short grace period, then KILL.
# Falls back to the subshell alone if the group does not exist.
stop_build() {
    [[ -n $build_pid ]] || return 0
    if ! kill -TERM -- "-$build_pid" 2>/dev/null; then
        kill "$build_pid" 2>/dev/null || true
        return 0
    fi
    sleep 2
    kill -KILL -- "-$build_pid" 2>/dev/null || true
}
# The monitor sends USR1 when it exits nonzero. Exiting nonzero fails the Concourse task, which then cleans up its container
trap 'echo "The Corgi status monitor asked this task to stop"; stop_build; exit 1' USR1

(
    trap '[[ $? -eq 0 ]] || kill -USR1 $$' EXIT
#<<MONITOR_SCRIPT>>
) &
monitor_pid=$!

(
#<<BUILD_SCRIPT>>
) &
build_pid=$!

# A monitor that exits 0 has seen a terminal Corgi status; that only ends monitoring, so keep waiting for the build
build_rc=0
wait "$build_pid" || build_rc=$?

# The build is done: ignore the monitor from here on and stop it
trap '' USR1
kill -TERM -- "-$monitor_pid" 2>/dev/null || kill "$monitor_pid" 2>/dev/null || true
wait "$monitor_pid" 2>/dev/null || true
exit "$build_rc"
