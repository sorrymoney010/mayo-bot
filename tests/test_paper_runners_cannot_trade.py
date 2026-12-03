"""The paper strategy runners must stay incapable of trading: no exchange gateway, no order calls,
no key/.env access. This is the guarantee that running them beside the live bot can never double-trade."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ["src/dublin_bot/trend6.py", "src/dublin_bot/capit24.py", "src/dublin_bot/capit24l.py",
         "scripts/trend6_paper.py", "scripts/capit_paper.py", "scripts/capit24l_paper.py"]
FORBIDDEN_MODULE_PARTS = ("gateway", "engine", "config", "golive", "notify", "dashboard", "dotenv")
FORBIDDEN_CALLS = {"buy_notional", "close_position", "add_order", "cancel_order", "cancel_orders",
                   "_signed", "build_gateway", "getenv"}


def test_paper_runners_have_no_trading_or_key_access():
    for rel in FILES:
        tree = ast.parse((ROOT / rel).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [node.module or ""]
            else:
                mods = []
            for m in mods:
                assert not any(p in m.lower() for p in FORBIDDEN_MODULE_PARTS), f"{rel} imports {m}"
            if isinstance(node, ast.Call):
                f = node.func
                name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                assert name not in FORBIDDEN_CALLS, f"{rel} calls {name}()"
