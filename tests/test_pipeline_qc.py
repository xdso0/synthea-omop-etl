import duckdb
import pandas as pd

from omop_cdm_etl.etl import load_config, run
from omop_cdm_etl.qc import run_qc
from omop_cdm_etl.schema import TABLES, ddl


def snapshot(db):
    con = duckdb.connect(str(db), read_only=True)
    snap = {t: con.execute(f"SELECT * FROM {t} ORDER BY ALL").df() for t in TABLES}
    con.close()
    return snap


def test_end_to_end_and_qc(config):
    cfg = load_config(config)
    summary = run(cfg)
    out, rep = cfg["paths"]["output_dir"], cfg["paths"]["report_dir"]
    assert summary["rows"] == {
        "person": 2, "observation_period": 2, "visit_occurrence": 4,
        "condition_occurrence": 4, "drug_exposure": 3, "procedure_occurrence": 1, "device_exposure": 1,
        "measurement": 2, "observation": 3, "death": 1, "cdm_source": 1}
    assert summary["cdm_version"] == "v5.5.0"

    src = pd.read_parquet(out / "parquet" / "cdm_source.parquet")
    assert src[["cdm_version", "cdm_version_concept_id", "cdm_source_abbreviation"]].values.tolist() == [
        ["v5.5.0", 902984, "Synthea"]]
    assert src.vocabulary_version[0] == "unknown"  # fixture 용어에는 VOCABULARY.csv 가 없다

    # v5.4 부터 생긴 procedure_end_date 를 원본 STOP 으로 채운다
    proc = pd.read_parquet(out / "parquet" / "procedure_occurrence.parquet")
    assert proc.procedure_end_date.notna().all()
    assert "admitted_from_source_value" in pd.read_parquet(out / "parquet" / "visit_occurrence.parquet")
    assert (out / "parquet" / "measurement.parquet").exists()
    assert not (out / "staging").exists()

    # observation_period: 사람마다 첫 이벤트~마지막 이벤트(조건 종료일 포함)
    op = pd.read_parquet(out / "parquet" / "observation_period.parquet")
    assert op[["person_id", "observation_period_start_date", "observation_period_end_date"]] \
        .astype(str).values.tolist() == [["1", "2010-01-01", "2011-03-04"],
                                         ["2", "2019-06-01", "2020-01-03"]]

    # 미매핑 보고서
    um = pd.read_csv(rep / "unmapped_codes.csv", dtype=str)
    assert set(um.code) == {"11111111", "99999999", "XYZ-1"}  # 뺀 행(QALY, 사망원인)은 미매핑이 아니다
    assert summary["sources"]["observations"]["excluded"] == {"cause_of_death": 1, "synthea_metric": 1}

    death = pd.read_parquet(out / "parquet" / "death.parquet")
    assert death[["person_id", "cause_concept_id", "cause_source_value"]].values.tolist() == [
        [2, 1014, "Overdose"]]

    # 남는 FAIL 은 사망 후 방문 하나뿐이다. Synthea 는 사망 며칠 뒤 사망진단 방문(e-4)을 만든다.
    # 방문 자체는 원본에 있는 사실이라 지우지 않고 FAIL 로 드러낸다.
    results = run_qc(out / "cdm.duckdb", rep / "qc_report.md")
    fails = {(r["check"], r["table"], r["n_fail"]) for r in results if r["status"] == "FAIL"}
    assert fails == {("after_death", "visit_occurrence", 1)}
    assert any(r["check"] == "domain_conformance:device_concept_id" and r["status"] == "PASS" for r in results)
    assert (rep / "qc_report.md").read_text(encoding="utf-8").startswith("# QC 보고서")


def test_rerun_and_chunksize_give_identical_ids(config):
    cfg = load_config(config)
    run(cfg)
    db = cfg["paths"]["output_dir"] / "cdm.duckdb"
    first = snapshot(db)
    cfg["etl"]["chunksize"] = 1000  # 한 번에 읽기 + 기존 id 대응표 재사용
    run(cfg)
    second = snapshot(db)
    for t in TABLES:
        pd.testing.assert_frame_equal(first[t], second[t], obj=t)


def test_qc_catches_broken_rows(tmp_path):
    db = tmp_path / "bad.duckdb"
    con = duckdb.connect(str(db))
    con.execute(ddl(constraints=False))
    con.execute("CREATE TABLE concept (concept_id INTEGER, domain_id VARCHAR, standard_concept VARCHAR)")
    con.execute("INSERT INTO concept VALUES (1001, 'Condition', 'S'), (1004, 'Observation', 'S'),"
                " (1002, 'Condition', NULL)")
    con.execute("INSERT INTO person (person_id, gender_concept_id, year_of_birth, race_concept_id, "
                "ethnicity_concept_id) VALUES (1, 8507, 1980, 0, 0)")
    con.execute("INSERT INTO death (person_id, death_date, death_type_concept_id) "
                "VALUES (1, DATE '2015-01-01', 32817)")
    con.execute("INSERT INTO observation_period VALUES (1, 1, DATE '2010-01-01', DATE '2015-01-01', 32817)")
    con.execute("""INSERT INTO condition_occurrence (condition_occurrence_id, person_id,
        condition_concept_id, condition_start_date, condition_end_date, condition_type_concept_id,
        visit_occurrence_id) VALUES
        (1, 1, 1001, DATE '2012-01-01', DATE '2011-01-01', 32817, NULL),  -- 종료 < 시작
        (1, 1, 1004, DATE '2016-01-01', NULL, 32817, NULL),               -- PK 중복, 도메인 틀림, 사망 후, 관찰기간 밖
        (3, 9, 1002, DATE '2012-01-01', NULL, NULL, 77)                   -- 없는 사람·방문, 필수값 NULL, 비표준
    """)
    con.close()
    res = {(r["check"], r["table"]): r for r in run_qc(db, tmp_path / "qc.md")}
    co = "condition_occurrence"
    expected = {"pk_unique": 1, "end_after_start": 1, "domain_conformance:condition_concept_id": 1,
                "standard_concept:condition_concept_id": 1, "after_death": 1, "fk_person": 1,
                "fk_visit": 1, "required_not_null": 1,
                "outside_observation_period": 2}  # 2016년 행 + 관찰기간이 아예 없는 9번 사람
    for check, n in expected.items():
        assert (res[(check, co)]["status"], res[(check, co)]["n_fail"]) == ("FAIL", n), check
    assert res[("pk_unique", "person")]["status"] == "PASS"
