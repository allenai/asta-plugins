---
name: patents
description: Look up, BM25-search, and trace citations for US patents (grants and applications) via the S2 public API. Use to pull patent context into a session, e.g. find patents on a topic, fetch a patent's full detail by UCID, or list patents that cite a given paper.
allowed-tools: Bash(asta patents *) Bash(asta papers get *)
---

# Patent Lookup

targeted lookups over us patents via `asta patents`.
patents share the s2 public api with papers.
auth and config are the same as the `semantic-scholar` skill.

## When to Use This Skill

- a specific patent by ucid, or its claims or brief summary
- keyword search across title, abstract, brief summary, claims, and party names
- which patents cite a given paper (outbound citations)
- patent context for a task: prior art, assignee activity, paper-to-patent impact

ranking is **bm25 only**.
there is no semantic or vector search.
phrase queries as keywords, not questions.

## What the Corpus Holds

us only.
other offices (ep, wo, cn, jp) are a 404.

each record's `source` says how complete it is:

| `source` | covers | text |
|---|---|---|
| `uspto` | utility and plant grants from 2002, applications from 2001 | full: abstract, claims, brief summary |
| `docdb` | grants back to the 1960s, older utility grants, design and reissue patents | bibliographic only: no claims, brief summary or assignees, abstract sometimes |

a `docdb` record still has its title, dates, inventors, cpc codes and citation counts.
search matches text, so `docdb` records rarely rank and almost every hit is `uspto`.
reach older or design patents by ucid with `get`.

### Citations

- **applications cite nothing.** examiners add front-page citations at grant, and in-text extraction covers grants only.
  empty citation fields on a `pre_grant` record mean "not recorded", not "cites nothing".
- **grants** carry front-page citations: `citedUcids` and the `cited*Count` fields.
- `citedPaperCorpusIds` is the s2 papers a grant cites, on its front page and in its text, each once.
  `citedNplResolvedCount` counts front-page papers only, so it can be less than the list length.
- about a third of grants cite any paper at all.

### Other gaps

- `assignees` is empty for patents filed by individuals.
  `applicants` still names them.
- `cpcCodes` is missing on some 2005 to 2014 records.
- `applicationUcids` is empty when the filing has no other publication yet, e.g. an application not yet granted.

## Available Commands

### Search patents (BM25)

**asta patents search** matches title, abstract, brief summary, claims, and party names.

```bash
asta patents search "graphene battery electrode"

asta patents search "mRNA lipid nanoparticle" --limit 20

asta patents search "solid state battery" --fields ucid,title,assignees --format text
```

options:
- `--fields`: comma-separated fields. `ucid` is always included. default `ucid,title,publicationDate,assignees`.
- `--limit`: max results. default 10, max 100.
- `--offset`: pagination start. default 0.
- `--format`: `json` (default) or `text`.

`claims` and `briefSummary` are searchable but **not** returned in hits.
requesting them from search is a 400.
fetch them per patent with `asta patents get`.

### Get patent detail

**asta patents get** returns full metadata for one patent by ucid.

```bash
asta patents get US10123456B2

asta patents get US10123456B2 --fields ucid,title,claims,briefSummary

asta patents get US10123456B2 --format text
```

a ucid is `<office><docNumber><kind>` with **no separators**, e.g. `US10123456B2`, `USD900000S`, `USRE48000E`, `US20010000001A1`.
the dashed display form `US-10123456-B2` is a 404.
copy the `ucid` from a search hit instead of assembling one.
`claims` and `briefSummary` are omitted by default because they are large.

available fields:

- identity: `ucid, office, docNumber, kind, stage, docType`
- filing: `applicationNumber, applicationKey, applicationUcids`
- dates: `filingDate, filingYear, publicationDate, publicationYear`
- text: `title, abstract, claims, briefSummary, claimCount, specificationBytes`
- parties: `inventors, inventorCountries, assignees, applicants`
- classification: `cpcCodes`
- citations: `citedPaperCorpusIds, citedUcids, citedPatentCount, citedApplicationCount, citedForeignCount, citedNplCount, citedNplResolvedCount`
- provenance: `source, indexedAt`

`stage` is `pre_grant`, `grant`, `correction` or `other`.
`docType` is e.g. `utility`, `design`, `plant` or `reissue`.
`applicationNumber` joins the publications of one filing, such as an A1 application and its B2 grant.

unrecognized fields are a 400.
`corpusId`, `preferredUcid` and `specificationChars` are deprecated and always null.
don't request them.
use `specificationBytes` for document size.

### Outbound citations (paper → patents)

**asta patents outbound-citations** lists patents that cite a paper.
a patent that cites the paper only in its text is included.
only grants appear, since applications carry no citations.

```bash
asta patents outbound-citations CorpusId:98279155

asta patents outbound-citations ARXIV:2106.15928 --limit 20 --format text
```

the argument is any s2 paper id: `CorpusId:<n>`, `ARXIV:<id>`, a sha, and so on.
a bare integer is treated as a corpus id.
ids containing `/` (most dois) 404 on this route.
resolve those first with `asta papers get DOI:<doi> --fields corpusId`.

## Response Shape

search and outbound-citations return the standard s2 envelope:

```json
{ "total": 42, "offset": 0, "next": 10, "data": [ { "ucid": "US10123456B2", "title": "..." } ] }
```

`get` returns a single patent object with no envelope.
missing values are omitted, so an absent field means empty, not unrequested.

## Notes & Limitations

- **503**: the patent cluster is down or unfed.
  commands surface it verbatim.
- **bm25 only**: no semantic, vector, or hybrid ranking, and no author linking.
- **no patent families**: link one filing's publications with `applicationNumber`.
