"""Keep public downloads, source manifests, and packaged bytes in sync."""
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile


def test_plugin_download_matches_current_source_and_documentation():
    root = Path(__file__).resolve().parents[1]
    plugin = root / "plugins/boniforce-credit-check"
    manifest = json.loads((plugin / "plugin.json").read_text())
    version = manifest["version"]
    filename = f"boniforce-credit-check-plugin-{version}.zip"
    download = f"https://github.com/Boniforce/boniforce-mcp/raw/refs/heads/main/releases/{filename}"
    for relative in ("README.md", "docs/CHATGPT_PLUGIN_INSTALL.md", "docs/CONNECTOR_PUBLIC_DOCS.md"):
        assert download in (root / relative).read_text(), relative

    with ZipFile(root / "releases" / filename) as archive:
        assert archive.testzip() is None
        for name in ("plugin.json", ".codex-plugin/plugin.json"):
            assert json.loads(archive.read(name))["version"] == version
        for name in archive.namelist():
            assert archive.read(name) == (plugin / name).read_bytes(), name
        assert "assets/boniforce-logo.png" in archive.namelist()

    checksums = root / "releases" / f"boniforce-credit-check-{version}.sha256"
    for line in checksums.read_text().splitlines():
        digest, name = line.split()
        assert hashlib.sha256((root / "releases" / name).read_bytes()).hexdigest() == digest


def test_packaged_skill_preserves_identity_and_charge_safeguards():
    import yaml

    root = Path(__file__).resolve().parents[1]
    plugin = root / "plugins/boniforce-credit-check"
    manifest = json.loads((plugin / "plugin.json").read_text())
    interface = manifest["extensions"]["com.openai"]["interface"]
    assert len(interface["shortDescription"]) <= 30
    skill = (plugin / "skills/boniforce-credit-check/SKILL.md").read_text()
    metadata = yaml.safe_load(skill.split("---", 2)[1])
    assert metadata["name"] == manifest["name"]
    assert "international" in metadata["description"].lower()
    for rule in (
        "international=true", "national_id", "address.country", "search_result_id",
        "company_name", "German benchmark", "branch_key", "processing",
        "Never automatically retry", "get_report(report_id)", "failed", "liquidation",
    ):
        assert rule in skill
    archive = f"boniforce-credit-check-skills-{manifest['version']}.zip"
    with ZipFile(root / "releases" / archive) as bundle:
        assert bundle.testzip() is None
        assert bundle.read("boniforce-credit-check/SKILL.md").decode() == skill
