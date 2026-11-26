import pytest
import redis

from tests.helpers import REDIS, new_ledger


@pytest.fixture
def ledger(tmp_path):
    led = new_ledger(tmp_path)
    yield led
    led.db.close()


@pytest.fixture
def rds():
    r = redis.Redis.from_url(REDIS, socket_connect_timeout=0.3)
    try:
        r.ping()
    except redis.RedisError:
        pytest.skip("compose Redis not running")
    r.flushdb()
    yield r
    r.flushdb()
    r.close()
