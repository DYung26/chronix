"""Track resolution: deciding which independently-scheduled timeline a task
belongs to.

Chronix supports two parallel timelines for a single day:

- primary: the main track -- deep-focus, full-attention work.
- secondary: a second, independently-scheduled track for tasks that can
  realistically run alongside the primary track (e.g. in a second terminal
  pane or tmux session) without needing your full attention at once.

A task's ``Task.track`` field is either an explicit override ("primary" /
"secondary") or "auto", in which case this module infers the track from the
task's execution mode and duration. Explicit overrides always win -- the
auto heuristic only ever applies to "auto" tasks.

Track assignment is about *how a task would be executed* -- whether it needs
full attention or can be backgrounded -- not about *how important* it is.
Priority, deadlines, and urgency scoring are untouched by this module and
continue to operate independently within each track.
"""

from datetime import timedelta
from typing import Literal, Optional

from chronix.core.models import Task, AUTO_SECONDARY_ATOMIC_THRESHOLD_MINUTES


Track = Literal["primary", "secondary"]


def resolve_track(task: Task) -> Track:
    """Resolve the effective track for a task.

    Explicit track=primary/secondary on the task always wins. For
    track="auto" (the default), applies a heuristic based on execution mode
    and duration:

    - flex tasks are natively chunkable/interruptible -- secondary-eligible.
    - atomic tasks at or under AUTO_SECONDARY_ATOMIC_THRESHOLD_MINUTES are
      short enough to background -- secondary-eligible.
    - Everything else (contiguous_preferred, and atomic tasks longer than
      the threshold) defaults to primary: these are the tasks that
      typically demand focused, uninterrupted attention.

    Note: Task's default execution_mode for durations over 90 minutes is
    contiguous_preferred, not flex (see Task.set_default_execution_mode).
    This is deliberate: a long task should default to primary here unless
    someone explicitly marks it flex, rather than silently landing in the
    background track just because it's long.
    """
    if task.track == "primary":
        return "primary"
    if task.track == "secondary":
        return "secondary"

    if task.execution_mode == "flex":
        return "secondary"

    if task.execution_mode == "atomic":
        threshold = timedelta(minutes=AUTO_SECONDARY_ATOMIC_THRESHOLD_MINUTES)
        if task.estimated_duration <= threshold:
            return "secondary"

    return "primary"


def partition_by_track(tasks: list[Task]) -> tuple[list[Task], list[Task]]:
    """Split tasks into timelines without splitting dependency chains.

    Dependency-connected tasks stay on one timeline because timelines are
    scheduled independently. A single explicit track assignment governs the
    component; conflicting explicit assignments raise ValueError rather than
    silently overriding a task's setting. Components without explicit
    assignments inherit the first prerequisite root's automatic track. Input
    order is preserved within each output.
    """
    by_ref = {task.ref: task for task in tasks if task.ref}
    parent = {id(task): id(task) for task in tasks}

    def find(key: int) -> int:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(left: Task, right: Task) -> None:
        left_root, right_root = find(id(left)), find(id(right))
        if left_root != right_root:
            parent[right_root] = left_root

    # Every dependency edge belongs to one scheduling component. This also
    # handles fan-in: prerequisites on different tracks are consolidated.
    for task in tasks:
        for dep_ref in task.depends_on:
            prerequisite = by_ref.get(dep_ref)
            if prerequisite is not None:
                union(task, prerequisite)

    component_track: dict[int, Track] = {}
    component_members: dict[int, list[Task]] = {}
    for task in tasks:
        component_members.setdefault(find(id(task)), []).append(task)

    explicit_component_track: dict[int, Track] = {}
    for component, members in component_members.items():
        explicit = {task.track for task in members if task.track != "auto"}
        if len(explicit) > 1:
            assignments = ", ".join(
                f"{task.ref or task.id or task.title}={task.track}"
                for task in members if task.track != "auto"
            )
            raise ValueError(
                "Dependency-connected tasks have conflicting explicit tracks: "
                f"{assignments}. Set them to the same track before scheduling."
            )
        if explicit:
            explicit_component_track[component] = next(iter(explicit))

    def first_root(task: Task, seen: Optional[set[int]] = None) -> Task:
        seen = set() if seen is None else seen
        if id(task) in seen:
            return task
        seen.add(id(task))
        prerequisite = next((by_ref[ref] for ref in task.depends_on if ref in by_ref), None)
        return first_root(prerequisite, seen) if prerequisite is not None else task

    # Explicit track assignments are respected across a dependency-connected
    # component. Components with no explicit assignment inherit the effective
    # track of the first prerequisite root (or their own auto track).
    ordered_for_track = [task for task in tasks if task.depends_on]
    ordered_for_track.extend(task for task in tasks if not task.depends_on)
    for task in ordered_for_track:
        component = find(id(task))
        if component in component_track:
            continue
        if component in explicit_component_track:
            component_track[component] = explicit_component_track[component]
        else:
            component_track[component] = resolve_track(first_root(task))

    primary: list[Task] = []
    secondary: list[Task] = []
    for task in tasks:
        (secondary if component_track[find(id(task))] == "secondary" else primary).append(task)
    return primary, secondary
