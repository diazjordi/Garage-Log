"""Optional ntfy-style push notifications for due and overdue items."""
import urllib.request

from . import db, logic


def send(url, messages, title="GarageLog"):
    """POST the messages as one plain-text notification (ntfy, Gotify-compatible webhooks, etc.)."""
    if not messages:
        return False
    req = urllib.request.Request(url, data="\n".join(messages).encode(),
                                 headers={"Title": title}, method="POST")
    urllib.request.urlopen(req, timeout=10).close()
    return True


def run_once(url):
    conn = db.connect()
    try:
        return send(url, logic.due_messages(conn))
    finally:
        conn.close()
