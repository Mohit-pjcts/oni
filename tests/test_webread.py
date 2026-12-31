"""Reading the web: only the public internet, whole pages, and a word that is not there is said to be not there."""

import asyncio

import pytest

from oni import webread
from oni.webread import Page, WebError, describe, from_html, is_public, load, passages


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.8", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "::1", "fe80::1%en0", "fd00::1",
                                     "::ffff:127.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::", "224.0.0.1"])
def test_an_address_on_this_mac_or_its_network_is_not_public(address):
    assert not is_public(address)


def test_a_public_address_is():
    assert is_public("1.1.1.1") and is_public("2606:4700:4700::1111")


@pytest.mark.parametrize("url", ["http://127.0.0.1:8765/health", "http://localhost:3000/", "http://[::1]/", "http://2130706433/", "file:///etc/passwd", "nonsense"])
async def test_private_addresses_and_files_are_refused(url):
    with pytest.raises(WebError):
        await load(url)


async def test_the_browsers_way_out_leads_to_no_server_on_this_mac():
    hits = []

    async def own(reader, writer):
        hits.append(1)
        writer.close()

    async with await asyncio.start_server(own, "127.0.0.1", 0) as mine, await asyncio.start_server(webread._door, "127.0.0.1", 0) as door:
        port = mine.sockets[0].getsockname()[1]
        for ask in (f"CONNECT 127.0.0.1:{port} HTTP/1.1", f"GET http://localhost:{port}/ HTTP/1.1", "nonsense"):
            reader, writer = await asyncio.open_connection("127.0.0.1", door.sockets[0].getsockname()[1])
            writer.write(f"{ask}\r\nHost: x\r\n\r\n".encode())
            assert (await reader.read()).startswith(b"HTTP/1.1 403")
            writer.close()
    assert not hits


HTML = """<html><head><title>Kite shop</title><meta property="article:modified_time" content="2026-12-01"><style>p{}</style>
<script type="application/ld+json">{"@type": "Product", "price": "42"}</script></head><body><h2>Prices</h2><script>var a = "hidden"</script>
<svg><title>an icon</title></svg><table><tr><td>Big kite</td><td>$42</td></tr></table><p>See <a href="/care">how to care</a>.</p><img src="label.png" alt="Label"></body></html>"""


def test_a_page_becomes_text_with_its_dates_links_and_own_data():
    page = from_html("https://kites.test/a/", HTML)
    assert page.title == "Kite shop" and page.dates == {"updated": "2026-12-01"} and "hidden" not in page.text and "p{}" not in page.text
    assert "## Prices" in page.text and "Big kite | $42" in page.text and '"price": "42"' in page.text
    assert ("how to care", "https://kites.test/care") in page.links and ("picture: Label", "https://kites.test/a/label.png") in page.links


def test_a_page_of_links_shows_them_even_when_a_word_was_searched():
    page = Page("https://x.test", text="Fees", links=[("Table of fees, November", "https://x.test/11.pdf"), ("Home", "https://x.test/")])
    assert "https://x.test/11.pdf" in describe(page, ["motorcycle"], 1, False)
    page.text = "word " * 2000
    assert "https://x.test/11.pdf" in (said := describe(page, ["fees"], 1, False)) and "Home" not in said


def test_find_searches_all_of_a_long_page_and_says_what_is_missing():
    page = Page("https://x.test", text="a" * 50_000 + " the Fee is 250 " + "b" * 50_000)
    found = describe(page, ["fee", "refund"], 1, False)
    assert "the Fee is 250" in found and "Not anywhere in this text: refund" in found and len(found) < 2000
    assert "part 2 of 6" in describe(page, [], 2, False) and "has 6 parts" in describe(page, [], 9, False)
    assert passages("one two", ["two"]) == "one two"


async def test_a_site_that_refuses_is_reported_and_not_pressed(monkeypatch):
    asked = []

    async def get(url):
        asked.append(url)
        return webread._Got(url, 403, "text/html", b"<html><title>Just a moment...</title></html>")

    async def render(url):
        raise AssertionError("no second try in another disguise")

    monkeypatch.setattr(webread, "_get", get)
    monkeypatch.setattr(webread, "_render", render)
    with pytest.raises(WebError, match="Needs a browser"):
        await load("https://refuses.test/")
    assert len(asked) == 1


async def test_news_is_dated_newest_first_and_without_doubles(monkeypatch):
    from datetime import UTC, datetime, timedelta
    from email.utils import format_datetime

    def item(title, hours, link):
        return f"<item><title>{title}</title><link>{link}</link><pubDate>{format_datetime(datetime.now(UTC) - timedelta(hours=hours))}</pubDate></item>"

    async def get(url):
        bing = "bing.com" in url
        items = item("Old", 999, "https://o.test") + item("Kites fly", 5, "http://www.bing.com/news/apiclick.aspx?url=https%3a%2f%2fk.test%2f1" if bing else "https://g.test") + (
            "" if bing else item("Storm warning - Paper", 1, "https://g.test/2"))
        return webread._Got(url, 200, "text/xml", f"<rss><channel>{items}</channel></rss>".encode())

    monkeypatch.setattr(webread, "_get", get)
    said = await webread.news("kites", 7)
    assert said.index("Storm warning") < said.index("Kites fly") and said.count("Kites fly") == 1 and "https://k.test/1" in said and "Old" not in said
