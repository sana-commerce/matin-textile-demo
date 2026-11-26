from unittest.mock import patch

from sana_core.events_web import events_response, render_events_page


def test_event_page_renders_filters_and_escapes_event_content():
    html = render_events_page(
        {"items": [{
            "occurred_at": "2026-01-01T10:00:00+00:00",
            "actor_type": "ai_agent", "actor_label": "Sojan <bot>",
            "actor_user_id": None, "event_code": "assistant.action",
            "category": "ai", "entity_type": "report",
            "entity_id": "<script>alert(1)</script>", "outcome": "success",
            "details": {"note": "<script>"},
        }], "total": 1, "page": 1, "pages": 1},
        {"event_code": "assistant.action", "actor_type": "ai_agent"},
    )
    assert 'dir="rtl"' in html
    assert 'name="start_at"' in html
    assert 'name="end_at"' in html
    assert 'name="category"' in html
    assert "&lt;script&gt;" in html
    assert "<script>alert(1)</script>" not in html


@patch("sana_core.events_web.has_permission", return_value=False)
def test_event_search_requires_view_permission(_permission):
    status, headers, body = events_response(
        user_id="u1", organization_id="org1", filters={}
    )
    assert status == 403
    assert "رویدادها".encode("utf-8") in body


@patch("sana_core.events_web.search_events")
@patch("sana_core.events_web.has_permission", return_value=True)
def test_event_search_passes_date_and_filter_values(_permission, search):
    search.return_value = {"items": [], "total": 0, "page": 1, "pages": 0}
    status, headers, body = events_response(
        user_id="u1", organization_id="org1",
        filters={"event_code": "auth.login", "page_size": "25"},
    )
    assert status == 200
    assert search.call_args.kwargs["organization_id"] == "org1"
    assert search.call_args.kwargs["event_code"] == "auth.login"
    assert search.call_args.kwargs["page_size"] == 25

@patch("sana_core.events_web.search_events")
@patch("sana_core.events_web.has_permission", return_value=True)
def test_branch_scoped_event_search_enforces_and_applies_branch(_permission, search):
    search.return_value = {"items": [], "total": 0, "page": 1, "pages": 0}
    status, headers, body = events_response(
        user_id="u1", organization_id="org1", branch_id="branch-7", filters={}
    )
    assert status == 200
    assert _permission.call_args.args == ("u1", "org1", "events.view", "branch-7")
    assert search.call_args.kwargs["branch_id"] == "branch-7"
