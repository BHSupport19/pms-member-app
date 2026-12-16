import hmac, os, datetime, re
from flask import Flask, Response, request, send_from_directory, jsonify

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 60_000
MODEL = "claude-haiku-5-5"
DAILY_LIMIT = 100
used = {}

QUIZZES = {"signature-glow", "coverage"}
MAGNETS = {"general", "glow-up", "busy-momma", "postpartum", "mistakes",
           "skin-analyzer", "signature-glow", "coverage"}
PLAN_RULES = {
    "basic": "Her plan is BASIC. Nothing on her site sends follow-ups on its own. Never say or imply anything sends automatically. When a lead is involved, give her the follow-up message to send herself.",
    "plus": "Her plan is PLUS (automated). If the lesson lists texts the automation sends, tell her what is already sent so she doesn't double text, and help with what to say when someone replies. If it lists none, don't claim anything sends automatically.",
}

@app.before_request
def require_password():
    # Fails closed: with no APP_PASSWORD set, nobody gets in.
    password = os.environ.get("APP_PASSWORD", "")
    given = request.authorization.password if request.authorization else ""
    if not password or not hmac.compare_digest((given or "").encode(), password.encode()):
        return Response("Sign in required", 401, {"WWW-Authenticate": 'Basic realm="Pink Mini Site"'})

def tidy(text):
    # Backstop for the writing rules in instructions.md.
    text = re.sub(r"[ \t]*(\u2014| \u2013 |---?)[ \t]*", ", ", text)
    text = re.sub(r"(\.{3,}|\u2026)(?=\s+\w)", ",", text)
    text = re.sub(r"\.{3,}|\u2026", ".", text)
    return text.replace("**", "")

def read(name):
    with open(os.path.join(app.root_path, name), encoding="utf-8") as f:
        return f.read()

def lesson(magnet, plan):
    parts = re.split(r"(?m)^=== (.+?) ===$", read("lessons.md"))
    blocks = dict(zip(parts[1::2], parts[2::2]))
    return blocks.get(f"{magnet}|{plan}")

# Only these two files are ever served. Never serve the whole folder.
@app.get("/")
def home():
    return send_from_directory(app.root_path, "index.html")

@app.get("/logo.png")
def logo():
    return send_from_directory(app.root_path, "logo.png")

@app.post("/api/ask")
def ask():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Something went wrong. Refresh and try again."), 400
    magnet, plan = str(data.get("magnet")), str(data.get("plan"))
    want = str(data.get("request", "")).strip()[:600]
    if magnet not in MAGNETS or plan not in PLAN_RULES or not want:
        return jsonify(error="Pick your options and tell me what you need."), 400
    if plan == "basic" and magnet in QUIZZES:
        return jsonify(error="Quizzes are part of the Plus plan."), 400
    text = lesson(magnet, plan)
    if not text:
        return jsonify(error="That lesson isn't loaded yet."), 400
    # Earlier turns from this page, so "number 2" means something.
    history = []
    past = data.get("history")
    for turn in (past if isinstance(past, list) else [])[-3:]:
        if isinstance(turn, dict) and turn.get("asked") and turn.get("answer"):
            history += [{"role": "user", "content": str(turn["asked"])[:600]},
                        {"role": "assistant", "content": str(turn["answer"])[:4000]}]
    today = datetime.date.today()
    if used.get(today, 0) >= DAILY_LIMIT:
        return jsonify(error="Daily limit reached. Try again tomorrow."), 429
    used[today] = used.get(today, 0) + 1
    try:
        import anthropic
        msg = anthropic.Anthropic().messages.create(
            model=MODEL, max_tokens=2000,
            system=f"{read('instructions.md')}\n\n{PLAN_RULES[plan]}\n\nLESSON:\n{text}",
            messages=history + [{"role": "user", "content": want}])
        answer = "".join(b.text for b in msg.content if b.type == "text").strip()
        answer = tidy(answer)
    except Exception:
        app.logger.exception("Claude request failed")
        answer = ""
    if not answer:
        return jsonify(error="I couldn't write that just now. Try again in a minute."), 502
    return jsonify(answer=answer)
