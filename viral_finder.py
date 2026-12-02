"""
Cari Video Viral
----------------
Mencari video YouTube yang sedang naik daun sebagai bahan clipper,
memakai YouTube Data API v3 (gratis, 10.000 unit/hari).

Skor viral dihitung dari:
- Kecepatan views (views per jam sejak upload)   -> 50%
- Outlier (views dibanding jumlah subscriber)    -> 30%
- Engagement ((like + komentar) / views)        -> 20%
"""

import re
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests
import streamlit as st

API = "https://www.googleapis.com/youtube/v3"


# ------------------------------------------------------------------
# API key (aman: key dari Secrets tidak pernah dikirim ke browser)
# ------------------------------------------------------------------
def secret(name: str) -> str:
    try:
        return st.secrets.get(name, "")
    except Exception:
        return ""


def api_key_field() -> str:
    stored = secret("YOUTUBE_API_KEY")
    if stored:
        st.sidebar.success("YouTube API key: tersimpan aman di Secrets ✅")
        return stored
    return st.sidebar.text_input("YouTube Data API key", value="", type="password",
                                 placeholder="Tempel API key Anda",
                                 help="Gratis di console.cloud.google.com (aktifkan YouTube Data API v3)")


# ------------------------------------------------------------------
# YouTube Data API
# ------------------------------------------------------------------
def yt_get(endpoint: str, params: dict, key: str) -> dict:
    r = requests.get(f"{API}/{endpoint}", params={**params, "key": key}, timeout=30)
    if r.status_code != 200:
        try:
            msg = r.json()["error"]["message"]
        except Exception:
            msg = r.text[:500]
        if "quota" in msg.lower():
            msg += " (Kuota harian habis, reset setiap hari pukul ±14.00/15.00 WIB.)"
        raise RuntimeError(f"YouTube API error {r.status_code}: {msg}")
    return r.json()


@st.cache_data(ttl=3600, show_spinner=False)
def search_ids(key, query, published_after, region, lang, duration, order, n):
    ids, token = [], None
    while len(ids) < n:
        p = {"part": "id", "q": query, "type": "video", "order": order,
             "maxResults": min(50, n - len(ids)), "videoDuration": duration,
             "publishedAfter": published_after}
        if region:
            p["regionCode"] = region
        if lang:
            p["relevanceLanguage"] = lang
        if token:
            p["pageToken"] = token
        d = yt_get("search", p, key)
        ids += [it["id"]["videoId"] for it in d.get("items", []) if it.get("id", {}).get("videoId")]
        token = d.get("nextPageToken")
        if not token:
            break
    return list(dict.fromkeys(ids))


@st.cache_data(ttl=3600, show_spinner=False)
def trending_ids(key, region, category, n):
    ids, token = [], None
    while len(ids) < n:
        p = {"part": "id", "chart": "mostPopular", "regionCode": region or "ID",
             "maxResults": min(50, n - len(ids))}
        if category:
            p["videoCategoryId"] = category
        if token:
            p["pageToken"] = token
        d = yt_get("videos", p, key)
        ids += [it["id"] for it in d.get("items", [])]
        token = d.get("nextPageToken")
        if not token:
            break
    return ids


@st.cache_data(ttl=3600, show_spinner=False)
def video_details(key, ids: tuple) -> list[dict]:
    items = []
    for i in range(0, len(ids), 50):
        d = yt_get("videos", {"part": "snippet,statistics,contentDetails",
                              "id": ",".join(ids[i:i + 50])}, key)
        items += d.get("items", [])

    channel_ids = list({v["snippet"]["channelId"] for v in items})
    subs = {}
    for i in range(0, len(channel_ids), 50):
        d = yt_get("channels", {"part": "statistics", "id": ",".join(channel_ids[i:i + 50])}, key)
        for c in d.get("items", []):
            s = c.get("statistics", {})
            subs[c["id"]] = None if s.get("hiddenSubscriberCount") else int(s.get("subscriberCount", 0) or 0)

    rows = []
    for v in items:
        sn, st_, cd = v["snippet"], v.get("statistics", {}), v.get("contentDetails", {})
        if sn.get("liveBroadcastContent") in ("live", "upcoming"):
            continue
        thumbs = sn.get("thumbnails", {})
        thumb = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
        rows.append({
            "id": v["id"],
            "url": f"https://www.youtube.com/watch?v={v['id']}",
            "title": sn.get("title", ""),
            "channel": sn.get("channelTitle", ""),
            "published": sn.get("publishedAt", ""),
            "duration_s": parse_duration(cd.get("duration", "")),
            "views": int(st_.get("viewCount", 0) or 0),
            "likes": int(st_.get("likeCount", 0) or 0),
            "comments": int(st_.get("commentCount", 0) or 0),
            "subs": subs.get(sn["channelId"]),
            "thumb": thumb,
        })
    return rows


# ------------------------------------------------------------------
# Perhitungan skor viral
# ------------------------------------------------------------------
def parse_duration(iso: str) -> int:
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def build_table(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    now = datetime.now(timezone.utc)
    df["published"] = pd.to_datetime(df["published"], utc=True)
    df["age_hours"] = ((now - df["published"]).dt.total_seconds() / 3600).clip(lower=1)
    df["views_per_hour"] = df["views"] / df["age_hours"]
    df["engagement"] = (df["likes"] + df["comments"]) / df["views"].clip(lower=1) * 100
    df["outlier"] = df.apply(lambda r: r["views"] / r["subs"] if r["subs"] else None, axis=1).astype(float)

    vel = df["views_per_hour"].rank(pct=True)
    eng = df["engagement"].rank(pct=True)
    out = df["outlier"].rank(pct=True).fillna(0.5)
    df["score"] = (100 * (0.5 * vel + 0.3 * out + 0.2 * eng)).round().astype(int)
    return df


def fmt_num(n) -> str:
    if n is None or pd.isna(n):
        return "-"
    n = float(n)
    for div, suf in [(1e9, "M"), (1e6, "jt"), (1e3, "rb")]:
        if n >= div:
            return f"{n / div:.1f}".rstrip("0").rstrip(".") + suf
    return f"{int(n)}"


def fmt_dur(s: int) -> str:
    h, rem = divmod(int(s), 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def fmt_age(hours: float) -> str:
    if hours < 24:
        return f"{int(hours)} jam lalu"
    days = hours / 24
    if days < 30:
        return f"{int(days)} hari lalu"
    return f"{int(days / 30)} bulan lalu"


def badges(r) -> list[str]:
    b = []
    if r["views_per_hour"] >= 10_000:
        b.append("🔥 Meledak")
    elif r["views_per_hour"] >= 1_000:
        b.append("📈 Naik cepat")
    if r["outlier"] and r["outlier"] >= 3:
        b.append(f"🚀 {r['outlier']:.0f}x subscriber")
    if r["engagement"] >= 5:
        b.append("💬 Engagement tinggi")
    if r["duration_s"] >= 20 * 60:
        b.append("🎙️ Cocok di-clip")
    return b


# ------------------------------------------------------------------
# UI
# ------------------------------------------------------------------
st.title("🔥 Cari Video Viral")
st.caption("Temukan video YouTube yang sedang naik daun sebagai bahan clipper.")

st.sidebar.header("⚙️ Pengaturan")
key = api_key_field()

REGIONS = {"Indonesia": "ID", "Malaysia": "MY", "Amerika Serikat": "US", "Global": None}
LANGS = {"Indonesia": "id", "Inggris": "en", "Semua": None}
DURATIONS = {
    "Panjang (>20 menit) — terbaik untuk clipper": "long",
    "Sedang (4–20 menit)": "medium",
    "Pendek (<4 menit)": "short",
    "Semua durasi": "any",
}
PERIODS = {"24 jam terakhir": 1, "3 hari terakhir": 3, "7 hari terakhir": 7,
           "30 hari terakhir": 30, "90 hari terakhir": 90, "1 tahun terakhir": 365}
ORDERS = {"Views terbanyak": "viewCount", "Paling relevan": "relevance",
          "Terbaru": "date", "Rating tertinggi": "rating"}
CATEGORIES = {"Semua": None, "Hiburan": "24", "Orang & Blog (podcast, vlog)": "22",
              "Komedi": "23", "Gaming": "20", "Berita & Politik": "25", "Pendidikan": "27",
              "Olahraga": "17", "Musik": "10", "Gaya hidup & Tips": "26", "Sains & Teknologi": "28"}

mode = st.radio("Mode", ["🔎 Cari dengan kata kunci", "📊 Trending sekarang"], horizontal=True)

if mode.startswith("🔎"):
    query = st.text_input("Kata kunci", placeholder="mis. podcast, mindset sukses, horor, debat, prank, tips bisnis")
    st.caption("Tips: kata kunci seperti **podcast**, **wawancara**, **ngobrol**, atau **live** "
               "biasanya menghasilkan video panjang yang banyak momen menariknya.")
    c1, c2, c3 = st.columns(3)
    period = c1.selectbox("Diupload dalam", list(PERIODS), index=2)
    duration = c2.selectbox("Durasi video", list(DURATIONS))
    order = c3.selectbox("Urutkan pencarian", list(ORDERS))
    c4, c5, c6 = st.columns(3)
    region = c4.selectbox("Wilayah", list(REGIONS))
    lang = c5.selectbox("Bahasa", list(LANGS))
    n = c6.select_slider("Jumlah video dicek", [25, 50, 100], value=50)
    st.caption(f"Biaya kuota ±{100 * ((n + 49) // 50) + 4} unit dari 10.000 unit gratis per hari.")
else:
    query = None
    c1, c2, c3 = st.columns(3)
    region = c1.selectbox("Wilayah", [r for r in REGIONS if REGIONS[r]])
    category = c2.selectbox("Kategori", list(CATEGORIES))
    n = c3.select_slider("Jumlah video", [25, 50], value=50)
    st.caption("Biaya kuota ±4 unit (sangat hemat).")

if st.button("🔍 Cari video viral", type="primary", use_container_width=True):
    if not key:
        st.error("Isi YouTube Data API key di sidebar terlebih dahulu.")
        st.stop()
    try:
        with st.spinner("Mencari dan menganalisis video..."):
            if mode.startswith("🔎"):
                if not query:
                    st.error("Isi kata kunci terlebih dahulu.")
                    st.stop()
                # dibulatkan per jam supaya hasil bisa di-cache dan hemat kuota
                after = (datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
                         - timedelta(days=PERIODS[period])).strftime("%Y-%m-%dT%H:%M:%SZ")
                ids = search_ids(key, query, after, REGIONS[region], LANGS[lang],
                                 DURATIONS[duration], ORDERS[order], n)
            else:
                ids = trending_ids(key, REGIONS[region], CATEGORIES[category], n)
            rows = video_details(key, tuple(ids)) if ids else []
        st.session_state.viral_df = build_table(rows)
    except Exception as e:
        st.error(str(e))

df = st.session_state.get("viral_df")
if df is None:
    st.info("Atur pencarian lalu klik **Cari video viral**.")
    st.stop()
if df.empty:
    st.warning("Tidak ada video ditemukan. Coba kata kunci lain atau perpanjang periode.")
    st.stop()

# --- Filter & urutan hasil ---
st.divider()
f1, f2, f3, f4 = st.columns(4)
sort_by = f1.selectbox("Urutkan hasil", ["Skor viral", "Views per jam", "Total views",
                                         "Engagement", "Views vs subscriber"])
min_views = f2.number_input("Minimal views", 0, step=10_000, value=0)
min_minutes = f3.number_input("Minimal durasi (menit)", 0, step=5, value=0)
view = f4.radio("Tampilan", ["Kartu", "Tabel"], horizontal=True)

col = {"Skor viral": "score", "Views per jam": "views_per_hour", "Total views": "views",
       "Engagement": "engagement", "Views vs subscriber": "outlier"}[sort_by]
show = df[(df["views"] >= min_views) & (df["duration_s"] >= min_minutes * 60)]
show = show.sort_values(col, ascending=False, na_position="last").reset_index(drop=True)

st.subheader(f"{len(show)} video ditemukan")
st.caption("Skor viral (0–100) bersifat relatif terhadap hasil pencarian ini: "
           "50% kecepatan views, 30% views dibanding subscriber, 20% engagement.")

csv = show[["title", "channel", "url", "score", "views", "views_per_hour", "engagement",
            "outlier", "subs", "duration_s", "published"]].to_csv(index=False).encode("utf-8")
st.download_button("⬇️ Unduh hasil (CSV)", csv, "video_viral.csv", "text/csv")

if view == "Tabel":
    tbl = pd.DataFrame({
        "Thumbnail": show["thumb"],
        "Judul": show["title"],
        "Channel": show["channel"],
        "Skor": show["score"],
        "Views": show["views"],
        "Views/jam": show["views_per_hour"].round(),
        "Engagement %": show["engagement"].round(2),
        "x Subscriber": show["outlier"].round(1),
        "Durasi": show["duration_s"].apply(fmt_dur),
        "Link": show["url"],
    })
    st.dataframe(tbl, hide_index=True, use_container_width=True, height=600, column_config={
        "Thumbnail": st.column_config.ImageColumn(width="small"),
        "Skor": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d"),
        "Link": st.column_config.LinkColumn(display_text="Buka"),
    })
else:
    cols_per_row = 3
    for start in range(0, len(show), cols_per_row):
        cols = st.columns(cols_per_row)
        for col_ui, (_, r) in zip(cols, show.iloc[start:start + cols_per_row].iterrows()):
            with col_ui.container(border=True):
                if r["thumb"]:
                    st.image(r["thumb"], use_container_width=True)
                st.markdown(f"**{r['title']}**")
                st.caption(f"{r['channel']} · {fmt_num(r['subs'])} subscriber · {fmt_age(r['age_hours'])}")
                m1, m2, m3 = st.columns(3)
                m1.metric("Skor", r["score"])
                m2.metric("Views", fmt_num(r["views"]))
                m3.metric("Per jam", fmt_num(r["views_per_hour"]))
                st.caption(f"⏱️ {fmt_dur(r['duration_s'])} · 👍 {fmt_num(r['likes'])} · "
                           f"💬 {fmt_num(r['comments'])} · Engagement {r['engagement']:.1f}%")
                b = badges(r)
                if b:
                    st.markdown(" ".join(f"`{x}`" for x in b))
                b1, b2 = st.columns(2)
                b1.link_button("▶️ Tonton", r["url"], use_container_width=True)
                if b2.button("✂️ Clip", key=f"clip_{r['id']}", use_container_width=True):
                    st.session_state["prefill_url"] = r["url"]
                    st.switch_page("clipper.py")

st.caption("⚠️ Pastikan Anda memiliki izin dari pemilik video sebelum mengunggah ulang klipnya. "
           "Banyak kreator membuka program clipper resmi; cek deskripsi video atau channel mereka.")
