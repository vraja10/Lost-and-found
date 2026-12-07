"""Business workflow: report -> auto-match -> notify -> claim -> confirm -> reward -> review."""
import json
import os
import random
from datetime import date, timedelta

import db
import matcher
from notify import notify_user

BASE_REWARD = 20  # points the finder always earns for a confirmed recovery

BADGES = [(300, "🥇 Gold Finder"), (150, "🥈 Silver Finder"), (50, "🥉 Bronze Finder"), (0, "🌱 Newcomer")]


def badge(points: int) -> str:
    return next(name for pts, name in BADGES if points >= pts)


# ------------------------------------------------------------------ settings
def get_weights():
    try:
        w = json.loads(db.get_setting("weights", "{}"))
    except ValueError:
        w = {}
    return {**matcher.DEFAULT_WEIGHTS, **w}


def get_threshold():
    return float(db.get_setting("threshold", 0.55))


def get_top_k():
    return int(db.get_setting("top_k", 5))


# ------------------------------------------------------------------ reporting + matching
def report_item(user, kind, title, category, color, brand, description, location,
                event_date, image_file=None, reward=0):
    path = db.save_image(image_file)
    item_id = db.add_item(kind, user["id"], title, category, color, brand, description,
                          location, event_date, path, reward if kind == "lost" else 0)
    db.log(user, f"report_{kind}", f"#{item_id} {title}")
    matches, hits = run_matching(item_id)
    return item_id, matches, hits


def run_matching(item_id):
    """Match one item against open items of the opposite kind (other users) and notify owners."""
    item = db.get_item(item_id)
    opp = "found" if item["kind"] == "lost" else "lost"
    cands = db.get_items(kind=opp, status="open")
    if not cands.empty:
        cands = cands[cands["user_id"].fillna(-1) != (item["user_id"] or -2)]
    matches = matcher.find_matches(item, cands, k=get_top_k(), weights=get_weights())
    hits = []
    thr = get_threshold()
    for _, m in matches.iterrows():
        if m["score"] < thr:
            continue
        lost_id, found_id = (item_id, int(m["id"])) if item["kind"] == "lost" else (int(m["id"]), item_id)
        details = {n: (None if m[f"s_{n}"] != m[f"s_{n}"] else round(float(m[f"s_{n}"]), 3))
                   for n in matcher.FEATURES}
        mid, created = db.upsert_match(lost_id, found_id, float(m["score"]), json.dumps(details))
        hits.append((mid, created, m))
        if created:
            lost_it, found_it = db.get_item(lost_id), db.get_item(found_id)
            pct = f"{m['score'] * 100:.0f}%"
            notify_user(lost_it["user_id"], "🎯 Possible match for your lost item",
                        f"A found item “{found_it['title']}” looks like your lost “{lost_it['title']}” "
                        f"({pct} match). Open My Matches to review it and claim it.")
            notify_user(found_it["user_id"], "👀 Possible owner located",
                        f"Your found item “{found_it['title']}” may belong to the person who lost "
                        f"“{lost_it['title']}” ({pct} match). You'll be notified if they claim it.")
            db.log(None, "auto_match", f"lost #{lost_id} ↔ found #{found_id} ({pct})")
    return matches, hits


# ------------------------------------------------------------------ claim workflow
def claim_match(match_id, user):
    m = db.get_match(match_id)
    if not m or m["lost_user"] != user["id"] or m["status"] != "pending":
        raise ValueError("This match can't be claimed.")
    db.set_match_status(match_id, "claimed")
    owner = db.get_user(user["id"])
    notify_user(m["found_user"], "📥 Claim received",
                f"{owner['full_name'] or owner['username']} says “{m['found_title']}” is theirs. "
                f"Contact: {owner['phone'] or '—'} / {owner['email']}. Hand it over, then press "
                f"“Confirm handover” in My Matches to receive your reward.")
    db.log(user, "claim", f"match #{match_id}")


def reject_match(match_id, user):
    m = db.get_match(match_id)
    if not m or m["status"] not in ("pending", "claimed"):
        raise ValueError("This match can't be rejected.")
    if user["id"] == m["lost_user"] and m["status"] == "pending":
        notify_user(m["found_user"], "ℹ️ Not a match",
                    f"The owner reviewed “{m['found_title']}” and says it isn't theirs.")
    elif user["id"] == m["found_user"] and m["status"] == "claimed":
        notify_user(m["lost_user"], "⚠️ Claim declined",
                    f"The finder declined your claim on “{m['found_title']}”. Contact support if this is a mistake.")
    else:
        raise ValueError("Not allowed.")
    db.set_match_status(match_id, "rejected")
    db.log(user, "reject", f"match #{match_id}")


def confirm_match(match_id, user, ts=None):
    """Finder confirms handover -> items resolved, reward points granted."""
    m = db.get_match(match_id)
    if not m or m["found_user"] != user["id"] or m["status"] != "claimed":
        raise ValueError("This handover can't be confirmed.")
    db.set_match_status(match_id, "confirmed", ts)
    db.set_item_status(int(m["lost_id"]), "resolved")
    db.set_item_status(int(m["found_id"]), "resolved")
    db.expire_other_matches(match_id, int(m["lost_id"]), int(m["found_id"]))
    reward = BASE_REWARD + int(m["reward"] or 0)
    db.add_points(m["found_user"], reward)
    notify_user(m["found_user"], "🎉 Reward earned",
                f"Handover of “{m['found_title']}” confirmed. You earned {reward} points "
                f"(base {BASE_REWARD} + owner reward {int(m['reward'] or 0)}). Thank you!")
    notify_user(m["lost_user"], "✅ Item recovered",
                f"Your “{m['lost_title']}” was recovered. Please rate your experience in My Matches.")
    db.log(user, "confirm_handover", f"match #{match_id}, +{reward} pts")
    return reward


def submit_review(match_id, user, rating, comment):
    m = db.get_match(match_id)
    if not m or m["status"] != "confirmed" or user["id"] not in (m["lost_user"], m["found_user"]):
        raise ValueError("You can only review confirmed recoveries you took part in.")
    reviewee = m["found_user"] if user["id"] == m["lost_user"] else m["lost_user"]
    db.add_review(match_id, user["id"], reviewee, int(rating), comment or "")
    notify_user(reviewee, "⭐ New review", f"You received a {int(rating)}-star review.")
    db.log(user, "review", f"match #{match_id}: {int(rating)}★")


# ------------------------------------------------------------------ demo data
_RGB = {"Black": (35, 35, 38), "White": (245, 245, 245), "Grey": (130, 130, 135),
        "Red": (200, 40, 45), "Blue": (40, 90, 200), "Green": (40, 150, 80),
        "Yellow": (235, 200, 40), "Silver": (190, 195, 205), "Brown": (120, 75, 40)}


def _demo_image(shape, color, seed):
    """Draw a simple 'photo' of an object. Same shape+colour with a different seed
    simulates two photos of the same item (shifted / resized / different light)."""
    from PIL import Image, ImageDraw, ImageFilter
    rnd = random.Random(seed)
    bg = rnd.randint(215, 245)
    im = Image.new("RGB", (240, 240), (bg, bg - 3, bg - 6))
    d = ImageDraw.Draw(im)
    dx, dy, sc = rnd.randint(-9, 9), rnd.randint(-9, 9), rnd.uniform(0.94, 1.06)
    col = tuple(max(0, min(255, c + rnd.randint(-8, 8))) for c in _RGB.get(color, (120, 120, 120)))
    dark = tuple(int(c * 0.6) for c in col)

    def box(x0, y0, x1, y1):
        cx, cy = 120 + dx, 120 + dy
        return (cx + (x0 - 120) * sc, cy + (y0 - 120) * sc, cx + (x1 - 120) * sc, cy + (y1 - 120) * sc)

    if shape == "wallet":
        d.rounded_rectangle(box(40, 75, 200, 165), 12, fill=col)
        d.line([box(40, 105, 200, 105)[:2], box(40, 105, 200, 105)[2:]], fill=dark, width=3)
        d.ellipse(box(165, 112, 185, 132), fill=dark)
    elif shape == "phone":
        d.rounded_rectangle(box(80, 25, 160, 215), 14, fill=col)
        d.rounded_rectangle(box(88, 40, 152, 195), 6, fill=dark)
        d.ellipse(box(100, 30, 112, 40), fill=col)
    elif shape == "keys":
        d.ellipse(box(60, 60, 130, 130), outline=col, width=9)
        d.rectangle(box(120, 90, 200, 105), fill=col)
        d.rectangle(box(175, 105, 185, 125), fill=col)
        d.rounded_rectangle(box(70, 140, 110, 200), 8, fill=dark)
    elif shape == "bag":
        d.rounded_rectangle(box(55, 70, 185, 205), 22, fill=col)
        d.arc(box(85, 25, 155, 110), 180, 360, fill=dark, width=8)
        d.rectangle(box(75, 120, 165, 150), fill=dark)
    elif shape == "watch":
        d.rectangle(box(100, 15, 140, 225), fill=dark)
        d.ellipse(box(55, 55, 185, 185), fill=col, outline=dark, width=6)
        d.line([box(120, 120, 120, 80)[:2], box(120, 120, 120, 80)[2:]], fill=dark, width=5)
        d.line([box(120, 120, 150, 120)[:2], box(120, 120, 150, 120)[2:]], fill=dark, width=5)
    elif shape == "glasses":
        d.ellipse(box(25, 85, 105, 165), outline=col, width=8)
        d.ellipse(box(135, 85, 215, 165), outline=col, width=8)
        d.line([box(105, 120, 135, 120)[:2], box(105, 120, 135, 120)[2:]], fill=col, width=7)
    elif shape == "umbrella":
        d.pieslice(box(25, 40, 215, 200), 180, 360, fill=col)
        d.line([box(120, 120, 120, 210)[:2], box(120, 120, 120, 210)[2:]], fill=dark, width=7)
    elif shape == "bottle":
        d.rounded_rectangle(box(85, 55, 155, 220), 18, fill=col)
        d.rectangle(box(100, 25, 140, 58), fill=dark)
    im = im.filter(ImageFilter.GaussianBlur(0.6))
    path = os.path.join(db.IMG_DIR, f"demo_{shape}_{color}_{seed}.png")
    im.save(path)
    return path


def seed_demo():
    """Create demo users, items (with generated photos), matches and some completed recoveries."""
    today = date.today()
    users = {}
    for i, (u, name) in enumerate([("alice", "Alice Johnson"), ("bob", "Bob Smith"),
                                   ("carol", "Carol Reddy"), ("dave", "Dave Patel")], 1):
        try:
            users[u] = db.create_user(u, f"{u}@example.com", name, f"98765000{i:02d}", "demo123")
        except ValueError:
            users[u] = db.get_user_by_username(u)["id"]

    # kind, owner, title, category, colour, brand, description, location, days_ago, shape, reward, img-seed
    rows = [
        ("lost", "alice", "Black leather wallet", "Wallet / Purse", "Black", "Fossil",
         "Black bifold leather wallet with college ID card and some cash inside", "Main Library, 2nd floor", 7, "wallet", 30, 1),
        ("lost", "carol", "iPhone 13 with blue case", "Electronics", "Blue", "Apple",
         "Blue iPhone 13, cracked corner on the back, transparent case with a sticker", "Cafeteria", 6, "phone", 50, 2),
        ("lost", "dave", "Car keys with red keychain", "Keys", "Red", "Hyundai",
         "Hyundai car key with a red tag and a small bottle opener attached", "Parking Lot B", 9, "keys", 20, 3),
        ("lost", "alice", "Grey Wildcraft backpack", "Bag / Backpack", "Grey", "Wildcraft",
         "Grey laptop backpack with laptop charger and notebooks inside", "Computer Science Block", 4, "bag", 25, 4),
        ("lost", "bob", "Silver wrist watch", "Jewellery / Accessories", "Silver", "Titan",
         "Silver Titan analog watch with a metal strap, scratch on the glass", "Sports Ground", 8, "watch", 40, 5),
        ("lost", "carol", "Prescription spectacles", "Spectacles / Sunglasses", "Black", "Ray-Ban",
         "Black rectangular frame prescription glasses in a brown case", "Auditorium", 5, "glasses", 15, 6),
        ("found", "bob", "Leather wallet found", "Wallet / Purse", "Black", "",
         "Leather wallet containing a student ID card and cash, found on a table", "Library reading hall, second floor", 6, "wallet", 0, 11),
        ("found", "dave", "Mobile phone in blue cover", "Electronics", "Blue", "Apple",
         "iPhone with blue transparent cover and sticker, screen locked", "Canteen near billing counter", 5, "phone", 0, 12),
        ("found", "carol", "Set of keys", "Keys", "Red", "",
         "Car key with red keychain and bottle opener found near the gate", "Parking Lot B entrance", 7, "keys", 0, 13),
        ("found", "alice", "Black umbrella", "Other", "Black", "",
         "Large black folding umbrella left on a bench", "Bus stop", 2, "umbrella", 0, 14),
        ("found", "bob", "Blue water bottle", "Water Bottle / Lunch Box", "Blue", "Milton",
         "Blue steel Milton water bottle with a dent on the side", "Gym", 3, "bottle", 0, 15),
        ("found", "dave", "Grey backpack with books", "Bag / Backpack", "Grey", "Wildcraft",
         "Grey backpack containing a charger, notebooks and a pen", "CS Block corridor", 3, "bag", 0, 16),
        ("found", "carol", "Titan watch", "Jewellery / Accessories", "Silver", "Titan",
         "Silver analog watch with metal strap found on the grass", "Playground", 5, "watch", 0, 17),
    ]
    ids = {}
    for kind, owner, title, cat, color, brand, desc, loc, ago, shape, reward, seed in rows:
        when = today - timedelta(days=ago)
        img = _demo_image(shape, color, seed)
        ids[title] = db.add_item(kind, users[owner], title, cat, color, brand, desc, loc, when,
                                 img, reward, created_at=f"{when}T10:00:00")
    for iid in ids.values():          # lost items first, then found ones, as rows are ordered
        run_matching(iid)

    # --- push a few matches through the full workflow so analytics have history
    def match_for(lost_title):
        df = db.list_matches(status="pending")
        r = df[df["lost_id"] == ids[lost_title]]
        return None if r.empty else int(r.iloc[0]["id"])

    def uobj(name):
        return db.get_user(users[name])

    plan = [("Black leather wallet", "alice", "bob", 5, "Bob returned my wallet the same day. Honest and polite!", 5, "Alice was friendly and grateful."),
            ("iPhone 13 with blue case", "carol", "dave", 5, "Super quick handover, thank you!", 4, "Smooth meetup."),
            ("Car keys with red keychain", "dave", "carol", 4, "Good communication, a bit late for the meetup.", 5, "Easy to deal with.")]
    for title, owner, finder, r1, c1, r2, c2 in plan:
        mid = match_for(title)
        if not mid:
            continue
        claim_match(mid, uobj(owner))
        lost_date = today - timedelta(days=[7, 6, 9][[p[0] for p in plan].index(title)])
        confirm_match(mid, uobj(finder), ts=f"{lost_date + timedelta(days=[1, 2, 3][[p[0] for p in plan].index(title)])}T15:00:00")
        submit_review(mid, uobj(owner), r1, c1)
        submit_review(mid, uobj(finder), r2, c2)
    mid = match_for("Silver wrist watch")      # claimed, waiting for carol to confirm
    if mid:
        claim_match(mid, uobj("bob"))
    db.log(None, "seed_demo", "demo data loaded")
    return users
