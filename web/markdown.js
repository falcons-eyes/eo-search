// Tiny, safe markdown renderer for LLM answers.
// Supports paragraphs, line breaks, - / * / 1. lists, #-headings (rendered as
// a bold line), **bold**, `code`, and [n] / [n, m] citations.
// Never uses innerHTML: every piece of text goes through createTextNode.

const INLINE_SRC = /\*\*([^*\n]+?)\*\*|`([^`\n]+)`|\[(\d{1,2}(?:\s*[,，]\s*\d{1,2})*)\]/g;

/**
 * @param {string} text
 * @param {(n:number) => Node | null} makeCite  returns a node for citation n, or null if unknown
 * @returns {DocumentFragment}
 */
export function renderMarkdown(text, makeCite) {
  const frag = document.createDocumentFragment();
  const lines = String(text).replace(/\r\n?/g, '\n').split('\n');

  let para = null; // current <p>
  let list = null; // current <ul>/<ol>
  let item = null; // current <li>

  const closePara = () => { para = null; };
  const closeList = () => { list = null; item = null; };

  for (const raw of lines) {
    const line = raw.replace(/\s+$/, '');

    if (line.trim() === '') {
      closePara();
      closeList();
      continue;
    }

    const heading = /^\s{0,3}#{1,6}\s+(.*)$/.exec(line);
    const bullet = /^\s{0,6}[-*•]\s+(.*)$/.exec(line);
    const ordered = /^\s{0,6}(\d{1,3})[.)]\s+(.*)$/.exec(line);

    if (heading) {
      closePara();
      closeList();
      const p = document.createElement('p');
      p.className = 'md-h';
      const strong = document.createElement('strong');
      appendInline(strong, heading[1].replace(/\s*#+$/, ''), makeCite);
      p.append(strong);
      frag.append(p);
      continue;
    }

    if (bullet || ordered) {
      closePara();
      const tag = bullet ? 'UL' : 'OL';
      if (!list || list.tagName !== tag) {
        list = document.createElement(tag.toLowerCase());
        if (ordered && ordered[1] !== '1') list.setAttribute('start', String(Number(ordered[1])));
        frag.append(list);
      }
      item = document.createElement('li');
      appendInline(item, bullet ? bullet[1] : ordered[2], makeCite);
      list.append(item);
      continue;
    }

    // Continuation of a list item (indented line right after an item).
    if (item && /^\s{2,}/.test(raw)) {
      item.append(document.createTextNode(' '));
      appendInline(item, line.trim(), makeCite);
      continue;
    }

    closeList();
    if (!para) {
      para = document.createElement('p');
      frag.append(para);
    } else {
      para.append(document.createElement('br'));
    }
    appendInline(para, line.trim(), makeCite);
  }

  return frag;
}

function appendInline(parent, text, makeCite) {
  // Fresh regex per call: appendInline recurses for **bold**, so a shared
  // global regex would have its lastIndex clobbered.
  const re = new RegExp(INLINE_SRC.source, 'g');
  let last = 0;
  let m;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) parent.append(document.createTextNode(text.slice(last, m.index)));
    if (m[1] !== undefined) {
      const b = document.createElement('strong');
      appendInline(b, m[1], makeCite);
      parent.append(b);
    } else if (m[2] !== undefined) {
      const c = document.createElement('code');
      c.textContent = m[2];
      parent.append(c);
    } else {
      const nums = m[3].split(/\s*[,，]\s*/).map(Number);
      const nodes = nums.map((n) => makeCite(n));
      if (nodes.every(Boolean)) {
        const group = document.createElement('span');
        group.className = 'cites';
        nodes.forEach((node) => group.append(node));
        parent.append(group);
      } else {
        parent.append(document.createTextNode(m[0]));
      }
    }
    last = re.lastIndex;
  }
  // Hide a dangling "**" / "[" fragment while the stream is mid-token.
  let tail = text.slice(last);
  tail = tail.replace(/\*\*(?=[^*]*$)/, '').replace(/\[\d{0,2}(?:\s*[,，]\s*\d{0,2})*$/, '');
  if (tail) parent.append(document.createTextNode(tail));
}
