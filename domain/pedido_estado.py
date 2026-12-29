# =============================================================================
# domain/pedido_estado.py
# Máquina de estados dos pedidos — Fase A (transições centralizadas)
# =============================================================================
from __future__ import annotations

from enum import Enum
from typing import Dict, FrozenSet, Optional, Tuple

# Status canônicos (string no banco — coluna VARCHAR)
class StatusPedido:
    PENDENTE = "pendente"
    CALCULADO = "calculado"
    DESPACHADO = "despachado"
    EM_VOO = "em_voo"
    ENTREGUE = "entregue"
    CANCELADO = "cancelado"
    FALHA = "falha"


TODOS_STATUS: FrozenSet[str] = frozenset(
    {
        StatusPedido.PENDENTE,
        StatusPedido.CALCULADO,
        StatusPedido.DESPACHADO,
        StatusPedido.EM_VOO,
        StatusPedido.ENTREGUE,
        StatusPedido.CANCELADO,
        StatusPedido.FALHA,
    }
)

STATUS_TERMINAIS: FrozenSet[str] = frozenset(
    {StatusPedido.ENTREGUE, StatusPedido.CANCELADO, StatusPedido.FALHA}
)

# Pedidos que ainda aparecem como “em andamento” no mapa / operações
STATUS_ATIVOS_MAPA: Tuple[str, ...] = (
    StatusPedido.PENDENTE,
    StatusPedido.CALCULADO,
    StatusPedido.DESPACHADO,
    StatusPedido.EM_VOO,
)


class OperacaoTransicaoPedido(str, Enum):
    """Quem dispara a mudança de estado (usado na validação central)."""

    ROTAS_CALCULAR = "rotas_calcular"      # pendente → calculado (lote)
    ROTAS_DESPACHAR = "rotas_despachar"    # calculado → despachado (início de rota)
    ROTAS_CONCLUIR = "rotas_concluir"      # calculado|despachado|em_voo → entregue
    ROTAS_ABORTAR = "rotas_abortar"        # calculado|despachado|em_voo → pendente
    API_CANCELAR = "api_cancelar"          # pendente|calculado → cancelado
    API_ENTREGAR = "api_entregar"          # em_voo → entregue
    TELEM_DESPACHO = "telem_despacho"      # calculado → despachado (missão ativa / telemetria)
    TELEM_EM_VOO = "telem_em_voo"          # despachado → em_voo (movimento confirmado)


class TransicaoPedidoInvalidaError(ValueError):
    """Transição de status não permitida pela máquina de estados."""

    def __init__(self, origem: str, destino: str, operacao: str, mensagem: Optional[str] = None):
        self.origem = origem
        self.destino = destino
        self.operacao = operacao
        detail = mensagem or (
            f"Transição de status inválida: '{origem}' → '{destino}' "
            f"(operação={operacao})."
        )
        super().__init__(detail)


_EM_ROTA = frozenset({StatusPedido.CALCULADO, StatusPedido.DESPACHADO, StatusPedido.EM_VOO})

# operação → (estados de origem aceitos, estado de destino)
_TRANSICOES: Dict[OperacaoTransicaoPedido, Tuple[FrozenSet[str], str]] = {
    OperacaoTransicaoPedido.ROTAS_CALCULAR:  (frozenset({StatusPedido.PENDENTE}), StatusPedido.CALCULADO),
    OperacaoTransicaoPedido.ROTAS_DESPACHAR: (frozenset({StatusPedido.CALCULADO}), StatusPedido.DESPACHADO),
    OperacaoTransicaoPedido.TELEM_DESPACHO:  (frozenset({StatusPedido.CALCULADO}), StatusPedido.DESPACHADO),
    OperacaoTransicaoPedido.TELEM_EM_VOO:    (frozenset({StatusPedido.DESPACHADO}), StatusPedido.EM_VOO),
    OperacaoTransicaoPedido.ROTAS_CONCLUIR:  (_EM_ROTA, StatusPedido.ENTREGUE),
    OperacaoTransicaoPedido.ROTAS_ABORTAR:   (_EM_ROTA, StatusPedido.PENDENTE),
    OperacaoTransicaoPedido.API_ENTREGAR:    (frozenset({StatusPedido.EM_VOO}), StatusPedido.ENTREGUE),
    OperacaoTransicaoPedido.API_CANCELAR:    (
        frozenset({StatusPedido.PENDENTE, StatusPedido.CALCULADO}), StatusPedido.CANCELADO,
    ),
}


def validar_transicao_pedido(
    origem: str,
    destino: str,
    operacao: OperacaoTransicaoPedido,
) -> None:
    """
    Garante que apenas transições válidas sejam persistidas.
    Levanta TransicaoPedidoInvalidaError com mensagem adequada para HTTP 409.
    """
    if origem == destino:
        raise TransicaoPedidoInvalidaError(
            origem, destino, operacao.value, "O novo status é igual ao atual."
        )
    origens, destino_esperado = _TRANSICOES[operacao]
    if origem not in origens or destino != destino_esperado:
        raise TransicaoPedidoInvalidaError(origem, destino, operacao.value)
