"""A stand-in for urllib's opener that answers from a script, and a throwaway ASCO_HOME with a real key."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.parse

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name):
    with open(os.path.join(FIXTURES, name)) as file:
        return json.load(file)


class Answer:
    def __init__(self, status=200, body=None, headers=None):
        self.status, self.headers = status, headers or {}
        self.text = json.dumps(body if body is not None else {}).encode()

    def read(self):
        return self.text

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Opener:
    """Called like urllib's opener. `answer(request)` decides each reply; every request is kept."""

    def __init__(self, answer):
        self.answer, self.requests = answer, []

    def __call__(self, request, timeout=None):
        sent = {"method": request.get_method(), "url": request.full_url, "headers": dict(request.header_items()),
                "body": request.data}
        self.requests.append(sent)
        reply = self.answer(sent)
        if reply.status >= 400:
            raise urllib.error.HTTPError(sent["url"], reply.status, "error", reply.headers, io.BytesIO(reply.text))
        return reply

    def json_bodies(self):
        return [json.loads(r["body"]) for r in self.requests if r["body"] and r["body"].startswith(b"{")]


def form(request):
    return dict(urllib.parse.parse_qsl(request["body"].decode()))


class Home(unittest.TestCase):
    """Each test gets an empty ASCO_HOME and an EC key made with openssl, like `asco setup-ads-key`'s."""

    def setUp(self):
        from asco import history
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home)
        self.addCleanup(history.close_all)
        previous = os.environ.get("ASCO_HOME")
        os.environ["ASCO_HOME"] = self.home
        self.addCleanup(lambda: os.environ.__setitem__("ASCO_HOME", previous) if previous else os.environ.pop("ASCO_HOME", None))
        self.key = os.path.join(self.home, "key.pem")
        subprocess.run(["openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout", "-out", self.key],
                       check=True, capture_output=True)

    def write(self, name, text):
        with open(os.path.join(self.home, name), "w") as file:
            file.write(text)

    def ads_account(self):
        return {"name": "team", "client_id": "SEARCHADS.client", "team_id": "SEARCHADS.team", "key_id": "kid",
                "private_key": self.key, "account_id": 1234567}


def run(*argv):
    """`asco <argv>` in-process: (exit code, stdout, stderr)."""
    from asco import cli
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()
