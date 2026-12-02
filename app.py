import streamlit as st

st.set_page_config(page_title="AI Auto Clipper", page_icon="🎬", layout="wide")

pg = st.navigation([
    st.Page("clipper.py", title="AI Auto Clipper", icon="🎬", default=True),
    st.Page("viral_finder.py", title="Cari Video Viral", icon="🔥"),
])
pg.run()
