import pytest

from contracts import clock, seed
from mcp_server.store import db
from mcp_server.calc.data import get_data_source, set_data_source


@pytest.fixture
def store_env(tmp_path):
    previous = get_data_source()
    path = tmp_path / "store.sqlite"
    db.init_db(str(path))
    db.reset_to_seed()
    clock.set_now(seed.BASE_TIME)
    try:
        yield path
    finally:
        set_data_source(previous)
        clock.reset()
