"""Clustering cards into niches. KMeans (k chosen by silhouette in [k_min, k_max], fixed seed) when scikit-learn
is available; otherwise group by the card's existing niche tag. Names come from c-TF-IDF keywords
(the LLM prompt niche_namer@v1 can rename them; names are cached)."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from typing import Any

SEED = 42
# English function words plus the words every launch post uses; they would otherwise name the niches
NOISE = set(
    "show launch this that with from your have what they their them then than when where which will would could "
    "about also just like make makes made using used user users more most some very want need into only other there "
    "been being were does doing over such much many https http tool tools open source free based built build "
    "building help helps people create hello looking feedback project projects because without every".split()
)


def vectorise(cards: list[dict[str, Any]]) -> Any:
    """TF-IDF + SVD (LSA) vectors for clustering. GitHub topics exist on a third of the cards only, so grouping by tag
    put every Hacker News and YC card into one "misc" niche. None for small sets (tests) or without scikit-learn."""
    if len(cards) < 500:
        return None
    try:
        from sklearn.decomposition import TruncatedSVD
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.preprocessing import normalize
    except ImportError:
        return None
    texts = [f"{c['name']} {c['name']} {' '.join(c.get('niche_tags') or [])} {c['text'][:1500]}" for c in cards]
    tfidf = TfidfVectorizer(
        stop_words="english", min_df=5, max_df=0.05, sublinear_tf=True, max_features=20000, token_pattern=r"[a-z]{3,}"
    )
    x = tfidf.fit_transform(texts)
    return normalize(TruncatedSVD(min(100, x.shape[1] - 1), random_state=SEED).fit_transform(x))


def ctfidf_keywords(groups: dict[str, list[str]], top: int = 5) -> dict[str, list[str]]:
    tf = {
        g: Counter(w for t in texts for w in re.findall(r"[a-z]{4,}", t.lower()) if w not in NOISE)
        for g, texts in groups.items()
    }
    df: Counter[str] = Counter()
    for c in tf.values():
        df.update(set(c))
    n = len(groups)
    out = {}
    for g, c in tf.items():
        total = sum(c.values()) or 1
        scored = {w: (v / total) * math.log(1 + n / df[w]) for w, v in c.items()}
        out[g] = [w for w, _ in sorted(scored.items(), key=lambda x: (-x[1], x[0]))[:top]]
    return out


def cluster(cards: list[dict[str, Any]], vectors: Any = None, k_min: int = 15, k_max: int = 40) -> dict[str, str]:
    """Returns card_id -> cluster id."""
    if vectors is not None and len(cards) > k_min * 3:
        try:
            from sklearn.cluster import KMeans
            from sklearn.metrics import silhouette_score

            best, best_s = None, -1.0
            for k in range(k_min, min(k_max, len(cards) - 1) + 1, 5):
                km = KMeans(n_clusters=k, random_state=SEED, n_init=3).fit(vectors)
                s = float(silhouette_score(vectors, km.labels_, sample_size=3000, random_state=SEED))
                if s > best_s:
                    best, best_s = km, s
            assert best is not None
            return {c["id"]: f"n{int(lbl)}" for c, lbl in zip(cards, best.labels_, strict=False)}
        except ImportError:
            pass
    return {c["id"]: (c.get("niche") or (c.get("niche_tags") or ["misc"])[0]) for c in cards}


def name_niches(cards: list[dict[str, Any]], assign: dict[str, str]) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[str]] = defaultdict(list)
    for c in cards:
        groups[assign[c["id"]]].append(f"{c['name']} {c.get('summary', '')}")
    kw = ctfidf_keywords(groups)
    return {
        g: {
            "id": g,
            "name": " / ".join(kw[g][:3]) if re.fullmatch(r"n\d+", g) else g.replace("-", " ").title(),
            "keywords": kw[g],
            "size": len(texts),
        }
        for g, texts in groups.items()
    }
