from flask import Flask, send_from_directory

app = Flask(__name__)


# Only these two files are ever served. Never serve the whole folder.
@app.get("/")
def home():
    return send_from_directory(app.root_path, "index.html")


@app.get("/logo.png")
def logo():
    return send_from_directory(app.root_path, "logo.png")
