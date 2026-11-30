"""OMOP 표준 용어(CONCEPT, CONCEPT_RELATIONSHIP) 를 읽어 source code → 표준 concept 조회표를 만든다.

Athena 에서 받은 원본(탭 구분, 따옴표 처리 없음)과 Eunomia 같은 쉼표 CSV 를 둘 다 읽는다.
여러 폴더를 주면 합친다(앞 폴더가 우선).

파일은 DuckDB 가 스트리밍으로 읽고 걸러서 필요한 행만 pandas 로 넘긴다. Athena 전체의
CONCEPT_RELATIONSHIP 는 수 GB 라 통째로 메모리에 올리면 안 된다. `vocabularies` 를 주면
그 용어집의 concept 과, 거기서 'Maps to' 로 가는 대상 concept 만 남긴다.
"""
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pandas as pd

CONCEPT_COLS = ["concept_id", "concept_name", "domain_id", "vocabulary_id",
                "standard_concept", "concept_code", "invalid_reason"]


@dataclass
class Vocab:
    concepts: pd.DataFrame  # CONCEPT_COLS
    lookup: pd.DataFrame    # vocabulary_id, concept_code, source_concept_id, concept_id, domain_id
    units: dict             # UCUM concept_code → concept_id
    versions: dict = field(default_factory=dict)  # VOCABULARY.csv 의 vocabulary_id → vocabulary_version


def _find(folder, name):
    for p in Path(folder).iterdir():
        if p.name.lower() == name.lower():
            return p
    return None


def _csv(path):
    """read_csv 식. 헤더 줄에 탭이 있으면 Athena 형식으로 본다(따옴표를 글자로 취급)."""
    with open(path, encoding="utf-8") as f:
        tab = "\t" in f.readline()
    opts = r", delim='\t', quote='', escape=''" if tab else ""
    return f"read_csv('{Path(path).as_posix()}', header=true, all_varchar=true{opts})"


def load_vocab(folders, vocabularies=None, memory_limit="4GB"):
    con = duckdb.connect()
    con.execute(f"SET memory_limit='{memory_limit}'; SET enable_progress_bar=false")
    # 별칭을 꼭 소문자로 준다. Eunomia 파일 중에는 헤더가 대문자인 것이 있다.
    cols = ", ".join(f"coalesce({c}, '') AS {c}" if c in ("standard_concept", "invalid_reason")
                     else f"CAST({c} AS BIGINT) AS {c}" if c == "concept_id" else f"{c} AS {c}"
                     for c in CONCEPT_COLS)
    vocab_in = ", ".join(f"'{v}'" for v in vocabularies or [])
    concepts, maps, versions = [], [], {}
    for folder in folders:
        voc_path = _find(folder, "VOCABULARY.csv")
        if voc_path:  # 앞 폴더가 우선
            for vid, ver in con.execute(f"SELECT vocabulary_id, vocabulary_version FROM {_csv(voc_path)}").fetchall():
                versions.setdefault(vid, ver or "")
        concept = _csv(_find(folder, "CONCEPT.csv"))
        where = f"WHERE vocabulary_id IN ({vocab_in})" if vocabularies else ""
        con.execute(f"CREATE OR REPLACE TEMP TABLE c AS SELECT {cols} FROM {concept} {where}")
        rel_path = _find(folder, "CONCEPT_RELATIONSHIP.csv")
        if rel_path:
            # 걸러 낸 concept 에서 나가는 매핑만 남긴다. 필터가 없으면 다른 폴더의 concept 을 위해 전부.
            only = "AND CAST(concept_id_1 AS BIGINT) IN (SELECT concept_id FROM c)" if vocabularies else ""
            con.execute(f"""CREATE OR REPLACE TEMP TABLE m AS
                SELECT DISTINCT CAST(concept_id_1 AS BIGINT) AS concept_id_1,
                                CAST(concept_id_2 AS BIGINT) AS concept_id_2
                FROM {_csv(rel_path)}
                WHERE relationship_id = 'Maps to' AND coalesce(invalid_reason, '') = '' {only}""")
            if vocabularies:  # 매핑 대상(SNOMED, RxNorm 등)은 필터에 없어도 가져온다
                con.execute(f"INSERT INTO c SELECT {cols} FROM {concept} WHERE CAST(concept_id AS BIGINT)"
                            f" IN (SELECT concept_id_2 FROM m EXCEPT SELECT concept_id FROM c)")
            maps.append(con.execute("SELECT * FROM m").df())
        concepts.append(con.execute("SELECT * FROM c").df())
    con.close()
    c = pd.concat(concepts, ignore_index=True).drop_duplicates("concept_id")
    maps = (pd.concat(maps, ignore_index=True).astype("int64") if maps
            else pd.DataFrame({"concept_id_1": [], "concept_id_2": []}, dtype="int64"))
    return Vocab(c, build_lookup(c, maps.drop_duplicates()), unit_lookup(c), versions)


def build_lookup(concepts, maps):
    """(vocabulary_id, concept_code) 마다 표준 concept 을 붙인다.

    - 'Maps to' 가 있으면 그 대상(유효한 표준 concept 만). 대상이 여럿이면 여러 행.
    - 'Maps to' 가 없는데 자기 자신이 표준이면 자기 자신.
      (Athena 원본에는 표준 concept 의 자기 매핑이 들어 있지만 부분집합 vocab 에는 빠진 경우가 있다.)
    - 둘 다 아니면 concept_id 를 비워 둔다 → ETL 에서 concept_id 0, source_concept_id 는 남는다.
    """
    src = concepts[["concept_id", "vocabulary_id", "concept_code"]].rename(
        columns={"concept_id": "source_concept_id"})
    std = concepts[(concepts.standard_concept == "S") & (concepts.invalid_reason == "")][
        ["concept_id", "domain_id"]]
    mapped = (src.merge(maps, left_on="source_concept_id", right_on="concept_id_1")
                 .merge(std, left_on="concept_id_2", right_on="concept_id"))
    self_std = src[~src.source_concept_id.isin(maps.concept_id_1)].merge(
        std, left_on="source_concept_id", right_on="concept_id")
    cols = ["vocabulary_id", "concept_code", "source_concept_id", "concept_id", "domain_id"]
    found = pd.concat([mapped[cols], self_std[cols]], ignore_index=True)
    orphan = src[~src.source_concept_id.isin(found.source_concept_id)]
    return (pd.concat([found, orphan], ignore_index=True)[cols]
              .drop_duplicates(["vocabulary_id", "concept_code", "concept_id"]))


def unit_lookup(concepts):
    u = concepts[(concepts.vocabulary_id == "UCUM") & (concepts.standard_concept == "S")]
    return dict(zip(u.concept_code, u.concept_id))
