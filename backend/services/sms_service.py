from __future__ import annotations

import logging
import re
import uuid
from typing import Any

import httpx

from backend.config import settings
from backend.database import get_db, utc_now_iso
from backend.security import format_sms_phone

logger = logging.getLogger("campuscare.sms")


def _mask_otp_text(text: str) -> str:
    return re.sub(r"(OTP:\s*)\d{6}", r"\1******", text or "")


# Open-Closed Principle: extend SMS payload formats without modifying send_sms()
_PAYLOAD_BUILDERS = {
    "simple": lambda phone, msg: {"to": phone, "message": msg},
    "legacy": lambda phone, msg: {"phoneNumbers": [phone], "message": msg},
    "standard": lambda phone, msg: {"phoneNumbers": [phone], "textMessage": {"text": msg}},
}


def _build_gateway_auth() -> tuple[dict[str, str], tuple[str, str] | None]:
    headers: dict[str, str] = {"Content-Type": "application/json"}
    auth: tuple[str, str] | None = None
    mode = settings.SMS_GATEWAY_AUTH_MODE
    if mode == "bearer" and settings.SMS_GATEWAY_API_KEY:
        headers["Authorization"] = f"Bearer {settings.SMS_GATEWAY_API_KEY}"
    elif mode == "header" and settings.SMS_GATEWAY_API_KEY:
        headers[settings.SMS_GATEWAY_API_KEY_HEADER or "X-API-Key"] = settings.SMS_GATEWAY_API_KEY
    elif mode == "basic" and settings.SMS_GATEWAY_USERNAME:
        auth = (settings.SMS_GATEWAY_USERNAME, settings.SMS_GATEWAY_PASSWORD)
    return headers, auth


def _build_sms_payload(e164_phone: str, message: str) -> dict[str, Any]:
    builder = _PAYLOAD_BUILDERS.get(settings.SMS_GATEWAY_PAYLOAD_FORMAT, _PAYLOAD_BUILDERS["standard"])
    payload: dict[str, Any] = builder(e164_phone, message)
    if settings.SMS_SIM_NUMBER is not None:
        payload["simNumber"] = settings.SMS_SIM_NUMBER
    return payload


def send_sms(
    *,
    recipient_phone: str,
    message: str,
    purpose: str,
    work_request_id: str | None = None,
    personnel_id: str | None = None,
    recipient_name: str | None = None,
    masked_log_message: str | None = None,
) -> dict[str, Any]:
    """
    Sends an SMS via the Android SMS Gateway HTTP API (Cloud or Local) and logs every
    attempt in `sms_logs`. Falls back gracefully to simulated logging when unconfigured.
    """
    e164_phone = format_sms_phone(recipient_phone)
    status = "simulated"
    status_code: int | None = None
    gateway_response = ""

    if settings.SMS_GATEWAY_URL:
        headers, auth = _build_gateway_auth()
        payload = _build_sms_payload(e164_phone, message)

        try:
            with httpx.Client(timeout=float(settings.SMS_GATEWAY_TIMEOUT_SECONDS)) as client:
                resp = client.post(
                    settings.SMS_GATEWAY_URL,
                    json=payload,
                    headers=headers,
                    auth=auth,
                )
            status_code = resp.status_code
            gateway_response = resp.text[:500]
            status = "sent" if 200 <= resp.status_code < 300 else "failed"
        except Exception as exc:
            logger.warning("Android SMS Gateway request failed for %s: %s", recipient_phone, exc)
            status = "failed"
            gateway_response = str(exc)[:500]
    else:
        logger.info("[CampusCare SMS Simulated] (%s) To %s (%s): %s", purpose, recipient_name or "", recipient_phone, message)
        status = "simulated"
        gateway_response = "SMS_GATEWAY_URL not configured (local demo mode)"

    # Never store raw OTP digits in sms_logs (mask both message_body and gateway_response)
    stored_message = masked_log_message if masked_log_message else _mask_otp_text(message)
    stored_response = _mask_otp_text(gateway_response) if purpose == "otp" else gateway_response

    log_id = str(uuid.uuid4())
    created_at = utc_now_iso()
    try:
        with get_db() as db:
            db.execute(
                """
                INSERT INTO sms_logs (
                    id, work_request_id, personnel_id, recipient_name, recipient_phone,
                    purpose, message_body, status, gateway_status_code, gateway_response, created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    log_id,
                    work_request_id,
                    personnel_id,
                    recipient_name,
                    recipient_phone,
                    purpose,
                    stored_message,
                    status,
                    status_code,
                    stored_response,
                    created_at,
                ),
            )
    except Exception as exc:  # pragma: no cover
        logger.warning("Failed to write sms_logs record: %s", exc)

    return {
        "id": log_id,
        "recipient_phone": recipient_phone,
        "status": status,
        "gateway_status_code": status_code,
        "gateway_response": gateway_response,
    }
