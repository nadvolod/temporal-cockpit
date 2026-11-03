"""Everything the browser needs to draw Lessons, files, knobs and steppers, once per Industry."""
import importlib.util
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from cockpit.industries import Industry
from cockpit.knobs import KNOBS
from cockpit.linemap import FileMap, build
from cockpit.registry import DEFAULT_INDUSTRY, FILES, SHARED, Feature, resolve


@dataclass
class Catalog:
    payload: dict
    maps: dict[str, FileMap]
    steppers: dict[str, list[tuple]]


def _resolve(fm: FileMap, item: str, industry: Industry) -> list[list[int]]:
    kind, _, name = item.partition(":")
    name = resolve(industry, name)
    if kind == "fn":
        span = fm.functions.get(name)
        return [list(span)] if span else []
    if kind == "validator":
        span = fm.validators.get(name)
        return [list(span)] if span else []
    if kind == "op":
        return [list(s) for s in fm.operations.get(name, [])]
    if item == "wait":
        return [list(s) for s in fm.waits]
    if item == "handler":
        return [list(s) for s in fm.handlers]
    return []


def build_catalog(features: list[Feature], industry: Industry) -> Catalog:
    """One Industry's catalog. Its maps are keyed by file role: "workflows", "partner", ..."""
    team = industry.team
    names = {a.__name__ for a in industry.activities} | {a.__name__ for a in team.activities}
    maps: dict[str, FileMap] = {}
    labels: dict[str, str] = {}
    for role, module in {**industry.modules, **SHARED}.items():
        spec = importlib.util.find_spec(module)
        if spec is None or spec.origin is None:
            continue
        maps[role] = build(Path(spec.origin), names, set(KNOBS), role)
        labels[role] = Path(spec.origin).name

    steppers = {industry.workflows[role].__name__: rows for role, rows in industry.steppers.items()}
    steppers.update(team.steppers)

    def feature_json(f: Feature) -> dict:
        roles = f.files or FILES
        return {
            "id": f.id, "title": f.title, "group": f.group, "story": industry.stories[f.id],
            "knobs": f.knobs, "actions": f.actions, "hot_steps": [resolve(industry, h) for h in f.hot_steps],
            "files": [r for r in roles if r in maps],
            "workflow": industry.workflows[f.workflow].__name__,
            "team": ({"id": team.id, "label": team.label, "namespace": team.namespace,
                      "endpoint": team.endpoint} if f.workflow == "nexus" else None),
            "highlight": {role: [r for item in items for r in _resolve(maps[role], item, industry)]
                          for role, items in f.highlight.items() if role in maps},
        }

    knobs = [asdict(replace(k, **dict(zip(("label", "hint"), industry.knobs[k.id])))
                    if k.id in industry.knobs else k) for k in KNOBS.values()]
    main = industry.steppers["main"]
    payload = {
        "industry": {"id": industry.id, "label": industry.label, "noun": industry.noun,
                     "plural": industry.plural, "pane": industry.pane, "text": industry.text,
                     "update": industry.names["update"]},
        "features": [feature_json(f) for f in features],
        "files": {key: fm.source for key, fm in maps.items()},
        "labels": labels,
        "file_order": [k for k in FILES if k in maps],
        "ghosts": {key: {str(line): knob for knob, lines in fm.knobs.items() for line in lines}
                   for key, fm in maps.items()},
        "knobs": knobs,
        "stepper": [{"key": k, "label": label} for k, label, _ in main],
        "steppers": {name: [{"key": k, "label": label} for k, label, _ in rows] for name, rows in steppers.items()},
    }
    return Catalog(payload, maps, steppers)


def build_catalogs(features: list[Feature], industries: list[Industry]) -> dict[str, Catalog]:
    return {i.id: build_catalog(features, i) for i in industries}


def page_payload(catalogs: dict[str, Catalog]) -> dict:
    """What /api/features serves: every Industry's catalog, and which one to start in."""
    return {"default": DEFAULT_INDUSTRY,
            "industries": [{"id": k, "label": c.payload["industry"]["label"]} for k, c in catalogs.items()],
            "catalogs": {k: c.payload for k, c in catalogs.items()}}
