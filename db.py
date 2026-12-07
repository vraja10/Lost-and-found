"""SQLite storage layer: users, items, matches, notifications, reviews, activity log, settings.

Everything goes through this module, so swapping SQLite for MySQL later only means
changing `_conn()` and the few SQLite-specific bits (AUTOINCREMENT / PRAGMA).
"""
import hashlib
import hmac
import os
import secrets
import sqlite3
import uuid
from datetime import datetime

import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "lost_found.db")
IMG_DIR = os.path.join(BASE_DIR, "uploads")
os.makedirs(IMG_DIR, exist_ok=True)

CATEGORIES = [
    "Electronics", "Wallet / Purse", "Keys", "Bag / Backpack", "Clothing",
    "Documents / ID", "Jewellery / Accessories", "Books / Stationery",
    "Water Bottle / Lunch Box", "Spectacles / Sunglasses", "Other",
]
COLORS = [
    "Black", "White", "Grey", "Red", "Blue", "Green", "Yellow", "Orange",
    "Pink", "Purple", "Brown", "Silver", "Gold", "Multicolor", "Unknown",
]


def now():
    return datetime.now().isoformat(timespec="seconds")


def _conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _df(query, params=()):
    with _conn() as c:
        return pd.read_sql_query(query, c, params=params)


# ============================================================ schema
def init_db():
    with _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                email TEXT UNIQUE NOT NULL,
                full_name TEXT, phone TEXT,
                password_hash TEXT NOT NULL, salt TEXT NOT NULL,
                role TEXT DEFAULT 'user',
                is_active INTEGER DEFAULT 1,
                points INTEGER DEFAULT 0,
                created_at TEXT, last_login TEXT
            );
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL CHECK(kind IN ('lost','found')),
                user_id INTEGER,
                title TEXT NOT NULL, category TEXT, color TEXT, brand TEXT,
                description TEXT, location TEXT, event_date TEXT,
                image_path TEXT, reward INTEGER DEFAULT 0,
                status TEXT DEFAULT 'open',
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS matches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lost_id INTEGER NOT NULL, found_id INTEGER NOT NULL,
                score REAL, details TEXT,
                status TEXT DEFAULT 'pending',   -- pending|claimed|confirmed|rejected|expired
                created_at TEXT, claimed_at TEXT, confirmed_at TEXT,
                UNIQUE(lost_id, found_id)
            );
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL, title TEXT, message TEXT,
                is_read INTEGER DEFAULT 0, created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                match_id INTEGER NOT NULL, reviewer_id INTEGER NOT NULL,
                reviewee_id INTEGER NOT NULL, rating INTEGER, comment TEXT,
                created_at TEXT,
                UNIQUE(match_id, reviewer_id)
            );
            CREATE TABLE IF NOT EXISTS activity (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER, username TEXT, action TEXT, detail TEXT, created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
            """
        )
    # default admin account (change the password after first login!)
    if get_user_by_username("admin") is None:
        create_user("admin", "admin@lostfound.local", "Administrator", "",
                    os.environ.get("ADMIN_PASSWORD", "admin123"), role="admin")


# ============================================================ users / auth
def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 120_000)
    return h.hex(), salt


def create_user(username, email, full_name, phone, password, role="user"):
    h, salt = hash_password(password)
    try:
        with _conn() as c:
            cur = c.execute(
                """INSERT INTO users (username,email,full_name,phone,password_hash,salt,role,created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (username.strip().lower(), email.strip().lower(), full_name.strip(),
                 phone.strip(), h, salt, role, now()))
            return cur.lastrowid
    except sqlite3.IntegrityError:
        raise ValueError("Username or email is already registered.")


def get_user(user_id):
    with _conn() as c:
        r = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return dict(r) if r else None


def get_user_by_username(username):
    with _conn() as c:
        r = c.execute("SELECT * FROM users WHERE username=?", (username.strip().lower(),)).fetchone()
    return dict(r) if r else None


def authenticate(identifier, password):
    """Login by username or email. Returns (user, error)."""
    ident = identifier.strip().lower()
    with _conn() as c:
        r = c.execute("SELECT * FROM users WHERE username=? OR email=?", (ident, ident)).fetchone()
    if not r:
        return None, "Invalid username or password."
    u = dict(r)
    h, _ = hash_password(password, u["salt"])
    if not hmac.compare_digest(h, u["password_hash"]):
        return None, "Invalid username or password."
    if not u["is_active"]:
        return None, "This account has been blocked. Contact the administrator."
    with _conn() as c:
        c.execute("UPDATE users SET last_login=? WHERE id=?", (now(), u["id"]))
    return u, None


def set_password(user_id, new_password):
    h, salt = hash_password(new_password)
    with _conn() as c:
        c.execute("UPDATE users SET password_hash=?, salt=? WHERE id=?", (h, salt, user_id))


def update_user(user_id, **fields):
    allowed = {"full_name", "phone", "email", "role", "is_active", "points"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    if not fields:
        return
    sets = ", ".join(f"{k}=?" for k in fields)
    try:
        with _conn() as c:
            c.execute(f"UPDATE users SET {sets} WHERE id=?", (*fields.values(), user_id))
    except sqlite3.IntegrityError:
        raise ValueError("That email is already in use.")


def add_points(user_id, n):
    with _conn() as c:
        c.execute("UPDATE users SET points = points + ? WHERE id=?", (int(n), user_id))


def list_users():
    return _df(
        """SELECT u.id, u.username, u.email, u.full_name, u.phone, u.role, u.is_active,
                  u.points, u.created_at, u.last_login,
                  (SELECT COUNT(*) FROM items i WHERE i.user_id=u.id) AS items,
                  (SELECT ROUND(AVG(rating),2) FROM reviews r WHERE r.reviewee_id=u.id) AS avg_rating
           FROM users u ORDER BY u.id""")


def delete_user(user_id):
    for iid in get_items(user_id=user_id)["id"].tolist():
        delete_item(int(iid))
    with _conn() as c:
        c.execute("DELETE FROM notifications WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM reviews WHERE reviewer_id=? OR reviewee_id=?", (user_id, user_id))
        c.execute("DELETE FROM users WHERE id=?", (user_id,))


# ============================================================ settings
def get_setting(key, default=None):
    with _conn() as c:
        r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def set_setting(key, value):
    with _conn() as c:
        c.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


# ============================================================ items
def save_image(uploaded_file):
    if uploaded_file is None:
        return None
    ext = os.path.splitext(uploaded_file.name)[1].lower() or ".png"
    path = os.path.join(IMG_DIR, f"{uuid.uuid4().hex}{ext}")
    with open(path, "wb") as f:
        f.write(uploaded_file.getbuffer())
    return path


def add_item(kind, user_id, title, category, color, brand, description, location,
             event_date, image_path=None, reward=0, created_at=None):
    with _conn() as c:
        cur = c.execute(
            """INSERT INTO items (kind,user_id,title,category,color,brand,description,location,
               event_date,image_path,reward,status,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?, 'open', ?)""",
            (kind, user_id, title.strip(), category, color, (brand or "").strip(),
             (description or "").strip(), (location or "").strip(), str(event_date),
             image_path, int(reward or 0), created_at or now()))
        return cur.lastrowid


def get_items(kind=None, status=None, user_id=None) -> pd.DataFrame:
    q, p = "SELECT * FROM items WHERE 1=1", []
    for col, val in (("kind", kind), ("status", status), ("user_id", user_id)):
        if val is not None:
            q += f" AND {col}=?"
            p.append(val)
    return _df(q + " ORDER BY id DESC", p)


def get_item(item_id):
    with _conn() as c:
        r = c.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def set_item_status(item_id, status):
    with _conn() as c:
        c.execute("UPDATE items SET status=? WHERE id=?", (status, item_id))


def delete_item(item_id):
    it = get_item(item_id)
    if it and it.get("image_path") and os.path.exists(it["image_path"]):
        try:
            os.remove(it["image_path"])
        except OSError:
            pass
    with _conn() as c:
        c.execute("DELETE FROM matches WHERE lost_id=? OR found_id=?", (item_id, item_id))
        c.execute("DELETE FROM items WHERE id=?", (item_id,))


def clear_demo_and_data(keep_admin=True):
    with _conn() as c:
        for t in ("items", "matches", "notifications", "reviews", "activity"):
            c.execute(f"DELETE FROM {t}")
        c.execute("DELETE FROM users WHERE role != 'admin'" if keep_admin else "DELETE FROM users")
        c.execute("UPDATE users SET points=0")
    for f in os.listdir(IMG_DIR):
        try:
            os.remove(os.path.join(IMG_DIR, f))
        except OSError:
            pass


# ============================================================ matches
def upsert_match(lost_id, found_id, score, details_json):
    """Insert a new match. Returns (match_id, created?). Existing rows keep their status."""
    with _conn() as c:
        r = c.execute("SELECT id FROM matches WHERE lost_id=? AND found_id=?",
                      (lost_id, found_id)).fetchone()
        if r:
            c.execute("UPDATE matches SET score=?, details=? WHERE id=?",
                      (score, details_json, r["id"]))
            return r["id"], False
        cur = c.execute(
            "INSERT INTO matches (lost_id,found_id,score,details,status,created_at) "
            "VALUES (?,?,?,?, 'pending', ?)", (lost_id, found_id, score, details_json, now()))
        return cur.lastrowid, True


_MATCH_SQL = """
SELECT m.*,
  l.title lost_title, l.user_id lost_user, l.image_path lost_image, l.reward reward,
  l.location lost_location, l.description lost_desc, l.category lost_category,
  l.color lost_color, l.event_date lost_date, l.created_at lost_created,
  f.title found_title, f.user_id found_user, f.image_path found_image,
  f.location found_location, f.description found_desc, f.category found_category,
  f.color found_color, f.event_date found_date,
  lu.username lost_username, lu.full_name lost_name, lu.phone lost_phone, lu.email lost_email,
  fu.username found_username, fu.full_name found_name, fu.phone found_phone, fu.email found_email
FROM matches m
JOIN items l ON l.id=m.lost_id JOIN items f ON f.id=m.found_id
LEFT JOIN users lu ON lu.id=l.user_id LEFT JOIN users fu ON fu.id=f.user_id
"""


def list_matches(user_id=None, status=None, statuses=None) -> pd.DataFrame:
    q, p = _MATCH_SQL + " WHERE 1=1", []
    if user_id is not None:
        q += " AND (l.user_id=? OR f.user_id=?)"
        p += [user_id, user_id]
    if status:
        q += " AND m.status=?"
        p.append(status)
    if statuses:
        q += f" AND m.status IN ({','.join('?' * len(statuses))})"
        p += list(statuses)
    return _df(q + " ORDER BY m.score DESC", p)


def get_match(match_id):
    df = _df(_MATCH_SQL + " WHERE m.id=?", (match_id,))
    return df.iloc[0].to_dict() if not df.empty else None


def set_match_status(match_id, status, ts=None):
    col = {"claimed": "claimed_at", "confirmed": "confirmed_at"}.get(status)
    with _conn() as c:
        if col:
            c.execute(f"UPDATE matches SET status=?, {col}=? WHERE id=?", (status, ts or now(), match_id))
        else:
            c.execute("UPDATE matches SET status=? WHERE id=?", (status, match_id))


def expire_other_matches(match_id, lost_id, found_id):
    with _conn() as c:
        c.execute("""UPDATE matches SET status='expired'
                     WHERE id != ? AND status IN ('pending','claimed')
                       AND (lost_id=? OR found_id=?)""", (match_id, lost_id, found_id))


# ============================================================ notifications
def add_notification(user_id, title, message):
    with _conn() as c:
        c.execute("INSERT INTO notifications (user_id,title,message,created_at) VALUES (?,?,?,?)",
                  (user_id, title, message, now()))


def get_notifications(user_id, unread_only=False, limit=100):
    q = "SELECT * FROM notifications WHERE user_id=?" + (" AND is_read=0" if unread_only else "")
    return _df(q + " ORDER BY id DESC LIMIT ?", (user_id, limit))


def unread_count(user_id):
    with _conn() as c:
        return c.execute("SELECT COUNT(*) n FROM notifications WHERE user_id=? AND is_read=0",
                         (user_id,)).fetchone()["n"]


def mark_all_read(user_id):
    with _conn() as c:
        c.execute("UPDATE notifications SET is_read=1 WHERE user_id=?", (user_id,))


# ============================================================ reviews
def add_review(match_id, reviewer_id, reviewee_id, rating, comment):
    try:
        with _conn() as c:
            c.execute("INSERT INTO reviews (match_id,reviewer_id,reviewee_id,rating,comment,created_at) "
                      "VALUES (?,?,?,?,?,?)", (match_id, reviewer_id, reviewee_id, rating, comment.strip(), now()))
    except sqlite3.IntegrityError:
        raise ValueError("You have already reviewed this recovery.")


def get_reviews(reviewee_id=None, match_id=None):
    q = ("SELECT r.*, u.username reviewer FROM reviews r LEFT JOIN users u ON u.id=r.reviewer_id "
         "WHERE 1=1")
    p = []
    if reviewee_id is not None:
        q += " AND r.reviewee_id=?"; p.append(reviewee_id)
    if match_id is not None:
        q += " AND r.match_id=?"; p.append(match_id)
    return _df(q + " ORDER BY r.id DESC", p)


# ============================================================ activity
def log(user, action, detail=""):
    uid, uname = (user["id"], user["username"]) if user else (None, "system")
    with _conn() as c:
        c.execute("INSERT INTO activity (user_id,username,action,detail,created_at) VALUES (?,?,?,?,?)",
                  (uid, uname, action, detail, now()))


def get_activity(limit=1000):
    return _df("SELECT * FROM activity ORDER BY id DESC LIMIT ?", (limit,))
