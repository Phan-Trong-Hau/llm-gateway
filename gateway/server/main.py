"""python -m gateway.server.main  (binds to 127.0.0.1 only)"""

import logging
import os
import sys
import tempfile

import uvicorn

from gateway.server.build import Settings, build


def app():
    # The database thread needs the GIL to answer; the default 5 ms switch interval adds
    # directly to every reservation when the event loop is busy.
    sys.setswitchinterval(0.0005)
    return build(Settings.from_env())


if __name__ == "__main__":
    logging.basicConfig(level="INFO")
    logging.getLogger("httpx").setLevel("WARNING")
    workers = int(os.environ.get("GATEWAY_WORKERS", "1"))
    tmp = None
    if workers > 1:  # workers inherit this and share metric files
        tmp = tempfile.TemporaryDirectory(prefix="gateway-metrics-")
        os.environ["PROMETHEUS_MULTIPROC_DIR"] = tmp.name
    uvicorn.run("gateway.server.main:app", factory=True, host="127.0.0.1",
                port=int(os.environ.get("GATEWAY_PORT", "9200")), loop="uvloop",
                http="httptools", access_log=False, limit_concurrency=2000, backlog=2048,
                workers=workers, timeout_keep_alive=30, server_header=False,
                timeout_graceful_shutdown=int(os.environ.get("DRAIN_SECONDS", "20")))
