# 🎬 AI Auto Clipper

Ubah video panjang menjadi klip-klip menarik secara otomatis dengan AI.

**Cara kerja**
1. Video ditranskripsi (Groq Whisper atau faster-whisper lokal)
2. AI membaca transkrip, memilih momen paling menarik, memberi skor viral, dan membuat judul, deskripsi, serta hashtag
3. Video dipotong otomatis:
   - **Shorts / Reels / TikTok**: vertikal 9:16 (crop tengah atau latar blur) + subtitle otomatis
   - **Video panjang YouTube**: horizontal 16:9, durasi per menit

## Halaman di aplikasi
- **🎬 AI Auto Clipper** (`clipper.py`): memotong video menjadi klip otomatis.
- **🔥 Cari Video Viral** (`viral_finder.py`): mencari video YouTube yang sedang naik daun, lengkap dengan skor viral, lalu mengirimnya ke clipper dengan satu klik.

## API key (gratis)
- **Groq** (transkripsi + AI): https://console.groq.com/keys
- **Google Gemini** (AI, disarankan untuk video panjang): https://aistudio.google.com/apikey
- **YouTube Data API v3** (untuk Cari Video Viral): https://console.cloud.google.com
  → buat project → *APIs & Services* → *Library* → aktifkan **YouTube Data API v3** → *Credentials* → **Create API key**
- Opsional: Anthropic Claude atau OpenAI

## Deploy ke Streamlit Cloud
1. Upload semua file ini ke repository GitHub.
2. Buka https://share.streamlit.io → **Create app** → pilih repo → main file `app.py` → **Deploy**.
3. Supaya tidak perlu mengetik API key setiap kali, buka **Settings → Secrets** di Streamlit Cloud lalu isi:

```toml
GROQ_API_KEY = "gsk_xxx"
GEMINI_API_KEY = "AIza_xxx"
YOUTUBE_API_KEY = "AIza_xxx"
```

> Jangan pernah menaruh API key langsung di file yang di-upload ke GitHub.

## Menjalankan di komputer sendiri
```
pip install -r requirements.txt
streamlit run app.py
```
Pastikan FFmpeg sudah terinstal.
