from datetime import UTC, date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    field_validator,
    model_validator,
)


def utc_text(value: datetime) -> str:
    """
    The instant in UTC with a trailing "Z", e.g. 2031-03-09T07:30:00Z. PostgreSQL hands back a
    timestamptz in the connection's session time zone; the response states the same instant in
    UTC so it does not depend on where the database runs or on the date (daylight saving).
    """
    if value.utcoffset() is None:
        raise ValueError("an API instant must be timezone-aware")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


# A response instant: validated like a datetime, written as UTC text in JSON. Python-mode dumps
# (what the services compare) keep the timezone-aware datetime.
UtcInstant = Annotated[datetime, PlainSerializer(utc_text, return_type=str, when_used="json")]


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
    created_at: UtcInstant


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

        # Compared as instants. Two datetimes that share one tzinfo object (as every value read from
        # the database in a daylight-saving zone does) are compared by wall-clock fields, so an
        # appointment that crosses the autumn change (01:30 CDT to 01:00 CST) would look inverted.
        if self.ends_at.astimezone(UTC) <= self.starts_at.astimezone(UTC):
            raise ValueError("Appointment end time must be after start time.")

        return self


class Appointment(AppointmentCreate):
    # The inherited times are re-declared as response instants: written in UTC. The create request
    # (AppointmentCreate) still accepts any UTC offset.
    starts_at: UtcInstant
    ends_at: UtcInstant
    id: int
    status: Literal["scheduled", "completed", "cancelled"]
    created_at: UtcInstant
    # Incremented by every write that changes the appointment; send it back with a change.
    version: int


class AppointmentListItem(Appointment):
    """
    A schedule list item. The display fields are present only when the list was requested
    with include_details; the router leaves unset fields out of the response.
    """

    patient_name: str | None = None
    provider_name: str | None = None
    provider_specialty: str | None = None


class AppointmentCancel(BaseModel):
    """Body of a cancellation: the version the client last saw (required, like PUT's)."""

    version: int = Field(ge=1, le=2_147_483_647, strict=True)


class AppointmentUpdate(BaseModel):
    # The version the client last read. The write is refused (409) if the appointment
    # changed since, so a stale form can never overwrite newer state.
    version: int = Field(ge=1, le=2_147_483_647, strict=True)
    starts_at: datetime
    ends_at: datetime
    status: Literal["scheduled", "completed", "cancelled"]
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_appointment_times(self):
        if self.starts_at.utcoffset() is None or self.ends_at.utcoffset() is None:
            raise ValueError("Appointment timestamps must include a timezone.")

        # Compared as instants. Two datetimes that share one tzinfo object (as every value read from
        # the database in a daylight-saving zone does) are compared by wall-clock fields, so an
        # appointment that crosses the autumn change (01:30 CDT to 01:00 CST) would look inverted.
        if self.ends_at.astimezone(UTC) <= self.starts_at.astimezone(UTC):
            raise ValueError("Appointment end time must be after start time.")

        return self


# Dashboard response schemas. Sections a caller may not see are absent from the response,
# never zero-filled: the routes serialize with response_model_exclude_unset, so every
# field that the service sets (including zeros) is kept and every unset section is dropped.


class DashboardGenderCounts(BaseModel):
    male: int
    female: int
    other: int
    unknown: int
    unrecognized: int


class DashboardAgeBands(BaseModel):
    band_0_17: int = Field(alias="0-17")
    band_18_39: int = Field(alias="18-39")
    band_40_64: int = Field(alias="40-64")
    band_65_plus: int = Field(alias="65+")
    invalid_dob: int


class DashboardPatients(BaseModel):
    total: int
    by_gender: DashboardGenderCounts
    age_bands: DashboardAgeBands


class DashboardProviders(BaseModel):
    total: int


class DashboardStatusCounts(BaseModel):
    scheduled: int
    completed: int
    cancelled: int


class DashboardAppointments(BaseModel):
    today: DashboardStatusCounts
    upcoming_scheduled_7_days: int
    by_status: DashboardStatusCounts


class DashboardMessageTypes(BaseModel):
    adt_a04: int = Field(alias="ADT^A04")
    adt_a08: int = Field(alias="ADT^A08")
    unrecognized: int


class DashboardHl7(BaseModel):
    processed_today: int
    processed_total: int
    by_message_type: DashboardMessageTypes


class DashboardSummary(BaseModel):
    as_of: str
    patients: DashboardPatients | None = None
    providers: DashboardProviders | None = None
    appointments: DashboardAppointments | None = None
    hl7: DashboardHl7 | None = None


class DashboardWindow(BaseModel):
    from_: str = Field(alias="from")
    to: str
    days: int
    timezone: str


class DashboardAppointmentDay(DashboardStatusCounts):
    date: str


class DashboardProviderDay(BaseModel):
    date: str
    created: int


class DashboardHl7Day(BaseModel):
    date: str
    processed: int


class DashboardAppointmentSeries(BaseModel):
    series: list[DashboardAppointmentDay]


class DashboardProviderSeries(BaseModel):
    series: list[DashboardProviderDay]


class DashboardHl7Series(BaseModel):
    series: list[DashboardHl7Day]


class DashboardTrends(BaseModel):
    as_of: str
    window: DashboardWindow
    appointments: DashboardAppointmentSeries | None = None
    providers: DashboardProviderSeries | None = None
    hl7: DashboardHl7Series | None = None


class HL7MessageItem(BaseModel):
    id: int
    sending_application: str
    sending_facility: str
    message_type: str
    status: str
    received_at: UtcInstant


class HL7MessageList(BaseModel):
    limit: int
    offset: int
    items: list[HL7MessageItem]


class AuditLogItem(BaseModel):
    id: int
    user_id: int | None
    action: str
    resource_type: str
    resource_id: str | None
    outcome: str
    created_at: UtcInstant


class AuditLogList(BaseModel):
    limit: int
    offset: int
    items: list[AuditLogItem]


class IdentifierNamespace(BaseModel):
    code: str
    system: str


class IdentifierNamespaceList(BaseModel):
    items: list[IdentifierNamespace]


class UnscopedIdentifier(BaseModel):
    identifier_id: int
    patient_id: int
    value: str
    system: str


class UnscopedIdentifierList(BaseModel):
    limit: int
    offset: int
    items: list[UnscopedIdentifier]


class ReconciliationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    namespace: str = Field(min_length=1, max_length=63)
    expected_system: str = Field(min_length=1, max_length=255)
    expected_value: str = Field(min_length=1, max_length=100)
    value: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=10, max_length=500)


class ReconciliationRecord(BaseModel):
    identifier_id: int
    patient_id: int
    previous_value: str
    new_value: str
    previous_system: str
    new_system: str
    actor_user_id: int
    reason: str


class ReconciliationHistoryItem(ReconciliationRecord):
    id: int
    created_at: UtcInstant


class ReconciliationList(BaseModel):
    limit: int
    offset: int
    items: list[ReconciliationHistoryItem]


class HL7InboundItem(BaseModel):
    id: int
    correlation_id: UUID
    interface_id: int | None
    sending_application: str
    sending_facility: str
    message_type: str
    payload_bytes: int
    status: str
    error_code: str | None
    attempt_count: int
    first_received_at: UtcInstant
    last_received_at: UtcInstant


class HL7InboundList(BaseModel):
    limit: int
    offset: int
    items: list[HL7InboundItem]


class HL7InboundAttempt(BaseModel):
    outcome: str
    error_code: str | None
    attempted_at: UtcInstant


class HL7InboundDetail(HL7InboundItem):
    message_control_id: str
    payload_sha256: str
    attempts: list[HL7InboundAttempt]
