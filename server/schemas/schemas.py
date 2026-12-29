# =============================================================================
# server/schemas/schemas.py
# Schemas Pydantic para validação de entrada/saída da API
# =============================================================================

from __future__ import annotations
from datetime import datetime
from typing import Annotated, List, Optional
from enum import Enum, IntEnum

from pydantic import AfterValidator, BaseModel, Field, field_validator, computed_field

from config.settings import (
    DRONE_AUTONOMIA_MAX_KM, DRONE_CAPACIDADE_MAX_KG, DRONE_VELOCIDADE_MS,
)
from server.utils.datetime_utils import ensure_datetime_utc, parse_datetime_utc

# Toda data sai da API com fuso explícito. Sem ele, o navegador interpreta o
# horário UTC do banco como local e exibe a hora errada.
DataHoraUTC = Annotated[datetime, AfterValidator(ensure_datetime_utc)]


# =============================================================================
# ENUMS
# =============================================================================

class PrioridadeEnum(IntEnum):
    URGENTE   = 1
    NORMAL    = 2
    REABASTEC = 3


class StatusDroneEnum(str, Enum):
    AGUARDANDO = "aguardando"
    EM_VOO = "em_voo"
    RETORNANDO = "retornando"
    CARREGANDO = "carregando"
    MANUTENCAO = "manutencao"
    EMERGENCIA = "emergencia"


# =============================================================================
# COORDENADA
# =============================================================================

class CoordenadaSchema(BaseModel):
    latitude:  float = Field(..., ge=-90,  le=90)
    longitude: float = Field(..., ge=-180, le=180)

    model_config = {
        "json_schema_extra": {
            "example": {"latitude": -19.9167, "longitude": -43.9345}
        }
    }


# =============================================================================
# FARMÁCIA
# =============================================================================

class FarmaciaCreate(BaseModel):
    nome:      str   = Field(..., max_length=200)
    cnpj:      str   = Field(..., min_length=14, max_length=14, pattern=r"^\d{14}$")
    latitude:  float = Field(..., ge=-90,  le=90)
    longitude: float = Field(..., ge=-180, le=180)
    endereco:  str   = Field("", max_length=300)
    cidade:    str   = Field("", max_length=100)
    uf:        str   = Field("", max_length=2)
    deposito:  bool  = Field(False)

    model_config = {
        "json_schema_extra": {
            "example": {
                "nome": "Farmácia Popular Pampulha",
                "cnpj": "12345678000195",
                "latitude": -19.867, "longitude": -43.966,
                "endereco": "Av. Antônio Carlos, 6627",
                "cidade": "Belo Horizonte", "uf": "MG", "deposito": False,
            }
        }
    }


class FarmaciaUpdate(BaseModel):
    nome:     Optional[str]  = Field(None, min_length=1, max_length=200)
    cnpj:     Optional[str]  = Field(None, min_length=14, max_length=14, pattern=r"^\d{14}$")
    endereco: Optional[str]  = Field(None, max_length=300)
    cidade:   Optional[str]  = Field(None, max_length=100)
    uf:       Optional[str]  = Field(None, max_length=2)
    ativa:    Optional[bool] = None
    deposito: Optional[bool] = None


class FarmaciaResponse(BaseModel):
    id:        int
    nome:      str
    cnpj:      str
    latitude:  float
    longitude: float
    endereco:  str
    cidade:    str
    uf:        str
    deposito:  bool
    ativa:     bool
    criada_em: Optional[DataHoraUTC] = None

    model_config = {"from_attributes": True}


class FarmaciaListResponse(BaseModel):
    total:     int
    farmacias: List[FarmaciaResponse]


# =============================================================================
# DRONE
# =============================================================================

class DroneCreate(BaseModel):
    id:                str   = Field(..., max_length=20)
    nome:              str   = Field(..., max_length=100)
    capacidade_max_kg: float = Field(DRONE_CAPACIDADE_MAX_KG, gt=0)
    autonomia_max_km:  float = Field(DRONE_AUTONOMIA_MAX_KM, gt=0)
    velocidade_ms:     float = Field(DRONE_VELOCIDADE_MS, gt=0)

    model_config = {
        "json_schema_extra": {
            "example": {
                "id": "DP-04", "nome": "DronePharm-04",
                "capacidade_max_kg": 2.0, "autonomia_max_km": 10.0, "velocidade_ms": 10.0,
            }
        }
    }


class DroneUpdate(BaseModel):
    status:          Optional[StatusDroneEnum]   = None
    bateria_pct:     Optional[float] = Field(None, ge=0.0, le=1.0)
    latitude_atual:  Optional[float] = Field(None, ge=-90,  le=90)
    longitude_atual: Optional[float] = Field(None, ge=-180, le=180)


class DroneResponse(BaseModel):
    id:                 str
    nome:               str
    capacidade_max_kg:  float
    autonomia_max_km:   float
    velocidade_ms:      float
    bateria_pct:        float
    status:             str
    latitude_atual:     Optional[float]
    longitude_atual:    Optional[float]
    missoes_realizadas: int
    cadastrado_em:      Optional[DataHoraUTC] = None

    model_config = {"from_attributes": True}


class DroneListResponse(BaseModel):
    total:  int
    drones: List[DroneResponse]


# =============================================================================
# PEDIDO
# =============================================================================

class PedidoCreate(BaseModel):
    coordenada:  CoordenadaSchema
    peso_kg:     float          = Field(..., gt=0, le=DRONE_CAPACIDADE_MAX_KG)
    prioridade:  PrioridadeEnum = Field(PrioridadeEnum.NORMAL)
    descricao:   str            = Field("", max_length=500)
    farmacia_id: int            = Field(..., description="ID da farmácia de origem")
    janela_fim:  Optional[datetime] = None

    @field_validator("peso_kg")
    @classmethod
    def peso_valido(cls, v):
        return round(v, 3)

    @field_validator("janela_fim", mode="before")
    @classmethod
    def janela_fim_utc(cls, v):
        return parse_datetime_utc(v)

    model_config = {
        "json_schema_extra": {
            "example": {
                "coordenada": {"latitude": -19.93, "longitude": -43.95},
                "peso_kg": 0.5, "prioridade": 2,
                "descricao": "Insulina — UBS Centro", "farmacia_id": 1,
            }
        }
    }


class PedidoUpdate(BaseModel):
    """Atualização parcial; o status do pedido é exclusivo da máquina de estados no backend."""

    descricao:  Optional[str]      = None
    janela_fim: Optional[datetime] = None

    @field_validator("janela_fim", mode="before")
    @classmethod
    def janela_fim_utc(cls, v):
        return parse_datetime_utc(v)

    model_config = {"extra": "forbid"}


class PedidoResponse(BaseModel):
    id:          int
    latitude:    float
    longitude:   float
    peso_kg:     float
    prioridade:  int
    descricao:   Optional[str]
    farmacia_id: int
    rota_id:     Optional[int]
    status:      str
    janela_fim:  Optional[DataHoraUTC]
    criado_em:   DataHoraUTC
    entregue_em: Optional[DataHoraUTC]
    despachado_em: Optional[DataHoraUTC] = None
    estimativa_entrega_em: Optional[DataHoraUTC] = None

    @computed_field
    @property
    def coordenada(self) -> CoordenadaSchema:
        return CoordenadaSchema(latitude=self.latitude, longitude=self.longitude)

    model_config = {"from_attributes": True}


class PedidoListResponse(BaseModel):
    total:       int
    pedidos:     List[PedidoResponse]
    total_count: int = 0
    limit:       int = 0
    offset:      int = 0
    has_more:    bool = False


class PosicaoAtualResponse(BaseModel):
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    altitude_m: Optional[float] = None
    atualizado_em: Optional[DataHoraUTC] = None


class DestinoPedidoResponse(BaseModel):
    latitude: float
    longitude: float


class PedidoResumoTrackingResponse(BaseModel):
    prioridade: int
    descricao: Optional[str] = None
    farmacia_id: int
    janela_fim: Optional[DataHoraUTC] = None


class PedidoAtivoResponse(BaseModel):
    pedido_id: int
    rota_id: Optional[int] = None
    drone_id: Optional[str] = None
    status: str
    despachado_em: Optional[DataHoraUTC] = None
    estimativa_entrega_em: Optional[DataHoraUTC] = None
    tempo_decorrido_seg: Optional[int] = None
    tempo_restante_seg: Optional[int] = None
    posicao_atual: PosicaoAtualResponse
    destino: DestinoPedidoResponse
    pedido: PedidoResumoTrackingResponse


# =============================================================================
# ROTEIRIZAÇÃO
# =============================================================================

class RoteirizarRequest(BaseModel):
    pedido_ids:    Optional[List[int]] = Field(None, description="Omitir para usar todos os pendentes")
    drone_id:      str  = Field(..., description="ID do drone a ser utilizado")
    forcar_recalc: bool = Field(False)
    vento_ms:      Optional[float] = Field(None, ge=0)

    model_config = {
        "json_schema_extra": {
            "example": {"drone_id": "DP-01", "pedido_ids": [3, 4, 5]}
        }
    }


class WaypointResponse(BaseModel):
    seq:       int
    latitude:  float
    longitude: float
    altitude:  float
    label:     str


class RotaResponse(BaseModel):
    id:           int
    drone_id:     str
    pedido_ids:   List[int]
    waypoints:    List[WaypointResponse]
    distancia_km: float
    tempo_min:    float
    energia_wh:   float
    carga_kg:     float
    custo:        float
    viavel:       bool
    geracoes_ga:  int
    status:       str
    criada_em:    DataHoraUTC
    concluida_em: Optional[DataHoraUTC] = None
    velocidade_simulacao: Optional[float] = Field(
        None, description="Aceleração do voo simulado; nulo se a rota não foi simulada"
    )

    @classmethod
    def de_orm(cls, rota) -> "RotaResponse":
        """Converte a linha da tabela `rotas`, cujos waypoints são JSON."""
        return cls(
            id=rota.id,
            drone_id=rota.drone_id,
            pedido_ids=rota.pedido_ids or [],
            waypoints=[
                WaypointResponse(
                    seq=wp.get("seq", i),
                    latitude=wp.get("latitude", 0.0),
                    longitude=wp.get("longitude", 0.0),
                    altitude=wp.get("altitude", 0.0),
                    label=wp.get("label", ""),
                )
                for i, wp in enumerate(rota.waypoints_json or [])
            ],
            distancia_km=rota.distancia_km,
            tempo_min=rota.tempo_min,
            energia_wh=rota.energia_wh,
            carga_kg=rota.carga_kg,
            custo=rota.custo,
            viavel=rota.viavel,
            geracoes_ga=rota.geracoes_ga,
            status=rota.status,
            criada_em=rota.criada_em,
            concluida_em=rota.concluida_em,
            velocidade_simulacao=getattr(rota, "velocidade_simulacao", None),
        )


class RotaListResponse(BaseModel):
    total: int
    rotas: List[RotaResponse]


class PedidoNaoAtendido(BaseModel):
    pedido_id: int
    motivo:    str


class RoteirizarResponse(BaseModel):
    sucesso:            bool
    rotas:              List[RotaResponse]
    total_voos:         int
    distancia_total_km: float
    tempo_total_min:    float
    energia_total_wh:   float
    mensagem:           str
    pedidos_nao_atendidos: List[PedidoNaoAtendido] = Field(default_factory=list)
    calculado_em:       DataHoraUTC


class VelocidadeSimulacaoRequest(BaseModel):
    velocidade_simulacao: float = Field(
        ..., ge=1, le=100, description="1 = tempo real; 10 = dez vezes mais rápido"
    )


class RotaDespacharRequest(BaseModel):
    velocidade_simulacao: Optional[float] = Field(
        None, ge=1, le=100,
        description="1 = tempo real; 10 = dez vezes mais rápido. Omitido: padrão do servidor.",
    )


class RotaAbortarRequest(BaseModel):
    motivo: str = Field("", description="Motivo do aborto")


# =============================================================================
# TELEMETRIA
# =============================================================================

class TelemetriaCreate(BaseModel):
    drone_id:      str
    latitude:      float = Field(..., ge=-90,  le=90)
    longitude:     float = Field(..., ge=-180, le=180)
    altitude_m:    float = Field(0.0, description="Altitude relativa ao depósito (m)")
    velocidade_ms: float = Field(0.0, ge=0)
    direcao:       Optional[float] = Field(None, ge=0.0, le=360.0)
    bateria_pct:   float = Field(..., ge=0.0, le=1.0)
    vento_ms:      float = Field(0.0, ge=0.0)
    direcao_vento: float = Field(0.0, ge=0.0, le=360.0)
    status:        StatusDroneEnum = StatusDroneEnum.EM_VOO

    model_config = {
        "json_schema_extra": {
            "example": {
                "drone_id": "DP-01", "latitude": -19.930, "longitude": -43.950,
                "altitude_m": 50.0, "velocidade_ms": 10.2, "direcao": 120.0, "bateria_pct": 0.78,
                "vento_ms": 3.5, "direcao_vento": 180.0, "status": "em_voo",
            }
        }
    }


class TelemetriaResponse(BaseModel):
    id:            int
    drone_id:      str
    latitude:      float
    longitude:     float
    altitude_m:    float
    velocidade_ms: float
    bateria_pct:   float
    vento_ms:      float
    direcao_vento: float
    direcao:       Optional[float] = None
    status:        str
    criado_em:     DataHoraUTC

    model_config = {"from_attributes": True}


class TelemetriaListResponse(BaseModel):
    drone_id:  str
    total:     int
    registros: List[TelemetriaResponse]


# =============================================================================
# CLIMA
# =============================================================================

class ClimaResponse(BaseModel):
    latitude:           float
    longitude:          float
    temperatura_c:      float
    vento_ms:           float
    direcao_vento_grau: float
    rajada_ms:          float
    umidade_pct:        int
    descricao:          str
    visibilidade_m:     int
    operacional:        bool
    consultado_em:      DataHoraUTC


# =============================================================================
# HISTÓRICO / KPI
# =============================================================================

class HistoricoResponse(BaseModel):
    id:                int
    pedido_id:         int
    rota_id:           int
    drone_id:          str
    farmacia_id:       int
    prioridade:        int
    peso_kg:           float
    distancia_km:      float
    tempo_real_min:    Optional[float]
    entregue_no_prazo: bool
    criado_em:         DataHoraUTC

    model_config = {"from_attributes": True}


class HistoricoListResponse(BaseModel):
    total:     int
    historico: List[HistoricoResponse]


class KpiGeralResponse(BaseModel):
    total_entregas:         int   = 0
    entregas_no_prazo:      int   = 0
    taxa_pontualidade_pct:  float = 0.0
    tempo_medio_min:        float = 0.0
    distancia_media_km:     float = 0.0
    peso_total_entregue_kg: float = 0.0


class KpiFarmaciaResponse(BaseModel):
    farmacia_id:        int
    farmacia:           str
    cidade:             str
    uf:                 str
    total_entregas:     int
    entregas_no_prazo:  int
    tempo_medio_min:    Optional[float]
    distancia_media_km: Optional[float]
    peso_total_kg:      Optional[float]


class KpiFarmaciaListResponse(BaseModel):
    total:     int
    farmacias: List[KpiFarmaciaResponse]


class KpiTempoRealResponse(BaseModel):
    total_ativos: int = 0
    pedidos_em_voo: int = 0
    concluidos: int = 0
    pontualidade_pct: float = 0.0
    eta_medio_seg: float = 0.0
