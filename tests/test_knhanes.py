"""국민건강영양조사 어댑터. fixture 는 손으로 만든 가짜 값이다(원시자료 아님, 원시자료는 재배포 금지)."""
import pandas as pd

from omop_cdm_etl.etl import load_config, run
from omop_cdm_etl.qc import run_qc
from conftest import FIX

KN = FIX / "knhanes"


def test_end_to_end_knhanes(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(f"""source = "knhanes"
[paths]
source_dir = "{KN.as_posix()}"
vocab_dirs = ["{(KN / 'vocab').as_posix()}"]
output_dir = "out"
report_dir = "reports"
[visit_concept]
survey = 9202
""", encoding="utf-8")
    cfg = load_config(p)
    s = run(cfg)
    out = cfg["paths"]["output_dir"] / "parquet"
    # 나이가 빈 Z0000201 은 출생연도를 몰라 뺀다. 연도 파일 두 개를 다 읽는다.
    assert s["rows"]["person"] == 3 and s["rows"]["visit_occurrence"] == 3
    person = pd.read_parquet(out / "person.parquet").sort_values("person_source_value")
    assert person[["person_source_value", "year_of_birth", "gender_concept_id"]].values.tolist() == [
        ["Y0000101", 1989, 8507], ["Z0000101", 1975, 8507], ["Z0000102", 1940, 8532]]

    m = pd.read_parquet(out / "measurement.parquet").sort_values(["measurement_source_value", "value_as_number"])
    assert m[["measurement_source_value", "measurement_concept_id", "value_as_number", "unit_concept_id",
              "measurement_type_concept_id"]].values.tolist() == [
        ["HE_HbA1c", 5002, 5.6, 5006, 32809],
        ["HE_glu", 0, 98.0, 0, 32809],          # 공복혈당 LOINC 가 이 fixture 용어에 없다 → 0
        ["HE_ht", 5001, 155.0, 5005, 32809],
        ["HE_ht", 5001, 172.3, 5005, 32809],
        ["HE_ht", 5001, 180.0, 5005, 32809],
    ]
    assert sorted(m.measurement_date.astype(str).unique()) == ["2019-07-01", "2020-07-01"]  # 조사연도 7월 1일

    # 의사진단 여부는 1(있음)만. 0·8·9 는 행을 만들지 않는다.
    co = pd.read_parquet(out / "condition_occurrence.parquet").sort_values("condition_source_value")
    assert co[["condition_source_value", "condition_concept_id", "condition_type_concept_id"]].values.tolist() == [
        ["DE1_dg", 5004, 32865], ["DI1_dg", 5003, 32865]]

    res = run_qc(cfg["paths"]["output_dir"] / "cdm.duckdb", tmp_path / "qc.md")
    assert [r for r in res if r["status"] == "FAIL"] == []


def test_same_id_in_two_years_is_one_person(tmp_path):
    # 같은 ID 가 두 해에 나오면 사람은 하나, 방문은 해마다 하나. 출생연도는 먼저 읽은 해 기준.
    import shutil
    src = tmp_path / "src"
    shutil.copytree(KN, src, ignore=shutil.ignore_patterns("vocab"))
    (src / "HN19_all.csv").write_text(
        "mod_d,ID,ID_fam,year,sex,age,HE_ht,DI1_dg\n20220101,Z0000101,Z00001,2019,1,44,172.0,0\n", encoding="utf-8")
    p = tmp_path / "config.toml"
    p.write_text(f"""source = "knhanes"
[paths]
source_dir = "{src.as_posix()}"
vocab_dirs = ["{(KN / 'vocab').as_posix()}"]
output_dir = "out"
report_dir = "reports"
""", encoding="utf-8")
    cfg = load_config(p)
    s = run(cfg)
    assert s["rows"]["person"] == 2 and s["rows"]["visit_occurrence"] == 3
    res = run_qc(cfg["paths"]["output_dir"] / "cdm.duckdb", tmp_path / "qc.md")
    assert [r for r in res if r["status"] == "FAIL"] == []
