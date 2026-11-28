"""
Setup script for M4 MCP Server with Claude Desktop.
Automatically configures Claude Desktop to use the M4 MCP server.
"""

import json
import os
import shutil
import sys
from pathlib import Path

from m4.config import get_active_backend


def _print(message: str) -> None:
    """Print, replacing characters that stdout cannot encode.

    A redirected stdout on Windows uses the ANSI code page (often cp1252),
    which has no emoji, so a plain print() would raise UnicodeEncodeError.
    """
    try:
        print(message)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        print(message.encode(encoding, errors="replace").decode(encoding))


def get_claude_config_path():
    """Get the Claude Desktop configuration file path."""
    home = Path.home()

    # macOS path
    claude_config = (
        home
        / "Library"
        / "Application Support"
        / "Claude"
        / "claude_desktop_config.json"
    )
    if claude_config.parent.exists():
        return claude_config

    # Windows MSIX installs virtualize the roaming directory. Prefer that
    # location even when a stale traditional config also exists.
    local_appdata = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    msix_configs = sorted(
        directory / "claude_desktop_config.json"
        for directory in (local_appdata / "Packages").glob(
            "Claude_*/LocalCache/Roaming/Claude"
        )
        if directory.is_dir()
    )
    existing_configs = [path for path in msix_configs if path.is_file()]
    candidates = existing_configs or msix_configs
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        paths = "\n".join(str(path) for path in candidates)
        raise FileNotFoundError(
            "Multiple Claude Desktop MSIX configuration locations found. "
            "Configure the intended installation manually; no file was changed:\n"
            f"{paths}"
        )

    # Traditional Windows install, including redirected roaming profiles.
    appdata = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    claude_config = appdata / "Claude" / "claude_desktop_config.json"
    if claude_config.parent.exists():
        return claude_config

    # Linux path
    claude_config = home / ".config" / "Claude" / "claude_desktop_config.json"
    if claude_config.parent.exists():
        return claude_config

    raise FileNotFoundError("Could not find Claude Desktop configuration directory")


def get_current_directory():
    """Get the current M4 project directory."""
    p = Path(__file__).resolve()

    # Try to find pyproject.toml
    search_p = p
    while search_p != search_p.parent:
        if (search_p / "pyproject.toml").exists():
            return search_p
        search_p = search_p.parent

    # If installed as package and no pyproject.toml found, use CWD
    return Path.cwd()


def get_python_path():
    """Get the Python executable path."""
    # Try to use the current virtual environment
    if "VIRTUAL_ENV" in os.environ:
        venv_python = Path(os.environ["VIRTUAL_ENV"]) / "bin" / "python"
        if venv_python.exists():
            return str(venv_python)

    # Fall back to system python
    return shutil.which("python") or shutil.which("python3") or "python"


def find_m4_data_dir(working_directory: Path) -> Path:
    """Find the actual m4_data directory by searching upward from working_directory."""
    cwd = working_directory.resolve()
    for path in [cwd, *cwd.parents]:
        data_dir = path / "m4_data"
        if data_dir.exists() and data_dir.is_dir():
            # Check for characteristic m4 data artifacts
            if (
                (data_dir / "config.json").exists()
                or (data_dir / "databases").exists()
                or (data_dir / "parquet").exists()
                or (data_dir / "datasets").exists()
                or (data_dir / "raw_files").exists()
            ):
                return data_dir
    # If not found, return the default location
    return working_directory / "m4_data"


def create_mcp_config(
    backend="duckdb",
    db_path=None,
    project_id=None,
    oauth2_enabled=False,
    oauth2_config=None,
):
    """Create MCP server configuration."""
    current_dir = get_current_directory()
    python_path = get_python_path()

    # Find the actual m4_data directory (may be in parent directory)
    m4_data_dir = find_m4_data_dir(current_dir)

    config = {
        "mcpServers": {
            "m4": {
                "command": python_path,
                "args": ["-m", "m4.mcp_server"],
                "cwd": str(current_dir),
                "env": {
                    # Backend is read from m4_data/config.json (set via `m4 backend`)
                    # Set M4_DATA_DIR to ensure server finds data in the correct location
                    "M4_DATA_DIR": str(m4_data_dir),
                },
            }
        }
    }

    # Add PYTHONPATH only if running from source (checked by presence of pyproject.toml)
    if (current_dir / "pyproject.toml").exists():
        config["mcpServers"]["m4"]["env"]["PYTHONPATH"] = str(current_dir / "src")

    # Add backend-specific environment variables
    if backend == "duckdb" and db_path:
        config["mcpServers"]["m4"]["env"]["M4_DB_PATH"] = db_path
    elif backend == "bigquery" and project_id:
        config["mcpServers"]["m4"]["env"]["M4_PROJECT_ID"] = project_id
        config["mcpServers"]["m4"]["env"]["GOOGLE_CLOUD_PROJECT"] = project_id

    # Add OAuth2 configuration if enabled
    if oauth2_enabled and oauth2_config:
        config["mcpServers"]["m4"]["env"].update(
            {
                "M4_OAUTH2_ENABLED": "true",
                "M4_OAUTH2_ISSUER_URL": oauth2_config.get("issuer_url", ""),
                "M4_OAUTH2_AUDIENCE": oauth2_config.get("audience", ""),
                "M4_OAUTH2_REQUIRED_SCOPES": oauth2_config.get(
                    "required_scopes", "read:mimic-data"
                ),
                "M4_OAUTH2_JWKS_URL": oauth2_config.get("jwks_url", ""),
            }
        )

        # Optional OAuth2 settings
        if oauth2_config.get("client_id"):
            config["mcpServers"]["m4"]["env"]["M4_OAUTH2_CLIENT_ID"] = oauth2_config[
                "client_id"
            ]
        if oauth2_config.get("rate_limit_requests"):
            config["mcpServers"]["m4"]["env"]["M4_OAUTH2_RATE_LIMIT_REQUESTS"] = str(
                oauth2_config["rate_limit_requests"]
            )

    return config


def setup_claude_desktop(
    backend="duckdb",
    db_path=None,
    project_id=None,
    oauth2_enabled=False,
    oauth2_config=None,
):
    """Setup Claude Desktop with M4 MCP server."""
    try:
        claude_config_path = get_claude_config_path()
        _print(f"Found Claude Desktop config at: {claude_config_path}")

        # Load existing config or create new one
        existing_config = {}
        if claude_config_path.exists() and claude_config_path.stat().st_size > 0:
            try:
                # Claude Desktop writes UTF-8; accept a BOM from editors like Notepad.
                with open(claude_config_path, encoding="utf-8-sig") as f:
                    existing_config = json.load(f)
                _print("Loaded existing Claude Desktop configuration")
            except json.JSONDecodeError:
                _print("Found corrupted config file, creating new configuration")
                existing_config = {}
        else:
            _print("Creating new Claude Desktop configuration")

        # Create MCP config
        mcp_config = create_mcp_config(
            backend, db_path, project_id, oauth2_enabled, oauth2_config
        )

        # Merge configurations
        if "mcpServers" not in existing_config:
            existing_config["mcpServers"] = {}

        existing_config["mcpServers"].update(mcp_config["mcpServers"])

        # Ensure directory exists
        claude_config_path.parent.mkdir(parents=True, exist_ok=True)

        # Write updated config
        with open(claude_config_path, "w", encoding="utf-8") as f:
            json.dump(existing_config, f, indent=2)

        _print("✅ Successfully configured Claude Desktop!")
        _print(f"📁 Config file: {claude_config_path}")

        active_backend = get_active_backend()
        _print(f"🔧 Backend: {active_backend} (use 'm4 backend' to switch)")

        if active_backend == "duckdb":
            db_path_display = (
                db_path or "default (m4_data/databases/mimic_iv_demo.duckdb)"
            )
            _print(f"💾 Database: {db_path_display}")
        elif active_backend == "bigquery":
            project_display = project_id or "physionet-data"
            _print(f"☁️  Project: {project_display}")

        if oauth2_enabled:
            _print("🔐 OAuth2 Authentication: Enabled")
            if oauth2_config:
                _print(
                    f"🔗 Issuer: {oauth2_config.get('issuer_url', 'Not configured')}"
                )
                _print(
                    f"👥 Audience: {oauth2_config.get('audience', 'Not configured')}"
                )
                _print(
                    f"🔑 Required Scopes: {oauth2_config.get('required_scopes', 'read:mimic-data')}"
                )
            _print("\n⚠️  Security Notice:")
            _print("   - OAuth2 authentication is now required for all API calls")
            _print("   - Ensure you have a valid access token with the required scopes")
            _print(
                "   - Set M4_OAUTH2_TOKEN environment variable with your Bearer token"
            )
        else:
            _print("🔓 OAuth2 Authentication: Disabled")

        _print("\n🔄 Please restart Claude Desktop to apply changes")

        return True

    except Exception as e:
        _print(f"❌ Error setting up Claude Desktop: {e}")
        return False


def main():
    """Main setup function."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Setup M4 MCP Server with Claude Desktop"
    )
    parser.add_argument(
        "--backend",
        choices=["duckdb", "bigquery"],
        default="duckdb",
        help="Backend to use (default: duckdb)",
    )
    parser.add_argument(
        "--db-path", help="Path to DuckDB database (for duckdb backend)"
    )
    parser.add_argument(
        "--project-id", help="Google Cloud project ID (for bigquery backend)"
    )
    parser.add_argument(
        "--enable-oauth2", action="store_true", help="Enable OAuth2 authentication"
    )
    parser.add_argument(
        "--oauth2-issuer", help="OAuth2 issuer URL (e.g., https://auth.example.com)"
    )
    parser.add_argument("--oauth2-audience", help="OAuth2 audience (e.g., m4-api)")
    parser.add_argument(
        "--oauth2-scopes",
        default="read:mimic-data",
        help="Required OAuth2 scopes (comma-separated)",
    )

    args = parser.parse_args()

    # Validate backend-specific arguments
    if args.backend in ("duckdb",) and args.project_id:
        _print("❌ Error: --project-id can only be used with --backend bigquery")
        exit(1)

    if args.backend == "bigquery" and args.db_path:
        _print("❌ Error: --db-path can only be used with --backend duckdb")
        exit(1)

    # Require project_id for BigQuery backend
    if args.backend == "bigquery" and not args.project_id:
        _print("❌ Error: --project-id is required when using --backend bigquery")
        exit(1)

    _print("🚀 Setting up M4 MCP Server with Claude Desktop...")
    _print(f"📊 Backend: {get_active_backend()} (from m4_data/config.json)")

    # Prepare OAuth2 configuration if enabled
    oauth2_config = None
    if args.enable_oauth2:
        if not args.oauth2_issuer or not args.oauth2_audience:
            _print(
                "❌ Error: --oauth2-issuer and --oauth2-audience are required when --enable-oauth2 is used"
            )
            exit(1)

        oauth2_config = {
            "issuer_url": args.oauth2_issuer,
            "audience": args.oauth2_audience,
            "required_scopes": args.oauth2_scopes,
        }

    success = setup_claude_desktop(
        backend=args.backend,
        db_path=args.db_path,
        project_id=args.project_id,
        oauth2_enabled=args.enable_oauth2,
        oauth2_config=oauth2_config,
    )

    if success:
        _print("\n🎉 Setup complete! You can now use M4 tools in Claude Desktop.")
        _print(
            "\n💡 Try asking Claude: 'What tools do you have available for MIMIC-IV data?'"
        )
    else:
        _print("\n💥 Setup failed. Please check the error messages above.")
        exit(1)


if __name__ == "__main__":
    main()
