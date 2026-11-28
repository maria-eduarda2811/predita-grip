"""
Gerador de dados SINTÉTICOS no formato da base Kaggle.

Uso exclusivo para verificação do software: como os parâmetros verdadeiros
são conhecidos, dá para conferir se cada estimador os recupera. Os
números gerados aqui NÃO são resultados sobre a Fórmula 1 e não devem
aparecer no trabalho como tal.

Falhas injetadas de propósito (para testar a camada de validação):
  * temperatura mínima da pista = 0,0 °C numa corrida;
  * stints sem composto;
  * voltas duplicadas;
  * tempos de volta impossíveis;
  * períodos de Safety Car sem bandeira registrada;
  * corridas com chuva;
  * abandonos por furo (falha catastrófica) e por motor.
"""
from __future__ import annotations

import os

import numpy as np
import pandas as pd

VERDADE = {
    "deg_a": {"SOFT": 0.080, "MEDIUM": 0.045, "HARD": 0.030},     # s/volta
    "deg_b": {"SOFT": 0.0030, "MEDIUM": 0.0012, "HARD": 0.0006},  # s/volta^2
    "offset": {"SOFT": -0.70, "MEDIUM": 0.0, "HARD": 0.50},
    "combustivel": 0.06,
    "prob_furo_por_volta": 0.0004,
}
CIRCUITOS = [  # nome, voltas, ritmo base, multiplicador de desgaste, perda no box
    ("Circuito Alfa", 57, 92.0, 1.00, 22.0),
    ("Circuito Beta", 66, 78.0, 0.80, 20.0),
    ("Circuito Gama", 53, 82.0, 1.25, 24.0),
    ("Circuito Delta", 70, 76.0, 0.90, 19.0),
    ("Circuito Épsilon", 61, 99.0, 1.10, 23.0),
    ("Circuito Zeta", 58, 88.0, 1.35, 21.0),
]
ESTRATEGIAS = {1: [("MEDIUM", "HARD"), ("HARD", "MEDIUM"), ("SOFT", "HARD"), ("MEDIUM", "HARD")],
               2: [("SOFT", "MEDIUM", "HARD"), ("MEDIUM", "HARD", "MEDIUM"),
                   ("SOFT", "HARD", "SOFT"), ("MEDIUM", "MEDIUM", "HARD")]}
PESO_VIDA = {"SOFT": 0.65, "MEDIUM": 1.0, "HARD": 1.35}


def gerar(pasta: str, anos=(2025, 2026), corridas_por_ano=12, pilotos=20, semente=7) -> dict:
    rng = np.random.default_rng(semente)
    os.makedirs(pasta, exist_ok=True)
    races, laps, pits, stints, weather, results = [], [], [], [], [], []
    rid = 1000
    for ano in anos:
        for rodada in range(1, corridas_por_ano + 1):
            rid += 1
            nome, L, base, mult, perda = CIRCUITOS[(rodada - 1) % len(CIRCUITOS)]
            races.append((rid, ano, rodada, (rodada - 1) % len(CIRCUITOS) + 1,
                          "GP " + nome.split(" ", 1)[1],
                          f"{ano}-{rodada + 2:02d}-01"))
            temp = float(rng.uniform(25, 48))
            chuva = rng.random() < 0.08
            weather.append((rid, temp - 12, temp - rng.uniform(1, 3), temp + rng.uniform(1, 3),
                            float(rng.uniform(30, 70)), bool(chuva)))
            fator_temp = 1 + 0.02 * (temp - 35)
            sc = np.zeros(L + 2, bool)
            if rng.random() < 0.35:
                ini = int(rng.integers(8, L - 8))
                sc[ini: ini + 4] = True
            tempos_corrida = {}
            for d in range(1, pilotos + 1):
                n_par = 1 if rng.random() < 0.6 else 2
                seq = ESTRATEGIAS[n_par][rng.integers(len(ESTRATEGIAS[n_par]))]
                if chuva:
                    seq = ("INTERMEDIATE", "MEDIUM") if n_par == 1 else ("INTERMEDIATE", "INTERMEDIATE", "MEDIUM")
                pesos = np.array([PESO_VIDA.get(c, 1.0) for c in seq])
                alvo = pesos / pesos.sum() * L
                dur = np.maximum(np.round(alvo + rng.normal(0, 2.5, len(seq))).astype(int), 6)
                dur[-1] = L - dur[:-1].sum()
                if dur[-1] < 5:
                    dur[:-1] -= 3
                    dur[-1] = L - dur[:-1].sum()
                ritmo_piloto = rng.normal(0, 0.5)
                volta_ini = 1
                t_acum = 0.0
                abandono = None
                for s_i, (comp, n) in enumerate(zip(seq, dur), start=1):
                    fim = volta_ini + n - 1
                    a = VERDADE["deg_a"].get(comp, 0.05) * mult * fator_temp
                    b = VERDADE["deg_b"].get(comp, 0.001) * mult * fator_temp
                    off = VERDADE["offset"].get(comp, 3.0)
                    for volta in range(volta_ini, fim + 1):
                        idade = volta - volta_ini + 1
                        t = (base + ritmo_piloto + off + a * idade + b * idade ** 2
                             + VERDADE["combustivel"] * (L - volta) + rng.normal(0, 0.3))
                        if volta == 1:
                            t += 8
                        if sc[volta]:
                            t *= 1.35
                        if rng.random() < 0.04:
                            t += rng.uniform(1, 4)                  # tráfego
                        if volta == fim and s_i < len(seq):
                            t += 4                                   # entrada no box
                        if volta == volta_ini and s_i > 1:
                            t += perda - 4                           # saída do box
                        t_acum += t
                        laps.append([rid, d, volta, np.nan, t_acum, int(round(t * 1000))])
                        if rng.random() < VERDADE["prob_furo_por_volta"]:
                            abandono = (volta, 2)
                            break
                        if rng.random() < 0.0003:
                            abandono = (volta, 3)
                            break
                    stints.append((rid, d, s_i, comp, volta_ini,
                                   fim if abandono is None else abandono[0],
                                   (fim if abandono is None else abandono[0]) - volta_ini + 1))
                    if abandono:
                        break
                    if s_i < len(seq):
                        pits.append((rid, d, s_i, fim, round(perda + 2 + rng.normal(0, 0.5), 3)))
                    volta_ini = fim + 1
                tempos_corrida[d] = t_acum
                results.append((rid, d, abandono[0] if abandono else L,
                                abandono[1] if abandono else 1))
    lt = pd.DataFrame(laps, columns=["raceId", "driverId", "lap", "position", "_acum", "milliseconds"])
    lt["position"] = lt.groupby(["raceId", "lap"])["_acum"].rank(method="first").astype(int)
    lt["time"] = (lt["milliseconds"] / 1000).round(3).astype(str)
    lt = lt.drop(columns="_acum")

    # ---------------------------------------------------- falhas injetadas
    w = pd.DataFrame(weather, columns=["raceId", "airTemp", "trackTempMin", "trackTempMax",
                                       "humidity", "rainfall"])
    w.loc[2, "trackTempMin"] = 0.0
    st = pd.DataFrame(stints, columns=["raceId", "driverId", "stint", "compound",
                                       "startLap", "endLap", "lapsOnTire"])
    st.loc[rng.choice(len(st), 5, replace=False), "compound"] = np.nan
    ruins = rng.choice(len(lt), 10, replace=False)
    lt.loc[ruins, "milliseconds"] = 5
    lt = pd.concat([lt, lt.sample(20, random_state=1)], ignore_index=True)

    pd.DataFrame(races, columns=["raceId", "year", "round", "circuitId", "name", "date"]
                 ).to_csv(f"{pasta}/races.csv", index=False)
    lt.to_csv(f"{pasta}/lap_times.csv", index=False)
    ps = pd.DataFrame(pits, columns=["raceId", "driverId", "stop", "lap", "duration"])
    ps["milliseconds"] = (ps["duration"] * 1000).astype(int)
    ps.to_csv(f"{pasta}/pit_stops.csv", index=False)
    st.to_csv(f"{pasta}/tire_stints.csv", index=False)
    w.to_csv(f"{pasta}/weather.csv", index=False)
    pd.DataFrame(results, columns=["raceId", "driverId", "laps", "statusId"]
                 ).to_csv(f"{pasta}/results.csv", index=False)
    pd.DataFrame({"circuitId": range(1, len(CIRCUITOS) + 1),
                  "name": [c[0] for c in CIRCUITOS], "location": [c[0] for c in CIRCUITOS]}
                 ).to_csv(f"{pasta}/circuits.csv", index=False)
    pd.DataFrame({"statusId": [1, 2, 3], "status": ["Finished", "Puncture", "Engine"]}
                 ).to_csv(f"{pasta}/status.csv", index=False)
    pd.DataFrame({"driverId": range(1, pilotos + 1),
                  "code": [f"P{i:02d}" for i in range(1, pilotos + 1)]}
                 ).to_csv(f"{pasta}/drivers.csv", index=False)
    return VERDADE
