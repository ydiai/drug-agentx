import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import DrugDB  # noqa: E402
from app.ingest import build, load_records  # noqa: E402


@pytest.fixture(scope="session")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "t.db"
    recs = load_records((Path(__file__).parent / "fixtures" / "sample_drugs.json").read_bytes())
    build(recs, path)
    return DrugDB(path)
