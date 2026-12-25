"""Журнал событий."""

from src.common import state


def add(text):
    try:
        if state.S is not None:
            state.S.add_event(text)
    except Exception:
        pass
