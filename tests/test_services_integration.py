import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).parents[1]


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ToolLoopServiceFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.ports = {name: port() for name in ("gateway", "catalog", "reservations", "repairs")}
        cls.processes = []
        urls = {name: f"http://127.0.0.1:{value}" for name, value in cls.ports.items()}
        for name in ("catalog", "reservations", "repairs", "gateway"):
            env = os.environ.copy()
            env["PORT"] = str(cls.ports[name])
            env["DATABASE"] = str(Path(cls.temp.name) / f"{name}.sqlite3")
            if name in {"reservations", "repairs"}:
                env["CATALOG_URL"] = urls["catalog"]
            if name == "gateway":
                env.update({"CATALOG_URL": urls["catalog"], "RESERVATIONS_URL": urls["reservations"], "REPAIRS_URL": urls["repairs"]})
            cls.processes.append(subprocess.Popen([sys.executable, "service.py", name], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        cls.base = urls["gateway"]
        deadline = time.time() + 15
        for name in cls.ports:
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(urls[name] + "/health", timeout=.3) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError(f"{name} service did not start")

    @classmethod
    def tearDownClass(cls):
        for process in cls.processes:
            process.terminate()
        for process in cls.processes:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        cls.temp.cleanup()

    def request(self, method, route, payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        request = urllib.request.Request(self.base + route, data=data, method=method,
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read())

    def test_lending_repair_and_status_flow_across_services(self):
        status, tools = self.request("GET", "/api/catalog/tools")
        self.assertEqual(status, 200)
        tool = tools[0]
        start = date.today() + timedelta(days=2)
        end = start + timedelta(days=1)
        booking = {"tool_id": tool["id"], "member_name": "Test member", "start_date": start.isoformat(), "end_date": end.isoformat()}
        status, reservation = self.request("POST", "/api/reservations/reservations", booking)
        self.assertEqual(status, 201)
        overlap = {**booking, "start_date": end.isoformat()}
        self.assertEqual(self.request("POST", "/api/reservations/reservations", overlap)[0], 409)
        status, ticket = self.request("POST", "/api/repairs/repairs", {"tool_id": tool["id"], "issue": "Test repair ticket"})
        self.assertEqual(status, 201)
        self.assertEqual(self.request("GET", "/api/catalog/tools")[1][0]["condition"], "maintenance")
        blocked = {**booking, "start_date": (end + timedelta(days=2)).isoformat(), "end_date": (end + timedelta(days=3)).isoformat()}
        self.assertEqual(self.request("POST", "/api/reservations/reservations", blocked)[0], 409)
        self.assertEqual(self.request("PATCH", f"/api/repairs/repairs/{ticket['id']}", {"status": "resolved"})[0], 200)
        self.assertEqual(self.request("GET", "/api/catalog/tools")[1][0]["condition"], "ready")
        self.assertEqual(self.request("PATCH", f"/api/reservations/reservations/{reservation['id']}", {})[0], 200)


if __name__ == "__main__":
    unittest.main()
