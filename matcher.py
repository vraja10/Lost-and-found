"""
KNN-based matching engine.

Pipeline
--------
1. TEXT   -> TF-IDF (word 1-2 grams + character 3-5 grams, so typos and
             paraphrases like "wallet"/"purse" still land close together).
2. KNN    -> sklearn NearestNeighbors (cosine distance, brute force) retrieves the
             nearest candidates of the opposite kind (lost <-> found).
3. RERANK -> The KNN text similarity is fused with structured signals: category,
             colour family, location, date plausibility and IMAGE similarity
             (CNN embeddings or classical CV features, see image_features.py).
4. SCORE  -> A weighted 0..1 match score with a full per-feature breakdown.
"""
import math
import re
from datetime import date, datetime
from difflib import SequenceMatcher

import numpy as np
import pandas as pd
from scipy.sparse import hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.neighbors import NearestNeighbors

import image_features

DEFAULT_WEIGHTS = {
    "text": 0.35, "category": 0.12, "color": 0.08,
    "location": 0.12, "date": 0.08, "image": 0.25,
}
FEATURES = list(DEFAULT_WEIGHTS)

COLOR_FAMILY = {
    "black": "dark", "grey": "dark", "gray": "dark", "brown": "dark",
    "white": "light", "silver": "light", "gold": "warm", "yellow": "warm",
    "orange": "warm", "red": "warm", "pink": "warm",
    "blue": "cool", "green": "cool", "purple": "cool",
}

SYNONYMS = {  # light normalisation so related words embed close together
    "phone": "mobile", "smartphone": "mobile", "cellphone": "mobile",
    "iphone": "mobile iphone", "purse": "wallet", "billfold": "wallet",
    "bag": "backpack", "rucksack": "backpack", "glasses": "spectacles",
    "specs": "spectacles", "eyeglasses": "spectacles", "canteen": "cafeteria",
    "keychain": "key", "keys": "key", "wristwatch": "watch",
    "playground": "ground", "cs": "computer science",
}


def _norm(text) -> str:
    text = re.sub(r"[^a-z0-9 ]", " ", str(text or "").lower())
    return " ".join(SYNONYMS.get(t, t) for t in text.split())


def item_text(row) -> str:
    # title and brand are repeated to up-weight them versus free-text description
    parts = [row["title"], row["title"], row.get("category", ""), row.get("color", ""),
             row.get("brand", ""), row.get("brand", ""), row.get("description", "")]
    return _norm(" ".join(str(p or "") for p in parts))


# --------------------------------------------------------------------------
# Structured feature scores (each returns 0..1)
# --------------------------------------------------------------------------
def category_score(a, b) -> float:
    return 1.0 if a and a == b else 0.0


def color_score(a, b) -> float:
    a, b = str(a or "").lower(), str(b or "").lower()
    if not a or not b or "unknown" in (a, b):
        return 0.4  # neutral – colour unknown
    if a == b:
        return 1.0
    if "multicolor" in (a, b):
        return 0.5
    fa, fb = COLOR_FAMILY.get(a), COLOR_FAMILY.get(b)
    return 0.5 if fa and fa == fb else 0.0


def location_score(a, b) -> float:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.3  # neutral – location unknown
    ta, tb = set(a.split()), set(b.split())
    jac = len(ta & tb) / max(1, len(ta | tb))
    seq = SequenceMatcher(None, a, b).ratio()
    return min(1.0, 0.5 * jac + 0.5 * seq + (0.15 if jac > 0 else 0))


def _to_date(x):
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    return datetime.fromisoformat(str(x)[:10]).date()


def date_score(lost_date, found_date) -> float:
    """An item can only be found on/after the day it was lost."""
    try:
        delta = (_to_date(found_date) - _to_date(lost_date)).days
    except Exception:
        return 0.5
    if delta < -1:  # found *before* lost -> implausible
        return 0.3 * math.exp(-abs(delta) / 7)
    return math.exp(-max(delta, 0) / 14)


def image_score(p1, p2):
    """Visual similarity 0..1 (None if either item has no usable photo)."""
    return image_features.similarity(p1, p2)


# --------------------------------------------------------------------------
# Main entry point
# --------------------------------------------------------------------------
def find_matches(query: dict, candidates: pd.DataFrame, k: int = 5,
                 weights: dict | None = None) -> pd.DataFrame:
    """Return the top-k candidates (opposite kind) for `query`, scored 0..1."""
    if candidates is None or candidates.empty:
        return pd.DataFrame()
    w = dict(DEFAULT_WEIGHTS)
    if weights:
        w.update(weights)

    cands = candidates.reset_index(drop=True)
    corpus = [item_text(r) for _, r in cands.iterrows()] + [item_text(query)]

    # ---- TF-IDF (word + char) -------------------------------------------
    word_v = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english")
    char_v = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)
    try:
        X = hstack([0.6 * word_v.fit_transform(corpus),
                    0.4 * char_v.fit_transform(corpus)]).tocsr()
    except ValueError:  # empty vocabulary (degenerate text)
        X = char_v.fit_transform(corpus)
    Xc, xq = X[:-1], X[-1]

    # ---- KNN retrieval (cosine) -----------------------------------------
    n_pool = min(len(cands), 200)
    knn = NearestNeighbors(n_neighbors=n_pool, metric="cosine", algorithm="brute").fit(Xc)
    dist, idx = knn.kneighbors(xq)
    text_sims = {int(i): float(1 - d) for i, d in zip(idx[0], dist[0])}

    # ---- Fuse with structured features ----------------------------------
    q_is_lost = query["kind"] == "lost"
    rows = []
    for i, sim in text_sims.items():
        c = cands.iloc[i]
        lost_d, found_d = ((query["event_date"], c["event_date"]) if q_is_lost
                           else (c["event_date"], query["event_date"]))
        s = {
            "text": max(0.0, sim),
            "category": category_score(query.get("category"), c["category"]),
            "color": color_score(query.get("color"), c["color"]),
            "location": location_score(query.get("location"), c["location"]),
            "date": date_score(lost_d, found_d),
            "image": image_score(query.get("image_path"), c["image_path"]),
        }
        use = {n: v for n, v in w.items() if not (n == "image" and s["image"] is None)}
        total_w = sum(use.values()) or 1.0
        score = sum(use[n] * s[n] for n in use) / total_w
        qb, cb = _norm(query.get("brand")), _norm(c.get("brand"))
        if qb and cb and qb == cb:  # brand agreement bonus
            score = min(1.0, score + 0.05)
        rows.append({**c.to_dict(), "score": score,
                     **{f"s_{n}": (np.nan if v is None else v) for n, v in s.items()}})

    return (pd.DataFrame(rows).sort_values("score", ascending=False)
            .head(k).reset_index(drop=True))


def image_search(image_bytes: bytes, candidates: pd.DataFrame, k: int = 6) -> pd.DataFrame:
    """Rank candidate items purely by visual similarity to an uploaded photo."""
    if candidates is None or candidates.empty:
        return pd.DataFrame()
    q = image_features.embed(image_bytes)
    if q is None:
        return pd.DataFrame()
    rows = []
    for _, c in candidates.iterrows():
        if not c.get("image_path"):
            continue
        e = image_features.embed(c["image_path"])
        if e is not None:
            rows.append({**c.to_dict(), "score": image_features.calibrate(float(q @ e))})
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).sort_values("score", ascending=False).head(k).reset_index(drop=True)


def label(score: float) -> tuple[str, str]:
    if score >= 0.75:
        return "Strong match", "🟢"
    if score >= 0.55:
        return "Likely match", "🟡"
    if score >= 0.40:
        return "Possible match", "🟠"
    return "Weak match", "🔴"
