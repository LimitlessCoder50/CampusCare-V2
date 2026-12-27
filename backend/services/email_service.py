from __future__ import annotations

import html
import logging
import smtplib
import uuid
from email.message import EmailMessage
from typing import Any

import httpx

from backend.config import settings
from backend.database import format_person_name, get_db, utc_now_iso
from backend.services.workflow import format_request_type_display

logger = logging.getLogger("campuscare.email")


def _record_email_log(
    work_request_id: str | None,
    recipient_email: str,
    subject: str,
    provider: str,
    status: str,
    provider_response: str,
) -> None:
    try:
        with get_db() as db:
            db.execute(
                """
                INSERT INTO email_logs (
                    id, work_request_id, recipient_email, subject,
                    provider, status, provider_response, created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(uuid.uuid4()),
                    work_request_id,
                    recipient_email,
                    subject,
                    provider,
                    status,
                    (provider_response or "")[:1000],
                    utc_now_iso(),
                ),
            )
    except Exception as exc:  # pragma: no cover
        logger.warning("Failed to record email_logs entry: %s", exc)


def _send_via_mailjet(
    recipient_email: str,
    recipient_name: str,
    subject: str,
    text_body: str,
    html_body: str,
) -> tuple[str, str]:
    """Single-responsibility Mailjet REST API v3.1 transport (HTTPS port 443)."""
    payload = {
        "Messages": [
            {
                "From": {"Email": settings.MAILJET_FROM_EMAIL, "Name": settings.MAILJET_FROM_NAME},
                "To": [{"Email": recipient_email, "Name": recipient_name}],
                "Subject": subject,
                "TextPart": text_body,
                "HTMLPart": html_body,
            }
        ]
    }
    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                "https://api.mailjet.com/v3.1/send",
                auth=(settings.MAILJET_API_KEY, settings.MAILJET_API_SECRET),
                json=payload,
            )
        msg_ok = 200 <= resp.status_code < 300
        if msg_ok:
            try:
                mj_data = resp.json()
                first_msg = (mj_data.get("Messages") or [{}])[0]
                if str(first_msg.get("Status") or "").lower() not in ("", "success"):
                    msg_ok = False
            except ValueError:
                pass
        return ("sent" if msg_ok else "failed"), f"HTTP {resp.status_code}: {resp.text[:300]}"
    except Exception as exc:
        logger.warning("Mailjet delivery failed for %s: %s", recipient_email, exc)
        return "failed", str(exc)


def _send_via_smtp(
    recipient_email: str,
    subject: str,
    text_body: str,
    html_body: str,
) -> tuple[str, str]:
    """Single-responsibility SMTP transport (local development fallback)."""
    from_cfg = (settings.SMTP_FROM_EMAIL or "").strip()
    if "@" in from_cfg:
        from_addr, from_name = from_cfg, settings.MAILJET_FROM_NAME
    else:
        from_addr, from_name = settings.SMTP_USERNAME, (from_cfg or settings.MAILJET_FROM_NAME)

    smtp_pass = settings.SMTP_PASSWORD.replace(" ", "")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"{from_name} <{from_addr}>"
    msg["To"] = recipient_email
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")
    try:
        if settings.SMTP_PORT == 465 and not settings.SMTP_USE_TLS:
            with smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as server:
                server.login(settings.SMTP_USERNAME, smtp_pass)
                server.send_message(msg)
        else:
            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as server:
                server.ehlo()
                if settings.SMTP_USE_TLS:
                    server.starttls()
                    server.ehlo()
                server.login(settings.SMTP_USERNAME, smtp_pass)
                server.send_message(msg)
        return "sent", f"Delivered via {settings.SMTP_HOST}:{settings.SMTP_PORT}"
    except Exception as exc:
        logger.warning("SMTP delivery failed for %s: %s", recipient_email, exc)
        return "failed", str(exc)


def send_email_message(
    *,
    recipient_email: str,
    recipient_name: str,
    subject: str,
    text_body: str,
    html_body: str,
    work_request_id: str | None = None,
    simulated_note: str | None = None,
) -> dict[str, str]:
    """
    Shared DRY email dispatcher supporting Mailjet REST API v3.1, SMTP fallback,
    and local simulated mode. Always records delivery in `email_logs`.
    """
    if settings.MAILJET_API_KEY and settings.MAILJET_API_SECRET:
        provider = "mailjet"
        delivery_status, detail = _send_via_mailjet(recipient_email, recipient_name, subject, text_body, html_body)
    elif settings.SMTP_HOST and settings.SMTP_USERNAME and settings.SMTP_PASSWORD:
        provider = "smtp"
        delivery_status, detail = _send_via_smtp(recipient_email, subject, text_body, html_body)
    else:
        provider = "simulated"
        delivery_status = "simulated"
        detail = simulated_note or "Email provider not configured (local demo mode)."
        logger.info("[CampusCare Email Simulated] To: %s | Subject: %s | %s", recipient_email, subject, detail)

    _record_email_log(work_request_id, recipient_email, subject, provider, delivery_status, detail)
    return {"provider": provider, "status": delivery_status, "detail": detail}


def send_admin_pending_request_alert(work_request: dict[str, Any]) -> None:
    """
    FastAPI BackgroundTask: sends a Gmail/Email alert to MESO Admin whenever a new
    Pending work request is submitted. Never raises so form submission stays resilient.
    """
    recipient = settings.ADMIN_ALERT_EMAIL
    recipient_name = settings.ADMIN_DEFAULT_NAME
    try:
        with get_db(readonly=True) as db:
            adm = db.fetch_one(
                "SELECT first_name, middle_name, last_name, email FROM admin_users WHERE is_active = TRUE ORDER BY created_at ASC LIMIT 1"
            )
            if adm and adm.get("email"):
                recipient = adm["email"]
                recipient_name = format_person_name(adm.get("first_name"), adm.get("middle_name"), adm.get("last_name")) or recipient_name
    except Exception:
        pass
    tracking_code = work_request.get("tracking_code", "N/A")
    req_id = work_request.get("id")
    office = work_request.get("requesting_office", "")
    requested_by = work_request.get("requested_by") or format_person_name(
        work_request.get("requester_first_name"),
        work_request.get("requester_middle_name"),
        work_request.get("requester_last_name"),
    )
    req_type = format_request_type_display(
        work_request.get("request_type"), work_request.get("request_type_other")
    )
    location = work_request.get("location", "")
    description = work_request.get("description_of_work", "")
    date_start = work_request.get("date_start", "")
    date_finish = work_request.get("date_finish", "")
    review_url = f"{settings.APP_BASE_URL}/admin?ticket={req_id}"

    subject = f"[CampusCare V2] New Pending Work Request: {tracking_code} ({req_type})"

    text_body = (
        f"New EVSU-OC MESO Work Request Pending Review\n"
        f"=============================================\n"
        f"Tracking Code: {tracking_code}\n"
        f"Requesting Office: {office}\n"
        f"Requested By: {requested_by}\n"
        f"Type of Request: {req_type}\n"
        f"Location: {location}\n"
        f"Target Schedule: {date_start} to {date_finish}\n"
        f"Description: {description}\n\n"
        f"Review & Triage directly in MESO Admin Dashboard:\n"
        f"{review_url}\n"
    )

    html_body = f"""
    <div style="font-family: Arial, sans-serif; max-width: 620px; margin: 0 auto; color: #161b22; border: 1px solid #e2e6ec; border-radius: 8px; overflow: hidden;">
      <div style="background: #800000; color: #ffffff; padding: 18px 24px;">
        <div style="font-size: 13px; opacity: 0.9;">EVSU Ormoc Campus — Maintenance &amp; Engineering Services Office</div>
        <h2 style="margin: 6px 0 0; font-size: 20px;">New Pending Work Request: {html.escape(tracking_code)}</h2>
      </div>
      <div style="padding: 20px 24px; background: #ffffff;">
        <p style="margin-top: 0;">A new maintenance work request has been submitted and is awaiting MESO Admin triage.</p>
        <table style="width: 100%; border-collapse: collapse; font-size: 14px; margin: 16px 0;">
          <tr><td style="padding: 7px 0; color: #525d6d; width: 38%;">Tracking Code</td><td style="padding: 7px 0; font-weight: 700;">{html.escape(tracking_code)}</td></tr>
          <tr><td style="padding: 7px 0; color: #525d6d;">Requesting Office</td><td style="padding: 7px 0;">{html.escape(office)}</td></tr>
          <tr><td style="padding: 7px 0; color: #525d6d;">Requested By</td><td style="padding: 7px 0;">{html.escape(requested_by)}</td></tr>
          <tr><td style="padding: 7px 0; color: #525d6d;">Type of Request</td><td style="padding: 7px 0;">{html.escape(req_type)}</td></tr>
          <tr><td style="padding: 7px 0; color: #525d6d;">Location</td><td style="padding: 7px 0;">{html.escape(location)}</td></tr>
          <tr><td style="padding: 7px 0; color: #525d6d;">Requested Dates</td><td style="padding: 7px 0;">{html.escape(str(date_start))} to {html.escape(str(date_finish))}</td></tr>
        </table>
        <div style="background: #f6f7f9; border-left: 3px solid #800000; padding: 12px 14px; font-size: 14px; margin-bottom: 20px;">
          <strong>Description of Work:</strong><br/>{html.escape(description)}
        </div>
        <a href="{html.escape(review_url)}" style="display: inline-block; background: #800000; color: #ffffff; text-decoration: none; padding: 11px 20px; border-radius: 6px; font-weight: 600;">
          Open Triage Panel
        </a>
      </div>
    </div>
    """

    send_email_message(
        recipient_email=recipient,
        recipient_name=recipient_name,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        work_request_id=req_id,
        simulated_note=f"Email provider not configured (local demo mode). Review URL: {review_url}",
    )


def send_admin_otp_email(
    admin_name: str,
    recipient_email: str,
    otp_code: str,
    purpose: str = "password_reset",
) -> dict[str, str]:
    """DRY helper: sends a 6-digit verification OTP to the MESO Admin's registered Gmail/email."""
    is_email_change = purpose == "email_change"
    action_title = "Email Change Verification Code" if is_email_change else "Password Reset Verification Code"
    action_phrase = "verify your identity before updating your email address" if is_email_change else "confirm your MESO Admin password reset"
    subject = f"[CampusCare V2] MESO Admin {'Email Change' if is_email_change else 'Password Reset'} OTP"

    text_body = (
        f"Hello {admin_name},\n\n"
        f"Your CampusCare V2 verification code to {action_phrase} is: {otp_code}\n\n"
        f"This code expires in 5 minutes and allows a maximum of 3 verification attempts.\n"
        f"If you did not request this, please ignore this email.\n"
    )
    html_body = f"""
    <div style="font-family: Arial, sans-serif; max-width: 540px; margin: 0 auto; color: #161b22; border: 1px solid #e2e6ec; border-radius: 8px; overflow: hidden;">
      <div style="background: #800000; color: #ffffff; padding: 18px 24px;">
        <div style="font-size: 13px; opacity: 0.9;">CampusCare V2 &middot; MESO Admin Security</div>
        <h2 style="margin: 6px 0 0; font-size: 20px;">{html.escape(action_title)}</h2>
      </div>
      <div style="padding: 22px 24px; background: #ffffff;">
        <p style="margin-top: 0;">Hello <strong>{html.escape(admin_name)}</strong>,</p>
        <p>Use the 6-digit verification code below to {html.escape(action_phrase)}:</p>
        <div style="text-align: center; margin: 20px 0; padding: 16px; background: #fdf2f2; border: 1px solid #e5b8b8; border-radius: 8px;">
          <span style="font-size: 30px; font-weight: 700; letter-spacing: 6px; color: #800000;">{html.escape(otp_code)}</span>
        </div>
        <p style="font-size: 13px; color: #525d6d; margin-bottom: 0;">
          This code expires in <strong>5 minutes</strong> and allows up to <strong>3 attempts</strong>.
          If you did not request this, you can safely ignore this message.
        </p>
      </div>
    </div>
    """
    return send_email_message(
        recipient_email=recipient_email,
        recipient_name=admin_name,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        work_request_id=None,
        simulated_note="Email provider not configured (OTP not logged for security).",
    )


def send_admin_invite_email(
    recipient_email: str,
    temp_password: str,
    invited_by_name: str | None = None,
) -> dict[str, str]:
    """Sends a new MESO Admin onboarding invitation with login link and temporary password."""
    login_url = f"{settings.APP_BASE_URL.rstrip('/')}/admin"
    subject = "[CampusCare V2] Your MESO Admin Account Invitation"
    inviter_line = f" by {invited_by_name}" if invited_by_name else ""

    text_body = (
        f"Hello,\n\n"
        f"You have been added as a MESO Admin on CampusCare V2 (EVSU-OC){inviter_line}.\n\n"
        f"Sign in using the link and temporary password below. After signing in, you will be prompted "
        f"to enter your name and set a new personal password before accessing the dashboard.\n\n"
        f"Login URL: {login_url}\n"
        f"Email: {recipient_email}\n"
        f"Temporary Password: {temp_password}\n\n"
        f"If you did not expect this invitation, please contact the EVSU-OC MESO Super Admin.\n"
    )

    html_body = f"""
    <div style="font-family: Arial, sans-serif; max-width: 560px; margin: 0 auto; color: #161b22; border: 1px solid #e2e6ec; border-radius: 8px; overflow: hidden;">
      <div style="background: #800000; color: #ffffff; padding: 18px 24px;">
        <div style="font-size: 13px; opacity: 0.9;">EVSU Ormoc Campus &middot; CampusCare V2</div>
        <h2 style="margin: 6px 0 0; font-size: 20px;">MESO Admin Account Invitation</h2>
      </div>
      <div style="padding: 22px 24px; background: #ffffff;">
        <p style="margin-top: 0;">You have been added as a <strong>MESO Admin</strong>{html.escape(inviter_line)}.</p>
        <p>Sign in with your email and temporary password below. You will be prompted to set your name and a new password immediately after signing in.</p>
        <div style="margin: 18px 0; padding: 16px; background: #fdf2f2; border: 1px solid #e5b8b8; border-radius: 8px;">
          <div style="font-size: 12px; color: #525d6d; text-transform: uppercase; letter-spacing: 0.04em;">Temporary Password</div>
          <div style="font-size: 24px; font-weight: 700; letter-spacing: 2px; color: #800000; margin-top: 4px; font-family: monospace;">{html.escape(temp_password)}</div>
        </div>
        <p style="margin: 20px 0;">
          <a href="{html.escape(login_url)}" style="display: inline-block; background: #800000; color: #ffffff; text-decoration: none; padding: 11px 20px; border-radius: 6px; font-weight: 600;">
            Sign In to MESO Admin
          </a>
        </p>
        <p style="font-size: 12px; color: #525d6d; margin-bottom: 0;">
          Login link: <a href="{html.escape(login_url)}" style="color: #800000;">{html.escape(login_url)}</a>
        </p>
      </div>
    </div>
    """
    return send_email_message(
        recipient_email=recipient_email,
        recipient_name=recipient_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        work_request_id=None,
        simulated_note="Email provider not configured (temporary password not logged for security).",
    )
