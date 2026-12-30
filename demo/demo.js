// Runs the real pages without a server: it answers their requests from data kept in this browser.
(() => {
  const serverFetch = window.fetch.bind(window);
  const reader = import("./reader.js");
  const reply = (body, status = 200) => new Response(JSON.stringify(body), { status });

  // Uploads and reviews survive a reload. They never leave this browser.
  const db = new Promise((done, failed) => {
    const request = indexedDB.open("invoice-demo", 1);
    request.onupgradeneeded = () => {
      request.result.createObjectStore("uploads", { keyPath: "id" });
      request.result.createObjectStore("reviews", { keyPath: "document" });
    };
    request.onsuccess = () => done(request.result);
    request.onerror = () => failed(request.error);
  });
  async function ask(store, mode, work) {
    const transaction = (await db).transaction(store, mode);
    const request = work(transaction.objectStore(store));
    return new Promise((done, failed) => {
      transaction.oncomplete = () => done(request.result);
      transaction.onerror = transaction.onabort = () => failed(transaction.error);
    });
  }

  let samples;
  async function documents() {
    const { pickFields, pickItems } = await reader;
    samples ??= window.DEMO.map(d => ({ ...d, extraction: { fields: pickFields(d.pieces), items: pickItems(d.pieces) } }));
    const [uploads, reviews] = await Promise.all(
      ["uploads", "reviews"].map(store => ask(store, "readonly", s => s.getAll())));
    const newest = uploads.sort((a, b) => b.added - a.added);
    return [...newest, ...samples].map(d => {
      const last = reviews.find(r => r.document === d.id) ?? null;
      return {
        ...d, pieces: undefined, state: "done", last_error: null, review: "needs_review",
        reason: "read by simple rules, so a person checks it", reviewed: Boolean(last), last_review: last,
      };
    });
  }

  async function upload(file) {
    const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
    const id = [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, "0")).join("").slice(0, 32);
    if (await ask("uploads", "readonly", s => s.get(id))) return reply({ id, created: false });
    const say = text => { document.getElementById("message").textContent = `${file.name}: ${text}`; };
    say("Reading");
    try {
      const { images, fields, items } = await (await reader).read(file, say);
      await ask("uploads", "readwrite", s => s.put({
        id, filename: file.name, added: Date.now(), images, pages: images.length, extraction: { fields, items },
      }));
      return reply({ id, created: true }, 202);
    } catch (error) {
      console.warn(error);
      return reply({ detail: error.message || "This file could not be read." }, 415);
    }
  }

  async function review(doc, body) {
    const { values, items, problems } = (await reader).clean(body.values, body.items ?? undefined);
    if (Object.keys(problems).length) return reply({ detail: { fields: problems } }, 422);
    if ((doc.last_review?.id ?? null) !== body.last_review) return reply({ detail: "Changed in another tab." }, 409);
    const id = (doc.last_review?.id ?? 0) + 1;
    await ask("reviews", "readwrite", s => s.put({ document: doc.id, id, fields: values, items: body.items && items, seconds: body.seconds }));
    return reply({ id }, 201);
  }

  window.fetch = async (url, options = {}) => {
    if (url === "documents" && options.method === "POST") return upload(options.body.get("file"));
    const all = await documents();
    const waiting = all.filter(d => !d.reviewed);
    if (url === "documents") return reply(all);
    if (url === "reviews/waiting") return reply(waiting.map(d => d.id).reverse());
    if (url === "statistics") {
      const times = all.filter(d => d.reviewed).map(d => d.last_review.seconds).sort((a, b) => a - b);
      return reply({
        read: all.length, approved: 0, waiting: waiting.length, reviewed: times.length,
        median_review_seconds: times[Math.floor(times.length / 2)] ?? null,
      });
    }
    const [, id, action] = url.match(/^documents\/([^/]+)(?:\/(.*))?$/) ?? [];
    const doc = all.find(d => d.id === id);
    if (!doc) return reply({ detail: "This invoice is not in this browser." }, 404);
    if (action === "review") return review(doc, JSON.parse(options.body));
    if (action?.startsWith("pages/")) {
      const image = doc.images ? doc.images[parseInt(action.slice(6))] : await (await serverFetch(url)).blob();
      return new Response(image, { headers: { "x-page-count": String(doc.pages) } });
    }
    return reply(doc);
  };

  async function download(format, what) {
    const names = Object.keys(window.DEMO.length ? (await documents())[0].extraction.fields : {});
    const rows = (await documents()).filter(d => d.reviewed)
      .map(d => ({ id: d.id, file: d.filename, checked_by: "person", ...Object.fromEntries(names.map(n => [n, d.last_review.fields[n]])), items: d.last_review.items ?? null }));
    // Spreadsheets must not run text taken from an invoice as a formula.
    const cell = v => {
      const text = /^[=+\-@\t\r]/.test(v ?? "") && !/^-\d+(\.\d+)?$/.test(v) ? `'${v}` : v ?? "";
      return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
    };
    const columns = what === "items" ? ["id", "file", "description", "quantity", "unit_price", "amount"] : ["id", "file", "checked_by", ...names];
    const lines = what === "items" ? rows.flatMap(r => (r.items ?? []).map(item => ({ id: r.id, file: r.file, ...item }))) : rows;
    const text = format === "json" ? JSON.stringify(rows, null, 2)
      : [columns, ...lines.map(r => columns.map(c => r[c]))].map(r => r.map(cell).join(",")).join("\r\n") + "\r\n";
    const link = Object.assign(document.createElement("a"), {
      href: URL.createObjectURL(new Blob([text], { type: format === "json" ? "application/json" : "text/csv" })), download: `${what}.${format}`,
    });
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  }

  document.addEventListener("DOMContentLoaded", () => {
    const add = document.querySelector(".add");
    if (!add) return;  // Only the list page needs changes.
    document.querySelectorAll("#export a").forEach(link => {
      link.onclick = event => { event.preventDefault(); download(link.href.includes("csv") ? "csv" : "json", link.href.includes("items") ? "items" : "invoices"); };
    });
    const el = (tag, props) => Object.assign(document.createElement(tag), props);
    const note = el("p", { textContent: "This demo runs in your browser. Files you add are never sent anywhere. "
      + "It reads them with simple rules, so expect mistakes to correct; the full version uses an AI model. " });
    note.append(el("a", { href: "https://github.com/bishnoimukesh/invoice-extraction-pipeline", textContent: "See the code" }), ".");
    add.before(note);
    const again = el("button", { textContent: "Start over", title: "Removes your files and reviews from this browser" });
    again.onclick = async () => {
      await Promise.all(["uploads", "reviews"].map(store => ask(store, "readwrite", s => s.clear())));
      location.reload();
    };
    document.getElementById("export").after(again);
  });
})();
