"""Apple-hosted asset packs (Background Assets, App Store Connect 2025): archives an app downloads apart from its build,
updated without a new version. Apple's guide: "Uploading and versioning Apple hosted background assets"
(developer.apple.com/documentation/appstoreconnectapi/managing-apple-hosted-background-assets).

- **Packs** (`packs()`): the app's `backgroundAssets`, one per asset pack ID, each with numbered versions. A version's
  `state` is its processing (AWAITING_UPLOAD, PROCESSING, COMPLETE, FAILED); its releases say where it's live:
  internal TestFlight (READY_FOR_TESTING as soon as it's processed), external TestFlight and the App Store (after
  their own review, submitted in App Store Connect).
- **Upload** (`upload()`): the archive `xcrun ba-package` makes (`.aar`) names its pack in its manifest. Create the
  pack's record the first time, then a version (App Store Connect numbers it), reserve the file (`POST
  backgroundAssetUploadFiles`, ASSET), PUT the bytes to the `uploadOperations` (Apple's blob store, no token), commit
  (`PATCH uploaded: true` with the file's MD5) and wait for processing.

Nothing here submits a version for review. Writes go through the App Manager key (Touch ID), with a client allowed only
those requests (asc.PACKS).
"""
import hashlib
import json
import os
import re
import subprocess
import tempfile

from .asc import errors
from .assets import put

RELEASES = ("internalBetaRelease", "externalBetaRelease", "appStoreRelease")
# App Store Connect takes letters, digits and hyphens in a pack's ID: a period is refused (a 400 from Transporter).
VALID_ID = re.compile(r"^[A-Za-z0-9-]+$")


def manifest_of(path):
    """The manifest `ba-package` put in the archive (Manifest.json at its root), read with macOS's `aa`."""
    if not path.endswith(".aar"):
        raise RuntimeError(f"{path}: not an asset pack archive (.aar, from `xcrun ba-package`)")
    with tempfile.TemporaryDirectory() as folder:
        done = subprocess.run(["aa", "extract", "-i", path, "-d", folder, "-include-path", "Manifest.json"],
                              capture_output=True, text=True)
        found = os.path.join(folder, "Manifest.json")
        if done.returncode != 0 or not os.path.exists(found):
            raise RuntimeError(f"{path}: no Manifest.json inside ({(done.stderr or done.stdout).strip() or 'aa failed'})")
        with open(found) as file:
            return json.load(file)


def check(manifest):
    """Problems App Store Connect would refuse the archive for, from its manifest."""
    problems = []
    pack = manifest.get("assetPackID") or ""
    if not VALID_ID.match(pack):
        problems.append(f"asset pack ID {pack!r}: only letters, digits and hyphens")
    if "userInfo" in manifest:
        problems.append("the manifest has userInfo, which Apple-hosted packs don't take")
    if not manifest.get("platforms"):
        problems.append("the manifest names no platforms")
    return problems


def md5(path):
    digest = hashlib.md5()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def version_row(item, included):
    """{id, version, state, internal, external, appStore, created, details} of a backgroundAssetVersion."""
    a, links = item.get("attributes") or {}, item.get("relationships") or {}

    def release(name):
        data = (links.get(name) or {}).get("data")
        return (included.get((data["type"], data["id"])) or {}).get("state") if data else None

    details = a.get("stateDetails") or {}
    notes = [f"{d.get('code')}: {d.get('description')}" for kind in ("errors", "warnings")
             for d in details.get(kind) or ()]
    return {"id": item["id"], "version": a.get("version"), "state": a.get("state"),
            "internal": release("internalBetaRelease"), "external": release("externalBetaRelease"),
            "appStore": release("appStoreRelease"), "created": (a.get("createdDate") or "")[:16].replace("T", " "),
            "details": "; ".join(notes) or None}


def versions(client, pack_id):
    """The pack's versions, newest first, with where each is released."""
    body = client.get(f"v1/backgroundAssets/{pack_id}/versions", {"include": ",".join(RELEASES), "limit": 200})
    included = {(i["type"], i["id"]): i.get("attributes") or {} for i in body.get("included", [])}
    rows = [version_row(item, included) for item in body["data"]]
    return sorted(rows, key=lambda r: int(r["version"]) if str(r["version"] or "").isdigit() else 0, reverse=True)


def packs(client, app_id, identifier=None):
    """[{id, pack, archived, bytes, created}] of the app's asset packs, or only the one with `identifier`."""
    params = {"limit": 200}
    if identifier:
        params["filter[assetPackIdentifier]"] = identifier
    return [{"id": item["id"], "pack": item["attributes"].get("assetPackIdentifier"),
             "archived": item["attributes"].get("archived"), "bytes": item["attributes"].get("usedBytes"),
             "created": (item["attributes"].get("createdDate") or "")[:10]}
            for item in client.get(f"v1/apps/{app_id}/backgroundAssets", params)["data"]]


def version(client, version_id):
    body = client.get(f"v1/backgroundAssetVersions/{version_id}", {"include": ",".join(RELEASES)})
    included = {(i["type"], i["id"]): i.get("attributes") or {} for i in body.get("included", [])}
    return version_row(body["data"], included)


def upload(client, app_id, path, manifest, wait=600):
    """Create the pack's record if it's new, a version, upload the archive and wait for processing: (pack, version
    row), the row's state COMPLETE, FAILED with App Store Connect's reasons, or PROCESSING if it outlasts `wait`."""
    identifier = manifest["assetPackID"]
    found = packs(client, app_id, identifier)
    if found:
        pack = found[0]
    else:
        item = client.call("POST", "v1/backgroundAssets", expect=(201,), body={"data": {
            "type": "backgroundAssets", "attributes": {"assetPackIdentifier": identifier},
            "relationships": {"app": {"data": {"type": "apps", "id": str(app_id)}}}}})[1]["data"]
        pack = {"id": item["id"], "pack": identifier}
    created = client.call("POST", "v1/backgroundAssetVersions", expect=(201,), body={"data": {
        "type": "backgroundAssetVersions",
        "relationships": {"backgroundAsset": {"data": {"type": "backgroundAssets", "id": pack["id"]}}}}})[1]["data"]
    status, body = client.call("POST", "v1/backgroundAssetUploadFiles", body={"data": {
        "type": "backgroundAssetUploadFiles",
        "attributes": {"assetType": "ASSET", "fileName": os.path.basename(path), "fileSize": os.path.getsize(path)},
        "relationships": {"backgroundAssetVersion": {"data": {"type": "backgroundAssetVersions", "id": created["id"]}}}}})
    if status != 201:
        raise RuntimeError(f"version {(created.get('attributes') or {}).get('version')} of {identifier} is made but the "
                           f"file was refused: {status} {errors(body)}")
    reserved = body["data"]
    with open(path, "rb") as file:
        for operation in reserved["attributes"].get("uploadOperations") or []:
            file.seek(operation.get("offset", 0))
            put(client, operation, file.read(operation["length"]))
    client.call("PATCH", f"v1/backgroundAssetUploadFiles/{reserved['id']}", expect=(200,), body={"data": {
        "type": "backgroundAssetUploadFiles", "id": reserved["id"], "attributes": {
            "uploaded": True, "sourceFileChecksums": {"file": {"hash": md5(path), "algorithm": "MD5"}}}}})
    row = version(client, created["id"])
    for _ in range(max(0, wait // 10)):
        if row["state"] not in ("AWAITING_UPLOAD", "PROCESSING"):
            break
        client.sleep(10)
        row = version(client, created["id"])
    return pack, row
