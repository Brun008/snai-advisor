#!/usr/bin/env python3
"""
SNAI Advisor Bot
Usa The Odds API (gratuita) per quote reali su tutti gli sport.
Analizza con Kelly conservativo e invia proposte su Telegram.
"""

import os
import requests
import json
import time
import logging
from datetime import datetime, date
from pathlib import Path

# ─── CONFIGURAZIONE ───────────────────────────────────────────────────────────
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID        = os.environ.get("CHAT_ID", "")
ODDS_API_KEY   = os.environ.get("ODDS_API_KEY", "")

BANKROLL          = 100.0
TARGET_DAILY      = 0.03
MIN_VALUE_EDGE    = 0.02   # 2% EV minimo
MAX_KELLY_FRAC    = 0.05   # max 5% bankroll per scommessa
MIN_ODDS          = 1.50
MAX_ODDS          = 4.00

STATE_FILE   = Path("/tmp/state.json")
LOG_FILE     = Path("/tmp/bets_log.json")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("snai_bot")

# ─── STATO ───────────────────────────────────────────────────────────────────
def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"bankroll": BANKROLL, "bankroll_start_day": BANKROLL,
            "last_summary_date": None, "sent_events": []}

def save_state(s):
    STATE_FILE.write_text(json.dumps(s, indent=2, ensure_ascii=False))

def load_log():
    if LOG_FILE.exists():
        return json.loads(LOG_FILE.read_text())
    return []

def append_log(bet):
    data = load_log()
    data.append(bet)
    LOG_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False))

# ─── TELEGRAM ────────────────────────────────────────────────────────────────
def tg(text):
    if not TELEGRAM_TOKEN or not CHAT_ID:
        log.error("Token o Chat ID mancanti nelle variabili Railway!")
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json={"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"},
            timeout=10
        )
        ok = r.status_code == 200
        if not ok:
            log.error(f"Telegram error: {r.text}")
        return ok
    except Exception as e:
        log.error(f"Telegram exception: {e}")
        return False

# ─── ODDS API ────────────────────────────────────────────────────────────────
SPORTS = [
    "soccer_italy_serie_a",
    "soccer_uefa_champs_league",
    "soccer_epl",
    "soccer_germany_bundesliga",
    "soccer_spain_la_liga",
    "tennis_atp_french_open",
    "basketball_nba",
    "basketball_euroleague",
]

SPORT_EMOJI = {
    "soccer": "⚽",
    "tennis": "🎾",
    "basketball": "🏀",
    "americanfootball": "🏈",
    "baseball": "⚾",
}

def get_emoji(sport_key):
    for k, v in SPORT_EMOJI.items():
        if k in sport_key:
            return v
    return "🏆"

def fetch_odds():
    if not ODDS_API_KEY:
        log.warning("ODDS_API_KEY non impostata — uso dati simulati")
        return generate_simulated()

    events = []
    for sport in SPORTS:
        try:
            r = requests.get(
                f"https://api.the-odds-api.com/v4/sports/{sport}/odds/",
                params={
                    "apiKey": ODDS_API_KEY,
                    "regions": "eu",
                    "markets": "h2h",
                    "oddsFormat": "decimal",
                    "dateFormat": "iso",
                },
                timeout=10
            )
            if r.status_code == 200:
                data = r.json()
                log.info(f"{sport}: {len(data)} eventi")
                for ev in data[:10]:
                    bookmakers = ev.get("bookmakers", [])
                    if not bookmakers:
                        continue
                    # Prendi il primo bookmaker disponibile
                    market = bookmakers[0].get("markets", [{}])[0]
                    outcomes = market.get("outcomes", [])
                    if len(outcomes) < 2:
                        continue
                    events.append({
                        "id": ev.get("id", ""),
                        "sport": get_emoji(sport) + " " + ev.get("sport_title", sport),
                        "match": f"{ev.get('home_team','?')} vs {ev.get('away_team','?')}",
                        "start": ev.get("commence_time", "")[:16].replace("T", " "),
                        "outcomes": [
                            {"label": o["name"], "odds": float(o["price"])}
                            for o in outcomes
                        ]
                    })
            elif r.status_code == 401:
                log.error("ODDS_API_KEY non valida")
                break
            elif r.status_code == 429:
                log.warning("Limite richieste Odds API raggiunto")
                break
        except Exception as e:
            log.warning(f"{sport} error: {e}")
        time.sleep(0.5)

    return events if events else generate_simulated()

def generate_simulated():
    log.info("Uso dati simulati realistici")
    return [
        {"id":"sim1","sport":"⚽ Serie A","match":"Inter vs Napoli","start":"Oggi 20:45",
         "outcomes":[{"label":"Inter","odds":1.85},{"label":"Pareggio","odds":3.40},{"label":"Napoli","odds":4.20}]},
        {"id":"sim2","sport":"⚽ Serie A","match":"Milan vs Juventus","start":"Oggi 18:00",
         "outcomes":[{"label":"Milan","odds":2.10},{"label":"Pareggio","odds":3.20},{"label":"Juventus","odds":3.50}]},
        {"id":"sim3","sport":"🎾 ATP","match":"Sinner vs Alcaraz","start":"Oggi 15:00",
         "outcomes":[{"label":"Sinner","odds":1.80},{"label":"Alcaraz","odds":2.00}]},
        {"id":"sim4","sport":"🏀 NBA","match":"Lakers vs Celtics","start":"Domani 02:00",
         "outcomes":[{"label":"Lakers","odds":2.15},{"label":"Celtics","odds":1.70}]},
        {"id":"sim5","sport":"⚽ Champions","match":"Bayern vs Arsenal","start":"Domani 21:00",
         "outcomes":[{"label":"Bayern","odds":1.90},{"label":"Pareggio","odds":3.60},{"label":"Arsenal","odds":3.80}]},
    ]

# ─── ANALISI KELLY ────────────────────────────────────────────────────────────
def analyze(events, bankroll, already_sent):
    opps = []
    for ev in events:
        if ev["id"] in already_sent:
            continue
        outcomes = ev["outcomes"]
        total_impl = sum(1/o["odds"] for o in outcomes)

        for i, outcome in enumerate(outcomes):
            odds = outcome["odds"]
            if odds < MIN_ODDS or odds > MAX_ODDS:
                continue
            true_prob = (1/odds) / total_impl  # normalizza togliendo margine
            ev_val = true_prob * (odds - 1) - (1 - true_prob)
            if ev_val < MIN_VALUE_EDGE:
                continue
            # Kelly frazionato 25%
            b = odds - 1
            kelly = ((b * true_prob - (1-true_prob)) / b) * 0.25
            stake = round(min(kelly * bankroll, bankroll * MAX_KELLY_FRAC), 2)
            if stake < 0.50:
                continue
            opps.append({
                "event_id": ev["id"],
                "sport": ev["sport"],
                "match": ev["match"],
                "start": ev["start"],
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

# ─── MESSAGGI ────────────────────────────────────────────────────────────────
def send_opps(opps, bankroll):
    tg(
        f"🤖 <b>SNAI ADVISOR — {datetime.now().strftime('%d/%m %H:%M')}</b>\n"
        f"💼 Bankroll: <b>€{bankroll:.2f}</b> | Target: +€{bankroll*TARGET_DAILY:.2f}\n"
        f"📊 Trovate <b>{len(opps)}</b> opportunità con valore positivo:"
    )
    time.sleep(1)
    for i, o in enumerate(opps, 1):
        bar = "█" * min(int(o["ev"]/0.5), 10) + "░" * max(10 - int(o["ev"]/0.5), 0)
        tg(
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🎯 <b>OPPORTUNITÀ #{i}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{o['sport']} | {o['start']}\n"
            f"🏆 <b>{o['match']}</b>\n"
            f"✅ Gioca: <b>{o['outcome']}</b> @ <b>{o['odds']:.2f}</b>\n\n"
            f"🔬 Prob. reale: {o['true_prob']}% | EV: +{o['ev']}%\n"
            f"📉 Margine book: {o['margin']}%\n\n"
            f"💰 Puntata Kelly: <b>€{o['stake']:.2f}</b>\n"
            f"   → Profitto se vinci: <b>+€{o['profit']:.2f}</b>\n\n"
            f"📈 Valore: [{bar}] +{o['ev']}%"
        )
        time.sleep(1.2)
    tg(
        f"⚠️ <i>Analisi statistica, non certezza.\n"
        f"Piazza manualmente su SNAI dopo aver valutato.</i>\n"
        f"💸 Totale puntate consigliate: €{sum(o['stake'] for o in opps):.2f}"
    )

def send_summary(state):
    logs = load_log()
    today = str(date.today())
    today_bets = [b for b in logs if b.get("date") == today]
    wins = [b for b in today_bets if b.get("result") == "win"]
    losses = [b for b in today_bets if b.get("result") == "loss"]
    profit = sum(b.get("profit", 0) for b in wins) - sum(b.get("stake", 0) for b in losses)
    br_start = state.get("bankroll_start_day", BANKROLL)
    pct = (profit / br_start * 100) if br_start else 0
    emoji = "🟢" if profit >= 0 else "🔴"
    tg(
        f"📊 <b>RIEPILOGO — {today}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{emoji} P&L oggi: <b>{'+' if profit>=0 else ''}{profit:.2f}€</b> ({pct:+.1f}%)\n"
        f"🎯 Target +3%: {'✅ RAGGIUNTO' if pct >= 3 else '❌ non raggiunto'}\n\n"
        f"📋 Proposte: {len(today_bets)} | ✅ {len(wins)} | ❌ {len(losses)}\n"
        f"💼 Bankroll: €{br_start:.2f} → €{br_start+profit:.2f}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"A domani! 🚀"
    )

# ─── MAIN LOOP ────────────────────────────────────────────────────────────────
def main():
    log.info("SNAI Advisor Bot avviato")
    tg(
        "🤖 <b>SNAI Advisor attivato!</b>\n"
        f"💼 Bankroll: €{BANKROLL:.2f}\n"
        f"🎯 Target: +3%/giorno\n"
        f"⚙️ Strategia: Kelly 25% · EV min 2% · Quote 1.5–4.0\n"
        f"🔍 Analizzo tutti gli sport disponibili..."
    )

    state = load_state()
    state["bankroll_start_day"] = state["bankroll"]
    save_state(state)

    last_check = 0
    summary_sent = False
    CHECK_INTERVAL = 1800  # 30 minuti

    while True:
        now = datetime.now()
        today = str(date.today())

        # Reset mezzanotte
        if state.get("last_summary_date") != today:
            summary_sent = False
            state["bankroll_start_day"] = state["bankroll"]
            state["sent_events"] = []

        # Riepilogo serale 22:30
        if now.hour == 22 and now.minute >= 30 and not summary_sent:
            send_summary(state)
            state["last_summary_date"] = today
            summary_sent = True
            save_state(state)

        # Analisi quote (9-23, ogni 30 min)
        if 9 <= now.hour <= 23 and time.time() - last_check >= CHECK_INTERVAL:
            log.info("Analisi quote in corso...")
            events = fetch_odds()
            opps = analyze(events, state["bankroll"], state.get("sent_events", []))
            if opps:
                log.info(f"Trovate {len(opps)} opportunità")
                send_opps(opps, state["bankroll"])
                for o in opps:
                    state.setdefault("sent_events", []).append(o["event_id"])
                    append_log({
                        "date": today,
                        "time": now.strftime("%H:%M"),
                        "match": o["match"],
                        "outcome": o["outcome"],
                        "odds": o["odds"],
                        "stake": o["stake"],
                        "profit": o["profit"],
                        "result": "pending"
                    })
                save_state(state)
            else:
                log.info("Nessuna opportunità sufficiente")
            last_check = time.time()

        time.sleep(60)

if __name__ == "__main__":
    main()
