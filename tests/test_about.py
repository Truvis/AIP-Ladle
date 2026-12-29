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


def test_copyright_and_links(people, monkeypatch):
    """The links to the code and its issues are there once the address of the repository is."""
    from app import about

    said = people["ana"].get("/api/about")["copyright"]
    assert said["repository"] == "https://github.com/Truvis/AIP-Ladle"
    assert said["issues"] == "https://github.com/Truvis/AIP-Ladle/issues"
    monkeypatch.setattr(about, "REPOSITORY", "")
    said = people["ana"].get("/api/about")["copyright"]
    assert (said["owner"], said["contact"]) == ("TRUValue Information Security", "truvis.thornton@truv.is")
    assert said["years"].startswith("2026") and said["repository"] == said["issues"] == ""
    monkeypatch.setattr(about, "REPOSITORY", "https://github.com/someone/ladle.git")
    said = people["ana"].get("/api/about")["copyright"]
    assert said["repository"] == "https://github.com/someone/ladle"
    assert said["issues"] == "https://github.com/someone/ladle/issues"
