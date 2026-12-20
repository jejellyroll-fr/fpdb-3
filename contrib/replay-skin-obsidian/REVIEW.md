# The original Obsidian artwork, and its review

The nine SVG files of this folder are the work of **Beezus Fuffoon**. They are kept as they were sent, on 14 December 2026:
six layers for the replayer and, in `preview/`, three assembled previews. fpdb neither loads nor ships this folder. The
version made to be shipped is `gfx/replay-skins/obsidian`.

The archive also held a screenshot of the work in progress and a task list. They are described here rather than published.
The screenshot shows the table with six empty seats, the header centred at the top, and a transport bar that is not
finished. The list marks the six layers as done and the transport bar as not finished. It names what was still to come:
frames for the inspector, the graph and the history, the play buttons, a glow and a metal texture, and a theme.

## Origin

The files hold no image, font, link, script or path of a computer. The lettering is drawn as shapes. Beezus Fuffoon agreed
to their publication, with credit.

## Review

Rendered with Qt 6.11.1 at 1280 × 800, one pixel per point, on invented hands.

| Layer | Intended and actual | Decision |
| --- | --- | --- |
| `background.svg` | As intended. Stretched a little when the window is not 16:9 | keep |
| `table_felt.svg` | As intended. It uses a clipping path, which Qt ignores; nothing lies outside it, so nothing changes | keep, without the clip |
| `table_frame.svg` | The glows of the four corners cover the felt. The assembled preview, made three hours later, keeps them outside | repair |
| `player_frame.svg` | The drawing fills 68 % of the height of its page, so the name runs across the top border | repair |
| `player_active_frame.svg` | The same, and the line at the bottom crosses the action | repair |
| `tournament_header.svg` | The two lights are under the first letters of the text, which starts at the left | repair |
| `skin.json` | Not supplied. Without it the seats follow an ellipse, and this table has straight sides | add |

No layer is missing. The frames of the inspector, the graph and the history, the buttons and the theme are not part of what
a replayer skin can draw today.

## Designer feedback

On 20 December 2026, Beezus Fuffoon confirmed that the delivered SVG layers take precedence over the assembled previews,
while remaining open to discussing whether parts of one image should be combined with another. This archive therefore
keeps the delivered `table_frame.svg` unchanged; any composite for the shipped skin can be discussed separately.

Beezus Fuffoon also prefers the FPDB lettering to stay front and centre for brand recognition, provided it does not get in
the way of the cards. The felt is drawn before the board, so the cards remain on top of the lettering. The letters show
between cards from the flop onward; keep the badge in its current position.
