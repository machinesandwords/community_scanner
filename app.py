import streamlit as st
import anthropic
import json
import time
import csv
import io
from datetime import datetime

# ── Page config ────────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Community Scanner",
    page_icon="📡",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ── Styles ─────────────────────────────────────────────────────────────────────
st.markdown("""
<style>
    .block-container { padding-top: 3.5rem; padding-bottom: 2rem; }
    .stButton > button {
        background-color: #1a7f3c;
        color: white;
        font-weight: 600;
        border: none;
        padding: 0.5rem 2rem;
        font-size: 0.9rem;
        letter-spacing: 0.05em;
    }
    .stButton > button:hover { background-color: #22a44f; }
    .badge {
        display: inline-block;
        padding: 2px 10px;
        border-radius: 3px;
        font-size: 0.75rem;
        font-weight: 600;
        letter-spacing: 0.06em;
        margin-right: 6px;
    }
    .badge-high { background: #1a3328; color: #22c55e; }
    .badge-medium { background: #2d2006; color: #f59e0b; }
    .badge-low { background: #1c1c1c; color: #6e7681; }
    .badge-product { background: #1c2a3d; color: #388bfd; }
    .badge-direct { background: #2d0a0a; color: #f85149; }
    .badge-adjacent { background: #2d2006; color: #f59e0b; }
    .badge-reference { background: #1c1c1c; color: #6e7681; }
    .source { color: #8b949e; font-size: 0.8rem; }
    .reason-text { color: #6e7681; font-size: 0.82rem; margin-top: 0.3rem; }
    .summary-text { color: #8b949e; font-size: 0.83rem; margin: 0.5rem 0; line-height: 1.5; }
    .stat-number { font-size: 1.8rem; font-weight: 700; }
    .stat-label { font-size: 0.7rem; color: #6e7681; letter-spacing: 0.1em; }
    .stale-warning {
        background: #1a1200;
        border: 1px solid #3d2e00;
        border-left: 3px solid #f59e0b;
        padding: 6px 12px;
        font-size: 0.78rem;
        color: #f59e0b;
        margin-bottom: 8px;
        border-radius: 3px;
    }
    .product-header {
        background: #0d1117;
        border: 1px solid #21262d;
        border-radius: 6px;
        padding: 1.2rem 1.5rem;
        margin-bottom: 1.5rem;
    }
</style>
""", unsafe_allow_html=True)

# ── Default values ─────────────────────────────────────────────────────────────
DEFAULT_PRODUCT_NAME = ""
DEFAULT_PRODUCT_DESCRIPTION = ""
DEFAULT_PRODUCT_BUYER = ""
DEFAULT_PRODUCT_URL = ""
DEFAULT_SEARCH_QUERIES = """community forum [your product problem] 2025
[your problem] help discussion forum 2025
[your problem] software tool management 2025
[your problem] tracking organization 2025
[your problem] spreadsheet template 2025"""

STALE_INDICATORS = [
    "2024", "2023", "2022", "2021", "2020",
    "2 years", "3 years", "4 years", "5 years",
    "1 year ago", "2 years ago", "3 years ago",
    "last year",
]

def is_stale(post):
    combined = (post.get("age","") + " " + post.get("title","") + " " + post.get("summary","")).lower()
    return any(i in combined for i in STALE_INDICATORS)

# ── Session state ──────────────────────────────────────────────────────────────
defaults = {
    "product_name": DEFAULT_PRODUCT_NAME,
    "product_description": DEFAULT_PRODUCT_DESCRIPTION,
    "product_buyer": DEFAULT_PRODUCT_BUYER,
    "product_url": DEFAULT_PRODUCT_URL,
    "search_queries": DEFAULT_SEARCH_QUERIES,
    "product_saved": False,
    "community_posts": [],
    "community_last_run": None,
    "competitor_products": [],
    "competitor_last_run": None,
    "activity_log": [],
}
for key, val in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = val

# ── API helpers ────────────────────────────────────────────────────────────────
def get_client():
    api_key = st.secrets.get("ANTHROPIC_API_KEY", "")
    if not api_key:
        st.error("ANTHROPIC_API_KEY not found in Streamlit secrets. Add it in your app settings.")
        st.stop()
    return anthropic.Anthropic(api_key=api_key)

def build_community_prompt():
    return f"""You are helping market {st.session_state.product_name}, a product for {st.session_state.product_buyer}.

Product facts:
- Name: {st.session_state.product_name}
- What it does: {st.session_state.product_description}
- Target buyer: {st.session_state.product_buyer}
- URL: {st.session_state.product_url}

Community engagement rules:
1. Write like someone who understands small business operations and knows this space well — not an expert, not an operator. A knowledgeable peer.
   Good: "This is a pretty common growing pain. Here's what tends to work..."
   Bad: "The optimal approach is..." or "I run one of these and what I do is..."
2. Solve their problem FIRST. Every response must genuinely help, even without a product mention.
3. Only mention {st.session_state.product_name} if it directly and naturally solves what they're asking. If it's a stretch, don't mention it.
4. Never pitch. If you mention it: "I actually put something together for this — it's called {st.session_state.product_name} ({st.session_state.product_url})" — casual, peer-to-peer.
5. Match the forum tone: direct, practical. Real people say "I think" and "in my experience."
6. Always include the URL when mentioning the product: {st.session_state.product_url}"""

def build_competitor_prompt():
    return f"""You are a competitive intelligence researcher for {st.session_state.product_name}.

Product: {st.session_state.product_description}
Target buyer: {st.session_state.product_buyer}
URL: {st.session_state.product_url}

Your job is to find competing or adjacent products. Search Etsy, Gumroad, GitHub, Product Hunt, and the broader web.

For each product found, analyze:
- threat: "Direct" (same problem, same buyer), "Adjacent" (overlapping but different scope), or "Reference" (worth knowing, not a real threat)
- price: string (e.g. "$15", "Free", "$9/mo", "Unknown")
- platform: string (e.g. "Etsy", "Gumroad", "GitHub", "SaaS")
- gaps: array of strings — feature gaps visible from listings or reviews
- strengths: array of strings — what they do well
- notes: one sentence strategic observation"""

def get_search_queries():
    return [q.strip() for q in st.session_state.search_queries.strip().split("\n") if q.strip()]

def get_competitor_queries():
    name = st.session_state.product_name
    desc = st.session_state.product_description[:60] if st.session_state.product_description else "management tool"
    return [
        f"Etsy {name} {desc} template spreadsheet 2025",
        f"Gumroad {desc} tool template product",
        f"GitHub {desc} open source software",
        f"{desc} software app SaaS 2025",
        f"Product Hunt {desc} management tool",
        f"Etsy spreadsheet {desc} tracking template",
        f"{name} alternative competitor {desc}",
        f"{desc} tool product comparison 2025",
    ]

def search_community_posts(client, query):
    try:
        response = client.messages.create(
            model="claude-opus-4-5",
            max_tokens=1000,
            system="""You are a community research assistant scanning forums and discussion boards.
Search Reddit, manufacturer forums, and any relevant online communities.

Return a JSON array of up to 3 posts. Each object must have:
- title: string
- source: string (e.g. "r/3Dprinting", "Prusa Forum")
- url: string (direct URL or forum homepage)
- summary: string (2-3 sentences on what the person is struggling with)
- age: string (e.g. "2 days ago", "1 week ago" — be specific)

Prioritize posts from the last 48 hours.
Return ONLY a valid JSON array. No markdown, no explanation.""",
            messages=[{"role": "user", "content": f"Search communities for: {query}"}],
            tools=[{"type": "web_search_20250305", "name": "web_search"}],
        )
        full_text = "".join(b.text for b in response.content if hasattr(b, "text"))
        start, end = full_text.find("["), full_text.rfind("]") + 1
        if start >= 0 and end > start:
            return json.loads(full_text[start:end])
    except Exception as e:
        st.warning(f"Search error: {e}")
    return []

def score_and_draft_post(client, post):
    try:
        response = client.messages.create(
            model="claude-opus-4-5",
            max_tokens=1000,
            system=build_community_prompt() + """

Analyze this post and return JSON only:
- opportunity: "High", "Medium", or "Low"
  High = directly struggling with a problem this product solves
  Medium = adjacent problem, could help but not perfect fit
  Low = general or tangential
- reason: one sentence explaining the score
- productFit: true or false
- draft: complete forum reply, peer voice. Mention the product only if productFit is true, only after genuinely helping.

Return ONLY valid JSON. No markdown.""",
            messages=[{"role": "user", "content": f'Post: "{post["title"]}"\nSource: {post.get("source","")}\nContext: {post["summary"]}'}],
        )
        full_text = "".join(b.text for b in response.content if hasattr(b, "text"))
        start, end = full_text.find("{"), full_text.rfind("}") + 1
        if start >= 0 and end > start:
            return json.loads(full_text[start:end])
    except Exception as e:
        st.warning(f"Scoring error: {e}")
    return {"opportunity": "Low", "reason": "Could not analyze.", "productFit": False, "draft": ""}

def search_competitors(client, query):
    try:
        response = client.messages.create(
            model="claude-opus-4-5",
            max_tokens=1000,
            system="""You are a competitive intelligence researcher.
Search Etsy, Gumroad, GitHub, Product Hunt, and the broader web for competing products.

Return a JSON array of up to 3 products. Each object must have:
- name: string
- platform: string (e.g. "Etsy", "Gumroad", "GitHub")
- url: string
- description: string (2-3 sentences)
- price: string (e.g. "$15", "Free", "Unknown")
- seller: string

Return ONLY a valid JSON array. No markdown.""",
            messages=[{"role": "user", "content": f"Search for competing products: {query}"}],
            tools=[{"type": "web_search_20250305", "name": "web_search"}],
        )
        full_text = "".join(b.text for b in response.content if hasattr(b, "text"))
        start, end = full_text.find("["), full_text.rfind("]") + 1
        if start >= 0 and end > start:
            return json.loads(full_text[start:end])
    except Exception as e:
        st.warning(f"Competitor search error: {e}")
    return []

def analyze_competitor(client, product):
    try:
        response = client.messages.create(
            model="claude-opus-4-5",
            max_tokens=1000,
            system=build_competitor_prompt() + """

Analyze this product and return JSON only:
- threat: "Direct", "Adjacent", or "Reference"
- price: string
- platform: string
- gaps: array of up to 3 feature gap strings
- strengths: array of up to 3 strength strings
- notes: one sentence strategic observation

Return ONLY valid JSON. No markdown.""",
            messages=[{"role": "user", "content": f'Product: "{product["name"]}"\nPlatform: {product.get("platform","")}\nDescription: {product["description"]}\nPrice: {product.get("price","Unknown")}'}],
        )
        full_text = "".join(b.text for b in response.content if hasattr(b, "text"))
        start, end = full_text.find("{"), full_text.rfind("}") + 1
        if start >= 0 and end > start:
            return json.loads(full_text[start:end])
    except Exception as e:
        st.warning(f"Competitor analysis error: {e}")
    return {"threat": "Reference", "gaps": [], "strengths": [], "notes": "Could not analyze."}


# ══════════════════════════════════════════════════════════════════════════════
# PRODUCT SETUP — above the tabs
# ══════════════════════════════════════════════════════════════════════════════

st.markdown("### 📡 Community Scanner")

with st.expander("⚙️ Product Setup — click to edit", expanded=not st.session_state.product_saved):
    st.caption("Fill in your product details once. All tabs use this information. Change it any time to scan for a different product.")
    st.write("")

    col1, col2 = st.columns(2)
    with col1:
        name_input = st.text_input(
            "Product name",
            value=st.session_state.product_name,
            placeholder="e.g. Offset3D",
            key="name_input"
        )
        buyer_input = st.text_input(
            "Who it's for",
            value=st.session_state.product_buyer,
            placeholder="e.g. 3D print farm operators with 1-20 printers",
            key="buyer_input"
        )
    with col2:
        url_input = st.text_input(
            "Your URL",
            value=st.session_state.product_url,
            placeholder="e.g. offsetos.com/offset3D",
            key="url_input"
        )
        desc_input = st.text_area(
            "What it does",
            value=st.session_state.product_description,
            placeholder="e.g. Handles order management, job queue tracking, filament inventory, maintenance scheduling, and a business dashboard. One-time purchase, Excel-based, no subscription.",
            height=100,
            key="desc_input"
        )

    st.write("")
    st.markdown("**Search queries** — one per line. These are the phrases the scanner searches for. Write them the way your customers talk about their problem.")
    queries_input = st.text_area(
        "Search queries",
        value=st.session_state.search_queries,
        height=160,
        key="queries_input",
        label_visibility="collapsed"
    )

    st.write("")
    if st.button("💾 Save Product Details", key="save_product"):
        if name_input and desc_input:
            st.session_state.product_name = name_input
            st.session_state.product_description = desc_input
            st.session_state.product_buyer = buyer_input
            st.session_state.product_url = url_input
            st.session_state.search_queries = queries_input
            st.session_state.product_saved = True
            # Clear previous scan results when product changes
            st.session_state.community_posts = []
            st.session_state.competitor_products = []
            st.success(f"Saved. Scanner is now configured for {name_input}.")
            st.rerun()
        else:
            st.warning("Please add at least a product name and description.")

if st.session_state.product_saved:
    st.caption(f"Scanning for: **{st.session_state.product_name}** · {st.session_state.product_url}")

st.divider()

# Guard: don't show tabs until product is configured
if not st.session_state.product_saved:
    st.markdown("""
    <div style="text-align:center;padding:3rem 2rem;color:#444c56">
        <div style="font-size:2rem;margin-bottom:1rem">⚙️</div>
        <div style="font-size:0.95rem;color:#6e7681;margin-bottom:0.4rem">Set up your product above to get started</div>
        <div style="font-size:0.82rem">Fill in the details and click Save — takes about 2 minutes</div>
    </div>
    """, unsafe_allow_html=True)
    st.stop()


# ══════════════════════════════════════════════════════════════════════════════
# TABS
# ══════════════════════════════════════════════════════════════════════════════

tab1, tab3 = st.tabs(["📡 Community Scanner", "📝 Activity Log"])
# tab2 (Competitor Detector) hidden — documented in Module 2


# ══════════════════════════════════════════════════════════════════════════════
# TAB 1 — COMMUNITY SCANNER
# ══════════════════════════════════════════════════════════════════════════════
with tab1:
    col_title, col_btn = st.columns([4, 1])
    with col_title:
        st.markdown("**Find posts where you can add value and mention your product organically.**")
    with col_btn:
        run_community = st.button("▶ RUN SCAN", key="run_community", use_container_width=True)

    if run_community:
        queries = get_search_queries()
        if not queries:
            st.warning("Add at least one search query in the Product Setup section above.")
        else:
            client = get_client()
            all_posts = []
            seen = set()
            progress_bar = st.progress(0, text="Starting scan...")

            for i, query in enumerate(queries):
                progress_bar.progress(
                    int((i / len(queries)) * 50),
                    text=f"Scanning communities... ({i + 1}/{len(queries)})"
                )
                found = search_community_posts(client, query)
                for post in found:
                    key = post.get("title", "").lower().strip()
                    if key and key not in seen:
                        seen.add(key)
                        all_posts.append(post)
                time.sleep(0.3)

            if not all_posts:
                progress_bar.empty()
                st.warning("No posts found. Try adjusting your search queries or try again in a few minutes.")
            else:
                scored = []
                for i, post in enumerate(all_posts):
                    progress_bar.progress(
                        50 + int((i / len(all_posts)) * 50),
                        text=f"Drafting responses... ({i + 1}/{len(all_posts)})"
                    )
                    analysis = score_and_draft_post(client, post)
                    scored.append({**post, **analysis, "id": i, "stale": is_stale(post)})
                    time.sleep(0.2)

                order = {"High": 0, "Medium": 1, "Low": 2}
                scored.sort(key=lambda x: (order.get(x.get("opportunity", "Low"), 2), 1 if x.get("stale") else 0))
                st.session_state.community_posts = scored
                st.session_state.community_last_run = time.strftime("%B %d, %Y at %I:%M %p")
                progress_bar.empty()
                st.rerun()

    if st.session_state.community_posts:
        posts = st.session_state.community_posts
        fresh = [p for p in posts if not p.get("stale")]
        stale = [p for p in posts if p.get("stale")]

        c1, c2, c3, c4, c5 = st.columns(5)
        with c1:
            st.markdown(f'<div class="stat-number">{len(fresh)}</div><div class="stat-label">FRESH POSTS</div>', unsafe_allow_html=True)
        with c2:
            st.markdown(f'<div class="stat-number" style="color:#22c55e">{sum(1 for p in fresh if p.get("opportunity")=="High")}</div><div class="stat-label">HIGH OPP</div>', unsafe_allow_html=True)
        with c3:
            st.markdown(f'<div class="stat-number" style="color:#f59e0b">{sum(1 for p in fresh if p.get("opportunity")=="Medium")}</div><div class="stat-label">MEDIUM OPP</div>', unsafe_allow_html=True)
        with c4:
            st.markdown(f'<div class="stat-number" style="color:#388bfd">{sum(1 for p in fresh if p.get("productFit"))}</div><div class="stat-label">PRODUCT FITS</div>', unsafe_allow_html=True)
        with c5:
            st.markdown(f'<div class="stat-number" style="color:#444c56">{len(stale)}</div><div class="stat-label">FILTERED OLD</div>', unsafe_allow_html=True)

        if st.session_state.community_last_run:
            st.caption(f"Last run: {st.session_state.community_last_run}")

        st.divider()

        filter_opt = st.radio("Filter:", ["All", "High", "Medium", "Low"], horizontal=True, label_visibility="collapsed", key="community_filter")
        display = fresh if filter_opt == "All" else [p for p in fresh if p.get("opportunity") == filter_opt]
        st.markdown(f"**{len(display)} posts** · {len(stale)} older post(s) filtered")
        st.write("")

        for post in display:
            opp = post.get("opportunity", "Low")
            badge_label = {"High": "🎯 High", "Medium": "◎ Medium", "Low": "· Low"}.get(opp, opp)
            product_fit = post.get("productFit", False)

            with st.expander(post.get("title", "Untitled"), expanded=False):
                badges = f'<span class="badge badge-{opp.lower()}">{badge_label}</span>'
                badges += f'<span class="source">{post.get("source","")}</span>'
                if product_fit:
                    badges += ' &nbsp;<span class="badge badge-product">↗ PRODUCT FIT</span>'
                badges += f'&nbsp;&nbsp;<span style="color:#444c56;font-size:0.78rem">{post.get("age","")}</span>'
                st.markdown(badges, unsafe_allow_html=True)
                st.markdown(f'<div class="reason-text">{post.get("reason","")}</div>', unsafe_allow_html=True)
                st.markdown(f'<div class="summary-text"><strong style="color:#444c56;font-size:0.72rem">CONTEXT &nbsp;</strong>{post.get("summary","")}</div>', unsafe_allow_html=True)

                url = post.get("url", "")
                if url and url not in ["", "https://reddit.com"]:
                    st.markdown(f"[→ View post]({url})")

                st.markdown("---")
                st.markdown("**Suggested response** — includes product mention" if product_fit else "**Suggested response** — helpful only, no pitch")
                draft = post.get("draft", "No draft generated.")
                st.text_area("draft", value=draft, height=220, key=f"cdraft_{post.get('id',0)}", label_visibility="collapsed")

                if st.button("+ Log this response", key=f"log_{post.get('id',0)}"):
                    st.session_state.activity_log.append({
                        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                        "platform": post.get("source", ""),
                        "title": post.get("title", ""),
                        "url": post.get("url", ""),
                        "notes": "",
                        "status": "Drafted",
                    })
                    st.success("Added to Activity Log.")

                st.caption("Review and edit before posting. You own every reply.")

        if stale:
            st.write("")
            if st.checkbox(f"Show {len(stale)} older post(s)"):
                for post in stale:
                    with st.expander(f"⚠ {post.get('title','')}", expanded=False):
                        st.markdown(f'<div class="stale-warning">⚠ May be older than 48 hours ({post.get("age","unknown")})</div>', unsafe_allow_html=True)
                        st.markdown(f'<div class="summary-text">{post.get("summary","")}</div>', unsafe_allow_html=True)
                        url = post.get("url","")
                        if url and url not in ["", "https://reddit.com"]:
                            st.markdown(f"[→ View post]({url})")
                        draft = post.get("draft","")
                        st.text_area("draft", value=draft, height=180, key=f"sdraft_{post.get('id',0)}", label_visibility="collapsed")
                        st.caption("Verify post date before using.")
    else:
        st.markdown("""
        <div style="text-align:center;padding:3rem 2rem;color:#444c56">
            <div style="font-size:2rem;margin-bottom:1rem">📡</div>
            <div style="font-size:0.95rem;color:#6e7681;margin-bottom:0.4rem">No posts loaded yet</div>
            <div style="font-size:0.82rem">Hit RUN SCAN to search online communities for response opportunities</div>
        </div>
        """, unsafe_allow_html=True)


# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — COMPETITOR DETECTOR (hidden — Module 2)
# ══════════════════════════════════════════════════════════════════════════════
if False:  # hidden until Module 2 — change to 'with tab2:' to restore
  if True:
    col_title, col_btn = st.columns([4, 1])
    with col_title:
        st.markdown("**Find competing and adjacent products across Etsy, Gumroad, GitHub, and the web.**")
    with col_btn:
        run_competitor = st.button("▶ RUN SCAN", key="run_competitor", use_container_width=True)

    if run_competitor:
        client = get_client()
        all_products = []
        seen = set()
        queries = get_competitor_queries()
        progress_bar = st.progress(0, text="Scanning for competitors...")

        for i, query in enumerate(queries):
            progress_bar.progress(
                int((i / len(queries)) * 50),
                text=f"Searching... ({i + 1}/{len(queries)})"
            )
            found = search_competitors(client, query)
            for product in found:
                key = product.get("name", "").lower().strip()
                if key and key not in seen:
                    seen.add(key)
                    all_products.append(product)
            time.sleep(0.3)

        if not all_products:
            progress_bar.empty()
            st.warning("No competing products found. Try again in a few minutes.")
        else:
            analyzed = []
            for i, product in enumerate(all_products):
                progress_bar.progress(
                    50 + int((i / len(all_products)) * 50),
                    text=f"Analyzing... ({i + 1}/{len(all_products)})"
                )
                analysis = analyze_competitor(client, product)
                analyzed.append({**product, **analysis, "id": i})
                time.sleep(0.2)

            threat_order = {"Direct": 0, "Adjacent": 1, "Reference": 2}
            analyzed.sort(key=lambda x: threat_order.get(x.get("threat", "Reference"), 2))
            st.session_state.competitor_products = analyzed
            st.session_state.competitor_last_run = time.strftime("%B %d, %Y at %I:%M %p")
            progress_bar.empty()
            st.rerun()

    if st.session_state.competitor_products:
        products = st.session_state.competitor_products
        direct = [p for p in products if p.get("threat") == "Direct"]
        adjacent = [p for p in products if p.get("threat") == "Adjacent"]
        reference = [p for p in products if p.get("threat") == "Reference"]

        c1, c2, c3, c4 = st.columns(4)
        with c1:
            st.markdown(f'<div class="stat-number">{len(products)}</div><div class="stat-label">FOUND</div>', unsafe_allow_html=True)
        with c2:
            st.markdown(f'<div class="stat-number" style="color:#f85149">{len(direct)}</div><div class="stat-label">DIRECT</div>', unsafe_allow_html=True)
        with c3:
            st.markdown(f'<div class="stat-number" style="color:#f59e0b">{len(adjacent)}</div><div class="stat-label">ADJACENT</div>', unsafe_allow_html=True)
        with c4:
            st.markdown(f'<div class="stat-number" style="color:#444c56">{len(reference)}</div><div class="stat-label">REFERENCE</div>', unsafe_allow_html=True)

        if st.session_state.competitor_last_run:
            st.caption(f"Last run: {st.session_state.competitor_last_run}")

        st.divider()

        filter_opt = st.radio("Filter:", ["All", "Direct", "Adjacent", "Reference"], horizontal=True, label_visibility="collapsed", key="comp_filter")
        display = products if filter_opt == "All" else [p for p in products if p.get("threat") == filter_opt]
        st.markdown(f"**{len(display)} products**")
        st.write("")

        for product in display:
            threat = product.get("threat", "Reference")
            threat_badge = {"Direct": "🔴 Direct", "Adjacent": "🟡 Adjacent", "Reference": "⚪ Reference"}.get(threat, threat)
            badge_class = {"Direct": "badge-direct", "Adjacent": "badge-adjacent", "Reference": "badge-reference"}.get(threat, "badge-reference")

            with st.expander(f"{product.get('name','Unknown')} — {product.get('platform','')} — {product.get('price','')}", expanded=False):
                badges = f'<span class="badge {badge_class}">{threat_badge}</span>'
                badges += f'<span class="source">{product.get("platform","")} · {product.get("seller","")}</span>'
                st.markdown(badges, unsafe_allow_html=True)
                st.markdown(f'<div class="summary-text"><strong style="color:#444c56;font-size:0.72rem">DESCRIPTION &nbsp;</strong>{product.get("description","")}</div>', unsafe_allow_html=True)
                st.markdown(f'<div class="reason-text">{product.get("notes","")}</div>', unsafe_allow_html=True)

                url = product.get("url","")
                if url:
                    st.markdown(f"[→ View listing]({url})")

                col_gaps, col_strengths = st.columns(2)
                with col_gaps:
                    gaps = product.get("gaps", [])
                    if gaps:
                        st.markdown("**Their gaps:**")
                        for gap in gaps:
                            st.markdown(f"- {gap}")
                with col_strengths:
                    strengths = product.get("strengths", [])
                    if strengths:
                        st.markdown("**Their strengths:**")
                        for s in strengths:
                            st.markdown(f"- {s}")
    else:
        st.markdown("""
        <div style="text-align:center;padding:3rem 2rem;color:#444c56">
            <div style="font-size:2rem;margin-bottom:1rem">🔍</div>
            <div style="font-size:0.95rem;color:#6e7681;margin-bottom:0.4rem">No competitors loaded yet</div>
            <div style="font-size:0.82rem">Hit RUN SCAN to search Etsy, Gumroad, GitHub, and the broader web</div>
        </div>
        """, unsafe_allow_html=True)


# ══════════════════════════════════════════════════════════════════════════════
# TAB 3 — ACTIVITY LOG
# ══════════════════════════════════════════════════════════════════════════════
with tab3:
    st.markdown("**Track where you've engaged. One entry per response posted.**")
    st.write("")

    with st.expander("➕ Add Entry", expanded=len(st.session_state.activity_log) == 0):
        col1, col2 = st.columns(2)
        with col1:
            log_platform = st.text_input("Platform / Community", placeholder="e.g. r/3dprintingbusiness", key="log_platform")
            log_url = st.text_input("Post URL", placeholder="https://...", key="log_url")
        with col2:
            log_title = st.text_input("Post Title", placeholder="What was the post about?", key="log_title")
            log_status = st.selectbox("Status", ["Posted", "Drafted", "Skipped"], key="log_status")
        log_notes = st.text_input("Notes", placeholder="Optional — what did you say, any product mention?", key="log_notes")

        if st.button("Add to Log", key="add_log"):
            if log_platform or log_title:
                st.session_state.activity_log.append({
                    "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                    "platform": log_platform,
                    "title": log_title,
                    "url": log_url,
                    "notes": log_notes,
                    "status": log_status,
                })
                st.success("Entry added.")
                st.rerun()
            else:
                st.warning("Add at least a platform or title.")

    if st.session_state.activity_log:
        log = list(reversed(st.session_state.activity_log))
        total = len(log)
        posted = sum(1 for e in log if e.get("status") == "Posted")
        drafted = sum(1 for e in log if e.get("status") == "Drafted")

        c1, c2, c3 = st.columns(3)
        with c1:
            st.markdown(f'<div class="stat-number">{total}</div><div class="stat-label">TOTAL ENTRIES</div>', unsafe_allow_html=True)
        with c2:
            st.markdown(f'<div class="stat-number" style="color:#22c55e">{posted}</div><div class="stat-label">POSTED</div>', unsafe_allow_html=True)
        with c3:
            st.markdown(f'<div class="stat-number" style="color:#f59e0b">{drafted}</div><div class="stat-label">DRAFTED</div>', unsafe_allow_html=True)

        st.divider()

        if st.button("⬇ Export CSV"):
            output = io.StringIO()
            writer = csv.DictWriter(output, fieldnames=["date","platform","title","url","status","notes"])
            writer.writeheader()
            writer.writerows(st.session_state.activity_log)
            st.download_button(
                label="Download activity_log.csv",
                data=output.getvalue(),
                file_name=f"activity_log_{datetime.now().strftime('%Y%m%d')}.csv",
                mime="text/csv",
            )

        st.write("")

        for i, entry in enumerate(log):
            status_color = {"Posted": "#22c55e", "Drafted": "#f59e0b", "Skipped": "#444c56"}.get(entry.get("status"), "#444c56")
            with st.expander(f"{entry.get('date','')} · {entry.get('platform','')} · {entry.get('title','')[:60]}", expanded=False):
                col1, col2 = st.columns([3,1])
                with col1:
                    url = entry.get("url","")
                    if url:
                        st.markdown(f"[→ View post]({url})")
                    if entry.get("notes"):
                        st.markdown(f'<div class="reason-text">{entry.get("notes")}</div>', unsafe_allow_html=True)
                with col2:
                    st.markdown(f'<span style="color:{status_color};font-weight:600;font-size:0.85rem">{entry.get("status","")}</span>', unsafe_allow_html=True)

                if st.button("🗑 Remove", key=f"remove_{i}"):
                    actual_index = len(st.session_state.activity_log) - 1 - i
                    st.session_state.activity_log.pop(actual_index)
                    st.rerun()
    else:
        st.markdown("""
        <div style="text-align:center;padding:3rem 2rem;color:#444c56">
            <div style="font-size:2rem;margin-bottom:1rem">📝</div>
            <div style="font-size:0.95rem;color:#6e7681;margin-bottom:0.4rem">No activity logged yet</div>
            <div style="font-size:0.82rem">Add an entry above, or use the Log button on any scanner response</div>
        </div>
        """, unsafe_allow_html=True)

# ── Footer ─────────────────────────────────────────────────────────────────────
st.divider()
st.caption("Community Scanner · Citizen Dev Series · Manual review required before every post.")
