# 🎬 AI Auto Clipper Pro

Ubah 1 video panjang menjadi banyak klip Shorts / TikTok / Reels **siap posting** dengan satu klik.

## Fitur
- **Satu tombol**: tempel link (YouTube, TikTok, IG, FB, Twitch) atau upload → klik **Buat Klip**.
- **Cukup 1 API key gratis (Groq)** untuk transkripsi dan AI.
- **Kamera ikuti wajah**: crop 9:16 otomatis mengikuti pembicara, pindah posisi saat pembicara berganti.
  Jika tidak ada wajah, otomatis memakai latar blur.
- **Subtitle animasi kata-per-kata** (gaya kreator populer) dengan kata aktif disorot warna.
- **Teks hook** di 3 detik pertama, dibuat AI untuk menahan penonton.
- **Skor viral** + alasan, klip diurutkan dari yang paling berpotensi.
- **Caption siap salin per platform** (TikTok, YouTube Shorts, Instagram Reels) + hashtag.
- **ZIP sekali unduh**: semua video, cover (thumbnail), dan file caption (CSV & TXT).
- Audio dinormalkan ke standar volume Shorts/TikTok; render paralel agar lebih cepat.
- Video panjang (>1 jam) aman di batas gratis Groq: transkrip otomatis dipecah.
- Model AI otomatis pindah ke model cadangan jika satu model sudah tidak tersedia.
- **Subtitle terjemahan Indonesia** untuk video luar negeri (Indonesia saja / dua bahasa), gaya bahasa
  santai, gaul, atau formal, plus tabel untuk meninjau & mengedit terjemahan sebelum render. File `.srt` ikut di ZIP.
- **Voice over Bahasa Indonesia**: suara AI gratis (Ardi pria / Gadis wanita, lewat `edge-tts`) membacakan
  terjemahan tepat di waktu kalimat aslinya; suara asli tetap terdengar pelan di latar (volume bisa diatur).
  Aktifkan label *konten AI* saat mengunggah.
- Halaman **🔥 Cari Video Viral** (YouTube Data API) dengan tombol ✂️ Clip langsung ke clipper.
- Halaman **💰 Panduan Cuan**: jalur menghasilkan uang yang realistis dan aman hak cipta.

## API key (gratis)
| Key | Untuk | Tempat buat |
|---|---|---|
| `GROQ_API_KEY` | **wajib**: transkripsi + AI | https://console.groq.com/keys |
| `GEMINI_API_KEY` | opsional: AI terbaik untuk video > 1 jam | https://aistudio.google.com/apikey |
| `YOUTUBE_API_KEY` | opsional: halaman Cari Video Viral | Google Cloud Console → aktifkan *YouTube Data API v3* → Credentials |

## Deploy ke Streamlit Cloud
1. Upload **semua file & folder** ini ke repository GitHub (termasuk folder `pages_app/` dan `.streamlit/`).
   Jika memakai repo lama, hapus file lama (`app_.py`, `clipper.py`, `viral_finder.py`).
2. https://share.streamlit.io → **Create app** → pilih repo → main file **`app.py`** → Deploy.
3. **Settings → Secrets**, isi:
   ```toml
   GROQ_API_KEY = "gsk_xxx"
   GEMINI_API_KEY = "AIza_xxx"
   YOUTUBE_API_KEY = "AIza_xxx"
   ```
   Jangan pernah menaruh API key langsung di file yang di-upload ke GitHub.

## Jalankan di komputer sendiri (paling cepat & jarang diblokir YouTube)
```
pip install -r requirements.txt
streamlit run app.py
```
Butuh FFmpeg terinstal (Windows: `winget install ffmpeg`, macOS: `brew install ffmpeg`).

## Jika download YouTube gagal
Server cloud sering diblokir YouTube. Solusi: upload **cookies.txt** (ekspor dengan ekstensi
*Get cookies.txt LOCALLY*, pakai akun Google cadangan), atau unduh videonya sendiri lalu pakai **Upload file**,
atau jalankan aplikasi di komputer sendiri.

## Struktur
```
app.py              # menu halaman
engine.py           # mesin: download, transkripsi, AI, crop wajah, subtitle, render
common.py           # API key & folder kerja
pages_app/clipper.py, viral.py, panduan.py
```

> Gunakan hanya untuk konten milik sendiri atau yang sudah ada izinnya (mis. program clipper resmi).
