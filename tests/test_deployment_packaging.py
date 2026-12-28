"""Automated verification tests for deployment packaging (TASK-PROD-001D / Fix F-DEPLOY-01)."""

from __future__ import annotations

from pathlib import Path
import yaml


def test_dockerfile_structure_and_instructions() -> None:
    """Verify Dockerfile contains production-grade multi-stage setup and healthchecks."""
    dockerfile = Path("Dockerfile")
    assert dockerfile.exists(), "Dockerfile must exist at repository root"
    content = dockerfile.read_text(encoding="utf-8")

    assert "FROM python:3.14-slim" in content
    assert "HEALTHCHECK" in content
    assert "ENTRYPOINT" in content
    assert "EXPOSE 8501 8000" in content
    assert "COPY api ./api" in content
    assert "COPY dashboard.py" in content
    assert "CMD [\"start\"]" in content
    assert "foundation image ready" not in content, "Dockerfile must not be a Phase-0 placeholder"


def test_entrypoint_script_contract() -> None:
    """Verify entrypoint.sh supports switching between dashboard and api modes."""
    entrypoint = Path("entrypoint.sh")
    assert entrypoint.exists(), "entrypoint.sh must exist"
    content = entrypoint.read_text(encoding="utf-8")

    assert "#!/bin/sh" in content
    assert "APP_MODE" in content
    assert "uvicorn api.app:app" in content
    assert "streamlit run dashboard.py" in content


def test_docker_compose_validity_and_services() -> None:
    """Verify docker-compose.yml defines both api and dashboard services."""
    compose_path = Path("docker-compose.yml")
    assert compose_path.exists(), "docker-compose.yml must exist"
    data = yaml.safe_load(compose_path.read_text(encoding="utf-8"))

    assert "services" in data
    services = data["services"]
    assert "api" in services
    assert "dashboard" in services

    api_service = services["api"]
    dash_service = services["dashboard"]

    assert "8000:8000" in api_service.get("ports", [])
    assert "8501:8501" in dash_service.get("ports", [])
    assert "healthcheck" in api_service
    assert "healthcheck" in dash_service
