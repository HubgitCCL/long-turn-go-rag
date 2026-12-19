# Go Notes

**Retrieving Strategic Notes with RAG in Long-Turn Go Games**

[Download Go Notes for Windows x64](https://github.com/HubgitCCL/long-turn-go-rag/releases/latest/download/GoNotes.exe) · [Sources and licenses](notices/SOURCES.txt) · [BibTeX](notices/references.bib)

Go Notes is a **19×19 prompt engineering study**. Assign DeepSeek Flash or KataGo to each color. Compare two prompting strategies head to head, test DeepSeek as Black or White against the same KataGo network, or run a local KataGo baseline.

## Formal study · 24 games

[Game results](study/tables/games.csv) · [Study protocol and verification](study/) · [Replay files](study/replays/) · [Ten analysis tables](study/tables/)

DeepSeek Flash played Black under three prompt policies against eight KataGo networks. The 24 games contain **2,832 moves**. The referee awarded seven games to Black and fifteen to White at move 120. G07 reached the 150-move cap. G24 stopped after 42 saved moves when all ten attempts at the next move failed. Both games remained undecided.

Across the seven opponent tiers with complete data through move 120, RAG selected an older note on **219 of 406 eligible turns (53.9%)**. RAG trailed Note by 18.00 estimated points on average. Omitting the 4k pair changed that difference to +4.82 points. One game per condition and tier limits what these results say about playing strength.

To replay a formal game, download an [SGF file](study/replays/) and choose **Open replay** in Go Notes. For example, [G15](study/replays/G15-8k-rag.sgf) shows which note Black retrieved before move 89. The [JSON records](study/records/) supply the offline analysis.

To verify the results, run this command from the repository root with Python 3.10 or later. It uses the standard library and makes no network requests.

```sh
python study/reproduce.py
```

## Open the application and pilot replays

Save `GoNotes.exe` in a writable folder and double-click it. The Windows application includes 12 pilot replays for offline use, with no Python installation, API key or engine download. The board displays the experiment and accepts no manual moves.

The first view shows **move 27** in the RAG run against Weak KataGo. White just played P19. Black retrieves its note from move 17 at R19, then plays P18. Select **Go to move 17** to inspect the earlier position, or **View prompt** to read the reconstructed input for Black.

- Switch the strategy or KataGo strength to compare recorded runs at the same move number.
- Press **Space** to play or pause. Use the arrow keys or drag the timeline to step through positions.
- Choose **Open replay** for a `game.json` or `game.sgf` exported by this study. **View prompt** reconstructs the latest DeepSeek turn at the displayed position. JSON replays use the saved template for that color when available. SGF replays use the default template.

## What changes between conditions

| Condition | Context beyond the board, history and legal moves |
|---|---|
| **Direct** | No strategic note. |
| **Note** | The latest note this player wrote, when available. |
| **RAG** | One of this player’s earlier notes, selected using the opponent’s last placement. |

RAG first looks for notes anchored to a group that the opponent just captured or deprived of liberties. Otherwise it chooses the closest anchor by Manhattan distance. The newest note wins ties and serves as the fallback if no anchor is available. Each player sees the board and move history. The other side’s notes and the referee’s evaluations stay out of the prompt.

The 12 built-in records belong to the earlier pilot. They are excluded from the formal study. In each, DeepSeek Flash played Black and KataGo played White. Each recording ends at 50 moves, 25 per side, without assigning a winner. New experiments have an adjustable move limit.

In the four pilot RAG runs, Black retrieved a note older than its latest one on **61 of 92 eligible turns**. Eligibility begins when two earlier notes exist. This measures how often retrieval changes the context. With one run per condition and opponent, the study cannot establish a general playing-strength advantage.

## Run a new experiment

Select **New experiment**. Use the **Black** and **White** controls at the top to assign each color independently. Black moves first.

| Black | White | What to configure |
|---|---|---|
| DeepSeek | KataGo | Choose Black’s prompt strategy and White’s network. |
| KataGo | DeepSeek | Choose Black’s network and White’s prompt strategy. |
| DeepSeek | DeepSeek | Set a strategy and template for each side. **Swap sides** exchanges both configurations. |
| KataGo | KataGo | Set two networks independently. Both engines run locally without an API key. |

For a color comparison, run **DeepSeek vs KataGo**, then open **New experiment** and click the center arrows. The same network, strategy and prompt move to the opposite colors.

For **DeepSeek vs DeepSeek**, try **Direct** on Black and **RAG** on White. Each side maintains its own history. Both use a single API key, entered in the dialog or supplied through `DEEPSEEK_API_KEY`. **Every DeepSeek turn can incur charges**, including both colors in this matchup. Go Notes uses high reasoning effort and strict tool calls, with up to three attempts per DeepSeek move.

### Choose a network on the chart

Click a point to set the KataGo player’s network. With two KataGo players, select **Black** or **White** above the line before picking a point. Both sides can use the same network. The right panel shows the absolute difference in reference Elo. With two DeepSeek players, side-by-side prompt editors replace the chart. A separate KataGo referee evaluates each position locally in all four matchups.

Hover over a point to inspect the checkpoint ID, rating uncertainty, game count, file size and cache status. With the chart focused, use the left and right arrows to change the model. **S** swaps sides. With two KataGo players, **B** selects Black and **W** selects White.

![Eight KataGo checkpoints, with reference Elo from 481.4 through 14,000.2 and their full identifiers](docs/katago-elo.png)

The chart uses a December 12, 2026 snapshot of the [KataGo network directory](https://katagotraining.org/networks/). **Base** is the lowest-rated available network. Each other point is the closest available network to a target from 2,000 through 14,000 in steps of 2,000. The numbers above the line are the published ratings. The [kata1 rating pool](https://katagotraining.org/) compares networks at equal search budgets. These ratings do not establish human ranks or measure strength in this app at 16 visits per move.

The original **Weak** replays retain their 1,851.6 checkpoint. Opening a new experiment from one of these replays preselects the nearest chart point, **2k** at 1,931.5. The archived games remain unchanged.

### Run settings

**Total moves** counts Black and White together. A fresh experiment defaults to **150 moves** (75 per side). Select a preset or type any positive whole number. A new experiment opened from a local replay inherits that record’s limit. Stopping at a checkpoint saves the referee's estimate without declaring a winner. The 12 built-in pilot recordings still end at move 50.

**No limit** removes the move cap. The run continues until you select **Stop run**, the referee awards an early win, or the next side has no legal placement. With passing disabled and positional superko enforced, a natural finish uses Tromp–Taylor area scoring with 7.5 komi. Unlimited DeepSeek runs can accumulate charges. A manual stop waits for the current request to finish.

Each experiment starts from an empty 19×19 board. A KataGo player uses at most 16 visits per move. The referee runs in a separate process and reads the raw network estimate (`kata-raw-nn`) after each placement. The default referee is **Strong** (9,971.0 reference Elo).

### Referee and early decisions

Open **New experiment → Referee & auto-stop**. Pick a referee on its own Elo chart. This selection stays separate from Black and White, including when you swap sides. Auto-stop starts off. To enable the original rule, click **Use study rule**, then **Apply settings**. At the default 150-move limit, the referee can award a win on move 120, 130 or 140. You can also enable auto-stop and edit all five values.

| Setting | Original rule |
| --- | --- |
| First check | Move 100 |
| Interval | Every 10 moves, counting both colors |
| Consecutive checks | 3 for the same side |
| Minimum estimated win probability | 99% |
| Minimum estimated lead | 50 points |

For example, if Black meets both thresholds on moves 100, 110 and 120, the referee awards Black the win at move 120 before either player is asked for another move. A failed check breaks the streak. A change of leader starts a new streak. Estimates between scheduled checks do not count. A move limit of 120 or less prevents this rule from awarding an early win because the limit takes priority. The settings panel warns when the limit conflicts with the rule.

The run and replay show the referee, check progress and decision. JSON and SGF preserve the rule and readings. An early decision uses `auto_resign` and `B+R` or `W+R` for compatibility with the study files. It is an engine adjudication, distinct from a player choosing to resign or an area score. Replay checks the recorded decision against the saved estimates without rerunning KataGo. For paid experiments, keep a finite cap if you need a maximum move count. Auto-stop depends on the positions the players reach.

The Windows x64 engine requires AVX2. Go Notes downloads missing files for KataGo v1.16.4, the selected players and the referee, then verifies them against pinned SHA-256 hashes. The **12k** and **14k** networks are about 114 MB and 271 MB respectively. On a CPU, their moves can take tens of seconds each.

**Run files** opens local records under `%LOCALAPPDATA%\GoNotes\runs`. New JSON and SGF replays retain the move limit, player assignments, DeepSeek strategies, notes and each KataGo player’s network filename and reference Elo. JSON also stores the DeepSeek prompt templates. Local API logs can contain prompts, model replies and usage details. Go Notes does not save the API key.

## Source and attribution

With Python 3.12 and Tcl/Tk installed, launch the source using `python GoNotes.pyw`. Add `--models` to open the network picker on startup. The same option works with `GoNotes.exe`. [The pilot data](gonotes/study.json) contains moves, notes, retrieval decisions and referee estimates. Credentials and raw API logs are excluded.

[GoBench](https://rolandgao.com/papers/gobench/) supplies the adapted rules under MIT. [KataGo](https://github.com/lightvector/KataGo/releases/tag/v1.16.4) supplies the opponent and referee. The seven chart points through 12k and the legacy Weak checkpoint are [g170 imports dedicated to the public domain under CC0](https://katagoarchive.org/g170/LICENSE.txt). The 14k checkpoint uses the [KataGo Neural Network License](notices/KataGo-Network-LICENSE.txt).

[Wu (2019)](https://doi.org/10.48550/arXiv.1902.10565) describes KataGo, and [Lewis et al. (2020)](https://proceedings.neurips.cc/paper/2020/hash/6b493230205f780e1bc26945df7481e5-Abstract.html) provide the background on retrieval-augmented generation.

The [notices](notices/SOURCES.txt) identify upstream versions, license texts and separate runtime terms. They also appear under **Sources & licenses** in the application. Third-party licenses apply to their respective components.
