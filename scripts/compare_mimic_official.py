"""이 ETL 로 만든 MIMIC-IV demo CDM 과 PhysioNet 의 공식 OMOP 판(MIMIC-IV demo data in the OMOP CDM)을 비교한다.

    python scripts/compare_mimic_official.py --mine output/mimic_demo_v1/cdm.duckdb \
        --official data/mimic_demo_omop [--out output/compare_mimic_v1.md]

--official 은 공식 판의 1_omop_data_csv 폴더(person.csv, visit_occurrence.csv ...).
결과는 마크다운 표. 데이터는 읽기만 하고 아무것도 쓰지 않는다(--out 을 주면 그 파일만).

공식 판은 hosp 말고도 ICU 테이블(chartevents, procedureevents 등)을 넣었다. 그래서 같은 원본에서
온 행끼리 비교하려고 type_concept_id 로 부분집합을 잡는다(아래 SUBSET). 이 선택은 공식 판의
테이블을 들여다보고 정한 것이다: 진단·ICD 시술 = 32821 (EHR billing record), 검사 = 32856 (Lab).
"""
import argparse
import sys
from pathlib import Path

import duckdb

# 테이블 → (접두어, 공식 판에서 같은 원본으로 보는 type_concept_id. None 이면 전체)
SUBSET = {
    "condition_occurrence": ("condition", "32821"),
    "procedure_occurrence": ("procedure", "32821"),
    "drug_exposure": ("drug", None),
    "measurement": ("measurement", "32856"),
    "observation": ("observation", "32821"),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mine", required=True, help="이 ETL 의 cdm.duckdb")
    ap.add_argument("--official", required=True, help="공식 판 1_omop_data_csv 폴더")
    ap.add_argument("--out")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    con = duckdb.connect()
    con.execute(f"ATTACH '{Path(a.mine).as_posix()}' AS m (READ_ONLY)")
    for t in ["person", "death", "visit_occurrence", "observation_period", *SUBSET]:
        # 공식 판 CSV 는 타입 추론이 중간에 깨지고(source_value 에 숫자·문자가 섞임) 코드 뒤에 공백이 붙어 있다
        con.execute(f"CREATE VIEW o_{t} AS SELECT * FROM read_csv("
                    f"'{(Path(a.official) / f'{t}.csv').as_posix()}', all_varchar=true)")
    q = lambda sql: con.execute(sql).fetchall()
    one = lambda sql: q(sql)[0][0]
    lines = [f"# 공식 OMOP 판과 비교", "", f"- 내 CDM: `{Path(a.mine).name}` ({Path(a.mine).parent.name})", ""]

    lines += ["## 사람·사망·방문", "", "| 항목 | 이 ETL | 공식 판 |", "|---|---:|---:|"]
    for t in ["person", "death", "visit_occurrence", "observation_period"]:
        lines.append(f"| {t} 행 수 | {one(f'SELECT count(*) FROM m.{t}'):,} | "
                     f"{one(f'SELECT count(*) FROM o_{t}'):,} |")
    both = one("SELECT count(*) FROM m.person p JOIN o_person o ON o.person_source_value = p.person_source_value")
    yob = one("SELECT count(*) FROM m.person p JOIN o_person o ON o.person_source_value = p.person_source_value "
              "WHERE CAST(o.year_of_birth AS INT) = p.year_of_birth")
    sex = one("SELECT count(*) FROM m.person p JOIN o_person o ON o.person_source_value = p.person_source_value "
              "WHERE CAST(o.gender_concept_id AS INT) = p.gender_concept_id")
    dd = one("SELECT count(*) FROM m.death d JOIN m.person p USING (person_id) JOIN o_person op "
             "ON op.person_source_value = p.person_source_value JOIN o_death od ON od.person_id = op.person_id "
             "WHERE CAST(od.death_date AS DATE) = d.death_date")
    lines += [f"| subject_id 로 맞춘 사람 | {both:,} | |",
              f"| └ year_of_birth 같음 | {yob:,} | |", f"| └ 성별 같음 | {sex:,} | |",
              f"| 사망일까지 같은 사람 | {dd:,} | |", ""]
    lines += ["방문 concept 분포", "", "| visit_concept_id | 이 ETL | 공식 판 |", "|---|---:|---:|"]
    vm = dict(q("SELECT visit_concept_id, count(*) FROM m.visit_occurrence GROUP BY 1"))
    vo = dict(q("SELECT CAST(visit_concept_id AS INT), count(*) FROM o_visit_occurrence GROUP BY 1"))
    for c in sorted(set(vm) | set(vo)):
        lines.append(f"| {c} | {vm.get(c, 0):,} | {vo.get(c, 0):,} |")

    lines += ["", "## 이벤트 테이블", "",
              "공식 판 '같은 원본' 은 위 SUBSET 의 type_concept_id 로 거른 행. "
              "겹침은 concept_id ≠ 0 인 것만 본다.", "",
              "| 테이블 | 이 ETL 행 | 공식 전체 | 공식 같은 원본 | 매핑률(나/공식) | "
              "concept 수(나/공식) | Jaccard | 내 행 중 공식에도 있는 concept | source_value Jaccard | "
              "같은 source_value → 같은 concept |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for t, (p, typ) in SUBSET.items():
        where = f"WHERE {p}_type_concept_id = '{typ}'" if typ else ""
        con.execute(f"CREATE OR REPLACE TEMP VIEW o AS SELECT CAST({p}_concept_id AS BIGINT) AS c, "
                    f"trim({p}_source_value) AS sv FROM o_{t} {where}")
        # 검사는 source_value 를 'itemid|label' 로 두었으니 itemid 만 떼서 비교한다
        con.execute(f"CREATE OR REPLACE TEMP VIEW me AS SELECT CAST({p}_concept_id AS BIGINT) AS c, "
                    f"split_part({p}_source_value, '|', 1) AS sv FROM m.{t}")
        n_me, n_all, n_o = one("SELECT count(*) FROM me"), one(f"SELECT count(*) FROM o_{t}"), one("SELECT count(*) FROM o")
        map_me = one("SELECT avg((c <> 0)::INT) FROM me")
        map_o = one("SELECT avg((c <> 0)::INT) FROM o")
        cm, co = one("SELECT count(DISTINCT c) FROM me WHERE c <> 0"), one("SELECT count(DISTINCT c) FROM o WHERE c <> 0")
        inter = one("SELECT count(*) FROM (SELECT c FROM me WHERE c <> 0 INTERSECT SELECT c FROM o WHERE c <> 0)")
        rows_in = one("SELECT avg((c IN (SELECT c FROM o))::INT) FROM me WHERE c <> 0")
        sv_i = one("SELECT count(*) FROM (SELECT sv FROM me INTERSECT SELECT sv FROM o)")
        sv_u = one("SELECT count(*) FROM (SELECT sv FROM me UNION SELECT sv FROM o)")
        jac = inter / (cm + co - inter) if cm + co - inter else 0
        # 양쪽에 다 있는 원본 코드에서 매핑 결과(concept 집합)가 같은가. 용어 버전·매핑 규칙 차이만 본다.
        n_sv, same = q("""WITH a AS (SELECT sv, list_sort(list(DISTINCT c)) cs FROM me WHERE c <> 0 GROUP BY sv),
                                b AS (SELECT sv, list_sort(list(DISTINCT c)) cs FROM o WHERE c <> 0 GROUP BY sv)
                           SELECT count(*), sum((a.cs = b.cs)::INT) FROM a JOIN b USING (sv)""")[0]
        lines.append(f"| {t} | {n_me:,} | {n_all:,} | {n_o:,} | {pct(map_me)} / {pct(map_o)} | {cm:,} / {co:,} | "
                     f"{jac:.2f} | {pct(rows_in)} | {sv_i / sv_u if sv_u else 0:.2f} | "
                     f"{f'{same:,} / {n_sv:,}' if n_sv else '-'} |")
    text = "\n".join(lines) + "\n"
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    print(text)


def pct(x):
    return "-" if x is None else f"{100 * x:.1f}%"


if __name__ == "__main__":
    main()
