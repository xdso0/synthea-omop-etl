"""DQD 를 돌릴 사본을 만든다. 원본 CDM 은 건드리지 않는다.

    python scripts/dqd_prepare.py output/mimic_demo/cdm.duckdb output/dqd/mimic_demo/cdm.duckdb <Athena 폴더>

R 의 duckdb 패키지는 Python 쪽보다 버전이 낮을 수 있어서(이 PC: R 1.2.1, Python 2.0),
오래된 저장 형식(storage_version)으로 새 파일을 만들어 모든 테이블을 복사한다. 그리고 DQD 실행 환경을 위해 두 가지를 더한다.
- 이 ETL 이 만들지 않지만 외래키가 가리키는 테이블을 빈 테이블로 만든다(키 열만). CDM 규격상 빈 테이블은 문제가 없다.
- R 의 DB 연결 패키지(DatabaseConnector 6.3)가 DuckDB 의 ICU 확장을 불러오지 않아 CURRENT_DATE 가 없다.
  같은 값을 돌려주는 매크로를 만든다(UTC 기준 오늘 날짜).
- vocab_dir 를 주면 concept 테이블을 Athena CONCEPT 전체로 바꾼다. ETL 이 QC 용으로 넣는 concept 은 필요한 용어집만
  담고 빈 값을 '' 로 두어서, DQD 의 외래키·표준 concept 점검이 거의 다 실패로 나온다.
"""
FK_TARGETS = {"provider": "provider_id", "visit_detail": "visit_detail_id", "care_site": "care_site_id",
              "location": "location_id"}
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from omop_cdm_etl.vocab import _csv, _find  # noqa: E402


def prepare(src: Path, dst: Path, storage_version: str = "v1.2.0", vocab_dir: Path | None = None) -> Path:
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.unlink(missing_ok=True)
    con = duckdb.connect()
    con.execute(f"ATTACH '{Path(src).as_posix()}' AS src (READ_ONLY)")
    con.execute(f"ATTACH '{dst.as_posix()}' AS {dst.stem} (STORAGE_VERSION '{storage_version}')")
    con.execute(f"COPY FROM DATABASE src TO {dst.stem}")
    have = {r[0] for r in con.execute(f"SELECT table_name FROM duckdb_tables() WHERE database_name = '{dst.stem}'").fetchall()}
    for t, pk in FK_TARGETS.items():
        if t not in have:
            con.execute(f"CREATE TABLE {dst.stem}.{t} ({pk} INTEGER)")
    if vocab_dir:
        date = "coalesce(try_strptime({0}, '%Y%m%d'), try_strptime({0}, '%Y-%m-%d'))::DATE"
        con.execute(f"DROP TABLE IF EXISTS {dst.stem}.concept")
        con.execute(f"""CREATE TABLE {dst.stem}.concept AS SELECT
            CAST(concept_id AS INTEGER) AS concept_id, concept_name, domain_id, vocabulary_id, concept_class_id,
            nullif(standard_concept, '') AS standard_concept, concept_code,
            {date.format('valid_start_date')} AS valid_start_date, {date.format('valid_end_date')} AS valid_end_date,
            nullif(invalid_reason, '') AS invalid_reason
            FROM {_csv(_find(vocab_dir, 'CONCEPT.csv'))}""")
        con.execute(f"""INSERT INTO {dst.stem}.concept SELECT 0, 'No matching concept', 'Metadata', 'None',
            'Undefined', NULL, 'No matching concept', DATE '1970-01-01', DATE '2099-12-31', NULL
            WHERE NOT EXISTS (SELECT 1 FROM {dst.stem}.concept WHERE concept_id = 0)""")
    con.execute(f"CREATE MACRO {dst.stem}.current_date() AS "
                "CAST(strftime(epoch_ms(epoch_ms(get_current_timestamp())), '%Y-%m-%d') AS DATE)")
    con.close()
    return dst


if __name__ == "__main__":
    vocab = Path(sys.argv[3]) if len(sys.argv) > 3 else None
    print(prepare(Path(sys.argv[1]), Path(sys.argv[2]), vocab_dir=vocab))
