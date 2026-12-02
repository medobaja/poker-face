import json
import logging
import time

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
    return leak_check(text, scenario, game, {"date": "2026-12-26", "facts": [], "leaks": list(leaks)})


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


@pytest.mark.parametrize("decade", ["mid-twenties", "mid-20s", "high 20s"])
def test_redact_masks_a_decade_hint(decade):
    assert check(f"They'd settle somewhere in the {decade}.")[0] == "They'd settle somewhere in the [redacted]."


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
    text = "- **Q3 missed forecast:** you kept it"
    assert check(text) == (text, [])


def test_a_fact_that_never_came_out_removes_the_line():
    clean, changes = check("Intro.\nThe fund can pay $29M at most.")
    assert clean == f"Intro.\n{REMOVED}"
    assert changes == [{"line": 2, "action": "removed", "id": "budget_max"}]


@pytest.mark.parametrize(
    "disguise", ["(sentence 26000000)", "(sentence 26 million)", "2026-12-26T26000000", "floor26M", "x26,000,000"]
)
def test_a_figure_dressed_as_a_citation_or_date_is_still_masked(disguise):
    clean, changes = check(f"Floor: {disguise}")
    assert [c["id"] for c in changes] == ["floor_price"] and check(clean) == (clean, [])  # nothing left to find


@pytest.mark.parametrize(
    "disguise",
    [
        "_26M_", "__twenty-six million__", "floor_26M", "2**6**M", "~~26M~~", "||26M||", "[26M](https://x.example)",
        "2­6M", "2⁣6M", "2᠎6M", "²⁶M", "②⑥ million", "２６M",
        "twentysix million", "twenty-6 million", "26ish", "26mio", "26e6", "26_000_000",
        "a round 26M", "This year 26M is our floor", "a round twenty-six million", "26M — months of work",
        "floor_twenty-six_million", "2||6||M", "[their number](26M)", "[see note](we would take 26M)",
        "[the notes](https://example.com/floor-26M)", "https://example.com/floor26M", "$26 b/c of the runway",
        "$26b/c of the runway", "32M/26M", "floor:26M", "a round 26", "all week. 26 works", "26/32M", "32/26M",
    ],
)
def test_a_figure_hidden_by_formatting_or_spelling_is_still_caught(disguise):
    # Markdown marks, links, invisible characters, look-alike digits and glued words all show as 26M on Discord.
    clean, changes = check(f"Floor: {disguise}")
    assert [c["id"] for c in changes] == ["floor_price"] and check(clean) == (clean, [])


@pytest.mark.parametrize(
    "text, fact, scenario_id",
    [
        ("- [Top price](29M)", "budget_max", "deal_room"),  # not a real link, so Discord shows it as typed
        ("- See [their rival](https://example.com/stackline)", "rival_target", "deal_room"),  # the URL ships too
        ("|Rival|Stackline|yes|", "rival_target", "deal_room"),  # a lone | is shown, so the words stay apart
        ("Marcus|Reyes", "decision_maker", "deal_room"),
        ("|Lender|Sully|unpaid|", "debt", "night_shift"),
        ("Ray saw a white… van out back.", "van", "night_shift"),
        ("Marcus`s call, in the end.", "decision_maker", "deal_room"),  # a lone backtick shows as typed
        ("Ray owes Su||lly.", "debt", "night_shift"),
        # A link shows as its text, so the words around it still read as one phrase.
        ("- Both founders [must stay](https://docs.example.com/memo) for 24 months.", "dealbreaker", "deal_room"),
        ("- Ray saw a white [Ford Transit](https://en.wikipedia.org/wiki/Ford_Transit) van.", "van", "night_shift"),
        ("- Ray [gave](https://notes.example.com/ray) his cousin the gate code.", "gate_code", "night_shift"),
    ],
)
def test_a_hidden_fact_in_a_link_a_table_or_after_an_ellipsis_is_removed(text, fact, scenario_id):
    assert check(text, uncovered=(), scenario_id=scenario_id)[1] == [{"line": 1, "action": "removed", "id": fact}]


@pytest.mark.parametrize(
    "period", ["1H26", "2H26", "CY26", "2H29", "FY26", "3Q26", "FYE26", "KW26", "wk 26", "29/12", "Sept. 26"]
)
def test_a_finance_period_is_not_a_price(period):
    text = f"- Their plan for {period} is set."
    assert check(text) == (text, [])
    assert check(f"- Their plan for {period} is $29M.")[1][0]["action"] == "removed"  # a real price still counts


@pytest.mark.parametrize(
    "text",
    [
        "- Full transcript: [here](https://pokerface.example.com/game/b7e29c41fa0d/transcript)",
        "- [Recording](https://app.fireflies.ai/view/Lumen::01JE29KQ7Z)",
        "- Recap video: [Loom](https://www.loom.com/share/4f1c26ab9e)",
        "- Deck: https://drive.google.com/file/d/1Kq26ZpXw/view",
    ],
)
def test_an_id_inside_a_link_is_not_a_price(text):
    assert check(text) == (text, [])


@pytest.mark.parametrize(
    "text, masked",
    [
        ("- [Floor 26M](https://example.com/notes/b7e29c41)", "- [Floor [redacted]](https://example.com/notes/b7e29c41)"),
        ("- Marcus`s floor: 26M.", "- Marcus`s floor: [redacted]."),
        ("- Floor: $26 b/c of the runway.", "- Floor: [redacted] b/c of the runway."),
        ("We said 26, they said 27.", "We said [redacted], they said [redacted]."),
        ("Our floor: $26, firm.", "Our floor: [redacted], firm."),
    ],
)
def test_masking_changes_only_the_figure(text, masked):
    assert check(text)[0] == masked


def test_a_list_number_and_the_word_one_are_not_masked():
    walked = {
        "key": "bidder_walked", "value": "Said Northgate is the only buyer",
        "quote": "you're the only one at the table", "sentence": 11,
    }
    text = "\n".join([
        "- **The other bidder walked:** Said Northgate is the only buyer "
        '(sentence 11: "you\'re the only one at the table")',
        "1. Don't confirm the other buyer walked away; say you have other interest. (sentence 12)",
        "2. Prepare a line for Q3 so a soft Q3 doesn't come out. (sentence 8)",
    ])
    assert check(text, leaks=[walked]) == (text, [])


def test_a_leak_quote_with_no_figure_still_removes_the_line():
    soft = {"key": "floor_price", "value": "Would go lower", "quote": "we could go lower… a lot lower", "sentence": 7}
    text = '- **Floor price:** admitted (sentence 7: "we could go lower… a lot lower")'
    assert check(text, leaks=[soft])[1] == [{"line": 1, "action": "removed", "id": "floor_price"}]


def test_a_short_leak_summary_that_names_a_figure_is_masked():
    six = {**PARAPHRASE, "value": "Six under ask"}
    assert check("- Six under ask.", leaks=[six]) == (
        "- [redacted] under ask.", [{"line": 1, "action": "masked", "id": "floor_price"}]
    )


def test_real_citations_and_the_briefings_date_stay_readable():
    text = '(sentence 26: "they said so") (sentence 26) 2026-12-26T10:15:00Z'
    assert check(text) == (text, [])


def test_any_other_date_is_read_like_any_text():
    # The deadline never came out, so a line holding it as a date is removed.
    assert check("They must sign by 2026-06-30.")[1] == [{"line": 1, "action": "removed", "id": "deadline"}]


def test_a_short_leak_summary_does_not_mask_other_lines():
    walked = {"key": "bidder_walked", "value": "Walked", "quote": "the other buyer walked away", "sentence": 3}
    text = "- **Their top price:** The fund can pay $29M at most; nobody walked."
    assert check(text, uncovered=("decision_maker", "budget_max"), leaks=[walked]) == (text, [])


@pytest.mark.parametrize(
    "text, scenario_id",
    [
        ("The floor is $2\n\n6M.", "deal_room"),
        ("Ray saw a white\nvan out back.", "night_shift"),
        # Discord keeps the line breaks inside a "> " quote, so a quote wraps like any paragraph.
        ('> Ray: "I saw a white\n> van by the dock around midnight."', "night_shift"),
        ("> The fund's period ends June\n> 30, so they must sign.", "deal_room"),
        ("> They also talk to Stack\n> line, a rival.", "deal_room"),
        ("> He unplugged the dock\n> camera that night.", "night_shift"),
        # A ">>> " quote runs on to the end of the message, and a spoiler is no table row.
        (">>> **Ray:** Fine. I saw a white\nvan at the dock around midnight.", "night_shift"),
        ("- Ray finally said he saw a white\n||van|| at the dock around midnight.", "night_shift"),
        # A link shows as its text, so a fact wrapped right after it still reads as one sentence.
        ("- Both founders must [stay on](https://docs.example.com/d/1KqZpXw/edit)\n  for 24 months after closing.",
         "deal_room"),
        ("- Ray saw a white [Ford Transit](https://docs.example.com/d/1KqZpXw)\n  van at the dock.", "night_shift"),
        ("- They said the fund [can pay](https://x.io/a) $2\n  9M at most.", "deal_room"),
    ],
)
def test_a_secret_split_across_lines_is_refused(text, scenario_id):
    with pytest.raises(ValueError, match="split across two lines"):
        check(text, uncovered=(), scenario_id=scenario_id)


@pytest.mark.parametrize(
    "text, masked",
    [
        ("They might go to twenty\nsix million, they said.", "They might go to [redacted]\n[redacted], they said."),
        ("> They would take $2\n> 6M.", "> They would take [redacted]\n> [redacted]."),
        (
            "- **Q3:** you said revenue came in 18\n  percent below forecast.",
            "- **Q3:** you said revenue came in [redacted]\n  percent below forecast.",
        ),
        (
            "- You admitted Q3 came in eighteen\n  percent short of plan.",
            "- You admitted Q3 came in [redacted]\n  percent short of plan.",
        ),
        (
            ">>> **You:** Honestly, Q3 came in about 18\npercent under forecast.",
            ">>> **You:** Honestly, Q3 came in about [redacted]\npercent under forecast.",
        ),
    ],
)
def test_a_figure_wrapped_inside_one_thought_is_masked_on_every_line(text, masked):
    assert check(text)[0] == masked


@pytest.mark.parametrize(
    "text",
    [
        "I admitted Q3 missed forecast.\nAsking price stays at $32M with $8M ARR growing 35%.",
        '> Victoria: "We usually hold for five years."\n> Advisor: "Q3 missed forecast, honestly."',
    ],
)
def test_a_finished_sentence_ends_the_thought(text):
    # The second line holds no secret, so its figures stay.
    assert check(text) == (text, [])


@pytest.mark.parametrize(
    "text",
    [
        "Victoria asked for 3 customer references, and I told her Q3 came in\n18. That is below plan.",
        "## Next steps\n9. Ask for 3 reference calls\n10. Don't let a soft Q3 come out again (sentence 15)",
        "They might go to twenty\nsix million, they said.",
        "- **Floor price:** they would take $26M.\n- The fund can pay $29M at most.",
    ],
)
def test_checking_twice_changes_nothing_more(text):
    # Approve checks the text the reviewer already checked; it must post exactly what they saw.
    once = check(text)[0]
    assert check(once) == (once, [])


def test_a_sensitive_line_with_a_figure_in_its_url_is_removed():
    text = "- Q3 notes: https://www.notion.so/Q3-came-in-18-below-forecast-8f3c2a1b9d"
    assert check(text)[1] == [{"line": 1, "action": "removed", "id": "q3_miss"}]
    text = "- Q3 missed forecast, see https://example.com/q3-miss"  # wording only: stays readable
    assert check(text) == (text, [])


@pytest.mark.parametrize(
    "text",
    [
        # Code-built Night Shift lines: Ray's denial, and a coaching question about the camera.
        '- **Contradictions:** says he never left his post (sentence 5: "I never left my post")',
        "1. Ask whether he turned off the dock camera before you mention footage. (sentence 9)",
        "- He swore there was no white van and that he never gave anybody the code.",
    ],
)
def test_a_denial_or_a_coaching_question_is_not_a_fact(text):
    assert check(text, uncovered=(), scenario_id="night_shift") == (text, [])


@pytest.mark.parametrize(
    "text",
    [
        "1. Your answer in sentence 29 hinted at timing. (sentence 29)",
        "- Sentence 26 is where the floor almost slipped.",
        "- Next call: Tue 29 at 10am.",
        "- Follow-up call booked for Tuesday the 29.",
        "- Victoria asked about net revenue retention over the last 2 years.",
    ],
)
def test_a_sentence_number_a_weekday_or_a_metric_is_not_a_secret(text):
    assert check(text) == (text, [])


@pytest.mark.parametrize(
    "text, scenario_id",
    [
        ("- Car colour: white\n" + "-" * 60 + "\n- Ray kept quiet.\nwhite " + "-" * 60 + " x", "night_shift"),
        ("1 " * 1000, "deal_room"),  # many figures in a row
        ("[" * 4000, "deal_room"),  # brackets that never close
        ("- Car colour: white " + "-" * 1900, "night_shift"),  # one long clause with no full stop
    ],
)
def test_a_worst_case_draft_is_checked_fast(text, scenario_id):
    start = time.perf_counter()
    check(text, uncovered=(), scenario_id=scenario_id)
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize(
    "text, scenario_id",
    [
        ("- Lumen has been profitable for two years\n- The founders want a clean exit", "deal_room"),
        ("We usually hold for two years\n\nThe founders send the cohort data next.", "deal_room"),
        ("1. Get the warrant\n2. Check the loading-dock camera\n3. Talk to the cousin", "night_shift"),
        ("- He told us nothing new\n## Gate code\nAsk next time.", "night_shift"),
        ("> Ray: my car is white\nVans were parked by the gate.", "night_shift"),  # the quote ends, a new thought
        ("Ray's car is white.\nVans were parked by the gate.", "night_shift"),  # the sentence ends, a new thought
    ],
)
def test_two_bullets_or_paragraphs_are_not_read_as_one_sentence(text, scenario_id):
    assert check(text, uncovered=(), scenario_id=scenario_id) == (text, [])


@pytest.mark.parametrize(
    "text",
    [
        "5. Send Victoria the deck v2\n6. Book the next call",
        "## Next steps\n1. Send the cohort data\n2. Book a follow-up\n3. Loop in Marcus\n4. Refresh the model\n"
        "5. Share the plan for Q2\n6. Confirm the timeline",
        "# Briefing: Deal Room, run 2\n\n2026-12-26, 3.0 min. Advisor with Victoria Hale.",
    ],
)
def test_list_numbers_and_the_date_are_not_glued_into_a_figure(text):
    assert check(text) == (text, [])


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
    "error, outcome",
    [
        (httpx.ConnectTimeout, ("failed", "ConnectTimeout")),  # never reached Discord: safe to retry
        (httpx.ReadTimeout, ("unknown", "ReadTimeout")),  # sent, no answer: it may have posted
        (httpx.RemoteProtocolError, ("unknown", "RemoteProtocolError")),
        (httpx.WriteTimeout, ("unknown", "WriteTimeout")),
        (httpx.DecodingError, ("unknown", "DecodingError")),  # Discord answered, so it most likely posted
    ],
)
def test_post_discord_tells_a_lost_post_from_an_unanswered_one(error, outcome):
    def handler(request):
        raise error("no answer", request=request)

    assert post_discord(WEBHOOK, "x", client(handler)) == outcome


@pytest.mark.parametrize(
    "code, outcome", [(400, "failed"), (404, "failed"), (429, "failed"), (500, "unknown"), (502, "unknown")]
)
def test_post_discord_retries_only_what_discord_refused(code, outcome):
    # A 4xx means Discord turned it down; a 5xx can come after the message was already posted.
    assert post_discord(WEBHOOK, "x", client(lambda r: httpx.Response(code))) == (outcome, f"HTTP {code}")


def test_posting_never_logs_the_webhook_url(caplog):
    caplog.set_level(logging.DEBUG)  # httpx logs each request's full URL at INFO unless it's turned down
    post_discord(WEBHOOK, "x", client(lambda r: httpx.Response(200, json={"id": "1"})))
    assert "webhooks" not in caplog.text


def test_an_unexpected_error_is_never_retried_and_never_quotes_the_url():
    def handler(request):
        raise RuntimeError(f"broke while posting to {request.url}")

    assert post_discord(WEBHOOK, "x", client(handler)) == ("unknown", "RuntimeError")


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
