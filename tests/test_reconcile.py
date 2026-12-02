from omop_cdm_etl.etl import load_config, run
from omop_cdm_etl.reconcile import reconcile


def test_fixture_run_reconciles(config):          # conftest 의 config 픽스처
    s = run(load_config(config))
    table, problems = reconcile(s)
    assert problems == []
    assert set(table.source) == {"conditions", "procedures", "medications", "immunizations", "observations"}


def test_detects_leak():
    s = {"rows": {"condition_occurrence": 5}, "sources": {"conditions": {"rows": 6, "dropped": 0, "excluded": {},
         "to_table": {"Condition": 5}}}}
    _, problems = reconcile(s)
    assert any("conditions" in p for p in problems)


def test_detects_table_mismatch():
    s = {"rows": {"condition_occurrence": 4}, "sources": {"conditions": {"rows": 5, "dropped": 0, "excluded": {},
         "to_table": {"Condition": 5}}}}
    _, problems = reconcile(s)
    assert any("condition_occurrence" in p for p in problems)


def test_cli_prints_table_and_exit_code(tmp_path, capsys):
    import json
    from omop_cdm_etl.reconcile import main
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"rows": {"condition_occurrence": 5}, "sources": {"conditions": {
        "rows": 6, "dropped": 1, "excluded": {}, "to_table": {"Condition": 5}}}}), encoding="utf-8")
    assert main([str(p)]) == 0
    assert "| conditions | 6 | 0 | 6 | 1 | 0 | 5 |" in capsys.readouterr().out


def test_summary_records_rows_before_mapping(config):
    s = run(load_config(config))
    for src in s["sources"].values():
        assert src["input_rows"] >= 1


def test_mapping_delta_is_shown_not_hidden():
    # 한 코드가 표준 concept 두 개로 매핑돼 1행이 늘었다. 어긋남은 아니지만 표에 드러나야 한다.
    s = {"rows": {"condition_occurrence": 6}, "sources": {"conditions": {"input_rows": 5, "rows": 6, "dropped": 0,
         "excluded": {}, "to_table": {"Condition": 6}}}}
    table, problems = reconcile(s)
    assert problems == [] and table.loc[0, "mapping_delta"] == 1
