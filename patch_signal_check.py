# Find this in main.py _process_symbol, just before the execute call:
# Look for something like: self.execution_engine.execute(...)

# Add BEFORE it:
live_ltp = self.broker.get_ltp("NFO", signal.symbol, token)
if live_ltp:
    deviation = abs(live_ltp - signal.price) / signal.price
    if deviation > 0.10:  # 10% threshold
        self.logger.warning(
            f"[Bot] {signal.symbol}: LTP ₹{live_ltp} deviates "
            f"{deviation:.1%} from signal ₹{signal.price} — SKIPPING"
        )
        return