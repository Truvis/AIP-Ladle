"""Finds code that no test runs. Use it with:

    LADLE_UNTESTED=1 python -m pytest

At the end it lists every function in app/ that was never called, and every line that was never reached. For the
interface it does the same with the browser's own profiler (see watch_scripts).
"""

import os
import re
import sys
from pathlib import Path

APP = Path(__file__).parent.parent / "app"
TOOL = sys.monitoring.COVERAGE_ID
reached: dict[str, set[int]] = {}


def _on_line(code, line):
    """Called by Python the first time each line runs."""
    if code.co_filename.startswith(str(APP)):
        reached.setdefault(code.co_filename, set()).add(line)
    return sys.monitoring.DISABLE  # once is enough, and this keeps the tests fast


def start():
    """Begin watching. Has to happen before app/ is imported."""
    sys.monitoring.use_tool_id(TOOL, "ladle-untested")
    sys.monitoring.register_callback(TOOL, sys.monitoring.events.LINE, _on_line)
    sys.monitoring.set_events(TOOL, sys.monitoring.events.LINE)


# --- the interface -------------------------------------------------------------------------------

STATIC = APP / "static"
scripts: dict[str, list[bool]] = {}  # file -> for every character, whether it was run
_sessions: dict = {}


def watch_scripts(page):
    """Have the browser keep track of which JavaScript runs in a page."""
    if not os.environ.get("LADLE_UNTESTED"):
        return
    session = page.context.new_cdp_session(page)
    session.send("Profiler.enable")
    session.send("Profiler.startPreciseCoverage", {"callCount": True, "detailed": True})
    _sessions[page] = session

    def collecting_first(navigate):
        """The browser forgets scripts of a page it has left, so take the counts before leaving."""

        def go(*args, **options):
            """Load the page, and start counting first."""
            collect_scripts(page)
            return navigate(*args, **options)

        return go

    page.goto, page.reload = collecting_first(page.goto), collecting_first(page.reload)


def collect_scripts(page):
    """Add what ran in a page since the last time to the total. Call this before the page is closed."""
    session = _sessions.get(page)
    if not session:
        return
    for script in session.send("Profiler.takePreciseCoverage")["result"]:
        file = re.sub("^[0-9a-f]{12}/", "", script["url"].partition("/static/")[2])
        if not file.endswith(".js"):
            continue
        size = len((STATIC / file).read_text("utf-8").encode("utf-16-le")) // 2  # counted as JavaScript does
        ran = [False] * size
        for function in script["functions"]:
            for part in function["ranges"]:  # from the outside in, so an inner part overrules
                for place in range(part["startOffset"], min(part["endOffset"], size)):
                    ran[place] = part["count"] > 0
        total = scripts.setdefault(file, [False] * size)
        for place, value in enumerate(ran):
            total[place] = total[place] or value


def _script_report():
    """Lines of JavaScript that never ran."""
    out, lines, missed = [], 0, 0
    for file, ran in sorted(scripts.items()):
        place = 0
        for number, line in enumerate((STATIC / file).read_text("utf-8").split("\n"), 1):
            code = [i for i, char in enumerate(line) if char not in " \t(){}[],;"]
            lines += bool(code)
            if (
                code
                and not line.strip().startswith(("*", "/"))
                and not all(ran[place + i] for i in code if place + i < len(ran))
            ):
                missed += 1
                out.append(f"{file}:{number}: {line.strip()[:110]}")
            place += len(line.encode("utf-16-le")) // 2 + 1
    if lines:
        out.append(f"Interface: {lines - missed} of {lines} lines were run by the tests")
    return out


# --- both ----------------------------------------------------------------------------------------


def _codes(code):
    """A piece of compiled code and everything defined inside it."""
    yield code
    for inner in code.co_consts:
        if hasattr(inner, "co_lines"):
            yield from _codes(inner)


def report():
    """What was missed, as text."""
    out, total, missed_total = [], 0, 0
    for file in sorted(APP.glob("*.py")):
        source = file.read_text("utf-8")
        seen = reached.get(str(file), set())
        lines: set[int] = set()
        unused = []
        for code in _codes(compile(source, str(file), "exec")):
            own = {line for _, _, line in code.co_lines() if line and line != code.co_firstlineno}
            lines |= own
            if code.co_name != "<module>" and own and not own & seen:
                unused.append(code.co_qualname)
        missed = sorted(line for line in lines - seen if '"""' not in source.splitlines()[line - 1])
        total, missed_total = total + len(lines), missed_total + len(missed)
        if unused:
            out.append(f"{file.name}: never called: {', '.join(unused)}")
        text = source.splitlines()
        out += [f"{file.name}:{line}: {text[line - 1].strip()[:110]}" for line in missed]
    out.append(f"Server: {total - missed_total} of {total} lines were run by the tests")
    return "\n".join(out + _script_report())
