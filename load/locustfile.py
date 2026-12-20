import itertools
import json

import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
import os
from pathlib import Path

from locust import HttpUser, between, events, task

fixtures = itertools.cycle(json.load(open(os.environ["LOAD_ACCOUNTS"])))


class Planner(HttpUser):
    wait_time = between(0.4, 0.8)

    def on_start(self):
        self.fixture = next(fixtures)
        self.client.cookies.set("__Host-session", self.fixture["cookie"], secure=True)
        self.client.headers["X-CSRF-Token"] = self.fixture["csrf"]
        self.client.verify = False
        self.base = "/api/v1/plans/" + self.fixture["plan"]

    @task(4)
    def read_plan(self):
        self.client.get(self.base, name="GET plan")

    @task(1)
    def edit(self):
        data = self.client.get(self.base, name="GET plan for edit")
        if data.ok:
            item = next(
                x for x in data.json()["items"] if x["id"] == self.fixture["item"]
            )
            self.client.patch(
                self.base + "/items/" + item["id"],
                json=dict(
                    version=item["version"],
                    name=item["name"] + "x" if len(item["name"]) < 80 else "Item",
                ),
                name="PATCH item",
            )


@events.spawning_complete.add_listener
def schedule(user_count, **kwargs):
    if user_count == 30 and os.getenv("LOAD_SCHEDULER") == "yes":
        Path(os.environ["DATA_DIR"], "scheduler.start").touch()
