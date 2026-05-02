"""Fix main.py - restore missing try: before from backtesting import"""
import ast

content = open("main.py", encoding="utf-8", errors="replace").read()
lines = content.split("\n")

# Show wider context around the problem
print("Lines 120-150:")
for i, l in enumerate(lines[119:150], 120):
    print(f"{i}: {l[:90]}")

# The problem: try: was removed but except is still there
# Need to add try: back before line 131 (from backtesting...)
# Line 130 = '            return'  (end of March filter)
# Line 131 = '            from backtesting...'  (should be inside try:)

fixed = []
for i, line in enumerate(lines):
    fixed.append(line)
    # After the March filter return (line 130, index 129)
    # Insert 'try:' with 8 spaces before the 'from backtesting' line
    if i == 129 and line.strip() == "return":
        # Check next line is 'from backtesting'
        if i+1 < len(lines) and "backtesting" in lines[i+1]:
            fixed.append("        try:")
            print(f"\nInserted 'try:' after line {i+1}")

content = "\n".join(fixed)
open("main.py", "w", encoding="utf-8").write(content)

# Verify
try:
    ast.parse(content)
    print("\n✅ main.py syntax is VALID!")
    print("Now run:")
    print("  echo [] > data\\signal_feed.json")
    print("  python main.py")
except SyntaxError as e:
    print(f"\n❌ Still error at line {e.lineno}: {e.msg}")
    lines2 = content.split("\n")
    for i, l in enumerate(lines2[max(0,e.lineno-5):e.lineno+4], max(1,e.lineno-4)):
        print(f"  {i}: {l[:90]}")
