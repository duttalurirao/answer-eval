"""Pipeline test fixtures."""

import pytest
from sqlalchemy import Engine

from common.storage import InMemoryStorage
from pipeline_support import Exam, build_exam


@pytest.fixture
def storage() -> InMemoryStorage:
    return InMemoryStorage()


@pytest.fixture
def exam(owner_engine: Engine, storage: InMemoryStorage, use_test_database: None) -> Exam:
    with owner_engine.begin() as conn:
        return build_exam(conn, storage)
