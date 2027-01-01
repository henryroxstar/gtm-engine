# Short-Form VFX — Technical Mechanics & 30+ Step-by-Step Effect Recipes

Distilled from a paid short-form VFX course (modules on foundations, basic to advanced effects, green screen, keyframes and problem solving). No course, creator, handle or asset names are used here; asset references below are generic descriptions.

---

## 1. The Triangle of Visual Effects (Foundational Mechanics)

Nearly 95% of viral short-form visual effects are built by combining three primitives—**Layers**, **Masking**, and **Keyframes**—on top of a locked-off camera plate.

```mermaid
flowchart TD
    T["THE TRIANGLE OF VISUAL EFFECTS"] --> L["1. LAYERS ('The Video Cake')<br/>Stacking simultaneous time slices"]
    T --> M["2. MASKING<br/>Hiding/revealing regions of a layer"]
    T --> K["3. KEYFRAMES<br/>Animating properties between Frame A and Frame B"]
```

### 1.1 Layers ("The Video Cake")
- **Mental Model:** Think of your timeline stack as a multi-layer cake viewed from above. Whatever sits on the **top visual priority layer** covers the layers beneath it unless masked, cut out, or blended.
- **Platform Coordinate Inversion (Critical Gotcha):**
  - **Desktop NLEs (CapCut Desktop, Premiere Pro, After Effects, DaVinci):** Read **Top-to-Bottom**. Track `V3` (top) renders *in front of* Track `V2` (middle), which renders *in front of* Track `V1` (bottom main track).
  - **Mobile Editors (CapCut Mobile):** Read **Bottom-to-Top** Visually. The Main Track sits at the top of the timeline UI, while `Overlay 1` (below it) renders *in front of* the Main Track, and `Overlay 2` (further down) renders *in front of* `Overlay 1`.
- **The 3-Layer Sandwich Pattern (Subject Occlusion):**
  Whenever an object, text block, or portal needs to pass *behind* a person's body while sitting *in front of* the background room:
  1. **Bottom Layer (`L1`):** Original full-frame video (Background + Subject).
  2. **Middle Layer (`L2`):** The VFX element (3D text, spark portal, storm clouds, flying prop).
  3. **Top Layer (`L3`):** Exact duplicate of `L1` aligned frame-for-frame, with `Remove Background -> Auto Cutout` (or `Custom Smart Brush`) enabled so only the foreground subject renders on top of `L2`.

### 1.2 Masking (`Split`, `Rectangle`, `Circle`, `Mirror`, `Invert`, `Feather`)
- **What a Mask Does:** Cuts an invisible window into a layer so the layer(s) underneath show through.
- **Core Mask Primitives:**
  1. **`Split` / `Horizontal` Line Mask:** Divides the frame in two along a rotatable 180° line. Used for **Clones**, **Magic Pole / Stick Wipes**, and **Clean-Plate Patching**.
  2. **`Rectangle` / `Circle` Mask:** Isolates a bounded box or ellipse around a specific prop (floating book, appearing coffee mug, ping-pong ball swap, hand freeze-frame patch).
  3. **`Invert` (`Reverse`) Toggle:** Flips which side of the mask stays visible vs. transparent.
  4. **`Feather` (Softness):** Blurs the hard edge of the mask (`5–25px`).
     - *Rule:* Always add subtle feathering (`5–15`) on stationary room patches or clone splits so minor lighting variations blend invisibly into the background.
     - *Exception:* When masking a hard physical edge (like a doorway frame or a straight pole wipe at high speed), keep feathering tight (`2–6`) so a ghost halo doesn't bleed across the object.

### 1.3 Keyframes (`Position`, `Scale`, `Rotation`, `Opacity`, `Mask Path`)
- **What a Keyframe Does:** Locks a parameter's exact coordinate at a specific timestamp (`t_0`). When you move the playhead to `t_1` and change the value, the engine interpolates every intermediate frame automatically.
- **The Middle-Out / 5-Keyframe Rule (Wipe & Reveal Mastery):**
  When animating a mask to follow a moving body part, pole, or walk-by reveal, **do not** start at Frame 1 and scrub forward one frame at a time (which causes jittery drift). Instead:
  1. Place **Keyframe #1** right in the **exact middle (50%)** of the wipe where the object crosses center frame.
  2. Jump back to the **start (0%)** where the object enters frame and set **Keyframe #2**.
  3. Jump to the **end (100%)** where the object exits frame and set **Keyframe #3**.
  4. Scrub to **25%** and **75%** and nudge the mask only if the subject's speed wasn't linear (**Keyframes #4 & #5**).
  - *Why it works:* Fewer keyframes = smoother interpolation. Five well-placed keyframes beat 30 frame-by-frame keyframes.
- **The 10% Fake Camera Zoom (`100% → 110%` Scale Rule):**
  - Because VFX requires shooting on a dead-locked tripod, raw composites can feel overly static.
  - **Fix:** After completing your composite (or after turning your layers into a `Compound Clip`), set a `Scale = 100%` keyframe at the start of the beat and a `Scale = 108%–112%` keyframe at the impact/reveal frame (with `Ease Out` / `Out Cubic` curve). This simulates a natural handheld camera push-in while preserving 100% pixel alignment across all internal layers.

---

## 2. Production & Filming Invariants (Before You Roll Camera)

90% of "editing problems" are actually filming mistakes. Enforce these 6 invariants on every VFX shoot:

1. **Tripod Lock-Off:** Zero camera shake between takes. Even a 2mm bump when tapping the record button ruins a clean-plate mask. (Use a Bluetooth remote, voice trigger, or trim the first/last 1 second of finger-tap shake).
2. **AE/AF Lock (Auto-Exposure / Auto-Focus Lock):**
   - Stand in your subject position, **long-press the screen for 2–3 seconds** until `AE/AF LOCK` appears in yellow, and never let the camera hunt for focus or auto-brighten when you step out of frame.
   - If exposure shifts between Take 1 and the Clean Plate, the mask seam will show as a visible brightness line.
3. **Immediate Back-to-Back Clean Plates (Natural Light Rule):**
   - Always record **5 seconds of empty room ("Clean Plate")** at the start or end of your take before moving the tripod.
   - Outdoors or near windows, clouds and sun angles shift every 30 seconds—capture the clean plate *within the same continuous recording* right after your action.
4. **Kill Fluorescent & Mixed Lighting:**
   - Fluorescent tubes flicker at AC mains frequency and cast green/yellow shifts across takes. Turn off overhead fluorescents and use a single consistent LED key light or diffused window light.
5. **Physical Sightline & Floor Markers:**
   - When talking to a clone or catching/kicking an invisible object, place a small piece of tape, a coin, or a shoe just *outside* the mask boundary on the floor, and tape a bright ball/target at eye level so all takes share the exact same eyeline and foot position.
6. **The 50% Opacity Alignment Trick (Editing Sync):**
   - When aligning two takes in the timeline (e.g., jumping into a costume swap, or matching hand position before an object swap), temporarily set the top layer's **Opacity to `50%`** so you can see both takes ghosted on top of each other. Slide the top clip frame-by-frame until the body silhouette / hand coordinates overlap perfectly, then restore **Opacity to `100%`**.

---

## 3. Chroma Key (Green Screen) Engineering

Distilled from the course's dedicated green-screen module:

1. **Wrinkle-Free Tension:** Pull fabric drum-tight or use a pop-up collapsible chroma screen; folds create dark shadow bands that force you to crank `Strength/Intensity` too high (eating into your subject's edges).
2. **The 6-Foot Spill Separation Rule:** Position the subject **at least 5–6 feet in front of the green screen**. Standing too close bounces green photons onto neck, hair, and shoulders ("green spill").
3. **Dual Independent Lighting Zones:**
   - **Zone A (Screen Lights):** Two identical diffused lights placed at **45° angles** on the left and right, aimed purely at the green screen so the green surface reads at uniform luminance from corner to corner.
   - **Zone B (Subject 3-Point Lights):** Separate key light, fill light, and a **backlight / hair rim light** (placed behind the subject aimed at their shoulders/hair to neutralize any residual green edge spill).
4. **High Shutter Speed for Motion Shots:** If the subject is jumping, waving, or spinning in front of a green screen, raise camera shutter speed (`1/120s` to `1/250s`) to eliminate motion blur on fingers/limbs—semi-transparent green motion blur creates jagged green halos.
5. **Post-Keying Cleanup Stack:**
   - Sample the green color picker *close to the subject's silhouette* (not the far corner).
   - Raise `Strength / Intensity` just until the backdrop turns solid black (`15–35`), then add a small amount of `Shadow / Edge Feather` (`5–10`) and `Spill Suppression`.

---

## 4. Complete Catalog of 30+ Step-by-Step VFX Recipes

Every recipe below is structured for direct use by human creators, `video-storyboard`, `video-render`, and `video-finish`.

---

### Category A: Clean-Plate & Masking Foundations

#### Recipe 1: Object Appear (Clean-Plate Patch)
- **Visual Concept:** Creator snaps fingers or reaches into empty air, and a physical prop (keys, book, product bottle, laptop) materializes instantly in their hand.
- **Filming Protocol:**
  1. Lock tripod and `AE/AF Lock`.
  2. Hold hand out empty, snap fingers with the other hand, freeze your receiving hand for 1 second.
  3. Have an assistant place the prop into your frozen hand (or pick it up off a nearby table while keeping your shoulder/body in the exact same posture), bring your hand back to the exact coordinates, and continue speaking.
  4. Step out of frame for 3 seconds to capture an **Empty Clean Plate** (or use a clean side of the frame if using a split mask).
- **Layer Stack & Choreography:**
  - `L1 (Bottom)`: Take A (empty hand snap) trimmed right at the snap apex, followed by Take B (holding object).
  - *Alternative Seamless Patch (if arm/body moved slightly):* Stack Take B (object in hand) on `L2` above the Clean Plate (`L1`), apply a `Circle/Rectangle Mask` tightly around the object + hand with `Feather = 8`, and animate scale/opacity or pop it on the exact snap frame.
- **SFX Sync:** Layer a crisp `Finger Snap` + `Pop / Whoosh` on the exact frame the object appears, plus a `100% → 108%` scale bump.
- **B2B / SaaS Adaptation:** Snap to materialize a printed architecture diagram, a phone displaying live metrics, or a physical metaphor of the customer's bottleneck.

#### Recipe 2: 1st Clone (2-Clone Split Mask)
- **Visual Concept:** Two identical versions of the creator appear in the same room simultaneously, trading lines in a conversation.
- **Filming Protocol:**
  1. Lock tripod and `AE/AF Lock`.
  2. Imagine an invisible vertical centerline down the middle of the room—**never cross it with hands or shadows**.
  3. Place an eye-level target where Clone B's head will be.
  4. Stand on the **Left side**, deliver Clone A's lines, and pause while Clone B would speak (nodding/reacting naturally).
  5. Walk over to the **Right side** (in the same continuous recording), look at where Clone A's head was, and deliver Clone B's lines.
- **Layer Stack & Choreography:**
  - `L1 (Bottom)`: Left-side performance clip.
  - `L2 (Top)`: Right-side performance clip stacked directly above `L1`, synced to the dialogue timing.
  - Apply a `Split Mask` to `L2`, rotate `90°` vertical, position the line down the neutral gap between the two bodies, and set `Feather = 10–15`.

#### Recipe 3: 3 Clones (Multi-Layer Clone Stack)
- **Visual Concept:** Three versions of the creator occupy Left, Center, and Right positions simultaneously.
- **Filming Protocol:**
  - Place 3 floor markers (`Left`, `Center`, `Right`) spaced so shoulders never overlap. Record all 3 positions on a locked tripod + `AE/AF Lock`.
- **Layer Stack & Choreography:**
  - `L1 (Bottom)`: Left Clone (full unmasked base plate).
  - `L2 (Middle)`: Center Clone (`Split Mask` rotated `90°` exposing Center + Right).
  - `L3 (Top)`: Right Clone (`Split Mask` rotated `90°` exposing only the Right third of the frame, feathered `10px`).

#### Recipe 4: Liquid from Object (Pouring Coffee Out of a Smartphone)
- **Visual Concept:** Creator tilts their smartphone over an empty mug showing a picture/video of coffee on screen, and real liquid coffee pours out of the phone into the mug.
- **Filming Protocol:**
  1. Lock tripod and `AE/AF Lock` with mug on table.
  2. **Shot 1 (Phone Tilt):** Hold phone above the mug and mime tilting/pouring for 4 seconds.
  3. **Shot 2 (Real Pour):** Keep your hand/mug in the same zone and pour real coffee from a pitcher/pot into the mug down the exact same vertical stream path.
- **Layer Stack & Choreography:**
  - `L1 (Bottom)`: Shot 2 (Real coffee pouring into the mug).
  - `L2 (Middle)`: Shot 1 (Phone tilting above the mug). Apply a `Split Mask` positioned right along the **bottom edge of the phone**, angled so the top half shows the creator + phone (`L2`) and the bottom half shows the real coffee stream entering the mug (`L1`).
  - `L3 (Top — The Hand Patch):` If the pitcher hand in `L1` peeks below the split line, duplicate `L2`, `Freeze Frame` a clean section of the empty table/hand, mask it with a small `Circle Mask`, and place it over the offending pitcher edge.
- **SFX Sync:** Real coffee pouring foley + subtle magic chime on pour start.

#### Recipe 5: Ping Pong Ball to Egg (Impact Match-Cut + Clean-Plate Mask)
- **Visual Concept:** Creator drops or bounces a ping pong ball onto a counter, and at the exact moment of impact it shatters into a raw cracked egg.
- **Filming Protocol:**
  1. Lock tripod and `AE/AF Lock`.
  2. **Shot 1:** Drop a ping pong ball onto a target spot on the table.
  3. **Shot 2:** Drop a real raw egg onto the exact same target spot from the same height.
  4. **Shot 3:** Capture 3 seconds of empty clean table plate.
- **Layer Stack & Choreography:**
  - `L1`: Shot 1 (ping pong drop) up to 1 frame before table contact → cut to Shot 2 (egg impact) on the contact frame.
  - Because the falling egg moves at a slightly different speed or your hand position differs during the drop, stack the Clean Table Plate (`L2`) masked over the upper half during the transition frame so the ball cleanly turns into the egg at the point of impact.

---

### Category B: Kinetic Wipes, Walk-Bys & Match-Cut Transitions

#### Recipe 6: Magic Pole Wipe Transition
- **Visual Concept:** Creator swings a pole, broomstick, golf club, or tripod leg across the frame, wiping themselves into a new outfit or disappearing into thin air.
- **Filming Protocol:**
  1. Lock tripod and `AE/AF Lock`.
  2. **Shot 1:** Swing the pole horizontally or vertically all the way across your body/frame.
  3. **Shot 2:** Step out of frame (for a vanish) OR change outfit and swing the pole along the exact same trajectory and speed.
- **Layer Stack & Choreography:**
  - `L1 (Bottom)`: Shot 2 (Clean plate or Outfit B).
  - `L2 (Top)`: Shot 1 (Outfit A). Apply a `Split Mask` aligned parallel to the pole shaft.
  - Using the **Middle-Out 5-Keyframe Rule**, keyframe the `Split Mask` position + rotation so the mask line stays locked inside the center of the moving pole from entry to exit (`Feather = 5`).

#### Recipe 7: Stick / Pool-Noodle Vertical Wipe Transition
- **Visual Concept:** Creator drops or raises a horizontal stick/pool noodle from head to toe, transforming their clothes as the bar passes down their body.
- **Layer Stack & Choreography:**
  - Identical to *Magic Pole Wipe*, except the `Split Mask` is horizontal (`0°`) and follows the vertical downward path of the stick across 5 keyframes, paired with a pitched `Whoosh` SFX.

#### Recipe 8: Object / Text Walk-By Reveal (3-Layer Cutout Sandwich)
- **Visual Concept:** As the creator (or a passing car/person) walks across the frame, floating 3D-style headline text is wiped onto the screen *behind* their body and in front of the background wall.
- **Layer Stack & Choreography:**
  1. **Bake the Text Plate First:** Place your styled headline text over the base clip, export it (or create a `Compound Clip`), and bring it back in as a video layer so you can apply a `Split Mask` directly to the text layer.
  2. **Assemble the 3-Layer Sandwich:**
     - `L1 (Bottom)`: Original background video clip.
     - `L2 (Middle)`: Compound Text Layer. Apply a vertical `Split Mask` keyframed (`5-Keyframe Rule`) to follow the spine of the walking subject so the text reveals as they walk past.
     - `L3 (Top)`: Duplicate of `L1` with `Remove Background -> Auto Cutout` enabled so the subject's arms and torso walk cleanly *in front of* the revealed text.

#### Recipe 9: The Stomp Trend (Downward Foot Impact Match-Cut)
- **Visual Concept:** Creator raises their foot toward the lens and stomps down; on impact, the scene snaps to a new location or outfit as their foot lifts back up.
- **Filming Protocol:**
  - **Clip A (Outro):** Raise foot and stomp straight down until the sole covers or hits the floor at maximum velocity.
  - **Clip B (Intro in Location 2):** Start with foot slamming down in the exact same screen quadrant and stepping back into frame.
- **Editing Rule:** Cut on the **peak motion-blur frame** (never hold a static paused foot between clips). Add a `Bass Impact / Thud` SFX + `Camera Shake` effect lasting 4 frames across the cut.

#### Recipe 10: Snap Clothing Appear & Jump Cuts
- **Visual Concept:** Creator holds a folded shirt/hoodie in front of their chest, snaps or tosses it at their torso, and is instantly wearing it.
- **Filming Protocol:**
  1. Hold folded hoodie at chest height, thrust it toward your chest with a sharp forward lean.
  2. Put the hoodie on, stand on the exact same floor marks, lean forward into the same peak posture, and recoil backward naturally as if the impact pushed you back.
- **Editing Rule:** Use the **50% Opacity Alignment Trick** to match torso positions at the peak forward lean, cut on the fastest motion frame, and fire a `Cloth Whoosh + Snap` SFX.

#### Recipe 11: Ghost Effect (Out-of-Body Soul Separation)
- **Visual Concept:** Creator freezes or slumps over while a translucent "ghost" version of themselves steps out of their own body and walks away.
- **Layer Stack & Choreography:**
  - `L1 (Bottom)`: Creator walks in, stops on mark, and freezes still (or `Freeze Frame` the clip at the stop point).
  - `L2 (Top)`: From the exact stop point, the creator steps forward out of the frozen pose. Set `L2` **Opacity to `45%–60%`** (or `Blend Mode = Screen / Lighten`) so the walking duplicate looks spectral while the solid body remains behind on `L1`.

#### Recipe 12: Mirror Wipe / Flashlight Reveal / Outfit Fly-In Swaps
- **Mirror Wipe:** Wipe a hand towel across a bathroom mirror; mask the reflection area with a `Rectangle/Split Mask` tracking the cloth to reveal a totally different person or outfit inside the mirror before the real subject changes.
- **Flashlight Transition:** In a dark room, sweep a bright flashlight beam across your torso; keyframe a feathered `Circle/Split Mask` inside the light cone to reveal Outfit B as the beam passes.
- **Outfit Fly-In (Reverse Toss):** Film yourself wearing Outfit B, take each piece off and throw it off-screen. **Reverse the clip** so clothes fly in from off-camera and snap onto your body via match cuts.

---

### Category C: Speed Ramps, Time Manipulation & Forced Perspective

#### Recipe 13: Time Warp Speed Ramp (Frozen Subject + 50x–80x Timelapse Sky)
- **Visual Concept:** The creator moves in smooth real-time (or slow motion) in the foreground while clouds and shadows race across the sky behind them at hyper-timelapse speed (`50x–80x`).
- **Filming Protocol:**
  1. Frame a low-angle shot on a tripod showing at least **50% sky with visible moving clouds** and your subject in the foreground.
  2. Lock `AE/AF Lock`. Perform your foreground action for 10 seconds, then step out of frame and **let the tripod record the sky continuously for 10 to 15 minutes**.
- **Layer Stack & Choreography:**
  - `L1 (Bottom)`: The 15-minute sky recording sped up **`50x` to `80x`** so the clouds race dramatically across the frame in 6 seconds.
  - `L2 (Top)`: The 10-second foreground subject clip. Apply `Remove Background -> Custom Removal (Smart Brush)` to isolate the subject + foreground ground plane so the hyper-speed sky on `L1` plays seamlessly behind them.

#### Recipe 14: HyperSpeed / Superhero Dash
- **Visual Concept:** Creator is standing still, then blurs and rockets off-screen at superhuman speed with wind/lightning shockwaves.
- **Filming Protocol:**
  - On a locked tripod, deliver your line, then sprint out of frame along the sidewalk/hallway. Record 3 seconds of empty clean background plate.
- **Layer Stack & Choreography:**
  - Split the clip at the exact frame the sprint begins.
  - Speed up the sprint segment to **`15x–25x`**.
  - Apply **Motion Blur** to the sped-up sprint clip: `Blur = 100`, `Blend = 20`, `Direction = Both`, `Speed = Twice`.
  - Add a 4-frame `Camera Shake` + `Sonic Boom / Lightning Whoosh` SFX + optional dust/lightning overlay (`Screen` blend mode) on the takeoff frame.

#### Recipe 15: Jump in Coffee Cup (3-Shot Forced Perspective + Scale Keyframing)
- **Visual Concept:** A giant coffee mug sits in the foreground while a miniature version of the creator in the background leaps up and dives straight into the mug with a splash.
- **Filming Protocol (3 Shots on Locked Tripod):**
  1. **Shot 1 (Foreground Mug Plate):** Place the coffee mug close to the camera lens (forced perspective) so it looks huge against the empty background lawn/room.
  2. **Shot 2 (Background Jump):** Remove the mug (so you have room to work cleanly), walk 20 feet back into the background, and jump high into the air tucking your knees at the apex.
  3. **Shot 3 (Real Splash):** Drop a small heavy object into the foreground mug to capture a real liquid splash.
- **Layer Stack & Choreography:**
  - `L1 (Bottom)`: Shot 1 (Clean foreground mug plate) transitioning into Shot 3 (real splash) at the impact frame.
  - `L2 (Top)`: Shot 2 (Jumping creator). Use `Auto Cutout` (or a tight mask), speed up the jump (`1.5x`) for snappy cartoon physics, and **keyframe `Position` and `Scale`** so the miniature creator arcs upward and shrinks into the mouth of the mug.
  - Apply a horizontal `Split Mask` right along the **front lip of the mug** so as the creator drops downward, their body disappears *inside* the cup behind the front rim.

---

### Category D: Advanced Levitation, Portals & Multi-Layer Composites

#### Recipe 16: Floating Book / Levitating Object (Clean-Plate Wire/Support Erase)
- **Visual Concept:** A book, product box, or laptop floats effortlessly in mid-air while the creator waves their hands around (above and below) it.
- **Filming Protocol:**
  1. Lock tripod and `AE/AF Lock`.
  2. Rest the object on a stool, stand, or helper's arm coming in from the side.
  3. Wave your hands above and around the object without crossing in front of the support stand.
  4. Remove the object and stand, and record 5 seconds of **Empty Clean Plate**.
- **Layer Stack & Choreography:**
  - `L1 (Bottom)`: Empty Clean Plate.
  - `L2 (Top)`: Action take with the supported object. Apply a `Rectangle/Split Mask` (or custom mask) that hides the support stand below the object so the Clean Plate (`L1`) replaces the stand.
  - *Pro Polish:* Separate the object onto its own masked layer (`L3`) and add a slow 3-keyframe vertical bobbing animation (`Y-position ±8px` with `Ease In/Out`) so the object gently hovers in mid-air.

#### Recipe 17: Flying Spinning Book Catch (Green Screen Prop + Keyframe Spin)
- **Visual Concept:** Creator extends an empty hand and summons a book/product from across the room like a hammer strike; it spins rapidly through the air and slams into their palm.
- **Filming Protocol:**
  1. **Shot 1 (Base Action):** Stand on mark, hold out empty hand, then mime catching a heavy object with a slight arm recoil—and swap in the real object on the catch recoil frame.
  2. **Shot 2 (Green Screen Prop Plate):** Hold the object in front of a green screen (or blue sky) so you have a clean isolated prop image.
- **Layer Stack & Choreography:**
  - `L1 (Bottom)`: Shot 1 (Summon + Catch).
  - `L2 (Top)`: Green-screened prop (`Chroma Key` enabled). Over a rapid **8-to-12 frame window** leading up to the catch frame, keyframe `Position` (off-screen → palm), `Scale` (`20% → 100%`), and `Rotation` (`0° → 720°`), with **Motion Blur (`80–100`)** enabled so the flying spin looks photorealistic.

#### Recipe 18: Kick Away & Fly Like a Superhero (Freeze-Frame Cutout Launch)
- **Visual Concept:** Creator kicks an object (or jumps upward) and rockets into the sky at 100 mph.
- **Layer Stack & Choreography:**
  - `L1 (Bottom)`: Clean background plate.
  - `L2 (Top)`: Action clip right up to the peak of the jump/kick. On the peak frame, create a **Freeze Frame**, apply `Auto Cutout` to isolate the subject/object, and over **6–8 frames** keyframe `Position` straight off the top of the frame with maximum vertical **Motion Blur (`100`)** + a `Rocket Whoosh` SFX.

#### Recipe 19: Spark Portal (`Screen` Blend Mode + 3-Layer Cutout Sandwich)
- **Visual Concept:** Creator spins their hands, opening a spinning ring of fiery orange sparks in mid-air, steps *through* the portal, and the portal snaps shut behind them into an empty room.
- **Filming Protocol:**
  1. Lock tripod and `AE/AF Lock`.
  2. Mime drawing a circle in the air, then step sideways across the portal plane and walk out of frame.
  3. Capture 5 seconds of **Empty Clean Plate**.
- **Layer Stack & Choreography:**
  - `L1 (Bottom)`: Empty Clean Plate.
  - `L2 (Middle-Back)`: Action take of the creator stepping across the room. Apply a vertical `Split Mask` positioned dead-center through the portal ring so once the creator crosses the line, their body disappears into the Clean Plate (`L1`).
  - `L3 (Portal Overlay)`: Import a black-background spark-portal element clip, set **`Blend Mode = Screen` (or `Brighten / Add`)** so the black background turns 100% transparent, and place it over the split seam.
  - `L4 (Top — Foreground Occlusion)`: Duplicate `L2` with `Auto Cutout` for the half of the body *in front of* the portal rim so the creator visibly steps *into* the ring rather than behind a flat sticker.

#### Recipe 20: Wall Hologram / Sci-Fi HUD Projection
- **Visual Concept:** Creator taps their wall or desk, and a glowing translucent video screen or UI dashboard projects into the room in 3D perspective.
- **Layer Stack & Choreography:**
  - `L1 (Bottom)`: Creator tapping wall and gesturing at the empty space.
  - `L2 (Middle)`: Screen recording or UI video clip. Set **`Blend Mode = Screen`** (or `Opacity = 75%`), apply corner-pin / 3D rotation to match the wall perspective, and keyframe `Scale (0% → 100%)` + `Glow` on the finger-tap frame.
  - `L3 (Top)`: Duplicate of `L1` with `Auto Cutout` so the creator's hand passes *in front of* the hologram when pointing at metrics.

#### Recipe 21: House Pond / Floor Replacement & Storm Clouds Composite (5-Layer Stack)
- **Visual Concept:** Turning a living-room floor into a koi pond, or summoning dark storm clouds, lightning, rain, and blowing leaves indoors behind the creator.
- **5-Layer Storm Stack:**
  - `L1 (Bottom)`: the storm footage (base plate).
  - `L2`: a background-clouds element clip positioned in the upper sky/ceiling zone (`Split Mask` feathered `35px` + `Darken/Multiply` or `Overlay` blend).
  - `L3`: a foreground-lightning element clip (`Blend Mode = Screen`, timed to thunder SFX flash).
  - `L4`: `Auto Cutout` duplicate of the main subject so clouds and lightning stay *behind* the creator.
  - `L5 (Top Foreground)`: a foreground-rain element clip (`Blend Mode = Screen`) + a blowing-leaves element clip *in front of* the creator to sell depth.

#### Recipe 22: 3-Product Reveal / Spray Reveal / Screen Pop-Out / Sky Transition / Object Switch / Moving Object
- **3-Product Reveal:** Slide or wave hand across a counter; keyframe 3 sequential `Split/Rectangle Masks` over a 3-item clean plate so Product 1, Product 2, and Product 3 pop onto the table on consecutive beat hits.
- **Spray Reveal:** Spray a bottle toward the lens or onto a surface; keyframe a feathered `Circle Mask` expanding outward from the mist cone to reveal the transformed product/outfit underneath.
- **Screen Pop-Out:** Show an object on a phone/laptop screen, reach in with your fingers, and pull the physical object out of the screen using a `Split Mask` aligned to the bezel edge + scale match cut.
- **Sky Transition:** Jump up outdoors; mask the horizon line (`Custom Mask / Auto Cutout`) so the sky morphs into a surreal space/sunset sky render (a sky-only replacement clip) on the apex of the jump.
- **Object Switch & Moving Object:** Hold Object A on a table, swipe hand over it to swap into Object B (`Split Mask`), or keyframe a masked clean-plate cutout of a product sliding across the desk on its own toward the camera.

---

## 5. VFX Troubleshooting & Quick-Fix Matrix

| Symptom | Root Cause | Exact Fix |
|---|---|---|
| **VFX overlay or masked clone is invisible** | Layer order is inverted between Desktop (top-down) and Mobile (bottom-up). | Move the masked/cutout layer to the highest visual priority track (`Top` on Desktop, `Bottom` on Mobile). |
| **`Auto Cutout` leaves holes in torso or flickers on arms** | Low contrast between shirt color and background wall, or motion blur from low shutter speed. | Switch from `Auto Cutout` to **`Custom Removal -> Smart Brush`**, paint only the subject silhouette, or increase lighting separation. |
| **Visible brightness seam along a `Split Mask`** | Camera auto-exposure (`AE`) shifted when you walked from the Left side to the Right side. | Lock `AE/AF` before filming; in post, increase Mask `Feather` to `18–25` and nudge the `Brightness / Exposure` slider (`±2 to ±5`) on `L2` until the wall tone matches `L1`. |
| **`Remove Background` is locked behind a Pro paywall** | Using a free NLE tier on a simple shot. | Use a **keyframed `Circle` or `Rectangle` Mask** around the subject, or shoot against a $15 green cloth and use standard `Chroma Key`. |
