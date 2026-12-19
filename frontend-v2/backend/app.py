"""Local API for FuturesQuant research, result archives and GM replay."""

import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Literal, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent.parent
# Ensure import quantaalpha and sibling backend modules are available regardless of cwd.
for _entry in (str(PROJECT_ROOT), str(BACKEND_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

app = FastAPI(title="FuturesQuant API", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000", "http://127.0.0.1:3000",
        "http://localhost:3001", "http://127.0.0.1:3001",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)



class FuturesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResearchBudget(FuturesRequest):
    supervisor_max_calls: int = Field(ge=1)
    supervisor_max_tokens: int = Field(ge=1)
    max_calls: int = Field(ge=1)
    worker_max_tokens: int = Field(ge=1)


class ResearchWindow(FuturesRequest):
    horizon: Optional[Literal[1, 5, 10, 20]] = None
    start_date: str
    train_end: str
    validation_end: str
    test_end: str


class FuturesStartRequest(FuturesRequest):
    researchWindow: Optional[ResearchWindow] = None
    profileSha256: Optional[str] = None
    agentMode: Optional[Literal["single", "semi_auto"]] = None
    resumeFrom: Optional[str] = Field(None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    agentBudget: Optional[ResearchBudget] = None
    configPath: str = "configs/futures.formal.yaml"
    mode: Literal["prepare", "research", "simulation", "agent", "gm", "sync", "fundamentals", "akshare_fundamentals"]
    winnerRun: Optional[str] = Field(None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    direction: Optional[str] = Field(None, max_length=1500)
    sectors: Optional[list[str]] = None
    start: Optional[str] = None
    end: Optional[str] = None


class ApiResponse(BaseModel):
    success: bool
    data: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    message: Optional[str] = None


# ========================== In-Memory State ==========================

tasks: Dict[str, Dict[str, Any]] = {}
futures_processes: Dict[str, asyncio.subprocess.Process] = {}


def _now() -> str:
    return datetime.now().isoformat()


@app.get("/")
async def root():
    return {"message": "FuturesQuant API", "version": "2.0.0"}


@app.get("/api/health")
async def health_check():
    return {"status": "healthy", "timestamp": _now()}


def _futures_profile(config_path: str):
    from quantaalpha.futures.config import load_futures_config

    path = (PROJECT_ROOT / Path(config_path).expanduser()).resolve()
    try:
        return load_futures_config(path)
    except (ValueError, OSError) as err:
        raise HTTPException(status_code=422, detail=str(err)) from err


async def _run_futures_task(task_id: str, config_path: str, task_kind: str):
    task = tasks[task_id]
    if task["status"] == "cancelled":
        return
    stage = task["stage"]
    try:
        command = [
            sys.executable, "-u", "-m", "quantaalpha.futures", "--config", config_path,
            "--task-kind", task_kind, "--run-id", task_id,
        ]
        flag = {"futures_research": "--research", "futures_simulation": "--simulate", "futures_agent": "--agent",
                "futures_gm": "--gm-backtest", "futures_sync": "--gm-sync",
                "futures_fundamentals": "--gm-fundamentals",
                "futures_akshare_fundamentals": "--akshare-fundamentals"}.get(stage)
        if task["config"].get("researchWindow"):
            from quantaalpha.futures.windows import BOUNDARIES
            window = task["config"]["researchWindow"]
            command.extend(["--research-window", *(window[k] for k in BOUNDARIES)])
            if "horizon" in window:
                command.extend(["--horizon", str(window["horizon"])])
        if stage == "futures_sync":
            command.extend(["--start", task["config"]["start"], "--end", task["config"]["end"]])
        if stage == "futures_gm" and task["config"].get("winnerRun"):
            command.extend(["--winner-run", task["config"]["winnerRun"]])
        if stage == "futures_agent":
            for name, option in (("agentMode", "--agent-mode"), ("resumeFrom", "--resume-from")):
                if task["config"].get(name):
                    command.extend([option, task["config"][name]])
            if task["config"].get("agentBudget"):
                command.extend(["--agent-budget", json.dumps(task["config"]["agentBudget"])])
        if stage == "futures_agent" and task["config"].get("direction"):
            command.append("--direction=" + task["config"]["direction"])
        if task["config"].get("sectors"):
            command.extend(["--sectors", ",".join(task["config"]["sectors"])])
        if flag:
            command.append(flag)
        if task["config"].get("configSha256"):
            command.extend(["--expected-config-sha256", task["config"]["configSha256"]])
        if stage in ("futures_sync", "futures_gm", "futures_fundamentals"):
            import gm_terminal

            def _update_gm(msg: str):
                task["progress"].update(phase="gm_terminal", progress=10, message=msg, timestamp=_now())
                task["updatedAt"] = _now()

            gm_state = await gm_terminal.ensure_gm_ready(
                PROJECT_ROOT,
                on_status=_update_gm,
                is_cancelled=lambda: task["status"] == "cancelled",
            )
            if gm_state.get("cancelled") or task["status"] == "cancelled":
                return
            stage_msg = {
                "futures_sync": "掘金终端已就绪，正在同步掘金日线…",
                "futures_fundamentals": "掘金终端已就绪，正在拉取交易所仓单与会员持仓排名…",
                "futures_gm": "掘金终端已就绪，正在执行掘金回测…",
            }[stage]
            task["progress"].update(
                phase="sync" if stage in ("futures_sync", "futures_fundamentals") else "gm",
                progress=20,
                message=stage_msg,
                timestamp=_now(),
            )
            task["updatedAt"] = _now()
        elif stage == "futures_akshare_fundamentals":
            task["progress"].update(
                phase="sync",
                progress=15,
                message="正在拉取并清洗 AkShare 99期货全历史库存与生意社现货基差（首次全量约需 1-3 分钟，后续秒级增量）…",
                timestamp=_now(),
            )
            task["updatedAt"] = _now()
        proc = await asyncio.create_subprocess_exec(
            *command,
            cwd=PROJECT_ROOT, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        task["pid"] = proc.pid
        futures_processes[task_id] = proc
        if task["status"] == "cancelled" and proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
        stdout, stderr = await proc.communicate()
        if task["status"] == "cancelled":
            return
        err_text = stderr.decode("utf-8", errors="replace").strip()
        out_text = stdout.decode("utf-8", errors="replace").strip()
        if proc.returncode != 0 or not out_text:
            if "无法连接到终端服务" in err_text or ("GmError" in err_text and "1001" in err_text):
                raise RuntimeError("无法连接到本机掘金终端服务（GmError 1001），请先启动并登录掘金量化终端后重试")
            last_line = next((line.strip() for line in reversed(err_text.splitlines()) if line.strip()), "")
            raise RuntimeError(last_line or err_text or f"Exit code {proc.returncode}")
        try:
            result = json.loads(out_text)
        except json.JSONDecodeError:
            last_json = next((line for line in reversed(out_text.splitlines()) if line.strip().startswith("{")), "")
            if not last_json:
                last_line = next((line.strip() for line in reversed(err_text.splitlines()) if line.strip()), "")
                raise RuntimeError(last_line or f"子进程未返回有效结果：{out_text[:200]}") from None
            result = json.loads(last_json)
        if stage == "futures_sync" and result.get("config"):
            result.update(run_id=task_id, stage=stage)
        if result.get("run_id") != task_id or result.get("stage") != task["stage"]:
            raise ValueError("Unexpected futures task result")
        task["result"] = result
        task["status"] = "completed"
        message = {
            "futures_research": "期货研究与订单计划完成",
            "futures_simulation": "期货撮合与逐日结算完成",
            "futures_agent": "因子 Agent 开发验证完成",
            "futures_sync": "掘金日线同步完成，已生成新配置",
            "futures_fundamentals": (
                f"掘金仓单同步完成：新增 {result.get('rows', 0)} 条（总计 {result.get('total_rows', result.get('rows', 0))} 条，{result.get('products', 0)} 品种）"
                if result.get("rows", 0) > 0
                else "掘金基本面同步完成，但接口未返回仓单数据"
            ),
            "futures_akshare_fundamentals": (
                f"AkShare 基本面同步完成：合入 {result.get('added_rows', 0)} 条（总计 {result.get('rows', 0)} 条，覆盖 {result.get('products', 0)} 品种，字段 {len(result.get('fields') or [])} 个）"
                if result.get("added_rows", 0) > 0
                else "AkShare 基本面同步完成，未获取到有效记录"
            ),
            "futures_gm": ("掘金回测完成，成交核价通过" if result.get("summary", {}).get("execution_verified")
                           else "掘金回测完成，请核对成交与拒单记录"),
        }.get(stage, "期货数据与合约映射准备完成")
        if result.get("supervision"):
            task["supervision"] = result["supervision"]
        if stage == "futures_agent" and result.get("status") in ("paused", "stopped"):
            task["status"] = result["status"]
            task["progress"].update(result["progress"])
        else:
            task["progress"].update(phase="completed", progress=100, message=message)
    except Exception as err:
        if task["status"] == "cancelled":
            return
        task["status"] = "failed"
        task["progress"].update(phase="failed", message=str(err))
    finally:
        task["pid"] = None
        futures_processes.pop(task_id, None)
    task["updatedAt"] = _now()
    task["progress"]["timestamp"] = task["updatedAt"]


@app.put("/api/v1/futures/supervisor", response_model=ApiResponse)
async def set_supervisor(request: Request):
    from quantaalpha.llm.supervisor import save_local

    if (not request.client or request.client.host not in ("127.0.0.1", "::1")
            or request.headers.get("origin") not in ("http://127.0.0.1:3000", "http://localhost:3000")
            or request.headers.get("content-type", "").split(";")[0] != "application/json"):
        raise HTTPException(403, "请从本机 FuturesQuant 研究台配置主模型")
    # Parse privately to avoid echoing submitted credentials in validation responses.
    try:
        body = await request.json()
        values = [body.get(k, "") for k in ("baseUrl", "model", "key", "protocol")]
        if not all(isinstance(v, str) for v in values):
            raise ValueError
    except (AttributeError, ValueError):
        raise HTTPException(422, "请检查主模型设置") from None
    try:
        return ApiResponse(success=True, data=save_local(*values))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.put("/api/v1/futures/supervisor/agent-model", response_model=ApiResponse)
async def set_supervisor_agent_model(request: Request):
    from quantaalpha.llm.supervisor import save_agent_model

    if (not request.client or request.client.host not in ("127.0.0.1", "::1")
            or request.headers.get("origin") not in ("http://127.0.0.1:3000", "http://localhost:3000")
            or request.headers.get("content-type", "").split(";")[0] != "application/json"):
        raise HTTPException(403, "请从本机 FuturesQuant 研究台配置强模型")
    try:
        body = await request.json()
        model = str(body.get("model") or "").strip()
        if not model:
            raise ValueError("请选择或输入强模型名称")
    except (AttributeError, ValueError) as exc:
        raise HTTPException(422, str(exc) or "请检查强模型名称") from None
    try:
        return ApiResponse(success=True, data=save_agent_model(model))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.get("/api/v1/futures/worker/models", response_model=ApiResponse)
def get_worker_models(configPath: str = "configs/futures.formal.yaml"):
    from quantaalpha.llm.workbuddy import get_proxy_key_state, list_available_models, normalize_model_id

    config = _futures_profile(configPath)
    current = (config.agent.model or "").strip()
    models = list_available_models()
    proxy_key = get_proxy_key_state()
    allowed = proxy_key.get("allowed_models") or []
    try:
        norm_current = normalize_model_id(current) if current else ""
    except ValueError:
        norm_current = current
    in_sync = bool(
        proxy_key.get("connected")
        and norm_current
        and (not allowed or norm_current in allowed)
    )
    return ApiResponse(success=True, data={
        "provider": config.agent.provider,
        "currentModel": norm_current or current,
        "models": models,
        "proxyKey": proxy_key,
        "inSync": in_sync,
    })


@app.put("/api/v1/futures/worker/model", response_model=ApiResponse)
async def set_worker_model(request: Request):
    import yaml
    from quantaalpha.futures.config import load_futures_config, read_config
    from quantaalpha.llm.workbuddy import get_proxy_key_state, normalize_model_id, sync_worker_model_to_proxy

    if (not request.client or request.client.host not in ("127.0.0.1", "::1")
            or request.headers.get("origin") not in ("http://127.0.0.1:3000", "http://localhost:3000")
            or request.headers.get("content-type", "").split(";")[0] != "application/json"):
        raise HTTPException(403, "请从本机 FuturesQuant 研究台配置弱模型")
    try:
        body = await request.json()
        config_path = str(body.get("configPath") or "configs/futures.formal.yaml").strip()
        raw_model = str(body.get("model") or "").strip()
        sync_proxy = bool(body.get("syncProxy", True))
        if not raw_model:
            raise ValueError("请选择弱模型")
        model = normalize_model_id(raw_model)
    except (AttributeError, ValueError) as exc:
        raise HTTPException(422, str(exc) or "请检查弱模型设置") from None

    cfg_path = (PROJECT_ROOT / Path(config_path).expanduser()).resolve()
    try:
        raw = read_config(cfg_path)
        raw.setdefault("agent", {})["model"] = model
        # Validate before writing back
        updated_cfg = load_futures_config(cfg_path, document=raw)
        cfg_path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
    except (ValueError, OSError) as exc:
        raise HTTPException(422, f"保存配置文件失败：{exc}") from None

    proxy_synced = False
    proxy_warning = ""
    if sync_proxy:
        try:
            proxy_key = sync_worker_model_to_proxy(model)
            proxy_synced = True
        except ValueError as exc:
            proxy_key = get_proxy_key_state()
            proxy_warning = str(exc)
    else:
        proxy_key = get_proxy_key_state()

    return ApiResponse(success=True, data={
        "model": model,
        "configSha256": updated_cfg.digest(),
        "proxySynced": proxy_synced,
        "proxyWarning": proxy_warning or None,
        "proxyKey": proxy_key,
    })


@app.get("/api/v1/futures/profile", response_model=ApiResponse)
def get_futures_profile(configPath: str = "configs/futures.formal.yaml"):
    from quantaalpha.llm.supervisor import public_settings
    from quantaalpha.futures.windows import trading_days
    from quantaalpha.futures.formal import legacy_ranges

    config = _futures_profile(configPath)
    inputs = {**config.tables, "openings": config.openings}
    if config.execution.allow_cash_delivery:
        inputs["cash_settlements"] = config.cash_settlements
    days, calendar_error = [], None
    try:
        days = trading_days(config)
    except ValueError as err:
        calendar_error = str(err)
    return ApiResponse(success=True, data={
        "config": config.resolved(), "configSha256": config.digest(),
        "pilotRanges": sorted(set(legacy_ranges(config))) if config.formal else [],
        "tradingDays": days, "calendarError": calendar_error,
        "supervisor": public_settings(),
        "inputs": {label: path.is_file() if path else False for label, path in inputs.items()},
    })


@app.post("/api/v1/futures/start", response_model=ApiResponse)
async def start_futures(req: FuturesStartRequest):
    return _dispatch(req, "mining" if req.mode == "agent" else "backtest")


def _with_window(config, window, *, mining=False, supervised=False, gm=False):
    from quantaalpha.futures.windows import apply_window
    try:
        return apply_window(config, window, mining=mining, supervised=supervised, gm=gm)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _dispatch(req: FuturesStartRequest, kind: Literal["mining", "backtest"]):
    path = str((PROJECT_ROOT / Path(req.configPath).expanduser()).resolve())
    config = _futures_profile(path)
    if req.profileSha256 and req.profileSha256 != config.digest():
        raise HTTPException(409, "配置已发生变化，请重新加载后再选择区间")
    window = req.researchWindow.model_dump(exclude_none=True) if req.researchWindow else None
    if config.formal and req.mode not in ("sync", "fundamentals", "akshare_fundamentals"):
        from quantaalpha.futures.windows import window_dates
        window = window or window_dates(config)
        window.setdefault("horizon", config.label_horizon_days)
        if req.mode != "gm":
            kind = "mining"
    if window:
        if req.mode in ("sync", "fundamentals", "akshare_fundamentals") or (req.mode == "prepare" and not config.formal):
            raise HTTPException(422, "仅挖掘、诊断和回测可设置研究区间")
        supervised = req.mode == "agent" and (req.agentMode or config.agent.mode) == "semi_auto"
        config = _with_window(config, window, mining=req.mode == "agent", supervised=supervised, gm=req.mode == "gm")
        if prior := req.winnerRun or req.resumeFrom:
            from quantaalpha.futures.results import read_manifest
            try:
                old = read_manifest(config.output_dir, prior)
            except (FileNotFoundError, ValueError) as exc:
                raise HTTPException(422, "找不到对应的开发任务") from exc
            if old.get("research_window") != window:
                raise HTTPException(422, "所选日期与开发任务不匹配，请恢复原区间或重新挖掘")
    if config.formal and req.mode not in ("fundamentals", "akshare_fundamentals"):
        from quantaalpha.futures.formal import guard
        try:
            guard(config, req.mode, winner=req.winnerRun, agent_mode=req.agentMode)
            if req.mode == "gm":
                from quantaalpha.futures.gm_backtest import freeze_winner
                freeze_winner(config, req.winnerRun)
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(422, str(exc)) from None
    if req.mode != "agent" and (req.agentMode or req.resumeFrom or req.agentBudget):
        raise HTTPException(422, "仅挖掘任务支持 Agent 参数")
    if req.mode == "agent":
        from dataclasses import replace
        from quantaalpha.futures.config import validate_mining_mode
        from quantaalpha.llm.supervisor import resolve

        selected = req.agentMode or config.agent.mode
        try:
            validate_mining_mode(replace(config.agent, mode=selected))
            if selected == "semi_auto":
                resolve()
            elif req.resumeFrom or req.agentBudget:
                raise ValueError("续跑和双模型预算仅用于半自动模式")
        except ValueError as err:
            raise HTTPException(422, str(err)) from None
    if req.mode == "sync":
        from datetime import date
        try:
            if date.fromisoformat(req.start or "") >= date.fromisoformat(req.end or ""):
                raise ValueError
        except ValueError:
            raise HTTPException(status_code=422, detail="请填写有效的起止日期")
    if req.mode == "simulation" and config.data_version.startswith("gm-daily-"):
        raise HTTPException(status_code=422, detail="掘金日线配置请选择掘金回测")
    if req.mode not in ("prepare", "sync", "fundamentals", "akshare_fundamentals") and not all((config.train_end, config.validation_end, config.test_end)):
        raise HTTPException(status_code=422, detail="请在期货配置中设置训练、验证和测试的截止日")
    resolved_sectors: list[str] = []
    if req.sectors:
        from quantaalpha.futures.formal import resolve_sector_selection
        try:
            resolved_sectors = list(resolve_sector_selection(req.sectors))
        except ValueError as err:
            raise HTTPException(422, str(err)) from None
    task_id = uuid.uuid4().hex
    stage = "futures_preparation" if req.mode == "prepare" else f"futures_{req.mode}"
    task = {
        "taskId": task_id, "status": "running", "stage": stage, "type": "futures",
        "config": {
            "configPath": path, "configSha256": config.digest(), "outputDir": str(config.output_dir),
            "dataVersion": config.data_version, "rulesVersion": config.rules_version, "mode": req.mode,
            "researchWindow": window,
            "winnerRun": req.winnerRun, "direction": req.direction, "sectors": resolved_sectors or None,
            "start": req.start, "end": req.end,
            "agentMode": req.agentMode or config.agent.mode, "resumeFrom": req.resumeFrom,
            "agentBudget": req.agentBudget.model_dump() if req.agentBudget else None,
            "agentPlan": {
                "rounds": config.agent.rounds, "directions": config.agent.directions,
                "candidates_per_round": config.agent.candidates_per_round,
                "review_after_round": config.agent.review_after_round,
            },
        },
        "result": None, "pid": None, "taskKind": kind, "metrics": {},
        "progress": {"phase": "preparing", "progress": 0, "message": "正在读取期货配置与数据", "timestamp": _now()},
        "createdAt": _now(), "updatedAt": _now(),
    }
    tasks[task_id] = task
    asyncio.create_task(_run_futures_task(task_id, path, kind))
    return ApiResponse(success=True, data={"taskId": task_id, "task": task})


@app.get("/api/v1/mining/tasks/list", include_in_schema=False)
@app.get("/api/v1/futures/tasks", response_model=ApiResponse)
async def list_tasks():
    return ApiResponse(success=True, data={"tasks": list(reversed(tasks.values()))})


@app.get("/api/v1/mining/{task_id}", include_in_schema=False)
@app.get("/api/v1/backtest/{task_id}", include_in_schema=False)
@app.get("/api/v1/futures/tasks/{task_id}", response_model=ApiResponse)
def futures_task_status(task_id: str):
    import mining_progress
    from quantaalpha.futures.results import read_manifest

    task = tasks.get(task_id)
    if task is None or not task.get("stage", "").startswith("futures_"):
        raise HTTPException(status_code=404, detail="Unknown futures task")
    root = task["config"].get("outputDir")
    if root and task["status"] == "running":
        try:
            archived = read_manifest(Path(root), task_id)
        except FileNotFoundError:
            pass
        else:
            if archived["status"] == "running":
                task["progress"].update(archived.get("progress", {}), timestamp=_now())
                if archived.get("supervision"):
                    task["supervision"] = archived["supervision"]
    live = mining_progress.build_live_progress(
        Path(root) if root else None, task, project_root=PROJECT_ROOT,
        agent_config=task["config"].get("agentPlan"),
    )
    payload = {**task, "progress": {**task["progress"], "progress": live["percent"]}, "liveProgress": live}
    return ApiResponse(success=True, data={"task": payload})


@app.delete("/api/v1/mining/{task_id}", include_in_schema=False)
@app.delete("/api/v1/backtest/{task_id}", include_in_schema=False)
@app.delete("/api/v1/futures/tasks/{task_id}", response_model=ApiResponse)
async def cancel_futures_task(task_id: str):
    from quantaalpha.futures.prepare import _publish_manifest
    from quantaalpha.futures.results import read_manifest, run_directory

    task = tasks.get(task_id)
    if task is None or task.get("type") != "futures":
        raise HTTPException(status_code=404, detail="Unknown futures task")
    if task["status"] != "running":
        raise HTTPException(status_code=409, detail="The futures task has already ended")
    task["status"] = "cancelled"
    task["progress"].update(phase="cancelled", message="期货任务已取消", timestamp=_now())
    task["updatedAt"] = _now()
    proc = futures_processes.get(task_id)
    if proc and proc.returncode is None:
        try:
            proc.terminate()
        except ProcessLookupError:
            pass
        await proc.wait()
    if task["stage"] == "futures_sync":
        return ApiResponse(success=True, data={"task": task})
    root = Path(task["config"]["outputDir"])
    directory = run_directory(root, task_id)
    try:
        existing = read_manifest(root, task_id)
    except FileNotFoundError:
        existing = {
            "run_id": task_id, "run_dir": str(directory), "asset_class": "futures", "stage": task["stage"],
            "task_kind": task["taskKind"],
            "started_at": task["createdAt"], "data_version": task["config"]["dataVersion"],
            "rules_version": task["config"]["rulesVersion"], "config_sha256": task["config"]["configSha256"],
        }
    if existing.get("status") in ("completed", "failed", "paused", "stopped"):
        task["status"] = existing["status"]
        task["result"] = existing if existing["status"] == "completed" else None
        task["progress"].update(existing.get("progress", {}), timestamp=_now())
        raise HTTPException(status_code=409, detail="The futures task has already ended")
    directory.mkdir(parents=True, exist_ok=True)
    _publish_manifest(directory, {**existing, "status": "cancelled", "finished_at": datetime.now(timezone.utc).isoformat(),
                                  "progress": task["progress"]})
    return ApiResponse(success=True, data={"task": task})


@app.get("/api/v1/futures/runs", response_model=ApiResponse)
def get_futures_runs(configPath: str = "configs/futures.formal.yaml", window: Optional[str] = None):
    from quantaalpha.futures.results import list_runs

    config = _futures_profile(configPath)
    if window is not None:
        from quantaalpha.futures.windows import BOUNDARIES
        parts = window.split(",")
        if config.formal and len(parts) == len(BOUNDARIES):
            values = dict(zip(BOUNDARIES, parts))
            values["horizon"] = config.label_horizon_days
        else:
            fields = (*BOUNDARIES, "horizon") if config.formal else BOUNDARIES
            if len(parts) != len(fields):
                raise HTTPException(422, "日期划分与研究配置不匹配")
            values = dict(zip(fields, parts))
            if config.formal and values["horizon"] in ("1", "5", "10", "20"):
                values["horizon"] = int(values["horizon"])
        config = _with_window(config, values)
    return ApiResponse(success=True, data={"runs": list_runs(config.output_dir, config=config)})


@app.get("/api/v1/futures/runs/{run_id}", response_model=ApiResponse)
def get_futures_run(run_id: str, configPath: str = "configs/futures.formal.yaml"):
    import mining_progress
    from quantaalpha.futures.results import run_preview

    root = _futures_profile(configPath).output_dir
    try:
        result = run_preview(root, run_id)
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    manifest = result.get("manifest") or {}
    if manifest.get("stage") == "futures_agent":
        cfg_file = root / run_id / "config.json"
        agent_cfg = None
        if cfg_file.is_file():
            try:
                agent_cfg = json.loads(cfg_file.read_text(encoding="utf-8")).get("agent")
            except (OSError, ValueError):
                pass
        synth = {
            "taskId": run_id, "status": manifest.get("status") or "completed",
            "stage": manifest.get("stage"), "progress": manifest.get("progress") or {},
            "supervision": manifest.get("supervision"), "createdAt": manifest.get("started_at"),
            "config": {"agentMode": (agent_cfg or {}).get("mode")},
        }
        result["liveProgress"] = mining_progress.build_live_progress(
            root, synth, project_root=PROJECT_ROOT, agent_config=agent_cfg,
        )
    return ApiResponse(success=True, data=result)


@app.get("/api/v1/futures/runs/{run_id}/files/{kind}")
def download_futures_artifact(run_id: str, kind: str, configPath: str = "configs/futures.formal.yaml"):
    from quantaalpha.futures.results import artifact_path, read_manifest

    root = _futures_profile(configPath).output_dir
    try:
        path = artifact_path(root, run_id, read_manifest(root, run_id), kind)
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    return FileResponse(path, filename=path.name)


class FactorStatusRequest(FuturesRequest):
    configPath: str = "configs/futures.formal.yaml"
    status: Literal["active", "archived"]
    note: Optional[str] = Field(None, max_length=500)


class FactorComboRequest(FuturesRequest):
    configPath: str = "configs/futures.formal.yaml"
    canonicalIds: list[str] = Field(min_length=1, max_length=50)
    label: str = Field("", max_length=40)


class FactorGmSyncRequest(FuturesRequest):
    configPath: str = "configs/futures.formal.yaml"
    runId: str = Field(min_length=1, max_length=64)
    candidate: str | None = Field(default=None, max_length=32)
    factorName: str | None = Field(default=None, max_length=120)
    expression: str | None = Field(default=None, max_length=1024)


@app.get("/api/v1/futures/factors", response_model=ApiResponse)
def get_futures_factors(configPath: str = "configs/futures.formal.yaml", includeArchived: bool = True):
    import factor_library

    root = _futures_profile(configPath).output_dir
    return ApiResponse(success=True, data=factor_library.list_factors(root, include_archived=includeArchived))


@app.get("/api/v1/futures/tokens", response_model=ApiResponse)
def get_futures_tokens(configPath: str = "configs/futures.formal.yaml"):
    import token_stats

    root = _futures_profile(configPath).output_dir
    return ApiResponse(success=True, data=token_stats.collect_token_stats(root, active_tasks=tasks))


@app.patch("/api/v1/futures/factors/{canonical_id}", response_model=ApiResponse)
def update_futures_factor(canonical_id: str, req: FactorStatusRequest):
    import factor_library

    root = _futures_profile(req.configPath).output_dir
    try:
        updated = factor_library.set_factor_status(root, canonical_id, req.status, note=req.note)
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err)) from err
    return ApiResponse(success=True, data=updated)


@app.delete("/api/v1/futures/factors/{canonical_id}", response_model=ApiResponse)
def delete_futures_factor(canonical_id: str, configPath: str = "configs/futures.formal.yaml"):
    import factor_library

    root = _futures_profile(configPath).output_dir
    try:
        removed = factor_library.delete_factor(root, canonical_id)
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    return ApiResponse(success=True, data=removed)


@app.post("/api/v1/futures/factors/combo", response_model=ApiResponse)
def create_futures_factor_combo(req: FactorComboRequest):
    import factor_library

    base_path = (PROJECT_ROOT / Path(req.configPath).expanduser()).resolve()
    config = _futures_profile(str(base_path))
    try:
        result = factor_library.create_combo_config(base_path, config.output_dir, req.canonicalIds, label=req.label)
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err)) from err
    return ApiResponse(success=True, data=result)


@app.post("/api/v1/futures/factors/gm-validation-sync", response_model=ApiResponse)
async def sync_factor_gm_validation(req: FactorGmSyncRequest):
    import gm_terminal
    from quantaalpha.futures.gm_backtest import sync_run_validation_to_gm

    base_path = (PROJECT_ROOT / Path(req.configPath).expanduser()).resolve()
    config = _futures_profile(str(base_path))
    try:
        gm_state = await gm_terminal.ensure_gm_ready(PROJECT_ROOT, wait_seconds=120.0)
        if not gm_state.get("ready"):
            raise HTTPException(status_code=503, detail="掘金量化终端未就绪，请先登录掘金客户端")
        summary = await asyncio.to_thread(
            sync_run_validation_to_gm,
            config,
            req.runId,
            candidate=req.candidate,
            factor_name=req.factorName,
            expression=req.expression,
        )
    except HTTPException:
        raise
    except RuntimeError as err:
        raise HTTPException(status_code=503, detail=str(err)) from err
    except (ValueError, FileNotFoundError) as err:
        raise HTTPException(status_code=422, detail=str(err)) from err
    return ApiResponse(success=True, data=summary)


@app.get("/api/v1/futures/data/inventory", response_model=ApiResponse)
def get_futures_data_inventory(configPath: str = "configs/futures.formal.yaml"):
    import data_inspector

    config = _futures_profile(configPath)
    return ApiResponse(success=True, data=data_inspector.build_data_inventory(config))


@app.get("/api/v1/futures/data/preview", response_model=ApiResponse)
def get_futures_data_preview(
    configPath: str = "configs/futures.formal.yaml",
    table: str = "bars",
    limit: int = 30,
    offset: int = 0,
    search: str = "",
):
    import data_inspector

    config = _futures_profile(configPath)
    try:
        data = data_inspector.preview_table_rows(config, table, limit=limit, offset=offset, search=search)
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err)) from err
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    return ApiResponse(success=True, data=data)


class ExternalFundamentalsImportRequest(FuturesRequest):
    configPath: str = "configs/futures.formal.yaml"
    filePath: Optional[str] = Field(default=None, max_length=500)
    filename: Optional[str] = Field(default=None, max_length=120)
    contentBase64: Optional[str] = None
    sourceName: Optional[str] = Field(default=None, max_length=80)
    minDateCoverage: float = Field(default=0.20, ge=0.0, le=1.0)
    ffillMaxDays: int = Field(default=10, ge=0, le=60)


@app.get("/api/v1/futures/fundamentals/providers", response_model=ApiResponse)
def get_fundamental_providers(configPath: str = "configs/futures.formal.yaml"):
    from quantaalpha.futures.external_fundamentals import list_fundamental_providers

    config = _futures_profile(configPath)
    snap_dir = config.tables["bars"].parent
    ext_dir = snap_dir / "external_fundamentals"
    ext_files = sorted(
        p.name for p in ext_dir.iterdir()
        if p.is_file() and p.suffix.lower() in (".csv", ".parquet", ".xlsx", ".xls")
    ) if ext_dir.is_dir() else []
    return ApiResponse(success=True, data={
        "providers": list_fundamental_providers(),
        "externalDir": str(ext_dir),
        "externalFiles": ext_files,
    })


@app.get("/api/v1/futures/fundamentals/template", response_model=ApiResponse)
def get_fundamental_template():
    from quantaalpha.futures.external_fundamentals import generate_external_template_csv

    return ApiResponse(success=True, data={
        "filename": "external_fundamentals_template.csv",
        "csv": generate_external_template_csv(),
    })


@app.post("/api/v1/futures/fundamentals/import", response_model=ApiResponse)
async def import_external_fundamentals_endpoint(req: ExternalFundamentalsImportRequest):
    import base64
    from quantaalpha.futures.external_fundamentals import import_external_fundamentals

    config = _futures_profile(req.configPath)
    snap_dir = config.tables["bars"].parent
    ext_dir = snap_dir / "external_fundamentals"
    ext_dir.mkdir(parents=True, exist_ok=True)

    target_path: Path
    if req.contentBase64 and req.filename:
        safe_name = Path(req.filename).name
        if Path(safe_name).suffix.lower() not in (".csv", ".parquet", ".xlsx", ".xls"):
            raise HTTPException(status_code=422, detail="仅支持导入 .csv / .parquet / .xlsx 文件")
        raw_bytes = base64.b64decode(req.contentBase64)
        if len(raw_bytes) > 50 * 1024 * 1024:
            raise HTTPException(status_code=422, detail="单个外部基本面文件不能超过 50MB")
        target_path = ext_dir / safe_name
        target_path.write_bytes(raw_bytes)
    elif req.filePath:
        target_path = Path(req.filePath).expanduser().resolve()
    else:
        target_path = ext_dir

    try:
        res = await asyncio.to_thread(
            import_external_fundamentals,
            snap_dir,
            target_path,
            source_name=req.sourceName,
            min_date_coverage=req.minDateCoverage,
            ffill_max_days=req.ffillMaxDays,
        )
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err)) from err
    return ApiResponse(success=True, data=res)


# Older clients can still prepare a futures profile via the original task URLs.
class PreparationRequest(FuturesRequest):
    futuresConfigPath: str = Field(min_length=1)
    futuresResearch: bool = False

    def as_task(self):
        return FuturesStartRequest(configPath=self.futuresConfigPath,
                                   mode="research" if self.futuresResearch else "prepare")


class BacktestPreparation(PreparationRequest):
    futuresConfigPath: str = Field(min_length=1, validation_alias=AliasChoices("configPath", "futuresConfigPath"))


@app.post("/api/v1/mining/start", include_in_schema=False)
async def prepare_mining(req: PreparationRequest):
    return _dispatch(req.as_task(), "mining")


@app.post("/api/v1/backtest/start", include_in_schema=False)
async def prepare_backtest(req: BacktestPreparation):
    return _dispatch(req.as_task(), "backtest")


if __name__ == "__main__":
    import uvicorn
    host = os.environ.get("BACKEND_HOST", "127.0.0.1")
    port = int(os.environ.get("BACKEND_PORT", "8000"))
    uvicorn.run(app, host=host, port=port, log_level="info")
