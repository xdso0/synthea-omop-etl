# synthea-omop-etl

![tests](https://github.com/xdso0/synthea-omop-etl/actions/workflows/tests.yml/badge.svg)

Synthea 가 만든 가상 환자 CSV 를 OMOP CDM v5.3 으로 바꾸는 작은 ETL 입니다.
변환 결과는 DuckDB 파일 하나와 테이블별 Parquet 으로 나오고, 직접 짠 품질 검사(QC)를 돌려서
몇 건이 어떤 규칙에 걸렸는지 숫자로 남깁니다.

실제 환자 데이터는 쓰지 않습니다. 입력은 공개된 Synthea 샘플이고, 용어(vocabulary)는 각자 받아서
경로만 설정 파일에 적는 방식입니다. 저장소에는 데이터도 용어 파일도 들어 있지 않습니다.

## 흐름

```mermaid
flowchart LR
  A[Synthea CSV] -->|청크 단위로 읽기| B[builders<br/>UUID→정수 id<br/>코드→표준 concept<br/>도메인별로 분배]
  V[CONCEPT<br/>CONCEPT_RELATIONSHIP] --> B
  B --> S[staging parquet]
  S --> D[(DuckDB<br/>CDM v5.3 DDL)]
  D --> P[테이블별 parquet]
  D --> Q[qc.py]
  Q --> R[reports/qc_report.md]
  B --> U[reports/unmapped_codes.csv]
```

| 원본 (Synthea) | CDM 테이블 |
|---|---|
| patients | person, death |
| encounters | visit_occurrence |
| conditions | condition_occurrence (표준 도메인에 따라 observation 등으로도 감) |
| medications, immunizations | drug_exposure |
| procedures | procedure_occurrence (Measurement 로 매핑되면 measurement, Device 면 device_exposure 로) |
| observations | TYPE=numeric 은 measurement, text 는 observation 이 기본값. 표준 도메인이 있으면 그쪽. 사망원인(LOINC 69453-9)은 death 로, QALY·DALY·QOLS 는 넣지 않음 |
| (모든 이벤트) | observation_period |

## 준비물

### 1. Synthea CSV

공식 샘플을 받아 `data/synthea/` 에 풉니다. 아래 결과는 이 두 파일로 돌린 것입니다.

- `synthea_sample_data_csv_latest.zip` (환자 112명, 최근 형식)
- `synthea_sample_data_csv_apr2020.zip` (환자 1,171명, 2020년 형식. procedures 에 START/STOP 대신 DATE 만 있음)

둘 다 https://synthea.mitre.org/downloads 에서 받을 수 있습니다. Synthea 를 직접 돌려 `--exporter.csv.export=true`
로 만든 CSV 도 같은 형식입니다. 필요한 파일은 patients, encounters, conditions, medications,
immunizations, procedures, observations 일곱 개입니다.

### 2. Vocabulary

**제대로 쓰려면 Athena 에서 받습니다.** https://athena.ohdsi.org 에 가입하고 SNOMED, LOINC, RxNorm,
CVX, UCUM 을 골라 내려받아 압축을 푼 폴더를 `vocab_dirs` 에 적으면 됩니다. Athena 원본은 탭 구분이고
따옴표를 그대로 두는 형식인데, 첫 줄에 탭이 있으면 그 형식으로 읽게 해 뒀습니다.
Athena 이용 약관상 용어 파일은 재배포할 수 없어서 이 저장소에는 넣지 않았고 `.gitignore` 로 막아 두었습니다.

**이번 결과에 쓴 것은 Athena 전체가 아니라 부분집합입니다.** OHDSI 가 테스트용으로 공개한
[EunomiaDatasets](https://github.com/OHDSI/EunomiaDatasets) (Apache-2.0) 안의 용어 테이블을 썼습니다.

```bash
mkdir -p vocab && cd vocab
curl -LO https://raw.githubusercontent.com/OHDSI/EunomiaDatasets/main/datasets/Synthea27Nj/Synthea27Nj_5.4.zip
curl -LO https://raw.githubusercontent.com/OHDSI/EunomiaDatasets/main/datasets/GiBleed/GiBleed_5.3.zip
# Synthea27Nj_5.4.zip 의 CONCEPT.csv, CONCEPT_RELATIONSHIP.csv → vocab/synthea27nj/
# GiBleed_5.3.zip 의 GiBleed_5.3/CONCEPT.csv, CONCEPT_RELATIONSHIP.csv → vocab/gibleed/
```

Synthea27Nj 쪽은 환자 27명 데이터에 실제로 나온 concept 만 담은 2,294개짜리이고, GiBleed 에서
Gender 와 CVX(백신) concept 을 보탰습니다. 합쳐서 2,436개입니다. 그래서 아래 매핑률은
**이 ETL 의 성능이 아니라 이 부분집합이 원본 코드를 얼마나 덮는지**를 보여 주는 숫자입니다.
Athena 전체로 같은 코드를 돌린 결과는 [아래](#athena-전체-용어로-돌린-결과)에 따로 적었습니다.

## 실행

```bash
pip install -r requirements.txt
python -m synthea_omop run --config config.example.toml   # 변환 + QC
python -m synthea_omop qc  --config config.example.toml   # QC 만 다시
python -m pytest                                          # 테스트
```

Python 3.11 이상(표준 라이브러리 `tomllib`). 결과물 위치:

- `output/cdm.duckdb` CDM 테이블 10개 + QC 용 `concept`
- `output/parquet/<table>.parquet`
- `output/id_maps/person.csv`, `visit_occurrence.csv` UUID 와 정수 id 대응표
- `reports/qc_report.md`, `reports/unmapped_codes.csv`, `reports/run_summary.json`

## 결과

Windows 10, 12 스레드 CPU 에서 한 번씩 돌린 값입니다. 실행 시간은 용어 로딩부터 Parquet 내보내기까지 전체입니다.

### 테이블별 행 수

| 테이블 | latest (112명) | apr2020 (1,171명) |
|---|---:|---:|
| person | 112 | 1,171 |
| observation_period | 112 | 1,171 |
| visit_occurrence | 7,548 | 53,346 |
| condition_occurrence | 3,167 | 7,744 |
| drug_exposure | 8,103 | 58,467 |
| procedure_occurrence | 15,907 | 27,862 |
| device_exposure | 9 | 0 |
| measurement | 58,503 | 262,946 |
| observation | 28,619 | 14,123 |
| death | 12 | 171 |
| **실행 시간** | 6.7초 | 16.1초 |

환자나 시작일을 못 찾아 버린 행은 0건입니다. 일부러 이벤트 테이블에 넣지 않은 행은 두 종류이고,
건수를 `run_summary.json` 의 `sources.observations.excluded` 에 남깁니다.

| 넣지 않은 행 | latest | apr2020 | 간 곳 |
|---|---:|---:|---|
| QALY, DALY, QOLS (`synthea_metric`) | 3,213 | 30,363 | 없음. Synthea 가 계산한 요약 지표라 잰 값이 아님 |
| 사망원인 LOINC 69453-9 (`cause_of_death`) | 12 | 16 | death.cause_* |

이 둘을 빼면 원본 행 수와 CDM 행 수 합계가 같습니다(한 코드가 표준 concept 여럿으로 매핑되는 경우가
이 데이터에는 없습니다).

### 원본 파일별 매핑률

| 원본 | latest 매핑률 | 미매핑 코드 수 / 전체 코드 수 | apr2020 매핑률 | 미매핑 코드 수 / 전체 |
|---|---:|---:|---:|---:|
| conditions | 59.3% | 48 / 188 | 96.2% | 1 / 129 |
| procedures | 56.7% | 140 / 259 | 96.1% | 7 / 137 |
| medications | 88.8% | 39 / 139 | 81.7% | 4 / 131 |
| immunizations | 88.2% | 5 / 21 | 96.2% | 2 / 18 |
| observations | 96.1% | 37 / 211 | 98.4% | 2 / 121 |
| encounters (visit) | 97.8% | home, virtual, snf, hospice | 100% | - |

apr2020 쪽이 훨씬 잘 맞는 것은 Eunomia 용어 부분집합이 비슷한 시기 Synthea 데이터에서 뽑혔기 때문으로 보입니다.
latest 에서 많이 빠지는 것은 치과 시술(SNOMED 1260009003 등)처럼 Eunomia 부분집합에 없는 코드들입니다.
observations 매핑률은 QALY, DALY, QOLS 와 사망원인을 뺀 행 기준입니다. QALY 류는 Synthea 가 자체로 만든
코드라 LOINC 가 아니고, Athena 전체를 써도 매핑되지 않습니다.

### 도메인 재배치

표준 concept 의 도메인을 따라 원래 파일과 다른 테이블로 간 행 수입니다.

| 원본 → 테이블 | latest | apr2020 |
|---|---:|---:|
| conditions → observation | 850 | 639 |
| procedures → measurement | 3,104 | 6,899 |
| procedures → observation | 225 | 250 |
| procedures → device_exposure | 9 | 0 |
| procedures → condition_occurrence | 0 | 7 |
| observations → procedure_occurrence | 0 | 37 |

latest 의 conditions → observation 850행은 고용 상태(Full-time employment 270, Part-time employment 172,
Not in labor force 98), 교육 수준, 폭력 노출 같은 사회적 요인 코드가 대부분입니다.

### QC

판정하는 검사 91개(허용 오차 없음, 1건이라도 걸리면 FAIL)와 수치만 보는 INFO 19개입니다.

| | latest | apr2020 |
|---|---:|---:|
| PASS | 90 | 87 |
| FAIL | 1 | 4 |
| INFO | 19 | 19 |

FAIL 내용은 이렇습니다. 처음 공개한 판(v1)에서는 latest 도 FAIL 4개였고, 그중 고친 것과 남긴 것을 나눠 적습니다.

- **after_death, visit_occurrence** (latest 12행, apr2020 9행). 남겨 둔 FAIL 입니다.
  latest 에서는 사망한 12명 모두 사망 2~8일 뒤에 wellness 방문이 하나씩 있습니다. 사망원인 기록이 이 방문에
  붙어 있어서 사망진단 절차로 보입니다. 방문 자체는 원본에 있는 사실이라 지우거나 날짜를 당기지 않았고,
  분석할 때 걸러야 할 행이 있다는 걸 QC 가 드러내게 뒀습니다.
- **after_death, 그 밖의 테이블** (apr2020: drug 9, procedure 13, measurement 2). 남겨 둔 FAIL 입니다.
  33행 모두 사망 다음 날, 그것도 UTC 기준 00시~02시대(최대 02:59)입니다. DEATHDATE 는 시각 없는 날짜이고
  이벤트 시각은 UTC 라서, 미국 동부(UTC-5) 현지 시각으로는 사망 당일 저녁입니다. 시간대 차이로 날짜가 하루
  밀린 것으로 보입니다. Synthea 가 DEATHDATE 를 어느 시간대로 쓰는지는 문서로 확인하지 못해서 날짜를 고치지는
  않았습니다.
- 고친 것 (v1 → 지금)
  - **사망원인이 observation 에 있던 것** (latest 12행). LOINC 69453-9 의 VALUE 에는 코드 없이
    'Overdose (disorder)' 같은 SNOMED 이름만 있습니다. 꼬리표를 떼고 폐기되지 않은 SNOMED concept 이름과
    **정확히 하나** 맞을 때만 death.cause_source_concept_id 와 cause_concept_id 를 채우고, 못 찾으면 0 입니다.
    이름은 cause_source_value 에 둡니다. latest 는 12명 중 7명, apr2020 은 사망원인이 있는 16명 모두 맞았습니다.
    latest 의 나머지 5명(Overdose 등)은 쓴 용어 부분집합에 그 이름의 concept 이 없어서입니다.
  - **QALY, DALY, QOLS 가 measurement 에 있던 것** (latest 9행이 사망 3~149일 뒤 날짜). 잰 값이 아니라
    Synthea 가 계산해 넣는 요약 지표라 CDM 에 넣지 않고 건수만 남깁니다.
  - **domain_conformance:procedure_concept_id** (latest 9행). SNOMED 261352009 "Face mask" 가 Device 도메인이라
    procedure_occurrence 에 있으면 안 됩니다. device_exposure 테이블을 만들어 그쪽으로 보냅니다.

나머지 검사(PK 중복, person/visit 외래키, 방문과 이벤트의 사람 일치, 필수값 NULL, 표준 concept 여부,
종료일 ≥ 시작일, 출생 전 이벤트, 관찰기간 밖 이벤트)는 두 데이터 모두 0건입니다.
INFO 의 `concept_not_in_vocab:race_concept_id` 가 100% 인 것은 Race concept(8527 등)이 쓴 용어 부분집합에
없어서입니다. 값 자체는 OMOP 표준 id 를 코드에 적어 넣었습니다.

### Athena 전체 용어로 돌린 결과

같은 코드와 설정에서 `vocab_dirs` 만 2026년 10월에 Athena 에서 받은 전체 용어(concept 10,167,185개)로 바꿔
돌린 값입니다. Visit 매핑(`[visit_concept]`)은 위와 같게 두었습니다.

| 원본 | latest 매핑률 | 미매핑 코드 / 전체 | apr2020 매핑률 | 미매핑 코드 / 전체 |
|---|---:|---:|---:|---:|
| conditions | 99.6% | 3 / 188 | 98.5% | 2 / 129 |
| procedures | 99.5% | 2 / 259 | 99.1% | 2 / 137 |
| medications | 100% | 0 / 139 | 100% | 0 / 131 |
| immunizations | 100% | 0 / 21 | 100% | 0 / 18 |
| observations | 99.8% | 4 / 211 | 99.97% | 8 / 121 |
| 사망원인 | 11 / 12명 | | 16 / 16명 | |
| **QC** | 89 PASS, 2 FAIL | | 86 PASS, 5 FAIL | |
| **실행 시간** | 7분 6초 | | 12분 39초 | |

- 부분집합에서 60% 안팎이던 conditions, procedures 가 98~100% 로 오릅니다. 앞의 낮은 매핑률이 코드 문제가
  아니라 용어 범위 문제였다는 확인입니다.
- latest 에 남은 미매핑은 LOINC 로 표시됐지만 SNOMED 코드로 보이는 시력 검사(413077008 등), Synthea 가
  만든 가짜 코드(X9999-1, X9999-2), 치과 시술 1개 등입니다. 원본 표기가 틀린 것은 고치지 않았습니다.
- 사망원인 1명(Chronic obstructive bronchitis)은 Athena 에도 그 이름의 유효한 concept 이 없습니다.
- **새로 생긴 FAIL 은 domain_conformance 하나씩입니다.** latest observation 1행(LOINC 70006-2), apr2020
  measurement 51행(LOINC 75443-2). 둘 다 표준 도메인이 Note 인데, 이 ETL 은 note 테이블을 만들지 않아서
  원래 자리에 남았고 QC 가 잡은 것입니다. 부분집합에는 이 concept 이 없어서 드러나지 않았습니다.
  나머지 FAIL 은 위의 after_death 와 같습니다.
- 시간은 대부분 용어 파일을 읽는 데 씁니다. 부분집합으로는 수 초입니다.

## 내가 결정한 것

**UUID 를 정수로 바꾸는 대응표를 파일로 남긴다.** CDM v5.3 의 person_id, visit_occurrence_id 는 INTEGER 라
Synthea 의 UUID 를 그대로 못 넣습니다. 해시로 줄이면 충돌 가능성이 남고, 매번 순서대로 번호를 매기면
데이터가 늘었을 때 기존 사람의 번호가 바뀝니다. 그래서 `output/id_maps/*.csv` 에 대응표를 두고,
처음 보는 UUID 만 (최대값 + 1) 부터 붙입니다. 번호는 입력에 처음 나온 순서라 청크 크기를 바꿔도 같습니다.
condition_occurrence_id 같은 이벤트 PK 는 DuckDB 에 넣을 때 모든 컬럼 기준 정렬 순서로 매겨서
재실행해도 같은 번호가 나옵니다. 테스트(`test_rerun_and_chunksize_give_identical_ids`)로 확인합니다.

**원본 파일이 아니라 표준 concept 의 도메인으로 테이블을 정한다.** OMOP 의 약속은 "concept 이 어느 도메인이냐가
행이 들어갈 테이블을 정한다" 입니다. Synthea 의 conditions 에는 고용 상태, 교육 수준 같은 finding 이 섞여 있고
procedures 에는 검사(Measurement)가 섞여 있습니다. 파일 이름대로 넣으면 condition_occurrence 에
"Full-time employment" 가 들어가 질환 코호트가 오염됩니다. 다만 만드는 여섯 개 이벤트 테이블(condition,
drug, procedure, device, measurement, observation) 밖의 도메인(Episode 등)은 원래 자리에 두고 QC 에서 드러나게 했습니다.

**매핑 안 된 행도 버리지 않고 concept_id 0 으로 남긴다.** 버리면 원본과 행 수가 안 맞아도 이유를 알 수 없고,
나중에 용어를 보강해도 다시 돌리기 전엔 그 기록이 없던 일이 됩니다. `*_source_value` 에 원래 코드를 두고,
코드가 vocab 에 있기는 하지만 표준 매핑이 없으면 `*_source_concept_id` 도 채웁니다.
어떤 코드가 몇 건 빠졌는지는 `reports/unmapped_codes.csv` 에 건수 순으로 나옵니다.

**청크 단위로 읽고 DuckDB 가 마무리한다.** 원본 CSV 는 `chunksize` 행씩 읽어서 바로 staging parquet 조각으로
씁니다. 메모리에는 한 청크와 id 대응표만 올라갑니다. PK 부여, observation_period 계산, 타입 맞추기는
DuckDB 에서 SQL 로 합니다. 이번 데이터 크기라면 pandas 로 한 번에 읽어도 되지만, Synthea 를 수만 명 규모로
생성하면 observations.csv 가 수 GB 가 되니 처음부터 그 구조로 짰습니다. 단 vocabulary 는 통째로 메모리에 올립니다.

그 밖에 작게 정한 것들:
- 약 종료일이 없거나 시작일보다 앞서면 시작일로 두고, 원본 STOP 은 `verbatim_end_date` 에 남겼습니다.
- `*_type_concept_id` 는 모두 32817 (EHR).
- DuckDB 에서 `NUMERIC` 은 DECIMAL(18,3) 이라 검사값이 소수 셋째 자리에서 잘립니다. 그래서 그 컬럼만 DOUBLE 로 만들었습니다.
- 시각은 Synthea 원본대로 UTC 입니다.

## 한계

- **결과 표의 기본값은 용어 부분집합입니다.** Athena 전체로 돌린 값은 따로 적었습니다. 전체 용어도 통째로
  메모리에 올립니다(이번 PC 는 64GB). 필요한 어휘만 골라 읽는 기능은 없고, 메모리 사용량은 재지 않았습니다.
- **만드는 테이블이 10개뿐입니다.** note, provider, care_site, location, cost, payer_plan_period,
  drug_era, condition_era 는 없습니다. allergies, careplans, devices, imaging_studies, supplies 는 읽지 않습니다.
- **Visit 매핑이 거칩니다.** home, virtual, snf, hospice 는 쓴 용어에 해당 Visit concept 이 없어서 0 입니다
  (latest 169행). Athena 전체를 쓰면 `config.example.toml` 의 `[visit_concept]` 에 채우면 됩니다.
- **observation_period 는 사람당 한 구간**입니다. 기록된 첫 이벤트부터 마지막 이벤트까지이고, 보험 가입 기간
  (payer_transitions)으로 나누지 않았습니다.
- **'Maps to value' 를 쓰지 않습니다.** 질문과 답이 짝을 이루는 매핑(예: 흡연 상태 = 비흡연)을 value_as_concept_id 로
  풀지 않고 텍스트로 value_as_string 에 둡니다.
- **사망원인은 이름 글자로 맞춥니다.** Synthea 가 코드를 주지 않아서입니다. 이름이 바뀐 concept 은 못 찾고 0 이 됩니다.
- **QC 는 DataQualityDashboard 를 대신하지 않습니다.** 직접 고른 핵심 규칙만 SQL 로 짠 것입니다.
  다음 단계로 OHDSI DataQualityDashboard(R)를 이 DuckDB 에 돌려 보는 것을 생각하고 있습니다.

## 구성

```
synthea_omop/
  schema.py    CDM v5.3 테이블 정의(10개)와 DuckDB DDL
  vocab.py     CONCEPT, CONCEPT_RELATIONSHIP 읽기, source code → 표준 concept 조회표
  ids.py       UUID → 정수 id 대응표
  builders.py  원본 한 청크 → CDM 행 (순수 함수)
  etl.py       설정 읽기, 청크 읽기, staging, DuckDB 적재, 보고서
  qc.py        품질 검사와 qc_report.md
  __main__.py  CLI
tests/         손으로 만든 작은 Synthea 형식 fixture 와 테스트 14개
```

## 라이선스

이 저장소의 코드는 MIT 입니다 (`LICENSE`).

| 의존성 | 용도 | 라이선스 |
|---|---|---|
| pandas | CSV 읽기, 변환 | BSD-3-Clause |
| pyarrow | Parquet 쓰기 | Apache-2.0 |
| duckdb | CDM 데이터베이스, QC | MIT |
| pytest | 테스트 | MIT |

| 데이터 (저장소에 없음) | 라이선스 |
|---|---|
| Synthea 샘플 CSV | Apache-2.0 |
| OHDSI EunomiaDatasets | Apache-2.0 (안의 용어는 원 용어집 조건을 따름) |
| Athena vocabulary | Athena 이용 약관, 재배포 불가 |
