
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
    """Fetches hourly MLB lockout news via Google News RSS."""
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
def _parse_kalshi_prob_pct(market: dict) -> float | None:
    """Converts Kalshi dollar-string prices (0.0000-1.0000) or legacy cents (0-100) to %."""
    for dollar_key in ("yes_bid_dollars", "last_price_dollars", "yes_ask_dollars"):
        val = market.get(dollar_key)
        if val is not None and val != "":
            try:
                prob = float(val) * 100.0
                if 0.0 <= prob <= 100.0:
                    return round(prob, 1)
            except (TypeError, ValueError):
                pass

    for cent_key in ("yes_bid", "last_price", "yes_ask"):
        val = market.get(cent_key)
        if val is not None:
            try:
                prob = float(val)
                if 0.0 <= prob <= 100.0:
                    return round(prob, 1)
            except (TypeError, ValueError):
                pass

    return None


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_prediction_markets():
    """Queries Kalshi and Polymarket public APIs hourly for MLB lockout & 2027 season-start odds."""
    live_contracts = []
    headers = {"User-Agent": "Mozilla/5.0"}
    kalshi_bases = [
        "https://api.elections.kalshi.com/trade-api/v2",
        "https://external-api.kalshi.com/trade-api/v2",
    ]
    kalshi_keywords = ("mlb", "lockout", "cba", "baseball", "opening day", "2027 season", "games played")

    # 1. Kalshi public markets/events (targeted MLB series + broader open events scan)
    seen_tickers = set()
    for base_url in kalshi_bases:
        collected_from_base = False

        # Targeted MLB series tickers first
        for series_ticker in ("KXMLBOPENINGDAY", "KXMLBSEASONGAMES"):
            try:
                m_resp = requests.get(
                    f"{base_url}/markets",
                    params={"series_ticker": series_ticker, "status": "open", "limit": 100},
                    headers=headers,
                    timeout=8,
                )
                if m_resp.status_code == 200:
                    for mk in m_resp.json().get("markets", []):
                        ticker = mk.get("ticker", "")
                        if ticker and ticker in seen_tickers:
                            continue
                        seen_tickers.add(ticker)
                        prob = _parse_kalshi_prob_pct(mk)
                        if prob is not None:
                            vol_raw = mk.get("volume_fp", mk.get("volume", 0))
                            vol_num = float(vol_raw or 0)
                            live_contracts.append({
                                "Platform": "Kalshi",
                                "Contract": mk.get("title") or mk.get("subtitle") or ticker,
                                "Implied Probability (%)": prob,
                                "Volume": f"{vol_num:,.0f} contracts",
                                "Ticker": ticker,
                            })
                            collected_from_base = True
            except Exception:
                continue

        # Broader open events scan for any additional MLB lockout / season-start contracts
        try:
            ev_resp = requests.get(
                f"{base_url}/events",
                params={"status": "open", "limit": 100},
                headers=headers,
                timeout=8,
            )
            if ev_resp.status_code == 200:
                for ev in ev_resp.json().get("events", []):
                    ev_title = ev.get("title", "")
                    ev_sub = ev.get("sub_title", "")
                    if any(k in f"{ev_title} {ev_sub}".lower() for k in kalshi_keywords):
                        event_ticker = ev.get("event_ticker", "")
                        m_resp = requests.get(
                            f"{base_url}/markets",
                            params={"event_ticker": event_ticker, "limit": 100},
                            headers=headers,
                            timeout=6,
                        )
                        if m_resp.status_code == 200:
                            for mk in m_resp.json().get("markets", []):
                                ticker = mk.get("ticker", "")
                                if ticker and ticker in seen_tickers:
                                    continue
                                seen_tickers.add(ticker)
                                prob = _parse_kalshi_prob_pct(mk)
                                if prob is not None:
                                    vol_raw = mk.get("volume_fp", mk.get("volume", 0))
                                    vol_num = float(vol_raw or 0)
                                    live_contracts.append({
                                        "Platform": "Kalshi",
                                        "Contract": mk.get("title") or mk.get("subtitle") or ev_title,
                                        "Implied Probability (%)": prob,
                                        "Volume": f"{vol_num:,.0f} contracts",
                                        "Ticker": ticker,
                                    })
                                    collected_from_base = True
        except Exception:
            pass

        if collected_from_base:
            break

    # 2. Polymarket public events endpoint
    try:
        pm_resp = requests.get(
            "https://gamma-api.polymarket.com/events",
            params={"closed": "false", "limit": 50, "tag_slug": "sports"},
            headers=headers,
            timeout=8,
        )
        if pm_resp.status_code == 200:
            for ev in pm_resp.json():
                title = ev.get("title", "")
                if any(k in title.lower() for k in ("mlb", "lockout", "cba", "baseball", "opening day")):
                    for m in ev.get("markets", []):
                        q = m.get("question", title)
                        prices = m.get("outcomePrices", "[]")
                        prob = None
                        if isinstance(prices, str):
                            nums = re.findall(r"0?\.\d+", prices)
                            if nums:
                                prob = round(float(nums[0]) * 100, 1)
                        elif isinstance(prices, list) and prices:
                            prob = round(float(prices[0]) * 100, 1)
                        if prob is not None:
                            live_contracts.append({
                                "Platform": "Polymarket",
                                "Contract": q,
                                "Implied Probability (%)": prob,
                                "Volume": f"${float(m.get('volume', 0)):,.0f}",
                                "Ticker": m.get("slug", ""),
                            })
    except Exception:
        pass

    baseline_df = pd.DataFrame([
        {"Milestone / Duration Bracket": "Resolved before Jan 15, 2027 (< 45 days)", "Implied Odds (%)": 14.0, "Market Sentiment": "Low — Sides remain far apart on salary cap"},
        {"Milestone / Duration Bracket": "Resolved before Spring Training Report (Feb 15, 2027 / ~75 days)", "Implied Odds (%)": 38.0, "Market Sentiment": "Moderate — Precedent of 2021–22 99-day lockout"},
        {"Milestone / Duration Bracket": "Full 2027 Opening Day Played On Time (March 24, 2027)", "Implied Odds (%)": 15.0, "Market Sentiment": "Underdog — Kalshi pricing points to likely delay into spring/summer"},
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
    "New York Yankees": {"div": "AL East", "payroll_2026": "$340.2M", "cap_status": "Over Proposed $258.2M Cap", "impact": "Front-office leadership supports a cap-and-floor system; would face steep luxury-tax penalties or payroll trimming by 2028."},
    "Tampa Bay Rays": {"div": "AL East", "payroll_2026": "$98M", "cap_status": "Well Below $180.2M Floor", "impact": "2026 World Series runner-up on a sub-$100M payroll (cited by MLBPA as proof a cap isn't needed); would have to nearly double payroll under MLB's floor."},
    "Toronto Blue Jays": {"div": "AL East", "payroll_2026": "$260M+", "cap_status": "Over Proposed $258.2M Cap", "impact": "Added over $200M in free-agent deals right before the Dec 2 freeze; sits above the proposed $258.2M cap."},
    # AL CENTRAL
    "Chicago White Sox": {"div": "AL Central", "payroll_2026": "$88M", "cap_status": "Well Below $180.2M Floor", "impact": "Among lowest-spending clubs; MLBPA argues revenue-sharing recipients should spend more now without needing a cap."},
    "Cleveland Guardians": {"div": "AL Central", "payroll_2026": "$91M", "cap_status": "Well Below $180.2M Floor", "impact": "A $180.2M floor would force an ~$89M payroll jump paired with MLB's proposed equal national media revenue sharing."},
    "Detroit Tigers": {"div": "AL Central", "payroll_2026": "$132M", "cap_status": "Below Proposed $180.2M Floor", "impact": "Emerging roster protected ahead of Rule 5 draft; 40-man prospects cannot communicate with coaches during stoppage."},
    "Kansas City Royals": {"div": "AL Central", "payroll_2026": "$138M", "cap_status": "Below Proposed $180.2M Floor", "impact": "Small-market club backing ownership's competitive-balance push; offseason bullpen/outfield additions on hold."},
    "Minnesota Twins": {"div": "AL Central", "payroll_2026": "$145M", "cap_status": "Below Proposed $180.2M Floor", "impact": "RSN revenue uncertainty makes MLB's equal national media revenue-sharing proposal a major priority."},
    # AL WEST
    "Athletics": {"div": "AL West", "payroll_2026": "$86M", "cap_status": "Well Below $180.2M Floor", "impact": "Transitional stadium revenue dynamics make a hard floor contingent on MLB's equal media-revenue pool."},
    "Houston Astros": {"div": "AL West", "payroll_2026": "$246M", "cap_status": "Near Proposed $258.2M Cap", "impact": "Framber Valdez and veteran roster locked out of Spring Training complex until a new CBA is ratified."},
    "Los Angeles Angels": {"div": "AL West", "payroll_2026": "$192M", "cap_status": "Between Floor & Cap", "impact": "Sits inside the $180.2M–$258.2M corridor; coaching staff barred from offseason player check-ins."},
    "Seattle Mariners": {"div": "AL West", "payroll_2026": "$168M", "cap_status": "Slightly Below $180.2M Floor", "impact": "Close to the proposed $180.2M floor; pitch-development work with 40-man arms paused."},
    "Texas Rangers": {"div": "AL West", "payroll_2026": "$234M", "cap_status": "Between Floor & Cap", "impact": "Fits under the $258.2M cap; injury rehab plans for 40-man pitchers must run independently of club trainers."},
    # NL EAST
    "Atlanta Braves": {"div": "NL East", "payroll_2026": "$262M", "cap_status": "Over Proposed $258.2M Cap", "impact": "Long-term core contracts sit slightly above the proposed $258.2M threshold; non-40-man minor-league work continues."},
    "Miami Marlins": {"div": "NL East", "payroll_2026": "$84.4M", "cap_status": "Lowest in MLB (Below Floor)", "impact": "MLB's lowest 2026 tax payroll ($84.4M); would require a +$95.8M increase to reach MLB's $180.2M floor."},
    "New York Mets": {"div": "NL East", "payroll_2026": "$357.9M", "cap_status": "Over Proposed $258.2M Cap", "impact": "Paid ~$100.7M in 2026 luxury tax; Juan Soto and newly signed Tarik Skubal headline a roster ~$100M over the proposed 2028 cap."},
    "Philadelphia Phillies": {"div": "NL East", "payroll_2026": "$272M", "cap_status": "Over Proposed $258.2M Cap", "impact": "Zack Wheeler and veteran core push payroll ~$14M above the proposed 2028 ceiling."},
    "Washington Nationals": {"div": "NL East", "payroll_2026": "$118M", "cap_status": "Below Proposed $180.2M Floor", "impact": "Young 40-man core barred from team facilities; would gain spending mandate under a $180.2M floor."},
    # NL CENTRAL
    "Chicago Cubs": {"div": "NL Central", "payroll_2026": "$226M", "cap_status": "Between Floor & Cap", "impact": "Comfortable cap room under $258.2M; major-league free-agent pursuits frozen since Dec 2 at 12:01 AM ET."},
    "Cincinnati Reds": {"div": "NL Central", "payroll_2026": "$124M", "cap_status": "Below Proposed $180.2M Floor", "impact": "Small-market roster heavily reliant on young 40-man talent unable to use Goodyear complex."},
    "Milwaukee Brewers": {"div": "NL Central", "payroll_2026": "$136M", "cap_status": "Below Proposed $180.2M Floor", "impact": "2026 World Series champions; cited by both sides—MLBPA says Milwaukee proves a cap isn't needed, while MLB says a floor keeps small markets competitive."},
    "Pittsburgh Pirates": {"div": "NL Central", "payroll_2026": "$102M", "cap_status": "Well Below $180.2M Floor", "impact": "Would need ~$78M in added payroll under MLB's $180.2M floor + equal media-revenue sharing."},
    "St. Louis Cardinals": {"div": "NL Central", "payroll_2026": "$115M", "cap_status": "Below Proposed $180.2M Floor", "impact": "Rebuilding payroll ranks in bottom tier; 40-man roster transactions and trades completely frozen."},
    # NL WEST
    "Arizona Diamondbacks": {"div": "NL West", "payroll_2026": "$188M", "cap_status": "Between Floor & Cap", "impact": "Already aligned inside the $180.2M–$258.2M band; offseason roster tweaks halted."},
    "Colorado Rockies": {"div": "NL West", "payroll_2026": "$134M", "cap_status": "Below Proposed $180.2M Floor", "impact": "Small/mid-market club impacted by RSN shifts; benefits from equalized national media revenue."},
    "Los Angeles Dodgers": {"div": "NL West", "payroll_2026": "$395M+", "cap_status": "Highest in MLB (Over Cap)", "impact": "Shohei Ohtani ($70.0M in 2027) and Kyle Tucker ($55.0M in 2027); owners cite Dodgers' $183.4M tax bill in pushing a hard cap."},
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

def get_opening_day_banner_odds(live_contracts: list, fallback_df: pd.DataFrame) -> tuple[str, str]:
    """Extracts the best-matching on-time / early-start odds from hourly live contracts or fallback."""
    kalshi_start_matches = [
        c for c in live_contracts
        if c.get("Platform") == "Kalshi"
        and any(
            k in c.get("Contract", "").lower()
            for k in ("opening day", "mar 24", "march 24", "mar 25", "march 25", "apr 1", "april 1")
        )
    ]
    if kalshi_start_matches:
        top_prob = kalshi_start_matches[0]["Implied Probability (%)"]
        return f"{top_prob:.0f}% Kalshi On-Time Odds", "Hourly Kalshi market feed"

    on_time_row = fallback_df[
        fallback_df["Milestone / Duration Bracket"].str.contains("Opening Day", case=False, na=False)
    ]
    if not on_time_row.empty:
        fb_prob = float(on_time_row.iloc[0]["Implied Odds (%)"])
        return f"{fb_prob:.0f}% Market Odds On-Time", "Fallback / baseline estimate"

    return "Odds Unavailable", "Awaiting market data"


opening_day_odds_label, opening_day_odds_sub = get_opening_day_banner_odds(live_markets, baseline_markets)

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
m4.metric("2027 Opening Day Target", "March 24, 2027", f"{opening_day_odds_label} ({opening_day_odds_sub})")

st.divider()

# ==============================================================================
# SECTION 1: BARGAINING PERSPECTIVES (MLBPA VS. OWNERSHIP)
# ==============================================================================
st.header("1️⃣ Bargaining Table: MLBPA vs. MLB Ownership")

perspective_choice = st.selectbox(
    "🏛️ Select Bargaining Perspective:",
    [
        "Side-by-Side Comparison (MLBPA vs. Ownership)",
        "MLBPA Perspective (Players Association — Bruce Meyer)",
        "MLB Ownership Perspective (Commissioner Rob Manfred)"
    ]
)

if perspective_choice == "MLBPA Perspective (Players Association — Bruce Meyer)":
    with st.container(border=True):
        st.subheader("🧢 MLBPA Stance (Interim Executive Director: Bruce Meyer)")
        st.error("**Core Position:** Categorically rejects any hard salary cap, calling the owners' cap push a 'nuclear bomb' and an unnecessary shutdown of a thriving sport.")
        st.markdown(
            "- **Competitive Balance Counterargument:** Points out that the small-market **Milwaukee Brewers ($136M payroll)** won the **2026 World Series** over the **Tampa Bay Rays ($98M payroll)** without a salary cap.\n"
            "- **Revenue Sharing Accountability:** Demands stricter penalties forcing low-payroll clubs to spend revenue-sharing funds on major-league payrolls.\n"
            "- **Core Player Priorities:**\n"
            "  - Significantly higher **minimum salaries** and higher **Competitive Balance Tax (luxury tax) thresholds**.\n"
            "  - Stronger protections against **service-time manipulation** and **earlier access to free agency**.\n"
            "  - Agreed in principle to equal sharing of national MLB media revenues across all 30 clubs, but refuses to tie it to a salary cap.\n"
            "- **Legal Front:** Called MLB's preemptive federal lawsuit (seeking to block union decertification and antitrust claims) 'completely frivolous.'"
        )

elif perspective_choice == "MLB Ownership Perspective (Commissioner Rob Manfred)":
    with st.container(border=True):
        st.subheader("🏢 MLB Ownership Stance (Commissioner: Rob Manfred)")
        st.warning("**Core Position:** Will not ratify a new CBA without a hard salary cap-and-floor system paired with a 50/50 revenue split.")
        st.markdown(
            "- **Latest Cap & Floor Proposal (Phased in for 2028):**\n"
            "  - **Hard Salary Cap:** **$258.2 million** (up from MLB's initial $245.3M offer).\n"
            "  - **Mandatory Payroll Floor:** **$180.2 million** (up from initial $171.2M offer).\n"
            "  - **50/50 Revenue Split** between players and owners.\n"
            "- **Disparity Argument:** Notes a **$451M payroll gap** between top and bottom clubs, and points out that the Dodgers and Mets paid more in 2026 luxury taxes alone than the Guardians and Marlins paid their entire rosters.\n"
            "- **Player Compensation & Schedule Proposals:**\n"
            "  - Raise minimum salary to **$1 million**, boost the pre-arbitration bonus pool by **30%**, and add a **5% signing bonus** for arbitration settlements.\n"
            "  - **154-game regular season** with a built-in weekly off day, **best-of-7 Division Series** (2029), and higher seeds picking playoff opponents (2027)."
        )

else:
    p_col1, p_col2 = st.columns(2)
    with p_col1:
        with st.container(border=True):
            st.subheader("🧢 MLBPA (Players — Bruce Meyer)")
            st.markdown(
                "- **Salary Cap:** Hard NO — will not accept a cap under any formula.\n"
                "- **Payroll Disparities:** Wants harsher penalties on revenue-sharing recipients that refuse to spend.\n"
                "- **Player Compensation:** Higher minimum salaries, higher luxury-tax thresholds, earlier free agency.\n"
                "- **Service Time:** Stronger anti-manipulation rules for top prospects.\n"
                "- **Media Revenue:** Open to equal national media revenue sharing without a cap."
            )
    with p_col2:
        with st.container(border=True):
            st.subheader("🏢 MLB Ownership (Commissioner Rob Manfred)")
            st.markdown(
                "- **Salary Cap & Floor:** **$258.2M cap / $180.2M floor** starting in 2028 + **50/50 revenue split**.\n"
                "- **Payroll Disparities:** Cites $451M payroll gap and Regional Sports Network (RSN) collapses.\n"
                "- **Player Offers:** $1M minimum salary, +30% pre-arb bonus pool, 5% arb settlement bonus.\n"
                "- **Schedule & Playoffs:** 154-game schedule (weekly off day), best-of-7 LDS (2029), higher seeds pick opponents (2027)."
            )

# ==============================================================================
# SECTION 2: 30-TEAM LOCKOUT IMPACT NAVIGATOR (DIVISION FILTER + TEAM DROPDOWN)
# ==============================================================================
st.divider()
st.header("2️⃣ MLB Team-by-Team Lockout Navigator")

nav_t1, nav_t2 = st.columns(2)
with nav_t1:
    div_filter = st.selectbox(
        "🗂️ Filter by Division:",
        ["All 30 Teams"] + sorted(list({v["div"] for v in MLB_TEAMS.values()}))
    )

filtered_teams = [
    t for t, info in sorted(MLB_TEAMS.items())
    if div_filter == "All 30 Teams" or info["div"] == div_filter
]

with nav_t2:
    selected_team = st.selectbox("🏟️ Jump to Any MLB Team:", filtered_teams)

t_info = MLB_TEAMS[selected_team]

team_col1, team_col2 = st.columns([1, 1.6])
with team_col1:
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
st.caption(f"Synced hourly from Kalshi public endpoints • Last Market Check: **{market_timestamp}**")

kalshi_contracts = [c for c in live_markets if c.get("Platform") == "Kalshi"]
season_start_contracts = [
    c for c in kalshi_contracts
    if any(term in c.get("Contract", "").lower() for term in ("opening day", "start", "season", "games"))
]

if season_start_contracts:
    st.markdown("**🎯 Live Kalshi 2027 Season Start & Schedule Contracts**")
    st.dataframe(
        pd.DataFrame(season_start_contracts)[["Contract", "Implied Probability (%)", "Volume"]],
        hide_index=True,
        use_container_width=True,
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
