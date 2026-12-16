import os
import tempfile

import streamlit as st


def secret(name: str) -> str:
    try:
        return st.secrets.get(name, "") or os.environ.get(name, "")
    except Exception:
        return os.environ.get(name, "")


def key_input(label: str, secret_name: str, help_text: str = "", where=None) -> str:
    """Key di Secrets tidak pernah dikirim ke browser. Kolom hanya muncul bila belum ada."""
    where = where or st.sidebar
    stored = secret(secret_name)
    if stored:
        where.success(f"{label} ✅ tersimpan")
        return stored
    val = where.text_input(label, type="password", help=help_text, key=f"key_{secret_name}",
                           placeholder="Tempel API key")
    return val.strip()


def workdir() -> str:
    if "workdir" not in st.session_state or not os.path.isdir(st.session_state.workdir):
        st.session_state.workdir = tempfile.mkdtemp(prefix="clipper_")
    return st.session_state.workdir
