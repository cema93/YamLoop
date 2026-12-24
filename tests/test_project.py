import ast
from pathlib import Path

import yaml


def test_python_scripts_parse(project_root):
    for name in ("sync.py", "suggestarr_history.py", "alias_sync.py"):
        source = (project_root / name).read_text(encoding="utf-8")
        ast.parse(source, filename=name)


def test_compose_file_structure(project_root):
    data = yaml.safe_load((project_root / "compose.yml").read_text(encoding="utf-8"))
    services = data["services"]
    assert "yamtrack-sync" in services
    assert "title-aliases" in services
    assert services["yamtrack-sync"]["volumes"][0].startswith("./sync.py:")
    assert services["title-aliases"]["volumes"][0].startswith("./alias_sync.py:")
    assert services["suggestarr-history"]["volumes"][0].startswith("./suggestarr_history.py:")
    assert "redis_data" in data["volumes"]
    ports = {port.split(":")[0] for service in services.values() for port in service.get("ports", [])}
    assert {"8097", "8001", "7878", "8989", "8080", "5000"} <= ports


def test_dependabot_covers_actions_pip_and_compose(project_root):
    data = yaml.safe_load((project_root / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    ecosystems = {item["package-ecosystem"] for item in data["updates"]}
    assert ecosystems == {"github-actions", "pip", "docker-compose"}
    assert (project_root / "compose.yml").is_file()


def test_workflow_runs_on_push_and_pull_request(project_root):
    workflow = yaml.safe_load(
        (project_root / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    )
    # PyYAML 1.1 treats the key `on` as boolean True.
    triggers = workflow.get("on", workflow.get(True))
    assert "push" in triggers
    assert "pull_request" in triggers
    steps = workflow["jobs"]["test"]["steps"]
    commands = " ".join(step.get("run", "") for step in steps)
    assert "pytest" in commands
    assert "docker compose" in commands
