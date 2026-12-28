"""Keeps the documentation complete: new code without an explanation fails here."""

import ast
import re
import sys

from conftest import ROOT


def test_every_python_function_is_explained():
    missing = []
    for file in sorted(
        [*(ROOT / "app").glob("*.py"), ROOT / "docs" / "make_api.py", ROOT / "tests" / "untested.py"]
    ):
        tree = ast.parse(file.read_text("utf-8"))
        if not ast.get_docstring(tree):
            missing.append(f"{file.name}: the file itself")
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                small = len(node.body) < 4 and not isinstance(
                    node, ast.ClassDef
                )  # helpers of a few lines inside another
                nested = node.col_offset > 0
                if not ast.get_docstring(node) and not node.name.startswith("__") and not (nested and small):
                    missing.append(f"{file.name}:{node.lineno} {node.name}")
    assert not missing, "\n".join(missing)


def test_every_script_is_explained():
    missing = []
    for file in sorted((ROOT / "app" / "static").rglob("*.js")):
        lines = file.read_text("utf-8").splitlines()
        if not lines[0].startswith("/*"):
            missing.append(f"{file.name}: the file itself")
        for number, line in enumerate(lines):
            top_level = re.match(
                r"(export )?(default )?(async )?function \w+|export const \w+ = (async )?(\(|\w+ =>)", line
            )
            if top_level and not lines[number - 1].strip().endswith("*/"):
                missing.append(f"{file.name}:{number + 1} {line[:70]}")
    assert not missing, "\n".join(missing)


def test_api_list_is_up_to_date():
    """docs/API.md is made from the code. To refresh it: python docs/make_api.py"""
    sys.path.insert(0, str(ROOT / "docs"))
    import make_api

    assert (ROOT / "docs" / "API.md").read_text("utf-8") == make_api.build()


def test_files_named_in_the_documentation_exist():
    for file in (ROOT / "README.md", *(ROOT / "docs").glob("*.md")):
        for name in re.findall(r"`((?:app|tests|docs)/[\w./-]+)`", file.read_text("utf-8")):
            assert (ROOT / name).exists(), f"{file.name} mentions {name}"


def test_every_setting_is_in_the_readme():
    readme = (ROOT / "README.md").read_text("utf-8")
    names = set(
        re.findall(
            r"environ\.get\(\"(\w+)\"|_bool\(\"(\w+)\"", (ROOT / "app" / "config.py").read_text("utf-8")
        )
    )
    from app.db import ENV_OVERRIDES

    for name in {one or two for one, two in names} | set(ENV_OVERRIDES.values()):
        assert f"`{name}`" in readme, name
