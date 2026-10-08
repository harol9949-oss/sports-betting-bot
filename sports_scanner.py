import os
import json
import time
import requests

ODDS_API_KEY = os.environ.get("ODDS_API_KEY")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

CACHE_FILE = "sent_alerts.json"

# Ligas principales + secundarias lentas + NBA
TARGET_SPORTS = [
    "soccer_epl",                       # Premier League
    "soccer_spain_la_liga",             # LaLiga
    "soccer_uefa_champions_league",     # Champions League
    "soccer_conmebol_copa_libertadores",# Copa Libertadores
    "soccer_colombia_primera_a",        # Liga BetPlay
    "soccer_efl_champ",                 # Championship Inglaterra
    "soccer_netherlands_eredivisie",    # Eredivisie Holanda
    "soccer_spain_segunda_division",    # Segunda España
    "soccer_mexico_ligamx",             # Liga MX
    "basketball_nba"                    # NBA
]

# Umbral calibrado: 1.0% de valor esperado real (+EV) sobre el mercado
MIN_EV_THRESHOLD = 0.010

def cargar_historial():
    if not os.path.exists(CACHE_FILE):
        return {}
    try:
        with open(CACHE_FILE, "r") as f:
            data = json.load(f)
        ahora = time.time()
        # Retener alertas de las ultimas 24 horas
        return {k: v for k, v in data.items() if ahora - v.get("timestamp", 0) < 86400}
    except Exception as e:
        print(f"Error cargando cache: {e}")
        return {}

def guardar_historial(data):
    try:
        with open(CACHE_FILE, "w") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"Error guardando cache: {e}")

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

def obtener_deportes_activos():
    url = "https://api.the-odds-api.com/v4/sports"
    params = {"apiKey": ODDS_API_KEY}
    try:
        r = requests.get(url, params=params, timeout=10)
        if r.status_code == 200:
            datos = r.json()
            return [s["key"] for s in datos if s.get("active", False)]
    except Exception as e:
        print(f"Error verificando deportes activos: {e}")
    return TARGET_SPORTS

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
            print(f"[{sport_key}] Omitida (HTTP {r.status_code})")
            return
        
        creditos_restantes = r.headers.get("x-requests-remaining", "N/A")
        partidos = r.json()
        print(f"[{sport_key}] {len(partidos)} partidos. Creditos restantes: {creditos_restantes}")
        
        if creditos_restantes.isdigit() and int(creditos_restantes) < 25:
            print("AVISO: Menos de 25 creditos. Deteniendo ejecucion.")
            return

        es_nba = "basketball" in sport_key

        for p in partidos:
            event_id = p.get("id")
            home = p.get("home_team")
            away = p.get("away_team")
            bookmakers = p.get("bookmakers", [])
            
            mercados_por_punto = {}

            for b in bookmakers:
                casa_nombre = b.get("title")
                for m in b.get("markets", []):
                    if m.get("key") == "totals":
                        odds_over = None
                        odds_under = None
                        punto = None
                        
                        for outcome in m.get("outcomes", []):
                            pt = outcome.get("point")
                            if not es_nba and pt != 2.5:
                                continue
                            
                            punto = pt
                            if outcome.get("name") == "Over":
                                odds_over = outcome.get("price")
                            elif outcome.get("name") == "Under":
                                odds_under = outcome.get("price")

                        if odds_over and odds_under and punto is not None:
                            if punto not in mercados_por_punto:
                                mercados_por_punto[punto] = {
                                    "over_quotes": [],
                                    "under_quotes": [],
                                    "fair_probs_over": []
                                }
                            
                            # Calculo No-Vig
                            inv_o = 1.0 / odds_over
                            inv_u = 1.0 / odds_under
                            prob_justa_o = inv_o / (inv_o + inv_u)
                            
                            mercados_por_punto[punto]["fair_probs_over"].append(prob_justa_o)
                            mercados_por_punto[punto]["over_quotes"].append((odds_over, casa_nombre))
                            mercados_por_punto[punto]["under_quotes"].append((odds_under, casa_nombre))

            for punto, datos in mercados_por_punto.items():
                if len(datos["fair_probs_over"]) < 2:
                    continue

                prob_mercado_over = sum(datos["fair_probs_over"]) / len(datos["fair_probs_over"])
                prob_mercado_under = 1.0 - prob_mercado_over
                
                mejor_over, casa_over = max(datos["over_quotes"], key=lambda x: x[0])
                mejor_under, casa_under = max(datos["under_quotes"], key=lambda x: x[0])
                
                ev_over = (prob_mercado_over * mejor_over) - 1
                ev_under = (prob_mercado_under * mejor_under) - 1

                # Evaluar tanto Over como Under
                evaluaciones = [
                    ("Over", ev_over, mejor_over, casa_over, prob_mercado_over),
                    ("Under", ev_under, mejor_under, casa_under, prob_mercado_under)
                ]

                for lado, ev_val, cuota, casa, prob_real in evaluaciones:
                    if ev_val > 0.005:
                        print(f"  > Candidato: {home} vs {away} ({lado} {punto}) | EV: +{ev_val*100:.2f}% | Cuota: {cuota} en {casa}")

                    if ev_val >= MIN_EV_THRESHOLD:
                        mercado_str = f"{lado} {punto} Puntos" if es_nba else f"{lado} {punto} Goles"
                        clave_evento = f"{event_id}_{mercado_str}"
                        
                        if clave_evento in historial:
                            cuota_previa = historial[clave_evento].get("cuota", 0.0)
                            if cuota <= cuota_previa + 0.05:
                                continue

                        deporte_ico = "🏀" if es_nba else "⚽"
                        torneo = "NBA" if es_nba else sport_key.replace("soccer_", "").replace("_", " ").title()
                        
                        mensaje = (
                            f"{deporte_ico} <b>SEÑAL DE VALOR FILTRADA (+EV)</b>\n\n"
                            f"🏆 <b>Competición:</b> {torneo}\n"
                            f"⚔️ <b>Partido:</b> {home} vs {away}\n"
                            f"🎯 <b>Mercado:</b> {mercado_str}\n"
                            f"🏢 <b>Mejor Bookmaker:</b> {casa}\n"
                            f"📈 <b>Cuota Top:</b> {cuota:.2f}\n"
                            f"📊 <b>Prob. Real Mercado:</b> {prob_real * 100:.1f}%\n"
                            f"💰 <b>Edge / EV Real:</b> +{ev_val * 100:.2f}%\n"
                            f"🛡️ <b>Stake Sugerido:</b> 1.0U (1.0% bankroll)\n"
                        )
                        enviar_telegram(mensaje)
                        print(f"[ALERTA ENVIADA] {home} vs {away} ({mercado_str}) | Cuota: {cuota} | EV: +{ev_val*100:.2f}%")
                        
                        historial[clave_evento] = {
                            "partido": f"{home} vs {away}",
                            "cuota": cuota,
                            "timestamp": time.time()
                        }
                    
    except Exception as e:
        print(f"Error procesando {sport_key}: {e}")

def main():
    if not ODDS_API_KEY:
        print("ERROR: Falta ODDS_API_KEY.")
        return
    
    historial = cargar_historial()
    deportes_disponibles = obtener_deportes_activos()
    
    ligas_a_escanear = [s for s in TARGET_SPORTS if s in deportes_disponibles]
    print(f"Ligas con partidos activos detectadas: {len(ligas_a_escanear)}")
    
    for sport in ligas_a_escanear:
        escanear_liga(sport, historial)
        
    guardar_historial(historial)

if __name__ == "__main__":
    main()

if __name__ == "__main__":
    main()
