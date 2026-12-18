"""Pydantic request and response schemas for the Hostel Expense Splitter API."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator


def _normalize_email(value: str) -> str:
    cleaned = value.strip().lower()
    if "@" not in cleaned or "." not in cleaned.split("@", 1)[-1]:
        raise ValueError("Please enter a valid email address")
    return cleaned


def _validate_iso_date(value: str | None) -> str:
    if value is None or not str(value).strip():
        return date.today().isoformat()
    cleaned = str(value).strip()
    date.fromisoformat(cleaned)
    return cleaned


class SignupRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=60)
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=6, max_length=128)
    bhawan: str = Field(default="", max_length=60)
    upi_id: str = Field(default="", max_length=80)

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        stripped = v.strip()
        if len(stripped) < 2:
            raise ValueError("Name must be at least 2 characters")
        return stripped

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        return _normalize_email(v)

    @field_validator("bhawan", "upi_id")
    @classmethod
    def strip_optional(cls, v: str) -> str:
        return v.strip()


class LoginRequest(BaseModel):
    email: str
    password: str = Field(..., min_length=1)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        return _normalize_email(v)


class ProfileUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=60)
    bhawan: str | None = Field(default=None, max_length=60)
    upi_id: str | None = Field(default=None, max_length=80)


class GroupCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    category: Literal["hostel", "mess", "trip", "club", "other"] = "hostel"
    member_emails: list[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        stripped = v.strip()
        if len(stripped) < 2:
            raise ValueError("Group name must be at least 2 characters")
        return stripped

    @field_validator("member_emails")
    @classmethod
    def clean_emails(cls, emails: list[str]) -> list[str]:
        return [_normalize_email(e) for e in emails if e.strip()]


class JoinGroupRequest(BaseModel):
    invite_code: str = Field(..., min_length=4, max_length=16)

    @field_validator("invite_code")
    @classmethod
    def clean_code(cls, v: str) -> str:
        return v.strip().upper()


class AddMemberRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    name: str | None = Field(default=None, max_length=60)
    bhawan: str = Field(default="", max_length=60)
    upi_id: str = Field(default="", max_length=80)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        return _normalize_email(v)


class SplitShareInput(BaseModel):
    user_id: int
    amount_rupees: str | float | int | None = None
    percent: str | float | int | None = None


class ExpenseCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    category: Literal["canteen", "mess", "groceries", "travel", "utilities", "club", "general"] = "general"
    amount_rupees: str | float | int
    paid_by: int
    split_type: Literal["equal", "exact", "percentage"]
    participant_ids: list[int] = Field(default_factory=list)
    shares: list[SplitShareInput] = Field(default_factory=list)
    expense_date: str | None = Field(default=None, validate_default=True)
    notes: str = Field(default="", max_length=300)

    @field_validator("title")
    @classmethod
    def clean_title(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("Expense title cannot be empty")
        return stripped

    @field_validator("expense_date")
    @classmethod
    def check_date(cls, v: str | None) -> str:
        return _validate_iso_date(v)

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, v: str) -> str:
        return v.strip()


class SettlementCreateRequest(BaseModel):
    from_user_id: int
    to_user_id: int
    amount_rupees: str | float | int
    expense_date: str | None = Field(default=None, validate_default=True)
    notes: str = Field(default="", max_length=300)

    @field_validator("expense_date")
    @classmethod
    def check_date(cls, v: str | None) -> str:
        return _validate_iso_date(v)

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, v: str) -> str:
        return v.strip()
