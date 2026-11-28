"""
Modelo de desgaste do pneu e definição de falha de desempenho.

1. Limpeza: só entram voltas "representativas" (pista seca, sem box, sem
   Safety Car, sem volta 1) e outliers são removidos por IQR dentro de cada
   stint (procedimento iterativo de Quiroga García, 2024, simplificado).
2. Correção de combustível: o carro fica mais leve a cada volta, o que
   esconde o desgaste. tempo_corrigido = tempo - k * voltas_restantes.
3. Curva de degradação por composto (efeitos fixos por stint):
       tempo_corrigido = alfa_stint + a * idade + b * idade^2
   A diferença dentro do stint isola o desgaste do ritmo do carro/piloto.
   Restrição física: o desgaste não pode diminuir com a idade, então b < 0
   é trocado por um ajuste linear.
4. Falha de desempenho: "a definição de qual deve ser o padrão de
   desempenho de um item permite identificar quando esse item falha" (Aula 2).
   O pneu falha quando a perda de ritmo, em média móvel de 3 voltas (média
   temporal, Aula 8), passa de delta_falha_s em relação ao início do stint. A parada
   antes disso é manutenção preventiva e gera dado censurado.
5. Pseudo-tempos de falha (Lu & Meeker, 1993): para stints interrompidos
   antes da falha, extrapola a trajetória de degradação do próprio stint
   até cruzar o limiar.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import COMPOSTOS_SECOS, Config


# ================================================================ limpeza
def preparar_voltas(df: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    v = df.copy()
    v["volta"] = v["volta"].astype(int)
    v["stint"] = pd.to_numeric(v["stint"], errors="coerce")
    v["chave_stint"] = (v["corrida_id"].astype(str) + "|" + v["piloto"].astype(str)
                        + "|" + v["stint"].astype("Int64").astype(str))
    v["voltas_restantes"] = (v["total_voltas"] - v["volta"]).clip(lower=0)
    v["tempo_corrigido"] = (v["tempo_volta_s"]
                            - cfg.efeito_combustivel_s_por_volta * v["voltas_restantes"])

    # Neutralização: usa a bandeira quando existe; senão infere pelo ritmo do
    # pelotão (volta em que a mediana do grid fica >15% acima da mediana da
    # corrida). É um detector redundante para quando a fonte não traz TrackStatus.
    med_volta = v.groupby(["corrida_id", "volta"])["tempo_volta_s"].transform("median")
    med_corrida = v.groupby("corrida_id")["tempo_volta_s"].transform("median")
    inferida = med_volta > 1.15 * med_corrida
    band = v["bandeira"].astype("string")
    v["neutralizada"] = band.isin(["SC", "VSC", "VERMELHA"]).fillna(False) | (
        band.isna() & inferida)

    corrida_molhada = v.groupby("corrida_id")["composto"].transform(
        lambda s: s.isin(["INTERMEDIATE", "WET"]).any())
    v["corrida_seca"] = ~(v["chuva"].astype(bool) | corrida_molhada)

    ok = (v["corrida_seca"] & v["composto"].isin(COMPOSTOS_SECOS)
          & ~v["entrada_box"] & ~v["saida_box"] & ~v["neutralizada"]
          & (v["volta"] > 1) & v["tempo_corrigido"].notna() & v["idade_pneu"].notna())

    # IQR dentro do stint (tráfego, erro do piloto, bandeira amarela)
    def _iqr(s):
        q1, q3 = s.quantile([0.25, 0.75])
        d = cfg.fator_iqr * (q3 - q1)
        return (s >= q1 - d) & (s <= q3 + d)

    dentro = pd.Series(False, index=v.index)
    sub = v[ok]
    dentro.loc[sub.index] = sub.groupby("chave_stint")["tempo_corrigido"].transform(
        lambda s: _iqr(s) if len(s) >= 4 else pd.Series(True, index=s.index)).astype(bool)
    v["valida_desgaste"] = ok & dentro
    return v


# ======================================================= modelo de desgaste
@dataclass
class CurvaDesgaste:
    a: float
    b: float
    sigma: float
    cov: np.ndarray
    n_stints: int
    n_voltas: int

    def delta(self, idade):
        idade = np.asarray(idade, dtype=float)
        return self.a * idade + self.b * idade ** 2


@dataclass
class ModeloDesgaste:
    cfg: Config
    globais: dict = field(default_factory=dict)        # composto -> curva
    por_circuito: dict = field(default_factory=dict)   # (circuito, composto) -> curva
    base_circuito: dict = field(default_factory=dict)  # circuito -> ritmo base (MEDIUM, pneu novo)
    offset: dict = field(default_factory=dict)         # (circuito|None, composto) -> s
    alfas: pd.DataFrame | None = None

    def curva(self, composto, circuito=None) -> CurvaDesgaste:
        c = self.por_circuito.get((circuito, composto))
        if c is not None and c.n_stints >= self.cfg.min_stints_modelo_circuito:
            return c
        return self.globais[composto]          # degradação controlada

    def deslocamento(self, composto, circuito=None) -> float:
        return self.offset.get((circuito, composto),
                               self.offset.get((None, composto), 0.0))

    def delta(self, composto, idade, circuito=None):
        return self.curva(composto, circuito).delta(idade)

    def custo_stint(self, composto, n_max, circuito=None, idade0=0):
        """Tempo acumulado (relativo ao MEDIUM novo) de rodar 1..n_max voltas."""
        idades = idade0 + np.arange(1, n_max + 1)
        por_volta = self.deslocamento(composto, circuito) + self.delta(composto, idades, circuito)
        return np.concatenate([[0.0], np.cumsum(por_volta)])


def _ajustar_curva(sub: pd.DataFrame) -> CurvaDesgaste | None:
    """MQO com efeitos fixos por stint (transformação 'within')."""
    sub = sub[sub.groupby("chave_stint")["volta"].transform("size") >= 4]
    if sub["chave_stint"].nunique() < 2:
        return None
    t = sub["idade_pneu"].astype(float)
    g = sub.groupby("chave_stint")
    y = sub["tempo_corrigido"] - g["tempo_corrigido"].transform("mean")
    x1 = t - g["idade_pneu"].transform("mean")
    x2 = t ** 2 - (sub.assign(t2=t ** 2).groupby("chave_stint")["t2"].transform("mean"))
    X = np.column_stack([x1, x2])
    beta, *_ = np.linalg.lstsq(X, y.values, rcond=None)
    if beta[1] < 0:                          # restrição de monotonicidade
        a = float(np.dot(x1, y) / np.dot(x1, x1))
        beta = np.array([max(a, 0.0), 0.0])
        X = X[:, :1]
    res = y.values - X @ beta[: X.shape[1]]
    gl = max(len(y) - sub["chave_stint"].nunique() - X.shape[1], 1)
    s2 = float(res @ res / gl)
    cov_ = s2 * np.linalg.pinv(X.T @ X)
    cov = np.zeros((2, 2))
    cov[: cov_.shape[0], : cov_.shape[1]] = cov_
    return CurvaDesgaste(float(beta[0]), float(beta[1]), float(np.sqrt(s2)), cov,
                         int(sub["chave_stint"].nunique()), int(len(sub)))


def ajustar_modelo_desgaste(voltas: pd.DataFrame, cfg: Config) -> ModeloDesgaste:
    v = voltas[voltas["valida_desgaste"]]
    m = ModeloDesgaste(cfg)
    for comp in COMPOSTOS_SECOS:
        c = _ajustar_curva(v[v["composto"] == comp])
        if c is not None:
            m.globais[comp] = c
        for circ, sub in v[v["composto"] == comp].groupby("circuito"):
            c = _ajustar_curva(sub)
            if c is not None:
                m.por_circuito[(circ, comp)] = c
    if not m.globais:
        raise ValueError("dados insuficientes para ajustar qualquer curva de desgaste")
    for comp in COMPOSTOS_SECOS:     # composto sem dado herda a curva mais próxima
        if comp not in m.globais:
            m.globais[comp] = next(iter(m.globais.values()))

    # ritmo de pneu novo de cada stint (intercepto alfa) -> base e offsets
    linhas = []
    for chave, s in v.groupby("chave_stint"):
        comp, circ = s["composto"].iloc[0], s["circuito"].iloc[0]
        alfa = float((s["tempo_corrigido"] - m.delta(comp, s["idade_pneu"], circ)).mean())
        linhas.append((chave, s["corrida_id"].iloc[0], circ, comp, s["piloto"].iloc[0], alfa))
    al = pd.DataFrame(linhas, columns=["chave_stint", "corrida_id", "circuito",
                                       "composto", "piloto", "alfa"])
    m.alfas = al
    glob = _offsets_efeitos_fixos(al)
    m.offset.update({(None, c): x for c, x in glob.items()})
    for circ, s in al.groupby("circuito"):
        cnt = s.groupby("composto").size()
        loc = _offsets_efeitos_fixos(s)
        for comp, x in loc.items():
            if cnt.get(comp, 0) >= 3 and cnt.get("MEDIUM", 0) >= 3:
                m.offset[(circ, comp)] = x
        # ritmo base = alfa médio do MEDIUM na corrida, já sem o deslocamento
        m.base_circuito[circ] = float((s["alfa"] - s["composto"].map(
            lambda c: m.deslocamento(c, circ))).median())
    return m


def _offsets_efeitos_fixos(al: pd.DataFrame) -> dict:
    """Deslocamento de ritmo de cada composto em relação ao MEDIUM.

    alfa_stint = gama_(corrida, piloto) + offset_composto + erro
    Os efeitos fixos gama absorvem carro, piloto e condições da corrida;
    só pilotos que usaram 2+ compostos na corrida informam os offsets.
    """
    g = al.groupby(["corrida_id", "piloto"])
    D = pd.get_dummies(al["composto"]).reindex(columns=list(COMPOSTOS_SECOS), fill_value=0).astype(float)
    Dw = D - D.groupby([al["corrida_id"], al["piloto"]]).transform("mean")
    yw = al["alfa"] - g["alfa"].transform("mean")
    cols = [c for c in ("SOFT", "HARD") if Dw[c].abs().sum() > 0]
    if not cols:
        return {"MEDIUM": 0.0}
    coef, *_ = np.linalg.lstsq(Dw[cols].values, yw.values, rcond=None)
    out = {"MEDIUM": 0.0}
    out.update({c: float(x) for c, x in zip(cols, coef)})
    return out


# ========================================================= falha de desempenho
def eventos_falha(voltas: pd.DataFrame, modelo: ModeloDesgaste, cfg: Config) -> pd.DataFrame:
    """Uma linha por stint seco: tempo até a falha de desempenho ou censura.

    Colunas principais:
      duracao_obs   última idade do pneu no stint
      evento_emp    1 se a perda passou do limiar dentro do stint
      t_emp         idade da falha (ou duracao_obs se censurado)
      evento_hib    falha empírica OU pseudo-falha extrapolada (Lu & Meeker)
      t_hib         tempo correspondente
      motivo_fim    'parada' (manutenção preventiva) ou 'fim_corrida'
    """
    todos = voltas[voltas["corrida_seca"] & voltas["composto"].isin(COMPOSTOS_SECOS)]
    dur = todos.groupby("chave_stint").agg(
        duracao_obs=("idade_pneu", "max"), terminou_box=("entrada_box", "any"))
    val = voltas[voltas["valida_desgaste"]]
    linhas = []
    for chave, s in val.groupby("chave_stint"):
        if len(s) < cfg.min_voltas_stint_valido or chave not in dur.index:
            continue
        s = s.sort_values("idade_pneu")
        ref = s["tempo_corrigido"].iloc[: cfg.voltas_referencia_stint].mean()
        t_ref = float(s["idade_pneu"].iloc[: cfg.voltas_referencia_stint].mean())
        perda = (s["tempo_corrigido"] - ref).rolling(cfg.janela_media_movel,
                                                     min_periods=cfg.janela_media_movel).mean()
        cruzou = perda[perda > cfg.delta_falha_s]
        d_obs = float(dur.loc[chave, "duracao_obs"])
        if len(cruzou):
            ev_emp, t_emp = 1, float(s.loc[cruzou.index[0], "idade_pneu"])
        else:
            ev_emp, t_emp = 0, d_obs
        # trajetória linear do próprio stint
        inc = float(np.polyfit(s["idade_pneu"].astype(float), s["tempo_corrigido"], 1)[0])
        ev_hib, t_hib = ev_emp, t_emp
        if not ev_emp and inc > 0:
            t_ps = t_ref + cfg.delta_falha_s / inc
            if d_obs < t_ps <= cfg.multiplicador_max_pseudo_falha * d_obs:
                ev_hib, t_hib = 1, float(t_ps)
        linhas.append({
            "chave_stint": chave, "corrida_id": s["corrida_id"].iloc[0],
            "ano": s["ano"].iloc[0], "circuito": s["circuito"].iloc[0],
            "piloto": s["piloto"].iloc[0], "composto": s["composto"].iloc[0],
            "temp_pista": float(s["temp_pista"].mean()),
            "duracao_obs": d_obs, "inclinacao_s_por_volta": inc,
            "evento_emp": ev_emp, "t_emp": t_emp,
            "evento_hib": ev_hib, "t_hib": t_hib,
            "motivo_fim": "parada" if dur.loc[chave, "terminou_box"] else "fim_corrida",
        })
    return pd.DataFrame(linhas)


# ============================================================== perda no box
def medir_paradas(voltas: pd.DataFrame) -> pd.DataFrame:
    """Uma linha por parada em pista seca e bandeira verde.

    perda_s = (volta de entrada + volta de saída) - 2 x ritmo limpo do piloto
    nas voltas vizinhas. É o tempo de indisponibilidade do carro (TTR).
    tbf_s / tbf_voltas = tempo de pista desde o início do stint até a parada
    (TBF, o item volta a operar depois do reparo).
    """
    linhas = []
    for (cid, pil), s in voltas[voltas["corrida_seca"]].groupby(["corrida_id", "piloto"]):
        s = s.set_index("volta").sort_index()
        inicio_stint = int(s.index.min())
        for L in s.index[s["entrada_box"]]:
            tbf_s = float(s.loc[inicio_stint:L, "tempo_volta_s"].sum())
            tbf_v = int(L - inicio_stint + 1)
            perda = np.nan
            if L + 1 in s.index and not s.loc[[L, L + 1], "neutralizada"].any():
                viz = s.loc[[x for x in range(L - 4, L + 6)
                             if x in s.index and x not in (L, L + 1)]]
                viz = viz[viz["valida_desgaste"]]
                if len(viz) >= 3:
                    perda = float(s.loc[L, "tempo_volta_s"] + s.loc[L + 1, "tempo_volta_s"]
                                  - 2 * viz["tempo_volta_s"].median())
            linhas.append({"corrida_id": cid, "circuito": s["circuito"].iloc[0], "piloto": pil,
                           "volta": int(L), "composto": s.loc[L, "composto"],
                           "tbf_voltas": tbf_v, "tbf_s": tbf_s, "perda_s": perda})
            inicio_stint = int(L) + 1
    df = pd.DataFrame(linhas, columns=["corrida_id", "circuito", "piloto", "volta", "composto",
                                       "tbf_voltas", "tbf_s", "perda_s"])
    df.loc[~df["perda_s"].between(8, 60), "perda_s"] = np.nan
    return df


def estimar_perda_box(voltas: pd.DataFrame, cfg: Config) -> dict:
    """Perda de tempo mediana de uma parada, por circuito."""
    par = medir_paradas(voltas)
    out: dict = {}
    for circ in voltas.loc[voltas["corrida_seca"], "circuito"].unique():
        p = par.loc[par["circuito"] == circ, "perda_s"].dropna()
        out[circ] = float(np.median(p)) if len(p) >= 3 else cfg.perda_box_padrao_s
    return out
