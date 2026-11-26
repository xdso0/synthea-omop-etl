"""OMOP 표준 용어(CONCEPT, CONCEPT_RELATIONSHIP) 를 읽어 source code → 표준 concept 조회표를 만든다.

Athena 에서 받은 원본(탭 구분, 따옴표 처리 없음)과 Eunomia 같은 쉼표 CSV 를 둘 다 읽는다.
여러 폴더를 주면 합친다(앞 폴더가 우선).
"""
import csv
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

CONCEPT_COLS = ["concept_id", "concept_name", "domain_id", "vocabulary_id",
                "standard_concept", "concept_code", "invalid_reason"]
REL_COLS = ["concept_id_1", "concept_id_2", "relationship_id", "invalid_reason"]


@dataclass
class Vocab:
    concepts: pd.DataFrame  # CONCEPT_COLS
    lookup: pd.DataFrame    # vocabulary_id, concept_code, source_concept_id, concept_id, domain_id
    units: dict             # UCUM concept_code → concept_id


def _find(folder, name):
    for p in Path(folder).iterdir():
        if p.name.lower() == name.lower():
            return p
    return None


def read_vocab_file(path, cols, chunksize=500_000):
    """헤더 줄에 탭이 있으면 Athena 형식으로 본다(따옴표를 글자로 취급)."""
    with open(path, encoding="utf-8") as f:
        tab = "\t" in f.readline()
    kw = dict(sep="\t" if tab else ",", dtype=str, keep_default_na=False, chunksize=chunksize)
    if tab:
        kw["quoting"] = csv.QUOTE_NONE
    for chunk in pd.read_csv(path, **kw):
        chunk.columns = [c.lower() for c in chunk.columns]
        yield chunk[cols]


def load_vocab(folders, chunksize=500_000):
    concepts, rels = [], []
    for folder in folders:
        concepts += list(read_vocab_file(_find(folder, "CONCEPT.csv"), CONCEPT_COLS, chunksize))
        rel_path = _find(folder, "CONCEPT_RELATIONSHIP.csv")
        if rel_path:
            for chunk in read_vocab_file(rel_path, REL_COLS, chunksize):
                rels.append(chunk[(chunk.relationship_id == "Maps to") & (chunk.invalid_reason == "")])
    c = pd.concat(concepts, ignore_index=True)
    c["concept_id"] = c.concept_id.astype("int64")
    c = c.drop_duplicates("concept_id")
    maps = (pd.concat(rels, ignore_index=True)[["concept_id_1", "concept_id_2"]].astype("int64")
            if rels else pd.DataFrame({"concept_id_1": [], "concept_id_2": []}, dtype="int64"))
    return Vocab(c, build_lookup(c, maps.drop_duplicates()), unit_lookup(c))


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
