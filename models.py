from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class Patient(BaseModel):
    id: int
    first_name: str
    last_name: str
    date_of_birth: date
    gender: str


class PatientCreate(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    date_of_birth: date
    gender: Literal["male", "female", "other", "unknown"]

    @field_validator("first_name", "last_name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("Name cannot be empty or whitespace")

        return value

    @field_validator("date_of_birth")
    @classmethod
    def validate_date_of_birth(cls, value: date) -> date:
        if value > date.today():
            raise ValueError("Date of birth cannot be in the future")

        return value


class ProviderCreate(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    specialty: str = Field(min_length=1, max_length=150)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=30)

    @field_validator("first_name", "last_name", "specialty")
    @classmethod
    def validate_non_empty(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("Field cannot be empty or whitespace.")

        return value

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None

        value = value.strip()

        if not value:
            return None

        if "@" not in value or "." not in value.split("@")[-1]:
            raise ValueError("Invalid email address.")

        return value.lower()


class Provider(ProviderCreate):
    id: int
    created_at: datetime


class AppointmentCreate(BaseModel):
    patient_id: int = Field(gt=0)
    provider_id: int = Field(gt=0)
    starts_at: datetime
    ends_at: datetime
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_appointment_times(self):
        if self.starts_at.utcoffset() is None or self.ends_at.utcoffset() is None:
            raise ValueError("Appointment timestamps must include a timezone.")

        if self.ends_at <= self.starts_at:
            raise ValueError("Appointment end time must be after start time.")

        return self


class Appointment(AppointmentCreate):
    id: int
    status: Literal["scheduled", "completed", "cancelled"]
    created_at: datetime


class AppointmentListItem(Appointment):
    """
    A schedule list item. The display fields are present only when the list was requested
    with include_details; the router leaves unset fields out of the response.
    """

    patient_name: str | None = None
    provider_name: str | None = None
    provider_specialty: str | None = None


class AppointmentUpdate(BaseModel):
    starts_at: datetime
    ends_at: datetime
    status: Literal["scheduled", "completed", "cancelled"]
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_appointment_times(self):
        if self.starts_at.utcoffset() is None or self.ends_at.utcoffset() is None:
            raise ValueError("Appointment timestamps must include a timezone.")

        if self.ends_at <= self.starts_at:
            raise ValueError("Appointment end time must be after start time.")

        return self
