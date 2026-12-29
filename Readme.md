# DronePharm

**Otimização de rotas e gestão de entregas de medicamentos por drones em áreas urbanas.**

[![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)](https://postgresql.org)
[![NetMob 2026](https://img.shields.io/badge/NetMob%202026-p%C3%B4ster%20aceito-6A1B9A)](#publicação-científica)

O DronePharm é o backend de um sistema de logística aérea para o abastecimento de farmácias. Ele recebe pedidos, calcula rotas que respeitam os limites físicos do drone e os prazos de cada entrega, e acompanha as missões em tempo real.

O projeto resultou em artigo aceito na conferência internacional **NetMob 2026** (sessão de pôsteres, Niterói, RJ), como pesquisa em andamento.

## Sumário

- [Publicação científica](#publicação-científica)
- [Contexto e problema](#contexto-e-problema)
- [Resultados](#resultados)
- [Como funciona](#como-funciona)
- [Modelo de otimização](#modelo-de-otimização)
- [Arquitetura](#arquitetura)
- [Como executar](#como-executar)
- [Stack](#stack)
- [Decisões técnicas](#decisões-técnicas)
- [Limitações e próximos passos](#limitações-e-próximos-passos)
- [Autores e agradecimentos](#autores-e-agradecimentos)

## Publicação científica

> **Using UAVs To Improve The Logistics Of Medical Supply Transport In Urban Areas**
> Pedro Henrique Cardoso Maia, Gabriel Ferreira Pereira, Felipe de Castro Belém e Humberto T. Marques-Neto
> Departamento de Ciência da Computação, PUC Minas
> NetMob 2026, sessão de pôsteres, Niterói, RJ, Brasil

Pedro Henrique Cardoso Maia, autor deste repositório, é coautor do artigo. O texto apresenta a formulação do problema, o método híbrido de otimização e a comparação entre a entrega por drone e o transporte urbano convencional.

## Contexto e problema

O Programa Farmácia Popular do Brasil é a maior iniciativa de acesso a medicamentos do país. Na Região Metropolitana de Belo Horizonte (RMBH), o relevo acidentado e as chuvas intensas favorecem deslizamentos e bloqueios de vias. Essas interrupções comprometem o tratamento contínuo de doenças crônicas, como diabetes e hipertensão.

Drones contornam os bloqueios terrestres, mas têm carga e bateria limitadas e são sensíveis ao vento. O problema é decidir **quais pedidos agrupar em cada voo e em que ordem entregá-los**, considerando tempo, energia, distância e prioridade clínica.

O artigo modela essa decisão como uma extensão do *Vehicle Routing Problem* (VRP) para drones, com restrições de capacidade e janelas de tempo (VRP-D-TW-C).

## Resultados

O experimento usou 20 pedidos distribuídos pela RMBH, com localizações extraídas do cadastro público de estabelecimentos credenciados ao Farmácia Popular. As rotas aéreas foram comparadas, em simulação, com rotas equivalentes na malha viária.

| Métrica | Transporte urbano | Drone | Redução |
|---|---:|---:|---:|
| Distância percorrida | 65,60 km | 34,65 km | **47,2%** |
| Custo estimado | R$ 40,67 | R$ 5,44 | **86,6%** |
| Emissão direta de CO₂ | 15,15 kg | 0 kg | **100%** |

<p align="center">
  <img src="docs/assets/comparacao-rotas.jpeg" alt="Mapa de Belo Horizonte comparando a rota urbana, em azul, com a rota do drone, em vermelho tracejado" width="520">
  <br>
  <sub>Comparação entre as rotas do drone e do transporte urbano. Mapa base © colaboradores do OpenStreetMap.</sub>
</p>

O transporte terrestre continua sendo a melhor opção em zonas de exclusão aérea, em condições climáticas severas e quando a demanda excede a carga do drone.

## Como funciona

1. **Pedido:** é registrado com localização, peso, prioridade e janela de entrega.
2. **Condições de voo:** o sistema consulta vento e visibilidade. Também consulta o relevo para definir a altitude da missão.
3. **Roteirização:** os pedidos são agrupados em voos viáveis, e a ordem das entregas é otimizada. Pedidos que o drone não consegue atender continuam pendentes, com o motivo informado na resposta.
4. **Despacho:** a rota é atribuída a um drone, e seus pedidos avançam de estado.
5. **Acompanhamento:** a telemetria atualiza posição, bateria e previsão de chegada, e é distribuída por WebSocket. O estado `em_voo` indica o destino atual do drone, um pedido por vez.
6. **Histórico:** cada entrega concluída alimenta os indicadores de desempenho e a trilha de rastreabilidade.

O ciclo de vida do pedido segue uma máquina de estados explícita. O diagrama mostra as transições principais:

```mermaid
stateDiagram-v2
    direction LR
    [*] --> pendente
    pendente --> calculado: rota calculada
    calculado --> despachado: missão iniciada
    despachado --> em_voo: movimento confirmado
    em_voo --> entregue
    pendente --> cancelado
    calculado --> cancelado
    calculado --> pendente: rota abortada
    despachado --> pendente: rota abortada
    em_voo --> pendente: rota abortada
    entregue --> [*]
    cancelado --> [*]
```

## Modelo de otimização

A solução combina uma heurística construtiva com uma metaheurística de melhoria:

```mermaid
flowchart LR
    A[Pedidos e depósito] --> B[Matriz de distâncias<br/>Haversine]
    B --> C[Clarke-Wright<br/>agrupa pedidos em voos]
    C --> D[Algoritmo Genético<br/>reordena cada voo]
    D --> E[Rotas otimizadas]
    V[Verificador de restrições] -.-> C
    V -.-> D
```

**Clarke-Wright.** Parte de uma rota por pedido e une as que geram maior economia de distância, desde que o resultado seja viável:

$$s(i,j) = d(0,i) + d(0,j) - d(i,j)$$

**Algoritmo Genético.** Refina a sequência de cada voo. A população inicial contém a solução de Clarke-Wright e permutações aleatórias dela.

| Componente | Configuração |
|---|---|
| População e gerações | 100 indivíduos, até 500 gerações |
| Seleção | Torneio (k = 3), com 10% de elitismo |
| Cruzamento | *Order Crossover* (OX), probabilidade de 85% |
| Mutação | 2-opt, troca ou reinserção, probabilidade de 15% |
| Parada antecipada | 50 gerações sem melhora |

**Função objetivo.** Cada termo é normalizado por um valor de referência antes da ponderação:

$$C = 0{,}35\,\hat{T} + 0{,}25\,\hat{E} + 0{,}20\,\hat{D} + 0{,}20\,\hat{P}$$

$\hat{T}$ é o tempo, $\hat{E}$ a energia, $\hat{D}$ a distância e $\hat{P}$ a penalidade por atraso. A energia cresce com a carga e com o vento acima de 5 m/s. O atraso é ponderado pela prioridade do pedido.

**Restrições.** Uma rota só é viável se respeitar a capacidade de carga, a autonomia ajustada ao vento, o prazo dos pedidos urgentes e o limite operacional de vento de 12 m/s. O prazo é a única restrição flexível: um urgente que já não chegaria a tempo ainda é entregue, em uma rota marcada como inviável.

| Prioridade | Janela de referência | Peso do atraso |
|---|---:|---:|
| Urgente | 1 h | 3,0 |
| Normal | 4 h | 1,0 |
| Reabastecimento | 24 h | 0,5 |

## Arquitetura

```mermaid
flowchart TB
    CL[Dashboard e sistemas externos] <-->|REST e WebSocket| API
    DR[Drone ou simulador] -->|Telemetria| API
    API[API FastAPI<br/>autenticação, validação e limites] --> SV[Serviços<br/>roteirização, despacho e telemetria]
    SV --> ALG[Algoritmos e restrições]
    SV --> DOM[Domínio<br/>estados do pedido]
    SV --> REP[Repositórios]
    REP --> DB[(PostgreSQL)]
    SV --> EXT[OpenWeatherMap e OpenTopoData]
```

| Diretório | Responsabilidade |
|---|---|
| `algorithms/` | Distâncias, função de custo, Clarke-Wright, Algoritmo Genético e 2-opt |
| `constraints/` | Verificação das restrições operacionais |
| `domain/`, `models/` | Estados do pedido e entidades usadas pelos algoritmos |
| `server/` | API, serviços, segurança, middlewares e WebSocket |
| `bd/` | Mapeamento objeto-relacional e repositórios |
| `apis/` | Clientes de clima e elevação |
| `simulation/` | Simulação de voo |
| `communication/` | Envio de missões e comandos por MAVLink |
| `replanning/` | Monitoramento de voo, alertas e retorno de emergência |
| `view/` | Geração de mapas para análise |
| `tests/` | Testes de algoritmos, modelos, API e segurança |

### Interfaces

A API REST (`/api/v1`) cobre pedidos, rotas, drones, frota, farmácias, telemetria, monitoramento, clima, mapa, histórico e logs. Os canais WebSocket transmitem telemetria (global ou por drone), alertas, situação da frota e eventos de pedidos.

## Como executar

Requisitos: Git e Docker Desktop em execução.

```bash
git submodule update --init              # baixa o frontend em ./frontend
cp .env.example .env                     # apenas se ainda não existir; troque os tokens
docker compose up -d --build             # banco, API e frontend
```

| Serviço | Endereço |
|---|---|
| Dashboard | http://localhost:8080 |
| API (Swagger) | http://localhost:8000/docs |
| PostgreSQL | `localhost:5433`, banco e usuário `dronepharm`, senha `dronepharm` (ou `POSTGRES_PASSWORD`) |
| pgAdmin (opcional) | http://localhost:5050, com `docker compose --profile tools up -d` |

Na subida, o serviço `seed` carrega farmácias, drones, pedidos e a rota do experimento. As fontes e os campos estimados estão descritos em `docker/db/seed.sql`.

Após o despacho, o voo é simulado. A velocidade da simulação, de 1x (tempo real) a 100x, é escolhida na tela de monitoramento e pode ser alterada durante o voo, sem distorcer os tempos registrados. Pela API, use o campo `velocidade_simulacao` no despacho; sem ele, vale `SIMULACAO_TEMPO_MULTIPLICADOR` (padrão: 1). Se a API reiniciar, as missões em andamento são retomadas.

### Testes

```bash
docker compose -p dronepharm-test -f docker-compose.test.yml up --build --exit-code-from tests
```

A suíte inclui testes de integração sobre um PostgreSQL descartável. Fora do Docker, `pytest` executa os demais; a integração só roda com `TESTE_PG_HOST` definido, pois **apaga** as tabelas do banco `dronepharm_test`.

### Outros comandos

`docker compose down` para os serviços e preserva os dados; `docker compose down -v` **apaga o banco**.

O proxy do dashboard autentica as chamadas com o token de administração. Por isso, as portas são publicadas apenas em `127.0.0.1`.

## Stack

| Camada | Tecnologia | Papel no projeto |
|---|---|---|
| Linguagem | Python 3.11 | Une otimização numérica e serviço web na mesma base |
| API | FastAPI, Pydantic e Uvicorn | REST, WebSocket, validação e documentação OpenAPI |
| Otimização | NumPy | Cálculo vetorizado das matrizes de distância e de economia |
| Persistência | PostgreSQL 16, SQLAlchemy 2 (assíncrono) e asyncpg | Pedidos, rotas, telemetria e histórico |
| Dados externos | OpenWeatherMap e OpenTopoData (SRTM 30 m) | Condições de vento e altitude do terreno |
| Comunicação com o drone | MAVLink (pymavlink) | Protocolo aberto para controladoras de voo |
| Visualização | GeoJSON e Folium | Dados para o dashboard e mapas de análise |
| Qualidade | pytest e HTTPX | Testes automatizados |
| Infraestrutura | Docker e Azure Database for PostgreSQL | Empacotamento e banco gerenciado |

## Decisões técnicas

**Heurística híbrida em vez de método exato.** O VRP é NP-difícil, e o custo de uma solução exata cresce rapidamente com o número de pedidos. O Clarke-Wright fornece rapidamente uma solução inicial, e o Algoritmo Genético a refina. Em troca, não há garantia de ótimo global.

**Algoritmos próprios.** Clarke-Wright, Algoritmo Genético e 2-opt foram implementados no projeto. Isso mantém operadores, penalidades e critérios de parada sob controle, o que facilita a experimentação e a análise dos resultados.

**Otimização independente por voo.** O Clarke-Wright define o agrupamento, e o Algoritmo Genético altera apenas a ordem interna de cada voo. O espaço de busca diminui, mas pedidos não são redistribuídos entre voos nessa etapa.

**Restrições como penalidades na evolução.** O Clarke-Wright só aceita uniões viáveis. O Algoritmo Genético admite soluções inviáveis com penalidade alta, o que preserva a diversidade da população sem favorecê-las.

**Distância de Haversine.** O drone voa em linha quase reta entre os pontos, então a distância geodésica é uma boa aproximação e dispensa um serviço de rotas viárias.

**Atraso calculado por entrega.** A penalidade considera o tempo estimado até cada parada, e não a duração total do voo. Assim, entregas feitas no início da rota não são penalizadas indevidamente.

**Máquina de estados centralizada.** Todas as transições de pedido passam pela mesma validação. API, telemetria e simulador não conseguem levar um pedido a um estado inconsistente.

**Tolerância a falhas externas.** Clima e elevação usam cache de 5 minutos e 24 horas, respectivamente. Sem dados de elevação, a missão adota uma altitude padrão. Sem dados de clima, o cálculo assume vento zero, e as condições precisam ser verificadas por outro meio antes do voo.

**Simulador no mesmo fluxo da telemetria real.** Os dados simulados passam pelo mesmo processamento dos dados enviados por um drone, e o voo usa o mesmo modelo de tempo da otimização. Isso permite validar o sistema de ponta a ponta sem hardware.

**WebSocket em memória.** Dispensa um *broker* de mensagens e simplifica a operação, mas limita o serviço a um único processo. A aplicação verifica essa condição ao iniciar e recusa configurações com vários *workers*.

**Segurança por escopo.** Tokens distintos separam escrita, administração e ingestão de dados. A API também conta com limite de requisições, ocultação de segredos nos logs e supressão de detalhes internos de erro em produção.

## Limitações e próximos passos

- Os resultados vêm de simulação e ainda não foram validados em voos reais.
- O experimento cobre um único depósito e 20 pedidos.
- Os módulos de MAVLink e de monitoramento embarcado ainda não estão integrados ao fluxo da API.
- A reserva de bateria de 20% gera alertas, mas não é descontada da autonomia no planejamento, como no modelo do artigo.
- A altitude de voo considera o relevo do depósito e dos pontos de entrega, e não o do trajeto entre eles.
- O replanejamento automático de rotas durante o voo ainda não está implementado.
- A operação real depende de regulamentação do espaço aéreo e de infraestrutura de recarga.

Os próximos passos da pesquisa são ampliar o número de pedidos, incluir múltiplos depósitos e modelos de drone, e usar dados meteorológicos e telemetria para replanejar rotas durante a missão.

## Autores e agradecimentos

- **Pedro Henrique Cardoso Maia**, PUC Minas
- **Gabriel Ferreira Pereira**, PUC Minas
- **Felipe de Castro Belém**, PUC Minas
- **Humberto T. Marques-Neto**, PUC Minas

Os autores do artigo agradecem à PUC Minas, ao conselho estudantil de Ciência da Computação, à FAPEMIG, ao CNPq e à CAPES.

## Referências

- Clarke, G.; Wright, J. W. *Scheduling of Vehicles from a Central Depot to a Number of Delivery Points*. Operations Research, v. 12, n. 4, p. 568–581, 1964.
- Potvin, J.-Y. *Genetic algorithms for the vehicle routing problem*. 1996.
- Chen, Y.-H. et al. [*Drone-based medication delivery for rural, flood-prone coastal communities*](https://doi.org/10.1371/journal.pone.0333696). PLOS ONE, v. 20, n. 10, 2025.
- Ministério da Saúde. [Localizador de farmácias do Programa Farmácia Popular](https://infoms.saude.gov.br/extensions/SEIDIGI_DEMAS_PFPB_ENDERECOS/index.html).

## Licença

Projeto acadêmico para uso interno e evolução controlada.
