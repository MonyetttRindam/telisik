from app.core.config import get_settings
from app.sandbox.base import SandboxRunner
from app.sandbox.e2b_runner import E2BSandboxRunner
from app.sandbox.local_runner import LocalSubprocessRunner


def create_sandbox_runner(provider: str | None = None) -> SandboxRunner:
    """Factory sandbox: E2B untuk production/demo atau local subprocess untuk dev offline."""
    settings = get_settings()
    active_provider = (provider or settings.sandbox_provider).lower()

    if active_provider == "e2b":
        return E2BSandboxRunner(api_key=settings.e2b_api_key)
    if active_provider == "local":
        return LocalSubprocessRunner()

    raise ValueError(
        f"Provider sandbox '{active_provider}' tidak dikenali. Pilih 'e2b' atau 'local'."
    )
