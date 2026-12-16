import streamlit as st

st.title("💰 Panduan Cuan dari Klip")
st.caption("Jujur saja: tidak ada alat yang menjamin uang. Yang menghasilkan adalah konsistensi + izin yang jelas + "
           "memilih momen yang tepat. Alat ini memangkas kerja edit dari jam-jaman jadi beberapa menit.")

st.header("3 jalur yang paling realistis")

with st.container(border=True):
    st.subheader("1 · Program clipper berbayar (paling cepat dapat uang)")
    st.markdown("""
Kreator dan brand **membayar per views** untuk klip konten mereka. Contohnya marketplace *Content Rewards*
di Whop, dan banyak podcaster/streamer yang membuka program clipper sendiri (cek deskripsi channel atau Discord mereka).

- Kontennya sudah **berizin**, jadi aman dari klaim hak cipta.
- Dibayar dari views, tidak perlu menunggu syarat monetisasi akun.
- Baca aturan tiap program: durasi minimum, wajib tag/link, platform yang dihitung.
""")

with st.container(border=True):
    st.subheader("2 · Membangun akun klip sendiri lalu monetisasi")
    st.markdown("""
Akun yang fokus satu niche (mis. podcast bisnis, motivasi, olahraga) lalu masuk program bagi hasil platform
(YouTube Partner Program, TikTok Creator Rewards, Facebook). Syarat jumlah followers/views berubah-ubah,
**cek halaman resmi masing-masing platform** sebelum menargetkan.

- TikTok Creator Rewards hanya menghitung video **lebih dari 1 menit** → pakai preset *Panjang 60–90 dtk*.
- Konten re-upload tanpa perubahan berarti sering ditolak monetisasi. Hook, subtitle animasi, dan pemilihan momen
  dari alat ini membantu, tapi tambahkan juga nilai sendiri (komentar, konteks, kompilasi tema).
""")

with st.container(border=True):
    st.subheader("3 · Jasa clipping untuk kreator")
    st.markdown("""
Tawarkan ke podcaster/UMKM/ustaz/coach lokal: "saya ubah 1 video panjang Anda jadi 10 Shorts per minggu".
Pakai hasil dari alat ini sebagai portofolio. Harga paket bulanan lebih stabil daripada menunggu views.
""")

st.header("Rutinitas harian (±1 jam)")
st.markdown("""
1. **Cari** 1–2 video di halaman 🔥 *Cari Video Viral* (atau konten dari program clipper).
2. **Buat** 6–10 klip dengan preset standar.
3. **Posting** 3 klip dengan skor tertinggi ke TikTok, Shorts, dan Reels (caption sudah disiapkan per platform).
4. **Evaluasi** setelah 48 jam: lihat retensi 3 detik pertama. Klip yang ditinggal cepat → hook-nya lemah.
5. Ulangi tema/gaya yang berhasil. Butuh 30–60 hari konsisten sebelum polanya kelihatan.
""")

st.header("Hindari ini")
st.markdown("""
- ❌ Klip konten orang tanpa izin → klaim hak cipta, akun bisa kena strike / tidak lolos monetisasi.
- ❌ Judul menyesatkan (clickbait palsu) → penonton cepat pergi, jangkauan turun.
- ❌ Posting 20 klip sehari dari 1 akun baru → sering dianggap spam.
- ❌ Membeli views/followers.
""")
