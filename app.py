import os, datetime, re, time, json, urllib.request, urllib.parse
from html import escape
from flask import Flask, request, send_from_directory, jsonify, session, redirect
from itsdangerous import URLSafeTimedSerializer, BadData

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 60_000
MODEL = "claude-sonnet-5-5"
DAILY_LIMIT = 200          # everyone together
MEMBER_DAILY_LIMIT = 30    # one member
used = {}

GHL = "https://services.leadconnectorhq.com"
TAGS = {"plus": "pink mini member - plus", "basic": "pink mini member - basic"}
LINK_MINUTES = 15
plans = {}       # email -> (checked_at, plan, contact_id)
link_times = {}  # email -> times we sent a sign-in link

SECRET = os.environ.get("SESSION_SECRET", "")
if len(SECRET) < 32:
    SECRET = ""  # Too short or missing: nobody can sign in.
app.secret_key = SECRET or os.urandom(32)
app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE="Lax",
                  PERMANENT_SESSION_LIFETIME=datetime.timedelta(days=30))

QUIZZES = {"signature-glow", "coverage", "leadership"}
MAGNETS = {"general", "glow-up", "busy-momma", "postpartum", "mistakes",
           "skin-analyzer", "signature-glow", "coverage",
           "makeup-drawer", "free-samples", "birthday-club", "mascara-club", "lip-kit",
           "color-mistakes", "color-tired", "ai-foundation", "bridal", "win-100", "leadership"}
PLAN_RULES = {
    "basic": "Her plan is BASIC. Nothing on her site sends follow-ups on its own. Never say or imply anything sends automatically. When a lead is involved, give her the follow-up message to send herself.",
    "plus": "Her plan is PLUS (automated). If the lesson lists texts the automation sends, tell her what is already sent so she doesn't double text, and help with what to say when someone replies. If it lists none, don't claim anything sends automatically.",
}

def signer():
    return URLSafeTimedSerializer(app.secret_key, salt="signin")

def ghl(method, path, body=None):
    req = urllib.request.Request(
        GHL + path, method=method,
        data=json.dumps(body).encode() if body else None,
        headers={"Authorization": "Bearer " + os.environ.get("GHL_TOKEN", ""),
                 "Version": "v3", "Content-Type": "application/json",
                 "Accept": "application/json", "User-Agent": "pms-member-app"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)

def find_contact(email):
    query = urllib.parse.urlencode(
        {"locationId": os.environ.get("GHL_LOCATION_ID", ""), "email": email})
    data = ghl("GET", "/contacts/search/duplicate?" + query)
    contact = (data.get("contact", data) if isinstance(data, dict) else None) or {}
    return contact if str(contact.get("email", "")).lower() == email else {}

def full_name(contact):
    name = " ".join(str(contact.get(k) or "") for k in ("firstName", "lastName")).strip()
    return " ".join((name or str(contact.get("name") or "")).split())[:80]

def lookup(email, max_age=300):
    """Returns (plan, contact_id). plan is None if she is not a current member."""
    hit = plans.get(email)
    if hit and time.time() - hit[0] < max_age:
        return hit[1], hit[2]
    contact = find_contact(email)
    tags = {str(x).strip().lower() for x in contact.get("tags") or []}
    plan = next((p for p, tag in TAGS.items() if tag in tags), None)
    plans[email] = (time.time(), plan, contact.get("id"))
    return plan, contact.get("id")

def member():
    """(email, plan) for a signed-in current member, otherwise (None, None)."""
    email = session.get("email")
    if not SECRET or not email:
        return None, None
    try:
        plan = lookup(email)[0]
    except Exception:
        app.logger.exception("Member check failed")
        return None, None
    return (email, plan) if plan else (None, None)

def page(body):
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
<meta name="referrer" content="no-referrer"><title>Pink Mini Site</title>
<style>body{{margin:0;background:#f3e3ea;color:#271a12;font:17px/1.5 Georgia,serif}}
main{{max-width:400px;margin:auto;padding:40px 18px;text-align:center}}img{{width:190px}}
input,button{{box-sizing:border-box;width:100%;padding:12px;border-radius:10px;font:inherit;margin-top:10px}}
input{{border:1px solid #f4d0da;background:#fff}}button{{border:0;background:#d19ca9;font-weight:600}}</style>
</head><body><main><img src="/logo.png" alt="Pink Mini Site">{body}</main></body></html>"""

LOGIN_FORM = """<p>Enter your email and we'll send you a sign-in link.</p>
<form method="post" action="/request-link"><input type="email" name="email" required
placeholder="Your email" autocomplete="email"><button>Email me a link</button></form>"""

def may_send(email):
    now = time.time()
    recent = [x for x in link_times.get(email, []) if now - x < 3600]
    total = sum(1 for times in link_times.values() for x in times if now - x < 86400)
    if (recent and now - recent[-1] < 60) or len(recent) >= 5 or total >= 200:
        return False
    link_times[email] = recent + [now]
    return True

@app.post("/request-link")
def request_link():
    email = request.form.get("email", "").strip().lower()[:200]
    # Never trust the Host header. APP_URL is the custom domain, once there is one.
    base = (os.environ.get("APP_URL") or os.environ.get("RENDER_EXTERNAL_URL", "")).strip().rstrip("/")
    if SECRET and base and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) and may_send(email):
        try:
            plan, contact_id = lookup(email, max_age=0)
            if plan:
                link = f"{base}/signin?t={signer().dumps(email)}"
                ghl("POST", "/conversations/messages", {
                    "type": "Email", "contactId": contact_id, "status": "pending",
                    "subject": "Your Pink Mini Site sign-in link",
                    "html": f'<p>Here is your sign-in link. It works for {LINK_MINUTES} minutes.</p>'
                            f'<p><a href="{escape(link)}">Sign in</a></p>'
                            "<p>If you didn't ask for this, you can ignore it.</p>"})
        except Exception:
            app.logger.exception("Sign-in email failed")
    # Same answer either way, so nobody can find out who is a member.
    return page("<p>If that email is on a current membership, a link is on its way. "
                "Check your inbox and spam folder.</p>")

@app.route("/signin", methods=["GET", "POST"])
def signin():
    token = request.values.get("t", "")
    try:
        email = signer().loads(token, max_age=LINK_MINUTES * 60)
        if not SECRET:
            raise BadData("not set up")
    except BadData:
        return page("<p>That link has expired. Ask for a new one.</p>" + LOGIN_FORM)
    if request.method == "GET":
        return page(f'<form method="post"><input type="hidden" name="t" value="{escape(token)}">'
                    "<button>Sign in</button></form>")
    session.clear()
    session.permanent = True
    session["email"] = email
    return redirect("/")

@app.get("/signout")
def signout():
    session.clear()
    return redirect("/")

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
    email, plan = member()
    if not email:
        return page(LOGIN_FORM)
    return read("index.html").replace("__PLAN__", plan)

@app.get("/logo.png")
def logo():
    return send_from_directory(app.root_path, "logo.png")

@app.post("/api/help")
def get_help():
    email, plan = member()
    if not email:
        return jsonify(error="Please refresh and sign in again."), 401
    data = request.get_json(silent=True)
    text = str(data.get("message", "")).strip()[:2000] if isinstance(data, dict) else ""
    if not text:
        return jsonify(error="Type your question first."), 400
    question = data.get("kind") == "question"  # from the Events tab
    today = datetime.date.today()
    if used.get(("help", today, email), 0) >= 5:
        return jsonify(error="We've got your messages. We'll be in touch soon."), 429
    try:
        support = os.environ.get("SUPPORT_EMAIL", "").strip().lower()
        contact = find_contact(support) if support else {}
        if not contact:
            raise RuntimeError("SUPPORT_EMAIL is not a contact in this sub-account")
        name = full_name(find_contact(email)) or "Name not on file"
        ghl("POST", "/conversations/messages", {
            "type": "Email", "contactId": contact["id"], "status": "pending",
            "subject": f"Pink Mini Sites {'Q&A question' if question else 'help'} ({plan.title()}): {name}",
            "html": f"<p><b>From:</b> {escape(name)}<br><b>Email:</b> {escape(email)}<br><b>Plan:</b> {plan.title()}</p>"
                    f"<p>{escape(text).replace(chr(10), '<br>')}</p>"
                    "<p>Reply to the member at the email above, not to this message.</p>"})
    except Exception:
        app.logger.exception("Help request failed")
        return jsonify(error="That didn't send. Please try again in a minute."), 502
    used[("help", today, email)] = used.get(("help", today, email), 0) + 1
    return jsonify(ok="Sent! Watch for it at a Wednesday Q&A." if question else "Sent! We'll reply to your email.")

# A link that closes a message hurts text and email delivery.
ENDS_WITH_LINK = re.compile(r"(\[[^\]\n]*link\]|https?://\S+)[^\w\n]*(\n\s*\n|\Z)", re.I)

def check(draft, stop_reason, wants_posts):
    if stop_reason == "max_tokens" or not draft:
        return "cut off"
    if wants_posts and not re.search(r"(?m)^\s*(Option\s*)?3\b", draft):
        return "has fewer than 3 posts"
    if ENDS_WITH_LINK.search(draft):
        return "ends a message with a link"
    return ""

@app.post("/api/ask")
def ask():
    email, plan = member()
    if not email:
        return jsonify(error="Please refresh and sign in again."), 401
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Something went wrong. Refresh and try again."), 400
    magnet = str(data.get("magnet"))
    want = str(data.get("request", "")).strip()[:600]
    if magnet not in MAGNETS or not want:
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
                        {"role": "assistant", "content": str(turn["answer"])[:8000]}]
    today = datetime.date.today()
    if used.get(today, 0) >= DAILY_LIMIT or used.get((today, email), 0) >= MEMBER_DAILY_LIMIT:
        return jsonify(error="Daily limit reached. Try again tomorrow."), 429
    used[today] = used.get(today, 0) + 1
    used[(today, email)] = used.get((today, email), 0) + 1
    # Long lessons have their own sample posts, so repeat the format last.
    ask_now = want
    if not history and re.search(r"\b(posts?|captions?|reels?)\b", want, re.I):
        ask_now += ("\n\n(Give 3 different post options, numbered, each with its hook style and comment word. "
                    "Write new ones, don't copy a sample from the lesson. Then ask which one I like and end with one Tip: line.)")
    wants_posts = ask_now != want
    answer = ""
    try:
        import anthropic
        for attempt in range(2):
            msg = anthropic.Anthropic().messages.create(
                model=MODEL, max_tokens=8000,  # includes the model's thinking
                system=f"{read('instructions.md')}\n\n{PLAN_RULES[plan]}\n\nLESSON:\n{text}",
                messages=history + [{"role": "user", "content": ask_now}])
            draft = tidy("".join(b.text for b in msg.content if b.type == "text").strip())
            problem = check(draft, getattr(msg, "stop_reason", None), wants_posts)
            if problem != "cut off":
                answer = draft  # never show a half-finished reply
            if not problem:
                break
            app.logger.warning("Reply %s (try %s)", problem, attempt + 1)
    except Exception:
        app.logger.exception("Claude request failed")
    if not answer:
        return jsonify(error="I couldn't write that just now. Try again in a minute."), 502
    return jsonify(answer=answer)
