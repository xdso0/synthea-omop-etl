"""원본 행 수와 CDM 행 수가 맞는지 run_summary.json 으로 확인한다.

    python -m omop_cdm_etl.reconcile reports/run_summary.json

- input_rows: 어댑터가 넘긴 행 수(코드 매핑 전). mapping_delta: 매핑 뒤 늘거나 준 행.
  한 코드가 표준 concept 여럿으로 매핑되면 늘고, 우리 테이블 밖 도메인의 겹친 매핑을 버리면 준다.
- 원본마다 매핑 뒤 행(rows) = 버린 행 + 일부러 뺀 행 + 테이블로 보낸 행 이어야 하고,
  이벤트 테이블마다 여러 원본에서 보낸 행의 합 = 그 테이블의 행 수 여야 한다.
"""
import json
import sys
from pathlib import Path

import pandas as pd

from .schema import DOMAIN_TABLE


def reconcile(summary: dict) -> tuple[pd.DataFrame, list[str]]:
    rows, problems = [], []
    sent = {}
    for source, s in summary["sources"].items():
        excluded = sum(s.get("excluded", {}).values())
        routed = sum(s["to_table"].values())
        before = s.get("input_rows", s["rows"])  # 옛 run_summary 에는 없다
        rows.append({"source": source, "input_rows": before, "mapping_delta": s["rows"] - before,
                     "rows": s["rows"], "dropped": s["dropped"], "excluded": excluded, "routed": routed})
        if s["rows"] != s["dropped"] + excluded + routed:
            problems.append(f"{source}: 읽은 {s['rows']} ≠ 버림 {s['dropped']} + 뺌 {excluded} + 보냄 {routed}")
        for domain, n in s["to_table"].items():
            table = DOMAIN_TABLE[domain]
            sent[table] = sent.get(table, 0) + n
    for table, n in sent.items():
        have = summary["rows"].get(table, 0)
        if have != n:
            problems.append(f"{table}: 원본에서 보낸 {n} ≠ CDM {have}")
    return pd.DataFrame(rows), problems


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    code = 0
    for path in argv if argv is not None else sys.argv[1:]:
        table, problems = reconcile(json.loads(Path(path).read_text(encoding="utf-8")))
        print(f"## {path}\n")
        print("| " + " | ".join(table.columns) + " |")
        print("|" + "---|" * len(table.columns))
        for r in table.itertuples(index=False):
            print("| " + " | ".join(f"{v:,}" if isinstance(v, int) else str(v) for v in r) + " |")
        for p in problems:
            print(f"- 어긋남: {p}")
        print()
        code |= bool(problems)
    return code


if __name__ == "__main__":
    sys.exit(main())
