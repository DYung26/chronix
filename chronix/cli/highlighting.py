"""Live syntax highlighting for REPL input matching Chronix's horological palette."""

import re

from prompt_toolkit.document import Document
from prompt_toolkit.lexers import Lexer
from prompt_toolkit.styles import Style

_TOKEN_RE = re.compile(r"\s+|&&|;|--[A-Za-z][\w-]*|\S+")
_CHAIN_SEPARATORS = {"&&", ";"}

chronix_style = Style.from_dict(
    {
        # Input lexer classes
        "command": "fg:#e89b3c bold",
        "unknown-command": "fg:#f05252",
        "flag": "fg:#38b2ac",
        "separator": "fg:#686d7a",
        # Prompt tokens
        "prompt.glyph": "fg:#e89b3c bold",
        "prompt.name": "fg:#f3f2ee bold",
        "prompt.arrow": "fg:#686d7a",
        # Bottom status toolbar
        "bottom-toolbar": "bg:#14171c fg:#a1a5b0",
        "toolbar.live": "bg:#14171c fg:#34d399 bold",
        "toolbar.accent": "bg:#14171c fg:#e89b3c bold",
        "toolbar.warn": "bg:#14171c fg:#f59e0b bold",
        "toolbar.danger": "bg:#14171c fg:#f05252 bold",
        "toolbar.muted": "bg:#14171c fg:#686d7a",
        # Completion menu
        "completion-menu": "bg:#14171c fg:#f3f2ee",
        "completion-menu.completion": "bg:#14171c fg:#a1a5b0",
        "completion-menu.completion.current": "bg:#232833 fg:#e89b3c bold",
        "completion-menu.meta.completion": "bg:#14171c fg:#686d7a",
        "completion-menu.meta.completion.current": "bg:#232833 fg:#f3f2ee",
        "scrollbar.background": "bg:#14171c",
        "scrollbar.button": "bg:#4c515d",
    }
)


class ChronixCommandLexer(Lexer):
    """Highlights command names and --flags as the user types in the REPL."""

    def __init__(self, known_commands: frozenset[str]):
        self._known_commands = known_commands

    def lex_document(self, document: Document):
        lines = document.lines

        def get_line(lineno: int):
            return _tokenize_line(lines[lineno], self._known_commands)

        return get_line


def _tokenize_line(line: str, known_commands: frozenset[str]) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    expect_command = True

    for match in _TOKEN_RE.finditer(line):
        text = match.group()

        if text.isspace():
            tokens.append(("", text))
        elif text in _CHAIN_SEPARATORS:
            tokens.append(("class:separator", text))
            expect_command = True
        elif text.startswith("--"):
            tokens.append(("class:flag", text))
        elif expect_command:
            style = "class:command" if text in known_commands else "class:unknown-command"
            tokens.append((style, text))
            expect_command = False
        else:
            tokens.append(("", text))

    return tokens
