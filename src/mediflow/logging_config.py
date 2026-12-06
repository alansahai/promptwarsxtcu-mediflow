"""Structured logging setup. The application does not use print."""

import logging


def configure_logging(level: str) -> None:
    """Configure the root logger once.

    Args:
        level: Logging level name such as INFO or WARNING. Unknown names fall
            back to INFO so a bad environment variable cannot silence errors
            by crashing startup.
    """
    resolved = getattr(logging, level.upper(), None)
    if not isinstance(resolved, int):
        resolved = logging.INFO
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=resolved,
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
        )
    root.setLevel(resolved)
