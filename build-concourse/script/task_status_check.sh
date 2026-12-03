#!/bin/bash
# Polls the Corgi API and exits nonzero if the job should be torpedoed (aborted, unknown status, or Corgi unreachable).
# Runs in the background of run_corgi_task.bash, in the same container as the build. See WORKER_STARVATION.md.
job_id=${CORGI_JOB_ID:?CORGI_JOB_ID is not set}
response_file=$(mktemp)
status_code_file=$(mktemp)
subsequent_failures=0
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
    sleep 30
done
