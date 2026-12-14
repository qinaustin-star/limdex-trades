"""Public catalog transport and malformed-data regression checks; no network."""
import json
import unittest
from unittest import mock

import requests

from core import catalog_prices
from finders import drop_detection as dd


def page(rows, declaration='var'):
    return '<html><script>' + declaration + ' item_details = ' + json.dumps(rows) + ';</script></html>'


def row(price):
    return ['Example; quoted "name"', 1, None, 0, 0, price]


class CatalogPriceTests(unittest.TestCase):
    def test_asset_bundle_and_plain_ids_keep_best_price_field(self):
        html = page({'1:123': row(450), '2:456': row(700), '789': row(900)})
        self.assertEqual(catalog_prices.parse_catalog_best_prices(html), {123: 450, 456: 700, 789: 900})

    def test_unrelated_variables_and_html_comments_do_not_supply_prices(self):
        html = '<!--<script>var item_details = {"12":[0,0,0,0,0,1]};</script>-->'
        html += '<script>var other_data = {"item_details":"ignore"};\nconst item_details = ' + json.dumps({'asset:12': row(800)}) + ';</script>'
        self.assertEqual(catalog_prices.parse_catalog_best_prices(html), {12: 800})

    def test_supports_each_javascript_declaration_without_evaluating_it(self):
        for declaration in ('var', 'let', 'const'):
            with self.subTest(declaration=declaration):
                self.assertEqual(catalog_prices.parse_catalog_best_prices(page({'123': row(20)}, declaration)), {123: 20})
        with self.assertRaisesRegex(ValueError, 'not valid JSON'):
            catalog_prices.parse_catalog_best_prices('<script>var item_details = fetch("/not-executed");</script>')

    def test_bad_rows_are_skipped_without_discarding_valid_prices(self):
        data = {'1:123': row(500), '2:456': row(700), '-1': row(50), 'bad': row(50),
                '3:900': row(50), '1:0': row(50), '1:12': [], '1:13': None,
                '1:14': 'wrong', '1:15': row(True), '1:16': row(-1), '1:17': row(0),
                '1:18': row('500'), '1:19': row(1.5), '1:20': row(None)}
        self.assertEqual(catalog_prices.parse_catalog_best_prices(page(data)), {123: 500, 456: 700})

    def test_missing_or_changed_catalog_schema_raises(self):
        for html in ('<html>Temporarily unavailable</html>', '<script>var item_details = [];</script>',
                     '<script>var item_details = {broken};</script>'):
            with self.subTest(html=html), self.assertRaises(ValueError):
                catalog_prices.parse_catalog_best_prices(html)

    def test_explicit_empty_catalog_remains_an_empty_map(self):
        self.assertEqual(catalog_prices.parse_catalog_best_prices(page({})), {})

    def test_transport_uses_public_url_timeout_and_own_closed_session(self):
        session = mock.MagicMock()
        session.__enter__.return_value = session
        session.get.return_value.text = page({'1:123': row(400)})
        with mock.patch.object(catalog_prices.requests, 'Session', return_value=session):
            self.assertEqual(catalog_prices.fetch_catalog_best_prices(), {123: 400})
        session.get.assert_called_once_with(catalog_prices.CATALOG_URL, timeout=(5, 20))
        session.get.return_value.raise_for_status.assert_called_once_with()
        session.__exit__.assert_called_once()

    def test_http_failures_are_not_parsed_as_a_catalog(self):
        for error in (requests.HTTPError('429'), requests.Timeout('timeout')):
            with self.subTest(error=type(error).__name__):
                session = mock.MagicMock()
                session.__enter__.return_value = session
                if isinstance(error, requests.Timeout):
                    session.get.side_effect = error
                else:
                    session.get.return_value.raise_for_status.side_effect = error
                with mock.patch.object(catalog_prices.requests, 'Session', return_value=session), \
                     mock.patch.object(catalog_prices, 'parse_catalog_best_prices') as parse:
                    with self.assertRaises(type(error)):
                        catalog_prices.fetch_catalog_best_prices()
                parse.assert_not_called()

    def test_failed_response_retries_and_success_is_cached(self):
        session = mock.MagicMock()
        session.__enter__.return_value = session
        session.get.return_value.text = page({'1:123': row(400)})
        session.get.return_value.raise_for_status.side_effect = [requests.HTTPError('503'), None]
        with mock.patch.object(dd, '_best_prices_cache', None), mock.patch.object(dd, '_best_prices_ts', 0), \
             mock.patch.object(catalog_prices.requests, 'Session', return_value=session):
            self.assertIsNone(dd.fetch_best_prices())
            self.assertIsNone(dd._best_prices_cache)
            result = dd.fetch_best_prices()
            self.assertEqual(result, {123: 400})
            self.assertIs(dd.fetch_best_prices(), result)
        self.assertEqual(session.get.call_count, 2)

    def test_changed_page_is_reported_as_failed_instead_of_applied(self):
        session = mock.MagicMock()
        session.__enter__.return_value = session
        session.get.return_value.text = '<html>No catalog data</html>'
        items = {123: {'name': 'Example', 'value': 1000, 'rap': 100, 'is_valued': True}}
        cfg = {'enabled': True, 'price_ranges': {'0-2000': 10}, 'max_value_threshold': 2000}
        status = {}
        with mock.patch.object(dd, '_best_prices_cache', None), \
             mock.patch.object(catalog_prices.requests, 'Session', return_value=session):
            self.assertIs(dd.apply_drop_detection(items, cfg, set(), status, value_tiers=[500, 1000]), items)
            self.assertIsNone(dd._best_prices_cache)
        self.assertEqual(status['state'], 'failed')
