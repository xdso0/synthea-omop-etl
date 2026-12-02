"""국민건강영양조사(KNHANES) 원시자료 어댑터. 연도별 HNyy_all.csv 를 읽는다.

| 국민건강영양조사 | CDM |
|---|---|
| ID, sex, age, year | person (출생연도 = 조사연도 - 만나이) |
| 조사 참여 한 번 | visit_occurrence |
| 검진 변수 (HE_*) | measurement (아래 EXAM 표의 LOINC) |
| 의사진단 여부 = 1 (DI*_dg, DE1_dg) | condition_occurrence (아래 DIAGNOSIS 표의 SNOMED) |

- **조사 날짜는 원시자료에 없다.** 연도만 있어서 모든 기록을 조사연도 7월 1일로 둔다.
- 검진값은 조사 담당자가 잰 값이라 type 을 Case Report Form(32809), 의사진단 여부는 본인 응답이라
  Patient self-report(32865) 로 둔다.
- 의사진단 여부의 0(없음), 8(비해당), 9(모름)는 행을 만들지 않는다. 1(있음)만 진단으로 넣는다.
- 원시자료는 이용 신청 후 받는 자료라 재배포할 수 없다. 이 저장소에는 코드와 가짜 시험 데이터만 있다.
- 아래 LOINC, SNOMED CT 코드는 식별자로만 쓴다. 출처 표기는 README '라이선스와 인용' 절에 있다.
"""
from pathlib import Path

import pandas as pd

from .builders import conform

CASE_REPORT_FORM, SELF_REPORT = 32809, 32865
GENDER = {"1": 8507, "2": 8532}

# 검진 변수 → (LOINC, UCUM 단위). 이름과 단위는 제8기 원시자료 이용지침서의 변수 설명을 따랐다.
EXAM = {
    "HE_ht": ("8302-2", "cm"),         # 신장
    "HE_wt": ("29463-7", "kg"),        # 체중
    "HE_BMI": ("39156-5", "kg/m2"),    # 체질량지수
    "HE_wc": ("8280-0", "cm"),         # 허리둘레
    "HE_sbp": ("8480-6", "mm[Hg]"),    # 최종 수축기 혈압
    "HE_dbp": ("8462-4", "mm[Hg]"),    # 최종 이완기 혈압
    "HE_glu": ("1558-6", "mg/dL"),     # 공복혈당
    "HE_HbA1c": ("4548-4", "%"),       # 당화혈색소
    "HE_chol": ("2093-3", "mg/dL"),    # 총콜레스테롤
    "HE_TG": ("2571-8", "mg/dL"),      # 중성지방
    "HE_HDL_st2": ("2085-9", "mg/dL"), # HDL 콜레스테롤 (전환식 적용)
    "HE_crea": ("2160-0", "mg/dL"),    # 혈중 크레아티닌
    "HE_ast": ("1920-8", "[iU]/L"),    # AST
    "HE_alt": ("1742-6", "[iU]/L"),    # ALT
    "HE_HB": ("718-7", "g/dL"),        # 혈색소
}
# 의사진단 여부 변수 → SNOMED
DIAGNOSIS = {
    "DI1_dg": "38341003",   # 고혈압 → Hypertensive disorder
    "DI2_dg": "55822004",   # 이상지질혈증 → Hyperlipidemia
    "DI3_dg": "230690007",  # 뇌졸중 → Cerebrovascular accident
    "DI5_dg": "22298006",   # 심근경색증 → Myocardial infarction
    "DI6_dg": "194828000",  # 협심증 → Angina pectoris
    "DE1_dg": "73211009",   # 당뇨병 → Diabetes mellitus
}
BASE = ["ID", "year", "sex", "age"]


def files(src):
    return sorted(p for p in Path(src).iterdir() if p.name.lower().startswith("hn") and p.suffix.lower() == ".csv")


def events(df, source, person_ids, visit_ids, var, vocabulary_id, code, value_num, unit, domain, type_id):
    day = pd.to_datetime(df.year + "-07-01")
    return pd.DataFrame({
        "source": source, "person_id": person_ids.get(df.ID).values,
        "visit_occurrence_id": visit_ids.get(df.ID + "|" + df.year).values,
        "start": day, "end": pd.Series(pd.NaT, index=df.index),
        "vocabulary_id": vocabulary_id, "code": code, "source_value": var, "description": var,
        "value": df[var] if value_num else pd.Series(pd.NA, index=df.index, dtype="string"),
        "value_num": pd.to_numeric(df[var], errors="coerce") if value_num else float("nan"),
        "unit": unit, "default_domain": domain, "type_concept_id": type_id,
    }, index=df.index)


def frames(src, cfg, person_ids, visit_ids):
    """builders.synthea_frames 와 같은 약속으로 (종류, DataFrame) 을 내놓는다. 연도 파일 하나씩."""
    seen = set()  # 앞 연도 파일에서 이미 넣은 사람
    for path in files(src):
        head = pd.read_csv(path, nrows=0, encoding="utf-8").columns
        cols = [c for c in BASE + list(EXAM) + list(DIAGNOSIS) if c in head]
        df = pd.read_csv(path, usecols=cols, dtype=str, keep_default_na=False, encoding="utf-8")
        df = df[(df.ID != "") & pd.to_numeric(df.age, errors="coerce").notna()]
        person_ids.assign(df.ID)
        visit_ids.assign(df.ID + "|" + df.year)  # 조사 참여 한 번 = 방문 하나
        day = pd.to_datetime(df.year + "-07-01")
        # 같은 ID 가 여러 해에 나오면 사람은 처음 읽은 해의 값으로 한 번만 넣는다
        new = df[~df.ID.isin(seen)].drop_duplicates("ID")
        seen.update(new.ID)
        yield "person", conform(pd.DataFrame({
            "person_id": person_ids.get(new.ID),
            "gender_concept_id": new.sex.map(GENDER).fillna(0),
            "year_of_birth": pd.to_numeric(new.year) - pd.to_numeric(new.age),
            "race_concept_id": 0, "ethnicity_concept_id": 0,
            "person_source_value": new.ID, "gender_source_value": new.sex,
            "gender_source_concept_id": 0, "race_source_concept_id": 0, "ethnicity_source_concept_id": 0,
        }), "person")
        yield "visit_occurrence", conform(pd.DataFrame({
            "visit_occurrence_id": visit_ids.get(df.ID + "|" + df.year), "person_id": person_ids.get(df.ID),
            "visit_concept_id": cfg["visit_concept"].get("survey", 0),
            "visit_start_date": day, "visit_start_datetime": day, "visit_end_date": day, "visit_end_datetime": day,
            "visit_type_concept_id": CASE_REPORT_FORM, "visit_source_value": "KNHANES " + df.year,
            "visit_source_concept_id": 0,
        }), "visit_occurrence")

        for var, (loinc, unit) in EXAM.items():
            if var in df:
                d = df[df[var].str.strip() != ""]
                yield "events", events(d, "exam", person_ids, visit_ids, var, "LOINC", loinc, True, unit,
                                       "Measurement", CASE_REPORT_FORM)
        for var, snomed in DIAGNOSIS.items():
            if var in df:
                d = df[df[var].str.strip() == "1"]
                yield "events", events(d, "diagnosis", person_ids, visit_ids, var, "SNOMED", snomed, False,
                                       pd.NA, "Condition", SELF_REPORT)
