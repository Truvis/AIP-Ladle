"""Settings, About: the version, what changed, and what is installed."""

from app import VERSION
from app.about import releases
from conftest import ROOT


def test_the_newest_release_is_this_version():
    found = releases()
    assert found[0]["version"] == VERSION and all(release["changes"] for release in found)
    number = lambda release: [int(part) for part in release["version"].split(".")]
    assert found == sorted(found, key=number, reverse=True)
    assert f"ladle:{VERSION}" in (ROOT / "docker-compose.yml").read_text("utf-8")


def test_about(people):
    boss = people["admin"].get("/api/about")
    assert boss["version"] == VERSION and boss["installed"]["python"] and boss["installed"]["database"] > 0
    ana = people["ana"].get("/api/about")
    assert ana["version"] == VERSION and "installed" not in ana
    people["guest"]("GET", "/api/about", status=401)
