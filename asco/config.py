"""Where asco-kit keeps its settings, keys and history: ~/.config/asco, or the folder in $ASCO_HOME.

    accounts.toml   who signs in: an App Store Connect team key and an Apple Ads API key per account
    apps.toml       what to follow: each app's App Store ID, account, countries, keywords, competitors
    keys/           Secure Enclave handles (<name>.se) and Touch ID seals (<name>.tid), usable only by this Mac's enclave
    data.sqlite     rankings and popularity over time

accounts.toml holds only IDs and references to keys, never a key itself (see asco/keys.py). One App Store
Connect key per role, each in the section named after it; an Admin key is never kept (`asco reports request`
uses one once):

    [myteam.developer]           # Developer: reads, unattended
    key_id = "…"
    issuer_id = "…"
    key = "keychain:myteam-developer"

    [myteam.app_manager]         # App Manager: writes the listing, asks for Touch ID on every use
    key_id = "…"
    issuer_id = "…"
    key = "touchid:myteam-app-manager"

    [myteam.sales_and_reports]   # Sales and Reports: sales (pre-orders, downloads) and Analytics reports
    key_id = "…"
    issuer_id = "…"
    key = "keychain:myteam-sales-and-reports"
    vendor_number = "…"            # App Store Connect → Payments and Financial Reports, top left

    [myteam.ads]
    client_id = "SEARCHADS.…"
    team_id = "SEARCHADS.…"
    key_id = "…"
    key = "se:myteam-ads"
    account_id = 1234567

apps.toml, one table per app (its name is how commands refer to it):

    [myapp]
    id = 1234567890
    account = "myteam"
    countries = ["IT", "US"]
    genre = "LIFESTYLE"            # Apple Ads' genre for popularity in the app's category
    competitors = [1234567891]
    dashboard = "https://claude.ai/artifact/…"   # optional: the Claude dashboard `asco export --rows` feeds
    testflight = "https://claude.ai/artifact/…"  # optional: the page where What to Test drafts are reviewed
    keywords = ["sourdough"]       # every country, or per country:
    [myapp.keywords]
    IT = ["sourdough", "cucina"]
    US = ["sourdough", "recipes"]
    [myapp.report]                 # optional: asco report's thresholds for this app (asco/report.py's THRESHOLDS)
    min_impressions = 500
"""
import contextlib
import fcntl
import os
import tempfile
import tomllib

from . import report

ASC_FIELDS = ("key_id", "issuer_id")
ADS_FIELDS = ("client_id", "team_id", "key_id", "account_id")
GENRES = ("BUSINESS", "EDUCATION", "ENTERTAINMENT", "FINANCE", "FOOD_DRINK", "GAMES", "HEALTH_FITNESS",
          "LIFESTYLE", "NEW_PUBLICATION", "PHOTO_VIDEO", "PRODUCTIVITY_UTILITIES", "SHOPPING",
          "SOCIAL_NETWORKING", "SPORTS", "TRAVEL")


def home():
    return os.path.expanduser(os.environ.get("ASCO_HOME") or "~/.config/asco")


def path(*parts):
    return os.path.join(home(), *parts)


def read_toml(name):
    try:
        with open(path(name), "rb") as file:
            return tomllib.load(file)
    except FileNotFoundError:
        return {}


def write_text(name, text):
    """Replaces one of the settings files whole: never a half-written file."""
    os.makedirs(home(), mode=0o700, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=home(), prefix=f".{name}.")
    with os.fdopen(handle, "w") as file:
        file.write(text)
    os.replace(temporary, path(name))


@contextlib.contextmanager
def locked(name):
    """Holds a settings file's lock: a command that reads, changes and writes it back does so whole, while another
    session doing the same waits (two sessions adding keywords at once both keep theirs)."""
    os.makedirs(home(), mode=0o700, exist_ok=True)
    with open(path(f".{name}.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


class App:
    def __init__(self, name, table):
        self.name = name
        self.id = int(table["id"])
        self.account = table.get("account")
        self.countries = [country.upper() for country in table.get("countries", ["US"])]
        self.genre = table.get("genre")
        if self.genre and self.genre not in GENRES:
            raise RuntimeError(f"apps.toml: {name}'s genre {self.genre} isn't one of Apple Ads' ({', '.join(GENRES)})")
        self.competitors = [int(app_id) for app_id in table.get("competitors", [])]
        self.dashboard = table.get("dashboard")
        self.testflight = table.get("testflight")
        self._keywords = table.get("keywords", [])
        self.report = dict(table.get("report", {}))
        for key, value in self.report.items():
            if key not in report.THRESHOLDS or isinstance(value, bool) or not isinstance(value, (int, float)):
                raise RuntimeError(f"apps.toml: [{name}.report] {key} = {value!r}: a number for one of "
                                   f"{', '.join(report.THRESHOLDS)}")

    def keywords(self, country):
        if isinstance(self._keywords, dict):
            return list(self._keywords.get(country.upper(), []))
        return list(self._keywords)

    def terms(self):
        """Every term the app follows, in any of its countries, lowercase and sorted."""
        return sorted({term.lower() for country in self.countries for term in self.keywords(country)})


def apps():
    return {name: App(name, table) for name, table in read_toml("apps.toml").items()}


def app(name_or_id):
    """An app of apps.toml by its name, or by App Store ID; an ID apps.toml lacks is an app with no
    settings, so public data works for any app."""
    known = apps()
    if name_or_id in known:
        return known[name_or_id]
    if str(name_or_id).isdigit():
        for entry in known.values():
            if entry.id == int(name_or_id):
                return entry
        return App(str(name_or_id), {"id": int(name_or_id)})
    raise RuntimeError(f"No app {name_or_id!r} in {path('apps.toml')} (known: {', '.join(known) or 'none'})")


def account(name, service):
    """An account's settings for one service ("developer" or "ads"), with every field checked."""
    accounts = read_toml("accounts.toml")
    if name not in accounts:
        raise RuntimeError(f"No account {name!r} in {path('accounts.toml')} (known: {', '.join(accounts) or 'none'})")
    settings = dict(accounts[name].get(service) or {})
    required = {"developer": ASC_FIELDS, "app_manager": ASC_FIELDS, "sales_and_reports": ASC_FIELDS + ("vendor_number",)}.get(
        service, ADS_FIELDS)
    missing = [field for field in required if not settings.get(field)]
    if not (settings.get("key") or settings.get("private_key")):
        missing.append("key")
    if missing:
        raise RuntimeError(f"accounts.toml: [{name}.{service}] lacks {', '.join(missing)}")
    if settings.get("private_key") and not settings.get("key"):
        settings["private_key"] = os.path.expanduser(settings["private_key"])
        if not os.path.exists(settings["private_key"]):
            raise RuntimeError(f"accounts.toml: [{name}.{service}] private key {settings['private_key']} doesn't exist")
    settings["name"] = name
    return settings


# How to add each App Store Connect key an app may need, for the error that says it's missing.
ROLES = {"developer": ("Developer", "--role developer"),
         "app_manager": ("App Manager", "--role app-manager"),
         "sales_and_reports": ("Sales and Reports", "--role sales-and-reports --vendor-number …")}


def key(app_entry, *services):
    """The settings of the first of `services` the app's account has a key for, or None."""
    have = read_toml("accounts.toml").get(app_entry.account or "", {})
    return next((account(app_entry.account, service) for service in services if service in have), None)


def require(app_entry, service):
    """The app's account's key for `service`, or an error saying how to add it."""
    if not app_entry.account:
        raise RuntimeError(f"apps.toml: {app_entry.name} has no account")
    found = key(app_entry, service)
    if not found:
        label, flags = ROLES[service]
        raise RuntimeError(f"{app_entry.account} has no {label} key: asco setup-asc {app_entry.account} {flags} "
                           f"--key-id … --issuer-id … --p8 <{label} key's .p8> --delete-p8")
    return found


def ads_account_for(app_entry=None, name=None):
    """The Apple Ads account to use: the one named, the app's, or the only one there is."""
    name = name or (app_entry.account if app_entry else None)
    if not name:
        with_ads = [key for key, value in read_toml("accounts.toml").items() if value.get("ads")]
        if len(with_ads) != 1:
            raise RuntimeError("Say which account to use (--account): "
                               + (", ".join(with_ads) if with_ads else f"none has Apple Ads in {path('accounts.toml')}"))
        name = with_ads[0]
    return account(name, "ads")
