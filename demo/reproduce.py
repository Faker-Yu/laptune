"""Run the public, deterministic LapTune case without a model account."""

import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiment-studio" / "qa"))

from codex_cli_runner import make_public_case
from pairwise_retest import retest
from smart_car_studio.schemas import load_json, validate_run, write_json
from smart_car_studio.virtual_data.cases import generate_case
from smart_car_studio.virtual_data.search import run_virtual_search


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="A new output directory")
    args = parser.parse_args()
    output = args.output
    output.mkdir(parents=True, exist_ok=False)

    with TemporaryDirectory(prefix="laptune-demo-") as temporary:
        temporary_root = Path(temporary)
        generated, _ = generate_case(temporary_root, "vx-4d0f")
        baseline = output / "experiments" / "baseline"
        make_public_case(generated, baseline)
        generated, _ = generate_case(temporary_root, "vx-c771")
        damaged = output / "experiments" / "time-reversal"
        make_public_case(generated, damaged)

    baseline_quality = validate_run(baseline)
    damaged_quality = validate_run(damaged)
    if not baseline_quality["valid"] or not damaged_quality["optimizer_gate"]["block_optimizer"]:
        raise RuntimeError("The public baseline or quality-gate fixture changed.")

    manifest = load_json(baseline / "manifest.json")
    request = {
        "enabled": True,
        "fixed_structure": manifest["control_structure"],
        "parameters": [
            {"name": f"speed.{side}_{gain}", "range": bounds}
            for side in ("left", "right")
            for gain, bounds in (("kp", [0.12, 0.8]), ("ki", [0.0, 0.12]))
        ],
    }
    search = run_virtual_search(baseline, request, count=24)
    write_json(baseline / "optimizer-result.json", search)
    candidate = next(item for item in search["ranked_candidates"]
                     if item["source"] != "baseline" and item["feasible"] and not item["failed"])

    with TemporaryDirectory(prefix="laptune-retest-") as temporary:
        retest_dir = Path(temporary) / "retest"
        report = retest(baseline, retest_dir, candidate["candidate_id"])
        for pair in report["pairs"]:
            for label in ("baseline", "candidate"):
                path = Path(pair[label]["run_dir"])
                public = output / "retest" / path.name
                make_public_case(path, public)
                pair[label]["run_dir"] = public.relative_to(output).as_posix()

    report["rollback_config"] = "experiments/baseline/parameters.json"
    report["stop_conditions"] = ["invalid evidence", "incomplete run", "navigation error increase"]
    report["quality_gate_example"] = {
        "run_dir": damaged.relative_to(output).as_posix(),
        "optimizer_blocked": damaged_quality["optimizer_gate"]["block_optimizer"],
        "reasons": damaged_quality["optimizer_gate"]["reasons"],
    }
    write_json(output / "report.json", report)
    print(f"{report['disposition']}: {report['speed_improved_pairs']}/{report['comparable_pairs']} "
          f"speed, {report['jointly_improved_pairs']}/{report['comparable_pairs']} joint")


if __name__ == "__main__":
    main()
