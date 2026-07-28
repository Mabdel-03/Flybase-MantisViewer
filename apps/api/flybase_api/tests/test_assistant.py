"""Focused tests for the grounded assistant tool surface."""

from __future__ import annotations


def _dataset(client) -> str:
    response = client.post(
        "/api/datasets/register",
        json={
            "name": "Tiny atlas",
            "organism": "drosophila",
            "assay": "single_cell_rna",
            "viewer_h5ad_path": "/tmp/tiny-viewer.h5ad",
            "n_obs": 42,
            "n_vars": 17,
            "obs_columns": ["cell_type", "tissue"],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["dataset_id"]


def test_assistant_lists_datasets_and_returns_tool_trace(client):
    dataset_id = _dataset(client)

    response = client.post("/api/assistant/chat", json={"message": "What datasets are available?"})

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["tool_calls"][0]["name"] == "list_datasets"
    assert payload["tool_calls"][0]["result"]["datasets"][0]["dataset_id"] == dataset_id
    assert "Tiny atlas" in payload["answer"]


def test_assistant_inspects_dataset_profile(client):
    dataset_id = _dataset(client)

    response = client.post(
        "/api/assistant/chat",
        json={"message": "Show me the metadata profile", "dataset_id": dataset_id},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["tool_calls"][0]["name"] == "inspect_dataset"
    assert payload["tool_calls"][0]["result"]["obs_columns"] == ["cell_type", "tissue"]


def test_assistant_does_not_cross_project_boundaries(client):
    dataset_id = _dataset(client)

    response = client.post(
        "/api/assistant/chat",
        headers={"X-Flybase-Project": "proj_other"},
        json={"message": "Show me the profile", "dataset_id": dataset_id},
    )

    assert response.status_code == 404


def test_gene_bags_are_reusable_and_project_scoped(client):
    dataset_id = _dataset(client)
    response = client.post(
        "/api/bags",
        json={
            "name": "Neural markers",
            "description": "Candidate neuronal markers",
            "genes": ["repo", "elav", "repo"],
            "dataset_id": dataset_id,
            "source": "manual",
        },
    )

    assert response.status_code == 200, response.text
    bag = response.json()
    assert bag["genes"] == ["repo", "elav"]
    listed = client.get(f"/api/bags?dataset_id={dataset_id}")
    assert listed.status_code == 200
    assert listed.json()[0]["gene_bag_id"] == bag["gene_bag_id"]
