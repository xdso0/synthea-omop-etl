import pandas as pd

from omop_cdm_etl.builders import (build_death, build_events, build_person, build_visits)
from omop_cdm_etl.schema import TABLES
from conftest import read

VISITS = {"ambulatory": 9202, "inpatient": 9201}


def rows(df, *cols):
    return [tuple(None if pd.isna(v) else v for v in r) for r in df[list(cols)].itertuples(index=False)]


def test_person_and_death(ids):
    person_ids, _ = ids
    p = build_person(read("patients"), person_ids)
    assert list(p.columns) == [c for c, _, _ in TABLES["person"]]
    assert rows(p, "person_id", "gender_concept_id", "year_of_birth", "month_of_birth", "day_of_birth",
                "race_concept_id", "ethnicity_concept_id", "person_source_value") == [
        (1, 8507, 1980, 1, 2, 8527, 38003564, "p-aaa"),
        (2, 8532, 1990, 5, 6, 8515, 38003563, "p-bbb"),
    ]
    d = build_death(read("patients"), person_ids)
    assert rows(d, "person_id", "death_date", "death_type_concept_id") == [
        (2, pd.Timestamp("2020-01-01"), 32817)]


def test_visits_class_mapping_and_missing_stop(ids):
    v = build_visits(read("encounters"), *ids, VISITS)
    assert rows(v, "visit_occurrence_id", "person_id", "visit_concept_id", "visit_source_value") == [
        (1, 1, 9202, "ambulatory"), (2, 1, 9201, "inpatient"),
        (3, 2, 0, "home"),  # 설정에 없는 class → 0, 원래 값은 남는다
        (4, 2, 0, "wellness"),
    ]
    home = v.iloc[2]
    assert home.visit_end_datetime == home.visit_start_datetime == pd.Timestamp("2019-06-01 09:00")
    assert home.visit_start_date == pd.Timestamp("2019-06-01")  # DATE 컬럼은 시각을 뗀다


def test_conditions_mapping_routing_and_unmapped(vocab, ids):
    out, ev = build_events(read("conditions"), "conditions", vocab, *ids)
    co = out["condition_occurrence"]
    assert rows(co, "condition_source_value", "condition_concept_id", "condition_source_concept_id") == [
        ("44054006", 1001, 1001),   # 표준 concept 은 자기 자신
        ("15777000", 1003, 1002),   # 비표준 → Maps to
        ("11111111", 0, 1012),      # Maps to 가 폐기(D)됨 → 미매핑. 원본 concept 은 남긴다
        ("99999999", 0, 0),         # vocab 에 없음
    ]
    # 표준 도메인이 Observation 인 조건은 observation 테이블로 간다
    assert rows(out["observation"], "observation_concept_id", "observation_source_value",
                "observation_date", "visit_occurrence_id") == [
        (1004, "160903007", pd.Timestamp("2010-01-01"), 1)]
    assert co.condition_end_date.iloc[1] == pd.Timestamp("2011-03-01")
    assert co.condition_end_date.iloc[0] is pd.NaT or pd.isna(co.condition_end_date.iloc[0])
    assert co.condition_type_concept_id.eq(32817).all()
    assert ev.kept.all() and len(ev) == 5


def test_drug_end_date_rules(vocab, ids):
    out, _ = build_events(read("medications"), "medications", vocab, *ids)
    d = out["drug_exposure"]
    assert rows(d, "drug_concept_id", "drug_exposure_start_date", "drug_exposure_end_date",
                "verbatim_end_date") == [
        (1005, pd.Timestamp("2011-03-01"), pd.Timestamp("2011-03-01"), None),  # STOP 없음 → 시작일
        (1005, pd.Timestamp("2011-03-03"), pd.Timestamp("2011-03-03"),       # STOP < START → 시작일
         pd.Timestamp("2011-03-01")),                                       # 원본은 verbatim 에
    ]
    imm, _ = build_events(read("immunizations"), "immunizations", vocab, *ids)
    assert rows(imm["drug_exposure"], "person_id", "drug_concept_id", "drug_source_value") == [
        (2, 1006, "140")]


def test_procedures_routing_to_measurement_and_device(vocab, ids):
    out, _ = build_events(read("procedures"), "procedures", vocab, *ids)
    assert rows(out["measurement"], "measurement_concept_id", "measurement_source_value") == [
        (1013, "43396009")]  # SNOMED 시술이지만 표준 도메인이 Measurement
    # Face mask 는 표준 도메인이 Device 라 device_exposure 로 간다
    assert rows(out["device_exposure"], "device_concept_id", "device_source_value",
                "device_exposure_start_date", "device_exposure_end_date") == [
        (1011, "261352009", pd.Timestamp("2019-06-01"), pd.Timestamp("2019-06-01"))]  # DATE 열이라 시각은 잘린다
    assert rows(out["procedure_occurrence"], "procedure_concept_id", "procedure_source_value") == [
        (1010, "127783003")]


def test_observations_numeric_text_and_units(vocab, ids):
    out, ev = build_events(read("observations"), "observations", vocab, *ids)
    assert rows(out["measurement"], "measurement_concept_id", "value_as_number", "unit_concept_id",
                "unit_source_value", "measurement_source_value") == [
        (1007, 180.5, 1009, "cm", "8302-2"),
    ]
    assert rows(out["observation"], "observation_concept_id", "value_as_number", "value_as_string",
                "unit_concept_id", "observation_source_value") == [
        (1008, None, "Never smoked tobacco (finding)", None, "72166-2"),
        (0, None, "Some answer", None, "XYZ-1"),  # 미매핑 text → observation
    ]
    # 사망원인은 death 로, Synthea 계산 지표(QALY 등)는 CDM 에 넣지 않고 이유를 남긴다
    assert rows(ev[ev.excluded.notna()], "code", "excluded", "kept") == [
        ("QALY", "synthea_metric", False), ("69453-9", "cause_of_death", False)]


def test_cause_of_death_goes_to_death(vocab, ids):
    out, _ = build_events(read("observations"), "observations", vocab, *ids)
    # 원본은 SNOMED 이름 글자뿐이다. 꼬리표 '(disorder)' 를 떼고 유효한 SNOMED 이름과 맞춘다.
    # 같은 이름의 폐기 concept(1015)은 후보에서 뺀다.
    assert rows(out["death_cause"], "person_id", "cause_date", "cause_source_value",
                "cause_concept_id", "cause_source_concept_id") == [
        (2, pd.Timestamp("2020-01-03"), "Overdose", 1014, 1014)]


def test_rows_without_known_person_are_dropped_not_lost(vocab, ids):
    chunk = read("conditions")
    chunk.loc[0, "PATIENT"] = "p-unknown"
    out, ev = build_events(chunk, "conditions", vocab, *ids)
    assert (~ev.kept).sum() == 1  # 보고서에 dropped 로 잡힌다
    assert len(out["condition_occurrence"]) + len(out["observation"]) == 4


def test_extra_mapping_outside_our_tables_is_dropped():
    # 백혈병 ICD 코드처럼 Condition 과 Episode(관해·진행) 둘로 매핑되면 Condition 하나만 남긴다.
    # Episode 하나뿐이면 버리지 않고 기본 테이블에 둔다(QC 가 도메인 불일치로 드러낸다).
    from omop_cdm_etl.builders import map_codes
    lookup = pd.DataFrame({"vocabulary_id": ["ICD10CM", "ICD10CM", "ICD10CM"],
                           "concept_code": ["C91.11", "C91.11", "Z99.9"],
                           "source_concept_id": [1, 1, 2], "concept_id": [10, 20, 30],
                           "domain_id": ["Condition", "Episode", "Episode"]})
    ev = pd.DataFrame({"vocabulary_id": "ICD10CM", "code": ["C91.11", "Z99.9", "X"],
                       "default_domain": "Condition"})
    out = map_codes(ev, lookup)
    assert out[["code", "concept_id", "domain"]].values.tolist() == [
        ["C91.11", 10, "Condition"], ["Z99.9", 30, "Condition"], ["X", 0, "Condition"]]
