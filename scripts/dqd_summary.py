"""OHDSI DataQualityDashboard 결과 JSON 을 요약한다.

    python scripts/dqd_summary.py output/dqd/mimic_demo/*.json

통과율은 DQD 정의대로 '해당 없음'과 '오류'를 분모에서 뺀다.
"""
import json
import sys
from pathlib import Path


def summarize(path: Path) -> dict:
    rows = json.loads(Path(path).read_text(encoding="utf-8"))["CheckResults"]
    na = sum(r["notApplicable"] == 1 for r in rows)
    err = sum(r["isError"] == 1 for r in rows)
    ok = [r for r in rows if r["notApplicable"] != 1 and r["isError"] != 1]
    failed = [r for r in ok if r["failed"] == 1]
    by = {}
    for r in failed:
        by[r["checkName"]] = by.get(r["checkName"], 0) + 1
    n = len(ok)
    return {"applicable": n, "passed": n - len(failed), "failed": len(failed), "errored": err,
            "not_applicable": na, "pct": round(100 * (n - len(failed)) / n, 1) if n else 0.0,
            "failed_by_check": dict(sorted(by.items(), key=lambda kv: -kv[1]))}


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    print("| 결과 파일 | 적용 점검 | 통과 | 실패 | 통과율 | 오류 | 해당 없음 | 실패 많은 점검 |\n|---|---:|---:|---:|---:|---:|---:|---|")
    for p in argv if argv is not None else sys.argv[1:]:
        s = summarize(Path(p))
        top = ", ".join(f"{k} {v}" for k, v in list(s["failed_by_check"].items())[:4])
        print(f"| {Path(p).parent.name} | {s['applicable']:,} | {s['passed']:,} | {s['failed']:,} | {s['pct']}% "
              f"| {s['errored']} | {s['not_applicable']:,} | {top} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
