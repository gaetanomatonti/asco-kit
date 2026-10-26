"""TestFlight: an app's builds, their What to Test per locale, and the groups of testers they go to.

- **Builds** (`builds()`) come from App Store Connect's `builds`, newest upload first, with their version
  (`preReleaseVersion`), TestFlight states (`buildBetaDetail`), Beta App Review (`betaAppReviewSubmission`), What
  to Test (`betaBuildLocalizations`) and groups (`betaGroups`) in the same request. Any reading key.
- **What to Test** (`notes()`): one `betaBuildLocalization` per locale, PATCHed when the build has it, POSTed when
  not. Testers see it in the TestFlight app, and external testers need it before Beta App Review.
- **Groups** (`send()`): a build is added to groups with `builds/{id}/relationships/betaGroups`. An internal group
  that has every build already gets it. An external group sees a build only once Beta App Review approves it: the
  first time it goes to one, the build is submitted (`betaAppReviewSubmissions`).

Writes go through the App Manager key (Touch ID), with a client allowed only those requests (asc.BETA_NOTES,
asc.BETA_GROUPS): it can't touch the listing, a version, testers or a submission to the App Store.
"""
from .asc import errors

MAX_NOTES = 4000  # App Store Connect's limit on What to Test

FIELDS = {
    "fields[builds]": "version,uploadedDate,processingState,expired,expirationDate,preReleaseVersion,buildBetaDetail,"
                      "betaAppReviewSubmission,betaBuildLocalizations,betaGroups",
    "fields[preReleaseVersions]": "version,platform",
    "fields[buildBetaDetails]": "internalBuildState,externalBuildState",
    "fields[betaAppReviewSubmissions]": "betaReviewState,submittedDate",
    "fields[betaBuildLocalizations]": "locale,whatsNew",
    "fields[betaGroups]": "name,isInternalGroup",
    "include": "preReleaseVersion,buildBetaDetail,betaAppReviewSubmission,betaBuildLocalizations,betaGroups",
    "limit[betaBuildLocalizations]": 50, "limit[betaGroups]": 50,
}


def linked(item, name):
    """The ids an item's relationship `name` points to (one or many)."""
    data = ((item.get("relationships") or {}).get(name) or {}).get("data")
    if data is None:
        return []
    return [d["id"] for d in (data if isinstance(data, list) else [data])]


def builds(client, app_id, limit=10):
    """The app's builds, newest upload first: [{id, version, build, uploaded, processing, expired, internal,
    external, review, notes: {locale: text}, note_ids: {locale: id}, groups: [name]}]."""
    body = client.get("v1/builds", {"filter[app]": app_id, "sort": "-uploadedDate", "limit": limit, **FIELDS})
    included = {(i["type"], i["id"]): i.get("attributes") or {} for i in body.get("included", [])}
    out = []
    for item in body.get("data", []):
        a = item["attributes"]
        one = lambda name, kind: next((included.get((kind, i), {}) for i in linked(item, name)), {})
        detail = one("buildBetaDetail", "buildBetaDetails")
        notes = {i: included.get(("betaBuildLocalizations", i), {}) for i in linked(item, "betaBuildLocalizations")}
        out.append({"id": item["id"], "version": one("preReleaseVersion", "preReleaseVersions").get("version") or "",
                    "build": a.get("version") or "", "uploaded": a.get("uploadedDate") or "",
                    "processing": a.get("processingState") or "", "expired": bool(a.get("expired")),
                    "internal": detail.get("internalBuildState") or "", "external": detail.get("externalBuildState") or "",
                    "review": one("betaAppReviewSubmission", "betaAppReviewSubmissions").get("betaReviewState") or "",
                    "notes": {n["locale"]: n.get("whatsNew") or "" for n in notes.values() if n.get("locale")},
                    "note_ids": {n["locale"]: i for i, n in notes.items() if n.get("locale")},
                    "groups": sorted(included.get(("betaGroups", i), {}).get("name") or i for i in linked(item, "betaGroups"))})
    return out


def find(found, which="latest", version=None):
    """One build among `found`: "latest", its build number (with `version` when two versions share it) or its id."""
    if version:
        found = [b for b in found if b["version"] == version]
    if not found:
        raise RuntimeError(f"no builds{' of ' + version if version else ''} on App Store Connect")
    if which in (None, "latest"):
        return found[0]
    matches = [b for b in found if which in (b["build"], b["id"])]
    if not matches:
        raise RuntimeError(f"no build {which} among the latest {len(found)} (more with --limit)")
    if len({b["version"] for b in matches}) > 1:
        raise RuntimeError(f"build {which} is in versions {', '.join(sorted({b['version'] for b in matches}))}: "
                           "say which with --version")
    return matches[0]


def groups(client, app_id):
    """The app's TestFlight groups: [{id, name, internal, all_builds, public_link}]."""
    body = client.get(f"v1/apps/{app_id}/betaGroups", {
        "fields[betaGroups]": "name,isInternalGroup,hasAccessToAllBuilds,publicLinkEnabled,publicLink", "limit": 200})
    return [{"id": g["id"], "name": g["attributes"].get("name") or "", "internal": bool(g["attributes"].get("isInternalGroup")),
             "all_builds": bool(g["attributes"].get("hasAccessToAllBuilds")),
             "public_link": g["attributes"].get("publicLink") if g["attributes"].get("publicLinkEnabled") else None}
            for g in body.get("data", [])]


def beta_locales(client, app_id):
    """The locales of the app's TestFlight information (betaAppLocalizations), where testers read it."""
    body = client.get(f"v1/apps/{app_id}/betaAppLocalizations", {"fields[betaAppLocalizations]": "locale", "limit": 50})
    return sorted(i["attributes"]["locale"] for i in body.get("data", []) if i["attributes"].get("locale"))


def usable(build):
    if build["expired"]:
        raise RuntimeError(f"build {build['version']} ({build['build']}) has expired")
    if build["processing"] != "VALID":
        raise RuntimeError(f"build {build['version']} ({build['build']}) is {build['processing'] or 'not processed'}: "
                           "wait for App Store Connect to finish with it")


def notes(client, build, text, locales, apply=False):
    """Set a build's What to Test in `locales` (one text for all). Without `apply`, only what would change:
    [{locale, before, after, action: "create" | "update" | "same"}]."""
    text = (text or "").strip()
    if not text:
        raise RuntimeError("an empty What to Test: write the text to set")
    if len(text) > MAX_NOTES:
        raise RuntimeError(f"What to Test is {len(text)} characters, App Store Connect takes {MAX_NOTES}")
    if not locales:
        raise RuntimeError("no locale: say which with --locale")
    usable(build)
    plan = [{"locale": locale, "before": build["notes"].get(locale), "after": text,
             "action": "same" if build["notes"].get(locale) == text else
                       "update" if locale in build["note_ids"] else "create"} for locale in locales]
    if not apply:
        return plan
    for change in plan:
        if change["action"] == "update":
            item = build["note_ids"][change["locale"]]
            status, body = client.call("PATCH", f"v1/betaBuildLocalizations/{item}", body={"data": {
                "type": "betaBuildLocalizations", "id": item, "attributes": {"whatsNew": text}}})
            expected = 200
        elif change["action"] == "create":
            status, body = client.call("POST", "v1/betaBuildLocalizations", body={"data": {
                "type": "betaBuildLocalizations", "attributes": {"locale": change["locale"], "whatsNew": text},
                "relationships": {"build": {"data": {"type": "builds", "id": build["id"]}}}}})
            expected = 201
        else:
            continue
        if status != expected:
            raise RuntimeError(f"What to Test {change['locale']}: {status} {errors(body)}")
    return plan


def send(client, build, every_group, names, apply=False):
    """Give a build to the groups named (exact names, any case). Without `apply`, only the plan:
    {add: [group], skip: [(group, why)], review: bool, warnings: [text]}."""
    usable(build)
    by_name = {g["name"].lower(): g for g in every_group}
    unknown = [n for n in names if n.lower() not in by_name]
    if unknown:
        raise RuntimeError(f"no group {', '.join(unknown)} (the app's: {', '.join(g['name'] for g in every_group) or 'none'})")
    plan = {"add": [], "skip": [], "review": False, "warnings": []}
    for group in {by_name[n.lower()]["id"]: by_name[n.lower()] for n in names}.values():
        if group["name"] in build["groups"]:
            plan["skip"].append((group, "already has it"))
        elif group["internal"] and group["all_builds"]:
            plan["skip"].append((group, "gets every build by itself"))
        else:
            plan["add"].append(group)
    if any(not g["internal"] for g in plan["add"]):
        if build["external"] == "READY_FOR_BETA_SUBMISSION" and not build["review"]:
            plan["review"] = True
            if not any(build["notes"].values()):
                plan["warnings"].append("no What to Test: Beta App Review wants one, set it first")
        elif build["external"] in ("MISSING_EXPORT_COMPLIANCE", "IN_EXPORT_COMPLIANCE_REVIEW"):
            plan["warnings"].append(f"external testers wait for export compliance ({build['external']})")
        elif build["review"] in ("WAITING_FOR_REVIEW", "IN_REVIEW"):
            plan["warnings"].append(f"Beta App Review is {build['review']}: external testers get it once approved")
        elif build["external"] == "BETA_REJECTED":
            plan["warnings"].append("Beta App Review rejected this build: external testers won't get it")
    if build["internal"] == "MISSING_EXPORT_COMPLIANCE":
        plan["warnings"].append("export compliance is missing: answer it on App Store Connect, or testers can't install it")
    if not apply or not plan["add"]:
        return plan
    status, body = client.call("POST", f"v1/builds/{build['id']}/relationships/betaGroups", body={
        "data": [{"type": "betaGroups", "id": g["id"]} for g in plan["add"]]})
    if status not in (200, 204):
        raise RuntimeError(f"groups for build {build['build']}: {status} {errors(body)}")
    if plan["review"]:
        status, body = client.call("POST", "v1/betaAppReviewSubmissions", body={"data": {
            "type": "betaAppReviewSubmissions", "relationships": {"build": {"data": {"type": "builds", "id": build["id"]}}}}})
        if status != 201:
            raise RuntimeError(f"added to the groups, but Beta App Review refused it: {status} {errors(body)}")
    return plan
