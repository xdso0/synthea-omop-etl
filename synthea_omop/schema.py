"""OMOP CDM v5.3 테이블 정의 (이 프로젝트가 만드는 8개 테이블만).

OHDSI CommonDataModel v5.3 DDL 을 보고 옮겨 적었다. 컬럼 순서와 NULL 여부를 그대로 따른다.
형식: (컬럼명, 타입, NOT NULL 여부)
"""

TABLES = {
    "person": [
        ("person_id", "INTEGER", True),
        ("gender_concept_id", "INTEGER", True),
        ("year_of_birth", "INTEGER", True),
        ("month_of_birth", "INTEGER", False),
        ("day_of_birth", "INTEGER", False),
        ("birth_datetime", "TIMESTAMP", False),
        ("race_concept_id", "INTEGER", True),
        ("ethnicity_concept_id", "INTEGER", True),
        ("location_id", "INTEGER", False),
        ("provider_id", "INTEGER", False),
        ("care_site_id", "INTEGER", False),
        ("person_source_value", "VARCHAR(50)", False),
        ("gender_source_value", "VARCHAR(50)", False),
        ("gender_source_concept_id", "INTEGER", False),
        ("race_source_value", "VARCHAR(50)", False),
        ("race_source_concept_id", "INTEGER", False),
        ("ethnicity_source_value", "VARCHAR(50)", False),
        ("ethnicity_source_concept_id", "INTEGER", False),
    ],
    "observation_period": [
        ("observation_period_id", "INTEGER", True),
        ("person_id", "INTEGER", True),
        ("observation_period_start_date", "DATE", True),
        ("observation_period_end_date", "DATE", True),
        ("period_type_concept_id", "INTEGER", True),
    ],
    "visit_occurrence": [
        ("visit_occurrence_id", "INTEGER", True),
        ("person_id", "INTEGER", True),
        ("visit_concept_id", "INTEGER", True),
        ("visit_start_date", "DATE", True),
        ("visit_start_datetime", "TIMESTAMP", False),
        ("visit_end_date", "DATE", True),
        ("visit_end_datetime", "TIMESTAMP", False),
        ("visit_type_concept_id", "INTEGER", True),
        ("provider_id", "INTEGER", False),
        ("care_site_id", "INTEGER", False),
        ("visit_source_value", "VARCHAR(50)", False),
        ("visit_source_concept_id", "INTEGER", False),
        ("admitting_source_concept_id", "INTEGER", False),
        ("admitting_source_value", "VARCHAR(50)", False),
        ("discharge_to_concept_id", "INTEGER", False),
        ("discharge_to_source_value", "VARCHAR(50)", False),
        ("preceding_visit_occurrence_id", "INTEGER", False),
    ],
    "condition_occurrence": [
        ("condition_occurrence_id", "INTEGER", True),
        ("person_id", "INTEGER", True),
        ("condition_concept_id", "INTEGER", True),
        ("condition_start_date", "DATE", True),
        ("condition_start_datetime", "TIMESTAMP", False),
        ("condition_end_date", "DATE", False),
        ("condition_end_datetime", "TIMESTAMP", False),
        ("condition_type_concept_id", "INTEGER", True),
        ("condition_status_concept_id", "INTEGER", False),
        ("stop_reason", "VARCHAR(20)", False),
        ("provider_id", "INTEGER", False),
        ("visit_occurrence_id", "INTEGER", False),
        ("visit_detail_id", "INTEGER", False),
        ("condition_source_value", "VARCHAR(50)", False),
        ("condition_source_concept_id", "INTEGER", False),
        ("condition_status_source_value", "VARCHAR(50)", False),
    ],
    "drug_exposure": [
        ("drug_exposure_id", "INTEGER", True),
        ("person_id", "INTEGER", True),
        ("drug_concept_id", "INTEGER", True),
        ("drug_exposure_start_date", "DATE", True),
        ("drug_exposure_start_datetime", "TIMESTAMP", False),
        ("drug_exposure_end_date", "DATE", True),
        ("drug_exposure_end_datetime", "TIMESTAMP", False),
        ("verbatim_end_date", "DATE", False),
        ("drug_type_concept_id", "INTEGER", True),
        ("stop_reason", "VARCHAR(20)", False),
        ("refills", "INTEGER", False),
        ("quantity", "NUMERIC", False),
        ("days_supply", "INTEGER", False),
        ("sig", "TEXT", False),
        ("route_concept_id", "INTEGER", False),
        ("lot_number", "VARCHAR(50)", False),
        ("provider_id", "INTEGER", False),
        ("visit_occurrence_id", "INTEGER", False),
        ("visit_detail_id", "INTEGER", False),
        ("drug_source_value", "VARCHAR(50)", False),
        ("drug_source_concept_id", "INTEGER", False),
        ("route_source_value", "VARCHAR(50)", False),
        ("dose_unit_source_value", "VARCHAR(50)", False),
    ],
    "procedure_occurrence": [
        ("procedure_occurrence_id", "INTEGER", True),
        ("person_id", "INTEGER", True),
        ("procedure_concept_id", "INTEGER", True),
        ("procedure_date", "DATE", True),
        ("procedure_datetime", "TIMESTAMP", False),
        ("procedure_type_concept_id", "INTEGER", True),
        ("modifier_concept_id", "INTEGER", False),
        ("quantity", "INTEGER", False),
        ("provider_id", "INTEGER", False),
        ("visit_occurrence_id", "INTEGER", False),
        ("visit_detail_id", "INTEGER", False),
        ("procedure_source_value", "VARCHAR(50)", False),
        ("procedure_source_concept_id", "INTEGER", False),
        ("modifier_source_value", "VARCHAR(50)", False),
    ],
    "measurement": [
        ("measurement_id", "INTEGER", True),
        ("person_id", "INTEGER", True),
        ("measurement_concept_id", "INTEGER", True),
        ("measurement_date", "DATE", True),
        ("measurement_datetime", "TIMESTAMP", False),
        ("measurement_time", "VARCHAR(10)", False),
        ("measurement_type_concept_id", "INTEGER", True),
        ("operator_concept_id", "INTEGER", False),
        ("value_as_number", "NUMERIC", False),
        ("value_as_concept_id", "INTEGER", False),
        ("unit_concept_id", "INTEGER", False),
        ("range_low", "NUMERIC", False),
        ("range_high", "NUMERIC", False),
        ("provider_id", "INTEGER", False),
        ("visit_occurrence_id", "INTEGER", False),
        ("visit_detail_id", "INTEGER", False),
        ("measurement_source_value", "VARCHAR(50)", False),
        ("measurement_source_concept_id", "INTEGER", False),
        ("unit_source_value", "VARCHAR(50)", False),
        ("value_source_value", "VARCHAR(50)", False),
    ],
    "observation": [
        ("observation_id", "INTEGER", True),
        ("person_id", "INTEGER", True),
        ("observation_concept_id", "INTEGER", True),
        ("observation_date", "DATE", True),
        ("observation_datetime", "TIMESTAMP", False),
        ("observation_type_concept_id", "INTEGER", True),
        ("value_as_number", "NUMERIC", False),
        ("value_as_string", "VARCHAR(60)", False),
        ("value_as_concept_id", "INTEGER", False),
        ("qualifier_concept_id", "INTEGER", False),
        ("unit_concept_id", "INTEGER", False),
        ("provider_id", "INTEGER", False),
        ("visit_occurrence_id", "INTEGER", False),
        ("visit_detail_id", "INTEGER", False),
        ("observation_source_value", "VARCHAR(50)", False),
        ("observation_source_concept_id", "INTEGER", False),
        ("unit_source_value", "VARCHAR(50)", False),
        ("qualifier_source_value", "VARCHAR(50)", False),
    ],
    "death": [
        ("person_id", "INTEGER", True),
        ("death_date", "DATE", True),
        ("death_datetime", "TIMESTAMP", False),
        ("death_type_concept_id", "INTEGER", True),
        ("cause_concept_id", "INTEGER", False),
        ("cause_source_value", "VARCHAR(50)", False),
        ("cause_source_concept_id", "INTEGER", False),
    ],
}

# death 는 DDL 상 PK 가 없지만 사람당 한 행이어야 하므로 person_id 를 키로 본다.
PRIMARY_KEY = {t: cols[0][0] for t, cols in TABLES.items()}

# 이벤트 테이블: (접두어, 시작일, 종료일). 접두어로 {p}_concept_id 등 컬럼 이름이 정해진다.
EVENT_TABLES = {
    "condition_occurrence": ("condition", "condition_start_date", "condition_end_date"),
    "drug_exposure": ("drug", "drug_exposure_start_date", "drug_exposure_end_date"),
    "procedure_occurrence": ("procedure", "procedure_date", None),
    "measurement": ("measurement", "measurement_date", None),
    "observation": ("observation", "observation_date", None),
}

# 표준 개념의 domain_id → 들어갈 CDM 테이블
DOMAIN_TABLE = {
    "Condition": "condition_occurrence",
    "Drug": "drug_exposure",
    "Procedure": "procedure_occurrence",
    "Measurement": "measurement",
    "Observation": "observation",
}


def ddl(constraints=True):
    """DuckDB 용 CREATE TABLE. NUMERIC 만 DOUBLE 로 바꾼다:
    DuckDB 에서 정밀도 없는 NUMERIC 은 DECIMAL(18,3) 이라 검사값의 소수 넷째 자리부터 잘린다."""
    out = []
    for table, cols in TABLES.items():
        body = ",\n  ".join(
            f"{c} {'DOUBLE' if t == 'NUMERIC' else t}{' NOT NULL' if nn and constraints else ''}"
            for c, t, nn in cols
        )
        out.append(f"CREATE TABLE {table} (\n  {body}\n);")
    return "\n".join(out)
