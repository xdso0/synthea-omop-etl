"""전체 흐름: 원본 어댑터(청크) → staging parquet → DuckDB(OMOP CDM v5.5) → 최종 parquet + 보고서."""
import json
import shutil
import time
import tomllib
from pathlib import Path

import duckdb
import pandas as pd

from . import eicu, knhanes, mimic
from .builders import EHR, route_events, synthea_frames
from .ids import IdMap
from .schema import CDM_VERSION, CDM_VERSION_CONCEPT_ID, EVENT_TABLES, PRIMARY_KEY, TABLES, ddl
from .vocab import load_vocab

# config 의 source 값 → 어댑터. 어댑터는 (테이블명 | "events", DataFrame) 을 차례로 내놓는다.
ADAPTERS = {"synthea": synthea_frames, "mimic_demo": mimic.frames, "eicu_demo": eicu.frames,
            "knhanes": knhanes.frames}
# cdm_source 기본값 (이름, 약칭). 설정의 [cdm_source] 로 바꿀 수 있다.
SOURCE_NAMES = {"synthea": ("Synthea synthetic patients", "Synthea"),
                "mimic_demo": ("MIMIC-IV Clinical Database Demo", "MIMIC-IV Demo"),
                "eicu_demo": ("eICU Collaborative Research Database Demo", "eICU Demo"),
                "knhanes": ("Korea National Health and Nutrition Examination Survey", "KNHANES")}


def cdm_source_row(cfg, vocab):
    """cdm_source 한 행. 원본 공개일은 설정에 없으면 원본 폴더에서 가장 최근에 바뀐 파일의 날짜로 둔다."""
    c = cfg.get("cdm_source", {})
    name, abbr = SOURCE_NAMES[cfg["source"]]
    src = cfg["paths"]["source_dir"]
    newest = max((p.stat().st_mtime for p in Path(src).rglob("*") if p.is_file()), default=time.time())
    return pd.DataFrame([{
        "cdm_source_name": c.get("name", name),
        "cdm_source_abbreviation": c.get("abbreviation", abbr),
        "cdm_holder": c.get("holder", "omop-cdm-etl"),
        "source_release_date": pd.Timestamp(c.get("source_release_date",
                                                  pd.Timestamp(newest, unit="s").date())),
        "cdm_release_date": pd.Timestamp.today().normalize(),
        "cdm_version": CDM_VERSION,
        "cdm_version_concept_id": CDM_VERSION_CONCEPT_ID,
        # 'None' 행이 Athena 배포판 전체의 버전이다(예: v5.0 29-AUG-26). 부분집합 용어에는 없을 수 있다.
        "vocabulary_version": vocab.versions.get("None", "unknown")[:20],
    }])


def load_config(path):
    """TOML 설정을 읽고, 상대 경로는 설정 파일이 있는 폴더 기준으로 바꾼다."""
    path = Path(path).resolve()
    cfg = tomllib.loads(path.read_text(encoding="utf-8"))
    p = cfg["paths"]
    p["source_dir"] = p.get("source_dir", p.get("synthea_dir"))  # synthea_dir 는 예전 이름
    for k in ("source_dir", "output_dir", "report_dir"):
        p[k] = path.parent / p[k]
    p["vocab_dirs"] = [path.parent / d for d in p["vocab_dirs"]]
    cfg.setdefault("source", "synthea")
    if cfg["source"] not in ADAPTERS:
        raise ValueError(f"source 는 {list(ADAPTERS)} 중 하나: {cfg['source']!r}")
    cfg.setdefault("etl", {}).setdefault("chunksize", 100_000)
    cfg.setdefault("visit_concept", {})
    return cfg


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
    src, out, rep = paths["source_dir"], paths["output_dir"], paths["report_dir"]
    out.mkdir(parents=True, exist_ok=True)
    rep.mkdir(parents=True, exist_ok=True)

    vocab = load_vocab(paths["vocab_dirs"], cfg["etl"].get("vocabularies"))
    person_ids = IdMap(out / "id_maps" / "person.csv")
    visit_ids = IdMap(out / "id_maps" / "visit_occurrence.csv")
    stage = Stager(out / "staging")

    evs, inputs = [], {}
    for kind, df in ADAPTERS[cfg["source"]](src, cfg, person_ids, visit_ids):
        if kind != "events":
            stage.write(kind, df)
            continue
        for s, n in df.groupby("source").size().items():  # 코드 매핑 전 행 수 (대사표용)
            inputs[s] = inputs.get(s, 0) + int(n)
        tables, ev = route_events(df, vocab)
        for table, t in tables.items():
            stage.write(table, t)
        # 보고용으로 필요한 컬럼만 모아 둔다(청크당 수십 KB)
        ev["mapped"] = ev.concept_id != 0
        evs.append(ev.groupby(["source", "vocabulary_id", "code", "source_value", "domain", "kept",
                               "mapped", "excluded"], dropna=False)
                     .agg(rows=("source", "size"), description=("description", "first"))
                     .reset_index())
    person_ids.save()
    visit_ids.save()
    stage.write("cdm_source", cdm_source_row(cfg, vocab))

    db_path = out / "cdm.duckdb"
    load_duckdb(out / "staging", db_path, vocab.concepts)
    export_parquet(db_path, out / "parquet")
    shutil.rmtree(out / "staging")

    summary = write_reports(pd.concat(evs, ignore_index=True), db_path, rep, vocab, paths)
    for s, n in inputs.items():
        summary["sources"].setdefault(s, {})["input_rows"] = n
    summary["source"] = cfg["source"]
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
    unmapped = (kept[~kept.mapped].groupby(["source", "vocabulary_id", "code", "source_value"],
                                           dropna=False)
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
                      "distinct_codes": n_codes(k),
                      "unmapped_codes": n_codes(k[~k.mapped]),
                      "to_table": {d: int(n) for d, n in k.groupby("domain").rows.sum().items()}}
    con = duckdb.connect(str(db_path), read_only=True)
    rows = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}
    con.close()
    used = set(vocab.concepts.vocabulary_id)
    return {"cdm_version": CDM_VERSION,
            "vocab_dirs": [Path(d).name for d in paths["vocab_dirs"]],
            "vocab_concepts": len(vocab.concepts),
            "vocab_versions": {k: v for k, v in sorted(vocab.versions.items()) if k in used or k == "None"},
            "rows": rows, "sources": sources}


def n_codes(ev):
    """서로 다른 원본 코드 수. 코드가 없는 행(예: NDC 가 '0' 인 처방)은 source_value 로 센다."""
    return len(ev[["vocabulary_id", "source_value"]].drop_duplicates())
