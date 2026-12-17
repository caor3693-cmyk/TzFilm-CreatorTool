"""Machine-checked module boundaries for the local creator dashboard."""

import ast
import os
import re
import shutil
import subprocess
import unittest
from importlib.util import resolve_name
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def sources():
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in
                   {"__pycache__", "data", "node_modules", "tests", "venv"}]
        for name in files:
            if name.endswith(".py"):
                yield Path(folder, name)


def module_name(path):
    parts = path.relative_to(ROOT).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


FILES = {module_name(path): path for path in sources()}
MODULES = {module: ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 9))
           for module, path in FILES.items()}


def local_dependencies(tree, module, package, modules):
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = resolve_name("." * node.level + base, package)
            for alias in node.names:
                child = f"{base}.{alias.name}"
                if child in modules:
                    names.add(child)
                elif base != module:
                    names.add(base)
    return names & modules


def imports(tree):
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    return names


class ArchitectureTest(unittest.TestCase):
    def test_documented_offline_tests_match_ci(self):
        workflow = (ROOT / ".github/workflows/offline.yml").read_text(encoding="utf-8")
        guide = (ROOT / "docs/architecture.md").read_text(encoding="utf-8")
        section = guide.split("## 验证入口", 1)[1].split("\n## ", 1)[0]
        pattern = r"\btests/[\w.-]+\.(?:py|mjs)\b"
        expected = set(re.findall(pattern, workflow))
        self.assertTrue(expected)
        self.assertEqual(set(re.findall(pattern, section)), expected)
        for script in expected:
            self.assertTrue((ROOT / script).is_file(), script)


    def test_local_modules_are_acyclic(self):
        graph = {}
        for module, tree in MODULES.items():
            package = module if FILES[module].name == "__init__.py" else module.rpartition(".")[0]
            graph[module] = local_dependencies(tree, module, package, MODULES.keys())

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

    def test_package_import_edges(self):
        tree = ast.parse("from . import cache\nfrom ..rules import label\nimport server as entry\n")
        modules = {"work.views", "work.views.cache", "work.rules", "server"}
        for source in ("work.views", "work.views.report"):
            with self.subTest(source=source):
                self.assertEqual(local_dependencies(tree, source, "work.views", modules),
                                 {"work.views.cache", "work.rules", "server"})

    def test_domain_and_http_do_not_import_platform_or_database_adapters(self):
        io_modules = {"ctypes", "http", "os", "pathlib", "socket", "sqlite3", "subprocess", "urllib"}
        self.assertFalse(imports(MODULES["demo_samples"]) & (io_modules | (MODULES.keys() - {"input_values"})))
        comment_imports = imports(MODULES["comment_analysis"])
        self.assertFalse(comment_imports & (io_modules | MODULES.keys()))
        for module, allowed in {
            "audience_metrics": {"comment_analysis", "input_values"},
            "video_discussion": {"comment_analysis", "input_values", "work_references"},
        }.items():
            self.assertFalse(imports(MODULES[module]) & (io_modules | (MODULES.keys() - allowed)), module)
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

    def test_persistent_records_use_their_owner(self):
        owners = {
            "search_cache": "research_cache", "vid_cache": "research_cache",
            "vid_ai": "research_cache", "cm_cache": "research_cache", "transcripts": "research_cache",
            "vc_snapshots": "comment_snapshots", "vc_ai": "comment_snapshots",
            "ideas": "idea_library", "searches": "idea_library",
        }
        tables = re.compile(r'\b(from|join|into|update)\s+["`\[]?(\w+)', re.IGNORECASE)
        report_write = re.compile(r'\b(?:into|update|delete\s+from)\s+an_reports\b', re.IGNORECASE)
        for module, tree in MODULES.items():
            if module == "storage":
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                    continue
                for verb, table in tables.findall(node.value.lower()):
                    if table == "transcripts" and module == "idea_library" and verb == "join":
                        continue
                    if table in owners:
                        self.assertEqual(module, owners[table], f"{module}:{node.lineno} bypasses {owners[table]}")
                if report_write.search(node.value):
                    self.assertEqual(module, "analysis_jobs", f"{module}:{node.lineno} writes report state")

    def test_platform_requests_use_the_platform_views(self):
        for path in (ROOT / "static").rglob("*.js"):
            if path.name == "platforms.js":
                continue
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("/api/opencli", source, path.name)
            self.assertNotIn("/api/xhs/", source, path.name)

    def test_javascript_syntax(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is required for JavaScript syntax checks")
        scripts = sorted([*ROOT.glob("opencli_*.mjs"), *(ROOT / "static").rglob("*.js")])
        for script in scripts:
            with self.subTest(script=script.name):
                check = subprocess.run([node, "--check", str(script)], capture_output=True, timeout=15)
                self.assertEqual(check.returncode, 0, check.stderr.decode("utf-8", errors="replace"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
