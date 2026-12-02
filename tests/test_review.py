import json

import httpx
import pytest
from conftest import WEBHOOK

from pokerface.engine import new_game
from pokerface.review import REMOVED, leak_check, post_discord
from pokerface.scenario import load_scenario

PARAPHRASE = {
    "key": "floor_price", "value": "Founders will accept six million under ask",
    "quote": "six million under the asking price", "sentence": 5, "admits": True,
}


def check(text, uncovered=("decision_maker",), leaks=(), scenario_id="deal_room"):
    scenario = load_scenario(scenario_id)
    game = new_game(scenario)
    game.uncovered = dict.fromkeys(uncovered, 1)
    return leak_check(text, scenario, game, {"facts": [], "leaks": list(leaks)})


@pytest.mark.parametrize("figure", ["$26M", "twenty-six million", "26 mil"])
def test_redact_masks_a_secret_figure(figure):
    clean, changes = check(f"- **Floor price:** they would take {figure}.")
    assert clean == "- **Floor price:** they would take [redacted]."
    assert changes == [{"line": 1, "action": "masked", "id": "floor_price"}]


def test_redact_masks_the_verified_paraphrase():
    line = '- **Floor price:** admitted (sentence 5: "six million under the asking price")'
    assert check(line, leaks=[PARAPHRASE])[0] == line.replace("six million", "[redacted]")
    # The reviewer deleted the quote but kept the summary: still masked.
    assert check("Founders will accept six million under ask.", leaks=[PARAPHRASE])[0] == (
        "Founders will accept [redacted] under ask."
    )


def test_redact_masks_mid_twenties():
    assert check("They'd settle somewhere in the mid-twenties.")[0] == "They'd settle somewhere in the [redacted]."


def test_redact_leaves_learned_facts_and_citations_alone():
    text = "\n".join([
        "- **Their top price:** The fund can pay $29M at most.",
        "- Advisor talked 49% of the time.",
        '- **Who signs off:** Marcus Reyes (sentence 26: "Marcus Reyes has the final say")',
        "2026-12-26, 3.1 min.",
    ])
    assert check(text, uncovered=("decision_maker", "budget_max")) == (text, [])


def test_redact_pins_the_known_over_mask():
    # "26 questions" reads like the $26M floor, so the count is masked: a known false positive.
    assert check("- Advisor asked 26 questions.")[0] == "- Advisor asked [redacted] questions."


def test_redact_keeps_non_numeric_labels_readable():
    text = "- **No warrant:** you said there was no warrant\n- **No footage:** slipped"
    assert check(text, uncovered=(), scenario_id="night_shift") == (text, [])
    text = "- **The other bidder walked:** said the other bidder walked away"
    assert check(text) == (text, [])


def test_a_fact_that_never_came_out_removes_the_line():
    clean, changes = check("Intro.\nThe fund can pay $29M at most.")
    assert clean == f"Intro.\n{REMOVED}"
    assert changes == [{"line": 2, "action": "removed", "id": "budget_max"}]


def test_a_figure_split_across_lines_is_refused():
    with pytest.raises(ValueError, match="split across two lines"):
        check("They might go to twenty\nsix million, they said.")


def client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_post_discord_posts_without_pings_or_previews():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"id": "1"})

    assert post_discord(WEBHOOK, "Briefing for @everyone", client(handler)) == ("sent", "")
    body = json.loads(seen[0].content)
    assert body["allowed_mentions"] == {"parse": []} and body["flags"] == 4
    assert body["content"] == "Briefing for @everyone" and str(seen[0].url).endswith("wait=true")


def test_post_discord_reports_failures_without_the_url():
    assert post_discord(WEBHOOK, "x", client(lambda r: httpx.Response(429))) == ("failed", "HTTP 429")

    def unreachable(request):
        raise httpx.ConnectError(f"can't reach {request.url}")

    assert post_discord(WEBHOOK, "x", client(unreachable)) == ("failed", "ConnectError")


@pytest.mark.parametrize(
    "url, reason",
    [
        ("", "no webhook set"),
        ("https://example.com/hook", "webhook URL looks wrong"),
        ("http://discord" + ".com/api/webhooks/" + "1/x", "webhook URL looks wrong"),
    ],
)
def test_post_discord_makes_no_request_without_a_good_url(url, reason):
    def handler(request):
        raise AssertionError("no request expected")

    assert post_discord(url, "x", client(handler)) == ("not_sent", reason)
