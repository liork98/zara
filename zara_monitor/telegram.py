import requests


class Telegram:
    def __init__(self, token, chat_id):
        self._url = f"https://api.telegram.org/bot{token}/sendMessage"
        self._chat_id = chat_id

    def send(self, text):
        """Return whether Telegram accepted the message."""
        try:
            response = requests.post(
                self._url, json={"chat_id": self._chat_id, "text": text[:4000]}, timeout=20
            )
        except requests.RequestException as error:
            # The exception text includes the URL, and so the token
            print(f"Telegram request failed: {type(error).__name__}", flush=True)
            return False
        if not response.ok:
            print(f"Telegram rejected the message: HTTP {response.status_code} {response.text[:200]}", flush=True)
        return response.ok


class Console:
    """Used by --dry-run."""

    def send(self, text):
        print(f"[would send]\n{text}\n", flush=True)
        return True
