import io
import json
import os
import tempfile

import pytest
import vcr

from corgi_concourse_resource import check, in_, out

DATA_DIR = os.path.join(os.path.realpath(os.path.dirname(__file__)), "data")


def read_file(filepath):
    with open(filepath) as infile:
        return infile.read()


def write_file(filepath, data):
    with open(filepath, "w") as outfile:
        outfile.write(data)


def make_stream(json_obj):
    stream = io.StringIO()
    json.dump(json_obj, stream)
    stream.seek(0)
    return stream


def make_input(version, **kwargs):
    payload = {
        "source": {
            "api_root": "http://localhost/api",
        },
        "version": version,
    }
    payload["source"].update(kwargs)

    return payload


def make_input_stream(version, **kwargs):
    return make_stream(make_input(version, **kwargs))


class TestCheck:
    # This edge case is testing behavior when no previous version exists
    @vcr.use_cassette(
        "tests/cassettes/test_check.yaml", record_mode="new_episode"
    )
    def test_edge_case_queued_jobs(self):
        version = None

        in_stream = make_input_stream(version, status_id=1)
        result = check.check(in_stream)

        assert result == [{"id": "1"}]

    @vcr.use_cassette(
        "tests/cassettes/test_check.yaml", record_mode="new_episode"
    )
    def test_edge_case_queued_no_jobs(self):
        version = None

        in_stream = make_input_stream(version, status_id=999)
        result = check.check(in_stream)

        assert result == []

    @vcr.use_cassette(
        "tests/cassettes/test_check.yaml", record_mode="new_episode"
    )
    @pytest.mark.parametrize(
        "id,result",
        [
            ("1", [{"id": "2"}]),
            ("2", [{"id": "3"}]),
            ("3", []),
        ],
    )
    def test_has_newer_job(self, id, result):
        version = {"id": id}

        in_stream = make_input_stream(version, status_id=1)
        assert check.check(in_stream) == result

    def test_jobs_are_sorted_by_numeric_id(self, monkeypatch):
        jobs = [{"id": "12"}, {"id": "2"}, {"id": "10"}, {"id": "1"}]
        monkeypatch.setattr(check, "get_jobs", lambda api_root, **kwargs: jobs)

        result = check.check(make_input_stream(None, status_id=1))

        assert result == [{"id": "1"}]

    def test_returns_oldest_job_only(self, monkeypatch):
        jobs = [{"id": "12"}, {"id": "2"}, {"id": "10"}]
        monkeypatch.setattr(check, "get_jobs", lambda api_root, **kwargs: jobs)

        result = check.check(make_input_stream({"id": "2"}, status_id=1))

        assert result == [{"id": "10"}]

    @vcr.use_cassette(
        "tests/cassettes/test_check.yaml", record_mode="new_episode"
    )
    def test_check_without_status_id(self):
        version = {"id": 9}

        in_stream = make_input_stream(version)
        result = check.check(in_stream)

        assert result == [version]

    @vcr.use_cassette(
        "tests/cassettes/test_check.yaml", record_mode="new_episode"
    )
    def test_check_when_status_id_is_zero(self):
        version = {"id": 2}

        in_stream = make_input_stream(version, status_id=0)
        result = check.check(in_stream)

        assert result == [version]

    @vcr.use_cassette(
        "tests/cassettes/test_check.yaml", record_mode="new_episode"
    )
    def test_check_without_version_without_status(self):
        payload = make_input(None)
        del payload["version"]

        in_stream = make_stream(payload)
        result = check.check(in_stream)

        assert result == []

    @vcr.use_cassette(
        "tests/cassettes/test_check.yaml", record_mode="new_episode"
    )
    @pytest.mark.parametrize(
        "job_type_id,result",
        [
            (1, []),
            (2, []),
            (3, [{"id": "1"}]),
            (4, [{"id": "2"}]),
            (5, [{"id": "3"}]),
        ],
    )
    def test_check_with_job_type(self, job_type_id, result):
        version = None

        in_stream = make_input_stream(
            version, status_id=1, job_type_id=job_type_id
        )
        assert result == check.check(in_stream)

    @vcr.use_cassette(
        "tests/cassettes/test_check.yaml", record_mode="new_episode"
    )
    @pytest.mark.parametrize(
        "status_id,result",
        [
            (1, [{"id": "1"}]),
            (2, [{"id": "4"}]),
            (3, [{"id": "7"}]),
            (4, [{"id": "10"}]),
            (5, [{"id": "13"}]),
        ],
    )
    def test_check_with_status(self, status_id, result):
        version = None

        in_stream = make_input_stream(version, status_id=status_id)
        assert result == check.check(in_stream)


class TestIn:
    @vcr.use_cassette("tests/cassettes/test_in.yaml")
    def test_resource_files_are_written(self):
        id = "1"
        version = {"version": {"id": id}}
        dest_path = tempfile.mkdtemp()

        in_stream = make_input_stream(version["version"])

        result = in_.in_(dest_path, in_stream)
        assert result == version

        job_id = read_file(os.path.join(dest_path, "id"))
        assert job_id == version["version"]["id"]

        job_json = json.loads(read_file(os.path.join(dest_path, "job.json")))
        expected_json = json.loads(
            read_file(os.path.join(DATA_DIR, "job.json"))
        )
        # Ignore information that is expected to change
        for key in (
            "created_at",
            "updated_at",
            "user",
            "version",
            "books",
            "artifact_urls",
        ):
            job_json[key] = None
        assert job_json == expected_json

        repository = read_file(os.path.join(dest_path, "repo"))
        assert repository == read_file(os.path.join(DATA_DIR, "repo"))

        slugs = read_file(os.path.join(dest_path, "slugs"))
        assert slugs == read_file(os.path.join(DATA_DIR, "slugs"))

        collection_version = read_file(os.path.join(dest_path, "version"))
        assert collection_version == read_file(
            os.path.join(DATA_DIR, "version")
        )


class TestOut:
    @pytest.mark.parametrize(
        "output,result",
        [
            (
                [
                    {"slug": "test1", "url": "something"},
                    {"slug": "test2", "url": "other"},
                ],
                None,
            ),
        ],
    )
    def test_update_job_status_and_url(self, output, result, monkeypatch):
        id = "1"
        src_path = tempfile.mkdtemp()

        if result is None:
            result = output

        id_filepath = os.path.join(src_path, "id")
        artifcat_urls_filepath = os.path.join(src_path, "artifact_urls")

        write_file(id_filepath, id)
        write_file(
            artifcat_urls_filepath,
            output if isinstance(output, str) else json.dumps(output),
        )

        params = {
            "id": "id",
            "artifact_urls": "artifact_urls",
            "status_id": "5",
        }

        payload = make_input(None)
        payload["source"]["github_token"] = "github-token"
        del payload["version"]
        payload["params"] = params

        in_stream = make_stream(payload)

        def test_data(api_root, id, data, github_token=None):
            assert data
            assert id
            assert github_token == "github-token"
            assert "status_id" in data
            assert "artifact_urls" in data
            assert data["artifact_urls"] == result
            return {"id": id}

        # Reporting SUCCEEDED looks up the current status first. Not aborted.
        monkeypatch.setattr(
            "corgi_concourse_resource.out.get_job",
            lambda api_root, id: {"id": id, "status": {"id": 3}},
        )
        monkeypatch.setattr(
            "corgi_concourse_resource.out.update_job", test_data
        )

        assert out.out(src_path, in_stream) == {"version": {"id": "1"}}


class TestOutAbortedJob:
    def _run(self, monkeypatch, status_id, current_status, lookup_fails=False):
        src_path = tempfile.mkdtemp()
        write_file(os.path.join(src_path, "id"), "1")
        payload = make_input(None)
        payload["source"]["github_token"] = "github-token"
        del payload["version"]
        payload["params"] = {"id": "id", "status_id": status_id}

        calls = {"lookups": 0, "updates": 0}

        def fake_get_job(api_root, id):
            calls["lookups"] += 1
            if lookup_fails:
                raise RuntimeError("corgi is down")
            return {"id": id, "status": {"id": current_status}}

        def fake_update_job(api_root, id, data, github_token=None):
            calls["updates"] += 1
            return {"id": id}

        monkeypatch.setattr(
            "corgi_concourse_resource.out.get_job", fake_get_job
        )
        monkeypatch.setattr(
            "corgi_concourse_resource.out.update_job", fake_update_job
        )
        result = out.out(src_path, make_stream(payload))
        return result, calls

    @pytest.mark.parametrize("status_id", [4, 5])
    def test_terminal_status_does_not_overwrite_aborted(
        self, monkeypatch, status_id
    ):
        result, calls = self._run(monkeypatch, status_id, 6)
        assert result == {"version": {"id": "1"}}
        assert calls == {"lookups": 1, "updates": 0}

    @pytest.mark.parametrize("status_id", [4, 5])
    def test_terminal_status_is_reported_when_not_aborted(
        self, monkeypatch, status_id
    ):
        _, calls = self._run(monkeypatch, status_id, 3)
        assert calls == {"lookups": 1, "updates": 1}

    @pytest.mark.parametrize("status_id", [4, 5])
    def test_terminal_status_is_reported_when_the_lookup_fails(
        self, monkeypatch, status_id
    ):
        _, calls = self._run(monkeypatch, status_id, 6, lookup_fails=True)
        assert calls == {"lookups": 1, "updates": 1}

    @pytest.mark.parametrize("status_id", [2, 3, 6])
    def test_other_statuses_are_reported_without_a_lookup(
        self, monkeypatch, status_id
    ):
        _, calls = self._run(monkeypatch, status_id, 6)
        assert calls == {"lookups": 0, "updates": 1}
