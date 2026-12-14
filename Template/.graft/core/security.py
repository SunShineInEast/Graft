"""Enforce the project file scope for AI actions and the project inventory."""

from fnmatch import fnmatchcase
from pathlib import Path, PureWindowsPath

from core.config import get_setting
from core.project_files import resolve_project_path


_PRIVATE = {".graft", ".git", "__pycache__"}
_READ_ACTIONS = {"READ", "SLICE", "TAIL", "FIND"}
_READABLE_LOGS = {(".graft", "logs", name) for name in ("bug_report.log", "last_run.log")}


class FileScope:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.patterns = tuple(pattern.casefold().replace("\\", "/").removeprefix("./").rstrip("/")
                              for pattern in get_setting("protected_paths"))

    @staticmethod
    def _parts(path):
        return tuple(part.casefold() for part in path.parts)

    def _protected(self, parts):
        # Match basenames at any depth, including dotfiles, and project-relative globs.
        for pattern in self.patterns:
            names = ("/".join(parts[:index]) for index in range(1, len(parts) + 1)) if "/" in pattern else parts
            if any(fnmatchcase(name, pattern) for name in names):
                return True
        return False

    def resolve(self, path, action):
        target = resolve_project_path(self.root, path, allow_root=action in {"TREE", "FIND"})
        relative = PureWindowsPath(path)
        requested = self._parts(relative)
        actual = self._parts(target.relative_to(self.root))
        allowed_log = action in _READ_ACTIONS and requested in _READABLE_LOGS and actual == requested
        private = _PRIVATE.intersection(requested) or _PRIVATE.intersection(actual)
        if (private and not allowed_log) or self._protected(requested) or self._protected(actual):
            raise ValueError("Access to a protected project path is denied")
        if target != self.root.joinpath(*relative.parts):
            raise ValueError("Aliases to project files are not allowed")
        if target.is_file() and target.stat().st_nlink > 1:
            raise ValueError("Hard-linked project files are not allowed")
        return target

    def visible(self, path):
        try:
            self.resolve(path.relative_to(self.root), "TREE")
        except (OSError, ValueError, RuntimeError):
            return False
        return not path.is_symlink()
