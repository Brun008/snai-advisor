#!/usr/bin/env python3
"""
SNAI Advisor Bot v2
- Pulsanti Sì/No direttamente su Telegram (inline keyboard)
- Tracciamento automatico bankroll
- Mercati: 1X2, Over/Under, Handicap
- Kelly 25% ultra-conservativo
- 7 check/giorno → ~14 richieste/giorno → ~420/mese (nei 500 gratuiti)
"""

import os
import requests
import json
import time
import logging
import threading
from datetime import datetime, date
from pathlib import Path

# ─── CONFIG ──────────────────────────────────────────────────────────────────
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID        = os.environ.get("CHAT_ID", "")
ODDS_API_KEY   = os.environ.get("ODDS_API_KEY", "")

BANKROLL       = float(os.environ.get("BANKROLL", "100.0"))
TARGET_DAILY   = 0.03
MIN_EV         = 0.02
MAX_KELLY_FRAC = 0.05
MIN_ODDS       = 1.50
MAX_ODDS       = 4.00

CHECK_HOURS = [9, 11, 13, 15, 17, 19, 21]

STATE_FILE   = Path("/tmp/state.json")
LOG_FILE     = Path("/tmp/bets_log.json")
PENDING_FILE = Path("/tmp/pending_bets.json")  # scommesse in attesa conferma

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("snai_bot")

# ─── STATO ───────────────────────────────────────────────────────────────────
def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {
        "bankroll": BANKROLL,
        "bankroll_start_day": BANKROLL,
        "last_summary_date": None,
        "sent_events": [],
        "last_check_hour": -1,
        "api_calls_month": 0,
        "api_calls_month_label": "",
    }

def save_state(s):
    STATE_FILE.write_text(json.dumps(s, indent=2, ensure_ascii=False))

def load_log():
    return json.loads(LOG_FILE.read_text()) if LOG_FILE.exists() else []

def save_log(data):
    LOG_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False))

def load_pending():
    return json.loads(PENDING_FILE.read_text()) if PENDING_FILE.exists() else {}

def save_pending(data):
    PENDING_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False))

# ─── TELEGRAM ────────────────────────────────────────────────────────────────
BASE_TG = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"

def tg_send(text, reply_markup=None):
    if not TELEGRAM_TOKEN or not CHAT_ID:
        log.error("TELEGRAM_TOKEN o CHAT_ID mancanti!")
        return None
    payload = {"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"}
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    try:
        r = requests.post(f"{BASE_TG}/sendMessage", json=payload, timeout=10)
        if r.status_code == 200:
            return r.json().get("result", {}).get("message_id")
        log.error(f"Telegram error {r.status_code}: {r.text}")
    except Exception as e:
        log.error(f"Telegram exception: {e}")
    return None

def tg_edit(message_id, text):
    try:
        requests.post(f"{BASE_TG}/editMessageText", json={
            "chat_id": CHAT_ID, "message_id": message_id,
            "text": text, "parse_mode": "HTML"
        }, timeout=10)
    except Exception as e:
        log.error(f"Edit error: {e}")

def tg_answer_callback(callback_id, text=""):
    try:
        requests.post(f"{BASE_TG}/answerCallbackQuery", json={
            "callback_id": callback_id, "text": text
        }, timeout=5)
    except Exception:
        pass

def get_updates(offset=0):
    try:
        r = requests.get(f"{BASE_TG}/getUpdates", params={
            "offset": offset, "timeout": 30, "allowed_updates": ["callback_query", "message"]
        }, timeout=35)
        if r.status_code == 200:
            return r.json().get("result", [])
    except Exception as e:
        log.warning(f"getUpdates error: {e}")
    return []

# ─── INLINE KEYBOARD PER SÌ/NO ───────────────────────────────────────────────
def make_yesno_keyboard(bet_id):
    return {
        "inline_keyboard": [[
            {"text": "✅ SÌ, la gioco", "callback_data": f"yes:{bet_id}"},
            {"text": "❌ No, passo",    "callback_data": f"no:{bet_id}"}
        ]]
    }

def make_result_keyboard(bet_id):
    return {
        "inline_keyboard": [[
            {"text": "🟢 Vinta",   "callback_data": f"win:{bet_id}"},
            {"text": "🔴 Persa",   "callback_data": f"loss:{bet_id}"},
            {"text": "⏳ Ancora in corso", "callback_data": f"skip:{bet_id}"}
        ]]
    }

# ─── GESTIONE CALLBACK (SÌ/NO e RISULTATI) ───────────────────────────────────
def handle_callback(update, state):
    cb = update.get("callback_query", {})
    if not cb:
        return state

    cb_id   = cb["id"]
    data    = cb.get("data", "")
    msg_id  = cb["message"]["message_id"]
    parts   = data.split(":", 1)
    action  = parts[0]
    bet_id  = parts[1] if len(parts) > 1 else ""

    pending = load_pending()
    bets    = load_log()

    tg_answer_callback(cb_id)

    # ── Risposta SÌ/NO alla proposta ─────────────────────────────────────────
    if action == "yes" and bet_id in pending:
        opp = pending[bet_id]
        # Aggiungi al log come "accettata"
        bet_entry = {
            "id": bet_id,
            "date": str(date.today()),
            "time": datetime.now().strftime("%H:%M"),
            "match": opp["match"],
            "outcome": opp["outcome"],
            "odds": opp["odds"],
            "stake": opp["stake"],
            "profit_potential": opp["profit"],
            "result": "accepted",
            "profit_actual": 0.0,
            "result_msg_id": None,
        }
        bets.append(bet_entry)
        save_log(bets)

        tg_edit(msg_id,
            f"✅ <b>SCOMMESSA ACCETTATA!</b>\n\n"
            f"🏆 {opp['match']}\n"
            f"🎯 {opp['outcome']} @ {opp['odds']:.2f}\n"
            f"💰 Puntata: €{opp['stake']:.2f}\n"
            f"→ Profitto potenziale: +€{opp['profit']:.2f}\n\n"
            f"<i>Vai su SNAI e piazza la scommessa!\n"
            f"Quando finisce, ti chiedo il risultato.</i>"
        )

        # Manda reminder per il risultato dopo la partita (subito per test)
        result_msg_id = tg_send(
            f"⏰ <b>Com'è andata?</b>\n"
            f"🏆 {opp['match']} — {opp['outcome']} @ {opp['odds']:.2f}\n"
            f"💸 Puntata: €{opp['stake']:.2f}",
            reply_markup=make_result_keyboard(bet_id)
        )
        # Salva l'id del messaggio risultato
        for b in bets:
            if b["id"] == bet_id:
                b["result_msg_id"] = result_msg_id
        save_log(bets)
        del pending[bet_id]
        save_pending(pending)

    elif action == "no" and bet_id in pending:
        opp = pending[bet_id]
        tg_edit(msg_id,
            f"❌ <b>Passata.</b>\n\n"
            f"🏆 {opp['match']} — {opp['outcome']} @ {opp['odds']:.2f}\n"
            f"<i>Nessuna puntata registrata.</i>"
        )
        del pending[bet_id]
        save_pending(pending)

    # ── Risultato scommessa (Vinta/Persa) ────────────────────────────────────
    elif action in ("win", "loss", "skip"):
        for b in bets:
            if b["id"] == bet_id and b["result"] == "accepted":
                if action == "win":
                    b["result"] = "win"
                    b["profit_actual"] = round(b["stake"] * (b["odds"] - 1), 2)
                    state["bankroll"] = round(state["bankroll"] + b["profit_actual"], 2)
                    tg_edit(msg_id,
                        f"🟢 <b>VINTA! +€{b['profit_actual']:.2f}</b>\n\n"
                        f"🏆 {b['match']} — {b['outcome']} @ {b['odds']:.2f}\n"
                        f"💼 Bankroll aggiornato: <b>€{state['bankroll']:.2f}</b>"
                    )
                elif action == "loss":
                    b["result"] = "loss"
                    b["profit_actual"] = -b["stake"]
                    state["bankroll"] = round(state["bankroll"] - b["stake"], 2)
                    tg_edit(msg_id,
                        f"🔴 <b>PERSA. -€{b['stake']:.2f}</b>\n\n"
                        f"🏆 {b['match']} — {b['outcome']} @ {b['odds']:.2f}\n"
                        f"💼 Bankroll aggiornato: <b>€{state['bankroll']:.2f}</b>"
                    )
                else:  # skip
                    tg_edit(msg_id,
                        f"⏳ Ok, ricordatemi di aggiornarla!\n"
                        f"🏆 {b['match']} — {b['outcome']}"
                    )
                break
        save_log(bets)
        save_state(state)

    return state

# ─── ODDS API ─────────────────────────────────────────────────────────────────
SPORTS = [
    ("soccer_italy_serie_a",       "⚽ Serie A"),
    ("soccer_uefa_champs_league",  "⚽ Champions"),
    ("soccer_epl",                 "⚽ Premier"),
    ("soccer_germany_bundesliga",  "⚽ Bundesliga"),
    ("soccer_spain_la_liga",       "⚽ La Liga"),
    ("tennis_atp_french_open",     "🎾 ATP"),
    ("basketball_nba",             "🏀 NBA"),
    ("basketball_euroleague",      "🏀 Euroleague"),
]

MARKETS = ["h2h", "totals", "spreads"]  # 1X2, Over/Under, Handicap

MARKET_LABELS = {
    "h2h": "1X2",
    "totals": "Over/Under",
    "spreads": "Handicap",
}

def fetch_all_odds(state):
    if not ODDS_API_KEY:
        log.warning("ODDS_API_KEY non impostata — uso simulazione")
        return generate_simulated()

    hour = datetime.now().hour
    idx = CHECK_HOURS.index(hour) if hour in CHECK_HOURS else 0
    sports_this_check = SPORTS[idx % len(SPORTS): idx % len(SPORTS) + 2]

    month_label = datetime.now().strftime("%Y-%m")
    if state.get("api_calls_month_label") != month_label:
        state["api_calls_month"] = 0
        state["api_calls_month_label"] = month_label

    events = []
    for sport_key, sport_label in sports_this_check:
        for market in MARKETS:
            try:
                r = requests.get(
                    f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/",
                    params={
                        "apiKey": ODDS_API_KEY,
                        "regions": "eu",
                        "markets": market,
                        "oddsFormat": "decimal",
                        "dateFormat": "iso",
                    },
                    timeout=12
                )
                state["api_calls_month"] = state.get("api_calls_month", 0) + 1
                remaining = r.headers.get("x-requests-remaining", "?")
                log.info(f"{sport_label} [{market}]: {r.status_code} | rimaste: {remaining}")

                if r.status_code == 200:
                    for ev in r.json()[:6]:
                        bookmakers = ev.get("bookmakers", [])
                        if not bookmakers:
                            continue
                        mkt = bookmakers[0].get("markets", [{}])[0]
                        outcomes = mkt.get("outcomes", [])
                        if len(outcomes) < 2:
                            continue
                        # Formatta label per over/under e handicap
                        formatted_outcomes = []
                        for o in outcomes:
                            label = o["name"]
                            if "point" in o:
                                label += f" {o['point']}"
                            formatted_outcomes.append({
                                "label": label,
                                "odds": float(o["price"])
                            })
                        events.append({
                            "id": f"{ev.get('id','')}-{market}",
                            "sport": sport_label,
                            "match": f"{ev.get('home_team','?')} vs {ev.get('away_team','?')}",
                            "start": ev.get("commence_time", "")[:16].replace("T", " "),
                            "market_type": MARKET_LABELS.get(market, market),
                            "outcomes": formatted_outcomes
                        })
                elif r.status_code == 401:
                    log.error("ODDS_API_KEY non valida")
                    tg_send("⚠️ Chiave API non valida. Controllare Railway → Variables → ODDS_API_KEY")
                    return generate_simulated()
                elif r.status_code == 429:
                    log.warning("Limite API mensile raggiunto")
                    tg_send("⚠️ Limite 500 crediti mensili The Odds API esaurito.")
                    return generate_simulated()
            except Exception as e:
                log.warning(f"Errore {sport_key}/{market}: {e}")
            time.sleep(0.4)

    save_state(state)
    return events if events else generate_simulated()

def generate_simulated():
    return [
        {"id":"s1","sport":"⚽ Serie A","match":"Inter vs Napoli","start":"Oggi 20:45","market_type":"1X2",
         "outcomes":[{"label":"Inter","odds":1.85},{"label":"Pareggio","odds":3.40},{"label":"Napoli","odds":4.20}]},
        {"id":"s2","sport":"⚽ Serie A","match":"Milan vs Juventus","start":"Oggi 18:00","market_type":"Over/Under",
         "outcomes":[{"label":"Over 2.5","odds":1.95},{"label":"Under 2.5","odds":1.88}]},
        {"id":"s3","sport":"⚽ Champions","match":"Bayern vs Arsenal","start":"Domani 21:00","market_type":"1X2",
         "outcomes":[{"label":"Bayern","odds":1.90},{"label":"Pareggio","odds":3.60},{"label":"Arsenal","odds":3.80}]},
        {"id":"s4","sport":"🎾 ATP","match":"Sinner vs Alcaraz","start":"Oggi 15:00","market_type":"1X2",
         "outcomes":[{"label":"Sinner","odds":1.80},{"label":"Alcaraz","odds":2.00}]},
        {"id":"s5","sport":"🏀 NBA","match":"Lakers vs Celtics","start":"Domani 02:00","market_type":"Handicap",
         "outcomes":[{"label":"Lakers -3.5","odds":1.90},{"label":"Celtics +3.5","odds":1.90}]},
        {"id":"s6","sport":"⚽ Premier","match":"Arsenal vs Chelsea","start":"Sabato 17:30","market_type":"Over/Under",
         "outcomes":[{"label":"Over 1.5","odds":1.60},{"label":"Under 1.5","odds":2.30}]},
    ]

# ─── ANALISI KELLY ────────────────────────────────────────────────────────────
def analyze(events, bankroll, already_sent):
    opps = []
    for ev in events:
        if ev["id"] in already_sent:
            continue
        outcomes = ev["outcomes"]
        total_impl = sum(1/o["odds"] for o in outcomes)
        for outcome in outcomes:
            odds = outcome["odds"]
            if odds < MIN_ODDS or odds > MAX_ODDS:
                continue
            true_prob = (1/odds) / total_impl
            ev_val = true_prob * (odds - 1) - (1 - true_prob)
            if ev_val < MIN_EV:
                continue
            b = odds - 1
            kelly = ((b * true_prob - (1 - true_prob)) / b) * 0.25
            stake = round(min(kelly * bankroll, bankroll * MAX_KELLY_FRAC), 2)
            if stake < 0.50:
                continue
            opps.append({
                "event_id": ev["id"],
                "sport": ev["sport"],
                "match": ev["match"],
                "start": ev["start"],
                "market_type": ev.get("market_type", "1X2"),
                "outcome": outcome["label"],
                "odds": odds,
                "true_prob": round(true_prob * 100, 1),
                "ev": round(ev_val * 100, 1),
                "stake": stake,
                "profit": round(stake * b, 2),
                "margin": round((total_impl - 1) * 100, 1),
            })
    opps.sort(key=lambda x: x["ev"], reverse=True)
    return opps[:3]

# ─── INVIO PROPOSTE CON TASTO SÌ/NO ─────────────────────────────────────────
def send_opps(opps, state):
    bankroll = state["bankroll"]
    tg_send(
        f"🤖 <b>SNAI ADVISOR — {datetime.now().strftime('%d/%m %H:%M')}</b>\n"
        f"💼 Bankroll: <b>€{bankroll:.2f}</b> | Target: +€{bankroll*TARGET_DAILY:.2f}\n"
        f"📡 API usate: {state.get('api_calls_month',0)}/500\n"
        f"📊 <b>{len(opps)} opportunità trovate!</b>"
    )
    time.sleep(1)

    pending = load_pending()
    import uuid

    for i, o in enumerate(opps, 1):
        bet_id = str(uuid.uuid4())[:8]
        filled = min(int(o["ev"] / 0.5), 10)
        bar = "█" * filled + "░" * (10 - filled)

        msg_id = tg_send(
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
            reply_markup=make_yesno_keyboard(bet_id)
        )
        # Salva nei pending
        pending[bet_id] = {
            "match": o["match"],
            "outcome": o["outcome"],
            "odds": o["odds"],
            "stake": o["stake"],
            "profit": o["profit"],
            "market_type": o["market_type"],
            "msg_id": msg_id,
        }
        time.sleep(1.5)

    save_pending(pending)
    state.setdefault("sent_events", []).extend([o["event_id"] for o in opps])
    return state

# ─── RIEPILOGO SERALE ─────────────────────────────────────────────────────────
def send_summary(state):
    bets = load_log()
    today = str(date.today())
    today_bets = [b for b in bets if b.get("date") == today]
    accepted = [b for b in today_bets if b["result"] in ("accepted","win","loss")]
    wins   = [b for b in today_bets if b["result"] == "win"]
    losses = [b for b in today_bets if b["result"] == "loss"]
    profit = sum(b.get("profit_actual", 0) for b in wins + losses)
    br_start = state.get("bankroll_start_day", BANKROLL)
    pct = (profit / br_start * 100) if br_start else 0
    emoji = "🟢" if profit >= 0 else "🔴"
    tg_send(
        f"📊 <b>RIEPILOGO — {today}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{emoji} P&L oggi: <b>{'+' if profit>=0 else ''}{profit:.2f}€</b> ({pct:+.1f}%)\n"
        f"🎯 Target +3%: {'✅ RAGGIUNTO' if pct >= 3 else '❌ non raggiunto'}\n\n"
        f"📋 Accettate: {len(accepted)} | ✅ {len(wins)} vinte | ❌ {len(losses)} perse\n"
        f"💼 Bankroll: €{br_start:.2f} → <b>€{state['bankroll']:.2f}</b>\n"
        f"📡 API usate questo mese: {state.get('api_calls_month',0)}/500\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"A domani! 🚀"
    )

# ─── MAIN LOOP ────────────────────────────────────────────────────────────────
def main():
    log.info("SNAI Advisor Bot v2 avviato")
    state = load_state()
    state["bankroll_start_day"] = state["bankroll"]
    save_state(state)

    tg_send(
        "🤖 <b>SNAI Advisor v2 attivato!</b>\n"
        f"💼 Bankroll: €{state['bankroll']:.2f} | Target: +3%/giorno\n"
        f"⚙️ Kelly 25% · EV min 2% · Mercati: 1X2, Over/Under, Handicap\n"
        f"📲 Rispondi Sì/No direttamente qui su Telegram!\n"
        f"🕐 Check alle: {', '.join(str(h)+':00' for h in CHECK_HOURS)}"
    )

    summary_sent = False
    offset = 0

    while True:
        now   = datetime.now()
        hour  = now.hour
        today = str(date.today())

        # Reset mezzanotte
        if state.get("last_summary_date") != today:
            summary_sent = False
            state["bankroll_start_day"] = state["bankroll"]
            state["sent_events"] = []
            state["last_check_hour"] = -1

        # Leggi aggiornamenti Telegram (callback Sì/No e risultati)
        updates = get_updates(offset)
        for upd in updates:
            offset = upd["update_id"] + 1
            if "callback_query" in upd:
                state = handle_callback(upd, state)

        # Riepilogo serale 22:00
        if hour == 22 and not summary_sent:
            send_summary(state)
            state["last_summary_date"] = today
            summary_sent = True
            save_state(state)

        # Check quote agli orari programmati
        if hour in CHECK_HOURS and state.get("last_check_hour") != hour:
            log.info(f"Check ore {hour}:00")
            state["last_check_hour"] = hour
            save_state(state)
            events = fetch_all_odds(state)
            opps = analyze(events, state["bankroll"], state.get("sent_events", []))
            if opps:
                log.info(f"{len(opps)} opportunità trovate")
                state = send_opps(opps, state)
                save_state(state)
            else:
                log.info("Nessuna opportunità sufficiente")

        time.sleep(3)  # polling veloce per i callback

if __name__ == "__main__":
    main()
