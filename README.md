# omop-cdm-etl

![tests](https://github.com/xdso0/omop-cdm-etl/actions/workflows/tests.yml/badge.svg)

공개된 보건의료 데이터 네 가지를 OMOP CDM v5.5.0 으로 바꾸는 ETL. 결과는 DuckDB 파일 하나와 테이블별 Parquet 으로
나오고, 직접 짠 품질 검사(QC)를 돌려 몇 행이 어떤 규칙에 걸렸는지 남긴다.

저장소에는 코드와 손으로 만든 가짜 시험 데이터만 있다. 원본 데이터와 용어 파일은 각자 받아서 경로를 설정 파일에 적는다.

## 받는 원본

| 원본 | 설정 | 들어가는 테이블 | 받는 곳 |
|---|---|---|---|
| Synthea 합성 환자 CSV | `config.example.toml` | person, death, visit, condition, drug, procedure, device, measurement, observation | [synthea.mitre.org/downloads](https://synthea.mitre.org/downloads) (Apache-2.0) |
| MIMIC-IV Clinical Database Demo v2.2 (hosp) | `config.mimic_demo.toml` | person, death, visit, condition(ICD9/10), procedure(ICD9Proc/10PCS), drug(NDC), device, measurement, observation | [physionet.org/content/mimic-iv-demo](https://physionet.org/content/mimic-iv-demo/) (ODbL, 로그인 없음) |
| eICU Collaborative Research Database Demo v2.0.1 | `config.eicu_demo.toml` | person, death, visit, condition(ICD9/10), drug, measurement, observation | [physionet.org/content/eicu-crd-demo](https://physionet.org/content/eicu-crd-demo/) (ODbL, 로그인 없음) |
| 국민건강영양조사 원시자료 | `config.knhanes.toml` | person, visit, measurement(검진 15개 → LOINC), condition(의사진단 6개 → SNOMED) | [knhanes.kdca.go.kr](https://knhanes.kdca.go.kr) (이용 신청, 서약서 제출, 재배포 금지) |

원본마다 어댑터(`omop_cdm_etl/mimic.py` 등)가 공통 모양의 이벤트를 만들고, 그 뒤 용어 매핑, 도메인별 분배,
적재, QC 는 모두 같은 코드가 한다. 새 원본을 붙이려면 어댑터 하나만 쓰면 된다.

```mermaid
flowchart LR
  A[원본 CSV] -->|어댑터, 청크 단위| B[공통 이벤트]
  V[Athena 용어] --> C
  B --> C[코드 → 표준 concept<br/>도메인별 테이블 결정]
  C --> S[staging parquet]
  S --> D[(DuckDB<br/>CDM v5.5.0)]
  D --> P[테이블별 parquet]
  D --> Q[qc.py → qc_report.md]
  C --> U[unmapped_codes.csv]
```

## 실행

계정 없이 바로 돌려 보려면 Synthea 샘플과 Eunomia 용어 부분집합을 쓴다(`config.example.toml`).

```bash
pip install -r requirements.txt
python -m pytest                                     # 가짜 fixture 로 도는 테스트

mkdir -p data vocab
B=https://synthetichealth.github.io/synthea-sample-data/downloads
curl -L -o data/synthea.zip $B/latest/synthea_sample_data_csv_latest.zip
unzip -q data/synthea.zip -d data/synthea            # data/synthea/patients.csv ...

E=https://raw.githubusercontent.com/OHDSI/EunomiaDatasets/main/datasets
curl -L -o vocab/s27.zip $E/Synthea27Nj/Synthea27Nj_5.4.zip
curl -L -o vocab/gb.zip  $E/GiBleed/GiBleed_5.3.zip
unzip -q -j vocab/s27.zip CONCEPT.csv CONCEPT_RELATIONSHIP.csv -d vocab/synthea27nj
unzip -q -j vocab/gb.zip GiBleed_5.3/CONCEPT.csv GiBleed_5.3/CONCEPT_RELATIONSHIP.csv -d vocab/gibleed

python -m omop_cdm_etl run --config config.example.toml   # 변환 + QC, 수 초
python -m omop_cdm_etl qc  --config config.example.toml   # QC 만 다시
```

결과는 `output/cdm.duckdb`, `output/parquet/`, `reports/qc_report.md` 에 나온다. 깨끗한 가상환경에서 이대로 돌려
112명, QC 94 PASS / 1 FAIL 이 나오는 것을 확인했다.

MIMIC, eICU 데모는 PhysioNet 에서 로그인 없이 받는다. 각 설정 파일 맨 위 주석에 폴더 구조가 있다.

```bash
M=https://physionet.org/files/mimic-iv-demo/2.2/hosp
for f in patients admissions diagnoses_icd procedures_icd prescriptions labevents          d_icd_diagnoses d_icd_procedures d_labitems; do curl -L --create-dirs -o data/mimic_demo/hosp/$f.csv.gz $M/$f.csv.gz; done
I=https://physionet.org/files/eicu-crd-demo/2.0.1
for f in patient diagnosis medication lab; do curl -L --create-dirs -o data/eicu_demo/$f.csv.gz $I/$f.csv.gz; done
```

이 둘은 ICD, NDC 를 매핑해야 해서 Athena 용어가 필요하다(아래). Python 3.11 이상. 설정 파일의 경로는 PC 마다 다르니
`config.*.local.toml` 로 복사해서 고쳐 쓴다(`.gitignore` 에 있다).

## 용어

[Athena](https://athena.ohdsi.org) 에서 받은 폴더를 `vocab_dirs` 에 적는다. 아래 결과는 2026-08-29 배포판(v5.0 29-AUG-26)으로
돌렸다. 이 판의 주요 용어 버전은 ICD10CM FY2027, ICD9CM v32, SNOMED CT 2026-02-01 International / 2026-03-01 US,
LOINC 2.82, RxNorm 20260601 이다. `VOCABULARY.csv` 가 있으면 용어집별 버전은 `run_summary.json` 의 `vocab_versions` 에,
배포판 이름(v5.0 29-AUG-26)은 `cdm_source.vocabulary_version` 에 적는다. Athena 약관상 용어 파일은 재배포할 수 없다.

Athena 계정 없이 돌려 보려면 OHDSI 가 테스트용으로 공개한 [EunomiaDatasets](https://github.com/OHDSI/EunomiaDatasets)
(Apache-2.0)의 용어 부분집합을 쓸 수 있다. Synthea 만 쓸 만하다. 진단·시술 매핑률이
latest 샘플은 60% 안팎, apr2020 샘플은 96% 정도다. `config.example.toml` 이 이 설정이다.
Synthea 를 Athena 로 돌리려면 이 파일의 `vocab_dirs` 를 Athena 폴더로 바꾸고 `vocabularies` 줄의 주석을 푼다.
아래 Synthea 결과는 그렇게 돌린 것이다.

## 결과

CDM v5.5.0, Athena v5.0 29-AUG-26. Windows 10, 12 스레드 CPU 에서 한 번씩 돌린 값이다.

| | Synthea latest | Synthea apr2020 | MIMIC-IV Demo v2.2 | eICU Demo v2.0.1 |
|---|---:|---:|---:|---:|
| person | 112 | 1,171 | 100 | 1,838 |
| visit_occurrence | 7,548 | 53,346 | 275 | 2,171 |
| condition_occurrence | 1,960 | 8,213 | 3,945 | 25,891 |
| drug_exposure | 8,128 | 58,793 | 18,163 | 72,968 |
| procedure_occurrence | 11,091 | 26,905 | 757 | 0 |
| device_exposure | 9 | 0 | 9 | 0 |
| measurement | 60,318 | 263,273 | 107,779 | 435,062 |
| observation | 32,805 | 13,990 | 744 | 17 |
| death | 12 | 171 | 31 | 180 |
| **QC 판정 95개** | 93 PASS / 2 FAIL | 90 PASS / 5 FAIL | 94 PASS / 1 FAIL | 92 PASS / 3 FAIL |
| 실행 시간 | 51초 | 1분 20초 | 32초 | 14초 |

네 설정 모두 필요한 용어집만 골라 읽는다(`vocabularies`). 거른 용어집에서 'Maps to' 로 가는 대상은 같이 읽는다.
Synthea 를 Athena 전체(concept 1,016만 개)로 돌리면 결과는 한 행도 다르지 않고 시간만 6~7배 걸린다(latest 5분 8초, apr2020 9분 20초).

국민건강영양조사는 2013~2020년 원시자료로 돌려 QC 판정 검사 FAIL 0 을 확인했다. 원시자료 이용 조건 때문에 건수는 싣지 않는다.

### 원본 코드 매핑률

| 원본 파일 | 매핑률 | 미매핑 코드 / 전체 코드 |
|---|---:|---:|
| Synthea latest: conditions, procedures, medications, immunizations, observations | 99.6%, 99.5%, 100%, 100%, 99.8% | 3/188, 2/259, 0/139, 0/21, 4/211 |
| Synthea apr2020: 같은 순서 | 98.5%, 99.1%, 100%, 100%, 99.97% | 2/129, 2/137, 0/131, 0/18, 8/121 |
| MIMIC: diagnoses_icd, procedures_icd, prescriptions, labevents | 99.1%, 99.9%, 83.3%, 0% | 13/1,474, 1/352, 63/1,291, 498/498 |
| eICU: diagnosis, medication, lab | 85.6%, 0%, 0% | 231/704, 2,403/2,403, 147/147 |
| 국민건강영양조사: 검진, 의사진단 | 100%, 100% | 0/15, 0/6 |

0% 인 곳은 원본에 표준 코드가 없어서다. MIMIC 검사(itemid), eICU 검사 이름과 약(HICL 번호)은 Athena 에 없다.
행은 버리지 않고 concept 0 으로 남기고, 원래 값을 `*_source_value` 에 둔다. 이름 → LOINC 매핑표를 만들면 채울 수 있는데
아직 하지 않았다. eICU 진단의 미매핑은 대부분 ICD 코드 없이 진단 문자열만 있는 행이다. ICD9 시술 코드 `31.1`(임시 기관절개)이 진단 칸에 적힌
행도 있는데, 진단 코드로 찾아서 미매핑이 된다.

국민건강영양조사는 변수 21개에 코드를 직접 붙였다(`knhanes.py` 의 `EXAM`, `DIAGNOSIS`). 고른 LOINC 와 SNOMED 코드는
모두 이 Athena 판에서 유효한 표준 concept 인지 확인했다.

### 남은 FAIL

모두 원본에 있는 그대로라 지우거나 날짜를 고치지 않았다. 분석할 때 걸러야 할 행이 있다는 걸 QC 가 드러내게 뒀다.

- **Synthea after_death.** latest 는 사망한 12명 모두 사망 2~8일 뒤에 wellness 방문이 하나씩 있다. 사망원인 기록이 이 방문에
  붙어 있어 사망진단 절차로 보인다. apr2020 의 33행은 전부 사망 다음 날, UTC 00~02시대다. 사망일은 시각 없는 날짜이고
  이벤트 시각은 UTC 라, 미국 동부 현지 시각으로는 사망 당일 저녁이다. Synthea 가 사망일을 어느 시간대로 쓰는지는 확인하지 못했다.
- **Synthea domain_conformance.** latest observation 1행(LOINC 70006-2), apr2020 measurement 51행(LOINC 75443-2). 표준 도메인이
  Note 인데 note 테이블을 만들지 않아 원래 자리에 남았다.
- **MIMIC after_death.** 사망일 다음 날 시작한 처방 2행.
- **eICU after_death** (3개 테이블, 3,814행, 35명). 원인이 둘이다.
  3,745행은 자기 입원 기간 안의 기록인데, 같은 해 입원이 여럿인 사람의 입원을 모두 '퇴원 연도 1월 1일'에 놓아서(아래 설계 결정)
  다른 입원의 사망보다 뒤에 놓였다. 나머지 69행은 원본 offset 이 자기 입원의 퇴원 시각보다 뒤다. 그중 65행(진단 28행 200~1,130분,
  약 37행 88분~12일)은 사망한 입원의 퇴원 뒤이고, 약 4행은 사망하지 않은 다른 입원의 퇴원 45~385분 뒤인데 1월 1일 배치 때문에
  사망보다 뒤에 놓였다. 원본에 그렇게 적혀 있어서 그대로 뒀다.

### 고친 것

- Synthea 의 사망원인(LOINC 69453-9)이 observation 에 들어가던 것을 death.cause_* 로 옮겼다. 원본 값이 코드 없이
  'Overdose (disorder)' 같은 이름뿐이라, 꼬리표를 떼고 폐기되지 않은 SNOMED 이름과 정확히 하나 맞을 때만 concept 을 붙인다.
  latest 12명 중 11명이 맞았다. 남은 1명(Chronic obstructive bronchitis)은 Athena 에 그 이름의 유효한 concept 이 없다.
- QALY, DALY, QOLS 는 Synthea 가 계산해 넣는 요약 지표라 CDM 에서 뺐다(latest 3,213행, apr2020 30,363행). 건수는
  `run_summary.json` 의 `excluded` 에 남는다.
- 'Face mask' 처럼 Device 도메인인 시술은 device_exposure 로 보낸다.
- 백혈병 ICD 코드처럼 Condition 과 Episode(관해, 진행) 두 concept 으로 매핑되는 코드가 condition 에 두 행으로 들어가던 것을
  고쳤다. 들어갈 테이블이 있는 매핑이 있으면 그 밖 도메인 매핑은 버린다(MIMIC 4행).
- eICU 진단에 코드가 3개 이상이면 늘 두 번째 코드를 ICD10 으로 보고 쓰던 것을 고쳤다(데모 528행). 저나트륨혈증 81행이
  고나트륨혈증(E87.0)으로, 434행이 ICD9 코드를 ICD10 으로 찾아 미매핑으로 들어가고 있었다. 진단 매핑률 83.6% → 85.6%.
- 국민건강영양조사에서 같은 ID 가 여러 해 파일에 있으면 사람이 두 번 들어가던 것을 고쳤다. 실제 2013~2020 자료에는 겹치는 ID 가
  없어 결과는 같다.

### MIMIC: PhysioNet 공식 OMOP 판과 비교

PhysioNet 의 [MIMIC-IV demo data in the OMOP CDM](https://physionet.org/content/mimic-iv-demo-omop/) v0.9 와
`scripts/compare_mimic_official.py` 로 비교했다. 공식 판이 v1.0 데모에서 만들어져서 같은 v1.0 으로 돌려 맞췄다. 사람 100명의 출생연도와 성별이 모두 같고, 공식 판의 사망 15명은
날짜까지 같다(v2.2 데모는 퇴원 1년 안 원외 사망까지 담아 31명). 큰 차이는 세 가지다.

- 방문: 275 대 852. 여기서는 입원 하나가 방문 하나다. 공식 판은 응급실 체류와 외래 기록을 따로 방문으로 만들었다.
- 검사 매핑: 0% 대 94%. 공식 판은 itemid → LOINC 매핑표를 직접 만들어 썼다.
- 진단 concept 겹침 Jaccard 0.78. 차이의 상당 부분은 용어 버전이다. 공식 판은 2020년 용어를 썼고, 공식 판 진단 concept 965개 중
  72개는 지금 용어에서 표준이 아니다.

## 설계 결정

**UUID 를 정수로 바꾸는 대응표를 파일로 남긴다.** person_id, visit_occurrence_id 는 INTEGER 라 UUID 를 그대로 못 넣는다.
해시로 줄이면 충돌 가능성이 남고, 매번 새로 번호를 매기면 데이터가 늘 때 기존 사람의 번호가 바뀐다. 그래서
`output/id_maps/*.csv` 에 대응표를 두고 처음 보는 값만 (최대값 + 1) 부터 붙인다. 이벤트 PK 는 모든 컬럼 기준 정렬 순서로
매겨서, 청크 크기를 바꾸거나 다시 돌려도 같은 번호가 나온다(`test_rerun_and_chunksize_give_identical_ids`).

**원본 파일이 아니라 표준 concept 의 도메인으로 테이블을 정한다.** Synthea conditions 에는 고용 상태, 교육 수준 같은 finding 이
섞여 있다. 파일 이름대로 넣으면 condition_occurrence 에 "Full-time employment" 가 들어가 질환 코호트가 오염된다.

**매핑이 안 된 행도 버리지 않는다.** concept_id 0 으로 넣고 원래 코드를 `*_source_value` 에 둔다. 버리면 원본과 행 수가 안 맞아도
이유를 알 수 없다. 어떤 코드가 몇 건 빠졌는지는 `reports/unmapped_codes.csv` 에 건수 순으로 나온다.

**청크로 읽고 DuckDB 가 마무리한다.** 원본은 `chunksize` 행씩 읽어 staging parquet 로 쓴다. PK, observation_period, 타입 맞추기는
DuckDB 에서 SQL 로 한다. 용어는 통째로 메모리에 올린다.

**CDM 은 v5.5.0 으로 만든다.** 2026-08-25 에 나온 최신판이다. 이 ETL 이 만드는 테이블에서 v5.4.3 과 다른 점은 선택 컬럼 5개가
늘어난 것뿐이다(cdm_source.cdm_release_identifier, measurement.value_as_source_concept_id, observation 의 세 개).
v5.4 용 도구가 늘어난 컬럼을 어떻게 다루는지는 확인하지 않았다. 테이블 정의는 OHDSI CommonDataModel v5.5.0 의
`OMOP_CDMv5.5_Field_Level.csv` 에서 그대로 옮겼다.

**eICU 와 국민건강영양조사는 날짜를 만들어 넣는다.** eICU 는 모든 시각이 ICU 입실 기준 분(offset)이고 연도는 퇴원 연도만 있다.
병원 입원을 '퇴원 연도 1월 1일 + 입원 시각'에 두고 나머지를 offset 으로 계산했다. 입원 안의 간격은 맞지만 연도 안의 날짜는
실제와 다르다. 국민건강영양조사 원시자료는 조사 날짜가 없어서(제한공개 자료) 모든 기록을 조사연도 7월 1일로 둔다.

**eICU 진단은 ICD9 한 개와 ICD10 한 개가 짝일 때만 ICD10 을 쓴다.** 원본이 `401.9, I10` 처럼 두 판을 같이 적는다.
둘 다 넣으면 같은 진단이 두 행이 되므로 최신판인 ICD10 하나만 쓴다. 코드가 그보다 많으면(같은 코드 반복을 빼고 데모 495행) 원본 코딩인 ICD9 를
모두 쓴다. ICD10 쪽이 후보 목록일 때가 있어서다. 저나트륨혈증 `276.1, E87.0, E87.1` 에는 고나트륨혈증 E87.0 이 같이 적혀 있다.
대신 ICD10 에만 있는 세부가 빠진다. `038.9, 518.81, R65.20, J96.0` 에서 중증 패혈증(R65.20)은 남지 않는다.
ICD9 인지는 모양으로 가른다(숫자로 시작, E+숫자 3개, V+숫자 2개). ICD10 교통사고 코드(V43.52 등)는 ICD9 로 잘못 갈라질 수 있고,
그러면 매핑이 안 돼 미매핑으로 드러난다.

**type_concept_id 는 원본에 맞춘다.** EHR 원본은 32817(EHR). 국민건강영양조사 검진값은 조사원이 잰 값이라 32809(Case Report Form),
의사진단 여부는 본인 응답이라 32865(Patient self-report).

그 밖에
- 약 종료일이 없거나 시작일보다 앞서면 시작일로 두고, 원본 값은 `verbatim_end_date` 에 남긴다.
- DuckDB 의 정밀도 없는 `NUMERIC` 은 DECIMAL(18,3) 이라 검사값이 잘린다. 그 컬럼만 DOUBLE 로 만든다.
- 시각은 원본 그대로(Synthea 는 UTC) 둔다.

## 한계

- **만드는 테이블은 11개.** note, visit_detail, provider, care_site, location, cost, payer_plan_period, drug_era, condition_era,
  episode 는 없다.
- **'Maps to value' 를 쓰지 않는다.** "흡연 상태 = 비흡연"처럼 질문과 답이 짝인 매핑을 value_as_concept_id 로 풀지 않고 글자로 둔다.
- **observation_period 는 사람당 한 구간.** 첫 기록부터 마지막 기록까지다.
- **사망원인은 이름 글자로 맞춘다.** 이름이 바뀐 concept 은 못 찾는다.
- **QC 는 DataQualityDashboard 를 대신하지 않는다.** PK, 외래키, 필수값, 도메인, 표준 concept 여부, 날짜 순서, 사망 후·출생 전·관찰기간
  밖 기록을 SQL 로 직접 본다. DQD 가 v5.5 를 지원하는지는 확인하지 않았다.
- **MIMIC, eICU 의 검사와 eICU 의 약은 매핑하지 않았다.**

## 구성

```
omop_cdm_etl/
  schema.py    CDM v5.5.0 테이블 정의(11개)와 DuckDB DDL
  vocab.py     CONCEPT, CONCEPT_RELATIONSHIP, VOCABULARY 읽기, 코드 → 표준 concept 조회표
  ids.py       원본 id → 정수 id 대응표
  builders.py  Synthea 어댑터, 공통 이벤트 → CDM 행 (순수 함수)
  mimic.py     MIMIC-IV Demo 어댑터
  eicu.py      eICU Demo 어댑터
  knhanes.py   국민건강영양조사 어댑터
  etl.py       설정, staging, DuckDB 적재, cdm_source, 보고서
  qc.py        품질 검사와 qc_report.md
scripts/compare_mimic_official.py   공식 MIMIC OMOP 판과 비교
tests/         원본마다 손으로 만든 가짜 fixture 와 테스트 27개
```

## 라이선스와 인용

코드는 MIT (`LICENSE`). 의존성은 pandas(BSD-3), pyarrow(Apache-2.0), duckdb(MIT), pytest(MIT).

| 데이터 (저장소에 없음) | 조건 |
|---|---|
| Synthea 샘플 CSV | Apache-2.0 |
| MIMIC-IV Clinical Database Demo v2.2 | ODbL v1.0 |
| eICU Collaborative Research Database Demo v2.0.1 | ODbL v1.0 |
| MIMIC-IV demo data in the OMOP CDM v0.9 (비교용) | ODbL v1.0 |
| 국민건강영양조사 원시자료 | 질병관리청 이용 서약. 재배포 금지 |
| Athena vocabulary | Athena 이용 약관과 용어집별 라이선스. 재배포 금지 |
| OHDSI EunomiaDatasets | Apache-2.0 (안의 용어는 원 용어집 조건) |

ODbL 데이터를 변환한 CDM(DuckDB, Parquet)을 공개하면 그것도 ODbL 파생 데이터베이스라 ODbL 로 내고 출처를 적어야 한다.
이 저장소는 변환 결과를 담지 않는다.

- Johnson, A., Bulgarelli, L., Pollard, T., Horng, S., Celi, L. A., & Mark, R. (2023). MIMIC-IV Clinical Database Demo (version 2.2).
  PhysioNet. https://doi.org/10.13026/dp1f-ex47
- Johnson, A., Pollard, T., Badawi, O., & Raffa, J. (2021). eICU Collaborative Research Database Demo (version 2.0.1). PhysioNet.
  https://doi.org/10.13026/4mxk-na84
- Kallfelz, M., Tsvetkova, A., Pollard, T., Kwong, M., Lipori, G., Huser, V., Osborn, J., Hao, S., & Williams, A. (2021).
  MIMIC-IV demo data in the OMOP Common Data Model (version 0.9). PhysioNet. https://doi.org/10.13026/p1f5-7x35
- Pollard, T., Moody, B. E., Lehman, L., Gow, B., Fernandes, C., Xie, C., Johnson, A., Mark, R. G., & Heldt, T. (2026). PhysioNet as a
  global platform for biomedical research. Nature Health. https://doi.org/10.1038/s44360-026-00096-z
- 국민건강영양조사 제6기~제8기(2013~2020), 질병관리청
