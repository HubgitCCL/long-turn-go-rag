"""Run a Go prompt experiment or a local KataGo comparison and save each move."""

from contextlib import ExitStack
from datetime import datetime, timezone
from http.client import HTTPSConnection, HTTPException
import json
import math
from pathlib import Path
import re
import sys
from string import Template
import time

from .engine import CONFIG, KATAGO_NETWORKS, RATINGS, engine, katago_placement
from .rules import BLACK, WHITE, COLUMNS, Game, IllegalMove, result_text


BOARD_SIZE = 19
KOMI = 7.5
DEFAULT_MOVE_LIMIT = 150
DEFAULT_REFEREE = "Strong"
RESIGN_POLICY = dict(first_ply=100, interval=10, consecutive=3, winrate=0.99, lead=50)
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


def resign_settings(policy):
    """Validate a user rule or the numeric fields of an archived study rule."""
    if policy is None:
        return None
    if not isinstance(policy, dict) or not RESIGN_POLICY.keys() <= policy.keys():
        raise ValueError("Specify all five auto-stop settings.")
    for key in ("first_ply", "interval", "consecutive"):
        if type(policy[key]) is not int or policy[key] < 1:
            raise ValueError("Start move, interval and check count must be positive whole numbers.")
    winrate, lead = policy["winrate"], policy["lead"]
    if type(winrate) not in (int, float) or not 0.5 < winrate <= 1:
        raise ValueError("Win probability must be above 50% and at most 100%.")
    if type(lead) not in (int, float) or not 0 <= lead <= sys.float_info.max:
        raise ValueError("Enter a finite, nonnegative point lead.")
    return {key: policy[key] for key in RESIGN_POLICY}


def earliest_stop(policy):
    return policy["first_ply"] + policy["interval"] * (policy["consecutive"] - 1)


def check_resignation(reading, policy, checks):
    """Only scheduled checks count. A miss or a change of leader breaks the streak."""
    ply = reading["ply"]
    if not policy or ply < policy["first_ply"] or (ply - policy["first_ply"]) % policy["interval"]:
        return None
    if not checks or checks[-1]["ply"] != ply:
        leader = None
        if reading["white_lead"] >= policy["lead"] and reading["white_win"] >= policy["winrate"]:
            leader = "W"
        elif -reading["white_lead"] >= policy["lead"] and reading["black_win"] >= policy["winrate"]:
            leader = "B"
        checks.append(dict(reading, qualifying_winner=leader))
    leader, count = checks[-1]["qualifying_winner"], policy["consecutive"]
    if leader and len(checks) >= count and all(
            c["qualifying_winner"] == leader for c in checks[-count:]):
        return leader
    return None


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
    settings = ""
    for color, player in report["players"].items():
        if player["type"] == "katago":
            settings += (f"X{color}TIER[{player['tier']}]X{color}NET[{player['network']}]"
                         f"X{color}ELO[{player['elo']}]")
        else:
            settings += f"X{color}POLICY[{player['policy']}]"
    if "elo_pool" in report:
        settings += f"XELOPOOL[{report['elo_pool']}]"
    settings += f"XREFTIER[{report['referee_tier']}]"
    if report["auto_resign"]:
        rule = " ".join(str(report["auto_resign"][field]) for field in RESIGN_POLICY)
        settings += f"XRESIGN[{rule}]"
    end = f"XEND[{report['end_reason']}]" if report.get("end_reason") else ""
    if report.get("result"):
        end += f"RE[{report['result']}]"
    sgf = (f"(;GM[1]FF[4]CA[UTF-8]US[Go Notes]SZ[{game.size}]KM[{game.komi}]RU[Tromp-Taylor]"
           f"PB[{report['B']}]PW[{report['W']}]XMODE[{report['matchup']}]"
           f"{settings}XREFNET[{report['referee_network']}]"
           f"XNOPASS[1]XLIMIT[{limit}]{end}{''.join(nodes)})")
    _write(folder / "game.sgf", sgf)


def player_settings(players):
    """Validate both sides and copy only the settings used to start or replay a game."""
    if not isinstance(players, dict) or players.keys() != {"B", "W"}:
        raise ValueError("Choose a player for Black and White.")
    settings = {}
    for color in ("B", "W"):
        player = players[color]
        if not isinstance(player, dict):
            raise ValueError("Invalid player settings.")
        if player.get("type") == "katago" and player.get("tier") in KATAGO_NETWORKS and "policy" not in player:
            settings[color] = dict(type="katago", tier=player["tier"])
        elif (player.get("type") == "deepseek" and player.get("policy") in POLICIES
              and not {"tier", "network", "elo"}.intersection(player)):
            settings[color] = dict(type="deepseek", policy=player["policy"])
        else:
            raise ValueError("Choose a KataGo network or a DeepSeek prompt condition for each side.")
    return settings


def matchup(players):
    return f"{players['B']['type']}_vs_{players['W']['type']}"


def play(folder, key, players, notify, stop, *, templates=None, move_limit=DEFAULT_MOVE_LIMIT,
         referee_tier=DEFAULT_REFEREE, auto_resign=None):
    """Run independently configured players. The move limit counts both colors."""
    if move_limit is not None and (type(move_limit) is not int or move_limit < 1):
        raise ValueError("The move limit must be a positive integer or None.")
    players = player_settings(players)
    game = Game(size=BOARD_SIZE, komi=KOMI, allow_pass=False)
    if not isinstance(referee_tier, str) or referee_tier not in KATAGO_NETWORKS:
        raise ValueError("Choose a KataGo referee network.")
    referee_weights = KATAGO_NETWORKS[referee_tier]
    stop_rule = resign_settings(auto_resign)
    checks = []
    report = dict(players=players, matchup=matchup(players), opening="empty", board_size=game.size,
                  komi=game.komi, rules="tromp-taylor", created=datetime.now(timezone.utc).isoformat(),
                  allow_pass=False, status="running", result=None,
                  end_rule="no_legal_placement_or_auto_resign" if stop_rule else "no_legal_placement",
                  auto_resign=stop_rule, resignation_checks=checks, referee_tier=referee_tier,
                  config=CONFIG, notes=[], move_limit=move_limit, referee_network=referee_weights.name,
                  referee_evaluations=[])
    histories = {}
    key = key.strip() if key else ""
    for color, player in players.items():
        if player["type"] == "katago":
            tier = player["tier"]
            report[color] = "KataGo"
            report["elo_pool"] = "kata1"
            player.update(network=KATAGO_NETWORKS[tier].name, elo=RATINGS[tier])
        else:
            if not key:
                raise ValueError("A DeepSeek API key is required.")
            template = (templates or {}).get(color, DEFAULT_PROMPT)
            if not isinstance(template, str):
                raise ValueError("Enter a prompt for each DeepSeek player.")
            _check_credential(template, key)
            policy = player["policy"]
            render_prompt(game, template, game.legal_moves(), policy)
            report[color] = MODEL
            player.update(prompt_template=template, output_instruction=tool_instruction(policy))
            histories[color] = []
    if histories:
        report.update(move_protocol="strict_tool", reasoning_effort="high", max_attempts=MAX_ATTEMPTS)
    folder = Path(folder)
    folder.mkdir(parents=True)
    try:
        notify(("started", folder))
        _check_stop(stop)
        with ExitStack() as stack:
            commands = {}
            for color, player in players.items():
                if player["type"] == "katago":
                    log = folder / ("black-katago.log" if color == "B" else "katago.log")
                    weights = KATAGO_NETWORKS[player["tier"]]
                    commands[color] = stack.enter_context(engine(log, weights))
                    player["version"] = commands[color]("version")
                    _check_stop(stop)
            if histories:
                events = stack.enter_context((folder / "api.jsonl").open("x", encoding="utf-8"))
            referee = stack.enter_context(engine(folder / "referee-katago.log", referee_weights))
            save(folder, game, report)
            notify(("ready", None))
            while move_limit is None or len(game.moves) < move_limit:
                _check_stop(stop)
                if game.over:
                    break
                color, entry = game.to_move, None
                player = players[color]
                if color in commands:
                    move = katago_placement(game, commands[color])
                else:
                    move, entry = flash_move(game, key, events, player["prompt_template"], stop,
                                             player["policy"], histories[color], notify)
                # The searching engine already played its own move.
                for side, command in commands.items():
                    if side != color:
                        command(f"play {color} {move}")
                game.play(move)
                if entry:
                    histories[color].append(entry)
                    report["notes"].append(entry)
                referee(f"play {color} {move}")
                reading = evaluate_position(len(game.moves), referee)
                report["referee_evaluations"].append(reading)
                # A fixed checkpoint remains an estimate, even on a scheduled check.
                winner = None
                if stop_rule and len(game.moves) != move_limit and not game.over:
                    winner = check_resignation(reading, stop_rule, checks)
                    if checks and checks[-1]["ply"] == len(game.moves):
                        notify(("check", checks[-1]))
                    if winner:
                        report.update(status="complete", end_reason="auto_resign", result=winner + "+R")
                save(folder, game, report)
                notify(("referee", reading))
                if entry:
                    notify(("note", entry))
                notify(("move", game.moves[-1]))
                if winner:
                    return report["end_reason"]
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
