"""`asco ads` that writes: pause or enable a campaign, an ad group or a keyword, change a bid or a daily budget, add
keywords and negative keywords. Nothing else: no campaign is created or deleted here.

https://developer.apple.com/documentation/apple-ads-platform-api (read on 2026-12-08, version 1.1)

- Every action is first a **plan**: what is there now, read from Apple, and the requests that would change it.
  The CLI prints the plan and stops; with `--apply` it asks for Touch ID and sends exactly those requests.
- Updates are PUTs with only the fields that change (`PUT campaigns/{id}`, `adgroups/{id}`, `keywords/{id}`). A
  keyword's text and match type can't change: a different match is a new keyword. Keywords and negative keywords are
  added in one bulk request each, all or nothing (`allowPartialSuccess` false).
- An ad group's bid lives in its bid strategy, and Apple wants the strategy's type and goal sent along with it.
- Money goes as Apple's decimal strings in the account's currency. A bid above MAX_BID or a daily budget above
  MAX_BUDGET is refused unless forced: a typo here spends real money.
- Writes are never retried: a request that timed out may have landed. Read the state again instead.
"""
from . import ads, campaigns

# The only writes the Apple Ads client may send for these actions ("{id}" stands for one id).
WRITES = (("PUT", "campaigns/{id}"), ("PUT", "adgroups/{id}"), ("PUT", "keywords/{id}"),
          ("POST", "keywords/bulk-create"), ("POST", "negative-keywords/bulk-create"))
MATCHES = ("EXACT", "BROAD")
NEGATIVE_MATCHES = ("EXACT", "BROAD", "PHRASE")
MAX_BID, MAX_BUDGET = 3.0, 20.0


def money(value, currency):
    return {"amount": f"{value:.2f}", "currency": currency}


def clean(term):
    return " ".join(term.lower().split())


def adgroups(client, campaign_id):
    """[{id, name, status, bid, currency, strategy}] of a campaign's ad groups."""
    rows = client.query("adgroups/query", {"filters": [{"field": "campaignId", "operator": "EQUALS", "value": campaign_id}]},
                        page_size=1000)
    return [{"id": g.get("id"), "name": g.get("name"), "status": g.get("status"),
             "bid": campaigns.amount((g.get("bidStrategy") or {}).get("bid")),
             "currency": ((g.get("bidStrategy") or {}).get("bid") or {}).get("currency"),
             "strategy": g.get("bidStrategy") or {}} for g in rows if not g.get("deleted")]


def keywords(client, adgroup_id):
    """[{id, text, match, status, bid}] of an ad group's keywords."""
    rows = client.query("keywords/query", {"filters": [{"field": "adGroupId", "operator": "EQUALS", "value": adgroup_id}]},
                        page_size=1000)
    return [{"id": k.get("id"), "text": clean(k.get("text") or ""), "match": k.get("matchType"), "status": k.get("status"),
             "bid": campaigns.amount(k.get("bid"))} for k in rows if not k.get("deleted")]


def negatives(client, field, owner_id):
    """{(text, match)} of an ad group's negative keywords, or of a campaign's own. Apple's query wants a condition
    on the ad group either way: "no ad group" is what makes a negative keyword the campaign's (seen 2026-12-08)."""
    filters = [{"field": field, "operator": "EQUALS", "value": owner_id}]
    if field == "campaignId":
        filters.append({"field": "adGroupId", "operator": "IS_NULL"})
    rows = client.query("negative-keywords/query", {"filters": filters}, page_size=1000)
    return {(clean(k.get("text") or ""), k.get("matchType")) for k in rows if not k.get("deleted")}


def one_adgroup(client, campaign, name):
    """The campaign's ad group called `name` (its ID, or part of its name); the only one when no name is given."""
    found = adgroups(client, campaign["id"])
    if name:
        wanted = name.lower()
        found = [g for g in found if str(g["id"]) == wanted or wanted in (g["name"] or "").lower()]
    if len(found) != 1:
        raise RuntimeError(f"{campaign['name']}: {len(found)} ad groups match {name!r}; say which with --adgroup")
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
    """A keyword's bid, or an ad group's default bid when no keyword is named."""
    if value <= 0 or (value > MAX_BID and not force):
        raise RuntimeError(f"bid {value:.2f}: above {MAX_BID:.2f} (or not positive); --force sends a higher one")
    if keyword:
        return [change(f"bid of {k['text']} ({k['match']}) in {group['name']}", k["bid"] if k["bid"] is not None
                       else f"ad group's ({group['bid']})", value, "PUT", f"keywords/{k['id']}",
                       {"bid": money(value, group["currency"] or campaign["currency"])})
                for group, k in matching(client, campaign, adgroup, keyword, match) if k["bid"] != value]
    group = one_adgroup(client, campaign, adgroup)
    strategy = group["strategy"]
    if not strategy.get("bidStrategyType") or not strategy.get("bidStrategyGoal"):
        raise RuntimeError(f"{group['name']}: no bid strategy read, so its bid can't be changed here")
    body = {"bidStrategy": {"bidStrategyType": strategy["bidStrategyType"], "bidStrategyGoal": strategy["bidStrategyGoal"],
                            "bid": money(value, group["currency"] or campaign["currency"])}}
    return [] if group["bid"] == value else [change(f"default bid of ad group {group['name']}", group["bid"], value,
                                                    "PUT", f"adgroups/{group['id']}", body)]


def budget_plan(campaign, value, force=False):
    if value <= 0 or (value > MAX_BUDGET and not force):
        raise RuntimeError(f"daily budget {value:.2f}: above {MAX_BUDGET:.2f} (or not positive); --force sends a higher one")
    if not campaign.get("currency"):
        raise RuntimeError(f"{campaign['name']}: no daily budget read, so its currency is unknown")
    if campaign["budget"] == value:
        return []
    return [change(f"daily budget of campaign {campaign['name']} ({campaign['currency']})", campaign["budget"], value,
                   "PUT", f"campaigns/{campaign['id']}", {"dailyBudget": {"value": money(value, campaign["currency"])}})]


def bulk(items):
    return {"allowPartialSuccess": False, "items": [{"correlationId": index, "data": data} for index, data in enumerate(items)]}


def add_plan(client, campaign, terms, adgroup=None, match="EXACT", bid=None, force=False):
    """New keywords in one ad group: those it doesn't already hold with that match. With no bid they follow the
    ad group's."""
    if match not in MATCHES:
        raise RuntimeError(f"match is one of {', '.join(MATCHES)}")
    if bid is not None and (bid <= 0 or (bid > MAX_BID and not force)):
        raise RuntimeError(f"bid {bid:.2f}: above {MAX_BID:.2f} (or not positive); --force sends a higher one")
    group = one_adgroup(client, campaign, adgroup)
    held = {(k["text"], k["match"]) for k in keywords(client, group["id"])}
    new = [term for term in dict.fromkeys(clean(t) for t in terms) if term and (term, match) not in held]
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


def apply(client, plan):
    """Sends the plan's requests in order and stops at the first that fails: [{what, done, error}] of those sent."""
    out = []
    for row in plan:
        try:
            answer = client.request(row["method"], row["path"], row["body"])
            failed = [item for item in (answer.get("result") or []) if isinstance(item, dict) and item.get("success") is False] \
                if row["path"].endswith("bulk-create") else []
            problem = "; ".join(ads.describe(item) if item.get("error") else str(item) for item in failed) or None
            if answer.get("error") and not problem:
                problem = ads.describe(answer)
        except RuntimeError as error:
            problem = str(error)
        out.append({"what": row["what"], "done": problem is None, "error": problem})
        if problem:
            break
    return out
