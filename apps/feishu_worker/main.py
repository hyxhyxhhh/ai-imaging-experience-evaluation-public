"""Default-off command entry point for the Feishu worker process."""

from __future__ import annotations

import logging

from apps.feishu_worker.config import (
    FeishuWorkerConfigurationError,
    FeishuWorkerSettings,
)
from apps.feishu_worker.runtime import (
    FEISHU_WORKER_RUNTIME_EXIT_CODES,
    build_feishu_worker_runtime,
)
from provider_adapters.feishu_sdk import FeishuSdkRuntimeError

_OUTBOUND_LOGGERS = (
    "imaging_domain.feishu_worker",
    "imaging_domain.feishu_outbound",
)


class _FeishuOutboundLogHandler(logging.StreamHandler):
    """Marker preventing duplicate payload-free operational handlers."""


def _configure_outbound_logging() -> None:
    """Expose only the payload-free outbound operational metrics at INFO."""

    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    for name in _OUTBOUND_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(handler, _FeishuOutboundLogHandler) for handler in logger.handlers):
            handler = _FeishuOutboundLogHandler()
            handler.setFormatter(formatter)
            logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False


def main() -> int:
    try:
        settings = FeishuWorkerSettings.from_environment()
        if not settings.enabled:
            print("FEISHU_WORKER_DISABLED")
            return 0
        _configure_outbound_logging()
        build_feishu_worker_runtime(settings).run()
    except FeishuWorkerConfigurationError as exc:
        print(str(exc))
        return 2
    except FeishuSdkRuntimeError as exc:
        code = str(exc)
        print(code)
        return FEISHU_WORKER_RUNTIME_EXIT_CODES.get(code, 2)
    except Exception:
        print("FEISHU_WORKER_FAILED")
        return 2
    return 0
