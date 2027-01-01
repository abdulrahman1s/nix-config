"""Which files are indexed, and as what.

The rules are deliberately conservative: anything that looks like a credential,
a dependency tree, a cache or a generated artefact is left out, and symlinks
are never followed (they could point outside the chosen folders).
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
from dataclasses import dataclass
from typing import Iterator

DOCS = "docs"
CODE = "code"

# File kinds, as shown to the user and used by the type filter.
DOCUMENT, PDF, IMAGE, AUDIO, VIDEO, SOURCE = "document", "pdf", "image", "audio", "video", "code"
KINDS = (DOCUMENT, PDF, IMAGE, AUDIO, VIDEO, SOURCE)

TEXT_EXT = {"txt", "text", "md", "markdown", "rst", "org", "tex", "adoc"}
HTML_EXT = {"html", "htm", "xhtml"}
OFFICE_EXT = {
    "docx", "odt", "rtf", "doc", "pptx", "odp", "ppt", "xlsx", "ods", "xls", "epub", "csv", "tsv",
}
DOCUMENT_EXT = TEXT_EXT | HTML_EXT | OFFICE_EXT
IMAGE_EXT = {"jpg", "jpeg", "png", "webp", "gif", "bmp", "tif", "tiff", "heic", "heif", "avif"}
AUDIO_EXT = {"mp3", "flac", "wav", "m4a", "aac", "ogg", "oga", "opus", "wma", "aiff", "aif", "mka", "amr"}
VIDEO_EXT = {
    "mp4", "mkv", "mov", "webm", "avi", "m4v", "mpg", "mpeg", "wmv", "flv", "m2ts", "mts", "3gp", "ogv",
}
CODE_EXT = {
    "py", "pyi", "rs", "go", "c", "h", "cc", "cpp", "cxx", "hpp", "hh", "hxx", "inc", "m", "mm",
    "java", "kt", "kts", "scala", "groovy", "cs", "fs", "vb", "swift", "dart",
    "js", "jsx", "mjs", "cjs", "ts", "tsx", "mts", "cts", "vue", "svelte", "astro",
    "rb", "php", "pl", "pm", "lua", "r", "jl", "ex", "exs", "erl", "hs", "ml", "mli", "clj", "cljs",
    "lisp", "el", "scm", "zig", "nim", "cr", "d", "pas", "f90", "f", "asm", "s", "v", "sv", "vhd",
    "sh", "bash", "zsh", "fish", "ps1", "bat", "cmd", "awk",
    "nix", "tf", "hcl", "sql", "graphql", "gql", "proto", "thrift", "cmake", "mk", "gradle",
    "css", "scss", "sass", "less", "kdl", "toml", "yaml", "yml", "ini", "cfg", "conf",
    "gd", "shader", "glsl", "hlsl", "wgsl", "ipynb", "qml", "pwn",
}
CODE_NAMES = {
    "makefile", "dockerfile", "containerfile", "cmakelists.txt", "justfile", "rakefile", "gemfile",
    "vagrantfile", "procfile", "meson.build", "build.gradle", "sconstruct",
}
# A repository's own prose is searched with its code.
CODE_PROSE_EXT = {"md", "markdown", "rst", "txt", "adoc", "org"}

# Directories that hold dependencies, build output or caches, in any root.
SKIP_DIRS = {
    "node_modules", "bower_components", "jspm_packages", "vendor", "third_party", "thirdparty",
    "target", "build", "dist", "out", "obj", "_build", "deps", "bazel-bin", "bazel-out",
    "__pycache__", "venv", "env", "virtualenv", "site-packages", "__pypackages__",
    "result", "zig-cache", "zig-out", "coverage", "htmlcov", "pods", "deriveddata",
    "cache", "caches", "tmp", "temp", "logs", "secrets", "credentials", "private_keys",
    "lost+found", "$recycle.bin", "system volume information",
}
SKIP_DIR_PREFIXES = ("cmake-build-", "result-")

# A folder below a root holding one of these is a software project: in a document root only its
# PDFs, office documents and recordings are read, never its source, prose or assets. Version
# control alone does not make a project (a notes folder kept in git is still notes).
PROJECT_MARKERS = {
    "package.json", "cargo.toml", "pyproject.toml", "setup.py", "go.mod", "cmakelists.txt", "pom.xml",
    "build.gradle", "build.gradle.kts", "configure.ac", "meson.build", "node_modules", "gemfile",
    "composer.json", "pubspec.yaml",
}

SECRET_NAMES = {
    ".env", ".netrc", ".npmrc", ".pypirc", ".htpasswd", "htpasswd", "shadow", "wallet.dat",
    "authorized_keys", "known_hosts", "credentials", "credentials.json", "token.json",
    "kubeconfig", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "secring.gpg", "keyring",
}
SECRET_EXT = {
    "pem", "key", "p12", "pfx", "p8", "ppk", "jks", "keystore", "kdbx", "kdb", "gpg", "pgp", "asc",
    "age", "ovpn", "crt", "cer", "der", "csr", "token", "secret", "vault",
}
# Whole words in a file name ("api-keys.txt", "passwords 2024.docx").
SECRET_WORDS = {
    "secret", "secrets", "password", "passwords", "passwd", "credential", "credentials",
    "apikey", "apikeys", "privatekey", "passphrase", "mnemonic",
}
SECRET_PHRASES = ("api_key", "api-key", "private_key", "private-key", "client_secret", "service-account",
                  "service_account", "access_token", "auth_token", "recovery-code", "recovery_code",
                  "recovery code", "backup-code", "backup_code", "backup code", "seed-phrase", "seed_phrase",
                  "seed phrase")
PRIVATE_KEY_MARK = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")

GENERATED_SUFFIXES = (
    ".min.js", ".min.css", ".min.mjs", ".bundle.js", ".map", ".lock", "-lock.json", "-lock.yaml",
    ".pb.go", "_pb2.py", "_pb2_grpc.py", ".g.dart", ".freezed.dart", ".designer.cs", ".snap",
    ".generated.ts", ".generated.cs", ".d.ts.map", ".tfstate", ".tfstate.backup",
)
GENERATED_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "cargo.lock", "flake.lock",
                   "poetry.lock", "uv.lock", "composer.lock", "gemfile.lock", "go.sum"}

MAX_CODE_BYTES = 1 << 20          # bigger source files are machine-made
MAX_TEXT_BYTES = 32 << 20         # plain text, HTML and CSV documents
MAX_OFFICE_BYTES = 256 << 20
MAX_PDF_BYTES = 1 << 30
MAX_IMAGE_BYTES = 128 << 20
MIN_IMAGE_BYTES = 2048            # icons and placeholders

_WORD = re.compile(r"[a-z0-9]+")


def extension(name: str) -> str:
    return name.rsplit(".", 1)[1].lower() if "." in name[1:] else ""


def looks_secret(name: str) -> bool:
    lower = name.lower()
    if lower in SECRET_NAMES or lower.startswith(".env"):
        return True
    if extension(lower) in SECRET_EXT:
        return True
    if any(phrase in lower for phrase in SECRET_PHRASES):
        return True
    stem = lower.rsplit(".", 1)[0] if "." in lower else lower
    return any(word in SECRET_WORDS for word in _WORD.findall(stem))


def looks_generated(name: str) -> bool:
    lower = name.lower()
    return lower in GENERATED_NAMES or lower.endswith(GENERATED_SUFFIXES)


def skip_dir(name: str) -> bool:
    lower = name.lower()
    return name.startswith(".") or lower in SKIP_DIRS or lower.startswith(SKIP_DIR_PREFIXES)


def classify(name: str, size: int, collection: str, in_project: bool = False) -> str | None:
    """The kind a file is indexed as, or None when it is left out."""
    if name.startswith(".") or size <= 0 or looks_secret(name) or looks_generated(name):
        return None
    ext = extension(name)
    if collection == CODE:
        if ext in CODE_EXT or ext in CODE_PROSE_EXT or name.lower() in CODE_NAMES:
            return SOURCE if size <= MAX_CODE_BYTES else None
        return None
    if ext == "pdf":
        return PDF if size <= MAX_PDF_BYTES else None
    if ext in AUDIO_EXT:
        return AUDIO
    if ext in VIDEO_EXT:
        return VIDEO
    if ext in DOCUMENT_EXT:
        if in_project and ext not in OFFICE_EXT - {"csv", "tsv"}:
            return None
        limit = MAX_OFFICE_BYTES if ext in OFFICE_EXT - {"csv", "tsv"} else MAX_TEXT_BYTES
        return DOCUMENT if size <= limit else None
    if ext in IMAGE_EXT and not in_project:
        return IMAGE if MIN_IMAGE_BYTES <= size <= MAX_IMAGE_BYTES else None
    return None


def has_private_key(head: bytes) -> bool:
    return PRIVATE_KEY_MARK.search(head) is not None


def looks_binary(head: bytes) -> bool:
    return b"\0" in head


def looks_minified(text: str) -> bool:
    """Bundled or minified text: a few enormous lines."""
    lines = text.count("\n") + 1
    return len(text) > 4000 and len(text) / lines > 400


@dataclass(frozen=True)
class Found:
    path: str
    kind: str
    size: int
    mtime_ns: int


def _stat_found(path: str, name: str, collection: str, in_project: bool) -> Found | None:
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    kind = classify(name, st.st_size, collection, in_project)
    return Found(path, kind, st.st_size, st.st_mtime_ns) if kind else None


def _git_files(repo: str, git: str) -> list[str] | None:
    """Tracked and untracked-but-not-ignored files of a repository, or None when git cannot say."""
    try:
        done = subprocess.run(
            [git, "-C", repo, "-c", "core.quotepath=off", "ls-files", "-z", "--cached", "--others",
             "--exclude-standard"],
            capture_output=True, timeout=120,
            # Read-only and independent of the user's own git settings.
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    return [name.decode("utf-8", "surrogateescape") for name in done.stdout.split(b"\0") if name]


def walk(root: str, collection: str, git: str = "git", should_stop=lambda: False) -> Iterator[Found]:
    """Every indexable file under `root`. Code roots honour .gitignore inside repositories."""
    stack: list[tuple[str, bool]] = [(root, False)]
    while stack:
        if should_stop():
            return
        folder, in_project = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        names = {entry.name.lower() for entry in entries}
        if "cachedir.tag" in names:
            continue
        if collection == CODE and ".git" in names:
            listed = _git_files(folder, git)
            if listed is not None:
                for relative in listed:
                    parts = relative.split("/")
                    if any(skip_dir(part) for part in parts[:-1]):
                        continue
                    found = _stat_found(os.path.join(folder, relative), parts[-1], collection, False)
                    if found:
                        yield found
                continue
        if collection == DOCS and not in_project and folder != root and names & PROJECT_MARKERS:
            in_project = True
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if not skip_dir(entry.name):
                        stack.append((entry.path, in_project))
                elif entry.is_file(follow_symlinks=False):
                    found = _stat_found(entry.path, entry.name, collection, in_project)
                    if found:
                        yield found
            except OSError:
                continue
