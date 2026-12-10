"""Machine-checked module boundaries for the local creator dashboard."""

import ast
import re
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MODULES = {path.stem: ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 9))
           for path in ROOT.glob("*.py")}


def imports(tree):
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    return names


class ArchitectureTest(unittest.TestCase):
    def test_local_modules_are_acyclic(self):
        graph = {module: imports(tree) & MODULES.keys() for module, tree in MODULES.items()}
        seen = set()

        def visit(module, chain):
            if module in chain:
                self.fail("Circular import: " + " -> ".join((*chain, module)))
            if module in seen:
                return
            for dependency in sorted(graph[module]):
                visit(dependency, (*chain, module))
            seen.add(module)

        for module in sorted(graph):
            if module != "server":
                self.assertNotIn("server", graph[module], f"{module} must not import the application entry point")
            visit(module, ())

    def test_domain_and_http_do_not_import_platform_or_database_adapters(self):
        io_modules = {"ctypes", "http", "os", "pathlib", "socket", "sqlite3", "subprocess", "urllib"}
        self.assertFalse(imports(MODULES["demo_samples"]) & (io_modules | (MODULES.keys() - {"input_values"})))
        comment_imports = imports(MODULES["comment_analysis"])
        self.assertFalse(comment_imports & (io_modules | MODULES.keys()))
        self.assertEqual(imports(MODULES["audience_metrics"]) & MODULES.keys(), {"comment_analysis", "input_values"})
        for module in ("dashboard_http", "analysis_jobs"):
            self.assertFalse(imports(MODULES[module]) & MODULES.keys(), module)

    def test_storage_and_account_state_have_one_owner(self):
        state_prefixes = ("opencli:", "xhs:comments:", "xhs:sync:", "xhs:reply:", "xhs:followers:", "xhs:seen:", "xhs:follow:")
        for module, tree in MODULES.items():
            with self.subTest(module=module):
                for node in ast.walk(tree):
                    if module != "storage":
                        self.assertFalse(
                            isinstance(node, ast.Attribute) and node.attr == "_connection",
                            f"{module} accesses the private connection instead of Store",
                        )
                        self.assertFalse(
                            isinstance(node, ast.Attribute) and node.attr == "connect"
                            and isinstance(node.value, ast.Name) and node.value.id == "sqlite3",
                            f"{module} opens SQLite directly",
                        )
                        self.assertFalse(
                            isinstance(node, ast.ImportFrom) and node.module == "sqlite3"
                            and any(alias.name == "connect" for alias in node.names),
                            f"{module} imports the SQLite connection constructor",
                        )
                    if module != "platform_accounts":
                        self.assertFalse(
                            isinstance(node, ast.Constant) and isinstance(node.value, str)
                            and node.value.startswith(state_prefixes),
                            f"{module} defines platform state keys",
                        )

    def test_research_cache_tables_have_one_owner(self):
        tables = {"search_cache", "vid_cache", "vid_ai", "cm_cache"}
        for module, tree in MODULES.items():
            if module in ("research_cache", "storage"):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    words = set(re.findall(r"\b\w+\b", node.value.lower()))
                    self.assertFalse(words & tables, f"{module} bypasses ResearchCache")

    def test_platform_requests_use_the_platform_views(self):
        for path in (ROOT / "static").glob("*.js"):
            if path.name == "platforms.js":
                continue
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("/api/opencli", source, path.name)
            self.assertNotIn("/api/xhs/", source, path.name)

    def test_javascript_syntax(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is required for JavaScript syntax checks")
        scripts = sorted([*ROOT.glob("opencli_*.mjs"), *(ROOT / "static").glob("*.js")])
        for script in scripts:
            with self.subTest(script=script.name):
                check = subprocess.run([node, "--check", str(script)], capture_output=True, timeout=15)
                self.assertEqual(check.returncode, 0, check.stderr.decode("utf-8", errors="replace"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
