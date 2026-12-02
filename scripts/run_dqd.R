# OHDSI DataQualityDashboard 로 CDM 을 점검한다.
#
#   python scripts/dqd_prepare.py output/mimic_demo/cdm.duckdb output/dqd/mimic_demo/cdm.duckdb <Athena 폴더>
#   Rscript scripts/run_dqd.R output/dqd/mimic_demo/cdm.duckdb output/dqd/mimic_demo "MIMIC-IV Demo"
#
# - 원본이 아니라 dqd_prepare.py 가 만든 사본에 돌린다. 결과는 DB 에 쓰지 않고 JSON 으로만 낸다(writeToTable = FALSE).
# - 점검 4종을 뺀다(아래 checks). Athena 폴더를 주지 않고 만든 사본은 concept 가 불완전해 외래키·표준 concept 점검이 거의 다 실패한다.
# - 만들지 않는 CDM 테이블과 용어 테이블은 점검 대상에서 뺀다(TABLES_NOT_BUILT). README 에 같은 목록을 적는다.
args <- commandArgs(trailingOnly = TRUE)
db <- normalizePath(args[1], winslash = "/")
out <- args[2]
name <- if (length(args) >= 3) args[3] else basename(out)

TABLES_NOT_BUILT <- c(
  # 용어 테이블 (concept 만 넣음)
  "CONCEPT", "VOCABULARY", "CONCEPT_ANCESTOR", "CONCEPT_RELATIONSHIP", "CONCEPT_CLASS", "CONCEPT_SYNONYM",
  "RELATIONSHIP", "DOMAIN", "DRUG_STRENGTH", "SOURCE_TO_CONCEPT_MAP", "CONCEPT_METADATA",
  "CONCEPT_RELATIONSHIP_METADATA", "PACK_CONTENT",
  # 이 ETL 이 만들지 않는 CDM 테이블
  "VISIT_DETAIL", "NOTE", "NOTE_NLP", "SPECIMEN", "FACT_RELATIONSHIP", "LOCATION", "CARE_SITE", "PROVIDER",
  "PAYER_PLAN_PERIOD", "COST", "DRUG_ERA", "DOSE_ERA", "CONDITION_ERA", "EPISODE", "EPISODE_EVENT", "METADATA",
  "COHORT", "COHORT_DEFINITION"
)
checks <- DataQualityDashboard::listDqChecks(cdmVersion = "5.5")$checkDescriptions$checkName
# plausibleGenderUseDescendants: concept_ancestor 가 필요해 뺀다.
# 나머지 셋: DQD 2.9 가 '다른 점검으로 대체됐다'고 경고하는 폐기 예정 점검이라 뺀다(기본 실행과 맞춤).
checks <- setdiff(checks, c("plausibleGenderUseDescendants",
                            "plausibleDuringLife", "plausibleTemporalAfter", "plausibleGender"))

cd <- DatabaseConnector::createConnectionDetails(dbms = "duckdb", server = db)
dir.create(out, showWarnings = FALSE, recursive = TRUE)
DataQualityDashboard::executeDqChecks(
  connectionDetails = cd,
  cdmDatabaseSchema = "main", resultsDatabaseSchema = "main", vocabDatabaseSchema = "main",
  cdmSourceName = name, cdmVersion = "5.5",
  numThreads = 1, writeToTable = FALSE, verboseMode = FALSE,
  outputFolder = out, outputFile = "dqd_results.json",
  checkNames = checks, tablesToExclude = TABLES_NOT_BUILT
)
