# Hardening prompt and story generation

Research notes on tightening Stage 1-2 (`generate_idea.py`, `generate_script.py`) beyond schema validation, so the content itself gets checked before it reaches TTS, not just its JSON shape. No code here: this is groundwork for a future implementation pass. Every recommendation stays inside the hard constraints in `CLAUDE.md`: Claude Code CLI only, no paid APIs, bounded retries, fail loud instead of falling back.

## Where things stand today

`generate_idea.py` already runs a two-pass generate-then-critic pipeline with a hard floor enforced in Python (`pick_best`, `NOVELTY_FLOOR`/`WATCHABILITY_FLOOR`). A separate CLI call scores candidates, and the code overrides the model's own `best_index` if it falls short. That's the strongest piece of the pipeline.

`generate_script.py` has no equivalent. `validate_script` checks shape: eight subtopics, non-empty fields, title length. It never asks whether the narration sounds like a person wrote it, whether a claim is checkable, or whether a segment would hold attention for 30-45 seconds. A script can pass every assertion in `validate_script` and still read flat, clichéd, or subtly wrong, and nothing downstream catches it. Closing that gap is the point of the three ideas below.

## 1. Multi-agent dogfooding: separate writer and critic passes

The idea-stage critic already proves the core mechanism this project should lean on harder: a fresh CLI call with no memory of generating the content is harsher, and less self-lenient, than asking one call to critique its own output in the same turn. `Plan.md` §4.1 treats that as the load-bearing design decision behind the two-pass structure. Research backs it up. Multi-agent debate setups improve correlation with human judgment by roughly 10-16% over single-pass prompting on open-ended generation and dialogue benchmarks (Improving Factuality and Reasoning in Language Models through Multiagent Debate, ICML 2024). Writer/critic role splits show up repeatedly in current narrative-generation systems too: Co-DIRECT's Writer/Actor/Critic agents, and the Writer-Editor-Actor pattern in HoLLMwood-style pipelines, both use a dedicated critic agent that never touches generation.

One caveat specific to this project: constraint #1 rules out calling a second vendor's model as an independent cross-check. The literature's strongest hallucination-reduction results come from cross-model ensembles (majority voting across differently-trained models cuts hallucination rates by roughly 30% in one benchmark), but that needs a second paid API key, which this project doesn't have. The mechanism that is available, and already validated in this codebase, is same-model, different-persona, separate-call: a fresh Claude CLI invocation with no shared context, framed as a distinct role. It's weaker than true cross-model debate, but it still captures most of the benefit the idea-stage critic already demonstrates, and costs nothing beyond CLI wall-clock time.

Concretely, this means giving `generate_script.py` the same shape `generate_idea.py` already has:

- A **Writer** pass produces `script.json` (what exists today).
- A **Continuity/fact critic** pass, run as a separate `ask_claude_json` call, checks whether each subtopic's narration delivers on the checkable detail its `specific_anchor` promised in `idea.json`, rather than drifting into generic filler.
- A **style critic** pass (see idea 3) scores each segment against a human-voice rubric.
- A hard floor in Python, structurally identical to `pick_best`/`IdeaQualityError`. If a segment scores below floor, the run regenerates it (bounded, the same `CLI_ATTEMPTS` pattern already in `ask_claude_json`) or fails loudly. It never ships a segment that didn't clear the bar.

This is additive to the existing choke-point design. `ask_claude_json` stays the single place that talks to Claude; the critic passes are just more calls through it, exactly like the idea-stage critic already is.

## 2. Grounding topics in what's currently relevant

`generate_idea.py`'s candidate prompt already grants `WebSearch,WebFetch` and instructs the model to search for real, lesser-known material, so web grounding for novelty already exists. Timeliness grounding is missing: nothing nudges topic selection toward something with a live reason to exist right now (an anniversary, a season, a place recently in the news), and that's a real lever for reach on a platform whose recommendation system rewards topical relevance.

Two free, in-constraint ways to add this:

- **The YouTube Data API the pipeline already authenticates against.** `videos.list?chart=mostPopular&regionCode=<code>` costs 1 quota unit (versus 100 for `search.list`), and Arab-country region codes could be queried dozens of times a day without denting the 10,000-unit daily budget the upload stage already shares. This surfaces what's landing with an Arabic-speaking audience right now, using an API surface and OAuth credential the project already has: no new dependency, no new secret.
- **Claude CLI's own `WebSearch` tool**, already permitted in the candidate-generation call. The candidate prompt could ask it to note whether a candidate ties to a real anniversary or current event, as one more field on each candidate object, rather than adding a separate pipeline stage.

Do **not** reach for `pytrends` or a scraped Google Trends endpoint. It's an unofficial, ToS-fragile pseudo-API with no key: exactly the kind of dependency that can silently break, which would violate constraint #6 (no silent fallback masking a broken source) the moment it does. Paid trend APIs (DataForSEO, Apify) are ruled out by constraint #1.

The more important design point: **trending should be a scored axis, not a gate.** A trending topic is, by construction, something people are already talking about, which cuts directly against the novelty floor `generate_idea.py` exists to enforce. The right integration is adding `topical_relevance` as a third field the critic pass scores, alongside `novelty` and `watchability`, used to break ties among already-viable candidates rather than as its own veto. Letting "trending" override the novelty floor would undo the design decision `Plan.md` §4.1 calls out as deliberate.

## 3. Making the narration actually read as human-written

This is where the biggest quality gap probably lives, because it's invisible to `validate_script`'s structural checks entirely. Two concrete, researched levers:

**Burstiness.** AI-generated prose tends toward uniform sentence length and paragraph shape. That flatness is what makes it read as machine-written even when every fact is correct. Human writing alternates: a long, clause-heavy sentence followed by a short, blunt one. `PROMPT_TMPL` currently specifies word-count ranges per segment but says nothing about sentence-length variance within a segment. That gap needs two things: a prompt addition asking for mixed short and long sentence rhythm, plus a mechanical check in code (sentence-length standard deviation per segment, computed the same way `validate_script` already computes word counts), so the constraint lives in code the same way the novelty floor does, rather than as a prompt request the model can quietly ignore.

**Banned stock phrasing.** A short denylist of stock AI transition phrases, the generic "in conclusion" and "it's worth noting" and their Arabic-register equivalents, checked mechanically against the generated narration the same way `validate_script` already checks `TITLE_MAX_CHARS`: fail loud and regenerate rather than silently ship the phrase. The `stop-slop` skill already installed in this environment encodes a broader version of exactly this checklist, predictable AI-writing tells to strip from prose. Its rubric is a reasonable starting point for the style-critic persona from idea 1, rather than inventing one from scratch.

**Concreteness over abstraction.** The script prompt already requires `image_prompt_en` to be a specific visual per subtopic. That same specificity discipline isn't yet required of the narration text itself. A prompt instruction to anchor each segment in one concrete sensory or visual detail, a smell, a sound, a named object, rather than a general statement, is the show-don't-tell principle current narrative-generation research keeps landing on: Dramatron's hierarchical decomposition and iterative suspense-prompting work both point at the same thing. Generic summary reads flat. Concrete anchoring reads as observed.

One caveat worth flagging rather than assuming away: nearly all the burstiness and human-voice research above was done on English text, and this pipeline generates Modern Standard Arabic, which has different rhythm and register conventions. One directly relevant paper, *Arabic Automatic Story Generation with Large Language Models* (arXiv 2407.07551), is worth reading before tuning the MSA prompt language, rather than porting English stylistic advice one-to-one.

## 4. What the Arabic story-generation paper adds

Read alongside this document: El-Shangiti, Alwajih & Abdul-Mageed, "Arabic Automatic Story Generation with Large Language Models," arXiv:2407.07551, the paper already cited in section 3.

First, what doesn't transfer. The paper's actual contribution, fine-tuning a 7-billion-parameter AraLLaMA-2 model with QLoRA on a purpose-built training dataset, needs a GPU training pipeline and a paid GPT-4 API to build that dataset in the first place. None of that fits here. `CLAUDE.md` rules out paid APIs outright, and this pipeline was never meant to train a model; it prompts one, through the Claude Code CLI, once per run. Fine-tuning isn't a heavier version of what's already built here; it's a different project, and nothing below recommends starting one.

What does transfer is the paper's evaluation design, and it maps directly onto the gap idea 1 of this document already identified: `generate_script.py` has no content-quality critic.

**A validated five-axis rubric, not an invented one.** The paper's GPT-4-judge prompt scores every story on five axes: Fluency, Coherence, Instruction Following, Consistency, and Variety, whether the story actually lands in the requested register instead of defaulting to the model's most common one. That last axis exists because the authors caught GPT-4 quietly favoring MSA even when a dialect was explicitly requested, and had to add a dedicated scored check to catch it. This pipeline doesn't generate dialects, but `PROMPT_TMPL` in `generate_script.py` makes a structurally identical request: natural spoken MSA, no overly literary or written register. A model asked for the harder, less-common register and given an easy way to drift toward the one it saw more of during training is the same failure mode the paper documents, one register-axis over from theirs. The style-critic persona proposed in idea 1 should score register-adherence as its own explicit field, the way the paper's Variety axis does, instead of folding it into a vague "sounds human" catch-all.

**Consistency is a real, currently unchecked gap.** The paper treats Consistency, whether a name, trait, or detail stays stable across the story, as one of its five core axes, and Re3's dedicated Edit module exists for the same reason: a single long generation call is where facts drift. `generate_script.py` produces all eight subtopics in one call, and `validate_script` never checks whether they agree with each other, only whether each one is individually well-formed on its own. A location named in `specific_anchor`, or a date given in subtopic 2 and contradicted in subtopic 6, would pass validation untouched. Add cross-segment consistency as a scored field on the same critic pass, not a separate stage.

**The automatic judge and human raters disagreed, and that's informative, not disqualifying.** In the paper's own human comparison, Model B scored higher on the GPT-4 judge, but Model A was preferred by human raters 70% of the time for MSA content. The authors ran both evaluations anyway, specifically to catch that kind of divergence. The lesson here isn't "don't trust the critic pass," it's "keep the critic as a hard floor that rejects clearly bad output, not a score to maximize." That's already how `pick_best` works at the idea stage, and it's the right shape for the proposed script-stage critic too: a gate, not an optimization target. It also argues for occasionally listening to a finished voiceover against what the critic scored highly, the same spot-check discipline `CLAUDE.md`'s build order already requires before trusting TTS timing.

**A randomized feature template solves a diversity problem this pipeline doesn't have yet, but will.** To stop GPT-4 from generating "1,000 subtly-the-same stories about a fox and a hen," the authors built a prompt template with 12 optional narrative features (ending type, whether the story includes dialogue, a plot twist, an emotional throughline, and more), each included by chance, with three forced into every prompt. `PROMPT_TMPL` in `generate_script.py` has no equivalent: every script gets the same fixed shape (intro, eight subtopics, outro) with no variation in structural device or narrative angle. Run this pipeline daily for a few months and every video's eight-subtopic arc reads the same way regardless of topic. A small set of optional structural features, which subtopic carries the twist, whether the outro poses a question or lands a statement, chronological order versus a reveal-first structure, included probabilistically, would do for this pipeline what the 12-feature template did for theirs. It's a prompt-template change, not new infrastructure.

**Staying MSA-only is a decision this paper's own data supports, not one to revisit.** Every model in the paper, including the authors' own, scored measurably worse on dialectal generation than on MSA, which the authors attribute to a straightforward, unresolved data imbalance in Arabic LLM pretraining. `Plan.md` §4.2 specifies MSA narration only. That's the register current models handle most reliably, per this paper's own results, so there's no case here for adding dialect variety for authenticity.

## Recommended next step, in order

1. Add the content-quality critic pass to `generate_script.py`, mirroring `pick_best`/`IdeaQualityError` exactly. This closes the biggest actual gap and reuses a pattern already proven in this codebase.
2. Give that critic pass named axes lifted from the paper's validated rubric instead of an invented one: Fluency, Coherence, Instruction-Following, register-adherence (this pipeline's analog of the paper's Variety axis), and cross-segment Consistency.
3. Fold `topical_relevance` into the existing idea-stage critic prompt as a scored, not gating, field, optionally seeded by a `chart=mostPopular` call against the YouTube API the project already authenticates against.
4. Add burstiness and banned-phrase checks as mechanical, code-level gates, not just prompt instructions, in `validate_script`, using the `stop-slop` skill's checklist as the starting rubric.
5. Add a small set of optional, probabilistically included narrative features to `PROMPT_TMPL` (twist placement, outro shape, chronological versus reveal-first structure), so scripts don't converge on one shape over months of daily runs.

Four things to avoid: adding a second LLM vendor for cross-model verification (violates the no-paid-APIs constraint), scraping Google Trends (fragile, ToS-risk, no key means no accountability when it breaks), building any kind of fine-tuning or training pipeline (a different project, needs a paid API and a GPU this repository doesn't use), and letting any of these new critic passes turn into an unbounded retry loop. Every regenerate-on-failure path should reuse the existing `CLI_ATTEMPTS`/backoff shape already in `ask_claude_json`, and a run that can't clear the bar after those bounded attempts should fail, exactly like `IdeaQualityError` does today.

## Sources

- [Improving Factuality and Reasoning in Language Models through Multiagent Debate](https://composable-models.github.io/llm_debate/)
- [Multi-Agent Debate for LLM Judges with Adaptive Stability Detection](https://arxiv.org/html/2510.12697v1)
- [Large Language Models Powered Multiagent Ensemble for Mitigating Hallucination](https://arxiv.org/pdf/2410.16543)
- [Multi-LLM Verification Pipeline (Emergent Mind)](https://www.emergentmind.com/topics/multi-llm-verification-pipeline)
- [Co-DIRECT: knowledge-augmented multi-agent framework for interactive drama script generation](https://www.sciencedirect.com/science/article/abs/pii/S0957417425041867)
- [Character-Grounded Multi-Agent Story Generation for Long-Form Narratives](https://arxiv.org/html/2607.00918)
- [Burstiness & Perplexity (Quillbot)](https://quillbot.com/blog/ai-writing-tools/burstiness-and-perplexity/)
- [Perplexity and Burstiness in AI Detection Explained](https://www.stealthgpt.ai/blog/how-do-perplexity-and-burstiness-make-ai-text-undetectable)
- [Arabic Automatic Story Generation with Large Language Models](https://arxiv.org/pdf/2407.07551)
- [YouTube Data API: Implementation, Videos](https://developers.google.com/youtube/v3/guides/implementation/videos)
- [How to Use YouTube Data API for Regional Trending Videos](https://dev.to/ahmet_gedik778845/how-to-use-youtube-data-api-for-regional-trending-videos-119m)
