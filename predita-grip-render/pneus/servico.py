"""
Camada de serviço do site: guarda o estado (fontes, modelos treinados) e
entrega para a API dicionários prontos para virar JSON.

As fontes ficam embrulhadas em FonteControlada, que permite "derrubar" uma
fonte pela interface. Isso dispara o mesmo caminho de uma falha real
(retentativa -> disjuntor -> próxima fonte), então dá para demonstrar a
tolerância a falhas ao vivo na apresentação.
"""
from __future__ import annotations

import math
import os
import pickle
import threading
import time
import traceback

import numpy as np
import pandas as pd

from . import confiabilidade as cf
from . import desgaste as dg
from .config import COMPOSTOS_SECOS, Config
from . import disponibilidade as disp
from .decisor import Decisor, analisar_redundancia, avaliar_replay, replay
from .estrategia import OtimizadorEstrategia
from .fontes import (Fonte, FonteFastF1, FonteKaggleLocal, FonteKaggleStints,
                        FonteOpenF1, GerenciadorFontes, id_corrida)
from .preditor import PreditorParada, construir_variaveis
from .tolerancia import REGISTRO_GLOBAL, FalhaFonte, FalhaTotalFontes


# ----------------------------------------------------------- utilidades JSON
def limpar(o):
    """Converte numpy/pandas/NaN para tipos que o JSON aceita."""
    if isinstance(o, dict):
        return {str(k): limpar(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [limpar(v) for v in o]
    if isinstance(o, np.ndarray):
        return [limpar(v) for v in o.tolist()]
    if isinstance(o, pd.Series):
        return [limpar(v) for v in o.tolist()]
    if isinstance(o, pd.DataFrame):
        return [limpar(r) for r in o.to_dict(orient="records")]
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        f = float(o)
        return None if math.isnan(f) or math.isinf(f) else f
    if o is pd.NA or o is pd.NaT:
        return None
    return o


def _biblioteca_instalada(nome):
    try:
        __import__(nome)
        return True
    except ImportError:
        return False


# ------------------------------------------------------ fonte com interruptor
class FonteControlada(Fonte):
    def __init__(self, interna: Fonte, rotulo: str, descricao: str):
        self.interna = interna
        self.nome = interna.nome
        self.rotulo = rotulo
        self.descricao = descricao
        self.desligada = False

    def _checar(self):
        if self.desligada:
            raise FalhaFonte("fonte derrubada pela interface (simulação de falha)")

    def listar_corridas(self, ano):
        self._checar()
        return self.interna.listar_corridas(ano)

    def carregar_corrida(self, ano, rodada):
        self._checar()
        return self.interna.carregar_corrida(ano, rodada)

    def falhas_catastroficas(self):
        return self.interna.falhas_catastroficas()


# --------------------------------------------------------------- o serviço
class Servico:
    def __init__(self, pasta_kaggle: str | None, pasta_dados: str = "dados_site",
                 usar_fastf1=True, usar_openf1=True, cfg: Config | None = None):
        os.makedirs(pasta_dados, exist_ok=True)
        self.pasta = pasta_dados
        self.cfg = cfg or Config(pasta_cache=os.path.join(pasta_dados, "cache_corridas"),
                                 espera_inicial_s=0.5, tempo_recuperacao_disjuntor_s=60)
        if pasta_kaggle:
            self.cfg.arquivo_compostos = os.path.join(pasta_kaggle, "compostos_pirelli.csv")
        self.openf1 = FonteOpenF1()
        fontes = []
        if usar_fastf1:
            fontes.append(FonteControlada(FonteFastF1(os.path.join(pasta_dados, "cache_fastf1")),
                                          "FastF1", "biblioteca Python, dados oficiais de cronometragem"))
        if usar_openf1:
            fontes.append(FonteControlada(self.openf1, "OpenF1", "API pública, 2023 em diante, ao vivo"))
        if pasta_kaggle:
            fontes.append(FonteControlada(FonteKaggleLocal(pasta_kaggle), "Base Kaggle",
                                          f"CSV local em {pasta_kaggle}"))
            fontes.append(FonteControlada(FonteKaggleStints(pasta_kaggle), "Kaggle Stints",
                                             "stints do Kaggle (2019–2024) + voltas da base Kaggle"))
        self.fontes = fontes
        self.ger = GerenciadorFontes(fontes, self.cfg, usar_cache=True)
        self._lock = threading.Lock()
        self.treino = {"status": "nao_treinado", "mensagem": "Nenhum modelo treinado ainda.",
                       "progresso": 0.0}
        self.m: dict | None = None
        self._memo_corridas: dict = {}
        self._carregar_modelo_salvo()

    # ============================================================ fontes
    def status(self) -> dict:
        disp = REGISTRO_GLOBAL.disponibilidade()
        fontes = []
        for f in self.fontes:
            d = self.ger.disjuntores[f.nome]
            inst = {"fastf1": _biblioteca_instalada("fastf1")}.get(f.nome, True)
            fontes.append({"nome": f.nome, "rotulo": f.rotulo, "descricao": f.descricao,
                           "derrubada": f.desligada, "biblioteca_instalada": inst,
                           "disjuntor": d.estado, "falhas_consecutivas": d.falhas_consecutivas,
                           **disp.get(f.nome, {"tentativas": 0, "sucessos": 0,
                                               "disponibilidade": None})})
        ev = [e.__dict__ for e in REGISTRO_GLOBAL.eventos[-80:]][::-1]
        return limpar({"fontes": fontes, "eventos": ev, "treino": self.treino,
                       "cobertura": self.ger.cobertura[-40:][::-1],
                       "modelo": self._resumo_modelo()})

    def derrubar_fonte(self, nome: str, derrubada: bool) -> dict:
        for f in self.fontes:
            if f.nome == nome:
                f.desligada = derrubada
                REGISTRO_GLOBAL.registrar(nome, "degradacao" if derrubada else "recuperacao",
                                          "derrubada pela interface" if derrubada
                                          else "religada pela interface")
                if not derrubada:
                    self.ger.disjuntores[nome].sucesso()
        return self.status()

    def limpar_cache_corrida(self, ano, rodada):
        arq = self.ger.cache._arq(ano, rodada)
        if os.path.exists(arq):
            os.remove(arq)
        self._memo_corridas.pop(id_corrida(ano, rodada), None)

    # =========================================================== corridas
    def calendario(self, ano: int) -> list:
        return limpar(self.ger.listar_corridas(ano))

    def _corrida_df(self, ano, rodada, ignorar_cache=False) -> pd.DataFrame:
        cid = id_corrida(ano, rodada)
        if ignorar_cache:
            self.limpar_cache_corrida(ano, rodada)
        if cid not in self._memo_corridas:
            self._memo_corridas[cid] = self.ger.carregar_corrida(ano, rodada)
        return self._memo_corridas[cid]

    def corrida(self, ano: int, rodada: int, ignorar_cache=False) -> dict:
        df = self._corrida_df(ano, rodada, ignorar_cache)
        return self._descrever_corrida(df)

    def _descrever_corrida(self, df: pd.DataFrame) -> dict:
        df = df.sort_values(["piloto", "volta"])
        ultima = df.groupby("piloto")["volta"].max().sort_values(ascending=False)
        pilotos = []
        for pil in ultima.index:
            s = df[df["piloto"] == pil]
            stints = []
            for stn, g in s.groupby("stint", dropna=True):
                stints.append({"stint": stn, "composto": g["composto"].mode().iloc[0]
                               if g["composto"].notna().any() else None,
                               "inicio": g["volta"].min(), "fim": g["volta"].max(),
                               "idade_inicial": g["idade_pneu"].min()})
            pilotos.append({
                "piloto": pil, "voltas_completadas": s["volta"].max(),
                "posicao_final": s.sort_values("volta")["posicao"].iloc[-1]
                if s["posicao"].notna().any() else None,
                "paradas": s.loc[s["entrada_box"], "volta"].tolist(),
                "stints": stints,
                "voltas": s[["volta", "tempo_volta_s", "composto", "idade_pneu",
                             "entrada_box", "saida_box"]].values.tolist(),
            })
        if all(p["posicao_final"] is not None for p in pilotos):
            pilotos.sort(key=lambda p: (-p["voltas_completadas"], p["posicao_final"]))
        r0 = df.iloc[0]
        return limpar({
            "corrida_id": r0["corrida_id"], "ano": r0["ano"], "rodada": r0["rodada"],
            "circuito": r0["circuito"], "gp": r0.get("gp"), "fonte": r0["fonte"],
            "total_voltas": df["total_voltas"].max(), "temp_pista": r0["temp_pista"],
            "chuva": bool(df["chuva"].any()), "n_pilotos": len(pilotos),
            "usada_no_treino": bool(self.m and r0["corrida_id"] in self.m["corridas"]),
            "colunas_volta": ["volta", "tempo_volta_s", "composto", "idade_pneu",
                              "entrada_box", "saida_box"],
            "pilotos": pilotos,
        })

    # ============================================================== treino
    def iniciar_treino(self, anos: list, rodadas: list | None = None) -> dict:
        with self._lock:
            if self.treino["status"] == "treinando":
                return self.treino
            self.treino = {"status": "treinando", "mensagem": "Carregando corridas...",
                           "progresso": 0.02, "anos": anos, "inicio": time.time()}
        threading.Thread(target=self._treinar, args=(anos, rodadas), daemon=True).start()
        return self.treino

    def _passo(self, msg, prog):
        self.treino.update({"mensagem": msg, "progresso": prog})

    def _treinar(self, anos, rodadas):
        cfg = self.cfg
        try:
            partes = []
            cal = []
            for ano in anos:
                try:
                    c = self.ger.listar_corridas(ano)
                    cal += [(ano, int(r)) for r in c["rodada"] if not rodadas or int(r) in rodadas]
                except FalhaTotalFontes:
                    continue
            if not cal:
                raise RuntimeError("nenhuma fonte entregou o calendário dos anos escolhidos")
            for i, (ano, rod) in enumerate(cal):
                self._passo(f"Carregando {ano} rodada {rod} ({i + 1} de {len(cal)})",
                            0.02 + 0.55 * i / len(cal))
                try:
                    partes.append(self._corrida_df(ano, rod))
                except FalhaTotalFontes:
                    continue
            if len(partes) < 3:
                raise RuntimeError(f"só {len(partes)} corridas carregadas; são necessárias 3 ou mais")
            df = pd.concat(partes, ignore_index=True)
            self._passo("Limpando voltas e ajustando o desgaste", 0.6)
            voltas = dg.preparar_voltas(df, cfg)
            ordem = (voltas[["corrida_id", "ano", "rodada"]].drop_duplicates()
                     .sort_values(["ano", "rodada"])["corrida_id"].tolist())
            n_te = max(1, int(round(len(ordem) * cfg.fracao_corridas_teste)))
            teste, treino_ids = ordem[-n_te:], ordem[:-n_te]
            if any(c.startswith("2026") for c in ordem):     # teste fixo: temporada atual
                teste = [c for c in ordem if c.startswith("2026")]
                treino_ids = [c for c in ordem if c not in teste]
            v_tr = voltas[voltas["corrida_id"].isin(treino_ids)]
            modelo = dg.ajustar_modelo_desgaste(v_tr, cfg)
            perda_box = dg.estimar_perda_box(voltas, cfg)
            cfg.perda_box_circuito = dg.estimar_perda_box(v_tr, cfg)   # só corridas de treino
            self._passo("Ajustando Weibull com censura", 0.7)
            ev = dg.eventos_falha(v_tr, modelo, cfg)
            cat = self.ger.falhas_catastroficas()
            if cat is not None:
                cat = cat[cat["corrida_id"].isin(treino_ids)]
            lam = cf.taxa_falha_catastrofica(cat, float(len(v_tr)))
            conf = cf.analisar_por_composto(ev, "t_hib", "evento_hib", lam["lambda"])
            wb = {c: x["weibull"] for c, x in conf.items()}
            self._passo("Treinando o preditor de parada", 0.8)
            amostras = construir_variaveis(voltas, modelo, wb, cfg)
            pred = PreditorParada(cfg)
            res = pred.treinar_e_avaliar(amostras, teste)
            res.pop("_y_teste", None)
            res.pop("_p_teste", None)
            a_tr = amostras[amostras["corrida_id"].isin(treino_ids)]
            grade = np.linspace(0.05, 0.95, 91)
            f1s = [2 * int(((a_tr["R_cond"] < r) & (a_tr["alvo"] == 1)).sum())
                   / max(int((a_tr["R_cond"] < r).sum()) + int(a_tr["alvo"].sum()), 1) for r in grade]
            r_cond = float(grade[int(np.argmax(f1s))])
            circuitos = {}
            for c, s in voltas.groupby("circuito"):
                circuitos[c] = {"voltas": int(s["total_voltas"].median()),
                                "perda_box": perda_box.get(c, cfg.perda_box_padrao_s),
                                "corridas": int(s["corrida_id"].nunique())}
            self.m = {"modelo": modelo, "wb": wb, "pred": pred, "ev": ev, "lam": lam,
                      "paradas": dg.medir_paradas(voltas),
                      "perda_box": perda_box, "circuitos": circuitos, "r_cond": r_cond,
                      "metricas": res, "corridas": ordem, "teste": teste, "anos": anos,
                      "p_sc": _prob_sc(voltas) or cfg.prob_safety_car_por_volta,
                      "fontes": df.groupby("corrida_id")["fonte"].first().value_counts().to_dict(),
                      "treinado_em": time.strftime("%Y-%m-%d %H:%M")}
            with open(os.path.join(self.pasta, "modelo_treinado.pkl"), "wb") as f:
                pickle.dump(self.m, f)
            self.treino = {"status": "pronto", "progresso": 1.0, "anos": anos,
                           "mensagem": f"Modelo treinado com {len(ordem)} corridas "
                                       f"({len(teste)} reservadas para teste)."}
        except Exception as exc:                                  # noqa: BLE001
            self.treino = {"status": "erro", "progresso": 0.0, "anos": anos,
                           "mensagem": f"{type(exc).__name__}: {exc}",
                           "detalhe": traceback.format_exc(limit=3)}

    def _carregar_modelo_salvo(self):
        arq = os.path.join(self.pasta, "modelo_treinado.pkl")
        if os.path.exists(arq):
            try:
                with open(arq, "rb") as f:
                    self.m = pickle.load(f)
                self.treino = {"status": "pronto", "progresso": 1.0, "anos": self.m["anos"],
                               "mensagem": f"Modelo salvo carregado ({len(self.m['corridas'])} corridas, "
                                           f"treinado em {self.m['treinado_em']})."}
            except Exception as exc:                              # noqa: BLE001
                self.treino = {"status": "nao_treinado", "progresso": 0.0,
                               "mensagem": f"Modelo salvo ilegível ({exc}); treine de novo."}

    def _exigir_modelo(self):
        if not self.m:
            raise RuntimeError("Treine o modelo primeiro (aba Modelo).")
        return self.m

    def _resumo_modelo(self):
        if not self.m:
            return None
        r = self.m["metricas"]
        return {"anos": self.m["anos"], "corridas": len(self.m["corridas"]),
                "teste": self.m["teste"], "algoritmo": r["algoritmo"], "fontes": self.m["fontes"],
                "metricas_teste": r["modelo"], "logistica": r["regressao_logistica"],
                "regra_confiabilidade": r["regra_confiabilidade"],
                "importancia": dict(list(r["importancia"].items())[:10]),
                "circuitos": self.m["circuitos"], "treinado_em": self.m["treinado_em"],
                "limiar_ml": self.m["pred"].limiar, "limiar_confiabilidade": self.m["r_cond"]}

    # ===================================================== confiabilidade
    def confiabilidade(self, delta: float | None = None, metodo: str = "hibrido") -> dict:
        m = self._exigir_modelo()
        ev = m["ev"]
        if delta is not None and abs(delta - self.cfg.delta_falha_s) > 1e-9:
            # recalcula os tempos até a falha com outro limiar (as voltas vêm do cache)
            c2 = Config(**{**self.cfg.__dict__, "delta_falha_s": delta})
            partes = []
            for c in m["corridas"]:
                if c in m["teste"]:
                    continue
                a, r = c.split("-")
                try:
                    partes.append(self._corrida_df(int(a), int(r)))
                except FalhaTotalFontes:
                    pass
            v = dg.preparar_voltas(pd.concat(partes, ignore_index=True), c2)
            ev = dg.eventos_falha(v, m["modelo"], c2)
        col_t, col_e = ("t_hib", "evento_hib") if metodo == "hibrido" else ("t_emp", "evento_emp")
        conf = cf.analisar_por_composto(ev, col_t, col_e, m["lam"]["lambda"])
        tmax = max([x["weibull"].eta for x in conf.values()] + [10]) * 2.2
        t = np.linspace(0.5, tmax, 160)
        cp = float(np.mean(list(m["perda_box"].values())))
        out = {}
        for c, x in conf.items():
            wb, km = x["weibull"], x["km"]
            troca = cf.idade_otima_troca(wb, cp, cp + self.cfg.custo_falha_catastrofica_s)
            s = ev[ev["composto"] == c]
            ex = x["exponencial"]
            out[c] = {**wb.resumo(), **x["teste_beta"],
                      "exponencial": ex.resumo(),
                      "curva": {"t": t, "R": wb.R(t), "h": wb.h(t), "f": wb.f(t), "H": wb.H(t),
                                "L": wb.L(t), "R_exp": ex.R(t), "L_exp": ex.L(t)},
                      "km": {"t": km["t"], "S": km["S"], "inf": km["ic_inf"], "sup": km["ic_sup"]},
                      "troca_otima": {k: v for k, v in troca.items() if k != "curva"},
                      "custo_troca": {"T": troca["curva"]["T"], "C": troca["curva"]["C"]},
                      "fracao_censurada": float(1 - s[col_e].mean()) if len(s) else None,
                      "stints_parada": int((s["motivo_fim"] == "parada").sum()) if len(s) else 0}
        return limpar({"delta_falha_s": delta or self.cfg.delta_falha_s, "metodo": metodo,
                       "compostos": out, "falha_catastrofica": m["lam"],
                       "perda_box_media_s": cp})

    def desgaste(self) -> dict:
        m = self._exigir_modelo()
        mod = m["modelo"]
        t = np.arange(0, 46)
        out = {}
        for c in COMPOSTOS_SECOS:
            cv = mod.globais[c]
            X = np.column_stack([t, t ** 2])
            ep = np.sqrt(np.einsum("ij,jk,ik->i", X, cv.cov, X))
            y = cv.delta(t)
            out[c] = {"a": cv.a, "b": cv.b, "sigma": cv.sigma, "n_stints": cv.n_stints,
                      "offset_s": mod.deslocamento(c), "t": t, "delta": y,
                      "inf": y - 1.96 * ep, "sup": y + 1.96 * ep}
        por_circ = [{"circuito": k[0], "composto": k[1], "a": v.a, "b": v.b,
                     "n_stints": v.n_stints, "usado": v.n_stints >= self.cfg.min_stints_modelo_circuito}
                    for k, v in mod.por_circuito.items()]
        return limpar({"compostos": out, "por_circuito": por_circ,
                       "efeito_combustivel": self.cfg.efeito_combustivel_s_por_volta,
                       "delta_falha_s": self.cfg.delta_falha_s})

    # ========================================================== estratégia
    def _otimizador(self, circuito, voltas=None, perda_box=None, cfg=None):
        m = self._exigir_modelo()
        info = m["circuitos"].get(circuito, {})
        return OtimizadorEstrategia(m["modelo"], m["wb"], circuito,
                                    int(voltas or info.get("voltas") or 60),
                                    float(perda_box or info.get("perda_box") or self.cfg.perda_box_padrao_s),
                                    cfg or self.cfg, m["lam"]["lambda"])

    def estrategia(self, circuito, voltas=None, perda_box=None, prob_sc=None,
                   r_min=None, penalidade=None, max_paradas=None, n_sim=300) -> dict:
        m = self._exigir_modelo()
        c2 = Config(**{**self.cfg.__dict__})
        if r_min is not None:
            c2.confiabilidade_minima_stint = r_min
        if penalidade is not None:
            c2.penalidade_pos_falha_s = penalidade
        if max_paradas is not None:
            c2.max_paradas = int(max_paradas)
        ot = self._otimizador(circuito, voltas, perda_box, c2)
        planos = ot.otimizar(top=8)
        if planos.empty:
            return {"circuito": circuito, "planos": [], "monte_carlo": [],
                    "aviso": "Nenhuma estratégia satisfaz as restrições; reduza a confiabilidade mínima."}
        p = prob_sc if prob_sc is not None else m["p_sc"]
        mc = ot.monte_carlo(planos.head(6), n_sim=n_sim, prob_sc=p, semente=self.cfg.semente)
        return limpar({"circuito": circuito, "voltas": ot.L, "perda_box": ot.perda_box,
                       "prob_sc": p, "planos": planos, "monte_carlo": mc,
                       "circuito_conhecido": circuito in m["circuitos"]})

    # ============================================================ decisor
    def _decidir_corrida(self, df: pd.DataFrame, arquitetura="tmr", falhas=None,
                         total_voltas=None, so_ultima=False, pilotos=None,
                         janela_temporal=1) -> pd.DataFrame:
        m = self._exigir_modelo()
        cfg = Config(**{**self.cfg.__dict__, "confiabilidade_condicional_minima": m["r_cond"],
                   "perda_box_circuito": m["perda_box"]})
        if total_voltas:
            df = df.assign(total_voltas=float(total_voltas))
        voltas = dg.preparar_voltas(df, cfg)
        am = construir_variaveis(voltas, m["modelo"], m["wb"], cfg)
        if am.empty:
            return am
        circ = df["circuito"].iloc[0]
        dec = Decisor(m["pred"], m["wb"], {circ: self._otimizador(circ, df["total_voltas"].max(), cfg=cfg)},
                      cfg, arquitetura, semente=cfg.semente)
        rep = replay(dec, am, prob_falha=falhas, semente=cfg.semente, pilotos=pilotos,
                     so_ultima=so_ultima, janela_temporal=janela_temporal)
        if rep.empty:
            return rep
        # nomes curtos usados pela interface
        rep = rep.rename(columns={"A_ML": "voto_A", "B_confiabilidade": "voto_B",
                                  "C_otimizacao": "voto_C", "motivo_A_ML": "motivo_A",
                                  "motivo_B_confiabilidade": "motivo_B",
                                  "motivo_C_otimizacao": "motivo_C"})
        rep["p_ml"] = rep["valor_A_ML"].where(rep["voto_A"].notna())
        rep["vida_residual"] = [float(m["wb"][c].L(i)) if c in m["wb"] and pd.notna(i) else None
                                for c, i in zip(rep["composto"], rep["idade_pneu"])]
        return rep

    def replay(self, ano, rodada, piloto, arquitetura="tmr", falhas=None,
               janela_temporal=1) -> dict:
        m = self._exigir_modelo()
        df = self._corrida_df(ano, rodada)
        sub = df[df["piloto"] == piloto]
        if sub.empty:
            raise ValueError(f"piloto {piloto} não está nesta corrida")
        dec = self._decidir_corrida(df, arquitetura, falhas, pilotos=[piloto],
                                    janela_temporal=janela_temporal)
        paradas = sub.loc[sub["entrada_box"], "volta"].astype(int).tolist()
        aviso = None
        if dec.empty:
            aviso = ("Corrida com chuva ou pneus intermediários/de chuva: o modelo cobre só "
                     "pista seca, então não há decisões para mostrar."
                     if df["chuva"].any() or df["composto"].isin(["INTERMEDIATE", "WET"]).any()
                     else "Sem voltas válidas para este piloto.")
        resumo, redund = {}, {}
        if len(dec):
            ev = avaliar_replay(dec.rename(columns={"voto_A": "A_ML"}), dec, self.cfg.horizonte_voltas)
            resumo = {k: ev[k] for k in ("vp", "fp", "fn", "f1", "trocas_de_decisao")}
            resumo["modos"] = dec["modo"].value_counts().to_dict()
            redund = analisar_redundancia(dec.rename(columns={
                "voto_A": "A_ML", "voto_B": "B_confiabilidade", "voto_C": "C_otimizacao"}))
        return limpar({"corrida_id": df["corrida_id"].iloc[0], "circuito": df["circuito"].iloc[0],
                       "piloto": piloto, "arquitetura": arquitetura, "paradas_reais": paradas,
                       "janela_temporal": janela_temporal,
                       "usada_no_treino": df["corrida_id"].iloc[0] in m["corridas"]
                       and df["corrida_id"].iloc[0] not in m["teste"],
                       "horizonte": self.cfg.horizonte_voltas, "voltas": dec, "resumo": resumo,
                       "redundancia": redund, "aviso": aviso})

    # ====================================================== disponibilidade
    def _paradas(self) -> pd.DataFrame:
        m = self._exigir_modelo()
        if m.get("paradas") is None:                 # modelo salvo por versão antiga
            partes = []
            for c in m["corridas"]:
                a, r = c.split("-")
                try:
                    partes.append(self._corrida_df(int(a), int(r)))
                except FalhaTotalFontes:
                    pass
            m["paradas"] = dg.medir_paradas(dg.preparar_voltas(pd.concat(partes, ignore_index=True), self.cfg))
        return m["paradas"]

    def disponibilidade(self, circuito: str | None = None) -> dict:
        par = self._paradas()
        carro = disp.analisar_carro(par if not circuito else par[par["circuito"] == circuito])
        nomes = [f.nome for f in self.fontes]
        n_falha_total = sum(1 for e in REGISTRO_GLOBAL.eventos
                            if e.componente == "gerenciador" and e.tipo == "degradacao")
        fontes = disp.analisar_fontes(REGISTRO_GLOBAL.disponibilidade(), nomes,
                                      len(self.ger.cobertura), n_falha_total)
        fontes["rotulos"] = {f.nome: f.rotulo for f in self.fontes}
        ttr = par["perda_s"].dropna()
        hist = np.histogram(ttr, bins=np.arange(np.floor(ttr.min()) if len(ttr) else 0,
                                                (np.ceil(ttr.max()) if len(ttr) else 1) + 1, 1))
        return limpar({"circuito": circuito, "carro": carro, "fontes": fontes,
                       "circuitos": sorted(par["circuito"].unique().tolist()),
                       "histograma_ttr": {"bordas": hist[1], "contagem": hist[0]}})

    def ao_vivo(self, chave="latest", total_voltas=None) -> dict:
        try:
            info = self.openf1.info_sessao(chave)
            df = self.openf1.carregar_sessao(info["session_key"])
        except FalhaFonte:
            raise
        except Exception as exc:                                  # noqa: BLE001
            REGISTRO_GLOBAL.registrar("openf1", "falha", f"ao vivo: {exc}")
            raise FalhaFonte(f"OpenF1 inacessível agora ({exc}). Verifique a conexão "
                             "com a internet ou tente de novo em instantes.") from exc
        REGISTRO_GLOBAL.registrar("openf1", "sucesso", f"ao vivo: sessão {info['session_key']}")
        from .validacao import sanear
        df, corr = sanear(df, self.cfg)
        circ = info["circuito"]
        m = self.m
        if total_voltas is None and m and circ in m["circuitos"]:
            total_voltas = m["circuitos"][circ]["voltas"]
        out = {"sessao": info, "volta_atual": df["volta"].max(), "total_voltas": total_voltas,
               "correcoes": corr, "pilotos": []}
        if m and info["nome"] in ("Race", "Sprint"):
            dec = self._decidir_corrida(df, total_voltas=total_voltas, so_ultima=True)
            out["pilotos"] = dec
        else:
            out["aviso"] = ("Recomendações só para corridas e com modelo treinado; "
                            "mostrando apenas os stints.")
        out["corrida"] = self._descrever_corrida(df.assign(gp=info["pais"]))
        return limpar(out)


def _prob_sc(voltas: pd.DataFrame):
    por_volta = voltas.groupby(["corrida_id", "volta"])["neutralizada"].mean() > 0.5
    inicios = 0
    for _, s in por_volta.groupby(level=0):
        a = s.values.astype(int)
        inicios += int(((a[1:] == 1) & (a[:-1] == 0)).sum() + a[0])
    return inicios / len(por_volta) if len(por_volta) else None
