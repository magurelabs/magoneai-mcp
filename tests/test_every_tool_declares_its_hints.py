"""Every registered tool declares the hints a client acts on.

`scripts/tool_contract_lint.py` checks the same three hints, statically: it
reads the `ToolAnnotations(...)` written in the decorator. A tool whose
annotations are built anywhere else, a shared constant or a helper, is one the
linter cannot read. This checks what each server actually registered, which is
what a client sees in `tools/list`.

- `readOnlyHint` is what `MCP_READ_ONLY` keys on.
- `destructiveHint` tells a client the tool removes or overwrites.
- `openWorldHint` tells a client whether the tool reaches anything beyond the
  connected account: the public internet, or a recipient it sends to. The
  specification defaults it to true, so a client that limits open-world calls
  counts every undeclared tool against that limit, a read of the user's own
  data included.

Each must be a choice made per tool, so an omitted one fails here rather than
defaulting either way unseen. `idempotentHint` is not required: it means
something only for a tool that is not read-only, and its default, false, is
the safe side.
"""

import importlib
from pathlib import Path

import pytest

pytestmark = pytest.mark.requires_connectors

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGES = sorted(
    p.name for p in (REPO_ROOT / "connectors").iterdir() if (p / "server.py").exists()
)

REQUIRED = ("read_only_hint", "destructive_hint", "open_world_hint")


def test_there_are_connectors_to_check():
    """A glob that matches nothing makes every test below vacuously pass."""
    assert len(PACKAGES) >= 20, f"expected at least 20 connectors, found {len(PACKAGES)}"


@pytest.mark.parametrize("package", PACKAGES)
def test_every_tool_declares_its_hints(package):
    module = importlib.import_module(f"connectors.{package}.server")
    tools = module.server.mcp._tool_manager._tools
    assert tools, f"{package} registers no tools"
    gaps = []
    for name, tool in sorted(tools.items()):
        annotations = tool.annotations
        missing = (
            REQUIRED
            if annotations is None
            else [h for h in REQUIRED if getattr(annotations, h) is None]
        )
        if missing:
            gaps.append(f"{name}: {', '.join(missing)}")
    assert not gaps, f"{package} tools without a hint:\n" + "\n".join(gaps)
