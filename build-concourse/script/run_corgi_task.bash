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
# It is on only while starting a job, which keeps its own process group after job control is turned off. Left on,
# bash would print each finished job's whole script text to the log.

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
start_monitor() {
    set -m
    (
#<<MONITOR_SCRIPT>>
    ) &
    monitor_pid=$!
    set +m
}

start_monitor
set -m
(
#<<BUILD_SCRIPT>>
) &
build_pid=$!
set +m

# Check both jobs once a second. The parent watches the monitor directly (rather than the monitor signalling the
# parent), so a monitor killed outright (e.g. SIGKILL from the OOM killer) is noticed instead of dying silently.
# `wait -n` is not used: it misses a job that exited while this shell was not already waiting. `wait <pid>` always
# returns a finished job's saved exit status. Each `wait` is guarded with `||` because Concourse runs tasks with `bash -e`.
build_rc=''
monitor_restarts=0
while [[ -z $build_rc ]]; do
    if ! kill -0 "$build_pid" 2>/dev/null; then
        build_rc=0
        wait "$build_pid" || build_rc=$?
    elif [[ -n $monitor_pid ]] && ! kill -0 "$monitor_pid" 2>/dev/null; then
        rc=0
        wait "$monitor_pid" || rc=$?
        if (( rc == 0 )); then
            # The monitor saw a completed Corgi status; only the build is left
            monitor_pid=''
        elif (( rc > 128 && monitor_restarts < 3 )); then
            # Killed by a signal, not a decision to torpedo the build. The monitor only polls, so restarting it is safe
            monitor_restarts=$((monitor_restarts + 1))
            echo "The Corgi status monitor was killed (exit $rc); restarting it ($monitor_restarts/3)"
            start_monitor
        else
            # Aborted, unknown status, or Corgi unreachable. Exiting nonzero fails the Concourse task, which then
            # cleans up its container
            echo "The Corgi status monitor asked this task to stop (exit $rc)"
            stop_build
            exit 1
        fi
    else
        sleep 1
    fi
done

# The build is done: stop the monitor if it is still running
if [[ -n $monitor_pid ]]; then
    kill -TERM -- "-$monitor_pid" 2>/dev/null || kill "$monitor_pid" 2>/dev/null || true
    wait "$monitor_pid" 2>/dev/null || true
fi
exit "$build_rc"
