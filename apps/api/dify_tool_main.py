"""Fail-closed import target; use the dedicated runner for configured startup."""

from apps.api.dify_tool_app import create_dify_tool_app

app = create_dify_tool_app()
