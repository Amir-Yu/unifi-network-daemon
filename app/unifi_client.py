import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def parse_verify(value):
    """UNIFI_VERIFY_TLS: "true", "false" (default: UniFi ships a self-signed
    certificate) or a path to a CA bundle / the controller's certificate."""
    text = (value or "false").strip()
    if text.lower() in ("false", "0", "no", ""):
        return False
    if text.lower() in ("true", "1", "yes"):
        return True
    return text


class UnifiClient:
    def __init__(self, base_url, token, site="default", verify=False):
        # verify: True, False, or the path of a CA bundle / the controller's
        # own certificate (see parse_verify).
        self.base_url = base_url.rstrip("/")
        self.site = site
        self.verify = verify
        self.headers = {
            "X-API-KEY": token,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _stat_url(self):
        return f"{self.base_url}/proxy/network/api/s/{self.site}/stat/sta"

    def _cmd_url(self):
        return f"{self.base_url}/proxy/network/api/s/{self.site}/cmd/stamgr"

    def get_clients(self):
        clients, _ = self.get_clients_checked()
        return clients

    def get_clients_checked(self):
        """Return (clients, ok). ok=False means the fetch failed, which is
        not the same as "no clients online" — callers that infer presence
        must not treat a failure as everyone disconnecting."""
        try:
            resp = requests.get(
                self._stat_url(), headers=self.headers, verify=self.verify, timeout=10
            )
            resp.raise_for_status()
            return resp.json().get("data", []), True
        except Exception as e:
            print(f"[ERROR] Failed to fetch network clients: {e}")
            return [], False

    def get_blocked_checked(self):
        """Return (blocked clients, ok) from UniFi, online or not.

        `stat/alluser` filtered to `type: blocked` (measured light: under a
        second, blocked rows only). Never the full `rest/user` list, which
        stalls the controller. MACs come back lowercase.
        """
        # Deliberately no `within`: this exact body was measured on the UDR7
        # (2026-12-08) and returned all 18 blocked devices, long-offline ones
        # included. A `within` window could drop old blocks, and a missing row
        # reads as "unblocked by hand in UniFi". The Blocked extension's
        # `_missing_upstream` only releases on a successful, non-empty list,
        # so a short or failed answer never releases every daemon block.
        url = f"{self.base_url}/proxy/network/api/s/{self.site}/stat/alluser"
        try:
            resp = requests.post(
                url,
                json={"type": "blocked", "conn": "all"},
                headers=self.headers,
                verify=self.verify,
                timeout=60,
            )
            resp.raise_for_status()
            body = resp.json()
            # A 200 can still carry an error: an empty list from it would
            # look like "nothing is blocked" and release every daemon block.
            rc = (body.get("meta") or {}).get("rc", "ok")
            rows = body.get("data")
            if rc != "ok" or not isinstance(rows, list):
                raise ValueError(f"unexpected response (rc={rc!r})")
        except Exception as e:
            print(f"[ERROR] Failed to fetch blocked clients: {e}")
            return [], False
        return [
            {**r, "mac": str(r.get("mac") or "").lower()}
            for r in rows
            if isinstance(r, dict) and r.get("blocked")
        ], True

    def _stat_checked(self, endpoint):
        """(rows, ok) from a read-only `stat/<endpoint>`; an error body is a
        failure, not an empty list."""
        url = f"{self.base_url}/proxy/network/api/s/{self.site}/stat/{endpoint}"
        try:
            resp = requests.get(
                url, headers=self.headers, verify=self.verify, timeout=45
            )
            resp.raise_for_status()
            body = resp.json()
            rc = (body.get("meta") or {}).get("rc", "ok")
            rows = body.get("data")
            if rc != "ok" or not isinstance(rows, list):
                raise ValueError(f"unexpected response (rc={rc!r})")
        except Exception as e:
            print(f"[ERROR] Failed to fetch stat/{endpoint}: {e}")
            return [], False
        return rows, True

    def get_devices_checked(self):
        """(devices, ok) from `stat/device`: ~0.5s / 125 KB measured."""
        return self._stat_checked("device")

    def get_health_checked(self):
        """(subsystems, ok) from `stat/health`: ~0.6s measured."""
        return self._stat_checked("health")

    def _cmd(self, cmd, mac, payload=None):
        try:
            resp = requests.post(
                self._cmd_url(),
                json=payload or {"cmd": cmd, "mac": mac.lower()},
                headers=self.headers,
                verify=self.verify,
                timeout=10,
            )
            return resp.status_code == 200
        except Exception as e:
            print(f"[ERROR] Command {cmd} failed for {mac}: {e}")
            return False

    def block(self, mac):
        return self._cmd("block-sta", mac)

    def unblock(self, mac):
        return self._cmd("unblock-sta", mac)

    def kick(self, mac):
        return self._cmd("kick-sta", mac)

    def forget(self, mac):
        """Delete the client's record (history, alias) from the controller,
        like "Forget" in the UI. It reappears only if the device reconnects."""
        return self._cmd(
            "forget-sta", mac, {"cmd": "forget-sta", "macs": [mac.lower()]}
        )

    def rename(self, user_id, name):
        """Set (or, with "", clear) the client's alias in UniFi. The controller
        is slow, so a timed-out write may still land: callers say "try again"."""
        url = f"{self.base_url}/proxy/network/api/s/{self.site}/rest/user/{user_id}"
        try:
            resp = requests.put(
                url,
                json={"name": name},
                headers=self.headers,
                verify=self.verify,
                timeout=30,
            )
            return resp.status_code == 200
        except Exception as e:
            print(f"[ERROR] Rename failed for {user_id}: {e}")
            return False
