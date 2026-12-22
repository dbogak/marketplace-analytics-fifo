import pytest

from app import seed
from app.db import connect


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "test.db")
    seed.load(c)          # данные из задания: 3 поступления, 3 продажи, расходы
    yield c
    c.close()
