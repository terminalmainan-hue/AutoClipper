"""Cari video YouTube yang sedang naik daun untuk bahan klip (YouTube Data API v3, gratis)."""

import math
import re
from datetime import datetime, timedelta, timezone

import requests
import streamlit as st

from common import key_input

API = "https://www.googleapis.com/youtube/v3"

st.sidebar.header("🔑 API key")
st.sidebar.caption("YouTube Data API v3 (gratis, 10.000 unit/hari). Satu pencarian ±100–200 unit.")
yt_key = key_input("YouTube API key", "YOUTUBE_API_KEY",
                   "console.cloud.google.com → aktifkan YouTube Data API v3 → Credentials → API key")

st.title("🔥 Cari Video Viral untuk Di-clip")
st.caption("Video panjang (podcast, wawancara, stream) yang views-nya sedang melesat = bahan klip terbaik.")


def yt_get(endpoint, params, key):
    r = requests.get(f"{API}/{endpoint}", params={**params, "key": key}, timeout=30)
    if r.status_code != 200:
        try:
            msg = r.json()["error"]["message"]
        except Exception:
            msg = r.text[:300]
        if "quota" in msg.lower():
            msg += " — kuota harian habis, coba lagi besok."
        raise RuntimeError(f"YouTube API error {r.status_code}: {msg}")
    return r.json()


def iso_dur(s):
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return 0
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


def fmt(n):
    n = float(n or 0)
    for u, v in (("M", 1e6), ("rb", 1e3)):
        if n >= v:
            return f"{n / v:.1f}{u}".replace(".0", "")
    return str(int(n))


@st.cache_data(ttl=1800, show_spinner=False)
def search(key, q, days, region, lang, duration, order, n):
    after = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ids, tok = [], None
    while len(ids) < n:
        p = {"part": "id", "type": "video", "order": order, "maxResults": min(50, n - len(ids)),
             "publishedAfter": after, "videoDuration": duration, "regionCode": region}
        if q:
            p["q"] = q
        if lang:
            p["relevanceLanguage"] = lang
        if tok:
            p["pageToken"] = tok
        d = yt_get("search", p, key)
        ids += [i["id"]["videoId"] for i in d.get("items", []) if i.get("id", {}).get("videoId")]
        tok = d.get("nextPageToken")
        if not tok:
            break
    ids = list(dict.fromkeys(ids))
    vids = []
    for i in range(0, len(ids), 50):
        vids += yt_get("videos", {"part": "snippet,statistics,contentDetails",
                                  "id": ",".join(ids[i:i + 50])}, key).get("items", [])
    ch_ids = list({v["snippet"]["channelId"] for v in vids})
    subs = {}
    for i in range(0, len(ch_ids), 50):
        for c in yt_get("channels", {"part": "statistics", "id": ",".join(ch_ids[i:i + 50])},
                        key).get("items", []):
            subs[c["id"]] = int(c["statistics"].get("subscriberCount", 0) or 0)
    now = datetime.now(timezone.utc)
    rows = []
    for v in vids:
        sn, stt = v["snippet"], v.get("statistics", {})
        views = int(stt.get("viewCount", 0) or 0)
        likes = int(stt.get("likeCount", 0) or 0)
        comm = int(stt.get("commentCount", 0) or 0)
        pub = datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00"))
        age_h = max((now - pub).total_seconds() / 3600, 1)
        sub = subs.get(sn["channelId"], 0)
        vph = views / age_h
        rows.append({
            "id": v["id"], "title": sn["title"], "channel": sn["channelTitle"],
            "thumb": sn.get("thumbnails", {}).get("medium", {}).get("url", ""),
            "views": views, "vph": vph, "subs": sub, "age_h": age_h,
            "dur": iso_dur(v.get("contentDetails", {}).get("duration")),
            "eng": (likes + comm) / views * 100 if views else 0,
            "outlier": views / max(sub, 1000),
            "url": f"https://www.youtube.com/watch?v={v['id']}",
        })
    if not rows:
        return []
    # skor: kecepatan views 50%, outlier vs subscriber 30%, engagement 20% (skala log, relatif)
    def norm(vals):
        lv = [math.log10(x + 1) for x in vals]
        lo, hi = min(lv), max(lv)
        return [(x - lo) / (hi - lo) if hi > lo else 0.5 for x in lv]
    a, b, c = norm([r["vph"] for r in rows]), norm([r["outlier"] for r in rows]), norm([r["eng"] for r in rows])
    for r, x, y, z in zip(rows, a, b, c):
        r["score"] = round(100 * (0.5 * x + 0.3 * y + 0.2 * z))
    return sorted(rows, key=lambda r: r["score"], reverse=True)


target = st.segmented_control(
    "Sumber konten", ["🇮🇩 Indonesia", "🌍 Luar negeri → subtitle Indonesia"], key="target",
    default="🌍 Luar negeri → subtitle Indonesia")
foreign = target != "🇮🇩 Indonesia"
if foreign:
    st.info("Cari podcast/wawancara populer berbahasa Inggris. Tombol ✂️ Clip otomatis menyalakan "
            "**subtitle terjemahan Indonesia**. Konten ini jarang ada versi Indonesianya, jadi persaingannya kecil.")
    IDEAS = ["podcast", "interview", "business advice", "self improvement", "money mindset",
             "funny podcast moments", "relationship advice", "AI technology", "football interview"]
    pick = st.pills("Ide kata kunci", IDEAS, key="idea")
    if pick and pick != st.session_state.get("last_idea"):
        st.session_state["q"] = pick
    st.session_state["last_idea"] = pick

c1, c2 = st.columns([3, 1])
q = c1.text_input("Topik / kata kunci", key="q",
                  placeholder="mis. podcast, interview, business" if foreign else
                  "mis. podcast bisnis, bola, kisah sukses, horor")
period = c2.selectbox("Diupload dalam", ["24 jam", "3 hari", "7 hari", "30 hari"], index=2)
c3, c4, c5 = st.columns(3)
regions = ["US", "GB", "CA", "AU", "IN"] if foreign else ["ID", "MY", "PH", "US", "GB"]
region = c3.selectbox("Negara", regions, key=f"region_{foreign}")
dur = c4.selectbox("Panjang video", ["long", "medium", "any"],
                   format_func={"long": "> 20 menit (podcast)", "medium": "4–20 menit", "any": "Semua"}.get)
order = c5.selectbox("Urutkan pencarian", ["viewCount", "relevance", "date"],
                     format_func={"viewCount": "Views terbanyak", "relevance": "Relevan", "date": "Terbaru"}.get)

if st.button("🔍 Cari", type="primary", width="stretch"):
    if not yt_key:
        st.error("Masukkan YouTube API key di sidebar.")
        st.stop()
    days = {"24 jam": 1, "3 hari": 3, "7 hari": 7, "30 hari": 30}[period]
    lang = {"ID": "id", "MY": "ms", "PH": "en"}.get(region, "en")
    st.session_state.viral_foreign = foreign
    with st.spinner("Mencari & menghitung skor viral..."):
        try:
            st.session_state.viral = search(yt_key, q.strip(), days, region, lang, dur, order, 50)
        except Exception as e:
            st.error(str(e))

rows = st.session_state.get("viral")
if rows is not None:
    if not rows:
        st.warning("Tidak ada hasil. Coba kata kunci lain atau periode lebih panjang.")
    st.caption(f"{len(rows)} video · skor = kecepatan views 50% + views vs subscriber 30% + engagement 20%")
    for start in range(0, min(len(rows), 30), 3):
        cols = st.columns(3)
        for col, r in zip(cols, rows[start:start + 3]):
            with col.container(border=True):
                if r["thumb"]:
                    st.image(r["thumb"], width="stretch")
                st.markdown(f"**{r['title']}**")
                h = r["age_h"]
                age = f"{int(h)} jam" if h < 48 else f"{int(h / 24)} hari"
                st.caption(f"{r['channel']} · {fmt(r['subs'])} subs · {age} lalu · "
                           f"{r['dur'] // 60} mnt")
                m1, m2, m3 = st.columns(3)
                m1.metric("Skor", r["score"])
                m2.metric("Views", fmt(r["views"]))
                m3.metric("/jam", fmt(r["vph"]))
                if r["outlier"] >= 3:
                    st.markdown("`🚀 views jauh di atas jumlah subscriber`")
                b1, b2 = st.columns(2)
                b1.link_button("▶️ Tonton", r["url"], width="stretch")
                if b2.button("✂️ Clip", key=f"c_{r['id']}", width="stretch"):
                    st.session_state["prefill_url"] = r["url"]
                    st.session_state["prefill_foreign"] = st.session_state.get("viral_foreign", False)
                    st.switch_page("pages_app/clipper.py")

st.caption("⚠️ Pastikan ada izin dari pemilik video sebelum mengunggah ulang klipnya. "
           "Banyak kreator membuka program clipper resmi, cek deskripsi video atau channel mereka.")
