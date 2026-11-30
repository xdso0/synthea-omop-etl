"""MIMIC-IV Clinical Database Demo 어댑터 (hosp 모듈만).

| MIMIC | CDM |
|---|---|
| patients | person, death |
| admissions | visit_occurrence (입원 하나 = 방문 하나) |
| diagnoses_icd | condition_occurrence (ICD9CM / ICD10CM) |
| procedures_icd | procedure_occurrence (ICD9Proc / ICD10PCS) |
| prescriptions | drug_exposure (NDC) |
| labevents | measurement (itemid. 표준 코드 없음 → concept 0) |

표준 도메인에 따라 다른 테이블로 가는 것은 Synthea 와 같은 공통 코드(route_events)가 한다.
v2.2 는 hosp/ 아래, v1.0 은 patients·admissions 가 core/ 아래에 있어서 둘 다 찾는다.
"""
from pathlib import Path

import pandas as pd

from .builders import EHR, GENDER, conform, read_chunks, to_ts

# admissions.race (v1.0 은 ethnicity) 의 앞부분 → OMOP Race concept. 나머지(OTHER, UNKNOWN 등)는 0.
RACE_PREFIX = {"WHITE": 8527, "BLACK": 8516, "ASIAN": 8515, "AMERICAN INDIAN": 8657,
               "NATIVE HAWAIIAN": 8557}
HISPANIC = 38003563
ICD_DIAG = {"9": "ICD9CM", "10": "ICD10CM"}
ICD_PROC = {"9": "ICD9Proc", "10": "ICD10PCS"}
LAB_VOCAB = "MIMIC labitem"  # Athena 에 없는 이름. 조회에서 항상 빠져 concept 0 이 된다.


def find(src, name):
    for sub in ("hosp", "core", ""):
        for ext in (".csv.gz", ".csv"):
            p = Path(src) / sub / f"{name}{ext}"
            if p.exists():
                return p
    return None


def read(src, name):
    p = find(src, name)
    return pd.read_csv(p, dtype=str, keep_default_na=False) if p else None


def icd_dot(code, vocabulary):
    """MIMIC 은 ICD 코드를 점 없이 둔다('4139'). Athena concept_code 는 점이 있다('413.9').

    ICD9CM 은 셋째 자리 뒤(E 코드만 넷째 자리 뒤), ICD10CM 은 셋째 자리 뒤,
    ICD9Proc 는 둘째 자리 뒤. ICD10PCS 는 원래 점이 없다.
    """
    code = code.strip()
    if vocabulary == "ICD10PCS":
        return code
    k = 2 if vocabulary == "ICD9Proc" else 4 if vocabulary == "ICD9CM" and code.startswith("E") else 3
    return f"{code[:k]}.{code[k:]}" if len(code) > k else code


def ndc_code(ndc):
    """11자리 숫자만 NDC 로 본다. MIMIC 은 NDC 를 모르면 '0' 이나 빈 값으로 둔다 → NA."""
    s = ndc.str.strip()
    return s.where(s.str.fullmatch(r"\d{11}") & (s != "0" * 11))


def race_concept(race):
    out = pd.Series(0, index=race.index)
    for prefix, cid in RACE_PREFIX.items():
        out[race.str.startswith(prefix)] = cid
    return out


def build_person(patients, race, person_ids):
    """year_of_birth = anchor_year - anchor_age. 월·일은 MIMIC 에 없다(날짜 이동 때문에 연도도 가상)."""
    df = pd.DataFrame({
        "person_id": person_ids.get(patients.subject_id),
        "gender_concept_id": patients.gender.map(GENDER).fillna(0),
        "year_of_birth": pd.to_numeric(patients.anchor_year) - pd.to_numeric(patients.anchor_age),
        "race_concept_id": race_concept(race),
        "ethnicity_concept_id": race.str.startswith("HISPANIC").map({True: HISPANIC, False: 0}),
        "person_source_value": patients.subject_id,
        "gender_source_value": patients.gender,
        "gender_source_concept_id": 0,
        "race_source_value": race,
        "race_source_concept_id": 0,
        "ethnicity_source_concept_id": 0,
    })
    return conform(df, "person")


def build_death(patients, person_ids):
    """patients.dod. v1.0 데모는 dod 가 비어 있어서 frames 에서 admissions.deathtime 으로 채워 넘긴다."""
    dead = patients[patients.dod != ""]
    d = to_ts(dead.dod)
    df = pd.DataFrame({"person_id": person_ids.get(dead.subject_id), "death_date": d,
                       "death_datetime": d, "death_type_concept_id": EHR})
    return conform(df, "death")


def build_visits(adm, person_ids, visit_ids, visit_concepts):
    """응급실 등록 시각(edregtime)이 있으면 '응급실 경유 입원', 없으면 '입원'.

    응급실 경유면 방문 시작을 응급실 등록과 입원 중 이른 쪽으로 잡는다.
    admission_type 은 visit_source_value, 입·퇴원 경로는 admitted_from/discharged_to_source_value.
    """
    admit, disch, ed = to_ts(adm.admittime), to_ts(adm.dischtime), to_ts(adm.edregtime)
    er = ed.notna()
    start = admit.where(~er | (admit <= ed), ed)
    end = disch.where(disch >= start, start)
    df = pd.DataFrame({
        "visit_occurrence_id": visit_ids.get(adm.hadm_id),
        "person_id": person_ids.get(adm.subject_id),
        "visit_concept_id": er.map({True: visit_concepts.get("er_inpatient", 0),
                                    False: visit_concepts.get("inpatient", 0)}),
        "visit_start_date": start, "visit_start_datetime": start,
        "visit_end_date": end, "visit_end_datetime": end,
        "visit_type_concept_id": EHR,
        "visit_source_value": adm.admission_type,
        "visit_source_concept_id": 0,
        "admitted_from_source_value": adm.admission_location,
        "discharged_to_source_value": adm.discharge_location,
    })
    return conform(df, "visit_occurrence")


def events(c, source, person_ids, visit_ids, start, end, vocabulary_id, code, source_value,
           description, domain, value=None, value_num=None, unit=None):
    """공통 모양(builders.normalize 와 같은 컬럼)으로 묶는다."""
    na = pd.Series(pd.NA, index=c.index, dtype="string")
    return pd.DataFrame({
        "source": source,
        "person_id": person_ids.get(c.subject_id).values,
        "visit_occurrence_id": visit_ids.get(c.hadm_id).values,
        "start": start, "end": end if end is not None else pd.Series(pd.NaT, index=c.index),
        "vocabulary_id": vocabulary_id, "code": code, "source_value": source_value,
        "description": description,
        "value": na if value is None else value,
        "value_num": pd.to_numeric(na if value_num is None else value_num, errors="coerce"),
        "unit": na if unit is None else unit, "default_domain": domain,
    }, index=c.index)


def frames(src, cfg, person_ids, visit_ids):
    """MIMIC 어댑터. builders.synthea_frames 와 같은 약속으로 (종류, DataFrame) 을 내놓는다."""
    n = cfg["etl"]["chunksize"]
    pat, adm = read(src, "patients"), read(src, "admissions")
    person_ids.assign(pat.subject_id)
    first = adm.sort_values("admittime").drop_duplicates("subject_id")
    race_col = "race" if "race" in adm else "ethnicity"
    race = pat.subject_id.map(dict(zip(first.subject_id, first[race_col]))).fillna("")
    yield "person", build_person(pat, race, person_ids)
    # v2.x 의 dod 는 병원 밖 사망(퇴원 1년 안)까지 담는다. 비어 있으면 원내 사망 시각을 쓴다.
    died = adm[adm.deathtime != ""].groupby("subject_id").deathtime.max()
    dod = pat.dod.where(pat.dod != "", pat.subject_id.map(died)).fillna("")
    yield "death", build_death(pat.assign(dod=dod), person_ids)
    visit_ids.assign(adm.hadm_id)
    yield "visit_occurrence", build_visits(adm, person_ids, visit_ids, cfg["visit_concept"])

    admit = dict(zip(adm.hadm_id, adm.admittime))
    disch = dict(zip(adm.hadm_id, adm.dischtime))
    titles = {}
    for name in ("d_icd_diagnoses", "d_icd_procedures"):
        d = read(src, name)
        if d is not None:
            titles[name] = dict(zip(d.icd_code.str.strip() + "|" + d.icd_version, d.long_title))
    labs = read(src, "d_labitems")
    label = dict(zip(labs.itemid, labs.label)) if labs is not None else {}

    def diagnoses(c):
        # 진단에는 날짜가 없다 → 입원 기간(admittime ~ dischtime)으로 둔다
        voc = c.icd_version.map(ICD_DIAG)
        key = c.icd_code.str.strip() + "|" + c.icd_version
        return events(c, "diagnoses_icd", person_ids, visit_ids,
                      to_ts(c.hadm_id.map(admit)), to_ts(c.hadm_id.map(disch)), voc,
                      [icd_dot(x, v) for x, v in zip(c.icd_code, voc)], c.icd_code.str.strip(),
                      key.map(titles.get("d_icd_diagnoses", {})), "Condition")

    def procedures(c):
        voc = c.icd_version.map(ICD_PROC)
        key = c.icd_code.str.strip() + "|" + c.icd_version
        return events(c, "procedures_icd", person_ids, visit_ids, to_ts(c.chartdate), None, voc,
                      [icd_dot(x, v) for x, v in zip(c.icd_code, voc)], c.icd_code.str.strip(),
                      key.map(titles.get("d_icd_procedures", {})), "Procedure")

    def prescriptions(c):
        # NDC 가 없으면 조회할 코드가 없다. *_source_value 에는 약 이름이라도 남긴다.
        ndc = ndc_code(c.ndc)
        return events(c, "prescriptions", person_ids, visit_ids, to_ts(c.starttime),
                      to_ts(c.stoptime), "NDC", ndc, ndc.fillna(c.drug), c.drug, "Drug")

    def labevents(c):
        lab = c.itemid.map(label).fillna("")
        return events(c, "labevents", person_ids, visit_ids, to_ts(c.charttime), None, LAB_VOCAB,
                      c.itemid, c.itemid + "|" + lab, lab, "Measurement",
                      value=c.value, value_num=c.valuenum, unit=c.valueuom)

    for name, fn in [("diagnoses_icd", diagnoses), ("procedures_icd", procedures),
                     ("prescriptions", prescriptions), ("labevents", labevents)]:
        path = find(src, name)
        if path is None:
            print(f"  (없음, 건너뜀) {name}")
            continue
        for chunk in read_chunks(path, n):
            yield "events", fn(chunk)
