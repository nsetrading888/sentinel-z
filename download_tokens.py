"""
Sentinel-X :: Token Downloader
Downloads Angel One instrument master and builds nfo_tokens.json
Run this once before starting the bot, and every Sunday to refresh.
Usage: python download_tokens.py
"""
import json
import pathlib
import sys
import requests
from loguru import logger

OUTPUT_FILE = pathlib.Path("data/nfo_tokens.json")
OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

INSTRUMENT_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"

def download_tokens():
    print("=" * 55)
    print("  Sentinel-X :: NFO Token Downloader")
    print("=" * 55)
    print(f"\n  Downloading instrument master from Angel One...")

    try:
        resp = requests.get(INSTRUMENT_URL, timeout=30)
        resp.raise_for_status()
        instruments = resp.json()
        print(f"  Downloaded {len(instruments)} total instruments.")
    except Exception as e:
        print(f"  ERROR: Could not download instruments: {e}")
        sys.exit(1)

    # Filter NFO options only (CE and PE)
    nfo_tokens = {}
    nfo_count = 0
    index_keywords = ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "SENSEX"]

    for inst in instruments:
        exch = inst.get("exch_seg", "")
        symbol = inst.get("symbol", "")
        token = inst.get("token", "")
        name = inst.get("name", "")

        # Only NFO options
        if exch != "NFO":
            continue
        if not symbol.endswith("CE") and not symbol.endswith("PE"):
            continue
        # Only index options we care about
        if not any(kw in name.upper() or kw in symbol.upper() for kw in index_keywords):
            continue

        if symbol and token:
            nfo_tokens[symbol] = token
            nfo_count += 1

    print(f"  Filtered {nfo_count} NFO index option tokens.")

    # Save to file
    OUTPUT_FILE.write_text(json.dumps(nfo_tokens, indent=2))
    print(f"  Saved to {OUTPUT_FILE}")

    # Show sample
    sample = list(nfo_tokens.items())[:5]
    print(f"\n  Sample tokens:")
    for sym, tok in sample:
        print(f"    {sym} → {tok}")

    print(f"\n  ✅ Done! {nfo_count} tokens saved.")
    print("=" * 55)
    return nfo_tokens


def verify_tokens(smart_api, nfo_tokens):
    """Quick verification — fetch LTP for NIFTY ATM option."""
    import re
    from datetime import date

    print("\n  Verifying token fetch with Angel One API...")
    # Pick first NIFTY CE token to test
    test_sym = None
    test_token = None
    for sym, tok in nfo_tokens.items():
        if "NIFTY" in sym and "BANK" not in sym and sym.endswith("CE"):
            test_sym = sym
            test_token = tok
            break

    if not test_sym:
        print("  No test symbol found.")
        return

    try:
        r = smart_api.ltpData("NFO", test_sym, test_token)
        if r and r.get("data"):
            ltp = r["data"].get("ltp", 0)
            print(f"  ✅ Test: {test_sym} LTP = ₹{ltp}")
        else:
            print(f"  ⚠ No data returned for {test_sym}")
    except Exception as e:
        print(f"  ⚠ Verify error: {e}")


if __name__ == "__main__":
    nfo_tokens = download_tokens()

    # Optional: verify with Angel One API
    try:
        sys.path.insert(0, ".")
        from config.settings import settings
        from SmartApi import SmartConnect
        import pyotp

        print("\n  Connecting to Angel One to verify...")
        api = SmartConnect(api_key=settings.angel_api_key)
        totp = pyotp.TOTP(settings.angel_totp_secret).now()
        data = api.generateSession(settings.angel_client_id, settings.angel_password, totp)
        if data.get("status"):
            verify_tokens(api, nfo_tokens)
        else:
            print("  ⚠ Angel One login failed — skipping verification.")
    except Exception as e:
        print(f"  ⚠ Verification skipped: {e}")

    print("\n  Now restart your bot: python main.py")
