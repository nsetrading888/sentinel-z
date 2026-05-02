"""
Fix renderReports() in gui/dashboard.html to use /reports/summary
python fix_dashboard4.py
"""
import re

with open("gui/dashboard.html", "r", encoding="utf-8") as f:
    content = f.read()

# ── Find the full renderReports function ──────────────────────────────────
start = content.find("function renderReports(){")
if start == -1:
    start = content.find("function renderReports() {")

if start == -1:
    print("ERROR: renderReports not found")
    exit(1)

# Find end of function (next top-level function)
end = content.find("\nfunction ", start + 10)
old_func = content[start:end]
print("=== OLD renderReports ===")
print(old_func)
print("=" * 60)

# ── New renderReports — always uses /reports/summary ─────────────────────
new_func = """function renderReports(){
  var period = _rPeriod || 'today';
  apig('/reports/summary').then(function(r){
    if(!r || r.total_trades === 0){
      var tb = document.getElementById('rtb');
      if(tb) tb.innerHTML = '<tr><td colspan="14" class="empty">No trades for this period</td></tr>';
      return;
    }

    // Filter trade_log by selected period
    var now   = new Date();
    var today = now.toISOString().slice(0,10);
    var weekAgo = new Date(now - 7*24*60*60*1000).toISOString().slice(0,10);
    var monthStr = today.slice(0,7);

    var trades = (r.trade_log || []).filter(function(t){
      var d = t.date || '';
      if(period === 'today')      return d === today;
      if(period === 'this-week')  return d >= weekAgo;
      if(period === 'this-month') return d.slice(0,7) === monthStr;
      return true;
    });

    // Period stats
    var pnl    = trades.reduce(function(s,t){ return s + (t.pnl_rs||0); }, 0);
    var wins   = trades.filter(function(t){ return (t.pnl_rs||0) > 0; }).length;
    var losses = trades.length - wins;
    var wr     = trades.length ? (wins/trades.length*100).toFixed(1) : 0;
    var avgW   = wins   ? (trades.filter(function(t){return t.pnl_rs>0;}).reduce(function(s,t){return s+t.pnl_rs;},0)/wins).toFixed(0)   : 0;
    var avgL   = losses ? (trades.filter(function(t){return t.pnl_rs<=0;}).reduce(function(s,t){return s+t.pnl_rs;},0)/losses).toFixed(0) : 0;
    var best   = trades.length ? Math.max.apply(null, trades.map(function(t){return t.pnl_rs||0;})) : 0;
    var worst  = trades.length ? Math.min.apply(null, trades.map(function(t){return t.pnl_rs||0;})) : 0;

    // Update stat cards
    function se(id, val){ var el=document.getElementById(id); if(el) el.textContent=val; }
    se('r-pnl',    (pnl>=0?'+':'')+'\u20b9'+Math.round(pnl).toLocaleString('en-IN'));
    se('r-trades', trades.length);
    se('r-wins',   wins);
    se('r-losses', losses);
    se('r-wr',     wr+'%');
    se('r-avgw',   avgW ? '\u20b9'+avgW : '-');
    se('r-avgl',   avgL ? '\u20b9'+avgL : '-');
    se('r-best',   best  ? '+\u20b9'+Math.round(best)  : '-');
    se('r-worst',  worst ? '\u20b9'+Math.round(worst)  : '-');

    // Also update period row if present
    var pRow = document.querySelector('.period-row .p-date');
    if(pRow){ var pd=trades[0]&&trades[0].date||today; pRow.textContent=pd; }
    var pPnl = document.querySelector('.period-row .p-pnl');
    if(pPnl) pPnl.textContent=(pnl>=0?'+':'')+'\u20b9'+Math.round(pnl);

    // Render trade log table
    renderTradeTable(trades);

  }).catch(function(e){
    console.error('Report fetch failed:', e);
  });
}

function renderTradeTable(trades){
  var tb = document.getElementById('rtb');
  if(!tb) return;
  if(!trades || !trades.length){
    tb.innerHTML = '<tr><td colspan="14" class="empty">No trades for this period</td></tr>';
    return;
  }
  var sorted = trades.slice().sort(function(a,b){
    return ((b.date||'')+(b.entry_time||'')) > ((a.date||'')+(a.entry_time||'')) ? 1 : -1;
  });
  tb.innerHTML = sorted.map(function(t){
    var pnl  = parseFloat(t.pnl_rs || 0);
    var cls  = pnl > 0 ? 'win' : 'loss';
    var sign = pnl > 0 ? '+' : '';
    return '<tr class="'+cls+'">'
      + '<td>'+(t.date||'-')+'</td>'
      + '<td>'+(t.entry_time||'-')+'</td>'
      + '<td>'+(t.exit_time||'-')+'</td>'
      + '<td>'+(t.symbol||'-')+'</td>'
      + '<td>'+(t.type||'-')+'</td>'
      + '<td>'+(t.side||'-')+'</td>'
      + '<td>'+(t.lots||'-')+'</td>'
      + '<td>\u20b9'+(t.entry_rs||0)+'</td>'
      + '<td>\u20b9'+(t.exit_rs||0)+'</td>'
      + '<td class="'+cls+'">'+sign+'\u20b9'+Math.round(pnl).toLocaleString('en-IN')+'</td>'
      + '<td class="'+cls+'">'+(pnl>0?'WIN':'LOSS')+'</td>'
      + '<td>'+(t.exit_reason||'-')+'</td>'
      + '<td>'+(t.strategy||'-')+'</td>'
      + '<td style="font-size:10px;max-width:200px;overflow:hidden">'+(t.signal_reason||'-')+'</td>'
      + '</tr>';
  }).join('');
}
"""

content = content[:start] + new_func + content[end:]

with open("gui/dashboard.html", "w", encoding="utf-8") as f:
    f.write(content)

print("✅ renderReports() replaced successfully")
print("✅ renderTradeTable() injected")
print("\nRestart bot and refresh http://localhost:5000")
