# Improvement plan: idea generation → publishing

> [!NOTE]
> Design background, kept because code comments cite its sections. It is not a to-do list. The
> two notes it builds on, `hardening-story-generation.md` and `research-papers.md`, are in git history.

This synthesizes `docs/hardening-story-generation.md`, `docs/research-papers.md`, and a
direct read of every paper both docs cite (primary sources fetched and read, not just
taken on the docs' summaries — a few claims below correct or sharpen what those docs
say as a result). It also folds in one new stage the user asked to evaluate: a
trending-news retrieval step feeding idea generation. Every recommendation stays inside
`CLAUDE.md`'s hard constraints — no paid APIs, bounded retries, fail loud, `ask_claude_json`
stays the single Claude choke point, no MoviePy, no heavier frameworks, privacy defaults
untouched, novelty floor untouched as a gate.

Where a source's claim couldn't be independently confirmed (paywalled full text,
unparseable PDF), that's stated explicitly below rather than presented as verified.

## Priority roadmap

Ordered by ROI given the pipeline's current state (idea/upload stages already solid;
script stage has the biggest unchecked gap):

1. **Script-stage content-quality critic, as a same-model debate, not a single call**
   (§2) — closes the single largest actual gap: `generate_script.py` has no equivalent
   of `generate_idea.py`'s hard floor. Uses three independent critic instances over two
   rounds (Du et al.'s validated protocol, same-model) rather than one critic call, to
   reduce per-call variance/noise beyond what a single fresh-process critic already
   fixes (self-leniency).
2. **Mechanical checks in `validate_script`** (§3) — cheap, code-level, ships alongside #1.
3. **Trending-grounded idea seeding** (§1) — the user's requested idea; well-grounded,
   zero new vendor surface, doesn't fight the existing novelty floor.
4. **Selective diacritization for TTS disambiguation** (§5) — new idea from the MSA
   phonetics research, moderate effort, directly reduces a documented TTS failure mode.
5. **Narrative structural variety** (§4) — prevents months of daily runs from converging
   on one shape; cheap prompt change.
6. **Captions cps diagnostic** (§7) — trivial, and corrects a framing error in the
   existing hardening doc.
7. **Deferred**: automated thumbnails (§8) — flagged low priority, build only on request.

---

## 1. Trending-grounded idea seeding (the requested RAG-style stage)

### Current state

`generate_idea.py`'s candidate prompt already grants `WebSearch`/`WebFetch` for novelty
grounding, but nothing nudges topic selection toward something with a live reason to
exist right now. `docs/hardening-story-generation.md` §2 already flagged this gap and
ruled out `pytrends`/scraped Google Trends (unofficial, ToS-fragile, breaks silently —
exactly what constraint #6 forbids). That ban stands.

### The two free, keyless, vendor-adjacent sources that actually fit

- **Wikimedia's pageviews REST API** —
  `https://wikimedia.org/api/rest_v1/metrics/pageviews/top/ar.wikipedia.org/all-access/{year}/{month}/{day}`.
  No key, official (not scraped), same vendor family this pipeline already calls for
  Commons images in `fetch_images.py` — zero new vendor surface. Returns a ranked list
  of what Arabic-Wikipedia readers actually read yesterday, which is a real proxy for
  regional attention *in the same encyclopedic/topical domain* this pipeline already
  draws candidates from. Query the previous day (today's data isn't fully aggregated
  yet at cron time).
- **The YouTube Data API this pipeline already authenticates against** —
  `videos.list?chart=mostPopular&regionCode=<EG|SA|AE|MA|JO|IQ|...>&part=snippet`.
  Confirmed cost: **1 quota unit per call** (not 100 — that's `search.list`). Querying
  4-5 Arab region codes costs ~5 units of the 10,000/day budget the upload stage
  already shares; trivial. Returns `snippet.title`/`snippet.tags` for trending videos
  per region. Reuses the OAuth credentials `upload_youtube.get_credentials()` already
  mints — no new secret.

### Mechanism: retrieval feeds the prompt, it never gates

This is the important design constraint, and it's the same conclusion the existing
hardening doc reached: **a trending topic is, by construction, not novel** — it cuts
directly against `NOVELTY_FLOOR`. So this cannot be a veto or a required-to-pass field.
The correct shape:

- New stage, `fetch_trending.py`, runs before `generate_idea.py`. Fetches both sources
  (bounded retry, 2-3 attempts, same shape as `fetch_images.py`'s request pattern —
  `truststore.inject_into_ssl()`, `UA` header, timeout). Writes `work/trending.json`:
  a flat list of `{title, source}` from the top ~20 Wikimedia AR articles (filtered to
  drop perennial noise like `Main_Page`/`Special:*`) and top ~10-15 titles per queried
  YouTube region.
- `CANDIDATE_PROMPT_TMPL` gets a new block: *"Currently trending in the Arab world
  (for inspiration only — these are NOT candidates themselves, they fail the novelty
  test by definition; use them to find a specific, niche angle connected to why
  something is trending right now)"* followed by the retrieved titles. This is
  retrieval-augmented generation in its actual minimal shape: retrieved context injected
  into the generation prompt, nothing more — no vector DB, no embeddings, no new
  infrastructure needed for a once-a-day, ~30-item context injection.
- `CRITIC_PROMPT_TMPL` gets one new scored field, `topical_relevance` (0-10), scored
  alongside `novelty`/`watchability` but **never part of the floor check**. Use it only
  as a tiebreaker in `pick_best`: when multiple candidates already clear
  `NOVELTY_FLOOR`/`WATCHABILITY_FLOOR`, prefer the higher `topical_relevance` sum
  instead of (or before) falling back to `novelty + watchability`.

### The one deliberate exception to "no silent fallback"

Trending context is advisory enrichment, not a required artifact — unlike a missing
bubble image or broken captions, an absent trending signal doesn't produce broken
*content*; the existing novelty/watchability floor still gates quality independently of
whether trending data was available. So: if `fetch_trending.py` fails after its bounded
retries, log it loudly (a clear line in the run log, not swallowed) and let
`generate_idea.py` proceed with an empty trending block, rather than failing the whole
run over an optional signal. This is a narrow, explicit carve-out from constraint #6 —
loud-but-non-fatal degradation, never silent — and it should be named as such in code
comments so a future reader doesn't mistake it for a general fallback pattern.

### What not to do here

Don't scrape Google Trends or use `pytrends` (already ruled out, still stands). Don't
make `topical_relevance` a gate. Don't add a paid trends API (DataForSEO, Apify — ruled
out by constraint #1). Don't build vector search/embeddings infrastructure for ~30
retrieved titles a day — that's solving a scale problem this pipeline doesn't have.

---

## 2. Script-stage content-quality critic

### The gap

`validate_script` checks JSON shape only — eight subtopics, non-empty fields, title
length. It never asks whether the narration reads as human-written, whether a segment
actually delivers on its `specific_anchor`, or whether facts stay consistent across
eight independently-generated subtopics produced in one call. This is the single
biggest unchecked quality gap in the pipeline, and closing it means giving
`generate_script.py` the same generate → critic → hard-floor shape `generate_idea.py`
already has (`pick_best`/`IdeaQualityError`).

### A validated rubric, not an invented one

*El-Shangiti, Alwajih & Abdul-Mageed, "Arabic Automatic Story Generation with Large
Language Models," arXiv:2407.07551* — read via the ar5iv HTML mirror (the PDF route
corrupts on fetch), so the following is confirmed from primary text, not the abstract:

The paper's GPT-4-judge rubric scores five axes, 1-5 each:

- **Fluency** — smooth, natural grammar, vocabulary, sentence structure.
- **Coherence** — logical connection and flow between ideas.
- **Instruction Following** — output actually meets the task's stated requirements.
- **Consistency** — information and style stay uniform and accurate throughout.
- **Variety** — output lands in the *requested* Arabic register/dialect rather than the
  model's most common one. The authors added this axis specifically because GPT-4
  quietly favored MSA even when a dialect was explicitly requested.

Map this onto the script-stage critic almost directly:

- **Fluency**, **Coherence**, **Instruction-Following** — verbatim-adaptable.
  Instruction-Following here means: does each subtopic segment actually deliver on the
  checkable detail its `specific_anchor` (from `idea.json`) promised, rather than
  drifting into generic filler.
- **Register-adherence** (this pipeline's Variety analog) — `PROMPT_TMPL` requests
  "natural spoken MSA, no overly literary or written register," which is a structurally
  identical harder-register request to the paper's dialect case. Score whether the
  output drifted toward literary/Classical register instead.
- **Consistency** — score whether a name, date, or place named in one subtopic is
  contradicted elsewhere. Implement cheaply: give the critic prompt the full script
  plus `idea["specific_anchor"]` and ask it to explicitly list every named date/person/
  place across subtopics and flag contradictions itself. **Don't** build a separate
  entity-extraction/NER pipeline or a shared world-state graph for this — the critic is
  already reading the whole script for the other four axes, so a dict-in-prompt is the
  lazy, sufficient version of what heavier systems do (see caveat below).

### Why a fresh process is already a "new agent" — and where that stops helping

`ask_claude_json` (`scripts/write/generate_idea.py:34`) spawns a fresh `claude -p` subprocess
per call, run from `tempfile.gettempdir()`, with no session state carried over from any
previous call. So the moment the script-stage critic is built as a separate
`ask_claude_json` call — as opposed to asking the writer to critique its own output in
the same turn — it is already structurally blind to the writer's reasoning and can only
see the finished script. That's what kills *self-leniency bias*: a model grading output
it just produced in the same context tends to go easy on it; a model seeing only the
finished artifact, with no memory of writing it, doesn't get that out.

What a single fresh-process critic call does **not** fix is a bias the underlying model
holds consistently regardless of context — if Claude has a systematic blind spot (rates
a false claim as plausible, or doesn't notice its own drift toward literary register),
a second call using the same weights will often share that blind spot, because nothing
about a fresh process changes what the model believes is true or well-written. That's a
different failure mode than self-leniency, and no same-vendor setup removes it outright
— the multiagent-ensemble literature's strongest hallucination-reduction numbers come
specifically from cross-model majority voting, which needs a second paid vendor and is
ruled out by constraint #1. What same-model *multiple independent instances* can still
do is reduce the effect of any single call's noise/variance — one critic call having an
off run, missing a contradiction, or scoring generously by chance. That's a real,
achievable gain without a second vendor, and it's the basis for going beyond one call.

### Design: three role-differentiated critics, two rounds, bounded

Rather than a single critic call, run the script-stage critic as a small, fixed-size
version of Du et al.'s validated debate protocol (three agents, two rounds — see below).
Du et al.'s own three agents are symmetric (identical prompts, no differentiated role),
so the role assignment below is this project's own adaptation of the confirmed protocol
shape, not itself a tested configuration from that paper — flagged as such rather than
implied to be directly validated.

Each critic still scores all five axes (§ above), in the same JSON shape, so the
aggregation step doesn't change — but each is given a distinct primary lens to read
through, so three calls scrutinizing everything equally-shallowly become three calls
each reading hard for something specific:

- **Fact-and-anchor auditor** — primary lens: Instruction-Following + Consistency.
  Framed as a skeptical fact-checking editor whose job is to treat every named date,
  person, or place as unverified until the segment's own `specific_anchor` gives a
  checkable reason to accept it, and to actively hunt for a claim in one subtopic that
  contradicts another.
- **Register/fluency judge** — primary lens: Fluency + Register-adherence. Framed as a
  native-MSA broadcast editor reading the script as if for voice-over, flagging
  anything that reads translated, stilted, or literary rather than natural spoken MSA.
- **Pacing/coherence editor** — primary lens: Coherence. Framed as a documentary editor
  judging whether the eight-segment arc actually flows and holds attention as a
  sequence, not just whether each segment reads fine in isolation.

- **Round 1** — three independent `ask_claude_json` calls, one per role above, each a
  fresh process with no visibility into the other two. Each returns all five-axis
  scores plus a short reason per axis, its assigned lens scrutinized hardest.
- **Round 2** — each of the three calls is re-invoked once, now shown the other two
  role-labeled critiques' scores and reasons (not the writer's process — only its
  peers' verdicts), and asked to reconsider and either confirm or revise its own scores.
  Labeling critiques by role here matters: the fact-auditor seeing the register-judge's
  findings (and vice versa) is what lets a catch made through one lens surface in a
  score the other roles wouldn't have scrutinized as hard on their own. This is the
  actual debate step: it's where a critic that missed a contradiction another one caught
  gets a chance to update, and where a critic that scored generously by chance sees two
  peers disagree.
- **Aggregation** — take the **median** score per axis across the three round-2
  verdicts (robust to one outlier, unlike a mean) and require it to clear
  `SCRIPT_QUALITY_FLOOR`. If a majority (2 of 3) still disagree sharply on a
  score-below-floor call after round 2, treat that disagreement itself as a signal the
  script is borderline and fail the floor check rather than average it away.

Be precise about which problem role assignment solves. It targets the "generic scorer
skims everything, catches nothing well" failure — a single critic reading for all five
axes at once has divided attention, and giving three critics a specific job each raises
the odds that a register slip or a cross-segment contradiction gets caught by the call
that's actually looking for it. It does **not** cross the shared-blind-spot line from
the section above: none of these three roles does independent, search-grounded fact
verification against the world — the fact-and-anchor auditor checks a claim against
this script's own `specific_anchor` and its other segments, not against reality. If the
underlying model believes a fabricated detail is true, framing one critic as a
fact-checker doesn't grant it outside knowledge it doesn't have; it only makes that
critic look harder with the knowledge the model already has. Catching ungrounded claims
against the world (not just against the script's own internal consistency) is a
different, larger feature — giving the critic pass `WebSearch`/`WebFetch` access the way
`generate_idea.py`'s candidate pass already has it — and is out of scope for this
section; worth a future addition, not bundled into the role design here.

This is six critic-side `ask_claude_json` calls total (3 in round 1, 3 in round 2) —
fixed and bounded, not adaptive. It costs extra wall-clock latency (each call already
has its own internal `CLI_ATTEMPTS` retry budget) but no additional quota — Claude CLI
calls run under the existing subscription, not a metered API, so the only real cost is
time on a once-a-day cron run, which this pipeline can absorb.

This directly adopts Du et al.'s confirmed protocol shape (3 agents, 2 rounds, agents
see each other's prior-round output) rather than just citing it as justification for a
single separate call, which is what the first draft of this plan did. The adaptive
stability-detection mechanism (arXiv:2510.12697 — a Beta-Binomial/KS-statistic stopping
rule that ends debate early once judges converge) stays deferred: that machinery earns
its complexity when round count needs to flex per-script, and a fixed 2-round protocol
is simpler to build and verify first. Revisit adaptive stopping only if 2 fixed rounds
prove insufficient (frequent 2-of-3 disagreement at round 2) or wastefully excessive
(rounds 1 and 2 agreeing so often that round 2 rarely changes anything) once there's
real run data to look at.

### Hard floor, mirroring the existing pattern exactly

The aggregated (median, post-debate) verdict from the protocol above feeds a
Python-enforced floor (`SCRIPT_QUALITY_FLOOR`, start conservative — e.g. 3/5 per axis,
tune empirically the same way the idea-stage floor was arrived at) that raises a
`ScriptQualityError` structurally identical to `IdeaQualityError` if any axis fails. On
failure: regenerate the script and re-run the full three-critic/two-round protocol,
bounded to 2 outer attempts (a separate, outer bound from each call's own internal
`CLI_ATTEMPTS`), then fail loud — never silently ship a segment that didn't clear the
bar, never loosen the floor to make a run pass.

### Caveat: keep the critic a gate, not an optimization target

The same paper's human-evaluation section found GPT-4-as-judge and human raters
**disagree**: in one head-to-head, GPT-4 rated Model B higher, but humans preferred
Model A 70% of the time; for MSA specifically, humans favored Model A over GPT-3.5 90%
of the time while GPT-4 scored the two nearly identically (3.95 vs 4.0). The authors ran
both evaluations specifically to catch that divergence. Lesson: don't tune this pipeline
to maximize the critic's score. Use it exactly like `pick_best` already works at the
idea stage — a floor that rejects clearly bad output, not a number to chase. This also
argues for occasionally spot-listening to a finished voiceover against what the critic
scored well, the same discipline `CLAUDE.md`'s build order already requires before
trusting TTS timing.

### What the "multi-agent debate" literature actually supports here

`docs/hardening-story-generation.md` originally cited multi-agent debate research just
to justify the separate-call writer/critic split; the design above goes further and
adopts the protocol directly. Confirmed from Du et al. (the primary multiagent debate
paper): their main experiments use **3 agents debating for 2 rounds**, with agents
seeing and responding to each other's prior-round output — and critically, they
demonstrate this working in a **same-model, multiple-instance** configuration, not only
cross-model. That's the exact shape of the three-critic/two-round design above, not an
approximation of it — same-model, separate-call, distinct-instance debate is a
documented non-degraded variant of the technique, not a weaker substitute for a
cross-vendor setup this project can't afford.

*Self-Refine* (arXiv:2303.17651) is cited in `docs/research-papers.md` as validating the
generate→critique→refine shape with a ~20% average quality gain. Confirmed from the
paper: same-model iterative self-critique loop, ~20% average across 7 tasks. **Not
independently confirmed**: whether those 7 tasks include open-ended creative/ideation
generation of the kind this pipeline does, or what stopping criterion they use — the
abstract doesn't enumerate task types in enough detail to verify. Treat the
applicability-to-idea/script-generation claim as plausible, not confirmed.

### What not to do

Don't build a Magnet-style (arXiv:2607.00918) directed world-state graph with
character/state nodes and a separate conflict-resolution critic module — that's real
infrastructure for maintaining consistency across long multi-scene fiction, and this
pipeline generates one 8-segment script in one call; a dict-in-prompt does the same job
at the scale this pipeline actually operates at. Don't build a dedicated "Edit module"
pass modeled on Re3 (arXiv:2210.06774, EMNLP 2022 — the correct citation for the
"Re3's Edit module" reference in the hardening doc): Re3's own ablations found their
Plan and Rerank modules load-bearing but their **Edit module made little measurable
difference**. The critic-plus-regenerate loop this pipeline already uses is a reasonable
substitute, not an inferior one — don't oversell a dedicated edit pass this paper's own
data doesn't strongly support.

---

## 3. Mechanical, code-level checks in `validate_script`

Prompt instructions the model can quietly ignore aren't enough for anything the pipeline
actually depends on — the novelty floor is a code-level check for the same reason. Two
additions, same shape as the existing `TITLE_MAX_CHARS` check (raise `ValueError`,
caught by the same bounded-regenerate loop as §2):

- **Sentence-length variance as a burstiness proxy.** Neither cited burstiness source
  (Quillbot, StealthGPT) turned out to have a computable formula — confirmed from
  primary text, both are purely qualitative ("variation in length/structure/word use"
  vs. AI's tendency toward uniformity), with StealthGPT unreachable on retry. So: don't
  cite a number that doesn't exist. Instead, own this as the project's metric: split
  each segment's narration on Arabic sentence terminators (`.` `؟` `!`), compute
  word-count standard deviation across sentences, reject/regenerate segments whose
  stddev falls below a threshold tuned empirically after eyeballing a few real scripts
  (same "start conservative, tune from observed output" approach the idea-stage floor
  used). Pair this with a `PROMPT_TMPL` addition asking for mixed short/long sentence
  rhythm — the prompt asks, the code verifies.
- **Banned stock phrasing.** A short denylist of MSA stock transition phrases (في
  الختام، تجدر الإشارة إلى أن، من الجدير بالذكر أن، وفي نهاية المطاف، and similar) checked
  via substring match against generated narration — fail loud and regenerate, exactly
  like the title-length check. The `stop-slop`/humanizer-style checklist already
  available in this environment is a reasonable starting rubric for the Arabic
  equivalents rather than inventing one from scratch.

---

## 4. Narrative structural variety

Confirmed in detail from the same Arabic story-generation paper (primary source, ar5iv
mirror): to stop GPT-4 from generating "1,000 subtly-the-same stories," the authors used
a 12-feature randomized prompt template — **age, place, ending type, dialogue, number
of characters, moral, topic, country, season, activity, emotion, plot twist** — with
**age, number of characters, and country forced into every prompt**, the other nine
included probabilistically (the paper doesn't state the exact inclusion probability in
the accessible text, so don't cite one).

Most of those 12 features are fiction-specific (moral, characters, dialogue) and don't
fit an 8-subtopic documentary MSA narration. The transferable pattern is the mechanism,
not the feature list: `PROMPT_TMPL` currently produces the same fixed shape every run
(intro, 8 subtopics, outro), and run daily for months, every video's arc will read
identically regardless of topic. A small set of documentary-appropriate structural
features, included probabilistically per run:

- Which subtopic (if any) carries the most surprising/twist-like reveal.
- Outro shape: closes on a question vs. a declarative statement.
- Structure: strict chronological order vs. reveal-first (state the surprising fact
  early, then unpack how it came to be).

This is a prompt-template change to `CANDIDATE_PROMPT_TMPL`/`PROMPT_TMPL`, not new
infrastructure — pick a feature combination in Python (`random.choice`, no seed needed
for a daily cron) and interpolate it into the existing prompt string.

---

## 5. Voiceover/TTS: text preparation and disambiguation

### Text-prep lever (the only lever available — the TTS engine itself is fixed)

*Guo et al., Kathaka (arXiv:2011.02252)* — confirmed 13.2% relative naturalness
improvement from sentence-level prosody sampling conditioned on syntactic context via
BERT + graph attention over parse trees. This is an architecture-level result and can't
be replicated by prompt tricks — `edge-tts` isn't getting a new prosody model. But the
underlying causal insight transfers as a text-prep guideline: a context-blind TTS engine
has less opportunity to misjudge intonation/stress on a short, syntactically
self-contained sentence than on a long compound one. Add to `PROMPT_TMPL`: prefer
several short, clear sentences per segment over one long compound sentence — this also
directly supports the burstiness/mechanical-check goal in §3, so it's one prompt change
serving two purposes.

*ArTST (arXiv:2310.16621)* confirms MSA TTS is a documented lower-resource, harder
problem than English TTS (pretraining measurably helps MSA TTS specifically) — this sets
realistic expectations for `edge-tts`'s Arabic voices during the mandatory listening
spot-check in build order stage 4; a flatter, less natural result than English TTS is
expected, not a sign something's broken.

### New idea: selective diacritization to fix a specific, documented failure mode

Kchaou et al.'s MSA-phonetics work (full text inaccessible, but the mechanism is
independently well-established): standard MSA orthography omits diacritics, and
gemination (consonant doubling) plus short-vowel quality are marked *only* by
diacritics that aren't present in normal written text. A TTS engine fed undiacritized
MSA has to guess vowel quality and gemination from context — this is the concrete,
addressable root cause behind mispronunciation on geminated consonants and the four
emphatic consonants (ص ط ض ظ), not a generic "TTS sounds off" complaint.

This is directly actionable and currently unaddressed: have `generate_script.py`
request selective tashkeel (diacritics placed only on ambiguous words, not full
vocalization of every letter) as part of the narration text it generates, so `edge-tts`
receives disambiguated input on exactly the words where undiacritized MSA is genuinely
ambiguous. This is a `PROMPT_TMPL` instruction, not new infrastructure — the model that's
already writing the MSA narration is capable of adding diacritics where it improves
clarity.

### Spot-check checklist addition

`CLAUDE.md`'s build order already requires listening to a full concatenated voiceover
before trusting the timing math. Add to that listen: check specifically for mishandled
gemination (shadda) and the four emphatic consonants (ص ط ض ظ) — these are the
documented failure modes per the phonetics research, not generic mispronunciation to
listen for vaguely.

---

## 6. Images: Pollinations prompt concreteness

Confirmed: Rombach et al. (Latent Diffusion / Stable Diffusion, arXiv:2112.10752)
conditions generation on a frozen CLIP text encoder's embedding of the prompt — short,
concrete, visually-descriptive prompts land better than abstract phrasing because
that's what the encoder was trained to condition on well. (The specific "concrete nouns
beat abstractions" mechanic is well-established domain knowledge rather than something
newly extracted from the paper's abstract-only accessible text — treat it as reasonably
solid, not freshly re-verified here.) When `fetch_images.py`'s Wikimedia-first search
fails and it falls through to Pollinations, prefer `image_prompt_en` phrasing with
concrete visual nouns — place, object, era, color, lighting — over the abstract
subtopic phrasing that works fine for narration. This is a small addition to the
`image_prompt_en` instruction already in `PROMPT_TMPL`.

---

## 7. Captions: correcting the cps guidance

`docs/research-papers.md` cites Szarkowska & Gerber-Morón's eye-tracking line of
research as establishing "below ~20 cps is the safe zone." Having read the actual PLOS
ONE paper (full text retrieved): that framing undersells the finding. The study tested
12/16/20 characters-per-second and found **subtitle speed did not affect comprehension
at any tested speed, including 20 cps** — slower subtitles (12 cps) actually caused
*more* wasted re-reading/revisiting, not better comprehension, while faster subtitles
were read efficiently. The paper explicitly argues the traditional "6-second rule"
(implying ~12 cps) is unnecessarily slow for modern viewers.

Practical correction: **20 cps tested clean, it's not a ceiling to nervously avoid.**
`build_captions.py` doesn't currently pad caption display time — captions already track
natural narration speed via word timestamps, so there's no padding decision to
reconsider. The one concrete, low-effort action: add a computed cps value to
`build_captions.py`'s `main()` output (average and max cps across lines), so the
`CLAUDE.md`-mandated stage-7 spot-check ("open captions.ass and spot-check lines by
hand") has an actual number to check against the ~20 cps research-validated range,
rather than eyeballing sync with no reference point. If a line runs far past 20 cps,
that's a signal the narration itself was rushed for that segment — a script pacing
issue to reconsider, not a captions-stage bug to fix by slowing the display.

---

## 8. Deferred: automated thumbnails

Habel et al. (Journal of Business Research; abstract-level access — full study
paywalled) studied 3,745 branded YouTube videos using the Elaboration Likelihood Model:
central-route cues (element/object complexity — informativeness) and peripheral-route
cues (color, brightness, image quality) both associate with view-through rate. This
gives dimensions to *measure*, not a generation recipe, and the exact per-attribute
direction/magnitude wasn't accessible from the paywalled text.

If this pipeline ever adds automated thumbnails, it's achievable with the existing
Pillow dependency alone — crop a high-zoom frame from `build_zoom_clips.py`'s output,
boost contrast/saturation, overlay short title text — no new ML dependency, no paid API.
But nothing in the accessible research argues this is worth building now, and
`CLAUDE.md`'s "don't add features beyond what's needed" plus the project's own YAGNI
instinct both argue for deferring this until the base pipeline (idea through upload) is
proven and the user actually asks for it.

---

## What not to do (consolidated)

- Don't add a second LLM vendor for cross-model verification — violates the no-paid-API
  constraint, and Du et al. already validates the same-model variant this project uses.
- Don't scrape Google Trends or use `pytrends` — unofficial, ToS-fragile, breaks
  silently.
- Don't build any fine-tuning or model-training pipeline — needs a GPU and a paid
  dataset-construction API this project doesn't have; a different project entirely.
- Don't build a world-state graph, NER pipeline, or separate consistency-validation
  stage for an 8-segment single-call script — a dict-in-prompt does the same job at
  this pipeline's actual scale.
- Don't let `topical_relevance` or any new critic score become a gate — floors reject
  bad output; scores break ties among already-viable candidates, nothing more.
- Don't let any new critic pass turn into an unbounded retry loop — reuse the existing
  `CLI_ATTEMPTS`/backoff shape, and a run that can't clear the bar after bounded
  attempts fails loud, exactly like `IdeaQualityError` does today.
- Don't let the script-stage debate grow past its fixed 3-critic/2-round shape into an
  adaptive "keep debating until judges converge" loop — that's the adaptive
  stability-detection mechanism (§2), explicitly deferred until there's real run data
  showing a fixed 2 rounds is insufficient. Two fixed rounds, six total critic calls,
  is the bound; don't let it creep upward per-script.
- Don't cite a burstiness formula, an exact 12-feature inclusion probability, or
  per-attribute thumbnail magnitudes as established fact — none of the fetched sources
  actually specify these; the sections above say so explicitly rather than inventing
  numbers to sound more certain than the evidence supports.

---

## Sources

Confirmed from primary text (fetched and read directly this pass):

- El-Shangiti, Alwajih & Abdul-Mageed, "Arabic Automatic Story Generation with Large
  Language Models," [arXiv:2407.07551](https://arxiv.org/abs/2407.07551) — read via
  ar5iv HTML mirror; 5-axis rubric, 12-feature template, MSA/dialect gap, human-vs-judge
  divergence all confirmed from full text.
- Du et al., "Improving Factuality and Reasoning in Language Models through Multiagent
  Debate," [project page](https://composable-models.github.io/llm_debate/) — 3 agents,
  2 rounds, same-model variant confirmed.
- "Multi-Agent Debate for LLM Judges with Adaptive Stability Detection,"
  [arXiv:2510.12697](https://arxiv.org/abs/2510.12697) — Beta-Binomial/KS stopping rule
  confirmed from full text.
- "Recursive Reprompting and Revision" (Re3), [arXiv:2210.06774](https://arxiv.org/abs/2210.06774),
  EMNLP 2022 — Plan/Rerank/Edit module structure and ablation results confirmed from
  full text.
- Character-Grounded Multi-Agent Story Generation ("Magnet"),
  [arXiv:2607.00918](https://arxiv.org/abs/2607.00918) — world-state graph mechanism
  confirmed from full text.
- Szarkowska & Gerber-Morón, subtitle-speed eye-tracking study, PLOS ONE — full text
  retrieved; 12/16/20 cps results and the "6-second rule is outdated" argument
  confirmed directly (corrects the framing in `docs/research-papers.md`).
- YouTube Data API `videos.list` — [implementation docs](https://developers.google.com/youtube/v3/guides/implementation/videos) —
  1-quota-unit cost and `regionCode` parameter confirmed.
- Wikimedia pageviews REST API (`/metrics/pageviews/top/...`) — confirmed via direct
  API documentation lookup; no key, per-project including `ar.wikipedia.org`.

Confirmed from abstract only (full text paywalled or unparseable — treat detail beyond
what's stated here as unverified):

- Madaan et al., "Self-Refine," [arXiv:2303.17651](https://arxiv.org/abs/2303.17651) —
  loop structure and ~20% figure confirmed; task-type breadth and stopping criterion
  not confirmed.
- Huang et al., hallucination survey, ACM TOIS, DOI 10.1145/3703155 — existence and
  general taxonomy area confirmed; exact intrinsic/extrinsic definitions not extracted.
- Co-DIRECT, Writer/Actor/Critic drama framework, ScienceDirect — role names and
  knowledge-graph-driven refinement confirmed; interaction protocol not accessible.
- Guo et al., Kathaka, [arXiv:2011.02252](https://arxiv.org/abs/2011.02252) — mechanism
  and 13.2% figure confirmed from abstract/intro.
- ArTST, [arXiv:2310.16621](https://arxiv.org/abs/2310.16621) — architecture and
  MSA-is-lower-resource claim confirmed; no MOS numbers extracted.
- Habel et al., thumbnail attributes, Journal of Business Research — ELM framing and
  cue categories confirmed; per-attribute magnitudes not accessible.
- Rombach et al., Latent Diffusion Models, [arXiv:2112.10752](https://arxiv.org/abs/2112.10752) —
  CLIP-conditioning mechanism confirmed at abstract level.

Not independently confirmed this pass (kept in the original docs, not re-verified, or
found unreadable on retry):

- "Large Language Models Powered Multiagent Ensemble for Mitigating Hallucination,"
  arXiv:2410.16543 — PDF extraction failed (encoding issue); the ~30% hallucination
  reduction figure in `docs/hardening-story-generation.md` is not re-confirmed here.
- Kchaou et al., MSA phonetics for speech synthesis, ResearchGate — inaccessible
  (403); gemination/diacritization claims above sourced from independent secondary
  confirmation, not the primary paper itself.
- Quillbot and StealthGPT burstiness blog posts — confirmed as purely qualitative, no
  formula in either (StealthGPT unreachable on retry); already correctly flagged as
  non-peer-reviewed in the original doc.
- Loewenstein/Golman curiosity theory — confirmed from the CMU-hosted companion PDF;
  inverted-U and "specific, nameable gap" mechanism both confirmed.

New source used for §1 (trending seeding), not in either original doc:

- Wikimedia Analytics REST API, pageviews/top endpoint —
  [documentation](https://wikimedia.org/api/rest_v1/) — confirmed keyless, per-project,
  no ToS fragility (official Wikimedia infrastructure, same vendor family already used
  for Commons images).
