"""D: counts per source, freshness/coverage, hybrid search with rerank + filters, links, niches, series, gaps."""

import json

from ev import close, dump, header, internal, run_cronjob

header(
    "D: knowledge base counts/freshness, hybrid search + filters, card links, niches + monthly series, gaps",
    "python scen_d.py  (internal calls: kubectl port-forward + X-Internal-Token read from the Secret, never printed)",
)

print("== 1. counts per source, freshness and coverage (M6 /stats)")
st, s, _ = internal("kb", "GET", "/stats")
print(f"  -> {st} total_cards={s['total_cards']} total_chunks={s['total_chunks']}")
print("  per source (count, freshness = newest fetch + share fetched in the last 30 days):")
for src, x in s["sources"].items():
    print(
        f"    {src:<11} cards={x['cards']:<6} newest_fetched_at={x['newest_fetched_at'][:19]} pct_last_30d={x['pct_last_30d']}"
    )
ns = s["niches"]
print(
    f"  coverage: {len(ns)} card niche tags (from GitHub topics / YC industries); "
    f"{ns.get('unassigned', {}).get('cards', 0)} cards have none. Largest tags and the platforms covering them:"
)
for name, x in sorted(ns.items(), key=lambda kv: -kv[1]["cards"])[:12]:
    print(f"    {name:<22} cards={x['cards']:<6} platforms={x['platforms']}")

print("\n== 1b. ingestion is idempotent: run the ingestion CronJob twice; the second run adds 0 cards")
run_cronjob("ingestion")
run_cronjob("ingestion")

print("\n== 2. hybrid search (BM25 + vector, RRF fusion, rerank) and filters")
Q = "send automatic payment reminders for unpaid invoices"


def show(res):
    for e in res.get("results", [])[:6]:
        print(
            f"    {e['evidence_id']:<22} {e['source']:<11} published={str(e.get('published_at'))[:10]:<10} {e['quote'][:90]!r}"
        )
    print(f"    cache_hit={res.get('cache_hit', False)}")


for mode in ("bm25", "vector", "hybrid", "hybrid_rerank"):
    st, r, _ = internal("kb", "POST", "/search", {"query": Q, "k": 5, "mode": mode})
    print(f"  -> {st} mode={mode}")
    show(r)
st, r, _ = internal("kb", "POST", "/search", {"query": Q, "k": 5, "filters": {"source": ["github"]}})
print(f"  -> {st} filter source=github")
show(r)
st, r, _ = internal(
    "kb", "POST", "/search", {"query": Q, "k": 5, "filters": {"date_from": "2025-06-01", "date_to": "2025-12-31"}}
)
print(f"  -> {st} filter date 2025-06-01..2025-12-31")
show(r)

print("\n== 3. niches with monthly series and rising/flat/saturated labels (M7)")
st, niches, _ = internal("analyst", "GET", "/niches")
print(f"  -> {st}: {len(niches)} niches")
by = {}
for n in niches:
    by.setdefault(n.get("status"), []).append(n)
for status, ns in by.items():
    print(f"  {status}: {len(ns)}")
    for n in ns[:4]:
        print(
            f"    {n['id']:<26} {n['name'][:45]:<45} slope={n.get('trend_slope')} cards={n.get('n_cards', n.get('size'))} keywords={n.get('keywords', [])[:5]}"
        )
pick = [ns[0] for ns in by.values()][:3]
for n in pick:
    st, ser, _ = internal("analyst", "GET", f"/niches/{n['id']}/series")
    print(f"  -> {st} {n['name'][:40]} ({n.get('status')}): {json.dumps(ser[-12:])[:500]}")
print("  (the KB niche filter uses the cards' own niche tags shown in section 1, not M7's computed niche ids)")
st, r, _ = internal("kb", "POST", "/search", {"query": Q, "k": 5, "filters": {"niche": ["SaaS"]}})
print(f"  -> {st} filter niche=SaaS")
show(r)
st, r, _ = internal("kb", "POST", "/search", {"query": Q, "k": 5})
print(f"  -> {st} the same hybrid_rerank query again")
show(r)

print("\n== 4. card ids link to their sources (M6 /evidence/links, the links on the verdict card)")
ids = [e["evidence_id"] for e in r.get("results", [])[:4]]
st, links, _ = internal("kb", "POST", "/evidence/links", {"ids": ids})
dump(links, 1500)

print("\n== 5. gaps (unmet needs) per niche (M7 /gaps)")
st, gaps, _ = internal("analyst", "GET", "/gaps")
print(f"  -> {st}: {len(gaps)} gaps in all niches")
for g in gaps[:12]:
    print(
        f"    {g['id']:<22} niche={g.get('niche_id')} need={str(g.get('need') or g.get('description'))[:110]!r} ev={g.get('evidence_ids', [])[:2]}"
    )
close()
