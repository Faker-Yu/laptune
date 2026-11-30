"""Generate and score public/private virtual cases without exposing truth to analysis."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from smart_car_studio.codex_handoff import build_codex_summary, prepare_handoff
from smart_car_studio.virtual_data.cases import case_definitions, generate_case, score_case


def run_matrix(output: Path) -> dict:
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"拒绝覆盖：{output}")
    output.mkdir(parents=True)
    results = []
    for case in case_definitions():
        public, private = generate_case(output / "cases", case.case_id)
        first = prepare_handoff(public, "trajectory")
        summary = build_codex_summary(public)
        oracle = score_case(public, private)
        results.append({
            "case_id": case.case_id,
            "public_run": str(public),
            "private_truth": str(private),
            "quality_gate": first["status"],
            "optimizer_eligible": oracle["public"]["optimizer_eligible"],
            "flow_execution": "not_run",
            "fault_recognition": "not_scored",
            "next_run_improvement": "not_scored",
            "oracle_lateral_error_rms": oracle["oracle_lateral_error_rms"],
            "summary_status": summary["status"],
        })
    report = {
        "case_count": len(results),
        "source": "synthetic_case_matrix",
        "scope": "quality_and_generation_only; no LLM diagnosis or real vehicle",
        "cases": results,
    }
    (output / "matrix.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path, help="必须是尚不存在的目录")
    arguments = parser.parse_args()
    report = run_matrix(arguments.output)
    print(json.dumps({
        "case_count": report["case_count"],
        "blocked": sum(item["quality_gate"] == "blocked" for item in report["cases"]),
        "output": str(arguments.output / "matrix.json"),
    }, ensure_ascii=False))
