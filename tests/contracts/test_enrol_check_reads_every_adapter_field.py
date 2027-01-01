"""Every person field a sequencer adapter enrols from is a field the enrolment re-check reads.

PRD-081 ``GE-R9(b)``: before an enrolment, ``agent.enroll_suppression`` matches every approved person by
address and by name plus domain. A vendor enrols from the row's labels as ITS reader reads them (Instantly
and Smartlead read ``first_name``; lemlist reads ``firstName``), so a label the check cannot read is a
person enrolled under a name the check never compared (re-review of e9d0302e). This holds the two
together: every lead field each shipped adapter can fill is classified as a person field (the check's
``VENDOR_IDENTITY_FIELDS``) or as not one; and for every label spelling an adapter's own row reader turns
into a person field, the check reads the same value under the same key.
"""

from __future__ import annotations

import importlib

import pytest

from agent.enroll_suppression import VENDOR_IDENTITY_FIELDS, _identity, _label_readers
from agent.mcp.sequencer.adapters import get_adapter_class
from gtm_core.sequencer_vocab import PROVIDERS

#: provider -> (module, its row reader, its label map). The reader is what the adapter enrols from.
_ADAPTERS = {
    "instantly": ("agent.mcp.sequencer.adapters.instantly", "_lead_from_row", "_LEAD_FIELDS"),
    "smartlead": ("agent.mcp.sequencer.adapters.smartlead_shapes", "lead_from_row", "_LEAD_FIELDS"),
    "lemlist": ("agent.mcp.sequencer.adapters.lemlist_enroll", "_lead_body", "_FIELD_ALIASES"),
}
#: Lead fields that name no person: the suppression readers never match on them.
_NOT_IDENTITY = frozenset(
    {
        "company_name",
        "companyName",
        "job_title",
        "jobTitle",
        "phone",
        "phone_number",
        "website",
        "personalization",
        "location",
        "linkedin_profile",
        "linkedinUrl",
        "company_url",
        "icebreaker",
        "timezone",
    }
)
_ADDRESS = "probe.person@example.test"
_VALUES = {"email": _ADDRESS, "first": "Probe", "last": "Person", "company_domain": "example.test"}


def _parts(provider: str):
    module_name, reader, label_map = _ADAPTERS[provider]
    module = importlib.import_module(module_name)
    return getattr(module, reader), getattr(module, label_map)


def _spellings(label: str) -> set[str]:
    """The ways a person might write ``label``: as mapped, upper, title, snake, spaced, camel, joined."""
    words = label.replace("_", " ").split()
    camel = words[0] + "".join(w.title() for w in words[1:]) if words else label
    return {
        label,
        label.upper(),
        label.title(),
        "_".join(words),
        " ".join(words),
        " ".join(w.title() for w in words),
        camel,
        "".join(words),
    }


def test_every_shipped_adapter_is_probed():
    shipped = {p for p in PROVIDERS if get_adapter_class(p) is not None}
    assert shipped == set(_ADAPTERS), "a new adapter needs its row reader named here"


@pytest.mark.parametrize("provider", sorted(_ADAPTERS))
def test_each_adapter_reads_labels_through_the_one_function_the_check_uses(provider):
    cls = get_adapter_class(provider)
    read = getattr(cls, "lead_field", None)
    assert callable(read)
    _reader, label_map = _parts(provider)
    for label, field in label_map.items():
        assert read(label) == field, (provider, label)


@pytest.mark.parametrize("provider", sorted(_ADAPTERS))
def test_every_lead_field_is_classified(provider):
    _reader, label_map = _parts(provider)
    unclassified = set(label_map.values()) - set(VENDOR_IDENTITY_FIELDS) - _NOT_IDENTITY
    assert not unclassified, f"{provider} fills {unclassified}: a person field, or not?"


@pytest.mark.parametrize("provider", sorted(_ADAPTERS))
def test_every_person_label_the_adapter_enrols_is_read_by_the_check(provider):
    reader, label_map = _parts(provider)
    readers = _label_readers()
    checked = 0
    for mapped, field in label_map.items():
        key = VENDOR_IDENTITY_FIELDS.get(field)
        if key is None:
            continue
        for spelling in _spellings(mapped):
            row = (
                {spelling: _VALUES[key]}
                if key == "email"
                else {"Email": _ADDRESS, spelling: _VALUES[key]}
            )
            try:
                lead = reader(row)
            except Exception:  # noqa: BLE001 — a row the adapter refuses enrols no one
                continue
            if not isinstance(lead, dict) or lead.get(field) != _VALUES[key]:
                continue  # this spelling is not one the adapter reads as the field
            identity = _identity(row, readers)
            assert identity is not None and identity.get(key) == _VALUES[key], (provider, spelling)
            checked += 1
    assert checked, f"no person label of {provider} was probed"


def test_the_probe_discriminates():
    """§R18: without the adapters' readers (the Saleshandy map alone) a vendor spelling goes unread, which
    is the gap the probe above exists to catch."""
    saleshandy_only = _label_readers()[:1]
    row = {"Email": _ADDRESS, "first_name": "Probe"}
    assert "first" not in (_identity(row, saleshandy_only) or {})
    assert (_identity(row, _label_readers()) or {}).get("first") == "Probe"
