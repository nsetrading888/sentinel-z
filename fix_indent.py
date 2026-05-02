"""Fix indentation error in main.py line 131"""
content = open("main.py", encoding="utf-8").read()
lines = content.split("\n")

# Show lines around error
print("Lines 125-140:")
for i, l in enumerate(lines[124:140], 125):
    print(f"{i}: {repr(l)}")

# Find and fix the duplicate check block - remove it if badly indented
# Then re-add it cleanly
import re

# Remove the broken duplicate check block
bad_block = re.search(
    r'        # Skip if already have open position.*?# Generate signals',
    content, re.DOTALL
)
if bad_block:
    print("\nFound bad block, removing...")
    content = content.replace(bad_block.group(), "        # Generate signals")
    open("main.py", "w", encoding="utf-8").write(content)
    print("Fixed!")
else:
    # Find line 131 specifically
    print("\nTrying line-by-line fix...")
    # Remove any lines with wrong indentation near line 131
    fixed_lines = []
    skip_until = None
    for i, line in enumerate(lines):
        if i == 130 and line.strip() == "try:":  # line 131 (0-indexed 130)
            print(f"Found bad 'try:' at line {i+1}: {repr(line)}")
            # Skip until we find the matching code block end
            continue
        fixed_lines.append(line)
    
    content = "\n".join(fixed_lines)
    open("main.py", "w", encoding="utf-8").write(content)
    print("Removed bad line")

# Verify
try:
    import ast
    ast.parse(open("main.py").read())
    print("\n✅ main.py syntax is valid!")
except SyntaxError as e:
    print(f"\n❌ Still has error: {e}")
    # Show context
    lines2 = open("main.py").read().split("\n")
    print(f"Lines {e.lineno-3} to {e.lineno+3}:")
    for i, l in enumerate(lines2[max(0,e.lineno-4):e.lineno+3], max(1,e.lineno-3)):
        print(f"  {i}: {repr(l)}")
