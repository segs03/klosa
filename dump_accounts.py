# dump_accounts.py  -  run from the folder that has manage.py:  python dump_accounts.py
# Collects the accounts app (code, templates, tests) and what it depends on into a few text files
# that are small enough to upload: accounts_dump_part1.txt, accounts_dump_part2.txt, ...
# Only real secret values are hidden. Ordinary code, including words like "password" and "token", is kept.
import os
import re

APP = "accounts"
PART_BYTES = 380_000
SKIP_DIRS = {"__pycache__", ".git", "node_modules", "venv", ".venv", "media", "staticfiles"}
EXTS = (".py", ".html", ".txt", ".md", ".js", ".css")
MAX_FILE_BYTES = 400_000
OTHER = ["transactions/models.py", "backoffice/audit.py", "requirements.txt"]
OTHER_DIRS = ["kyc"]                       # extra apps the accounts code imports from, if they exist
SETTINGS_KEEP = re.compile(r"^(KYC_|WELCOME_BONUS|LOGIN_|ACCOUNT|SIGNUP|OTP|SMS|SESSION_|AUTH|INSTALLED_APPS|MIDDLEWARE|ROOT_URLCONF|FACE_)")
SECRET_LINE = re.compile(r"""^[A-Z][A-Z0-9_]*(SECRET|KEY|TOKEN|PASSWORD)[A-Z0-9_]*\s*=\s*["'][^"'\n]{8,}["']""")
SECRET_VALUE = re.compile(r"""["'](sk|pk|rk)_(live|test)_[A-Za-z0-9]{10,}["']""")


def clean(text):
    lines = []
    for line in text.splitlines():
        if SECRET_LINE.match(line) or SECRET_VALUE.search(line):
            line = "# [secret value removed]"
        lines.append(line)
    return "\n".join(lines) + "\n"


def walk(folder):
    for root, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            if name.endswith(EXTS):
                yield os.path.join(root, name).replace(os.sep, "/")


def sort_key(path):
    # code first, then templates, then tests, so part 1 holds what matters most
    if "/migrations/" in path:
        return (3, path)
    if "/tests/" in path or os.path.basename(path).startswith("test_"):
        return (2, path)
    return (0 if path.endswith(".py") else 1, path)


if not os.path.isdir(APP):
    raise SystemExit(f"Folder '{APP}' not found. Run this from the folder that has manage.py.")

paths = sorted(walk(APP), key=sort_key)
for folder in OTHER_DIRS:
    if os.path.isdir(folder):
        paths += [p for p in walk(folder) if "/tests/" not in p and "/migrations/" not in p]
paths += [p for p in OTHER if os.path.exists(p)]

entries, index = [], []
for path in paths:
    size = os.path.getsize(path)
    if "/migrations/" in path and not path.endswith("__init__.py"):
        index.append(f"{path}  ({size} bytes, content not included)")
        continue
    if size > MAX_FILE_BYTES:
        index.append(f"{path}  ({size} bytes, TOO BIG, skipped)")
        continue
    with open(path, encoding="utf-8", errors="replace") as f:
        body = clean(f.read())
    entries.append((path, f"=================== {path}\n{body}\n"))
    index.append(f"{path}  ({len(body.splitlines())} lines)")

settings_text = ""
for root, dirs, names in os.walk("."):
    dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
    if "settings.py" in names and "urls.py" in names:
        with open(os.path.join(root, "settings.py"), encoding="utf-8", errors="replace") as f:
            keep = [l for l in f.read().splitlines() if SETTINGS_KEEP.match(l)]
        settings_text = f"=================== {root}/settings.py (selected lines only)\n" + "\n".join(keep) + "\n\n"
        with open(os.path.join(root, "urls.py"), encoding="utf-8", errors="replace") as f:
            settings_text += f"=================== {root}/urls.py\n{clean(f.read())}\n"
        break

parts, current, size = [], [], 0
head = "=================== FILE INDEX\n" + "\n".join(index) + "\n\n" + settings_text
current, size = [head], len(head)
for path, text in entries:
    if size + len(text) > PART_BYTES and current:
        parts.append(current)
        current, size = [], 0
    current.append(text)
    size += len(text)
parts.append(current)

for old in os.listdir("."):
    if re.fullmatch(r"accounts_dump_part\d+\.txt", old):
        os.remove(old)
for number, chunks in enumerate(parts, start=1):
    name = f"accounts_dump_part{number}.txt"
    with open(name, "w", encoding="utf-8") as f:
        f.write("".join(chunks))
    print(f"{name}: {os.path.getsize(name) // 1024} KB")
print(f"{len(entries)} files in {len(parts)} part(s). Upload all the accounts_dump_part*.txt files.")