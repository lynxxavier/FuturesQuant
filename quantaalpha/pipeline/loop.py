"""QuantaAlpha five-step loop with injected futures research components."""

from functools import wraps
from typing import Any

from quantaalpha.core.exception import FactorEmptyError
from quantaalpha.core.proposal import Trace
from quantaalpha.factors.library import FactorLibraryManager
from quantaalpha.log import logger
from quantaalpha.log.time import measure_time
from quantaalpha.utils.workflow import LoopBase, LoopMeta


def stop_event_check(func):
    @wraps(func)
    def wrapper(self, *args, **kwargs):
        if getattr(self, "stop_event", None) is not None and self.stop_event.is_set():
            raise Exception("Operation stopped due to stop_event flag.")
        return func(self, *args, **kwargs)
    return wrapper


class AlphaAgentLoop(LoopBase, metaclass=LoopMeta):
    skip_loop_error = (FactorEmptyError,)

    @measure_time
    def __init__(self, potential_direction, stop_event, *, components, library_path,
                 strategy_suffix="", evolution_phase="original", trajectory_id="",
                 parent_trajectory_ids=None, direction_id=0, round_idx=0):
        self.stop_event = stop_event
        self.library_path = library_path
        self.potential_direction = potential_direction
        self.strategy_suffix = strategy_suffix
        self.evolution_phase = evolution_phase
        self.trajectory_id = trajectory_id
        self.parent_trajectory_ids = parent_trajectory_ids or []
        self.direction_id = direction_id
        self.round_idx = round_idx
        self._last_hypothesis = self._last_experiment = self._last_feedback = None
        self.trace = Trace(scen=components.scenario)
        self.hypothesis_generator = components.hypothesis_generator
        self.factor_constructor = components.factor_constructor
        self.coder = components.coder
        self.runner = components.runner
        self.summarizer = components.summarizer
        super().__init__()

    @measure_time
    @stop_event_check
    def factor_propose(self, prev_out: dict[str, Any]):
        """Propose hypothesis as the basis for factor construction."""
        with logger.tag("r"):
            idea = self.hypothesis_generator.gen(self.trace)
            logger.log_object(idea, tag="hypothesis generation")
            self._last_hypothesis = idea
        return idea

    @measure_time
    @stop_event_check
    def factor_construct(self, prev_out: dict[str, Any]):
        """Construct multiple factors from the hypothesis."""
        with logger.tag("r"):
            factor = self.factor_constructor.convert(prev_out["factor_propose"], self.trace)
            logger.log_object(factor.sub_tasks, tag="experiment generation")
        return factor

    @measure_time
    @stop_event_check
    def factor_calculate(self, prev_out: dict[str, Any]):
        """Compute factor values from factor expressions."""
        with logger.tag("d"):  # develop
            factor = self.coder.develop(prev_out["factor_construct"])
            logger.log_object(factor.sub_workspace_list, tag="coder result")
        return factor


    @measure_time
    @stop_event_check
    def factor_backtest(self, prev_out: dict[str, Any]):
        """Evaluate futures factors on the development window."""
        with logger.tag("ef"):  # evaluate and feedback
            exp = self.runner.develop(prev_out["factor_calculate"], use_local=True)
            if exp is None:
                logger.error(f"Factor extraction failed.")
                raise FactorEmptyError("Factor extraction failed.")
            logger.log_object(exp, tag="runner result")
            self._last_experiment = exp
        return exp

    @measure_time
    @stop_event_check
    def feedback(self, prev_out: dict[str, Any]):
        feedback = self.summarizer.generate_feedback(prev_out["factor_backtest"], prev_out["factor_propose"], self.trace)
        with logger.tag("ef"):  # evaluate and feedback
            logger.log_object(feedback, tag="feedback")
        self.trace.hist.append((prev_out["factor_propose"], prev_out["factor_backtest"], feedback))

        self._last_feedback = feedback

        FactorLibraryManager(str(self.library_path)).add_factors_from_experiment(
            experiment=prev_out["factor_backtest"],
            experiment_id=self.library_path.parent.name,
            round_number=self.round_idx,
            hypothesis=str(prev_out["factor_propose"]),
            feedback=feedback,
            initial_direction=self.potential_direction,
            planning_direction=self.potential_direction,
            evolution_phase=self.evolution_phase,
            trajectory_id=self.trajectory_id,
            parent_trajectory_ids=self.parent_trajectory_ids,
        )

    def __getstate__(self):
        return {**vars(self), "stop_event": None}

    def _get_trajectory_data(self) -> dict[str, Any]:
        """
        Get trajectory data for the current round (used by evolution controller).
        Method name is prefixed with underscore so the workflow system does not treat it as a step.
        Returns:
            Dict with hypothesis, experiment, feedback, etc.
        """
        return {
            "hypothesis": self._last_hypothesis,
            "experiment": self._last_experiment,
            "feedback": self._last_feedback,
            "direction_id": self.direction_id,
            "evolution_phase": self.evolution_phase,
            "trajectory_id": self.trajectory_id,
            "parent_trajectory_ids": self.parent_trajectory_ids,
            "loop_idx": self.loop_idx,
            "round_idx": self.round_idx,
        }
