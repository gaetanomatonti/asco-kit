"""asco/assets.py and `asco assets` without the network: an App Asset Library shaped like Apple's guides' examples
(developer.apple.com, "Uploading and managing image assets" and "Placing assets on your App Store surfaces", read on
2026-10-26): reserve-upload-commit, placements on version and custom product page localizations, ordering requests.
The reference data is cut from a real app's on 2026-10-26 (placementTypes, features and a 9:16 range spec as Apple gives
them), as are placements' ACTIVE state on a live version."""
import json
import os
import struct
import unittest
import urllib.parse
from unittest import mock

from asco import asc, assets
from support import Answer, Home, Opener, run

ACME = 9876543210
GROUP = "IPHONE_DYNAMIC_ISLAND_LARGE_PROFILE"
SPEC = {"specId": "f56c777c", "shortName": "i1290x2796a0",
        "dimensions": {"minWidth": 1290, "maxWidth": 1290, "minHeight": 2796, "maxHeight": 2796},
        "compatiblePlacementTypes": ["APP_SCREENSHOT", "IMESSAGE_APP_SCREENSHOT"],
        "fileExtensions": [".jpg", ".jpeg", ".png"], "maxFileSize": 524288000}
EVENT = {"specId": "d32a2525", "shortName": "i9x16w1080~2160a0", "aspectRatio": "9:16",
         "dimensions": {"minWidth": 1080, "maxWidth": 2160, "minHeight": 1920, "maxHeight": 3840},
         "compatiblePlacementTypes": ["EVENT_DETAILS_PAGE_ASSET"], "fileExtensions": [".jpg", ".jpeg", ".png"],
         "maxFileSize": 524288000}
TYPES = [{"placementTypeId": "EVENT_DETAILS_PAGE_ASSET", "acceptsAssetCategories": ["CREATIVE_ASSETS"],
          "specMappings": [{"placementGroupId": "DEFAULT_PROFILE", "specs": ["d32a2525"]}]},
         {"placementTypeId": "APP_SCREENSHOT", "acceptsAssetCategories": ["APP_SCREENSHOTS_AND_PREVIEWS"],
          "specMappings": [{"placementGroupId": GROUP, "specs": ["f56c777c"]},
                           {"placementGroupId": "IPAD_13_PROFILE", "specs": ["ipad"]}]},
         {"placementTypeId": "IMESSAGE_APP_SCREENSHOT", "acceptsAssetCategories": ["APP_SCREENSHOTS_AND_PREVIEWS"],
          "specMappings": [{"placementGroupId": "IMESSAGE_" + GROUP, "specs": ["f56c777c"]}]},
         {"placementTypeId": "PRODUCT_PAGE_HEADER_ASSET", "acceptsAssetCategories": ["CREATIVE_ASSETS"], "specMappings": []}]
FEATURES = [{"featureId": feature, "placementPolicies": [
    {"placementType": "APP_SCREENSHOT", "groupLimits": [{"groupIds": [GROUP, "IPAD_13_PROFILE"], "maxCount": limit}]},
    {"placementType": "PRODUCT_PAGE_HEADER_ASSET", "groupLimits": [{"groupIds": ["DEFAULT_PROFILE"], "maxCount": 1}]}]}
    for feature, limit in (("APP_STORE_VERSIONS", 10), ("CUSTOM_PRODUCT_PAGES", 3))]


def png(path, width, height):
    with open(path, "wb") as file:
        file.write(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height)
                   + b"\x08\x06\x00\x00\x00" + b"\x00" * 64)


def image(id, name, state="PREPARE_FOR_SUBMISSION", category="APP_SCREENSHOTS_AND_PREVIEWS"):
    return {"type": "appAssetLibraryImages", "id": id, "attributes": {
        "fileName": f"{id}.png", "referenceName": name, "category": category, "state": state,
        "createdDate": "2026-10-20T10:00:00Z", "specId": "f56c777c" if state != "AWAITING_UPLOAD" else None,
        "imageAsset": {"templateUrl": "https://is1.mzstatic.com/{w}x{h}bb.{f}", "width": 1290, "height": 2796}}}


class Library:
    """Answers the requests assets.py makes, keeps its placements, and records every request (the Opener)."""

    def __init__(self):
        self.images = {i["id"]: i for i in (image("img-menu", "Menu"), image("img-toppings", "Toppings", "APPROVED"),
                                             image("img-broken", "Broken", "FAILED"))}
        self.videos = {"vid-1": {"type": "appAssetLibraryVideos", "id": "vid-1", "attributes": {
            "fileName": "preview.mp4", "referenceName": "Preview", "category": "APP_SCREENSHOTS_AND_PREVIEWS",
            "state": "PREPARE_FOR_SUBMISSION", "createdDate": "2026-10-21T10:00:00Z"}}}
        # localization id → [placement], in display order
        self.placements = {"text-en-US": [self.placement("p1", "img-menu"), self.placement("p2", "img-toppings")],
                           "text-it": [self.placement("p3", "img-menu")], "page-en-US": []}
        self.created = 0
        self.prepared = True  # whether the app has a version in Prepare for Submission
        self.opener = Opener(self.answer)

    def placement(self, id, asset, kind="image", placement_type="APP_SCREENSHOT"):
        return {"type": "appAssetLibraryPlacements", "id": id, "attributes": {
            "placementType": placement_type, "placementGroup": GROUP, "state": "PARENT_PREPARE_FOR_SUBMISSION"},
            "relationships": {kind: {"data": {"type": assets.KINDS[kind], "id": asset}}}}

    def answer(self, request):
        method, url = request["method"], urllib.parse.urlsplit(request["url"])
        path, query = url.path, dict(urllib.parse.parse_qsl(url.query))
        body = json.loads(request["body"]) if request["body"] and request["body"].startswith(b"{") else None
        if url.hostname.endswith("blobstore.apple.com"):
            return Answer(200)
        if method == "GET":
            return self.read(path, query)
        if method == "POST" and path in ("/v1/appAssetLibraryImages", "/v1/appAssetLibraryVideos"):
            attributes = body["data"]["attributes"]
            item = image("img-new", attributes.get("referenceName"), "AWAITING_UPLOAD")
            item["attributes"].update(attributes, imageAsset=None, uploadOperations=[
                {"method": "PUT", "url": f"https://store-030.blobstore.apple.com/part{n}", "offset": n * 10,
                 "length": min(10, attributes["fileSize"] - n * 10),
                 "requestHeaders": [{"name": "Content-Type", "value": "image/png"}]}
                for n in range((attributes["fileSize"] + 9) // 10)])
            self.images["img-new"] = item
            return Answer(201, {"data": item})
        if method == "PATCH" and path == "/v1/appAssetLibraryImages/img-new":
            # Committed: App Store Connect processes it before the next read.
            self.images["img-new"] = {**image("img-new", "New"), "attributes": {
                **image("img-new", "New")["attributes"], **{k: v for k, v in self.images["img-new"]["attributes"].items()
                                                         if k in ("fileName", "referenceName")}}}
            return Answer(200, {"data": self.images["img-new"]})
        if method == "POST" and path == "/v1/appAssetLibraryPlacements":
            relationships = body["data"]["relationships"]
            localization = next(v["data"]["id"] for k, v in relationships.items() if k.endswith("Localization"))
            kind = "image" if "image" in relationships else "video"
            self.created += 1
            new = self.placement(f"new-{self.created}", relationships[kind]["data"]["id"], kind,
                                 body["data"]["attributes"]["placementType"])
            self.placements[localization].append(new)
            return Answer(201, {"data": new})
        if method == "DELETE" and path.startswith("/v1/appAssetLibraryPlacements/"):
            gone = path.rsplit("/", 1)[1]
            for found in self.placements.values():
                found[:] = [p for p in found if p["id"] != gone]
            return Answer(204)
        if method == "POST" and path == "/v1/appAssetLibraryPlacementOrderingRequests":
            relationships = body["data"]["relationships"]
            localization = next(v["data"]["id"] for k, v in relationships.items() if k.endswith("Localization"))
            by_id = {p["id"]: p for p in self.placements[localization]}
            self.placements[localization] = [by_id[d["id"]] for d in relationships["orderedPlacements"]["data"]]
            return Answer(201, {"data": {"type": "appAssetLibraryPlacementOrderingRequests", "id": "o1"}})
        return Answer(405, {"errors": [{"title": "Not allowed", "detail": f"{method} {path}"}]})

    def read(self, path, query):
        if path == f"/v1/apps/{ACME}/assetLibrary":
            return Answer(200, {"data": {"type": "appAssetLibraries", "id": "lib-1"}})
        if path == "/v1/appAssetLibraries/lib-1/images":
            return Answer(200, {"data": [i for i in self.images.values()]})
        if path == "/v1/appAssetLibraries/lib-1/videos":
            return Answer(200, {"data": list(self.videos.values())})
        if path.startswith("/v1/appAssetLibraryImages/"):
            return Answer(200, {"data": self.images[path.rsplit("/", 1)[1]]})
        if path == "/v1/appAssetLibraryRefData":
            return Answer(200, {"data": [{"type": "appAssetLibraryRefData", "id": "ref", "attributes": {
                "imageSpecs": [EVENT, SPEC], "placementTypes": TYPES, "features": FEATURES,
                "placementProfileGroups": [{"placementProfileGroupId": GROUP, "platform": "APP_STORE",
                                            "displayClassId": "IPHONE_69"}]}}]})
        if path == f"/v1/apps/{ACME}/appStoreVersions":
            versions = [{"type": "appStoreVersions", "id": "version-1", "attributes": {
                         "versionString": "1.2.0", "appStoreState": "PREPARE_FOR_SUBMISSION"}},
                        {"type": "appStoreVersions", "id": "version-0", "attributes": {
                         "versionString": "1.1.0", "appStoreState": "READY_FOR_SALE"}}]
            return Answer(200, {"data": versions if self.prepared else versions[1:]})
        if path.startswith("/v1/appStoreVersions/") and path.endswith("/appStoreVersionLocalizations"):
            return Answer(200, {"data": [{"type": "appStoreVersionLocalizations", "id": f"text-{l}",
                                          "attributes": {"locale": l}} for l in ("en-US", "it")]})
        if path == f"/v1/apps/{ACME}/appCustomProductPages":
            return Answer(200, {"data": [{"type": "appCustomProductPages", "id": "cpp-1", "attributes": {"name": "Autumn"}}]})
        if path == "/v1/appCustomProductPages/cpp-1/appCustomProductPageVersions":
            return Answer(200, {"data": [
                {"type": "appCustomProductPageVersions", "id": "cppv-0", "attributes": {"state": "APPROVED"}},
                {"type": "appCustomProductPageVersions", "id": "cppv-1", "attributes": {"state": "PREPARE_FOR_SUBMISSION"}}]})
        if path == "/v1/appCustomProductPageVersions/cppv-1/appCustomProductPageLocalizations":
            return Answer(200, {"data": [{"type": "appCustomProductPageLocalizations", "id": "page-en-US",
                                          "attributes": {"locale": "en-US"}}]})
        if path.endswith("/placements"):
            found = self.placements[path.split("/")[-2]]
            assert query["sort"] == "placementGroupPosition"
            shown = {(r["type"], r["id"]) for p in found for r in (d["data"] for d in p["relationships"].values())}
            included = [(self.images if kind == assets.KINDS["image"] else self.videos)[id] for kind, id in sorted(shown)]
            return Answer(200, {"data": found, "included": included})
        return Answer(404, {"errors": [{"title": "Not found", "detail": path}]})

    def writes(self):
        return [(r["method"], urllib.parse.urlsplit(r["url"]).path) for r in self.opener.requests if r["method"] != "GET"]


class Assets(Home):
    def setUp(self):
        super().setUp()
        self.library = Library()

    def client(self, allow=()):
        return asc.Connect({"key_id": "k", "issuer_id": "i", "private_key": self.key}, self.library.opener,
                           sleep=lambda seconds: None, allow=allow)

    def surface(self, page=None):
        reader = self.client()
        return reader, assets.surface(reader, ACME, page), assets.assets(reader, "lib-1")


class Reading(Assets):
    def test_lists_images_and_videos_with_their_state_and_size(self):
        found = assets.assets(self.client(), assets.library(self.client(), ACME))
        self.assertEqual([(a["id"], a["kind"], a["state"]) for a in found], [
            ("img-menu", "image", "PREPARE_FOR_SUBMISSION"), ("img-toppings", "image", "APPROVED"),
            ("img-broken", "image", "FAILED"), ("vid-1", "video", "PREPARE_FOR_SUBMISSION")])
        self.assertEqual((found[0]["name"], found[0]["size"], found[3]["size"]), ("Menu", "1290x2796", ""))

    def test_placements_of_the_version_being_prepared_in_order(self):
        reader, where, _ = self.surface()
        self.assertEqual((where["label"], where["locales"]), ("version 1.2.0", {"en-US": "text-en-US", "it": "text-it"}))
        found = assets.placements(reader, where)
        self.assertEqual([(p["locale"], p["id"], p["position"], p["name"], p["kind"]) for p in found], [
            ("en-US", "p1", 1, "Menu", "image"), ("en-US", "p2", 2, "Toppings", "image"), ("it", "p3", 1, "Menu", "image")])
        self.assertEqual([p["id"] for p in assets.placements(reader, where, ["it"])], ["p3"])

    def test_a_custom_product_page_by_name_uses_its_version_being_prepared(self):
        _, where, _ = self.surface("autumn")
        self.assertEqual((where["kind"], where["relationship"], where["locales"]),
                         ("appCustomProductPageLocalizations", "appCustomProductPageLocalization", {"en-US": "page-en-US"}))
        with self.assertRaises(RuntimeError) as raised:
            self.surface("Spring")
        self.assertIn("Autumn", str(raised.exception))

    def test_dimensions_of_png_and_jpeg(self):
        path = os.path.join(self.home, "a.png")
        png(path, 1290, 2796)
        self.assertEqual(assets.dimensions(path), (1290, 2796))
        jpeg = os.path.join(self.home, "a.jpg")
        with open(jpeg, "wb") as file:  # SOI, an APP0 of 16 bytes, then a baseline SOF0
            file.write(b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 16) + b"\x00" * 14
                       + b"\xff\xc0" + struct.pack(">HBHH", 17, 8, 2796, 1290) + b"\x00" * 16)
        self.assertEqual(assets.dimensions(jpeg), (1290, 2796))


class Upload(Assets):
    def test_the_check_matches_files_to_specifications_before_any_upload(self):
        right, wrong = os.path.join(self.home, "menu.png"), os.path.join(self.home, "small.png")
        png(right, 1290, 2796)
        png(wrong, 100, 100)
        plan = assets.check_upload(self.client(), [right, wrong], "APP_SCREENSHOTS_AND_PREVIEWS")
        self.assertEqual(plan[0]["specs"], [f"i1290x2796a0: APP_SCREENSHOT on {GROUP}; "
                                            f"IMESSAGE_APP_SCREENSHOT on IMESSAGE_{GROUP}"])
        self.assertIsNone(plan[0]["problem"])
        self.assertIn("100x100", plan[1]["problem"])
        self.assertEqual(self.library.writes(), [])
        with self.assertRaises(RuntimeError):
            assets.check_upload(self.client(), [os.path.join(self.home, "notes.txt")], "CREATIVE_ASSETS")

    def test_a_range_spec_wants_its_aspect_ratio_and_the_category_counts(self):
        # 1320x2868 sits in the 9:16 event spec's range of sizes but isn't 9:16 (a real 6.9" shot, 2026-10-26).
        shot, event = os.path.join(self.home, "shot.png"), os.path.join(self.home, "event.png")
        png(shot, 1320, 2868)
        png(event, 1080, 1920)
        creative = assets.check_upload(self.client(), [shot, event], "CREATIVE_ASSETS")
        self.assertIn("no CREATIVE_ASSETS specification", creative[0]["problem"])
        self.assertEqual(creative[1]["specs"], ["i9x16w1080~2160a0: EVENT_DETAILS_PAGE_ASSET on DEFAULT_PROFILE"])
        self.assertIsNotNone(assets.check_upload(self.client(), [event], "APP_SCREENSHOTS_AND_PREVIEWS")[0]["problem"])

    def test_reserve_upload_commit_and_wait_for_processing(self):
        path = os.path.join(self.home, "menu.png")
        png(path, 1290, 2796)
        found = assets.upload(self.client(asc.ASSETS), "lib-1", path, "APP_SCREENSHOTS_AND_PREVIEWS", "Menu, fall")
        self.assertEqual((found["id"], found["state"], found["size"]), ("img-new", "PREPARE_FOR_SUBMISSION", "1290x2796"))
        requests = self.library.opener.requests
        reserve = json.loads(requests[0]["body"])["data"]
        self.assertEqual(reserve["attributes"], {"fileName": "menu.png", "fileSize": os.path.getsize(path),
                                                 "category": "APP_SCREENSHOTS_AND_PREVIEWS", "referenceName": "Menu, fall"})
        self.assertEqual(reserve["relationships"]["assetLibrary"]["data"]["id"], "lib-1")
        parts = [r for r in requests if r["method"] == "PUT"]
        with open(path, "rb") as file:
            self.assertEqual(b"".join(r["body"] for r in parts), file.read())
        # Apple's blob store gets the bytes, never the token.
        self.assertTrue(all("Authorization" not in r["headers"] for r in parts))
        self.assertEqual(parts[0]["headers"]["Content-type"], "image/png")
        commit = next(r for r in requests if r["method"] == "PATCH")
        self.assertEqual(json.loads(commit["body"])["data"]["attributes"], {"uploaded": True})

    def test_upload_operations_go_only_to_apple(self):
        with self.assertRaises(RuntimeError):
            assets.put(self.client(), {"method": "PUT", "url": "https://example.com/part", "length": 1}, b"x")
        with self.assertRaises(RuntimeError):
            assets.put(self.client(), {"method": "PUT", "url": "http://store.blobstore.apple.com/part", "length": 1}, b"x")
        self.assertEqual(self.library.opener.requests, [])


class Place(Assets):
    def test_a_dry_run_says_what_it_would_place_and_sends_nothing(self):
        reader, where, found = self.surface()
        lines = assets.place(reader, None, where, found, ["img-toppings"], "APP_SCREENSHOT", GROUP, ["it"])
        self.assertEqual(lines, [f"version 1.2.0 it APP_SCREENSHOT {GROUP}: + Toppings"])
        self.assertEqual(self.library.writes(), [])

    def test_places_each_asset_on_each_locale(self):
        reader, where, found = self.surface()
        assets.place(reader, self.client(asc.ASSETS), where, found, ["img-toppings", "vid-1"], "APP_SCREENSHOT", GROUP)
        self.assertEqual(self.library.writes(), [("POST", "/v1/appAssetLibraryPlacements")] * 4)
        bodies = self.library.opener.json_bodies()
        self.assertEqual(bodies[0]["data"]["relationships"], {
            "image": {"data": {"type": "appAssetLibraryImages", "id": "img-toppings"}},
            "appStoreVersionLocalization": {"data": {"type": "appStoreVersionLocalizations", "id": "text-en-US"}}})
        self.assertEqual(bodies[1]["data"]["relationships"]["video"]["data"]["id"], "vid-1")
        self.assertEqual(bodies[0]["data"]["attributes"], {"placementType": "APP_SCREENSHOT", "placementGroup": GROUP})

    def test_on_a_custom_product_page(self):
        reader, where, found = self.surface("Autumn")
        assets.place(reader, self.client(asc.ASSETS), where, found, ["img-menu"], "APP_SCREENSHOT", GROUP)
        relationships = self.library.opener.json_bodies()[0]["data"]["relationships"]
        self.assertEqual(relationships["appCustomProductPageLocalization"]["data"]["id"], "page-en-US")

    def test_refuses_what_cant_be_placed(self):
        reader, where, found = self.surface()
        for ids, kwargs in ((["img-broken"], {}), (["img-nope"], {}), (["img-menu"], {"locales": ["fr-FR"]}),
                            (["img-menu"], {"placement_type": None})):
            arguments = {"placement_type": "APP_SCREENSHOT", "group": GROUP, **kwargs}
            with self.assertRaises(RuntimeError):
                assets.place(reader, self.client(asc.ASSETS), where, found, ids, **arguments)
        self.assertEqual(self.library.writes(), [])

    def test_the_reference_data_refuses_before_app_store_connect_would(self):
        reader, where, found = self.surface()
        for ids, placement_type, group, expected in (
                (["img-menu"], "APP_SCREENSHOT", "IPHONE_TYPO_PROFILE", "has no group"),
                (["img-menu"], "EVENT_CARD_ASSET", GROUP, "takes no EVENT_CARD_ASSET"),
                (["img-menu"], "APP_SCREENSHOT", "IPAD_13_PROFILE", "isn't a size IPAD_13_PROFILE takes"),
                (["img-menu"], "PRODUCT_PAGE_HEADER_ASSET", "DEFAULT_PROFILE", "takes CREATIVE_ASSETS")):
            with self.assertRaises(RuntimeError) as raised:
                assets.place(reader, self.client(asc.ASSETS), where, found, ids, placement_type, group)
            self.assertIn(expected, str(raised.exception))
        self.assertEqual(self.library.writes(), [])

    def test_a_full_group_takes_no_more_but_a_replacement(self):
        reader, where, found = self.surface("Autumn")  # a custom product page: 3 per group here
        self.library.placements["page-en-US"] = [self.library.placement(f"q{n}", "img-menu") for n in range(3)]
        with self.assertRaises(RuntimeError) as raised:
            assets.place(reader, self.client(asc.ASSETS), where, found, ["img-toppings"], "APP_SCREENSHOT", GROUP)
        self.assertIn("en-US has 3", str(raised.exception))
        assets.place(reader, self.client(asc.ASSETS), where, found, ["img-toppings"], replace="q1")
        self.assertEqual([p["id"] for p in self.library.placements["page-en-US"]], ["q0", "new-1", "q2"])

    def test_placements_read_the_live_version_when_none_is_prepared(self):
        self.library.prepared = False
        with self.assertRaises(RuntimeError):
            assets.surface(self.client(), ACME)
        where = assets.surface(self.client(), ACME, live=True)
        self.assertEqual((where["label"], where["locales"]["it"]), ("version 1.1.0 (live)", "text-it"))

    def test_replace_puts_the_new_asset_in_the_old_ones_position(self):
        reader, where, found = self.surface()
        lines = assets.place(reader, self.client(asc.ASSETS), where, found, ["vid-1"], replace="p1")
        self.assertEqual(lines, [f"version 1.2.0 en-US APP_SCREENSHOT {GROUP} #1: Menu → Preview"])
        self.assertEqual(self.library.writes(), [("DELETE", "/v1/appAssetLibraryPlacements/p1"),
                                                 ("POST", "/v1/appAssetLibraryPlacements"),
                                                 ("POST", "/v1/appAssetLibraryPlacementOrderingRequests")])
        self.assertEqual([p["id"] for p in self.library.placements["text-en-US"]], ["new-1", "p2"])
        self.assertEqual([p["id"] for p in self.library.placements["text-it"]], ["p3"])


class Order(Assets):
    def test_the_ids_go_first_and_the_group_s_others_follow(self):
        reader, where, _ = self.surface()
        lines = assets.order(reader, None, where, "en-US", ["p2"])
        self.assertEqual(lines[1:], ["  1. Toppings", "  2. Menu"])
        self.assertEqual(self.library.writes(), [])
        assets.order(reader, self.client(asc.ASSETS), where, "en-US", ["p2"])
        body = self.library.opener.json_bodies()[-1]["data"]
        self.assertEqual((body["attributes"]["placementGroup"], [d["id"] for d in body["relationships"]["orderedPlacements"]["data"]],
                          body["relationships"]["appStoreVersionLocalization"]["data"]["id"]), (GROUP, ["p2", "p1"], "text-en-US"))
        self.assertIn("already in this order", assets.order(reader, None, where, "en-US", ["p2"])[0])

    def test_refuses_placements_from_elsewhere(self):
        reader, where, _ = self.surface()
        for locale, ids in (("en-US", ["p3"]), ("fr-FR", ["p1"])):
            with self.assertRaises(RuntimeError):
                assets.order(reader, self.client(asc.ASSETS), where, locale, ids)
        self.assertEqual(self.library.writes(), [])

    def test_the_assets_client_writes_nothing_else(self):
        client = self.client(asc.ASSETS)
        for method, path in (("DELETE", "v1/appAssetLibraryImages/img-menu"), ("PATCH", "v1/appAssetLibraryPlacements/p1"),
                             ("POST", "v1/reviewSubmissions"), ("PATCH", "v1/appStoreVersionLocalizations/text-it")):
            with self.assertRaises(asc.WriteRefused):
                client.call(method, path, body={})


class Command(Home):
    def setUp(self):
        super().setUp()
        self.write("apps.toml", f'[acme]\nid = {ACME}\naccount = "team"\ncountries = ["IT"]\n')
        self.write("accounts.toml", f'[team.developer]\nkey_id = "k"\nissuer_id = "i"\nprivate_key = "{self.key}"\n')
        self.library = Library()
        self.enterContext(mock.patch("asco.http.default_opener", lambda: self.library.opener))

    def test_list_and_placements(self):
        code, out, err = run("assets", "list", "acme")
        self.assertEqual(code, 0, err)
        self.assertIn("img-toppings", out)
        code, out, err = run("assets", "placements", "acme", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual([p["id"] for p in json.loads(out)["placements"]], ["p1", "p2", "p3"])

    def test_upload_place_and_order_are_dry_runs_without_apply(self):
        path = os.path.join(self.home, "menu.png")
        png(path, 1290, 2796)
        code, out, err = run("assets", "upload", "acme", path)
        self.assertEqual(code, 0, err)
        self.assertIn(f"matches i1290x2796a0: APP_SCREENSHOT on {GROUP}", out)
        code, out, err = run("assets", "place", "acme", "img-toppings", "--type", "APP_SCREENSHOT", "--group", GROUP,
                             "--locale", "it")
        self.assertEqual(code, 0, err)
        self.assertIn("dry run", out)
        code, out, err = run("assets", "order", "acme", "p2", "--locale", "en-US")
        self.assertEqual(code, 0, err)
        self.assertIn("1. Toppings", out)
        self.assertEqual(self.library.writes(), [])

    def test_a_file_no_specification_takes_stops_the_upload(self):
        path = os.path.join(self.home, "small.png")
        png(path, 100, 100)
        code, out, err = run("assets", "upload", "acme", path, "--apply")
        self.assertEqual(code, 2)
        self.assertIn("100x100", out)
        self.assertEqual(self.library.writes(), [])

    def test_apply_needs_the_app_manager_key(self):
        code, _, err = run("assets", "place", "acme", "img-menu", "--type", "APP_SCREENSHOT", "--group", GROUP, "--apply")
        self.assertEqual(code, 2)
        self.assertIn("no App Manager key", err)
        self.assertEqual(self.library.writes(), [])


if __name__ == "__main__":
    unittest.main()
