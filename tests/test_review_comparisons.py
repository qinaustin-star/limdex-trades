"""Alternate market views must not change recipes or fabricate incomplete prices."""
from copy import deepcopy
from decimal import Decimal
import unittest
from unittest import mock

from core.trade_comparisons import compare_entries, validate_entries
from executor.trade_bot import TradeBotService
from tests.test_trade_bot import _StableTmpTestCase, CFG, FakeClient, _seed_group
from webui import server

POOL={101:{'value':1000,'rap':900,'demand':3},202:{'value':2500,'rap':2100,'demand':2}}
CATALOG={'items':{'101':{'value':'1100','rap':'950','usd':'1.25','demand':'High'},
                  '202':{'value':'2400','rap':'2200','usd':'2.75','demand':'Normal'}}}
ENTRY={'path':'upgrade','payload':{'give_ids':[101,101],'get_id':202,'robux_added':100}}


class ComparisonTests(unittest.TestCase):
    def test_current_ro_utility_demand_levels_parse_without_inventing_rare_scores(self):
        from core.trade_comparisons import _demand
        self.assertEqual(_demand(' Very  Low '),0)
        self.assertEqual(_demand('VERY HIGH'),4)
        self.assertEqual(_demand(' 3 '),3)
        for label in ('Rare','Demand Rare','Low Demand Rare',None,True):
            self.assertIsNone(_demand(label))
    def test_runtime_display_totals_include_actual_robux_and_keep_usd_conversion_exact(self):
        groups=[{'name':'Run trade','offer':{'101':2},'require':{'202':1},'offer_robux':100,'require_robux':20}]
        context=server._attach_runtime_pricing({},groups,'rolimons_value',{'101':'1000','202':'2500'},
            {'101':'1.25','202':'2.75'},{'enabled':True,'usd_per_1000':'2.5'})['Run trade']
        self.assertEqual(context['offer_display_value'],'2100')
        self.assertEqual(context['request_display_value'],'2520')
        self.assertEqual(Decimal(context['offer_usd']),Decimal('2.75'))
        self.assertEqual(Decimal(context['request_usd']),Decimal('2.80'))

    def test_provider_totals_overpay_and_demand_are_exact_and_read_only(self):
        before=deepcopy(ENTRY)
        for basis,amount,pct in [('rolimons_value','2100','-16.00%'),('routility_value','2300','-4.17%')]:
            row=compare_entries([ENTRY],basis,POOL,CATALOG,{})['rows'][0]
            self.assertEqual(row['give']['amount'],amount);self.assertEqual(row['overpay'],pct)
            self.assertEqual(row['give_rap'],'1800');self.assertEqual(row['demand'],'3')
        self.assertEqual(ENTRY,before)

    def test_usd_robux_requires_enabled_conversion(self):
        row=compare_entries([ENTRY],'routility_usd',POOL,CATALOG,{})['rows'][0]
        self.assertIsNone(row['give']['amount']);self.assertTrue(row['give']['robux_unpriced'])
        self.assertIsNone(row['overpay'])
        row=compare_entries([ENTRY],'routility_usd',POOL,CATALOG,{'enabled':True,'usd_per_1000':'2.5'})['rows'][0]
        self.assertEqual(Decimal(row['give']['amount']),Decimal('2.75'));self.assertEqual(Decimal(row['get']['amount']),Decimal('2.75'))
        self.assertEqual(row['overpay'],'0.00%')

    def test_missing_price_and_colliding_bundle_are_incomplete(self):
        pool=deepcopy(POOL);pool[101]['is_bundle']=True
        row=compare_entries([ENTRY],'routility_value',pool,CATALOG,{})['rows'][0]
        self.assertEqual(row['give']['missing_ids'],['101']);self.assertIsNone(row['overpay'])
        catalog=deepcopy(CATALOG);catalog['items']['101'].update(id=101,bundleId=101)
        self.assertTrue(compare_entries([ENTRY],'routility_value',pool,catalog,{})['rows'][0]['give']['complete'])
        del catalog['items']['202']
        self.assertIsNone(compare_entries([ENTRY],'routility_value',POOL,catalog,{})['rows'][0]['get']['amount'])

    def test_custom_repeated_items_and_requested_robux(self):
        trade={'path':'custom','payload':{'offer':{'101':2},'require':{'202':1},'offer_robux':10,'require_robux':25}}
        row=compare_entries([trade],'rolimons_value',POOL,CATALOG,{})['rows'][0]
        self.assertEqual(row['give']['amount'],'2010');self.assertEqual(row['get']['amount'],'2525')
        self.assertEqual(row['overpay'],'25.62%');self.assertEqual(row['demand'],'2')

    def test_reject_malformed_and_oversized_recipes(self):
        invalid=[None,[],[ENTRY]*101,[{'path':'unknown','payload':{}}]]
        for payload in ({'offer':{'101':5},'require':{'202':1}},
                        {'offer':{'101':True},'require':{'202':1}},
                        {'offer':{'101':1},'require':{'202':1},'offer_robux':-1},
                        {'offer':{'101':1},'require':{'202':1},'offer_robux':2**60},
                        {'offer':{'NaN':1},'require':{'202':1}}):
            invalid.append([{'path':'custom','payload':payload}])
        for value in invalid:
            with self.subTest(value=value),self.assertRaises((ValueError,TypeError,KeyError)):validate_entries(value)

    def test_bad_external_numbers_do_not_produce_nan_or_huge_decimal_work(self):
        for price in ('NaN','Infinity','1e999999999','1e-999999999',True,'9'*100):
            catalog=deepcopy(CATALOG);catalog['items']['101'].update(value=price,rap=None)
            self.assertFalse(compare_entries([ENTRY],'routility_value',POOL,catalog,{})['rows'][0]['give']['complete'])

    def test_invalid_api_input_does_not_fetch_or_write(self):
        with mock.patch.object(server,'_build_context') as context:
            client=server.create_app().test_client()
            for body in ([],{'basis':'native','entries':[ENTRY]},{'basis':'rolimons_value','entries':[ENTRY]*101}):
                self.assertEqual(client.post('/api/review/compare',json=body).status_code,400)
            context.assert_not_called()

    def test_api_uses_current_prices_without_changing_queue_or_groups(self):
        client=mock.Mock(rolimons_item_values={
            '101':['Crown','AC',900,1000,None,3,None,0],
            '202':['Rare Crown','RC',2100,2500,None,2,None,0]},bundle_ids=set())
        ctx={'client':client,'cfg':{'pricing':{'robux_conversion':{}}}}
        service=mock.Mock();service.catalog.return_value=CATALOG
        with mock.patch.object(server,'_build_context',return_value=ctx), \
             mock.patch.object(server,'_routility_service',return_value=service), \
             mock.patch.object(server.state,'save_queue') as save_queue, \
             mock.patch.object(server.state,'save_trade_groups') as save_groups:
            response=server.create_app().test_client().post('/api/review/compare',json={'basis':'routility_value','entries':[ENTRY]})
            self.assertEqual(response.status_code,200,response.get_json())
            self.assertEqual(response.get_json()['rows'][0]['give']['amount'],'2300')
            save_queue.assert_not_called();save_groups.assert_not_called()


class FrozenProgressTests(_StableTmpTestCase):
    def test_progress_recipe_is_the_frozen_group_and_snapshot_is_detached(self):
        _seed_group();bot=TradeBotService(FakeClient(),deepcopy(CFG),log_fn=lambda _:None)
        bot.set_pricing_context({'DownTest1':{'generation':{'basis':'routility_value'},'preview_items':{'50':{'name':'Crown'}},
            'display_basis':'routility_value','offer_display_value':'1000','request_display_value':'1100',
            'offer_rap':'900','request_rap':'1000'}})
        types=bot.generate_trade_types();name=types[0]['type']
        bot._build_cells([(222,{'trade_types':[name],'username':'bob','oldest_days':5})],{name:{'trade_type':types[0]}})
        snap=bot.recipes_snapshot();recipe=snap['recipes'][name]
        self.assertEqual(recipe['payload']['offer'],{'50':1});self.assertEqual(recipe['reviewItems']['50']['name'],'Crown')
        self.assertEqual(recipe['generation']['basis'],'routility_value')
        self.assertEqual(recipe['pricing']['offer_display_value'],'1000')
        self.assertEqual(recipe['pricing']['offer_rap'],'900')
        recipe['pricing']['offer_display_value']='1'
        self.assertEqual(bot.recipes_snapshot()['recipes'][name]['pricing']['offer_display_value'],'1000')
        recipe['payload']['offer']['50']=4
        bot.set_pricing_context({});types[0]['preview']['payload']['offer']['50']=3
        _seed_group('Different queue')
        self.assertEqual(bot.recipes_snapshot()['recipes'][name]['payload']['offer'],{'50':1})
        self.assertNotIn('recipes',bot.jobs_snapshot())
        self.assertEqual(bot.jobs_snapshot()['run_id'],snap['run_id'])

    def test_new_run_publishes_an_empty_recipe_map_before_setup(self):
        bot=TradeBotService(FakeClient(),deepcopy(CFG),log_fn=lambda _:None)
        bot._recipes={'old':{'payload':{}}};observed=[]
        with mock.patch.object(bot,'run',side_effect=lambda **_:observed.append(bot.recipes_snapshot())):
            bot.start();bot._thread.join(3)
        self.assertEqual(observed[0]['recipes'],{});self.assertIsNotNone(observed[0]['run_id'])
