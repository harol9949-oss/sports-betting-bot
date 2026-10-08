import os
import math
import json
import time
import requests

ODDS_API_KEY = os.environ.get("ODDS_API_KEY")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

CACHE_FILE = "sent_alerts.json"

SPORTS_KEYS = [
    "soccer_epl",                       # Premier League
    "soccer_spain_la_liga",             # LaLiga
    "soccer_uefa_champions_league",     # Champions League
    "soccer_conmebol_copa_libertadores",# Copa Libertadores
    "soccer_colombia_primera_a",        # Liga BetPlay
    "basketball_nba"                    # NBA
]

MIN_EV_THRESHOLD = 0.05  # Mínimo 5% de valor

# ================= Gestión de Memoria / Duplicados =================
def cargar_historial():
    """Carga el historial de alertas y purga las que tengan más de 24 horas."""
    if not os.path.exists(CACHE_FILE):
        return {}
    try:
        with open(CACHE_FILE, "r") as f:
            data = json.load(f)
        ahora = time.time()
        # Retener solo alertas de las últimas 24 horas (86400 seg)
        limpio = {k: v for k, v in data.items() if ahora - v.get("timestamp", 0) < 86400}
        return limpio
    except Exception as e:
        print(f"Error cargando caché: {e}")
        return {}

def guardar_historial(data):
    try:
        with open(CACHE_FILE, "w") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"Error guardando caché: {e}")

# ================= Funciones Estadísticas =================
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
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": mensaje,
        "parse_mode": "HTML"
    }
    requests.post(url, json=payload, timeout=10)

def escanear_liga(sport_key, historial):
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
            print(f"[{sport_key}] Sin eventos activos o status {r.status_code}")
            return
        
        creditos_restantes = r.headers.get("x-requests-remaining", "N/A")
        partidos = r.json()
        print(f"[{sport_key}] {len(partidos)} eventos. Créditos restantes en API: {creditos_restantes}")
        
        es_nba = "basketball" in sport_key

        for p in partidos:
            event_id = p.get("id")
            home = p.get("home_team")
            away = p.get("away_team")
            bookmakers = p.get("bookmakers", [])
            
            mejores_cuotas = []
            for b in bookmakers:
                for m in b.get("markets", []):
                    if m.get("key") == "totals":
                        for outcome in m.get("outcomes", []):
                            point = outcome.get("point")
                            if outcome.get("name") == "Over":
                                if not es_nba and point == 2.5:
                                    mejores_cuotas.append((outcome.get("price"), b.get("title"), point))
                                elif es_nba and point is not None:
                                    mejores_cuotas.append((outcome.get("price"), b.get("title"), point))
            
            if not mejores_cuotas:
                continue

            mejor_cuota, casa, punto = max(mejores_cuotas, key=lambda x: x[0])
            
            if es_nba:
                prob_modelo = 0.525
                mercado_str = f"Over {punto} Puntos Totales"
            else:
                prob_modelo = calcular_prob_over_2_5(exp_local=1.45, exp_visita=1.25)
                mercado_str = "Más de 2.5 Goles (Over 2.5)"

            ev = (prob_modelo * mejor_cuota) - 1
            
            if ev >= MIN_EV_THRESHOLD:
                clave_evento = f"{event_id}_{mercado_str}"
                
                # --- Filtro anti-duplicados ---
                if clave_evento in historial:
                    cuota_previa = historial[clave_evento].get("cuota", 0.0)
                    # Solo vuelve a notificar si la cuota mejoró sustancialmente (+0.10)
                    if mejor_cuota <= cuota_previa + 0.10:
                        print(f"[OMITIDO - DUPLICADO] {home} vs {away} ya notificado (Cuota: {mejor_cuota})")
                        continue
                
                deporte_ico = "🏀" if es_nba else "⚽"
                torneo = "NBA" if es_nba else sport_key.replace("soccer_", "").replace("_", " ").title()
                
                mensaje = (
                    f"{deporte_ico} <b>SEÑAL DE VALOR (+EV DETECTADO)</b>\n\n"
                    f"🏆 <b>Competición:</b> {torneo}\n"
                    f"⚔️ <b>Partido:</b> {home} vs {away}\n"
                    f"🎯 <b>Mercado:</b> {mercado_str}\n"
                    f"🏢 <b>Bookmaker:</b> {casa}\n"
                    f"📈 <b>Cuota Ofrecida:</b> {mejor_cuota:.2f}\n"
                    f"📊 <b>Prob. Estimada:</b> {prob_modelo * 100:.1f}%\n"
                    f"💰 <b>Edge / EV:</b> +{ev * 100:.2f}%\n"
                    f"🛡️ <b>Stake Sugerido:</b> 1.0U (1.0% bankroll)\n"
                )
                enviar_telegram(mensaje)
                print(f"[ALERTA ENVIADA] {home} vs {away} - Cuota: {mejor_cuota}")
                
                # Registrar en memoria
                historial[clave_evento] = {
                    "partido": f"{home} vs {away}",
                    "cuota": mejor_cuota,
                    "timestamp": time.time()
                }
                
    except Exception as e:
        print(f"Error procesando {sport_key}: {e}")

def main():
    if not ODDS_API_KEY:
        print("ERROR: Falta ODDS_API_KEY.")
        return
    
    historial = cargar_historial()
    
    for sport in SPORTS_KEYS:
        escanear_liga(sport, historial)
        
    guardar_historial(historial)

if __name__ == "__main__":
    main()
