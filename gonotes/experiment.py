"""Run a Go prompt experiment or a local KataGo comparison and save each move."""

from contextlib import ExitStack
from datetime import datetime, timezone
from http.client import HTTPSConnection, HTTPException
import json
import math
from pathlib import Path
import re
from string import Template
import time

from .engine import CONFIG, KATAGO_NETWORKS, RATINGS, engine, katago_placement
from .rules import BLACK, WHITE, COLUMNS, Game, IllegalMove, result_text


BOARD_SIZE = 19
KOMI = 7.5
DEFAULT_MOVE_LIMIT = 50
MAX_ATTEMPTS = 3
MODEL = "deepseek-flash"
NOTE_LIMIT = 480
DEFAULT_PROMPT = """Play to win a ${size}x${size} Go game. Tromp-Taylor area scoring, positional superko, White komi ${komi}.
To play: ${turn}. X=Black O=White .=empty. Columns skip I.
${board}
Moves: ${moves}
Legal: ${legal}
${output}
"""
POLICIES = {
    "direct": "Direct Move",
    "note": "Note Move",
    "rag": "RAG Move",
}


def group_liberties(game, board, point):
    stones, _ = game._group(board, point)
    return {neighbor for stone in stones for neighbor in game.neighbors(stone)
            if not board[neighbor]}


def select_note(game, notes, condition):
    """Return the source entry and the explanation that will be saved with this move."""
    if condition == "direct":
        return None, "Direct Move does not read notes."
    if not notes:
        return None, "No earlier model note in this game."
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


def request_flash(message, key, *, tool):
    """One uncapped high-reasoning request. Only malformed model moves are retried."""
    body = dict(model=MODEL, messages=[dict(role="user", content=message)], stream=False,
                thinking={"type": "enabled"}, reasoning_effort="high", tools=[tool], tool_choice="auto")
    start = time.monotonic()
    connection = HTTPSConnection("api.deepseek.com", timeout=1800)
    try:
        connection.request("POST", "/beta/chat/completions", json.dumps(body).encode(),
                           {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        reply = connection.getresponse()
        if reply.status != 200:
            raise RuntimeError(f"DeepSeek returned HTTP {reply.status}. Check the API key, balance or rate limit.")
        response = json.load(reply)
        choice = response["choices"][0]
        msg = choice["message"]
        calls = msg.get("tool_calls") or []
        function = calls[0].get("function") if isinstance(calls, list) and calls and isinstance(calls[0], dict) else None
        display = function.get("arguments", "") if isinstance(function, dict) else msg.get("content") or ""
        return dict(prompt=message, response=display, tool_calls=calls, reasoning_effort="high",
                    finish_reason=choice.get("finish_reason"), model=response.get("model"),
                    usage=response.get("usage"), seconds=round(time.monotonic() - start, 3))
    except (OSError, HTTPException, ValueError, AttributeError, KeyError, IndexError, TypeError):
        raise RuntimeError("Could not obtain a valid DeepSeek response.") from None
    finally:
        connection.close()


def decode_tool_reply(reply, legal, condition, game):
    calls = reply.get("tool_calls") or []
    if reply.get("finish_reason") != "tool_calls" or not isinstance(calls, list) or len(calls) != 1:
        raise ValueError("Return one complete play_move call.")
    if not isinstance(calls[0], dict) or calls[0].get("type") != "function":
        raise ValueError("Expected a function call.")
    function = calls[0].get("function") or {}
    if not isinstance(function, dict):
        raise ValueError("Expected arguments for play_move.")
    if function.get("name") != "play_move" or not isinstance(function.get("arguments"), str):
        raise ValueError("Expected arguments for play_move.")
    data = json.loads(function["arguments"])
    fields = {"move", "note", "anchor"} if condition != "direct" else {"move"}
    if not isinstance(data, dict) or data.keys() != fields or not all(isinstance(v, str) for v in data.values()):
        raise ValueError("Invalid play_move fields.")
    raw = data["move"].strip()
    if raw.lower() == "pass":
        raise ValueError("Passing is disabled. Choose a listed coordinate.")
    move = raw.upper()
    if move not in legal:
        try:
            point = game.point(move)
        except IllegalMove:
            point = None
        if point is not None and game.name(point) == move:
            color = {BLACK: "black", WHITE: "white"}.get(game.board[point])
            if color:
                raise ValueError(f"{move} is already occupied by a {color} stone. "
                                 "Choose another coordinate from the legal list.")
        raise ValueError("Choose a move from the legal list and follow the requested output format.")
    note = data.get("note", "").strip()[:NOTE_LIMIT]
    if condition != "direct" and not note:
        raise ValueError("Include a nonempty strategic reminder.")
    anchor = data.get("anchor") or None
    if anchor is not None and anchor != game.name(game.point(anchor)):
        raise ValueError("Use a board coordinate or an empty string for anchor.")
    return move, note, anchor


def _check_stop(stop):
    if stop is not None and stop.is_set():
        raise InterruptedError("Stopped by user.")


def _check_credential(text, key):
    # Never save a credential pasted in the prompt or echoed in a tool response.
    if key in text and (len(key) >= 8 or re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)", text)):
        raise ValueError("Remove the API credential from the experiment text.")


def flash_move(game, key, events, template, stop, condition, notes, notify):
    """Keep the same board and selected note for every attempt on this turn."""
    legal = game.legal_moves()
    if not legal:
        raise ValueError("No legal placement on this turn.")
    source, retrieval = None, None
    if condition != "direct":
        source, reason = select_note(game, notes, condition)
        retrieval = dict(source_ply=source["ply"] if source else None, reason=reason)
    ply = len(game.moves) + 1
    tool = move_tool(legal, condition, game)
    error = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        _check_stop(stop)
        message = render_prompt(game, template, legal, condition, source, retry_error=error)
        reply = request_flash(message, key, tool=tool)
        error = None
        try:
            move, note, anchor = decode_tool_reply(reply, legal, condition, game)
        except ValueError as exc:
            move, error = None, str(exc)
            if reply.get("finish_reason") == "length":
                error = f"The API truncated the reply. {error}"
        event = dict(reply, ply=ply, color=game.to_move, condition=condition, attempt=attempt,
                     move_protocol="strict_tool", valid=move is not None,
                     previous_note=source["note"] if source else "", retrieval=retrieval,
                     validation_error=error, resolved_move=move)
        line = json.dumps(event)
        _check_credential(line, key)
        events.write(line + "\n")
        events.flush()
        _check_stop(stop)
        if move is not None:
            _check_credential(note, key)
            entry = (dict(ply=ply, color=game.to_move, move=move, note=note, anchor=anchor,
                          retrieval=retrieval) if note else None)
            return move, entry
        if attempt < MAX_ATTEMPTS:
            notify(("retry", f"Move {ply} | Attempt {attempt}: {error} Retrying..."))
    raise RuntimeError(f"Move {ply} failed after {MAX_ATTEMPTS} attempts. {error}")


def evaluate_position(ply, referee):
    try:
        fields = dict(line.split() for line in referee("kata-raw-nn 0").splitlines()
                      if line.startswith(("whiteWin ", "whiteLoss ", "whiteLead ")))
        lead, white, black = (float(fields[k]) for k in ("whiteLead", "whiteWin", "whiteLoss"))
        if not math.isfinite(lead) or not 0 <= white <= 1 or not 0 <= black <= 1:
            raise ValueError
    except (KeyError, ValueError):
        raise RuntimeError(f"Invalid referee evaluation at move {ply}.") from None
    return dict(ply=ply, white_lead=lead, white_win=white, black_win=black)


def _write(path, text):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(text, encoding="utf-8")
    for attempt in range(7):
        try:
            temp.replace(path)
            return
        except PermissionError:
            if attempt == 6:
                raise
            time.sleep(.02 * 2**attempt)


def save(folder, game, report):
    _write(folder / "game.json", json.dumps(dict(report, moves=game.moves), indent=2))
    notes = {n["ply"]: n for n in report["notes"]}
    readings = {e["ply"]: e for e in report["referee_evaluations"]}
    nodes = []
    for ply, (color, move) in enumerate(game.moves, 1):
        row, col = divmod(game.point(move), game.size)
        node = f";{color}[{chr(97+col)}{chr(97+row)}]"
        if ply in notes:
            data = json.dumps(notes[ply], ensure_ascii=False, separators=(",", ":"))
            escaped = data.replace("\\", "\\\\").replace("]", "\\]")
            node += f"XNOTE[{escaped}]"
        if ply in readings:
            e = readings[ply]
            node += f"XREF[{e['black_win']} {e['white_win']} {e['white_lead']}]"
        nodes.append(node)
    limit = "none" if report["move_limit"] is None else report["move_limit"]
    black = ""
    if report["condition"] == "selfplay":
        black = (f"XBTIER[{report['black_tier']}]XBNET[{report['black_network']}]"
                 f"XBELO[{report['black_elo']}]")
    end = f"XEND[{report['end_reason']}]" if report.get("end_reason") else ""
    if report.get("result"):
        end += f"RE[{report['result']}]"
    sgf = (f"(;GM[1]FF[4]CA[UTF-8]US[Go Notes]SZ[{game.size}]KM[{game.komi}]RU[Tromp-Taylor]"
           f"PB[{report['B']}]PW[{report['W']}]XMODE[{report['condition']}]"
           f"XTIER[{report['katago_tier']}]XNET[{report['network']}]XWELO[{report['katago_elo']}]"
           f"XELOPOOL[{report['elo_pool']}]XREFNET[{report['referee_network']}]"
           f"{black}XNOPASS[1]XLIMIT[{limit}]{end}{''.join(nodes)})")
    _write(folder / "game.sgf", sgf)


def play(folder, key, condition, tier, notify, stop, template=DEFAULT_PROMPT, *,
         move_limit=DEFAULT_MOVE_LIMIT, black_tier=None):
    """Run one experiment. The move limit counts both colors. None allows natural completion."""
    if move_limit is not None and (type(move_limit) is not int or move_limit < 1):
        raise ValueError("The move limit must be a positive integer or None.")
    selfplay = condition == "selfplay"
    if (not selfplay and condition not in POLICIES) or tier not in KATAGO_NETWORKS:
        raise ValueError("Choose a valid prompt condition and KataGo tier.")
    game = Game(size=BOARD_SIZE, komi=KOMI, allow_pass=False)
    weights, strong = KATAGO_NETWORKS[tier], KATAGO_NETWORKS["Strong"]
    report = dict(B="KataGo" if selfplay else MODEL, W="KataGo", opening="empty", board_size=game.size, komi=game.komi,
                  rules="tromp-taylor", created=datetime.now(timezone.utc).isoformat(),
                  condition=condition, allow_pass=False, end_rule="no_legal_placement", status="running",
                  result=None, katago_tier=tier, network=weights.name, config=CONFIG, notes=[], move_limit=move_limit,
                  elo_pool="kata1", katago_elo=RATINGS[tier], referee_network=strong.name, referee_evaluations=[])
    if selfplay:
        key = None
        if black_tier is None:
            black_tier = tier
        if black_tier not in KATAGO_NETWORKS:
            raise ValueError("Choose a valid KataGo tier for Black.")
        report.update(black_tier=black_tier, black_network=KATAGO_NETWORKS[black_tier].name,
                      black_elo=RATINGS[black_tier])
    else:
        key = key.strip() if key else ""
        if not key:
            raise ValueError("A DeepSeek API key is required.")
        _check_credential(template, key)
        render_prompt(game, template, game.legal_moves(), condition)
        report.update(prompt_template=template, output_instruction=tool_instruction(condition),
                      move_protocol="strict_tool", reasoning_effort="high", max_attempts=MAX_ATTEMPTS)
    folder = Path(folder)
    folder.mkdir(parents=True)
    try:
        notify(("started", folder))
        _check_stop(stop)
        with ExitStack() as stack:
            white = stack.enter_context(engine(folder / "katago.log", weights))
            report["katago_version"] = white("version")
            if selfplay:
                black = stack.enter_context(engine(folder / "black-katago.log", KATAGO_NETWORKS[black_tier]))
                report["black_katago_version"] = black("version")
            else:
                events = stack.enter_context((folder / "api.jsonl").open("x", encoding="utf-8"))
            referee = stack.enter_context(engine(folder / "referee-katago.log", strong))
            save(folder, game, report)
            notify(("ready", None))
            while move_limit is None or len(game.moves) < move_limit:
                _check_stop(stop)
                if game.over:
                    break
                color, entry = game.to_move, None
                if color == "B":
                    if selfplay:
                        move = katago_placement(game, black)
                    else:
                        move, entry = flash_move(game, key, events, template, stop, condition, report["notes"], notify)
                    white(f"play B {move}")
                else:
                    move = katago_placement(game, white)
                    if selfplay:
                        black(f"play W {move}")
                game.play(move)
                if entry:
                    report["notes"].append(entry)
                referee(f"play {color} {move}")
                reading = evaluate_position(len(game.moves), referee)
                report["referee_evaluations"].append(reading)
                save(folder, game, report)
                notify(("referee", reading))
                if entry:
                    notify(("note", entry))
                notify(("move", game.moves[-1]))
        if move_limit is not None and len(game.moves) == move_limit:
            report.update(status="evaluated", end_reason="move_limit")
        else:
            report.update(status="complete", end_reason="no_legal_placement",
                          result=result_text(game.score()), area=game.area())
        return report["end_reason"]
    except (Exception, KeyboardInterrupt) as exc:
        error = str(exc) or type(exc).__name__
        report.update(status="incomplete", error=error)
        if key and key in error:
            report["error"] = error.replace(key, "[redacted]")
            raise RuntimeError(report["error"]) from None
        raise
    finally:
        save(folder, game, report)
