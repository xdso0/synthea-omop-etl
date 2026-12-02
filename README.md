# omop-cdm-etl

![tests](https://github.com/xdso0/omop-cdm-etl/actions/workflows/tests.yml/badge.svg)

공개된 보건의료 데이터 네 가지를 OMOP CDM v5.5.0으로 바꿉니다. 결과는 DuckDB 파일 하나와 테이블별 Parquet으로 나오고,
직접 짠 품질 검사(QC)를 돌려서 어떤 규칙에 몇 행이 걸렸는지 보고서로 남깁니다.

저장소에는 코드와, 손으로 만든 가짜 시험 데이터만 들어 있습니다. 원본 데이터와 용어 파일은 각자 받아서 설정 파일에 경로를 적으면 됩니다.

## 지원하는 원본

| 원본 | 설정 파일 | 만드는 테이블 | 받는 곳 |
|---|---|---|---|
| Synthea 합성 환자 CSV | `config.example.toml` | person, death, visit, condition, drug, procedure, device, measurement, observation | [synthea.mitre.org/downloads](https://synthea.mitre.org/downloads) (Apache-2.0) |
| MIMIC-IV Clinical Database Demo v2.2 (hosp) | `config.mimic_demo.toml` | person, death, visit, condition(ICD9/10), procedure(ICD9Proc/10PCS), drug(NDC), device, measurement, observation | [physionet.org/content/mimic-iv-demo](https://physionet.org/content/mimic-iv-demo/) (ODbL, 로그인 없음) |
| eICU Collaborative Research Database Demo v2.0.1 | `config.eicu_demo.toml` | person, death, visit, condition(ICD9/10), drug, measurement, observation | [physionet.org/content/eicu-crd-demo](https://physionet.org/content/eicu-crd-demo/) (ODbL, 로그인 없음) |
| 국민건강영양조사 원시자료 | `config.knhanes.toml` | person, visit, measurement(검진 15개 → LOINC), condition(의사진단 6개 → SNOMED) | [knhanes.kdca.go.kr](https://knhanes.kdca.go.kr) (이용 신청과 서약서 제출 필요, 재배포 금지) |

원본마다 다른 건 읽어 들이는 부분(어댑터, `omop_cdm_etl/mimic.py` 등)뿐입니다. 어댑터가 원본을 같은 형식으로 바꿔 넘기면,
코드 매핑과 테이블 분배, 적재, QC는 모두 같은 코드가 처리합니다. 원본을 하나 더 붙이려면 어댑터만 새로 쓰면 됩니다.

```mermaid
flowchart LR
  A[원본 CSV] -->|어댑터, 청크 단위| B[공통 형식]
  V[Athena 용어] --> C
  B --> C[코드 → 표준 concept<br/>도메인별 테이블 결정]
  C --> S[staging parquet]
  S --> D[(DuckDB<br/>CDM v5.5.0)]
  D --> P[테이블별 parquet]
  D --> Q[qc.py → qc_report.md]
  C --> U[unmapped_codes.csv]
```

## 실행

계정 없이 바로 돌려 보려면 Synthea 샘플과 Eunomia 용어 부분집합을 쓰면 됩니다(`config.example.toml`).

```bash
pip install -r requirements.txt
python -m pytest                                     # 가짜 데이터로 도는 테스트

mkdir -p data vocab
B=https://synthetichealth.github.io/synthea-sample-data/downloads
curl -L -o data/synthea.zip $B/latest/synthea_sample_data_csv_latest.zip
unzip -q data/synthea.zip -d data/synthea            # data/synthea/patients.csv ...

E=https://raw.githubusercontent.com/OHDSI/EunomiaDatasets/main/datasets
curl -L -o vocab/s27.zip $E/Synthea27Nj/Synthea27Nj_5.4.zip
curl -L -o vocab/gb.zip  $E/GiBleed/GiBleed_5.3.zip
unzip -q -j vocab/s27.zip CONCEPT.csv CONCEPT_RELATIONSHIP.csv -d vocab/synthea27nj
unzip -q -j vocab/gb.zip GiBleed_5.3/CONCEPT.csv GiBleed_5.3/CONCEPT_RELATIONSHIP.csv -d vocab/gibleed

python -m omop_cdm_etl run --config config.example.toml   # 변환 + QC, 몇 초 걸림
python -m omop_cdm_etl qc  --config config.example.toml   # QC만 다시
```

결과는 `output/cdm.duckdb`, `output/parquet/`, `reports/qc_report.md`에 생깁니다. 새 가상환경에서 위 명령을 그대로 실행해
112명, QC 94 PASS / 1 FAIL이 나오는 것까지 확인했습니다.

MIMIC과 eICU 데모는 PhysioNet에서 로그인 없이 받을 수 있습니다. 폴더 구조는 각 설정 파일 맨 위 주석에 적어 두었습니다.

```bash
M=https://physionet.org/files/mimic-iv-demo/2.2/hosp
for f in patients admissions diagnoses_icd procedures_icd prescriptions labevents d_icd_diagnoses d_icd_procedures d_labitems; do
  curl -L --create-dirs -o data/mimic_demo/hosp/$f.csv.gz $M/$f.csv.gz
done
I=https://physionet.org/files/eicu-crd-demo/2.0.1
for f in patient diagnosis medication lab; do
  curl -L --create-dirs -o data/eicu_demo/$f.csv.gz $I/$f.csv.gz
done
```

이 둘은 ICD와 NDC 코드를 매핑해야 해서 Athena 용어가 있어야 합니다(아래 '용어' 참고). Python은 3.11 이상이 필요합니다.
설정 파일 속 경로는 PC마다 다르니 `config.*.local.toml`로 복사해서 고쳐 쓰세요. 이 이름은 `.gitignore`에 들어 있습니다.

## 용어

[Athena](https://athena.ohdsi.org)에서 받은 폴더를 `vocab_dirs`에 적습니다. 아래 결과는 2026-08-29 배포판(v5.0 29-AUG-26)으로
돌렸습니다. 이 판에 든 주요 용어집 버전은 ICD10CM FY2027, ICD9CM v32, SNOMED CT 2026-02-01 International / 2026-03-01 US,
LOINC 2.82, RxNorm 20260601입니다. 폴더에 `VOCABULARY.csv`가 있으면 용어집별 버전은 `run_summary.json`의 `vocab_versions`에,
배포판 이름(v5.0 29-AUG-26)은 `cdm_source.vocabulary_version`에 기록합니다. Athena 약관상 용어 파일은 다시 배포할 수 없습니다.

Athena 계정이 없으면 OHDSI가 테스트용으로 공개한 [EunomiaDatasets](https://github.com/OHDSI/EunomiaDatasets)(Apache-2.0)의
용어 부분집합을 쓸 수 있습니다. 다만 Synthea에만 쓸 만합니다. 진단과 시술 매핑률이 latest 샘플은 60% 안팎, apr2020 샘플은
96% 정도로 나옵니다. `config.example.toml`이 이 설정입니다. Synthea를 Athena로 돌리려면 이 파일에서 `vocab_dirs`를 Athena 폴더로
바꾸고 `vocabularies` 줄의 주석을 풀면 됩니다. 아래 Synthea 결과는 이렇게 돌린 것입니다.

## 결과

CDM v5.5.0, Athena v5.0 29-AUG-26 기준입니다. Windows 10, 12스레드 CPU에서 한 번씩 돌렸습니다.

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

네 설정 모두 필요한 용어집만 골라 읽습니다(`vocabularies`). 골라 낸 용어집에서 'Maps to'로 연결되는 대상은 자동으로 같이 읽습니다.
Synthea를 Athena 전체(concept 1,016만 개)로 돌려도 결과는 한 행도 다르지 않았고, 시간만 6~7배 더 걸렸습니다(latest 5분 8초, apr2020 9분 20초).

국민건강영양조사는 2013~2020년 원시자료로 돌려서 QC FAIL이 0개인 것을 확인했습니다. 원시자료 이용 조건 때문에 건수는 싣지 않습니다.

### 원본과 CDM 행 수 대사

원본에서 넘어온 행이 어디로 갔는지 표로 정리했습니다(`python -m omop_cdm_etl.reconcile reports/run_summary.json`).
실제로 검증하는 것은 **테이블마다 여러 원본에서 보낸 행의 합이 CDM 테이블의 행 수와 같은지**입니다. 네 원본 모두 같았습니다.
나머지 열은 기록을 보여 주는 것입니다. '매핑으로 늘어난 행'은 매핑 뒤 행 수에서 매핑 전 행 수를 뺀 값이라 그 자체로는 검증이 아니고,
'버린 행 + 뺀 행 + 보낸 행 = 매핑 뒤 행'도 코드 구조상 거의 항상 성립합니다. 어댑터와 매핑 사이에서 행이 사라지면 '매핑으로 늘어난 행'이
줄어드는 것으로만 보이고 따로 경고하지는 않습니다.

| 원본 | 파일 | 매핑 전 | 매핑으로 늘어난 행 | 버린 행 | 뺀 행 | 테이블로 보낸 행 |
|---|---|---:|---:|---:|---:|---:|
| Synthea latest | conditions / medications / immunizations / procedures | 4,017 / 6,468 / 1,635 / 19,245 | 3 / 0 / 0 / 0 | 0 | 0 | 4,020 / 6,468 / 1,635 / 19,245 |
| | observations | 86,168 | 0 | 0 | 3,225 | 82,943 |
| Synthea apr2020 | conditions / medications / immunizations / procedures | 8,376 / 42,989 / 15,478 / 34,981 | 20 / 12 / 0 / 0 | 0 | 0 | 8,396 / 43,001 / 15,478 / 34,981 |
| | observations | 299,697 | 0 | 0 | 30,379 | 269,318 |
| MIMIC-IV Demo | diagnoses_icd / procedures_icd / prescriptions / labevents | 4,506 / 722 / 18,087 / 107,727 | 270 / 1 / 84 / 0 | 0 | 0 | 4,776 / 723 / 18,171 / 107,727 |
| eICU Demo | diagnosis / medication / lab | 25,433 / 72,968 / 434,660 | 921 / 0 / 0 | 16 / 0 / 28 | 0 | 26,338 / 72,968 / 434,632 |

- **매핑으로 늘어난 행**은 코드 하나가 표준 concept 둘 이상으로 매핑된 경우입니다. 예를 들어 ICD-10 `E11.22`는 "2형 당뇨병"과
  "2형 당뇨병에 의한 만성 신장병" 두 concept으로 가고, OMOP 규칙대로 condition에 두 행이 들어갑니다.
- **버린 행**은 eICU에서 나이가 비어 사람을 만들지 못한 3명의 기록입니다.
- **뺀 행**은 Synthea의 QALY·DALY·QOLS와 사망원인(death로 옮김)입니다.
- eICU 진단의 '매핑 전'은 한 칸에 적힌 코드를 나눈 뒤의 행 수입니다(원본 24,978행).

### OHDSI DataQualityDashboard

직접 짠 QC와 별개로, OHDSI 표준 품질 점검 도구인 DataQualityDashboard(DQD) 2.9.1을 네 원본 CDM에 돌렸습니다(`cdmVersion = "5.5"`).
통과율은 DQD가 '해당 없음'으로 판정한 점검을 뺀 '적용된 점검' 기준입니다. 실행 오류는 네 원본 모두 0개입니다.

| | Synthea latest | Synthea apr2020 | MIMIC-IV Demo | eICU Demo |
|---|---:|---:|---:|---:|
| 적용된 점검 | 843 | 746 | 768 | 638 |
| 통과 | 835 | 734 | 732 | 626 |
| **통과율** | **99.1%** | **98.4%** | **95.3%** | **98.1%** |

실패한 점검을 하나씩 확인했습니다. 크게 세 가지입니다.

- **MIMIC 날짜 30개(plausibleValueHigh)**: MIMIC은 재식별을 막으려고 날짜를 2100년대로 옮겨 두었습니다. "오늘 이후 날짜"
  점검이 모든 날짜 열에서 실패합니다. MIMIC의 실패 36개 중 30개가 이것입니다.
- **오래된 날짜(plausibleValueLow)**: Synthea는 환자의 평생을 만들어서 1950년 이전 기록이 있습니다(apr2020 관찰 시작 93명, 가장 이른 날 1912-07-21).
- **매핑되지 않은 코드와 단위(standardConceptRecordCompleteness, sourceConceptRecordCompleteness, sourceValueCompleteness)**:
  위 매핑률 표에서 0%로 적은 MIMIC·eICU 검사와 eICU 약, NDC가 없는 MIMIC 처방(16.7%), ICD 코드 없이 진단명만 있는 eICU 진단(14.7%),
  Synthea 사망원인 1건, `{score}`·`{#}` 같은 단위입니다. 이런 단위는 Athena의 UCUM 용어에 아예 없습니다.
- **Synthea 방문 종류 4개(home, virtual, snf, hospice)**: Visit concept을 설정에 적지 않아 0으로 남았습니다(latest 169행). 원본의
  성질이 아니라 이 설정에서 고칠 수 있는 부분입니다. `config.example.toml`의 주석에 넣을 concept 번호를 적어 두었습니다.
- **eICU measurePersonCompleteness**: eICU에서 시술·관찰 기록이 있는 사람이 거의 없다는 뜻입니다. 이 ETL은 eICU의 시술 파일을 읽지 않습니다.
- **Synthea 검사 단위(plausibleUnitConceptIds)**: 적혈구 분포폭 검사(LOINC 788-0, 단위 %)가 Synthea 원본에서 fL로 291행 적혀 있습니다.
- **apr2020 fkDomain 51행**: 위 '남은 FAIL'에 적은 Note 도메인 검사입니다.

DQD를 돌린 방법과 바꾼 점입니다(`scripts/dqd_prepare.py`, `scripts/run_dqd.R`).

- 원본 CDM은 그대로 두고 사본에 돌렸습니다. R의 duckdb 패키지(1.2.1)가 이 ETL이 쓰는 Python duckdb(2.0) 파일을 읽지 못해서,
  사본을 오래된 저장 형식으로 만들었습니다.
- 사본에는 Athena CONCEPT 전체를 넣었습니다. ETL이 QC용으로 넣는 concept 테이블은 필요한 용어집만 담고 빈 값을 빈 문자열로 두어서,
  그대로 돌리면 외래키·표준 concept 점검이 거의 다 실패로 나옵니다. 처음에는 이걸 몰라 통과율이 90%대 초반으로 나왔습니다.
- 이 ETL이 만들지 않는 테이블(provider, visit_detail 등)은 점검 대상에서 빼고, 외래키가 가리키는 네 개는 빈 테이블로 만들었습니다.
- R DB 연결 패키지(DatabaseConnector 6.3)가 DuckDB의 시간대 확장을 불러오지 않아 `CURRENT_DATE`가 없습니다. 같은 값을 돌려주는
  매크로를 사본에 만들었습니다.
- 실제로 돈 점검은 27종 중 **21종**입니다. 4종은 직접 뺐습니다. 폐기 예정 3종(plausibleDuringLife, plausibleTemporalAfter,
  plausibleGender)은 DQD가 다른 점검으로 대체됐다고 경고하고, plausibleGenderUseDescendants는 concept_ancestor가 필요한데 넣지 않았습니다.
  나머지 2종(fkClass, measureConditionEraCompleteness)은 점검 대상에서 뺀 테이블에만 걸려 있어서 돌지 않았습니다. 이 ETL은 condition_era를
  만들지 않으므로 measureConditionEraCompleteness를 돌렸다면 실패했을 것입니다. **성별 타당성 점검도 이번 결과에 없습니다.**

### 원본 코드 매핑률

| 원본 파일 | 매핑률 | 미매핑 코드 / 전체 코드 |
|---|---:|---:|
| Synthea latest: conditions, procedures, medications, immunizations, observations | 99.6%, 99.5%, 100%, 100%, 99.8% | 3/188, 2/259, 0/139, 0/21, 4/211 |
| Synthea apr2020: 같은 순서 | 98.5%, 99.1%, 100%, 100%, 99.97% | 2/129, 2/137, 0/131, 0/18, 8/121 |
| MIMIC: diagnoses_icd, procedures_icd, prescriptions, labevents | 99.1%, 99.9%, 83.3%, 0% | 13/1,474, 1/352, 63/1,291, 498/498 |
| eICU: diagnosis, medication, lab | 85.6%, 0%, 0% | 231/704, 2,403/2,403, 147/147 |
| 국민건강영양조사: 검진, 의사진단 | 100%, 100% | 0/15, 0/6 |

0%인 곳은 원본에 표준 코드가 없어서입니다. MIMIC 검사(itemid), eICU 검사 이름과 약(HICL 번호)은 Athena에 없습니다.
이런 행도 버리지 않고 concept 0으로 넣고, 원래 값은 `*_source_value`에 둡니다. 검사 이름을 LOINC로 바꾸는 매핑표를 만들면
채울 수 있는데, 아직 만들지 않았습니다.

eICU 진단에서 매핑이 안 된 것은 대부분 ICD 코드 없이 진단명만 적힌 행입니다. 진단 칸에 ICD9 시술 코드 `31.1`(임시 기관절개)이
적힌 행도 있는데, 이걸 진단 코드로 찾다 보니 매핑이 안 됩니다.

국민건강영양조사는 변수 21개에 코드를 직접 붙였습니다(`knhanes.py`의 `EXAM`, `DIAGNOSIS`). 고른 LOINC와 SNOMED 코드가
이 Athena 판에서 모두 유효한 표준 concept인지 확인했습니다.

### 남은 FAIL

모두 원본 데이터가 그렇게 생긴 것이라 지우거나 날짜를 고치지 않았습니다. 분석할 때 걸러야 할 행이 있다는 걸 QC가 알려 주는 게 맞다고 봤습니다.

- **Synthea after_death**: latest에서 사망한 12명은 모두 사망 2~8일 뒤에 wellness 방문이 하나씩 있습니다. 사망원인 기록이
  이 방문에 붙어 있어서 사망진단 절차로 보입니다. apr2020의 33행은 전부 사망 다음 날, UTC 0~2시입니다. 사망일에는 시각이 없고
  다른 기록은 UTC로 적혀 있어서, 미국 동부 시각으로 바꾸면 사망 당일 저녁입니다. Synthea가 사망일을 어느 시간대 기준으로
  적는지는 확인하지 못했습니다.
- **Synthea domain_conformance**: latest observation 1행(LOINC 70006-2)과 apr2020 measurement 51행(LOINC 75443-2)입니다.
  표준 도메인이 Note인데, 이 ETL은 note 테이블을 만들지 않아서 원래 테이블에 남았습니다.
- **MIMIC after_death**: 사망 다음 날 시작한 처방 2행입니다.
- **eICU after_death**: 3개 테이블에서 3,814행, 35명이고 원인은 두 가지입니다.
  3,745행은 자기 입원 기간 안의 기록입니다. 그런데 eICU에는 날짜가 없어서 입원을 모두 '퇴원 연도 1월 1일'에 놓았고(설계 결정 참고),
  그 때문에 같은 해 입원이 여러 번인 사람은 다른 입원에서 사망한 날보다 뒤로 밀렸습니다.
  나머지 69행은 원본 기록 시각부터 자기 입원의 퇴원 시각보다 뒤입니다. 65행(진단 28행은 200~1,130분 뒤, 약 37행은 88분~12일 뒤)은
  사망한 입원이 끝난 뒤의 기록입니다. 약 4행은 사망하지 않은 다른 입원이 끝나고 45~385분 뒤의 기록인데, 1월 1일 배치 때문에
  사망일보다 뒤에 놓였습니다. 원본에 그렇게 적혀 있어서 그대로 두었습니다.

### 고친 것

- Synthea 사망원인(LOINC 69453-9)이 observation에 들어가던 것을 death 테이블로 옮겼습니다. 원본에는 코드가 없고
  'Overdose (disorder)' 같은 이름만 있어서, 괄호 부분을 떼고 SNOMED 이름과 맞춥니다. 폐기되지 않은 concept 중 이름이 정확히
  하나만 맞을 때만 연결합니다. latest 12명 중 11명이 연결됐고, 남은 1명(Chronic obstructive bronchitis)은 Athena에 같은 이름의
  유효한 concept이 없습니다.
- QALY, DALY, QOLS는 Synthea가 계산해서 넣는 요약 지표라 CDM에서 뺐습니다(latest 3,213행, apr2020 30,363행).
  뺀 건수는 `run_summary.json`의 `excluded`에 남깁니다.
- 'Face mask'처럼 표준 도메인이 Device인 시술은 device_exposure로 보냅니다.
- 백혈병 ICD 코드처럼 Condition과 Episode(관해, 진행) 두 concept으로 매핑되는 코드가 condition에 두 번 들어가던 것을
  고쳤습니다. 우리가 만드는 테이블로 갈 매핑이 있으면 나머지 도메인 매핑은 버립니다(MIMIC 4행).
- eICU 진단 칸에 코드가 3개 이상이면 무조건 두 번째 코드를 ICD10으로 보고 쓰던 버그를 고쳤습니다(데모 528행).
  저나트륨혈증 81행이 고나트륨혈증(E87.0)으로 들어가 있었고, 434행은 ICD9 코드를 ICD10으로 찾는 바람에 매핑이 안 됐습니다.
  진단 매핑률이 83.6%에서 85.6%로 올랐습니다.
- 국민건강영양조사에서 같은 ID가 여러 해 자료에 나오면 사람이 두 번 들어가던 문제를 고쳤습니다. 실제 2013~2020 자료에는
  겹치는 ID가 없어서 결과는 달라지지 않았습니다.

### MIMIC: PhysioNet 공식 OMOP 판과 비교

PhysioNet에 공개된 [MIMIC-IV demo data in the OMOP CDM](https://physionet.org/content/mimic-iv-demo-omop/) v0.9와
`scripts/compare_mimic_official.py`로 비교했습니다. 공식 판이 v1.0 데모로 만들어져서, 이쪽도 같은 v1.0으로 돌려 맞췄습니다.
100명 모두 출생연도와 성별이 같았고, 공식 판의 사망자 15명은 사망일까지 같았습니다(v2.2 데모는 퇴원 후 1년 안의 원외 사망까지
담고 있어 31명). 크게 다른 점은 세 가지입니다.

- **방문 수 275 대 852**: 이 ETL은 입원 한 번을 방문 하나로 봅니다. 공식 판은 응급실 체류와 외래 기록도 따로 방문으로 만들었습니다.
- **검사 매핑률 0% 대 94%**: 공식 판은 itemid를 LOINC로 바꾸는 매핑표를 직접 만들어 썼습니다.
- **진단 concept 겹침(Jaccard) 0.78**: 차이의 상당 부분은 용어 버전 때문입니다. 공식 판은 2020년 용어를 썼고, 공식 판 진단 concept
  965개 중 72개는 지금 용어에서 표준이 아닙니다.

## 설계 결정

**원본 ID와 정수 ID의 대응표를 파일로 남깁니다.** person_id, visit_occurrence_id는 정수여야 해서 UUID를 그대로 넣을 수 없습니다.
해시로 줄이면 충돌할 수 있고, 돌릴 때마다 번호를 새로 매기면 데이터가 늘어날 때 기존 사람의 번호가 바뀝니다.
그래서 `output/id_maps/*.csv`에 대응표를 두고, 처음 보는 값에만 (최대값 + 1)부터 번호를 붙입니다. 이벤트 테이블의 PK는
모든 컬럼으로 정렬한 순서대로 매기기 때문에, 청크 크기를 바꾸거나 다시 돌려도 번호가 같습니다(`test_rerun_and_chunksize_give_identical_ids`).

**들어갈 테이블은 원본 파일이 아니라 표준 concept의 도메인으로 정합니다.** Synthea conditions 파일에는 고용 상태나 교육 수준 같은
항목이 섞여 있습니다. 파일 이름대로 넣으면 condition_occurrence에 "Full-time employment"가 들어가서 질환 코호트가 오염됩니다.

**매핑이 안 된 행도 버리지 않습니다.** concept_id를 0으로 넣고 원래 코드는 `*_source_value`에 둡니다. 버리면 원본과 행 수가
안 맞아도 왜 그런지 알 수 없습니다. 어떤 코드가 몇 건 빠졌는지는 `reports/unmapped_codes.csv`에 많은 순서대로 나옵니다.

**청크 단위로 읽고 마무리는 DuckDB가 합니다.** 원본을 `chunksize`행씩 읽어 staging parquet로 씁니다. PK 부여,
observation_period 계산, 타입 맞추기는 DuckDB에서 SQL로 처리합니다. 용어는 한 번에 메모리에 올립니다.

**CDM 버전은 v5.5.0입니다.** 2026-08-25에 나온 최신판입니다. 이 ETL이 만드는 테이블에서는 v5.4.3보다 선택 컬럼 5개가 늘어난 것
말고는 차이가 없습니다(cdm_source.cdm_release_identifier, measurement.value_as_source_concept_id, observation의 세 개).
v5.4용 도구가 늘어난 컬럼을 어떻게 다루는지는 확인하지 않았습니다. 테이블 정의는 OHDSI CommonDataModel v5.5.0의
`OMOP_CDMv5.5_Field_Level.csv`를 그대로 옮겼습니다.

**eICU와 국민건강영양조사는 날짜를 정해서 넣습니다.** eICU는 모든 시각이 ICU 입실 시점부터 몇 분 지났는지(offset)로 적혀 있고,
연도는 퇴원 연도만 있습니다. 그래서 병원 입원 시각을 '퇴원 연도 1월 1일 + 입원 시각'으로 두고 나머지는 offset으로 계산했습니다.
한 입원 안의 시간 간격은 맞지만, 연중 날짜는 실제와 다릅니다. 국민건강영양조사 원시자료에는 조사일이 없어서(제한공개 항목)
모든 기록을 조사연도 7월 1일로 둡니다.

**eICU 진단은 ICD9와 ICD10이 한 개씩 짝일 때만 ICD10을 씁니다.** 원본 진단 칸에는 `401.9, I10`처럼 두 판의 코드가 같이 적혀 있습니다.
둘 다 넣으면 같은 진단이 두 번 들어가니 최신판인 ICD10만 씁니다. 코드가 그보다 많으면(같은 코드 반복을 빼고 데모 495행)
원래 코딩인 ICD9를 모두 씁니다. ICD10 쪽이 후보를 늘어놓은 것일 때가 있어서입니다. 저나트륨혈증 `276.1, E87.0, E87.1`에는
고나트륨혈증 코드 E87.0이 같이 적혀 있습니다. 대신 ICD10에만 있는 세부 정보는 빠집니다. 예를 들어 `038.9, 518.81, R65.20, J96.0`에서
중증 패혈증(R65.20)은 남지 않습니다. ICD9인지는 코드 모양으로 가릅니다. 숫자로 시작하거나, E 뒤에 숫자 3개, V 뒤에 숫자 2개면
ICD9로 봅니다. ICD10 교통사고 코드(V43.52 등)는 ICD9로 잘못 분류될 수 있는데, 그러면 매핑이 안 돼서 미매핑 목록에 나타납니다.

**type_concept_id는 원본 성격에 맞춥니다.** 진료 기록 원본은 32817(EHR)입니다. 국민건강영양조사 검진값은 조사원이 잰 값이라
32809(Case Report Form), 의사진단 여부는 본인이 답한 것이라 32865(Patient self-report)로 둡니다.

그 밖에

- 약 종료일이 없거나 시작일보다 빠르면 시작일로 두고, 원래 값은 `verbatim_end_date`에 남깁니다.
- DuckDB에서 정밀도를 지정하지 않은 `NUMERIC`은 DECIMAL(18,3)이라 검사값이 잘립니다. 그래서 이 컬럼만 DOUBLE로 만듭니다.
- 시각은 원본 그대로 둡니다(Synthea는 UTC).

## 한계

- **만드는 테이블은 11개입니다.** note, visit_detail, provider, care_site, location, cost, payer_plan_period, drug_era,
  condition_era, episode는 없습니다.
- **'Maps to value'를 쓰지 않습니다.** "흡연 상태 = 비흡연"처럼 질문과 답이 한 쌍인 매핑을 value_as_concept_id로 풀지 않고 글자로 둡니다.
- **observation_period는 사람당 한 구간입니다.** 첫 기록부터 마지막 기록까지입니다.
- **사망원인은 이름으로 맞춥니다.** concept 이름이 바뀌면 찾지 못합니다.
- **직접 짠 QC는 핵심 규칙만 봅니다.** PK, 외래키, 필수값, 도메인, 표준 concept 여부, 날짜 순서, 사망 후·출생 전·관찰기간 밖 기록입니다.
  넓은 점검은 위의 DQD 결과를 보세요. DQD에서 성별 타당성 점검은 빠져 있습니다.
- **MIMIC과 eICU의 검사, eICU의 약은 매핑하지 않았습니다.**

## 구성

```
omop_cdm_etl/
  schema.py    CDM v5.5.0 테이블 정의(11개)와 DuckDB DDL
  vocab.py     CONCEPT, CONCEPT_RELATIONSHIP, VOCABULARY 읽기, 코드 → 표준 concept 조회표
  ids.py       원본 ID → 정수 ID 대응표
  builders.py  Synthea 어댑터, 공통 형식 → CDM 행 변환
  mimic.py     MIMIC-IV Demo 어댑터
  eicu.py      eICU Demo 어댑터
  knhanes.py   국민건강영양조사 어댑터
  etl.py       설정 읽기, staging, DuckDB 적재, cdm_source, 보고서
  qc.py        품질 검사와 qc_report.md
omop_cdm_etl/reconcile.py           원본과 CDM 행 수 대사
scripts/compare_mimic_official.py   공식 MIMIC OMOP 판과 비교
scripts/dqd_prepare.py, run_dqd.R, dqd_summary.py   DQD 실행 준비, 실행, 요약
scripts/mapping_sample.py           매핑 정확도 표본 뽑기와 집계
tests/         원본마다 손으로 만든 가짜 데이터와 테스트 40개
```

## 라이선스와 인용

코드는 MIT입니다(`LICENSE`). 의존성은 pandas(BSD-3), pyarrow(Apache-2.0), duckdb(MIT), pytest(MIT)이고,
간접 의존성까지 GPL·AGPL 계열은 없습니다. `schema.py`의 테이블 정의는 [OHDSI CommonDataModel](https://github.com/OHDSI/CommonDataModel)
v5.5.0(Apache License 2.0)의 필드 정의 파일에서 컬럼 이름, 타입, 필수 여부만 옮겼습니다.

| 데이터 (저장소에 없음) | 조건 |
|---|---|
| Synthea 샘플 CSV | Apache-2.0 |
| MIMIC-IV Clinical Database Demo v2.2 | ODbL v1.0 |
| eICU Collaborative Research Database Demo v2.0.1 | ODbL v1.0 |
| MIMIC-IV demo data in the OMOP CDM v0.9 (비교용) | ODbL v1.0 |
| 국민건강영양조사 원시자료 | 질병관리청 이용 서약, 재배포 금지 |
| Athena vocabulary | Athena 이용 약관과 용어집별 라이선스, 재배포 금지 |
| OHDSI EunomiaDatasets | Apache-2.0 (안에 든 용어는 각 용어집 조건을 따름) |

ODbL 데이터를 변환한 CDM(DuckDB, Parquet)을 공개하면 그것도 ODbL 파생 데이터베이스가 되므로, ODbL로 공개하고 출처를 밝혀야 합니다.
이 저장소에는 변환 결과를 올리지 않았습니다. 위 결과 표의 MIMIC, eICU 수치는 아래 데이터베이스에서 만든 산출물입니다.

> Contains information from MIMIC-IV Clinical Database Demo and eICU Collaborative Research Database Demo,
> which are made available under the Open Database License (ODbL) v1.0.

코드와 시험 데이터에 들어 있는 LOINC, SNOMED CT 코드는 식별자로만 쓰고, 용어집 파일은 포함하지 않았습니다.
SNOMED CT를 실제로 쓰려면 각자 Athena에서 받을 때 SNOMED International 라이선스에 동의해야 합니다.

> This material contains content from LOINC (http://loinc.org). LOINC is copyright © 1995-2026, Regenstrief Institute, Inc.
> and the Logical Observation Identifiers Names and Codes (LOINC) Committee and is available at no cost under the license at
> http://loinc.org/license. LOINC® is a registered United States trademark of Regenstrief Institute, Inc.
>
> SNOMED CT® is a registered trademark of SNOMED International.

- Johnson, A., Bulgarelli, L., Pollard, T., Horng, S., Celi, L. A., & Mark, R. (2023). MIMIC-IV Clinical Database Demo (version 2.2).
  PhysioNet. https://doi.org/10.13026/dp1f-ex47
- Johnson, A., Pollard, T., Badawi, O., & Raffa, J. (2021). eICU Collaborative Research Database Demo (version 2.0.1). PhysioNet.
  https://doi.org/10.13026/4mxk-na84
- Kallfelz, M., Tsvetkova, A., Pollard, T., Kwong, M., Lipori, G., Huser, V., Osborn, J., Hao, S., & Williams, A. (2021).
  MIMIC-IV demo data in the OMOP Common Data Model (version 0.9). PhysioNet. https://doi.org/10.13026/p1f5-7x35
- Pollard, T., Moody, B. E., Lehman, L., Gow, B., Fernandes, C., Xie, C., Johnson, A., Mark, R. G., & Heldt, T. (2026). PhysioNet as a
  global platform for biomedical research. Nature Health. https://doi.org/10.1038/s44360-026-00096-z
- 국민건강영양조사 제6기~제8기(2013~2020), 질병관리청
