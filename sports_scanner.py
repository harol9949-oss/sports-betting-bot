import os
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

# Umbral de valor matemático real sobre el mercado
MIN_EV_THRESHOLD = 0.06  # Mínimo 6% de ventaja real

def cargar_historial():
    if not os.path.exists(CACHE_FILE):
        return {}
    try:
        with open(CACHE_FILE, "r") as f:
            data = json.load(f)
        ahora = time.time()
        # Conservar solo últimas 24 horas
        return {k: v for k, v in data.items() if ahora - v.get("timestamp", 0) < 86400}
    except Exception as e:
        print(f"Error cargando caché: {e}")
        return {}

def guardar_historial(data):
    try:
        with open(CACHE_FILE, "w") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"Error guardando caché: {e}")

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
            print(f"[{sport_key}] Sin respuesta adecuada ({r.status_code})")
            return
        
        creditos_restantes = r.headers.get("x-requests-remaining", "N/A")
        partidos = r.json()
        print(f"[{sport_key}] {len(partidos)} partidos. Créditos restantes: {creditos_restantes}")
        
        es_nba = "basketball" in sport_key

        for p in partidos:
            event_id = p.get("id")
            home = p.get("home_team")
            away = p.get("away_team")
            bookmakers = p.get("bookmakers", [])
            
            # Recolectar pares Over/Under por casa para calcular probabilidad justa
            over_quotes = []
            fair_probs_over = []

            for b in bookmakers:
                casa_nombre = b.get("title")
                for m in b.get("markets", []):
                    if m.get("key") == "totals":
                        odds_over = None
                        odds_under = None
                        punto = None
                        
                        for outcome in m.get("outcomes", []):
                            pt = outcome.get("point")
                            # Filtrar Over 2.5 en fútbol o cualquier línea en NBA
                            if not es_nba and pt != 2.5:
                                continue
                            
                            punto = pt
                            if outcome.get("name") == "Over":
                                odds_over = outcome.get("price")
                            elif outcome.get("name") == "Under":
                                odds_under = outcome.get("price")

                        if odds_over and odds_under:
                            # 1. Quitar el margen de la casa (No-Vig)
                            inv_over = 1.0 / odds_over
                            inv_under = 1.0 / odds_under
                            prob_justa_over = inv_over / (inv_over + inv_under)
                            
                            fair_probs_over.append(prob_justa_over)
                            over_quotes.append((odds_over, casa_nombre, punto))

            # Si no hay suficiente liquidez o datos de dos vías, omitir
            if not over_quotes or not fair_probs_over:
                continue

            # Probabilidad real del mercado: promedio de probabilidades sin margen
            prob_mercado_real = sum(fair_probs_over) / len(fair_probs_over)
            
            # Mejor cuota ofrecida en todas las casas
            mejor_cuota, mejor_casa, linea_punto = max(over_quotes, key=lambda x: x[0])
            
            # Cálculo de Valor Esperado (+EV) contra la probabilidad real de ese partido
            ev = (prob_mercado_real * mejor_cuota) - 1
            
            mercado_str = f"Over {linea_punto} Puntos" if es_nba else "Más de 2.5 Goles (Over 2.5)"

            if ev >= MIN_EV_THRESHOLD:
                clave_evento = f"{event_id}_{mercado_str}"
                
                # Control anti-duplicados
                if clave_evento in historial:
                    cuota_previa = historial[clave_evento].get("cuota", 0.0)
                    if mejor_cuota <= cuota_previa + 0.08:
                        continue
                
                deporte_ico = "🏀" if es_nba else "⚽"
                torneo = "NBA" if es_nba else sport_key.replace("soccer_", "").replace("_", " ").title()
                
                mensaje = (
                    f"{deporte_ico} <b>SEÑAL DE VALOR FILTRADA (+EV)</b>\n\n"
                    f"🏆 <b>Competición:</b> {torneo}\n"
                    f"⚔️ <b>Partido:</b> {home} vs {away}\n"
                    f"🎯 <b>Mercado:</b> {mercado_str}\n"
                    f"🏢 <b>Mejor Bookmaker:</b> {mejor_casa}\n"
                    f"📈 <b>Cuota Top:</b> {mejor_cuota:.2f}\n"
                    f"📊 <b>Prob. Real Mercado (No-Vig):</b> {prob_mercado_real * 100:.1f}%\n"
                    f"💰 <b>Edge / EV Real:</b> +{ev * 100:.2f}%\n"
                    f"🛡️ <b>Stake Sugerido:</b> 1.0U (1.0% bankroll)\n"
                )
                enviar_telegram(mensaje)
                print(f"[ALERTA REAL] {home} vs {away} - Cuota: {mejor_cuota} | EV: +{ev*100:.1f}%")
                
                historial[clave_evento] = {
                    "partido": f"{home} vs {away}",
                    "cuota": mejor_cuota,
                    "timestamp": time.time()
                }
                
    except Exception as e:
        print(f"Error procesando {sport_key}: {e}")

def main():
    if not ODDS_API_KEY:
        print("Falta ODDS_API_KEY.")
        return
    
    historial = cargar_historial()
    
    for sport in SPORTS_KEYS:
        escanear_liga(sport, historial)
        
    guardar_historial(historial)

if __name__ == "__main__":
    main()
