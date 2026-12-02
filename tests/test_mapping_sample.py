import sys
from pathlib import Path

import pandas as pd
import pytest

from omop_cdm_etl.etl import load_config, run

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from mapping_sample import draw, score  # noqa: E402


@pytest.fixture
def fixture_db(config):
    cfg = load_config(config)
    run(cfg)
    return cfg["paths"]["output_dir"] / "cdm.duckdb"


def test_draw_is_deterministic_and_skips_self_maps(fixture_db):
    a, b = draw({"synthea": fixture_db}, n=5), draw({"synthea": fixture_db}, n=5)
    assert a.equals(b)
    # fixture 에서 다른 표준 코드로 바뀐 매핑은 15777000 → Prediabetes 하나뿐. 원본이 곧 표준인 코드는 뽑지 않는다
    assert a.source_value.tolist() == ["15777000"] and set(a["판정"]) == {""}


def test_draw_shows_source_concept_name(fixture_db):
    a = draw({"synthea": fixture_db}, n=20)
    row = a[a.source_value == "15777000"].iloc[0]          # 비표준 → Maps to 로 간 코드
    assert (row.source_name, row.concept_name) == ("Prediabetes (old)", "Prediabetes")


def test_score_counts_and_rejects_blank(tmp_path):
    p = tmp_path / "s.csv"
    pd.DataFrame({"판정": ["맞음", "맞음", "틀림", "애매"]}).to_csv(p, index=False, encoding="utf-8-sig")
    s = score(p)
    assert (s["맞음"], s["틀림"], s["애매"], s["n"]) == (2, 1, 1, 4)
    pd.DataFrame({"판정": ["맞음", ""]}).to_csv(p, index=False, encoding="utf-8-sig")
    with pytest.raises(ValueError):
        score(p)
