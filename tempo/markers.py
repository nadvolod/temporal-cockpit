"""Find the lines each execution step should highlight in a translation, from its marker comments.

A translation tags the lines that matter with `// @tempo` comments, keyed by the Python names:

    // @tempo begin fn:charge_payment      a span over the lines up to the matching end
    // @tempo end
    if (x) { throw y; } // @tempo fail:charge_payment raise    one or more items on this line
    setStatus("holding flight"); // @tempo upsert:"holding flight"   quote a name with spaces

Marker lines are removed and trailing markers cut off; line numbers count the stripped text.
"""
import re
import shlex
from pathlib import Path

from tempo.linemap import FileMap, Range

_MARK = re.compile(r"\s*//\s*@tempo\b(.*)$")
_SPANS = {"fn": "functions", "signal": "signals", "query": "queries", "update": "updates",
          "validator": "validators", "upserter": "upserters"}       # one span per name; also a function, except validators
_LISTS = {"call": "calls", "op": "operations", "ref": "refs", "upsert": "upserts"}   # name -> several spans
_PLAIN = {"wait": "waits", "timer": "timers", "handler": "handlers", "return": "returns", "raise": "raises",
          "searchkey": "search_keys", "heartbeat": "heartbeats", "cancelled": "cancels"}
_SINGLE = {"run", "run_head"}
_LINES = {"knob": "knobs", "fail": "fails", "arg": "args"}                      # name -> line numbers
KINDS = set(_SPANS) | set(_LISTS) | set(_PLAIN) | _SINGLE | set(_LINES)


class MarkerError(ValueError):
    pass


def _items(text: str, where: str) -> list[tuple[str, str]]:
    out = []
    for item in shlex.split(text):
        kind, _, name = item.partition(":")
        if kind not in KINDS:
            raise MarkerError(f"{where}: unknown marker kind {kind!r}")
        out.append((kind, name))
    return out


def _add(fm: FileMap, kind: str, name: str, span: Range) -> None:
    if kind in _SPANS:
        getattr(fm, _SPANS[kind])[name] = span
        if kind != "validator":
            fm.functions[name] = span
    elif kind in _LISTS:
        getattr(fm, _LISTS[kind]).setdefault(name, []).append(span)
    elif kind in _PLAIN:
        getattr(fm, _PLAIN[kind]).append(span)
    elif kind == "run":
        fm.run = span
        fm.functions["run"] = span
    elif kind == "run_head":
        fm.run_head = span
    else:
        getattr(fm, _LINES[kind]).setdefault(name, []).extend(range(span[0], span[1] + 1))


def parse(text: str, name: str) -> FileMap:
    kept: list[str] = []
    found: list[tuple[str, str, Range]] = []
    open_: list[tuple[list[tuple[str, str]], int, str]] = []
    for raw_no, raw in enumerate(text.splitlines(), 1):
        where = f"{name}:{raw_no}"
        m = _MARK.search(raw)
        if m is None:
            kept.append(raw)
            continue
        body = m.group(1).strip()
        code = raw[:m.start()]
        if code.strip():                       # a trailing marker: it describes this line
            kept.append(code.rstrip())
            for kind, nm in _items(body, where):
                found.append((kind, nm, (len(kept), len(kept))))
            continue
        word, _, rest = body.partition(" ")
        if word == "begin":
            items = _items(rest, where)
            if len(items) != 1:
                raise MarkerError(f"{where}: a begin marker takes exactly one item")
            open_.append((items, len(kept) + 1, where))
        elif word == "end":
            if not open_:
                raise MarkerError(f"{where}: end without begin")
            items, start, _ = open_.pop()
            for kind, nm in items:
                found.append((kind, nm, (start, len(kept))))
        else:
            raise MarkerError(f"{where}: a marker on its own line must be begin or end")
    if open_:
        raise MarkerError(f"{open_[-1][2]}: begin without end")

    source = "\n".join(kept) + ("\n" if text.endswith("\n") else "")
    fm = FileMap(name, source)
    for kind, nm, span in found:
        _add(fm, kind, nm, span)
    for table in (fm.calls, fm.refs, fm.operations, fm.upserts):
        for spans in table.values():
            spans.sort()
    for spans in (fm.waits, fm.timers, fm.heartbeats, fm.cancels, fm.handlers, fm.returns, fm.raises, fm.search_keys):
        spans.sort()
    for lines in (*fm.knobs.values(), *fm.fails.values()):
        lines.sort()
    return fm


def build_marked(path: Path, name: str | None = None) -> FileMap:
    return parse(path.read_text(), name or path.name)
