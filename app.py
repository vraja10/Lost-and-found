"""
Smart Lost & Found – AI-powered item recovery platform
Run:  streamlit run app.py
Admin login: admin / admin123   (override with ADMIN_PASSWORD before first run)
"""
import json
import os
import re
from datetime import date, timedelta

import pandas as pd
import streamlit as st

import analytics
import db
import image_features
import matcher
import notify
import services

st.set_page_config(page_title="Smart Lost & Found", page_icon="🔎", layout="wide")
db.init_db()
ss = st.session_state

st.markdown(
    """
    <style>
    .hero {background: linear-gradient(120deg,#4f46e5,#06b6d4); color:white;
           padding: 1.4rem 2rem; border-radius: 16px; margin-bottom: 1.1rem;}
    .hero h1 {margin:0; font-size:1.9rem; color:white;}
    .hero p {margin:.3rem 0 0 0; opacity:.93;}
    .badge {display:inline-block; padding:2px 10px; border-radius:999px;
            font-size:.72rem; font-weight:700; margin-right:6px;}
    .lost {background:#fee2e2; color:#b91c1c;} .found {background:#dcfce7; color:#15803d;}
    .resolved {background:#e5e7eb; color:#374151;} .reward {background:#fef3c7; color:#92400e;}
    .pending {background:#e0e7ff; color:#3730a3;} .claimed {background:#fef3c7; color:#92400e;}
    .confirmed {background:#dcfce7; color:#15803d;} .rejected,.expired {background:#e5e7eb; color:#374151;}
    </style>
    """,
    unsafe_allow_html=True,
)


# ============================================================ helpers
def hero(title, sub=""):
    st.markdown(f'<div class="hero"><h1>{title}</h1><p>{sub}</p></div>', unsafe_allow_html=True)


def badge(text, cls):
    return f'<span class="badge {cls}">{text}</span>'


def show_image(path, width=150):
    if isinstance(path, str) and os.path.exists(path):
        st.image(path, width=width)
    else:
        st.markdown("<div style='font-size:3rem;text-align:center;opacity:.6'>📦</div>",
                    unsafe_allow_html=True)


def item_meta(it):
    return (f"#{it['id']} · {it['category']} · {it['color']} · "
            f"📍 {it['location'] or '—'} · 📅 {it['event_date']}")


def score_panel(score, details=None):
    lab, icon = matcher.label(score)
    st.markdown(f"### {icon} {score * 100:.0f}%")
    st.caption(lab)
    st.progress(float(min(1.0, score)))
    if details:
        with st.expander("Why this match?"):
            for n in matcher.FEATURES:
                v = details.get(n)
                st.write(f"**{n.title()}**: {'n/a (no photo)' if v is None or v != v else f'{v * 100:.0f}%'}")


def candidate_card(m):
    """A matched item (no contact details are shown before a claim)."""
    with st.container(border=True):
        c1, c2, c3 = st.columns([1.3, 3.4, 2])
        with c1:
            show_image(m["image_path"], 130)
        with c2:
            reward = badge(f"🎁 {int(m['reward'])} pts", "reward") if m.get("reward") else ""
            st.markdown(f"{badge(m['kind'].upper(), m['kind'])}{reward} **{m['title']}**",
                        unsafe_allow_html=True)
            st.caption(item_meta(m))
            if m["description"]:
                st.write(m["description"])
        with c3:
            score_panel(m["score"], {n: m[f"s_{n}"] for n in matcher.FEATURES})


def validate_email(e):
    return re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", e) is not None


# ============================================================ auth
def logout():
    for k in ("uid", "seen_notif", "eval_cache", "lat_cache"):
        ss.pop(k, None)
    st.rerun()


def auth_page():
    hero("🔎 Smart Lost & Found",
         "AI image + text matching that reunites lost belongings with their owners – "
         "instant alerts, finder rewards and verified handovers.")
    items = db.get_items()
    conf = db.list_matches(status="confirmed")
    c = st.columns(4)
    c[0].metric("Open lost reports", int(((items.kind == "lost") & (items.status == "open")).sum()) if not items.empty else 0)
    c[1].metric("Open found reports", int(((items.kind == "found") & (items.status == "open")).sum()) if not items.empty else 0)
    c[2].metric("Items recovered", len(conf))
    c[3].metric("Members", int((db.list_users().role == "user").sum()))

    left, right = st.columns([3, 2])
    with left:
        tab_login, tab_reg = st.tabs(["🔐 Login", "📝 Register"])
        with tab_login:
            with st.form("login"):
                ident = st.text_input("Username or email")
                pw = st.text_input("Password", type="password")
                if st.form_submit_button("Login", type="primary"):
                    user, err = db.authenticate(ident, pw)
                    if err:
                        st.error(err)
                    else:
                        ss["uid"] = user["id"]
                        db.log(user, "login")
                        st.rerun()
        with tab_reg:
            with st.form("register", clear_on_submit=False):
                a, b = st.columns(2)
                full = a.text_input("Full name *")
                uname = b.text_input("Username *")
                email = a.text_input("Email *")
                phone = b.text_input("Phone")
                p1 = a.text_input("Password * (min 6 chars)", type="password")
                p2 = b.text_input("Confirm password *", type="password")
                if st.form_submit_button("Create account", type="primary"):
                    if not (full.strip() and uname.strip() and email.strip() and p1):
                        st.error("Please fill all required (*) fields.")
                    elif not re.match(r"^[A-Za-z0-9_]{3,20}$", uname.strip()):
                        st.error("Username: 3–20 letters, digits or underscore.")
                    elif not validate_email(email.strip()):
                        st.error("Enter a valid email address.")
                    elif len(p1) < 6:
                        st.error("Password must be at least 6 characters.")
                    elif p1 != p2:
                        st.error("Passwords do not match.")
                    else:
                        try:
                            uid = db.create_user(uname, email, full, phone, p1)
                            db.log(db.get_user(uid), "register")
                            ss["uid"] = uid
                            st.rerun()
                        except ValueError as e:
                            st.error(str(e))
    with right:
        st.markdown("#### How it works")
        st.markdown(
            "1. **Report** a lost or found item – add a photo.\n"
            "2. **AI matching** compares photo + text + place + date.\n"
            "3. **Instant alert** goes to the other party.\n"
            "4. Owner **claims**, finder **confirms** the handover.\n"
            "5. Finder earns **reward points**; both leave a **review**."
        )
        with st.expander("Demo accounts"):
            st.caption("Admin: `admin` / `admin123`. After the admin loads demo data: "
                       "`alice`, `bob`, `carol`, `dave` – password `demo123`.")


# ============================================================ pages (user)
def dashboard_page(user):
    hero(f"Welcome back, {user['full_name'] or user['username']} 👋",
         f"{services.badge(user['points'])} · {user['points']} reward points")
    mine = db.get_items(user_id=user["id"])
    matches = db.list_matches(user_id=user["id"])
    action = matches[((matches.status == "pending") & (matches.lost_user == user["id"])) |
                     ((matches.status == "claimed") & (matches.found_user == user["id"]))] if not matches.empty else matches
    a, b, c, d = st.columns(4)
    a.metric("My open items", int((mine.status == "open").sum()) if not mine.empty else 0)
    b.metric("Matches needing action", len(action))
    c.metric("Recoveries", int((matches.status == "confirmed").sum()) if not matches.empty else 0)
    d.metric("Unread alerts", db.unread_count(user["id"]))
    if len(action):
        st.warning(f"You have {len(action)} match(es) waiting for you – open **🎯 My Matches**.")

    k = analytics.kpis()
    st.subheader("Community activity")
    c1, c2, c3 = st.columns(3)
    c1.metric("Open lost", k["open_lost"]); c2.metric("Open found", k["open_found"])
    c3.metric("Community recoveries", k["recoveries"])
    items = db.get_items()
    if not items.empty:
        x, y = st.columns(2)
        with x:
            st.caption("Reports by category")
            st.bar_chart(items.groupby(["category", "kind"]).size().unstack(fill_value=0))
        with y:
            st.caption("Hotspot locations")
            st.bar_chart(items["location"].replace("", pd.NA).dropna().str.title().value_counts().head(8))


def report_page(user, kind):
    is_lost = kind == "lost"
    hero("📢 Report a Lost Item" if is_lost else "🎁 Report a Found Item",
         "Add a clear photo – image matching is the strongest signal." if is_lost
         else "Thank you for helping! Finders earn reward points for every confirmed handover.")
    with st.form(f"form_{kind}", clear_on_submit=True):
        c1, c2 = st.columns(2)
        title = c1.text_input("Item name *", placeholder="e.g. Black leather wallet")
        category = c2.selectbox("Category", db.CATEGORIES)
        color = c1.selectbox("Main colour", db.COLORS, index=len(db.COLORS) - 1)
        brand = c2.text_input("Brand (optional)")
        desc = st.text_area("Description", placeholder="Distinguishing marks, contents, stickers, scratches…")
        img = st.file_uploader("Photo (strongly recommended)", type=["png", "jpg", "jpeg", "webp"])
        reward = 0
        if is_lost:
            reward = st.slider("🎁 Reward for the finder (points)", 0, 200, 20, 5,
                               help="Awarded on top of the base reward when the finder confirms the handover.")
        with st.expander("More details (optional)"):
            location = st.text_input("Location", placeholder="e.g. Main Library, 2nd floor")
            when = st.date_input("Date lost" if is_lost else "Date found", value=date.today(),
                                 max_value=date.today())
        go = st.form_submit_button("Submit report", type="primary")
    if not go:
        return
    if not title.strip():
        st.error("Please enter the item name.")
        return
    item_id, matches, hits = services.report_item(user, kind, title, category, color, brand, desc,
                                                  location, when, img, reward)
    st.success(f"Report saved – reference **#{item_id}**")
    if hits:
        st.balloons()
        st.success(f"🎯 {len(hits)} strong match(es) found – the other party has been notified instantly.")
    else:
        st.info("No strong match yet. We'll alert you automatically as soon as a matching item is reported.")
    if not matches.empty:
        st.subheader("Closest candidates right now")
        for _, m in matches.iterrows():
            candidate_card(m.to_dict())


def my_items_page(user):
    hero("📦 My Items", "Everything you've reported.")
    df = db.get_items(user_id=user["id"])
    if df.empty:
        st.info("You haven't reported anything yet.")
        return
    tabs = st.tabs([f"Lost ({(df.kind == 'lost').sum()})", f"Found ({(df.kind == 'found').sum()})"])
    for tab, kind in zip(tabs, ("lost", "found")):
        with tab:
            for _, it in df[df.kind == kind].iterrows():
                it = it.to_dict()
                with st.container(border=True):
                    c1, c2, c3 = st.columns([1.2, 4, 1.2])
                    with c1:
                        show_image(it["image_path"], 110)
                    with c2:
                        r = badge(f"🎁 {it['reward']} pts", "reward") if it["reward"] else ""
                        st.markdown(f"{badge(it['status'].upper(), 'resolved' if it['status'] == 'resolved' else kind)}{r} **{it['title']}**",
                                    unsafe_allow_html=True)
                        st.caption(item_meta(it))
                        if it["description"]:
                            st.write(it["description"])
                    with c3:
                        if it["status"] == "open" and st.button("🗑️ Delete", key=f"del_{it['id']}"):
                            db.delete_item(int(it["id"]))
                            db.log(user, "delete_item", f"#{it['id']}")
                            st.rerun()


def pair_card(m, user, section):
    role = "owner" if m["lost_user"] == user["id"] else "finder"
    mid = int(m["id"])
    with st.container(border=True):
        c1, c2, c3 = st.columns([3, 3, 2])
        with c1:
            st.markdown(badge("LOST", "lost") + (badge(f"🎁 {int(m['reward'])} pts", "reward") if m["reward"] else ""),
                        unsafe_allow_html=True)
            show_image(m["lost_image"], 140)
            st.markdown(f"**{m['lost_title']}**")
            st.caption(f"📍 {m['lost_location'] or '—'} · 📅 {m['lost_date']}")
        with c2:
            st.markdown(badge("FOUND", "found"), unsafe_allow_html=True)
            show_image(m["found_image"], 140)
            st.markdown(f"**{m['found_title']}**")
            st.caption(f"📍 {m['found_location'] or '—'} · 📅 {m['found_date']}")
        with c3:
            det = json.loads(m["details"]) if isinstance(m["details"], str) else None
            score_panel(float(m["score"]), det)
            st.markdown(badge(m["status"].upper(), m["status"]), unsafe_allow_html=True)

        st.caption(f"You are the **{'owner (lost)' if role == 'owner' else 'finder'}** · "
                   f"other party: **{m['found_username'] if role == 'owner' else m['lost_username']}**")
        if m["status"] in ("claimed", "confirmed"):
            if role == "owner":
                st.info(f"📞 Finder contact: {m['found_name'] or m['found_username']} · {m['found_phone'] or '—'} · {m['found_email']}")
            else:
                st.info(f"📞 Owner contact: {m['lost_name'] or m['lost_username']} · {m['lost_phone'] or '—'} · {m['lost_email']}")

        def act(fn, *a, msg=""):
            try:
                fn(*a)
                if msg:
                    st.toast(msg, icon="✅")
                st.rerun()
            except ValueError as e:
                st.error(str(e))

        if m["status"] == "pending":
            if role == "owner":
                a, b, _ = st.columns([2, 2, 4])
                if a.button("✅ This is mine – claim", key=f"{section}_claim_{mid}", type="primary"):
                    act(services.claim_match, mid, user)
                if b.button("❌ Not mine", key=f"{section}_no_{mid}"):
                    act(services.reject_match, mid, user)
            else:
                st.caption("⏳ Waiting for the owner to review this match.")
        elif m["status"] == "claimed":
            if role == "finder":
                a, b, _ = st.columns([2, 2, 4])
                if a.button("🤝 Confirm handover", key=f"{section}_ok_{mid}", type="primary"):
                    act(services.confirm_match, mid, user)
                if b.button("Decline claim", key=f"{section}_dec_{mid}"):
                    act(services.reject_match, mid, user)
            else:
                st.caption("⏳ Claim sent – waiting for the finder to confirm the handover.")
        elif m["status"] == "confirmed":
            st.success(f"✅ Recovered. Finder earned {services.BASE_REWARD + int(m['reward'] or 0)} points.")
            revs = db.get_reviews(match_id=mid)
            for _, r in revs.iterrows():
                st.write(f"{'⭐' * int(r['rating'])} — *{r['comment'] or 'No comment'}* · by **{r['reviewer']}**")
            if user["id"] not in revs["reviewer_id"].tolist():
                with st.form(f"rev_{section}_{mid}"):
                    st.markdown("**Rate your experience**")
                    rating = st.radio("Rating", [5, 4, 3, 2, 1], horizontal=True,
                                      format_func=lambda x: "⭐" * x, key=f"rt_{section}_{mid}")
                    comment = st.text_input("Comment (optional)", key=f"cm_{section}_{mid}")
                    if st.form_submit_button("Submit review"):
                        act(services.submit_review, mid, user, rating, comment, msg="Thanks for your feedback!")


def matches_page(user):
    hero("🎯 My Matches", "Review AI-detected matches, claim your item and confirm handovers.")
    df = db.list_matches(user_id=user["id"])
    if df.empty:
        st.info("No matches yet. You'll be notified the moment one is found.")
        return
    active = df[df.status.isin(["pending", "claimed"])]
    done = df[df.status == "confirmed"]
    closed = df[df.status.isin(["rejected", "expired"])]
    t1, t2, t3 = st.tabs([f"⚡ Active ({len(active)})", f"✅ Recovered ({len(done)})", f"🗂️ Closed ({len(closed)})"])
    for tab, frame, sec in ((t1, active, "a"), (t2, done, "d"), (t3, closed, "c")):
        with tab:
            if frame.empty:
                st.caption("Nothing here.")
            for _, m in frame.iterrows():
                pair_card(m.to_dict(), user, sec)


def notifications_page(user):
    hero("🔔 Notifications", "Instant alerts about matches, claims, rewards and reviews.")
    df = db.get_notifications(user["id"])
    if df.empty:
        st.info("No notifications yet.")
        return
    for _, n in df.iterrows():
        with st.container(border=True):
            st.markdown(f"{'🔵 ' if not n['is_read'] else ''}**{n['title']}**  \n{n['message']}")
            st.caption(n["created_at"].replace("T", " "))
    db.mark_all_read(user["id"])


def browse_page(user):
    hero("🔍 Browse & Photo Search", "Search open reports – or upload a photo and find visually similar items.")
    open_items = db.get_items(status="open")
    with st.expander("📷 Search by photo", expanded=False):
        st.caption(f"Engine: {image_features.backend_label()}")
        up = st.file_uploader("Upload a photo of the item", type=["png", "jpg", "jpeg", "webp"], key="photo_search")
        want = st.radio("Look through", ["found", "lost"], horizontal=True,
                        format_func=lambda x: "Found items" if x == "found" else "Lost items")
        if up:
            res = matcher.image_search(up.getvalue(), open_items[open_items.kind == want], k=6)
            if res.empty:
                st.info("No items with photos to compare against.")
            for _, r in res.iterrows():
                with st.container(border=True):
                    a, b = st.columns([1, 4])
                    with a:
                        show_image(r["image_path"], 110)
                    with b:
                        st.markdown(f"**{r['title']}**  ·  visual similarity **{r['score'] * 100:.0f}%**")
                        st.caption(item_meta(r))
                        st.progress(float(min(1, r["score"])))
    if open_items.empty:
        st.info("No open reports.")
        return
    c1, c2, c3 = st.columns(3)
    k = c1.selectbox("Type", ["All", "lost", "found"])
    cat = c2.selectbox("Category", ["All"] + db.CATEGORIES)
    q = c3.text_input("Keyword")
    df = open_items
    if k != "All": df = df[df.kind == k]
    if cat != "All": df = df[df.category == cat]
    if q:
        blob = df[["title", "description", "location", "brand"]].fillna("").agg(" ".join, axis=1)
        df = df[blob.str.contains(q, case=False)]
    st.caption(f"{len(df)} result(s)")
    cols = st.columns(3)
    for i, (_, r) in enumerate(df.iterrows()):
        with cols[i % 3], st.container(border=True):
            show_image(r["image_path"], 140)
            rw = badge(f"🎁 {int(r['reward'])} pts", "reward") if r["reward"] else ""
            st.markdown(f"{badge(r['kind'].upper(), r['kind'])}{rw} **{r['title']}**", unsafe_allow_html=True)
            st.caption(item_meta(r))
            st.write(r["description"])


def leaderboard_page(user):
    hero("🏆 Finder Leaderboard", f"Finders earn {services.BASE_REWARD} base points + the owner's reward for every confirmed handover.")
    users = db.list_users()
    users = users[users.role == "user"]
    conf = db.list_matches(status="confirmed")
    rec = conf.groupby("found_user").size() if not conf.empty else pd.Series(dtype=int)
    users = users.assign(recoveries=users["id"].map(rec).fillna(0).astype(int),
                         badge=users["points"].map(services.badge)).sort_values("points", ascending=False)
    table = users[["username", "badge", "points", "recoveries", "avg_rating"]].reset_index(drop=True)
    table.index += 1
    st.dataframe(table, width="stretch")
    if users["points"].sum():
        st.bar_chart(users.set_index("username")["points"])
    st.caption("Badges: 🌱 Newcomer · 🥉 Bronze ≥ 50 · 🥈 Silver ≥ 150 · 🥇 Gold ≥ 300 points")


def profile_page(user):
    hero("👤 My Profile", f"{services.badge(user['points'])} · {user['points']} points")
    with st.form("profile"):
        a, b = st.columns(2)
        name = a.text_input("Full name", user["full_name"] or "")
        phone = b.text_input("Phone", user["phone"] or "")
        email = a.text_input("Email", user["email"])
        if st.form_submit_button("Save profile", type="primary"):
            if not validate_email(email):
                st.error("Enter a valid email.")
            else:
                try:
                    db.update_user(user["id"], full_name=name, phone=phone, email=email.lower())
                    db.log(user, "update_profile"); st.success("Profile updated."); st.rerun()
                except ValueError as e:
                    st.error(str(e))
    with st.form("pw"):
        st.markdown("**Change password**")
        old = st.text_input("Current password", type="password")
        new = st.text_input("New password (min 6)", type="password")
        if st.form_submit_button("Change password"):
            if db.authenticate(user["username"], old)[0] is None:
                st.error("Current password is incorrect.")
            elif len(new) < 6:
                st.error("New password is too short.")
            else:
                db.set_password(user["id"], new); db.log(user, "change_password"); st.success("Password changed.")
    st.subheader("Reviews about you")
    revs = db.get_reviews(reviewee_id=user["id"])
    if revs.empty:
        st.caption("No reviews yet.")
    else:
        st.metric("Average rating", f"{revs['rating'].mean():.2f} ⭐ ({len(revs)})")
        for _, r in revs.iterrows():
            st.write(f"{'⭐' * int(r['rating'])} — *{r['comment'] or 'No comment'}* · {r['reviewer']}")


# ============================================================ admin
def admin_page(admin):
    hero("🛠️ Admin Panel", "User management, activity monitoring, reports and system performance.")
    t = st.tabs(["📊 Overview", "👥 Users", "📦 Items", "🔗 Matches", "🕵️ Activity",
                 "📑 Reports", "⚙️ Performance & System"])

    # ---------------- overview
    with t[0]:
        k = analytics.kpis()
        r1 = st.columns(5)
        r1[0].metric("Members", k["users"]); r1[1].metric("Blocked", k["blocked"])
        r1[2].metric("Reports", k["items"]); r1[3].metric("Open lost", k["open_lost"])
        r1[4].metric("Open found", k["open_found"])
        r2 = st.columns(5)
        r2[0].metric("Recoveries", k["recoveries"]); r2[1].metric("Recovery rate", f"{k['recovery_rate']:.0f}%")
        r2[2].metric("Avg days to recover", k["avg_days"] if k["avg_days"] is not None else "—")
        r2[3].metric("Avg rating", k["avg_rating"] if k["avg_rating"] else "—")
        r2[4].metric("Points awarded", k["points"])
        items = db.get_items()
        if not items.empty:
            a, b = st.columns(2)
            with a:
                st.caption("Reports per day")
                st.line_chart(items.groupby(["event_date", "kind"]).size().unstack(fill_value=0))
            with b:
                st.caption("Match funnel")
                m = db.list_matches()
                if not m.empty:
                    st.bar_chart(m["status"].value_counts())
            st.caption("Items by category")
            st.bar_chart(items.groupby(["category", "kind"]).size().unstack(fill_value=0))

    # ---------------- users
    with t[1]:
        users = db.list_users()
        st.dataframe(users, width="stretch", hide_index=True)
        sel = st.selectbox("Select user", users["id"].tolist(),
                           format_func=lambda i: f"#{i} – {users[users.id == i].iloc[0]['username']}")
        u = db.get_user(int(sel))
        self_sel = u["id"] == admin["id"]
        a, b, c = st.columns(3)
        if a.button("🚫 Block" if u["is_active"] else "✅ Unblock", disabled=self_sel):
            db.update_user(u["id"], is_active=0 if u["is_active"] else 1)
            db.log(admin, "admin_block_toggle", u["username"]); st.rerun()
        newrole = "user" if u["role"] == "admin" else "admin"
        if b.button(f"Make {newrole}", disabled=self_sel):
            db.update_user(u["id"], role=newrole); db.log(admin, "admin_role_change", f"{u['username']}→{newrole}"); st.rerun()
        pts = c.number_input("Set points", 0, 100000, int(u["points"]), key=f"pts_{u['id']}")
        if c.button("Save points"):
            db.update_user(u["id"], points=int(pts)); db.log(admin, "admin_set_points", f"{u['username']}={pts}"); st.rerun()
        d, e = st.columns(2)
        with d.form("resetpw"):
            npw = st.text_input("New password for this user", type="password")
            if st.form_submit_button("Reset password") and len(npw) >= 6:
                db.set_password(u["id"], npw); db.log(admin, "admin_reset_password", u["username"]); st.success("Password reset.")
        with e:
            ok = st.checkbox("Confirm permanent deletion (user + their items)", key=f"cd_{u['id']}")
            if st.button("🗑️ Delete user", disabled=self_sel or not ok):
                db.delete_user(u["id"]); db.log(admin, "admin_delete_user", u["username"]); st.rerun()

    # ---------------- items
    with t[2]:
        items = db.get_items()
        view = items.drop(columns=["image_path"]) if not items.empty else items
        st.dataframe(view, width="stretch", hide_index=True)
        if not items.empty:
            sel = st.selectbox("Select item", items["id"].tolist(),
                               format_func=lambda i: f"#{i} – {items[items.id == i].iloc[0]['title']}", key="itm_sel")
            a, b, c = st.columns(3)
            if a.button("Mark resolved"):
                db.set_item_status(int(sel), "resolved"); db.log(admin, "admin_item_resolve", f"#{sel}"); st.rerun()
            if b.button("Re-open"):
                db.set_item_status(int(sel), "open"); db.log(admin, "admin_item_reopen", f"#{sel}"); st.rerun()
            if c.button("Delete item"):
                db.delete_item(int(sel)); db.log(admin, "admin_item_delete", f"#{sel}"); st.rerun()

    # ---------------- matches
    with t[3]:
        m = db.list_matches()
        if m.empty:
            st.info("No matches yet.")
        else:
            f = st.multiselect("Status", sorted(m.status.unique()), default=sorted(m.status.unique()))
            st.dataframe(m[m.status.isin(f)][["id", "lost_title", "lost_username", "found_title", "found_username",
                                              "score", "status", "created_at", "claimed_at", "confirmed_at"]],
                         width="stretch", hide_index=True)

    # ---------------- activity
    with t[4]:
        act = db.get_activity()
        if act.empty:
            st.info("No activity yet.")
        else:
            a, b = st.columns(2)
            who = a.multiselect("User", sorted(act.username.unique()))
            what = b.multiselect("Action", sorted(act.action.unique()))
            if who: act = act[act.username.isin(who)]
            if what: act = act[act.action.isin(what)]
            st.dataframe(act, width="stretch", hide_index=True)
            st.download_button("⬇️ Export activity CSV", act.to_csv(index=False), "activity.csv", "text/csv")
            st.caption("Actions by type")
            st.bar_chart(act["action"].value_counts())

    # ---------------- reports
    with t[5]:
        c1, c2 = st.columns(2)
        start = c1.date_input("From", date.today() - timedelta(days=30))
        end = c2.date_input("To", date.today())
        items, matches, act, users = db.get_items(), db.list_matches(), db.get_activity(), db.list_users()
        in_rng = lambda s: (pd.to_datetime(s).dt.date >= start) & (pd.to_datetime(s).dt.date <= end)
        i_r = items[in_rng(items["created_at"])] if not items.empty else items
        m_r = matches[in_rng(matches["created_at"])] if not matches.empty else matches
        a_r = act[in_rng(act["created_at"])] if not act.empty else act
        summary = pd.DataFrame({
            "Metric": ["New reports", "…lost", "…found", "Matches generated", "Confirmed recoveries",
                       "Rejected matches", "New members", "Logins", "Activity events"],
            "Value": [len(i_r), int((i_r.kind == "lost").sum()) if len(i_r) else 0,
                      int((i_r.kind == "found").sum()) if len(i_r) else 0, len(m_r),
                      int((m_r.status == "confirmed").sum()) if len(m_r) else 0,
                      int((m_r.status == "rejected").sum()) if len(m_r) else 0,
                      int(in_rng(users["created_at"]).sum()),
                      int((a_r.action == "login").sum()) if len(a_r) else 0, len(a_r)]})
        st.subheader(f"Summary {start} → {end}")
        st.dataframe(summary, width="stretch", hide_index=True)
        d1, d2, d3, d4, d5 = st.columns(5)
        d1.download_button("Summary CSV", summary.to_csv(index=False), "summary.csv", "text/csv")
        d2.download_button("Users CSV", users.to_csv(index=False), "users.csv", "text/csv")
        d3.download_button("Items CSV", items.drop(columns=["image_path"], errors="ignore").to_csv(index=False), "items.csv", "text/csv")
        d4.download_button("Matches CSV", matches.to_csv(index=False) if not matches.empty else "", "matches.csv", "text/csv")
        d5.download_button("Activity CSV", act.to_csv(index=False), "activity.csv", "text/csv")

    # ---------------- performance & system
    with t[6]:
        k = analytics.kpis()
        st.subheader("Matching performance")
        p = st.columns(4)
        p[0].metric("Alert precision", f"{k['precision']:.0f}%" if k["precision"] is not None else "—",
                    help="Confirmed ÷ (confirmed + rejected) matches – how often an alert was right.")
        p[1].metric("Matches generated", k["matches"])
        p[2].metric("Pending / claimed", f"{k['pending']} / {k['claimed']}")
        p[3].metric("Items with photo", f"{k['with_photo']}/{k['items']}")

        e1, e2 = st.columns(2)
        with e1:
            if st.button("▶ Run ranking evaluation"):
                ss["eval_cache"] = analytics.ranking_eval()
                ss["eval_done"] = True
            if ss.get("eval_done"):
                ev = ss.get("eval_cache")
                if ev:
                    st.write(f"Ground truth: **{ev['n']}** confirmed recoveries")
                    q = st.columns(3)
                    q[0].metric("Top-1 accuracy", f"{ev['top1']:.0f}%")
                    q[1].metric("Top-3 accuracy", f"{ev['top3']:.0f}%")
                    q[2].metric("MRR", f"{ev['mrr']:.2f}")
                else:
                    st.info("Needs at least one confirmed recovery.")
        with e2:
            if st.button("▶ Run latency benchmark"):
                ss["lat_cache"] = analytics.latency_benchmark()
                ss["lat_done"] = True
            if ss.get("lat_done"):
                lt = ss.get("lat_cache")
                if lt:
                    st.metric("Avg match time", f"{lt['avg_ms']:.1f} ms",
                              help=f"{lt['runs']} queries against {lt['pool']} found items; max {lt['max_ms']:.1f} ms")
                else:
                    st.info("Needs lost and found items.")

        sw = analytics.threshold_sweep()
        if not sw.empty:
            st.caption("Precision / recall of the alert threshold (from owner decisions)")
            st.line_chart(sw.set_index("threshold"))
        so = analytics.score_by_outcome()
        if not so.empty:
            st.caption("Match score by outcome")
            st.dataframe(so, width="stretch")

        st.subheader("System oversight")
        st.table(pd.DataFrame(analytics.system_info().items(), columns=["Component", "Status"]).set_index("Component"))

        st.subheader("Matching settings")
        w = services.get_weights()
        with st.form("settings"):
            thr = st.slider("Alert threshold (matches ≥ this create notifications)", 0.2, 0.95, services.get_threshold(), 0.05)
            topk = st.slider("Top-K candidates per query", 1, 10, services.get_top_k())
            cols = st.columns(6)
            new_w = {n: cols[i].slider(n.title(), 0.0, 1.0, float(w[n]), 0.05) for i, n in enumerate(matcher.FEATURES)}
            if st.form_submit_button("Save settings", type="primary"):
                db.set_setting("threshold", thr); db.set_setting("top_k", topk)
                db.set_setting("weights", json.dumps(new_w)); db.log(admin, "admin_settings", f"thr={thr}, k={topk}")
                st.success("Saved.")
        st.subheader("Data tools")
        a, b = st.columns(2)
        if a.button("🌱 Load demo data (users alice/bob/carol/dave · password demo123)"):
            services.seed_demo(); st.success("Demo data loaded."); st.rerun()
        if b.button("🗑️ Delete ALL data except admins"):
            db.clear_demo_and_data(); db.log(admin, "admin_clear_data"); st.rerun()


# ============================================================ main
uid = ss.get("uid")
user = db.get_user(uid) if uid else None
if user and not user["is_active"]:
    ss.pop("uid", None); user = None

if not user:
    auth_page()
    st.stop()

# ---- live notification toasts (polls every 15 s where supported)
def _toast_new(u):
    df = db.get_notifications(u, unread_only=True, limit=20)
    if not df.empty:
        new = df[df["id"] > ss.get("seen_notif", 0)].sort_values("id")
        for _, n in new.tail(3).iterrows():
            st.toast(f"**{n['title']}**\n\n{n['message'][:140]}", icon="🔔")
        ss["seen_notif"] = int(df["id"].max())


if hasattr(st, "fragment"):
    @st.fragment(run_every="15s")
    def _live(u):
        _toast_new(u)
    _live(user["id"])
else:
    _toast_new(user["id"])

PAGES = {"dash": "🏠 Dashboard", "lost": "📢 Report Lost", "found": "🎁 Report Found",
         "mine": "📦 My Items", "matches": "🎯 My Matches", "notifs": "🔔 Notifications",
         "browse": "🔍 Browse & Photo Search", "leaders": "🏆 Leaderboard", "profile": "👤 Profile"}
if user["role"] == "admin":
    PAGES["admin"] = "🛠️ Admin Panel"

unread = db.unread_count(user["id"])
mm = db.list_matches(user_id=user["id"])
todo = 0 if mm.empty else int((((mm.status == "pending") & (mm.lost_user == user["id"])) |
                               ((mm.status == "claimed") & (mm.found_user == user["id"]))).sum())


def nav_label(key):
    extra = {"notifs": unread, "matches": todo}.get(key, 0)
    return PAGES[key] + (f"  ({extra})" if extra else "")


st.sidebar.title("🔎 Smart Lost & Found")
st.sidebar.markdown(f"**{user['full_name'] or user['username']}**  \n"
                    f"{'🛡️ Admin · ' if user['role'] == 'admin' else ''}{services.badge(user['points'])} · {user['points']} pts")
page = st.sidebar.radio("Navigate", list(PAGES), format_func=nav_label, key="nav")
st.sidebar.divider()
if st.sidebar.button("🚪 Logout"):
    db.log(user, "logout")
    logout()
st.sidebar.caption(f"Image engine: {image_features.backend_label()}")

{"dash": lambda: dashboard_page(user),
 "lost": lambda: report_page(user, "lost"),
 "found": lambda: report_page(user, "found"),
 "mine": lambda: my_items_page(user),
 "matches": lambda: matches_page(user),
 "notifs": lambda: notifications_page(user),
 "browse": lambda: browse_page(user),
 "leaders": lambda: leaderboard_page(user),
 "profile": lambda: profile_page(user),
 "admin": lambda: admin_page(user)}[page]()
