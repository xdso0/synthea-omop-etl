import pandas as pd

from omop_cdm_etl.ids import IdMap
from omop_cdm_etl.vocab import load_vocab


def test_lookup(vocab):
    lk = vocab.lookup.set_index("concept_code")
    assert lk.loc["15777000", "concept_id"] == 1003       # Maps to
    assert lk.loc["44054006", "concept_id"] == 1001       # 표준이면 자기 자신
    assert pd.isna(lk.loc["11111111", "concept_id"])      # 폐기된 Maps to 는 쓰지 않는다
    assert lk.loc["11111111", "source_concept_id"] == 1012
    assert lk.loc["261352009", "domain_id"] == "Device"
    assert vocab.units == {"cm": 1009}


def test_reads_athena_tab_format_with_stray_quotes(tmp_path):
    # Athena 원본은 탭 구분이고 따옴표를 이스케이프하지 않는다
    (tmp_path / "CONCEPT.csv").write_text(
        "concept_id\tconcept_name\tdomain_id\tvocabulary_id\tconcept_class_id\tstandard_concept\t"
        "concept_code\tvalid_start_date\tvalid_end_date\tinvalid_reason\n"
        '5\t"Quoted" name with 12" ruler\tCondition\tSNOMED\tClinical Finding\tS\t123\t19700101\t20991231\t\n',
        encoding="utf-8")
    v = load_vocab([tmp_path])
    assert v.concepts.concept_name.iloc[0] == '"Quoted" name with 12" ruler'
    assert v.lookup.concept_id.tolist() == [5]


def test_id_map_stable_and_append_only(tmp_path):
    path = tmp_path / "person.csv"
    m = IdMap(path)
    m.assign(["c", "a", "b", "a"])
    assert m.get(["a", "b", "c"]).tolist() == [2, 3, 1]  # 처음 나온 순서
    m.save()

    m2 = IdMap(path)  # 다시 읽어도 같은 번호, 새 키는 뒤에 붙는다
    m2.assign(["z", "a"])
    assert m2.get(["c", "a", "b", "z"]).tolist() == [1, 2, 3, 4]
    assert m2.get(["missing"]).isna().all()


def test_id_map_keeps_na_like_keys(tmp_path):
    # 원본 키가 글자 그대로 "NA", "null" 이어도 다시 읽을 때 같은 번호
    m = IdMap(tmp_path / "ids.csv")
    m.assign(pd.Series(["NA", "null", "x"]))
    m.save()
    again = IdMap(tmp_path / "ids.csv")
    assert again.get(pd.Series(["NA", "null", "x"])).tolist() == [1, 2, 3]
