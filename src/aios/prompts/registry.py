"""
Prompt registry — load, version, and retrieve prompts by name.

Domain repos register their prompts; the registry resolves them by name.
Prompts can be plain text files (.txt), Jinja2 templates (.j2),
or Python string templates.
"""

from pathlib import Path
from string import Template
from typing import Any


class PromptRegistry:
    """
    File-backed prompt registry.

    Loads prompts from a directory; supports {variable} substitution.
    """

    def __init__(self, prompt_dir: Path) -> None:
        self.prompt_dir = prompt_dir
        self._cache: dict[str, str] = {}

    def get(self, name: str, variables: dict[str, Any] | None = None) -> str:
        """
        Retrieve a prompt by name, with optional variable substitution.

        Looks for: <name>.txt, <name>.j2, <name>.md (in that order).
        """
        raw = self._load(name)
        if variables:
            return Template(raw).safe_substitute(variables)
        return raw

    def register(self, name: str, content: str) -> None:
        """Register a prompt string directly (useful for tests)."""
        self._cache[name] = content

    def _load(self, name: str) -> str:
        if name in self._cache:
            return self._cache[name]
        for suffix in (".txt", ".j2", ".md"):
            path = self.prompt_dir / f"{name}{suffix}"
            if path.exists():
                content = path.read_text()
                self._cache[name] = content
                return content
        raise FileNotFoundError(f"Prompt not found: {name!r} in {self.prompt_dir}")

    def list_prompts(self) -> list[str]:
        """Return all available prompt names (without extension)."""
        names = set(self._cache.keys())
        for path in self.prompt_dir.glob("*"):
            if path.suffix in (".txt", ".j2", ".md"):
                names.add(path.stem)
        return sorted(names)
