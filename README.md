# 🔎 Smart Lost & Found – AI Image Matching Platform (Streamlit)

A full-stack lost-and-found system: users register, report lost/found items **with photos**,
an **AI engine (image + text KNN matching)** finds the owner automatically, the owner is
**notified instantly**, the finder earns **reward points**, and both sides leave **reviews**.
Admins get user management, activity monitoring, reports and performance analysis.

## Run
```bash
pip install -r requirements.txt
streamlit run app.py
```
* Admin login: **admin / admin123** (set `ADMIN_PASSWORD=...` before the first run to change it)
* Admin → *Performance & System* → **Load demo data** creates users `alice, bob, carol, dave`
  (password `demo123`), items with generated photos, matches and finished recoveries.

## Feature checklist
| Feature | Where |
|---|---|
| Client registration & login (PBKDF2-hashed passwords, block/unblock) | Login page, `db.py` |
| Report lost / found items with images | Report Lost / Report Found |
| AI image matching (CNN or classical CV) + text KNN + place/date/colour | `matcher.py`, `image_features.py` |
| Search by photo | Browse & Photo Search |
| Instant notification to the owner (in-app toast + bell, optional e-mail) | `notify.py`, Notifications |
| Reward system (owner sets reward, finder earns points, badges, leaderboard) | `services.py`, Leaderboard |
| Review & feedback after recovery (1–5 ⭐ + comment, both directions) | My Matches → Recovered |
| Admin: user management, activity log, reports/CSV exports | Admin Panel |
| Performance analysis & oversight (Top-1/Top-3/MRR, precision, latency, threshold sweep, system info, tunable weights) | Admin → Performance & System |

## Workflow
`Report → auto-match → notify both parties → owner claims → finder confirms handover →
items resolved + reward points → reviews`

## AI details
* **Text**: TF-IDF (word 1-2-grams + char 3-5-grams) → `NearestNeighbors(cosine)` KNN.
* **Image** (`image_features.py`, auto-selected):
  * **Deep learning** – ResNet-18 CNN embeddings if you `pip install torch torchvision`
    (downloads ImageNet weights on first use).
  * **Computer vision** – HSV colour histogram + spatial colour grid + HOG-style edge histogram
    (pure NumPy/Pillow; the default, no downloads). Force with `IMAGE_BACKEND=classical|deep`.
* **Fusion**: weighted score of text, image, category, colour, location, date (+ brand bonus);
  weights/threshold are adjustable by the admin. If an item has no photo the image weight is
  dropped automatically.

## Optional e-mail alerts
Set `SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` before launching.

## Files
```
app.py             Streamlit UI (auth, user pages, admin panel)
services.py        workflow: matching, claims, rewards, reviews, demo data
matcher.py         KNN + hybrid scoring
image_features.py  CNN / classical-CV image embeddings
analytics.py       KPIs, ranking evaluation, latency, threshold sweep
notify.py          in-app + optional e-mail notifications
db.py              SQLite storage (swap for MySQL by changing _conn())
```
