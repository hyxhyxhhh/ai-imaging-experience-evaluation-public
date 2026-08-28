"""Legacy Demo compatibility target.

TASK-004 introduces ``apps.api.formal_main`` as the formal local-MVP target.
This module intentionally keeps the original import and Uvicorn target stable
for offline regression and rollback only.
"""

from apps.api.legacy import AppContainer, create_app

app = create_app()

__all__ = ["AppContainer", "app", "create_app"]
