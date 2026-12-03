import json
import os
import sys

from .corgi_api import get_job, update_job
from .utils import msg

# Corgi job status ids (see Status in build-concourse/util.ts)
FAILED = 4
SUCCEEDED = 5
ABORTED = 6
# Reporting these over an ABORTED job would overwrite the abort
OVERWRITES_ABORT = (FAILED, SUCCEEDED)


def _is_overwriting_abort(api_root, id, data):
    """Corgi lets one terminal state replace another. When a job is aborted
    (e.g. from the UI), the pipeline stops the build, which makes the failure
    hooks report FAILED, and a build that finishes just as the abort lands
    reports SUCCEEDED. Neither should overwrite ABORTED."""
    if str(data.get("status_id")) not in [str(s) for s in OVERWRITES_ABORT]:
        return False
    try:
        current_status_id = (get_job(api_root, id).get("status") or {}).get(
            "id"
        )
    except Exception as e:
        # If the lookup fails, report as usual rather than swallow a real
        # failure
        msg("Could not look up the current status of job id {}: {}", id, e)
        return False
    return str(current_status_id) == str(ABORTED)


def out(src_path, in_stream):
    input = json.load(in_stream)
    data = input["params"]

    # Remove the id which represents the path in resource.
    # Keep the rest of the information to update the job.
    id_path = data.pop("id")

    msg("Input: {}", input)

    with open(os.path.join(src_path, id_path)) as infile:
        id = infile.read()

    if _is_overwriting_abort(input["source"]["api_root"], id, data):
        msg(
            "Job id {} is already aborted; not overwriting it with status {}",
            id,
            data.get("status_id"),
        )
        return {"version": {"id": id}}

    artifact_urls = data.get("artifact_urls")
    if artifact_urls:
        with open(os.path.join(src_path, artifact_urls)) as infile:
            data["artifact_urls"] = json.load(infile)

    error_message = data.get("error_message")
    if not error_message:
        error_message_file = data.get("error_message_file")
        if error_message_file:  # pragma: no cover
            full_filepath = os.path.join(src_path, error_message_file)
            with open(full_filepath, errors="replace") as infile:
                error_message_file_data = infile.read()
                data["error_message"] = error_message_file_data
            del data["error_message_file"]

    msg("Params: {}", data)
    msg(f"Updating status of job id {id}")

    github_token = input["source"].get("github_token")
    if not isinstance(github_token, str) or not github_token.strip():
        raise ValueError("github_token is required in the resource source")
    response = update_job(input["source"]["api_root"], id, data, github_token)

    return {"version": {"id": response["id"]}}


def main():  # pragma: no cover
    src_path = sys.argv[1]
    msg("Source dir {}", src_path)
    print(json.dumps(out(src_path, sys.stdin)))
