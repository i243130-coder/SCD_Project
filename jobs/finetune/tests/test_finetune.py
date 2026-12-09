import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from build_dataset import build  # noqa: E402
from common import DIMS, labelled_ideas, norm  # noqa: E402
from split import split  # noqa: E402

CARDS = [
    {
        "id": f"card_{i}",
        "name": f"Product {i}",
        "summary": f"does thing {i}",
        "source": "github",
        "text": f"Product {i}. An open-source tool that does thing {i} for small teams.",
    }
    for i in range(40)
]


def test_only_product_ideas_are_sampled():
    from build_dataset import is_product_idea

    long = "x" * 60
    assert is_product_idea({"source": "github", "name": "tool", "text": long})
    assert is_product_idea({"source": "hackernews", "name": "Show HN: Tool", "text": long})
    assert not is_product_idea({"source": "hackernews", "name": "Ask HN: Thoughts?", "text": long})
    assert not is_product_idea({"source": "github", "name": "repo", "text": "repo."})  # no real description


def fake_search(q, k):
    return [{"evidence_id": f"card_e{j}#c0", "card_id": f"card_e{j}", "quote": "q"} for j in range(k)]


def test_build_excludes_tuning_set_ideas():
    excl = {norm("Product 3 does thing 3")}
    rows = build(CARDS, fake_search, 60, exclude=excl)
    assert all(r["idea_id"] != "card_3" for r in rows)
    assert {r["dimension"] for r in rows} == set(DIMS)
    assert {r["evidence_strength"] for r in rows} == {0, 1, 2, 3}


def test_labelled_file_is_read():
    assert norm("RSVP and attendance tool for university robotics societies, web only") in labelled_ideas()


def test_split_by_idea_and_checked_go_to_test():
    rows = []
    for i in range(20):
        for d in DIMS[:3]:
            rows.append(
                {
                    "idea_id": f"card_{i}",
                    "idea": f"P{i}: x",
                    "dimension": d,
                    "evidence": [],
                    "label": {"score": 3, "confidence": 0.5, "evidence_ids": [], "reason": ""},
                    "checked": i < 3,
                }
            )
    train, val, test = split(rows)
    tr, va, te = ({r["idea_id"] for r in part} for part in (train, val, test))
    assert not tr & te and not va & te and not tr & va  # one idea never sits in two sets
    assert {"card_0", "card_1", "card_2"} <= te  # hand-checked -> test only (final comparison)
    assert abs(len(te) / 20 - 0.2) <= 0.05
    assert va and not any(r.get("checked") for r in val)  # early stopping never sees the test set


def test_failed_drafts_never_become_training_targets():
    rows = [
        {
            "idea_id": f"card_{i}",
            "idea": f"P{i}: x",
            "dimension": "risk",
            "evidence": [],
            "checked": False,
            "label": {"score": None, "reason": "draft failed: timeout"} if i % 2 else {"score": 2, "reason": "ok"},
        }
        for i in range(30)
    ]
    train, val, _ = split(rows)
    assert all(not r["label"]["reason"].startswith("draft failed") for r in train + val)


class _Resp:
    def __init__(self, content):
        self.content = content


class _RateLimited(Exception):
    status_code = 429

    class response:  # noqa: N801
        headers = {"retry-after": "2"}


class FakeLLM:
    model = "fake"

    def __init__(self, replies):
        self.replies, self.calls = list(replies), 0

    async def chat(self, msgs):
        self.calls += 1
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return _Resp(r)


ROW = {"idea_id": "card_1", "idea": "X: y", "dimension": "risk", "evidence": [{"evidence_id": "e1", "quote": "q"}]}


async def test_label_retries_on_429_and_drops_invented_ids():
    from label_with_hosted import draft_one

    slept = []

    async def sleep(s):
        slept.append(s)

    llm = FakeLLM([_RateLimited(), '{"score": 4, "confidence": 0.8, "evidence_ids": ["e1", "e999"], "reason": "r"}'])
    label = await draft_one(llm, ROW, sleep)
    assert slept == [2.0] and llm.calls == 2
    assert label["score"] == 4 and label["evidence_ids"] == ["e1"] and label["dropped_invented_ids"] == 1


async def test_label_out_of_range_score_becomes_null():
    from label_with_hosted import draft_one

    label = await draft_one(FakeLLM(['{"score": 9, "confidence": 3}']), ROW)
    assert label["score"] is None and label["confidence"] == 0.0


async def test_label_resume_keeps_done_rows_and_retries_failed_ones():
    from label_with_hosted import run

    rows = [ROW, {**ROW, "idea_id": "card_2"}]
    previous = [
        {**ROW, "label": {"score": 3, "reason": "ok"}},
        {**rows[1], "label": {"score": None, "reason": "draft failed: timeout"}},
    ]
    llm = FakeLLM(['{"score": 2, "confidence": 0.5, "evidence_ids": [], "reason": "r"}'])
    out = await run(llm, rows, previous, lambda rs: None)
    assert llm.calls == 1  # only the failed row was sent again
    assert [r["label"]["score"] for r in out] == [3, 2.0]


class _BadJSON(Exception):
    status_code = 400

    def __str__(self):
        return "Error code: 400 - Failed to validate JSON. Please adjust your prompt."


async def test_label_retries_invalid_json_then_gives_up():
    from label_with_hosted import draft_one

    ok = await draft_one(FakeLLM([_BadJSON(), '{"score": 1, "confidence": 0.4}']), ROW)
    assert ok["score"] == 1.0
    failed = await draft_one(FakeLLM([_BadJSON(), _BadJSON(), _BadJSON()]), ROW)
    assert failed["reason"].startswith("draft failed")


def test_evidence_query_strips_noise():
    from build_dataset import evidence_query

    q = evidence_query(
        {"name": "Show HN: Subscriber.dev", "summary": "Hey HN,<p>alternative to <a href='x'>Loops</a> https://a.io"}
    )
    assert q == "Subscriber.dev alternative to Loops"


async def test_pacer_spaces_calls():
    from label_with_hosted import Pacer

    now, slept = [100.0], []

    async def sleep(s):
        slept.append(round(s, 2))
        now[0] += s

    p = Pacer(9, sleep=sleep, clock=lambda: now[0])
    await p.wait()  # first call: no wait
    now[0] += 2  # the call took 2 s
    await p.wait()
    assert slept == [7.0]


async def test_hung_call_times_out_and_is_retried(monkeypatch):
    import asyncio

    import label_with_hosted as lw

    monkeypatch.setattr(lw, "CALL_TIMEOUT_S", 0.05)

    class Hang(FakeLLM):
        async def chat(self, msgs):
            self.calls += 1
            if self.calls == 1:
                await asyncio.sleep(10)  # never answers
            return _Resp('{"score": 2, "confidence": 0.5}')

    llm = Hang([])
    label = await lw.draft_one(llm, ROW)
    assert label["score"] == 2.0 and llm.calls == 2


def _draft(i, failed=False):
    reason = "draft failed: x" if failed else "ok"
    return {
        "idea_id": f"card_{i}",
        "dimension": "risk",
        "idea": f"idea {i}",
        "evidence": [{"evidence_id": "e1", "quote": "q"}],
        "label": {"score": 2.0, "confidence": 0.5, "evidence_ids": ["e1"], "reason": reason},
        "checked": False,
        "checked_by": None,
    }


def test_checks_survive_a_labelling_rewrite_and_overlay_drafts():
    from common import with_checks

    checks = [{"key": "card_1|risk", "label": {"score": 4.0}, "checked_by": "Ali"}]
    rewritten = [_draft(2), _draft(1), _draft(0)]  # the labeller rewrote and reordered drafts.jsonl
    merged = {r["idea_id"]: r for r in with_checks(rewritten, checks)}
    assert merged["card_1"]["checked"] and merged["card_1"]["checked_by"] == "Ali"
    assert merged["card_1"]["label"]["score"] == 4.0
    assert not merged["card_0"]["checked"]


def test_review_tool_saves_to_checks_file_and_hides_failed(tmp_path, monkeypatch):
    import review_tool
    from common import read_jsonl, write_jsonl
    from fastapi.testclient import TestClient

    drafts, checks = tmp_path / "drafts.jsonl", tmp_path / "checks.jsonl"
    write_jsonl(drafts, [_draft(0, failed=True), _draft(1)])
    monkeypatch.setattr(review_tool, "DRAFTS", drafts)
    monkeypatch.setattr(review_tool, "CHECKS", checks)
    review_tool.MEMBER["name"] = "Ali"
    c = TestClient(review_tool.app)
    page = c.get("/").text
    assert "idea 1" in page and "idea 0" not in page  # failed drafts are not offered for review
    before = drafts.read_text()
    c.post("/save", data={"k": "card_1|risk", "score": "9", "confidence": "0.8", "ids": "e1,bogus", "reason": "r"})
    assert drafts.read_text() == before  # drafts.jsonl is never written by the review tool
    (saved,) = read_jsonl(checks)
    assert saved["checked_by"] == "Ali" and saved["label"]["score"] is None  # out-of-range score -> abstain
    assert saved["label"]["evidence_ids"] == ["e1"]
    assert "All 1 drafted labels reviewed" in c.get("/").text


def test_spam_cards_are_left_out_of_candidates():
    spam = {
        "id": "card_spam",
        "name": "xmind-pro-2024",
        "summary": "Xmind Pro 2024",
        "source": "github",
        "url": "https://github.com/a/xmind-pro-2024",
        "text": "Xmind Pro 2024 for Windows 10/11. Mind mapping workspace with outlines and themes.",
    }
    rows = build([*CARDS, spam], fake_search, 60, exclude=set())
    assert all(r["idea_id"] != "card_spam" for r in rows) and rows


def test_split_drops_spam_ideas_and_reports_hand_checked_ones():
    from common import drop_spam_rows

    rows = [
        {"idea_id": f"card_{i}", "idea": f"P{i}: x", "dimension": "risk", "evidence": [], "checked": i == 0}
        | {"label": {"score": 3, "confidence": 0.5, "evidence_ids": [], "reason": ""}}
        for i in range(20)
    ]
    spam = {"card_0": "cracked_app", "card_1": "setup_guide"}
    kept, dropped = drop_spam_rows(rows, spam)
    assert len(kept) == 18 and {r["idea_id"] for r in dropped} == set(spam)
    assert [r["idea_id"] for r in dropped if r["checked"]] == ["card_0"]  # reported by the caller, never silent
    train, val, test = split(rows, spam=spam)
    assert not {"card_0", "card_1"} & {r["idea_id"] for r in train + val + test}
    assert drop_spam_rows(rows, None) == (rows, [])  # no snapshot: nothing dropped (main() warns loudly)


def test_human_checks_file_is_still_applied_and_untouched():
    from common import CHECKS, read_jsonl, with_checks

    before = CHECKS.read_bytes()
    checks = read_jsonl(CHECKS)
    drafts = [
        {"idea_id": c["key"].split("|")[0], "dimension": c["key"].split("|")[1], "label": {"score": 1}} for c in checks
    ]
    assert all(r["checked"] for r in with_checks(drafts, checks))
    assert CHECKS.read_bytes() == before


def test_spam_is_recognised_from_idea_text_when_the_card_is_no_longer_in_the_snapshot():
    from common import spam_by_idea

    rows = [
        {"idea_id": "card_a", "idea": "xmind-pro-2024: Xmind Pro 2024 for Windows 10/11. Mind mapping workspace."},
        {"idea_id": "card_b", "idea": "coregold-saas-pass: 用 CoreGold 虚拟卡卡死所有扣费"},
        {"idea_id": "card_c", "idea": "SmoothScroll: Free smooth-scrolling utility for Windows 10/11, zero telemetry."},
        {"idea_id": "card_d", "idea": "Show HN: Cards: virtual card API for teams"},
        {"idea_id": "card_e", "idea": "Product 3: does thing 3"},
    ]
    assert spam_by_idea(rows) == {"card_a": "cracked_app", "card_b": "virtual_card_ad"}
    assert spam_by_idea(rows, {"card_e": "setup_guide"})["card_e"] == "setup_guide"  # snapshot lookup wins too


def test_split_main_reports_a_hand_checked_spam_row_and_leaves_the_checks_file_alone(tmp_path, monkeypatch, capsys):
    import json

    import split as split_mod
    from common import write_jsonl

    checks = tmp_path / "human_checks.jsonl"
    checks.write_text(
        json.dumps(
            {
                "key": "card_spam|risk",
                "label": {"score": None, "confidence": 0.0, "evidence_ids": [], "reason": "no evidence"},
                "checked_by": "Human",
            }
        )
        + "\n"
    )
    before = checks.read_bytes()
    label = {"score": 2, "confidence": 0.5, "evidence_ids": [], "reason": "ok"}
    drafts = [
        {
            "idea_id": "card_spam",
            "idea": "xmind-pro-2024: Xmind Pro 2024 for Windows 10/11. Mind maps.",
            "dimension": "risk",
            "evidence": [],
            "label": label,
        }
    ] + [
        {"idea_id": f"card_{i}", "idea": f"P{i}: x", "dimension": "risk", "evidence": [], "label": label}
        for i in range(10)
    ]
    write_jsonl(tmp_path / "data/raw/drafts.jsonl", drafts)
    monkeypatch.setattr(split_mod, "HERE", tmp_path)
    monkeypatch.setattr(split_mod, "CHECKS", checks)
    monkeypatch.setattr(split_mod, "spam_ids", lambda: None)
    split_mod.main()
    out = capsys.readouterr().out
    assert "DROPPED hand-checked spam row card_spam|risk (rule cracked_app)" in out
    card = (tmp_path / "dataset_card.md").read_text()
    assert "spam rows dropped before the split: 1 (of which hand-checked: 1)" in card
    assert "card_spam|risk" in card and "card_spam" not in (tmp_path / "data/train.jsonl").read_text()
    assert checks.read_bytes() == before


def test_training_prompt_is_the_serving_prompt():
    """The request captured from M9's API, sent to M10's /score, must give the model the same messages as training."""
    import json

    from common import to_chat
    from fastapi.testclient import TestClient
    from serving import REFERENCE_PROFILE, SCORER_OF, evidence_items, service

    validators, scorer = service("validators", "main"), service("scorer", "main")
    seen = {}

    class Spy:
        name = "spy"

        async def generate(self, req, rubric_text):
            seen[req.dimension] = service("scorer", "backends").build_messages(req, rubric_text)
            return json.dumps({"score": 3, "confidence": 0.5, "evidence_ids": ["card_a#c0"], "reason": "r"}), {}

    scorer.app.state.primary = Spy()
    m10 = TestClient(scorer.app)

    async def score_fn(req):
        r = m10.post("/score", json=req.model_dump(mode="json"))
        return service("scorer", "main").DimensionScore.model_validate(r.json())

    validators.app.state.score_fn = score_fn
    try:
        for dim in DIMS:
            row = {
                "idea_id": "card_1",
                "idea": "Invoice tool: reminders for freelancers",
                "dimension": dim,
                "evidence": [
                    {"evidence_id": "card_a#c0", "quote": "I am tired of [unpaid] invoices", "source": "hackernews"},
                    {"evidence_id": "card_b#c0", "quote": "Invoice reminders for freelancers", "source": "github"},
                ],
                "label": {"score": 2, "confidence": 0.5, "evidence_ids": ["card_a#c0", "unpaid"], "reason": "r"},
            }
            body = {
                "idea": {"text": row["idea"]},
                "evidence": [e.model_dump(mode="json") for e in evidence_items(row)],
                "profile": REFERENCE_PROFILE,
            }
            r = TestClient(validators.app).post(f"/score/{SCORER_OF[dim]}", json=body)
            assert r.status_code == 200
            chat = to_chat(row)["messages"]
            assert chat[:2] == seen[dim]
            assert "FEATURES: {}" not in chat[1]["content"] and "I am tired of [unpaid]" in chat[1]["content"]
            assert json.loads(chat[2]["content"])["evidence_ids"] == ["card_a#c0"]  # only ids that were shown
    finally:
        validators.app.state.score_fn = scorer.app.state.primary = None


async def test_comparison_judges_the_raw_reply():
    from compare_models import check_reply, metrics, run

    good = '{"score": 4, "confidence": 0.8, "evidence_ids": ["e1"], "reason": "r"}'
    assert check_reply(good, {"e1"}) == {"valid": True, "pred": 4.0, "ids_real": True}
    assert check_reply(good, {"e2"}) == {"valid": True, "pred": None, "ids_real": False}  # invented id -> abstain
    for bad in ('{"detail": "error"}', "[]", "oops", good.replace("4", "9"), good.replace('["e1"]', '"e1"')):
        assert not check_reply(bad, {"e1"})["valid"]

    class Down:
        async def generate(self, req, rubric):
            raise ConnectionError("down")

    req = {"rubric": "risk@v1", "dimension": "risk", "idea": {"text": "x"}, "evidence": [], "features": {}}
    rows = await run(Down(), [{"request": req, "idea_id": "c", "dimension": "risk", "human_score": 2}])
    m = metrics(rows)
    assert m["errors"] == 1 and m["valid_json"] is None and m["mae"] is None
    base = {"latency_ms": 1, "cost": 0.0, "valid": True, "ids_real": True}
    m = metrics(
        [base | {"pred": 4.0, "human": 2.0}, base | {"pred": None, "human": None}, base | {"pred": 1.0, "human": None}]
    )
    assert m["mae"] == 2 and m["n_both_scored"] == 1 and m["abstain_agreement"] == 0.667
