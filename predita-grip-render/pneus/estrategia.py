"""
Otimizador da estratégia completa de corrida.

Para um circuito, enumera todas as estratégias de 1 a max_paradas paradas
(sequência de compostos x duração de cada stint) e calcula o tempo esperado:

    T = sum_stints [ custo_desgaste(c, n) + risco(c, n) ] + paradas * perda_box

  custo_desgaste(c, n) = sum_{k=1..n} [ offset_c + a_c k + b_c k^2 ]
  risco(c, n)          = penalidade * sum_{k=1..n} F_desgaste(k)      (cliff)
                       + custo_furo * [1 - exp(-lambda n)]          (catastrófica)
  restrição            : R_c(n) >= R_min  (confiabilidade mínima do stint)
  regra esportiva      : pelo menos 2 compostos secos diferentes

O termo de combustível e o ritmo base são iguais para todas as estratégias
e só entram no tempo absoluto informado.

Robustez (Monte Carlo, como em Heilmeier et al., 2020): sorteia a incerteza
dos coeficientes de desgaste e a ocorrência de Safety Car, que barateia a
parada, e mede a distribuição do tempo e a chance de cada plano ser o melhor.

Modo online: a partir do estado atual (composto, idade, volta), reotimiza o
restante da corrida. É o que o decisor usa durante a prova.
"""
from __future__ import annotations

import functools
import itertools
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import COMPOSTOS_SECOS, Config
from .confiabilidade import Weibull

SIGLA = {"SOFT": "S", "MEDIUM": "M", "HARD": "H"}


@functools.lru_cache(maxsize=512)
def composicoes(total: int, partes: int, minimo: int) -> np.ndarray:
    """Todas as divisões de 'total' voltas em 'partes' stints >= minimo."""
    if partes == 1:
        return np.array([[total]]) if total >= minimo else np.empty((0, 1), int)
    cortes = np.array(list(itertools.combinations(range(1, total), partes - 1)))
    bordas = np.column_stack([np.zeros(len(cortes), int), cortes,
                              np.full(len(cortes), total)])
    n = np.diff(bordas, axis=1)
    return n[(n >= minimo).all(axis=1)]


@dataclass
class EstadoCarro:
    volta_atual: int               # última volta completada
    composto: str
    idade_pneu: int
    compostos_usados: tuple = ()


class OtimizadorEstrategia:
    def __init__(self, modelo_desgaste, confiab: dict, circuito: str, total_voltas: int,
                 perda_box: float, cfg: Config, lambda_cat: float = 0.0,
                 base_volta: float | None = None):
        self.m = modelo_desgaste
        self.wb = confiab
        self.circ = circuito
        self.L = int(total_voltas)
        self.perda_box = float(perda_box)
        self.cfg = cfg
        self.lam = lambda_cat
        self.base = base_volta if base_volta is not None else modelo_desgaste.base_circuito.get(circuito)

    # -------------------------------------------------- custo de um stint
    def _tabela_stint(self, comp, n_max, idade0=0):
        """Custo e viabilidade de rodar n = 0..n_max voltas a partir de idade0."""
        custo = self.m.custo_stint(comp, n_max, self.circ, idade0)
        idades = idade0 + np.arange(0, n_max + 1)
        wb: Weibull | None = self.wb.get(comp)
        if wb is not None:
            F = 1 - wb.R_desgaste(idades) / max(wb.R_desgaste(idade0), 1e-12)
            F[0] = 0
            risco = self.cfg.penalidade_pos_falha_s * np.cumsum(F)
            R_stint = (wb.R(idades) / max(wb.R(idade0), 1e-12))
            viavel = R_stint >= self.cfg.confiabilidade_minima_stint
        else:
            risco = np.zeros(n_max + 1)
            R_stint = np.ones(n_max + 1)
            viavel = np.ones(n_max + 1, bool)
        n = np.arange(n_max + 1)
        risco = risco + self.cfg.custo_falha_catastrofica_s * (1 - np.exp(-self.lam * n))
        return custo + risco, viavel, R_stint

    # ------------------------------------------------------- enumeração
    def otimizar(self, estado: EstadoCarro | None = None, top: int = 10) -> pd.DataFrame:
        cfg = self.cfg
        inicio = 0 if estado is None else estado.volta_atual
        restante = self.L - inicio
        if restante <= 0:
            return pd.DataFrame()
        tabelas = {c: self._tabela_stint(c, restante) for c in COMPOSTOS_SECOS}
        if estado is not None:
            atual = self._tabela_stint(estado.composto, restante, estado.idade_pneu)
        linhas = []
        max_p = cfg.max_paradas if estado is None else min(cfg.max_paradas_online, cfg.max_paradas)
        for paradas in range(0 if estado is not None else 1, max_p + 1):
            stints = paradas + 1
            for seq in itertools.product(COMPOSTOS_SECOS, repeat=stints):
                if estado is not None and seq[0] != estado.composto:
                    continue
                usados = set(seq) | set(estado.compostos_usados if estado else ())
                if len(usados) < 2:
                    continue                                    # regra esportiva
                minimo = 1 if estado is not None else cfg.stint_minimo
                comp = composicoes(restante, stints, minimo)
                if estado is not None and len(comp):
                    comp = comp[(comp[:, 1:] >= cfg.stint_minimo).all(axis=1)] if stints > 1 else comp
                if not len(comp):
                    continue
                total = np.full(len(comp), paradas * self.perda_box)
                ok = np.ones(len(comp), bool)
                rmin = np.ones(len(comp))
                for j, c in enumerate(seq):
                    cst, viavel, R = atual if (estado is not None and j == 0) else tabelas[c]
                    total += cst[comp[:, j]]
                    ok &= viavel[comp[:, j]]
                    rmin = np.minimum(rmin, R[comp[:, j]])
                if not ok.any():
                    continue
                comp, total, rmin = comp[ok], total[ok], rmin[ok]
                for i in np.argsort(total)[:3]:                 # 3 melhores por sequência
                    voltas_parada = (inicio + np.cumsum(comp[i])[:-1]).tolist()
                    linhas.append({
                        "paradas": paradas,
                        "compostos": "-".join(SIGLA[c] for c in seq),
                        "stints": comp[i].tolist(),
                        "voltas_parada": voltas_parada,
                        "tempo_relativo_s": float(total[i]),
                        "R_min_stints": float(rmin[i]),
                    })
        if not linhas:
            return pd.DataFrame()
        df = pd.DataFrame(linhas).sort_values("tempo_relativo_s", kind="stable")
        # No modelo, o custo depende só do conjunto (composto, duração) dos
        # stints; permutações empatam. Mantém uma por conjunto, exceto o 1º
        # stint no modo online (é o pneu que está no carro).
        def _assinatura(r):
            pares = list(zip(r["compostos"].split("-"), r["stints"]))
            cab = [pares.pop(0)] if estado is not None else []
            return str(cab + sorted(pares))
        df = df[~df.apply(_assinatura, axis=1).duplicated()]
        df = df.head(top).reset_index(drop=True)
        df["diferenca_para_melhor_s"] = df["tempo_relativo_s"] - df["tempo_relativo_s"].iloc[0]
        if self.base is not None and estado is None:
            voltas = np.arange(1, self.L + 1)
            comb = cfg.efeito_combustivel_s_por_volta * (self.L - voltas).sum()
            df["tempo_total_estimado_s"] = self.base * self.L + comb + df["tempo_relativo_s"]
        return df

    # ------------------------------------------------------- Monte Carlo
    def monte_carlo(self, candidatas: pd.DataFrame, n_sim: int | None = None,
                    prob_sc: float | None = None, semente: int = 0) -> pd.DataFrame:
        cfg = self.cfg
        n_sim = n_sim or cfg.simulacoes_monte_carlo
        p_sc = cfg.prob_safety_car_por_volta if prob_sc is None else prob_sc
        rng = np.random.default_rng(semente)
        nomes = {"S": "SOFT", "M": "MEDIUM", "H": "HARD"}
        planos = [([nomes[s] for s in r.compostos.split("-")], list(r.stints))
                  for r in candidatas.itertuples()]
        # risco e viabilidade ficam fixos; o que varia é desgaste e SC
        risco = {c: self._tabela_stint(c, self.L)[0] - self.m.custo_stint(c, self.L, self.circ)
                 for c in COMPOSTOS_SECOS}
        resultados = np.zeros((n_sim, len(planos)))
        for s in range(n_sim):
            coef = {}
            for c in COMPOSTOS_SECOS:
                cv = self.m.curva(c, self.circ)
                a, b = rng.multivariate_normal([cv.a, cv.b], cv.cov + np.eye(2) * 1e-12)
                coef[c] = (max(a, 0.0), max(b, 0.0), self.m.deslocamento(c, self.circ))
            sc = np.zeros(self.L + 2, bool)
            volta = 1
            while volta <= self.L:
                if rng.random() < p_sc:
                    dur = rng.integers(3, 6)
                    sc[volta: volta + dur] = True
                    volta += dur + 5
                else:
                    volta += 1
            for j, (seq, stints) in enumerate(planos):
                paradas = list(np.cumsum(stints)[:-1])
                perdas = []
                for k, lp in enumerate(paradas):     # antecipa a parada se houver SC
                    janela = [x for x in range(max(lp - cfg.janela_antecipar_sc, 1), lp + 1) if sc[x]]
                    if janela:
                        paradas[k] = janela[0]
                        perdas.append(self.perda_box * cfg.fator_perda_box_sob_sc)
                    else:
                        perdas.append(self.perda_box)
                bordas = [0] + paradas + [self.L]
                ns = np.diff(bordas)
                if (ns < 1).any():
                    ns = np.array(stints)
                total = sum(perdas)
                for c, n in zip(seq, ns):
                    a, b, off = coef[c]
                    total += off * n + a * n * (n + 1) / 2 + b * n * (n + 1) * (2 * n + 1) / 6
                    total += risco[c][min(int(n), self.L)]
                resultados[s, j] = total
        melhor = resultados.argmin(axis=1)
        out = candidatas[["paradas", "compostos", "stints", "voltas_parada",
                          "tempo_relativo_s"]].copy()
        out["mc_media_s"] = resultados.mean(axis=0)
        out["mc_desvio_s"] = resultados.std(axis=0)
        out["mc_p05_s"] = np.percentile(resultados, 5, axis=0)
        out["mc_p95_s"] = np.percentile(resultados, 95, axis=0)
        out["prob_ser_melhor"] = np.bincount(melhor, minlength=len(planos)) / n_sim
        return out.sort_values("mc_media_s").reset_index(drop=True)
