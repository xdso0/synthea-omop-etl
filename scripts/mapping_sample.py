"""매핑 정확도 표본. 매핑된 원본 코드를 무작위로 뽑아 사람이 맞는지 판정한다.

    python scripts/mapping_sample.py draw              # output/mapping_sample.csv 생성 (원본마다 25개)
    python scripts/mapping_sample.py score output/mapping_sample.csv

표본 단위는 '원본 코드 하나'다(행 수로 가중하지 않음). 판정 칸에는 맞음 / 틀림 / 애매 중 하나를 적는다.
원본 코드가 곧 표준 concept 인 경우(source_concept_id = concept_id)는 판정할 것이 없어 뽑지 않는다.
그 비율은 self_map_share() 로 따로 센다.
source_name 은 원본 코드의 Athena 공식 이름(source concept), concept_name 은 매핑된 표준 concept 이름이다.
"""
import sys
from math import sqrt
from pathlib import Path

import duckdb
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from omop_cdm_etl.schema import EVENT_TABLES  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DBS = {"synthea_latest": "output/athena_filter_latest/cdm.duckdb",
       "synthea_apr2020": "output/athena_filter_apr2020/cdm.duckdb",
       "mimic_demo": "output/mimic_demo/cdm.duckdb", "eicu_demo": "output/eicu_demo/cdm.duckdb"}
VERDICTS = ("맞음", "틀림", "애매")
COLS = ["source", "table", "source_value", "source_name", "concept_id", "concept_name", "domain_id", "판정", "메모"]


def draw(dbs: dict[str, Path], n: int = 100, seed: int = 2026) -> pd.DataFrame:
    per = n // len(dbs)
    out = []
    for name, path in dbs.items():
        con = duckdb.connect(str(path), read_only=True)
        union = " UNION ALL ".join(
            f"SELECT '{t}' AS tbl, {p}_source_value AS sv, {p}_source_concept_id AS sc, {p}_concept_id AS c FROM {t}"
            for t, (p, _, _) in EVENT_TABLES.items())
        df = con.execute(f"""
            SELECT DISTINCT e.tbl AS "table", e.sv AS source_value, coalesce(s.concept_name, '') AS source_name,
                   e.c AS concept_id, k.concept_name, k.domain_id
            FROM ({union}) e
            JOIN concept k ON k.concept_id = e.c
            LEFT JOIN concept s ON s.concept_id = e.sc AND e.sc <> 0
            WHERE e.c <> 0 AND e.sc <> e.c
            ORDER BY ALL""").df()
        con.close()
        # 한 원본 코드가 concept 여럿으로 매핑되면 그중 하나만(정렬 첫 번째) 표본 후보로 둔다
        df = df.drop_duplicates(["table", "source_value"])
        out.append(df.sample(min(per, len(df)), random_state=seed).assign(source=name))
    res = pd.concat(out, ignore_index=True).assign(**{"판정": "", "메모": ""})
    return res[COLS]


def self_map_share(path: Path) -> tuple[int, int]:
    """(원본 코드가 곧 표준 concept 인 코드 수, 매핑된 코드 수). 코드 단위."""
    con = duckdb.connect(str(path), read_only=True)
    union = " UNION ALL ".join(
        f"SELECT '{t}' AS tbl, {p}_source_value AS sv, {p}_source_concept_id AS sc, {p}_concept_id AS c FROM {t}"
        for t, (p, _, _) in EVENT_TABLES.items())
    same, total = con.execute(f"""SELECT count(DISTINCT (tbl, sv)) FILTER (WHERE sc = c), count(DISTINCT (tbl, sv))
        FROM ({union}) WHERE c <> 0""").fetchone()
    con.close()
    return same, total


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    p, d = k / n, 1 + z * z / n
    c, h = (p + z * z / (2 * n)) / d, z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def score(path: Path) -> dict:
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    v = df["판정"].str.strip()
    bad = ~v.isin(VERDICTS)
    if bad.any():
        raise ValueError(f"판정이 비었거나 맞음/틀림/애매가 아닌 행: {list(df.index[bad] + 2)}")
    k, n = int((v == "맞음").sum()), len(v)
    lo, hi = wilson(k, n)
    return {"n": n, **{x: int((v == x).sum()) for x in VERDICTS}, "맞음_비율": round(100 * k / n, 1),
            "95%CI": (round(100 * lo, 1), round(100 * hi, 1))}


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    argv = argv if argv is not None else sys.argv[1:]
    if argv[:1] == ["draw"]:
        out = ROOT / "output" / "mapping_sample.csv"
        draw({k: ROOT / v for k, v in DBS.items()}).to_csv(out, index=False, encoding="utf-8-sig")
        print(out)
        for k, v in DBS.items():
            same, total = self_map_share(ROOT / v)
            print(f"{k}: 매핑된 코드 {total}개 중 원본이 곧 표준인 코드 {same}개")
    elif argv[:1] == ["score"]:
        print(score(Path(argv[1])))
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
