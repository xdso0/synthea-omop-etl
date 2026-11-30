"""CDM DuckDB 에 대한 품질 검사. 어느 DuckDB CDM 에나 돌릴 수 있게 SQL 로만 짰다.

상태: PASS(실패 0행) / FAIL(1행 이상) / INFO(판정 없이 수치만: 매핑률, vocab 에 없는 concept)
허용 오차는 두지 않았다. 몇 건이라도 걸리면 FAIL 로 보이게 했다.
"""
from pathlib import Path

import duckdb

from .schema import EVENT_TABLES, PRIMARY_KEY, TABLES

# (테이블, concept 컬럼) → 와야 하는 domain_id
CONCEPT_DOMAIN = {
    ("person", "gender_concept_id"): "Gender",
    ("person", "race_concept_id"): "Race",
    ("person", "ethnicity_concept_id"): "Ethnicity",
    ("visit_occurrence", "visit_concept_id"): "Visit",
    ("condition_occurrence", "condition_concept_id"): "Condition",
    ("drug_exposure", "drug_concept_id"): "Drug",
    ("procedure_occurrence", "procedure_concept_id"): "Procedure",
    ("measurement", "measurement_concept_id"): "Measurement",
    ("observation", "observation_concept_id"): "Observation",
    ("device_exposure", "device_concept_id"): "Device",
    ("measurement", "unit_concept_id"): "Unit",
    ("observation", "unit_concept_id"): "Unit",
}
# 날짜를 가진 테이블: (시작일, 종료일)
DATED = {t: (s, e) for t, (_, s, e) in EVENT_TABLES.items()}
DATED["visit_occurrence"] = ("visit_start_date", "visit_end_date")


def checks():
    """(검사명, 테이블, 실패 행 수를 세는 SQL, 판정 여부)"""
    out = []
    for t, cols in TABLES.items():
        names = [c for c, _, _ in cols]
        pk = PRIMARY_KEY[t]
        out.append(("pk_unique", t, f"SELECT count(*) - count(DISTINCT {pk}) FROM {t}", True))
        req = " OR ".join(f"{c} IS NULL" for c, _, nn in cols if nn)
        out.append(("required_not_null", t, f"SELECT count(*) FROM {t} WHERE {req}", True))
        if t != "person" and "person_id" in names:
            out.append(("fk_person", t, f"SELECT count(*) FROM {t} x WHERE NOT EXISTS "
                        f"(SELECT 1 FROM person p WHERE p.person_id = x.person_id)", True))
        if "visit_occurrence_id" in names and t != "visit_occurrence":
            out.append(("fk_visit", t, f"SELECT count(*) FROM {t} x WHERE x.visit_occurrence_id "
                        f"IS NOT NULL AND NOT EXISTS (SELECT 1 FROM visit_occurrence v "
                        f"WHERE v.visit_occurrence_id = x.visit_occurrence_id)", True))
            out.append(("visit_same_person", t, f"SELECT count(*) FROM {t} x JOIN visit_occurrence v "
                        f"USING (visit_occurrence_id) WHERE v.person_id <> x.person_id", True))
    for (t, col), dom in CONCEPT_DOMAIN.items():
        j = f"FROM {t} x JOIN concept c ON c.concept_id = x.{col} WHERE x.{col} <> 0"
        out.append((f"domain_conformance:{col}", t, f"SELECT count(*) {j} AND c.domain_id <> '{dom}'", True))
        out.append((f"standard_concept:{col}", t,
                    f"SELECT count(*) {j} AND coalesce(c.standard_concept, '') <> 'S'", True))
        out.append((f"concept_not_in_vocab:{col}", t, f"SELECT count(*) FROM {t} x WHERE x.{col} <> 0 "
                    f"AND NOT EXISTS (SELECT 1 FROM concept c WHERE c.concept_id = x.{col})", False))
    for t, (s, e) in {**DATED, "observation_period": (
            "observation_period_start_date", "observation_period_end_date")}.items():
        if e:
            out.append(("end_after_start", t, f"SELECT count(*) FROM {t} WHERE {e} < {s}", True))
    for t, (s, _) in DATED.items():
        out.append(("after_death", t, f"SELECT count(*) FROM {t} x JOIN death d USING (person_id) "
                    f"WHERE x.{s} > d.death_date", True))
        out.append(("before_birth", t, f"SELECT count(*) FROM {t} x JOIN person p USING (person_id) "
                    f"WHERE x.{s} < coalesce(CAST(p.birth_datetime AS DATE), "
                    f"make_date(p.year_of_birth, 1, 1))", True))
        out.append(("outside_observation_period", t, f"SELECT count(*) FROM {t} x WHERE NOT EXISTS "
                    f"(SELECT 1 FROM observation_period o WHERE o.person_id = x.person_id AND x.{s} "
                    f"BETWEEN o.observation_period_start_date AND o.observation_period_end_date)", True))
    out.append(("one_row", "cdm_source", "SELECT abs(count(*) - 1) FROM cdm_source", True))
    for t, (p, _, _) in {**EVENT_TABLES, "visit_occurrence": ("visit", None, None)}.items():
        out.append(("unmapped_concept_0", t, f"SELECT count(*) FROM {t} WHERE {p}_concept_id = 0", False))
    return out


def run_qc(db_path, report_path):
    con = duckdb.connect(str(db_path), read_only=True)
    results = []
    for name, table, sql, gate in checks():
        n_fail = con.execute(sql).fetchone()[0]
        total = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        status = ("PASS" if n_fail == 0 else "FAIL") if gate else "INFO"
        results.append(dict(check=name, table=table, n_fail=n_fail, total=total, status=status))
    con.close()
    write_report(results, Path(report_path))
    return results


def write_report(results, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    n = {s: sum(r["status"] == s for r in results) for s in ("PASS", "FAIL", "INFO")}
    lines = ["# QC 보고서", "",
             f"판정 검사 {n['PASS'] + n['FAIL']}개 중 PASS {n['PASS']}, FAIL {n['FAIL']}. "
             f"참고 수치(INFO) {n['INFO']}개.", "",
             "## 매핑률 (concept_id ≠ 0 인 행의 비율)", "",
             "| 테이블 | 전체 행 | 매핑된 행 | 매핑률 |", "|---|---:|---:|---:|"]
    for r in results:
        if r["check"] == "unmapped_concept_0":
            ok = r["total"] - r["n_fail"]
            lines.append(f"| {r['table']} | {r['total']:,} | {ok:,} | {pct(ok, r['total'])} |")
    lines += ["", "## 전체 검사", "", "| 상태 | 검사 | 테이블 | 걸린 행 | 전체 행 | 비율 |",
              "|---|---|---|---:|---:|---:|"]
    for r in sorted(results, key=lambda r: ({"FAIL": 0, "INFO": 1, "PASS": 2}[r["status"]], r["check"])):
        lines.append(f"| {r['status']} | {r['check']} | {r['table']} | {r['n_fail']:,} | "
                     f"{r['total']:,} | {pct(r['n_fail'], r['total'])} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def pct(a, b):
    return f"{100 * a / b:.1f}%" if b else "-"
