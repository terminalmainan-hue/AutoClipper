"""
AI Auto Clipper
---------------
1. Ambil video (upload / link YouTube)
2. Transkripsi audio (Groq Whisper API atau faster-whisper lokal)
3. AI memilih momen paling menarik + membuat judul, deskripsi, hashtag
4. Video dipotong otomatis: Shorts 9:16 (dengan subtitle) atau video panjang 16:9
"""

import io
import json
import math
import os
import re
import subprocess
import tempfile
import zipfile

import requests
import streamlit as st


# ------------------------------------------------------------------
# Folder kerja per sesi
# ------------------------------------------------------------------
if "workdir" not in st.session_state:
    st.session_state.workdir = tempfile.mkdtemp(prefix="clipper_")
WD = st.session_state.workdir


def secret(name: str) -> str:
    try:
        return st.secrets.get(name, "")
    except Exception:
        return ""


# ------------------------------------------------------------------
# Utilitas FFmpeg
# ------------------------------------------------------------------
def run(cmd, cwd=None) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-2500:])
    return r.stdout


def get_duration(path: str) -> float:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "default=nw=1:nk=1", path])
    return float(out.strip())


def srt_time(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    ms = int(round((s - int(s)) * 1000))
    if ms == 1000:
        s, ms = s + 1, 0
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{ms:03d}"


def mmss(t: float) -> str:
    t = int(t)
    return f"{t // 60:02d}:{t % 60:02d}"


# ------------------------------------------------------------------
# 1. Ambil video
# ------------------------------------------------------------------
def download_youtube(url: str, cookie_path: str | None = None) -> str:
    import yt_dlp

    out = os.path.join(WD, "source.%(ext)s")
    base_opts = {
        "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080]/b",
        "merge_output_format": "mp4",
        "outtmpl": out,
        "quiet": True,
        "noplaylist": True,
        "retries": 5,
        "fragment_retries": 5,
        "http_chunk_size": 10 * 1024 * 1024,
        "js_runtimes": {"node": {}},
    }
    if cookie_path:
        base_opts["cookiefile"] = cookie_path

    errors = []
    for client in ["default", "tv", "web_safari", "mweb", "android"]:
        opts = dict(base_opts)
        if client != "default":
            opts["extractor_args"] = {"youtube": {"player_client": [client]}}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                path = ydl.prepare_filename(info)
                base, _ = os.path.splitext(path)
                return base + ".mp4" if os.path.exists(base + ".mp4") else path
        except Exception as e:
            errors.append(f"[{client}] {e}")
    raise RuntimeError("\n".join(errors))


# ------------------------------------------------------------------
# 2. Transkripsi
# ------------------------------------------------------------------
def extract_audio(video: str) -> str:
    audio = os.path.join(WD, "audio.mp3")
    run(["ffmpeg", "-y", "-i", video, "-vn", "-ac", "1", "-ar", "16000",
         "-b:a", "32k", audio])
    return audio


def transcribe_groq(audio: str, key: str, lang: str | None, progress) -> list[dict]:
    total = get_duration(audio)
    chunk = 1200  # potong per 20 menit agar di bawah batas ukuran file API
    n = max(1, math.ceil(total / chunk))
    segs = []
    for i in range(n):
        offset = i * chunk
        part = os.path.join(WD, f"chunk_{i}.mp3")
        run(["ffmpeg", "-y", "-ss", str(offset), "-t", str(chunk), "-i", audio,
             "-c", "copy", part])
        data = {"model": "whisper-large-v3-turbo", "response_format": "verbose_json"}
        if lang:
            data["language"] = lang
        with open(part, "rb") as f:
            r = requests.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {key}"},
                files={"file": (os.path.basename(part), f, "audio/mpeg")},
                data=data,
                timeout=900,
            )
        if r.status_code != 200:
            raise RuntimeError(f"Groq Whisper error {r.status_code}: {r.text[:800]}")
        for s in r.json().get("segments", []):
            text = s.get("text", "").strip()
            if text:
                segs.append({"start": s["start"] + offset, "end": s["end"] + offset, "text": text})
        progress.progress((i + 1) / n, text=f"Transkripsi bagian {i + 1}/{n}")
    return segs


@st.cache_resource(show_spinner=False)
def load_local_whisper(size: str):
    from faster_whisper import WhisperModel
    return WhisperModel(size, device="cpu", compute_type="int8")


def transcribe_local(audio: str, size: str, lang: str | None, progress) -> list[dict]:
    model = load_local_whisper(size)
    segments, info = model.transcribe(audio, language=lang, vad_filter=True)
    total = info.duration or 1
    segs = []
    for s in segments:
        text = s.text.strip()
        if text:
            segs.append({"start": s.start, "end": s.end, "text": text})
        progress.progress(min(s.end / total, 1.0), text=f"Transkripsi {mmss(s.end)} / {mmss(total)}")
    return segs


# ------------------------------------------------------------------
# 3. AI memilih klip
# ------------------------------------------------------------------
def call_llm(provider: str, key: str, model: str, prompt: str) -> str:
    if provider == "Anthropic Claude":
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
            json={"model": model, "max_tokens": 8000,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=600,
        )
        if r.status_code != 200:
            raise RuntimeError(f"Claude error {r.status_code}: {r.text[:800]}")
        return "".join(b.get("text", "") for b in r.json().get("content", []))

    url = {
        "Google Gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "Groq": "https://api.groq.com/openai/v1/chat/completions",
        "OpenAI": "https://api.openai.com/v1/chat/completions",
    }[provider]
    r = requests.post(
        url,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={"model": model, "temperature": 0.5,
              "messages": [{"role": "user", "content": prompt}]},
        timeout=600,
    )
    if r.status_code != 200:
        raise RuntimeError(f"{provider} error {r.status_code}: {r.text[:800]}")
    return r.json()["choices"][0]["message"]["content"]


def build_prompt(segs, mode, n, min_len, max_len, title_lang, context) -> str:
    lines = "\n".join(f"[{s['start']:.1f}-{s['end']:.1f}] {s['text']}" for s in segs)
    if mode == "Shorts":
        kind = "YouTube Shorts / TikTok / Instagram Reels (vertical, short attention span)"
        style = ("The first 3 seconds MUST be a strong hook (a bold claim, a question, "
                 "a surprising statement, or emotional peak). Titles should be punchy.")
    else:
        kind = "long-form YouTube videos (horizontal, viewers want a complete topic)"
        style = ("Each clip should cover one complete topic, story, or discussion with "
                 "a clear beginning and conclusion. Titles should be SEO-friendly and curiosity-driven.")
    extra = f"\nAdditional context from the creator: {context}\n" if context else ""

    return f"""You are a world-class viral video editor and YouTube strategist.
Below is a timestamped transcript of a video. Each line is: [start-end seconds] text.

TRANSCRIPT:
{lines}
{extra}
TASK: Select the {n} most engaging, self-contained moments to publish as {kind}.

RULES:
- Each clip MUST be between {min_len} and {max_len} seconds long.
- Use the transcript timestamps. Start at the beginning of a sentence and end after a sentence is finished (punchline, answer, conclusion). Never cut mid-sentence.
- The clip must make sense on its own without the rest of the video.
- Clips must NOT overlap.
- Prefer: strong emotion, surprising facts, controversy, humor, valuable tips, storytelling, quotable lines.
- {style}
- Give each clip a viral potential score from 1 to 100.
- Write in {title_lang}: a catchy title (max 80 characters, honest, no misleading clickbait), a short description (1-2 sentences), and a short reason why this moment is engaging.
- Give 3-6 relevant hashtags.

Return ONLY valid JSON (no markdown, no explanation), sorted by score from highest:
{{"clips": [{{"start": 12.3, "end": 48.7, "score": 92, "title": "...", "description": "...", "hashtags": ["#tag1", "#tag2"], "reason": "..."}}]}}"""


def parse_clips(text: str, total: float, min_len: float, max_len: float) -> list[dict]:
    text = re.sub(r"```(?:json)?", "", text)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("AI tidak mengembalikan JSON yang valid:\n" + text[:1000])
    data = json.loads(m.group(0))
    clips = data.get("clips", data if isinstance(data, list) else [])

    cleaned = []
    for c in clips:
        try:
            start = max(0.0, float(c["start"]))
            end = min(total, float(c["end"]))
        except (KeyError, TypeError, ValueError):
            continue
        if end - start < max(3, min_len * 0.5):
            continue
        if end - start > max_len * 1.3:
            end = start + max_len
        c.update(start=start, end=end, score=int(c.get("score", 0) or 0))
        cleaned.append(c)

    # buang klip yang tumpang tindih, prioritaskan skor tinggi
    cleaned.sort(key=lambda c: c["score"], reverse=True)
    final = []
    for c in cleaned:
        if all(c["end"] <= f["start"] or c["start"] >= f["end"] for f in final):
            final.append(c)
    return final


# ------------------------------------------------------------------
# 4. Render klip
# ------------------------------------------------------------------
def write_srt(segs, start, end, path, words_per_line):
    """Subtitle relatif terhadap klip, dipecah per beberapa kata (gaya Shorts)."""
    idx, lines = 1, []
    for s in segs:
        if s["end"] <= start or s["start"] >= end:
            continue
        words = s["text"].split()
        if not words:
            continue
        seg_start, seg_end = max(s["start"], start), min(s["end"], end)
        chunks = [words[i:i + words_per_line] for i in range(0, len(words), words_per_line)]
        step = (s["end"] - s["start"]) / len(chunks)
        for j, ch in enumerate(chunks):
            a = s["start"] + j * step
            b = a + step
            a, b = max(a, seg_start), min(b, seg_end)
            if b - a < 0.05:
                continue
            lines.append(f"{idx}\n{srt_time(a - start)} --> {srt_time(b - start)}\n{' '.join(ch)}\n")
            idx += 1
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return idx > 1


def render_clip(src, clip, i, mode, crop_style, subtitles, segs) -> str:
    out_name = f"clip_{i:02d}.mp4"
    out = os.path.join(WD, out_name)
    start, end = clip["start"], clip["end"]

    if mode == "Shorts":
        if crop_style == "Crop tengah (penuh)":
            chain = "[0:v]crop='min(iw,ih*9/16)':ih,scale=1080:1920,setsar=1"
        else:  # latar blur, video utuh di tengah
            chain = ("[0:v]split=2[a][b];"
                     "[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:5[bg];"
                     "[b]scale=1080:-2[fg];"
                     "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1")
        style = ("FontName=DejaVu Sans,FontSize=13,Bold=1,PrimaryColour=&H00FFFFFF,"
                 "OutlineColour=&H00000000,BorderStyle=1,Outline=3,Shadow=0,"
                 "Alignment=2,MarginV=70")
        words = 4
    else:
        chain = "[0:v]setsar=1"
        style = ("FontName=DejaVu Sans,FontSize=16,PrimaryColour=&H00FFFFFF,"
                 "OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=0,"
                 "Alignment=2,MarginV=25")
        words = 10

    if subtitles:
        srt_name = f"subs_{i:02d}.srt"
        if write_srt(segs, start, end, os.path.join(WD, srt_name), words):
            chain += f",subtitles={srt_name}:force_style='{style}'"
    chain += "[v]"

    cmd = ["ffmpeg", "-y", "-ss", f"{start:.2f}", "-i", src, "-t", f"{end - start:.2f}",
           "-filter_complex", chain, "-map", "[v]", "-map", "0:a?",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
           "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", out_name]
    run(cmd, cwd=WD)
    return out


# ------------------------------------------------------------------
# UI — Sidebar (pengaturan)
# ------------------------------------------------------------------
st.sidebar.header("⚙️ Pengaturan")

st.sidebar.subheader("Transkripsi")
stt_engine = st.sidebar.radio(
    "Mesin transkripsi",
    ["Groq Whisper (cepat, gratis, butuh API key)", "Lokal faster-whisper (tanpa API, lambat)"],
)
whisper_size = "base"
if stt_engine.startswith("Lokal"):
    whisper_size = st.sidebar.selectbox("Ukuran model", ["tiny", "base", "small"], index=1,
                                        help="Model besar lebih akurat tapi lebih lambat & berat.")
lang_label = st.sidebar.selectbox("Bahasa video", ["Otomatis", "Indonesia", "Inggris"])
lang = {"Otomatis": None, "Indonesia": "id", "Inggris": "en"}[lang_label]

st.sidebar.subheader("AI pemilih klip")
DEFAULT_MODELS = {
    "Google Gemini": "gemini-3.5-flash-lite",
    "Groq": "llama-3.3-70b-versatile",
    "Anthropic Claude": "claude-haiku-5-5",
    "OpenAI": "gpt-4o-mini",
}
SECRET_NAMES = {
    "Google Gemini": "GEMINI_API_KEY",
    "Groq": "GROQ_API_KEY",
    "Anthropic Claude": "ANTHROPIC_API_KEY",
    "OpenAI": "OPENAI_API_KEY",
}
provider = st.sidebar.selectbox("Penyedia AI", list(DEFAULT_MODELS.keys()))
model = st.sidebar.text_input("Nama model", DEFAULT_MODELS[provider],
                              help="Bisa diganti jika ada model yang lebih baru.")

st.sidebar.subheader("API key")


def api_key_field(label: str, secret_name: str, help_text: str = "") -> str:
    """Key dari Secrets TIDAK pernah dikirim ke browser.
    Kolom input hanya muncul jika key belum diisi di Secrets."""
    stored = secret(secret_name)
    if stored:
        st.sidebar.success(f"{label}: tersimpan aman di Secrets ✅")
        return stored
    return st.sidebar.text_input(label, value="", type="password", help=help_text,
                                 placeholder="Tempel API key Anda")


groq_key = api_key_field("Groq API key", "GROQ_API_KEY", "Gratis di console.groq.com")
llm_key = groq_key
if provider != "Groq":
    llm_key = api_key_field(f"{provider} API key", SECRET_NAMES[provider])

# ------------------------------------------------------------------
# UI — Halaman utama
# ------------------------------------------------------------------
st.title("🎬 AI Auto Clipper")
st.caption("Upload video panjang → AI mencari momen paling menarik → klip siap upload lengkap dengan judul.")

# --- Sumber video ---
# Video yang dikirim dari halaman "Cari Video Viral"
if "prefill_url" in st.session_state:
    st.session_state["source"] = "Link YouTube"
    st.session_state["yt_url"] = st.session_state.pop("prefill_url")
    st.success("Video dari pencarian viral sudah dimasukkan. Klik **📥 Ambil video** untuk melanjutkan.")

source = st.radio("Sumber video", ["Upload file", "Link YouTube"], horizontal=True, key="source")
src_path = None

if source == "Upload file":
    up = st.file_uploader("Pilih video", type=["mp4", "mov", "mkv", "webm", "avi"])
    if up:
        src_path = os.path.join(WD, "upload_" + re.sub(r"[^\w.\-]", "_", up.name))
        if not os.path.exists(src_path) or os.path.getsize(src_path) != up.size:
            with open(src_path, "wb") as f:
                f.write(up.getbuffer())
else:
    url = st.text_input("Tempel link YouTube", key="yt_url")
    with st.expander("Opsional: cookies.txt (jika YouTube menolak / error 403)"):
        st.caption("Ekspor cookies YouTube dengan ekstensi 'Get cookies.txt LOCALLY'. "
                   "Sebaiknya pakai akun Google cadangan.")
        cookie_file = st.file_uploader("Upload cookies.txt", type=["txt"], key="cookies")
    if url and st.button("📥 Ambil video"):
        cookie_path = None
        if cookie_file:
            cookie_path = os.path.join(WD, "cookies.txt")
            with open(cookie_path, "wb") as f:
                f.write(cookie_file.getbuffer())
        with st.spinner("Mengunduh video..."):
            try:
                st.session_state.yt_path = download_youtube(url, cookie_path)
            except Exception as e:
                st.error("Gagal mengunduh dari YouTube. Coba upload cookies.txt, "
                         "atau unduh videonya dulu lalu pakai opsi 'Upload file'.")
                with st.expander("Detail error"):
                    st.code(str(e)[-3000:])
    src_path = st.session_state.get("yt_path")

if not src_path:
    st.info("Pilih atau ambil video terlebih dahulu.")
    st.stop()

with st.expander("👀 Pratinjau video sumber", expanded=False):
    st.video(src_path)

# --- Opsi klip ---
st.subheader("Jenis hasil")
c1, c2, c3 = st.columns(3)
mode_label = c1.radio("Format", ["Shorts / Reels / TikTok (9:16)", "Video panjang YouTube (16:9)"])
mode = "Shorts" if mode_label.startswith("Shorts") else "Long"
n_clips = c2.slider("Jumlah klip", 1, 15, 5)

if mode == "Shorts":
    min_len, max_len = c3.slider("Durasi per klip (detik)", 10, 180, (25, 60))
    crop_style = c1.selectbox("Gaya vertikal", ["Latar blur (video utuh)", "Crop tengah (penuh)"])
else:
    min_m, max_m = c3.slider("Durasi per klip (menit)", 1, 30, (3, 10))
    min_len, max_len = min_m * 60, max_m * 60
    crop_style = None

c4, c5 = st.columns(2)
subtitles = c4.checkbox("Tambahkan subtitle otomatis", value=(mode == "Shorts"))
title_lang = c5.selectbox("Bahasa judul", ["Indonesian", "English"])
context = st.text_input("Konteks tambahan (opsional)",
                        placeholder="mis. podcast bisnis, target penonton anak muda, fokus ke tips keuangan")

# --- Jalankan ---
if st.button("🚀 Jalankan AI Clipper", type="primary", use_container_width=True):
    if not groq_key and stt_engine.startswith("Groq"):
        st.error("Isi Groq API key di sidebar (gratis di console.groq.com), atau pilih transkripsi lokal.")
        st.stop()
    if not llm_key:
        st.error(f"Isi API key untuk {provider} di sidebar.")
        st.stop()

    try:
        total = get_duration(src_path)
        key = f"{src_path}:{os.path.getsize(src_path)}:{stt_engine}:{whisper_size}:{lang}"

        # 1) Transkripsi (disimpan agar tidak diulang)
        if st.session_state.get("transcript_key") != key:
            with st.status("📝 Mentranskripsi audio...", expanded=True) as status:
                audio = extract_audio(src_path)
                prog = st.progress(0.0)
                if stt_engine.startswith("Groq"):
                    segs = transcribe_groq(audio, groq_key, lang, prog)
                else:
                    segs = transcribe_local(audio, whisper_size, lang, prog)
                if not segs:
                    raise RuntimeError("Tidak ada ucapan yang terdeteksi di video ini.")
                st.session_state.transcript = segs
                st.session_state.transcript_key = key
                status.update(label=f"📝 Transkripsi selesai ({len(segs)} kalimat)", state="complete")
        segs = st.session_state.transcript

        # 2) AI memilih momen
        with st.status("🧠 AI mencari momen paling menarik...", expanded=False) as status:
            prompt = build_prompt(segs, mode, n_clips, min_len, max_len, title_lang, context)
            raw = call_llm(provider, llm_key, model, prompt)
            clips = parse_clips(raw, total, min_len, max_len)[:n_clips]
            if not clips:
                raise RuntimeError("AI tidak menemukan klip yang valid. Coba ubah durasi atau model.")
            status.update(label=f"🧠 {len(clips)} momen terpilih", state="complete")

        # 3) Render
        with st.status("✂️ Memotong & merender klip...", expanded=True) as status:
            prog = st.progress(0.0)
            for i, c in enumerate(clips, 1):
                prog.progress((i - 1) / len(clips), text=f"Render klip {i}/{len(clips)}: {c.get('title', '')}")
                c["file"] = render_clip(src_path, c, i, mode, crop_style, subtitles, segs)
            prog.progress(1.0, text="Selesai")
            status.update(label="✂️ Semua klip selesai dirender", state="complete")

        st.session_state.results = {"mode": mode, "clips": clips}
    except Exception as e:
        st.error(f"Terjadi kesalahan: {e}")

# ------------------------------------------------------------------
# Hasil
# ------------------------------------------------------------------
res = st.session_state.get("results")
if res:
    st.divider()
    st.header("✅ Hasil klip")

    # ZIP semua klip + metadata
    zbuf = io.BytesIO()
    meta = []
    with zipfile.ZipFile(zbuf, "w") as z:
        for i, c in enumerate(res["clips"], 1):
            if os.path.exists(c["file"]):
                z.write(c["file"], os.path.basename(c["file"]))
            meta.append({k: c.get(k) for k in
                         ["title", "description", "hashtags", "score", "start", "end", "reason"]}
                        | {"file": os.path.basename(c["file"])})
        z.writestr("judul_dan_deskripsi.json", json.dumps(meta, ensure_ascii=False, indent=2))
        txt = "\n\n".join(
            f"{os.path.basename(c['file'])}\nJudul: {c.get('title')}\n"
            f"Deskripsi: {c.get('description')}\nHashtag: {' '.join(c.get('hashtags', []))}"
            for c in res["clips"])
        z.writestr("judul_dan_deskripsi.txt", txt)
    st.download_button("📦 Unduh semua klip (ZIP)", zbuf.getvalue(),
                       file_name="ai_clips.zip", mime="application/zip")

    for i, c in enumerate(res["clips"], 1):
        st.markdown(f"### #{i} · Skor {c.get('score', '-')}/100")
        if res["mode"] == "Shorts":
            col_v, col_t = st.columns([1, 2])
        else:
            col_v, col_t = st.columns([3, 2])
        with col_v:
            st.video(c["file"])
        with col_t:
            st.caption("Judul (klik ikon untuk salin)")
            st.code(c.get("title", ""), language=None)
            st.caption("Deskripsi + hashtag")
            st.code(f"{c.get('description', '')}\n\n{' '.join(c.get('hashtags', []))}", language=None)
            st.markdown(f"⏱️ **{mmss(c['start'])} – {mmss(c['end'])}** "
                        f"({int(c['end'] - c['start'])} detik)")
            st.markdown(f"💡 _{c.get('reason', '')}_")
            with open(c["file"], "rb") as f:
                st.download_button("⬇️ Unduh klip ini", f, file_name=os.path.basename(c["file"]),
                                   mime="video/mp4", key=f"dl_{i}")
        st.divider()

if st.session_state.get("transcript"):
    with st.expander("📄 Lihat transkrip lengkap"):
        st.text("\n".join(f"[{mmss(s['start'])}] {s['text']}" for s in st.session_state.transcript))
