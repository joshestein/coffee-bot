import pytest

from coffee.db import DB


@pytest.fixture
def db(tmp_path):
    return DB(str(tmp_path / "t.db"))
