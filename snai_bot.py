#!/usr/bin/env python3
"""
SNAI Advisor Bot
- 1 sola richiesta API ogni 2 ore (max ~360/mese, nei limiti gratuiti)
- Scarica tutti gli sport in una chiamata sola
- Analisi Kelly conservativo, propone solo EV positivo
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

BANKROLL       = 100.0
TARGET_DAILY   = 0.03
MIN_VALUE_EDGE = 0.02    # EV minimo 2%
MAX_KELLY_FRAC = 0.05    # max 5% bankroll per scommessa
MIN_ODDS       = 1.50
MAX_ODDS       = 4.00
CHECK_HOURS    = [9, 11, 13, 15, 17, 19, 21]  # 7 check al giorno = ~210 richieste/mese

STATE_FILE = Path("/tmp/state.json")
LOG_FILE   = Path("/tmp/bets_log.json")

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
        "api_calls_month_label": ""
    }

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
        log.error("TELEGRAM_TOKEN o CHAT_ID mancanti in Railway Variables!")
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json={"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"},
            timeout=10
        )
        if r.status_code != 200:
            log.error(f"Telegram error: {r.text}")
            return False
        return True
    except Exception as e:
        log.error(f"Telegram exception: {e}")
        return False

# ─── ODDS API — 1 SOLA RICHIESTA AGGREGATA ───────────────────────────────────
SPORTS = [
    ("soccer_italy_serie_a",        "⚽ Serie A"),
    ("soccer_uefa_champs_league",   "⚽ Champions"),
    ("soccer_epl",                  "⚽ Premier"),
    ("soccer_germany_bundesliga",   "⚽ Bundesliga"),
    ("soccer_spain_la_liga",        "⚽ La Liga"),
    ("tennis_atp_french_open",      "🎾 ATP"),
    ("basketball_nba",              "🏀 NBA"),
    ("basketball_euroleague",       "🏀 Euroleague"),
]

def fetch_all_odds(state):
    """
    Fa UNA richiesta per sport, ma solo per gli sport attivi in questo momento.
    Ruota gli sport: ogni check copre 2 sport → 14 richieste/giorno → ~420/mese.
    Se non c'è chiave API usa dati simulati.
    """
    if not ODDS_API_KEY:
        log.warning("ODDS_API_KEY non impostata — uso simulazione")
        return generate_simulated()

    # Ruota: prendi 2 sport diversi ad ogni check basandoti sull'ora
    hour = datetime.now().hour
    idx = (CHECK_HOURS.index(hour) if hour in CHECK_HOURS else 0)
    sports_this_check = SPORTS[idx % len(SPORTS): idx % len(SPORTS) + 2]

    # Aggiorna contatore API
    month_label = datetime.now().strftime("%Y-%m")
    if state.get("api_calls_month_label") != month_label:
        state["api_calls_month"] = 0
        state["api_calls_month_label"] = month_label

    events = []
    for sport_key, sport_label in sports_this_check:
        try:
            r = requests.get(
                f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/",
                params={
                    "apiKey": ODDS_API_KEY,
                    "regions": "eu",
                    "markets": "h2h",
                    "oddsFormat": "decimal",
                    "dateFormat": "iso",
                },
                timeout=12
            )
            state["api_calls_month"] = state.get("api_calls_month", 0) + 1
            remaining = r.headers.get("x-requests-remaining", "?")
            log.info(f"{sport_label}: status {r.status_code} | richieste rimaste: {remaining}")

            if r.status_code == 200:
                for ev in r.json()[:8]:
                    bookmakers = ev.get("bookmakers", [])
                    if not bookmakers:
                        continue
                    market = bookmakers[0].get("markets", [{}])[0]
                    outcomes = market.get("outcomes", [])
                    if len(outcomes) < 2:
                        continue
                    events.append({
                        "id": ev.get("id", ""),
                        "sport": sport_label,
                        "match": f"{ev.get('home_team','?')} vs {ev.get('away_team','?')}",
                        "start": ev.get("commence_time", "")[:16].replace("T", " "),
                        "outcomes": [
                            {"label": o["name"], "odds": float(o["price"])}
                            for o in outcomes
                        ]
                    })
            elif r.status_code == 401:
                log.error("ODDS_API_KEY non valida")
                tg("⚠️ <b>Errore:</b> chiave API The Odds non valida. Controllare Railway Variables.")
                break
            elif r.status_code == 429:
                log.warning("Limite API raggiunto per questo mese")
                tg("⚠️ Limite 500 richieste mensili The Odds API raggiunto.")
                break
        except Exception as e:
            log.warning(f"Errore fetch {sport_key}: {e}")
        time.sleep(0.5)

    save_state(state)
    return events if events else generate_simulated()

def generate_simulated():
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

        for outcome in outcomes:
            odds = outcome["odds"]
            if odds < MIN_ODDS or odds > MAX_ODDS:
                continue
            true_prob = (1/odds) / total_impl
            ev_val = true_prob * (odds - 1) - (1 - true_prob)
            if ev_val < MIN_VALUE_EDGE:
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

# ─── MESSAGGI TELEGRAM ───────────────────────────────────────────────────────
def send_opps(opps, bankroll, state):
    tg(
        f"🤖 <b>SNAI ADVISOR — {datetime.now().strftime('%d/%m %H:%M')}</b>\n"
        f"💼 Bankroll: <b>€{bankroll:.2f}</b> | Target oggi: +€{bankroll*TARGET_DAILY:.2f}\n"
        f"📡 Richieste API usate questo mese: {state.get('api_calls_month', 0)}/500\n"
        f"📊 <b>{len(opps)} opportunità trovate:</b>"
    )
    time.sleep(1)
    for i, o in enumerate(opps, 1):
        filled = min(int(o["ev"] / 0.5), 10)
        bar = "█" * filled + "░" * (10 - filled)
        tg(
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🎯 <b>OPPORTUNITÀ #{i}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{o['sport']} | {o['start']}\n"
            f"🏆 <b>{o['match']}</b>\n"
            f"✅ Gioca: <b>{o['outcome']}</b> @ <b>{o['odds']:.2f}</b>\n\n"
            f"🔬 Prob. reale: {o['true_prob']}% | EV: +{o['ev']}%\n"
            f"📉 Margine bookmaker: {o['margin']}%\n\n"
            f"💰 Puntata Kelly 25%: <b>€{o['stake']:.2f}</b>\n"
            f"   → Profitto se vinci: <b>+€{o['profit']:.2f}</b>\n\n"
            f"📈 [{bar}] +{o['ev']}% EV"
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
    wins   = [b for b in today_bets if b.get("result") == "win"]
    losses = [b for b in today_bets if b.get("result") == "loss"]
    profit = sum(b.get("profit", 0) for b in wins) - sum(b.get("stake", 0) for b in losses)
    br_start = state.get("bankroll_start_day", BANKROLL)
    pct = (profit / br_start * 100) if br_start else 0
    emoji = "🟢" if profit >= 0 else "🔴"
    tg(
        f"📊 <b>RIEPILOGO GIORNALIERO — {today}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{emoji} P&L oggi: <b>{'+' if profit>=0 else ''}{profit:.2f}€</b> ({pct:+.1f}%)\n"
        f"🎯 Target +3%: {'✅ RAGGIUNTO' if pct >= 3 else '❌ non raggiunto'}\n\n"
        f"📋 Proposte: {len(today_bets)} | ✅ {len(wins)} vinte | ❌ {len(losses)} perse\n"
        f"💼 Bankroll: €{br_start:.2f} → €{br_start+profit:.2f}\n"
        f"📡 API usate questo mese: {state.get('api_calls_month', 0)}/500\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"A domani! 🚀"
    )

# ─── MAIN LOOP ────────────────────────────────────────────────────────────────
def main():
    log.info("SNAI Advisor Bot avviato")
    tg(
        "🤖 <b>SNAI Advisor attivato!</b>\n"
        f"💼 Bankroll: €{BANKROLL:.2f} | Target: +3%/giorno\n"
        f"⚙️ Kelly 25% · EV min 2% · Quote 1.5–4.0\n"
        f"📡 Check alle ore: {', '.join(str(h)+':00' for h in CHECK_HOURS)}\n"
        f"💾 Consumo API: ~{len(CHECK_HOURS)*2*30} richieste/mese (su 500)"
    )

    state = load_state()
    state["bankroll_start_day"] = state["bankroll"]
    save_state(state)

    summary_sent = False

    while True:
        now  = datetime.now()
        hour = now.hour
        today = str(date.today())

        # Reset mezzanotte
        if state.get("last_summary_date") != today:
            summary_sent = False
            state["bankroll_start_day"] = state["bankroll"]
            state["sent_events"] = []
            state["last_check_hour"] = -1

        # Riepilogo serale alle 22:00
        if hour == 22 and not summary_sent:
            send_summary(state)
            state["last_summary_date"] = today
            summary_sent = True
            save_state(state)

        # Check alle ore programmate (una volta per ora)
        if hour in CHECK_HOURS and state.get("last_check_hour") != hour:
            log.info(f"Check ore {hour}:00 — fetching odds...")
            state["last_check_hour"] = hour
            save_state(state)

            events = fetch_all_odds(state)
            opps   = analyze(events, state["bankroll"], state.get("sent_events", []))

            if opps:
                log.info(f"Trovate {len(opps)} opportunità — invio Telegram")
                send_opps(opps, state["bankroll"], state)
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
                log.info("Nessuna opportunità con EV sufficiente")

        time.sleep(60)

if __name__ == "__main__":
    main()
