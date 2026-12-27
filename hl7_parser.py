import hashlib
import re
from datetime import UTC, datetime, timedelta

# MSH-12. MediBridge's ADT A04/A08 subset accepts exactly this version (local policy).
SUPPORTED_HL7_VERSION = "2.5"

# MSH-2. Only the recommended delimiters are supported: component, repetition, escape,
# subcomponent. The field separator is "|".
ENCODING_CHARACTERS = "^~\\&"

# MSH-9 values accepted, mapped to the form stored and reported. In HL7 v2.5, A04 and A08 both
# use the ADT_A01 message structure, which a sender may name in the third component.
MESSAGE_TYPES = {
    "ADT^A04": "ADT^A04",
    "ADT^A04^ADT_A01": "ADT^A04",
    "ADT^A08": "ADT^A08",
    "ADT^A08^ADT_A01": "ADT^A08",
}

# The only escape sequences decoded: the five delimiter characters.
_ESCAPES = {"F": "|", "S": "^", "T": "&", "R": "~", "E": "\\"}
# HL7 v2 explicit null: "delete the stored value", as opposed to an empty field ("not sent").
NULL_VALUE = '""'

# Column widths of patients and patient_identifiers.
_MAX_NAME_LENGTH = 100
_MAX_MRN_LENGTH = 100
# Identifier types (CX.5) a lone PID-3 identifier may have and be used as the MRN: none,
# medical record number, or patient internal identifier.
_SINGLE_IDENTIFIER_TYPES = frozenset({"", "MR", "PI"})
# Local limits for the duplicate key, which is indexed (HD is 227 and ST 199 in v2.5).
_MAX_SENDER_LENGTH = 227
_MAX_CONTROL_ID_LENGTH = 199


class HL7RejectionError(ValueError):
    """A message rejected after its control ID was read. Carries the parsed segments so the
    router can acknowledge the rejection with that control ID."""

    def __init__(self, message: str, segments: dict):
        super().__init__(message)
        self.segments = segments


class HL7VersionError(HL7RejectionError):
    """MSH-12 is missing, empty, malformed or not 2.5."""


def _has_control_characters(value: str) -> bool:
    return any(ord(character) < 32 or 127 <= ord(character) < 160 for character in value)


def _segment_lines(message: str) -> list[str]:
    """The non-empty segments, in order. Only CR and LF end a segment: str.splitlines()
    would also split on characters such as U+2028 or a vertical tab inside a field."""
    lines = (line.strip() for line in re.split(r"\r\n|\r|\n", message.strip()))
    return [line for line in lines if line]


def message_digest(message: str) -> str:
    """
    SHA-256 of a parsed message's segments, used to tell a resend from a different message
    that reuses a control ID. Not part of it, because a sender may change them when it
    rebuilds a message to resend it: line endings, MSH-7 (message date and time), EVN-2
    (recorded date and time), the message structure in MSH-9 and trailing empty fields.
    """
    segments = [line.split("|") for line in _segment_lines(message)]
    for fields in segments:
        if fields[0] == "MSH" and len(fields) > 8:
            fields[6] = ""
            fields[8] = MESSAGE_TYPES.get(fields[8], fields[8])
        elif fields[0] == "EVN" and len(fields) > 2:
            fields[2] = ""
    lines = ["|".join(fields).rstrip("|") for fields in segments]
    return hashlib.sha256("\r".join(lines).encode("utf-8")).hexdigest()


def parse_hl7_message(message: str) -> dict:
    """
    Parse an HL7 v2 message into a dictionary of segments.

    Segments end with a carriage return (standard) or a line break. The message type in
    the returned MSH segment is normalized to its two-component form.
    """
    if not message or not message.strip():
        raise ValueError("HL7 message cannot be empty.")

    segments = {}

    for line in _segment_lines(message):
        fields = line.split("|")
        segment_name = fields[0]

        if not segments and segment_name != "MSH":
            raise ValueError("HL7 message must begin with an MSH segment.")

        if not segment_name:
            raise ValueError("HL7 segment name cannot be empty.")

        if not re.fullmatch(r"[A-Z][A-Z0-9]{2}", segment_name):
            # The fixed text never echoes the line: a malformed line can carry patient data.
            raise ValueError("Invalid HL7 segment name.")

        segments.setdefault(segment_name, []).append(fields)

    if "MSH" not in segments:
        raise ValueError("HL7 message must contain an MSH segment.")

    if len(segments["MSH"]) != 1:
        raise ValueError("HL7 message must contain exactly one MSH segment.")

    if "PID" not in segments:
        raise ValueError("HL7 message must contain a PID segment.")

    if len(segments["PID"]) != 1:
        raise ValueError("HL7 message must contain exactly one PID segment.")

    msh_fields = segments["MSH"][0]

    if len(msh_fields) <= 8:
        raise ValueError("HL7 MSH segment is missing the message type.")

    if len(msh_fields) <= 9 or not msh_fields[9].strip():
        raise ValueError("HL7 MSH segment must contain a message control ID.")

    if msh_fields[1] != ENCODING_CHARACTERS:
        raise HL7RejectionError(
            "Unsupported HL7 encoding characters. Expected the standard set.", segments
        )

    message_type = MESSAGE_TYPES.get(msh_fields[8])

    if message_type is None:
        raise HL7RejectionError(
            "Unsupported HL7 message type. Expected ADT^A04 or ADT^A08.", segments
        )

    msh_fields[8] = message_type

    # Exact match: no trimming or normalization, so a value such as " 2.5" is rejected.
    version = msh_fields[11] if len(msh_fields) > 11 else ""
    if version != SUPPORTED_HL7_VERSION:
        raise HL7VersionError(
            f"Unsupported or missing HL7 version. Expected {SUPPORTED_HL7_VERSION}.",
            segments,
        )

    return segments


def extract_hl7_message_metadata(segments: dict) -> dict:
    """
    Extract message identification information from MSH.

    The sending application, sending facility, and message
    control ID will be used for duplicate detection.
    """
    if "MSH" not in segments or not segments["MSH"]:
        raise ValueError("HL7 message must contain an MSH segment.")

    msh_fields = segments["MSH"][0]

    if len(msh_fields) <= 9:
        raise ValueError("HL7 MSH segment is missing required metadata.")

    sending_application = msh_fields[2].strip()
    sending_facility = msh_fields[3].strip()
    message_type = msh_fields[8].strip()
    message_control_id = msh_fields[9].strip()

    if not sending_application or not sending_facility:
        raise ValueError("HL7 message must identify its sending application and facility.")

    if not message_control_id:
        raise ValueError("HL7 message control ID cannot be empty.")

    for value, limit in (
        (sending_application, _MAX_SENDER_LENGTH),
        (sending_facility, _MAX_SENDER_LENGTH),
        (message_control_id, _MAX_CONTROL_ID_LENGTH),
    ):
        if len(value) > limit or _has_control_characters(value):
            raise ValueError("HL7 sender or message control ID is too long or malformed.")

    return {
        "sending_application": sending_application,
        "sending_facility": sending_facility,
        "message_control_id": message_control_id,
        "message_type": message_type,
    }


def _unescape(value: str) -> str:
    """Decodes delimiter escape sequences. Other sequences are refused rather than stored
    as literal text or dropped."""
    parts = value.split("\\")
    if len(parts) % 2 == 0:
        raise ValueError("PID segment contains an unterminated HL7 escape sequence.")
    for index in range(1, len(parts), 2):
        if parts[index] not in _ESCAPES:
            raise ValueError("PID segment contains an unsupported HL7 escape sequence.")
        parts[index] = _ESCAPES[parts[index]]
    return "".join(parts)


def _value(raw: str, name: str, max_length: int) -> str:
    """One required text value: decoded, trimmed and within the column width. An explicit
    null is treated as missing. An unescaped subcomponent separator is refused."""
    raw = raw.strip()
    if raw == NULL_VALUE:
        return ""
    if "&" in raw:
        raise ValueError(f"PID {name} must not contain subcomponents.")
    value = _unescape(raw).strip()
    if _has_control_characters(value):
        raise ValueError(f"PID {name} must not contain control characters.")
    if len(value) > max_length:
        raise ValueError(f"PID {name} must be at most {max_length} characters.")
    return value


def _record_number_repetitions(field: str) -> list[list[str]]:
    """
    The PID-3 repetitions that carry the MRN. With one repetition, it is used if its type
    (CX.5) is empty, MR or PI. With several, exactly one distinct ID number must be typed MR.
    Anything else is refused: another kind of identifier must not be stored as an MRN.
    """
    repetitions = [repetition.split("^") for repetition in field.split("~") if repetition]
    if len(repetitions) > 1:
        repetitions = [r for r in repetitions if len(r) > 4 and r[4].strip() == "MR"]
        if len({r[0].strip() for r in repetitions}) != 1:
            raise ValueError("PID-3 must identify exactly one medical record number (type MR).")
    elif repetitions:
        identifier = repetitions[0]
        if len(identifier) > 4 and identifier[4].strip() not in _SINGLE_IDENTIFIER_TYPES:
            raise ValueError("PID-3 does not contain a medical record number.")
    return repetitions


def _medical_record_number(field: str) -> str:
    repetitions = _record_number_repetitions(field)
    mrn = _value(repetitions[0][0], "MRN", _MAX_MRN_LENGTH) if repetitions else ""

    if not mrn:
        raise ValueError("PID segment must contain a patient MRN.")

    return mrn


def extract_assigning_authority(segments: dict) -> str | None:
    """
    The assigning authority (CX.4) the message states for its MRN, exactly as sent, or None
    when it states none. It is a claim to be checked against the sender's configuration, never
    by itself a choice of namespace.
    """
    fields = segments["PID"][0]
    repetitions = _record_number_repetitions(fields[3] if len(fields) > 3 else "")
    stated = {r[3].strip() for r in repetitions if len(r) > 3} - {"", NULL_VALUE}
    if len(stated) > 1:
        raise ValueError("PID-3 names more than one assigning authority for the MRN.")
    return stated.pop() if stated else None


def extract_earlier_mrn_forms(segments: dict) -> set[str]:
    """
    Other texts under which the MRN of this message may already be stored: releases before the
    field rules of 2026-12-26 stored the first component of the whole PID-3 field, undecoded.
    The ID number of each repetition is included. Only for finding unscoped identifiers that
    could be the same person; never stored.
    """
    fields = segments["PID"][0]
    field = fields[3] if len(fields) > 3 else ""
    forms = {field.split("^")[0].strip()}
    forms.update(repetition.split("^")[0].strip() for repetition in field.split("~"))
    return forms - {""}


def extract_patient_from_pid(segments: dict) -> dict:
    """
    Extract patient demographics from an HL7 PID segment.

    Supports basic HL7 v2.5 patient identifiers,
    names, dates of birth, and gender values.

    gender is None when PID-8 is empty or omitted (the sender did not send it) and
    "unknown" for U, A, N or the explicit null. Any other code is refused.
    """
    if "PID" not in segments or not segments["PID"]:
        raise ValueError("HL7 message must contain a PID segment.")

    fields = segments["PID"][0]

    if len(fields) <= 7:
        raise ValueError("PID segment is missing required fields.")

    # HL7 lets a sender leave out trailing empty fields.
    fields = fields + [""] * (9 - len(fields))

    # PID-3: Patient identifier list
    mrn = _medical_record_number(fields[3])

    # PID-5: Patient name (family^given). The first repetition is used; the surname is the
    # first subcomponent of the family name.
    name_components = fields[5].split("~")[0].split("^")

    last_name = _value(name_components[0].split("&")[0], "family name", _MAX_NAME_LENGTH)
    # Trailing empty subcomponents carry nothing.
    first_name = (
        _value(name_components[1].rstrip("&"), "given name", _MAX_NAME_LENGTH)
        if len(name_components) > 1
        else ""
    )

    if not first_name or not last_name:
        raise ValueError("PID segment must contain a first and last name.")

    # PID-7: Date of birth (YYYYMMDD)
    raw_dob = fields[7].strip()

    if len(raw_dob) != 8 or not raw_dob.isascii() or not raw_dob.isdigit():
        raise ValueError("PID segment must contain a valid date of birth in YYYYMMDD format.")

    try:
        date_of_birth = datetime.strptime(raw_dob, "%Y%m%d").date()
    except ValueError:
        raise ValueError(
            "PID segment must contain a valid date of birth in YYYYMMDD format."
        ) from None

    # One day of tolerance: the sender's local date can be ahead of UTC.
    if date_of_birth > datetime.now(UTC).date() + timedelta(days=1):
        raise ValueError("PID date of birth must not be in the future.")

    # PID-8: Administrative sex (HL7 table 0001). A (ambiguous) and N (not applicable) have no
    # equivalent in the patient record and are stored as unknown.
    gender_mapping = {
        "M": "male",
        "F": "female",
        "O": "other",
        "U": "unknown",
        "A": "unknown",
        "N": "unknown",
        NULL_VALUE: "unknown",
    }

    raw_gender = fields[8].split("^")[0].strip()
    if raw_gender and raw_gender.upper() not in gender_mapping:
        raise ValueError("PID-8 is not a recognized administrative sex code.")
    gender = gender_mapping[raw_gender.upper()] if raw_gender else None

    return {
        "mrn": mrn,
        "first_name": first_name,
        "last_name": last_name,
        "date_of_birth": date_of_birth.isoformat(),
        "gender": gender,
    }


def process_hl7_adt_message(message: str) -> dict:
    """
    Parse an HL7 ADT^A04 registration message and
    return validated patient information.
    """
    segments = parse_hl7_message(message)

    patient = extract_patient_from_pid(segments)

    return patient
