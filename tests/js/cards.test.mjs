// Unit tests for how a ticket card words the email outcome (frontend/js/cards.js), pass 6 Stage 3.
// Run: node --test "tests/js/*.test.mjs"   (also run by pytest through tests/test_frontend_js.py)
//
// The card shows the server's statuses only: "Sent" or "Notified" appear only when the server
// recorded "sent", which it does only when Gmail returned a message ID (tests/test_gmail_notifications.py).

import assert from "node:assert/strict";
import test from "node:test";

import { emailStatusText } from "../../frontend/js/cards.js";

test("the student's confirmation email, for each status the server records", () => {
  assert.equal(emailStatusText("sent"), "Sent");
  assert.equal(emailStatusText("not_configured"), "Not sent (email isn't set up)");
  assert.equal(emailStatusText("failed"), "Not sent (email error)");
  assert.equal(emailStatusText("unconfirmed"), "Not confirmed");
  assert.equal(emailStatusText("sending"), "Being sent");
});

test("the administrator's notification", () => {
  assert.equal(emailStatusText("sent", "admin"), "Notified by email");
  assert.equal(emailStatusText("not_configured", "admin"), "Not notified (email isn't set up)");
  assert.equal(emailStatusText("failed", "admin"), "Not notified (email error)");
});

test("no status (an older ticket, or the agent's status lookup) shows no row", () => {
  assert.equal(emailStatusText(undefined), "");
  assert.equal(emailStatusText(null, "admin"), "");
});
