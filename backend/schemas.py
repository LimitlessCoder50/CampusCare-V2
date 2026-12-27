from __future__ import annotations

import re
from typing import Literal
from pydantic import BaseModel, Field, field_validator

from backend.config import VALID_MATERIALS, VALID_PERSONNEL_STATUSES, VALID_REQUEST_TYPES
from backend.security import is_valid_phone, normalize_phone, validate_strong_password

_CANONICAL_SPECS = {s.lower(): s for s in VALID_REQUEST_TYPES}


def sanitize_single_line(v: str) -> str:
    """Strips control chars, HTML angle brackets, and collapses excessive whitespace."""
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", v or "")
    cleaned = cleaned.replace("<", "").replace(">", "")
    return re.sub(r"\s+", " ", cleaned).strip()


def sanitize_multiline(v: str) -> str:
    """Strips control chars (preserving newlines) and HTML angle brackets."""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+", "", v or "")
    cleaned = cleaned.replace("<", "").replace(">", "")
    return cleaned.strip()


def capitalize_name(v: str) -> str:
    """Sanitizes a name field and capitalizes the first letter of each word/hyphenated part."""
    cleaned = sanitize_single_line(v)
    if not cleaned:
        return ""
    return re.sub(r"(^|[\s\-'])([a-z])", lambda m: m.group(1) + m.group(2).upper(), cleaned)


def sanitize_specialization(v: str) -> str:
    """Sanitizes a specialization string, preserves standard labels, and capitalizes the first letter."""
    cleaned = sanitize_single_line(v)
    if not cleaned:
        return ""
    canon = _CANONICAL_SPECS.get(cleaned.lower())
    if canon:
        return canon
    return cleaned[0].upper() + cleaned[1:]


def _clean_required_name(v: str, label: str) -> str:
    cleaned = capitalize_name(v)
    if len(cleaned) < 1:
        raise ValueError(f"{label} is required.")
    return cleaned


def _clean_optional_middle(v: str | None) -> str | None:
    if v is None:
        return None
    cleaned = capitalize_name(v)
    return cleaned or None


def _clean_specializations(values: list[str]) -> list[str]:
    deduped: list[str] = []
    seen_lower: set[str] = set()
    for raw in values:
        for part in str(raw).split(","):
            spec = sanitize_specialization(part)
            if not spec:
                continue
            if len(spec) > 60:
                raise ValueError("Each specialization must be 60 characters or fewer.")
            key = spec.lower()
            if key not in seen_lower:
                seen_lower.add(key)
                deduped.append(spec)
    if not deduped:
        raise ValueError("Select or enter at least one specialization.")
    standard_lower = {"electrical", "plumbing", "repair and maintenance", "others"}
    if "others" in seen_lower and not any(s.lower() not in standard_lower for s in deduped):
        raise ValueError("Please specify the other specialization when 'Others' is selected.")
    deduped = [s for s in deduped if s.lower() != "others"]
    if not deduped:
        raise ValueError("Select or enter at least one specialization.")
    return deduped


class AdminLoginRequest(BaseModel):
    email: str = Field(..., min_length=1, max_length=254)
    password: str = Field(..., min_length=1, max_length=200)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        return v.strip().lower()


class AdminCreateRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        email = v.strip().lower()
        if "@" not in email or "." not in email.split("@")[-1] or " " in email:
            raise ValueError("Enter a valid email address.")
        return email


class AdminStatusUpdateRequest(BaseModel):
    is_active: bool


class AdminCompleteSetupRequest(BaseModel):
    first_name: str = Field(..., min_length=1, max_length=80)
    middle_name: str | None = Field(default=None, max_length=80)
    last_name: str = Field(..., min_length=1, max_length=80)
    new_password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("first_name")
    @classmethod
    def clean_first(cls, v: str) -> str:
        return _clean_required_name(v, "First name")

    @field_validator("middle_name")
    @classmethod
    def clean_middle(cls, v: str | None) -> str | None:
        return _clean_optional_middle(v)

    @field_validator("last_name")
    @classmethod
    def clean_last(cls, v: str) -> str:
        return _clean_required_name(v, "Last name")

    @field_validator("new_password")
    @classmethod
    def check_password_strength(cls, v: str) -> str:
        ok, err = validate_strong_password(v)
        if not ok:
            raise ValueError(err)
        return v


class AdminProfileUpdateRequest(BaseModel):
    first_name: str = Field(..., min_length=1, max_length=80)
    middle_name: str | None = Field(default=None, max_length=80)
    last_name: str = Field(..., min_length=1, max_length=80)
    email: str = Field(..., min_length=5, max_length=254)
    email_change_token: str | None = None

    @field_validator("first_name")
    @classmethod
    def clean_first(cls, v: str) -> str:
        return _clean_required_name(v, "First name")

    @field_validator("middle_name")
    @classmethod
    def clean_middle(cls, v: str | None) -> str | None:
        return _clean_optional_middle(v)

    @field_validator("last_name")
    @classmethod
    def clean_last(cls, v: str) -> str:
        return _clean_required_name(v, "Last name")

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        email = v.strip().lower()
        if "@" not in email or "." not in email.split("@")[-1]:
            raise ValueError("Enter a valid email address.")
        return email


class SignatoryUpdateEntry(BaseModel):
    prefix_title: str | None = Field(default=None, max_length=30)
    first_name: str = Field(..., min_length=1, max_length=80)
    middle_name: str | None = Field(default=None, max_length=80)
    last_name: str = Field(..., min_length=1, max_length=80)
    position_title: str = Field(..., min_length=2, max_length=160)

    @field_validator("prefix_title")
    @classmethod
    def clean_prefix(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = sanitize_single_line(v)
        return cleaned or None

    @field_validator("first_name")
    @classmethod
    def clean_first(cls, v: str) -> str:
        return _clean_required_name(v, "First name")

    @field_validator("middle_name")
    @classmethod
    def clean_middle(cls, v: str | None) -> str | None:
        return _clean_optional_middle(v)

    @field_validator("last_name")
    @classmethod
    def clean_last(cls, v: str) -> str:
        return _clean_required_name(v, "Last name")

    @field_validator("position_title")
    @classmethod
    def clean_position(cls, v: str) -> str:
        cleaned = sanitize_single_line(v)
        if len(cleaned) < 2:
            raise ValueError("Position title is required.")
        return cleaned


class OfficialSignatoriesUpdateRequest(BaseModel):
    recommending: SignatoryUpdateEntry
    approved_by: SignatoryUpdateEntry


class AdminOtpVerifyRequest(BaseModel):
    otp_code: str = Field(..., min_length=6, max_length=6)

    @field_validator("otp_code")
    @classmethod
    def clean_otp(cls, v: str) -> str:
        digits = v.strip()
        if not digits.isdigit() or len(digits) != 6:
            raise ValueError("Enter all 6 digits of the verification code.")
        return digits


class AdminPasswordResetOtpRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=200)


class AdminForgotPasswordOtpRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)

    @field_validator("email")
    @classmethod
    def clean_req_email(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@")[-1]:
            raise ValueError("Please enter a valid Gmail address.")
        return cleaned


class AdminForgotPasswordVerifyRequest(AdminOtpVerifyRequest):
    email: str = Field(..., min_length=5, max_length=254)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        return v.strip().lower()


class AdminForgotPasswordResetRequest(BaseModel):
    reset_token: str = Field(..., min_length=10)
    new_password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def check_strength(cls, v: str) -> str:
        ok, msg = validate_strong_password(v)
        if not ok:
            raise ValueError(msg)
        return v


class AdminPasswordResetConfirmRequest(AdminOtpVerifyRequest):
    current_password: str = Field(..., min_length=1, max_length=200)
    new_password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def check_strength(cls, v: str) -> str:
        ok, msg = validate_strong_password(v)
        if not ok:
            raise ValueError(msg)
        return v


class AdminTestSmsRequest(BaseModel):
    phone_number: str = Field(..., min_length=10, max_length=24)
    message: str | None = Field(default=None, max_length=480)

    @field_validator("phone_number")
    @classmethod
    def clean_phone(cls, v: str) -> str:
        if not is_valid_phone(v):
            raise ValueError("Enter a valid Philippine mobile number (e.g. +639171234567).")
        return normalize_phone(v)

    @field_validator("message")
    @classmethod
    def clean_message(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = sanitize_multiline(v)
        return cleaned or None


def _clean_personnel_phone(v: str) -> str:
    compact = re.sub(r"[\s\-\(\)\.]+", "", (v or "").strip())
    if len(compact) < 12:
        raise ValueError("Phone number must be at least 12 characters long (e.g. +639XXXXXXXXX).")
    if not is_valid_phone(compact):
        raise ValueError("Enter a valid Philippine mobile number (e.g. +639XXXXXXXXX).")
    return normalize_phone(compact)


class PersonnelCreateRequest(BaseModel):
    first_name: str = Field(..., min_length=1, max_length=80)
    middle_name: str | None = Field(default=None, max_length=80)
    last_name: str = Field(..., min_length=1, max_length=80)
    phone_number: str = Field(..., min_length=12, max_length=24)
    specializations: list[str] = Field(..., min_length=1)
    sort_order: int = Field(default=100, ge=1, le=9999)

    @field_validator("first_name")
    @classmethod
    def clean_first(cls, v: str) -> str:
        return _clean_required_name(v, "First name")

    @field_validator("middle_name")
    @classmethod
    def clean_middle(cls, v: str | None) -> str | None:
        return _clean_optional_middle(v)

    @field_validator("last_name")
    @classmethod
    def clean_last(cls, v: str) -> str:
        return _clean_required_name(v, "Last name")

    @field_validator("phone_number")
    @classmethod
    def clean_phone(cls, v: str) -> str:
        return _clean_personnel_phone(v)

    @field_validator("specializations")
    @classmethod
    def validate_specs(cls, v: list[str]) -> list[str]:
        return _clean_specializations(v)


class PersonnelUpdateRequest(BaseModel):
    first_name: str | None = Field(default=None, min_length=1, max_length=80)
    middle_name: str | None = Field(default=None, max_length=80)
    last_name: str | None = Field(default=None, min_length=1, max_length=80)
    phone_number: str | None = Field(default=None, min_length=12, max_length=24)
    specializations: list[str] | None = None
    status: Literal["active", "inactive"] | None = None
    sort_order: int | None = Field(default=None, ge=1, le=9999)

    @field_validator("first_name")
    @classmethod
    def clean_first(cls, v: str | None) -> str | None:
        return None if v is None else _clean_required_name(v, "First name")

    @field_validator("middle_name")
    @classmethod
    def clean_middle(cls, v: str | None) -> str | None:
        return _clean_optional_middle(v)

    @field_validator("last_name")
    @classmethod
    def clean_last(cls, v: str | None) -> str | None:
        return None if v is None else _clean_required_name(v, "Last name")

    @field_validator("phone_number")
    @classmethod
    def clean_phone(cls, v: str | None) -> str | None:
        return None if v is None else _clean_personnel_phone(v)

    @field_validator("specializations")
    @classmethod
    def validate_specs(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        return _clean_specializations(v)

    @field_validator("status")
    @classmethod
    def check_status(cls, v: str | None) -> str | None:
        if v is not None and v not in VALID_PERSONNEL_STATUSES:
            raise ValueError("Invalid personnel status.")
        return v


class WorkRequestTriageUpdate(BaseModel):
    personnel_needed: int | None = Field(default=None, ge=1, le=100)
    materials_availability: Literal["Available", "Not Available", "Not Applicable"] | None = None
    assigned_personnel_ids: list[str] | None = None
    recommending_approval: bool | None = None
    campus_director_approval: bool | None = None
    admin_notes: str | None = Field(default=None, max_length=2000)

    @field_validator("materials_availability")
    @classmethod
    def check_materials(cls, v: str | None) -> str | None:
        if v is not None and v not in VALID_MATERIALS:
            raise ValueError("Invalid materials availability option.")
        return v


class WorkRequestDispatchRequest(BaseModel):
    assigned_personnel_ids: list[str] = Field(..., min_length=1)
    personnel_needed: int | None = Field(default=None, ge=1, le=100)
    materials_availability: Literal["Available", "Not Available", "Not Applicable"] | None = None
    recommending_approval: bool | None = None
    campus_director_approval: bool | None = None
    admin_notes: str | None = Field(default=None, max_length=2000)


class WorkRequestRejectRequest(BaseModel):
    rejection_reason: str = Field(..., min_length=5, max_length=1000)

    @field_validator("rejection_reason")
    @classmethod
    def clean_reason(cls, v: str) -> str:
        reason = sanitize_multiline(v)
        if len(reason) < 5:
            raise ValueError("Please provide a clear rejection reason (at least 5 characters).")
        return reason


class WorkRequestHoldRequest(BaseModel):
    materials_availability: Literal["Available", "Not Available", "Not Applicable"] | None = None
    admin_notes: str | None = Field(default=None, max_length=1000)
    assigned_personnel_ids: list[str] | None = None
    personnel_needed: int | None = Field(default=None, ge=1, le=100)

    @field_validator("admin_notes")
    @classmethod
    def clean_notes(cls, v: str | None) -> str | None:
        return None if v is None else (sanitize_multiline(v) or None)


class WorkRequestCompleteRequest(BaseModel):
    completion_remarks: str | None = Field(default=None, max_length=2000)

    @field_validator("completion_remarks")
    @classmethod
    def clean_optional_remarks(cls, v: str | None) -> str | None:
        if v is None:
            return None
        txt = sanitize_multiline(v)
        return txt or None


class PersonnelMaterialsUpdateRequest(BaseModel):
    materials_availability: Literal["Available", "Not Available"]


class PersonnelLoginRequest(BaseModel):
    phone_number: str = Field(..., min_length=1, max_length=32)
    password: str = Field(..., min_length=1, max_length=200)

    @field_validator("phone_number")
    @classmethod
    def clean_phone(cls, v: str) -> str:
        return normalize_phone(v)


class ActivateRequestOTP(BaseModel):
    phone_number: str = Field(..., min_length=10, max_length=24)

    @field_validator("phone_number")
    @classmethod
    def clean_phone(cls, v: str) -> str:
        if not is_valid_phone(v):
            raise ValueError("Enter a valid registered mobile number (e.g. 09171234567).")
        return normalize_phone(v)


class ActivateVerifyOTP(BaseModel):
    phone_number: str = Field(..., min_length=10, max_length=24)
    otp_code: str = Field(..., min_length=6, max_length=6)

    @field_validator("phone_number")
    @classmethod
    def clean_phone(cls, v: str) -> str:
        return normalize_phone(v)

    @field_validator("otp_code")
    @classmethod
    def clean_otp(cls, v: str) -> str:
        digits = v.strip()
        if not digits.isdigit() or len(digits) != 6:
            raise ValueError("Enter the 6-digit OTP sent to your phone.")
        return digits


class ActivateSetPassword(BaseModel):
    activation_token: str = Field(..., min_length=10)
    password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("password")
    @classmethod
    def check_strength(cls, v: str) -> str:
        ok, msg = validate_strong_password(v)
        if not ok:
            raise ValueError(msg)
        return v
