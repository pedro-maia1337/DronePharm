# =============================================================================
# algorithms/two_opt.py
# Operadores de vizinhança intra-rota: 2-opt, troca e reinserção
#
# O 2-opt remove dois arcos da rota e inverte o trecho entre eles:
#   Δ = [d(a,c) + d(b,d)] − [d(a,b) + d(c,d)]
# A rota é sempre depósito → pedidos → depósito, portanto os arcos que saem do
# depósito e que voltam a ele também entram na busca.
# =============================================================================

from __future__ import annotations

import random
from typing import List, Optional

import numpy as np

# Limite de passagens: O(max_iter × n²). Rotas típicas (n ≤ 20) convergem em 2–4.
_2OPT_MAX_ITER_DEFAULT = 20
_EPS = 1e-9


def _no(seq: List[int], pos: int) -> int:
    """Índice na matriz do ponto em `pos`; fora da sequência é o depósito (0)."""
    return seq[pos] if 0 <= pos < len(seq) else 0


def ganho_2opt(seq: List[int], i: int, j: int, matriz: np.ndarray) -> float:
    """
    Redução de distância (km) ao inverter o trecho seq[i+1..j].

    `i = -1` representa o arco que sai do depósito.
    """
    a, b = _no(seq, i), _no(seq, i + 1)
    c, d = _no(seq, j), _no(seq, j + 1)
    return float(matriz[a][b] + matriz[c][d] - matriz[a][c] - matriz[b][d])


def aplicar_2opt(
    sequencia: List[int],
    matriz: np.ndarray,
    max_iter: Optional[int] = _2OPT_MAX_ITER_DEFAULT,
) -> List[int]:
    """
    Busca local 2-opt completa: aplica inversões enquanto houver melhoria.

    Nunca devolve uma rota mais longa que a de entrada. `max_iter=None` remove o
    limite de passagens.
    """
    seq = list(sequencia)
    iteracoes = 0
    melhorou = len(seq) >= 3

    while melhorou and (max_iter is None or iteracoes < max_iter):
        melhorou = False
        iteracoes += 1
        for i in range(-1, len(seq) - 2):
            for j in range(i + 2, len(seq)):
                if ganho_2opt(seq, i, j, matriz) > _EPS:
                    seq[i + 1: j + 1] = seq[i + 1: j + 1][::-1]
                    melhorou = True

    return seq


# =============================================================================
# OPERADORES DE MUTAÇÃO DO ALGORITMO GENÉTICO
# =============================================================================

def mutacao_2opt_aleatorio(sequencia: List[int], matriz: np.ndarray) -> List[int]:
    """Sorteia uma inversão 2-opt e a aplica somente se ela encurtar a rota."""
    seq = list(sequencia)
    n = len(seq)
    if n < 3:
        return seq

    i = random.randint(-1, n - 3)
    j = random.randint(i + 2, n - 1)
    if ganho_2opt(seq, i, j, matriz) > _EPS:
        seq[i + 1: j + 1] = seq[i + 1: j + 1][::-1]
    return seq


def mutacao_swap(sequencia: List[int]) -> List[int]:
    """Troca dois pedidos de posição."""
    seq = list(sequencia)
    if len(seq) < 2:
        return seq
    i, j = random.sample(range(len(seq)), 2)
    seq[i], seq[j] = seq[j], seq[i]
    return seq


def mutacao_reinsercao(sequencia: List[int]) -> List[int]:
    """Retira um pedido e o reinsere em outra posição."""
    seq = list(sequencia)
    if len(seq) < 3:
        return seq
    elemento = seq.pop(random.randrange(len(seq)))
    seq.insert(random.randint(0, len(seq)), elemento)
    return seq
