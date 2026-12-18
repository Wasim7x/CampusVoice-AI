// Safe formatting for assistant replies.
// LLM replies often contain a little markdown: **bold**, bullet or numbered lists, links. Showing the
// raw symbols looks broken, but rendering markdown as HTML would let model output inject markup.
// So this builds DOM nodes directly (createElement + textContent, never innerHTML) and supports only
// a small, safe subset:
//   - **bold**
//   - lines starting with "- ", "* ", "• " (bullets) or "1. " / "1) " (numbered)
//   - http(s) links, bare or as [text](url), opened in a new tab without access to this page
// Everything else is shown exactly as written.

const BULLET = /^\s*[-*•]\s+(.*)$/;
const NUMBERED = /^\s*\d{1,2}[.)]\s+(.*)$/;
// [text](https://...) | **bold** | https://... ; bold needs non-space, non-star edges, so masked
// emails such as d***@example.com are left alone.
const INLINE = /\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)|\*\*(?=[^\s*])([^*\n]+?)(?<=[^\s*])\*\*|(https?:\/\/[^\s<>"')\]]+)/g;

/** Return a DocumentFragment for `text`, with safe formatting applied. */
export function renderRichText(text) {
  const fragment = document.createDocumentFragment();
  let list = null;
  let listType = null;
  let paragraph = null;

  const closeList = () => { list = null; listType = null; };
  const closeParagraph = () => { paragraph = null; };

  for (const line of String(text).split("\n")) {
    const bullet = line.match(BULLET);
    const numbered = bullet ? null : line.match(NUMBERED);
    const item = bullet || numbered;
    if (item) {
      const type = bullet ? "ul" : "ol";
      if (!list || listType !== type) {
        list = document.createElement(type);
        listType = type;
        fragment.append(list);
      }
      const li = document.createElement("li");
      appendInline(li, item[1]);
      list.append(li);
      closeParagraph();
      continue;
    }
    closeList();
    if (!line.trim()) {
      closeParagraph(); // a blank line starts a new paragraph
      continue;
    }
    if (!paragraph) {
      paragraph = document.createElement("p");
      fragment.append(paragraph);
    } else {
      paragraph.append(document.createElement("br"));
    }
    appendInline(paragraph, line);
  }
  return fragment;
}

function appendInline(parent, text) {
  let last = 0;
  for (const match of text.matchAll(INLINE)) {
    if (match.index > last) parent.append(text.slice(last, match.index));
    const [whole, linkText, linkUrl, boldText, bareUrl] = match;
    if (boldText !== undefined) {
      const strong = document.createElement("strong");
      strong.textContent = boldText;
      parent.append(strong);
    } else {
      // A bare URL may swallow the sentence's closing punctuation: keep that as text.
      const url = linkUrl || bareUrl.replace(/[.,;:!?]+$/, "");
      const trailing = linkUrl ? "" : bareUrl.slice(url.length);
      parent.append(makeLink(url, linkText || url) || whole.slice(0, whole.length - trailing.length));
      if (trailing) parent.append(trailing);
    }
    last = match.index + whole.length;
  }
  if (last < text.length) parent.append(text.slice(last));
}

function makeLink(url, label) {
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return null;
  const a = document.createElement("a");
  a.href = parsed.href;
  a.textContent = label;
  a.target = "_blank";
  a.rel = "noopener noreferrer nofollow";
  return a;
}
