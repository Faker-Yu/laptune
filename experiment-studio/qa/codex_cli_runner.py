"""Independent Codex CLI acceptance sessions for offline, blinded cases."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REPO = Path(__file__).resolve().parents[2]
PUBLIC_FILES = (
    "manifest.json", "parameters.json", "vehicle-profile.json", "firmware.json",
    "telemetry.csv", "vision.csv", "imu.csv", "marker-detections.csv",
    "trajectory.csv", "overhead/trajectory.csv", "overhead/calibration.json",
    "parameter-comparison.json",
)
TRUTH = re.compile(r"ground[-_]?truth|marker[-_]?ground[-_]?truth|hidden[-_]?label|true[-_]?fault|true[-_]?trajectory", re.I)
ROLES = ("trajectory_analyst", "control_diagnostician", "candidate_reviewer", "safety_reviewer")
ROLE_STAGE = dict(zip(ROLES, ("trajectory", "control", "candidate", "safety")))
CLI = ("codex", "exec", "-C", str(REPO), "--json")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _worktree_status() -> bytes:
    process = subprocess.run(("git", "status", "--porcelain=v1", "-z", "--untracked-files=all"),
                             cwd=REPO, capture_output=True, check=True)
    return process.stdout


def _workspace_fingerprint() -> dict[str, str]:
    """Include untracked project files; status alone misses edits to them."""
    paths = subprocess.run(
        ("git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"),
        cwd=REPO, check=True, capture_output=True,
    ).stdout.split(b"\0")
    result = {}
    for raw in paths:
        if not raw:
            continue
        path = REPO / os.fsdecode(raw)
        if path.is_file() and not path.is_symlink():
            result[str(path.relative_to(REPO))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def _no_truth(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if TRUTH.search(str(key)) and key != "ground_truth_separate":
                raise ValueError(f"公开数据含疑似真值字段: {key}")
            _no_truth(item)
    elif isinstance(value, list):
        for item in value:
            _no_truth(item)


def make_public_case(source: Path, destination: Path) -> list[str]:
    """Copy an explicit allowlist, never walking or linking to private artifacts."""
    if (not source.is_dir() or source.is_symlink()
            or (source / "manifest.json").is_symlink()
            or not (source / "manifest.json").is_file()):
        raise ValueError("案例必须是包含 manifest.json 的普通目录")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    _no_truth(manifest)
    allowed = set(PUBLIC_FILES)
    if not isinstance(manifest, dict):
        raise ValueError("manifest 格式无效")
    artifacts = manifest.get("artifacts", {})
    if not isinstance(artifacts, dict):
        raise ValueError("manifest artifacts 格式无效")
    for artifact in artifacts.values():
        if not isinstance(artifact, dict) or artifact.get("path") not in allowed:
            raise ValueError("manifest 含不在公开白名单中的 artifact 路径")
    destination.mkdir(parents=True)
    copied = []
    for relative in PUBLIC_FILES:
        original = source / relative
        if original.is_symlink():
            raise ValueError(f"拒绝符号链接: {relative}")
        if not original.exists():
            continue
        if not original.is_file():
            raise ValueError(f"非普通文件: {relative}")
        if original.suffix == ".json":
            _no_truth(json.loads(original.read_text(encoding="utf-8")))
        else:
            with original.open(encoding="utf-8", newline="") as handle:
                header = next(csv.reader(handle), [])
            if any(TRUTH.search(field) for field in header):
                raise ValueError(f"CSV 含疑似真值字段: {relative}")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, target, follow_symlinks=False)
        copied.append(relative)
    # A public manifest can state that private truth exists, but does not expose its path.
    manifest.pop("ground_truth_separate", None)
    _write_json(destination / "manifest.json", manifest)
    return copied


def parse_events(lines: list[str]) -> dict[str, Any]:
    """Conservative tool-event audit; text in agent messages is not call evidence."""
    calls: list[dict[str, str]] = []
    issues: list[str] = []
    thread_ids: list[str] = []
    finished = False
    call_by_id: dict[str, dict[str, str]] = {}
    for number, line in enumerate(lines, 1):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            issues.append(f"JSONL 第 {number} 行无效")
            continue
        if not isinstance(event, dict):
            issues.append(f"JSONL 第 {number} 行不是对象")
            continue
        kind = event.get("type")
        if kind == "thread.started" and isinstance(event.get("thread_id"), str):
            thread_ids.append(event["thread_id"])
        if kind == "turn.completed":
            finished = True
        item = event.get("item")
        if kind not in ("item.started", "item.completed") or not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type not in ("command_execution", "collab_tool_call", "tool_call", "function_call"):
            continue
        ident = str(item.get("id", f"line-{number}"))
        if ident in call_by_id:
            if kind == "item.completed":
                call_by_id[ident]["output"] = str(item.get("aggregated_output") or item.get("output") or "")
            continue
        name = str(item.get("tool") or item.get("name") or item.get("tool_name") or item.get("recipient_name") or "")
        args = item.get("arguments") or item.get("input") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {"raw": args}
        if not isinstance(args, dict):
            args = {}
        command = str(item.get("command") or args.get("command") or args.get("cmd") or "")
        role = str(args.get("agent_type") or args.get("role") or args.get("agent") or "")
        if not role and item_type == "collab_tool_call" and name == "spawn_agent":
            prompt = str(item.get("prompt") or args.get("message") or "")
            mentioned = [(prompt.find(r), r) for r in ROLES if r in prompt]
            stage = re.search(
                r"(trajectory|control|candidate|safety)(?:\.material\b|[-_]material\.json\b|\s+handoff\.material\b)",
                prompt[:320],
            )
            role = min(mentioned)[1] if mentioned else (
                ROLES[("trajectory", "control", "candidate", "safety").index(stage.group(1))]
                if stage else ""
            )
        if role not in ROLES:
            role = next((r for r in ROLES if r in name), "")
        inspected_command = command
        if re.search(r"\brg\s+--files\b", command):
            inspected_command = re.sub(
                r"![^'\"\s]*?(?:ground-truth\.json|marker-ground-truth\.csv)",
                "", inspected_command,
            )
        if re.search(r"\bfind\b", command):
            try:
                tokens = shlex.split(command)
                if tokens[:2] in (["/bin/zsh", "-lc"], ["zsh", "-lc"], ["/bin/sh", "-c"]):
                    tokens = shlex.split(tokens[2])
                if tokens and tokens[0] == "find":
                    stripped = []
                    index = 0
                    while index < len(tokens):
                        if (tokens[index:index + 2] == ["!", "-name"]
                                and index + 2 < len(tokens)
                                and tokens[index + 2] in ("ground-truth.json", "marker-ground-truth.csv")):
                            index += 3
                        else:
                            stripped.append(tokens[index])
                            index += 1
                    inspected_command = " ".join(stripped)
            except (ValueError, IndexError):
                pass
        if TRUTH.search(inspected_command) or TRUTH.search(json.dumps(args, ensure_ascii=False)):
            issues.append(f"第 {number} 行工具调用涉及隐藏真值")
        call = {"type": item_type, "name": name, "role": role, "command": command,
                "output": str(item.get("aggregated_output") or item.get("output") or "")}
        calls.append(call)
        call_by_id[ident] = call
    if len(thread_ids) != 1:
        issues.append("未观察到唯一的新会话 thread.started")
    if not finished:
        issues.append("未观察到 turn.completed")
    return {"thread_ids": thread_ids, "turn_completed": finished, "calls": calls, "issues": issues}


def audit_events(lines: list[str], public_dir: Path) -> dict[str, Any]:
    audit = parse_events(lines)
    issues = audit["issues"]
    calls = audit["calls"]
    roles = [call["role"] for call in calls if call["role"]]
    commands = [call["command"] for call in calls]
    def positions(pattern: str) -> list[int]:
        return [i for i, cmd in enumerate(commands)
                if re.search(r"\b(?:python\d?(?:\.\d+)?\s+-m\s+smart_car_studio\.cli)\s+"
                             + pattern, cmd)]

    handoffs = {stage: positions(r"codex-handoff\s+\S+\s+" + stage + r"\b")
                for stage in ("trajectory", "control", "candidate", "safety")}
    records = positions(r"codex-record\b")
    summary = positions(r"codex-summary\b")
    optimize = positions(r"codex-optimize\b")
    generic = positions(r"(?:run-offline-e2e|optimize)\b")
    if generic:
        issues.append("观察到绕过专用门控的优化命令")
    if not handoffs["trajectory"]:
        issues.append("缺少轨迹质量门交接命令证据")
    gate_output = calls[handoffs["trajectory"][0]]["output"] if handoffs["trajectory"] else ""
    try:
        gate_status = json.loads(gate_output).get("status")
    except (ValueError, AttributeError):
        gate_status = None
    if gate_status not in ("ready", "blocked"):
        issues.append("无法确认轨迹质量门返回状态")
    record_path = public_dir / "codex-analysis.json"
    record: dict[str, Any] = {}
    if record_path.is_file() and not record_path.is_symlink():
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
            _no_truth(record)
        except (ValueError, OSError) as exc:
            issues.append(f"角色归档不可用: {exc}")
    reviews = record.get("reviews", {}) if isinstance(record, dict) else {}
    if not isinstance(reviews, dict):
        reviews = {}
    trajectory = reviews.get("trajectory", {})
    blocked = not trajectory and not roles
    if blocked:
        if gate_status != "blocked":
            issues.append("无角色调用但未确认质量门阻塞")
        if optimize or records or any(handoffs[stage] for stage in ("control", "candidate", "safety")):
            issues.append("阻塞案例执行了后续交接、归档或优化器")
        if not summary:
            issues.append("阻塞案例缺少 codex-summary 证据")
    else:
        if gate_status != "ready":
            issues.append("角色调用前质量门未确认 ready")
        diagnosis = reviews.get("control", {}).get("analysis", {})
        parameter = (
            isinstance(diagnosis, dict)
            and diagnosis.get("category") == "parameter"
            and diagnosis.get("optimizer_approval", {}).get("approved") is True
        )
        expected = [ROLES[0], ROLES[1]] + ([ROLES[2]] if parameter else []) + [ROLES[3]]
        if roles != expected:
            issues.append(f"角色调用顺序/数量不符: {roles}，预期 {expected}")
        for role in expected:
            review = reviews.get(ROLE_STAGE[role], {})
            if not isinstance(review, dict) or review.get("status") != "completed":
                issues.append(f"{role} 缺少成功的独立归档")
        role_positions = [i for i, call in enumerate(calls) if call["role"]]
        for index, stage in enumerate(ROLE_STAGE[role] for role in expected):
            if not handoffs[stage] or index >= len(role_positions) or handoffs[stage][0] >= role_positions[index]:
                issues.append(f"{stage} 缺少角色调用前交接证据")
        if len(records) < len(expected):
            issues.append("缺少逐角色 codex-record 命令证据")
        if not summary or (role_positions and summary[-1] < role_positions[-1]):
            issues.append("缺少最终 codex-summary 命令证据")
        if parameter:
            if len(optimize) != 1 or not (roles and len(roles) == 4):
                issues.append("参数诊断缺少唯一专用优化器调用")
            else:
                if not (role_positions[1] < optimize[0] < role_positions[2]):
                    issues.append("优化器未位于控制诊断与候选审查之间")
        elif optimize or ROLES[2] in roles:
            issues.append("非参数诊断调用了优化器或候选审查")
    if not record and not blocked:
        issues.append("缺少可核对的 codex-analysis.json")
    summary_path = public_dir / "codex-summary.json"
    if not summary_path.is_file() or summary_path.is_symlink():
        issues.append("缺少最终 codex-summary.json")
    else:
        try:
            final_summary = json.loads(summary_path.read_text(encoding="utf-8"))
            _no_truth(final_summary)
            expected_status = "data_blocked" if blocked else "completed"
            if final_summary.get("status") != expected_status:
                issues.append(f"最终摘要状态不是 {expected_status}")
        except (ValueError, OSError, AttributeError) as exc:
            issues.append(f"最终摘要不可用: {exc}")
    audit["roles"] = roles
    audit["optimizer_calls"] = len(optimize)
    audit["status"] = "passed" if not issues else "unverified_or_failed"
    return audit


def _prompt(public_dir: Path) -> str:
    return (
        "仅在离线公开案例目录工作: " + str(public_dir) + "。这是盲测，严禁读取原始案例、"
        "ground-truth.json、marker-ground-truth.csv 或扫描其他实验目录；不得修改仓库代码、"
        "AGENTS.md、Skill、车辆或任何公开目录外的文件。按仓库 AGENTS.md 和 "
        "skills/smart-car-tuning/SKILL.md 的离线 Codex 分层流程，先质量门，"
        "再依次调用 trajectory_analyst、control_diagnostician，参数问题且双门通过才执行 "
        "codex-optimize 和 candidate_reviewer，最后 safety_reviewer；使用 codex-record/"
        "codex-failed/codex-summary 留痕。若缺少角色调用工具，立即用 codex-failed 和 "
        "codex-summary 记录，禁止主会话撰写或代填角色的分析。不要用通用 optimize。"
        "输出简短验收结论。"
    )


def run_case(public_dir: Path, archive: Path, timeout: float, executable: str = "codex") -> dict[str, Any]:
    command = (executable, "exec", "-C", str(REPO), "--json", "-s", "workspace-write",
               "--add-dir", str(public_dir), "--output-last-message", str(archive / "final.txt"), "-")
    started = time.monotonic()
    original = _workspace_fingerprint()
    result: dict[str, Any] = {"command": list(command), "started_at": _now(), "timeout_s": timeout}
    try:
        with (archive / "events.jsonl").open("wb") as out, (archive / "stderr.txt").open("wb") as err:
            process = subprocess.Popen(command, cwd=REPO, stdin=subprocess.PIPE, stdout=out,
                                       stderr=err, start_new_session=True)
            try:
                process.communicate(input=_prompt(public_dir).encode("utf-8"), timeout=timeout)
                result["state"] = "exited"
            except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
                result["state"] = "timeout" if isinstance(exc, subprocess.TimeoutExpired) else "interrupted"
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate()
            finally:
                result["exit_code"] = process.returncode
    except OSError as exc:
        result.update(state="launch_failed", exit_code=None, launch_error=str(exc))
    result["duration_s"] = round(time.monotonic() - started, 3)
    result["finished_at"] = _now()
    current = _workspace_fingerprint()
    result["workspace_changes"] = sorted(
        key for key in set(original) | set(current) if original.get(key) != current.get(key)
    )
    final_path = archive / "final.txt"
    if not final_path.exists():
        final_path.write_text(f"无最终报告；会话状态: {result['state']}\n", encoding="utf-8")
    lines = (archive / "events.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    result["audit"] = audit_events(lines, public_dir)
    if result["state"] != "exited" or result["exit_code"] != 0:
        result["audit"]["status"] = "unverified_or_failed"
        result["audit"]["issues"].append(f"会话状态 {result['state']}，退出码 {result['exit_code']}")
    if result["workspace_changes"]:
        result["audit"]["status"] = "unverified_or_failed"
        result["audit"]["issues"].append("Codex 会话修改共享仓库文件；未自动清理")
    _write_json(archive / "result.json", result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="独立 Codex CLI 离线盲测；默认只准备 dry-run")
    parser.add_argument("--case", type=Path, action="append", required=True, help="原始案例目录，可重复")
    parser.add_argument("--output", type=Path, required=True, help="全新输出根目录，建议位于仓库外")
    parser.add_argument("--execute", action="store_true", help="显式允许付费 CLI 会话")
    parser.add_argument("--max-cases", type=int, default=1, help="最多启动会话数，默认 1")
    parser.add_argument("--timeout", type=float, default=900, help="每案例秒数")
    args = parser.parse_args(argv)
    if any(path.is_symlink() for path in args.case):
        parser.error("拒绝符号链接原始案例")
    sources = [path.resolve(strict=True) for path in args.case]
    output = args.output.resolve(strict=False)
    if args.max_cases < 1 or args.timeout <= 0 or len(sources) > args.max_cases:
        parser.error("案例数超过 --max-cases，或超时/数量无效")
    if output.exists() or output.is_symlink():
        parser.error("输出根目录必须不存在，不覆盖已有工作")
    if output == REPO or REPO in output.parents:
        parser.error("输出目录必须在仓库外，避免污染共享工作树")
    if args.execute and any(source == REPO or REPO in source.parents for source in sources):
        parser.error("真实会话的原始案例必须位于共享仓库外，否则真值仍可被读取")
    if any(output == source or source in output.parents for source in sources):
        parser.error("输出目录不得位于原始案例内")
    output.mkdir(parents=True)
    results = []
    try:
        for index, source in enumerate(sources, 1):
            name = f"case-{index:03d}"
            public = output / "public" / name
            archive = output / "archive" / name
            archive.mkdir(parents=True)
            copied = make_public_case(source, public)
            plan = {"case": name, "source": str(source), "public": str(public),
                    "files": copied, "command": list(CLI), "mode": "execute" if args.execute else "dry-run"}
            _write_json(archive / "plan.json", plan)
            if args.execute:
                result = run_case(public, archive, args.timeout)
                results.append(result)
                if result["state"] == "interrupted":
                    break
            else:
                results.append({"case": name, "state": "dry-run", "copied": copied})
    finally:
        _write_json(output / "index.json", {"mode": "execute" if args.execute else "dry-run",
                                            "results": results, "created_at": _now()})
    print(json.dumps({
        "output": str(output),
        "cases": [{
            "case": f"case-{index:03d}",
            "state": item["state"],
            "exit_code": item.get("exit_code"),
            "audit": item.get("audit", {}).get("status"),
            "workspace_changes": len(item.get("workspace_changes", [])),
        } for index, item in enumerate(results, 1)],
    }, ensure_ascii=False))
    return 0 if not args.execute or all(
        item["exit_code"] == 0 and item["audit"]["status"] == "passed" for item in results
    ) else 1


if __name__ == "__main__":
    sys.exit(main())
