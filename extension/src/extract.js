// Pure metadata extraction. Input: { url, metas: [{name, content}], title?, embedded? } or a document-like object
// (anything with querySelectorAll and location.href). No DOM or browser APIs are used, so Node can test it.

// `<` and `>` are allowed: Wiley's older SICI DOIs contain them (`10.1002/(SICI)…<…>3.0.CO;2-E`).
const DOI_RE = /10\.\d{4,9}\/[^\s"'?#]+/i;
const ARXIV_NEW = /\b(\d{4}\.\d{4,5})(?:v\d+)?\b/;
const ARXIV_OLD = /\b([a-z-]+(?:\.[A-Z]{2})?\/\d{7})(?:v\d+)?\b/;
const PII_RE = /\/pii\/(S[0-9X]{16,17})/i;

export function normalizeDoi(raw) {
  if (!raw) return null;
  let s = String(raw).trim();
  try {
    s = decodeURIComponent(s);
  } catch {
    /* keep as is */
  }
  s = s.replace(/^doi:\s*/i, "").replace(/^https?:\/\/(dx\.)?doi\.org\//i, "");
  const m = DOI_RE.exec(s);
  if (!m) return null;
  return trimDoiTail(m[0]).replace(/\.pdf$/i, "").toLowerCase();
}

// Drop trailing punctuation, but keep a closing parenthesis that closes one inside the DOI
// (SICI-style DOIs such as `10.1002/(sici)…` can end with one).
function trimDoiTail(s) {
  const count = (ch) => s.split(ch).length - 1;
  for (;;) {
    const last = s.slice(-1);
    if (last && ".,;:]>".includes(last)) s = s.slice(0, -1);
    else if (last === ")" && count(")") > count("(")) s = s.slice(0, -1);
    else return s;
  }
}

export function normalizeArxiv(raw) {
  if (!raw) return null;
  const s = String(raw)
    .trim()
    .replace(/^arxiv:\s*/i, "");
  const m = ARXIV_NEW.exec(s) || ARXIV_OLD.exec(s);
  return m ? m[1] : null;
}

function safeUrl(u, base) {
  try {
    return new URL(u, base);
  } catch {
    return null;
  }
}

export function arxivFromUrl(url) {
  const u = safeUrl(url);
  if (!u || !/(^|\.)arxiv\.org$/i.test(u.hostname)) return null;
  const m = /^\/(?:abs|pdf|html)\/(.+?)(?:\.pdf)?\/?$/.exec(u.pathname);
  return m ? normalizeArxiv(m[1]) : null;
}

export function piiFromUrl(url) {
  const u = safeUrl(url);
  if (!u || !/(^|\.)sciencedirect\.com$/i.test(u.hostname)) return null;
  const m = PII_RE.exec(u.pathname);
  return m ? m[1].toUpperCase() : null;
}

const ATYPON_PREFIXES = Object.assign(Object.create(null), {
  "www.science.org": "10.1126",
  "science.org": "10.1126",
  "www.pnas.org": "10.1073",
  "pnas.org": "10.1073",
  "royalsocietypublishing.org": "10.1098",
  "www.royalsocietypublishing.org": "10.1098",
});

export function doiFromUrl(url) {
  const u = safeUrl(url);
  if (!u) return null;
  const host = u.hostname.toLowerCase();
  if (host === "doi.org" || host === "dx.doi.org") return normalizeDoi(u.pathname.slice(1));
  if (host === "journals.plos.org") return normalizeDoi(u.searchParams.get("id"));
  if (host === "www.nature.com" || host === "nature.com") {
    const m = /^\/articles\/([a-z0-9][a-z0-9-]*)/i.exec(u.pathname);
    return m && /^(s?\d|d\d)/i.test(m[1]) ? `10.1038/${m[1].toLowerCase()}` : null;
  }
  if (host === "www.frontiersin.org" || host === "frontiersin.org") {
    const m = /^\/(?:journals\/[^/]+\/)?articles\/(10\.3389\/[^/]+)(?:\/|$)/i.exec(u.pathname);
    return m ? normalizeDoi(m[1]) : null;
  }
  if (host === "peerj.com" || host === "www.peerj.com") {
    const plain = /^\/articles\/(\d+)(?:\.pdf)?(?:\/|$)/i.exec(u.pathname);
    if (plain) return `10.7717/peerj.${plain[1]}`;
    const sub = /^\/articles\/(cs|achem|ichem|ochem|pchem|matsci)-(\d+)(?:\.pdf)?(?:\/|$)/i.exec(u.pathname);
    return sub ? `10.7717/peerj-${sub[1].toLowerCase()}.${sub[2]}` : null;
  }
  if (host === "elifesciences.org" || host === "www.elifesciences.org" || host === "cdn.elifesciences.org") {
    const m = /^\/articles\/(\d{5,})(?:v\d+)?(?:\/|$)/i.exec(u.pathname);
    return m ? `10.7554/elife.${m[1]}` : null;
  }
  if (host === "www.biorxiv.org" || host === "biorxiv.org" || host === "www.medrxiv.org" || host === "medrxiv.org") {
    const m = /^\/content\/(10\.1101\/\d+(?:\.\d+)*)(?:v\d+)?(?:\.(?:full(?:\.pdf(?:\+html)?)?|abstract|pdf|article-info|article-metrics))?\/?$/i.exec(
      u.pathname,
    );
    return m ? m[1] : null;
  }
  if (host === "pubs.rsc.org") {
    const m = /^\/en\/content\/article(?:landing|html|pdf)\/\d{4}\/[a-z0-9-]+\/([a-z][a-z0-9]*\d[a-z0-9]*)(?:\.pdf)?\/?$/i.exec(
      u.pathname,
    );
    return m && m[1].length >= 6 ? `10.1039/${m[1].toLowerCase()}` : null;
  }
  if (host === "iopscience.iop.org") {
    const m = /^\/article\/(10\.\d{4,9}\/.+?)(?:\/(?:meta|pdf|ampdf))?\/?$/i.exec(u.pathname);
    return m ? normalizeDoi(m[1]) : null;
  }
  if (host === "journals.aps.org") {
    const m = /^\/[a-z0-9]+\/(?:abstract|pdf)\/(10\.1103\/[^/]+)\/?$/i.exec(u.pathname);
    return m ? normalizeDoi(m[1]) : null;
  }
  // The generic `/doi/` rule below would keep De Gruyter's `/html` and Emerald's `/full/html` view suffixes.
  if (["www.degruyter.com", "degruyter.com", "www.degruyterbrill.com", "degruyterbrill.com"].includes(host)) {
    const m = /^\/document\/doi\/(10\.\d{4,9}\/[^/]+)(?:\/(?:html|pdf|xml))?\/?$/i.exec(u.pathname);
    return m ? normalizeDoi(m[1]) : null;
  }
  if (host === "www.emerald.com" || host === "emerald.com") {
    const m = /^\/insight\/content\/doi\/(10\.\d{4,9}\/[^/]+)(?:\/full\/(?:html|pdf))?\/?$/i.exec(u.pathname);
    return m ? normalizeDoi(m[1]) : null;
  }
  if (host === "www.annualreviews.org" || host === "annualreviews.org") {
    const m = /^\/content\/journals\/(10\.1146\/[^/]+)\/?$/i.exec(u.pathname);
    if (m) return normalizeDoi(m[1]); // `/doi/...` pages fall through to the generic rule
  }
  // Copernicus: `<journal>.copernicus.org/articles/<volume>/<first page>/<year>/` is DOI `10.5194/<journal>-<volume>-<page>-<year>`.
  const copernicus = /^([a-z]{2,10})\.copernicus\.org$/.exec(host);
  if (copernicus && copernicus[1] !== "www") {
    const m = /^\/articles\/(\d{1,4})\/(\d{1,6})\/((?:19|20)\d{2})(?:\/(?:([a-z0-9.-]+)\.pdf)?)?$/i.exec(u.pathname);
    const suffix = m && `${copernicus[1]}-${m[1]}-${m[2]}-${m[3]}`;
    if (m && (!m[4] || m[4].toLowerCase() === suffix)) return `10.5194/${suffix}`; // a PDF must be this article's
  }
  // The BMJ (www.bmj.com only; other BMJ journals' URLs do not carry the DOI): `bmj-2023-076000`, older `bmj.g7647`.
  if (host === "www.bmj.com" || host === "bmj.com") {
    const m = /^\/content\/(?:bmj\/)?\d{1,4}\/(bmj-\d{4}-\d{6}|bmj\.[a-z]\d{1,6})(?:\.(?:full(?:\.pdf)?|abstract|long|short))?\/?$/i.exec(
      u.pathname,
    );
    if (m) return `10.1136/${m[1].toLowerCase()}`;
  }
  // Science (AAAS), PNAS and Royal Society Publishing: `/doi/[<view>/]<doi>` with the publisher's own prefix gives
  // the same DOI as the generic rule below. A supplementary file (`/doi/suppl/<doi>/suppl_file/<name>`) is not the
  // article, so it gives nothing (the generic rule would read the file name into the DOI). Other paths fall through.
  const atyponPrefix = ATYPON_PREFIXES[host];
  if (atyponPrefix) {
    if (/^\/doi\/suppl\/[^?#]*\/suppl_file\//i.test(u.pathname)) return null;
    const m = /^\/doi\/(?:(?:abs|full|pdf|epdf|pdfdirect|reader|epub)\/)?(10\.\d{4,9}\/[^/]+)\/?$/i.exec(u.pathname);
    const doi = m && normalizeDoi(m[1]);
    if (doi && doi.startsWith(`${atyponPrefix}/`)) return doi;
  }
  // Oxford Academic: pages published before an issue (and some continuous-publication ones) hold the DOI followed by
  // the site's numeric article id (`/<journal>/advance-article/doi/10.1093/<journal>/<suffix>/<id>[/<file>]`); the
  // generic rule below would keep that id. Only the `<prefix>/<journal>/<suffix>` shape of OUP's journal DOIs is
  // read; other shapes fall through as before. Issue-based URLs (`/article/<vol>/<issue>/<page>/<id>`) hold no DOI.
  if (host === "academic.oup.com") {
    const m = /^\/[a-z0-9_-]+\/(?:advance-)?article(?:-abstract|-pdf)?\/doi\/(10\.\d{4,9}\/[a-z0-9._-]+\/[a-z0-9._-]+)\/\d{5,}(?:\/[^/]+)?\/?$/i.exec(
      u.pathname,
    );
    if (m) return normalizeDoi(m[1]);
  }
  // SpringerLink also serves the PDF itself in the tab (`/content/pdf/<doi>.pdf`, no meta tags) and books.
  const springer = host === "link.springer.com" && /^\/(?:content\/pdf|epdf|book|rwe|referenceworkentry|protocol)\//.test(u.pathname);
  if (springer || /\/(?:doi|article|chapter)\//.test(u.pathname)) return normalizeDoi(u.pathname);
  return null;
}

function metasOf(input) {
  if (Array.isArray(input.metas)) return input.metas;
  if (typeof input.querySelectorAll === "function") {
    const out = [];
    for (const el of input.querySelectorAll("meta")) {
      const name = el.getAttribute("name") || el.getAttribute("property");
      if (name) out.push({ name, content: el.getAttribute("content") || "" });
    }
    return out;
  }
  return [];
}

function indexMetas(list) {
  const idx = new Map();
  for (const { name, content } of list) {
    if (!name || typeof content !== "string") continue;
    const key = name.trim().toLowerCase();
    const val = content.trim();
    if (!val) continue;
    if (!idx.has(key)) idx.set(key, []);
    idx.get(key).push(val);
  }
  return idx;
}

function pick(idx, ...keys) {
  for (const k of keys) {
    const v = idx.get(k);
    if (v && v.length) return v[0];
  }
  return null;
}

function pickAll(idx, ...keys) {
  for (const k of keys) {
    const v = idx.get(k);
    if (v && v.length) return v;
  }
  return [];
}

export function parseYear(raw) {
  if (!raw) return null;
  const m = /\b(1[5-9]\d{2}|20\d{2})\b/.exec(String(raw));
  return m ? Number(m[1]) : null;
}

function cleanAuthors(list) {
  const out = [];
  for (const a of list) {
    for (const part of a.split(";")) {
      const n = part.trim();
      if (n && !out.includes(n)) out.push(n);
    }
  }
  return out.slice(0, 100);
}

function hostIs(url, domain) {
  const u = safeUrl(url);
  return Boolean(u) && (u.hostname.toLowerCase() === domain || u.hostname.toLowerCase().endsWith(`.${domain}`));
}

// IEEE Xplore has no citation_* tags. The record is a JSON object assigned in an inline script
// (`xplGlobal.document.metadata={...};`); `script` is that script's text. Returns the same shape as <meta> tags.
export function ieeeMetas(script) {
  if (typeof script !== "string") return [];
  const at = script.indexOf("xplGlobal.document.metadata");
  const start = at < 0 ? -1 : script.indexOf("{", at);
  if (start < 0) return [];
  let md = null;
  let end = script.lastIndexOf("};");
  for (let tries = 0; tries < 20 && end > start && md === null; tries++) {
    try {
      md = JSON.parse(script.slice(start, end + 1));
    } catch {
      end = script.lastIndexOf("};", end - 1); // "};" inside a string, or more code after the object
    }
  }
  if (!md || typeof md !== "object") return [];
  const str = (v) => (typeof v === "string" || typeof v === "number" ? String(v).trim() : "");
  const out = [];
  const add = (name, v) => {
    if (str(v)) out.push({ name, content: str(v) });
  };
  add("citation_title", md.title || md.displayDocTitle);
  add("citation_doi", md.doi);
  add("citation_publication_date", md.publicationYear);
  add("citation_journal_title", md.publicationTitle || md.displayPublicationTitle);
  add("citation_abstract", md.abstract);
  for (const a of Array.isArray(md.authors) ? md.authors.slice(0, 100) : []) add("citation_author", a && a.name);
  const number = str(md.articleNumber);
  if (/^\d{1,12}$/.test(number)) {
    add("citation_pdf_url", `https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=${number}&ref=`);
  }
  return out;
}

// The ACM Digital Library writes dc.Creator as family name + given name with nothing between ("HintonGeoffrey E.").
// Split at the last lowercase-uppercase boundary, but only when the family name is a single word: "John McDonald"
// (a normal name) has a space before its boundary and is left alone.
export function splitJoinedName(name) {
  if (name.includes(",")) return name;
  let cut = -1;
  for (const m of name.matchAll(/\p{Ll}(?=\p{Lu})/gu)) cut = m.index + 1;
  if (cut < 0 || /\s/.test(name.slice(0, cut))) return name;
  return `${name.slice(0, cut)}, ${name.slice(cut).trim()}`;
}

export function extract(input) {
  const url = input.url || (input.location && input.location.href) || "";
  // Real <meta> tags come first, so they win over values read from the embedded record.
  const idx = indexMetas([...metasOf(input), ...(hostIs(url, "ieeexplore.ieee.org") ? ieeeMetas(input.embedded) : [])]);
  const acm = hostIs(url, "dl.acm.org");

  const title =
    pick(idx, "citation_title", "dc.title", "prism.title", "og:title", "twitter:title") ||
    (input.title ? String(input.title).trim() : null) ||
    null;
  const authors = cleanAuthors(
    pickAll(idx, "citation_author", "dc.creator", "dc.contributor", "citation_authors", "article:author"),
  ).map((a) => (acm ? splitJoinedName(a) : a));
  const year = parseYear(
    pick(
      idx,
      "citation_publication_date",
      "citation_date",
      "citation_online_date",
      "prism.publicationdate",
      "dc.date",
      "dc.date.issued",
      "article:published_time",
    ),
  );
  const venue = pick(
    idx,
    "citation_journal_title",
    "citation_conference_title",
    "prism.publicationname",
    "citation_book_title",
    "og:site_name",
  );

  const doi =
    normalizeDoi(pick(idx, "citation_doi", "prism.doi", "dc.identifier.doi", "bepress_citation_doi")) ||
    ["dc.identifier", "dc.identifier.uri", "dc.source"]
      .flatMap((k) => idx.get(k) || [])
      .map(normalizeDoi)
      .find(Boolean) ||
    doiFromUrl(url);
  const arxivId =
    normalizeArxiv(pick(idx, "citation_arxiv_id")) ||
    arxivFromUrl(url) ||
    arxivFromUrl(pick(idx, "citation_pdf_url") || "") ||
    arxivFromUrl(pick(idx, "citation_abstract_html_url") || "");
  const abstractRaw = pick(idx, "citation_abstract", "dc.description", "dcterms.abstract", "description", "og:description");
  const abstract = abstractRaw ? abstractRaw.slice(0, 50_000) : null; // the server's limit for abstracts
  const pii = piiFromUrl(url) || (pick(idx, "citation_pii") || "").toUpperCase() || null;

  let pdfUrl = null;
  const pdfRaw = pick(idx, "citation_pdf_url");
  if (pdfRaw) {
    const abs = safeUrl(pdfRaw, safeUrl(url) || undefined);
    if (abs && (abs.protocol === "https:" || abs.protocol === "http:")) pdfUrl = abs.href;
  } else if (arxivId && arxivFromUrl(url)) {
    pdfUrl = `https://arxiv.org/pdf/${arxivId}`;
  } else if (acm && doi) {
    pdfUrl = `https://dl.acm.org/doi/pdf/${doi}`; // the page has no citation_pdf_url; this is its own PDF link
  }

  const identifier = arxivId || doi || pii || null;
  return { found: Boolean(title || identifier), title, authors, year, venue, abstract, doi, arxivId, pii, identifier, pdfUrl, url };
}
