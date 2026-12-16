"""
Mesin AI Auto Clipper Pro
=========================
Semua logika berat ada di sini (tanpa Streamlit), supaya mudah diuji dan dipakai ulang.

Alur:
  1. ambil video (upload / link YouTube, TikTok, IG, dll. lewat yt-dlp)
  2. transkripsi kata-per-kata (Groq Whisper / faster-whisper lokal)
  3. AI memilih momen viral + membuat hook, judul, caption, hashtag
  4. render: crop mengikuti wajah, subtitle karaoke, teks hook, audio dinormalkan
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import shutil
import subprocess
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

# ======================================================================
# Utilitas
# ======================================================================


def run(cmd: list[str], cwd: str | None = None) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError(f"Perintah gagal: {cmd[0]}\n{r.stderr[-2500:]}")
    return r.stdout


def probe(path: str) -> dict:
    out = run(["ffprobe", "-v", "error", "-print_format", "json",
               "-show_format", "-show_streams", path])
    d = json.loads(out)
    v = next((s for s in d["streams"] if s.get("codec_type") == "video"), None)
    has_audio = any(s.get("codec_type") == "audio" for s in d["streams"])
    w, h = (int(v["width"]), int(v["height"])) if v else (0, 0)
    # video HP sering diputar lewat metadata rotasi
    rot = 0
    if v:
        rot = int(v.get("tags", {}).get("rotate", 0) or 0)
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rot = int(sd["rotation"])
    if abs(rot) in (90, 270):
        w, h = h, w
    return {"duration": float(d["format"].get("duration", 0) or 0),
            "width": w, "height": h, "has_audio": has_audio}


def mmss(t: float) -> str:
    t = int(max(0, t))
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}"


def safe_name(s: str, n: int = 50) -> str:
    s = re.sub(r"[^\w\s-]", "", s, flags=re.U).strip()
    s = re.sub(r"\s+", "_", s)
    return (s[:n] or "klip").strip("_")


# ======================================================================
# 1. Ambil video
# ======================================================================


def _js_runtime() -> dict:
    """yt-dlp butuh runtime JavaScript untuk YouTube. Deno dari pip paling andal."""
    try:
        import deno  # paket pip 'deno'
        return {"deno": {"path": deno.find_deno_bin()}}
    except Exception:
        pass
    if shutil.which("deno"):
        return {"deno": {}}
    if shutil.which("node"):
        return {"node": {}}
    return {}


def download(url: str, wd: str, cookie_path: str | None = None, max_h: int = 1080,
             on_progress=None) -> str:
    import yt_dlp

    def hook(d):
        if on_progress and d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                on_progress(min(d.get("downloaded_bytes", 0) / total, 1.0))

    base = {
        # utamakan H.264 (paling cepat diproses & kompatibel), lalu apa saja
        "format": (f"bv*[height<={max_h}][vcodec^=avc1]+ba[ext=m4a]/"
                   f"bv*[height<={max_h}]+ba/b[height<={max_h}]/b"),
        "merge_output_format": "mp4",
        "outtmpl": os.path.join(wd, "source.%(ext)s"),
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "retries": 5, "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        "progress_hooks": [hook],
    }
    rt = _js_runtime()
    if rt:
        base["js_runtimes"] = rt
    if cookie_path:
        base["cookiefile"] = cookie_path

    errors = []
    for client in [None, "tv", "web_safari", "mweb", "android"]:
        opts = dict(base)
        if client:
            opts["extractor_args"] = {"youtube": {"player_client": [client]}}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                path = ydl.prepare_filename(info)
                stem, _ = os.path.splitext(path)
                for cand in (stem + ".mp4", path):
                    if os.path.exists(cand):
                        return cand
        except Exception as e:  # coba klien berikutnya
            errors.append(f"[{client or 'default'}] {str(e)[:400]}")
            if "youtube" not in url and "youtu.be" not in url:
                break
    raise RuntimeError("\n".join(errors))


def video_title(url: str) -> str:
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "noplaylist": True}) as y:
            return y.extract_info(url, download=False).get("title", "")
    except Exception:
        return ""


# ======================================================================
# 2. Transkripsi kata-per-kata
# ======================================================================


def extract_audio(video: str, wd: str) -> str:
    audio = os.path.join(wd, "audio.mp3")
    run(["ffmpeg", "-y", "-v", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000",
         "-b:a", "32k", audio])
    return audio


def _words_from_segments(segs: list[dict]) -> list[dict]:
    """Cadangan jika API tidak memberi waktu per kata: bagi rata per segmen."""
    words = []
    for s in segs:
        ws = s["text"].split()
        if not ws:
            continue
        step = (s["end"] - s["start"]) / len(ws)
        for i, w in enumerate(ws):
            words.append({"w": w, "start": s["start"] + i * step, "end": s["start"] + (i + 1) * step})
    return words


def transcribe_groq(audio: str, key: str, lang: str | None, wd: str, on_progress=None):
    total = probe(audio)["duration"]
    chunk = 1200  # 20 menit per potongan (≈5 MB) agar aman dari batas ukuran file
    n = max(1, math.ceil(total / chunk))
    segs, words = [], []
    for i in range(n):
        off = i * chunk
        part = os.path.join(wd, f"chunk_{i}.mp3")
        run(["ffmpeg", "-y", "-v", "error", "-ss", str(off), "-t", str(chunk), "-i", audio,
             "-c", "copy", part])
        data = [("model", "whisper-large-v3-turbo"), ("response_format", "verbose_json"),
                ("timestamp_granularities[]", "word"), ("timestamp_granularities[]", "segment")]
        if lang:
            data.append(("language", lang))
        for attempt in range(4):
            with open(part, "rb") as f:
                r = requests.post("https://api.groq.com/openai/v1/audio/transcriptions",
                                  headers={"Authorization": f"Bearer {key}"},
                                  files={"file": (os.path.basename(part), f, "audio/mpeg")},
                                  data=data, timeout=900)
            if r.status_code == 429 and attempt < 3:
                time.sleep(min(float(r.headers.get("retry-after", 20) or 20), 90))
                continue
            break
        if r.status_code == 401:
            raise RuntimeError("Groq API key salah atau kedaluwarsa. Buat key baru di console.groq.com/keys")
        if r.status_code != 200:
            raise RuntimeError(f"Groq Whisper error {r.status_code}: {r.text[:600]}")
        j = r.json()
        for s in j.get("segments", []) or []:
            t = (s.get("text") or "").strip()
            if t:
                segs.append({"start": s["start"] + off, "end": s["end"] + off, "text": t})
        for w in j.get("words", []) or []:
            t = (w.get("word") or "").strip()
            if t:
                words.append({"w": t, "start": w["start"] + off, "end": w["end"] + off})
        if on_progress:
            on_progress((i + 1) / n)
    if not words:
        words = _words_from_segments(segs)
    return segs, words


_LOCAL_MODELS: dict = {}


def transcribe_local(audio: str, size: str, lang: str | None, on_progress=None):
    from faster_whisper import WhisperModel
    if size not in _LOCAL_MODELS:
        _LOCAL_MODELS[size] = WhisperModel(size, device="cpu", compute_type="int8")
    model = _LOCAL_MODELS[size]
    it, info = model.transcribe(audio, language=lang, vad_filter=True, word_timestamps=True)
    total = info.duration or 1
    segs, words = [], []
    for s in it:
        t = s.text.strip()
        if t:
            segs.append({"start": s.start, "end": s.end, "text": t})
        for w in s.words or []:
            if w.word.strip():
                words.append({"w": w.word.strip(), "start": w.start, "end": w.end})
        if on_progress:
            on_progress(min(s.end / total, 1.0))
    return segs, words


# ======================================================================
# 3. AI memilih momen
# ======================================================================

PROVIDERS = {
    "Groq (gratis, 1 key untuk semua)": {
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "models": ["openai/gpt-oss-120b", "llama-3.3-70b-versatile",
                   "meta-llama/llama-4-maverick-17b-128e-instruct"],
        "secret": "GROQ_API_KEY", "max_chars": 18000,
    },
    "Google Gemini (gratis, terbaik untuk video panjang)": {
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "models": ["gemini-2.5-flash", "gemini-flash-latest", "gemini-2.0-flash"],
        "secret": "GEMINI_API_KEY", "max_chars": 400000,
    },
    "Anthropic Claude": {
        "url": "https://api.anthropic.com/v1/messages",
        "models": ["claude-sonnet-5-5", "claude-haiku-5-5"],
        "secret": "ANTHROPIC_API_KEY", "max_chars": 300000,
    },
    "OpenAI": {
        "url": "https://api.openai.com/v1/chat/completions",
        "models": ["gpt-4.1-mini", "gpt-4o-mini"],
        "secret": "OPENAI_API_KEY", "max_chars": 200000,
    },
}


def _post_llm(provider: str, key: str, model: str, prompt: str) -> requests.Response:
    p = PROVIDERS[provider]
    if provider == "Anthropic Claude":
        return requests.post(p["url"], timeout=600, headers={
            "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": model, "max_tokens": 8000,
                  "messages": [{"role": "user", "content": prompt}]})
    return requests.post(p["url"], timeout=600, headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={"model": model, "temperature": 0.4,
              "messages": [{"role": "user", "content": prompt}]})


def call_llm(provider: str, key: str, prompt: str, custom_model: str = "") -> str:
    """Coba model satu per satu; lewati yang sudah tidak tersedia."""
    models = ([custom_model] if custom_model else []) + PROVIDERS[provider]["models"]
    last = ""
    for model in models:
        for attempt in range(4):
            r = _post_llm(provider, key, model, prompt)
            if r.status_code == 429 and attempt < 3:
                time.sleep(min(float(r.headers.get("retry-after", 30) or 30), 70))
                continue
            break
        if r.status_code == 200:
            j = r.json()
            if provider == "Anthropic Claude":
                return "".join(b.get("text", "") for b in j.get("content", []))
            return j["choices"][0]["message"]["content"] or ""
        if r.status_code in (401, 403):
            raise RuntimeError(f"API key {provider} ditolak ({r.status_code}). Periksa kembali key-nya.")
        last = f"{model}: {r.status_code} {r.text[:300]}"
        low = r.text.lower()
        model_gone = r.status_code == 404 or any(k in low for k in (
            "not found", "decommission", "does not exist", "not supported", "deprecated", "invalid model"))
        if not model_gone and r.status_code != 413:
            break
    raise RuntimeError(f"AI gagal merespons. Terakhir: {last}")


def _transcript_blocks(segs: list[dict]) -> list[str]:
    """Gabungkan segmen menjadi baris pendek bertimestamp agar hemat token."""
    lines, buf, t0 = [], [], None
    for s in segs:
        if t0 is None:
            t0 = s["start"]
        buf.append(s["text"])
        if s["end"] - t0 >= 8 or s["text"].rstrip().endswith(("?", "!", ".")) and s["end"] - t0 >= 4:
            lines.append(f"[{t0:.0f}-{s['end']:.0f}] {' '.join(buf)}")
            buf, t0 = [], None
    if buf:
        lines.append(f"[{t0:.0f}-{segs[-1]['end']:.0f}] {' '.join(buf)}")
    return lines


def build_prompt(lines: list[str], mode: str, n: int, min_len: int, max_len: int,
                 lang_out: str, context: str, niche: str) -> str:
    if mode == "Shorts":
        kind = "YouTube Shorts, TikTok and Instagram Reels (vertical, viewers swipe away in 1-2 seconds)"
        style = ("The FIRST sentence must already be a hook: a bold claim, a provocative question, "
                 "a surprising number, conflict, or an emotional peak. Never start with greetings, "
                 "filler ('so', 'okay', 'jadi', 'nah') or context the viewer does not need. "
                 "Prefer clips with a payoff at the end (answer, punchline, twist).")
    else:
        kind = "long-form YouTube videos (horizontal, viewers want one complete topic)"
        style = ("Each clip must cover one complete topic or story with a clear start and conclusion. "
                 "Titles must be SEO-friendly and curiosity-driven.")
    extra = f"\nCreator context: {context}" if context else ""
    niche_txt = f"\nNiche / target audience: {niche}" if niche else ""
    return f"""You are a top short-form video editor who has produced hundreds of viral clips.
Below is a timestamped transcript. Each line: [start-end seconds] text.

TRANSCRIPT:
{chr(10).join(lines)}
{extra}{niche_txt}

TASK: pick the {n} best self-contained moments to publish as {kind}.

RULES:
- Length of each clip: between {min_len} and {max_len} seconds. Use transcript timestamps.
- Start exactly where a sentence starts and end right after a sentence/punchline ends.
- The clip must be understandable without the rest of the video. Clips must not overlap.
- {style}
- Score 1-100 = realistic viral potential (hook strength 40%, emotion/value 30%, payoff 20%, shareability 10%). Be strict; average content is 50-65.
- All text below must be written in {lang_out}:
  * "hook": on-screen text for the first 3 seconds, max 7 words, creates curiosity, no emojis.
  * "title": max 70 characters, honest (no misleading clickbait).
  * "caption": 1-2 short sentences for the post description, ends with a question or call to action that invites comments.
  * "hashtags": 4-6 relevant hashtags, mix broad and niche.
  * "reason": one sentence why this moment works.

Return ONLY valid JSON, no markdown:
{{"clips":[{{"start":12.0,"end":48.5,"score":88,"hook":"...","title":"...","caption":"...","hashtags":["#a","#b"],"reason":"..."}}]}}"""


def _parse_json(text: str) -> list[dict]:
    text = re.sub(r"```(?:json)?", "", text)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("AI tidak mengembalikan JSON:\n" + text[:600])
    raw = m.group(0)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = json.loads(re.sub(r",\s*([}\]])", r"\1", raw))  # koma berlebih
    clips = data.get("clips", []) if isinstance(data, dict) else data
    return [c for c in clips if isinstance(c, dict)]


def snap_to_words(start: float, end: float, words: list[dict], total: float) -> tuple[float, float]:
    """Rapikan potongan supaya tidak memotong kata di tengah."""
    if words:
        firsts = [w for w in words if w["start"] >= start - 1.0]
        if firsts:
            start = min(firsts, key=lambda w: abs(w["start"] - start))["start"]
        lasts = [w for w in words if w["end"] <= end + 1.5 and w["end"] > start]
        if lasts:
            end = min(lasts, key=lambda w: abs(w["end"] - end))["end"]
    return max(0.0, start - 0.12), min(total, end + 0.35)


def pick_clips(segs, words, total, provider, key, mode, n, min_len, max_len,
               lang_out, context="", niche="", custom_model="", on_progress=None) -> list[dict]:
    lines = _transcript_blocks(segs)
    limit = PROVIDERS[provider]["max_chars"]
    # potong transkrip panjang menjadi beberapa bagian (penting untuk batas gratis Groq)
    chunks, cur, size = [], [], 0
    for ln in lines:
        if size + len(ln) > limit and cur:
            chunks.append(cur)
            cur, size = [], 0
        cur.append(ln)
        size += len(ln) + 1
    if cur:
        chunks.append(cur)

    per_chunk = n if len(chunks) == 1 else max(2, math.ceil(n * 1.6 / len(chunks)))
    cands = []
    for i, ch in enumerate(chunks):
        prompt = build_prompt(ch, mode, per_chunk, min_len, max_len, lang_out, context, niche)
        cands += _parse_json(call_llm(provider, key, prompt, custom_model))
        if on_progress:
            on_progress((i + 1) / len(chunks))

    cleaned = []
    for c in cands:
        try:
            s, e = float(c["start"]), float(c["end"])
        except (KeyError, TypeError, ValueError):
            continue
        s, e = max(0.0, s), min(total, e)
        if e - s < max(3, min_len * 0.5):
            continue
        if e - s > max_len * 1.25:
            e = s + max_len
        s, e = snap_to_words(s, e, words, total)
        try:
            score = int(float(c.get("score", 0) or 0))
        except (TypeError, ValueError):
            score = 0
        tags = c.get("hashtags") or []
        if isinstance(tags, str):
            tags = tags.split()
        tags = ["#" + t.lstrip("#").replace(" ", "") for t in tags if t.strip("# ")]
        cleaned.append({"start": s, "end": e, "score": max(0, min(100, score)),
                        "hook": str(c.get("hook", "")).strip(), "title": str(c.get("title", "")).strip(),
                        "caption": str(c.get("caption", "")).strip(), "hashtags": tags[:6],
                        "reason": str(c.get("reason", "")).strip()})

    cleaned.sort(key=lambda c: c["score"], reverse=True)
    final = []
    for c in cleaned:
        if all(c["end"] <= f["start"] or c["start"] >= f["end"] for f in final):
            final.append(c)
        if len(final) >= n:
            break
    return final


# ======================================================================
# 4a. Pelacakan wajah (crop vertikal otomatis)
# ======================================================================


def face_track(video: str, start: float, end: float) -> list[tuple[float, float]] | None:
    """Kembalikan [(detik_relatif, posisi_x_0..1), ...] atau None bila wajah jarang terlihat."""
    try:
        import cv2
    except Exception:
        return None
    xml = os.path.join(getattr(getattr(cv2, "data", None), "haarcascades", ""),
                       "haarcascade_frontalface_default.xml")
    if not os.path.exists(xml):
        return None
    cas = cv2.CascadeClassifier(xml)
    if cas.empty():
        return None
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        return None
    dur = end - start
    step = max(0.5, dur / 80)
    samples, t = [], start
    while t < end:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, frame = cap.read()
        x = None
        if ok:
            h, w = frame.shape[:2]
            sc = 480 / w
            small = cv2.resize(frame, (480, int(h * sc)))
            gray = cv2.equalizeHist(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
            faces = cas.detectMultiScale(gray, 1.1, 6, minSize=(28, 28))
            if len(faces):
                fx, fy, fw, fh = max(faces, key=lambda f: f[2] * f[3])
                x = (fx + fw / 2) / 480
        samples.append((t - start, x))
        t += step
    cap.release()

    found = [s for s in samples if s[1] is not None]
    if not samples or len(found) / len(samples) < 0.3:
        return None
    # isi sampel kosong dengan posisi terakhir yang diketahui
    filled, last = [], found[0][1]
    for tt, x in samples:
        last = x if x is not None else last
        filled.append((tt, last))
    # "potongan kamera": pindah posisi hanya jika wajah bergeser jauh dan stabil
    shots = [(0.0, filled[0][1])]
    cur = filled[0][1]
    for i, (tt, x) in enumerate(filled):
        nxt = [v for _, v in filled[i:i + 3]]
        if abs(x - cur) > 0.12 and all(abs(v - x) < 0.08 for v in nxt) and tt - shots[-1][0] >= 1.5:
            cur = x
            shots.append((tt, x))
    return shots


def crop_x_expr(shots, iw: int, cw: int) -> str:
    def px(x):
        return int(min(max(x * iw - cw / 2, 0), iw - cw))
    expr = str(px(shots[-1][1]))
    for i in range(len(shots) - 1, 0, -1):
        expr = f"if(lt(t\\,{shots[i][0]:.2f})\\,{px(shots[i - 1][1])}\\,{expr})"
    return expr


# ======================================================================
# 4b. Subtitle karaoke + teks hook (format ASS)
# ======================================================================

ASS_HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,DejaVu Sans,{cap_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{outline},2,2,40,40,{cap_mv},1
Style: Hook,DejaVu Sans,{hook_size},&H00000000,&H00000000,&H0000D7FF,&H0000D7FF,-1,0,0,0,100,100,0,0,3,18,0,8,80,80,{hook_mv},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

HIGHLIGHT = {"Kuning": "&H00D7FF&", "Hijau": "&H50FF39&", "Merah muda": "&HB469FF&", "Biru muda": "&HFFD200&"}


def _ass_t(t: float) -> str:
    t = max(0.0, t)
    h, r = divmod(t, 3600)
    m, s = divmod(r, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _esc(s: str) -> str:
    return s.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


SUB_MODES = ["Bahasa asli", "Terjemahan Indonesia", "Dua bahasa (Indonesia + asli)"]
TONES = {
    "Santai (aku/kamu)": "casual spoken Indonesian as used by popular Indonesian content creators, "
                         "using 'aku/kamu' or neutral phrasing",
    "Gaul (gue/lo)": "very casual Jakarta slang Indonesian using 'gue/lo', like viral TikTok creators",
    "Formal": "clear, polite standard Indonesian (bahasa baku) that still sounds natural when read fast",
}


def phrase_units(words: list[dict], start: float, end: float, vertical: bool) -> list[dict]:
    """Pecah ucapan di dalam klip menjadi frasa subtitle (per kalimat / jeda / maks. kata)."""
    ws = [w for w in words if w["end"] > start and w["start"] < end]
    maxw, maxd = (7, 3.2) if vertical else (12, 5.0)
    groups, g = [], []
    for i, w in enumerate(ws):
        g.append(w)
        gap = ws[i + 1]["start"] - w["end"] if i + 1 < len(ws) else 9
        last = w["w"][-1:]
        if (last in ".?!" or gap > 0.6 or len(g) >= maxw or w["end"] - g[0]["start"] >= maxd
                or (last in ",;:" and len(g) >= 4)):
            groups.append(g)
            g = []
    if g:
        groups.append(g)
    # gabungkan frasa yang terlalu singkat untuk dibaca ("Why?", kata yatim "you.")
    merged: list = []
    for g in groups:
        short = len(g) <= 2 and g[-1]["end"] - g[0]["start"] < 1.0
        if merged and short and len(merged[-1]) + len(g) <= maxw + 3 \
                and g[0]["start"] - merged[-1][-1]["end"] < 0.6:
            merged[-1] = merged[-1] + g
        elif merged and len(merged[-1]) <= 2 and merged[-1][-1]["end"] - merged[-1][0]["start"] < 1.0 \
                and len(merged[-1]) + len(g) <= maxw + 3 and g[0]["start"] - merged[-1][-1]["end"] < 0.6:
            merged[-1] = merged[-1] + g
        else:
            merged.append(g)
    groups = merged
    units = []
    for k, g in enumerate(groups):
        s = max(g[0]["start"], start)
        nxt = groups[k + 1][0]["start"] if k + 1 < len(groups) else end
        e = min(max(g[-1]["end"], min(nxt, g[-1]["end"] + 0.5)), end)  # tahan sebentar agar terbaca
        units.append({"start": s, "end": e, "src": " ".join(w["w"] for w in g), "id": ""})
    return units


def translate_units(units: list[dict], provider: str, key: str, tone: str, custom_model: str = "",
                    context: str = "", for_voice: bool = False) -> list[dict]:
    """Terjemahkan frasa subtitle ke bahasa Indonesia dalam satu panggilan AI."""
    if not units:
        return units
    lines = "\n".join(f"{i + 1}. {u['src']}" for i, u in enumerate(units))
    ctx = f"\nTopic / context of the video: {context}" if context else ""
    voice_rule = ("\n- IMPORTANT: every line will also be READ ALOUD as an Indonesian voice-over that must fit "
                  "the original timing. Use roughly the same number of syllables as the original line or fewer; "
                  "choose short everyday words; write numbers as words people say; no abbreviations or emojis."
                  if for_voice else "")
    prompt = f"""You are a professional subtitle translator for viral short videos in Indonesia.
Translate each numbered subtitle line into {TONES.get(tone, list(TONES.values())[0])}.{ctx}

RULES:
- Exactly one output line per input line, same order, same count ({len(units)}).
- Lines are consecutive parts of one speech: read them all first so the meaning flows, but keep each
  translation inside its own line (do not move words between lines more than necessary).
- Keep it SHORT and easy to read in under 3 seconds. Natural spoken Indonesian, not word-for-word.
- Translate idioms and jokes by meaning. Keep names, brands, places and numbers.
- Soften profanity (no explicit swear words). No added explanations or notes.{voice_rule}

LINES:
{lines}

Return ONLY valid JSON: {{"t": ["translation of line 1", "translation of line 2", ...]}}"""
    raw = call_llm(provider, key, prompt, custom_model)
    raw = re.sub(r"```(?:json)?", "", raw)
    out: list = []
    m = re.search(r"\{.*\}", raw, re.S)
    if m:
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            data = json.loads(re.sub(r",\s*([}\]])", r"\1", m.group(0)))
        out = data.get("t") or data.get("translations") or []
    if not out:  # cadangan: format "1. teks"
        out = [re.sub(r"^\s*\d+[.)]\s*", "", ln) for ln in raw.strip().splitlines() if ln.strip()]
    res = []
    for i, u in enumerate(units):
        t = out[i] if i < len(out) and isinstance(out[i], str) else ""
        res.append({**u, "id": re.sub(r"^\s*\d+[.)]\s*", "", t).strip() or u["src"]})
    return res


def translate_clips(clips: list[dict], words: list[dict], mode: str, provider: str, key: str,
                    tone: str, custom_model: str = "", context: str = "", on_progress=None,
                    for_voice: bool = False) -> list[dict]:
    for i, c in enumerate(clips):
        units = phrase_units(words, c["start"], c["end"], mode == "Shorts")
        c["subs"] = translate_units(units, provider, key, tone, custom_model, context, for_voice)
        if on_progress:
            on_progress((i + 1) / len(clips))
    return clips


def write_ass(path: str, words: list[dict], start: float, end: float, W: int, H: int,
              vertical: bool, hook: str = "", captions: bool = True, upper: bool = True,
              color: str = "Kuning", hook_secs: float = 3.0, subs: list[dict] | None = None,
              sub_mode: str = "Bahasa asli"):
    vert = vertical
    translated = bool(subs) and sub_mode != SUB_MODES[0]
    cap_size = (60 if translated else 72) if vert else 54
    head = ASS_HEAD.format(
        W=W, H=H,
        cap_size=cap_size, outline=6 if vert else 3,
        cap_mv=int(H * 0.27) if vert else 50,
        hook_size=66 if vert else 50, hook_mv=int(H * 0.12) if vert else 40)
    ev = []
    if hook:
        txt = _esc(hook.upper() if upper else hook)
        ev.append(f"Dialogue: 1,{_ass_t(0)},{_ass_t(min(hook_secs, end - start))},Hook,,0,0,0,,"
                  f"{{\\fad(150,200)}}{txt}")
    if captions and translated:
        # subtitle terjemahan: per frasa, muncul dengan efek "pop"
        hl = HIGHLIGHT.get(color, HIGHLIGHT["Kuning"])
        small = int(cap_size * 0.65)
        for u in subs:
            a, b = max(u["start"], start) - start, min(u["end"], end) - start
            if b - a < 0.05:
                continue
            main = _esc(u["id"].upper() if upper else u["id"])
            pop = "{\\fscx88\\fscy88\\t(0,110,\\fscx100\\fscy100)}" if vert else ""
            txt = f"{pop}{main}"
            if sub_mode == SUB_MODES[2]:
                txt += (f"\\N{{\\fs{small}\\b0\\c{hl}\\bord{3 if vert else 2}\\fscx100\\fscy100}}"
                        f"{_esc(u['src'])}")
            ev.append(f"Dialogue: 0,{_ass_t(a)},{_ass_t(b)},Cap,,0,0,0,,{txt}")
    elif captions:
        ws = [w for w in words if w["end"] > start and w["start"] < end]
        per = 3 if vert else 7
        groups, g = [], []
        for i, w in enumerate(ws):
            g.append(w)
            gap = ws[i + 1]["start"] - w["end"] if i + 1 < len(ws) else 9
            if len(g) >= per or gap > 0.6 or w["w"][-1:] in ".?!,":
                groups.append(g)
                g = []
        if g:
            groups.append(g)
        hl = HIGHLIGHT.get(color, HIGHLIGHT["Kuning"])
        for gi, g in enumerate(groups):
            g_end = g[-1]["end"]
            if gi + 1 < len(groups):
                g_end = min(groups[gi + 1][0]["start"], g_end + 0.4)
            toks = [_esc(w["w"].upper() if upper else w["w"]) for w in g]
            for wi, w in enumerate(g):
                a = max(w["start"], start) - start
                b = (g[wi + 1]["start"] if wi + 1 < len(g) else g_end)
                b = min(b, end) - start
                if b - a < 0.04:
                    continue
                if vert:
                    parts = [f"{{\\c{hl}\\fscx112\\fscy112}}{t}{{\\c&HFFFFFF&\\fscx100\\fscy100}}"
                             if k == wi else t for k, t in enumerate(toks)]
                else:
                    parts = toks
                ev.append(f"Dialogue: 0,{_ass_t(a)},{_ass_t(b)},Cap,,0,0,0,,{' '.join(parts)}")
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + "\n".join(ev) + "\n")


# ======================================================================
# 4c. Render
# ======================================================================


VOICES = {"Ardi (pria)": "id-ID-ArdiNeural", "Gadis (wanita)": "id-ID-GadisNeural"}
VO_SPEED = {"Normal": "+0%", "Sedikit cepat": "+10%", "Cepat": "+20%"}


def tts(text: str, voice: str, rate: str, path: str) -> str:
    """Suara AI gratis (Microsoft Edge neural voice) lewat paket edge-tts."""
    import edge_tts
    last = None
    for attempt in range(3):
        try:
            edge_tts.Communicate(text, VOICES.get(voice, voice), rate=rate).save_sync(path)
            if os.path.exists(path) and os.path.getsize(path) > 300:
                return path
        except Exception as e:  # jaringan putus sesaat, coba lagi
            last = e
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Gagal membuat suara voice over: {last}")


def tts_preview(voice: str, rate: str, wd: str) -> str:
    path = os.path.join(wd, f"preview_{VOICES.get(voice, voice)}_{rate.strip('+%')}.mp3")
    if not os.path.exists(path):
        tts("Halo! Ini contoh suara voice over bahasa Indonesia untuk klip kamu. "
            "Gimana, enak didengar, kan?", voice, rate, path)
    return path


def build_voiceover(subs: list[dict], start: float, end: float, voice: str, rate: str,
                    wd: str, idx: int) -> str | None:
    """Buat satu track suara Indonesia sepanjang klip; tiap kalimat ditaruh di waktu aslinya
    dan dipercepat sedikit bila terjemahannya lebih panjang dari ucapan asli."""
    dur = end - start
    lines = [u for u in subs if u.get("id", "").strip() and u["end"] > start and u["start"] < end]
    if not lines:
        return None
    paths = [os.path.join(wd, f"vo_{idx:02d}_{k:03d}.mp3") for k in range(len(lines))]
    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(lambda a: tts(a[0]["id"], voice, rate, a[1]), zip(lines, paths)))

    parts, cursor = [], 0.0
    for k, (u, p) in enumerate(zip(lines, paths)):
        d = probe(p)["duration"]
        place = max(u["start"] - start, cursor)
        nxt = (lines[k + 1]["start"] - start) if k + 1 < len(lines) else dur
        avail = max(nxt - place, 0.4)
        tempo = min(max(d / avail, 1.0), 1.5)           # maks. 1,5x agar tetap jelas
        if place + d / tempo > dur:                      # kalimat terakhir jangan sampai terpotong
            tempo = min(max(d / max(dur - place, 0.4), tempo), 2.0)
        parts.append((p, int(place * 1000), tempo))
        cursor = place + d / tempo

    out = os.path.join(wd, f"vo_{idx:02d}.wav")
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for p, _, _ in parts:
        cmd += ["-i", p]
    fc = []
    for i, (_, delay, tempo) in enumerate(parts):
        f = f"[{i}:a]aresample=44100,aformat=channel_layouts=mono"
        if tempo > 1.001:
            f += f",atempo={tempo:.3f}"
        fc.append(f + f",adelay={delay}:all=1[a{i}]")
    fc.append("".join(f"[a{i}]" for i in range(len(parts))) +
              f"amix=inputs={len(parts)}:duration=longest:normalize=0,apad,atrim=0:{dur:.3f}[out]")
    cmd += ["-filter_complex", ";".join(fc), "-map", "[out]", "-ac", "1", "-ar", "44100", out]
    run(cmd)
    return out


def render_clip(src: str, meta: dict, clip: dict, idx: int, wd: str, mode: str,
                framing: str, captions: bool, upper: bool, color: str, show_hook: bool,
                words: list[dict], sub_mode: str = "Bahasa asli", voiceover: dict | None = None) -> dict:
    start, end = clip["start"], clip["end"]
    dur = end - start
    iw, ih = meta["width"], meta["height"]
    vertical = mode == "Shorts"
    used = "-"

    if vertical:
        W, H = 1080, 1920
        cw = min(iw, int(ih * 9 / 16) // 2 * 2)
        shots = None
        if framing in ("Otomatis (ikuti wajah)", "Ikuti wajah") and iw > cw * 1.1:
            try:
                shots = face_track(src, start, end)
            except Exception:
                shots = None
        if shots:
            used = f"ikuti wajah ({len(shots)} posisi)"
            chain = (f"[0:v]crop={cw}:{ih}:x='{crop_x_expr(shots, iw, cw)}':y=0,"
                     f"scale={W}:{H},setsar=1")
        elif framing == "Crop tengah" or (framing == "Ikuti wajah" and iw > cw * 1.1):
            used = "crop tengah"
            chain = f"[0:v]crop={cw}:{ih},scale={W}:{H},setsar=1"
        else:
            used = "latar blur"
            chain = (f"[0:v]split=2[a][b];"
                     f"[a]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
                     f"boxblur=10:2,scale={W}:{H}[bg];"
                     f"[b]scale={W}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1")
    else:
        W, H = 1920, 1080
        chain = "[0:v]scale='min(1920,iw)':-2,setsar=1"

    ass_name = f"subs_{idx:02d}.ass"
    hook = clip.get("hook", "") if show_hook else ""
    if captions or hook:
        write_ass(os.path.join(wd, ass_name), words, start, end, W, H, vertical,
                  hook=hook, captions=captions, upper=upper, color=color,
                  subs=clip.get("subs"), sub_mode=sub_mode)
        chain += f",ass={ass_name}"
    chain += "[v]"

    out_name = f"{idx:02d}_{safe_name(clip.get('title', ''), 40)}.mp4"
    vo = None
    if voiceover and clip.get("subs"):
        vo = build_voiceover(clip["subs"], start, end, voiceover["voice"], voiceover["rate"], wd, idx)
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", src]
    if vo:
        cmd += ["-i", vo]
        orig = max(0.0, float(voiceover.get("orig_vol", 0.12)))
        if meta["has_audio"] and orig > 0:
            # suara asli dikecilkan jadi latar, voice over di depan
            chain += (f";[0:a:0]aresample=44100,volume={orig:.2f}[bg];[1:a]volume=1.0[vo];"
                      f"[bg][vo]amix=inputs=2:duration=first:normalize=0,"
                      f"loudnorm=I=-14:TP=-1.5:LRA=11[aout]")
        else:
            chain += ";[1:a]loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
        cmd += ["-filter_complex", chain, "-map", "[v]", "-map", "[aout]",
                "-c:a", "aac", "-b:a", "160k", "-ar", "44100"]
    else:
        cmd += ["-filter_complex", chain, "-map", "[v]"]
    if meta["has_audio"] and not vo:
        cmd += ["-map", "0:a:0", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
                "-c:a", "aac", "-b:a", "160k", "-ar", "44100"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
            "-r", "30", "-movflags", "+faststart", out_name]
    run(cmd, cwd=wd)

    thumb = os.path.join(wd, out_name.replace(".mp4", ".jpg"))
    try:
        run(["ffmpeg", "-y", "-v", "error", "-ss", f"{min(1.0, dur / 2):.2f}",
             "-i", os.path.join(wd, out_name), "-frames:v", "1", "-q:v", "3", thumb])
    except RuntimeError:
        thumb = ""
    return {**clip, "file": os.path.join(wd, out_name), "thumb": thumb, "framing": used,
            "voiceover": bool(vo)}


def render_all(src, clips, wd, mode, framing, captions, upper, color, show_hook, words,
               on_progress=None, workers: int = 2, sub_mode: str = "Bahasa asli",
               voiceover: dict | None = None) -> list[dict]:
    meta = probe(src)
    results: list = [None] * len(clips)
    errors = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(render_clip, src, meta, c, i + 1, wd, mode, framing, captions,
                          upper, color, show_hook, words, sub_mode, voiceover): i
                for i, c in enumerate(clips)}
        for k, fut in enumerate(as_completed(futs), 1):
            i = futs[fut]
            try:
                results[i] = fut.result()
            except Exception as e:
                errors.append(f"Klip {i + 1}: {str(e)[-400:]}")
            if on_progress:
                on_progress(k / len(clips))
    done = [r for r in results if r]
    if not done and errors:
        raise RuntimeError("\n".join(errors))
    return done


# ======================================================================
# 5. Paket siap posting
# ======================================================================


def post_texts(c: dict) -> dict:
    tags = " ".join(c.get("hashtags", []))
    title = c.get("title", "")
    return {
        "TikTok": f"{c.get('caption', '')}\n\n{tags}".strip(),
        "YouTube Shorts": f"{title} #shorts\n\n{c.get('caption', '')}\n{tags}".strip(),
        "Instagram Reels": f"{title}\n\n{c.get('caption', '')}\n.\n{tags}".strip(),
    }


def subs_to_srt(subs: list[dict], offset: float) -> str:
    def ts(t):
        t = max(0.0, t)
        h, r = divmod(t, 3600)
        m, s = divmod(r, 60)
        return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int(round((s % 1) * 1000)) % 1000:03d}"
    return "\n".join(f"{i}\n{ts(u['start'] - offset)} --> {ts(u['end'] - offset)}\n{u['id']}\n"
                     for i, u in enumerate(subs, 1))


def build_zip(clips: list[dict], source_credit: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        rows = []
        for c in clips:
            fn = os.path.basename(c["file"])
            if os.path.exists(c["file"]):
                z.write(c["file"], fn)
            if c.get("thumb") and os.path.exists(c["thumb"]):
                z.write(c["thumb"], "cover/" + os.path.basename(c["thumb"]))
            if c.get("subs"):  # file subtitle Indonesia terpisah (bisa diunggah ke YouTube)
                z.writestr("subtitle_id/" + fn.replace(".mp4", ".srt"), subs_to_srt(c["subs"], c["start"]))
            t = post_texts(c)
            rows.append({"file": fn, "score": c["score"], "start": mmss(c["start"]),
                         "end": mmss(c["end"]), "hook": c.get("hook", ""), "title": c.get("title", ""),
                         "tiktok": t["TikTok"], "youtube_shorts": t["YouTube Shorts"],
                         "instagram": t["Instagram Reels"], "reason": c.get("reason", "")})
        s = io.StringIO()
        w = csv.DictWriter(s, fieldnames=list(rows[0].keys()) if rows else ["file"])
        w.writeheader()
        w.writerows(rows)
        z.writestr("caption_semua_klip.csv", "﻿" + s.getvalue())
        txt = []
        for r in rows:
            txt.append(f"=== {r['file']} (skor {r['score']}) ===\nHOOK: {r['hook']}\n\n"
                       f"[TikTok]\n{r['tiktok']}\n\n[YouTube Shorts]\n{r['youtube_shorts']}\n\n"
                       f"[Instagram Reels]\n{r['instagram']}\n")
        if source_credit:
            txt.append(f"Sumber: {source_credit}")
        z.writestr("caption_semua_klip.txt", "\n".join(txt))
    return buf.getvalue()
