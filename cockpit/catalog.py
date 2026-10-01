"""Everything the browser needs to draw features, files, knobs and the stepper."""
import importlib.util
from dataclasses import asdict, dataclass
from pathlib import Path

from cockpit.features.orders.stepper import STEPPER
from cockpit.knobs import KNOBS
from cockpit.linemap import FileMap, build
from cockpit.registry import FILES, Feature, all_activities


@dataclass
class Catalog:
    payload: dict
    maps: dict[str, FileMap]


def _resolve(fm: FileMap, item: str) -> list[list[int]]:
    if item.startswith("fn:"):
        span = fm.functions.get(item[3:])
        return [list(span)] if span else []
    if item == "wait":
        return [list(s) for s in fm.waits]
    if item == "handler":
        return [list(s) for s in fm.handlers]
    return []


def build_catalog(features: list[Feature]) -> Catalog:
    names = {a.__name__ for a in all_activities(features)}
    maps: dict[str, FileMap] = {}
    for display, module in FILES.items():
        spec = importlib.util.find_spec(module)
        if spec is None or spec.origin is None:
            continue
        maps[display] = build(Path(spec.origin), names, set(KNOBS), display)

    payload = {
        "features": [
            {
                "id": f.id, "title": f.title, "group": f.group, "story": f.story,
                "knobs": f.knobs, "actions": f.actions, "hot_steps": f.hot_steps,
                "highlight": {file: [r for item in items for r in _resolve(maps[file], item)]
                              for file, items in f.highlight.items() if file in maps},
            }
            for f in features
        ],
        "files": {name: fm.source for name, fm in maps.items()},
        "file_order": list(maps),
        "ghosts": {name: {str(line): knob for knob, lines in fm.knobs.items() for line in lines}
                   for name, fm in maps.items()},
        "knobs": [asdict(k) for k in KNOBS.values()],
        "stepper": [{"key": k, "label": label} for k, label, _ in STEPPER],
    }
    return Catalog(payload, maps)
