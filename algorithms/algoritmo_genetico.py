# =============================================================================
# algorithms/algoritmo_genetico.py
# Fase 2 — Metaheurística de Melhoria: Algoritmo Genético (GA)
#
# Recebe as rotas iniciais do Clarke-Wright e as otimiza por evolução,
# aplicando crossover Order-OX, mutação 2-opt/swap e seleção por torneio.
# =============================================================================

from __future__ import annotations
import random
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Tuple, cast

import numpy as np

from algorithms.custo import calcular_custo
from algorithms.two_opt import (
    mutacao_2opt_aleatorio, mutacao_swap, mutacao_reinsercao
)
from constraints.verificador import Verificador
from config.settings import (
    GA_TAMANHO_POPULACAO, GA_NUMERO_GERACOES,
    GA_PROB_CROSSOVER,    GA_PROB_MUTACAO,
    GA_TAMANHO_TORNEIO,   GA_ELITE_FRAC,
    GA_JANELA_CONVERGENCIA,
)
from server.utils.datetime_utils import utc_now

log = logging.getLogger(__name__)

# Tipo: cromossomo = lista de índices de pedidos (1-based)
Cromossomo = List[int]


@dataclass(frozen=True)
class ResultadoOtimizacao:
    """Melhor sequência encontrada para uma rota e gerações executadas."""
    sequencia: Cromossomo
    geracoes:  int


# =============================================================================
# OPERADORES GENÉTICOS
# =============================================================================

def order_crossover(pai1: Cromossomo, pai2: Cromossomo) -> Tuple[Cromossomo, Cromossomo]:
    """
    Order Crossover (OX): preserva a ordem relativa dos genes do pai.

    1. Copia um segmento aleatório de pai1 para filho1
    2. Preenche o restante com os genes de pai2 na ordem em que aparecem
    (pulando os que já estão no segmento copiado)

    Garante que cada pedido apareça exatamente uma vez no cromossomo.
    """
    n = len(pai1)
    if n < 2:
        return list(pai1), list(pai2)

    a, b = sorted(random.sample(range(n), 2))

    def _ox(p1: Cromossomo, p2: Cromossomo) -> Cromossomo:
        filho: List[Optional[int]] = [None] * n
        # Copia segmento de p1
        filho[a:b + 1] = p1[a:b + 1]
        segmento = set(p1[a:b + 1])
        # Preenche com p2 preservando ordem
        pos = (b + 1) % n
        for gene in p2[b + 1:] + p2[:b + 1]:
            if gene not in segmento:
                filho[pos] = gene
                pos = (pos + 1) % n
        return cast(Cromossomo, filho)

    return _ox(pai1, pai2), _ox(pai2, pai1)


def selecao_torneio(
    populacao: List[Cromossomo],
    fitness:   List[float],
    k:         int = GA_TAMANHO_TORNEIO
) -> Cromossomo:
    """
    Seleciona um indivíduo por torneio: escolhe k candidatos aleatórios
    e retorna aquele com maior fitness.
    """
    candidatos = random.sample(range(len(populacao)), min(k, len(populacao)))
    vencedor   = max(candidatos, key=lambda idx: fitness[idx])
    return list(populacao[vencedor])


# =============================================================================
# ALGORITMO GENÉTICO PRINCIPAL
# =============================================================================

class AlgoritmoGenetico:
    """
    Algoritmo Genético para otimização de uma única rota.

    Opera sobre um cromossomo que representa a permutação dos pedidos
    de uma rota (sem o depósito). O GA busca a permutação de menor custo
    que satisfaça todas as restrições do drone.

    Uso
    ---
    ga = AlgoritmoGenetico(sequencia_inicial, verificador, pedidos_mapa, matriz)
    melhor_seq, historico = ga.otimizar()
    """

    def __init__(
        self,
        sequencia_inicial: Cromossomo,
        verificador:       Verificador,
        pedidos_mapa:      Dict,
        matriz:            np.ndarray,
        vento_ms: float = 0.0,
        agora: Optional[datetime] = None,
    ):
        self.seq_inicial   = list(sequencia_inicial)
        self.verificador   = verificador
        self.pedidos_mapa  = pedidos_mapa
        self.matriz        = matriz
        self.vento_ms      = vento_ms
        self.n             = len(sequencia_inicial)
        # Instante fixo: a aptidão não pode mudar enquanto o GA executa, senão o
        # elitismo compara indivíduos avaliados em momentos diferentes.
        self.agora         = agora or utc_now()
        self._aptidoes: Dict[Tuple[int, ...], float] = {}

        # Histórico para análise de convergência
        self.historico_fitness: List[float] = []

    # ------------------------------------------------------------------
    def otimizar(
        self,
        geracoes:        int   = GA_NUMERO_GERACOES,
        tam_populacao:   int   = GA_TAMANHO_POPULACAO,
        prob_crossover:  float = GA_PROB_CROSSOVER,
        prob_mutacao:    float = GA_PROB_MUTACAO,
    ) -> Tuple[Cromossomo, List[float]]:
        """
        Executa o loop principal do Algoritmo Genético.

        Retorna
        -------
        (melhor_cromossomo, historico_fitness)
        """
        if self.n == 0:
            return [], []
        if self.n == 1:
            return list(self.seq_inicial), [self._fitness(self.seq_inicial)]

        # ------------------------------------------------------------------
        # INICIALIZAÇÃO DA POPULAÇÃO
        # ------------------------------------------------------------------
        populacao = self._inicializar_populacao(tam_populacao)
        fitness   = [self._fitness(ind) for ind in populacao]
        elite_n   = max(1, int(tam_populacao * GA_ELITE_FRAC))

        melhor_fitness    = max(fitness)
        sem_melhora       = 0
        self.historico_fitness = [melhor_fitness]

        log.info(f"GA iniciado: {self.n} pedidos | {geracoes} gerações | pop={tam_populacao}")

        # ------------------------------------------------------------------
        # LOOP EVOLUTIVO
        # ------------------------------------------------------------------
        for geracao in range(geracoes):
            nova_pop: List[Cromossomo] = []

            # Elitismo: copia os melhores diretamente
            indices_ordenados = sorted(
                range(len(fitness)),
                key=lambda pos: fitness[pos],   # 'pos' evita shadowing do 'i' do for abaixo
                reverse=True
            )
            for elite_idx in indices_ordenados[:elite_n]:
                nova_pop.append(list(populacao[elite_idx]))

            # Gera o restante da população por seleção + crossover + mutação
            while len(nova_pop) < tam_populacao:
                pai1 = selecao_torneio(populacao, fitness)
                pai2 = selecao_torneio(populacao, fitness)

                if random.random() < prob_crossover:
                    f1, f2 = order_crossover(pai1, pai2)
                else:
                    f1, f2 = pai1, pai2

                f1 = self._aplicar_mutacao(f1, prob_mutacao)
                f2 = self._aplicar_mutacao(f2, prob_mutacao)

                nova_pop.extend([f1, f2])

            populacao = nova_pop[:tam_populacao]
            fitness   = [self._fitness(ind) for ind in populacao]

            # Rastreia convergência
            melhor_atual = max(fitness)
            self.historico_fitness.append(melhor_atual)

            if melhor_atual > melhor_fitness + 1e-9:
                melhor_fitness = melhor_atual
                sem_melhora    = 0
                log.debug(f"  Geração {geracao}: novo melhor fitness={melhor_fitness:.6f}")
            else:
                sem_melhora += 1

            # Parada antecipada por convergência
            if sem_melhora >= GA_JANELA_CONVERGENCIA:
                log.info(f"GA convergiu na geração {geracao} (sem melhora por {sem_melhora} gerações)")
                break

        # Retorna o melhor indivíduo encontrado
        idx_melhor = max(
            range(len(fitness)),
            key=lambda pos: fitness[pos]   # 'pos' evita shadowing
        )
        melhor = populacao[idx_melhor]

        log.info(
            f"GA concluído: {self.geracoes_executadas} gerações | "
            f"fitness final={fitness[idx_melhor]:.6f}"
        )
        return melhor, self.historico_fitness

    # ------------------------------------------------------------------
    def _fitness(self, cromossomo: Cromossomo) -> float:
        """
        Função de aptidão: inversamente proporcional ao custo.
        Penalidades são somadas ao custo quando restrições são violadas.
        """
        chave = tuple(cromossomo)
        aptidao = self._aptidoes.get(chave)
        if aptidao is None:
            verificacao = self.verificador.verificar(cromossomo, self.vento_ms, self.agora)
            custo = calcular_custo(
                cromossomo, self.matriz, self.pedidos_mapa,
                carga_kg=verificacao.carga_total_kg, vento_ms=self.vento_ms,
                drone=self.verificador.drone, agora=self.agora,
            )
            aptidao = 1.0 / (custo + verificacao.penalidade_total + 1e-9)
            self._aptidoes[chave] = aptidao
        return aptidao

    @property
    def geracoes_executadas(self) -> int:
        """Gerações evoluídas (o histórico inclui também a população inicial)."""
        return max(0, len(self.historico_fitness) - 1)

    def _inicializar_populacao(self, tam: int) -> List[Cromossomo]:
        """
        Gera a população inicial com:
        - 1 indivíduo exatamente igual à solução do Clarke-Wright
        - Restante como permutações aleatórias
        """
        populacao = [list(self.seq_inicial)]
        for _ in range(tam - 1):
            ind = list(self.seq_inicial)
            random.shuffle(ind)
            populacao.append(ind)
        return populacao

    def _aplicar_mutacao(self, cromossomo: Cromossomo, prob: float) -> Cromossomo:
        """
        Aplica uma mutação aleatória ao cromossomo com probabilidade prob.
        Escolhe entre 2-opt, swap e reinserção com igual probabilidade.
        """
        if random.random() >= prob:
            return cromossomo

        operador = random.choice([
            lambda s: mutacao_2opt_aleatorio(s, self.matriz),
            mutacao_swap,
            mutacao_reinsercao,
        ])
        return operador(cromossomo)


# =============================================================================
# ORQUESTRADOR: Otimiza múltiplas rotas independentemente
# =============================================================================

def otimizar_rotas(
    sequencias:    List[Cromossomo],
    verificador:   Verificador,
    pedidos_mapa:  Dict,
    matriz:        np.ndarray,
    vento_ms:      float = 0.0,
    geracoes:      int   = GA_NUMERO_GERACOES,
    agora:         Optional[datetime] = None,
) -> List[ResultadoOtimizacao]:
    """
    Aplica o Algoritmo Genético a cada rota independentemente.

    Rotas com um único pedido já são ótimas e voltam com zero gerações. Pelo
    elitismo, nenhuma rota devolvida é pior que a recebida do Clarke-Wright.
    """
    resultados: List[ResultadoOtimizacao] = []

    for idx_rota, seq in enumerate(sequencias):
        if len(seq) <= 1:
            resultados.append(ResultadoOtimizacao(list(seq), 0))
            continue

        log.info(f"Otimizando rota {idx_rota + 1}/{len(sequencias)} ({len(seq)} pedidos)...")
        ga = AlgoritmoGenetico(seq, verificador, pedidos_mapa, matriz, vento_ms, agora)
        melhor, _ = ga.otimizar(geracoes=geracoes)
        resultados.append(ResultadoOtimizacao(melhor, ga.geracoes_executadas))

    return resultados
