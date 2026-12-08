"""`asco ads` that writes: pause or enable a campaign, an ad group or a keyword, change a bid or a daily budget, add
keywords and negative keywords. Nothing else: no campaign is created or deleted here.

https://developer.apple.com/documentation/apple-ads-platform-api (read on 2026-12-08, version 1.1)

- Every action is first a **plan**: what is there now, read from Apple, and the requests that would change it.
  The CLI prints the plan and stops; with `--apply` it asks for Touch ID and sends exactly those requests.
- Updates are PUTs with only the fields that change (`PUT campaigns/{id}`, `adgroups/{id}`, `keywords/{id}`). A
  keyword's text and match type can't change: a different match is a new keyword. Keywords and negative keywords are
  added in one bulk request each, all or nothing (`allowPartialSuccess` false).
- An ad group's bid lives in its bid strategy, and Apple wants the strategy's type and goal sent along with it.
- Money goes as Apple's decimal strings in the account's currency, with at most two decimals. A bid above
  MAX_BID or a daily budget above MAX_BUDGET (bare numbers, whatever the currency) is refused unless forced: a
  typo here spends real money.
- Writes are never retried: a request that got no clear answer may have landed, and is reported as unknown.
- The confirmation is a prompt, not a lock: the Apple Ads key signs without asking, so the prompt (writer())
  guards this command, not the key. Another program running as the same user isn't stopped by it.
"""
import decimal
import unicodedata

from . import ads, campaigns, keys

# The only writes the Apple Ads client may send for these actions ("{id}" stands for one id).
WRITES = (("PUT", "campaigns/{id}"), ("PUT", "adgroups/{id}"), ("PUT", "keywords/{id}"),
          ("POST", "keywords/bulk-create"), ("POST", "negative-keywords/bulk-create"))
MATCHES = ("EXACT", "BROAD")
NEGATIVE_MATCHES = ("EXACT", "BROAD", "PHRASE")
MAX_BID, MAX_BUDGET = 3.0, 20.0


def amount(text, ceiling, what, force=False):
    """A money amount as a Decimal with two decimals. Refused: anything that isn't a plain positive number of at
    most two decimals (so what is shown is what is sent), and anything above `ceiling` unless forced. The ceilings
    are bare numbers in the ad account's currency."""
    try:
        value = decimal.Decimal(str(text))
    except decimal.InvalidOperation:
        raise RuntimeError(f"{what} {text!r}: not an amount")
    if not value.is_finite() or value <= 0 or value != value.quantize(decimal.Decimal("0.01")):
        raise RuntimeError(f"{what} {text}: a positive amount with at most two decimals, like 1.20")
    if value > decimal.Decimal(str(ceiling)) and not force:
        raise RuntimeError(f"{what} {value}: above {ceiling:.2f}; --force sends a higher one")
    return value.quantize(decimal.Decimal("0.01"))


def same(current, value):
    """Whether the amount Apple has (a float or None) is already `value`."""
    return current is not None and decimal.Decimal(str(current)).quantize(decimal.Decimal("0.01")) == value


def money(value, currency):
    if not currency:
        raise RuntimeError("no currency read for this bid or budget, so it can't be sent")
    return {"amount": f"{value:.2f}", "currency": currency}


def clean(term):
    """A term as Apple compares it, near enough: one form of each accented letter, no case, single spaces."""
    return " ".join(unicodedata.normalize("NFC", term).casefold().split())


def pick(rows, wanted, kind, where):
    """The one row `wanted` names: its ID or its whole name first, part of its name only when neither matches."""
    exact = [row for row in rows if str(row["id"]) == wanted or (row["name"] or "").casefold() == wanted.casefold()]
    found = exact or [row for row in rows if wanted.casefold() in (row["name"] or "").casefold()]
    if len(found) != 1:
        raise RuntimeError(f"{where}: {len(found)} {kind}s match {wanted!r}"
                           + (": " + ", ".join(str(row["name"]) for row in found) if found else ""))
    return found[0]


def adgroups(client, campaign_id):
    """[{id, name, status, bid, currency, strategy}] of a campaign's ad groups."""
    rows = client.query("adgroups/query", {"filters": [{"field": "campaignId", "operator": "EQUALS", "value": campaign_id}]},
                        page_size=1000)
    return [{"id": g.get("id"), "name": g.get("name"), "status": g.get("status"),
             "bid": campaigns.amount((g.get("bidStrategy") or {}).get("bid")),
             "currency": ((g.get("bidStrategy") or {}).get("bid") or {}).get("currency"),
             "strategy": g.get("bidStrategy") or {}} for g in rows
            if not g.get("deleted") and g.get("campaignId") in (None, campaign_id)]  # Apple's filter, checked


def keywords(client, adgroup_id):
    """[{id, text, match, status, bid}] of an ad group's keywords."""
    rows = client.query("keywords/query", {"filters": [{"field": "adGroupId", "operator": "EQUALS", "value": adgroup_id}]},
                        page_size=1000)
    return [{"id": k.get("id"), "text": clean(k.get("text") or ""), "match": k.get("matchType"), "status": k.get("status"),
             "bid": campaigns.amount(k.get("bid"))} for k in rows
            if not k.get("deleted") and k.get("adGroupId") in (None, adgroup_id)]


def negatives(client, field, owner_id):
    """{(text, match)} of an ad group's negative keywords, or of a campaign's own. Apple's query wants a condition
    on the ad group either way: "no ad group" is what makes a negative keyword the campaign's (seen 2026-12-08)."""
    filters = [{"field": field, "operator": "EQUALS", "value": owner_id}]
    if field == "campaignId":
        filters.append({"field": "adGroupId", "operator": "IS_NULL"})
    rows = client.query("negative-keywords/query", {"filters": filters}, page_size=1000)
    return {(clean(k.get("text") or ""), k.get("matchType")) for k in rows if not k.get("deleted")}


def one_adgroup(client, campaign, name):
    """The campaign's ad group `name` names (pick()); the only one when no name is given."""
    found = adgroups(client, campaign["id"])
    if name:
        return pick(found, name, "ad group", campaign["name"])
    if len(found) != 1:
        raise RuntimeError(f"{campaign['name']}: {len(found)} ad groups; say which with --adgroup")
    return found[0]


def matching(client, campaign, adgroup_name, text, match):
    """(ad group, keyword) for every keyword of the campaign that is `text`, in the ad group and match given or
    in all of them."""
    groups = [one_adgroup(client, campaign, adgroup_name)] if adgroup_name else adgroups(client, campaign["id"])
    found = [(group, keyword) for group in groups for keyword in keywords(client, group["id"])
             if keyword["text"] == clean(text) and (not match or keyword["match"] == match)]
    if not found:
        raise RuntimeError(f"{campaign['name']}: no keyword {text!r}" + (f" ({match})" if match else ""))
    return found


def change(what, before, after, method, path, body):
    return {"what": what, "before": before, "after": after, "method": method, "path": path, "body": body}


def status_plan(client, campaign, status, adgroup=None, keyword=None, match=None):
    """Pause or enable: the keyword (every match of it unless one is named), else the ad group, else the campaign.
    What already has the status is left out."""
    if keyword:
        rows = [change(f"keyword {k['text']} ({k['match']}) in {group['name']}", k["status"], status, "PUT",
                       f"keywords/{k['id']}", {"status": status})
                for group, k in matching(client, campaign, adgroup, keyword, match)]
    elif adgroup:
        group = one_adgroup(client, campaign, adgroup)
        rows = [change(f"ad group {group['name']}", group["status"], status, "PUT", f"adgroups/{group['id']}",
                       {"status": status})]
    else:
        rows = [change(f"campaign {campaign['name']}", campaign["status"], status, "PUT", f"campaigns/{campaign['id']}",
                       {"status": status})]
    return [row for row in rows if row["before"] != status]


def bid_plan(client, campaign, value, adgroup=None, keyword=None, match=None, force=False):
    """A keyword's bid, or an ad group's default bid when no keyword is named (manual bidding only: with another
    strategy the bid isn't the person's to set)."""
    value = amount(value, MAX_BID, "bid", force)
    if keyword:
        return [change(f"bid of {k['text']} ({k['match']}) in {group['name']}", k["bid"] if k["bid"] is not None
                       else f"ad group's ({group['bid']})", f"{value}", "PUT", f"keywords/{k['id']}",
                       {"bid": money(value, group["currency"] or campaign["currency"])})
                for group, k in matching(client, campaign, adgroup, keyword, match) if not same(k["bid"], value)]
    group = one_adgroup(client, campaign, adgroup)
    strategy = group["strategy"]
    if strategy.get("bidStrategyType") != "MANUAL_CPT" or not strategy.get("bidStrategyGoal"):
        raise RuntimeError(f"{group['name']}: its bid strategy is {strategy.get('bidStrategyType')}, not manual: "
                           "its bid can't be changed here")
    body = {"bidStrategy": {**strategy, "bid": money(value, group["currency"] or campaign["currency"])}}
    return [] if same(group["bid"], value) else [change(f"default bid of ad group {group['name']}", group["bid"],
                                                        f"{value}", "PUT", f"adgroups/{group['id']}", body)]


def budget_plan(campaign, value, force=False):
    value = amount(value, MAX_BUDGET, "daily budget", force)
    if same(campaign["budget"], value):
        return []
    return [change(f"daily budget of campaign {campaign['name']} ({campaign['currency']})", campaign["budget"], f"{value}",
                   "PUT", f"campaigns/{campaign['id']}", {"dailyBudget": {"value": money(value, campaign["currency"])}})]


def bulk(items):
    return {"allowPartialSuccess": False, "items": [{"correlationId": index, "data": data} for index, data in enumerate(items)]}


def add_plan(client, campaign, terms, adgroup=None, match="EXACT", bid=None, force=False):
    """New keywords in one ad group: those it doesn't already hold with that match. With no bid they follow the
    ad group's."""
    if match not in MATCHES:
        raise RuntimeError(f"match is one of {', '.join(MATCHES)}")
    bid = amount(bid, MAX_BID, "bid", force) if bid is not None else None
    group = one_adgroup(client, campaign, adgroup)
    held = {(k["text"], k["match"]): k["status"] for k in keywords(client, group["id"])}
    wanted = [term for term in dict.fromkeys(clean(t) for t in terms) if term]
    paused = [term for term in wanted if held.get((term, match)) == "PAUSED"]
    if paused:
        raise RuntimeError(f"{group['name']} already holds, paused: {', '.join(paused)}. Enable them instead "
                           "(asco ads enable … --keyword), and add the others")
    new = [term for term in wanted if (term, match) not in held]
    if not new:
        return []
    items = [{"adGroupId": group["id"], "text": term, "matchType": match, "status": "ENABLED",
              **({"bid": money(bid, group["currency"] or campaign["currency"])} if bid is not None else {})} for term in new]
    return [change(f"{len(new)} keywords ({match}) in {group['name']}: {', '.join(new)}", "absent",
                   f"enabled, bid {bid if bid is not None else 'of the ad group (' + str(group['bid']) + ')'}",
                   "POST", "keywords/bulk-create", bulk(items))]


def negative_plan(client, campaign, terms, adgroup=None, match="EXACT"):
    """New negative keywords: for the whole campaign, or for one ad group when it is named."""
    if match not in NEGATIVE_MATCHES:
        raise RuntimeError(f"match is one of {', '.join(NEGATIVE_MATCHES)}")
    if adgroup:
        group = one_adgroup(client, campaign, adgroup)
        owner, field, where = {"adGroupId": group["id"]}, "adGroupId", f"ad group {group['name']}"
    else:
        owner, field, where = {"campaignId": campaign["id"]}, "campaignId", f"campaign {campaign['name']}"
    held = negatives(client, field, owner[field])
    new = [term for term in dict.fromkeys(clean(t) for t in terms) if term and (term, match) not in held]
    if not new:
        return []
    items = [{**owner, "text": term, "matchType": match, "status": "ENABLED"} for term in new]
    return [change(f"{len(new)} negative keywords ({match}) in {where}: {', '.join(new)}", "absent", "enabled", "POST",
                   "negative-keywords/bulk-create", bulk(items))]


def describe(plan):
    """One sentence for the confirmation prompt: every change when they are few, else the first and the count."""
    said = [f"{row['what']}: {row['before']} → {row['after']}" for row in plan]
    return "; ".join(said) if len(said) <= 2 else f"{said[0]}; and {len(said) - 1} more changes"


def writer(account, plan):
    """A client that may send the plan's writes, made only after the person at this Mac confirmed them (Touch ID
    or the login password). The Apple Ads key itself doesn't ask: this prompt is what stands between a command
    and a change, so nothing else here builds such a client."""
    keys.confirm(f"change Apple Ads: {describe(plan)}"[:400])
    return ads.Ads(account, allow=WRITES)


def apply(client, plan):
    """Sends the plan's requests in order and stops at the first that isn't clearly done:
    [{what, state: done | failed | unknown, error}] of those sent. failed: Apple refused, nothing changed. unknown:
    no clear answer, it may have been applied."""
    out = []
    for row in plan:
        state, problem = "done", None
        try:
            answer = client.request(row["method"], row["path"], row["body"])
            if row["path"].endswith("bulk-create"):
                items, sent = answer.get("result"), len(row["body"]["items"])
                if not isinstance(items, list) or len(items) != sent:
                    state, problem = "unknown", "Apple's answer doesn't list every item; read the state again"
                else:
                    bad = [item for item in items if not isinstance(item, dict) or item.get("success") is False
                           or item.get("error")]
                    if bad:
                        state, problem = "failed", "; ".join(ads.describe(item) for item in bad)
            elif answer.get("error"):
                state, problem = "failed", ads.describe(answer)
        except ads.Unknown as error:
            state, problem = "unknown", str(error)
        except RuntimeError as error:
            state, problem = "failed", str(error)
        out.append({"what": row["what"], "state": state, "done": state == "done", "error": problem})
        if state != "done":
            break
    return out
