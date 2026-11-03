"""Everything the browser needs to draw features, files, knobs and the stepper."""
import importlib.util
from dataclasses import asdict, dataclass
from pathlib import Path

from cockpit.features.orders.stepper import STEPPER
from cockpit.knobs import KNOBS
from cockpit.linemap import FileMap, build
from cockpit.registry import FILES, Feature, all_activities, all_teams

DEFAULT_WORKFLOW = "OrderWorkflow"


@dataclass
class Catalog:
    payload: dict
    maps: dict[str, FileMap]
    steppers: dict[str, list[tuple]]


def _resolve(fm: FileMap, item: str) -> list[list[int]]:
    if item.startswith("fn:"):
        span = fm.functions.get(item[3:])
        return [list(span)] if span else []
    if item.startswith("op:"):
        return [list(s) for s in fm.operations.get(item[3:], [])]
    if item == "wait":
        return [list(s) for s in fm.waits]
    if item == "handler":
        return [list(s) for s in fm.handlers]
    return []


def tabs(f: Feature) -> dict[str, str]:
    """Code-pane tab name -> catalog key, for one feature."""
    if f.files is None:
        return {name: name for name in FILES}
    return {name: f"{f.id}/{name}" for name in f.files}


def build_catalog(features: list[Feature]) -> Catalog:
    teams = all_teams(features)
    names = {a.__name__ for a in all_activities(features)} | {a.__name__ for t in teams for a in t.activities}
    sources = dict(FILES)
    for f in features:
        if f.files:
            sources.update({f"{f.id}/{name}": module for name, module in f.files.items()})
    maps: dict[str, FileMap] = {}
    for key, module in sources.items():
        spec = importlib.util.find_spec(module)
        if spec is None or spec.origin is None:
            continue
        maps[key] = build(Path(spec.origin), names, set(KNOBS), key)

    steppers: dict[str, list[tuple]] = {DEFAULT_WORKFLOW: STEPPER}
    for f in features:
        if f.workflow and f.stepper:
            steppers[f.workflow.__name__] = f.stepper
    for t in teams:
        steppers.update(t.steppers)

    def feature_json(f: Feature) -> dict:
        keys = tabs(f)
        return {
            "id": f.id, "title": f.title, "group": f.group, "story": f.story,
            "knobs": f.knobs, "actions": f.actions, "hot_steps": f.hot_steps,
            "files": [k for k in keys.values() if k in maps],
            "workflow": f.workflow.__name__ if f.workflow else DEFAULT_WORKFLOW,
            "team": ({"id": f.team.id, "label": f.team.label, "namespace": f.team.namespace,
                      "endpoint": f.team.endpoint} if f.team else None),
            "highlight": {keys[name]: [r for item in items for r in _resolve(maps[keys[name]], item)]
                          for name, items in f.highlight.items() if keys.get(name) in maps},
        }

    payload = {
        "features": [feature_json(f) for f in features],
        "files": {key: fm.source for key, fm in maps.items()},
        "labels": {key: key.rsplit("/", 1)[-1] for key in maps},
        "file_order": [k for k in FILES if k in maps],
        "ghosts": {key: {str(line): knob for knob, lines in fm.knobs.items() for line in lines}
                   for key, fm in maps.items()},
        "knobs": [asdict(k) for k in KNOBS.values()],
        "stepper": [{"key": k, "label": label} for k, label, _ in STEPPER],
        "steppers": {name: [{"key": k, "label": label} for k, label, _ in rows] for name, rows in steppers.items()},
    }
    return Catalog(payload, maps, steppers)
