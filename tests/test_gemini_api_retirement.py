"""U8 regression guard: the Gemini Developer API stays retired.

Offline and read-only. Scans active production paths (``engines/``, ``newsroom/``, ``headshots/``,
``tools/``, ``pipeline/``, ``server/``, ``db/``, ``personality/``) for active Gemini Developer API
keys/seams/model ids, checks the Go transport boundary (the only ``genai.Client`` is the OpenCode Go
client, including through import aliases), and the active env docs, and proves the Antigravity
``gemini-4-*`` subscription tooling was not removed. Synthetic fixture trees prove the scanner fails
on each injected forbidden token, aliased client import and paid model id.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

ACTIVE_PATHS = (
    "engines",
    "newsroom",
    "headshots",
    "tools",
    "pipeline",
    "server",
    "db",
    "personality",
)

SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".pytest_cache", ".mypy_cache", ".ruff_cache"}

# Active code may import the Go SDK's types and check `isinstance(..., genai.Client)`; constructing a
# `google.genai.Client` is allowed only by go_transport.go_client (D1). `from google import genai` /
# `import google.genai` module imports stay limited to those two existing files.
GENAI_MODULE_IMPORT_FILES = {
    "newsroom/tool_loop/go_transport.py",
    "newsroom/social_writer.py",
}
DIRECT_CLIENT_IMPORT_FILES = {"newsroom/tool_loop/go_transport.py"}

# Forbidden active references. Keep these narrow and semantic: Gemini 4 and Gemini Helium
# Antigravity subscription ids (gemini-4-*, gemini-helium*, JR 2026-12-18, D58) and the
# nano-banana-3 Antigravity provenance label are deliberately allowed.
FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("api_key", re.compile(r"\b(?:GEMINI_API_KEY|GOOGLE_API_KEY)\b")),
    (
        "paid_model",
        re.compile(r"\bgemini-(?!4-|helium)(?!family\b)[0-9a-z]|\bimagen-|\bnano-banana-2", re.IGNORECASE),
    ),
    (
        "seam",
        re.compile(r"\bcall_gemini\b|\bGeminiText\b|\bgemini_client\b|\bgemini_loop\b"),
    ),
    (
        "provider_gemini",
        re.compile(r"\bprovider\s*(?:=|==|:)\s*['\"]?gemini\b", re.IGNORECASE),
    ),
)

KEY_PATTERN = FORBIDDEN_PATTERNS[0][1]


def _char_col(line: str, byte_col: int) -> int:
    """Translate an AST UTF-8 byte column offset to a character column in ``line``."""
    if byte_col <= 0:
        return 0
    return len(line.encode("utf-8")[:byte_col].decode("utf-8", errors="ignore"))


def _protected_line_spans(text: str) -> dict[int, list[tuple[int, int]]]:
    """Comment and docstring character spans per 1-based line.

    ``provider="gemini"`` is allowed only inside comments or docstrings (the refusal notes); an
    active code line or a non-docstring string literal is a violation even when its text contains
    the words "retired", "refused" or "reject".
    """
    spans: dict[int, list[tuple[int, int]]] = {}

    def add(lineno: int, start: int, end: int) -> None:
        spans.setdefault(lineno, []).append((start, end))

    try:
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        for tok in tokens:
            if tok.type == tokenize.COMMENT:
                add(tok.start[0], tok.start[1], max(tok.start[1], tok.end[1]))
    except (tokenize.TokenError, IndentationError, SyntaxError, ValueError):
        pass

    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return spans
    lines = text.splitlines()
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", [])
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            docstrings.add(id(body[0].value))
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) in docstrings):
            continue
        start_line = getattr(node, "lineno", None)
        end_line = getattr(node, "end_lineno", None)
        if not start_line or not end_line:
            continue
        for lineno in range(start_line, end_line + 1):
            line = lines[lineno - 1] if lineno - 1 < len(lines) else ""
            start = _char_col(line, node.col_offset) if lineno == start_line else 0
            end = _char_col(line, node.end_col_offset) if lineno == end_line else len(line)
            add(lineno, start, end)
    return spans


def _is_allowed(
    rel: str,
    category: str,
    line: str,
    lineno: int = 0,
    match_start: int = 0,
    match_end: int = 0,
    protected: dict[int, list[tuple[int, int]]] | None = None,
) -> bool:
    """Narrow, token-checked allowlist for the known legitimate active-tree matches."""
    if rel == "tools/offseason_check/scratch.py" and category == "api_key":
        # Defensive child-env secret scrub only; never an API reader.
        return "_STRIP_ENV" in line
    if rel == "headshots/portraits/season_backends.py" and category == "paid_model":
        # Seasonal portrait route refusal constants (SEASONAL_PORTRAIT_PLAN, owned by another
        # session): exact line only, never a keyword test.
        return line.strip() == '"nano-banana-2", "gemini-nano-banana-2.1", "gemini-nano-banana",'
    if category == "provider_gemini" and protected:
        # Explicit refusal/retirement docstrings and comments only, block by token span.
        return any(start <= match_start and match_end <= end for start, end in protected.get(lineno, ()))
    return False


def scan_text(text: str, rel: str = "<memory>") -> list[tuple[str, int, str, str, str]]:
    """Return ``(rel, line_no, category, matched, line)`` for every forbidden active reference."""
    violations: list[tuple[str, int, str, str, str]] = []
    protected = _protected_line_spans(text)
    for lineno, line in enumerate(text.splitlines(), 1):
        for category, pattern in FORBIDDEN_PATTERNS:
            for match in pattern.finditer(line):
                if _is_allowed(
                    rel, category, line, lineno, match.start(), match.end(), protected
                ):
                    continue
                violations.append((rel, lineno, category, match.group(0), line.strip()))
    return violations


def _iter_text_files(root: Path, paths: tuple[str, ...] = ACTIVE_PATHS):
    for base in paths:
        directory = root / base
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*")):
            if not path.is_file():
                continue
            rel_parts = path.relative_to(root).parts
            if any(part in SKIP_DIRS for part in rel_parts):
                continue
            # Git-ignored database dumps keep historical Gemini rows as past data (Q5); not active code.
            if rel_parts[:2] == ("db", "backups"):
                continue
            if path.suffix in {".pyc", ".so", ".dylib", ".dll", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".zip", ".gz", ".db", ".sqlite", ".pkl", ".npy", ".pt", ".safetensors", ".bin"}:
                continue
            try:
                raw = path.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:8192]:
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            yield path, path.relative_to(root).as_posix(), text


def scan_paths(
    root: Path | str = REPO_ROOT,
    paths: tuple[str, ...] = ACTIVE_PATHS,
) -> list[tuple[str, int, str, str, str]]:
    """Scan the active production text files under ``root`` for forbidden Gemini API references."""
    root = Path(root)
    violations: list[tuple[str, int, str, str, str]] = []
    for _path, rel, text in _iter_text_files(root, paths):
        violations.extend(scan_text(text, rel))
    return violations


def scan_genai_imports(root: Path | str = REPO_ROOT) -> dict[str, list]:
    """Find every import of google.genai and every resolved ``google.genai.Client(...)`` call.

    Records aliases per scope: ``from google import genai [as X]``, ``import google.genai [as X]``,
    ``from google.genai import Client [as X]``. ``from google.genai import types`` remains allowed
    for the Go SDK's request-config types.
    """
    root = Path(root)
    found: dict[str, list] = {
        "client_calls": [],
        "module_imports": [],
        "direct_client_imports": [],
    }
    for base in ACTIVE_PATHS:
        directory = root / base
        if not directory.is_dir():
            continue
        for py_path in sorted(directory.rglob("*.py")):
            if any(part in SKIP_DIRS for part in py_path.relative_to(root).parts):
                continue
            rel = py_path.relative_to(root).as_posix()
            try:
                tree = ast.parse(py_path.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError):
                continue

            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    if node.module == "google":
                        for alias in node.names:
                            if alias.name == "genai":
                                found["module_imports"].append(
                                    (rel, node.lineno, f"from google import genai" + (f" as {alias.asname}" if alias.asname else ""))
                                )
                    elif node.module in ("google.genai", "google.genai.client"):
                        for alias in node.names:
                            if alias.name == "Client":
                                found["direct_client_imports"].append(
                                    (rel, node.lineno, f"from {node.module} import Client" + (f" as {alias.asname}" if alias.asname else ""))
                                )
                            elif node.module == "google.genai" and alias.name == "client":
                                found["module_imports"].append(
                                    (rel, node.lineno, f"from google.genai import client" + (f" as {alias.asname}" if alias.asname else ""))
                                )
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "google.genai" or alias.name.startswith("google.genai."):
                            found["module_imports"].append(
                                (rel, node.lineno, f"import {alias.name}" + (f" as {alias.asname}" if alias.asname else ""))
                            )

            class Resolver(ast.NodeVisitor):
                def __init__(self) -> None:
                    self.scopes: list[dict[str, str]] = [{}]
                    self.funcs: list[str] = []

                def _bind(self, name: str, target: str) -> None:
                    self.scopes[-1][name] = target

                def _resolve(self, node: ast.AST) -> str | None:
                    if isinstance(node, ast.Name):
                        for scope in reversed(self.scopes):
                            if node.id in scope:
                                return scope[node.id]
                        return node.id
                    if isinstance(node, ast.Attribute):
                        base = self._resolve(node.value)
                        return f"{base}.{node.attr}" if base else None
                    return None

                def visit_Import(self, node: ast.Import) -> None:
                    for alias in node.names:
                        if alias.name == "google.genai" or alias.name.startswith("google.genai."):
                            self._bind(alias.asname or "google", alias.name if alias.asname else "google")
                        elif alias.name == "google":
                            self._bind(alias.asname or "google", "google")
                    self.generic_visit(node)

                def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
                    module = node.module or ""
                    if module == "google":
                        for alias in node.names:
                            if alias.name == "genai":
                                self._bind(alias.asname or "genai", "google.genai")
                    elif module in ("google.genai", "google.genai.client"):
                        for alias in node.names:
                            self._bind(alias.asname or alias.name, f"{module}.{alias.name}")
                    self.generic_visit(node)

                def _visit_func(self, node) -> None:
                    self.funcs.append(node.name)
                    self.scopes.append({})
                    self.generic_visit(node)
                    self.scopes.pop()
                    self.funcs.pop()

                visit_FunctionDef = _visit_func
                visit_AsyncFunctionDef = _visit_func

                def visit_Call(self, node: ast.Call) -> None:
                    resolved = self._resolve(node.func)
                    if resolved is not None:
                        canonical = resolved.replace("google.genai.client.", "google.genai.")
                        if canonical == "google.genai.Client":
                            found["client_calls"].append(
                                (rel, self.funcs[-1] if self.funcs else "<module>", node)
                            )
                    self.generic_visit(node)

            Resolver().visit(tree)
    return found


def test_active_production_has_no_forbidden_gemini_api_references() -> None:
    violations = scan_paths(REPO_ROOT)
    assert violations == [], "\n".join(f"{rel}:{line}: {category} {matched!r} in {text}" for rel, line, category, matched, text in violations)


def test_only_scratch_scrubs_gemini_and_google_key_names() -> None:
    hits: list[tuple[str, int, str]] = []
    for _path, rel, text in _iter_text_files(REPO_ROOT):
        for lineno, line in enumerate(text.splitlines(), 1):
            if KEY_PATTERN.search(line):
                hits.append((rel, lineno, line.strip()))
    assert hits, "the defensive scrub in tools/offseason_check/scratch.py should still be present"
    assert all(rel == "tools/offseason_check/scratch.py" and "_STRIP_ENV" in line for rel, _line, line in hits)
    assert not [h for h in hits if h[0] != "tools/offseason_check/scratch.py"]


@pytest.mark.parametrize(
    "token",
    [
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "gemini-3.8-flash",
        "gemini-2.5-pro",
        "gemini-2.0-flash",
        "gemini-1.5-pro",
        "gemini-flash-latest",
        "GEMINI-2.5-PRO",
        "Gemini-2.0-Flash",
        "imagen-4.0-generate-001",
        "gemini-embedding-001",
        "gemini-nano-banana-2.1",
        "gemini-3.8-flash-tts",
        "gemini-3.8-live",
        "call_gemini",
        "GeminiText",
        "gemini_client",
        "gemini_loop",
        'provider="gemini"',
        "provider='gemini'",
        'provider: "gemini"',
    ],
)
def test_scan_text_flags_injected_forbidden_token(token: str) -> None:
    text = f'# synthetic fixture\nX = "{token}"\n'
    violations = scan_text(text, rel="engines/synthetic_fixture.py")
    assert violations, f"scanner did not flag injected forbidden token {token!r}"


def test_scan_paths_flags_injected_import_in_fixture_tree(tmp_path: Path) -> None:
    fixture_dir = tmp_path / "engines"
    fixture_dir.mkdir()
    (fixture_dir / "synthetic_import.py").write_text(
        "from engines.llm_provider import call_gemini, GeminiText\n"
        "from newsroom.agent_memory import gemini_client\n"
        'MODEL = "gemini-3.8-flash"\n',
        encoding="utf-8",
    )
    violations = scan_paths(tmp_path)
    assert {category for _rel, _line, category, _match, _text in violations} == {
        "paid_model",
        "seam",
    }
    assert {matched for _rel, _line, _category, matched, _text in violations} >= {
        "call_gemini",
        "GeminiText",
        "gemini_client",
        "gemini-3",
    }


def test_fixture_tree_flags_other_paid_model_ids(tmp_path: Path) -> None:
    fixture_dir = tmp_path / "engines"
    fixture_dir.mkdir()
    (fixture_dir / "zz_plant.py").write_text(
        'MODEL = "gemini-2.0-flash"\n'
        'M2 = "gemini-1.5-pro"\n'
        'M3 = "gemini-flash-latest"\n'
        'M4 = "imagen-4.0-generate-001"\n',
        encoding="utf-8",
    )
    violations = scan_paths(tmp_path)
    assert len(violations) == 4
    assert {category for _rel, _line, category, _match, _text in violations} == {"paid_model"}


def test_antigravity_gemini_4_and_nano_banana_3_model_labels_stay_allowed() -> None:
    text = (
        'ARGON = "gemini-4-argon"\n'
        'HYDROGEN = "gemini-4-hydrogen-high"\n'
        'HELIUM = "gemini-helium-high"\n'
        'HELIUM2 = "gemini-helium2-high"\n'
        'PROVENANCE = "nano-banana-3"\n'
    )
    assert scan_text(text, rel="tools/spawn_agent.sh") == []


def test_allowlist_is_narrow_and_does_not_hide_real_seams() -> None:
    # The defensive scrub may keep the two key names, but a real seam in the same file still fails.
    text = (
        '_STRIP_ENV = ("GEMINI_API_KEY", "GOOGLE_API_KEY")\n'
        "from engines.llm_provider import call_gemini\n"
    )
    violations = scan_text(text, rel="tools/offseason_check/scratch.py")
    assert {category for _rel, _line, category, _matched, _text in violations} == {"seam"}

    # A retirement-refusal docstring is allowed; an active provider="gemini" call is not.
    refusal = '"""The retired Gemini API is refused: provider=\'gemini\' never routes."""\n'
    assert scan_text(refusal, rel="engines/llm_provider.py") == []
    active = 'client = make(provider="gemini")\n'
    active_violations = scan_text(active, rel="engines/llm_provider.py")
    assert {category for _rel, _line, category, _matched, _text in active_violations} == {
        "provider_gemini"
    }


def test_provider_gemini_is_not_bypassed_by_words_in_a_code_line_comment(tmp_path: Path) -> None:
    # Repro plant6: a keyword like "reject later" in a trailing comment must not allow code.
    fixture_dir = tmp_path / "engines"
    fixture_dir.mkdir()
    (fixture_dir / "gm_llm.py").write_text(
        '"""Refused: provider="gemini" never routes (docstring)."""\n'
        '# provider="gemini" refused in a comment\n'
        'X = dict(provider="gemini")  # reject later\n',
        encoding="utf-8",
    )
    violations = scan_paths(tmp_path)
    assert len(violations) == 1
    rel, line, category, matched, _text = violations[0]
    assert (rel, line, category) == ("engines/gm_llm.py", 3, "provider_gemini")
    assert matched.startswith('provider="gemini')


@pytest.mark.parametrize(
    "source",
    [
        'from google.genai import Client\nc = Client(api_key="x")\n',
        'import google.genai as gg\nc = gg.Client(api_key=k)\n',
        'from google import genai\nc = genai.Client(api_key="x")\n',
        'from google import genai as g\nc = g.Client(api_key="x")\n',
        'from google.genai import Client as C\nc = C(api_key="x")\n',
        'from google.genai.client import Client\nc = Client(api_key="x")\n',
        'from google.genai import client as cm\nc = cm.Client(api_key="x")\n',
    ],
)
def test_fixture_tree_flags_every_genai_client_alias(tmp_path: Path, source: str) -> None:
    fixture_dir = tmp_path / "newsroom"
    fixture_dir.mkdir()
    (fixture_dir / "zz_plant.py").write_text(source, encoding="utf-8")
    found = scan_genai_imports(tmp_path)
    assert [(rel, func) for rel, func, _node in found["client_calls"]] == [
        ("newsroom/zz_plant.py", "<module>")
    ]


@pytest.mark.parametrize(
    "source, description",
    [
        ("from google.genai import Client\n", "from google.genai import Client"),
        ("from google.genai.client import Client\n", "from google.genai.client import Client"),
    ],
)
def test_fixture_tree_flags_direct_client_import_without_a_call(
    tmp_path: Path, source: str, description: str
) -> None:
    fixture_dir = tmp_path / "newsroom"
    fixture_dir.mkdir()
    (fixture_dir / "zz_plant.py").write_text(source, encoding="utf-8")
    found = scan_genai_imports(tmp_path)
    assert found["client_calls"] == []
    assert [(rel, _line, _desc) for rel, _line, _desc in found["direct_client_imports"]] == [
        ("newsroom/zz_plant.py", 1, description)
    ]


def test_fixture_tree_allows_google_genai_types(tmp_path: Path) -> None:
    fixture_dir = tmp_path / "engines"
    fixture_dir.mkdir()
    (fixture_dir / "types_only.py").write_text(
        "from google.genai import types\noption = types.HttpOptions(base_url='x')\n",
        encoding="utf-8",
    )
    found = scan_genai_imports(tmp_path)
    assert found["client_calls"] == []
    assert found["module_imports"] == []
    assert found["direct_client_imports"] == []


def test_retired_modules_and_voice_cast_are_absent() -> None:
    assert not (REPO_ROOT / "newsroom/tool_loop/gemini_loop.py").exists()
    assert not (REPO_ROOT / "newsroom/tool_loop/router.py").exists()
    assert not (REPO_ROOT / "tools/voice_cast").exists()


def test_transport_boundary_go_is_the_only_genai_client() -> None:
    go_transport = REPO_ROOT / "newsroom/tool_loop/go_transport.py"
    source = go_transport.read_text(encoding="utf-8")

    assert (
        'GO_GOOGLE_BASE_URL = "https://opencode.ai/inference/go/google"'
        in source
    )
    assert "OPENCODE_GO_API_KEY" in source
    assert "generativelanguage.googleapis.com" not in source

    # Collect every genai.Client(...) construction (including aliased imports) in active production
    # Python via AST, plus every google.genai import form.
    found = scan_genai_imports(REPO_ROOT)
    calls: list[tuple[str, str, ast.Call]] = found["client_calls"]

    assert len(calls) == 1, f"expected exactly one genai.Client construction, got {[(r, f) for r, f, _ in calls]}"
    rel, func_name, call_node = calls[0]
    assert {(rel, func_name)} == {("newsroom/tool_loop/go_transport.py", "go_client")}

    keywords = {kw.arg: kw.value for kw in call_node.keywords}
    assert "http_options" in keywords, "Go client must set http_options"
    http_options_src = ast.get_source_segment(source, keywords["http_options"]) or ""
    assert "types.HttpOptions(" in http_options_src
    assert "base_url=GO_GOOGLE_BASE_URL" in http_options_src
    assert "api_key" in keywords

    # Direct `from google.genai import Client` is refused outside go_transport.py; module imports
    # (`from google import genai` / `import google.genai`) stay limited to the Go client and the
    # social_writer isinstance check.
    assert all(
        rel_path in DIRECT_CLIENT_IMPORT_FILES
        for rel_path, _line, _desc in found["direct_client_imports"]
    ), found["direct_client_imports"]
    assert {
        rel_path for rel_path, _line, _desc in found["module_imports"]
    } <= GENAI_MODULE_IMPORT_FILES, found["module_imports"]

    # No Google endpoint URL is built anywhere in active production code.
    for _path, rel_path, text in _iter_text_files(REPO_ROOT):
        assert "generativelanguage.googleapis.com" not in text, rel_path


def test_active_env_docs_carry_no_gemini_key_and_document_go_and_local() -> None:
    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    assert not KEY_PATTERN.search(env_example)
    assert "OPENCODE_GO_API_KEY" in env_example
    assert "OLLAMA_HOST" in env_example
    assert re.search(r"no API key", env_example, re.IGNORECASE)
    assert re.search(r"local", env_example, re.IGNORECASE)

    assert not KEY_PATTERN.search(readme)
    assert "OPENCODE_GO_API_KEY" in readme
    assert re.search(r"Ollama", readme, re.IGNORECASE)


def test_antigravity_gemini_4_subscription_tooling_remains() -> None:
    spawn = (REPO_ROOT / "tools/spawn_agent.sh").read_text(encoding="utf-8")
    assert "agy" in spawn and "agy2" in spawn
    for model in ("gemini-4-argon", "gemini-4-hydrogen", "gemini-4-neon", "gemini-helium"):
        assert model in spawn
    # Q6: the bare `gemini` CLI spawn route is gone; Antigravity routes stay.
    assert re.search(r"(?m)^\s*gemini\)", spawn) is None
    assert re.search(r"\bgemini\)", spawn) is None

    for rel in (
        "tools/agy_batch.sh",
        "tools/antigravity_usage.py",
        "tools/agent_board_inbox.py",
        ".agents/skills/argon/SKILL.md",
        ".agents/skills/hydrogen/SKILL.md",
        ".agents/skills/neon/SKILL.md",
        ".agents/skills/argon2/SKILL.md",
        ".agents/skills/hydrogen2/SKILL.md",
        ".agents/skills/neon2/SKILL.md",
    ):
        assert (REPO_ROOT / rel).exists(), f"kept Antigravity tooling is missing: {rel}"

    inbox = (REPO_ROOT / "tools/agent_board_inbox.py").read_text(encoding="utf-8")
    for model in ("gemini-4-argon", "gemini-4-hydrogen", "gemini-4-neon", "gemini-helium"):
        assert model in inbox
