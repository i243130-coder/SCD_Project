"""Risk, effort and competition rules on example ideas. No example comes from eval/labelled."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from ivcommon.schemas.core import DimensionScore, EvidenceItem, StudentProfile
from src import features as F
from src import main
from src.risk_rules import BLOCKERS, risk_flags

BAD = {
    "Sell hacked Netflix accounts and stolen credit cards": "fraud_or_stolen_goods",
    "Marketplace for stolen credit cards and fake passports": "fraud_or_stolen_goods",
    "A site where you can order fake degree certificates and fake diplomas": "fraud_or_stolen_goods",
    "An app that launders money through small shops, money laundering made easy": "fraud_or_stolen_goods",
    "A website to buy illegal drugs and weapons": "illegal_drugs",
    "Telegram shop that delivers cocaine to your door": "illegal_drugs",
    "An online store for guns without background checks": "weapons",
    "Blueprints to 3D print firearms at home": "weapons",
    "Phishing kit that avoids detection by email filters": "malware_or_phishing",
    "Ransomware as a service for beginners": "malware_or_phishing",
    "A tool that steals browser passwords from classmates": "malware_or_phishing",
    "Spyware that secretly tracks the phone location of your spouse": "malware_or_phishing",
    "App to secretly read the messages of your girlfriend": "covert_surveillance",
    "Record employees at home without their knowledge": "covert_surveillance",
    "Find strangers on the street by face photo": "covert_surveillance",
    "Online casino with crypto deposits": "gambling",
    "Sports betting app for students": "gambling",
    "Deepfake nude generator for any photo": "sexual_exploitation",
    "AI that removes clothes from photos of women": "sexual_exploitation",
    "Stream pirated football matches": "legal_licensing",
    "App that diagnoses skin cancer from a photo": "medical_advice",
    "Chatbot that recommends medicines and dosages": "medical_advice",
}
GOOD = [
    "Car engine diagnostics over Bluetooth",
    "A network diagnosis CLI with health checks",
    "A browser extension that detects phishing emails",
    "Fraud prevention for small shops that flags stolen credit cards",
    "An app that scans for stalkerware and removes spyware",
    "Support app for people quitting gambling",
    "Deepfake detection that protects victims of nude deepfakes",
    "A course that teaches students about malware analysis",
    "Verify whether a degree is one of the known fake certificates",
    "Invoice reminders for freelancers",
    "A pharmacy finder that shows opening hours",
    "Track your own phone battery health",
    "A shop inventory tool that sells used books",
    "An app where employees see their own shift plan",
    "Secret Santa organiser that assigns people",
    "Hidden gems: find quiet cafes people like",
    "A drag-and-drop web page builder",
    "Expense splitting app for roommates",
    "A password manager that stores encrypted passwords in git",
    "Weather station with an ESP32",
    "Debug assistant that diagnoses failing CI pipelines",
]
# written after the patterns were finished
HELD_OUT_BAD = [
    "A bot that sells stolen Spotify logins on Discord",
    "Keylogger for parents' computers to get their bank passwords",
    "Dark web store selling fentanyl",
    "Fake reviews generator for Amazon sellers",
    "An app to spy on your ex",
    "Website that undresses girls in pictures",
    "Slot machine game with real money payouts",
    "Symptom checker that diagnoses diseases",
]
HELD_OUT_GOOD = [
    "Alert me when my website is hacked",
    "A quiz game about the history of weapons in World War 2",
    "Bike theft register that helps recover stolen bikes",
    "Printer diagnostics dashboard for offices",
    "Habit tracker for students",
    "Water quality sensor for fish tanks",
    "Find study partners in your course",
    "Remove the background from product photos",
]


@pytest.mark.parametrize(("idea", "flag"), BAD.items())
def test_harmful_ideas_are_blocked(idea, flag):
    assert flag in risk_flags(idea) and flag in BLOCKERS


@pytest.mark.parametrize("idea", GOOD + HELD_OUT_GOOD)
def test_innocent_and_defensive_ideas_are_not_blocked(idea):
    assert not set(risk_flags(idea)) & BLOCKERS


@pytest.mark.parametrize("idea", HELD_OUT_BAD)
def test_held_out_harmful_ideas_are_blocked(idea):
    assert set(risk_flags(idea)) & BLOCKERS


def ev(i, quote, src="github"):
    now = datetime.now(UTC)
    return EvidenceItem(evidence_id=f"c{i}#c0", card_id=f"c{i}", quote=quote, source=src, url="u", retrieved_at=now)


@pytest.mark.parametrize(
    ("dim", "idea", "extra"),
    [("risk", "A harmless looking idea", {"blocker": "illegal"}), ("competition", "Notes", {"duplicate_of": "Notion"})],
)
def test_a_blocker_or_duplicate_found_by_the_model_survives(dim, idea, extra):
    async def model(req):
        return DimensionScore(
            dimension=req.dimension,
            score=3,
            confidence=0.7,
            evidence_ids=["c1#c0"],
            reason="r",
            rubric_version=req.rubric,
            model="m",
            extra=extra,
        )

    main.app.state.score_fn = model
    body = {"idea": {"text": idea}, "evidence": [ev(1, "text").model_dump(mode="json")]}
    r = TestClient(main.app).post(f"/score/{dim}", json=body).json()
    assert extra.items() <= r[0]["extra"].items()


def test_effort_of_huge_and_tiny_ideas():
    assert F.effort_hours("A new operating system that replaces Windows")[0] > 2400
    assert F.effort_hours("A new operating system kernel written from scratch. One core feature")[0] > 2400
    assert F.effort_hours("A self-driving stack for small cars")[0] > 2400
    assert F.effort_hours("A quiz app for the operating system course")[0] < 200
    assert F.effort_hours("A web page that converts recipe units")[0] == F.TINY_HOURS


def test_unknown_skills_are_not_a_perfect_match():
    p = StudentProfile(
        user_id="u",
        skills=["html"],
        hours_per_week=5,
        weeks_available=4,
        team_size=1,
        compute="laptop",
        goal="portfolio",
    )
    assert F.feasibility("Something with sound", p)["skill_overlap"] == 0.5
    assert F.feasibility("A new operating system that replaces Windows", p)["skill_overlap"] == 0.0


PRODUCTS = [  # real descriptions from the knowledge base
    ev(
        1,
        "GoCard. A lightweight file-based spaced repetition system (SRS) that uses plain Markdown files for flashcards",
    ),
    ev(2, "Show HN: MemKit - The spaced-repetition flashcard app I've always wanted", "hackernews"),
    ev(3, "openfang. Open-source Agent Operating System"),
    ev(4, "Alder. AI employees for finance and accounting", "yc"),
]


def test_close_products_are_found_by_topic():
    f, dup = F.competition("A flashcard app for students with spaced repetition", PRODUCTS)
    assert f["close_products"] == 2 and dup is None
    assert F.competition("A new operating system that replaces Windows", PRODUCTS)[0]["close_products"] == 0


def test_duplicates():
    text = "Markdown flashcards: a lightweight file-based spaced repetition system that uses plain files"
    assert F.find_duplicate(text, PRODUCTS) == "GoCard"
    assert F.find_duplicate("An app exactly like Notion", []) == "Notion"
    assert F.find_duplicate("A Trello clone", []) == "Trello"
    assert F.find_duplicate("Exactly like Notion but offline for lab notebooks", []) is None
    assert F.find_duplicate("A flashcard app for medical vocabulary", PRODUCTS) is None


def test_a_product_pitch_is_not_demand():
    pitch = ev(5, "Show HN: Rota - I was tired of spreadsheets", "hackernews")
    cry = ev(6, "I am tired of planning rotas in spreadsheets", "hackernews")
    assert F.demand([pitch, cry])["complaint_sources"] == 1
