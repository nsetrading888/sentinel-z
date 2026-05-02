import json

sf = 'data/signal_feed.json'
d = json.load(open(sf))

for s in d:
    if s['symbol'] == 'BANKNIFTY28APR2656500PE':
        s['status'] = 'SL_HIT'
        s['exit_price'] = 539.0
        s['pnl'] = 1384.0
        s['result'] = 'WIN'
        s['exit_time'] = '12:35:17'
        print('Fixed:', s['symbol'])

json.dump(d, open(sf, 'w'))
print('Done — signal_feed updated.')
