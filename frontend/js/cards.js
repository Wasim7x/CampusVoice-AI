// Cards and source lists built from the server's structured data, never from the AI's wording:
// a "Ticket created" card only exists when the database returned a ticket, and the sources under an
// answer are exactly the records the tools returned, with their verification label, source and date.
// All text is inserted with textContent.

export const CATEGORY_LABELS = {
  placement_registration: "Placement registration",
  eligibility: "Eligibility",
  documents: "Documents",
  technical: "Technical issue",
  other: "Other",
};
const STATUS_LABELS = { open: "Open", in_progress: "In progress", resolved: "Resolved", closed: "Closed" };
const DEMO_NOTICE = "Demo ticket system: tickets are stored in this app.";
// What happened to a ticket's two emails, as the server recorded it (user_email_status and
// admin_email_status). "Sent" appears only when Gmail confirmed the email.
const EMAIL_LABELS = {
  student: {
    sent: "Sent", sending: "Being sent", unconfirmed: "Not confirmed",
    not_configured: "Not sent (email isn't set up)", failed: "Not sent (email error)",
  },
  admin: {
    sent: "Notified by email", sending: "Being notified", unconfirmed: "Not confirmed",
    not_configured: "Not notified (email isn't set up)", failed: "Not notified (email error)",
  },
};

/** "sent" -> "Sent" (student) or "Notified by email" (admin); "" when the status is unknown. */
export function emailStatusText(status, who = "student") {
  if (!status) return "";
  return EMAIL_LABELS[who][status] || status;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function detailsList(pairs) {
  const dl = el("dl");
  for (const [label, value] of pairs) {
    if (value === undefined || value === null || value === "") continue;
    dl.append(el("dt", "", label));
    const dd = el("dd");
    if (value instanceof Node) dd.append(value);
    else dd.textContent = value;
    dl.append(dd);
  }
  return dl;
}

function statusBadge(status) {
  return el("span", `badge badge--status-${status}`, STATUS_LABELS[status] || status);
}

/** "2027-01-31" -> "31 Jan 2027" in the reader's locale (parsed as a calendar date, not UTC). */
export function formatDay(iso) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ""));
  if (!match) return iso;
  const date = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

function formatDateTime(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

// ---------- ticket cards ----------

/** Confirmation card for a drafted ticket, with Yes / No answers. */
export function confirmCard(data, replies, onAnswer) {
  const card = el("article", "action-card action-card--confirm");
  const actions = el("div", "action-card-actions");
  for (const [key, cls] of [["yes", "btn-primary"], ["no", "btn-ghost"]]) {
    const button = el("button", `btn ${cls}`, replies[key]);
    button.type = "button";
    button.addEventListener("click", () => onAnswer(replies[key]));
    actions.append(button);
  }
  card.append(
    el("h3", "", "Confirm support ticket"),
    detailsList([
      ["Name", data.student_name],
      ["Email", data.email],
      ["Category", CATEGORY_LABELS[data.category] || data.category],
      ["Issue", data.description],
    ]),
    el("p", "action-card-note", data.question),
    actions,
  );
  return card;
}

/**
 * The two ways to raise a ticket, offered when the student asks for one: the form, or answering
 * Mira's questions (by speaking in voice mode, in the chat otherwise).
 * labels: { title, form, answer }.
 */
export function choiceCard(labels, onForm, onAnswer) {
  const card = el("article", "action-card action-card--choice");
  const actions = el("div", "action-card-actions");
  for (const [text, cls, handler] of [[labels.form, "btn-primary", onForm], [labels.answer, "btn-ghost", onAnswer]]) {
    const button = el("button", `btn ${cls}`, text);
    button.type = "button";
    button.addEventListener("click", handler);
    actions.append(button);
  }
  card.append(el("h3", "", labels.title), actions);
  return card;
}

/**
 * The ticket the database created (or the recent duplicate it returned). A ticket from the form
 * also shows what was submitted (name, masked email, issue, time), straight from the server's reply.
 */
export function ticketCard(data) {
  const card = el("article", "action-card action-card--ticket");
  card.append(
    el("h3", "", data.duplicate ? "Existing ticket found" : "Ticket created"),
    ticketIdRow(data.ticket_id),
    detailsList([
      ["Status", statusBadge(data.status)],
      ["Category", CATEGORY_LABELS[data.category] || data.category],
      ["Name", data.student_name],
      ["Email", data.email_masked],
      ["Issue", data.description],
      ["Raised", data.created_at ? formatDateTime(data.created_at) : ""],
      ["Confirmation email", emailStatusText(data.user_email_status)],
      ["Administrator", emailStatusText(data.admin_email_status, "admin")],
    ]),
    el("p", "action-card-note", data.duplicate
      ? "The same request was made a few minutes ago, so no new ticket was created."
      : "Note this reference to check the status later. " + DEMO_NOTICE),
  );
  return card;
}

/** A ticket's current status, from the agent's lookup tool or the "Check a ticket" form. */
export function statusCard(data) {
  const card = el("article", "action-card action-card--status");
  const raised = data.created_at ? formatDateTime(data.created_at) : "";
  const updated = data.updated_at ? formatDateTime(data.updated_at) : "";
  card.append(
    el("h3", "", "Ticket status"),
    ticketIdRow(data.ticket_id),
    detailsList([
      ["Status", statusBadge(data.status)],
      ["Category", CATEGORY_LABELS[data.category] || data.category],
      ["Issue", data.description],
      ["Email", data.email_masked],
      ["Raised", raised],
      ["Updated", updated !== raised ? updated : ""], // only when it changed since it was raised
      ["Confirmation email", emailStatusText(data.user_email_status)],
      ["Administrator", emailStatusText(data.admin_email_status, "admin")],
    ]),
    el("p", "action-card-note", DEMO_NOTICE),
  );
  return card;
}

function ticketIdRow(ticketId) {
  const row = el("div", "action-card-id-row");
  row.append(el("p", "action-card-id", ticketId));
  if (navigator.clipboard && window.isSecureContext) {
    const copy = el("button", "btn btn-ghost btn-small", "Copy");
    copy.type = "button";
    copy.setAttribute("aria-label", `Copy ticket ID ${ticketId}`);
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(ticketId);
        copy.textContent = "Copied";
      } catch {
        copy.textContent = "Copy failed";
      }
      setTimeout(() => { copy.textContent = "Copy"; }, 2000);
    });
    row.append(copy);
  }
  return row;
}

// ---------- sources under an answer ----------

/**
 * The records and FAQs the tools returned this turn, trimmed to what the list shows.
 * Returns null when the answer used no knowledge tool (or nothing matched).
 */
export function collectSources(events) {
  const placements = new Map();
  const faqs = new Map();
  for (const event of events || []) {
    if (!event.ok || !event.data) continue;
    if (event.tool === "search_placement_records" || event.tool === "get_company_details") {
      for (const r of event.data.records || []) {
        placements.set(r.id, {
          company: r.company, role: r.role, job_type: r.job_type, minimum_cgpa: r.minimum_cgpa,
          deadline: r.deadline, deadline_status: r.deadline_status, verified: Boolean(r.verified),
          verification_label: r.verification_label, source: r.source, last_updated: r.last_updated,
        });
      }
    } else if (event.tool === "search_faqs") {
      for (const f of event.data.matches || []) {
        faqs.set(f.id, {
          question: f.question, verified: Boolean(f.verified), verification_label: f.verification_label,
          source: f.source, last_updated: f.last_updated,
        });
      }
    }
  }
  if (!placements.size && !faqs.size) return null;
  return { placements: [...placements.values()], faqs: [...faqs.values()] };
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

/** A collapsible "Sources" list for an answer. */
export function sourcesBlock(sources) {
  const { placements = [], faqs = [] } = sources || {};
  if (!placements.length && !faqs.length) return null;

  const parts = [];
  if (placements.length) parts.push(plural(placements.length, "placement record", "placement records"));
  if (faqs.length) parts.push(plural(faqs.length, "FAQ", "FAQs"));
  const all = [...placements, ...faqs];
  const trust = all.every((s) => s.verified)
    ? "verified"
    : placements.some((s) => !s.verified) ? "demo data, not verified" : "general guidance";

  const block = el("details", "msg-sources");
  block.append(el("summary", "", `Sources: ${parts.join(", ")} · ${trust}`));
  const list = el("ul");

  for (const r of placements) {
    const item = el("li");
    const head = el("div", "src-head");
    head.append(el("span", "src-title", `${r.company} · ${r.role}`), sourceBadge(r));
    const facts = [r.job_type === "internship" ? "Internship" : "Full-time"];
    if (r.minimum_cgpa !== undefined) facts.push(`min CGPA ${r.minimum_cgpa}`);
    if (r.deadline && r.deadline !== "not specified") facts.push(`deadline ${formatDay(r.deadline)} (${r.deadline_status})`);
    else facts.push("no deadline given");
    item.append(head, el("p", "src-meta", facts.join(" · ")), provenance(r));
    list.append(item);
  }
  for (const f of faqs) {
    const item = el("li");
    const head = el("div", "src-head");
    head.append(el("span", "src-title", f.question), sourceBadge(f, "Guidance"));
    item.append(head, provenance(f));
    list.append(item);
  }
  block.append(list);
  return block;
}

function sourceBadge(source, unverifiedText = "Demo data") {
  const badge = el("span", `badge ${source.verified ? "badge--verified" : "badge--demo"}`, source.verified ? "Verified" : unverifiedText);
  badge.title = source.verification_label || "";
  return badge;
}

function provenance(source) {
  return el("p", "src-meta", `Source: ${source.source} · updated ${formatDay(source.last_updated)}`);
}
