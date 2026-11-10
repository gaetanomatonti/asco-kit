"""asco/packs.py and `asco packs` without the network: App Store Connect's background assets shaped like Apple's guide
("Uploading and versioning Apple hosted background assets", read on 2026-11-10): a pack's record, versions numbered by
App Store Connect, reserve-upload-commit of the archive, and the releases a version gets."""
import hashlib
import json
import os
import subprocess
import unittest
import urllib.parse
from unittest import mock

from asco import asc, packs
from support import Answer, Home, Opener, run

ACME = 9876543210


def archive(folder, manifest, name="Content.aar"):
    """An asset pack archive like `ba-package`'s: Manifest.json and the files, made with macOS's `aa`."""
    source = os.path.join(folder, "pack")
    os.makedirs(os.path.join(source, "Contents"), exist_ok=True)
    with open(os.path.join(source, "Manifest.json"), "w") as file:
        json.dump(manifest, file)
    with open(os.path.join(source, "Contents", "questions.json"), "w") as file:
        file.write('{"items": ["' + "x" * 40 + '"]}')
    path = os.path.join(folder, name)
    subprocess.run(["aa", "archive", "-d", source, "-o", path], check=True, capture_output=True)
    return path


MANIFEST = {"assetPackID": "GameContent", "downloadPolicy": {"prefetch": {"installationEventTypes": ["firstInstallation"]}},
            "fileSelectors": [{"filePattern": "*.json"}], "platforms": ["iOS"]}


class Connect:
    """Answers the requests packs.py makes, keeps packs and versions, and records every request (the Opener)."""

    def __init__(self):
        self.packs = {"ba-1": {"type": "backgroundAssets", "id": "ba-1", "attributes": {
            "assetPackIdentifier": "Levels", "archived": False, "usedBytes": 1200, "createdDate": "2026-11-01T10:00:00Z"}}}
        self.versions = {"ba-1": [self.version("bav-1", "1", "COMPLETE", internal="SUPERSEDED", store="READY_FOR_DISTRIBUTION"),
                                  self.version("bav-2", "2", "COMPLETE", internal="READY_FOR_TESTING")]}
        self.processing = 1  # reads of a new version that still say PROCESSING
        self.opener = Opener(self.answer)

    @staticmethod
    def version(id, number, state, internal=None, store=None):
        links = {}
        if internal:
            links["internalBetaRelease"] = {"data": {"type": "backgroundAssetVersionInternalBetaReleases", "id": f"{id}-i"}}
        if store:
            links["appStoreRelease"] = {"data": {"type": "backgroundAssetVersionAppStoreReleases", "id": f"{id}-s"}}
        return {"type": "backgroundAssetVersions", "id": id, "relationships": links, "releases": (internal, store),
                "attributes": {"version": number, "state": state, "createdDate": "2026-11-02T09:30:00Z", "platforms": ["IOS"]}}

    def included(self, items):
        found = []
        for item in items:
            internal, store = item["releases"]
            if internal:
                found.append({"type": "backgroundAssetVersionInternalBetaReleases", "id": f"{item['id']}-i",
                              "attributes": {"state": internal}})
            if store:
                found.append({"type": "backgroundAssetVersionAppStoreReleases", "id": f"{item['id']}-s",
                              "attributes": {"state": store}})
        return found

    def shown(self, item):
        return {k: v for k, v in item.items() if k != "releases"}

    def answer(self, request):
        method, url = request["method"], urllib.parse.urlsplit(request["url"])
        path, query = url.path, dict(urllib.parse.parse_qsl(url.query))
        body = json.loads(request["body"]) if request["body"] and request["body"].startswith(b"{") else None
        if url.hostname.endswith("blobstore.apple.com"):
            return Answer(200)
        if method == "GET" and path == f"/v1/apps/{ACME}/backgroundAssets":
            wanted = query.get("filter[assetPackIdentifier]")
            return Answer(200, {"data": [p for p in self.packs.values()
                                         if not wanted or p["attributes"]["assetPackIdentifier"] == wanted]})
        if method == "GET" and path.startswith("/v1/backgroundAssets/") and path.endswith("/versions"):
            items = self.versions[path.split("/")[3]]
            return Answer(200, {"data": [self.shown(i) for i in items], "included": self.included(items)})
        if method == "GET" and path.startswith("/v1/backgroundAssetVersions/"):
            item = next(i for found in self.versions.values() for i in found if i["id"] == path.rsplit("/", 1)[1])
            if item["attributes"]["state"] == "PROCESSING":
                if self.processing:
                    self.processing -= 1
                else:
                    item["attributes"]["state"], item["releases"] = "COMPLETE", ("READY_FOR_TESTING", None)
                    item["relationships"]["internalBetaRelease"] = {"data": {
                        "type": "backgroundAssetVersionInternalBetaReleases", "id": f"{item['id']}-i"}}
            return Answer(200, {"data": self.shown(item), "included": self.included([item])})
        if method == "POST" and path == "/v1/backgroundAssets":
            new = {"type": "backgroundAssets", "id": "ba-new", "attributes": {
                "assetPackIdentifier": body["data"]["attributes"]["assetPackIdentifier"], "archived": False}}
            self.packs["ba-new"], self.versions["ba-new"] = new, []
            return Answer(201, {"data": new})
        if method == "POST" and path == "/v1/backgroundAssetVersions":
            pack = body["data"]["relationships"]["backgroundAsset"]["data"]["id"]
            number = str(len(self.versions[pack]) + 1)
            new = self.version(f"bav-new-{number}", number, "AWAITING_UPLOAD")
            self.versions[pack].append(new)
            return Answer(201, {"data": self.shown(new)})
        if method == "POST" and path == "/v1/backgroundAssetUploadFiles":
            size = body["data"]["attributes"]["fileSize"]
            return Answer(201, {"data": {"type": "backgroundAssetUploadFiles", "id": "file-1", "attributes": {
                **body["data"]["attributes"], "uploadOperations": [
                    {"method": "PUT", "url": f"https://store-042.blobstore.apple.com/part{n}", "offset": n * 100,
                     "length": min(100, size - n * 100), "requestHeaders": [{"name": "Content-Type",
                                                                             "value": "application/octet-stream"}]}
                    for n in range((size + 99) // 100)]}}})
        if method == "PATCH" and path == "/v1/backgroundAssetUploadFiles/file-1":
            for found in self.versions.values():
                for item in found:
                    if item["attributes"]["state"] == "AWAITING_UPLOAD":
                        item["attributes"]["state"] = "PROCESSING"
            return Answer(200, {"data": {"type": "backgroundAssetUploadFiles", "id": "file-1"}})
        return Answer(405, {"errors": [{"title": "Not allowed", "detail": f"{method} {path}"}]})

    def writes(self):
        return [(r["method"], urllib.parse.urlsplit(r["url"]).path) for r in self.opener.requests
                if r["method"] != "GET" and "blobstore" not in r["url"]]


class Packs(Home):
    def setUp(self):
        super().setUp()
        self.connect = Connect()

    def client(self, allow=()):
        return asc.Connect({"key_id": "k", "issuer_id": "i", "private_key": self.key}, self.connect.opener,
                           sleep=lambda seconds: None, allow=allow)


class Reading(Packs):
    def test_versions_newest_first_with_where_each_is_released(self):
        found = packs.packs(self.client(), ACME)
        self.assertEqual([(p["id"], p["pack"], p["bytes"]) for p in found], [("ba-1", "Levels", 1200)])
        rows = packs.versions(self.client(), "ba-1")
        self.assertEqual([(r["version"], r["internal"], r["appStore"]) for r in rows],
                         [("2", "READY_FOR_TESTING", None), ("1", "SUPERSEDED", "READY_FOR_DISTRIBUTION")])

    def test_the_manifest_comes_out_of_the_archive(self):
        path = archive(self.home, MANIFEST)
        self.assertEqual(packs.manifest_of(path)["assetPackID"], "GameContent")
        with self.assertRaises(RuntimeError):
            packs.manifest_of(os.path.join(self.home, "Content.zip"))

    def test_the_check_refuses_what_app_store_connect_would(self):
        self.assertEqual(packs.check(MANIFEST), [])
        problems = packs.check({**MANIFEST, "assetPackID": "game.content", "userInfo": {}, "platforms": []})
        self.assertEqual(len(problems), 3)


class Upload(Packs):
    def test_a_new_pack_gets_its_record_a_version_and_the_archive(self):
        path = archive(self.home, MANIFEST)
        pack, row = packs.upload(self.client(asc.PACKS), ACME, path, MANIFEST)
        self.assertEqual((pack["pack"], row["version"], row["state"], row["internal"]),
                         ("GameContent", "1", "COMPLETE", "READY_FOR_TESTING"))
        self.assertEqual(self.connect.writes(), [("POST", "/v1/backgroundAssets"), ("POST", "/v1/backgroundAssetVersions"),
                                                 ("POST", "/v1/backgroundAssetUploadFiles"),
                                                 ("PATCH", "/v1/backgroundAssetUploadFiles/file-1")])
        bodies = {urllib.parse.urlsplit(r["url"]).path: json.loads(r["body"]) for r in self.connect.opener.requests
                  if r["method"] in ("POST", "PATCH") and "blobstore" not in r["url"]}
        self.assertEqual(bodies["/v1/backgroundAssets"]["data"]["relationships"]["app"]["data"]["id"], str(ACME))
        reserve = bodies["/v1/backgroundAssetUploadFiles"]["data"]
        self.assertEqual(reserve["attributes"], {"assetType": "ASSET", "fileName": "Content.aar",
                                                 "fileSize": os.path.getsize(path)})
        self.assertEqual(reserve["relationships"]["backgroundAssetVersion"]["data"]["id"], "bav-new-1")
        with open(path, "rb") as file:
            data = file.read()
        parts = [r for r in self.connect.opener.requests if "blobstore" in r["url"]]
        self.assertEqual(b"".join(r["body"] for r in parts), data)
        self.assertTrue(all("Authorization" not in r["headers"] for r in parts))
        commit = bodies["/v1/backgroundAssetUploadFiles/file-1"]["data"]["attributes"]
        self.assertEqual(commit, {"uploaded": True, "sourceFileChecksums": {
            "file": {"hash": hashlib.md5(data).hexdigest(), "algorithm": "MD5"}}})

    def test_a_known_pack_only_gets_a_new_version(self):
        manifest = {**MANIFEST, "assetPackID": "Levels"}
        path = archive(self.home, manifest)
        pack, row = packs.upload(self.client(asc.PACKS), ACME, path, manifest)
        self.assertEqual((pack["id"], row["version"]), ("ba-1", "3"))
        self.assertNotIn(("POST", "/v1/backgroundAssets"), self.connect.writes())

    def test_processing_that_outlasts_the_wait_is_reported_as_it_is(self):
        self.connect.processing = 100
        path = archive(self.home, MANIFEST)
        _, row = packs.upload(self.client(asc.PACKS), ACME, path, MANIFEST, wait=30)
        self.assertEqual(row["state"], "PROCESSING")

    def test_the_packs_client_writes_nothing_else(self):
        client = self.client(asc.PACKS)
        for method, path in (("PATCH", "v1/backgroundAssets/ba-1"), ("DELETE", "v1/backgroundAssetVersions/bav-1"),
                             ("POST", "v1/reviewSubmissions"), ("POST", "v1/betaAppReviewSubmissions")):
            with self.assertRaises(asc.WriteRefused):
                client.call(method, path, body={})


class Command(Home):
    def setUp(self):
        super().setUp()
        self.write("apps.toml", f'[acme]\nid = {ACME}\naccount = "team"\ncountries = ["IT"]\n')
        self.write("accounts.toml", f'[team.developer]\nkey_id = "k"\nissuer_id = "i"\nprivate_key = "{self.key}"\n')
        self.connect = Connect()
        self.enterContext(mock.patch("asco.http.default_opener", lambda: self.connect.opener))

    def test_list(self):
        code, out, err = run("packs", "list", "acme")
        self.assertEqual(code, 0, err)
        self.assertIn("Levels, 1,200 bytes", out)
        self.assertIn("READY_FOR_DISTRIBUTION", out)
        code, out, err = run("packs", "list", "acme", "--json")
        self.assertEqual([v["version"] for v in json.loads(out)[0]["versions"]], ["2", "1"])

    def test_upload_is_a_dry_run_without_apply(self):
        path = archive(self.home, {**MANIFEST, "assetPackID": "Levels"})
        code, out, err = run("packs", "upload", "acme", path)
        self.assertEqual(code, 0, err)
        self.assertIn("'Levels'", out)
        self.assertIn("a new version after 2 (COMPLETE)", out)
        self.assertIn("dry run", out)
        self.assertEqual(self.connect.writes(), [])

    def test_a_bad_manifest_stops_the_upload(self):
        path = archive(self.home, {**MANIFEST, "assetPackID": "game.content"})
        code, out, err = run("packs", "upload", "acme", path, "--apply")
        self.assertEqual(code, 2)
        self.assertIn("only letters, digits and hyphens", out)
        self.assertEqual(self.connect.writes(), [])

    def test_apply_needs_the_app_manager_key(self):
        path = archive(self.home, MANIFEST)
        code, _, err = run("packs", "upload", "acme", path, "--apply")
        self.assertEqual(code, 2)
        self.assertIn("no App Manager key", err)
        self.assertEqual(self.connect.writes(), [])


if __name__ == "__main__":
    unittest.main()
