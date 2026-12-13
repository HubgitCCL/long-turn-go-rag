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

Select **New experiment** and choose a mode.

| Mode | Settings | API usage |
|---|---|---|
| **KataGo vs KataGo** | Select a strength independently for Black and White. The two engines share the same board history. | Runs locally. No key or model API calls. |
| **DeepSeek vs KataGo** | Choose Direct, Note or RAG for Black and a KataGo strength for White. Review the prompt template and enter a DeepSeek key or set `DEEPSEEK_API_KEY` before launch. | **Paid API calls** with high reasoning effort, strict tool calls and up to three attempts per Black move. |

**Total moves** counts Black and White together. Select a preset or type any positive whole number. The default is 50. A limit of 101 gives Black 51 moves and White 50 if the run reaches that checkpoint. Stopping at a checkpoint saves the referee's estimate without declaring a winner.

**No limit** removes the move cap. The run continues until you select **Stop run** or the next side has no legal placement. With passing disabled and positional superko enforced, a natural finish uses Tromp–Taylor area scoring with 7.5 komi. Unlimited DeepSeek runs can accumulate charges. Stopping waits for the current request to finish.

Each experiment starts from an empty 19×19 board. KataGo uses at most 16 visits per move, and an independent Strong instance evaluates each position. The first live run downloads and verifies KataGo v1.16.4 and four networks if needed. The engine requires Windows x64 with AVX2.

**Run files** opens local records under `%LOCALAPPDATA%\GoNotes\runs`. JSON and SGF replays retain the move limit and player settings. DeepSeek runs also save API logs that can contain prompts, model replies and usage details. Go Notes does not save the API key.

## Source and attribution

With Python 3.12 and Tcl/Tk installed, launch the source using `python GoNotes.pyw`. This is the only entry point. [The study data](gonotes/study.json) contains moves, notes, retrieval decisions and referee estimates. Credentials and raw API logs are excluded.

[GoBench](https://rolandgao.com/papers/gobench/) supplies the adapted rules under MIT. [KataGo](https://github.com/lightvector/KataGo/releases/tag/v1.16.4) supplies the opponent and referee. The four [g170 networks](https://katagoarchive.org/g170/LICENSE.txt) carry a CC0 dedication. [Wu (2019)](https://doi.org/10.48550/arXiv.1902.10565) describes KataGo, and [Lewis et al. (2020)](https://proceedings.neurips.cc/paper/2020/hash/6b493230205f780e1bc26945df7481e5-Abstract.html) provide the background on retrieval-augmented generation.

The [notices](notices/SOURCES.txt) identify upstream versions, license texts and separate runtime terms. They also appear under **Sources & licenses** in the application. Third-party licenses apply to their respective components.
