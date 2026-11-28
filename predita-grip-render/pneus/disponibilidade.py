"""
Disponibilidade, mantenabilidade e modelo de Markov (Aulas 2, 4 e 5).

O carro na corrida é tratado como um item REPARÁVEL:
  * TBF  = tempo de pista entre o início do stint e a parada (o item opera);
  * TTR  = tempo perdido na parada (o item fica indisponível para disputar
           posição); a troca de pneus é o "reparo";
  * MTBF = média dos TBF, MTTR = média dos TTR;
  * disponibilidade inerente  Ai = MTBF / (MTBF + MTTR)          (Aula 2)
  * taxa de reparos  mu = 1 / MTTR;  mantenabilidade M(t) = 1 - e^(-mu t)
  * taxa de falhas   lambda = 1 / MTBF                            (Aula 2)

Modelo de Markov de dois estados (Aula 5, "Markov Reliability Model"):
        lambda
  OPERA ------> REPARO        P_opera(t) = mu/(lambda+mu)
        <------                         + lambda/(lambda+mu) e^-(lambda+mu)t
          mu
  No regime permanente, P_opera = mu/(lambda+mu) = MTBF/(MTBF+MTTR) = Ai,
  o que liga a cadeia de Markov à fórmula de disponibilidade da Aula 2.

Fontes de dados como blocos de confiabilidade (Aula 4):
  * em série     R = produto de R_i                 (todas precisam funcionar)
  * em paralelo  R = 1 - produto de (1 - R_i)       (basta uma funcionar)
"""
from __future__ import annotations

import numpy as np
import pandas as pd


# ---------------------------------------------------------- blocos (Aula 4)
def serie(*R) -> float:
    return float(np.prod(R))


def paralelo(*R) -> float:
    return float(1 - np.prod([1 - r for r in R]))


def disponibilidade_inerente(mtbf: float, mttr: float) -> float:
    return float(mtbf / (mtbf + mttr))


def mantenabilidade(t, mttr: float):
    """M(t) = 1 - e^(-mu t), mu = 1/MTTR: probabilidade de o reparo terminar até t."""
    return 1 - np.exp(-np.asarray(t, dtype=float) / mttr)


def markov_dois_estados(lam: float, mu: float, t):
    """Probabilidade de estar operando no instante t, partindo de 'operando'."""
    t = np.asarray(t, dtype=float)
    return mu / (lam + mu) + lam / (lam + mu) * np.exp(-(lam + mu) * t)


# --------------------------------------------------- o carro como item reparável
def _indicadores(p: pd.DataFrame) -> dict:
    p = p.dropna(subset=["perda_s"])
    if len(p) < 3:
        return {}
    mtbf, mttr = float(p["tbf_s"].mean()), float(p["perda_s"].mean())
    return {"n_paradas": int(len(p)),
            "MTBF_s": mtbf, "MTBF_voltas": float(p["tbf_voltas"].mean()),
            "MTTR_s": mttr, "lambda_por_s": 1 / mtbf, "mu_por_s": 1 / mttr,
            "Ai": disponibilidade_inerente(mtbf, mttr),
            "M_mttr": float(mantenabilidade(mttr, mttr)),
            "TTR_p10_s": float(p["perda_s"].quantile(0.10)),
            "TTR_p90_s": float(p["perda_s"].quantile(0.90))}


def analisar_carro(paradas: pd.DataFrame) -> dict:
    """Indicadores gerais, por circuito e por composto do stint que terminou."""
    geral = _indicadores(paradas)
    por_circ = {c: _indicadores(g) for c, g in paradas.groupby("circuito")}
    por_comp = {c: _indicadores(g) for c, g in paradas.groupby("composto")}
    out = {"geral": geral, "por_circuito": {k: v for k, v in por_circ.items() if v},
           "por_composto": {k: v for k, v in por_comp.items() if v}}
    if geral:
        mttr = geral["MTTR_s"]
        t = np.linspace(0, 4 * mttr, 120)
        ttr = np.sort(paradas["perda_s"].dropna().values)
        out["curva_M"] = {"t": t, "M_exponencial": mantenabilidade(t, mttr),
                          "M_empirica": np.searchsorted(ttr, t, side="right") / len(ttr)}
        lam, mu = geral["lambda_por_s"], geral["mu_por_s"]
        tm = np.linspace(0, 6 / (lam + mu), 120)
        out["markov"] = {"t": tm, "P_opera": markov_dois_estados(lam, mu, tm),
                         "regime_permanente": mu / (lam + mu)}
    return out


# ------------------------------------------------------ as fontes de dados
def analisar_fontes(disponibilidade_obs: dict, fontes: list,
                    entregues: int = 0, falhas_totais: int = 0) -> dict:
    """Disponibilidade das fontes medida pelo log e combinada como blocos.

    disponibilidade_obs: saída de RegistroEventos.disponibilidade()
    fontes: nomes das fontes na ordem da cadeia de failover
    entregues / falhas_totais: pedidos que o sistema atendeu / não atendeu

    O valor em paralelo supõe fontes independentes. Quando elas caem juntas
    (a mesma rede fora do ar derruba FastF1 e OpenF1), o observado fica abaixo
    do teórico: é uma falha de modo comum, e a base local, que não depende da
    rede, é o que protege o sistema.
    """
    A = {f: disponibilidade_obs[f]["disponibilidade"] for f in fontes
         if f in disponibilidade_obs and disponibilidade_obs[f].get("disponibilidade") is not None}
    out = {"por_fonte": A,
           "tentativas": {f: disponibilidade_obs[f]["tentativas"] for f in A}}
    if A:
        out["paralelo_teorico"] = paralelo(*A.values())
        out["serie_teorico"] = serie(*A.values())
        out["melhor_fonte_sozinha"] = max(A.values())
    if entregues + falhas_totais:
        out["sistema_observado"] = entregues / (entregues + falhas_totais)
        out["pedidos"] = entregues + falhas_totais
    return out
