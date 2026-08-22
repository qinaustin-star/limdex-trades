import os
import time
import threading
import webbrowser
import requests
from flask import Flask, jsonify, request, Response

# ============================================================
#  CONFIGURATION — Paste your Rolimons cookies here if needed
# ============================================================

ROLIMONS_ROLI_DATA = "REDACTED_CREDENTIAL"

ROLIMONS_ROLI_VERIFICATION = "REDACTED_CREDENTIAL"

# ============================================================

app = Flask(__name__)
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))





ROLIMONS_HEADERS = {
    'Cookie':     f'_RoliData={ROLIMONS_ROLI_DATA}; _RoliVerification={ROLIMONS_ROLI_VERIFICATION}',
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36',
    'Accept':     'application/json, text/plain, */*',
    'Referer':    'https://www.rolimons.com/',
    'Origin':     'https://www.rolimons.com',
}

THUMBNAIL_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36',
    'Accept':     'application/json, text/plain, */*',
}


@app.route('/')
def index():
    html_path = os.path.join(SCRIPT_DIR, 'index.html')
    with open(html_path, 'r', encoding='utf-8') as f:
        return Response(f.read(), mimetype='text/html')


@app.route('/api/items/<int:user_id>', methods=['GET'])
def get_items(user_id):
    try:
        cookie = request.headers.get('X-Roblox-Cookie', '')
        if not cookie:
            return jsonify({'error': 'No Roblox cookie provided. Please enter your cookie in the app.'}), 400

        roblox_headers = {
            'Cookie':          f'.ROBLOSECURITY={cookie}',
            'User-Agent':      'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36',
            'Accept':          'application/json, text/plain, */*',
            'Accept-Language': 'en-US,en;q=0.9',
            'Referer':         'https://www.roblox.com/',
            'Origin':          'https://www.roblox.com',
        }

        # 1. Fetch all tradable items with pagination
        all_items = []
        cursor = None
        while True:
            params = {'limit': 100}
            if cursor:
                params['cursor'] = cursor

            resp = requests.get(
                f'https://trades.roblox.com/v2/users/{user_id}/tradableItems',
                params=params,
                headers=roblox_headers,
                timeout=10
            )

            if resp.status_code == 401:
                return jsonify({'error': 'Unauthorized — your .ROBLOSECURITY cookie may be expired or invalid. Please check your cookie.'}), 401
            if resp.status_code == 403:
                return jsonify({'error': "Forbidden — this user's trade privacy may be set to Friends Only or No One."}), 403
            if resp.status_code == 404:
                return jsonify({'error': f'User {user_id} not found.'}), 404
            if resp.status_code != 200:
                return jsonify({'error': f'Roblox API error {resp.status_code}: {resp.text[:200]}'}), 500

            data = resp.json()
            all_items.extend(data.get('items', []))
            cursor = data.get('nextPageCursor')
            if not cursor:
                break
            time.sleep(0.5)

        if not all_items:
            return jsonify({'error': f'No tradable items found for user {user_id}.'}), 404

        # 2. Fetch Rolimons item details
        rolimons_items = {}
        rolimons_by_name = {}
        try:
            rolimons_resp = requests.get(
                'https://api.rolimons.com/items/v2/itemdetails',
                headers=ROLIMONS_HEADERS,
                timeout=15
            )
            if rolimons_resp.status_code == 200:
                rolimons_data = rolimons_resp.json()
                rolimons_items = rolimons_data.get('items', {})
                for item_id, item_data in rolimons_items.items():
                    if item_data and len(item_data) > 0:
                        name_key = str(item_data[0]).lower().strip()
                        rolimons_by_name[name_key] = {'id': item_id, 'data': item_data}
        except Exception as e:
            print(f'[WARN] Rolimons fetch failed: {e}')

        # 3. Resolve metadata per item group
        # Rolimons array: [0]=name [1]=acronym [2]=rap [3]=value [4]=default_value
        #                 [5]=demand [6]=trend [7]=projected(1=yes) [8]=hyped [9]=rare
        item_meta = []
        asset_ids_needed = set()

        for item in all_items:
            item_type  = item['itemTarget']['itemType']
            target_id  = item['itemTarget']['targetId']
            item_name  = item['itemName']

            rolimons_match     = None
            thumbnail_asset_id = target_id

            if item_type == 'Bundle':
                match = rolimons_by_name.get(item_name.lower().strip())
                if match:
                    rolimons_match     = match['data']
                    thumbnail_asset_id = match['id']
            else:
                rolimons_match = rolimons_items.get(str(target_id))

            rap              = None
            value            = None
            project_exchange = False

            if rolimons_match:
                raw_rap  = rolimons_match[2] if len(rolimons_match) > 2 else -1
                raw_val  = rolimons_match[3] if len(rolimons_match) > 3 else -1
                raw_proj = rolimons_match[7] if len(rolimons_match) > 7 else -1
                rap              = raw_rap if isinstance(raw_rap,  (int, float)) and raw_rap  > 0 else None
                value            = raw_val if isinstance(raw_val,  (int, float)) and raw_val  > 0 else None
                project_exchange = (raw_proj == 1)
            else:
                raw_rap = item.get('recentAveragePrice')
                rap = raw_rap if raw_rap and raw_rap > 0 else None

            asset_ids_needed.add(str(thumbnail_asset_id))
            item_meta.append({
                'item':               item,
                'thumbnail_asset_id': str(thumbnail_asset_id),
                'rap':                rap,
                'value':              value,
                'project_exchange':   project_exchange,
            })

        # 4. Fetch thumbnails in batches of 50
        thumbnails = {}
        asset_id_list = list(asset_ids_needed)
        for i in range(0, len(asset_id_list), 50):
            batch = asset_id_list[i:i + 50]
            try:
                thumb_resp = requests.get(
                    'https://thumbnails.roblox.com/v1/assets',
                    params={'assetIds': ','.join(batch), 'size': '420x420', 'format': 'Png'},
                    headers=THUMBNAIL_HEADERS,
                    timeout=10
                )
                if thumb_resp.status_code == 200:
                    for entry in thumb_resp.json().get('data', []):
                        thumbnails[str(entry['targetId'])] = entry.get('imageUrl', '')
            except Exception as e:
                print(f'[WARN] Thumbnail batch failed: {e}')
            time.sleep(0.1)

        # 5. Build one card per instance
        cards = []
        for meta in item_meta:
            item      = meta['item']
            image_url = thumbnails.get(meta['thumbnail_asset_id'], '')

            for instance in item.get('instances', []):
                cards.append({
                    'ccid':            instance['collectibleItemInstanceId'],
                    'name':            item['itemName'],
                    'imageUrl':        image_url,
                    'rap':             meta['rap'],
                    'value':           meta['value'],
                    'isOnHold':        instance.get('isOnHold', False),
                    'projectExchange': meta['project_exchange'],
                    'serialNumber':    instance.get('serialNumber'),
                })

        return jsonify({'cards': cards})

    except requests.exceptions.Timeout:
        return jsonify({'error': 'Request timed out. Check your internet connection and try again.'}), 500
    except Exception as e:
        return jsonify({'error': str(e)}), 500



def open_browser():
    time.sleep(1.2)
    webbrowser.open('http://localhost:5000')


if __name__ == '__main__':
    print("=" * 50)
    print("  Roblox CCID Fetcher")
    print("  Opening http://localhost:5000 ...")
    print("  Press Ctrl+C to stop the server.")
    print("=" * 50)
    threading.Thread(target=open_browser, daemon=True).start()
    app.run(debug=False, port=5000, use_reloader=False)