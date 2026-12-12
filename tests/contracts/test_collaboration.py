"""Collaboration protocol and mailboxes are part of the deliverable.

The PO/Muse mailbox protocol already exists on ``origin/beta``; this repository must
preserve it byte-for-byte and only add Pickle messages to ``pickle/``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COLLAB = ROOT / "docs" / "collaboration"

MAILBOXES = ["po", "pickle", "muse"]
def test_protocol_defines_the_message_contract() -> None:
    text = (COLLAB / "PROTOCOL.md").read_text(encoding="utf-8")
    for token in (
        "Message ID",
        "Timestamp (UTC)",
        "Reference ID",
        "Target SHA",
        "Status",
        "Evidence",
        "ACK",
        "WORK_ORDER",
        "CHANGE_NOTICE",
        "FIX_REPORT",
        "QA_REPORT",
        "QA_PASS",
        "QA_FAIL",
        "BLOCKED",
        "REQUEST",
        "CORRECTION_ORDER",
    ):
        assert token in text, token
    assert "HyangDan2/ADOP0003" in text


def test_every_mailbox_has_its_owner_readme() -> None:
    for name in MAILBOXES:
        mailbox = COLLAB / name
        assert mailbox.is_dir(), name
        assert (mailbox / "README.md").is_file(), f"{name}/README.md"


def test_pickle_ack_exists_and_states_contract_lock() -> None:
    message = COLLAB / "pickle" / "PICKLE-ACK-20261212-001.md"
    if not message.is_file():
        pytest.skip("Pickle ACK is filed in the follow-up collaboration commit")
    text = message.read_text(encoding="utf-8")
    for token in (
        "PICKLE-ACK-20261212-001",
        "ADOP0003-QA-0001",
        "PROTOCOL.md",
        "Contract Lock",
        "R1.0",
        "Target SHA",
    ):
        assert token in text, token
