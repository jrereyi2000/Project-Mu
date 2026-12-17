"""U8 regression guard: the Gemini Developer API stays retired.

Offline and read-only. Scans active production paths (``engines/``, ``newsroom/``, ``headshots/``,
``tools/``, ``pipeline/``, ``server/``, ``db/``, ``personality/``) for active Gemini Developer API
keys/seams/model ids, checks the Go transport boundary (the only ``genai.Client`` is the OpenCode Go
client) and the active env docs, and proves the Antigravity ``gemini-4-*`` subscription tooling was
not removed. Synthetic fixture files prove the scanner fails on an injected forbidden token.
"""

from __future__ import annotations

import ast
import re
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

# Forbidden active references. Keep these narrow and semantic: Gemini 4 Antigravity subscription
# ids (gemini-4-*) and the nano-banana-3 Antigravity provenance label are deliberately allowed.
FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("api_key", re.compile(r"\b(?:GEMINI_API_KEY|GOOGLE_API_KEY)\b")),
    (
        "paid_model",
        re.compile(
            r"gemini-3|gemini-2\.5|gemini-embedding|nano-banana-2|"
            r"gemini-[A-Za-z0-9_.\-]*-tts|gemini-3\.8-live"
        ),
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


def _is_allowed(rel: str, category: str, line: str) -> bool:
    """Narrow, content-checked allowlist for the known legitimate active-tree matches."""
    lower = line.lower()
    if rel == "tools/offseason_check/scratch.py" and category == "api_key":
        # Defensive child-env secret scrub only; never an API reader.
        return "_STRIP_ENV" in line
    if category == "provider_gemini" and rel in {
        "engines/llm_provider.py",
        "engines/gm_llm.py",
        "newsroom/tool_loop/go_transport.py",
    }:
        # Explicit refusal/retirement docstrings and comments only.
        return any(word in lower for word in ("retired", "refused", "reject"))
    return False


def scan_text(text: str, rel: str = "<memory>") -> list[tuple[str, int, str, str, str]]:
    """Return ``(rel, line_no, category, matched, line)`` for every forbidden active reference."""
    violations: list[tuple[str, int, str, str, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for category, pattern in FORBIDDEN_PATTERNS:
            for match in pattern.finditer(line):
                if _is_allowed(rel, category, line):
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

    # Collect every genai.Client(...) construction in active production Python via AST.
    calls: list[tuple[str, str, ast.Call]] = []
    genai_imports: list[str] = []

    for base in ACTIVE_PATHS:
        directory = REPO_ROOT / base
        if not directory.is_dir():
            continue
        for py_path in sorted(directory.rglob("*.py")):
            if any(part in SKIP_DIRS for part in py_path.relative_to(REPO_ROOT).parts):
                continue
            rel = py_path.relative_to(REPO_ROOT).as_posix()
            try:
                tree = ast.parse(py_path.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError):
                continue

            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "google":
                    if any(alias.name == "genai" for alias in node.names):
                        genai_imports.append(rel)

            class Visitor(ast.NodeVisitor):
                def __init__(self) -> None:
                    self.stack: list[str] = []

                def _visit_func(self, node) -> None:
                    self.stack.append(node.name)
                    self.generic_visit(node)
                    self.stack.pop()

                visit_FunctionDef = _visit_func
                visit_AsyncFunctionDef = _visit_func

                def visit_Call(self, node: ast.Call) -> None:
                    func = node.func
                    dotted = ""
                    if isinstance(func, ast.Attribute):
                        parent = func.value
                        if isinstance(parent, ast.Name):
                            dotted = f"{parent.id}.{func.attr}"
                        elif isinstance(parent, ast.Attribute):
                            dotted = f"{parent.attr}.{func.attr}"
                    if dotted in {"genai.Client", "google.genai.Client"}:
                        calls.append(
                            (rel, self.stack[-1] if self.stack else "<module>", node)
                        )
                    self.generic_visit(node)

            Visitor().visit(tree)

    assert len(calls) == 1, f"expected exactly one genai.Client construction, got {[(r, f) for r, f, _ in calls]}"
    rel, func_name, call_node = calls[0]
    assert (rel, func_name) == ("newsroom/tool_loop/go_transport.py", "go_client")

    keywords = {kw.arg: kw.value for kw in call_node.keywords}
    assert "http_options" in keywords, "Go client must set http_options"
    http_options_src = ast.get_source_segment(source, keywords["http_options"]) or ""
    assert "types.HttpOptions(" in http_options_src
    assert "base_url=GO_GOOGLE_BASE_URL" in http_options_src
    assert "api_key" in keywords

    # `from google import genai` only for the Go client and social_writer's Go-client isinstance check.
    assert set(genai_imports) <= {
        "newsroom/tool_loop/go_transport.py",
        "newsroom/social_writer.py",
    }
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
    for model in ("gemini-4-argon", "gemini-4-hydrogen", "gemini-4-neon"):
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
    for model in ("gemini-4-argon", "gemini-4-hydrogen", "gemini-4-neon"):
        assert model in inbox
