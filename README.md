# Prospect Research & Qualification Agent

An AI agent that **finds** companies in a niche, researches them on the web, and
scores them as potential clients against **your** Ideal Customer Profile — so you
can find and prioritize businesses to pitch AI-automation services to.

Built on the Claude API. Search and reasoning are **separate, swappable backends**,
so it runs against whatever your endpoint actually supports:

- **Search** — a grounded model fetches live facts with citations
  (Gemini + Google Search grounding, or Claude's native `web_search` tool).
- **Reasoning + scoring** — Claude does the judgement work.

**Stage 0 — Discover** *(optional)*: give it a niche ("recruiting agencies in
Barcelona") and it finds real companies that plausibly fit your ICP. Cheap wide net.

Then, per prospect:

1. **Research** — Claude searches the web for what the company does, its size,
   tech maturity, hiring/growth signals, and manual workflows worth automating.
2. **Qualify** — Claude scores that research against your ICP and returns a
   structured verdict: fit score, tier (A/B/C/disqualified), pain points +
   how an agent solves each, buying signals, red flags, and an outreach angle.

## Setup

```bash
cd leads_research_agent
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env     # then edit .env — see below
```

You can run against **either** endpoint. Both use the official Anthropic SDK;
a proxy is just a `base_url` change, since LiteLLM serves the same `/v1/messages`
endpoint the SDK speaks.

**Option A — LiteLLM** (no Anthropic credits needed). In `.env`:

```bash
ANTHROPIC_BASE_URL=https://aigate.i2cat.net
ANTHROPIC_API_KEY=<your LiteLLM virtual key>   # NOT an sk-ant-... key
PROSPECT_MODEL=claude-sonnet-5-5               # LiteLLM's name for the model
SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt   # Cloudflare signs the gateway's TLS
SEARCH_BACKEND=gemini                          # see "How search works" below
SEARCH_MODEL=gemini-3.8-flash
```

**Option B — Anthropic direct.** Leave `ANTHROPIC_BASE_URL` unset and use a real
`sk-ant-...` key (the account needs credits).

### Then verify your endpoint

```bash
python scripts/check_setup.py
```

**Run this before anything else.** It lists the models your endpoint serves and
probes the three features this agent needs — adaptive thinking, structured
outputs, and the `web_search` server tool. A proxy can serve plain messages
perfectly while silently dropping server-side tools, so this tells you what
works *before* you spend a run finding out.

## Run

Everything runs from the browser dashboard — browse stored prospects, filter
them, and launch new research runs with live progress.

```bash
python run_server.py          # then open http://127.0.0.1:8000
```

Prospects are stored in a SQLite database (`prospector.db`) so runs accumulate
over time. In the run panel you can **discover a niche** (find real companies,
then research + qualify each) or **qualify named companies** directly.

**Don't know where to start?** Type a city into *Suggest niches* and the agent
proposes searchable niches grounded in that city's economy and your ICP (e.g.
for Valencia: freight forwarders near the port, citrus exporters, the Castellón
ceramic-tile cluster). Click one to load it straight into discovery. This is a
single fast reasoning call — no web search — so it's cheap and instant; the
grounded, real-company work happens later when you run discovery on the niche.

**Cost tip:** discovery is ~2 API calls total, but qualification is ~2 calls
*per company* — so a big discover-and-qualify run adds up. Start with a small
count to sanity-check a niche before scaling it.

If you have an existing `results.json` from a previous version, backfill it into
the database once:

```bash
python scripts/import_results.py
```

The dashboard is organized around what you research. Each section is a list with
filters, and each item opens with everything the other sections know about it and
buttons to research it further. The address says where you are
(`#nichos/18/ofertas`, `#software/visualtrans`), so the browser's back button works.

- **Dolores** — the centre of the app; see [Dolores](#dolores) below.
- **Nichos** — every niche with how far each kind of research has gone: good-fit
  companies and phones, job ads, problems, main software, call guide. *Nicho nuevo*
  finds companies for a new niche (or suggests niches for a city). Opening a niche
  shows a coverage strip (what's known, what's missing) and its tabs: companies and
  the searches that found them, website and review signals, job ads, problems,
  software and call guide. Its buttons find more companies, read websites and
  reviews, analyse job ads and research problems. The name is click-to-rename
  (renaming onto an existing name merges the two).
- **Empresas** — every company once, across niches, filterable by niche, tier,
  phone and signals. Tick some to read their website and Google reviews. A company
  opens in the drawer, with its signals and an opening line for the call, the
  programs it uses and the job ads it has published. *Investigar empresas concretas*
  qualifies named companies (re-researching one keeps the old record too; *A fondo*
  is a deeper, slower, dearer pass).
- **Ofertas** — every job ad read, across niches, with the tasks an agent could do.
  *Buscar ofertas* reads more for a niche.
- **Software** — every program the research has named: who uses it, which ads ask
  for it, and what pages say it does and doesn't do. *Investigar* reads its pages
  (and optional paid searches); what it does then counts for every niche using it,
  as "ya lo anuncia" on their tasks. Programs can be added by hand.
- **Llamadas** — phone calls, niche by niche: companies and numbers beside the call
  guide and the problems sheet. Guides are JSON files in `prospector/guides/`.
  **Email sending is archived:** drafting and sending return 410 and auto-queue
  won't start, while the code and the sent history stay. To restore it, set
  `EMAIL_OUTREACH_ENABLED=1` in `.env`, and unhide the To do and Blocked views in
  `prospector/static/index.html`.

Research runs in the background, one task at a time (`tasks.py`); the pill in the
tab bar shows it and, clicked, its log. Searches for companies run on their own and
fill in as each company finishes. Both light and dark themes.

### Dolores

*(Documentación en español.)*

Un **dolor** es un trabajo concreto que alguien hace a mano en la oficina y que un
agente podría asumir: qué llega, qué se hace a mano y en qué programa termina. Cada
nicho tiene un catálogo corto de dolores, cada uno con su escena, la pregunta para la
llamada y la pregunta para quien usa un programa que ya dice hacerlo.

Todo lo que investiga el prospector es **prueba** de un dolor:

| Prueba | De dónde sale | Peso |
|---|---|---|
| Llamada | Lo que te contestaron: «les pasa», «ya lo tienen resuelto», «no lo sabe» | La más fuerte |
| Su web, reseña de Google | `signals.py`, con la cita comprobada | Prueba propia |
| Oferta de empleo | Una oferta de esa empresa, o del sector | Propia si es suya |
| Lo supone la investigación | La investigación de la empresa (`agent.py`) | Solo una suposición |
| Página sobre su programa | Páginas que dicen que se hace a mano | Del sector |
| Ya lo anuncia | La página de un programa que dice hacerlo | En contra |

En cada empresa, un dolor está **confirmado** o **descartado** según la última llamada
(«no lo sabe» no cambia nada), **con pruebas** si hay una cita de la propia empresa que
muestra el trabajo, y **supuesto** si solo lo supone la investigación. Una cita que solo
dice cómo les llega el trabajo (un formulario de contacto, «pídanos presupuesto») cuenta
como suposición: muestra el canal, no el trabajo a mano. Las pruebas de su web y sus
reseñas siguen a la última lectura, y las de Google se borran a los 30 días, como pide
Google. La escalera de cada dolor muestra un
cuadrado por empresa con ese estado, y los dolores se ordenan por lo probados que están.

Cómo se llenan:

- La hoja del sector (*Buscar dolores del sector* en un nicho) crea los primeros
  dolores con sus ofertas y programas. Cada suposición de la investigación va al
  dolor que más se le parece, si comparte alguna raíz de palabra con él.
- Cada tarea automatizable de cada oferta leída del sector es una prueba; si la oferta
  es de una empresa de tu lista (no de una ETT), es prueba propia de esa empresa.
- Lo demás espera como «pruebas sin ordenar» hasta pulsar *Ordenar pruebas*: un
  modelo barato (`PROSPECT_READER_MODEL`) pone cada prueba bajo un dolor, propone uno
  nuevo o la descarta si no es trabajo a mano. Si salen dolores nuevos y el catálogo
  pasa de 15, un modelo mejor (`PROSPECT_MODEL`) lo limpia: une los que son el mismo
  trabajo y archiva los vagos. Unir no pierde pruebas. Leer webs y reseñas, o buscar los
  dolores del sector, ordena al terminar (tope de 0,30 $).
- En la ficha de una empresa y en Llamadas se apunta lo que contestaron, dolor por
  dolor. En la ficha de un dolor se edita, se une con otro, se archiva, y una prueba
  mal puesta se quita con «no es esto».

El código está en `prospector/pain_map.py`; las tablas son `pains`, `evidence` y
`pain_meta`.

### Website and Google reviews

`signals.py` reads a company's home page and up to five of its own pages most
likely to show how work comes in (contact, orders, quotes, customer area…), and,
with `GOOGLE_PLACES_API_KEY` in `.env`, its Google Maps place through the Places
API (New): rating, phone and the up to five reviews Google returns. The model
picks signals of manual office work, each with a quote checked against the page or
review, and writes one line to open the call. The place must clearly be the
company: same website, or a single result with the same name.

Google's terms allow keeping Places content for at most 30 days: older reviews,
rating and phone are dropped when read (only the place id stays), and so are the
signals taken from reviews. Reviews are shown with their author, as Google asks.
To get a key: Google Cloud console → enable *Places API (New)* → create an API
key restricted to it.

## Niche problems

Companies don't publish their problems, so `scripts/niche_pains.py` researches the
**niche** instead: what its job ads ask people to do by hand, which programs it
uses, what those programs already do, and what users and the trade press say.

```bash
python scripts/niche_pains.py freight                      # 5 new job searches
python scripts/niche_pains.py freight --job-terms 15 --ad-pages 3 --max-ads 200
python scripts/niche_pains.py freight --term "administrativo aduanas"
python scripts/niche_pains.py freight --url https://…      # a page you found
python scripts/niche_pains.py freight --searches 2         # paid Google searches
python scripts/niche_pains.py freight --max-ads 0          # just redo the sheet
```

Every run **adds** to the earlier ones (kept in `pain_runs/`, not in git): it thinks
up job searches it hasn't done and only pays to read what's new. The sheet goes to
`prospector/pains/<niche>.json`.

- **Job ads** come from Talent.com and Infoempleo, read directly (robots.txt is
  respected, one request per second per site), so they cost no searches. InfoJobs
  and LinkedIn don't allow it; paste what you find there with `--url` only if the
  page opens, or add a portal in `job_ads.PORTALS`.
- **Evidence** is worked out by the code: every quote is checked against its page
  and dropped if it isn't there. Three or more separate sources is "varias fuentes",
  none is "sin fuentes". A job ad proves the work exists, not that it bothers them.
  What a vendor says about the sector's problems never counts.
- **"Ya lo anuncia…"** means a page says a program already does it. No such tag means
  we don't know, not that the feature is missing: ask.
- **Cost**: `--max-usd` caps each run. `--searches` is the expensive part, since the
  proxy bills every Google query the model makes (one broad question cost $1.24).
  `PROSPECT_READER_MODEL` sets the model that reads the ads.

### Job ads in the dashboard

A niche's *Analizar ofertas* does the job-ads part on its own, for any niche, with
the spending knobs in the page. It shares `pain_runs/` with the script,
so what one has read the other doesn't pay for again. Its sheet goes to
`prospector/jobs/<niche>.json` (`jobs.py`). For each group of tasks from the ads:

- **verdict**: an agent does it (a person reviews), an agent prepares it (a person
  decides), or it needs a person. Never above what the ads' readers said.
- **where**: *entre programas* (the work arrives by email, PDF, WhatsApp, another
  company's portal…) or *dentro del programa* (the data is already in their ERP,
  where its own AI assistant will get first).
- **ya lo anuncia…**: only when a page given under "Páginas de los programas"
  says so, checked quote by quote.


## How search works (and why it's swappable)

`web_search` is an **Anthropic server-side tool**, not a model capability — so it
only works if your endpoint routes to Anthropic and permits the feature. Two
backends, set via `SEARCH_BACKEND`:

| `SEARCH_BACKEND` | What it does | Use when |
|---|---|---|
| `gemini` | Gemini + Google Search grounding, over the OpenAI-compatible endpoint. Returns cited sources. | Anthropic's `web_search` is unavailable (default behind a proxy). |
| `anthropic` | Claude's native `web_search` server tool. | You're on the Anthropic API directly, or a proxy that passes it through. |

Either way Claude still does all reasoning and scoring — only fact-gathering moves.

**Why the default is `gemini` here:** this LiteLLM instance serves Claude via
Vertex AI, where a GCP org policy
(`constraints/vertexai.allowedPartnerModelFeatures`) blocks `web_search` for
Anthropic *partner* models. Gemini is *first-party* on Vertex, so that policy
doesn't apply and its grounding works. `check_setup.py` verifies which you have.

## Output language

Research output (discovery notes, research summaries, and qualification verdicts)
and the outreach emails are written in the language set by **`OUTPUT_LANGUAGE`** —
one switch in `prospector/config.py`, overridable per-environment in `.env`:

```bash
OUTPUT_LANGUAGE=spanish   # or: english
```

Flip it and the whole pipeline changes language. English is the model's default
(no extra prompt); Spanish uses idiomatic business phrasing and addresses the
reader as *usted*. Company names, URLs, and other proper nouns are kept verbatim.
**This repo ships set to `spanish`.** The outreach email follows the same default,
but the dashboard's per-email language toggle still overrides it for a given email.

Only *new* runs are affected — prospects already stored keep the language they
were generated in.

## Avoiding duplicate work

**Discovery** never re-researches a company you already have. Before spending on
research, a discovery run drops candidates that match an existing prospect by
**company name or website domain** (case- and URL-insensitive), plus repeats
within the same batch. A company whose research previously *failed* stays
eligible, so a transient error can be retried rather than skipped forever.

The **Research companies** subtab is the deliberate exception: it never filters, so
you can re-research a company on demand. A re-run keeps the earlier record and
adds the fresh one as a new run group — nothing is deleted, so you can compare or
clean up the old one yourself.

Because of that dedup, a repeated discovery on the same niche would otherwise
return nothing new. Discovery instead **keeps trying**: it re-asks the model with
a growing "we already have these — find different ones" list until it collects the
number of fresh companies you asked for, or the niche is genuinely exhausted — so
re-running a search surfaces *new* prospects instead of an empty result. The knobs
(`MAX_DISCOVERY_ATTEMPTS`, `DISCOVERY_OVERSHOOT`, `MAX_EXCLUDE_HINTS`) sit at the
top of `prospector/service.py`.

The unattended `scripts/populate.py` cron driver uses the same dedup, so it only
ever researches companies new to the database.

## Tune your targeting

Edit **`prospector/icp.py`** — that one file describes who you are and what a
good-fit client looks like. The qualifier reads it verbatim; the sharper it is,
the better the scores. No other code needs to change.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The suite covers persistence, the service/orchestration layer, the HTTP API, and
the JSON-parsing helpers. It never hits the model or the network: each test runs
against a throwaway SQLite file, and the agent's model calls are stubbed — so the
tests are fast and free to run.

## Project layout

The code lives in a `prospector/` package; entry points sit at the project root.

| Path | What it does |
|------|--------------|
| `prospector/icp.py`     | Your Ideal Customer Profile — **edit this to change targeting**. |
| `prospector/config.py`  | Client + model setup; switches between Anthropic and LiteLLM. |
| `prospector/search.py`  | Grounded web search; swappable backend (Gemini / Anthropic). |
| `prospector/agent.py`   | Core: `discover_candidates()`, `research_company()`, `qualify_company()`, `run_prospect()`. |
| `prospector/pains.py`, `job_ads.py`, `webpages.py` | [Niche problems](#niche-problems): job ads, software pages and the sheet built from them. |
| `prospector/niches.py`, `jobs.py`, `software.py`, `signals.py` | The dashboard's entities: niche coverage, job ads, software, website and review signals. |
| `prospector/pain_map.py` | [Dolores](#dolores): each niche's pains, their evidence and call outcomes. |
| `prospector/tasks.py`   | The one background research task the dashboard runs at a time. |
| `prospector/db.py`      | SQLite persistence (`prospector.db`): prospects + runs. |
| `prospector/gmailer.py` | Gmail send + reply detection for the Outreach tab. See [docs/gmail-setup.md](docs/gmail-setup.md). |
| `prospector/service.py` | Bridges the agent and the database; shared by the CLI and the web server. |
| `prospector/server.py`  | FastAPI backend + dashboard (`prospector/static/index.html`). |
| `run_server.py`         | Web entry: launches the dashboard server. |
| `scripts/check_setup.py`   | Diagnostic: what your endpoint serves and supports. **Run first.** |
| `scripts/niche_pains.py`   | Research a niche's problems, adding to earlier runs. |
| `scripts/gmail_auth.py`    | One-time Gmail authorization for the Outreach tab. |
| `scripts/import_results.py`| Backfill the database from an existing `results.json`. |

## Troubleshooting

*(En español.)* **La pasarela devuelve 302 «Please authenticate via the warp client».**
La pasarela `aigate.i2cat.net` está detrás de Cloudflare Access: con WARP conectado
hace falta además una sesión de Access vigente. Ejecuta `warp-cli debug access-reauth`
e inicia sesión en la página que se abre. La dirección antigua
(`http://192.168.132.144:4000`) ya no acepta conexiones.


**"Your credit balance is too low"** — the API key works, but the account needs
credits. Add them at console.anthropic.com → Plans & Billing, or point
`ANTHROPIC_BASE_URL` at LiteLLM instead.

**LiteLLM: "Invalid proxy server token passed"** — you're sending an Anthropic
key. LiteLLM wants its own *virtual key* (LiteLLM UI, or `POST /key/generate`).

**LiteLLM: `NotFoundError` / unknown model** — LiteLLM names models per its own
config, which may not match Anthropic's public IDs. Run `check_setup.py` to list
what it serves, then set `PROSPECT_MODEL` in `.env`.

**`web_search` rejected / "Organization Policy constraint ... allowedPartnerModelFeatures"**
— your GCP org blocks the feature for Anthropic partner models on Vertex. Either
have a GCP admin allow `publishers/anthropic/models/<model>:web_search`, or just
set `SEARCH_BACKEND=gemini` (what this project does by default).

**Search returns no sources / seems to answer from memory** — grounding is the
model's own choice; it may skip searching for questions it thinks it knows. The
research prompts force a search. If `check_setup.py` reports "cited no sources",
confirm your proxy passes `web_search_options` through to Vertex.

**Structured outputs "silently ignored"** — expected on this route: LiteLLM/Vertex
accepts `output_config.format` and returns prose anyway. `agent.py` detects this
via `config.use_native_structured_output()` and falls back to prompted JSON with
defensive parsing. Force either mode with `STRUCTURED_OUTPUT=native|prompted`.

**TLS / `CERTIFICATE_VERIFY_FAILED`** — some networks (corporate/VPN) intercept
TLS. `curl` works because it trusts the system CA store; Python doesn't, because
the SDK verifies against `certifi`'s bundle. `config.make_client()` auto-points at
the system bundle, but if you call the agent directly from your own script:

```bash
export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
```

Never "fix" this by disabling verification — this keeps verification on, just
against the trust store that already has the proxy's CA.

## Cost

Each prospect is ~2 Claude calls (research + qualify) plus web searches. Opus 4.8
is $5/$25 per million tokens; expect a few cents per prospect. To cut cost, swap
`MODEL` in `agent.py` to `claude-sonnet-5` ($3/$15) — quality stays strong for
this task.

## Ideas to extend

- **CRM push**: write tier-A results to a Google Sheet, Airtable, or HubSpot.
- **Alerting**: notify (email/Slack) when an unattended `populate.py` run lands a
  tier-A prospect.
- **More languages**: `OUTPUT_LANGUAGE` currently knows English and Spanish — the
  map in `prospector/config.py` is the only thing to extend.

*(Outreach drafting, contact-finding, Gmail send + reply tracking, and dedup are
already built in — see above.)*
```
