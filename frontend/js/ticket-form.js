// The support ticket form: fill in -> review -> submit (or edit, or cancel).
//
// It is the second way to raise a ticket, next to answering Mira's questions one at a time. Both
// end in the same place: the form posts to POST /api/tickets, the endpoint and TicketService the
// rest of the app uses, so the server applies the same rules, duplicate protection and ticket IDs.
//
// The checks here mirror the server's (backend/app/schemas/ticket.py) only so mistakes show at
// once, under the field. The server decides: anything it refuses comes back as a 422 whose
// details are shown under the same fields.
//
// validateTicketForm() and fieldErrors() are pure (unit-tested in tests/js); TicketFormDialog
// drives the <dialog id="ticket-form-dialog"> in index.html. Text is set with textContent only.

import { CATEGORY_LABELS } from "./cards.js";

export const NAME_MIN = 2;
export const NAME_MAX = 100;
export const EMAIL_MAX = 254;
export const DESCRIPTION_MIN = 10;
export const DESCRIPTION_MAX = 1000;
export const FIELDS = ["student_name", "email", "category", "description"];

// A practical check of the address's shape; the server's email validator has the last word.
const EMAIL_SHAPE = /^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$/;
const LETTER = /\p{L}/u;

/**
 * Clean and check the form's values. Returns { values, errors }: `values` as they will be sent
 * (spaces tidied, email lowercased), `errors` one message per invalid field ({} when all is well).
 */
export function validateTicketForm(raw = {}) {
  const values = {
    student_name: String(raw.student_name ?? "").replace(/\s+/g, " ").trim(),
    email: String(raw.email ?? "").trim().toLowerCase(),
    category: String(raw.category ?? "").trim(),
    description: String(raw.description ?? "").trim(),
  };
  const errors = {};

  if (!values.student_name) errors.student_name = "Please enter your full name.";
  else if (values.student_name.length < NAME_MIN || values.student_name.length > NAME_MAX) {
    errors.student_name = `Name must be between ${NAME_MIN} and ${NAME_MAX} characters.`;
  } else if (!LETTER.test(values.student_name)) errors.student_name = "Name must contain letters.";

  if (!values.email) errors.email = "Please enter your email address.";
  else if (values.email.length > EMAIL_MAX || !EMAIL_SHAPE.test(values.email) || values.email.includes("..")) {
    errors.email = "Please enter a valid email address, like name@example.com.";
  }

  if (!values.category) errors.category = "Please choose a category.";
  else if (!Object.hasOwn(CATEGORY_LABELS, values.category)) errors.category = "Please choose one of the listed categories.";

  if (!values.description) errors.description = "Please describe the issue.";
  else if (values.description.length < DESCRIPTION_MIN) {
    errors.description = `Please describe the issue in a little more detail (at least ${DESCRIPTION_MIN} characters).`;
  } else if (values.description.length > DESCRIPTION_MAX) {
    errors.description = `Description is too long (maximum ${DESCRIPTION_MAX} characters).`;
  }
  return { values, errors };
}

/**
 * The server's 422 details ([{ field, issue }]) as { field: message } for the form's fields.
 * A problem with no matching field is returned under "form" (shown above the buttons).
 */
export function fieldErrors(details = []) {
  const errors = {};
  for (const { field, issue } of Array.isArray(details) ? details : []) {
    const key = FIELDS.includes(field) ? field : "form";
    if (!errors[key]) errors[key] = issue || "Please check this field.";
  }
  return errors;
}

/** The details a conversation already collected, cleaned for the form (unknown keys ignored). */
export function prefillValues(prefill = {}) {
  const values = {};
  for (const field of FIELDS) {
    const value = prefill?.[field];
    if (typeof value === "string" && value.trim()) values[field] = value;
  }
  if (values.category && !Object.hasOwn(CATEGORY_LABELS, values.category)) delete values.category;
  return values;
}

/**
 * The form dialog. open() shows it; it ends in exactly one call of onDone:
 *   { status: "created", ticket }  after the server created (or returned the duplicate of) a ticket
 *   { status: "cancelled" }        Cancel, Escape, or closing it before submitting
 */
export class TicketFormDialog {
  /**
   * @param {HTMLDialogElement} dialog
   * @param {{ submit: (values: object) => Promise<object> }} deps  submit rejects with an ApiError
   */
  constructor(dialog, deps) {
    this.dialog = dialog;
    this.deps = deps;
    this.form = dialog.querySelector("form");
    this.inputs = Object.fromEntries(FIELDS.map((field) => [field, this.form.elements.namedItem(field)]));
    this.parts = {
      edit: dialog.querySelector("[data-step='edit']"),
      review: dialog.querySelector("[data-step='review']"),
      summary: dialog.querySelector("[data-summary]"),
      status: dialog.querySelector("[data-form-status]"),
      counter: dialog.querySelector("[data-counter]"),
      reviewButton: dialog.querySelector("[data-action='review']"),
      submitButton: dialog.querySelector("[data-action='submit']"),
      editButton: dialog.querySelector("[data-action='edit']"),
      cancelButton: dialog.querySelector("[data-action='cancel']"),
    };
    this.step = "closed"; // closed | edit | review | sending
    this.onDone = null;
    this.values = null;

    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (this.step === "edit") this.review();
      else if (this.step === "review") this.submit();
    });
    this.parts.editButton.addEventListener("click", () => this.showStep("edit"));
    this.parts.cancelButton.addEventListener("click", () => this.finish({ status: "cancelled" }));
    // Escape: the same as Cancel, except while the ticket is being sent (its result must arrive).
    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      if (this.step !== "sending") this.finish({ status: "cancelled" });
    });
    this.inputs.description.addEventListener("input", () => this.updateCounter());
    for (const field of FIELDS) {
      const clear = () => this.setError(field, "");
      this.inputs[field].addEventListener("input", clear);
      this.inputs[field].addEventListener("change", clear);
    }
  }

  get isOpen() {
    return this.step !== "closed";
  }

  open({ prefill = {}, onDone } = {}) {
    if (this.isOpen) return false;
    this.onDone = onDone || null;
    this.form.reset();
    const values = prefillValues(prefill);
    for (const field of FIELDS) {
      this.inputs[field].value = values[field] || "";
      this.setError(field, "");
    }
    this.setStatus("");
    this.updateCounter();
    this.showStep("edit");
    this.dialog.showModal();
    // Start at the first field still empty, so prefilled details don't have to be tabbed past.
    (FIELDS.map((f) => this.inputs[f]).find((input) => !input.value) || this.inputs.student_name).focus();
    return true;
  }

  review() {
    const { values, errors } = validateTicketForm(this.readInputs());
    this.setStatus("");
    if (this.showErrors(errors)) return;
    this.values = values;
    this.renderSummary(values);
    this.showStep("review");
    this.parts.submitButton.focus();
  }

  async submit() {
    if (!this.values) return;
    this.showStep("sending");
    this.setStatus("Submitting your ticket…", "info");
    let ticket;
    try {
      ticket = await this.deps.submit(this.values);
    } catch (err) {
      if (this.step !== "sending") return; // closed meanwhile
      const errors = fieldErrors(err?.details);
      if (err?.code === "email_domain_not_allowed") errors.email = err.message; // ALLOWED_EMAIL_DOMAINS
      if (err?.status === 422 && Object.keys(errors).some((key) => key !== "form")) {
        this.showStep("edit");
        this.setStatus(errors.form || "Please correct the highlighted fields.", "error");
        this.showErrors(errors);
        return;
      }
      // Network trouble, a busy conversation (409), the server refusing the email's domain, ...:
      // keep everything as it is so the student can simply try again.
      this.showStep("review");
      this.setStatus(err?.message || "The ticket couldn't be submitted. Please try again.", "error");
      return;
    }
    this.finish({ status: "created", ticket });
  }

  finish(result) {
    if (!this.isOpen) return;
    this.step = "closed";
    this.values = null;
    if (this.dialog.open) this.dialog.close();
    const onDone = this.onDone;
    this.onDone = null;
    onDone?.(result);
  }

  // ---------- helpers ----------

  readInputs() {
    return Object.fromEntries(FIELDS.map((field) => [field, this.inputs[field].value]));
  }

  showStep(step) {
    this.step = step;
    const reviewing = step === "review" || step === "sending";
    this.parts.edit.hidden = reviewing;
    this.parts.review.hidden = !reviewing;
    this.parts.reviewButton.hidden = reviewing;
    this.parts.submitButton.hidden = !reviewing;
    this.parts.editButton.hidden = !reviewing;
    const sending = step === "sending";
    for (const button of [this.parts.submitButton, this.parts.editButton, this.parts.cancelButton]) button.disabled = sending;
    this.dialog.setAttribute("aria-busy", String(sending));
    if (step === "edit") this.setStatus("");
  }

  /** Show each field's message; returns true if there was any, focusing the first such field. */
  showErrors(errors) {
    let first = null;
    for (const field of FIELDS) {
      this.setError(field, errors[field] || "");
      if (errors[field] && !first) first = this.inputs[field];
    }
    first?.focus();
    return first !== null;
  }

  setError(field, message) {
    const input = this.inputs[field];
    const note = this.dialog.querySelector(`[data-error-for='${field}']`);
    input.setAttribute("aria-invalid", message ? "true" : "false");
    if (note) {
      note.textContent = message;
      note.hidden = !message;
    }
  }

  setStatus(message, kind = "error") {
    const status = this.parts.status;
    status.textContent = message;
    status.hidden = !message;
    status.dataset.kind = kind;
  }

  updateCounter() {
    if (this.parts.counter) this.parts.counter.textContent = `${this.inputs.description.value.length} / ${DESCRIPTION_MAX}`;
  }

  renderSummary(values) {
    const rows = [
      ["Full name", values.student_name],
      ["Email", values.email],
      ["Category", CATEGORY_LABELS[values.category] || values.category],
      ["Issue", values.description],
    ];
    const summary = this.parts.summary;
    summary.replaceChildren();
    for (const [label, value] of rows) {
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      dd.textContent = value;
      summary.append(dt, dd);
    }
  }
}
