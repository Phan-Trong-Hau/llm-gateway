"""Data-plane side: keep the last verified snapshot; a broken store never changes routing."""

import logging
import time

from gateway.policy import PolicyError, Store

log = logging.getLogger("gateway.policy")


class Active:
    def __init__(self, store: Store | None, fallback: dict | None = None):
        self.store, self.version, self.body = store, 0, fallback or {}
        self.loaded_at = 0.0
        self.errors = 0

    def refresh(self) -> None:
        if self.store is None:
            return
        try:
            snap = self.store.active()
        except (PolicyError, Exception) as e:  # noqa: BLE001 - keep the last good snapshot
            self.errors += 1
            log.warning("policy refresh failed: %s", type(e).__name__)
            return
        if snap is not None and snap[0] != self.version:
            self.version, self.body = snap
        self.loaded_at = time.monotonic()
