import time
import datetime
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
import requests
import io 
from scipy.stats import norm
from dhanhq import dhanhq

# ==========================================
# 1. SETUP & CONFIGURATION
# ==========================================
st.set_page_config(page_title="NIFTY Command Center", layout="wide")

st.markdown("""
<style>
    .stApp {background-color: #000000;}
    .chart-card { background-color: #0E0E0E; border: 1px solid #333; border-radius: 6px; padding: 5px; margin-bottom: 10px; }
    .alert-box { background-color: #1a1a1a; border-left: 4px solid #555; padding: 10px; margin-bottom: 8px; border-radius: 4px; }
    .alert-time { font-family: monospace; color: #888; font-size: 12px; }
    .alert-msg { color: #eee; font-size: 14px; margin-left: 10px; }
    h3 {color: #fff !important; font-family: sans-serif; font-weight: 300; margin: 0;}
    .block-container { padding-top: 5rem; padding-bottom: 5rem; }
</style>
""", unsafe_allow_html=True)

# --- DUAL MODE CREDENTIALS IMPORT ---
try:
    # 1. Try fetching from Streamlit Cloud Secrets (Production)
    if hasattr(st, 'secrets') and 'CLIENT_ID' in st.secrets:
        CLIENT_ID = st.secrets['CLIENT_ID']
        TELEGRAM_BOT_TOKEN = st.secrets['TELEGRAM_BOT_TOKEN']
        TELEGRAM_CHAT_ID = st.secrets['TELEGRAM_CHAT_ID']
    # 2. Fallback to Local File (Development on Laptop)
    else:
        from dhan_credentials import CLIENT_ID, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
except (ImportError, FileNotFoundError):
    st.error("Config Error: Credentials not found in st.secrets or dhan_credentials.py")
    st.stop()

SCIP_CODE = 13  # Nifty 50
RISK_FREE_RATE = 0.071
ASSUMED_IV = 15.0
API_DELAY = 3.1 
ALERT_COOLDOWN = 300 
CHART_INTERVAL = 180 
BREACH_BUFFER = 0.0003 # 0.03% Buffer

# ==========================================
# 2. SESSION & LOGIN LOGIC
# ==========================================
if 'dhan_connected' not in st.session_state:
    
    # Check if we have the token in memory
    if 'access_token' not in st.session_state:
        st.markdown("### 🔐 Login Required")
        
        # The Sidebar Input
        token_input = st.sidebar.text_input("Paste Today's Access Token:", type="password")
        
        if not token_input:
            st.warning("Please paste your Dhan Access Token in the sidebar to start.")
            st.stop() # Stops execution here until user inputs token
        else:
            st.session_state.access_token = token_input
            st.rerun() # Restarts the script with the token saved
            
    # Attempt Connection
    try:
        st.session_state.dhan = dhanhq(CLIENT_ID, st.session_state.access_token)
        # Quick test call to verify token works
        resp = st.session_state.dhan.get_fund_limits()
        if resp['status'] == 'failure':
            st.error("❌ Invalid Token. Please reload and try again.")
            del st.session_state.access_token
            st.stop()
            
        st.session_state.dhan_connected = True
        st.session_state.expiry_cache = {}
        st.session_state.gex_totals = {} 
        st.session_state.alert_log = []
        st.session_state.history = {'time': [], 'net_gex': [], 'price': []}
        
        st.session_state.alert_state = {
            'last_msg_time': 0,
            'last_chart_time': 0, 
            'prev_res': None, 'prev_sup': None, 'prev_hvl': None, 'regime': None
        }
    except Exception as e:
        st.error(f"Login Failed: {e}")
        del st.session_state.access_token
        st.stop()

# ==========================================
# 3. TELEGRAM ENGINE
# ==========================================
def send_telegram_text(message):
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = {"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "Markdown"}
        requests.post(url, json=payload, timeout=1) 
    except: pass 

def send_telegram_chart(fig, caption):
    try:
        # Removed engine="kaleido" to fix warning
        img_bytes = fig.to_image(format="png", width=1000, height=600, scale=2)
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
        files = {'photo': ('chart.png', img_bytes, 'image/png')}
        data = {'chat_id': TELEGRAM_CHAT_ID, 'caption': caption, 'parse_mode': 'Markdown'}
        requests.post(url, files=files, data=data, timeout=10)
        return True
    except Exception as e:
        return False

def add_to_log(msg, color):
    timestamp = datetime.datetime.now().strftime("%H:%M:%S")
    st.session_state.alert_log.insert(0, {'time': timestamp, 'msg': msg.replace('*', '').replace('\n', ' '), 'color': color})
    if len(st.session_state.alert_log) > 50: st.session_state.alert_log.pop()

def check_for_alerts(spot, res, sup, hvl, date_label):
    if "First" not in date_label: return

    now = time.time()
    state = st.session_state.alert_state
    
    if now - state['last_msg_time'] >= ALERT_COOLDOWN:
        msg = ""
        color = "#888"

        if state['prev_hvl']:
            if state['regime'] == 'Positive' and spot < hvl:
                msg = f"⚠️ **GAMMA FLIP (BEARISH)**\nNIFTY crossed below HVL ({int(hvl)})."
                state['regime'] = 'Negative'
                color = "#FF3D00"
            elif state['regime'] == 'Negative' and spot > hvl:
                msg = f"🟢 **GAMMA FLIP (BULLISH)**\nNIFTY crossed above HVL ({int(hvl)})."
                state['regime'] = 'Positive'
                color = "#00E676"
        
        if state['regime'] is None: state['regime'] = 'Positive' if spot > hvl else 'Negative'

        if not msg: 
            if spot > (res * (1 + BREACH_BUFFER)):
                msg = f"🚀 **CALL WALL BREACH**\nSpot ({int(spot)}) confirmed break of {int(res)}."
                color = "#00E676"
            elif spot < (sup * (1 - BREACH_BUFFER)):
                msg = f"🔻 **PUT WALL FAILURE**\nSpot ({int(spot)}) confirmed break of {int(sup)}."
                color = "#FF3D00"

        if not msg and state['prev_res']:
            if res < state['prev_res']:
                msg = f"📉 **BEARISH SHIFT**\nRes dropped {int(state['prev_res'])} -> {int(res)}."
                color = "#FFD600"
            elif res > state['prev_res']:
                msg = f"📈 **BULLISH SHIFT**\nRes lifted {int(state['prev_res'])} -> {int(res)}."
                color = "#00E676"

        if msg:
            send_telegram_text(msg)
            add_to_log(msg, color)
            state['last_msg_time'] = now
            st.toast(f"Alert: {msg.splitlines()[0]}", icon="🚨")
        
        state['prev_res'] = res
        state['prev_sup'] = sup
        state['prev_hvl'] = hvl

# ==========================================
# 4. EXPIRY & MATH LOGIC
# ==========================================
def get_strategic_expiries(dhan_client):
    today = datetime.date.today()
    if st.session_state.expiry_cache and st.session_state.expiry_cache.get('date') == today:
        return st.session_state.expiry_cache['list']
    try:
        resp = dhan_client.expiry_list(under_security_id=SCIP_CODE, under_exchange_segment="IDX_I")
        if resp['status'] != 'success': return []
        raw = resp['data']
        all_dates = sorted(raw.get('data', []) if isinstance(raw, dict) else raw)
        future = [d for d in all_dates if d >= today.strftime("%Y-%m-%d")]
        if len(future) < 3: return []
        d1, d2 = future[0], future[1]
        dates_by_month = {}
        for d in future: dates_by_month.setdefault(d[:7], []).append(d)
        sorted_m = sorted(dates_by_month.keys())
        curr_m = dates_by_month[sorted_m[0]][-1]
        next_m = dates_by_month[sorted_m[1]][-1] if len(sorted_m) > 1 else future[-1]
        if d1 == curr_m or d2 == curr_m: d3, l3 = next_m, "Next Month Expiry"
        else: d3, l3 = curr_m, "Monthly Expiry"
        final = [(d1, "First Expiration"), (d2, "Next Expiration"), (d3, l3)]
        st.session_state.expiry_cache = {'date': today, 'list': final}
        return final
    except: return []

def calculate_gamma(S, K, T, r, sigma):
    if T <= 0.00001 or S <= 0 or sigma <= 0: return 0
    d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * np.sqrt(T))
    return norm.pdf(d1) / (S * sigma * np.sqrt(T))

def get_hvl(df, spot):
    try:
        df['sign'] = np.sign(df['Cum_GEX'])
        flip = df[df['sign'].diff().ne(0) & df['sign'].diff().notna()]
        if not flip.empty:
            c = flip['Strike']
            return c.iloc[(c - spot).abs().argsort()[:1]].values[0]
    except: pass
    return spot

def fetch_data(expiry_date, client):
    try:
        resp = client.option_chain(under_security_id=SCIP_CODE, under_exchange_segment="IDX_I", expiry=expiry_date)
        if resp.get('status') == 'failure': 
            if '805' in str(resp): return None, 0, 0, 0, 0, 0, 0, 805
            return None, 0, 0, 0, 0, 0, 0, 0
        core = resp.get('data', {})
        if isinstance(core, dict) and 'data' in core: core = core['data']
        chain = core.get('oc', {})
        spot = core.get('last_price', 0)
        if spot == 0: spot = 26000
        strikes = [float(k) for k in chain.keys()]
        atm_strike = min(strikes, key=lambda x: abs(x - spot))
        atm_data = chain.get(str(atm_strike), {})
        atm_ce = atm_data.get('ce', {}).get('implied_volatility', 0)
        atm_pe = atm_data.get('pe', {}).get('implied_volatility', 0)
        if atm_ce > 0 and atm_pe > 0: dynamic_iv = (atm_ce + atm_pe) / 2
        elif atm_ce > 0: dynamic_iv = atm_ce
        elif atm_pe > 0: dynamic_iv = atm_pe
        else: dynamic_iv = ASSUMED_IV
        dt_obj = datetime.datetime.strptime(expiry_date, "%Y-%m-%d").replace(hour=15, minute=30)
        T = max((dt_obj - datetime.datetime.now()).total_seconds() / 31557600, 0.00001)
        rows = []
        for k_str, dt in chain.items():
            try:
                K = float(k_str)
                if abs(K - spot) > (spot * 0.08): continue 
                ce, pe = dt.get('ce', {}), dt.get('pe', {})
                c_iv, p_iv = ce.get('implied_volatility', 0), pe.get('implied_volatility', 0)
                final_c = c_iv if c_iv > 0 else dynamic_iv
                final_p = p_iv if p_iv > 0 else dynamic_iv
                final_c = final_c/100 if final_c > 1 else final_c
                final_p = final_p/100 if final_p > 1 else final_p
                gc = calculate_gamma(spot, K, T, RISK_FREE_RATE, final_c)
                gp = calculate_gamma(spot, K, T, RISK_FREE_RATE, final_p)
                c_gex = (gc * ce.get('oi',0) * spot) / 1e6
                p_gex = (gp * pe.get('oi',0) * spot) / 1e6 * -1
                rows.append({'Strike': K, 'Net_GEX': c_gex + p_gex})
            except: continue
        df = pd.DataFrame(rows)
        if not df.empty:
            df = df.sort_values('Strike')
            df['Cum_GEX'] = df['Net_GEX'].cumsum()
            res = df.loc[df['Net_GEX'].idxmax()]['Strike']
            sup = df.loc[df['Net_GEX'].idxmin()]['Strike']
            hvl = get_hvl(df, spot)
            return df, spot, res, sup, hvl, df['Net_GEX'].sum(), df['Net_GEX'].abs().sum(), 200
        return pd.DataFrame(), spot, 0, 0, 0, 0, 0, 200
    except: return None, 0, 0, 0, 0, 0, 0, 500

# ==========================================
# 5. CHART GENERATOR
# ==========================================
def create_chart(df, spot, res, sup, hvl, date, label, pct):
    fig = go.Figure()
    colors = ['#00E676' if x >= 0 else '#FF3D00' for x in df['Net_GEX']]
    fig.add_trace(go.Bar(y=df['Strike'], x=df['Net_GEX'], orientation='h', marker_color=colors, opacity=0.85))
    fig.add_trace(go.Scatter(y=df['Strike'], x=df['Cum_GEX'], mode='lines', line=dict(color='#FFD600', width=2), xaxis='x2'))
    fig.add_hline(y=spot, line_dash="dash", line_color="white")
    fig.add_hline(y=res, line_dash="dash", line_color="#FF3D00")
    fig.add_hline(y=sup, line_dash="dash", line_color="#00E676")
    if hvl: fig.add_hline(y=hvl, line_dash="dash", line_color="#FFD600")

    head = f"<span style='font-size:16px;color:white'><b>{label}</b></span><br><span style='color:#888'>{date}<br>GEX Exp: <b>{pct:.1f}%</b></span>"
    stats = f"<span style='color:#FFD600'>HVL: {int(hvl)}</span><br><span style='color:#FF3D00'>Res: {int(res)}</span><br><span style='color:#00E676'>Sup: {int(sup)}</span><br><span style='color:white'>Spot: {int(spot)}</span>"

    fig.update_layout(
        annotations=[
            dict(x=0, y=1.18, xref='paper', yref='paper', text=head, showarrow=False, align='left'),
            dict(x=1, y=1.18, xref='paper', yref='paper', text=stats, showarrow=False, align='right', font=dict(family="monospace"))
        ],
        template="plotly_dark", height=500, margin=dict(t=90, b=30, l=10, r=10), showlegend=False,
        paper_bgcolor='#0E0E0E', plot_bgcolor='#0E0E0E',
        xaxis=dict(showgrid=True, gridcolor='#222', griddash='dot'),
        xaxis2=dict(overlaying='x', side='top', visible=False),
        yaxis=dict(showgrid=True, gridcolor='#222', griddash='dot', range=[spot*0.965, spot*1.035])
    )
    return fig

def create_momentum_chart():
    if not st.session_state.history['time']: return None
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(go.Scatter(x=st.session_state.history['time'], y=st.session_state.history['net_gex'], name="Net GEX", fill='tozeroy', line=dict(color='#00E676' if st.session_state.history['net_gex'][-1] > 0 else '#FF3D00')), secondary_y=False)
    fig.add_trace(go.Scatter(x=st.session_state.history['time'], y=st.session_state.history['price'], name="NIFTY Spot", line=dict(color='white', width=2)), secondary_y=True)
    fig.update_layout(title="<b>Momentum: Net GEX vs Price</b>", template="plotly_dark", height=300, paper_bgcolor='#0E0E0E', plot_bgcolor='#0E0E0E', margin=dict(t=40, b=20, l=10, r=10), showlegend=False)
    return fig

# ==========================================
# 6. MAIN LOOP
# ==========================================
st.markdown("### NIFTY 50 Command Center")
target_list = get_strategic_expiries(st.session_state.dhan)

if not target_list:
    st.warning("Connecting...")
    time.sleep(2)
    st.rerun()

cols = st.columns(3)
placeholders = [c.empty() for c in cols]
st.markdown("---")
col_log, col_mom = st.columns([1, 2])
log_container = col_log.empty()
mom_container = col_mom.empty()

status = st.empty()
stop = st.sidebar.button("Stop System", type="primary")

while not stop:
    for i, (date, label) in enumerate(target_list):
        if i >= 3: break
        
        status.caption(f"Scanning {label}...")
        df, s, r, su, h, net, abs_val, err = fetch_data(date, st.session_state.dhan)
        
        if err == 805:
            st.error("Rate Limit (805). Pausing 60s...")
            time.sleep(60)
            break
        
        if df is not None and not df.empty:
            st.session_state.gex_totals[date] = abs_val
            tot = sum(st.session_state.gex_totals.values())
            pct = (abs_val/tot*100) if tot > 0 else 0
            
            if i == 0:
                check_for_alerts(s, r, su, h, label)
                
                now_str = datetime.datetime.now().strftime("%H:%M")
                st.session_state.history['time'].append(now_str)
                st.session_state.history['net_gex'].append(net)
                st.session_state.history['price'].append(s)
                if len(st.session_state.history['time']) > 50:
                    for k in st.session_state.history: st.session_state.history[k].pop(0)

                now = time.time()
                if now - st.session_state.alert_state['last_chart_time'] >= CHART_INTERVAL:
                    trend = "BULLISH 🟢" if s > h else "BEARISH 🔴"
                    timestamp = datetime.datetime.now().strftime("%H:%M:%S")
                    caption = (f"📊 **NIFTY Market Update** [{timestamp}]\n\n**View:** {trend}\n**Spot:** {int(s)}\n**Gamma Flip:** {int(h)}\n**Resistance:** {int(r)}\n**Support:** {int(su)}\n")
                    st.toast("Broadcasting...", icon="📡")
                    export_fig = create_chart(df, s, r, su, h, date, label, pct)
                    success = send_telegram_chart(export_fig, caption)
                    if success:
                        st.session_state.alert_state['last_chart_time'] = now
                        add_to_log(f"Chart Broadcasted ({timestamp})", "#00B0FF")

            fig = create_chart(df, s, r, su, h, date, label, pct)
            with placeholders[i].container():
                st.markdown('<div class="chart-card">', unsafe_allow_html=True)
                st.plotly_chart(fig, width="stretch", key=f"c_{i}_{time.time()}")
                st.markdown('</div>', unsafe_allow_html=True)
        
        time.sleep(API_DELAY)
    
    with log_container.container():
        st.markdown("#### 📜 Alert Log")
        if not st.session_state.alert_log: st.caption("No alerts yet.")
        else:
            for item in st.session_state.alert_log:
                st.markdown(f"""<div class="alert-box" style="border-left: 4px solid {item['color']};"><span class="alert-time">{item['time']}</span><span class="alert-msg">{item['msg']}</span></div>""", unsafe_allow_html=True)
    
    with mom_container.container():
        mom_fig = create_momentum_chart()
        if mom_fig: st.plotly_chart(mom_fig, width="stretch", key=f"mom_{time.time()}")
        else: st.caption("Building Momentum History...")

    status.success(f"System Active | Last Scan: {datetime.datetime.now().strftime('%H:%M:%S')}")
    time.sleep(1)
