import os
import re

import pandas as pd
import streamlit as st

import engine as E
from common import key_input, secret, workdir

WD = workdir()

# ----------------------------------------------------------------------
# Sidebar: API key + pengaturan lanjutan
# ----------------------------------------------------------------------
st.sidebar.header("🔑 API key")
st.sidebar.caption("Cukup **1 key Groq gratis** untuk semua langkah → [console.groq.com/keys](https://console.groq.com/keys)")
groq_key = key_input("Groq API key", "GROQ_API_KEY")

with st.sidebar.expander("⚙️ Pengaturan lanjutan"):
    stt = st.radio("Transkripsi", ["Groq Whisper (cepat)", "Lokal faster-whisper (tanpa key, lambat)"])
    whisper_size = st.selectbox("Model lokal", ["tiny", "base", "small"], index=1) \
        if stt.startswith("Lokal") else "base"
    provider = st.selectbox("AI pemilih momen & penerjemah", list(E.PROVIDERS.keys()),
                            help="Gemini/Claude menghasilkan terjemahan paling natural dan kuat untuk video > 1 jam.")
    custom_model = st.text_input("Nama model khusus (opsional)",
                                 help="Kosongkan untuk memakai model terbaik yang tersedia otomatis.")
    llm_key = groq_key
    if not provider.startswith("Groq"):
        llm_key = key_input(f"{provider.split(' (')[0]} API key", E.PROVIDERS[provider]["secret"], where=st)
    max_h = st.selectbox("Kualitas unduhan", [1080, 720], format_func=lambda h: f"{h}p",
                         help="720p lebih cepat diunduh & dirender.")

# ----------------------------------------------------------------------
# Halaman utama
# ----------------------------------------------------------------------
st.title("🎬 AI Auto Clipper Pro")
st.caption("Tempel link → klik satu tombol → dapat klip vertikal + subtitle animasi + hook + caption siap posting. "
           "Video luar negeri bisa langsung diberi **subtitle Indonesia**.")

st.session_state.setdefault("src_tab", "🔗 Link video")
st.session_state.setdefault("sub_mode", E.SUB_MODES[0])
if "prefill_url" in st.session_state:
    st.session_state["url"] = st.session_state.pop("prefill_url")
    st.session_state["src_tab"] = "🔗 Link video"
    if st.session_state.pop("prefill_foreign", False):
        st.session_state["sub_mode"] = E.SUB_MODES[1]
        st.success("Video luar negeri dimasukkan, **subtitle terjemahan Indonesia** sudah diaktifkan. "
                   "Klik **Buat Klip**.")
    else:
        st.success("Video dari **Cari Video Viral** sudah dimasukkan. Klik **Buat Klip**.")

st.subheader("1 · Sumber video")
src_tab = st.segmented_control("Sumber", ["🔗 Link video", "📁 Upload file"], key="src_tab",
                               label_visibility="collapsed")
url, upload, cookie_file = "", None, None
if src_tab == "📁 Upload file":
    upload = st.file_uploader("Pilih video", type=["mp4", "mov", "mkv", "webm", "avi", "m4v"])
else:
    url = st.text_input("Link YouTube / TikTok / Instagram / Facebook / Twitch", key="url",
                        placeholder="https://www.youtube.com/watch?v=...")
    with st.expander("YouTube menolak (error 403 / 'Sign in to confirm')? Upload cookies.txt"):
        st.caption("Ekspor cookies YouTube dengan ekstensi browser **Get cookies.txt LOCALLY** "
                   "(pakai akun Google cadangan), lalu upload di sini. "
                   "Atau unduh videonya sendiri lalu pakai **Upload file**.")
        cookie_file = st.file_uploader("cookies.txt", type=["txt"], key="cookies")

st.subheader("2 · Format & bahasa")
c1, c2, c3 = st.columns(3)
fmt = c1.radio("Platform", ["📱 Shorts / TikTok / Reels (9:16)", "🖥️ YouTube panjang (16:9)"])
mode = "Shorts" if fmt.startswith("📱") else "Long"
n_clips = c2.slider("Jumlah klip", 1, 15, 6)
if mode == "Shorts":
    preset = c3.radio("Durasi per klip", ["Cepat 15–30 dtk", "Standar 30–60 dtk ⭐", "Panjang 60–90 dtk"],
                      index=1, help="30–60 detik paling seimbang untuk retensi. "
                                    "TikTok Creator Rewards butuh video > 1 menit.")
    min_len, max_len = {"Cepat": (15, 30), "Standar": (30, 60), "Panjang": (61, 90)}[preset.split()[0]]
else:
    a, b = c3.slider("Durasi per klip (menit)", 1, 30, (4, 10))
    min_len, max_len = a * 60, b * 60

t1, t2, t3 = st.columns(3)
sub_mode = t1.selectbox("🌐 Subtitle", E.SUB_MODES, key="sub_mode",
                        help="Untuk video bahasa asing: pilih Terjemahan Indonesia atau Dua bahasa.")
translating = sub_mode != E.SUB_MODES[0]
tone = t2.selectbox("Gaya bahasa terjemahan", list(E.TONES.keys()), disabled=not translating)
review = t3.toggle("Tinjau & edit terjemahan sebelum render", value=True, disabled=not translating)

with st.expander("🎨 Gaya klip (opsional)"):
    s1, s2, s3 = st.columns(3)
    framing = s1.selectbox("Bingkai vertikal", ["Otomatis (ikuti wajah)", "Ikuti wajah", "Crop tengah", "Latar blur"],
                           help="Otomatis: ikuti wajah pembicara; jika tidak ada wajah, pakai latar blur.")
    captions = s2.toggle("Subtitle animasi", value=True)
    show_hook = s2.toggle("Teks hook 3 detik pertama", value=(mode == "Shorts"))
    upper = s3.toggle("HURUF BESAR", value=(mode == "Shorts"))
    color = s3.selectbox("Warna sorotan", list(E.HIGHLIGHT.keys()))
    l1, l2 = st.columns(2)
    langs = {"Otomatis": None, "Indonesia": "id", "Inggris": "en", "Spanyol": "es", "Jepang": "ja",
             "Korea": "ko", "Arab": "ar", "Hindi": "hi", "Portugis": "pt"}
    lang = langs[l1.selectbox("Bahasa video", list(langs.keys()))]
    lang_out = l2.selectbox("Bahasa judul & caption", ["Indonesian", "English"])
    niche = st.text_input("Niche / target penonton", placeholder="mis. bisnis & keuangan, anak muda 18–30")
    context = st.text_input("Catatan untuk AI", placeholder="mis. fokus ke momen lucu / kontroversial")

if translating and lang == "id":
    st.warning("Bahasa video diset **Indonesia**, jadi subtitle terjemahan tidak diperlukan.")

st.subheader("3 · Buat klip")
go = st.button("🚀 Buat Klip Sekarang", type="primary", width="stretch")


def stage(label):
    return st.status(label, expanded=False)


def do_render(p):
    with stage(f"✂️ Merender {len(p['clips'])} klip...") as s:
        bar = st.progress(0.0)
        for f in os.listdir(WD):
            if re.match(r"\d\d_.*\.(mp4|jpg)$", f) or f.endswith(".ass"):
                os.remove(os.path.join(WD, f))
        done = E.render_all(p["src"], p["clips"], WD, p["mode"], framing, captions, upper, color,
                            show_hook, st.session_state.words, on_progress=lambda x: bar.progress(x),
                            sub_mode=p["sub_mode"])
        s.update(label=f"✂️ {len(done)} klip selesai", state="complete")
    done.sort(key=lambda c: c["score"], reverse=True)
    st.session_state.results = {"mode": p["mode"], "clips": done, "credit": p["credit"]}
    st.session_state.pop("pending", None)
    st.balloons()


if go:
    st.session_state.pop("pending", None)
    st.session_state.pop("results", None)
    if stt.startswith("Groq") and not groq_key:
        st.error("Masukkan **Groq API key** di sidebar kiri (gratis, 1 menit daftar).")
        st.stop()
    if not llm_key:
        st.error("Masukkan API key untuk AI di **Pengaturan lanjutan**.")
        st.stop()
    if not url and not upload:
        st.error("Tempel link video atau upload file dulu.")
        st.stop()
    try:
        # --- 1. Ambil video ---------------------------------------------------
        if upload:
            src = os.path.join(WD, "upload_" + re.sub(r"[^\w.\-]", "_", upload.name))
            if not os.path.exists(src) or os.path.getsize(src) != upload.size:
                with open(src, "wb") as f:
                    f.write(upload.getbuffer())
            src_id, credit = f"up:{upload.name}:{upload.size}", ""
        else:
            src_id, credit = f"url:{url.strip()}:{max_h}", url.strip()
            if st.session_state.get("src_id") != src_id or not os.path.exists(st.session_state.get("src", "")):
                with stage("📥 Mengunduh video...") as s:
                    for f in os.listdir(WD):
                        if f.startswith("source."):
                            os.remove(os.path.join(WD, f))
                    bar = st.progress(0.0)
                    cookie_path = None
                    if cookie_file:
                        cookie_path = os.path.join(WD, "cookies.txt")
                        with open(cookie_path, "wb") as f:
                            f.write(cookie_file.getbuffer())
                    try:
                        st.session_state.src = E.download(url.strip(), WD, cookie_path, max_h,
                                                          on_progress=lambda p: bar.progress(p))
                    except Exception as e:
                        s.update(label="Gagal mengunduh", state="error")
                        st.error("Video tidak bisa diunduh. Biasanya YouTube memblokir server cloud. "
                                 "Solusi: upload **cookies.txt** (lihat di atas) atau unduh videonya "
                                 "sendiri lalu pakai **Upload file**.")
                        with st.expander("Detail teknis"):
                            st.code(str(e)[-2500:])
                        st.stop()
                    st.session_state.src_id = src_id
                    s.update(label="📥 Video siap", state="complete")
            src = st.session_state.src

        meta = E.probe(src)
        if meta["duration"] < 20:
            st.error("Video terlalu pendek untuk dipotong.")
            st.stop()
        if not meta["has_audio"]:
            st.error("Video ini tidak punya suara, AI tidak bisa mencari momen tanpa ucapan.")
            st.stop()

        # --- 2. Transkripsi (disimpan, tidak diulang) ------------------------
        tkey = f"{src_id}:{stt}:{whisper_size}:{lang}"
        if st.session_state.get("tkey") != tkey:
            with stage(f"📝 Mentranskripsi {E.mmss(meta['duration'])} audio...") as s:
                bar = st.progress(0.0)
                audio = E.extract_audio(src, WD)
                cb = lambda p: bar.progress(p)
                if stt.startswith("Groq"):
                    segs, words = E.transcribe_groq(audio, groq_key, lang, WD, cb)
                else:
                    segs, words = E.transcribe_local(audio, whisper_size, lang, cb)
                if not segs:
                    raise RuntimeError("Tidak ada ucapan yang terdeteksi di video ini.")
                st.session_state.update(tkey=tkey, segs=segs, words=words)
                s.update(label=f"📝 Transkripsi selesai · {len(words)} kata", state="complete")
        segs, words = st.session_state.segs, st.session_state.words

        # --- 3. AI memilih momen ---------------------------------------------
        with stage("🧠 AI mencari momen paling viral...") as s:
            bar = st.progress(0.0)
            clips = E.pick_clips(segs, words, meta["duration"], provider, llm_key, mode, n_clips,
                                 min_len, max_len, lang_out, context, niche, custom_model,
                                 on_progress=lambda p: bar.progress(p))
            if not clips:
                raise RuntimeError("AI tidak menemukan momen yang cocok. Coba ubah durasi klip.")
            s.update(label=f"🧠 {len(clips)} momen terpilih", state="complete")

        # --- 4. Terjemahan Indonesia (opsional) ------------------------------
        if translating:
            with stage("🌐 Menerjemahkan subtitle ke Bahasa Indonesia...") as s:
                bar = st.progress(0.0)
                clips = E.translate_clips(clips, words, mode, provider, llm_key, tone, custom_model,
                                          context or niche, on_progress=lambda p: bar.progress(p))
                s.update(label="🌐 Terjemahan selesai", state="complete")

        pending = {"src": src, "mode": mode, "clips": clips, "credit": credit, "sub_mode": sub_mode}
        if translating and review:
            st.session_state.pending = pending  # tampilkan editor di bawah
        else:
            do_render(pending)
    except Exception as e:
        st.error(f"Terjadi kesalahan: {e}")

# ----------------------------------------------------------------------
# Tinjau & edit terjemahan
# ----------------------------------------------------------------------
pend = st.session_state.get("pending")
if pend:
    st.divider()
    st.header("📝 Tinjau terjemahan")
    st.caption("Edit langsung di kolom **Indonesia** atau **Hook** jika ada yang kurang pas, lalu klik **Render**. "
               "Kolom asli hanya untuk perbandingan.")
    edited = []
    for i, c in enumerate(pend["clips"]):
        with st.expander(f"#{i + 1} · Skor {c['score']} · {c.get('title', '')} "
                         f"({E.mmss(c['start'])}–{E.mmss(c['end'])})", expanded=(i == 0)):
            hook = st.text_input("Hook (teks 3 detik pertama)", c.get("hook", ""), key=f"hk_{i}")
            df = pd.DataFrame([{"Waktu": E.mmss(u["start"]), "Asli": u["src"], "Indonesia": u["id"]}
                               for u in c.get("subs", [])])
            out = st.data_editor(df, key=f"ed_{i}", hide_index=True, width="stretch",
                                 disabled=["Waktu", "Asli"], num_rows="fixed",
                                 column_config={"Waktu": st.column_config.TextColumn(width="small"),
                                                "Asli": st.column_config.TextColumn(width="large"),
                                                "Indonesia": st.column_config.TextColumn(width="large")})
            keep = st.checkbox("Render klip ini", value=True, key=f"keep_{i}")
            if keep:
                subs = [{**u, "id": str(out.iloc[k]["Indonesia"] or u["src"])}
                        for k, u in enumerate(c.get("subs", []))]
                edited.append({**c, "hook": hook, "subs": subs})
    b1, b2 = st.columns([3, 1])
    if b1.button(f"🎬 Render {len(edited)} klip", type="primary", width="stretch",
                 disabled=not edited):
        try:
            do_render({**pend, "clips": edited})
        except Exception as e:
            st.error(f"Terjadi kesalahan saat render: {e}")
    if b2.button("Batal", width="stretch"):
        st.session_state.pop("pending", None)
        st.rerun()

# ----------------------------------------------------------------------
# Hasil
# ----------------------------------------------------------------------
res = st.session_state.get("results")
if res and all(os.path.exists(c["file"]) for c in res["clips"]):
    st.divider()
    h1, h2 = st.columns([3, 2])
    h1.header(f"✅ {len(res['clips'])} klip siap posting")
    h2.download_button("📦 Unduh semua (video + cover + caption + subtitle)",
                       E.build_zip(res["clips"], res["credit"]),
                       file_name="klip_siap_posting.zip", mime="application/zip",
                       type="primary", width="stretch")
    st.caption("Urutan dari skor viral tertinggi. Posting yang skornya paling tinggi lebih dulu, "
               "lalu lihat mana yang ditonton paling lama.")

    for i, c in enumerate(res["clips"], 1):
        with st.container(border=True):
            cols = st.columns([1, 2]) if res["mode"] == "Shorts" else st.columns([3, 2])
            with cols[0]:
                st.video(c["file"])
            with cols[1]:
                sc = c["score"]
                badge = "🔥" if sc >= 80 else "👍" if sc >= 65 else "🙂"
                st.markdown(f"### {badge} Skor {sc}/100 · {c.get('title', '')}")
                st.markdown(f"**Hook:** {c.get('hook', '-')}  \n"
                            f"⏱️ {E.mmss(c['start'])}–{E.mmss(c['end'])} ({int(c['end'] - c['start'])} dtk) · "
                            f"bingkai: {c.get('framing', '-')}  \n💡 _{c.get('reason', '')}_")
                texts = E.post_texts(c)
                tabs = st.tabs(list(texts.keys()))
                for tab, (k, v) in zip(tabs, texts.items()):
                    with tab:
                        st.code(v, language=None, wrap_lines=True)
                with open(c["file"], "rb") as f:
                    st.download_button("⬇️ Unduh klip", f, file_name=os.path.basename(c["file"]),
                                       mime="video/mp4", key=f"dl_{i}")

    if res.get("credit"):
        st.info(f"Cantumkan sumber saat posting: {res['credit']} "
                "(untuk konten terjemahan, tulis juga nama kreator aslinya).")

if st.session_state.get("segs"):
    with st.expander("📄 Transkrip lengkap"):
        st.text("\n".join(f"[{E.mmss(s['start'])}] {s['text']}" for s in st.session_state.segs))

if not secret("GROQ_API_KEY") and not groq_key:
    st.sidebar.info("Tips: simpan key di **Settings → Secrets** Streamlit Cloud supaya tidak perlu "
                    "mengetik ulang.")
