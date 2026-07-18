"""Application package initialisation.

This module ensures the project's loggers share the same handlers and log
level as the ``uvicorn.error`` logger so that messages emitted via
``logging.getLogger("san-nas.*")`` appear alongside the rest of Uvicorn's
output.  When Uvicorn is not configuring the logging subsystem (for example
when the modules are imported in isolation), the code falls back to a basic
``logging`` configuration at ``INFO`` level.
"""

from __future__ import annotations

import logging


def _configure_package_logging() -> None:
    """Attach the ``san-nas`` loggers to the Uvicorn error handlers."""

    package_logger = logging.getLogger("san-nas")

    # Avoid re-configuring if handlers are already attached (for example when
    # tests or a host application set things up explicitly).
    if package_logger.handlers:
        return

    uvicorn_logger = logging.getLogger("uvicorn.error")

    if uvicorn_logger.handlers:
        for handler in uvicorn_logger.handlers:
            package_logger.addHandler(handler)
        package_logger.setLevel(uvicorn_logger.level or logging.INFO)
        package_logger.propagate = False
        return

    # Fallback when Uvicorn has not configured logging yet (e.g. direct module
    # usage or unit tests).  ``basicConfig`` is a no-op if handlers already
    # exist on the root logger.
    logging.basicConfig(level=logging.INFO)
    package_logger.setLevel(logging.INFO)


_configure_package_logging()
