"""
Fix the dashboard HTML to read trade log from /reports/summary instead of /trades.
python fix_dashboard.py
"""
import os
import glob

# Find the dashboard HTML file
candidates = []
for pattern in ["**/*.html", "**/*.js", "**/dashboard*", "**/static/**"]:
    candidates += glob.glob(pattern, recursive=True)

html_files = [f for f in candidates if f.endswith(".html") and "venv" not in f]
js_files   = [f for f in candidates if f.endswith(".js")   and "venv" not in f]

print("HTML files found:", html_files)
print("JS files found:", js_files[:10])

# Also check common locations
for path in ["static/index.html", "templates/index.html",
             "core/static/index.html", "core/templates/index.html",
             "dashboard/index.html", "frontend/index.html"]:
    if os.path.exists(path):
        print(f"Found dashboard at: {path}")

# Check webhook_server for static file serving
with open("core/webhook_server.py", "r", encoding="utf-8") as f:
    wh = f.read()

# Find where static files are mounted
import re
static_mounts = re.findall(r'(StaticFiles|mount|templates|Jinja|open.*html)[^\n]*', wh)
print("\nStatic/template references in webhook_server.py:")
for m in static_mounts:
    print(f"  {m}")

# Find the serve_dashboard function
start = wh.find("serve_dashboard")
if start > -1:
    print("\nserve_dashboard function:")
    print(wh[start:start+300])
