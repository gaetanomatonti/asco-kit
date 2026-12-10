"""In-app events: an app's events on App Store Connect, a proposal to create or change one, and its submission to App
Review. How the card and details page look is App Store Connect's own preview (the event's page there): none is drawn
here.

- **Events** (`events()`): `apps/{id}/appEvents` with their localizations (name, short and long description) in the
  same request. `media()` adds what each localization shows: the event card and the details page, placed from the
  App Asset Library (`appEventLocalizations/{id}/placements`) or uploaded the old way (`appEventScreenshots`,
  `appEventVideoClips`).
- **A proposal** is JSON, what `read()` gives and `apply()` takes:

      {"id": "…",                      # absent: a new event, created as a draft
       "referenceName": "Summer challenge",
       "badge": "CHALLENGE", "purpose": "KEEP_ACTIVE_USERS_INFORMED", "priority": "NORMAL",
       "deepLink": "https://acme.example/events/summer", "purchaseRequirement": "…", "primaryLocale": "en-US",
       "territorySchedules": [{"territories": ["USA", "ITA"], "publishStart": "2027-06-01T09:00:00Z",
                               "eventStart": "2027-06-08T09:00:00Z", "eventEnd": "2027-06-30T21:00:00Z"}],
       "locales": {"en-US": {"name": "…", "shortDescription": "…", "longDescription": "…"}, "it": {…}}}

  Only the fields it lists are written; the others stay as they are. `territorySchedules` is written whole.
- **Submission** (`submit()`): the event alone in a review submission (`reviewSubmissions`, an item with
  `appEvent`, then `submitted: true`). A submission App Store Connect is already preparing with anything else in it
  (a version, a custom product page) is never sent from here: that would submit those too.

Writes go through the App Manager key (Touch ID), with a client allowed only those requests (asc.APP_EVENTS,
asc.EVENT_REVIEW): never a version, a price, or an event deleted.
"""
import datetime
import json
import math
import urllib.parse

from . import listing
from .asc import linked, localizations, pages

BADGES = ("LIVE_EVENT", "PREMIERE", "CHALLENGE", "COMPETITION", "NEW_SEASON", "MAJOR_UPDATE", "SPECIAL_EVENT")
PURPOSES = ("APPROPRIATE_FOR_ALL_USERS", "ATTRACT_NEW_USERS", "KEEP_ACTIVE_USERS_INFORMED", "BRING_BACK_LAPSED_USERS")
PRIORITIES = ("HIGH", "NORMAL")
# App Store Connect's choices for what the event needs bought (not an enum in the API's specification: a value outside
# these is a warning, not a problem).
PURCHASES = ("NO_COST_ASSOCIATED", "IN_APP_PURCHASE", "SUBSCRIPTION", "IN_APP_PURCHASE_AND_SUBSCRIPTION",
             "IN_APP_PURCHASE_OR_SUBSCRIPTION")
EVENT_FIELDS = ("referenceName", "badge", "deepLink", "purchaseRequirement", "primaryLocale", "priority", "purpose",
                "territorySchedules")
TEXT_FIELDS = ("name", "shortDescription", "longDescription")
# App Store Connect's limits, in characters (Apple's "In-app events" reference in App Store Connect Help).
LIMITS = {"referenceName": 64, "name": 30, "shortDescription": 50, "longDescription": 120}
MAX_DAYS = 31        # an event lasts at most 31 days
MAX_PROMOTION = 14   # and shows at most 14 days before it starts
# States App Store Connect takes no changes in: App Review has it, or it's over.
LOCKED = ("WAITING_FOR_REVIEW", "IN_REVIEW", "PAST", "ARCHIVED")
SUBMITTABLE = ("DRAFT", "READY_FOR_REVIEW", "REJECTED")
# States that count against App Store Connect's limit of approved events at a time.
COUNTED = ("WAITING_FOR_REVIEW", "IN_REVIEW", "ACCEPTED", "APPROVED", "PUBLISHED")
MAX_APPROVED = 10
# Media App Review can't take yet: failed, or still uploading or processing.
UNREADY_MEDIA = ("FAILED", "ASSET_PROCESSING", "AWAITING_UPLOAD", "UPLOAD_COMPLETE")
# Submissions App Store Connect keeps open for the app: being prepared, or sent back by App Review.
OPEN_SUBMISSIONS = ("READY_FOR_REVIEW", "UNRESOLVED_ISSUES")
# Media: the card in Today, search and the product page, and the details page it opens.
SLOTS = {"EVENT_CARD": "card", "EVENT_DETAILS_PAGE": "details",
         "EVENT_CARD_ASSET": "card", "EVENT_DETAILS_PAGE_ASSET": "details"}
SCHEDULE_FIELDS = ("territories", "publishStart", "eventStart", "eventEnd")
# What a review submission's item can hold besides an event: any of these means more than the event goes to review.
ITEM_KINDS = ("appStoreVersion", "appCustomProductPageVersion", "appStoreVersionExperiment",
              "appStoreVersionExperimentV2", "appEvent", "appAssetLibraryImage", "appAssetLibraryVideo",
              "backgroundAssetVersion", "gameCenterAchievementVersion", "gameCenterActivityVersion",
              "gameCenterChallengeVersion", "gameCenterLeaderboardSetVersion", "gameCenterLeaderboardVersion",
              "inAppPurchaseVersion", "subscriptionVersion", "subscriptionGroupVersion", "retentionMessageVersion")


# Reading

def row(item, included):
    a = item.get("attributes") or {}
    locales = {}
    for i in linked(item, "localizations"):
        text = included.get(("appEventLocalizations", i))
        if text and text.get("locale"):
            locales[text["locale"]] = {"id": i, **{f: text.get(f) for f in TEXT_FIELDS}}
    schedules = [{f: s.get(f) for f in SCHEDULE_FIELDS} for s in a.get("territorySchedules") or []]
    return {"id": item["id"], "referenceName": a.get("referenceName") or "", "state": a.get("eventState") or "",
            "badge": a.get("badge"), "purpose": a.get("purpose"), "priority": a.get("priority"),
            "deepLink": a.get("deepLink"), "purchaseRequirement": a.get("purchaseRequirement"),
            "primaryLocale": a.get("primaryLocale"), "territorySchedules": schedules,
            "locales": dict(sorted(locales.items()))}


def events(client, app_id):
    """The app's events, as App Store Connect lists them: [{id, referenceName, state, badge, …, territorySchedules,
    locales: {locale: {id, name, shortDescription, longDescription}}}]."""
    found = []
    for body in pages(client, f"v1/apps/{app_id}/appEvents", {
            "include": "localizations", "limit": 200, "limit[localizations]": 50,
            "fields[appEventLocalizations]": "locale," + ",".join(TEXT_FIELDS)}):
        included = {(i["type"], i["id"]): i.get("attributes") or {} for i in body.get("included", [])}
        found += [row(item, included) for item in body.get("data", [])]
    return found


def find(found, which):
    """One event among `found`, by its id or its reference name (any case)."""
    matches = [e for e in found if e["id"] == which] or \
              [e for e in found if e["referenceName"].lower() == (which or "").lower()]
    if not matches:
        names = ", ".join(repr(e["referenceName"]) for e in found) or "none"
        raise RuntimeError(f"no in-app event {which!r} (the app's: {names})")
    if len(matches) > 1:
        raise RuntimeError(f"{len(matches)} events are called {which!r}: name one by its id "
                           f"({', '.join(e['id'] for e in matches)})")
    return matches[0]


def span(event):
    """(eventStart, eventEnd) across the event's territories: the earliest start and the latest end, or None."""
    schedules = event.get("territorySchedules") or []
    return (min((x["eventStart"] for x in schedules if x.get("eventStart")), default=None),
            max((x["eventEnd"] for x in schedules if x.get("eventEnd")), default=None))


def media(client, event, locales=None):
    """{locale: {"card"|"details": {kind, name, state, source}}}: what each localization (or only `locales`) shows,
    placed from the Asset Library or, where that leaves a slot empty, uploaded in App Store Connect."""
    found = {}
    for locale, text in event["locales"].items():
        if locales and locale not in locales:
            continue
        shown = found.setdefault(locale, {})
        for body in pages(client, f"v1/appEventLocalizations/{text['id']}/placements",
                          {"include": "image,video", "limit": 50}):
            included = {(i["type"], i["id"]): i.get("attributes") or {} for i in body.get("included", [])}
            for item in body.get("data", []):
                a = item.get("attributes") or {}
                slot = SLOTS.get(a.get("placementType"))
                kind = next((k for k in ("image", "video") if linked(item, k)), None)
                if not slot or not kind:
                    continue
                asset = included.get((assets_kind(kind), linked(item, kind)[0]), {})
                shown[slot] = {"kind": kind, "name": asset.get("referenceName") or asset.get("fileName") or "",
                               "state": a.get("state") or asset.get("state") or "", "source": "asset library"}
        for kind, path in (("image", "appEventScreenshots"), ("video", "appEventVideoClips")):
            if len(shown) == 2:
                break
            for item in client.get(f"v1/appEventLocalizations/{text['id']}/{path}").get("data", []):
                a = item.get("attributes") or {}
                slot = SLOTS.get(a.get("appEventAssetType"))
                if slot and slot not in shown:
                    shown[slot] = {"kind": kind, "name": a.get("fileName") or "", "source": "upload",
                                   "state": (a.get("assetDeliveryState") or {}).get("state") or ""}
    return found


def assets_kind(kind):
    return "appAssetLibraryImages" if kind == "image" else "appAssetLibraryVideos"


def read(event):
    """The event as a proposal: what to edit and give back to `apply()`."""
    return {"id": event["id"], **{f: event.get(f) for f in EVENT_FIELDS},
            "locales": {locale: {f: text.get(f) for f in TEXT_FIELDS} for locale, text in event["locales"].items()}}


# Checking

def parse_time(value):
    """An ISO 8601 time with its zone (App Store Connect's), or None."""
    try:
        found = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return found if found.tzinfo else None


def days(length):
    """A length of time in days, any part of a day counted: 31 days and an hour is 32."""
    return math.ceil(length.total_seconds() / 86400)


def check(proposal, current=None, now=None):
    """(problems, warnings) for a proposal. Problems stop `apply`: unknown fields or values, texts over App Store
    Connect's limits, schedules it refuses. `current` is the event on App Store Connect when the proposal changes one."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if not isinstance(proposal, dict):
        return ["the proposal isn't a JSON object"], []
    problems, warnings = [], []
    for field in ("referenceName", "badge", "deepLink", "purchaseRequirement", "primaryLocale", "priority", "purpose"):
        if proposal.get(field) is not None and not isinstance(proposal[field], str):
            problems.append(f"{field} isn't text")
    proposal = {k: v for k, v in proposal.items() if not (k in EVENT_FIELDS and k != "territorySchedules"
                                                           and v is not None and not isinstance(v, str))}
    for field in sorted(set(proposal) - set(EVENT_FIELDS) - {"id", "locales"}):
        problems.append(f"unknown field {field}")
    merged = {**{f: (current or {}).get(f) for f in EVENT_FIELDS},
              **{f: proposal[f] for f in EVENT_FIELDS if proposal.get(f) is not None}}
    if not merged.get("referenceName"):
        problems.append("no referenceName (the event's name in App Store Connect, never shown on the store)")
    for field, allowed in (("badge", BADGES), ("purpose", PURPOSES), ("priority", PRIORITIES)):
        if proposal.get(field) is not None and proposal[field] not in allowed:
            problems.append(f"{field} {proposal[field]!r} isn't one of {', '.join(allowed)}")
    if proposal.get("purchaseRequirement") is not None and proposal["purchaseRequirement"] not in PURCHASES:
        warnings.append(f"purchaseRequirement {proposal['purchaseRequirement']!r} isn't one App Store Connect is known "
                        f"to take ({', '.join(PURCHASES)})")
    name = proposal.get("referenceName")
    if isinstance(name, str) and len(name) > LIMITS["referenceName"]:
        problems.append(f"referenceName: {len(name)} characters, over {LIMITS['referenceName']}")
    link = proposal.get("deepLink")
    if link is not None and not urllib.parse.urlsplit(link).scheme:
        problems.append(f"deepLink {link!r} isn't a URL (a universal link, or the app's own scheme)")
    schedules = proposal.get("territorySchedules")
    if schedules is not None:
        if not isinstance(schedules, list) or not schedules:
            problems.append("territorySchedules: a list of {territories, publishStart, eventStart, eventEnd}")
            schedules = []
        for number, schedule in enumerate(schedules, 1):
            where = f"schedule {number}"
            if not isinstance(schedule, dict):
                problems.append(f"{where}: not an object")
                continue
            for field in sorted(set(schedule) - set(SCHEDULE_FIELDS)):
                problems.append(f"{where}: unknown field {field}")
            territories = schedule.get("territories")
            if not territories or not all(isinstance(t, str) and len(t) == 3 and t.isupper() for t in territories):
                problems.append(f"{where}: territories are App Store Connect's three-letter codes (USA, ITA, …)")
            times = {f: parse_time(schedule.get(f)) for f in ("publishStart", "eventStart", "eventEnd")}
            for field, value in times.items():
                if value is None:
                    problems.append(f"{where}: {field} isn't an ISO 8601 time with its zone (2027-06-08T09:00:00Z)")
            if None in times.values():
                continue
            publish, start, end = times["publishStart"], times["eventStart"], times["eventEnd"]
            if end <= start:
                problems.append(f"{where}: eventEnd is before eventStart")
            elif end - start > datetime.timedelta(days=MAX_DAYS):
                problems.append(f"{where}: lasts {days(end - start)} days, over {MAX_DAYS}")
            if publish > start:
                problems.append(f"{where}: publishStart is after eventStart")
            elif start - publish > datetime.timedelta(days=MAX_PROMOTION):
                problems.append(f"{where}: shows {days(start - publish)} days before it starts, over {MAX_PROMOTION}")
            if end <= now:
                problems.append(f"{where}: already over")
            elif publish <= now:
                warnings.append(f"{where}: publishStart is past: it shows as soon as App Review approves it")
    locales = proposal.get("locales") or {}
    if not isinstance(locales, dict):
        problems.append("locales: an object of {locale: {name, shortDescription, longDescription}}")
        locales = {}
    current_locales = (current or {}).get("locales") or {}
    for locale, fields in sorted(locales.items()):
        if not isinstance(fields, dict):
            problems.append(f"{locale}: an object of {{name, shortDescription, longDescription}}")
            continue
        for field in sorted(set(fields) - set(TEXT_FIELDS)):
            problems.append(f"{locale}: unknown field {field}")
        for field in TEXT_FIELDS:
            value = fields.get(field)
            if value is not None and not isinstance(value, str):
                problems.append(f"{locale}: {field} isn't text")
            elif value and len(value) > LIMITS[field]:
                problems.append(f"{locale}: {field} is {len(value)} characters, over {LIMITS[field]}")
            elif value is not None and value != value.strip():
                warnings.append(f"{locale}: {field} starts or ends with spaces")
        merged_text = {**{f: (current_locales.get(locale) or {}).get(f) for f in TEXT_FIELDS},
                       **{f: v for f, v in fields.items() if v is not None}}
        missing = [f for f in TEXT_FIELDS if not merged_text.get(f)]
        if missing:
            warnings.append(f"{locale}: no {', '.join(missing)} yet (App Review needs all three)")
    primary = merged.get("primaryLocale")
    if primary and primary not in locales and primary not in current_locales:
        warnings.append(f"no texts in the primary locale {primary}")
    if current and current.get("state") in LOCKED:
        problems.append(f"the event is {current['state']}: App Store Connect takes no changes now")
    return problems, warnings


def ready(event, shown):
    """What App Review needs that the event lacks: [problem]. `shown` is `media(…)` (the primary locale's is enough)."""
    problems = [f"no {field}" for field in ("badge", "purpose", "priority", "primaryLocale") if not event.get(field)]
    if not event.get("territorySchedules"):
        problems.append("no schedule (territories, publish, start and end)")
    primary = event.get("primaryLocale")
    for locale in sorted(set(event["locales"]) | ({primary} if primary else set())):
        missing = [f for f in TEXT_FIELDS if not (event["locales"].get(locale) or {}).get(f)]
        if missing:
            problems.append(f"{locale}: no {', '.join(missing)}")
    slots = (shown or {}).get(primary) or {}
    for slot in ("card", "details") if primary else ():
        if slot not in slots:
            problems.append(f"{primary}: no {slot} image or video")
        elif slots[slot]["state"] in UNREADY_MEDIA:
            problems.append(f"{primary}: the {slot}'s {slots[slot]['kind']} is {slots[slot]['state']}")
    return problems


# Writing

def changes(proposal, current):
    """[(where, field, old, new)] for what the proposal changes: where is "event" or a locale."""
    before = current or {"locales": {}}
    found = [("event", f, before.get(f), proposal[f]) for f in EVENT_FIELDS
             if f in proposal and proposal[f] is not None and proposal[f] != before.get(f)]
    for locale, fields in sorted((proposal.get("locales") or {}).items()):
        old = before["locales"].get(locale) or {}
        found += [(locale, f, old.get(f), fields[f]) for f in TEXT_FIELDS
                  if fields.get(f) is not None and fields[f] != old.get(f)]
    return found


def shown_value(value):
    return listing.short(value if not isinstance(value, list) else json.dumps(value, ensure_ascii=False))


def apply(writer, app_id, proposal, current, every_event, out=print):
    """Check the proposal, say what it changes, and with a `writer` write it: create the event when `current` is None
    (a draft), then each locale's texts. `every_event` is the app's (a new event can't take a name one has).
    (changes, the event's id or None)."""
    problems, warnings = check(proposal, current)
    name = (proposal.get("referenceName") or "") if isinstance(proposal, dict) else ""
    taken = [e["id"] for e in every_event if e["referenceName"].lower() == name.lower() and e is not current]
    if taken and name:
        problems.append(f"the app already has an event called {name!r} ({', '.join(taken)}): change that one with "
                        "its id in the proposal, or pick another reference name")
    for warning in warnings:
        out(f"warning: {warning}")
    if problems:
        raise RuntimeError("The proposal doesn't pass:\n  " + "\n  ".join(problems))
    found = changes(proposal, current)
    label = f"{current['referenceName']!r} ({current['state']})" if current else \
        f"new event {proposal.get('referenceName')!r}, created as a draft"
    out(f"In-app event {label}: {len(found)} changes" + ("" if writer else ", dry run: nothing changes without --apply"))
    for where, field, old, new in found:
        out(f"  {where} {field}: {shown_value(old)} → {shown_value(new)}")
    if not writer or not found:
        return found, None
    attributes = {f: new for where, f, _, new in found if where == "event"}
    if current is None:
        event_id = writer.call("POST", "v1/appEvents", expect=(201,), body={"data": {
            "type": "appEvents", "attributes": attributes,
            "relationships": {"app": {"data": {"type": "apps", "id": str(app_id)}}}}})[1]["data"]["id"]
        out(f"  created {event_id}")
        # App Store Connect may make the primary locale's localization with the event: update it, not a second one.
        existing = {locale: item["id"] for locale, item in localizations(
            writer, f"v1/appEvents/{event_id}/localizations", "appEventLocalizations", ()).items()}
    else:
        event_id = current["id"]
        existing = {locale: text["id"] for locale, text in current["locales"].items()}
        if attributes:
            writer.call("PATCH", f"v1/appEvents/{event_id}", expect=(200,), body={"data": {
                "type": "appEvents", "id": event_id, "attributes": attributes}})
    try:
        for locale in sorted({where for where, *_ in found if where != "event"}):
            texts = {f: new for where, f, _, new in found if where == locale}
            listing.write(writer, "appEventLocalizations", existing.get(locale), texts, ("appEvent", event_id), locale)
    except RuntimeError as error:
        raise RuntimeError(f"{error}\n  Event {event_id} is on App Store Connect: put \"id\": \"{event_id}\" in the "
                           "proposal and apply it again for the rest.")
    return found, event_id


def open_submission(client, app_id):
    """The review submission App Store Connect is preparing for the app (not sent yet) and its items:
    (id or None, [{kinds: [relationship], event: id or None}]). An item whose kind isn't known has no kinds."""
    found = client.get("v1/reviewSubmissions", {"filter[app]": str(app_id), "filter[platform]": "IOS",
                                                "filter[state]": ",".join(OPEN_SUBMISSIONS), "limit": 10})["data"]
    if not found:
        return None, []
    items = []
    for body in pages(client, f"v1/reviewSubmissions/{found[0]['id']}/items",
                      {"include": ",".join(ITEM_KINDS), "limit": 200}):
        items += [{"kinds": [k for k in ITEM_KINDS if linked(item, k)], "event": next(iter(linked(item, "appEvent")), None)}
                  for item in body.get("data", [])]
    return found[0]["id"], items


def submit_plan(reader, app_id, event, every_event):
    """{submission, add, events, problems, warnings}: the submission to use (None: a new one), whether the event needs
    adding, the other events going with it, what stops the submit and what to know first."""
    submission, items = open_submission(reader, app_id)
    problems = [] if event["state"] in SUBMITTABLE else \
        [f"the event is {event['state']}: only {', '.join(SUBMITTABLE)} go to App Review"]
    problems += ready(event, media(reader, event, [event.get("primaryLocale")]))
    problems += alone(items, event)
    counted = [e for e in every_event if e["state"] in COUNTED and e["id"] != event["id"]]
    warnings = [f"{len(counted)} other events are approved, published or in review: App Store Connect allows "
                f"{MAX_APPROVED} approved at a time"] if len(counted) >= MAX_APPROVED else []
    return {"submission": submission, "add": not any(i["event"] == event["id"] for i in items),
            "problems": problems, "warnings": warnings}


def alone(items, event):
    """[problem] when a submission's items hold anything besides the event: it would go to App Review too."""
    others = sorted({", ".join(i["kinds"]) or "something asco-kit doesn't know" for i in items
                     if i["kinds"] != ["appEvent"]})
    others += [f"in-app event {i['event']}" for i in items if i["kinds"] == ["appEvent"] and i["event"] != event["id"]]
    if not others:
        return []
    return [f"App Store Connect has an open submission with {'; '.join(others)}: sending it would submit those too. "
            "Submit from App Store Connect, or take them out of that submission"]


def submit(writer, app_id, event, plan):
    """Send the event to App Review in `plan`'s submission (submit_plan), or a new one. The submission's id."""
    if plan["problems"]:
        raise RuntimeError("not ready for App Review:\n  " + "\n  ".join(plan["problems"]))
    submission = plan["submission"] or writer.call("POST", "v1/reviewSubmissions", expect=(201,), body={"data": {
        "type": "reviewSubmissions", "attributes": {"platform": "IOS"},
        "relationships": {"app": {"data": {"type": "apps", "id": str(app_id)}}}}})[1]["data"]["id"]
    if plan["submission"]:
        # Again with the key that writes, after its Touch ID: the submission may have changed since the plan.
        again, items = open_submission(writer, app_id)
        if again != plan["submission"] or alone(items, event):
            raise RuntimeError("the open submission changed since the dry run: run submit again")
    if plan["add"]:
        writer.call("POST", "v1/reviewSubmissionItems", expect=(201,), body={"data": {
            "type": "reviewSubmissionItems", "relationships": {
                "reviewSubmission": {"data": {"type": "reviewSubmissions", "id": submission}},
                "appEvent": {"data": {"type": "appEvents", "id": event["id"]}}}}})
    try:
        writer.call("PATCH", f"v1/reviewSubmissions/{submission}", expect=(200,), body={"data": {
            "type": "reviewSubmissions", "id": submission, "attributes": {"submitted": True}}})
    except RuntimeError as error:
        raise RuntimeError(f"{error}\n  The event is in a submission App Store Connect is preparing, not sent: "
                           "fix what it says and run again (it reuses that submission), or submit it in App Store "
                           "Connect.")
    return submission
