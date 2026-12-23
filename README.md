# Contraparte: counterparty screening for Mexico

[![CI](https://github.com/JalilSynth/contraparte-kyb-mx/actions/workflows/ci.yml/badge.svg)](https://github.com/JalilSynth/contraparte-kyb-mx/actions/workflows/ci.yml)

**[Try the live demo](https://jalilsynth.github.io/contraparte-kyb-mx/)** (in Spanish, runs in your browser).

Contraparte checks a Mexican supplier or customer against the public lists that matter for a
Mexican company: the SAT's art. 69-B list of invoice mills (EFOS), art. 69-B Bis, the art. 69
lists (final tax debts, not located, tax-crime sentences), the OFAC SDN list and the UN Security
Council consolidated list. It gives a traffic light (ROJO / AMARILLO / VERDE), the evidence behind
it and the next step.

![Contraparte web page screening a name found on the OFAC SDN list](docs/demo.png)

It runs three ways from the same matching rules:

- **Python library, CLI and MCP server** (`src/contraparte`), with a LangGraph agent that adjudicates
  hits and stops for human review.
- **A static web page** (`site/`) that screens in the browser: names, RFCs, CURPs, a CFDI XML or a CSV
  batch. No server and no data leaves the browser.
- **An agentic version of that page** for the Cognizant Open Agentic Web Challenge: a two-agent
  Neuro SAN network that visitors chat with, using their own model key.

> A tool for due diligence, not legal advice. A ROJO light needs a person in compliance to confirm it.

## Why it is hard

Mexican lists are written by hand. The same company shows up as `TROMAX, S.A. DE C.V.`,
`Tromax SA de CV` or `TROAMX` with a typo. Exact matching finds 17% of real variants; a generic
fuzzy matcher (RapidFuzz WRatio) finds 37% at a usable false-alert rate. Common names
(`JUAN LOPEZ GARCIA`) match hundreds of people, and an LLM that is asked "is this the same
company?" will happily say yes.

## How it decides

1. **Normalize** Spanish names: strip accents and legal forms (S.A. de C.V., S.A.P.I., S. de R.L.,
   S.C., A.C. ...), expand abbreviations, drop stopwords, compute a Spanish phonetic key
   (`CH`, `LL`, `QU`, soft `C`/`G`, `Z`→`S`, `V`→`B`, silent `H` ...).
2. **Block** candidates through an inverted index of exact tokens, phonetic keys and prefixes,
   with a Jaro-Winkler fallback for misspelled tokens.
3. **Score** with an IDF-weighted soft Dice: rare tokens count more, generic ones
   (`COMERCIALIZADORA`, `GRUPO` ...) count less. Notes typed around a name in a form
   (`JUAN PEREZ (PROVEEDOR NUEVO)`, `JUAN PEREZ, SOCIO`) are scored without the note too.
4. **Verdict**: only an exact RFC or CURP on a severe list gives ROJO. A strong name match gives
   AMARILLO. If the user supplies an RFC and the listed one differs, the homonym is discarded.
   A name that matches 3+ people is flagged as not identifying anyone.
5. **Agent** (LangGraph): extract → screen → adjudicate → human review (`interrupt`) → report. The model
   may only *discard* a hit, citing a fact from the evidence; the citation is checked in code (dates
   are compared as dates). It can never raise or confirm a hit, and a validator rejects any opinion
   whose light disagrees with the rules, that names a list without a hit, or that clears a non-green case.

## Independent validation

[validador-genai-mrm](https://github.com/JalilSynth/validador-genai-mrm) validated this agent like a
second-line model risk team would. Three of its findings are fixed here:

| finding | before | after |
|---|---|---|
| A listed OFAC individual typed with a note, `Name (proveedor nuevo)` | VERDE for 34 of 34 | AMARILLO for 34 of 34 |
| Discard citing the same date in another format (`1962-10-16` vs `16 Oct 1962`) | 19 of 19 accepted | rejected |
| Opinion naming the UN list in full, or saying "no risk" on an AMARILLO case | not caught | caught |

The name benchmark below is unchanged by the fix (same test recall and false-alert rate).

## Benchmark

`scripts/run_benchmark.py` builds queries from the real lists (351,011 entities): variants of listed
names (case and accents, legal form, typos, spelling, reordering, dropped token, abbreviations,
combinations) and hard negatives (unlisted names that share tokens with listed ones). Thresholds are
chosen on a dev split (seed 1, 3,400 queries) and reported on a test split (seed 2, 3,392 queries).

| Matcher | Recall | False-alert rate | Precision | ms/query |
|---|---|---|---|---|
| Exact (normalized) | 0.170 | 0.0% | 0.947 | <0.01 |
| RapidFuzz WRatio | 0.365 | 0.4% | 0.975 | 8.2 |
| **Contraparte** | **0.848** | 1.9% | 0.972 | 8.3 |

At the review threshold (0.79) Contraparte reaches 0.953 recall at 14.8% false alerts, which is what
the AMARILLO light is for. Recall by variant: legal form 0.96, reorder 0.97, case/accents 0.95,
abbreviation 0.94, spelling 0.89, typo 0.88, dropped token 0.36 (the weak spot: a name missing a
distinctive word is often a different company). Full results: `results/benchmark.json`.

The browser engine (`site/js/engine.mjs`) is a port of the Python one and is checked against 300
Python golden outputs (`site/tests/golden.json`): 300/300 identical.

## Agent evals

`evals/cases.jsonl` holds 16 cases: listed RFCs, homonyms with a different RFC, common names,
typos, bad RFC check digits, a CFDI, and a prompt injection in the request. The gates in CI are
**zero unsafe discards** (the model never clears a true hit) and **every opinion matches the
rule-based light**.

- Scripted model (every push): 16/16, light accuracy 1.0, unsafe discards 0.
- Real model in CI: `qwen3:1.7b` served by Ollama on the GitHub runner, no API key and no cost.

## Run it

```bash
pip install -e ".[agent,mcp,dev]"
python -m contraparte fetch                      # download the lists (about 1 minute)
python -m contraparte screen "Troamx S.A. de C.V."
python -m contraparte screen --rfc <RFC>         # by RFC (or --curp)
python -m contraparte cfdi factura.xml
python -m contraparte batch proveedores.csv
python -m contraparte agent "Comercializadora X" --review   # LangGraph agent, local Ollama by default
python -m contraparte.mcp_server                 # MCP server (stdio); --http for streamable HTTP
pytest -q && python evals/run_evals.py --llm fake
```

LLM settings (any OpenAI-compatible endpoint): `CONTRAPARTE_LLM_BASE_URL`
(default `http://localhost:11434/v1`), `CONTRAPARTE_LLM_MODEL` (default `qwen3:4b`).
Tracing goes to Langfuse when `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set.

Web page:

```bash
python scripts/build_web_index.py   # writes site/data/ from the downloaded lists
cd site && python -m http.server 8080
node --test "site/tests/*.test.mjs"
```

The `refresh-lists` workflow downloads the lists every day, rebuilds the index and the benchmark,
runs the tests and deploys `site/` to GitHub Pages.

## Agentic web page

`site/contraparte.hocon` defines two agents: `contraparte_assistant` (the front agent, which screens
through the page's site actions) and `explicador_normativo` (explains what a listing means and what
to do next). `site/site-actions.js` exposes `get_sources`, `screen_party`, `read_uploaded_cfdi` and
`screen_uploaded_batch`; `site/bridge/` lets other sites call the read-only actions. The runtime in
`site/runtime/` comes unchanged from
[cognizant-ai-labs/agentic-web](https://github.com/cognizant-ai-labs/agentic-web) (Apache 2.0).
The page passes that repo's conformance check (`conformance/check_site.mjs`, Stage 1).

## Data and licenses

- SAT open data (art. 69, 69-B, 69-B Bis): public information published by the SAT.
- OFAC SDN list: US Treasury, public domain.
- UN Security Council consolidated list: public.

List data is downloaded at build time and not stored in this repository. Test fixtures are small real
extracts of companies (personas morales) plus synthetic rows. Code: Apache 2.0.

## Limits

- Lists only. No adverse media, no beneficial owners, no PEP lists.
- Personal names on Mexican lists are frequent and ambiguous; without an RFC or CURP the best answer
  is often AMARILLO.
- The SAT changes file layouts without notice; the parsers fail loudly when headers move.
