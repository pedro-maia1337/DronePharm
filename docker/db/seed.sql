-- =============================================================================
-- Carga inicial do banco local. Executada pelo serviço "seed" do docker-compose
-- a cada subida; não altera registros que já existem.
--
-- Origem (repositório de pesquisa HubSeAILab/DronePharm):
--   farmácias   data/popular_pharmacies.csv
--   pedidos     data/belo_horizonte_orders.csv (id original = id do CSV + 38)
--   rota 86     experimental_setup/input/coordinates.json (exportada do banco Azure)
--
-- ESTIMADOS, pois não constam nas fontes:
--   * peso por pedido: 0,241 kg (carga total da rota, 4,82 kg, dividida por 20)
--   * prioridade 2 (normal) e farmácia de origem (depósito) de cada pedido
--   * capacidade (5 kg) e autonomia (40 km) do DP-067: valores que comportam a rota
--   * CNPJ do depósito (fictício)
--
-- A rota 86 foi exportada com altitude absoluta (1004 m). Aqui ela está relativa
-- ao depósito (136 m), como o MAVLink e o restante do sistema esperam.
-- =============================================================================
\set ON_ERROR_STOP on
BEGIN;

INSERT INTO farmacias (nome, cnpj, latitude, longitude, endereco, cidade, uf, deposito, ativa, criada_em)
VALUES
    ('Farmácia Popular Central - BH', '00000000000001', -19.9278, -43.9416, '', 'Belo Horizonte', 'MG', TRUE, TRUE, NOW()),
    ('Drogaria Araujo S A', '17256512011665', -19.922172, -43.957618, 'Avenida Do Contorno, 9841 - Barro Preto', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogaria Araujo S A', '17256512011908', -19.919908, -43.951094, 'Rua Dos Goitacazes, 1506 - Barro Preto', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogarias Pacheco S/A', '33438250027600', -19.921941, -43.947463, 'Avenida Augusto De Lima, 1182 - Barro Preto', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogaria Araujo S.A.', '17256512006238', -19.910764, -43.967928, 'Avenida Pedro Ii, 2856 - Carlos Prates', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogaria Araujo S/A', '17256512007714', -19.907835, -43.959774, 'Avenida Dom Pedro Ii, 1950 - Carlos Prates', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogaria Araujo - Caetés', '16581308000108', -19.915896, -43.940108, 'Rua Dos Caetes, 662 - Centro', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogaria Araujo S A', '17256512000116', -19.915601, -43.940200, 'Rua Curitiba, 327 - Centro', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogaria Araujo S A', '17256512011401', -19.917176, -43.937993, 'Rua Rio De Janeiro, 337 - Centro', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogaria Araujo S.A.', '17256512000540', -19.924360, -43.937424, 'Rua Da Bahia, 1070 - Centro', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogaria Araujo S.A.', '17256512006319', -19.921501, -43.940271, 'Rua Dos Tupis, 347 - Centro', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogaria Araujo S.A.', '17256512002755', -19.918765, -43.936995, 'Rua Espirito Santo, 437 - Centro', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogarias Pacheco S/A', '33438250028096', -19.924700, -43.928025, 'Avenida Professor Alfredo Balena, 95 - Santa Efigênia', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogarias Pacheco S/A', '33438250028681', -19.917732, -43.938111, 'Rio De Janeiro, 383 - Centro', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogarias Pacheco S/A', '33438250026719', -19.921365, -43.939499, 'Rua Dos Tupis, Nº 256 - Centro', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogarias Pacheco S/A', '33438250029491', -19.920281, -43.940248, 'Rua Sao Paulo, 775 - Centro', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Raia Drogasil S/A', '61585865091289', -19.922737, -43.939456, 'Rua Dos Goitacazes, 237 - Centro', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogaria Araujo S A', '17256512008877', -19.921307, -43.960255, 'Rua Diabase, 303 - Prado', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Drogarias Pacheco S/A', '33438250027952', -19.930048, -43.957097, 'Avenida Do Contorno, 8955 - Prado', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW()),
    ('Raia Drogasil S/A', '61585865092099', -19.919944, -43.957330, 'Rua Joao Lucio Brandao, 10 - Prado', 'Belo Horizonte', 'MG', FALSE, TRUE, NOW())
ON CONFLICT (cnpj) DO NOTHING;

INSERT INTO drones (id, nome, capacidade_max_kg, autonomia_max_km, velocidade_ms,
                    bateria_pct, status, missoes_realizadas, cadastrado_em, atualizado_em)
VALUES
    ('DP-01',  'DronePharm-01',  2.0, 10.0, 10.0, 1.0, 'aguardando', 0, NOW(), NOW()),
    ('DP-067', 'DronePharm-067', 5.0, 40.0, 10.0, 1.0, 'aguardando', 0, NOW(), NOW())
ON CONFLICT (id) DO NOTHING;

-- Pedidos e rota só entram em um banco que ainda não tenha nenhum dos dois.
SELECT NOT EXISTS (SELECT 1 FROM pedidos) AND NOT EXISTS (SELECT 1 FROM rotas) AS vazio \gset
\if :vazio

INSERT INTO rotas (id, drone_id, pedido_ids, waypoints_json, distancia_km, tempo_min, energia_wh,
                   carga_kg, custo, viavel, geracoes_ga, status, criada_em)
VALUES (86, 'DP-067',
    '[40, 57, 42, 45, 43, 47, 44, 55, 54, 49, 51, 37, 50, 56, 52, 48, 41, 46, 53, 39]',
    '[{"seq": 0, "latitude": -19.9278, "longitude": -43.9416, "altitude": 136, "label": "Farmácia Popular Central - BH"}, {"seq": 1, "latitude": -19.919483726154883, "longitude": -43.93861527041835, "altitude": 136, "label": "Pedido #40"}, {"seq": 2, "latitude": -19.917620483165702, "longitude": -43.939528170462815, "altitude": 136, "label": "Pedido #57"}, {"seq": 3, "latitude": -19.918264538170295, "longitude": -43.94078261483592, "altitude": 136, "label": "Pedido #42"}, {"seq": 4, "latitude": -19.920578416382906, "longitude": -43.94128637415821, "altitude": 136, "label": "Pedido #45"}, {"seq": 5, "latitude": -19.916835274609184, "longitude": -43.94736182519045, "altitude": 136, "label": "Pedido #43"}, {"seq": 6, "latitude": -19.91486250736194, "longitude": -43.94490517263814, "altitude": 136, "label": "Pedido #47"}, {"seq": 7, "latitude": -19.913427681540828, "longitude": -43.942713508214695, "altitude": 136, "label": "Pedido #44"}, {"seq": 8, "latitude": -19.886731540286174, "longitude": -43.92816473051842, "altitude": 136, "label": "Pedido #55"}, {"seq": 9, "latitude": -19.869284615730482, "longitude": -43.96381725048194, "altitude": 136, "label": "Pedido #54"}, {"seq": 10, "latitude": -19.907451836204714, "longitude": -43.97061845293018, "altitude": 136, "label": "Pedido #49"}, {"seq": 11, "latitude": -19.92273815460728, "longitude": -43.96714028571964, "altitude": 136, "label": "Pedido #51"}, {"seq": 12, "latitude": -19.924546633388367, "longitude": -43.99145769577137, "altitude": 136, "label": "Pedido #37"}, {"seq": 13, "latitude": -19.936170452819365, "longitude": -43.97728361502486, "altitude": 136, "label": "Pedido #50"}, {"seq": 14, "latitude": -19.95718360471583, "longitude": -43.96537284061593, "altitude": 136, "label": "Pedido #56"}, {"seq": 15, "latitude": -19.952641380274915, "longitude": -43.938174620583716, "altitude": 136, "label": "Pedido #52"}, {"seq": 16, "latitude": -19.941386205718462, "longitude": -43.95127460831573, "altitude": 136, "label": "Pedido #48"}, {"seq": 17, "latitude": -19.932874165308743, "longitude": -43.944128536709215, "altitude": 136, "label": "Pedido #41"}, {"seq": 18, "latitude": -19.935682174509317, "longitude": -43.92751483620547, "altitude": 136, "label": "Pedido #46"}, {"seq": 19, "latitude": -19.930482715603947, "longitude": -43.92173518462057, "altitude": 136, "label": "Pedido #53"}, {"seq": 20, "latitude": -19.92405738124567, "longitude": -43.935237184562915, "altitude": 136, "label": "Pedido #39"}, {"seq": 21, "latitude": -19.9278, "longitude": -43.9416, "altitude": 136, "label": "Farmácia Popular Central - BH"}]',
    34.6513, 67.75, 895.56, 4.82, 7.4373488303617235, TRUE, 0, 'calculada', '2026-06-11T23:45:50.746086');

INSERT INTO pedidos (id, latitude, longitude, peso_kg, prioridade, descricao, rota_id, status, farmacia_id, criado_em)
SELECT p.*, f.id, TIMESTAMP '2026-06-11T23:45:50.746086'
FROM (VALUES
    (37, -19.924546633388367, -43.99145769577137, 0.241, 2, NULL, 86, 'calculado'),
    (39, -19.92405738124567, -43.935237184562915, 0.241, 2, 'Avenida Afonso Pena', 86, 'calculado'),
    (40, -19.919483726154883, -43.93861527041835, 0.241, 2, 'Rua da Bahia', 86, 'calculado'),
    (41, -19.932874165308743, -43.944128536709215, 0.241, 2, 'Avenida do Contorno', 86, 'calculado'),
    (42, -19.918264538170295, -43.94078261483592, 0.241, 2, 'Rua Rio de Janeiro', 86, 'calculado'),
    (43, -19.916835274609184, -43.94736182519045, 0.241, 2, 'Avenida Amazonas', 86, 'calculado'),
    (44, -19.913427681540828, -43.942713508214695, 0.241, 2, 'Rua dos Tupis', 86, 'calculado'),
    (45, -19.920578416382906, -43.94128637415821, 0.241, 2, 'Rua Curitiba', 86, 'calculado'),
    (46, -19.935682174509317, -43.92751483620547, 0.241, 2, 'Avenida Cristovao Colombo', 86, 'calculado'),
    (47, -19.91486250736194, -43.94490517263814, 0.241, 2, 'Rua dos Goitacazes', 86, 'calculado'),
    (48, -19.941386205718462, -43.95127460831573, 0.241, 2, 'Avenida Prudente de Morais', 86, 'calculado'),
    (49, -19.907451836204714, -43.97061845293018, 0.241, 2, 'Rua Padre Eustaquio', 86, 'calculado'),
    (50, -19.936170452819365, -43.97728361502486, 0.241, 2, 'Avenida Silva Lobo', 86, 'calculado'),
    (51, -19.92273815460728, -43.96714028571964, 0.241, 2, 'Rua Platina', 86, 'calculado'),
    (52, -19.952641380274915, -43.938174620583716, 0.241, 2, 'Avenida Nossa Senhora do Carmo', 86, 'calculado'),
    (53, -19.930482715603947, -43.92173518462057, 0.241, 2, 'Rua Itajuba', 86, 'calculado'),
    (54, -19.869284615730482, -43.96381725048194, 0.241, 2, 'Avenida Antonio Carlos', 86, 'calculado'),
    (55, -19.886731540286174, -43.92816473051842, 0.241, 2, 'Rua Jacui', 86, 'calculado'),
    (56, -19.95718360471583, -43.96537284061593, 0.241, 2, 'Avenida Raja Gabaglia', 86, 'calculado'),
    (57, -19.917620483165702, -43.939528170462815, 0.241, 2, 'Rua Carijos', 86, 'calculado'),
    (58, -19.92617435028462, -43.937184205731945, 0.241, 2, 'Avenida Bias Fortes', NULL, 'pendente')
) AS p (id, latitude, longitude, peso_kg, prioridade, descricao, rota_id, status)
CROSS JOIN (SELECT id FROM farmacias WHERE cnpj = '00000000000001') AS f;

SELECT setval('pedidos_id_seq', (SELECT MAX(id) FROM pedidos));
SELECT setval('rotas_id_seq',   (SELECT MAX(id) FROM rotas));

\endif

-- Corrige a altitude em bancos carregados antes dessa conversão.
UPDATE rotas
   SET waypoints_json = replace(waypoints_json::text, '"altitude": 1004', '"altitude": 136')::json
 WHERE id = 86 AND waypoints_json::text LIKE '%"altitude": 1004%';

COMMIT;
