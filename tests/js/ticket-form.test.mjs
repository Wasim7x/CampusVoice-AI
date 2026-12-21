// Unit tests for the ticket form's checks (frontend/js/ticket-form.js).
// Run: node --test "tests/js/*.test.mjs"   (also run by pytest through tests/test_frontend_js.py)
//
// The checks mirror the server's rules (backend/app/schemas/ticket.py) so a mistake shows at once
// under its field; the server still decides (tests/test_ticket_form.py covers its side).

import assert from "node:assert/strict";
import { test } from "node:test";

import { fieldErrors, prefillValues, validateTicketForm } from "../../frontend/js/ticket-form.js";

const VALID = {
  student_name: "Priya Sharma",
  email: "priya.sharma@example.com",
  category: "documents",
  description: "My marksheet upload keeps failing on the portal.",
};

test("a complete form passes and is cleaned the way the server stores it", () => {
  const { values, errors } = validateTicketForm({
    ...VALID, student_name: "  Priya   Sharma ", email: " Priya.Sharma@Example.COM ", description: "  My marksheet upload keeps failing.  ",
  });
  assert.deepEqual(errors, {});
  assert.deepEqual(values, {
    student_name: "Priya Sharma", email: "priya.sharma@example.com", category: "documents",
    description: "My marksheet upload keeps failing.",
  });
});

test("an empty form names every required field", () => {
  const { errors } = validateTicketForm({});
  assert.deepEqual(Object.keys(errors).sort(), ["category", "description", "email", "student_name"]);
  assert.equal(errors.student_name, "Please enter your full name.");
  assert.equal(errors.email, "Please enter your email address.");
  assert.equal(errors.category, "Please choose a category.");
  assert.equal(errors.description, "Please describe the issue.");
});

test("names: 2-100 characters with letters (Hindi letters count)", () => {
  assert.match(validateTicketForm({ ...VALID, student_name: "A" }).errors.student_name, /between 2 and 100/);
  assert.match(validateTicketForm({ ...VALID, student_name: "x".repeat(101) }).errors.student_name, /between 2 and 100/);
  assert.equal(validateTicketForm({ ...VALID, student_name: "12345" }).errors.student_name, "Name must contain letters.");
  assert.equal(validateTicketForm({ ...VALID, student_name: "राहुल वर्मा" }).errors.student_name, undefined);
});

test("emails must look like an address", () => {
  for (const email of ["priya.example.com", "priya@", "@example.com", "priya@example", "pri ya@example.com", "priya@@example.com", "priya..s@example.com"]) {
    assert.match(validateTicketForm({ ...VALID, email }).errors.email ?? "", /valid email/, email);
  }
  for (const email of ["priya+placements@college.edu.in", "p_7@demo-college.ac.in"]) {
    assert.equal(validateTicketForm({ ...VALID, email }).errors.email, undefined, email);
  }
});

test("only the five categories are accepted", () => {
  for (const category of ["placement_registration", "eligibility", "documents", "technical", "other"]) {
    assert.equal(validateTicketForm({ ...VALID, category }).errors.category, undefined, category);
  }
  assert.equal(validateTicketForm({ ...VALID, category: "billing" }).errors.category, "Please choose one of the listed categories.");
});

test("descriptions: 10-1000 characters after trimming", () => {
  assert.match(validateTicketForm({ ...VALID, description: "  too short " }).errors.description, /at least 10 characters/);
  assert.match(validateTicketForm({ ...VALID, description: "x".repeat(1001) }).errors.description, /maximum 1000/);
  assert.equal(validateTicketForm({ ...VALID, description: "x".repeat(1000) }).errors.description, undefined);
});

test("the server's 422 details land under their fields; anything else under the form", () => {
  assert.deepEqual(fieldErrors([
    { field: "email", issue: "Enter a valid email address." },
    { field: "email", issue: "a second problem is not shown" },
    { field: "status", issue: "Extra inputs are not permitted." },
  ]), { email: "Enter a valid email address.", form: "Extra inputs are not permitted." });
  assert.deepEqual(fieldErrors(undefined), {});
});

test("prefilled details keep only known, non-empty fields and real categories", () => {
  assert.deepEqual(prefillValues({ student_name: "Priya", email: "", category: "documents", extra: "x" }),
    { student_name: "Priya", category: "documents" });
  assert.deepEqual(prefillValues({ category: "billing", description: null }), {});
  assert.deepEqual(prefillValues(null), {});
});
