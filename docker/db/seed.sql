-- Dados fictícios para uso local. Pode ser executado mais de uma vez.
-- Requer que a API já tenha iniciado (é ela que cria as tabelas).
INSERT INTO farmacias (nome, cnpj, latitude, longitude, endereco, cidade, uf, deposito, ativa, criada_em)
VALUES ('Farmácia Popular Central - BH', '00000000000001', -19.9167, -43.9345,
        'Av. Afonso Pena, 1000', 'Belo Horizonte', 'MG', TRUE, TRUE, NOW())
ON CONFLICT (cnpj) DO NOTHING;

INSERT INTO drones (id, nome, capacidade_max_kg, autonomia_max_km, velocidade_ms,
                    bateria_pct, status, missoes_realizadas, cadastrado_em, atualizado_em)
VALUES ('DP-01', 'DronePharm-01', 2.0, 10.0, 10.0, 1.0, 'aguardando', 0, NOW(), NOW())
ON CONFLICT (id) DO NOTHING;
