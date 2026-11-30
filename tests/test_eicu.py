"""eICU demo 어댑터. fixture 는 손으로 만든 가짜 값이다(실제 eICU 행 아님). 용어는 MIMIC fixture 를 같이 쓴다."""
import pandas as pd

from omop_cdm_etl.eicu import split_icd
from omop_cdm_etl.etl import load_config, run
from omop_cdm_etl.qc import run_qc
from conftest import FIX

EICU = FIX / "eicu"


def test_split_icd_prefers_icd10_and_reads_shape():
    assert split_icd("401.9, I10") == ("I10", "ICD10CM")   # 짝이면 뒤(ICD10)
    assert split_icd("413.9") == ("413.9", "ICD9CM")
    assert split_icd("E849.7") == ("E849.7", "ICD9CM")     # ICD9 외인 코드: E + 숫자 3개
    assert split_icd("V45.81") == ("V45.81", "ICD9CM")
    assert split_icd("E87.1") == ("E87.1", "ICD10CM")      # ICD10: E + 숫자 2개
    assert split_icd("S22.4") == ("S22.4", "ICD10CM")
    assert split_icd("") == (None, None)


def run_fixture(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(f"""source = "eicu_demo"
[paths]
source_dir = "{EICU.as_posix()}"
vocab_dirs = ["{(FIX / 'mimic' / 'vocab').as_posix()}"]
output_dir = "out"
report_dir = "reports"
[etl]
chunksize = 2
[visit_concept]
inpatient = 9201
""", encoding="utf-8")
    cfg = load_config(p)
    return cfg, run(cfg)


def test_end_to_end_eicu(tmp_path):
    cfg, s = run_fixture(tmp_path)
    out = cfg["paths"]["output_dir"] / "parquet"
    # 나이가 빈 900-003 은 출생연도를 몰라 뺀다. 그 사람의 진단 1행은 dropped 로 남는다.
    assert s["rows"] == {"person": 2, "observation_period": 2, "visit_occurrence": 2,
                         "condition_occurrence": 4, "drug_exposure": 2, "procedure_occurrence": 0,
                         "measurement": 2, "observation": 0, "device_exposure": 0, "death": 1,
                         "cdm_source": 1}
    assert s["sources"]["diagnosis"]["dropped"] == 1

    person = pd.read_parquet(out / "person.parquet")
    assert person[["person_source_value", "year_of_birth"]].values.tolist() == [
        ["900-001", 1925], ["900-002", 1964]]                 # '> 89' 는 90 으로

    # 병원 입원 = 퇴원 연도 1월 1일 + 입원 시각. ICU 입실 두 번은 한 방문으로 묶인다.
    v = pd.read_parquet(out / "visit_occurrence.parquet").sort_values("visit_start_datetime")
    assert v.visit_start_datetime.astype(str).tolist() == ["2014-01-01 23:00:00", "2015-01-01 08:00:00"]
    assert v.visit_end_datetime.astype(str).tolist() == ["2014-01-02 23:00:00", "2015-01-03 09:00:00"]
    assert pd.read_parquet(out / "death.parquet").death_date.astype(str).tolist() == ["2014-01-02"]

    co = pd.read_parquet(out / "condition_occurrence.parquet").sort_values("condition_start_datetime")
    assert co[["condition_source_value", "condition_concept_id"]].values.tolist() == [
        ["413.9", 3001],                       # ICD9CM → SNOMED
        ["general|unknown", 0],                # 코드 없는 진단은 문자열만
        ["I10", 3003],                         # '401.9, I10' 에서 ICD10 만
        ["E849.7", 0],                         # 용어에 있지만 표준 매핑 없음
    ]
    # 취소된 처방은 빼고, 약 이름이 없으면 HICL 번호를 남긴다
    assert sorted(pd.read_parquet(out / "drug_exposure.parquet").drug_source_value) == [
        "FAKE DRUG A 81 MG TAB", "HICL 555"]

    res = run_qc(cfg["paths"]["output_dir"] / "cdm.duckdb", tmp_path / "qc.md")
    assert [r for r in res if r["status"] == "FAIL"] == []
