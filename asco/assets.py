"""The App Asset Library (App Store Connect, 2026): an app's screenshots, previews and creative assets, uploaded once
and placed on the surfaces that show them. Apple's guides: "Understanding the App Asset Library" and the articles under
it (developer.apple.com/documentation/appstoreconnectapi).

- **Assets** (`assets()`): the library's images and videos (`appAssetLibraries/{id}/images|videos`). A file is
  immutable once committed: a new picture is a new asset.
- **Upload** (`upload()`): reserve (`POST appAssetLibraryImages|Videos` with name, size, category), PUT the bytes to
  the `uploadOperations` (Apple's blob store, no token), commit (`PATCH uploaded: true`), then wait for processing to
  reach PREPARE_FOR_SUBMISSION, when App Store Connect has matched the file to a specification (`specId`).
- **Placements** (`place()`, `order()`): one asset on one localization of a surface, with a placement type
  (APP_SCREENSHOT, APP_PREVIEW, PRODUCT_PAGE_HEADER_ASSET, …) and a group (a device family, from the reference data).
  A placement can't change: replacing an asset deletes its placement, creates one for the new asset and puts it back
  in the old one's position. Surfaces here: the App Store version being prepared, a custom product page's version
  being prepared, which goes to App Review without a new version or build, or an in-app event (its card and details
  page, EVENT_CARD_ASSET and EVENT_DETAILS_PAGE_ASSET), which goes to App Review with the event (`asco events submit`).

Placements go through App Review with their surface, submitted in App Store Connect: nothing here submits.
Writes go through the App Manager key (Touch ID), with a client allowed only those requests (asc.ASSETS).
"""
import os
import struct
import urllib.parse

from . import events, http
from .asc import EDITABLE, LIVE, errors, localizations, pages, state_of

IMAGES = (".png", ".jpg", ".jpeg")
VIDEOS = (".mp4", ".m4v", ".mov")
CATEGORIES = {"screenshots": "APP_SCREENSHOTS_AND_PREVIEWS", "creative": "CREATIVE_ASSETS"}
# Asset states a placement refuses: processing failed, App Review declined it, archived, or never uploaded.
UNPLACEABLE = ("AWAITING_UPLOAD", "FAILED", "REJECTED", "ARCHIVED")
# A custom product page's version takes changes in these.
PAGE_EDITABLE = ("PREPARE_FOR_SUBMISSION", "REJECTED")
KINDS = {"image": "appAssetLibraryImages", "video": "appAssetLibraryVideos"}


def kind_of(path):
    extension = os.path.splitext(path)[1].lower()
    if extension in IMAGES:
        return "image"
    if extension in VIDEOS:
        return "video"
    raise RuntimeError(f"{path}: not {', '.join(IMAGES + VIDEOS)}")


def dimensions(path):
    """(width, height) of a PNG or JPEG from its header, or None."""
    with open(path, "rb") as file:
        head = file.read(64 * 1024)
    if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
        return struct.unpack(">II", head[16:24])
    if head[:2] == b"\xff\xd8":
        at = 2
        while at + 9 < len(head) and head[at] == 0xFF:
            marker, length = head[at + 1], struct.unpack(">H", head[at + 2:at + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):  # a start of frame
                height, width = struct.unpack(">HH", head[at + 5:at + 9])
                return width, height
            at += 2 + length
    return None


def library(client, app_id):
    """The id of the app's asset library (one per app)."""
    return client.get(f"v1/apps/{app_id}/assetLibrary")["data"]["id"]


def row(item):
    a = item["attributes"]
    media = a.get("imageAsset") or a.get("videoAsset") or {}
    return {"id": item["id"], "kind": "image" if item["type"] == KINDS["image"] else "video",
            "name": a.get("referenceName") or "", "file": a.get("fileName") or "", "category": a.get("category") or "",
            "state": a.get("state") or "", "size": f"{media['width']}x{media['height']}" if media.get("width") else "",
            "specId": a.get("specId"), "created": (a.get("createdDate") or "")[:10],
            "details": a.get("stateDetails")}


def assets(client, library_id):
    """The library's images and videos, newest first within each."""
    found = []
    for kind in ("images", "videos"):
        for body in pages(client, f"v1/appAssetLibraries/{library_id}/{kind}", {"sort": "-createdDate", "limit": 200}):
            found += [row(item) for item in body["data"]]
    return found


def reference(client, *arrays):
    """The reference data's attributes (one resource), only `arrays` of it."""
    data = client.get("v1/appAssetLibraryRefData", {"fields[appAssetLibraryRefData]": ",".join(arrays)})["data"]
    return (data[0] if isinstance(data, list) else data)["attributes"]


def ratio_fits(spec, size):
    """Whether (width, height) has the specification's aspect ratio ("9:16"), within 1%: a range of sizes states one."""
    try:
        width, height = map(int, (spec.get("aspectRatio") or "").split(":"))
    except ValueError:
        return True
    return abs(size[0] / size[1] - width / height) <= 0.01 * width / height


def accepted(types, category):
    """The placement types that take assets of `category`."""
    return {t["placementTypeId"] for t in types if category in (t.get("acceptsAssetCategories") or ())}


def matching(specs, types, category, path, size):
    """The image specifications a file meets on extension, size in bytes, dimensions and aspect ratio, among those a
    placement type of `category` takes: ([spec], (width, height) or None)."""
    extension = os.path.splitext(path)[1].lower()
    found = dimensions(path)
    usable = accepted(types, category)
    fits = []
    for spec in specs:
        d = spec.get("dimensions") or {}
        if extension not in spec.get("fileExtensions", ()) or size > spec.get("maxFileSize", size):
            continue
        if not usable & set(spec.get("compatiblePlacementTypes") or ()):
            continue
        if found and not (d.get("minWidth", 0) <= found[0] <= d.get("maxWidth", found[0])
                          and d.get("minHeight", 0) <= found[1] <= d.get("maxHeight", found[1])
                          and ratio_fits(spec, found)):
            continue
        fits.append(spec)
    return fits, found


def where_it_goes(types, spec_id, category):
    """{placement type: [group]} that take the specification: what `place --type --group` can be."""
    found = {}
    for t in types:
        if category not in (t.get("acceptsAssetCategories") or ()):
            continue
        groups = [m["placementGroupId"] for m in t.get("specMappings") or () if spec_id in (m.get("specs") or ())]
        if groups:
            found[t["placementTypeId"]] = groups
    return found


def check_upload(client, paths, category):
    """[{path, kind, size, dimensions, specs: ["shortName: TYPE on GROUP, …"], problem}] before reserving: App Store
    Connect matches the file to a specification only after the upload, and a file that matches none fails."""
    ref = None
    plan = []
    for path in paths:
        kind, size = kind_of(path), os.path.getsize(path)
        entry = {"path": path, "kind": kind, "size": size, "dimensions": None, "specs": [], "problem": None}
        if kind == "image":
            if ref is None:
                ref = reference(client, "imageSpecs", "placementTypes")
            types = ref.get("placementTypes") or []
            fits, entry["dimensions"] = matching(ref.get("imageSpecs") or [], types, category, path, size)
            for spec in fits:
                goes = where_it_goes(types, spec["specId"], category)
                entry["specs"].append(f"{spec.get('shortName')}: " + "; ".join(
                    f"{t} on {', '.join(groups)}" for t, groups in sorted(goes.items())))
            if not fits:
                shown = "x".join(map(str, entry["dimensions"])) if entry["dimensions"] else "unknown size"
                entry["problem"] = f"no {category} specification takes a {shown} {os.path.splitext(path)[1]} file"
        plan.append(entry)
    return plan


def put(client, operation, data):
    """One upload operation: the bytes to Apple's blob store, no token (the URL is the permission)."""
    url = operation["url"]
    host = urllib.parse.urlsplit(url).hostname or ""
    if not url.startswith("https://") or not host.endswith(".apple.com"):
        raise RuntimeError(f"upload to {host or url}: not Apple's, not sent")
    headers = {h["name"]: h["value"] for h in operation.get("requestHeaders") or []}
    response = http.call(client.opener, operation["method"], url, headers=headers, data=data, timeout=300)
    if response.status not in (200, 201, 204):
        raise RuntimeError(f"upload part at {operation.get('offset', 0)}: {response.status}")


def upload(client, library_id, path, category, name=None, wait=180):
    """Reserve, upload, commit and wait for processing: the asset's row (state PREPARE_FOR_SUBMISSION, or FAILED with
    App Store Connect's reason, or UPLOAD_COMPLETE if processing outlasts `wait` seconds)."""
    kind = KINDS[kind_of(path)]
    size = os.path.getsize(path)
    attributes = {"fileName": os.path.basename(path), "fileSize": size, "category": category}
    if name:
        attributes["referenceName"] = name
    item = client.call("POST", f"v1/{kind}", body={"data": {"type": kind, "attributes": attributes, "relationships": {
        "assetLibrary": {"data": {"type": "appAssetLibraries", "id": library_id}}}}}, expect=(201,))[1]["data"]
    with open(path, "rb") as file:
        for operation in item["attributes"].get("uploadOperations") or []:
            file.seek(operation.get("offset", 0))
            put(client, operation, file.read(operation["length"]))
    client.call("PATCH", f"v1/{kind}/{item['id']}", body={"data": {
        "type": kind, "id": item["id"], "attributes": {"uploaded": True}}}, expect=(200,))
    for _ in range(max(1, wait // 3)):
        found = row(client.get(f"v1/{kind}/{item['id']}")["data"])
        if found["state"] not in ("AWAITING_UPLOAD", "UPLOAD_COMPLETE"):
            return found
        client.sleep(3)
    return found


def event_surface(client, app_id, event, live=False):
    """An in-app event's localizations, by the event's id or reference name. With `live`, to read: also an event App
    Store Connect takes no changes for (in review, past, archived)."""
    found = events.find(events.events(client, app_id), event)
    if not live and found["state"] in events.LOCKED:
        raise RuntimeError(f"in-app event {found['referenceName']!r} is {found['state']}: App Store Connect takes no "
                           "changes now")
    if not found["locales"]:
        raise RuntimeError(f"in-app event {found['referenceName']!r} has no locales yet: give it texts with "
                           "`asco events apply` first")
    return {"kind": "appEventLocalizations", "relationship": "appEventLocalization", "feature": "IN_APP_EVENTS",
            "label": f"in-app event {found['referenceName']!r}", "review": "submitted with `asco events submit`",
            "locales": {locale: text["id"] for locale, text in found["locales"].items()}}


def surface(client, app_id, page=None, live=False):
    """Where placements go: {kind, relationship, label, review, locales: {locale: localization id}} for the App Store
    version being prepared, or with `page` (its name or id) for that custom product page's version being prepared
    (`event_surface` for an in-app event). With `live`, to read: the live one when none is being prepared (label
    "… (live)")."""
    if not page:
        versions = client.get(f"v1/apps/{app_id}/appStoreVersions", {
            "filter[platform]": "IOS", "limit": 200,
            "fields[appStoreVersions]": "versionString,appStoreState,appVersionState"})["data"]
        version = next((v for v in versions if state_of(v) in EDITABLE), None)
        shown = ""
        if not version and live:
            version, shown = next((v for v in versions if state_of(v) in LIVE), None), " (live)"
        if not version:
            raise RuntimeError("No iOS version in Prepare for Submission: create the next version in App Store Connect "
                               "first, or place the assets on a custom product page with --page")
        found = localizations(client, f"v1/appStoreVersions/{version['id']}/appStoreVersionLocalizations",
                              "appStoreVersionLocalizations", ())
        return {"kind": "appStoreVersionLocalizations", "relationship": "appStoreVersionLocalization",
                "feature": "APP_STORE_VERSIONS",
                "label": f"version {version['attributes']['versionString']}{shown}",
                "review": "submitted in App Store Connect",
                "locales": {locale: item["id"] for locale, item in found.items()}}
    product_pages = client.get(f"v1/apps/{app_id}/appCustomProductPages",
                               {"fields[appCustomProductPages]": "name", "limit": 200})["data"]
    chosen = [p for p in product_pages if page in (p["id"], p["attributes"].get("name"))] or \
             [p for p in product_pages if (p["attributes"].get("name") or "").lower() == page.lower()]
    if len(chosen) != 1:
        names = ", ".join(sorted(p["attributes"].get("name") or p["id"] for p in product_pages)) or "none"
        raise RuntimeError(f"no custom product page {page!r} (the app's: {names})")
    versions = client.get(f"v1/appCustomProductPages/{chosen[0]['id']}/appCustomProductPageVersions",
                          {"fields[appCustomProductPageVersions]": "version,state"})["data"]
    version = next((v for v in versions if v["attributes"].get("state") in PAGE_EDITABLE), None)
    shown = ""
    if not version and live:
        version, shown = next((v for v in versions if v["attributes"].get("state") == "APPROVED"), None), " (live)"
    if not version:
        raise RuntimeError(f"custom product page {chosen[0]['attributes'].get('name')!r} has no version in Prepare for "
                           "Submission: make one in App Store Connect first")
    found = localizations(client, f"v1/appCustomProductPageVersions/{version['id']}/appCustomProductPageLocalizations",
                          "appCustomProductPageLocalizations", ())
    return {"kind": "appCustomProductPageLocalizations", "relationship": "appCustomProductPageLocalization",
            "feature": "CUSTOM_PRODUCT_PAGES",
            "label": f"custom product page {chosen[0]['attributes'].get('name')!r}{shown}",
            "review": "submitted in App Store Connect",
            "locales": {locale: item["id"] for locale, item in found.items()}}


def placements(client, where, locales=None):
    """[{locale, id, type, group, position, state, asset, kind, name}] on the surface, in display order per group."""
    found = []
    for locale, localization in sorted(where["locales"].items()):
        if locales and locale not in locales:
            continue
        position = {}
        for body in pages(client, f"v1/{where['kind']}/{localization}/placements", {
                "include": "image,video", "sort": "placementGroupPosition", "limit": 200}):
            included = {(i["type"], i["id"]): i.get("attributes") or {} for i in body.get("included", [])}
            for item in body["data"]:
                a, links = item["attributes"], item.get("relationships") or {}
                asset = next(((name, (links.get(name) or {}).get("data")) for name in ("image", "video")
                              if (links.get(name) or {}).get("data")), (None, None))
                shown = included.get((asset[1]["type"], asset[1]["id"]), {}) if asset[1] else {}
                group = a.get("placementGroup")
                position[(a.get("placementType"), group)] = position.get((a.get("placementType"), group), 0) + 1
                found.append({"locale": locale, "id": item["id"], "type": a.get("placementType"), "group": group,
                              "position": position[(a.get("placementType"), group)], "state": a.get("state"),
                              "asset": asset[1]["id"] if asset[1] else None, "kind": asset[0],
                              "name": shown.get("referenceName") or shown.get("fileName") or ""})
    return found


def placement_body(where, localization, asset, placement_type, group):
    return {"data": {"type": "appAssetLibraryPlacements",
                     "attributes": {"placementType": placement_type, "placementGroup": group},
                     "relationships": {
                         asset["kind"]: {"data": {"type": KINDS[asset["kind"]], "id": asset["id"]}},
                         where["relationship"]: {"data": {"type": where["kind"], "id": localization}}}}}


def ordering_body(where, localization, group, ids):
    return {"data": {"type": "appAssetLibraryPlacementOrderingRequests", "attributes": {"placementGroup": group},
                     "relationships": {
                         "orderedPlacements": {"data": [{"type": "appAssetLibraryPlacements", "id": i} for i in ids]},
                         where["relationship"]: {"data": {"type": where["kind"], "id": localization}}}}}


def find_assets(library_assets, ids):
    by_id = {a["id"]: a for a in library_assets}
    missing = [i for i in ids if i not in by_id]
    if missing:
        raise RuntimeError(f"not in the app's asset library: {', '.join(missing)} (asco assets list shows the ids)")
    for asset in (by_id[i] for i in ids):
        if asset["state"] in UNPLACEABLE:
            raise RuntimeError(f"{asset['id']} ({asset['name'] or asset['file']}) is {asset['state']}: it can't be placed")
    return [by_id[i] for i in ids]


def fit(ref, where, asset, placement_type, group):
    """(problem or None, the group's limit) for one asset in one group, from the reference data: App Store Connect's
    own 409s, before anything is sent."""
    policy = next((p for f in ref.get("features") or () if f.get("featureId") == where["feature"]
                   for p in f.get("placementPolicies") or () if p.get("placementType") == placement_type), None)
    if not policy:
        return f"{where['label']} takes no {placement_type}", None
    limit = next((g["maxCount"] for g in policy.get("groupLimits") or () if group in g.get("groupIds", ())), None)
    if limit is None:
        return f"{placement_type} has no group {group} here (asco assets groups lists them)", None
    kind = next((t for t in ref.get("placementTypes") or () if t.get("placementTypeId") == placement_type), {})
    shown = asset["name"] or asset["file"]
    if asset["category"] not in (kind.get("acceptsAssetCategories") or (asset["category"],)):
        return f"{shown} is {asset['category']}: {placement_type} takes {', '.join(kind['acceptsAssetCategories'])}", limit
    specs = next((m.get("specs") or [] for m in kind.get("specMappings") or () if m.get("placementGroupId") == group), None)
    if asset["specId"] and specs is not None and asset["specId"] not in specs:
        return f"{shown} ({asset['size'] or asset['specId']}) isn't a size {group} takes", limit
    return None, limit


def place(reader, writer, where, library_assets, ids, placement_type=None, group=None, locales=None, replace=None):
    """Put the assets `ids` on the surface, after what each locale's group shows; or with `replace` (a placement id),
    one asset in that placement's position. [line] of what it does, done only with a `writer`."""
    chosen = find_assets(library_assets, ids)
    if replace:
        if len(chosen) != 1:
            raise RuntimeError("--replace takes one asset")
        current = placements(reader, where)
        old = next((p for p in current if p["id"] == replace), None)
        if not old:
            raise RuntimeError(f"no placement {replace} on {where['label']} (asco assets placements shows the ids)")
        placement_type, group = placement_type or old["type"], group or old["group"]
        problem, _ = fit(reference(reader, "features", "placementTypes"), where, chosen[0], placement_type, group)
        if problem:
            raise RuntimeError(problem)
        same = [p for p in current if p["locale"] == old["locale"] and p["group"] == old["group"] and p["type"] == old["type"]]
        lines = [f"{where['label']} {old['locale']} {placement_type} {group} #{old['position']}: "
                 f"{old['name'] or old['asset']} → {chosen[0]['name'] or chosen[0]['file']}"]
        if writer:
            localization = where["locales"][old["locale"]]
            # The old one first: a group at its limit (10 screenshots) refuses an eleventh.
            writer.call("DELETE", f"v1/appAssetLibraryPlacements/{old['id']}", expect=(204,))
            try:
                created = writer.call("POST", "v1/appAssetLibraryPlacements", expect=(201,), body=placement_body(
                    where, localization, chosen[0], placement_type, group))[1]["data"]["id"]
            except RuntimeError as error:
                raise RuntimeError(f"{error}\n  The old placement is already removed: place an asset there again.")
            if len(same) > 1:
                writer.call("POST", "v1/appAssetLibraryPlacementOrderingRequests", expect=(201,), body=ordering_body(
                    where, localization, group, [created if p["id"] == old["id"] else p["id"] for p in same]))
        return lines
    if not placement_type or not group:
        raise RuntimeError("place needs --type and --group (asco assets groups lists the groups)")
    wanted = locales or sorted(where["locales"])
    unknown = [l for l in wanted if l not in where["locales"]]
    if unknown:
        raise RuntimeError(f"{where['label']} has no {', '.join(unknown)} (it has {', '.join(sorted(where['locales']))})")
    ref = reference(reader, "features", "placementTypes")
    problems = {p for p in (fit(ref, where, asset, placement_type, group)[0] for asset in chosen) if p}
    limit = fit(ref, where, chosen[0], placement_type, group)[1]
    if limit is not None and not problems:
        current = placements(reader, where, wanted)
        for locale in wanted:
            there = sum(1 for p in current if p["locale"] == locale and (p["type"], p["group"]) == (placement_type, group))
            if there + len(chosen) > limit:
                problems.add(f"{locale} has {there} in {group}: {len(chosen)} more is over {limit} (--replace one instead)")
    if problems:
        raise RuntimeError("\n  ".join(sorted(problems)))
    lines = []
    for locale in wanted:
        for asset in chosen:
            lines.append(f"{where['label']} {locale} {placement_type} {group}: + {asset['name'] or asset['file']}")
            if writer:
                status, body = writer.call("POST", "v1/appAssetLibraryPlacements", body=placement_body(
                    where, where["locales"][locale], asset, placement_type, group))
                if status != 201:  # with the locale, which App Store Connect's own errors lack
                    raise RuntimeError(f"{locale} {asset['name'] or asset['id']}: {status} {errors(body)}")
    return lines


def order(reader, writer, where, locale, ids):
    """Show the placements `ids` first, in this order, in their group of `locale`; the group's others follow as they
    were. [line] of the new order, sent only with a `writer`."""
    if locale not in where["locales"]:
        raise RuntimeError(f"{where['label']} has no {locale}")
    current = placements(reader, where, [locale])
    by_id = {p["id"]: p for p in current}
    missing = [i for i in ids if i not in by_id]
    if missing:
        raise RuntimeError(f"not on {where['label']} {locale}: {', '.join(missing)}")
    groups = {(by_id[i]["type"], by_id[i]["group"]) for i in ids}
    if len(groups) != 1:
        raise RuntimeError("the placements are in different groups: order one group at a time")
    placement_type, group = groups.pop()
    same = [p for p in current if (p["type"], p["group"]) == (placement_type, group)]
    final = list(ids) + [p["id"] for p in same if p["id"] not in ids]
    if final == [p["id"] for p in same]:
        return [f"{where['label']} {locale} {placement_type} {group}: already in this order"]
    lines = [f"{where['label']} {locale} {placement_type} {group}:"]
    lines += [f"  {n}. {by_id[i]['name'] or by_id[i]['asset']}" for n, i in enumerate(final, 1)]
    if writer:
        writer.call("POST", "v1/appAssetLibraryPlacementOrderingRequests", expect=(201,),
                    body=ordering_body(where, where["locales"][locale], group, final))
    return lines
