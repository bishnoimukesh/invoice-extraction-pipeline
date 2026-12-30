// Reads an invoice inside the browser, for the public demo. The file never leaves the computer.
// It uses simple rules. The full version uses an AI model instead.

const LIB = new URL("./lib/", import.meta.url).href;
const MAX_PAGES = 10;
const FIELDS = {
  invoice_number: "id", issue_date: "date", due_date: "date", vendor_name: "text",
  buyer_name: "text", currency: "currency", subtotal: "money", tax: "money", total: "money",
};
const SYMBOLS = { "$": "USD", "€": "EUR", "£": "GBP", "₹": "INR" };
const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];

// The same rules as money() and parse_date() on the server.
export function money(raw) {
  let s = raw.trim().replace(/^[A-Za-z]{3}\b|\b[A-Za-z]{3}$|[$€£₹]/g, "").trim();
  s = s.replace(/(?<=\d)[\s'](?=\d{3}(?!\d))/g, "");
  const negative = s.startsWith("-") || (s.startsWith("(") && s.endsWith(")"));
  s = s.replace(/^[()\-+]+|[()\-+]+$/g, "");
  if (!/^\d[\d.,]*$/.test(s)) return null;
  const last = Math.max(s.lastIndexOf("."), s.lastIndexOf(","));
  if (last >= 0) {
    const sep = s[last], after = s.length - last - 1, other = sep === "." ? "," : ".";
    const plain = t => t.replace(/[.,]/g, "");
    s = s.split(sep).length > 2 || (after === 3 && !s.includes(other))
      ? plain(s) : `${plain(s.slice(0, last))}.${s.slice(last + 1)}`;
  }
  s = s.replace(/\.$/, "");
  return (negative ? "-" : "") + s;
}

export function date(raw) {
  const s = raw.trim().replace(/\s+/g, " ");
  const make = (y, m, d) => {
    const t = new Date(Date.UTC(y, m - 1, d));
    return t.getUTCMonth() === m - 1 && t.getUTCDate() === +d ? t.toISOString().slice(0, 10) : null;
  };
  const month = name => MONTHS.indexOf(name.slice(0, 3).toLowerCase()) + 1;
  let m;
  if ((m = s.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/))) return make(m[1], +m[2], +m[3]);
  if ((m = s.match(/^(\d{1,2})[ -]([A-Za-z]{3,9})[ ,-]+(\d{4})$/)) && month(m[2])) return make(m[3], month(m[2]), +m[1]);
  if ((m = s.match(/^([A-Za-z]{3,9})\.? (\d{1,2}), ?(\d{4})$/)) && month(m[1])) return make(m[3], month(m[1]), +m[2]);
  if ((m = s.match(/^(\d{1,2})\.(\d{1,2})\.(\d{4})$/))) return make(m[3], +m[2], +m[1]);
  if ((m = s.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/))) {
    const [a, b] = [+m[1], +m[2]];
    if (a > 12 || a === b) return make(m[3], b, a);
    if (b > 12) return make(m[3], a, b);  // 03/04/2024 could be March or April.
  }
  return null;
}

/** Put a person's values and line items in standard form, or say what is wrong with them. */
export function clean(values, rows = []) {
  const problems = {}, out = {};
  for (const [name, kind] of Object.entries(FIELDS)) {
    const raw = (values[name] ?? "").trim();
    out[name] = raw || null;
    if (!raw) continue;
    if (raw.length > 300) problems[name] = "Use at most 300 characters.";
    else if (kind === "money" && (out[name] = money(raw)) === null) problems[name] = "Enter an amount, such as 1234.50.";
    else if (kind === "date" && !(out[name] = date(raw))) problems[name] = "Enter a date as YYYY-MM-DD.";
    else if (kind === "currency" && !/^[A-Z]{3}$/.test(out[name] = SYMBOLS[raw] ?? raw.toUpperCase())) problems[name] = "Enter a three-letter code, such as EUR.";
  }
  const items = [];
  rows.forEach((row, n) => {
    const item = Object.fromEntries(["description", "quantity", "unit_price", "amount"].map(k => [k, (row[k] ?? "").trim() || null]));
    if (!Object.values(item).some(Boolean)) return;
    if (!item.description) problems[`items.${n}.description`] = "Enter a description.";
    else if (item.description.length > 300) problems[`items.${n}.description`] = "Use at most 300 characters.";
    for (const name of ["quantity", "unit_price", "amount"]) {
      if (item[name] && (item[name] = money(item[name])) === null) {
        problems[`items.${n}.${name}`] = name === "quantity" ? "Enter a number, such as 2." : "Enter an amount, such as 1234.50.";
      }
    }
    items.push(item);
  });
  return { values: out, items, problems };
}

const VALUE = {
  money: /[$€£₹]?\s?-?(?<![\d.,])(?:\d{1,3}(?:[., ]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)(?![\d%]|[.,]\d)/,
  date: /\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[./]\d{1,2}[./]\d{4}|\d{1,2}[ -][A-Za-z]{3,9}[ ,-]+\d{4}|[A-Za-z]{3,9}\.? \d{1,2}, ?\d{4}/,
  id: /[A-Za-z0-9][\w\-\/.]*\d[\w\-\/]*|\d+/,
  text: /\p{L}[^:]{2,}/u,
};
// Best label first.
const LABELS = {
  invoice_number: [/\binvoice\s*(?:number|num|no|id|#|№)[.#]*(?![a-z])/i, /\binv(?:oice)?\s*#/i, /\bbill\s*(?:no|number)\b\.?/i, /^(?:ref|reference)\b\.?/i, /^\s*(?:tax )?invoice\s*:?\s*(?=\S*\d)/i, /^#\s*(?=\d)/],
  issue_date: [/\b(?:invoice|issue|issued|bill|billing)\s*(?:date|on)\b/i, /^issued\b/i, /^dated?\b/i],
  due_date: [/\bdue\s*(?:date|on|by)?\b(?!.*(?:amount|balance))/i, /\b(?:payable|pay|payment)\s*(?:by|before)\b/i],
  buyer_name: [/\bbill(?:ed)?[\s_-]*to\b/i, /\b(?:invoice[d]?|sold) to\b/i, /^(?:buyer|customer|client)(?:\s*name)?\b/i],
  vendor_name: [/^(?:from|seller|vendor|supplier)(?:\s*name)?\b/i],
  subtotal: [/\bsub[\s_-]*total\b/i, /^(?:net|goods and services|total before tax|amount before tax|taxable (?:amount|value))\b(?:\s*(?:amount|total))?/i],
  tax: [/\b(?:sales tax|total tax|tax amount|vat|gst|igst|tax)\b(?!\s*(?:invoice|id|no|number|reg))/i],
  total: [/\bgrand[\s_]*total\b/i, /(?<!sub)(?<!sub.)\btotal\b(?:\s*(?:amount|due|payable))*/i, /\b(?:amount|balance)\s*(?:due|payable)\b/i],
};
const NOT_TOTAL = /previous|in words|sub.?total|total (?:tax|vat|gst|before|qty|quantity|items|discount)|taxable/i;

const middle = s => (s.box[1] + s.box[3]) / 2;
const height = s => Math.max(s.box[3] - s.box[1], 0.006);
const isLabel = text => Object.values(LABELS).flat().some(p => p.test(text));

/** Find each field in pieces of text. A piece is { text, page, box }, box in fractions of the page. */
export function pickFields(pieces) {
  const found = {};
  const take = (kind, text) => {
    const value = text.match(VALUE[kind])?.[0].trim();
    if (kind === "money" && /\bdays?\b/i.test(text)) return null;
    if (!value || (kind === "date" && !date(value) && !/\d{1,2}\/\d{1,2}\/\d{4}/.test(value))) return null;
    return value;
  };

  for (const [name, patterns] of Object.entries(LABELS)) {
    const kind = FIELDS[name];
    for (const pattern of patterns) {
      let hits = pieces.filter(p => pattern.test(p.text));
      if (name === "total") hits = hits.filter(p => !NOT_TOTAL.test(p.text)).reverse();  // The last total counts.
      if (name === "issue_date") hits = hits.filter(p => !/due|delivery|order/i.test(p.text));
      if (name === "invoice_number") hits = hits.filter(p => !/order/i.test(p.text));
      for (const hit of hits) {
        const after = hit.text.replace(pattern, "\u0000").split("\u0000").pop().replace(/^[\s:#.\-–(%\d]*%\)?/, "").replace(/^[\s:#.\-–]+/, "");
        let value = take(kind, after), at = hit;
        if (!value) {
          const others = pieces.filter(p => p !== hit && p.page === hit.page);
          const right = others.filter(p => Math.abs(middle(p) - middle(hit)) < height(hit) * 0.7 && p.box[0] >= hit.box[2] - 0.01)
            .sort((a, b) => a.box[0] - b.box[0]);
          const below = others.filter(p => p.box[1] > middle(hit) && p.box[1] - hit.box[3] < height(hit) * 2.5
            && p.box[0] < hit.box[2] + 0.02 && p.box[2] > hit.box[0] - 0.02).sort((a, b) => a.box[1] - b.box[1]);
          const nearby = kind === "text" ? [...below.slice(0, 1), ...right.slice(0, 1)] : [...right.slice(0, 2), ...below.slice(0, 1)];
          at = nearby.find(p => take(kind, p.text) && !(kind === "text" && isLabel(p.text)));
          value = at && take(kind, at.text);
        }
        if (value) { found[name] = { value, at }; break; }
      }
      if (found[name]) break;
    }
  }

  if (!found.vendor_name) {  // The seller is usually named near the top.
    const top = pieces.filter(p => p.page === 0 && p.box[1] < 0.25 && /\p{L}{3}/u.test(p.text)
      && !/^(?:tax |sales |commercial )?invoice\b/i.test(p.text) && !/:|@|www|\d{3}/.test(p.text) && !isLabel(p.text) && p !== found.buyer_name?.at);
    // A name with an address under it is better evidence than the size of a logo.
    const addressed = p => Number(pieces.some(o => o.page === p.page && /^address|^\d+ \p{L}/iu.test(o.text)
      && o.box[1] > middle(p) && o.box[1] - p.box[3] < height(p) * 2.5 && Math.abs(o.box[0] - p.box[0]) < 0.08));
    const best = top.sort((a, b) => addressed(b) - addressed(a) || Math.round((height(b) - height(a)) * 200) || a.box[1] - b.box[1])[0];
    if (best) found.vendor_name = { value: best.text.trim(), at: best };
  }
  const money_at = ["total", "subtotal", "tax"].map(f => found[f]?.at).filter(Boolean);
  for (const p of [...money_at, ...pieces]) {
    const sign = p.text.match(/[$€£₹]|\b(?:USD|EUR|GBP|INR|AUD|CAD)\b/);
    if (sign) { found.currency = { value: sign[0], at: p }; break; }
  }
  return Object.fromEntries(Object.keys(FIELDS).map(name => {
    const f = found[name];
    return [name, {
      value: f?.value ?? null, quote: f?.at.text ?? null, confidence: null, trusted: false,
      place: f ? { page: f.at.page, box: f.at.box } : null,
    }];
  }));
}

const COLUMNS = {
  description: /^(?:item )?(?:description|items?|products?|services?|particulars|details)\b/i,
  quantity: /^(?:qty|quantity|units|hours|hrs)\b/i,
  unit_price: /^(?:unit (?:price|cost)|price|rate|cost)\b/i,
  amount: /^(?:(?:line |net )?(?:amount|total)|price)\b/i,
};
const SUMMARY = [...LABELS.subtotal, ...LABELS.tax, ...LABELS.total];

/** Read the item table: the rows between its heading and the first total. */
export function pickItems(pieces) {
  const beside = (a, b) => a.page === b.page && Math.abs(middle(a) - middle(b)) < height(a) * 0.7;
  for (const first of pieces.filter(p => COLUMNS.description.test(p.text))) {
    const heading = pieces.filter(p => beside(first, p) && p.box[0] >= first.box[0]).sort((a, b) => b.box[0] - a.box[0]);
    const amount = heading.find(p => COLUMNS.amount.test(p.text));
    if (!amount || amount === first) continue;
    const columns = { description: first, amount };
    for (const name of ["quantity", "unit_price"]) {
      columns[name] = heading.find(p => p !== amount && p !== first && COLUMNS[name].test(p.text));
    }
    const below = pieces.filter(p => p.page === first.page && middle(p) > first.box[3]);
    const end = Math.min(...below.filter(p => SUMMARY.some(s => s.test(p.text)) && p.box[2] > amount.box[0]).map(middle), 1);
    const left = below.filter(p => middle(p) < end - 0.003).sort((a, b) => middle(a) - middle(b));
    const rows = [];
    while (left.length) {
      const line = left.filter(p => beside(left[0], p));
      line.forEach(p => left.splice(left.indexOf(p), 1));
      const row = { description: null, quantity: null, unit_price: null, amount: null, place: null };
      for (const cell of line) {
        const away = c => c ? Math.min(Math.abs(c.box[0] - cell.box[0]), Math.abs(c.box[2] - cell.box[2])) : 9;
        const name = Object.keys(columns).sort((a, b) => away(columns[a]) - away(columns[b]))[0];
        if (name !== "description") row[name] = money(cell.text) ?? row[name];
        else if (/\p{L}/u.test(cell.text)) Object.assign(row, { description: cell.text, place: { page: cell.page, box: cell.box } });
      }
      if (row.description && row.amount) rows.push(row);
      else if (row.description && rows.length) rows.at(-1).description += ` ${row.description}`;  // A long name goes on.
    }
    if (rows.length) return { rows, trusted: false, error: null };
  }
  return { rows: [], trusted: false, error: null };
}

/** Join words that belong together. Words are { text, page, left, top, right, bottom } in pixels. */
export function join(words, width, height) {
  const pieces = [];
  for (const w of words.filter(w => w.text.trim())) {
    const p = pieces.at(-1), size = w.bottom - w.top;
    const near = p && p.page === w.page && Math.abs(p.top + p.bottom - w.top - w.bottom) < size * 0.8
      && w.left - p.right < size && w.left >= p.right - size;
    if (near) {
      p.text += (w.left - p.right > size * 0.12 ? " " : "") + w.text;
      Object.assign(p, { right: Math.max(p.right, w.right), top: Math.min(p.top, w.top), bottom: Math.max(p.bottom, w.bottom) });
    } else pieces.push({ ...w });
  }
  return pieces.map(p => ({
    text: p.text.replace(/\s+/g, " ").trim(), page: p.page,
    box: [p.left / width, p.top / height, p.right / width, p.bottom / height],
  }));
}

const toBlob = canvas => new Promise(done => canvas.toBlob(done, "image/png"));

let recognizer;
async function recognize(canvas, page) {
  recognizer ??= (async () => {
    if (!window.Tesseract) await new Promise((done, failed) => {
      document.head.append(Object.assign(document.createElement("script"), { src: `${LIB}tesseract.js`, onload: done, onerror: failed }));
    });
    return Tesseract.createWorker("eng", 1, {
      workerPath: `${LIB}tesseract.worker.js`, corePath: `${LIB}tesseract-core-simd-lstm.wasm.js`,
      langPath: LIB.replace(/\/$/, ""),
    });
  })();
  let worker;
  try { worker = await recognizer; } catch { recognizer = null; throw new Error("Text recognition could not be loaded. Try again."); }
  await worker.setParameters({ tessedit_pageseg_mode: "11", preserve_interword_spaces: "1" });
  const { data } = await worker.recognize(canvas, {}, { blocks: true });
  const words = (data.blocks ?? []).flatMap(b => b.paragraphs).flatMap(p => p.lines).flatMap(l => l.words)
    .filter(w => w.confidence > 30)
    .map(w => ({ text: w.text, page, left: w.bbox.x0, top: w.bbox.y0, right: w.bbox.x1, bottom: w.bbox.y1 }));
  return join(words, canvas.width, canvas.height);
}

async function readPdf(data, say) {
  const pdfjs = await import("./lib/pdf.js");
  pdfjs.GlobalWorkerOptions.workerSrc = `${LIB}pdf.worker.js`;
  const task = pdfjs.getDocument({ data, standardFontDataUrl: `${LIB}fonts/`, wasmUrl: `${LIB}wasm/`, isEvalSupported: false });
  let pdf;
  try { pdf = await task.promise; } catch (e) {
    throw new Error(e.name === "PasswordException" ? "This PDF needs a password." : "This PDF is damaged and cannot be opened.");
  }
  try {
    if (pdf.numPages > MAX_PAGES) throw new Error(`This demo reads up to ${MAX_PAGES} pages, and this file has ${pdf.numPages}.`);
    const images = [], pieces = [];
    for (let n = 0; n < pdf.numPages; n++) {
      const page = await pdf.getPage(n + 1);
      const base = page.getViewport({ scale: 1 });
      const viewport = page.getViewport({ scale: Math.min(150 / 72, 2400 / Math.max(base.width, base.height)) });
      const canvas = Object.assign(document.createElement("canvas"), { width: Math.ceil(viewport.width), height: Math.ceil(viewport.height) });
      await page.render({ canvas, viewport }).promise;
      images.push(await toBlob(canvas));
      const { items } = await page.getTextContent();
      const words = items.filter(i => i.str?.trim()).map(i => {
        const [, , , , x, y] = pdfjs.Util.transform(viewport.transform, i.transform);
        const size = Math.hypot(i.transform[2], i.transform[3]) * viewport.scale;
        return { text: i.str, page: n, left: x, right: x + i.width * viewport.scale, top: y - size * 0.8, bottom: y + size * 0.22 };
      });
      if (words.reduce((sum, w) => sum + w.text.length, 0) < 20) {  // A scan has no text of its own.
        say("Reading the scanned page. This can take a minute");
        pieces.push(...await recognize(canvas, n));
      } else pieces.push(...join(words, canvas.width, canvas.height));
    }
    return { images, pieces };
  } finally { await task.destroy(); }
}

async function readImage(file, say) {
  let bitmap;
  try { bitmap = await createImageBitmap(file); } catch { throw new Error("This picture is damaged and cannot be opened."); }
  const long = Math.max(bitmap.width, bitmap.height);
  const scale = Math.min(2400, Math.max(1800, long)) / long;  // Small print is read better when enlarged.
  const canvas = Object.assign(document.createElement("canvas"), { width: Math.round(bitmap.width * scale), height: Math.round(bitmap.height * scale) });
  const draw = canvas.getContext("2d");
  draw.fillStyle = "#fff";
  draw.fillRect(0, 0, canvas.width, canvas.height);
  draw.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  say("Reading the picture. This can take a minute");
  return { images: [await toBlob(canvas)], pieces: await recognize(canvas, 0) };
}

/** Return { images, fields }, or throw an error that can be shown to the person. */
export async function read(file, say = () => {}) {
  if (file.size > 20 * 1024 * 1024) throw new Error("The file is larger than 20 MB.");
  const data = new Uint8Array(await file.arrayBuffer());
  const starts = (...bytes) => bytes.every((b, i) => data[i] === b);
  const pdf = new TextDecoder("latin1").decode(data.slice(0, 1024)).includes("%PDF-");
  if (!pdf && !starts(0x89, 0x50, 0x4e, 0x47) && !starts(0xff, 0xd8, 0xff)) throw new Error("Upload a PDF, PNG or JPEG file.");
  const { images, pieces } = pdf ? await readPdf(data, say) : await readImage(file, say);
  if (!pieces.length) throw new Error("No text was found in this file.");
  return { images, pieces, fields: pickFields(pieces), items: pickItems(pieces) };
}
