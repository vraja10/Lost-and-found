"""Performance analysis & system-oversight metrics for the admin panel."""
import os
import time

import numpy as np
import pandas as pd

import db
import image_features
import matcher
import services


def kpis() -> dict:
    users, items = db.list_users(), db.get_items()
    matches = db.list_matches()
    revs = db.get_reviews()
    conf = matches[matches.status == "confirmed"]
    rej = matches[matches.status == "rejected"]
    days = None
    if not conf.empty:
        d = (pd.to_datetime(conf["confirmed_at"]) - pd.to_datetime(conf["lost_created"])).dt.total_seconds() / 86400
        days = round(float(d.clip(lower=0).mean()), 1)
    lost = items[items.kind == "lost"]
    return {
        "users": int((users.role == "user").sum()),
        "blocked": int((users.is_active == 0).sum()),
        "items": len(items),
        "open_lost": int(((items.kind == "lost") & (items.status == "open")).sum()),
        "open_found": int(((items.kind == "found") & (items.status == "open")).sum()),
        "recoveries": len(conf),
        "recovery_rate": (len(conf) / len(lost) * 100) if len(lost) else 0.0,
        "matches": len(matches),
        "pending": int((matches.status == "pending").sum()),
        "claimed": int((matches.status == "claimed").sum()),
        "rejected": len(rej),
        "precision": (len(conf) / (len(conf) + len(rej)) * 100) if (len(conf) + len(rej)) else None,
        "avg_days": days,
        "avg_rating": round(float(revs["rating"].mean()), 2) if not revs.empty else None,
        "reviews": len(revs),
        "points": int(users["points"].sum()),
        "with_photo": int(items["image_path"].notna().sum()) if not items.empty else 0,
    }


def ranking_eval(weights=None) -> dict | None:
    """Ground truth = confirmed recoveries. For each, where does the TRUE found item rank
    among *all* found items? -> Top-1 / Top-3 accuracy and Mean Reciprocal Rank."""
    conf = db.list_matches(status="confirmed")
    founds = db.get_items(kind="found")
    if conf.empty or founds.empty:
        return None
    ranks = []
    for _, r in conf.iterrows():
        lost = db.get_item(int(r["lost_id"]))
        res = matcher.find_matches(lost, founds, k=len(founds), weights=weights or services.get_weights())
        ids = res["id"].astype(int).tolist()
        if int(r["found_id"]) in ids:
            ranks.append(ids.index(int(r["found_id"])) + 1)
    if not ranks:
        return None
    ranks = np.array(ranks)
    return {"n": len(ranks), "top1": float((ranks == 1).mean() * 100),
            "top3": float((ranks <= 3).mean() * 100), "mrr": float((1 / ranks).mean())}


def threshold_sweep() -> pd.DataFrame:
    """Precision/recall of the alert threshold using owner decisions (confirmed vs rejected)."""
    m = db.list_matches(statuses=["confirmed", "rejected"])
    if m.empty:
        return pd.DataFrame()
    pos = m["status"] == "confirmed"
    rows = []
    for t in np.arange(0.30, 0.96, 0.05):
        sel = m["score"] >= t
        tp = int((sel & pos).sum())
        rows.append({"threshold": round(float(t), 2),
                     "precision": tp / sel.sum() if sel.sum() else np.nan,
                     "recall": tp / pos.sum() if pos.sum() else np.nan})
    return pd.DataFrame(rows)


def score_by_outcome() -> pd.DataFrame:
    m = db.list_matches()
    if m.empty:
        return pd.DataFrame()
    return m.groupby("status")["score"].agg(["count", "mean", "min", "max"]).round(3)


def latency_benchmark(n=8) -> dict | None:
    lost, found = db.get_items(kind="lost"), db.get_items(kind="found")
    if lost.empty or found.empty:
        return None
    w = services.get_weights()
    times = []
    for _, r in lost.head(n).iterrows():
        t = time.perf_counter()
        matcher.find_matches(r.to_dict(), found, k=5, weights=w)
        times.append((time.perf_counter() - t) * 1000)
    return {"runs": len(times), "avg_ms": float(np.mean(times)),
            "max_ms": float(np.max(times)), "pool": len(found)}


def system_info() -> dict:
    size = os.path.getsize(db.DB_PATH) / 1024 if os.path.exists(db.DB_PATH) else 0
    img_mb = sum(os.path.getsize(os.path.join(db.IMG_DIR, f)) for f in os.listdir(db.IMG_DIR)) / 1e6
    import notify
    return {"Image back-end": image_features.backend_label(),
            "E-mail notifications": "enabled (SMTP)" if notify.email_enabled() else "in-app only (set SMTP_HOST to enable e-mail)",
            "Database size": f"{size:.0f} KB", "Uploaded images": f"{img_mb:.1f} MB",
            "Match threshold": f"{services.get_threshold():.2f}", "Top-K": str(services.get_top_k())}
