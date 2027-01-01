"""The one strict read of a sequencer's Do Not Contact list: complete and readable, or an error."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest

from agent import dnc_read
from agent.sequencer_tools import ReadTools

NOT_CONFIGURED = "[saleshandy-error] no key"


def _tools(*, lists=None, pages=None, values=None) -> ReadTools:
    """Fake read tools. ``pages`` maps a list id to its raw replies, in page order."""

    async def list_dnc_lists(*, page=1, page_size=100):
        return lists if isinstance(lists, str) else json.dumps({"payload": lists})

    async def get_dnc_items(*, dnc_list_id, page=1, page_size=100):
        replies = pages[dnc_list_id]
        return replies[min(page, len(replies)) - 1]

    return ReadTools(
        "saleshandy", NOT_CONFIGURED, None, None, None, None, get_dnc_items, list_dnc_lists, values
    )


def _page(items, *, page=None, total=None):
    payload: dict = {"dncListDetails": items}
    if total is not None:
        payload["meta"] = {"currentPage": page, "totalPages": total}
    return json.dumps({"message": "ok", "payload": payload})


def _emails(*values):
    return [{"value": v, "type": "email"} for v in values]


def _read(tools):
    return asyncio.run(dnc_read.read_provider_dnc(tools))


def test_a_list_over_two_thousand_entries_is_read_whole():
    total = 25
    pages = [
        _page(_emails(*(f"p{n}-{i}@acme.example" for i in range(100))), page=n, total=total)
        for n in range(1, total + 1)
    ]
    read = _read(_tools(lists=[{"id": "L1"}], pages={"L1": pages}))
    assert read.status == "ok"
    assert len(read.emails) == 2500


def test_a_page_that_repeats_known_entries_does_not_end_a_list_that_says_it_has_more():
    pages = [
        _page(_emails("a@acme.example"), page=1, total=3),
        _page(_emails("a@acme.example"), page=2, total=3),
        _page(_emails("b@acme.example"), page=3, total=3),
    ]
    read = _read(_tools(lists=[{"id": "L1"}], pages={"L1": pages}))
    assert read.emails == {"a@acme.example", "b@acme.example"}


def test_two_lists_that_overlap_are_both_read_to_the_end():
    pages = {
        "L1": [_page(_emails("a@acme.example"), page=1, total=1)],
        "L2": [_page(_emails("a@acme.example"), page=1, total=1)],
        "L3": [
            _page(_emails("a@acme.example"), page=1, total=2),
            _page(_emails("b@acme.example"), page=2, total=2),
        ],
    }
    read = _read(_tools(lists=[{"id": "L1"}, {"id": "L2"}, {"id": "L3"}], pages=pages))
    assert read.emails == {"a@acme.example", "b@acme.example"}


@pytest.mark.parametrize(
    "tools",
    [
        _tools(lists=[]),
        _tools(lists=[{"id": "L1"}], pages={"L1": [_page([], page=1, total=1)]}),
        _tools(lists=[{"id": "L1"}], pages={"L1": [_page([], page=1, total=0)]}),
    ],
)
def test_an_empty_list_that_was_read_is_ok(tools):
    assert _read(tools) == dnc_read.DncRead("ok")


@pytest.mark.parametrize(
    "tools",
    [
        _tools(lists="[saleshandy-error] HTTP 500"),
        _tools(lists="not json"),
        _tools(lists={"unexpected": 1}),
        _tools(lists=[{"name": "no id"}]),
        _tools(lists=[{"id": "L1"}], pages={"L1": ["[saleshandy-error] HTTP 429"]}),
        _tools(lists=[{"id": "L1"}], pages={"L1": [json.dumps({"payload": {"other": []}})]}),
        _tools(lists=[{"id": "L1"}], pages={"L1": [_page([{"type": "email"}])]}),
        _tools(lists=[{"id": "L1"}], pages={"L1": [_page(["dana@acme.example"])]}),
        _tools(
            lists=[{"id": "L1"}],
            pages={"L1": [_page(_emails("a@acme.example"), page=1, total=3), _page([], total=3)]},
        ),
    ],
)
def test_a_reply_that_is_not_the_whole_readable_list_is_an_error(tools):
    assert _read(tools).status == "error"


FIRST = _page(_emails("a@acme.example"), page=1, total=3)


@pytest.mark.parametrize(
    "pages",
    [
        [_page([])],
        [_page(_emails("a@acme.example"))],
        [FIRST, _page([])],
        [FIRST, _page(_emails("a@acme.example"))],
        [_page(_emails("a@acme.example"), page=1, total="3")],
        [_page(_emails("a@acme.example"), page=1, total=True)],
        [_page(_emails("a@acme.example"), page=None, total=1)],
        [_page(_emails("a@acme.example"), page=1, total=0)],
        [FIRST, FIRST, FIRST],  # the page asked for is ignored, so later pages are never seen
        # A later page says the list is shorter than the first page said.
        [FIRST, _page([], page=2, total=0)],
        [FIRST, _page([], page=2, total=2)],
        [FIRST, _page(_emails("b@acme.example"), page=2, total=2)],
    ],
)
def test_a_page_that_does_not_say_where_it_is_in_the_list_is_an_error(pages):
    assert _read(_tools(lists=[{"id": "L1"}], pages={"L1": pages})).status == "error"


def test_a_full_page_of_lists_that_repeats_is_an_error():
    """The fake ignores the page asked for, so lists past the first hundred are never seen."""
    lists = [{"id": f"L{n}"} for n in range(dnc_read.PAGE_SIZE)]
    pages = {entry["id"]: [_page([], page=1, total=1)] for entry in lists}
    assert _read(_tools(lists=lists, pages=pages)).status == "error"


def test_a_full_page_of_lists_followed_by_an_empty_page_is_read_whole():
    lists = [{"id": f"L{n}"} for n in range(dnc_read.PAGE_SIZE)]
    entry = {e["id"]: [_page(_emails(f"{e['id']}@acme.example"), page=1, total=1)] for e in lists}

    async def list_dnc_lists(*, page=1, page_size=100):
        return json.dumps({"payload": lists if page == 1 else []})

    read = _read(replace(_tools(pages=entry), list_dnc_lists=list_dnc_lists))
    assert (read.status, len(read.emails)) == ("ok", dnc_read.PAGE_SIZE)


def test_a_list_that_never_ends_is_an_error(monkeypatch):
    monkeypatch.setattr(dnc_read, "MAX_PAGES", 3)
    pages = [_page(_emails(f"p{n}@acme.example"), page=n, total=9) for n in range(1, 10)]
    assert _read(_tools(lists=[{"id": "L1"}], pages={"L1": pages})).status == "error"


def test_no_key_is_not_configured():
    assert _read(_tools(lists=NOT_CONFIGURED)).status == "not_configured"


def _values(answer):
    async def dnc_values():
        if isinstance(answer, Exception):
            raise answer
        return answer

    return dnc_values


def test_an_adapters_one_call_read_is_used_and_both_domain_spellings_are_domains():
    read = _read(_tools(values=_values({"dana@acme.example", "@bracken.example", "other.example"})))
    assert read.status == "ok"
    assert read.emails == {"dana@acme.example"}
    assert read.domains == {"bracken.example", "other.example"}


@pytest.mark.parametrize("answer", ["[sequencer-error] incomplete", None, RuntimeError("down")])
def test_an_adapter_read_that_did_not_complete_is_an_error(answer):
    assert _read(_tools(values=_values(answer))).status == "error"
