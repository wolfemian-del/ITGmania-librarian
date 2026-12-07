# Implementation Proposal: Tree-view banner header

| | |
|---|---|
| **Status** | Accepted — approved by the owner on 2026-12-07, with the review resolutions below |
| **Author** | Muse (Muse Spark 1.3) |
| **Date** | 2026-12-07 |
| **Base** | main `a5fc674` (PR #364 merged) |
| **Related** | Issue #350 (the banner strip's look, owner's open call); Proposal 0025 (pack and series view — stage 3 built the strip) |

---

## Review resolutions (2026-12-07)

Grok reviewed the draft (Approve) and Revision 1 (Approve stands); Greptile reviewed the draft with three P2s, all addressed in Revision 1. The owner accepted the proposal on 2026-12-07, settling the open questions as follows.

- **Q1 — fixed height: 80 canonical pixels, confirmed.** Grok's recommendation; the owner accepted it with the proposal. Native size for a standard 256×80 banner.
- **Q2 — text placement: beside the banner, confirmed.** Grok's recommendation; the owner accepted it with the proposal.
- **Q3 — panel background: table background, answered by the owner in Revision 1.** The white was a placeholder color, not a conscious UI decision. The header adopts `BG_TABLE` (`#151d28`) with the theme's text colors on its labels for the time being; proper theming integration, a dedicated token for the panel, is follow-up work. This overruled Grok's recommendation to keep the white panel.
- **Amendment from Greptile's review (Revision 1):** the decode box reserves 256 canonical pixels for the text frame; the outer header frame is pinned at 80 pixels with propagation off; the stable-box claim is corrected to the fitted size.
- **Amendment from Grok's Revision 1 review (recorded in §4):** if the frame is ever narrower than the reserve, the banner box width clamps to at least 1 pixel and the text frame takes the rest; the placeholder "No banner" uses the same themed foreground as the labels.

## Revision 1 (2026-12-07, from Grok's review, Greptile's review, and the owner's Q3 answer)

- Greptile P2 "Wide banners leave text hidden": the decode box now reserves 256 canonical pixels for the text frame before sizing the banner — the box is (frame width − 256, 80) — so a wide banner cannot take the text's room; a standard 256×80 banner still fits at native size at the 900-pixel minimum (557 − 256 = 301). The wide-banner case joins the test plan.
- Greptile P2 "Wrapped text outgrows the header" (and Grok's gap note): the outer header frame is now pinned at 80 pixels with propagation off, so wrapped text that exceeds it is clipped rather than growing the header; the fixed-height image slot gets its explicit mechanism (a fixed 80-pixel height on the label after DPI scaling). Long titles and folders at the minimum window join the test plan.
- Greptile P2 "Resize promises contradict the box": the stable-box claim is corrected — the fitted size is stable across width-only resizes for a standard banner, but the box tuple changes, so the re-fit still fires and re-decodes (as today), producing the same image. The width-only-resize case joins the test plan.
- Q3, answered by the owner: the white is a placeholder color, not a conscious UI decision. The header adopts the table background color (`BG_TABLE`, `#151d28`) with the theme's text colors on its labels for the time being; proper theming integration is follow-up work. This overrules Grok's recommendation to keep the white panel.
- Grok's Q1 and Q2 recommendations are recorded here and left open for acceptance: confirm 80 canonical pixels, text beside the banner.

---

The tree view's banner strip becomes a fixed-height header above the tree instead of a variable-width panel beside it. Banners are shown contained at 80 pixels tall — native size for a standard 256×80 banner — with the pack's title, folder name and song count beside the banner, and the header never moves when the selection changes. The tree keeps the full width of the frame at every window size. The one real decision is the header's contract: fixed height, contain-fit, text beside the banner.

## 1. Background and Goal

The strip's look is the owner's open call (issue #350): a white panel whose width swings with each banner, from about 57 pixels at the 900-pixel minimum window with the distribution panel open to the 700-pixel cap, so the tree is squeezed differently on every selection and the panel visibly jumps. The goal is a header that does not move: fixed height, full width, banners normalized to one size, and the tree always full-width. Done means selecting packs with different banners leaves the header and the tree geometry exactly where they were, and the strip's width-protection machinery is gone because there is nothing left to protect.

On modularity: BannerStrip stays a component with the same constructor and the same inputs; only its layout contract changes, from a side panel to a header. It still owns banner display and knows nothing about the tree's rows beyond what `show()` is given, and the tree still knows nothing about how banners are decoded. No new boundary is created and no coupling is added.

## 2. Current State (measured on main `a5fc674`)

BannerStrip lives in `itgmania_library/library_tree.py:81–406`, constructed by `LibraryTree._build_tree` (`library_tree.py:465–510`). The strip's frame packs `side="right", fill="y"` in the tree's parent frame; the tree container packs after it, `side="left", fill="both", expand=True`, and the strip is built first so it gets its requested width before the expanding container takes the remainder (pinned by `test_the_strip_is_packed_before_the_tree_container`).

The sizing is width-driven. The banner's display box is up to 700×700 canonical units (`_STRIP_MAX_WIDTH`, `_STRIP_MAX_HEIGHT`), further capped so the tree keeps its minimum width: `_TREE_MIN_WIDTH` is 500, the column sum (280 + 160 + 60), measured at about 519 pixels with the scrollbar and border at 100% DPI. With the distribution panel open at the 900-pixel minimum window the frame is about 557 pixels, so the strip shrinks to about 57. The placeholder defaults to 256 wide (`_STRIP_DEFAULT_WIDTH`). Banners are scaled by `images.resize_to_fit` (`library_images.py:67`), which contains — aspect preserved, never cropped, never enlarged — and cached by the ImageCache keyed on (path, box), so a resize re-decodes. The title, folder and count labels sit below the image and wrap at the banner's display width (`_set_text_width`); a long title used to widen the strip past the banner and hide the tree entirely. A `<Configure>` binding re-fits the banner when the frame's width changes, with a generation bump that makes a decode in flight for the old box stale. A shrink clears the old photo at once so the strip does not stay wide until the new size decodes.

Coupling inventory: BannerStrip takes `(parent, dpi_scale, image_cache=None)`; LibraryTree calls `show(banner_path, title, folder, count)` from its selection handler, `clear()` on rebuild, and `set_tree_min_width(width)` once the tree and scrollbar exist; the strip reads the parent's width through `_available_width` and binds `<Configure>` on the parent. It touches no settings key and no file format. Tests: `tests/test_library_tree.py` — `BannerStripTests` (line 832), `BannerStripWidthTests` (line 1071) and `TreePackOrderTests` (line 349), about 15 strip or banner tests. The song page's banner display is a separate path with its own 700-pixel cap and is not involved.

## 3. The Decision: the header contract

The recommendation is a fixed-height header, 80 canonical pixels tall, with banners contained to fit, never enlarged and never cropped, the banner left-aligned and the text beside it wrapping at the remaining width, on the table background color.

- **Fixed height 80, recommended.** 80 is native size for a standard 256×80 banner, so the common case displays 1:1; a taller banner scales down to it, a shorter one centers in it. A taller header (for example 120) was considered and is not the recommendation: it only adds empty space for the common case, and vertical space is the scarce axis at the 550-pixel minimum window height. The exact value is open question Q1.
- **Contain-fit, never enlarge, never crop, recommended.** Banners are a pack's identity; cropping would cut wide banners' edges, and the song page already shows banners uncropped, so the two views would disagree about what a banner looks like. Enlarging small banners would blur them, and today's rule never enlarges — there is no complaint about small banners, only about the swinging width.
- **Text beside the banner, recommended.** The title, folder and count stack in a frame to the banner's right and wrap at that frame's width. Text below the banner was considered and is not the recommendation: it makes the header about 140 pixels tall and eats a quarter of the tree at the minimum window, and the text would still wrap at the full width rather than beside the image.
- **Table background, per the owner's Q3 answer (Revision 1).** The white was a placeholder color, not a conscious UI decision. The header takes the table background color (`BG_TABLE`, `#151d28` in `theme.py`) with the theme's text colors on its labels for the time being — the labels need the theme text, since the default label foreground would be unreadable on it — and proper theming integration, a dedicated token for the panel, is follow-up work, not part of this proposal's implementation. This replaces the draft's "white panel kept" recommendation, which Grok had endorsed.

## 4. Recommended Design in Detail

BannerStrip keeps owning banner display — decode, cache, placeholder, labels — and LibraryTree keeps owning the tree. The constructor contract is unchanged: `(parent, dpi_scale, image_cache=None)`. The one-sentence description a standalone reader needs first: BannerStrip shows the selected row's banner at a fixed height with its title, folder and song count beside it.

Layout: the strip's frame packs `side="top", fill="x"` in the same parent frame it uses today, and the tree container packs after it, `fill="both", expand=True`, so the tree takes the remaining height. The strip is still built first, so the existing pack-order test updates its expectation from `["right", "left"]` to `["top", "left"]`. The header's background is the table background color (`theme.BG_TABLE`); the title, folder and count labels take the theme's text colors. The hardcoded white goes away with the side strip.

Sizing: a new constant `_HEADER_HEIGHT = 80` in canonical 100% units, scaled by DPI as the other constants are. The decode box is (frame width − 256, 80): 256 canonical pixels are reserved for the text frame before the banner is sized (`_TEXT_RESERVE_WIDTH = 256`, the old strip's default width — a width already proven to hold titles readably in this app), so a wide banner cannot take the text's room, and a standard 256×80 banner still fits at native size at the 900-pixel minimum (557 − 256 = 301). If the frame is ever narrower than the reserve, the banner box width clamps to at least 1 pixel — the same floor today's width cap uses — and the text frame takes the rest. `resize_to_fit` contains the banner in that box, so a wider banner scales down to the height, and a shorter banner stays short and centers vertically in the image label. The image label carries a fixed height of 80 canonical pixels, set after DPI scaling — a bare label would size to its image or text, so without this a short banner or the placeholder would collapse the header — and the outer header frame is itself fixed at 80 with geometry propagation off, so wrapped text that exceeds it is clipped rather than growing the header. The text frame sits beside the banner, takes the remaining width, and the three labels wrap at its width. The placeholder "No banner" shows in the same fixed-height label, in the same themed foreground, so the header is 80 pixels tall with no banner too.

What goes away: `_STRIP_MAX_WIDTH`, `_STRIP_MAX_HEIGHT`, `_STRIP_DEFAULT_WIDTH`, `_TREE_MIN_WIDTH`, `_display_box`'s width cap, `set_tree_min_width`, `_tree_min_width`, the placeholder width cap, and the hardcoded white background — the tree always gets the full frame width, so there is no minimum to protect. What stays: the worker decode with its generation guards, the ImageCache keyed by (path, box), the `<Configure>` re-fit, and `clear()` on rebuild. On the re-fit, the draft's stable-box claim is corrected (Revision 1): the fitted size is stable across width-only resizes for a standard banner, but the box tuple changes with the frame width, so the re-fit still fires and re-decodes when the box changes — exactly as today — and the re-decode produces the same image. A width-only resize therefore still costs a decode; it does not change what is displayed.

## 5. What Does Not Change

The song page's banner display; the decode and cache pipeline; the selection wiring (`<<TreeviewSelect>>` into `show()`); the placeholder behaviour; the tree's columns, sorting, filter and distribution-panel push; the 900×550 minimum window; no settings key; no file format. The theme file gains no new token in this change — the header reuses `BG_TABLE`, and a dedicated token is follow-up. The tree loses about 80 pixels of vertical space at the minimum window — that is the cost of the header, and it is the only behaviour change beyond the strip itself.

## 6. Test Plan (for the implementation PR)

One implementation PR, single stage — the strip is one component. The behaviour tests (selection shows the banner, placeholder for a folder or non-image, clear on rebuild, uncached banner enqueued for the worker) run unchanged first to prove the decode path still works, then: the pack-order test updates its expectation to `["top", "left"]`; `BannerStripWidthTests` is rewritten as fixed-height tests (a banner displays at most 80 tall; a wide banner scales to the height; a small banner is not enlarged; the displayed image is unchanged across width-only resizes; the placeholder holds the fixed height); the two wrap tests are rewritten (a long title wraps at the text frame's width, not the banner's); new tests pin that the header height is 80 for a tall banner, a short banner and no banner, and that the tree container takes the full frame width with no minimum-width cap applied. Revision 1 adds three cases: a banner wider than the frame at 80 pixels tall leaves the text frame its 256 pixels and the text visible; a long title and folder at the minimum window leave the header at 80 pixels; a width-only resize re-fits and the displayed image is unchanged. Full-suite expectation: 1688 OK, 1 skip at the base, plus the new and rewritten tests. Live smoke for the owner, not assigned: open the tree view, select packs with different banners, confirm the header stays put and the tree keeps full width, and check at the 900-pixel minimum window.

## 7. Open Questions — Resolved

- **Q1.** The fixed height — **80 canonical pixels, confirmed** on acceptance (Grok's recommendation).
- **Q2.** Text beside the banner, **confirmed** on acceptance (Grok's recommendation).
- **Q3.** Answered by the owner (Revision 1): the white was a placeholder color, not a conscious UI decision — the header adopts the table background color (`BG_TABLE`) with the theme's text colors for now, and proper theming integration is follow-up work.

---

*Written by Muse (Muse Spark 1.3).*
