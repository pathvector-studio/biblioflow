import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  arxivFromUrl,
  doiFromUrl,
  extract,
  ieeeMetas,
  normalizeArxiv,
  normalizeDoi,
  parseYear,
  piiFromUrl,
  splitJoinedName,
} from "../src/extract.js";

const dir = join(dirname(fileURLToPath(import.meta.url)), "fixtures");

// Hand-rolled parser for the fixtures: the leading url comment, <meta> tags (attributes in any order, like
// collectPage reads them), and the inline script holding IEEE Xplore's record (page.js passes it as `embedded`).
const unescape = (s) =>
  s.replaceAll("&lt;", "<").replaceAll("&gt;", ">").replaceAll("&quot;", '"').replaceAll("&#39;", "'").replaceAll("&amp;", "&");
function load(name) {
  const html = readFileSync(join(dir, `${name}.html`), "utf8");
  const url = /<!-- url: (\S+) -->/.exec(html)[1];
  const metas = [];
  for (const tag of html.matchAll(/<meta\s([^>]*)>/g)) {
    const attrs = Object.fromEntries([...tag[1].matchAll(/([\w:-]+)="([^"]*)"/g)].map((a) => [a[1].toLowerCase(), unescape(a[2])]));
    const metaName = attrs.name || attrs.property;
    if (metaName && attrs.content) metas.push({ name: metaName, content: attrs.content });
  }
  // The fixtures are our own files: cut out the script around the record with plain string search (no tag regex).
  let embedded = null;
  const at = html.indexOf("xplGlobal.document.metadata");
  if (at >= 0) embedded = html.slice(html.indexOf(">", html.lastIndexOf("<script", at)) + 1, html.indexOf("</script", at));
  return { url, metas, embedded };
}

const cases = {
  sciencedirect: {
    title: "An Example Study of Fixture Handling",
    authors: ["Doe, Jane", "Roe, Richard"],
    year: 2020,
    doi: "10.1016/s0140-6736(20)30183-5",
    pii: "S0140673620301835",
    identifier: "10.1016/s0140-6736(20)30183-5",
    pdfUrl: "https://www.sciencedirect.com/science/article/pii/S0140673620301835/pdfft?isDTMRedir=true",
  },
  ieee: {
    year: 2021,
    doi: "10.1109/example.2021.9000000",
    identifier: "10.1109/example.2021.9000000",
    pdfUrl: "https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=9000000&ref=",
  },
  acm: {
    title: "A Fixture Paper on Clos Fabrics",
    authors: ["Carol Tester", "Dan Checker"],
    year: 2024,
    doi: "10.1145/3651890",
    pdfUrl: "https://dl.acm.org/doi/pdf/10.1145/3651890",
  },
  springer: { year: 2020, doi: "10.1007/s00000-020-0001-2", pdfUrl: "https://link.springer.com/content/pdf/10.1007/s00000-020-0001-2.pdf" },
  wiley: { year: 2019, doi: "10.1002/abc.12345", pdfUrl: "https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/abc.12345" },
  arxiv: {
    title: "Scalable BGP Routing in Clos Fabrics",
    year: 2024,
    arxivId: "2405.12345",
    identifier: "2405.12345",
    doi: null,
    pdfUrl: "https://arxiv.org/pdf/2405.12345v2",
  },
  nature: { year: 2021, doi: "10.1038/s41586-021-03819-2", venue: "Nature" },
  plos: {
    year: 2018,
    doi: "10.1371/journal.pone.0000001",
    pdfUrl: "https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.0000001&type=printable",
  },
  // Fixtures shaped like the current pages of the four priority publishers (made-up values, not fetched).
  "ieee-xplore": {
    title: "Fixture Routing for Example Data Center Networks",
    authors: ["Alice Example", "Bob Sample"],
    year: 2022,
    venue: "2022 Example Conference on Networking (ECN)",
    abstract: "We describe a fixture used only for tests.",
    doi: "10.1109/ecn.2022.9100001",
    identifier: "10.1109/ecn.2022.9100001",
    pdfUrl: "https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=9100001&ref=",
  },
  "acm-dl": {
    title: "Fixture Load Balancing for Example Fabrics",
    authors: ["Tester, Carol", "Checker, Dan Q."],
    year: 2024,
    abstract: "An abstract written for this fixture.",
    doi: "10.1145/3651890.3672245",
    identifier: "10.1145/3651890.3672245",
    pdfUrl: "https://dl.acm.org/doi/pdf/10.1145/3651890.3672245",
  },
  "springer-chapter": {
    title: "Fixture Chapter on Example Verification",
    authors: ["Mustermann, Max", "Musterfrau, Erika"],
    year: 2020,
    venue: "International Example Conference",
    abstract: "Chapter abstract for the fixture.",
    doi: "10.1007/978-3-030-00001-1_2",
    identifier: "10.1007/978-3-030-00001-1_2",
    pdfUrl: "https://link.springer.com/content/pdf/10.1007/978-3-030-00001-1_2.pdf",
  },
  "wiley-sici": {
    title: "An Older Wiley Style Fixture",
    authors: ["Erin Example"],
    year: 1997,
    venue: "Example Journal of Fixtures",
    abstract: "Abstract text for the older Wiley fixture.",
    doi: "10.1002/(sici)0000-0000(199706)35:4<405::aid-abc1>3.0.co;2-g",
    identifier: "10.1002/(sici)0000-0000(199706)35:4<405::aid-abc1>3.0.co;2-g",
    pdfUrl: "https://onlinelibrary.wiley.com/doi/pdf/10.1002/(SICI)0000-0000(199706)35:4%3C405::AID-ABC1%3E3.0.CO;2-G",
  },
  // Additional OA publishers using standard citation_* meta tags and public URL conventions.
  frontiers: {
    title: "A Frontiers Style Fixture on Distributed Queues",
    authors: ["Alice Example", "Bob Sample"],
    year: 2024,
    venue: "Frontiers in Computer Science",
    abstract: "Synthetic abstract for the Frontiers fixture.",
    doi: "10.3389/fcomp.2024.1234567",
    identifier: "10.3389/fcomp.2024.1234567",
    pdfUrl: "https://www.frontiersin.org/journals/computer-science/articles/10.3389/fcomp.2024.1234567/pdf",
  },
  mdpi: {
    title: "An MDPI Style Fixture on Low-Power Sensors",
    authors: ["Carol Example", "Dan Sample"],
    year: 2024,
    venue: "Electronics",
    abstract: "Synthetic abstract for the MDPI fixture.",
    doi: "10.3390/electronics13040701",
    identifier: "10.3390/electronics13040701",
    pdfUrl: "https://www.mdpi.com/2079-9292/13/4/701/pdf",
  },
  peerj: {
    title: "A PeerJ Style Fixture on Open Reproducibility",
    authors: ["Erin Example", "Frank Sample"],
    year: 2023,
    venue: "PeerJ",
    abstract: "Synthetic abstract for the PeerJ fixture.",
    doi: "10.7717/peerj.12345",
    identifier: "10.7717/peerj.12345",
    pdfUrl: "https://peerj.com/articles/12345.pdf",
  },
  elife: {
    title: "An eLife Style Fixture on Cellular Signaling",
    authors: ["Grace Example", "Henry Sample"],
    year: 2023,
    venue: "eLife",
    abstract: "Synthetic abstract for the eLife fixture.",
    doi: "10.7554/elife.85111",
    identifier: "10.7554/elife.85111",
    pdfUrl: "https://cdn.elifesciences.org/articles/85111/elife-85111-v2.pdf",
  },
  jmir: {
    title: "A JMIR Style Fixture on Telehealth Usability",
    authors: ["Iris Example", "Jude Sample"],
    year: 2024,
    venue: "Journal of Medical Internet Research",
    abstract: "Synthetic abstract for the JMIR fixture.",
    doi: "10.2196/50123",
    identifier: "10.2196/50123",
    pdfUrl: "https://www.jmir.org/2024/1/e50123/PDF",
  },
  // Additional publisher and preprint shapes based on documented URL formats and citation_*/dc.* meta tags.
  biorxiv: {
    title: "Fixture Preprint on Cellular Dynamics",
    authors: ["Alice Example", "Bob Sample"],
    year: 2024,
    venue: "bioRxiv",
    abstract: "Abstract text for the bioRxiv fixture.",
    doi: "10.1101/2024.05.01.592001",
    identifier: "10.1101/2024.05.01.592001",
    pdfUrl: "https://www.biorxiv.org/content/10.1101/2024.05.01.592001v2.full.pdf",
  },
  medrxiv: {
    title: "Fixture Clinical Cohort Analysis",
    authors: ["Clara Example", "David Sample"],
    year: 2024,
    venue: "medRxiv",
    abstract: "Abstract text for the medRxiv fixture.",
    doi: "10.1101/2024.06.10.24308700",
    identifier: "10.1101/2024.06.10.24308700",
    pdfUrl: "https://www.medrxiv.org/content/10.1101/2024.06.10.24308700v1.full.pdf",
  },
  pmc: {
    title: "Fixture Open Access Biomedical Study",
    authors: ["Eva Example", "Frank Sample"],
    year: 2023,
    venue: "Example Journal of Biomedicine",
    abstract: "Abstract text for the PubMed Central fixture.",
    doi: "10.1000/pmc.example.2023.01",
    identifier: "10.1000/pmc.example.2023.01",
    pdfUrl: "https://pmc.ncbi.nlm.nih.gov/articles/PMC0000001/pdf/example-article.pdf",
  },
  tandfonline: {
    title: "Fixture Study on Historical Methods",
    authors: ["Grace Example", "Henry Sample"],
    year: 2023,
    venue: "Example Journal of Humanities",
    abstract: "Abstract text for the Taylor and Francis fixture.",
    doi: "10.1080/00000000.2023.0000001",
    identifier: "10.1080/00000000.2023.0000001",
    pdfUrl: null,
  },
  sage: {
    title: "Fixture Survey on Organizational Learning",
    authors: ["Irene Example", "Jack Sample"],
    year: 2023,
    venue: "Example Organization Studies",
    abstract: "Abstract text for the Sage Journals fixture.",
    doi: "10.1177/0000000023000001",
    identifier: "10.1177/0000000023000001",
    pdfUrl: "https://journals.sagepub.com/doi/pdf/10.1177/0000000023000001",
  },
  "oxford-academic": {
    title: "Fixture Genome Sequence Analysis",
    authors: ["Example, Karen", "Sample, Leo"],
    year: 2023,
    venue: "Example Nucleic Research",
    abstract: "Abstract text for the Oxford Academic fixture.",
    doi: "10.1093/example/gkac001",
    identifier: "10.1093/example/gkac001",
    pdfUrl: "https://academic.oup.com/example-journal/article-pdf/51/1/123/48000000/gkac001.pdf",
  },
  "oxford-academic-advance": {
    title: "Fixture Advance Article on Sequence Alignment",
    authors: ["Example, Mira", "Sample, Noel"],
    year: 2024,
    venue: "Example Nucleic Research",
    abstract: "Abstract text for the Oxford Academic advance article fixture.",
    doi: "10.1093/example/gkae001",
    identifier: "10.1093/example/gkae001",
    pdfUrl: "https://academic.oup.com/example-journal/advance-article-pdf/doi/10.1093/example/gkae001/50000001/gkae001.pdf",
  },
  "cambridge-core": {
    title: "Fixture Study on Formal Logic",
    authors: ["Mona Example", "Nathan Sample"],
    year: 2022,
    venue: "Example Review of Logic",
    abstract: "Abstract text for the Cambridge Core fixture.",
    doi: "10.1017/s000000002200001x",
    identifier: "10.1017/s000000002200001x",
    pdfUrl:
      "https://www.cambridge.org/core/services/aop-cambridge-core/content/view/fixture-item-0001/S000000002200001Xa.pdf/fixture-study.pdf",
  },
  // Chemistry and physics publishers using standard citation_*/dc.* meta tags and public URL conventions.
  acs: {
    title: "Fixture Study on Catalytic Surface Reactions",
    authors: ["Alice Example", "Bob Sample"],
    year: 2024,
    venue: "Journal of the American Chemical Society",
    abstract: "Synthetic abstract for the ACS Publications fixture.",
    doi: "10.1021/jacs.4c00001",
    identifier: "10.1021/jacs.4c00001",
    pdfUrl: "https://pubs.acs.org/doi/pdf/10.1021/jacs.4c00001",
  },
  rsc: {
    title: "Fixture Synthesis of Porous Coordination Polymers",
    authors: ["Carol Example", "Dan Sample"],
    year: 2024,
    venue: "Chemical Science",
    abstract: "Synthetic abstract for the Royal Society of Chemistry fixture.",
    doi: "10.1039/d4sc00001a",
    identifier: "10.1039/d4sc00001a",
    pdfUrl: "https://pubs.rsc.org/en/content/articlepdf/2024/sc/d4sc00001a",
  },
  iop: {
    title: "Fixture Transport in Layered Semiconductor Nanowires",
    authors: ["Erin Example", "Frank Sample"],
    year: 2024,
    venue: "Nanotechnology",
    abstract: "Synthetic abstract for the IOP Publishing fixture.",
    doi: "10.1088/1361-6528/ad0001",
    identifier: "10.1088/1361-6528/ad0001",
    pdfUrl: "https://iopscience.iop.org/article/10.1088/1361-6528/ad0001/pdf",
  },
  aip: {
    title: "Fixture Study on Thin-Film Conductivity",
    authors: ["Example, Grace", "Sample, Henry"],
    year: 2024,
    venue: "Journal of Applied Physics",
    abstract: "Synthetic abstract for the AIP Publishing fixture.",
    doi: "10.1063/5.0190001",
    identifier: "10.1063/5.0190001",
    pdfUrl: "https://pubs.aip.org/aip/jap/article-pdf/135/1/015101/19000001/015101_1_5.0190001.pdf",
  },
  // Physics, review, humanities, and social-science publishers using standard citation_* meta tags.
  aps: {
    title: "Fixture Observation of Coherent Spin Transport",
    authors: ["Ivy Example", "Jack Sample"],
    year: 2024,
    venue: "Physical Review Letters",
    abstract: "Synthetic abstract for the American Physical Society fixture.",
    doi: "10.1103/physrevlett.132.010001",
    identifier: "10.1103/physrevlett.132.010001",
    pdfUrl: "https://journals.aps.org/prl/pdf/10.1103/PhysRevLett.132.010001",
  },
  "annual-reviews": {
    title: "Fixture Review of Protein Folding Models",
    authors: ["Kate Example", "Liam Sample"],
    year: 2024,
    venue: "Annual Review of Example Science",
    abstract: "Synthetic abstract for the Annual Reviews fixture.",
    doi: "10.1146/annurev-fixture-010124-000001",
    identifier: "10.1146/annurev-fixture-010124-000001",
    pdfUrl: null,
  },
  degruyter: {
    title: "Fixture Analysis of Historical Linguistic Corpora",
    authors: ["Example, Maya", "Sample, Noah"],
    year: 2024,
    venue: "Example Journal of Linguistics",
    abstract: "Synthetic abstract for the De Gruyter fixture.",
    doi: "10.1515/fixture-2024-0001",
    identifier: "10.1515/fixture-2024-0001",
    pdfUrl: "https://www.degruyter.com/document/doi/10.1515/fixture-2024-0001/pdf",
  },
  emerald: {
    title: "Fixture Study of Library Information Services",
    authors: ["Olivia Example", "Peter Sample"],
    year: 2024,
    venue: "Example Journal of Documentation",
    abstract: "Synthetic abstract for the Emerald Insight fixture.",
    doi: "10.1108/fix-01-2024-0001",
    identifier: "10.1108/fix-01-2024-0001",
    pdfUrl: "https://www.emerald.com/insight/content/doi/10.1108/FIX-01-2024-0001/full/pdf",
  },
  // Japanese platforms (whose URLs hold no DOI, so the meta tags are the only source), geoscience, and medicine.
  jstage: {
    title: "フィクスチャによる経路制御の評価",
    authors: ["例 太郎", "試験 花子"],
    year: 2024,
    venue: "Example Journal of Information Processing",
    abstract: "J-STAGE フィクスチャ用の合成アブストラクト。",
    doi: "10.2197/fixturejournal.32.1",
    identifier: "10.2197/fixturejournal.32.1",
    arxivId: null,
    pii: null,
    pdfUrl: "https://www.jstage.jst.go.jp/article/fixturejournal/32/0/32_1/_pdf",
  },
  "cinii-research": {
    title: "Fixture Survey of Academic Library Catalogues",
    authors: ["Example, Rin", "Sample, Sora"],
    year: 2023,
    venue: "Example Bulletin of Library Science",
    abstract: "Synthetic abstract for the CiNii Research fixture.",
    doi: "10.20651/fixture.2023.0001",
    identifier: "10.20651/fixture.2023.0001",
    arxivId: null,
    pdfUrl: null,
  },
  copernicus: {
    title: "Fixture Measurements of Aerosol Optical Depth",
    authors: ["Example, Quinn", "Sample, Rosa"],
    year: 2024,
    venue: "Atmospheric Chemistry and Physics",
    abstract: "Synthetic abstract for the Copernicus Publications fixture.",
    doi: "10.5194/acp-24-1-2024",
    identifier: "10.5194/acp-24-1-2024",
    pdfUrl: "https://acp.copernicus.org/articles/24/1/2024/acp-24-1-2024.pdf",
  },
  bmj: {
    title: "Fixture Trial of Example Interventions in Primary Care",
    authors: ["Sam Example", "Tara Sample"],
    year: 2024,
    venue: "BMJ",
    abstract: "Synthetic abstract for the BMJ fixture.",
    doi: "10.1136/bmj-2023-076000",
    identifier: "10.1136/bmj-2023-076000",
    pdfUrl: "https://www.bmj.com/content/bmj/384/bmj-2023-076000.full.pdf",
  },
  // General-science society publishers whose pages carry the DOI in `/doi/<doi>` URLs.
  science: {
    title: "Fixture Measurement of Example Quantum Coherence",
    authors: ["Uma Example", "Victor Sample"],
    year: 2024,
    venue: "Science",
    abstract: "Synthetic abstract for the Science fixture.",
    doi: "10.1126/science.adf0001",
    identifier: "10.1126/science.adf0001",
    arxivId: null,
    pii: null,
    pdfUrl: null,
  },
  pnas: {
    title: "Fixture Model of Example Population Dynamics",
    authors: ["Wendy Example", "Xavier Sample"],
    year: 2023,
    venue: "Proceedings of the National Academy of Sciences",
    abstract: "Synthetic abstract for the PNAS fixture.",
    doi: "10.1073/pnas.2300001120",
    identifier: "10.1073/pnas.2300001120",
    pdfUrl: null,
  },
  "royal-society": {
    title: "Fixture Survey of Example Seabird Foraging",
    authors: ["Yara Example", "Zane Sample"],
    year: 2024,
    venue: "Royal Society Open Science",
    abstract: "Synthetic abstract for the Royal Society Publishing fixture.",
    doi: "10.1098/rsos.240001",
    identifier: "10.1098/rsos.240001",
    pdfUrl: null,
  },
};

for (const [name, expected] of Object.entries(cases)) {
  test(`extract: ${name}`, () => {
    const r = extract(load(name));
    assert.equal(r.found, true);
    for (const [k, v] of Object.entries(expected)) assert.deepEqual(r[k], v, `${name}.${k}`);
    assert.ok(r.identifier, "has an identifier");
    assert.ok(r.title, "has a title");
  });
}

test("extract: URL-only fallbacks (no meta tags)", () => {
  assert.equal(extract({ url: "https://www.sciencedirect.com/science/article/abs/pii/S0925231220309978", metas: [] }).pii, "S0925231220309978");
  assert.equal(extract({ url: "https://arxiv.org/pdf/2405.12345v3.pdf", metas: [] }).arxivId, "2405.12345");
  assert.equal(extract({ url: "https://arxiv.org/abs/cs/0601001v2", metas: [] }).arxivId, "cs/0601001");
  assert.equal(extract({ url: "https://doi.org/10.1145/3651890", metas: [] }).doi, "10.1145/3651890");
  assert.equal(extract({ url: "https://dx.doi.org/10.1145%2F3651890", metas: [] }).doi, "10.1145/3651890");
  assert.equal(extract({ url: "https://www.nature.com/articles/s41586-021-03819-2", metas: [] }).doi, "10.1038/s41586-021-03819-2");
  assert.equal(extract({ url: "https://example.com/blog/post", metas: [] }).found, false);
});

test("extract: og:title and document title are fallbacks, arXiv abs page derives the PDF", () => {
  const r = extract({ url: "https://arxiv.org/abs/2405.12345", metas: [{ name: "og:title", content: "Only OG" }] });
  assert.equal(r.title, "Only OG");
  assert.equal(r.pdfUrl, "https://arxiv.org/pdf/2405.12345");
  assert.equal(extract({ url: "https://x.example/a", metas: [], title: "Tab title" }).title, "Tab title");
});

test("extract: accepts a document-like object", () => {
  const els = [
    { getAttribute: (k) => ({ name: "citation_doi", content: "10.1/abc.def" })[k] ?? null },
    { getAttribute: (k) => ({ property: "og:title", content: "T" })[k] ?? null },
  ];
  const doc = { location: { href: "https://x.example/p" }, querySelectorAll: () => els };
  const r = extract(doc);
  assert.equal(r.title, "T");
  assert.equal(r.doi, null); // "10.1" is not a valid registrant prefix
  els[0] = { getAttribute: (k) => ({ name: "citation_doi", content: "https://doi.org/10.1234/ABC.def." })[k] ?? null };
  assert.equal(extract(doc).doi, "10.1234/abc.def");
});

test("extract: ignores non-http citation_pdf_url", () => {
  const r = extract({ url: "https://x.example/p", metas: [{ name: "citation_pdf_url", content: "javascript:alert(1)" }, { name: "citation_title", content: "T" }] });
  assert.equal(r.pdfUrl, null);
});

test("normalizeDoi / normalizeArxiv", () => {
  assert.equal(normalizeDoi("doi:10.1038/S41586-021-03819-2"), "10.1038/s41586-021-03819-2");
  assert.equal(normalizeDoi("not a doi"), null);
  assert.equal(normalizeDoi("10.1016/j.x.2020.01.001.pdf"), "10.1016/j.x.2020.01.001");
  assert.equal(normalizeArxiv("arXiv:2405.12345v4"), "2405.12345");
  assert.equal(normalizeArxiv(""), null);
});

// ---- shapes seen on the real sites (2026-11), which differ from the tidy fixtures above
test("extract: IEEE Xplore without citation_* tags reads the embedded record", () => {
  const record = {
    userInfo: { institute: false, note: "a }; inside a string" },
    authors: [{ name: "Kaiming He", firstName: "Kaiming", lastName: "He" }, { name: "Xiangyu Zhang" }, { name: 7 }, null],
    articleNumber: "7780459",
    pdfUrl: "/stamp/stamp.jsp?tp=&arnumber=7780459",
    publicationYear: "2016",
    publicationTitle: "2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR)",
    title: "Deep Residual Learning for Image Recognition",
    doi: "10.1109/CVPR.2016.90",
  };
  const embedded = `var xplGlobal = xplGlobal || {};\nxplGlobal.document.metadata=${JSON.stringify(record)};\nxplGlobal.other={"a":1};\n`;
  const r = extract({
    url: "https://ieeexplore.ieee.org/document/7780459",
    metas: [{ name: "og:title", content: "Deep Residual Learning for Image Recognition" }],
    title: "Deep Residual Learning for Image Recognition | IEEE Conference Publication | IEEE Xplore",
    embedded,
  });
  assert.equal(r.identifier, "10.1109/cvpr.2016.90");
  assert.equal(r.title, "Deep Residual Learning for Image Recognition");
  assert.deepEqual(r.authors, ["Kaiming He", "Xiangyu Zhang", "7"]);
  assert.equal(r.year, 2016);
  assert.equal(r.venue, "2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR)");
  assert.equal(r.pdfUrl, "https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=7780459&ref=");
});

test("extract: the embedded record is ignored off IEEE Xplore and when it is not JSON", () => {
  const embedded = 'xplGlobal.document.metadata={"doi":"10.1109/EVIL.1","title":"Planted"};';
  assert.equal(extract({ url: "https://example.com/paper", metas: [], embedded }).identifier, null);
  const broken = extract({ url: "https://ieeexplore.ieee.org/document/1", metas: [], title: "T", embedded: "xplGlobal.document.metadata={oops};" });
  assert.equal(broken.identifier, null);
  assert.equal(broken.title, "T");
  const odd = 'xplGlobal.document.metadata={"doi":"10.1109/X.1","articleNumber":"12&x=1"};';
  assert.equal(extract({ url: "https://ieeexplore.ieee.org/document/1", metas: [], embedded: odd }).pdfUrl, null);
});

test("extract: ACM Digital Library (joined author names, no citation_pdf_url)", () => {
  const r = extract({
    url: "https://dl.acm.org/doi/10.1145/3065386",
    metas: [
      { name: "citation_journal_title", content: "Communications of the ACM" },
      { name: "dc.Title", content: "ImageNet classification with deep convolutional neural networks" },
      { name: "dc.Creator", content: "KrizhevskyAlex " },
      { name: "dc.Creator", content: "SutskeverIlya " },
      { name: "dc.Creator", content: "HintonGeoffrey E. " },
      { name: "dc.Date", content: "2017-05-24" },
      { name: "dc.Identifier", content: "3065386" },
      { name: "dc.Identifier", content: "10.1145/3065386" },
    ],
  });
  assert.equal(r.identifier, "10.1145/3065386");
  assert.deepEqual(r.authors, ["Krizhevsky, Alex", "Sutskever, Ilya", "Hinton, Geoffrey E."]);
  assert.equal(r.pdfUrl, "https://dl.acm.org/doi/pdf/10.1145/3065386");
});

test("splitJoinedName leaves ordinary names alone", async () => {
  const { splitJoinedName } = await import("../src/extract.js");
  assert.equal(splitJoinedName("McDonaldJohn"), "McDonald, John");
  assert.equal(splitJoinedName("John McDonald"), "John McDonald");
  assert.equal(splitJoinedName("Carol Tester"), "Carol Tester");
  assert.equal(splitJoinedName("Tester, Carol"), "Tester, Carol");
  assert.equal(splitJoinedName("山田太郎"), "山田太郎");
});

// ---- boundary tests: malformed/missing values, host checks, fallbacks, caps

test("normalizeDoi: empty, malformed encoding, punctuation, registrant bounds", () => {
  for (const bad of [null, undefined, "", "   ", "%ZZ", "10.123/short", "10.1234567890/toolong"]) {
    assert.equal(normalizeDoi(bad), null, String(bad));
  }
  assert.equal(normalizeDoi("10.1234/min-prefix"), "10.1234/min-prefix");
  assert.equal(normalizeDoi("10.123456789/max-prefix"), "10.123456789/max-prefix");
  assert.equal(normalizeDoi("http://dx.doi.org/10.1145/3651890"), "10.1145/3651890");
  assert.equal(normalizeDoi("10.1145/3651890.,;:)]"), "10.1145/3651890");
  assert.equal(normalizeDoi("10.1145/3651890.PDF."), "10.1145/3651890");
  assert.equal(normalizeDoi("10.1145/3651890?ref=1#top"), "10.1145/3651890");
  // Malformed percent-encoding falls back to raw string without throwing.
  assert.equal(normalizeDoi("10.1145/3651890%E0%A4%A"), "10.1145/3651890%e0%a4%a");
});

test("normalizeArxiv and arxivFromUrl: formats, subdomains, look-alike hosts", () => {
  for (const bad of [null, undefined, "", "   ", "123.456", "2405.123456"]) {
    assert.equal(normalizeArxiv(bad), null, String(bad));
  }
  assert.equal(normalizeArxiv("2405.1234"), "2405.1234");
  assert.equal(normalizeArxiv("ARXIV: 2405.12345v1"), "2405.12345");
  assert.equal(normalizeArxiv("math.AG/0601001v3"), "math.AG/0601001");
  assert.equal(normalizeArxiv("hep-th/9901001"), "hep-th/9901001");

  assert.equal(arxivFromUrl("https://arxiv.org/html/2405.12345v1"), "2405.12345");
  assert.equal(arxivFromUrl("https://arxiv.org/abs/2405.12345/"), "2405.12345");
  assert.equal(arxivFromUrl("https://export.arxiv.org/abs/2405.12345"), "2405.12345");
  assert.equal(arxivFromUrl("https://evilarxiv.org/abs/2405.12345"), null);
  assert.equal(arxivFromUrl("https://arxiv.org/list/cs.AI/recent"), null);
  assert.equal(arxivFromUrl("not a url"), null);
});

test("piiFromUrl and doiFromUrl: host boundaries, lengths, generic paths", () => {
  assert.equal(piiFromUrl("https://www.sciencedirect.com/science/article/pii/s014067362030183x"), "S014067362030183X");
  assert.equal(piiFromUrl("https://www.sciencedirect.com/science/article/pii/S01406736203018351"), "S01406736203018351");
  assert.equal(piiFromUrl("https://www.sciencedirect.com/science/article/pii/S014067362030183"), null);
  assert.equal(piiFromUrl("https://evilsciencedirect.com/science/article/pii/S0140673620301835"), null);
  assert.equal(piiFromUrl("not a url"), null);

  assert.equal(doiFromUrl("https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0000001"), "10.1371/journal.pone.0000001");
  assert.equal(doiFromUrl("https://journals.plos.org/plosone/article"), null);
  assert.equal(doiFromUrl("https://nature.com/articles/d41586-024-00001-0"), "10.1038/d41586-024-00001-0");
  assert.equal(doiFromUrl("https://www.nature.com/articles/editorial-note"), null);
  assert.equal(doiFromUrl("https://link.springer.com/chapter/10.1007/978-3-030-00001-1_2"), "10.1007/978-3-030-00001-1_2");
  assert.equal(doiFromUrl("https://onlinelibrary.wiley.com/doi/full/10.1002/abc.12345"), "10.1002/abc.12345");
  assert.equal(doiFromUrl("https://link.springer.com/article/10.1007/s00000-020-0001-2"), "10.1007/s00000-020-0001-2");
  assert.equal(doiFromUrl("https://example.com/blog/10.1145/3651890"), null);
  assert.equal(doiFromUrl("not a url"), null);
});

test("parseYear: bounds and formats", () => {
  for (const bad of [null, undefined, "", "n.d.", "1499", "2100", 1499, 2100]) {
    assert.equal(parseYear(bad), null, String(bad));
  }
  assert.equal(parseYear("1500"), 1500);
  assert.equal(parseYear("2099"), 2099);
  assert.equal(parseYear("2024/05/12"), 2024);
  assert.equal(parseYear("2024-05-12T00:00:00Z"), 2024);
  assert.equal(parseYear("May 2020"), 2020);
  assert.equal(parseYear(2024), 2024);
});

test("extract: missing/malformed metas, fallbacks, priorities, and author cap", () => {
  const empty = extract({ url: "https://example.com/empty" });
  assert.equal(empty.found, false);
  assert.equal(empty.title, null);
  assert.deepEqual(empty.authors, []);
  assert.equal(empty.identifier, null);

  // Malformed meta entries are ignored without throwing; identifier-only still sets found=true.
  const idOnly = extract({
    url: "https://example.com/p",
    metas: [
      { name: "", content: "ignored" },
      { name: "citation_title", content: "   " },
      { name: "citation_title", content: null },
      { name: "citation_title", content: 123 },
      { name: "citation_pii", content: "s0140673620301835" },
    ],
  });
  assert.equal(idOnly.found, true);
  assert.equal(idOnly.title, null);
  assert.equal(idOnly.pii, "S0140673620301835");
  assert.equal(idOnly.identifier, "S0140673620301835");

  // Identifier priority: arXiv > DOI > PII; relative PDF URL resolved against page URL; venue fallback.
  const prio = extract({
    url: "https://journal.example/article/1",
    metas: [
      { name: "citation_title", content: "Priority Paper" },
      { name: "citation_doi", content: "10.1145/3651890" },
      { name: "citation_arxiv_id", content: "2405.12345v2" },
      { name: "citation_pii", content: "S0140673620301835" },
      { name: "citation_pdf_url", content: "/content/paper.pdf" },
      { name: "citation_conference_title", content: "SIGCOMM" },
    ],
  });
  assert.equal(prio.identifier, "2405.12345");
  assert.equal(prio.doi, "10.1145/3651890");
  assert.equal(prio.pii, "S0140673620301835");
  assert.equal(prio.pdfUrl, "https://journal.example/content/paper.pdf");
  assert.equal(prio.venue, "SIGCOMM");

  // arXiv ID discovered from citation_abstract_html_url does not auto-derive pdfUrl off arxiv.org.
  const fromAbstract = extract({
    url: "https://mirror.example/paper",
    metas: [{ name: "citation_abstract_html_url", content: "https://arxiv.org/abs/2405.12345" }],
  });
  assert.equal(fromAbstract.arxivId, "2405.12345");
  assert.equal(fromAbstract.pdfUrl, null);

  // Non-http(s) citation_pdf_url schemes are rejected.
  for (const badPdf of ["data:application/pdf,abc", "file:///tmp/a.pdf", "ftp://example.com/a.pdf"]) {
    const r = extract({ url: "https://example.com/p", metas: [{ name: "citation_pdf_url", content: badPdf }] });
    assert.equal(r.pdfUrl, null, badPdf);
  }

  // Semicolon-separated authors are split, deduplicated, and capped at 100.
  const many = Array.from({ length: 105 }, (_, i) => `Author ${i}`);
  const rAuthors = extract({
    url: "https://example.com/p",
    metas: [
      { name: "citation_authors", content: "Doe, Jane; ; Roe, Richard; Doe, Jane" },
    ],
  });
  assert.deepEqual(rAuthors.authors, ["Doe, Jane", "Roe, Richard"]);
  const rCap = extract({
    url: "https://example.com/p",
    metas: many.map((name) => ({ name: "citation_author", content: name })),
  });
  assert.equal(rCap.authors.length, 100);
  assert.equal(rCap.authors[0], "Author 0");
  assert.equal(rCap.authors[99], "Author 99");
});

test("ieeeMetas and splitJoinedName: edge cases and host scoping", () => {
  assert.deepEqual(ieeeMetas(null), []);
  assert.deepEqual(ieeeMetas("var x = 1;"), []);
  assert.deepEqual(ieeeMetas("xplGlobal.document.metadata = 42;"), []);

  // displayDocTitle / displayPublicationTitle fallbacks, 12-digit vs 13-digit articleNumber, >100 authors cap.
  const manyAuthors = Array.from({ length: 105 }, (_, i) => ({ name: `A${i}` }));
  const rec12 = {
    displayDocTitle: "Fallback Title",
    displayPublicationTitle: "Fallback Venue",
    articleNumber: 123456789012,
    authors: manyAuthors,
  };
  const metas12 = ieeeMetas(`xplGlobal.document.metadata=${JSON.stringify(rec12)};`);
  assert.equal(metas12.find((m) => m.name === "citation_title")?.content, "Fallback Title");
  assert.equal(metas12.find((m) => m.name === "citation_journal_title")?.content, "Fallback Venue");
  assert.equal(
    metas12.find((m) => m.name === "citation_pdf_url")?.content,
    "https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=123456789012&ref=",
  );
  assert.equal(metas12.filter((m) => m.name === "citation_author").length, 100);

  const rec13 = { title: "T", articleNumber: "1234567890123", authors: "not-an-array" };
  const metas13 = ieeeMetas(`xplGlobal.document.metadata=${JSON.stringify(rec13)};`);
  assert.equal(metas13.find((m) => m.name === "citation_pdf_url"), undefined);

  // Real <meta> tags win over embedded record; look-alike host is ignored.
  const embedded = 'xplGlobal.document.metadata={"doi":"10.1109/EMB.1","title":"Embedded Title"};';
  const wins = extract({
    url: "https://ieeexplore.ieee.org/document/1",
    metas: [{ name: "citation_title", content: "Meta Title" }],
    embedded,
  });
  assert.equal(wins.title, "Meta Title");
  assert.equal(wins.doi, "10.1109/emb.1");
  assert.equal(extract({ url: "https://evilieeexplore.ieee.org/document/1", metas: [], embedded }).doi, null);

  // splitJoinedName Unicode & host scoping (only dl.acm.org).
  assert.equal(splitJoinedName(""), "");
  assert.equal(splitJoinedName("MüllerHans"), "Müller, Hans");
  assert.equal(splitJoinedName("SMITH"), "SMITH");
  assert.equal(splitJoinedName("smith"), "smith");
  const offAcm = extract({
    url: "https://evildl.acm.org/doi/10.1145/3065386",
    metas: [{ name: "dc.Creator", content: "HintonGeoffrey" }],
  });
  assert.deepEqual(offAcm.authors, ["HintonGeoffrey"]);
  assert.equal(offAcm.pdfUrl, null);
});

// ---- the PDF itself open in the tab: no meta tags, only the URL (background.js still calls extract)
test("extract: publisher PDF URLs alone still give the DOI", () => {
  const ids = {
    "https://link.springer.com/content/pdf/10.1007/s00000-020-0001-2.pdf": "10.1007/s00000-020-0001-2",
    "https://link.springer.com/content/pdf/10.1007/978-3-030-00001-1_2.pdf?pdf=inline%20link": "10.1007/978-3-030-00001-1_2",
    "https://link.springer.com/book/10.1007/978-3-030-00001-1": "10.1007/978-3-030-00001-1",
    "https://link.springer.com/rwe/10.1007/978-3-030-00002-8_5-1": "10.1007/978-3-030-00002-8_5-1",
    "https://link.springer.com/protocol/10.1007/978-1-0000-0000-0_3": "10.1007/978-1-0000-0000-0_3",
    "https://onlinelibrary.wiley.com/doi/epdf/10.1002/abc.12345": "10.1002/abc.12345",
    "https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/abc.12345?download=true": "10.1002/abc.12345",
    "https://agupubs.onlinelibrary.wiley.com/doi/pdf/10.1029/2020GL000001": "10.1029/2020gl000001",
    "https://dl.acm.org/doi/pdf/10.1145/3651890.3672245": "10.1145/3651890.3672245",
    "https://dl.acm.org/doi/epdf/10.1145/3651890": "10.1145/3651890",
    "https://www.nature.com/articles/s41586-021-03819-2.pdf": "10.1038/s41586-021-03819-2",
  };
  for (const [url, doi] of Object.entries(ids)) {
    const r = extract({ url, metas: [] });
    assert.equal(r.doi, doi, url);
    assert.equal(r.identifier, doi, url);
    assert.equal(r.found, true, url);
  }
  // Other SpringerLink paths and the same paths on another host are not read as DOIs.
  assert.equal(doiFromUrl("https://link.springer.com/journal/10.1007"), null);
  assert.equal(doiFromUrl("https://example.com/content/pdf/10.1007/s00000-020-0001-2.pdf"), null);
  assert.equal(doiFromUrl("https://example.com/book/10.1007/978-3-030-00001-1"), null);
  // IEEE's PDF viewer has only the article number, which the server does not resolve: no identifier (known gap).
  assert.equal(extract({ url: "https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&arnumber=9100001", metas: [] }).identifier, null);
});

test("normalizeDoi: SICI DOIs with < > ( ) ; and balanced trailing parentheses", () => {
  const sici = "10.1002/(sici)0000-0000(199706)35:4<405::aid-abc1>3.0.co;2-g";
  assert.equal(normalizeDoi("10.1002/(SICI)0000-0000(199706)35:4<405::AID-ABC1>3.0.CO;2-G"), sici);
  assert.equal(normalizeDoi("doi:10.1002/(SICI)0000-0000(199706)35:4%3C405::AID-ABC1%3E3.0.CO;2-G"), sici);
  assert.equal(doiFromUrl("https://onlinelibrary.wiley.com/doi/10.1002/(SICI)0000-0000(199706)35:4%3C405::AID-ABC1%3E3.0.CO;2-G"), sici);
  // A ")" that closes one inside the DOI stays; an unmatched one (prose around the DOI) goes.
  assert.equal(normalizeDoi("10.1000/abc(1)"), "10.1000/abc(1)");
  assert.equal(normalizeDoi("(see 10.1000/abc(1))."), "10.1000/abc(1)");
  assert.equal(normalizeDoi("(10.1016/S0140-6736(20)30183-5)"), "10.1016/s0140-6736(20)30183-5");
  assert.equal(normalizeDoi("<10.1145/3651890>"), "10.1145/3651890");
  assert.equal(normalizeDoi("10.1145/3651890>.,"), "10.1145/3651890");
});

test("extract: abstract from meta tags, priority and cap", () => {
  const base = { url: "https://example.com/p" };
  assert.equal(extract({ ...base, metas: [{ name: "og:description", content: "OG" }] }).abstract, "OG");
  assert.equal(
    extract({ ...base, metas: [{ name: "og:description", content: "OG" }, { name: "citation_abstract", content: "Full" }] }).abstract,
    "Full",
  );
  assert.equal(extract({ ...base, metas: [{ name: "DC.Description", content: "DC" }, { name: "description", content: "D" }] }).abstract, "DC");
  assert.equal(extract({ ...base, metas: [] }).abstract, null);
  assert.equal(extract({ ...base, metas: [{ name: "citation_abstract", content: "x".repeat(60_000) }] }).abstract.length, 50_000);
});

test("extract: Frontiers, PeerJ, and eLife URL-only fallbacks and non-matching pages", () => {
  const urls = {
    "https://www.frontiersin.org/journals/computer-science/articles/10.3389/fcomp.2024.1234567/full": "10.3389/fcomp.2024.1234567",
    "https://www.frontiersin.org/journals/computer-science/articles/10.3389/fcomp.2024.1234567/pdf": "10.3389/fcomp.2024.1234567",
    "https://www.frontiersin.org/articles/10.3389/fnins.2023.1000001/full": "10.3389/fnins.2023.1000001",
    "https://frontiersin.org/articles/10.3389/fnins.2023.1000001/pdf": "10.3389/fnins.2023.1000001",
    "https://peerj.com/articles/12345/": "10.7717/peerj.12345",
    "https://www.peerj.com/articles/12345.pdf": "10.7717/peerj.12345",
    "https://peerj.com/articles/cs-1234/": "10.7717/peerj-cs.1234",
    "https://peerj.com/articles/cs-1234.pdf": "10.7717/peerj-cs.1234",
    "https://peerj.com/articles/matsci-42/": "10.7717/peerj-matsci.42",
    "https://elifesciences.org/articles/85111": "10.7554/elife.85111",
    "https://www.elifesciences.org/articles/85111/figures": "10.7554/elife.85111",
    "https://elifesciences.org/articles/85111v2": "10.7554/elife.85111",
    "https://cdn.elifesciences.org/articles/85111/elife-85111-v2.pdf": "10.7554/elife.85111",
  };
  for (const [url, doi] of Object.entries(urls)) {
    assert.equal(doiFromUrl(url), doi, url);
  }
});

test("extract: bioRxiv, medRxiv, Taylor & Francis, and Sage URL-only fallbacks", () => {
  const ids = {
    "https://www.biorxiv.org/content/10.1101/2024.05.01.592001v1": "10.1101/2024.05.01.592001",
    "https://www.biorxiv.org/content/10.1101/2024.05.01.592001v2.full": "10.1101/2024.05.01.592001",
    "https://www.biorxiv.org/content/10.1101/2024.05.01.592001v2.full.pdf": "10.1101/2024.05.01.592001",
    "https://www.biorxiv.org/content/10.1101/2024.05.01.592001v2.full.pdf+html": "10.1101/2024.05.01.592001",
    "https://www.biorxiv.org/content/10.1101/2024.05.01.592001v1.abstract": "10.1101/2024.05.01.592001",
    "https://www.biorxiv.org/content/10.1101/2024.05.01.592001v1.article-info": "10.1101/2024.05.01.592001",
    "https://biorxiv.org/content/10.1101/123456v1": "10.1101/123456",
    "https://www.biorxiv.org/content/10.1101/2024.05.01.592001": "10.1101/2024.05.01.592001",
    "https://www.medrxiv.org/content/10.1101/2024.06.10.24308700v1": "10.1101/2024.06.10.24308700",
    "https://www.medrxiv.org/content/10.1101/2024.06.10.24308700v1.full.pdf": "10.1101/2024.06.10.24308700",
    "https://medrxiv.org/content/10.1101/2024.06.10.24308700v3.full.pdf+html": "10.1101/2024.06.10.24308700",
    "https://www.tandfonline.com/doi/pdf/10.1080/00000000.2023.0000001?needAccess=true": "10.1080/00000000.2023.0000001",
    "https://www.tandfonline.com/doi/epdf/10.1080/00000000.2023.0000001": "10.1080/00000000.2023.0000001",
    "https://journals.sagepub.com/doi/pdf/10.1177/0000000023000001": "10.1177/0000000023000001",
    "https://journals.sagepub.com/doi/epub/10.1177/0000000023000001": "10.1177/0000000023000001",
  };
  for (const [url, doi] of Object.entries(ids)) {
    const r = extract({ url, metas: [] });
    assert.equal(r.doi, doi, url);
    assert.equal(r.identifier, doi, url);
    assert.equal(r.found, true, url);
  }

  // Unrelated pages on these hosts, look-alike hosts, and non-publisher URLs must not pick up a DOI.
  const noDoi = [
    "https://www.frontiersin.org/journals/computer-science",
    "https://www.frontiersin.org/articles/editorial-guidelines",
    "https://www.frontiersin.org/journals/computer-science/articles/not-a-doi/full",
    "https://evilfrontiersin.org/articles/10.3389/fcomp.2024.1234567/full",
    "https://peerj.com/articles/",
    "https://peerj.com/articles/about/",
    "https://peerj.com/articles/unknown-1234/",
    "https://peerj.com/blog/post/12345/",
    "https://evilpeerj.com/articles/12345/",
    "https://elifesciences.org/articles",
    "https://elifesciences.org/articles/123",
    "https://elifesciences.org/articles/editorial",
    "https://elifesciences.org/about/people",
    "https://evilelifesciences.org/articles/85111",
    "https://www.mdpi.com/2079-9292/13/4/701/pdf",
    "https://www.jmir.org/2024/1/e50123/PDF",
    "https://example.com/articles/10.3389/fcomp.2024.1234567/full",
    "https://example.com/articles/85111",
    "https://news.example.org/2024/06/12/science-update",
    "https://docs.example.org/guide?ref=10.3389/fcomp.2024.1234567",
  ];
  for (const url of noDoi) {
    assert.equal(doiFromUrl(url), null, url);
    const r = extract({ url, metas: [{ name: "og:title", content: "Unrelated Page" }] });
    assert.equal(r.doi, null, url);
    assert.equal(r.identifier, null, url);
  }
});

test("extract: non-DOI dc.identifier does not shadow a DOI in dc.identifier.uri", () => {
  const r = extract({
    url: "https://pmc.ncbi.nlm.nih.gov/articles/PMC0000001/",
    metas: [
      { name: "dc.title", content: "Fixture With URI Fallback" },
      { name: "dc.identifier", content: "PMC0000001" },
      { name: "dc.identifier.uri", content: "https://doi.org/10.1000/uri.fallback.1" },
    ],
  });
  assert.equal(r.doi, "10.1000/uri.fallback.1");
  assert.equal(r.identifier, "10.1000/uri.fallback.1");
});

test("extract: unrelated pages and non-article paths do not pick up a DOI", () => {
  const noDoiUrls = [
    "https://example.com/blog/post",
    "https://example.com/content/10.1101/2024.05.01.592001v1",
    "https://evilbiorxiv.org/content/10.1101/2024.05.01.592001v1",
    "https://evilmedrxiv.org/content/10.1101/2024.06.10.24308700v1",
    "https://www.biorxiv.org/content/about-biorxiv",
    "https://www.biorxiv.org/collection/bioinformatics",
    "https://www.biorxiv.org/content/10.1101/2024.05.01.592001v1/supplementary",
    "https://www.medrxiv.org/search/example",
    "https://pmc.ncbi.nlm.nih.gov/articles/PMC0000001/",
    "https://academic.oup.com/example-journal/article/51/1/123/6999999",
    "https://www.cambridge.org/core/journals/example-review/article/fixture-study/fixture-item-0001",
    "https://www.tandfonline.com/journals/example",
    "https://journals.sagepub.com/home/example",
    "https://en.wikipedia.org/wiki/Digital_object_identifier",
    "https://docs.example.org/guide/10.1101/overview",
  ];
  for (const url of noDoiUrls) {
    assert.equal(doiFromUrl(url), null, `doiFromUrl(${url})`);
    const r = extract({ url, metas: [] });
    assert.equal(r.doi, null, `extract(${url}).doi`);
    assert.equal(r.identifier, null, `extract(${url}).identifier`);
    assert.equal(r.found, false, `extract(${url}).found`);
  }

  // Prose mentioning a DOI in title or description meta tags is not extracted as a DOI.
  const prose = extract({
    url: "https://example.com/notes/reading-list",
    metas: [
      { name: "og:title", content: "Notes on 10.1101/2024.05.01.592001" },
      { name: "description", content: "See https://doi.org/10.1080/00000000.2023.0000001 for background." },
    ],
  });
  assert.equal(prose.doi, null);
  assert.equal(prose.identifier, null);
});

test("extract: ACS, RSC, IOP, and AIP URL-only fallbacks and non-matching pages", () => {
  const ids = {
    "https://pubs.acs.org/doi/10.1021/jacs.4c00001": "10.1021/jacs.4c00001",
    "https://pubs.acs.org/doi/full/10.1021/jacs.4c00001": "10.1021/jacs.4c00001",
    "https://pubs.acs.org/doi/abs/10.1021/jacs.4c00001": "10.1021/jacs.4c00001",
    "https://pubs.acs.org/doi/pdf/10.1021/jacs.4c00001": "10.1021/jacs.4c00001",
    "https://pubs.acs.org/doi/epdf/10.1021/jacs.4c00001?ref=article_openPDF": "10.1021/jacs.4c00001",
    "https://pubs.rsc.org/en/content/articlelanding/2024/sc/d4sc00001a": "10.1039/d4sc00001a",
    "https://pubs.rsc.org/en/content/articlehtml/2024/sc/d4sc00001a": "10.1039/d4sc00001a",
    "https://pubs.rsc.org/en/content/articlepdf/2024/sc/d4sc00001a": "10.1039/d4sc00001a",
    "https://pubs.rsc.org/en/content/articlepdf/2024/sc/D4SC00001A/": "10.1039/d4sc00001a",
    "https://iopscience.iop.org/article/10.1088/1361-6528/ad0001": "10.1088/1361-6528/ad0001",
    "https://iopscience.iop.org/article/10.1088/1361-6528/ad0001/meta": "10.1088/1361-6528/ad0001",
    "https://iopscience.iop.org/article/10.1088/1361-6528/ad0001/pdf": "10.1088/1361-6528/ad0001",
    "https://iopscience.iop.org/article/10.1088/1361-6528/ad0001/ampdf": "10.1088/1361-6528/ad0001",
    "https://iopscience.iop.org/article/10.3847/1538-4357/ad0001/pdf": "10.3847/1538-4357/ad0001",
    "https://pubs.aip.org/doi/10.1063/5.0190001": "10.1063/5.0190001",
    "https://aip.scitation.org/doi/pdf/10.1063/5.0190001": "10.1063/5.0190001",
  };
  for (const [url, doi] of Object.entries(ids)) {
    assert.equal(doiFromUrl(url), doi, url);
    const r = extract({ url, metas: [] });
    assert.equal(r.doi, doi, url);
    assert.equal(r.identifier, doi, url);
    assert.equal(r.found, true, url);
  }

  const noDoi = [
    "https://pubs.acs.org/journal/jacsat",
    "https://pubs.acs.org/toc/jacsat/current",
    "https://pubs.rsc.org/en/journals/journal/sc",
    "https://pubs.rsc.org/en/content/articlelanding/2024/sc/about",
    "https://pubs.rsc.org/en/content/articlelanding/2024/sc/v1",
    "https://pubs.rsc.org/en/content/ebook/978-1-00000-000-0",
    "https://evilpubs.rsc.org/en/content/articlelanding/2024/sc/d4sc00001a",
    "https://example.com/en/content/articlelanding/2024/sc/d4sc00001a",
    "https://iopscience.iop.org/journal/1361-6528",
    "https://iopscience.iop.org/issue/1361-6528/35/1",
    "https://iopscience.iop.org/article/editorial-note",
    "https://iopscience.iop.org/article/10.1088/",
    "https://pubs.aip.org/aip/jap/article/135/1/015101/3000001/Fixture-Study-on-Thin-Film-Conductivity",
    "https://pubs.aip.org/aip/jap/article-pdf/135/1/015101/19000001/015101_1_5.0190001.pdf",
    "https://pubs.aip.org/aip/jap/issue/135/1",
    "https://blog.example.org/chemistry/review?ref=10.1021/jacs.4c00001",
    "https://example.org/news/2024/physics-highlights",
  ];
  for (const url of noDoi) {
    assert.equal(doiFromUrl(url), null, `doiFromUrl(${url})`);
    const r = extract({ url, metas: [{ name: "og:title", content: "Unrelated Page" }] });
    assert.equal(r.doi, null, `extract(${url}).doi`);
    assert.equal(r.identifier, null, `extract(${url}).identifier`);
  }
});

test("extract: APS, Annual Reviews, De Gruyter, and Emerald URL-only fallbacks and non-matching pages", () => {
  const ids = {
    "https://journals.aps.org/prl/abstract/10.1103/PhysRevLett.132.010001": "10.1103/physrevlett.132.010001",
    "https://journals.aps.org/prl/pdf/10.1103/PhysRevLett.132.010001": "10.1103/physrevlett.132.010001",
    "https://journals.aps.org/prb/abstract/10.1103/PhysRevB.109.000001/": "10.1103/physrevb.109.000001",
    "https://link.aps.org/doi/10.1103/PhysRevLett.132.010001": "10.1103/physrevlett.132.010001",
    "https://www.annualreviews.org/content/journals/10.1146/annurev-fixture-010124-000001": "10.1146/annurev-fixture-010124-000001",
    "https://www.annualreviews.org/doi/10.1146/annurev-fixture-010124-000001": "10.1146/annurev-fixture-010124-000001",
    "https://www.annualreviews.org/doi/pdf/10.1146/annurev-fixture-010124-000001": "10.1146/annurev-fixture-010124-000001",
    "https://www.degruyter.com/document/doi/10.1515/fixture-2024-0001/html": "10.1515/fixture-2024-0001",
    "https://www.degruyter.com/document/doi/10.1515/fixture-2024-0001/pdf": "10.1515/fixture-2024-0001",
    "https://www.degruyter.com/document/doi/10.1515/fixture-2024-0001": "10.1515/fixture-2024-0001",
    "https://www.degruyter.com/document/doi/10.1515/9783110000001/html?lang=en": "10.1515/9783110000001",
    "https://www.degruyterbrill.com/document/doi/10.1515/fixture-2024-0001/html": "10.1515/fixture-2024-0001",
    "https://www.emerald.com/insight/content/doi/10.1108/FIX-01-2024-0001/full/html": "10.1108/fix-01-2024-0001",
    "https://www.emerald.com/insight/content/doi/10.1108/FIX-01-2024-0001/full/pdf?title=fixture": "10.1108/fix-01-2024-0001",
    "https://www.emerald.com/insight/content/doi/10.1108/FIX-01-2024-0001": "10.1108/fix-01-2024-0001",
  };
  for (const [url, doi] of Object.entries(ids)) {
    assert.equal(doiFromUrl(url), doi, url);
    const r = extract({ url, metas: [] });
    assert.equal(r.doi, doi, url);
    assert.equal(r.identifier, doi, url);
    assert.equal(r.found, true, url);
  }

  // Listing, search, and unknown sub-pages on these hosts, look-alike hosts, and foreign DOI prefixes give nothing.
  const noDoi = [
    "https://journals.aps.org/prl/",
    "https://journals.aps.org/prl/issues/132/1",
    "https://journals.aps.org/prl/abstract/10.1000/not-aps",
    "https://journals.aps.org/prl/abstract/10.1103/PhysRevLett.132.010001/supplemental",
    "https://evil-journals.aps.org/prl/abstract/10.1103/PhysRevLett.132.010001",
    "https://www.annualreviews.org/content/journals/fixture",
    "https://www.annualreviews.org/content/journals/10.1000/not-annual-reviews",
    "https://www.degruyter.com/journal/key/fixture/html",
    "https://www.degruyter.com/document/doi/10.1515/fixture-2024-0001/downloadpdf/extra",
    "https://www.degruyter.com/search?query=10.1515/fixture-2024-0001",
    "https://www.emerald.com/insight/publication/issn/0000-0000",
    "https://www.emerald.com/insight/search?q=10.1108/FIX-01-2024-0001",
    "https://www.emerald.com/insight/content/doi/10.1108/FIX-01-2024-0001/full/html/extra",
    "https://example.com/insight/content/journals/fixture",
  ];
  for (const url of noDoi) {
    assert.equal(doiFromUrl(url), null, `doiFromUrl(${url})`);
    const r = extract({ url, metas: [{ name: "og:title", content: "Unrelated Page" }] });
    assert.equal(r.doi, null, `extract(${url}).doi`);
    assert.equal(r.identifier, null, `extract(${url}).identifier`);
  }
});

test("extract: J-STAGE, CiNii Research, Copernicus, and BMJ URL-only fallbacks and non-matching pages", () => {
  const ids = {
    "https://acp.copernicus.org/articles/24/1/2024/": "10.5194/acp-24-1-2024",
    "https://acp.copernicus.org/articles/24/1/2024": "10.5194/acp-24-1-2024",
    "https://acp.copernicus.org/articles/24/1/2024/acp-24-1-2024.pdf": "10.5194/acp-24-1-2024",
    "https://gmd.copernicus.org/articles/9/1937/2016/": "10.5194/gmd-9-1937-2016",
    "https://essd.copernicus.org/articles/16/123/2024/essd-16-123-2024.pdf": "10.5194/essd-16-123-2024",
    "https://www.bmj.com/content/384/bmj-2023-076000": "10.1136/bmj-2023-076000",
    "https://www.bmj.com/content/384/bmj-2023-076000.full": "10.1136/bmj-2023-076000",
    "https://www.bmj.com/content/384/bmj-2023-076000.abstract": "10.1136/bmj-2023-076000",
    "https://www.bmj.com/content/bmj/384/bmj-2023-076000.full.pdf": "10.1136/bmj-2023-076000",
    "https://www.bmj.com/content/349/bmj.g7647": "10.1136/bmj.g7647",
    "https://www.bmj.com/content/bmj/349/bmj.g7647.full.pdf": "10.1136/bmj.g7647",
  };
  for (const [url, doi] of Object.entries(ids)) {
    assert.equal(doiFromUrl(url), doi, url);
    const r = extract({ url, metas: [] });
    assert.equal(r.doi, doi, url);
    assert.equal(r.identifier, doi, url);
    assert.equal(r.found, true, url);
  }

  // J-STAGE and CiNii Research URLs carry no DOI; article pages without meta tags, listings, searches, the other
  // BMJ journals (whose URLs do not hold the DOI), look-alike hosts, and mismatched Copernicus PDFs give nothing.
  const noDoi = [
    "https://www.jstage.jst.go.jp/article/fixturejournal/32/0/32_1/_article/-char/ja/",
    "https://www.jstage.jst.go.jp/article/fixturejournal/32/0/32_1/_pdf/-char/en",
    "https://www.jstage.jst.go.jp/browse/fixturejournal/-char/ja/",
    "https://www.jstage.jst.go.jp/result/global/-char/ja/?globalSearchKey=10.2197/fixturejournal.32.1",
    "https://cir.nii.ac.jp/crid/1390000000000000001",
    "https://cir.nii.ac.jp/all?q=10.20651/fixture.2023.0001",
    "https://cir.nii.ac.jp/articles?q=fixture",
    "https://acp.copernicus.org/",
    "https://acp.copernicus.org/articles/24/issue1.html",
    "https://acp.copernicus.org/articles/24/1/2024/acp-24-2-2024.pdf",
    "https://acp.copernicus.org/articles/24/1/2024/acp-24-1-2024-supplement.pdf",
    "https://acp.copernicus.org/articles/24/1/2024/extra/",
    "https://acp.copernicus.org/preprints/",
    "https://www.copernicus.org/articles/24/1/2024/",
    "https://acp.copernicus.org.example.com/articles/24/1/2024/",
    "https://evilcopernicus.org/articles/24/1/2024/",
    "https://www.bmj.com/",
    "https://www.bmj.com/content/384/8001",
    "https://www.bmj.com/content/384/bmj-2023-076000/rapid-responses",
    "https://www.bmj.com/search/advanced/title%3A10.1136",
    "https://bmjopen.bmj.com/content/14/1/e070000",
    "https://bmjopen.bmj.com/content/bmjopen/14/1/e070000.full.pdf",
    "https://evilbmj.com/content/384/bmj-2023-076000",
  ];
  for (const url of noDoi) {
    assert.equal(doiFromUrl(url), null, `doiFromUrl(${url})`);
    const r = extract({ url, metas: [{ name: "og:title", content: "Unrelated Page" }] });
    assert.equal(r.doi, null, `extract(${url}).doi`);
    assert.equal(r.identifier, null, `extract(${url}).identifier`);
  }

  // A CiNii Research record without a DOI is still found by its title, with no identifier invented from the CRID.
  const cinii = extract({
    url: "https://cir.nii.ac.jp/crid/1390000000000000001",
    metas: [
      { name: "citation_title", content: "Fixture Record Without a DOI" },
      { name: "citation_publication_date", content: "2023" },
    ],
  });
  assert.equal(cinii.found, true);
  assert.equal(cinii.doi, null);
  assert.equal(cinii.arxivId, null);
  assert.equal(cinii.identifier, null);
});

test("extract: Science, PNAS, and Royal Society Publishing URL-only fallbacks and non-matching pages", () => {
  const ids = {
    "https://www.science.org/doi/10.1126/science.adf0001": "10.1126/science.adf0001",
    "https://www.science.org/doi/full/10.1126/science.adf0001": "10.1126/science.adf0001",
    "https://www.science.org/doi/abs/10.1126/science.adf0001": "10.1126/science.adf0001",
    "https://www.science.org/doi/pdf/10.1126/science.adf0001": "10.1126/science.adf0001",
    "https://www.science.org/doi/epdf/10.1126/science.adf0001": "10.1126/science.adf0001",
    "https://www.science.org/doi/10.1126/sciadv.adk0001": "10.1126/sciadv.adk0001",
    "https://science.org/doi/10.1126/scirobotics.adk0002/": "10.1126/scirobotics.adk0002",
    "https://www.pnas.org/doi/10.1073/pnas.2300001120": "10.1073/pnas.2300001120",
    "https://www.pnas.org/doi/full/10.1073/pnas.2300001120": "10.1073/pnas.2300001120",
    "https://www.pnas.org/doi/pdf/10.1073/pnas.2300001120?download=true": "10.1073/pnas.2300001120",
    "https://www.pnas.org/doi/epdf/10.1073/pnas.2300001120": "10.1073/pnas.2300001120",
    "https://royalsocietypublishing.org/doi/10.1098/rsos.240001": "10.1098/rsos.240001",
    "https://royalsocietypublishing.org/doi/full/10.1098/rspa.2024.0001": "10.1098/rspa.2024.0001",
    "https://royalsocietypublishing.org/doi/pdf/10.1098/rstb.2023.0001": "10.1098/rstb.2023.0001",
    "https://royalsocietypublishing.org/doi/epdf/10.1098/rsif.2024.0001": "10.1098/rsif.2024.0001",
  };
  for (const [url, doi] of Object.entries(ids)) {
    assert.equal(doiFromUrl(url), doi, url);
    const r = extract({ url, metas: [] });
    assert.equal(r.doi, doi, url);
    assert.equal(r.identifier, doi, url);
    assert.equal(r.found, true, url);
  }

  // Journal homes, tables of contents, searches, and supplementary files (not the article itself) give nothing.
  // Cell Press URLs hold a PII-style item number (`S0092-8674(23)00001-0`), not the DOI, so they give nothing either.
  const noDoi = [
    "https://www.science.org/",
    "https://www.science.org/journal/science",
    "https://www.science.org/toc/science/383/6678",
    "https://www.science.org/action/doSearch?AllField=10.1126%2Fscience.adf0001",
    "https://www.science.org/doi/suppl/10.1126/science.adf0001/suppl_file/science.adf0001_sm.pdf",
    "https://www.pnas.org/toc/pnas/current",
    "https://www.pnas.org/action/doSearch?AllField=10.1073%2Fpnas.2300001120",
    "https://www.pnas.org/doi/suppl/10.1073/pnas.2300001120/suppl_file/pnas.2300001120.sapp.pdf",
    "https://royalsocietypublishing.org/journal/rsos",
    "https://royalsocietypublishing.org/toc/rsos/11/3",
    "https://royalsocietypublishing.org/action/doSearch?AllField=10.1098%2Frsos.240001",
    "https://royalsocietypublishing.org/doi/suppl/10.1098/rsos.240001/suppl_file/rsos240001supp1.pdf",
    "https://www.cell.com/cell/fulltext/S0092-8674(23)00001-0",
    "https://www.cell.com/cell/pdf/S0092-8674(23)00001-0.pdf",
    "https://www.cell.com/cell/home",
  ];
  for (const url of noDoi) {
    assert.equal(doiFromUrl(url), null, `doiFromUrl(${url})`);
    const r = extract({ url, metas: [{ name: "og:title", content: "Unrelated Page" }] });
    assert.equal(r.doi, null, `extract(${url}).doi`);
    assert.equal(r.identifier, null, `extract(${url}).identifier`);
  }

  // Only supplementary files change: the supplement landing page keeps the article DOI, and a DOI of another
  // registrant on these hosts falls through to the generic `/doi/` rule as before.
  assert.equal(doiFromUrl("https://www.science.org/doi/suppl/10.1126/science.adf0001"), "10.1126/science.adf0001");
  assert.equal(doiFromUrl("https://www.pnas.org/doi/10.1000/fixture.1"), "10.1000/fixture.1");
  // Look-alike hosts do not get the host rule.
  assert.equal(doiFromUrl("https://evilscience.org/toc/science/383/6678"), null);
  assert.equal(doiFromUrl("https://www.science.org.example.com/journal/science"), null);
  assert.equal(doiFromUrl("https://pnas.org.example.com/toc/pnas/current"), null);
});

test("extract: Oxford Academic, Taylor & Francis, and Sage URL-only fallbacks and non-matching pages", () => {
  const ids = {
    // Before, the generic `/doi/` rule kept OUP's numeric article id (`10.1093/example/gkae001/7600001`).
    "https://academic.oup.com/example-journal/advance-article/doi/10.1093/example/gkae001/7600001": "10.1093/example/gkae001",
    "https://academic.oup.com/example-journal/advance-article/doi/10.1093/example/gkae001/7600001/": "10.1093/example/gkae001",
    "https://academic.oup.com/example-journal/advance-article-abstract/doi/10.1093/example/gkae001/7600001": "10.1093/example/gkae001",
    "https://academic.oup.com/example-journal/advance-article-pdf/doi/10.1093/example/gkae001/50000001/gkae001.pdf":
      "10.1093/example/gkae001",
    "https://academic.oup.com/example-journal/article/doi/10.1093/example/gkae001/7600001?login=false": "10.1093/example/gkae001",
    "https://academic.oup.com/example-endo/advance-article/doi/10.1210/example/dgae001/7600002": "10.1210/example/dgae001",
    // Shapes the OUP rule does not read fall through to the generic rule, as before.
    "https://academic.oup.com/example-journal/advance-article/doi/10.1093/example/gkae001": "10.1093/example/gkae001",
    // Atypon view pages of Taylor & Francis and Sage go through the generic `/doi/` rule.
    "https://www.tandfonline.com/doi/full/10.1080/00000000.2023.0000001": "10.1080/00000000.2023.0000001",
    "https://www.tandfonline.com/doi/abs/10.1080/00000000.2023.0000001?journalCode=fixture": "10.1080/00000000.2023.0000001",
    "https://journals.sagepub.com/doi/full/10.1177/0000000023000001": "10.1177/0000000023000001",
    "https://journals.sagepub.com/doi/abs/10.1177/0000000023000001": "10.1177/0000000023000001",
  };
  for (const [url, doi] of Object.entries(ids)) {
    assert.equal(doiFromUrl(url), doi, url);
    const r = extract({ url, metas: [] });
    assert.equal(r.doi, doi, url);
    assert.equal(r.identifier, doi, url);
    assert.equal(r.found, true, url);
  }

  // The advance article fixture without its citation_doi still gives the DOI from the URL alone.
  const page = load("oxford-academic-advance");
  const noMetaDoi = extract({ ...page, metas: page.metas.filter((m) => m.name !== "citation_doi") });
  assert.equal(noMetaDoi.doi, "10.1093/example/gkae001");
  assert.equal(noMetaDoi.identifier, "10.1093/example/gkae001");

  // Issue-based OUP URLs, Cambridge Core, ScienceDirect, MDPI, and JMIR URLs hold no DOI that can be read reliably;
  // listings, searches, and look-alike hosts give nothing.
  const noDoi = [
    "https://academic.oup.com/example-journal/article/51/1/123/6999999",
    "https://academic.oup.com/example-journal/article-pdf/51/1/123/48000000/gkac001.pdf",
    "https://academic.oup.com/example-journal/advance-articles",
    "https://academic.oup.com/example-journal/issue/51/1",
    "https://academic.oup.com/example-journal/search-results?q=10.1093/example/gkae001",
    "https://academic.oup.com/journals",
    "https://www.cambridge.org/core/journals/example-review/article/fixture-study/fixture-item-0001",
    "https://www.cambridge.org/core/journals/example-review/issue/fixture-issue-0001",
    "https://www.cambridge.org/core/search?q=10.1017/fix.2024.1",
    "https://www.sciencedirect.com/journal/example-journal",
    "https://www.sciencedirect.com/search?qs=10.1016/j.example.2024.000001",
    "https://www.mdpi.com/2079-9292/13/4/701",
    "https://www.jmir.org/2024/1/e50123",
    "https://www.tandfonline.com/action/doSearch?AllField=10.1080/00000000.2023.0000001",
    "https://www.tandfonline.com/toc/fixture/current",
    "https://journals.sagepub.com/toc/fixture/1/1",
    "https://journals.sagepub.com/action/doSearch?AllField=10.1177/0000000023000001",
    "https://academic.oup.com.example.com/example-journal/advance-article/example/gkae001/7600001",
    "https://example.com/example-journal/advance-article/example/gkae001/7600001",
  ];
  for (const url of noDoi) {
    assert.equal(doiFromUrl(url), null, `doiFromUrl(${url})`);
    const r = extract({ url, metas: [{ name: "og:title", content: "Unrelated Page" }] });
    assert.equal(r.doi, null, `extract(${url}).doi`);
    assert.equal(r.identifier, null, `extract(${url}).identifier`);
  }

  // The OUP rule is scoped to academic.oup.com: on other hosts the generic rule reads the path as before.
  assert.equal(
    doiFromUrl("https://academic.oup.com.example.com/j/advance-article/doi/10.1093/example/gkae001/7600001"),
    "10.1093/example/gkae001/7600001",
  );
});
