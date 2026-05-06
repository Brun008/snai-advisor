#!/usr/bin/env python3
"""
SNAI Advisor Bot v4
- Fix crediti API: 1 sola richiesta per sport (h2h), max 2 sport per check
- 7 check/giorno × 2 richieste = 14/giorno × 30 = ~420/mese su 500
- Sì/No su Telegram, bankroll automatico, mercati multipli
"""

import os, sys, requests, json, time, logging, uuid
from datetime import datetime, date
from pathlib import Path

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT_ID        = os.environ.get("CHAT_ID", "").strip()
ODDS_API_KEY   = os.environ.get("ODDS_API_KEY", "").strip()
BANKROLL       = float(os.environ.get("BANKROLL", "100.0"))

TARGET_DAILY   = 0.03
MIN_EV         = 0.015
MAX_KELLY_FRAC = 0.05
MIN_ODDS       = 1.40
MAX_ODDS       = 4.50
CHECK_HOURS    = [9, 11, 13, 15, 17, 19, 21]

STATE_FILE   = Path("/tmp/state.json")
LOG_FILE     = Path("/tmp/bets_log.json")
PENDING_FILE = Path("/tmp/pending_bets.json")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("snai_bot")
log.info(f"TELEGRAM_TOKEN presente: {'SI' if TELEGRAM_TOKEN else 'NO'}")
log.info(f"CHAT_ID presente: {'SI' if CHAT_ID else 'NO'}")
log.info(f"ODDS_API_KEY presente: {'SI' if ODDS_API_KEY else 'NO'}")

# ─── STATO ───────────────────────────────────────────────────────────────────
def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"bankroll": BANKROLL, "bankroll_start_day": BANKROLL,
            "last_summary_date": None, "sent_events": [],
            "last_check_hour": -1, "api_calls_month": 0, "api_calls_month_label": ""}

def save_state(s): STATE_FILE.write_text(json.dumps(s, indent=2, ensure_ascii=False))
def load_log(): return json.loads(LOG_FILE.read_text()) if LOG_FILE.exists() else []
def save_log(d): LOG_FILE.write_text(json.dumps(d, indent=2, ensure_ascii=False))
def load_pending(): return json.loads(PENDING_FILE.read_text()) if PENDING_FILE.exists() else {}
def save_pending(d): PENDING_FILE.write_text(json.dumps(d, indent=2, ensure_ascii=False))

# ─── TELEGRAM ────────────────────────────────────────────────────────────────
def tg_send(text, reply_markup=None):
    if not TELEGRAM_TOKEN or not CHAT_ID: return None
    payload = {"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"}
    if reply_markup: payload["reply_markup"] = json.dumps(reply_markup)
    try:
        r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                          json=payload, timeout=10)
        if r.status_code == 200:
            return r.json().get("result", {}).get("message_id")
        log.error(f"Telegram {r.status_code}: {r.text[:200]}")
    except Exception as e: log.error(f"Telegram: {e}")
    return None

def tg_edit(mid, text):
    if not TELEGRAM_TOKEN or not CHAT_ID: return
    try:
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/editMessageText",
                      json={"chat_id": CHAT_ID, "message_id": mid,
                            "text": text, "parse_mode": "HTML"}, timeout=10)
    except Exception as e: log.error(f"Edit: {e}")

def tg_answer(cb_id):
    try:
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/answerCallbackQuery",
                      json={"callback_query_id": cb_id}, timeout=5)
    except: pass

def get_updates(offset=0):
    if not TELEGRAM_TOKEN: return []
    try:
        r = requests.get(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getUpdates",
                         params={"offset": offset, "timeout": 5,
                                 "allowed_updates": ["callback_query"]}, timeout=10)
        if r.status_code == 200: return r.json().get("result", [])
    except Exception as e: log.warning(f"getUpdates: {e}")
    return []

def make_yesno(bet_id):
    return {"inline_keyboard": [[
        {"text": "✅ SÌ, la gioco", "callback_data": f"yes:{bet_id}"},
        {"text": "❌ No, passo",    "callback_data": f"no:{bet_id}"}]]}

def make_result(bet_id):
    return {"inline_keyboard": [[
        {"text": "🟢 Vinta",          "callback_data": f"win:{bet_id}"},
        {"text": "🔴 Persa",          "callback_data": f"loss:{bet_id}"},
        {"text": "⏳ Ancora in corso","callback_data": f"skip:{bet_id}"}]]}

# ─── CALLBACK ────────────────────────────────────────────────────────────────
def handle_callback(upd, state):
    cb     = upd.get("callback_query", {})
    if not cb: return state
    cb_id  = cb["id"]
    data   = cb.get("data", "")
    mid    = cb["message"]["message_id"]
    action, bet_id = (data.split(":",1) + [""])[:2]
    pending = load_pending()
    bets    = load_log()
    tg_answer(cb_id)

    if action == "yes" and bet_id in pending:
        o = pending[bet_id]
        bets.append({"id": bet_id, "date": str(date.today()),
                     "time": datetime.now().strftime("%H:%M"),
                     "match": o["match"], "outcome": o["outcome"],
                     "odds": o["odds"], "stake": o["stake"],
                     "profit_potential": o["profit"], "result": "accepted", "profit_actual": 0.0})
        save_log(bets)
        tg_edit(mid, f"✅ <b>ACCETTATA!</b>\n\n🏆 {o['match']}\n"
                     f"🎯 {o['outcome']} @ {o['odds']:.2f}\n"
                     f"💰 Punta <b>€{o['stake']:.2f}</b> su SNAI\n"
                     f"→ Profitto potenziale: <b>+€{o['profit']:.2f}</b>\n\n"
                     f"<i>Aggiorna il risultato qui sotto quando finisce 👇</i>")
        time.sleep(0.5)
        tg_send(f"⏰ <b>Risultato per:</b>\n🏆 {o['match']} — {o['outcome']} @ {o['odds']:.2f}\n"
                f"💸 Puntata: €{o['stake']:.2f}", reply_markup=make_result(bet_id))
        del pending[bet_id]
        save_pending(pending)

    elif action == "no" and bet_id in pending:
        o = pending[bet_id]
        tg_edit(mid, f"❌ <b>Passata.</b>\n🏆 {o['match']} — {o['outcome']} @ {o['odds']:.2f}\n"
                     f"<i>Nessuna puntata registrata.</i>")
        del pending[bet_id]
        save_pending(pending)

    elif action in ("win", "loss", "skip"):
        for b in bets:
            if b["id"] == bet_id and b["result"] == "accepted":
                if action == "win":
                    b["result"] = "win"
                    b["profit_actual"] = round(b["stake"] * (b["odds"] - 1), 2)
                    state["bankroll"] = round(state["bankroll"] + b["profit_actual"], 2)
                    tg_edit(mid, f"🟢 <b>VINTA! +€{b['profit_actual']:.2f}</b>\n"
                                 f"🏆 {b['match']} — {b['outcome']} @ {b['odds']:.2f}\n"
                                 f"💼 Bankroll: <b>€{state['bankroll']:.2f}</b>")
                elif action == "loss":
                    b["result"] = "loss"
                    b["profit_actual"] = -b["stake"]
                    state["bankroll"] = round(state["bankroll"] - b["stake"], 2)
                    tg_edit(mid, f"🔴 <b>PERSA. -€{b['stake']:.2f}</b>\n"
                                 f"🏆 {b['match']} — {b['outcome']} @ {b['odds']:.2f}\n"
                                 f"💼 Bankroll: <b>€{state['bankroll']:.2f}</b>")
                else:
                    tg_edit(mid, f"⏳ Ricordati di aggiornare!\n🏆 {b['match']} — {b['outcome']}")
                break
        save_log(bets)
        save_state(state)
    return state

# ─── FETCH QUOTE — 1 richiesta per sport (h2h), 2 sport per check ─────────────
SPORTS = [
    ("soccer_italy_serie_a",      "⚽ Serie A"),
    ("soccer_uefa_champs_league", "⚽ Champions"),
    ("soccer_epl",                "⚽ Premier"),
    ("soccer_germany_bundesliga", "⚽ Bundesliga"),
    ("soccer_spain_la_liga",      "⚽ La Liga"),
    ("tennis_atp_french_open",    "🎾 ATP"),
    ("basketball_nba",            "🏀 NBA"),
    ("basketball_euroleague",     "🏀 Euroleague"),
]

def fetch_all_odds(state):
    if not ODDS_API_KEY:
        return generate_simulated()

    hour = datetime.now().hour
    idx  = CHECK_HOURS.index(hour) if hour in CHECK_HOURS else 0
    # 2 sport per check, ruotando — max 2 richieste per check
    sports_now = [SPORTS[(idx * 2) % len(SPORTS)], SPORTS[(idx * 2 + 1) % len(SPORTS)]]

    month_label = datetime.now().strftime("%Y-%m")
    if state.get("api_calls_month_label") != month_label:
        state["api_calls_month"] = 0
        state["api_calls_month_label"] = month_label

    events = []
    for sport_key, sport_label in sports_now:
        try:
            # UNA sola richiesta per sport con tutti i mercati disponibili
            r = requests.get(
                f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/",
                params={"apiKey": ODDS_API_KEY, "regions": "eu",
                        "markets": "h2h,totals",  # h2h + over/under in 1 richiesta
                        "oddsFormat": "decimal", "dateFormat": "iso"},
                timeout=12
            )
            state["api_calls_month"] = state.get("api_calls_month", 0) + 1
            remaining = r.headers.get("x-requests-remaining", "?")
            log.info(f"{sport_label}: {r.status_code} | rimaste: {remaining} | usate questo mese: {state['api_calls_month']}")

            if r.status_code == 200:
                for ev in r.json()[:8]:
                    bms = ev.get("bookmakers", [])
                    if not bms: continue
                    for mkt in bms[0].get("markets", []):
                        mkt_key   = mkt.get("key", "h2h")
                        mkt_label = "1X2" if mkt_key == "h2h" else "Over/Under"
                        outs = mkt.get("outcomes", [])
                        if len(outs) < 2: continue
                        events.append({
                            "id": f"{ev.get('id','')}-{mkt_key}",
                            "sport": sport_label,
                            "match": f"{ev.get('home_team','?')} vs {ev.get('away_team','?')}",
                            "start": ev.get("commence_time","")[:16].replace("T"," "),
                            "market_type": mkt_label,
                            "outcomes": [
                                {"label": o["name"] + (f" {o['point']}" if "point" in o else ""),
                                 "odds": float(o["price"])} for o in outs
                            ]
                        })
            elif r.status_code == 401:
                tg_send("⚠️ Chiave API non valida. Controlla Railway → Variables → ODDS_API_KEY")
                return generate_simulated()
            elif r.status_code == 422:
                log.warning(f"{sport_label}: nessun evento disponibile al momento")
            elif r.status_code == 429:
                tg_send("⚠️ Crediti API mensili esauriti.")
                return generate_simulated()
        except Exception as e:
            log.warning(f"Errore {sport_key}: {e}")
        time.sleep(0.5)

    save_state(state)
    return events if events else generate_simulated()

def generate_simulated():
    log.info("Uso dati simulati")
    return [
        {"id":"s1","sport":"⚽ Serie A","match":"Inter vs Napoli","start":"Oggi 20:45","market_type":"1X2",
         "outcomes":[{"label":"Inter","odds":1.85},{"label":"Pareggio","odds":3.40},{"label":"Napoli","odds":4.20}]},
        {"id":"s2","sport":"⚽ Serie A","match":"Milan vs Juventus","start":"Oggi 18:00","market_type":"Over/Under",
         "outcomes":[{"label":"Over 2.5","odds":1.95},{"label":"Under 2.5","odds":1.88}]},
        {"id":"s3","sport":"⚽ Champions","match":"Bayern vs Arsenal","start":"Domani 21:00","market_type":"1X2",
         "outcomes":[{"label":"Bayern","odds":1.95},{"label":"Pareggio","odds":3.50},{"label":"Arsenal","odds":3.70}]},
        {"id":"s4","sport":"🎾 ATP","match":"Sinner vs Alcaraz","start":"Oggi 15:00","market_type":"1X2",
         "outcomes":[{"label":"Sinner","odds":1.80},{"label":"Alcaraz","odds":2.00}]},
        {"id":"s5","sport":"🏀 NBA","match":"Lakers vs Celtics","start":"Domani 02:00","market_type":"Over/Under",
         "outcomes":[{"label":"Over 210.5","odds":1.92},{"label":"Under 210.5","odds":1.88}]},
    ]

# ─── ANALISI KELLY ────────────────────────────────────────────────────────────
def analyze(events, bankroll, already_sent):
    opps = []
    for ev in events:
        if ev["id"] in already_sent: continue
        outcomes  = ev["outcomes"]
        total_impl = sum(1/o["odds"] for o in outcomes)
        for outcome in outcomes:
            odds = outcome["odds"]
            if odds < MIN_ODDS or odds > MAX_ODDS: continue
            true_prob = (1/odds) / total_impl
            ev_val = true_prob * (odds - 1) - (1 - true_prob)
            if ev_val < MIN_EV: continue
            b = odds - 1
            kelly = ((b * true_prob - (1 - true_prob)) / b) * 0.25
            stake = round(min(kelly * bankroll, bankroll * MAX_KELLY_FRAC), 2)
            if stake < 0.50: continue
            opps.append({
                "event_id": ev["id"], "sport": ev["sport"], "match": ev["match"],
                "start": ev["start"], "market_type": ev.get("market_type","1X2"),
                "outcome": outcome["label"], "odds": odds,
                "true_prob": round(true_prob * 100, 1),
                "ev": round(ev_val * 100, 1), "stake": stake,
                "profit": round(stake * b, 2),
                "margin": round((total_impl - 1) * 100, 1),
            })
    opps.sort(key=lambda x: x["ev"], reverse=True)
    return opps[:3]

# ─── INVIO PROPOSTE ──────────────────────────────────────────────────────────
def send_opps(opps, state):
    bankroll = state["bankroll"]
    tg_send(
        f"🤖 <b>SNAI ADVISOR — {datetime.now().strftime('%d/%m %H:%M')}</b>\n"
        f"💼 Bankroll: <b>€{bankroll:.2f}</b> | Target: +€{bankroll*TARGET_DAILY:.2f}\n"
        f"📡 API usate questo mese: {state.get('api_calls_month',0)}/500\n"
        f"📊 <b>{len(opps)} opportunità trovate!</b>"
    )
    time.sleep(1)
    pending = load_pending()
    for i, o in enumerate(opps, 1):
        bet_id = str(uuid.uuid4())[:8]
        filled = min(int(o["ev"] / 0.4), 10)
        bar    = "█" * filled + "░" * (10 - filled)
        mid = tg_send(
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🎯 <b>OPPORTUNITÀ #{i}</b> — {o['market_type']}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{o['sport']} | {o['start']}\n"
            f"🏆 <b>{o['match']}</b>\n"
            f"✅ Gioca: <b>{o['outcome']}</b> @ <b>{o['odds']:.2f}</b>\n\n"
            f"🔬 Prob. reale: {o['true_prob']}% | EV: +{o['ev']}%\n"
            f"📉 Margine book: {o['margin']}%\n\n"
            f"💰 Puntata Kelly 25%: <b>€{o['stake']:.2f}</b>\n"
            f"   → Profitto se vinci: <b>+€{o['profit']:.2f}</b>\n\n"
            f"📈 [{bar}] +{o['ev']}% EV\n\n"
            f"<b>La vuoi giocare?</b>",
            reply_markup=make_yesno(bet_id)
        )
        pending[bet_id] = {"match": o["match"], "outcome": o["outcome"],
                           "odds": o["odds"], "stake": o["stake"],
                           "profit": o["profit"], "market_type": o["market_type"], "msg_id": mid}
        time.sleep(1.5)
    save_pending(pending)
    state.setdefault("sent_events", []).extend([o["event_id"] for o in opps])
    return state

# ─── RIEPILOGO ───────────────────────────────────────────────────────────────
def send_summary(state):
    bets  = load_log()
    today = str(date.today())
    tb    = [b for b in bets if b.get("date") == today]
    wins  = [b for b in tb if b["result"] == "win"]
    losses= [b for b in tb if b["result"] == "loss"]
    profit= sum(b.get("profit_actual",0) for b in wins+losses)
    br_s  = state.get("bankroll_start_day", BANKROLL)
    pct   = (profit / br_s * 100) if br_s else 0
    tg_send(
        f"📊 <b>RIEPILOGO — {today}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{'🟢' if profit>=0 else '🔴'} P&L oggi: <b>{'+' if profit>=0 else ''}{profit:.2f}€</b> ({pct:+.1f}%)\n"
        f"🎯 Target +3%: {'✅ RAGGIUNTO' if pct>=3 else '❌ non raggiunto'}\n\n"
        f"📋 ✅ {len(wins)} vinte | ❌ {len(losses)} perse\n"
        f"💼 Bankroll: €{br_s:.2f} → <b>€{state['bankroll']:.2f}</b>\n"
        f"📡 API usate questo mese: {state.get('api_calls_month',0)}/500\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\nA domani! 🚀"
    )

# ─── MAIN ────────────────────────────────────────────────────────────────────
def main():
    log.info("SNAI Advisor Bot v4 avviato")
    if not TELEGRAM_TOKEN or not CHAT_ID:
        log.error("TELEGRAM_TOKEN e CHAT_ID obbligatori!")
        sys.exit(1)

    state = load_state()
    state["bankroll_start_day"] = state["bankroll"]
    save_state(state)

    tg_send(
        "🤖 <b>SNAI Advisor v4 attivato!</b>\n"
        f"💼 Bankroll: €{state['bankroll']:.2f} | Target: +3%/giorno\n"
        f"⚙️ Kelly 25% · EV min 1.5% · 1X2 + Over/Under\n"
        f"📡 Consumo API: ~14 richieste/giorno (~420/mese)\n"
        f"🕐 Check alle: {', '.join(str(h)+':00' for h in CHECK_HOURS)}\n"
        f"📲 Rispondi Sì/No direttamente su Telegram!"
    )

    summary_sent = False
    offset = 0

    while True:
        now   = datetime.now()
        hour  = now.hour
        today = str(date.today())

        if state.get("last_summary_date") != today:
            summary_sent = False
            state["bankroll_start_day"] = state["bankroll"]
            state["sent_events"] = []
            state["last_check_hour"] = -1

        updates = get_updates(offset)
        for upd in updates:
            offset = upd["update_id"] + 1
            if "callback_query" in upd:
                state = handle_callback(upd, state)

        if hour == 22 and not summary_sent:
            send_summary(state)
            state["last_summary_date"] = today
            summary_sent = True
            save_state(state)

        if hour in CHECK_HOURS and state.get("last_check_hour") != hour:
            log.info(f"Check ore {hour}:00")
            state["last_check_hour"] = hour
            save_state(state)
            events = fetch_all_odds(state)
            opps   = analyze(events, state["bankroll"], state.get("sent_events", []))
            if opps:
                state = send_opps(opps, state)
                save_state(state)
            else:
                log.info("Nessuna opportunità sufficiente")

        time.sleep(10)

if __name__ == "__main__":
    main()
