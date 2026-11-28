"""
Parâmetros do sistema.

Todos os valores numéricos ficam aqui para que o trabalho possa justificar cada
um deles (com fonte ou com estimativa a partir dos dados) e rodar análises de
sensibilidade sem mexer no código.

Os valores marcados como HIPÓTESE são suposições de partida e precisam ser
calibrados com os dados ou justificados com referência antes de entrarem no
texto final do trabalho.
"""
from dataclasses import dataclass, field


COMPOSTOS_SECOS = ("SOFT", "MEDIUM", "HARD")
COMPOSTOS_VALIDOS = COMPOSTOS_SECOS + ("INTERMEDIATE", "WET")


@dataclass
class Config:
    # ------------------------------------------------------------------ dados
    pasta_cache: str = "cache_dados"
    arquivo_compostos: str = ""             # tabela Pirelli (ano, rodada -> C1..C5)
    tentativas_por_fonte: int = 3          # retentativas com recuo exponencial
    espera_inicial_s: float = 1.0           # 1 s, 2 s, 4 s ...
    timeout_fonte_s: float = 120.0          # FastF1 pode travar ao baixar
    falhas_para_abrir_disjuntor: int = 3    # circuit breaker
    tempo_recuperacao_disjuntor_s: float = 300.0

    # ------------------------------------------- validação (teste de aceitação)
    tempo_volta_min_s: float = 55.0
    tempo_volta_max_s: float = 200.0
    temp_pista_min_c: float = 5.0           # pega leituras como 0,0 °C
    temp_pista_max_c: float = 70.0
    idade_pneu_max: int = 80
    fracao_min_tempos_validos: float = 0.70
    fracao_min_compostos_conhecidos: float = 0.80

    # --------------------------------------------------------------- desgaste
    # HIPÓTESE: efeito do combustível em segundos por volta de combustível
    # restante. O carro fica mais leve a cada volta; sem corrigir isso, a
    # degradação do pneu fica mascarada. Calibre ou justifique com fonte.
    efeito_combustivel_s_por_volta: float = 0.06
    janela_media_movel: int = 3
    fator_iqr: float = 1.5                  # remoção de outliers por IQR
    voltas_referencia_stint: int = 3        # ritmo de referência do pneu novo
    min_voltas_stint_valido: int = 6
    min_stints_modelo_circuito: int = 8     # abaixo disso usa o modelo global

    # ------------------------------------------------- definição de "falha"
    # HIPÓTESE: o pneu "falha" (falha de desempenho) quando a perda de ritmo
    # corrigida passa de delta_falha_s em relação ao início do stint.
    # Rode a análise de sensibilidade com 0,8 / 1,0 / 1,5 s no trabalho.
    delta_falha_s: float = 1.0
    multiplicador_max_pseudo_falha: float = 3.0   # limite da extrapolação

    # ---------------------------------------------------------- confiabilidade
    nivel_confianca: float = 0.95
    palavras_falha_pneu: tuple = ("puncture", "tyre", "tire", "wheel")

    # --------------------------------------------------------------- preditor
    horizonte_voltas: int = 5               # "parar nas próximas N voltas"
    fracao_corridas_teste: float = 0.20     # divisão temporal
    folds_validacao: int = 5
    semente: int = 42
    recall_minimo: float = 0.70              # 0 = limiar pelo melhor F1; ex.: 0.55 garante 55% de recall na validação

    # --------------------------------------------------------------- estratégia
    perda_box_padrao_s: float = 22.0        # usado só se não der para estimar
    perda_box_circuito: dict = field(default_factory=dict)   # circuito -> perda no box (s)
    stint_minimo: int = 5
    max_paradas: int = 3
    max_paradas_online: int = 2             # paradas restantes avaliadas em corrida
    confiabilidade_minima_stint: float = 0.10   # restrição R(n) >= R_min
    # HIPÓTESE: perda extra por volta rodada depois da falha de desempenho
    # (o "cliff" que o modelo quadrático não captura).
    penalidade_pos_falha_s: float = 1.0
    # HIPÓTESE: custo de uma falha catastrófica (furo): parada extra + volta lenta
    custo_falha_catastrofica_s: float = 40.0
    # Monte Carlo
    simulacoes_monte_carlo: int = 500
    prob_safety_car_por_volta: float = 0.02     # HIPÓTESE se não houver dados
    fator_perda_box_sob_sc: float = 0.5
    janela_antecipar_sc: int = 4

    # ------------------------------------------------- decisor (votação 2-de-3)
    confiabilidade_condicional_minima: float = 0.50
    # HIPÓTESE: idades máximas do modo seguro (último recurso, quando os três
    # votantes falham). Substitua pela vida B10 estimada de cada composto.
    vida_maxima_segura: dict = field(default_factory=lambda: {
        "SOFT": 18, "MEDIUM": 26, "HARD": 34})


CONFIG_PADRAO = Config()
