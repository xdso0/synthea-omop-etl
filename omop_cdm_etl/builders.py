"""원본 한 덩어리(DataFrame) → CDM 행. 파일 입출력 없이 순수 함수로 둬서 테스트하기 쉽게 했다.

원본마다 다른 것은 어댑터(`synthea_frames`, `mimic.frames`)가 맡는다. 어댑터는 person, death,
visit_occurrence 행과 공통 모양의 이벤트(`normalize` 의 반환 모양)를 내놓고, 그 뒤
(`route_events`: 코드 매핑, 도메인별 분배, CDM 테이블 모양)는 원본과 상관없이 같다.

이벤트 테이블의 PK(condition_occurrence_id 등)는 여기서 비워 두고, DuckDB 에 적재할 때 매긴다.
"""
import pandas as pd

from .schema import DOMAIN_TABLE, EVENT_TABLES, TABLES

EHR = 32817  # Type Concept 'EHR'. 모든 *_type_concept_id 에 쓴다.

# OMOP 표준 concept (Gender / Race / Ethnicity 어휘). Synthea 값 → concept_id
GENDER = {"M": 8507, "F": 8532}
RACE = {"white": 8527, "black": 8516, "asian": 8515, "native": 8657, "hawaiian": 8557}
ETHNICITY = {"hispanic": 38003563, "nonhispanic": 38003564}

# Synthea 원본 파일별 설정. vocabulary 는 SYSTEM 컬럼이 없을 때 쓰는 기본값.
SOURCES = {
    "conditions": dict(domain="Condition", vocabulary="SNOMED", start="START", end="STOP"),
    "procedures": dict(domain="Procedure", vocabulary="SNOMED", start="START", end="STOP"),
    "medications": dict(domain="Drug", vocabulary="RxNorm", start="START", end="STOP"),
    "immunizations": dict(domain="Drug", vocabulary="CVX", start="DATE", end="DATE"),
    # observations 의 기본 도메인은 TYPE 에 따라 정한다(numeric → Measurement, 그 외 → Observation)
    "observations": dict(domain=None, vocabulary="LOINC", start="DATE", end=None),
}
# LOINC 'Cause of Death [US Standard Certificate of Death]'. VALUE 에 코드 없이 SNOMED 이름 글자만 있다.
CAUSE_OF_DEATH = "69453-9"
# Synthea 가 시뮬레이션 끝에 계산해 넣는 요약 지표. 잰 값이 아니고 사망 뒤 날짜로도 찍혀서 CDM 에서 뺀다.
SYNTHEA_METRICS = {"QALY", "QOLS", "DALY"}
SYSTEM_ALIAS = {"SNOMED-CT": "SNOMED", "http://snomed.info/sct": "SNOMED",
                "http://loinc.org": "LOINC", "http://www.nlm.nih.gov/research/umls/rxnorm": "RxNorm"}


def read_chunks(path, chunksize):
    yield from pd.read_csv(path, dtype=str, keep_default_na=False, chunksize=chunksize)


def to_ts(s):
    """'2016-12-28T22:25:54Z' 와 '2016-12-28' 둘 다 받는다. 빈 문자열은 NaT. UTC 로 두고 tz 는 뗀다."""
    return pd.to_datetime(s, utc=True, errors="coerce", format="ISO8601").dt.tz_localize(None)


def conform(df, table):
    """컬럼 순서·타입을 v5.3 정의에 맞춘다. 없는 컬럼은 NULL, 문자열은 정의된 길이로 자른다."""
    out = pd.DataFrame(index=df.index)
    for col, typ, _ in TABLES[table]:
        s = df[col] if col in df else pd.Series(pd.NA, index=df.index)
        if typ == "INTEGER":
            s = pd.to_numeric(s, errors="coerce").astype("Int64")
        elif typ == "NUMERIC":
            s = pd.to_numeric(s, errors="coerce").astype("float64")
        elif typ in ("DATE", "TIMESTAMP"):
            s = pd.to_datetime(s, errors="coerce")
            s = s.dt.normalize() if typ == "DATE" else s
        else:
            s = s.astype("string").replace("", pd.NA)
            if typ.startswith("VARCHAR("):
                s = s.str.slice(0, int(typ[8:-1]))
        out[col] = s
    return out.reset_index(drop=True)


def build_person(patients, person_ids):
    birth = to_ts(patients.BIRTHDATE)
    df = pd.DataFrame({
        "person_id": person_ids.get(patients.Id),
        "gender_concept_id": patients.GENDER.map(GENDER).fillna(0),
        "year_of_birth": birth.dt.year,
        "month_of_birth": birth.dt.month,
        "day_of_birth": birth.dt.day,
        "birth_datetime": birth,
        "race_concept_id": patients.RACE.map(RACE).fillna(0),
        "ethnicity_concept_id": patients.ETHNICITY.map(ETHNICITY).fillna(0),
        "person_source_value": patients.Id,
        "gender_source_value": patients.GENDER,
        "gender_source_concept_id": 0,
        "race_source_value": patients.RACE,
        "race_source_concept_id": 0,
        "ethnicity_source_value": patients.ETHNICITY,
        "ethnicity_source_concept_id": 0,
    })
    return conform(df, "person")


def build_death(patients, person_ids):
    dead = patients[patients.DEATHDATE.fillna("") != ""]
    d = to_ts(dead.DEATHDATE)
    df = pd.DataFrame({"person_id": person_ids.get(dead.Id), "death_date": d,
                       "death_datetime": d, "death_type_concept_id": EHR})
    return conform(df, "death")


def build_visits(encounters, person_ids, visit_ids, visit_concepts):
    start, end = to_ts(encounters.START), to_ts(encounters.STOP)
    end = end.fillna(start)
    df = pd.DataFrame({
        "visit_occurrence_id": visit_ids.get(encounters.Id),
        "person_id": person_ids.get(encounters.PATIENT),
        "visit_concept_id": encounters.ENCOUNTERCLASS.map(visit_concepts).fillna(0),
        "visit_start_date": start, "visit_start_datetime": start,
        "visit_end_date": end, "visit_end_datetime": end,
        "visit_type_concept_id": EHR,
        "visit_source_value": encounters.ENCOUNTERCLASS,
        "visit_source_concept_id": 0,
    })
    return conform(df, "visit_occurrence")


def normalize(chunk, source, person_ids, visit_ids):
    """원본 파일마다 다른 컬럼을 공통 모양으로 맞춘다.

    공통 모양: source, person_id, visit_occurrence_id, start, end, vocabulary_id, code(조회용),
    source_value(*_source_value 에 남길 값), description, value, value_num, unit, default_domain
    """
    spec = SOURCES[source]
    # 옛 Synthea(2020년 무렵)의 procedures.csv 는 START/STOP 대신 DATE 하나만 있다
    start = to_ts(chunk[spec["start"] if spec["start"] in chunk else "DATE"])
    end = (to_ts(chunk[spec["end"]]) if spec["end"] in chunk
           else pd.Series(pd.NaT, index=chunk.index, dtype="datetime64[ns]"))
    vocab = (chunk.SYSTEM.replace(SYSTEM_ALIAS) if "SYSTEM" in chunk
             else pd.Series(spec["vocabulary"], index=chunk.index))
    if source == "observations":
        numeric = chunk.TYPE == "numeric"
        default = numeric.map({True: "Measurement", False: "Observation"})
        value = chunk.VALUE
        unit = chunk.UNITS
    else:
        numeric = pd.Series(False, index=chunk.index)
        default = pd.Series(spec["domain"], index=chunk.index)
        value = unit = pd.Series(pd.NA, index=chunk.index, dtype="string")
    return pd.DataFrame({
        "source": source,
        "person_id": person_ids.get(chunk.PATIENT),
        "visit_occurrence_id": visit_ids.get(chunk.ENCOUNTER),
        "start": start, "end": end,
        "vocabulary_id": vocab, "code": chunk.CODE, "source_value": chunk.CODE,
        "description": chunk.DESCRIPTION,
        "value": value, "value_num": pd.to_numeric(value.where(numeric), errors="coerce"),
        "unit": unit, "default_domain": default,
    })


def map_codes(ev, lookup):
    """표준 concept 을 붙이고 들어갈 도메인을 정한다. 매핑 대상이 여럿이면 행이 여럿이 된다.

    표준 concept 의 도메인이 우리가 만드는 이벤트 테이블(DOMAIN_TABLE) 중 하나면 그쪽으로 보낸다.
    매핑이 없거나 도메인이 그 밖(Episode 등)이면 원본 파일의 기본 테이블에 남긴다.
    단 한 원본 행이 우리 테이블 도메인과 그 밖 도메인으로 같이 매핑되면(백혈병 ICD → Condition + Episode)
    그 밖 쪽은 버린다. 남기면 같은 진단이 condition 에 두 행으로 들어간다.
    """
    ev = ev.assign(_row=range(len(ev))).merge(lookup, how="left", left_on=["vocabulary_id", "code"],
                                              right_on=["vocabulary_id", "concept_code"]).drop(columns="concept_code")
    inside = ev.domain_id.isin(DOMAIN_TABLE.keys())
    ev = ev[inside | ~inside.groupby(ev._row).transform("any")].drop(columns="_row").reset_index(drop=True)
    ev["source_concept_id"] = ev.source_concept_id.fillna(0).astype("int64")
    ev["concept_id"] = ev.concept_id.fillna(0).astype("int64")
    ev["domain"] = ev.domain_id.where(ev.domain_id.isin(DOMAIN_TABLE.keys()), ev.default_domain)
    return ev


def to_table(ev, table, units):
    """공통 모양의 이벤트 → 특정 CDM 테이블 행."""
    p, start_col, end_col = EVENT_TABLES[table]
    df = pd.DataFrame({
        "person_id": ev.person_id,
        f"{p}_concept_id": ev.concept_id,
        start_col: ev.start,
        start_col.replace("_date", "_datetime"): ev.start,
        # 어댑터가 type 을 정해 넘기면 그것을, 아니면 EHR
        f"{p}_type_concept_id": ev["type_concept_id"] if "type_concept_id" in ev else EHR,
        "visit_occurrence_id": ev.visit_occurrence_id,
        f"{p}_source_value": ev.source_value,
        f"{p}_source_concept_id": ev.source_concept_id,
    })
    if table == "drug_exposure":
        # 종료일은 필수. 없거나 시작보다 앞서면 시작일로 두고, 원본 STOP 은 verbatim_end_date 에 남긴다.
        end = ev.end.where(ev.end >= ev.start, ev.start)
        df[end_col], df["drug_exposure_end_datetime"] = end, end
        df["verbatim_end_date"] = ev.end
    elif end_col:
        df[end_col], df[end_col.replace("_date", "_datetime")] = ev.end, ev.end
    if table in ("measurement", "observation"):
        df["value_as_number"] = ev.value_num
        df["unit_source_value"] = ev.unit
        has_unit = ev.unit.fillna("") != ""  # 단위가 있는데 UCUM 에 없으면 0, 단위가 없으면 NULL
        df["unit_concept_id"] = ev.unit.map(units).fillna(0).where(has_unit)
        if table == "measurement":
            df["value_source_value"] = ev.value
        else:
            df["value_as_string"] = ev.value.where(ev.value_num.isna())
    return conform(df, table)


def death_causes(ev, vocab):
    """사망원인 관찰 → death 의 cause_* 값. 'Overdose (disorder)' 에서 꼬리표를 떼고 SNOMED 이름과 맞춘다.

    유효한(폐기 안 된) SNOMED concept 중 이름이 정확히 하나 맞을 때만 쓴다. 못 찾거나 여럿이면 0.
    """
    name = ev.value.str.replace(r"\s*\([^()]*\)$", "", regex=True)
    c = vocab.concepts
    # ponytail: 사망원인 행이 있는 청크마다 SNOMED 전체를 거른다. 느려지면 이름 색인을 한 번만 만든다.
    hit = c[(c.vocabulary_id == "SNOMED") & (c.invalid_reason == "")
            & c.concept_name.str.lower().isin(set(name.str.lower()))]
    hit = hit.assign(k=hit.concept_name.str.lower()).drop_duplicates("k", keep=False)
    src = name.str.lower().map(dict(zip(hit.k, hit.concept_id))).fillna(0).astype("int64")
    std = vocab.lookup.dropna(subset=["concept_id"]).drop_duplicates("source_concept_id", keep=False)
    return pd.DataFrame({
        "person_id": ev.person_id, "cause_date": ev.start.dt.normalize(),
        "cause_source_value": name.str.slice(0, 50),
        "cause_concept_id": src.map(dict(zip(std.source_concept_id, std.concept_id))).fillna(0)
                               .astype("int64"),
        "cause_source_concept_id": src,
    }).reset_index(drop=True)


def build_events(chunk, source, vocab, person_ids, visit_ids):
    """Synthea 원본 한 덩어리 → route_events."""
    return route_events(normalize(chunk, source, person_ids, visit_ids), vocab)


def route_events(ev, vocab):
    """공통 모양의 이벤트 → ({테이블명: DataFrame}, 매핑 결과가 붙은 이벤트).

    이벤트 쪽은 통계·미매핑 보고용이고, 환자를 못 찾았거나 시작일이 없어 버린 행은 kept=False 로 남는다.
    이벤트 테이블에 넣지 않기로 한 행은 excluded 에 이유를 적는다(사망원인은 'death_cause' 로 따로 낸다).
    """
    ev = map_codes(ev, vocab.lookup)
    ev["excluded"] = None
    obs = ev.source == "observations"  # Synthea observations.csv 에만 있는 행들
    ev.loc[obs & ev.code.isin(SYNTHEA_METRICS), "excluded"] = "synthea_metric"
    ev.loc[obs & (ev.code == CAUSE_OF_DEATH), "excluded"] = "cause_of_death"
    valid = ev.person_id.notna() & ev.start.notna()
    ev["kept"] = valid & ev.excluded.isna()
    out = {DOMAIN_TABLE[d]: to_table(g, DOMAIN_TABLE[d], vocab.units)
           for d, g in ev[ev.kept].groupby("domain", sort=False)}
    cause = ev[valid & (ev.excluded == "cause_of_death")]
    if len(cause):
        out["death_cause"] = death_causes(cause, vocab)
    return out, ev


def synthea_frames(src, cfg, person_ids, visit_ids):
    """Synthea 어댑터. ("person" | "death" | "visit_occurrence" | "events", DataFrame) 를 차례로 내놓는다.

    순서가 중요하다: 사람 id 를 다 매긴 뒤 방문, 방문 id 를 다 매긴 뒤 이벤트.
    """
    n = cfg["etl"]["chunksize"]
    for chunk in read_chunks(src / "patients.csv", n):
        person_ids.assign(chunk.Id)
        yield "person", build_person(chunk, person_ids)
        yield "death", build_death(chunk, person_ids)
    for chunk in read_chunks(src / "encounters.csv", n):
        visit_ids.assign(chunk.Id)
        yield "visit_occurrence", build_visits(chunk, person_ids, visit_ids, cfg["visit_concept"])
    for source in SOURCES:
        path = src / f"{source}.csv"
        if not path.exists():
            print(f"  (없음, 건너뜀) {path.name}")
            continue
        for chunk in read_chunks(path, n):
            yield "events", normalize(chunk, source, person_ids, visit_ids)
