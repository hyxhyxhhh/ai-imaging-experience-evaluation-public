"""Export deterministic JSON Schema for the offline Feishu SDK boundary."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from contracts.feishu import (
    Ag23RunResolution,
    FeishuCallbackAck,
    FeishuCardDeliveryAudit,
    FeishuCardProjection,
    FeishuInboundIdentityKey,
    FeishuIngressAudit,
    FeishuV2MessageReceiveEnvelope,
)
from imaging_domain.feishu_live import FeishuLiveEvidence
from imaging_domain.feishu_onboarding import FeishuOnboardingEvidence

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "feishu" / "contracts"

MODELS: dict[str, type[BaseModel]] = {
    "ag23-run-resolution": Ag23RunResolution,
    "callback-ack": FeishuCallbackAck,
    "card-delivery-audit": FeishuCardDeliveryAudit,
    "identity-key": FeishuInboundIdentityKey,
    "ingress-audit": FeishuIngressAudit,
    "live-evidence": FeishuLiveEvidence,
    "message-receive-v2": FeishuV2MessageReceiveEnvelope,
    "onboarding-evidence": FeishuOnboardingEvidence,
    "public-card-projection": FeishuCardProjection,
}


def render_contracts() -> dict[str, bytes]:
    return {
        f"{name}.schema.json": (
            json.dumps(
                model.model_json_schema(by_alias=True),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n"
        ).encode()
        for name, model in sorted(MODELS.items())
    }


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for name, content in render_contracts().items():
        (OUTPUT / name).write_bytes(content)


if __name__ == "__main__":
    main()
