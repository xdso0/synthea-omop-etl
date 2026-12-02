import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from dqd_summary import summarize  # noqa: E402
from conftest import FIX  # noqa: E402


def test_summarize_excludes_errors_and_na():
    s = summarize(FIX / "dqd" / "results_small.json")
    assert (s["applicable"], s["passed"], s["failed"], s["errored"]) == (4, 3, 1, 1)
    assert s["not_applicable"] == 1 and s["pct"] == 75.0
    assert s["failed_by_check"] == {"plausibleBeforeDeath": 1}


def test_prepare_copy_is_readable_by_older_duckdb(tmp_path):
    import duckdb
    from dqd_prepare import prepare
    src = tmp_path / "src.duckdb"
    con = duckdb.connect(str(src))
    con.execute("CREATE TABLE person AS SELECT 1 AS person_id")
    con.close()
    dst = prepare(src, tmp_path / "copy.duckdb", storage_version="v1.2.0")
    con = duckdb.connect(str(dst), read_only=True)
    tags = dict(con.execute("SELECT database_name, tags FROM duckdb_databases()").fetchall())
    assert con.execute("SELECT count(*) FROM person").fetchone()[0] == 1
    assert tags[dst.stem]["storage_version"].startswith("v1.2")


def test_prepare_adds_empty_fk_targets_and_current_date(tmp_path):
    import duckdb
    from dqd_prepare import prepare
    src = tmp_path / "src.duckdb"
    duckdb.connect(str(src)).execute("CREATE TABLE person AS SELECT 1 AS person_id").close()
    con = duckdb.connect(str(prepare(src, tmp_path / "cdm.duckdb")), read_only=True)
    for t in ("provider", "visit_detail", "care_site", "location"):
        assert con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] == 0
    assert con.execute("SELECT current_date() = CAST(timezone('UTC', now()) AS DATE)").fetchone()[0]


def test_prepare_loads_full_concept_with_nulls(tmp_path):
    import duckdb
    from conftest import FIX
    from dqd_prepare import prepare
    src = tmp_path / "src.duckdb"
    c = duckdb.connect(str(src))
    c.execute("CREATE TABLE person AS SELECT 1 AS person_id")
    c.execute("CREATE TABLE concept AS SELECT 1 AS concept_id, '' AS invalid_reason")  # ETL 의 QC 용 축약 테이블
    c.close()
    con = duckdb.connect(str(prepare(src, tmp_path / "cdm.duckdb", vocab_dir=FIX / "vocab")), read_only=True)
    n, null_reason, cols = con.execute(
        "SELECT count(*), count(*) FILTER (WHERE invalid_reason IS NULL), "
        "(SELECT count(*) FROM duckdb_columns() WHERE table_name = 'concept') FROM concept").fetchone()
    assert n > 10 and null_reason == n - 3 and cols == 10   # 픽스처의 U·D 세 개만 폐기
    assert con.execute("SELECT concept_id FROM concept WHERE concept_id = 0").fetchone() == (0,)
