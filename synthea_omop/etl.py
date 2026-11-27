"""전체 흐름: Synthea CSV (청크) → staging parquet → DuckDB(CDM v5.3) → 최종 parquet + 보고서."""
import json
import shutil
import time
import tomllib
from pathlib import Path

import duckdb
import pandas as pd

from .builders import EHR, SOURCES, build_death, build_events, build_person, build_visits
from .ids import IdMap
from .schema import EVENT_TABLES, PRIMARY_KEY, TABLES, ddl
from .vocab import load_vocab


def load_config(path):
    """TOML 설정을 읽고, 상대 경로는 설정 파일이 있는 폴더 기준으로 바꾼다."""
    path = Path(path).resolve()
    cfg = tomllib.loads(path.read_text(encoding="utf-8"))
    p = cfg["paths"]
    for k in ("synthea_dir", "output_dir", "report_dir"):
        p[k] = path.parent / p[k]
    p["vocab_dirs"] = [path.parent / d for d in p["vocab_dirs"]]
    cfg.setdefault("etl", {}).setdefault("chunksize", 100_000)
    cfg.setdefault("visit_concept", {})
    return cfg


def read_chunks(path, chunksize):
    yield from pd.read_csv(path, dtype=str, keep_default_na=False, chunksize=chunksize)


class Stager:
    """테이블마다 청크 결과를 parquet 조각으로 쌓아 둔다. 메모리에는 한 청크만 올라간다."""

    def __init__(self, root):
        self.root, self.n = Path(root), {}
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, table, df):
        if df.empty:
            return
        d = self.root / table
        d.mkdir(parents=True, exist_ok=True)
        self.n[table] = self.n.get(table, 0) + 1
        df.to_parquet(d / f"part-{self.n[table]:05d}.parquet", index=False)


def run(cfg):
    t0 = time.perf_counter()
    paths, chunksize = cfg["paths"], cfg["etl"]["chunksize"]
    src, out, rep = paths["synthea_dir"], paths["output_dir"], paths["report_dir"]
    out.mkdir(parents=True, exist_ok=True)
    rep.mkdir(parents=True, exist_ok=True)

    vocab = load_vocab(paths["vocab_dirs"])
    person_ids = IdMap(out / "id_maps" / "person.csv")
    visit_ids = IdMap(out / "id_maps" / "visit_occurrence.csv")
    stage = Stager(out / "staging")

    for chunk in read_chunks(src / "patients.csv", chunksize):
        person_ids.assign(chunk.Id)
        stage.write("person", build_person(chunk, person_ids))
        stage.write("death", build_death(chunk, person_ids))
    for chunk in read_chunks(src / "encounters.csv", chunksize):
        visit_ids.assign(chunk.Id)
        stage.write("visit_occurrence",
                    build_visits(chunk, person_ids, visit_ids, cfg["visit_concept"]))

    evs = []
    for source in SOURCES:
        path = src / f"{source}.csv"
        if not path.exists():
            print(f"  (없음, 건너뜀) {path.name}")
            continue
        for chunk in read_chunks(path, chunksize):
            tables, ev = build_events(chunk, source, vocab, person_ids, visit_ids)
            for table, df in tables.items():
                stage.write(table, df)
            # 보고용으로 필요한 컬럼만 모아 둔다(청크당 수십 KB)
            ev["mapped"] = ev.concept_id != 0
            evs.append(ev.groupby(["source", "vocabulary_id", "code", "domain", "kept", "mapped", "excluded"],
                                  dropna=False)
                         .agg(rows=("code", "size"), description=("description", "first"))
                         .reset_index())
    person_ids.save()
    visit_ids.save()

    db_path = out / "cdm.duckdb"
    load_duckdb(out / "staging", db_path, vocab.concepts)
    export_parquet(db_path, out / "parquet")
    shutil.rmtree(out / "staging")

    summary = write_reports(pd.concat(evs, ignore_index=True), db_path, rep, vocab, paths)
    summary["runtime_sec"] = round(time.perf_counter() - t0, 1)
    (rep / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    return summary


def load_duckdb(staging, db_path, concepts):
    db_path.unlink(missing_ok=True)
    con = duckdb.connect(str(db_path))
    con.execute(ddl())
    for table, cols in TABLES.items():
        parts = Path(staging) / table
        if not parts.exists():
            continue
        src = f"read_parquet('{(parts / '*.parquet').as_posix()}')"
        if table in EVENT_TABLES:
            # 이벤트 PK 는 내용 기준 정렬 순서로 매긴다 → 청크 크기·파일 순서가 바뀌어도 같은 번호.
            # 모든 컬럼으로 정렬하므로 순서가 갈리는 것은 완전히 같은 행끼리뿐이다.
            pk = PRIMARY_KEY[table]
            start = EVENT_TABLES[table][1]
            order = ", ".join(["person_id", start] + [c for c, _, _ in cols
                                                      if c not in (pk, "person_id", start)])
            con.execute(f"INSERT INTO {table} BY NAME SELECT * REPLACE "
                        f"(row_number() OVER (ORDER BY {order}) AS {pk}) FROM {src}")
        else:
            con.execute(f"INSERT INTO {table} BY NAME SELECT * FROM {src}")

    # 사망원인(관찰에서 모은 것)을 death 에 채운다. 한 사람에 여럿이면 가장 이른 것 하나.
    causes = Path(staging) / "death_cause"
    if causes.exists():
        con.execute(f"""
            UPDATE death SET cause_concept_id = c.cause_concept_id,
                cause_source_value = c.cause_source_value,
                cause_source_concept_id = c.cause_source_concept_id
            FROM (SELECT * FROM read_parquet('{(causes / '*.parquet').as_posix()}')
                  QUALIFY row_number() OVER (PARTITION BY person_id
                                             ORDER BY cause_date, cause_source_value) = 1) c
            WHERE death.person_id = c.person_id""")

    # observation_period: 사람마다 기록된 모든 이벤트의 첫날~마지막날 한 구간.
    # ponytail: 사람당 1구간. 보험 가입 기간(payer_transitions)으로 나누는 것은 하지 않았다.
    union = " UNION ALL ".join(
        f"SELECT person_id, {s} AS d0, {f'coalesce({e}, {s})' if e else s} AS d1 FROM {t}"
        for t, (_, s, e) in EVENT_TABLES.items())
    con.execute(f"""
        INSERT INTO observation_period
        SELECT row_number() OVER (ORDER BY person_id), person_id, min(d0), max(d1), {EHR}
        FROM (SELECT person_id, visit_start_date AS d0, visit_end_date AS d1 FROM visit_occurrence
              UNION ALL {union})
        GROUP BY person_id""")

    # QC 의 도메인 검사용. 불러온 vocabulary 를 그대로 넣는다(CDM concept 테이블의 일부 컬럼).
    con.register("concepts_df", concepts)
    con.execute("CREATE TABLE concept AS SELECT * REPLACE (CAST(concept_id AS INTEGER) AS concept_id)"
                " FROM concepts_df")
    con.close()


def export_parquet(db_path, folder):
    folder.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path), read_only=True)
    for table in TABLES:
        con.execute(f"COPY {table} TO '{(folder / f'{table}.parquet').as_posix()}' (FORMAT parquet)")
    con.close()


def write_reports(ev, db_path, rep, vocab, paths):
    kept = ev[ev.kept]
    unmapped = (kept[~kept.mapped].groupby(["source", "vocabulary_id", "code"])
                .agg(rows=("rows", "sum"), description=("description", "first"))
                .reset_index().sort_values("rows", ascending=False))
    unmapped.to_csv(rep / "unmapped_codes.csv", index=False, encoding="utf-8")

    sources = {}
    for s, g in ev.groupby("source"):
        k = g[g.kept]
        ex = g[g.excluded.notna()]
        sources[s] = {"rows": int(g.rows.sum()), "dropped": int(g[~g.kept & g.excluded.isna()].rows.sum()),
                      "excluded": {r: int(n) for r, n in ex.groupby("excluded").rows.sum().items()},
                      "mapped": int(k[k.mapped].rows.sum()),
                      "mapped_pct": round(100 * k[k.mapped].rows.sum() / max(k.rows.sum(), 1), 1),
                      "distinct_codes": int(k.code.nunique()),
                      "unmapped_codes": int(k[~k.mapped].code.nunique()),
                      "to_table": {d: int(n) for d, n in k.groupby("domain").rows.sum().items()}}
    con = duckdb.connect(str(db_path), read_only=True)
    rows = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}
    con.close()
    return {"vocab_dirs": [Path(d).name for d in paths["vocab_dirs"]],
            "vocab_concepts": len(vocab.concepts),
            "rows": rows, "sources": sources}
