"""Launch an add-on dashboard in exactly the assigned HERMES_HOME."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys


_GATEWAY_LIFECYCLE_PATHS = frozenset({
    "/api/gateway/start", "/api/gateway/stop", "/api/gateway/restart",
})


def install_gateway_lifecycle_guard(app) -> None:
    """Refuse dashboard lifecycle controls; run.sh owns the fixed gateway slots."""
    @app.middleware("http")
    async def reject_gateway_lifecycle(request, call_next):
        if request.method == "POST" and request.url.path in _GATEWAY_LIFECYCLE_PATHS:
            from fastapi.responses import JSONResponse

            return JSONResponse(status_code=409, content={"detail": (
                "Home Assistant owns gateway lifecycle in this add-on. "
                "Use the Home Assistant add-on Start/Stop/Restart controls instead."
            )})
        return await call_next(request)

    # Keep upstream authentication and Host checks outside this refusal.
    app.user_middleware.append(app.user_middleware.pop(0))


def _install_managed_dashboard_auth(helpers, protected: dict[str, str]) -> None:
    """Expose add-on credentials only while bundled auth providers register."""
    from hermes_cli import env_loader, plugins

    auth_keys = (*helpers._AUTH_ENV_KEYS, helpers._AUTH_PASSWORD_ENV)
    original_load = env_loader.load_hermes_dotenv
    original_discover = plugins.discover_plugins
    discovery_depth = 0

    def scrub_auth_environment() -> None:
        for key in auth_keys:
            os.environ.pop(key, None)

    def load_for_current_phase(*args, **kwargs):
        try:
            return original_load(*args, **kwargs)
        finally:
            if discovery_depth:
                helpers._reapply_protected(protected)
            else:
                scrub_auth_environment()

    def discover_with_managed_auth(*args, **kwargs):
        nonlocal discovery_depth
        discovery_depth += 1
        helpers._reapply_protected(protected)
        try:
            return original_discover(*args, **kwargs)
        finally:
            discovery_depth -= 1
            if not discovery_depth:
                scrub_auth_environment()

    env_loader.load_hermes_dotenv = load_for_current_phase
    plugins.discover_plugins = discover_with_managed_auth
    scrub_auth_environment()


def main() -> None:
    script = Path(__file__).absolute()
    installed = script.with_name("hermes-gateway-launcher.py")
    gateway_script = installed if installed.is_file() else script.with_name("gateway-launcher.py")
    spec = importlib.util.spec_from_file_location("hermes_addon_gateway_helpers", gateway_script)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load gateway launcher helpers from {gateway_script}")
    helpers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helpers)

    sys.argv[0] = str(script)
    if sys.argv[1:2] != ["dashboard"]:
        sys.argv.insert(1, "dashboard")
    if "--isolated" not in sys.argv[1:]:
        sys.argv.append("--isolated")
    helpers._activate_pm_dependencies()
    protected = {}
    helpers._capture_auth_values(protected)
    if protected:
        _install_managed_dashboard_auth(helpers, protected)
    hermes_main = helpers._import_fixed_profile_main()
    from hermes_cli.web_server import app

    install_gateway_lifecycle_guard(app)
    hermes_main()


if __name__ == "__main__":
    main()
