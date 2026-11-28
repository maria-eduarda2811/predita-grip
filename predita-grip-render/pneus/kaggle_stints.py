"""Fonte: Kaggle - F1 Stint Data with Aggression Scores (2018-2024), licença CC BY-NC 4.0."""
from pathlib import Path
import pandas as pd

NOME_ARQUIVO = "f1_pitstops_2018_2024.csv"
FONTE = "Kaggle: F1 Stint Data with Aggression Scores (akashrane2609), CC BY-NC 4.0"

COLUNAS = {
    "Season": "ano", "Round": "rodada", "Race Name": "gp", "Circuit": "circuito",
    "Driver": "piloto", "Abbreviation": "sigla", "Constructor": "equipe",
    "Stint": "stint", "Tire Compound": "composto", "Stint Length": "voltas_stint",
    "Pit_Lap": "volta_parada", "Laps": "voltas_corrida", "Position": "posicao_final",
    "Air_Temp_C": "temp_ar", "Track_Temp_C": "temp_pista",
    "Humidity_%": "umidade", "Wind_Speed_KMH": "vento_kmh",
}


def carregar(pasta_dados):
    caminho = Path(pasta_dados) / NOME_ARQUIVO
    df = pd.read_csv(caminho, encoding="utf-8")
    df = df[list(COLUNAS)].rename(columns=COLUNAS)

    # Composto: padroniza e marca como ausente o que não foi registrado
    df["composto"] = df["composto"].astype(str).str.strip().str.upper()
    df.loc[df["composto"].isin(["UNKNOWN", "NAN", ""]), "composto"] = pd.NA

    df = df.drop_duplicates(subset=["ano", "rodada", "sigla", "stint"])
    df = df[df["voltas_stint"] > 0]
    df = df.sort_values(["ano", "rodada", "sigla", "stint"])

    # Volta inicial e final de cada stint, somando as durações em ordem
    fim = df.groupby(["ano", "rodada", "sigla"])["voltas_stint"].cumsum()
    df["volta_fim"] = fim
    df["volta_inicio"] = fim - df["voltas_stint"] + 1

    # Escala do composto: em 2018 os nomes eram fixos (hypersoft, ultrasoft...);
    # de 2019 em diante SOFT/MEDIUM/HARD é relativo aos três compostos da corrida
    df["escala_composto"] = "relativa"
    df.loc[df["ano"] <= 2018, "escala_composto"] = "nome_fixo"

    # "voltas_corrida" conta voltas completadas; o stint inclui a volta do abandono
    df["voltas_alem_da_corrida"] = (df["volta_fim"] - df["voltas_corrida"]).clip(lower=0)
    df["stint_final_incompleto"] = df["voltas_alem_da_corrida"] == 1
    df["revisar"] = df["voltas_alem_da_corrida"] > 1

    df["fonte"] = FONTE
    return df.reset_index(drop=True)


def verificar(df):
    """Resumo de qualidade para mostrar no painel de fontes."""
    return {
        "linhas": len(df),
        "temporadas": sorted(df["ano"].unique().tolist()),
        "compostos": sorted(df["composto"].dropna().unique().tolist()),
        "stints_sem_composto": int(df["composto"].isna().sum()),
        "stints_final_incompleto": int(df["stint_final_incompleto"].sum()),
        "stints_para_revisar": int(df["revisar"].sum()),
    }


def diagnosticar(df):
    """Mostra os casos marcados para revisão."""
    cols = ["ano", "gp", "sigla", "stint", "composto", "voltas_stint",
            "volta_inicio", "volta_fim", "voltas_corrida"]
    print(df[df["revisar"]][cols].to_string(index=False))