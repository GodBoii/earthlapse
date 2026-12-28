"""The website's own search (site/search/worker.js) in Chromium, with a satellite service of ours that can be made to fail."""

import io
import json
import re
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from test_web_browser import SEARCH, chromium, expect, tab  # noqa: F401 (two are fixtures)

pytestmark = pytest.mark.browser
YEARS = [2022, 2023, 2024, 2025]
LINK = "#at=52.38,13.73&size=1&months=7-9&from=2022&to=2025&place=Somewhere"


class Service:
    """Microsoft's Planetary Computer, as far as the search uses it: three cloudless passes a year, each year in one grey."""

    def __init__(self):
        self.asked = Counter()  # how often it was asked for (kind, year)
        self.broken = set()  # which of those it fails at
        self.days = (5, 15, 25)  # of August, when it has pictures

    def answer(self, route):
        request, url = route.request, urlsplit(route.request.url)
        headers = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*"}
        if request.method == "OPTIONS":
            return route.fulfill(status=204, headers=headers)
        if url.path.endswith("/search"):
            kind, year = "list", int(request.post_data_json["datetime"][:4])
        else:
            query = parse_qs(url.query)
            kind, year = "clouds" if query["assets"] == ["SCL"] else "picture", int(query["item"][0][11:15])
        self.asked[kind, year] += 1
        if (kind, year) in self.broken:
            return route.fulfill(status=503, headers=headers)
        if kind == "list":
            return route.fulfill(json={"features": [self.scene(year, day) for day in self.days]}, headers=headers)
        size = tuple(map(int, re.search(r"/(\d+)x(\d+)\.", url.path).groups()))
        picture, ground = io.BytesIO(), 4 * 255 // 12  # the cloud map's class for plants, on the scale that is asked for
        shade = ground if kind == "clouds" else 60 + 20 * (year - 2020)
        Image.new("RGB", size, (shade,) * 3).save(picture, "PNG" if kind == "clouds" else "WEBP", lossless=True)
        route.fulfill(content_type="image/png" if kind == "clouds" else "image/webp", body=picture.getvalue(), headers=headers)

    @staticmethod
    def scene(year, day):
        moment = f"{year}08{day:02}"
        return {
            "id": f"S2A_MSIL2A_{moment}T100000_R022_T33UVU_{moment}T150000",
            "geometry": {"type": "Polygon", "coordinates": [[[13, 52], [14, 52], [14, 53], [13, 53], [13, 52]]]},
            "properties": {"datetime": f"{year}-08-{day:02}T10:00:00Z", "eo:cloud_cover": 1, "s2:mgrs_tile": "33UVU", "s2:processing_baseline": "05.00"},
        }


@pytest.fixture
def website(tab, page):  # noqa: F811
    """The website's page with one ready place, its search, and the service behind that."""
    browser_tab, origin = tab
    ready = {**page.make()["place"], "file": None, "title": "Ready Place"}
    service = Service()
    browser_tab.route("**/places.json", lambda route: route.fulfill(json={"places": [ready], "search": "worker.js"}))
    browser_tab.context.route("**/worker.js", lambda route: route.fulfill(path=SEARCH / "worker.js", content_type="text/javascript"))
    browser_tab.context.route("https://planetarycomputer.microsoft.com/**", service.answer)
    browser_tab.context.route("https://gibs.earthdata.nasa.gov/**", lambda route: route.abort())  # only for the globe
    browser_tab.add_init_script("""addEventListener("DOMContentLoaded", () => {
      window.stages = [];
      new MutationObserver(() => stages.push(document.querySelector("#stage").textContent)).observe(document.querySelector("#stage"), { childList: true, characterData: true, subtree: true });
    })""")
    return browser_tab, origin, service


def test_a_search_shows_every_year(website):
    browser_tab, origin, service = website
    browser_tab.goto(f"{origin}/{LINK}")
    expect(browser_tab.get_by_role("heading", name="Somewhere", exact=True)).to_be_visible(timeout=15000)
    assert browser_tab.locator("#ticks span").all_inner_texts() == [str(year) for year in YEARS]
    expect(browser_tab.locator("#left-out")).to_be_hidden()


@pytest.mark.parametrize("kind", ["list", "clouds", "picture"])
def test_a_year_that_fails_doesnt_stop_the_others_and_isnt_ready(website, kind):
    browser_tab, origin, service = website
    service.broken = {(kind, 2023)}
    browser_tab.goto(f"{origin}/{LINK}")
    expect(browser_tab.get_by_role("heading", name="Somewhere", exact=True)).to_be_visible(timeout=20000)
    assert browser_tab.locator("#ticks span").all_inner_texts() == ["2022", "2024", "2025"]
    expect(browser_tab.locator("#left-out")).to_contain_text("2023 is missing: its pictures didn't arrive.")
    expect(browser_tab.locator("#working")).to_be_hidden()  # nothing is being made any more
    ready = [int(n) for stage in browser_tab.evaluate("stages") for n in re.findall(r"(\d+) of 4 years ready", stage)]
    assert ready and max(ready) == 3


def test_a_link_that_fails_shows_no_other_place(website):
    browser_tab, origin, service = website
    service.broken = {(kind, year) for kind in ("list", "clouds", "picture") for year in YEARS}
    browser_tab.goto(f"{origin}/{LINK}")
    expect(browser_tab.locator("#problem")).to_contain_text("Couldn't reach the satellite pictures", timeout=20000)
    expect(browser_tab.get_by_role("heading", name="Ready Place", exact=True)).to_be_hidden()
    assert browser_tab.url == f"{origin}/{LINK}"


def test_only_the_missing_year_is_asked_for_again(website):
    browser_tab, origin, service = website
    service.broken = {("clouds", 2023)}
    browser_tab.goto(f"{origin}/{LINK}")
    get_rest = browser_tab.get_by_role("button", name="Get the missing pictures")
    expect(get_rest).to_be_visible(timeout=20000)
    year = browser_tab.get_by_role("slider", name="Year", exact=True)
    year.press("End")

    get_rest.click()  # the service still fails
    expect(browser_tab.locator("#get-rest")).to_contain_text("Getting them")
    expect(browser_tab.locator("#working")).to_be_hidden()  # the years that are there can be looked at meanwhile
    expect(browser_tab.get_by_role("button", name="They didn't come. Try again")).to_be_visible(timeout=20000)
    assert browser_tab.locator("#ticks span").all_inner_texts() == ["2022", "2024", "2025"]

    service.broken.clear()
    service.asked.clear()
    browser_tab.get_by_role("button", name="They didn't come. Try again").press("Enter")
    expect(browser_tab.locator("#ticks span")).to_have_count(4, timeout=20000)
    assert {asked_year for _, asked_year in service.asked} == {2023}
    assert ("list", 2023) not in service.asked  # that part had come
    expect(year).to_have_attribute("aria-valuetext", "2025")  # still the year that was on screen
    expect(browser_tab.locator("#get-rest")).to_be_hidden()
    expect(browser_tab.locator("#left-out")).to_be_hidden()
    expect(browser_tab.locator("#title")).to_be_focused()  # the keyboard's place, now that the button is gone

    service.asked.clear()
    browser_tab.wait_for_function("async () => (await (await caches.open('timelapses-1')).keys()).length === 1")
    browser_tab.reload()  # whole now, so this browser has kept it
    expect(browser_tab.locator("#ticks span")).to_have_count(4)
    assert not service.asked


def test_a_year_without_some_of_its_pictures_says_so_and_can_get_them(website):
    browser_tab, origin, service = website
    whole, left = service.answer, [3]  # one picture of 2024, three tries

    def one_fails(route):
        item = parse_qs(urlsplit(route.request.url).query).get("item", [""])[0]
        if left[0] and "20240815" in item and "visual" in route.request.url and "/200x200." in route.request.url:
            left[0] -= 1
            return route.fulfill(status=503, headers={"Access-Control-Allow-Origin": "*"})
        whole(route)

    browser_tab.context.route("https://planetarycomputer.microsoft.com/**", one_fails)
    browser_tab.goto(f"{origin}/{LINK.replace('size=1', 'size=2')}")
    note = browser_tab.locator("#left-out")
    expect(note).to_have_text("Not all pictures of 2024 arrived, so that year may look worse than it should.", timeout=20000)
    assert browser_tab.locator("#ticks span").all_inner_texts() == [str(year) for year in YEARS]
    browser_tab.get_by_role("button", name="Get the missing pictures").click()
    expect(note).to_be_hidden(timeout=20000)


def test_a_service_that_says_nothing_is_waited_for_once(website):
    browser_tab, origin, service = website
    impatient = (SEARCH / "worker.js").read_text(encoding="utf-8").replace("PATIENCE = 45000", "PATIENCE = 1500")
    browser_tab.context.route("**/worker.js", lambda route: route.fulfill(body=impatient, content_type="text/javascript"))
    asked = []

    def silent(route):
        if route.request.method == "POST" and route.request.post_data_json["datetime"].startswith("2023"):
            return asked.append(route)  # and no answer
        service.answer(route)

    browser_tab.context.route("https://planetarycomputer.microsoft.com/**", silent)
    browser_tab.goto(f"{origin}/{LINK}")
    expect(browser_tab.locator("#left-out")).to_contain_text("2023 is missing: its pictures didn't arrive.", timeout=15000)
    assert len(asked) == 1


def test_another_place_ends_the_wait_for_missing_pictures(website):
    browser_tab, origin, service = website
    service.broken = {("picture", 2023)}
    browser_tab.goto(f"{origin}/{LINK}")
    expect(browser_tab.locator("#get-rest")).to_be_visible(timeout=20000)
    browser_tab.locator("#cards").get_by_text("Ready Place").click()
    expect(browser_tab.get_by_role("heading", name="Ready Place", exact=True)).to_be_visible()
    expect(browser_tab.locator("#get-rest")).to_be_hidden()


@pytest.mark.parametrize("sand", [False, True])
def test_pictures_that_show_how_bright_the_ground_is_can_come_later(website, sand):
    browser_tab, origin, service = website
    failing, bands = [True], []

    def answer(route):
        if route.request.method != "GET":
            return service.answer(route)
        query = parse_qs(urlsplit(route.request.url).query)
        if "/100x100." in route.request.url and query["assets"] == ["visual"]:  # the small ones that are looked at first
            if failing[0]:
                return route.fulfill(status=503, headers={"Access-Control-Allow-Origin": "*"})
            if sand:
                yellow = io.BytesIO()
                Image.new("RGB", (100, 100), (255, 255, 150)).save(yellow, "WEBP", lossless=True)
                return route.fulfill(content_type="image/webp", body=yellow.getvalue(), headers={"Access-Control-Allow-Origin": "*"})
        if query["assets"] == ["B04", "B03", "B02"]:
            bands.append(int(query["item"][0][11:15]))
        service.answer(route)

    browser_tab.context.route("https://planetarycomputer.microsoft.com/**", answer)
    browser_tab.goto(f"{origin}/{LINK.replace('size=1', 'size=2')}")
    note = browser_tab.locator("#left-out")
    expect(note).to_have_text("The pictures that show how bright the ground is didn't arrive, so sand may look yellow and washed out.", timeout=20000)
    assert not bands
    failing[0] = False
    service.asked.clear()
    browser_tab.get_by_role("button", name="Get the missing pictures").click()
    expect(note).to_be_hidden(timeout=20000)
    assert browser_tab.locator("#ticks span").all_inner_texts() == [str(year) for year in YEARS]
    if sand:
        assert set(bands) == set(YEARS)  # all of them again, with room for brighter ground
    else:
        assert sum(service.asked.values()) == 3 and not bands  # nothing but the small ones


def test_a_new_search_takes_the_button_for_the_last_one_away(website):
    browser_tab, origin, service = website
    errors = []
    browser_tab.on("pageerror", lambda error: errors.append(str(error)))
    service.broken = {("picture", 2023)}
    browser_tab.goto(f"{origin}/{LINK}")
    expect(browser_tab.locator("#get-rest")).to_be_visible(timeout=20000)
    service.broken.clear()
    browser_tab.evaluate("link => { location.hash = link }", LINK.replace("52.38,13.73", "52.50,13.40").replace("Somewhere", "Elsewhere"))
    expect(browser_tab.locator("#get-rest")).to_be_hidden(timeout=1000)
    expect(browser_tab.get_by_role("heading", name="Elsewhere", exact=True)).to_be_visible(timeout=20000)
    expect(browser_tab.locator("#get-rest")).to_be_hidden()
    assert not errors


def test_a_retry_leaves_a_paused_year_alone(website):
    browser_tab, origin, service = website
    browser_tab.emulate_media(reduced_motion="no-preference")  # so that a new timelapse plays by itself
    service.broken = {("picture", 2023)}
    browser_tab.goto(f"{origin}/{LINK}")
    expect(browser_tab.get_by_role("button", name="Pause")).to_be_visible(timeout=20000)
    browser_tab.get_by_role("button", name="Pause").click()
    year = browser_tab.get_by_role("slider", name="Year", exact=True)
    year.press("End")
    service.broken.clear()
    browser_tab.locator("#get-rest").click()
    expect(browser_tab.locator("#ticks span")).to_have_count(4, timeout=20000)
    browser_tab.wait_for_timeout(2500)  # longer than a year is shown while it plays
    expect(year).to_have_attribute("aria-valuetext", "2025")
    expect(browser_tab.locator("#play")).to_have_attribute("aria-label", "Play")


@pytest.mark.parametrize("kind", ["clouds", "picture"])
def test_a_year_that_says_nothing_doesnt_hold_the_others_up_for_long(website, kind):
    browser_tab, origin, service = website
    impatient = (SEARCH / "worker.js").read_text(encoding="utf-8").replace("PATIENCE = 45000", "PATIENCE = 1500")
    browser_tab.context.route("**/worker.js", lambda route: route.fulfill(body=impatient, content_type="text/javascript"))
    service.days = range(1, 31)  # as many as a real summer has, so there are always more to ask for
    asked = []

    def silent(route):
        query = parse_qs(urlsplit(route.request.url).query)
        if route.request.method == "GET" and query["item"][0][11:15] == "2023" and (query["assets"] == ["SCL"]) == (kind == "clouds"):
            return asked.append(route)  # and no answer
        service.answer(route)

    browser_tab.context.route("https://planetarycomputer.microsoft.com/**", silent)
    browser_tab.goto(f"{origin}/{LINK}")
    expect(browser_tab.locator("#ticks span")).to_have_count(3, timeout=5000)
    expect(browser_tab.locator("#left-out")).to_contain_text("2023 is missing: its pictures didn't arrive.")
    assert 0 < len(asked) <= 6


def test_a_retry_that_ends_while_the_visitor_is_up_close(website):
    browser_tab, origin, service = website
    errors = []
    browser_tab.on("pageerror", lambda error: errors.append(str(error)))
    photos = """const years = [2010, 2012, 2014, 2016, 2018, 2020, 2022, 2024].map((year) => ({ year, taken: `${year}-05-01`,
      picture: "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' width='8' height='8'/>" }));
    onmessage = ({ data }) => postMessage(data.center ? { part: 0.4 } : { close: { kind: "photos", at: data.at, story: "Photos taken from a plane.",
      box: [0.3, 0.3, 0.4, 0.4], size_km: [0.4, 0.4], pixel_m: 0.2, shape: [8, 8], months: "", years, credit: "Nobody", lost: false } });"""
    browser_tab.context.route("**/photos.js", lambda route: route.fulfill(body=photos, content_type="text/javascript"))
    held = []

    def answer(route):  # the retry is only answered once the visitor is up close
        held.append(route) if hold[0] and route.request.method == "GET" else service.answer(route)

    hold = [False]
    browser_tab.context.route("https://planetarycomputer.microsoft.com/**", answer)
    service.broken = {("picture", 2023)}
    browser_tab.goto(f"{origin}/{LINK}")
    expect(browser_tab.locator("#get-rest")).to_be_visible(timeout=20000)
    service.broken.clear()
    hold[0] = True
    browser_tab.locator("#get-rest").click()
    browser_tab.locator("#closer").click()
    ticks, year = browser_tab.locator("#ticks span"), browser_tab.get_by_role("slider", name="Year", exact=True)
    expect(ticks).to_have_count(8)
    year.press("End")

    hold[0] = False
    for route in held:
        service.answer(route)
    expect(browser_tab.locator("#get-rest")).to_be_hidden(timeout=20000)
    expect(browser_tab.locator("#left-out")).to_be_hidden()
    expect(ticks).to_have_count(8)  # still up close, at the same photo
    expect(year).to_have_attribute("aria-valuetext", "2024")
    browser_tab.locator("#closer").click()  # back out, where 2023 has arrived
    assert ticks.all_inner_texts() == [str(year) for year in YEARS]
    expect(year).to_have_attribute("aria-valuetext", "2024")
    expect(browser_tab.locator("#closer")).to_be_visible()  # and the photos are still there
    assert not errors
