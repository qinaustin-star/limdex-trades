"""Shared trade recipes for Review, prepared runs, and Progress fixtures.

The former Queue page tests are superseded by test_review_cells and test_send_layout.
"""
SAMPLES = [
    dict(path='upgrade',group_name='Upgrade pair',contributionId='up-r',scope='upgrade:rolimons_value',
         payload=dict(give_ids=[101,101],get_id=202,robux_added=100),generation=dict(basis='rolimons_value',unit='value'),
         review=dict(give_names=['Crown','Crown'],get_name='Rare crown',give_value=2400,get_value=2600,
                     give_rap=2000,get_rap=2300,overpay_pct=.08,avg_demand=3)),
    dict(path='upgrade',group_name='RoUtility pair',contributionId='up-u',scope='upgrade:routility_value',
         payload=dict(give_ids=[101,101],get_id=202,robux_added=100),generation=dict(basis='routility_value',unit='value')),
    dict(path='downgrade',group_name='Smaller items',contributionId='down',
         payload=dict(anchor_asset_id=202,item_ids=[101,303]),generation=dict(basis='routility_value',unit='value'),
         review=dict(base_name='Rare crown',item_names=['Crown','Bundle'],anchor_value=2400,total_value=2700,
                     give_rap=2000,get_rap=2100,overpay_pct=.125,avg_demand=2)),
    dict(path='custom',group_name='Custom trade',contributionId='custom',
         payload=dict(offer={'404':1},require={'303':1},offer_robux=50,require_robux=25)),
    dict(path='custom',group_name='Four for one',contributionId='four',
         payload=dict(offer={'101':2,'303':1,'404':1},require={'202':1},offer_robux=100,require_robux=0)),
    dict(path='upgrade',group_name='USD upgrade',contributionId='usd',
         payload=dict(give_ids=[303],get_id=404,robux_added=0),generation=dict(basis='routility_usd',unit='usd'),
         review=dict(give_names=['Bundle'],get_name='Hat',give_value='1.25',get_value='1.50',
                     give_rap=1000,get_rap=1200,overpay_pct=.2,avg_demand=2)),
]
