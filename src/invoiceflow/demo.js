// Runs the real pages without a server. Results were made by the real pipeline beforehand;
// reviews stay in this browser tab and are gone when it is closed.
(() => {
  const docs = window.DEMO;
  const load = () => JSON.parse(sessionStorage.getItem("reviews") ?? "{}");
  const reply = (body, status = 200, headers = {}) =>
    new Response(JSON.stringify(body), { status, headers });
  const doc = d => {
    const last = load()[d.id];
    return { ...d, reviewed: Boolean(last), last_review: last ?? null };
  };

  // A short version of the server's checks.
  function problems(values) {
    const found = {};
    for (const [name, value] of Object.entries(values)) {
      if (!value) continue;
      if (["subtotal", "tax", "total"].includes(name) && !/^[^\d\-(]*[-(]?\d[\d.,' ]*[^\d]{0,5}$/.test(value))
        found[name] = "Enter an amount, such as 1234.50.";
      if (name.endsWith("_date") && !/\d{4}/.test(value)) found[name] = "Enter a date as YYYY-MM-DD.";
    }
    return found;
  }

  window.fetch = async (url, options = {}) => {
    const reviews = load();
    const waiting = docs.filter(d => d.review === "needs_review" && !reviews[d.id]);
    if (url === "documents") return reply(docs.map(doc));
    if (url === "reviews/waiting") return reply(waiting.map(d => d.id));
    if (url === "statistics") return reply({
      read: docs.length, approved: docs.filter(d => d.review === "approved").length,
      waiting: waiting.length, reviewed: Object.keys(reviews).length, median_review_seconds: null,
    });
    const [, id, , rest] = url.match(/^documents\/([^/]+)(\/(.*))?$/) ?? [];
    const found = docs.find(d => d.id === id);
    if (!found) return reply({ detail: "No such document." }, 404);
    if (rest?.startsWith("pages/")) return reply({}, 200, { "x-page-count": String(found.pages) });
    if (rest === "review" && options.method === "POST") {
      const { values } = JSON.parse(options.body);
      const fields = problems(values);
      if (Object.keys(fields).length) return reply({ detail: { fields } }, 422);
      reviews[id] = { id: (reviews[id]?.id ?? 0) + 1, fields: values };
      sessionStorage.setItem("reviews", JSON.stringify(reviews));
      return reply({ id: reviews[id].id }, 201);
    }
    return reply(doc(found));
  };

  document.addEventListener("DOMContentLoaded", () => {
    const add = document.querySelector(".add");
    if (!add) return;
    document.head.append(Object.assign(document.createElement("style"), {
      textContent: ".add, #export { display: none !important; }",
    }));
    const note = document.createElement("p");
    note.textContent = "This demo uses made-up invoices. Reviews stay in this browser tab, "
      + "and uploading needs the full version. ";
    note.append(Object.assign(document.createElement("a"), {
      href: "https://github.com/bishnoimukesh/invoice-extraction-pipeline", textContent: "See the code",
    }), ".");
    add.before(note);
  });
})();
