"""Keeps the documentation complete: new code without an explanation fails here."""

import ast
import re
import sys

from conftest import ROOT


def test_every_python_function_is_explained():
    """Each file, class and function says what it is for, also those inside others. Tests say it with their name."""
    missing = []
    tools = [ROOT / "tests" / name for name in ("untested.py", "conftest.py")]
    for file in sorted(
        [
            *(ROOT / "app").glob("*.py"),
            *(ROOT / "browser").glob("*.py"),
            *(ROOT / "docs").glob("*.py"),
            *tools,
        ]
    ):
        tree = ast.parse(file.read_text("utf-8"))
        if not ast.get_docstring(tree):
            missing.append(f"{file.name}: the file itself")
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not ast.get_docstring(node):
                    missing.append(f"{file.name}:{node.lineno} {node.name}")
    assert not missing, "\n".join(missing)


def test_every_script_is_explained():
    """The same for JavaScript: every function with a name, wherever it is, and every top-level one that is a constant."""
    missing = []
    for file in sorted(
        [*(ROOT / "app" / "static").rglob("*.js"), *(ROOT / "app" / "extension").rglob("*.js")]
    ):
        lines = file.read_text("utf-8").splitlines()
        if not lines[0].startswith("/*"):
            missing.append(f"{file.name}: the file itself")
        for number, line in enumerate(lines):
            function = re.match(
                r"\s*(export )?(default )?(async )?function \w+|(export )?const \w+ = (async )?(\([^)]*\) =>|\w+ =>)",
                line,
            )
            if function and not lines[number - 1].strip().endswith("*/"):
                missing.append(f"{file.name}:{number + 1} {line[:70]}")
    assert not missing, "\n".join(missing)


def test_api_list_is_up_to_date():
    """docs/API.md is made from the code. To refresh it: python docs/make_api.py"""
    sys.path.insert(0, str(ROOT / "docs"))
    import make_api

    assert (ROOT / "docs" / "API.md").read_text("utf-8") == make_api.build()


def test_files_named_in_the_documentation_exist():
    """Nothing in the README or docs/ points to a file that was renamed."""
    for file in (ROOT / "README.md", *(ROOT / "docs").glob("*.md")):
        for name in re.findall(r"`((?:app|tests|docs)/[\w./-]+)`", file.read_text("utf-8")):
            assert (ROOT / name).exists(), f"{file.name} mentions {name}"


def test_every_setting_is_in_the_readme():
    """Whatever can be set from outside is in the table of settings."""
    readme = (ROOT / "README.md").read_text("utf-8")
    names = set(
        re.findall(
            r"environ\.get\(\"(\w+)\"|_bool\(\"(\w+)\"", (ROOT / "app" / "config.py").read_text("utf-8")
        )
    )
    from app.db import ENV_OVERRIDES

    for name in {one or two for one, two in names} | set(ENV_OVERRIDES.values()):
        assert f"`{name}`" in readme, name


def test_every_part_is_in_the_architecture():
    """docs/ARCHITECTURE.md names each file of the program, each script and each file of tests."""
    text = (ROOT / "docs" / "ARCHITECTURE.md").read_text("utf-8")
    parts = [f"app/{file.name}" for file in (ROOT / "app").glob("*.py") if file.name != "__init__.py"]
    parts += [file.name for file in (ROOT / "app/static/js").glob("*.js")]
    parts += [f"tests/{file.name}" for file in (ROOT / "tests").glob("test_*.py")]
    missing = [part for part in parts if part not in text]
    assert not missing, missing


def test_links_in_the_documentation_lead_somewhere():
    """Links within the README and docs/ have a heading or a file at the other end, written the way GitHub does it."""
    wrong = []
    for file in (ROOT / "README.md", *(ROOT / "docs").glob("*.md")):
        text = re.sub(r"```.*?```", "", file.read_text("utf-8"), flags=re.S)
        headings = re.findall(r"^#+ (.+)$", text, re.M)
        places = {re.sub(r"[^\w\- ]", "", heading.lower()).strip().replace(" ", "-") for heading in headings}
        for link in re.findall(r"\]\(([^)\s]+)\)", text):
            if link.startswith("#"):
                found = link[1:] in places
            else:
                found = link.startswith(("https://", "mailto:")) or (file.parent / link).exists()
            if not found:
                wrong.append(f"{file.name}: {link}")
    assert not wrong, wrong


def test_both_ways_to_start_it_take_the_same_settings():
    """docker-compose.yml and docker-compose.release.yml only differ in where the images come from."""

    def settings(name):
        """Every line of a file without its images and its first remarks."""
        lines = (ROOT / name).read_text("utf-8").splitlines()
        return [line for line in lines if line.strip() and not re.match(r"#|\s+(image|build): ", line)]

    assert settings("docker-compose.yml") == settings("docker-compose.release.yml")


def test_what_the_readme_gives_to_paste_is_what_is_in_the_files():
    """Its compose file and its settings are the ones in the repository, word for word, and no setting is left out."""
    readme = (ROOT / "README.md").read_text("utf-8")
    compose = (ROOT / "docker-compose.release.yml").read_text("utf-8").strip()
    example = (ROOT / ".env.example").read_text("utf-8").strip()
    assert f"```yaml\n{compose}\n```" in readme
    assert f"```sh\n{example}\n```" in readme
    used = set(re.findall(r"\$\{(\w+):-", compose))
    offered = set(re.findall(r"^(?:# )?([A-Z_]+)=", example, re.M))
    assert used <= offered, used - offered
    assert offered - used == {"COMPOSE_PROFILES"}  # Docker Compose itself reads this one
    # A remark behind a value would become part of the value in some of the places where this is pasted
    assert not re.search(r"^(?:# )?[A-Z_]+=.*[ \t]#", example, re.M)
