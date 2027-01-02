# DESIGN.md: The Reading Table

This file fixes the look of every page of Term Sheet Tarot. Read it before any change under `web/`.
The values are exact. To change one, change it here first. A new colour pair needs a measured
contrast ratio in §4.

The scene: we look down at a dark wooden table at night. A velvet runner holds the deck, the three
cards and a crystal ball. Candles burn at the corners. The term sheet lies beside the runner as a
clean paper page, and the risk table is a paper ledger below.

---

## 1. Principles

1. **Atmosphere around the facts, never over them.** Candles, smoke, dust, the ball and the velvet
   sit in the margins and behind the content. No decoration covers text, a quote, a number or a
   control.
2. **The document is paper.** The term sheet and the risk table are light paper with dark ink. No
   glow, blur, grain, smoke or rotation effect is drawn over their text. The one exception is that
   the term sheet page as a whole is turned by −1°.
3. **Facts and narration never look alike.** The reader's words are brass italic display type
   under the label "The reader says". Facts are upright body text under "What the document says",
   each with its citation (§7.4). Quotes are upright, in curly quotes. Italic belongs to the reader
   alone.
4. **The reader is a presence, not a character.** One shadow hand over the deck, candle flicker and
   narration that appears as if spoken. No face, no figure, no generated image of a person.
5. **Every state is written in words.** Reversed, upright, Conflict, Needs manual review and Not
   found are always written out. Colour, icons and rotation only add to the words.
6. **"Educational summary, not legal advice."** appears on every page, under the header.

---

## 2. Page layout

```
+- table (wood) ------------------------------------------------------------+
| candle  kicker / title               [Deal again] [Reduce motion]  candle |
|         Educational summary, not legal advice.                            |
| +- velvet runner -------------------------------------+  +- term sheet -+ |
| | deck   Economics   Control   Future   crystal ball  |  | paper, -1deg | |
| +-----------------------------------------------------+  |              | |
| +- reading panel -------------------------------------+  |              | |
| | heading / the reader says / what the document says  |  |              | |
| +-----------------------------------------------------+  +--------------+ |
| +- risk table: paper ledger, full width --------------------------------+ |
| +-----------------------------------------------------------------------+ |
+---------------------------------------------------------------------------+
```

| Part | Value |
|---|---|
| Page padding | `28px clamp(16px, 4vw, 56px) 64px` |
| Content column | `max-width: 1180px`, centred, vertical `gap: 28px` |
| Header | `display: flex; flex-wrap: wrap; gap: 16px 24px; align-items: flex-end; justify-content: space-between`, side padding `clamp(0px, 5vw, 64px)` so the text clears the candles |
| Disclaimer | directly under the header, `margin-top: -12px`, the same side padding |
| Main row | `display: flex; flex-wrap: wrap; gap: 28px; align-items: flex-start` |
| Spread column (runner + reading panel) | `flex: 999 1 620px; min-width: 0`, inner `gap: 20px` |
| Term sheet column | `flex: 1 1 320px; min-width: 0` |
| Risk table | full width, below the main row |

**Responsive behaviour.** There are no fixed breakpoints except one: at `max-width: 760px` the
candles are hidden. Everything else wraps by its flex basis. The term sheet moves under the spread
when the row cannot fit 620 + 28 + 320 px, and the card row wraps and stays centred. Check every page
at 390, 768, 1280 and 1440 px wide, and at 200% zoom. No container that holds text has a fixed
height.

**The risk table is always reachable.** It stays in the page flow, below the spread, and is never
hidden behind a toggle, a drawer or an animation.

---

## 3. Colour tokens

Use these names as CSS custom properties. Text may use only the pairs measured in §4.

| Token | Value | Role |
|---|---|---|
| `--table` | `#1a110b` | page background (wood) |
| `--table-grain-1` | `#1e140d` | wood grain stripe |
| `--table-grain-2` | `#23170f` | wood grain highlight |
| `--velvet-light` | `#5a1520` | runner centre, card back |
| `--velvet` | `#4d1119` | runner body |
| `--velvet-deep` | `#3a0b12` | runner edge, card back emblem disc |
| `--panel` | `#24170f` | reading panel |
| `--brass` | `#e0c27e` | title, headings, narration, position labels, controls, focus ring, selected card |
| `--brass-mid` | `#c9a45c` | card border, fringe |
| `--brass-dark` | `#b08a45` | card inner rule, candle holders |
| `--brass-deep` | `#8a6a2e` | suit detail on card faces, brass shading |
| `--text` | `#efe4cf` | body text on the table, the velvet and the panel |
| `--text-muted` | `#bba98a` | secondary text, section labels, score line |
| `--on-brass` | `#1a110b` | text on brass buttons and citation chips |
| `--paper` | `#f4ecdb` | term sheet and risk table |
| `--ink` | `#2b2018` | text on paper and card faces |
| `--ink-muted` | `#65513d` | secondary text on paper |
| `--rule` | `#d6c7a8` | risk table row rules |
| `--highlight` | `#f0d78a` | the active quote in the term sheet |
| `--focus-paper` | `#7a2e12` | focus ring and highlight outline on paper |
| `--card-face` | `#efe6d0` | card face |
| `--chip-ok` | `#e4e3c9` | `ok` status chip (text `--ink`) |
| `--conflict` | `#9a1c1c` | Conflict text and icon |
| `--conflict-bg` | `#f6e1dc` | Conflict chip and banner |
| `--review` | `#7d4a00` | Needs manual review text and icon |
| `--review-bg` | `#f5e6c8` | Needs manual review chip |
| `--missing-bg` | `#ebe0c8` | Not found chip (text `--ink-muted`) |

Light and decoration only. These never carry text:

| Token | Value | Use |
|---|---|---|
| `--candle-glow` | `rgba(255, 166, 77, .17)` | glow pools on the table |
| `--halo` | `rgba(255, 170, 80, .22)` | halo round a flame (`.2` and `.18` on the smaller ones) |
| `--flame` / `--flame-core` | `#f6c46a` / `#fff1c9` | flame |
| `--wax` / `--wax-drip` / `--wax-stub` | `#e9dcc0` / `#f7f0e0` / `#dccdae` | candles |
| `--ember` | `#ff8a3d` | incense ember |
| `--smoke` | `rgba(220, 205, 185, .2)` | smoke puffs, `filter: blur(8px)` |
| `--mote` | `#ffdca0` | dust specks, opacity `.45` at rest |
| `--crystal` | `#a9c4e4` | crystal ball, its aura `rgba(169, 196, 228, .3)` |
| `--shadow-hand` | `#0a0605` | the reader's hand, opacity `.62` |

---

## 4. Contrast (WCAG 2.2 AA)

Measured with the WCAG 2.2 relative-luminance formula. A translucent background is measured after
compositing it over `--table`. The worst case on the table is the brightest candle glow,
`--candle-glow` over `--table` = `#412a16`. Text needs 4.5:1, and large text and UI parts need 3:1.
All text meets 4.5:1, even large headings. The lowest text pair is 5.73:1.

| Foreground | Background | Ratio | Needed | Result |
|---|---|---|---|---|
| text `#efe4cf` | table `#1a110b` | 14.76:1 | 4.5:1 | pass |
| text `#efe4cf` | table-grain-2 `#23170f` | 13.88:1 | 4.5:1 | pass |
| text-muted `#bba98a` | table `#1a110b` | 8.11:1 | 4.5:1 | pass |
| text-muted `#bba98a` | table under glow `#412a16` | 5.84:1 | 4.5:1 | pass |
| brass `#e0c27e` | table `#1a110b` | 10.80:1 | 4.5:1 | pass |
| brass `#e0c27e` | table under glow `#412a16` | 7.77:1 | 4.5:1 | pass |
| text `#efe4cf` | velvet `#4d1119` | 11.82:1 | 4.5:1 | pass |
| text `#efe4cf` | velvet-light `#5a1520` | 10.67:1 | 4.5:1 | pass |
| brass `#e0c27e` | velvet `#4d1119` | 8.64:1 | 4.5:1 | pass |
| brass `#e0c27e` | velvet-light `#5a1520` | 7.80:1 | 4.5:1 | pass |
| text `#efe4cf` | panel `#24170f` | 13.84:1 | 4.5:1 | pass |
| text-muted `#bba98a` | panel `#24170f` | 7.60:1 | 4.5:1 | pass |
| brass, narration `#e0c27e` | panel `#24170f` | 10.12:1 | 4.5:1 | pass |
| on-brass `#1a110b` | brass `#e0c27e` | 10.80:1 | 4.5:1 | pass |
| ink `#2b2018` | paper `#f4ecdb` | 13.51:1 | 4.5:1 | pass |
| ink-muted `#65513d` | paper `#f4ecdb` | 6.39:1 | 4.5:1 | pass |
| ink `#2b2018` | highlight `#f0d78a` | 11.18:1 | 4.5:1 | pass |
| ink `#2b2018` | chip-ok `#e4e3c9` | 12.20:1 | 4.5:1 | pass |
| conflict `#9a1c1c` | paper `#f4ecdb` | 6.99:1 | 4.5:1 | pass |
| conflict `#9a1c1c` | conflict-bg `#f6e1dc` | 6.54:1 | 4.5:1 | pass |
| ink `#2b2018` | conflict-bg `#f6e1dc` | 12.64:1 | 4.5:1 | pass |
| review `#7d4a00` | review-bg `#f5e6c8` | 5.97:1 | 4.5:1 | pass |
| ink-muted `#65513d` | missing-bg `#ebe0c8` | 5.73:1 | 4.5:1 | pass |
| ink `#2b2018` | card-face `#efe6d0` | 12.78:1 | 4.5:1 | pass |
| brass-deep, suit detail `#8a6a2e` | card-face `#efe6d0` | 4.04:1 | 3.0:1 | pass |
| focus ring `#e0c27e` | table `#1a110b` | 10.80:1 | 3.0:1 | pass |
| focus ring `#e0c27e` | panel `#24170f` | 10.12:1 | 3.0:1 | pass |
| focus ring, selected card `#e0c27e` | velvet `#4d1119` | 8.64:1 | 3.0:1 | pass |
| focus-paper `#7a2e12` | paper `#f4ecdb` | 8.02:1 | 3.0:1 | pass |
| highlight outline `#7a2e12` | highlight `#f0d78a` | 6.64:1 | 3.0:1 | pass |
| header rule `#2b2018` | paper `#f4ecdb` | 13.51:1 | 3.0:1 | pass |

Text never sits on a candle halo, the crystal ball or a smoke puff.

---

## 5. Type

| Family | Weights | Use | Licence |
|---|---|---|---|
| Cormorant Garamond | 500 italic, 600, 700 | title, headings, narration, card numerals and suit names | SIL OFL 1.1, no Reserved Font Name |
| Crimson Pro | 400, 600 | body, facts, term sheet text, risk table, controls, labels | SIL OFL 1.1, no Reserved Font Name |

Self-host both with `next/font/google` (Latin subset, `display: swap`). The fallback is
`Georgia, serif`. Neither font has a Reserved Font Name, so subsetting is allowed.

| Role | Font | Size | Line height | Weight / style | Colour |
|---|---|---|---|---|---|
| Title (`h1`) | Cormorant Garamond | `clamp(38px, 5vw, 58px)` | 1.05 | 600 | brass |
| Kicker above the title | Crimson Pro | 15px, uppercase, `letter-spacing: .14em` | 1.5 | 400 | text-muted |
| Reading heading (`h2`) | Cormorant Garamond | 28px | 1.2 | 600 | brass |
| Risk table heading (`h2`) | Cormorant Garamond | 30px | 1.2 | 700 | ink |
| Term sheet title | Cormorant Garamond | 24px | 1.2 | 700 | ink |
| Narration | Cormorant Garamond | 23px | 1.4 | 500 italic | brass |
| Body and facts | Crimson Pro | 17px | 1.5 | 400 | text |
| Term sheet text | Crimson Pro | 16px | 1.55 | 400, section names 600 | ink |
| Risk table cells | Crimson Pro | 17px | 1.5 | 400, row headers 600 | ink |
| Secondary line in a cell (series, location) | Crimson Pro | 14px | 1.5 | 400 | ink-muted |
| Risk table column headers | Crimson Pro | 14px, uppercase, `letter-spacing: .08em` | 1.5 | 400 | ink-muted |
| Section labels ("The reader says") | Crimson Pro | 13px, uppercase, `letter-spacing: .14em` | 1.5 | 400 | text-muted |
| Card position label | Crimson Pro | 14px, uppercase, `letter-spacing: .14em` | 1.5 | 400 | brass |
| Card caption (name, orientation) | Crimson Pro | 15px | 1.5 | 400, orientation 600 | text, orientation brass |
| Card numeral | Cormorant Garamond | 24px | 1 | 700 | ink |
| Card suit name | Cormorant Garamond | 13px, uppercase, `letter-spacing: .1em` | 1.2 | 600 | ink |
| Chips and citations | Crimson Pro | 14–15px | 1.5 | 600 | see §7 |
| Disclaimer | Crimson Pro | 15px | 1.5 | 400 | text-muted |

Rules:
- Body text is at least 16px. 13px is used only for uppercase, tracked labels. Everything else is at
  least 14px.
- Numbers in the risk table use `font-variant-numeric: tabular-nums`.
- Narration and fact lines stay at most `75ch` wide.
- Roman numerals give card ranks: I–X.

---

## 6. Spacing, radii and shadows

**Spacing.** 4, 8, 10, 14, 16, 18, 20, 24, 28 px.

| Where | Value |
|---|---|
| Between page sections | 28px |
| Spread column, runner to reading panel | 20px |
| Card row gap | 18px |
| Stack inside a card button (label, card, caption) | 10px |
| Reading panel padding / gap | `24px 28px` / 16px, with 14px inside one reading |
| Facts list gap | 8px, list indent 20px |
| Runner padding | `30px 28px 26px` |
| Paper padding | term sheet `30px 30px 34px`, risk table `26px 28px 20px` |
| Table cell padding | 14px |

**Radii.** Runner 18px. Reading panel 14px. Selection-ring wrapper 12px. Card 10px. Chips 10–12px.
Buttons 22px (pill). Conflict banner 8px. Risk table paper 6px. Term sheet paper 4px. Highlight mark
2px.

**Shadows.**

| Element | `box-shadow` |
|---|---|
| Runner | `inset 0 0 0 1px rgba(224,194,126,.35), inset 0 0 60px rgba(0,0,0,.5), 0 20px 50px rgba(0,0,0,.5)` |
| Reading panel | `inset 0 0 0 1px rgba(224,194,126,.28)` |
| Card | `inset 0 0 0 5px #efe6d0, inset 0 0 0 6px #b08a45, 0 14px 28px rgba(0,0,0,.55)` |
| Deck top card | `0 12px 24px rgba(0,0,0,.5)` |
| Term sheet | `0 24px 48px rgba(0,0,0,.55), inset 0 0 80px rgba(160,120,60,.12)`, `transform: rotate(-1deg)` |
| Risk table paper | `0 24px 48px rgba(0,0,0,.5)` |

---

## 7. Surfaces and components

### 7.1 The table (page background)

```css
background:
  radial-gradient(ellipse 34% 26% at 4% 6%, rgba(255,166,77,.17), transparent 70%),
  radial-gradient(ellipse 34% 26% at 96% 8%, rgba(255,166,77,.14), transparent 70%),
  radial-gradient(ellipse at 50% 45%, transparent 45%, rgba(0,0,0,.55) 100%),
  repeating-linear-gradient(91deg, #1a110b 0 7px, #1e140d 7px 10px, #1a110b 10px 19px, #23170f 19px 21px);
```

### 7.2 The velvet runner

- Background: `radial-gradient(ellipse at 50% 30%, #5a1520, #4d1119 55%, #3a0b12 100%)`, radius 18px,
  shadow as in §6.
- Gold fringe on the top and bottom edges: 8px strips inset 26px from each side, 7px outside the
  edge, `repeating-linear-gradient(90deg, #c9a45c 0 2px, transparent 2px 7px)`, opacity `.75`.
- Stitched border: `inset: 10px; border: 1px dashed rgba(224,194,126,.4); border-radius: 12px`.
- Corner motifs, stroke-only inline SVG in `--brass` at opacity `.6`: a sun at the top left (22px),
  a crescent moon at the top right (22px) and a star in each bottom corner (18px). They are inset
  18–20px.
- Dust specks: 7 dots of 3px (§3 `--mote`), spread across the runner, clipped to its radius.
- Content order, left to right: deck, Economics, Control, Future, crystal ball.
- All decoration sits *under* the card row (the row is `position: relative`, later in the DOM) and
  has `aria-hidden="true"` and `pointer-events: none`.

### 7.3 The reading panel

One reading at a time, for the selected card. Economics is selected on load. Structure:

1. `h2`: "‹Position› · ‹Card name›, ‹reversed | upright›", for example "Economics · Five of
   Pentacles, reversed".
2. Label "The reader says", then each narration line as its own paragraph (§5 Narration).
3. Label "What the document says" ("What the forecast says" for Future), then the facts as a list.
4. Score line in text-muted, for example "Risk score 50 of 100 · worse than the market standard in
   multiple and participation."

The panel has `aria-live="polite"`, so a new reading is announced.

**Facts and narration.**

| | Narration | Facts |
|---|---|---|
| Label | "The reader says" | "What the document says" / "What the forecast says" |
| Type | Cormorant Garamond 500 italic 23px | Crimson Pro 400 17px, upright |
| Colour | brass `#e0c27e` | text `#efe4cf` |
| Form | one paragraph per line, no list | a list; each item ends with its source tag |
| Numbers and deal terms | never | always exact, from templates |

A paragraph that fell back to the fixed narration keeps the same look and adds the line "Fixed
narration: the written one did not pass the checks" in text-muted 14px under the narration.

### 7.4 Source tags after a fact

| Tag | Look | Behaviour |
|---|---|---|
| Citation (section number, for example `B.2.1`) | `<button>`: background brass, text on-brass, 14px 600, `padding: 2px 9px`, radius 10px, `margin-left: 4px` | highlights the cited span in the term sheet, by its stored character range |
| `computed` | `<span>`: `1px solid #bba98a` outline, text-muted, 14px, the same padding and radius | none: the value was computed by code |
| `you supplied this` | the same outline style as `computed` | none: stands where a quote would be, for a value the user gave (W2-20, W2-21) |

### 7.5 The term sheet page

- Paper surface (§6). It shows document text as text, never as HTML.
- Header: company name (13px uppercase, `letter-spacing: .14em`, ink-muted), then the title (§5).
- Each section starts with its number and name in 600.
- Quotes behind claims, at rest: `text-decoration: underline dotted #8a6a2e; text-underline-offset: 3px`,
  no background.
- The active quote: `background: #f0d78a; color: #2b2018; padding: 1px 2px; border-radius: 2px;
  box-shadow: 0 0 0 2px #7a2e12`.
- Footer: "Page ‹n› of ‹m›" and a line saying that the highlighted words are the quote behind the
  selected claim (14px ink-muted).

### 7.6 The risk table (paper ledger)

Order inside the paper: heading "Risk table" with the line "Every clause found, its score and the
exact words behind it." (15px ink-muted), then the conflict banner if there is a conflict, then the
table.

**Table.** `border-collapse: separate; border-spacing: 0; overflow: clip; width: 100%; min-width: 900px`
inside a box with `overflow-x: auto`. Lines are drawn on cells, never on rows.

| Column | Width |
|---|---|
| Clause (`th scope="row"`: clause type in 600, series on a second line in ink-muted) | 15% |
| Status | 15% |
| Key terms | 19% |
| Score ("**50** / 100", tabular numbers) | 9% |
| Market standard ("Worse: …" / "Not compared") | 14% |
| Source (quote, then location line) | 28% |

- Header cells: 14px uppercase, `letter-spacing: .08em`, ink-muted, `border-bottom: 2px solid #2b2018`.
- Body cells: `padding: 14px; vertical-align: top; border-bottom: 1px solid #d6c7a8`. The last row has
  no rule.
- A value in doubt is followed by " (in doubt)".
- A clause without a score shows "No score" and "Not compared" in ink-muted.

**Status chips.** The labels are the ones in `web/features/upload/risk-table.tsx` (`STATUS_WORDS`).
Each chip is `display: inline-flex; gap: 6px; align-items: center; padding: 3px 10px; border-radius: 12px`,
15px, with a 14px stroke icon before the words.

| Status | Label | Background | Text and icon | Weight | Icon |
|---|---|---|---|---|---|
| `ok` | ok | `#e4e3c9` | `#2b2018` | 400 | check |
| `conflict_detected` | Conflict | `#f6e1dc` | `#9a1c1c` | 600 | two opposed arrows |
| `needs_review` | Needs manual review | `#f5e6c8` | `#7d4a00` | 600 | exclamation in a circle |
| `missing_evidence` | Not found / Needs review | `#ebe0c8` | `#65513d` | 600 | slashed circle |

**Long quotes** are never cut. The quote has `overflow-wrap: anywhere`. Under it goes a location line
in 14px ink-muted: "‹section› · characters ‹start›–‹end›". For `needs_review` the line goes on with the
reason, for example "· the quote for the voting threshold was not found word for word after one retry".

**Conflict banner** (`role="alert"`). `display: flex; gap: 14px; background: #f6e1dc; border-radius: 8px;
padding: 14px 18px`, with a 24px two-arrow icon in `--conflict`. The heading is "Conflict: the document
states different values." in 600 conflict. Under it in ink: both quotes with their sections, and
"Scoring waits until you choose which governs." The choice itself is made on the confirm page (W2-28).

**Quarantined upload.** Instead of the table, the same banner shape in the review colours
(`#f5e6c8` background, `#7d4a00` heading), with the screen's name, score and limit.

### 7.7 Buttons

- Primary ("Reduce motion"): background brass, text on-brass, 600.
- Secondary ("Deal again"): transparent background, `1px solid #e0c27e` border, brass text.
- Both: `min-height: 44px; padding: 0 18px; border-radius: 22px`, Crimson Pro 17px.
- A toggle says its state in its label ("Reduce motion: on") and sets `aria-pressed`.

---

## 8. Cards

| Part | Value |
|---|---|
| Aspect ratio | 7 : 12 (portrait) |
| Width in the spread | `clamp(112px, 12vw, 148px)` |
| Deck width | `clamp(92px, 9.4vw, 120px)` |
| Radius | 10px |
| Order | deck, Economics, Control, Future |

**Face.** `background: #efe6d0; border: 2px solid #c9a45c`, shadow as in §6, `padding: 14px 8px`. It
is a column with `justify-content: space-between`: the Roman numeral at the top, the art in the middle
and the suit name at the bottom (type in §5). Until the card art exists, the middle holds the suit
glyph: inline SVG at 64% of the card width, in 2.4px `--ink` strokes with `--brass-deep` details.
Pentacles is a star in a circle, Swords a sword, Wands a budding staff.

**Card art (W2-26).** Images are 7 : 12 portraits, 560 × 960 px, with no text in them. The page draws
an image inside the inner rule (inset 6px from the border) with `object-fit: cover` and radius 4px.
It then draws the numeral on a 28px `--card-face` band at the top and the suit name on a 24px band at
the bottom. A reversed card uses the same image, turned by the page.

**Back.** `border: 2px solid #c9a45c`, with the background:

```css
background:
  radial-gradient(circle at 28% 18%, rgba(255,240,210,.1), transparent 38%),
  radial-gradient(circle at 80% 86%, rgba(0,0,0,.35), transparent 40%),
  repeating-linear-gradient(45deg, rgba(224,194,126,.16) 0 2px, transparent 2px 13px),
  repeating-linear-gradient(-45deg, rgba(224,194,126,.16) 0 2px, transparent 2px 13px),
  #5a1520;
```

In the centre is an emblem at 52% width: a `#3a0b12` disc with a 2px brass ring and a brass crescent.
The deck stacks two more backs under the top card. One is `#33090f` with a 2px `#8f7036` edge,
`translate(3px, 3px) rotate(1.5deg)`. The other is `#2c0a10` with a 2px `#7e6230` edge,
`translate(6px, 6px) rotate(3deg)`. The deck has the caption "Face down" and
`role="img" aria-label="The deck, face down"`.

**Around each card.**
- Above: the position label (Economics, Control, Future).
- Below: the card name, then "Reversed" or "Upright" on a second line in brass 600.
- Each card is a `<button>` with `aria-pressed` and `aria-label="‹Position›: ‹Card name›, ‹orientation›. Show its reading."`

**Reversed.** Only the face turns: `transform: rotate(180deg)`. The position label and the caption
stay upright, and the caption always says "Reversed".

**Selected.** The 12px-radius wrapper round the card gets
`box-shadow: 0 0 0 3px #e0c27e, 0 0 28px rgba(224,194,126,.45)`.

**Insufficient data.** The position keeps its label and an empty slot of the same size:
`border: 2px dashed rgba(201,164,92,.6); border-radius: 10px`, no face. Centred inside it are
"Insufficient data" (15px text) and the reason (14px text-muted). The reading panel states the same
reason. No card is drawn.

---

## 9. The reader's presence and the props

All of these are inline SVG or CSS, with `aria-hidden="true"` and `pointer-events: none`, behind the
content. No raster image is used except the card art.

- **The hand.** One shadow hand over the deck, the only trace of the reader. It is a silhouette of
  round-capped strokes (a wrist, four fingers and a thumb round an oval palm) in `#0a0605` at opacity
  `.62` with `filter: blur(1.2px)`, 170px wide (SVG `viewBox 0 0 220 140`). It sits at `left: -44px;
  top: -28px` from the deck column and moves once with each deal (§11). There is no second hand, no
  face and no figure.
- **The crystal ball.** At the end of the card row, in a column as wide as the deck, centred on the
  row.
  - Sphere: `radial-gradient(circle at 34% 28%, #eef4fb 0, #a9c4e4 13%, #3d5a80 46%, #142033 78%)`,
    with `box-shadow: 0 0 40px rgba(169,196,228,.32), inset -8px -10px 26px rgba(0,0,0,.55)`.
  - Inner swirl: `conic-gradient(from 0deg, rgba(255,255,255,0), rgba(255,255,255,.18), rgba(255,255,255,0) 30%, rgba(224,194,126,.18) 60%, rgba(255,255,255,0) 80%)`
    at `inset: -20%`, `filter: blur(8px)`.
  - Aura: a 130% circle of `radial-gradient(circle, rgba(169,196,228,.3), rgba(169,196,228,0) 65%)`.
  - Stand: a brass trapezoid at 84% of the ball's width (`#8a6a2e` body, `#e0c27e` top lip,
    `#b08a45` foot).
- **Candles.** Two groups, each 76 × 176 px (SVG `viewBox 0 0 76 176`), hidden at `max-width: 760px`.
  - Left group (`left: 16px; top: 52px`): a tall candle with wax drips, a short stub candle, a brass
    dish with a loop handle and three coins.
  - Right group (`right: 16px; top: 22px`): a candle on a brass candlestick, and an incense bowl with
    a glowing stick and its own smoke.

---

## 10. Lighting

- The warm pools and the vignette on the table are the gradients in §7.1.
- Each flame has a halo circle: radius 38px at `rgba(255,170,80,.22)` (left), radius 36px at `.2`
  (right), and radius 16px at `.18` (the stub candle).
- The velvet is lit from above its centre (the gradient in §7.2). The paper has warm edges from
  `inset 0 0 80px rgba(160,120,60,.12)`.
- The crystal ball adds the only cool light: its aura in §9.
- Light never sits on text more strongly than the glow measured in §4.

---

## 11. Motion

Every animated element has its finished look in its own style. An entrance defines only its `from`
keyframe. Nothing that carries information arrives only through motion.

| Name | Element | Keyframes | Duration | Easing | Delay | Repeat | With reduced motion |
|---|---|---|---|---|---|---|---|
| deal | each card button | `from { transform: translate(-240px,-40px) rotate(-14deg) rotateY(90deg); opacity: 0 }` | 800ms | `cubic-bezier(.2,.7,.2,1)` | Economics 0, Control 250ms, Future 500ms | once per deal | cards shown in place at once |
| hand | the shadow hand | `35% { transform: translate(46px,12px) }` | 1.4s | `ease-in-out` | 0 | once per deal | still |
| speak | each narration line | `from { opacity: 0; transform: translateY(4px); filter: blur(2px) }` | 1.1s | `ease-out` | line 2: 900ms | each time a reading opens | text shown at once |
| flicker | each flame, `transform-origin: 50% 100%` | `40% scale(.9,1.1) translateX(.6px)`, `70% scale(1.05,.94) translateX(-.6px)` | 2.4s | `ease-in-out` | 0 | infinite | still flame |
| glow | candle halos | `50% { opacity: .6 }` | 3.2s | `ease-in-out` | 0 | infinite | opacity 1 |
| smoke | 3 puffs per flame, 2 over the incense | `from translate(0,0) scale(.6), opacity .4` to `translate(18px,-150px) scale(1.7), opacity 0` | 9s | `linear` | −3s, −6s | infinite | still faint puffs at the wick |
| breathe | crystal aura | `0%,100% opacity .55`, `50% opacity .95` | 4s | `ease-in-out` | 0 | infinite | opacity 1 |
| swirl | inside the crystal ball | `to { transform: rotate(360deg) }` | 18s | `linear` | 0 | infinite | still |
| motes | 7 dust specks | `0% opacity 0`, `20% opacity .8`, `100% translate(34px,-96px) opacity 0` | 11s | `linear` | spread from 0 to −9s | infinite | still specks at opacity .45 |

- "Deal again" replays deal and hand by switching each element between two identical keyframe sets
  (`dealA`/`dealB`, `handA`/`handB`).
- There are no other transitions. The term sheet and the risk table never move.

**Reduced motion.**
- The page follows `prefers-reduced-motion: reduce`. It also shows a "Reduce motion: on | off" toggle
  in the header, with `aria-pressed`. The toggle starts at the system setting, and the user's choice
  wins.
- When reduced motion is on, the root gets the class `.still`:

  ```css
  .still *, .still *::before, .still *::after { animation: none !important; transition: none !important; }
  @media (prefers-reduced-motion: reduce) { /* the same rule on the root */ }
  ```

- Script code listens for the media query's `change` event. Nothing moves by itself, and all the
  information stays on the page: every card, state, quote and reading is there without animation.

---

## 12. Accessibility and readability

- **Controls** are real `<button>`s, at least 44px high. Cards and citations are buttons too.
- **Focus:** `:focus-visible { outline: 3px solid #e0c27e; outline-offset: 3px; border-radius: 6px }`.
  On paper the colour is `#7a2e12`.
- **Keyboard order:** header controls → Economics, Control and Future cards → citations in the
  reading panel → term sheet → risk table. Enter and Space activate. There are no global key handlers.
- **Screen readers:**
  - The reading panel is `aria-live="polite"`.
  - Cards carry their orientation in `aria-label`.
  - All decoration is `aria-hidden="true"`.
  - The risk table uses `<caption>` or a heading, `th scope="col"` and `th scope="row"`.
- **Never colour alone:**
  - Orientation is written under each card.
  - Statuses have words and an icon.
  - The conflict has a written heading.
  - The active quote has an outline as well as its colour.
- **Document text is text.** Quotes and term sheet content are text nodes, never HTML.
- The page sets `lang="en"` and works at 200% zoom.
- "Educational summary, not legal advice." appears on every page, under the header (15px
  text-muted).

---

## 13. Do not

- Draw a face, a figure or a person, or use a generated image of one.
- Put decoration, light or motion over text, quotes, numbers or controls.
- Set facts or quotes in italic, or set narration upright.
- Add a colour pair for text without adding its measured ratio to §4.
- Use raster images other than the W2-26 card art.
- Hide the risk table, or show a state only through colour or rotation.
