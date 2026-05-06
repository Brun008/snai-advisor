#!/usr/bin/env python3
"""
SNAI Advisor Bot v5
- Pinnacle come riferimento per probabilità reali (sharp money)
- Kelly calibrato sul target giornaliero +3%
- Puntata suggerita per mantenere l'obiettivo
"""

import os, sys, requests, json, time, logging, uuid, math
from datetime import datetime, date
from pathlib import Path

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT_ID        = os.environ.get("CHAT_ID", "").strip()
ODDS_API_KEY   = os.environ.get("ODDS_API_KEY", "").strip()
BANKROLL_INIT  = float(os.environ.get("BANKROLL", "100.0"))

TARGET_DAILY   = 0.03       # +3% al giorno
MIN_EV         = 0.01       # EV minimo 1% (vs Pinnacle)
MAX_KELLY_FRAC = 0.06       # max 6% bankroll per scommessa
MIN_ODDS       = 1.30
MAX_ODDS       = 5.00
CHECK_HOURS    = [9, 11, 13, 15, 17, 19, 21]

STATE_FILE   = Path("/tmp/state.json")
LOG_FILE     = Path("/tmp/bets_log.json")
PENDING_FILE = Path("/tmp/pending_bets.json")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("snai_bot")
log.info(f"TELEGRAM_TOKEN: {'SI' if TELEGRAM_TOKEN else 'NO'}")
log.info(f"CHAT_ID: {'SI' if CHAT_ID else 'NO'}")
log.info(f"ODDS_API_KEY: {'SI' if ODDS_API_KEY else 'NO'}")

# ─── STATO ───────────────────────────────────────────────────────────────────
def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"bankroll": BANKROLL_INIT, "bankroll_start_day": BANKROLL_INIT,
            "last_summary_date": None, "sent_events": [],
            "last_check_hour": -1, "api_calls_month": 0,
            "api_calls_month_label": "", "daily_profit": 0.0}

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
        {"text": "🟢 Vinta",           "callback_data": f"win:{bet_id}"},
        {"text": "🔴 Persa",           "callback_data": f"loss:{bet_id}"},
        {"text": "⏳ Ancora in corso", "callback_data": f"skip:{bet_id}"}]]}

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
                     "profit_potential": o["profit"],
                     "result": "accepted", "profit_actual": 0.0})
        save_log(bets)
        tg_edit(mid,
            f"✅ <b>ACCETTATA!</b>\n\n"
            f"🏆 {o['match']}\n"
            f"🎯 {o['outcome']} @ {o['odds']:.2f}\n"
            f"💰 Punta <b>€{o['stake']:.2f}</b> su SNAI\n"
            f"→ Profitto potenziale: <b>+€{o['profit']:.2f}</b>\n\n"
            f"<i>Aggiorna il risultato qui sotto quando finisce 👇</i>")
        time.sleep(0.5)
        tg_send(
            f"⏰ <b>Risultato per:</b>\n"
            f"🏆 {o['match']} — {o['outcome']} @ {o['odds']:.2f}\n"
            f"💸 Puntata: €{o['stake']:.2f}",
            reply_markup=make_result(bet_id))
        del pending[bet_id]
        save_pending(pending)

    elif action == "no" and bet_id in pending:
        o = pending[bet_id]
        tg_edit(mid,
            f"❌ <b>Passata.</b>\n"
            f"🏆 {o['match']} — {o['outcome']} @ {o['odds']:.2f}\n"
            f"<i>Nessuna puntata registrata.</i>")
        del pending[bet_id]
        save_pending(pending)

    elif action in ("win", "loss", "skip"):
        for b in bets:
            if b["id"] == bet_id and b["result"] == "accepted":
                if action == "win":
                    b["result"] = "win"
                    b["profit_actual"] = round(b["stake"] * (b["odds"] - 1), 2)
                    state["bankroll"]     = round(state["bankroll"] + b["profit_actual"], 2)
                    state["daily_profit"] = round(state.get("daily_profit", 0) + b["profit_actual"], 2)
                    daily_pct = state["daily_profit"] / state["bankroll_start_day"] * 100
                    target_left = max(0, state["bankroll_start_day"] * TARGET_DAILY - state["daily_profit"])
                    tg_edit(mid,
                        f"🟢 <b>VINTA! +€{b['profit_actual']:.2f}</b>\n"
                        f"🏆 {b['match']} — {b['outcome']} @ {b['odds']:.2f}\n\n"
                        f"💼 Bankroll: <b>€{state['bankroll']:.2f}</b>\n"
                        f"📈 Progresso oggi: {daily_pct:.1f}% / 3%\n"
                        f"🎯 Mancano ancora: €{target_left:.2f} al target")
                elif action == "loss":
                    b["result"] = "loss"
                    b["profit_actual"] = -b["stake"]
                    state["bankroll"]     = round(state["bankroll"] - b["stake"], 2)
                    state["daily_profit"] = round(state.get("daily_profit", 0) - b["stake"], 2)
                    daily_pct = state["daily_profit"] / state["bankroll_start_day"] * 100
                    target_left = max(0, state["bankroll_start_day"] * TARGET_DAILY - state["daily_profit"])
                    tg_edit(mid,
                        f"🔴 <b>PERSA. -€{b['stake']:.2f}</b>\n"
                        f"🏆 {b['match']} — {b['outcome']} @ {b['odds']:.2f}\n\n"
                        f"💼 Bankroll: <b>€{state['bankroll']:.2f}</b>\n"
                        f"📈 Progresso oggi: {daily_pct:.1f}% / 3%\n"
                        f"🎯 Mancano ancora: €{target_left:.2f} al target")
                else:
                    tg_edit(mid, f"⏳ Ricordati di aggiornare!\n🏆 {b['match']} — {b['outcome']}")
                break
        save_log(bets)
        save_state(state)
    return state

# ─── FETCH QUOTE CON PINNACLE COME RIFERIMENTO ───────────────────────────────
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

def get_pinnacle_prob(bookmakers, outcome_name, market_key):
    """
    Estrae la probabilità reale da Pinnacle (margine ~2%, il più basso).
    Se Pinnacle non è disponibile usa la media dei bookmaker sharp (bet365, unibet).
    """
    sharp_books = ["pinnacle", "bet365", "unibet", "betfair"]
    for book_name in sharp_books:
        for bm in bookmakers:
            if bm.get("key", "") == book_name:
                for mkt in bm.get("markets", []):
                    if mkt.get("key") == market_key:
                        outs = mkt.get("outcomes", [])
                        total_impl = sum(1/o["price"] for o in outs if o["price"] > 1)
                        for o in outs:
                            label = o["name"] + (f" {o['point']}" if "point" in o else "")
                            if outcome_name.startswith(o["name"]):
                                return (1/o["price"]) / total_impl  # prob normalizzata
    return None

def fetch_all_odds(state):
    if not ODDS_API_KEY:
        return generate_simulated()

    hour = datetime.now().hour
    idx  = CHECK_HOURS.index(hour) if hour in CHECK_HOURS else 0
    sports_now = [SPORTS[(idx * 2) % len(SPORTS)], SPORTS[(idx * 2 + 1) % len(SPORTS)]]

    month_label = datetime.now().strftime("%Y-%m")
    if state.get("api_calls_month_label") != month_label:
        state["api_calls_month"] = 0
        state["api_calls_month_label"] = month_label

    events = []
    for sport_key, sport_label in sports_now:
        try:
            r = requests.get(
                f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/",
                params={
                    "apiKey": ODDS_API_KEY,
                    "regions": "eu",
                    "markets": "h2h,totals",
                    "bookmakers": "pinnacle,bet365,unibet,snai,bwin,williamhill",
                    "oddsFormat": "decimal",
                    "dateFormat": "iso"
                },
                timeout=12
            )
            state["api_calls_month"] = state.get("api_calls_month", 0) + 1
            remaining = r.headers.get("x-requests-remaining", "?")
            log.info(f"{sport_label}: {r.status_code} | rimaste: {remaining} | mese: {state['api_calls_month']}")

            if r.status_code == 200:
                for ev in r.json()[:10]:
                    bookmakers = ev.get("bookmakers", [])
                    if not bookmakers: continue

                    # Trova il bookmaker con più mercati (preferibilmente Pinnacle)
                    best_bm = None
                    for bm in bookmakers:
                        if bm.get("key") == "pinnacle":
                            best_bm = bm
                            break
                    if not best_bm:
                        best_bm = bookmakers[0]

                    for mkt in best_bm.get("markets", []):
                        mkt_key   = mkt.get("key", "h2h")
                        mkt_label = "1X2" if mkt_key == "h2h" else "Over/Under"
                        outs = mkt.get("outcomes", [])
                        if len(outs) < 2: continue

                        formatted_outs = []
                        for o in outs:
                            label = o["name"] + (f" {o['point']}" if "point" in o else "")
                            # Cerca quota soft (SNAI/bwin) per l'esito
                            soft_odds = None
                            for soft_name in ["snai", "bwin", "williamhill", "bet365"]:
                                for sbm in bookmakers:
                                    if sbm.get("key") == soft_name:
                                        for smkt in sbm.get("markets", []):
                                            if smkt.get("key") == mkt_key:
                                                for so in smkt.get("outcomes", []):
                                                    if so["name"] == o["name"]:
                                                        soft_odds = float(so["price"])
                                                        break
                            # Probabilità reale da Pinnacle
                            pin_prob = get_pinnacle_prob(bookmakers, label, mkt_key)
                            formatted_outs.append({
                                "label": label,
                                "odds": soft_odds or float(o["price"]),  # quota soft se disponibile
                                "pin_odds": float(o["price"]),           # quota Pinnacle (riferimento)
                                "pin_prob": pin_prob,                    # prob reale da Pinnacle
                            })

                        events.append({
                            "id": f"{ev.get('id','')}-{mkt_key}",
                            "sport": sport_label,
                            "match": f"{ev.get('home_team','?')} vs {ev.get('away_team','?')}",
                            "start": ev.get("commence_time","")[:16].replace("T"," "),
                            "market_type": mkt_label,
                            "outcomes": formatted_outs,
                            "bookmakers": bookmakers,
                        })

            elif r.status_code == 401:
                tg_send("⚠️ Chiave API non valida. Controlla Railway → Variables → ODDS_API_KEY")
                return generate_simulated()
            elif r.status_code == 422:
                log.warning(f"{sport_label}: nessun evento disponibile")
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
        {"id":"s1","sport":"⚽ Serie A","match":"Inter vs Napoli","start":"Oggi 20:45",
         "market_type":"1X2","outcomes":[
             {"label":"Inter","odds":1.90,"pin_odds":1.85,"pin_prob":0.52},
             {"label":"Pareggio","odds":3.50,"pin_odds":3.40,"pin_prob":0.28},
             {"label":"Napoli","odds":4.30,"pin_odds":4.20,"pin_prob":0.20}]},
        {"id":"s2","sport":"⚽ Premier","match":"Arsenal vs Chelsea","start":"Sabato 17:30",
         "market_type":"Over/Under","outcomes":[
             {"label":"Over 2.5","odds":2.05,"pin_odds":1.95,"pin_prob":0.49},
             {"label":"Under 2.5","odds":1.85,"pin_odds":1.88,"pin_prob":0.51}]},
        {"id":"s3","sport":"🎾 ATP","match":"Sinner vs Alcaraz","start":"Oggi 15:00",
         "market_type":"1X2","outcomes":[
             {"label":"Sinner","odds":1.90,"pin_odds":1.82,"pin_prob":0.53},
             {"label":"Alcaraz","odds":1.95,"pin_odds":2.00,"pin_prob":0.47}]},
        {"id":"s4","sport":"🏀 NBA","match":"Lakers vs Celtics","start":"Domani 02:00",
         "market_type":"Over/Under","outcomes":[
             {"label":"Over 215.5","odds":1.95,"pin_odds":1.90,"pin_prob":0.51},
             {"label":"Under 215.5","odds":1.90,"pin_odds":1.92,"pin_prob":0.49}]},
    ]

# ─── CALCOLO PUNTATA OTTIMALE PER TARGET ─────────────────────────────────────
def calc_stake(bankroll, daily_profit, true_prob, odds, ev):
    """
    Combina Kelly frazionato con aggiustamento per target giornaliero.
    - Se siamo indietro sul target, aumenta leggermente la puntata
    - Se siamo avanti, riduci (proteggi i guadagni)
    - Mai sopra MAX_KELLY_FRAC del bankroll
    """
    b = odds - 1
    kelly_full = ((b * true_prob - (1 - true_prob)) / b)
    if kelly_full <= 0:
        return 0.0

    # Kelly al 25% base
    kelly_stake = bankroll * kelly_full * 0.25

    # Aggiustamento target
    target_profit = bankroll * TARGET_DAILY
    target_gap    = target_profit - daily_profit  # quanto manca al target

    if target_gap > 0:
        # Siamo indietro: calcola quanto serve vincere per colmare il gap
        # con questa quota (stake_needed = gap / (odds-1))
        stake_for_target = target_gap / b
        # Prendi il minore tra Kelly e quanto serve per il target
        stake = min(kelly_stake, stake_for_target * 1.2)  # +20% buffer
    else:
        # Target già raggiunto: Kelly ultra-conservativo al 10%
        stake = bankroll * kelly_full * 0.10

    # Limiti assoluti
    stake = max(0.50, min(stake, bankroll * MAX_KELLY_FRAC))
    return round(stake, 2)

# ─── ANALISI CON PINNACLE ────────────────────────────────────────────────────
def analyze(events, state):
    bankroll     = state["bankroll"]
    daily_profit = state.get("daily_profit", 0.0)
    already_sent = state.get("sent_events", [])
    opps = []

    for ev in events:
        if ev["id"] in already_sent: continue
        outcomes = ev["outcomes"]

        for outcome in outcomes:
            odds     = outcome["odds"]
            pin_odds = outcome.get("pin_odds", odds)
            pin_prob = outcome.get("pin_prob")

            if odds < MIN_ODDS or odds > MAX_ODDS: continue

            # Usa probabilità Pinnacle se disponibile, altrimenti stima dal margine
            if pin_prob:
                true_prob = pin_prob
            else:
                total_impl = sum(1/o["odds"] for o in outcomes)
                true_prob  = (1/odds) / total_impl

            ev_val = true_prob * (odds - 1) - (1 - true_prob)

            # Valore extra se quota soft > quota Pinnacle
            pin_edge = (odds - pin_odds) / pin_odds if pin_odds else 0

            if ev_val < MIN_EV and pin_edge < 0.02:
                continue

            stake = calc_stake(bankroll, daily_profit, true_prob, odds, ev_val)
            if stake < 0.50: continue

            b = odds - 1
            opps.append({
                "event_id":    ev["id"],
                "sport":       ev["sport"],
                "match":       ev["match"],
                "start":       ev["start"],
                "market_type": ev.get("market_type","1X2"),
                "outcome":     outcome["label"],
                "odds":        odds,
                "pin_odds":    pin_odds,
                "pin_edge":    round(pin_edge * 100, 1),
                "true_prob":   round(true_prob * 100, 1),
                "ev":          round(ev_val * 100, 1),
                "stake":       stake,
                "profit":      round(stake * b, 2),
                "margin_vs_pin": round(pin_edge * 100, 1),
            })

    opps.sort(key=lambda x: (x["pin_edge"] + x["ev"]), reverse=True)
    return opps[:3]

# ─── INVIO PROPOSTE ──────────────────────────────────────────────────────────
def send_opps(opps, state):
    bankroll     = state["bankroll"]
    daily_profit = state.get("daily_profit", 0.0)
    target_left  = max(0, bankroll * TARGET_DAILY - daily_profit)
    daily_pct    = (daily_profit / state["bankroll_start_day"] * 100) if state["bankroll_start_day"] else 0

    tg_send(
        f"🤖 <b>SNAI ADVISOR v5 — {datetime.now().strftime('%d/%m %H:%M')}</b>\n"
        f"💼 Bankroll: <b>€{bankroll:.2f}</b>\n"
        f"📈 Oggi: {daily_pct:+.1f}% | Manca al target: €{target_left:.2f}\n"
        f"📡 API usate: {state.get('api_calls_month',0)}/500\n"
        f"📊 <b>{len(opps)} opportunità trovate (vs Pinnacle)!</b>"
    )
    time.sleep(1)

    pending = load_pending()
    for i, o in enumerate(opps, 1):
        bet_id = str(uuid.uuid4())[:8]
        filled = min(int((o["ev"] + o["pin_edge"]) / 0.5), 10)
        bar    = "█" * filled + "░" * (10 - filled)

        # Spiegazione puntata
        target_left_now = max(0, bankroll * TARGET_DAILY - daily_profit)
        if daily_profit >= bankroll * TARGET_DAILY:
            stake_note = "🛡️ Target raggiunto — puntata ridotta (proteggi i guadagni)"
        elif o["stake"] >= target_left_now * 0.8:
            stake_note = f"🎯 Calibrata per raggiungere il target (+3%)"
        else:
            stake_note = f"⚖️ Kelly 25% — rischio minimo"

        mid = tg_send(
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🎯 <b>OPPORTUNITÀ #{i}</b> — {o['market_type']}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{o['sport']} | {o['start']}\n"
            f"🏆 <b>{o['match']}</b>\n"
            f"✅ Gioca: <b>{o['outcome']}</b> @ <b>{o['odds']:.2f}</b>\n\n"
            f"📌 <b>Analisi vs Pinnacle:</b>\n"
            f"  • Quota Pinnacle: {o['pin_odds']:.2f}\n"
            f"  • Quota SNAI/soft: {o['odds']:.2f} (+{o['pin_edge']:.1f}%)\n"
            f"  • Prob. reale: {o['true_prob']}%\n"
            f"  • Valore atteso: +{o['ev']}%\n\n"
            f"💰 <b>Puntata consigliata: €{o['stake']:.2f}</b>\n"
            f"   {stake_note}\n"
            f"   → Profitto se vinci: <b>+€{o['profit']:.2f}</b>\n\n"
            f"📈 [{bar}] Valore complessivo\n\n"
            f"<b>La vuoi giocare?</b>",
            reply_markup=make_yesno(bet_id)
        )
        pending[bet_id] = {
            "match": o["match"], "outcome": o["outcome"],
            "odds": o["odds"], "stake": o["stake"],
            "profit": o["profit"], "market_type": o["market_type"], "msg_id": mid
        }
        time.sleep(1.5)

    save_pending(pending)
    state.setdefault("sent_events", []).extend([o["event_id"] for o in opps])
    return state

# ─── RIEPILOGO SERALE ────────────────────────────────────────────────────────
def send_summary(state):
    bets  = load_log()
    today = str(date.today())
    tb    = [b for b in bets if b.get("date") == today]
    wins  = [b for b in tb if b["result"] == "win"]
    losses= [b for b in tb if b["result"] == "loss"]
    profit= sum(b.get("profit_actual", 0) for b in wins + losses)
    br_s  = state.get("bankroll_start_day", BANKROLL_INIT)
    pct   = (profit / br_s * 100) if br_s else 0
    tg_send(
        f"📊 <b>RIEPILOGO — {today}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{'🟢' if profit>=0 else '🔴'} P&L oggi: <b>{'+' if profit>=0 else ''}{profit:.2f}€</b> ({pct:+.1f}%)\n"
        f"🎯 Target +3%: {'✅ RAGGIUNTO' if pct>=3 else f'❌ mancavano €{max(0,br_s*0.03-profit):.2f}'}\n\n"
        f"📋 ✅ {len(wins)} vinte | ❌ {len(losses)} perse\n"
        f"💼 Bankroll: €{br_s:.2f} → <b>€{state['bankroll']:.2f}</b>\n"
        f"📡 API usate questo mese: {state.get('api_calls_month',0)}/500\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\nA domani! 🚀"
    )

# ─── MAIN LOOP ────────────────────────────────────────────────────────────────
def main():
    log.info("SNAI Advisor Bot v5 avviato")
    if not TELEGRAM_TOKEN or not CHAT_ID:
        log.error("TELEGRAM_TOKEN e CHAT_ID obbligatori!")
        sys.exit(1)

    state = load_state()
    state["bankroll_start_day"] = state["bankroll"]
    state["daily_profit"] = 0.0
    save_state(state)

    tg_send(
        "🤖 <b>SNAI Advisor v5 attivato!</b>\n"
        f"💼 Bankroll: €{state['bankroll']:.2f} | Target: +3%/giorno\n"
        f"🔍 Analisi vs <b>Pinnacle</b> (quote sharp)\n"
        f"💡 Puntata calibrata sul tuo target giornaliero\n"
        f"📡 ~14 richieste/giorno (~420/mese su 500)\n"
        f"🕐 Check alle: {', '.join(str(h)+':00' for h in CHECK_HOURS)}"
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
            state["daily_profit"] = 0.0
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
            opps   = analyze(events, state)
            if opps:
                log.info(f"{len(opps)} opportunità trovate")
                state = send_opps(opps, state)
                save_state(state)
            else:
                log.info("Nessuna opportunità sufficiente")

        time.sleep(10)

if __name__ == "__main__":
    main()
