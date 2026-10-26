"""The App Store listing of the version being prepared, in every language: read it, check a proposal, write
what was approved. The app is its App Store ID, the keys are an account's.

A proposal is JSON:

    {"version": "1.1.0",
     "locales": {"en-US": {"name": "…", "subtitle": "…", "keywords": "…", "description": "…",
                           "promotionalText": "…", "whatsNew": "…", "marketingUrl": "…",
                           "supportUrl": "…", "privacyPolicyUrl": "…"},
                 "it": {…}}}

Only the fields a locale lists are written; the others stay as they are. `version` must be the version in
Prepare for Submission (or rejected), so an old proposal never lands on a newer version. A locale the
version doesn't have yet is added, with its name.
"""
from . import check as rules  # listing.check is this module's own
from .asc import EDITABLE, errors, localizations, state_of

# Where each field lives: the app info (name, subtitle, privacy) changes only with a new version, the
# version's localization holds the rest.
INFO_FIELDS = ("name", "subtitle", "privacyPolicyUrl", "privacyChoicesUrl")
VERSION_FIELDS = ("description", "keywords", "promotionalText", "whatsNew", "marketingUrl", "supportUrl")
FIELDS = INFO_FIELDS + VERSION_FIELDS


def editable_info(client, app_id):
    infos = client.get(f"v1/apps/{app_id}/appInfos", {"fields[appInfos]": "appStoreState,state"})["data"]
    for info in infos:
        if state_of(info) in EDITABLE:
            return info
    raise RuntimeError("No app info being prepared: name and subtitle change only with a new version")


def read(client, app_id):
    """What App Store Connect has for the version being prepared, per locale, plus what a submission
    needs beside the text: the build, screenshots per display type, App Review's contact."""
    app = client.get(f"v1/apps/{app_id}", {"fields[apps]": "bundleId,primaryLocale"})["data"]
    versions = client.get(f"v1/apps/{app_id}/appStoreVersions", {
        "filter[platform]": "IOS", "limit": 200,
        "fields[appStoreVersions]": "versionString,appStoreState,appVersionState"})["data"]
    # The states metadata can still change in, chosen by these: never by leaving out live ones.
    version = next((v for v in versions if state_of(v) in EDITABLE), None)
    if not version:
        raise RuntimeError("No iOS version in Prepare for Submission: create the next version in App Store Connect first")
    # App Store Connect makes a new version only once the one before was approved: a version alone is the app's first,
    # which asks no What's New.
    first = len(versions) == 1
    info = editable_info(client, app_id)
    infos = localizations(client, f"v1/appInfos/{info['id']}/appInfoLocalizations",
                          "appInfoLocalizations", INFO_FIELDS)
    texts = localizations(client, f"v1/appStoreVersions/{version['id']}/appStoreVersionLocalizations",
                          "appStoreVersionLocalizations", VERSION_FIELDS)
    locales = {}
    for locale in sorted(set(infos) | set(texts)):
        entry = {field: (infos.get(locale, {}).get("attributes", {}).get(field)) for field in INFO_FIELDS}
        entry.update({field: (texts.get(locale, {}).get("attributes", {}).get(field)) for field in VERSION_FIELDS})
        entry["screenshots"] = {}
        if locale in texts:
            for shot_set in client.get(f"v1/appStoreVersionLocalizations/{texts[locale]['id']}/appScreenshotSets",
                                       {"fields[appScreenshotSets]": "screenshotDisplayType"})["data"]:
                shots = client.get(f"v1/appScreenshotSets/{shot_set['id']}/appScreenshots",
                                   {"fields[appScreenshots]": "fileName", "limit": 10})["data"]
                entry["screenshots"][shot_set["attributes"]["screenshotDisplayType"]] = len(shots)
        entry["missing"] = sorted(set(("app info",) if locale not in infos else ())
                                  | set(("version",) if locale not in texts else ()))
        locales[locale] = entry
    status, build = client.call("GET", f"v1/appStoreVersions/{version['id']}/build", {"fields[builds]": "version"})
    status_review, review = client.call("GET", f"v1/appStoreVersions/{version['id']}/appStoreReviewDetail")
    review_attributes = ((review.get("data") or {}).get("attributes") or {}) if status_review == 200 else {}
    return {
        "app": {"id": app["id"], "bundleId": app["attributes"].get("bundleId"),
                "primaryLocale": app["attributes"].get("primaryLocale")},
        "version": {"id": version["id"], "versionString": version["attributes"]["versionString"],
                    "state": state_of(version), "first": first,
                    "build": ((build.get("data") or {}).get("attributes") or {}).get("version") if status == 200 else None},
        "appInfo": {"id": info["id"], "state": state_of(info)},
        # Only whether App Review's contact is filled in: the names and number stay in App Store Connect.
        "review": {"contact": all(review_attributes.get(key) for key in
                                  ("contactFirstName", "contactLastName", "contactEmail", "contactPhone")),
                   "demoAccountRequired": review_attributes.get("demoAccountRequired"),
                   "notes": bool(review_attributes.get("notes"))},
        "locales": locales,
    }


def check(proposal, current=None):
    """(problems, warnings) for a proposal. Problems stop `apply`: over a limit, unknown fields, a
    locale without a name, keywords check.check refuses. Warnings are for whoever approves it: keyword room wasted
    or repeated (check.check's, per locale)."""
    problems, warnings = [], []
    if not proposal.get("version"):
        problems.append("the proposal has no version")
    if not proposal.get("locales"):
        problems.append("the proposal has no locales")
    current_locales = (current or {}).get("locales", {})
    for locale, fields in sorted(proposal.get("locales", {}).items()):
        for field in sorted(set(fields) - set(FIELDS)):
            problems.append(f"{locale}: unknown field {field}")
        for field in sorted(field for field, value in fields.items() if value is not None and not isinstance(value, str)):
            problems.append(f"{locale}: {field} isn't text")
        fields = {field: value for field, value in fields.items() if isinstance(value, str)}
        merged = {**current_locales.get(locale, {}), **{k: v for k, v in fields.items() if v is not None}}
        # Limits on what the proposal sets; keyword rules against the name and subtitle the locale will have.
        found = rules.check(**{field: fields.get(field) for field in rules.LIMITS if field not in ("name", "subtitle")},
                            name=merged.get("name"), subtitle=merged.get("subtitle"))
        problems += [f"{locale}: {problem}" for problem in found["problems"]]
        warnings += [f"{locale}: {warning}" for warning in found["warnings"]]
        if not merged.get("name"):
            problems.append(f"{locale}: no name")
        if current is not None:
            # What App Store Connect asks of every locale before it takes the version for review.
            if not merged.get("whatsNew") and not current["version"].get("first"):
                problems.append(f"{locale}: no What's New (an update needs it)")
            for field, label in (("description", "description"), ("keywords", "keywords"),
                                 ("supportUrl", "support URL")):
                if not merged.get(field):
                    problems.append(f"{locale}: no {label}")
        for field in ("marketingUrl", "supportUrl", "privacyPolicyUrl", "privacyChoicesUrl"):
            if fields.get(field) and not fields[field].startswith("https://"):
                problems.append(f"{locale}: {field} isn't an https:// URL")
    return problems, warnings


def changes(proposal, current):
    """[(locale, field, old, new)] for what the proposal changes."""
    found = []
    for locale, fields in sorted(proposal["locales"].items()):
        before = current["locales"].get(locale, {})
        for field in FIELDS:
            if field in fields and fields[field] is not None and fields[field] != before.get(field):
                found.append((locale, field, before.get(field), fields[field]))
    return found


def write(client, kind, item_id, attributes, parent=None, locale=None):
    """PATCH an existing localization, or POST a new one under `parent` (kind, id)."""
    if item_id:
        status, body = client.call("PATCH", f"v1/{kind}/{item_id}", body={"data": {
            "type": kind, "id": item_id, "attributes": attributes}})
        expected = 200
    else:
        status, body = client.call("POST", f"v1/{kind}", body={"data": {
            "type": kind, "attributes": {"locale": locale, **attributes},
            "relationships": {parent[0]: {"data": {"type": parent[0] + "s", "id": parent[1]}}}}})
        expected = 201
    if status != expected:  # with the locale in the message, which App Store Connect's own errors lack
        raise RuntimeError(f"{kind} {locale or item_id}: {status} {errors(body)}")


def apply(client, app_id, proposal, really, out=print):
    current = read(client, app_id)
    version = current["version"]["versionString"]
    if proposal.get("version") != version:
        raise RuntimeError(f"The proposal is for {proposal.get('version')}, App Store Connect is preparing {version}")
    problems, warnings = check(proposal, current)
    for warning in warnings:
        out(f"warning: {warning}")
    if problems:
        raise RuntimeError("The proposal doesn't pass:\n  " + "\n  ".join(problems))
    found = changes(proposal, current)
    out(f"Version {version} ({current['version']['state']}): {len(found)} changes"
        + ("" if really else ", dry run: nothing changes without --apply"))
    for locale, field, old, new in found:
        out(f"  {locale} {field}: {short(old)} → {short(new)}")
    if not really or not found:
        return found
    info_ids = {locale: item["id"] for locale, item in localizations(
        client, f"v1/appInfos/{current['appInfo']['id']}/appInfoLocalizations", "appInfoLocalizations", ()).items()}
    text_ids = {locale: item["id"] for locale, item in localizations(
        client, f"v1/appStoreVersions/{current['version']['id']}/appStoreVersionLocalizations",
        "appStoreVersionLocalizations", ()).items()}
    for locale in sorted({locale for locale, *_ in found}):
        changed = {field: new for loc, field, _, new in found if loc == locale}
        info = {field: value for field, value in changed.items() if field in INFO_FIELDS}
        text = {field: value for field, value in changed.items() if field in VERSION_FIELDS}
        # A new locale's app info needs its name before its version localization can exist.
        if info or locale not in info_ids:
            new = locale not in info_ids
            if new and "name" not in info:
                info["name"] = proposal["locales"][locale]["name"]
            write(client, "appInfoLocalizations", info_ids.get(locale), info,
                  ("appInfo", current["appInfo"]["id"]), locale)
            if new and locale not in text_ids:
                # App Store Connect makes the version's localization along with the app info's (empty): update
                # it rather than create a second one, which it refuses with a 409 (en-GB, 2026-10-24).
                text_ids = {loc: item["id"] for loc, item in localizations(
                    client, f"v1/appStoreVersions/{current['version']['id']}/appStoreVersionLocalizations",
                    "appStoreVersionLocalizations", ()).items()}
        if text or locale not in text_ids:
            write(client, "appStoreVersionLocalizations", text_ids.get(locale), text,
                  ("appStoreVersion", current["version"]["id"]), locale)
    out("Written. Read it back with `asco listing read` to check.")
    return found


def short(text, length=60):
    if text is None:
        return "(empty)"
    flat = " ".join(text.split())
    return repr(flat if len(flat) <= length else flat[:length - 1] + "…")
