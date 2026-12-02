"""Build a ready-to-use server on the synthetic fixtures (demo, tests, local run)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Optional

from .dataset import SAMPLE_DIR, load
from .external import ExternalLookups, FixtureCompanyData
from .inbox import FixtureMailbox
from .oauth import AuthServer, MockGoogleSignIn
from .security import ActivityLog
from .server import McpServer
from .tools import ToolContext

DEMO_ALLOWLIST = ("operator@example.com",)
DEMO_GOOGLE_CODES = {"google-code-operator": "operator@example.com",
                     "google-code-stranger": "stranger@example.com"}
DEMO_PROVIDER_KEY = "demo-provider-key-0001"  # fake, only ever used with the fixture provider


def build_demo_server(base_url: str = "https://mcp.example.com",
                      allowlist: Iterable[str] = DEMO_ALLOWLIST,
                      env: Optional[Dict[str, str]] = None,
                      clock: Optional[Callable[[], float]] = None,
                      sample_dir: Path = SAMPLE_DIR) -> McpServer:
    """Fixture dataset, fixture mailbox, one fixture provider, mock Google sign-in."""
    companies: Dict[str, Any] = json.loads((sample_dir / "lookups.json").read_text())
    lookups = ExternalLookups((FixtureCompanyData(companies),),
                              env={"COMPANY_DATA_API_KEY": DEMO_PROVIDER_KEY}
                              if env is None else env)
    ctx = ToolContext(load(sample_dir / "dataset.json"),
                      FixtureMailbox(sample_dir / "mailbox.json"), lookups)
    kwargs = {"clock": clock} if clock else {}
    auth = AuthServer(base_url, MockGoogleSignIn(DEMO_GOOGLE_CODES), allowlist, **kwargs)
    return McpServer(ctx, auth, ActivityLog())
