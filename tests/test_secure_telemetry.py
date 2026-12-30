# Tests for HMAC-SHA256 authenticated telemetry and anti-replay defense.
import pytest
from app.secure_telemetry import SecureTelemetryManager, SecurePacket, SecurityViolationError


def test_secure_telemetry_valid_authentication():
    sec = SecureTelemetryManager(shared_key=b"TEST_KEY_123", drone_id="UAV-01")
    data = {"Engine_RPM": 3000.0, "CHT": 195.0, "Health": "Normal"}

    packet = sec.sign_telemetry(data)
    assert packet.sequence == 1
    assert len(packet.signature) == 64

    is_valid, payload, status = sec.verify_and_unpack(packet)
    assert is_valid is True
    assert payload == data
    assert status == "AUTHENTICATED_AND_VERIFIED"


def test_secure_telemetry_anti_replay_rejection():
    sec = SecureTelemetryManager(shared_key=b"TEST_KEY_123", drone_id="UAV-01")
    data = {"Engine_RPM": 3000.0}

    packet1 = sec.sign_telemetry(data)
    is_valid1, _, _ = sec.verify_and_unpack(packet1)
    assert is_valid1 is True

    # Attempt replay of packet 1
    is_valid_replay, _, status = sec.verify_and_unpack(packet1)
    assert is_valid_replay is False
    assert status == "REPLAY_DETECTED_STALE_SEQUENCE"


def test_secure_telemetry_tamper_rejection():
    sec = SecureTelemetryManager(shared_key=b"TEST_KEY_123", drone_id="UAV-01")
    data = {"Engine_RPM": 3000.0, "CHT": 195.0}

    packet = sec.sign_telemetry(data)
    # Attacker tampers with payload
    packet.payload["CHT"] = 999.0

    is_valid, _, status = sec.verify_and_unpack(packet)
    assert is_valid is False
    assert status == "HMAC_SIGNATURE_MISMATCH_TAMPERED"


def test_secure_telemetry_timestamp_rounding_consistency(monkeypatch):
    # Half-millisecond boundary where float formatting and round(..., 3) could diverge
    boundary_ts = 1700000000.1235
    monkeypatch.setattr("app.secure_telemetry.time.time", lambda: boundary_ts)

    sec = SecureTelemetryManager(shared_key=b"TEST_KEY_123", drone_id="UAV-01")
    packet = sec.sign_telemetry({"Engine_RPM": 3100.0})

    is_valid, payload, status = sec.verify_and_unpack(packet)
    assert is_valid is True
    assert payload == {"Engine_RPM": 3100.0}
    assert status == "AUTHENTICATED_AND_VERIFIED"


@pytest.mark.parametrize("bad_ts", [float("nan"), float("inf"), float("-inf"), True, "1700000000"])
def test_secure_telemetry_rejects_non_finite_timestamp(bad_ts):
    sec = SecureTelemetryManager(shared_key=b"TEST_KEY_123", drone_id="UAV-01")
    packet = sec.sign_telemetry({"Engine_RPM": 3000.0})
    packet.timestamp_s = bad_ts  # type: ignore[assignment]

    is_valid, payload, status = sec.verify_and_unpack(packet)
    assert is_valid is False
    assert payload is None
    assert status == "TIMESTAMP_NON_FINITE"
    assert sec.highest_inbound_sequence == -1


def test_secure_telemetry_rejects_drift_without_advancing_replay_window(monkeypatch):
    now = 1700000000.0
    monkeypatch.setattr("app.secure_telemetry.time.time", lambda: now)
    sec = SecureTelemetryManager(shared_key=b"TEST_KEY_123", drone_id="UAV-01", max_allowed_time_drift_s=5.0)
    packet = sec.sign_telemetry({"Engine_RPM": 3000.0})

    monkeypatch.setattr("app.secure_telemetry.time.time", lambda: now + 12.0)
    is_valid, payload, status = sec.verify_and_unpack(packet)
    assert is_valid is False
    assert payload is None
    assert status == "TIMESTAMP_DRIFT_EXCEEDED"
    assert sec.highest_inbound_sequence == -1


@pytest.mark.parametrize("bad_seq", [0, -1, True, "1"])
def test_secure_telemetry_rejects_invalid_sequence(bad_seq):
    sec = SecureTelemetryManager(shared_key=b"TEST_KEY_123", drone_id="UAV-01")
    packet = sec.sign_telemetry({"Engine_RPM": 3000.0})
    packet.sequence = bad_seq  # type: ignore[assignment]

    is_valid, payload, status = sec.verify_and_unpack(packet)
    assert is_valid is False
    assert payload is None
    assert status == "INVALID_SEQUENCE_NUMBER"


def test_secure_telemetry_drone_id_binding_and_malformed_fields():
    sec = SecureTelemetryManager(shared_key=b"TEST_KEY_123", drone_id="UAV-01")
    packet = sec.sign_telemetry({"Engine_RPM": 3000.0})

    is_valid, payload, status = sec.verify_and_unpack(packet, expected_drone_id="UAV-02")
    assert is_valid is False
    assert payload is None
    assert status == "DRONE_ID_MISMATCH"

    packet_blank_id = SecurePacket(
        sequence=1,
        timestamp_s=packet.timestamp_s,
        drone_id="   ",
        payload={"Engine_RPM": 3000.0},
        signature=packet.signature,
    )
    assert sec.verify_and_unpack(packet_blank_id) == (False, None, "INVALID_DRONE_ID")

    packet_bad_sig = SecurePacket(
        sequence=1,
        timestamp_s=packet.timestamp_s,
        drone_id="UAV-01",
        payload={"Engine_RPM": 3000.0},
        signature="",
    )
    assert sec.verify_and_unpack(packet_bad_sig) == (False, None, "INVALID_SIGNATURE_FORMAT")


def test_secure_telemetry_payload_isolation_nan_guard_and_key_rotation():
    sec = SecureTelemetryManager(shared_key=b"TEST_KEY_123", drone_id="UAV-01")

    with pytest.raises(SecurityViolationError):
        sec.sign_telemetry({"CHT": float("nan")})
    assert sec.outbound_sequence == 0

    source = {"Engine_RPM": 3000.0}
    packet = sec.sign_telemetry(source)
    source["Engine_RPM"] = 9999.0
    is_valid, unpacked, status = sec.verify_and_unpack(packet)
    assert is_valid is True
    assert unpacked == {"Engine_RPM": 3000.0}
    assert status == "AUTHENTICATED_AND_VERIFIED"

    with pytest.raises(SecurityViolationError):
        sec.rotate_key(b"short")

    pre_rotation_packet = sec.sign_telemetry({"Engine_RPM": 3050.0})
    sec.rotate_key(b"NEW_ROTATED_SECRET_KEY_2026_OK")
    old_valid, _, old_status = sec.verify_and_unpack(pre_rotation_packet)
    assert old_valid is False
    assert old_status == "HMAC_SIGNATURE_MISMATCH_TAMPERED"

    new_valid, _, new_status = sec.verify_and_unpack(sec.sign_telemetry({"Engine_RPM": 3100.0}))
    assert new_valid is True
    assert new_status == "AUTHENTICATED_AND_VERIFIED"
