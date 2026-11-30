from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .archive import (
    ArchiveError,
    load_run,
    resolve_root,
    resolve_run_path,
    scan_runs,
    summarize_run,
)
from .knowledge import load_entries
from .replay import build_replay, downsample

OFFLINE_DEFAULTS = {
    "offline_only": True,
    "real_vehicle_action_allowed": False,
    "network_access": "disabled",
    "human_review_required": True,
}


UI_ROOT = Path(__file__).parent / "ui"


def _offline(value: object) -> object:
    """给工作台响应加上不可绕过的离线权限边界。"""
    if isinstance(value, dict):
        result = dict(value)
        result.update(OFFLINE_DEFAULTS)
        return result
    return value


class Handler(BaseHTTPRequestHandler):
    """本地离线工作台 HTTP API。"""

    def _default_root(self) -> str | None:
        configured = getattr(self.server, "experiments_root", None)
        return str(configured) if configured else None

    def _request_root(self, query: dict[str, list[str]]) -> str:
        values = query.get("root")
        root = values[0] if values else self._default_root()
        if not root:
            raise ArchiveError("请提供 experiments 根目录 root")
        if not isinstance(root, str):
            raise ArchiveError("experiments 根目录 root 必须是字符串")
        resolved = resolve_root(root)
        configured = getattr(self.server, "experiments_root", None)
        if configured is not None and resolved != resolve_root(configured):
            raise ArchiveError("请求的 experiments 根目录不在服务允许范围内")
        return str(resolved)

    def _request_body(self) -> dict[str, object]:
        raw_length = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_length)
        except (TypeError, ValueError) as exc:
            raise ArchiveError("Content-Length 必须是非负整数") from exc
        if length < 0 or length > 4 * 1024 * 1024:
            raise ArchiveError("请求体过大或 Content-Length 无效")
        payload = self.rfile.read(length).decode("utf-8") if length else "{}"
        body = json.loads(payload)
        if not isinstance(body, dict):
            raise ArchiveError("请求体必须是 JSON 对象")
        return body

    def _body_run_dir(self, body: dict[str, object]) -> Path:
        root = body.get("root")
        if root is None:
            root = self._default_root()
        run_dir = body.get("run_dir", body.get("run_id"))
        if not root:
            raise ArchiveError("需要提供 experiments 根目录 root")
        if not isinstance(root, str):
            raise ArchiveError("experiments 根目录 root 必须是字符串")
        if not isinstance(run_dir, str) or not run_dir:
            raise ArchiveError("缺少 run_dir")
        query_root = self._request_root({"root": [root]})
        if Path(run_dir).name == run_dir and run_dir not in (".", ".."):
            try:
                return resolve_run_path(query_root, run_dir)
            except FileNotFoundError:
                return load_run(query_root, run_dir)[0]
        return resolve_run_path(query_root, run_dir)

    def _new_run_dir(self, body: dict[str, object]) -> Path:
        root = body.get("root", self._default_root())
        run_dir = body.get("run_dir", body.get("run_id"))
        if not isinstance(root, str) or not root or not isinstance(run_dir, str):
            raise ArchiveError("生成实验需要 root 和单个目录名")
        if not run_dir or run_dir in (".", "..") or Path(run_dir).name != run_dir or "\\" in run_dir:
            raise ArchiveError("新实验目录名无效")
        return Path(self._request_root({"root": [root]})) / run_dir

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query, keep_blank_values=True)
        try:
            if path == "/api/health":
                configured = getattr(self.server, "experiments_root", None)
                self._json({
                    "ok": True,
                    "service": "smart-car-experiment-studio",
                    "version": "0.3.0",
                    "experiments_root": str(resolve_root(configured)) if configured else None,
                })
                return
            if path == "/api/runs":
                self._json(scan_runs(self._request_root(query)))
                return
            if path == "/api/run":
                root = self._request_root(query)
                run_id = (query.get("run_id") or [None])[0]
                if not run_id:
                    raise ArchiveError("缺少 run_id")
                directory, report, trajectory = load_run(root, run_id)
                summary = summarize_run(directory, root=resolve_root(root))
                self._json(
                    {
                        "version": 1,
                        "root": str(resolve_root(root)),
                        "summary": summary,
                        "report": report,
                        "trajectory": trajectory if (query.get("include") or [""])[0] == "trajectory" else [],
                    }
                )
                return
            if path == "/api/trajectory":
                root = self._request_root(query)
                run_id = (query.get("run_id") or [None])[0]
                if not run_id:
                    raise ArchiveError("缺少 run_id")
                directory, _, trajectory = load_run(root, run_id)
                limit = int((query.get("limit") or ["1200"])[0])
                if limit < 1:
                    raise ArchiveError("limit 必须大于 0")
                if len(trajectory) > limit:
                    if limit == 1:
                        trajectory = [trajectory[0]]
                    else:
                        trajectory = downsample(trajectory, limit)
                self._json(
                    {
                        "version": 1,
                        "run_id": directory.name,
                        "samples": len(trajectory),
                        "trajectory": trajectory,
                    }
                )
                return
            if path == "/api/replay":
                root = self._request_root(query)
                run_id = (query.get("run_id") or [None])[0]
                if not run_id:
                    raise ArchiveError("缺少 run_id")
                directory, _, _ = load_run(root, run_id)
                limit = int((query.get("limit") or ["600"])[0])
                self._json(build_replay(directory, limit=limit))
                return
            if path == "/api/report":
                root = self._request_root(query)
                run_id = (query.get("run_id") or [None])[0]
                if not run_id:
                    raise ArchiveError("缺少 run_id")
                _, report, _ = load_run(root, run_id)
                self._json(report, download=(query.get("download") or ["0"])[0] == "1")
                return
            if path == "/api/codex-summary":
                root = self._request_root(query)
                run_id = (query.get("run_id") or [None])[0]
                if not run_id:
                    raise ArchiveError("缺少 run_id")
                directory, _, _ = load_run(root, run_id)
                record = directory / "codex-analysis.json"
                if record.is_symlink():
                    raise ArchiveError("拒绝符号链接角色记录")
                if not record.is_file():
                    self._json({"run_id": run_id, "status": "not_started", "layers": None})
                    return
                from .codex_handoff import build_codex_summary
                self._json(build_codex_summary(directory, persist=False))
                return
            if path == "/api/knowledge":
                self._json({"references": [
                    entry.to_dict(reason="本地知识目录", score=0)
                    for entry in load_entries()
                ]})
                return
            if path == "/" or path == "/index.html":
                self._file(UI_ROOT / "index.html", "text/html; charset=utf-8")
                return
            self._json_error("找不到接口", 404)
        except (ArchiveError, FileNotFoundError, ValueError, OSError, json.JSONDecodeError) as exc:
            self._json_error(str(exc), 400 if not isinstance(exc, FileNotFoundError) else 404)

    def do_POST(self) -> None:
        try:
            body = self._request_body()
            path = urlparse(self.path).path
            for name in ("sandbox_result", "optimizer_result"):
                if body.get(name) is not None and not isinstance(body[name], dict):
                    raise ArchiveError(f"{name} 必须是 JSON 对象")
            if path in {"/api/generate", "/api/analyze", "/api/validate", "/api/orchestrate", "/api/optimizer", "/api/agent/session"}:
                run_dir = self._new_run_dir(body) if path == "/api/generate" else self._body_run_dir(body)
                if path == "/api/validate":
                    from .schemas import validate_run
                    value = validate_run(run_dir)
                elif path == "/api/generate":
                    from .virtual_data import VirtualExperimentConfig, generate_experiment
                    if Path(run_dir).exists():
                        self._json({"status": "pending", "reason": "生成器禁止覆盖已有实验目录"})
                        return
                    config = VirtualExperimentConfig(
                        run_id=str(body.get("run_id") or Path(run_dir).name),
                        track_id=str(body.get("track_id", "ellipse")),
                        scenario_id=str(body.get("scenario_id", "baseline")),
                        duration_s=float(body.get("duration", 12.0)),
                        sample_period_s=float(body.get("period", 0.1)),
                        seed=int(body.get("seed", 42)),
                    )
                    value = {"status": "generated", "run_dir": str(generate_experiment(run_dir, config))}
                else:
                    from .offline_pipeline import run_offline_pipeline
                    from .agent_runtime import run_agent_for_directory
                    from .agent_flow import review_optimizer
                    from .sandbox_review import review_sandbox
                    if path == "/api/analyze":
                        value = run_offline_pipeline(run_dir)
                        self._json(value)
                        return
                    if path in {"/api/orchestrate", "/api/agent/session"}:
                        value = run_agent_for_directory(
                            run_dir,
                            sandbox_result=body.get("sandbox_result"),
                            optimizer_result=body.get("optimizer_result"),
                        )
                        if isinstance(value, dict) and "next_experiment" not in value:
                            value["next_experiment"] = value.get("decision", {}).get("next_experiment")
                        self._json(value)
                        return
                    if path == "/api/optimizer":
                        from .offline_pipeline import load_pipeline_result
                        try:
                            pipeline = load_pipeline_result(run_dir)
                        except (ValueError, OSError, json.JSONDecodeError):
                            pipeline = run_offline_pipeline(run_dir)
                        request = pipeline.get("decision", {}).get("optimizer_request")
                        supplied = (
                            body.get("optimizer_result")
                            if isinstance(body.get("optimizer_result"), dict)
                            else pipeline.get("optimizer_result")
                        )
                        if supplied is None and isinstance(request, dict):
                            from .virtual_data.search import run_virtual_search
                            supplied = run_virtual_search(run_dir, request)
                        if isinstance(supplied, dict):
                            (Path(run_dir) / "optimizer-result.json").write_text(
                                json.dumps(supplied, ensure_ascii=False, indent=2) + "\n",
                                encoding="utf-8",
                            )
                        # Persist the complete audited session once candidates
                        # arrive, so the UI and CLI consume the same artifact.
                        from .offline_pipeline import run_offline_pipeline
                        persisted = run_offline_pipeline(
                            run_dir,
                            optimizer_result=supplied if isinstance(supplied, dict) else None,
                            persist=True,
                        )
                        value = {
                            "optimizer_result": persisted.get("optimizer_result", supplied),
                            "optimizer_review": persisted.get("decision", {}).get(
                                "optimizer_review",
                                review_optimizer(request, supplied),
                            ),
                            "agent_session": persisted.get("agent_session"),
                            "next_experiment": persisted.get("decision", {}).get("next_experiment"),
                            "result_status": persisted.get("result_status"),
                            "authority": persisted.get("authority"),
                        }
                    else:
                        from .report import build_report
                        report = build_report(run_dir)
                        value = report
                self._json(value)
                return
            if path == "/api/compare":
                root = body.get("root", self._default_root())
                run_ids = body.get("run_ids")
                if not isinstance(root, str) or not isinstance(run_ids, list) or not run_ids:
                    raise ArchiveError("compare 需要 root 和非空 run_ids")
                query_root = self._request_root({"root": [root]})
                from .offline_pipeline import run_offline_history
                directories = []
                for run_id in run_ids:
                    if not isinstance(run_id, str) or not run_id:
                        raise ArchiveError("run_ids 必须是非空字符串数组")
                    directories.append(resolve_run_path(query_root, run_id))
                self._json(run_offline_history(directories))
                return
            if path == "/api/sandbox/replay":
                run_dir = self._body_run_dir(body)
                limit = int(body.get("limit", 600))
                replay = build_replay(run_dir, limit=limit)
                from .sandbox_review import review_sandbox
                from .report import build_report
                review = review_sandbox(build_report(run_dir), body.get("sandbox_result"))
                self._json({"replay": replay, "sandbox_review": review})
                return
            if path == "/api/export-report":
                root = body.get("root")
                if root is None:
                    root = self._default_root()
                run_id = body.get("run_id")
                if run_id:
                    if not isinstance(root, str) or not isinstance(run_id, str) or not run_id:
                        raise ArchiveError("需要提供 experiments 根目录 root")
                    query_root = self._request_root({"root": [root]})
                    run_dir, _, _ = load_run(query_root, run_id)
                else:
                    run_dir = self._body_run_dir(body)
                from .report import save_report
                output = save_report(run_dir)
                self._json(
                    {
                        "ok": True,
                        "format": "json",
                        "path": str(output),
                        "run_id": Path(run_dir).name,
                    }
                )
                return
            self._json_error("找不到接口", 404)
        except (ArchiveError, FileNotFoundError, ValueError, TypeError, OSError, UnicodeError, json.JSONDecodeError) as exc:
            self._json_error(str(exc), 400 if not isinstance(exc, FileNotFoundError) else 404)

    def _file(self, path: Path, content_type: str) -> None:
        if not path.exists():
            self.send_error(404)
            return
        payload = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, value: object, *, download: bool = False) -> None:
        value = _offline(value)
        try:
            payload = json.dumps(
                value, ensure_ascii=False, allow_nan=False
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            self._json_error(f"响应无法编码为严格 JSON：{exc}", 500)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        if download:
            self.send_header("Content-Disposition", 'attachment; filename="analysis-report.json"')
        self.end_headers()
        self.wfile.write(payload)

    def _json_error(self, message: str, status: int) -> None:
        payload = json.dumps(_offline({"ok": False, "error": message}), ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> int:
    parser = argparse.ArgumentParser(description="启动 Mac 离线实验工作台")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--experiments-root",
        default=None,
        help="默认 experiments 根目录；也可由 API 的 root 参数提供",
    )
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.experiments_root = (
        resolve_root(args.experiments_root)
        if args.experiments_root
        else None
    )
    print(f"Smart Car Experiment Studio: http://127.0.0.1:{args.port}")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
