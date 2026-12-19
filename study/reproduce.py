"""Reproduce descriptive comparisons and check the supplied logs with Python 3.10+.

Run with no arguments. This program is read-only and uses no external services.
The game-state implementation adapts RolandGao/gobench at commit
4ca8e9aa78c3fc5ca5ad3c8818edd1ee824b8c57. Copyright (c) 2026 GoBench
contributors. See notices/GoBench-LICENSE.txt. The local study disables pass.
The selector, tool schema and prompt renderer below come from the study code.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import statistics as stats
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from string import Template
from typing import Iterator

HERE = Path(__file__).resolve().parent
load = lambda path: json.loads(path.read_text(encoding="utf-8"))
spec = load(HERE / "protocol.json")
NOTE_LIMIT = spec["black"]["maximum_note_characters"]
POLICIES = ["direct", "note", "rag"]
TIERS = [entry["tier"] for entry in spec["white"]["networks"]]
TOKEN_FIELDS = ["input_tokens", "cached_input", "output_tokens", "reasoning_in_output", "total_tokens"]

if not __debug__:
    raise SystemExit("Run without -O so that all audit assertions execute.")


COLUMNS = "ABCDEFGHJKLMNOPQRST"
EMPTY, BLACK, WHITE = 0, 1, 2
COLOR_OF = {"B": BLACK, "W": WHITE}


def other(color: str) -> str:
    return "W" if color == "B" else "B"


class IllegalMove(ValueError):
    pass


class Game:
    def __init__(self, size: int = 19, komi: float = 7.5, *, allow_pass: bool = False) -> None:
        if size != 19 or allow_pass:
            raise ValueError("This study uses only 19x19 positions with passing disabled.")
        self.size = size
        self.komi = komi
        self.allow_pass = allow_pass
        self.moves: list[tuple[str, str]] = []
        self.boards: list[tuple[int, ...]] = [tuple([EMPTY] * size * size)]

    @property
    def board(self) -> tuple[int, ...]:
        return self.boards[-1]

    @property
    def to_move(self) -> str:
        return "B" if len(self.moves) % 2 == 0 else "W"

    @property
    def over(self) -> bool:
        if not self.allow_pass:
            return not any(self.is_legal(self.name(p)) for p, stone in enumerate(self.board) if stone == EMPTY)
        return (
            len(self.moves) >= 2
            and self.moves[-1][1] == "pass"
            and self.moves[-2][1] == "pass"
        )

    def point(self, move: str) -> int:
        move = move.strip().upper()
        column = COLUMNS.find(move[:1])
        try:
            row = int(move[1:])
        except ValueError:
            raise IllegalMove(f"bad coordinate {move!r}") from None
        if not (0 <= column < self.size and 1 <= row <= self.size):
            raise IllegalMove(f"bad coordinate {move!r}")
        return (self.size - row) * self.size + column

    def name(self, point: int) -> str:
        return f"{COLUMNS[point % self.size]}{self.size - point // self.size}"

    def neighbors(self, point: int) -> Iterator[int]:
        row, column = divmod(point, self.size)
        if row > 0:
            yield point - self.size
        if row < self.size - 1:
            yield point + self.size
        if column > 0:
            yield point - 1
        if column < self.size - 1:
            yield point + 1

    def _group(self, board: list[int], start: int) -> tuple[set[int], bool]:
        """Return the chain containing start and whether it has a liberty."""
        color = board[start]
        chain, frontier, free = {start}, [start], False
        while frontier:
            for neighbor in self.neighbors(frontier.pop()):
                if board[neighbor] == EMPTY:
                    free = True
                elif board[neighbor] == color and neighbor not in chain:
                    chain.add(neighbor)
                    frontier.append(neighbor)
        return chain, free

    def _after(self, color: str, move: str) -> tuple[int, ...]:
        """The board after color plays move, or IllegalMove."""
        if self.allow_pass and self.over:
            raise IllegalMove("the game is over")
        if move.lower() == "pass":
            if not self.allow_pass:
                raise IllegalMove("Passing is disabled. Choose a listed coordinate.")
            return self.board
        point = self.point(move)
        board = list(self.board)
        if board[point] != EMPTY:
            raise IllegalMove(f"{move} is occupied")
        board[point] = COLOR_OF[color]
        enemy = COLOR_OF[other(color)]
        for neighbor in self.neighbors(point):
            if board[neighbor] == enemy:
                chain, free = self._group(board, neighbor)
                if not free:
                    for stone in chain:
                        board[stone] = EMPTY
        chain, free = self._group(board, point)
        if not free:  # Suicide is legal; the chain is removed.
            for stone in chain:
                board[stone] = EMPTY
        result = tuple(board)
        if result in self.boards:
            raise IllegalMove(f"{move} repeats an earlier position (superko)")
        return result

    def is_legal(self, move: str) -> bool:
        try:
            self._after(self.to_move, move)
        except IllegalMove:
            return False
        return True

    def legal_moves(self) -> list[str]:
        if self.allow_pass and self.over:
            return []
        moves = [
            self.name(point)
            for point in range(self.size * self.size)
            if self.board[point] == EMPTY and self.is_legal(self.name(point))
        ]
        return moves + ["pass"] if self.allow_pass else moves

    def play(self, move: str) -> None:
        move = "pass" if move.lower() == "pass" else move.upper()
        board = self._after(self.to_move, move)
        self.moves.append((self.to_move, move))
        self.boards.append(board)


def group_liberties(game, board, point):
    stones, _ = game._group(board, point)
    return {neighbor for stone in stones for neighbor in game.neighbors(stone)
            if not board[neighbor]}


def select_note(game, notes, condition):
    """Return the source entry and the explanation that will be saved with this move."""
    if condition == "direct":
        return None, "Direct Move does not read notes."
    # Replays may supply both colors' notes in chronological order.
    notes = [entry for entry in notes if entry["color"] == game.to_move]
    if not notes:
        return None, "No earlier note for this player."
    latest = notes[-1]
    if condition == "note":
        return latest, "Note Move always reads the latest model note."
    if not game.moves or game.moves[-1][1] == "pass":
        return latest, "No opponent placement to match. Used the latest note."

    last = game.moves[-1][1]
    row, col = divmod(game.point(last), game.size)
    before, after = game.boards[-2:]
    candidates = []
    for entry in notes:
        anchor = entry.get("anchor")
        if not anchor:
            continue
        point = game.point(anchor)
        ar, ac = divmod(point, game.size)
        distance = abs(row - ar) + abs(col - ac)
        priority = 1
        reason = f"Nearest anchor to {last}: {anchor}, grid distance {distance}."
        if before[point]:
            if not after[point]:
                priority = 0
                reason = f"{last} removed the group at {anchor}."
            else:
                old = len(group_liberties(game, before, point))
                new = len(group_liberties(game, after, point))
                if new < old:
                    priority = 0
                    reason = f"After {last}, the group at {anchor} lost liberties ({old} to {new})."
        # Affected groups tie on priority. Proximity only ranks the other anchors.
        rank = (priority, distance if priority else 0)
        candidates.append((rank, entry, reason))
    if not candidates:
        return latest, "No earlier note has an anchor. Used the latest note."
    rank, entry, reason = min(candidates, key=lambda item: (item[0], -item[1]["ply"]))
    if sum(item[0] == rank for item in candidates) > 1:
        reason += " Tied candidates: chose the newest note."
    return entry, reason


def tool_instruction(condition):
    text = "Call play_move once with your chosen legal intersection."
    if condition != "direct":
        text += (" Check the supplied note against the board. Write one short strategic reminder "
                 "in note. Set anchor to its board coordinate, or to an empty string.")
    return text


def move_tool(legal, condition, game):
    fields = {"move": {"type": "string", "enum": legal}}
    if condition != "direct":
        fields["note"] = {"type": "string", "description": "One short, nonempty strategic reminder."}
        rows = "|".join(str(n) for n in range(1, game.size + 1))
        fields["anchor"] = {"type": "string", "pattern": f"^([{COLUMNS[:game.size]}]({rows}))?$"}
    return {"type": "function", "function": {
        "name": "play_move", "description": "Choose the next placement in this Go game.", "strict": True,
        "parameters": {"type": "object", "properties": fields,
                       "required": list(fields), "additionalProperties": False}}}


def render_prompt(game, template, legal, condition="direct", source_note=None, *, retry_error=None):
    n = game.size
    board = ["".join(".XO"[v] for v in game.board[i:i+n]) for i in range(0, n*n, n)]
    if not template.strip():
        raise ValueError("Enter a prompt.")
    try:
        source = template.rstrip("\r\n")
        if not ("${output}" in source or "$output" in source):
            source = source.rstrip() + "\n${output}"
        memory = ""
        if condition != "direct" and source_note:
            anchor = f", anchor {source_note['anchor']}" if source_note.get("anchor") else ""
            memory = f"Your note from move {source_note['ply']}{anchor}: {source_note['note'][:NOTE_LIMIT]}"
        instruction = tool_instruction(condition)
        rule = "Place a stone each turn. Score when the player to move has no legal placement."
        protocol = "\n".join(filter(None, (memory, rule, instruction)))
        message = Template(source).substitute(output=protocol,
            size=n, komi=game.komi, turn=game.to_move,
            board="\n".join(["   " + COLUMNS[:n], *[f"{n-i:2} {row}" for i, row in enumerate(board)]]),
            moves=" ".join(f"{c}:{m}" for c, m in game.moves), legal=" ".join(legal))
        if retry_error:
            message += f"\nPrevious call invalid. {retry_error}"
        return message
    except KeyError as exc:
        raise ValueError(f"Unknown template field: {exc.args[0]}") from None


def coordinates(text):
    """Count distinct standalone GTP coordinates in reminder text alone."""
    return set(re.findall(r"(?<![A-Za-z0-9])([A-HJ-T](?:1[0-9]|[1-9]))(?![A-Za-z0-9])", text.upper()))


def alternatives(game, history):
    """Return prior source plies under the fixed-history selector checks."""
    y, x = divmod(game.point(game.moves[-1][1]), game.size)

    def nearest(item):
        r, c = divmod(game.point(item["anchor"]), game.size)
        return abs(r - y) + abs(c - x), -item["ply"]

    candidates = [n for n in history if n.get("anchor")]
    choices = {
        "recency": history[-1]["ply"],
        "nearest": min(candidates, key=nearest)["ply"] if candidates else history[-1]["ply"],
        "played_anchor": select_note(game, [dict(n, anchor=n["move"]) for n in history], "rag")[0]["ply"],
    }
    for k in (4, 8, 16, 32):
        choices[f"last_{k}"] = select_note(game, history[-k:], "rag")[0]["ply"]
    return choices


def check_turn(game, policy, history, group, move):
    """A final failed turn has no move. A transport event has no returned reply."""
    source, reason = select_note(game, history, policy)
    origin = source["ply"] if source else ""
    legal = game.legal_moves()
    assert legal and (move is None or move in legal)
    assert group and len(group) <= spec["submissions"]["revised_max"]
    assert all(r["phase"] in ("initial", "expanded", "continuation") for r in group)
    previous = None
    received = accepted = 0
    for index, r in enumerate(group, start=1):
        assert int(r["submission"]) == index and not accepted
        if r["phase"] == "initial":
            assert index <= spec["submissions"]["initial_max"]
        if r["status"] in ("no_response", "http_502"):
            assert not r["reply_index"] and not r["user_prompt_sha256"]
            assert not any(r[k] for k in TOKEN_FIELDS)
            continue
        received += 1
        assert int(r["reply_index"]) == received
        assert str(origin) == r["source_ply"]
        message = render_prompt(game, spec["black"]["user_prompt_template"], legal,
                                policy, source, retry_error=previous)
        assert hashlib.sha256(message.encode("utf-8")).hexdigest() == r["user_prompt_sha256"]
        a, b, c, d, e = (int(r[k]) for k in TOKEN_FIELDS)
        assert 0 <= b <= a and 0 <= d <= c and a + c == e
        if r["status"] == "accepted":
            assert r["finish_reason"] == "tool_calls" and move and r["resolved_move"] == move
            accepted += 1
        else:
            assert r["finish_reason"] == {"truncated": "length", "incomplete": "stop",
                                          "rejected_move": "tool_calls"}[r["status"]]
            assert not r["resolved_move"]
            previous = spec["black"]["invalid_replies"][r["status"]]
    assert accepted == int(move is not None)
    if move is None:
        assert len(group) == spec["submissions"]["revised_max"]
    return origin, reason


def verify_game(g, records, checks):
    game = Game()
    history = []
    policy = g["policy"]
    n = len(g["moves"])
    assert n <= spec["board"]["maximum_plies"] == 150
    assert len(g["referee"]) == n
    expected = set(range(1, n + 1, 2))
    if g["ending"] == "attempt_limit":
        expected.add(n + 1)
    assert set(records) == expected
    scheduled = []
    winner = None
    rule = spec["referee"]["checks"]
    for ply, (color, move) in enumerate(g["moves"], start=1):
        assert not winner and color == game.to_move
        if color == "B":
            origin, reason = check_turn(game, policy, history, records[ply], move)
            if policy != "direct":
                entry = g["notes"][len(history)]
                assert (entry["ply"], entry["color"], entry["move"]) == (ply, color, move)
                assert entry["retrieval"] == {"source_ply": origin or None, "reason": reason}
                assert 0 < len(entry["note"].strip()) <= NOTE_LIMIT
                assert not entry["anchor"] or game.name(game.point(entry["anchor"])) == entry["anchor"]
                if policy == "rag" and len(history) >= 2:
                    selected = next(t for t in history if t["ply"] == origin)
                    selected_coords = coordinates(selected["note"])
                    latest_coords = coordinates(history[-1]["note"])
                    checks.append(dict(game=g["id"], tier=g["tier"], ply=ply, source_ply=origin,
                                       played_move=move, selected_coordinates=len(selected_coords),
                                       latest_coordinates=len(latest_coords),
                                       move_in_selected=int(move in selected_coords),
                                       move_in_latest=int(move in latest_coords),
                                       older=int(origin < history[-1]["ply"]),
                                       different_text=int(selected["note"] != history[-1]["note"]),
                                       **alternatives(game, history)))
                history.append(entry)
        game.play(move)
        r = g["referee"][ply - 1]
        assert r["ply"] == ply and math.isfinite(r["white_lead"])
        assert all(0 <= r[k] <= 1 for k in ("white_win", "black_win"))
        if rule["first_ply"] <= ply < 150 and (ply - rule["first_ply"]) % rule["interval"] == 0:
            qualifies = None
            if r["white_win"] >= rule["winrate"] and r["white_lead"] >= rule["lead"]:
                qualifies = "W"
            if r["black_win"] >= rule["winrate"] and r["white_lead"] <= -rule["lead"]:
                qualifies = "B"
            scheduled.append(dict(r, qualifying_winner=qualifies))
            last = scheduled[-rule["consecutive"]:]
            if qualifies and len(last) == rule["consecutive"] and all(
                    item["qualifying_winner"] == qualifies for item in last):
                winner = qualifies + "+R"
    assert history == g["notes"] and scheduled == g["checks"]
    assert winner == g["result"] and not game.over
    if winner:
        assert g["ending"] == "auto_resign" and n in spec["referee"]["eligible_decisions"]
    elif n == 150:
        assert g["ending"] == "move_limit"
    else:
        assert g["ending"] == "attempt_limit" and game.to_move == "B"
        check_turn(game, policy, history, records[n + 1], None)


def usage(rows):
    responses = [x for x in rows if x["reply_index"]]
    reject = [x for x in responses if x["status"] != "accepted"]
    retries = [x for x in responses if int(x["reply_index"]) > 1]
    return dict(submissions=len(rows), missing_receipts=len(rows) - len(responses),
                replies=len(responses), placements=len(responses) - len(reject),
                invalid=len(reject), truncated=sum(x["status"] == "truncated" for x in reject),
                retries=len(retries), retry_tokens=sum(int(x["total_tokens"]) for x in retries),
                **{k: sum(int(x[k]) for x in responses) for k in TOKEN_FIELDS})


def matched(games, tiers, ply):
    rows = []
    for tier in tiers:
        d, a, b = (-games[tier, p]["referee"][ply - 1]["white_lead"] for p in POLICIES)
        rows.append(dict(tier=tier, ply=ply, direct=d, note=a, rag=b,
                         rag_minus_note=round(b - a, 3), note_minus_direct=round(a - d, 3),
                         rag_minus_direct=round(b - d, 3)))
    return rows


def average(rows, field):
    return stats.mean(r[field] for r in rows)


def csv_data(rows):
    out = io.StringIO(newline="")
    w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def evaluator_sensitivity(games, complete):
    """Check the fixed positions and recompute the first eligible decision for each network."""
    checkpoints = (42, 100, 110, 120, 130, 140, 150)
    versions = {"original": "10k", "b6": "10k", "b20": "12k", "b28": "14k"}
    readings = {label: {} for label in versions}
    original = readings["original"]
    for (tier, policy), g in games.items():
        for p in checkpoints:
            if p <= len(g["referee"]):
                v = g["referee"][p - 1]
                original[(tier, policy, p)] = (-v["white_lead"], v["black_win"], v["white_win"])
    assert len(original) == 96
    with (HERE / "rescoring.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            tier, policy, p = row["tier"], row["policy"], int(row["ply"])
            key = (tier, policy, p)
            assert games[tier, policy]["id"] == row["game"] and key in original
            assert float(row["original_black_lead"]) == original[key][0]
            estimates = readings[row["evaluator"]]
            assert key not in estimates
            lead, black, white = (float(row[k]) for k in ("black_lead", "p_black", "p_white"))
            assert math.isfinite(lead) and 0 <= black <= 1 and 0 <= white <= 1
            assert abs(black + white - 1) < 0.000002
            estimates[key] = lead, black, white
    assert all(set(v) == set(original) for v in readings.values())
    assert max(abs(readings["b6"][key][0] - row[0]) for key, row in original.items()) <= 0.00101

    rule = spec["referee"]["checks"]
    def decision(values, key):
        sampled = [values[key + (p,)] for p in (100, 110, 120)]
        if all(lead >= rule["lead"] and b >= rule["winrate"] for lead, b, w in sampled):
            return "B"
        if all(lead <= -rule["lead"] and w >= rule["winrate"] for lead, b, w in sampled):
            return "W"
        return "none"

    reference = {k: decision(original, k) for k in games if k + (120,) in original}
    assert len(reference) == 23
    for key, answer in reference.items():
        assert answer == (games[key]["result"] or "none").split("+")[0]
    summary = []
    for label, estimates in readings.items():
        def delta(p, tiers):
            return round(stats.mean(estimates[t, "rag", p][0] - estimates[t, "note", p][0]
                                    for t in tiers), 6)
        decisions = {k: decision(estimates, k) for k in reference}
        changed = sorted(games[k]["id"] for k in reference if decisions[k] != reference[k])
        result = Counter(decisions.values())
        item = dict(evaluator=label, network_tier=versions[label], positions=len(estimates),
                    rag_minus_note_42_all=delta(42, TIERS),
                    rag_minus_note_120_matched=delta(120, complete),
                    rag_minus_note_120_without_4k=delta(120, [t for t in complete if t != "4k"]),
                    decision_cases=len(reference), same_decision=len(reference) - len(changed),
                    black=result["B"], white=result["W"], no_decision=result["none"],
                    changed_games=" ".join(changed),
                    max_abs_lead_change=round(max(abs(v[0] - original[k][0]) for k, v in estimates.items()), 6))
        print("Evaluator", item)
        summary.append(item)
    return summary


def check_older_anchors(games, older):
    """Replay the previously selected older notes and inspect the exact pre-move board."""
    owners, cases = Counter(), {}
    for tier in TIERS:
        selected = [r for r in older if r["tier"] == tier]
        if not selected:
            continue
        g = games[tier, "rag"]
        notes = {n["ply"]: n for n in g["notes"]}
        replay = Game()
        for color, move in g["moves"][:120]:
            assert color == replay.to_move
            replay.play(move)
        # boards[0] is the initial empty board, so boards[p - 1] precedes ply p.
        for r in selected:
            p, source = r["ply"], r["source_ply"]
            assert r["game"] == g["id"] and 1 <= source < p - 2
            anchor = notes[source]["anchor"]
            point = replay.point(anchor)
            before = replay.boards[p - 1]
            owners[before[point]] += 1
            if before[point] == WHITE:
                key = (g["id"], p, source, anchor)
                cases[key] = (replay, point, notes[p])
    assert owners == {BLACK: 211, EMPTY: 6, WHITE: 2}
    s6 = ("G18", 95, 37, "S6")
    o7 = ("G21", 69, 49, "O7")
    assert set(cases) == {s6, o7}
    print("Older anchors before Black", len(older), "Black", owners[BLACK],
          "empty", owners[EMPTY], "White", owners[WHITE])

    game, point, note = cases[s6]
    assert note["move"] == "S4" and "11-stone" in note["note"] and "in atari" in note["note"]
    sizes, liberties = [], []
    for board in game.boards[94:96]:
        assert board[point] == WHITE
        stones, _ = game._group(board, point)
        sizes.append(len(stones))
        liberties.append(sorted(game.name(x) for x in group_liberties(game, board, point)))
    assert sizes == [15, 15]
    assert liberties == [["M11", "N11", "O11", "S4", "T5"], ["M11", "N11", "O11", "T5"]]
    print("G18 ply 95, note 37 at S6, before and after S4. White stones", sizes,
          "liberties", [len(x) for x in liberties])
    note = cases[o7][2]
    assert note["move"] == "P5" and "the O7 note is stale since White retook O7" in note["note"]
    print("G21 ply 69, note 49 at O7. The P5 reminder identifies the old note as stale.")


def lead_changes(games, complete):
    """Signed declines in estimated Black lead over two windows on the same turns."""
    result = []

    def rows(scope, policy, pairs, tier="", game=""):
        # Both columns in a pair use the same estimate before Black plays.
        both = sum(a >= 20 and b >= 20 for a, b in pairs)
        for col, window in enumerate(("after_black", "after_white")):
            values = [pair[col] for pair in pairs]
            result.append(dict(scope=scope, tier=tier, game=game, policy=policy, window=window,
                               n=len(values), mean_decline_points=format(stats.mean(values), ".6f"),
                               decline_ge_10=sum(x >= 10 for x in values),
                               decline_ge_15=sum(x >= 15 for x in values),
                               decline_ge_20=sum(x >= 20 for x in values), both_ge_20=both))

    for policy in POLICIES:
        pooled, omitted, older, latest = [], [], [], []
        for tier in complete:
            g = games[tier, policy]
            # The stored White lead is the negative of the estimated Black lead.
            lead = {v["ply"]: Decimal(str(v["white_lead"])) for v in g["referee"]}
            notes = {n["ply"]: n for n in g["notes"]}
            changes = []
            for p in range(5, 120, 2):
                assert g["moves"][p - 1][0] == "B" and g["moves"][p][0] == "W"
                pair = (lead[p] - lead[p - 1], lead[p + 1] - lead[p - 1])
                changes.append(pair)
                if policy == "rag":
                    source = notes[p]["retrieval"]["source_ply"]
                    assert source in notes and source <= p - 2
                    (latest if source == p - 2 else older).append(pair)
            assert len(changes) == 58
            # Full turns cover the interval between plies 4 and 120 exactly.
            assert sum(change[1] for change in changes) == lead[120] - lead[4]
            rows("game", policy, changes, tier, g["id"])
            pooled.extend(changes)
            if tier != "2k":
                omitted.extend(changes)
        assert len(pooled) == 406 and len(omitted) == 348
        rows("matched_120", policy, pooled)
        rows("without_2k_120", policy, omitted)
        if policy == "rag":
            assert len(older) == 219 and len(latest) == 187
            rows("selected_older_120", policy, older)
            rows("selected_latest_120", policy, latest)
    return result


def reproduce():
    """Return all tabular outputs in memory. Every reported contrast uses equal tier weights."""
    with (HERE / "submissions.csv").open(encoding="utf-8", newline="") as f:
        submissions = list(csv.DictReader(f))
    groups = defaultdict(lambda: defaultdict(list))
    for r in submissions:
        groups[r["game"]][int(r["ply"])].append(r)
    games, lookup, by_game, selections = {}, {}, [], []
    checks = Counter()
    for file in sorted((HERE / "records").glob("G*.json")):
        g = load(file)
        key = (g["tier"], g["policy"])
        gid = g["id"]
        assert gid == file.stem and key not in games
        games[key] = g
        lookup[gid] = key
        verify_game(g, groups[gid], selections)
        checks[g["result"] or g["ending"]] += 1
        used = usage([r for r in submissions if r["game"] == gid])
        assert used["placements"] == (len(g["moves"]) + 1) // 2
        by_game.append(dict(game=gid, tier=key[0], policy=key[1], plies=len(g["moves"]),
                            ending=g["ending"], result=g["result"], notes=len(g["notes"]), **used))
    assert set(games) == {(t, p) for t in TIERS for p in POLICIES}
    assert set(groups) == set(lookup)
    assert checks == {"B+R": 7, "W+R": 15, "move_limit": 1, "attempt_limit": 1}
    complete = [t for t in TIERS if all(len(games[t, p]["moves"]) >= 120 for p in POLICIES)]
    assert complete == TIERS[:-1] and TIERS[-1] == "14k"
    total = usage(submissions)
    print("Outcomes", dict(checks))
    print("Saved plies", sum(row["plies"] for row in by_game), "notes", sum(row["notes"] for row in by_game))
    print("All submissions", total)
    print("Phases (returned replies)", dict(Counter(r["phase"] for r in submissions if r["reply_index"])))
    print("Invalid reply types", dict(Counter(r["status"] for r in submissions
                                                   if r["reply_index"] and r["status"] != "accepted")))
    print("Accepted beyond reply three", sum(int(r["reply_index"]) > 3 for r in submissions if r["status"] == "accepted"))
    comparisons, summary, usage_rows = [], [], []
    for label, tiers, ply in (("all_42", TIERS, 42), ("matched_120", complete, 120),
                              ("without_4k_120", [t for t in complete if t != "4k"], 120)):
        rows = matched(games, tiers, ply)
        if label != "without_4k_120":
            comparisons.extend(rows)
        diffs = [r["rag_minus_note"] for r in rows]
        item = dict(scope=label, opponents=len(tiers),
                    **{k: round(average(rows, k), 6) for k in list(rows[0])[2:]},
                    median_rag_minus_note=round(stats.median(diffs), 6),
                    higher_rag=sum(d > 0 for d in diffs))
        summary.append(item)
        print("Matched scores", item)
        if label == "without_4k_120":
            continue
        for p in POLICIES:
            group = [r for r in submissions if lookup[r["game"]][1] == p
                     and lookup[r["game"]][0] in tiers and int(r["ply"]) <= ply]
            used = usage(group)
            assert used["placements"] == len(tiers) * (ply // 2)
            usage_rows.append(dict(scope=label, policy=p, **used))
            print(label, p, "returned tokens", used["total_tokens"], "truncations", used["truncated"])
    for p in POLICIES:
        usage_rows.append(dict(scope="full_records", policy=p,
                              **usage([r for r in submissions if lookup[r["game"]][1] == p])))
    evidence = [r for r in selections if r["tier"] in complete and r["ply"] <= 120]
    assert len(evidence) == 406
    older = [r for r in evidence if r["older"]]
    assert len(older) == 219
    check_older_anchors(games, older)
    overlap = []
    for source in ("selected", "latest"):
        n = sum(r["move_in_" + source] for r in older)
        both = sum(r["move_in_selected"] * r["move_in_latest"] for r in older)
        total_coords = sum(r[source + "_coordinates"] for r in older)
        row = dict(body=source, turns=len(older), matches=n, both_match=both,
                   total_distinct_per_note=total_coords, mean_distinct_per_note=round(total_coords / len(older), 6))
        overlap.append(row)
        print("Coordinate overlap", row)
    breakdown = []
    for start, end in ((1, 42), (43, 80), (81, 120)):
        first = [r for r in submissions if lookup[r["game"]][0] in complete
                 and start <= int(r["ply"]) <= end and r["reply_index"] == "1"]
        assert len(first) == len(complete) * 3 * ((end - start + 1) // 2)
        rejected = sum(r["status"] != "accepted" for r in first)
        row = dict(first_ply=start, last_ply=end, first_replies=len(first),
                   rejected=rejected, rejection_pct=round(100 * rejected / len(first), 3),
                   truncated=sum(r["status"] == "truncated" for r in first))
        breakdown.append(row)
        print("First replies", row)
    alternatives_summary = []
    for selector in ("recency", "nearest", "played_anchor", "last_4", "last_8", "last_16", "last_32"):
        same = sum(r[selector] == r["source_ply"] for r in evidence)
        alternatives_summary.append(dict(selector=selector, eligible=len(evidence), same=same,
                                         changed=len(evidence) - same, percent_agreement=round(100 * same / len(evidence), 3)))
        print(selector, "agreement", same, "of", len(evidence))
    for label, tiers, ply in (("all_42", TIERS, 42), ("matched_120", complete, 120)):
        subset = [r for r in selections if r["tier"] in tiers and r["ply"] <= ply]
        print(label, "older", sum(r["older"] for r in subset), "of", len(subset),
              "older with different text", sum(r["older"] * r["different_text"] for r in subset))
        print("RAG notes anchored at the played move",
              sum(n["anchor"] == n["move"] for t in tiers for n in games[t, "rag"]["notes"] if n["ply"] <= ply),
              "of", len(tiers) * (ply // 2))
    return {"games": by_game, "policy_usage": usage_rows, "tier_scores": comparisons,
            "comparisons": summary, "retrieval": selections, "selector_agreement": alternatives_summary,
            "coordinate_overlap": overlap, "first_replies": breakdown,
            "referee_sensitivity": evaluator_sensitivity(games, complete),
            "lead_changes": lead_changes(games, complete)}


if __name__ == "__main__":
    tables = reproduce()
    for stem, rows in tables.items():
        expected = (HERE / "tables" / f"{stem}.csv").read_text(encoding="utf-8")
        assert expected == csv_data(rows), f"Disagreement with {stem}.csv"
    print("Verified all records and reproduced all ten tables.")
