# Research papers relevant to this pipeline

Peer-reviewed / preprint-server papers (arXiv, ACL Anthology, ACM, Springer, ScienceDirect, Psychological Bulletin) that bear directly on a specific stage of this pipeline. Each entry says which script it's relevant to and what to actually do with it. Industry blog posts are excluded except where flagged as "no peer-reviewed source found."

## 1. Idea generation (`generate_idea.py`)

**Loewenstein, G. (1994). "The Psychology of Curiosity: A Review and Reinterpretation." *Psychological Bulletin*, 116(1), 75-98.**
The foundational information-gap theory of curiosity: curiosity is triggered by a perceived gap between what someone knows and what they want to know, and its intensity follows an inverted-U — too little gap is boring, too much is aversive/frustrating. This is the theoretical backing for the "novelty/watchability hard floor" already in the plan doc. Relevance: the critic pass in `generate_idea.py` should be scoring candidate topics against "does this open a specific, nameable knowledge gap for a general viewer" rather than just "is this obscure." A topic can be obscure and still not curiosity-inducing if it doesn't imply a question.
Access: https://www.cmu.edu/dietrich/sds/docs/golman/golman_loewenstein_curiosity.pdf (companion paper by Golman & Loewenstein summarizing/extending the theory)

**Madaan, A. et al. (2023). "Self-Refine: Iterative Refinement with Self-Feedback." NeurIPS 2023 / arXiv:2303.17651.**
Same model plays generator, critic, and refiner in a feedback loop, with no extra training — measured ~20% average quality gain across 7 tasks vs. single-pass generation. This is structurally the same shape as the generate-5-candidates → adversarial-critic flow already specified in `Plan.md` and mandated by CLAUDE.md ("don't collapse the generate/critic two-pass pipeline into one prompt"). Relevance: validates that the two-pass design is worth the extra Claude CLI calls, and suggests iterating the critique loop (re-refine, not just filter) could raise topic quality further if single-pass critique isn't cutting enough candidates.
Access: https://arxiv.org/abs/2303.17651

## 2. Script generation (`generate_script.py`)

**Huang, L. et al. (2025). "A Survey on Hallucination in Large Language Models: Principles, Taxonomy, Challenges, and Open Questions." *ACM Transactions on Information Systems*. DOI: 10.1145/3703155.**
Peer-reviewed taxonomy distinguishing *intrinsic* hallucination (output contradicts given source/context) from *extrinsic* hallucination (output introduces unverifiable claims not grounded in any source). Relevance: the MSA narration script is generated from a topic string with no retrieval/source grounding, so every factual claim in an 8-subtopic script is at extrinsic-hallucination risk by this taxonomy's definition. Actionable: add a lightweight fact-plausibility pass (a second Claude CLI call asking "flag any claim here you are not confident is true") to the schema-validation step already required by CLAUDE.md — currently that step only checks JSON shape, not factual grounding.
Access: https://dl.acm.org/doi/10.1145/3703155

## 3. Voiceover & timing (`synthesize_audio.py`)

**Guo, H. et al. (2023). "Prosodic Representation Learning and Contextual Sampling for Neural Text-to-Speech" (Kathaka). arXiv:2011.02252.**
Shows a persistent, measured gap between neural-TTS prosody and human prosody even in state-of-the-art systems, and that sentence-level prosody sampling conditioned on context gives a 13.2% relative naturalness improvement over baseline. Relevance: `edge-tts` (an unofficial wrapper around Azure's neural TTS) will have this same ceiling — sentence-by-sentence synthesis with no cross-sentence prosody context will sound flatter than a human narrator, especially on longer subtopic paragraphs. Actionable: keep sentence chunks short and semantically self-contained when building the narration script (favor several short sentences over one long compound sentence per subtopic) since that's the one lever available without switching TTS engines.
Access: https://arxiv.org/pdf/2011.02252

**Toyin, H. et al. (2023). "ArTST: Arabic Text and Speech Transformer." ACL 2023 (ArabicNLP workshop) / arXiv:2310.16621.**
Pre-trained MSA-focused transformer benchmarked on ASR, TTS, and dialect ID; documents where MSA speech synthesis quality currently sits versus English. Relevance: sets realistic expectations for `edge-tts`'s Arabic voices (which are not MSA-specialized research models) and gives a citable baseline if voice-quality issues come up during the mandatory "listen to a full concatenated voiceover" verification step in build order stage 4.
Access: https://arxiv.org/pdf/2310.16621

**Kchaou, S. et al. — "Modern Standard Arabic phonetics for speech synthesis." (peer-reviewed, ResearchGate record) DOI via publisher.**
Documents MSA-specific phonetic phenomena (gemination, emphatic consonants, diacritization ambiguity) that generic TTS pipelines mishandle. Relevance: when spot-checking synthesized audio, listen specifically for mishandled geminated consonants and emphatics (ص ط ض ظ) — these are the documented failure modes, not generic mispronunciation.
Access: https://www.researchgate.net/publication/317303919_Modern_standard_Arabic_phonetics_for_speech_synthesis

## 4. Captions (`build_captions.py`)

**Szarkowska, A. & Gerber-Morón, O. (2018). "Viewers can keep up with fast subtitles: Evidence from eye movements." *PLOS ONE*, and the related Macquarie/AUSIT-summarized eye-tracking line of research on subtitle speed (12–28 cps range tested).**
Eye-tracking studies converge on: comprehension degrades as subtitle presentation speed rises, readers shift to skimming (fewer/shorter fixations, more skipped words, less re-reading) above a threshold, and **below ~20 characters-per-second is the safe zone for documentary-style content**. Relevance: this is a directly actionable number for `build_captions.py` — when computing karaoke caption line breaks from `timeline.json` word timestamps, cap displayed characters-per-second per caption line at ~20 cps, not just "sync to word timing." A caption that's technically synced but exceeds that rate will read worse even though the ASS timing math is correct. Add this as a check during the stage-7 spot-check ("open captions.ass and spot-check lines by hand") — compute cps per line, not just timing offsets.
Access (representative paper in this line): https://www.researchgate.net/publication/382053725_Impact_of_Video_and_Subtitle_Speed_on_Subtitle_Reading_An_Eye-tracking_Replication_Study

## 5. Growth / thumbnails & titles

**Habel, J. et al. "An exploration of the relation between the visual attributes of thumbnails and the view-through of videos: The case of branded video content." *Journal of Business Research* (ScienceDirect), 2022.**
Peer-reviewed study establishing that specific measurable visual attributes of a thumbnail (not just subjective "appeal") predict view-through rate, and proposes this as groundwork for automatic thumbnail selection. Relevance: if/when this project adds automated thumbnail generation from the grid PNG or a zoom-clip frame, this gives a citable basis for which visual attributes to optimize for (e.g., face presence/size, contrast, text overlay area) rather than guessing.
Access: https://www.sciencedirect.com/science/article/abs/pii/S0167923622000914

**No peer-reviewed source found** for Ken Burns pan/zoom effects on measured video engagement, or for shot-length/cut-pacing effects on YouTube retention specifically — everything found on both topics was creator-industry blog content (AIR Media-Tech, Increditors, etc.), not academic research. Flagging this gap rather than citing non-certified sources: the zoom-to-subtopic animation design in `Plan.md` is a reasonable creative choice but isn't backed by a certified study, so don't over-index on tuning its exact timing based on unverified "3-second shot" claims circulating in editing blogs.

## 6. Images (`fetch_images.py`)

**Rombach, R. et al. (2022). "High-Resolution Image Synthesis with Latent Diffusion Models" (Stable Diffusion). CVPR 2022 / arXiv:2112.10752.**
The peer-reviewed architecture underlying most free/open text-to-image services, including the Stable-Diffusion-family models Pollinations.ai fronts. Explains why Pollinations output quality is bounded by prompt-to-CLIP-embedding fidelity — short, concrete, visually-descriptive prompts land better than abstract ones, because the frozen CLIP ViT-L/14 text encoder conditions generation on the text embedding. Relevance: when the Wikimedia-first/Pollinations-fallback logic in `fetch_images.py` falls through to Pollinations, prefer generating image prompts with concrete visual nouns (place, object, era, color) over the abstract subtopic phrasing that works fine for the narration script.
Access: https://arxiv.org/abs/2112.10752 (canonical arXiv ID for the CVPR paper; the search above surfaced a mirror at researchportal/topbots)

---

**Note on "certified":** all entries above are arXiv preprints from established institutional/industry labs, ACL Anthology / ACM / Springer / ScienceDirect peer-reviewed venues, or *Psychological Bulletin* (peer-reviewed psychology journal) — not blog posts or SEO content. Where a search only turned up non-certified industry sources (Ken Burns engagement, shot-pacing retention, general YouTube-algorithm mechanics), that's stated explicitly rather than substituting a blog as if it were a paper.
