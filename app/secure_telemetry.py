"""Prototype Secure Telemetry Layer with HMAC-SHA256 Authentication and Anti-Replay Defense."""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import math
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from .exceptions import SecurityViolationError


@dataclass
class SecurePacket:
    sequence: int
    timestamp_s: float
    drone_id: str
    payload: Dict[str, Any]
    signature: str


def _is_real_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _canonical_message(sequence: int, timestamp_s: float, drone_id: str, payload: Dict[str, Any]) -> bytes:
    payload_str = json.dumps(payload, sort_keys=True, allow_nan=False)
    return f"{sequence}:{timestamp_s:.3f}:{drone_id}:{payload_str}".encode("utf-8")


class SecureTelemetryManager:
    """Manages telemetry authentication, message integrity, and anti-replay verification."""

    def __init__(
        self,
        shared_key: bytes = b"AEROPULSE_X_DEFENCE_PROTOTYPE_KEY_2026",
        drone_id: str = "UAV-ALPHA-01",
        max_allowed_time_drift_s: float = 10.0,
    ):
        if not isinstance(shared_key, (bytes, bytearray)) or len(shared_key) == 0:
            raise SecurityViolationError("Shared key must be non-empty bytes", error_code="INVALID_KEY")
        if not isinstance(drone_id, str) or not drone_id.strip():
            raise SecurityViolationError("drone_id must be a non-empty string", error_code="INVALID_DRONE_ID")
        if not _is_real_number(max_allowed_time_drift_s) or not math.isfinite(max_allowed_time_drift_s) or max_allowed_time_drift_s <= 0:
            raise SecurityViolationError(
                "max_allowed_time_drift_s must be a positive finite number",
                error_code="INVALID_TIME_DRIFT",
            )

        self.shared_key: bytes = bytes(shared_key)
        self.drone_id: str = drone_id
        self.outbound_sequence: int = 0
        self.highest_inbound_sequence: int = -1
        self.max_allowed_time_drift_s: float = float(max_allowed_time_drift_s)

    def rotate_key(self, new_key: bytes) -> None:
        if not isinstance(new_key, (bytes, bytearray)) or len(new_key) < 16:
            raise SecurityViolationError("Key must be at least 16 bytes", error_code="INVALID_KEY_LENGTH")
        self.shared_key = bytes(new_key)

    def sign_telemetry(self, telemetry: Dict[str, Any]) -> SecurePacket:
        if not isinstance(telemetry, dict):
            raise SecurityViolationError("Telemetry payload must be a dict", error_code="INVALID_PAYLOAD")

        # Round timestamp before signing so packet.timestamp_s matches the signed representation.
        timestamp_s = round(time.time(), 3)
        next_sequence = self.outbound_sequence + 1
        payload_copy = copy.deepcopy(telemetry)

        try:
            message_bytes = _canonical_message(next_sequence, timestamp_s, self.drone_id, payload_copy)
        except (TypeError, ValueError) as exc:
            raise SecurityViolationError(
                "Telemetry payload must be finite and JSON-serializable",
                error_code="INVALID_PAYLOAD",
            ) from exc

        self.outbound_sequence = next_sequence
        signature = hmac.new(self.shared_key, message_bytes, hashlib.sha256).hexdigest()

        return SecurePacket(
            sequence=self.outbound_sequence,
            timestamp_s=timestamp_s,
            drone_id=self.drone_id,
            payload=payload_copy,
            signature=signature,
        )

    def verify_and_unpack(
        self,
        packet: SecurePacket,
        expected_drone_id: Optional[str] = None,
    ) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        if not isinstance(packet, SecurePacket):
            return False, None, "INVALID_PACKET"

        if not isinstance(packet.sequence, int) or isinstance(packet.sequence, bool) or packet.sequence <= 0:
            return False, None, "INVALID_SEQUENCE_NUMBER"

        if packet.sequence <= self.highest_inbound_sequence:
            return False, None, "REPLAY_DETECTED_STALE_SEQUENCE"

        if not isinstance(packet.drone_id, str) or not packet.drone_id.strip():
            return False, None, "INVALID_DRONE_ID"

        if expected_drone_id is not None and packet.drone_id != expected_drone_id:
            return False, None, "DRONE_ID_MISMATCH"

        if not _is_real_number(packet.timestamp_s) or not math.isfinite(packet.timestamp_s):
            return False, None, "TIMESTAMP_NON_FINITE"

        now = time.time()
        if abs(now - float(packet.timestamp_s)) > self.max_allowed_time_drift_s:
            return False, None, "TIMESTAMP_DRIFT_EXCEEDED"

        if not isinstance(packet.payload, dict):
            return False, None, "INVALID_PAYLOAD"

        if not isinstance(packet.signature, str) or not packet.signature:
            return False, None, "INVALID_SIGNATURE_FORMAT"

        try:
            expected_message = _canonical_message(
                packet.sequence,
                float(packet.timestamp_s),
                packet.drone_id,
                packet.payload,
            )
        except (TypeError, ValueError):
            return False, None, "INVALID_PAYLOAD"

        expected_signature = hmac.new(self.shared_key, expected_message, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(packet.signature, expected_signature):
            return False, None, "HMAC_SIGNATURE_MISMATCH_TAMPERED"

        self.highest_inbound_sequence = packet.sequence
        return True, copy.deepcopy(packet.payload), "AUTHENTICATED_AND_VERIFIED"

    def verify_packet(
        self,
        packet: SecurePacket,
        expected_drone_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        valid, payload, _ = self.verify_and_unpack(packet, expected_drone_id=expected_drone_id)
        return payload if valid else None


# Alias for backwards compatibility
SecureTelemetryProtocol = SecureTelemetryManager
