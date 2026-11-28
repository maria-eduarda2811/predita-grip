"""
Preditor "o piloto vai parar nas próximas N voltas?".

Decisão tomada ao fim da volta L, só com informação disponível até L
(nada do futuro entra nas variáveis). Alvo = existe entrada no box em
L+1 ... L+N. A própria volta de entrada não entra como amostra, porque
o tempo dela já contém a entrada no pit lane (vazamento de informação).

Modelo híbrido: além das variáveis de corrida, entram a degradação prevista
pelo modelo físico/estatístico e a confiabilidade condicional R(t+N | t)
da Weibull. Isso amarra a parte de confiabilidade à parte de predição.

Algoritmo: XGBoost (Chen & Guestrin, 2016) quando instalado; senão,
HistGradientBoosting do scikit-learn (outra implementação de boosting
de árvores). As duas tratam NaN nativamente.

Avaliação: divisão temporal por corrida (as últimas corridas ficam para
teste), GroupKFold por corrida para escolher o limiar, e métricas próprias
para classe rara: precisão, recall, F1, AUC-PR (não acurácia).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, brier_score_loss,
                             confusion_matrix, f1_score, precision_recall_curve,
                             precision_score, recall_score, roc_auc_score)
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .config import COMPOSTOS_SECOS, Config

VARIAVEIS = [
    "idade_pneu", "stint", "fracao_corrida", "voltas_restantes", "posicao",
    "temp_pista", "perda_ritmo", "inclinacao_5", "delta_modelo", "R_cond",
    "neutralizada", "frente_parou", "paradas_feitas", "ja_usou_2_compostos",
    "composto_SOFT", "composto_MEDIUM", "composto_HARD",
    "paradas_pelotao_2v",
]


# ====================================================== engenharia de variáveis
def _inclinacao(s: pd.Series, janela=5) -> pd.Series:
    x = np.arange(janela, dtype=float)
    x -= x.mean()
    return s.rolling(janela, min_periods=janela).apply(
        lambda y: float(np.dot(x, y - y.mean()) / np.dot(x, x)), raw=True)


def construir_variaveis(voltas: pd.DataFrame, modelo_desgaste, confiab: dict,
                        cfg: Config) -> pd.DataFrame:
    v = voltas[voltas["corrida_seca"] & voltas["composto"].isin(COMPOSTOS_SECOS)].copy()
    v = v.sort_values(["corrida_id", "piloto", "volta"])
    N = cfg.horizonte_voltas

    # alvo: entrada no box em L+1..L+N
    g = v.groupby(["corrida_id", "piloto"])["entrada_box"]
    fut = sum(g.shift(-k).fillna(False).astype(int) for k in range(1, N + 1))
    v["alvo"] = (fut > 0).astype(int)

    v["fracao_corrida"] = v["volta"] / v["total_voltas"]
    v["paradas_feitas"] = g.cumsum() - v["entrada_box"].astype(int)
    v["ja_usou_2_compostos"] = (v.groupby(["corrida_id", "piloto"])["composto"]
                                .transform(lambda s: (~s.duplicated()).cumsum()) >= 2).astype(int)

    # perda de ritmo causal: referência = 3 primeiras voltas válidas do stint
    tc = v["tempo_corrigido"].where(v["valida_desgaste"])
    gs = tc.groupby(v["chave_stint"])
    n_val = v["valida_desgaste"].astype(int).groupby(v["chave_stint"]).cumsum()
    soma3 = tc.where(n_val <= cfg.voltas_referencia_stint).fillna(0).groupby(v["chave_stint"]).cumsum()
    ref = (soma3 / cfg.voltas_referencia_stint).where(n_val >= cfg.voltas_referencia_stint)
    ultimos = gs.transform(lambda s: s.ffill().rolling(cfg.janela_media_movel,
                                                       min_periods=1).mean())
    v["perda_ritmo"] = ultimos - ref
    v["inclinacao_5"] = gs.transform(lambda s: _inclinacao(s.ffill()))

    v["delta_modelo"] = np.nan
    v["R_cond"] = np.nan
    for comp in COMPOSTOS_SECOS:
        m = v["composto"] == comp
        if m.any():
            v.loc[m, "delta_modelo"] = [float(modelo_desgaste.delta(comp, i, c))
                                        for i, c in zip(v.loc[m, "idade_pneu"], v.loc[m, "circuito"])]
            if comp in confiab:
                v.loc[m, "R_cond"] = confiab[comp].R_condicional(v.loc[m, "idade_pneu"], N)

    # carro da frente parou nesta volta ou na anterior? (efeito "undercut")
    v["frente_parou"] = np.nan
    if v["posicao"].notna().any():
        box = set(zip(v.loc[v["entrada_box"], "corrida_id"],
                      v.loc[v["entrada_box"], "piloto"], v.loc[v["entrada_box"], "volta"]))
        quem = {(c, l, p): pil for c, l, p, pil in
                zip(v["corrida_id"], v["volta"], v["posicao"], v["piloto"]) if pd.notna(p)}
        fr = []
        for c, l, p in zip(v["corrida_id"], v["volta"], v["posicao"]):
            ant = quem.get((c, l, p - 1)) if pd.notna(p) else None
            fr.append(np.nan if ant is None else
                      float((c, ant, l) in box or (c, ant, l - 1) in box))
        v["frente_parou"] = fr

    for comp in COMPOSTOS_SECOS:
        v[f"composto_{comp}"] = (v["composto"] == comp).astype(int)
    v["neutralizada"] = v["neutralizada"].astype(int)
    if "composto_c" not in v.columns:
        v["composto_c"] = np.nan
    v["composto_c"] = pd.to_numeric(v["composto_c"], errors="coerce")

    # efeito cascata: quantos OUTROS carros entraram no box nesta volta e na anterior
    eb = v["entrada_box"].astype(int)
    por_volta = eb.groupby([v["corrida_id"], v["volta"]]).sum()
    duas = por_volta + por_volta.groupby(level=0).shift(1).fillna(0)
    total = duas.reindex(pd.MultiIndex.from_arrays([v["corrida_id"], v["volta"]])).values
    proprio = eb + eb.groupby([v["corrida_id"], v["piloto"]]).shift(1).fillna(0)
    v["paradas_pelotao_2v"] = total - proprio.values

    # janela de box: distância em segundos para o carro de trás e para o da frente
    tv = voltas.sort_values(["corrida_id", "piloto", "volta"])
    acum = tv.groupby(["corrida_id", "piloto"])["tempo_volta_s"].transform(
        lambda s: s.fillna(s.median()).cumsum())
    t_acum = dict(zip(zip(tv["corrida_id"], tv["piloto"], tv["volta"]), acum))
    t_pos = {(c, l, p): t_acum.get((c, pil, l)) for c, pil, l, p in
             zip(tv["corrida_id"], tv["piloto"], tv["volta"], tv["posicao"]) if pd.notna(p)}
    meu = np.array([t_acum.get(k, np.nan) for k in
                    zip(v["corrida_id"], v["piloto"], v["volta"])], dtype=float)
    tras = np.array([t_pos.get((c, l, p + 1), np.nan) if pd.notna(p) else np.nan
                     for c, l, p in zip(v["corrida_id"], v["volta"], v["posicao"])], dtype=float)
    frente = np.array([t_pos.get((c, l, p - 1), np.nan) if pd.notna(p) else np.nan
                       for c, l, p in zip(v["corrida_id"], v["volta"], v["posicao"])], dtype=float)
    v["gap_tras"] = tras - meu
    v["gap_frente"] = meu - frente
    perda = v["circuito"].map(getattr(cfg, "perda_box_circuito", {}) or {}).fillna(cfg.perda_box_padrao_s)
    v["janela_box"] = v["gap_tras"] - perda

    amostras = v[~v["entrada_box"] & (v["volta"] >= 2) & v["idade_pneu"].notna()]
    return amostras.reset_index(drop=True)


# ============================================================= modelo
def _novo_modelo(y, semente, params=None):
    pos = max(int(y.sum()), 1)
    neg = max(int(len(y) - y.sum()), 1)
    try:
        from xgboost import XGBClassifier
        p = dict(n_estimators=400, max_depth=5, learning_rate=0.05, subsample=0.8,
                 colsample_bytree=0.8, scale_pos_weight=neg / pos,
                 eval_metric="aucpr", random_state=semente, n_jobs=-1)
        p.update(params or {})
        return "XGBoost", XGBClassifier(**p)
    except ImportError:
        p = dict(max_iter=400, learning_rate=0.05, max_leaf_nodes=31,
                 l2_regularization=1.0, class_weight="balanced", random_state=semente)
        p.update({k: v for k, v in (params or {}).items() if k in ("max_depth", "learning_rate")})
        return "HistGradientBoosting (sklearn)", HistGradientBoostingClassifier(**p)


def metricas(y, p, limiar) -> dict:
    yh = (p >= limiar).astype(int)
    tn, fp, fn, tp = confusion_matrix(y, yh, labels=[0, 1]).ravel()
    return {"precisao": precision_score(y, yh, zero_division=0),
            "recall": recall_score(y, yh, zero_division=0),
            "f1": f1_score(y, yh, zero_division=0),
            "auc_roc": roc_auc_score(y, p) if len(set(y)) > 1 else np.nan,
            "auc_pr": average_precision_score(y, p) if len(set(y)) > 1 else np.nan,
            "brier": brier_score_loss(y, p), "limiar": limiar,
            "vp": int(tp), "fp": int(fp), "fn": int(fn), "vn": int(tn),
            "taxa_positivos": float(np.mean(y))}


def _melhor_limiar(y, p):
    pr, rc, th = precision_recall_curve(y, p)
    f1 = 2 * pr * rc / np.maximum(pr + rc, 1e-12)
    i = int(np.nanargmax(f1[:-1])) if len(th) else 0
    return float(th[i]) if len(th) else 0.5

def _limiar_recall(y, p, recall_min):
    """Maior limiar que ainda garante o recall mínimo na validação (menos alarmes falsos)."""
    pr, rc, th = precision_recall_curve(y, p)
    ok = np.where(rc[:-1] >= recall_min)[0]
    return float(th[ok[-1]]) if len(ok) else _melhor_limiar(y, p)


@dataclass
class PreditorParada:
    cfg: Config
    algoritmo: str = ""
    modelo: object = None
    limiar: float = 0.5
    variaveis: list = field(default_factory=lambda: list(VARIAVEIS))
    resultados: dict = field(default_factory=dict)

    def prever_proba(self, X: pd.DataFrame) -> np.ndarray:
        return self.modelo.predict_proba(X[self.variaveis].astype(float))[:, 1]

    def treinar_e_avaliar(self, amostras: pd.DataFrame, corridas_teste: list) -> dict:
        tr = amostras[~amostras["corrida_id"].isin(corridas_teste)]
        te = amostras[amostras["corrida_id"].isin(corridas_teste)]
        Xtr, ytr = tr[self.variaveis].astype(float), tr["alvo"].values
        Xte, yte = te[self.variaveis].astype(float), te["alvo"].values

                # busca de hiperparâmetros + limiar, só com validação cruzada no treino
        k = min(self.cfg.folds_validacao, tr["corrida_id"].nunique())
        dobras = list(GroupKFold(n_splits=k).split(Xtr, ytr, tr["corrida_id"]))
        grade = [{"max_depth": d, "learning_rate": lr, "n_estimators": n}
            for d in (2, 3, 4) for lr, n in ((0.01, 1200), (0.02, 800), (0.03, 400))]
        busca, melhor = [], None
        for params in grade:
            oof_p = np.zeros(len(tr))
            for itr, iva in dobras:
                _, m = _novo_modelo(ytr[itr], self.cfg.semente, params)
                m.fit(Xtr.iloc[itr], ytr[itr])
                oof_p[iva] = m.predict_proba(Xtr.iloc[iva])[:, 1]
            ap = average_precision_score(ytr, oof_p)
            busca.append({**params, "auc_pr_validacao": round(float(ap), 4)})
            if melhor is None or ap > melhor[0]:
                melhor = (ap, params, oof_p)
        _, self.params, oof = melhor
        self.limiar = (_limiar_recall(ytr, oof, self.cfg.recall_minimo)
             if self.cfg.recall_minimo > 0 else _melhor_limiar(ytr, oof))

        self.algoritmo, self.modelo = _novo_modelo(ytr, self.cfg.semente, self.params)
        self.modelo.fit(Xtr, ytr)
        p = self.modelo.predict_proba(Xte)[:, 1]

        # linhas de base para comparação
        log = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                            LogisticRegression(class_weight="balanced", max_iter=2000))
        log.fit(Xtr, ytr)
        p_log = log.predict_proba(Xte)[:, 1]
        oof_log = log.predict_proba(Xtr)[:, 1]
        regra = (1 - te["R_cond"].fillna(1)).values        # só confiabilidade

        self.resultados = {
            "algoritmo": self.algoritmo,
            "n_treino": int(len(tr)), "n_teste": int(len(te)),
            "corridas_teste": list(corridas_teste),
            "modelo": metricas(yte, p, self.limiar),
            "validacao_cruzada_treino": metricas(ytr, oof, self.limiar),
            "regressao_logistica": metricas(yte, p_log, _melhor_limiar(ytr, oof_log)),
            "regra_confiabilidade": metricas(yte, regra,
                                             _melhor_limiar(ytr, (1 - tr["R_cond"].fillna(1)).values)),
        }
        self.resultados["hiperparametros"] = self.params
        self.resultados["busca_hiperparametros"] = busca
        amostra = te.sample(min(len(te), 15000), random_state=self.cfg.semente)
        imp = permutation_importance(self.modelo, amostra[self.variaveis].astype(float),
                                     amostra["alvo"].values, scoring="average_precision",
                                     n_repeats=5, random_state=self.cfg.semente)
        self.resultados["importancia"] = (pd.Series(imp.importances_mean, index=self.variaveis)
                                          .sort_values(ascending=False).to_dict())
        self.resultados["_y_teste"], self.resultados["_p_teste"] = yte, p
        return self.resultados
