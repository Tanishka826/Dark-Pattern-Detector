from pathlib import Path

import pytest

SMOKE_DATASET = Path(__file__).resolve().parents[2] / "data" / "smoke_test" / "illustrative_smoke_test.csv"


@pytest.fixture(scope="session")
def smoke_dataset_path() -> Path:
    return SMOKE_DATASET
