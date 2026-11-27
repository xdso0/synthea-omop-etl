# synthea-omop-etl

공개 데이터 두 가지를 OMOP CDM v5.3 으로 바꾸는 작은 ETL 입니다.

- **Synthea** 가 만든 가상 환자 CSV
- **MIMIC-IV Clinical Database Demo** (PhysioNet 공개 데모, 환자 100명, ODbL)

변환 결과는 DuckDB 파일 하나와 테이블별 Parquet 으로 나오고, 직접 짠 품질 검사(QC)를 돌려서
몇 건이 어떤 규칙에 걸렸는지 숫자로 남깁니다. MIMIC 데모는 PhysioNet 에 공개된 공식 OMOP 판과
행 수와 concept 겹침을 비교했습니다.

저장소에는 데이터도 용어 파일도 들어 있지 않습니다. 각자 받아서 경로만 설정 파일에 적는 방식입니다.

## 흐름

원본마다 다른 것은 어댑터 하나가 맡고, 공통 모양의 이벤트가 된 뒤로는 원본과 상관없이 같은 코드를 탑니다.

```mermaid
flowchart LR
  A1[Synthea CSV] --> S1[synthea 어댑터<br/>builders.py]
  A2[MIMIC-IV demo<br/>hosp/*.csv.gz] --> S2[mimic_demo 어댑터<br/>mimic.py]
  S1 -->|person, death, visit| ST[staging parquet]
  S2 -->|person, death, visit| ST
  S1 -->|공통 이벤트| R[route_events<br/>코드→표준 concept<br/>표준 도메인별로 분배]
  S2 -->|공통 이벤트| R
  V[CONCEPT<br/>CONCEPT_RELATIONSHIP] --> R
  R --> ST
  ST --> D[(DuckDB<br/>CDM v5.3 DDL)]
  D --> P[테이블별 parquet]
  D --> Q[qc.py → qc_report.md]
  R --> U[unmapped_codes.csv]
```

어댑터는 `("person" | "death" | "visit_occurrence" | "events", DataFrame)` 을 차례로 내놓는 제너레이터입니다.
공통 이벤트 모양은 `source, person_id, visit_occurrence_id, start, end, vocabulary_id, code, source_value,
description, value, value_num, unit, default_domain` 입니다. `code` 는 용어 조회에 쓰는 값이고
`source_value` 는 `*_source_value` 에 남기는 값입니다(MIMIC 에서는 둘이 다릅니다. 아래 참고).
원본은 설정 파일의 `source = "synthea" | "mimic_demo"` 로 고릅니다.

### Synthea

| 원본 | CDM 테이블 |
|---|---|
| patients | person, death |
| encounters | visit_occurrence |
| conditions | condition_occurrence (표준 도메인에 따라 observation 등으로도 감) |
| medications, immunizations | drug_exposure |
| procedures | procedure_occurrence (Measurement 로 매핑되면 measurement 로) |
| observations | TYPE=numeric 은 measurement, text 는 observation 이 기본값. 표준 도메인이 있으면 그쪽 |
| (모든 이벤트) | observation_period |

### MIMIC-IV demo (hosp 모듈)

| 원본 | CDM 테이블 | 조회 코드 |
|---|---|---|
| patients | person, death | |
| admissions | visit_occurrence | |
| diagnoses_icd | condition_occurrence (표준 도메인에 따라 observation 등) | ICD9CM / ICD10CM (icd_version) |
| procedures_icd | procedure_occurrence | ICD9Proc / ICD10PCS |
| prescriptions | drug_exposure | NDC |
| labevents | measurement | 없음 (concept 0, 아래 참고) |
| (모든 이벤트) | observation_period | |

이벤트는 hadm_id 로 방문에 붙습니다. hadm_id 가 없는 검사(외래 검사)는 visit_occurrence_id 가 비어 있습니다.
icu 모듈(chartevents 등)은 읽지 않습니다.

## 준비물

### 1. Synthea CSV

공식 샘플을 받아 `data/synthea/` 에 풉니다. 아래 결과는 이 두 파일로 돌린 것입니다.

- `synthea_sample_data_csv_latest.zip` (환자 112명, 최근 형식)
- `synthea_sample_data_csv_apr2020.zip` (환자 1,171명, 2020년 형식. procedures 에 START/STOP 대신 DATE 만 있음)

둘 다 https://synthea.mitre.org/downloads 에서 받을 수 있습니다. 필요한 파일은 patients, encounters,
conditions, medications, immunizations, procedures, observations 일곱 개입니다.

### 2. MIMIC-IV Clinical Database Demo

https://physionet.org/content/mimic-iv-demo/ 는 로그인 없이 받을 수 있습니다(ODbL). 결과는 v2.2 로 돌렸고,
공식 OMOP 판이 v1.0 에서 만들어졌기 때문에 비교용으로 v1.0 도 돌렸습니다.

```bash
B=https://physionet.org/files/mimic-iv-demo/2.2
mkdir -p data/mimic_demo/hosp && cd data/mimic_demo
curl -O $B/SHA256SUMS.txt
for f in patients admissions diagnoses_icd procedures_icd prescriptions labevents \
         d_icd_diagnoses d_icd_procedures d_labitems; do curl -o hosp/$f.csv.gz $B/hosp/$f.csv.gz; done
```

v1.0 은 patients, admissions 가 `core/` 아래에 있습니다. 어댑터가 `hosp/`, `core/`, 폴더 바로 아래를 차례로 찾습니다.

**MIMIC 의 날짜는 가짜입니다.** 재식별을 막으려고 환자마다 날짜를 미래(2100~2200년대)로 옮겨 두었고,
나이도 anchor_year 시점의 anchor_age 만 줍니다. 그래서 `year_of_birth = anchor_year - anchor_age` 로 넣었고
월과 일은 비워 두었습니다. 실제 출생 연도와는 0~1년 어긋날 수 있고, 89세 넘는 환자는 91세로 묶여 있습니다.
날짜 사이 간격(재원 기간 등)은 환자 안에서 보존되지만 달력 연도나 계절로 분석하면 안 됩니다.

### 3. Vocabulary

**Athena 전체.** https://athena.ohdsi.org 에서 용어집을 골라 받아 압축을 풉니다. Athena 원본은 탭 구분이고
따옴표를 그대로 두는 형식인데, 첫 줄에 탭이 있으면 그 형식으로 읽게 해 뒀습니다. 이용 약관상 재배포할 수 없어서
저장소에는 넣지 않았고 `.gitignore` 로 막아 두었습니다.

위치는 PC 마다 다르니 설정 파일을 `*.local.toml` 로 복사해서 `vocab_dirs` 만 고쳐 씁니다(이 이름은 `.gitignore` 에 있음).

```bash
cp config.mimic_demo.toml config.mimic_demo.local.toml   # vocab_dirs 를 Athena 폴더로
```

CONCEPT_RELATIONSHIP 이 수 GB 라 통째로 올리지 않습니다. 설정의 `[etl] vocabularies` 에 적은 용어집의 concept 과,
거기서 'Maps to' 로 가는 대상만 남깁니다. 파일은 DuckDB 가 스트리밍으로 읽어서 거르고, 걸러진 행만 pandas 로 넘어옵니다.
대상 용어집(SNOMED, RxNorm 등)은 필터에 없어도 자동으로 따라옵니다. Gender, Race, Ethnicity, Visit, UCUM 은
QC 의 도메인 검사와 단위 매핑에 쓰이니 같이 적어야 합니다.

**Eunomia 부분집합.** 처음 결과는 OHDSI 가 테스트용으로 공개한 [EunomiaDatasets](https://github.com/OHDSI/EunomiaDatasets)
(Apache-2.0) 의 용어 테이블로 돌렸습니다. Athena 전체와 비교하려고 그 숫자도 아래에 같이 둡니다.

```bash
mkdir -p vocab && cd vocab
curl -LO https://raw.githubusercontent.com/OHDSI/EunomiaDatasets/main/datasets/Synthea27Nj/Synthea27Nj_5.4.zip
curl -LO https://raw.githubusercontent.com/OHDSI/EunomiaDatasets/main/datasets/GiBleed/GiBleed_5.3.zip
# Synthea27Nj_5.4.zip 의 CONCEPT.csv, CONCEPT_RELATIONSHIP.csv → vocab/synthea27nj/
# GiBleed_5.3.zip 의 GiBleed_5.3/CONCEPT.csv, CONCEPT_RELATIONSHIP.csv → vocab/gibleed/
```

Synthea27Nj 는 환자 27명 데이터에 실제로 나온 concept 만 담은 2,294개이고, GiBleed 에서 Gender 와 CVX(백신)를
보태 2,436개입니다.

## 실행

```bash
pip install -r requirements.txt
python -m synthea_omop run --config config.example.toml          # Synthea + Eunomia 부분집합
python -m synthea_omop run --config config.mimic_demo.local.toml # MIMIC demo + Athena
python -m synthea_omop qc  --config config.mimic_demo.local.toml # QC 만 다시
python -m pytest                                                 # 테스트

# 공식 OMOP 판과 비교 (공식 판은 아래 '공식 OMOP 판과 비교' 에서 받는 법)
python scripts/compare_mimic_official.py --mine output/mimic_demo/cdm.duckdb \
    --official data/mimic_demo_omop --out output/compare_mimic.md
```

Python 3.11 이상(표준 라이브러리 `tomllib`). 결과물 위치(`output_dir`, `report_dir` 기준):

- `cdm.duckdb` CDM 테이블 9개 + QC 용 `concept`
- `parquet/<table>.parquet`
- `id_maps/person.csv`, `visit_occurrence.csv` 원본 id 와 정수 id 대응표
- `qc_report.md`, `unmapped_codes.csv`, `run_summary.json`

## 결과

Windows 10, 12 스레드 CPU 에서 돌린 값입니다. 실행 시간은 용어 로딩부터 Parquet 내보내기까지 전체입니다.

**쓴 Athena 용어:** 배포 버전 `v5.0 29-AUG-26` (VOCABULARY.csv 의 'None' 행). 이 가운데 SNOMED 2026-03-01 US Edition,
LOINC 2.82, RxNorm 20260601, ICD10CM FY2027, ICD10PCS 2027, NDC 20260823.

### Synthea: 테이블별 행 수

| 테이블 | latest, 부분집합 | latest, Athena | apr2020, 부분집합 | apr2020, Athena |
|---|---:|---:|---:|---:|
| person | 112 | 112 | 1,171 | 1,171 |
| observation_period | 112 | 112 | 1,171 | 1,171 |
| visit_occurrence | 7,548 | 7,548 | 53,346 | 53,346 |
| condition_occurrence | 3,167 | 1,960 | 7,744 | 8,213 |
| drug_exposure | 8,103 | 8,128 | 58,467 | 58,793 |
| procedure_occurrence | 15,916 | 11,100 | 27,862 | 26,905 |
| measurement | 61,716 | 63,531 | 293,309 | 293,636 |
| observation | 28,631 | 32,817 | 14,139 | 14,006 |
| death | 12 | 12 | 171 | 171 |
| **실행 시간** | 4.5초 | 73초 | 10.4초 | 95초 |
| **최대 메모리** | - | 1.4 GB | - | 1.4 GB |

Athena 쪽 실행 시간의 절반(약 37초)은 용어 로딩입니다. CONCEPT(1.35 GB)와 CONCEPT_RELATIONSHIP(2.7 GB)를
거르는 시간이고, 걸러서 남은 concept 은 Synthea 용 약 205만 개, MIMIC 용 약 171만 개입니다.
최대 메모리는 프로세스의 peak working set 입니다. 필터 없이 전부 올리는 경우는 재 보지 않았습니다.

원본 행은 하나도 버리지 않았습니다(환자나 시작일을 못 찾아 버린 행 0건). Athena 전체에서는 한 코드가 표준
concept 둘로 매핑되는 경우가 생겨서 원본보다 행이 조금 늘었습니다(latest conditions 4,017행 → 4,020행,
apr2020 conditions 8,376행 → 8,396행). 부분집합에서는 이런 경우가 없었습니다.

### Synthea: 원본 파일별 매핑률

매핑률은 concept_id ≠ 0 인 행의 비율, 괄호는 미매핑 코드 수 / 전체 코드 수입니다.

| 원본 | latest 부분집합 | latest Athena | apr2020 부분집합 | apr2020 Athena |
|---|---:|---:|---:|---:|
| conditions | 59.3% (48/188) | 99.6% (3/188) | 96.2% (1/129) | 98.5% (2/129) |
| procedures | 56.7% (140/259) | 99.5% (2/259) | 96.1% (7/137) | 99.1% (2/137) |
| medications | 88.8% (39/139) | 100% (0/139) | 81.7% (4/131) | 100% (0/131) |
| immunizations | 88.2% (5/21) | 100% (0/21) | 96.2% (2/18) | 100% (0/18) |
| observations | 92.5% (40/215) | 96.1% (7/215) | 88.5% (5/125) | 89.8% (11/125) |
| encounters (visit) | 97.8% | 100% | 100% | 100% |

Athena 로 돌릴 때는 `[visit_concept]` 에 home(581476), virtual(722455), snf(8863), hospice(8546) 을 더 채웠습니다.
부분집합에는 이 concept 들이 없었습니다.

Athena 전체로도 남는 미매핑은 이렇습니다.

- QALY, DALY, QOLS (latest 각 1,071행, apr2020 각 10,121행). Synthea 가 자체로 만든 코드라 LOINC 가 아닙니다.
  apr2020 observations 가 89.8% 에 머무는 것은 거의 이 셋 때문입니다.
- observations 에 LOINC 로 표시돼 있지만 실제로는 SNOMED 코드인 것(latest 의 413078003 LogMAR visual acuity 등 160행).
  SYSTEM 을 믿고 LOINC 에서 찾으니 없습니다. 고치지 않았습니다.
- 폐기된 뒤 대체 매핑이 없는 SNOMED 코드(62106007 Concussion with no loss of consciousness, 66348005 Childbirth 등).
- apr2020 의 암 병기, 수용체 검사 LOINC 일부(21908-9, 85318-4 등 각 11~21행). 현재 Athena 에서 표준이 아니고 'Maps to' 도 없습니다.

### Synthea: 도메인 재배치

표준 concept 의 도메인을 따라 원래 파일과 다른 테이블로 간 행 수입니다.

| 원본 → 테이블 | latest 부분집합 | latest Athena | apr2020 부분집합 | apr2020 Athena |
|---|---:|---:|---:|---:|
| conditions → observation | 850 | 2,059 | 639 | 182 |
| conditions → measurement | 0 | 5 | 0 | 24 |
| procedures → measurement | 3,104 | 3,998 | 6,899 | 7,238 |
| procedures → observation | 225 | 4,118 | 250 | 538 |
| procedures → condition_occurrence | 0 | 4 | 7 | 23 |
| procedures → drug_exposure | 0 | 25 | 0 | 314 |
| observations → procedure_occurrence | 0 | 0 | 37 | 37 |

latest 의 conditions → observation 은 고용 상태, 교육 수준 같은 사회적 요인 코드입니다. 부분집합에서는 이 중
상당수가 미매핑이라 condition 에 남아 있었고, Athena 전체에서는 매핑돼서 observation 으로 갔습니다. 그래서
condition_occurrence 행이 3,167 → 1,960 으로 줄었습니다. apr2020 은 반대로 850 → 182 가 됐는데,
'Body mass index 30+ - obesity' (449행)가 Eunomia 를 만든 옛 용어에서는 Observation 도메인이었고
현재 용어에서는 Condition 이기 때문입니다. 같은 코드라도 용어 버전에 따라 들어가는 테이블이 바뀝니다.

### Synthea: QC

판정하는 검사 80개(허용 오차 없음, 1건이라도 걸리면 FAIL)와 수치만 보는 INFO 17개입니다.

| | latest 부분집합 | latest Athena | apr2020 부분집합 | apr2020 Athena |
|---|---:|---:|---:|---:|
| PASS | 76 | 75 | 75 | 74 |
| FAIL | 4 | 5 | 5 | 6 |
| INFO | 17 | 17 | 17 | 17 |

- **after_death** (네 경우 모두). latest 에서는 사망한 12명 모두 사망 2~8일 뒤에 wellness 방문이 하나씩 있고,
  거기에 사망원인 기록(LOINC 69453-9)이 붙어 있습니다. QALY, DALY, QOLS 는 사망 몇 달 뒤 날짜로도 나옵니다.
  apr2020 은 QALY 류를 빼면 전부 사망 다음 날 하루 차이입니다. 날짜 경계(UTC) 문제일 수도 있는데 확인하지는 않았습니다.
  원본이 그렇게 생긴 것이라 지우거나 날짜를 당기지 않았습니다. 분석할 때 걸러야 할 행이 있다는 걸 드러내는 게 QC 의 몫이라고 봤습니다.
- **domain_conformance:procedure_concept_id** (latest 9행). SNOMED 261352009 "Face mask" 가 Device 도메인으로
  매핑됩니다. device_exposure 는 만들지 않아서 procedure_occurrence 에 남겨 두었고, QC 가 그걸 잡았습니다.
- **Athena 에서 새로 생긴 FAIL 은 Note 도메인입니다.** latest 의 LOINC 70006-2 "Medication management note" (1행),
  apr2020 의 LOINC 75443-2 "Mental health Outpatient Note" (51행)가 현재 용어에서 Note 도메인입니다.
  note 테이블도 만들지 않아서 원래 자리에 남았습니다.

나머지 검사(PK 중복, person/visit 외래키, 방문과 이벤트의 사람 일치, 필수값 NULL, 표준 concept 여부,
종료일 ≥ 시작일, 출생 전 이벤트, 관찰기간 밖 이벤트)는 모두 0건입니다.

### MIMIC-IV demo

| 테이블 | v2.2 | v1.0 |
|---|---:|---:|
| person | 100 | 100 |
| observation_period | 100 | 100 |
| visit_occurrence | 275 | 275 |
| condition_occurrence | 3,949 | 3,949 |
| drug_exposure | 18,172 | 18,239 |
| procedure_occurrence | 757 | 757 |
| measurement | 107,779 | 105,608 |
| observation | 744 | 744 |
| death | 31 | 15 |
| **실행 시간** | 20~37초 | 21초 |
| **최대 메모리** | 1.2 GB | 1.2 GB |

실행 시간이 둘인 것은 처음 돌릴 때(37초)와 용어 파일이 OS 캐시에 올라간 뒤(20초)의 차이입니다.

원본 파일별 (v2.2):

| 원본 | 원본 행 | CDM 행 | 매핑률 | 미매핑 코드 / 전체 코드 | 간 테이블 |
|---|---:|---:|---:|---:|---|
| diagnoses_icd | 4,506 | 4,780 | 99.1% | 13 / 1,474 | condition 3,949, observation 744, measurement 51, procedure 36 |
| procedures_icd | 722 | 723 | 99.9% | 1 / 352 | procedure 721, drug 1, measurement 1 |
| prescriptions | 18,087 | 18,171 | 83.3% | 63 / 1,291 | drug 18,171 |
| labevents | 107,727 | 107,727 | 0% | 498 / 498 | measurement 107,727 |

- **ICD 점 넣기를 확인했습니다.** 데모에 나온 진단 코드 1,474개와 시술 코드 352개 모두 점을 넣은 형태로 Athena 에
  있습니다. 점 없이 찾으면 진단은 44개(세 자리 코드)만, 시술은 ICD10PCS 169개만 찾습니다.
  진단의 미매핑 13개는 전부 ICD10CM Y92 (사고 장소) 코드인데, Athena 에 concept 은 있지만 표준 매핑이 없습니다.
  `*_source_concept_id` 는 채워져 있습니다.
- **ICD 한 코드가 표준 concept 여럿으로** 가서 진단 4,506행이 4,780행이 됐습니다. 처방도 84행 늘었습니다.
- **처방 미매핑 3,034행**은 NDC 가 '0' 이거나 비어 있는 것이 2,631행(수액, 세척액, 'Bag' 같은 항목), NDC 가
  Athena 에 없는 것 14행, Athena 에 있지만 표준 매핑이 없는 것 389행입니다.
- **검사는 0% 입니다.** 아래 '내가 결정한 것' 참고. 단위는 단위가 적힌 검사 93,685행 중 50,434행(54%)만 UCUM 과
  글자 그대로 맞았습니다. mEq/L (UCUM 은 meq/L), K/uL, IU/L, sec 같은 것이 0 입니다.
- **v2.2 와 v1.0 의 차이.** v1.0 은 patients.dod 가 모두 비어 있어서 원내 사망 시각(admissions.deathtime)으로
  채웠고 15명입니다. v2.x 의 dod 는 퇴원 뒤 1년 안의 병원 밖 사망까지 담아서 31명입니다. 검사와 처방 행 수는
  원본 자체가 조금 다릅니다.

QC (두 버전 같음): PASS 77, FAIL 3, INFO 17.

- **after_death** drug_exposure 2행. 사망일 다음 날 시작한 처방입니다. 원본 그대로 두었습니다.
- **domain_conformance:condition_concept_id** 4행. 백혈병 코드(C91.11 등)가 Condition 과 함께 Episode 도메인의
  'Remission', 'Progression' 으로도 매핑됩니다. episode 테이블은 v5.3 에 없어서 condition 에 남았습니다.
- **domain_conformance:drug_concept_id** 9행. NDC 가 Device 로 매핑되는 것(피부 크림, 조영제)입니다.

### 공식 OMOP 판과 비교

PhysioNet 의 [MIMIC-IV demo data in the OMOP Common Data Model](https://physionet.org/content/mimic-iv-demo-omop/) v0.9 를
`data/mimic_demo_omop/` 에 받아(1_omop_data_csv 아래 CSV) 비교했습니다. 공식 판은 MIMIC-IV v1.0 데모에서 만들어졌으므로
같은 v1.0 으로 돌린 결과와 맞춥니다. 비교는 `scripts/compare_mimic_official.py` 가 합니다.

공식 판은 hosp 말고도 ICU 테이블(chartevents, procedureevents 등)과 미생물 검사를 넣었습니다. 같은 원본끼리 비교하려고
공식 판을 type_concept_id 로 걸렀습니다. 진단과 ICD 시술은 32821 (EHR billing record), 검사는 32856 (Lab), 처방은 전체입니다.
이 기준은 공식 판 테이블을 들여다보고 정한 것이라 공식 ETL 의 정의와 꼭 같지는 않습니다.

| 항목 | 이 ETL (v1.0) | 공식 판 같은 원본 | 공식 판 전체 |
|---|---:|---:|---:|
| person | 100 | | 100 |
| death | 15 | | 15 |
| visit_occurrence | 275 | | 852 |
| condition_occurrence | 3,949 | 3,833 | 16,441 |
| procedure_occurrence | 757 | 337 | 18,447 |
| drug_exposure | 18,239 | 18,229 | 18,229 |
| measurement | 105,608 | 105,494 | 338,550 |
| observation | 744 | 882 | 31,390 |

사람 100명은 subject_id 로 전부 맞고 year_of_birth 와 성별도 100명 모두 같습니다. 사망 15명은 날짜까지 같습니다.

concept 겹침 (concept_id ≠ 0 만):

| 테이블 | 매핑률 (나 / 공식) | concept 수 (나 / 공식) | Jaccard | 내 행 중 공식에도 있는 concept | 같은 원본 코드에서 같은 concept |
|---|---:|---:|---:|---:|---:|
| condition_occurrence | 99.0% / 100% | 938 / 965 | 0.78 | 91.3% | 1,035 / 1,182 |
| procedure_occurrence | 99.9% / 100% | 365 / 177 | 0.42 | 41.1% | 159 / 159 |
| drug_exposure | 83.3% / 97.0% | 879 / 896 | 0.94 | 98.5% | 1,204 / 1,226 |
| measurement | 0% / 94.2% | 22 / 329 | 0.00 | 0% | - |
| observation | 100% / 100% | 96 / 127 | 0.45 | 48.4% | 90 / 194 |

'같은 원본 코드에서 같은 concept' 은 양쪽에 다 있는 source_value 에서 매핑된 concept 집합이 같은 개수입니다.
어느 원본 행을 넣었느냐와 상관없이 매핑만 비교한 숫자입니다.

차이가 나는 이유로 보이는 것들입니다.

- **방문 275 vs 852.** 나는 입원(admissions) 하나를 방문 하나로 만들었습니다. 공식 판은 응급실 체류(transfers)를
  따로 Emergency Room 방문(8870, 119행)으로 두고, 입원과 상관없는 날의 외래 기록을 Clinic/Center 방문(38004207, 582행)
  등으로 만들었습니다. 그래서 내 쪽은 응급실 경유 입원(262)이 181건, 공식 판은 38건입니다.
  내 쪽 검사 26,424행(v1.0)이 방문 없이 남는 것도 같은 이유입니다.
- **condition 매핑 차이는 대부분 용어 버전입니다.** 공식 판은 2020년 용어(v5.0 10-SEP-20)를 썼고 나는 2026년 것을 썼습니다.
  공식 판 condition concept 965개 중 72개는 현재 용어에서 표준이 아닙니다(예: 135340 Pressure ulcer stage 3 은
  지금은 37160749 Pressure injury stage III 로 대체). 내 쪽에서 미매핑인 Y92 (사고 장소) 코드가 공식 판에서는
  SNOMED 장소 concept 으로 매핑돼 observation 에 들어가 있습니다. 2020년 용어에는 이 매핑이 있었던 것으로 보입니다.
- **observation 차이도 용어 버전입니다.** 'Personal history of ...' 같은 ICD 코드가 현재 용어에서는
  1340204 History of event 로 가고 무엇의 병력인지는 'Maps to value' 로 갑니다. 공식 판은 'History of ...' SNOMED
  concept 하나로 갔습니다. 나는 'Maps to value' 를 쓰지 않아서 이 정보가 빠집니다(한계 참고).
- **procedure 는 공식 판에 ICD-9 시술이 보이지 않습니다.** procedures_icd 중 ICD-10 321행은 311행이 공식 판
  source_value 에 있는데, ICD-9 401행은 하나도 없습니다. 공식 ETL 이 ICD-9 시술을 넣지 않았거나 다른 형식으로 넣은 것으로
  보이는데 원인은 확인하지 못했습니다. 공식 판 337행에는 내가 읽지 않는 hcpcsevents(CPT 코드)도 섞여 있습니다.
- **drug 83% vs 97%.** 공식 판은 NDC 가 없는 처방도 약 이름으로 매핑했습니다(MIMIC 전용 매핑표, source_concept_id 가
  20억 번대인 자체 concept). 나는 NDC 만 씁니다. 공식 판은 Device 로 매핑된 9행을 device_exposure 로 보냈습니다.
- **measurement 0% vs 94%.** 공식 판은 검사 itemid → LOINC 매핑표를 따로 만들어 썼습니다. 나는 쓰지 않았습니다(아래).
  행 자체는 거의 같습니다. 양쪽에 다 있는 itemid 의 행 수는 98,458 vs 98,453 입니다. 나에게만 있는 itemid 70개(7,098행)와
  공식 판에만 있는 64개(6,151행)는 행 수가 짝지어 같은 것이 많아서(52172 ↔ 52167 1,495행, 51678 ↔ 51676 1,242행)
  공식 판이 만들어질 때와 공개 데모 CSV 의 itemid 번호가 달랐던 것으로 보입니다. 공식 판 Lab 에는
  `90039|70079` 같은 미생물 검사 55개(890행)도 들어 있습니다.

v2.2 로 돌린 결과도 같은 스크립트로 비교할 수 있습니다. 사망(31 vs 15)과 검사, 처방 행 수가 원본 버전 차이만큼 다르고
concept 겹침은 거의 같습니다.

## 내가 결정한 것

**원본마다 어댑터 하나, 나머지는 공통.** 처음에는 Synthea 전용이었는데, 원본 파일을 읽어 공통 이벤트 모양으로 바꾸는 부분과
그 뒤(코드 매핑, 도메인 분배, 테이블 모양 맞추기, id, DuckDB 적재, QC)가 이미 나뉘어 있어서 앞부분만 떼어 냈습니다.
리팩터링 전후로 Synthea 두 샘플을 부분집합 용어로 다시 돌려서 9개 테이블과 concept 테이블이 행 단위로 똑같은 것을
확인했습니다(DuckDB `EXCEPT ALL` 양방향 0행).

**원본 id 를 정수로 바꾸는 대응표를 파일로 남긴다.** CDM v5.3 의 person_id, visit_occurrence_id 는 INTEGER 라
Synthea 의 UUID 를 그대로 못 넣습니다. 해시로 줄이면 충돌 가능성이 남고, 매번 순서대로 번호를 매기면
데이터가 늘었을 때 기존 사람의 번호가 바뀝니다. 그래서 `id_maps/*.csv` 에 대응표를 두고,
처음 보는 id 만 (최대값 + 1) 부터 붙입니다. 번호는 입력에 처음 나온 순서라 청크 크기를 바꿔도 같습니다.
MIMIC 의 subject_id, hadm_id 는 정수라 그대로 넣을 수도 있지만 같은 방식을 썼고, 원래 값은 person_source_value 와
대응표에 있습니다. 이벤트 PK 는 DuckDB 에 넣을 때 모든 컬럼 기준 정렬 순서로 매겨서 재실행해도 같은 번호가 나옵니다.

**원본 파일이 아니라 표준 concept 의 도메인으로 테이블을 정한다.** OMOP 의 약속은 "concept 이 어느 도메인이냐가
행이 들어갈 테이블을 정한다" 입니다. Synthea conditions 의 고용 상태, MIMIC 진단의 'V 코드'(병력, 검진 사유)는
condition_occurrence 에 넣으면 질환 코호트가 오염됩니다. 다섯 개 테이블(condition, drug, procedure, measurement,
observation) 밖의 도메인(Device, Episode, Note 등)은 원래 자리에 두고 QC 에서 드러나게 했습니다.

**매핑 안 된 행도 버리지 않고 concept_id 0 으로 남긴다.** 버리면 원본과 행 수가 안 맞아도 이유를 알 수 없고,
나중에 용어를 보강해도 다시 돌리기 전엔 그 기록이 없던 일이 됩니다. `*_source_value` 에 원래 값을 두고,
코드가 vocab 에 있기는 하지만 표준 매핑이 없으면 `*_source_concept_id` 도 채웁니다.
어떤 코드가 몇 건 빠졌는지는 `unmapped_codes.csv` 에 건수 순으로 나옵니다.

**MIMIC 방문: 입원 하나 = 방문 하나, 응급실 경유면 262.** admissions 의 edregtime(응급실 등록 시각)이 있으면
Emergency Room and Inpatient Visit (262), 없으면 Inpatient Visit (9201) 입니다. 응급실 경유면 방문 시작을
응급실 등록과 입원 중 이른 쪽으로 잡았습니다. admission_type 은 visit_source_value, admission_location 은
admitting_source_value, discharge_location 은 discharge_to_source_value 에 남겼습니다. admission_type 에는
'OBSERVATION ADMIT' 같은 관찰 입원도 있는데 따로 나누지 않았습니다. 응급실만 다녀간 경우(입원 없음)는
admissions 에 없어서 만들지 않습니다.

**MIMIC ICD 는 점을 넣어서 찾는다.** MIMIC 은 '4139' 처럼 점 없이 두고 Athena 의 concept_code 는 '413.9' 입니다.
ICD9CM 은 셋째 자리 뒤(E 코드만 넷째 자리 뒤), ICD10CM 은 셋째 자리 뒤, ICD9Proc 는 둘째 자리 뒤에 점을 넣고
ICD10PCS 는 그대로 둡니다. `*_source_value` 에는 MIMIC 원래 값(점 없음)을 남깁니다. 진단에는 날짜가 없어서
입원 기간(admittime ~ dischtime)을 시작일과 종료일로 썼습니다.

**MIMIC NDC 는 11자리 숫자일 때만 쓴다.** MIMIC 은 NDC 를 모르면 '0' 이나 빈 값으로 둡니다. 이런 행은 조회할 코드가
없다고 보고 concept 0 으로 두되, drug_source_value 에 약 이름(prescriptions.drug)을 남겼습니다. 그래야 미매핑 보고서에서
무엇이 빠졌는지 보입니다('Sodium Chloride 0.9% Flush' 585행 등).

**MIMIC 검사는 concept 0 으로 둔다.** v2.2 의 d_labitems 에는 LOINC 컬럼이 없습니다. v1.0 에는 loinc_code 가 있었는데
MIMIC-IV v2.0 릴리스 노트에 따르면 값에 오류가 있어서 지웠고, MIMIC Code Repository 에서 다시 만들기로 했습니다.
그래서 v1.0 값을 가져다 쓰지 않았습니다. 다른 ETL 저장소의 매핑표를 가져오는 것도 하지 않았습니다(라이선스와 출처를
따로 확인해야 해서). measurement_source_value 는 `itemid|label` (예: `50912|Creatinine`), value_as_number 는 valuenum,
value_source_value 는 value, unit_source_value 는 valueuom 입니다.

**MIMIC 인종은 첫 입원의 race 앞부분으로.** MIMIC 은 인종을 입원마다 적습니다. 첫 입원 값을 race_source_value 에 두고
WHITE, BLACK, ASIAN, AMERICAN INDIAN, NATIVE HAWAIIAN 으로 시작하면 해당 Race concept, 나머지는 0 입니다.
HISPANIC 으로 시작하면 ethnicity 를 Hispanic 으로 두고, 그 밖에는 0 입니다(Not Hispanic 이라고 추측하지 않음).

**용어는 DuckDB 로 스트리밍해서 거른다.** 처음에는 pandas 로 청크를 읽었는데, Athena 전체의 CONCEPT_RELATIONSHIP 은
수천만 행이라 DuckDB 의 `read_csv` 로 바꾸고 WHERE 로 거른 결과만 pandas 로 받습니다. DuckDB 메모리는 4 GB 로 묶었습니다.

그 밖에 작게 정한 것들:
- 약 종료일이 없거나 시작일보다 앞서면 시작일로 두고, 원본 종료일은 `verbatim_end_date` 에 남겼습니다.
- `*_type_concept_id` 는 모두 32817 (EHR).
- DuckDB 에서 `NUMERIC` 은 DECIMAL(18,3) 이라 검사값이 소수 셋째 자리에서 잘립니다. 그래서 그 컬럼만 DOUBLE 로 만들었습니다.
- 시각은 원본 그대로입니다(Synthea 는 UTC, MIMIC 은 시간대 표기 없음).

## 한계

- **MIMIC 검사가 표준 concept 이 없습니다.** 검사 10만여 행이 concept 0 이라 measurement 로 하는 분석은 itemid 로만 됩니다.
  itemid → LOINC 매핑표를 직접 만들거나, 출처와 라이선스가 분명한 표를 찾는 것이 다음 할 일입니다.
- **MIMIC 은 hosp 의 다섯 테이블만 읽습니다.** icu 모듈(chartevents, inputevents, procedureevents), emar, microbiologyevents,
  hcpcsevents, transfers 는 읽지 않습니다. 공식 판과 행 수가 크게 다른 것은 대부분 이것 때문입니다.
- **NDC 가 없는 처방 2,600여 행이 미매핑입니다.** 약 이름으로 RxNorm 을 찾는 일은 하지 않았습니다.
- **단위를 글자 그대로 맞춥니다.** UCUM 과 표기가 다른 MIMIC 단위(mEq/L, K/uL 등)는 unit_concept_id 가 0 입니다.
- **만드는 테이블이 9개뿐입니다.** device_exposure, note, visit_detail, provider, care_site, location, cost,
  payer_plan_period, drug_era, condition_era 는 없습니다. Synthea 의 allergies, careplans, devices, imaging_studies,
  supplies 는 읽지 않습니다.
- **observation_period 는 사람당 한 구간**입니다. 기록된 첫 이벤트부터 마지막 이벤트까지입니다.
- **'Maps to value' 를 쓰지 않습니다.** 질문과 답이 짝을 이루는 매핑(흡연 상태 = 비흡연, History of event + 무슨 병)을
  value_as_concept_id 로 풀지 않습니다. 현재 Athena 에서는 병력 코드가 이 방식이라 정보가 빠집니다.
  사망원인도 death.cause_concept_id 로 옮기지 않았습니다.
- **공식 판 비교의 '같은 원본' 은 내가 고른 기준입니다.** type_concept_id 로 거른 것이라 공식 ETL 이 실제로 어느 원본에서
  그 행을 만들었는지와 다를 수 있습니다.
- **QC 는 DataQualityDashboard 를 대신하지 않습니다.** 직접 고른 핵심 규칙만 SQL 로 짠 것입니다.

## 구성

```
synthea_omop/
  schema.py    CDM v5.3 테이블 정의(9개)와 DuckDB DDL
  vocab.py     CONCEPT, CONCEPT_RELATIONSHIP 읽기(DuckDB, vocabularies 필터), source code → 표준 concept 조회표
  ids.py       원본 id → 정수 id 대응표
  builders.py  Synthea 어댑터 + 공통 이벤트 → CDM 행 (route_events, 순수 함수)
  mimic.py     MIMIC-IV demo 어댑터 (ICD 점 넣기, NDC 처리, 방문 규칙)
  etl.py       설정 읽기, 어댑터 선택, staging, DuckDB 적재, 보고서
  qc.py        품질 검사와 qc_report.md
  __main__.py  CLI
scripts/
  compare_mimic_official.py  공식 OMOP 판과 행 수, concept 겹침 비교
tests/         손으로 만든 작은 fixture(Synthea 형식, MIMIC 형식, 값은 가짜)와 테스트 19개
config.example.toml     Synthea + Eunomia 부분집합
config.mimic_demo.toml  MIMIC demo + Athena (vocab_dirs 는 *.local.toml 에서 고쳐 씀)
```

## 라이선스

이 저장소의 코드는 MIT 입니다 (`LICENSE`).

| 의존성 | 용도 | 라이선스 |
|---|---|---|
| pandas | CSV 읽기, 변환 | BSD-3-Clause |
| pyarrow | Parquet 쓰기 | Apache-2.0 |
| duckdb | 용어 읽기, CDM 데이터베이스, QC | MIT |
| pytest | 테스트 | MIT |

| 데이터 (저장소에 없음) | 라이선스 |
|---|---|
| Synthea 샘플 CSV | Apache-2.0 |
| MIMIC-IV Clinical Database Demo v2.2, v1.0 | Open Data Commons Open Database License v1.0 (ODbL) |
| MIMIC-IV demo data in the OMOP CDM v0.9 (비교용) | ODbL |
| OHDSI EunomiaDatasets | Apache-2.0 (안의 용어는 원 용어집 조건을 따름) |
| Athena vocabulary (v5.0 29-AUG-26) | Athena 이용 약관과 용어집별 라이선스. 재배포 불가 |

ODbL 은 데이터를 쓰거나 그로부터 만든 데이터베이스를 공개할 때 출처를 밝히고 같은 라이선스를 유지하라고 요구합니다.
이 저장소는 MIMIC 데이터나 변환 결과를 담지 않고 코드만 둡니다. 변환 결과(CDM, Parquet)를 공개한다면 그것은
ODbL 의 파생 데이터베이스이니 ODbL 로 내고 아래 출처를 같이 적어야 합니다.

### 인용

MIMIC-IV demo 를 쓰면 PhysioNet 이 권하는 대로 데이터셋과 PhysioNet 을 함께 인용합니다.

- Johnson, A., Bulgarelli, L., Pollard, T., Horng, S., Celi, L. A., & Mark, R. (2023). MIMIC-IV Clinical Database Demo
  (version 2.2). PhysioNet. https://doi.org/10.13026/dp1f-ex47
- Kallfelz, M., Tsvetkova, A., Pollard, T., Kwong, M., Lipori, G., Huser, V., Osborn, J., Hao, S., & Williams, A. (2021).
  MIMIC-IV demo data in the OMOP Common Data Model (version 0.9). PhysioNet. https://doi.org/10.13026/p1f5-7x35
- v1.0 데모(비교용): https://physionet.org/content/mimic-iv-demo/1.0/
- PhysioNet 표준 인용(데이터셋 페이지가 권하는 것): Pollard, T., Moody, B. E., Lehman, L., Gow, B., Fernandes, C., Xie, C.,
  Johnson, A., Mark, R. G., & Heldt, T. (2026). PhysioNet as a global platform for biomedical research. Nature Health.
  https://doi.org/10.1038/s44360-026-00096-z
