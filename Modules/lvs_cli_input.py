from __future__ import annotations

import builtins
import codecs
import os
import select
import sys
import termios
import tty
from typing import List

from Modules.lvs_cli_compat import BackRequested


class TerminalInputAdapter:
    """Terminal input handling for CLI prompts and Back/Esc semantics."""

    def input(self, prompt: str, *, allow_back: bool = True) -> str:
        value = self.interactive_input(prompt) if sys.stdin.isatty() else builtins.input(prompt)
        if allow_back and self.is_back_input(value):
            raise BackRequested()
        return value

    def choose(self, prompt: str, choices: dict[str, str]) -> str:
        if sys.stdin.isatty() and sys.stdout.isatty():
            return self.interactive_input(prompt, choices=choices)
        return self.input(prompt)

    def interactive_input(self, prompt: str, *, choices: dict[str, str] | None = None) -> str:
        sys.stdout.write(prompt)
        sys.stdout.flush()
        fd = sys.stdin.fileno()
        old_attrs = termios.tcgetattr(fd)
        buffer: List[str] = []
        keys = list(choices or {})
        selected = None
        decoder = codecs.getincrementaldecoder(sys.stdin.encoding or "utf-8")(errors="replace")

        def clear_selection() -> None:
            sys.stdout.write("\r\033[2K" + prompt)
            sys.stdout.flush()

        try:
            tty.setcbreak(fd)
            while True:
                raw = os.read(fd, 1)
                if not raw:
                    raise EOFError
                char = decoder.decode(raw)
                if not char:
                    continue
                if char == "\x03":
                    raise KeyboardInterrupt
                if char == "\x04":
                    raise EOFError
                if char == "\x1b":
                    sequence = self.read_pending_escape_sequence(fd)
                    if sequence:
                        if keys and sequence in {"[A", "OA", "[D", "OD", "[B", "OB", "[C", "OC"}:
                            move = -1 if sequence[-1] in "AD" else 1
                            selected = (selected + move) % len(keys) if selected is not None else (0 if move > 0 else len(keys) - 1)
                            buffer.clear()
                            clear_selection()
                            sys.stdout.write(choices[keys[selected]])
                            sys.stdout.flush()
                        continue
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                    raise BackRequested()
                if char in {"\r", "\n"}:
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                    return keys[selected] if selected is not None else "".join(buffer)
                if char in {"\x7f", "\b"}:
                    if selected is not None:
                        selected = None
                        clear_selection()
                    if buffer:
                        buffer.pop()
                        sys.stdout.write("\b \b")
                        sys.stdout.flush()
                    continue
                if char.isprintable() or char == "\t":
                    if selected is not None:
                        selected = None
                        clear_selection()
                    buffer.append(char)
                    sys.stdout.write(char)
                    sys.stdout.flush()
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)

    def read_pending_escape_sequence(self, fd: int | None = None) -> str:
        fd = sys.stdin.fileno() if fd is None else fd
        sequence = ""
        while True:
            ready, _, _ = select.select([fd], [], [], 0.05)
            if not ready:
                return sequence
            raw = os.read(fd, 1)
            if not raw:
                return sequence
            char = raw.decode("ascii", errors="replace")
            sequence += char
            if char.isalpha() or char == "~":
                return sequence

    def is_back_input(self, value: str) -> bool:
        text = str(value or "")
        normalized = text.strip().lower()
        return text == "\x1b" or normalized in {"esc", "escape", "back"}


class InputCompatibilityMixin:
    """Compatibility delegates for legacy launcher input helper methods."""

    def _input_cli_adapter(self) -> TerminalInputAdapter:
        adapter = getattr(self, "input_cli", None)
        if adapter is None:
            adapter = TerminalInputAdapter()
            self.input_cli = adapter
        return adapter

    def _input(self, prompt: str, *, allow_back: bool = True) -> str:
        return self._input_cli_adapter().input(prompt, allow_back=allow_back)

    def _interactive_input(self, prompt: str) -> str:
        return self._input_cli_adapter().interactive_input(prompt)

    def _choose_cli_menu(self, prompt: str, choices: dict[str, str]) -> str:
        return self._input_cli_adapter().choose(prompt, choices)

    def _read_pending_escape_sequence(self) -> str:
        return self._input_cli_adapter().read_pending_escape_sequence()

    def _is_back_input(self, value: str) -> bool:
        return self._input_cli_adapter().is_back_input(value)
