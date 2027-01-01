# Viral VFX Format Taxonomy — 212-Video Benchmark Summary

Synthesized from a private 212-row research database of public short-form reels (15 columns per row). This file is deliberately aggregate-only: creator handles, personal and business names, captions, hashtags, links, discount codes, addresses, contact details and exact per-post view or engagement numbers are not reproduced here, and the per-post catalog is withheld. Only family-level counts, plain-language effect descriptions and coarse reach tiers remain (`CLAUDE.md` §R9). The row-level source lives only in the operator's private storage.

---

## 1. Executive Summary & Dataset Distribution

- **Total viral VFX videos analyzed:** `212` curated reels
- **Unique named effect variations:** `171` distinct effect labels consolidated into **12 Master VFX Archetype Families**
- **Reach range:** from tens of thousands of views to well over 100 million; the top tenth of reels exceeds 10 million views each
- **Engagement rate range** (`(Likes + Comments) / Views`): from under 1% to above 15%
- **Primary editing primitives tagged:**
  1. **Masking (`Split`, `Rectangle`, `Circle`, `Custom Brush`):** Primary composite engine across clean-plate reveals, clones, and wipes.
  2. **Match cuts:** Seamless frame-accurate cuts on peak motion (wardrobe swaps, stomp transitions, prop catches).
  3. **Keyframes (`Position`, `Scale`, `Rotation`):** Animating flying props, mask wipes, forced-perspective jumps, and fake camera zooms.
  4. **Blend modes & overlays (`Screen`, `Add`, `Multiply`):** Portals, holograms, lightning, fire, and HUD graphics.
  5. **Time manipulation (`Reverse Clip`, `Speed Ramp`, `Freeze Frame`):** Fly-in outfits, hyper-speed dashes, and out-of-body freeze cutouts.
  6. **AI hybrid composites (AI object insertion, AI character animation from a single image, morph cuts):** Surreal object insertions and scale-shift stunts.

### 1.1 Niche Tag Distribution Across the 212 Videos
| Niche Category | Tagged Videos | Primary Viral Mechanism |
|---|---|---|
| **Universal / ANY Niche** | `105` | Scroll-stopping visual interrupts adaptable to any spoken hook |
| **Business & B2B** | `89` | Clones, object appear, walk-by text reveals, desk/laptop screen pop-outs |
| **Fashion & Apparel** | `72` | Match-cut outfit swaps, fly-in clothes, shoe toss transitions, mirror wipes |
| **Social Media Marketing & Creators** | `63` | High-retention educational breakdowns paired with kinetic first-frame hooks |
| **Trend / Audio-Driven Formats** | `42` | Beat-synced stomp transitions, freeze flips, and viral match-cut openers |
| **Real Estate & Architecture** | `28` | Location teleport match cuts, sky replacements, key materializations, room reveals |
| **Food, Hospitality & CPG** | `25` | 3-product counter reveals, liquid-from-phone pours, ingredient morphs |
| **Fitness, Health & Sports** | `16` | Body-flip masking, clone spotters, speed-ramp workouts, reverse jumps |
| **Photography, Finance & Specialized** | `12` | Freeze-frame camera transitions, chart holograms, prop comparisons |

---

## 2. The 12 Master VFX Archetype Families & B2B/SaaS Adaptation Guide

The `A1`..`A12` code is the stable identifier. Video presets cite it in `archetype_family` (for example `A1` clone, `A2` snap-appearance, `A3` occluded text, `A8` screen pop-out). Reach tier is coarse on purpose: **high** means the family's median reel sits above roughly 2 million views, **mid** means it sits below that.

| Code | Archetype Family | Rows | Reach Tier | B2B / Tech / SaaS Adaptation Blueprint |
|---|---|---|---|---|
| **A1** | **Cloning & Multi-Self Dialogue** | `7` | mid | Clone A plays the skeptical buyer/engineer stating an objection; Clone B plays the founder demonstrating the fix. |
| **A2** | **Object Appear, Product Reveal & Clean-Plate Materialization** | `21` | mid | Snap fingers to materialize a physical symbol of the metric/bottleneck (laptop, architecture diagram, contract). |
| **A3** | **Kinetic & Occluded 3D Text Reveals** | `8` | mid | Walk past the camera wiping in a bold 5-word thesis statement placed between your torso (`Auto Cutout`) and the office background. |
| **A4** | **Forced Perspective & Miniature/Giant Scale Play** | `9` | high | Step over or lift a 'giant' foreground prop (phone showing an alert/bill) to dramatize an oversized hidden cost. |
| **A5** | **AI Hybrid Morphs & Generative Composites** | `11` | high | Use AI object insertion in the first 1.5s as a surreal visual metaphor, then cut immediately to real product proof. |
| **A6** | **Levitation, Flying Objects & Telekinesis** | `5` | mid | Summon your playbook/laptop into your outstretched hand (`Reverse/Keyframe Spin`) on Frame 1 to hook attention before a teardown. |
| **A7** | **Environment, Sky, Mirror & Portal Wipes** | `11` | high | Step through a pole wipe or spark portal from a cluttered 'before' desk into a clean 'after' production setup. |
| **A8** | **Freeze-Frame Cutouts, Screen Pop-Outs & HUD Holograms** | `14` | mid | Tap your wall/monitor to project a translucent `Screen`-blended live dashboard or reach into a laptop screen to pull out a report. |
| **A9** | **Outfit, Wardrobe & Prop Match-Cut Swaps** | `28` | mid | Swap between 'Legacy Workflow' persona (stressed/manual) and 'Automated Workflow' persona on a clap or stomp. |
| **A10** | **Speed Ramps, Time Warp & HyperSpeed Dash** | `10` | high | Stand still speaking calmly while a hyper-timelapse (`60x`) runs behind you to visualize 'How it feels shipping in 10 minutes while competitors take 2 weeks.' |
| **A11** | **Whip/Spin/Impact Action Match-Cut Transitions** | `83` | mid | Use a camera whip-pan, hand-slap over lens, or downward stomp to cut cleanly between 3 rapid-fire architecture steps. |
| **A12** | **Reverse Physics & Time-Rewind Stunts** | `5` | mid | Crumple/throw away a broken playbook in reverse so it flies back into your hand while opening with 'Wait—before you delete your outbound sequence...' |

Rows sum to `212`.

---

## 3. Per-Family Catalog Summary (Row-Level Data Withheld)

The original 212-row table is not reproduced. Each family below is summarized in plain words: what the effect is, the hook mechanic, which recipe to use, and which editing tags the source rows recorded. Most source rows carried only the generic composite tag, so the tag counts are a floor, not a census.

| Code | What the effect looks like | Hook mechanic | Recipe mapping (`vfx-vault-recipes-and-mechanics.md`) | Tags recorded in source rows |
|---|---|---|---|---|
| **A1** | Outfit-changing clones, giant-and-small clones, a thrown clone handing off to the next | Two or more selves in one locked-off frame, one of them reacting to the other | Recipe 2 (2-clone split mask), Recipe 3 (multi-layer clone stack) | Masking, match cut |
| **A2** | One or three items appear on a counter, liquid pours out of an object, a spray or clap reveals a prop, items drop in and appear | An empty frame becomes a full one on the first beat | Recipe 1 (clean-plate patch), Recipe 4 (liquid from object), Recipe 22 (3-product / spray reveal / object switch) | Masking (2), match cut (3) |
| **A3** | Text sitting behind the subject, text shaped like paper, noodles or a donut, a comment-sticker grab | The subject wipes the thesis into view as they move | Recipe 8 (walk-by reveal, 3-layer cutout sandwich) | None recorded |
| **A4** | Giant or tiny person, jumping into a cup or pool, stepping on a phone, a ledge illusion | A foreground prop and a far subject are scaled against each other | Recipe 15 (3-shot forced perspective with scale keyframes) | AI, forced perspective, masking, match cut, reverse clip |
| **A5** | AI-generated special effects, morph cuts, click-to-repaint, AI character animation, an AI-inserted object | A visibly impossible change in the first 1.5 seconds | No step-by-step recipe in the vault; generate the insertion clip, then cut to real product proof (video-render lane) | None recorded |
| **A6** | Floating objects or outfits, a drop from the sky, a float-and-zoom | An object leaves the ground and the subject controls it | Recipe 16 (levitating object), Recipe 17 (flying book catch), Recipe 18 (freeze-frame launch) | None recorded |
| **A7** | Elevator, umbrella and wall-lean wipes, mirror effects, location teleports, sky transitions | A physical object covers the lens and the scene behind it changes | Recipe 6 (pole wipe), Recipe 12 (mirror / flashlight wipe), Recipe 19 (spark portal), Recipe 21 (floor replacement and storm composite) | Keyframes, masking (2), match cut |
| **A8** | Freeze-frame pop-outs, wall hologram, sci-fi scan, shatter, 3D picture pop-out, fire burst, still-shot motion | The world pauses or lights up and a graphic leaves the screen | Recipe 20 (wall hologram / HUD), Recipe 19 (`Screen` blend portal), Recipe 22 (screen pop-out) | Keyframes, masking |
| **A9** | Outfit fly-in, jump-freeze swap, shoe toss and zoom swaps, bag-swing swap, click-to-wear | A body movement is the cut point and the outfit changes across it | Recipe 9 (stomp match cut), Recipe 10 (snap clothing appear), Recipe 12 (outfit fly-in swaps) | Keyframes (4), match cut (2), masking, effects, green screen |
| **A10** | Time warp, hyperspeed dash, speed ramp, bullet time, slow-motion zoom, flashlight reveal | The subject stays calm while time around them accelerates or freezes | Recipe 13 (time warp speed ramp), Recipe 14 (hyperspeed dash) | Masking (2), effects, keyframes, speed ramp |
| **A11** | Zoom, spin, stomp, hand-slap, catch, toss, color-click and drink transitions; about a fifth of rows are generic "transition effect" labels and five rows had no usable data | A strong motion on the last frame matches the first frame of the next shot | Recipe 5 (impact match cut), Recipe 9 (stomp), Recipes 6 and 7 (wipes) | Masking (6), match cut (5), effects (2), keyframes (2), AI |
| **A12** | Reverse jump, reverse water shot, reverse object toss | A completed action plays backward and lands back in the hand | No dedicated recipe; apply the `Reverse Clip` primitive from section 1 | Reverse clip |

### 3.1 How to Use This Taxonomy

1. Pick the family whose mechanic matches the thesis (the Blueprint column in section 2).
2. Read its recipe row above, then follow the recipe in `vfx-vault-recipes-and-mechanics.md`.
3. Pair the effect with a hook from `viral-hook-bank.md` and check it against the pre-post gates in `viral-video-bootcamp-playbook.md`.
4. Do not copy a source reel's wording. The catalog that held those captions is private and intentionally not part of this file.
