# 🚀 Deploy SNAI Advisor su Railway (gratis, 24/7)

## Cosa ti serve
- Account GitHub (gratuito) → github.com
- Account Railway (gratuito) → railway.app

---

## PASSO 1 — Crea repository GitHub

1. Vai su **github.com** e accedi
2. Clicca **"New repository"** (bottone verde in alto a destra)
3. Nome: `snai-advisor`
4. Lascia tutto il resto di default → clicca **"Create repository"**
5. Nella pagina che si apre, clicca **"uploading an existing file"**
6. Trascina questi 4 file nella finestra:
   - `snai_bot.py`
   - `requirements.txt`
   - `Procfile`
   - `runtime.txt`
7. Clicca **"Commit changes"**

---

## PASSO 2 — Deploy su Railway

1. Vai su **railway.app**
2. Clicca **"Start a New Project"**
3. Scegli **"Deploy from GitHub repo"**
4. Autorizza Railway ad accedere a GitHub (lo chiede la prima volta)
5. Seleziona il repository `snai-advisor`
6. Railway inizia il deploy automaticamente ✅

---

## PASSO 3 — Verifica

1. Nel pannello Railway vedrai i log in tempo reale
2. Dopo ~1 minuto ricevi su Telegram:
   `🤖 SNAI Advisor attivato!`
3. Il bot ora gira 24/7 anche con Mac spento

---

## ⚠️ Limite piano gratuito Railway

Railway offre **500 ore/mese gratis** — sufficienti per ~20 giorni continui.
Per uso continuativo (30 giorni) il piano Hobby costa $5/mese.

Alternativa 100% gratuita: **Render.com** (stessa procedura, illimitato ma
si mette in sleep dopo 15 min di inattività — non ideale per questo bot).

---

## 🔧 Se vuoi aggiornare il bot in futuro

Basta modificare `snai_bot.py` su GitHub e Railway fa il redeploy automatico.
