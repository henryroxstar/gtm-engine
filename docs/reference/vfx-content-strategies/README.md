# Viral VFX & Short-Form Content Strategy Reference Pack

This directory contains distilled, de-branded knowledge packs, technical VFX recipes, hook databases and a viral format taxonomy, all extracted from a paid short-form VFX course (core video curriculum, a VFX module library, an asset pack bundle and bonus live-event recordings).

---

## 1. Storage Architecture: Tracked Reference vs. Raw Archive

Per `CLAUDE.md` §R9 (no real third-party names, creator handles or personal emails in tracked repository files) and repository size discipline:

| Layer | Location | Contents | Git Tracked? |
|---|---|---|---|
| **Distilled Playbooks & Taxonomy** | `docs/reference/vfx-content-strategies/` | Frameworks, pre-production gates, 30+ step-by-step VFX recipes, 350+ scrubbed hook templates and CTAs, and the aggregate 212-video format taxonomy (family-level counts only, no per-post rows). | **Yes** |
| **Raw Staging Archive** | `tmp/vfx-course-raw/` (also kept in the operator's private storage) | Full verbatim video transcripts, raw course-page dumps, the raw research spreadsheets with the original creator handles and post links, plus a `MANIFEST.md` indexing the 18 asset folders (SFX, VFX overlays, green screens, backgrounds, fonts, LUTs). | **No** (`tmp/` is gitignored) |

---

## 2. Reference Pack Map

1. **[`viral-video-bootcamp-playbook.md`](./viral-video-bootcamp-playbook.md)**
   - **Source:** the course's core video curriculum (44 lessons, 29 full transcripts), its workbook and bonus live-event recordings.
   - **Contents:**
     - **The 3S Method:** Steal (structure), Swap (niche), Ship (90-minute execution cap).
     - **The Before/After Hook Formula & 5-Point Pre-Post Checklist.**
     - **The 3 Pillars of a Viral Hook:** Concept, Messaging, Visual (1–3 scoring rubric + Single-Variable Upgrade Rule).
     - **The Magnetic Hook Formula:** 5 Simultaneous Layers in 1.7 Seconds (Visual, Verbal, Audio, Text-on-Screen, Caption First Line) + Weak-to-Strong Hook Rewriter + The Hook Contract Rule.
     - **The 3Rs of Niche Clarity:** Recipient, Result, Reason + 30 Niche Positioning Statements across 15 industries + Symbolic Object vs. Visual Interrupt paths.
     - **The HAS Pre-Production Filter & 4-Check Pre-Production Gate:** Hack, Authenticity, Solution.
     - **The Tournament Method:** 5-Phase format testing matrix (Content Type × Delivery Style), 6-week testing window, and sequential metric reading order (*Views → Saves → Profile Visits → Shares/Comments*).
     - **Profile Conversion Architecture:** 2-line 3R bio, Single-Link rule, First-9-Posts grid audit, and 3 Visual Brand Decisions.
     - **The 3B Content Factory & 4 Content Pillar Buckets:** Build, Batch, Broadcast + The 3-Part Script Engine (`[Hook] → [Story Bridge] → [Payoff]`).

2. **[`vfx-vault-recipes-and-mechanics.md`](./vfx-vault-recipes-and-mechanics.md)**
   - **Source:** the course's VFX module library (144 lessons across Basic, Intermediate, Advanced, Green Screen, Keyframes, Problem Solving and Bonus modules).
   - **Contents:**
     - **The Triangle of Visual Effects:** Layers ("Video Cake" top-down desktop vs. bottom-up mobile), Masking (`Split`, `Rectangle`, `Circle`, `Invert`, `Feather`), and Keyframes (`Position`, `Scale`, `Rotation`, `Opacity`, `Easing`, Middle-Out 5-Keyframe Rule, and the 10% Fake Camera Zoom).
     - **Production & Filming Invariants:** Tripod lock-off, AE/AF lock, back-to-back natural-light clean plates, fluorescent flicker avoidance, physical floor markers, and the 50% Opacity Alignment Trick.
     - **Chroma Key (Green Screen) Engineering:** 6ft spill separation, 45° dual diffused screen lighting + independent 3-point subject lighting, high shutter speed for crisp matte edges, and spill suppression.
     - **30+ Step-by-Step VFX Recipes:** Each documented with *Visual Concept*, *Filming Protocol*, *Layer Stack*, *Mask & Keyframe Choreography*, *SFX/Audio Sync*, and *B2B/Product Adaptation*.

3. **[`viral-hook-bank.md`](./viral-hook-bank.md)**
   - **Source:** the course's proven viral hook library (6 sheet tabs) plus the workbook swipe files.
   - **Contents:**
     - **114 Business Hooks** (Template + Concrete Example)
     - **100 Influencer / Creator Hooks** (Template + Concrete Example)
     - **100 UGC & Product Hooks** (Template + Concrete Example)
     - **29 Outcome, Outcome+FOMO, and Negative Hooks**
     - **13 Conversion & Follow CTAs** (with visual overlay instructions)
     - **Viral Transition Match-Cut Hook Protocol** (4-step match-cut workflow + 22 reference reel structures)

4. **[`viral-vfx-format-taxonomy.md`](./viral-vfx-format-taxonomy.md)**
   - **Source:** a private 212-row research database of public short-form reels (15 columns).
   - **Contents:**
     - The **12 Master VFX Archetype Families** (`A1`..`A12`, covering 171 named effects), each with a B2B/SaaS adaptation blueprint, a coarse reach tier (high or mid) and a row count.
     - A **per-family catalog summary** (effect description, hook mechanic, recipe mapping, editing tags recorded), in place of the original per-post rows. No captions, hashtags, handles, links or exact per-post metrics are reproduced.
     - Aggregate editing-primitive and niche-suitability breakdowns.

---

## 3. External Asset Index (18 Asset Packs)

The course's asset bundle ships 18 curated downloadable packs of royalty-free production assets (pre-cut viral transition hook clips, audio SFX, royalty-free music, portals, shockwaves, tornados, animated fonts/emojis, stock footage, light leaks, LUTs, epic skies and camera overlays). They are indexed below by category for ingestion into `media-use`, `video-finish` and `video-remix`. The pointers to the actual packs live only in the private manifest under `tmp/vfx-course-raw/` and the operator's private storage; this file carries no external link or ID.

| # | Asset Pack Category | Asset Pack Name | Primary Pipeline Stage & Use Case |
|---|---|---|---|
| 1 | **Hook Library** | **Viral hook library (6-tab sheet)** | `video-script` / `content-studio` (ingested in full into `viral-hook-bank.md`) |
| 2 | **Hook Library** | **Viral video transition hooks (pre-cut MP4s)** | `video-remix` / `video-finish` (pre-downloaded 1.5s kinetic match-cut openers) |
| 3 | **Audio & Sound** | **Sound effects (SFX master library)** | `media-use` / `video-finish` (whooshes, impacts, pops, risers synced to VFX keyframes) |
| 4 | **Audio & Sound** | **Royalty-free music beds** | `media-use` / `hyperframes-audio` (background music beds for 5-Point Pre-Post Gate #3) |
| 5 | **Hero-Style VFX** | **Portals (spark rings and rifts)** | `video-finish` (`Screen` blend mode + 3-layer cutout sandwich) |
| 6 | **Hero-Style VFX** | **Shockwaves (impact and dash bursts)** | `video-finish` (HyperSpeed flash dash takeoff and stomp landing impacts) |
| 7 | **Hero-Style VFX** | **Tornados and weather vortex elements** | `video-finish` (outdoor environment composites and storm scenes) |
| 8 | **Graphical Elements** | **Animated emojis** | `video-finish` / `hyperframes-core` (hook emphasis and callout badges) |
| 9 | **Graphical Elements** | **Animated font pack 01** | `video-finish` (kinetic title reveals) |
| 10 | **Graphical Elements** | **Animated font pack 02** | `video-finish` (kinetic title reveals) |
| 11 | **Graphical Elements** | **Hand-drawn symbols and arrows** | `video-finish` / `infographic-handwritten` (pointing out props or screen regions) |
| 12 | **Graphical Elements** | **Neon glow overlays** | `video-finish` (`Screen` / `Add` blend mode accents) |
| 13 | **Video Elements** | **B-roll stock footage** | `video-render` / `media-use` (supplemental cutaway b-roll) |
| 14 | **Video Elements** | **Transition elements and matte wipes** | `video-finish` (scene-to-scene whip and burn transitions) |
| 15 | **Video Elements** | **Light leaks** | `video-finish` (`Screen` blend mode organic film flashes over cuts) |
| 16 | **Video Elements** | **Color grading LUTs** | `media-use` / `video-finish` (brand color grading and contrast look) |
| 17 | **Sky Composites** | **Epic skies (sky transition plates)** | `video-finish` (sky transition and time warp background plates) |
| 18 | **UI Overlays** | **Social-media and camera-recording view overlays** | `video-finish` (viewfinder frame HUDs and social proof badges) |

### 3.1 Free Resource Categories Recommended in the Course

Source these generically; do not pin the pack to a specific vendor.

- **VFX overlays and 3D elements:** a free footage and sound-effects library.
- **Stock video and audio:** a free stock-video site, a free platform audio library, a royalty-free music library and a free sound-effects archive.
- **Compression and quality preservation:** any video compressor. Course rule: keep short-form reel uploads **under 70 MB** to avoid aggressive platform re-compression artifacts.
- **Audio cleanup and voice:** a speech-enhancement tool and a text-to-speech voice tool (voice work in this repo goes through the engine's own audio skills).
- **Vector and icon assets:** a free icon site, an animated-icon site, a free font site and a free transition-pack store.

---

## 4. Mapping to GTM Engine Video & Content Skills

| GTM Engine Skill | Applicable Frameworks & Reference Docs |
|---|---|
| **`creator-brief`** | *3Rs of Niche Clarity*, *3 Pillars of a Viral Hook*, *HAS Filter*, *4-Check Pre-Production Gate*, *Symbolic Object vs. Visual Interrupt* (`viral-video-bootcamp-playbook.md`), *12 VFX Effect Archetypes* (`viral-vfx-format-taxonomy.md`) |
| **`video-script`** | *Magnetic Hook Formula (5 Simultaneous Layers in 1.7s)*, *Hook Contract Rule*, *3-Part Script Engine (`Hook → Story Bridge → Payoff`)*, *Before/After Hook Formula* (`viral-video-bootcamp-playbook.md`), *350+ Hook & CTA Bank* (`viral-hook-bank.md`) |
| **`video-storyboard`** | *Triangle of Visual Effects (Layer Stack Planning)*, *Clean Plate & Floor Marker Protocol*, *Symbolic Object Reveal Choreography* (`vfx-vault-recipes-and-mechanics.md`) |
| **`video-render` / `video-restyle`** | *30+ Step-by-Step VFX Recipes*, *Forced Perspective*, *Speed Ramp + Timelapse Sky*, *Portal / Hologram Composites* (`vfx-vault-recipes-and-mechanics.md`) |
| **`video-finish` / `hyperframes-*`** | *Middle-Out 5-Keyframe Rule*, *10% Fake Camera Zoom (`100% → 110%`)*, *Mask Feathering & Invert Choreography*, *5-Point Pre-Post Checklist (9:16 Safe Zones, Silent-Scroll Test)*, *SFX Sync Timing* (`vfx-vault-recipes-and-mechanics.md`) |
| **`video-score`** | *3-Pillar Hook Rubric (1–3 score per pillar)*, *5-Layer 1.7s Hook Audit*, *Hook Contract Delivery Check*, *Tournament Method Sequential Reading Order* (`viral-video-bootcamp-playbook.md`) |
| **`content-plan` / `format-router`** | *The Tournament Method (Content Type × Delivery Style Matrix)*, *6-Week Testing Window*, *4 Content Pillar Buckets*, *3B Content Factory* (`viral-video-bootcamp-playbook.md`) |
| **`content-studio`** | *Caption First-Line ("6th Hook") Rule*, *Weak-to-Strong Hook Rewriter*, *Sales vs. Follow CTA Formulas* (`viral-hook-bank.md`) |
| **`content-outcomes-sync`** | *Tournament Method Sequential Metric Hierarchy (`Views → Saves → Profile Visits → Shares/Comments`)*, *12-family reach tiers and engagement ranges* (`viral-vfx-format-taxonomy.md`) |
