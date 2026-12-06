"""Read-only market comparisons. Recipes and generation snapshots never change."""
import json
import re
from decimal import Decimal, InvalidOperation, localcontext

from .pricing import BASES, side_estimate
from .trade_recipes import recipe_key


def validate_entries(entries):
    if not isinstance(entries, list) or not 1 <= len(entries) <= 100:
        raise ValueError("Compare between 1 and 100 trades at a time")
    for entry in entries:
        if not isinstance(entry, dict) or entry.get('path') not in ('upgrade','downgrade','custom'):
            raise ValueError("Invalid comparison trade")
        payload=entry.get('payload')
        if not isinstance(payload, dict):raise ValueError("Invalid comparison payload")
        path=entry['path']
        sides=([payload.get('anchor_asset_id')],payload.get('item_ids')) if path=='downgrade' else \
              (payload.get('give_ids'),[payload.get('get_id')]) if path=='upgrade' else \
              (payload.get('offer'),payload.get('require'))
        for side in sides:
            if not isinstance(side,(dict,list)) or not 1 <= len(side) <= 4:
                raise ValueError("Trade sides must contain 1 to 4 items")
            for item_id in side:
                if type(item_id) not in (int,str) or not re.fullmatch(r'[1-9][0-9]{0,23}',str(item_id)):
                    raise ValueError("Invalid comparison item ID")
        offer,off_robux,request,req_robux=recipe_key(entry)
        if sum(qty for _,qty in offer)>4 or sum(qty for _,qty in request)>4:
            raise ValueError("Trade sides must contain at most 4 copies")
        if max(off_robux,req_robux)>2**53-1:raise ValueError("Robux amount is too large")


def _amount(raw,zero=False):
    if isinstance(raw,bool) or raw is None or len(str(raw))>80:return None
    try:value=Decimal(str(raw))
    except (InvalidOperation,ValueError):return None
    if not value.is_finite() or value<0 or (not zero and value==0):return None
    if value and not -24<=value.adjusted()<=24:return None
    return value


def _demand(raw):
    if isinstance(raw,str):raw=' '.join(raw.split())
    if isinstance(raw,str) and not re.fullmatch(r'\d(?:\.\d+)?',raw):
        names={'terrible':0,'very low':0,'low':1,'normal':2,'high':3,'amazing':4,'very high':4}
        raw=names.get(' '.join(raw.casefold().split()))
    value=_amount(raw,zero=True)
    return value if value is not None and 0<=value<=4 else None


def compare_entries(entries,basis,pool,catalog,conversion):
    validate_entries(entries)
    if basis not in BASES:raise ValueError("Unknown comparison source")
    prices,raps,demands={},{},{}
    source_items=(catalog or {}).get('items',{})
    ids={id for entry in entries for side in (recipe_key(entry)[0],recipe_key(entry)[2]) for id,_ in side}
    for id in ids:
        roli=pool.get(int(id),pool.get(id,{})) or {}
        other=source_items.get(id,{})
        if roli.get('is_bundle') and not (str(other.get('id'))==id and str(other.get('bundleId'))==id):other={}
        source=roli if basis=='rolimons_value' else other
        price=_amount(source.get('usd')) if basis=='routility_usd' else (_amount(source.get('value')) or _amount(source.get('rap')))
        if price is not None:prices[id]=price
        rap=_amount(roli.get('rap'),zero=True)
        if rap is not None:raps[id]=rap
        demands[id]=_demand(source.get('demand'))
    snapshot={'unit':'usd' if basis=='routility_usd' else 'value','prices':prices,'conversion':conversion or {}}
    rows=[]
    with localcontext() as context:
        context.prec=60
        for entry in entries:
            offer,off_robux,request,req_robux=recipe_key(entry)
            give=side_estimate(dict(offer),off_robux,snapshot);get=side_estimate(dict(request),req_robux,snapshot)
            def rap_total(side):
                return format(sum((raps[id]*qty for id,qty in side),Decimal(0)),'f') if all(id in raps for id,_ in side) else None
            overpay=None
            if give['complete'] and get['complete']:
                a,b=Decimal(give['amount']),Decimal(get['amount'])
                denominator=b if entry['path']=='upgrade' else a
                if denominator:
                    value=((a-b) if entry['path']=='upgrade' else (b-a))*100/denominator
                    overpay=format(value.quantize(Decimal('.01')),'f')+'%'
            demand_side=offer if entry['path']=='upgrade' else request
            demand=None
            if all(demands.get(id) is not None for id,_ in demand_side):
                average=sum((demands[id]*qty for id,qty in demand_side),Decimal(0))/sum(qty for _,qty in demand_side)
                demand=format(average.quantize(Decimal('.01')),'f').rstrip('0').rstrip('.') or '0'
            rows.append({'key':json.dumps(recipe_key(entry),separators=(',',':')),'give':give,'get':get,
                         'give_rap':rap_total(offer),'get_rap':rap_total(request),'overpay':overpay,'demand':demand})
    return {'basis':basis,'unit':snapshot['unit'],'rows':rows,'stale':bool((catalog or {}).get('stale',False))}
