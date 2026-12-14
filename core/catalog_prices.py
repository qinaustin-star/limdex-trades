"""Read best prices from the public Rolimons catalog without executing JavaScript."""
from html.parser import HTMLParser
import json
import re

import requests

CATALOG_URL = 'https://www.rolimons.com/catalog'
_ASSIGNMENT = re.compile(r'(?:^|[;\r\n])\s*(?:var|let|const)\s+item_details\s*=\s*')


class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.scripts = []
        self._parts = None

    def handle_starttag(self, tag, attrs):
        if tag == 'script':
            self._parts = []

    def handle_data(self, data):
        if self._parts is not None:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self._parts is not None:
            self.scripts.append(''.join(self._parts))
            self._parts = None


def parse_catalog_best_prices(html):
    """Return positive integer prices keyed by numeric asset/bundle ID.

    Catalog rows use field 5 for best price. Other fields and unrelated page
    variables are intentionally outside this reader's contract.
    """
    page = _Scripts()
    page.feed(html)
    page.close()
    for script in page.scripts:
        assignment = _ASSIGNMENT.search(script)
        if assignment is None:
            continue
        try:
            rows, _ = json.JSONDecoder().raw_decode(script, assignment.end())
        except ValueError as error:
            raise ValueError('Catalog item_details is not valid JSON') from error
        if not isinstance(rows, dict):
            raise ValueError('Catalog item_details must be an object')
        prices = {}
        for key, row in rows.items():
            kind, separator, identifier = key.rpartition(':')
            if separator and kind not in ('1', '2', 'asset', 'bundle'):
                continue
            if not separator:
                identifier = key
            if not identifier.isascii() or not identifier.isdecimal() or int(identifier) <= 0:
                continue
            if not isinstance(row, list) or len(row) <= 5:
                continue
            price = row[5]
            if type(price) is int and price > 0:
                prices[int(identifier)] = price
        return prices
    raise ValueError('Catalog page does not contain item_details')


def fetch_catalog_best_prices():
    """Fetch the public page with a separate session and bounded HTTP timeouts."""
    with requests.Session() as session:
        response = session.get(CATALOG_URL, timeout=(5, 20))
        response.raise_for_status()
        return parse_catalog_best_prices(response.text)
