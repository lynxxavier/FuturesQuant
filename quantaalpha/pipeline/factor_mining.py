"""QuantaAlpha multi-round discovery on a single futures snapshot."""

from pathlib import Path

from quantaalpha.pipeline.evolution import EvolutionConfig, EvolutionController, RoundPhase, StrategyTrajectory
from quantaalpha.pipeline.loop import AlphaAgentLoop
from quantaalpha.pipeline.planning import generate_parallel_directions


def run_futures_evolution(session, stop_event=None):
    """Run QuantaAlpha's original, mutation and crossover phases on an isolated futures snapshot."""
    settings, root, chat = session.config.agent, session.root, session.chat
    directions = [settings.direction]
    lead = session.supervision
    if lead:
        directions = lead.start()
    elif settings.directions > 1:
        directions = generate_parallel_directions(
            settings.direction, settings.directions, Path(__file__).parent / "prompts" / "futures_planning.yaml",
            max_attempts=1, allow_fallback=False, backend=chat)
        if not directions:
            raise ValueError("The model did not return the requested research directions")
    controller = EvolutionController(EvolutionConfig(
        num_directions=len(directions), max_rounds=settings.rounds, crossover_size=2, crossover_n=1,
        pool_save_path=str(root / "trajectory_pool.json")))
    controller.mutation_op.backend = controller.crossover_op.backend = chat
    controller.mutation_op.prompts = {
        "system": "Mutate a daily futures hypothesis. Return JSON with new_hypothesis and exploration_direction.",
        "user": "{parent_hypothesis}\\n{parent_factors}\\n{parent_metrics}\\n{parent_feedback}",
    }
    controller.crossover_op.prompts = {
        "system": "Combine daily futures hypotheses. Return JSON with hybrid_hypothesis and fusion_logic.",
        "user": "{parent_summaries}",
    }
    while not controller.is_complete():
        tasks = controller.get_all_tasks_for_current_phase()
        if not tasks:
            break
        for task in tasks:
            direction_id, phase, index = task["direction_id"], task["phase"], task["round_idx"]
            direction = directions[direction_id] if phase == RoundPhase.ORIGINAL else settings.direction
            if lead:
                direction = lead.focus or directions[direction_id % len(directions)]
            trajectory_id = StrategyTrajectory.generate_id(direction_id, index, phase,
                                                             timestamp="development" if lead else None)
            components = session.components(task, direction, trajectory_id)
            loop = AlphaAgentLoop(
                direction, stop_event, components=components, library_path=root / "all_factors_library.json",
                evolution_phase=phase.value, trajectory_id=trajectory_id, direction_id=direction_id, round_idx=index,
                strategy_suffix=task["strategy_suffix"],
                parent_trajectory_ids=[p.trajectory_id for p in task["parent_trajectories"]])
            loop.run(step_n=len(loop.steps), snapshot=False)
            trajectory = controller.create_trajectory_from_loop_result(
                task, loop._last_hypothesis, loop._last_experiment, loop._last_feedback)
            trajectory.trajectory_id = trajectory_id
            controller.report_task_complete(task, trajectory)
        controller.advance_phase_after_parallel_completion(tasks)
        controller.save_state(root / "evolution_state.json")
        if lead:
            lead.after_round(tasks[0]["round_idx"] + 1)
