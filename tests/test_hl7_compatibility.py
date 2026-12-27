"""
Compatibility of the ADT intake across the parsing corrections of 2026-12-26.

Each case holds what the previous release (main at 37f1da6) did with an input, recorded by
running that release's parser on it, and asserts what this release does. The "before" text is a
record only; it is not executed. Synthetic data only.
"""

import pytest

from hl7_parser import process_hl7_adt_message

ACCEPTED = {"mrn": "M1", "last_name": "Doe", "first_name": "Jane", "gender": "female"}


def adt(
    mrn="M1^^^H^MR",
    name="Doe^Jane",
    dob="19800101",
    sex="F",
    kind="ADT^A04",
    encoding="^~\\&",
    pid=None,
):
    pid = pid if pid is not None else f"PID|1||{mrn}||{name}||{dob}|{sex}"
    return f"MSH|{encoding}|A|F|B|C|20261227||{kind}|C1|P|2.5\r{pid}"


def case(identifier, message, before, **now):
    return pytest.param(message, before, ACCEPTED | now, id=identifier)


def refused(identifier, message, before, reason):
    return pytest.param(message, before, reason, id=identifier)


@pytest.mark.parametrize(
    ("message", "before", "now"),
    [
        case("structure-ADT_A01", adt(kind="ADT^A04^ADT_A01"), "refused: message type"),
        case("mr-second-of-two", adt(mrn="P9^^^H^PI~M1^^^H^MR"), "MRN P9"),
        case("untyped-identifier", adt(mrn="M1"), "MRN M1"),
        case(
            "escaped-delimiter", adt(name="Doe\\T\\Co^Jane"), "stored literally", last_name="Doe&Co"
        ),
        case("surname-subcomponents", adt(name="Doe&van^Jane"), "surname Doe&van"),
        case("repeated-name", adt(name="Doe^Jane~Roe^Janet"), "given name Jane~Roe"),
        case("sex-empty", adt(sex=""), "stored unknown", gender=None),
        case(
            "sex-omitted", adt(pid="PID|1||M1^^^H^MR||Doe^Jane||19800101"), "refused", gender=None
        ),
        case("sex-explicit-null", adt(sex='""'), "stored unknown", gender="unknown"),
        case("sex-A", adt(sex="A"), "stored unknown", gender="unknown"),
        case("sex-with-components", adt(sex="F^Female"), "stored unknown"),
    ],
)
def test_accepted_input(message, before, now):
    patient = process_hl7_adt_message(message)

    assert {name: patient[name] for name in now} == now


@pytest.mark.parametrize(
    ("message", "before", "reason"),
    [
        refused("other-delimiters", adt(encoding="^~\\#"), "accepted", "encoding characters"),
        refused("other-structure", adt(kind="ADT^A04^ADT_A05"), "refused", "message type"),
        refused("two-identifiers-no-MR", adt(mrn="P9^^^H^PI~S1^^^H^SS"), "MRN P9", "exactly one"),
        refused("lone-SS-identifier", adt(mrn="S1^^^H^SS"), "MRN S1", "medical record number"),
        refused("other-escape", adt(name="\\H\\Doe^Jane"), "stored literally", "escape"),
        refused("given-subcomponent", adt(name="Doe^Jane&J"), "stored literally", "subcomponents"),
        refused("sex-unrecognized", adt(sex="X"), "stored unknown", "administrative sex"),
        refused("name-explicit-null", adt(name='""^Jane'), 'surname ""', "first and last name"),
        refused("mrn-explicit-null", adt(mrn='""^^^H^MR'), 'MRN ""', "patient MRN"),
        refused("dob-explicit-null", adt(dob='""'), "refused", "date of birth"),
        refused("dob-empty", adt(dob=""), "refused", "date of birth"),
        refused("dob-future", adt(dob="20990101"), "accepted", "future"),
        refused("name-too-long", adt(name="D" * 101 + "^Jane"), "database error", "at most 100"),
        refused("control-character", adt(name="Do\x07e^Jane"), "accepted", "control characters"),
    ],
)
def test_refused_input(message, before, reason):
    with pytest.raises(ValueError, match=reason):
        process_hl7_adt_message(message)
