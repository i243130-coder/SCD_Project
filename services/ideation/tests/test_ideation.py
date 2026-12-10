from fastapi.testclient import TestClient

from src import main
from src.agents import extract_fields_rule, novelty_ok, suggest_change_rule, template_ideas


def no_kb(monkeypatch):
    async def empty(q, k=5):
        return []

    monkeypatch.setattr(main, "kb_search", empty)
    monkeypatch.delenv("HOSTED_MODEL", raising=False)
    monkeypatch.setenv("LLM_MODE", "live")


def test_idea_without_gap_evidence_rejected(monkeypatch):
    no_kb(monkeypatch)
    monkeypatch.setattr(
        main,
        "template_ideas",
        lambda p: [
            {"title": "A", "one_liner": "x", "problem": "p", "customer": "c", "gap_evidence_ids": []},
            {"title": "B", "one_liner": "x", "problem": "p", "customer": "c", "gap_evidence_ids": ["card_1#c0"]},
        ],
    )
    out = TestClient(main.app).post("/generate", json={"gaps": [], "count": 2}).json()
    assert [i["title"] for i in out] == ["B"]


def test_template_ideas_cite_gaps():
    ideas = template_ideas(
        {
            "gaps": [
                {"description": "It's annoying", "evidence_ids": ["card_0#c0"]},
                {
                    "description": "Is there a tool to track RSVPs?",
                    "title": "Tool to track RSVPs",
                    "need": "track RSVPs",
                    "customer": "students",
                    "evidence_ids": ["card_1#c0"],
                },
            ]
        }
    )
    assert [(i["title"], i["gap_evidence_ids"]) for i in ideas] == [("Tool to track RSVPs", ["card_1#c0"])]


def test_novelty_rejects_renamed_copy():
    assert not novelty_ok(
        {"title": "Eventbrite ticketing platform", "one_liner": ""}, ["Eventbrite ticketing platform"]
    )
    assert novelty_ok(
        {"title": "Society RSVP helper", "one_liner": "for robotics clubs"}, ["Eventbrite ticketing platform"]
    )


def test_extract_fields_rule():
    f = extract_fields_rule("A mobile app for university robotics societies")
    assert f["platform"] == "mobile" and f["customer"].startswith("university") and f["scope"] is None


def test_suggest_change_wording(monkeypatch):
    no_kb(monkeypatch)
    r = (
        TestClient(main.app)
        .post("/suggest_change", json={"dimension": "feasibility", "delta": 0.5, "change": "raise"})
        .json()
    )
    assert "one core feature" in r["change"]


EV = [
    {
        "id": "card_1#c0",
        "source": "yc",
        "name": "Ruvo",
        "text": "Ruvo. Global dollar account for freelancers in Brazil",
    },
    {"id": "card_2#c0", "source": "yc", "name": "Alder", "text": "Alder. AI employees for finance and accounting"},
]


def test_skeptic_copy_is_fatal_and_neighbour_is_not(monkeypatch):
    no_kb(monkeypatch)
    idea = {"title": "Dollar account", "text": "A global dollar account for freelancers living in Brazil"}
    r = TestClient(main.app).post("/skeptic", json={"idea": idea, "evidence": EV, "profile": {}}).json()
    assert [(o["evidence_ids"], o["fatal"]) for o in r] == [(["card_1#c0"], True), (["card_2#c0"], False)]


def test_skeptic_accepts_both_reply_shapes_and_drops_invented_ids(monkeypatch):
    no_kb(monkeypatch)
    good = {"dimension": "risk", "text": "t", "evidence_ids": ["card_2#c0"], "fatal": True}
    objs = [good, {**good, "evidence_ids": ["card_9#c0"]}, {"text": "broken"}]
    monkeypatch.setattr(main, "llm_enabled", lambda: True)
    for reply in (objs, {"objections": objs}):

        async def ask(*_, reply=reply):
            return reply

        monkeypatch.setattr(main, "ask_json", ask)
        r = TestClient(main.app).post("/skeptic", json={"idea": {"title": "Chess clock"}, "evidence": EV}).json()
        assert [o["evidence_ids"] for o in r] == [["card_2#c0"]]


def test_suggest_change_matches_the_change():
    assert suggest_change_rule({"dimension": "feasibility", "change": "add 5 hours/week (to 15)"}) == (
        "Plan more hours per week"
    )
    both = suggest_change_rule({"change": "raise competition by 1 (to 3) and raise risk by 1 (to 3)"})
    assert "underserved segment" in both and "sensitive data" in both
