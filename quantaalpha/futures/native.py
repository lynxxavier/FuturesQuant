"""Futures components for the QuantaAlpha five-step research loop."""
import json
from dataclasses import replace
from itertools import islice
from types import SimpleNamespace

import pandas as pd

from quantaalpha.core.proposal import Hypothesis, HypothesisFeedback
from quantaalpha.llm.client import robust_json_parse
from .agent import _fixed_proposals, _llm_proposals, _proposal, _publish_winner
from .cache import fingerprint
from .factors import build_factors
from .market_data import load_fundamentals, load_opening_prices
from .research import _write_json, write_research_results


class ResearchChat:
    def __init__(self, settings, stop_event):
        self.settings = settings
        self.stop_event = stop_event
        self.calls = 0
        self.supervision = None

    def build_messages_and_create_chat_completion(self, user_prompt, system_prompt, json_mode=True):
        if self.stop_event is not None and self.stop_event.is_set():
            raise ValueError("Mining stopped")
        if self.supervision:
            self.calls += 1
            return self.supervision.worker(system_prompt, user_prompt)
        if self.calls >= self.settings.max_calls:
            raise ValueError("agent.max_calls reached. No further requests were submitted.")
        self.calls += 1
        if self.settings.provider == "workbuddy":
            from quantaalpha.llm.workbuddy import complete
            return complete(self.settings.model, system_prompt, user_prompt)
        if self.settings.provider == "llm":
            from quantaalpha.llm.client import APIBackend
            return APIBackend(chat_only=True, chat_model=self.settings.model).build_messages_and_create_chat_completion(
                user_prompt, system_prompt, reasoning_flag=False, json_mode=True, chat_cache_prefix="futures_development")
        raise ValueError("The offline provider may not submit LLM requests")

    def ask(self, system, payload):
        text = self.build_messages_and_create_chat_completion(json.dumps(payload, ensure_ascii=False), system)
        response = robust_json_parse(text)
        if not isinstance(response, dict):
            raise ValueError("Expected a JSON object from the research model")
        return response


def _tasks(name, expressions):
    return [SimpleNamespace(factor_name=key, factor_expression=expr, factor_description=name)
            for key, expr in expressions.items()]


class DevelopmentSession:
    def __init__(self, root, data, universe, config, manifest, context, stop_event):
        self.root, self.data, self.universe = root, data, universe
        self.config, self.manifest, self.context = config, manifest, context
        self.prepared = (load_fundamentals(config), load_opening_prices(config, data))
        self.chat = ResearchChat(config.agent, stop_event)
        self.criterion = ("mean_daily_rank_ic" if config.portfolio.strategy == "cross_sectional"
                          else "mean_instrument_ic")
        self.trials = []
        self.seen = {}
        self.seed_rejections = {}
        self.seed = self.load_seeds(config.agent.seed_library)
        self.panel_fields = self._build_validation_fields()
        self.library_scores, self.prior_trial_count = self._load_prior_library_and_trials()
        self.supervision = None
        if config.agent.mode == "semi_auto":
            from .supervision import Supervision
            self.supervision = self.chat.supervision = Supervision(self)

    def _build_validation_fields(self):
        try:
            minimal_cfg = replace(
                self.config,
                factors=replace(self.config.factors, expressions={"_ret": "$return"}, min_valid_factors=1),
            )
            panel = build_factors(self.universe, minimal_cfg, fundamentals=self.prepared[0][0])
            sealed = panel.between(self.config.start_date, self.config.validation_end)
            self.context["fields"] = dict(sealed.field_units)
            from .formal import PRODUCT_TO_SECTOR, SECTOR_PROFILES
            instruments = sealed.samples["product_id"].dropna().unique().tolist() if "product_id" in sealed.samples else []
            by_sec: dict[str, int] = {}
            for pid in instruments:
                code = str(pid).split(".")[-1].upper()
                sec = PRODUCT_TO_SECTOR.get(code, "其他")
                by_sec[sec] = by_sec.get(sec, 0) + 1
            self.context["sector_universe"] = {
                "configured_sectors": list(self.config.sectors) if getattr(self.config, "sectors", ()) else ["全市场"],
                "active_products_by_sector": dict(sorted(by_sec.items(), key=lambda kv: (-kv[1], kv[0]))),
                "sector_profiles": {sec: SECTOR_PROFILES[sec] for sec in by_sec if sec in SECTOR_PROFILES},
            }
            return sealed.fields
        except Exception:
            if self.config.formal:
                raise
            return None

    def _load_prior_library_and_trials(self):
        """Load prior completed runs' validation scores (up to 6) and global trial count on this snapshot."""
        from .results import list_runs
        scores_map = {}
        prior_trials = 0
        try:
            all_runs = list_runs(self.config.output_dir)
        except OSError:
            if self.config.formal:
                raise
            return {}, 0

        for row in all_runs:
            if row.get("stage") != "futures_agent" or row.get("data_version") != self.config.data_version:
                continue
            rid = row.get("run_id")
            if not rid or rid == self.manifest.get("run_id"):
                continue
            if row.get("status") in ("completed", "stopped"):
                cands = int((row.get("summary") or {}).get("agent_candidates") or 0)
                prior_trials += max(0, cands)
            if row.get("status") != "completed" or len(scores_map) >= 6:
                continue
            pred_file = self.config.output_dir / rid / "predictions.parquet"
            if not pred_file.is_file():
                continue
            try:
                pred = pd.read_parquet(pred_file, columns=["trade_date", "instrument", "score", "phase"])
                val = pred.loc[pred["phase"].eq("validation")]
                if val.empty:
                    continue
                val = val.loc[val["trade_date"].le(self.config.validation_end)]
                if val.empty:
                    continue
                scores_map[str(rid)[:12]] = val.rename(columns={"trade_date": "datetime"}).set_index(["datetime", "instrument"])["score"]
            except Exception:
                if self.config.formal:
                    raise
        return scores_map, prior_trials

    def load_seeds(self, path):
        if path is None:
            return {}
        entries = json.loads(path.read_text(encoding="utf-8-sig")).get("factors")
        if not isinstance(entries, dict):
            raise ValueError("agent.seed_library must be a QuantaAlpha JSON factor library")
        valid = {}
        for key, row in entries.items():
            # Ignore all executable code and cached metrics, recompute formulas on this snapshot.
            expr = row.get("factor_expression")
            name = row.get("factor_name") or key
            try:
                _proposal({"name": "seed", "expressions": {name: expr}}, 1)
                single = replace(self.config, factors=replace(self.config.factors, expressions={name: expr},
                                                             min_valid_factors=1))
                panel = build_factors(self.universe, single, fundamentals=self.prepared[0][0])
                if not panel.values[name].notna().any():
                    raise ValueError("No development coverage")
                if name in valid:
                    name = f"{name}_{key}"
                valid[name] = expr
            except ValueError as err:
                self.seed_rejections[key] = str(err)
        if len(valid) < self.config.factors.min_valid_factors:
            raise ValueError("The selected library contains too few compatible futures factors")
        return valid

    def components(self, task, direction, trajectory_id):
        branch = FuturesBranch(self, task, direction, trajectory_id)
        return SimpleNamespace(scenario=self.context, hypothesis_generator=branch, factor_constructor=branch,
                               coder=SimpleNamespace(develop=branch.calculate),
                               runner=SimpleNamespace(develop=branch.evaluate), summarizer=branch)

    def checkpoint(self):
        _write_json(self.root / "agent_progress.json",
                    {"provider": self.config.agent.provider, "model_calls": self.chat.calls, "trials": self.trials})
        self.manifest["files"]["agent_progress"] = "agent_progress.json"


def _sync_trial_gm_validation(root, data, config, trial, folder):
    """Automatically sync a gate-passing or approved candidate's validation backtest to GM3."""
    from .gm_backtest import is_gm_backtest_eligible, run_gm_validation_backtest

    if not is_gm_backtest_eligible(config, data):
        return None
    existing = trial.get("gm_validation")
    if isinstance(existing, dict) and existing.get("status") == "synced":
        return existing
    try:
        summary = run_gm_validation_backtest(
            folder,
            config,
            data,
            candidates_path=root / "contract_candidates.parquet",
            config_path=root / "config.json",
            candidate=trial.get("candidate"),
            factor_name=trial.get("name"),
            expressions=trial.get("expressions"),
        )
        trial["gm_validation"] = summary
        return summary
    except Exception as exc:  # noqa: BLE001
        err = {"status": "failed", "phase": "validation", "error": str(exc)}
        trial["gm_validation"] = err
        return err


class FuturesBranch:
    def __init__(self, session, task, direction, trajectory_id):
        self.session, self.task, self.trajectory_id = session, task, trajectory_id
        self.config = session.config
        self.offline = self.config.agent.provider == "fixed"
        self.context = {**session.context, "direction": direction, "evolution": task["strategy_suffix"],
                        "prior_expressions": dict(islice(session.seed.items(), 16)),
                        "development_feedback": [
                            {k: t[k] for k in ("name", "expressions", "quality", "status", "reason") if k in t}
                            for t in session.trials[-6:]]}

        if session.supervision:
            self.context.update(research_plan=session.supervision.plan, review_focus=session.supervision.focus)

    def gen(self, trace):
        if self.session.supervision:
            lead = self.session.supervision
            plan = lead.plan
            focus = lead.focus or self.context["direction"]
            hypothesis = plan["hypothesis"] + "\n" + focus
            if self.task["strategy_suffix"]:
                hypothesis += "\n" + self.task["strategy_suffix"]
            return Hypothesis(hypothesis, plan["mechanism"], plan["mechanism"], plan["control"],
                              plan["falsifier"], plan["control"])
        if self.offline:
            result = {"hypothesis": self.context["direction"], "reason": "Configured development baseline"}
        else:
            result = self.session.chat.ask(
                "Propose a testable daily futures hypothesis using the specified fields. "
                "Return a JSON object with string fields hypothesis, reason, observation, justification, knowledge.",
                self.context)
        if not result.get("hypothesis"):
            raise ValueError("The model returned no hypothesis")
        reason = str(result.get("reason", ""))
        return Hypothesis(str(result["hypothesis"]), reason, reason, str(result.get("observation", "")),
                          str(result.get("justification", "")), str(result.get("knowledge", "")))

    def convert(self, hypothesis, trace):
        from .templates import expand_proposals

        session, settings = self.session, self.config.agent
        if self.offline:
            proposals = list(_fixed_proposals(self.config.factors.expressions, self.config.factors.min_valid_factors))
        else:
            raw_proposals = _llm_proposals({**self.context, "hypothesis": str(hypothesis)}, backend=session.chat)
            proposals = expand_proposals(raw_proposals, max_total=settings.candidates_per_round, max_per_template=3)
        proposals = list(islice(proposals, settings.candidates_per_round))
        if session.seed and not session.trials:
            proposals.insert(0, {"name": "library_baseline", "expressions": session.seed})
        exp = SimpleNamespace(sub_tasks=[], sub_workspace_list=[], candidates=[], panels={})
        for proposed in proposals:
            trial = dict(round=self.task["round_idx"] + 1, phase=self.task["phase"].value,
                         trajectory_id=self.trajectory_id, candidate=f"{len(session.trials) + 1:05d}")
            if session.supervision:
                trial.update(branch=self.task["direction_id"], instruction=self.context["direction"],
                             review_focus=session.supervision.focus,
                             parents=[p.trajectory_id for p in self.task["parent_trajectories"]])
            session.trials.append(trial)
            try:
                name, formulas = _proposal(proposed, self.config.factors.min_valid_factors)
                if len(formulas) > 32 and formulas is not session.seed:
                    raise ValueError("Too many formulas in one generated candidate")
                trial.update(name=name, expressions=formulas)
                key = fingerprint(sorted(v.strip() for v in formulas.values()))
                if key in session.seen:
                    trial.update(status="duplicate", same_as=session.seen[key])
                    continue
                session.seen[key] = trial["candidate"]
                exp.sub_tasks.extend(_tasks(name, formulas))
                exp.candidates.append(trial)
            except ValueError as err:
                trial.update(status="rejected", reason=str(err))
        return exp

    def calculate(self, exp):
        s = self.session
        for trial in exp.candidates:
            cfg = replace(self.config, factors=replace(self.config.factors, expressions=trial["expressions"]))
            try:
                panel = build_factors(s.universe, cfg, fundamentals=s.prepared[0][0])
                exp.panels[trial["candidate"]] = (cfg, panel.between(cfg.start_date, cfg.validation_end))
            except ValueError as err:
                trial.update(status="rejected", reason=str(err))
        return exp

    def evaluate(self, exp, use_local=True):
        s = self.session
        evaluated = []
        for trial in exp.candidates:
            if trial.get("status") == "rejected":
                continue
            cfg, panel = exp.panels.pop(trial["candidate"])
            folder = s.root / "trials" / trial["candidate"]
            folder.mkdir(parents=True, exist_ok=False)
            record = dict(task_kind="mining", inputs=dict(s.manifest["inputs"]), files={}, summary={},
                          provenance=s.manifest["provenance"])
            try:
                write_research_results(folder, s.data, s.universe, cfg, record, panel=panel, prepared=s.prepared)
                metrics = json.loads((folder / "validation_report.json").read_text(encoding="utf-8"))
                if metrics[s.criterion] is None:
                    raise ValueError(f"No valid development {s.criterion}")
                trial.update(status="evaluated", quality=metrics[s.criterion], preview={"predictive": metrics},
                             valid_factor_rows=record["summary"]["valid_factor_rows"],
                             **{k: record[k] for k in ("cache", "summary", "inputs", "files")})
                if s.supervision:
                    s.supervision.diagnose(trial, folder)
                    if trial.get("review", {}).get("eligible"):
                        _sync_trial_gm_validation(s.root, s.data, cfg, trial, folder)
                evaluated.append(trial)
            except ValueError as err:
                trial.update(status="rejected", reason=str(err))
        s.checkpoint()
        exp.sub_tasks, exp.result = [], None
        if evaluated:
            best = max(evaluated, key=lambda row: row["quality"])
            m = best["preview"]["predictive"]
            exp.sub_tasks = _tasks(best["name"], best["expressions"])
            exp.result = pd.Series({"IC": m["mean_daily_ic"], "RankIC": m["mean_daily_rank_ic"],
                                    "ICIR": m["daily_icir"], "RankICIR": m["daily_rank_icir"]})
        return exp

    def generate_feedback(self, exp, hypothesis, trace):
        results = [{k: t[k] for k in ("name", "expressions", "status", "reason", "preview") if k in t}
                   for t in self.session.trials if t["trajectory_id"] == self.trajectory_id]
        if self.offline:
            result = {"observations": "Development diagnostics", "decision": exp.result is not None}
        else:
            result = self.session.chat.ask(
                "Review validation predictive metrics only. Return JSON with string fields observations, "
                "hypothesis_evaluation, new_hypothesis, reason and a boolean decision.",
                {"hypothesis": str(hypothesis), "validation": results})
        return HypothesisFeedback(*(str(result.get(k, "")) for k in (
            "observations", "hypothesis_evaluation", "new_hypothesis", "reason")),
            decision=exp.result is not None and result.get("decision") is True)


def run_native_agent(root, data, universe, config, manifest, context, stop_event):
    from quantaalpha.pipeline.factor_mining import run_futures_evolution

    if config.agent.provider == "fixed":
        config = replace(config, agent=replace(config.agent, rounds=1, directions=1))
    session = DevelopmentSession(root, data, universe, config, manifest, context, stop_event)
    run_futures_evolution(session, stop_event)
    session.checkpoint()
    winners = [trial for trial in session.trials if trial["status"] == "evaluated"]
    if session.supervision:
        winner = session.supervision.select(winners)
        ledger = session.supervision.ledger
        session.chat.calls = len(ledger.records)
        manifest["supervision"]["accepted"] = winner["candidate"]
    else:
        if not winners:
            raise ValueError("No evaluable development candidate. See agent_progress.json")
        winner = max(winners, key=lambda row: row["quality"])
    winner_folder = root / "trials" / winner["candidate"]
    if winner_folder.is_dir():
        _sync_trial_gm_validation(root, data, config, winner, winner_folder)
    synced_trials = [
        {
            "candidate": t.get("candidate"),
            "name": t.get("name"),
            "status": (t.get("gm_validation") or {}).get("status"),
            "pnl_ratio": (t.get("gm_validation") or {}).get("pnl_ratio"),
            "sharpe_ratio": (t.get("gm_validation") or {}).get("sharpe_ratio"),
            "max_drawdown": (t.get("gm_validation") or {}).get("max_drawdown"),
            "strategy_id": (t.get("gm_validation") or {}).get("strategy_id"),
            "synced_at": (t.get("gm_validation") or {}).get("synced_at"),
            "error": (t.get("gm_validation") or {}).get("error"),
        }
        for t in session.trials if t.get("gm_validation")
    ]
    winner_sync = winner.get("gm_validation")
    if isinstance(winner_sync, dict) and winner_sync.get("status") == "synced":
        import shutil
        for suffix in ("report.json", "equity.json", "orders.json", "fills.json"):
            src = winner_folder / f"gm_validation_{suffix}"
            if src.is_file():
                shutil.copy2(src, root / f"gm_validation_{suffix}")
        manifest["files"].update(
            gm_validation_report="gm_validation_report.json",
            gm_validation_equity="gm_validation_equity.json",
            gm_validation_orders="gm_validation_orders.json",
            gm_validation_fills="gm_validation_fills.json",
        )
        manifest["summary"]["gm_validation_sync"] = winner_sync
    if synced_trials:
        manifest["summary"]["gm_validation_synced_candidates"] = synced_trials
    manifest["files"].update(trajectory_pool="trajectory_pool.json", evolution_state="evolution_state.json",
                             native_library="all_factors_library.json")
    manifest["summary"].update(model_calls=session.chat.calls, workflow="AlphaAgentLoop",
                               training_model=config.training.model)
    _publish_winner(root, data, config, manifest, winner, session.trials, session.criterion, diagnostics={
        "mode": config.agent.mode, "supervision": manifest.get("supervision"),
        "model_calls": session.chat.calls, "seed_factors": len(session.seed),
        "seed_rejections": session.seed_rejections, "evaluation": "development prediction only"})
