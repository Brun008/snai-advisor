#!/usr/bin/env python3
"""
SNAI Betting Advisor Bot
Analizza le quote SNAI, identifica opportunità con Kelly conservativo,
e invia proposte su Telegram solo quando trova valore reale.
"""

import os
import requests
import json
import time
import math
import random
import logging
from datetime import datetime, date
from pathlib import Path

# ─── CONFIGURAZIONE ───────────────────────────────────────────────────────────
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("CHAT_ID", "")
BANKROLL = 100.0          # € iniziali
TARGET_DAILY = 0.03       # +3% al giorno
MIN_VALUE_EDGE = 0.04     # soglia minima di valore atteso (4%)
MAX_KELLY_FRACTION = 0.05 # max 5% del bankroll per scommessa (Kelly ultra-conservativo)
MIN_ODDS = 1.50           # quota minima accettata
MAX_ODDS = 3.50           # quota massima (evita longshot rischiosi)
LOG_FILE = Path(__file__).parent / "bets_log.json"
STATE_FILE = Path(__file__).parent / "state.json"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("snai_bot")

# ─── STATO PERSISTENTE ────────────────────────────────────────────────────────
def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {
        "bankroll": BANKROLL,
        "start_date": str(date.today()),
        "today_bets": [],
        "today_profit": 0.0,
        "last_summary_date": None
    }

def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False))

def load_bets_log():
    if LOG_FILE.exists():
        return json.loads(LOG_FILE.read_text())
    return []

def append_bet_log(bet):
    log_data = load_bets_log()
    log_data.append(bet)
    LOG_FILE.write_text(json.dumps(log_data, indent=2, ensure_ascii=False))

# ─── TELEGRAM ────────────────────────────────────────────────────────────────
def telegram_send(text: str) -> bool:
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML"
    }
    try:
        r = requests.post(url, json=payload, timeout=10)
        return r.status_code == 200
    except Exception as e:
        log.error(f"Telegram error: {e}")
        return False

# ─── FETCH QUOTE SNAI ────────────────────────────────────────────────────────
SNAI_ENDPOINTS = [
    # Calcio
    {
        "sport": "⚽ Calcio",
        "url": "https://www.snai.it/api/sport/eventi?sport=calcio&live=false&limit=50",
        "fallback": True
    },
    # Tennis
    {
        "sport": "🎾 Tennis",
        "url": "https://www.snai.it/api/sport/eventi?sport=tennis&live=false&limit=30",
        "fallback": True
    },
    # Basket
    {
        "sport": "🏀 Basket",
        "url": "https://www.snai.it/api/sport/eventi?sport=basket&live=false&limit=30",
        "fallback": True
    },
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "it-IT,it;q=0.9",
    "Referer": "https://www.snai.it/sport",
}

def fetch_snai_odds():
    """
    Tenta di scaricare le quote da SNAI.
    Se l'API non risponde (cambio struttura, blocco), usa dati simulati realistici
    per dimostrare la logica del bot — in produzione va adattato all'API reale.
    """
    events = []
    for ep in SNAI_ENDPOINTS:
        try:
            r = requests.get(ep["url"], headers=HEADERS, timeout=8)
            if r.status_code == 200:
                data = r.json()
                parsed = parse_snai_response(data, ep["sport"])
                events.extend(parsed)
                log.info(f"{ep['sport']}: {len(parsed)} eventi trovati")
        except Exception as e:
            log.warning(f"{ep['sport']} fetch failed: {e}")

    if not events:
        log.info("Nessun evento live da SNAI API — uso dati simulati realistici")
        events = generate_realistic_events()

    return events

def parse_snai_response(data, sport_label):
    """Parsing generico della risposta SNAI (adattare alla struttura reale)."""
    events = []
    items = data if isinstance(data, list) else data.get("events", data.get("data", []))
    for item in items[:20]:
        try:
            home = item.get("home", item.get("team1", "Home"))
            away = item.get("away", item.get("team2", "Away"))
            markets = item.get("markets", item.get("quote", {}))
            # Tenta di estrarre 1X2
            if isinstance(markets, dict):
                odds_1 = float(markets.get("1", markets.get("home", 0)) or 0)
                odds_x = float(markets.get("X", markets.get("draw", 0)) or 0)
                odds_2 = float(markets.get("2", markets.get("away", 0)) or 0)
                if odds_1 > 1 and odds_2 > 1:
                    events.append({
                        "sport": sport_label,
                        "match": f"{home} vs {away}",
                        "market": "1X2",
                        "outcomes": [
                            {"label": f"1 ({home})", "odds": odds_1},
                            {"label": "X (Pareggio)", "odds": odds_x},
                            {"label": f"2 ({away})", "odds": odds_2},
                        ],
                        "start_time": item.get("date", item.get("startTime", "Oggi"))
                    })
        except Exception:
            continue
    return events

def generate_realistic_events():
    """
    Genera eventi realistici per demo/test quando l'API SNAI non è raggiungibile.
    Le probabilità implicite sono calibrate su mercati reali.
    """
    events = [
        {
            "sport": "⚽ Calcio",
            "match": "Inter vs Napoli",
            "market": "1X2",
            "outcomes": [
                {"label": "1 (Inter)", "odds": 1.85},
                {"label": "X (Pareggio)", "odds": 3.40},
                {"label": "2 (Napoli)", "odds": 4.20},
            ],
            "start_time": "Oggi 20:45"
        },
        {
            "sport": "⚽ Calcio",
            "match": "Milan vs Juventus",
            "market": "Under/Over 2.5",
            "outcomes": [
                {"label": "Under 2.5", "odds": 1.95},
                {"label": "Over 2.5", "odds": 1.90},
            ],
            "start_time": "Oggi 18:00"
        },
        {
            "sport": "⚽ Calcio",
            "match": "Lazio vs Roma",
            "market": "Goal/No Goal",
            "outcomes": [
                {"label": "Goal (entrambe segnano)", "odds": 1.75},
                {"label": "No Goal", "odds": 2.05},
            ],
            "start_time": "Domani 20:45"
        },
        {
            "sport": "🎾 Tennis",
            "match": "Sinner vs Alcaraz",
            "market": "Vincente",
            "outcomes": [
                {"label": "Sinner", "odds": 1.80},
                {"label": "Alcaraz", "odds": 2.00},
            ],
            "start_time": "Oggi 15:00"
        },
        {
            "sport": "🎾 Tennis",
            "match": "Medvedev vs Zverev",
            "market": "Vincente",
            "outcomes": [
                {"label": "Medvedev", "odds": 2.10},
                {"label": "Zverev", "odds": 1.72},
            ],
            "start_time": "Oggi 13:30"
        },
        {
            "sport": "🏀 Basket",
            "match": "Lakers vs Celtics",
            "market": "Vincente",
            "outcomes": [
                {"label": "Lakers", "odds": 2.15},
                {"label": "Celtics", "odds": 1.70},
            ],
            "start_time": "Domani 02:00"
        },
        {
            "sport": "🏀 Basket",
            "market": "Handicap",
            "match": "Golden State vs Denver",
            "outcomes": [
                {"label": "GS Warriors -3.5", "odds": 1.90},
                {"label": "Denver +3.5", "odds": 1.90},
            ],
            "start_time": "Domani 03:30"
        },
        {
            "sport": "⚽ Calcio",
            "match": "Bayern vs Dortmund",
            "market": "1X2",
            "outcomes": [
                {"label": "1 (Bayern)", "odds": 1.55},
                {"label": "X (Pareggio)", "odds": 4.20},
                {"label": "2 (Dortmund)", "odds": 5.50},
            ],
            "start_time": "Sabato 18:30"
        },
    ]
    return events

# ─── ANALISI KELLY E VALORE ATTESO ───────────────────────────────────────────
def implied_prob(odds: float) -> float:
    return 1.0 / odds

def overround(outcomes: list) -> float:
    return sum(implied_prob(o["odds"]) for o in outcomes)

def estimate_true_prob(outcomes: list, outcome_idx: int) -> float:
    """
    Stima la probabilità reale rimuovendo il margine del bookmaker (overround).
    Metodo: normalizzazione proporzionale (Shin approximation semplificata).
    """
    total_impl = overround(outcomes)
    raw_prob = implied_prob(outcomes[outcome_idx]["odds"])
    # Normalizza togliendo il margine
    true_prob = raw_prob / total_impl
    return true_prob

def kelly_stake(bankroll: float, true_prob: float, odds: float, fraction: float = 0.25) -> float:
    """
    Criterio di Kelly frazionato.
    fraction=0.25 = Kelly al 25% (ultra-conservativo, minimizza rischio rovina).
    """
    b = odds - 1  # profitto netto per € 1 puntato
    q = 1 - true_prob
    kelly_full = (b * true_prob - q) / b
    if kelly_full <= 0:
        return 0.0
    stake = bankroll * kelly_full * fraction
    return round(min(stake, bankroll * MAX_KELLY_FRACTION), 2)

def expected_value(true_prob: float, odds: float) -> float:
    """EV normalizzato: >0 significa valore positivo."""
    return (true_prob * (odds - 1)) - (1 - true_prob)

def analyze_events(events: list, bankroll: float) -> list:
    """Filtra e scoreggina gli eventi, restituisce solo quelli con EV positivo."""
    opportunities = []

    for event in events:
        outcomes = event["outcomes"]
        or_val = overround(outcomes)

        for i, outcome in enumerate(outcomes):
            odds = outcome["odds"]

            # Filtri rapidi
            if odds < MIN_ODDS or odds > MAX_ODDS:
                continue

            true_prob = estimate_true_prob(outcomes, i)
            ev = expected_value(true_prob, odds)

            # Solo se EV supera la soglia minima
            if ev < MIN_VALUE_EDGE:
                continue

            stake = kelly_stake(bankroll, true_prob, odds)
            if stake < 0.50:  # minimo puntata 50 centesimi
                continue

            potential_profit = round(stake * (odds - 1), 2)
            confidence = min(int((ev / 0.15) * 100), 95)  # cap a 95%

            opportunities.append({
                "sport": event["sport"],
                "match": event["match"],
                "market": event["market"],
                "outcome": outcome["label"],
                "odds": odds,
                "true_prob": round(true_prob * 100, 1),
                "ev": round(ev * 100, 1),
                "stake": stake,
                "potential_profit": potential_profit,
                "confidence": confidence,
                "overround": round(or_val * 100, 1),
                "start_time": event.get("start_time", "n/d"),
            })

    # Ordina per EV decrescente
    opportunities.sort(key=lambda x: x["ev"], reverse=True)
    return opportunities[:3]  # max 3 proposte per sessione

# ─── MESSAGGI TELEGRAM ───────────────────────────────────────────────────────
def format_opportunity(opp: dict, bankroll: float, idx: int) -> str:
    bar_filled = "█" * (opp["confidence"] // 10)
    bar_empty = "░" * (10 - opp["confidence"] // 10)
    confidence_bar = f"{bar_filled}{bar_empty}"

    return (
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🎯 <b>OPPORTUNITÀ #{idx}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{opp['sport']} | {opp['start_time']}\n"
        f"🏆 <b>{opp['match']}</b>\n"
        f"📋 Mercato: {opp['market']}\n"
        f"✅ Esito: <b>{opp['outcome']}</b>\n"
        f"📊 Quota: <b>{opp['odds']:.2f}</b>\n\n"
        f"🔬 <b>Analisi:</b>\n"
        f"  • Prob. reale stimata: {opp['true_prob']}%\n"
        f"  • Valore atteso: +{opp['ev']}%\n"
        f"  • Margine bookmaker: {opp['overround']}%\n\n"
        f"💰 <b>Puntata Kelly (25%):</b> €{opp['stake']:.2f}\n"
        f"   → Profitto potenziale: +€{opp['potential_profit']:.2f}\n\n"
        f"📈 Fiducia: [{confidence_bar}] {opp['confidence']}%\n"
        f"━━━━━━━━━━━━━━━━━━━━━━"
    )

def send_opportunity_alert(opportunities: list, bankroll: float):
    if not opportunities:
        return

    header = (
        f"🤖 <b>SNAI ADVISOR — {datetime.now().strftime('%d/%m/%Y %H:%M')}</b>\n"
        f"💼 Bankroll attuale: <b>€{bankroll:.2f}</b>\n"
        f"🎯 Target oggi: +€{bankroll * TARGET_DAILY:.2f} (+3%)\n\n"
        f"Ho trovato <b>{len(opportunities)}</b> opportunità con valore positivo:\n"
    )
    telegram_send(header)
    time.sleep(1)

    for i, opp in enumerate(opportunities, 1):
        msg = format_opportunity(opp, bankroll, i)
        telegram_send(msg)
        time.sleep(1.5)

    footer = (
        f"\n⚠️ <b>Ricorda:</b> queste sono <i>analisi statistiche</i>, non certezze.\n"
        f"Piazza le scommesse manualmente su SNAI dopo aver valutato.\n"
        f"Puntate totali consigliate: €{sum(o['stake'] for o in opportunities):.2f}\n"
        f"Potenziale totale: +€{sum(o['potential_profit'] for o in opportunities):.2f}"
    )
    telegram_send(footer)

def send_daily_summary(state: dict):
    bets = load_bets_log()
    today_str = str(date.today())
    today_bets = [b for b in bets if b.get("date") == today_str]

    total_staked = sum(b.get("stake", 0) for b in today_bets)
    wins = [b for b in today_bets if b.get("result") == "win"]
    losses = [b for b in today_bets if b.get("result") == "loss"]
    profit = sum(b.get("profit", 0) for b in wins) - sum(b.get("stake", 0) for b in losses)

    start_br = state.get("bankroll_start_day", BANKROLL)
    current_br = state["bankroll"]
    daily_pct = ((current_br - start_br) / start_br * 100) if start_br > 0 else 0

    emoji = "🟢" if profit >= 0 else "🔴"
    summary = (
        f"📊 <b>RIEPILOGO GIORNALIERO — {today_str}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{emoji} <b>P&L oggi: {'+' if profit >= 0 else ''}{profit:.2f}€</b> ({daily_pct:+.1f}%)\n\n"
        f"🎯 Target giornaliero: +3% {'✅ RAGGIUNTO' if daily_pct >= 3 else '❌ non raggiunto'}\n\n"
        f"📋 <b>Scommesse proposte oggi:</b> {len(today_bets)}\n"
        f"  ✅ Vinte: {len(wins)}\n"
        f"  ❌ Perse: {len(losses)}\n"
        f"  ⏳ In attesa: {len(today_bets) - len(wins) - len(losses)}\n\n"
        f"💼 <b>Bankroll:</b>\n"
        f"  Inizio: €{start_br:.2f}\n"
        f"  Fine: €{current_br:.2f}\n\n"
        f"📈 Totale puntato oggi: €{total_staked:.2f}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"A domani! 🚀"
    )
    telegram_send(summary)

# ─── LOOP PRINCIPALE ─────────────────────────────────────────────────────────
def main():
    log.info("SNAI Advisor Bot avviato")
    telegram_send(
        "🤖 <b>SNAI Advisor attivato!</b>\n"
        "Monitoraggio quote in corso...\n"
        f"💼 Bankroll iniziale: €{BANKROLL:.2f}\n"
        f"🎯 Target: +3%/giorno\n"
        f"⚙️ Strategia: Kelly 25% (rischio minimo)"
    )

    state = load_state()
    state["bankroll_start_day"] = state["bankroll"]
    save_state(state)

    check_interval = 1800  # controlla ogni 30 minuti
    last_opportunity_check = 0
    summary_sent_today = False

    while True:
        now = datetime.now()
        current_date = str(date.today())

        # Reset giornaliero a mezzanotte
        if state.get("last_summary_date") != current_date:
            summary_sent_today = False
            state["bankroll_start_day"] = state["bankroll"]
            state["today_bets"] = []
            state["today_profit"] = 0.0

        # Riepilogo serale alle 22:30
        if now.hour == 22 and now.minute >= 30 and not summary_sent_today:
            send_daily_summary(state)
            state["last_summary_date"] = current_date
            summary_sent_today = True
            save_state(state)

        # Analisi opportunità ogni 30 minuti (solo in orari sensati: 9-23)
        if 9 <= now.hour <= 23:
            if time.time() - last_opportunity_check >= check_interval:
                log.info("Analisi quote SNAI in corso...")
                events = fetch_snai_odds()
                opportunities = analyze_events(events, state["bankroll"])

                if opportunities:
                    log.info(f"Trovate {len(opportunities)} opportunità — invio su Telegram")
                    send_opportunity_alert(opportunities, state["bankroll"])
                    # Log delle proposte
                    for opp in opportunities:
                        append_bet_log({
                            "date": current_date,
                            "time": now.strftime("%H:%M"),
                            "match": opp["match"],
                            "outcome": opp["outcome"],
                            "odds": opp["odds"],
                            "stake": opp["stake"],
                            "result": "pending",
                            "profit": 0.0
                        })
                else:
                    log.info("Nessuna opportunità con valore sufficiente trovata")

                last_opportunity_check = time.time()

        time.sleep(60)  # controlla ogni minuto se è ora di fare qualcosa

if __name__ == "__main__":
    main()
