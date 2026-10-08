import os
import math
import requests

# Claves desde variables de entorno
ODDS_API_KEY = os.environ.get("ODDS_API_KEY")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

SPORTS_KEYS = [
    "soccer_epl",                       # Premier League
    "soccer_spain_la_liga",             # LaLiga
    "soccer_uefa_champions_league",     # Champions League
    "soccer_conmebol_copa_libertadores",# Copa Libertadores
    "soccer_colombia_primera_a"         # Liga BetPlay
]

MIN_EV_THRESHOLD = 0.05  # Mínimo 5% de valor sobre la casa

def poisson_prob(lmbda, k):
    if lmbda <= 0:
        return 0.0
    return (math.exp(-lmbda) * (lmbda ** k)) / math.factorial(k)

def calcular_prob_over_2_5(exp_local=1.45, exp_visita=1.25):
    prob_under = 0.0
    for gl in range(3):
        for gv in range(3):
            if gl + gv < 3:
                prob_under += poisson_prob(exp_local, gl) * poisson_prob(exp_visita, gv)
    return 1.0 - prob_under

def enviar_telegram(mensaje):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Faltan credenciales de Telegram.")
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": mensaje,
        "parse_mode": "HTML"
    }
    requests.post(url, json=payload, timeout=10)

def escanear_liga(sport_key):
    url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds"
    params = {
        "apiKey": ODDS_API_KEY,
        "regions": "eu,us",
        "markets": "totals",
        "oddsFormat": "decimal"
    }
    try:
        r = requests.get(url, params=params, timeout=15)
        if r.status_code != 200:
            print(f"Liga {sport_key} no disponible o sin cuotas abiertas actualmente.")
            return
        
        partidos = r.json()
        print(f"[{sport_key}] {len(partidos)} partidos procesados.")
        
        for p in partidos:
            home = p.get("home_team")
            away = p.get("away_team")
            bookmakers = p.get("bookmakers", [])
            
            mejores_cuotas_over = []
            for b in bookmakers:
                for m in b.get("markets", []):
                    if m.get("key") == "totals":
                        for outcome in m.get("outcomes", []):
                            if outcome.get("name") == "Over" and outcome.get("point") == 2.5:
                                mejores_cuotas_over.append((outcome.get("price"), b.get("title")))
            
            if not mejores_cuotas_over:
                continue

            mejor_cuota, casa = max(mejores_cuotas_over, key=lambda x: x[0])
            prob_modelo = calcular_prob_over_2_5(exp_local=1.45, exp_visita=1.25)
            ev = (prob_modelo * mejor_cuota) - 1
            
            if ev >= MIN_EV_THRESHOLD:
                liga_nombre = sport_key.replace("soccer_", "").replace("_", " ").title()
                mensaje = (
                    f"⚽ <b>SEÑAL DE VALOR (+EV DETECTADO)</b>\n\n"
                    f"🏆 <b>Torneo:</b> {liga_nombre}\n"
                    f"⚔️ <b>Partido:</b> {home} vs {away}\n"
                    f"🎯 <b>Mercado:</b> Más de 2.5 Goles\n"
                    f"🏢 <b>Bookmaker:</b> {casa}\n"
                    f"📈 <b>Cuota Ofrecida:</b> {mejor_cuota:.2f}\n"
                    f"📊 <b>Prob. Estimada:</b> {prob_modelo * 100:.1f}%\n"
                    f"💰 <b>Edge / EV:</b> +{ev * 100:.2f}%\n"
                    f"🛡️ <b>Stake Sugerido:</b> 1.0U (1.0% bankroll)\n"
                )
                enviar_telegram(mensaje)
                print(f"[ALERTA ENVIADA] {home} vs {away}")
    except Exception as e:
        print(f"Error en {sport_key}: {e}")

def main():
    if not ODDS_API_KEY:
        print("ERROR: ODDS_API_KEY no encontrada.")
        return
    print("Iniciando escaneo de mercados...")
    for sport in SPORTS_KEYS:
        escanear_liga(sport)
    print("Escaneo completado.")

if __name__ == "__main__":
    main()
