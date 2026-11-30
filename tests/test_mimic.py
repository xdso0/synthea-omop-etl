"""MIMIC-IV demo 어댑터. fixture 는 손으로 만든 가짜 값이다(실제 MIMIC 행 아님)."""
import pandas as pd

from omop_cdm_etl.builders import route_events
from omop_cdm_etl.etl import load_config, run
from omop_cdm_etl.ids import IdMap
from omop_cdm_etl.mimic import frames, icd_dot, ndc_code
from omop_cdm_etl.qc import run_qc
from omop_cdm_etl.vocab import load_vocab
from conftest import FIX
from test_builders import rows

MIMIC = FIX / "mimic"
VOCABS = ["ICD9CM", "ICD10CM", "ICD9Proc", "ICD10PCS", "NDC", "UCUM", "Gender", "Visit"]
VISITS = {"inpatient": 9201, "er_inpatient": 262}


def test_icd_dot_follows_vocabulary_format():
    cases = [("4139", "ICD9CM", "413.9"), ("V707", "ICD9CM", "V70.7"), ("E8497", "ICD9CM", "E849.7"),
             ("E870", "ICD9CM", "E870"), ("401", "ICD9CM", "401"), ("4139  ", "ICD9CM", "413.9"),
             ("I10", "ICD10CM", "I10"), ("F10229", "ICD10CM", "F10.229"), ("S240XXA", "ICD10CM", "S24.0XXA"),
             ("3961", "ICD9Proc", "39.61"), ("0BH18EZ", "ICD10PCS", "0BH18EZ")]
    assert [icd_dot(c, v) for c, v, _ in cases] == [want for _, _, want in cases]


def test_ndc_zero_and_malformed_are_missing():
    s = ndc_code(pd.Series(["00002751001", "0", "", "00000000000", "1234", " 61553005148 "]))
    assert s.tolist()[:1] == ["00002751001"] and s.tolist()[-1] == "61553005148"
    assert s.iloc[1:5].isna().all()


def test_vocab_filter_keeps_map_targets_and_mixed_header_case():
    v = load_vocab([MIMIC / "vocab"], VOCABS)
    ids = set(v.concepts.concept_id)
    assert {3001, 3006} <= ids   # SNOMED, RxNorm 은 필터에 없지만 'Maps to' 대상이라 들어온다
    assert 4000 not in ids       # LOINC 는 걸러진다
    # 소문자 헤더(Synthea fixture)와 대문자 헤더(이 fixture) 폴더를 같이 읽어도 컬럼이 섞이지 않는다
    both = load_vocab([FIX / "vocab", MIMIC / "vocab"]).lookup.set_index(["vocabulary_id", "concept_code"])
    assert both.loc[("ICD9CM", "413.9"), "concept_id"] == 3001
    assert both.loc[("SNOMED", "15777000"), "concept_id"] == 1003


def collect(tmp_path):
    cfg = {"etl": {"chunksize": 2}, "visit_concept": VISITS}
    out = {}
    for kind, df in frames(MIMIC, cfg, IdMap(tmp_path / "p.csv"), IdMap(tmp_path / "v.csv")):
        out.setdefault(kind, []).append(df)
    return {k: pd.concat(v, ignore_index=True) for k, v in out.items()}


def test_person_death_visit(tmp_path):
    f = collect(tmp_path)
    assert rows(f["person"], "person_id", "gender_concept_id", "year_of_birth", "month_of_birth",
                "race_concept_id", "ethnicity_concept_id", "race_source_value") == [
        (1, 8532, 2110, None, 8527, 0, "WHITE"),  # 첫 입원의 race (두 번째 입원은 UNKNOWN)
        (2, 8507, 2090, None, 0, 38003563, "HISPANIC/LATINO - PUERTO RICAN"),
        (3, 8507, 2115, None, 8516, 0, "BLACK/AFRICAN AMERICAN"),
    ]
    # 1002 는 dod, 1003 은 dod 가 비어 있어 원내 사망 시각(deathtime)
    assert rows(f["death"], "person_id", "death_date") == [
        (2, pd.Timestamp("2161-05-02")), (3, pd.Timestamp("2170-07-02"))]
    assert rows(f["visit_occurrence"], "person_id", "visit_concept_id", "visit_start_datetime",
                "visit_source_value", "admitted_from_source_value") == [
        (1, 9201, pd.Timestamp("2150-03-01 10:00"), "ELECTIVE", "PHYSICIAN REFERRAL"),
        (1, 9201, pd.Timestamp("2150-01-10 10:00"), "URGENT", "TRANSFER FROM HOSPITAL"),
        (2, 262, pd.Timestamp("2161-04-01 06:30"), "EW EMER.", "EMERGENCY ROOM"),  # 응급실 등록이 먼저
        (3, 262, pd.Timestamp("2170-07-01 12:00"), "EW EMER.", "EMERGENCY ROOM"),  # 입원이 먼저
    ]


def test_events_mapping_routing_and_source_values(tmp_path):
    ev = collect(tmp_path)["events"]
    out, ev = route_events(ev, load_vocab([MIMIC / "vocab"], VOCABS))
    assert rows(out["condition_occurrence"], "condition_concept_id", "condition_source_value",
                "condition_source_concept_id", "condition_start_datetime", "condition_end_datetime") == [
        (3001, "4139", 2001, pd.Timestamp("2150-01-10 10:00"), pd.Timestamp("2150-01-15 12:00")),
        (3003, "I10", 2003, pd.Timestamp("2161-04-01 08:00"), pd.Timestamp("2161-04-03 09:00")),
        (0, "E8497", 2004, pd.Timestamp("2161-04-01 08:00"), pd.Timestamp("2161-04-03 09:00")),
    ]
    # 진단이지만 표준 도메인이 Observation → observation 테이블
    assert rows(out["observation"], "observation_concept_id", "observation_source_value") == [(3002, "V707")]
    assert rows(out["procedure_occurrence"], "procedure_concept_id", "procedure_source_value") == [
        (2005, "3961"), (2006, "0BH18EZ")]
    assert rows(out["drug_exposure"], "drug_concept_id", "drug_source_value", "drug_source_concept_id",
                "drug_exposure_end_datetime") == [
        (3006, "00000000011", 2007, pd.Timestamp("2150-01-12 12:00")),
        (0, "Sodium Chloride 0.9% Flush", 0, pd.Timestamp("2150-01-11 08:00")),  # NDC '0' → 약 이름
        (0, "Fakedrug B", 0, pd.Timestamp("2161-04-01 09:00")),  # NDC 없음, 종료 < 시작 → 시작
    ]
    assert rows(out["measurement"], "measurement_concept_id", "measurement_source_value", "value_as_number",
                "value_source_value", "unit_concept_id", "visit_occurrence_id") == [
        (0, "50912|Creatinine", 1.1, "1.1", 3009, 2),
        (0, "50971|Potassium", 4.2, "4.2", 0, None),  # hadm_id 없는 외래 검사, 모르는 단위
        (0, "51001|Fake Text Test", None, "NEG", None, 3),
    ]
    assert ev.kept.all()


def test_end_to_end_mimic_config(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(f"""source = "mimic_demo"
[paths]
source_dir = "{MIMIC.as_posix()}"
vocab_dirs = ["{(MIMIC / 'vocab').as_posix()}"]
output_dir = "out"
report_dir = "reports"
[etl]
chunksize = 2
vocabularies = {VOCABS!r}
[visit_concept]
inpatient = 9201
er_inpatient = 262
""".replace("'", '"'), encoding="utf-8")
    cfg = load_config(p)
    s = run(cfg)
    assert s["source"] == "mimic_demo"
    assert s["rows"] == {"person": 3, "observation_period": 3, "visit_occurrence": 4,
                         "condition_occurrence": 3, "drug_exposure": 3, "procedure_occurrence": 2,
                         "measurement": 3, "observation": 1, "device_exposure": 0, "death": 2, "cdm_source": 1}
    assert s["sources"]["prescriptions"]["distinct_codes"] == 3  # 코드 없는 두 행은 약 이름으로 센다
    res = run_qc(cfg["paths"]["output_dir"] / "cdm.duckdb", tmp_path / "qc.md")
    assert [r for r in res if r["status"] == "FAIL"] == []
