import requests


class Notifier:
    def __init__(self, webhook_url):
        self.webhook_url = webhook_url

    def send(self, message):
        if not self.webhook_url:
            return
        try:
            requests.post(self.webhook_url, json={"text": message}, timeout=10)
        except Exception as e:
            print(f"[ERROR] Notify failed: {e}")
