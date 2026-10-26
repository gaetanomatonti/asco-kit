"""The one HTTP call every client makes: JSON in and out, no redirects followed, errors as values."""
import json
import urllib.error
import urllib.parse
import urllib.request


class NoRedirects(urllib.request.HTTPRedirectHandler):
    """urllib follows a redirect with the Authorization header still on it, to any host. None of the
    APIs used here redirect, so a redirect is refused rather than followed."""

    def redirect_request(self, request, fp, code, message, headers, new_url):
        raise RuntimeError(f"{request.full_url} redirected ({code}) to {new_url}: not followed")


def default_opener():
    return urllib.request.build_opener(NoRedirects).open


class Response:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body

    def header(self, name):
        for key, value in self.headers.items():
            if key.lower() == name.lower():
                return value
        return None


def call(opener, method, url, params=None, headers=None, json_body=None, form=None, timeout=60, raw=False, data=None):
    """A Response whose body is the parsed JSON, or with `raw` the bytes of a 200 (a gzipped report) and the
    parsed JSON of anything else (an error). `data`: bytes sent as they are (an asset's part)."""
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    headers = dict(headers or {})
    if json_body is not None:
        data = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json"
    elif form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    request = urllib.request.Request(url, method=method, data=data, headers=headers)
    try:
        with opener(request, timeout=timeout) as response:
            status, response_headers, text = response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        status, response_headers, text = error.code, dict(error.headers or {}), error.read()
    except urllib.error.URLError as error:
        raise RuntimeError(f"{method} {url}: {error.reason}")
    if raw and status == 200:
        return Response(status, response_headers, text)
    try:
        body = json.loads(text) if text else {}
    except ValueError:  # a gateway's HTML page
        body = {"error": {"message": text[:200].decode(errors="replace")}}
    return Response(status, response_headers, body)
