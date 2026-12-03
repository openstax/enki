#!/bin/bash
# Polls the Corgi API and exits nonzero if the job should be torpedoed (aborted, unknown status, or Corgi unreachable).
# Runs in the background of run_corgi_task.bash, in the same container as the build. See WORKER_STARVATION.md.
job_id=${CORGI_JOB_ID:?CORGI_JOB_ID is not set}
response_file=$(mktemp)
status_code_file=$(mktemp)
subsequent_failures=0
sleep_pid=''
# Stop promptly, and take the sleep with us, so nothing is left holding the task's output open (see the sleep below)
trap '[[ -z $sleep_pid ]] || kill "$sleep_pid" 2>/dev/null; exit 143' TERM
while true; do
    # A failed request (timeout, connection error) must reach the retry logic below, not trip `set -e`
    curl --max-time 10 -w "%{http_code}" -o "$response_file" "$CORGI_API_URL/jobs/$job_id" > "$status_code_file" || true
    timestamp=$(date '+%H:%M:%S')
    status_code="$(cat "$status_code_file")"
    if [[ "$status_code" = "200" ]]; then
        subsequent_failures=0
        current_job_status_id=$(jq -r '.status.id' "$response_file")
        shopt -s extglob
        # The state lists are intentionally extglob patterns, e.g. @(1|2|3)
        # shellcheck disable=SC2254
        case "$current_job_status_id" in
        $PROCESSING_STATES)
            echo "$timestamp | Pipeline running, no intervention needed"
            ;;
        $COMPLETED_STATES)
            echo "$timestamp | Pipeline completed, no intervention needed"
            sleep 1
            exit 0
            ;;
        $ABORTED_STATES)
            echo "$timestamp | Job aborted via UI, torpedoing the build"
            sleep 1
            exit 1
            ;;
        *)
            echo "$timestamp | Unknown job status id ('$current_job_status_id'), torpedoing the build"
            sleep 1
            exit 1
            ;;
        esac
    elif [[ "$((++subsequent_failures))" -gt "2" ]]; then
        echo "$timestamp | Unable to check status code ('$status_code'), torpedoing the build"
        sleep 1
        exit 1
    fi
    # Not a plain `sleep 30`: run_corgi_task.bash kills this script when the build finishes. A plain sleep would be
    # orphaned by that, still holding the task's stdout/stderr open for up to 30s (we suspect Concourse waits for those
    # to close before the task finishes, but have not verified it). Bash also defers traps until a foreground command
    # ends, so the sleep is a background job that `wait` can be interrupted from, letting the TERM trap kill it at once.
    sleep 30 &
    sleep_pid=$!
    wait "$sleep_pid"
    sleep_pid=''
done
