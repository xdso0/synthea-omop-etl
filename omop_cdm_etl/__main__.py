import argparse
import json
import sys

from .etl import load_config, run
from .qc import run_qc


def main():
    sys.stdout.reconfigure(encoding="utf-8")  # Windows 콘솔에서 한글 경로가 깨지지 않게
    ap = argparse.ArgumentParser(prog="python -m omop_cdm_etl")
    ap.add_argument("command", choices=["run", "qc"])
    ap.add_argument("--config", default="config.example.toml")
    args = ap.parse_args()
    cfg = load_config(args.config)
    if args.command == "run":
        summary = run(cfg)
        print(json.dumps({"rows": summary["rows"], "runtime_sec": summary["runtime_sec"]}, indent=2))
    out, rep = cfg["paths"]["output_dir"], cfg["paths"]["report_dir"]
    results = run_qc(out / "cdm.duckdb", rep / "qc_report.md")
    n = {s: sum(r["status"] == s for r in results) for s in ("PASS", "FAIL", "INFO")}
    print(f"QC: {n['PASS']} PASS, {n['FAIL']} FAIL, {n['INFO']} INFO → {rep / 'qc_report.md'}")


if __name__ == "__main__":
    main()
