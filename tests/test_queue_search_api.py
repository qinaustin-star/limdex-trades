"""Queue search metadata must not fetch every queued item's thumbnail."""
import unittest
from unittest import mock

from webui import server as srv


class QueueSearchMetadataTests(unittest.TestCase):
    def test_metadata_lookup_skips_thumbnail_fetch_and_preserves_both_aliases(self):
        client = mock.Mock(bundle_ids=set())
        client.fetch_thumbnails.return_value = {}
        service = mock.Mock()
        service.catalog.return_value = {'items': {'101': {'acr': 'RTA'}}}
        pool = {101: {'name': 'Azure crown', 'acronym': 'AZC', 'value': 100, 'rap': 90}}
        with mock.patch.object(srv, '_build_context', return_value={'client': client, 'cfg': {}}), \
                mock.patch.object(srv.upgrade_finder, 'build_rolimons_pool', return_value=pool), \
                mock.patch.object(srv, '_routility_service', return_value=service), \
                mock.patch.object(srv.ccid_gate, '_load_images_cache', return_value={}), \
                mock.patch.object(srv, '_item_badge_snapshot', return_value={'items': {}}):
            app_client = srv.create_app().test_client()
            response = app_client.post('/api/catalog/lookup', json={'ids': [101], 'include_images': False})
            self.assertEqual(response.status_code, 200)
            row = response.get_json()['rows'][0]
            self.assertEqual(row['name'], 'Azure crown')
            self.assertEqual(row['acronym'], 'AZC')
            self.assertEqual(row['search_aliases'], ['rta'])
            client.fetch_thumbnails.assert_not_called()
            response = app_client.post('/api/catalog/lookup', json={'ids': [101]})
            self.assertEqual(response.status_code, 200)
            client.fetch_thumbnails.assert_called_once()


if __name__ == '__main__':
    unittest.main()
