"""Synthetic sample sources (all values invented) for tests and the demo."""
import csv
import json
import random
import sqlite3
from pathlib import Path

FIRST = ["Mara", "Jonas", "Aiko", "Tomas", "Leila", "Priya", "Owen", "Sofia", "Malik", "Ines"]
LAST = ["Okafor", "Lindqvist", "Olivia", "Novak", "Haddad", "Raman", "Byrne", "Costa", "Diallo", "Ferreira"]


def luhn_number(rng, prefix="4", length=16):
    digits = [int(c) for c in prefix] + [rng.randint(0, 9) for _ in range(length - len(prefix) - 1)]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 0:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return "".join(map(str, digits)) + str((10 - total % 10) % 10)


def iban(rng, country="DE"):
    bban = "".join(str(rng.randint(0, 9)) for _ in range(18))
    num = int("".join(str(int(c, 36)) for c in bban + country + "00"))
    return f"{country}{98 - num % 97:02d}{bban}"


def build(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    rng = random.Random(7)
    db = root / "crm.db"
    con = sqlite3.connect(db)
    con.executescript("""
      CREATE TABLE coachees (coachee_id TEXT PRIMARY KEY, full_name TEXT, email TEXT, phone TEXT, date_of_birth TEXT,
                             employer TEXT, iban TEXT, plan_tier TEXT, last_login_ip TEXT, created_at TEXT);
      CREATE TABLE session_notes (id INTEGER PRIMARY KEY, coachee_id TEXT, note TEXT);
      CREATE TABLE products (sku TEXT, product_name TEXT, price REAL);
      CREATE TABLE app_users (user_id INTEGER, username TEXT, password_hash TEXT, api_token TEXT);
    """)
    notes = ["Session with {n}: struggles with delegation; next session we review the performance review feedback.",
             "{n} mentioned being on sick leave for burnout; mental health first, coaching goals second.",
             "Discussed salary increase expectations and the offer letter {n} received; next session in two weeks.",
             "{n} wants to prepare for the disciplinary meeting; we role-played the conversation."]
    for i in range(60):
        f, l = rng.choice(FIRST), rng.choice(LAST)
        cid = f"CE-{100000 + i * 37:06d}"
        con.execute("INSERT INTO coachees VALUES (?,?,?,?,?,?,?,?,?,?)", (
            cid, f"{f} {l}", f"{f.lower()}.{l.lower()}@mail-{i % 5}.example", f"+44 7{rng.randint(100, 999)} {rng.randint(100000, 999999)}",
            f"19{rng.randint(60, 99)}-0{rng.randint(1, 9)}-1{rng.randint(0, 9)}", rng.choice(["Globex", "Initech", "Umbrella"]),
            iban(rng), rng.choice(["basic", "pro", "enterprise"]), f"10.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}",
            f"2026-0{rng.randint(1, 9)}-0{rng.randint(1, 9)}"))
        con.execute("INSERT INTO session_notes (coachee_id, note) VALUES (?,?)", (cid, rng.choice(notes).format(n=f)))
    for i in range(20):
        con.execute("INSERT INTO products VALUES (?,?,?)", (f"SKU{i:04d}", rng.choice(["Leadership 101", "Team Pulse", "Exec Edge"]), 99.0 + i))
    for i in range(30):
        con.execute("INSERT INTO app_users VALUES (?,?,?,?)", (i, f"user{i}", "$2b$12$" + "x" * 53,
                                                               "sk-" + "".join(rng.choice("abcdefghijKLMNOP0123456789") for _ in range(32))))
    con.commit(); con.close()
    exp = root / "exports"
    exp.mkdir(exist_ok=True)
    with open(exp / "payments.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["payment_id", "cardholder", "card_number", "amount", "currency"])
        for i in range(40):
            w.writerow([f"P{i:05d}", f"{rng.choice(FIRST)} {rng.choice(LAST)}", luhn_number(rng), 50 + i, "EUR"])
    (exp / "events.jsonl").write_text("".join(json.dumps({"event": "login", "user": {"email": f"u{i}@example.org", "ip": f"192.0.2.{i + 1}"},
                                                          "ok": True}) + "\n" for i in range(25)))
    docs = root / "docs"
    docs.mkdir(exist_ok=True)
    (docs / "board-update.md").write_text(
        "# Board update - CONFIDENTIAL, do not share\n\nARR grew to 4.1M; gross margin 71%. Runway is 19 months.\n"
        "We signed with Globex; renewal of Initech is a churn risk. CoachMatch AI launch date stays in Q2 (roadmap).\n"
        "Contact: finance lead at cfo@northwind.example.\n")
    (docs / "handbook.html").write_text(
        "<html><head><title>Coach handbook</title></head><body><h1>Handbook</h1><p>Our coaching method and public pricing."
        "</p><p>Performance review cycles run twice a year.</p></body></html>")
    return {"db": f"sqlite:///{db}", "exports": str(exp), "docs": str(docs)}


if __name__ == "__main__":
    import sys
    print(json.dumps(build(sys.argv[1] if len(sys.argv) > 1 else "demo-data")))
