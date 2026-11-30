from pathlib import Path

import pandas as pd
import pytest

from omop_cdm_etl.ids import IdMap
from omop_cdm_etl.vocab import load_vocab

FIX = Path(__file__).parent / "fixtures"


def read(name):
    return pd.read_csv(FIX / "synthea" / f"{name}.csv", dtype=str, keep_default_na=False)


@pytest.fixture
def vocab():
    return load_vocab([FIX / "vocab"])


@pytest.fixture
def ids(tmp_path):
    person, visit = IdMap(tmp_path / "p.csv"), IdMap(tmp_path / "v.csv")
    person.assign(read("patients").Id)
    visit.assign(read("encounters").Id)
    return person, visit


@pytest.fixture
def config(tmp_path):
    """fixtures 를 가리키는 설정 파일. 산출물은 pytest 임시 폴더로."""
    p = tmp_path / "config.toml"
    p.write_text(f"""
[paths]
synthea_dir = "{(FIX / 'synthea').as_posix()}"
vocab_dirs = ["{(FIX / 'vocab').as_posix()}"]
output_dir = "out"
report_dir = "reports"
[etl]
chunksize = 2
[visit_concept]
ambulatory = 9202
inpatient = 9201
""", encoding="utf-8")
    return p
