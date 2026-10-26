"""`asco keywords suggest`: candidate search terms for one country, scored, and a keywords field built from them.

Candidates come from where demand and relevance meet (cli.cmd_keywords gathers them):
- Apple Ads terms that contain the app's own words (its listing and tracked terms), not the genre's top list,
  which is mostly other apps' names;
- the words of competitors' names;
- the words people use in reviews, the app's and competitors', in that country.

score() is the rule that orders them: demand over difficulty,

    score = popularity / log10(barrier + 10)

popularity is Apple Ads' 1–100 (a term below Apple's list counts 1); barrier is how many ratings the 10th app
in the term's results has (what holding a visible place takes). A term the app already ranks for in the first
results weighs a third more: it's within reach. Terms the listing already covers are listed, not proposed.

Two filters keep the list honest (seen on a recipe app in Italy, where "pane" brought "panettone" and
"mulino pane"): is_brand() drops searches for one app's name, and relevance() is the share of the term's first ten
results in the app's or competitors' categories. Apple Ads candidates go into a proposed field only from RELEVANT
up; the app's own, competitors' and reviews' words always may.

field() turns the best uncovered words into a keywords field: words, not phrases (Apple combines the words of
name, subtitle and keywords), none already in the name or subtitle, comma-separated without spaces, at most 100
characters. Relevance in the end, plurals and translations stay a person's (or the agent's) call.
"""
import math
import re

from . import locales
from .check import NOISE

# Words that say nothing about an app, per language: function words, praise and app words. Never candidates, and
# never put in a proposed field. A country uses those of the languages its App Store shows (asco/locales.py).
STOPWORDS = {
    "en": set("""
a about after all also always amazing an and any app apps are as at awesome be because been best but by can
could day did do does doing done download easy even every favorite for free from fun get good got great had
has have how i if in into is it its just like little lot love make many me more most much my need never new
nice no not now of on one only or other our out please really recommend so some still such than thank thanks
that the their them then there these thing things they this to too up us use used very want was way we well
were what when which while who why will with work works would you your
""".split()),
    "it": set("""
il lo la i gli le un uno una di da del della dei delle in con su per tra fra e ed o ma che chi cui non più
come anche molto tutto tutti questa questo quello quella sono sei è era ho hai ha abbiamo avete hanno mi ti si
ci vi ne al allo alla ai agli alle dal dalla dai nel nella nei sul sulla sui se perché quando dove mio mia tuo
tua suo sua applicazione bella bello bellissima bellissimo ottima ottimo grazie tanto troppo poi già solo
ancora però fantastica fantastico perfetta perfetto consiglio consiglierei facile scaricato
""".split()),
    "es": set("""
el los las unos unas del al con sin por para pero como más muy todo todos esta este esto eso es son fue soy
tengo tiene mi tu su sus muy bueno buena genial excelente gracias fácil aplicación descargar
""".split()),
    "fr": set("""
le les des du au aux avec sans pour par mais comme plus très tout tous cette ce cet est sont été je tu il elle
nous vous ils mon ma mes ton ta son sa ses bien bon bonne super génial merci facile appli application
télécharger
""".split()),
    "de": set("""
der die das den dem des ein eine einen einem einer und oder aber mit ohne für von zu im am ist sind war ich du
er sie es wir ihr mein meine dein sehr gut toll super danke einfach alles nicht auch noch nur
""".split()),
    "pt": set("""
os as um uma uns umas do da dos das no na nos nas em com sem por para mas como mais muito tudo todos esta este
isso é são foi eu tu ele ela nós meu minha seu sua bom boa ótimo ótima obrigado fácil aplicativo baixar
""".split()),
}


def stopwords(country):
    """The stopwords of the languages `country`'s App Store shows, English when none of them has a list."""
    languages = {locale.split("-")[0] for locale in locales.shown_in(country)} & set(STOPWORDS)
    return set().union(*(STOPWORDS[language] for language in languages or {"en"}))


def words(text):
    """Words to mine from free text (reviews, app names, search terms): letters only."""
    return [w for w in re.findall(r"[^\W\d_]+", (text or "").lower()) if len(w) > 1]


def review_words(reviews, stop, top=20):
    """The words reviews use most (four letters or more, none of `stop`): [(word, count)]."""
    counts = {}
    for review in reviews:
        for word in set(words(f"{review.get('title', '')} {review.get('body', '')}")):
            if len(word) >= 4 and word not in stop:
                counts[word] = counts.get(word, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top]


def score(popularity, barrier, rank=None):
    base = (popularity or 1) / math.log10((barrier or 0) + 10)
    return round(base * (4 / 3 if rank is not None and rank <= 50 else 1), 2)


def squash(text):
    return re.sub(r"[\W_]+", "", (text or "").lower())


def is_brand(term, results, own_words=()):
    """True when people searching `term` look for one app: the term, without spaces and marks, is in the name of
    one of the first two results ("hello fresh" → HelloFresh, "mulino pane" → Mulino Pane). Not when the term is
    one of the app's own words (a generic word like "cucina" can also be an app's name)."""
    if term in own_words:
        return False
    key = squash(term)
    return bool(key) and any(key in squash(r.get("trackName")) for r in results[:2])


def relevance(results, genres):
    """The share of the first ten results in the app's or its competitors' categories: how much the term's
    searchers look for apps like this one."""
    top = results[:10]
    return round(sum(1 for r in top if r.get("primaryGenreName") in genres) / len(top), 2) if top else 0.0


RELEVANT = 0.5          # a candidate from Apple Ads alone needs this much relevance to go in a proposed field
                        # (0.3 let "panetteria", a bakery app's search, into a recipe app's Italian field)
OWN_SOURCES = {"tracked", "competitor-name", "reviews"}


def covered(term, listing_words):
    return all(w in listing_words for w in words(term))


def rank_candidates(candidates, listing_words):
    """candidates: [{term, popularity, barrier, rank, sources}] → the same, scored, covered marked, best first."""
    out = []
    for c in candidates:
        out.append({**c, "score": score(c.get("popularity"), c.get("barrier"), c.get("rank")),
                    "covered": covered(c["term"], listing_words)})
    return sorted(out, key=lambda c: (-c["score"], c["term"]))


def weak(candidate):
    """A term that shows nothing: below Apple's popularity list, never suggested by the App Store's autocomplete
    (when that was read: `demand`), and the app not in its results."""
    return (candidate.get("popularity") is None and candidate.get("rank") is None
            and not candidate.get("demand"))


def eligible(candidate):
    return (not candidate["covered"] and not candidate.get("brand")
            and (candidate.get("relevance", 0) >= RELEVANT
                 or OWN_SOURCES & set(str(candidate.get("sources", "")).split(","))))


def weak_words(current_keywords, ranked):
    """The current keywords' words that show nothing on their own: no popularity and the app not in their results.
    Shown for a person to weigh, never dropped here: Apple Ads only lists each genre's top terms, so a missing
    popularity can be a popular word outside them ("salad" in the US), and a word can earn through a phrase
    ("bake" in "pasta bake")."""
    weak_terms = {c["term"] for c in ranked if weak(c)}
    return [w for w in words(current_keywords) if w in weak_terms]


def field(ranked, name="", subtitle="", limit=100, keep=(), stop=frozenset()):
    """A keywords field from the best uncovered candidates: their words, in order, none already in the name or
    subtitle nor in `stop`, joined by commas, within `limit` characters. `keep`: the current keywords' entries, kept
    as they are and first (the field grows into the room they leave, and swapping one out is a person's call)."""
    shown = set(words(name)) | set(words(subtitle))
    chosen = list(dict.fromkeys(keep))
    for word in [w for c in ranked if eligible(c) and not weak(c) for w in words(c["term"])]:
        if word in shown or word in chosen or word in stop or word in NOISE:
            continue
        if len(",".join(chosen + [word])) > limit:
            continue
        chosen.append(word)
    return ",".join(chosen)
