import json

from single_asset.experiment_registry import ExperimentRegistry


def test_registry_writes_running_and_completed_manifest(tmp_path):
    registry = ExperimentRegistry.start(
        tmp_path,
        parameters={"seed": 7, "policy": "lstm"},
        data_path=None,
        data_dates=("2020-01-01", "2024-01-01"),
    )
    running = json.loads(registry.path.read_text(encoding="utf-8"))
    assert running["status"] == "running"
    assert running["parameters"]["seed"] == 7
    assert running["dataset"]["date_start"] == "2020-01-01"

    registry.finish({"ic": 0.03, "pool_size": 4})
    completed = json.loads(registry.path.read_text(encoding="utf-8"))
    assert completed["status"] == "completed"
    assert completed["result"]["pool_size"] == 4
    assert completed["finished_at"] is not None


def test_registry_records_failure(tmp_path):
    registry = ExperimentRegistry.start(tmp_path, parameters={})
    registry.fail(RuntimeError("test failure"))
    manifest = json.loads(registry.path.read_text(encoding="utf-8"))
    assert manifest["status"] == "failed"
    assert "test failure" in manifest["error"]
