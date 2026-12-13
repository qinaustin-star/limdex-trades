"""Shared card renderer preserves per-tile projected metadata in a rail."""
import io
from pathlib import Path
import unittest
from unittest.mock import patch
from PIL import Image, ImageChops
from core import trade_card as card


class ProjectedCardTest(unittest.TestCase):
    def test_legacy_projected_flag_uses_local_reserved_rail(self):
        item = {'id': 12345, 'name': 'Test', 'value': 100, 'rap': 100, 'is_tag': False, 'is_projected': False}
        trade = {'player_id': 0, 'player_name': '', 'offer_items': [dict(item)], 'request_items': [dict(item)],
                 'offer_value': 100, 'request_value': 100, 'offer_rap': 100, 'request_rap': 100}
        def render():
            return Image.open(io.BytesIO(card.render_trade_card(trade, header=False))).convert('RGB')
        with patch.object(card, '_img_for', side_effect=lambda _: Image.new('RGBA', (40, 40), (100, 100, 100, 255))):
            normal = render()
            self.assertEqual(normal.height, 230)
            for side in ['offer_items', 'request_items']:
                trade[side][0]['is_projected'] = True
                projected = render()
                self.assertEqual(projected.height, 266)
                self.assertIsNotNone(ImageChops.difference(normal, projected).getbbox())
                trade[side][0]['is_projected'] = False

    def test_asset_is_packaged(self):
        root = Path(__file__).resolve().parents[1]
        self.assertTrue((root / 'webui/projected_icon.png').is_file())
        self.assertIn('scripts\\package_app.py', (root / 'build.bat').read_text())
        self.assertIn('webui/projected_icon.png;webui',
                      (root / 'scripts/package_app.py').read_text())

    def test_bundle_thumbnail_uses_bundle_route(self):
        response = unittest.mock.Mock()
        response.json.return_value = {'data': [{'imageUrl': 'test'}]}
        path = str(Path(__file__).resolve().parents[1] / 'webui/projected_icon.png')
        with patch.object(card.requests, 'get', return_value=response) as get, \
             patch('core.imgcache.get', return_value=path):
            self.assertIsNotNone(card._img_for(939596, is_bundle=True))
        self.assertIn('/v1/bundles/thumbnails', get.call_args.args[0])
        self.assertEqual(get.call_args.kwargs['params']['bundleIds'], 939596)
