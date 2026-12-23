"""Static checks on the repo-root docker-compose.yml itself (not the
running stack) guarding the machine-independence requirements in
docs/DEVELOPMENT_PLAN.md: the bundled `ollama` service must stay
opt-in, must never hardcode a development machine's absolute path or
force a dependency on itself for services that don't want it, and must
not publish its API outside the Docker network by default.

No Docker daemon is required -- this only parses the committed YAML.
"""
from pathlib import Path

import yaml

COMPOSE_PATH = Path(__file__).resolve().parents[2] / "docker-compose.yml"


def _load_compose() -> dict:
    with COMPOSE_PATH.open() as f:
        return yaml.safe_load(f)


def test_ollama_service_is_gated_behind_an_opt_in_profile():
    compose = _load_compose()
    ollama = compose["services"]["ollama"]
    assert ollama.get("profiles") == ["local-llm"], (
        "the bundled ollama service must require `--profile local-llm` to start, "
        "so choosing a different provider never requires running it"
    )


def test_api_and_worker_do_not_depend_on_ollama():
    compose = _load_compose()
    for service_name in ("api", "worker"):
        depends_on = compose["services"][service_name].get("depends_on", {})
        assert "ollama" not in depends_on, (
            f"{service_name} must not force-start the profiled ollama service via depends_on"
        )


def test_ollama_model_storage_path_is_configurable_not_hardcoded():
    compose = _load_compose()
    volumes = compose["services"]["ollama"]["volumes"]
    assert any("REPOMIND_OLLAMA_MODELS_DIR" in v for v in volumes), (
        "model storage location must be driven by REPOMIND_OLLAMA_MODELS_DIR, not fixed in compose"
    )
    for v in volumes:
        assert "/local/mnt/workspace" not in v and "/usr2/" not in v, (
            "the committed compose file must not hardcode this development machine's paths"
        )


def test_ollama_port_is_not_published_to_the_host_by_default():
    compose = _load_compose()
    assert "ports" not in compose["services"]["ollama"], (
        "11434 must not be exposed on the host by default; it should only be reachable "
        "from other containers on the compose network"
    )


def test_ollama_has_a_healthcheck():
    compose = _load_compose()
    assert "healthcheck" in compose["services"]["ollama"]


def test_db_data_volume_is_untouched_by_the_ollama_addition():
    compose = _load_compose()
    assert "db-data" in compose["volumes"]
    assert compose["services"]["db"]["volumes"] == ["db-data:/var/lib/postgresql/data"]
