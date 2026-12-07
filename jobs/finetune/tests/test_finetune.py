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
