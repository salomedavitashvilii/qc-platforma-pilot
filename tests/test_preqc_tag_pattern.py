# -*- coding: utf-8 -*-
"""PRE-004 (2026-12-15): Desktop TAG with "_" inside (2..12, never first or last) is accepted, stored and not nulled.
Every tag the old pattern ^[0-9A-Za-z]{2,12}$ accepted is still accepted. Only synthetic tags."""
import copy

import pytest

from app.models import PreqcValidation
from app.services.preqc_ingest import VALIDATOR, issue_token
from test_preqc_finding_text import post
from test_preqc_review import payload

OLD_VALID = ["AB", "12", "A1b2C3", "123456789012", "abcdefABCDEF"]
NEW_VALID = ["1_2", "AB_12", "12345_67", "A_B_C", "a1__b2", "ABCDEFGHIJ_K"]
INVALID = ["_AB12", "AB12_", "_", "A", "A_", "1234567890123", "AB_1234567890", "AB-12", "AB 12", "ტეგ1", ""]


def with_tag(tag, n):
    p = payload("6150001", n=n)
    p["protocol"]["tag"] = tag
    return p


@pytest.mark.parametrize("tag", OLD_VALID + NEW_VALID + [None])
def test_schema_accepts_old_tags_underscore_inside_and_null(tag):
    assert VALIDATOR.is_valid(with_tag(tag, 1))


@pytest.mark.parametrize("tag", INVALID)
def test_schema_rejects_edge_underscore_too_long_or_other_characters(tag):
    assert not VALIDATOR.is_valid(with_tag(tag, 1))


def test_underscore_tag_is_received_and_stored_as_sent(db, people, item):
    _, token = issue_token(db, "synthetic-tag")
    p = with_tag("12345_67", 41)
    p["protocol"]["protocol_number"] = item.protocol_number
    assert post(copy.deepcopy(p), token).status_code == 201
    assert db.get(PreqcValidation, p["validation_id"]).payload["protocol"]["tag"] == "12345_67"
    bad = with_tag("_1234567", 42)
    bad["protocol"]["protocol_number"] = item.protocol_number
    assert post(bad, token).status_code == 422
