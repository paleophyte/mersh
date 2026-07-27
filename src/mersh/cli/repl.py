"""prompt_toolkit REPL for mersh (ported from pyskinny run_cli.py)."""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import sys
import threading
from contextlib import contextmanager

from prompt_toolkit import PromptSession
from prompt_toolkit.application.current import get_app, get_app_or_none
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.patch_stdout import patch_stdout

try:
    from prompt_toolkit.application import run_in_terminal as ptk_run_in_terminal
except Exception:  # PTK v2 fallback
    from prompt_toolkit.shortcuts import run_in_terminal as ptk_run_in_terminal  # type: ignore

_PTK_IMMEDIATE = threading.local()
_PTK_IMMEDIATE.active = False

DEFAULT_PROMPT = "mersh# "


@contextmanager
def ptk_immediate_logs():
    prev = getattr(_PTK_IMMEDIATE, "active", False)
    _PTK_IMMEDIATE.active = True
    try:
        yield
    finally:
        _PTK_IMMEDIATE.active = prev


def run_in_terminal_safe(fn) -> None:
    app = get_app_or_none()
    if app is None or app.is_done:
        fn()
        return

    loop = getattr(app, "loop", None) or getattr(app, "_loop", None)
    if loop is None or not getattr(loop, "is_running", lambda: False)():
        fn()
        return

    def _on_loop():
        try:
            res = ptk_run_in_terminal(fn)
            if inspect.isawaitable(res):
                asyncio.create_task(res)
        except Exception:
            pass

    loop.call_soon_threadsafe(_on_loop)


class PTKConsoleHandler(logging.Handler):
    def __init__(self, *, formatter, flt=None, level=logging.NOTSET):
        super().__init__(level)
        self.setFormatter(formatter)
        if flt:
            self.addFilter(flt)
        self._closing = False

    def emit(self, record: logging.LogRecord) -> None:
        if self._closing:
            return
        msg = self.format(record)
        if getattr(_PTK_IMMEDIATE, "active", False):
            print(msg, file=sys.stdout, flush=True)
            return
        run_in_terminal_safe(lambda: print(msg, file=sys.stdout, flush=True))

    def close(self):
        self._closing = True
        super().close()


def configure_logging(log_level: int, message_level: int):
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    for h in list(root.handlers):
        if h.__class__.__name__ in {"PTKConsoleHandler", "StreamHandler"}:
            root.removeHandler(h)

    class OnlyMessageFilter(logging.Filter):
        def filter(self, rec):
            return rec.levelno == message_level

    class NotMessageFilter(logging.Filter):
        def filter(self, rec):
            return rec.levelno != message_level

    msg_fmt = logging.Formatter("%(message)s")
    std_fmt = logging.Formatter("%(asctime)s [%(levelname)-7s] %(name)-22s: %(message)s")

    msg_h = PTKConsoleHandler(formatter=msg_fmt, flt=OnlyMessageFilter(), level=logging.DEBUG)
    std_h = PTKConsoleHandler(formatter=std_fmt, flt=NotMessageFilter(), level=log_level)
    root.addHandler(msg_h)
    root.addHandler(std_h)


def run_cli_repl(shell, prompt_str: str | None = None):
    def current_prompt() -> str:
        if prompt_str is not None:
            return prompt_str
        if hasattr(shell, "prompt_str"):
            return shell.prompt_str()
        return DEFAULT_PROMPT

    def keep_running():
        stop_ev = getattr(getattr(shell, "client", None), "stop_event", None)
        return not (stop_ev and stop_ev.is_set())

    try:
        kb = KeyBindings()

        @kb.add("?", eager=True)
        def _(event):
            buf = event.current_buffer
            text_before = buf.document.text_before_cursor
            p = current_prompt()
            query = (text_before + "?") if not (text_before and text_before[-1].isspace()) else (text_before + " ?")

            def do_help():
                sys.stdout.write(f"{p}{text_before}?")
                sys.stdout.write("\n")
                with ptk_immediate_logs():
                    shell.exec_line(query)
                sys.stdout.write("\n")
                sys.stdout.flush()

            run_in_terminal_safe(do_help)

        @kb.add("tab", eager=True)
        def _(event):
            app = get_app()
            buf = event.current_buffer
            text_before = buf.document.text_before_cursor
            p = current_prompt()
            stripped = text_before.rstrip()
            ends_with_space = len(text_before) > 0 and text_before[-1].isspace()
            tokens = stripped.split() if stripped else []
            if ends_with_space:
                tokens = tokens + [""]

            cands = shell.candidates_for(tokens) if hasattr(shell, "candidates_for") else []

            def bell():
                try:
                    app.bell()
                except Exception:
                    sys.stdout.write("\a")
                    sys.stdout.flush()

            if not cands:
                bell()
                return

            partial = tokens[-1] if tokens else ""
            if len(cands) == 1:
                full = cands[0]
                if partial:
                    buf.delete_before_cursor(count=len(partial))
                buf.insert_text(full + " ")
                return

            common = os.path.commonprefix(cands)
            if common and len(common) > len(partial):
                if partial:
                    buf.delete_before_cursor(count=len(partial))
                buf.insert_text(common)
                return

            bell()

            def echo_line():
                sys.stdout.write(f"{p}{text_before}")
                sys.stdout.write("\n")
                sys.stdout.flush()

            run_in_terminal_safe(echo_line)

        session = PromptSession(key_bindings=kb)
        shell.log("Press '?' for help. Type 'exit' to quit.")

        while keep_running():
            try:
                with patch_stdout():
                    line = session.prompt(current_prompt())
            except (EOFError, KeyboardInterrupt):
                break

            s = (line or "").strip()
            if s in ("q", "Q"):
                break
            try:
                shell.exec_line(s)
            except SystemExit:
                break

    except Exception:
        shell.log("Type '?' and press enter for help. Type 'exit' to quit.")
        while keep_running():
            try:
                line = input(current_prompt())
            except (EOFError, KeyboardInterrupt):
                break
            s = (line or "").strip()
            if s in ("q", "Q"):
                break
            try:
                shell.exec_line(s)
            except SystemExit:
                break
