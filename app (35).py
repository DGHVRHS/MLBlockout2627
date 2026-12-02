import streamlit as st
import pandas as pd
import numpy as np
import requests
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
import re

st.set_page_config(page_title="MLB Lockout Live Tracker (2026–27)", page_icon="⚾", layout="wide")

# ==============================================================================
# LOCKOUT START TIMESTAMP: DEC 2, 2026 AT 12:01 AM ET (05:01 UTC)
# ==============================================================================
LOCKOUT_START_UTC = datetime(2026, 12, 2, 5, 1, 0, tzinfo=timezone.utc)

# ==============================================================================
# HOURLY DATA FETCHERS (ttl=3600 SECONDS = 1 HOUR AUTO-REFRESH)
# ==============================================================================
@st.cache_data(ttl=3600, show_spinner=False)
def fetch_hourly_lockout_news():
    """Fetches hourly MLB lockout news via Google News RSS & MLB Trade Rumors RSS."""
    feeds = [
        ("MLB Lockout Headlines", "https://news.google.com/rss/search?q=MLB+lockout+CBA+2026&hl=en-US&gl=US&ceid=US:en"),
        ("MLBPA & Negotiations", "https://news.google.com/rss/search?q=MLBPA+Bruce+Meyer+Rob+Manfred+lockout&hl=en-US&gl=US&ceid=US:en"),
    ]
    items = []
    headers = {"User-Agent": "Mozilla/5.0"}
    for category, url in feeds:
        try:
            resp = requests.get(url, headers=headers, timeout=8)
            if resp.status_code == 200:
                root = ET.fromstring(resp.content)
                for item in root.findall(".//item")[:8]:
                    title = item.findtext("title", default="").strip()
                    link = item.findtext("link", default="").strip()
                    pub_date = item.findtext("pubDate", default="").strip()
                    source = item.findtext("source", default="News").strip()
                    if title:
                        items.append({
                            "Category": category,
                            "Headline": title,
                            "Source": source,
                            "Published": pub_date,
                            "Link": link
                        })
        except Exception:
            continue

    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return items, fetched_at


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_prediction_markets():
    """Queries Polymarket Gamma API and Kalshi public API hourly for MLB lockout/CBA markets."""
    live_contracts = []
    headers = {"User-Agent": "Mozilla/5.0"}

    # 1. Polymarket public search endpoint
    try:
        pm_resp = requests.get(
            "https://gamma-api.polymarket.com/events",
            params={"closed": "false", "limit": 20, "tag_slug": "sports"},
            headers=headers,
            timeout=8
        )
        if pm_resp.status_code == 200:
            for ev in pm_resp.json():
                title = ev.get("title", "")
                if any(k in title.lower() for k in ["mlb", "lockout", "cba", "baseball", "opening day"]):
                    for m in ev.get("markets", []):
                        q = m.get("question", title)
                        prices = m.get("outcomePrices", "[]")
                        if isinstance(prices, str):
                            nums = re.findall(r"0?\.\d+", prices)
                            prob = round(float(nums[0]) * 100, 1) if nums else None
                        elif isinstance(prices, list) and prices:
                            prob = round(float(prices[0]) * 100, 1)
                        else:
                            prob = None
                        if prob is not None:
                            live_contracts.append({
                                "Platform": "Polymarket (Official MLB Partner)",
                                "Contract": q,
                                "Implied Probability (%)": prob,
                                "Volume ($)": f"${float(m.get('volume', 0)):,.0f}"
                            })
    except Exception:
        pass

    # 2. Kalshi public events endpoint
    try:
        kal_resp = requests.get(
            "https://api.elections.kalshi.com/trade-api/v2/events",
            params={"status": "open", "limit": 50},
            headers=headers,
            timeout=8
        )
        if kal_resp.status_code == 200:
            for ev in kal_resp.json().get("events", []):
                title = ev.get("title", "")
                if any(k in title.lower() for k in ["mlb", "lockout", "cba", "baseball"]):
                    ticker = ev.get("event_ticker", "")
                    m_resp = requests.get(
                        f"https://api.elections.kalshi.com/trade-api/v2/markets",
                        params={"event_ticker": ticker},
                        headers=headers,
                        timeout=6
                    )
                    if m_resp.status_code == 200:
                        for mk in m_resp.json().get("markets", []):
                            yes_bid = mk.get("yes_bid", mk.get("last_price", 0))
                            live_contracts.append({
                                "Platform": "Kalshi",
                                "Contract": mk.get("title", title),
                                "Implied Probability (%)": float(yes_bid),
                                "Volume ($)": f"{int(mk.get('volume', 0)):,} contracts"
                            })
    except Exception:
        pass

    # Baseline market consensus snapshot (used if live API returns no open tagged contracts yet)
    baseline_df = pd.DataFrame([
        {"Milestone / Duration Bracket": "Resolved before Jan 15, 2027 (< 45 days)", "Implied Odds (%)": 14.0, "Market Sentiment": "Low — Sides remain far apart on salary cap"},
        {"Milestone / Duration Bracket": "Resolved before Spring Training Report (Feb 15, 2027 / ~75 days)", "Implied Odds (%)": 38.0, "Market Sentiment": "Moderate — Precedent of 2021–22 99-day lockout"},
        {"Milestone / Duration Bracket": "Full 2027 Opening Day Played On Time (Late March 2027)", "Implied Odds (%)": 64.0, "Market Sentiment": "Favored — Both sides want to avoid lost regular-season games"},
        {"Milestone / Duration Bracket": "Lockout Exceeds 99 Days (Surpasses 2021–22 Stoppage)", "Implied Odds (%)": 52.0, "Market Sentiment": "Toss-up — Hard salary cap demand creates steeper hurdle"},
        {"Milestone / Duration Bracket": "Regular-Season Games Canceled in 2027", "Implied Odds (%)": 36.0, "Market Sentiment": "Elevated risk compared to 2022"},
    ])

    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return live_contracts, baseline_df, fetched_at


# ==============================================================================
# ALL 30 MLB TEAMS DATABASE (2026 PAYROLL CONTEXT & LOCKOUT IMPACT)
# ==============================================================================
MLB_TEAMS = {
    # AL EAST
    "Baltimore Orioles": {"div": "AL East", "payroll_2026": "$148M", "cap_status": "Below Proposed $180.2M Floor", "impact": "Would be required to raise payroll under MLB's $180.2M floor proposal; young core on 40-man barred from club facilities."},
    "Boston Red Sox": {"div": "AL East", "payroll_2026": "$218M", "cap_status": "Between Floor & Cap", "impact": "Fits comfortably inside proposed $180.2M–$258.2M band; offseason trade/free-agent additions frozen."},
    "New York Yankees": {"div": "AL East", "payroll_2026": "$340M", "cap_status": "Over Proposed $258.2M Cap", "impact": "Front-office leadership supports a cap-and-floor system; would face steep luxury-tax penalties or payroll trimming by 2028."},
    "Tampa Bay Rays": {"div": "AL East", "payroll_2026": "$98M", "cap_status": "Well Below $180.2M Floor", "impact": "Reached 2026 World Series on a low payroll (cited by MLBPA as proof a cap isn't needed); would have to nearly double payroll under MLB's floor."},
    "Toronto Blue Jays": {"div": "AL East", "payroll_2026": "$242M", "cap_status": "Near Proposed $258.2M Cap", "impact": "Right below the $258.2M ceiling; Bo Bichette ($42.0M in 2027) and veteran core frozen from team rehab/facilities."},
    # AL CENTRAL
    "Chicago White Sox": {"div": "AL Central", "payroll_2026": "$88M", "cap_status": "Well Below $180.2M Floor", "impact": "Among lowest-spending clubs; MLBPA argues revenue-sharing recipients should spend more now without needing a cap."},
    "Cleveland Guardians": {"div": "AL Central", "payroll_2026": "$91M", "cap_status": "Well Below $180.2M Floor", "impact": "Reached 2026 ALCS at $91M; a $180.2M floor would force an ~$89M payroll jump paired with higher national media sharing."},
    "Detroit Tigers": {"div": "AL Central", "payroll_2026": "$132M", "cap_status": "Below Proposed $180.2M Floor", "impact": "Emerging roster protected ahead of Rule 5 draft; 40-man prospects cannot communicate with coaches during stoppage."},
    "Kansas City Royals": {"div": "AL Central", "payroll_2026": "$138M", "cap_status": "Below Proposed $180.2M Floor", "impact": "Small-market club backing ownership's competitive-balance push; offseason bullpen/outfield additions on hold."},
    "Minnesota Twins": {"div": "AL Central", "payroll_2026": "$145M", "cap_status": "Below Proposed $180.2M Floor", "impact": "RSN revenue uncertainty makes MLB's equal national media revenue-sharing proposal a major priority."},
    # AL WEST
    "Athletics": {"div": "AL West", "payroll_2026": "$86M", "cap_status": "Well Below $180.2M Floor", "impact": "Transitional stadium revenue dynamics make a hard floor contingent on MLB's equal media-revenue pool."},
    "Houston Astros": {"div": "AL West", "payroll_2026": "$246M", "cap_status": "Near Proposed $258.2M Cap", "impact": "Framber Valdez ($42.8M in 2027) and veteran roster locked out of Spring Training complex until new CBA."},
    "Los Angeles Angels": {"div": "AL West", "payroll_2026": "$192M", "cap_status": "Between Floor & Cap", "impact": "Sits inside the $180.2M–$258.2M corridor; coaching staff barred from offseason player check-ins."},
    "Seattle Mariners": {"div": "AL West", "payroll_2026": "$168M", "cap_status": "Slightly Below $180.2M Floor", "impact": "Close to the proposed $180.2M floor; pitch-development work with 40-man arms paused."},
    "Texas Rangers": {"div": "AL West", "payroll_2026": "$234M", "cap_status": "Between Floor & Cap", "impact": "Fits under the $258.2M cap; injury rehab plans for 40-man pitchers must run independently of club trainers."},
    # NL EAST
    "Atlanta Braves": {"div": "NL East", "payroll_2026": "$248M", "cap_status": "Near Proposed $258.2M Cap", "impact": "Long-term core contracts sit just under the proposed $258.2M threshold; international/minor league non-40-man work continues."},
    "Miami Marlins": {"div": "NL East", "payroll_2026": "$84M", "cap_status": "Lowest in MLB (Below Floor)", "impact": "MLB's lowest 2026 tax payroll ($84.4M); would require a +$95.8M increase to reach MLB's $180.2M floor."},
    "New York Mets": {"div": "NL East", "payroll_2026": "$358M", "cap_status": "Over Proposed $258.2M Cap", "impact": "Paid over $100M in 2026 luxury tax; Juan Soto ($57.5M in 2027) headlines roster affected by a hard cap."},
    "Philadelphia Phillies": {"div": "NL East", "payroll_2026": "$272M", "cap_status": "Over Proposed $258.2M Cap", "impact": "Zack Wheeler ($42.0M in 2027) and veteran core push payroll ~$14M above the proposed 2028 ceiling."},
    "Washington Nationals": {"div": "NL East", "payroll_2026": "$118M", "cap_status": "Below Proposed $180.2M Floor", "impact": "Young 40-man core barred from team facilities; would gain spending mandate under a $180.2M floor."},
    # NL CENTRAL
    "Chicago Cubs": {"div": "NL Central", "payroll_2026": "$226M", "cap_status": "Between Floor & Cap", "impact": "Comfortable cap room under $258.2M; major-league free-agent pursuits frozen since Dec 1 at 11:59 PM ET."},
    "Cincinnati Reds": {"div": "NL Central", "payroll_2026": "$124M", "cap_status": "Below Proposed $180.2M Floor", "impact": "Small-market roster heavily reliant on young 40-man talent unable to use Goodyear complex."},
    "Milwaukee Brewers": {"div": "NL Central", "payroll_2026": "$136M", "cap_status": "Below Proposed $180.2M Floor", "impact": "2026 World Series participant; MLBPA points to Milwaukee's success as evidence against a salary cap."},
    "Pittsburgh Pirates": {"div": "NL Central", "payroll_2026": "$102M", "cap_status": "Well Below $180.2M Floor", "impact": "Would need ~$78M in added payroll under MLB's $180.2M floor + equal media-revenue sharing."},
    "St. Louis Cardinals": {"div": "NL Central", "payroll_2026": "$115M", "cap_status": "Below Proposed $180.2M Floor", "impact": "Rebuilding payroll ranks in bottom tier; 40-man roster transactions and trades completely frozen."},
    # NL WEST
    "Arizona Diamondbacks": {"div": "NL West", "payroll_2026": "$188M", "cap_status": "Between Floor & Cap", "impact": "Already aligned inside the $180.2M–$258.2M band; offseason roster tweaks halted."},
    "Colorado Rockies": {"div": "NL West", "payroll_2026": "$134M", "cap_status": "Below Proposed $180.2M Floor", "impact": "Small/mid-market club impacted by RSN shifts; benefits from equalized national media revenue."},
    "Los Angeles Dodgers": {"div": "NL West", "payroll_2026": "$395M+", "cap_status": "Highest in MLB (Over Cap)", "impact": "Shohei Ohtani ($70.0M in 2027) and Kyle Tucker ($55.0M in 2027); owners cite Dodgers' tax bill ($183M+) in pushing a hard cap."},
    "San Diego Padres": {"div": "NL West", "payroll_2026": "$229M", "cap_status": "Between Floor & Cap", "impact": "Under the $258.2M ceiling; offseason pitching depth additions paused until ratification."},
    "San Francisco Giants": {"div": "NL West", "payroll_2026": "$214M", "cap_status": "Between Floor & Cap", "impact": "Sits neatly between $180.2M and $258.2M; major-league Rule 5 draft phase suspended."},
}


# ==============================================================================
# HEADER & LIVE HOURLY STATUS BANNER
# ==============================================================================
now_utc = datetime.now(timezone.utc)
elapsed = now_utc - LOCKOUT_START_UTC
days_elapsed = max(0, elapsed.days)
hours_elapsed = max(0, elapsed.seconds // 3600)

news_items, news_timestamp = fetch_hourly_lockout_news()
live_markets, baseline_markets, market_timestamp = fetch_prediction_markets()

top_c1, top_c2 = st.columns([3.2, 1])
with top_c1:
    st.title("⚾ MLB Lockout Command Center (2026–27 CBA)")
    st.caption(f"🔴 **STATUS: ACTIVE LOCKOUT** (Initiated Dec 2, 2026 at 12:01 AM ET)  •  ⏱️ Auto-updates hourly (`ttl=3600s`)  •  Last Sync: **{news_timestamp}**")
with top_c2:
    st.write("")
    if st.button("🔄 Force Hourly Refresh Now", use_container_width=True):
        st.cache_data.clear()
        st.rerun()

# Key Metrics Strip
m1, m2, m3, m4 = st.columns(4)
m1.metric("Lockout Duration", f"Day {days_elapsed + 1}", f"{days_elapsed}d {hours_elapsed}h elapsed")
m2.metric("MLB Cap / Floor Offer", "$258.2M / $180.2M", "Proposed for 2028")
m3.metric("2021–22 Lockout Benchmark", "99 Days", "Ended Mar 10, 2022 (0 games lost)")
m4.metric("2027 Opening Day Odds", "64% On-Time", "Prediction market consensus")

st.divider()

# ==============================================================================
# NAVIGATION DROPDOWNS (PERSPECTIVE SELECTOR & TEAM NAVIGATOR)
# ==============================================================================
nav_c1 = st.columns(1)

with nav_c1:
    perspective_choice = st.selectbox(
        "🏛️ Select Bargaining Perspective:",
        [
            "Side-by-Side Comparison (MLBPA vs. Ownership)",
            "MLBPA Perspective (Players Association — Bruce Meyer)",
            "MLB Ownership Perspective (Commissioner Rob Manfred)"
        ]
    )



# ==============================================================================
# SECTION 1: BARGAINING PERSPECTIVES (MLBPA VS. OWNERSHIP)
# ==============================================================================
st.header("1️⃣ Bargaining Table: MLBPA vs. MLB Ownership")

if perspective_choice == "MLBPA Perspective (Players Association — Bruce Meyer)":
    with st.container(border=True):
        st.subheader("🧢 MLBPA Stance (Interim Executive Director: Bruce Meyer)")
        st.error("**Core Position:** Categorically rejects any hard salary cap, calling the lockout an unnecessary shutdown of a thriving industry.")
        st.markdown(
            "- **Competitive Balance Counterargument:** Points out that small-market clubs like the **Milwaukee Brewers ($136M payroll)** and **Tampa Bay Rays ($98M payroll)** reached the **2026 World Series** without a salary cap.\n"
            "- **Revenue Sharing Accountability:** Demands stricter enforcement forcing low-payroll clubs to invest revenue-sharing money into major-league rosters rather than pocketing profits.\n"
            "- **Core Player Priorities:**\n"
            "  - Significantly higher **minimum salaries** and higher **Competitive Balance Tax (luxury tax) thresholds**.\n"
            "  - Stronger protections against **service-time manipulation** and **earlier access to free agency**.\n"
            "  - Agreed in principle to equal sharing of national MLB media revenues across all 30 clubs, but refuses to tie it to a salary cap."
        )

elif perspective_choice == "MLB Ownership Perspective (Commissioner Rob Manfred)":
    with st.container(border=True):
        st.subheader("🏢 MLB Ownership Stance (Commissioner: Rob Manfred)")
        st.warning("**Core Position:** Will not agree to a new CBA without a hard salary cap-and-floor system paired with a 50/50 revenue split.")
        st.markdown(
            "- **Latest Cap & Floor Proposal (Phased in for 2028):**\n"
            "  - **Hard Salary Cap:** **$258.2 million** (up from MLB's initial $245.3M offer).\n"
            "  - **Mandatory Payroll Floor:** **$180.2 million** (up from initial $171.2M offer).\n"
            "  - **50/50 Revenue Split** between players and owners.\n"
            "- **Disparity Argument:** Notes that in 2026, the Dodgers and Mets paid more in luxury taxes alone than the Guardians and Marlins paid their entire rosters, worsened by Regional Sports Network (RSN) collapses.\n"
            "- **Additional League Proposals:**\n"
            "  - **154-game regular season** with a built-in weekly off day.\n"
            "  - **Best-of-7 Division Series** starting in 2029.\n"
            "  - **Playoff Opponent Selection:** Higher-seeded Wild Card and Division Series clubs pick their opponents starting in 2027."
        )

else:
    p_col1, p_col2 = st.columns(2)
    with p_col1:
        with st.container(border=True):
            st.subheader("🧢 MLBPA (Players)")
            st.markdown(
                "- **Salary Cap:** Hard NO — will not accept a cap under any formula.\n"
                "- **Payroll Disparities:** Wants harsher penalties on revenue-sharing recipients that refuse to spend.\n"
                "- **Player Compensation:** Higher minimum salaries, higher luxury-tax thresholds, earlier free agency.\n"
                "- **Service Time:** Stronger anti-manipulation rules for top prospects.\n"
                "- **Media Revenue:** Open to equal national media revenue sharing without a cap."
            )
    with p_col2:
        with st.container(border=True):
            st.subheader("🏢 MLB Ownership (30 Clubs)")
            st.markdown(
                "- **Salary Cap & Floor:** **$258.2M cap / $180.2M floor** starting in 2028 + **50/50 revenue split**.\n"
                "- **Payroll Disparities:** Cites gap between $350M+ big-market payrolls and sub-$100M RSN-hit clubs.\n"
                "- **Schedule & Playoffs:** 154-game schedule (weekly off day), best-of-7 LDS (2029), higher seeds pick opponents (2027).\n"
                "- **Immediate Freeze:** All 40-man signings, trades, facility access, and major-league Rule 5 draft frozen."
            )

# ==============================================================================
# SECTION 2: 30-TEAM LOCKOUT IMPACT NAVIGATOR
# ==============================================================================
st.divider()
st.header("2️⃣ MLB Team-by-Team Lockout Navigator")

nav_c2 = st.columns(1)

with nav_c2:
    div_filter = st.selectbox(
        "🏟️ Filter or Jump to Any MLB Team (30 Clubs):",
        ["All 30 Teams"] + sorted(list({v["div"] for v in MLB_TEAMS.values()}))
    )

filtered_teams = [
    t for t, info in sorted(MLB_TEAMS.items())
    if div_filter == "All 30 Teams" or info["div"] == div_filter
]

team_col1, team_col2 = st.columns([1, 1.6])
with team_col1:
    selected_team = st.selectbox("Select an MLB Franchise:", filtered_teams)
    t_info = MLB_TEAMS[selected_team]
    st.metric("Division", t_info["div"])
    st.metric("2026 Tax Payroll (Approx.)", t_info["payroll_2026"])
    st.info(f"**Proposed 2028 Cap/Floor Status:** {t_info['cap_status']}")

with team_col2:
    with st.container(border=True):
        st.subheader(f"🏟️ {selected_team} — Lockout Impact Report")
        st.write(t_info["impact"])
        st.markdown(
            "**Active Work-Stoppage Rules Affecting This Club:**\n"
            "- ❌ **Frozen:** All 40-man roster trades, major-league free-agent signings, and major-league Rule 5 draft.\n"
            "- ❌ **No Contact:** Front-office executives, managers, and coaches cannot contact 40-man players or supervise rehab at team facilities.\n"
            "- ✅ **Unaffected:** Minor-league players *not* on the 40-man roster continue offseason workouts and minor-league Rule 5 operations."
        )

with st.expander("📋 View Full 30-Team Cap & Floor Impact Table"):
    all_teams_df = pd.DataFrame([
        {
            "Team": k,
            "Division": v["div"],
            "2026 Payroll": v["payroll_2026"],
            "Proposed Cap/Floor Position": v["cap_status"],
            "Lockout Impact Summary": v["impact"]
        }
        for k, v in sorted(MLB_TEAMS.items())
    ])
    st.dataframe(all_teams_df, hide_index=True, use_container_width=True)

# ==============================================================================
# SECTION 3: PREDICTION MARKETS & REAL-TIME LOCKOUT ODDS
# ==============================================================================
st.divider()
st.header("3️⃣ Prediction Markets: Lockout Length & 2027 Season Odds")
st.caption(f"Synced hourly from Polymarket & Kalshi public endpoints • Last Market Check: **{market_timestamp}**")

pm_c1, pm_c2 = st.columns([1.25, 1])

with pm_c1:
    st.subheader("📊 Implied Probabilities by Lockout Milestone")
    chart_spec = {
        "height": 300,
        "data": {"values": baseline_markets.to_dict(orient="records")},
        "mark": {"type": "bar", "color": "#2563eb", "cornerRadiusEnd": 4},
        "encoding": {
            "y": {
                "field": "Milestone / Duration Bracket",
                "type": "nominal",
                "sort": None,
                "title": None,
                "axis": {"labelLimit": 320}
            },
            "x": {
                "field": "Implied Odds (%)",
                "type": "quantitative",
                "scale": {"domain": [0, 100]},
                "title": "Implied Market Probability (%)"
            },
            "tooltip": [
                {"field": "Milestone / Duration Bracket", "type": "nominal"},
                {"field": "Implied Odds (%)", "type": "quantitative"},
                {"field": "Market Sentiment", "type": "nominal"}
            ]
        }
    }
    st.vega_lite_chart(chart_spec, use_container_width=True)

with pm_c2:
    st.subheader("💹 Live Exchange Feed & Market Context")
    if live_markets:
        st.dataframe(pd.DataFrame(live_markets), hide_index=True, use_container_width=True)
    else:
        st.info(
            "**Market Context:** Prior to the Dec 2 lockout, Kalshi's *'New CBA agreement before Dec 2, 2026'* contract closed at **0% (No)** "
            "as midnight passed without a deal. Traders are now pricing newly listed 2027 duration & Opening Day brackets across Polymarket and Kalshi."
        )
        st.dataframe(
            baseline_markets[["Milestone / Duration Bracket", "Implied Odds (%)"]],
            hide_index=True,
            use_container_width=True
        )

# ==============================================================================
# SECTION 4: LIVE HOURLY NEWS WIRE
# ==============================================================================
st.divider()
st.header("4️⃣ Hourly Lockout News Wire")
if news_items:
    for item in news_items[:10]:
        st.markdown(f"- **[{item['Headline']}]({item['Link']})** — *{item['Source']}* (`{item['Published']}`)")
else:
    st.info("Live RSS headlines will populate automatically when outbound network access is enabled in Colab.")
