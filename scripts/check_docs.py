"""Find documentation that no longer matches the project.

    python scripts/check_docs.py                     report drift; exit 1 if there is any
    python scripts/check_docs.py --write             refresh the generated blocks first
    python scripts/check_docs.py --base origin/main  also compare the changelog with a Git ref
    python scripts/check_docs.py --hook              for a Claude Code hook; none is installed

Nothing here is a list of files, commands or settings. Everything is read from the project
itself: Git's file list, the Typer application, the configuration dataclasses,
``pyproject.toml``, the CI workflows and the syntax tree of each module.

``docs/DOCUMENTATION_STATUS.md`` gives every document a class, which decides what applies:

* ``living``: must match the code as it is now. Every check applies.
* ``record`` and ``vision``: a dated report, or intended direction. Only links are checked,
  because old paths and future commands are correct there.

These are the checks a program can decide. Whether a sentence is *true* still needs a reader:
see ``.claude/skills/project-maintenance/SKILL.md``.
"""

from __future__ import annotations

import argparse
import ast
import dataclasses
import fnmatch
import functools
import importlib
import importlib.util
import json
import posixpath
import re
import shlex
import subprocess
import sys
import tempfile
import typing
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[1]
README = "README.md"
CHANGELOG = "CHANGELOG.md"
ROADMAP = "ROADMAP.md"
STATUS = "docs/DOCUMENTATION_STATUS.md"
FEATURES = "docs/PROJECT_FEATURE_INVENTORY.md"

DOCUMENT_CLASSES = {"living", "record", "vision"}
ASSET_KINDS = {"branding", "capture", "diagram", "simulated"}
CHANGELOG_SECTIONS = {"Added", "Changed", "Deprecated", "Removed", "Fixed", "Security"}
ROADMAP_SECTIONS = {"Completed", "In progress", "Planned", "Blocked", "Under research"}
BUILT = {"IMPLEMENTED", "TESTED", "VALIDATED"}
NOT_BUILT = {"PLANNED", "RESEARCH"}
FEATURE_FIELDS = (
    "Status",
    "Source",
    "Interface",
    "Configuration",
    "Tests",
    "Documentation",
    "Demonstration",
    "Validation",
    "Limitations",
    "Last verified",
)

SHELLS = {"bash", "sh", "shell", "console", "powershell", "pwsh"}
IMAGES = {
    ".png": b"\x89PNG\r\n\x1a\n",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".gif": b"GIF8",
    ".webp": b"RIFF",
    ".svg": b"<svg",
}
MERMAID = {"flowchart", "graph", "sequenceDiagram", "stateDiagram-v2", "classDiagram", "erDiagram"}

_FENCE = re.compile(r"^\s*(`{3,}|~{3,})\s*([\w-]*)")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_CODE = re.compile(r"(`+)(.+?)\1")
_LINK = re.compile(r"\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_REFERENCE = re.compile(r"^\s*\[[^\]]+\]:\s*(\S+)")
_HTML = re.compile(r"(?:src|href)=\"([^\"]+)\"")
_ANCHOR = re.compile(r"<a\s+(?:id|name)=\"([^\"]+)\"")
_SEGMENT = r"(?:[\w.*-]|\{[\w.,-]+\})+"
_PATH = re.compile(rf"(?<![\w./\\:~$%{{-])(?:\./)?({_SEGMENT}(?:/{_SEGMENT})+/?)(::[\w.]+)?")
_FILE = re.compile(
    r"(?<![\w./\\:~$%{*-])([\w-][\w.-]*\.(?:py|md|ya?ml|toml|sh|ps1))(?![\w/-])(::[\w.]+)?"
)
_SOURCE_SUFFIX = re.compile(r"\.(?:py|md|ya?ml|toml|sh|ps1|json|txt|png|svg|gif)$")
_IGNORE = re.compile(r"<!-- docs-ignore: (\S+) -->")
_GENERATED = re.compile(r"^<!-- (/?)generated:([\w-]+) -->$")
_MIN_PYTHON = re.compile(r"Python (?:(\d\.\d+) or newer|(\d\.\d+)\+|(?:>=|≥) ?(\d\.\d+))")
_STATUS = re.compile(r"([A-Z]+)(?: \((?:Linux|Windows)\))?")
_COMMIT = re.compile(r"\bgit(?:\s+(?:-C|-c|--git-dir|--work-tree)\s+\S+|\s+--?\S+)*\s+commit\b")


class Problem(NamedTuple):
    path: str
    line: int
    check: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.check}: {self.message}"


class Code(NamedTuple):
    """A code span (``language`` is None) or a fenced block."""

    line: int
    language: str | None
    text: str


class Row(NamedTuple):
    line: int
    cells: list[str]


# --- Markdown ----------------------------------------------------------------------------


@dataclass
class Document:
    path: str
    text: str
    links: list[tuple[int, str]] = field(default_factory=list)
    code: list[Code] = field(default_factory=list)
    headings: list[tuple[int, int, str]] = field(default_factory=list)  # line, level, title
    anchors: set[str] = field(default_factory=set)
    rows: list[Row] = field(default_factory=list)

    def __post_init__(self) -> None:
        fence, language, start, block = "", "", 0, list[str]()
        seen: dict[str, int] = {}
        for number, line in enumerate(self.text.splitlines(), 1):
            mark = _FENCE.match(line)
            if fence:
                if mark and mark[1].startswith(fence) and not mark[2]:
                    self.code.append(Code(start, language, "\n".join(block)))
                    fence = ""
                else:
                    block.append(line)
                continue
            if mark:
                fence, language, start, block = mark[1], mark[2].lower(), number + 1, []
                continue
            if heading := _HEADING.match(line):
                title = heading[2]
                self.headings.append((number, len(heading[1]), title))
                slug = slugify(title)
                count = seen.get(slug, 0)
                seen[slug] = count + 1
                self.anchors.add(f"{slug}-{count}" if count else slug)
            self.code.extend(Code(number, None, match[2].strip()) for match in _CODE.finditer(line))
            prose = _CODE.sub("", line)
            self.anchors.update(_ANCHOR.findall(prose))
            for pattern in (_LINK, _HTML, _REFERENCE):
                self.links.extend((number, target) for target in pattern.findall(prose))
            if line.lstrip().startswith("|"):
                cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
                if not all(set(cell) <= set(":- ") for cell in cells):
                    self.rows.append(Row(number, cells))
        if fence:
            self.code.append(Code(start, language, "\n".join(block)))

    def section(self, title: str) -> tuple[int, int]:
        """Line range of the section with this title, or an empty range."""
        for index, (line, level, name) in enumerate(self.headings):
            if name == title:
                after = [at for at, depth, _ in self.headings[index + 1 :] if depth <= level]
                return line, after[0] if after else sys.maxsize
        return 0, 0


def slugify(title: str) -> str:
    """The anchor GitHub gives a heading."""
    title = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", title)
    title = re.sub(r"<[^>]+>", "", title)
    return re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")


# --- The project -------------------------------------------------------------------------


class Option(NamedTuple):
    names: tuple[str, ...]  # empty for a positional argument
    label: str
    help: str


class Command(NamedTuple):
    help: str
    options: tuple[Option, ...]


@dataclass(frozen=True)
class Setting:
    section: str
    name: str
    type: str
    default: str


class Repo:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.tree = functools.cache(self._tree)
        self.ignored = functools.cache(self._ignored)
        listed = self.git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
        self.files = sorted({name for name in listed.split("\0") if (root / name).is_file()})
        self.folders = {
            "/".join(name.split("/")[:depth])
            for name in self.files
            for depth in range(1, name.count("/") + 1)
        }
        self.documents = {
            name: Document(name, self.read(name)) for name in self.files if name.endswith(".md")
        }
        self.classes = {
            path: row.cells[1]
            for path, row in self.table("Documents").items()
            if len(row.cells) > 1
        }

    def git(self, *args: str, check: bool = True) -> str:
        result = subprocess.run(
            ["git", *args],  # noqa: S607 - whichever Git the developer uses
            cwd=self.root,
            capture_output=True,
            encoding="utf-8",
        )
        if check and result.returncode:
            raise SystemExit(f"git {' '.join(args)} failed: {result.stderr.strip()}")
        return result.stdout

    def read(self, name: str) -> str:
        return (self.root / name).read_text(encoding="utf-8")

    @functools.cached_property
    def living(self) -> list[Document]:
        """Documents that must match the code. An unclassified one is treated as living."""
        return [
            doc
            for name, doc in self.documents.items()
            if self.classes.get(name) not in {"record", "vision"}
        ]

    @functools.cached_property
    def project(self) -> dict[str, Any]:
        try:
            toml = importlib.import_module("tomllib")
        except ModuleNotFoundError:  # Python 3.10, where pytest and mypy install tomli
            toml = importlib.import_module("tomli")
        data: dict[str, Any] = toml.loads(self.read("pyproject.toml"))
        return data

    @functools.cached_property
    def requirements(self) -> list[str]:
        project = self.project["project"]
        extras = project.get("optional-dependencies", {}).values()
        return [*project["dependencies"], *(item for extra in extras for item in extra)]

    @functools.cached_property
    def tools(self) -> set[str]:
        """Outside modules that ``python -m`` may name: the same in every environment."""
        declared = (re.match(r"[\w.-]+", item) for item in self.requirements)
        names = {match[0].lower().replace("-", "_") for match in declared if match}
        return {"pip"} | sys.stdlib_module_names | names

    @functools.cached_property
    def packages(self) -> list[str]:
        """Python modules of the installed packages, as pyproject.toml selects them."""
        tool = self.project["tool"]["setuptools"]["packages"]["find"]
        return [
            name
            for name in self.files
            if name.endswith(".py")
            and any(fnmatch.fnmatch(name.split("/")[0], glob) for glob in tool["include"])
        ]

    def _tree(self, name: str) -> ast.Module | None:
        try:
            return ast.parse(self.read(name))
        except (SyntaxError, ValueError):
            return None  # reported by check_sources

    def _ignored(self, path: str) -> bool:
        """Git ignores it, so it is made at run time (state, logs, a virtual environment)."""
        return bool(self.git("check-ignore", "--no-index", path, check=False).strip())

    def exists(self, path: str) -> bool:
        path = path.rstrip("/")
        if "*" in path:
            return any(fnmatch.fnmatch(name, path) for name in self.files)
        return path in self.folders or path in self.files

    def find(self, path: str) -> list[str]:
        """Files a document may mean by ``path``, which can leave out the leading folders."""
        return [name for name in self.files if name == path or name.endswith(f"/{path}")]

    def table(self, title: str) -> dict[str, Row]:
        """Rows of a table in the status document, by the repository path they link to."""
        status = self.documents.get(STATUS)
        if status is None:
            return {}
        start, end = status.section(title)
        rows = {}
        for row in status.rows:
            target = _LINK.search(row.cells[0])
            if start < row.line < end and target:
                rows[resolve(STATUS, target[1])] = row
        return rows


def resolve(document: str, target: str) -> str:
    return posixpath.normpath(posixpath.join(posixpath.dirname(document), target))


def statements(body: Iterable[ast.stmt]) -> Iterator[ast.stmt]:
    """Top-level statements, including those under ``if sys.platform`` and ``try``."""
    for node in body:
        yield node
        if isinstance(node, (ast.If, ast.Try)):
            yield from statements(node.body)
            yield from statements(node.orelse)


def symbols(tree: ast.Module) -> set[str]:
    """Names a document may refer to: ``function``, ``Class``, ``Class.member``, ``CONSTANT``."""
    found = set()

    def visit(body: Iterable[ast.stmt], prefix: str) -> None:
        for node in statements(body):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                found.add(prefix + node.name)
                if isinstance(node, ast.ClassDef):
                    visit(node.body, f"{prefix}{node.name}.")
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                found.update(prefix + name.id for name in targets if isinstance(name, ast.Name))

    visit(tree.body, "")
    return found


def load_cli() -> dict[str, Command]:
    from typer.main import get_command

    from cli.main import app

    group: Any = get_command(app)
    return {
        name: Command(
            command.help or "",
            tuple(
                Option((), str(param.name).upper(), getattr(param, "help", None) or "")
                if param.param_type_name == "argument"
                else Option(
                    (*param.opts, *param.secondary_opts),
                    ", ".join((*param.opts, *param.secondary_opts)),
                    param.help or "",
                )
                for param in command.params
            ),
        )
        for name, command in group.commands.items()
    }


def load_settings() -> list[Setting]:
    """Every configuration key with the default the loader applies when it is left out."""
    from daemon import config

    sections = {
        name: kind
        for name, kind in typing.get_type_hints(config.AmphiConfig).items()
        if dataclasses.is_dataclass(kind)
    }
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "amphi.yaml"
        path.write_text("".join(f"{name}: {{}}\n" for name in sections), encoding="utf-8")
        loaded = config.load_config(path)
    base = loaded.source_path.parent

    def show(value: object) -> str:
        if isinstance(value, Path):
            return value.relative_to(base).as_posix()
        return json.dumps(value)

    return [
        Setting(section, item.name, str(item.type), show(getattr(settings, item.name)))
        for section, kind in sections.items()
        for settings in [getattr(loaded, section)]
        for item in dataclasses.fields(kind)
    ]


# --- Checks ------------------------------------------------------------------------------


def check_links(repo: Repo) -> Iterator[Problem]:
    """Local links, their anchors, and that images exist and are what their name says."""
    for name, doc in repo.documents.items():
        for line, target in doc.links:
            if re.match(r"[a-z][a-z0-9+.-]*:|//", target, re.IGNORECASE):
                continue  # an address elsewhere
            link, _, anchor = target.partition("#")
            path = resolve(name, link) if link else name
            if not repo.exists(path):
                yield Problem(name, line, "link", f"{target} does not exist in the repository")
            elif anchor and path in repo.documents and anchor not in repo.documents[path].anchors:
                yield Problem(name, line, "link", f"{path} has no heading for #{anchor}")
    for name in repo.files:
        suffix = posixpath.splitext(name)[1].lower()
        if suffix in IMAGES:
            head = (repo.root / name).read_bytes()[:4096]
            magic = IMAGES[suffix]
            if not (magic in head if suffix == ".svg" else head.startswith(magic)):
                yield Problem(name, 1, "image", "the content does not match the file extension")


def check_paths(repo: Repo) -> Iterator[Problem]:
    """Files, folders and ``file.py::symbol`` named in code spans, trees and diagrams.

    ``<!-- docs-ignore: NAME -->`` in a document allows a name that is not meant to exist.
    """
    top = {name.split("/")[0] for name in repo.folders}
    for doc in repo.living:
        allowed = set(_IGNORE.findall(doc.text))
        for line, language, text in doc.code:
            if language not in SHELLS | {None, "", "text", "mermaid"}:
                continue
            if language in SHELLS:
                text = text.replace("\\", "/")
            for offset, content in enumerate(text.split("\n")):
                for path, symbol in _references(content, top):
                    if path not in allowed and (message := _missing(repo, path, symbol)):
                        yield Problem(doc.path, line + offset, "path", message)


def _references(text: str, top: set[str]) -> Iterator[tuple[str, str]]:
    for match in _PATH.finditer(text):
        path = posixpath.normpath(match[1].rstrip(".,"))
        if path.split("/")[0] in top or _SOURCE_SUFFIX.search(path):
            for expanded in _expand(path):
                yield expanded, (match[2] or "")[2:]
    for match in _FILE.finditer(_PATH.sub(" ", text)):
        yield match[1], (match[2] or "")[2:]


def _expand(path: str) -> list[str]:
    """``a/{b,c}.py`` is ``a/b.py`` and ``a/c.py``."""
    group = re.search(r"\{([^}]*)\}", path)
    if group is None:
        return [path]
    return [
        full
        for part in group[1].split(",")
        for full in _expand(path[: group.start()] + part.strip() + path[group.end() :])
    ]


def _missing(repo: Repo, path: str, symbol: str) -> str | None:
    matches = repo.find(path)
    if not matches and not repo.exists(path):
        return None if repo.ignored(path) else f"{path} does not exist"
    if symbol:
        trees = [tree for name in matches if (tree := repo.tree(name))]
        if not any(symbol.rstrip(".") in symbols(tree) for tree in trees):
            return f"{path} defines no {symbol}"
    return None


def check_commands(repo: Repo, cli: dict[str, Command]) -> Iterator[Problem]:
    """Documented commands exist, and every public command and option is in the README."""
    for doc in repo.living:
        for line, language, text in doc.code:
            if language in SHELLS:
                for offset, words in _shell_commands(text):
                    for message in _command_errors(repo, cli, words):
                        yield Problem(doc.path, line + offset, "command", message)
            elif language is None and text.startswith("amphi "):
                for _, words in _shell_commands(text):
                    for message in _command_errors(repo, cli, words):
                        yield Problem(doc.path, line, "command", message)
    readme = repo.documents.get(README)
    if readme is None:
        yield Problem(README, 1, "command", "there is no README")
        return
    shown = "\n".join(code.text for code in readme.code)
    for name, command in cli.items():
        if not re.search(rf"\bamphi {re.escape(name)}\b", shown):
            yield Problem(README, 1, "command", f"amphi {name} is not documented")
        for option in command.options:
            if option.names and not any(
                re.search(rf"(?<![\w-]){re.escape(text)}(?![\w-])", shown) for text in option.names
            ):
                yield Problem(
                    README, 1, "command", f"amphi {name} {option.label} is not documented"
                )


def _shell_commands(text: str) -> Iterator[tuple[int, list[str]]]:
    """(line offset, words) of each simple command in a shell example."""
    pending, start = "", 0
    for offset, line in enumerate(text.split("\n")):
        start = start if pending else offset
        pending += re.sub(r"^\s*(?:\$|PS>|>)\s+", "", line)
        if pending.endswith(("\\", "`")):
            pending = pending[:-1] + " "
            continue
        lexer = shlex.shlex(pending.replace("\\", "/"), posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        pending = ""
        try:
            words = list(lexer)
        except ValueError:
            continue  # a quoted string that spans lines; not a command this can judge
        command: list[str] = []
        for word in [*words, ";"]:
            if set(word) <= set("();<>|&"):
                if command:
                    yield start, command
                command = []
            else:
                command.append(word)


def _command_errors(repo: Repo, cli: dict[str, Command], words: list[str]) -> Iterator[str]:
    while words and (words[0] == "sudo" or re.match(r"\w+=", words[0])):
        words = words[1:]
    if not words:
        return
    program, arguments = words[0], words[1:]
    if program == "amphi":
        name = next((word for word in arguments if not word.startswith("-")), None)
        if name is None:
            known: set[str] = set()
        elif name not in cli:
            yield f"amphi has no command {name}"
            return
        else:
            known = {text for option in cli[name].options for text in option.names}
        for word in arguments:
            option = word.partition("=")[0]
            if option.startswith("-") and option not in known | {"--help"}:
                yield f"amphi {name or ''} has no option {option}"
    elif re.fullmatch(r"python[\d.]*|py", program) and arguments[:1] == ["-m"]:
        module = arguments[1] if len(arguments) > 1 else ""
        path = module.replace(".", "/")
        if not {f"{path}.py", f"{path}/__init__.py"} & set(repo.files):
            package = module.split(".")[0]
            if package in repo.folders or package not in repo.tools:
                yield f"there is no Python module {module}"
        if module == "pip":
            yield from _install_errors(repo, arguments[2:])
    elif program == "pip":
        yield from _install_errors(repo, arguments)


def _install_errors(repo: Repo, arguments: list[str]) -> Iterator[str]:
    extras = repo.project["project"].get("optional-dependencies", {})
    for previous, word in zip(["", *arguments], arguments, strict=False):
        if match := re.fullmatch(r"\.\[([\w,-]+)\]", word):
            for extra in match[1].split(","):
                if extra not in extras:
                    yield f"pyproject.toml has no extra {extra}"
        if previous in {"-r", "--requirement"} and not repo.exists(word):
            yield f"{word} does not exist"


def check_configuration(repo: Repo, settings: list[Setting]) -> Iterator[Problem]:
    """Every key is in the README and the shipped file, and YAML examples are accepted."""
    import yaml

    from daemon.config import ConfigError, load_config

    readme = repo.documents.get(README)
    spans = {code.text for code in readme.code if code.language is None} if readme else set()
    shipped = yaml.safe_load(repo.read("config/amphi.yaml"))
    for item in settings:
        if not spans & {item.name, f"{item.section}.{item.name}"}:
            message = f"setting {item.section}.{item.name} is not documented"
            yield Problem(README, 1, "configuration", message)
        if item.name not in (shipped.get(item.section) or {}):
            message = f"setting {item.section}.{item.name} is missing"
            yield Problem("config/amphi.yaml", 1, "configuration", message)
    sections = {item.section for item in settings}
    for doc in repo.living:
        for line, language, text in doc.code:
            if language not in {"yaml", "yml"}:
                continue
            with tempfile.TemporaryDirectory() as folder:
                example = Path(folder) / "amphi.yaml"
                example.write_text(text, encoding="utf-8")
                try:
                    data = yaml.safe_load(text)
                    if isinstance(data, dict) and sections & set(data):
                        load_config(example)
                except (ConfigError, yaml.YAMLError) as exc:
                    yield Problem(doc.path, line, "configuration", f"example rejected: {exc}")


def check_dependencies(repo: Repo) -> Iterator[Problem]:
    """Python versions and requirement files agree with pyproject.toml."""
    import yaml

    project = repo.project["project"]
    minimum = re.sub(r"[^\d.]", "", project["requires-python"])
    for doc in repo.living:
        for number, line in enumerate(doc.text.splitlines(), 1):
            for match in _MIN_PYTHON.finditer(line):
                stated = next(filter(None, match.groups()))
                if stated != minimum:
                    message = f"says Python {stated}; pyproject.toml requires {minimum}"
                    yield Problem(doc.path, number, "dependency", message)
    for name in repo.files:
        if re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", name):
            jobs = yaml.safe_load(repo.read(name)).get("jobs", {})
            for job, body in jobs.items():
                versions = body.get("strategy", {}).get("matrix", {}).get("python-version", [])
                if versions and min(versions, key=_version) != minimum:
                    message = f"job {job} does not test Python {minimum}, the oldest supported"
                    yield Problem(name, 1, "dependency", message)
        elif re.fullmatch(r"requirements[\w-]*\.txt", name):
            for number, line in enumerate(repo.read(name).splitlines(), 1):
                requirement = line.partition("#")[0].strip()
                if requirement and requirement not in repo.requirements:
                    message = f"{requirement} is not what pyproject.toml declares"
                    yield Problem(name, number, "dependency", message)


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in str(text).split("."))


def check_sources(repo: Repo) -> Iterator[Problem]:
    """No placeholders: every file has content, and every Python file is Python."""
    for name in repo.files:
        if name.endswith("/__init__.py"):
            continue
        if not (repo.root / name).read_bytes().strip():
            yield Problem(name, 1, "placeholder", "the file is empty")
        elif name.endswith(".py") and repo.tree(name) is None:
            yield Problem(name, 1, "placeholder", "the file is not valid Python")


def check_status(repo: Repo) -> Iterator[Problem]:
    """Every document has a class, and every image says where it came from."""
    assets = [n for n in repo.files if posixpath.splitext(n)[1].lower() in IMAGES]
    for title, names, allowed in (
        ("Documents", list(repo.documents), DOCUMENT_CLASSES),
        ("Visual assets", assets, ASSET_KINDS),
    ):
        table = repo.table(title)
        for name in names:
            if name not in table:
                yield Problem(STATUS, 1, "status", f"{name} is not listed under {title}")
        for name, row in table.items():
            kind = row.cells[1] if len(row.cells) > 1 else ""
            if kind not in allowed:
                expected = ", ".join(sorted(allowed))
                yield Problem(STATUS, row.line, "status", f"{name}: expected one of {expected}")


def check_features(repo: Repo, cli: dict[str, Command]) -> Iterator[Problem]:
    """Each feature is traceable, and no module or command is without a feature."""
    doc = repo.documents.get(FEATURES)
    if doc is None:
        yield Problem(FEATURES, 1, "feature", "the file does not exist")
        return
    sources: set[str] = set()
    interfaces = ""
    for line, level, title in doc.headings:
        if level != 3:
            continue
        start, end = doc.section(title)
        rows = {row.cells[0]: row for row in doc.rows if start < row.line < end}
        missing = [name for name in FEATURE_FIELDS if name not in rows]
        if missing:
            yield Problem(FEATURES, line, "feature", f"{title}: no {', '.join(missing)}")
            continue
        value = {name: rows[name].cells[1] for name in FEATURE_FIELDS}
        paths = [
            path
            for code in _CODE.finditer(value["Source"])
            for path in _expand(code[2].partition("::")[0])
        ]
        sources.update(paths)
        interfaces += value["Interface"] + "\n"
        for message in _feature_errors(value, paths):
            yield Problem(FEATURES, rows["Status"].line, "feature", f"{title}: {message}")
    for name in repo.packages:
        if not name.endswith("/__init__.py") and name not in sources:
            yield Problem(FEATURES, 1, "feature", f"no feature lists {name} as its source")
    for name in cli:
        if not re.search(rf"\bamphi {re.escape(name)}\b", interfaces):
            yield Problem(FEATURES, 1, "feature", f"no feature lists amphi {name} as interface")


def _feature_errors(value: dict[str, str], paths: list[str]) -> Iterator[str]:
    """A status is one word, or one word for each platform: ``TESTED (Linux)``."""
    empty = {"", "None", "None."}
    found = [_STATUS.fullmatch(part) for part in value["Status"].split(", ")]
    statuses = {match[1] for match in found if match}
    if not all(found) or not statuses <= BUILT | NOT_BUILT:
        yield f"{value['Status']!r} is not a status"
        return
    if statuses <= NOT_BUILT:
        if paths or value["Tests"] not in empty:
            yield "a feature that is not built has no source and no tests"
        return
    if not paths:
        yield "a built feature needs source files"
    try:
        if date.fromisoformat(value["Last verified"]) > date.today():
            yield "Last verified is in the future"
    except ValueError:
        yield "Last verified must be a date such as 2026-01-31"
    if statuses & {"TESTED", "VALIDATED"} and "::test_" not in value["Tests"]:
        yield "TESTED and VALIDATED need at least one test"
    if "VALIDATED" in statuses and value["Validation"] in empty:
        yield "VALIDATED needs evidence from a real machine"


def check_mermaid(repo: Repo) -> Iterator[Problem]:
    for doc in repo.living:
        for line, language, text in doc.code:
            if language == "mermaid" and (text.split() or [""])[0] not in MERMAID:
                yield Problem(doc.path, line, "diagram", "unknown Mermaid diagram type")


def check_changelog(repo: Repo, base: str) -> Iterator[Problem]:
    """Product changes since ``base`` come with a changelog entry; headings are the agreed ones."""
    for name, sections in ((CHANGELOG, CHANGELOG_SECTIONS), (ROADMAP, ROADMAP_SECTIONS)):
        doc = repo.documents.get(name)
        if doc is None:
            yield Problem(name, 1, "changelog", "the file does not exist")
            continue
        level = 3 if name == CHANGELOG else 2
        for line, depth, title in doc.headings:
            if depth == level and title not in sections:
                yield Problem(name, line, "changelog", f"{title!r} is not an agreed heading")
    if CHANGELOG in repo.documents and repo.documents[CHANGELOG].section("Unreleased") == (0, 0):
        yield Problem(CHANGELOG, 1, "changelog", "there is no Unreleased section")
    if not repo.git("rev-parse", "--verify", "--quiet", "HEAD", check=False):
        return
    start = repo.git("merge-base", base, "HEAD").strip()
    changed = set(repo.git("diff", "--name-only", "-z", start).split("\0"))
    changed |= set(repo.git("ls-files", "-z", "--others", "--exclude-standard").split("\0"))
    globs = [*repo.project["tool"]["setuptools"]["packages"]["find"]["include"], "config"]
    product = sorted(
        name
        for name in changed
        if name == "pyproject.toml"
        or ("/" in name and any(fnmatch.fnmatch(name.split("/")[0], glob) for glob in globs))
    )
    if product and CHANGELOG not in changed:
        message = f"no entry for the change to {', '.join(product)}"
        yield Problem(CHANGELOG, 1, "changelog", message)


# --- Generated blocks --------------------------------------------------------------------


def _rows(header: str, rows: Iterable[Iterable[str]]) -> str:
    names = header.split("|")
    lines = [names, ["---"] * len(names)]
    lines += [[cell.replace("|", "\\|") for cell in row] for row in rows]
    return "\n".join(f"| {' | '.join(cell.strip() for cell in line)} |" for line in lines)


def _purpose(repo: Repo, name: str) -> str:
    tree = repo.tree(name)
    text = ast.get_docstring(tree) if tree else None
    return text.split("\n\n")[0].replace("\n", " ").replace("``", "`") if text else "—"


def generate_tree(repo: Repo) -> str:
    root: dict[str, Any] = {}
    for name in repo.files:
        node = root
        for part in name.split("/"):
            node = node.setdefault(part, {})

    def draw(node: dict[str, Any], indent: str) -> Iterator[str]:
        entries = sorted(node.items(), key=lambda item: (not item[1], item[0].lower()))
        for index, (name, children) in enumerate(entries):
            last = index == len(entries) - 1
            yield f"{indent}{'└── ' if last else '├── '}{name}{'/' if children else ''}"
            yield from draw(children, indent + ("    " if last else "│   "))

    return "\n".join(["```text", ".", *draw(root, ""), "```"])


def generate_modules(repo: Repo) -> str:
    def public(name: str) -> str:
        tree = repo.tree(name)
        names = [
            node.name
            for node in statements(tree.body if tree else ())
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith("_")
        ]
        return ", ".join(f"`{item}`" for item in names) or "—"

    return _rows(
        "Module|Purpose|Public functions and classes",
        ((f"`{name}`", _purpose(repo, name), public(name)) for name in repo.packages),
    )


def generate_tests(repo: Repo) -> str:
    names = [name for name in repo.files if re.fullmatch(r"tests/(?:test_\w+|conftest)\.py", name)]
    return _rows("File|Covers", ((f"`{name}`", _purpose(repo, name)) for name in names))


def generate_cli(repo: Repo) -> str:
    def rows() -> Iterator[tuple[str, str, str]]:
        for name, command in load_cli().items():
            yield f"`amphi {name}`", "", command.help
            for option in command.options:
                yield "", f"`{option.label}`", option.help

    return _rows("Command|Argument or option|Meaning", rows())


def generate_config(repo: Repo) -> str:
    return _rows(
        "Key|Type|Default when left out",
        (
            (f"`{item.section}.{item.name}`", f"`{item.type}`", f"`{item.default}`")
            for item in load_settings()
        ),
    )


def generate_dependencies(repo: Repo) -> str:
    project = repo.project["project"]
    groups = {"runtime": project["dependencies"], **project.get("optional-dependencies", {})}
    rows = [("Python", project["requires-python"], "runtime")]
    for group, requirements in groups.items():
        for requirement in requirements:
            name = re.match(r"[\w.-]+", requirement)
            package = name[0] if name else requirement
            version = requirement[len(package) :] or "any"
            rows.append((package, version, group if group == "runtime" else f"`{group}` extra"))
    return _rows("Package|Version|Needed for", ((f"`{a}`", f"`{b}`", c) for a, b, c in rows))


def generate_imports(repo: Repo) -> str:
    """Mermaid graph of the imports between Amphi's own modules, read from the source."""
    modules = {
        name.removesuffix(".py").removesuffix("/__init__").replace("/", "."): name
        for name in repo.packages
    }
    edges: set[tuple[str, str, bool]] = set()
    for module, name in modules.items():
        tree = repo.tree(name)
        if tree is None:
            continue
        eager = {id(node) for node in tree.body}
        for node in ast.walk(tree):
            targets: list[str] = []
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                inner = [f"{node.module}.{alias.name}" for alias in node.names]
                targets = [item for item in inner if item in modules] or [node.module]
            edges.update((module, target, id(node) in eager) for target in targets)
    known = {(a, b, e) for a, b, e in edges if b in modules and a != b}
    known -= {(a, b, False) for a, b, eager in known if eager}
    lines = ["```mermaid", "flowchart LR"]
    folders: dict[str, list[str]] = {}
    for name in modules.values():
        folders.setdefault(posixpath.dirname(name), []).append(name)
    ids = {name: re.sub(r"\W", "_", module) for module, name in modules.items()}
    linked = {modules[item] for a, b, _ in known for item in (a, b)}
    for index, (folder, names) in enumerate(folders.items()):
        lines.append(f'  subgraph folder{index}["{folder}/"]')
        lines += [f'    {ids[n]}["{posixpath.basename(n)}"]' for n in names if n in linked]
        lines.append("  end")
    for source, target, at_import in sorted(known):
        arrow = "-->" if at_import else "-.->"
        lines.append(f"  {ids[modules[source]]} {arrow} {ids[modules[target]]}")
    return "\n".join([*lines, "```"])


GENERATORS: dict[str, Callable[[Repo], str]] = {
    "tree": generate_tree,
    "modules": generate_modules,
    "tests": generate_tests,
    "cli": generate_cli,
    "config": generate_config,
    "dependencies": generate_dependencies,
    "imports": generate_imports,
}


def blocks(text: str) -> Iterator[tuple[str, int, int]]:
    """(name, first line, last line) between generated markers, as indexes into the lines."""
    opened: tuple[str, int] | None = None
    for index, line in enumerate(text.split("\n")):
        if mark := _GENERATED.match(line):
            if not mark[1]:
                opened = mark[2], index + 1
            elif opened and opened[0] == mark[2]:
                yield (*opened, index)
                opened = None


def check_generated(repo: Repo) -> Iterator[Problem]:
    found = set()
    for doc in repo.living:
        lines = doc.text.split("\n")
        for name, start, end in blocks(doc.text):
            found.add(name)
            if name not in GENERATORS:
                yield Problem(doc.path, start, "generated", f"nothing generates {name!r}")
            elif "\n".join(lines[start:end]) != GENERATORS[name](repo):
                message = f"{name} is out of date: run python scripts/check_docs.py --write"
                yield Problem(doc.path, start, "generated", message)
    for name in sorted(set(GENERATORS) - found):
        yield Problem(STATUS, 1, "generated", f"no living document has the {name} block")


def write_generated(repo: Repo) -> list[str]:
    """Refresh every generated block. Returns the documents that changed."""
    changed = []
    for doc in repo.living:
        lines = doc.text.split("\n")
        for name, start, end in reversed(list(blocks(doc.text))):
            if name in GENERATORS:
                lines[start:end] = GENERATORS[name](repo).split("\n")
        text = "\n".join(lines)
        if text != doc.text:
            (repo.root / doc.path).write_bytes(text.encode("utf-8"))
            changed.append(doc.path)
    return changed


# --- Command line ------------------------------------------------------------------------


def run_checks(repo: Repo, base: str) -> list[Problem]:
    cli = load_cli()
    found = [
        *check_sources(repo),
        *check_links(repo),
        *check_paths(repo),
        *check_commands(repo, cli),
        *check_configuration(repo, load_settings()),
        *check_dependencies(repo),
        *check_status(repo),
        *check_features(repo, cli),
        *check_mermaid(repo),
        *check_changelog(repo, base),
        *check_generated(repo),
    ]
    return sorted(set(found))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Find documentation that no longer matches.")
    parser.add_argument("--write", action="store_true", help="refresh the generated blocks first")
    parser.add_argument("--base", default="HEAD", help="Git ref the changelog is compared with")
    parser.add_argument("--hook", action="store_true", help="run as a Claude Code PreToolUse hook")
    args = parser.parse_args(argv)
    if args.hook:
        command = json.load(sys.stdin).get("tool_input", {}).get("command", "")
        if not _COMMIT.search(command):
            return 0
    sys.path.insert(0, str(ROOT))
    missing = [name for name in ("typer", "yaml", "psutil") if not importlib.util.find_spec(name)]
    if missing:
        # Exit code 3 does not block a commit: the environment is wrong, not the documents.
        print(
            f"documentation not checked: {sys.executable} has no {', '.join(missing)}. "
            'Activate the virtual environment, or run: python -m pip install -e ".[dev]"',
            file=sys.stderr,
        )
        return 3
    repo = Repo(ROOT)
    if args.write:
        for name in write_generated(repo):
            print(f"updated {name}")
        repo = Repo(ROOT)
    problems = run_checks(repo, args.base)
    out = sys.stderr if args.hook else sys.stdout
    for problem in problems:
        print(problem, file=out)
    print(f"{len(repo.documents)} documents checked, {len(problems)} problems", file=out)
    if not problems:
        return 0
    return 2 if args.hook else 1


if __name__ == "__main__":
    raise SystemExit(main())
