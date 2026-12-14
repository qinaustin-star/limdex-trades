"""Offline recipient previews and progressive publication during live preparation."""
from copy import deepcopy
import json
from pathlib import Path
import threading
import time
from unittest import mock

from core import recipient_metrics as metrics, state, top_value_exclusions as exclusions
from executor.trade_bot import TradeBotService
from tests.test_trade_bot import CFG, OWNERS, FakeClient, _StableTmpTestCase
from webui import server


def owner(uid, days=5):
    return dict(OWNERS[0], user_id=uid, username='User'+str(uid), uaid=str(uid), days_owned=days)


def group(name, **required):
    return {'name': name, 'offer': {'50': 1}, 'require': required}


class BackgroundMatchingTests(_StableTmpTestCase):
    def setUp(self):
        super().setUp()
        self.bot = TradeBotService(FakeClient(), deepcopy(CFG), log_fn=lambda _: None)
        self.ctx = {'bot': self.bot, 'cfg': self.bot.cfg, 'client': self.bot.client}
        self.filters = self.bot.cfg['filters']
        self.http = server.create_app().test_client()
        self.now = int(time.time())
        self.profile_file = Path(self._tmp, metrics.CACHE_NAME)
        self.enterContext(mock.patch.object(server, '_ctx', self.ctx))
        self.enterContext(mock.patch.object(self.bot, '_avatar_prefetch'))
        self.addCleanup(self.shutdown)

    def shutdown(self):
        self.bot.stop()
        if self.bot._thread:
            self.bot._thread.join(3)

    def seed(self, item, owners, age=0, kind='asset'):
        path = Path(self._tmp, 'item caches', 'owners_cache_%s.json' % item)
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({'owners': owners, 'timestamp': self.now-age, 'item_kind': kind}))

    def test_enter_send_reads_only_local_data_and_does_not_replace_saved_groups(self):
        self.seed(60, [owner(1), owner(2), owner(3), owner(4)])
        self.filters.update(min_trade_ads=2, include_unknown_recipients=True)
        self.profile_file.write_text(json.dumps({'1': [self.now, 1000, 3], '2': [self.now, 100, 1],
                                                 '3': [self.now-metrics.CACHE_SECONDS, 500, 10]}))
        entry = {'path': 'custom', 'group_name': 'New', 'payload': group('New', **{'60': 1})}
        snapshot = {'queue': [entry], 'revision': 5}
        state.save_trade_groups([group('Previous', **{'70': 1})])
        with mock.patch.object(state, 'queue_snapshot', return_value=snapshot), \
             mock.patch.object(server, '_build_context') as build, \
             mock.patch.object(metrics.RecipientProfiles, '_fetch') as fetch, \
             mock.patch.object(self.bot, '_get_item_owners_api') as fresh, \
             mock.patch.object(exclusions.TopValueExclusions, 'load') as refresh:
            response = self.http.post('/api/users/cached', json={'revision': 5})
            self.assertEqual(response.status_code, 200)
            data = response.get_json()
            self.assertTrue(data['cached'] and data['partial'])
            self.assertEqual([row['user_id'] for row in data['preview']], [1])
            self.assertEqual(data['trades_by_name']['New']['required'][0]['id'], '60')
            self.assertEqual(self.http.post('/api/users/cached', json={'revision': 4}).status_code, 409)
            build.assert_not_called()
            fetch.assert_not_called()
            fresh.assert_not_called()
            refresh.assert_not_called()
        self.assertEqual(state.load_trade_groups()[0]['name'], 'Previous')
        self.assertEqual(self.bot.preview_snapshot(), (None, False))
        self.assertFalse(self.bot.status()['running'])
        self.assertIsNone(self.bot._profiles)
        self.assertFalse(Path(self._tmp, 'users.txt').exists())

    def test_warm_owners_reused_but_filters_and_current_profile_decisions_checked_again(self):
        self.seed(60, [owner(1), owner(2, 10)])
        self.seed(61, [owner(2, 6), owner(2, 12)])
        first = group('A', **{'60': 1})
        second = group('B', **{'60': 1, '61': 2})
        self.assertEqual(len(self.bot.cached_preview([first], self.filters)), 2)
        warmed = self.bot._warm_owners[60]
        matches = self.bot.cached_preview([first, second], self.filters)
        self.assertIs(self.bot._warm_owners[60], warmed)
        self.assertEqual(next(m for m in matches if m['user_id'] == 2)['trade_types'], ['A', 'B'])
        self.filters.update(owned_since_min_days=7)
        self.assertEqual([m['user_id'] for m in self.bot.cached_preview([first], self.filters)], [2])
        self.filters.update(min_trade_ads=1)
        self.profile_file.write_text(json.dumps({'2': [self.now, 1000, 5]}))
        self.assertTrue(self.bot.cached_preview([first], self.filters))
        self.profile_file.write_text(json.dumps({'2': [self.now, 1000, 0]}))
        self.assertTrue(self.bot._load_recipient_exclusions())
        with mock.patch.object(metrics.RecipientProfiles, '_fetch', return_value=(100, 10)) as fetch:
            result = self.bot.find_candidates([{'type': 'A', 'required_items': {60: 1}}])
        self.assertFalse(result['A']['candidates'])
        fetch.assert_not_called()

    def test_stale_owners_exclusions_and_wrong_bundle_kind_are_misses(self):
        self.seed(60, [owner(500)], age=3600)
        self.seed(61, [owner(500)])
        self.bot.client.bundle_ids = {'61'}
        groups = [group('A', **{'60': 1}), group('B', **{'61': 1})]
        self.assertEqual(self.bot.cached_preview(groups, self.filters), [])
        self.seed(61, [owner(500), owner(1)], kind='bundle')
        self.filters.update(exclude_top_value_count=100)
        self.assertEqual(self.bot.cached_preview(groups, self.filters), [])
        path = Path(self._tmp, exclusions.CACHE_FILE)
        data = dict(schema_version=1, source='routility_players_value', sort='value',
                    count=100, ranked_user_ids=list(map(str, range(1, 101))))
        for stamp, expected in ((self.now-exclusions.TTL_SECONDS, []), (self.now, [500])):
            path.write_text(json.dumps(dict(data, fetched_at=stamp)))
            matches = self.bot.cached_preview(groups, self.filters)
            self.assertEqual([m['user_id'] for m in matches], expected)

    def test_queue_edit_invalidates_completed_results_and_revision(self):
        self.bot.last_user_priority = [{'user_id': 51}]
        before = self.bot.status()['preview_revision']
        with mock.patch.object(state, 'save_queue'), \
             mock.patch.object(server.workspace, 'save'), \
             mock.patch.object(server.core_config, 'ensure_ready', return_value=self.bot.cfg):
            response = self.http.post('/api/queue', json={'queue': []})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.bot.status()['users_preview_ready'])
        self.assertGreater(self.bot.status()['preview_revision'], before)

    def test_cache_result_discarded_if_revision_changes_mid_request(self):
        snapshots = [{'queue': [], 'revision': revision} for revision in (5, 6)]
        with mock.patch.object(state, 'queue_snapshot', side_effect=snapshots):
            response = self.http.post('/api/users/cached', json={'revision': 5})
        self.assertEqual(response.status_code, 409)
        self.assertNotIn('preview', response.get_json())

    def test_unknown_earlier_owners_reserve_slots_for_single_copy_cap(self):
        self.seed(60, list(map(owner, range(1, 103))))
        self.filters.update(min_inventory_value=10)
        self.profile_file.write_text(json.dumps({str(i): [self.now, 100, 3] for i in (100, 101, 102)}))
        matches = self.bot.cached_preview([group('A', **{'60': 1})], self.filters)
        self.assertEqual([m['user_id'] for m in matches], [100])

    def test_profile_matches_visible_before_last_response_and_then_ranked(self):
        self.filters.update(min_trade_ads=2)
        state.save_trade_groups([group(name, **{'60': 1}) for name in ('First', 'Second')])
        self.bot.item_names_cache['60'] = 'Crown'
        self.seed(60, [owner(1, 12), owner(2, 6), owner(3)])
        release = threading.Event()
        def lookup(uid):
            if uid == '2':
                release.wait(5)
            return (100, 1 if uid == '3' else 5)
        with mock.patch.object(server, '_build_context', return_value=self.ctx), \
             mock.patch.object(metrics.RecipientProfiles, '_fetch', side_effect=lookup) as fetch:
            self.bot.start(wait_for_review=True)
            try:
                deadline = time.time()+3
                while not self.bot.status()['partial_count'] and time.time() < deadline:
                    time.sleep(.005)
                partial = self.bot.status()
                self.assertEqual(partial['partial_count'], 1)
                self.assertFalse(partial['users_preview_ready'])
                data = self.http.get('/api/users/preview').get_json()
                self.assertTrue(data['partial'])
                self.assertEqual(data['preview'][0]['trade_types'], ['First', 'Second'])
                self.assertNotIn('rank', data['preview'][0])
                self.assertEqual(data['trades_by_name']['First']['required'][0]['name'], 'Crown')
                self.assertEqual(self.bot.client.sent, [])
            finally:
                release.set()
            deadline = time.time()+3
            while not self.bot.status()['awaiting_review'] and time.time() < deadline:
                time.sleep(.005)
            final = self.bot.status()
            self.assertTrue(final['users_preview_ready'])
            self.assertGreater(final['preview_revision'], partial['preview_revision'])
            rows = self.http.get('/api/users/preview', headers={'X-Match-List': '1'}).get_json()['preview']
            self.assertEqual([(r['user_id'], r['rank']) for r in rows], [(2, 1), (1, 2)])
            self.assertEqual(fetch.call_count, 3)
            self.bot.cancel_preparation()
            self.assertEqual(self.bot.preview_snapshot(), (None, False))

    def test_early_start_during_quota_wait_preserves_matches_and_stop_cancels(self):
        self.filters.update(min_trade_ads=2)
        self.bot.cfg['delays']['start_time_delay_minutes'] = 1
        state.save_trade_groups([group('A', **{'60': 1})])
        self.seed(60, [owner(1), owner(2)])
        self.profile_file.write_text(json.dumps({'1': [self.now, 1000, 3]}))
        with mock.patch.object(metrics, 'SCOPE', ('test', self._tmp)), \
             mock.patch.object(metrics, '_budget', metrics._ProfileBudget()), \
             mock.patch.object(metrics.requests.Session, 'get') as get, \
             mock.patch.object(self.bot, '_await_prepared_review') as review, \
             mock.patch.object(self.bot, 'live_webhook') as webhook:
            metrics.rate.defer(metrics.SCOPE, 40)
            self.bot.start(wait_for_review=True)
            try:
                deadline = time.perf_counter() + 3
                while not self.bot.status()['preparation'].get('retry_in') and time.perf_counter() < deadline:
                    time.sleep(.01)
                status = self.bot.status()
                self.assertEqual(status['preparation']['checked'], 1)
                self.assertIn('1 checked · resumes in', status['summary'])
                self.assertEqual(status['partial_count'], 1)
                self.bot.resume_prepared()
                status = self.bot.status()
                self.assertGreater(status['startup_remaining'], status['preparation']['retry_in'])
                self.assertTrue(status['preparing'])
                self.assertFalse(status['awaiting_review'])
            finally:
                self.bot.stop()
                self.bot._thread.join(2)
            self.assertFalse(self.bot.status()['running'])
            self.assertEqual(self.bot.status()['summary'], 'Stopped')
            self.assertEqual(self.bot.preview_snapshot(), (None, False))
            self.assertEqual(self.bot.client.sent, [])
            get.assert_not_called()
            review.assert_not_called()
            webhook.assert_not_called()

    def test_unfiltered_group_visible_while_later_item_loads_then_cleared_on_stop(self):
        state.save_trade_groups([group('A', **{'60': 1}), group('B', **{'61': 1})])
        entered, release = threading.Event(), threading.Event()
        def owners(item):
            if item == 61:
                entered.set()
                release.wait(3)
            return OWNERS
        with mock.patch.object(self.bot, '_get_raw_item_owners', side_effect=owners):
            self.bot.start(wait_for_review=True)
            try:
                self.assertTrue(entered.wait(2))
                rows, partial = self.bot.preview_snapshot()
                self.assertTrue(partial)
                self.assertEqual(rows[0]['trade_types'], ['A'])
            finally:
                self.bot.stop()
                release.set()
                self.bot._thread.join(3)
        self.assertEqual(self.bot.preview_snapshot(), (None, False))
        self.assertFalse(self.bot.client.sent)
