"""Typed synchronous Python SDK for OptiForge Enterprise EPM, IBP & APS Platform."""

from __future__ import annotations

from typing import Any

import httpx


class OptiForgeAPIError(RuntimeError):
    """Raised when OptiForge REST API responds with 4xx/5xx error."""

    def __init__(self, status_code: int, message: str, payload: Any = None) -> None:
        self.status_code = status_code
        self.payload = payload
        super().__init__(f"HTTP {status_code}: {message}")


class OptiForgeClient:
    """Ergonomic Python client mirroring enterprise EPM/IBP/APS Python SDKs."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8095",
        *,
        api_token: str = "",
        workspace_id: str = "default",
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.workspace_id = workspace_id
        headers: dict[str, str] = {"X-Workspace-Id": workspace_id}
        if api_token:
            headers["Authorization"] = f"Bearer {api_token}"
        self._client = httpx.Client(base_url=self.base_url, headers=headers, timeout=timeout)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> OptiForgeClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _req(self, method: str, path: str, **kwargs: Any) -> Any:
        resp = self._client.request(method, path, **kwargs)
        if resp.status_code >= 400:
            detail = resp.text
            try:
                body = resp.json()
                detail = body.get("message") or body.get("detail") or detail
            except ValueError:
                body = resp.text
            raise OptiForgeAPIError(resp.status_code, str(detail), payload=body)
        if "application/json" in resp.headers.get("content-type", ""):
            return resp.json()
        return resp.text

    # --- Health & Telemetry ---
    def health(self) -> dict[str, Any]:
        return self._req("GET", "/api/health")

    def diagnostics(self) -> dict[str, Any]:
        return self._req("GET", "/api/system/diagnostics")

    # --- APS Scheduling & Supply Chain ---
    def list_datasets(self) -> list[dict[str, Any]]:
        return self._req("GET", "/api/datasets")

    def get_dataset(self, dataset_id: str) -> dict[str, Any]:
        return self._req("GET", f"/api/datasets/{dataset_id}")

    def optimize(
        self,
        dataset_id: str,
        *,
        method: str = "neuro_alns",
        time_limit_sec: float = 2.0,
        workers: int = 2,
    ) -> dict[str, Any]:
        return self._req(
            "POST",
            "/api/optimize",
            json={
                "dataset_id": dataset_id,
                "method": method,
                "time_limit_sec": time_limit_sec,
                "workers": workers,
            },
        )

    def manual_gantt_adjust(
        self, dataset_id: str, moves: list[dict[str, Any]], *, run_id: str | None = None
    ) -> dict[str, Any]:
        return self._req(
            "POST",
            f"/api/schedule/{dataset_id}/manual-adjust",
            json={"run_id": run_id, "moves": moves},
        )

    def sync_aps_to_fpa(
        self,
        dataset_id: str,
        *,
        target_cube_id: str | None = None,
        revenue_per_order: float = 125_000.0,
    ) -> dict[str, Any]:
        return self._req(
            "POST",
            f"/api/schedule/{dataset_id}/sync-to-fpa",
            json={
                "target_cube_id": target_cube_id,
                "revenue_per_order": revenue_per_order,
            },
        )

    # --- N-D Hypercubes ---
    def list_hypercubes(self) -> list[dict[str, Any]]:
        return self._req("GET", "/api/hypercubes")

    def solve_hypercube(self, cube: dict[str, Any]) -> dict[str, Any]:
        return self._req("POST", "/api/hypercubes/solve", json=cube)

    def save_hypercube(self, cube: dict[str, Any], *, solve_now: bool = True) -> dict[str, Any]:
        return self._req("POST", f"/api/hypercubes?solve_now={str(solve_now).lower()}", json=cube)

    # --- Universal Models, Analytics & Rollback ---
    def save_universal_model(
        self, model: dict[str, Any], *, solve_now: bool = True
    ) -> dict[str, Any]:
        return self._req(
            "POST", f"/api/universal/models?solve_now={str(solve_now).lower()}", json=model
        )

    def tornado_sensitivity(
        self, model: dict[str, Any], *, pct_swing: float = 20.0
    ) -> dict[str, Any]:
        return self._req(
            "POST",
            "/api/universal/sensitivity",
            json={"model": model, "pct_swing": pct_swing},
        )

    def monte_carlo_var(self, model: dict[str, Any], *, simulations: int = 50) -> dict[str, Any]:
        return self._req(
            "POST",
            "/api/universal/montecarlo",
            json={"model": model, "simulations": simulations},
        )

    def restore_scenario(self, model_id: str, scenario_id: str) -> dict[str, Any]:
        return self._req(
            "POST", f"/api/universal/models/{model_id}/scenarios/{scenario_id}/restore"
        )

    # --- UX Processes & Service API Keys ---
    def run_process(self, process_id: str) -> dict[str, Any]:
        return self._req("POST", f"/api/ux/processes/{process_id}/run")

    def create_api_key(self, name: str, *, role: str = "analyst") -> dict[str, Any]:
        return self._req("POST", "/api/auth/api-keys", json={"name": name, "role": role})
