import streamlit as st

st.set_page_config(page_title="AI Auto Clipper Pro", page_icon="🎬", layout="wide")

pg = st.navigation([
    st.Page("pages_app/clipper.py", title="Buat Klip", icon="🎬", default=True),
    st.Page("pages_app/viral.py", title="Cari Video Viral", icon="🔥"),
    st.Page("pages_app/panduan.py", title="Panduan Cuan", icon="💰"),
])
pg.run()
