"""Fix main.py - indentation error + encoding"""
import ast

# Read with utf-8
content = open("main.py", encoding="utf-8", errors="replace").read()

# Show lines around error
lines = content.split("\n")
print("Lines 128-145:")
for i, l in enumerate(lines[127:145], 128):
    print(f"{i}: {repr(l[:80])}")

# Fix the bad indented try: at line 131
# It should be 8 spaces not 16
fixed_lines = []
for i, line in enumerate(lines):
    if i == 130 and line.startswith("                try:"):
        # Fix indentation to 8 spaces
        fixed_lines.append("        try:")
        print(f"\nFixed line {i+1}: {repr(line)} → '        try:'")
    else:
        fixed_lines.append(line)

content = "\n".join(fixed_lines)
open("main.py", "w", encoding="utf-8").write(content)

# Verify syntax
try:
    ast.parse(content)
    print("\n✅ main.py syntax is valid!")
    print("Run: python main.py")
except SyntaxError as e:
    print(f"\n❌ Still has error at line {e.lineno}: {e.msg}")
    for i, l in enumerate(lines[max(0,e.lineno-4):e.lineno+3], max(1,e.lineno-3)):
        print(f"  {i}: {repr(l[:80])}")
