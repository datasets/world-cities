"""Add a `wikidata` column to data/world-cities.csv by looking up each GeoNames ID on Wikidata (property P1566).

Results are cached in archive/wikidata-geonames.csv so the monthly run only queries IDs it has not seen.
Where several Wikidata items carry the same GeoNames ID, the one with the most Wikipedia links is used.
If the query service fails, the cached values are kept and the run carries on.
"""
import csv, io, os, sys, time
import requests

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DATA = os.path.join(ROOT, "data", "world-cities.csv")
CACHE = os.path.join(ROOT, "archive", "wikidata-geonames.csv")
UA = "datahub-commons-refresh/1.0 (+https://github.com/datasets; hello@datahub.io)"
# QLever's copy of Wikidata takes large batches quickly; the Wikidata Query Service is the fallback, in small batches.
ENDPOINTS = [("https://qlever.dev/api/wikidata", 2000), ("https://query.wikidata.org/sparql", 100)]
PREFIXES = "PREFIX wdt: <http://www.wikidata.org/prop/direct/> PREFIX wikibase: <http://wikiba.se/ontology#> "

with open(DATA, newline="", encoding="utf-8") as f:
    rows = list(csv.DictReader(f))
ids = [r["geonameid"] for r in rows]

cache = {}
if os.path.exists(CACHE):
    with open(CACHE, newline="", encoding="utf-8") as f:
        cache = {r["geonameid"]: r["wikidata"] for r in csv.DictReader(f)}


def lookup(endpoint, chunk):
    """Return {geonameid: QID} for one batch, choosing the item with most Wikipedia links (ties: oldest item)."""
    values = " ".join(f'"{i}"' for i in chunk)
    query = PREFIXES + f"SELECT ?gid ?item ?links WHERE {{ VALUES ?gid {{ {values} }} ?item wdt:P1566 ?gid . ?item wikibase:sitelinks ?links . }}"
    resp = requests.post(endpoint, data={"query": query}, headers={"User-Agent": UA, "Accept": "text/csv"}, timeout=300)
    if resp.status_code == 429:
        time.sleep(int(resp.headers.get("Retry-After", "60")))
    resp.raise_for_status()
    best = {}
    for b in csv.DictReader(io.StringIO(resp.text)):
        gid, qid, links = b["gid"], b["item"].rsplit("/", 1)[1], int(b["links"])
        key = (links, -int(qid[1:]))
        if gid not in best or key > best[gid][0]:
            best[gid] = (key, qid)
    return {gid: qid for gid, (_, qid) in best.items()}


todo = sorted({i for i in ids if not cache.get(i)})
print(len(todo), "GeoNames IDs to look up", file=sys.stderr)
for endpoint, size in ENDPOINTS:
    failed = []
    for n in range(0, len(todo), size):
        chunk = todo[n:n + size]
        for attempt in range(3):
            try:
                cache.update(lookup(endpoint, chunk))
                break
            except (requests.RequestException, KeyError, ValueError) as e:
                print(endpoint, "failed:", e, file=sys.stderr)
                time.sleep(10 * (attempt + 1))
        else:
            failed += chunk
        time.sleep(1)
    todo = failed
    if not todo:
        break
print(len(todo), "IDs could not be looked up this run", file=sys.stderr)

with open(CACHE, "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["geonameid", "wikidata"])
    for gid in sorted(cache, key=int):
        if cache[gid]:
            w.writerow([gid, cache[gid]])

fields = [k for k in rows[0] if k != "wikidata"] + ["wikidata"]
with open(DATA, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fields, lineterminator="\n")
    w.writeheader()
    for r in rows:
        r["wikidata"] = cache.get(r["geonameid"], "")
        w.writerow(r)
print(sum(1 for r in rows if r["wikidata"]), "of", len(rows), "cities matched", file=sys.stderr)
