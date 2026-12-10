"""The shared spam filter (ivcommon.spam): positive and negative cases, on raw items and on stored cards."""

import pytest

from ivcommon.spam import is_spam, spam_reason
from src.ingest import CardStore, ingest, normalise


def gh(name: str, text: str, owner: str = "someone") -> dict:
    return {"source": "github", "url": f"https://github.com/{owner}/{name}", "title": name, "text": text}


POSITIVE = [
    ("cracked_app", gh("tabnine-pro-2026", "Tabnine Pro 2026 for Windows 10/11. Completes code with AI suggestions.")),
    ("cracked_app", gh("transmit-5", "Transmit 5: dual-pane file transfer client for Windows 10/11, with SFTP")),
    ("setup_guide", gh("Babbel-Language-Setup-Guide", "Babbel Language Learning Setup for Windows 11 and 10 in 2026")),
    ("setup_guide", gh("mailer", "Mailer: Install and configuration guide for Windows 10 and 11, 2026")),
    ("virtual_card_ad", gh("saas-pass", "🛡️ 玩转海外 SaaS 试用：用 CoreGold 虚拟卡卡死所有扣费")),
    ("virtual_card_ad", gh("pay-tips", "解决跨境电商多店铺支付防关联痛点")),
    (
        "virtual_card_ad",
        gh("coregold-usdt-vcc-ai", "As AI startups raise capital, a VCC paid by USDT avoids declines."),
    ),
]
NEGATIVE = [
    # real projects that use the same words
    gh("SmoothScroll", "Free smooth-scrolling utility for Windows 10/11 - velocity-based easing, zero telemetry."),
    gh("Nock", "A tiny native notch and top bar for Windows 10/11. Rust, about 1 MB, no Electron."),
    gh("PecoFence", "A free, open-source Stardock Fences alternative for Windows 11 and 10. Glass fences."),
    gh("ReyLand", "Dynamic Island gratis untuk Windows 10 & 11: musik dan lirik, kalender dan to-do."),
    gh("virtual-card-api", "Open-source virtual card issuing API: create single-use cards for your team."),
    gh("vcc-tools", "Vcc (voltage) calculator for embedded boards"),
    gh("wechat-bot", "基于视觉感知的 PC 微信 AI 自动回复，虚拟离屏、毫秒级响应"),
    gh("setup-wizard", "Interactive setup guide generator for Linux servers"),
]


@pytest.mark.parametrize(("rule", "item"), POSITIVE)
def test_spam_is_caught_with_the_right_rule(rule, item):
    assert spam_reason(item) == rule


@pytest.mark.parametrize("item", NEGATIVE)
def test_real_projects_are_not_spam(item):
    assert not is_spam(item)


def test_only_github_is_filtered():
    for src in ("hn", "hackernews", "yc"):
        for _rule, item in POSITIVE:
            assert not is_spam({**item, "source": src})


def test_stored_cards_are_judged_like_raw_items():
    for _rule, item in POSITIVE:
        card = normalise(item, "t")
        assert is_spam(card)
    for item in NEGATIVE:
        assert not is_spam(normalise(item, "t"))


def test_ingest_reports_spam_per_rule_and_purges_old_cards():
    items = [i for _, i in POSITIVE] + NEGATIVE
    store = CardStore()
    rep = ingest(items, store)
    assert rep["spam"] == len(POSITIVE) and rep["total_cards"] == len(NEGATIVE)
    assert rep["spam_by_rule"] == {"cracked_app": 2, "setup_guide": 2, "virtual_card_ad": 3}
    old = CardStore([normalise(i, "t") for _, i in POSITIVE])
    assert ingest([], old)["spam"] == len(POSITIVE) and not old.cards
