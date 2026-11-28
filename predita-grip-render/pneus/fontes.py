"""
Aquisição de dados com redundância de fontes.

Cadeia padrão (ordem de preferência):
    Cache local  ->  FastF1  ->  OpenF1  ->  Base Kaggle (CSV local)

Cada fonte converte os dados para o mesmo esquema canônico (ver validacao.py).
Isso é redundância com diversidade de projeto: três implementações
independentes, com APIs e servidores diferentes, para o mesmo serviço
("me dê as voltas desta corrida"). Uma falha comum às três é improvável.

O GerenciadorFontes aplica, para cada fonte:
    disjuntor -> timeout -> retentativas -> saneamento -> teste de aceitação
e passa para a próxima fonte se qualquer etapa falhar.
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd

from .config import Config
from .tolerancia import (REGISTRO_GLOBAL, DadosRejeitados, DisjuntorCircuito,
                         FalhaFonte, FalhaPermanente, ForaDeCobertura, FalhaTotalFontes, RegistroEventos,
                         com_retentativas, executar_com_timeout)
from .validacao import garantir_esquema, sanear, teste_aceitacao

# Mesmo circuito, nomes diferentes em cada fonte. Padrão: nome usado pelo OpenF1.
ALIAS_CIRCUITOS = {
    "Miami Gardens": "Miami",
    "Yas Marina": "Yas Marina Circuit", "Sepang": "Kuala Lumpur",
    "Barcelona": "Catalunya", "Montmeló": "Catalunya",
    "Montréal": "Montreal",
    "Yas Island": "Yas Marina Circuit", "Abu Dhabi": "Yas Marina Circuit",
    "Budapest": "Hungaroring",
    "São Paulo": "Interlagos", "Sao Paulo": "Interlagos",
    "Monte-Carlo": "Monte Carlo", "Monaco": "Monte Carlo",
    "Spa": "Spa-Francorchamps", "Marina Bay": "Singapore",
    "Nürburg": "Nürburgring", "Al Daayen": "Lusail",
}


def normalizar_circuito(nome) -> str:
    nome = str(nome).strip()
    return ALIAS_CIRCUITOS.get(nome, nome)

def carregar_tabela_compostos(caminho) -> dict:
    """Tabela Pirelli: (ano, rodada) -> {'HARD': 'C2', 'MEDIUM': 'C3', 'SOFT': 'C4'}."""
    if not caminho or not os.path.exists(caminho):
        return {}
    t = pd.read_csv(caminho)
    return {(int(r.ano), int(r.rodada)): {"HARD": r.hard, "MEDIUM": r.medium, "SOFT": r.soft}
            for r in t.itertuples()}


def anexar_composto_c(df: pd.DataFrame, tabela: dict) -> pd.DataFrame:
    """Converte o rótulo relativo (SOFT/MEDIUM/HARD) no número do composto real."""
    m = tabela.get((int(df["ano"].iloc[0]), int(df["rodada"].iloc[0])))
    if not m:
        df["composto_c"] = np.nan
        return df
    df["composto_c"] = df["composto"].map(
        lambda c: float(str(m[c])[1:]) if c in m else np.nan)
    return df


def id_corrida(ano: int, rodada: int) -> str:
    return f"{int(ano)}-{int(rodada):02d}"


def _bandeira_fastf1(codigo) -> str:
    """TrackStatus do FastF1: 1 verde, 2 amarela, 4 SC, 5 vermelha, 6/7 VSC."""
    s = str(codigo) if codigo is not None else ""
    if "5" in s:
        return "VERMELHA"
    if "4" in s:
        return "SC"
    if "6" in s or "7" in s:
        return "VSC"
    return "VERDE"


# ===================================================================== base
class Fonte:
    nome = "base"

    def listar_corridas(self, ano: int) -> pd.DataFrame:
        raise NotImplementedError

    def carregar_corrida(self, ano: int, rodada: int) -> pd.DataFrame:
        raise NotImplementedError

    def falhas_catastroficas(self) -> pd.DataFrame | None:
        return None


# ==================================================================== cache
class FonteCache(Fonte):
    nome = "cache"

    def __init__(self, pasta: str):
        self.pasta = pasta
        os.makedirs(pasta, exist_ok=True)

    def _arq(self, ano, rodada):
        return os.path.join(self.pasta, f"voltas_{id_corrida(ano, rodada)}.csv.gz")

    def carregar_corrida(self, ano, rodada):
        arq = self._arq(ano, rodada)
        if not os.path.exists(arq):
            raise ForaDeCobertura("não está no cache")
        return pd.read_csv(arq)

    def salvar(self, ano, rodada, df):
        df.to_csv(self._arq(ano, rodada), index=False, compression="gzip")


# =================================================================== FastF1
class FonteFastF1(Fonte):
    nome = "fastf1"

    def __init__(self, pasta_cache: str = "cache_fastf1"):
        self.pasta_cache = pasta_cache

    def _ff1(self):
        try:
            import fastf1  # noqa: WPS433
        except ImportError as exc:
            raise FalhaPermanente("biblioteca fastf1 não instalada") from exc
        os.makedirs(self.pasta_cache, exist_ok=True)
        fastf1.Cache.enable_cache(self.pasta_cache)
        return fastf1

    def listar_corridas(self, ano):
        ff1 = self._ff1()
        cal = ff1.get_event_schedule(ano, include_testing=False)
        cal = cal[cal["RoundNumber"] > 0]
        cal = cal[pd.to_datetime(cal["EventDate"]) <= pd.Timestamp.now()]   # só corridas já disputadas
        return pd.DataFrame({"ano": ano, "rodada": cal["RoundNumber"].astype(int),
                             "circuito": cal["Location"].astype(str),
                             "gp": cal["EventName"].astype(str)})

    def carregar_corrida(self, ano, rodada):
        ff1 = self._ff1()
        ses = ff1.get_session(ano, rodada, "R")
        ses.load(laps=True, telemetry=False, weather=True, messages=False)
        v = ses.laps
        if v is None or len(v) == 0:
            raise FalhaPermanente("FastF1 devolveu sessão sem voltas")
        clima = ses.weather_data
        df = pd.DataFrame({
            "ano": ano, "rodada": rodada, "corrida_id": id_corrida(ano, rodada),
            "circuito": str(ses.event["Location"]), "gp": str(ses.event["EventName"]),
            "piloto": v["Driver"].astype(str).values,
            "volta": v["LapNumber"].astype(float).values,
            "tempo_volta_s": v["LapTime"].dt.total_seconds().values,
            "stint": v["Stint"].values,
            "composto": v["Compound"].astype(str).values,
            "idade_pneu": v["TyreLife"].values,
            "entrada_box": v["PitInTime"].notna().values,
            "saida_box": v["PitOutTime"].notna().values,
            "bandeira": [_bandeira_fastf1(s) for s in v["TrackStatus"]],
            "posicao": v["Position"].values,
            "temp_pista": float(clima["TrackTemp"].mean()) if len(clima) else np.nan,
            "temp_ar": float(clima["AirTemp"].mean()) if len(clima) else np.nan,
            "chuva": bool(clima["Rainfall"].any()) if len(clima) else False,
            "fonte": self.nome,
        })
        # a volta de saída da primeira parada já vem marcada; a volta 1
        # tem PitOutTime em alguns casos (largada do pit lane) -> mantém.
        df["total_voltas"] = df["volta"].max()
        return df


# =================================================================== OpenF1
class FonteOpenF1(Fonte):
    """API pública OpenF1 (https://openf1.org). Cobre 2023 em diante."""
    nome = "openf1"
    URL = "https://api.openf1.org/v1/"

    def __init__(self, timeout_s: float = 30.0):
        self.timeout_s = timeout_s
        self._sessoes_por_ano: dict = {}

    def _get(self, endpoint, **params):
        import urllib.error
        url = self.URL + endpoint + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:  # noqa: S310
                 return pd.DataFrame(json.loads(r.read().decode()))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:          # OpenF1 responde 404 quando não há resultados
                return pd.DataFrame()
            raise

    def _sessoes(self, ano):
        if ano not in self._sessoes_por_ano:
            s = self._get("sessions", year=ano, session_name="Race")
            if not s.empty:
                s = s.sort_values("date_start").reset_index(drop=True)
                s["rodada"] = np.arange(1, len(s) + 1)
            self._sessoes_por_ano[ano] = s
        s = self._sessoes_por_ano[ano]
        if s.empty:
            raise ForaDeCobertura(f"OpenF1 sem corridas em {ano}")
        return s

    def listar_corridas(self, ano):
        s = self._sessoes(ano)
        return pd.DataFrame({"ano": ano, "rodada": s["rodada"],
                             "circuito": s["circuit_short_name"].astype(str)})

    def carregar_corrida(self, ano, rodada):
        s = self._sessoes(ano)
        linha = s[s["rodada"] == rodada]
        if linha.empty:
            raise ForaDeCobertura(f"OpenF1 sem a rodada {rodada}")
        return self.carregar_sessao(int(linha["session_key"].iloc[0]), ano, rodada,
                                    str(linha["circuit_short_name"].iloc[0]))

    def info_sessao(self, chave="latest") -> dict:
        s = self._get("sessions", session_key=chave)
        if s.empty:
            raise ForaDeCobertura(f"OpenF1 sem a sessão {chave}")
        r = s.iloc[0]
        return {"session_key": int(r["session_key"]), "nome": str(r.get("session_name")),
                "circuito": str(r.get("circuit_short_name")), "pais": str(r.get("country_name")),
                "ano": int(r.get("year")), "inicio": str(r.get("date_start"))}

    def carregar_sessao(self, chave, ano=None, rodada=None, circuito=None) -> pd.DataFrame:
        """Carrega qualquer sessão pela session_key (inclusive 'latest', ao vivo)."""
        if ano is None or circuito is None:
            info = self.info_sessao(chave)
            chave, ano, circuito = info["session_key"], info["ano"], info["circuito"]
        voltas = self._get("laps", session_key=chave)
        stints = self._get("stints", session_key=chave)
        pits = self._get("pit", session_key=chave)
        clima = self._get("weather", session_key=chave)
        try:
            pil = self._get("drivers", session_key=chave)
            sigla = dict(zip(pil["driver_number"], pil["name_acronym"]))
        except Exception:                                  # noqa: BLE001
            sigla = {}
        if voltas.empty or stints.empty:
            raise FalhaPermanente("OpenF1 sem voltas ou stints")

        v = voltas[["driver_number", "lap_number", "lap_duration",
                    "is_pit_out_lap"]].copy()
        st = stints.dropna(subset=["lap_start", "lap_end"])
        linhas = []
        for _, r in st.iterrows():
            idade0 = r.get("tyre_age_at_start")
            idade0 = 0 if idade0 is None or pd.isna(idade0) else idade0
            for volta in range(int(r.lap_start), int(r.lap_end) + 1):
                linhas.append((r.driver_number, volta, r.stint_number, r.compound,
                               idade0 + volta - r.lap_start + 1))
        st = pd.DataFrame(linhas, columns=["driver_number", "lap_number",
                                           "stint", "composto", "idade_pneu"])
        v = v.merge(st, on=["driver_number", "lap_number"], how="left")
        entradas = set(zip(pits.get("driver_number", []), pits.get("lap_number", [])))
        rodada = rodada if rodada is not None else 0
        df = pd.DataFrame({
            "ano": ano, "rodada": rodada,
            "corrida_id": id_corrida(ano, rodada) if rodada else f"openf1-{chave}",
            "circuito": circuito,
            "piloto": [str(sigla.get(d, d)) for d in v["driver_number"]],
            "volta": v["lap_number"].astype(float),
            "tempo_volta_s": pd.to_numeric(v["lap_duration"], errors="coerce"),
            "stint": v["stint"], "composto": v["composto"], "idade_pneu": v["idade_pneu"],
            "entrada_box": [(d, l) in entradas for d, l in
                            zip(v["driver_number"], v["lap_number"])],
            "saida_box": v["is_pit_out_lap"].fillna(False).astype(bool),
            "bandeira": np.nan, "posicao": np.nan,
            "temp_pista": clima["track_temperature"].mean() if len(clima) else np.nan,
            "temp_ar": clima["air_temperature"].mean() if len(clima) else np.nan,
            "chuva": bool(clima["rainfall"].astype(float).gt(0).any()) if len(clima) else False,
            "fonte": self.nome,
        })
        df["total_voltas"] = df["volta"].max()
        return df


# ============================================================== Base Kaggle
def _coluna(df: pd.DataFrame, candidatos, obrigatoria=True, tabela=""):
    """Encontra a coluna pelo primeiro nome candidato que existir."""
    minus = {c.lower(): c for c in df.columns}
    for c in candidatos:
        if c.lower() in minus:
            return minus[c.lower()]
    if obrigatoria:
        raise FalhaPermanente(f"{tabela}: nenhuma das colunas {list(candidatos)} existe; "
                         f"colunas encontradas: {list(df.columns)}")
    return None


class FonteKaggleLocal(Fonte):
    """Base F1 do Kaggle (formato Ergast + tabelas de pneu/clima do FastF1).

    Arquivos usados: races, lap_times, pit_stops, tire_stints, weather,
    results, status (e drivers, se existir). Os nomes de coluna são
    procurados entre vários candidatos para tolerar versões diferentes da base.
    """
    nome = "kaggle"

    def __init__(self, pasta: str):
        self.pasta = pasta
        self._t: dict = {}

    def _ler(self, nome, obrigatoria=True):
        if nome not in self._t:
            arq = os.path.join(self.pasta, f"{nome}.csv")
            if not os.path.exists(arq):
                if obrigatoria:
                    raise FalhaPermanente(f"arquivo {arq} não encontrado")
                return None
            self._t[nome] = pd.read_csv(arq, na_values=["\\N", ""])
        return self._t[nome]

    def _corrida(self, ano, rodada):
        r = self._ler("races")
        sel = r[(r["year"] == ano) & (r["round"] == rodada)]
        if sel.empty:
            raise ForaDeCobertura(f"base local sem {ano} rodada {rodada}")
        return sel.iloc[0]

    def _nome_circuito(self, corrida) -> str:
        """Usa a cidade do circuito (circuits.csv), que é como FastF1 e
        OpenF1 identificam o local; sem a tabela, usa o nome do GP."""
        c = self._ler("circuits", obrigatoria=False)
        if c is not None and "location" in c.columns and "circuitId" in corrida:
            m = c.loc[c["circuitId"] == corrida["circuitId"], "location"]
            if len(m) and pd.notna(m.iloc[0]):
                return str(m.iloc[0])
        return str(corrida["name"])

    def listar_corridas(self, ano):
        r = self._ler("races")
        r = r[r["year"] == ano].sort_values("round")
        if r.empty:
            raise ForaDeCobertura(f"base local sem corridas em {ano}")
        return pd.DataFrame({"ano": ano, "rodada": r["round"].astype(int),
                             "circuito": [self._nome_circuito(x) for _, x in r.iterrows()],
                             "gp": r["name"].astype(str).values})

    def carregar_corrida(self, ano, rodada):
        corrida = self._corrida(ano, rodada)
        rid = corrida["raceId"]
        lt = self._ler("lap_times")
        v = lt[lt["raceId"] == rid].copy()
        if v.empty:
            raise ForaDeCobertura(f"base local sem voltas da corrida {rid}")
        v["tempo_volta_s"] = v["milliseconds"] / 1000.0

        # ---- stints -> composto e idade do pneu em cada volta
        ts = self._ler("tire_stints")
        ts = ts[ts["raceId"] == rid].copy()
        if ts.empty:
            raise ForaDeCobertura(f"base local sem stints da corrida {rid}")
        cd = _coluna(ts, ["driverId", "driver_id"], tabela="tire_stints")
        cs = _coluna(ts, ["stint", "stintNumber", "stint_number"], tabela="tire_stints")
        cc = _coluna(ts, ["compound", "tyreCompound", "composto"], tabela="tire_stints")
        ci = _coluna(ts, ["startLap", "lapStart", "start_lap", "firstLap", "lap_start"],
                     obrigatoria=False)
        cf_ = _coluna(ts, ["endLap", "lapEnd", "end_lap", "lastLap", "lap_end"],
                      obrigatoria=False)
        cn = _coluna(ts, ["lapsOnTire", "laps", "stintLength", "tyreLaps"],
                     obrigatoria=False)
        ca = _coluna(ts, ["tyreAgeAtStart", "tyre_age_at_start", "tyreLifeStart",
                          "startTyreLife"], obrigatoria=False)
        ts = ts.sort_values([cd, cs])
        if ci is None or cf_ is None:
            if cn is None:
                raise FalhaPermanente("tire_stints sem volta inicial/final nem duração")
            ts["_fim"] = ts.groupby(cd)[cn].cumsum()
            ts["_ini"] = ts["_fim"] - ts[cn] + 1
            ci, cf_ = "_ini", "_fim"
        linhas = []
        for _, r in ts.iterrows():
            if pd.isna(r[ci]) or pd.isna(r[cf_]):
                continue
            idade0 = 0 if ca is None or pd.isna(r[ca]) else r[ca]
            for volta in range(int(r[ci]), int(r[cf_]) + 1):
                linhas.append((r[cd], volta, r[cs], r[cc], idade0 + volta - r[ci] + 1))
        st = pd.DataFrame(linhas, columns=["driverId", "lap", "stint",
                                           "composto", "idade_pneu"])
        v = v.merge(st, on=["driverId", "lap"], how="left")

        # ---- paradas
        ps = self._ler("pit_stops")
        ps = ps[ps["raceId"] == rid]
        entradas = set(zip(ps["driverId"], ps["lap"]))
        saidas = set(zip(ps["driverId"], ps["lap"] + 1))

        # ---- clima (cada coluna de temperatura é saneada antes da média)
        temp_pista = temp_ar = np.nan
        chuva = False
        w = self._ler("weather", obrigatoria=False)
        if w is not None:
            w = w[w["raceId"] == rid]
            if len(w):
                cols_p = [c for c in w.columns if "track" in c.lower() and "temp" in c.lower()]
                cols_a = [c for c in w.columns if "air" in c.lower() and "temp" in c.lower()]
                if cols_p:
                    vals = w[cols_p].apply(pd.to_numeric, errors="coerce")
                    vals = vals.where((vals >= 5) & (vals <= 70))
                    if vals.isna().sum().sum() > w[cols_p].isna().sum().sum():
                        REGISTRO_GLOBAL.registrar(self.nome, "degradacao",
                                                  f"{id_corrida(ano, rodada)}: leitura de "
                                                  "temperatura da pista descartada")
                    temp_pista = float(np.nanmean(vals.values)) if vals.notna().any().any() else np.nan
                if cols_a:
                    temp_ar = float(pd.to_numeric(w[cols_a[0]], errors="coerce").mean())
                cr = _coluna(w, ["rainfall", "rain", "chuva"], obrigatoria=False)
                if cr:
                    chuva = bool(w[cr].astype(str).str.lower().isin(["true", "1", "1.0"]).any())

        # ---- piloto legível
        drv = self._ler("drivers", obrigatoria=False)
        nome_piloto = {}
        if drv is not None and "code" in drv.columns:
            nome_piloto = dict(zip(drv["driverId"], drv["code"].fillna(drv["driverId"].astype(str))))

        df = pd.DataFrame({
            "ano": ano, "rodada": rodada, "corrida_id": id_corrida(ano, rodada),
            "circuito": self._nome_circuito(corrida), "gp": str(corrida["name"]),
            "piloto": [str(nome_piloto.get(d, d)) for d in v["driverId"]],
            "volta": v["lap"].astype(float),
            "tempo_volta_s": v["tempo_volta_s"],
            "stint": v["stint"], "composto": v["composto"], "idade_pneu": v["idade_pneu"],
            "entrada_box": [(d, l) in entradas for d, l in zip(v["driverId"], v["lap"])],
            "saida_box": [(d, l) in saidas for d, l in zip(v["driverId"], v["lap"])],
            "bandeira": np.nan,
            "posicao": v["position"] if "position" in v else np.nan,
            "temp_pista": temp_pista, "temp_ar": temp_ar, "chuva": chuva,
            "fonte": self.nome,
        })
        res = self._ler("results", obrigatoria=False)
        if res is not None and "laps" in res.columns:
            df["total_voltas"] = res.loc[res["raceId"] == rid, "laps"].max()
        else:
            df["total_voltas"] = df["volta"].max()
        return df

    def falhas_catastroficas(self) -> pd.DataFrame | None:
        """Abandonos por furo/pneu/roda (falhas reais, não de desempenho)."""
        res = self._ler("results", obrigatoria=False)
        stt = self._ler("status", obrigatoria=False)
        races = self._ler("races", obrigatoria=False)
        if res is None or stt is None or races is None:
            return None
        x = res.merge(stt, on="statusId").merge(races[["raceId", "year", "round"]], on="raceId")
        x["status_l"] = x["status"].str.lower()
        x["falha_pneu"] = x["status_l"].str.contains(
            "|".join(("puncture", "tyre", "tire", "wheel")), na=False)
        x["corrida_id"] = [id_corrida(a, r) for a, r in zip(x["year"], x["round"])]
        return x[["corrida_id", "year", "driverId", "laps", "status", "falha_pneu"]]


# ============================================================== gerenciador
class GerenciadorFontes:
    def __init__(self, fontes: list, cfg: Config, usar_cache: bool = True,
                 registro: RegistroEventos | None = None):
        self.cfg = cfg
        self.fontes = fontes
        self.cache = FonteCache(cfg.pasta_cache) if usar_cache else None
        self.registro = registro or REGISTRO_GLOBAL
        self.disjuntores = {f.nome: DisjuntorCircuito(
            f.nome, cfg.falhas_para_abrir_disjuntor, cfg.tempo_recuperacao_disjuntor_s)
            for f in fontes}
        self.cobertura: list = []      # corrida -> fonte que atendeu
        self._calendarios: dict = {}   # ano -> calendário oficial (para conferir rodadas)
        self.compostos = carregar_tabela_compostos(cfg.arquivo_compostos)

    def _chamar(self, fonte: Fonte, metodo: str, *args):
        disj = self.disjuntores[fonte.nome]
        if not disj.permite():
            raise FalhaPermanente(f"disjuntor ABERTO para {fonte.nome}")
        protegida = com_retentativas(self.cfg.tentativas_por_fonte,
                                     self.cfg.espera_inicial_s)(
            lambda: executar_com_timeout(getattr(fonte, metodo),
                                         self.cfg.timeout_fonte_s, *args))
        try:
            out = protegida()
        except ForaDeCobertura:
            raise                      # fonte saudável, só sem o dado
        except FalhaFonte:
            disj.falha()
            raise
        disj.sucesso()
        return out

    def listar_corridas(self, ano: int) -> pd.DataFrame:
        for f in self.fontes:
            try:
                out = self._chamar(f, "listar_corridas", ano)
                self._calendarios[ano] = out
                self.registro.registrar(f.nome, "sucesso", f"calendário {ano}")
                return out
            except ForaDeCobertura as exc:
                self.registro.registrar(f.nome, "fora_cobertura", f"calendário {ano}: {exc}")
            except (FalhaFonte, NotImplementedError) as exc:
                self.registro.registrar(f.nome, "falha", f"calendário {ano}: {exc}")
        raise FalhaTotalFontes(f"nenhuma fonte entregou o calendário de {ano}")

    def _conferir_calendario(self, ano, rodada, df):
        """Teste de aceitação cruzado: o circuito entregue tem de bater com o do
        calendário oficial para esta rodada (evita corrida certa com número errado)."""
        cal = self._calendarios.get(int(ano))
        if cal is None:
            return
        linha = cal[cal["rodada"] == int(rodada)]
        if linha.empty:
            return
        esperado = normalizar_circuito(linha["circuito"].iloc[0])
        obtido = normalizar_circuito(df["circuito"].iloc[0])
        if esperado != obtido:
            raise DadosRejeitados(f"circuito {obtido} não bate com o calendário ({esperado})")

    def carregar_corrida(self, ano: int, rodada: int) -> pd.DataFrame:
        cid = id_corrida(ano, rodada)
        if self.cache is not None:
            try:
                df = self.cache.carregar_corrida(ano, rodada)
                df["circuito"] = df["circuito"].map(normalizar_circuito)
                self._conferir_calendario(ano, rodada, df)
                df = anexar_composto_c(df, self.compostos)
                res = teste_aceitacao(df, self.cfg)
                if res.aceito:
                    self.cobertura.append((cid, "cache:" + str(df["fonte"].iloc[0])))
                    return df
            except DadosRejeitados as exc:
                self.registro.registrar("cache", "degradacao", f"{cid}: descartado do cache: {exc}")
            except FalhaFonte:
                pass
        for f in self.fontes:
            try:
                bruto = self._chamar(f, "carregar_corrida", ano, rodada)
                df, corr = sanear(bruto, self.cfg)
                df["circuito"] = df["circuito"].map(normalizar_circuito)
                self._conferir_calendario(ano, rodada, df)
                df = anexar_composto_c(df, self.compostos)
                res = teste_aceitacao(df, self.cfg, corr)
                if not res.aceito:
                    raise DadosRejeitados(res.resumo())
                self.registro.registrar(f.nome, "sucesso", f"{cid}: {res.resumo()}")
                if self.cache is not None:
                    self.cache.salvar(ano, rodada, df)
                self.cobertura.append((cid, f.nome))
                return df
            except DadosRejeitados as exc:
                self.registro.registrar(f.nome, "rejeicao", f"{cid}: {exc}")
            except ForaDeCobertura as exc:
                self.registro.registrar(f.nome, "fora_cobertura", f"{cid}: {exc}")
            except (FalhaFonte, NotImplementedError) as exc:
                self.registro.registrar(f.nome, "falha", f"{cid}: {exc}")
        self.registro.registrar("gerenciador", "degradacao",
                                f"{cid}: todas as fontes falharam, corrida ignorada")
        raise FalhaTotalFontes(cid)

    def carregar_temporadas(self, anos, rodadas=None) -> pd.DataFrame:
        """Carrega tudo o que for possível; corridas sem fonte ficam de fora,
        e a cobertura obtida é registrada (o sistema segue com dados parciais)."""
        partes = []
        for ano in anos:
            try:
                cal = self.listar_corridas(ano)
            except FalhaTotalFontes:
                continue
            for rod in cal["rodada"]:
                if rodadas and rod not in rodadas:
                    continue
                try:
                    partes.append(self.carregar_corrida(ano, int(rod)))
                except FalhaTotalFontes:
                    continue
        if not partes:
            raise FalhaTotalFontes("nenhuma corrida carregada")
        return garantir_esquema(pd.concat(partes, ignore_index=True))

    def falhas_catastroficas(self) -> pd.DataFrame | None:
        for f in self.fontes:
            out = f.falhas_catastroficas()
            if out is not None:
                return out
        return None

    # ======================================================= Kaggle Stints (CSV)
class FonteKaggleStints(FonteKaggleLocal):
    """Combina os tempos de volta da base Kaggle (Ergast) com os stints do CSV
    'F1 Stint Data with Aggression Scores' (Kaggle, CC BY-NC 4.0).

    Fonte de reserva para corridas em que a base Kaggle não tem dados de pneu.
    Cobre 2019 a 2024: em 2018 os compostos usavam outra escala de nomes.
    O CSV não informa a idade do pneu na largada; assume pneu novo.
    """
    nome = "kaggle_stints"
    ANO_INICIAL = 2019

    def _ler(self, nome, obrigatoria=True):
        if nome == "tire_stints":
            if "tire_stints" not in self._t:
                self._t["tire_stints"] = self._stints_do_csv()
            return self._t["tire_stints"]
        return super()._ler(nome, obrigatoria)

    def _stints_do_csv(self) -> pd.DataFrame:
        from .kaggle_stints import carregar as carregar_stints
        try:
            st = carregar_stints(self.pasta)
        except FileNotFoundError as exc:
            raise FalhaPermanente(f"CSV de stints não encontrado em {self.pasta}") from exc

        st = st[(st["ano"] >= self.ANO_INICIAL) & (~st["revisar"])]

        # liga ano/rodada -> raceId e sigla do piloto -> driverId da base Kaggle
        races = super()._ler("races")[["raceId", "year", "round"]]
        st = st.merge(races, left_on=["ano", "rodada"], right_on=["year", "round"])
        pilotos = (super()._ler("results")[["raceId", "driverId"]]
                   .merge(super()._ler("drivers")[["driverId", "code"]], on="driverId"))
        st = st.merge(pilotos, left_on=["raceId", "sigla"], right_on=["raceId", "code"])

        # a volta do abandono não existe em lap_times, então some sozinha no merge
        return pd.DataFrame({"raceId": st["raceId"], "driverId": st["driverId"],
                             "stint": st["stint"], "compound": st["composto"],
                             "startLap": st["volta_inicio"], "endLap": st["volta_fim"]})
