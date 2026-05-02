"""Download fresh NFO tokens from Angel One - run daily before market open"""
import requests, json, pathlib

print("Downloading instrument master...")
url = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
r = requests.get(url, timeout=30)
instruments = r.json()
print(f"Total instruments: {len(instruments)}")

token_map = {}
for inst in instruments:
    if inst.get('exch_seg') == 'NFO' and inst.get('instrumenttype') in ('OPTIDX','OPTSTK'):
        token_map[inst.get('symbol','')] = inst.get('token','')

pathlib.Path('data').mkdir(exist_ok=True)
pathlib.Path('data/nfo_tokens.json').write_text(
    json.dumps(token_map), encoding='utf-8'
)
print(f"Saved {len(token_map)} NFO tokens to data/nfo_tokens.json")
print("Done! Start bot: python main.py")
