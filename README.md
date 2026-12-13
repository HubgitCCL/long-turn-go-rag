# Go Notes

**Retrieving Strategic Notes with RAG in Long-Turn Go Games**

[Download Go Notes for Windows x64](https://github.com/HubgitCCL/long-turn-go-rag/releases/latest/download/GoNotes.exe) · [Sources and licenses](notices/SOURCES.txt) · [BibTeX](notices/references.bib)

Go Notes is a **19×19 prompt engineering study**. Compare three ways of giving DeepSeek Flash context against KataGo, or run **KataGo vs KataGo** as a local baseline.

## Open the study

Save `GoNotes.exe` in a writable folder and double-click it. The Windows application runs all 12 recorded experiments offline, with no Python installation, API key or engine download. The board displays the experiment and accepts no manual moves.

The first view shows **move 27** in the RAG run against Weak KataGo. White just played P19. Black retrieves its note from move 17 at R19, then plays P18. Select **Go to move 17** to inspect the earlier position, or **View prompt** to read the reconstructed input for Black.

- Switch the strategy or KataGo strength to compare recorded runs at the same move number.
- Press **Space** to play or pause. Use the arrow keys or drag the timeline to step through positions.
- Choose **Open replay** for a `game.json` or `game.sgf` exported by this study. The prompt preview for imported games uses the default template.

## What changes between conditions

| Condition | Context beyond the board, history and legal moves |
|---|---|
| **Direct** | No strategic note. |
| **Note** | The latest note Black wrote, when available. |
| **RAG** | One earlier note selected using White’s last placement. |

RAG first looks for notes anchored to a group that White just captured or deprived of liberties. Otherwise it chooses the closest anchor by Manhattan distance. The newest note wins ties and serves as the fallback if no anchor is available. The referee's evaluations stay out of the prompt.

The 12 built-in records are the original study checkpoints. In each, DeepSeek Flash played Black and KataGo played White. Each recording ends at 50 moves, 25 per side, without assigning a winner. New experiments have an adjustable move limit.

In the four RAG runs, Black retrieved a note older than its latest one on **61 of 92 eligible turns**. Eligibility begins when two earlier notes exist. This measures how often retrieval changes the context. With one run per condition and opponent, the study cannot establish a general playing-strength advantage.

## Run a new experiment

Select **New experiment**, or click a point on the small **KataGo Elo** chart to preselect White. The large chart opens before any engine download or API request.

| Mode | Settings | API usage |
|---|---|---|
| **KataGo vs KataGo** | Select a strength independently for Black and White. The two engines share the same board history. | Runs locally. No key or model API calls. |
| **DeepSeek vs KataGo** | Choose Direct, Note or RAG for Black and a KataGo strength for White. Review the prompt template and enter a DeepSeek key or set `DEEPSEEK_API_KEY` before launch. | **Paid API calls** with high reasoning effort, strict tool calls and up to three attempts per Black move. |

### Choose a network on the chart

Click a point to set White. In **KataGo vs KataGo**, select **Black** or **White** above the line, then click any point. The center arrows swap the two networks. Both sides can use the same model. The right panel shows the absolute difference in reference Elo.

Hover over a point to inspect the checkpoint ID, rating uncertainty, game count, file size and cache status. With the chart focused, use the left and right arrows to change the model. In local mode, **B** selects Black, **W** selects White and **S** swaps them.

![Eight KataGo checkpoints, with reference Elo from 481.4 through 14,000.2 and their full identifiers](docs/katago-elo.png)

The chart uses a December 12, 2026 snapshot of the [KataGo network directory](https://katagotraining.org/networks/). **Base** is the lowest-rated available network. Each other point is the closest available network to a target from 2,000 through 14,000 in steps of 2,000. The numbers above the line are the published ratings. The [kata1 rating pool](https://katagotraining.org/) compares networks at equal search budgets. These ratings do not establish human ranks or measure strength in this app at 16 visits per move.

The original **Weak** replays retain their 1,851.6 checkpoint. Opening a new experiment from one of these replays preselects the nearest chart point, **2k** at 1,931.5. The archived games remain unchanged.

### Run settings

**Total moves** counts Black and White together. Select a preset or type any positive whole number. The default is 50. A limit of 101 gives Black 51 moves and White 50 if the run reaches that checkpoint. Stopping at a checkpoint saves the referee's estimate without declaring a winner.

**No limit** removes the move cap. The run continues until you select **Stop run** or the next side has no legal placement. With passing disabled and positional superko enforced, a natural finish uses Tromp–Taylor area scoring with 7.5 komi. Unlimited DeepSeek runs can accumulate charges. Stopping waits for the current request to finish.

Each experiment starts from an empty 19×19 board. KataGo uses at most 16 visits per move. A separate instance of the original **Strong** network (9,971.0) evaluates each position, even when a player has a higher rating.

The Windows x64 engine requires AVX2. Go Notes downloads missing files for KataGo v1.16.4, the selected players and the referee, then verifies them against pinned SHA-256 hashes. The **12k** and **14k** networks are about 114 MB and 271 MB respectively. On a CPU, their moves can take tens of seconds each.

**Run files** opens local records under `%LOCALAPPDATA%\GoNotes\runs`. New JSON and SGF replays retain the move limit, network filenames and reference Elo for each KataGo player. DeepSeek runs also save API logs that can contain prompts, model replies and usage details. Go Notes does not save the API key.

## Source and attribution

With Python 3.12 and Tcl/Tk installed, launch the source using `python GoNotes.pyw`. Add `--models` to open the network picker on startup. The same option works with `GoNotes.exe`. [The study data](gonotes/study.json) contains moves, notes, retrieval decisions and referee estimates. Credentials and raw API logs are excluded.

[GoBench](https://rolandgao.com/papers/gobench/) supplies the adapted rules under MIT. [KataGo](https://github.com/lightvector/KataGo/releases/tag/v1.16.4) supplies the opponent and referee. The seven chart points through 12k and the legacy Weak checkpoint are [g170 imports dedicated to the public domain under CC0](https://katagoarchive.org/g170/LICENSE.txt). The 14k checkpoint uses the [KataGo Neural Network License](notices/KataGo-Network-LICENSE.txt).

[Wu (2019)](https://doi.org/10.48550/arXiv.1902.10565) describes KataGo, and [Lewis et al. (2020)](https://proceedings.neurips.cc/paper/2020/hash/6b493230205f780e1bc26945df7481e5-Abstract.html) provide the background on retrieval-augmented generation.

The [notices](notices/SOURCES.txt) identify upstream versions, license texts and separate runtime terms. They also appear under **Sources & licenses** in the application. Third-party licenses apply to their respective components.
