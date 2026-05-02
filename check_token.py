import json

with open("data/nfo_tokens.json") as f:
    tokens = json.load(f)

symbol = "BANKNIFTY26MAY2655400PE"

# Search by symbol name
matches = [(k, v) for k, v in tokens.items() if symbol in k or symbol in str(v)]
print(f"Matches for {symbol}:")
for m in matches:
    print(m)