"""Controller transactions in disposable stores with synthetic native identities."""

import copy
import unittest
from unittest.mock import patch

import test_rc3_exchange_review as fixture
from swarm_it import contacts, coordination, exchange, model, quality, reading, runtime
from swarm_it.common import SwarmError, digest
from swarm_it.store import principal
from test_rc3_exchange_review import A, B, C, D, task


class Contacts(unittest.TestCase):
    def setUp(self):
        plan = fixture.plan()
        for item in plan["tasks"]:
            item.pop("peers", None)
        self.case = fixture.ExchangeReview()
        with patch.object(fixture, "plan", return_value=plan):
            self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.call = self.case.invoke

    def read(self):
        return self.case.store.read("sample")

    def test_authorized_read_and_directory_precede_peer_conversation(self):
        with self.case.store.edit("sample", owner=principal("main")) as (s, *_):
            reading.enable(s)
        with self.assertRaises(SwarmError):
            self.call(A, "contacts")
        own = self.call(A, "read", A)["documents"]
        self.assertIn(B, own["subExcel.md"])
        self.assertNotIn(C, own["subExcel.md"])
        self.assertEqual(self.call(A, "contacts")["contacts"], contacts.directory(self.read(), A))
        self.call(A, "report", A, "--current", "private work", "--next", "test", "--share", "shared cents")
        for key in (B, C, D):
            docs = self.call(key, "read", key)["documents"]
            self.assertEqual("shared cents" in docs["findings.md"], key == B)
            self.assertNotIn("private work", str(docs))
        self.call(A, "send", A, B, "confirm cents")
        with self.assertRaises(SwarmError):
            self.call(B, "receipt", "M1", "--accept", "stale read")
        self.call(B, "read", B, "--delta")
        self.call(B, "receipt", "M1", "--accept", "cents confirmed")

    def test_share_is_bound_to_recipient_round_even_after_sender_submits(self):
        with self.case.store.edit("sample", owner=principal("main")) as (s, *_):
            reading.enable(s)
        for actor in (A, B):
            self.call(actor, "read", actor)
        self.call(A, "report", A, "--current", "check", "--next", "finish", "--share", "cents only")
        self.case.submit(A)
        with self.assertRaises(SwarmError):
            self.call(B, "contacts")
        self.assertIn("cents only", self.call(B, "read", B, "--delta")["documents"]["findings.md"])
        self.assertNotIn("cents only", str(self.call(C, "read", C)["documents"]))

    def test_directory_uses_only_public_fields_and_never_counts_as_a_message(self):
        s = self.read()
        model.report(s, B, "private", "private", blocker="private", evidence="private")
        model.lookup(s, B)["title"] = "private"
        original = copy.deepcopy(s)
        self.assertEqual(contacts.directory(s, A), [dict(key=B, task="UI", title="UI", status="blocked")])
        view = coordination.analyze(s)
        self.assertEqual(view["peers"], [dict(left=A, right=B, active=True, automatic=True)])
        self.assertFalse(view["edges"])
        self.assertEqual(view["counts"]["peer"], 0)
        self.assertEqual(runtime.public_state(copy.deepcopy(s))["coordination"]["peers"], view["peers"])
        self.assertEqual(s, original)
        self.case.submit(A)
        self.case.submit(B)
        self.assertFalse(self.read().get("messages"))

    def test_unscheduled_direct_contact_reply_and_file_receipt(self):
        with self.assertRaises(SwarmError):
            self.call(C, "send", A, B, "impersonation")
        self.call(A, "send", A, B, "clarify units")
        view = coordination.analyze(self.read())
        self.assertEqual(view["counts"]["peer"], 1)
        self.assertEqual([(a["actor"], a["kind"]) for a in view["actions"]], [(B, "receipt")])
        self.assertFalse(self.call(C, "inbox", "--all")["messages"])
        self.call(B, "receipt", "M1", "--accept", "checked")
        self.call(B, "send", B, A, "integer cents", "--reply-to", "M1")
        self.call(A, "receipt", "M2", "--accept", "verified")
        mid = self.case.handoff(["answer.txt"])
        with self.assertRaises(SwarmError):
            self.case.submit(A)
        with self.assertRaises(SwarmError):
            self.call(B, "receipt", mid, "--accept", "wrong digest", "--sha256", digest(B))
        self.call(B, "receipt", mid, "--accept", "verified units", "--sha256", digest(A))
        self.case.submit(A)
        view = coordination.analyze(self.read())
        self.assertFalse(view["peers"])
        self.assertEqual(view["counts"]["peer"], 3)
        self.assertEqual([e["id"] for e in view["edges"] if e["kind"] == "handoff"], [mid])
        self.assertEqual(view["edges"][-1]["status"], "accepted")

    def test_rejected_autonomous_handoff_requires_correction_and_fresh_receipt(self):
        old = self.case.handoff(["answer.txt"])
        self.case.reject_and_correct(old)
        self.assertEqual(contacts.directory(self.read(), B)[0]["status"], "correcting")
        with self.assertRaises(SwarmError):
            self.case.handoff(["answer.txt"], "--replace", old)
        self.case.write(A, "answer.txt", "200 cents")
        new = self.case.handoff(["answer.txt"], "--replace", old)
        self.call(B, "receipt", new, "--accept", "checked cents", "--sha256", digest("200 cents"))
        self.assertEqual([m["status"] for m in exchange.messages(self.read())], ["closed", "accepted"])
        self.case.submit(A)
        self.call("main", "review", A, "pass", "--evidence", "verified 200 integer cents")
        self.assertEqual(coordination.analyze(self.read())["corrections"][0]["status"], "passed")

    def test_automatic_route_stopped_after_send_becomes_one_owner_check(self):
        self.call(A, "send", A, B, "clarify units")
        with self.case.store.edit("sample", owner=principal("main")) as (s, *_):
            model.lookup(s, A)["host_stopped"] = "synthetic stop"
        view = coordination.analyze(self.read())
        self.assertFalse(view["peers"])
        self.assertEqual([(a["actor"], a["kind"]) for a in view["actions"]], [("main", "stop")])
        with self.assertRaises(SwarmError):
            self.call(B, "receipt", "M1", "--accept", "stale")

    def test_former_competitors_and_mergers_cannot_bridge_other_assignments(self):
        s = self.read()
        for key in (C, D, None, "main", "unknown"):
            self.assertEqual(contacts.directory(s, key), [])
        for sender, recipient in ((A, C), (C, B), (C, D)):
            with self.assertRaises(SwarmError):
                self.call(sender, "send", sender, recipient, "draft")
        model.lookup(s, D)["status"] = "superseded"
        self.assertFalse(contacts.directory(s, C))  # Still a multi-variant task in the plan.
        old = model.lookup(s, C)
        old["status"] = "superseded"
        current = model.lookup(s, B)
        current.update(agent=old["agent"], subject=old["subject"])
        self.assertFalse(contacts.directory(s, A))
        self.assertFalse(runtime.public_state(copy.deepcopy(s))["coordination"]["peers"])
        current["agent"] = "changed alias"
        self.assertFalse(contacts.directory(s, A))
        current["subject"] = principal("new worker")
        self.assertTrue(contacts.directory(s, A))
        for field in ("sources", "previous_sources"):
            current[field] = [C, D]
            self.assertFalse(contacts.directory(s, A))
            current.pop(field)

    def test_ineligible_endpoints_are_filtered_in_both_directions(self):
        for changes in (
            dict(host_stopped="stopped"),
            dict(invalid_source=C),
            dict(version="V0"),
            dict(local=True),
            dict(agent=None),
            dict(subject=None),
            dict(subject=principal(A)),
            dict(status="reserved"),
            dict(status="submitted"),
            dict(status="paused"),
        ):
            with self.subTest(changes=changes):
                s = self.read()
                model.lookup(s, B).update(changes)
                self.assertFalse(contacts.directory(s, A))
                self.assertFalse(contacts.allowed(s, B, A))
        s = self.read()
        model.pause(s, "check")
        self.assertFalse(contacts.directory(s, A))
        for key in (A, B, C, D):
            model.report(s, key, "held", "resume", hold=True)
        model.resume(s, "checked")
        self.assertTrue(contacts.allowed(s, A, B))

    def test_retired_addresses_do_not_follow_retry(self):
        self.call(A, "send", A, B, "old message")
        self.call("main", "stop", B, "--reason", "stopped")
        with self.case.store.edit("sample", owner=principal("main")) as (s, *_):
            new = quality.retry(s, B, "new address")
            model.reserve(s, 1)
            model.start(s, new["key"], "new worker", principal("new"))
        self.assertEqual(contacts.directory(self.read(), A)[0]["key"], new["key"])
        self.assertFalse(self.call("new", "inbox", "--all")["messages"])
        with self.assertRaises(SwarmError):
            self.call(A, "send", A, B, "old address")
        with self.assertRaises(SwarmError):
            self.call(B, "send", new["key"], A, "retired subject")
        with self.assertRaises(SwarmError):
            self.call("new", "receipt", "M1", "--accept", "not mine")
        self.call("main", "disposition", "M1", "--evidence", "no input consumed")
        self.call(A, "send", A, new["key"], "new message")
        self.assertEqual([m["id"] for m in self.call("new", "inbox")["messages"]], ["M2"])

    def test_only_related_tasks_and_no_direct_or_transitive_dependency(self):
        plan = fixture.plan()
        plan["requirements"].append(dict(id="R2", text="Other", acceptance="Other"))
        plan["tasks"] = [
            task("API", peers=["Explicit"]),
            task("Peer", requirements=["R2"]),
            task("Explicit", requirements=["R2"], peers=["API"]),
            task("Unrelated", requirements=["R2"]),
            task("Consumer", depends=["API", "Peer"]),
            task("Sibling", depends=["Peer"], requirements=["R2"]),
            task("Final", depends=["Consumer"]),
        ]
        s = model.initial("sample", plan, 8)
        s.update(phase="active", confirmed=True)
        # Force simultaneous activity to exercise the dependency guard even
        # where a valid dispatch would already require a selected upstream.
        for row in s["rows"]:
            row["status"] = "reserved"
            model.start(s, row["key"], "agent " + row["key"], principal(row["key"]))
        self.assertEqual({p["task"] for p in contacts.directory(s, A)}, {"Explicit", "Peer"})
        directories = contacts.directories(s)
        for row in s["rows"]:
            self.assertEqual(directories.get(row["key"], []), contacts.directory(s, row["key"]))
        self.assertTrue(contacts.allowed(s, "Consumer-X-1", "Sibling-X-1"))
        for key in ("Consumer-X-1", "Final-X-1", "Unrelated-X-1"):
            self.assertFalse(contacts.allowed(s, key, A))
            self.assertFalse(contacts.allowed(s, A, key))
