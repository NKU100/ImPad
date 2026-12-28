import argparse
import os
import sys
import time
from pathlib import Path

from scripts.ci.app_policy import get_policy
from urllib.error import HTTPError
from urllib.request import Request

from scripts.ci.discover_latest_wechat import USER_AGENT, append_github_output, validate_official_apk_url
from scripts.ci.download_url import validate_download_url


from contextlib import contextmanager
from scripts.ci.framework import shared

transfer = shared('download')
MIB, DownloadProgress = transfer.MIB, transfer.DownloadProgress
ApkDigestMismatch, TruncatedDownload = transfer.ApkDigestMismatch, transfer.TruncatedDownload
file_sha256, cache_matches = transfer.file_sha256, transfer.cache_matches
header_metadata, write_metadata = transfer.header_metadata, transfer.write_metadata


def final_url_is_official(url: str, policy, source_url=None) -> bool:
    try:
        validate_official_apk_url(url, policy.official_apk_prefix)
        return True
    except ValueError:
        if policy.app_id == 'qq':
            from scripts.ci.apps.qq.download_policy import valid_download_redirect
            return valid_download_redirect(url, source_url)
        return False


def request_urlopen(request, timeout, allow_external):
    from scripts.ci.apps.qq.download_transport import enabled_for_url, transport
    if enabled_for_url(request.full_url):
        if os.environ.get('APK_DOWNLOAD_DIAGNOSTICS'):
            from scripts.ci.download_diagnostics import DownloadTrace, TracedResponse
            trace = DownloadTrace(request)
            return TracedResponse(transport.open(request, timeout, trace), trace)
        return transport.open(request, timeout)
    return transfer.request_urlopen(request, timeout, allow_external)


def remote_metadata(url: str, policy, *, allow_external=False) -> dict[str, object]:
    if allow_external:
        validate_download_url(url)
    else:
        validate_official_apk_url(url, policy.official_apk_prefix)
    request = Request(url, headers={"User-Agent": USER_AGENT}, method="HEAD")
    try:
        with request_urlopen(request, timeout=30, allow_external=allow_external) as response:
            if response.status != 200:
                raise ValueError(f"Tencent CDN HEAD request returned HTTP {response.status}")
            if allow_external:
                validate_download_url(response.geturl())
            elif not final_url_is_official(response.geturl(), policy, url):
                raise ValueError("Tencent CDN HEAD request redirected outside its official APK directory")
            return header_metadata(response.headers)
    except HTTPError as error:
        if error.code in (405, 501):
            return {"content_length": None, "last_modified": "", "etag": ""}
        raise


def download_candidate(
    url: str, cache_dir: Path, expected_sha256: str, remote: dict[str, object], policy,
    *, allow_external=False,
) -> tuple[Path, str, bool, dict[str, object]]:
    from scripts.ci.apps.qq.download_transport import enabled_for_url, transient, transport
    failover = enabled_for_url(url)
    deadline = time.monotonic() + 900 if failover else None
    for attempt in range(3 if failover else 1):
        try:
            return _download_candidate_once(url, cache_dir, expected_sha256, remote, policy,
                                            allow_external=allow_external, deadline=deadline)
        except Exception as error:
            if not failover or not transient(error) or attempt == 2 or time.monotonic() >= deadline:
                raise
            transport.reject_preferred()
            print(f'QQ APK transfer interrupted ({type(error).__name__}); retrying on another edge '
                  f'({attempt + 2}/3)', file=sys.stderr, flush=True)


def _download_candidate_once(
    url: str,
    cache_dir: Path,
    expected_sha256: str,
    remote: dict[str, object],
    policy,
    *,
    allow_external=False,
    deadline=None,
) -> tuple[Path, str, bool, dict[str, object]]:
    if allow_external:
        validate_download_url(url)
    else:
        validate_official_apk_url(url, policy.official_apk_prefix)
    @contextmanager
    def open_response():
        request = Request(url, headers={"User-Agent": USER_AGENT})
        with request_urlopen(request, timeout=120, allow_external=allow_external) as response:
            if response.status != 200:
                raise ValueError(f"Tencent CDN returned HTTP {response.status}")
            if allow_external:
                validate_download_url(response.geturl())
            elif not final_url_is_official(response.geturl(), policy, url):
                raise ValueError("Tencent CDN download redirected outside its official APK directory")
            yield response

    return transfer.fetch(url, cache_dir, expected_sha256, remote, open_response, deadline=deadline)


def append_report(path: Path, message: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as report:
        report.write(message)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--expected-sha256", default="")
    parser.add_argument("--github-output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    arguments = parser.parse_args()
    policy = get_policy(arguments.app_id)

    try:
        validate_official_apk_url(arguments.url, policy.official_apk_prefix)
        remote = remote_metadata(arguments.url, policy)
        apk_path, actual_sha256, reused, metadata = download_candidate(
            arguments.url,
            arguments.cache_dir,
            arguments.expected_sha256,
            remote,
            policy,
        )
        append_github_output(arguments.github_output, {
            "apk_path": apk_path.as_posix(),
            "apk_sha256": actual_sha256,
            "cache_hit": str(reused).lower(),
        })
        append_report(arguments.report, "## Official candidate download\n\n")
        append_report(arguments.report, f"APK SHA-256: {actual_sha256}\n\n")
        append_report(arguments.report, f"Cache: {'hit' if reused else 'downloaded'}\n\n")
        append_report(arguments.report, f"Content-Length: {metadata.get('content_length')}\n\n")
        append_report(arguments.report, f"Last-Modified: {metadata.get('last_modified') or 'unavailable'}\n\n")
        print(f"Candidate APK SHA-256: {actual_sha256}; cache {'hit' if reused else 'miss'}")
        return 0
    except Exception as error:
        message = f"Official candidate download/cache validation failed: {error}"
        print(message, file=sys.stderr)
        append_report(arguments.report, f"\nDownload or cache validation failed: {error}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
