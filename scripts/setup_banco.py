# =============================================================================
# scripts/setup_banco.py
# Cria ou atualiza as tabelas do DronePharm no PostgreSQL configurado no .env
#
# A API faz o mesmo ao iniciar. Este script serve para preparar um banco novo,
# como o Azure Database for PostgreSQL, e diagnosticar a conexão antes de subi-la.
#
# Uso:
#   python scripts/setup_banco.py
# =============================================================================

import asyncio
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("setup_banco")

_AJUDA_CONEXAO = """
Não foi possível conectar ao PostgreSQL. Verifique:
  1. AZURE_PG_HOST, AZURE_PG_USER, AZURE_PG_PASSWORD e AZURE_PG_DATABASE no .env
  2. Se o servidor está em execução e se o banco já foi criado
  3. No Azure: a regra de firewall que libera o IP desta máquina
  4. Em banco local: AZURE_PG_SSL=disable
"""


async def setup() -> int:
    from bd.database import check_db_connection, close_db, engine, init_db

    try:
        if not await check_db_connection():
            log.error(_AJUDA_CONEXAO)
            return 1
        await init_db()
        log.info("Tabelas prontas em %s/%s.", engine.url.host, engine.url.database)
        return 0
    finally:
        await close_db()


if __name__ == "__main__":
    sys.exit(asyncio.run(setup()))
