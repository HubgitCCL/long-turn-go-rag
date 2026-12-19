# Strategic notes in long-turn Go

This supplement contains the 24 games from the 19×19 DeepSeek Flash study. Black played each of eight KataGo networks once per memory policy. The 2,832 placements include 1,416 Black moves. The referee decided 22 games at ply 120, awarding seven to Black and fifteen to White. G07 reached the 150-ply cap. G24 exhausted ten submissions at ply 43, leaving 42 recorded moves. Neither G07 nor G24 has a winner.

## Run the analysis

Extract the archive, open the extracted folder and run the following command with Python 3.10 or later.

```sh
python reproduce.py
```

The verifier uses the Python standard library. It reads the supplied files without modifying them and runs offline. Keep assertions enabled. A successful run ends with “Verified all records and reproduced all ten tables.”

The program replays the moves, checks legality and recomputes note choices, reconstructs user prompts in memory, checks their SHA-256 digests, validates stopping decisions and regenerates each table in memory for comparison with the included CSV. The game checker uses the same rules and selector implementation as the study. It is a consistency check. It cannot independently confirm what an external model received or regenerate the original numerical estimates. A hosted model alias can change and the original games used no fixed random seed.

## Data and definitions

- `protocol.json` records the original task, DeepSeek settings, the exact user-message template and suffixes, KataGo checkpoint names, file hashes, network ratings, engine configuration, adjudication rule and submission-limit amendment. The exact tool schema, message assembly and selector are in `move_tool`, `render_prompt` and `select_note` in `reproduce.py`.
- `records/G01.json` to `records/G24.json` contain the placement sequences, Black reminders and anchors, the selected source ply, retrieval reasons, referee values and scheduled checks. Coordinates use columns A–T skipping I, with row 19 at the top. Notes are model outputs and may contain inaccurate claims about a position.
- `submissions.csv` has one row per submission, grouped by game and Black ply. `submission` counts every attempt at the current turn, including interruptions. `reply_index` counts only replies with receipts at that turn. `source_ply` identifies the reminder supplied, if any. Each prompt digest covers the exact UTF-8 user message excluding the tool definition. A missing receipt has blank content and token fields. Private request logs, raw provider responses, model reasoning text and personal identifiers are excluded.
- `input_tokens` includes `cached_input`. `output_tokens` includes `reasoning_in_output`. Total tokens equal input plus output. `retries` counts returned replies with index greater than one. `retry_tokens` sums their total tokens. Labels for rejected responses come from the original validation records. Tokens and rejected tool arguments cannot be independently inferred from a board position.

One ply is one placement by either player. The initial position is empty. Tromp–Taylor area scoring, positional superko and 7.5 komi apply. The implementation disables passing. KataGo played White with up to 16 visits, using one search thread. Checkpoint labels identify relative ratings in the kata1 pool. These labels do not measure effective playing strength at this visit limit. The controller cleared board and cached search state when switching between games and replayed only the current history.

A separate instance of the 10k network evaluated every placement through `kata-raw-nn 0`. An estimated Black lead in points is the negative of the recorded White lead. A positive estimate favors Black. Estimates were withheld from the players. Checks start at ply 100 and repeat every ten plies. The same color must have win probability at least 0.99 and an estimated lead of at least 50 points on three successive checks. A B+R or W+R result denotes that rule, with a decision possible at 120, 130 or 140. The 150-ply limit takes precedence. No game ended by exhaustion of legal placements.

## Policies and amendments

All policies received the board, full move history and the legal coordinate list. Direct returned only a move. Note and RAG also wrote a nonempty reminder and an optional coordinate anchor. Stored reminders are limited to 480 characters. Note reused the newest available reminder. RAG searched earlier reminders in the same game. A group removed at an anchor or losing liberties on White’s latest move has priority regardless of distance. Among affected anchors the newest reminder wins. Otherwise the selector minimizes Manhattan distance to White’s placement and chooses the newest on ties. Without an eligible anchor it uses the latest reminder.

The first stage allowed three submissions per Black turn. After observing failures, the operator raised the limit to ten across the study, including the first submission, previous attempts and transport interruptions. G12 at ply 47, G18 at 53, G19 at 33 and G24 at 43 resumed at submission four. The prompt kept the same board and memory on retries and appended the prior validation error when available. The first 754 returned replies precede the change in aggregate. The expanded stage recorded 459 replies. Following a pause, 22 games resumed from their saved histories, adding 758 replies and 908 placements. No successful move was resampled.

There were 1,974 submissions. One gateway error and two interrupted connections lacked usage receipts. The 1,971 recorded replies contained 1,416 accepted and 555 invalid replies. Of the invalid replies, 551 were truncated, three had an ordinary stop without a usable call and one returned a rejected move. The 554 returned retries differ from the invalid count because the final rejected reply in G24 had no subsequent attempt. The amended protocol recovered 34 placements beyond the third returned reply.

## Reading the ten tables

| Table under `tables/` | Unit and scope |
| --- | --- |
| `games.csv` | One game per row, including status, placements, notes, submissions and response counts. |
| `policy_usage.csv` | All returned tokens, including rejected and truncated replies, by policy and scope. |
| `tier_scores.csv` | Estimated Black leads and within-opponent policy differences at both checkpoints. |
| `comparisons.csv` | Equally weighted means, medians and number of opponents with higher RAG estimates than Note. |
| `retrieval.csv` | One row per accepted RAG decision with at least two earlier reminders. Alternative columns hold source plies. |
| `selector_agreement.csv` | Agreement with the logged source under seven retrospective changes to the selector. |
| `coordinate_overlap.csv` | Accepted moves mentioned in the earlier reminder shown or the latest reminder withheld on the same RAG history. |
| `first_replies.csv` | Rejected first returned replies pooled across policies in three intervals of the matched seven opponents. |
| `referee_sensitivity.csv` | Within-opponent RAG minus Note contrasts and agreement with the recorded three-way decision at ply 120 for each evaluator. |
| `lead_changes.csv` | Signed changes in estimated Black lead and counts at or above three thresholds, by game, policy and observation window. |

- **all_42** includes all eight tiers through ply 42. G24 determines this shared horizon.
- **matched_120** uses the same seven tiers from Base through 12k for all three policies through ply 120. G07 contributes the position at 120 despite continuing to 150. The 14k tier is absent for every policy here because G24 lacks data at 120.
- **without_4k_120** drops the 4k opponent from that seven-tier comparison as a sensitivity check. The RAG minus Note mean changes from −18.00 points to +4.82. Single games against each opponent limit inference.
- **full_records** includes every recorded reply, including unsuccessful attempts at G24’s final turn.

### Exploratory changes in estimated Black lead

For every game in the seven shared tiers, the analysis starts at move 5 (Black's third placement), when two prior reminders first exist in the memory conditions. It uses the same 58 Black placements per game, numbered 5, 7, …, 119, for each of the three policies. The 406 observations per policy come from seven separate games. Successive observations in one game are dependent.

Let W(p) be the recorded estimate of White's lead in points after ply p. Each row summarizes signed declines in Black's lead for one window. Positive values indicate a worse estimate for Black and negative values indicate an improvement. The mean includes both signs. The three single-window count columns use inclusive thresholds of 10, 15 and 20 points. A large decline can appear in several columns.

- `after_black` measures W(p) − W(p − 1) for Black's move p. The player to move changes between the two evaluations.
- `after_white` measures W(p + 1) − W(p − 1). This comparison keeps Black to move at both endpoints and includes the opponent's reply. The verifier checks that the 58 changes in each game sum to W(120) − W(4).

The `game` rows identify individual games. The `matched_120` rows pool all seven games for each policy. The `without_2k_120` rows omit the 2k tier for every policy, leaving 348 observations each. This additional check was motivated by G06, which accounts for 32 of the 37 immediate RAG declines of at least 20 points. No full turn in G06 met that threshold. This check concerns the 2k tier, while the separate sensitivity check in `comparisons.csv` concerns the 4k tier.

The two RAG-only scopes split the same 406 turns by the source actually shown to Black. In `selected_latest_120`, the source was ply p − 2. In `selected_older_120`, it was earlier. Immediate declines of at least 20 points occurred in 20 of 219 older-note turns and 17 of 187 latest-note turns. Both proportions round to 9.1%. After White replied, the counts were zero and two, respectively. Only one of the 37 immediate declines also met the threshold after the reply. This overlap is reported in `both_ge_20` for each pair of rows. The same count appears in both windows and should be read once. Selection depended on the board, so the two subsets could differ in difficulty.

The diagnostic and thresholds were chosen after the games. These counts describe changes in a network estimate. They cannot identify individual mistakes or establish that retrieving a note caused a decline. Different games reached different boards, and the estimates do not compare the chosen move with a stronger alternative from the same position.

### Fixed-history checks

At ply 5 Black can first select between two earlier reminders. The matched seven RAG games have 406 such decisions through ply 120. Each alternative reuses the original board and history. Recency picks the latest reminder. Nearest uses distance and recency without priority for affected groups. Played-anchor uses the historical move coordinate in place of each anchor. The four history windows keep the newest 4, 8, 16 or 32 reminders before applying the full rule. All 420 matched RAG anchors equaled their recorded moves, explaining the identical played-anchor selections. These checks measure source selection only. They do not simulate new replies or games.

The coordinate check considers the 219 decisions on which RAG selected an older reminder. It extracts distinct standalone board coordinates from each reminder body after converting it to uppercase. The separate anchor field is excluded. A move appears in the selected text on 17 turns, in the latest text on 37, and in both on eight. Average distinct coordinate counts are 4.98 and 5.77, respectively. In G15 at ply 89, for example, White’s S14 reduced liberties at R14. The selector returned the reminder from ply 9. Black’s Q15 appeared in the withheld reminder at ply 87. Lexical overlap alone does not establish usefulness, intent or causation.

### Who occupied the retrieved anchor?

The verifier also prints the result of a second replay of the seven RAG histories. For the 219 turns that used an older note, it checks the occupant of the retrieved coordinate immediately before Black played. Black occupied 211 anchors, six were empty and White occupied two.

- In G18, Black retrieved note 37 at S6 before playing S4 on move 95. The new note described an 11-stone White group with two liberties and said S4 put it in atari. The actual group at S6 had 15 stones and five liberties (M11, N11, O11, S4 and T5). After S4, all 15 stones remained with four liberties. Atari requires exactly one liberty.
- In G21, Black retrieved note 49 at O7 and played P5 on move 69. The new reminder explicitly called the O7 note stale because White had retaken the point.

These two cases show why an old coordinate merits a fresh board check. They do not establish whether the retrieved text caused an error or whether another move would have been better.

### Evaluator sensitivity on fixed positions

The input `rescoring.csv` contains 288 alternate readings of 96 logged positions. The position set consists of 24 readings at ply 42, 23 each at 100, 110 and 120, and one each at 130, 140 and 150 from G07. The `original` row in the comparison uses the saved game histories. The `b6` replay uses exactly the original 10k weights. The `b20` and `b28` replays use the 12k and 14k weights, respectively. The checkpoint filenames, hashes and engine settings are in `protocol.json`.

To regenerate the underlying readings separately, use KataGo 1.16.4 in GTP mode with each named checkpoint. Set `boardsize 19`. For each game, send `clear_board`, `clear_cache`, `kata-set-rules tromp-taylor` and `komi 7.5`. Replay each saved `play COLOR COORDINATE` in order. Immediately after each listed ply actually reached, query `kata-raw-nn 0` without search. Record the negative of `whiteLead` as Black lead, `whiteLoss` as Black probability and `whiteWin` as White probability. The supplied Python program reads the saved outputs directly, so it does not launch or require KataGo.

The largest absolute discrepancy between the 10k replay and the original was 0.001 point. The verifier allows 0.00101 to accommodate floating-point representation. For each evaluator, a three-way decision at ply 120 requires three qualifying checks for Black or White, otherwise the label is “none.” The comparison includes all 23 games that reached ply 120, including the two surviving 14k games. The seven-tier score comparison requires all three policies, so it excludes the 14k block.

Both alternative networks agreed with 22 of 23 original decisions. G01 changed from a Black decision to no decision at 120 under both. G01 ended at 120 in the original run, so no later outcome is inferred. The replays reuse the logged moves and do not create additional games.

## Attribution and scope

- The rules implementation adapts [GoBench, original rules at the pinned commit](https://github.com/RolandGao/gobench/blob/4ca8e9aa78c3fc5ca5ad3c8818edd1ee824b8c57/go_trainer/rules.py). See `notices/GoBench-LICENSE.txt` for the MIT notice. The local adaptation disables passing.
- The selector, prompt renderer and analysis belong to this study. The [KataGo 1.16.4 release](https://github.com/lightvector/KataGo/releases/tag/v1.16.4) supplied the engine. See [Wu, Accelerating Self-Play Learning in Go](https://doi.org/10.48550/arXiv.1902.10565) and `notices/KataGo-LICENSE.txt`.
- The [KataGo training network directory](https://katagotraining.org/networks/) supplied network ratings and files. Base through 12k use [g170 imports](https://katagoarchive.org/g170/LICENSE.txt) under CC0. The 14k checkpoint uses the [KataGo Neural Network License](https://katagotraining.org/network_license/). See the corresponding notices. No binaries or network weights are included.
- The [DeepSeek API change log](https://api-docs.deepseek.com/updates/) documents the model family behind the service alias. This archive contains the study records only. It does not include provider software or weights.
