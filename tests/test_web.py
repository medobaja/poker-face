"""Rules for the browser files, checked by reading them: there is no JS test runner, so these are the guard rails.

The page runs under a strict Content-Security-Policy (see api.SECURITY_HEADERS), puts text in only through
textContent, loads nothing from the internet, and animates only transform and opacity.
"""

import re

import pytest

from pokerface.api import WEB
from pokerface.detect import Spoken
from pokerface.scenario import load_scenario, scenario_ids

FILES = sorted(p for p in WEB.rglob("*") if p.suffix in {".html", ".js", ".css", ".svg"})
SVG_NAMESPACE = "http://www.w3.org/2000/svg"
ANIMATABLE = {"transform", "opacity"}
ANIMATE_OPTIONS = {"offset", "easing", "duration", "delay", "endDelay", "fill", "iterations", "direction", "composite"}


def text(suffix: str) -> list[tuple[str, str]]:
    return [(p.name, p.read_text(encoding="utf-8")) for p in FILES if p.suffix == suffix]


def without_parens(value: str) -> str:
    while (inner := re.sub(r"\([^()]*\)", "", value)) != value:
        value = inner
    return value


def test_the_page_files_exist():
    assert {p.name for p in FILES} >= {"index.html", "app.js", "app.css", "favicon.svg"}


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_nothing_loads_from_the_internet(path):
    body = path.read_text(encoding="utf-8").replace(SVG_NAMESPACE, "")
    assert not re.search(r"https?://", body)


def test_text_goes_in_only_as_text():
    for name, body in text(".js") + text(".html"):
        for banned in ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"]:
            assert banned not in body, f"{name} uses {banned}"


def test_the_html_fits_the_content_security_policy():
    for name, body in text(".html") + text(".svg"):
        assert not re.search(r"\sstyle\s*=", body), f"{name}: inline style attributes are blocked by the CSP"
        assert "<style" not in body, f"{name}: <style> blocks are blocked by the CSP"
        assert not re.search(r"\son[a-z]+\s*=", body), f"{name}: inline event handlers are blocked by the CSP"
    for name, body in text(".html"):
        assert 'type="module"' not in body and "type=module" not in body, f"{name}: classic scripts only"
        for inline in re.findall(r"<script\b[^>]*>(.*?)</script>", body, re.S):
            assert not inline.strip(), f"{name}: inline scripts are blocked by the CSP"
        assert all("src=" in tag for tag in re.findall(r"<script\b[^>]*>", body)), name


def test_motion_respects_reduced_motion_and_moves_only_transform_and_opacity():
    for name, body in text(".css"):
        assert "prefers-reduced-motion" in body, name
        for value in re.findall(r"transition(?:-property)?\s*:\s*([^;}]+)", body):
            for part in without_parens(value).split(","):
                prop = (part.split() or [""])[0]
                assert prop in ANIMATABLE or prop == "none", f"{name}: transition on {prop!r}"
        for block in re.findall(r"@keyframes\s+[\w-]+\s*\{((?:[^{}]*\{[^{}]*\})*)\s*\}", body):
            for prop in re.findall(r"([a-z-]+)\s*:", block):
                assert prop in ANIMATABLE | {"animation-timing-function"}, f"{name}: keyframes animate {prop!r}"
    for name, body in text(".js"):
        for call in re.findall(r"\.animate\(([^;]*)", body):
            for key in re.findall(r"([A-Za-z]+)\s*:", call):
                assert key in ANIMATABLE | ANIMATE_OPTIONS, f"{name}: .animate() moves {key!r}"


@pytest.mark.parametrize("scenario_id", scenario_ids())
def test_no_hidden_value_is_written_into_the_page(scenario_id):
    scenario = load_scenario(scenario_id)
    for path in FILES:
        spoken = Spoken.of(path.read_text(encoding="utf-8"))
        assert [f.id for f in scenario.facts if f.said_in(spoken)] == [], path.name
