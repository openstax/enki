from urllib.parse import urlencode

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .utils import msg


def build_url(api_root, *args, **kwargs):
    parts = [api_root]
    parts.extend(args)
    url = "/".join(str(p) for p in parts)
    if kwargs:
        return "?".join((url, urlencode(kwargs)))
    return url


class TimeoutHTTPAdapter(HTTPAdapter):
    def __init__(self, *args, timeout=None, **kwargs):
        self.timeout = timeout if timeout is not None else (5, 30)
        super().__init__(*args, **kwargs)

    def send(
        self,
        request,
        stream=False,
        timeout=None,
        verify=True,
        cert=None,
        proxies=None,
    ):
        if timeout is None:
            timeout = self.timeout
        return super().send(
            request,
            stream=stream,
            timeout=timeout,
            verify=verify,
            cert=cert,
            proxies=proxies,
        )


def create_session(
    total=5,
    backoff_factor=1,
    status_forcelist=None,
    allowed_methods=None,
    respect_retry_after_header=True,
    timeout=None,
) -> requests.Session:
    if status_forcelist is None:
        status_forcelist = [429, 500, 502, 503, 504]
    if allowed_methods is None:
        allowed_methods = ["GET", "HEAD", "OPTIONS"]
    retry = Retry(
        total=total,
        backoff_factor=backoff_factor,
        status_forcelist=status_forcelist,
        allowed_methods=allowed_methods,
        respect_retry_after_header=respect_retry_after_header,
    )
    session = requests.Session()
    session.mount(
        "https://", TimeoutHTTPAdapter(max_retries=retry, timeout=timeout)
    )
    session.mount(
        "http://", TimeoutHTTPAdapter(max_retries=retry, timeout=timeout)
    )
    return session


def get_jobs(api_root, **kwargs):
    with create_session() as session:
        url = build_url(api_root, "jobs", "check", **kwargs)
        response = session.get(url)
        msg(response.text)
        return response.json()


def get_job(api_root, job_id):
    with create_session() as session:
        url = build_url(api_root, "jobs", job_id)
        response = session.get(url)
        msg(response.text)
        return response.json()


def update_job(api_root, job_id, data, github_token):
    url = build_url(api_root, "jobs", job_id)
    if not isinstance(github_token, str) or not github_token.strip():
        raise ValueError("github_token must be a non-empty string")
    github_token = github_token.strip()
    with create_session() as session:
        login_url = build_url(api_root, "auth", "token-login")
        login_response = session.get(
            login_url,
            headers={"Authorization": f"Bearer {github_token}"},
        )
        login_response.raise_for_status()
        if not session.cookies.get("session"):
            raise RuntimeError("CORGI token login did not set a session cookie")

        response = session.put(url, json=data)
        msg(response.text)
        response.raise_for_status()
        return response.json()
