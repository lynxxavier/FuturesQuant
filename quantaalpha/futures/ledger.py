"""Metered, replayable requests for the two research roles. No credentials in the journal."""
import json
from uuid import uuid4

from quantaalpha.llm import supervisor, workbuddy
from .cache import fingerprint, market_hashes
from .prepare import _publish_manifest
from .results import read_manifest, run_directory


class ResearchPaused(ValueError):
    """The operator can resume a paused development run under a new ID."""


class ResearchStopped(ValueError):
    """A review deliberately ended research without publishing a candidate."""


def _identity(session, endpoint):
    cfg = session.config.resolved()
    for key in ("max_calls", "supervisor_max_calls", "supervisor_max_tokens", "worker_max_tokens"):
        cfg["agent"].pop(key)
    inputs = dict(session.manifest["inputs"])
    for name, (_, info) in zip(("fundamentals", "openings"), session.prepared):
        if info:
            inputs[name] = info
    return fingerprint([cfg, session.manifest["provenance"], market_hashes(inputs),
                        session.context, session.seed, endpoint.model, endpoint.base_url, endpoint.protocol])


def _restore(session, identity):
    run = session.manifest.get("resume_from")
    if not run:
        return None
    root = session.config.output_dir
    previous = read_manifest(root, run)
    directory = run_directory(root, run)
    path = directory / ".research-checkpoint.json"
    if (previous.get("status") != "paused" or previous.get("stage") != "futures_agent"
            or path.resolve().parent != directory):
        raise ValueError("只能续跑已暂停的半自动研究")
    data = json.loads(path.read_text(encoding="utf-8"))
    if previous.get("checkpoint_sha256") != fingerprint(data) or data.get("identity") != identity:
        raise ValueError("续跑校验失败。请保持模型、方向、源码、数据和非预算配置与原任务一致")
    return data


class ResearchLedger:
    def __init__(self, session):
        self.session = session
        self.endpoint = supervisor.resolve()
        settings = session.config.agent
        identity = _identity(session, self.endpoint)
        previous = _restore(session, identity)
        self.data = previous or {"identity": identity, "records": [], "responses": {}}
        self.records = self.data["records"]
        self.limits = {
            "supervisor": (settings.supervisor_max_calls, settings.supervisor_max_tokens),
            "worker": (settings.max_calls, settings.worker_max_tokens),
        }
        self.state = {"model": self.endpoint.model, "worker": settings.model,
                      "direction": settings.direction, "decisions": [], "usage": {}, "reused": 0,
                      "development_end": str(session.config.validation_end)}
        session.manifest["supervision"] = self.state
        self.position = 0
        for role, (calls, tokens) in self.limits.items():
            used = self.usage(role)
            if used["calls"] > calls or used["tokens"] > tokens:
                self.save("续跑累计额度不足")
                raise ResearchPaused("续跑预算低于历史已用额度，请调高上限")

    def usage(self, role):
        rows = [r for r in self.records if r["role"] == role]
        calls, tokens = self.limits[role]
        return dict(calls=len(rows), tokens=sum(r["tokens"] for r in rows),
                    estimated=sum(r["estimated"] for r in rows), max_calls=calls, max_tokens=tokens)

    def save(self, message):
        s = self.session
        self.state.update(requests=self.records, usage={k: self.usage(k) for k in self.limits}, candidates=len(s.trials),
                          evaluated=sum(t.get("status") == "evaluated" for t in s.trials))
        s.manifest["progress"].update(message=message, phase="supervision")
        path = s.root / ".research-checkpoint.json"
        tmp = s.root / f".checkpoint-{uuid4().hex}.tmp"
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        tmp.replace(path)
        s.manifest["checkpoint_sha256"] = fingerprint(self.data)
        _publish_manifest(s.root, s.manifest)

    def ask(self, role, step, system, prompt, validate):
        from quantaalpha.llm.client import robust_json_parse
        if self.session.chat.stop_event is not None and self.session.chat.stop_event.is_set():
            raise ResearchPaused("已暂停研究")
        slot = str(self.position)
        self.position += 1
        digest = fingerprint([role, step, system, prompt])
        cached = self.data["responses"].get(slot)
        if cached:
            if cached["sha256"] != digest:
                raise ValueError("历史请求与本次研究上下文不一致，已阻止重复扣费")
            self.state["reused"] += 1
            return cached["response"]

        # Reserve a conservative UTF-8 input estimate before dispatch. If usage is
        # absent or the transport fails, retain the full reservation for this call.
        budget = self.usage(role)
        estimate = len(system.encode()) + len(prompt.encode()) + 96
        # Reasoning models may spend the initial 2k output tokens before emitting the formula.
        cap = min(4096 if role == "supervisor" else 8192, budget["max_tokens"] - budget["tokens"] - estimate)
        label = "主 Agent" if role == "supervisor" else "WorkBuddy"
        if budget["calls"] >= budget["max_calls"] or cap < 512:
            raise ResearchPaused(f"{label} 预算不足，请调高调用或 Token 上限后续跑")
        record = dict(role=role, step=step, tokens=estimate + cap, estimated=True, status="pending")
        self.records.append(record)
        agent = role == "supervisor" and self.endpoint.protocol == supervisor.AGENT
        if agent:
            label = "主 Agent（Antigravity）"
        self.save(f"等待{label}回复 · {step}" if agent else f"{label} · {step}")
        usage = {}

        def check(text):
            parsed = robust_json_parse(text)
            if not isinstance(parsed, dict):
                raise ValueError
            validate(parsed)
            return json.dumps(parsed, ensure_ascii=False, allow_nan=False)

        try:
            if agent:
                from quantaalpha.llm import agent_inbox
                event = self.session.chat.stop_event
                result = agent_inbox.complete(
                    system, prompt, request_id=digest[:16], step=step,
                    run_id=self.session.manifest.get("run_id"), check=check,
                    stopped=lambda: event is not None and event.is_set())
                # No metered usage: count a rough size so budgets still bound the conversation.
                usage["total_tokens"] = max(1, (len(system.encode()) + len(prompt.encode()) + len(result.encode())) // 4)
            elif role == "supervisor":
                result = supervisor.complete(self.endpoint, system, prompt, usage=usage, max_tokens=cap)
            else:
                result = workbuddy.complete(self.session.config.agent.model, system, prompt, usage=usage, max_tokens=cap)
            try:
                normalized = check(result)
            except (TypeError, ValueError, KeyError, IndexError, AttributeError):
                raise ResearchPaused(f"{label} 的{step}未通过结构与候选校验，请检查模型输出后续跑") from None
            self.data["responses"][slot] = {"response": normalized, "sha256": digest}
            record["status"] = "ok"
        except ResearchPaused:
            record["status"] = "invalid"
            raise
        except ValueError as exc:
            record["status"] = "error"
            if agent:
                # Nothing was consumed while waiting; keep the call budget for the resumed run.
                self.records.remove(record)
            raise ResearchPaused(f"{label} · {exc}") from None
        finally:
            tokens = usage.get("total_tokens")
            if type(tokens) is int and tokens > 0:
                record.update(tokens=tokens, estimated=False)
            self.save(f"{label} · {step}")
        if self.usage(role)["tokens"] > budget["max_tokens"]:
            raise ResearchPaused(f"{label} 已达到 Token 预算，请调高上限后续跑")
        return normalized
