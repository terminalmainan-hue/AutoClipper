import os
import subprocess
import tempfile

import streamlit as st

st.set_page_config(page_title="Video Clipper", page_icon="✂️")
st.title("✂️ Video Clipper")
st.caption("Potong video jadi klip pendek, lalu unduh hasilnya.")

workdir = tempfile.mkdtemp()


def to_seconds(t: str) -> float:
    """Ubah 'mm:ss' atau 'hh:mm:ss' atau '75' menjadi detik."""
    parts = [float(p) for p in t.strip().split(":")]
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


def download_youtube(url: str, cookie_path: str | None = None) -> str:
    """Unduh video YouTube. Mencoba beberapa 'player client' bila kena 403."""
    import yt_dlp

    out = os.path.join(workdir, "source.%(ext)s")
    base_opts = {
        # Pilih video+audio mp4 terbaik s/d 720p; fallback ke format apa saja
        "format": "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720]/b",
        "merge_output_format": "mp4",
        "outtmpl": out,
        "quiet": True,
        "noplaylist": True,
        "retries": 5,
        "fragment_retries": 5,
        "http_chunk_size": 10 * 1024 * 1024,  # unduh per potongan 10 MB, mengurangi 403
        "js_runtimes": {"node": {}},  # pakai Node.js (dari packages.txt) untuk tantangan JS YouTube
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


def cut_clip(src: str, start: float, end: float, vertical: bool) -> str:
    dst = os.path.join(workdir, "clip.mp4")
    cmd = ["ffmpeg", "-y", "-ss", str(start), "-i", src, "-t", str(end - start)]
    if vertical:
        # Crop tengah ke rasio 9:16 (untuk Shorts / Reels / TikTok)
        cmd += ["-vf", "crop=ih*9/16:ih,scale=1080:1920"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", dst]
    subprocess.run(cmd, check=True, capture_output=True)
    return dst


source = st.radio("Sumber video", ["Upload file", "Link YouTube"], horizontal=True)

src_path = None
if source == "Upload file":
    up = st.file_uploader("Pilih video", type=["mp4", "mov", "mkv", "webm"])
    if up:
        src_path = os.path.join(workdir, up.name)
        with open(src_path, "wb") as f:
            f.write(up.read())
else:
    url = st.text_input("Tempel link YouTube")
    with st.expander("Opsional: cookies.txt (jika tetap gagal 403)"):
        st.caption(
            "Ekspor cookies YouTube dari browser dengan ekstensi 'Get cookies.txt LOCALLY'. "
            "Sebaiknya pakai akun Google cadangan, bukan akun utama."
        )
        cookie_file = st.file_uploader("Upload cookies.txt", type=["txt"], key="cookies")
    if url and st.button("Ambil video"):
        cookie_path = None
        if cookie_file:
            cookie_path = os.path.join(workdir, "cookies.txt")
            with open(cookie_path, "wb") as f:
                f.write(cookie_file.read())
        with st.spinner("Mengunduh video (bisa beberapa kali mencoba)..."):
            try:
                st.session_state["yt_path"] = download_youtube(url, cookie_path)
            except Exception as e:
                st.error("Gagal mengunduh dari YouTube. Server cloud sering diblokir YouTube.")
                st.info("Solusi: upload cookies.txt di atas, atau unduh videonya dulu lalu pakai opsi 'Upload file'.")
                with st.expander("Detail error"):
                    st.code(str(e)[-3000:])
    src_path = st.session_state.get("yt_path")

if src_path:
    st.video(src_path)

    c1, c2 = st.columns(2)
    start_txt = c1.text_input("Mulai (mm:ss)", "00:00")
    end_txt = c2.text_input("Selesai (mm:ss)", "00:30")
    vertical = st.checkbox("Format vertikal 9:16 (Shorts/Reels/TikTok)")

    if st.button("✂️ Potong klip", type="primary"):
        try:
            start, end = to_seconds(start_txt), to_seconds(end_txt)
            if end <= start:
                st.error("Waktu selesai harus lebih besar dari waktu mulai.")
            else:
                with st.spinner("Memotong video..."):
                    clip = cut_clip(src_path, start, end, vertical)
                st.success("Klip selesai!")
                st.video(clip)
                with open(clip, "rb") as f:
                    st.download_button("⬇️ Unduh klip", f, file_name="clip.mp4", mime="video/mp4")
        except ValueError:
            st.error("Format waktu salah. Contoh: 01:15 atau 00:01:15")
        except subprocess.CalledProcessError as e:
            st.error("FFmpeg gagal memproses video.")
            st.code(e.stderr.decode(errors="ignore")[-1500:])
