"""eICU Collaborative Research Database Demo 어댑터.

| eICU | CDM |
|---|---|
| patient (uniquepid) | person |
| patient (patienthealthsystemstayid, 병원 입원 하나) | visit_occurrence |
| patient (hospitaldischargestatus = Expired) | death |
| diagnosis | condition_occurrence (ICD10CM, 없으면 ICD9CM) |
| medication | drug_exposure (HICL 코드는 Athena 에 없음 → concept 0, 약 이름을 source_value 에) |
| lab | measurement (검사 이름뿐, 표준 코드 없음 → concept 0) |

**eICU 에는 날짜가 없다.** 모든 시각이 ICU 입실 기준 분(offset)이고, 연도는 퇴원 연도만 있다.
그래서 병원 입원 시각을 '퇴원 연도 1월 1일 + hospitaladmittime24' 로 두고, ICU 입실 시각과
각 기록 시각을 offset 으로 계산한다. 연도 안의 날짜는 실제와 다르다. 같은 해에 입원이 여럿인
사람은 입원 순서가 실제와 다를 수 있다.
"""
import re
from pathlib import Path

import pandas as pd

from .builders import EHR, conform, read_chunks

GENDER = {"Male": 8507, "Female": 8532}
RACE = {"Caucasian": 8527, "African American": 8516, "Asian": 8515, "Native American": 8657}
HISPANIC = 38003563
LAB_VOCAB = "eICU lab"     # Athena 에 없는 이름. 조회에서 빠져 concept 0 이 된다.
HICL_VOCAB = "eICU HICL"


def read(src, name):
    for ext in (".csv.gz", ".csv"):
        p = Path(src) / f"{name}{ext}"
        if p.exists():
            return p
    return None


def unit_admit(pat):
    """ICU 입실 시각 = 병원 입원 시각 - hospitaladmitoffset(분, 음수). 병원 입원은 퇴원 연도 1월 1일로 둔다."""
    hosp = pd.to_datetime(pat.hospitaldischargeyear + "-01-01 " + pat.hospitaladmittime24, errors="coerce")
    return hosp - pd.to_timedelta(pd.to_numeric(pat.hospitaladmitoffset, errors="coerce"), unit="min")


def at(base, offset):
    return base + pd.to_timedelta(pd.to_numeric(offset, errors="coerce"), unit="min")


ICD9_SHAPE = re.compile(r"\d.*|E\d{3}(\.\d)?|V\d{2}(\.\d{1,2})?")


def split_icd(s):
    """'401.9, I10' → [('I10', 'ICD10CM')]. eICU 는 ICD9 와 ICD10 을 쉼표로 같이 적는다.

    모양으로 가른다: 숫자로 시작, E+숫자 3개(E849.7), V+숫자 2개(V45.81)는 ICD9CM, 나머지는 ICD10CM.
    - ICD9 한 개와 ICD10 한 개(같은 코드 반복은 하나로 본다)면 최신판인 ICD10 하나.
    - 그보다 많으면 원본 코딩인 ICD9 를 모두. ICD10 쪽은 ICD9 하나에 대한 후보 목록인 경우가 있어서다
      ('276.1, E87.0, E87.1' 저나트륨혈증에 고나트륨혈증 E87.0 이 같이 적혀 있다).
    - ICD9 가 없으면 ICD10 을 모두.
    잘못 가르면 용어 조회에서 빠져 미매핑으로 드러난다.
    """
    codes = list(dict.fromkeys(c.strip() for c in s.split(",") if c.strip()))
    icd9 = [c for c in codes if ICD9_SHAPE.fullmatch(c)]
    icd10 = [c for c in codes if c not in icd9]
    if len(icd9) == 1 and len(icd10) == 1:
        return [(icd10[0], "ICD10CM")]
    if icd9:
        return [(c, "ICD9CM") for c in icd9]
    return [(c, "ICD10CM") for c in icd10]


def events(c, source, person, visit, start, end, vocabulary_id, code, source_value, description, domain,
           value=None, value_num=None, unit=None):
    na = pd.Series(pd.NA, index=c.index, dtype="string")
    return pd.DataFrame({
        "source": source, "person_id": person, "visit_occurrence_id": visit,
        "start": start, "end": end if end is not None else pd.Series(pd.NaT, index=c.index),
        "vocabulary_id": vocabulary_id, "code": code, "source_value": source_value,
        "description": description,
        "value": na if value is None else value,
        "value_num": pd.to_numeric(na if value_num is None else value_num, errors="coerce"),
        "unit": na if unit is None else unit, "default_domain": domain,
    }, index=c.index)


def frames(src, cfg, person_ids, visit_ids):
    """builders.synthea_frames 와 같은 약속으로 (종류, DataFrame) 을 내놓는다."""
    n = cfg["etl"]["chunksize"]
    pat = pd.read_csv(read(src, "patient"), dtype=str, keep_default_na=False)
    pat["unit_admit"] = unit_admit(pat)
    pat["hosp_admit"] = at(pat.unit_admit, pat.hospitaladmitoffset)
    pat["hosp_disch"] = at(pat.unit_admit, pat.hospitaldischargeoffset)

    # person: 사람당 첫 ICU 입실의 값. '> 89' 는 90, 나이가 비면 출생연도를 알 수 없어 사람을 뺀다.
    first = pat.sort_values(["uniquepid", "unit_admit"]).drop_duplicates("uniquepid")
    age = pd.to_numeric(first.age.replace("> 89", "90"), errors="coerce")
    first = first[age.notna()]
    person_ids.assign(first.uniquepid)
    yield "person", conform(pd.DataFrame({
        "person_id": person_ids.get(first.uniquepid),
        "gender_concept_id": first.gender.map(GENDER).fillna(0),
        "year_of_birth": pd.to_numeric(first.hospitaldischargeyear) - age[age.notna()],
        "race_concept_id": first.ethnicity.map(RACE).fillna(0),
        "ethnicity_concept_id": (first.ethnicity == "Hispanic").map({True: HISPANIC, False: 0}),
        "person_source_value": first.uniquepid, "gender_source_value": first.gender,
        "race_source_value": first.ethnicity, "ethnicity_source_value": first.ethnicity,
        "gender_source_concept_id": 0, "race_source_concept_id": 0, "ethnicity_source_concept_id": 0,
    }), "person")

    # visit: 병원 입원 하나. 같은 입원에 ICU 입실이 여럿이면 가장 이른 입원 시각, 가장 늦은 퇴원 시각.
    pat = pat[pat.uniquepid.isin(first.uniquepid)]
    stay = pat.groupby("patienthealthsystemstayid").agg(
        uniquepid=("uniquepid", "first"), start=("hosp_admit", "min"), end=("hosp_disch", "max"),
        admit_src=("hospitaladmitsource", "first"), disch_loc=("hospitaldischargelocation", "first"),
        status=("hospitaldischargestatus", "first")).reset_index()
    visit_ids.assign(stay.patienthealthsystemstayid)
    vc = cfg["visit_concept"].get("inpatient", 0)
    yield "visit_occurrence", conform(pd.DataFrame({
        "visit_occurrence_id": visit_ids.get(stay.patienthealthsystemstayid),
        "person_id": person_ids.get(stay.uniquepid),
        "visit_concept_id": vc,
        "visit_start_date": stay.start, "visit_start_datetime": stay.start,
        "visit_end_date": stay.end.where(stay.end >= stay.start, stay.start),
        "visit_end_datetime": stay.end.where(stay.end >= stay.start, stay.start),
        "visit_type_concept_id": EHR, "visit_source_value": "hospital stay", "visit_source_concept_id": 0,
        "admitted_from_source_value": stay.admit_src, "discharged_to_source_value": stay.disch_loc,
    }), "visit_occurrence")

    dead = stay[stay.status == "Expired"].sort_values("end").drop_duplicates("uniquepid", keep="last")
    yield "death", conform(pd.DataFrame({
        "person_id": person_ids.get(dead.uniquepid), "death_date": dead.end, "death_datetime": dead.end,
        "death_type_concept_id": EHR}), "death")

    # 기록 → (person, visit, ICU 입실 시각)
    u = pat.patientunitstayid
    p_of = dict(zip(u, person_ids.get(pat.uniquepid)))
    v_of = dict(zip(u, visit_ids.get(pat.patienthealthsystemstayid)))
    t_of = dict(zip(u, pat.unit_admit))

    def ctx(c):
        u = c.patientunitstayid
        return u.map(p_of), u.map(v_of), u.map(t_of)

    def diagnosis(c):
        # 원본 한 행에서 코드가 여럿 나오면 행을 늘린다. 코드가 없으면 (None, None) 한 행.
        pairs = c.icd9code.map(lambda s: split_icd(s) or [(None, None)]).explode()
        c = c.loc[pairs.index].reset_index(drop=True)
        code = pd.Series([x[0] for x in pairs], dtype="object")
        voc = pd.Series([x[1] for x in pairs], dtype="object")
        p, v, t = ctx(c)
        # ICD 코드가 없는 진단은 진단 문자열만 있다 → 코드 없이 concept 0
        return events(c, "diagnosis", p, v, at(t, c.diagnosisoffset), None,
                      voc.fillna("eICU diagnosis"), code, code.fillna(c.diagnosisstring),
                      c.diagnosisstring, "Condition")

    def medication(c):
        c = c[c.drugordercancelled != "Yes"]  # 취소된 처방은 투약이 아니다
        p, v, t = ctx(c)
        name = c.drugname.where(c.drugname != "", "HICL " + c.drughiclseqno)
        return events(c, "medication", p, v, at(t, c.drugstartoffset), at(t, c.drugstopoffset), HICL_VOCAB,
                      c.drughiclseqno, name, c.drugname, "Drug")

    def lab(c):
        p, v, t = ctx(c)
        return events(c, "lab", p, v, at(t, c.labresultoffset), None, LAB_VOCAB, c.labname, c.labname,
                      c.labname, "Measurement", value=c.labresulttext, value_num=c.labresult,
                      unit=c.labmeasurenamesystem)

    for name, fn in [("diagnosis", diagnosis), ("medication", medication), ("lab", lab)]:
        path = read(src, name)
        if path is None:
            print(f"  (없음, 건너뜀) {name}")
            continue
        for chunk in read_chunks(path, n):
            yield "events", fn(chunk)
