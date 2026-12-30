"""Find, by parsing source, the lines each execution step should highlight."""
import ast
from dataclasses import dataclass, field
from pathlib import Path

Range = tuple[int, int]


@dataclass
class FileMap:
    name: str
    source: str
    calls: dict[str, list[Range]] = field(default_factory=dict)
    operations: dict[str, list[Range]] = field(default_factory=dict)
    refs: dict[str, list[Range]] = field(default_factory=dict)
    functions: dict[str, Range] = field(default_factory=dict)
    signals: dict[str, Range] = field(default_factory=dict)
    queries: dict[str, Range] = field(default_factory=dict)
    updates: dict[str, Range] = field(default_factory=dict)
    validators: dict[str, Range] = field(default_factory=dict)  # Update name -> its validator
    waits: list[Range] = field(default_factory=list)
    timers: list[Range] = field(default_factory=list)  # durable Timers: workflow.sleep(...)
    heartbeats: list[Range] = field(default_factory=list)  # activity.heartbeat(...) calls
    cancels: list[Range] = field(default_factory=list)  # handlers that catch a cancel: except asyncio.CancelledError
    upserts: dict[str, list[Range]] = field(default_factory=dict)  # a status it sets ("" if none) -> its upserts
    upserters: dict[str, Range] = field(default_factory=dict)  # a helper that upserts -> its span: set_status(...)
    search_keys: list[Range] = field(default_factory=list)  # SearchAttributeKey.for_<type>("Name") definitions
    handlers: list[Range] = field(default_factory=list)
    returns: list[Range] = field(default_factory=list)
    raises: list[Range] = field(default_factory=list)
    run: Range | None = None
    run_head: Range | None = None
    knobs: dict[str, list[int]] = field(default_factory=dict)
    fails: dict[str, list[int]] = field(default_factory=dict)  # Activity -> the lines where it raises
    args: dict[str, list[int]] = field(default_factory=dict)   # keyword argument -> the lines that pass it


def _deco_name(node: ast.expr) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _span(node: ast.AST) -> Range:
    return (node.lineno, node.end_lineno or node.lineno)


def _status_set(node: ast.Call) -> str:
    """The string an upsert sets with <KEY>.value_set("..."): the status it records. "" if it sets none."""
    for sub in ast.walk(node):
        if (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "value_set"
                and sub.args and isinstance(sub.args[0], ast.Constant) and isinstance(sub.args[0].value, str)):
            return sub.args[0].value
    return ""


def build(path: Path, activity_names: set[str], knob_ids: set[str], name: str | None = None) -> FileMap:
    source = path.read_text()
    tree = ast.parse(source)
    fm = FileMap(name or path.name, source)
    call_args: set[int] = set()

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            start = min([d.lineno for d in node.decorator_list] + [node.lineno])
            span = (start, node.end_lineno or node.lineno)
            fm.functions[node.name] = span
            decorators = {_deco_name(d) for d in node.decorator_list}
            if "signal" in decorators:
                fm.signals[node.name] = span
            if "query" in decorators:
                fm.queries[node.name] = span
            if "update" in decorators:
                fm.updates[node.name] = span
            for d in node.decorator_list:
                if (isinstance(d, ast.Attribute) and d.attr == "validator"
                        and isinstance(d.value, ast.Name)):
                    fm.validators[d.value.id] = span
            if "run" in decorators:
                fm.run, fm.run_head = span, (start, node.lineno)
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Return):
                        fm.returns.append(_span(sub))
                    elif isinstance(sub, ast.Raise):
                        fm.raises.append(_span(sub))
                    elif isinstance(sub, ast.ExceptHandler):
                        fm.handlers.append(_span(sub))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            first = node.args[0] if node.args else None
            # a Workflow calls an Activity with execute_activity; a client starts a Standalone one with start_activity
            if (node.func.attr in ("execute_activity", "start_activity") and isinstance(first, ast.Name)
                    and first.id in activity_names):
                fm.calls.setdefault(first.id, []).append(_span(node))
                call_args.add(id(first))
            elif node.func.attr == "execute_operation" and isinstance(first, ast.Attribute):
                fm.operations.setdefault(first.attr, []).append(_span(node))
            elif node.func.attr == "wait_condition":
                fm.waits.append(_span(node))
            elif (node.func.attr == "sleep" and isinstance(node.func.value, ast.Name)
                  and node.func.value.id == "workflow"):
                fm.timers.append(_span(node))
            elif (node.func.attr == "heartbeat" and isinstance(node.func.value, ast.Name)
                  and node.func.value.id == "activity"):
                fm.heartbeats.append(_span(node))
            elif node.func.attr == "upsert_search_attributes":
                fm.upserts.setdefault(_status_set(node), []).append(_span(node))
            elif (node.func.attr.startswith("for_") and isinstance(node.func.value, ast.Name)
                  and node.func.value.id == "SearchAttributeKey"):
                fm.search_keys.append(_span(node))

    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is not None and "CancelledError" in ast.unparse(node.type):
            fm.cancels.append(_span(node))

    # A helper that upserts, such as set_status("shipping"): each call sets the status it passes
    for name, span in fm.functions.items():
        if name != "run" and any(s[0] >= span[0] and s[1] <= span[1] for spans in fm.upserts.values() for s in spans):
            fm.upserters[name] = span
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in fm.upserters
                and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            fm.upserts.setdefault(node.args[0].value, []).append(_span(node))

    for node in ast.walk(tree):
        if (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
                and node.id in activity_names and id(node) not in call_args):
            fm.refs.setdefault(node.id, []).append(_span(node))
        elif isinstance(node, ast.Attribute) and node.attr in knob_ids:
            fm.knobs.setdefault(node.attr, []).append(node.lineno)
        elif isinstance(node, ast.keyword) and node.arg:
            fm.args.setdefault(node.arg, []).append(node.lineno)

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            lines = sorted(sub.lineno for sub in ast.walk(node) if isinstance(sub, ast.Raise))
            if lines:
                fm.fails[node.name] = lines

    for table in (fm.calls, fm.refs):
        for spans in table.values():
            spans.sort()
    for spans in (*fm.upserts.values(), fm.search_keys):
        spans.sort()
    for spans in (fm.waits, fm.timers, fm.heartbeats, fm.cancels, fm.handlers, fm.returns, fm.raises):
        spans.sort()
    return fm
