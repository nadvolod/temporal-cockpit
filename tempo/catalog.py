"""Everything the browser needs to draw Lessons, files, knobs and steppers, once per Industry."""
from dataclasses import asdict, dataclass, field, replace

from tempo.industries import Industry
from tempo.knobs import KNOBS
from tempo.linemap import FileMap, build
from tempo.markers import build_marked
from tempo.registry import DEFAULT_INDUSTRY, FILES, Feature, resolve
from tempo.sdks import DEFAULT_SDK, PYTHON, Sdk
from tempo.steps import standalone_key


@dataclass
class Catalog:
    payload: dict
    maps: dict[str, FileMap]                      # the Python maps, keyed by file role
    steppers: dict[str, list[tuple]]
    sdk_maps: dict[str, dict[str, FileMap]] = field(default_factory=dict)  # SDK id -> its maps by role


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
    if kind == "knob":
        return [[n, n] for n in fm.knobs.get(name, [])]
    if kind == "arg":
        return [[n, n] for n in fm.args.get(name, [])]
    if item == "timer":
        return [list(s) for s in fm.timers]
    if item == "upsert":
        return sorted(list(s) for spans in fm.upserts.values() for s in spans)
    if item == "searchkey":
        return [list(s) for s in fm.search_keys]
    if item == "heartbeat":
        return [list(s) for s in fm.heartbeats]
    if item == "cancelled":
        return [list(s) for s in fm.cancels]
    if item == "wait":
        return [list(s) for s in fm.waits]
    if item == "handler":
        return [list(s) for s in fm.handlers]
    return []


def _maps(sdk: Sdk, industry: Industry, names: set[str]) -> tuple[dict[str, FileMap], dict[str, str]]:
    maps, labels = {}, {}
    for role, path in sdk.paths(industry).items():
        maps[role] = build_marked(path, role) if sdk.translated else build(path, names, set(KNOBS), role)
        labels[role] = path.name
    return maps, labels


def _words(sdk: Sdk, industry: Industry) -> dict[str, str]:
    """The code names the buttons and toasts use."""
    return {"query": sdk.name("get_status"), "approve": sdk.name("approve"),
            "correct": sdk.name("retry_with_correction"), "update": sdk.name(industry.names["update"]),
            "wait": sdk.render("{wait}")}


def build_catalog(features: list[Feature], industry: Industry, sdks: list[Sdk] | None = None) -> Catalog:
    """One Industry's catalog. Its maps are keyed by file role: "workflows", "partner", ..."""
    team = industry.team
    outside = industry.outside
    names = {a.__name__ for a in industry.activities} | {a.__name__ for a in team.activities}
    sdks = sdks or [PYTHON]
    sdk_maps, sdk_labels = {}, {}
    for sdk in sdks:
        sdk_maps[sdk.id], sdk_labels[sdk.id] = _maps(sdk, industry, names)
    maps, labels = sdk_maps[PYTHON.id], sdk_labels[PYTHON.id]

    steppers = {industry.workflows[role].__name__: rows for role, rows in industry.steppers.items()}
    steppers.update(team.steppers)
    if outside:
        steppers.update(outside.steppers)
    steppers[standalone_key(industry.id)] = industry.standalone_stepper()

    def highlight(f: Feature, m: dict[str, FileMap]) -> dict:
        return {role: [r for item in items for r in _resolve(m[role], item, industry)]
                for role, items in f.highlight.items() if role in m}

    def feature_json(f: Feature) -> dict:
        roles = f.files or FILES
        return {
            "id": f.id, "title": f.title, "group": f.group, "story": PYTHON.render(industry.stories[f.id]),
            "knobs": f.knobs, "actions": f.actions, "hot_steps": [resolve(industry, h) for h in f.hot_steps],
            "files": [r for r in roles if r in maps],
            "workflow": industry.workflows[f.workflow].__name__,
            "team": ({"id": team.id, "label": team.label, "namespace": team.namespace,
                      "endpoint": team.endpoint} if f.workflow == "nexus" else None),
            "outside": ({"id": outside.id, "label": outside.label, "namespace": outside.namespace}
                        if outside and "call_from_outside" in f.actions else None),
            "highlight": highlight(f, maps),
        }

    def knob_json(k) -> dict:
        if k.id in industry.knobs:
            k = replace(k, **dict(zip(("label", "hint"), industry.knobs[k.id])))
        return asdict(replace(k, hint=PYTHON.render(k.hint)))

    raw_hints = {k.id: (industry.knobs[k.id][1] if k.id in industry.knobs else k.hint) for k in KNOBS.values()}

    def sdk_json(sdk: Sdk) -> dict:
        m = sdk_maps[sdk.id]
        return {
            "label": sdk.label,
            "files": {key: fm.source for key, fm in m.items()},
            "labels": sdk_labels[sdk.id],
            "ghosts": {key: {str(line): knob for knob, lines in fm.knobs.items() for line in lines}
                       for key, fm in m.items()},
            "features": {f.id: {"story": sdk.render(industry.stories[f.id]), "highlight": highlight(f, m)}
                         for f in features},
            "hints": {kid: sdk.render(h) for kid, h in raw_hints.items()},
            "words": _words(sdk, industry),
        }

    main = industry.steppers["main"]
    payload = {
        "industry": {"id": industry.id, "label": industry.label, "noun": industry.noun,
                     "plural": industry.plural, "pane": industry.pane, "text": industry.text,
                     "update": industry.names["update"], "finds": industry.finds},
        "features": [feature_json(f) for f in features],
        "files": {key: fm.source for key, fm in maps.items()},
        "labels": labels,
        "file_order": [k for k in FILES if k in maps],
        "ghosts": {key: {str(line): knob for knob, lines in fm.knobs.items() for line in lines}
                   for key, fm in maps.items()},
        "knobs": [knob_json(k) for k in KNOBS.values()],
        "stepper": [{"key": k, "label": label} for k, label, _ in main],
        "steppers": {name: [{"key": k, "label": label} for k, label, _ in rows] for name, rows in steppers.items()},
        "sdks": {sdk.id: sdk_json(sdk) for sdk in sdks},
    }
    return Catalog(payload, maps, steppers, sdk_maps)


def build_catalogs(features: list[Feature], industries: list[Industry],
                   sdks: list[Sdk] | None = None) -> dict[str, Catalog]:
    return {i.id: build_catalog(features, i, sdks) for i in industries}


def page_payload(catalogs: dict[str, Catalog]) -> dict:
    """What /api/features serves: every Industry's catalog, which one to start in, and the SDKs to show."""
    first = next(iter(catalogs.values()), None)
    sdks = first.payload["sdks"] if first else {}
    return {"default": DEFAULT_INDUSTRY,
            "industries": [{"id": k, "label": c.payload["industry"]["label"]} for k, c in catalogs.items()],
            "catalogs": {k: c.payload for k, c in catalogs.items()},
            "default_sdk": DEFAULT_SDK,
            "sdks": sorted(({"id": k, "label": v["label"]} for k, v in sdks.items()), key=lambda s: s["label"])}
