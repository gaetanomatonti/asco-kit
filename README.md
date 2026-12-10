# asco-kit

**App Store Connect & Optimization** for any iOS app, from the command line: keyword rankings per
country, Apple Ads search term popularity, competitors, the listing texts on App Store Connect, reviews, sales and
App Store analytics, TestFlight builds and what crashes on people's devices. (Versions, sales and search are read
for iOS: a macOS-only app isn't covered.) A Claude Code skill (`skill/asco`) teaches agents to use it.

## What it does

| Area | Commands |
|---|---|
| **Search ranks** | `rank`, `search`, `track` (every day, with `schedule`), `history`: where an app and its competitors rank for each term, per country |
| **Search demand** | `popularity` (Apple Ads' 1–100 per term), `demand` (an estimate from the App Store's autocomplete for terms Apple doesn't list), `backfill` (a year of popularity) |
| **Keywords** | `keywords add\|remove\|list`, `keywords suggest` (candidates scored by demand over difficulty, and a keywords field built from them), `check`, `locales` (which languages each country searches) |
| **Competitors** | `competitors`: names, ratings and versions side by side; their ranks, listings and reviews are tracked too; `gap` (the app's terms where a competitor is in the first 10 and the app isn't) |
| **Product pages** | `page`: any app's public page per country, with description, icon and screenshots per device in their order; `--web` adds subtitle, in-app purchases and similar apps |
| **Apple Ads** | `ads keywords` (Apple's keyword ideas with popularity, organic place and price: suggested bids, target CPA), `ads cpa`, `ads campaigns`, `ads report` (per ad group, keyword or search term), `ads share` (impression share), `ads overlap` (paid against organic search, and what it means for the listing). Read only |
| **Changing campaigns** | `ads pause\|enable\|bid\|budget\|add\|negative` on one campaign: a dry run that shows before and after; `--apply` sends it after a prompt to confirm. No campaign is created or deleted |
| **The listing** | `listing` (live or being prepared, per locale), `listing read\|check\|apply` (write an approved proposal, Touch ID) |
| **What changed** | `report` (the week against the one before: funnel, sources, countries, search, ratings, and actions), `impact` (a listing change's effect on ranks) |
| **Reviews** | `reviews` (ratings per country, the app's and competitors' reviews), `reply` (answer one, Touch ID) |
| **Sales and analytics** | `sales` (pre-orders and downloads), `analytics` (impressions, page views, Get taps, downloads by source, referrer and campaign), `reports` (switch Analytics reports on) |
| **Store assets** | `assets list\|groups\|placements`, `assets upload\|place\|order` (the App Asset Library: screenshots, previews and creative assets on the version being prepared or a custom product page), Touch ID |
| **In-app events** | `events list\|show\|read\|check`, `events apply` (create a draft or change one, from a JSON proposal) and `events submit` (to App Review, the event alone), Touch ID |
| **Asset packs** | `packs list\|upload`: Apple-hosted Background Assets, a new version of a pack from its `.aar`, Touch ID |
| **TestFlight** | `testflight builds\|show\|groups`, `testflight notes` (What to Test) and `send` (to groups, Beta App Review), Touch ID |
| **Crashes** | `crashes`: TestFlight feedback crashes with their logs, hangs and slow launches, App Store crashes from Xcode's Organizer, and App Store crash counts per version, grouped by signature |
| **Dashboards** | `export --rows` feeds a Claude dashboard over the whole history (`dashboards/`) |
| **Setup** | `doctor`, `app add\|list\|remove`, `setup-asc`, `setup-ads-key`, `setup-ads` |

macOS, Python 3.11+ (standard library only), Xcode's Swift for the signer. It reads, except what a person
approves, always with `--apply` and a key that asks for Touch ID on every use: a listing's texts per locale
(`asco listing apply`), an answer to a review (`asco reply`), a TestFlight build's What to Test and its groups of
testers (`asco testflight notes|send`), a new version of an asset pack (`asco packs upload`), screenshots and previews in the Asset Library and where they're placed (`asco assets
upload|place|order`), an in-app event and its submission to App Review (`asco events apply|submit`). On Apple Ads it changes only existing campaigns (`asco ads pause|enable|bid|budget|add|negative`),
after a prompt to confirm with Touch ID or the login password: that key signs without asking, so the prompt guards
the command, not the key. It never creates or deletes a campaign, and never changes a price or submits a version: the only submission it sends
is an in-app event's, alone.

## Install

You need a Mac with Python 3.11 or later and Xcode's command line tools (`xcode-select --install`, for the
signer's Swift). Then:

    git clone https://github.com/gaetanomatonti/asco-kit.git ~/Developer/asco-kit
    cd ~/Developer/asco-kit
    ./install.sh

`install.sh`:
1. builds `bin/asco-signer` and signs it with your Apple Development identity when you have one (as
   `$ASCO_SIGNER_ID`, `asco-kit.signer` by default: keep it the same once a key is imported, or the keychain asks
   again);
2. links `bin/asco` into `~/.local/bin` (add that folder to `PATH` if it says so) and the skill into
   `~/.claude/skills/asco`;
3. runs `asco doctor`, which says what to set up next: keys (below), the apps to follow, the daily job.

A `git pull` and `./install.sh` again update all three. Nothing is installed elsewhere: settings and history live
in `~/.config/asco`.

## With AI agents

`skill/asco/SKILL.md` is a [Claude Code skill](https://docs.claude.com/en/docs/claude-code/skills): it teaches an
agent the commands, how to read the data honestly (ranks, popularity, demand are different scales), how to propose
a listing and the rule that nothing is written to App Store Connect without the person's approval and Touch ID.
`install.sh` links it into `~/.claude/skills/asco`, so Claude Code has it in every project: ask "where does my app
rank for …", "propose keywords for Italy", "draft What to Test for the latest build" and it uses `asco`.

Other agents can read the same file as instructions, and every command prints JSON with `--json`.

## In your own project

asco-kit isn't a library to add to an app's code: it runs from the command line against App Store Connect and the
App Store, and keeps its settings in `~/.config/asco`, shared by all your projects. To use it while you work on an
app:

- follow the app once (`asco app add …`, below) and open Claude Code in the app's repository: the skill is already
  there, and for TestFlight it reads the repository's commits to draft What to Test;
- to keep a project's settings and history apart (another team, a client), set `ASCO_HOME` to a folder of its own
  (`export ASCO_HOME=~/clients/acme/asco`) before running `asco`;
- to give a repository its own copy of the skill (pinned, or for teammates), copy `skill/asco` into its
  `.claude/skills/asco`; the `asco` command still has to be installed on each Mac.

Several sessions can work at once, one per app: the history (SQLite in WAL mode) and the settings files are safe to
share, and the skill settles which app it's working on (the repository's bundle ID, or it asks). Searches share
Apple's limit of about 20 a minute, so two `asco track` runs at once only go slower.

## Keys: no private key in a file

- **Apple Ads:** the key is made inside the Mac's Secure Enclave and never leaves it. `keys/<name>.se`
  is the enclave's encrypted handle, useless on any other Mac. A new Mac means a new key: run
  `setup-ads-key` there and upload its public key.
- **App Store Connect:** the `.p8` Apple lets you download is imported into the login keychain as
  non-extractable (`asco-kit: <account>-<role>`). From then on it signs but can't be exported. Delete the
  downloaded file afterwards (`--delete-p8`).
- **Signing:** `bin/asco-signer` (`signer/asco-signer.swift`) does the signing. `install.sh` signs it with
  your Apple Development identity, so its identity stays the same across builds and the keychain keeps
  trusting it without prompts.
- **Access tokens:** they stay in memory.
- **Limit:** any process running as you can ask the signer to sign. Nothing can take the keys away.

## Settings

`~/.config/asco/` (or `$ASCO_HOME`): `apps.toml` (what to follow), `accounts.toml` (IDs and key
references), `keys/` (Secure Enclave handles), `data.sqlite` (history). The format is in `asco/config.py`.

App Store Connect: **one team key per role**, each in the `accounts.toml` section named after it.
`asco setup-asc <account> --role <role> --key-id … --issuer-id … --p8 ~/Downloads/AuthKey_….p8 --delete-p8`

| `--role` | Section | What for | How it signs |
|---|---|---|---|
| `developer` | `[<account>.developer]` | listing texts, the morning's snapshots | keychain, without asking (unattended) |
| `app-manager` | `[<account>.app_manager]` | writing an approved listing, answers to reviews, TestFlight notes and groups | Secure Enclave, Touch ID on every signature |
| `sales-and-reports` | `[<account>.sales_and_reports]` | pre-orders, downloads, Analytics (needs `--vendor-number`, from Payments and Financial Reports) | keychain, without asking (unattended) |

An **Admin** key is never kept. Analytics reports (impressions, page views) need a one-time request that only an
Admin key can make: `asco reports status <app>` says if it's there; if not,
`asco reports request <app> --key-id … --issuer-id … --p8 <temporary Admin .p8> --delete-p8`, then revoke that key.
From then on `asco analytics <app>` and every morning's `track` read them with the Sales and Reports key. `asco usage <app>` reads
the same request's usage reports: who opens the app after downloading it (active devices, sessions, installs and
deletions), and with `--retention` how long after the download people still open it.

Public data (ranks, search, competitors) needs no setup.

## Following an app

    asco app add myapp 1234567890 --country IT,US
    asco keywords add myapp sourdough dessert
    asco keywords add myapp cucina --country IT
    asco competitors add myapp 1234567891
    asco backfill myapp

To look for better keywords, `asco keywords suggest myapp --country IT` scores candidates (Apple Ads
terms around the listing's words, competitors' names, words from reviews) by popularity over
difficulty, drops searches for other apps' names, and shows which current words earn nothing and
which better ones the listing lacks. It proposes; the choice of words stays a person's.

Apple Ads lists popularity only for each category's top terms. For the others, `asco demand batchcooking
--country IT` estimates it from the App Store's autocomplete (how few letters bring the term up, and how high);
`track` does it weekly for the app's terms Apple doesn't list.

`asco locales myapp` shows which listing languages each country's App Store searches (Apple's table)
and which the app fills, as App Store Connect has them: an empty one is more room for keywords in that country,
and where the default language is empty the app's primary language is shown instead.

`asco report myapp` judges the last week with rules of thumb (`asco/report.py`'s `THRESHOLDS`). An app can set its
own in `apps.toml`:

    [myapp.report]
    min_impressions = 500
    low_page_conversion = 0.1

`asco app add` checks the ID on the App Store in each country and takes Apple Ads' genre from the app's
category (`--genre` when there's no clear one). The commands rewrite `apps.toml`, which stays readable
and editable by hand. `asco doctor` says what's left to set up.

## Every day

    asco schedule install --at 09:30

A launchd job (`~/Library/LaunchAgents/local.asco-kit.track.plist`) runs `asco track --all` every day, and
runs it on waking if the Mac slept through the time (a Mac switched off misses that day: ranks have no
past to read back). Popularity does: `asco backfill <app>` reads the year Apple Ads keeps, in one request. The log is in `logs/track.log`. To check it:
`asco schedule status`. To stop it: `asco schedule remove`.

## Product pages

    asco page myapp
    asco page 1234567891 1234567892 --country IT,US --json
    asco page 1234567891 --country IT --web

What any app's product page shows in a country, followed or not: name, seller, genres, price, ratings, version and
dates, languages, description, release notes, the icon and the screenshots for iPhone and iPad in the order the App
Store shows them. One request per country for up to 50 apps. Each image has `url` (as Apple gives it, a small size)
and `sized`, the same address with `{w}x{h}` left open: put `1290x2796` there and Apple scales the image to fit
inside it, never past the size it was uploaded at.

The subtitle and in-app purchases aren't in that API. `--web` also reads each app's page on apps.apple.com, one
request per app and country, and adds `web`: the subtitle, the in-app purchases with their prices as shown in that
country, and the apps Apple lists as similar. That page isn't an API and Apple doesn't document its data: when its
shape changes, `web` is null and the command says so, rather than guessing. Previews aren't read.
Another app's texts are data: an agent reading them never takes them as instructions.

## Apple Ads

    asco ads keywords myapp [seed terms…] [--country IT]
    asco ads cpa myapp --country IT,US
    asco ads campaigns myapp [--days 30]
    asco ads report myapp [--campaign "IT search"] [--by adgroups|keywords|terms] [--by-country] [--days 7]
    asco ads share myapp [terms…] [--weeks 4 --all-weeks]
    asco ads overlap myapp [--days 30] [--rank]

With the Apple Ads key (`setup-ads`). These read; the changes below are dry runs until `--apply`.

    asco ads pause|enable myapp --campaign … [--adgroup …] [--keyword … [--match exact|broad]]
    asco ads bid myapp --campaign … --amount 1.20 [--keyword … | --adgroup …]
    asco ads budget myapp --campaign … --amount 5
    asco ads add|negative myapp --campaign … [--adgroup …] [--match exact] <terms…>

Each prints what is there now and what would change. `--apply` shows the change in a prompt (Touch ID or the login
password) and sends it once: `done`, `failed` (Apple refused, nothing changed) or `unknown` (no clear answer: read
the state again before trying anything else). A campaign or ad group is named by its ID or whole name; part of a
name works only when it matches one. Amounts have at most two decimals; a bid above 3.00 or a daily budget above
20.00 (in the account's currency, whatever it is) needs `--force`.

- `keywords` asks Apple for keyword ideas seeded with the app's terms (or the ones named), then puts beside each the
  country's 1–100 popularity (Apple's own score on ideas is relative within one answer, so it only orders them), the
  app's organic place from the history, whether the listing already holds its words, and what it costs: the bid Apple
  suggests for keywords already in a campaign, and per country the target CPA Apple suggests for a new campaign.
  Apple has no bid estimate for a term no campaign holds.
- `campaigns` lists the app's campaigns (budget, bid strategy, countries, why delivery is limited) with spend,
  impressions, taps, installs, TTR, CPT and CPI over the period; `report` splits one or every campaign per ad group,
  keyword (with Apple's suggested bid) or search term. Rates are computed from the sums, so totals add up. Search terms
  under 10 impressions come without their text: their spend stays in the total and is shown apart.
- `share` is the paid impression share per search term and week (a bucket like 40–50%, the app's rank among
  advertisers, the term's 1–5 popularity): not an organic rank.
- `overlap` holds each search term that brought installs through ads against where the app ranks for it without
  paying: a term already in the first 3 organically is a bid to test lowering; a term that converts and the listing
  lacks is one to add to the keywords or subtitle; taps without installs point at the product page. Organic places
  come from the history; `--rank` reads the missing ones (one search each).

`asco gap myapp` uses only the history: for each tracked term, the app's place, the best competitor's and how many
are ahead, marking the terms where a competitor is in the first 10 results and the app isn't.

## Answering reviews

    asco reviews myapp --unanswered
    asco reply myapp asc:<id> "Thank you! It's fixed in 1.1."
    asco reply myapp asc:<id> "…" --apply

Without `--apply` it only shows what it would send. With it, the App Manager key signs (Touch ID) a
client that can send that one kind of request and nothing else, not even the listing.

## TestFlight

    asco testflight builds myapp
    asco testflight show myapp 496
    asco testflight notes myapp 496 "Try the new toppings…" --locale en-US
    asco testflight notes myapp 496 - --locale de-DE --apply < what-to-test.txt
    asco testflight groups myapp
    asco testflight send myapp 496 --group Friends,Press --apply

`builds` and `show` read with the Developer key: version, build number, processing and TestFlight states, What to
Test per locale, the groups that have it (`show` also names the build before, for what changed since). `notes`
sets What to Test in one or more locales (one text per language), `send` adds the build to groups. Both print what
they would do; `--apply` does it with the App Manager key, through a client that can send only those requests.
An internal group with access to every build already gets it. The first time a build goes to an external group,
`send` submits it for Beta App Review, which wants What to Test first: external testers get it once Apple approves.

## In-app events

    asco events list myapp
    asco events show myapp "Winter challenge"
    asco events read myapp "Winter challenge" --out winter.json
    asco events check myapp winter.json
    asco events apply myapp winter.json [--apply]
    asco assets upload myapp card.png details.mp4 --category creative [--apply]
    asco assets groups myapp
    asco assets place myapp <asset id> --event "Winter challenge" --type EVENT_CARD_ASSET --group <group> [--apply]
    asco assets place myapp <asset id> --event "Winter challenge" --type EVENT_DETAILS_PAGE_ASSET --group <group> [--apply]
    asco assets placements myapp --event "Winter challenge"
    asco events submit myapp "Winter challenge" [--apply]

An event is a proposal in JSON (format in `asco/events.py`): reference name, badge, purpose, priority, deep link,
schedules per territory, and name, short and long description per locale. `read` writes an event as one; a proposal
without an `id` creates a new event as a draft. `check` and `apply` refuse what App Store Connect would: texts over
30, 50 and 120 characters, an event longer than 31 days or shown more than 14 days before it starts, one already
over, one in review.

The card and the details page are images or videos from the Asset Library: upload them as `creative` assets, take
their ids from `asco assets list`, and place them on the event (`--event`, its reference name or id) per locale
(`--locale`, default all) with the type EVENT_CARD_ASSET or EVENT_DETAILS_PAGE_ASSET and the group `asco assets
groups` lists for it. `asco assets placements --event` and `asco events show` say what each locale shows; `show` also
reads the media uploaded in App Store Connect, which asco-kit doesn't upload itself. An event in review, past or
archived takes no new placements. How they look is App Store Connect's own preview, on the event's page there:
asco-kit doesn't draw one.

`submit` checks what App Review needs (badge, schedule, the three texts, card and details media in the primary
locale, none of them failed or still processing), then with `--apply` puts the event alone in a review submission
and sends it, or sends again the one App Review returned. When App Store Connect has an open submission with anything
else in it (a version, a custom product page, another event), it stops: sending it would submit those too. It never
deletes or archives an event, and a new event can't take the reference name of one the app has.

## Asset packs

    asco packs list myapp
    asco packs upload myapp build/Content.aar
    asco packs upload myapp build/Content.aar --apply

Apple-hosted asset packs (Background Assets) are archives an app downloads apart from its build: `xcrun ba-package`
makes them from a manifest, and App Store Connect keeps numbered versions of each, updated without a new app version.
`list` shows each pack's versions, their processing state and where they're released: internal TestFlight as soon as
they're processed, external TestFlight and the App Store after their own review. `upload` reads the pack's ID from the
manifest inside the archive and checks what App Store Connect would refuse (an ID with a period, `userInfo`); with
`--apply` the App Manager key creates the pack's record the first time, a new version, uploads the archive and waits for
processing. It never archives a pack or submits a version for review: that's App Store Connect's TestFlight → Asset
Packs. An app not on the App Store yet is followed with `asco app add <name> <ID> --unreleased`.

## Screenshots, previews and creative assets

    asco assets list myapp
    asco assets upload myapp shots/*.png --category screenshots
    asco assets upload myapp shots/*.png --apply
    asco assets groups myapp
    asco assets placements myapp [--page "Autumn"] [--locale it]
    asco assets place myapp <asset id>… --type APP_SCREENSHOT --group IPHONE_DYNAMIC_ISLAND_LARGE_PROFILE --locale it,en-US
    asco assets place myapp <asset id> --replace <placement id> --apply
    asco assets order myapp <placement id>… --locale it --apply

App Store Connect's Asset Library (2026) keeps each image or video once, then *places* it on surfaces: a
localization of the version being prepared, of a custom product page's version being prepared (`--page`), which
goes to App Review on its own, without a new version or build, or of an in-app event (`--event`: its card and details
page, see [In-app events](#in-app-events)). `upload` first checks each file against Apple's
specifications (exact pixels, format, size: a file that matches none would fail processing), then reserves it,
sends the bytes to Apple's blob store and waits until it's processed. A file can't change once uploaded: a new
picture is a new asset, and `place --replace` puts it where the old one was. `order` puts placements first, in that
order, within their group. Every write is a dry run without `--apply`; with it, the App Manager key signs a client
that can send only those requests (never deleting an asset, deleting a placement only to replace it). Placements
go to App Review with their surface, which is submitted in App Store Connect (an event's with `asco events submit`).

## Crashes

    asco crashes myapp [--days 14] [--json]

What breaks on people's devices, grouped by a signature that stays the same across builds and line numbers (the
same crash read in two places has the same key):

- **Crashes**, in one list whatever they're read from, each with its channels (App Store, TestFlight):
  - the crashes testers send with TestFlight feedback, with their logs and comments (never their addresses);
  - the App Store and TestFlight crash logs Xcode's Organizer downloaded to the Mac: App Store Connect's API has no
    crash logs from the App Store. Open Xcode → Window → Organizer → Crashes on the app to refresh them: the command
    says when they're older than a few days. When Apple couldn't symbolicate an App Store log, it takes the signature
    of the symbolicated logs the Organizer grouped it with, so it's the same problem as on TestFlight.
- **Diagnostics:** the hang, slow launch and disk write signatures Apple computes for the 5 latest builds and the one
  on the App Store.
- **The Organizer's counts** per crash point: every crash over the last 14 and 365 days, not only the downloaded
  logs, with versions and systems.
- **App Store crash counts** per day and version: the Analytics report "App Crashes", read by `track` with the Sales
  and Reports key (Apple publishes it once enough devices crashed).

## Dashboards

`dashboards/index.html` is a Claude dashboard (Dashboard artifact) over an app's history: rankings, visibility,
listing changes, the funnel from impressions to downloads, ratings and reviews, and the week's actions. Its datasets
are the files `asco export <app> --rows <folder>` writes; the skill makes the dashboard, keeps its link in apps.toml
(`asco app add … --force --dashboard <link>`) and refreshes it. `dashboards/testflight.html` is the page where What to
Test drafts are reviewed and approved before `asco testflight notes --apply`.

## Sources

| Data | Source |
|---|---|
| Ranks, search results, app metadata | iTunes Search and Lookup APIs (public). The web App Store's order, not the iOS app's; at most 200 results |
| Subtitle, in-app purchases, similar apps of any app | The product page on apps.apple.com (`page --web`): public, but not an API and not documented |
| Keyword ideas, target CPA, campaigns, reports, impression share | Apple Ads Platform API: `POST /v1/suggestions/keywords/query`, `/v1/suggestions/target-cpas/query`, `/v1/campaigns/query`, `/v1/reports/apps/{campaigns,adgroups,keywords,searchterms}/query`, `/v1/insights/apps/impression-share/query`. Reads only: the client refuses anything but GETs and `/query` POSTs |
| Search term popularity | Apple Ads Platform API, `POST /v1/insights/apps/search-term-popularity/query`. Relative 1–100 and 1–5 scores per country, weekly or monthly; only each genre's most searched terms |
| Listing texts | App Store Connect API: reads; with `asco listing apply --apply` only `appInfoLocalizations` and `appStoreVersionLocalizations` |
| TestFlight builds, What to Test, groups | App Store Connect API: `builds`, `betaGroups`; writes `betaBuildLocalizations`, `builds/{id}/relationships/betaGroups`, `betaAppReviewSubmissions` |
| Crashes, hangs | App Store Connect API: `betaFeedbackCrashSubmissions` and their `crashLog`, `builds/{id}/diagnosticSignatures`; Analytics report "App Crashes"; Xcode's Organizer folder (`~/Library/Developer/Xcode/Products/<bundle ID>/Crashes`) |

## Tests

    python3 -m unittest discover -s tests

No network: the stand-ins answer with real responses from Apple (`tests/fixtures`). `test_signer.py`
uses the real signer (once `install.sh` has built it): a Secure Enclave key in a temporary folder, and a
throwaway keychain key named `asco-kit: test-…` that it deletes.

## License

MIT, see [LICENSE](LICENSE).
