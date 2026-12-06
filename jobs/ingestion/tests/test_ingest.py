from src.ingest import CardStore, canonical_url, card_id, ingest, normalise

RAW = [
    {
        "source": "hn",
        "external_id": "1",
        "url": "https://www.ClubHub.io/?utm_source=hn",
        "title": "Show HN: ClubHub - events for societies",
        "text": "Manage RSVPs. Contact me at me@x.io",
        "published_at": "2026-01-01",
    },
    {
        "source": "github",
        "external_id": "2",
        "url": "https://github.com/x/clubhub",
        "title": "ClubHub",
        "text": "Open source club event manager by @someone",
        "published_at": "2026-02-01",
    },
    {"source": "producthunt", "external_id": "3", "url": "https://rsvply.com", "title": "RSVPly", "text": "RSVP pages"},
]


def test_canonical_url_strips_tracking_and_slash():
    assert canonical_url("https://www.ClubHub.io/?utm_source=hn") == canonical_url("https://clubhub.io")
    assert card_id("https://clubhub.io/") == card_id("http://www.clubhub.io")


def test_idempotent_second_run_adds_nothing():
    store = CardStore()
    first = ingest(RAW, store, "2026-11-01T00:00:00+00:00")
    second = ingest(RAW, store, "2026-11-01T00:00:00+00:00")
    assert first["added"] == 2 and second["added"] == 0 and second["total_cards"] == first["total_cards"]


def test_near_duplicate_merge_adds_platform():
    store = CardStore()
    rep = ingest(RAW, store)
    assert rep["merged"] == 1
    hub = store.cards[card_id(RAW[0]["url"])]
    assert {s["platform"] for s in hub["sources"]} == {"hackernews", "github"}


def test_empty_input():
    rep = ingest([], CardStore())
    assert rep["added"] == 0 and rep["total_cards"] == 0


def test_pii_stripped():
    c = normalise(RAW[1], "t")
    assert "@someone" not in c["text"]
    assert "me@x.io" not in normalise(RAW[0], "t")["text"]


def test_rerun_changes_nothing_and_keeps_merged_text():
    # two HN posts linking the same product URL + a GitHub twin: a re-run must report 0 updates and keep every text
    raw = [*RAW, {**RAW[0], "external_id": "9", "text": "Second launch post, now with waitlists"}]
    store = CardStore()
    ingest(raw, store, "2026-11-01T00:00:00+00:00")
    hub = store.cards[card_id(RAW[0]["url"])]
    before = (hub["content_hash"], hub["text"])
    for _ in range(2):
        rep = ingest(raw, store, "2026-11-02T00:00:00+00:00")
        assert rep["added"] == 0 and rep["updated"] == 0 and rep["merged"] == 0
    assert (hub["content_hash"], hub["text"]) == before
    for needle in ("Manage RSVPs", "waitlists", "Open source club event manager"):
        assert needle in hub["text"]


def test_changed_source_text_counts_as_one_update():
    store = CardStore()
    ingest(RAW, store, "t1")
    rep = ingest([{**RAW[2], "text": "RSVP pages with reminders"}], store, "t2")
    assert rep["updated"] == 1 and "reminders" in store.cards[card_id(RAW[2]["url"])]["text"]


SPAM_ITEM = {
    "source": "github",
    "external_id": "77",
    "url": "https://github.com/rand-user-123/xmind-pro-2024",
    "title": "xmind-pro-2024",
    "text": "Xmind Pro 2024: mind mapping workspace for Windows 10/11, with dynamic outlines",
}


def test_fake_cracked_app_repos_are_dropped_and_purged():
    rep = ingest([*RAW, SPAM_ITEM], CardStore())
    assert rep["spam"] == 1 and rep["total_cards"] == 2
    # a snapshot written before the filter existed still holds one: the next run removes it
    old = CardStore([normalise(SPAM_ITEM, "t"), normalise(RAW[2], "t")])
    rep = ingest([], old)
    assert rep["spam"] == 1 and list(old.cards) == [card_id(RAW[2]["url"])]


def test_windows_phrase_on_hn_is_not_treated_as_spam():
    hn = {**SPAM_ITEM, "source": "hn", "url": "https://news.ycombinator.com/item?id=1"}
    assert ingest([hn], CardStore())["spam"] == 0
