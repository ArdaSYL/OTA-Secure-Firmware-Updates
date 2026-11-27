"""python -m server: MQTT registry + firmware HTTPS server + admin API in one process."""

import asyncio
import logging

import uvicorn

from .admin_app import create_admin_app
from .config import Config, check_public_host
from .db import Database
from .fw_app import create_fw_app, fw_tls_options
from .mqtt_registry import MqttRegistry

log = logging.getLogger("server")


async def main() -> None:
    cfg = Config.from_env()
    check_public_host(cfg)
    db = Database(cfg.db_path)
    registry = MqttRegistry(cfg, db)

    admin = uvicorn.Server(
        uvicorn.Config(create_admin_app(cfg, db, registry), host="127.0.0.1", port=cfg.admin_port)
    )
    # 0.0.0.0 so QEMU (10.0.2.2) and real boards (192.168.137.1) can reach it.
    fw = uvicorn.Server(
        uvicorn.Config(create_fw_app(cfg), host="0.0.0.0", port=cfg.https_port, **fw_tls_options(cfg))
    )

    log.info("data dir: %s", cfg.data_dir)
    log.info("admin API:         http://127.0.0.1:%s/api/...", cfg.admin_port)
    log.info("firmware download: https://0.0.0.0:%s/fw/... (client cert %s)", cfg.https_port, cfg.fw_client_cert)
    log.info("manifest URLs use: %s", cfg.firmware_url("v<N>.bin"))
    registry.start()
    try:
        await asyncio.gather(admin.serve(), fw.serve())
    finally:
        registry.stop()
        db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
